"""A Gatus collection outcome is not a service measurement."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from test_attention_view import _access, _page
from test_gatus_pull import (
    NOW,
    STATUS_URL,
    _gatus_service,
    _mock_network,
    _observe,
    _rfc3339,
    _settings,
    _statuses,
)
from test_monitoring_collection import _panel, _reader

from blockwart.models import ServiceCheckLease, ServiceObservation
from blockwart.services import agent, monitoring_gatus, monitoring_probe, queries
from blockwart.services.catalog import upsert_object
from blockwart.services.monitoring import run_due_service_checks
from blockwart.services.monitoring_probe import _ProbeFailure


def _at(seconds):
    return NOW + timedelta(seconds=seconds)


def _stamp(seconds):
    return _at(seconds).isoformat(timespec="microseconds").replace("+00:00", "Z")


def test_gatus_collection_cycles_and_recovery(alembic_database, monkeypatch):
    class Clock(datetime):
        instant = NOW

        @classmethod
        def now(cls, tz=UTC):
            return cls.instant.astimezone(tz)

    monkeypatch.setattr(queries, "datetime", Clock)
    monkeypatch.setattr(agent, "datetime", Clock)
    monkeypatch.setattr(monitoring_gatus, "_utcnow", Clock.now)
    client = _reader(
        alembic_database,
        polling=True,
        readable={"svc"},
        monitoring_gatus_sources=f"prod={STATUS_URL}",
    )
    settings = _settings()
    with alembic_database.sessions() as session:
        service = _gatus_service()
        service.data["monitoring"]["interval_seconds"] = 60
        upsert_object(session, service)
        session.commit()

    def collect(at, measured, *, success=True):
        Clock.instant = _at(at)
        if measured is None:
            _mock_network(monkeypatch)

            def missing(**_kwargs):
                raise _ProbeFailure("down", "timeout")

            monkeypatch.setattr(monitoring_probe, "_request_status_and_body", missing)
        else:
            result = {
                "success": success,
                "timestamp": _rfc3339(_at(measured)),
                "status": 200 if success else 503,
                "duration": 12_000_000,
            }
            _mock_network(monkeypatch, body=_statuses(results=[result]))
        with alembic_database.sessions() as session:
            run = run_due_service_checks(session, settings=settings, now=Clock.instant)
            assert run.claimed == run.completed == 1
            assert session.scalar(select(ServiceCheckLease)).due_at == _at(at + 60).replace(
                tzinfo=None
            )

    def view(receipt, freshness, state, *, measured=-50, error=None):
        data = client.get("/api/v1/objects/svc").raise_for_status().json()
        result = data["monitoring"]
        assert result["last_checked_at"] == _stamp(measured)
        assert result["last_received_at"] == _stamp(receipt)
        assert result["next_due_at"] == _stamp(receipt + 60)
        assert result["last_success_at"] == _stamp(-50)
        assert result["observed_state"] == ("healthy" if measured == -50 else "down")
        assert result["http_status"] == (200 if measured == -50 else 503)
        assert result["latency_ms"] == 12
        assert result["error_code"] == error
        assert (result["freshness"], result["state"]) == (freshness, state)
        assert data["health"] == ("unknown" if state == "check_error" else state)
        assert client.get("/api/agent/objects/svc").json()["objects"][0]["monitoring"] == result

    def attention(reason, observed):
        with client.app.state.session_factory() as session:
            page = _page(
                session, _access(readable={"svc"}), category="monitoring", now=Clock.instant
            )
            (item,) = page.items
            assert item.reason_code == reason and item.observed_at == _stamp(observed)

    collect(0, -50)
    view(0, "fresh", "healthy")
    first = _panel(client, "svc", "en")
    assert "before the next check" in first and _stamp(10) in first and _stamp(60) in first
    Clock.instant = _at(11)
    view(0, "stale", "unknown")
    collect(60, -50)
    view(60, "stale", "unknown")
    collect(120, None)
    view(120, "stale", "check_error", error="timeout")
    attention("monitoring_check_error", 120)
    for lang, failed in (("en", "Last collection failed"), ("de", "Letzte Abfrage fehlgeschlagen")):
        panel = _panel(client, "svc", lang)
        assert failed in panel and _stamp(-50) in panel and _stamp(180) in panel
    collect(180, -80, success=False)
    view(180, "stale", "unknown")
    attention("monitoring_observation_stale", -50)
    for lang, succeeded, gap in (
        ("en", "Last collection succeeded", "before the next check"),
        ("de", "Letzte Abfrage erfolgreich", "vor der nächsten Prüfung"),
    ):
        panel = _panel(client, "svc", lang)
        assert succeeded in panel and gap in panel
        assert _stamp(-50) in panel and _stamp(10) in panel and _stamp(240) in panel
        assert "gatus.example.invalid" not in panel
    collect(240, 240, success=False)
    view(240, "fresh", "down", measured=240)
    attention("monitoring_observed_down", 240)
    assert "before the next check" not in _panel(client, "svc", "en")


def test_first_failure_has_no_measurement_and_recovers_with_an_earlier_sample(
    alembic_session_factory,
):
    with alembic_session_factory() as session:
        upsert_object(session, _gatus_service())
        session.commit()
        failed = _observe(
            session, state="check_error", checked_at=NOW, received_at=NOW, error_code="timeout"
        )
        assert failed.last_checked_at is None and failed.next_due_at == _at(300)
        recovered = _observe(session, state="healthy", checked_at=_at(-20), received_at=_at(1))
        assert recovered.state == "healthy" and recovered.error_code is None
        assert recovered.last_checked_at == recovered.last_success_at == _at(-20)
        # A late-arriving failure must not undo the newer successful collection.
        delayed = _observe(
            session, state="check_error", checked_at=NOW, received_at=NOW, error_code="timeout"
        )
        assert delayed == recovered


def test_pre_split_error_time_does_not_block_recovery(alembic_session_factory):
    with alembic_session_factory() as session:
        upsert_object(session, _gatus_service())
        session.commit()
        _observe(
            session, state="check_error", checked_at=NOW, received_at=NOW, error_code="timeout"
        )
        # Previous collectors wrote their local failure time into the evidence column.
        row = session.scalar(select(ServiceObservation))
        row.last_checked_at = NOW.replace(tzinfo=None)
        session.commit()
        recovered = _observe(session, state="down", checked_at=_at(-10), received_at=_at(1))
        assert recovered.state == "down" and recovered.error_code is None
        assert recovered.last_checked_at == _at(-10)


def _legacy_timeout(session, *, replay=False):
    from blockwart.services.monitoring import _record

    upsert_object(session, _gatus_service())
    session.commit()
    _observe(session, state="check_error", checked_at=NOW, received_at=NOW, error_code="timeout")
    row = session.scalar(select(ServiceObservation))
    row.last_checked_at = NOW.replace(tzinfo=None)
    row.last_success_at = _at(-10).replace(tzinfo=None)
    if replay:
        row.last_received_at = _at(60).replace(tzinfo=None)
    session.commit()
    return _record(row)


def test_legacy_recovery_before_upgrade(alembic_session_factory):
    from blockwart.domain.monitoring import monitoring_view

    with alembic_session_factory() as session:
        record = _legacy_timeout(session, replay=True)
        view = monitoring_view(
            data=_gatus_service().data,
            object_id="svc",
            catalog_health="healthy",
            record=record,
            now=_at(61),
            known_gatus_sources=frozenset({"prod"}),
        )
        assert view["state"] == "unknown" and view["error_code"] is None
        assert view["last_checked_at"] is None and view["last_received_at"] == _stamp(60)
        failed = _observe(
            session,
            state="check_error",
            checked_at=_at(62),
            received_at=_at(62),
            error_code="timeout",
        )
        assert failed.last_checked_at is None and failed.error_code == "timeout"
        assert failed.last_success_at == _at(-10)


def test_legacy_success_not_replaced_by_contradictory_replay(alembic_session_factory):
    with alembic_session_factory() as session:
        _legacy_timeout(session)
        for receipt in (1, 2):
            recovered = _observe(
                session, state="down", checked_at=_at(-10), received_at=_at(receipt)
            )
            assert recovered.state != "down" and recovered.last_checked_at is None
            assert recovered.last_success_at == _at(-10) and recovered.error_code is None
            assert recovered.last_received_at == _at(receipt)
        restored = _observe(session, state="healthy", checked_at=_at(-10), received_at=_at(3))
        assert restored.state == "healthy" and restored.last_checked_at == _at(-10)
        outage = _observe(session, state="down", checked_at=_at(-9), received_at=_at(4))
        assert outage.state == "down" and outage.last_checked_at == _at(-9)
