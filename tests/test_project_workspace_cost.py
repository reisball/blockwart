"""Workspace query and evaluation budgets, with real project actions and reads."""

# ruff: noqa: F811 -- imported fixtures are injected by name.
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from unittest.mock import patch
from uuid import uuid4

import pytest
from catalog_root_support import _asset, root_client, root_state  # noqa: F401
from sqlalchemy import event, select
from test_project_management import act, evidence, make, read, requirement
from test_project_records import _auth, _browser, _etag, _save, project  # noqa: F401
from test_project_review_regressions import accept

from blockwart.db.session import transaction
from blockwart.models import ProjectRecord, ProjectRecordEvent, ProjectRecordVersion
from blockwart.services import project_management as pm
from blockwart.services import project_workspace as workspace
from blockwart.services.catalog import upsert_object

BASE = "/api/v1/projects/work/workspace"


def _get(c, s, path, **params):
    response = c.get(f"{BASE}/{path}", headers=_auth(s["owner_token"]), params=params)
    assert response.status_code == 200, response.text
    return response.json()


@contextmanager
def _reads(state, table):
    engine = state["session_factory"].kw["bind"]
    reads = []

    def track(conn, cursor, statement, params, context, many):
        if statement.startswith("SELECT") and f"FROM {table} " in " ".join(statement.split()) + " ":
            reads.append((statement, cursor.rowcount))

    event.listen(engine, "after_cursor_execute", track)
    try:
        yield reads
    finally:
        event.remove(engine, "after_cursor_execute", track)


def _assert_current_once(c, s, root, expected):
    with patch.object(pm, "_review_basis", wraps=pm._review_basis) as basis:
        assessment = read(c, s, root)["context"]["assessment"]
    assert assessment["stale"] is False
    assert set(assessment["basis"]) == expected
    assert Counter(call.args[0].id for call in basis.call_args_list) == Counter(expected)


@pytest.mark.parametrize("depth", [2, 5])
def test_review_chain_evaluates_each_basis_once(project, root_client, root_state, depth):
    c, s = root_client, root_state
    chain = []
    for i in range(depth):
        parent = chain[-1]["id"] if chain else None
        chain.append(make(c, s, f"Use case {i}", item_type="use_case", parent_id=parent))
    req = requirement(c, s, parent_id=chain[-1]["id"])
    proof = evidence(c, s, req, criteria=["component", "e2e"])
    accept(c, s, req, [proof])
    for case in reversed(chain):
        accept(c, s, case)
    _assert_current_once(c, s, chain[0], {row["id"] for row in [*chain, req]})


def test_shared_proof_review_is_scoped_to_one_read(project, root_client, root_state):
    c, s = root_client, root_state
    root = make(c, s, "Root", item_type="use_case")
    branches = [
        make(c, s, title, item_type="use_case", parent_id=root["id"]) for title in ("A", "B")
    ]
    req = requirement(
        c, s, relations=[{"relation": "applies_to", "target_id": b["id"]} for b in branches]
    )
    proof = evidence(c, s, req, criteria=["component", "e2e"])
    accept(c, s, req, [proof])
    for branch in branches:
        accepted = accept(c, s, branch)
        assert req["id"] in accepted["context"]["assessment"]["basis"]
    accept(c, s, root)
    _assert_current_once(c, s, root, {row["id"] for row in [root, *branches, req]})
    assert act(c, s, proof, changes={"description": "Rechecked"}).status_code == 200
    for case in [root, *branches]:
        assert read(c, s, case)["context"]["assessment"]["stale"] is True


