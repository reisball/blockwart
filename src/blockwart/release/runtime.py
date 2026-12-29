from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from blockwart.release.canonical import is_digest, is_image_digest
from blockwart.release.errors import ReleaseError

# Every command this workflow runs is an explicit argv list executed without a
# shell, with a bounded timeout and a fixed minimal environment.
BASE_ENVIRONMENT: Mapping[str, str] = {
    "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    "LC_ALL": "C.UTF-8",
    "LANG": "C.UTF-8",
}

# Direct HTTP only: a redirect or proxy must not satisfy a loopback probe.
READINESS_PROBE = """
import http.client, json, sys

connection = http.client.HTTPConnection("127.0.0.1", int(sys.argv[1]), timeout=5)
connection.request("GET", "/api/health/ready")
response = connection.getresponse()
if response.status != 200:
    sys.exit(1)
body = response.read(65537)
if len(body) > 65536:
    sys.exit(1)
payload = json.loads(body)
keys = ("ok", "revision", "build_revision", "error_code")
print(json.dumps({key: payload.get(key) for key in keys}, sort_keys=True))
"""

PACKAGED_SCHEMA_PROBE = (
    "import json;"
    "from alembic.script import ScriptDirectory;"
    "from blockwart.db.migrations import build_alembic_config;"
    "print(json.dumps(sorted("
    "ScriptDirectory.from_config(build_alembic_config('postgresql+psycopg2:///packaged_schema')).get_heads())))"
)


@dataclass(frozen=True, slots=True)
class CommandResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


class CommandRunner(Protocol):
    def run(
        self,
        argv: Sequence[str],
        *,
        timeout_seconds: float,
        context: Mapping[str, str] | None = None,
    ) -> CommandResult: ...


