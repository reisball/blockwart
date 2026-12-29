from __future__ import annotations

import ipaddress
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.rules_block.table import escapedSplit
from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.domain.asset_state import AssetState
from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.catalog_data import load_catalog_data
from blockwart.domain.placement import SUPPORTED_PLACEMENT_PAIRS
from blockwart.domain.provenance import (
    CatalogProvenance,
    load_provenance,
)
from blockwart.domain.relationships import iter_typed_reference_strings
from blockwart.domain.source_coverage import (
    CLASSIFICATION_DEFAULTS,
    COLLECTOR_MARKDOWN_TOOLS,
    DECISION_REASONS,
    MAPPING_INTENTS,
    MAX_ENTRY_ID_LENGTH,
    SOURCE_CLASSIFICATIONS,
    DecisionReason,
    MappingIntent,
    SourceClassification,
    SourceEntry,
    SourceMapping,
    SourceSnapshot,
    content_fingerprint,
    normalize_entry_id,
    normalize_source_uri,
    source_fingerprint,
    validate_snapshot,
)
from blockwart.domain.timestamps import format_rfc3339_utc
from blockwart.models import CatalogObject, ObjectGrant, Relationship
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import (
    ensure_owner_coverage_preserved,
    owner_grant_covered_object_ids,
)
from blockwart.services.catalog import (
    create_relationship,
    current_object_kinds,
    delete_object,
    delete_relationship,
    upsert_object,
)
from blockwart.services.network_classification import NetworkClassificationEvidence
from blockwart.services.ownership import (
    assign_initial_owner,
    ensure_objects_directly_owned,
    resolve_owner_principal,
)
from blockwart.services.seeds import SeedImportResult

STATUS_MARKER_STATES = {
    "✅": AssetState("active", "unknown", "active"),
    "🟢": AssetState("active", "unknown", "active"),
    "🟡": AssetState("active", "degraded", "active"),
    "⚠️": AssetState("active", "degraded", "active"),
    "❌": AssetState("active", "down", "inactive"),
}

ACCESS_TYPES = {
    "ssh": "ssh",
    "web": "web",
    "api": "api",
    "smb": "smb",
    "host": "other",
    "openclaw": "api",
}

# Recognizable inventory columns can flag a missing separator.
_INVENTORY_DETAIL_HEADINGS = {
    "Typ", "Type", "Status", "IP:Port", "Ort", "Access", "Auth", "Access/Auth",
    "Nutzung", "Usage", "Ref", "Entry ID", "Source Entry ID", "Source ID",
    "Classification", "Source Classification", "Catalog Intent", "Mapping Intent",
    "Decision Reason", "Zeitplan", "Activity",
}

PILOT_LABEL_IDS = {
    "brieftraeger": "brieftraeger",
    "denkstube": "denkstube",
    "fabrik-proxmox": "fabrik",
    "n8n": "n8n",
    "ollama-fabrik": "ollama",
    "paperless-ngx": "paperless-ngx",
    "splunk": "splunk",
    "vaultwarden": "vaultwarden",
}


@dataclass(frozen=True)
class _LegacyServiceEvidence:
    label_fingerprint: str
    service: dict[str, Any]
    runtime: dict[str, Any]


@dataclass(frozen=True)
class MarkdownImportPlan:
    payload: dict[str, Any]
    source_rows: int
    object_count: int
    credential_reference_count: int
    coverage_snapshot: SourceSnapshot
    explicit_children: frozenset[str]
    ambiguous_ids: frozenset[str]
    service_groups: dict[tuple[str, str], tuple[str, ...]]
    legacy_service_evidence: dict[str, _LegacyServiceEvidence]


class MarkdownPlacementError(ValueError):
    """An explicit hosts pair cannot be applied to this import."""


class MarkdownTableError(ValueError):
    """A malformed table row; diagnostics must never include cell contents."""


class MarkdownImportNetworkError(ValueError):
    """The reviewed mapping does not classify the exact imported Network set."""

    def __init__(self, diagnostics: tuple[str, ...]) -> None:
        super().__init__("Markdown import Network classification is incomplete")
        self.diagnostics = diagnostics


