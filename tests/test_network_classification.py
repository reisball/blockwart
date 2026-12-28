from __future__ import annotations

import json
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Engine, create_engine, event, make_url, text
from sqlalchemy.orm import Session

from blockwart.cli import database as database_cli
from blockwart.db.graph_storage import SOURCE_REVISION
from blockwart.db.migrations import build_alembic_config
from blockwart.models import CatalogObject
from blockwart.services.network_classification import (
    NetworkClassificationError,
    load_network_classification_evidence,
)


def _network_database(pg_url_factory, *, legacy: bool = False) -> tuple[str, Engine]:
    database_url = pg_url_factory()
    if legacy:
        # A JSON null root predates the graph's object-only constraint.
        command.upgrade(build_alembic_config(database_url), SOURCE_REVISION)
    else:
        assert database_cli.main(["--database-url", database_url, "upgrade"]) == 0
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO catalog_objects "
                "(id, kind, label, status, lifecycle, health, data_json) VALUES "
                "('lan', 'network', 'LAN', 'active', 'active', 'unknown', :lan),"
                "('edge', 'network', 'Edge', 'active', 'active', 'unknown', :edge)"
            ),
            {
                "lan": '{"schema_version":1,"network":{"category":"segment"}}',
                "edge": '{"schema_version":1,"network":{"manufacturer":"Example"}}',
            },
        )
    return database_url, engine


def _classification_rows(output: str) -> list[dict]:
    return [
        json.loads(line.removeprefix("network_classification "))
        for line in output.splitlines()
        if line.startswith("network_classification {")
    ]


def test_network_classification_dry_run_fails_closed_without_evidence(
    pg_url_factory,
    capsys,
) -> None:
    database_url, engine = _network_database(pg_url_factory)
    capsys.readouterr()
    try:
        assert database_cli.main(["--database-url", database_url, "networks"]) == 1
        captured = capsys.readouterr()
        rows = _classification_rows(captured.out)
        assert rows == [
            {
                "action": "blocked",
                "blockers": ["missing_category_evidence"],
                "current_category": None,
                "evidence_source": None,
                "label": "Edge",
                "object_ref": "network:edge",
                "target_category": None,
            },
            {
                "action": "none",
                "blockers": [],
                "current_category": "segment",
                "evidence_source": "catalog:data.network.category",
                "label": "LAN",
                "object_ref": "network:lan",
                "target_category": "segment",
            },
        ]
        assert (
                "database_networks_error revision=20261223_0034 mode=dry-run "
            "scanned=2 changed=0 blocked=1 diagnostics=0"
        ) in captured.out
        with engine.connect() as connection:
            stored = connection.execute(
                text("SELECT data_json FROM catalog_objects WHERE id='edge'")
            ).scalar_one()
        assert json.loads(stored) == {
            "schema_version": 1,
            "network": {"manufacturer": "Example"},
        }
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql+psycopg2:///blockwart?host=/definitely-missing",
        "not-a-database-url",
        "postgresql+psycopg2://remote.invalid/blockwart",
    ],
)
def test_network_classification_apply_rejection_precedes_database_inspection(
    database_url: str,
    capsys,
) -> None:
    assert (
        database_cli.main(
            ["--database-url", database_url, "--apply", "networks"]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        captured.err.strip()
        == "network_classification_error=apply_not_available"
    )


def test_network_classification_mapping_is_evidenced_and_still_write_free(
    pg_url_factory,
    tmp_path: Path,
    capsys,
) -> None:
    database_url, engine = _network_database(pg_url_factory)
    capsys.readouterr()
    mapping = tmp_path / "network-mapping.yaml"
    mapping.write_text(
        "\n".join(
            [
                "schema_version: 1",
                "networks:",
                "  - object_id: edge",
                "    target_category: switch",
                "    evidence_source: references/network.md#edge-switch",
            ]
        ),
        encoding="utf-8",
    )
    try:
        assert (
            database_cli.main(
                [
                    "--database-url",
                    database_url,
                    "--mapping",
                    str(mapping),
                    "networks",
                ]
            )
            == 0
        )
        captured = capsys.readouterr()
        rows = _classification_rows(captured.out)
        assert rows[0] == {
            "action": "set_category",
            "blockers": [],
            "current_category": None,
            "evidence_source": "references/network.md#edge-switch",
            "label": "Edge",
            "object_ref": "network:edge",
            "target_category": "switch",
        }
        assert (
                "database_networks_ok revision=20261223_0034 mode=dry-run "
            "scanned=2 changed=1 blocked=0 diagnostics=0"
        ) in captured.out

        assert (
            database_cli.main(
                [
                    "--database-url",
                    database_url,
                    "--mapping",
                    str(mapping),
                    "--apply",
                    "networks",
                ]
            )
            == 1
        )
        assert (
            capsys.readouterr().err.strip()
            == "network_classification_error=apply_not_available"
        )
        with engine.connect() as connection:
            stored = connection.execute(
                text("SELECT data_json FROM catalog_objects WHERE id='edge'")
            ).scalar_one()
        assert "category" not in json.loads(stored)["network"]
    finally:
        engine.dispose()


def test_network_classification_rejects_unknown_mapping_refs(
    pg_url_factory,
    tmp_path: Path,
    capsys,
) -> None:
    database_url, engine = _network_database(pg_url_factory)
    capsys.readouterr()
    mapping = tmp_path / "unknown-network.yaml"
    mapping.write_text(
        "\n".join(
            [
                "schema_version: 1",
                "networks:",
                "  - object_id: not-in-catalog",
                "    target_category: router",
                "    evidence_source: references/network.md#router",
            ]
        ),
        encoding="utf-8",
    )
    try:
        assert (
            database_cli.main(
                [
                    "--database-url",
                    database_url,
                    "--mapping",
                    str(mapping),
                    "networks",
                ]
            )
            == 1
        )
        captured = capsys.readouterr()
        assert "unknown_mapping_ref:network:not-in-catalog" in captured.err
        assert "diagnostics=1" in captured.out
    finally:
        engine.dispose()


def test_network_classification_blocks_malformed_stored_network_data(
    pg_url_factory,
    tmp_path: Path,
    capsys,
) -> None:
    database_url, engine = _network_database(pg_url_factory)
    mapping = tmp_path / "network-mapping.yaml"
    mapping.write_text(
        "\n".join(
            [
                "schema_version: 1",
                "networks:",
                "  - object_id: edge",
                "    target_category: switch",
                "    evidence_source: references/network.md#edge-switch",
            ]
        ),
        encoding="utf-8",
    )
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE catalog_objects SET data_json=:data WHERE id='edge'"),
            {"data": '{"schema_version":1,"network":"not-an-object"}'},
        )
    capsys.readouterr()
    try:
        assert (
            database_cli.main(
                [
                    "--database-url",
                    database_url,
                    "--mapping",
                    str(mapping),
                    "networks",
                ]
            )
            == 1
        )
        captured = capsys.readouterr()
        edge = _classification_rows(captured.out)[0]
        assert edge["action"] == "blocked"
        assert edge["blockers"] == ["invalid_network_data"]
        assert "database_networks_error" in captured.out
    finally:
        engine.dispose()


