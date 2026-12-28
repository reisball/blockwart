"""Current authorized relationships on the installed 0.3 schema."""

# ruff: noqa: F811
import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from sqlalchemy.orm import Session, sessionmaker
from test_graph_transactions import _asset, _seed, graph_engine  # noqa: F401
from test_postgresql_compat_regressions import migrated_pg_engine, pg_database_name  # noqa: F401
from test_project_management import act, evidence, make, requirement
from test_project_records import project  # noqa: F401

from blockwart.domain.auth import GrantScope, Role
from blockwart.models import Relationship
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.graph import authorized_graph
from blockwart.services.identity import create_service_account


@pytest.fixture
def alembic_session_factory(graph_engine):
    return sessionmaker(bind=graph_engine, autoflush=False)


def test_hidden_bridge_and_revoke(graph_engine):
    owner = _seed(graph_engine, *[_asset(k) for k in ("consumer", "bridge", "provider")]).principal
    with Session(graph_engine, expire_on_commit=False) as session, session.begin():
        viewer = create_service_account(session, login="limited.reader", display_name="Reader")
        for key in ("consumer", "provider", "bridge"):
            create_object_grant(
                session,
                principal_id=viewer.id,
                object_id=key,
                role=Role.DISCOVERER if key == "bridge" else Role.VIEWER,
                scope=GrantScope.SELF,
            )
        for start, end in [("consumer", "bridge"), ("bridge", "provider")]:
            session.add(
                Relationship(
                    from_ref="service:" + start, to_ref="service:" + end, relation_type="depends_on"
                )
            )
    limited = authorized_graph(graph_engine, viewer)
    assert len(limited.nodes) == 2 and not limited.edges
    full = authorized_graph(graph_engine, owner)
    assert len(full.edges) == 2
    middle = next(n for n in full.nodes if n.ref == "service:bridge")
    assert full.incident(middle, incoming=True)[0].inverse == "catalog.required_by"
    assert full.incident(middle)[0].target.ref == "service:provider"
    with Session(graph_engine) as session, session.begin():
        grant_id = create_object_grant(
            session,
            principal_id=viewer.id,
            object_id="bridge",
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        ).id
    current = authorized_graph(graph_engine, viewer)
    previous = middle
    full = authorized_graph(graph_engine, owner)
    middle = next(n for n in full.nodes if n.ref == previous.ref)
    assert middle.instance == previous.instance and middle.revision == previous.revision + 1
    assert not current.incident(previous)
    assert current.edges == full.edges
    with Session(graph_engine) as session, session.begin():
        assert revoke_object_grant(session, grant_id=grant_id)
    again = authorized_graph(graph_engine, viewer)
    assert not any(n.instance == previous.instance for n in again.nodes)
    assert not again.edges and again.scope != current.scope and middle not in again.nodes


