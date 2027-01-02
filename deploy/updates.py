"""Host-only update transaction for installed Linux and Windows/WSL packages."""

import argparse
import contextlib
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import stat
import subprocess as sp
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
import zipfile

HERE = Path(__file__).resolve().parent
LIMIT = 256 * 1024**2
BINARY = "bin/blockwart-mcp"
RUNTIME = """LICENSE README.md README.de.md SECURITY.md CONTRIBUTING.md Pilot.md MCP-Pruefung.md
Agenten.md Agent-Start.md Agent-Start.de.md Pruefung.md run-local.sh stop-local.sh mcp.py
openclaw_setup.py blockwart_memory.py skills/blockwart/SKILL.md agentcheck.py tools.json
access.py blockwart.service bin/blockwart-mcp dist/plattenblick.svg dist/app.css dist/app.js
dist/example.json dist/index.html dist/SKILL.md web/plattenblick.svg docs/inventory.png
blockwart updates.py VERSION""".split()
WINDOWS = "Start.cmd Stop.cmd Start.ps1 Install.ps1 Update.ps1".split()
EXECUTABLE = {BINARY, "blockwart", "run-local.sh", "stop-local.sh"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def version(value):
    require(
        re.fullmatch(r"0\.(?:0|[1-9]\d{0,6})\.(?:0|[1-9]\d{0,6})", value),
        "Expected an embedded 0.x.y package",
    )
    result = tuple(map(int, value.split(".")))
    require(result >= (0, 3, 0), "Older Python installations are unsupported")
    return result


def allowed(name):
    return name in RUNTIME + WINDOWS or re.fullmatch(
        r"(?:docs/[\w-]+\.md|examples/[\w-]+\.json)", name, re.ASCII
    )


def plain(root, name):
    require(allowed(name), "Invalid program path")
    path = root / name
    require(
        not path.is_symlink()
        and path.resolve() == path
        and (not path.exists() or path.is_file()),
        f"Unsafe path {name}",
    )
    return path


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for buf in iter(lambda: f.read(1024**2), b""):
            h.update(buf)
    return h.hexdigest()


class GitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check_url(url):
    p = urllib.parse.urlsplit(url)
    require(
        p.scheme == "https"
        and p.netloc
        in {
            "github.com",
            "release-assets.githubusercontent.com",
            "objects.githubusercontent.com",
        },
        "Unexpected download host",
    )


def obtain(args, temp, current):
    path = temp / "release.zip"
    expected = None
    if args.package:
        require(
            args.sha256 and re.fullmatch(r"[a-fA-F0-9]{64}", args.sha256),
            "Provide a trusted --sha256 for a local ZIP",
        )
        require(
            args.package.is_file() and args.package.stat().st_size <= LIMIT,
            "Invalid ZIP size or file",
        )
        checksum = args.sha256
        shutil.copyfile(args.package, path)
    else:
        require(not args.sha256, "Use --sha256 with --package")
        require(
            (HERE / "VERSION").is_file(),
            "Use an extracted updater for the first update",
        )
        release = json.loads(
            sp.check_output([HERE / BINARY, "--latest-release"], timeout=20)
        )
        if release["state"] == "unavailable":
            print("No compatible stable package published.")
            return None
        expected = release["available"]
        print("Latest release", expected, release["link"])
        if version(expected) <= version(current):
            print("Already up to date.")
            return None
        if args.check:
            return None
        url = release["url"]
        check_url(url)
        checksum = release["sha256"]
        client = urllib.request.build_opener(GitHubRedirect)
        with client.open(url, timeout=30) as src, path.open("xb") as dest:
            for chunk in iter(lambda: src.read(1024**2), b""):
                require(dest.tell() + len(chunk) <= LIMIT, "Package too large")
                dest.write(chunk)
    require(digest(path) == checksum.lower(), "SHA-256 mismatch")
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        require(len(names) == len(set(names)) and len(names) < 3000, "Ambiguous ZIP")
        require(
            sum(f.file_size for f in z.infolist()) <= 4 * LIMIT,
            "Expanded package too large",
        )
        files = []
        for info in z.infolist():
            parts = info.filename.split("/")
            require(
                parts[0] == "Blockwart"
                and not set(parts).intersection({"", ".", ".."})
                and "\\" not in info.filename
                and stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG),
                "Invalid package path",
            )
            name = "/".join(parts[1:])
            if not allowed(name):
                continue
            out = temp / name
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as inp, out.open("xb") as handle:
                shutil.copyfileobj(inp, handle)
            require(out.stat().st_size > 0, f"Empty file {name}")
            files.append(name)
        required = set(
            RUNTIME + (WINDOWS if (args.target / "Start.ps1").exists() else [])
        )
        require(required.issubset(files), "Incomplete runtime package")
        with (temp / BINARY).open("rb") as binary:
            header = binary.read(64)
            require(
                header[:6] == b"\x7fELF\x02\x01"
                and header[18:20] == b"\x3e\x00"
                and (temp / BINARY).stat().st_size > 4096,
                "Invalid Linux x86-64 executable",
            )
        candidate = (temp / "VERSION").read_text().strip()
        require(not expected or candidate == expected, "Release version mismatch")
        require(
            version(candidate) > version(current),
            "Package must be newer than the installed version",
        )
        print("Verified package", candidate)
        return candidate, sorted(
            n for n in files if n in required or n.startswith(("docs/", "examples/"))
        )


