"""Authenticated overview edits keep manual asset health distinct from observations."""

# ruff: noqa: F811
import re
from datetime import UTC, datetime

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401

from blockwart.domain.asset_state import ASSET_HEALTH_VALUES, ASSET_LIFECYCLES
from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.monitoring import MonitoringObservation
from blockwart.domain.schema_projection import minimal_object_data
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import get_object, upsert_object
from blockwart.services.monitoring import MonitoringSettings, record_service_observation


def _overview(response):
    assert response.status_code == 200
    return response.text.split('class="integrated-detail"', 1)[1].split("</section>", 1)[0]


def _save(client, browser, object_id, editor, **fields):
    return client.post(
        f"/objects/{object_id}",
        data={"csrf_token": browser.csrf_token, "if_match": editor.headers["etag"], **fields},
        follow_redirects=False,
    )


def _attention(client, ref, category):
    response = client.get(f"/attention?category={category}&lang=en")
    assert response.status_code == 200
    # The filter options include every reason, even when no item matches.
    return [
        reason
        for row in response.text.split("</tr>")
        if f"<code>{ref}</code>" in row
        for reason in re.findall(r"<td><strong>([^<]+)</strong>", row)
    ]


def test_host_maintenance_preserves_lifecycle_and_overview_fields(root_client, root_state):
    browser = root_state["owner_session"]
    _login(root_client, browser)
    host = CatalogObjectIn(
        id="rack",
        kind="host",
        label="Lab host",
        summary="Separate label\nand DNS name",
        lifecycle="active",
        health="degraded",
        data={"schema_version": 1, "network": {"hostnames": ["rack.example.invalid", "alias"]}},
    )
    with root_state["session_factory"]() as session, session.begin():
        upsert_object(session, host)
    fields = {
        "primary_name": "rack.example.invalid",
        "summary": host.summary.replace("\n", "\r\n"),
        "kind": "host",
        "environment": "unclassified",
        "lifecycle": "active",
    }
    editor = root_client.get("/objects/rack?edit=overview&lang=en")
    html = _overview(editor)
    assert 'name="status"' not in html
    assert '<select disabled aria-describedby="legacy-status-help">' in html
    assert "Manual health" in html
    for name, options in (("lifecycle", ASSET_LIFECYCLES), ("health", ASSET_HEALTH_VALUES)):
        control = html.split(f'name="{name}"', 1)[1].split("</select>", 1)[0]
        assert re.findall(r'<option value="([^"]+)"', control) == list(options)
        assert f'value="{getattr(host, name)}" selected' in control
    assert _attention(root_client, "host:rack", "lifecycle") == ["Recorded health degraded"]

    saved = _save(root_client, browser, "rack", editor, **fields, health="maintenance")
    assert saved.status_code == 303
    stale = _save(root_client, browser, "rack", editor, **fields, health="healthy")
    assert stale.status_code == 412
    during = root_client.get("/objects/rack?edit=overview&lang=de")
    assert 'value="maintenance" selected>Wartung' in _overview(during)
    assert "Manueller Zustand" in _overview(during)
    assert _attention(root_client, "host:rack", "lifecycle") == ["Declared maintenance"]
    # Reposting the derived legacy status must not turn maintenance into "planned".
    assert _save(root_client, browser, "rack", during, status="inactive").status_code == 303
    with root_state["session_factory"]() as session:
        stored = get_object(session, "rack")
        assert (stored.lifecycle, stored.health, stored.status) == (
            "active",
            "maintenance",
            "inactive",
        )
        assert (stored.label, stored.summary, stored.data) == (host.label, host.summary, host.data)

    ended = _save(root_client, browser, "rack", during, **fields, health="degraded")
    assert ended.status_code == 303
    assert _attention(root_client, "host:rack", "lifecycle") == ["Recorded health degraded"]
    with root_state["session_factory"]() as session:
        stored = get_object(session, "rack")
        assert (stored.lifecycle, stored.health, stored.status) == ("active", "degraded", "active")
        assert stored.revision == 3
        assert (stored.label, stored.summary, stored.data) == (host.label, host.summary, host.data)


