"""Workspace record write boundaries and consistent reads. Refs #546–#547, #564–#567, #674."""

# ruff: noqa: F811 -- shared authenticated fixtures
import json
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from catalog_root_support import _asset, root_client, root_state  # noqa: F401
from sqlalchemy import event, select
from test_project_management import act, make, read, requirement
from test_project_management_ui import BrowserForm
from test_project_records import _auth, _browser, _etag, _save, project  # noqa: F401

from blockwart.domain.auth import GrantScope, Role
from blockwart.models import AuditEvent, ProjectRecord
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object

API = "/api/v1/projects/work/workspace"


@pytest.fixture
def editor(project, root_state):
    with root_state["session_factory"].begin() as session:
        create_object_grant(
            session,
            principal_id=root_state["scoped_id"],
            object_id=project,
            role=Role.EDITOR,
            scope=GrantScope.SELF,
        )
    return {"owner_token": root_state["scoped_token"]}


@pytest.mark.parametrize("kind", ["item", "page"])
def test_projected_related_objects_limit_after_preservation(root_client, root_state, editor, kind):
    c, s = root_client, root_state
    visible = []
    with s["session_factory"].begin() as session:
        upsert_object(session, _asset("hidden-host"))
        for index in range(50):
            target = f"visible-{index}"
            upsert_object(session, _asset(target))
            create_object_grant(
                session,
                principal_id=s["scoped_id"],
                object_id=target,
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            )
            visible.append(f"host:{target}")
    original = [*visible[:49], "host:hidden-host"]
    record = _save(c, s, {"kind": kind, "title": "Linked", "related_objects": original}).json()[
        "record"
    ]
    projected = read(c, editor, record)["data"]
    assert projected["related_objects"] == visible[:49]
    duplicate = {**projected, "related_objects": [*visible[:49], visible[0]]}
    saved = _save(c, editor, duplicate, record_id=record["id"])
    assert saved.status_code == 200 and "hidden-host" not in saved.text
    before = read(c, s, record)
    assert before["data"]["related_objects"] == original

    def audit():
        with s["session_factory"]() as session:
            return session.scalars(
                select(AuditEvent.id).where(AuditEvent.object_id == "work").order_by(AuditEvent.id)
            ).all()

    revision, events = _etag(c, s), audit()
    overflow = {**projected, "title": "Too many", "related_objects": visible}
    for denied in (
        _save(c, editor, overflow, record_id=record["id"]),
        act(c, editor, before, changes={"related_objects": visible}),
    ):
        assert denied.status_code == 422, denied.text
        error = denied.json()["error"]
        assert "hidden-host" not in denied.text
        assert "51" not in json.dumps([error["message"], error.get("details")])
    assert read(c, s, record) == before
    assert (_etag(c, s), audit()) == (revision, events)


def test_unrelated_patch_preserves_stored_link_order(root_client, root_state, editor):
    c, s = root_client, root_state
    with s["session_factory"].begin() as session:
        upsert_object(session, _asset("hidden-host"))
    links = ["host:hidden-host", "host:existing-object", "host:existing-object"]
    task = make(c, s, "Mixed visibility", related_objects=links)
    patched = act(c, editor, task, changes={"status": "in_progress"})
    assert patched.status_code == 200 and "hidden-host" not in patched.text
    result = patched.json()["record"]
    assert read(c, s, result)["data"] == {**task["data"], "status": "in_progress"}
    denied = act(c, editor, result, changes={"related_objects": links})
    assert denied.status_code == 404 and "hidden-host" not in denied.text


@pytest.mark.parametrize("kind", ["access", "repository"])
def test_actions_preserve_unsubmitted_credential_link(root_client, root_state, editor, kind):
    c, s = root_client, root_state
    with s["session_factory"].begin() as session:
        for target in ("unlisted", "alternate"):
            upsert_object(
                session,
                _asset(
                    target,
                    kind="credential_reference",
                    data={
                        "schema_version": 1,
                        "provider": "vaultwarden",
                        "reference": {"item_hint": "Synthetic"},
                    },
                ),
            )
    data = {"kind": kind, "title": "Source"}
    if kind == "repository":
        data.update(owner="example", name="example")
    link = "credential_reference:unlisted"
    public = _save(c, s, data).json()["record"]
    denied = act(c, editor, public, changes={"credential_reference": link})
    assert denied.status_code == 404 and "unlisted" not in denied.text
    linked = act(c, s, public, changes={"credential_reference": link}).json()["record"]
    current = read(c, editor, linked)
    assert "credential_reference" not in current["data"]
    if kind == "access":
        response = act(c, editor, current, "comment", body="Keep the link")
        changes = {}
    else:
        changes = {"archived": True}
        response = act(c, editor, current, changes=changes)
    assert response.status_code == 200, response.text
    assert "unlisted" not in response.text
    result = response.json()["record"]
    assert result["data"] == {**current["data"], **changes}
    assert result["version"] == current["version"] + 1
    assert read(c, s, result)["data"] == {**linked["data"], **changes}
    events = c.get(f"{API}/events/{result['id']}", headers=_auth(editor["owner_token"]))
    assert "unlisted" not in events.text
    if kind == "access":
        assert events.json()["items"][-1]["data"]["body"] == "Keep the link"
    for target in (link, "credential_reference:alternate"):
        denied = act(c, editor, result, changes={"credential_reference": target})
        assert denied.status_code == 404 and target not in denied.text
    assert read(c, editor, result) == result


