from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import and_, literal, or_, select
from sqlalchemy.orm import Session

from blockwart.domain.auth import (
    REFERENCE_CONTENT_ROLES,
    CatalogRole,
    GrantScope,
    ObjectVisibility,
    Permission,
    Role,
    permissions_for_catalog_role,
    permissions_for_role,
    root_kinds_for_catalog_role,
)
from blockwart.models import CatalogObject, ObjectGrant, Principal
from blockwart.schemas.catalog import OBJECT_KINDS
from blockwart.services.grant_reach import RESPONSIBILITY_KINDS, grant_reach_cte


class AuthorizationDenied(PermissionError):
    """The principal does not have the requested object permission."""


@dataclass(frozen=True)
class EffectiveGrant:
    grant_id: int
    anchor_object_id: str
    object_id: str
    role: Role
    scope: GrantScope


class GlobalPolicySource(StrEnum):
    """Provenance of permissions that are not backed by an object grant."""

    CATALOG_OWNER = "catalog_owner"
    CATALOG_VIEWER = "catalog_viewer"
    PROJECT_CREATOR = "project_creator"


@dataclass(frozen=True)
class GlobalAuthority:
    """One catalog-level authority the principal holds through a catalog role.

    ``permissions`` are catalog-wide object permissions and may be empty:
    creating a top-level root is not an object permission, because a root has
    no object to hold one, so it is carried by ``root_kinds`` instead. A
    project creator therefore appears here with no permission and exactly one
    creatable root kind.
    """

    source: GlobalPolicySource
    permissions: frozenset[Permission]
    root_kinds: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PolicySnapshot:
    principal_id: str
    _permissions: dict[str, frozenset[Permission]]
    _grants: dict[str, tuple[EffectiveGrant, ...]]
    _global_authorities: tuple[GlobalAuthority, ...] = ()

    def permissions_for(self, object_id: str) -> frozenset[Permission]:
        return self._permissions.get(object_id, frozenset())

    def grants_for(self, object_id: str) -> tuple[EffectiveGrant, ...]:
        """Return only real object grants; global authority is never a grant."""
        return self._grants.get(object_id, ())

    @property
    def global_authorities(self) -> tuple[GlobalAuthority, ...]:
        return self._global_authorities

    def has_global_authority(self, source: GlobalPolicySource | str) -> bool:
        resolved = GlobalPolicySource(source)
        return any(
            authority.source == resolved
            for authority in self._global_authorities
        )

    def creatable_root_kinds(self) -> frozenset[str]:
        """Root kinds this snapshot's catalog role authorizes, if any."""
        return frozenset(
            kind
            for authority in self._global_authorities
            for kind in authority.root_kinds
        )

    def can(
        self,
        permission: Permission | str,
        object_id: str,
    ) -> bool:
        return Permission(permission) in self.permissions_for(object_id)

    def require(
        self,
        permission: Permission | str,
        object_id: str,
    ) -> None:
        if not self.can(permission, object_id):
            raise AuthorizationDenied("object permission denied")

    def authorized_ids(
        self,
        permission: Permission | str,
    ) -> frozenset[str]:
        resolved = Permission(permission)
        return frozenset(
            object_id
            for object_id, permissions in self._permissions.items()
            if resolved in permissions
        )

    def visibility_for(self, object_id: str) -> ObjectVisibility:
        permissions = self.permissions_for(object_id)
        if Permission.READ in permissions:
            return ObjectVisibility.DETAIL
        if Permission.DISCOVER in permissions:
            return ObjectVisibility.STUB
        return ObjectVisibility.NONE

    def fingerprint(self) -> str:
        """Bind cursors and principal-scoped read state to this exact policy."""
        payload = {
            "global": [
                {
                    "source": authority.source.value,
                    "permissions": sorted(
                        permission.value for permission in authority.permissions
                    ),
                    "root_kinds": sorted(authority.root_kinds),
                }
                for authority in sorted(
                    self._global_authorities,
                    key=lambda authority: authority.source.value,
                )
            ],
            "objects": [
                {
                    "object_id": object_id,
                    "permissions": sorted(permission.value for permission in permissions),
                    "grants": [
                        {
                            "anchor": grant.anchor_object_id,
                            "grant_id": grant.grant_id,
                            "role": grant.role.value,
                            "scope": grant.scope.value,
                        }
                        for grant in self.grants_for(object_id)
                    ],
                }
                for object_id, permissions in sorted(self._permissions.items())
            ],
        }
        serialized = json.dumps(
            payload,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:24]


def active_grant_roots():
    """Valid grant anchors for policy and placement projections."""
    object_ref = CatalogObject.kind + literal(":") + CatalogObject.id
    return (
        select(
            ObjectGrant.id.label("grant_id"),
            ObjectGrant.object_id.label("anchor_object_id"),
            CatalogObject.id.label("object_id"),
            object_ref.label("object_ref"),
            CatalogObject.kind.label("object_kind"),
            ObjectGrant.role.label("role"),
            ObjectGrant.scope.label("scope"),
        )
        .join(
            Principal,
            Principal.id == ObjectGrant.principal_id,
        )
        .join(
            CatalogObject,
            CatalogObject.id == ObjectGrant.object_id,
        )
        .where(
            Principal.active.is_(True),
            or_(
                ObjectGrant.scope != GrantScope.RESPONSIBILITY,
                and_(ObjectGrant.role == Role.OWNER,
                     CatalogObject.kind.in_(RESPONSIBILITY_KINDS)),
            ),
            # Raw/legacy malformed content-role grants are not authority, even
            # for metadata, and must never seed placement inheritance.
            or_(
                ObjectGrant.role.not_in(REFERENCE_CONTENT_ROLES),
                and_(
                    CatalogObject.kind == "credential_reference",
                    ObjectGrant.scope == GrantScope.SELF,
                ),
            ),
        )
    )


