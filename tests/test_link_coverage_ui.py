"""Direct documentation review: authenticated HTML and synthetic PostgreSQL only."""

# ruff: noqa: F811
import json
import re
from html import unescape

import pytest
from catalog_root_support import _authorization, _login, root_client, root_state  # noqa: F401
from read_cost import measure_reads
from sqlalchemy import select
from test_graph_transactions import _asset
from test_impact_ui import api, panel
from test_mcp_agent_workflows import agent, anyio_backend  # noqa: F401

from blockwart.domain.auth import GrantScope, Role
from blockwart.models import CatalogObject, Principal, Relationship
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.identity import (
    create_human_principal,
    issue_browser_session,
    principal_context,
)
from blockwart.services.queries import query_catalog_detail
from blockwart.services.read_access import read_access_for_principal
from blockwart.ui.link_coverage import LinkCoverage, link_coverage


def coverage(client, key, **params):
    response = client.get("/objects/" + key, params=params)
    assert response.status_code == 200
    return unescape(response.text.split('id="link-coverage"', 1)[1].split("</details>", 1)[0])


def project(key, assets):
    return CatalogObject(
        id=key,
        kind="project",
        status="active",
        label=key,
        data_json=json.dumps(
            {"category": "implementation", "project_status": "planned", "related_assets": assets}
        ),
    )


def grant(session, principal, key, role=Role.VIEWER):
    return create_object_grant(
        session, principal_id=principal, object_id=key, role=role, scope=GrantScope.SELF
    ).id


@pytest.fixture
def catalog(root_state, root_client):
    revoke = []
    with root_state["session_factory"]() as session, session.begin():
        viewer = create_human_principal(
            session,
            login="coverage.viewer",
            display_name="Reader",
            password="coverage-synthetic-example",
        )
        browser = issue_browser_session(session, principal_id=viewer.id, ttl_seconds=3600)
        for key in ("machine", "remote", "provider", "solo", "reader"):
            obj = _asset(key, "host" if key in {"machine", "remote"} else "service")
            if key == "reader":
                obj.summary = "Mentions provider. Standalone."
                obj.data["service_information"] = {"dependency_review": True}
            upsert_object(session, obj, write_audit=False)
        session.add_all([project("work", ["service:reader"]), project("plan", [])])
        session.flush()
        for host, child in (("machine", "provider"), ("machine", "solo"), ("remote", "reader")):
            session.add(
                Relationship(
                    from_ref="host:" + host, relation_type="hosts", to_ref="service:" + child
                )
            )
        session.flush()
        for principal in (viewer.id, root_state["scoped_id"]):
            for key in ("machine", "remote", "provider", "reader", "solo", "work", "plan"):
                grant_id = grant(session, principal, key)
                if key == "provider":
                    revoke.append(grant_id)
    _login(root_client, browser)
    return browser, revoke


def editor(client, key):
    link = re.search('href="([^"]+#dependency-editor)"', coverage(client, key, view="topology"))
    assert link and "view=topology" in link[1] and "edit=relationship-add" in link[1]
    response = client.get(link[1])
    assert response.status_code == 200
    form = response.text.split('id="dependency-editor"', 1)[1].split("</form>", 1)[0]
    action = unescape(re.search('action="([^"]+)"', form)[1])
    fields = {
        key: unescape(value)
        for key, value in re.findall('type="hidden" name="([^"]+)" value="([^"]*)"', form)
    }
    assert fields["if_match"] == response.headers["etag"]
    assert fields["direction"] == "outbound" and fields["relation_type"] == "depends_on"
    assert '<select name="target_ref" required>' in form and '<option value="">' in form
    return action, fields, form


