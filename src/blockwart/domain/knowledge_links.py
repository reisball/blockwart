"""Shared projection of declared knowledge links, including legacy shapes."""

from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from typing import Any

from blockwart.domain.references import TypedReference
from blockwart.domain.relationships import iter_typed_reference_strings


def knowledge_references(value: object) -> Iterable[TypedReference]:
    """Use the catalog's recursive traversal for both visibility and removals."""
    for candidate in iter_typed_reference_strings(value):
        try:
            yield TypedReference.parse(candidate)
        except ValueError:
            continue


def project_links(
    data: Mapping[str, Any],
    paths: Iterable[str],
    can_discover: Callable[[str], bool],
) -> dict[str, Any]:
    """Filter list entries independently; never partially expose a legacy entry."""
    def visible(value: object) -> bool:
        if isinstance(value, str):
            try:
                ref = TypedReference.parse(value)
            except ValueError:
                return False
            return can_discover(ref.object_id)
        return all(can_discover(ref.object_id) for ref in knowledge_references(value))

    projected = deepcopy(dict(data))
    for path in paths:
        key = path.removesuffix("[]")
        raw = projected.get(key)
        if path.endswith("[]") and isinstance(raw, list):
            projected[key] = [item for item in raw if visible(item)]
        elif path.endswith("[]"):
            # A legacy scalar in a list field can be free text. Keep it
            # readable for canonical repair, filtering actual links as usual.
            if not all(can_discover(ref.object_id) for ref in knowledge_references(raw)):
                projected.pop(key, None)
        elif not visible(raw):
            projected.pop(key, None)
    return projected
