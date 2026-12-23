from __future__ import annotations

import asyncio
import importlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from click.testing import CliRunner
from ownership_support import prepare_cli_owner
from sqlalchemy import create_engine, text

from blockwart.cli import database as database_cli
from blockwart.cli import import_markdown as import_markdown_cli
from blockwart.cli import seed as seed_cli
from blockwart.cli import start as start_cli
from blockwart.db.migrations import DatabaseMigrationError
from blockwart.db.readiness import DatabaseReadinessError


def test_database_cli_upgrades_then_checks_database(tmp_path: Path, capsys) -> None:
    database_url = f"sqlite:///{tmp_path / 'cli.sqlite3'}"

    assert database_cli.main(["--database-url", database_url, "upgrade"]) == 0
    assert "database_upgrade_ok revision=20261223_0034" in capsys.readouterr().out

    assert database_cli.main(["--database-url", database_url, "check"]) == 0
    assert "database_check_ok revision=20261223_0034" in capsys.readouterr().out

    assert database_cli.main(["--database-url", database_url, "integrity"]) == 0
    assert (
        "database_integrity_ok revision=20261223_0034 diagnostics=0"
        in capsys.readouterr().out
    )

    assert database_cli.main(["--database-url", database_url, "monitoring"]) == 0
    monitoring_output = capsys.readouterr().out
    assert "database_monitoring_ok revision=20261223_0034 mode=dry-run" in (
        monitoring_output
    )
    assert "scanned=0 enabled=0 diagnostics=0" in monitoring_output


@pytest.mark.parametrize("action", ["check", "integrity", "interfaces", "placements"])
def test_database_inspection_never_creates_missing_sqlite_file(
    tmp_path: Path, capsys, action: str
) -> None:
    url = f"sqlite:///{tmp_path / 'missing.sqlite3'}"

    assert database_cli.main(["--database-url", url, action]) == 1
    assert capsys.readouterr().err.strip() == f"database_{action}_error=failed"
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("action", ["check", "integrity", "interfaces", "placements"])
def test_database_inspection_leaves_sqlite_sources_unchanged(
    tmp_path: Path, capsys, action: str
) -> None:
    path = tmp_path / "source.sqlite3"
    database_url = f"sqlite:///{path}"
    assert database_cli.main(["--database-url", database_url, "upgrade"]) == 0
    # A writable engine would switch this source to WAL, even without SQL mutations.
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
    before = path.read_bytes()
    capsys.readouterr()

    for url in (f"sqlite:///{path.as_uri()}?mode=ro&uri=true", database_url):
        path.chmod(0o444 if url != database_url else 0o600)
        assert database_cli.main(["--database-url", url, action]) == 0
        assert f"database_{action}_ok" in capsys.readouterr().out
        assert path.read_bytes() == before
        assert list(tmp_path.iterdir()) == [path]


def test_database_integrity_cli_reports_stable_codes(tmp_path: Path, capsys) -> None:
    database_url = f"sqlite:///{tmp_path / 'invalid-integrity.sqlite3'}"
    assert database_cli.main(["--database-url", database_url, "upgrade"]) == 0
    capsys.readouterr()
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO catalog_objects "
                    "(id, kind, label, status, lifecycle, health, data_json) VALUES "
                    "('runtime-a', 'system', 'Runtime A', "
                    "'active', 'active', 'unknown', '{}'),"
                    "('runtime-b', 'system', 'Runtime B', "
                    "'active', 'active', 'unknown', '{}')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO relationships (from_ref, relation_type, to_ref) "
                    "VALUES ('system:runtime-a', 'hosts', 'system:runtime-b')"
                )
            )
    finally:
        engine.dispose()

    assert database_cli.main(["--database-url", database_url, "integrity"]) == 1
    captured = capsys.readouterr()
    assert "code=invalid_relationship_direction" in captured.err
    assert "database_integrity_ok" not in captured.out


