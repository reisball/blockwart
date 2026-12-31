"""Bounded project, record and reverse navigation for the same reader."""

# ruff: noqa: F811
import json

import pytest
from catalog_root_support import _authorization, _login, root_client, root_state  # noqa: F401
from instance_support import replace_instance
from test_graph_transactions import _asset
from test_project_management import act, evidence, make, requirement
from test_project_records import _save
from test_project_workspace import _create_project

from blockwart.domain.auth import GrantScope, Role
from blockwart.models import CatalogObject
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.identity import create_human_principal, issue_browser_session
from blockwart.ui import project_context as ui


@pytest.fixture
def work(root_client, root_state):
    _create_project(root_client, root_state["owner_token"], "work")
    _login(root_client, root_state["owner_session"])
    return root_client, root_state


BASE = "/projects/work/context"


def graph(client, state, *, record_id=None, direction="outgoing"):
    params = {
        "start_ref": "project:work",
        "direction": direction,
        "relations": list(ui.RELATIONS) if record_id else ["project.contains", *ui.RELATIONS],
        "depth": 2 if direction == "outgoing" else 1,
        "max_paths": 96,
        "max_nodes": 64,
    }
    if record_id:
        params["record_id"] = record_id
    response = client.get(
        "/api/v1/graph", headers=_authorization(state["owner_token"]), params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_empty_and_unavailable_are_distinct(work, monkeypatch):
    client, state = work
    assert BASE in client.get("/projects/work").text
    response = client.get(BASE)
    assert response.status_code == 200 and "No visible links" in response.text
    assert not graph(client, state)["nodes"]
    assert client.get(BASE, params={"record_id": "missing"}).status_code == 404
    assert client.post(BASE).status_code == 405
    monkeypatch.setattr(ui, "graph_installed", lambda session: False)
    out = client.get(BASE).text
    assert "Project context unavailable" in out and "No visible links" not in out


def test_record_context_opens_related_project_workspace(work):
    client, state = work
    _create_project(client, state["owner_token"], "second")
    task = make(client, state, "Coordinate", related_objects=["project:second"])
    context = client.get(BASE, params={"record_id": task["id"]})
    assert context.status_code == 200
    assert 'href="/projects/second">project:second</a>' in context.text


def test_project_and_record_explanations_with_historical_citation(work):
    client, state = work
    blocker = make(client, state, "Needs a decision", item_type="blocker")
    task = make(
        client,
        state,
        "Original proposal",
        related_objects=["host:existing-object"],
        relations=[{"relation": "blocked_by", "target_id": blocker["id"]}],
    )
    page = _save(
        client,
        state,
        {
            "kind": "page",
            "title": "Source notes",
            "lifecycle": "historical",
            "body": "Do not copy this body",
            "relations": [{"relation": "documents", "target_id": task["id"]}],
        },
    ).json()["record"]
    assert act(client, state, task, changes={"title": "Revised proposal"}).is_success
    result = graph(client, state)
    out = client.get(BASE).text
    assert "Revised proposal" in out and "Needs a decision" in out
    assert "Source notes" in out and "Do not copy this body" not in out
    assert "Historical" in out and "Current" not in out.split("Source notes", 1)[1][:120]
    assert "Unresolved blockers" in out and "Open work" in out
    for node in result["nodes"]:
        assert (node.get("record_id") or node["ref"]) in out
    assert "host:existing-object" in out and "Indirect" in out
    assert "/objects/existing-object?analysis=impact#impact-analysis" in out
    focus = BASE + "?record_id=" + page["id"]
    assert focus in client.get("/projects/work/workspace/record/" + page["id"]).text
    detail = client.get(focus).text
    expected = graph(client, state, record_id=page["id"])
    assert expected["paths"][0][0]["target_version"] == 1
    assert "Referenced content has changed" in detail
    assert "Cited version: v1" in detail and "Revised proposal" in detail
    target = "/projects/work/workspace/record/" + task["id"]
    assert target + "?cited_version=1#history" in detail
    citation = client.get(target + "?cited_version=1").text.split('id="history"')[1]
    assert "Original proposal" in citation and "Revised proposal" not in citation
    assert "All versions" in citation and "<details open>" in citation
    assert client.get(target + "?cited_version=10000").status_code == 404
    incoming = client.get(BASE, params={"direction": "incoming", "record_id": task["id"]}).text
    assert "Source notes" in incoming and target + "?cited_version=1#history" in incoming
    assert (
        graph(client, state, record_id=task["id"], direction="incoming")["nodes"][0]["record_id"]
        == page["id"]
    )


def test_evidence_and_completion_are_not_acceptance(work):
    client, state = work
    req = requirement(client, state)
    proof = evidence(client, state, req)
    make(client, state, "Proposed choice", item_type="decision")
    make(client, state, "Implementation", status="done")
    html = client.get(BASE).text
    assert "Proposed choice" in html and "Decisions" in html
    assert "Completed or archived work" in html and "Implementation" in html
    assert proof["id"] in html and "Scoped proof" in html
    assert "Not assessed for this revision" in html and "is not acceptance" in html
    reverse = client.get(BASE, params={"record_id": req["id"], "direction": "incoming"})
    assert "Scoped proof" in reverse.text and "evidence bound to" in reverse.text


def test_reused_project_does_not_inherit_records(work):
    client, state = work
    task = make(client, state, "Previous instance")
    with state["session_factory"]() as session, session.begin():
        replace_instance(session, "work")
    out = client.get(BASE)
    assert out.status_code == 200 and "Previous instance" not in out.text
    assert task["id"] not in out.text
    assert client.get(BASE, params={"record_id": task["id"]}).status_code == 404


def test_visibility_shared_asset_reverse_and_revocation(work):
    client, state = work
    with state["session_factory"]() as session, session.begin():
        viewer = create_human_principal(
            session,
            login="context.reader",
            display_name="Reader",
            password="context-synthetic-password",
        )
        browser = issue_browser_session(session, principal_id=viewer.id, ttl_seconds=3600)
        upsert_object(session, _asset("provider", "service"), write_audit=False)
        for key in ("operations", "restricted"):
            session.add(CatalogObject(id=key, kind="runbook", label=key, data_json="{}"))
        session.flush()
        project = session.get(CatalogObject, "work")
        project.data_json = json.dumps(
            {
                **json.loads(project.data_json),
                "related_assets": ["service:provider"],
                "related_runbooks": ["runbook:operations", "runbook:restricted"],
            }
        )
        session.add(
            CatalogObject(
                id="second",
                kind="project",
                label="Second",
                data_json=json.dumps({"related_assets": ["service:provider"]}),
            )
        )
        session.flush()
        grants = {}
        for key in ["work", "second", "provider", "operations"]:
            grants[key] = create_object_grant(
                session,
                principal_id=viewer.id,
                object_id=key,
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            ).id
    _login(client, browser)
    first = client.get(BASE).text
    assert "service:provider" in first and "runbook:operations" in first
    assert "runbook:restricted" not in first
    reverse = (
        client.get("/objects/provider?analysis=impact")
        .text.split('id="impact-analysis"')[1]
        .split("</section>")[0]
    )
    assert "project:work" in reverse and "project:second" in reverse
    assert BASE in reverse and "/projects/second/context" in reverse
    with state["session_factory"]() as session, session.begin():
        for key in ("provider", "second"):
            assert revoke_object_grant(session, grant_id=grants[key])
    after = client.get(BASE).text
    assert "service:provider" not in after and "runbook:operations" in after
    assert client.get("/projects/second/context").status_code == 404


def test_changed_target_does_not_mix_versions(work, monkeypatch):
    client, state = work
    task = make(client, state, "At graph read")
    query = ui.query_graph

    def change_after_read(*args, **kwargs):
        result = query(*args, **kwargs)
        assert act(client, state, task, changes={"title": "New information"}).is_success
        return result

    monkeypatch.setattr(ui, "query_graph", change_after_read)
    out = client.get(BASE).text
    assert "Project context unavailable" in out
    assert "New information" not in out and "At graph read" not in out


def test_partial_is_not_empty(work, monkeypatch):
    client, _ = work
    monkeypatch.setattr(ui, "query_graph", lambda *a, **k: ui.Walk((), (), ("time",)))
    out = client.get(BASE).text
    assert "Incomplete result" in out and "Time budget" in out
    assert "No visible links" not in out


def test_large_project_can_focus_on_linked_objects_without_larger_limits(work):
    client, state = work
    with state["session_factory"]() as session, session.begin():
        upsert_object(session, _asset("provider", "service"), write_audit=False)
        session.add(CatalogObject(id="operations", kind="runbook", label="Ops", data_json="{}"))
        session.flush()
        project = session.get(CatalogObject, "work")
        project.data_json = json.dumps(
            {
                **json.loads(project.data_json),
                "related_assets": ["service:provider"],
                "related_runbooks": ["runbook:operations", "runbook:restricted"],
            }
        )
    for n in range(64):
        make(client, state, f"Closed task {n}", status="done")
    first = graph(client, state)
    assert "nodes" in first["truncated"]
    assert len(first["nodes"]) == 63
    assert all(n["record_id"] for n in first["nodes"])
    out = client.get(BASE).text
    assert "Incomplete result" in out and "service:provider" not in out
    assert 'href="?direction=outgoing&amp;scope=objects"' in out
    assert 'href="/projects/work/workspace?kind=item"' in out
    focused = client.get(BASE + "?direction=outgoing&scope=objects")
    assert focused.status_code == 200
    assert "Closed task" not in focused.text and "Linked objects only" in focused.text
    expected = client.get(
        "/api/v1/graph",
        headers=_authorization(state["owner_token"]),
        params={
            "start_ref": "project:work",
            "direction": "outgoing",
            "depth": 2,
            "relations": list(ui.RELATIONS),
            "max_nodes": 64,
            "max_paths": 96,
        },
    ).json()
    assert {node["ref"] for node in expected["nodes"]} == {"service:provider", "runbook:operations"}
    for node in expected["nodes"]:
        assert node["ref"] in focused.text
    assert 'href="?direction=outgoing"' in focused.text


def test_evidence_displays_original_binding_and_explicit_reuse_in_context(work):
    client, state = work
    req = requirement(client, state)
    proof = evidence(client, state, req)
    changed = act(
        client,
        state,
        req,
        changes={
            "description": "Revised scope",
            "requirement": {"original": "Customer baseline", "change_reason": "Scope change"},
        },
    )
    assert changed.is_success, changed.text
    req = changed.json()["record"]
    assert req["requirement_revision"] == 2
    focus = BASE + "?record_id=" + proof["id"]
    for path in (BASE, focus):
        out = client.get(path).text
        assert "Requirement revision 1" in out and "current revision: 2" in out
        assert "Historical evidence" in out
    reused = act(
        client,
        state,
        req,
        "reuse_evidence",
        reason="Checked compatibility",
        evidence_ids=[proof["id"]],
    )
    assert reused.is_success, reused.text
    for path in (BASE, focus):
        out = client.get(path).text
        assert "Requirement revision 1" in out and "current revision: 2" in out
        assert "Reviewed for reuse" in out and "Historical evidence" not in out
        assert "Not assessed for this revision" in out


def test_github_led_status_not_silently_counted_as_open(work):
    client, state = work
    repo = _save(
        client,
        state,
        {
            "kind": "repository",
            "title": "Code",
            "owner": "example",
            "name": "project",
            "github_id": 123,
            "sync_enabled": True,
        },
    ).json()["record"]
    ref = {"repository_id": repo["id"], "kind": "issue", "number": 7}
    make(
        client,
        state,
        "Unobserved task",
        github_references=[ref],
        status_authority="github",
        leading_reference=ref,
    )
    out = client.get(BASE).text
    assert "Unobserved task" in out and "Unknown" in out.split("Unobserved task", 1)[1][:500]
    assert "Open work and requirements" not in out


def test_other_project_item_has_translated_kind_without_loading_its_title(work):
    client, state = work
    _create_project(client, state["owner_token"], "second")
    with state["session_factory"]() as session, session.begin():
        project = session.get(CatalogObject, "work")
        project.data_json = json.dumps(
            {**json.loads(project.data_json), "related_projects": ["project:second"]}
        )
    task = _save(
        client, state, {"kind": "item", "title": "Foreign proposal"}, project="second"
    ).json()["record"]
    out = client.get(BASE).text
    assert task["id"] in out and "Foreign proposal" not in out
    assert "project.records.option.item" not in out
