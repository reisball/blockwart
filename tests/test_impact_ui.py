"""Rendered and authenticated graph answers on equivalent, restricted grants."""

# ruff: noqa: F811
import json

import pytest
from catalog_root_support import _authorization, _login, root_client, root_state  # noqa: F401
from test_graph_transactions import _asset
from test_mcp_agent_workflows import agent, anyio_backend  # noqa: F401

from blockwart.domain.auth import GrantScope, Role
from blockwart.models import CatalogObject, Relationship
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.identity import create_human_principal, issue_browser_session


@pytest.fixture
def chain(root_state, root_client):
    grants = []
    with root_state["session_factory"]() as session, session.begin():
        viewer = create_human_principal(
            session,
            login="impact.viewer",
            display_name="Reader",
            password="impact-synthetic-password",
        )
        browser = issue_browser_session(session, principal_id=viewer.id, ttl_seconds=3600)
        for key, kind in [
            ("h", "host"),
            ("sys", "system"),
            ("provider", "service"),
            ("consumer", "service"),
            ("elsewhere", "host"),
            ("hidden", "service"),
        ]:
            upsert_object(session, _asset(key, kind), write_audit=False)
        session.add(
            CatalogObject(
                id="p",
                kind="project",
                label="P",
                data_json=json.dumps({"related_assets": ["service:consumer"]}),
            )
        )
        session.flush()
        for start, relation, end in [
            ("host:h", "hosts", "system:sys"),
            ("system:sys", "hosts", "service:provider"),
            ("host:elsewhere", "hosts", "service:consumer"),
            ("service:consumer", "depends_on", "service:provider"),
            ("service:hidden", "depends_on", "service:provider"),
        ]:
            session.add(Relationship(from_ref=start, relation_type=relation, to_ref=end))
        session.flush()
        for key in ("h", "sys", "provider", "elsewhere", "p", "consumer"):
            for principal in (viewer.id, root_state["scoped_id"]):
                grant = create_object_grant(
                    session,
                    principal_id=principal,
                    object_id=key,
                    role=Role.VIEWER,
                    scope=GrantScope.SELF,
                )
                if key == "consumer":
                    grants.append(grant.id)
    _login(root_client, browser)
    return grants


def panel(client, key="h", **params):
    response = client.get("/objects/" + key, params=params)
    assert response.status_code == 200, response.text[:300]
    return response.text.split('id="impact-analysis"', 1)[1].split("</section>", 1)[0]


def api(client, state, **params):
    response = client.get(
        "/api/v1/graph", headers=_authorization(state["scoped_token"]), params=params
    )
    assert response.status_code == 200
    return response.json()


@pytest.mark.anyio
async def test_host_to_remote_project_and_revocation(chain, root_client, root_state, agent):
    client = root_client
    assert "system:sys" not in panel(client)
    short = panel(client, analysis="impact", view="topology")
    assert "Incomplete result" in short and "depth=4" in short and "view=topology" in short
    assert "project:p" not in short
    params = dict(start_ref="host:h", direction="impact", depth=4)
    full = panel(client, analysis="impact", depth=4)
    result = api(client, root_state, **params)
    assert await agent("query_graph", **params) == result
    assert [n["ref"] for n in result["nodes"]] == [
        "system:sys",
        "service:provider",
        "service:consumer",
        "project:p",
    ]
    assert all(n["ref"] in full for n in result["nodes"])
    assert "is required by" in full and "is referenced by" in full and "Hops: 4" in full
    assert "Direct" in full and "Indirect" in full and "/objects/p?" in full
    assert "Incomplete result" not in full and "service:hidden" not in full
    assert "host:elsewhere" not in full
    with root_state["session_factory"]() as session, session.begin():
        for grant in chain:
            assert revoke_object_grant(session, grant_id=grant)
    after = panel(client, analysis="impact", depth=4)
    assert "service:consumer" not in after and "project:p" not in after
    assert "Incomplete result" not in after
    reduced = api(client, root_state, **params)
    assert reduced["nodes"] == result["nodes"][:2]
    assert await agent("query_graph", **params) == reduced


