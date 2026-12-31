import json
import logging
import re
import secrets
from collections.abc import Generator
from html import unescape
from urllib.parse import quote_plus

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.config import Settings
from blockwart.db.session import transaction
from blockwart.main import create_app
from blockwart.models import (
    AuditEvent,
    BrowserSession,
    LoginChallenge,
    PasswordCredential,
    Principal,
    SecurityEvent,
)
from blockwart.services.identity import (
    authenticate_browser_session,
    create_human_principal,
    create_service_account,
    issue_browser_session,
    issue_service_token,
    verify_password,
)
from blockwart.ui.auth import (
    AUTH_CSRF_COOKIE_NAME,
    AUTH_SESSION_COOKIE_NAME,
    LOGIN_CHALLENGE_COOKIE_NAME,
)

PASSWORD = "correct horse battery staple"


@pytest.fixture
def identity_session_factory(alembic_session_factory):
    with alembic_session_factory() as session:
        with transaction(session):
            principal = create_human_principal(
                session,
                login="browser.user",
                display_name="Browser User",
                password=PASSWORD,
            )
    return alembic_session_factory, principal


@pytest.fixture
def identity_client(identity_session_factory) -> Generator[TestClient, None, None]:
    session_factory, _ = identity_session_factory
    app = create_app(settings=Settings())

    def override_get_session() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app, base_url="https://testserver") as client:
        yield client


def _hidden(response, name: str) -> str:
    match = re.search(
        rf'name="{re.escape(name)}" value="([^"]+)"',
        response.text,
    )
    assert match is not None
    return match.group(1)


def test_login_session_and_csrf_protected_logout(
    identity_client: TestClient,
    identity_session_factory,
) -> None:
    session_factory, principal = identity_session_factory
    login_page = identity_client.get("/auth")

    assert login_page.status_code == 200
    challenge = _hidden(login_page, "login_challenge")
    assert identity_client.cookies.get(LOGIN_CHALLENGE_COOKIE_NAME) == challenge
    assert "HttpOnly" in login_page.headers["set-cookie"]
    assert "SameSite=strict" in login_page.headers["set-cookie"]

    login = identity_client.post(
        "/auth/login",
        data={
            "login": "browser.user",
            "password": PASSWORD,
            "login_challenge": challenge,
        },
        follow_redirects=False,
    )

    assert login.status_code == 303
    assert login.headers["location"] == "/"
    assert PASSWORD not in login.text
    assert identity_client.cookies.get(AUTH_SESSION_COOKIE_NAME)
    assert identity_client.cookies.get(AUTH_CSRF_COOKIE_NAME)

    catalog = identity_client.get("/?create=1")
    settings = identity_client.get("/settings")
    assert catalog.status_code == 200
    assert 'role="dialog"' not in catalog.text
    assert "Add asset" not in catalog.text
    assert settings.status_code == 200
    assert 'href="/settings/schema"' in settings.text
    assert 'href="/admin/principals"' not in settings.text

    account = identity_client.get("/auth")
    assert account.status_code == 200
    assert "Browser User" in account.text
    assert principal.id in account.text
    assert 'class="language-switcher"' in account.text
    assert 'data-theme-value="dark"' in account.text
    assert 'data-theme-value="light"' in account.text
    csrf_token = _hidden(account, "csrf_token")

    rejected = identity_client.post(
        "/auth/logout",
        data={"csrf_token": "wrong-csrf-token"},
        follow_redirects=False,
    )
    assert rejected.status_code == 403
    assert identity_client.cookies.get(AUTH_SESSION_COOKIE_NAME)
    with session_factory() as session:
        denied = session.scalar(
            select(SecurityEvent)
            .where(SecurityEvent.event_type == "browser_logout_csrf")
            .order_by(SecurityEvent.id.desc())
        )
        assert denied is not None
        assert denied.outcome == "denied"

    logout = identity_client.post(
        "/auth/logout",
        data={"csrf_token": csrf_token},
        follow_redirects=False,
    )
    assert logout.status_code == 303
    assert AUTH_SESSION_COOKIE_NAME not in identity_client.cookies
    assert AUTH_CSRF_COOKIE_NAME not in identity_client.cookies

    with session_factory() as session:
        stored = session.scalar(
            select(BrowserSession).where(
                BrowserSession.principal_id == principal.id
            )
        )
        assert stored is not None
        assert stored.revoked_at is not None