def test_database_interfaces_defaults_to_dry_run_and_requires_apply(
    tmp_path: Path,
    capsys,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'interfaces.sqlite3'}"
    assert database_cli.main(["--database-url", database_url, "upgrade"]) == 0
    capsys.readouterr()
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO catalog_objects "
                    "(id, kind, label, status, lifecycle, health, data_json) VALUES "
                    "('legacy', 'service', 'Legacy', "
                    "'active', 'active', 'unknown', :data_json)"
                ),
                {"data_json": '{"schema_version":1,"endpoints":[]}'},
            )
        assert database_cli.main(
            ["--database-url", database_url, "interfaces"]
        ) == 0
        dry_run = capsys.readouterr().out
        assert "mode=dry-run scanned=1 changed=1 diagnostics=1" in dry_run
        with engine.connect() as connection:
            assert json.loads(
                connection.execute(
                    text("SELECT data_json FROM catalog_objects WHERE id='legacy'")
                ).scalar_one()
            ) == {"schema_version": 1, "endpoints": []}

        assert database_cli.main(
            ["--database-url", database_url, "--apply", "interfaces"]
        ) == 0
        applied = capsys.readouterr().out
        assert "mode=apply scanned=1 changed=1 diagnostics=1" in applied
        with engine.connect() as connection:
            data = json.loads(
                connection.execute(
                    text("SELECT data_json FROM catalog_objects WHERE id='legacy'")
                ).scalar_one()
            )
            assert data["interface"] == {"state": "incomplete"}
    finally:
        engine.dispose()


def test_database_placements_defaults_to_dry_run_and_requires_apply(
    tmp_path: Path,
    capsys,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'placements.sqlite3'}"
    assert database_cli.main(["--database-url", database_url, "upgrade"]) == 0
    capsys.readouterr()
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO catalog_objects "
                    "(id, kind, label, status, lifecycle, health, data_json) VALUES "
                    "('pending', 'service', 'Pending', "
                    "'active', 'active', 'unknown', :data_json)"
                ),
                {"data_json": '{"schema_version":1}'},
            )

        assert database_cli.main(
            ["--database-url", database_url, "placements"]
        ) == 0
        dry_run = capsys.readouterr().out
        assert "placement_unassigned ref=service:pending" in dry_run
        assert "placement_change ref=service:pending action=mark_unassigned" in dry_run
        assert (
            "mode=dry-run scanned=1 changed=1 assigned=0 "
            "unassigned=1 diagnostics=0"
        ) in dry_run
        with engine.connect() as connection:
            assert json.loads(
                connection.execute(
                    text("SELECT data_json FROM catalog_objects WHERE id='pending'")
                ).scalar_one()
            ) == {"schema_version": 1}

        assert database_cli.main(
            ["--database-url", database_url, "--apply", "placements"]
        ) == 0
        applied = capsys.readouterr().out
        assert (
            "mode=apply scanned=1 changed=1 assigned=0 "
            "unassigned=1 diagnostics=0"
        ) in applied
        with engine.connect() as connection:
            data = json.loads(
                connection.execute(
                    text("SELECT data_json FROM catalog_objects WHERE id='pending'")
                ).scalar_one()
            )
            assert data["placement"]["state"] == "unassigned"
    finally:
        engine.dispose()


def test_database_cli_redacts_migration_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
) -> None:
    def fail_upgrade(_database_url: str | None = None) -> str:
        raise DatabaseMigrationError("sensitive detail")

    monkeypatch.setattr(database_cli, "upgrade_database", fail_upgrade)

    assert database_cli.main(["upgrade"]) == 1
    captured = capsys.readouterr()
    assert captured.err.strip() == "database_upgrade_error=failed"
    assert "sensitive" not in captured.err


def test_markdown_create_schema_uses_alembic(
    tmp_path: Path,
    capsys,
) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                "| Migration Demo | Service | 192.0.2.42:443 | ✅ | Web | none | Demo | - | - |",
            ]
        ),
        encoding="utf-8",
    )
    database_url = f"sqlite:///{tmp_path / 'markdown.sqlite3'}"
    owner_login = prepare_cli_owner(database_url)

    assert (
        import_markdown_cli.main(
            [
                "--database-url",
                database_url,
                "--tools",
                str(tools_path),
                "--references-root",
                str(tmp_path),
                "--create-schema",
                "--apply",
                "--owner-login",
                owner_login,
            ]
        )
        == 0
    )
    assert "markdown_import_applied objects=1" in capsys.readouterr().out

    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == (
            "20261223_0034"
        )
    engine.dispose()


