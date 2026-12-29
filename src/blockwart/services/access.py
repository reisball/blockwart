from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func, literal, or_, select
from sqlalchemy.orm import Session, aliased

from blockwart.domain.auth import CatalogRole, GrantScope, Role, validate_grant_target
from blockwart.models import CatalogObject, ObjectGrant, Principal, Relationship
from blockwart.services.audit import add_audit_event
from blockwart.services.grant_reach import (
    AUTHORITY_RELATION_TYPES,
    RESPONSIBILITY_KINDS,
    grant_reach_cte,
    valid_owner_grant_condition,
)


class AccessGrantError(ValueError):
    """Stable domain error for invalid object-grant mutations."""


class LastOwnerError(AccessGrantError):
    """Removing the grant would leave an object without an effective owner."""


class LastCatalogOwnerError(AccessGrantError):
    """The change would remove the last active global catalog owner."""


class OwnerCoverageError(AccessGrantError):
    """The catalog is empty or lacks active per-object Owner-grant coverage."""

    def __init__(self, code: str) -> None:
        super().__init__("catalog Owner coverage invariant failed")
        self.code = code


def lock_principal_rows(
    session: Session,
    principal_ids: Iterable[str],
    *,
    include_active_catalog_owners: bool = False,
    include_owner_grant_principals: bool = False,
    return_requested_only: bool = False,
) -> dict[str, Principal]:
    """Lock and refresh principal state in deterministic principal-ID order."""
    requested = sorted(frozenset(principal_ids))
    predicate = Principal.id.in_(requested)
    if include_active_catalog_owners:
        predicate = or_(
            predicate,
            (
                Principal.active.is_(True)
                & (Principal.catalog_role == CatalogRole.CATALOG_OWNER)
            ),
        )
    if include_owner_grant_principals:
        predicate = or_(
            predicate,
            Principal.id.in_(
                select(ObjectGrant.principal_id).where(ObjectGrant.role == Role.OWNER)
            ),
        )
    statement = (
        select(Principal)
        .where(predicate)
        .order_by(Principal.id)
        .with_for_update(of=Principal)
    )
    if return_requested_only:
        # Keep all lock participants and their order, but only return the
        # requested principals to the command. Do not push this filter inside.
        locked = aliased(Principal, statement.cte("locked_principals").prefix_with("MATERIALIZED"))
        statement = select(locked).where(locked.id.in_(requested))
    rows = session.scalars(statement.execution_options(populate_existing=True)).all()
    return {row.id: row for row in rows}


def create_object_grant(
    session: Session,
    *,
    principal_id: str,
    object_id: str,
    role: Role | str,
    scope: GrantScope | str,
    actor_principal_id: str | None = None,
    channel: str = "system",
    request_id: str | None = None,
) -> ObjectGrant:
    resolved_role = Role(role)
    resolved_scope = GrantScope(scope)
    principal = session.get(Principal, principal_id)
    catalog_object = session.get(CatalogObject, object_id)
    if principal is None:
        raise AccessGrantError("principal not found")
    if catalog_object is None:
        raise AccessGrantError("catalog object not found")
    try:
        validate_grant_target(resolved_role, resolved_scope, object_kind=catalog_object.kind)
    except ValueError as exc:
        raise AccessGrantError(str(exc)) from exc
    if actor_principal_id is not None and session.get(Principal, actor_principal_id) is None:
        raise AccessGrantError("actor principal not found")
    existing = session.scalar(
        select(ObjectGrant).where(
            ObjectGrant.principal_id == principal_id,
            ObjectGrant.object_id == object_id,
            ObjectGrant.role == resolved_role,
            ObjectGrant.scope == resolved_scope,
        )
    )
    if existing is not None:
        return existing

    old_revision = catalog_object.revision
    catalog_object.revision += 1
    grant = ObjectGrant(
        principal_id=principal_id,
        object_id=object_id,
        role=resolved_role,
        scope=resolved_scope,
        created_by_principal_id=actor_principal_id,
    )
    session.add(grant)
    session.flush()
    add_audit_event(
        session,
        object_id=object_id,
        action="grant_create",
        actor=actor_principal_id or "system",
        details={
            "principal_id": principal_id,
            "role": resolved_role,
            "scope": resolved_scope,
            "channel": channel,
            "request_id": request_id,
            "old_revision": old_revision,
            "new_revision": catalog_object.revision,
        },
    )
    session.flush()
    return grant


