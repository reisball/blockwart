import json
from pathlib import Path

from blockwart.config import Settings
from blockwart.domain.network_routes import MAX_LINK_ENTRIES
from blockwart.domain.relationships import LINK_KINDS, UPLINK_MODES
from blockwart.main import create_app
from blockwart.schemas.v1 import V1RelationshipMetadata

CONTRACT_PATH = Path(__file__).resolve().parent / "contracts" / "openapi.json"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
EXPECTED_OPERATIONS = {
    "/api/agent/context": {"get"},
    "/api/agent/graph": {"get"},
    "/api/agent/objects/{object_id}": {"get"},
    "/api/agent/inventory": {"get"},
    "/api/agent/objects/{object_id}/network-path": {"get"},
    "/api/agent/objects/{object_id}/network-topology": {"get"},
    "/api/agent/search": {"get"},
    "/api/health": {"get"},
    "/api/health/live": {"get"},
    "/api/health/ready": {"get"},
    "/api/v1/mcp-contract": {"get"},
    "/api/objects": {"get"},
    "/api/objects/{object_id}": {"get"},
    "/api/v1/auth/me": {"get"},
    "/api/v1/activity": {"get"},
    "/api/v1/auth/me/direct-grants": {"get"},
    "/api/v1/attention": {"get"},
    "/api/v1/admin/principals": {"get", "post"},
    "/api/v1/admin/principals/{principal_id}": {"get", "put"},
    "/api/v1/admin/principals/{principal_id}/assignments": {"get"},
    "/api/v1/admin/principals/{principal_id}/grants": {"post"},
    "/api/v1/admin/principals/{principal_id}/grants/{grant_id}": {"put", "delete"},
    "/api/v1/admin/principals/{principal_id}/catalog-role": {"post"},
    "/api/v1/admin/principals/{principal_id}/project-creator": {"post"},
    "/api/v1/admin/principals/{principal_id}/password": {"post"},
    "/api/v1/admin/principals/{principal_id}/tokens": {"post"},
    "/api/v1/admin/principals/{principal_id}/tokens/rotate": {"post"},
    "/api/v1/admin/principals/{principal_id}/tokens/{token_name}": {"delete"},
    "/api/v1/context": {"get"},
    "/api/v1/graph": {"get"},
    "/api/v1/objects": {"get"},
    "/api/v1/objects/{parent_id}/children": {"post"},
    "/api/v1/objects/{object_id}": {"get", "put", "delete"},
    "/api/v1/objects/{service_id}/credential-references": {"post"},
    "/api/v1/objects/{object_id}/service-version": {"get", "post"},
    "/api/v1/objects/{object_id}/service-version-preview": {"post"},
    "/api/v1/objects/{object_id}/update-preview": {"post"},
    "/api/v1/objects/{object_id}/rename": {"post"},
    "/api/v1/objects/{object_id}/rename-preview": {"post"},
    "/api/v1/objects/{object_id}/comments": {"get", "post"},
    "/api/v1/objects/{object_id}/safe": {"post"},
    "/api/v1/projects": {"get"},
    "/api/v1/workspace/search": {"get"},
    "/api/v1/projects/{object_id}/workspace/search": {"get"},
    "/api/v1/projects/{object_id}/workspace/research-links": {"post"},
    "/api/v1/projects/{object_id}/workspace/research-links/{record_id}": {"get"},
    "/api/v1/projects/{object_id}/workspace/history/{record_id}": {"get"},
    "/api/v1/projects/{object_id}/workspace/overview": {"get"},
    "/api/v1/projects/{object_id}/workspace/record/{record_id}": {"get"},
    "/api/v1/projects/{object_id}/workspace/events/{record_id}": {"get"},
    "/api/v1/projects/{object_id}/workspace/actions/{record_id}": {"post"},
    "/api/v1/projects/{object_id}/workspace/import-legacy": {"post"},
    "/api/v1/projects/{object_id}/workspace/{kind}": {"get", "post"},
    "/api/v1/projects/{object_id}/workspace/{kind}/{record_id}": {"put"},
    "/api/v1/projects/{object_id}/chronology": {"get", "post"},
    "/api/v1/objects/{object_id}/access": {"get"},
    "/api/v1/objects/{object_id}/access/adoption": {"post"},
    "/api/v1/objects/{object_id}/access/grants": {"post"},
    "/api/v1/objects/{object_id}/access/grants/{grant_id}": {"put", "delete"},
    "/api/v1/objects/{object_id}/access/preview": {"get"},
    "/api/v1/objects/{object_id}/access/principals": {"get"},
    "/api/v1/objects/{object_id}/audit-events": {"get"},
    "/api/v1/objects/{object_id}/device-graph": {"get"},
    "/api/v1/inventory": {"get"},
    "/api/v1/objects/{object_id}/network-path": {"get"},
    "/api/v1/objects/{object_id}/network-topology": {"get"},
    "/api/v1/objects/{object_id}/release-check": {"post"},
    "/api/v1/objects/{object_id}/relationships": {"get", "post", "delete"},
    "/api/v1/relationship-batch": {"post"},
    "/api/v1/objects/{object_id}/topology": {"get"},
    "/api/v1/objects/{parent_id}/attached-devices": {"post"},
    "/api/v1/object-contexts": {"post"},
    "/api/v1/roots": {"post"},
    "/api/v1/release-updates": {"get"},
    "/api/v1/source-coverage": {"get"},
}


