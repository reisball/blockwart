from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from blockwart.domain.auth import (
    CatalogRole,
    GrantScope,
    Permission,
    PlatformRole,
    PrincipalType,
    Role,
)
from blockwart.schemas.catalog import ObjectKind

SERVICE_TOKEN_MIN_TTL_SECONDS = 300
SERVICE_TOKEN_MAX_TTL_SECONDS = 31_536_000


class PrincipalAdminSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    principal_type: PrincipalType
    login: str
    display_name: str
    active: bool
    platform_role: PlatformRole | None = None
    catalog_role: CatalogRole | None = None
    project_creator: bool = False
    revision: int = Field(ge=1)
    etag: str
    created_at: str
    updated_at: str
    last_used_at: str | None = None


class PrincipalAdminListOut(BaseModel):
    items: list[PrincipalAdminSummaryOut]
    next_cursor: str | None = None


class DirectPrincipalGrantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    grant_id: int
    object_id: str
    object_kind: str
    object_label: str
    object_revision: int = Field(ge=1)
    object_etag: str
    role: Role
    scope: GrantScope
    created_at: str
    updated_at: str


class PrincipalGrantSourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    grant_id: int
    anchor_object_id: str
    anchor_object_kind: str
    anchor_object_label: str
    role: Role
    scope: GrantScope
    direct: bool


class EffectivePrincipalGrantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    object_id: str
    object_kind: str
    object_label: str
    permissions: list[Permission]
    sources: list[PrincipalGrantSourceOut]
    global_authorities: list[GlobalAuthorityOut] = Field(default_factory=list)


class PrincipalTokenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    audience: Literal["api", "mcp"]
    token_prefix: str
    active: bool
    expires_at: str | None = None
    revoked_at: str | None = None
    rotated_at: str | None = None
    created_at: str
    last_used_at: str | None = None


class GlobalAuthorityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source: Literal["catalog_owner", "catalog_viewer", "project_creator"]
    permissions: list[Permission]
    # Creating a top-level root has no object to carry a permission, so the
    # kinds a catalog role may create as roots are reported separately. A
    # project creator therefore reports no permission and exactly one kind.
    root_kinds: list[ObjectKind] = Field(default_factory=list)


class PrincipalAdminMetadataOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    principal: PrincipalAdminSummaryOut
    global_authorities: list[GlobalAuthorityOut]
    assignments: Literal["not_requested"] = "not_requested"


class PrincipalAdminDetailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    principal: PrincipalAdminSummaryOut
    direct_grants: list[DirectPrincipalGrantOut]
    effective_access: list[EffectivePrincipalGrantOut]
    global_authorities: list[GlobalAuthorityOut] = Field(default_factory=list)
    service_tokens: list[PrincipalTokenOut]


class PrincipalAssignmentPageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    assignment_type: Literal["direct", "effective"]
    direct_grants: list[DirectPrincipalGrantOut]
    effective_access: list[EffectivePrincipalGrantOut]
    next_cursor: str | None = None


class PrincipalCreateIn(BaseModel):
    principal_type: PrincipalType
    login: str = Field(min_length=3, max_length=128)
    display_name: str = Field(min_length=1, max_length=255)
    password: str | None = Field(default=None, min_length=12, max_length=1024)
    platform_role: PlatformRole | None = None


class PrincipalUpdateIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=255)
    active: bool
    platform_role: PlatformRole | None


class PrincipalGrantCreateIn(BaseModel):
    object_id: str = Field(min_length=1, max_length=128)
    role: Role
    scope: GrantScope


class PrincipalGrantUpdateIn(PrincipalGrantCreateIn):
    pass


class PrincipalMutationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    principal: PrincipalAdminSummaryOut
    changed: bool


class CatalogRoleMutationIn(BaseModel):
    """Dedicated catalog-role command body, separate from generic principal update."""

    catalog_role: CatalogRole | None
    current_admin_password: str | None = Field(default=None, min_length=1, max_length=1024)


class ProjectCreatorMutationIn(BaseModel):
    project_creator: bool
    current_admin_password: str | None = Field(default=None, min_length=1, max_length=1024)


class PasswordResetIn(BaseModel):
    new_password: str = Field(min_length=12, max_length=1024)
    current_admin_password: str | None = Field(default=None, min_length=1, max_length=1024)


class ServiceTokenIssueIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    audience: Literal["api", "mcp"] = "api"
    expires_in_seconds: int | None = Field(
        default=None,
        ge=SERVICE_TOKEN_MIN_TTL_SECONDS,
        le=SERVICE_TOKEN_MAX_TTL_SECONDS,
    )
    current_admin_password: str | None = Field(default=None, min_length=1, max_length=1024)


class ServiceTokenRotateIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    audience: Literal["api", "mcp"] | None = None
    expires_in_seconds: int | None = Field(
        default=None,
        ge=SERVICE_TOKEN_MIN_TTL_SECONDS,
        le=SERVICE_TOKEN_MAX_TTL_SECONDS,
    )
    current_admin_password: str | None = Field(default=None, min_length=1, max_length=1024)


class ServiceTokenRevokeIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)


class PrincipalCredentialOut(BaseModel):
    principal: PrincipalAdminSummaryOut
    changed: bool
    token: str | None = None
    token_name: str | None = None
    token_audience: Literal["api", "mcp"] | None = None
    token_expires_at: str | None = None
    disclosure: Literal["none", "one_time"] = "none"