def build_tools_import_plan(
    tools_path: str | Path,
    *,
    references_root: str | Path | None = None,
    pilot: bool = False,
    placements: Sequence[tuple[str, str]] = (),
    network_evidence: Mapping[str, NetworkClassificationEvidence] | None = None,
    source_uri: str = "workspace://TOOLS.md",
    observed_at: str | None = None,
    previous_snapshot: SourceSnapshot | None = None,
    mapped_object_ids: frozenset[str] = frozenset(),
    imported_objects: Mapping[str, CatalogObject] | None = None,
) -> MarkdownImportPlan:
    path = Path(tools_path)
    references_base = Path(references_root) if references_root else path.parent
    rows = _parse_markdown_tables(path.read_text(encoding="utf-8"))

    objects: list[dict[str, Any]] = []
    relationships: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    base_counts: Counter[str] = Counter()
    hosted_services: dict[str, str] = {}
    service_groups: dict[tuple[str, str], list[str]] = {}
    legacy_service_evidence: dict[str, _LegacyServiceEvidence] = {}
    coverage_rows: list[
        tuple[
            dict[str, str],
            SourceClassification,
            MappingIntent,
            DecisionReason,
            tuple[str, ...],
        ]
    ] = []

    for row in rows:
        label = row.get("System") or row.get("Name")
        if not label:
            continue
        classification, intent, decision_reason = _source_decision(row)
        if classification != "operational" or intent == "no_catalog_object":
            coverage_rows.append((row, classification, intent, decision_reason, ()))
            continue

        slug_label = _slugify(_plain_text(label))
        base_id = PILOT_LABEL_IDS.get(slug_label, slug_label) if pilot else slug_label
        typ = _plain_text(row.get("Typ", "") or row.get("Type", ""))
        is_hosted_service = bool(re.search(r"\b(?:ct|vm|lxc|container)\b", typ, re.I))
        system_base = _host_system_id(base_id, typ) if is_hosted_service else base_id
        base_counts[system_base] += 1
        system_id = _unique_id(system_base, seen_ids)
        display_label = _display_label(_plain_text(label))
        asset_state = _state_from_cell(row.get("Status", ""))
        ip_port = row.get("IP:Port", "") or row.get("Ort", "")
        access = row.get("Access", "") or row.get("Access/Auth", "")
        auth = row.get("Auth", "") or row.get("Access/Auth", "")
        usage = _plain_text(row.get("Nutzung", "") or row.get("Usage", ""))
        ref_cell = row.get("Ref", "")
        source_references = _source_references(path, references_base, ref_cell)
        addresses = _addresses_from_cell(ip_port)
        ports = _ports_from_cell(ip_port, addresses)
        documented_urls = _urls_from_cell(ip_port)
        system_ports = _system_ports(ports) if is_hosted_service else ports
        service_ports = _service_ports(ports) if is_hosted_service else ports

        system_data: dict[str, Any] = {
            "schema_version": 1,
            "type": typ.lower() or "unknown",
            "source": "workspace_markdown_import",
            "source_references": source_references,
            "network": {
                "hostnames": [_slugify(_plain_text(label))],
                "addresses": addresses,
            },
            "ports": system_ports,
            "access_methods": _access_methods(
                _system_access_text(access) if is_hosted_service else access,
                addresses,
                system_ports,
                documented_urls,
            ),
            "import_notes": {
                "tools_row_type": typ,
                "import_role": "host_system" if is_hosted_service else "system",
                "access_summary": _plain_text(access),
                "auth_reference_summary": _plain_text(auth),
            },
        }
        platform = _platform_from_type(typ)
        if platform:
            system_data["platform"] = platform
        if is_hosted_service:
            system_data["container"] = _container_data(typ)
        if usage:
            system_data["purpose"] = usage

        objects.append(
            {
                "id": system_id,
                "kind": "system" if is_hosted_service else _object_kind_from_type(typ),
                "label": _host_system_label(display_label, typ)
                if is_hosted_service
                else display_label,
                "status": asset_state.status,
                "lifecycle": asset_state.lifecycle,
                "health": asset_state.health,
                "summary": (
                    f"Runtime host for {display_label}."
                    if is_hosted_service
                    else usage or typ or "Imported from workspace TOOLS.md."
                ),
                "data": system_data,
            }
        )
        mapped_candidates = [system_id]
        if is_hosted_service:
            service_id = _unique_id(_service_id(system_id, base_id), seen_ids)
            service_groups.setdefault((system_base, base_id), []).append(service_id)
            if len(source_references) > 1 or _LINK.search(ip_port) or len(addresses) > 1:
                # The old renderer deduplicated ports by number and inferred
                # every endpoint from the first address. Reconstruct only its
                # derived fields, never relax the source or ownership checks.
                first = addresses[:1]
                old_ports = _ports_from_cell(ip_port, first)
                system = _system_ports(old_ports)
                service = _service_ports(old_ports)
                legacy_service_evidence[service_id] = _LegacyServiceEvidence(
                    label_fingerprint=_entry_fingerprint(row, legacy=True),
                    service={
                        "endpoints": _endpoints_from_network(display_label, first, service),
                        "access_methods": _access_methods(
                            _service_access_text(access), first, service, documented_urls,
                        ),
                    },
                    runtime={
                        "ports": system,
                        "access_methods": _access_methods(
                            _system_access_text(access), first, system, documented_urls,
                        ),
                    },
                )
            service_ref = f"service:{service_id}"
            system_ref = f"system:{system_id}"
            system_data["related_services"] = [service_ref]
            objects.append(
                {
                    "id": service_id,
                    "kind": "service",
                    "label": display_label,
                    "status": asset_state.status,
                    "lifecycle": asset_state.lifecycle,
                    "health": asset_state.health,
                    "summary": usage or f"Service running on {system_id}.",
                    "data": _service_data(
                        label=display_label,
                        entry_fingerprint=_entry_fingerprint(row),
                        usage=usage,
                        typ=typ,
                        addresses=addresses,
                        ports=service_ports,
                        source_references=source_references,
                        access=access,
                        auth=auth,
                        documented_urls=documented_urls,
                    ),
                }
            )
            relationships.append(
                {
                    "from_ref": system_ref,
                    "relation_type": "hosts",
                    "to_ref": service_ref,
                }
            )
            hosted_services[system_id] = service_id
            mapped_candidates.append(service_id)
        coverage_rows.append(
            (
                row,
                classification,
                intent,
                decision_reason,
                tuple(mapped_candidates),
            )
        )

    ambiguous_ids = _ambiguous_ids(base_counts)
    # A split service ID includes the allocated runtime ID.
    ambiguous_ids.update(
        service for runtime, service in hosted_services.items() if runtime in ambiguous_ids
    )
    explicit_children = frozenset(child for _, child in placements)
    refs = {
        f"{obj['kind']}:{obj['id']}": obj["kind"]
        for obj in objects
        if obj["id"] not in ambiguous_ids
    }
    if pilot:
        if placements:
            raise MarkdownPlacementError
        if any(obj["kind"] == "host" and obj["id"] == "fabrik" for obj in objects):
            placements = [("host:fabrik", f"system:{runtime}") for runtime in hosted_services]
    assigned = {edge["to_ref"] for edge in relationships}
    for parent, child in placements:
        pair = (refs.get(parent), refs.get(child))
        if child in assigned or pair not in SUPPORTED_PLACEMENT_PAIRS:
            raise MarkdownPlacementError
        relationships.append({"from_ref": parent, "relation_type": "hosts", "to_ref": child})
        assigned.add(child)

    _apply_network_evidence(objects, network_evidence or {})
    _mark_unassigned_assets(objects, relationships)
    provenance = CatalogProvenance(
        source_type="import",
        source_ref=str(path),
        managed_by="Blockwart Markdown Import",
        manual_override=False,
    ).model_dump()
    verified_ids: set[str] = set()
    for obj in objects:
        obj["provenance"] = provenance
        validated = CatalogObjectIn.model_validate(obj)
        if imported_objects is not None:
            stored = imported_objects.get(validated.id)
            if stored is not None and _matches_imported_object(stored, validated):
                verified_ids.add(validated.id)
        # Catalog validation and reference collectors traverse nested notes too.
        if any(
            ref.startswith("credential_reference:")
            for ref in iter_typed_reference_strings(validated.data)
        ):
            raise ValueError("Markdown imports cannot contain credential references")
    payload = {
        "schema_version": 1,
        "owner": "Blockwart Markdown Import",
        "source": str(path),
        "objects": objects,
        "relationships": relationships,
    }
    coverage_snapshot = _build_coverage_snapshot(
        coverage_rows,
        source_uri=source_uri,
        observed_at=observed_at,
        previous_snapshot=previous_snapshot,
        mapped_object_ids=(
            frozenset(verified_ids) if imported_objects is not None else mapped_object_ids
        ),
    )
    return MarkdownImportPlan(
        payload=payload,
        source_rows=len(rows),
        object_count=len(objects),
        credential_reference_count=sum(obj["kind"] == "credential_reference" for obj in objects),
        coverage_snapshot=coverage_snapshot,
        explicit_children=explicit_children,
        ambiguous_ids=frozenset(ambiguous_ids & seen_ids),
        service_groups={key: tuple(group) for key, group in service_groups.items()},
        legacy_service_evidence=legacy_service_evidence,
    )


_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def _entry_fingerprint(row: dict[str, str], *, legacy: bool = False) -> str:
    normalized = {
        _plain_text(key): _plain_text(value)
        for key, value in sorted(row.items())
    }
    # Hash destinations as written, never the collector's resolved local paths.
    destinations = [uri for _, uri in _LINK.findall(row.get("Ref", ""))]
    network = row.get("IP:Port") or row.get("Ort", "")
    network_links = [uri for _, uri in _LINK.findall(network)]
    if network_links and not legacy:
        return content_fingerprint([normalized, destinations, network_links])
    if destinations and not legacy:
        return content_fingerprint([normalized, destinations])
    return content_fingerprint([normalized])


