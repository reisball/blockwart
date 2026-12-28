"""Authorized relationship changes and endpoint revision checks."""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from blockwart.domain.auth import (
    Permission,
    Role,
)
from blockwart.domain.network_routes import PATH_RELATION_TYPES
from blockwart.domain.placement import CANONICAL_PLACEMENT_RELATION_TYPE
from blockwart.domain.relationships import (
    RelationshipIntegrityError,
    canonical_relationship_metadata_json,
    relationship_metadata,
    validate_relationship_collection,
)
from blockwart.models import (
    CatalogObject,
    Relationship,
)
from blockwart.services.access import (
    lock_owner_coverage_state,
)
from blockwart.services.catalog import (
    create_relationship,
    delete_relationship,
    relationship_endpoint_descriptors,
)
from blockwart.services.command_support import (
    CommandAuthorizationDenied,
    CommandConflict,
    CommandNotFound,
    CommandPreconditionFailed,
    RelationshipCommandResult,
    WriteContext,
    _bump_object_revision,
    _canonical_relationship_metadata,
    _change,
    _claim_object_revision,
    _require_permission,
    _resolve_expected_revision,
    _write_command_audit,
    refresh_write_context,
    revision_etag,
)
from blockwart.services.grant_reach import AUTHORITY_RELATION_TYPES, OPERATIONS_RUNBOOK_RELATION
from blockwart.services.policy import GlobalPolicySource, policy_for_principal


