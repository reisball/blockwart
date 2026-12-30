import json
from copy import deepcopy

import pytest
from ownership_support import ensure_seed_owner
from pydantic import ValidationError

from blockwart.domain.object_schema import (
    BUILTIN_SCHEMAS,
    CREDENTIAL_PROVIDERS,
    SECRET_POLICY,
    FieldSpec,
    ObjectSchemaError,
    TypeSchema,
    validate_fields,
)
from blockwart.domain.schema_projection import minimal_object_example
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import get_object
from blockwart.services.markdown_import import build_tools_import_plan
from blockwart.services.seeds import import_seed_payload


def test_builtin_schema_registry_is_fixed_and_complete() -> None:
    assert set(BUILTIN_SCHEMAS) == {
        "host",
        "system",
        "network",
        "device",
        "service",
        "credential_reference",
        "runbook",
        "project",
    }
    assert all(schema.extra == "allow" for schema in BUILTIN_SCHEMAS.values())
    assert all(
        schema.secret_policy == SECRET_POLICY
        for schema in BUILTIN_SCHEMAS.values()
    )

    with pytest.raises(TypeError):
        BUILTIN_SCHEMAS["custom"] = TypeSchema("custom", ())  # type: ignore[index]


def test_generic_validator_supports_declared_field_types_and_nested_paths() -> None:
    fields = (
        FieldSpec("name", "string", required=True),
        FieldSpec("description", "text"),
        FieldSpec("retries", "integer"),
        FieldSpec("enabled", "boolean"),
        FieldSpec(
            "mode",
            "enum",
            enum_values=frozenset({"active", "passive"}),
        ),
        FieldSpec("homepage", "url"),
        FieldSpec("address", "ip"),
        FieldSpec("port", "port"),
        FieldSpec("metadata", "object"),
        FieldSpec("targets", "array"),
        FieldSpec("targets[]", "object"),
        FieldSpec(
            "targets[].ref",
            "reference",
            reference_kinds=frozenset({"service"}),
        ),
    )
    payload = {
        "name": "Example",
        "description": "Schema coverage",
        "retries": 3,
        "enabled": True,
        "mode": "active",
        "homepage": "https://example.invalid/path",
        "address": "2001:db8::1",
        "port": 8443,
        "metadata": {"owner": "operations"},
        "targets": [{"ref": "service:api"}],
        "future_field": {"remains": "allowed"},
    }
    before = deepcopy(payload)

    validate_fields(payload, fields)

    assert payload == before


@pytest.mark.parametrize(
    ("payload", "field", "path", "message"),
    [
        ({}, FieldSpec("name", "string", required=True), "data.name", "is required"),
        ({"count": True}, FieldSpec("count", "integer"), "data.count", "must be an integer"),
        (
            {"enabled": 1},
            FieldSpec("enabled", "boolean"),
            "data.enabled",
            "must be a boolean",
        ),
        (
            {"homepage": "not-a-url"},
            FieldSpec("homepage", "url"),
            "data.homepage",
            "must be a valid URL",
        ),
        (
            {"address": "999.1.1.1"},
            FieldSpec("address", "ip"),
            "data.address",
            "must be a valid IP address",
        ),
        (
            {"port": 0},
            FieldSpec("port", "port"),
            "data.port",
            "must be an integer from 1 to 65535",
        ),
        (
            {"items": [{"target": "host:wrong"}]},
            FieldSpec(
                "items[].target",
                "reference",
                reference_kinds=frozenset({"service"}),
            ),
            "data.items[0].target",
            "must reference one of: service",
        ),
    ],
)
def test_generic_validator_reports_exact_field_paths(
    payload: dict,
    field: FieldSpec,
    path: str,
    message: str,
) -> None:
    with pytest.raises(ObjectSchemaError) as exc_info:
        validate_fields(payload, (field,))

    assert exc_info.value.path == path
    assert exc_info.value.message == message
    assert str(exc_info.value) == f"{path} {message}"


@pytest.mark.parametrize(
    "path",
    [
        "password",
        "auth.token",
        "reference.value",
        "metadata.raw_value",
    ],
)
def test_schema_fields_cannot_declare_secret_value_paths(path: str) -> None:
    with pytest.raises(
        ValueError,
        match="schema fields may not declare secret value keys",
    ):
        FieldSpec(path, "string")


def test_schema_cannot_disable_global_secret_policy() -> None:
    with pytest.raises(
        ValueError,
        match="secret enforcement cannot be disabled",
    ):
        TypeSchema(  # type: ignore[arg-type]
            kind="unsafe",
            fields=(),
            secret_policy="disabled",
        )


