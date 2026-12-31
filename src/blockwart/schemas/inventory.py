"""Shared household inventory selector. No credential, URL or discovery fields."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class InventoryQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    inventory: Literal["assets", "endpoints"] = "assets"
    kind: Literal["", "host", "system", "service", "device", "network"] = ""
    q: str = Field("", max_length=200)
    role: str = Field("", max_length=128)
    room: str = Field("", max_length=192)
    site: str = Field("", max_length=200, description="Site network ref or ID")
    network: str = Field("", max_length=200, description="LAN or overlay ref or ID")
    exposure: Literal["", "lan", "public", "vpn", "internal", "loopback", "unknown"] = ""
    protocol: str = Field("", max_length=64)
    port: int | None = Field(None, ge=1, le=65535)
    endpoint_type: str = Field("", max_length=128)
    active_only: bool = True

    def criteria(self) -> dict[str, Any]:
        return self.model_dump(exclude={"inventory"})


class InventoryPageQuery(InventoryQuery):
    limit: int = Field(20, ge=1, le=50)
    offset: int = Field(0, ge=0, le=2147483647)

    def criteria(self) -> dict[str, Any]:
        return self.model_dump(exclude={"inventory", "limit", "offset"})


class InventoryPage(BaseModel):
    inventory: Literal["assets", "endpoints"]
    total: int
    count: int
    next_offset: int | None
    results: list[dict[str, Any]]