def revoke_object_grant(
    session: Session,
    *,
    grant_id: int,
    actor_principal_id: str | None = None,
    channel: str = "system",
    request_id: str | None = None,
) -> bool:
    grant = session.get(ObjectGrant, grant_id)
    if grant is None:
        return False
    lock_grant_command_state(
        session,
        actor_principal_id=actor_principal_id,
        object_id=grant.object_id,
        extra_principal_ids=(grant.principal_id,),
    )
    grant = session.scalar(
        select(ObjectGrant)
        .where(ObjectGrant.id == grant_id)
        .execution_options(populate_existing=True)
    )
    if grant is None:
        return False
    ensure_owner_coverage_after_exclusions(
        session,
        excluded_grant_ids=(grant.id,),
    )

    catalog_object = session.get(CatalogObject, grant.object_id)
    if catalog_object is None:
        raise AccessGrantError("catalog object not found")
    old_revision = catalog_object.revision
    catalog_object.revision += 1
    details = {
        "principal_id": grant.principal_id,
        "role": grant.role,
        "scope": grant.scope,
        "channel": channel,
        "request_id": request_id,
        "old_revision": old_revision,
        "new_revision": catalog_object.revision,
    }
    session.delete(grant)
    add_audit_event(
        session,
        object_id=catalog_object.id,
        action="grant_revoke",
        actor=actor_principal_id or "system",
        details=details,
    )
    session.flush()
    return True


def ensure_principal_deactivation_preserves_owner_coverage(
    session: Session,
    *,
    principal_id: str,
) -> None:
    lock_owner_coverage_state(session, extra_principal_ids=(principal_id,))
    ensure_active_catalog_owner_remains(
        session,
        excluded_principal_ids=(principal_id,),
    )
    ensure_owner_coverage_after_exclusions(
        session,
        excluded_principal_ids=(principal_id,),
    )


def ensure_active_catalog_owner_remains(
    session: Session,
    *,
    excluded_principal_ids: Iterable[str] = (),
) -> None:
    """Fail closed before a change would remove the last active catalog owner."""
    excluded_principals = frozenset(excluded_principal_ids)
    current = active_catalog_owner_ids(session)
    if not current or not (current & excluded_principals):
        return
    if not current - excluded_principals:
        raise LastCatalogOwnerError("at least one active catalog owner is required")


def active_catalog_owner_ids(
    session: Session,
    *,
    excluded_principal_ids: Iterable[str] = (),
) -> set[str]:
    excluded_principals = frozenset(excluded_principal_ids)
    statement = (
        select(Principal.id)
        .where(
            Principal.active.is_(True),
            Principal.catalog_role == CatalogRole.CATALOG_OWNER,
        )
        .order_by(Principal.id)
        .with_for_update()
    )
    if excluded_principals:
        statement = statement.where(Principal.id.not_in(excluded_principals))
    return {str(value) for value in session.scalars(statement).all()}


def ensure_owner_coverage_after_exclusions(
    session: Session,
    *,
    excluded_grant_ids: Iterable[int] = (),
    excluded_principal_ids: Iterable[str] = (),
) -> None:
    excluded_grants = frozenset(excluded_grant_ids)
    excluded_principals = frozenset(excluded_principal_ids)
    lock_owner_coverage_state(
        session,
        extra_principal_ids=excluded_principals,
    )
    active_owner_grants = _locked_active_owner_grants(session)
    affected_grants = [
        grant
        for grant in active_owner_grants
        if (
            grant.id in excluded_grants
            or grant.principal_id in excluded_principals
        )
    ]
    affected_ids = {
        object_id
        for grant in affected_grants
        for object_id in grant_affected_object_ids(session, grant)
    }
    if not affected_ids:
        return
    covered_ids = owner_grant_covered_object_ids(
        session,
        lock=False,
        excluded_grant_ids=excluded_grants,
        excluded_principal_ids=excluded_principals,
    )
    if affected_ids - covered_ids:
        raise LastOwnerError("owner change would orphan object access")


def active_owner_covered_object_ids(
    session: Session,
    *,
    excluded_grant_ids: Iterable[int] = (),
    excluded_principal_ids: Iterable[str] = (),
) -> set[str]:
    excluded_grants = frozenset(excluded_grant_ids)
    excluded_principals = frozenset(excluded_principal_ids)
    lock_owner_coverage_state(
        session,
        extra_principal_ids=excluded_principals,
    )
    if active_catalog_owner_ids(
        session,
        excluded_principal_ids=excluded_principals,
    ):
        # An active catalog owner covers every current object without a grant.
        return set(session.scalars(select(CatalogObject.id)).all())
    return _owner_grant_reach(
        session,
        excluded_grant_ids=excluded_grants,
        excluded_principal_ids=excluded_principals,
    )


