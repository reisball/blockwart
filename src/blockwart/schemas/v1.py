import re
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)

from blockwart.domain.asset_state import AssetLifecycle, LegacyObjectStatus
from blockwart.domain.attention import (
    ATTENTION_CATEGORY_VALUES,
    ATTENTION_DETAIL_CODE_VALUES,
    ATTENTION_REASON_VALUES,
    ATTENTION_SEVERITY_VALUES,
    ATTENTION_SIGNAL_STATE_VALUES,
)
from blockwart.domain.auth import GrantScope, Permission, Role
from blockwart.domain.network_routes import MAX_LINK_ENTRIES, Membership, Route
from blockwart.domain.read_projection import (
    FIELDS_DESCRIPTION,
    PROJECTION_DESCRIPTION,
    RECENT_COMMENTS_DESCRIPTION,
    ProjectionProfile,
    ProjectionSection,
)
from blockwart.domain.references import MAX_OBJECT_ID_LENGTH, OBJECT_ID_PATTERN
from blockwart.domain.relationship_projection import (
    metadata_json_schema,
    metadata_union_json_schema,
    relationship_metadata_conditions,
)
from blockwart.domain.relationships import (
    LINK_KINDS,
    RELATIONSHIP_TYPES,
    UPLINK_MODES,
    validate_relationship_metadata,
    validate_relationship_request,
)
from blockwart.domain.release_monitoring import MAX_RELEASE_VERSION_LENGTH
from blockwart.domain.source_coverage import (
    COVERAGE_STATES,
    DECISION_REASONS,
    ENTRY_PRESENCES,
    MAPPING_INTENTS,
    MAPPING_ROLES,
    SOURCE_CLASSIFICATIONS,
)
from blockwart.domain.update_preview import (
    PREVIEW_CONTRACT_VERSION,
    PREVIEW_DIFF_MAX_ENTRIES,
    PREVIEW_DIFF_PATH_MAX_LENGTH,
    PREVIEW_DIFF_VALUE_MAX_LENGTH,
)
from blockwart.schemas.admin import GlobalAuthorityOut
from blockwart.schemas.agent import (
    AgentCatalogBatchItem,
    AgentCatalogContextRead,
    AgentCatalogObjectRead,
    AgentProjectedBatchItem,
    AgentProjectedRead,
    AgentServiceReleaseMonitoring,
    ReadProjectionOut,
    ServiceHealthEvidence,
)
from blockwart.schemas.catalog import (
    OBJECT_LABEL_MAX_LENGTH,
    CatalogObjectIn,
    CatalogObjectOut,
    ObjectKind,
)

ObjectSortField = Literal["id", "label", "kind", "relevance", "updated_at"]
SortDirection = Literal["asc", "desc"]
SourceClassificationValue = Literal[SOURCE_CLASSIFICATIONS]
CoverageStateValue = Literal[COVERAGE_STATES]
MappingIntentValue = Literal[MAPPING_INTENTS]
MappingRoleValue = Literal[MAPPING_ROLES]
EntryPresenceValue = Literal[ENTRY_PRESENCES]
DecisionReasonValue = Literal[DECISION_REASONS]
CoverageScopeValue = Literal["mapped", "all"]
# The attention vocabulary is projected from the domain registry, so the
# published REST contract can never carry a second, drifting copy of it.
AttentionCategoryValue = Literal[ATTENTION_CATEGORY_VALUES]
AttentionSeverityValue = Literal[ATTENTION_SEVERITY_VALUES]
AttentionReasonValue = Literal[ATTENTION_REASON_VALUES]
AttentionSignalStateValue = Literal[ATTENTION_SIGNAL_STATE_VALUES]
AttentionItemSignalStateValue = Literal["current", "stale", "unknown"]
AttentionDetailCodeValue = Literal[ATTENTION_DETAIL_CODE_VALUES]


class McpContractMetadataOut(BaseModel):
    """Non-secret evidence used to compare an MCP wrapper with this API build."""

    build_revision: str = Field(min_length=1, max_length=128)
    contract_version: str = Field(min_length=1, max_length=32)
    manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    tool_count: int = Field(ge=0)
# The relationship vocabulary and its link enums are projected from the domain
# registry, so the published REST contract cannot carry a second, drifting copy.
RelationType = Literal[RELATIONSHIP_TYPES]
LinkKind = Literal[tuple(sorted(LINK_KINDS))]
UplinkMode = Literal[tuple(sorted(UPLINK_MODES))]
ATTACHED_TO_RELATION_TYPE = "attached_to"


