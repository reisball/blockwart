from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import logging
import os
import re
from http.client import HTTPException as HTTPProtocolError
from pathlib import Path
from typing import Annotated, Any, get_args
from typing import get_args as _get_type_args
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

import mcp.server.stdio
import mcp.types as types
from jsonschema.exceptions import ValidationError
from jsonschema.protocols import Validator
from jsonschema.validators import validator_for
from mcp.server.lowlevel import NotificationOptions, Server
from pydantic import Field, TypeAdapter

from blockwart import __version__
from blockwart.config import Settings
from blockwart.domain.activity import (
    ACTIVITY_EVENT_TYPES,
)
from blockwart.domain.asset_state import ASSET_KINDS
from blockwart.domain.attention import (
    ATTENTION_CATEGORY_VALUES,
    ATTENTION_REASON_VALUES,
    ATTENTION_SEVERITY_VALUES,
)
from blockwart.domain.audit_projection import MAX_AUDIT_EVENT_ID, AuditProjection
from blockwart.domain.auth import (
    CATALOG_ROLE_PERMISSIONS,
    CATALOG_ROLE_ROOT_KINDS,
    Permission,
    roles_for_permission,
)
from blockwart.domain.object_schema import (
    GENERIC_SCHEMA_VIOLATION,
    VIOLATION_FIELD_NOT_ALLOWED,
    VIOLATION_INVALID_FORMAT,
    VIOLATION_REQUIRED_FIELD_MISSING,
    VIOLATION_TYPE_MISMATCH,
    VIOLATION_VALUE_NOT_ALLOWED,
    VIOLATION_VALUE_NOT_CONSTANT,
    VIOLATION_VALUE_OUT_OF_RANGE,
    VIOLATION_VALUE_TOO_LONG,
    VIOLATION_VALUE_TOO_SHORT,
)
from blockwart.domain.projects import (
    PROJECT_CATEGORIES,
    PROJECT_STATUSES,
    RELATED_OBJECT_MAX_LENGTH,
    RELATED_OBJECT_PATTERN,
)
from blockwart.domain.read_projection import (
    FIELDS_DESCRIPTION,
    MAX_RESULT_BYTES,
    MIN_RESULT_BYTES,
    PROJECTION_DESCRIPTION,
    PROJECTION_PROFILES,
    PROJECTION_SECTIONS,
    RECENT_COMMENTS_DESCRIPTION,
)
from blockwart.domain.relationship_projection import (
    metadata_json_schema,
    metadata_union_json_schema,
    relation_type_json_schema,
    relationship_metadata_conditions,
    relationship_projection,
    relationship_type_accepts_kind,
)
from blockwart.domain.relationships import (
    RELATIONSHIP_PATH_ROOTS,
    RELATIONSHIP_RULES,
    RELATIONSHIP_TYPES,
)
from blockwart.domain.runbooks import RUNBOOK_RISKS, RUNBOOK_STATUSES
from blockwart.domain.schema_projection import (
    minimal_object_example,
    object_schema_projection,
)
from blockwart.domain.search import (
    AGENT_SEARCH_LIMIT_MAX,
    CONTEXT_LIMIT_MAX,
    SEARCH_LIMIT_MIN,
    SEARCH_MATCH_MODES,
    SEARCH_TEXT_MAX_LENGTH,
)
from blockwart.domain.source_coverage import COVERAGE_STATES, SOURCE_CLASSIFICATIONS
from blockwart.domain.validation_errors import (
    DATA_PATH_ROOT,
    SEARCH_LIMIT_FIELD,
    order_public_details,
    public_detail,
    sanitize_public_details,
    search_limit_detail,
)
from blockwart.mcp import access_tools, project_tools, read_tools, write_tools
from blockwart.mcp.manifest import (
    contract_metadata,
    diagnose_contract,
    runtime_catalog_evidence,
)
from blockwart.mcp.results import result_size, success_result
from blockwart.mcp.tool_support import (
    JSON,
    Fetcher,
    Handler,
    Requester,
    ToolInputError,
    UnknownToolError,
    UpstreamError,
)
from blockwart.schemas.catalog import MAX_OBJECT_ID_LENGTH, OBJECT_LABEL_MAX_LENGTH, ObjectKind
from blockwart.schemas.inventory import InventoryPageQuery
from blockwart.schemas.project_workspace import (
    ItemStatus,
    ItemType,
    ProjectActionIn,
    ProjectRecordIn,
    RecordKind,
    RelationIn,
)
from blockwart.schemas.projects import ProjectChronologyKind, ProjectOverviewProjection
from blockwart.schemas.research_links import LinkDirection, ResearchLinkIn
from blockwart.schemas.v1 import V1ServiceVersionIn

# Research links are commands, not a new workspace collection or replacement kind.
SAVE_RECORD_ADAPTER = TypeAdapter(
    Annotated[ProjectRecordIn | ResearchLinkIn, Field(discriminator="kind")]
)

ALL_OBJECT_KINDS: tuple[str, ...] = get_args(ObjectKind)
PROJECT_CHRONOLOGY_KINDS: tuple[str, ...] = get_args(ProjectChronologyKind)
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
API_TOKEN_ENV = "BLOCKWART_API_TOKEN"
API_TOKEN_FILE_ENV = "BLOCKWART_API_TOKEN_FILE"
SERVER_NAME = "blockwart-mcp"
SERVER_VERSION = __version__
logger = logging.getLogger(__name__)
_API_ERROR_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_CORRELATION_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class _RejectRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


SCHEMA_TOOL_NAME = "blockwart.describe_schema"
READ_ONLY_ANNOTATIONS: JSON = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": True,
}
# The published schema contract is generated locally from the domain registry and
# reaches no external system.
CONTRACT_ANNOTATIONS: JSON = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
WRITE_ANNOTATIONS: JSON = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": False,
    "openWorldHint": True,
}
# A read-only projection of one proposed write. It requires the same write
# authority as the real update and reaches the catalog API, but mutates nothing.
PREVIEW_WRITE_ANNOTATIONS: JSON = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": True,
}
DELETE_ANNOTATIONS: JSON = {
    "readOnlyHint": False,
    "destructiveHint": True,
    "idempotentHint": False,
    "openWorldHint": True,
}
IDEMPOTENCY_KEY_SCHEMA: JSON = {
    "type": "string",
    "minLength": 16,
    "maxLength": 128,
    "pattern": "^[!-~]+$",
}
# Python's $ also matches before a final LF. Exclude it explicitly in the
# workspace tools without changing the six existing manifest entries.
PROJECT_IDEMPOTENCY_KEY_SCHEMA: JSON = {
    **IDEMPOTENCY_KEY_SCHEMA,
    "not": {"pattern": r"\n"},
}
ETAG_SCHEMA: JSON = {
    "type": "string",
    "pattern": '^"rev-[1-9][0-9]*"$',
    "description": "Strong ETag returned by the latest full object read",
}
OBJECT_DATA_DESCRIPTION = (
    f"Use {SCHEMA_TOOL_NAME} for required paths, constraints, references, forbidden "
    "secret keys and examples. Include all required nested data."
)
ASSET_STATE_DESCRIPTION = (
    "Assets only (" + ", ".join(sorted(ASSET_KINDS)) + "). "
    f"Otherwise omit or null; see {SCHEMA_TOOL_NAME}."
)
OBJECT_WRITE_SCHEMA: JSON = {
    "type": "object",
    "required": ["id", "kind", "label"],
    "properties": {
        "id": {
            "type": "string",
            "maxLength": MAX_OBJECT_ID_LENGTH,
            "pattern": "^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?$",
        },
        "kind": {
            "type": "string",
            "enum": list(ALL_OBJECT_KINDS),
        },
        "label": {"type": "string", "minLength": 1, "maxLength": OBJECT_LABEL_MAX_LENGTH},
        "status": {
            "type": "string",
            "enum": ["active", "inactive", "deleted"],
            "default": "active",
        },
        "lifecycle": {
            "type": ["string", "null"],
            "enum": ["planned", "active", "retired", None],
            "description": ASSET_STATE_DESCRIPTION,
        },
        "health": {
            "type": ["string", "null"],
            "enum": ["unknown", "healthy", "degraded", "down", "maintenance", None],
            "description": ASSET_STATE_DESCRIPTION,
        },
        "summary": {"type": ["string", "null"]},
        "data": {
            "type": "object",
            "default": {},
            "description": OBJECT_DATA_DESCRIPTION,
        },
        "provenance": {"type": "object"},
    },
    "additionalProperties": False,
}
DEVICE_WRITE_SCHEMA: JSON = {
    **OBJECT_WRITE_SCHEMA,
    "properties": {
        **OBJECT_WRITE_SCHEMA["properties"],
        "kind": {"type": "string", "const": "device"},
    },
}
CREDENTIAL_REFERENCE_WRITE_SCHEMA: JSON = {
    **OBJECT_WRITE_SCHEMA,
    "properties": {
        **OBJECT_WRITE_SCHEMA["properties"],
        "kind": {"type": "string", "const": "credential_reference"},
    },
}
# Every object write intent points at one canonical projection instead of
# carrying its own copy of the kind-specific data rules. The accepted kinds and
# parent kinds are derived from the same domain relationship registry the
# commands enforce.
_PLACEMENT_RULE = RELATIONSHIP_RULES["hosts"]
_ATTACHMENT_RULE = RELATIONSHIP_RULES["attached_to"]
CHILD_WRITE_KINDS: tuple[str, ...] = tuple(
    kind for kind in ALL_OBJECT_KINDS if kind in _PLACEMENT_RULE.to_kinds
)
ATTACHED_DEVICE_KINDS: tuple[str, ...] = ("device",)
SERVICE_CREDENTIAL_REFERENCE_TOOL = "blockwart.create_service_credential_reference"
SERVICE_CREDENTIAL_REFERENCE_KINDS: tuple[str, ...] = ("credential_reference",)
WRITE_INTENT_TOOLS: tuple[str, ...] = (
    "blockwart.create_child",
    "blockwart.create_root",
    "blockwart.update_object",
    "blockwart.create_attached_device",
    SERVICE_CREDENTIAL_REFERENCE_TOOL,
)
# How each write intent creates or changes an object, and which authority it
# needs. Placement-child creation, disconnected-root creation, and service-bound
# credential-reference creation are three different delegations, so the
# published contract names each one instead of leaving a client to tell them
# apart from denials. Roles are derived from the same domain registry the
# policy enforces.
_INTENT_CREATION_PATHS: dict[str, str | None] = {
    "blockwart.create_child": "placement_child",
    "blockwart.create_root": "disconnected_root",
    "blockwart.update_object": None,
    "blockwart.create_attached_device": "attached_device",
    SERVICE_CREDENTIAL_REFERENCE_TOOL: "service_bound_reference",
}
_INTENT_OBJECT_PERMISSIONS: dict[str, tuple[Permission, str] | None] = {
    "blockwart.create_child": (Permission.CREATE_CHILD, "parent_id"),
    "blockwart.create_root": None,
    "blockwart.update_object": (Permission.WRITE, "object_id"),
    "blockwart.create_attached_device": (Permission.CREATE_CHILD, "parent_id"),
    SERVICE_CREDENTIAL_REFERENCE_TOOL: (
        Permission.CREATE_CREDENTIAL_REFERENCE,
        "service_id",
    ),
}
SERVICE_CREDENTIAL_REFERENCE_LINK: JSON = {
    "object_argument": "service_id",
    "object_kinds": ["service"],
    "selector_argument": "access_method_index",
    "path": "access_methods[].credential_references",
}
# The read-only preview of a full-object update. It is not a write intent,
# so it never appears in the describe_schema write-intent projection, but its
# rejected arguments use the same field-accurate contract as the update it
# previews.
PREVIEW_TOOLS: tuple[str, ...] = ("blockwart.preview_object_update",)
# The narrow rename contract. Neither tool carries an object document, so
# neither appears in the describe_schema write-intent projection, but their
# rejected arguments stay field-accurate like every other command contract.
RENAME_TOOLS: tuple[str, ...] = (
    "blockwart.preview_object_rename",
    "blockwart.rename_object",
)
RELATIONSHIP_TOOLS: tuple[str, ...] = (
    "blockwart.create_relationship",
    "blockwart.delete_relationship",
)
# Tools whose rejected arguments are published as field-accurate details on the
# canonical violation contract.
FIELD_ACCURATE_TOOLS: tuple[str, ...] = (
    *WRITE_INTENT_TOOLS,
    *PREVIEW_TOOLS,
    *RENAME_TOOLS,
    "blockwart.service_version",
    *RELATIONSHIP_TOOLS,
    "blockwart.save_project_record",
)
# The read tools whose rejected page size publishes one narrowly scoped
# field-accurate detail. Every other rejected read argument keeps the opaque
# invalid_arguments shape, so no other input is described or echoed.
RELATION_TYPE_FIELD = "relation_type"
SEARCH_LIMIT_TOOLS: tuple[str, ...] = ("blockwart.search", "blockwart.get_context")
# Tools whose arguments carry canonical relationship paths.
RELATIONSHIP_ARGUMENT_TOOLS: tuple[str, ...] = (
    *RELATIONSHIP_TOOLS,
    "blockwart.create_attached_device",
)
RELATIONSHIP_METADATA_DESCRIPTION = (
    f"Use {SCHEMA_TOOL_NAME} for allowed metadata and constraints by relation_type."
)
# Both the accepted relationship vocabulary and the type-dependent metadata
# contract are generated from the domain relationship registry, so the
# published tool schema cannot carry a second, drifting copy of either.
RELATIONSHIP_PROPERTIES: JSON = {
    "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
    "if_match": ETAG_SCHEMA,
    "from_ref": {"type": "string", "minLength": 3, "maxLength": 192},
    "relation_type": relation_type_json_schema(),
    "to_ref": {"type": "string", "minLength": 3, "maxLength": 192},
    "metadata": {
        **metadata_union_json_schema(),
        "default": {},
        "description": RELATIONSHIP_METADATA_DESCRIPTION,
    },
}
RELATIONSHIP_METADATA_CONDITIONS: list[JSON] = relationship_metadata_conditions()
# Top-level allOf/if/then collapses the consumer's argument signature to
# `unknown & ...`. Keep the published shape flat for agents and apply the
# registry-derived conditions in Blockwart's own validator before any write.
RELATIONSHIP_AGENT_INPUT_SCHEMA: JSON = {
    "type": "object",
    "properties": RELATIONSHIP_PROPERTIES,
    "required": ["object_id", "if_match", "from_ref", "relation_type", "to_ref"],
    "additionalProperties": False,
}
BATCH_OPERATION: JSON = {
    **RELATIONSHIP_AGENT_INPUT_SCHEMA,
    "properties": {k: v for k, v in RELATIONSHIP_PROPERTIES.items() if k != "if_match"},
    "required": ["object_id", "from_ref", "relation_type", "to_ref"],
}
RELATIONSHIP_VALIDATION_SCHEMA: JSON = {
    **RELATIONSHIP_AGENT_INPUT_SCHEMA,
    "allOf": RELATIONSHIP_METADATA_CONDITIONS,
}
RELATIONSHIP_DELETE_VALIDATION_SCHEMA: JSON = {
    **RELATIONSHIP_AGENT_INPUT_SCHEMA,
    "allOf": relationship_metadata_conditions(deleting=True),
}
ATTACHED_DEVICE_METADATA_SCHEMA: JSON = {
    **metadata_json_schema("attached_to"),
    "default": {},
    "description": (
        "Metadata of the created attached_to edge. It publishes exactly the "
        f"attached_to fields; see {SCHEMA_TOOL_NAME}."
    ),
}
# Only forward edge keys are filters, including the derived reference and
# record links. The direction argument controls reverse traversal.
GRAPH_RELATIONS = sorted(
    [
        *(f"catalog.{name}" for name in RELATIONSHIP_TYPES),
        *(f"project.{name}" for name in get_args(RelationIn.model_fields["relation"].annotation)),
        "catalog.references",
        "project.references",
        "project.contains",
        "project.evidence_binding",
        "project.parent",
    ]
)
GRAPH_QUERY_PROPERTIES: JSON = {
    "start_ref": {
        "type": "string",
        "pattern": RELATED_OBJECT_PATTERN,
        "maxLength": RELATED_OBJECT_MAX_LENGTH,
        "description": "Exact authorized catalog kind:id, for example host:abc.",
    },
    "record_id": {
        "type": "string",
        "minLength": 1,
        "maxLength": 36,
        "description": "Start at this record ID within the specified project.",
    },
    "direction": {
        "type": "string",
        "enum": ["outgoing", "incoming", "both", "impact"],
        "default": "outgoing",
    },
    "relations": {
        "type": "array",
        "items": {"type": "string", "enum": GRAPH_RELATIONS},
        "maxItems": 32,
        "description": "Canonical namespaced relation keys, even for incoming steps. Omit for all.",
    },
    "depth": {"type": "integer", "minimum": 1, "maximum": 4, "default": 2},
    "max_paths": {"type": "integer", "minimum": 1, "maximum": 256, "default": 256},
    "max_nodes": {"type": "integer", "minimum": 2, "maximum": 512, "default": 512},
    "timeout_ms": {"type": "integer", "minimum": 1, "maximum": 5000, "default": 2000},
}
DEVICE_GRAPH_PROPERTIES: JSON = {
    "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
}
NETWORK_TOPOLOGY_PROPERTIES: JSON = {
    "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
}
# The narrow rename contract carries the resource, the proposed label, and the
# precondition only. The label bound is the stored catalog bound, so the
# published tool schema cannot drift from the column it writes.
RENAME_PROPERTIES: JSON = {
    "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
    "new_label": {
        "type": "string",
        "minLength": 1,
        "maxLength": OBJECT_LABEL_MAX_LENGTH,
        "description": (
            "New label only; same validation as full update."
        ),
    },
    "if_match": ETAG_SCHEMA,
}
GRANT_ROLE_SCHEMA: JSON = {
    "type": "string",
    "enum": [
        "discoverer",
        "viewer",
        "renamer",
        "editor",
        "creator",
        "credential_reference_creator",
        "reference_content_reader",
        "reference_content_editor",
        "access_manager",
        "owner",
    ],
}
GRANT_SCOPE_SCHEMA: JSON = {
    "type": "string",
    "enum": ["self", "subtree", "responsibility"],
    "description": (
        "self covers only the anchor; subtree covers the anchor and canonical placement "
        "descendants. responsibility requires owner on host/system/service; includes "
        "Operations Runbooks, not credential ownership."
    ),
}

