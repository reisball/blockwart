"""Per-object operating environments across the schema, API, MCP and UI."""

import json

import pytest
from test_catalog_root_creation import (
    _authorization,
    _grants_for,
    _login,
    _ui_root_form,
    root_client,  # noqa: F401
    root_state,  # noqa: F401
)
from test_ui_schema_overrides import _editable_settings

from blockwart.domain.object_schema import BUILTIN_SCHEMAS, ObjectSchemaError, validate_object_data
from blockwart.domain.schema_projection import minimal_object_data
from blockwart.domain.ui_schema import UI_SCHEMAS
from blockwart.mcp.server import call_tool, describe_schema_payload

CLASSIFIED = {"host", "system", "service"}


@pytest.mark.parametrize("kind", BUILTIN_SCHEMAS)
def test_environment_contract_and_examples(kind):
    projection = describe_schema_payload(kind)["kinds"][0]
    field = next(
        f for f in projection["data"]["fields"] if f["path"] == "blockwart_operating_environment"
    )
    data = minimal_object_data(kind)
    assert ("blockwart_operating_environment" in projection["minimal_example"]["data"]) == (
        kind in CLASSIFIED
    )
    if kind in CLASSIFIED:
        assert field["requirement"] == "optional"
        assert field["enum"] == ["production", "test", "unclassified"]
        assert field["default"] == data["blockwart_operating_environment"] == "unclassified"
        assert "environment" in UI_SCHEMAS[kind].create_fields
        validate_object_data(kind, {})
        for value in field["enum"]:
            validate_object_data(kind, {"blockwart_operating_environment": value})
        invalid = ["TEST", "staging", "", None, True, [], {}]
    else:
        assert field["requirement"] == "forbidden"
        if kind in UI_SCHEMAS:
            assert "environment" not in UI_SCHEMAS[kind].fields
        invalid = ["test", "unclassified"]
    for value in invalid:
        with pytest.raises(ObjectSchemaError) as error:
            validate_object_data(kind, {**data, "blockwart_operating_environment": value})
        assert error.value.path == "data.blockwart_operating_environment"


@pytest.mark.parametrize("kind", sorted(CLASSIFIED))
def test_existing_ui_overrides_keep_their_order_and_labels(kind, tmp_path, monkeypatch):
    path = tmp_path / "overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(path))
    order, settings = _editable_settings(kind)
    order.remove("environment")
    order.reverse()
    settings.pop("environment")
    settings["summary"]["labels"] = {"en": "Original"}
    previous = {"field_order": order, "fields": settings}
    document = json.dumps({"version": 2, "kinds": {kind: previous}})
    path.write_text(document)
    current_order, current_settings = _editable_settings(kind)
    assert current_order == [*order, "environment"]
    assert current_settings["summary"]["labels"] == {"en": "Original"}
    assert path.read_text() == document


def test_rest_and_mcp_classify_only_the_target(root_client, root_state):  # noqa: F811
    headers = _authorization(root_state["owner_token"])
    mcp = _authorization(root_state["owner_mcp_token"])

    def fetch(path, params):
        response = root_client.get(path, params=params, headers=mcp)
        response.raise_for_status()
        return response.json()

    def request(method, path, body, extra):
        response = root_client.request(method, path, json=body, headers={**mcp, **extra})
        response.raise_for_status()
        return response.json()

    def context(object_id):
        result = call_tool("blockwart.get_object_context", {"object_id": object_id}, fetcher=fetch)
        return json.loads(result["content"][0]["text"])["objects"][0]

    host = context("existing-object")
    assert host["environment"] == "unclassified"
    assert "environment" not in host["data"]
    host_write = {
        "id": host["id"],
        "kind": "host",
        "label": host["label"],
        "data": {**host["data"], "blockwart_operating_environment": "production"},
    }
    changed = root_client.put(
        "/api/v1/objects/existing-object",
        headers={**headers, "If-Match": host["etag"]},
        json=host_write,
    )
    assert changed.status_code == 200
    assert changed.json()["catalog_object"]["environment"] == "production"

    service = {
        "id": "test-service",
        "kind": "service",
        "label": "Service",
        "data": {"criticality": "critical"},
        "lifecycle": "active",
        "health": "degraded",
    }
    for parent, obj in (
        ("existing-object", {"id": "vm", "kind": "system", "label": "VM"}),
        ("vm", service),
        ("vm", {"id": "neighbor", "kind": "service", "label": "Neighbor"}),
    ):
        created = root_client.post(
            f"/api/v1/objects/{parent}/children",
            json=obj,
            headers={**headers, "Idempotency-Key": "environment-create-" + obj["id"]},
        )
        assert created.status_code == 201, created.text
        assert created.json()["catalog_object"]["environment"] == "unclassified"

    before = context("test-service")
    with root_state["session_factory"]() as session:
        grants = [g.id for g in _grants_for(session, "test-service")]
    service["data"]["blockwart_operating_environment"] = "test"
    result = call_tool(
        "blockwart.update_object",
        {"object_id": "test-service", "if_match": before["etag"], "object": service},
        requester=request,
    )
    assert result["isError"] is False
    after = context("test-service")
    assert after["environment"] == after["data"]["blockwart_operating_environment"] == "test"
    assert after["data"]["criticality"] == "critical"
    assert (after["lifecycle"], after["health"]) == ("active", "degraded")
    assert after["capabilities"] == before["capabilities"]
    with root_state["session_factory"]() as session:
        assert [g.id for g in _grants_for(session, "test-service")] == grants
    assert context("existing-object")["environment"] == "production"
    assert context("vm")["environment"] == context("neighbor")["environment"] == "unclassified"
    compact = root_client.get("/api/v1/objects?projection=compact", headers=headers)
    by_id = {item["id"]: item for item in compact.json()["items"]}
    assert by_id["test-service"]["environment"] == "test"
    assert "data" not in by_id["test-service"]
    assert (
        root_client.get(
            "/api/v1/objects/test-service", headers=_authorization(root_state["scoped_token"])
        ).status_code
        == 404
    )