class V1ObjectPageOut(BaseModel):
    # Closed so the default full page can never absorb a projected page and
    # silently drop its projection descriptor or capability-set table.
    model_config = ConfigDict(extra="forbid")

    items: list[AgentCatalogObjectRead]
    next_cursor: str | None = None
    total: int | None = None
    sort: ObjectSortField
    direction: SortDirection


class V1ReleaseOverviewItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    object_id: str
    ref: str
    label: str
    release_monitoring: AgentServiceReleaseMonitoring


class V1ReleaseOverviewPageOut(BaseModel):
    items: list[V1ReleaseOverviewItemOut]
    next_cursor: str | None = None
    total: int | None = None
    generated_at: str
    direction: SortDirection


class V1ReleaseCheckOut(BaseModel):
    object_id: str
    outcome: Literal["observed", "not_modified", "error", "skipped"]
    skipped_reason: str | None = None
    release_monitoring: AgentServiceReleaseMonitoring | None = None


class V1ContextPageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AgentCatalogContextRead]
    next_cursor: str | None = None
    total: int | None = None
    sort: ObjectSortField
    direction: SortDirection


class V1ProjectedPageOut(BaseModel):
    """One page of objects or contexts under a non-default read projection.

    Ordering, paging, cursors, and the returned result set are exactly those of
    the full page: only the serialized sections differ. `capability_sets` is
    the response-level table each item's `capability_set` key resolves in; two
    items share a key only when their effective permissions are identical.
    """

    model_config = ConfigDict(extra="forbid")

    projection: ReadProjectionOut
    capability_sets: dict[str, list[Permission]] = Field(default_factory=dict)
    items: list[AgentProjectedRead]
    next_cursor: str | None = None
    total: int | None = None
    sort: ObjectSortField
    direction: SortDirection


class V1SourceCoverageMappingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    object_id: str
    target_kind: ObjectKind | None = None
    role: MappingRoleValue
    exists: bool
    source_changed: bool
    imported_at: str | None = None
    verified_at: str | None = None


class V1SourceCoverageDetailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source_uri: str
    entry_id: str | None = None
    classification: SourceClassificationValue
    intent: MappingIntentValue
    decision_reason: DecisionReasonValue
    state: CoverageStateValue
    presence: EntryPresenceValue
    entry_fingerprint: str
    source_fingerprint: str
    observed_at: str
    mappings: list[V1SourceCoverageMappingOut] = Field(default_factory=list)


class V1SourceCoverageSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    total: int = Field(ge=0)
    by_state: dict[str, int]
    by_classification: dict[str, int]


class V1SourceCoverageSnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    digest: str = Field(min_length=64, max_length=64)
    collector: str
    collected_at: str
    source_count: int = Field(ge=0)
    entry_count: int = Field(ge=0)
    mapping_count: int = Field(ge=0)


class V1SourceCoveragePageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    snapshot: V1SourceCoverageSnapshotOut | None = None
    summary: V1SourceCoverageSummaryOut
    items: list[V1SourceCoverageDetailOut]
    next_cursor: str | None = None
    total: int | None = None
    scope: CoverageScopeValue
    sort: Literal["source_uri"] = "source_uri"
    direction: SortDirection


class V1AttentionTargetOut(BaseModel):
    """The authorized navigation reference of one attention item."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    scope: Literal["object", "catalog", "project_record"]
    ref: str = Field(min_length=1, max_length=256)
    object_id: str | None = Field(default=None, max_length=128)
    kind: ObjectKind | None = None
    label: str | None = Field(default=None, max_length=255)
    detail_path: str | None = Field(default=None, max_length=512)
    record_id: str | None = Field(default=None, max_length=36)
    project_label: str | None = Field(default=None, max_length=255)


class V1AttentionServiceStatusOut(ServiceHealthEvidence):
    """Health context on service lifecycle, monitoring and endpoint rows only."""

    model_config = ConfigDict(extra="forbid")

    lifecycle: AssetLifecycle
    compatibility_status: LegacyObjectStatus = Field(
        description="Legacy status from lifecycle and manual health, not check availability."
    )


class V1AttentionItemOut(BaseModel):
    """One deduplicated attention item; every value is a closed vocabulary."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    reason_code: AttentionReasonValue
    category: AttentionCategoryValue
    severity: AttentionSeverityValue
    signal_state: AttentionItemSignalStateValue
    target: V1AttentionTargetOut
    description: str = Field(max_length=512)
    detail_code: AttentionDetailCodeValue | None = None
    observed_at: str | None = Field(default=None, max_length=64)
    service_status: V1AttentionServiceStatusOut | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class V1AttentionSignalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    state: AttentionSignalStateValue
    evaluated: int = Field(ge=0)
    items: int = Field(ge=0)