@pytest.mark.parametrize(
    ("kind", "data", "expected_path"),
    [
        (
            "system",
            {
                "network": {
                    "addresses": [
                        {"ip": "192.168.50.1"},
                        {"ip": "not-an-ip"},
                    ]
                }
            },
            "data.network.addresses[1].ip",
        ),
        (
            "system",
            {"endpoints": [{"type": "Web", "url": "http://host", "port": 70000}]},
            "data.endpoints[0].port",
        ),
        (
            "system",
            {
                "access_methods": [
                    {"credential_references": ["service:wrong-kind"]}
                ]
            },
            "data.access_methods[0].credential_references[0]",
        ),
        (
            "service",
            {"owner": 23},
            "data.owner",
        ),
        (
            "credential_reference",
            {"scope": {"systems": ["service:wrong-kind"]}},
            "data.scope.systems[0]",
        ),
        (
            "runbook",
            {"steps": ["valid", 23]},
            "data.steps[1]",
        ),
    ],
)
def test_catalog_input_uses_schema_paths(
    kind: str,
    data: dict,
    expected_path: str,
) -> None:
    with pytest.raises(ValidationError, match=expected_path.replace("[", r"\[")):
        CatalogObjectIn.model_validate(
            {
                "id": "invalid-schema-record",
                "kind": kind,
                "label": "Invalid schema record",
                "data": data,
            }
        )


def test_builtin_schemas_preserve_unknown_fields_and_current_minimal_records() -> None:
    for kind in BUILTIN_SCHEMAS:
        kind_data = {
            "network": {"network": {"category": "segment"}},
            "device": {"device": {"category": "sensor"}},
            "project": {"category": "implementation", "project_status": "planned"},
            "runbook": {"runbook_status": "draft", "approval_required": False},
        }.get(kind, {})
        record = CatalogObjectIn.model_validate(
            {
                "id": f"minimal-{kind.replace('_', '-')}",
                "kind": kind,
                "label": f"Minimal {kind}",
                "data": {
                    "schema_version": 1,
                    "future_extension": {"preserved": True, "related_decisions": ["local"]},
                    **kind_data,
                },
            }
        )
        assert record.data["future_extension"] == {
            "preserved": True,
            "related_decisions": ["local"],
        }


@pytest.mark.parametrize("kind", BUILTIN_SCHEMAS)
@pytest.mark.parametrize("value", [None, [], ["decision:legacy"]])
def test_retired_links_are_not_accepted_as_catalog_extensions(kind: str, value: object) -> None:
    payload = minimal_object_example(kind)
    payload["data"]["related_decisions"] = value
    with pytest.raises(ValidationError, match=r"data\.related_decisions is obsolete"):
        CatalogObjectIn.model_validate(payload)


def test_device_schema_requires_closed_category_and_canonical_equipment_text() -> None:
    record = CatalogObjectIn.model_validate(
        {
            "id": "zigbee-antenna",
            "kind": "device",
            "label": "Zigbee antenna",
            "data": {
                "device": {
                    "category": "antenna",
                    "manufacturer": "  Sonoff  ",
                    "model": "  ZBDongle-E  ",
                }
            },
        }
    )
    assert record.data["device"] == {
        "category": "antenna",
        "manufacturer": "Sonoff",
        "model": "ZBDongle-E",
    }

    for device in ({}, {"category": "camera"}, {"category": "sensor", "model": "   "}):
        with pytest.raises(ValidationError):
            CatalogObjectIn.model_validate(
                {
                    "id": "invalid-device",
                    "kind": "device",
                    "label": "Invalid device",
                    "data": {"device": device},
                }
            )

    with pytest.raises(ValidationError, match="at most 128"):
        CatalogObjectIn.model_validate(
            {
                "id": "long-device",
                "kind": "device",
                "label": "Long device",
                "data": {"device": {"category": "other", "manufacturer": "x" * 129}},
            }
        )


def test_network_schema_requires_category_for_writes_and_bounds_equipment_fields() -> None:
    record = CatalogObjectIn.model_validate(
        {
            "id": "core-switch",
            "kind": "network",
            "label": "Core switch",
            "data": {
                "network": {
                    "category": "switch",
                    "manufacturer": "  MikroTik ",
                    "model": " CRS326 ",
                    "location": " Rack 1 ",
                }
            },
        }
    )
    assert record.data["network"] == {
        "category": "switch",
        "manufacturer": "MikroTik",
        "model": "CRS326",
        "location": " Rack 1 ",
    }

    with pytest.raises(ValidationError, match=r"data\.network\.category.*required"):
        CatalogObjectIn.model_validate(
            {
                "id": "legacy-network-write",
                "kind": "network",
                "label": "Legacy network write",
                "data": {"network": {}},
            }
        )
    with pytest.raises(ValidationError, match="at most 255"):
        CatalogObjectIn.model_validate(
            {
                "id": "long-location",
                "kind": "network",
                "label": "Long location",
                "data": {"network": {"category": "segment", "location": "x" * 256}},
            }
        )


def test_legacy_network_without_category_remains_readable(alembic_session_factory) -> None:
    with alembic_session_factory() as session:
        session.add(
            CatalogObject(
                id="legacy-network-row",
                kind="network",
                label="Legacy network row",
                status="active",
                lifecycle="active",
                health="unknown",
                data_json=json.dumps({"network": {"location": "Legacy rack"}}),
            )
        )
        session.flush()

        record = get_object(session, "legacy-network-row")

    assert record is not None
    assert record.record_state == "valid"
    assert record.data == {"network": {"location": "Legacy rack"}}


