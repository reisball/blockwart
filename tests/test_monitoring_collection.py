"""Application polling status is distinct from the last service measurement."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from test_attention_view import _access
from test_service_monitoring import _endpoint, _service

from blockwart.api.security import require_api_read_access
from blockwart.config import Settings
from blockwart.domain.monitoring import MonitoringObservation
from blockwart.main import create_app
from blockwart.models import CatalogObject
from blockwart.services import agent, queries
from blockwart.services.catalog import upsert_object
from blockwart.services.monitoring import record_service_observation
from blockwart.ui.security import require_browser_read_access

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


def _reader(database, *, polling, readable, **settings):
    app = create_app(
        Settings(
            database_url=database.database_url,
            monitoring_poller_enabled=polling,
            monitoring_jitter_seconds=0,
            **settings,
        )
    )
    access = _access(readable=readable, discoverable={"stub"})

    def browser(request: Request):
        request.state.read_access = access
        return access

    app.dependency_overrides[require_browser_read_access] = browser
    app.dependency_overrides[require_api_read_access] = lambda: access
    # Deliberately skip lifespan: these reads must never run a background poller.
    return TestClient(app)


def _panel(client, service, lang):
    page = client.get(f"/objects/{service}?lang={lang}").raise_for_status().text
    return page.split('id="monitoring-title"', 1)[1].split("</section>", 1)[0]


@pytest.mark.parametrize(
    ("lang", "paused", "unconfigured", "pending", "active", "fresh", "down", "unknown"),
    [
        (
            "en",
            "Automatic checks are off",
            "Monitoring is not enabled for this service",
            "Pending first check",
            "Automatic checks are enabled",
            "Fresh",
            "Down",
            "Unknown",
        ),
        (
            "de",
            "Automatische Prüfungen sind ausgeschaltet",
            "Für diesen Service ist das Monitoring nicht aktiviert",
            "Erste Prüfung ausstehend",
            "Automatische Prüfungen sind eingeschaltet",
            "Aktuell",
            "Ausgefallen",
            "Unbekannt",
        ),
    ],
)
def test_read_only_collection_explanations_and_resume(
    alembic_database, monkeypatch, lang, paused, unconfigured, pending, active, fresh, down, unknown
):
    monkeypatch.setattr(queries, "datetime", _Clock)
    monkeypatch.setattr(agent, "datetime", _Clock)
    readable = {"unconfigured", "pending", "observed", "maintenance"}
    with alembic_database.sessions() as session:
        for name in readable | {"stub", "hidden"}:
            upsert_object(
                session,
                _service(
                    name,
                    monitoring=None if name == "unconfigured" else {"enabled": True},
                    endpoints=[_endpoint()],
                    health="maintenance" if name == "maintenance" else "healthy",
                ),
            )
            if name in {"observed", "maintenance", "stub"}:
                record_service_observation(
                    session,
                    object_id=name,
                    object_instance_id=session.get(CatalogObject, name).instance_id,
                    observation=MonitoringObservation(
                        provider="builtin_http",
                        state="down",
                        checked_at=NOW - timedelta(seconds=9 if name == "stub" else 1),
                        http_status=503,
                    ),
                    now=NOW,
                )
        session.commit()

    off = _reader(alembic_database, polling=False, readable=readable)
    on = _reader(alembic_database, polling=True, readable=readable)
    for client in (off, on, off):
        observed = client.get("/api/v1/objects/observed").raise_for_status().json()
        view = observed["monitoring"]
        assert view["observed_state"] == "down"
        assert view["last_checked_at"] == "2026-12-01T11:59:59.000000Z"
        assert (
            view["effective_health"]
            == observed["health"]
            == ("unknown" if client is off else "down")
        )
        assert view["state"] == observed["health"]
        assert view["freshness"] == ("stale" if client is off else "fresh")
        assert view["next_due_at"] == (None if client is off else "2026-12-01T12:04:59.000000Z")
        context = client.get("/api/agent/objects/observed").raise_for_status().json()
        assert context["objects"][0]["monitoring"] == view
        assert client.get("/api/v1/objects/maintenance").json()["health"] == "maintenance"
        configured = _panel(client, "pending", lang)
        absent = _panel(client, "unconfigured", lang)
        last = _panel(client, "observed", lang)
        assert unconfigured in absent and pending not in absent and paused not in absent
        assert (paused if client is off else active) in configured
        assert (pending in configured) == (client is on)
        assert (paused if client is off else active) in last
        assert f"<dd>{down}</dd>" in last and view["last_checked_at"] in last
        assert (f"<dd>{fresh}</dd>" in last) == (client is on)
        if client is off:
            assert f"<dd>{unknown}</dd>" in last and last.count(f"<dd>{down}</dd>") == 1
        for panel in (configured, absent, last):
            assert "BLOCKWART_" not in panel and "monitoring_poller" not in panel
            assert 'name="monitoring_enabled"' not in panel
        stub = client.get(f"/objects/stub?lang={lang}").raise_for_status().text
        # The explorer also carries readable services. Check only the stub's unique instant.
        assert 'id="monitoring-title"' not in stub and "2026-12-01T11:59:51" not in stub
        assert client.get("/objects/hidden").status_code == 404


def test_pausing_is_not_an_overdue_measurement(alembic_database):
    from test_attention_view import _page

    with alembic_database.sessions.begin() as session:
        upsert_object(
            session,
            _service(
                "observed",
                monitoring={"enabled": True},
                endpoints=[_endpoint()],
                health="healthy",
            ),
        )
        record_service_observation(
            session,
            object_id="observed",
            object_instance_id=session.get(CatalogObject, "observed").instance_id,
            observation=MonitoringObservation(
                provider="builtin_http",
                state="down",
                checked_at=NOW - timedelta(seconds=1),
                http_status=503,
            ),
            now=NOW,
        )
    for polling, expected in [(False, []), (True, ["monitoring_observed_down"])]:
        client = _reader(alembic_database, polling=polling, readable={"observed"})
        with client.app.state.session_factory() as session:
            page = _page(session, _access(readable={"observed"}), category="monitoring", now=NOW)
            assert [item.reason_code for item in page.items] == expected
            status = page.summary.signals["monitoring"]
            assert status.evaluated == int(polling)
            if not polling:
                assert status.state == "not_applicable"
            assert page.summary.signals["endpoint"].evaluated == 1