def test_create_and_edit_environment_in_ui(root_client, root_state):  # noqa: F811
    _login(root_client, root_state["owner_session"])
    for query in ("create_root", "create"):
        form = root_client.get(f"/?{query}=1")
        assert 'name="environment"' in form.text
        assert '<option value="unclassified" selected>Unclassified</option>' in form.text
    legacy = root_client.get("/objects/existing-object")
    assert "<strong>Unclassified</strong>" in legacy.text
    created = root_client.post(
        "/roots",
        data=_ui_root_form(root_state, environment="production"),
        follow_redirects=False,
    )
    assert created.status_code == 303
    detail = root_client.get("/objects/ui-root?lang=de")
    assert "Betriebsumgebung" in detail.text
    assert "<strong>Produktion</strong>" in detail.text
    csrf = root_state["owner_session"].csrf_token
    child = root_client.post(
        "/objects",
        data={
            "csrf_token": csrf,
            "idempotency_key": "environment-ui-child",
            "object_id": "ui-vm",
            "kind": "system",
            "primary_name": "VM",
            "relation_target_ref": "host:ui-root",
            "relation_type": "hosts",
            "environment": "test",
            "platform": "VM",
        },
        follow_redirects=False,
    )
    assert child.status_code == 303
    edit = root_client.get("/objects/ui-vm?edit=overview")
    assert '<option value="test" selected>Test</option>' in edit.text
    updated = root_client.post(
        "/objects/ui-vm",
        data={"csrf_token": csrf, "if_match": '"rev-1"', "environment": "unclassified"},
        follow_redirects=False,
    )
    assert updated.status_code == 303
    assert "<strong>Unclassified</strong>" in root_client.get("/objects/ui-vm?lang=en").text
    assert "<strong>Production</strong>" in root_client.get("/objects/ui-root?lang=en").text


@pytest.mark.parametrize(
    "kind,value", [("network", "lab"), ("device", "prod"), ("host", "staging")]
)
def test_legacy_environment_remains_free_form(kind, value):
    data = {**minimal_object_data(kind), "environment": value}
    validate_object_data(kind, data)


@pytest.mark.parametrize("value", ["staging", "test"])
def test_legacy_environment_survives_overview_edits(root_client, root_state, value):  # noqa: F811
    from blockwart.models import CatalogObject

    with root_state["session_factory"]() as session:
        row = session.get(CatalogObject, "existing-object")
        row.data_json = json.dumps({"schema_version": 1, "environment": value}, sort_keys=True)
        session.commit()

    _login(root_client, root_state["owner_session"])
    headers = _authorization(root_state["owner_token"])
    path = "/api/v1/objects/existing-object"
    for old, new in (("unclassified", "unclassified"), ("unclassified", "production")):
        current = root_client.get(path, headers=headers).json()
        assert current["environment"] == old
        response = root_client.post(
            "/objects/existing-object",
            data={
                "csrf_token": root_state["owner_session"].csrf_token,
                "if_match": current["etag"],
                "summary": "Overview edit",
                "environment": new,
            },
            follow_redirects=False,
        )
        assert response.status_code == 303
        updated = root_client.get(path, headers=headers).json()
        assert updated["data"]["environment"] == value
        assert updated["environment"] == new


def test_required_environment_stays_disabled_for_project(
    root_client,  # noqa: F811
    root_state,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    path = tmp_path / "overrides.json"
    monkeypatch.setenv("BLOCKWART_SCHEMA_OVERRIDES_PATH", str(path))
    kinds = {}
    for kind in sorted(CLASSIFIED):
        order, fields = _editable_settings(kind)
        fields["environment"]["required"] = True
        kinds[kind] = {"field_order": order, "fields": fields}
    path.write_text(json.dumps({"version": 2, "kinds": kinds}))

    _login(root_client, root_state["owner_session"])
    form = root_client.get("/?create_root=1&kind=project")
    assert form.status_code == 200
    control = form.text.split('<select name="environment"', 1)[1].split(">", 1)[0]
    assert "disabled" in control.split()
