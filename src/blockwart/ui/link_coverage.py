"""Direct documentation check over the existing authorized detail view only."""

from collections.abc import Iterator
from dataclasses import dataclass

from blockwart.domain.asset_state import is_asset_kind
from blockwart.domain.knowledge_links import knowledge_references
from blockwart.domain.references import TypedReference
from blockwart.schemas.catalog import OBJECT_KINDS, CatalogObjectOut
from blockwart.services.queries import CatalogDetailReadModel


@dataclass(frozen=True)
class LinkCoverage:
    state: str
    targets: tuple[str, ...] = ()
    standalone: bool = False
    partial: bool = False
    invalid_example: tuple[str, str] | None = None
    limit: int = 12


def _direct_refs(detail: CatalogDetailReadModel, obj: CatalogObjectOut) -> Iterator[str | None]:
    if obj.kind == "service":
        for edge in detail.relationship_groups.get("outbound", ()):
            if edge["relation_type"] == "depends_on":
                yield edge["to_ref"]
    else:
        assets = obj.data.get("related_assets", [])
        for entry in assets if isinstance(assets, list) else [assets]:
            if isinstance(assets, list) and isinstance(entry, str):
                yield entry
            elif all(_readable_target(detail, r) for r in knowledge_references(entry)):
                # Do not interpret legacy shapes or reveal a partly concealed entry
                # by changing even the availability message.
                yield None


def _readable_target(
    detail: CatalogDetailReadModel, ref: TypedReference
) -> CatalogObjectOut | None:
    target = detail.object_map.get(str(ref))
    if target is None:
        # A wrong kind is evidence of a broken link only for a readable ID.
        for kind in OBJECT_KINDS:
            target = detail.object_map.get(f"{kind}:{ref.object_id}")
            if target is not None:
                break
    return target if target is not None and target.visibility == "detail" else None


def link_coverage(detail: CatalogDetailReadModel) -> LinkCoverage | None:
    obj = detail.catalog_object
    if obj.visibility != "detail" or obj.kind not in {"project", "service"}:
        return None
    if obj.record_state != "valid":
        return LinkCoverage("unavailable")

    info = obj.data.get("service_information")
    standalone = (
        obj.kind == "service"
        and isinstance(info, dict)
        and info.get("dependency_review") == "standalone"
    )
    targets: dict[str, None] = {}
    invalid = unavailable = partial = False
    invalid_example = None
    checked = 0
    for value in _direct_refs(detail, obj):
        if value is None:
            unavailable = True
            break
        try:
            ref = TypedReference.parse(value)
        except ValueError:
            invalid = True
            break
        target = _readable_target(detail, ref)
        if target is None:
            # The detail view can contain discovery stubs. Never let them
            # consume a slot, change the outcome or trigger the overflow hint.
            continue
        if checked == LinkCoverage.limit:
            partial = True
            break
        checked += 1
        if target.record_state != "valid":
            unavailable = True
        elif target.kind != ref.kind or not is_asset_kind(target.kind):
            invalid = True
            if invalid_example is None:
                invalid_example = (ref.kind, f"{target.kind}:{target.id}")
        else:
            targets[value] = None

    if invalid:
        state = "invalid"
    elif unavailable:
        state = "unavailable"
    elif standalone and targets:
        state = "conflict"
    elif targets:
        state = "linked"
    elif standalone:
        state = "standalone"
    else:
        state = "gap_" + obj.kind
    return LinkCoverage(state, tuple(targets), standalone, partial, invalid_example)