def _build_coverage_snapshot(
    rows: list[
        tuple[
            dict[str, str],
            SourceClassification,
            MappingIntent,
            DecisionReason,
            tuple[str, ...],
        ]
    ],
    *,
    source_uri: str,
    observed_at: str | None,
    previous_snapshot: SourceSnapshot | None,
    mapped_object_ids: frozenset[str],
) -> SourceSnapshot:
    stable_uri = normalize_source_uri(source_uri)
    timestamp = observed_at or format_rfc3339_utc(datetime.now(UTC)) or ""
    previous_by_key = {
        entry.key: entry
        for entry in (previous_snapshot.entries if previous_snapshot is not None else ())
    }

    normalized_rows: list[
        tuple[
            str,
            str,
            SourceClassification,
            MappingIntent,
            DecisionReason,
            tuple[str, ...],
        ]
    ] = []
    base_id_counts: dict[str, int] = {}
    for row, classification, intent, reason, candidates in rows:
        label = _plain_text(row.get("System") or row.get("Name") or "")
        explicit_id = (
            row.get("Entry ID")
            or row.get("Source Entry ID")
            or row.get("Source ID")
        )
        base_id = normalize_entry_id(explicit_id) if explicit_id else _slugify(label)
        if base_id is None:
            raise ValueError("Markdown source entry id is required")
        normalized_rows.append(
            (
                base_id,
                _entry_fingerprint(row),
                classification,
                intent,
                reason,
                candidates,
            )
        )
        base_id_counts[base_id] = base_id_counts.get(base_id, 0) + 1

    current_entries: list[SourceEntry] = []
    current_keys: set[tuple[str, str]] = set()
    for (
        base_id,
        fingerprint,
        classification,
        intent,
        reason,
        candidates,
    ) in sorted(normalized_rows, key=lambda item: (item[0], item[1], item[5])):
        entry_id = (
            base_id
            if base_id_counts[base_id] == 1
            else f"{base_id[: MAX_ENTRY_ID_LENGTH - 14]}--{fingerprint[:12]}"
        )
        key = (stable_uri, entry_id)
        if key in current_keys:
            raise ValueError("duplicate indistinguishable Markdown source entries")
        current_keys.add(key)
        previous = previous_by_key.get(key)
        # Recheck gaps after apply, but never refresh an existing import baseline.
        if previous is not None and previous.mappings:
            mappings = previous.mappings
        else:
            # Never freeze a partial runtime/service pair as the import baseline.
            existing_candidates = candidates if mapped_object_ids.issuperset(candidates) else ()
            mappings = tuple(
                SourceMapping(
                    object_id=object_id,
                    role="primary" if index == 0 else "derived",
                    imported_entry_fingerprint=fingerprint,
                    imported_at=timestamp,
                    verified_at=timestamp,
                )
                for index, object_id in enumerate(existing_candidates)
            )
        current_entries.append(
            SourceEntry(
                source_uri=stable_uri,
                entry_id=entry_id,
                classification=classification,
                intent=intent,
                decision_reason=reason,
                entry_fingerprint=fingerprint,
                source_fingerprint="0" * 64,
                observed_at=timestamp,
                mappings=mappings,
            )
        )

    aggregate_fingerprint = source_fingerprint(
        entry.entry_fingerprint for entry in current_entries
    )
    entries = [
        replace(entry, source_fingerprint=aggregate_fingerprint)
        for entry in current_entries
    ]
    empty_fingerprint = source_fingerprint(())
    for key, previous in previous_by_key.items():
        if key in current_keys:
            continue
        # The latest snapshot is global. Other sources have no present entries
        # in this collection and were not observed again.
        collected = previous.source_uri == stable_uri
        entries.append(
            replace(
                previous,
                source_fingerprint=aggregate_fingerprint if collected else empty_fingerprint,
                observed_at=timestamp if collected else previous.observed_at,
                presence="absent",
            )
        )
    snapshot = SourceSnapshot(
        collector=COLLECTOR_MARKDOWN_TOOLS,
        collected_at=timestamp,
        entries=tuple(sorted(entries, key=lambda entry: entry.key)),
    ).with_digest()
    return validate_snapshot(snapshot)


def _apply_network_evidence(
    objects: list[dict[str, Any]],
    evidence: Mapping[str, NetworkClassificationEvidence],
) -> None:
    network_objects = {
        str(obj["id"]): obj
        for obj in objects
        if obj.get("kind") == "network" and isinstance(obj.get("id"), str)
    }
    diagnostics = [
        f"unknown_mapping_ref:network:{object_id}"
        for object_id in sorted(set(evidence) - set(network_objects))
    ]
    for object_id, obj in sorted(network_objects.items()):
        data = obj.get("data")
        network = data.get("network") if isinstance(data, dict) else None
        current_category = network.get("category") if isinstance(network, dict) else None
        classification = evidence.get(object_id)
        if classification is None and current_category is None:
            diagnostics.append(f"missing_category_evidence:network:{object_id}")
        elif (
            classification is not None
            and current_category is not None
            and current_category != classification.target_category
        ):
            diagnostics.append(f"conflicting_category_evidence:network:{object_id}")
    if diagnostics:
        raise MarkdownImportNetworkError(tuple(diagnostics))

    for object_id, obj in network_objects.items():
        classification = evidence.get(object_id)
        if classification is None:
            continue
        data = obj["data"]
        data["network"]["category"] = classification.target_category
        data["import_notes"]["network_category_evidence"] = (
            classification.evidence_source
        )


def _mark_unassigned_assets(
    objects: list[dict[str, Any]],
    relationships: list[dict[str, str]],
) -> None:
    placed_refs = {
        relationship["to_ref"]
        for relationship in relationships
        if relationship["relation_type"] == "hosts"
    }
    for obj in objects:
        kind = obj.get("kind")
        object_id = obj.get("id")
        data = obj.get("data")
        if (
            kind not in {"system", "service"}
            or not isinstance(object_id, str)
            or not isinstance(data, dict)
            or f"{kind}:{object_id}" in placed_refs
        ):
            continue
        data["placement"] = {
            "state": "unassigned",
            "reason": "No canonical parent is defined by the workspace import.",
        }