def test_pins_batched_for_unrelated_comment(project, root_client, root_state):
    c, s = root_client, root_state
    unrelated = make(c, s, "Discussion")
    tasks = [make(c, s, f"Task {i}") for i in range(12)]
    links = [{"relation": "documents", "target_id": t["id"]} for t in tasks]
    data = {"kind": "page", "title": "Notes", "relations": links}
    page = _save(c, s, data).json()["record"]
    assert act(c, s, tasks[0], changes={"title": "Changed"}).status_code == 200
    new_page = _save(c, s, {**data, "title": "Current notes"}).json()["record"]
    assert new_page["data"]["relations"][0]["target_version"] == 2
    unchanged = _save(c, s, data, record_id=page["id"]).json()["record"]
    assert unchanged["data"]["relations"][0]["target_version"] == 1
    with _reads(s, "project_record_versions") as reads:
        result = act(c, s, unrelated, "comment", body="Keep all pins")
    assert result.status_code == 200, result.text
    assert len(reads) == 1
    assert reads[0][1] == len(tasks) + 1
    # Version 2 exists, but only for the first task.
    missing = [links[0], {**links[1], "target_version": 2}, *links[2:]]
    failed = act(c, s, unchanged, changes={"relations": missing})
    assert failed.status_code == 422, failed.text
    assert _get(c, s, f"history/{page['id']}")["total"] == unchanged["version"]


@pytest.mark.parametrize("count", [1, 4])
def test_one_event_list_for_mixed_evidence(project, root_client, root_state, count):
    c, s = root_client, root_state
    req = requirement(c, s)
    proofs = [evidence(c, s, req, subject=f"Proof {i}") for i in range(count)]
    revised = act(
        c,
        s,
        req,
        changes={
            "description": "Clarified",
            "requirement": {"original": "Customer baseline", "change_reason": "Scope clarified"},
        },
    ).json()["record"]
    current = evidence(c, s, revised, criteria=["e2e"])
    path = f"events/{req['id']}"
    args = {
        "result": "accepted",
        "reason": "Verified",
        "evidence_ids": [p["id"] for p in [*proofs, current]],
    }
    assert act(c, s, revised, "assess", **args).status_code == 422
    assert _get(c, s, path, kind="assess")["total"] == 0
    reused = act(
        c,
        s,
        revised,
        "reuse_evidence",
        reason="Still applicable",
        evidence_ids=[p["id"] for p in proofs],
    ).json()["record"]
    with patch.object(pm, "_all_events", wraps=pm._all_events) as events:
        response = act(c, s, reused, "assess", **args)
    assert response.status_code == 200, response.text
    assert events.call_count == 1
    record = response.json()["record"]
    assessment = _get(c, s, path, kind="assess")["items"][0]["data"]
    assert assessment["missing_criteria"] == []
    assert [(p["id"], p["version"]) for p in assessment["evidence"]] == [
        (p["id"], p["version"]) for p in [*proofs, current]
    ]
    assert act(c, s, proofs[-1], changes={"description": "Edited"}).status_code == 200
    assert act(c, s, record, "assess", **args).status_code == 422
    assert _get(c, s, path, kind="assess")["total"] == 1


def test_version_page_only_projects_returned_references(project, root_client, root_state):
    c, s = root_client, root_state
    refs = [f"host:related-{i}" for i in range(10)]
    with s["session_factory"]() as session, transaction(session):
        for ref in refs:
            upsert_object(session, _asset(ref.split(":")[1]))
    data = {"kind": "page", "title": "History", "body": "Draft 1", "related_objects": refs}
    page = _save(c, s, data).json()["record"]
    for i in range(2, 16):
        page = act(c, s, page, changes={"body": f"Draft {i}"}).json()["record"]
    path = f"history/{page['id']}"
    with (
        _reads(s, "project_record_versions") as reads,
        patch.object(workspace, "_projected_data", wraps=workspace._projected_data) as project_data,
        patch.object(workspace, "_visible_ref", wraps=workspace._visible_ref) as resolve,
    ):
        result = _get(c, s, path, limit=1)
    assert result["total"] == 15
    assert [r["version"] for r in result["items"]] == [15]
    assert result["items"][0]["data"]["related_objects"] == refs
    assert (project_data.call_count, resolve.call_count) == (1, 10)
    windows = [(sql, size) for sql, size in reads if "data_json" in sql]
    assert len(windows) == 1 and "LIMIT" in windows[0][0] and windows[0][1] <= 2
    older = _get(c, s, path, limit=3, cursor=result["next_cursor"])
    assert older["total"] == 15 and [r["version"] for r in older["items"]] == [14, 13, 12]
    _browser(c, s)
    pinned = c.get(f"/projects/work/workspace/record/{page['id']}?version=3")
    assert pinned.status_code == 200 and "Draft 3" in pinned.text and "Draft 15" not in pinned.text


