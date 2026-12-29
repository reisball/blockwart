# Reading large audit events

`GET /api/v1/objects/{object_id}/audit-events` and
`blockwart.list_audit_events` return the existing full timeline by default
(`projection=full`). Even one event can exceed a client's output limit.
Use the following two requests when the client needs bounded responses.

## 1. Find the event

```json
{"object_id":"demo-service","projection":"summary","limit":20,"include_total":true}
```

REST: `GET /api/v1/objects/demo-service/audit-events?projection=summary&limit=20&include_total=true`

Each item includes `id`, `created_at`, `actor`, `action`, a summary of up to
240 characters, and `changed_fields` (up to eight complete paths of at most
128 characters each). `changed_fields: null` means there is no structured
change list. Snapshots are not diffed. Check `summary_truncated` and
`changed_fields_truncated` for omissions. Reference content is excluded
from this overview even for a content reader. `has_details: true` means
the authorized event is available through the second request.

Follow `next_cursor` as `cursor` with the same object and projection until
null. A page may end before `limit` to fit the budget. The timeline is
newest first by timestamp and ID; REST also supports `direction=asc`.
The optional `total` counts visible events, not fragments.

## 2. Read one event

For an example ID of 42:

```json
{"object_id":"demo-service","projection":"part","event_id":42}
```

REST: `GET /api/v1/objects/demo-service/audit-events?projection=part&event_id=42`

Repeat with the returned `next_cursor` as `cursor`; omit `limit`,
`include_total` and `direction`. Decode each response as JSON, concatenate
its `fragment` strings in cursor order, then parse the result **once**
as JSON. The resulting object equals one item of the authorized full
timeline. A fragment may split a JSON escape or a value. Its `offset`
is the zero-based character position in that ASCII-escaped JSON string.

Each successful summary page and part is at most **30,000 bytes** in
the UTF-8 REST response body and in the compact ASCII-escaped MCP
`content[0].text` (excluding protocol framing). This is a Blockwart
response budget, not an MCP limit or a bound on server-side event size.

Cursors are opaque and bound to the query and caller's access. Every
part rechecks current object and peer visibility and re-applies historical
redaction. An absent, concealed or unrelated event returns the same
not-found response. A cursor can become invalid if permissions or the
published event view change. Discard partial data and restart with a
fresh authorized read; never combine fragments across views.