@pytest.mark.anyio
async def test_confirm_then_revoke_without_implying_independence(
    catalog, root_client, root_state, agent
):
    client = root_client
    browser, revoke = catalog
    before = coverage(client, "reader")
    assert "no visible prerequisites documented" in before and "host:remote" in before
    assert "provider" not in before and "Declared standalone" not in before
    assert "edit=" not in before
    assert 'id="dependency-editor"' not in client.get("/objects/reader?edit=relationship-add").text
    params = dict(start_ref="host:machine", direction="impact", depth=4)
    initial = api(client, root_state, **params)
    assert initial == await agent("query_graph", **params)
    assert [n["ref"] for n in initial["nodes"]] == ["service:provider", "service:solo"]
    assert "service:reader" not in panel(client, "machine", analysis="impact", depth=4)
    with root_state["session_factory"]() as session:
        assert not session.scalar(select(Relationship).filter_by(relation_type="depends_on"))

    _login(client, root_state["owner_session"])
    action, data, form = editor(client, "reader")
    assert "service:provider" in form and "project:work" not in form
    data["target_ref"] = "service:provider"
    assert client.post(action, data=data | {"csrf_token": ""}).status_code == 422
    assert client.post(action, data=data | {"csrf_token": browser.csrf_token}).status_code == 403
    assert client.post(action, data=data, follow_redirects=False).status_code == 303
    assert client.post(action, data=data | {"target_ref": "service:solo"}).status_code == 412
    _login(client, browser)
    assert client.post(action, data=data | {"csrf_token": browser.csrf_token}).status_code == 403
    after = coverage(client, "reader")
    assert "Direct links documented" in after and "service:provider" in after
    assert after == coverage(client, "reader")
    assert "no visible prerequisites" in coverage(client, "provider")  # not inbound
    result = api(client, root_state, **params)
    assert result == await agent("query_graph", **params)
    assert [n["ref"] for n in result["nodes"]] == [
        "service:provider",
        "service:solo",
        "service:reader",
        "project:work",
    ]
    full = panel(client, "machine", analysis="impact", depth=4)
    assert "is required by" in full and "project:work" in full
    with root_state["session_factory"]() as session, session.begin():
        for grant_id in revoke:
            assert revoke_object_grant(session, grant_id=grant_id)
    assert coverage(client, "reader") == before
    assert "service:reader" not in panel(client, "machine", analysis="impact", depth=4)
    reduced = api(client, root_state, **params)
    assert reduced == await agent("query_graph", **params)
    assert [n["ref"] for n in reduced["nodes"]] == ["service:solo"]


def test_standalone_is_an_explicit_declaration_not_a_graph_edit(catalog, root_client, root_state):
    client = root_client
    assert "no visible prerequisites" in coverage(client, "solo")
    payload = _asset("solo").model_dump(mode="json")
    payload["data"]["service_information"] = {"dependency_review": "standalone"}
    headers = _authorization(root_state["owner_token"])
    headers["If-Match"] = client.get("/objects/solo").headers["etag"]
    saved = client.put("/api/v1/objects/solo", json=payload, headers=headers)
    assert saved.status_code == 200, saved.text
    review = coverage(client, "solo")
    assert "Declared standalone" in review and "service_information.dependency_review" in review
    assert "host:machine" in review and 'role="alert"' not in review
    assert "Als eigenständig dokumentiert" in coverage(client, "solo", lang="de")
    assert not api(client, root_state, start_ref="service:solo", direction="outgoing")["nodes"]
    assert "/objects/solo" not in client.get("/attention?category=relationship_integrity").text
    _login(client, root_state["owner_session"])
    action, data, _ = editor(client, "solo")
    response = client.post(action, data=data | {"target_ref": "service:provider"})
    assert response.status_code == 200
    conflict = coverage(client, "solo", lang="en")
    assert "conflicts with documented prerequisites" in conflict and "service:provider" in conflict


def test_asset_evidence_invalid_reference_and_editor(catalog, root_client, root_state):
    client = root_client
    assert "service:reader" in coverage(client, "work")
    assert "no visible assets linked" in coverage(client, "plan")
    assert "edit=" not in coverage(client, "plan")
    _login(client, root_state["owner_session"])
    link = re.search('href="([^"]+#project-links-editor)"', coverage(client, "plan"))
    assert link and "edit=project" in link[1]
    assert 'id="project-links-editor"' in client.get(link[1]).text
    with root_state["session_factory"]() as session, session.begin():
        session.add(project("broken", ["host:reader"]))
        session.add(project("legacy", {"old": "service:provider"}))
    broken = coverage(client, "broken")
    assert "Invalid link" in broken and "host:reader" not in broken
    assert "linked as a host asset" in broken and "service:reader" in broken
    assert 'href="/objects/reader?' in broken
    attention = re.search('href="(/attention[^"]+)"', broken)
    assert attention and "category=relationship_integrity" in attention[1]
    listing = client.get(attention[1])
    assert listing.status_code == 200 and "Knowledge relationship invalid" in listing.text
    assert "/objects/broken" in listing.text
    legacy = coverage(client, "legacy")
    assert "Evidence unavailable" in legacy and "no visible assets linked" not in legacy