def test_network_classification_mapping_rejects_boolean_schema_version(
    tmp_path: Path,
) -> None:
    mapping = tmp_path / "boolean-schema-version.yaml"
    mapping.write_text("schema_version: true\nnetworks: []\n", encoding="utf-8")

    with pytest.raises(NetworkClassificationError, match="schema is invalid"):
        load_network_classification_evidence(mapping)


def test_network_classification_blocks_json_null_stored_data(
    pg_url_factory,
    tmp_path: Path,
    capsys,
) -> None:
    database_url, engine = _network_database(pg_url_factory, legacy=True)
    mapping = tmp_path / "network-mapping.yaml"
    mapping.write_text(
        "\n".join(
            [
                "schema_version: 1",
                "networks:",
                "  - object_id: edge",
                "    target_category: switch",
                "    evidence_source: references/network.md#edge-switch",
            ]
        ),
        encoding="utf-8",
    )
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE catalog_objects SET data_json='null' WHERE id='edge'")
        )
    capsys.readouterr()
    try:
        assert (
            database_cli.main(
                [
                    "--database-url",
                    database_url,
                    "--mapping",
                    str(mapping),
                    "networks",
                ]
            )
            == 1
        )
        captured = capsys.readouterr()
        edge = _classification_rows(captured.out)[0]
        assert edge["action"] == "blocked"
        assert edge["blockers"] == ["invalid_network_data"]
        assert "database_networks_error" in captured.out
    finally:
        engine.dispose()