def test_markdown_network_mapping_fails_before_schema_write_then_applies(
    tmp_path: Path,
    capsys,
) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        "\n".join(
            [
                "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                (
                    "| Edge Router | Network | 192.0.2.1:443 | ✅ | Web | none | "
                    "Pilot edge | [Details](references/edge.md) | - |"
                ),
            ]
        ),
        encoding="utf-8",
    )
    mapping_path = tmp_path / "network-mapping.yaml"
    mapping_path.write_text(
        "\n".join(
            [
                "schema_version: 1",
                "networks:",
                "  - object_id: edge-router",
                "    target_category: router",
                "    evidence_source: references/edge.md#role",
            ]
        ),
        encoding="utf-8",
    )
    database_path = tmp_path / "network-import.sqlite3"
    database_url = f"sqlite:///{database_path}"
    base_args = [
        "--database-url",
        database_url,
        "--tools",
        str(tools_path),
        "--references-root",
        str(tmp_path),
        "--create-schema",
        "--apply",
    ]

    assert import_markdown_cli.main(base_args) == 1
    captured = capsys.readouterr()
    assert not database_path.exists()
    assert (
        "markdown_import_network_diagnostic "
        "code=missing_category_evidence:network:edge-router"
    ) in captured.err
    assert "markdown_import_error=network_classification_failed" in captured.err

    owner_login = prepare_cli_owner(database_url)
    assert (
        import_markdown_cli.main(
            [
                *base_args,
                "--network-mapping",
                str(mapping_path),
                "--owner-login",
                owner_login,
            ]
        )
        == 0
    )
    assert "markdown_import_applied objects=1" in capsys.readouterr().out

    engine = create_engine(database_url)
    with engine.connect() as connection:
        data_json = connection.execute(
            text("SELECT data_json FROM catalog_objects WHERE id='edge-router'")
        ).scalar_one()
    engine.dispose()
    assert json.loads(data_json)["network"]["category"] == "router"


@pytest.mark.parametrize(
    ("cli_module", "argv", "expected_error"),
    [
        (
            seed_cli,
            ["--seed", "seeds/pilot_objects.yaml", "--create-schema"],
            "seed_error=database_migration_failed",
        ),
        (
            import_markdown_cli,
            [
                "--tools",
                "TOOLS.md",
                "--references-root",
                ".",
                "--create-schema",
                "--apply",
            ],
            "markdown_import_error=database_migration_failed",
        ),
    ],
)
def test_import_clis_redact_migration_failure(
    cli_module,
    argv: list[str],
    expected_error: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
) -> None:
    if cli_module is import_markdown_cli:
        tools_path = tmp_path / "TOOLS.md"
        tools_path.write_text(
            "\n".join(
                [
                    "| System | Typ | IP:Port | Status | Access | Auth | Nutzung | Ref | Skill |",
                    "|--------|-----|---------|--------|--------|------|---------|-----|-------|",
                ]
            ),
            encoding="utf-8",
        )
        argv = [
            "--tools",
            str(tools_path),
            "--references-root",
            str(tmp_path),
            "--create-schema",
            "--apply",
        ]

    def fail_upgrade(_database_url: str | None = None) -> str:
        raise DatabaseMigrationError("sensitive migration detail")

    monkeypatch.setattr(cli_module, "upgrade_database", fail_upgrade)

    assert cli_module.main(argv) == 1
    captured = capsys.readouterr()
    assert captured.err.strip() == expected_error
    assert "sensitive" not in captured.err


def test_startup_upgrades_before_exec(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, object]] = []

    def record_upgrade() -> str:
        calls.append(("upgrade", None))
        return "20260724_0004"

    def record_exec(file: str, args: list[str]) -> None:
        calls.append(("exec", (file, args)))
        raise RuntimeError("stop after proof")

    def record_readiness(_settings) -> None:
        calls.append(("readiness", None))

    monkeypatch.setattr(start_cli, "upgrade_database", record_upgrade)
    monkeypatch.setattr(start_cli, "check_database_readiness", record_readiness)
    monkeypatch.setattr(os, "execv", record_exec)

    with pytest.raises(RuntimeError, match="stop after proof"):
        start_cli.main()

    assert calls == [
        ("upgrade", None),
        ("readiness", None),
        ("exec", (start_cli.UVICORN_COMMAND[0], start_cli.UVICORN_COMMAND)),
    ]


