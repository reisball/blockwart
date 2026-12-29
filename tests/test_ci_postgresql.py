"""Require explicit disposable test inputs, never the application's catalog."""

import os
import runpy
import shutil
import subprocess
from pathlib import Path

import pytest

CI = Path(__file__).resolve().parents[1] / "scripts" / "ci"
disposable_database = runpy.run_path(str(CI / "package_database.py"))["disposable_database"]


@pytest.mark.parametrize("script", ["run-tests.sh", "package-smoke.sh"])
def test_no_runtime_database_fallback(script, tmp_path):
    env = dict(os.environ, BLOCKWART_DATABASE_URL="postgresql://app@localhost/catalog")
    env.pop("BLOCKWART_TEST_PG_URL", None)
    result = subprocess.run(
        ["bash", str(CI / script)], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=5
    )
    assert result.returncode != 0
    assert "BLOCKWART_TEST_PG_URL" in result.stderr
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "url",
    [
        "sqlite:///offline.db",
        "postgresql://tester@db.example.org/test",
        "postgresql://tester@localhost/test?host=db.example.org",
        "postgresql://tester@localhost/test?service=other",
    ],
)
def test_wheel_database_requires_local_postgresql(monkeypatch, url):
    monkeypatch.setenv("BLOCKWART_TEST_PG_URL", url)
    with pytest.raises(ValueError, match="explicit local disposable PostgreSQL"):
        with disposable_database():
            pytest.fail("unexpected database created")


def test_full_proof_uses_matching_native_postgresql(alembic_database):
    with alembic_database.engine.connect() as connection:
        assert connection.dialect.server_version_info[0] == 17

    # Exercise the read-only path of the same preflight used by GitHub Actions.
    result = subprocess.run(
        [str(CI / "pg-client.sh")], capture_output=True, text=True, timeout=15, check=True
    )
    native = Path(result.stdout.strip())
    for tool in ("pg_dump", "pg_restore", "psql", "initdb", "postgres"):
        assert shutil.which(tool) == str(native / tool)
        assert f"{tool} (PostgreSQL) 17." in result.stderr
    for tool in ("pg_dump", "pg_restore"):
        help_text = subprocess.check_output([tool, "--help"], text=True, timeout=5)
        assert "--restrict-key=" in help_text
