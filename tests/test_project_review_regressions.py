"""Regressions independently reproduced at e8254b63. Refs #287–#296."""

# ruff: noqa: F401, F811
import json
from uuid import uuid4

import pytest
from conftest import alembic_database_factory
from test_project_management import (
    act,
    alembic_session_factory,
    evidence,
    make,
    migrated_pg_engine,
    overview,
    pg_database_name,
    project,
    read,
    requirement,
    root_client,
    root_state,
)
from test_project_records import _auth, _browser, _etag, _save

from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, Role
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object


def accept(c, s, r, proofs=()):
    response = act(
        c,
        s,
        read(c, s, r),
        "assess",
        result="accepted",
        reason="Review accepted",
        evidence_ids=[p["id"] for p in proofs],
    )
    assert response.status_code == 200, response.text
    return response.json()["record"]


def test_review_child_proof_staleness_does_not_propagate(project, root_client, root_state):
    c, s = root_client, root_state
    uc = make(c, s, "UC", item_type="use_case")
    req = requirement(c, s, parent_id=uc["id"])
    ev = evidence(c, s, req, criteria=["component", "e2e"])
    req = accept(c, s, req, [ev])
    uc = accept(c, s, uc)
    result = act(c, s, ev, changes={"evidence": {**ev["data"]["evidence"], "outcome": "fail"}})
    assert result.status_code == 200, result.text
    assert read(c, s, req)["context"]["assessment"]["stale"] is True
    assert read(c, s, uc)["context"]["assessment"]["stale"] is True


def test_review_acceptance_ignores_dependencies_and_effective_status(
    project, root_client, root_state
):
    c, s = root_client, root_state
    req = requirement(c, s)
    ev = evidence(c, s, req, criteria=["component", "e2e"])
    predecessor = make(c, s, "Open predecessor")
    task = make(
        c,
        s,
        "Done dependent",
        status="done",
        relations=[
            {"relation": "implements", "target_id": req["id"]},
            {"relation": "depends_on", "target_id": predecessor["id"]},
        ],
    )
    assert read(c, s, task)["context"]["blockers"]
    blocked = act(
        c,
        s,
        req,
        "assess",
        result="accepted",
        reason="Must reject blocked work",
        evidence_ids=[ev["id"]],
    )
    assert blocked.status_code == 409, blocked.text
    done = act(c, s, predecessor, changes={"status": "done"})
    assert done.status_code == 200, done.text
    accept(c, s, req, [ev])
    repo = _save(
        c, s, {"kind": "repository", "title": "Repo", "owner": "example", "name": "example"}
    ).json()["record"]
    ref = {"repository_id": repo["id"], "kind": "issue", "number": 7}
    response = act(
        c,
        s,
        task,
        changes={
            "github_references": [ref],
            "leading_reference": ref,
            "status_authority": "github",
        },
    )
    assert response.status_code == 200, response.text
    assert read(c, s, task)["effective_status"] is None
    assert read(c, s, req)["context"]["assessment"]["stale"] is True
    blocked = act(
        c,
        s,
        read(c, s, req),
        "assess",
        result="accepted",
        reason="Unknown upstream is not done",
        evidence_ids=[ev["id"]],
    )
    assert blocked.status_code == 409, blocked.text


def test_review_legacy_put_can_persist_invalid_model(project, root_client, root_state):
    c, s = root_client, root_state
    req = requirement(c, s)
    response = _save(c, s, {"kind": "item", "title": req["data"]["title"]}, record_id=req["id"])
    assert response.status_code == 200, response.text
    record = response.json()["record"]
    assert record["data"]["item_type"] == "requirement" and record["data"]["criteria"]
    response = act(c, s, record, "comment", body="Discussion")
    assert response.status_code == 200, response.text


