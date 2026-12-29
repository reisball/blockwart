from __future__ import annotations

import json
import re
import secrets
from collections.abc import Generator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_project_management_ui import BrowserForm

from blockwart.api.deps import get_session
from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, PlatformRole, Role
from blockwart.domain.timestamps import format_rfc3339_utc
from blockwart.main import create_app
from blockwart.models import (
    BrowserSession,
    ObjectGrant,
    PasswordCredential,
    Principal,
    SecurityEvent,
    ServiceToken,
)
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.commands import revision_etag
from blockwart.services.identity import (
    create_human_principal,
    create_service_account,
    issue_browser_session,
    issue_service_token,
    utc_now,
    verify_password,
)
from blockwart.ui.security import AUTH_CSRF_COOKIE_NAME, AUTH_SESSION_COOKIE_NAME

PASSWORD = "browser-platform-admin-password"


@pytest.fixture
def principal_admin_ui_state(alembic_session_factory):
    with alembic_session_factory() as session:
        with transaction(session):
            root = upsert_object(
                session,
                CatalogObjectIn(
                    id="ui-admin-root",
                    kind="host",
                    label="UI Admin Root",
                    lifecycle="active",
                    health="healthy",
                    data={"schema_version": 1},
                ),
            )
            admin = create_human_principal(
                session,
                login="browser.admin",
                display_name="Browser Admin",
                password=PASSWORD,
                platform_role=PlatformRole.ADMIN,
            )
            ordinary = create_human_principal(
                session,
                login="browser.ordinary",
                display_name="Browser Ordinary",
                password=PASSWORD,
            )
            target = create_service_account(
                session,
                login="browser.target",
                display_name="Browser Target",
            )
            grants = {}
            for principal_id in (admin.id, ordinary.id):
                grant = create_object_grant(
                    session,
                    principal_id=principal_id,
                    object_id=root.id,
                    role=Role.OWNER,
                    scope=GrantScope.SELF,
                )
                grants[principal_id] = grant.id
            admin_session = issue_browser_session(
                session, principal_id=admin.id, ttl_seconds=3600
            )
            ordinary_session = issue_browser_session(
                session, principal_id=ordinary.id, ttl_seconds=3600
            )
    return {
        "session_factory": alembic_session_factory,
        "admin_id": admin.id,
        "target_id": target.id,
        "ordinary_id": ordinary.id,
        "ordinary_grant_id": grants[ordinary.id],
        "admin_session": admin_session,
        "ordinary_session": ordinary_session,
    }


@pytest.fixture
def principal_admin_ui_client(principal_admin_ui_state) -> Generator[TestClient, None, None]:
    app = create_app()
    sessions = principal_admin_ui_state["session_factory"]

    def override_get_session() -> Generator[Session, None, None]:
        with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app, base_url="https://testserver") as client:
        yield client


def _login(client: TestClient, issued) -> None:
    client.cookies.set(AUTH_SESSION_COOKIE_NAME, issued.value)
    client.cookies.set(AUTH_CSRF_COOKIE_NAME, issued.csrf_token)


def _prepare_principal_update_guard(state) -> None:
    target_id = state["target_id"]
    with state["session_factory"]() as session:
        with transaction(session):
            issue_service_token(
                session,
                principal_id=target_id,
                name="principal-update-validation-guard",
            )


def _principal_update_snapshot(state, principal_id: str | None = None) -> tuple[object, ...]:
    target_id = principal_id or state["target_id"]
    with state["session_factory"]() as session:
        principal = session.get(Principal, target_id)
        assert principal is not None
        password_credentials = tuple(
            (row.password_hash, row.updated_at)
            for row in session.scalars(
                select(PasswordCredential).where(
                    PasswordCredential.principal_id == target_id
                )
            )
        )
        browser_sessions = tuple(
            (row.id, row.revoked_at, row.last_seen_at)
            for row in session.scalars(
                select(BrowserSession).where(BrowserSession.principal_id == target_id)
            )
        )
        service_tokens = tuple(
            (row.id, row.revoked_at, row.rotated_at, row.last_used_at)
            for row in session.scalars(
                select(ServiceToken).where(ServiceToken.principal_id == target_id)
            )
        )
        security_events = tuple(
            (row.id, row.event_type, row.outcome, row.details_json)
            for row in session.scalars(
                select(SecurityEvent).where(SecurityEvent.principal_id == target_id)
            )
        )
        return (
            principal.display_name,
            principal.active,
            principal.platform_role,
            principal.revision,
            password_credentials,
            browser_sessions,
            service_tokens,
            security_events,
        )


