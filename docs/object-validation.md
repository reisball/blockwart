# Catalog Object Validation

Blockwart validates catalog input through one fixed in-code schema registry in
`blockwart.domain.object_schema`. It does not load executable field definitions
from the database, UI settings, seed files, or Markdown.

Timestamp fields in object data and provenance must remain in years 0001–9999
after UTC conversion. Out-of-range offsets cause a field validation error.

## Editing knowledge in the browser

Runbook, Decision and Project editors pair each main date and time with a
UTC offset. Enter `Z` for UTC or a signed offset, for example `+05:45`.
The browser does not reinterpret wall time in the local timezone. On save,
`2028-03-01T00:15:12+05:45` becomes `2028-02-29T18:30:12Z`, the same instant.
Clear the date and time to remove an optional value. Without JavaScript, or
if the native control cannot represent a timestamp exactly, use the complete
timestamp field instead. Use `±HH:MM` (hours 00–23, minutes 00–59). The server
also accepts existing compact offsets such as `+0545`. It rejects `+05:99` rather than
carrying excess minutes into the next hour.

Choose a readable target by label and check its `kind:id` before selecting
**Use reference**. For lists this appends a line without replacing existing
lines. You can also edit those lines directly. An omitted reference control
keeps its existing links; clearing one still requires the normal link and
revision checks. The picker is not a permission grant.

Partial Device and Decision edits keep omitted fields. An empty model or
manufacturer clears that value. A Decision edit that omits documentation
keeps the existing sources. The editor sends `decision_docs_submitted=1`
even after you remove the last source row, so saving an empty table clears
the collection.

## Boundary

`CatalogObjectIn` is the canonical validation entry point used by catalog service
calls, seed import, and Markdown import. Consequently, every write/import path receives the same
object-kind rules before persistence. Stored-record reads use the same rules with one explicit
migration exception: existing Network rows without a category remain readable.
Existing free-form Decision rows without `decision_status` have the same read-only compatibility
boundary; see [Canonical Decision objects](decisions.md). Any update must satisfy the new schema.
Existing free-form Project rows without a canonical category have the same read-only boundary;
see [Canonical Project knowledge](projects.md). Category and status are never inferred, and every
updated Project must satisfy the canonical category-conditioned contract.
Existing free-form Runbook rows have the same read-only boundary; see
[Canonical Runbooks](runbooks.md). Status, risk, approval, commands, provenance,
rollback, and recovery are never inferred, and every updated Runbook must satisfy
the canonical structured contract.

The ETag-bound update preview accepts the same complete `CatalogObjectIn` as
the full update and calls the same read-only update planner. It therefore
normalizes and rejects at the same canonical stage and field path without
writing the normalized result.

The registry covers the existing object kinds:

- `host`
- `system`
- `network`
- `device`
- `service`
- `credential_reference`
- `runbook`
- `decision`
- `project`

Top-level identity, kind, lifecycle, health, and status remain Pydantic model
fields. The registry validates fields below `data`.

## Declarative Fields

Each immutable `FieldSpec` declares a dotted path and one field type. Array
segments use `[]`, for example:

- `network.addresses[].ip`
- `endpoints[].port`
- `access_methods[].credential_references[]`
- `applies_to.systems[]`

Supported types are string/text, strict integer, strict boolean, enum, URL, IP,
port, RFC 3339 timestamp, object, array, string-or-object, and typed reference. Required fields,
fixed literal values, closed enums, whitespace normalization, and string length bounds are also
supported. Validation errors contain the resolved record path, such as
`data.network.addresses[1].ip`.

Device writes require `data.device.category` from
`antenna|sensor|adapter|controller|ups|other`. Optional manufacturer and model values are trimmed,
must remain non-empty, and are limited to 128 characters. Network writes require
`data.network.category` from
`segment|switch|router|access_point|mesh|firewall|gateway|other_device`; optional manufacturer and
model use the same 128-character rule and location is limited to 255 characters.