class V1AttentionSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    total: int = Field(ge=0)
    by_severity: dict[AttentionSeverityValue, int]
    by_category: dict[AttentionCategoryValue, int]
    by_reason: dict[AttentionReasonValue, int]
    signals: dict[AttentionCategoryValue, V1AttentionSignalOut]
    coverage_snapshot_state: Literal["collected", "not_collected"]


class V1AttentionPageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    summary: V1AttentionSummaryOut
    items: list[V1AttentionItemOut]
    next_cursor: str | None = None
    total: int | None = None
    generated_at: str = Field(max_length=64)
    sort: Literal["priority"] = "priority"
    direction: SortDirection


ActivityEventTypeValue = Literal[
    "object_revision",
    "relationship_mutation",
    "comment_create",
    "audit",
]


class V1ActivityObjectOut(BaseModel):
    """The authorized visible-object reference of one activity event."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    ref: str = Field(min_length=1, max_length=256)
    object_id: str = Field(max_length=128)
    kind: ObjectKind
    label: str | None = Field(default=None, max_length=255)


class V1ActivityItemOut(BaseModel):
    """One classified activity envelope entry.

    Comment bodies, audit diffs, and project state stay in their canonical
    resources (#131/#143/#184); this envelope only carries a safe short
    description plus the detail path into the resource that owns the details.
    """

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    event_id: str = Field(min_length=1, max_length=64)
    event_type: ActivityEventTypeValue
    occurred_at: str = Field(max_length=64)
    object: V1ActivityObjectOut
    summary: str = Field(max_length=512)
    actor: str | None = Field(default=None, max_length=128)
    detail_path: str = Field(max_length=512)


class V1ActivityPageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    items: list[V1ActivityItemOut]
    next_cursor: str | None = None
    total: int | None = None
    generated_at: str = Field(max_length=64)
    sort: Literal["occurred_at"] = "occurred_at"
    direction: SortDirection
    total_status: Literal["not_requested", "exact", "budget_exhausted"]


# The known-id batch surface is bounded to 20 ids. Each id follows the same
# pattern as CatalogObjectIn so an obviously malformed id is rejected before
# any authorization lookup; concealed and missing ids stay indistinguishable
# because the rejection is a whole-request validation error, not a per-item
# status.
_OBJECT_ID_RE = re.compile(OBJECT_ID_PATTERN)
MAX_BATCH_OBJECT_IDS = 20
# A bounded whole-response size guard. When the serialized batch exceeds this
# many bytes the route returns one stable 413 payload_too_large error instead
# of truncating an item, because every returned detail item must remain
# field-equivalent to a single-object read.
MAX_BATCH_RESPONSE_BYTES = 262144
# A receive-time request-body byte bound for the known-id batch endpoint. At
# most twenty 128-character ids plus normal JSON overhead fit well below this
# constant. It is enforced before unbounded body materialization and before
# normal Pydantic parsing, so an oversized Content-Length, an absent or
# misleading length, or a chunked/streamed body are all bounded while
# receiving.
MAX_BATCH_REQUEST_BODY_BYTES = 8192


class V1ObjectContextBatchIn(BaseModel):
    """One known-id batch request and its optional read projection.

    The projection fields travel in the body so this endpoint keeps taking no
    query parameter at all. They are the same closed profile and closed field
    mask every other agent read uses.
    """

    projection: ProjectionProfile | None = Field(
        default=None,
        description=PROJECTION_DESCRIPTION,
    )
    fields: list[ProjectionSection] | None = Field(
        default=None,
        description=FIELDS_DESCRIPTION,
    )
    include_recent_comments: bool | None = Field(
        default=None,
        description=RECENT_COMMENTS_DESCRIPTION,
    )
    object_ids: list[str] = Field(
        min_length=1,
        max_length=MAX_BATCH_OBJECT_IDS,
        json_schema_extra={
            "items": {
                "type": "string",
                "pattern": OBJECT_ID_PATTERN,
                "maxLength": MAX_OBJECT_ID_LENGTH,
            },
        },
    )

    @field_validator("object_ids")
    @classmethod
    def _validate_each_id(cls, value: list[str]) -> list[str]:
        for object_id in value:
            if not isinstance(object_id, str) or not _OBJECT_ID_RE.fullmatch(object_id):
                raise ValueError("object_ids must match the canonical id pattern")
            if len(object_id) > MAX_OBJECT_ID_LENGTH:
                raise ValueError("object_ids must not exceed the canonical id length")
        return value


class V1ObjectContextBatchOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objects: list[AgentCatalogBatchItem]
    count: int


class V1ProjectedObjectContextBatchOut(BaseModel):
    """One known-id batch under a non-default read projection.

    Concealed placeholders are byte-identical to the full contract under every
    profile and field mask, so a projection cannot separate a concealed id from
    a missing one.
    """

    model_config = ConfigDict(extra="forbid")

    projection: ReadProjectionOut
    capability_sets: dict[str, list[Permission]] = Field(default_factory=dict)
    objects: list[AgentProjectedBatchItem]
    count: int


class V1RelationshipMetadata(BaseModel):
    """Canonical stored metadata of a link-shaped relationship.

    This is the returned union of every published metadata field, with the link
    and uplink vocabularies projected from the domain registry. Which fields a
    relationship may actually carry depends on its exact type and is published
    by the relationship projection; the domain enforces it on every write.
    Unset fields are omitted so empty metadata serializes as ``{}``.
    """

    model_config = ConfigDict(extra="forbid")

    source_interface: str | None = Field(default=None, min_length=1, max_length=128)
    target_interface_or_port: str | None = Field(default=None, min_length=1, max_length=128)
    link_kind: LinkKind | None = None
    primary: bool | None = None
    note: str | None = Field(default=None, min_length=1, max_length=512)
    mode: UplinkMode | None = None
    memberships: list[Membership] | None = Field(
        default=None, min_length=1, max_length=MAX_LINK_ENTRIES
    )
    routes: list[Route] | None = Field(default=None, min_length=1, max_length=MAX_LINK_ENTRIES)

    # No return annotation: Pydantic must keep the typed model schema for
    # serialization. This wrapper only removes absent fields.
    @model_serializer(mode="wrap")
    def _serialize_without_nulls(self, handler):
        metadata = {key: value for key, value in handler(self).items() if value is not None}
        if "routes" in metadata:
            metadata["routes"] = [
                {key: value for key, value in route.items() if value is not None}
                for route in metadata["routes"]
            ]
        return metadata


class V1RelationshipOut(BaseModel):
    from_ref: str
    relation_type: str
    to_ref: str
    metadata: V1RelationshipMetadata = Field(default_factory=V1RelationshipMetadata)


class V1ObjectCommandOut(BaseModel):
    catalog_object: CatalogObjectOut
    etag: str
    changed: bool
    replayed: bool = False


class V1ObjectUpdatePreviewValueOut(BaseModel):
    """One closed, bounded side of a published preview diff entry.

    `state` distinguishes an absent path, a rendered value, a value the shared
    secret redaction removed, and a rendered value cut at the published bound.
    `text` carries the exact string for a string value and the canonical JSON
    rendering for every other type; it is always `null` for `absent` and
    `redacted`, so no secret-shaped or concealed value can be reconstructed.
    """

    model_config = ConfigDict(extra="forbid")

    state: Literal["absent", "value", "redacted", "truncated"]
    type: Literal[
        "absent",
        "null",
        "boolean",
        "integer",
        "number",
        "string",
        "array",
        "object",
    ]
    text: str | None = Field(max_length=PREVIEW_DIFF_VALUE_MAX_LENGTH)


class V1ObjectUpdatePreviewDiffEntryOut(BaseModel):
    """One canonical change the proposed update would make."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(
        max_length=PREVIEW_DIFF_PATH_MAX_LENGTH,
        pattern=r"^/(?:[^~/]|~[01])*(?:/(?:[^~/]|~[01])*)*$",
        description=(
            "Canonical RFC 6901 JSON Pointer into the normalized object, or a "
            "fixed SHA-256 pointer when the exact pointer exceeds the bound."
        ),
    )
    path_state: Literal["exact", "hashed"]
    operation: Literal["added", "removed", "changed"]
    before: V1ObjectUpdatePreviewValueOut
    after: V1ObjectUpdatePreviewValueOut