def test_admin_navigation_and_pages_are_hidden_from_non_admin(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    _login(principal_admin_ui_client, principal_admin_ui_state["ordinary_session"])
    ordinary_settings = principal_admin_ui_client.get("/settings")
    denied = principal_admin_ui_client.get("/admin/principals")
    assert ordinary_settings.status_code == 200
    assert 'href="/settings/schema"' in ordinary_settings.text
    assert 'href="/admin/principals"' not in ordinary_settings.text
    assert denied.status_code == 403

    _login(principal_admin_ui_client, principal_admin_ui_state["admin_session"])
    admin_settings = principal_admin_ui_client.get("/settings?lang=de")
    page = principal_admin_ui_client.get("/admin/principals?lang=de")
    detail = principal_admin_ui_client.get(
        f"/admin/principals/{principal_admin_ui_state['target_id']}?lang=de"
    )
    catalog = principal_admin_ui_client.get("/")
    assert admin_settings.status_code == 200
    assert 'href="/admin/principals"' in admin_settings.text
    assert page.status_code == 200
    assert "Benutzer &amp; Agents" in page.text
    assert "browser.target" in page.text
    assert 'href="/settings"' in page.text
    assert 'class="language-switcher"' not in page.text
    assert 'data-theme-value="dark"' not in page.text
    assert detail.status_code == 200
    assert 'class="language-switcher"' not in detail.text
    assert 'data-theme-value="dark"' not in detail.text
    assert 'href="/settings"' in catalog.text
    assert 'href="/admin/principals"' not in catalog.text
    assert 'href="/settings/schema"' not in catalog.text


def test_admin_principal_list_exposes_exhaustive_next_cursor_navigation(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    _login(principal_admin_ui_client, principal_admin_ui_state["admin_session"])

    first = principal_admin_ui_client.get("/admin/principals?limit=2&q=browser")

    assert first.status_code == 200
    assert 'rel="next"' in first.text
    assert "cursor=" in first.text
    assert "q=browser" in first.text


def test_admin_principal_list_rejects_invalid_principal_type_filter_safely(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    _login(principal_admin_ui_client, principal_admin_ui_state["admin_session"])

    response = principal_admin_ui_client.get(
        "/admin/principals?principal_type=definitely-invalid"
    )

    assert response.status_code == 422
    assert "Internal Server Error" not in response.text


def test_admin_principal_list_rejects_invalid_active_filter_safely(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    _login(principal_admin_ui_client, principal_admin_ui_state["admin_session"])

    response = principal_admin_ui_client.get("/admin/principals?active=bogus")

    assert response.status_code == 422
    assert "Internal Server Error" not in response.text


@pytest.mark.parametrize(
    ("lang", "invalid_role", "missing", "conflict"),
    [
        (
            "en",
            "Unsupported grant role or scope.",
            "A required field is missing.",
            "The change conflicts with the current state.",
        ),
        (
            "de",
            "Nicht unterstützte Rolle oder nicht unterstützter Geltungsbereich.",
            "Ein Pflichtfeld fehlt.",
            "Die Änderung steht im Konflikt mit dem aktuellen Stand.",
        ),
    ],
)
def test_admin_grant_errors_use_safe_translations(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
    monkeypatch,
    lang: str,
    invalid_role: str,
    missing: str,
    conflict: str,
) -> None:
    from blockwart.services.commands import CommandConflict

    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    client = principal_admin_ui_client
    _login(client, issued)
    url = f"/admin/principals/{target_id}/grants?lang={lang}"
    fields = {
        "csrf_token": issued.csrf_token,
        "object_id": "ui-admin-root",
        "scope": "self",
        "if_match": '"rev-3"',
    }
    rejected = client.post(url, data={**fields, "role": "private-role-marker"})
    assert rejected.status_code == 422
    assert invalid_role in rejected.text
    assert "private-role-marker" not in rejected.text
    incomplete = client.post(url, data=fields)
    assert incomplete.status_code == 422
    assert missing in incomplete.text

    def unexpected(*args, **kwargs):
        raise CommandConflict("private-error-marker")

    monkeypatch.setattr("blockwart.ui.admin.create_managed_principal_grant", unexpected)
    unknown = client.post(url, data={**fields, "role": "viewer"})
    assert unknown.status_code == 409
    assert conflict in unknown.text
    assert "private-error-marker" not in unknown.text


def test_admin_ui_manages_assignment_from_principal_side(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    _login(principal_admin_ui_client, issued)

    create = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}/grants",
        data={
            "csrf_token": issued.csrf_token,
            "object_id": "ui-admin-root",
            "role": "viewer",
            "scope": "self",
            "if_match": '"rev-3"',
        },
        follow_redirects=False,
    )
    detail = principal_admin_ui_client.get(f"/admin/principals/{target_id}")

    assert create.status_code == 303
    assert detail.status_code == 200
    assert "UI Admin Root" in detail.text
    assert "viewer" in detail.text


def test_admin_ui_maps_last_owner_deactivation_to_conflict(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    state = principal_admin_ui_state
    issued = state["admin_session"]
    target_id = state["target_id"]
    with state["session_factory"]() as session:
        with transaction(session):
            protected = upsert_object(
                session,
                CatalogObjectIn(
                    id="ui-target-owner",
                    kind="host",
                    label="UI Target Owner",
                    lifecycle="active",
                    health="healthy",
                    data={"schema_version": 1},
                ),
            )
            create_object_grant(
                session,
                principal_id=target_id,
                object_id=protected.id,
                role=Role.OWNER,
                scope=GrantScope.SELF,
            )
    before = _principal_update_snapshot(state)
    _login(principal_admin_ui_client, issued)

    response = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "display_name": "Browser Target",
            "active": "inactive",
            "platform_role": "",
        },
        follow_redirects=False,
    )

    assert response.status_code == 409
    assert "deactivating the principal would orphan object access" in response.text
    assert _principal_update_snapshot(state) == before
    with state["session_factory"]() as session:
        assert session.get(Principal, target_id).active is True
        assert session.scalar(
            select(ObjectGrant).where(
                ObjectGrant.principal_id == target_id,
                ObjectGrant.object_id == "ui-target-owner",
                ObjectGrant.role == Role.OWNER,
            )
        ) is not None


@pytest.mark.parametrize(
    ("active", "platform_role"),
    (("bogus", ""), ("active", "bogus")),
)
def test_admin_ui_rejects_invalid_principal_update_enums_without_side_effects(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
    active: str,
    platform_role: str,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    _prepare_principal_update_guard(principal_admin_ui_state)
    before = _principal_update_snapshot(principal_admin_ui_state)
    _login(principal_admin_ui_client, issued)
    response = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "display_name": "Must Not Change",
            "active": active,
            "platform_role": platform_role,
        },
        follow_redirects=False,
    )

    assert response.status_code == 422
    assert _principal_update_snapshot(principal_admin_ui_state) == before


@pytest.mark.parametrize("missing_field", ("active", "platform_role"))
def test_admin_ui_requires_complete_principal_update_without_side_effects(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
    missing_field: str,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    _prepare_principal_update_guard(principal_admin_ui_state)
    before = _principal_update_snapshot(principal_admin_ui_state)
    _login(principal_admin_ui_client, issued)
    data = {
        "csrf_token": issued.csrf_token,
        "if_match": '"rev-1"',
        "display_name": "Must Not Change",
        "active": "active",
        "platform_role": "",
    }
    del data[missing_field]

    response = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}",
        data=data,
        follow_redirects=False,
    )

    assert response.status_code == 422
    assert _principal_update_snapshot(principal_admin_ui_state) == before


