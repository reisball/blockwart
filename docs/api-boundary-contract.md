# API Boundary Contract

Blockwart's v1, catalog-compatibility, and Agent-compatibility APIs use one
external time, error, and record-integrity contract. The HTML UI remains a
separate surface.

## Timestamps

All externally returned catalog, Agent, MCP, and audit timestamps are RFC3339 UTC
strings ending in `Z`, including microseconds:

```text
2026-07-22T21:07:38.123456Z
```

Blockwart stores application timestamps without timezone metadata in PostgreSQL.
It defines existing naive values as UTC and formats them accordingly. New
application timestamps are also produced from UTC before their timezone marker is
removed for storage. No local timezone is inferred.

## REST Errors

Failed REST requests under `/api` use this envelope:

```json
{
  "error": {
    "code": "not_found",
    "message": "Catalog object not found",
    "correlation_id": "0cbb940f-a9e9-4078-9309-549ab5eb433d"
  }
}
```

Validation failures may add safe `details`. Each detail carries exactly the
canonical published fields, in this order:

- `code`: a stable machine-readable violation type from the schema projection's
  `violation_policy` (for example `required_field_missing`, `value_not_allowed`,
  `type_mismatch`, `forbidden_key`, or `invalid_value` for any unrecognized
  rejection);
- `location`: the rejected path inside the request (for example `body.data.network.category`);
- `message`: the published description of the violation, regenerated from the
  domain violation catalog;
- `path`: the canonical path the domain rejected. That is the catalog data path
  for an object write (for example `data.network.category`) and the
  relationship command path for a relationship write (`relation_type`,
  `from_ref`, `to_ref`, `metadata`, or `metadata.<field>`), or `null` when a
  rejection did not map to a canonical path;
- `rule`: the published schema-rule name when a schema postcondition rejected
  the write (for example `reject_credential_value_keys`), or `null` otherwise.

### Shared input-validation rules

Catalog security/ACL, placement, asset-state, provenance timestamps and project
record/action validators emit source-structured diagnostics. The schema
projection publishes their stable names and descriptions in
`violation_policy.input_rules`. Examples are `secret_content`, `acl_metadata`,
`placement_state`, `timestamp_rfc3339` and `github_reference_identity`.

`path` also accepts catalog envelope fields (such as `summary` or
`provenance.observed_at`) and project record/action fields (such as
`github_references[0]`, `criteria` or `body`). `location` retains the enclosing
model and array location. Multi-field semantic rules name their model scope
instead of falsely naming a single field; their `path` may be null while
`rule` remains specific. This also applies to authorized project patch/merged
record validation. No submitted value, stored identity or raw exception text
is reflected.

Recursive security scans retain distinct findings, deduplicate and sort the
public results, and return at most 20 details. Scanner paths use only published
field vocabulary; unknown or unsafe dictionary-key segments truncate to their
nearest safe scope, even when the arbitrary key resembles a valid identifier.
The common public detail projection applies this vocabulary to all domain
paths and locations too, including object-schema and relationship failures and
untrusted MCP upstream details. Grammar validation alone is not sufficient for
user-controlled dictionary keys.
All Pydantic body locations, including unknown extra keys in project patches,
use this closed field vocabulary; extra field names are not echoed. Nested
command wrappers keep their request location without replacing the canonical
provenance field path. Secret scanning retains its original lowercase key
normalization (ACL scanning retains casefold), including Unicode controls.
Contract-driven tests assert that every declared REST parameter and MCP
argument keeps its location, including simultaneous invalid filters. Adding a
public boundary field requires extending the closed vocabulary; unknown caller
keys must still truncate. Existing generic fallback behavior remains for
genuinely unknown errors.
Validation acceptance, roles, grants and ownership are unchanged.

One narrowly scoped exception exists for a rejected search page size on
`/api/v1/objects`, `/api/v1/context`, `/api/agent/search`,
`/api/agent/context`, `blockwart.search`, and `blockwart.get_context`. That
single detail keeps all canonical fields above and adds:

- `field`: always the literal `limit`;
- `minimum` and `maximum`: the server-declared allowed range of that resource;
- `received`: the sent value re-derived as a bounded integer, or `null` when it
  is not a plain integer within the published bound.

Nothing else is enriched. Every other rejected value — including a rejected
search term, filter, or cursor on the same request — keeps exactly the
canonical fields and is never echoed, so the global validation contract is
unchanged.

These are the same fields `blockwart.describe_schema` publishes in its
`violation_policy` and in the `rejection_policy` of its `relationships`
contract, so a client contract cannot drift from what the server actually
raises. A relationship rejection that only stored endpoints or the surrounding
edge set can decide is deliberately not a field violation: it stays
`409 conflict` without `details`, so it cannot become a probe for concealed
objects or edges. The rejected input, Pydantic validation context, boundary
validation type, exception text, and internal types are never copied into the
response; an unrecognized violation falls back to the generic `invalid_value`
code with `path` and `rule` set to `null`.

> **Development-only contract migration:** earlier revisions documented a
> `type` field that exposed the unstable internal Pydantic validation type.
> `type` has been removed and replaced by the stable `code`, `path`, and
> `rule` fields above. There is no compatibility alias for `type`; consumers
> that read `type` must switch to `code` (the stable violation type) and
> optionally `path`/`rule`.