def import_tools_markdown(
    session: Session,
    tools_path: str | Path | MarkdownImportPlan,
    *,
    owner_principal_id: str | None,
    references_root: str | Path | None = None,
    pilot: bool = False,
    placements: Sequence[tuple[str, str]] = (),
    network_evidence: Mapping[str, NetworkClassificationEvidence] | None = None,
    source_uri: str = "workspace://TOOLS.md",
) -> SeedImportResult:
    """Apply an existing plan unchanged or build one for a direct file import.

    The explicit owner is resolved before any write, and each created object
    receives its direct ``Owner/self`` grant in this same transaction.
    """
    owner = resolve_owner_principal(
        session,
        owner_principal_id,
        include_owner_coverage_locks=True,
    )
    previously_covered_ids = owner_grant_covered_object_ids(session)
    if isinstance(tools_path, MarkdownImportPlan):
        if (
            references_root is not None
            or pilot
            or placements
            or network_evidence is not None
            or source_uri != "workspace://TOOLS.md"
        ):
            raise ValueError("Planning options cannot override a Markdown import plan")
        plan = tools_path
    else:
        plan = build_tools_import_plan(
            tools_path,
            references_root=references_root,
            pilot=pilot,
            placements=placements,
            network_evidence=network_evidence,
            source_uri=source_uri,
        )
    objects = plan.payload["objects"]
    relationships = plan.payload["relationships"]
    if not isinstance(objects, list):
        raise ValueError("Markdown import payload must contain objects")
    if not isinstance(relationships, list):
        raise ValueError("Markdown import payload must contain relationships")

    object_payloads = [CatalogObjectIn.model_validate(raw_object) for raw_object in objects]
    known_object_kinds = current_object_kinds(session)
    _check_service_identities(session, plan, object_payloads, known_object_kinds)
    known_object_kinds.update({payload.id: payload.kind for payload in object_payloads})

    planned_hosts = {
        (edge["from_ref"], edge["to_ref"])
        for edge in relationships
        if edge["relation_type"] == "hosts"
    }
    preserved_refs: set[str] = set()
    placed_refs: set[str] = set()
    for parent, child in session.execute(
        select(Relationship.from_ref, Relationship.to_ref).where(
            Relationship.relation_type == "hosts"
        )
    ):
        placed_refs.add(child)
        # Edges outside the plan cannot be reassigned to ambiguous IDs.
        if (parent, child) not in planned_hosts:
            preserved_refs.update((parent, child))

    imported_objects = 0
    created_ids: list[str] = []
    protected_refs: set[str] = set()
    for payload in object_payloads:
        existing = session.get(CatalogObject, payload.id)
        if existing is not None:
            planned_ref = f"{payload.kind}:{payload.id}"
            if not _same_import_source(existing, payload.provenance.source_ref, for_update=True):
                protected_refs.add(planned_ref)
                continue
            if (
                payload.id in plan.ambiguous_ids
                and f"{existing.kind}:{existing.id}" in preserved_refs
            ):
                raise MarkdownPlacementError
            # A missing input mapping is not a request to unassign an existing child.
            if planned_ref in placed_refs:
                payload.data.pop("placement", None)
        upsert_object(
            session,
            payload,
            known_object_kinds=known_object_kinds,
        )
        if existing is None:
            assign_initial_owner(
                session,
                object_id=payload.id,
                owner_principal_id=owner.id,
                created_by_principal_id=owner.id,
            )
            created_ids.append(payload.id)
        imported_objects += 1

    _remove_stale_workspace_services(session, object_payloads, owner.id, set(created_ids))

    inserted_relationships = 0
    for relationship in relationships:
        existing = session.scalar(
            select(Relationship).where(
                Relationship.from_ref == relationship["from_ref"],
                Relationship.relation_type == relationship["relation_type"],
                Relationship.to_ref == relationship["to_ref"],
            )
        )
        explicit = relationship["to_ref"] in plan.explicit_children
        if (
            relationship["from_ref"] in protected_refs
            or relationship["to_ref"] in protected_refs
        ):
            # A generated edge may already be satisfied. Never silently omit a
            # missing one or change a protected endpoint to make it fit.
            if explicit or existing is None:
                raise MarkdownPlacementError
            continue
        if not explicit:
            _remove_stale_workspace_host_relationships(
                session, relationship, source_ref=plan.payload["source"],
            )
        create_relationship(
            session,
            from_ref=relationship["from_ref"],
            relation_type=relationship["relation_type"],
            to_ref=relationship["to_ref"],
        )
        if existing is None:
            inserted_relationships += 1

    ensure_owner_coverage_preserved(
        session,
        previously_covered_ids=previously_covered_ids,
    )
    ensure_objects_directly_owned(session, created_ids)
    return SeedImportResult(
        objects_imported=imported_objects,
        relationships_imported=inserted_relationships,
    )


def _remove_stale_workspace_services(
    session: Session, objects: list[CatalogObjectIn], owner_id: str, created: set[str],
) -> None:
    planned = {obj.id for obj in objects}
    replacements: dict[str, list[CatalogObjectIn]] = {}
    for obj in objects:
        if (
            # An unchanged sibling with the same label is not a conversion.
            obj.id in created
            and obj.kind == "service"
            and obj.data.get("source") == "workspace_markdown_import"
            and obj.data.get("import_notes", {}).get("import_role") == "hosted_service"
        ):
            replacements.setdefault(obj.label, []).append(obj)
    if not replacements:
        return

    rows = session.scalars(select(CatalogObject).where(CatalogObject.kind == "service")).all()
    for row in rows:
        matches = replacements.get(row.label)
        # Only retire the old unsplit slug from this input, never a service
        # from another TOOLS.md or a split sibling with the same display label.
        if not matches or row.id in planned or row.id != _slugify(row.label):
            continue
        if not _same_import_source(row, matches[0].provenance.source_ref, for_update=True):
            continue
        if len(matches) != 1:
            raise MarkdownPlacementError
        replacement = matches[0]
        stale_ref = f"service:{row.id}"
        # Only legacy runtime placements are generated links to an unsplit
        # service. Leave all other references for delete_object to reject.
        placements = session.scalars(
            select(Relationship).where(
                Relationship.to_ref == stale_ref,
                Relationship.relation_type == "hosts",
            )
        ).all()
        for edge in placements:
            runtime = session.get(CatalogObject, edge.from_ref.partition(":")[2])
            provenance, _ = load_provenance(row.provenance_json)
            data = load_catalog_data(row.id, row.data_json).data
            if (
                runtime is None
                or runtime.kind != "system"
                or not _same_import_source(
                    runtime, replacement.provenance.source_ref, for_update=True,
                )
                or (
                    provenance.source_ref != "workspace_markdown_import"
                    and data.get("system_id") != edge.from_ref
                )
            ):
                raise MarkdownPlacementError
            delete_relationship(
                session,
                edge.id,
                audit_action="markdown_relationship_delete",
                audit_actor="markdown-import",
                enforce_owner_coverage=False,
            )

        _retire_service_owner(session, row.id, replacement.id, owner_id)
        delete_object(session, row.id)


def _retire_service_owner(
    session: Session, old_id: str, replacement_id: str, owner_id: str,
) -> None:
    grants = session.scalars(select(ObjectGrant).where(ObjectGrant.object_id == old_id)).all()
    if not grants:
        return  # Legacy import without direct grants.
    if (
        len(grants) != 1
        or grants[0].principal_id != owner_id
        or grants[0].role != Role.OWNER
        or grants[0].scope != GrantScope.SELF
    ):
        raise MarkdownPlacementError

    # Existing objects keep their grants. Only retire the old Owner/self when
    # both members of the replacement pair actually carry the same grant.
    pair = {replacement_id, replacement_id.partition("_")[0]}
    owned = session.scalars(
        select(ObjectGrant.object_id).where(
            ObjectGrant.object_id.in_(pair),
            ObjectGrant.principal_id == owner_id,
            ObjectGrant.role == Role.OWNER,
            ObjectGrant.scope == GrantScope.SELF,
        )
    )
    if set(owned) != pair:
        raise MarkdownPlacementError
    session.delete(grants[0])
    session.flush()