def test_admin_ui_rejects_multiple_platform_roles_without_side_effects(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    _prepare_principal_update_guard(principal_admin_ui_state)
    before = _principal_update_snapshot(principal_admin_ui_state)
    _login(principal_admin_ui_client, issued)

    response = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "display_name": "Must Not Change",
            "active": "active",
            "platform_role": ["", "admin"],
        },
        follow_redirects=False,
    )

    assert response.status_code == 422
    assert _principal_update_snapshot(principal_admin_ui_state) == before


@pytest.mark.parametrize(
    ("principal_kind", "principal_id_key"),
    (("human", "ordinary_id"), ("service_account", "target_id")),
)
def test_admin_ui_updates_principal_without_platform_role_across_full_lifecycle(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
    principal_kind: str,
    principal_id_key: str,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    principal_id = principal_admin_ui_state[principal_id_key]
    sessions = principal_admin_ui_state["session_factory"]
    if principal_kind == "human":
        credential_model = BrowserSession
        credential_id = principal_admin_ui_state["ordinary_session"].session_id
    else:
        credential_model = ServiceToken
        with sessions() as session:
            with transaction(session):
                credential_id = issue_service_token(
                    session,
                    principal_id=principal_id,
                    name="lifecycle-regression",
                ).token_id
    _login(principal_admin_ui_client, issued)
    renamed = f"Renamed {principal_kind}"

    rename = principal_admin_ui_client.post(
        f"/admin/principals/{principal_id}",
        headers={"X-Correlation-ID": f"{principal_kind}-rename"},
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "display_name": renamed,
            "active": "active",
            "platform_role": "",
        },
        follow_redirects=False,
    )
    assert rename.status_code == 303
    assert rename.headers["location"] == f"/admin/principals/{principal_id}"
    detail = principal_admin_ui_client.get(rename.headers["location"])
    assert detail.status_code == 200
    assert renamed in detail.text
    with sessions() as session:
        principal = session.get(Principal, principal_id)
        credential = session.get(credential_model, credential_id)
        assert principal is not None
        assert (principal.display_name, principal.active, principal.platform_role) == (
            renamed,
            True,
            None,
        )
        assert principal.revision == 2
        assert credential is not None and credential.revoked_at is None

    deactivate = principal_admin_ui_client.post(
        f"/admin/principals/{principal_id}",
        headers={"X-Correlation-ID": f"{principal_kind}-deactivate"},
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-2"',
            "display_name": renamed,
            "active": "inactive",
            "platform_role": "",
        },
        follow_redirects=False,
    )
    assert deactivate.status_code == 303
    with sessions() as session:
        principal = session.get(Principal, principal_id)
        credential = session.get(credential_model, credential_id)
        assert principal is not None
        assert principal.active is False
        assert principal.platform_role is None
        assert principal.revision == 3
        assert credential is not None and credential.revoked_at is not None
        revoked_at = credential.revoked_at

    reactivate = principal_admin_ui_client.post(
        f"/admin/principals/{principal_id}",
        headers={"X-Correlation-ID": f"{principal_kind}-reactivate"},
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-3"',
            "display_name": renamed,
            "active": "active",
            "platform_role": "",
        },
        follow_redirects=False,
    )
    assert reactivate.status_code == 303
    with sessions() as session:
        principal = session.get(Principal, principal_id)
        credential = session.get(credential_model, credential_id)
        events = session.scalars(
            select(SecurityEvent)
            .where(
                SecurityEvent.principal_id == principal_id,
                SecurityEvent.event_type == "principal_updated",
            )
            .order_by(SecurityEvent.id)
        ).all()
        assert principal is not None
        assert principal.active is True
        assert principal.platform_role is None
        assert principal.revision == 4
        assert credential is not None and credential.revoked_at == revoked_at
        assert [(event.outcome, event.channel) for event in events] == [
            ("success", "ui"),
            ("success", "ui"),
            ("success", "ui"),
        ]
        assert [json.loads(event.details_json) for event in events] == [
            {
                "active": active,
                "actor_principal_id": principal_admin_ui_state["admin_id"],
                "catalog_role": "none",
                "platform_role": "none",
                "revision": revision,
            }
            for active, revision in ((1, 2), (0, 3), (1, 4))
        ]
        assert renamed not in " ".join(event.details_json for event in events)


