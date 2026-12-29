"""Round-trip the rendered network and service information forms through PostgreSQL."""

import json
import re
from html import unescape

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401

from blockwart.db.session import transaction
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import upsert_object
from blockwart.services.markdown_import import _addresses_from_cell


@pytest.fixture
def editor(root_client, root_state):  # noqa: F811
    _login(root_client, root_state["owner_session"])
    return root_client, root_state["session_factory"]


def _seed(editor, kind, **fields):
    _, sessions = editor
    with sessions() as session, transaction(session):
        upsert_object(
            session,
            CatalogObjectIn(
                id="sample", kind=kind, label="Example", data={"schema_version": 1, **fields}
            ),
        )


def _submit(editor, section="network", *, status=303, **changes):
    client, sessions = editor
    page = client.get(f"/objects/sample?edit={section}")
    assert page.status_code == 200
    marker = "endpoint_type" if section == "network" else "service_sources"
    form = next(
        form
        for form in re.findall(r"<form\b.*?</form>", page.text, re.S)
        if f'name="{marker}"' in form
    )
    action = unescape(re.search(r'action="([^"]+)"', form)[1])
    # Cloned add-row controls are not successful controls until inserted.
    form = re.sub(r"<template\b.*?</template>", "", form, flags=re.S)
    values = {}
    for key, value in re.findall(r'<input [^>]*name="([^"]+)" value="([^"]*)"', form):
        values.setdefault(key, []).append(unescape(value))
    for key, value in re.findall(r'<textarea name="([^"]+)"[^>]*>(.*?)</textarea>', form, re.S):
        values[key] = [unescape(value)]
    for options in re.findall(r'<select name="endpoint_type"[^>]*>(.*?)</select>', form, re.S):
        assert all(f'value="{kind}"' in options for kind in ("Web", "SSH"))
        selected = re.search(r'<option value="([^"]*)" selected', options)
        values.setdefault("endpoint_type", []).append(unescape(selected[1]) if selected else "")
    assert changes.keys() <= values.keys()
    assert values["if_match"] and values["csrf_token"]
    response = client.post(action, data={**values, **changes}, follow_redirects=False)
    assert response.status_code == status
    with sessions() as session:
        return json.loads(session.get(CatalogObject, "sample").data_json)


def test_ip_edit_keeps_supported_endpoint_types(editor):
    endpoints = [
        {
            "id": "db",
            "type": "Database",
            "host": "db.example",
            "port": 5432,
            "protocol": "postgres",
        },
        {"id": "files", "type": "SMB", "host": "fs.example", "port": 445, "protocol": "smb"},
        {"id": "rpc", "type": "x-grpc", "host": "rpc.example", "port": 9000, "protocol": "grpc"},
    ]
    _seed(editor, "host", network={"addresses": [{"ip": "192.0.2.10"}]}, endpoints=endpoints)
    stored = _submit(editor, address_ip="192.0.2.20")
    assert stored["network"]["addresses"] == [{"ip": "192.0.2.20"}]
    assert stored["endpoints"] == endpoints


def test_unchanged_database_url_keeps_explicit_protocol(editor):
    endpoint = {
        "type": "Database",
        "url": "tcp://db.example:5432",
        "id": "listener",
        "host": "db.example",
        "port": 5432,
        "protocol": "postgres",
    }
    _seed(editor, "host", network={"addresses": [{"ip": "192.0.2.10"}]}, endpoints=[endpoint])
    edited = _submit(editor, address_ip="192.0.2.20")
    assert edited["endpoints"] == [endpoint]


def test_endpoint_choices_allow_web_and_ssh_but_require_a_valid_type(editor):
    _seed(editor, "host")
    for capability in ("", "SMTP"):
        stored = _submit(editor, status=422, endpoint_type=capability, endpoint_url="app.example")
        assert not stored.get("endpoints")
    for capability in ("Web", "SSH"):
        stored = _submit(editor, endpoint_type=capability, endpoint_url="app.example")
        assert stored["endpoints"][0]["type"] == capability


def test_first_service_endpoint_makes_interface_available(editor):
    _seed(editor, "service", interface={"state": "incomplete", "note": "keep"})
    added = _submit(editor, endpoint_type="Web", endpoint_url="https://app.example")
    assert added["interface"] == {"state": "available", "note": "keep"}
    assert added["endpoints"] == [{"type": "Web", "url": "https://app.example"}]


@pytest.mark.parametrize(
    ("legacy", "expected"), [({}, "incomplete"), ({"endpoint_required": False}, "not_applicable")]
)
def test_last_service_endpoint_removal_uses_interface_classification(editor, legacy, expected):
    _seed(
        editor,
        "service",
        interface={"state": "available", "note": "keep"},
        service_interface=legacy,
        endpoints=[{"type": "Web", "url": "https://app.example"}],
    )
    removed = _submit(editor, endpoint_type="", endpoint_url="", endpoint_port="")
    assert removed["interface"]["state"] == expected
    assert removed["interface"]["note"] == "keep"
    assert not removed["endpoints"]


