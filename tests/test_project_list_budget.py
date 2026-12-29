"""Contract and serialized byte budgets for project triage, through both transports."""

import json
from datetime import datetime
from itertools import product
from uuid import uuid4

import pytest
from mcp.types import CallToolResult
from test_mcp_http import remote as remote
from test_mcp_http import tool

from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.projects import PROJECT_CATEGORIES, PROJECT_STATUSES
from blockwart.mcp.server import TOOL_DEFINITIONS, call_tool
from blockwart.models import CatalogObject, ObjectComment, ServiceToken
from blockwart.services.access import create_object_grant

PATH = "/api/v1/projects"
COMPACT = {"projection": "compact"}
ACTIVE = {"project_status": "active", "include_total": True}
KEYS = ("id", "ref", "label", "revision", "category", "project_status", "next_action")


def _seed(sessions, count, *, varied=False, oversized=()):
    with sessions.begin() as session:
        for i in range(count):
            data = {
                "schema_version": 1,
                "category": PROJECT_CATEGORIES[i % len(PROJECT_CATEGORIES)],
                "project_status": PROJECT_STATUSES[(i + i // 6) % 6] if varied else "active",
                "agent_instructions": "Instructions " * 120,
                "current_summary": "Summary " * 100,
            }
            if i in oversized:
                data["next_actions"] = ["🚀" * 1900]
            elif i % 4:
                data["next_actions"] = [f'Check "東京" 👋\\{i}\nNext', "Not the first"]
            row = CatalogObject(
                id=f"p-{i:02}",
                kind="project",
                status="active",
                label=f"Triage {i % 3}",
                revision=i + 1,
                data_json=json.dumps(data),
            )
            session.add(row)
            session.flush()
            if i % 5 == 0:
                continue
            for day in (1, 2 + i % 2):
                session.add(
                    ObjectComment(
                        id=str(uuid4()),
                        object_id=row.id,
                        object_instance_id=row.instance_id,
                        object_created_at=row.created_at,
                        origin="legacy",
                        format="plain_text",
                        body="Chronology " * 130,
                        created_at=datetime(2030, 1, day),
                    )
                )


def _mcp_size(result):
    return len(
        CallToolResult.model_validate(result)
        .model_dump_json(by_alias=True, exclude_none=True)
        .encode("utf-8")
    )


def _read(remote, surface, *, status=200, **params):
    client, _, _, (viewer, _, api) = remote
    if surface == "api":
        response = client.get(PATH, params=params, headers={"Authorization": f"Bearer {api.value}"})
        assert response.status_code == status, response.text[:300]
        body, size = response.json(), len(response.content)
    else:
        result = tool(client, viewer.value, "list_projects", **params)
        body, size = json.loads(result["content"][0]["text"]), _mcp_size(result)
        assert result["isError"] == (status != 200), str(body)[:300]
    if "max_result_bytes" in params and status in (200, 413):
        assert size <= params["max_result_bytes"]
    return body, size


def _compact(full):
    return {
        **{key: full[key] for key in KEYS},
        "last_activity_at": (full["last_professional_activity"] or {}).get("created_at"),
    }


@pytest.mark.parametrize("surface", ["api", "mcp"])
def test_short_actions_and_exact_budget_continuation(remote, surface):
    _seed(remote[1], 32)
    full, full_bytes = _read(remote, surface, **ACTIVE)
    assert _read(remote, surface, projection="full", **ACTIVE) == (full, full_bytes)
    compact, compact_bytes = _read(remote, surface, **ACTIVE, **COMPACT, max_result_bytes=48_000)
    print(f"{surface} UTF-8 bytes: full={full_bytes}, compact={compact_bytes}")
    assert compact_bytes < 48_000 < 64_000 < full_bytes
    assert compact["next_cursor"] is None and compact["projection"] == "compact"
    assert compact["total"] == len(compact["items"]) == 32
    assert compact["items"] == [_compact(item) for item in full["items"]]
    assert sum(row["next_action"] is None for row in compact["items"]) == 8
    assert any("東京" in (row["next_action"] or "") for row in compact["items"])

    # Exact boundary includes a non-null cursor. One less byte must defer a row.
    for opts, expected in ((COMPACT, compact), ({}, full)):
        first, budget = _read(remote, surface, **ACTIVE, **opts, limit=5)
        assert first["next_cursor"]
        assert _read(remote, surface, **ACTIVE, **opts, max_result_bytes=budget) == (first, budget)
        seen = set()
        recovered = []
        params = {**ACTIVE, **opts, "max_result_bytes": budget - 1}
        while True:
            page, _ = _read(remote, surface, **params)
            assert page["items"] and page["total"] == 32
            if not seen:
                assert len(page["items"]) < 5
            recovered.extend(page["items"])
            cursor = page["next_cursor"]
            if not cursor:
                break
            assert cursor not in seen and len(seen) < 32
            seen.add(cursor)
            params["cursor"] = cursor
        assert recovered == expected["items"]


@pytest.mark.parametrize("surface", ["api", "mcp"])
def test_project_filters_ties_and_cursor_scope(remote, surface):
    _seed(remote[1], 12, varied=True)
    for index, direction in product(range(6), ("asc", "desc")):
        category = PROJECT_CATEGORIES[index]
        status = PROJECT_STATUSES[index]
        sort = ("id", "label", "last_activity")[index % 3]
        for filters in (
            {},
            {"project_category": category},
            {"project_status": status},
            {"project_category": category, "project_status": status},
        ):
            params = {"sort": sort, "direction": direction, **filters}
            full, _ = _read(remote, surface, **params)
            compact, _ = _read(remote, surface, **params, **COMPACT)
            assert compact["total"] is full["total"] is None
            assert len(full["items"]) == {0: 12, 1: 2, 2: 1}[len(filters)]
            assert compact["items"] == [_compact(item) for item in full["items"]]
    base = {"limit": 1, "sort": "label", "direction": "asc"}
    first, _ = _read(remote, surface, **base, **COMPACT)
    cursor = first["next_cursor"]
    assert cursor and cursor == _read(remote, surface, **base)[0]["next_cursor"]
    for change in (
        {"sort": "id"},
        {"direction": "desc"},
        {"project_status": "active"},
        {"project_category": "other"},
        {"cursor": "not-a-cursor"},
    ):
        params = {**base, "cursor": cursor, **change}
        body, _ = _read(remote, surface, status=400, **params, **COMPACT)
        assert body["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("surface", ["api", "mcp"])
def test_oversized_action_preserved_on_retry(remote, surface):
    _seed(remote[1], 3, oversized={1})
    params = {**COMPACT, **ACTIVE, "sort": "id", "direction": "asc"}
    first, _ = _read(remote, surface, **params, max_result_bytes=1200)
    assert [item["id"] for item in first["items"]] == ["p-00"]
    assert first["next_cursor"] and first["total"] == 3
    params["cursor"] = first["next_cursor"]
    error, _ = _read(remote, surface, **params, max_result_bytes=512, status=413)
    assert error["error"]["code"] == "payload_too_large"
    assert "max_result_bytes" in error["error"]["message"]
    assert "p-01" not in str(error) and "🚀" not in str(error)
    resumed, _ = _read(remote, surface, **params, max_result_bytes=48_000)
    assert resumed["items"][0]["next_action"] == "🚀" * 1900
    assert resumed["next_cursor"] is None
    full, _ = _read(remote, surface, **{**params, "projection": "full"})
    assert resumed["items"] == [_compact(item) for item in full["items"]]


@pytest.mark.parametrize("surface", ["api", "mcp"])
def test_long_label_cursor_and_legacy_action_semantics(remote, surface):
    _seed(remote[1], 3, oversized={2})
    with remote[1].begin() as session:
        first = session.get(CatalogObject, "p-00")
        first.label = "a" + "🌐" * 254
        first.data_json = json.dumps({"next_actions": [None, 42, "first", "second"]})
        second = session.get(CatalogObject, "p-01")
        second.label = "b"
        second.data_json = json.dumps({"next_actions": "not a list"})

    params = {**COMPACT, "direction": "asc", "sort": "label"}
    _, single_bytes = _read(remote, surface, **params, limit=1)
    pair, budget = _read(remote, surface, **params, limit=2)
    assert budget < single_bytes
    assert _read(remote, surface, **params, max_result_bytes=budget) == (pair, budget)
    assert [row["next_action"] for row in pair["items"]] == ["first", None]
    assert all(row["category"] is row["project_status"] is None for row in pair["items"])
    after, _ = _read(remote, surface, **params, cursor=pair["next_cursor"])
    assert [row["id"] for row in after["items"]] == ["p-02"]


def test_hidden_and_discover_only_never_contribute_to_budget_or_counts(remote):
    client, sessions, _, (viewer, scoped, _) = remote
    _seed(sessions, 3, oversized={1, 2})
    with sessions.begin() as session:
        principal = session.get(ServiceToken, scoped.token_id).principal_id
        for key, role in (("p-00", Role.VIEWER), ("p-01", Role.DISCOVERER)):
            create_object_grant(
                session, principal_id=principal, object_id=key, role=role, scope=GrantScope.SELF
            )
    for filters in ({}, {"project_category": PROJECT_CATEGORIES[1]}):
        result = tool(
            client,
            scoped.value,
            "list_projects",
            **COMPACT,
            **ACTIVE,
            max_result_bytes=512,
            **filters,
        )
        assert not result["isError"] and _mcp_size(result) <= 512
        body = json.loads(result["content"][0]["text"])
        assert body["total"] == len(body["items"]) == (0 if filters else 1)
        assert body["next_cursor"] is None
        assert not any(term in str(body) for term in ("p-01", "p-02", "🚀", "2030-", "Chronology"))
    page = tool(client, viewer.value, "list_projects", limit=1)
    cursor = json.loads(page["content"][0]["text"])["next_cursor"]
    assert tool(client, scoped.value, "list_projects", **COMPACT, cursor=cursor)["isError"]


def test_project_budget_contract_and_stale_upstream(remote):
    route = remote[0].app.openapi()["paths"][PATH]["get"]
    params = {p["name"]: p["schema"] for p in route["parameters"]}
    props = TOOL_DEFINITIONS["blockwart.list_projects"]["inputSchema"]["properties"]
    assert params["projection"]["enum"] == props["projection"]["enum"] == ["full", "compact"]
    assert params["projection"]["default"] == props["projection"]["default"] == "full"
    assert "413" in route["responses"]
    for key, limit in (("minimum", 512), ("maximum", 262_144)):
        assert (
            params["max_result_bytes"]["anyOf"][0][key] == props["max_result_bytes"][key] == limit
        )
    for args in (
        {"projection": "context"},
        {"max_result_bytes": 511},
        {"max_result_bytes": 262145},
    ):
        for surface in ("api", "mcp"):
            _read(remote, surface, status=422, **args)
    rejected = call_tool(
        "blockwart.list_projects",
        {**COMPACT, "max_result_bytes": 512},
        fetcher=lambda *_: {"items": [{"next_action": "🚀" * 500}]},
    )
    assert rejected["isError"] and _mcp_size(rejected) <= 512
    assert "🚀" not in str(rejected)