def test_service_maintenance_silences_but_does_not_replace_observation(root_client, root_state):
    browser = root_state["owner_session"]
    _login(root_client, browser)
    service = CatalogObjectIn(
        id="check",
        kind="service",
        label="Check",
        lifecycle="active",
        health="healthy",
        data={
            "schema_version": 1,
            "monitoring": {"enabled": True},
            "endpoints": [{"id": "web", "type": "Web", "url": "https://check.example.invalid"}],
        },
    )
    now = datetime.now(UTC)
    with root_state["session_factory"]() as session, session.begin():
        upsert_object(session, service)
        record_service_observation(
            session,
            object_id="check",
            object_instance_id=session.get(CatalogObject, "check").instance_id,
            observation=MonitoringObservation(
                provider="builtin_http", state="down", checked_at=now, http_status=503
            ),
            now=now,
            settings=MonitoringSettings(jitter_seconds=0),
        )

    for manual, effective, incidents, next_health in (
        ("healthy", "Down", ["Observed down"], "maintenance"),
        ("maintenance", "Maintenance", [], "healthy"),
        ("healthy", "Down", ["Observed down"], None),
    ):
        detail = root_client.get("/objects/check?lang=en")
        assert f"<strong>{manual.title()}</strong>" in _overview(detail)
        assert "<dt>Last observed state</dt><dd>Down</dd>" in detail.text
        assert f"<dt>Effective health</dt><dd>{effective}</dd>" in detail.text
        assert _attention(root_client, "service:check", "monitoring") == incidents
        editor = root_client.get("/objects/check?edit=overview&lang=en")
        assert f'value="{manual}" selected' in _overview(editor)
        assert "Last observed state: Down (Fresh)" in _overview(editor)
        if next_health:
            saved = _save(
                root_client,
                browser,
                "check",
                editor,
                lifecycle="active",
                health=next_health,
            )
            assert saved.status_code == 303


@pytest.mark.parametrize("kind", ["system", "network", "device", "project"])
def test_overview_state_controls_follow_object_kind(root_client, root_state, kind):
    browser = root_state["owner_session"]
    _login(root_client, browser)
    sample = CatalogObjectIn(id="sample", kind=kind, label="Sample", data=minimal_object_data(kind))
    with root_state["session_factory"]() as session, session.begin():
        upsert_object(session, sample)
    editor = root_client.get("/objects/sample?edit=overview")
    html = _overview(editor)
    assert ('name="status"' in html) == (kind == "project")
    for field in ("lifecycle", "health"):
        assert (f'name="{field}"' in html) == (kind != "project")
    invalid = _save(
        root_client,
        browser,
        "sample",
        editor,
        lifecycle="active",
        health="maintenance" if kind == "project" else "unsupported",
    )
    assert invalid.status_code == 422

    if kind != "project":
        saved = _save(
            root_client,
            browser,
            "sample",
            editor,
            primary_name=sample.label,
            lifecycle="retired",
            health="unknown",
        )
        assert saved.status_code == 303
        with root_state["session_factory"]() as session:
            stored = get_object(session, "sample")
            assert (stored.lifecycle, stored.health, stored.status) == (
                "retired",
                "unknown",
                "deleted",
            )
            assert stored.data == sample.data


def test_viewer_cannot_edit_asset_health(root_client, root_state):
    browser = root_state["admin_session"]
    _login(root_client, browser)
    with root_state["session_factory"]() as session, session.begin():
        create_object_grant(
            session,
            principal_id=browser.principal.id,
            object_id="existing-object",
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
    editor = root_client.get("/objects/existing-object?edit=overview")
    assert 'name="health"' not in _overview(editor)
    denied = _save(
        root_client, browser, "existing-object", editor, lifecycle="active", health="maintenance"
    )
    assert denied.status_code == 403
    with root_state["session_factory"]() as session:
        assert get_object(session, "existing-object").health == "unknown"