class V1ObjectUpdatePreviewOut(BaseModel):
    """The read-only result of one ETag-bound full-object update preview.

    The response deliberately carries no object document: only the redacted
    structured diff, the canonical no-op answer, the base and expected result
    revisions, and one stable digest over exactly these safe published fields.
    """

    model_config = ConfigDict(extra="forbid")

    preview_contract_version: Literal[PREVIEW_CONTRACT_VERSION]
    object_id: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[a-z0-9][a-z0-9_-]*[a-z0-9]$|^[a-z0-9]$",
    )
    object_kind: ObjectKind
    changed: bool
    base_revision: int = Field(ge=1)
    base_etag: str = Field(pattern=r'^"rev-[1-9][0-9]*"$')
    expected_result_revision: int = Field(ge=1)
    expected_result_etag: str = Field(pattern=r'^"rev-[1-9][0-9]*"$')
    diff: list[V1ObjectUpdatePreviewDiffEntryOut] = Field(
        max_length=PREVIEW_DIFF_MAX_ENTRIES,
        description=(
            "Canonically ordered, bounded, redacted structured diff of the "
            "normalized proposal against the current record."
        ),
    )
    diff_digest: str = Field(
        pattern=r"^sha256:[0-9a-f]{64}$",
        description=(
            "Domain-separated SHA-256 digest of the complete safe semantic diff, "
            "including bounded-output omissions and unabridged non-secret values."
        )
    )
    diff_truncated: bool
    preview_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class V1ServiceVersionIn(BaseModel):
    """Supply only the installed version, or explicit null to remove the field."""

    model_config = ConfigDict(extra="forbid")

    running_version: Annotated[
        str, Field(min_length=1, max_length=MAX_RELEASE_VERSION_LENGTH, pattern=r"\S"),
    ] | None