@pytest.mark.anyio
async def test_reference_does_not_replace_operational_impact(chain, root_client, root_state, agent):
    from sqlalchemy import select

    from blockwart.models import ObjectGrant

    async def read(**options):
        params = dict(start_ref="system:sys", direction="impact", depth=4, **options)
        result = api(root_client, root_state, **params)
        assert await agent("query_graph", **params) == result
        return result

    def proofs(result):
        return [
            [(s["relation"], s["incoming"]) for s in path]
            for path in result["paths"]
            if path[-1]["source" if path[-1]["incoming"] else "target"]["ref"] == "service:consumer"
        ]

    def detail():
        return panel(root_client, "sys", analysis="impact", depth=4)

    operation = [("catalog.hosts", False), ("catalog.depends_on", True)]
    reference = [("catalog.references", True)]
    assert proofs(await read()) == [operation]
    assert "is required by" in detail()
    with root_state["session_factory"]() as session, session.begin():
        asset = _asset("consumer")
        asset.data["related_systems"] = ["system:sys"]
        upsert_object(session, asset, write_audit=False)

    assert proofs(await read(relations=["catalog.hosts", "catalog.depends_on"])) == [operation]
    assert proofs(await read(relations=["catalog.references"])) == [reference]
    result = await read()
    assert proofs(result) == [reference, operation]
    assert not result["truncated"]
    assert [n["ref"] for n in result["nodes"]].count("service:consumer") == 1
    html = detail()
    assert "is required by" in html and "is referenced by" in html
    assert "Operational path" in html and "Context" in html
    assert "Shortest paths: 2 · Hops: 1" not in html
    limited = await read(max_paths=2)
    assert proofs(limited) == [reference] and limited["truncated"] == ["paths"]

    # The consumer remains readable after the intermediate provider is hidden.
    with root_state["session_factory"]() as session, session.begin():
        grants = session.scalars(select(ObjectGrant.id).where(ObjectGrant.object_id == "provider"))
        for grant in grants.all():
            assert revoke_object_grant(session, grant_id=grant)
    reduced = await read()
    assert proofs(reduced) == [reference] and not reduced["truncated"]
    assert "service:provider" not in json.dumps(reduced)
    after = detail()
    assert "service:provider" not in after and "is required by" not in after
    assert "Incomplete result" not in after and "is referenced by" in after


def test_prerequisites_are_not_placement(chain, root_client, root_state):
    out = panel(root_client, "consumer", analysis="prerequisites")
    assert "depends on" in out and "service:provider" in out
    assert "host:elsewhere" not in out and "project:p" not in out
    assert "No visible dependencies" in panel(root_client, analysis="prerequisites")
    assert "Keine sichtbaren Pfade" in panel(root_client, "p", analysis="impact", lang="de")


def test_equal_paths_cycle_and_concealed_alternative(chain, root_client, root_state):
    with root_state["session_factory"]() as session, session.begin():
        for key in ("left", "right", "end"):
            upsert_object(session, _asset(key), write_audit=False)
        session.flush()
        for middle in ("left", "right", "hidden"):
            for start, end in [("provider", middle), (middle, "end")]:
                session.add(
                    Relationship(
                        from_ref="service:" + start,
                        relation_type="depends_on",
                        to_ref="service:" + end,
                    )
                )
        session.add(
            Relationship(
                from_ref="service:end", relation_type="depends_on", to_ref="service:provider"
            )
        )
        session.flush()
        from sqlalchemy import select

        from blockwart.models import Principal

        viewer = session.scalar(select(Principal.id).where(Principal.login == "impact.viewer"))
        for key in ("left", "right", "end"):
            for principal in (viewer, root_state["scoped_id"]):
                create_object_grant(
                    session,
                    principal_id=principal,
                    object_id=key,
                    role=Role.VIEWER,
                    scope=GrantScope.SELF,
                )
    answer = api(
        root_client,
        root_state,
        start_ref="service:provider",
        direction="outgoing",
        relations=["catalog.depends_on"],
    )
    assert len(answer["paths"]) == 4 and not answer["truncated"]
    out = panel(root_client, "provider", analysis="prerequisites")
    assert "Shortest paths: 2 · Hops: 2" in out
    assert out.count("service:end") == 3
    assert "service:hidden" not in out and "Incomplete result" not in out
    assert "service:left" in out and "service:right" in out


@pytest.mark.parametrize("reason", ["time", "work", "nodes", "paths", "depth"])
def test_partial_is_not_negative(chain, root_client, monkeypatch, reason):
    from blockwart.services.graph_walk import Walk
    from blockwart.ui import impact

    def exhausted(*args, **kwargs):
        assert kwargs["depth"] == 4
        return Walk((), (), (reason,))

    monkeypatch.setattr(impact, "query_graph", exhausted)
    out = panel(root_client, analysis="impact", depth=4)
    assert "Incomplete result" in out and "No visible paths" not in out
    assert "Retry" in out and "impact.limit_" not in out
    assert "Check up to four" not in out


def test_stale_start_and_lazy_read(chain, root_client, monkeypatch):
    from blockwart.ui import impact

    calls = []

    def replaced(*args, **kwargs):
        calls.append(kwargs)
        raise ValueError("stale graph start")

    monkeypatch.setattr(impact, "query_graph", replaced)
    panel(root_client)
    panel(root_client, analysis="other")
    assert not calls
    out = panel(root_client, analysis="impact", depth=9999)
    assert "Analysis unavailable" in out and "stale graph start" not in out
    assert len(calls) == 1 and calls[0]["expected_instance"] and calls[0]["expected_revision"]
    assert calls[0]["depth"] == 2


def test_task_explains_its_project(root_client, root_state):
    from test_project_management import make
    from test_project_workspace import _create_project

    _create_project(root_client, root_state["owner_token"], "work")
    task = make(
        root_client, root_state, "Check maintenance", related_objects=["host:existing-object"]
    )
    _login(root_client, root_state["owner_session"])
    out = panel(root_client, "existing-object", analysis="impact")
    href = f"/projects/work/workspace/record/{task['id']}"
    assert href in out and "belongs to" in out and "project:work" in out
    linked = root_client.get(href)
    assert linked.status_code == 200 and "Check maintenance" in linked.text
