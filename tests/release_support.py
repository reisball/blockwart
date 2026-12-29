"""Deterministic host fakes for the atomic release workflow.

Docker, git, and process execution are injected boundaries, so the complete
release state machine, including every post-cutover failure path, runs without
a container runtime. PostgreSQL and its archive tools are deliberately real.
"""

from __future__ import annotations

import json
import sys
import tarfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from pg_template import database
from sqlalchemy import create_engine

from blockwart.config import Settings
from blockwart.db.migrations import DatabaseMigrationError, upgrade_database
from blockwart.db.readiness import DatabaseReadinessError, check_database_readiness
from blockwart.release.postgres import CANDIDATE_URL, run
from blockwart.release.runtime import (
    PACKAGED_SCHEMA_PROBE,
    READINESS_PROBE,
    CommandResult,
    SubprocessCommandRunner,
)
from blockwart.release.spec import ReleaseSpec, parse_spec

COMMIT = "a" * 40
TREE = "b" * 40
SCHEMA_REVISION = "20261223_0034"
NEW_IMAGE = "sha256:" + "1" * 64
OLD_IMAGE = "sha256:" + "2" * 64
STALE_PROBE_END = datetime(2020, 1, 1, tzinfo=UTC)


class FakeClock:
    """Monotonic, fully deterministic clock."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 8, 22, 11, 43, 0, tzinfo=UTC)
        self._monotonic = 1000.0
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return self._monotonic

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        self._now = self._now + timedelta(seconds=seconds)
        self._monotonic += seconds


@dataclass
class FakeImage:
    """One local image plus the behaviour of containers started from it."""

    digest: str
    build_revision: str = COMMIT
    packaged_head: str = SCHEMA_REVISION
    build_revision_present: bool = True
    migration_ok: bool = True
    candidate_check_ok: bool = True
    candidate_integrity_ok: bool = True
    service_check_ok: bool = True
    service_integrity_ok: bool = True
    candidate_start_ok: bool = True
    candidate_start_timeout: bool = False
    migration_timeout: bool = False
    service_start_ok: bool = True
    service_start_timeout: bool = False
    candidate_readiness: Any = "ok"
    service_readiness: Any = "ok"
    candidate_health: tuple[tuple[str, Any], ...] = (("healthy", "fresh"),)
    service_health: tuple[tuple[str, Any], ...] = (("healthy", "fresh"),)

    def environment(self) -> list[str]:
        values = ["PYTHONUNBUFFERED=1"]
        if self.build_revision_present:
            values.append(f"BLOCKWART_BUILD_REVISION={self.build_revision}")
        return values

    def readiness_payload(self, *, candidate: bool, database_url: str) -> Any:
        value = self.candidate_readiness if candidate else self.service_readiness
        if value == "ok":
            try:
                revision = check_database_readiness(Settings(database_url=database_url)).revision
            except DatabaseReadinessError:
                # The packaged probe exits nonzero for a non-200 readiness response.
                return "never"
            return {
                "ok": True,
                "revision": revision,
                "build_revision": self.build_revision,
                "error_code": None,
            }
        return value


@dataclass
class FakeContainer:
    name: str
    image: str
    container_id: str = field(default_factory=lambda: uuid4().hex + uuid4().hex)
    status: str = "running"
    health_index: int = 0
    mounts: tuple[tuple[str, str, str, bool], ...] = ()
    published_ports: tuple[tuple[str, str, str], ...] = ()
    environment: tuple[str, ...] = ()
    restart_policy: str = "no"
    network_mode: str = "default"

    def database_url(self, *, candidate: bool) -> str:
        env = dict(item.split("=", 1) for item in self.environment)
        url = env["BLOCKWART_DATABASE_URL"]
        if not candidate:
            return url
        # Map only the isolated socket bind back to its host-side test server.
        assert self.network_mode == "none" and url == CANDIDATE_URL
        socket = next(
            src for _, src, dst, rw in self.mounts if dst == "/run/blockwart-pg" and not rw
        )
        return url.replace("/run/blockwart-pg", socket)


@dataclass
class FakeHost:
    """Simulated git repository and container runtime behind an argv boundary."""

    clock: FakeClock
    repository_root: Path
    images: dict[str, FakeImage]
    commit: str = COMMIT
    tree: str = TREE
    head: str | None = None
    git_status: str = ""
    git_symbolic: str = ""
    known_commits: tuple[str, ...] = (COMMIT,)
    commit_reachable: bool = True
    is_repository: bool = True
    toplevel: str | None = None
    build_ok: bool = True
    build_timeout: bool = False
    built_digest: str = NEW_IMAGE
    drift_source_after_build: bool = False
    packaged_schema_ok: bool = True
    stop_ok: bool = True
    stop_timeout: bool = False
    remove_ok: bool = True
    hook_results: dict[str, str] = field(default_factory=dict)
    service_start_side_effect: Callable[[str], None] | None = None
    candidate_start_side_effect: Callable[[str], None] | None = None
    containers: dict[str, FakeContainer] = field(default_factory=dict)
    calls: list[tuple[str, ...]] = field(default_factory=list)
    hook_contexts: list[dict[str, str]] = field(default_factory=list)
    tracked_files: tuple[str, ...] = ("Dockerfile",)
    build_context_entries: tuple[str, ...] = ()

    def start_container(self, name: str, image: str) -> None:
        metadata = self.images[image]
        environment = {
            item.split("=", 1)[0]: item.split("=", 1)[1] for item in metadata.environment()
        }
        environment.update(
            {
                "BLOCKWART_DATABASE_URL": "postgresql+psycopg2://example.invalid/unmanaged",
                "BLOCKWART_BUILD_REVISION": metadata.build_revision,
            }
        )
        self.containers[name] = FakeContainer(
            name=name,
            image=image,
            mounts=(("bind", str(self.repository_root.parent / "data"), "/data", True),),
            published_ports=(("8000/tcp", "127.0.0.1", "8000"),),
            environment=tuple(f"{key}={value}" for key, value in environment.items()),
            restart_policy="unless-stopped",
        )

    # -- command boundary -------------------------------------------------
    def run(
        self,
        argv: Sequence[str],
        *,
        timeout_seconds: float,
        context: Mapping[str, str] | None = None,
    ) -> CommandResult:
        command = tuple(str(item) for item in argv)
        self.calls.append(command)
        if command[0] == "git":
            return self._git(command)
        if command[0] in {"docker", "podman"}:
            return self._container(command)
        if command[:4] == (sys.executable, "-P", "-m", "blockwart.release.target"):
            return SubprocessCommandRunner().run(
                command, timeout_seconds=timeout_seconds, context=context
            )
        if command[:4] == (sys.executable, "-I", "-c", READINESS_PROBE):
            for container in self.containers.values():
                binding = ("8000/tcp", "127.0.0.1", command[4])
                if binding in container.published_ports:
                    return self._readiness(command, container, candidate=False)
            return _result(command, 1, "", "port not published")
        return self._hook(command, context)

    # -- git ---------------------------------------------------------------
    def _git(self, command: tuple[str, ...]) -> CommandResult:
        arguments = list(command[4:])  # git -C <root> --no-pager ...
        if not self.is_repository:
            return _result(command, 128, "", "not a git repository")
        if arguments[:2] == ["rev-parse", "--show-toplevel"]:
            return _ok(command, self.toplevel or str(self.repository_root))
        if arguments[0] == "for-each-ref" and "--contains" not in arguments:
            return _ok(command, self.git_symbolic)
        if arguments[:2] == ["cat-file", "-t"]:
            if arguments[2] not in self.known_commits:
                return _result(command, 128, "", "unknown object")
            return _ok(command, "commit")
        if arguments[0] == "for-each-ref" and "--contains" in arguments:
            return _ok(command, "refs/heads/main" if self.commit_reachable else "")
        if arguments[:2] == ["rev-parse", "HEAD"]:
            return _ok(command, self.head or self.commit)
        if arguments[0] == "status":
            return _ok(command, self.git_status)
        if arguments[0] == "archive":
            output_argument = next(
                (item for item in arguments if item.startswith("--output=")), None
            )
            if output_argument is None:
                return _result(command, 1, "", "missing output")
            output = Path(output_argument.split("=", 1)[1])
            with tarfile.open(output, mode="w") as archive:
                for relative in self.tracked_files:
                    archive.add(self.repository_root / relative, arcname=relative)
            return _ok(command, "")
        if arguments[0] == "rev-parse" and arguments[-1].endswith("^{tree}"):
            return _ok(command, self.tree)
        return _result(command, 1, "", "unsupported git command")

    # -- container runtime -------------------------------------------------
    def _container(self, command: tuple[str, ...]) -> CommandResult:
        arguments = list(command[1:])
        verb = arguments[0]
        if verb == "build":
            return self._build(command, arguments)
        if verb == "tag":
            source, tag = arguments[1:3]
            image = self.images.get(source)
            if image is None:
                return _result(command, 1, "", "no such image")
            self.images[tag] = image
            return _ok(command, "")
        if verb == "image" and arguments[1] == "inspect":
            return self._image_inspect(command, arguments)
        if verb == "image" and arguments[1] == "rm":
            self.images.pop(arguments[2], None)
            return _ok(command, "")
        if verb == "create":
            name = arguments[arguments.index("--name") + 1]
            if name in self.containers:
                return _result(command, 1, "", "name already in use")
            self._start_from_argv(name, _image_reference(arguments, self.images), arguments)
            self.containers[name].status = "created"
            return _ok(command, self.containers[name].container_id)
        if verb == "start":
            for instance in self.containers.values():
                if instance.container_id != arguments[-1]:
                    continue
                image = self.images[instance.image]
                if image.service_start_timeout:
                    return CommandResult(command, 124, "", "", timed_out=True)
                if not image.service_start_ok:
                    return _result(command, 1, "", "start failed")
                instance.status = "running"
                if self.service_start_side_effect is not None:
                    self.service_start_side_effect(instance.image)
                return _ok(command, instance.container_id)
            return _result(command, 1, "", "no such container")
        if verb == "run":
            return self._run_container(command, arguments)
        if verb == "exec":
            return self._exec(command, arguments)
        if verb in {"stop", "rm", "container", "exec"}:
            position = 1 if verb == "exec" else -1
            for instance in self.containers.values():
                if instance.container_id == arguments[position]:
                    arguments[position] = instance.name
                    break
        if command[0] == "podman" and arguments[:2] == ["container", "exists"]:
            return _result(command, 0 if arguments[-1] in self.containers else 1, "", "")
        if verb == "container" and arguments[1] == "inspect":
            return self._container_inspect(command, arguments)
        if verb == "stop":
            if self.stop_timeout:
                self.stop_timeout = False
                return CommandResult(command, 124, "", "", timed_out=True)
            return _result(command, 0 if self.stop_ok else 1, "", "")
        if verb == "rm":
            name = arguments[-1]
            self.containers.pop(name, None)
            return _result(command, 0 if self.remove_ok else 1, "", "")
        return _result(command, 1, "", "unsupported container command")

    def _build(self, command: tuple[str, ...], arguments: list[str]) -> CommandResult:
        if self.build_timeout:
            return CommandResult(command, 124, "", "", timed_out=True)
        if not self.build_ok:
            return _result(command, 1, "", "build failed")
        tag = arguments[arguments.index("--tag") + 1]
        context = Path(arguments[-1])
        self.build_context_entries = tuple(
            sorted(str(path.relative_to(context)) for path in context.rglob("*") if path.is_file())
        )
        image = self.images[self.built_digest]
        self.images[tag] = image
        if self.drift_source_after_build:
            self.head = "f" * 40
        return _ok(command, "")

    def _inspected_image(self, command: tuple[str, ...], digest: str) -> str:
        # Podman fixtures alternate between bare and prefixed IDs for each query.
        if command[0] == "podman" and self.calls.count(command) % 2:
            return digest.removeprefix("sha256:")
        return digest

    def _image_inspect(self, command: tuple[str, ...], arguments: list[str]) -> CommandResult:
        reference = arguments[-1]
        image = self.images.get(reference)
        if image is None:
            return _result(command, 1, "", f"Error: No such image: {reference}")
        template = arguments[arguments.index("--format") + 1]
        if template == "{{.Id}}":
            return _ok(command, self._inspected_image(command, image.digest))
        if template == "{{json .Config.Env}}":
            return _ok(command, json.dumps(image.environment()))
        return _result(command, 1, "", "unsupported format")

    def _container_inspect(self, command: tuple[str, ...], arguments: list[str]) -> CommandResult:
        name = arguments[-1]
        container = self.containers.get(name)
        if container is None:
            return _result(command, 1, "", f"Error: No such container: {name}")
        template = arguments[arguments.index("--format") + 1]
        if template == "{{.Id}}":
            return _ok(command, container.container_id)
        if template == "{{.Image}}":
            return _ok(command, container.image)
        if template == "{{.State.Status}}":
            return _ok(command, container.status)
        if template == "{{json .State.Health}}":
            return _ok(command, json.dumps(self._health_payload(container)))
        if template == "{{json .}}":
            port_bindings: dict[str, list[dict[str, str]]] = {}
            for container_port, host_ip, host_port in container.published_ports:
                port_bindings.setdefault(container_port, []).append(
                    {"HostIp": host_ip, "HostPort": host_port}
                )
            return _ok(
                command,
                json.dumps(
                    {
                        "Id": container.container_id,
                        "Name": "/" + container.name,
                        "Image": self._inspected_image(command, container.image),
                        "State": {"Status": container.status},
                        "Config": {"Env": list(container.environment)},
                        "HostConfig": {
                            "RestartPolicy": {"Name": container.restart_policy},
                            "PortBindings": port_bindings,
                            "NetworkMode": (
                                "bridge"
                                if command[0] == "podman" and container.network_mode == "default"
                                else container.network_mode
                            ),
                        },
                        "Mounts": [
                            {
                                "Type": kind,
                                "Source": source,
                                "Destination": destination,
                                "RW": read_write,
                            }
                            for kind, source, destination, read_write in container.mounts
                        ],
                    }
                ),
            )
        return _result(command, 1, "", "unsupported format")

    def _health_payload(self, container: FakeContainer) -> Any:
        image = self.images[container.image]
        candidate = "-candidate-" in container.name
        sequence = image.candidate_health if candidate else image.service_health
        index = min(container.health_index, len(sequence) - 1)
        container.health_index += 1
        status, end = sequence[index]
        if end == "fresh":
            self.clock.advance(0.001)
            timestamp = self.clock.now()
        elif end == "stale":
            timestamp = STALE_PROBE_END
        else:
            timestamp = end
        if status == "none":
            return None
        log = []
        if timestamp is not None:
            log.append({"Start": _rfc3339(timestamp), "End": _rfc3339(timestamp), "ExitCode": 0})
        return {"Status": status, "FailingStreak": 0, "Log": log}

    def _run_container(self, command: tuple[str, ...], arguments: list[str]) -> CommandResult:
        detached = "--detach" in arguments
        name = arguments[arguments.index("--name") + 1] if "--name" in arguments else ""
        reference = _image_reference(arguments, self.images)
        image = self.images[reference]
        trailing = list(arguments[arguments.index(reference) + 1 :])
        if detached:
            candidate = "-candidate-" in name
            timed_out = image.candidate_start_timeout if candidate else image.service_start_timeout
            started = image.candidate_start_ok if candidate else image.service_start_ok
            if timed_out:
                return CommandResult(command, 124, "", "", timed_out=True)
            if not started:
                return _result(command, 1, "", "start failed")
            self._start_from_argv(name, reference, arguments)
            started_id = self.containers[name].container_id
            if candidate and self.candidate_start_side_effect is not None:
                self.candidate_start_side_effect(reference)
            if not candidate and self.service_start_side_effect is not None:
                self.service_start_side_effect(reference)
            return _ok(command, started_id)
        if name:
            self._start_from_argv(name, reference, arguments)
        if trailing[:2] == ["blockwart-db", "upgrade"] and image.migration_timeout:
            return CommandResult(command, 124, "", "", timed_out=True)
        if trailing[:2] == ["blockwart-db", "upgrade"]:
            migrated = image.migration_ok
            if migrated:
                try:
                    upgrade_database(self.containers[name].database_url(candidate=True))
                except DatabaseMigrationError:
                    migrated = False
            self.containers.pop(name, None)
            return _result(command, 0 if migrated else 1, "", "")
        if trailing[:2] == ["blockwart-db", "check"]:
            result = _result(command, 0 if image.candidate_check_ok else 1, "", "")
            self.containers.pop(name, None)
            return result
        if trailing[:2] == ["blockwart-db", "integrity"]:
            result = _result(command, 0 if image.candidate_integrity_ok else 1, "", "")
            self.containers.pop(name, None)
            return result
        if trailing[:2] == ["python", "-c"] and trailing[2] == PACKAGED_SCHEMA_PROBE:
            if not self.packaged_schema_ok:
                return _result(command, 1, "", "probe failed")
            self.containers.pop(name, None)
            return _ok(command, json.dumps([image.packaged_head]))
        return _result(command, 1, "", "unsupported run command")

    def _start_from_argv(self, name: str, reference: str, arguments: list[str]) -> None:
        image = self.images[reference]
        environment = {item.split("=", 1)[0]: item.split("=", 1)[1] for item in image.environment()}
        if "--env-file" in arguments:
            env_path = Path(arguments[arguments.index("--env-file") + 1])
            for line in env_path.read_text(encoding="utf-8").splitlines():
                if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                    key, value = line.strip().split("=", 1)
                    environment[key] = value
        for index, item in enumerate(arguments[:-1]):
            if item == "--env":
                key, value = arguments[index + 1].split("=", 1)
                environment[key] = value
        mounts: list[tuple[str, str, str, bool]] = []
        for index, item in enumerate(arguments[:-1]):
            if item == "--volume":
                source, destination, *flags = arguments[index + 1].split(":")
                mounts.append(("bind", source, destination, "ro" not in flags))
        ports: list[tuple[str, str, str]] = []
        for index, item in enumerate(arguments[:-1]):
            if item == "--publish":
                host_ip, host_port, container_port = arguments[index + 1].split(":")
                ports.append((f"{container_port}/tcp", host_ip, host_port))
        restart = arguments[arguments.index("--restart") + 1] if "--restart" in arguments else "no"
        network = (
            arguments[arguments.index("--network") + 1] if "--network" in arguments else "default"
        )
        self.containers[name] = FakeContainer(
            name=name,
            image=reference,
            mounts=tuple(sorted(mounts)),
            published_ports=tuple(sorted(ports)),
            environment=tuple(f"{key}={value}" for key, value in environment.items()),
            restart_policy=restart,
            network_mode=network,
        )

    def _readiness(
        self, command: tuple[str, ...], container: FakeContainer, *, candidate: bool
    ) -> CommandResult:
        payload = self.images[container.image].readiness_payload(
            candidate=candidate, database_url=container.database_url(candidate=candidate)
        )
        if payload == "never":
            return _result(command, 1, "", "probe failed")
        return _ok(command, json.dumps(payload, sort_keys=True))

    def _exec(self, command: tuple[str, ...], arguments: list[str]) -> CommandResult:
        name = arguments[1]
        container = self.containers.get(name)
        if container is None:
            return _result(command, 1, "", "no such container")
        image = self.images[container.image]
        candidate = "-candidate-" in name
        trailing = list(arguments[2:])
        if trailing == ["python", "-c", READINESS_PROBE, "8000"]:
            return self._readiness(command, container, candidate=candidate)
        if trailing[:2] == ["blockwart-db", "check"]:
            return _result(command, 0 if image.service_check_ok else 1, "", "")
        if trailing[:2] == ["blockwart-db", "integrity"]:
            return _result(command, 0 if image.service_integrity_ok else 1, "", "")
        return _result(command, 1, "", "unsupported exec command")

    # -- hooks -------------------------------------------------------------
    def _hook(self, command: tuple[str, ...], context: Mapping[str, str] | None) -> CommandResult:
        self.hook_contexts.append(dict(context or {}))
        behaviour = self.hook_results.get(command[0], "ok")
        if behaviour == "timeout":
            return CommandResult(command, 124, "", "", timed_out=True)
        if behaviour == "fail":
            return _result(command, 1, "", "hook failed")
        return _ok(command, "")


def _image_reference(arguments: list[str], images: Mapping[str, FakeImage]) -> str:
    for item in arguments:
        if item in images:
            return item
    raise AssertionError(f"no image reference in {arguments}")


def _rfc3339(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f000Z")


def _ok(command: tuple[str, ...], stdout: str) -> CommandResult:
    return CommandResult(command, 0, stdout, "")


def _result(command: tuple[str, ...], returncode: int, stdout: str, stderr: str) -> CommandResult:
    return CommandResult(command, returncode, stdout, stderr)


# ----------------------------------------------------------------------
# installation fixtures
# ----------------------------------------------------------------------
def build_installation(tmp_path: Path, database_url: str) -> dict[str, Path]:
    root = tmp_path.resolve()
    layout = {
        "repository": root / "repository",
        "state": root / "state",
        "backups": root / "backups",
        "data": root / "data",
    }
    for name, path in layout.items():
        if name == "state":
            # The release state root is created by the first apply, never by a plan.
            continue
        path.mkdir(mode=0o750, parents=True, exist_ok=True)
        path.chmod(0o750)
    (layout["repository"] / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    environment = root / "runtime.env"
    environment.write_text(f"BLOCKWART_DATABASE_URL={database_url}\n", encoding="utf-8")
    environment.chmod(0o600)
    layout["env"] = environment
    return layout


@contextmanager
def connect(url: str):
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            yield connection
    finally:
        engine.dispose()


@contextmanager
def restored_archive(archive: Path):
    with database() as url:
        from sqlalchemy import make_url

        run(
            "pg_restore",
            "--single-transaction",
            "--dbname",
            make_url(url).database,
            str(archive),
            url=url,
            gate="restore_test",
            timeout=30,
        )
        with connect(url) as connection:
            yield connection


def insert_object(url: str, key: str, *, catalog_owner: bool = True) -> None:
    with connect(url) as connection:
        connection.exec_driver_sql(
            "INSERT INTO principals(id, principal_type, login, display_name, catalog_role) "
            "VALUES ('release-owner', 'human', 'release.owner', 'Release Owner', %s) "
            "ON CONFLICT (id) DO NOTHING",
            ("catalog_owner" if catalog_owner else None,),
        )
        connection.exec_driver_sql(
            "INSERT INTO catalog_objects(id, kind, label, status, lifecycle, health, data_json) "
            "VALUES (%s, 'host', 'Synthetic', 'active', 'active', 'healthy', '{}')",
            (key,),
        )
        connection.exec_driver_sql(
            "INSERT INTO object_grants(principal_id, object_id, role, scope) "
            "VALUES ('release-owner', %s, 'owner', 'self')",
            (key,),
        )


def spec_document(layout: Mapping[str, Path], **overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "spec_version": 1,
        "expected_schema_revision": SCHEMA_REVISION,
        "source": {"commit": COMMIT, "repository_root": str(layout["repository"])},
        "image": {
            "runtime": "docker",
            "repository": "blockwart",
            "mode": "build",
            "containerfile": "Dockerfile",
        },
        "service": {
            "container_name": "blockwart",
            "data_directory": str(layout["data"]),
            "environment_file": str(layout["env"]),
            "publish": "127.0.0.1:8000:8000",
        },
        "state": {"root": str(layout["state"]), "retention": 3},
        "backup": {"root": str(layout["backups"])},
        "timeouts": {"poll_interval_seconds": 1.0},
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(document.get(key), dict):
            document[key] = {**document[key], **value}
        else:
            document[key] = value
    return document


def build_spec(layout: Mapping[str, Path], **overrides: Any) -> ReleaseSpec:
    return parse_spec(spec_document(layout, **overrides))


def default_images(**overrides: Any) -> dict[str, FakeImage]:
    new_image = FakeImage(digest=NEW_IMAGE, **overrides)
    old_image = FakeImage(digest=OLD_IMAGE, build_revision="c" * 40)
    return {NEW_IMAGE: new_image, OLD_IMAGE: old_image}
