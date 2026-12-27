"""Integration checks against the same installed graph as the full reference view."""

# ruff: noqa: F811
import json

import pytest
from sqlalchemy.orm import Session
from test_documented_network_paths import inventory  # noqa: F401
from test_graph_transactions import _asset, _seed, graph_engine  # noqa: F401
from test_postgresql_compat_regressions import migrated_pg_engine, pg_database_name  # noqa: F401

from blockwart.db.graph_storage import install_graph_storage
from blockwart.domain.auth import GrantScope, Role
from blockwart.models import CatalogObject, Relationship
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.graph import authorized_graph
from blockwart.services.graph_query import query_graph
from blockwart.services.identity import create_service_account


def test_documented_impact_and_grant_revocation(graph_engine):
    db = graph_engine
    owner = _seed(
        db, _asset("h", "host"), _asset("s", "system"), _asset("a"), _asset("b")
    ).principal
    with Session(db, expire_on_commit=False) as session, session.begin():
        session.add(
            CatalogObject(
                id="p",
                kind="project",
                label="P",
                data_json=json.dumps({"related_assets": ["service:b"]}),
            )
        )
        session.flush()
        for start, relation, end in [
            ("host:h", "hosts", "system:s"),
            ("system:s", "hosts", "service:a"),
            ("service:b", "depends_on", "service:a"),
        ]:
            session.add(Relationship(from_ref=start, relation_type=relation, to_ref=end))
        session.flush()
        viewer = create_service_account(session, login="impact.reader", display_name="Reader")
        for key in ("h", "s", "a", "p", "b"):
            grant = create_object_grant(
                session,
                principal_id=viewer.id,
                object_id=key,
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            )
        grant_id = grant.id
    result = query_graph(db, viewer, "host:h", direction="impact", depth=4)
    assert [n.ref for n in result.nodes] == ["system:s", "service:a", "service:b", "project:p"]
    assert [s.incoming for s in result.paths[-1]] == [False, False, True, True]
    assert not result.truncated and result == query_graph(
        db, owner, "host:h", direction="impact", depth=4
    )
    assert query_graph(db, viewer, "host:h", direction="impact").truncated == ("depth",)
    old = result.nodes[2]
    with Session(db) as session, session.begin():
        assert revoke_object_grant(session, grant_id=grant_id)
    hidden = query_graph(db, viewer, "host:h", direction="impact", depth=4)
    assert hidden.nodes == result.nodes[:2] and not hidden.truncated
    for ref in ("service:b", "service:missing"):
        with pytest.raises(LookupError, match="graph start not found"):
            query_graph(db, viewer, ref)
    with pytest.raises(ValueError, match="stale"):
        query_graph(db, owner, old.ref, expected_revision=old.revision)
    with pytest.raises(ValueError, match="stale"):
        query_graph(db, owner, old.ref, expected_instance="previous")
    with pytest.raises(ValueError, match="relation"):
        query_graph(db, owner, "host:h", relations=("invalid",))


def test_hidden_legacy_sibling_and_no_field_leak(migrated_pg_engine):
    db = migrated_pg_engine
    owner = _seed(db, _asset("a"), _asset("b")).principal
    with Session(db, expire_on_commit=False) as session, session.begin():
        viewer = create_service_account(session, login="nested.reader", display_name="Reader")
        session.add(
            CatalogObject(
                id="p",
                kind="project",
                label="P",
                data_json=json.dumps(
                    {
                        "schema_version": 1,
                        "related_assets": [{"private-key": ["service:a", "service:b"]}],
                    }
                ),
            )
        )
        session.flush()
        for key in ("a", "p"):
            create_object_grant(
                session,
                principal_id=viewer.id,
                object_id=key,
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            )
    with db.begin() as conn:
        install_graph_storage(conn)
    assert not query_graph(db, viewer, "service:a", direction="incoming").paths
    assert not query_graph(db, viewer, "project:p").paths
    full = query_graph(db, owner, "service:a", direction="incoming")
    assert len(full.paths) == 1 and "private-key" not in repr(full)
    assert full.nodes[0].ref == "project:p"


