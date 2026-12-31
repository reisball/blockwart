"""Only disposable PostgreSQL databases; the 0.2 schema is the input, not a mock."""

import json
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_postgresql_compat_regressions import (
    PG_SKIP,
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.db.graph_storage import install_graph_storage
from blockwart.domain.relationships import RelationshipIntegrityError

pytestmark = PG_SKIP

_ASSETS = """
INSERT INTO catalog_objects(id, instance_id, kind, label, status, lifecycle, health, data_json)
VALUES ('h', 'h1', 'host','Host','active','active','healthy','{"extension": null}'),
       ('s', 's1', 'service','Service','active','active','healthy','{}'),
       ('h2', 'h2', 'host','Second','active','active','healthy','{}')
"""
_HOSTS = (
    "INSERT INTO relationships(from_ref,relation_type,to_ref) VALUES ('host:h','hosts','service:s')"
)


@pytest.fixture
def database(migrated_pg_engine):  # noqa: F811
    return migrated_pg_engine


def test_upgrade_preserves_multiple_routes_and_legacy_properties(database):
    routes = {"routes": [{"destination": "192.0.2.0/24"}, {"destination": "2001:db8::/32"}]}
    with database.begin() as conn:
        conn.execute(text(_ASSETS))
        conn.execute(text(_HOSTS))
        conn.execute(
            text(
                "INSERT INTO catalog_objects(id,instance_id,kind,label,status,data_json) "
                "VALUES ('p','p1','project','Old','active','{}')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO relationships(from_ref,relation_type,to_ref,metadata_json) "
                "VALUES ('host:h','routes_via','service:s',:metadata)"
            ),
            {"metadata": json.dumps(routes)},
        )
        install_graph_storage(conn)
    with database.begin() as conn:
        assert conn.execute(
            text(
                "SELECT graph_type,graph_version,graph_properties FROM catalog_objects WHERE id='p'"
            )
        ).one() == ("legacy.v02.project", 3, {})
        assert conn.execute(
            text(
                "SELECT graph_type,graph_version,graph_properties FROM catalog_objects WHERE id='h'"
            )
        ).one() == ("catalog.host", 3, {"extension": None})
        assert conn.execute(
            text(
                "SELECT source_instance_id,target_instance_id,graph_type,graph_properties "
                "FROM relationships ORDER BY id"
            )
        ).all() == [("h1", "s1", "catalog.hosts", {}), ("h1", "s1", "catalog.routes_via", routes)]
        conn.execute(text("UPDATE catalog_objects SET data_json='{}' WHERE id='h'"))
        assert conn.scalar(text("SELECT graph_properties FROM catalog_objects WHERE id='h'")) == {}


@pytest.mark.parametrize(
    "bad",
    [
        "UPDATE graph_types SET definition='{}' WHERE type_key='catalog.host'",
        "DELETE FROM graph_types WHERE type_key='catalog.service'",
        "UPDATE catalog_objects SET graph_version=1 WHERE id='h'",
        "UPDATE catalog_objects SET graph_properties='{}' WHERE id='h'",
        "UPDATE relationships SET target_instance_id='h2'",
        "INSERT INTO relationships(from_ref,relation_type,to_ref)"
        " VALUES ('host:h2','hosts','service:s')",
        "INSERT INTO relationships(from_ref,relation_type,to_ref)"
        " VALUES ('service:s','hosts','host:h')",
        "INSERT INTO relationships(from_ref,relation_type,to_ref)"
        " VALUES ('host:h','unknown','service:s')",
        "INSERT INTO relationships(from_ref,relation_type,to_ref)"
        " VALUES ('host:h','hosts','service:s')",
    ],
)
def test_fresh_graph_rejects_reinterpretation(database, bad):
    with database.begin() as conn:
        install_graph_storage(conn)
        conn.execute(text(_ASSETS))
        conn.execute(text(_HOSTS))
        with pytest.raises(DBAPIError), conn.begin_nested():
            conn.execute(text(bad))


def test_reused_id_cannot_retarget_an_edge(database):
    with database.begin() as conn:
        install_graph_storage(conn)
        conn.execute(text(_ASSETS))
        conn.execute(text(_HOSTS))
    with pytest.raises(IntegrityError), database.begin() as conn:
        conn.execute(text("DELETE FROM catalog_objects WHERE id='s'"))
        conn.execute(
            text(
                "INSERT INTO catalog_objects(id,instance_id,kind"
                ",label,status,lifecycle,health,data_json) "
                "VALUES ('s','new','service','Replacement','active','active','healthy','{}')"
            )
        )
    with database.begin() as conn:
        assert conn.scalar(text("SELECT instance_id FROM catalog_objects WHERE id='s'")) == "s1"


def test_invalid_metadata_and_jsonb_conversion_abort_without_partial_upgrade(database):
    with database.begin() as conn:
        conn.execute(text(_ASSETS))
        conn.execute(
            text(
                "INSERT INTO relationships(from_ref,relation_type,to_ref) "
                "VALUES ('host:h','routes_via','service:s')"
            )
        )
    with pytest.raises(RelationshipIntegrityError), database.begin() as conn:
        install_graph_storage(conn)
    with database.begin() as conn:
        conn.execute(text("DELETE FROM relationships"))
        conn.execute(
            text("UPDATE catalog_objects SET data_json=:value WHERE id='h'"),
            {"value": json.dumps({"extension": "\x00"})},
        )
    with pytest.raises(DBAPIError), database.begin() as conn:
        install_graph_storage(conn)
    with database.begin() as conn:
        assert conn.scalar(text("SELECT to_regclass('graph_types')")) is None
        conn.execute(text("UPDATE catalog_objects SET data_json='{}' WHERE id='h'"))
        install_graph_storage(conn)


def test_declared_extension_does_not_require_new_tables(database):
    spec = json.loads((Path(__file__).parent / "fixtures" / "graph_license.json").read_text())
    edge = spec["edge"]
    with database.begin() as conn:
        install_graph_storage(conn)
        conn.execute(text(_ASSETS))
        for domain, name, declaration in (
            ("node", spec["kind"], spec),
            ("edge", edge["type"], edge),
        ):
            conn.execute(
                text(
                    "INSERT INTO graph_types"
                    " VALUES (:domain,:name,:key,1,CAST(:definition AS jsonb))"
                ),
                dict(
                    domain=domain,
                    name=name,
                    key=declaration["key"],
                    definition=json.dumps(declaration),
                ),
            )
        conn.execute(
            text(
                "INSERT INTO catalog_objects(id,instance_id,kind"
                ",label,status,data_json,graph_type,graph_version) "
                "VALUES ('l','l1','software_license','License','active',:payload,"
                "'example.software_license',1)"
            ),
            {"payload": json.dumps({"product": "Example"})},
        )
        conn.execute(
            text(
                "INSERT INTO relationships(from_ref,relation_type,to_ref,graph_type,graph_version) "
                "VALUES ('software_license:l','licenses','service:s','example.licenses',1)"
            )
        )
        assert conn.execute(
            text("SELECT source_instance_id,target_instance_id FROM relationships")
        ).one() == ("l1", "s1")


def test_bidirectional_plans_on_sparse_graph(database):
    with database.begin() as conn:
        install_graph_storage(conn)
        conn.execute(
            text("""
            INSERT INTO catalog_objects(id,instance_id,kind,label,status,lifecycle,health,data_json)
            SELECT n::text, md5(n::text), 'service','Example','active','active','healthy','{}'
            FROM generate_series(1,2001) n
        """)
        )
        conn.execute(
            text("""
            INSERT INTO relationships(from_ref,relation_type,to_ref)
            SELECT 'service:'||n,'depends_on','service:'||(n+1)
            FROM generate_series(1,2000) n
        """)
        )
        conn.execute(text("ANALYZE relationships"))
        for direction, field in [("forward", "source"), ("reverse", "target")]:
            plan = conn.scalar(
                text(f"""
                EXPLAIN (FORMAT JSON) SELECT source_instance_id,target_instance_id
                FROM relationships WHERE {field}_instance_id=md5('800')
                  AND relation_type='depends_on'
            """)
            )
            assert "graph_" + direction in json.dumps(plan), plan


def test_current_reader_rejects_an_unknown_type_revision(database):
    from blockwart.db.graph_storage import check_graph_types

    with database.begin() as conn:
        install_graph_storage(conn)
        check_graph_types(conn)
        conn.execute(
            text("""
            INSERT INTO graph_types
            SELECT domain,name,type_key,version+1,definition FROM graph_types
            WHERE type_key='catalog.host'
        """)
        )
        with pytest.raises(ValueError, match="unrecognized graph declaration"):
            check_graph_types(conn)


def test_runbook_single_target_and_record_identity(database):
    with database.begin() as conn:
        install_graph_storage(conn)
        conn.execute(text(_ASSETS))
        conn.execute(
            text("""
            INSERT INTO catalog_objects(id,instance_id,kind,label,status,data_json) VALUES
            ('rb','r1','runbook','Ops','active','{"runbook_status": "active"}'),
            ('p','p1','project','Project','active','{"category": "development"}')
        """)
        )
        conn.execute(
            text("""
            INSERT INTO relationships(from_ref,relation_type,to_ref)
            VALUES ('runbook:rb','operations_runbook_for','host:h')
        """)
        )
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(
                text("""
                INSERT INTO relationships(from_ref,relation_type,to_ref)
                VALUES ('runbook:rb','operations_runbook_for','service:s')
            """)
            )
        conn.execute(
            text("""
            INSERT INTO project_records
            (id,project_instance_id,kind,data_json,version,created_at,updated_at)
            VALUES ('a','p1','item','{"kind": "item","title": "Plan"}',1,now(),now())
        """)
        )
        assert conn.execute(
            text("""
            SELECT graph_type,graph_version,graph_properties->>'title'
            FROM project_records WHERE id='a'
        """)
        ).one() == ("project.item", 3, "Plan")
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(text("UPDATE project_records SET project_instance_id='p2' WHERE id='a'"))


def test_storage_installation_preserves_revision_clocks(database):
    def revisions(conn):
        return conn.execute(
            text("""
            SELECT id, c.revision, r.revision
            FROM catalog_objects c JOIN object_revision_clocks r ON c.id=r.object_id
            ORDER BY id
        """)
        ).all()

    with database.begin() as conn:
        conn.execute(text(_ASSETS))
        conn.execute(text("UPDATE catalog_objects SET label='Renamed' WHERE id='h'"))
        before = revisions(conn)
        assert before == [("h", 2, 2), ("h2", 1, 1), ("s", 1, 1)]
        install_graph_storage(conn)
        assert revisions(conn) == before
        conn.execute(text("UPDATE catalog_objects SET label='Changed' WHERE id='h'"))
        assert revisions(conn) == [("h", 3, 3), *before[1:]]


@pytest.mark.parametrize("side", ["source", "target"])
def test_insert_rejects_stale_instance_binding_after_reuse(database, side):
    with database.begin() as conn:
        install_graph_storage(conn)
        conn.execute(text(_ASSETS))
        key = "h" if side == "source" else "s"
        kind = "host" if side == "source" else "service"
        conn.execute(text("DELETE FROM catalog_objects WHERE id=:key"), {"key": key})
        conn.execute(
            text("""
            INSERT INTO catalog_objects(id, instance_id, kind, label, status,
                                        lifecycle, health, data_json)
            VALUES (:key, 'replacement', :kind, 'Replacement', 'active', 'active','healthy', '{}')
        """),
            {"key": key, "kind": kind},
        )
        stmt = text("""
            INSERT INTO relationships(from_ref,relation_type,to_ref,
                                       source_instance_id,target_instance_id)
            VALUES ('host:h','hosts','service:s',:source,:target)
        """)
        bindings = {"source": "h1", "target": "s1"}
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(stmt, bindings)
        bindings[side] = "replacement"
        conn.execute(stmt, bindings)
        assert conn.execute(
            text("SELECT source_instance_id, target_instance_id FROM relationships")
        ).one() == (bindings["source"], bindings["target"])


def test_upgrade_preserves_legacy_endpoint_aliases(database):
    from sqlalchemy.orm import Session

    from blockwart.domain.asset_state import is_asset_kind
    from blockwart.domain.object_schema import BUILTIN_SCHEMAS
    from blockwart.domain.schema_projection import minimal_object_data
    from blockwart.models import CatalogObject
    from blockwart.services.record_integrity import read_catalog_record_data

    originals = {}
    with database.begin() as conn:
        for i, kind in enumerate(sorted(BUILTIN_SCHEMAS)):
            raw = json.dumps(
                {
                    **minimal_object_data(kind),
                    "endpoints": [
                        {"id": "console", "type": "Web", "url": "https://new.example"},
                        {"id": "other", "type": "Web", "url": "https://old.example"},
                    ],
                    "access_methods": [
                        {
                            "id": "login",
                            "type": "admin_web",
                            "endpoint_id": "console",
                            "endpoint": "https://old.example",
                            "auth_mode": "password",
                        }
                    ],
                }
            )
            originals[kind] = raw
            conn.execute(
                text("""
                INSERT INTO catalog_objects(id, instance_id, kind, label, status,
                                           lifecycle,health,provenance_json,data_json)
                VALUES (:kind, :instance, :kind, 'Example', 'active',
                        :lifecycle,:health,'{}',:raw)
            """),
                {
                    "kind": kind,
                    "instance": str(i),
                    "raw": raw,
                    "lifecycle": "active" if is_asset_kind(kind) else None,
                    "health": "healthy" if is_asset_kind(kind) else None,
                },
            )
        install_graph_storage(conn)
    with Session(database) as session:
        for kind, raw in originals.items():
            row = session.get(CatalogObject, kind)
            stored = read_catalog_record_data(row)
            assert stored.record_state == "valid"
            assert stored.data["access_methods"][0]["endpoint"] == "https://new.example"
            assert row.data_json == raw
            assert (
                session.scalar(
                    text("SELECT graph_type FROM catalog_objects WHERE id=:kind"), {"kind": kind}
                )
                == "legacy.v02." + kind
            )


def test_validated_update_promotes_legacy_pin_without_changing_identity(database):
    from sqlalchemy.orm import Session

    from blockwart.schemas.catalog import CatalogObjectIn
    from blockwart.services.catalog import upsert_object

    with database.begin() as conn:
        conn.execute(text(
            "INSERT INTO catalog_objects(id,instance_id,kind,label,status,data_json) "
            "VALUES ('p','p1','project','Old','active','{}')"
        ))
        install_graph_storage(conn)
        with pytest.raises(DBAPIError), conn.begin_nested():
            conn.exec_driver_sql(
                "UPDATE catalog_objects SET data_json='{\"notes\":1}' WHERE id='p'"
            )
        revision = conn.scalar(text("SELECT revision FROM catalog_objects WHERE id='p'"))
    with Session(database) as session, session.begin():
        upsert_object(
            session,
            CatalogObjectIn(
                id="p", kind="project", label="Converted",
                data={"schema_version": 1, "category": "other", "project_status": "planned",
                      "objective": "Preserve identity"},
            ),
            expected_revision=revision,
        )
    with database.connect() as conn:
        assert conn.execute(text(
            "SELECT instance_id, graph_type, revision FROM catalog_objects WHERE id='p'"
        )).one() == ("p1", "catalog.project", revision + 1)