@pytest.mark.parametrize("invalid_category", [[], {}])
def test_network_classification_blocks_unhashable_stored_category(
    pg_url_factory,
    tmp_path: Path,
    capsys,
    invalid_category,
) -> None:
    database_url, engine = _network_database(pg_url_factory)
    mapping = tmp_path / "network-mapping.yaml"
    mapping.write_text(
        "\n".join(
            [
                "schema_version: 1",
                "networks:",
                "  - object_id: edge",
                "    target_category: switch",
                "    evidence_source: references/network.md#edge-switch",
            ]
        ),
        encoding="utf-8",
    )
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE catalog_objects SET data_json=:data WHERE id='edge'"),
            {
                "data": json.dumps(
                    {"schema_version": 1, "network": {"category": invalid_category}}
                )
            },
        )
    capsys.readouterr()
    try:
        assert (
            database_cli.main(
                [
                    "--database-url",
                    database_url,
                    "--mapping",
                    str(mapping),
                    "networks",
                ]
            )
            == 1
        )
        captured = capsys.readouterr()
        edge = _classification_rows(captured.out)[0]
        assert edge["action"] == "blocked"
        assert edge["blockers"] == [
            "invalid_current_category_type",
            "invalid_network_data",
        ]
        assert "database_networks_error" in captured.out
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "target_category_yaml",
    ["[]", "{}"],
)
def test_network_classification_mapping_rejects_container_target_category(
    tmp_path: Path,
    target_category_yaml: str,
) -> None:
    mapping = tmp_path / "container-category.yaml"
    mapping.write_text(
        "\n".join(
            [
                "schema_version: 1",
                "networks:",
                "  - object_id: edge",
                f"    target_category: {target_category_yaml}",
                "    evidence_source: references/network.md#edge-switch",
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(NetworkClassificationError, match="invalid target_category"):
        load_network_classification_evidence(mapping)


def test_network_classification_mapping_rejects_duplicate_yaml_keys(
    tmp_path: Path,
) -> None:
    mapping = tmp_path / "duplicate-key.yaml"
    mapping.write_text(
        "\n".join(
            [
                "schema_version: 1",
                "networks:",
                "  - object_id: edge",
                "    object_id: overwritten",
                "    target_category: switch",
                "    evidence_source: references/network.md#edge-switch",
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(NetworkClassificationError, match="file is invalid"):
        load_network_classification_evidence(mapping)


@pytest.fixture
def network_source(pg_url_factory):
    url, engine = _network_database(pg_url_factory)
    try:
        yield url, engine
    finally:
        engine.dispose()


@pytest.fixture
def edge_mapping(tmp_path: Path) -> Path:
    mapping = tmp_path / "network-mapping.yaml"
    mapping.write_text(
        "schema_version: 1\nnetworks:\n"
        "  - object_id: edge\n"
        "    target_category: switch\n"
        "    evidence_source: references/network.md#edge-switch\n",
        encoding="utf-8",
    )
    return mapping


def _url_with(url: str, **params: str) -> str:
    return make_url(url).update_query_dict(params).render_as_string(hide_password=False)


def _network_state(engine: Engine):
    # Include row versions and revision clocks to catch even same-value rewrites.
    with engine.connect() as connection:
        return (
            connection.execute(text(
                "SELECT xmin::text, * FROM catalog_objects ORDER BY id"
            )).all(),
            connection.execute(text(
                "SELECT xmin::text, * FROM object_revision_clocks ORDER BY object_id"
            )).all(),
            connection.scalar(text("SELECT count(*) FROM audit_events")),
            connection.execute(text(
                "SELECT oid, relname, relkind FROM pg_class "
                "WHERE relnamespace='public'::regnamespace ORDER BY oid"
            )).all(),
            connection.scalar(text("SHOW default_transaction_read_only")),
        )


def _inspect(capsys, url: str, mapping: Path | None = None) -> list[dict]:
    capsys.readouterr()
    args = ["--database-url", url]
    if mapping is not None:
        args.extend(["--mapping", str(mapping)])
    assert database_cli.main([*args, "networks"]) == (0 if mapping else 1)
    captured = capsys.readouterr()
    expected = "database_networks_ok" if mapping else "database_networks_error"
    assert f"{expected} revision=" in captured.out
    assert "database_networks_error=failed" not in captured.err
    rows = _classification_rows(captured.out)
    assert [row["object_ref"] for row in rows] == ["network:edge", "network:lan"]
    return rows


@pytest.mark.parametrize("close_pool", [False, True])
def test_network_classification_preserves_source_and_connection_defaults(
    network_source, edge_mapping, capsys, close_pool: bool
) -> None:
    url, engine = network_source
    before = _network_state(engine)
    if close_pool:
        engine.dispose()
    _inspect(capsys, url, edge_mapping)
    assert _network_state(engine) == before


def test_network_classification_reads_live_commit_without_writes(
    network_source, edge_mapping, capsys
) -> None:
    url, engine = network_source
    with engine.connect() as writer:
        writer.execute(text("UPDATE catalog_objects SET label='Edge Live' WHERE id='edge'"))
        writer.commit()
        before = _network_state(engine)
        assert _inspect(capsys, url, edge_mapping)[0]["label"] == "Edge Live"
        assert _network_state(engine) == before


def test_network_classification_fails_closed_on_exclusive_lock(
    network_source, capsys
) -> None:
    url, engine = network_source
    before = _network_state(engine)
    with engine.connect() as writer:
        writer.execute(text("LOCK TABLE catalog_objects IN ACCESS EXCLUSIVE MODE"))
        writer.execute(text("UPDATE catalog_objects SET label='Uncommitted' WHERE id='lan'"))
        locked = _url_with(url, options="-c lock_timeout=500ms")
        capsys.readouterr()
        assert database_cli.main(["--database-url", locked, "networks"]) == 1
        captured = capsys.readouterr()
        assert "database_networks_error=failed" in captured.err
        assert captured.out == ""
        assert writer.scalar(text("SELECT label FROM catalog_objects WHERE id='lan'")) == (
            "Uncommitted"
        )
        writer.rollback()
    assert _network_state(engine) == before


@pytest.mark.parametrize("change", [False, True])
def test_network_classification_ignores_uncommitted_and_rolled_back_data(
    network_source, capsys, change: bool
) -> None:
    url, engine = network_source
    before = _network_state(engine)
    with engine.connect() as writer:
        writer.execute(text("SELECT 1"))
        if change:
            writer.execute(
                text("UPDATE catalog_objects SET data_json=:data WHERE id='lan'"),
                {"data": '{"schema_version":1,"network":{"category":"router"}}'},
            )
            assert json.loads(writer.scalar(text(
                "SELECT data_json FROM catalog_objects WHERE id='lan'"
            )))["network"]["category"] == "router"
        assert _inspect(capsys, url)[1]["current_category"] == "segment"
        assert _network_state(engine) == before
        writer.rollback()
    assert _inspect(capsys, url)[1]["current_category"] == "segment"
    assert _network_state(engine) == before


def test_network_classification_reads_persisted_commit_after_disconnect(
    network_source, capsys
) -> None:
    url, engine = network_source
    with engine.begin() as writer:
        writer.execute(text("UPDATE catalog_objects SET label='LAN Persist' WHERE id='lan'"))
    engine.dispose()
    before = _network_state(engine)
    assert _inspect(capsys, url)[1]["label"] == "LAN Persist"
    assert _network_state(engine) == before


def test_network_classification_uses_one_snapshot_during_concurrent_commit(
    network_source, capsys
) -> None:
    url, engine = network_source
    committed = False

    def change_during_read(session, instance):
        nonlocal committed
        if not committed and isinstance(instance, CatalogObject):
            with engine.begin() as writer:
                writer.execute(text("UPDATE catalog_objects SET label=label || ' Updated'"))
            committed = True

    event.listen(Session, "loaded_as_persistent", change_during_read)
    try:
        rows = _inspect(capsys, url)
    finally:
        event.remove(Session, "loaded_as_persistent", change_during_read)
    assert committed
    assert [row["label"] for row in rows] == ["Edge", "LAN"]
    assert [row["label"] for row in _inspect(capsys, url)] == ["Edge Updated", "LAN Updated"]


@pytest.mark.parametrize("read_only", ["on", "off"])
@pytest.mark.parametrize("name", ["database with space", "network ?#%"])
def test_network_classification_accepts_encoded_postgresql_urls(
    network_source, edge_mapping, capsys, read_only: str, name: str
) -> None:
    url, engine = network_source
    target = _url_with(
        url, application_name=name, options=f"-c default_transaction_read_only={read_only}"
    )
    before = _network_state(engine)
    _inspect(capsys, target, edge_mapping)
    _inspect(capsys, target)
    assert _network_state(engine) == before


def test_network_classification_accepts_postgresql_uri_without_driver(
    network_source, capsys
) -> None:
    url, engine = network_source
    # Keep the test server's actual host (including a Unix socket) and port.
    target = make_url(url).set(drivername="postgresql")
    before = _network_state(engine)
    _inspect(capsys, target.render_as_string(hide_password=False))
    assert _network_state(engine) == before


def test_network_classification_reads_on_read_only_connection(
    network_source, edge_mapping, capsys
) -> None:
    url, engine = network_source
    target = _url_with(url, options="-c default_transaction_read_only=on")
    reader = create_engine(target)
    try:
        with reader.connect() as connection:
            assert connection.scalar(text("SHOW transaction_read_only")) == "on"
    finally:
        reader.dispose()
    before = _network_state(engine)
    _inspect(capsys, target, edge_mapping)
    assert _network_state(engine) == before
