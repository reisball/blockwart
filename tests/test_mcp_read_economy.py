"""Read-only, same-question MCP comparisons for #751. Run with pytest -s for byte counts."""

# ruff: noqa: F811 -- pytest injects the imported workflow fixtures by name.
import json
from datetime import timedelta
from unittest.mock import Mock

import pytest
from catalog_root_support import _asset, root_client, root_state  # noqa: F401
from test_mcp_agent_workflows import _grant, agent, anyio_backend, work  # noqa: F401
from test_project_management import act
from test_release_monitoring import _service as _release_service
from test_service_monitoring import NOW, _endpoint, _service

from blockwart.db.session import transaction
from blockwart.domain.auth import Role
from blockwart.domain.monitoring import MonitoringObservation
from blockwart.domain.release_monitoring import ReleaseObservation, read_github_release_target
from blockwart.models import CatalogObject
from blockwart.services import agent as reader
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.monitoring import MonitoringSettings, record_service_observation
from blockwart.services.release_monitoring import (
    ReleaseMonitoringSettings,
    record_release_observation,
)

pytestmark = pytest.mark.anyio


class _Reads:
    """Count the SDK's delivered text, not a local reserialization or protocol framing."""

    def __init__(self, agent):
        self.session = agent.session
        self.sizes = []

    async def __call__(self, name, **args):
        result = await self.session.call_tool(f"blockwart.{name}", args)
        (content,) = result.content
        self.sizes.append(len(content.text.encode("utf-8")))
        payload = json.loads(content.text)
        assert not result.isError, payload.get("error")
        return payload

    def report(self, label, calls):
        assert len(self.sizes) == calls
        size = sum(self.sizes)
        print(f"{label}: calls={calls}, bytes={size}")
        return size


@pytest.fixture
def tree(root_state, request):
    systems, services = getattr(request, "param", (2, 2))
    expected = set()
    with root_state["session_factory"]() as session, transaction(session):

        def place(ref, parent=None, role=Role.VIEWER):
            kind, _, key = ref.partition(":")
            upsert_object(session, _asset(key, kind=kind))
            if role:
                _grant(session, root_state, key, role)
            if parent:
                create_relationship(session, from_ref=parent, relation_type="hosts", to_ref=ref)

        place("host:demo")
        for i in range(systems):
            system = f"system:sys-{i}"
            place(system, "host:demo")
            expected.add(system)
        for i in range(services):
            service = f"service:svc-{i}"
            place(service, f"system:sys-{i}")
            expected.add(service)
        place("service:hidden", "host:demo", None)
        place("host:other")
        place("system:bridge", "host:other", Role.DISCOVERER)
        place("service:stub", "host:other", Role.DISCOVERER)
        place("service:leaf", "system:bridge")
    return expected


async def _search(read, parent):
    results = {}
    params = {"parent": parent, "projection": "compact", "limit": 50}
    while True:
        page = await read("search", **params)
        for hit in page["results"]:
            assert hit["ref"] not in results
            results[hit["ref"]] = hit["visibility"]
        if page["next_cursor"] is None:
            return results
        params["cursor"] = page["next_cursor"]


_GRAPH = {
    "start_ref": "host:demo",
    "direction": "outgoing",
    "relations": ["catalog.hosts"],
    "depth": 2,
}


@pytest.mark.parametrize("tree", [(66, 61)], indirect=True)
async def test_same_visible_descendants_not_same_records(agent, tree):
    pages, graph = _Reads(agent), _Reads(agent)
    hits = await _search(pages, "host:demo")
    result = await graph("query_graph", **_GRAPH)
    assert result["truncated"] == []
    assert {node["ref"] for node in result["nodes"]} == hits.keys() == tree
    assert set(hits.values()) == {"detail"}
    assert "service:hidden" not in json.dumps(result)
    pages.report("Placement / compact", 3)
    graph.report("Placement / graph", 1)