def test_kind_filtered_events_page_equal_timestamps(project, root_client, root_state):
    c, s = root_client, root_state
    task = make(c, s, "Discussion")
    with patch.object(pm, "datetime", wraps=datetime) as clock:
        for i in range(6):
            clock.now.return_value = datetime(2026, 1, 1, i // 3)
            task = act(c, s, task, "comment", body=f"Note {i}").json()["record"]
            task = act(c, s, task, changes={"title": f"Change {i}"}).json()["record"]
    with s["session_factory"]() as session:
        expected = session.scalars(
            select(ProjectRecordEvent.id)
            .where(ProjectRecordEvent.record_id == task["id"], ProjectRecordEvent.kind == "comment")
            .order_by(ProjectRecordEvent.created_at, ProjectRecordEvent.id)
        ).all()
    assert len(expected) == 6
    path = f"events/{task['id']}"
    params = {"kind": "comment", "limit": 2}
    found = []
    for i in range(3):
        with (
            _reads(s, "project_record_events") as reads,
            patch.object(pm, "_event_projection", wraps=pm._event_projection) as project_event,
        ):
            page = _get(c, s, path, **params)
        assert page["total"] == 6 and len(page["items"]) == 2
        found.extend(row["id"] for row in page["items"])
        assert project_event.call_count == 2
        windows = [(sql, size) for sql, size in reads if "data_json" in sql]
        assert len(windows) == 1 and "LIMIT" in windows[0][0] and windows[0][1] <= 3
        if i == 0:
            changed = c.get(
                f"{BASE}/{path}",
                headers=_auth(s["owner_token"]),
                params={"kind": "patch", "cursor": page["next_cursor"]},
            )
            assert changed.status_code == 400
        params["cursor"] = page["next_cursor"]
    assert found == expected and params["cursor"] is None


def test_pins_cross_batch_boundary(project, root_client, root_state):
    c, s = root_client, root_state
    discussion = make(c, s, "Discussion")
    # Seed independent targets without making hundreds of unrelated API calls.
    links = []
    with s["session_factory"]() as session, transaction(session):
        sample = session.get(ProjectRecord, discussion["id"])
        for _ in range(501):
            identity = str(uuid4())
            common = {"data_json": sample.data_json, "version": 1, "created_at": sample.created_at}
            session.add(
                ProjectRecord(
                    id=identity,
                    project_instance_id=sample.project_instance_id,
                    kind="item",
                    updated_at=sample.updated_at,
                    **common,
                )
            )
            session.add(
                ProjectRecordVersion(
                    entry_id=identity,
                    author_id=s["owner_id"],
                    author_label="Owner",
                    origin="api",
                    **common,
                )
            )
            links.append({"relation": "documents", "target_id": identity, "target_version": 1})
    etag = _etag(c, s)
    for start in range(0, len(links), 100):
        page = {"kind": "page", "title": f"Notes {start}", "relations": links[start : start + 100]}
        response = _save(c, s, page, etag=etag)
        assert response.status_code == 201, response.text
        etag = response.json()["etag"]
    with _reads(s, "project_record_versions") as reads:
        result = act(c, s, discussion, "comment", body="Check all pins")
    assert result.status_code == 200, result.text
    assert [size for _, size in reads] == [500, 1]