@contextlib.contextmanager
def lock(path, wait=False):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        deadline = time.monotonic() + (10 if wait else 0)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ValueError(f"{path.name} is already in use") from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def request(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        if path.startswith("/api/"):
            conn.request("POST", path, b"{}", {"Content-Type": "application/json"})
        else:
            conn.request("GET", path)
        resp = conn.getresponse()
        require(resp.status == 200, "Health probe failed")
        body = resp.read(12 * 1024**2)
        return json.loads(body) if path.startswith("/api/") else body
    finally:
        conn.close()


class Instance:
    def __init__(self, args):
        self.root = args.target
        self.ctl = []
        self.child = None
        if args.user_unit:
            require(
                re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.service", args.user_unit),
                "Invalid service name",
            )
            self.ctl = ["systemctl", "--user"]
            self.unit = args.user_unit
        elif args.systemd or self.root == Path("/opt/blockwart"):
            self.ctl = ["systemctl"]
            self.unit = "blockwart.service"
        self.data = (
            Path("/var/lib/blockwart")
            if self.ctl == ["systemctl"]
            else self.root / os.environ.get("BW_DIR", "runtime")
        ).absolute()
        require(
            self.data == self.data.resolve() and self.data.is_dir(),
            "Missing or linked data directory",
        )
        configured = self.root / "Port.txt"
        self.port = (
            int(configured.read_text().strip()) if configured.exists() else 39741
        )
        require(
            1024 <= self.port <= 65535
            and os.getenv("BW_PORT", str(self.port)) == str(self.port),
            "Port mismatch",
        )
        self.catalog = self.data / "catalog"
        require(not self.catalog.is_symlink(), "Linked catalog")
        self.pidfile = self.data / "server.pid"

    def control(self, *args):
        return sp.check_output(
            [*self.ctl, *args, self.unit], text=True, timeout=50
        ).strip()

    def pid(self):
        if self.ctl:
            pid = int(self.control("show", "-p", "MainPID", "--value"))
        elif self.child:
            if self.child.poll() is not None:
                return None
            pid = self.child.pid
        elif self.pidfile.exists():
            pid = int(self.pidfile.read_text().strip())
        else:
            return None
        if pid < 2:
            return None
        proc = Path("/proc") / str(pid)
        try:
            exe = (proc / "exe").readlink()
            cwd = (proc / "cwd").readlink()
            env = dict(
                x.split(b"=", 1)
                for x in (proc / "environ").read_bytes().split(b"\0")
                if b"=" in x
            )
        except FileNotFoundError:
            return None
        require(
            exe == self.root / BINARY
            and cwd == self.root
            and (cwd / os.fsdecode(env.get(b"BW_DIR", b"runtime"))).resolve()
            == self.data,
            "Process belongs to a different installation",
        )
        require(
            int(env.get(b"BW_PORT", self.port)) == self.port,
            "Running port differs from Port.txt",
        )
        if not self.ctl:
            require(
                proc.stat().st_uid == os.geteuid(), "Run as the original service owner"
            )
            require(b"INVOCATION_ID" not in env, "Use the corresponding systemd unit")
        return pid

    def stop(self):
        pid = self.pid()
        if self.ctl:
            self.control("stop")
        elif pid:
            handle = os.pidfd_open(pid)
            try:
                require(self.pid() == pid, "Process changed before stop")
                signal.pidfd_send_signal(handle, signal.SIGTERM)
                # /proc/<pid>/environ becomes unreadable during process exit.
                # Wait on the verified handle instead of reopening it mid-exit.
                if not select.select([handle], [], [], 15)[0]:
                    raise ValueError("Stop timed out")
                if self.child:
                    self.child.wait(timeout=1)
                return
            finally:
                os.close(handle)
        for _ in range(150):
            if not self.pid():
                return
            time.sleep(0.1)
        raise ValueError("Stop timed out")

    def ready(self, candidate=None):
        pid = self.pid()
        require(
            pid and self.pidfile.is_file() and int(self.pidfile.read_text()) == pid,
            "No matching running instance",
        )
        state = request(self.port, "/api/status")
        require(
            state.get("ready") and state.get("setup") is False,
            "Expected an initialized catalog",
        )
        if candidate:
            info = request(self.port, "/api/build")
            if (
                info.get("version") != candidate
                or not info.get("pending")
                or info.get("schema") != 1
            ):
                raise RuntimeError("Unexpected build or schema")
        for path in ["index.html", "app.js", "app.css"]:
            require(
                request(self.port, "/" + path)
                == (self.root / "dist" / path).read_bytes(),
                "UI verification failed",
            )

    def start(self, candidate=None):
        if self.ctl:
            self.control("start")
        else:
            with (self.data / "server.log").open("ab") as log:
                self.child = sp.Popen(
                    [self.root / BINARY],
                    cwd=self.root,
                    env=dict(os.environ, BW_DIR=os.getenv("BW_DIR", "runtime")),
                    stdin=sp.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                )
        for _ in range(150):
            if self.child and self.child.poll() is not None:
                raise ValueError("Server exited during startup")
            try:
                self.ready(candidate)
                return
            except (OSError, ValueError, http.client.HTTPException):
                time.sleep(0.1)
        raise ValueError("Updated instance failed its health check")


def atomic_copy(src, target, mode=None, group=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    path = target.with_name(".update-" + uuid.uuid4().hex)
    try:
        shutil.copy2(src, path)
        if group is not None and os.geteuid() == 0:
            os.chown(path, -1, group)
        if mode is not None:
            path.chmod(mode)
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)


def copy_catalog(src, dest):
    require(
        src.is_dir()
        and not src.is_symlink()
        and not dest.exists()
        and not dest.is_symlink(),
        "Invalid catalog path",
    )
    for p in src.rglob("*"):
        require(
            not p.is_symlink() and (p.is_dir() or p.is_file()),
            "Unexpected entry in catalog",
        )
    sp.run(["cp", "-a", "--reflink=auto", "--", src, dest], check=True)


def backup_policy(root, override=None, save=None):
    """The host owns the preference. It is never supplied by a release ZIP."""
    path = root / ".update-backup"
    require(not path.is_symlink(), "Linked backup preference")
    if save is not None:
        temp = root / (".update-setting-" + uuid.uuid4().hex)
        try:
            with temp.open("x") as f:
                f.write(save + "\n")
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
        return save == "yes"
    if override is not None:
        return override
    if not path.exists():
        return True
    require(path.is_file() and path.stat().st_size <= 16, "Invalid backup preference")
    choice = path.read_text().strip()
    require(
        choice in ("yes", "no"), "Invalid backup preference. Use --set-backup yes or no"
    )
    return choice == "yes"


class Update:
    def __init__(self, args):
        self.instance = Instance(args)
        self.root = args.target
        self.pending = self.root / ".update-pending"
        self.store = self.root / ".updates"
        self.group = (self.root / BINARY).stat().st_gid
        self.service = bool(self.instance.ctl)
        require(
            not self.store.is_symlink() and not self.pending.is_symlink(),
            "Invalid update directory",
        )

    def transaction_path(self, tx):
        require(re.fullmatch(r"(?:program-)?[a-f0-9]{32}", tx), "Invalid update marker")
        path = (
            self.root / (".update-" + tx)
            if tx.startswith("program-")
            else self.store / tx
        )
        require(path.resolve() == path, "Linked transaction directory")
        return path

    def snapshot(self, files, current, candidate, backup_enabled=True):
        inst = self.instance
        tx = ("" if backup_enabled else "program-") + uuid.uuid4().hex
        backup = self.transaction_path(tx)
        backup.mkdir(mode=0o700, parents=True)
        try:
            for name in files:
                path = plain(self.root, name)
                if path.exists():
                    original = backup / "program" / name
                    if backup_enabled:
                        atomic_copy(path, original, group=path.stat().st_gid)
                    else:
                        # Replacements use rename, never in-place writes. Pin only the
                        # old program inodes until the candidate passes its probes.
                        original.parent.mkdir(parents=True, exist_ok=True)
                        os.link(path, original, follow_symlinks=False)
            if backup_enabled:
                for name in ("Port.txt", "Access.json"):
                    if (self.root / name).exists():
                        atomic_copy(self.root / name, backup / name)
                copy_catalog(inst.catalog, backup / "catalog")
            (backup / "plan.json").write_text(
                json.dumps(
                    dict(
                        files=files,
                        previous=current,
                        candidate=candidate,
                        data=str(inst.data),
                        service=getattr(inst, "unit", ""),
                        backup=backup_enabled,
                    ),
                    indent=2,
                )
            )
            (backup / "id").write_text(tx)
            atomic_copy(
                backup / "id",
                self.pending,
                0o640 if self.service else 0o600,
                self.group,
            )
        except BaseException:
            if not self.pending.exists():
                shutil.rmtree(backup)
            raise
        if backup_enabled:
            print("Private rollback copy", backup, flush=True)
        return tx

    def finish(self, tx):
        self.pending.unlink()
        if tx.startswith("program-"):
            try:
                shutil.rmtree(self.transaction_path(tx))
            except OSError as error:
                print(
                    "Could not remove temporary program links:", error, file=sys.stderr
                )
        # The server polls the marker before opening writes and scheduled work.
        time.sleep(0.2)

    def rollback(self):
        inst = self.instance
        tx = self.pending.read_text().strip()
        backup = self.transaction_path(tx)
        backup_enabled = not tx.startswith("program-")
        plan = json.loads((backup / "plan.json").read_text())
        # Transactions created before 0.3.4 always have a full backup.
        require(plan.get("backup", True) is backup_enabled, "Backup mode mismatch")
        if backup_enabled:
            require((backup / "catalog").is_dir(), "Missing recovery catalog")
        else:
            print("Program-only recovery. No catalog backup was created.", flush=True)
        require(
            plan["data"] == str(inst.data)
            and plan["service"] == getattr(inst, "unit", ""),
            "Use the original data directory and service",
        )
        inst.stop()
        with lock(inst.data / "writer.lock", wait=True):
            for name in plan["files"]:
                target = plain(self.root, name)
                original = backup / "program" / name
                if original.is_file():
                    atomic_copy(original, target, group=original.stat().st_gid)
                else:
                    target.unlink(missing_ok=True)
            if backup_enabled:
                saved = inst.data / (".restoring-" + uuid.uuid4().hex)
                copy_catalog(backup / "catalog", saved)
                if inst.catalog.exists():
                    inst.catalog.rename(inst.data / (".failed-" + uuid.uuid4().hex))
                saved.rename(inst.catalog)
        inst.start()
        self.finish(tx)
        if backup_enabled:
            print("Previous program and catalog restored and verified.", flush=True)
        else:
            print(
                "Previous program restored and verified. Catalog was not rolled back.",
                flush=True,
            )

    def apply(self, temp, current, candidate, files, backup_enabled=True):
        inst = self.instance
        for name in files:
            plain(self.root, name)
        require(inst.catalog.is_dir(), "Missing catalog")
        inst.ready()
        inst.stop()
        try:
            with lock(inst.data / "writer.lock", wait=True):
                tx = self.snapshot(files, current, candidate, backup_enabled)
                for name in files:
                    mode = 0o700 if name in EXECUTABLE else 0o600
                    if self.service:
                        mode |= 0o050 if name in EXECUTABLE else 0o040
                    atomic_copy(temp / name, plain(self.root, name), mode, self.group)
            inst.start(candidate)
        except BaseException:
            if self.pending.exists():
                print("Update failed. Rolling back.", file=sys.stderr, flush=True)
                self.rollback()
            elif not inst.pid():
                inst.start()
            raise
        self.finish(tx)
        print("Updated and verified", candidate)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=["update"])
    parser.add_argument(
        "--target", type=Path, default=HERE, help="installed package directory"
    )
    parser.add_argument("--package", type=Path, help="offline package ZIP")
    parser.add_argument("--sha256", help="trusted digest for --package")
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--check", action="store_true", help="check availability without a restart"
    )
    action.add_argument(
        "--recover", action="store_true", help="roll back an interrupted update"
    )
    action.add_argument(
        "--set-backup",
        choices=["yes", "no"],
        help="save this installation's backup preference without installing",
    )
    backup = parser.add_mutually_exclusive_group()
    backup.add_argument(
        "--backup",
        action="store_true",
        default=None,
        help="make a full backup for this update (default)",
    )
    backup.add_argument(
        "--no-backup",
        action="store_false",
        dest="backup",
        default=None,
        help="skip this backup, allowing program-only recovery",
    )
    service = parser.add_mutually_exclusive_group()
    service.add_argument(
        "--systemd", action="store_true", help="packaged blockwart.service"
    )
    service.add_argument("--user-unit", help="systemd user unit")
    args = parser.parse_args()
    if (args.recover or args.set_backup) and (
        args.package or args.sha256 or args.backup is not None
    ):
        parser.error(
            "Use --recover or --set-backup without package or one-time backup flags"
        )
    args.target = root = args.target.resolve(strict=True)
    os.umask(0o077)
    require(
        not (root / ".git").exists()
        and not (root / "Port.txt").is_symlink()
        and not (root / "Access.json").is_symlink()
        and all(
            plain(root, f).is_file()
            for f in [BINARY, "dist/index.html", "tools.json", "run-local.sh"]
        ),
        "Use an installed embedded package, not a checkout",
    )
    require(root.stat().st_uid == os.geteuid(), "Run as the installation owner")
    with lock(root / ".update.lock"):
        update = Update(args)
        if args.recover:
            require(
                not (args.package or args.sha256) and update.pending.is_file(),
                "No interrupted update or unexpected package option",
            )
            update.rollback()
            return
        require(not update.pending.exists(), "Interrupted update. Use update --recover")
        enabled = backup_policy(root, args.backup, args.set_backup)
        print(
            "Saved backup preference" if args.set_backup else "Pre-update backup",
            "yes" if enabled else "no",
            flush=True,
        )
        if not enabled:
            print(
                "WARNING: No catalog or configuration backup. Only program files can be rolled back.",
                flush=True,
            )
        if args.set_backup:
            return
        marker = plain(root, "VERSION")
        current = marker.read_text().strip() if marker.exists() else "0.3.0"
        version(current)
        print("Installed", current, flush=True)
        with tempfile.TemporaryDirectory(prefix="blockwart-stage-") as tmp:
            package = obtain(args, Path(tmp), current)
            if package and not args.check:
                update.apply(Path(tmp), current, *package, backup_enabled=enabled)


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        OSError,
        RuntimeError,
        zipfile.BadZipFile,
        sp.SubprocessError,
        http.client.HTTPException,
        KeyboardInterrupt,
    ) as error:
        sys.exit(f"Update stopped: {error}")
