"""Compatibility at stored-record and browser boundaries, not on new writes."""

import json
import re
from html import unescape

import pytest
import test_ui as ui
from pydantic import ValidationError

from blockwart.db.session import transaction
from blockwart.domain.interfaces import (
    InterfaceContractError,
    normalize_endpoint,
    normalize_interface_data,
)
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.agent import get_agent_object_context
from blockwart.services.catalog import get_object
from blockwart.services.interface_migration import (
    apply_interface_migration_plan,
    build_interface_migration_plan,
)
from blockwart.ui.object_forms import _endpoint_payload

client = ui.client
session_factory = ui.session_factory


def _service():
    return {
        "schema_version": 1,
        "endpoints": [
            {"id": "console", "type": "Web", "url": "https://new.example"},
            {"id": "other", "type": "Web", "url": "https://old.example"},
        ],
        "access_methods": [
            {
                "id": "login",
                "type": "admin_web",
                "endpoint_id": "console",
                "endpoint": "https://new.example",
                "auth_mode": "password",
            }
        ],
    }


def _store_stale_alias(session):
    data = _service()
    data["access_methods"][0]["endpoint"] = "https://old.example"
    row = CatalogObject(
        id="app",
        kind="service",
        label="App",
        status="active",
        lifecycle="active",
        health="unknown",
        data_json=json.dumps(data),
    )
    session.add(row)
    session.commit()
    return row


def test_stored_alias_reads_by_id_without_rewriting_sparse_data(
    alembic_session_factory, unrestricted_read_access
):
    with alembic_session_factory() as session:
        row = _store_stale_alias(session)
        before = row.data_json
        with pytest.raises(ValidationError, match="endpoint_id does not match"):
            CatalogObjectIn(id="app", kind="service", label="App", data=json.loads(before))
        result = normalize_interface_data(json.loads(before), kind="service", allow_legacy=True)
        assert "stale_access_endpoint" in {item.code for item in result.diagnostics}
        assert result.data["access_methods"] == _service()["access_methods"]
        stored = get_object(session, row.id)
        assert stored.record_state == "valid"
        assert stored.data == _service()
        agent = get_agent_object_context(session, row.id, unrestricted_read_access(session))
        assert agent.record_state == "valid"
        assert agent.data["access_methods"] == _service()["access_methods"]
        assert [endpoint.id for endpoint in agent.endpoints] == ["console", "other"]
        assert row.data_json == before
        assert row.revision == 1


def test_missing_endpoint_id_target_still_fails_legacy_normalization():
    data = _service()
    data["access_methods"][0]["endpoint_id"] = "missing"
    with pytest.raises(InterfaceContractError, match="references a missing endpoint"):
        normalize_interface_data(data, kind="service", allow_legacy=True)


def test_migration_repairs_stale_alias_and_converges(alembic_session_factory):
    with alembic_session_factory() as session:
        row = _store_stale_alias(session)
        plan = build_interface_migration_plan(session)
        assert plan.diagnostic_counts == {"stale_access_endpoint": 1}
        assert (
            plan.diagnostics[0].location == "catalog_objects[app].data.access_methods[0].endpoint"
        )
        assert "old.example" not in plan.diagnostics[0].message
        assert json.loads(row.data_json) == plan.changes[0].before
        with transaction(session):
            assert apply_interface_migration_plan(session, plan) == 1

    with alembic_session_factory() as session:
        stored = get_object(session, "app")
        assert stored.revision == 2
        assert stored.data["access_methods"] == _service()["access_methods"]
        assert len(stored.data["endpoints"]) == 2
        assert build_interface_migration_plan(session).changes == ()