QUERY_FILTER_PROPERTIES: JSON = {
    "q": {
        "type": "string",
        "maxLength": SEARCH_TEXT_MAX_LENGTH,
        "description": (
            "Search ref, id, label, summary and allowed fields only; not raw data, provenance "
            "or imported boilerplate."
        ),
    },
    "match": {
        "type": "string",
        "enum": list(SEARCH_MATCH_MODES),
        "default": "normal",
        "description": (
            "normal weighted search, exact_ref for an exact canonical kind:id "
            "or exact id, or exact_label for an exact normalized label"
        ),
    },
    "operational_only": {
        "type": "boolean",
        "default": False,
        "description": (
            "Exclude inactive and deleted status, retired lifecycle, and the "
            "retired canonical Runbook and Project states"
        ),
    },
    "kind": {
        "type": "string",
        "enum": list(ALL_OBJECT_KINDS),
    },
    "parent": {"type": "string", "description": "Typed parent reference"},
    "ip": {"type": "string", "description": "Resolved exact IP address"},
    "port": {"type": "integer", "minimum": 1, "maximum": 65535},
    "endpoint_type": {"type": "string", "description": "Exact endpoint capability"},
    "protocol": {"type": "string", "description": "Exact application protocol"},
    "exposure": {
        "type": "string",
        "enum": ["loopback", "lan", "vpn", "internal", "public", "unknown"],
    },
    "status": {"type": "string", "enum": ["active", "inactive", "deleted"]},
    "runbook_status": {
        "type": "string",
        "enum": list(RUNBOOK_STATUSES),
        "description": "Exact canonical Runbook status",
    },
    "runbook_risk": {
        "type": "string",
        "enum": list(RUNBOOK_RISKS),
        "description": "Exact canonical Runbook risk level",
    },
    "project_category": {
        "type": "string",
        "enum": list(PROJECT_CATEGORIES),
        "description": "Exact canonical Project category",
    },
    "project_status": {
        "type": "string",
        "enum": list(PROJECT_STATUSES),
        "description": "Exact canonical Project status",
    },
    "related_object": {
        "type": "string",
        "maxLength": RELATED_OBJECT_MAX_LENGTH,
        "pattern": RELATED_OBJECT_PATTERN,
        "description": "Exact authorized kind:id Project or Runbook relationship target",
    },
    "lifecycle": {
        "type": "string",
        "enum": ["planned", "active", "retired"],
    },
    "health": {
        "type": "string",
        "enum": ["unknown", "healthy", "degraded", "down", "maintenance"],
    },
    "source_type": {
        "type": "string",
        "enum": ["unknown", "manual", "import", "discovery"],
    },
    "stale": {
        "type": "boolean",
        "description": "Exact computed freshness state",
    },
    "cursor": {"type": "string", "description": "Opaque v1 continuation cursor"},
    "sort": {
        "type": "string",
        "enum": ["id", "label", "kind", "relevance", "updated_at"],
        "default": "id",
        "description": (
            "relevance with q: exact ref/id, label, identity, domain fields, summary, then "
            "other allowed fields."
        ),
    },
    "direction": {
        "type": "string",
        "enum": ["asc", "desc"],
        "default": "asc",
    },
    "include_total": {"type": "boolean", "default": False},
}

# The closed read-projection arguments every agent read publishes. They are
# generated from the same domain contract the API enforces, so the tool schema
# cannot carry a second, drifting copy of the profile or field vocabulary.
READ_PROJECTION_PROPERTIES: JSON = {
    "projection": {
        "type": "string",
        "enum": list(PROJECTION_PROFILES),
        "default": "full",
        "description": PROJECTION_DESCRIPTION,
    },
    "fields": {
        "type": "array",
        "items": {"type": "string", "enum": list(PROJECTION_SECTIONS)},
        "uniqueItems": True,
        "maxItems": len(PROJECTION_SECTIONS),
        "description": FIELDS_DESCRIPTION,
    },
}
RECENT_COMMENTS_PROPERTY: JSON = {
    "type": "boolean",
    "description": RECENT_COMMENTS_DESCRIPTION,
}
# The closed sections of the generated write contract. A small write intent can
# request exactly the sections it needs instead of the complete contract.
SCHEMA_SECTIONS: tuple[str, ...] = (
    "object_fields",
    "write_intents",
    "minimal_example",
    "relationships",
    "errors",
)

def _inventory_schema() -> JSON:
    schema = InventoryPageQuery.model_json_schema()
    schema.pop("title", None)
    for field in schema["properties"].values():
        field.pop("title", None)
    # Omit an unused selector. Null is not a query string value.
    port = schema["properties"]["port"]
    schema["properties"]["port"] = next(s for s in port["anyOf"] if s["type"] == "integer")
    return schema


