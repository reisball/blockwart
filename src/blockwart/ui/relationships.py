"""Relationship form choices over the authorized catalog, never write authorization."""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.domain.auth import Permission
from blockwart.domain.network_profiles import association, network_role
from blockwart.domain.placement import CANONICAL_PLACEMENT_RELATION_TYPE, SUPPORTED_PLACEMENT_PAIRS
from blockwart.domain.relationships import (
    RELATIONSHIP_RULES,
    EndpointDescriptor,
    allowed_endpoint_pairs,
)
from blockwart.models import Relationship
from blockwart.services.commands import WriteContext
from blockwart.services.grant_management import actor_can_manage_owner_grants
from blockwart.services.grant_reach import OPERATIONS_RUNBOOK_RELATION
from blockwart.services.graph import visible_relationships
from blockwart.services.queries import CatalogDetailReadModel
from blockwart.ui.object_fields import ATTACHMENT_RELATION_TYPE, PATH_RELATIONS

# Placement must never be split into a delete followed by an add. Keep the
# specialized attachment and whole-list path actions on their own routes.
REMOVABLE_RELATIONS = RELATIONSHIP_RULES.keys() - {
    CANONICAL_PLACEMENT_RELATION_TYPE, ATTACHMENT_RELATION_TYPE, *PATH_RELATIONS,
}


def placement_targets(
    context: WriteContext, detail: CatalogDetailReadModel,
) -> dict[str, str] | None:
    obj = detail.catalog_object
    if obj.kind not in {"system", "service"} or obj.record_state != "valid":
        return None
    if not actor_can_manage_owner_grants(context, object_id=obj.id):
        return None
    current = next((
        edge["other_ref"] for edge in detail.relationship_groups.get("inbound", ())
        if edge["relation_type"] == CANONICAL_PLACEMENT_RELATION_TYPE
    ), None)
    if not current or not context.policy.can(Permission.WRITE, current.partition(":")[2]):
        return None
    return {
        f"{peer.kind}:{peer.id}": peer.label for peer in detail.relationship_targets
        if peer.visibility == "detail" and peer.record_state == "valid"
        and f"{peer.kind}:{peer.id}" != current
        and (peer.kind, obj.kind) in SUPPORTED_PLACEMENT_PAIRS
        and Permission.CREATE_CHILD in peer.capabilities
    }


def removal_actions(
    context: WriteContext, detail: CatalogDetailReadModel,
) -> dict[tuple[str, str, str], str]:
    obj = detail.catalog_object
    actions = {}
    for edge in detail.relationships:
        source, relation, target = edge["from_ref"], edge["relation_type"], edge["to_ref"]
        if relation == ATTACHMENT_RELATION_TYPE:
            action = "detach"  # also available at the parent, as before
        elif source != f"{obj.kind}:{obj.id}":
            continue
        elif relation in PATH_RELATIONS:
            action = "remove-path"
        elif relation in REMOVABLE_RELATIONS:
            if relation == OPERATIONS_RUNBOOK_RELATION and not all(
                actor_can_manage_owner_grants(context, object_id=detail.object_map[ref].id)
                for ref in (source, target)
            ):
                continue
            action = "remove"
        else:
            continue
        actions[source, relation, target] = action
    return actions


@dataclass
class RelationshipEditor:
    relation: str
    direction: str = "outbound"
    targets: dict[str, str] = field(default_factory=dict)
    existing: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    profile_link: str = ""


def _unplaced_children(
    session: Session, context: WriteContext, children: dict[str, Any],
) -> set[str]:
    # The projected "unknown" includes both older unplaced objects and children
    # with a concealed parent. Check occupancy only for owned children; never
    # retrieve or display the parent reference.
    owned = {
        ref for ref, child in children.items()
        if actor_can_manage_owner_grants(context, object_id=child.id)
    }
    if not owned:
        return set()
    placed = session.scalars(
        select(Relationship.to_ref).where(
            Relationship.relation_type == CANONICAL_PLACEMENT_RELATION_TYPE,
            Relationship.to_ref.in_(owned),
        )
    )
    return owned.difference(placed)