def policy_for_principal(
    session: Session,
    principal_id: str,
    *,
    materialize_global_permissions: bool = True,
) -> PolicySnapshot:
    """Build policy; activity may retain global authority without catalog IDs.

    The non-materialized form is only for consumers that interpret
    ``global_authorities`` directly. Generic per-object policy methods require
    the default materialized form.
    """
    global_authorities = _global_authorities_for_principal(session, principal_id)
    roots = active_grant_roots().where(ObjectGrant.principal_id == principal_id)
    reach = grant_reach_cte(roots, name="authorized_object_reach")
    rows = session.execute(
        select(
            reach.c.grant_id,
            reach.c.anchor_object_id,
            reach.c.object_id,
            reach.c.role,
            reach.c.scope,
        )
        .distinct()
        .order_by(
            reach.c.object_id,
            reach.c.grant_id,
        )
    ).all()

    permissions_by_object: dict[str, set[Permission]] = defaultdict(set)
    grants_by_object: dict[str, list[EffectiveGrant]] = defaultdict(list)
    global_permissions = frozenset(
        permission
        for authority in global_authorities
        for permission in authority.permissions
    )
    if global_permissions and materialize_global_permissions:
        # Global authority is computed per request over the current catalog
        # instead of being materialized as wildcard or per-object grants. A
        # catalog role that carries no object permission — the project creator
        # — must not touch this projection at all, so an object it has no
        # access to never gains an empty entry here.
        for object_id in session.scalars(select(CatalogObject.id)).all():
            permissions_by_object[str(object_id)].update(global_permissions)
    for row in rows:
        role = Role(str(row.role))
        scope = GrantScope(str(row.scope))
        object_id = str(row.object_id)
        permissions_by_object[object_id].update(permissions_for_role(role))
        grants_by_object[object_id].append(
            EffectiveGrant(
                grant_id=int(row.grant_id),
                anchor_object_id=str(row.anchor_object_id),
                object_id=object_id,
                role=role,
                scope=scope,
            )
        )
    _add_responsibility_reference_metadata(
        session, rows, permissions_by_object, grants_by_object,
    )
    return PolicySnapshot(
        principal_id=principal_id,
        _permissions={
            object_id: frozenset(permissions)
            for object_id, permissions in permissions_by_object.items()
        },
        _grants={
            object_id: tuple(grants)
            for object_id, grants in grants_by_object.items()
        },
        _global_authorities=global_authorities,
    )


def _global_authorities_for_principal(
    session: Session,
    principal_id: str,
) -> tuple[GlobalAuthority, ...]:
    row = session.execute(
        select(Principal.active, Principal.catalog_role, Principal.project_creator).where(
            Principal.id == principal_id
        )
    ).first()
    if row is None or not row.active:
        return ()
    authorities = []
    if row.catalog_role is not None:
        role = CatalogRole(row.catalog_role)
        root_kinds = root_kinds_for_catalog_role(role)
        authorities.append(GlobalAuthority(
            source=GlobalPolicySource(role.value),
            permissions=permissions_for_catalog_role(role),
            root_kinds=frozenset(OBJECT_KINDS) if root_kinds is None else root_kinds,
        ))
    if row.project_creator and row.catalog_role != CatalogRole.PROJECT_CREATOR:
        authorities.append(GlobalAuthority(
            source=GlobalPolicySource.PROJECT_CREATOR,
            permissions=frozenset(),
            root_kinds=frozenset({"project"}),
        ))
    return tuple(authorities)


def _add_responsibility_reference_metadata(
    session: Session, rows, permissions_by_object, grants_by_object,
) -> None:
    responsibility_rows = [row for row in rows if row.scope == GrantScope.RESPONSIBILITY]
    if not responsibility_rows:
        return
    object_ids = {row.object_id for row in responsibility_rows}
    documents = dict(session.execute(
        select(CatalogObject.id, CatalogObject.data_json)
        .where(CatalogObject.id.in_(object_ids))
    ).all())
    references = {}
    for object_id, raw in documents.items():
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        values = list(data.get("credential_references", [])) if isinstance(
            data.get("credential_references"), list,
        ) else []
        auth = data.get("auth")
        if isinstance(auth, dict) and isinstance(auth.get("credential_references"), list):
            values.extend(auth["credential_references"])
        methods = data.get("access_methods")
        if isinstance(methods, list):
            for method in methods:
                if (isinstance(method, dict)
                        and isinstance(method.get("credential_references"), list)):
                    values.extend(method["credential_references"])
        references[object_id] = {
            value.split(":", 1)[1] for value in values
            if isinstance(value, str) and value.startswith("credential_reference:")
        }
    targets = {ref for refs in references.values() for ref in refs}
    if not targets:
        return
    valid_targets = set(session.scalars(select(CatalogObject.id).where(
        CatalogObject.id.in_(targets), CatalogObject.kind == "credential_reference",
    )).all())
    seen = set()
    for row in responsibility_rows:
        for reference_id in references.get(row.object_id, set()) & valid_targets:
            key = (row.grant_id, reference_id)
            if key in seen:
                continue
            seen.add(key)
            permissions_by_object[reference_id].update(permissions_for_role(Role.VIEWER))
            # The effective role here is Viewer, not an Owner source. The real
            # grant ID, responsibility scope and anchor remain inspectable.
            grants_by_object[reference_id].append(EffectiveGrant(
                grant_id=int(row.grant_id), anchor_object_id=str(row.anchor_object_id),
                object_id=reference_id, role=Role.VIEWER, scope=GrantScope.RESPONSIBILITY,
            ))