TOOLS: list[JSON] = [
    {
        "name": "blockwart.search",
        "description": (
            "Find search summaries, not full object details. Projection defaults to full. Use "
            "projection=compact with capability_sets for discovery, projection=context for "
            "more. Use get_context for details, search_workspaces for project content. "
            "Runbooks: runbook_status + related_object."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                **QUERY_FILTER_PROPERTIES,
                **READ_PROJECTION_PROPERTIES,
                "limit": {
                    "type": "integer",
                    "minimum": SEARCH_LIMIT_MIN,
                    "maximum": AGENT_SEARCH_LIMIT_MAX,
                    "default": 10,
                },
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_object_context",
        "description": (
            "Read one object's full authorized context when its id is known (bare object_id, not "
            "kind:id). Includes the strong ETag for if_match. For impact inspect visible "
            "incoming depends_on relationships; sources depend on this target. For credential "
            "metadata use visible fields only, not credential_safe. For project work follow with "
            "list_project_records."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "description": "Catalog object id"},
            },
            "required": ["object_id"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_object_contexts",
        "description": (
            "Read up to 20 known IDs in order. Projection defaults to full: "
            "get_object_context detail and strong ETag for readable objects. Discover-only: "
            "stubs; hidden and missing: same placeholder. Use projection=compact for identity "
            "and rights or projection=context for detail; both omit comments unless "
            "include_recent_comments is true. Search by attribute: get_context."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                **READ_PROJECTION_PROPERTIES,
                "include_recent_comments": RECENT_COMMENTS_PROPERTY,
                "max_result_bytes": {
                    "type": "integer", "minimum": MIN_RESULT_BYTES, "maximum": MAX_RESULT_BYTES,
                    "description": (
                        "Optional UTF-8 byte limit on the complete MCP result; "
                        "split oversized batches or request a narrower read."
                    ),
                },
                "object_ids": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 20,
                    "items": {
                        "type": "string",
                        "pattern": "^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?$",
                        "maxLength": 128,
                    },
                    "description": "Known object ids, deduplicated by first occurrence",
                },
            },
            "required": ["object_ids"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.list_comments",
        "description": (
            "List the authorized append-only comment timeline for one known object. "
            "Returns immutable Markdown or legacy plain-text source, never rendered HTML."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "cursor": {"type": "string", "maxLength": 2048},
                "include_total": {"type": "boolean", "default": False},
            },
            "required": ["object_id"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.list_projects",
        "description": (
            "Browse authorized projects by category/status with summary, next action and latest "
            "chronology activity. To resume one, read get_object_context for current "
            "instructions and list_project_records for work; chronology alone is not current "
            "state. Use projection=compact for triage and max_result_bytes for bounded pages."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "projection": {
                    "type": "string",
                    "enum": list(get_args(ProjectOverviewProjection)),
                    "default": "full",
                },
                "max_result_bytes": {
                    "type": "integer", "minimum": MIN_RESULT_BYTES, "maximum": MAX_RESULT_BYTES,
                    "description": (
                        "UTF-8 byte limit on the complete MCP result including the cursor. "
                        "Follow next_cursor even on short pages."
                    ),
                },
                "project_category": QUERY_FILTER_PROPERTIES["project_category"],
                "project_status": QUERY_FILTER_PROPERTIES["project_status"],
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                "cursor": {"type": "string", "maxLength": 2048},
                "sort": {
                    "type": "string",
                    "enum": ["last_activity", "label", "id"],
                    "default": "last_activity",
                },
                "direction": {
                    "type": "string",
                    "enum": ["asc", "desc"],
                    "default": "desc",
                },
                "include_total": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.list_project_chronology",
        "description": (
            "List one authorized Project's curated append-only professional chronology. "
            "Legacy Project comments are projected losslessly as note entries."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "cursor": {"type": "string", "maxLength": 2048},
                "include_total": {"type": "boolean", "default": False},
            },
            "required": ["object_id"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.list_audit_events",
        "description": (
            "List the immutable system audit timeline for one readable object in "
            "deterministic newest-first order. Operational comment content stays separate. "
            "Use projection=summary for bounded pages or part with event_id and optional "
            "cursor only; concatenate fragments in order before parsing the event JSON."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "projection": {"type": "string", "enum": list(get_args(AuditProjection))},
                "event_id": {"type": "integer", "minimum": 1, "maximum": MAX_AUDIT_EVENT_ID},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                "cursor": {"type": "string", "maxLength": 2048},
                "include_total": {"type": "boolean", "default": False},
            },
            "required": ["object_id"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.add_comment",
        "description": (
            "Append an immutable Markdown comment to an object with an MCP-audience service "
            "token and idempotency key. For project work use structured records; for discussion "
            "on one record use act_on_project_record with a comment action."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "body": {"type": "string", "minLength": 1, "maxLength": 4000},
                "idempotency_key": IDEMPOTENCY_KEY_SCHEMA,
            },
            "required": ["object_id", "body", "idempotency_key"],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.append_project_chronology",
        "description": (
            "Append typed historical Markdown with MCP service token and idempotency key. "
            "Does not update canonical state. Record tasks, decisions and evidence "
            "separately."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "kind": {"type": "string", "enum": list(PROJECT_CHRONOLOGY_KINDS)},
                "body": {"type": "string", "minLength": 1, "maxLength": 4000},
                "idempotency_key": IDEMPOTENCY_KEY_SCHEMA,
            },
            "required": ["object_id", "kind", "body", "idempotency_key"],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_context",
        "description": (
            "Search by attributes with sanitized details in one call. Known ID: "
            "get_object_context. Projection defaults to full; write only from readable full "
            "data with strong ETag. Use projection=compact for discovery or "
            "projection=context for details (include_recent_comments overrides preview). "
            "Runbooks: kind=runbook, runbook_status and related_object=kind:id; verify scope "
            "and risk."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                **QUERY_FILTER_PROPERTIES,
                **READ_PROJECTION_PROPERTIES,
                "include_recent_comments": RECENT_COMMENTS_PROPERTY,
                "limit": {
                    "type": "integer",
                    "minimum": SEARCH_LIMIT_MIN,
                    "maximum": CONTEXT_LIMIT_MAX,
                    "default": 5,
                },
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_attention",
        "description": (
            "List authorized catalog issues by severity, with reasons and links. No probes or "
            "source reads. Maintenance suppresses observed incidents; excludes planned, "
            "retired and finished items. Stale or missing evidence never means healthy."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": list(ATTENTION_CATEGORY_VALUES),
                },
                "severity": {
                    "type": "string",
                    "enum": list(ATTENTION_SEVERITY_VALUES),
                },
                "reason_code": {
                    "type": "string",
                    "enum": list(ATTENTION_REASON_VALUES),
                },
                "signal_state": {
                    "type": "string",
                    "enum": ["current", "stale", "unknown"],
                },
                "kind": {"type": "string", "enum": list(ALL_OBJECT_KINDS)},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                "cursor": {"type": "string", "maxLength": 2048},
                "direction": {
                    "type": "string",
                    "enum": ["asc", "desc"],
                    "default": "asc",
                },
                "include_total": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_activity",
        "description": (
            "Read visible catalog events newest first with detail paths. No probes or push. "
            "Excludes hidden and deleted objects. Grant or role changes invalidate cursors. "
            "include_total: exact or null with total_status=budget_exhausted."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {
                    "type": "string",
                    "description": "Only events at or after this RFC3339 timestamp.",
                },
                "event_type": {
                    "type": "string",
                    "enum": list(ACTIVITY_EVENT_TYPES),
                },
                "kind": {"type": "string", "enum": list(ALL_OBJECT_KINDS)},
                "parent": {
                    "type": "string",
                    "description": "Include only the placement subtree of this object id.",
                },
                "object_id": {
                    "type": "string",
                    "description": "Include only events of this exact object id.",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                "cursor": {"type": "string", "maxLength": 2048},
                "direction": {
                    "type": "string",
                    "enum": ["asc", "desc"],
                    "default": "desc",
                },
                "include_total": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_source_coverage",
        "description": (
            "Read the digest-bound inventory snapshot, not files. Default mapped: visible "
            "objects only. Platform admins can use all for source-only gaps."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "minLength": 1, "maxLength": 512},
                "classification": {
                    "type": "string",
                    "enum": list(SOURCE_CLASSIFICATIONS),
                },
                "state": {"type": "string", "enum": list(COVERAGE_STATES)},
                "target_kind": {"type": "string", "enum": list(ALL_OBJECT_KINDS)},
                "scope": {
                    "type": "string",
                    "enum": ["mapped", "all"],
                    "default": "mapped",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                "cursor": {"type": "string", "maxLength": 2048},
                "direction": {
                    "type": "string",
                    "enum": ["asc", "desc"],
                    "default": "asc",
                },
                "include_total": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": SCHEMA_TOOL_NAME,
        "description": (
            "Read the write contract, not live permissions or project record schemas. Before "
            "object creation or update, scope by kind, write_intent (e.g. "
            "blockwart.update_object) and sections=[object_fields, write_intents, "
            "minimal_example] for fields, examples and required authority. Before creating or "
            "deleting a relationship use relation_type and sections=[relationships, errors] for "
            "direction, endpoint rules, metadata and rejections. Omit filters only for the full "
            "registry."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": list(ALL_OBJECT_KINDS),
                    "description": (
                        "Restrict the contract to exactly one object kind and the "
                        "relationship types that accept it as an endpoint"
                    ),
                },
                "write_intent": {
                    "type": "string",
                    "enum": list(WRITE_INTENT_TOOLS),
                    "description": (
                        "Restrict the published write intents to exactly this one "
                        "tool; every other intent contract and example is omitted"
                    ),
                },
                "relation_type": {
                    "type": "string",
                    "enum": list(RELATIONSHIP_TYPES),
                    "description": (
                        "Exact relationship; requires relationships section. If kind given, "
                        "it must be a valid endpoint kind."
                    ),
                },
                "sections": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(SCHEMA_SECTIONS)},
                    "uniqueItems": True,
                    "maxItems": len(SCHEMA_SECTIONS),
                    "description": (
                        "Default all: object_fields, write_intents, minimal_example, "
                        "relationships and errors."
                    ),
                },
            },
            "additionalProperties": False,
        },
        "annotations": CONTRACT_ANNOTATIONS,
    },
    {
        "name": "blockwart.create_child",
        "description": (
            "Create one authorized placement child in a single agent call. Returns the object, "
            "typed parent, exact hosts relationship, Owner/self assignment, revision, ETag, "
            f"and idempotency status. Build object.data from {SCHEMA_TOOL_NAME}."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "parent_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "idempotency_key": IDEMPOTENCY_KEY_SCHEMA,
                "object": OBJECT_WRITE_SCHEMA,
            },
            "required": ["parent_id", "idempotency_key", "object"],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.create_root",
        "description": (
            "Create a disconnected root with an active MCP service token and idempotency "
            "key. Requires catalog_owner or, only for object.kind=project, project_creator "
            "(no global rights). No catalog role change. Returns Owner/self, revision, "
            f"ETag and replay status. Use {SCHEMA_TOOL_NAME}."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "idempotency_key": IDEMPOTENCY_KEY_SCHEMA,
                "object": OBJECT_WRITE_SCHEMA,
            },
            "required": ["idempotency_key", "object"],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.update_object",
        "description": (
            "Full replacement, not a patch. Read full context, check capabilities and preserve "
            "unrelated writable fields per blockwart.describe_schema. Pass the current strong "
            "ETag unchanged as if_match. On conflict re-read and reconcile; never overwrite "
            "blindly. Verify by reading back. For label only use rename_object; for project work "
            "use records. On credential_reference, write changes metadata; "
            "write_reference_content changes protected data.reference with unchanged metadata "
            "and grants no read. Omitted protected content is preserved."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "if_match": ETAG_SCHEMA,
                "if_links_match": {
                    "type": "string",
                    "pattern": "^[a-f0-9]{64}$",
                    "description": (
                        "Pass links_tag from the same full object read when removing or "
                        "replacing project or runbook links."
                    ),
                },
                "object": OBJECT_WRITE_SCHEMA,
            },
            "required": ["object_id", "if_match", "object"],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.preview_object_update",
        "description": (
            "Preview update_object with identical inputs. Returns redacted diff, no-op, base "
            "and expected revisions/ETags and digest. No write or reservation; concurrent "
            "changes invalidate if_match."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "if_match": ETAG_SCHEMA,
                "if_links_match": {
                    "type": "string",
                    "pattern": "^[a-f0-9]{64}$",
                    "description": (
                        "Pass links_tag from the same full object read when removing or "
                        "replacing project or runbook links."
                    ),
                },
                "object": OBJECT_WRITE_SCHEMA,
            },
            "required": ["object_id", "if_match", "object"],
            "additionalProperties": False,
        },
        # Requires effective write on the exact object, but changes nothing.
        "annotations": PREVIEW_WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.service_version",
        "description": (
            "Only data.service_information.running_version. Read first; preview and apply "
            "require write, the same strong object if_match and running_version (nonblank "
            "string or null to clear). Preview includes provenance; no reservation. "
            "On conflict re-read. No deployment or checks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": MAX_OBJECT_ID_LENGTH},
                "action": {"type": "string", "enum": ["read", "preview", "apply"]},
                "if_match": {**ETAG_SCHEMA, "description": "Strong ETag from read"},
                **V1ServiceVersionIn.model_json_schema()["properties"],
            },
            "required": ["object_id", "action"],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.preview_object_rename",
        "description": (
            "Preview rename_object with identical inputs. Requires rename, not write. Returns "
            "diff, no-op, base and expected revisions/ETags and digest. No write or "
            "reservation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": RENAME_PROPERTIES,
            "required": ["object_id", "new_label", "if_match"],
            "additionalProperties": False,
        },
        # Requires effective rename on the exact object, but changes nothing.
        "annotations": PREVIEW_WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.rename_object",
        "description": (
            "Change only the label with rename permission and current strong ETag. Same "
            "label: changed=false, revision unchanged. For other fields use update_object."
        ),
        "inputSchema": {
            "type": "object",
            "properties": RENAME_PROPERTIES,
            "required": ["object_id", "new_label", "if_match"],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.delete_object",
        "description": (
            "Delete one unreferenced object only with explicit authorization and its current "
            "strong ETag. To remove just a link use delete_relationship instead. Stop on "
            "conflict or reference blockers."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "if_match": ETAG_SCHEMA,
            },
            "required": ["object_id", "if_match"],
            "additionalProperties": False,
        },
        "annotations": DELETE_ANNOTATIONS,
    },
    {
        "name": "blockwart.relationship_batch",
        "description": (
            "Preview 1-32 explicit relationship upserts between readable objects. "
            "Review all outcomes and ETags. Apply the same ordered operations with "
            "preview_digest atomically. No deletes; on uncertainty read back before retry."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["preview", "apply"]},
                "operations": {"type": "array", "items": BATCH_OPERATION,
                               "minItems": 1, "maxItems": 32},
                "preview_digest": {"type": "string", "pattern": "^[a-f0-9]{64}$", "maxLength": 64},
            },
            "additionalProperties": False,
            "required": ["action", "operations"],
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.create_relationship",
        "description": (
            "Create or replace a directed relationship. Check endpoints and type-specific "
            f"metadata with {SCHEMA_TOOL_NAME}. Same canonical metadata: changed=false. "
            "Returns edge and revision."
        ),
        "inputSchema": RELATIONSHIP_AGENT_INPUT_SCHEMA,
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.delete_relationship",
        "description": (
            "Delete an authorized relationship from the current object revision. It "
            "matches the exact from_ref, relation_type, and to_ref triplet and never "
            f"depends on stored metadata. Call {SCHEMA_TOOL_NAME} for the accepted "
            "relationship types."
        ),
        "inputSchema": RELATIONSHIP_AGENT_INPUT_SCHEMA,
        "annotations": DELETE_ANNOTATIONS,
    },
    {
        "name": "blockwart.create_attached_device",
        "description": (
            "Create a device and attach it to a parent endpoint in a single agent call. Returns "
            "the device, typed parent, exact attached_to relationship and metadata, Owner/self "
            "assignment, revision, ETag, and idempotency status. Build device.data from "
            f"{SCHEMA_TOOL_NAME}."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "parent_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "idempotency_key": IDEMPOTENCY_KEY_SCHEMA,
                "device": DEVICE_WRITE_SCHEMA,
                "metadata": ATTACHED_DEVICE_METADATA_SCHEMA,
            },
            "required": ["parent_id", "idempotency_key", "device"],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": SERVICE_CREDENTIAL_REFERENCE_TOOL,
        "description": (
            "Atomically append new reference metadata to one service access method using "
            "if_match and an idempotency key. Requires create_credential_reference on the "
            "service (credential_reference_creator, owner or catalog_owner); create_child, "
            "create_root or write alone is insufficient. No placement, edge, secret values "
            f"or system access. Returns Owner/self, link and both ETags. Use {SCHEMA_TOOL_NAME}."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "service_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "access_method_index": {
                    "type": "integer",
                    "minimum": 0,
                    "description": (
                        "Zero-based position of the target entry in data.access_methods "
                        "of the service read that returned if_match"
                    ),
                },
                "if_match": ETAG_SCHEMA,
                "idempotency_key": IDEMPOTENCY_KEY_SCHEMA,
                "credential_reference": CREDENTIAL_REFERENCE_WRITE_SCHEMA,
            },
            "required": [
                "service_id",
                "access_method_index",
                "if_match",
                "idempotency_key",
                "credential_reference",
            ],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.query_graph",
        "description": (
            "Trace bounded paths through authorized catalog and project links. Use "
            "direction=impact for potential impact from documented dependencies, not "
            "observed faults or live reachability. Check truncated for incomplete results. "
            "For IP routing use get_network_path."
        ),
        "inputSchema": {
            "type": "object",
            "properties": GRAPH_QUERY_PROPERTIES,
            "required": ["start_ref"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_device_graph",
        "description": (
            "Inspect the authorized attached_to graph and link metadata for a device or "
            "parent. For service dependencies inspect relationships in get_object_context "
            "instead."
        ),
        "inputSchema": {
            "type": "object",
            "properties": DEVICE_GRAPH_PROPERTIES,
            "required": ["object_id"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_inventory",
        "description": (
            "List readable active assets by household role, room, site or network. "
            "Use inventory=endpoints with exposure=public for outside-in documentation. "
            "All endpoint filters match one row. Proxy candidates are not verified routes. "
            "For a source's routes use get_network_path. Follow next_offset until null."
        ),
        "inputSchema": _inventory_schema(),
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_network_topology",
        "description": (
            "Inspect authorized direct or inherited network paths and link metadata, not "
            "operational dependencies or live reachability. For service impact use "
            "get_object_context."
        ),
        "inputSchema": {
            "type": "object",
            "properties": NETWORK_TOPOLOGY_PROPERTIES,
            "required": ["object_id"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_network_path",
        "description": (
            "Read visible direct or inherited interface memberships and documented routes "
            "for this exact source. Omit destination for inventory, or supply an IP address "
            "to return the longest matching prefix and any equally specific alternatives. "
            "Routes are not inherited. No live reachability check."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                **NETWORK_TOPOLOGY_PROPERTIES,
                "destination": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 45,
                    "description": "Unscoped IPv4 or IPv6 address, not a CIDR or hostname.",
                },
            },
            "required": ["object_id"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_object_access",
        "description": (
            "Inspect direct grants, effective permissions and Owner coverage before and after a "
            "grant change. Distinguish inherited access from direct grants. To find a grantee on "
            "this object use search_principals."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
            },
            "required": ["object_id"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.search_principals",
        "description": (
            "Find an active grantee for one object in the minimized access-management view. "
            "Confirm the exact principal before changing grants; this is not the platform-admin "
            "directory."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "query": {"type": "string", "minLength": 2, "maxLength": 100},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 20},
            },
            "required": ["object_id", "query"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.list_admin_principals",
        "description": (
            "List users and agents for an explicit platform-admin principal; "
            "never returns credential values."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "maxLength": 100},
                "principal_type": {
                    "type": "string",
                    "enum": ["human", "service_account"],
                },
                "active": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 100},
                "cursor": {"type": "string", "maxLength": 2048},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.get_admin_principal",
        "description": (
            "Get one admin-authorized principal and only its actor-manageable "
            "object assignments; never returns secrets."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "projection": {
                    "type": "string", "enum": ["full", "metadata"], "default": "full",
                    "description": (
                        "metadata: identity and global authority only. For grants use "
                        "list_admin_principal_assignments."
                    ),
                },
                "principal_id": {"type": "string", "minLength": 1, "maxLength": 36},
            },
            "required": ["principal_id"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.list_own_direct_grants",
        "description": (
            "List only the authenticated caller's own direct grants (role, scope, "
            "target kind and target id) across catalog objects and projects; "
            "cursor-paginated, never accepts a principal id."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "role": GRANT_ROLE_SCHEMA,
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 100},
                "cursor": {"type": "string", "minLength": 1, "maxLength": 2048},
            },
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.list_admin_principal_assignments",
        "description": (
            "Page one admin-authorized principal's actor-manageable direct grants "
            "or individual effective grant sources. An object can repeat across "
            "pages; use next_cursor until null. "
            "get_admin_principal remains available for existing callers."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "principal_id": {"type": "string", "minLength": 1, "maxLength": 36},
                "assignment_type": {
                    "type": "string",
                    "enum": ["direct", "effective"],
                    "default": "effective",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
                "cursor": {"type": "string", "maxLength": 2048},
            },
            "required": ["principal_id"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.preview_grant_scope",
        "description": (
            "Preview grant coverage and, with an optional role, its permissions. "
            "Reference content roles require a credential_reference with self scope."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "scope": GRANT_SCOPE_SCHEMA,
                "role": GRANT_ROLE_SCHEMA,
            },
            "required": ["object_id", "scope"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "blockwart.create_grant",
        "description": (
            "Create one authorized direct object grant using the current ETag. "
            "For full Owner rights on a host or system and its placed descendants, "
            "preview owner/subtree with blockwart.preview_grant_scope, then pass "
            "role=owner and scope=subtree explicitly. Use owner/self for object-only "
            "ownership; do not use responsibility unless broader operational reach "
            "is intended."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "principal_id": {"type": "string", "minLength": 1, "maxLength": 36},
                "role": GRANT_ROLE_SCHEMA,
                "scope": GRANT_SCOPE_SCHEMA,
                "if_match": ETAG_SCHEMA,
            },
            "required": ["object_id", "principal_id", "role", "scope", "if_match"],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.update_grant",
        "description": (
            "Change a direct grant's role and scope using its anchor object's current ETag. "
            "Check get_object_access and preview_grant_scope first. Verify effective access "
            "afterwards."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "grant_id": {"type": "integer", "minimum": 1},
                "role": GRANT_ROLE_SCHEMA,
                "scope": GRANT_SCOPE_SCHEMA,
                "if_match": ETAG_SCHEMA,
            },
            "required": ["object_id", "grant_id", "role", "scope", "if_match"],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
    {
        "name": "blockwart.revoke_grant",
        "description": (
            "Revoke one direct grant with its anchor object's current ETag and Owner guards. "
            "Check get_object_access before and after: other sources can still confer access."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "grant_id": {"type": "integer", "minimum": 1},
                "if_match": ETAG_SCHEMA,
            },
            "required": ["object_id", "grant_id", "if_match"],
            "additionalProperties": False,
        },
        "annotations": DELETE_ANNOTATIONS,
    },
    {
        "name": "blockwart.adopt_ownerless_object",
        "description": (
            "Assign the first direct Owner/self grant to an object that no active "
            "direct or inherited Owner reaches, using the current ETag. Only an "
            "active catalog owner may call it; it refuses once any Owner coverage "
            "exists. Read owner_coverage via blockwart.get_object_access first."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "principal_id": {"type": "string", "minLength": 1, "maxLength": 36},
                "if_match": ETAG_SCHEMA,
            },
            "required": ["object_id", "principal_id", "if_match"],
            "additionalProperties": False,
        },
        "annotations": WRITE_ANNOTATIONS,
    },
]
# Record payload schemas are generated from the same models as REST and the UI.
TOOLS.extend(
    [
        {
            "name": "blockwart.list_project_records",
            "description": (
                "List authorized project records before creating. kind=item for work; pages "
                "are narrative. Filter item_type or blocked; follow next_cursor. Get one via "
                "get_project_record; change via act_on_project_record."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "object_id": {"type": "string", "minLength": 1},
                    "kind": {"type": "string", "enum": ["item", "page", "access"]},
                    "status": {
                        "type": "string",
                        "enum": ["open", "in_progress", "blocked", "done"],
                    },
                    "item_type": {"type": "string", "enum": ["task", "question", "blocker"]},
                    "overdue": {"type": "boolean"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                    "cursor": {"type": "string", "maxLength": 2048},
                },
                "required": ["object_id", "kind"],
                "additionalProperties": False,
            },
            "annotations": READ_ONLY_ANNOTATIONS,
        },
        {
            "name": "blockwart.save_project_record",
            "description": (
                "Create one structured record after checking list_project_records. Use kind=item "
                "with item_type=task, requirement, question, blocker, decision or evidence; "
                "kind=page for narrative knowledge. Evidence needs a requirement revision, "
                "criteria and real proof; ask for missing facts. Requires project write, current "
                "project ETag as if_match and a unique idempotency key (reuse for identical "
                "retries). record_id means full replacement of original fields; prefer "
                "act_on_project_record for edits. New credential references need "
                "create_credential_reference, existing ones need read. Metadata only, never "
                "secrets. No legacy list migration. "
                "kind=research_link: omit record_id; cite or promote a source version to "
                "home_record_id or (promote only) new_task_title. Preview by default; set "
                "preview=false only to commit."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "object_id": {"type": "string", "minLength": 1},
                    "record_id": {"type": "string", "minLength": 1, "maxLength": 36},
                    "record": SAVE_RECORD_ADAPTER.json_schema(),
                    "if_match": {"type": "string", "pattern": '^"rev-[1-9][0-9]*"$'},
                    "idempotency_key": PROJECT_IDEMPOTENCY_KEY_SCHEMA,
                },
                "required": ["object_id", "record", "if_match", "idempotency_key"],
                "additionalProperties": False,
            },
            "annotations": WRITE_ANNOTATIONS,
        },
        {
            "name": "blockwart.list_project_record_history",
            "description": (
                "Read immutable versions of an authorized project record, newest first, with "
                "author and status history."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "object_id": {"type": "string", "minLength": 1},
                    "record_id": {"type": "string", "minLength": 1, "maxLength": 36},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                    "cursor": {"type": "string", "maxLength": 2048},
                },
                "required": ["object_id", "record_id"],
                "additionalProperties": False,
            },
            "annotations": READ_ONLY_ANNOTATIONS,
        },
        {
            "name": "blockwart.search_workspaces",
            "description": (
                "Find current items, pages and chronology across readable projects. Bounded "
                "excerpts and links, ordered by project, kind and record ID. No "
                "access/repository records, credentials, extensions or history versions. Not "
                "catalog search."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "q": {"type": "string", "minLength": 1, "maxLength": 200},
                    "project_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "kind": {"type": "string", "enum": ["item", "page", "chronology"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                    "cursor": {"type": "string", "maxLength": 2048},
                },
                "required": ["q"],
                "additionalProperties": False,
            },
            "annotations": READ_ONLY_ANNOTATIONS,
        },
        {
            "name": "blockwart.search_project_workspace",
            "description": (
                "Search all curated project fields, current items/pages/access metadata and the "
                "complete chronology within one authorized project. Credential locations and "
                "secret values are not indexed."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "object_id": {"type": "string", "minLength": 1},
                    "q": {"type": "string", "minLength": 1, "maxLength": 200},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                    "cursor": {"type": "string", "maxLength": 2048},
                },
                "required": ["object_id", "q"],
                "additionalProperties": False,
            },
            "annotations": READ_ONLY_ANNOTATIONS,
        },
    ]
)


# New targeted actions deliberately use record ETags, not a stale project ETag.
# Old full-replacement tools retain their original concurrency semantics.
for _name, _description, _properties, _required in [
    (
        "get_project_record",
        (
            "Read by UUID or stable short code within the project. Use record_etag unchanged as "
            "if_match for act_on_project_record, not save_project_record. Check existing "
            "relations before patching and read back to verify. "
            "Set link_direction to list research links instead; only then use limit "
            "(default 20), cursor or version."
        ),
        {
            "record_id": {"type": "string", "minLength": 1},
            "link_direction": {"type": "string", "enum": list(get_args(LinkDirection))},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            "cursor": {"type": "string", "maxLength": 2048},
            "version": {"type": "integer", "minimum": 1, "maximum": 2147483647},
        },
        ["record_id"],
    ),
    (
        "get_project_overview",
        (
            "Check requirement coverage, exceptions and legacy authority before evaluating "
            "progress. Task completion is not requirement verification or use-case acceptance. "
            "For individual work items use list_project_records."
        ),
        {},
        [],
    ),
    (
        "list_project_record_events",
        "Page task-specific discussion and assessment events, not chronology.",
        {
            "record_id": {"type": "string", "minLength": 1},
            "kind": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            "cursor": {"type": "string", "maxLength": 2048},
        },
        ["record_id"],
    ),
    (
        "act_on_project_record",
        (
            "Edit an existing record with its record_etag as if_match (not project ETag) and an "
            "idempotency key per action. Patch only changed fields; preserve existing relations "
            "when adding blocked_by (task to blocker) or informed_by (task to versioned "
            "evidence) using UUIDs. On stale revision re-read and reconcile. Comment, assess, "
            "reuse_evidence and opt-in GET-only sync_github are separate actions. No automatic "
            "acceptance."
        ),
        {
            "record_id": {"type": "string", "minLength": 1},
            "action": ProjectActionIn.model_json_schema(),
            "if_match": {"type": "string", "minLength": 1},
            "idempotency_key": PROJECT_IDEMPOTENCY_KEY_SCHEMA,
        },
        ["record_id", "action", "if_match", "idempotency_key"],
    ),
    (
        "import_project_legacy",
        (
            "Only on explicit request: copy one exact legacy list occurrence with its project "
            "ETag and idempotency key. Preserve the source and deduplicate imports. For new work "
            "use save_project_record instead."
        ),
        {
            "field": {"type": "string", "enum": ["open_questions", "blockers", "next_actions"]},
            "index": {"type": "integer", "minimum": 0},
            "text": {"type": "string", "minLength": 1, "maxLength": 4000},
            "if_match": {"type": "string", "pattern": '^"rev-[1-9][0-9]*"$'},
            "idempotency_key": PROJECT_IDEMPOTENCY_KEY_SCHEMA,
        },
        ["field", "index", "text", "if_match", "idempotency_key"],
    ),
]:
    _input = {
        "type": "object",
        "properties": {"object_id": {"type": "string", "minLength": 1}, **_properties},
        "required": ["object_id", *_required],
        "additionalProperties": False,
    }
    _action_defs = _input["properties"].get("action", {}).pop("$defs", None)
    if _action_defs:
        _input["$defs"] = _action_defs
    TOOLS.append(
        {
            "name": "blockwart." + _name,
            "description": _description,
            "inputSchema": _input,
            "annotations": WRITE_ANNOTATIONS
            if _name in {"act_on_project_record", "import_project_legacy"}
            else READ_ONLY_ANNOTATIONS,
        }
    )


for _tool in TOOLS:
    if _tool["name"] == "blockwart.list_project_records":
        _props = _tool["inputSchema"]["properties"]
        for _field, _literal in [
            ("kind", RecordKind),
            ("status", ItemStatus),
            ("item_type", ItemType),
        ]:
            _props[_field]["enum"] = list(_get_type_args(_literal))
        _props["priority"] = {"type": "string", "enum": ["low", "normal", "high", "urgent"]}
        _props["archived"] = {"type": "boolean"}
        _props["depends_on"] = {
            "type": "string",
            "minLength": 1,
            "maxLength": 36,
            "description": "Direct depends_on target UUID or short code within this project.",
        }
        _props["blocked"] = {
            "type": "boolean",
            "description": (
                "Filter effective blockers: blocked status, reason, or unresolved depends_on/"
                "blocked_by relations. Ordering-only precedes relations do not block."
            ),
        }


for _tool in TOOLS:
    if _tool["name"] == "blockwart.save_project_record":
        _record_schema = _tool["inputSchema"]["properties"]["record"]
        _tool["inputSchema"]["$defs"] = _record_schema.pop("$defs", {})


TOOLS.append({
    "name": "blockwart.credential_safe",
    "description": (
        "Only for explicitly requested safe operations, not provider or catalog metadata (use "
        "get_object_context). Requires current read_reference_content for read/history or "
        "write_reference_content for changes. Named string fields never enter catalog storage. "
        "Mutations require CAS; restore/undelete require a source version. Dispatched operations "
        "only reconcile; reconcile accepts its operation_id. No permanent destroy."
    ),
    "inputSchema": {
        "type": "object", "additionalProperties": False,
        "required": ["object_id", "action"],
        "properties": {
            "object_id": {"type": "string", "minLength": 1},
            "action": {"type": "string", "enum": [
                "read", "history", "write", "restore", "delete", "undelete", "reconcile",
            ]},
            "operation_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
            "cas": {"type": "integer", "minimum": 0, "maximum": 2147483646},
            "version": {"type": "integer", "minimum": 1, "maximum": 2147483647},
            "preset": {"type": "string", "enum": ["login", "token", "key", "other"]},
            "fields": {"type": "object", "maxProperties": 64,
                       "additionalProperties": {"type": "string", "maxLength": 65536}},
        },
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": True,
                    "idempotentHint": False, "openWorldHint": False},
})

TOOL_DEFINITIONS: dict[str, JSON] = {tool["name"]: tool for tool in TOOLS}


def local_contract_metadata(*, build_revision: str | None = None) -> JSON:
    """Return public wrapper build/contract metadata without using MCP transport."""
    return contract_metadata(
        TOOLS,
        build_revision=build_revision if build_revision is not None else Settings().build_revision,
    )


def describe_schema_payload(
    kind: str | None = None,
    *,
    write_intent: str | None = None,
    sections: list[str] | tuple[str, ...] | None = None,
    relation_type: str | None = None,
) -> JSON:
    """Project the canonical domain object and relationship registries for MCP clients.

    The payload is generated from `blockwart.domain.object_schema` and
    `blockwart.domain.relationships` on every call and contains no catalog data,
    credentials, or internal paths.

    `kind`, `write_intent`, and `sections` only ever remove published material.
    Omitting the new scopes keeps the historical payload byte-for-byte intact;
    a scoped payload echoes the resolved sections it actually contains.

    `relation_type` narrows only the `relationships` section to one registered
    type; the independent `errors` section is unaffected. An unknown
    type, a type that does not accept `kind`, or a `sections` selection that
    omits `relationships` is rejected with a detail located at `relation_type`;
    it never broadens or silently ignores the filter.
    """
    # The optional ``kind`` argument predates read projections. Retain the
    # exact historical payload whenever neither new scope is requested, so a
    # caller that has not adopted write-intent/section scoping sees no change.
    if write_intent is None and sections is None and relation_type is None:
        projection = object_schema_projection()
        if kind is not None:
            projection["kinds"] = [
                projected for projected in projection["kinds"] if projected["kind"] == kind
            ]
        return {
            **projection,
            "requested_kind": kind,
            "write_intents": _write_intents(kind),
            "relationships": relationship_projection(kind),
        }

    selected = _selected_schema_sections(sections)
    _validate_relation_type_scope(kind, relation_type, selected)
    projection = object_schema_projection()
    payload: JSON = {
        "version": projection["version"],
        "source": projection["source"],
        "requested_kind": kind,
        "requested_write_intent": write_intent,
        "sections": list(selected),
    }
    if relation_type is not None:
        payload["requested_relation_type"] = relation_type
    if "object_fields" in selected:
        for field in (
            "requirement_values",
            "object_status",
            "asset_kinds",
            "knowledge_kinds",
            "secret_policy",
        ):
            payload[field] = projection[field]
        payload["kinds"] = [
            _scoped_kind(projected, example="minimal_example" in selected)
            for projected in projection["kinds"]
            if kind in (None, projected["kind"])
        ]
    if "errors" in selected:
        payload["violation_policy"] = projection["violation_policy"]
        payload["relationship_errors"] = _relationship_errors(kind)
    if {"write_intents", "minimal_example"} & set(selected):
        payload["write_intents"] = _write_intents(
            kind,
            write_intent=write_intent,
            contract="write_intents" in selected,
            example="minimal_example" in selected,
        )
    if "relationships" in selected:
        payload["relationships"] = _relationships_without_errors(kind, relation_type)
    return payload


def _selected_schema_sections(
    sections: list[str] | tuple[str, ...] | None,
) -> tuple[str, ...]:
    """Return the requested contract sections in their published order."""
    if sections is None:
        return SCHEMA_SECTIONS
    requested = set(sections)
    unknown = requested - set(SCHEMA_SECTIONS)
    if unknown:
        raise ToolInputError("Tool arguments are invalid")
    return tuple(section for section in SCHEMA_SECTIONS if section in requested)


def _validate_relation_type_scope(
    kind: str | None,
    relation_type: str | None,
    selected: tuple[str, ...],
) -> None:
    """Reject a relation_type the resolved scope cannot honour, naming the field."""
    if relation_type is None:
        return
    if relation_type not in RELATIONSHIP_RULES:
        code = VIOLATION_VALUE_NOT_ALLOWED
    elif "relationships" not in selected:
        code = VIOLATION_FIELD_NOT_ALLOWED
    elif kind is not None and not relationship_type_accepts_kind(relation_type, kind):
        code = VIOLATION_VALUE_NOT_ALLOWED
    else:
        return
    raise ToolInputError(
        "Tool arguments are invalid",
        [public_detail(location=RELATION_TYPE_FIELD, code=code)],
    )


def _relationships_without_errors(kind: str | None, relation_type: str | None = None) -> JSON:
    """Return the relationship structure section without its error contract.

    A scoped `relationships` read describes types, directed endpoints, metadata
    shapes, and graph rules only. Rejection codes and metadata violation codes
    live exclusively under the independent `errors` section.
    """
    relationships = relationship_projection(kind, relation_type)
    relationships.pop("rejection_policy")
    for relationship_type in relationships["types"]:
        for metadata_field in relationship_type["metadata"]["fields"]:
            metadata_field.pop("violations")
    return relationships


def _relationship_errors(kind: str | None) -> JSON:
    """Return every published relationship error without its structural contract."""
    relationships = relationship_projection(kind)
    metadata_field_violations = []
    for relationship_type in relationships["types"]:
        fields = [
            {"name": field["name"], "violations": field["violations"]}
            for field in relationship_type["metadata"]["fields"]
        ]
        if fields:
            metadata_field_violations.append(
                {
                    "relation_type": relationship_type["relation_type"],
                    "fields": fields,
                }
            )
    return {
        "rejection_policy": relationships["rejection_policy"],
        "metadata_field_violations": metadata_field_violations,
    }


def _scoped_kind(projected: JSON, *, example: bool) -> JSON:
    """Drop the generated example of one kind unless it was asked for."""
    if example:
        return projected
    return {key: value for key, value in projected.items() if key != "minimal_example"}


def _write_intents(
    kind: str | None,
    *,
    write_intent: str | None = None,
    contract: bool = True,
    example: bool = True,
) -> list[JSON]:
    """Project the write intents that can create or change this kind.

    `write_intent` keeps exactly one tool, so preparing one small write never
    loads the arguments or examples of the other intents. `contract` and
    `example` follow the requested sections: an intent may publish only its
    identity and generated example when just `minimal_example` was asked for.
    """
    intents: list[JSON] = []
    for name, argument, kinds, arguments, relationship, parent_kinds in (
        (
            "blockwart.create_child",
            "object",
            CHILD_WRITE_KINDS,
            ("parent_id", "idempotency_key", "object"),
            _PLACEMENT_RULE.relation_type,
            sorted(_PLACEMENT_RULE.from_kinds),
        ),
        (
            "blockwart.create_root",
            "object",
            ALL_OBJECT_KINDS,
            ("idempotency_key", "object"),
            None,
            [],
        ),
        (
            "blockwart.update_object",
            "object",
            ALL_OBJECT_KINDS,
            ("object_id", "if_match", "object"),
            None,
            [],
        ),
        (
            "blockwart.create_attached_device",
            "device",
            ATTACHED_DEVICE_KINDS,
            ("parent_id", "idempotency_key", "device"),
            _ATTACHMENT_RULE.relation_type,
            sorted(_ATTACHMENT_RULE.to_kinds),
        ),
        (
            SERVICE_CREDENTIAL_REFERENCE_TOOL,
            "credential_reference",
            SERVICE_CREDENTIAL_REFERENCE_KINDS,
            (
                "service_id",
                "access_method_index",
                "if_match",
                "idempotency_key",
                "credential_reference",
            ),
            None,
            [],
        ),
    ):
        if write_intent is not None and name != write_intent:
            continue
        supported = [supported_kind for supported_kind in kinds if kind in (None, supported_kind)]
        if not supported:
            continue
        intent: JSON = {"tool": name, "kinds": supported}
        if contract:
            intent["object_argument"] = argument
            intent["required_arguments"] = list(arguments)
            intent["relation_type"] = relationship
            intent["parent_kinds"] = parent_kinds
            intent["creation_path"] = _INTENT_CREATION_PATHS[name]
            intent["authorization"] = _intent_authorization(name, supported)
            if name == "blockwart.update_object" and "credential_reference" in supported:
                intent["field_permissions"] = {
                    "kind": "credential_reference",
                    "protected_path": "data.reference",
                    "metadata_read": Permission.READ.value,
                    "metadata_write": Permission.WRITE.value,
                    "content_read": Permission.READ_REFERENCE_CONTENT.value,
                    "content_write": Permission.WRITE_REFERENCE_CONTENT.value,
                    "content_only_update": (
                        "write_reference_content permits changing protected content with "
                        "unchanged metadata; ordinary write does not permit changing "
                        "protected content. Omitted protected content is preserved."
                    ),
                    "response_visibility": (
                        "read_reference_content is required to return protected content, "
                        "including mutation responses, previews, and historical values; "
                        "write_reference_content does not imply read_reference_content."
                    ),
                }
            intent["reference_link"] = (
                dict(SERVICE_CREDENTIAL_REFERENCE_LINK)
                if name == SERVICE_CREDENTIAL_REFERENCE_TOOL
                else None
            )
        if example:
            intent["example"] = _write_intent_example(name, argument, supported[0])
        intents.append(intent)
    return intents


def _intent_authorization(name: str, kinds: list[str]) -> JSON:
    """Project the authority one write intent requires for the published kinds.

    An object permission is checked on the object named by `object_argument`
    and is carried by the listed grant roles and global catalog roles. Root
    creation is not an object permission, because a root has no object to hold
    one; it is published as the root kinds each catalog authority covers.
    """
    requirement = _INTENT_OBJECT_PERMISSIONS[name]
    if requirement is None:
        root_kinds = {
            role.value: covered
            for role, allowed in CATALOG_ROLE_ROOT_KINDS.items()
            if (covered := [kind for kind in kinds if allowed is None or kind in allowed])
        }
        return {
            "permission": None,
            "object_argument": None,
            "object_roles": [],
            "catalog_roles": sorted(root_kinds),
            "root_kinds": root_kinds,
        }
    permission, argument = requirement
    return {
        "permission": permission.value,
        "object_argument": argument,
        "object_roles": sorted(role.value for role in roles_for_permission(permission)),
        "catalog_roles": sorted(
            role.value
            for role, permissions in CATALOG_ROLE_PERMISSIONS.items()
            if permission in permissions
        ),
        "root_kinds": None,
    }


def _write_intent_example(name: str, argument: str, kind: str) -> JSON:
    example: JSON = {argument: minimal_object_example(kind)}
    idempotency_key = f"example-{name.split('.')[-1].replace('_', '-')}-0001"
    if name == "blockwart.update_object":
        return {
            "object_id": example[argument]["id"],
            "if_match": '"rev-1"',
            **example,
        }
    if name == "blockwart.create_root":
        return {"idempotency_key": idempotency_key, **example}
    if name == SERVICE_CREDENTIAL_REFERENCE_TOOL:
        return {
            "service_id": "example-service",
            "access_method_index": 0,
            "if_match": '"rev-1"',
            "idempotency_key": idempotency_key,
            **example,
        }
    parent_kind = "host" if name == "blockwart.create_child" else "system"
    intent_example: JSON = {
        "parent_id": f"example-{parent_kind}",
        "idempotency_key": idempotency_key,
        **example,
    }
    if name == "blockwart.create_attached_device":
        intent_example["metadata"] = {"link_kind": "ethernet"}
    return intent_example


WRITE_INTENT_OBJECT_ARGUMENTS: dict[str, str] = {
    intent["tool"]: intent["object_argument"] for intent in _write_intents(None)
}
# Published tool-argument keywords mapped onto the same domain violation
# catalog the API projects. An unmapped keyword stays generic instead of
# publishing an unreviewed code.
_ARGUMENT_VIOLATIONS: dict[str, str] = {
    "additionalProperties": VIOLATION_FIELD_NOT_ALLOWED,
    "const": VIOLATION_VALUE_NOT_CONSTANT,
    "enum": VIOLATION_VALUE_NOT_ALLOWED,
    "exclusiveMaximum": VIOLATION_VALUE_OUT_OF_RANGE,
    "exclusiveMinimum": VIOLATION_VALUE_OUT_OF_RANGE,
    "format": VIOLATION_INVALID_FORMAT,
    "maxItems": VIOLATION_VALUE_TOO_LONG,
    "maxLength": VIOLATION_VALUE_TOO_LONG,
    "maximum": VIOLATION_VALUE_OUT_OF_RANGE,
    "minItems": VIOLATION_VALUE_TOO_SHORT,
    "minLength": VIOLATION_VALUE_TOO_SHORT,
    "minimum": VIOLATION_VALUE_OUT_OF_RANGE,
    "multipleOf": VIOLATION_VALUE_OUT_OF_RANGE,
    "pattern": VIOLATION_INVALID_FORMAT,
    "required": VIOLATION_REQUIRED_FIELD_MISSING,
    "type": VIOLATION_TYPE_MISMATCH,
}


def _record_argument_errors(error: ValidationError) -> list[ValidationError]:
    """Descend only into the declared record variant, never unrelated branches.

    jsonschema reports oneOf/anyOf at the enclosing object. The published
    discriminator identifies a unique branch; nullable anyOf has a single
    non-null branch. Ambiguous unions retain their safe enclosing diagnosis.
    """
    if error.validator not in {"oneOf", "anyOf"} or not error.context:
        return [error]
    schema = error.schema
    branches = schema[error.validator]
    discriminator = schema.get("discriminator", {})
    key = discriminator.get("propertyName")
    if key and isinstance(error.instance, dict):
        value = error.instance.get(key)
        reference = discriminator.get("mapping", {}).get(value) if isinstance(value, str) else None
        selected = [i for i, branch in enumerate(branches) if branch.get("$ref") == reference]
        if reference is None or len(selected) != 1:
            # Keep the declared discriminator location; never publish its value.
            return [
                ValidationError(
                    "",
                    validator="required" if key not in error.instance else "enum",
                    path=[*error.absolute_path, key],
                )
            ]
    elif error.validator == "anyOf" and error.instance is not None:
        selected = [i for i, branch in enumerate(branches) if branch.get("type") != "null"]
        if len(selected) != 1:
            return [error]
    else:
        return [error]
    return [
        leaf
        for child in error.context
        if child.schema_path and child.schema_path[0] == selected[0]
        for leaf in _record_argument_errors(child)
    ]


def _argument_details(name: str, arguments: JSON) -> list[dict[str, str | int | None]]:
    """Project rejected tool arguments onto the published violation contract.

    Only the argument location, the missing argument names declared by the
    published tool schema, and one violation code are projected. Rejected
    values and jsonschema messages are never copied.
    """
    details: list[dict[str, str | int | None]] = []
    errors = TOOL_INPUT_VALIDATORS[name].iter_errors(arguments)
    if name == "blockwart.save_project_record":
        errors = (leaf for error in errors for leaf in _record_argument_errors(error))
    for error in errors:
        code = _ARGUMENT_VIOLATIONS.get(str(error.validator), GENERIC_SCHEMA_VIOLATION)
        # Unknown keys are instance data, even when they resemble declared paths.
        # Preserve existing tool behavior, but never append them for record diagnostics.
        extra = [] if name == "blockwart.save_project_record" else _unexpected_arguments(error)
        rejected = [
            [*error.absolute_path, argument] for argument in (*_missing_arguments(error), *extra)
        ]
        for segments in rejected or [list(error.absolute_path)]:
            argument_location = ".".join(str(part) for part in segments)
            detail: dict[str, str | int | None] = dict(
                public_detail(
                    location=argument_location,
                    code=code,
                    path=_canonical_argument_path(name, argument_location, segments=segments),
                )
            )
            if (
                name == "blockwart.save_project_record"
                and str(error.validator) == "maxLength"
                and type(error.validator_value) is int
            ):
                # A local schema constant, never the submitted text or its length.
                detail["rule"] = "maxLength"
                detail["maximum"] = error.validator_value
            details.append(detail)
    return order_public_details(details)


def _search_limit_details(name: str, arguments: JSON) -> list[dict[str, str | int | None]]:
    """Project a rejected search page size onto its field-accurate detail.

    Only the `limit` argument of a search tool is described: the published
    range comes from this tool schema and the received value is re-derived as a
    bounded integer. A violation of any other argument contributes nothing, so
    a rejected term, filter, or cursor is never echoed or even named.
    """
    if name == SCHEMA_TOOL_NAME:
        return _relation_type_details(arguments)
    if name not in SEARCH_LIMIT_TOOLS:
        return []
    schema = TOOL_DEFINITIONS[name]["inputSchema"]["properties"][SEARCH_LIMIT_FIELD]
    details: list[dict[str, str | int | None]] = []
    for error in TOOL_INPUT_VALIDATORS[name].iter_errors(arguments):
        if list(error.absolute_path) != [SEARCH_LIMIT_FIELD]:
            continue
        details.append(
            search_limit_detail(
                location=SEARCH_LIMIT_FIELD,
                code=_ARGUMENT_VIOLATIONS.get(
                    str(error.validator),
                    GENERIC_SCHEMA_VIOLATION,
                ),
                received=arguments.get(SEARCH_LIMIT_FIELD),
                minimum=schema["minimum"],
                maximum=schema["maximum"],
            )
        )
    return order_public_details(details)


def _relation_type_details(arguments: JSON) -> list[dict[str, str | int | None]]:
    """Project a rejected describe_schema relation_type onto its field detail.

    Only the `relation_type` argument is described; a violation of any other
    describe_schema argument stays opaque, and the rejected value is never echoed.
    """
    details: list[dict[str, str | int | None]] = []
    for error in TOOL_INPUT_VALIDATORS[SCHEMA_TOOL_NAME].iter_errors(arguments):
        if list(error.absolute_path) != [RELATION_TYPE_FIELD]:
            continue
        details.append(
            public_detail(
                location=RELATION_TYPE_FIELD,
                code=_ARGUMENT_VIOLATIONS.get(str(error.validator), GENERIC_SCHEMA_VIOLATION),
            )
        )
    return order_public_details(details)


def _missing_arguments(error: ValidationError) -> list[str]:
    """Return the schema-declared argument names missing from one instance."""
    if error.validator != "required" or not isinstance(error.validator_value, list):
        return []
    instance = error.instance if isinstance(error.instance, dict) else {}
    return [
        argument
        for argument in error.validator_value
        if isinstance(argument, str) and argument not in instance
    ]


def _unexpected_arguments(error: ValidationError) -> list[str]:
    """Return the argument names one instance carries beyond its published schema."""
    if error.validator != "additionalProperties" or error.validator_value is not False:
        return []
    instance = error.instance if isinstance(error.instance, dict) else {}
    published = error.schema.get("properties", {}) if isinstance(error.schema, dict) else {}
    return sorted(
        argument for argument in instance if isinstance(argument, str) and argument not in published
    )


def _canonical_argument_path(
    name: str, location: str, *, segments: list[str | int] | None = None
) -> str | None:
    """Return the canonical catalog or relationship path an argument points at."""
    parts = location.split(".")
    if not parts or not parts[0]:
        return None
    if name in RELATIONSHIP_ARGUMENT_TOOLS and parts[0] in RELATIONSHIP_PATH_ROOTS:
        return location
    if name == "blockwart.save_project_record" and parts[0] == "record":
        # Only typed validator indices become brackets; a numeric input key is not an index.
        canonical = ""
        for part in (segments or parts)[1:]:
            if type(part) is int:
                canonical += f"[{part}]"
            else:
                canonical += ("." if canonical else "") + part
        return canonical or None
    argument = WRITE_INTENT_OBJECT_ARGUMENTS.get(name)
    if argument is None or len(parts) < 2 or parts[0] != argument:
        return None
    if parts[1] != DATA_PATH_ROOT:
        return None
    return ".".join(parts[1:])


def _compile_input_validator(schema: JSON) -> Validator:
    validator_class = validator_for(schema)
    validator_class.check_schema(schema)
    return validator_class(schema)


# As for relationships, publish flat arguments but validate the action
# constraints locally before dispatching to the API.
SERVICE_VERSION_VALIDATION_SCHEMA: JSON = {
    **TOOL_DEFINITIONS["blockwart.service_version"]["inputSchema"],
    "if": {"properties": {"action": {"const": "read"}}},
    "then": {"properties": {"if_match": False, "running_version": False}},
    "else": {"required": ["if_match", "running_version"]},
}


_BATCH_INPUT = TOOL_DEFINITIONS["blockwart.relationship_batch"]["inputSchema"]
_BATCH_FIELDS = _BATCH_INPUT["properties"]
BATCH_VALIDATION_SCHEMA: JSON = {
    **_BATCH_INPUT,
    "if": {"properties": {"action": {"const": "apply"}}},
    "then": {"required": ["preview_digest"]},
    "else": {"properties": {"preview_digest": False}},
    "properties": {
        **_BATCH_FIELDS,
        "operations": {
            **_BATCH_FIELDS["operations"],
            "items": {**BATCH_OPERATION, "allOf": RELATIONSHIP_METADATA_CONDITIONS},
        },
    },
}


TOOL_INPUT_VALIDATORS: dict[str, Validator] = {
    name: _compile_input_validator(
        RELATIONSHIP_DELETE_VALIDATION_SCHEMA if name == "blockwart.delete_relationship"
        else RELATIONSHIP_VALIDATION_SCHEMA if name == "blockwart.create_relationship"
        else BATCH_VALIDATION_SCHEMA if name == "blockwart.relationship_batch"
        else SERVICE_VERSION_VALIDATION_SCHEMA if name == "blockwart.service_version"
        else tool["inputSchema"]
    )
    for name, tool in TOOL_DEFINITIONS.items()
}


def _describe_schema(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    # Schema generation is local and requires no upstream credentials.
    return describe_schema_payload(
        args.get("kind"),
        write_intent=args.get("write_intent"),
        sections=args.get("sections"),
        relation_type=args.get("relation_type"),
    )


def _tool_handlers() -> dict[str, Handler]:
    handlers = {SCHEMA_TOOL_NAME: _describe_schema}
    for family in (read_tools, project_tools, write_tools, access_tools):
        if handlers.keys() & family.HANDLERS.keys():
            raise RuntimeError("Duplicate MCP handler")
        handlers.update(family.HANDLERS)
    if handlers.keys() != TOOL_DEFINITIONS.keys():
        raise RuntimeError("MCP handlers and published tools disagree")
    return handlers


TOOL_HANDLERS = _tool_handlers()


def call_tool(
    name: str,
    arguments: JSON | None,
    *,
    base_url: str | None = None,
    fetcher: Fetcher | None = None,
    requester: Requester | None = None,
    correlation_id: str | None = None,
) -> JSON:
    if name not in TOOL_DEFINITIONS:
        raise UnknownToolError(f"Unknown tool: {name}")

    args = {} if arguments is None else arguments
    try:
        TOOL_INPUT_VALIDATORS[name].validate(args)
    except ValidationError as exc:
        # Object-write and relationship tools publish field-accurate argument
        # violations on the same contract the API projects. Read tools keep
        # their existing opaque invalid_arguments shape so the public contract
        # does not widen for tools outside this slice; the one exception is a
        # rejected search page size, which publishes the narrowly scoped
        # limit detail documented in `api-boundary-contract.md`.
        raise ToolInputError(
            "Tool arguments are invalid",
            _argument_details(name, args)
            if name in FIELD_ACCURATE_TOOLS
            else _search_limit_details(name, args),
        ) from exc

    request_id = _safe_correlation_id(correlation_id)
    # POST also serves reads. Keep the tool's intent across follow-up GETs
    # (e.g. retrieving the parent after creating a child).
    write_operation = not TOOL_DEFINITIONS[name]["annotations"]["readOnlyHint"]
    if name in {"blockwart.service_version", "blockwart.relationship_batch"}:
        write_operation = args["action"] == "apply"
    if name == "blockwart.credential_safe" and args["action"] in {"read", "history"}:
        write_operation = False
    if name == "blockwart.save_project_record" and args["record"]["kind"] == "research_link":
        write_operation = not args["record"].get("preview", True)
    fetch = fetcher or (
        lambda path, params: fetch_json(
            path,
            params,
            base_url=base_url,
            correlation_id=request_id,
            write_operation=write_operation,
        )
    )
    upstream_request = requester or (
        lambda method, path, body, headers: request_json(
            method,
            path,
            body,
            headers,
            base_url=base_url,
            correlation_id=request_id,
            write_operation=write_operation,
            safe_operation=name == "blockwart.credential_safe",
        )
    )

    def request(method: str, path: str, body: JSON, headers: dict[str, str]) -> JSON:
        return upstream_request(
            method,
            path,
            body,
            {**headers, "X-Correlation-ID": request_id},
        )

    payload = TOOL_HANDLERS[name](name, args, fetch, request)

    result = success_result(payload)
    if (
        name in {"blockwart.list_projects", "blockwart.get_object_contexts"}
        and "max_result_bytes" in args
        and result_size(result) > args["max_result_bytes"]
    ):
        if name == "blockwart.list_projects":
            # A mismatched upstream may not implement the requested budget.
            return _tool_error_result(
                "payload_too_large",
                "Project page exceeds budget. Reduce limit or increase max_result_bytes.",
            ).model_dump(by_alias=True, exclude_none=True)
        single = len(set(args["object_ids"])) == 1
        return _tool_error_result(
            "object_result_too_large" if single else "batch_result_too_large",
            "One object exceeds the budget. Narrow the projection or use a larger client."
            if single else "Split unique IDs into smaller batches or narrow the projection.",
        ).model_dump(by_alias=True, exclude_none=True)
    return result


def _api_root(base_url: str | None) -> str:
    root = base_url or os.environ.get("BLOCKWART_API_BASE_URL") or DEFAULT_BASE_URL
    try:
        parsed = urlsplit(root)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or not parsed.netloc or parsed.username is not None or parsed.password is not None
                or "?" in root or "#" in root or "\\" in root
                or any(character.isspace() or ord(character) < 32 or ord(character) == 127
                       for character in root)
                or "%" in parsed.netloc or parsed.netloc.endswith(":") or parsed.port == 0):
            raise ValueError("invalid API base URL")
    except ValueError:
        raise UpstreamError(
            "credential_configuration_error", "Blockwart MCP API base URL is invalid.",
        ) from None
    return root.rstrip("/")


def encode_query(params: JSON) -> str:
    # Publish list arguments as repeated query parameters. An empty field mask
    # is intentionally encoded as the present ``fields=`` marker rather than
    # disappearing under ``doseq``: it means the explicit core-only mask and
    # is not the backwards-compatible omitted/full default.
    query_pairs: list[tuple[str, Any]] = []
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            query_pairs.extend((key, item) for item in value)
            if not value and key == "fields":
                query_pairs.append((key, ""))
        else:
            query_pairs.append((key, value))
    return urlencode(query_pairs)


def fetch_json(
    path: str,
    params: JSON,
    *,
    base_url: str | None = None,
    correlation_id: str | None = None,
    write_operation: bool = False,
) -> JSON:
    root = _api_root(base_url)
    query = encode_query(params)
    url = f"{root}{path}"
    if query:
        url = f"{url}?{query}"
    return _http_json(
        "GET",
        url,
        body=None,
        headers={},
        base_url=base_url,
        correlation_id=correlation_id,
        write_operation=write_operation,
        safe_operation=path.endswith("/safe"),
    )


def request_json(
    method: str,
    path: str,
    body: JSON,
    headers: dict[str, str],
    *,
    base_url: str | None = None,
    correlation_id: str | None = None,
    safe_operation: bool = False,
    write_operation: bool = True,
) -> JSON:
    if method not in {"POST", "PUT", "DELETE"}:
        raise ValueError("unsupported MCP upstream method")
    root = _api_root(base_url)
    url = f"{root}{path}"
    return _http_json(
        method,
        url,
        body=body,
        headers=headers,
        base_url=base_url,
        correlation_id=correlation_id,
        write_operation=write_operation,
        safe_operation=safe_operation or path.endswith("/safe"),
    )


def _http_json(
    method: str,
    url: str,
    *,
    body: JSON | None,
    headers: dict[str, str],
    base_url: str | None,
    write_operation: bool | None = None,
    correlation_id: str | None = None,
    safe_operation: bool = False,
) -> JSON:
    del base_url
    if write_operation is None:
        write_operation = method != "GET"
    request_headers = dict(headers)
    request_headers["X-Correlation-ID"] = _safe_correlation_id(
        request_headers.get("X-Correlation-ID") or correlation_id
    )
    request_headers["X-Blockwart-Channel"] = "mcp"
    # Sensitivity comes from the tool/logical endpoint, not assembled URL parsing.
    is_safe = safe_operation
    api_token = _api_token()
    if is_safe or api_token is not None:
        _require_safe_token_transport(url)
    if is_safe and api_token is None:
        raise UpstreamError(
            "credential_configuration_error",
            "Credential safe operations require configured MCP bearer credentials.",
        )
    if api_token is not None:
        request_headers["Authorization"] = f"Bearer {api_token}"
    encoded_body = None
    if body is not None:
        encoded_body = json.dumps(
            body,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = Request(
        url,
        data=encoded_body,
        headers=request_headers,
        method=method,
    )
    opener = build_opener(ProxyHandler({}), _RejectRedirectHandler())
    correlation_id = request_headers["X-Correlation-ID"]
    try:
        try:
            response = opener.open(request, timeout=10)
        except HTTPError as exc:
            # Reading an HTTP error body can itself time out or disconnect.
            with exc:
                translated = _translate_http_error(exc)
            raise UpstreamError(
                translated.code,
                translated.public_message,
                correlation_id,
                details=translated.details,
            ) from exc
        with response:
            raw = response.read(1048577) if is_safe else response.read()
            try:
                if is_safe and len(raw) > 1048576:
                    raise ValueError("response bound")
                expected_length = response.headers.get("Content-Length")
                if expected_length is not None and len(raw) != int(expected_length):
                    raise HTTPProtocolError("incomplete response")
                return json.loads(raw.decode("utf-8"))
            except ValueError as exc:
                raise UpstreamError(
                    "upstream_invalid_response",
                    "Blockwart Agent API returned an invalid response.",
                    correlation_id,
                ) from exc
    except (OSError, HTTPProtocolError) as exc:
        # urllib may wrap socket failures in URLError (an OSError) or
        # propagate them directly, including while waiting for headers.
        message = "Blockwart Agent API is unavailable."
        if write_operation:
            message += " Write outcome is unknown. Verify the result before retrying."
        raise UpstreamError("upstream_unavailable", message, correlation_id) from exc


def _require_safe_token_transport(url: str) -> None:
    parsed = urlsplit(url)
    hostname = parsed.hostname
    if parsed.scheme == "https":
        return
    if parsed.scheme == "http" and hostname is not None and _is_loopback_host(hostname):
        return
    raise UpstreamError(
        "credential_configuration_error",
        "Blockwart MCP bearer credentials require HTTPS outside loopback.",
    )


def _is_loopback_host(hostname: str) -> bool:
    normalized = hostname.rstrip(".").casefold()
    if normalized == "localhost" or normalized.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _api_token() -> str | None:
    inline_token = os.environ.get(API_TOKEN_ENV)
    token_file = os.environ.get(API_TOKEN_FILE_ENV)
    if inline_token and token_file:
        raise UpstreamError(
            "credential_configuration_error",
            "Blockwart MCP credential configuration is ambiguous.",
        )
    if token_file:
        try:
            with Path(token_file).open(encoding="utf-8") as credential_file:
                raw_value = credential_file.read(514)
        except (OSError, UnicodeError) as exc:
            raise UpstreamError(
                "credential_configuration_error",
                "Blockwart MCP credential file is unavailable.",
            ) from exc
        if len(raw_value) > 513:
            raise UpstreamError(
                "credential_configuration_error",
                "Blockwart MCP credential is invalid.",
            )
        value = raw_value.strip()
    else:
        value = (inline_token or "").strip()
    if not value:
        return None
    if len(value) > 512 or any(character in value for character in "\r\n"):
        raise UpstreamError(
            "credential_configuration_error",
            "Blockwart MCP credential is invalid.",
        )
    return value


server = Server(SERVER_NAME, version=SERVER_VERSION)


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [types.Tool.model_validate(tool) for tool in TOOLS]


# The SDK's validation response bypasses Blockwart's stable error envelope, so
# call_tool validates the exact published schemas before any upstream request.
@server.call_tool(validate_input=False)
async def handle_call_tool(name: str, arguments: JSON) -> types.CallToolResult:
    return await execute_tool(name, arguments)


async def execute_tool(
    name: str,
    arguments: JSON,
    *,
    fetcher: Fetcher | None = None,
    requester: Requester | None = None,
    correlation_id: str | None = None,
) -> types.CallToolResult:
    correlation_id = _safe_correlation_id(correlation_id)
    try:
        result = await asyncio.to_thread(
            call_tool,
            name,
            arguments,
            fetcher=fetcher,
            requester=requester,
            correlation_id=correlation_id,
        )
        return types.CallToolResult.model_validate(result)
    except UnknownToolError:
        return _tool_error_result("tool_not_found", "Unknown Blockwart tool.")
    except ToolInputError as exc:
        return _tool_error_result(
            "invalid_arguments",
            "Tool arguments are invalid.",
            details=exc.details,
        )
    except UpstreamError as exc:
        return _tool_error_result(
            exc.code,
            exc.public_message,
            correlation_id=exc.correlation_id,
            details=exc.details,
        )
    except Exception:
        logger.error(
            "mcp_tool_failure operation=%s code=internal_error channel=mcp correlation_id=%s",
            name if name in TOOL_DEFINITIONS else "unknown",
            correlation_id,
        )
        return _tool_error_result(
            "internal_error",
            "Blockwart tool execution failed.",
            correlation_id=correlation_id,
        )


def _install_safe_sdk_logging() -> None:
    """Remove SDK payloads before any handler, including SDK calls to root logging.

    SDK protocol validation precedes our tool handler. Logger-level filters on
    `mcp` cannot intercept its root calls or propagated child records, and a
    handler filter misses independently configured handlers. Sanitize records
    at creation instead; do not attempt to recognize secret-shaped strings.
    """
    previous = logging.getLogRecordFactory()
    if getattr(previous, "_blockwart_safe_sdk_logging", False):
        return
    sdk_root = Path(mcp.server.stdio.__file__).resolve().parents[1]

    def factory(name, level, pathname, lineno, msg, args, exc_info,
                func=None, sinfo=None, **kwargs):
        is_sdk = (name == "mcp" or name.startswith("mcp.")
                  or Path(pathname).is_relative_to(sdk_root))
        if is_sdk:
            # Sanitize before delegating: custom factories may cache formatted
            # messages in extra fields later emitted by structured handlers.
            msg, args, exc_info, sinfo = "mcp_sdk_event", (), None, None
        record = previous(name, level, pathname, lineno, msg, args, exc_info,
                          func, sinfo, **kwargs)
        if is_sdk:
            record.exc_text = None
        return record

    factory._blockwart_safe_sdk_logging = True
    logging.setLogRecordFactory(factory)


async def run_server() -> None:
    _install_safe_sdk_logging()
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(
                notification_options=NotificationOptions(),
                experimental_capabilities={},
            ),
        )


def _runtime_catalog_evidence(path: str) -> JSON | None:
    """Read a supplied materialized MCP tool list without returning its contents."""
    try:
        parsed = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    tools = parsed.get("tools") if isinstance(parsed, dict) else parsed
    if not isinstance(tools, list) or not all(isinstance(tool, dict) for tool in tools):
        return None
    try:
        return runtime_catalog_evidence(tools)
    except (TypeError, ValueError):
        return None


def doctor_contract(*, runtime_catalog_path: str | None = None) -> JSON:
    """Compare the local wrapper with the authorized API metadata when reachable."""
    local = local_contract_metadata()
    try:
        api: JSON | None = fetch_json("/api/v1/mcp-contract", {})
    except UpstreamError:
        api = None
    runtime_catalog = (
        _runtime_catalog_evidence(runtime_catalog_path)
        if runtime_catalog_path is not None
        else None
    )
    return diagnose_contract(local, api=api, runtime_catalog=runtime_catalog)


def validate_runtime_catalog(path: str) -> JSON:
    """Compare one supplied materialized tool catalog with this wrapper source."""
    runtime_catalog = _runtime_catalog_evidence(path)
    return diagnose_contract(local_contract_metadata(), runtime_catalog=runtime_catalog)


def _print_diagnostic(payload: JSON) -> None:
    print(json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run or inspect the Blockwart MCP wrapper.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--metadata",
        action="store_true",
        help="Print local non-secret wrapper build and MCP contract metadata.",
    )
    mode.add_argument(
        "--doctor",
        action="store_true",
        help="Compare this wrapper with authorized API contract metadata.",
    )
    mode.add_argument(
        "--validate-runtime-catalog",
        metavar="PATH",
        help="Compare a supplied materialized MCP tool catalog with this wrapper.",
    )
    parser.add_argument(
        "--runtime-catalog",
        metavar="PATH",
        help="Optional materialized MCP tool catalog evidence for --doctor.",
    )
    args = parser.parse_args()
    if args.runtime_catalog and not args.doctor:
        parser.error("--runtime-catalog requires --doctor")
    if args.metadata:
        _print_diagnostic(local_contract_metadata())
        return
    if args.doctor:
        _print_diagnostic(doctor_contract(runtime_catalog_path=args.runtime_catalog))
        return
    if args.validate_runtime_catalog:
        _print_diagnostic(validate_runtime_catalog(args.validate_runtime_catalog))
        return
    asyncio.run(run_server())


def _translate_http_error(exc: HTTPError) -> UpstreamError:
    read_limit = 65537
    raw = exc.read(read_limit)
    # HTTPResponse.read(amt) can return early without raising IncompleteRead.
    # Reaching our own limit is not evidence of a disconnect.
    declared_length = exc.headers.get("Content-Length") if exc.headers else None
    if declared_length is not None and len(raw) < read_limit:
        try:
            expected_length = int(declared_length)
        except ValueError as error:
            raise HTTPProtocolError("invalid response length") from error
        if len(raw) < expected_length:
            raise HTTPProtocolError("incomplete response")
    return translate_api_error(raw)


def translate_api_error(body: bytes) -> UpstreamError:
    try:
        payload = None if len(body) > 65536 else json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = None
    if isinstance(payload, dict) and isinstance(error := payload.get("error"), dict):
        code = error.get("code")
        message = error.get("message")
        correlation_id = error.get("correlation_id")
        if (
            isinstance(code, str)
            and _API_ERROR_CODE_PATTERN.fullmatch(code)
            and isinstance(message, str)
            and 0 < len(message) <= 200
        ):
            safe_correlation_id = (
                correlation_id
                if isinstance(correlation_id, str)
                and _CORRELATION_ID_PATTERN.fullmatch(correlation_id)
                else None
            )
            return UpstreamError(
                code,
                message,
                safe_correlation_id,
                details=_upstream_details(error),
            )
    return UpstreamError(
        "upstream_http_error",
        "Blockwart Agent API returned an error.",
    )


def _upstream_details(error: JSON) -> list[dict[str, str | int | None]]:
    """Re-derive publishable details from an untrusted upstream error body.

    Only a published violation code, a canonical path, and a published rule
    survive; the description is regenerated locally, so an upstream message,
    a rejected value, or any extra field is never forwarded. Anything that is
    not a known published violation is dropped, so a new or unknown upstream
    detail can never reach a client.
    """
    raw_details = error.get("details")
    return sanitize_public_details(raw_details)


def _safe_correlation_id(value: str | None) -> str:
    if value is not None and _CORRELATION_ID_PATTERN.fullmatch(value):
        return value
    return str(uuid4())


def _tool_error_result(
    code: str,
    message: str,
    *,
    correlation_id: str | None = None,
    details: list[dict[str, str | int | None]] | None = None,
) -> types.CallToolResult:
    error: dict[str, object] = {"code": code, "message": message}
    if correlation_id is not None:
        error["correlation_id"] = correlation_id
    if details:
        error["details"] = details
    payload = {"error": error}
    return types.CallToolResult(
        content=[
            types.TextContent(
                type="text",
                text=json.dumps(payload, separators=(",", ":"), sort_keys=True),
            )
        ],
        isError=True,
    )


if __name__ == "__main__":
    main()