def test_openapi_matches_reviewed_contract() -> None:
    expected = json.loads(CONTRACT_PATH.read_text())
    actual = create_app(settings=Settings()).openapi()

    assert actual == expected


def test_openapi_replay_success_models() -> None:
    operations = {
        "/api/v1/objects/{object_id}/comments": "CommentCommandOut",
        "/api/v1/projects/{object_id}/chronology": "ProjectChronologyCommandOut",
        "/api/v1/projects/{object_id}/workspace/{kind}": "ProjectRecordCommandOut",
    }
    for contract in (
        create_app(settings=Settings()).openapi(),
        json.loads(CONTRACT_PATH.read_text()),
    ):
        for path, model in operations.items():
            responses = contract["paths"][path]["post"]["responses"]
            for status in ("201", "200"):
                schema = responses[status]["content"]["application/json"]["schema"]
                assert schema == {"$ref": f"#/components/schemas/{model}"}
            assert "replay" in responses["200"]["description"].lower()
        root = contract["paths"]["/api/v1/roots"]["post"]["responses"]
        assert "201" in root and "200" not in root


def test_relationship_response_metadata_is_typed() -> None:
    schemas = create_app(settings=Settings()).openapi()["components"]["schemas"]
    for model in ("V1RelationshipOut", "V1RelationshipCommandOut"):
        ref = schemas[model]["properties"]["metadata"]["$ref"]
        assert ref == "#/components/schemas/V1RelationshipMetadata"
    metadata = schemas["V1RelationshipMetadata"]
    assert metadata["additionalProperties"] is False
    fields = metadata["properties"]
    assert set(fields) == set(V1RelationshipMetadata.model_fields)
    types = {name: field["anyOf"][0] for name, field in fields.items()}
    assert set(types["link_kind"]["enum"]) == LINK_KINDS
    assert set(types["mode"]["enum"]) == UPLINK_MODES
    assert types["primary"]["type"] == "boolean"
    for name in ("source_interface", "target_interface_or_port", "note"):
        assert types[name]["minLength"] == 1
        assert types[name]["maxLength"] == (512 if name == "note" else 128)
    for name, entry, required in (
        ("memberships", "Membership", ["interface", "kind"]),
        ("routes", "Route", ["destination"]),
    ):
        array = types[name]
        assert array["type"] == "array"
        assert array["minItems"] == 1 and array["maxItems"] == MAX_LINK_ENTRIES
        assert array["items"] == {"$ref": f"#/components/schemas/{entry}"}
        assert schemas[entry]["required"] == required
        assert schemas[entry]["additionalProperties"] is False