def test_project_records_both_directions(graph_engine):
    from uuid import uuid4

    from sqlalchemy import text

    db = graph_engine
    owner = _seed(db, _asset("svc")).principal
    parent, child = str(uuid4()), str(uuid4())
    with db.begin() as c:
        c.execute(
            text("""
            INSERT INTO catalog_objects(id, instance_id, kind, label, status, data_json)
            VALUES ('pr','p1','project','Project','active','{}')
        """)
        )
        for key, data in [
            (parent, {}),
            (child, {"parent_id": parent, "related_objects": ["service:svc"]}),
        ]:
            c.execute(
                text("""
                INSERT INTO project_records
                (id,project_instance_id,kind,data_json,version,created_at,updated_at)
                VALUES (:id,'p1','item',:raw,1,now(),now())
            """),
                {"id": key, "raw": json.dumps(data)},
            )
    ref = authorized_graph(db, owner)
    for start in ref.nodes:
        for incoming in (True, False):
            result = query_graph(
                db,
                owner,
                start.ref,
                record_id=start.record_id,
                direction="incoming" if incoming else "outgoing",
                depth=1,
            )
            assert set(result.nodes) == {
                e.source if incoming else e.target for e in ref.incident(start, incoming=incoming)
            }
    with pytest.raises(LookupError):
        query_graph(db, owner, "service:svc", record_id=child)
    with db.begin() as c:
        c.execute(text("DELETE FROM catalog_objects WHERE id='pr'"))
        c.execute(
            text("""
            INSERT INTO catalog_objects(id, instance_id, kind, label, status, data_json)
            VALUES ('pr','p2','project','Replacement','active','{}')
        """)
        )
    assert not query_graph(db, owner, "service:svc", direction="incoming").paths
    with pytest.raises(LookupError):
        query_graph(db, owner, "project:pr", record_id=child)


def test_database_ring_and_high_fanout(graph_engine):
    from sqlalchemy import text

    db = graph_engine
    owner = _seed(db, _asset("hub")).principal
    with db.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO catalog_objects
              (id, instance_id, kind, label, status, lifecycle, health, data_json)
            SELECT 'n'||i, md5(i::text), 'service', 'N', 'active', 'active', 'healthy', '{}'
            FROM generate_series(0,999) i
        """)
        )
        conn.execute(
            text("""
            INSERT INTO relationships (from_ref, relation_type, to_ref)
            SELECT 'service:n'||i, 'depends_on','service:hub' FROM generate_series(0,999) i
            UNION ALL
            SELECT 'service:n'||i, 'depends_on','service:n'||((i+1)%100)
            FROM generate_series(0,99) i
        """)
        )
    for _ in range(2):
        star = query_graph(db, owner, "service:hub", direction="incoming")
        assert star.truncated == ("paths",)
        assert [n.ref for n in star.nodes] == sorted(f"service:n{i}" for i in range(1000))[:256]
    with db.begin() as conn:
        conn.execute(text("DELETE FROM relationships WHERE to_ref='service:hub'"))
    ring = query_graph(db, owner, "service:n0", depth=4)
    assert [n.ref for n in ring.nodes] == [f"service:n{i}" for i in range(1, 5)]
    assert ring.truncated == ("depth",)


@pytest.fixture
def session(graph_engine):
    with Session(graph_engine, expire_on_commit=False) as session:
        yield session


def test_routes_not_shortest_paths(graph_engine, session, inventory):
    from blockwart.services.queries import query_network_path
    from blockwart.services.read_access import read_access_for_principal

    _, link = inventory
    link(
        "host:client",
        "routes_via",
        "network:gateway",
        routes=[{"destination": "192.0.2.0/24"}, {"destination": "2001:db8::1/128"}],
    )
    viewer = create_service_account(session, login="route.reader", display_name="Reader")
    for key in ("client", "gateway", "overlay", "router"):
        grant = create_object_grant(
            session, principal_id=viewer.id, object_id=key, role=Role.VIEWER, scope=GrantScope.SELF
        )
    session.commit()

    def resolve(ip):
        return query_network_path(
            session, "client", read_access_for_principal(session, viewer), destination=ip
        )

    def neighbors():
        return {n.ref for n in query_graph(graph_engine, viewer, "host:client", depth=1).nodes}

    assert neighbors() == {"network:gateway", "network:overlay", "service:router"}
    assert resolve("192.0.2.42")["routes"][0]["via_ref"] == "service:router"
    assert resolve("2001:db8::1")["status"] == "ambiguous"
    assert revoke_object_grant(session, grant_id=grant.id)
    session.commit()
    assert neighbors() == {"network:gateway", "network:overlay"}
    for destination in ("192.0.2.42", "2001:db8::1"):
        path = resolve(destination)
        assert path["status"] == "matched"
        assert path["routes"][0]["via_ref"] == "network:gateway"
