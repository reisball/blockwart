"""The right-hand inspector must not expand the authorization surface."""

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401
from test_reference_content_ui_315 import (
    HISTORICAL_LOCATOR,
    LOCATOR,
    REFERENCE_ID,
    reference_browser,  # noqa: F401
)

from blockwart.domain.auth import Role


def test_inspector_keeps_details_and_edit_separate(root_client, root_state):  # noqa: F811
    _login(root_client, root_state["owner_session"])
    url = "/objects/existing-object?inspector=1"
    panel = root_client.get(url)
    assert panel.status_code == 200
    assert "no-store" in panel.headers["cache-control"]
    assert 'data-inspected="host:existing-object"' in panel.text
    assert 'data-edit-href="' in panel.text
    assert "BLOCKWART_EXPLORER_ASSETS" not in panel.text
    assert "<form" not in panel.text
    editor = root_client.get(url + "&edit=overview")
    assert editor.status_code == 200
    assert editor.text.count("<form") == 1
    assert 'name="csrf_token"' in editor.text
    assert 'name="if_match"' in editor.text
    assert 'name="primary_name"' in editor.text
    assert 'name="summary"' in editor.text
    assert 'name="health"' in editor.text
    assert "inspector=1" not in editor.text
    assert 'action="/objects/existing-object?' in editor.text


def test_inspector_hidden_and_missing_are_indistinguishable(root_client, root_state):  # noqa: F811
    _login(root_client, root_state["admin_session"])
    responses = [
        root_client.get(f"/objects/{key}?inspector=1&edit=overview")
        for key in ["existing-object", "absent"]
    ]
    assert [response.status_code for response in responses] == [404, 404]
    assert responses[0].text == responses[1].text

@pytest.mark.parametrize("role", [Role.DISCOVERER, Role.VIEWER, Role.EDITOR, Role.OWNER])
def test_reference_selection_never_renders_reference_content(reference_browser, role):  # noqa: F811
    client, _, _ = reference_browser(role)
    response = client.get(f"/objects/{REFERENCE_ID}?inspector=1&edit=overview")
    assert response.status_code == 200
    assert LOCATOR not in response.text and HISTORICAL_LOCATOR not in response.text
    assert 'name="reference_json"' not in response.text
    if role in (Role.EDITOR, Role.OWNER):
        assert 'name="data_json"' in response.text
        assert '<option value="credential_reference"' in response.text
        assert '<option value="service"' not in response.text
    else:
        assert "<form" not in response.text