def create_object_relationship(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    from_ref: str,
    relation_type: str,
    to_ref: str,
    expected_revision: int | str | None,
    metadata: Mapping[str, object] | None = None,
) -> RelationshipCommandResult:
    context = refresh_write_context(session, context, object_id=object_id)
    target, peer, expected_revision = _relationship_command_objects(
        session,
        context,
        object_id=object_id,
        relation_type=relation_type,
        from_ref=from_ref,
        to_ref=to_ref,
        expected_revision=expected_revision,
    )
    canonical_metadata = _canonical_relationship_metadata(relation_type, metadata)
    if relation_type in AUTHORITY_RELATION_TYPES:
        lock_owner_coverage_state(
            session,
            extra_principal_ids=(context.principal.id,),
        )
        context = WriteContext(
            principal=context.principal,
            policy=policy_for_principal(session, context.principal.id),
            channel=context.channel,
            request_id=context.request_id,
        )
        target, peer, expected_revision = _relationship_command_objects(
            session,
            context,
            object_id=object_id,
            relation_type=relation_type,
            from_ref=from_ref,
            to_ref=to_ref,
            expected_revision=expected_revision,
        )
    if relation_type in AUTHORITY_RELATION_TYPES:
        _require_authority_relationship(
            session, context, from_ref=from_ref, to_ref=to_ref,
            relation_type=relation_type, attaching=True,
        )
    existing = session.scalar(
        select(Relationship).where(
            Relationship.from_ref == from_ref,
            Relationship.relation_type == relation_type,
            Relationship.to_ref == to_ref,
        )
    )
    if existing is not None:
        existing_metadata_json = canonical_relationship_metadata_json(
            relation_type,
            relationship_metadata(existing, relation_type=relation_type),
        )
        new_metadata_json = canonical_relationship_metadata_json(
            relation_type,
            canonical_metadata,
        )
        if existing_metadata_json == new_metadata_json:
            return _relationship_result(
                target,
                from_ref=from_ref,
                relation_type=relation_type,
                to_ref=to_ref,
                changed=False,
                metadata=canonical_metadata,
            )
        return _replace_relationship_metadata(
            session,
            context,
            target=target,
            peer=peer,
            relationship=existing,
            relation_type=relation_type,
            canonical_metadata=canonical_metadata,
            expected_revision=expected_revision,
        )
    old_revision = target.revision
    placement = relation_type == CANONICAL_PLACEMENT_RELATION_TYPE
    if placement:
        # Keep the precondition stable while the catalog stages placement data
        # and both revision increments in the same ORM flush. A separate SQL
        # claim and data UPDATE would advance the child clock twice.
        instances = {target.instance_id, peer.instance_id}
        locked = session.scalars(
            select(CatalogObject)
            .where(CatalogObject.id.in_([target.id, peer.id]))
            .order_by(CatalogObject.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        if {row.instance_id for row in locked} != instances or target.revision != expected_revision:
            raise CommandPreconditionFailed("object revision changed")
        child = target if target.id == to_ref.partition(":")[2] else peer
        previous_data = child.data_json
    else:
        new_revision = _claim_object_revision(
            session,
            object_id=target.id,
            expected_revision=expected_revision,
        )
    try:
        create_relationship(
            session,
            from_ref=from_ref,
            relation_type=relation_type,
            to_ref=to_ref,
            metadata=canonical_metadata,
            write_audit=False,
            touch_revisions=placement,
        )
    except RelationshipIntegrityError as exc:
        raise CommandConflict(str(exc)) from exc
    changes = []
    if placement:
        new_revision = target.revision
        peer_revision = peer.revision
        if child.data_json != previous_data:
            changes.append(_change("placement.state", "unassigned", "assigned"))
    else:
        peer_revision = _bump_object_revision(session, peer.id)
        set_committed_value(target, "revision", new_revision)
    _write_command_audit(
        session,
        context,
        object_id=target.id,
        action="relationship_create",
        old_revision=old_revision,
        new_revision=new_revision,
        before=None,
        after={
            "from_ref": from_ref,
            "relation_type": relation_type,
            "to_ref": to_ref,
            "metadata": canonical_metadata,
        },
        changes=changes,
        extra={
            "from_ref": from_ref,
            "relation_type": relation_type,
            "to_ref": to_ref,
            "metadata": canonical_metadata,
            "affected_revisions": {peer.id: peer_revision},
        },
    )
    return _relationship_result(
        target,
        from_ref=from_ref,
        relation_type=relation_type,
        to_ref=to_ref,
        changed=True,
        metadata=canonical_metadata,
    )


def _replace_relationship_metadata(
    session: Session,
    context: WriteContext,
    *,
    target: CatalogObject,
    peer: CatalogObject,
    relationship: Relationship,
    relation_type: str,
    canonical_metadata: dict[str, object],
    expected_revision: int,
) -> RelationshipCommandResult:
    """Idempotent relationship metadata replacement.

    The caller must ensure the relationship row already exists. If the canonical
    metadata equals the stored metadata, this path must not be reached (handled
    as a no-op by ``create_object_relationship``).
    """
    old_metadata = relationship_metadata(relationship, relation_type=relation_type)
    replacement_json = canonical_relationship_metadata_json(
        relation_type,
        canonical_metadata,
    )
    old_revision = target.revision
    new_revision = _claim_object_revision(
        session,
        object_id=target.id,
        expected_revision=expected_revision,
    )
    relationship_rows: list[Relationship | dict[str, object]] = list(
        session.scalars(
            select(Relationship).order_by(
                Relationship.id,
                Relationship.from_ref,
                Relationship.relation_type,
                Relationship.to_ref,
            )
        ).all()
    )
    candidate_rows: list[Relationship | dict[str, object]] = [
        {
            "from_ref": row.from_ref,
            "relation_type": row.relation_type,
            "to_ref": row.to_ref,
            "metadata_json": replacement_json,
        }
        if row.id == relationship.id
        else row
        for row in relationship_rows
    ]
    validate_relationship_collection(
        candidate_rows,
        relationship_endpoint_descriptors(
            session,
            candidate_rows,
            validate_catalog_schema_for=(
                relationship.from_ref,
                relationship.to_ref,
            ),
        ),
    )
    relationship.metadata_json = replacement_json
    peer_revision = _bump_object_revision(session, peer.id)
    _write_command_audit(
        session,
        context,
        object_id=target.id,
        action="relationship_metadata_replace",
        old_revision=old_revision,
        new_revision=new_revision,
        before={
            "from_ref": relationship.from_ref,
            "relation_type": relation_type,
            "to_ref": relationship.to_ref,
            "metadata": old_metadata,
        },
        after={
            "from_ref": relationship.from_ref,
            "relation_type": relation_type,
            "to_ref": relationship.to_ref,
            "metadata": canonical_metadata,
        },
        changes=[],
        extra={
            "from_ref": relationship.from_ref,
            "relation_type": relation_type,
            "to_ref": relationship.to_ref,
            "metadata": canonical_metadata,
            "affected_revisions": {peer.id: peer_revision},
        },
    )
    # The SQL CAS already persisted this revision; do not schedule a second ORM UPDATE.
    set_committed_value(target, "revision", new_revision)
    return _relationship_result(
        target,
        from_ref=relationship.from_ref,
        relation_type=relation_type,
        to_ref=relationship.to_ref,
        changed=True,
        metadata=canonical_metadata,
    )


def delete_object_relationship(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    from_ref: str,
    relation_type: str,
    to_ref: str,
    expected_revision: int | str | None,
) -> RelationshipCommandResult:
    context = refresh_write_context(session, context, object_id=object_id)
    target, peer, expected_revision = _relationship_command_objects(
        session,
        context,
        object_id=object_id,
        relation_type=relation_type,
        from_ref=from_ref,
        to_ref=to_ref,
        expected_revision=expected_revision,
    )
    relationship = session.scalar(
        select(Relationship).where(
            Relationship.from_ref == from_ref,
            Relationship.relation_type == relation_type,
            Relationship.to_ref == to_ref,
        )
    )
    if relationship is None:
        raise CommandNotFound("relationship not found")
    if relation_type in AUTHORITY_RELATION_TYPES:
        lock_owner_coverage_state(
            session,
            extra_principal_ids=(context.principal.id,),
        )
        context = WriteContext(
            principal=context.principal,
            policy=policy_for_principal(session, context.principal.id),
            channel=context.channel,
            request_id=context.request_id,
        )
        target, peer, expected_revision = _relationship_command_objects(
            session,
            context,
            object_id=object_id,
            relation_type=relation_type,
            from_ref=from_ref,
            to_ref=to_ref,
            expected_revision=expected_revision,
        )
        relationship = session.scalar(
            select(Relationship)
            .where(
                Relationship.from_ref == from_ref,
                Relationship.relation_type == relation_type,
                Relationship.to_ref == to_ref,
            )
            .execution_options(populate_existing=True)
        )
        if relationship is None:
            raise CommandNotFound("relationship not found")
        _require_authority_relationship(
            session, context, from_ref=from_ref, to_ref=to_ref,
            relation_type=relation_type, attaching=False,
        )
    # Only the final, authorized row is relevant. Metadata is optional
    # evidence, never a precondition for removing this exact triplet.
    metadata_invalid = False
    try:
        canonical_metadata = relationship_metadata(relationship, relation_type=relation_type)
    except (ValueError, RecursionError):
        canonical_metadata = {}
        metadata_invalid = True
    old_revision = target.revision
    new_revision = _claim_object_revision(
        session,
        object_id=target.id,
        expected_revision=expected_revision,
    )
    if not delete_relationship(
        session,
        relationship.id,
        write_audit=False,
        touch_revisions=False,
    ):
        raise CommandNotFound("relationship not found")
    if relation_type == OPERATIONS_RUNBOOK_RELATION:
        after_policy = policy_for_principal(session, context.principal.id)
        for endpoint in (target.id, peer.id):
            if (context.policy.can(Permission.MANAGE_ACCESS, endpoint)
                    and not after_policy.can(Permission.MANAGE_ACCESS, endpoint)):
                raise CommandConflict("responsibility change would remove your own access")
    peer_revision = _bump_object_revision(session, peer.id)
    _write_command_audit(
        session,
        context,
        object_id=target.id,
        action="relationship_delete",
        old_revision=old_revision,
        new_revision=new_revision,
        before={
            "from_ref": from_ref,
            "relation_type": relation_type,
            "to_ref": to_ref,
            "metadata": canonical_metadata,
        },
        after=None,
        changes=[],
        extra={
            "from_ref": from_ref,
            "relation_type": relation_type,
            "to_ref": to_ref,
            "metadata": canonical_metadata,
            **({"metadata_invalid": True} if metadata_invalid else {}),
            "affected_revisions": {peer.id: peer_revision},
        },
    )
    # The SQL CAS already persisted this revision; do not schedule a second ORM UPDATE.
    set_committed_value(target, "revision", new_revision)
    return _relationship_result(
        target,
        from_ref=from_ref,
        relation_type=relation_type,
        to_ref=to_ref,
        changed=True,
        metadata=canonical_metadata,
    )


def _require_authority_relationship(
    session: Session, context: WriteContext, *, from_ref: str, to_ref: str,
    relation_type: str, attaching: bool,
) -> None:
    if relation_type != OPERATIONS_RUNBOOK_RELATION:
        _require_placement_authority(
            session, context, from_ref=from_ref, to_ref=to_ref, attaching=attaching,
        )
        return
    # Both endpoints must already be owned. A Runbook editor cannot attach a
    # new responsibility source; a target Owner cannot capture another Runbook.
    # Evaluate before the graph mutation, never using the access it would grant.
    for reference in (from_ref, to_ref):
        object_id = reference.split(":", 1)[-1]
        _require_permission(session, context, object_id=object_id, permission=Permission.READ)
        if not (
            context.policy.has_global_authority(GlobalPolicySource.CATALOG_OWNER)
            or any(grant.role == Role.OWNER for grant in context.policy.grants_for(object_id))
        ):
            raise CommandAuthorizationDenied(
                object_id=object_id, permission=Permission.MANAGE_ACCESS,
                code="owner_required_to_change_responsibility",
            )


def _require_placement_authority(
    session: Session,
    context: WriteContext,
    *,
    from_ref: str,
    to_ref: str,
    attaching: bool,
) -> None:
    """Authorize against the old graph, never the rights the new edge creates."""
    parent_id = from_ref.split(":", 1)[-1]
    child_id = to_ref.split(":", 1)[-1]
    _require_permission(session, context, object_id=child_id, permission=Permission.READ)
    if not (
        context.policy.has_global_authority(GlobalPolicySource.CATALOG_OWNER)
        or any(grant.role == Role.OWNER for grant in context.policy.grants_for(child_id))
    ):
        raise CommandAuthorizationDenied(
            object_id=child_id,
            permission=Permission.MANAGE_ACCESS,
            code="owner_required_to_change_placement",
        )
    _require_permission(
        session, context, object_id=parent_id,
        permission=Permission.CREATE_CHILD if attaching else Permission.WRITE,
    )


def _relationship_command_objects(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    from_ref: str,
    to_ref: str,
    relation_type: str,
    expected_revision: int | str | None,
) -> tuple[CatalogObject, CatalogObject, int]:
    target = _require_permission(
        session,
        context,
        object_id=object_id,
        permission=Permission.WRITE,
    )
    expected_revision = _resolve_expected_revision(expected_revision)
    target_ref = f"{target.kind}:{target.id}"
    if target_ref not in {from_ref, to_ref}:
        raise CommandConflict("relationship does not involve the target object")
    path_link = relation_type in PATH_RELATION_TYPES
    if path_link and target_ref != from_ref:
        raise CommandConflict("network links must be edited on the source object")
    peer_ref = to_ref if from_ref == target_ref else from_ref
    if ":" not in peer_ref:
        raise CommandConflict("relationship reference is invalid")
    peer_kind, peer_id = peer_ref.split(":", 1)
    peer = session.get(CatalogObject, peer_id)
    if (
        peer is None
        or peer.kind != peer_kind
        or not context.policy.can(Permission.READ if path_link else Permission.DISCOVER, peer_id)
    ):
        raise CommandNotFound("relationship target not found")
    if target.revision != expected_revision:
        raise CommandPreconditionFailed("object revision changed")
    return target, peer, expected_revision


def _relationship_result(
    target: CatalogObject,
    *,
    from_ref: str,
    relation_type: str,
    to_ref: str,
    changed: bool,
    metadata: dict[str, object],
) -> RelationshipCommandResult:
    return RelationshipCommandResult(
        from_ref=from_ref,
        relation_type=relation_type,
        to_ref=to_ref,
        object_id=target.id,
        revision=target.revision,
        etag=revision_etag(target.revision),
        changed=changed,
        metadata=metadata,
    )
