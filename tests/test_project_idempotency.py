"""REST receipt identity and replay ordering for project records. Refs #568–#571."""

# ruff: noqa: F811 -- shared authenticated fixtures
from hashlib import sha256
from uuid import uuid4

import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from instance_support import replace_instance
from sqlalchemy import select
from test_project_management import act, make, read
from test_project_records import _auth, _etag, _save
from test_project_research import API, body, page, study  # noqa: F401
from test_project_review_regressions import source

from blockwart.models import IdempotencyRecord


def _get(client, state, path):
    result = client.get(f"{API}/{path}", headers=_auth(state["owner_token"]))
    assert result.status_code == 200, result.text
    return result.json()


def _assert_replay(first, retry):
    assert retry.status_code == 200, retry.text
    assert retry.headers["etag"] == first.headers["etag"]
    assert retry.json() == {**first.json(), "replayed": True}


@pytest.mark.parametrize(
    ("field", "default"),
    [("priority", "normal"), ("archived", False), ("relations", []), ("body", "")],
)
def test_put_omission_is_not_an_explicit_reset(study, field, default):
    c, s = study
    if field == "body":
        record = page(c, s, "Idea", body("idea"))
    else:
        dependency = make(c, s, "Dependency")
        record = make(
            c,
            s,
            "Task",
            priority="high",
            archived=True,
            relations=[{"relation": "depends_on", "target_id": dependency["id"]}],
        )
    payload = {"kind": record["kind"], "title": "New title"}
    request = {"record_id": record["id"], "etag": _etag(c, s), "key": uuid4().hex}
    first = _save(c, s, payload, **request)
    assert first.status_code == 200, first.text
    preserved = first.json()["record"]
    assert preserved["version"] == 2
    assert preserved["data"][field] == record["data"][field] != default
    _assert_replay(first, _save(c, s, payload, **request))

    explicit = {**payload, field: default}
    assert _save(c, s, explicit, **request).status_code == 409
    assert _etag(c, s) == first.json()["etag"]
    assert _get(c, s, f"history/{record['id']}")["total"] == 2
    reset = _save(c, s, explicit, record_id=record["id"])
    if field == "body":
        # A structured research page cannot be turned into an empty prose page.
        assert reset.status_code == 422
    else:
        assert reset.status_code == 200, reset.text
        assert reset.json()["record"]["version"] == 3
        assert read(c, s, record)["data"][field] == default


def _linked_task(c, s):
    repository = _save(
        c,
        s,
        {
            "kind": "repository",
            "title": "Code",
            "owner": "example",
            "name": "code",
            "github_id": 123,
            "sync_enabled": True,
        },
    )
    assert repository.status_code == 201, repository.text
    ref = {"repository_id": repository.json()["record"]["id"], "kind": "issue", "number": 7}
    return make(c, s, "Linked", github_references=[ref]), ref


@pytest.mark.parametrize("identifier", ["short_code", "id"])
def test_sync_receipt_precedes_new_github_reads(study, monkeypatch, identifier):
    c, s = study
    task, ref = _linked_task(c, s)
    other = make(c, s, "Other", github_references=[ref])
    calls = []

    def get(path, token, timeout):
        calls.append(path)
        if path == "/repositories/123":
            return {"id": 123, "full_name": "example/code", "private": False}
        return {"number": 7, "state": "closed"}

    monkeypatch.setenv("BLOCKWART_PROJECT_GITHUB_SYNC_ENABLED", "true")
    monkeypatch.setattr("blockwart.services.project_github._github_get", get)
    key = uuid4().hex

    def sync(record):
        return act(c, s, {**record, "id": record[identifier]}, "sync_github", key=key)

    first = sync(task)
    assert first.status_code == 200, first.text
    assert not first.json()["replayed"]
    _assert_replay(first, sync(task))
    assert sync(other).status_code == 409
    assert calls == ["/repositories/123", "/repos/example/code/issues/7"]
    assert _get(c, s, f"events/{task['id']}?kind=sync_github")["total"] == 1
    assert read(c, s, task)["version"] == task["version"] + 1
    assert read(c, s, other)["version"] == other["version"]
    assert _etag(c, s) == first.json()["etag"]