def test_review_reclassification_revision_lookup(project, root_client, root_state):
    c, s = root_client, root_state
    task = make(c, s, "Historical task title")
    task = act(c, s, task, changes={"title": "Updated task title"}).json()["record"]
    response = act(
        c,
        s,
        task,
        changes={
            "item_type": "requirement",
            "criteria": [{"id": "new", "description": "New requirement criterion"}],
            "requirement": {"original": "Explicit classification"},
        },
    )
    assert response.status_code == 200, response.text
    req = response.json()["record"]
    assert req["requirement_revision"] == 2
    response = _save(
        c,
        s,
        {
            "kind": "item",
            "item_type": "evidence",
            "title": "New proof",
            "evidence": {
                "requirement_id": req["id"],
                "requirement_revision": 2,
                "criteria": ["new"],
                "outcome": "pass",
                "subject": "Build",
                "scope": "Whole requirement",
                "source_url": "https://example.org/run",
                "observed_at": "2026-10-23T00:00:00Z",
            },
        },
    )
    assert response.status_code == 201, response.text


def test_review_nonleading_failure_discards_leading_success(
    project, root_client, root_state, monkeypatch
):
    c, s = root_client, root_state
    repo = _save(
        c,
        s,
        {
            "kind": "repository",
            "title": "Repo",
            "owner": "example",
            "name": "example",
            "github_id": 123,
            "sync_enabled": True,
        },
    ).json()["record"]
    leading = {"repository_id": repo["id"], "kind": "issue", "number": 7}
    secondary = {"repository_id": repo["id"], "kind": "pull", "number": 8}
    task = make(
        c,
        s,
        "Multiple refs",
        github_references=[leading, secondary],
        leading_reference=leading,
        status_authority="github",
    )
    from blockwart.services.project_github import ObservationError

    def get(path, token, timeout):
        if path == "/repositories/123":
            return {"id": 123, "full_name": "example/example"}
        if path.endswith("/issues/7"):
            return {"number": 7, "state": "closed"}
        raise ObservationError("not_found_or_concealed")

    monkeypatch.setenv("BLOCKWART_PROJECT_GITHUB_SYNC_ENABLED", "true")
    monkeypatch.setattr("blockwart.services.project_github._github_get", get)
    response = act(c, s, task, "sync_github")
    assert response.status_code == 200, response.text
    record = response.json()["record"]
    assert record["context"]["external"]["last_attempt"]["observations"][0]["ok"]
    assert record["effective_status"] == "done"


def test_completed_decision_linked_via_implements_is_not_implementation_proof(
    project, root_client, root_state
):
    c, s = root_client, root_state
    req = requirement(c, s)
    make(
        c,
        s,
        "Architecture decision",
        item_type="decision",
        status="done",
        relations=[{"relation": "implements", "target_id": req["id"]}],
    )
    entry = next(r for r in overview(c, s)["requirements"] if r["record"]["id"] == req["id"])
    assert entry["without_implementation"] is True


