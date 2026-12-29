"""Manual project sync: acquisition budget, repository failures and leading status."""

# ruff: noqa: F811 -- imported fixtures are injected by name.
import json
from ipaddress import ip_address
from types import SimpleNamespace

import pytest
from catalog_root_support import root_client, root_state  # noqa: F401
from test_project_context import work  # noqa: F401
from test_project_management import act, make, read
from test_project_records import _save

from blockwart.services import project_github as github


@pytest.fixture
def repositories(work, monkeypatch):
    client, state = work
    monkeypatch.setenv("BLOCKWART_PROJECT_GITHUB_SYNC_ENABLED", "true")

    def add(number):
        response = _save(client, state, {
            "kind": "repository", "owner": "example", "name": f"repo{number}",
            "title": f"Repo {number}", "github_id": number, "sync_enabled": True,
        })
        assert response.status_code == 201, response.text
        return response.json()["record"]["id"]

    return add(123), add(456)


def sync(client, state, task):
    response = act(client, state, task, "sync_github")
    assert response.status_code == 200, response.text
    return response.json()["record"]


@pytest.mark.parametrize("phase", ["preparation", "issue_gate", "short_timeout"])
def test_acquisition_deadline(work, repositories, monkeypatch, phase):
    client, state = work
    first, second = repositories
    refs = [
        {"repository_id": first, "kind": "issue", "number": 1},
        {"repository_id": second, "kind": "issue", "number": 2},
        {"repository_id": first, "kind": "issue", "number": 3},
    ]
    task = make(client, state, "Bounded sync", github_references=refs)
    refs = task["data"]["github_references"]
    elapsed = 0.0
    calls, late_lookups = [], []
    authority, record = github._current_sync_authority, github._record

    def prepare(*args, **kwargs):
        nonlocal elapsed
        if phase == "preparation":
            elapsed = 8.01
        elif phase == "short_timeout":
            elapsed = 7.9375

    def check(*args, **kwargs):
        nonlocal elapsed
        result = authority(*args, **kwargs)
        if phase == "issue_gate" and calls and calls[-1][0] == "/repositories/456":
            elapsed = 8.0
        return result

    def lookup(session, project, identity):
        if elapsed >= 8.0:
            late_lookups.append(identity)
        return record(session, project, identity)

    def get(path, token, timeout):
        calls.append((path, timeout))
        number = int(path.rsplit("/", 1)[1])
        if path.startswith("/repositories/"):
            return {"id": number, "full_name": f"example/repo{number}"}
        return {"number": number, "state": "closed"}

    monkeypatch.setattr(github, "time", SimpleNamespace(monotonic=lambda: elapsed))
    monkeypatch.setattr(github, "_credential", prepare)
    monkeypatch.setattr(github, "_current_sync_authority", check)
    monkeypatch.setattr(github, "_record", lookup)
    monkeypatch.setattr(github, "_github_get", get)
    result = sync(client, state, task)
    observations = result["context"]["external"]["last_attempt"]["observations"]
    if phase == "short_timeout":
        assert all(0 < timeout <= 0.0625 for _, timeout in calls)
        assert all(item["ok"] for item in observations)
        return
    if phase == "issue_gate":
        assert [path for path, _ in calls] == [
            "/repositories/123", "/repos/example/repo123/issues/1", "/repositories/456",
        ]
        assert observations[0]["ok"] and observations[0]["state"] == "closed"
        observations, refs = observations[1:], refs[1:]
    else:
        assert calls == []
    assert late_lookups == []
    assert observations == [
        {"reference": ref, "ok": False, "error": "budget_exhausted"} for ref in refs
    ]


