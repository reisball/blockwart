"""Account-card presentation with the real renderer and no database or session."""

import pytest
from fastapi import Request

from blockwart.ui.auth import _auth_response, router
from blockwart.ui.i18n import translation_context


@pytest.mark.parametrize("locale", ["de", "en"])
def test_account_card_keeps_password_manager_fields_and_accessible_language_names(locale):
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/auth",
            "headers": [],
            "query_string": f"lang={locale}".encode(),
            "router": router,
        }
    )
    translate = translation_context(request)["t"]
    page = _auth_response(request, login_challenge="test").body.decode()

    assert f"<h1>{translate('auth.login_title')}</h1>" in page
    assert 'autocomplete="username"' in page and 'autocomplete="current-password"' in page
    assert page.count("autofocus") == 1
    assert 'aria-label="Deutsch"' in page and 'aria-label="English"' in page
    assert 'role="alert"' not in page and 'role="status"' not in page


@pytest.mark.parametrize(
    ("message", "role", "challenge"),
    [
        ("auth.login_failed", "alert", "test"),
        ("auth.csrf_failed", "alert", "test"),
        ("auth.rate_limited", "alert", None),
        ("settings.password.changed", "status", "test"),
    ],
)
def test_account_card_does_not_skip_messages_or_offer_unavailable_forms(message, role, challenge):
    request = Request(
        {
            "type": "http",
            "method": "GET" if role == "status" else "POST",
            "path": "/auth" if role == "status" else "/auth/login",
            "headers": [],
            "query_string": b"notice=password-changed" if role == "status" else b"",
            "router": router,
        }
    )
    text = translation_context(request)["t"](message)
    page = _auth_response(
        request, login_challenge=challenge, error=text if role == "alert" else None
    ).body.decode()

    assert f'role="{role}">{text}<' in page
    assert "autofocus" not in page
    assert ('action="/auth/login"' in page) is bool(challenge)
    assert 'href="/auth/login' not in page
