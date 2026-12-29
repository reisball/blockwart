"""Synthetic limited-client and authorization regressions for audit reads (#746)."""

import json

import pytest
from test_authorized_reads import (
    _authorization,
    _mcp_fetcher,
)
from test_authorized_reads import (
    authorized_client as authorized_client,
)
from test_authorized_reads import (
    authorized_read_state as authorized_read_state,
)
from test_reference_content_boundary import LOCATOR, REF_ID, document

from blockwart.domain.auth import GrantScope, Role
from blockwart.mcp.server import ToolInputError, UpstreamError, call_tool
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.audit import add_audit_event
from blockwart.services.catalog import upsert_object

TOOL = "blockwart.list_audit_events"
SERVICE = "demo-service"


def _get(client, token, object_id, **params):
    return client.get(
        f"/api/v1/objects/{object_id}/audit-events", params=params, headers=_authorization(token)
    )


def _call(client, token, object_id, **params):
    return call_tool(
        TOOL, {"object_id": object_id, **params}, fetcher=_mcp_fetcher(client, token)
    )


def _bounded(client, token, object_id, **params):
    response = _get(client, token, object_id, **params)
    assert response.status_code == 200
    assert len(response.content) <= 30_000
    result = _call(client, token, object_id, **params)
    raw = result["content"][0]["text"]
    assert len(raw.encode()) <= 30_000
    assert json.loads(raw[:64_000]) == response.json()
    assert json.loads(json.dumps(result)[:64_000]) == result
    return response.json()


def _reassemble(client, token, object_id, event_id):
    params = {"projection": "part", "event_id": event_id}
    serialized = ""
    while True:
        part = _bounded(client, token, object_id, **params)
        assert part["projection"] == "part" and part["event_id"] == event_id
        assert part["offset"] == len(serialized) and part["fragment"]
        serialized += part["fragment"]
        if not part["next_cursor"]:
            return json.loads(serialized)
        params["cursor"] = part["next_cursor"]


def test_limited_client_reassembles_large_paths_and_one_oversized_value(
    authorized_client, alembic_session_factory,
):
    client, state = authorized_client
    token = state.viewer_api_token
    with alembic_session_factory.begin() as session:
        for metadata in ({}, {f"attr{i:05}": "Grüße☀🌍" for i in range(650)}):
            upsert_object(session, CatalogObjectIn(
                id=SERVICE, kind="service", label="Demo", lifecycle="active", health="healthy",
                data={"schema_version": 1, "metadata": metadata},
            ))
        # Ordinary updates bound each display value. A historical snapshot
        # can contain a single very large scalar, even without any changes.
        add_audit_event(
            session, object_id=SERVICE, action="update", actor="tester",
            details={"after": {"data": {"note": "🧰左" + '\\"' * 33_000}}},
        )
        add_audit_event(session, object_id=SERVICE, action="comment_create", actor="tester")

    full = _get(client, token, SERVICE).json()
    assert _get(client, token, SERVICE, projection="full").json() == full
    assert len(full["items"]) == 4 and "projection" not in full
    cursor = _get(client, token, SERVICE, limit=1).json()["next_cursor"]
    for expected in full["items"][1:3]:
        legacy = _get(client, token, SERVICE, limit=1, cursor=cursor)
        assert len(legacy.content) > len(legacy.text) > 64_000
        raw = _call(client, token, SERVICE, limit=1, cursor=cursor)["content"][0]["text"]
        assert json.loads(raw)["items"] == [expected]
        with pytest.raises(json.JSONDecodeError):
            json.loads(raw[:64_000])
        cursor = legacy.json()["next_cursor"]
        assert cursor
        assert _reassemble(client, token, SERVICE, expected["id"]) == expected

    summaries = _bounded(client, token, SERVICE, projection="summary")
    assert summaries["total"] is None
    assert [s["id"] for s in summaries["items"]] == [e["id"] for e in full["items"]]
    for item, event in zip(summaries["items"], full["items"], strict=True):
        assert item["has_details"] and "details" not in item
        for key in ("actor", "action", "created_at"):
            assert item[key] == event[key]
    assert summaries["items"][1]["changed_fields"] is None
    change = summaries["items"][2]
    assert change["changed_fields"][0] == "metadata.attr00000"
    assert change["changed_fields_truncated"] and change["summary_truncated"]


def test_budget_ends_summary_window_early_without_gaps(authorized_client, alembic_session_factory):
    client, state = authorized_client
    token = state.api_token
    with alembic_session_factory.begin() as session:
        for _ in range(4):
            add_audit_event(
                session, object_id="fabrik", action="update", actor="🧰" * 128,
                details={"changes": [{"field": "🌍" * 127 + str(i)} for i in range(9)]},
            )
    expected = _get(client, token, "fabrik").json()["items"]
    ids = [event["id"] for event in expected]
    assert ids == sorted(ids, reverse=True)
    params = {"projection": "summary", "include_total": True, "limit": 100}
    seen = []
    while True:
        page = _bounded(client, token, "fabrik", **params)
        assert page["total"] == len(ids) and page["direction"] == "desc"
        assert page["items"] and len(page["items"]) < len(ids)
        seen.extend(item["id"] for item in page["items"])
        assert seen == ids[:len(seen)]
        if not page["next_cursor"]:
            break
        params["cursor"] = page["next_cursor"]
    assert seen == ids
    for changes in ({"direction": "asc"}, {"projection": "full"}):
        assert _get(client, token, "fabrik", **(params | changes)).status_code == 400
    assert _get(client, state.other_api_token, "fabrik", **params).status_code == 400
    assert _get(client, token, "lxc-137", **params).status_code == 400