@pytest.mark.parametrize("rejected", [False, True], ids=["initial", "failed-login"])
@pytest.mark.parametrize(
    ("initial", "target", "submit"), [("en", "de", "Anmelden"), ("de", "en", "Sign in")]
)
def test_sign_in_language_links_open_a_fresh_form(
    identity_client: TestClient, initial: str, target: str, submit: str, rejected: bool
) -> None:
    page = identity_client.get("/auth", params={"lang": initial})
    assert page.status_code == 200
    if rejected:
        page = identity_client.post(
            "/auth/login",
            data={
                "login": "missing.user",
                "password": PASSWORD,
                "login_challenge": _hidden(page, "login_challenge"),
            },
            follow_redirects=False,
        )
        assert page.status_code == 401

    assert f'<html lang="{initial}">' in page.text
    link = re.search(rf'<a\s+href="([^"]+)"[^>]*hreflang="{target}"', page.text)
    assert link is not None
    switched = identity_client.get(unescape(link.group(1)), follow_redirects=False)
    assert switched.status_code == 200
    assert switched.url.path == "/auth"
    assert f'<html lang="{target}">' in switched.text
    assert f'<button type="submit">{submit}</button>' in switched.text
    challenge = _hidden(switched, "login_challenge")
    assert challenge != _hidden(page, "login_challenge")
    assert challenge == identity_client.cookies[LOGIN_CHALLENGE_COOKIE_NAME]


def test_invalid_login_is_generic_and_security_event_persists(
    identity_client: TestClient,
    identity_session_factory,
) -> None:
    session_factory, _ = identity_session_factory
    page = identity_client.get("/auth")
    challenge = _hidden(page, "login_challenge")
    candidate = "definitely-not-the-password"

    response = identity_client.post(
        "/auth/login",
        headers={"X-Correlation-ID": "ui-login-correlation"},
        data={
            "login": "missing.user",
            "password": candidate,
            "login_challenge": challenge,
        },
        follow_redirects=False,
    )

    assert response.status_code == 401
    assert "login or password is invalid" in response.text.lower()
    assert "missing.user" not in response.text
    assert candidate not in response.text
    assert AUTH_SESSION_COOKIE_NAME not in identity_client.cookies
    with session_factory() as session:
        event = session.scalar(
            select(SecurityEvent)
            .where(SecurityEvent.event_type == "password_authentication")
            .order_by(SecurityEvent.id.desc())
        )
        assert event is not None
        assert event.outcome == "failure"
        assert event.request_id == "ui-login-correlation"
        assert candidate not in event.details_json
        assert "missing.user" not in event.details_json
    assert response.headers["X-Correlation-ID"] == "ui-login-correlation"


def test_login_csrf_is_one_time_and_required(
    identity_client: TestClient,
    identity_session_factory,
) -> None:
    session_factory, _ = identity_session_factory
    page = identity_client.get("/auth")
    challenge = _hidden(page, "login_challenge")

    rejected = identity_client.post(
        "/auth/login",
        data={
            "login": "browser.user",
            "password": PASSWORD,
            "login_challenge": f"{challenge}tampered",
        },
        follow_redirects=False,
    )

    assert rejected.status_code == 403
    assert AUTH_SESSION_COOKIE_NAME not in identity_client.cookies
    with session_factory() as session:
        event = session.scalar(
            select(SecurityEvent)
            .where(SecurityEvent.event_type == "login_csrf")
            .order_by(SecurityEvent.id.desc())
        )
        assert event is not None
        assert event.outcome == "denied"


def test_https_mode_marks_all_identity_cookies_secure(
    identity_session_factory,
) -> None:
    session_factory, _ = identity_session_factory
    app = create_app(settings=Settings())

    def override_get_session() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app, base_url="https://testserver") as client:
        page = client.get("/auth")
        challenge = _hidden(page, "login_challenge")
        login = client.post(
            "/auth/login",
            data={
                "login": "browser.user",
                "password": PASSWORD,
                "login_challenge": challenge,
            },
            follow_redirects=False,
        )
        csrf = client.cookies.get(AUTH_CSRF_COOKIE_NAME)
        assert csrf is not None
        logout = client.post(
            "/auth/logout",
            data={"csrf_token": csrf},
            follow_redirects=False,
        )

    assert login.status_code == 303
    assert all(
        "Secure" in header
        for header in login.headers.get_list("set-cookie")
    )
    assert logout.status_code == 303
    assert all(
        "Secure" in header
        for header in logout.headers.get_list("set-cookie")
    )


