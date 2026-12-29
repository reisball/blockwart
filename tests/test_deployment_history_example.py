"""Worked example for docs/deployment-history.md; only the disposable test catalog."""

import json
from datetime import date, timedelta

import pytest
from catalog_root_support import _authorization, root_client, root_state  # noqa: F401
from httpx import HTTPStatusError

SERVICE = "/api/v1/objects/orbit"
JOURNAL = "/api/v1/projects/orbit-rollouts/chronology"
# Exact reviewed inventory, not a prefix query or a scan of service keys.
KEYS = (
    "previous_17",
    "previous_18",
    "previous_19",
    "previous_20",
    "previous_21",
    "previous_22",
    "previous_23",
    "previous_24",
    "previous_25",
    "previous_26",
    "previous_27",
    "previous_28",
    "previous_29",
    "previous_30",
    "previous_31",
    "previous_32",
)
CURRENT = {
    "schema_version": 1,
    "service_information": {"running_version": "2.4.33"},
    "release_monitoring": {
        "enabled": True,
        "provider": "github_releases",
        "interval_seconds": 86400,
        "github": {"owner": "example-org", "repo": "orbit"},
    },
    "deployment_sequence": 33,
    "deployment_journal": JOURNAL,
    "previous_window_enabled": False,
}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _deployment(number):
    event = {
        "service": "orbit",
        "sequence": number,
        "version": f"2.4.{number}",
        "installed": str(date(2026, 1, 1) + timedelta(days=number - 1)),
        "operator": "Ops",
        "rollback_ref": f"https://archive.example.invalid/orbit/{number}",
        "notes": "Überprüfung OK.",
    }
    event["notes"] += "." * (2890 - len(_json(event)))
    return event


@pytest.fixture
def example(root_client, root_state):  # noqa: F811
    client = root_client
    client.headers.update(_authorization(root_state["owner_token"]))
    client.post(
        "/api/v1/roots",
        headers={"Idempotency-Key": "create-orbit-rollouts"},
        json={
            "id": "orbit-rollouts",
            "kind": "project",
            "label": "Orbit rollouts",
            "data": {
                "schema_version": 1,
                "category": "implementation",
                "project_status": "planned",
            },
        },
    ).raise_for_status()
    history = {key: _deployment(n) for n, key in enumerate(KEYS, 17)}
    assert sum(len(_json(value)) for value in history.values()) == 46_240
    created = client.post(
        "/api/v1/objects/existing-object/children",
        headers={"Idempotency-Key": "create-orbit-service"},
        json={
            "id": "orbit",
            "kind": "service",
            "label": "Orbit",
            "lifecycle": "active",
            "health": "healthy",
            "provenance": {"source_type": "manual", "managed_by": "Ops", "manual_override": True},
            "data": {**CURRENT, **history},
        },
    ).raise_for_status()
    client.post(
        SERVICE + "/access/grants",
        headers={"If-Match": created.headers["etag"]},
        json={"principal_id": root_state["scoped_id"], "role": "viewer", "scope": "self"},
    ).raise_for_status()
    client.post(
        SERVICE + "/comments",
        headers={"Idempotency-Key": "orbit-service-note"},
        json={"body": "Current checks passed."},
    ).raise_for_status()
    return client, _authorization(root_state["scoped_token"])


def _document(source):
    # Only writable fields of this fully visible Service, never computed health or staleness.
    fields = ("id", "kind", "label", "status", "lifecycle", "summary", "data")
    return {
        **{key: source[key] for key in fields},
        "health": source["manual_health"],
        "provenance": {k: v for k, v in source["provenance"].items() if k != "is_stale"},
    }


def _preview(client, source, document):
    return client.post(
        SERVICE + "/update-preview", headers={"If-Match": source["etag"]}, json=document
    ).raise_for_status()


def _measure(client, stage):
    read = client.get(SERVICE).raise_for_status()
    source = read.json()
    document = _document(source)
    proposal = json.loads(_json(document))
    proposal["data"]["service_information"]["running_version"] = "2.4.34"
    preview = _preview(client, source, proposal)
    assert [d["path"] for d in preview.json()["diff"]] == [
        "/data/service_information/running_version"
    ]
    sizes = {
        "document": len(_json(document).encode()),
        "comments": len(_json(source["recent_comments"]).encode()),
        "full_get": len(read.content),
        "preview_request": len(preview.request.content),
        "preview_response": len(preview.content),
    }
    print(stage, sizes)
    return source, sizes


def _access(client, reader):
    assert client.get(JOURNAL, headers=reader).status_code == 404
    view = client.get(SERVICE, headers=reader).raise_for_status().json()
    assert view["data"]["service_information"] == CURRENT["service_information"]
    access = client.get(SERVICE + "/access").raise_for_status().json()
    return view["capabilities"], access["direct_grants"], access["effective_access"]


