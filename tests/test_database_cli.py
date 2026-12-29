from __future__ import annotations

import asyncio
import importlib
import json
import os
from pathlib import Path

import pytest
from alembic import command
from click.testing import CliRunner
from ownership_support import prepare_cli_owner
from sqlalchemy import create_engine, inspect, make_url, text

from blockwart.cli import database as database_cli
from blockwart.cli import import_markdown as import_markdown_cli
from blockwart.cli import seed as seed_cli
from blockwart.cli import start as start_cli
from blockwart.db.graph_storage import SOURCE_REVISION
from blockwart.db.migrations import DatabaseMigrationError, build_alembic_config
from blockwart.db.readiness import DatabaseReadinessError


def test_database_cli_upgrades_then_checks_database(pg_url_factory, capsys) -> None:
    database_url = pg_url_factory()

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
def test_database_inspection_never_creates_missing_database(
    alembic_database, capsys, action: str
) -> None:
    url = make_url(alembic_database.database_url)
    name = f"{url.database}_missing"
    missing = url.set(database=name).render_as_string(hide_password=False)
    exists = text("SELECT 1 FROM pg_database WHERE datname=:name")
    with alembic_database.engine.connect() as connection:
        assert connection.scalar(exists, {"name": name}) is None
        assert database_cli.main(["--database-url", missing, action]) == 1
        assert capsys.readouterr().err.strip() == f"database_{action}_error=failed"
        assert connection.scalar(exists, {"name": name}) is None


def _source_state(engine):
    """Include tuple versions to catch rewrites, not just changed values."""
    with engine.connect() as connection:
        quote = connection.dialect.identifier_preparer.quote_identifier
        relations = connection.execute(text(
            "SELECT oid, relfilenode, relname, relkind, reloptions FROM pg_class "
            "WHERE relnamespace='public'::regnamespace ORDER BY oid"
        )).all()
        contents = {
            name: connection.execute(text(
                f"SELECT xmin::text, * FROM public.{quote(name)} ORDER BY ctid"
            )).all()
            for _, _, name, kind, _ in relations if kind == "r"
        }
        sequences = connection.execute(text(
            "SELECT sequencename, last_value FROM pg_sequences "
            "WHERE schemaname='public' ORDER BY sequencename"
        )).all()
        return relations, contents, sequences


@pytest.mark.parametrize("action", ["check", "integrity", "interfaces", "placements"])
def test_database_inspection_leaves_postgresql_sources_unchanged(
    alembic_database, capsys, action: str
) -> None:
    url = make_url(alembic_database.database_url)
    read_only = url.update_query_dict({"options": "-c default_transaction_read_only=on"})
    before = _source_state(alembic_database.engine)
    for target in (read_only, url):
        assert database_cli.main(
            ["--database-url", target.render_as_string(hide_password=False), action]
        ) == 0
        assert f"database_{action}_ok" in capsys.readouterr().out
        assert _source_state(alembic_database.engine) == before


def test_database_integrity_cli_reports_stable_codes(pg_url_factory, capsys) -> None:
    database_url = pg_url_factory()
    # Invalid directions are only representable before graph endpoint enforcement.
    command.upgrade(build_alembic_config(database_url), SOURCE_REVISION)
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
    pg_url_factory,
    capsys,
) -> None:
    database_url = pg_url_factory()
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
    pg_url_factory,
    capsys,
) -> None:
    database_url = pg_url_factory()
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
    pg_url_factory,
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
    database_url = pg_url_factory()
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
    pg_url_factory,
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
    database_url = pg_url_factory()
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
    engine = create_engine(database_url)
    try:
        assert inspect(engine).get_table_names() == []
    finally:
        engine.dispose()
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