def test_access_patch_respects_reference_visibility_on_inline_creation(
    root_client, root_state, project, editor,
):
    c, s = root_client, root_state
    metadata = {
        "schema_version": 1,
        "provider": "vaultwarden",
        "reference": {"item_hint": "Synthetic"},
    }
    with s["session_factory"].begin() as session:
        create_object_grant(
            session,
            principal_id=s["scoped_id"],
            object_id=project,
            role=Role.CREDENTIAL_REFERENCE_CREATOR,
            scope=GrantScope.SELF,
        )
        upsert_object(session, _asset("original", kind="credential_reference", data=metadata))

    record = _save(c, s, {
        "kind": "access",
        "title": "Source",
        "credential_reference": "credential_reference:original",
    }).json()["record"]
    current = read(c, editor, record)
    assert "credential_reference" not in current["data"]
    new = _asset("replacement", kind="credential_reference", data=metadata)
    changes = {"new_credential_reference": new.model_dump(mode="json")}
    visible = act(c, s, record, changes=changes)
    assert visible.status_code == 422 and "one_credential_reference" in visible.text
    denied = act(c, editor, current, changes=changes)
    assert denied.status_code == 404
    assert "original" not in denied.text and "one_credential_reference" not in denied.text
    assert read(c, s, record) == record


@pytest.mark.parametrize("decision", ["rejected", "reopened"])
@pytest.mark.parametrize("change", ["assessment", "revision"])
def test_negative_assessment_tracks_unaccepted_child(
    project, root_client, root_state, decision, change
):
    c, s = root_client, root_state
    parent = make(c, s, "Parent", item_type="use_case")
    child = requirement(c, s, parent_id=parent["id"])
    response = act(c, s, parent, "assess", result=decision, reason="Missing child review")
    assert response.status_code == 200, response.text
    assessment = response.json()["record"]["context"]["assessment"]
    assert assessment["result"] == decision
    assert assessment["unaccepted_requirements"] == [child["id"]]
    assert assessment["stale"] is False
    assert read(c, s, parent)["context"]["assessment"] == assessment

    def events():
        return c.get(f"{API}/events/{parent['id']}", headers=_auth(s["owner_token"])).json()

    before = events()
    assert before["total"] == 1
    if change == "assessment":
        changed = act(c, s, child, "assess", result="rejected", reason="Still unaccepted")
    else:
        updated = {**child["data"]["requirement"], "change_reason": "New scope"}
        changed = act(c, s, child, changes={"description": "Revised", "requirement": updated})
    assert changed.status_code == 200, changed.text
    assert read(c, s, parent)["context"]["assessment"] == {**assessment, "stale": True}
    assert events() == before


def test_github_authority_requires_a_task_on_create_patch_and_put(project, root_client, root_state):
    c, s = root_client, root_state
    repo = _save(
        c, s, {"kind": "repository", "title": "Code", "owner": "example", "name": "code"}
    ).json()["record"]
    ref = {"repository_id": repo["id"], "kind": "issue", "number": 7}
    github = {"github_references": [ref], "leading_reference": ref, "status_authority": "github"}
    revision = _etag(c, s)
    for kind in ("blocker", "question"):
        denied = _save(c, s, {"kind": "item", "title": "External", "item_type": kind, **github})
        assert denied.status_code == 422 and "github_status_authority" in denied.text
        assert _etag(c, s) == revision
    task = make(c, s, "External", **github)
    change = {"item_type": "blocker"}
    for denied in (
        act(c, s, task, changes=change),
        _save(c, s, {"kind": "item", "title": "External", **change}, record_id=task["id"]),
    ):
        assert denied.status_code == 422 and "github_status_authority" in denied.text
    assert read(c, s, task) == task
    response = act(
        c, s, task, changes={**change, "status_authority": "local", "leading_reference": None}
    )
    assert response.status_code == 200, response.text
    blocker = response.json()["record"]
    assert blocker["data"]["github_references"] == task["data"]["github_references"]
    dependent = make(
        c, s, "Waiting", relations=[{"relation": "blocked_by", "target_id": blocker["id"]}]
    )
    assert dependent["context"]["blockers"][0]["id"] == blocker["id"]
    assert act(c, s, blocker, changes={"status": "done"}).status_code == 200
    assert read(c, s, dependent)["context"]["blockers"] == []


