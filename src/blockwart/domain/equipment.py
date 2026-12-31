"""Optional household classification in the existing label namespace."""

import re
from collections.abc import Mapping
from typing import Any

ROLE_KEYS = (
    "desktop", "laptop", "server", "nas", "tv", "speaker", "phone", "tablet", "printer",
    "camera", "iot", "switch", "router", "access_point", "mesh_node", "gateway",
)
ROLE_PATTERN = r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*"


def _value(label: object, key: str) -> str:
    if not isinstance(label, str) or not label.startswith(key + ":"):
        return ""
    value = label.partition(":")[2].strip()
    if key == "role" and not re.fullmatch(ROLE_PATTERN, value):
        return ""
    return value


def equipment_labels(data: Mapping[str, Any]) -> dict[str, str]:
    labels = data.get("labels")
    if not isinstance(labels, list):
        labels = []
    return {
        key: next((v for label in labels if (v := _value(label, key))), "")
        for key in ("role", "room")
    }


def set_equipment_labels(data: dict[str, Any], submitted: Mapping[str, str | None]) -> None:
    current = equipment_labels(data)
    for key, raw in submitted.items():
        value = (raw or "").strip()
        if value == current[key]:
            continue
        if key == "role" and value and not re.fullmatch(ROLE_PATTERN, value):
            raise ValueError("Invalid equipment role")
        if len(value) > (128 if key == "role" else 192) or not all(c.isprintable() for c in value):
            raise ValueError("Invalid equipment label")
        labels = data.get("labels", [])
        if not isinstance(labels, list):
            raise ValueError("Cannot replace unstructured labels")
        keep = [item for item in labels if not _value(item, key)]
        if value:
            keep.append(f"{key}:{value}")
        if keep:
            data["labels"] = keep
        else:
            data.pop("labels", None)
