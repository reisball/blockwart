"""Bound serialized output only after normal audit authorization and redaction."""

import hashlib
import json

from blockwart.schemas.v1 import V1AuditPartOut, V1AuditSummaryOut
from blockwart.services.pagination import InvalidCursor, decode_page_cursor, encode_page_cursor
from blockwart.services.queries import AuditEventReadModel

# Reserve 2,000 of 30,000 bytes for the page envelope, totals and fixed-size
# cursor. Compact ASCII JSON (MCP text) also upper-bounds REST UTF-8 bytes.
_CONTENT_BYTES = 28_000
_SUMMARY_LENGTH = 240
_FIELD_COUNT = 8
_FIELD_LENGTH = 128


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def _summary(event: AuditEventReadModel) -> V1AuditSummaryOut:
    changes = event["details"].get("changes")
    fields = None
    truncated = False
    if isinstance(changes, list):
        fields = []
        for change in changes:
            field = change.get("field") if isinstance(change, dict) else None
            if not isinstance(field, str) or not field or len(field) > _FIELD_LENGTH:
                truncated = True
                continue
            if len(fields) == _FIELD_COUNT:
                truncated = True
                break
            fields.append(field)
    return V1AuditSummaryOut(
        id=event["id"], action=event["action"], actor=event["actor"],
        created_at=event["created_at"], summary=event["summary"][:_SUMMARY_LENGTH],
        summary_truncated=len(event["summary"]) > _SUMMARY_LENGTH,
        changed_fields=fields, changed_fields_truncated=truncated,
    )


def audit_summaries(events: list[AuditEventReadModel]) -> list[V1AuditSummaryOut]:
    # Even at 12 bytes/code point one bounded item always fits (actor <= 128,
    # action <= 96, 240 summary characters and at most eight 128-character paths).
    remaining = _CONTENT_BYTES
    items = []
    for event in events:
        item = _summary(event)
        remaining -= len(_json(item.model_dump())) + 1
        if remaining < 0:
            break
        items.append(item)
    return items


def audit_event_part(
    event: AuditEventReadModel, *, object_id: str, scope: str, cursor: str | None,
) -> V1AuditPartOut:
    # Split the serialized event, not its fields: a single scalar can exceed
    # the budget. A quote or backslash costs two bytes in the outer JSON.
    serialized = _json(event)
    size = _CONTENT_BYTES // 2
    options = dict(
        resource=f"objects/{object_id}/audit-events/{event['id']}",
        sort="offset", direction="asc",
        query={"access": scope, "view": hashlib.sha256(serialized.encode("ascii")).hexdigest()},
    )
    position = decode_page_cursor(cursor, **options)
    offset = 0
    if position is not None:
        primary, tie = position
        if not primary.isascii() or not primary.isdecimal() or tie != str(event["id"]):
            raise InvalidCursor("Invalid audit fragment")
        offset = int(primary)
        if primary != str(offset) or not 0 < offset < len(serialized) or offset % size:
            raise InvalidCursor("Invalid audit offset")
    end = offset + size
    next_cursor = None
    if end < len(serialized):
        next_cursor = encode_page_cursor(**options, primary=str(end), tie_breaker=str(event["id"]))
    return V1AuditPartOut(
        event_id=event["id"], offset=offset, fragment=serialized[offset:end],
        next_cursor=next_cursor,
    )