def test_login_throttle_is_generic_and_aggregates_denial_events(
    identity_session_factory,
) -> None:
    session_factory, _ = identity_session_factory
    app = create_app(
        settings=Settings(
            auth_login_source_attempt_limit=1,
            auth_login_account_attempt_limit=10,
            auth_login_global_attempt_limit=10,
        )
    )

    def override_get_session() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app, base_url="https://testserver") as client:
        page = client.get("/auth")
        challenge = _hidden(page, "login_challenge")
        first = client.post(
            "/auth/login",
            data={
                "login": "missing.first",
                "password": "invalid password candidate",
                "login_challenge": challenge,
            },
        )
        replacement = _hidden(first, "login_challenge")
        second = client.post(
            "/auth/login",
            data={
                "login": "missing.second",
                "password": "another invalid candidate",
                "login_challenge": replacement,
            },
        )
        third = client.post(
            "/auth/login",
            data={
                "login": "missing.third",
                "password": "third invalid candidate",
                "login_challenge": replacement,
            },
        )

    assert first.status_code == 401
    assert second.status_code == 429
    assert third.status_code == 429
    assert second.headers["retry-after"] == "60"
    assert 'name="login"' not in second.text
    combined = f"{second.text}\n{third.text}"
    assert "missing.second" not in combined
    assert "missing.third" not in combined
    with session_factory() as session:
        password_failures = session.scalars(
            select(SecurityEvent).where(
                SecurityEvent.event_type == "password_authentication"
            )
        ).all()
        throttled = session.scalars(
            select(SecurityEvent).where(
                SecurityEvent.event_type == "password_authentication_throttled"
            )
        ).all()
        assert len(password_failures) == 1
        assert len(throttled) == 1
        serialized = "\n".join(event.details_json for event in throttled)
        assert "missing.second" not in serialized
        assert "missing.third" not in serialized


def test_login_challenge_issuance_is_bounded_before_database_write(
    identity_session_factory,
) -> None:
    session_factory, _ = identity_session_factory
    app = create_app(
        settings=Settings(
            auth_login_source_challenge_limit=1,
            auth_login_global_challenge_limit=1,
        )
    )

    def override_get_session() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app, base_url="https://testserver") as client:
        first = client.get("/auth")
        second = client.get("/auth")

    assert first.status_code == 200
    assert second.status_code == 429
    assert 'name="login"' not in second.text
    with session_factory() as session:
        assert len(session.scalars(select(LoginChallenge)).all()) == 1


def _sign_in(client, password=PASSWORD):
    return client.post(
        "/auth/login",
        data={
            "login": "browser.user",
            "password": password,
            "login_challenge": _hidden(client.get("/auth"), "login_challenge"),
        },
        follow_redirects=False,
    )


def _assert_private_passwords(session_factory, caplog, responses, *passwords):
    outputs = [caplog.text]
    for response in responses:
        outputs.extend((str(response.request.url), str(response.headers), response.text))
        assert response.headers["cache-control"].endswith("no-store")
    with session_factory() as session:
        assert session.scalar(select(AuditEvent)) is None
        for event in session.scalars(select(SecurityEvent)):
            outputs.extend(str(getattr(event, col.name)) for col in SecurityEvent.__table__.columns)
    for password in passwords:
        for output in outputs:
            assert password not in output
            assert quote_plus(password) not in output