def test_startup_launcher_preserves_raw_peer_across_uvicorn_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uvicorn_main = importlib.import_module("uvicorn.main")
    configs = []
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)

    def capture_server_config(server) -> None:
        configs.append(server.config)
        server.started = True

    monkeypatch.setattr(uvicorn_main.Server, "run", capture_server_config)

    result = CliRunner().invoke(uvicorn_main.main, start_cli.UVICORN_COMMAND[3:])

    assert result.exit_code == 0, result.output
    assert len(configs) == 1
    config = configs[0]
    assert config.proxy_headers is False

    observed_clients: list[tuple[str, int] | None] = []

    async def recorder(scope, receive, send) -> None:
        observed_clients.append(scope["client"])
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def invoke_loaded_app() -> None:
        config.app = recorder
        config.load()
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/v1/objects",
            "raw_path": b"/api/v1/objects",
            "query_string": b"",
            "root_path": "",
            "headers": [
                (b"x-forwarded-for", b"198.51.100.8"),
                (b"x-forwarded-for", b"203.0.113.9"),
            ],
            "client": ("127.0.0.1", 54321),
            "server": ("127.0.0.1", 8000),
            "state": {},
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(_message) -> None:
            return None

        await config.loaded_app(scope, receive, send)

    asyncio.run(invoke_loaded_app())
    assert observed_clients == [("127.0.0.1", 54321)]


def test_startup_aborts_before_exec_on_migration_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
) -> None:
    def fail_upgrade() -> str:
        raise DatabaseMigrationError("sensitive database detail")

    def forbidden_exec(_file: str, _args: list[str]) -> None:
        raise AssertionError("uvicorn must not start")

    monkeypatch.setattr(start_cli, "upgrade_database", fail_upgrade)
    monkeypatch.setattr(os, "execv", forbidden_exec)

    assert start_cli.main() == 1
    captured = capsys.readouterr()
    assert captured.err.strip() == "startup_error=database_migration_failed"
    assert "sensitive" not in captured.err


@pytest.mark.parametrize(
    "error_code",
    ["owner_catalog_empty", "owner_coverage_incomplete", "catalog_owner_missing"],
)
def test_startup_aborts_before_exec_on_owner_invariant_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    error_code: str,
) -> None:
    monkeypatch.setattr(start_cli, "upgrade_database", lambda: "20260731_0011")

    def fail_readiness(_settings) -> None:
        raise DatabaseReadinessError(
            error_code,
            checks={"authorization": "error"},
        )

    monkeypatch.setattr(start_cli, "check_database_readiness", fail_readiness)
    monkeypatch.setattr(
        os,
        "execv",
        lambda *_args: (_ for _ in ()).throw(AssertionError("uvicorn must not start")),
    )

    assert start_cli.main() == 1
    assert capsys.readouterr().err.strip() == f"startup_error={error_code}"


def test_inspection_follows_database_symlink_to_live_wal(tmp_path: Path) -> None:
    from blockwart.db.session import build_read_only_engine

    path = tmp_path / "source.sqlite3"
    alias = tmp_path / "alias.sqlite3"
    alias.symlink_to(path)
    with closing(sqlite3.connect(path)) as writer:
        writer.execute("CREATE TABLE example (value INTEGER)")
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO example VALUES (42)")
        writer.commit()
        wal = tmp_path / "source.sqlite3-wal"
        before = (path.read_bytes(), wal.read_bytes())
        engine = build_read_only_engine(f"sqlite:///{alias}")
        try:
            with engine.connect() as reader:
                assert reader.scalar(text("SELECT value FROM example")) == 42
        finally:
            engine.dispose()
        assert (path.read_bytes(), wal.read_bytes()) == before


def test_snapshot_uri_escapes_literal_percent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tempfile

    from blockwart.db.session import build_read_only_engine

    directory = tmp_path / "temporary%20directory"
    directory.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    path = tmp_path / "source.sqlite3"
    with closing(sqlite3.connect(path)) as writer:
        writer.execute("CREATE TABLE example (value INTEGER)")
        writer.execute("INSERT INTO example VALUES (42)")
        writer.commit()
    engine = build_read_only_engine(f"sqlite:///{path}")
    try:
        with engine.connect() as reader:
            assert reader.scalar(text("SELECT value FROM example")) == 42
    finally:
        engine.dispose()
    assert not list(directory.iterdir())