@pytest.mark.parametrize("listing", [False, True], ids=["detail", "list"])
def test_record_and_assessment_share_one_snapshot(project, root_client, root_state, listing):
    c, s = root_client, root_state
    original = requirement(c, s)
    path = f"{API}/item" if listing else f"{API}/record/{original['id']}"
    original_etag = _etag(c, s) if listing else original["record_etag"]
    acquired, resume = Event(), Event()

    def pause_after_record(session, row):
        if isinstance(row, ProjectRecord) and row.id == original["id"] and not acquired.is_set():
            acquired.set()
            assert resume.wait(10)

    def fetch():
        response = c.get(path, headers=_auth(s["owner_token"]))
        assert response.status_code == 200, response.text
        record = response.json()["items"][0] if listing else response.json()
        assert record["record_etag"].endswith(f'-v{record["version"]}"')
        return record, response.headers["etag"]

    # Pause the reader at ORM hydration, before a separate events query could start.
    factory = s["session_factory"]
    event.listen(factory, "loaded_as_persistent", pause_after_record)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(fetch)
            try:
                assert acquired.wait(10)
                result = act(c, s, original, "assess", result="rejected", reason="Needs work")
                assert result.status_code == 200, result.text
                updated = result.json()["record"]
            finally:
                resume.set()
            during, etag = future.result(timeout=10)
    finally:
        event.remove(factory, "loaded_as_persistent", pause_after_record)
    assert updated["version"] == original["version"] + 1
    assert updated["context"]["assessment"]["record_version"] == updated["version"]
    if assessment := during["context"]["assessment"]:
        assert assessment["record_version"] <= during["version"]
    updated_etag = result.json()["etag"] if listing else updated["record_etag"]
    assert (during, etag) in ((original, original_etag), (updated, updated_etag))
    assert fetch() == (updated, updated_etag)


@pytest.mark.parametrize("baseline", ["First\nSecond", "First\r\nSecond", None])
def test_requirement_textarea_roundtrip_preserves_stored_text(
    project, root_client, root_state, baseline
):
    c, s = root_client, root_state
    record = make(
        c,
        s,
        "Requirement",
        item_type="requirement",
        description="One\nTwo",
        requirement={"original": baseline, "change_reason": "Old\nreason"} if baseline else None,
        criteria=[{"id": "delivery", "description": "First\nLast"}],
    )
    _browser(c, s)
    page = c.get(f"/projects/work/workspace?edit_id={record['id']}")
    form = BrowserForm(page.text).data()
    for field in ("description", "requirement_original", "requirement_change_reason"):
        form[field] = re.sub(r"\r\n?|\n", "\r\n", form[field])
    form["criterion_description"] = [
        re.sub(r"\r\n?|\n", "\r\n", value) for value in form["criterion_description"]
    ]
    form["priority"] = "high"
    saved = c.post("/projects/work/workspace", data=form, follow_redirects=False)
    assert saved.status_code == 303, saved.text
    result = read(c, s, record)
    assert result["data"] == {**record["data"], "priority": "high"}
    assert result["requirement_revision"] == record["requirement_revision"]


def test_browser_requirement_changes_still_need_a_reason(project, root_client, root_state):
    c, s = root_client, root_state
    record = requirement(c, s)
    _browser(c, s)

    def submit(*, original=None, reason=""):
        page = c.get(f"/projects/work/workspace?edit_id={record['id']}")
        form = BrowserForm(page.text).data()
        if original is not None:
            form["requirement_original"] = original
        else:
            form["criterion_description"][0] = "New\r\ncriterion"
        form["requirement_change_reason"] = reason
        return c.post("/projects/work/workspace", data=form, follow_redirects=False)

    assert submit(original="Other baseline", reason="Explained").status_code == 422
    assert submit().status_code == 422
    assert read(c, s, record) == record
    assert submit(reason="Clarified").status_code == 303
    saved = read(c, s, record)
    assert saved["data"]["criteria"][0]["description"].splitlines() == ["New", "criterion"]
    assert saved["requirement_revision"] == record["requirement_revision"] + 1


@pytest.mark.parametrize("priority", [None, "low", "high"])
def test_priority_survives_quick_status_edit(project, root_client, root_state, priority):
    c, s = root_client, root_state
    record = make(c, s, "Task", priority=priority or "normal")
    if priority is None:
        with s["session_factory"].begin() as session:
            row = session.get(ProjectRecord, record["id"])
            data = json.loads(row.data_json)
            data.pop("priority")
            row.data_json = json.dumps(data)
    _browser(c, s)
    path = f"/projects/work/workspace/record/{record['id']}"

    def quick_edit(**changes):
        detail = c.get(path)
        markup = next(
            form
            for form in re.findall(r"<form\b.*?</form>", detail.text, re.S)
            if 'name="action" value="patch"' in form
        )
        form = BrowserForm(markup, action=None).data()
        assert form["priority"] == (priority or "normal")
        assert f'<option value="{form["priority"]}" selected>' in markup
        saved = c.post(path, data={**form, **changes}, follow_redirects=False)
        assert saved.status_code == 303, saved.text

    quick_edit(status="in_progress")
    saved = read(c, s, record)
    assert saved["data"]["priority"] == (priority or "normal")
    assert saved["data"]["status"] == "in_progress"
    for value in ("normal", "low", "high"):
        page = c.get(f"{API}/item?priority={value}", headers=_auth(s["owner_token"]))
        assert page.json()["total"] == int(value == (priority or "normal"))
    quick_edit(priority="urgent")
    assert read(c, s, record)["data"]["priority"] == "urgent"
