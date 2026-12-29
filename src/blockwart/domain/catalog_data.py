import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

CatalogRecordState = Literal["valid", "corrupt"]


def supported_value[T: str](value: object, choices: tuple[T, ...]) -> T | None:
    """Project a stored value into a closed vocabulary without rewriting legacy data."""
    return next((choice for choice in choices if value == choice), None)


@dataclass(frozen=True)
class CatalogDataDiagnostic:
    code: Literal["corrupt_record"]
    object_id: str
    message: str


@dataclass(frozen=True)
class CatalogDataRead:
    data: dict[str, Any]
    record_state: CatalogRecordState
    diagnostics: tuple[CatalogDataDiagnostic, ...] = ()


def same_json_value(left: object, right: object) -> bool:
    """Compare nested catalog values without Python's bool/int/float coercion."""
    if left is right:
        return True
    if type(left) is not type(right):
        return False
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        return left.keys() == right.keys() and all(
            same_json_value(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, list | tuple) and isinstance(right, list | tuple):
        return len(left) == len(right) and all(
            same_json_value(a, b) for a, b in zip(left, right, strict=True)
        )
    if isinstance(left, float):
        # The persisted JSON distinguishes 0.0 from -0.0.
        return repr(left) == repr(right)
    return left == right


def load_catalog_data(object_id: str, data_json: str | None) -> CatalogDataRead:
    """Read catalog JSON without allowing one corrupt row to break read surfaces."""

    try:
        data = json.loads(data_json)
    except (TypeError, ValueError, RecursionError):
        return corrupt_catalog_data(
            object_id,
            f"Catalog object {object_id} has invalid data_json",
        )
    if not isinstance(data, dict):
        return corrupt_catalog_data(
            object_id,
            f"Catalog object {object_id} data_json is not an object",
        )
    return CatalogDataRead(data=data, record_state="valid")


def corrupt_catalog_data(object_id: str, message: str) -> CatalogDataRead:
    return CatalogDataRead(
        data={},
        record_state="corrupt",
        diagnostics=(
            CatalogDataDiagnostic(
                code="corrupt_record",
                object_id=object_id,
                message=message,
            ),
        ),
    )