The Network exception is read-only and transitional. Any write through `CatalogObjectIn`,
including an otherwise unrelated update to a legacy row, fails until the caller provides an
explicit valid category. Blockwart does not infer or backfill one.

### Installed software

`host` and `system` objects may carry an ordered `data.installed_software`
list. Every entry is a closed object with required, non-empty string fields
`name` and `version` plus an optional absolute HTTP(S) `url`:

```json
{
  "installed_software": [
    {
      "name": "Docker Engine",
      "version": "1:27.5.1-1~ubuntu.24.04",
      "url": "https://docs.docker.com/engine/release-notes/27/"
    }
  ]
}
```

Versions are opaque and are stored exactly as supplied. Validation never
interprets, normalizes, sorts, deduplicates, or merges entries, and URL
validation only parses the string locally; it never retrieves the URL. The
field is explicitly forbidden on every other object kind. This inventory is
manual catalog data, not discovery, release monitoring, download, upgrade, or
deployment automation.

The canonical machine projection publishes the URL as `format: uri` together
with the JSON Schema pattern `^[Hh][Tt][Tt][Pp][Ss]?://`. The format retains
the general absolute-URI contract while the pattern exposes the narrower,
case-insensitive HTTP(S)-only scheme rule enforced by runtime validation.

Unknown additional data remains allowed to preserve the current flexible
catalog contract. Tightening unknown-field handling requires a separate
compatibility decision.

Complex conditional rules remain explicit schema-bound postconditions. Current
examples are the installed-software entry closure and required-field rules,
credential-value rejection, and the Runbook lifecycle, approval, change fallback,
ordered-entry identity, and timestamp rules. These executable rules and their
public error contracts are projected into UI, OpenAPI, Agent API, and MCP instead
of being restated by an interface.

Service writes may carry the closed `data.components` document documented in
[Service-local components](service-components.md). Its item/edge shapes, local
references, duplicates, self-reference, bounds, canonical ordering, and cycle
semantics are validated and projected from the same registry. Every other kind
rejects `data.components` explicitly.

Service writes may also carry the closed `data.monitoring` document documented
in [Service monitoring](service-monitoring.md). Once present it requires a
strict boolean `enabled`; the provider is closed and a service interval override
is a strict integer from 60 through 86400. Other object kinds reject the field.
Canonical endpoint `health_url` values are absolute HTTP(S) URLs of at most 512
characters and cannot contain URL credentials. No validation path resolves or
retrieves a URL.

## Secret Policy

Secret rejection is global and runs independently before the object-kind
schema. A schema cannot disable that policy. Registry construction also rejects
field paths whose key would represent a raw secret or credential value.

Credential-reference metadata such as a provider name, a protected storage
path, or a credential reference ID is allowed. Supported providers include
`infisical` (for example, a path `/apps/n8n` and key `API_KEY`). Raw passwords,
tokens, private keys, cookies, sessions, and generic raw/value fields are not.

## Related Validators

The declarative registry owns field/path/type validation. Existing domain
validators remain authoritative for behavior that depends on multiple fields:

- interface normalization and endpoint identity
- canonical placement metadata
- lifecycle/health state resolution
- relationship target existence and graph integrity

This keeps one field-rule registry without duplicating richer domain logic.

## Historical scope of the initial validation slice

The following list describes the original slice, not current API limitations.
Relationship-metadata commands and device-graph endpoints are now supported; see
[REST v1](api-v1.md) and [MCP](mcp.md).

- no schema database tables or migrations
- no editable storage paths or field types
- no schema-driven UI generation
- no API v1 relationship-metadata commands or device-graph endpoints in this slice

UI object create/update forms validate the root JSON shape before applying any
field transformations: only JSON objects are accepted. Arrays, `null`, strings,
numbers and booleans return a controlled 422 form error, without reserving an
idempotency key or writing an object/audit event. Valid object documents retain
the normal schema and authorization checks. Refs #270.
