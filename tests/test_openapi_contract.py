import json
from pathlib import Path

from blockwart.config import Settings
from blockwart.main import create_app

CONTRACT_PATH = Path(__file__).resolve().parent / "contracts" / "openapi.json"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
EXPECTED_OPERATIONS = {
    "/api/agent/context": {"get"},
    "/api/agent/graph": {"get"},
    "/api/agent/objects/{object_id}": {"get"},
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
    "/api/v1/objects/{object_id}/network-path": {"get"},
    "/api/v1/objects/{object_id}/network-topology": {"get"},
    "/api/v1/objects/{object_id}/release-check": {"post"},
    "/api/v1/objects/{object_id}/relationships": {"get", "post", "delete"},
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