@pytest.mark.parametrize(
    ("locale", "title", "warning", "success"),
    [
        ("en", "Change password", "including this one", "Password changed."),
        ("de", "Passwort ändern", "auch diese", "Passwort geändert."),
    ],
)
def test_settings_change_only_own_password_and_end_all_sessions(
    identity_client, identity_session_factory, caplog, locale, title, warning, success
):
    caplog.set_level(logging.INFO)
    client = identity_client
    session_factory, principal = identity_session_factory
    other_password = secrets.token_urlsafe(24)
    new_password = secrets.token_urlsafe(24)
    with session_factory() as session, transaction(session):
        remembered = issue_browser_session(
            session, principal_id=principal.id, remember=True, ttl_seconds=86400
        )
        other = create_human_principal(
            session, login="other.user", display_name="Other", password=other_password
        )
        unrelated = issue_browser_session(session, principal_id=other.id, ttl_seconds=3600)

    assert _sign_in(client).status_code == 303
    current = client.cookies[AUTH_SESSION_COOKIE_NAME]
    settings = client.get(f"/settings?lang={locale}")
    assert 'href="/settings/password"' in settings.text
    assert 'href="/admin/principals"' not in settings.text
    form = client.get("/settings/password")
    assert title in form.text and warning in form.text
    assert form.text.count('class="language-switcher"') == 1
    assert 'method="post" action="/settings/password"' in form.text
    assert form.text.count('type="password"') == 2
    assert 'autocomplete="current-password"' in form.text
    assert 'autocomplete="new-password"' in form.text
    assert 'name="principal_id"' not in form.text
    assert 'name="login"' not in form.text

    changed = client.post(
        "/settings/password",
        data={
            "csrf_token": _hidden(form, "csrf_token"),
            "current_password": PASSWORD,
            "new_password": new_password,
            "principal_id": other.id,
            "login": other.login,
        },
        follow_redirects=False,
    )
    assert changed.status_code == 303
    assert AUTH_SESSION_COOKIE_NAME not in client.cookies
    assert AUTH_CSRF_COOKIE_NAME not in client.cookies
    page = client.get(changed.headers["location"])
    assert page.url.path == "/auth"
    assert success in page.text
    assert 'action="/auth/login"' in page.text
    with session_factory() as session:
        assert authenticate_browser_session(session, value=current) is None
        assert authenticate_browser_session(session, value=remembered.value) is None
        assert authenticate_browser_session(session, value=unrelated.value).id == other.id
        unrelated_hash = session.get(PasswordCredential, other.id).password_hash
        assert verify_password(unrelated_hash, other_password)
        assert session.get(Principal, principal.id).revision == principal.revision + 1
        assert session.get(Principal, other.id).revision == other.revision
        event = session.scalars(
            select(SecurityEvent).where(SecurityEvent.event_type == "password_credential_rotated")
        ).one()
        assert event.principal_id == principal.id
        assert event.channel == "ui" and event.outcome == "success"
        assert json.loads(event.details_json) == {"actor_principal_id": principal.id}
    assert _sign_in(client).status_code == 401
    assert _sign_in(client, new_password).status_code == 303
    _assert_private_passwords(
        session_factory, caplog, [settings, form, changed, page], PASSWORD, new_password
    )


@pytest.mark.parametrize(
    ("locale", "cancel", "incorrect", "short", "long", "invalid"),
    [
        ("en", "Cancel", "current password is incorrect", "at least 12", "too long", "Check the"),
        ("de", "Abbrechen", "aktuelle Passwort ist falsch", "mindestens 12", "zu lang", "Prüfe"),
    ],
)
def test_cancel_and_reject_password_change_without_disclosure(
    identity_client, identity_session_factory, caplog,
    locale, cancel, incorrect, short, long, invalid,
):
    caplog.set_level(logging.INFO)
    client = identity_client
    session_factory, principal = identity_session_factory
    assert _sign_in(client).status_code == 303
    session_cookie = client.cookies[AUTH_SESSION_COOKIE_NAME]
    form = client.get(f"/settings/password?lang={locale}")
    link = re.search(rf'<a [^>]*href="([^"]+)">{cancel}</a>', form.text)
    assert link and link[1] == "/settings"
    assert client.get(link[1]).status_code == 200
    csrf = _hidden(form, "csrf_token")
    candidate = secrets.token_urlsafe(24)
    wrong = secrets.token_urlsafe(24)
    tiny = secrets.token_urlsafe(6)
    too_many_bytes = "ü" * 513
    too_many_chars = "x" * 1025
    for changes, status, message in (
        ({"csrf_token": "invalid"}, 403, None),
        ({"current_password": wrong}, 403, incorrect),
        ({"new_password": tiny}, 422, short),
        ({"new_password": too_many_bytes}, 422, long),
        ({"current_password": too_many_chars}, 422, invalid),
        ({"new_password": too_many_chars}, 422, invalid),
    ):
        data = {"csrf_token": csrf, "current_password": PASSWORD, "new_password": candidate}
        data.update(changes)
        rejected = client.post("/settings/password", data=data, follow_redirects=False)
        assert rejected.status_code == status
        if message:
            assert rejected.text.count('class="language-switcher"') == 1
            alert = re.search(r'role="alert">([^<]+)</div>', rejected.text)
            assert alert and message in alert[1]
        _assert_private_passwords(
            session_factory, caplog, [rejected], data["current_password"], data["new_password"]
        )
    assert client.cookies[AUTH_SESSION_COOKIE_NAME] == session_cookie
    assert client.cookies[AUTH_CSRF_COOKIE_NAME] == csrf
    with session_factory() as session:
        assert authenticate_browser_session(session, value=session_cookie).id == principal.id
        assert session.get(Principal, principal.id).revision == principal.revision
        stored_hash = session.get(PasswordCredential, principal.id).password_hash
        assert verify_password(stored_hash, PASSWORD)
        events = session.scalars(select(SecurityEvent)).all()
        assert any(
            e.event_type == "password_authentication" and e.outcome == "failure" for e in events
        )
        assert not any(e.event_type == "password_credential_rotated" for e in events)