def _remove_stale_workspace_host_relationships(
    session: Session,
    relationship: dict[str, str],
    *,
    source_ref: str,
) -> None:
    if relationship["relation_type"] != "hosts" or not relationship["to_ref"].startswith(
        "service:"
    ):
        return
    stale_relationships = session.scalars(
        select(Relationship).where(
            Relationship.relation_type == "hosts",
            Relationship.to_ref == relationship["to_ref"],
            Relationship.from_ref != relationship["from_ref"],
        )
    ).all()
    for stale_relationship in stale_relationships:
        stale_object_id = stale_relationship.from_ref.split(":", 1)[1]
        stale_object = session.get(CatalogObject, stale_object_id)
        if stale_object is None:
            continue
        if not _same_import_source(stale_object, source_ref, for_update=True):
            continue
        delete_relationship(
            session,
            stale_relationship.id,
            audit_action="markdown_relationship_delete",
            audit_actor="markdown-import",
            enforce_owner_coverage=False,
        )
        remaining_relationship = session.scalar(
            select(Relationship).where(
                (Relationship.from_ref == stale_relationship.from_ref)
                | (Relationship.to_ref == stale_relationship.from_ref)
            )
        )
        if remaining_relationship is None:
            delete_object(session, stale_object_id)
    session.flush()


def workspace_import_objects(session: Session, tools_path: Path) -> dict[str, CatalogObject]:
    """Return eligible imports of this input without reading any source file."""
    source_ref = str(tools_path)
    return {
        row.id: row
        for row in session.scalars(select(CatalogObject))
        if _same_import_source(row, source_ref, for_update=True)
    }


def _matches_imported_object(stored: CatalogObject, planned: CatalogObjectIn) -> bool:
    """A matching path and ID alone do not prove this row was applied."""
    data = load_catalog_data(stored.id, stored.data_json)
    # Placement can be independently assigned after import.
    return (
        data.record_state == "valid"
        and stored.kind == planned.kind
        and stored.label == planned.label
        and stored.summary == planned.summary
        and stored.status == planned.status
        and stored.lifecycle == planned.lifecycle
        and stored.health == planned.health
        and {k: v for k, v in data.data.items() if k != "placement"}
        == {k: v for k, v in planned.data.items() if k != "placement"}
    )


def _check_service_identities(
    session: Session,
    plan: MarkdownImportPlan,
    objects: list[CatalogObjectIn],
    existing_kinds: Mapping[str, str],
) -> None:
    if not plan.service_groups:
        return
    planned = {obj.id: obj for obj in objects}
    check: set[str] = set()
    for group in plan.service_groups.values():
        if len(group) > 1:
            check.update(group)

    # _unique_id numbers runtimes, not service slugs. Only old pairs outside
    # the current plan can be displaced by a shrink, including N -> N-1.
    siblings: dict[str, tuple[str, ...]] = {}
    for object_id, kind in existing_kinds.items():
        if kind != "service" or object_id in planned:
            continue
        runtime, _, slug = object_id.partition("_")
        group = plan.service_groups.get((runtime, slug))
        if group is None:
            base, _, suffix = runtime.rpartition("-")
            if suffix.isdecimal():
                group = plan.service_groups.get((base, slug))
        if group:
            siblings[object_id] = group

    alternatives: dict[str, list[CatalogObject]] = {}
    if siblings:
        for row in session.scalars(select(CatalogObject).where(CatalogObject.id.in_(siblings))):
            group = siblings[row.id]
            if not _same_import_source(
                row, planned[group[0]].provenance.source_ref, for_update=False,
            ):
                continue
            for target in group:
                # A new pair could duplicate an already displaced survivor.
                if target not in existing_kinds:
                    raise MarkdownPlacementError
                check.add(target)
                alternatives.setdefault(target, []).append(row)
    if not check:
        return

    # Check every colliding source row before updating either end of a pair.
    previous = session.scalars(select(CatalogObject).where(CatalogObject.id.in_(check)))
    for row in previous:
        imported = planned[row.id]
        runtime = planned.get(row.id.partition("_")[0])
        legacy = plan.legacy_service_evidence.get(row.id)
        if not _same_service_entry(session, row, imported, runtime, legacy):
            raise MarkdownPlacementError
        if row.id not in alternatives:
            continue
        notes = load_catalog_data(row.id, row.data_json).data["import_notes"]
        # A legacy projection can lose both the qualifier and the endpoint.
        # Do not assign a first fingerprint based on row order alone.
        if "source_entry_fingerprint" not in notes and any(
            _could_be_survivor(session, other, imported, runtime, legacy)
            for other in alternatives[row.id]
        ):
            raise MarkdownPlacementError


def _could_be_survivor(
    session: Session, other: CatalogObject, imported: CatalogObjectIn,
    expected: CatalogObjectIn | None, legacy: _LegacyServiceEvidence | None,
) -> bool:
    # A hand edit can erase the only distinguishing feature of a legacy
    # pair. Its changed projection cannot disprove the original identity.
    notes = load_catalog_data(other.id, other.data_json).data.get("import_notes")
    if not isinstance(notes, dict) or "source_entry_fingerprint" not in notes:
        runtime = session.get(CatalogObject, other.id.partition("_")[0])
        for member in (other, runtime):
            if member is None:
                return True
            provenance, valid = load_provenance(member.provenance_json)
            if not valid or provenance.manual_override:
                return True
    return _same_service_entry(session, other, imported, expected, legacy)