def test_service_endpoint_removal_still_rejects_a_bound_method(editor):
    endpoint = {"id": "console", "type": "Web", "url": "https://app.example"}
    _seed(
        editor,
        "service",
        interface={"state": "available"},
        endpoints=[endpoint],
        access_methods=[{"type": "admin_web", "endpoint_id": "console"}],
    )
    stored = _submit(editor, status=422, endpoint_type="", endpoint_url="", endpoint_port="")
    assert stored["endpoints"] == [endpoint]
    assert stored["interface"] == {"state": "available"}


def test_explicit_internal_classification_survives_unrelated_edits(editor):
    interface = {"state": "not_applicable", "reason": "Background worker"}
    _seed(editor, "service", interface=interface)
    edited = _submit(editor, "service-information", service_running_version="2")
    assert edited["interface"] == interface
    assert _submit(editor)["interface"] == interface


def test_network_edits_preserve_imported_subnet_separately_from_scope(editor):
    (imported,) = _addresses_from_cell("192.0.2.10")
    assert imported["network"] == "192.0.2.0/24" and imported["scope"] == "lan"
    other = {"ip": "198.51.100.10", "interface": "eth0", "scope": "wan"}
    _seed(
        editor,
        "host",
        network={"addresses": [imported, other]},
        endpoints=[{"type": "Web", "url": "https://app.example"}],
    )
    edited = _submit(editor, endpoint_url="https://other.example")
    assert edited["endpoints"][0]["url"] == "https://other.example"
    assert edited["network"]["addresses"] == [imported, other]
    edited = _submit(editor, address_interface=["", "eth1"])
    assert edited["network"]["addresses"] == [imported, dict(other, interface="eth1")]


def test_network_fallback_is_not_copied_into_scope(editor):
    row = {"ip": "192.0.2.10", "network": "192.0.2.0/24"}
    _seed(editor, "host", network={"addresses": [row]})
    edited = _submit(editor, address_interface="eth0")
    assert edited["network"]["addresses"] == [dict(row, interface="eth0")]


@pytest.mark.parametrize(
    ("old", "new", "family", "replacement"),
    [
        ("192.0.2.10", "2001:db8::10", "ipv4", "ipv6"),
        ("2001:db8::10", "192.0.2.10", "ipv6", "ipv4"),
    ],
)
def test_ip_edits_refresh_family_on_only_the_edited_row(editor, old, new, family, replacement):
    first = {"ip": old, "family": family, "interface": "eth0", "scope": "lan"}
    other = {"ip": "192.0.2.11", "family": "ipv4", "interface": "eth1", "scope": "vpn"}
    _seed(editor, "host", network={"addresses": [first, other]})
    rejected = _submit(editor, status=422, address_ip=["invalid", other["ip"]])
    assert rejected["network"]["addresses"] == [first, other]
    edited = _submit(editor, address_ip=[new, other["ip"]])
    assert edited["network"]["addresses"] == [dict(first, ip=new, family=replacement), other]


@pytest.mark.parametrize("as_text", [False, True])
def test_service_sources_use_lines_not_commas(editor, as_text):
    sources = ["https://example.test/a,b", "https://example.test/next"]
    _seed(
        editor,
        "service",
        service_information={
            "sources": "\n".join(sources) if as_text else sources,
            "running_version": "1",
        },
    )
    edited = _submit(editor, "service-information", service_running_version="2")
    assert edited["service_information"] == {"running_version": "2", "sources": sources}


def test_service_sources_ignore_blank_lines_between_whole_urls(editor):
    _seed(editor, "service", service_information={"running_version": "2"})
    new = ["https://example.test/c,d", "https://example.test/?q=e,f&limit=2"]
    edited = _submit(editor, "service-information", service_sources="\r\n\r\n".join(new))
    assert edited["service_information"] == {"running_version": "2", "sources": new}


def test_service_edits_preserve_false_zero_and_empty_extensions(editor):
    extra = {"auto_upgrade": False, "retry_count": 0, "tags": []}
    info = {**extra, "running_version": "1", "sources": ["https://app.example"]}
    _seed(editor, "service", service_information=info)
    for change, expected in (
        ({"service_running_version": "2"}, {**info, "running_version": "2"}),
        (
            {"service_sources": "https://new.example"},
            {**extra, "running_version": "2", "sources": ["https://new.example"]},
        ),
    ):
        stored = _submit(editor, "service-information", **change)["service_information"]
        assert stored == expected
        assert stored["auto_upgrade"] is False
        assert type(stored["retry_count"]) is int


def test_service_information_clears_only_the_submitted_empty_fields(editor):
    info = {"tags": [], "running_version": "2", "sources": ["https://app.example"]}
    _seed(editor, "service", service_information=info)
    edited = _submit(editor, "service-information", service_running_version="")
    assert edited["service_information"] == {"tags": [], "sources": info["sources"]}
    edited = _submit(editor, "service-information", service_sources="")
    assert edited["service_information"] == {"tags": []}