def test_patch_receipt_precedes_validation_against_later_edits(study):
    c, s = study
    task, ref = _linked_task(c, s)
    changes = {"status_authority": "github", "leading_reference": ref}
    key = uuid4().hex
    first = act(c, s, task, changes=changes, key=key)
    assert first.status_code == 200, first.text
    linked = first.json()["record"]
    assert linked["data"]["status_authority"] == "github"
    local = {"status_authority": "local", "leading_reference": None, "github_references": []}
    later = act(c, s, linked, changes=local)
    assert later.status_code == 200, later.text

    _assert_replay(first, act(c, s, task, changes=changes, key=key))
    assert act(c, s, task, changes={**changes, "priority": "high"}, key=key).status_code == 409
    current = read(c, s, task)
    assert current["version"] == 3
    assert {field: current["data"][field] for field in local} == local
    assert act(c, s, current, changes=changes, key=key).status_code == 409
    assert act(c, s, current, changes=changes).status_code == 422
    assert _get(c, s, f"events/{task['id']}?kind=patch")["total"] == 2
    assert _get(c, s, f"history/{task['id']}")["total"] == 3
    assert _etag(c, s) == later.json()["etag"]


@pytest.mark.parametrize(
    ("values", "fresh_status"),
    [(["Other"], 412), (["Other", "Adopt"], 412), (["Adopt", "Adopt"], 409)],
    ids=["removed", "reordered", "ambiguous"],
)
def test_import_receipt_precedes_changed_occurrence_checks(study, values, fresh_status):
    c, s = study
    source(s, ["Adopt", "Other"])
    origin = {"field": "next_actions", "index": 0, "text": "Adopt"}
    initial = _etag(c, s)
    key = uuid4().hex

    def submit(etag, request_key):
        return c.post(
            f"{API}/import-legacy",
            headers={**_auth(s["owner_token"]), "If-Match": etag, "Idempotency-Key": request_key},
            json=origin,
        )

    first = submit(initial, key)
    assert first.status_code == 200, first.text
    record = first.json()["record"]
    events = _get(c, s, f"events/{record['id']}")
    assert events["total"] == 1
    assert events["items"][0]["data"]["origin"] == origin
    source(s, values)
    latest = _etag(c, s)
    _assert_replay(first, submit(initial, key))
    assert submit(latest, key).status_code == 409
    assert submit(latest, uuid4().hex).status_code == fresh_status
    assert _get(c, s, f"events/{record['id']}") == events
    assert _get(c, s, "item")["total"] == 1
    assert read(c, s, record)["data"]["legacy_origin"] == origin
    assert _get(c, s, f"history/{record['id']}")["total"] == 1
    assert _etag(c, s) == latest


@pytest.mark.parametrize("change", ["expired", "recreated"])
def test_import_receipt_requires_unexpired_key_and_same_instance(study, change):
    c, s = study
    source(s, ["Adopt", "Other"])
    key = uuid4().hex
    headers = {**_auth(s["owner_token"]), "If-Match": _etag(c, s), "Idempotency-Key": key}
    origin = {"field": "next_actions", "index": 0, "text": "Adopt"}
    path = f"{API}/import-legacy"
    first = c.post(path, headers=headers, json=origin)
    assert first.status_code == 200, first.text
    # Another valid occurrence still needs the current project revision for a new import.
    other = {**origin, "index": 1, "text": "Other"}
    stale = {**headers, "Idempotency-Key": uuid4().hex}
    assert c.post(path, headers=stale, json=other).status_code == 412
    source(s, ["Other"])
    with s["session_factory"]() as session, session.begin():
        if change == "expired":
            receipt = session.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.key_hash == sha256(key.encode()).hexdigest()
                )
            )
            receipt.expires_at = receipt.created_at
        else:
            replace_instance(session, "work")
    latest = _etag(c, s)
    response = c.post(path, headers=headers, json=origin)
    assert response.status_code == (412 if change == "expired" else 409), response.text
    assert _etag(c, s) == latest
    assert _get(c, s, "item")["total"] == (1 if change == "expired" else 0)