Default REST error codes by HTTP status:

- 400: `invalid_request`
- 401: `unauthorized`
- 403: `forbidden`
- 404: `not_found`
- 405: `method_not_allowed`
- 409: `conflict`
- 412: `precondition_failed`
- 413: `payload_too_large`
- 422: `validation_error`
- 428: `precondition_required`
- 500: `internal_error` for unexpected failures
- 503: `service_unavailable` or `db_unavailable` for database failures
- Other HTTP exceptions: `http_error`

Commands can return more specific stable codes instead of these defaults.
For example, see `403 create_credential_reference_required` and the conflicts
listed under [service-bound credential-reference creation](api-v1.md#post-apiv1objectsservice_idcredential-references).

Every UI and API request has one context ID, and every response carries the same ID in
`X-Correlation-ID`. A caller-supplied ID is
accepted only when it contains 1 to 64 ASCII letters, digits, dots, underscores, or
hyphens; otherwise Blockwart generates a UUID. Database diagnostics log only this
correlation ID, not SQL text, parameters, or exception details. Unexpected API
failures use the redacted `internal_error` response and are correlated the same way. UI
security events and object audits reuse the request context instead of generating a second ID.

`/api/health/ready` remains an operational status document with its existing
`ReadinessOut` schema rather than an exception response.

## Corrupt Catalog Records

A catalog row whose `data_json` is invalid JSON, not a JSON object, or violates the
catalog schema is not repaired, deleted, or silently omitted. Catalog and Agent
list/search/detail reads return the row with:

```json
{
  "data": {},
  "record_state": "corrupt",
  "diagnostics": [
    {
      "code": "corrupt_record",
      "object_id": "example-id",
      "message": "Catalog object example-id has invalid data_json"
    }
  ]
}
```

The raw broken value and parser exception are never returned. Schema-invalid catalog
data is empty on the catalog API; the Agent API may retain only its sanitized form so
its existing last-resort secret redaction remains effective. The diagnostic
fallback also covers devices with missing required data and invalid provenance.
Secret-shaped stored labels and summaries are redacted. A damaged record does
not prevent other records from being returned or relax validation on writes.
Valid records use
`record_state: "valid"` and an empty diagnostics list.

## MCP Errors

The MCP wrapper keeps its local `invalid_arguments`, `tool_not_found`, and
`internal_error` contract. When REST API v1 returns a structured error, MCP
copies only its public code, message, and validated correlation ID into the MCP tool
error. For object-write and relationship tools (`blockwart.create_root`,
`blockwart.create_child`, `blockwart.update_object`, `blockwart.preview_object_update`,
`blockwart.rename_object`, `blockwart.preview_object_rename`,
`blockwart.create_attached_device`, `blockwart.create_service_credential_reference`,
`blockwart.create_relationship`, and `blockwart.delete_relationship`) and for forwarded
upstream HTTP 422 validation failures, MCP also forwards sanitized `details` carrying
exactly the canonical fields above (`code`, `location`, `message`, `path`, `rule`).
Arbitrary upstream details, raw inputs, secret values, internal validation context,
and database diagnostics are never forwarded; an upstream detail that does not name a
published violation code is dropped. Read tools keep their
opaque `invalid_arguments` shape without `details`, with two narrow exceptions:
rejected search `limit` on `blockwart.search`/`blockwart.get_context` publishes
only the limit detail above; `blockwart.describe_schema` rejects an invalid or
inapplicable `relation_type` with a `relation_type` detail
(`value_not_allowed` or `field_not_allowed`). Neither exception broadens errors
for other read arguments. MCP sends its validated or
generated ID on every outgoing API request. Legacy or malformed upstream errors remain
the generic `upstream_http_error`.

### Project-record MCP argument diagnostics

`blockwart.save_project_record` also uses the safe field-accurate local argument
contract. For create and replacement calls, the wrapper follows the published
`record.kind` discriminator and nested nullable schemas to report only the
selected variant's violations, not errors from unrelated record kinds.
Locations retain the request prefix (for example `record.body`); canonical paths
are relative to the record (for example `body`). Invalid discriminators name
`record.kind` without reflecting the rejected value. Ambiguous schemas retain a
safe enclosing diagnostic.

A `maxLength` rejection on this tool additionally publishes `rule: "maxLength"`
and `maximum`, taken only from the local published JSON Schema. Thus an overlong
page body reports `code: "value_too_long"`, `location: "record.body"`,
`path: "body"`, `rule: "maxLength"`, `maximum: 4000`. No submitted value, text,
actual length or exception message is included. This is a local record-tool
extension, not a change to arbitrary upstream-detail forwarding or other tools.
Validation, bounds, HTTP requests, ETags, idempotency and authorization are
unchanged. Both accepted 4,000-character and rejected 4,001-character requests
are exercised through the real STDIO MCP response path.

Record diagnostic paths retain typed array indices (for example,
`location: record.criteria.0.description`, `path: criteria[0].description`).
For `blockwart.save_project_record`, undeclared keys are never path segments:
additional-property violations point to the enclosing declared record/object,
even when a submitted key resembles `body.password`, `0`, or a field declared
on another record shape. Other tools retain their existing diagnostics.
