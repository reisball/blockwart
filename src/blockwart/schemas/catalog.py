from typing import Any, ClassVar, Literal, get_args

from pydantic import BaseModel, Field, model_validator

from blockwart.domain.asset_state import (
    AssetHealth,
    AssetLifecycle,
    OperatingEnvironment,
    is_asset_kind,
)
from blockwart.domain.auth import Permission
from blockwart.domain.input_validation import reject_input
from blockwart.domain.interfaces import normalize_interface_data
from blockwart.domain.network_profiles import validate_network_profile
from blockwart.domain.object_schema import normalize_object_data, validate_object_data
from blockwart.domain.placement import PlacementState, validate_placement_metadata
from blockwart.domain.provenance import (
    CatalogProvenance,
    CatalogProvenanceOut,
    manual_provenance,
)
from blockwart.domain.references import MAX_OBJECT_ID_LENGTH
from blockwart.domain.security import input_security_violations

ObjectKind = Literal[
    "host",
    "system",
    "network",
    "device",
    "service",
    "credential_reference",
    "runbook",
    "decision",
    "project",
]
PublicObjectKind = Literal["host", "system", "network", "device", "service"]
ObjectStatus = Literal["active", "inactive", "deleted"]
# The single canonical kind vocabulary, derived from the schema type so it
# cannot drift from it.
OBJECT_KINDS: tuple[ObjectKind, ...] = get_args(ObjectKind)
PUBLIC_OBJECT_KINDS: tuple[PublicObjectKind, ...] = (
    "host",
    "system",
    "network",
    "device",
    "service",
)
OBJECT_STATUSES: tuple[ObjectStatus, ...] = ("active", "inactive", "deleted")

# Stored character widths shared with narrow commands and the MCP schemas.
OBJECT_LABEL_MAX_LENGTH = 255

ENDPOINT_TYPE_OPTIONS = ("Web", "REST API", "MCP", "HEC", "SSH")
ENDPOINT_TYPES = set(ENDPOINT_TYPE_OPTIONS)


class CatalogObjectIn(BaseModel):
    reject_acl_data: ClassVar[bool] = True
    allow_stale_access_aliases: ClassVar[bool] = False
    allow_legacy_network_without_category: ClassVar[bool] = False
    validate_write_extensions: ClassVar[bool] = True
    allow_legacy_decision_without_status: ClassVar[bool] = False
    allow_legacy_decision_data: ClassVar[bool] = False
    allow_legacy_project_without_category: ClassVar[bool] = False
    allow_legacy_project_data: ClassVar[bool] = False
    allow_legacy_runbook_without_status: ClassVar[bool] = False
    allow_legacy_runbook_data: ClassVar[bool] = False

    id: str = Field(
        pattern=r"^[a-z0-9][a-z0-9_-]*[a-z0-9]$|^[a-z0-9]$", max_length=MAX_OBJECT_ID_LENGTH
    )
    kind: ObjectKind
    label: str = Field(max_length=OBJECT_LABEL_MAX_LENGTH)
    status: ObjectStatus = "active"
    lifecycle: AssetLifecycle | None = None
    health: AssetHealth | None = None
    summary: str | None = None
    data: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Kind-specific catalog data. The top-level x-blockwart-object-schema "
            "OpenAPI extension is generated from the same domain registry that "
            "validates writes."
        ),
    )
    provenance: CatalogProvenance = Field(default_factory=manual_provenance)

    @model_validator(mode="after")
    def reject_secret_values(self) -> "CatalogObjectIn":
        violations = list(input_security_violations(self.model_dump()))
        if self.reject_acl_data:
            violations.extend(input_security_violations(self.data, acl=True, path=("data",)))
        reject_input(type(self).__name__, violations)
        return self

    @model_validator(mode="after")
    def validate_catalog_data(self) -> "CatalogObjectIn":
        if not is_asset_kind(self.kind) and (self.lifecycle is not None or self.health is not None):
            reject_input(
                type(self).__name__,
                [
                    ((field,), "asset_state_kind")
                    for field in ("lifecycle", "health")
                    if getattr(self, field) is not None
                ],
            )
        if not self.allow_legacy_network_without_category:
            self.data = normalize_object_data(self.kind, self.data)
        validate_object_data(
            self.kind,
            self.data,
            allow_legacy_network_without_category=(
                self.allow_legacy_network_without_category
            ),
            allow_legacy_decision_without_status=(
                self.allow_legacy_decision_without_status
            ),
            allow_legacy_decision_data=self.allow_legacy_decision_data,
            allow_legacy_project_without_category=(
                self.allow_legacy_project_without_category
            ),
            allow_legacy_project_data=self.allow_legacy_project_data,
            allow_legacy_runbook_without_status=(
                self.allow_legacy_runbook_without_status
            ),
            allow_legacy_runbook_data=self.allow_legacy_runbook_data,
        )
        if self.validate_write_extensions and not self.allow_legacy_network_without_category:
            validate_network_profile(self.kind, self.data)
        interfaces = normalize_interface_data(
            self.data,
            kind=self.kind,
            object_id=self.id,
            allow_stale_access_aliases=self.allow_stale_access_aliases,
        )
        if any(item.code == "stale_access_endpoint" for item in interfaces.diagnostics):
            # Strict writes can reach this only for the former generated IPv6 alias.
            # Do not expand sparse rows or promote unbound URLs.
            # The normalizer preserves the access-method order and cardinality.
            for method, canonical in zip(
                self.data["access_methods"], interfaces.data["access_methods"], strict=True
            ):
                alias = method.get("endpoint")
                if method.get("endpoint_id") and alias and (
                    self.allow_stale_access_aliases or alias.strip() != canonical["endpoint"]
                ):
                    method["endpoint"] = canonical["endpoint"]
        validate_placement_metadata(self.data, kind=self.kind)
        return self


