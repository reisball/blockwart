"""Equipment network and credential metadata editors use the saved object revision."""

# ruff: noqa: F811 -- imported pytest fixtures
import re

import pytest
from catalog_root_support import _asset, _login, root_client, root_state  # noqa: F401
from pydantic import ValidationError
from test_ui_editor_roundtrip import EditorForm
from test_ui_form_retries import OBJECT, _save, _stored, editor  # noqa: F401

from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.interfaces import CANONICAL_EXPOSURES
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.catalog import upsert_object

NETWORK = OBJECT + "/network"
ACCESS = OBJECT + "/access"
DEVICE = {"device": {"category": "sensor", "model": "Sample sensor"}}
SWITCH = {"network": {"category": "switch", "model": "Example 24"}}
WEB = {"id": "console", "type": "Web", "url": "https://console.example"}
ADDITION = "credential_reference:new-pointer"
HIDDEN = "credential_reference:hidden-pointer"
EXISTING = "credential_reference:old-pointer"
LOCATOR = "synthetic-location-777"


def test_device_network_editor_accepts_addresses_and_endpoints_from_inspector(editor):
    client, state, _ = editor
    _save(state, "device", DEVICE)
    panel = OBJECT + "?inspector=1&lang=de"
    preview = client.get(panel)
    assert 'data-section-edit="network"' in preview.text
    page = client.get(panel + "&edit=network")
    form = EditorForm(page, NETWORK)
    assert form.values["address_ip"] == form.values["endpoint_exposure"] == [""]
    assert "Öffentlich" in page.text and "Nur lokaler Host" in page.text
    assert (
        'name="endpoint_exposure"' in page.text.split('data-row-template="network-endpoints"', 1)[1]
    )
    failed = form.submit(
        client,
        422,
        address_ip="invalid",
        address_interface="eth0",
        address_scope="lab",
        endpoint_type="Web",
        endpoint_url="https://sensor.example",
        endpoint_exposure="public",
    )
    retry = EditorForm(failed, NETWORK)
    assert retry.values["endpoint_exposure"] == ["public"]
    assert retry.values["if_match"] == form.values["if_match"]
    assert retry.values["address_interface"] == ["eth0"]
    assert _stored(state).revision == 1
    retry.submit(client, address_ip="2001:db8::8")
    stored = _stored(state)
    assert DEVICE.items() <= stored.data.items()
    assert stored.data["network"]["addresses"] == [
        {"ip": "2001:db8::8", "interface": "eth0", "scope": "lab"}
    ]
    assert stored.data["endpoints"] == [
        {"type": "Web", "url": "https://sensor.example", "exposure": "public"}
    ]
    assert "Öffentlich" in client.get(panel).text
    assert "Public" in client.get(OBJECT + "?lang=en").text
    retry.submit(client, 412, address_ip="192.0.2.90")
    assert _stored(state) == stored


def test_device_network_uses_canonical_address_validation():
    with pytest.raises(ValidationError, match=r"network\.addresses\[0\]\.ip"):
        _asset(
            "sensor",
            kind="device",
            data={"schema_version": 1, **DEVICE, "network": {"addresses": [{"ip": "invalid"}]}},
        )


@pytest.mark.parametrize("kind", ["device", "network", "host", "system", "service"])
def test_endpoint_exposure_preserves_sparse_rows_aliases_and_omitted_columns(editor, kind):
    client, state, _ = editor
    fields = {"device": DEVICE, "network": SWITCH}.get(kind, {})
    # Whitespace is ignored for binding, but an exposure edit must not rewrite the alias.
    method = {"type": "admin_web", "endpoint_id": "console", "endpoint": WEB["url"] + " "}
    other = {"type": "SSH", "host": "ssh.example", "port": 22, "protocol": "ssh"}
    _save(
        state,
        kind,
        {
            **fields,
            "endpoints": [{**WEB, "exposure": "lan"}, other],
            "access_methods": [method],
        },
    )
    path = OBJECT + "?edit=network"
    page = client.get(path)
    form = EditorForm(page, NETWORK)
    assert form.values["endpoint_exposure"] == ["lan", ""]
    select = page.text.split('name="endpoint_exposure"', 1)[1].split("</select>", 1)[0]
    assert set(re.findall(r'<option value="([^"]+)"', select)) == CANONICAL_EXPOSURES
    for invalid in (["bad-choice", ""], ["public"]):
        rejected = form.submit(client, 422, endpoint_exposure=invalid)
        assert "bad-choice" not in rejected.text
        assert _stored(state).revision == 1
    form.submit(client, endpoint_exposure=["vpn", ""])
    saved = _stored(state).data
    assert saved["endpoints"] == [{**WEB, "exposure": "vpn"}, other]
    assert saved["access_methods"] == [method]
    assert fields.items() <= saved.items()
    legacy = EditorForm(client.get(path), NETWORK)
    legacy.values.pop("endpoint_exposure")
    legacy.submit(client, endpoint_port=["", "2222"])
    assert _stored(state).data["endpoints"] == [{**WEB, "exposure": "vpn"}, {**other, "port": 2222}]
    EditorForm(client.get(path), NETWORK).submit(client, endpoint_exposure=["", "unknown"])
    assert _stored(state).data["endpoints"] == [WEB, {**other, "port": 2222, "exposure": "unknown"}]