def test_metadata_failure_is_cached_only_for_one_sync(work, repositories, monkeypatch):
    client, state = work
    first, second = repositories
    refs = [
        {"repository_id": first, "kind": "issue", "number": 1},
        {"repository_id": first, "kind": "pull", "number": 2},
        {"repository_id": second, "kind": "issue", "number": 3},
        {"repository_id": first, "kind": "issue", "number": 4},
    ]
    task = make(client, state, "Rate limited source", github_references=refs)
    calls = []
    limited = True

    def request(*, path, **kwargs):
        calls.append(path)
        if limited and path == "/repositories/123":
            return 429, {}, b""
        number = int(path.rsplit("/", 1)[1])
        if path.startswith("/repositories/"):
            data = {"id": number, "full_name": f"example/repo{number}"}
        else:
            data = {"number": number, "state": "open"}
        return 200, {}, json.dumps(data).encode()

    monkeypatch.setattr(github, "_resolve", lambda *a, **k: (ip_address("8.8.8.8"),))
    monkeypatch.setattr(github, "_request", request)
    result = sync(client, state, task)
    assert calls == ["/repositories/123", "/repositories/456", "/repos/example/repo456/issues/3"]
    external = result["context"]["external"]
    observations = external["last_attempt"]["observations"]
    assert [item["reference"]["number"] for item in observations] == [1, 2, 3, 4]
    assert [item.get("error") for item in observations] == [
        "rate_limited", "rate_limited", None, "rate_limited",
    ]
    assert observations[2]["ok"] and not external["fresh"] and external["last_success"] is None

    limited = False
    calls.clear()
    recovered = sync(client, state, result)
    assert calls == [
        "/repositories/123", "/repos/example/repo123/issues/1", "/repos/example/repo123/pulls/2",
        "/repositories/456", "/repos/example/repo456/issues/3", "/repos/example/repo123/issues/4",
    ]
    external = recovered["context"]["external"]
    assert external["fresh"] and external["last_success"] == external["last_attempt"]


def test_last_success_tracks_leading_issue_not_secondary_pull(work, repositories, monkeypatch):
    client, state = work
    first, _ = repositories
    leading = {"repository_id": first, "kind": "issue", "number": 7}
    secondary = {"repository_id": first, "kind": "pull", "number": 8}
    task = make(
        client, state, "Leading issue", status="in_progress", status_authority="github",
        github_references=[secondary, leading], leading_reference=leading,
    )
    remote = "closed"

    def get(path, token, timeout):
        if path == "/repositories/123":
            return {"id": 123, "full_name": "example/repo123"}
        if path.endswith("/pulls/8"):
            raise github.ObservationError("not_found_or_concealed")
        if remote is None:
            raise github.ObservationError("rate_limited")
        return {"number": 7, "state": remote}

    monkeypatch.setattr(github, "_github_get", get)
    closed = sync(client, state, task)
    assert closed["effective_status"] == "done" and closed["data"]["status"] == "in_progress"
    external = closed["context"]["external"]
    success = external["last_attempt"]
    assert external["last_success"] == success
    assert success["observations"][0]["error"] == "not_found_or_concealed"

    remote = None
    failed = read(client, state, sync(client, state, closed))
    external = failed["context"]["external"]
    assert failed["effective_status"] is None and not external["fresh"]
    assert external["last_attempt"]["observations"][1]["error"] == "rate_limited"
    assert external["last_success"] == success
    detail = client.get(f"/projects/work/workspace/record/{task['id']}?lang=en")
    assert detail.status_code == 200
    assert "<dt>Effective work status</dt><dd>Unknown</dd>" in detail.text
    attempt, retained = detail.text.split("Last synchronization attempt</h4>")[1].split(
        "<h4>Last successful observation (retained on failures)</h4>"
    )
    assert "GitHub rate limit reached" in attempt
    retained = retained.split("</section>")[0]
    assert "Closed" in retained and "GitHub resource unavailable or concealed" in retained

    remote = "open"
    reopened = sync(client, state, failed)
    external = reopened["context"]["external"]
    assert reopened["effective_status"] == "open" and reopened["data"]["status"] == "in_progress"
    assert external["last_success"] == external["last_attempt"]
    assert external["last_success"]["observations"][1]["state"] == "open"