def test_single_event_never_bypasses_object_or_peer_visibility(
    authorized_client, alembic_session_factory,
):
    client, state = authorized_client
    token = state.api_token
    with alembic_session_factory.begin() as session:
        hidden = add_audit_event(
            session, object_id="fabrik", action="update", actor="private-actor",
            details={"from_ref": "service:hidden-db", "changes": [{"field": "private-path"}]},
        )
        visible = add_audit_event(
            session, object_id="fabrik", action="update", actor="tester",
            details={"note": "visible" * 4_000},
        )
    summary = _bounded(client, token, "fabrik", projection="summary", include_total=True)
    assert "private-" not in str(summary) and "hidden-db" not in str(summary)
    assert summary["total"] == len(_get(client, token, "fabrik").json()["items"])
    assert hidden not in [item["id"] for item in summary["items"]]
    params = {"projection": "part", "event_id": visible}
    part = _bounded(client, token, "fabrik", **params)
    cursor = part["next_cursor"]
    assert cursor
    second = summary["items"][1]["id"]
    for object_id, event_id in (
        ("fabrik", hidden), ("fabrik", 2**31 - 1), ("lxc-137", visible),
        ("hidden-db", visible), ("missing", visible),
    ):
        requested = {"projection": "part", "event_id": event_id}
        assert _get(client, token, object_id, **requested).status_code == 404
        with pytest.raises(UpstreamError) as error:
            _call(client, token, object_id, **requested)
        assert error.value.code == "not_found"
    assert _get(client, state.other_api_token, "fabrik", **params, cursor=cursor).status_code == 400
    assert _get(
        client, token, "fabrik", projection="part", event_id=second, cursor=cursor
    ).status_code == 400
    assert _get(client, token, "fabrik", projection="summary", cursor=cursor).status_code == 400


def test_parts_recheck_content_and_object_grants(authorized_client, alembic_session_factory):
    client, state = authorized_client
    token = state.api_token
    with alembic_session_factory.begin() as session:
        upsert_object(session, document())
        viewer, reader = [
            create_object_grant(
                session, object_id=REF_ID, principal_id=state.api_principal_id,
                role=role, scope=GrantScope.SELF,
            ).id
            for role in (Role.VIEWER, Role.REFERENCE_CONTENT_READER)
        ]
        event_id = add_audit_event(
            session, object_id=REF_ID, action="update", actor="tester",
            details={
                "changes": [{"field": "reference.name", "new": LOCATOR, "value_change": True}],
                "after": {"data": {"note": "visible" * 3_000, "reference": {"name": LOCATOR}}},
            },
        )

    params = {"projection": "part", "event_id": event_id}
    first = _bounded(client, token, REF_ID, **params)
    assert first["next_cursor"]
    assert LOCATOR in str(_reassemble(client, token, REF_ID, event_id))
    # Summary is a metadata overview even for a reader of reference content.
    assert LOCATOR not in str(_bounded(client, token, REF_ID, projection="summary"))

    with alembic_session_factory.begin() as session:
        assert revoke_object_grant(session, grant_id=reader)
    stale = _get(client, token, REF_ID, **params, cursor=first["next_cursor"])
    assert stale.status_code == 400 and LOCATOR not in stale.text
    summary = _bounded(client, token, REF_ID, projection="summary")
    assert LOCATOR not in str(summary) and "reference.name" not in str(summary)
    full = _get(client, token, REF_ID).json()["items"]
    redacted = _reassemble(client, token, REF_ID, event_id)
    assert redacted == next(item for item in full if item["id"] == event_id)
    assert LOCATOR not in str(redacted)
    cursor = _bounded(client, token, REF_ID, **params)["next_cursor"]
    assert cursor
    with alembic_session_factory.begin() as session:
        assert revoke_object_grant(session, grant_id=viewer)
    assert _get(client, token, REF_ID, **params, cursor=cursor).status_code == 404
    with pytest.raises(UpstreamError) as error:
        _call(client, token, REF_ID, **params, cursor=cursor)
    assert error.value.code == "not_found"


def test_invalid_selectors_fail_before_mcp_fetch(authorized_client):
    client, state = authorized_client
    for args in (
        {"projection": "missing"}, {"event_id": 1}, {"projection": "summary", "event_id": 1},
        {"projection": "summary", "cursor": ""}, {"projection": "part"},
        *({"projection": "part", "event_id": value} for value in (0, -1, 2**31, True, 1.5)),
        {"projection": "part", "event_id": 1, "limit": 1},
        {"projection": "part", "event_id": 1, "include_total": False},
        {"projection": "part", "event_id": 1, "offset": 1},
        {"projection": "part", "event_id": 1.0},
        {"projection": "summary", "fields": "details"},
    ):
        with pytest.raises(ToolInputError):
            call_tool(TOOL, {"object_id": "fabrik", **args}, fetcher=lambda *_: pytest.fail())
        assert _get(client, state.api_token, "fabrik", **args).status_code in {400, 422}
    repeated = client.get(
        "/api/v1/objects/fabrik/audit-events?projection=summary&projection=full",
        headers=_authorization(state.api_token),
    )
    assert repeated.status_code == 400
