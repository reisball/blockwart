"""Typed evidence on logical links. No probing, DNS or inferred transit."""

from __future__ import annotations

from ipaddress import ip_address, ip_network
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

InterfaceName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
]
MAX_LINK_ENTRIES = 128
PATH_RELATION_TYPES = ("member_of", "routes_via")


class Membership(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    interface: InterfaceName
    kind: Literal["segment", "overlay"]


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    destination: str = Field(
        max_length=49, description="IPv4 or IPv6 network in CIDR notation, with no host bits."
    )
    ingress_interface: InterfaceName | None = None
    egress_interface: InterfaceName | None = None
    snat: bool | None = None

    @field_validator("destination")
    @classmethod
    def validate_prefix(cls, value: str) -> str:
        value = value.strip()
        _, _, prefix = value.partition("/")
        if not prefix.isascii() or not prefix.isdecimal() or "%" in value:
            raise ValueError("Expected an unscoped CIDR prefix")
        return str(ip_network(value, strict=True))


def select_routes(
    routes: list[dict[str, object]], destination: str | None
) -> tuple[str, str | None, list[dict[str, object]]]:
    """Choose all equally specific visible matches, never a tie-breaking default."""
    if destination is None:
        return "inventory", None, routes
    if "%" in destination:
        raise ValueError("Expected an unscoped IP address")
    address = ip_address(destination.strip())
    best = -1
    matches = []
    for route in routes:
        network = ip_network(str(route["destination"]))
        if address not in network or network.prefixlen < best:
            continue
        if network.prefixlen > best:
            best = network.prefixlen
            matches.clear()
        matches.append(route)
    status = "no_match" if not matches else "matched" if len(matches) == 1 else "ambiguous"
    return status, str(address), matches
