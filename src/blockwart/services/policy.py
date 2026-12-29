from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import and_, case, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session, aliased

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
    object_ids: set[str] | None = None,
) -> PolicySnapshot:
    """Build policy; activity may retain global authority without catalog IDs.

    The non-materialized form is only for consumers that interpret
    ``global_authorities`` directly. Generic per-object policy methods require
    the default materialized form. When object_ids is supplied, even global
    object permissions are restricted to those existing IDs; the resulting
    snapshot must not be used for a different object or a catalog cursor.
    """
    row = session.execute(
        select(Principal.active, Principal.catalog_role, Principal.project_creator).where(
            Principal.id == principal_id
        )
    ).first()
    return _policies(
        session, {principal_id: global_authorities_for_principal(row)}, object_ids=object_ids,
        materialize_global_permissions=materialize_global_permissions,
    )[principal_id]


def policies_for_object(
    session: Session, principals: Collection[Principal], object_id: str,
) -> dict[str, PolicySnapshot]:
    """Evaluate one known object for already loaded principals in one reach query."""
    return _policies(
        session,
        {principal.id: global_authorities_for_principal(principal) for principal in principals},
        object_ids={object_id}, materialize_global_permissions=True,
    )


def _policies(
    session: Session, authorities: dict[str, tuple[GlobalAuthority, ...]], *,
    object_ids: set[str] | None, materialize_global_permissions: bool,
) -> dict[str, PolicySnapshot]:
    roots = active_grant_roots().add_columns(ObjectGrant.principal_id).where(
        ObjectGrant.principal_id.in_(authorities)
    )
    reach = grant_reach_cte(roots, name="authorized_object_reach")
    statement = select(
        reach.c.principal_id, reach.c.grant_id, reach.c.anchor_object_id,
        reach.c.object_id, reach.c.role, reach.c.scope,
    )
    if object_ids is not None:
        # Restrict the result, never the traversal. A responsibility grant
        # can expose metadata through a *different* reached asset.
        source = aliased(CatalogObject)
        # Filter candidate documents in PostgreSQL. The canonical metadata
        # check below still decides the grant, including for legacy text that
        # Python can read but PostgreSQL cannot represent as jsonb.
        linked = func.jsonb_path_exists(
            cast(source.data_json, JSONB),
            "$ ? (exists (@.credential_references[*] ? (@ == $ref))"
            " || exists (@.auth.credential_references[*] ? (@ == $ref))"
            " || exists (@.access_methods[*].credential_references[*] ? (@ == $ref)))",
            func.jsonb_build_object("ref", literal("credential_reference:") + CatalogObject.id),
        )
        reference = (
            select(1)
            .select_from(source)
            .join(CatalogObject, case(
                (func.pg_input_is_valid(source.data_json, "jsonb"), linked), else_=True,
            ))
            .where(
                source.id == reach.c.object_id,
                CatalogObject.id.in_(object_ids),
                CatalogObject.kind == "credential_reference",
            )
            .exists()
        )
        statement = statement.where(or_(
            reach.c.object_id.in_(object_ids),
            and_(reach.c.scope == GrantScope.RESPONSIBILITY, reference),
        ))
    rows = session.execute(
        statement.distinct().order_by(reach.c.object_id, reach.c.grant_id)
    ).all()

    grants = {key: defaultdict(list) for key in authorities}
    for row in rows:
        if object_ids is None or row.object_id in object_ids:
            grants[row.principal_id][row.object_id].append(EffectiveGrant(
                grant_id=row.grant_id, anchor_object_id=row.anchor_object_id,
                object_id=row.object_id, role=Role(row.role), scope=GrantScope(row.scope),
            ))
    metadata = defaultdict(list)
    _add_responsibility_reference_metadata(session, rows, defaultdict(set), metadata)
    if metadata:
        owners = {row.grant_id: row.principal_id for row in rows}
        for target, sources in metadata.items():
            if object_ids is None or target in object_ids:
                for source in sources:
                    grants[owners[source.grant_id]][target].append(source)

    snapshots = {}
    global_ids = None
    for principal_id, sources in authorities.items():
        permissions = defaultdict(set)
        global_permissions = frozenset(p for source in sources for p in source.permissions)
        if global_permissions and materialize_global_permissions:
            if global_ids is None:
                ids = select(CatalogObject.id)
                if object_ids is not None:
                    ids = ids.where(CatalogObject.id.in_(object_ids))
                global_ids = session.scalars(ids).all()
            for key in global_ids:
                permissions[key].update(global_permissions)
        for key, entries in grants[principal_id].items():
            for grant in entries:
                permissions[key].update(permissions_for_role(grant.role))
        snapshots[principal_id] = PolicySnapshot(
            principal_id=principal_id,
            _permissions={key: frozenset(values) for key, values in permissions.items()},
            _grants={key: tuple(entries) for key, entries in grants[principal_id].items()},
            _global_authorities=sources,
        )
    return snapshots


def global_authorities_for_principal(row) -> tuple[GlobalAuthority, ...]:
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