def owner_grant_covered_object_ids(
    session: Session,
    *,
    lock: bool = True,
    excluded_grant_ids: Iterable[int] = (),
    excluded_principal_ids: Iterable[str] = (),
) -> set[str]:
    """Return every object reached by an active direct or inherited Owner *grant*.

    Unlike :func:`active_owner_covered_object_ids`, global ``catalog_owner``
    authority never counts here: it administers the catalog but is not an
    object Owner source, so it can neither satisfy nor mask the per-object
    ownership invariant. Read paths pass ``lock=False``.
    """
    excluded_grants = frozenset(excluded_grant_ids)
    excluded_principals = frozenset(excluded_principal_ids)
    if lock:
        lock_owner_coverage_state(
            session,
            extra_principal_ids=excluded_principals,
        )
    return _owner_grant_reach(
        session,
        excluded_grant_ids=excluded_grants,
        excluded_principal_ids=excluded_principals,
    )


def inherited_owner_grant_ids(
    session: Session,
    *,
    object_id: str,
) -> set[int]:
    """Return active Owner subtree grants on canonical ancestors reaching ``object_id``.

    A subtree Owner grant anchored on the object itself is a direct source and
    is deliberately not counted here.
    """
    roots = (
        select(
            CatalogObject.id.label("object_id"),
            (CatalogObject.kind + literal(":") + CatalogObject.id).label("object_ref"),
            CatalogObject.kind.label("object_kind"),
            ObjectGrant.scope.label("scope"),
            ObjectGrant.id.label("grant_id"),
        )
        .join(ObjectGrant, ObjectGrant.object_id == CatalogObject.id)
        .join(Principal, Principal.id == ObjectGrant.principal_id)
        .where(
            valid_owner_grant_condition(),
            ObjectGrant.scope.in_((GrantScope.SUBTREE, GrantScope.RESPONSIBILITY)),
            ObjectGrant.object_id != object_id,
            Principal.active.is_(True),
        )
    )
    reach = grant_reach_cte(roots, name="inherited_owner_reach")
    return {
        int(value)
        for value in session.scalars(
            select(reach.c.grant_id).where(reach.c.object_id == object_id).distinct()
        ).all()
    }


def lock_owner_coverage_state(
    session: Session,
    *,
    extra_principal_ids: Iterable[str] = (),
) -> None:
    """Serialize every Owner-coverage decision in one global row order.

    Principal rows are locked first in principal-ID order, then only Owner
    grant rows in grant-ID order, then canonical placement rows. Callers may
    include actors or targets that are not yet referenced by an Owner grant.
    """
    lock_principal_rows(
        session,
        extra_principal_ids,
        include_active_catalog_owners=True,
        include_owner_grant_principals=True,
    )
    _locked_active_owner_grants(session)
    _lock_placement_relationships(session)


def lock_grant_command_state(
    session: Session,
    *,
    actor_principal_id: str | None,
    object_id: str,
    extra_principal_ids: Iterable[str] = (),
) -> dict[str, Principal]:
    """Stabilize grant-command authorization in the shared lock order.

    Grant management can depend on a catalog role, a direct grant, or an
    inherited grant whose reach follows canonical placements. Lock principals
    first, active Owner grants second, placements third, then the actor's
    authority grants and every direct grant on the command object by grant ID.
    The object revision is claimed only after this helper returns.
    """
    principal_ids = set(extra_principal_ids)
    if actor_principal_id is not None:
        principal_ids.add(actor_principal_id)
    lock_only = object_id == "<catalog-root>"
    principals = lock_principal_rows(
        session,
        principal_ids,
        include_active_catalog_owners=True,
        include_owner_grant_principals=True,
        return_requested_only=lock_only,
    )
    _locked_active_owner_grants(session, lock_only=lock_only)
    _lock_placement_relationships(session, lock_only=lock_only)
    _lock_command_grants(
        session,
        actor_principal_id=actor_principal_id,
        object_id=object_id,
        lock_only=lock_only,
    )
    return principals


def _locked_rows(session: Session, statement, *, lock_only: bool):
    if lock_only:
        # A disconnected creation never edits existing placements or grants.
        # Consume the same ordered FOR UPDATE on the server, without ORM loads.
        session.scalar(select(func.count()).select_from(statement.subquery()))
        return []
    return list(session.scalars(statement.execution_options(populate_existing=True)))


def _lock_command_grants(
    session: Session,
    *,
    actor_principal_id: str | None,
    object_id: str,
    lock_only: bool,
) -> None:
    predicate = ObjectGrant.object_id == object_id
    if actor_principal_id is not None:
        predicate = or_(
            predicate,
            ObjectGrant.principal_id == actor_principal_id,
        )
    statement = (
        select(ObjectGrant)
        .where(predicate)
        .order_by(ObjectGrant.id)
        .with_for_update(of=ObjectGrant)
    )
    _locked_rows(session, statement, lock_only=lock_only)


def _lock_placement_relationships(session: Session, *, lock_only: bool = False) -> None:
    statement = (
        select(Relationship)
        .where(Relationship.relation_type.in_(AUTHORITY_RELATION_TYPES))
        .order_by(Relationship.id)
        .with_for_update(of=Relationship)
    )
    _locked_rows(session, statement, lock_only=lock_only)