def test_admin_ui_demotes_admin_when_another_active_admin_exists(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    admin_id = principal_admin_ui_state["admin_id"]
    sessions = principal_admin_ui_state["session_factory"]
    with sessions() as session:
        with transaction(session):
            second_admin = create_human_principal(
                session,
                login="browser.second.admin",
                display_name="Browser Second Admin",
                password=PASSWORD,
                platform_role=PlatformRole.ADMIN,
            )
            second_admin_id = second_admin.id
    _login(principal_admin_ui_client, issued)

    response = principal_admin_ui_client.post(
        f"/admin/principals/{admin_id}",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "display_name": "Demoted Browser Admin",
            "active": "active",
            "platform_role": "",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    landing = principal_admin_ui_client.get(response.headers["location"])
    assert landing.status_code == 200
    assert landing.url.path == "/settings"
    assert landing.headers["content-type"].startswith("text/html")
    assert 'id="main-content"' in landing.text
    assert 'href="/admin/principals"' not in landing.text
    with sessions() as session:
        demoted = session.get(Principal, admin_id)
        remaining = session.get(Principal, second_admin_id)
        assert demoted is not None
        assert (demoted.display_name, demoted.active, demoted.platform_role) == (
            "Demoted Browser Admin",
            True,
            None,
        )
        assert demoted.revision == 2
        assert remaining is not None and remaining.platform_role == PlatformRole.ADMIN


@pytest.mark.parametrize(
    ("active", "platform_role"),
    (("active", ""), ("inactive", "admin")),
)
def test_admin_ui_rejects_last_active_admin_demotion_or_deactivation_atomically(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
    active: str,
    platform_role: str,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    admin_id = principal_admin_ui_state["admin_id"]
    before = _principal_update_snapshot(principal_admin_ui_state, admin_id)
    _login(principal_admin_ui_client, issued)

    response = principal_admin_ui_client.post(
        f"/admin/principals/{admin_id}",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "display_name": "Must Not Change",
            "active": active,
            "platform_role": platform_role,
        },
        follow_redirects=False,
    )

    assert response.status_code == 409
    assert _principal_update_snapshot(principal_admin_ui_state, admin_id) == before


@pytest.mark.parametrize(
    ("csrf_token", "if_match", "expected_status"),
    ((None, '"rev-0"', 412), ("invalid-csrf", '"rev-1"', 403)),
)
def test_admin_ui_rejects_stale_etag_or_invalid_csrf_without_principal_side_effects(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
    csrf_token: str | None,
    if_match: str,
    expected_status: int,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    before = _principal_update_snapshot(principal_admin_ui_state)
    _login(principal_admin_ui_client, issued)

    response = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}",
        data={
            "csrf_token": csrf_token or issued.csrf_token,
            "if_match": if_match,
            "display_name": "Must Not Change",
            "active": "active",
            "platform_role": "",
        },
        follow_redirects=False,
    )

    assert response.status_code == expected_status
    assert _principal_update_snapshot(principal_admin_ui_state) == before


def test_admin_ui_discloses_new_service_token_only_in_direct_response(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    _login(principal_admin_ui_client, issued)

    response = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}/tokens",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "idempotency_key": "browser-token-issue-0001",
            "name": "browser-token",
            "current_admin_password": PASSWORD,
            "expires_in_seconds": "3600",
            "rotate": "0",
        },
    )
    token = response.text.split("bwst_", 1)[1].split("</code>", 1)[0]
    reload = principal_admin_ui_client.get(f"/admin/principals/{target_id}")

    assert response.status_code == 200
    assert "private, no-store" in response.headers["cache-control"]
    assert "Copy this value now" in response.text
    assert f"bwst_{token}" not in reload.text