async def test_incomplete_graph_needs_fallback_even_if_stubs_are_the_only_gap(agent, tree):
    for limit, reason in (
        ({"depth": 1}, "depth"),
        ({"max_nodes": 2}, "nodes"),
        ({"max_paths": 1}, "paths"),
    ):
        result = await agent("query_graph", **(_GRAPH | limit))
        assert result["truncated"] == [reason]
        assert {node["ref"] for node in result["nodes"]} < tree
    assert (await _search(agent, "host:demo")).keys() == tree

    # No truncation warning: a readable graph still cannot cross a discover-only parent.
    other = await agent("query_graph", **(_GRAPH | {"start_ref": "host:other"}))
    assert other["truncated"] == other["nodes"] == []
    assert await _search(agent, "host:other") == {
        "system:bridge": "stub",
        "service:stub": "stub",
        "service:leaf": "detail",
    }


_MONITORING = {"projection": "context", "fields": ["monitoring"]}


@pytest.fixture
def services(root_state, monkeypatch):
    # Fixed read clock and synthetic stored evidence only; never run either probe.
    settings = MonitoringSettings(poller_enabled=True, jitter_seconds=0)
    monkeypatch.setattr(reader, "datetime", Mock(now=lambda tz: NOW))
    monkeypatch.setattr(reader, "current_monitoring_settings", lambda session: settings)
    ids = ["up", "down", "expired", "pending", "off"]
    with root_state["session_factory"]() as session, transaction(session):
        for key in ids:
            obj = _service(key, monitoring={"enabled": key != "off"}, endpoints=[_endpoint()])
            if key == "up":
                obj.data.update(_release_service(key).data)
            upsert_object(session, obj)
            _grant(session, root_state, key, Role.VIEWER)
            if key in ("pending", "off"):
                continue
            row = session.get(CatalogObject, key)
            checked = NOW - timedelta(days=1) if key == "expired" else NOW
            assert record_service_observation(
                session,
                object_id=key,
                object_instance_id=row.instance_id,
                observation=MonitoringObservation(
                    provider="builtin_http",
                    state="down" if key == "down" else "healthy",
                    error_code="timeout" if key == "down" else None,
                    checked_at=checked,
                ),
                now=checked,
                settings=settings,
            )
            if key == "up":
                assert record_release_observation(
                    session,
                    object_id=key,
                    object_instance_id=row.instance_id,
                    target_key=read_github_release_target(obj.data).target.cache_key,
                    observation=ReleaseObservation(
                        provider="github_releases",
                        outcome="error",
                        checked_at=NOW,
                        error_code="rate_limited",
                        http_status=429,
                    ),
                    interval_seconds=86400,
                    settings=ReleaseMonitoringSettings(jitter_seconds=0),
                )
    return ids


def _status(obj):
    assert obj["visibility"] == "detail"
    availability = obj["monitoring"]
    releases = obj.get("release_monitoring") or {}
    return (
        availability["enabled"],
        availability["state"],
        availability["freshness"],
        availability.get("error_code"),
        releases.get("status"),
        releases.get("error_code"),
    )


async def test_same_monitoring_not_a_replacement_document(agent, services):
    singles, batch = _Reads(agent), _Reads(agent)
    expected = {}
    for key in services:
        (obj,) = (await singles("get_object_context", object_id=key))["objects"]
        expected[obj["id"]] = _status(obj)
    scoped = await batch("get_object_contexts", object_ids=services, **_MONITORING)
    assert "monitoring" in scoped["projection"]["sections"]
    assert all("data" not in item for item in scoped["objects"])
    assert (
        {item["id"]: _status(item) for item in scoped["objects"]}
        == expected
        == {
            "up": (True, "healthy", "fresh", None, "error", "rate_limited"),
            "down": (True, "down", "fresh", "timeout", None, None),
            "expired": (True, "unknown", "stale", None, None, None),
            "pending": (True, "unknown", "pending", None, None, None),
            "off": (False, "unknown", "pending", None, None, None),
        }
    )
    assert batch.report("Monitoring / scoped", 1) < singles.report("Monitoring / full", 5)