class V1ServiceVersionOut(BaseModel):
    """Bounded, redacted projection of one service and its strong object ETag."""

    model_config = ConfigDict(extra="forbid")

    object_id: str = Field(max_length=MAX_OBJECT_ID_LENGTH, pattern=OBJECT_ID_PATTERN)
    revision: int = Field(ge=1)
    etag: str = Field(pattern=r'^"rev-[1-9][0-9]*"$')
    can_write: bool
    running_version: V1ObjectUpdatePreviewValueOut


class V1ServiceVersionUpdateOut(V1ServiceVersionOut):
    changed: bool


class V1ObjectRenameIn(BaseModel):
    """The complete request body of one narrow object rename.

    The body carries the proposed label and nothing else: the object is named
    by the path, the base revision by the strong `If-Match` ETag. A caller
    therefore never reconstructs an object document to change a display name,
    and no other field can be smuggled into the operation.
    """

    model_config = ConfigDict(extra="forbid")

    new_label: str = Field(min_length=1, max_length=OBJECT_LABEL_MAX_LENGTH)


class V1ObjectRenamePreviewOut(BaseModel):
    """The read-only result of one ETag-bound rename preview.

    The response shares the bounded, redacted, versioned diff contract of the
    full-object update preview. Because the proposal is the stored record with
    only `label` replaced, the diff is at once the exact rename diff and the
    published evidence that the operation touches no other path.
    """

    model_config = ConfigDict(extra="forbid")

    preview_contract_version: Literal[PREVIEW_CONTRACT_VERSION]
    object_id: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[a-z0-9][a-z0-9_-]*[a-z0-9]$|^[a-z0-9]$",
    )
    object_kind: ObjectKind
    changed: bool
    base_revision: int = Field(ge=1)
    base_etag: str = Field(pattern=r'^"rev-[1-9][0-9]*"$')
    expected_result_revision: int = Field(ge=1)
    expected_result_etag: str = Field(pattern=r'^"rev-[1-9][0-9]*"$')
    diff: list[V1ObjectUpdatePreviewDiffEntryOut] = Field(
        max_length=PREVIEW_DIFF_MAX_ENTRIES,
        description=(
            "Canonically ordered, bounded, redacted structured diff of the "
            "proposed label against the current record."
        ),
    )
    diff_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    diff_truncated: bool
    preview_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class V1ObjectRenameOut(BaseModel):
    """The applied result of one narrow object rename.

    The response is deliberately not an object document: a rename publishes the
    resource identity, the two labels, and the resulting revision only.
    """

    model_config = ConfigDict(extra="forbid")

    object_id: str
    object_kind: ObjectKind
    old_label: str
    new_label: str
    revision: int = Field(ge=1)
    etag: str = Field(pattern=r'^"rev-[1-9][0-9]*"$')
    changed: bool