@pytest.fixture
def switch(editor):
    client, state, _ = editor
    with state["session_factory"]() as session, session.begin():
        for key in ("old", "new", "hidden", "stub"):
            upsert_object(
                session,
                _asset(
                    f"{key}-pointer",
                    kind="credential_reference",
                    label=f"Pointer {key}",
                    data={
                        "schema_version": 1,
                        "provider": "external",
                        "reference": {
                            "path": LOCATOR,
                        },
                    },
                ),
            )
    method = {
        "type": "admin_web",
        "endpoint_id": "console",
        "notes": "Keep this",
        "credential_references": [HIDDEN, EXISTING],
    }
    _save(state, "network", {**SWITCH, "endpoints": [WEB], "access_methods": [method]})
    with state["session_factory"]() as session, session.begin():
        grants = {
            key: create_object_grant(
                session,
                principal_id=state["human_admin_id"],
                object_id=key,
                role=role,
                scope=GrantScope.SELF,
            ).id
            for key, role in (
                ("sample", Role.EDITOR),
                ("new-pointer", Role.VIEWER),
                ("old-pointer", Role.VIEWER),
                ("stub-pointer", Role.DISCOVERER),
            )
        }
    _login(client, state["admin_session"])
    return client, state, grants, method


def test_switch_editor_appends_only_readable_metadata_and_preserves_omitted_links(switch):
    client, state, _, method = switch
    page = client.get(OBJECT + "?edit=access&lang=de")
    assert "Bestehende Zugangsdatenreferenz verknüpfen" in page.text
    assert "hidden-pointer" not in page.text and LOCATOR not in page.text
    picker = page.text.split('name="method_credential_reference"', 1)[1].split("</select>", 1)[0]
    assert ADDITION in picker and "Pointer new" in picker
    assert "stub-pointer" not in picker and EXISTING not in picker
    assert "Pointer old" in page.text
    form = EditorForm(page, ACCESS)
    rejected = form.submit(client, 422, method_type="", method_credential_reference=ADDITION)
    retry = EditorForm(rejected, ACCESS)
    assert retry.values["method_credential_reference"] == [ADDITION]
    assert retry.values["if_match"] == form.values["if_match"]
    assert "Pointer old" in rejected.text and "hidden-pointer" not in rejected.text
    assert _stored(state).data["access_methods"] == [method]
    retry.submit(client, method_type="admin_web")
    saved = _stored(state)
    expected = {**method, "credential_references": [HIDDEN, EXISTING, ADDITION]}
    assert saved.data["access_methods"] == [expected]
    assert saved.data["network"] == SWITCH["network"]
    retry.submit(client, 412, method_type="admin_web")
    assert _stored(state) == saved
    shown = client.get(OBJECT).text
    assert "/objects/new-pointer?" in shown and "/objects/old-pointer?" in shown
    assert LOCATOR not in shown and "hidden-pointer" not in shown
    assert LOCATOR not in client.get("/objects/new-pointer").text
    legacy = EditorForm(client.get(OBJECT + "?edit=access"), ACCESS)
    legacy.values.pop("method_credential_reference")
    legacy.submit(client, method_auth_mode="key")
    assert _stored(state).data["access_methods"] == [{**expected, "auth_mode": "key"}]


def test_forged_and_revoked_switch_targets_reject_without_revealing_or_replacing(switch):
    client, state, grants, _ = switch
    page = client.get(OBJECT + "?edit=access&lang=en")
    form = EditorForm(page, ACCESS)
    before = _stored(state)
    with state["session_factory"]() as session, session.begin():
        assert revoke_object_grant(session, grant_id=grants["new-pointer"])
    for value in (
        ADDITION,
        HIDDEN,
        "credential_reference:stub-pointer",
        "credential_reference:missing-pointer",
        "network:sample",
        "unlisted",
    ):
        failed = form.submit(
            client, 422, method_credential_reference=value, method_auth_mode="draft"
        )
        assert "Choose a readable credential reference." in failed.text
        assert "hidden-pointer" not in failed.text and "new-pointer" not in failed.text
        assert LOCATOR not in failed.text
        assert EditorForm(failed, ACCESS).values["method_auth_mode"] == ["draft"]
        assert _stored(state) == before


def test_access_picker_requires_source_write_even_with_readable_target(switch):
    client, state, grants, _ = switch
    with state["session_factory"]() as session, session.begin():
        assert revoke_object_grant(session, grant_id=grants["sample"])
        create_object_grant(
            session,
            principal_id=state["human_admin_id"],
            object_id="sample",
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
    before = _stored(state)
    page = client.get(OBJECT + "?edit=access")
    assert 'name="method_credential_reference"' not in page.text
    assert "Pointer old" in page.text and "hidden-pointer" not in page.text
    result = client.post(
        ACCESS,
        data={
            "csrf_token": state["admin_session"].csrf_token,
            "if_match": page.headers["etag"],
            "method_index": "0",
            "method_ref": "network:sample",
            "method_type": "admin_web",
            "method_endpoint": WEB["url"],
            "method_credential_reference": ADDITION,
        },
    )
    assert result.status_code == 403
    assert _stored(state) == before


def test_new_method_picker_binds_to_the_intended_row_and_rejects_partial_columns(switch):
    client, state, _, method = switch
    page = client.get(OBJECT + "?edit=access")
    form = EditorForm(page, ACCESS)
    template = re.search(
        r'<template data-row-template="access-methods">(.*?)</template>', page.text, re.S
    )[1]
    form.feed("<form action='" + ACCESS + "'>" + template + "</form>")
    assert form.values["method_index"] == ["0", "1"]
    assert form.values["method_credential_reference"] == ["", ""]
    values = {
        "method_type": ["admin_web", "ssh"],
        "method_endpoint": [
            WEB["url"],
            "ssh://switch.example",
        ],
    }
    form.submit(client, 422, **values, method_credential_reference=ADDITION)
    assert _stored(state).data["access_methods"] == [method]
    form.submit(client, **values, method_credential_reference=["", ADDITION])
    assert _stored(state).data["access_methods"] == [
        method,
        {"type": "ssh", "endpoint": "ssh://switch.example", "credential_references": [ADDITION]},
    ]