class _TokenForms(BrowserForm):
    """Read each real POST form, including selected or first-option defaults."""

    def __init__(self, response):
        assert response.status_code == 200
        self.forms = []
        super().__init__(response.text)

    def handle_starttag(self, tag, attrs):
        if tag == "form":
            form = dict(attrs)
            self.action = form.get("action", "")
            self.selected = form.get("method") == "post" and "/tokens" in self.action
            self.values = {}
            self.choices = {}
        else:
            super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "select" and self.selected:
            self.choices[self.control[1]] = {value for value, _ in self.options}
        if tag == "form" and self.selected:
            self.forms.append((self.action, self.data(), self.choices))
        super().handle_endtag(tag)

    def choose(self, suffix, name, **edits):
        (selected,) = [
            form for form in self.forms
            if form[0].endswith(suffix) and form[1]["name"] == name
        ]
        path, data, choices = selected
        for key, value in edits.items():
            assert key in data
            if key in choices:
                assert value in choices[key]
            data[key] = value
        return path, data


def _rotation_page(client, state, *, audience="mcp", deadline=None):
    target_id = state["target_id"]
    with state["session_factory"]() as session, transaction(session):
        issue_service_token(session, principal_id=target_id, name="another")
        issue_service_token(
            session, principal_id=target_id, name="selected", audience=audience,
            expires_at=deadline, now=utc_now() - timedelta(days=2),
        )
    _login(client, state["admin_session"])
    return client.get(f"/admin/principals/{target_id}")


def _token_settings(state):
    with state["session_factory"]() as session:
        return session.execute(
            select(ServiceToken.audience, ServiceToken.expires_at, ServiceToken.rotated_at)
            .where(ServiceToken.principal_id == state["target_id"], ServiceToken.name == "selected")
        ).one()


def _visible_rows(response):
    return [
        " ".join(re.sub(r"<[^>]*>", " ", row).split())
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", response.text, re.DOTALL)
    ]