class V1CredentialReferenceObjectIn(CatalogObjectIn):
    """One new credential-reference object for the service-bound command.

    It is the canonical object write contract with `kind` pinned, so every
    schema, normalization, reference, ACL-shaped-key, and secret-shaped-value
    rule of object creation applies unchanged.
    """

    kind: Literal["credential_reference"]


class V1ServiceCredentialReferenceCreateIn(BaseModel):
    """The complete request body of one service-bound credential-reference creation.

    The service is named by the path and its base revision by the strong
    `If-Match` ETag. `access_method_index` names exactly one entry of that
    revision's `data.access_methods`, as returned by the service read that
    supplied the ETag. The body carries the new object and nothing else, so no
    other service field, relationship, or grant can be smuggled into the
    operation.
    """

    model_config = ConfigDict(extra="forbid")

    access_method_index: int = Field(
        ge=0,
        strict=True,
        description=(
            "Zero-based position of the target entry in data.access_methods of "
            "the service revision named by If-Match."
        ),
    )
    credential_reference: V1CredentialReferenceObjectIn


class V1CredentialReferenceOwnerGrantOut(BaseModel):
    """The one direct grant the creator receives on the new reference."""

    model_config = ConfigDict(extra="forbid")

    principal_id: str
    role: Literal["owner"]
    scope: Literal["self"]


class V1ServiceCredentialReferenceOut(BaseModel):
    """The applied result of one service-bound credential-reference creation.

    It publishes the created object with its own ETag, the one link it received,
    the service's resulting revision, and the explicit ownership of the new
    object. An idempotent replay returns the original result unchanged, so its
    service revision may be older than the current one.
    """

    model_config = ConfigDict(extra="forbid")

    credential_reference: CatalogObjectOut
    etag: str = Field(pattern=r'^"rev-[1-9][0-9]*"$')
    service_id: str
    service_revision: int = Field(ge=1)
    service_etag: str = Field(pattern=r'^"rev-[1-9][0-9]*"$')
    access_method_index: int = Field(ge=0)
    link_path: str = Field(
        description=(
            "Canonical data path of the one list that received the new typed "
            "reference."
        ),
    )
    owner_grant: V1CredentialReferenceOwnerGrantOut
    changed: bool
    replayed: bool = False


class V1DeleteCommandOut(BaseModel):
    object_id: str
    deleted_revision: int
    changed: bool = True


class V1RelationshipCommandIn(BaseModel):
    """One relationship command payload, validated against the domain registry.

    `relation_type` is the closed registered vocabulary. The accepted endpoint
    kinds and metadata fields depend on that exact value, so the published
    schema carries one condition per relationship type and the domain validator
    enforces the same contract on every command.
    """

    model_config = ConfigDict(
        json_schema_extra={"allOf": relationship_metadata_conditions()},
    )

    from_ref: str = Field(min_length=3, max_length=192)
    relation_type: RelationType
    to_ref: str = Field(min_length=3, max_length=192)
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        json_schema_extra=metadata_union_json_schema(),
    )

    @model_validator(mode="after")
    def validate_against_relationship_registry(self) -> "V1RelationshipCommandIn":
        self.metadata = validate_relationship_request(
            from_ref=self.from_ref,
            relation_type=self.relation_type,
            to_ref=self.to_ref,
            metadata=self.metadata,
            deleting=isinstance(self, V1RelationshipDeleteIn),
        )
        return self


class V1RelationshipDeleteIn(V1RelationshipCommandIn):
    """Delete matches only the triplet. Validate optional metadata if supplied."""

    model_config = ConfigDict(
        json_schema_extra={"allOf": relationship_metadata_conditions(deleting=True)},
    )


class V1AttachedDeviceCreateIn(BaseModel):
    """One attached-device command payload.

    The device is created and attached with exactly the `attached_to` metadata
    contract; `uplinks_to`-only fields are not part of this command.
    """

    device: CatalogObjectIn
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        json_schema_extra=metadata_json_schema(ATTACHED_TO_RELATION_TYPE),
    )

    @model_validator(mode="after")
    def validate_attachment_metadata(self) -> "V1AttachedDeviceCreateIn":
        self.metadata = validate_relationship_metadata(
            ATTACHED_TO_RELATION_TYPE,
            self.metadata,
        )
        return self


class V1RelationshipCommandOut(BaseModel):
    from_ref: str
    relation_type: str
    to_ref: str
    metadata: V1RelationshipMetadata = Field(default_factory=V1RelationshipMetadata)
    object_id: str
    revision: int = Field(ge=1)
    etag: str
    changed: bool