def test_invalid_form_has_only_public_navigation(identity_client):
    client = identity_client
    assert _sign_in(client).status_code == 303
    csrf = _hidden(client.get("/settings/password"), "csrf_token")
    rejected = client.post(
        "/settings/password?next=untrusted-destination",
        data={"csrf_token": csrf, "current_password": "discard-this-input"},
        follow_redirects=False,
    )
    assert rejected.status_code == 422
    assert 'role="alert"' in rejected.text and 'content="no-referrer"' in rejected.text
    for private in (csrf, "untrusted-destination", "discard-this-input", "/settings/password"):
        assert private not in rejected.text
    assert 'class="explorer-topbar"' not in rejected.text
    assert 'href="/?lang=de"' in rejected.text and 'href="/?lang=en"' in rejected.text


def test_password_settings_require_local_human_browser_session(
    identity_client, identity_session_factory
):
    client = identity_client
    session_factory, principal = identity_session_factory
    with session_factory() as session, transaction(session):
        service = create_service_account(session, login="service.user", display_name="Service")
        token = issue_service_token(session, principal_id=service.id, name="synthetic")
    form = {"current_password": PASSWORD, "new_password": secrets.token_urlsafe(24)}
    for headers in ({}, {"Authorization": f"Bearer {token.value}"}):
        for response in (
            client.get("/settings", headers=headers, follow_redirects=False),
            client.get("/settings/password", headers=headers, follow_redirects=False),
            client.post("/settings/password", headers=headers, data=form, follow_redirects=False),
        ):
            assert response.status_code == 303
            assert response.headers["location"] == "/auth"
    assert _sign_in(client).status_code == 303
    with session_factory() as session, transaction(session):
        session.delete(session.get(PasswordCredential, principal.id))
    assert "/settings/password" not in client.get("/settings").text
    assert client.get("/settings/password").status_code == 403
    form["csrf_token"] = client.cookies[AUTH_CSRF_COOKIE_NAME]
    assert client.post("/settings/password", data=form).status_code == 403
    with session_factory() as session:
        assert session.get(PasswordCredential, principal.id) is None


def test_password_change_shares_sign_in_attempt_limits(identity_client, identity_session_factory):
    client = identity_client
    session_factory, principal = identity_session_factory
    assert _sign_in(client).status_code == 303
    form = {
        "csrf_token": client.cookies[AUTH_CSRF_COOKIE_NAME],
        "current_password": secrets.token_urlsafe(24),
        "new_password": secrets.token_urlsafe(24),
    }
    settings = client.app.state.settings
    for _ in range(settings.auth_login_account_attempt_limit - 1):
        assert client.post("/settings/password", data=form).status_code == 403
    form["current_password"] = PASSWORD
    for _ in range(2):
        denied = client.post("/settings/password", data=form, follow_redirects=False)
        assert denied.status_code == 429
        assert denied.headers["retry-after"] == str(settings.auth_login_rate_window_seconds)
    with session_factory() as session:
        assert session.get(Principal, principal.id).revision == principal.revision
        event = session.scalars(
            select(SecurityEvent).where(
                SecurityEvent.event_type == "password_authentication_throttled"
            )
        ).one()
        assert event.outcome == "denied"