def _same_service_entry(
    session: Session, existing: CatalogObject, imported: CatalogObjectIn,
    expected: CatalogObjectIn | None, legacy: _LegacyServiceEvidence | None,
) -> bool:
    # The runtime suffix follows row order. Neither a regenerated edge nor
    # a display label (which drops parenthetical qualifiers) identifies a row.
    data = load_catalog_data(existing.id, existing.data_json).data
    notes = data.get("import_notes")
    if existing.kind != imported.kind or not isinstance(notes, dict):
        return False
    fingerprint = imported.data["import_notes"]["source_entry_fingerprint"]
    if "source_entry_fingerprint" in notes:
        stored_fingerprint = notes["source_entry_fingerprint"]
        label_hash = legacy.label_fingerprint if legacy else fingerprint
        if label_hash != fingerprint and stored_fingerprint == fingerprint:
            return True
        # The old hash dropped link destinations. Require independent evidence
        # even if a link was removed and only its label is left in the new row.
        if stored_fingerprint != label_hash or expected is None:
            return False
        # IP:Port and Ort destinations may affect either member of a pair.
        runtime = session.get(CatalogObject, existing.id.partition("_")[0])
        if runtime is None:
            return False
        host = load_catalog_data(runtime.id, runtime.data_json).data
        for member, stored, planned, old, keys in (
            (existing, data, imported.data, legacy.service if legacy else {},
             ("source_references", "endpoints", "access_methods")),
            (runtime, host, expected.data, legacy.runtime if legacy else {},
             ("source_references", "network", "ports", "access_methods")),
        ):
            # A protected catalog edit is not evidence that the file changed.
            # Only trust it to retain its identity, never to upgrade a hash.
            provenance, valid = load_provenance(member.provenance_json)
            if stored_fingerprint == fingerprint and valid and provenance.manual_override:
                continue
            if all(stored.get(k) == planned.get(k) for k in keys):
                continue
            if not old or any(stored.get(k) != old.get(k, planned.get(k)) for k in keys):
                return False
        return True

    # Older imports lack the fingerprint. Require the complete stored service
    # projection to match before binding the source row on its first reimport.
    notes["source_entry_fingerprint"] = fingerprint
    # SSH/SMB and some addresses occur only on the generated runtime. A
    # service-only comparison could bind a different row to the old pair.
    runtime_id = existing.id.partition("_")[0]
    runtime = session.get(CatalogObject, runtime_id)
    if runtime is None or expected is None or runtime.kind != expected.kind:
        return False
    stored = load_catalog_data(runtime.id, runtime.data_json).data
    summary = existing.summary
    if existing.id != imported.id:
        # Relabel only generated self-references when comparing another pair.
        if stored.get("related_services") == [f"service:{existing.id}"]:
            stored["related_services"] = [f"service:{imported.id}"]
        if summary == f"Service running on {runtime_id}.":
            summary = f"Service running on {expected.id}."
    # Placement can be independently assigned after import.
    if {k: v for k, v in stored.items() if k != "placement"} != {
        k: v for k, v in expected.data.items() if k != "placement"
    }:
        return False
    return (
        existing.label == imported.label
        and summary == imported.summary
        and existing.status == imported.status
        and existing.lifecycle == imported.lifecycle
        and existing.health == imported.health
        and data == imported.data
    )


def _same_import_source(
    existing: CatalogObject, source_ref: str | None, *, for_update: bool
) -> bool:
    # Manually confirmed rows are still identity evidence but never writable.
    existing_provenance, valid = load_provenance(existing.provenance_json)
    if not for_update and valid and existing_provenance.source_type == "manual":
        # Older editors replaced provenance entirely. Retained import markers
        # can still identify a possible sibling, never grant permission to write.
        data = load_catalog_data(existing.id, existing.data_json).data
        notes = data.get("import_notes")
        return (
            data.get("source") == "workspace_markdown_import"
            and isinstance(notes, dict)
            and notes.get("import_role") == "hosted_service"
        )
    return (
        valid
        and (not for_update or not existing_provenance.manual_override)
        and existing_provenance.source_type == "import"
        # Legacy imports stored the marker instead of a path. A shared
        # filename is not evidence that two paths identify the same source.
        and existing_provenance.source_ref is not None
        and existing_provenance.source_ref in {"workspace_markdown_import", source_ref}
    )


def _is_unframed_table_row(line: str) -> bool:
    # Inside a table an unescaped delimiter can separate cells even when both
    # outer pipes are missing. A new Markdown block (heading, list, etc.) ends it.
    if "|" not in line or len(escapedSplit(line)) < 2:
        return False
    tokens = MarkdownIt().disable("inline").parse(line)
    return bool(tokens) and tokens[0].type == "paragraph_open"


def _is_damaged_separator(header: list[str], cells: list[str]) -> bool:
    # A row of just markers is not data, even with missing or short cells.
    if any(cells) and all(re.fullmatch(r"[-:]*", cell) for cell in cells):
        return True

    # Separator syntax cannot supply a name or type, regardless of how
    # many other fields are damaged or where the columns occur.
    row = dict(zip(header, cells, strict=False))
    label = row.get("System") or row.get("Name") or ""
    typ = row.get("Typ") or row.get("Type") or ""
    if re.fullmatch(r"[-:]+", label) or re.fullmatch(r"[-:]+", typ):
        return True

    # Blank cells and single dashes are ordinary placeholders. Extra columns
    # must not dilute evidence of a damaged separator. Only one plain run of
    # dashes can be a literal detail alongside a name and type.
    markers = [cell for cell in cells if "-" in cell and re.fullmatch(r"[-:]{2,}", cell)]
    if not markers:
        return False
    return len(markers) > 1 or ":" in markers[0] or not (label and typ)


def _is_table_separator(line: str) -> bool:
    line = line.strip()
    return (
        line.startswith("|") and line.endswith("|")
        and all(_is_separator_cell(field) for field in escapedSplit(line[1:-1]))
    )


def _is_adjacent_header(
    header: list[str], cells: list[str], following_line: str,
) -> bool:
    # Even a non-inventory table can follow without a blank line. Do not
    # import its header or data using the previous column layout.
    if _is_table_separator(following_line):
        return True
    if not _is_inventory_header(cells):
        return False
    if cells == header:
        return True
    # Reserve bare heading pairs such as Typ | System. With additional
    # values, interpret Type/Typ in a name or notes column as data when the
    # actual type column contains a value rather than another heading.
    row = dict(zip(header, cells, strict=False))
    typ = row.get("Typ") or row.get("Type")
    if typ and typ != "Name" and typ not in _INVENTORY_DETAIL_HEADINGS:
        return len(cells) == 2 and ("Typ" in cells or "Type" in cells)
    return not _INVENTORY_DETAIL_HEADINGS.isdisjoint(cells)


