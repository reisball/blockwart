"""Presentation-only icon selection from authorized catalog facts, never display names."""

import re
from collections.abc import Mapping
from typing import Any

from blockwart.domain.auth import ObjectVisibility
from blockwart.domain.equipment import equipment_labels
from blockwart.domain.network_profiles import network_category, network_role
from blockwart.schemas.catalog import CatalogObjectReadOut

_NETWORK_ICONS = {
    "router": "router",
    "gateway": "router",
    "switch": "switch",
    "access_point": "access_point",
}
_PLATFORMS = {"vm": "vm", "lxc": "lxc", "docker": "docker", "docker-compose": "docker"}


def _token(value: object) -> str:
    return value.strip().casefold() if isinstance(value, str) else ""


def icon_key(kind: str, data: Mapping[str, Any]) -> str:
    if kind == "network":
        if network_role(data) == "vpn_access":
            return "vpn"
        return _NETWORK_ICONS.get(network_category(data), kind)
    if kind not in ("host", "system", "device"):
        return kind

    # Imported systems may still use type. A VM/LXC with Docker installed
    # remains a VM/LXC, irrespective of its software or tags.
    platform = _token(data.get("platform")) or _token(data.get("type"))
    if platform in _PLATFORMS:
        return _PLATFORMS[platform]

    for section in ("hardware", "device"):
        facts = data.get(section)
        if not isinstance(facts, Mapping):
            continue
        model = _token(facts.get("model"))
        maker = _token(facts.get("manufacturer"))
        if re.search(r"\b(?:raspberry[ -]?pi|rpi)(?=\b|\d)", f"{maker} {model}"):
            return "raspberry_pi"
        if _token(facts.get("category")) == "nas" or re.search(
            r"\b(?:nas|diskstation|rackstation|truenas)\b", model
        ):
            return "nas"
        if maker == "synology" and re.match(r"^(?:ds|rs)\d", model):
            return "nas"
        if maker == "qnap" and model.startswith(("ts-", "tvs-")):
            return "nas"

    if kind in {"host", "device"}:
        role = equipment_labels(data)["role"]
        if role in {"tv", "speaker", "desktop", "laptop", "phone", "tablet", "printer", "camera"}:
            return role
        if role in {"nas", "access_point", "switch", "router"}:
            return role
        if role == "mesh_node":
            return "access_point"

    # Explicit, whole tags (including legacy pilot tags), not substrings of
    # names, summaries or unrelated text.
    tags = set()
    for field in ("labels", "tags"):
        values = data.get(field)
        if isinstance(values, list):
            tags.update(_token(value) for value in values)
    if tags & {"raspberry-pi", "raspberry pi", "rpi"}:
        return "raspberry_pi"
    if "nas" in tags:
        return "nas"
    if kind == "system" and not platform and "docker" in tags:
        return "docker"
    return kind


def object_icon_key(obj: CatalogObjectReadOut) -> str:
    if obj.visibility != ObjectVisibility.DETAIL:
        return obj.kind
    return icon_key(obj.kind, obj.data)