def test_project_evidence_and_visible_backlink(graph_engine, project, root_client, root_state):
    c, s = root_client, root_state
    req = requirement(c, s)
    proof = evidence(c, s, req)
    task = make(
        c,
        s,
        "Do work",
        related_objects=["host:existing-object"],
        relations=[{"relation": "implements", "target_id": req["id"]}],
    )
    with Session(graph_engine, expire_on_commit=False) as session, session.begin():
        viewer = create_service_account(
            session, login="project.reader", display_name="Project reader"
        )
        create_object_grant(
            session,
            principal_id=viewer.id,
            object_id=project,
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
    before = authorized_graph(graph_engine, viewer)
    assert len(before.nodes) == 4 and "existing-object" not in repr(before)
    assert len([e for e in before.edges if e.relation == "project.contains"]) == 3
    target = next(n for n in before.nodes if n.record_id == req["id"])
    by_kind = {e.relation: e for e in before.incident(target, incoming=True)}
    assert by_kind["project.implements"].source.record_id == task["id"]
    binding = by_kind["project.evidence_binding"]
    assert binding.source.record_id == proof["id"]
    assert binding.requirement_revision == req["requirement_revision"]
    assert binding.criteria == ("component",)
    assert "example.org" not in repr(before)
    with Session(graph_engine) as session, session.begin():
        create_object_grant(
            session,
            principal_id=viewer.id,
            object_id="existing-object",
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
    assert act(c, s, task, changes={"title": "Updated"}).status_code == 200
    assert act(c, s, task, changes={"title": "Lost"}).status_code == 412
    after = authorized_graph(graph_engine, viewer)
    host = next(n for n in after.nodes if n.ref == "host:existing-object")
    (backlink,) = after.incident(host, incoming=True)
    assert backlink.origin.revision == 2 and backlink.field == "data.related_objects[0]"


def test_document_retains_pinned_target_and_is_not_evidence(
    graph_engine, project, root_client, root_state
):
    from test_project_records import _save

    c, s = root_client, root_state
    task = make(c, s, "Baseline")
    page = _save(
        c,
        s,
        {
            "kind": "page",
            "title": "Note",
            "body": "A note",
            "relations": [{"relation": "documents", "target_id": task["id"]}],
        },
    ).json()["record"]
    assert act(c, s, task, changes={"title": "Next revision"}).status_code == 200
    with Session(graph_engine, expire_on_commit=False) as session, session.begin():
        viewer = create_service_account(session, login="doc.reader", display_name="Reader")
        create_object_grant(
            session,
            principal_id=viewer.id,
            object_id=project,
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
    graph = authorized_graph(graph_engine, viewer)
    doc = next(n for n in graph.nodes if n.record_id == page["id"])
    (edge,) = graph.incident(doc)
    assert edge.relation == "project.documents" and edge.inverse == "project.documented_by"
    assert edge.target_version == 1 and edge.target.revision == 2
    assert edge.requirement_revision is None and not edge.criteria


def test_only_declared_reference_paths_include_occurrences(graph_engine):
    import json

    from blockwart.models import CatalogObject

    owner = _seed(graph_engine, _asset("source"), _asset("target")).principal
    with Session(graph_engine) as session, session.begin():
        session.get(CatalogObject, "source").data_json = json.dumps(
            {
                "schema_version": 1,
                "related_services": ["service:target", "service:target"],
                "description": "service:target",
                "dependencies": {"downstream": ["service:target"]},
            }
        )
    graph = authorized_graph(graph_engine, owner)
    source = next(n for n in graph.nodes if n.ref == "service:source")
    assert [e.field for e in graph.incident(source)] == [
        "data.related_services[0]",
        "data.related_services[1]",
    ]
    (incoming,) = graph.incident(source, incoming=True)
    assert incoming.origin == source and incoming.field == "data.dependencies.downstream[0]"
    with Session(graph_engine) as session, session.begin():
        session.add(
            Relationship(from_ref="service:target", relation_type="depends_on", to_ref=source.ref)
        )
    refreshed = authorized_graph(graph_engine, owner)
    (canonical,) = refreshed.incident(source, incoming=True)
    assert canonical.field == "relationship" and canonical.relation == "catalog.depends_on"


def test_replacement_project_excludes_old_backlinks(graph_engine, project, root_client, root_state):
    from test_project_records import _auth, _etag

    from blockwart.models import Principal
    from blockwart.services.identity import principal_context

    c, s = root_client, root_state
    old = make(c, s, "Original", related_objects=["host:existing-object"])
    with Session(graph_engine) as session:
        owner = principal_context(session.get(Principal, s["owner_id"]))
    before = authorized_graph(graph_engine, owner)
    original = next(n for n in before.nodes if n.record_id == old["id"])
    assert before.incident(original)[0].target.ref == "host:existing-object"
    token = s["owner_token"]
    assert (
        c.delete(
            f"/api/v1/objects/{project}", headers={**_auth(token), "If-Match": _etag(c, s)}
        ).status_code
        == 200
    )
    response = c.post(
        "/api/v1/roots",
        headers=_auth(token, key="recreate-graph-project"),
        json={
            "id": project,
            "kind": "project",
            "label": "Replacement",
            "data": {
                "schema_version": 1,
                "category": "implementation",
                "project_status": "planned",
            },
        },
    )
    assert response.status_code == 201, response.text
    current = make(c, s, "Replacement")
    after = authorized_graph(graph_engine, owner)
    new = next(n for n in after.nodes if n.record_id == current["id"])
    assert new.instance != original.instance and original not in after.nodes
    assert old["id"] not in repr(after)
    host = next(n for n in after.nodes if n.ref == "host:existing-object")
    assert not after.incident(host, incoming=True)


def test_catalog_direction_and_route_metadata_stay_separate(graph_engine):
    import json

    from blockwart.models import CatalogObject

    owner = _seed(graph_engine, _asset("origin", "host"), _asset("gateway")).principal
    with Session(graph_engine) as session, session.begin():
        session.add_all(
            [
                CatalogObject(
                    id="ops", label="Ops", kind="runbook", data_json='{"schema_version":1}'
                ),
                CatalogObject(
                    id="vpn",
                    label="Overlay",
                    kind="network",
                    lifecycle="active",
                    health="healthy",
                    status="active",
                    data_json='{"schema_version":1}',
                ),
            ]
        )
        session.flush()
        for source, relation, target, metadata in [
            ("host:origin", "hosts", "service:gateway", {}),
            ("runbook:ops", "operations_runbook_for", "host:origin", {}),
            (
                "host:origin",
                "routes_via",
                "service:gateway",
                {"routes": [{"destination": "192.0.2.0/24"}, {"destination": "2001:db8::/32"}]},
            ),
            ("host:origin", "member_of", "network:vpn", {"memberships": [{"interface": "tun0"}]}),
        ]:
            session.add(
                Relationship(
                    from_ref=source,
                    relation_type=relation,
                    to_ref=target,
                    metadata_json=json.dumps(metadata),
                )
            )
    graph = authorized_graph(graph_engine, owner)
    origin = next(n for n in graph.nodes if n.ref == "host:origin")
    assert {e.relation: e.inverse for e in graph.incident(origin)} == {
        "catalog.hosts": "catalog.hosted_by",
        "catalog.routes_via": "catalog.routes_for",
        "catalog.member_of": "catalog.has_member",
    }
    (incoming,) = graph.incident(origin, incoming=True)
    assert incoming.inverse == "catalog.has_operations_runbook"
    assert incoming.source.ref == "runbook:ops"
    assert len(graph.edges) == 4 and "192.0.2." not in repr(graph)


def test_legacy_references_use_catalog_paths_and_readable_targets(migrated_pg_engine):
    import json

    from sqlalchemy import text

    from blockwart.db.graph_storage import install_graph_storage
    from blockwart.domain.schema_projection import minimal_object_data
    from blockwart.models import CatalogObject

    db = migrated_pg_engine
    owner = _seed(db, _asset("svc"), _asset("other")).principal
    links = ["service:svc", "service:other"]
    stale = {
        **minimal_object_data("project"),
        "related_assets": links,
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
    sources = {
        "work": ("project", {"related_assets": links}),
        "choice": ("decision", {"applies_to": links}),
        "guide": ("runbook", {"applies_to": links}),
        "alias": ("project", stale),
        "free": ("runbook", {"applies_to": "free text"}),
    }
    with Session(db, expire_on_commit=False) as session, session.begin():
        viewer = create_service_account(session, login="legacy.reader", display_name="Reader")
        for key, (kind, data) in sources.items():
            session.add(
                CatalogObject(
                    id=key,
                    kind=kind,
                    label=key,
                    data_json=json.dumps({"schema_version": 1, **data}),
                )
            )
        session.flush()
        for key in [*sources, "svc"]:
            create_object_grant(
                session,
                principal_id=viewer.id,
                object_id=key,
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            )
    with db.begin() as conn:
        install_graph_storage(conn)
        pins = dict(conn.execute(text("SELECT id, graph_type FROM catalog_objects")).all())
    assert all(pins[k] == f"legacy.v02.{kind}" for k, (kind, _) in sources.items())
    graph = authorized_graph(db, viewer)
    target = next(n for n in graph.nodes if n.ref == "service:svc")
    incoming = graph.incident(target, incoming=True)
    assert {(e.source.ref, e.field) for e in incoming} == {
        ("project:work", "data.related_assets[0]"),
        ("project:alias", "data.related_assets[0]"),
        ("decision:choice", "data.applies_to[0]"),
        ("runbook:guide", "data.applies_to[0]"),
    }
    assert len(graph.edges) == 4 and len(authorized_graph(db, owner).edges) == 8
    for edge in incoming:
        assert graph.incident(edge.source) == (edge,)
        assert edge.inverse == "catalog.referenced_by" and edge.origin == edge.source


def test_legacy_scalar_and_nested_backlinks_keep_paths_and_permissions(migrated_pg_engine):
    import json

    from blockwart.db.graph_storage import install_graph_storage
    from blockwart.models import CatalogObject

    db = migrated_pg_engine
    owner = _seed(db, _asset("svc"), _asset("other")).principal
    expected = set()
    with Session(db, expire_on_commit=False) as session, session.begin():
        viewer = create_service_account(session, login="legacy.forms", display_name="Reader")
        sources = []
        for kind, field in (
            ("project", "related_assets"),
            ("decision", "applies_to"),
            ("runbook", "applies_to"),
        ):
            for shape, value, suffix in (
                ("single", "service:svc", ""),
                ("concealed", "service:other", ""),
                (
                    "nested",
                    ["prose", {"legacy": ["service:other", "service:svc"]}],
                    '[1]["legacy"][1]',
                ),
            ):
                key = f"{kind}-{shape}"
                sources.append(key)
                if shape != "concealed":
                    expected.add((f"{kind}:{key}", f"data.{field}{suffix}"))
                data = {"schema_version": 1, field: value, "extra": {"text": "service:svc"}}
                session.add(CatalogObject(id=key, kind=kind, label=key, data_json=json.dumps(data)))
        session.flush()
        for key in [*sources, "svc"]:
            create_object_grant(
                session,
                principal_id=viewer.id,
                object_id=key,
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            )
    with db.begin() as conn:
        install_graph_storage(conn)
    limited = authorized_graph(db, viewer)
    target = next(n for n in limited.nodes if n.ref == "service:svc")
    incoming = limited.incident(target, incoming=True)
    assert {(e.source.ref, e.field) for e in incoming} == expected
    assert len(limited.edges) == len(expected) == 6
    assert all(e in limited.incident(e.source) for e in incoming)
    full = authorized_graph(db, owner)
    assert len(full.edges) == 12
    assert full.incident(target, incoming=True) == incoming