def test_review_stale_policy_used_for_credential_fetch(
    project, root_client, root_state, monkeypatch
):
    from uuid import uuid4

    from sqlalchemy import delete

    from blockwart.config import Settings
    from blockwart.models import ObjectGrant, Principal
    from blockwart.schemas.project_workspace import ProjectActionIn
    from blockwart.services.commands import WriteContext
    from blockwart.services.identity import principal_context
    from blockwart.services.project_management import apply_action
    from blockwart.services.read_access import read_access_for_principal

    c, s = root_client, root_state
    with s["session_factory"]() as session, transaction(session):
        upsert_object(
            session,
            CatalogObjectIn(
                id="race-review-ref",
                kind="credential_reference",
                label="Protected",
                data={
                    "schema_version": 1,
                    "provider": "vaultwarden",
                    "reference": {"item_hint": "private"},
                },
            ),
        )
        create_object_grant(
            session,
            principal_id=s["scoped_id"],
            object_id="work",
            role=Role.EDITOR,
            scope=GrantScope.SELF,
        )
        create_object_grant(
            session,
            principal_id=s["scoped_id"],
            object_id="race-review-ref",
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
    repo = _save(
        c,
        s,
        {
            "kind": "repository",
            "title": "Repo",
            "owner": "example",
            "name": "example",
            "github_id": 123,
            "sync_enabled": True,
            "credential_reference": "credential_reference:race-review-ref",
        },
    ).json()["record"]
    ref = {"repository_id": repo["id"], "kind": "issue", "number": 7}
    task = make(
        c,
        s,
        "Race target",
        github_references=[ref],
        leading_reference=ref,
        status_authority="github",
    )
    with s["session_factory"]() as session:
        principal = principal_context(
            session.get(Principal, s["scoped_id"]), service_token_audience="api"
        )
        access = read_access_for_principal(session, principal)
        context = WriteContext.from_read_access(access, channel="api")
    # Schedule the competing grant revocation after request authorization but before the write lock.
    with s["session_factory"]() as session, transaction(session):
        session.execute(
            delete(ObjectGrant).where(
                ObjectGrant.principal_id == s["scoped_id"],
                ObjectGrant.object_id == "race-review-ref",
            )
        )
    with s["session_factory"]() as session:
        project_instance = session.get(CatalogObject, "work").instance_id
    reads = []
    monkeypatch.setattr(
        "blockwart.services.project_github.Settings",
        lambda: Settings(
            project_github_sync_enabled=True,
            project_github_credential_files={
                f"{project_instance}/{repo['id']}/123/"
                "credential_reference:race-review-ref": "synthetic-not-a-real-file"
            },
        ),
    )
    monkeypatch.setattr(
        "blockwart.services.project_github._read_credential",
        lambda filename, timeout: reads.append(filename) or "synthetic-token",
    )
    monkeypatch.setattr(
        "blockwart.services.project_github._github_get",
        lambda path, token, timeout: (
            {"id": 123, "full_name": "example/example"}
            if path == "/repositories/123"
            else {"number": 7, "state": "closed"}
        ),
    )
    with s["session_factory"]() as session, transaction(session):
        result = apply_action(
            session,
            context,
            object_id="work",
            record_id=task["id"],
            payload=ProjectActionIn(action="sync_github"),
            expected_record=task["record_etag"],
            idempotency_key="review-race-" + uuid4().hex,
            idempotency_ttl_seconds=3600,
        )
        assert not read_access_for_principal(session, principal).policy.permissions_for(
            "race-review-ref"
        )
    assert reads == [] and result.record.effective_status is None
    assert (
        result.record.context["external"]["last_attempt"]["observations"][0]["error"]
        == "credential_not_accessible"
    )


def test_review_legacy_reorder_loses_adoption_and_duplicates(project, root_client, root_state):
    from uuid import uuid4

    from test_project_records import _etag

    c, s = root_client, root_state

    def source(values):
        with s["session_factory"]() as session, transaction(session):
            row = session.get(CatalogObject, "work")
            data = json.loads(row.data_json)
            data["next_actions"] = values
            row.data_json = json.dumps(data)
            row.revision += 1

    def adopt(index):
        response = c.post(
            "/api/v1/projects/work/workspace/import-legacy",
            headers={
                **_auth(s["owner_token"]),
                "If-Match": _etag(c, s),
                "Idempotency-Key": "review-legacy-" + uuid4().hex,
            },
            json={"field": "next_actions", "index": index, "text": "Adopt me"},
        )
        assert response.status_code == 200, response.text
        return response.json()["record"]

    source(["Adopt me", "Keep legacy"])
    first = adopt(0)
    source(["Keep legacy", "Adopt me"])
    entry = next(e for e in overview(c, s)["legacy"] if e["text"] == "Adopt me")
    assert entry["authority"] == "record"
    second = adopt(1)
    assert first["id"] == second["id"]
    assert read(c, s, second)["data"]["legacy_origin"]["index"] == 0


def test_legacy_duplicate_occurrences_require_reconciliation_after_source_change(
    project, root_client, root_state
):
    c, s = root_client, root_state

    def source(values):
        with s["session_factory"]() as session, transaction(session):
            row = session.get(CatalogObject, "work")
            data = json.loads(row.data_json)
            data["next_actions"] = values
            row.data_json = json.dumps(data)
            row.revision += 1

    def adopt(index):
        from uuid import uuid4

        from test_project_records import _etag

        return c.post(
            "/api/v1/projects/work/workspace/import-legacy",
            headers={
                **_auth(s["owner_token"]),
                "If-Match": _etag(c, s),
                "Idempotency-Key": "duplicate-legacy-" + uuid4().hex,
            },
            json={"field": "next_actions", "index": index, "text": "Same words"},
        )

    source(["Same words", "Same words", "Other"])
    first, second = adopt(0), adopt(1)
    assert first.status_code == second.status_code == 200
    assert first.json()["record"]["id"] != second.json()["record"]["id"]
    source(["Other", "Same words", "Same words"])
    entries = [e for e in overview(c, s)["legacy"] if e["text"] == "Same words"]
    assert all(e["reconciliation_required"] and not e["record_id"] for e in entries)
    assert adopt(1).status_code == 409
    assert adopt(2).status_code == 409
    response = c.get("/api/v1/projects/work/workspace/item", headers=_auth(s["owner_token"]))
    assert response.json()["total"] == 2


def source(s, values):
    with s["session_factory"]() as session, transaction(session):
        row = session.get(CatalogObject, "work")
        data = json.loads(row.data_json)
        data["next_actions"] = values
        row.data_json = json.dumps(data)
        row.revision += 1


def adopt(c, s, index):
    return c.post(
        "/api/v1/projects/work/workspace/import-legacy",
        headers={
            **_auth(s["owner_token"]),
            "If-Match": _etag(c, s),
            "Idempotency-Key": "r2-" + uuid4().hex,
        },
        json={"field": "next_actions", "index": index, "text": "Same words"},
    )


def test_duplicate_removal_requires_reconciliation(project, root_client, root_state):
    c, s = root_client, root_state
    source(s, ["Same words", "Same words"])
    first = adopt(c, s, 0)
    assert first.status_code == 200, first.text
    source(s, ["Same words"])
    entry = next(e for e in overview(c, s)["legacy"] if e["text"] == "Same words")
    repeated = adopt(c, s, 0)
    assert entry["authority"] == "reconciliation_required" and repeated.status_code == 409, (
        entry,
        repeated.status_code,
        repeated.json()["record"]["id"] == first.json()["record"]["id"],
    )


def test_requirement_overview_exposes_implementation_blocker(project, root_client, root_state):
    c, s = root_client, root_state
    req = requirement(c, s)
    blocker = make(c, s, "Missing external prerequisite", item_type="blocker")
    task = make(
        c,
        s,
        "Implementation",
        status="done",
        relations=[
            {"relation": "implements", "target_id": req["id"]},
            {"relation": "blocked_by", "target_id": blocker["id"]},
        ],
    )
    assert read(c, s, task)["context"]["blockers"]
    proof = evidence(c, s, req, criteria=["component", "e2e"])
    blocked = act(
        c,
        s,
        req,
        "assess",
        result="accepted",
        reason="Synthetic review",
        evidence_ids=[proof["id"]],
    )
    assert blocked.status_code == 409, blocked.text
    entry = next(r for r in overview(c, s)["requirements"] if r["record"]["id"] == req["id"])
    assert blocker["id"] in entry["blocked_by"], entry


def test_overview_marks_stale_acceptance_in_browser(project, root_client, root_state):
    from test_project_records import _browser

    c, s = root_client, root_state
    req = requirement(c, s)
    proof = evidence(c, s, req, criteria=["component", "e2e"])
    accepted = act(
        c,
        s,
        req,
        "assess",
        result="accepted",
        reason="Synthetic review",
        evidence_ids=[proof["id"]],
    )
    assert accepted.status_code == 200, accepted.text
    updated = act(
        c, s, proof, changes={"evidence": {**proof["data"]["evidence"], "outcome": "fail"}}
    )
    assert updated.status_code == 200, updated.text
    assert read(c, s, req)["context"]["assessment"]["stale"]
    _browser(c, s)
    page = c.get("/projects/work/workspace", headers={"Accept-Language": "en"})
    assert page.status_code == 200, page.text
    section = page.text.split('id="overview"', 1)[1].split("</section>", 1)[0]
    assert "Assessment needs review after changes" in section, section


def test_use_case_exception_is_current_at_creation(project, root_client, root_state):
    c, s = root_client, root_state
    uc = make(c, s, "Use case with explicitly excepted scope", item_type="use_case")
    req = requirement(c, s, parent_id=uc["id"])
    denied = act(c, s, uc, "assess", result="accepted", reason="Ordinary acceptance must fail")
    assert denied.status_code == 409, denied.text
    allowed = act(
        c,
        s,
        read(c, s, uc),
        "assess",
        result="exception",
        reason="Explicitly accept this missing requirement as an exception",
    )
    assert allowed.status_code == 200, allowed.text
    assessment = read(c, s, uc)["context"]["assessment"]
    assert assessment["unaccepted_requirements"] == [req["id"]], assessment
    assert assessment["result"] == "exception", assessment
    assert not assessment["stale"], assessment


def test_child_requirement_exception_is_current_and_can_be_used(project, root_client, root_state):
    c, s = root_client, root_state
    uc = make(c, s, "Use case", item_type="use_case")
    req = requirement(c, s, parent_id=uc["id"])
    r = act(c, s, req, "assess", result="exception", reason="Requirement is explicitly excepted")
    assert r.status_code == 200, r.text
    assert not read(c, s, req)["context"]["assessment"]["stale"]
    uc = accept(c, s, uc)
    assert not uc["context"]["assessment"]["stale"]


def test_scope_blockers_transitive_and_unrelated_exclusion(project, root_client, root_state):
    c, s = root_client, root_state
    req = requirement(c, s)
    unrelated = make(c, s, "Unrelated blocker", item_type="blocker")
    far = make(c, s, "Transitive archived predecessor", archived=True)
    mid = make(
        c,
        s,
        "Done immediate predecessor",
        status="done",
        relations=[{"relation": "depends_on", "target_id": far["id"]}],
    )
    make(
        c,
        s,
        "Implementation",
        status="done",
        relations=[
            {"relation": "implements", "target_id": req["id"]},
            {"relation": "depends_on", "target_id": mid["id"]},
        ],
    )
    entry = next(r for r in overview(c, s)["requirements"] if r["record"]["id"] == req["id"])
    assert entry["blocked_by"] == [far["id"]], (entry["blocked_by"], unrelated["id"])
    proof = evidence(c, s, req, criteria=["component", "e2e"])
    r = act(
        c,
        s,
        req,
        "assess",
        result="accepted",
        reason="Still transitively blocked",
        evidence_ids=[proof["id"]],
    )
    assert r.status_code == 409, r.text
    assert act(c, s, far, changes={"status": "done"}).status_code == 200
    req = accept(c, s, req, [proof])
    entry = next(r for r in overview(c, s)["requirements"] if r["record"]["id"] == req["id"])
    assert not entry["blocked_by"]
    _browser(c, s)
    page = c.get("/projects/work/workspace", headers={"Accept-Language": "en"})
    section = page.text.split('id="overview"', 1)[1].split("</section>", 1)[0]
    assert "Current assessment" in section, section
    assert "Assessment needs review after changes" not in section, section


def test_import_event_records_cardinality_and_reorder_preserves_provenance(
    project, root_client, root_state
):
    c, s = root_client, root_state
    source(s, ["Same words", "Other"])
    first = adopt(c, s, 0)
    assert first.status_code == 200, first.text
    identity = first.json()["record"]["id"]
    eventpath = f"/api/v1/projects/work/workspace/events/{identity}"
    before = c.get(eventpath, headers=_auth(s["owner_token"])).json()
    imported = next(e for e in before["items"] if e["kind"] == "import_legacy")
    assert imported["data"]["source_occurrences"] == 1, imported
    source(s, ["Other", "Same words"])
    again = adopt(c, s, 1)
    assert again.status_code == 200, again.text
    assert again.json()["record"]["id"] == identity
    after = c.get(eventpath, headers=_auth(s["owner_token"])).json()
    assert after == before
    assert again.json()["record"]["data"]["legacy_origin"]["index"] == 0


def test_generic_creation_cannot_bypass_ambiguous_legacy_reconciliation(
    project, root_client, root_state
):
    c, s = root_client, root_state
    source(s, ["Same words", "Same words"])
    imported = adopt(c, s, 1)
    assert imported.status_code == 200, imported.text
    source(s, ["Same words"])
    assert adopt(c, s, 0).status_code == 409
    response = _save(
        c,
        s,
        {
            "kind": "item",
            "title": "Same words",
            "legacy_origin": {"field": "next_actions", "index": 0, "text": "Same words"},
        },
    )
    assert response.status_code in {409, 422}, response.text


def test_exception_requires_review_after_excepted_child_changes(project, root_client, root_state):
    c, s = root_client, root_state
    uc = make(c, s, "Excepted use case", item_type="use_case")
    req = requirement(c, s, parent_id=uc["id"])
    response = act(c, s, uc, "assess", result="exception", reason="Accept missing child proof")
    assert response.status_code == 200, response.text
    assert not read(c, s, uc)["context"]["assessment"]["stale"]
    proof = evidence(c, s, req, criteria=["component", "e2e"])
    accept(c, s, req, [proof])
    assert read(c, s, uc)["context"]["assessment"]["stale"]


def test_exception_tracks_later_changes_to_already_stale_child_proof(
    project, root_client, root_state
):
    c, s = root_client, root_state
    uc = make(c, s, "Excepted stale child", item_type="use_case")
    req = requirement(c, s, parent_id=uc["id"])
    proof = evidence(c, s, req, criteria=["component", "e2e"])
    accept(c, s, req, [proof])
    changed = act(
        c, s, proof, changes={"evidence": {**proof["data"]["evidence"], "outcome": "fail"}}
    )
    assert changed.status_code == 200, changed.text
    proof = changed.json()["record"]
    assert read(c, s, req)["context"]["assessment"]["stale"]
    response = act(
        c, s, uc, "assess", result="exception", reason="Explicitly except failed child proof"
    )
    assert response.status_code == 200, response.text
    assert not read(c, s, uc)["context"]["assessment"]["stale"]
    changed = act(
        c, s, proof, changes={"evidence": {**proof["data"]["evidence"], "outcome": "pass"}}
    )
    assert changed.status_code == 200, changed.text
    assert read(c, s, uc)["context"]["assessment"]["stale"]


def test_generic_creation_cannot_forge_unique_legacy_provenance(project, root_client, root_state):
    c, s = root_client, root_state
    source(s, ["Same words"])
    response = _save(
        c,
        s,
        {
            "kind": "item",
            "title": "Forged adoption",
            "legacy_origin": {"field": "next_actions", "index": 0, "text": "Same words"},
        },
    )
    assert response.status_code == 422, response.text
    assert adopt(c, s, 0).status_code == 200


@pytest.mark.parametrize("phase", ["metadata", "object"])
@pytest.mark.parametrize("change", ["deactivate", "source"])
def test_github_acquisition_rechecks_before_next_get_and_persistence(
    project, root_client, root_state, monkeypatch, phase, change,
):
    """Real sync pipeline, no provider mock bypass: revoke/change between GETs. Refs #297."""
    from sqlalchemy import func, select

    from blockwart.models import IdempotencyRecord, Principal, ProjectRecord, ProjectRecordEvent

    c, s = root_client, root_state
    repo = _save(c, s, {
        "kind": "repository", "title": "Bound source", "owner": "example", "name": "repo",
        "github_id": 123, "sync_enabled": True,
    }).json()["record"]
    ref = {"repository_id": repo["id"], "kind": "issue", "number": 7}
    task = make(c, s, "Bound observation", github_references=[ref])
    with s["session_factory"]() as db:
        events = db.scalar(select(func.count()).select_from(ProjectRecordEvent))
        keys = db.scalar(select(func.count()).select_from(IdempotencyRecord))
        version = db.get(ProjectRecord, task["id"]).version
    calls = []

    def get(path, token, timeout):
        calls.append(path)
        if (phase == "metadata") == (len(calls) == 1):
            with s["session_factory"]() as db, transaction(db):
                if change == "deactivate":
                    db.get(Principal, s["owner_id"]).active = False
                else:
                    db.get(CatalogObject, "work").revision += 1
        if path == "/repositories/123":
            return {"id": 123, "full_name": "example/repo", "private": False}
        return {"number": 7, "state": "closed"}

    monkeypatch.setenv("BLOCKWART_PROJECT_GITHUB_SYNC_ENABLED", "true")
    monkeypatch.setattr("blockwart.services.project_github._github_get", get)
    result = act(c, s, task, "sync_github")
    assert result.status_code == (404 if change == "deactivate" else 412), result.text
    assert len(calls) == (1 if phase == "metadata" else 2)
    with s["session_factory"]() as db:
        assert db.get(ProjectRecord, task["id"]).version == version
        assert db.scalar(select(func.count()).select_from(ProjectRecordEvent)) == events
        assert db.scalar(select(func.count()).select_from(IdempotencyRecord)) == keys


def test_github_freshness_rechecks_existing_acceptance_without_rewriting_history(
    project, root_client, root_state, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    from blockwart.services import project_github, project_management, project_snapshot

    c, s = root_client, root_state
    now = datetime(2026, 11, 1, tzinfo=UTC)
    remote = "closed"

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return now.astimezone(tz)

    def get(path, token, timeout):
        if path == "/repositories/123":
            return {"id": 123, "full_name": "example/project"}
        assert path == "/repos/example/project/issues/7"
        return {"number": 7, "state": remote}

    for module in (project_github, project_management, project_snapshot):
        monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setenv("BLOCKWART_PROJECT_GITHUB_SYNC_ENABLED", "true")
    monkeypatch.setattr(project_github, "_github_get", get)
    repo = _save(
        c,
        s,
        {
            "kind": "repository",
            "title": "Source",
            "owner": "example",
            "name": "project",
            "github_id": 123,
            "sync_enabled": True,
        },
    ).json()["record"]
    ref = {"repository_id": repo["id"], "kind": "issue", "number": 7}
    req = requirement(c, s)
    proof = evidence(c, s, req, criteria=["component", "e2e"])
    task = make(
        c,
        s,
        "Remote work",
        github_references=[ref],
        status_authority="github",
        leading_reference=ref,
        relations=[{"relation": "implements", "target_id": req["id"]}],
    )

    def sync():
        result = act(c, s, read(c, s, task), "sync_github")
        assert result.status_code == 200, result.text
        return result.json()["record"]["effective_status"]

    def assessments():
        events = c.get(
            f"/api/v1/projects/work/workspace/events/{req['id']}?kind=assess",
            headers=_auth(s["owner_token"]),
        )
        return events.json()["items"]

    def check(stale):
        view = overview(c, s)
        entry = view["requirements"][0]
        assert view["coverage"]["accepted"] == int(not stale)
        assert entry["assessment"].get("stale", False) is stale
        assert entry["record"]["context"]["assessment"]["stale"] is stale
        assert entry["fulfillment"]["evidence_ids"] == [proof["id"]]

    assert sync() == "done"
    assert not assessments() and overview(c, s)["coverage"]["accepted"] == 0
    accept(c, s, req, [proof])
    history = assessments()
    assert len(history) == 1
    now += timedelta(seconds=900)
    check(False)
    now += timedelta(seconds=1)
    assert read(c, s, task)["effective_status"] is None
    check(True)
    assert sync() == "done"
    check(False)
    now += timedelta(seconds=901)
    remote = "open"
    assert sync() == "open"
    check(True)
    assert assessments() == history

    # A read that starts exactly at expiry must use the same clock for the
    # task status and the assessment, even if projection takes another second.
    remote = "closed"
    now += timedelta(seconds=1)
    assert sync() == "done"
    now += timedelta(seconds=900)

    class LaterClock(Clock):
        @classmethod
        def now(cls, tz):
            return super().now(tz) + timedelta(seconds=1)

    monkeypatch.setattr(project_github, "datetime", LaterClock)
    assert read(c, s, task)["effective_status"] == "done"
    check(False)
    assert assessments() == history

    now += timedelta(seconds=1)
    _browser(c, s)
    base = "/projects/work/workspace"
    for path in (base, f"{base}/record/{req['id']}", f"{base}/record/{task['id']}"):
        page = c.get(path, headers={"Accept-Language": "en"})
        assert page.status_code == 200
        assert "After 15 minutes" in page.text
        assert "Sync never grants acceptance" in page.text
    german = c.get(f"{base}/record/{req['id']}?lang=de")
    assert "Nach 15 Minuten" in german.text