class V1DeviceGraphNodeBaseOut(BaseModel):
    ref: str
    id: str
    kind: ObjectKind
    label: str
    capabilities: list[Permission] = Field(default_factory=list)


class V1DeviceGraphStubNodeOut(V1DeviceGraphNodeBaseOut):
    visibility: Literal["stub"] = "stub"


class V1DeviceGraphDetailNodeOut(V1DeviceGraphNodeBaseOut):
    visibility: Literal["detail"] = "detail"
    status: str
    data: dict[str, Any] = Field(default_factory=dict)
    manufacturer: str | None = None
    model: str | None = None
    category: str | None = None


class V1DeviceGraphEdgeOut(BaseModel):
    from_ref: str
    relation_type: Literal["attached_to"]
    to_ref: str
    metadata: V1RelationshipMetadata = Field(default_factory=V1RelationshipMetadata)


V1DeviceGraphNodeOut = Annotated[
    V1DeviceGraphDetailNodeOut | V1DeviceGraphStubNodeOut,
    Field(discriminator="visibility"),
]


class V1DeviceGraphOut(BaseModel):
    object_ref: str
    nodes: list[V1DeviceGraphNodeOut] = Field(default_factory=list)
    edges: list[V1DeviceGraphEdgeOut] = Field(default_factory=list)
    upstream_path: list[str] = Field(default_factory=list)
    downstream_refs: list[str] = Field(default_factory=list)


class V1NetworkTopologyNodeBaseOut(BaseModel):
    ref: str
    id: str
    kind: ObjectKind
    label: str
    capabilities: list[Permission] = Field(default_factory=list)


class V1NetworkTopologyStubNodeOut(V1NetworkTopologyNodeBaseOut):
    visibility: Literal["stub"] = "stub"


class V1NetworkTopologyDetailNodeOut(V1NetworkTopologyNodeBaseOut):
    visibility: Literal["detail"] = "detail"
    status: str
    data: dict[str, Any] = Field(default_factory=dict)
    category: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    location: str | None = None


V1NetworkTopologyNodeOut = Annotated[
    V1NetworkTopologyDetailNodeOut | V1NetworkTopologyStubNodeOut,
    Field(discriminator="visibility"),
]


class V1NetworkTopologyEdgeOut(BaseModel):
    from_ref: str
    relation_type: Literal["hosts", "attached_to", "uplinks_to"]
    to_ref: str
    metadata: V1RelationshipMetadata = Field(default_factory=V1RelationshipMetadata)


class V1NetworkTopologyPathOut(BaseModel):
    refs: list[str] = Field(default_factory=list)
    status: Literal["complete", "incomplete"]


class V1NetworkTopologyOut(BaseModel):
    object_ref: str
    nodes: list[V1NetworkTopologyNodeOut] = Field(default_factory=list)
    edges: list[V1NetworkTopologyEdgeOut] = Field(default_factory=list)
    paths: list[V1NetworkTopologyPathOut] = Field(default_factory=list)
    resolution: Literal["direct", "inherited"] | None = None
    resolution_source: Literal["host", "system", "placement_host", "network"] | None = None
    resolution_source_ref: str | None = None
    placement_path: list[str] = Field(default_factory=list)
    status: Literal["complete", "incomplete", "unconnected"]
    truncated: bool = False


class V1NetworkMembershipOut(Membership):
    source_ref: str
    network_ref: str
    inherited: bool


class V1NetworkRouteOut(Route):
    source_ref: str
    via_ref: str


class V1NetworkPathOut(BaseModel):
    object_ref: str
    destination: str | None
    status: Literal["inventory", "matched", "ambiguous", "no_match"]
    memberships: list[V1NetworkMembershipOut]
    routes: list[V1NetworkRouteOut]


class V1RelationshipPageOut(BaseModel):
    items: list[V1RelationshipOut]
    next_cursor: str | None = None
    total: int | None = None
    sort: Literal["relation_type"] = "relation_type"
    direction: SortDirection


class V1AuditEventOut(BaseModel):
    id: int
    action: str
    actor: str
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class V1AuditPageOut(BaseModel):
    items: list[V1AuditEventOut]
    next_cursor: str | None = None
    total: int | None = None
    sort: Literal["created_at"] = "created_at"
    direction: SortDirection


class V1AuditSummaryOut(BaseModel):
    id: int
    action: str
    actor: str
    created_at: str
    summary: str
    summary_truncated: bool
    changed_fields: list[str] | None = Field(description="Null when no structured diff is recorded")
    changed_fields_truncated: bool
    has_details: Literal[True] = True