async def test_unknown_monitoring_is_not_healthy_or_a_grant(agent, tree):
    scoped = await agent(
        "get_object_contexts", object_ids=["stub", "hidden", "absent"], **_MONITORING
    )
    stub, hidden, absent = scoped["objects"]
    assert stub["visibility"] == "stub"
    assert scoped["capability_sets"][stub["capability_set"]] == ["discover"]
    assert not {"monitoring", "release_monitoring", "etag", "data"}.intersection(stub)
    assert hidden == {"id": "hidden", "visibility": "concealed"}
    assert absent == {"id": "absent", "visibility": "concealed"}
    narrow = await agent(
        "get_object_contexts", object_ids=["leaf"], projection="compact", fields=["monitoring"]
    )
    assert "monitoring" not in narrow["projection"]["sections"]
    assert "monitoring" not in narrow["objects"][0]


async def test_oversized_batches_must_split_without_losing_ids_or_fields(
    agent, services, monkeypatch
):
    from blockwart.api.routes import v1

    await agent(
        "get_object_contexts",
        object_ids=[f"svc-{i}" for i in range(21)],
        error="invalid_arguments",
        **_MONITORING,
    )
    whole = await agent("get_object_contexts", object_ids=services, **_MONITORING)
    # Force the API's actual whole-response rejection on this small fixture.
    monkeypatch.setattr(v1, "MAX_BATCH_RESPONSE_BYTES", len(json.dumps(whole)) * 3 // 4)
    rejected = await agent(
        "get_object_contexts", object_ids=services, **_MONITORING, error="payload_too_large"
    )
    assert "objects" not in rejected
    recovered = []
    for group in (services[:2], services[2:]):
        recovered.extend(
            (await agent("get_object_contexts", object_ids=group, **_MONITORING))["objects"]
        )
    assert recovered == whole["objects"]


async def _listed_task(read):
    page = await read("list_project_records", object_id="work", kind="item", item_type="task")
    (task,) = page["items"]
    return task


async def _resolve_task(read, task, version):
    """For this question only: current assignment, status, relations and action precondition."""
    if (
        task.get("version") == version
        and task.get("record_etag")
        and {"status", "assignee", "relations"} <= task["data"].keys()
    ):
        return task
    return await read("get_project_record", object_id="work", record_id=task["id"])


async def test_only_complete_current_task_can_skip_detail(agent, work, root_client, root_state):
    baseline, reuse = _Reads(agent), _Reads(agent)
    listed = await _listed_task(baseline)
    args = {"object_id": "work", "record_id": listed["id"]}
    detail = await baseline("get_project_record", **args)
    assert detail["data"]["assignee"] == "QA"
    assert detail["data"]["relations"][0]["relation"] == "implements"
    task = await _resolve_task(reuse, await _listed_task(reuse), listed["version"])
    assert task == listed == detail
    both = baseline.report("Task / list + detail", 2)
    assert reuse.report("Task / complete", 1) < both

    # Model incomplete client copies, still charging the whole original response.
    for missing in ("assignee", "relations", "record_etag"):
        fallback = _Reads(agent)
        partial = await _listed_task(fallback)
        (partial if missing == "record_etag" else partial["data"]).pop(missing)
        assert await _resolve_task(fallback, partial, task["version"]) == detail
        assert fallback.report(f"Task / missing {missing}", 2) == both

    # A fixture-side concurrent edit invalidates even a complete copy.
    stale = _Reads(agent)
    before = await _listed_task(stale)
    edit = act(root_client, root_state, before, changes={"assignee": "Ops"})
    assert edit.status_code == 200
    changed = edit.json()["record"]
    current = await _resolve_task(stale, before, changed["version"])
    assert current["record_etag"] == changed["record_etag"] != before["record_etag"]
    assert current["record_etag"] != edit.json()["etag"]
    assert current["data"]["assignee"] == "Ops"
    assert current["data"]["relations"] == before["data"]["relations"]
    stale.report("Task / stale", 2)