class Clock(Protocol):
    def now(self) -> datetime: ...

    def monotonic(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class SubprocessCommandRunner:
    """Argv-only process boundary. ``shell=True`` is never used."""

    def run(
        self,
        argv: Sequence[str],
        *,
        timeout_seconds: float,
        context: Mapping[str, str] | None = None,
    ) -> CommandResult:
        command = tuple(str(item) for item in argv)
        if not command:
            raise ReleaseError("empty_command")
        environment = dict(BASE_ENVIRONMENT)
        environment.update(dict(context or {}))
        try:
            completed = subprocess.run(  # noqa: S603 - argv only, never shell=True
                list(command),
                shell=False,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                env=environment,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return CommandResult(command, returncode=124, stdout="", stderr="", timed_out=True)
        except OSError as exc:
            raise ReleaseError("command_unavailable") from exc
        return CommandResult(
            command,
            returncode=completed.returncode,
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
        )


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(tz=UTC)

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


@dataclass(frozen=True, slots=True)
class HealthObservation:
    """A container health status plus the end time of its newest health probe."""

    status: str
    last_probe_end: datetime | None
    failing_streak: int = 0
    last_exit_code: int | None = None


@dataclass(frozen=True, slots=True)
class ReadinessObservation:
    ok: bool
    revision: str | None
    build_revision: str | None
    error_code: str | None
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class ContainerConfiguration:
    """Allowlisted daemon evidence for one managed container.

    Environment values remain process-local and must never be rendered in a
    release report or exception.
    """

    container_id: str
    name: str
    image: str
    status: str
    mounts: tuple[tuple[str, str, str, bool], ...]
    published_ports: tuple[tuple[str, str, str], ...]
    environment: tuple[str, ...]
    restart_policy: str
    network_mode: str


def _canonical_image_id(value: str) -> str:
    """Podman may omit the SHA-256 prefix. Never expand a short or malformed ID."""
    return f"sha256:{value}" if is_digest(value) else value


@dataclass(frozen=True)
class ContainerEngine:
    """Thin argv wrapper around a local OCI runtime (``docker`` or ``podman``)."""

    binary: str
    runner: CommandRunner
    command_timeout_seconds: int = 300

    def _run(self, argv: Sequence[str], *, timeout_seconds: float | None = None) -> CommandResult:
        return self.runner.run(
            (self.binary, *argv),
            timeout_seconds=timeout_seconds or self.command_timeout_seconds,
        )

    def build_image(
        self,
        *,
        context: str,
        containerfile: str,
        tag: str,
        build_revision: str,
        timeout_seconds: int,
    ) -> CommandResult:
        return self._run(
            (
                "build",
                "--file",
                containerfile,
                "--build-arg",
                f"BLOCKWART_BUILD_REVISION={build_revision}",
                "--tag",
                tag,
                context,
            ),
            timeout_seconds=timeout_seconds,
        )

    def image_id(self, reference: str, *, gate: str | None = None) -> str | None:
        """For tag writes and cleanup, distinguish confirmed absence from inspection errors."""
        result = self._run(("image", "inspect", "--format", "{{.Id}}", reference))
        value = _canonical_image_id(result.stdout.strip())
        if result.ok and value:
            if gate is not None and not is_image_digest(value):
                raise ReleaseError("image_inspect_failed", gate=gate)
            return value
        if gate is None:
            return None
        if self.binary == "podman":
            exists = self._run(("image", "exists", reference))
            if not exists.timed_out and exists.returncode == 1:
                return None
        elif (
            not result.timed_out and result.returncode == 1 and not value
            and result.stderr.strip() in {
                f"Error: No such image: {reference}",
                f"Error response from daemon: No such image: {reference}",
            }
        ):
            return None
        raise ReleaseError("image_inspect_failed", gate=gate)

    def image_environment(self, reference: str, *, gate: str = "image_resolved") -> tuple[str, ...]:
        result = self._run(("image", "inspect", "--format", "{{json .Config.Env}}", reference))
        if not result.ok:
            raise ReleaseError("image_inspect_failed", gate=gate)
        try:
            payload = json.loads(result.stdout.strip() or "null")
        except json.JSONDecodeError as exc:
            raise ReleaseError("image_inspect_failed", gate=gate) from exc
        if payload is None:
            return ()
        if not isinstance(payload, list) or any(not isinstance(item, str) for item in payload):
            raise ReleaseError("image_inspect_failed", gate=gate)
        return tuple(payload)

    def tag_image(self, reference: str, tag: str) -> CommandResult:
        return self._run(("tag", reference, tag))

    def remove_image_reference(self, reference: str) -> CommandResult:
        return self._run(("image", "rm", reference))

    def container_id(self, name: str, *, gate: str) -> str | None:
        """Return a full ID or confirmed absence; never infer absence from a failure."""
        if self.binary == "podman":
            exists = self._run(("container", "exists", name))
            if not exists.timed_out and exists.returncode == 1:
                return None
            if not exists.ok:
                raise ReleaseError("container_inspect_failed", gate=gate)
        result = self._run(("container", "inspect", "--format", "{{.Id}}", name))
        if result.ok and is_digest(result.stdout.strip()):
            return result.stdout.strip()
        # Docker has no distinct not-found exit code. Accept only the exact
        # single-target diagnostic; any other daemon/CLI error is inconclusive.
        if (
            self.binary == "docker"
            and not result.timed_out
            and result.returncode == 1
            and not result.stdout.strip()
            and result.stderr.strip() in {
                f"Error: No such container: {name}",
                f"Error response from daemon: No such container: {name}",
                f"Error: No such object: {name}",
            }
        ):
            return None
        raise ReleaseError("container_inspect_failed", gate=gate)

    def container_configuration(self, name: str) -> ContainerConfiguration | None:
        result = self._run(("container", "inspect", "--format", "{{json .}}", name))
        if not result.ok:
            return None
        try:
            payload = json.loads(result.stdout.strip())
            container_id = payload["Id"]
            name = payload["Name"]
            image = payload["Image"]
            status = payload["State"]["Status"]
            config = payload["Config"]
            host = payload["HostConfig"]
            raw_mounts = payload["Mounts"]
            raw_ports = host["PortBindings"] or {}
            raw_environment = config["Env"] or []
            restart_policy = host["RestartPolicy"]["Name"]
            network_mode = host["NetworkMode"]
        except (KeyError, TypeError, json.JSONDecodeError):
            return None
        if (
            not is_digest(container_id)
            or not isinstance(name, str)
            or not isinstance(image, str)
            or not isinstance(status, str)
            or not isinstance(raw_mounts, list)
            or not isinstance(raw_ports, dict)
            or not isinstance(raw_environment, list)
            or not isinstance(restart_policy, str)
            or not isinstance(network_mode, str)
        ):
            return None
        mounts: list[tuple[str, str, str, bool]] = []
        try:
            for mount in raw_mounts:
                mounts.append(
                    (
                        str(mount["Type"]),
                        str(mount["Source"]),
                        str(mount["Destination"]),
                        bool(mount["RW"]),
                    )
                )
            ports: list[tuple[str, str, str]] = []
            for container_port, bindings in raw_ports.items():
                if not isinstance(bindings, list):
                    return None
                for binding in bindings:
                    ports.append(
                        (
                            str(container_port),
                            str(binding["HostIp"]),
                            str(binding["HostPort"]),
                        )
                    )
        except (KeyError, TypeError):
            return None
        if any(not isinstance(item, str) or "=" not in item for item in raw_environment):
            return None
        return ContainerConfiguration(
            container_id=container_id,
            name=name.removeprefix("/"),
            image=_canonical_image_id(image),
            status=status,
            mounts=tuple(sorted(mounts)),
            published_ports=tuple(sorted(ports)),
            environment=tuple(raw_environment),
            restart_policy=restart_policy,
            network_mode=network_mode,
        )

    def health(self, name: str, *, timeout_seconds: float | None = None) -> HealthObservation:
        result = self._run(
            ("container", "inspect", "--format", "{{json .State.Health}}", name),
            timeout_seconds=timeout_seconds,
        )
        if not result.ok:
            return HealthObservation(status="unknown", last_probe_end=None)
        return parse_health(result.stdout)

    def create_container(self, argv: Sequence[str], *, timeout_seconds: int) -> CommandResult:
        return self._run(("create", *argv), timeout_seconds=timeout_seconds)

    def start_container(self, container_id: str, *, timeout_seconds: float) -> CommandResult:
        return self._run(("start", container_id), timeout_seconds=timeout_seconds)

    def run_detached(self, argv: Sequence[str], *, timeout_seconds: int) -> CommandResult:
        return self._run(("run", "--detach", *argv), timeout_seconds=timeout_seconds)

    def run_once(self, argv: Sequence[str], *, timeout_seconds: int) -> CommandResult:
        return self._run(("run", "--rm", *argv), timeout_seconds=timeout_seconds)

    def execute(self, name: str, argv: Sequence[str], *, timeout_seconds: float) -> CommandResult:
        return self._run(("exec", name, *argv), timeout_seconds=timeout_seconds)

    def stop_container(self, name: str, *, stop_seconds: int) -> CommandResult:
        return self._run(
            ("stop", "--time", str(stop_seconds), name),
            timeout_seconds=stop_seconds + 30,
        )

    def remove_container(self, name: str, *, stop_seconds: int) -> CommandResult:
        return self._run(("rm", "--force", name), timeout_seconds=stop_seconds + 30)


def parse_health(raw: str) -> HealthObservation:
    text = raw.strip()
    if not text or text == "null":
        return HealthObservation(status="none", last_probe_end=None)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return HealthObservation(status="unknown", last_probe_end=None)
    if not isinstance(payload, dict):
        return HealthObservation(status="unknown", last_probe_end=None)
    status = payload.get("Status")
    log = payload.get("Log")
    last_end: datetime | None = None
    exit_code = None
    if isinstance(log, list) and log:
        entry = log[-1]
        if isinstance(entry, dict):
            last_end = parse_container_timestamp(entry.get("End"))
            if type(entry.get("ExitCode")) is int:
                exit_code = entry["ExitCode"]
    streak = payload.get("FailingStreak")
    return HealthObservation(
        status=status if isinstance(status, str) and status else "unknown",
        last_probe_end=last_end,
        last_exit_code=exit_code,
        failing_streak=streak if isinstance(streak, int) else 0,
    )


def parse_container_timestamp(value: Any) -> datetime | None:
    """Parse an RFC3339 container timestamp, tolerating nanosecond precision."""
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.startswith("0001-01-01"):
        return None
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    if "." in text:
        head, _, tail = text.partition(".")
        fraction = ""
        offset = ""
        for index, character in enumerate(tail):
            if character.isdigit():
                fraction += character
            else:
                offset = tail[index:]
                break
        text = f"{head}.{fraction[:6]:0<6}{offset}"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