def _parse_markdown_tables(markdown: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    header: list[str] | None = None
    awaiting_separator = False

    lines = markdown.splitlines()
    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        leading = line.startswith("|")
        trailing = line.endswith("|") and not line.endswith(r"\|")
        # Remove exactly one pair of outer pipes, preserving empty edge cells.
        cells = (
            [cell.strip() for cell in escapedSplit(line[1:-1])] if leading and trailing else None
        )
        separator = cells is not None and all(_is_separator_cell(cell) for cell in cells)
        if not separator and header is not None and _is_inventory_header(header) and (
            awaiting_separator or (cells and _is_damaged_separator(header, cells))
        ):
            raise MarkdownTableError(f"line={line_number} invalid_separator")
        following = lines[line_number] if line_number < len(lines) else ""
        if cells is None:
            # At a new table boundary, distinguish a broken inventory header
            # from prose containing pipes by its following separator.
            broken_header = (
                "|" in line
                and _is_table_separator(following)
                and _is_inventory_header([cell.strip() for cell in escapedSplit(line)])
            )
            if broken_header or (header is not None and not awaiting_separator and (
                leading or trailing or _is_unframed_table_row(raw_line)
            )):
                raise MarkdownTableError(f"line={line_number} missing_outer_pipe")
            header = None
            awaiting_separator = False
            continue

        # A pasted inventory can start without a blank line. Its header
        # must restart separator validation rather than count as a record.
        if not separator and (
            header is None
            or awaiting_separator
            or _is_adjacent_header(header, cells, following)
        ):
            if _is_inventory_header(cells) and len(set(cells)) != len(cells):
                raise MarkdownTableError(f"line={line_number} duplicate_heading")
            header = cells
            awaiting_separator = True
            continue
        if header is None:
            continue
        if len(cells) != len(header):
            raise MarkdownTableError(
                f"line={line_number} expected={len(header)} actual={len(cells)}"
            )
        if separator:
            awaiting_separator = False
            continue
        rows.append(dict(zip(header, cells, strict=True)))

    if awaiting_separator and _is_inventory_header(header):
        raise MarkdownTableError(f"line={len(lines)} missing_separator")
    return rows


def _is_inventory_header(header: list[str] | None) -> bool:
    return header is not None and ("System" in header or "Name" in header)


def _is_separator_cell(cell: str) -> bool:
    return re.fullmatch(r":?-{3,}:?", cell.strip()) is not None


def _is_non_infra_row(row: dict[str, str]) -> bool:
    typ = (row.get("Typ", "") or row.get("Type", "")).casefold()
    if typ in {"typ", ""}:
        return True
    return "Zeitplan" in row or "Activity" in row


def _source_decision(
    row: dict[str, str],
) -> tuple[SourceClassification, MappingIntent, DecisionReason]:
    raw_classification = _plain_text(
        row.get("Classification", "")
        or row.get("Source Classification", "")
    ).casefold()
    if raw_classification:
        if raw_classification not in SOURCE_CLASSIFICATIONS:
            raise ValueError("unknown Markdown source classification")
        classification: SourceClassification = raw_classification  # type: ignore[assignment]
    elif _is_non_infra_row(row):
        classification = "ignored"
    else:
        classification = "operational"

    default_intent, default_reason = CLASSIFICATION_DEFAULTS[classification]
    raw_intent = _plain_text(
        row.get("Catalog Intent", "")
        or row.get("Mapping Intent", "")
    ).casefold()
    if raw_intent:
        if raw_intent not in MAPPING_INTENTS:
            raise ValueError("unknown Markdown mapping intent")
        intent: MappingIntent = raw_intent  # type: ignore[assignment]
    else:
        intent = default_intent

    raw_reason = _plain_text(row.get("Decision Reason", "")).casefold()
    if raw_reason:
        if raw_reason not in DECISION_REASONS:
            raise ValueError("unknown Markdown decision reason")
        reason: DecisionReason = raw_reason  # type: ignore[assignment]
    elif classification == "ignored" and _is_non_infra_row(row):
        reason = "not_infrastructure"
    else:
        reason = default_reason
    return classification, intent, reason


def _object_kind_from_type(typ: str) -> str:
    text = _plain_text(typ).casefold()
    if text == "host" or "raspberry pi" in text:
        return "host"
    if text == "network":
        return "network"
    if "service" in text:
        return "service"
    return "system"


def _host_system_id(base_id: str, typ: str) -> str:
    container = _container_data(typ)
    container_id = str(container.get("id") or "")
    if container_id:
        return container_id
    return f"{base_id}-runtime"


def _service_id(system_id: str, base_id: str) -> str:
    return f"{system_id}_{base_id}"


def _host_system_label(label: str, typ: str) -> str:
    return label


def _display_label(label: str) -> str:
    cleaned = re.sub(r"\s+\([^)]*\)$", "", label).strip()
    return cleaned or label


def _container_data(typ: str) -> dict[str, str]:
    text = _plain_text(typ)
    match = re.search(r"\b(CT|VM|LXC)\s+(\d+)\b", text, flags=re.IGNORECASE)
    if match:
        container_type = match.group(1).lower()
        number = match.group(2)
        normalized_type = "ct" if container_type in {"ct", "lxc"} else "vm"
        return {
            "id": f"{normalized_type}-{number}",
            "type": normalized_type,
            "number": number,
            "label": f"{normalized_type.upper()} {number}",
        }
    return {
        "id": "",
        "type": "container",
        "number": "",
        "label": text,
    }


def _platform_from_type(typ: str) -> str:
    text = _plain_text(typ).casefold()
    if re.search(r"\b(ct|lxc)\b", text):
        return "LXC"
    if re.search(r"\bvm\b", text):
        return "VM"
    if re.search(r"\bwsl2?\b", text):
        return "WSL"
    return ""


def _system_ports(ports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    system_port_numbers = {22, 445}
    return [
        {
            **port,
            "scope": "system",
        }
        for port in ports
        if port.get("port") in system_port_numbers
    ]


def _service_ports(ports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    system_port_numbers = {22, 445}
    return [
        {
            **port,
            "scope": "service",
        }
        for port in ports
        if port.get("port") not in system_port_numbers
    ]


def _service_data(
    *,
    label: str,
    entry_fingerprint: str,
    usage: str,
    typ: str,
    addresses: list[dict[str, str]],
    ports: list[dict[str, Any]],
    source_references: list[dict[str, str]],
    access: str,
    auth: str,
    documented_urls: list[str],
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": 1,
        "type": "application",
        "source": "workspace_markdown_import",
        "purpose": usage,
        "endpoints": _endpoints_from_network(label, addresses, ports),
        "access_methods": _access_methods(
            _service_access_text(access),
            addresses,
            ports,
            documented_urls,
        ),
        "auth": {
            "mode": _auth_mode(_plain_text(auth or access)),
        },
        "source_references": source_references,
        "import_notes": {
            "tools_row_type": typ,
            "import_role": "hosted_service",
            "source_entry_fingerprint": entry_fingerprint,
            "access_summary": _plain_text(access),
            "auth_reference_summary": _plain_text(auth),
        },
    }
    return data


def _system_access_text(access: str) -> str:
    return _filter_access_chunks(access, {"ssh", "smb", "host"})


def _service_access_text(access: str) -> str:
    return _filter_access_chunks(access, {"web", "api", "openclaw"})


def _filter_access_chunks(access: str, allowed_markers: set[str]) -> str:
    chunks: list[str] = []
    for chunk in re.split(r"\s+·\s+|,\s*", access):
        text = _plain_text(chunk)
        if not text or text == "-":
            continue
        lower = text.casefold()
        if any(marker in lower for marker in allowed_markers):
            chunks.append(text)
    return " · ".join(chunks)


def _endpoints_from_network(
    label: str,
    addresses: list[dict[str, str]],
    ports: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    default_ip = addresses[0]["ip"] if len(addresses) == 1 else ""
    endpoints = []
    for port in ports:
        ip = port.get("ip", default_ip)
        if not ip:
            continue
        port_number = port["port"]
        scheme = "https" if port_number in {443, 8443, 8006} else "http"
        endpoints.append(
            {
                "type": "Web",
                "url": f"{scheme}://{ip}:{port_number}",
                "port": port_number,
                "protocol": port.get("protocol", "tcp"),
                "exposure": port.get("exposure", "lan"),
                "scope": "service",
            }
        )
    return endpoints


def _plain_text(value: str) -> str:
    text = _LINK.sub(r"\1", value)
    text = text.replace(chr(96), "")
    return re.sub(r"\s+", " ", text).strip()


def _slugify(value: str) -> str:
    slug = value.casefold()
    replacements = {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}
    for source, target in replacements.items():
        slug = slug.replace(source, target)
    slug = re.sub(r"\([^)]*\)", "", slug)
    slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")
    return slug or "object"


def _unique_id(base: str, seen: set[str]) -> str:
    candidate = base
    index = 2
    while candidate in seen:
        candidate = f"{base}-{index}"
        index += 1
    seen.add(candidate)
    return candidate


def _ambiguous_ids(base_counts: Counter[str]) -> set[str]:
    """Find IDs that a collision can reach in any ordering of the source rows."""
    ambiguous: set[str] = set()
    # Visit a base before its numeric suffixes. A literal suffix can itself
    # be displaced, e.g. a second "box" can push "box-2" onto "box-2-2".
    for base, count in sorted(base_counts.items()):
        overflow = count - 1 + int(base in ambiguous)
        if not overflow:
            continue
        ambiguous.add(base)
        suffix = 2
        while overflow:
            candidate = f"{base}-{suffix}"
            ambiguous.add(candidate)
            # If the literal was allocated first, the duplicate can skip it.
            if candidate not in base_counts:
                overflow -= 1
            suffix += 1
    return ambiguous


def _state_from_cell(value: str) -> AssetState:
    for marker, state in STATUS_MARKER_STATES.items():
        if marker in value:
            return state
    text = _plain_text(value).casefold()
    if any(term in text for term in ("deleted", "retired", "decommissioned")):
        return AssetState("retired", "unknown", "deleted")
    if any(term in text for term in ("planned", "inactive")):
        return AssetState("planned", "unknown", "inactive")
    if "maintenance" in text:
        return AssetState("active", "maintenance", "inactive")
    if any(term in text for term in ("partial", "degraded", "warning")):
        return AssetState("active", "degraded", "active")
    if any(term in text for term in ("down", "offline", "failed")):
        return AssetState("active", "down", "inactive")
    if text == "healthy":
        return AssetState("active", "healthy", "active")
    return AssetState("active", "unknown", "active")


def _source_references(
    tools_path: Path,
    references_base: Path,
    ref_cell: str,
) -> list[dict[str, str]]:
    refs = [{"label": "TOOLS.md", "uri": str(tools_path)}]
    for label, uri in _LINK.findall(ref_cell):
        if uri.startswith("references/"):
            refs.append({"label": label, "uri": str(references_base / uri)})
        else:
            refs.append({"label": label, "uri": uri})
    return refs


_IPV4_PATTERN = r"\b(?:\d{1,3}\.){3}\d{1,3}\b"


def _addresses_from_cell(value: str) -> list[dict[str, str]]:
    addresses = []
    seen = set()
    for ip in re.findall(_IPV4_PATTERN, value):
        if ip in seen:
            continue
        seen.add(ip)
        address = ipaddress.ip_address(ip)
        network = (
            str(ipaddress.ip_network(f"{address}/24", strict=False))
            if address.is_private
            else ""
        )
        addresses.append(
            {
                "ip": ip,
                "family": "ipv4",
                "interface": "",
                "network": network,
                "scope": "lan",
            }
        )
    return addresses


def _urls_from_cell(value: str) -> list[str]:
    urls: list[str] = []
    for raw_url in re.findall(r"https?://[^\s·`]+", value):
        url = raw_url.rstrip(".,;)")
        if url not in urls:
            urls.append(url)
    return urls


def _ports_from_cell(
    value: str, addresses: list[dict[str, str]],
) -> list[dict[str, Any]]:
    ports = []
    seen = set()
    for ip, port_text in re.findall(rf"({_IPV4_PATTERN})?:(\d{{1,5}})\b", value):
        port = int(port_text)
        # One address is implicit, including for shorthand like ":22 · :8080".
        # With multiple addresses preserve the documented pair through the split.
        binding = ip if len(addresses) > 1 else ""
        if not 1 <= port <= 65535 or (binding, port) in seen:
            continue
        seen.add((binding, port))
        ports.append(
            {
                **({"ip": binding} if binding else {}),
                "port": port,
                "protocol": "tcp",
                "purpose": _purpose_for_port(port),
                "exposure": "lan",
            }
        )
    return ports


def _purpose_for_port(port: int) -> str:
    known = {
        22: "SSH",
        80: "HTTP",
        443: "HTTPS",
        445: "SMB",
        8000: "Web/API",
        8006: "Proxmox Web UI/API",
        8089: "Management API",
        11434: "Ollama API",
    }
    return known.get(port, "Documented service port")


def _credential_provider(auth: str) -> str:
    text = auth.casefold()
    if "infisical" in text:
        return "infisical"
    if "vault" in text:
        return "vaultwarden"
    if "secrets.json" in text:
        return "secrets_json"
    if ".env" in text or "env" in text:
        return "env_file"
    if "local" in text:
        return "local_file"
    return "external"


def _access_methods(
    access: str,
    addresses: list[dict[str, str]],
    ports: list[dict[str, Any]],
    documented_urls: list[str],
) -> list[dict[str, Any]]:
    methods = []
    default_ip = addresses[0]["ip"] if len(addresses) == 1 else ""
    port_ips: dict[int, str] = {}
    for port in ports:
        if ip := port.get("ip", default_ip):
            port_ips.setdefault(port["port"], ip)
    for chunk in re.split(r"\s+·\s+|,\s*", access):
        text = _plain_text(chunk)
        if not text or text == "-":
            continue
        method_type = _method_type(text)
        endpoint = _endpoint_for_method(
            method_type,
            default_ip,
            port_ips,
            documented_urls,
        )
        if not endpoint:
            continue
        methods.append(
            {
                "type": method_type,
                "endpoint": endpoint,
                "auth_mode": _auth_mode(text),
                "notes": text,
            }
        )
    return methods


def _method_type(value: str) -> str:
    text = value.casefold()
    for marker, method_type in ACCESS_TYPES.items():
        if marker in text:
            return method_type
    return "other"


def _endpoint_for_method(
    method_type: str,
    default_ip: str,
    port_ips: dict[int, str],
    documented_urls: list[str],
) -> str:
    if documented_urls and method_type in {"web", "api", "other"}:
        return documented_urls[0]
    if method_type == "ssh":
        ip = port_ips.get(22, default_ip)
        return f"ssh://{ip}:22" if ip else ""
    if method_type == "smb":
        ip = port_ips.get(445, default_ip)
        return f"//{ip}" if ip else ""
    if method_type == "web":
        port = min(port_ips.keys() & {80, 443, 8000, 8006, 8080, 8443}, default=None)
        if port is not None:
            scheme = "https" if port in {443, 8443, 8006} else "http"
            return f"{scheme}://{port_ips[port]}:{port}"
    elif method_type == "api":
        port = min(port_ips.keys() - {22}, default=None)
        if port is not None:
            return f"http://{port_ips[port]}:{port}"
    else:
        return default_ip
    return f"http://{default_ip}" if default_ip else ""


def _auth_mode(value: str) -> str:
    text = value.casefold()
    if "no auth" in text or "offen" in text:
        return "none"
    if "key" in text:
        return "key"
    if "token" in text:
        return "token"
    if "password" in text or "login" in text:
        return "password"
    return "documented"