class ObjectRenameCandidate(CatalogObjectIn):
    """One stored record re-validated with only its `label` replaced.

    A rename reuses the kind-specific write contract instead of inventing a
    second label rule, so the proposed label passes exactly the validation the
    full-object update applies to that kind, including the shared secret-shaped
    value rejection. The read-side legacy allowances are kept so a rename never
    becomes a hidden repair of unrelated kind-specific data and never requires
    the caller to reconstruct a complete object document.
    """

    reject_acl_data: ClassVar[bool] = False
    allow_legacy_network_without_category: ClassVar[bool] = True
    allow_legacy_decision_without_status: ClassVar[bool] = True
    allow_legacy_decision_data: ClassVar[bool] = True
    allow_legacy_project_without_category: ClassVar[bool] = True
    allow_legacy_project_data: ClassVar[bool] = True
    allow_legacy_runbook_without_status: ClassVar[bool] = True
    allow_legacy_runbook_data: ClassVar[bool] = True

    label: str = Field(min_length=1, max_length=OBJECT_LABEL_MAX_LENGTH)


class CatalogAssetNode(BaseModel):
    visibility: Literal["detail"] = "detail"
    capabilities: list[Permission] = Field(default_factory=list)
    ref: str
    id: str
    kind: ObjectKind
    label: str
    status: str


class CatalogAssetStubNode(BaseModel):
    visibility: Literal["stub"] = "stub"
    capabilities: list[Permission] = Field(default_factory=list)
    ref: str
    id: str
    kind: ObjectKind
    label: str


CatalogAssetReadNode = CatalogAssetNode | CatalogAssetStubNode


class CatalogRecordDiagnostic(BaseModel):
    code: Literal["corrupt_record"]
    object_id: str
    message: str


class CatalogObjectOut(CatalogObjectIn):
    # Legacy records remain readable while all mutation/import inputs reject
    # ACL-shaped catalog data.
    reject_acl_data: ClassVar[bool] = False
    allow_legacy_network_without_category: ClassVar[bool] = True
    allow_legacy_decision_without_status: ClassVar[bool] = True
    allow_legacy_decision_data: ClassVar[bool] = True
    allow_legacy_project_without_category: ClassVar[bool] = True
    allow_legacy_project_data: ClassVar[bool] = True
    allow_legacy_runbook_without_status: ClassVar[bool] = True
    allow_legacy_runbook_data: ClassVar[bool] = True

    visibility: Literal["detail"] = "detail"
    capabilities: list[Permission] = Field(default_factory=list)
    provenance: CatalogProvenanceOut
    environment: OperatingEnvironment | None = Field(default=None, exclude_if=lambda v: v is None)
    revision: int = Field(ge=1)
    created_at: str | None = None
    updated_at: str | None = None
    last_changed: str | None = None
    parent_path: list[CatalogAssetReadNode] = Field(default_factory=list)
    placement_state: PlacementState | None = None
    record_state: Literal["valid", "corrupt"] = "valid"
    diagnostics: list[CatalogRecordDiagnostic] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_catalog_data(self) -> "CatalogObjectOut":
        # A diagnosed empty read fallback is not a proposed write. In particular
        # it cannot satisfy the otherwise mandatory device.category contract.
        if self.record_state == "corrupt" and self.diagnostics and not self.data:
            return self
        super().validate_catalog_data()
        return self


class CatalogObjectStubOut(BaseModel):
    visibility: Literal["stub"] = "stub"
    capabilities: list[Permission] = Field(default_factory=list)
    id: str
    kind: ObjectKind
    label: str
    parent_path: list[CatalogAssetReadNode] = Field(default_factory=list)
    placement_state: PlacementState | None = None


CatalogObjectReadOut = CatalogObjectOut | CatalogObjectStubOut


class HealthOut(BaseModel):
    ok: bool
    status: Literal["alive"]
    service: str
    version: str
    build_revision: str


class ReadinessOut(BaseModel):
    ok: bool
    status: Literal["ready", "not_ready"]
    service: str
    version: str
    build_revision: str
    checks: dict[str, Literal["ok", "error", "unknown", "not_applicable"]]
    revision: str | None = None
    error_code: str | None = None
