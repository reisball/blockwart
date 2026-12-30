"""Opt-in network roles and interpretations of existing directed catalog links.

The profile is a closed write extension, not a change to the pinned v1 graph
types. Old records with arbitrary extra properties remain readable.
"""

from collections.abc import Mapping
from typing import Any

from blockwart.domain.object_schema import (
    VIOLATION_FIELD_NOT_ALLOWED,
    FieldSpec,
    ObjectSchemaError,
    validate_fields,
)

NETWORK_ROLES = ("site", "lan", "overlay", "vpn_access")
NETWORK_DEVICE_CATEGORIES = frozenset(
    {"switch", "router", "access_point", "mesh", "firewall", "gateway", "other_device"}
)
VPN_ENDPOINT_CATEGORIES = ("router", "gateway", "firewall")
PROFILE_PATH = "network.topology_v1"
_PROFILE_FIELDS = (
    FieldSpec(PROFILE_PATH, "object", allowed_keys=frozenset({"role"})),
    FieldSpec(f"{PROFILE_PATH}.role", "enum", required=True, enum_values=frozenset(NETWORK_ROLES)),
)


def validate_network_profile(kind: str, data: Mapping[str, Any]) -> None:
    network = data.get("network")
    if not isinstance(network, Mapping) or "topology_v1" not in network:
        return
    if kind != "network" or network.get("category") != "segment":
        raise ObjectSchemaError(
            f"data.{PROFILE_PATH}",
            "is only allowed for a network of category segment",
            violation=VIOLATION_FIELD_NOT_ALLOWED,
        )
    validate_fields(data, _PROFILE_FIELDS)


def network_category(data: Mapping[str, Any]) -> str:
    network = data.get("network")
    category = network.get("category") if isinstance(network, Mapping) else None
    return category if isinstance(category, str) else ""


def network_role(data: Mapping[str, Any]) -> str:
    """Return only explicit, well-formed segment roles, never labels or aliases."""
    network = data.get("network")
    if not isinstance(network, Mapping) or network.get("category") != "segment":
        return ""
    profile = network.get("topology_v1")
    if not isinstance(profile, Mapping) or profile.keys() != {"role"}:
        return ""
    role = profile["role"]
    return role if isinstance(role, str) and role in NETWORK_ROLES else ""


def association(
    source_data: Mapping[str, Any], relation: str, target_data: Mapping[str, Any]
) -> str:
    """Interpret a directed link between two networks; other links stay generic."""
    if relation == "related_to":
        category = network_category(source_data)
        physical = category in NETWORK_DEVICE_CATEGORIES
        target_role = network_role(target_data)
        if target_role == "lan" and physical:
            return "on_lan"
        if target_role == "site" and (
            physical or (category == "segment" and network_role(source_data) in ("", "lan"))
        ):
            return "at_site"
    if (
        relation == "uses"
        and network_role(source_data) == "vpn_access"
        and network_category(target_data) in VPN_ENDPOINT_CATEGORIES
    ):
        return "vpn_on"
    return ""


def membership_kinds(role: str) -> tuple[str, ...]:
    """Unprofiled segments retain both historic membership kinds."""
    if not role:
        return ("segment", "overlay")
    if role == "lan":
        return ("segment",)
    if role == "overlay":
        return ("overlay",)
    return ()


def profile_link_contract() -> dict[str, Any]:
    """Describe profile-specific interpretations, not new edge types or metadata."""
    return {
        "related_to": {
            "network_device_categories": sorted(NETWORK_DEVICE_CATEGORIES),
            "at_site": "LAN, unprofiled segment or network device -> site",
            "on_lan": "Network device -> LAN (explicit lan role only)",
        },
        "uses": {
            "vpn_on": "VPN access -> network device",
            "target_categories": list(VPN_ENDPOINT_CATEGORIES),
        },
        "member_of": {
            "target_category": "segment",
            "membership_kinds_by_target_role": {
                role: list(membership_kinds(role)) for role in NETWORK_ROLES
            },
            "unprofiled_membership_kinds": list(membership_kinds("")),
        },
    }


def network_profile_contract() -> dict[str, Any]:
    return {
        "path": f"data.{PROFILE_PATH}",
        "requirement": "optional",
        "category": "segment",
        "type": "object",
        "required": ["role"],
        "role": {"type": "string", "enum": list(NETWORK_ROLES)},
        "unknown_fields": "forbidden",
        "description": (
            "Separate network objects linked by directed references, not placement, "
            "connectivity or access grants. Other related_to and uses links stay generic."
        ),
        "relationships": profile_link_contract(),
    }
