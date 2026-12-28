"""Private PostgreSQL rehearsal server and bounded, secret-free client calls."""

from __future__ import annotations

import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from sqlalchemy.engine import make_url

from blockwart.release.errors import ReleaseError
from blockwart.release.runtime import BASE_ENVIRONMENT

CANDIDATE_URL = "postgresql+psycopg2://candidate@/postgres?host=/run/blockwart-pg"
_TLS = {"sslmode", "sslcert", "sslkey", "sslrootcert", "sslcrl"}


def connection_environment(url: str) -> dict[str, str]:
    """Use the same explicit endpoint for the CLI and the application.

    Neither a password nor a DSN is an argv value. In particular never pass
    --dbname a string that libpq could interpret as a second connection string.
    """
    try:
        db = make_url(url)
        if (
            db.drivername not in {"postgresql", "postgresql+psycopg2"}
            or not db.database
            or set(db.query) - _TLS - {"host", "port"}
            or (db.host and "host" in db.query)
            or (db.port and "port" in db.query)
        ):
            raise ValueError
        params = {**db.translate_connect_args(username="user"), **db.query}
        if not params.get("host") or any(
            isinstance(value, tuple) or "\x00" in str(value) for value in params.values()
        ):
            raise ValueError
        return {f"PG{key.upper()}": str(value) for key, value in params.items()}
    except Exception as exc:
        raise ReleaseError("explicit_postgresql_url_required") from exc


def run(
    *command: str,
    gate: str,
    timeout: int,
    url: str | None = None,
    output: BinaryIO | None = None,
    source: BinaryIO | None = None,
) -> None:
    env = dict(BASE_ENVIRONMENT)
    if url:
        env.update(connection_environment(url))
        command = (*command, "--no-password")
    try:
        subprocess.run(
            (shutil.which(command[0]) or command[0], *command[1:]),
            env=env,
            stdin=source if source else subprocess.DEVNULL,
            stdout=output if output else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise ReleaseError(f"{gate}_timeout", gate=gate) from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ReleaseError(f"{gate}_failed", gate=gate) from exc


@contextmanager
def isolated_postgres(*, gate: str, timeout: int) -> Iterator[tuple[Path, str]]:
    """One fresh cluster. Mount ONLY its socket, never PGDATA or the host's socket."""
    initdb = shutil.which("initdb")
    if not initdb:
        raise ReleaseError("postgres_server_tools_required", gate=gate)
    postgres = Path(initdb).with_name("postgres")
    with tempfile.TemporaryDirectory(prefix="blockwart-pg-") as directory:
        root = Path(directory)
        data, socket = root / "data", root / "socket"
        socket.mkdir(mode=0o700)
        run(
            initdb,
            "-D",
            str(data),
            "-U",
            "bootstrap",
            "--encoding=UTF8",
            "--locale=C",
            "--auth-host=reject",
            "--auth-local=trust",
            "--no-sync",
            gate=gate,
            timeout=timeout,
        )
        # Only the unprivileged database owner can connect, including from
        # inside the candidate. Never expose a host PostgreSQL superuser.
        (data / "pg_hba.conf").write_text("local postgres candidate trust\n", encoding="ascii")
        with tempfile.TemporaryFile() as setup:
            setup.write(
                b"CREATE ROLE candidate LOGIN;\nALTER DATABASE postgres OWNER TO candidate;\n"
            )
            setup.seek(0)
            run(
                str(postgres),
                "--single",
                "-D",
                str(data),
                "postgres",
                gate=gate,
                timeout=timeout,
                source=setup,
            )
        with subprocess.Popen(
            [str(postgres), "-D", str(data), "-h", "", "-k", str(socket), "-p", "5432"],
            env=BASE_ENVIRONMENT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as server:
            try:
                url = CANDIDATE_URL.replace("/run/blockwart-pg", str(socket))
                deadline = time.monotonic() + timeout
                while True:
                    if server.poll() is not None or time.monotonic() >= deadline:
                        raise ReleaseError("postgres_start_failed", gate=gate)
                    if (socket / ".s.PGSQL.5432").exists():
                        try:
                            run("psql", "-X", "-c", "SELECT 1", url=url, gate=gate, timeout=timeout)
                            break
                        except ReleaseError:
                            pass
                    time.sleep(0.05)
                yield socket, url
            finally:
                server.send_signal(signal.SIGINT)
                try:
                    server.wait(timeout)
                except subprocess.TimeoutExpired as exc:
                    server.kill()
                    raise ReleaseError("postgres_stop_timeout", gate=gate) from exc
