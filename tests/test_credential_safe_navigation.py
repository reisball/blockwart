"""Safe result links return to the same filtered catalog without replaying a POST."""

import json
import re
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest
from safe_ui_support import fake_safe, seed_safe
from test_reference_content_ui_315 import (  # noqa: F401
    REFERENCE_ID,
    reference_browser,
    root_client,
    root_state,
)
from test_reference_navigation import _href, _reference_detail

from blockwart.domain.auth import Role

DETAIL = f"/objects/{REFERENCE_ID}"
VALUE = "synthetic-safe-value-489"


@pytest.fixture
def safe_browser(reference_browser, monkeypatch):  # noqa: F811
    client, browser, factory = reference_browser(Role.OWNER)
    with factory.begin() as session:
        seed_safe(session, REFERENCE_ID)
    state = client.app.state
    monkeypatch.setattr(
        state, "settings", state.settings.model_copy(
            update={"safe_url": "https://example.invalid", "safe_auth_file": "/synthetic-489"}
        ),
    )
    calls = fake_safe(monkeypatch, [{"deleted": False, "fields": {"token": VALUE}}])
    return client, browser.csrf_token, calls


def _actions(page):
    forms = re.findall(r'<form [^>]*action="([^"]+)"[^>]*>(.*?)</form>', page.text, re.S)
    return {
        button[1]: unescape(target)
        for target, body in forms
        if (button := re.search(r'name="action" value="([^"]+)"', body))
    }


@pytest.mark.parametrize("action,fields,status,methods", [
    ("read", {}, 200, ["GET"]),
    ("history", {}, 200, ["GET"]),
    ("write", {"cas": 1, "fields_json": json.dumps({"token": VALUE})}, 200, ["POST"]),
    ("restore", {"cas": 1, "version": 1}, 200, ["GET", "POST"]),
    ("delete", {"cas": 1}, 200, ["POST"]),
    ("read", {"version": 2}, 404, ["GET"]),
    ("write", {"cas": 1, "fields_json": VALUE}, 422, []),
])
def test_safe_returns_to_filtered_catalog(safe_browser, action, fields, status, methods):
    client, csrf, calls = safe_browser
    params = {"view": "catalog", "q": "Safe entry", "kind": "credential_reference"}
    catalog = client.get("/", params=params)
    token = "State_Reference_12345"  # Normally appended by the explorer on click.
    detail = _reference_detail(client, catalog, REFERENCE_ID) + f"&return_state={token}"
    page = client.get(detail + "&next=ignored")
    target = _actions(page)[action]
    assert not calls and VALUE not in page.text

    result = client.post(target, data={"csrf_token": csrf, "action": action, **fields})
    assert result.status_code == status
    assert (VALUE in result.text) == (action == "read" and status == 200)
    assert "no-store" in result.headers["Cache-Control"]
    back = _href(result, DETAIL)
    assert (target, back) == (detail.replace(DETAIL, DETAIL + "/safe"), detail + "#credential-safe")

    returned = client.get(back)
    header = unescape(returned.text.split("</header>", 1)[0])
    link = re.search(r'href="([^"]+)"\s+data-detail-back', unescape(returned.text))[1]
    assert f'aria-current="page" href="{link}"' in header
    assert parse_qs(urlsplit(link).query) == {
        **{key: [value] for key, value in params.items()}, "restore": [token],
    }
    restored = client.get(link)
    assert [obj.id for obj in restored.context["objects"]] == [REFERENCE_ID]
    assert VALUE not in returned.text and VALUE not in restored.text
    assert [method for method, _ in calls] == methods


def test_safe_direct_links_remain_bare(safe_browser):
    client, csrf, calls = safe_browser
    actions = _actions(client.get(DETAIL))
    assert set(actions) == {"read", "history", "write", "restore", "delete"}
    assert set(actions.values()) == {DETAIL + "/safe"}
    result = client.post(actions["history"], data={"action": "history", "csrf_token": csrf})
    assert _href(result, DETAIL) == DETAIL + "#credential-safe"
    assert [method for method, _ in calls] == ["GET"]