@pytest.mark.parametrize("audience", ("mcp", "api"))
def test_rendered_token_rotation_preserves_settings(
    principal_admin_ui_client, principal_admin_ui_state, audience
):
    client, state = principal_admin_ui_client, principal_admin_ui_state
    # Less than the minimum *new* lifetime, including nonzero fractional seconds.
    deadline = None
    if audience == "mcp":
        deadline = (utc_now() + timedelta(minutes=3)).replace(microsecond=912345)
    expiry = format_rfc3339_utc(deadline) or "No expiration"
    page = _rotation_page(client, state, audience=audience, deadline=deadline)
    forms = _TokenForms(page)
    path, settings = forms.choose("/tokens/preview", "selected")
    assert any(
        row.startswith("selected ") and f"{audience} {expiry}" in row
        for row in _visible_rows(page)
    )
    assert settings["audience"] == audience
    assert settings["expiry"] == "keep"
    assert settings["expires_at"] == ""
    assert "current_admin_password" not in settings
    _, creation = forms.choose("/tokens", "")
    assert creation["rotate"] == "0" and creation["audience"] == "api"

    preview = client.post(path, data=settings)
    confirm, data = _TokenForms(preview).choose("/tokens", "selected")
    assert f"Before {audience} {expiry}" in _visible_rows(preview)
    assert f"After {audience} {expiry}" in _visible_rows(preview)
    assert data["current_admin_password"] == ""
    assert data["rotate"] == "1"
    assert "Copy this value now" not in preview.text

    data["current_admin_password"] = PASSWORD
    response = client.post(confirm, data=data)
    assert response.status_code == 200
    assert "private, no-store" in response.headers["cache-control"]
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "Copy this value now" in response.text
    value = response.text.split("<pre><code>", 1)[1].split("</code>", 1)[0]
    assert value.startswith("bwst_")
    replay = client.post(confirm, data=data)
    assert replay.status_code == 200
    assert value not in replay.text
    assert value not in client.get(page.url).text

    stored_audience, stored_expiry, rotated_at = _token_settings(state)
    assert (stored_audience, stored_expiry) == (audience, deadline)
    assert rotated_at is not None
    with state["session_factory"]() as session:
        assert session.get(Principal, state["target_id"]).revision == 2
        other = session.scalar(select(ServiceToken).where(ServiceToken.name == "another"))
        assert other is not None and other.rotated_at is None


@pytest.mark.parametrize("expiry", ("none", "replace"))
def test_rendered_token_rotation_previews_changes_and_cancels(
    principal_admin_ui_client, principal_admin_ui_state, expiry
):
    client, state = principal_admin_ui_client, principal_admin_ui_state
    old = utc_now() + timedelta(days=1)
    new = (utc_now() + timedelta(days=2)).replace(microsecond=0) if expiry == "replace" else None
    page = _rotation_page(client, state, deadline=old)
    before = _principal_update_snapshot(state)
    path, settings = _TokenForms(page).choose(
        "/tokens/preview", "selected",
        audience="api", expiry=expiry, expires_at=new.isoformat() if new else "",
    )
    preview = client.post(path, data=settings)
    rows = _visible_rows(preview)
    assert f"Before mcp {format_rfc3339_utc(old)}" in rows
    assert f"After api {format_rfc3339_utc(new) or 'No expiration'}" in rows
    cancel = re.search(r'<a [^>]*href="([^"]+)"[^>]*>Cancel</a>', preview.text)
    assert cancel and client.get(cancel[1]).status_code == 200
    assert _principal_update_snapshot(state) == before
    assert _token_settings(state) == ("mcp", old, None)

    preview = client.post(path, data=settings)
    confirm, data = _TokenForms(preview).choose("/tokens", "selected")
    data["current_admin_password"] = PASSWORD
    assert client.post(confirm, data=data).status_code == 200
    assert _token_settings(state)[:2] == ("api", new)


def test_rendered_rotation_does_not_replace_an_expired_deadline_implicitly(
    principal_admin_ui_client, principal_admin_ui_state
):
    client, state = principal_admin_ui_client, principal_admin_ui_state
    deadline = utc_now() - timedelta(days=1)
    client.headers["accept-language"] = "de"
    page = _rotation_page(client, state, deadline=deadline)
    path, settings = _TokenForms(page).choose("/tokens/preview", "selected")
    denied = client.post(path, data=settings)
    assert denied.status_code == 422
    assert "Prüfe den Ablauf" in denied.text
    assert _token_settings(state) == ("mcp", deadline, None)


