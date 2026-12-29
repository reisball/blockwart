"""Shared selectors for the audit timeline and single-event reads."""

from collections.abc import Mapping
from typing import Literal

AuditProjection = Literal["full", "summary", "part"]
MAX_AUDIT_EVENT_ID = 2**31 - 1


def valid_audit_selectors(params: Mapping[str, object]) -> bool:
    """Keep timeline controls and single-event selectors mutually exclusive."""
    projection = params.get("projection", "full")
    if projection == "full":
        return "event_id" not in params
    if params.get("cursor") == "":
        return False
    if projection == "part":
        # Query strings and JSON integers must name the same canonical ID.
        event_id = str(params.get("event_id", ""))
        return (
            params.keys() <= {"projection", "event_id", "cursor"}
            and event_id.isascii() and event_id.isdecimal() and not event_id.startswith("0")
        )
    return projection == "summary" and params.keys() <= {
        "projection", "limit", "cursor", "direction", "include_total",
    }