def test_relationship_response_still_omits_nulls_not_false() -> None:
    assert V1RelationshipMetadata().model_dump(mode="json") == {}
    data = {"primary": False, "routes": [{"destination": "192.0.2.0/24", "snat": False}]}
    assert V1RelationshipMetadata.model_validate(data).model_dump(mode="json") == data


def test_openapi_exposes_only_reviewed_machine_operations() -> None:
    contract = json.loads(CONTRACT_PATH.read_text())
    operations = {
        path: set(path_item) & HTTP_METHODS for path, path_item in contract["paths"].items()
    }

    assert operations == EXPECTED_OPERATIONS
    assert not any(path.startswith(("/admin", "/objects", "/settings")) for path in operations)


def test_update_preview_response_models_are_closed_and_fully_required() -> None:
    schemas = create_app(settings=Settings()).openapi()["components"]["schemas"]
    expected_required = {
        "V1ObjectUpdatePreviewValueOut": {"state", "type", "text"},
        "V1ObjectUpdatePreviewDiffEntryOut": {
            "path",
            "path_state",
            "operation",
            "before",
            "after",
        },
        "V1ObjectUpdatePreviewOut": {
            "preview_contract_version",
            "object_id",
            "object_kind",
            "changed",
            "base_revision",
            "base_etag",
            "expected_result_revision",
            "expected_result_etag",
            "diff",
            "diff_digest",
            "diff_truncated",
            "preview_digest",
        },
    }

    for name, required in expected_required.items():
        assert schemas[name]["additionalProperties"] is False
        assert set(schemas[name]["required"]) == required


def test_safe_operation_uses_only_reviewed_closed_action_schema() -> None:
    contract = create_app(settings=Settings()).openapi()
    operation = contract["paths"]["/api/v1/objects/{object_id}/safe"]["post"]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/SafeAction",
    }
    schema = contract["components"]["schemas"]["SafeAction"]
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"action"}
    assert set(schema["properties"]) == {"action", "cas", "version", "preset", "fields",
                                         "operation_id"}
    assert set(schema["properties"]["action"]["enum"]) == {
        "read", "history", "write", "restore", "delete", "undelete", "reconcile",
    }
    assert schema["properties"]["operation_id"]["anyOf"] == [
        {"type": "string", "pattern": "^[a-f0-9]{64}$"}, {"type": "null"},
    ]


def test_workspace_overview_and_legacy_import_publish_typed_schemas():
    contract = create_app(settings=Settings()).openapi()
    paths = contract["paths"]
    base = "/api/v1/projects/{object_id}/workspace"
    overview = paths[base + "/overview"]["get"]["responses"]["200"]
    legacy = paths[base + "/import-legacy"]["post"]["requestBody"]
    assert overview["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ProjectWorkspaceOverviewOut"
    }
    assert legacy["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/LegacyOriginIn"
    }
    schemas = contract["components"]["schemas"]
    assert set(schemas["LegacyOriginIn"]["required"]) == {"field", "index", "text"}
    fields = schemas["ProjectWorkspaceOverviewOut"]["properties"]
    assert fields["requirements"]["items"]["$ref"].endswith("/ProjectRequirementOverviewOut")
    assert fields["legacy"]["items"]["$ref"].endswith("/ProjectLegacyEntryOut")
    assert fields["coverage"]["$ref"].endswith("/ProjectCoverageOut")


def test_search_limit_detail_is_published_alongside_standard_details():
    schemas = create_app(settings=Settings()).openapi()["components"]["schemas"]
    array = schemas["ApiError"]["properties"]["details"]["anyOf"][0]
    assert array["items"]["anyOf"] == [
        {"$ref": "#/components/schemas/SearchLimitErrorDetail"},
        {"$ref": "#/components/schemas/ApiErrorDetail"},
    ]
    detail = schemas["SearchLimitErrorDetail"]
    assert {"field", "minimum", "maximum", "received"} <= set(detail["required"])
    assert detail["properties"]["field"]["const"] == "limit"
    assert detail["properties"]["received"]["anyOf"] == [
        {"type": "integer", "minimum": -1_000_000, "maximum": 1_000_000},
        {"type": "null"},
    ]