@pytest.mark.parametrize("settings, expected", [
    ({"MONITORING_CONNECT_TIMEOUT_MS": "6000", "MONITORING_TOTAL_TIMEOUT_MS": "5000"},
     "invalid_settings"),
    ({"MONITORING_TOTAL_TIMEOUT_MS": "9001", "MONITORING_LEASE_SECONDS": "10"},
     "invalid_settings"),
    ({"MONITORING_LEASE_SECONDS": "invalid-input"}, "invalid_settings"),
    ({"DATABASE_URL": ""}, "configure_postgresql"),
    ({"DATABASE_URL": "sqlite:///unsupported.db"}, "configure_postgresql"),
    ({"DATABASE_URL": "postgresql://db.invalid:invalid-input/app"}, "configure_postgresql"),
    ({"SQLITE_WAL_ENABLED": "1"}, "configure_postgresql"),
])
def test_startup_rejects_bad_settings_before_readiness(monkeypatch, capsys, settings, expected):
    monkeypatch.setenv("BLOCKWART_DATABASE_URL", "postgresql:///example")
    for key, value in settings.items():
        monkeypatch.setenv("BLOCKWART_" + key, value)
    monkeypatch.setattr(start_cli, "check_database_readiness", lambda *_: pytest.fail("readiness"))
    monkeypatch.setattr(os, "execv", lambda *_: pytest.fail("server launch"))
    assert start_cli.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(f"startup_error={expected} ")
    assert "invalid-input" not in captured.err
    if expected == "invalid_settings":
        assert "migrate-graph" not in captured.err
        assert "SQLITE" not in captured.err
        if "MONITORING_TOTAL_TIMEOUT_MS" in settings:
            assert "monitoring" in captured.err
    else:
        assert "BLOCKWART_DATABASE_URL" in captured.err


def test_startup_checks_readiness_before_exec(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, object]] = []

    def record_exec(file: str, args: list[str]) -> None:
        calls.append(("exec", (file, args)))
        raise RuntimeError("stop after proof")

    def record_readiness(_settings) -> None:
        calls.append(("readiness", None))

    monkeypatch.setattr(start_cli, "check_database_readiness", record_readiness)
    monkeypatch.setattr(os, "execv", record_exec)

    with pytest.raises(RuntimeError, match="stop after proof"):
        start_cli.main()

    assert calls == [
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


def test_startup_aborts_without_auto_migration(
    monkeypatch: pytest.MonkeyPatch, pg_url_factory, capsys,
) -> None:
    from blockwart.config import Settings

    url = pg_url_factory()
    monkeypatch.setattr(start_cli, "get_settings", lambda: Settings(database_url=url))

    def forbidden_exec(_file: str, _args: list[str]) -> None:
        raise AssertionError("uvicorn must not start")

    monkeypatch.setattr(os, "execv", forbidden_exec)
    assert start_cli.main() == 1
    assert capsys.readouterr().err.strip() == "startup_error=schema_revision_mismatch"
    engine = create_engine(url)
    try:
        assert inspect(engine).get_table_names() == []
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "error_code",
    ["owner_catalog_empty", "owner_coverage_incomplete", "catalog_owner_missing"],
)
def test_startup_aborts_before_exec_on_owner_invariant_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    error_code: str,
) -> None:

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


def test_inspection_sees_live_commits_via_alternate_url(alembic_database) -> None:
    from blockwart.db.session import build_read_only_engine

    url = make_url(alembic_database.database_url)
    alias = url.update_query_dict({"application_name": "inspection alias"})
    with alembic_database.engine.connect() as writer:
        writer.execute(text("CREATE TABLE example (value INTEGER)"))
        writer.execute(text("INSERT INTO example VALUES (42)"))
        writer.commit()
        before = _source_state(alembic_database.engine)
        engine = build_read_only_engine(alias.render_as_string(hide_password=False))
        try:
            with engine.connect() as reader:
                assert reader.scalar(text("SELECT value FROM example")) == 42
        finally:
            engine.dispose()
        assert _source_state(alembic_database.engine) == before


def test_inspection_url_preserves_literal_percent(alembic_database) -> None:
    from blockwart.db.session import build_read_only_engine

    url = make_url(alembic_database.database_url)
    alias = url.update_query_dict({"application_name": "temporary%20directory"})
    before = _source_state(alembic_database.engine)
    engine = build_read_only_engine(alias.render_as_string(hide_password=False))
    try:
        with engine.connect() as reader:
            assert reader.scalar(text("SHOW application_name")) == "temporary%20directory"
            assert reader.scalar(text("SELECT current_database()")) == url.database
            assert reader.scalar(text("SELECT version_num FROM alembic_version")) == (
                SOURCE_REVISION
            )
    finally:
        engine.dispose()
    assert _source_state(alembic_database.engine) == before