def test_global_secret_guard_runs_independently_of_builtin_schema() -> None:
    with pytest.raises(ValidationError, match="forbidden secret-shaped key"):
        CatalogObjectIn.model_validate(
            {
                "id": "unsafe-extension",
                "kind": "project",
                "label": "Unsafe extension",
                "data": {
                    "future_extension": {
                        "password": "schema-extra-must-not-bypass-secret-policy"
                    }
                },
            }
        )


def test_credential_reference_post_rule_rejects_raw_value_paths() -> None:
    with pytest.raises(
        ValidationError,
        match=r"data\.reference\.value.*credential references may not contain raw value fields",
    ):
        CatalogObjectIn.model_validate(
            {
                "id": "unsafe-reference",
                "kind": "credential_reference",
                "label": "Unsafe reference",
                "data": {
                    "provider": "external",
                    "reference": {
                        "name": "Example",
                        "value": "not-secret-but-not-a-reference",
                    },
                },
            }
        )


def test_credential_reference_provider_enum_includes_infisical() -> None:
    assert CREDENTIAL_PROVIDERS == {
        "vaultwarden",
        "infisical",
        "secrets_json",
        "env_file",
        "local_file",
        "external",
        "safe",
    }
    provider_field = next(
        field
        for field in BUILTIN_SCHEMAS["credential_reference"].fields
        if field.path == "provider"
    )
    assert provider_field.enum_values == CREDENTIAL_PROVIDERS


@pytest.mark.parametrize("provider", sorted(CREDENTIAL_PROVIDERS))
def test_credential_reference_accepts_every_supported_provider(provider: str) -> None:
    accepted = CatalogObjectIn.model_validate(
        {
            "id": f"{provider}-reference",
            "kind": "credential_reference",
            "label": f"{provider} reference",
            "data": {
                "schema_version": 1,
                "provider": provider,
                "reference": {} if provider == "safe" else {"item_hint": "pointer only"},
                "scope": {"access_type": "api"},
                "secret_value_stored": False,
            },
        }
    )

    assert accepted.data["provider"] == provider


def test_infisical_reference_still_rejects_raw_value_paths() -> None:
    with pytest.raises(
        ValidationError,
        match=r"data\.reference\.value.*credential references may not contain raw value fields",
    ):
        CatalogObjectIn.model_validate(
            {
                "id": "unsafe-infisical-reference",
                "kind": "credential_reference",
                "label": "Unsafe Infisical reference",
                "data": {
                    "provider": "infisical",
                    "reference": {
                        "path": "/apps/n8n/API_KEY",
                        "value": "not-secret-but-not-a-reference",
                    },
                },
            }
        )


def test_runbook_schema_keeps_conditional_approval_rule() -> None:
    with pytest.raises(
        ValidationError,
        match=r"data\.approval_required.*must be true",
    ):
        CatalogObjectIn.model_validate(
            {
                "id": "unsafe-runbook",
                "kind": "runbook",
                "label": "Unsafe runbook",
                "data": {
                    "runbook_status": "draft",
                    "risk_level": "destructive",
                    "approval_required": False,
                },
            }
        )


def test_seed_import_uses_same_nested_schema_paths(alembic_session_factory) -> None:
    payload = {
        "schema_version": 1,
        "objects": [
            {
                "id": "invalid-seed",
                "kind": "system",
                "label": "Invalid seed",
                "data": {
                    "network": {
                        "addresses": [
                            {"ip": "192.168.50.1"},
                            {"ip": "invalid"},
                        ]
                    }
                },
            }
        ],
        "relationships": [],
    }

    with alembic_session_factory() as session:
        with pytest.raises(
            ValueError,
            match=r"data\.network\.addresses\[1\]\.ip",
        ):
            import_seed_payload(session, payload, owner_principal_id=ensure_seed_owner(session))


def test_markdown_plan_validates_through_catalog_schema(tmp_path) -> None:
    tools_path = tmp_path / "TOOLS.md"
    tools_path.write_text(
        """
| System | Typ | IP:Port | Status | Access | Auth | Nutzung |
|---|---|---|---|---|---|---|
| Example | CT 222 | 192.168.50.222:8080 | ✅ | SSH | key | Test |
""".strip(),
        encoding="utf-8",
    )
    plan = build_tools_import_plan(tools_path)

    validated = [
        CatalogObjectIn.model_validate(raw_object)
        for raw_object in plan.payload["objects"]
    ]

    assert len(validated) == plan.object_count


@pytest.mark.parametrize("stamp", ["0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"])
def test_object_timestamp_utc_overflow_is_field_specific(stamp):
    with pytest.raises(ObjectSchemaError, match="review_after"):
        validate_fields({"review_after": stamp}, (FieldSpec("review_after", "datetime"),))


@pytest.mark.parametrize("stamp", ["0001-01-01T01:00:00+01:00", "9999-12-31T22:59:59-01:00"])
def test_object_timestamp_utc_limits(stamp):
    validate_fields({"review_after": stamp}, (FieldSpec("review_after", "datetime"),))