def test_rendered_token_rotation_retains_guards(
    principal_admin_ui_client, principal_admin_ui_state
):
    client, state = principal_admin_ui_client, principal_admin_ui_state
    deadline = utc_now() + timedelta(days=1)
    page = _rotation_page(client, state, deadline=deadline)
    path, settings = _TokenForms(page).choose("/tokens/preview", "selected")
    before = _principal_update_snapshot(state)
    for overrides, status in (
        ({"csrf_token": "invalid"}, 403),
        ({"if_match": '"rev-0"'}, 412),
        ({"expiry": "replace"}, 422),
        ({"expiry": "replace", "expires_at": utc_now().isoformat()}, 422),
        ({"expiry": "replace", "expires_at": (utc_now() + timedelta(days=366)).isoformat()}, 422),
        ({"expires_at": deadline.isoformat()}, 422),
    ):
        assert client.post(path, data=settings | overrides).status_code == status

    preview = client.post(path, data=settings)
    confirm, data = _TokenForms(preview).choose("/tokens", "selected")
    data["current_admin_password"] = PASSWORD
    for overrides, status in (
        ({"csrf_token": "invalid"}, 403),
        ({"current_admin_password": "wrong"}, 403),
        ({"if_match": '"rev-0"'}, 412),
        ({"expiry": "replace", "expires_at": utc_now().isoformat()}, 422),
    ):
        denied = client.post(confirm, data=data | overrides)
        assert denied.status_code == status
        assert "Copy this value now" not in denied.text

    ordinary = state["ordinary_session"]
    _login(client, ordinary)
    for action, fields in ((path, settings), (confirm, data)):
        denied = client.post(action, data=fields | {"csrf_token": ordinary.csrf_token})
        assert denied.status_code == 403
    assert _principal_update_snapshot(state) == before
    assert _token_settings(state) == ("mcp", deadline, None)


def test_admin_ui_rotation_without_audience_preserves_mcp_audience(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    sessions = principal_admin_ui_state["session_factory"]
    with sessions() as session:
        with transaction(session):
            issue_service_token(
                session,
                principal_id=target_id,
                name="browser-mcp-token",
                audience="mcp",
            )
    _login(principal_admin_ui_client, issued)

    response = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}/tokens",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "idempotency_key": "browser-mcp-token-rotate-0001",
            "name": "browser-mcp-token",
            "current_admin_password": PASSWORD,
            "rotate": "1",
        },
    )

    assert response.status_code == 200
    with sessions() as session:
        token = session.scalar(
            select(ServiceToken).where(
                ServiceToken.principal_id == target_id,
                ServiceToken.name == "browser-mcp-token",
            )
        )
        assert token is not None
        assert token.audience == "mcp"


@pytest.mark.parametrize(
    "expires_in_seconds",
    ("299", "31536001", "9" * 1000),
)
def test_admin_ui_rejects_token_expiry_outside_rest_contract_without_side_effects(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
    expires_in_seconds: str,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    sessions = principal_admin_ui_state["session_factory"]
    _login(principal_admin_ui_client, issued)

    response = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}/tokens",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "idempotency_key": "invalid-token-expiry-0001",
            "name": "must-not-exist",
            "current_admin_password": PASSWORD,
            "expires_in_seconds": expires_in_seconds,
            "rotate": "0",
        },
    )

    assert response.status_code == 422
    assert "bwst_" not in response.text
    with sessions() as session:
        assert session.scalar(
            select(ServiceToken).where(
                ServiceToken.principal_id == target_id,
                ServiceToken.name == "must-not-exist",
            )
        ) is None
        assert session.scalar(
            select(SecurityEvent).where(
                SecurityEvent.principal_id == target_id,
                SecurityEvent.event_type.in_(
                    ("service_token_issued", "service_token_rotated")
                ),
            )
        ) is None


def test_admin_ui_rejects_invalid_token_rotation_without_side_effects(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    before = _principal_update_snapshot(principal_admin_ui_state)
    _login(principal_admin_ui_client, issued)

    response = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}/tokens",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "idempotency_key": "invalid-token-rotation-0001",
            "name": "must-not-exist",
            "current_admin_password": PASSWORD,
            "rotate": "bogus",
        },
    )

    assert response.status_code == 422
    assert "bwst_" not in response.text
    assert _principal_update_snapshot(principal_admin_ui_state) == before


def test_admin_ui_requires_token_rotation_without_side_effects(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    before = _principal_update_snapshot(principal_admin_ui_state)
    _login(principal_admin_ui_client, issued)

    response = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}/tokens",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "idempotency_key": "missing-token-rotation-0001",
            "name": "must-not-exist",
            "current_admin_password": PASSWORD,
        },
    )

    assert response.status_code == 422
    assert "bwst_" not in response.text
    assert _principal_update_snapshot(principal_admin_ui_state) == before