class V1AuditSummaryPageOut(BaseModel):
    projection: Literal["summary"] = "summary"
    items: list[V1AuditSummaryOut]
    next_cursor: str | None
    total: int | None
    sort: Literal["created_at"] = "created_at"
    direction: SortDirection


class V1AuditPartOut(BaseModel):
    projection: Literal["part"] = "part"
    event_id: int
    offset: int
    fragment: str = Field(description="Concatenate in cursor order, then parse the event JSON once")
    next_cursor: str | None


class V1TopologyPortOut(BaseModel):
    label: str
    value: str


class V1TopologyNodeOut(BaseModel):
    visibility: Literal["detail"] = "detail"
    capabilities: list[Permission] = Field(default_factory=list)
    ref: str
    id: str
    kind: ObjectKind
    label: str
    status: str
    data: dict[str, Any] = Field(default_factory=dict)
    ports: list[V1TopologyPortOut] = Field(default_factory=list)


class V1TopologyStubNodeOut(BaseModel):
    visibility: Literal["stub"] = "stub"
    capabilities: list[Permission] = Field(default_factory=list)
    ref: str
    id: str
    kind: ObjectKind
    label: str


V1TopologyReadNodeOut = V1TopologyNodeOut | V1TopologyStubNodeOut


class V1TopologyChainOut(BaseModel):
    hosts: list[V1TopologyReadNodeOut] = Field(default_factory=list)
    systems: list[V1TopologyReadNodeOut] = Field(default_factory=list)
    services: list[V1TopologyReadNodeOut] = Field(default_factory=list)


class V1TopologyOut(BaseModel):
    object_ref: str
    chains: list[V1TopologyChainOut] = Field(default_factory=list)


class V1PrincipalSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    login: str
    display_name: str
    principal_type: Literal["human", "service_account"]
    active: bool


class V1DirectGrantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    principal: V1PrincipalSummaryOut
    role: Role
    scope: GrantScope
    created_at: str
    updated_at: str


class V1EffectiveGrantSourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    grant_id: int
    anchor_object_id: str
    anchor_object_kind: str
    anchor_object_label: str
    role: Role
    scope: GrantScope
    direct: bool


class V1EffectivePrincipalAccessOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    principal: V1PrincipalSummaryOut
    permissions: list[Permission]
    sources: list[V1EffectiveGrantSourceOut]
    global_authorities: list[GlobalAuthorityOut] = Field(default_factory=list)


class V1OwnerCoverageOut(BaseModel):
    """Active object Owner sources; a global catalog role is never counted."""

    model_config = ConfigDict(from_attributes=True)

    state: Literal["owned", "ownerless"]
    direct_active_owner_grants: int = Field(ge=0)
    inherited_active_owner_grants: int = Field(ge=0)
    inactive_direct_owner_grants: int = Field(ge=0)
    actor_has_owner_source: bool
    actor_has_global_authority: bool = False
    adoption_available: bool


class V1ObjectAccessOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    object_id: str
    revision: int = Field(ge=1)
    etag: str
    direct_grants: list[V1DirectGrantOut]
    effective_access: list[V1EffectivePrincipalAccessOut]
    owner_coverage: V1OwnerCoverageOut


class V1PrincipalSearchOut(BaseModel):
    items: list[V1PrincipalSummaryOut]


class V1ScopePreviewObjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    label: str
    direct: bool


class V1GrantScopePreviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    object_id: str
    scope: GrantScope
    affected_objects: list[V1ScopePreviewObjectOut]
    role: Role | None = None
    permissions: list[Permission] = Field(default_factory=list)


class V1GrantCreateIn(BaseModel):
    principal_id: str = Field(min_length=1, max_length=36)
    role: Role
    scope: GrantScope


class V1GrantUpdateIn(BaseModel):
    role: Role
    scope: GrantScope


class V1GrantCommandOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    object_id: str
    revision: int = Field(ge=1)
    etag: str
    changed: bool
    grant: V1DirectGrantOut | None = None
    revoked_grant_id: int | None = None


class V1OwnerAdoptionIn(BaseModel):
    principal_id: str = Field(min_length=1, max_length=36)


class V1OwnerAdoptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    object_id: str
    revision: int = Field(ge=1)
    etag: str
    changed: bool
    grant: V1DirectGrantOut
    previous_owner_count: int = Field(ge=0)
    inactive_direct_owner_grants: int = Field(ge=0)
