"""#758: one authorized read explains service health without adding incidents."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import event
from test_attention_view import _observe
from test_gatus_pull import _gatus_service, _settings
from test_monitoring_collection import NOW, _Clock, _panel, _reader
from test_service_monitoring import _endpoint, _service

from blockwart.domain.monitoring import MonitoringObservation, MonitoringRecord
from blockwart.mcp.server import call_tool
from blockwart.models import CatalogObject
from blockwart.services import agent, attention, monitoring_registry, queries
from blockwart.services.catalog import upsert_object
from blockwart.services.monitoring import (
    monitoring_projection,
    monitoring_target_fingerprint,
    record_service_observation,
)

STAMP = "2026-12-01T11:59:59.000000Z"
BATCH = {"projection": "context", "fields": ["monitoring"]}


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    for module in (agent, attention, queries):
        monkeypatch.setattr(module, "datetime", _Clock)


def _seed(session, name, manual, measured=None, *, age=1, enabled=True):
    upsert_object(
        session,
        _service(name, monitoring={"enabled": enabled}, endpoints=[_endpoint()], health=manual),
    )
    if measured:
        assert record_service_observation(
            session,
            object_id=name,
            object_instance_id=session.get(CatalogObject, name).instance_id,
            observation=MonitoringObservation(
                provider="builtin_http",
                state=measured,
                checked_at=NOW - timedelta(seconds=age),
                http_status={"healthy": 200, "down": 503}.get(measured),
                error_code="policy_denied" if measured == "check_error" else None,
            ),
            now=NOW,
        )


def _mcp(client, name, **args):
    calls = []

    def request(method, path, body, headers):
        calls.append(path)
        return client.request(method, path, json=body, headers=headers).raise_for_status().json()

    def fetch(path, params):
        calls.append(path)
        clean = {k: v for k, v in params.items() if v is not None}
        return client.get(path, params=clean).raise_for_status().json()

    result = call_tool(f"blockwart.{name}", args, fetcher=fetch, requester=request)
    assert len(calls) == 1
    return json.loads(result["content"][0]["text"])


def test_one_read_shows_both_disagreements_and_no_extra_incident(alembic_database, monkeypatch):
    ids = ["manual-down", "measured-down"]
    with alembic_database.sessions.begin() as session:
        _seed(session, ids[0], "down", "healthy")
        _seed(session, ids[1], "healthy", "down")
        for name in ("stub", "hidden"):
            _seed(session, name, "down", "healthy", age=9)

    client = _reader(alembic_database, polling=True, readable=set(ids))

    @event.listens_for(client.app.state.engine, "before_cursor_execute")
    def no_write(_conn, _cursor, statement, *_):
        assert not statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))

    monkeypatch.setattr(
        monitoring_registry, "get_provider", lambda *_: pytest.fail("unexpected acquisition")
    )
    result = _mcp(client, "get_object_contexts", object_ids=ids + ["stub", "hidden"], **BATCH)
    manual, measured, stub, hidden = result["objects"]
    assert result["projection"]["sections"] == ["identity", "state", "monitoring"]
    assert stub["visibility"] == "stub" and "monitoring" not in stub
    assert hidden == {"id": "hidden", "visibility": "concealed"}
    assert "11:59:51" not in json.dumps(result)

    params = {"kind": "service", "severity": "critical", "include_total": True}
    page = _mcp(client, "get_attention", **params)
    assert page == client.get("/api/v1/attention", params=params).raise_for_status().json()
    assert page["summary"]["total"] == page["total"] == 2
    assert page["summary"]["by_reason"]["monitoring_observed_down"] == 1
    assert page["summary"]["by_reason"]["lifecycle_health_down"] == 1
    rows = {item["target"]["object_id"]: item for item in page["items"]}
    assert set(rows) == set(ids)
    assert "example.invalid" not in json.dumps(rows)
    assert rows["manual-down"]["observed_at"] is None
    assert rows["measured-down"]["observed_at"] == STAMP

    for obj, saved, check, status in (
        (manual, "down", "healthy", "inactive"),
        (measured, "healthy", "down", "active"),
    ):
        assert "data" not in obj and "etag" not in obj
        assert (obj["lifecycle"], obj["status"], obj["health"]) == ("active", status, check)
        evidence = {
            "manual_health": saved,
            "state": check,
            "observed_state": check,
            "collection": "active",
            "freshness": "fresh",
            "last_checked_at": STAMP,
            "effective_health": check,
            "effective_health_source": "observation",
            "health_disagreement": True,
        }
        assert {k: obj["monitoring"][k] for k in evidence} == evidence
        assert rows[obj["id"]]["service_status"] == {
            **evidence,
            "lifecycle": "active",
            "compatibility_status": status,
        }
        full = client.get("/api/v1/objects/" + obj["id"]).raise_for_status().json()
        assert full["manual_health"] == saved and full["monitoring"] == obj["monitoring"]
    operational = client.get("/api/v1/objects?kind=service&operational_only=true").json()
    assert [obj["id"] for obj in operational["items"] if obj["visibility"] == "detail"] == [
        "measured-down"
    ]

    for lang, conflict, labels in (
        ("en", "Manual health and the current measurement disagree.", ("Down", "Healthy")),
        (
            "de",
            "Manueller Zustand und aktuelle Messung widersprechen sich.",
            ("Ausgefallen", "Gesund"),
        ),
    ):
        html = client.get(f"/attention?severity=critical&lang={lang}").raise_for_status().text
        assert html.count(conflict) == 2 and "11:59:51" not in html
        for name in ids:
            row = next(r for r in html.split("</tr>") if f"<code>service:{name}</code>" in r)
            for view in (row, _panel(client, name, lang)):
                assert all(value in view for value in (conflict, STAMP, *labels))


def test_non_conflicts_and_maintenance_do_not_change_incident_rules(alembic_database):
    # Manual, measurement, expected effective health, expected basis.
    cases = {
        "match": ("healthy", "healthy", "healthy", "observation"),
        "both-down": ("down", "down", "down", "observation"),
        "unknown": ("unknown", "down", "down", "observation"),
        "degraded": ("degraded", "healthy", "healthy", "observation"),
        "maintenance": ("maintenance", "down", "maintenance", "manual"),
        "error": ("healthy", "check_error", "unknown", "unknown"),
        "pending": ("down", None, "unknown", "unknown"),
        "stale": ("down", "healthy", "unknown", "unknown"),
        "off": ("healthy", None, "healthy", "manual"),
        "manual-only": ("down", None, "down", "manual"),
        "no-endpoint": ("healthy", None, "unknown", "unknown"),
        "disabled": ("down", "healthy", "down", "manual"),
        "changed": ("down", "healthy", "unknown", "unknown"),
    }
    with alembic_database.sessions.begin() as session:
        for name, (manual, measured, _, _) in cases.items():
            _seed(
                session,
                name,
                manual,
                measured,
                enabled=name not in {"off", "manual-only"},
                age=3600 if name == "stale" else 1,
            )
        _seed(session, "disabled", "down", enabled=False)
        upsert_object(
            session,
            _service("no-endpoint", monitoring={"enabled": True}, health="healthy"),
        )
        upsert_object(
            session,
            _service(
                "changed",
                monitoring={"enabled": True},
                health="down",
                endpoints=[_endpoint(health_url="https://new.example.invalid/health")],
            ),
        )
    client = _reader(alembic_database, polling=True, readable=set(cases))
    batch = _mcp(client, "get_object_contexts", object_ids=list(cases), **BATCH)
    by_id = {obj["id"]: obj["monitoring"] for obj in batch["objects"]}
    for name, (manual, _, effective, source) in cases.items():
        view = by_id[name]
        assert view["manual_health"] == manual and view["health_disagreement"] is False
        assert (view["effective_health"], view["effective_health_source"]) == (effective, source)
    assert by_id["off"]["collection"] == by_id["disabled"]["collection"] == "disabled"
    assert by_id["off"]["state"] == "unknown" and by_id["off"]["last_checked_at"] is None
    assert "Manual assessment" in _panel(client, "off", "en")
    assert "Manuelle Einschätzung" in _panel(client, "off", "de")
    assert by_id["disabled"]["observed_state"] == by_id["stale"]["observed_state"] == "healthy"
    for name in ("pending", "changed"):
        assert by_id[name]["last_checked_at"] is None
        assert by_id[name]["observed_state"] == "unknown"
        assert by_id[name]["freshness"] == "pending"
    html = client.get("/attention?lang=en").raise_for_status().text
    off_row = next(r for r in html.split("</tr>") if "<code>service:manual-only</code>" in r)
    assert "Monitoring disabled" in off_row and "Pending first check" not in off_row
    assert "No observation yet" in off_row
    rows = _mcp(client, "get_attention", kind="service")["items"]
    (endpoint,) = [row for row in rows if row["category"] == "endpoint"]
    assert endpoint["target"]["object_id"] == "no-endpoint"
    assert endpoint["service_status"]["last_checked_at"] is None
    for row in rows:
        if row["category"] in {"lifecycle", "monitoring", "endpoint"}:
            assert row["service_status"]["health_disagreement"] is False
        else:
            assert "service_status" not in row
    assert {
        row["target"]["object_id"]: row["reason_code"]
        for row in rows
        if row["category"] == "monitoring"
    } == {
        "both-down": "monitoring_observed_down",
        "unknown": "monitoring_observed_down",
        "stale": "monitoring_observation_stale",
        "pending": "monitoring_never_observed",
        "changed": "monitoring_never_observed",
        "no-endpoint": "monitoring_never_observed",
        "error": "monitoring_check_error",
    }
    with alembic_database.sessions.begin() as session:
        _seed(session, "paused", "down", "healthy")
    paused = _reader(alembic_database, polling=False, readable={"paused"})
    view = paused.get("/api/v1/objects/paused").json()["monitoring"]
    assert view["observed_state"] == "healthy" and view["freshness"] == "stale"
    (row,) = _mcp(paused, "get_attention", category="lifecycle")["items"]
    assert row["service_status"]["health_disagreement"] is False
    assert row["service_status"]["collection"] == "paused"
    assert (view["collection"], view["state"], view["health_disagreement"]) == (
        "paused",
        "unknown",
        False,
    )
    assert _mcp(paused, "get_attention", category="monitoring")["items"] == []


def test_cursor_tracks_visible_evidence_not_hidden_changes(alembic_database):
    with alembic_database.sessions.begin() as session:
        for name in ("a", "b", "hidden", "stub"):
            _seed(session, name, "down", "healthy")
    client = _reader(alembic_database, polling=True, readable={"a", "b"})
    url = "/api/v1/attention"
    params = {"category": "lifecycle", "kind": "service", "limit": 1}
    first = client.get(url, params=params).raise_for_status().json()
    assert first["summary"]["total"] == 2
    assert first["items"][0]["target"]["object_id"] == "a"
    cursor = {**params, "cursor": first["next_cursor"]}
    with alembic_database.sessions.begin() as session:
        for name in ("hidden", "stub"):
            _observe(session, name, state="down", checked_at=NOW)
    last = client.get(url, params=cursor).raise_for_status().json()
    assert last["items"][0]["target"]["object_id"] == "b"
    assert last["next_cursor"] is None
    # Lifecycle reason, label and order stay the same; only visible evidence changes.
    with alembic_database.sessions.begin() as session:
        _observe(session, "a", state="down", checked_at=NOW)
    assert client.get(url, params=cursor).status_code == 400
    updated = client.get(url, params=params).json()["items"][0]
    assert updated["service_status"]["health_disagreement"] is False


def test_failed_pull_retains_fresh_evidence_but_cannot_contradict():
    data = _gatus_service().data
    settings = _settings()
    record = MonitoringRecord(
        provider="gatus",
        state="healthy",
        http_status=200,
        latency_ms=3,
        error_code="timeout",
        last_checked_at=NOW - timedelta(seconds=1),
        last_received_at=NOW,
        last_success_at=NOW - timedelta(seconds=1),
        next_due_at=None,
        target_fingerprint=monitoring_target_fingerprint(
            data, object_id="svc", provider="gatus", settings=settings
        ),
    )
    view = monitoring_projection(
        kind="service",
        object_id="svc",
        data=data,
        catalog_health="down",
        observations={("svc", "gatus"): record},
        settings=settings,
        now=NOW,
    )
    assert view["observed_state"] == "healthy" and view["freshness"] == "fresh"
    assert view["state"] == "check_error" and view["health_disagreement"] is False
    assert view["effective_health"] == view["effective_health_source"] == "unknown"