@pytest.mark.parametrize(
    ("url", "binding"),
    [
        ("https://new.example", "console"),
        ("https://old.example", "other"),
        ("https://third.example", "web-443-third-example"),
    ],
)
def test_access_form_changes_only_edited_binding(client, session_factory, url, binding):
    data = _service()
    with session_factory() as session:
        ui.upsert_object(session, CatalogObjectIn(id="app", kind="service", label="App", data=data))
    response = client.post(
        "/objects/app/access",
        data={
            "method_ref": "service:app",
            "method_index": "0",
            "method_type": "admin_web",
            "method_endpoint": url,
            "method_auth_mode": "token",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    with session_factory() as session:
        stored = get_object(session, "app").data
    assert stored["endpoints"] == data["endpoints"]
    (method,) = normalize_interface_data(stored, kind="service").data["access_methods"]
    assert method == {
        **data["access_methods"][0],
        "endpoint_id": binding,
        "endpoint": url,
        "auth_mode": "token",
    }
    if binding == "console":
        assert stored["access_methods"][0]["endpoint_id"] == binding


def test_opaque_url_retains_explicit_host_in_domain_and_form():
    source = {"type": "Web", "url": "jdbc:postgresql://db.example/app", "host": "db.example"}
    assert normalize_endpoint(source)["host"] == "db.example"
    assert _endpoint_payload(source, "Web", source["url"], "")["host"] == "db.example"


@pytest.mark.parametrize(("port", "expected"), [(80, 22), (8080, 8080)])
def test_scheme_less_edit_uses_previous_type_to_identify_inherited_port(port, expected):
    before = normalize_endpoint({"type": "Web", "url": "old.example", "port": port})
    changed = _endpoint_payload(before, "SSH", "new.example", port)
    assert changed["host"] == "new.example"
    assert changed["protocol"] == "ssh"
    assert changed["port"] == expected


@pytest.mark.parametrize("explicit_first", [False, True])
def test_promoted_endpoint_cannot_satisfy_missing_binding(alembic_session_factory, explicit_first):
    methods = [
        {"type": "admin_web", "endpoint": "https://third.example"},
        {"type": "admin_web", "endpoint_id": "web-443-third-example"},
    ]
    if explicit_first:
        methods.reverse()
    data = {**_service(), "access_methods": methods}
    for legacy in (False, True):
        with pytest.raises(InterfaceContractError, match="references a missing endpoint"):
            normalize_interface_data(data, kind="service", allow_legacy=legacy)
    with alembic_session_factory() as session:
        row = _store_stale_alias(session)
        row.data_json = json.dumps(data)
        session.commit()
        with pytest.raises(InterfaceContractError, match="references a missing endpoint"):
            build_interface_migration_plan(session)
        assert json.loads(row.data_json) == data


@pytest.mark.parametrize(
    ("capability", "method_type", "port", "alias"),
    [
        ("SSH", "ssh", 2222, "ssh://app.example:2222"),
        ("HTTP", "admin_web", 8080, "http://app.example:8080"),
    ],
)
def test_access_form_auth_edit_preserves_id_only_binding(
    client, session_factory, capability, method_type, port, alias
):
    data = {
        "schema_version": 1,
        "endpoints": [{"id": "listener", "type": capability, "host": "app.example", "port": port}],
        "access_methods": [{"type": method_type, "endpoint_id": "listener"}],
    }
    with session_factory() as session:
        ui.upsert_object(session, CatalogObjectIn(id="app", kind="service", label="App", data=data))

    page = client.get("/objects/app?edit=access")
    assert page.status_code == 200
    form = page.text.split('data-row-list="access-methods"', 1)
    controls = form[0].rsplit("<form", 1)[1] + form[1].split("</tbody>", 1)[0]
    action = unescape(re.search(r'action="([^"]+)"', controls)[1])
    submitted = {
        name: unescape(value)
        for name, value in re.findall(r'<input [^>]*name="([^"]+)" value="([^"]*)"', controls)
    }
    assert submitted["method_endpoint"] == alias
    submitted["method_auth_mode"] = "token"
    response = client.post(action, data=submitted, follow_redirects=False)
    assert response.status_code == 303
    with session_factory() as session:
        stored = json.loads(session.get(CatalogObject, "app").data_json)
    assert stored["endpoints"] == data["endpoints"]
    assert stored["access_methods"] == [{**data["access_methods"][0], "auth_mode": "token"}]
