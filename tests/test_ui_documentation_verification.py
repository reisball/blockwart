"""Authenticated documentation confirmation is not a monitoring or health write."""

# ruff: noqa: F811
import json
from datetime import UTC, datetime
from html import unescape

import pytest
from catalog_root_support import _authorization, _login, root_client, root_state  # noqa: F401
from sqlalchemy import select

from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.monitoring import MonitoringObservation
from blockwart.domain.provenance import parse_rfc3339_utc
from blockwart.models import AuditEvent, CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import get_object, upsert_object
from blockwart.services.monitoring import MonitoringSettings, record_service_observation
from blockwart.services.seeds import import_seed_payload

DETAIL = "/objects/checkout"
VERIFY = DETAIL + "/verify-documentation"
SOURCE = "inventory:checkout"
PAST = "2024-01-10T12:00:00Z"


def _seed(state, *, verified_at=None, stale_after=None, observed=None):
    service = CatalogObjectIn(
        id="checkout",
        kind="service",
        label="Chekout",
        health="unknown",
        lifecycle="active",
        data={
            "schema_version": 1,
            "monitoring": {"enabled": True},
            "endpoints": [{"id": "web", "type": "Web", "url": "https://checkout.example.invalid"}],
        },
        provenance={
            "source_type": "import",
            "source_ref": SOURCE,
            "managed_by": "Example Operators",
            "observed_at": PAST,
            "verified_at": verified_at,
            "stale_after": stale_after,
        },
    )
    with state["session_factory"]() as session, session.begin():
        upsert_object(session, service)
        if observed:
            now = datetime.now(UTC)
            assert record_service_observation(
                session,
                object_id=service.id,
                object_instance_id=session.get(CatalogObject, service.id).instance_id,
                observation=MonitoringObservation(
                    provider="builtin_http",
                    state=observed,
                    checked_at=now,
                    http_status=503 if observed == "down" else 200,
                ),
                now=now,
                settings=MonitoringSettings(jitter_seconds=0),
            )
    return service


def _post(client, browser, etag, path=VERIFY, **fields):
    return client.post(
        path + "?lang=en",
        data={"csrf_token": browser.csrf_token, "if_match": etag, **fields},
        follow_redirects=False,
    )


def _attention(client):
    response = client.get("/attention?lang=en")
    assert response.status_code == 200
    return [
        row.split("<tr")[-1]
        for row in response.text.split("</tr>")
        if "<code>service:checkout</code>" in row
    ]


@pytest.mark.parametrize("observed", ["healthy", "down", None])
def test_confirmation_clears_only_documentation_reminder(root_client, root_state, observed):
    service = _seed(root_state, observed=observed)
    browser = root_state["owner_session"]
    _login(root_client, browser)
    detail = root_client.get(DETAIL + "?lang=en")
    assert detail.status_code == 200
    assert SOURCE in detail.text and "Example Operators" in detail.text
    assert "Not verified" in detail.text and "Verified today" in detail.text
    form = unescape(detail.text.split(f'action="{VERIFY}?', 1)[1].split("</form>", 1)[0])
    assert f'name="csrf_token" value="{browser.csrf_token}"' in form
    assert f'name="if_match" value="{detail.headers["etag"]}"' in form
    assert 'name="verified_at"' not in form
    assert "Automatic checks are off" in detail.text
    assert "<strong>Unknown</strong>" in detail.text
    if observed:
        assert f"Last observed state</dt><dd>{observed.title()}</dd>" in detail.text
    before = _attention(root_client)
    assert any('href="/objects/checkout#documentation"' in row for row in before)
    assert any('href="/objects/checkout#overview"' in row for row in before)
    if observed != "healthy":
        assert any('href="/objects/checkout#monitoring-title"' in row for row in before)
    if observed == "down":
        assert any(
            "Observed down" in row and "attention-severity-critical" in row for row in before
        )

    start = datetime.now(UTC)
    saved = _post(root_client, browser, detail.headers["etag"], health="healthy", verified_at=PAST)
    assert saved.status_code == 303 and saved.headers["location"].endswith("#documentation")
    after = _attention(root_client)
    assert after == [row for row in before if "#documentation" not in row]
    with root_state["session_factory"]() as session:
        result = get_object(session, service.id)
        assert result.revision == 2 and result.health == "unknown" and result.data == service.data
        assert start <= parse_rfc3339_utc(result.provenance.verified_at) <= datetime.now(UTC)
        assert result.provenance.manual_override
        assert result.provenance.source_ref == SOURCE
        assert result.provenance.observed_at == service.provenance.observed_at
        audit = session.scalars(
            select(AuditEvent).where(
                AuditEvent.object_id == service.id,
                AuditEvent.action == "documentation_verified",
            )
        ).one()
        details = json.loads(audit.details_json)
        assert audit.actor == details["principal_id"] == browser.principal.id
        assert details["object_ref"] == "service:checkout"
        assert (details["old_revision"], details["new_revision"]) == (1, 2)
        assert details["verified_at"] == result.provenance.verified_at
        assert SOURCE not in audit.details_json and "endpoints" not in audit.details_json
    german = root_client.get(DETAIL + "?lang=de")
    assert "Heute geprüft" in german.text and result.provenance.verified_at in german.text
    assert "Dokumentation geprüft" in german.text