def _cycle_targets(
    session: Session, context: WriteContext, source: str, relation: str,
) -> set[str]:
    """Exclude peers already reaching this source through visible links."""
    incoming: dict[str, set[str]] = defaultdict(set)
    for edge in visible_relationships(session, context):
        if edge.relation_type == relation:
            incoming[edge.to_ref].add(edge.from_ref)
    seen: set[str] = set()
    pending = [source]
    while pending:
        ref = pending.pop()
        if ref not in seen:
            seen.add(ref)
            pending.extend(incoming.get(ref, ()))
    return seen


def relationship_editors(
    session: Session, context: WriteContext, detail: CatalogDetailReadModel,
) -> list[RelationshipEditor]:
    obj = detail.catalog_object
    if obj.visibility != "detail" or obj.record_state != "valid":
        return []
    own_ref = f"{obj.kind}:{obj.id}"
    peers = {
        f"{peer.kind}:{peer.id}": peer for peer in detail.relationship_targets
        if peer.visibility == "detail" and peer.record_state == "valid"
    }
    profiles: dict[str, RelationshipEditor] = {}
    editors = []
    for relation, rule in RELATIONSHIP_RULES.items():
        # Keep the existing service-side parent picker, not an outgoing hosts edge.
        inbound = relation == CANONICAL_PLACEMENT_RELATION_TYPE and obj.kind == "service"
        if obj.kind not in (rule.to_kinds if inbound else rule.from_kinds):
            continue
        editor = RelationshipEditor(relation, "inbound" if inbound else "outbound")
        pairs = allowed_endpoint_pairs(relation)
        candidates = {}
        for ref, peer in peers.items():
            if (
                relation == "member_of" and peer.kind == "network"
                and network_role(peer.data) in {"site", "vpn_access"}
            ):
                continue
            source, target = (peer, obj) if inbound else (obj, peer)
            if (source.kind, target.kind) in pairs and rule.endpoint_predicate(
                EndpointDescriptor(source.kind, source.data),
                EndpointDescriptor(target.kind, target.data),
            ):
                candidates[ref] = peer

        if relation == CANONICAL_PLACEMENT_RELATION_TYPE:
            free = _unplaced_children(session, context, {own_ref: obj} if inbound else candidates)
            candidates = {
                ref: peer for ref, peer in candidates.items()
                if (own_ref if inbound else ref) in free
                and Permission.CREATE_CHILD in (peer if inbound else obj).capabilities
            }
        elif relation == OPERATIONS_RUNBOOK_RELATION:
            if not actor_can_manage_owner_grants(context, object_id=obj.id) or session.scalar(
                select(Relationship.id).where(
                    Relationship.from_ref == own_ref, Relationship.relation_type == relation
                )
            ):
                continue
            candidates = {
                ref: peer for ref, peer in candidates.items()
                if actor_can_manage_owner_grants(context, object_id=peer.id)
            }
        elif "acyclic_edges" in rule.graph_rules and any(
            edge["relation_type"] == relation
            for edge in detail.relationship_groups.get("inbound", ())
        ):
            for ref in _cycle_targets(session, context, own_ref, relation):
                candidates.pop(ref, None)

        # Attachment and uplink editors also replace metadata. Path replacements
        # edit one fixed list; other existing triplets would only be no-ops.
        for edge in detail.relationship_groups.get(editor.direction, ()):
            if edge["relation_type"] != relation:
                continue
            ref = edge["other_ref"]
            if relation in PATH_RELATIONS:
                editor.existing[ref] = edge["metadata"][PATH_RELATIONS[relation]]
            if not rule.metadata_fields or relation in PATH_RELATIONS:
                candidates.pop(ref, None)
        # Partition only the eligible, readable, not-yet-linked targets. The
        # generic editor still offers every other legal v1 association.
        for ref, peer in candidates.items():
            code = (
                association(obj.data, relation, peer.data)
                if obj.kind == peer.kind == "network" and relation in {"uses", "related_to"}
                else ""
            )
            if code:
                if code not in profiles:
                    profiles[code] = RelationshipEditor(relation, profile_link=code)
                profiles[code].targets[ref] = peer.label
            else:
                editor.targets[ref] = peer.label
        if editor.targets or editor.existing:
            editors.append(editor)
    return [*profiles.values(), *editors]