def _manifest(source):
    return [
        {
            "source": source["ref"],
            "revision": source["revision"],
            "provenance": _document(source)["provenance"],
            "path": f"/data/{key}",
            "deployment": source["data"][key],
        }
        for key in KEYS
    ]


def _append(client, record, headers=None):
    number = record["deployment"]["sequence"]
    return (
        client.post(
            JOURNAL,
            headers={**(headers or {}), "Idempotency-Key": f"orbit-deployment-{number:04}"},
            json={"kind": "implementation", "body": f"```json\n{_json(record)}\n```"},
        )
        .raise_for_status()
        .json()
    )


def _history(client, path, headers=None):
    assert path == JOURNAL
    records = []
    params = {"limit": 10}
    while True:
        page = client.get(path, params=params, headers=headers).raise_for_status().json()
        for entry in page["items"]:
            assert entry["kind"] == "implementation"
            records.append(
                json.loads(entry["body"].removeprefix("```json\n").removesuffix("\n```"))
            )
        if not page["next_cursor"]:
            return sorted(records, key=lambda row: row["deployment"]["sequence"])
        params["cursor"] = page["next_cursor"]


def _prepare(client, source, headers=None):
    # This dedicated chronology starts empty. No missing, different or duplicate copies.
    if _history(client, source["data"]["deployment_journal"], headers) != _manifest(source):
        raise ValueError("unverified copy")
    document = _document(source)
    document["data"] = source["data"].copy()
    for key in KEYS:
        del document["data"][key]
    preview = _preview(client, source, document)
    diff = preview.json()["diff"]
    assert all(entry["operation"] == "removed" for entry in diff)
    assert [entry["path"] for entry in diff] == [
        f"/data/{key}/{field}" for key in KEYS for field in sorted(source["data"][key])
    ]
    return document


def test_separate_history_preserves_current_service(example):
    client, reader = example
    source, before = _measure(client, "before")
    access = _access(client, reader)
    assert source["relationships"] and len(source["recent_comments"]) == 1
    assert not _history(client, JOURNAL)
    backup = json.loads(_json(source))
    assert backup == source
    manifest = _manifest(backup)
    for record in manifest:
        assert not _append(client, record)["replayed"]
    assert _append(client, manifest[0])["replayed"]
    reviewed = _prepare(client, backup)
    assert reviewed["data"] == CURRENT
    # Separate removal step, bound to the reviewed Service, not the Project ETag.
    client.put(SERVICE, headers={"If-Match": source["etag"]}, json=reviewed).raise_for_status()
    current, after = _measure(client, "after")
    assert _document(current) == reviewed
    for field in ("relationships", "capabilities", "release_monitoring", "recent_comments"):
        assert current[field] == source[field]
    assert _access(client, reader) == access
    for key in ("document", "full_get", "preview_request"):
        assert before[key] - after[key] >= 46_240

    # Later backfill of older events must not change the Service or become its predecessor.
    for number in range(1, 17):
        _append(client, {"source": "Ops ledger", "revision": 1, "deployment": _deployment(number)})
    stable, grown = _measure(client, "doubled")
    assert stable == current and grown == after
    history = _history(client, stable["data"]["deployment_journal"])
    assert len(history) == 32
    previous = history[-1]["deployment"]
    assert previous["sequence"] == stable["data"]["deployment_sequence"] - 1
    assert previous["version"] == "2.4.32"
    assert previous["rollback_ref"] == "https://archive.example.invalid/orbit/32"


def test_no_removal_on_failed_copy_verification_or_stale_revision(example):
    client, reader = example
    source = client.get(SERVICE).raise_for_status().json()
    records = _manifest(source)
    _append(client, records[0])
    with pytest.raises(HTTPStatusError) as failed:
        _append(client, records[1], reader)
    assert failed.value.response.status_code == 404
    with pytest.raises(ValueError, match="unverified copy"):
        _prepare(client, source)
    for record in records[1:]:
        _append(client, record)
    with pytest.raises(HTTPStatusError) as unreadable:
        _prepare(client, source, reader)
    assert unreadable.value.response.status_code == 404
    with pytest.raises(ValueError, match="unverified copy"):
        _prepare(client, {**source, "revision": source["revision"] + 1})
    assert client.get(SERVICE).json() == source
    reviewed = _prepare(client, source)
    client.post(
        SERVICE + "/comments",
        headers={"Idempotency-Key": "orbit-intervening-comment"},
        json={"body": "Concurrent note."},
    ).raise_for_status()
    stale = client.put(SERVICE, headers={"If-Match": source["etag"]}, json=reviewed)
    assert stale.status_code == 412
    assert client.get(SERVICE).json()["data"] == source["data"]