def test_label_correction_and_health_keep_evidence_material_edit_invalidates(
    root_client, root_state
):
    service = _seed(root_state, verified_at=PAST)
    browser = root_state["owner_session"]
    _login(root_client, browser)
    assert (
        _post(root_client, browser, '"rev-1"', DETAIL, primary_name="Checkout").status_code == 303
    )
    with root_state["session_factory"]() as session, session.begin():
        current = get_object(session, service.id)
        assert current.label == "Checkout" and current.provenance.source_ref == SOURCE
        assert current.provenance.verified_at == service.provenance.verified_at
        assert current.provenance.manual_override
        imported = import_seed_payload(
            session,
            {
                "schema_version": 1,
                "objects": [
                    {"id": service.id, "kind": "service", "label": "Imported", "data": service.data}
                ],
                "relationships": [],
            },
            owner_principal_id=browser.principal.id,
        )
        assert imported.objects_imported == 0
        assert get_object(session, service.id).label == "Checkout"
    assert _post(root_client, browser, '"rev-2"', DETAIL, health="degraded").status_code == 303
    with root_state["session_factory"]() as session:
        current = get_object(session, service.id)
        assert current.provenance.verified_at == service.provenance.verified_at
    changed = _post(root_client, browser, '"rev-3"', DETAIL, service_running_version="2.1")
    assert changed.status_code == 303
    with root_state["session_factory"]() as session:
        current = get_object(session, service.id)
        assert current.data["service_information"]["running_version"] == "2.1"
        assert current.provenance.verified_at is None and current.provenance.manual_override
    assert any("#documentation" in row for row in _attention(root_client))


def test_api_echoed_stamp_cannot_verify_a_changed_endpoint(root_client, root_state):
    service = _seed(root_state, verified_at=PAST)
    payload = service.model_dump()
    payload["data"]["endpoints"][0]["url"] = "https://new.example.invalid"
    headers = {**_authorization(root_state["owner_token"]), "If-Match": '"rev-1"'}
    path = "/api/v1/objects/checkout"
    preview = root_client.post(path + "/update-preview", headers=headers, json=payload)
    assert preview.status_code == 200
    assert "/provenance/verified_at" in {change["path"] for change in preview.json()["diff"]}
    saved = root_client.put(path, headers=headers, json=payload)
    assert saved.status_code == 200
    with root_state["session_factory"]() as session:
        current = get_object(session, service.id)
        assert current.provenance.verified_at is None
        assert current.provenance.manual_override


@pytest.mark.parametrize("boundary", [PAST, "2099-12-31T12:00:00Z"])
def test_confirmation_retires_only_elapsed_deadline(root_client, root_state, boundary):
    service = _seed(root_state, verified_at=PAST, stale_after=boundary)
    browser = root_state["owner_session"]
    _login(root_client, browser)
    assert any("#documentation" in row for row in _attention(root_client)) == (boundary == PAST)
    assert _post(root_client, browser, '"rev-1"').status_code == 303
    with root_state["session_factory"]() as session:
        current = get_object(session, service.id)
        expected = None if boundary == PAST else service.provenance.stale_after
        assert current.provenance.stale_after == expected
        assert not current.provenance.is_stale
    assert not any("#documentation" in row for row in _attention(root_client))


def test_confirmation_needs_csrf_and_current_etag(root_client, root_state):
    _seed(root_state)
    browser = root_state["owner_session"]
    _login(root_client, browser)
    tag = root_client.get(DETAIL).headers["etag"]
    assert root_client.post(VERIFY, data={"if_match": tag}).status_code == 422
    invalid = root_client.post(VERIFY, data={"if_match": tag, "csrf_token": "invalid"})
    assert invalid.status_code == 403
    assert _post(root_client, browser, "").status_code == 428
    assert _post(root_client, browser, tag, DETAIL, primary_name="Checkout").status_code == 303
    stale = _post(root_client, browser, tag)
    assert stale.status_code == 412 and "Reload the page" in stale.text
    assert VERIFY not in stale.text and "Open current record" in stale.text
    with root_state["session_factory"]() as session:
        current = get_object(session, "checkout")
        assert current.revision == 2 and current.provenance.verified_at is None
        assert current.label == "Checkout"
    assert _post(root_client, browser, '"rev-2"').status_code == 303
    assert _post(root_client, browser, '"rev-2"', DETAIL, label="Old").status_code == 412


@pytest.mark.parametrize("role", [Role.DISCOVERER, Role.VIEWER, Role.EDITOR])
def test_source_and_action_follow_current_permission(root_client, root_state, role):
    _seed(root_state)
    browser = root_state["admin_session"]
    with root_state["session_factory"]() as session, session.begin():
        create_object_grant(
            session,
            principal_id=browser.principal.id,
            object_id="checkout",
            role=role,
            scope=GrantScope.SELF,
        )
    _login(root_client, browser)
    detail = root_client.get(DETAIL + "?lang=en")
    assert detail.status_code == 200
    assert (SOURCE in detail.text) == (role != Role.DISCOVERER)
    assert (VERIFY in detail.text) == (role == Role.EDITOR)
    # Grant creation advances the revision. Only a stub lacks an ETag.
    result = _post(root_client, browser, detail.headers.get("etag", '"rev-2"'))
    assert result.status_code == (303 if role == Role.EDITOR else 403)


def test_invalid_provenance_cannot_be_confirmed_or_exposed(root_client, root_state):
    service = _seed(root_state)
    browser = root_state["owner_session"]
    _login(root_client, browser)
    invalid = json.dumps({"source_type": "invalid", "source_ref": "unreadable.example.invalid"})
    with root_state["session_factory"]() as session, session.begin():
        session.get(CatalogObject, service.id).provenance_json = invalid
    detail = root_client.get(DETAIL + "?lang=en")
    assert detail.status_code == 200 and VERIFY not in detail.text
    refused = _post(root_client, browser, detail.headers["etag"])
    assert refused.status_code == 409
    assert "unreadable.example.invalid" not in detail.text + refused.text
    with root_state["session_factory"]() as session:
        row = session.get(CatalogObject, service.id)
        assert row.provenance_json == invalid and f'"rev-{row.revision}"' == detail.headers["etag"]