def test_visibility_filter_precedes_limit_and_edit_choices(catalog, root_client, root_state):
    client = root_client
    with root_state["session_factory"]() as session, session.begin():
        viewer = session.scalar(select(Principal.id).where(Principal.login == "coverage.viewer"))
        upsert_object(session, _asset("writer"), write_audit=False)
        grant(session, viewer, "writer", Role.EDITOR)
    empty = coverage(client, "writer")
    blank = coverage(client, "plan")
    with root_state["session_factory"]() as session, session.begin():
        for key in ("private", "stub"):
            upsert_object(session, _asset(key), write_audit=False)
            session.add(
                Relationship(
                    from_ref="service:writer", relation_type="depends_on", to_ref="service:" + key
                )
            )
        session.flush()
        grant(session, viewer, "stub", Role.DISCOVERER)
        plan = session.get(CatalogObject, "plan")
        data = json.loads(plan.data_json)
        data["related_assets"] = ["service:private", "host:stub"] * (LinkCoverage.limit + 1)
        plan.data_json = json.dumps(data)
    assert 'id="link-coverage"' not in client.get("/objects/stub").text
    assert coverage(client, "writer") == empty
    assert coverage(client, "plan") == blank
    with root_state["session_factory"]() as session, session.begin():
        plan = session.get(CatalogObject, "plan")
        data["related_assets"] = [{"old": ["host:machine", "service:stub"]}]
        plan.data_json = json.dumps(data)
    assert coverage(client, "plan") == blank
    _, _, choices = editor(client, "writer")
    assert "private" not in choices and "stub" not in choices and "service:provider" in choices
    with root_state["session_factory"]() as session, session.begin():
        plan = session.get(CatalogObject, "plan")
        data["related_assets"] = ["service:missing"]
        plan.data_json = json.dumps(data)
    assert coverage(client, "plan") == blank
    listing = client.get("/attention?category=relationship_integrity&kind=project")
    assert "Relationship target unresolved" in listing.text
    assert "service:missing" not in listing.text
    with root_state["session_factory"]() as session, session.begin():
        plan = session.get(CatalogObject, "plan")
        data["related_assets"] = ["service:stub"] * (LinkCoverage.limit + 1) + ["host:machine"]
        plan.data_json = json.dumps(data)
    mixed = coverage(client, "plan")
    assert "host:machine" in mixed and "stub" not in mixed and "Partial check" not in mixed


def test_new_instance_does_not_inherit_the_review(root_client, root_state):
    _login(root_client, root_state["owner_session"])
    with root_state["session_factory"]() as session, session.begin():
        old = _asset("replace")
        old.data["service_information"] = {"dependency_review": "standalone"}
        upsert_object(session, old, write_audit=False)
    assert "Declared standalone" in coverage(root_client, "replace")
    with root_state["session_factory"]() as session, session.begin():
        session.delete(session.get(CatalogObject, "replace"))
        session.flush()
        upsert_object(session, _asset("replace"), write_audit=False)
    assert "no visible prerequisites documented" in coverage(root_client, "replace")


def test_bounded_projection_cost_and_stable_partial_result(catalog, root_state, root_client):
    factory = root_state["session_factory"]
    _login(root_client, root_state["owner_session"])

    def read(key):
        with factory() as session:
            principal = principal_context(session.get(Principal, root_state["human_owner_id"]))
            detail = query_catalog_detail(
                session, key, read_access_for_principal(session, principal)
            )
            with measure_reads(session) as cost:
                result = link_coverage(detail)
            cost.check(selects=0, CatalogObject=0, Relationship=0)
            return result

    assert read("reader").state == "gap_service"
    assert read("plan").state == "gap_project"
    keys = [f"svc-{i:02}" for i in range(LinkCoverage.limit + 1)]
    refs = ["service:" + key for key in keys]
    with factory() as session, session.begin():
        for key in reversed(keys):
            upsert_object(session, _asset(key), write_audit=False)
        session.flush()
        session.add_all(
            Relationship(from_ref="service:reader", relation_type="depends_on", to_ref=ref)
            for ref in reversed(refs)
        )
        plan = session.get(CatalogObject, "plan")
        plan.data_json = project("plan", refs).data_json
    small = [read(key) for key in ("reader", "plan")]
    with factory() as session, session.begin():
        session.add_all(
            CatalogObject(
                id=f"other-{index}",
                kind="host",
                label="Other",
                status="active",
                lifecycle="active",
                health="healthy",
            )
            for index in range(250)
        )
    for key, result in zip(("reader", "plan"), small, strict=True):
        assert read(key) == result
        assert result.state == "linked" and result.partial
        assert result.targets == tuple(refs[: LinkCoverage.limit])
        rendered = coverage(root_client, key)
        assert "Partial check" in rendered and refs[-1] not in rendered
        assert refs[0] in rendered and "no visible" not in rendered
        assert len(rendered.encode()) < 4096