def test_failed_admin_reauthentication_is_durably_audited(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    sessions = principal_admin_ui_state["session_factory"]
    _login(principal_admin_ui_client, issued)

    response = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}/tokens",
        headers={"X-Correlation-ID": "admin-reauth-failure"},
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "idempotency_key": "browser-token-denied-0001",
            "name": "denied-token",
            "current_admin_password": "definitely-not-the-password",
            "expires_in_seconds": "3600",
            "rotate": "0",
        },
    )

    assert response.status_code == 403
    with sessions() as session:
        event = session.scalar(
            select(SecurityEvent)
            .where(
                SecurityEvent.event_type == "platform_admin_reauthentication",
                SecurityEvent.outcome == "failure",
                SecurityEvent.request_id == "admin-reauth-failure",
            )
            .order_by(SecurityEvent.id.desc())
        )
        assert event is not None
        assert "password" not in event.details_json.casefold()


@pytest.mark.parametrize("operation", ("update", "revoke"))
def test_principal_side_grant_mutations_reject_cross_principal_tampering(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
    operation: str,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    ordinary_id = principal_admin_ui_state["ordinary_id"]
    grant_id = principal_admin_ui_state["ordinary_grant_id"]
    sessions = principal_admin_ui_state["session_factory"]
    _login(principal_admin_ui_client, issued)
    path = f"/admin/principals/{target_id}/grants/{grant_id}"
    data = {
        "csrf_token": issued.csrf_token,
        "object_id": "ui-admin-root",
        "if_match": '"rev-3"',
    }
    if operation == "update":
        data.update({"role": "viewer", "scope": "self"})
    else:
        path += "/revoke"

    response = principal_admin_ui_client.post(path, data=data)

    assert response.status_code == 404
    with sessions() as session:
        grant = session.get(ObjectGrant, grant_id)
        assert grant is not None
        assert grant.principal_id == ordinary_id
        assert grant.role == Role.OWNER


def test_admin_ui_labels_assignment_controls_and_announces_sensitive_feedback(
    principal_admin_ui_client: TestClient,
    principal_admin_ui_state,
) -> None:
    issued = principal_admin_ui_state["admin_session"]
    target_id = principal_admin_ui_state["target_id"]
    _login(principal_admin_ui_client, issued)
    create = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}/grants",
        data={
            "csrf_token": issued.csrf_token,
            "object_id": "ui-admin-root",
            "role": "viewer",
            "scope": "self",
            "if_match": '"rev-3"',
        },
        follow_redirects=False,
    )
    assert create.status_code == 303
    detail = principal_admin_ui_client.get(f"/admin/principals/{target_id}")
    assert '<label><span class="visually-hidden">Role</span><select name="role">' in detail.text
    assert '<label><span class="visually-hidden">Scope</span><select name="scope">' in detail.text

    denied = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}/tokens",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "idempotency_key": "accessible-denied-token-0001",
            "name": "denied",
            "current_admin_password": "wrong-password-value",
            "rotate": "0",
        },
    )
    assert denied.status_code == 403
    assert 'role="alert"' in denied.text

    success = principal_admin_ui_client.post(
        f"/admin/principals/{target_id}/tokens",
        data={
            "csrf_token": issued.csrf_token,
            "if_match": '"rev-1"',
            "idempotency_key": "accessible-issued-token-0001",
            "name": "accessible",
            "current_admin_password": PASSWORD,
            "rotate": "0",
        },
    )
    assert success.status_code == 200
    assert 'role="status"' in success.text
    assert 'aria-live="polite"' in success.text


def test_admin_password_reset_remains_separate(principal_admin_ui_client, principal_admin_ui_state):
    client, state = principal_admin_ui_client, principal_admin_ui_state
    admin = state["admin_session"]
    target = state["ordinary_session"]
    _login(client, admin)
    settings = client.get("/settings")
    assert 'href="/settings/password"' in settings.text
    assert 'href="/admin/principals"' in settings.text
    path = f"/admin/principals/{target.principal.id}"
    assert f'action="{path}/password"' in client.get(path).text
    new_password = secrets.token_urlsafe(24)
    reset = client.post(
        f"{path}/password",
        data={
            "csrf_token": admin.csrf_token,
            "if_match": revision_etag(target.principal.revision),
            "current_admin_password": PASSWORD,
            "new_password": new_password,
        },
        follow_redirects=False,
    )
    assert reset.status_code == 303
    assert reset.headers["location"] == path
    with state["session_factory"]() as session:
        assert session.get(BrowserSession, target.session_id).revoked_at is not None
        assert session.get(BrowserSession, admin.session_id).revoked_at is None
        credential = session.get(PasswordCredential, target.principal.id)
        assert verify_password(credential.password_hash, new_password)