def _owner_grant_reach(
    session: Session,
    *,
    excluded_grant_ids: frozenset[int] = frozenset(),
    excluded_principal_ids: frozenset[str] = frozenset(),
) -> set[str]:
    roots = (
        select(
            CatalogObject.id.label("object_id"),
            (CatalogObject.kind + literal(":") + CatalogObject.id).label("object_ref"),
            CatalogObject.kind.label("object_kind"),
            ObjectGrant.scope.label("scope"),
        )
        .join(ObjectGrant, ObjectGrant.object_id == CatalogObject.id)
        .join(Principal, Principal.id == ObjectGrant.principal_id)
        .where(
            valid_owner_grant_condition(),
            Principal.active.is_(True),
        )
    )
    if excluded_grant_ids:
        roots = roots.where(ObjectGrant.id.not_in(excluded_grant_ids))
    if excluded_principal_ids:
        roots = roots.where(ObjectGrant.principal_id.not_in(excluded_principal_ids))
    reach = grant_reach_cte(roots, name="active_owner_reach")
    return set(session.scalars(select(reach.c.object_id).distinct()).all())


def ensure_complete_owner_coverage(
    session: Session,
    *,
    require_catalog_owner: bool = True,
) -> None:
    """Require a nonempty, fully owned catalog with an active catalog owner.

    Scoped coverage is evaluated first so a partially owned legacy catalog still
    reports the precise `owner_coverage_incomplete` cause. The catalog-owner gate
    is intentionally strict: complete legacy Owner grants never substitute for the
    explicit global role, and nothing here promotes a principal.
    """
    catalog_ids = set(session.scalars(select(CatalogObject.id)).all())
    if not catalog_ids:
        raise OwnerCoverageError("owner_catalog_empty")
    if catalog_ids != owner_grant_covered_object_ids(session):
        raise OwnerCoverageError("owner_coverage_incomplete")
    if require_catalog_owner and not active_catalog_owner_ids(session):
        raise OwnerCoverageError("catalog_owner_missing")


def ensure_owner_coverage_preserved(
    session: Session,
    *,
    previously_covered_ids: Iterable[str],
) -> None:
    previous = frozenset(previously_covered_ids)
    if not previous:
        return
    existing_ids = set(
        session.scalars(
            select(CatalogObject.id).where(CatalogObject.id.in_(previous))
        ).all()
    )
    lost_ids = existing_ids - owner_grant_covered_object_ids(session)
    if lost_ids:
        raise LastOwnerError("placement change would orphan object access")


def grant_scope_object_ids(
    session: Session,
    *,
    object_id: str,
    scope: GrantScope | str,
) -> set[str]:
    """Return the exact canonical placement coverage for one prospective grant."""
    resolved_scope = GrantScope(scope)
    catalog_object = session.get(CatalogObject, object_id)
    if catalog_object is None:
        raise AccessGrantError("catalog object not found")
    if (resolved_scope == GrantScope.RESPONSIBILITY
            and catalog_object.kind not in RESPONSIBILITY_KINDS):
        raise AccessGrantError("responsibility requires a host, system, or service")
    if resolved_scope == GrantScope.SELF:
        return {catalog_object.id}
    reach = grant_reach_cte(
        select(
            CatalogObject.id.label("object_id"),
            (CatalogObject.kind + literal(":") + CatalogObject.id).label("object_ref"),
            CatalogObject.kind.label("object_kind"),
            literal(resolved_scope.value).label("scope"),
        ).where(CatalogObject.id == catalog_object.id),
        name="grant_scope_reach",
    )
    return set(session.scalars(select(reach.c.object_id).distinct()).all())


def _locked_active_owner_grants(
    session: Session, *, lock_only: bool = False,
) -> list[ObjectGrant]:
    statement = (
        select(ObjectGrant)
        .join(Principal, Principal.id == ObjectGrant.principal_id)
        .where(
            ObjectGrant.role == Role.OWNER,
            Principal.active.is_(True),
        )
        .order_by(ObjectGrant.id)
        .with_for_update(of=ObjectGrant)
    )
    return _locked_rows(session, statement, lock_only=lock_only)


def grant_affected_object_ids(
    session: Session,
    grant: ObjectGrant,
) -> set[str]:
    """Return actual reach of an existing valid grant, empty for malformed rows.

    Recovery/removal must not interpret rejected raw grants as coverage or fail
    before an authorized actor can remove or repair them.
    """
    anchor = session.get(CatalogObject, grant.object_id)
    if anchor is None:
        return set()
    try:
        validate_grant_target(grant.role, grant.scope, object_kind=anchor.kind)
        return grant_scope_object_ids(
            session,
            object_id=grant.object_id,
            scope=grant.scope,
        )
    except ValueError:
        return set()
