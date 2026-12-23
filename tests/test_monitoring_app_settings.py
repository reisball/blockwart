"""Application monitoring configuration is independent of other app instances."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_release_monitoring import _service

from blockwart.config import Settings
from blockwart.main import create_app
from blockwart.services.catalog import upsert_object


def test_monitoring_reads_use_each_app_snapshot(
    alembic_database, install_unrestricted_read_access, monkeypatch
):
    with alembic_database.sessions() as session:
        service = _service("app-settings")
        service.data["monitoring"] = {"enabled": True}
        upsert_object(session, service)
        session.commit()

    def client(health, release):
        app = create_app(
            Settings(
                database_url=alembic_database.database_url,
                monitoring_default_interval_seconds=health,
                release_monitoring_default_interval_seconds=release,
            )
        )
        install_unrestricted_read_access(app)
        return TestClient(app)

    with client(120, 7200) as first, client(180, 10800) as second:
        monkeypatch.setenv("BLOCKWART_MONITORING_DEFAULT_INTERVAL_SECONDS", "600")
        monkeypatch.setenv("BLOCKWART_RELEASE_MONITORING_DEFAULT_INTERVAL_SECONDS", "14400")
        for app, health, release in [(first, 120, 7200), (second, 180, 10800), (first, 120, 7200)]:
            detail = app.get("/api/v1/objects/app-settings").raise_for_status().json()
            agent = app.get("/api/agent/objects/app-settings").raise_for_status().json()
            for item in (detail, agent["objects"][0]):
                assert item["monitoring"]["interval_seconds"] == health
                assert item["release_monitoring"]["interval_seconds"] == release
            overview = app.get("/api/v1/release-updates").raise_for_status().json()
            assert overview["items"][0]["release_monitoring"]["interval_seconds"] == release
            # A broken deployment change must not invalidate either running app.
            monkeypatch.setenv("BLOCKWART_MONITORING_ALLOWED_TARGET_HOSTS", "invalid")


def test_invalid_environment_still_rejects_new_app(monkeypatch):
    monkeypatch.setenv("BLOCKWART_MONITORING_ALLOWED_TARGET_HOSTS", "invalid")
    with pytest.raises(ValidationError, match="monitoring target policy is invalid"):
        create_app()
