# API v1

Blockwart's stable machine-readable API lives under `/api/v1`. Every request
requires a service-account bearer token and is object-authorized. Reads and
writes use the same effective object policy as the browser UI and MCP.

An active principal may carry the explicit global `catalog_viewer` role. It is
a distinct policy source with exactly `discover` and `read` over every current
and future catalog object, including disconnected roots. Additive object grants
may supply more permissions only on their own object or canonical subtree. The
role never authorizes object, relationship, comment, or grant mutation; access,
principal, credential, or token administration; or root/child creation.
Platform admin, login, and token possession do not imply the role. Current
database state is evaluated per request, and role changes invalidate
policy-bound cursors.

## Write headers

The reviewed OpenAPI contract marks mandatory headers as required, non-null
strings on each operation. For otherwise valid, authorized requests, omitting
a required `Idempotency-Key` returns `400`; omitting a required `If-Match`
returns `428`. Issuing or rotating a service token requires `If-Match` for
a new operation. Repeating a completed operation with the same idempotency
key and payload can return the receipt without `If-Match` (`200`, no token
disclosure), so the header is conditional in OpenAPI for these two operations.
The two browser-only role and capability changes require `X-CSRF-Token` (missing:
`403`). These are not generic request-body validation errors.
For Project, Decision and Runbook updates and previews, see the additional
[`If-Links-Match` precondition](#put-apiv1objectsobject_id).

## Page contract

List resources use this standard envelope unless noted otherwise:

```json
{
  "items": [],
  "next_cursor": null,
  "total": null,
  "sort": "id",
  "direction": "asc"
}
```

`next_cursor` is an opaque keyset cursor. Clients must send it back unchanged
with the same authenticated principal, effective object policy, resource,
filters, sort field, and direction. A cursor from a different principal,
policy, or query returns `400 invalid_request`; malformed cursors do not
expose their decoded contents. Object lists allow `limit` to change between
requests. Keep `limit` fixed for `/api/v1/activity`, `/api/v1/attention`,
`/api/v1/source-coverage` and `/api/v1/release-updates`: their cursors bind
the page size. To change it, restart without a cursor.

The cursor stores the last stable sort key and a unique tie-breaker. It does
not represent a database snapshot: concurrent inserts or updates before the
cursor are not replayed, while matching rows after the cursor can appear on a
later page. A static result set is enumerated without offsets, duplicates, or
skipped equal-sort rows.

Object, context and Project list cursors fit the 2,048-character input limit
even for 255-character Unicode labels. The complete case-folded sort key and
ID are preserved; clients should not decode or shorten the cursor.

`total` is omitted as `null` by default so enumeration does not require a full
count. Set `include_total=true` when an exact authorized matching count is
needed.

For [`GET /api/v1/activity`](activity-feed.md), an exact total is attempted
within 5000 authorized filtered events plus one probe. Its `total_status` is
`not_requested`, `exact`, or `budget_exhausted`. In the last case `total` is
`null`; narrow the filters or continue paging. This status does not assert
that the authorized total is 5000 or provide an estimate.

## Current principal

### `GET /api/v1/auth/me`

Returns the [authenticated principal's identity](auth-rbac.md#principals-and-credentials)
and revision, not an inventory of permissions.

### `GET /api/v1/auth/me/direct-grants`

Lists only the caller's [direct grants](auth-rbac.md#own-direct-grant-inventory),
not inherited or effective access. Accepts optional `role`, `limit` (1..200,
default 100) and `cursor`; returns `items` and `next_cursor`. Do not send
`principal_id`.

## Agent read projections

`GET /objects`, `GET /context`, and `POST /object-contexts` add an opt-in,
versioned, closed read projection for agent clients. `projection` is one of
`compact`, `context`, or `full`; the closed `fields` mask may only narrow it.
Non-default responses include the resolved version and sections plus one
response-level `capability_sets` table, which items reference by
`capability_set`. Only byte-identical effective permission sets share a key.

`include_recent_comments` controls the bounded comment preview on context and
batch reads. It defaults off for compact/context and on for full; the historical
no-argument full response remains unchanged. `list_comments` remains the full
history. Projections never alter visibility, authorization, concealment,
ordering, cursors, revisions, or ETags. The exact profile and budget contract
is documented in [Agent read projections](agent-read-projections.md).

## MCP contract metadata

### `GET /api/v1/mcp-contract`

Returns the non-secret API build revision plus the explicit MCP contract
version, canonical wrapper-manifest SHA-256 digest, and tool count. It uses
the ordinary authenticated service-account read boundary and returns no
catalog records, token, header, endpoint/configuration, principal, agent, or
host data. Consumers compare build revision, contract version, and digest;
tool count is only evidence. The digest is not a signature or supply-chain
proof. See [MCP server](mcp.md) for local wrapper diagnostics and the scoped
runtime-catalog refresh contract.

## Needs attention

### `GET /api/v1/attention`

Returns the authorized, catalog-wide attention view: one `summary` plus an
opaque-cursor page of `items`, both derived from exactly the same authorized,
filtered set. The request combines signals Blockwart already records. It runs no
probe, opens no source file, performs no network access, and writes no catalog,
audit, comment, coverage, or observation row.

Each item carries a closed `category`, `severity`, `reason_code`,
`signal_state`, a fixed English `description`, an optional `detail_code` from an
existing closed domain vocabulary, an optional evidence timestamp, and one
`target` with the canonical `kind:id` reference plus its detail path. Categories
are `record_integrity`, `monitoring`, `release`, `lifecycle`, `endpoint`, `placement`,
`relationship_integrity`, `provenance`, `runbook`, `knowledge`,
`source_coverage`, `task_deadline`, and `access` (including `access_owner_missing`). Severities are
`critical`, `warning`, and `info`. Item signal states are `current`, `stale`,
and `unknown`; the summary additionally reports `not_applicable` per category.
The full reason vocabulary and its meaning are in [Needs
attention](attention.md).

Overdue project tasks use `task_deadline_overdue` (`warning`, `current`) and a
task-specific target: `scope=project_record`, `ref=project_record:<UUID>`,
`record_id`, direct workspace `detail_path`, and `project_label`. Its
`object_id` and `kind=project` name the containing Project, so `kind=project`
includes these items. Ordinary targets leave the two extra context fields null.
Task completion, archival, deadline and effective-status changes are recomputed
on every query; see [deadline lifecycle rules](attention.md#project-task-deadlines).

Filters are exact `category`, `severity`, `reason_code`, `signal_state`, and
`kind`; `direction` is `asc` or `desc`, and `limit` is 1..100. Ordering is
severity, then the published category order, then the published reason order,
then the target reference. At most one item exists per target and category, so a
single cause is never repeated.

`summary.total`, every severity/category/reason count, the optional `total`, and
the paginated rows describe exactly that filtered set. `summary.signals` is the
one deliberate exception: its `evaluated` value reports how many authorized
inputs the category was judged against before item filters, so
`not_applicable` stays distinguishable from "filtered away".
`summary.coverage_snapshot_state` is `collected` or `not_collected` over the
authorized mapped coverage projection. When no snapshot exists, or none of its
mapped evidence is authorized, the response reports `not_collected` plus one
`coverage_not_collected` item rather than claiming zero coverage problems or
revealing a source-only collection timestamp.

Only objects the caller may read contribute items; discover-only stubs
contribute nothing. Concealing an object removes its own items and changes no
other item, count, signal state, order, cursor, or error. Runbook applicability
and canonical relationship diagnostics are evaluated only after their typed
references and relationship endpoints are projected through READ authorization;
an endpoint outside that resolvable projection becomes the same generic
`relationship_target_unresolved` item whether it exists concealed or is absent.
Only the readable source/endpoint is targeted; diagnostic prose, related
references, target identity, and target existence are never returned or bound
into a cursor. Source-only coverage facts are never included; they stay behind
the platform-admin
`scope=all` boundary of `GET /api/v1/source-coverage`.

Attention is a derived, time-dependent read model with no persisted state.
Its cursor follows the general page contract above and binds the principal,
effective object policy, resource, filters, page size, sort field, direction,
and digest of the authorized filtered projection. A signal correction therefore
invalidates a cursor issued for the older derived state. `generated_at` records
when the page was derived.

## Source coverage

### `GET /api/v1/source-coverage`

Returns the latest sanitized snapshot recorded by the explicit Markdown
collector. The HTTP request reads only the coverage tables and the already
referenced catalog rows: it never opens a workspace file, follows a source URI,
crawls OpenClaw, or writes catalog/snapshot state.

The response contains snapshot metadata, a compact `summary`, and paginated
`items` ordered by `source_uri`, then stable entry ID. Filters are exact
`source`, `classification`, `state`, and `target_kind`; `direction` is `asc` or
`desc`, and `limit` is 1..100. The controlled classifications are
`operational`, `retired`, `historical`, `research`, `migration`, `generated`,
and `ignored`. Coverage states are `mapped_current`, `mapped_stale`,
`unmapped_operational`, `intentionally_unmapped`,
`orphaned_catalog_reference`, `missing_source`, `ambiguous_mapping`,
`duplicate_mapping`, and `source_changed_since_import`.

The default `scope=mapped` first removes every mapping whose object the caller
cannot read, then resolves and counts only the remaining visible mapping set.
Entries without a visible mapped object are absent. A concealed mapping cannot
change an ordinary caller's detail, state, count, response digest, cursor, or
error behavior. `scope=all` additionally includes source-only gaps and missing
targets and therefore requires the existing explicit platform `admin` role;
ordinary callers receive the stable `403 forbidden` envelope. Platform
administration does not bypass object ACLs: existing concealed mappings remain
absent even in this scope, while missing targets can be shown because the
source-only authority supplies the otherwise absent authorization boundary.

`summary.total`, every state/classification count, optional `total`, snapshot
entry/mapping counts, and the paginated rows are derived from exactly the same
authorized, filtered detail set. The returned digest identifies that authorized
projection. Coverage cursors are bound to the principal and effective-policy
fingerprint, normalized filters, scope, ordering, page size, and projection
digest. Unlike the general object page, changing coverage `limit` invalidates a
coverage cursor. A visible snapshot change also invalidates it; a hidden-only
mapping change does not alter an ordinary projection or its cursor.

Coverage records inventory accounting, not full reference storage. Returned
fields are limited to stable identifiers/URIs, controlled decisions and state,
opaque fingerprints, timestamps, target kinds, and authorized mapping IDs. No
source excerpt, arbitrary private file content, credential, or secret value is
part of this contract.

## Objects

### `GET /api/v1/objects`

Returns sanitized catalog summaries. The default order is `id asc`; supported
sort fields are:

- `id`
- `label`
- `kind`
- `relevance`
- `updated_at`

Every order uses the object ID as the final unique tie-breaker; `relevance`
uses the label and then the ID. `direction` is `asc` or `desc`, `limit` is
1..100, and `cursor` continues a previous page. The default sort is unchanged,
so a client that does not ask for `relevance` keeps its historical order.

The list accepts:

- `q`: case-insensitive search over the closed search projection below
- `match`: `normal` (default), `exact_ref`, or `exact_label`
- `operational_only`: exclude non-operational records
- `kind`: exact object kind
- `parent`: exact typed ancestor reference, not only the immediate parent
- `ip`: exact resolved IP
- `port`: exact normalized endpoint or declared port
- `endpoint_type`: exact endpoint capability, case-insensitive
- `protocol`: exact application protocol, case-insensitive
- `exposure`: exact endpoint exposure, case-insensitive
- `status`: compatibility status
- `lifecycle`: `planned`, `active`, or `retired`
- `health`: `unknown`, `healthy`, `degraded`, `down`, or `maintenance`
- `decision_status`: exact canonical Decision lifecycle value
- `applies_to`: exact authorized asset `kind:id` in a Decision's canonical scope
- `runbook_status`: exact canonical Runbook lifecycle value
- `runbook_risk`: exact canonical Runbook risk value
- `project_category`: exact canonical Project category
- `project_status`: exact canonical Project lifecycle value
- `related_object`: exact authorized `kind:id` in a Project or Runbook's typed relationships
- `source_type`: `unknown`, `manual`, `import`, or `discovery`
- `stale`: exact computed freshness state

Objects with `read` use the full summary. Objects with only `discover` use a
strict stub containing identity, display label, released placement, and the
caller's capabilities. Detail-field filters exclude stubs rather than probing
their hidden values; text search on stubs uses only their ID, canonical
reference, and label.
Decision reference projections omit concealed targets, and `applies_to` returns
no match when its target is not discoverable.
Project reference projections follow the same rule. Project filters exclude discover-only stubs;
a concealed or missing relationship target yields the same empty result.
Runbook references and status/risk/relationship filters use that identical rule;
steps, commands, verification, sources, credential references, and relationships
are absent from discover-only stubs.
Objects without `discover` are absent.

For legacy Projects, Decisions and Runbooks, an unsupported stored category,
status or risk is null or omitted in the corresponding typed field, including
the Project overview. Other supported fields remain usable. The authorized
detail document retains the original value for repair; writes still require
the canonical vocabulary.

### Search projection, matching, and relevance

`q` is compared against a closed, server-defined projection, never against the
serialized catalog document or the provenance header. Both the term and the
compared value use one normalization: Unicode NFKC, whitespace runs collapsed
to a single space, trimmed, and case-folded.

With `match=exact_ref`, object and context lists resolve the normalized ID
or `kind:id` against visible identities first. They load documents and links
only for matching objects and their relevant neighborhood, and observations
only for readable matching services. Structured filters and cursor binding
still apply, even when there are no matches.

The `relevance` order publishes this fixed precedence, best first:

1. exact canonical `kind:id` reference or exact ID;
2. exact normalized label;
3. the term inside the ID or the label;
4. a structured domain field: hostnames, network addresses, endpoint host,
   URL, capability and decimal port numbers (both `endpoints[].port` and
   `ports[].port`), plus Decision `decision`, Runbook `purpose`, and
   Project `current_summary` and `objective`;
5. the top-level summary;
6. another explicitly allowlisted bounded field: `network.location`,
   `network.manufacturer`, `network.model`, `installed_software[].name`,
   `platform`, hardware and device manufacturer/model,
   `owner`, asset `purpose` and `labels[]` (operator tags), Decision
   `context`, `rationale`, `consequences`, and
   `alternatives`, Runbook `in_scope`, `out_of_scope`, `approval_requirement`,
   and step titles, and Project `next_actions`, `open_questions`, `blockers`,
   `in_scope`, and `out_of_scope`.

Equal ranks are ordered by label and then by ID, so repeated identical queries
return identical pages. A query without `q` gives every object the same rank
and therefore keeps that stable label/ID order.

The browser catalog (`/?q=...&kind=host`, for example) uses this same
normal-mode predicate for its visible kinds. Multiple words form **one**
normalized substring in **one** field: `Büro Lindenhalle` can match a
location, but words from a location and a summary are not joined.
Discover-only entries match identity, never details. A blank query leaves
only the selected filters. Use the kind filter, not a kind name as free text.
The filtered browser table lists hits in browse order, without grouping or
relevance pagination. The unfiltered table groups assets. In `view=topology`,
visible ancestors or children may provide context without counting as extra
hits. Navigation totals describe the visible catalog, not the result.

Previously the browser also matched arbitrary serialized keys, data and
provenance, but missed escaped characters. The shared search retains numeric
ports, platform and model fields, asset purpose and the UI's `labels[]`.
Use the structured `port` filter for an exact port rather than a substring. Generic `tags` extensions, port notes, nested
access-method purposes, JSON keys and import bookkeeping are not search
fields. A secondary match does not make that field a snippet.

Everything else is deliberately unsearchable: the serialized `data` document,
the canonical provenance header (including `source_ref` and `managed_by`),
imported `sources`, `docs`, and `source_references` entries, `schema_version`,
credential references, command bodies, component and monitoring documents, and
any other unlisted path. Generic migration or import boilerplate therefore
cannot match a term or outrank a useful record.

`match=exact_ref` matches only the exact canonical `kind:id` reference or the
exact ID. `match=exact_label` matches only the exactly normalized label. Both
exact modes evaluate the identity fields a discover-only stub already
publishes, so they neither widen nor narrow concealment.

`operational_only=true` removes records whose canonical status is `inactive` or
`deleted`, whose canonical asset lifecycle is `retired`, or whose canonical
knowledge status is retired: Runbook `retired`, `superseded`, or `deprecated`,
Decision `superseded` or `deprecated`, and Project `archived`. It reads
detail-only state and therefore excludes discover-only stubs, exactly like the
other detail filters. The default is unchanged: without the flag every
authorized record stays visible.

Ranking, filtering, counting, ordering, cursor creation, and cursor validation
happen only over the authorized result set, so a concealed object can change
neither a position, a count, nor a cursor. Cursors bind the principal and
effective policy, the normalized term, the match mode, `operational_only`,
every structured filter, the resource, the sort field, and the direction; a
cursor from a different query returns `400 invalid_request`.

Every readable detail summary — and therefore every context that extends one —
also carries `search_snippet`: one bounded,
whitespace-collapsed line of at most 240 characters (with a truncation marker
when it is shortened). It is the top-level summary, or — when the object has
none — exactly the authorized canonical knowledge field of the kind: Runbook
`purpose`, Decision `decision`, or Project `current_summary`. No other data
path, full document, imported body, concealed field, secret-shaped value, or
diagnostic becomes a snippet, and a discover-only stub never carries one.

The resolver loads one bounded catalog/relationship snapshot, applies the
principal's effective policy first, and then evaluates search and structured
filters without per-object queries. Detail values are never used to prefilter
discover-only or hidden rows.

### `GET /api/v1/objects/{object_id}`

Returns one authorized Agent context: canonical identity and state, resolved
parent path, children, IPs, hostnames and endpoints, direct relationships,
dependency directions, source references, credential-reference IDs, and safe
record-integrity diagnostics. Every object also includes the canonical
provenance header and computed `is_stale` value described in `provenance.md`.
Credential values are never resolved. A discover-only object returns the same
strict stub as list/context reads. An object without `discover` returns
`404 not_found`, indistinguishable from an absent ID.

Full object reads include the monotone `revision` field, a strong `etag` body
field, and the byte-identical `ETag: "rev-N"` response header plus the five
newest authorized entries in `recent_comments`. Each entry contains exact
source text and `markdown` or `plain_text` format; the API never returns stored
rendered HTML. Discover-only stubs expose neither `revision`, body `etag`, HTTP
`ETag`, nor comments. Concealed objects remain indistinguishable from absent
IDs. Clients pass the returned body `etag` unchanged as `If-Match` on
conditional object, relationship, and access-control mutations; comment
appends and child creation use their separate contracts.

Full reads of Projects, Decisions and Runbooks also include `links_tag` for
the visible declared links. Keep it with the same read's `etag`: pass it
unchanged as `If-Links-Match` (MCP: `if_links_match`) on both update preview
and [PUT](#put-apiv1objectsobject_id), not in the object document.

Full asset details include `manual_health`, the stored health used with
`lifecycle` to derive `status`. Use it when preparing a replacement. A monitoring
observation can change the effective `health` without changing `manual_health`,
`status`, or the object revision.

A readable service includes the provider-neutral `monitoring` projection. It
contains the effective configuration and resolved target (or stable
configuration diagnostic), selected provider, interval/default marker,
effective and last observed states, freshness, HTTP status, latency, stable
redacted error code, last check, last success, next due time, and effective
health. The top-level `health` value uses that effective result for an enabled
service; manual `maintenance` always wins. Pending/stale observations publish
effective `unknown` while retaining the last observed state. Discover-only
stubs and concealed objects expose none of these fields, counts, or timestamps.
For a malformed present monitoring document, the authorized projection reports
`invalid_monitoring_config` with null provider, interval, and target rather than
applying configuration defaults or exposing the rejected value.
The same projection is used by context pages and known-ID batches. See
[Service monitoring](service-monitoring.md).

A readable, explicitly configured Service also includes the separate
`release_monitoring` projection. It is derived only from explicit
`data.release_monitoring` configuration, the
manually curated `data.service_information.running_version`, and the matching
target-bound release observation. It never reads `installed_software`, never
changes effective health, and is absent from discover-only stubs.

### `GET /api/v1/release-updates`

Returns only fully readable Services with release monitoring enabled. The
optional exact `status` filter accepts `current`, `update_available`, `unknown`,
or `error`; paging, opaque cursors, direction, and optional authorized total use
the [standard page contract](#page-contract). Keep `limit` unchanged when
following a cursor. Authorization is applied before status evaluation, counts,
ordering, and cursor creation, so concealed and discover-only Services cannot
affect any returned metadata.

Each item contains the Service identity and the same closed
`release_monitoring` projection used by object detail/context reads: running and
observed versions, canonical repository and release links, status, freshness,
last check/success, next due time, and a controlled error code. Release notes
and arbitrary upstream text are never part of the response.

### `POST /api/v1/objects/{object_id}/release-check`

Requires effective `write` on the fully discoverable Service. Missing and
concealed IDs are indistinguishable. The command invokes the same bounded,
leased application path as the scheduler; the deployment master switch must be
enabled, and the per-Service cooldown plus multi-process lease can return a
stable `skipped` outcome without network access. A check never mutates the
catalog object, revision, business `updated_at`, running version, software, or
object audit timeline. See [Public GitHub release
monitoring](release-monitoring.md).

## Commands

### `GET|POST /api/v1/objects/{object_id}/comments`

`GET` requires `read` and returns the newest-first comment timeline using the
standard opaque cursor envelope, fixed `sort=created_at`, and
`direction=desc`. `limit` is 1..100. Discover-only and missing objects both
return `404`.

`POST` requires `write`, an `Idempotency-Key`, and JSON `{"body":"..."}`.
The exact 1..4000-character Markdown source is secret-scanned before storage.
A new append returns `201`, a `Location` for the matching UI timeline anchor,
the new object `ETag`, and its immutable comment; an exact replay returns `200`
with `replayed=true`. No `If-Match` is
used, so concurrent independent appends do not overwrite each other. The
object revision advances atomically while business `updated_at` stays
unchanged. API-origin comments require an authenticated `api`-audience token;
clients cannot select or spoof the origin.

Comments have no update or delete endpoint. A successful new append records
one minimal `comment_create` audit event without the comment body; replays and
failures record no object audit. The complete storage, Markdown, UI, MCP, and
migration contract is in `object-comments.md`.

### Project workspace resources

[`GET /api/v1/workspace/search`](project-workspace.md#cross-project-workspace-search)
requires a nonblank `q` (1..200 characters). It searches current items, pages
and chronology across readable Projects. Narrow by `project_id` or
`kind=item|page|chronology`, and page with `limit` and `cursor`.

`GET /api/v1/projects` returns only detail-authorized Projects with canonical
`project_status`, `category`, `current_summary`, first `next_action`, and the
latest authorized professional chronology entry. It supports exact
`project_status` and `project_category` filters, `id`, `label`, or
`last_activity` sorting, standard direction/limit/cursor parameters, and the
normal optional total. Authorization precedes filtering, chronology lookup,
counting, ordering, and cursor creation, so stubs and concealed Projects leak
none of those derived values.

Use [compact triage](projects.md#compact-project-triage) for the next action
and activity timestamp instead of summary, instructions and chronology body.
Optional `max_result_bytes` (512–262144) bounds complete pages in either
projection. Follow every cursor; on 413 retry the same cursor with a larger
budget or `projection=compact`.

`GET|POST /api/v1/projects/{object_id}/chronology` reads or appends the curated
Project chronology. The kind is exactly `intent`, `implementation`, `result`,
`decision`, `milestone`, `blocker`, or `note`. Append uses the same trusted
channel, secret rejection, immutable attribution, Markdown source, atomic
revision bump, minimal audit, and `Idempotency-Key` behavior as object
comments. Existing untyped Project comments project as `note`; canonical
Project fields are never changed from chronology text.

Chronology appends and `POST /api/v1/projects/{object_id}/workspace/{kind}`
record creation return `201` initially and `200` with `replayed=true` on an
exact retry. Reuse the same body, idempotency key and, for workspace records,
the original `If-Match`. Both statuses use the same command response model
for that operation. Object creation (including roots) still returns `201`
on replay.

### Full object documents

All creation, update preview and replacement requests using `CatalogObjectIn`
limit `id` to 128 characters and `label` to 255 characters, not bytes.
Longer values return `422 validation_error` with `value_too_long` and the
field location before preview or persistence.

The OpenAPI `x-blockwart-object-schema` extension and MCP
`blockwart.describe_schema` share the same `secret_policy`. At every depth
below `data`, including array entries, all kinds reject `forbidden_key_names`,
`forbidden_access_control_key_names` and raw secret values. Projection version
12 identifies the kinds with additional `forbidden_value_key_names` restrictions
in `forbidden_value_key_kinds` (credential references and runbooks). For
example, a custom metadata key named `value` is not globally reserved.

### `POST /api/v1/objects/{parent_id}/children`

Requires `create_child` on the parent and an `Idempotency-Key` header containing
16..128 visible ASCII characters. The validated child, canonical `hosts`
placement edge, and a direct self-scoped owner grant for the creating principal
are committed atomically. The response is `201`, includes `Location` and
`ETag`, and contains the created object.

Keys are SHA-256 hashed at rest and bound globally per principal to the exact
operation context and canonical request payload. Repeating the same request
within `BLOCKWART_IDEMPOTENCY_TTL_SECONDS` (default 24 hours) creates no second
object or audit event. Replay requires current readability of the same created
object instance; its object fields, capabilities and ETag are projected from
current state, not the stored historical representation. Concealed, missing or
replaced results fail closed. Original operation metadata remains unchanged.
Reusing a key for another parent,
operation, or payload returns `409 conflict`. Expired records may be replaced.

### `POST /api/v1/objects/{parent_id}/attached-devices`

Requires `create_child` on the existing host, system, device or
[network device](domain-model.md#device-and-network-links) and an
`Idempotency-Key` header (16..128 visible ASCII characters), not `If-Match`.
Send a complete `device` object (`CatalogObjectIn` with `kind=device`) and
optional [`attached_to` metadata](relationship-integrity.md#enforcement):

```json
{
  "device": {
    "id": "sensor-01",
    "kind": "device",
    "label": "Sensor 01",
    "lifecycle": "active",
    "health": "healthy",
    "data": {
      "schema_version": 1,
      "device": {"category": "sensor", "manufacturer": "acme", "model": "x1"}
    }
  },
  "metadata": {"source_interface": "eth0", "link_kind": "ethernet", "primary": true}
}
```

The command creates the device, a direct Owner/self grant for the caller and
an `attached_to` edge **from the device to the parent** atomically. It advances
the parent's revision without creating a `hosts` placement. The `201` response
includes the device's `Location` and `ETag` headers and `catalog_object`,
`etag`, `changed` and `replayed` in the body. The
[child creation replay rules](#post-apiv1objectsparent_idchildren) apply to
the parent, device and metadata together.

### `POST /api/v1/roots`

Creates one disconnected top-level catalog root without a placement parent.
Requires an `Idempotency-Key` header containing 16..128 visible ASCII characters
and an active principal whose catalog role covers the requested `kind`: an active
catalog owner may create every kind, while the independent
`project_creator = true` capability (or the legacy exclusive role) may create
`kind = project` and nothing else. Platform-admin alone is not sufficient,
and a denial for a kind the role does not cover is the same `403` as a denial for
no catalog role at all. API writes require an `api`-audience service token,
matching the trusted-channel rule of the shared `create_root` command. The
validated root and exactly one direct self-scoped owner grant for the creating
principal are committed atomically, for a project creator exactly as for a
catalog owner. The response is `201`, includes `Location` and `ETag`,
and contains the created object; the idempotent replay, duplicate-ID conflict,
and changed-payload `409 conflict` semantics match child creation.

### `POST /api/v1/objects/{service_id}/credential-references`

Creates one new `credential_reference` metadata object and links it to exactly
one access method of the service in the path. This is the service-bound
creation path: it is neither placement-child creation (`/children`, which never
accepts a credential reference) nor disconnected-root creation (`/roots`, which
requires a catalog authority covering the kind). See
[Service-bound credential-reference creation](auth-rbac.md#service-bound-credential-reference-creation)
for the delegation path and the owner-mediated workaround.

Requires the dedicated `create_credential_reference` permission on that exact
service: the narrow `credential_reference_creator` grant role, `owner`, or
`catalog_owner`. Neither `create_child`, `write`, nor a root-creation authority
is required or sufficient, so the reported `creator/self` delegation and an
`editor` grant are both refused. Missing and concealed services return the
usual `404`; a principal that can discover the service but lacks the
capability receives `403` with the stable code
`create_credential_reference_required`, and the denial is recorded as a
redacted security event.

The request requires the service's current strong `If-Match` ETag and an
`Idempotency-Key` of 16..128 visible ASCII characters. The body is the closed
document:

```json
{
  "access_method_index": 0,
  "credential_reference": {
    "id": "billing-api-operator",
    "kind": "credential_reference",
    "label": "Billing API operator credential",
    "data": {
      "schema_version": 1,
      "provider": "infisical",
      "reference": {"path": "/apps/billing", "key": "API_KEY"},
      "used_by": {"services": ["service:billing-api"]}
    }
  }
}
```

`access_method_index` is the zero-based position of the target entry in
`data.access_methods` of the service revision named by `If-Match`, exactly as
the read that supplied the ETag returned it; stored access methods need no
stable `id` to be addressable. `credential_reference` is the canonical object
write contract with `kind` pinned to `credential_reference`, so the shared
schema, normalization, typed-reference, ACL-shaped-key, secret-shaped-value,
and credential-reference raw-value rules apply unchanged. Every typed reference
inside its data must name an object the caller can read; concealed, missing,
and kind-mismatched targets share one `404`. No other field of the service can
be expressed in the body.

The response is `201` with a closed `V1ServiceCredentialReferenceOut` document:
the created `credential_reference` object with its Owner capabilities and its
own `etag`, `service_id`, the resulting `service_revision` and `service_etag`,
`access_method_index`, the canonical `link_path`
(`data.access_methods[<index>].credential_references`), the explicit
`owner_grant` (`principal_id` of the caller, `role = owner`, `scope = self`),
`changed`, and `replayed`. The `ETag` and `Location` headers name the created
reference.

The reference, the caller's single direct Owner/self grant, the link, the two
audit events (`create_service_credential_reference` on the reference and
`credential_reference_link` on the service), and the idempotency result commit
atomically. The new reference has no placement parent and no relationship. The
service revision advances exactly once, and its data document differs only by
the one appended typed reference; every other field, access method, reference
list, relationship, and grant is unchanged. The command stores metadata only
and grants no secret-store or target-system access.

| Condition | Result |
|---|---|
| Missing `Idempotency-Key` | `400` |
| Concealed or missing service | `404 not_found` |
| Discoverable service without the capability | `403 create_credential_reference_required` |
| Missing `If-Match` | `428 precondition_required` |
| Malformed, weak, or stale `If-Match`; another writer won the same base revision | `412 precondition_failed` |
| Path object is not a service | `409 credential_reference_requires_service` |
| `access_method_index` names no entry | `409 access_method_not_found` |
| ID already names an object or is held by a stored typed reference or relationship | `409 credential_reference_id_unavailable` |
| Stored service no longer satisfies its canonical contract | `409 service_record_invalid` |
| Same key reused for another service, index, ETag, or object | `409 conflict` |
| Rejected body, including secret-shaped values or another `kind` | `422 validation_error` |

Repeating the same request with the same key within the idempotency TTL returns
`replayed = true` and creates or links nothing further, even after the service
revision moves on. The created reference must still be the same readable object
instance; its representation, capabilities and ETag reflect current authorized
state. Link-operation metadata, including `service_etag`, remains the original
operation's result, so read the service again before a later ETag-bound write. A new
key for an already created reference ID is `409 credential_reference_id_unavailable`.

### `PUT /api/v1/objects/{object_id}`

Requires `write` on that exact object (or the separately delegated
credential-reference content-update capability described below) and `If-Match`
with the current strong ETag. All mutable business fields use the existing shared schema, secret,
reference, type, lifecycle, and placement validation. ACLs and delete authority
are not part of the payload. Missing `If-Match` returns
`428 precondition_required`; a stale or malformed value returns
`412 precondition_failed`.

**Confirm visible links.** For a Project, Decision or Runbook, send the full
read's `links_tag` as `If-Links-Match` (MCP: `if_links_match`) alongside
`If-Match`. This is required to remove or replace visible declared links;
simply preserving or adding valid links does not require the extra header.
Removing or replacing a visible link without the tag, or supplying a stale
tag on any such object update, returns `412 precondition_failed` even with a
current ETag: target visibility can change independently of the object.
Reload, reconcile the edit against the current visible links and preview
again. Do not retry the old body with fresh conditions.

Also send both conditions when correcting [invalid reference text](security.md)
or [replacing unreadable catalog data](security.md#repairing-unreadable-catalog-data)
on these three kinds.

**PUT is replacement, not PATCH.** Build the complete writable
`CatalogObjectIn` document from a fresh full read: preserve the intended `id`,
`kind`, label/status, summary, complete `data`, provenance and canonical
lifecycle/health. Omitted fields can take defaults or clear stored content;
omitted asset lifecycle/health have the specific preservation rules in the
[domain model](domain-model.md). Never send a compact/context response wholesale:
read-only capabilities, relationships and diagnostics are not write fields.
The [documentation edit rules](provenance.md#which-edits-invalidate-verification)
also apply to previews: a material edit clears the previous verification time
even if the client echoes it, and manual edits set `manual_override`.
For a label-only change prefer the narrow [rename command](#post-apiv1objectsobject_idrename).

**Read and write health differ.** For assets, copy `manual_health` from the
full read into the writable `health` field, not the effective read `health`.
Sending `health` explicitly sets the manual value, even when it matches an
observation. To start maintenance deliberately, set `health` to `maintenance`.

Construction example (pseudocode, not an additional API):

```python
writable = {key: full_read[key] for key in (
    "id", "kind", "label", "status", "summary", "data", "lifecycle",
) if key in full_read}
writable["provenance"] = {
    k: v for k, v in full_read["provenance"].items() if k != "is_stale"
}
if full_read.get("lifecycle") is not None:
    writable["health"] = full_read["manual_health"]
writable["summary"] = "Reviewed operational summary."
headers = {"If-Match": full_read["etag"]}
if "links_tag" in full_read:
    headers["If-Links-Match"] = full_read["links_tag"]
```

POST `writable` to `/api/v1/objects/{object_id}/update-preview` with these
conditional headers. For this summary edit, verify the diff does not change
`/health` or `/status`, then PUT the same document with the same conditions
(MCP: `if_match` and, when present, `if_links_match`).

Host and system payloads may include the ordered manual
`data.installed_software` list documented in `object-validation.md`. REST uses
the same canonical registry as MCP and the UI; the generated OpenAPI document
publishes that registry once in its top-level `x-blockwart-object-schema`
extension. Rejected kinds, list/entry types, required fields, extra entry
fields, and URL formats use the standard field-accurate validation details.
The URL field combines `format: uri` with a JSON Schema `pattern` restricted to
case-insensitive `http://` and `https://` prefixes.

Service payloads may include the bounded canonical `data.components` document.
It is written only through this parent-object command and returned only in full
readable parent detail/context; see [Service-local components](service-components.md).

Service payloads may also include the closed canonical `data.monitoring`
document. It is written through this same command and therefore uses `write`,
`If-Match`, schema/secret validation, audit, and rollback without a monitoring
bypass endpoint. An absent document is disabled. See
[Service monitoring](service-monitoring.md).

Service payloads may additionally include the closed canonical
`data.release_monitoring` document. It is written through the ordinary
conditional object update and therefore inherits `write`, `If-Match`,
schema/secret validation, audit, and rollback. Merely storing a free-form
`sources` entry never enables a network request. See [Public GitHub release
monitoring](release-monitoring.md).

### Credential-reference content permissions

For existing `credential_reference` objects the whole `data.reference` subtree
(locator name, path, key and item hint) is protected content. Provider, scope,
usage associations and handling rules remain metadata. Detail and batch reads,
search projections, mutation responses and audit history omit protected values
unless the actor has `read_reference_content`. Related service/system access
never grants reference-content access.

`write` authorizes metadata changes only. Replacing `data.reference` requires
`write_reference_content`; it does **not** imply content reading. A content-only
writer may use this same PUT with every metadata field (including provenance)
unchanged. The response still omits content without content-read authority.
Omitting `data.reference` preserves it, including during metadata-only PUTs;
explicit `{}` replaces it with an empty locator. This is the field-specific
exception to replacement semantics. An actor without content write may echo
unchanged content only if it can read that content; otherwise omit it.

The additive grant roles `reference_content_reader` and
`reference_content_editor` carry metadata discover/read plus content read or
content write respectively. They require a `credential_reference` target and
`self` scope. Combine them with ordinary roles when both sets of permissions
are needed. Object Owner and Global Catalog Owner retain full control; existing
Viewer, Editor and Global Catalog Reader grants do not gain content access.
See [the permission matrix and migration policy](auth-rbac.md).
For optional safe value actions via `POST /api/v1/objects/{id}/safe`, see
[Credential safe](credential-safe.md).

Update previews enforce these same gates and redact both protected values and
protected digest material for actors without content read. An explicit blind
replacement is always a revision-advancing write, including an equal value;
its preview emits one fixed opaque replacement, independent of hidden equality,
existence, or shape. The replacement intent is persisted so history/activity
also expose one fixed opaque change, never equality or leaf counts. Explicit
blind typed-reference proposals require target readability independently of
hidden old values; preservation exemptions apply only at unchanged locations.
Omission preserves content and normal no-op semantics.
Access inspection
publishes the effective capabilities; role-aware grant previews accept `role`
and publish the proposed permissions.

### Service version only

[Read, preview, apply and verify a Service version](service-version-update.md)
without transferring unrelated data. Use `GET` on
`/api/v1/objects/{object_id}/service-version`, then `POST` to
`/api/v1/objects/{object_id}/service-version-preview` and
`/api/v1/objects/{object_id}/service-version` with the same strong `If-Match`
and only `{"running_version":"1.0.0"}` (or explicit null to clear).
Full replacement below is unchanged.

### `POST /api/v1/objects/{object_id}/update-preview`

Previews exactly the safe full-object `PUT` above without applying it. The path
ID, complete `CatalogObjectIn` JSON body, and current strong `If-Match` are the
same inputs. Effective `write` on that exact object is required for metadata
changes; `write_reference_content` independently permits content-only changes.
Missing and concealed path IDs remain the same `404`; discover-only and
read-only principals receive `403` without a preview. Missing `If-Match` is
`428 precondition_required`, while a malformed, weak, or stale value is
`412 precondition_failed` with the same safe envelope as `PUT`.

For Projects, Decisions and Runbooks, also pass `links_tag` as `If-Links-Match`
(MCP: `if_links_match`). The [same link checks as PUT](#put-apiv1objectsobject_id)
apply: removing or replacing visible links without the current tag returns
`412`. Reload and reconcile before previewing again.

The response is a closed `V1ObjectUpdatePreviewOut` document:

- `preview_contract_version`: currently the literal `"1"`;
- `object_id` and `object_kind`;
- `changed`, calculated from the same normalized persisted target as `PUT`;
- `base_revision`/`base_etag` and
  `expected_result_revision`/`expected_result_etag` (unchanged for a canonical
  no-op, otherwise exactly one revision later);
- `diff`: at most 200 entries ordered by the canonical source RFC 6901 JSON
  Pointer, each with bounded `path`, `path_state`, an
  `added|removed|changed` operation, and closed `before`/`after` values;
- `diff_truncated`, plus `diff_digest`, a domain-separated SHA-256 identity of
  the complete safe semantic diff even when entries or values are abbreviated;
  and
- `preview_digest`, a versioned, domain-separated SHA-256 identity over the
  complete published safe preview contract other than itself.

Each diff side has exactly `state`, `type`, and `text`. State is
`absent|value|redacted|truncated`; type is
`absent|null|boolean|integer|number|string|array|object`. Strings use their
exact normalized text and other values use canonical JSON, capped at 120
characters. `text` is null for absent and redacted values. Canonical values are
compared before this lossy rendering, so an unchanged concealed value remains a
no-op while a material change still emits a redacted diff entry, except for
explicit blind reference replacements described above. Comparisons distinguish
`1`, `1.0`, and `true` even inside nested objects and arrays. Preview and audit
report the changed field; arrays are compared as a whole. Stored
secret-shaped values and typed identities the caller cannot read collapse
before digest calculation. A distinct caller-supplied proposed concealed value
binds the semantic diff digest without appearing in the response, so proposals
cannot collide and the digest cannot reveal a stored protected identity. The
response never includes the current or proposed object document.

An exact pointer is published with `path_state=exact`. A pointer longer than
512 characters is replaced by one fixed `/@sha256:<hex>` pointer with
`path_state=hashed`; the complete safe-diff digest still binds the unabridged
source pointer. This bounds extension keys without making two nested shapes
ambiguous.

Planning runs the same authorization, ETag, canonical normalization/no-op,
schema, secret, ACL-shaped-key, typed-reference, relationship, lifecycle,
health, placement, monitoring, component, provenance, and kind/domain checks
as the real update. For the all-data concealment gate, a byte-identical typed
reference already present in stored canonical data is not re-authorized during
an unrelated edit; every newly introduced or changed reference is still
checked with indistinguishable concealed, missing, and kind-mismatched failure.
Declared knowledge-reference rules and create paths are unchanged. The real
`PUT` plans again in its own transaction. A write after preview therefore makes
the old ETag stale in the ordinary way; preview creates no lock, reservation,
or later-apply guarantee.

An authenticated preview issues reads only. It does not flush, reserve an ID,
advance a sequence, create a savepoint, update the service token's
`last_used_at`, or write object, revision, timestamp, audit, security, comment,
grant, idempotency, relationship, monitoring, or source-coverage state.
Invalid credentials retain the normal authentication failure throttling and
security evidence and never reach preview planning.

### `POST /api/v1/objects/{object_id}/rename`

Changes only the common top-level `label` of one object. It is available for
every nameable kind: `host`, `system`, `network`, `device`, `service`,
`credential_reference`, `runbook`, `decision`, and `project`.

The request body is the closed document `{"new_label": "..."}` and nothing
else, so a caller never reconstructs a complete object document to change a
display name. The object is named by the path and the base revision by the
current strong `If-Match` ETag.

Requires the dedicated `rename` permission on that exact object; general
`write` is not a substitute, and `rename` alone permits no other mutation.
Missing and concealed path IDs return the usual `404`. A principal that can
discover the object but holds no `rename` receives `403`. Missing `If-Match` is
`428 precondition_required`, and a malformed, weak, or stale value is
`412 precondition_failed`. A proposed label rejected by the kind's existing
validation — including the shared secret-shaped value rule — is
`422 validation_error`; no new global label uniqueness rule is introduced.

The response is a closed `V1ObjectRenameOut` document with `object_id`,
`object_kind`, `old_label`, `new_label`, `revision`, `etag`, and `changed`. It
is deliberately not an object document.

The operation changes the common top-level `label` and only that. For `host`
and `system`, the human UI derives its displayed primary name from
`data.network.hostnames[0]` instead, so renaming those kinds changes the stored
label without changing that derived display name; use the full-object update to
change a hostname.

Renaming to the current label is a deterministic no-op: it verifies the claimed
revision under the same lock the shared upsert uses, reports `changed = false`,
does not advance the revision, and writes no audit event. Two callers holding
the same base ETag cannot both rename: the second receives
`412 precondition_failed`.

A successful rename writes exactly one `label` column plus the optimistic
concurrency columns, so object ID, kind, references, relationships, placement,
status, lifecycle, health, summary, kind-specific data, provenance, and grants
are unchanged. It emits one `object_renamed` audit event carrying the object,
kind, old and new label, actor, channel, request ID, and resulting revision.

### `POST /api/v1/objects/{object_id}/rename-preview`

Previews exactly the rename above without applying it, from the same path ID,
body, and `If-Match`. Effective `rename` on that exact object is still
required, and the shared plan applies the same label validation.

The response is a closed `V1ObjectRenamePreviewOut` document with the same
fields, bounds, digests, and value/pointer contract as
`POST /api/v1/objects/{object_id}/update-preview`. Because the proposal is the
stored record with only `label` replaced, a changed preview publishes exactly
one `/label` diff entry, which is at once the exact rename diff and the
evidence that no other path changes. A no-op preview publishes an empty diff
and equal base and expected result revisions.

Like the update preview, an authenticated rename preview issues reads only and
creates no lock, reservation, or later-apply guarantee: a write in between
makes the old ETag stale in the ordinary way.

### `DELETE /api/v1/objects/{object_id}`

Requires the separate `delete` permission plus current `If-Match`. Referenced
objects remain protected by the shared relationship and typed-reference
integrity checks. Direct grants are removed only in the same successful delete
transaction.

### Atomic relationship batches

Use `POST /api/v1/relationship-batch` or `blockwart.relationship_batch` when a
partial topology would be misleading. This edits documentation, not the network.
For example, with three existing objects:

```json
{
  "action": "preview",
  "operations": [
    {"object_id":"node","from_ref":"host:node","relation_type":"member_of",
     "to_ref":"network:lan","metadata":{"memberships":[{"interface":"eth0","kind":"segment"}]}},
    {"object_id":"node","from_ref":"host:node","relation_type":"routes_via",
     "to_ref":"service:router","metadata":{"routes":[{"destination":"192.0.2.51/32"}]}}
  ]
}
```

1. Check every ordered `outcomes` entry (canonical operation, `add`, `replace`
   or `noop`, previous metadata, and whether placement clears an unassigned
   marker). Review the `revisions` map of object IDs to strong `before` and
   predicted `after` ETags. An incomplete preview is not an approval.
2. Send the **same ordered operations** with `"action":"apply"` and the
   returned `preview_digest`. This single precondition covers the actor, canonical
   plan and **every endpoint instance and revision**, not just the writer.
   No reservation: the server locks and rechecks authorization against the
   original graph and recomputes the plan under lock. A mismatch fails with
   412. Each changed endpoint advances once; `after` is then its final ETag.
3. On timeout, **do not silently refresh the digest**. Read back the source
   relationships, compare metadata and ETags, and check its audit details for
   `batch_digest` and zero-based `operation_index` (one event per changed
   edge on its edit target). In this example check the network path for
   `192.0.2.51` and adjacent `192.0.2.52`; only the former matches this /32.
   A successful change makes its old digest stale. A fresh preview of the same
   desired state should show only no-ops, which write no revisions or audit
   events. If it differs, review the new proposal before deciding.

All single-edit rules below apply, including placement and responsibility
authority. Both endpoints must also be readable because the preview includes
prior metadata and both revisions. Only existing objects; no grant changes,
deletes or implied removal of omitted edges. Metadata replaces the complete
value for a triplet. Duplicate triplets are invalid. The final graph must be
valid as a whole; any failure rolls back the entire set.

Limits: 1–32 operations, 32,768 bytes per HTTP body (including the MCP
forwarded request; 413), 20,000 bytes per complete success result measured
as compact ASCII-escaped JSON before returning or applying (409 if too large).
This leaves room for MCP text escaping within 48,000 bytes for the tool
result, excluding outer transport framing. Reduce large metadata or use
smaller independently valid sets **only** if separate commits are acceptable.

### `POST|DELETE /api/v1/objects/{object_id}/relationships`

Requires `write` on the path object, discoverability of the peer, and current
`If-Match`. The JSON body is `from_ref`, `relation_type`, `to_ref`, and
optional `metadata`. Shared relationship, canonical-placement, last-owner, and
rollback checks apply.

For `member_of` and `routes_via`, the path object must be the source.
These commands require source write and target read access, including for
deletion. POST supplies the complete `metadata.memberships` or
`metadata.routes` list (1–128 distinct entries). DELETE needs only the
directed triplet. See [Documented network paths](network-paths.md).

`relation_type` is the closed registered vocabulary, and the accepted endpoint
kinds and metadata fields depend on that exact value. The request schema is
generated from the domain relationship registry: it publishes the closed
`relation_type` enum, the union of every metadata field, and one `allOf`
condition per relationship type that binds the accepted metadata document to
its type. `depends_on` and other types without metadata fields accept an empty metadata
document only; `attached_to` publishes exactly its five link fields and
`uplinks_to` those plus `mode`.
[`POST /api/v1/objects/{parent_id}/attached-devices`](#post-apiv1objectsparent_idattached-devices)
publishes exactly the `attached_to` metadata contract.

Read and command responses use the closed `V1RelationshipMetadata` schema
including typed memberships and routes. They omit null fields (also inside
routes) but preserve explicit `false`; absent metadata is represented by `{}`.

A rejection the payload alone decides — unknown type, invalid typed reference,
self-reference, an endpoint-kind pair the type does not accept, an unsupported
or invalid metadata field, or secret-shaped metadata — returns
`422 validation_error` with the canonical `code` and `path` described in
`api-boundary-contract.md`. If the peer cannot be resolved (missing,
concealed or of a different kind), the command returns `404 not_found`
without revealing which case applies. Rejections that depend on resolved
endpoints or on the surrounding edge set (endpoint predicates, duplicates, second placement
parent, second primary edge, cycles) remain `409 conflict` without a field.
Creating an existing triplet replaces its canonical metadata; an identical
canonical document returns `changed: false` without advancing a revision.
Delete matches the triplet only and ignores metadata. See
`relationship-integrity.md` for the published contract itself.

## Platform-admin resources

The `/api/v1/admin/principals` resources require an explicitly assigned
platform `admin` service account. They list and create principals, return one
principal's lifecycle and credential metadata, and update a principal using
its current `If-Match` ETag. Platform administration does not bypass the
caller's object policy: direct and effective assignment rows contain only
objects on which the caller currently has `manage_access`.

The principal list accepts `q`, `principal_type`, `active`, `limit` (1..200),
and the opaque, filter-bound `cursor` returned as `next_cursor`. It deliberately
does not return a total count.

Use that list for discovery and role flags. For an exact ID,
`GET /api/v1/admin/principals/{principal_id}?projection=metadata` returns the
same `principal` summary, strong ETag and `global_authorities` under the same
admin checks. It does not expand the target's assignments or token inventory.
`assignments: "not_requested"` does not mean empty. Omit `projection` or pass
`full` for the original response. For an inventory, follow **both** assignment
types independently until their cursors are null. Global authority is not a
direct grant. Compare direct Owners with `GET /api/v1/auth/me/direct-grants`
only for the caller itself and matching visibility.

The assignment endpoint accepts `assignment_type=direct|effective`, `limit`
(1..50), and an opaque `cursor`, returning `next_cursor` without a total
count. The actual page can be shorter than `limit` to keep MCP output below
64 KiB. Each effective row carries at most one grant source; the same
`object_id` may therefore appear on multiple pages. Combine its `sources`
and deduplicate its repeated permissions by `object_id` for an object-level
view. An effective object with no visible grant source appears once with an
empty `sources` list. The full-detail endpoint remains unchanged.

```text
GET|POST /api/v1/admin/principals
GET|PUT  /api/v1/admin/principals/{principal_id}
GET      /api/v1/admin/principals/{principal_id}/assignments
POST     /api/v1/admin/principals/{principal_id}/grants
PUT      /api/v1/admin/principals/{principal_id}/grants/{grant_id}
DELETE   /api/v1/admin/principals/{principal_id}/grants/{grant_id}?object_id=...
POST     /api/v1/admin/principals/{principal_id}/password
POST     /api/v1/admin/principals/{principal_id}/tokens
POST     /api/v1/admin/principals/{principal_id}/tokens/rotate
DELETE   /api/v1/admin/principals/{principal_id}/tokens/{token_name}
POST     /api/v1/admin/principals/{principal_id}/catalog-role
POST     /api/v1/admin/principals/{principal_id}/project-creator
```

Lifecycle and credential mutations advance the principal revision. Token
issue and rotation require `Idempotency-Key`; a successful response discloses
the new token exactly once and uses `Cache-Control: private, no-store`.
Replaying the completed request proves completion but does not redisclose the
secret. Existing password, token, session, and hash values are never readable.
The last-active-admin and independent last-effective-owner invariants fail
atomically.

For a time-limited token, set `expires_in_seconds` on both issue and
rotation. [Omitting the lifetime](auth-rbac.md#service-account-credentials)
creates a token with no expiration, even if the previous one had a deadline.

The dedicated catalog-role route accepts the closed nullable values
`catalog_owner`, `catalog_viewer`, legacy `project_creator`, and `null`. It uses an active human
browser session, double-submit CSRF, current-password reauthentication, the
target principal `If-Match` ETag, and a current-state dual platform-admin plus
catalog-owner authorization check. Real changes advance the principal revision
once and emit redacted `catalog_role_changed` security evidence; no-ops preserve
the revision and emit no success event. Replacing or removing the last active
catalog owner remains forbidden. Viewer targets receive no special credential
authority or token behavior.

The separate `project-creator` route accepts `project_creator: true|false` plus
`current_admin_password`. It uses the same browser-CSRF, current-password,
dual-admin, target ETag, no-op, and audit protections as the catalog-role route.
It changes no catalog role or object grant, so `catalog_viewer` read access
remains intact. An active principal with the capability may create only root
Projects and receives a direct Owner/self grant on each created Project.

The principal-targeted grant routes are administrative aliases for the shared
object grant command layer. They require both the platform `admin` role and the
normal object `manage_access`/Owner policy, use the object's `If-Match` ETag,
and retain the same Owner, idempotency, audit, and rollback rules. Update and
delete also bind the grant to the principal and object named by the request.

## Object access-control resources

### `GET /api/v1/objects/{object_id}/access`

Requires effective `manage_access`. The response carries the anchor object
revision and ETag plus two explicitly separate projections:

- `direct_grants`: grants stored on this exact object, including inactive
  principals so stale assignments remain administratively visible;
- `effective_access`: active principals that currently receive permissions on
  this object, with additive permissions and every direct or inherited grant
  source and separate `global_authorities` (never fabricated grants);
- `owner_coverage`: `state` (`owned` or `ownerless`), the counts of active
  direct and inherited Owner grants and of inactive direct Owner grants,
  `actor_has_owner_source`, `actor_has_global_authority`, and `adoption_available`. A global catalog role is
  never counted as an Owner source here.

Principal fields are limited to ID, login, display name, principal type, and
active state. Credential, session, token, password, and hash fields are never
part of this projection. Undiscoverable objects return `404`; discoverable
objects without `manage_access` return `403`.

### `GET /api/v1/objects/{object_id}/access/principals`

Searches active principals by login or display name for a grant form. Query
`q` must contain 2..100 characters and `limit` is 1..20. The response uses the
same minimized identity projection as the access resource.

### `GET /api/v1/objects/{object_id}/access/preview`

Accepts `scope=self|subtree|responsibility` (default `subtree`) and an optional
`role`. Returns the safe object ID, kind, label, and direct-anchor marker for
every affected object. With a role, it also validates the target and returns
the role's proposed permission set. `subtree` follows canonical placement only.
[Responsibility](#owner-responsibility-scope) requires Owner authority on a
host, system or service and includes assigned Operations Runbooks. It implies
`role=owner` if omitted; no other role is valid for this scope.

### Grant commands

```text
POST   /api/v1/objects/{object_id}/access/grants
PUT    /api/v1/objects/{object_id}/access/grants/{grant_id}
DELETE /api/v1/objects/{object_id}/access/grants/{grant_id}
```

All commands require effective `manage_access` and current `If-Match`. Create
accepts `principal_id`, `role`, and `scope`; update accepts `role` and `scope`.
An effective Owner or Global Catalog Owner may create, change, or revoke an
Owner grant on an owned object. No local grant is required for global authority. The
last-effective-owner and actor-self-lockout guards cover role changes, scope
shrinks, and revocation over the canonical placement graph.

An actor with `manage_access` but neither effective local nor global Ownership
receives `403` with
one of two stable error codes instead of the generic `forbidden`:

- `owner_required_to_manage_owner_grants`: the object has an active Owner, so
  ask an object Owner or Global Catalog Owner to make the change;
- `object_has_no_owner_use_adoption_flow`: no active direct or inherited Owner
  grant reaches the object, so a catalog owner must use the adoption command
  below. Ordinary grant management never mints that first Owner.

### Ownerless-object adoption

```text
POST /api/v1/objects/{object_id}/access/adoption
```

The narrow, audited recovery for a legacy object that no active direct or
inherited Owner grant reaches. The body is `{"principal_id": "..."}` and the
current strong ETag is required in `If-Match`. The command:

- requires an active `catalog_owner` on a trusted channel (the token audience
  must match the `api` or `mcp` channel); anyone else receives `403
  adoption_requires_catalog_owner` before the object is inspected;
- requires an existing active target principal (`409 owner_principal_inactive`);
- refuses with `409 object_has_owner_coverage` as soon as any active direct or
  inherited Owner grant exists, so it can never add a second Owner or bypass the
  Owner-only rules of a healthy object;
- assigns exactly one direct `Owner/self` grant, advances the object revision,
  and returns `201` with the new ETag, the grant, and `previous_owner_count`;
- writes one immutable `owner_adopt` object audit event (actor, catalog
  authority, target principal, channel, request ID, old/new revision, previous
  direct/inherited Owner counts, inactive direct Owner grants, and the grant)
  plus one `ownerless_object_adoption` security event.

Two concurrent adoptions with the same ETag have exactly one winner; the other
receives `412 precondition_failed`, and a retry with the fresh ETag receives
`409 object_has_owner_coverage`. The last-owner and self-lockout guards apply
unchanged to the adopted grant afterwards.

An actual change returns the new revision and ETag and writes one immutable
object audit event. An exact duplicate create or unchanged update returns
`changed: false` without advancing the revision or writing another event.
Concurrent writers using the same ETag have one winner; later attempts receive
`412 precondition_failed`. Catalog object payloads and imports reject
ACL-shaped data and cannot mutate grant rows.

Every successful mutation advances the relevant object revision atomically and
writes exactly one immutable object audit event in the same transaction. Audit
details include principal, channel, correlation/request ID, old/new revision,
structured before/after state, and field changes. Authorization denials create
only a security event; failed validation, stale writes, and conflicts leave no
partial business data or object audit event.

### `GET /api/v1/context`

Returns the same detailed contexts as a cursor page. It accepts the object-list
filters, search parameters, and sort fields, with a smaller limit of 1..20.

### `POST /api/v1/object-contexts`

Retrieves full authorized contexts for a bounded list of already-known object
IDs in one read-only roundtrip. The JSON body is `{"object_ids": ["id", ...]}`
with 1..20 entries; each entry must match the canonical object ID pattern and
must not exceed the canonical 128-character maximum. Duplicate IDs keep their
first input position; the response preserves input order and returns exactly
one item per unique ID.

The request body is bounded at the ASGI receive level before Pydantic parsing:
a `Content-Length` header that honestly declares an oversized body is rejected
without reading any bytes, and an absent, misleading, or chunked/streamed body
is bounded while receiving. An oversized request returns one stable
`413 payload_too_large` error without echoing input; this response is
endpoint-local and does not appear on other operations.

Each readable item is field-equivalent to `GET /api/v1/objects/{object_id}`:
the same detail context, the same `revision` and body `etag`, the same five
newest `recent_comments`, relationships, parent path, children, and
credential-reference IDs. Discover-only objects return the same strict stub as
single reads. Objects the caller cannot discover and IDs that do not exist
return an indistinguishable concealed placeholder carrying only the requested
ID; the batch is never an existence oracle through status, text, counts, order,
or metadata.

Objects, relationships, and the five newest comments for every authorized
detail object are loaded in bounded snapshots, so database access does not grow
per requested ID. Both full and projected responses are limited to 262,144
UTF-8 bytes of JSON, including any null fields. A larger response fails with
one whole `413 payload_too_large` error rather than truncating an item,
because every returned detail item must remain
equivalent to a single read. Malformed, empty, over-limit, and over-length
requests return `422 validation_error`. Missing and existing-but-concealed IDs
receive equivalent bounded policy-shaped work before producing the exact same
concealed placeholder, so the two cases do not take observably different
shortcuts.

The [optional client result budget](mcp.md#fit-a-batch-into-a-client-result-budget)
is an MCP-only check on a different serialization, not a REST field.

## Object resources

### `GET /api/v1/objects/{object_id}/relationships`

Returns authorized direct inbound and outbound relationship edges. Placement
edges require discoverable endpoints; every other edge requires readable
endpoints. The stable order is `relation_type`, then `from_ref`, then
`to_ref`; direction defaults to `asc`.

### `GET /api/v1/objects/{object_id}/audit-events`

For bounded output, [page summaries and retrieve one event in parts](audit-event-parts.md).
Pass `projection=summary`, then `projection=part&event_id=42` with that event's
ID and optional part cursor only. Omitted projection or `full` keeps the
original timeline behavior.

Returns audit events only when the object is readable, with their stable
numeric ID and RFC3339 UTC timestamp. Discover-only and undiscoverable objects
return `404 not_found`. The stable order is `created_at`, then ID; direction
defaults to `desc`.

On the [installed graph](graph-relationships.md#history), both audit history
and the [activity feed](activity-feed.md) require the original object and all
participating peers to still exist and be readable. An unreadable or deleted
peer hides the whole event before pagination and counts. Even global read
access cannot recover events for a deleted instance. To detect object changes,
compare the `revision` or `etag` on a fresh object read, not the event count.

### `GET /api/v1/graph`

Supply a typed `start_ref` for a bounded [graph query](graph-queries.md#rest-agent-and-mcp-reads).
Use `depth=1` for neighbors or `direction=impact` for possible documented
impact. A nonempty `truncated` list means the result is incomplete.
For the browser view, see [Graph explorer](graph-explorer.md).

### `GET /api/v1/objects/{object_id}/network-path`

Returns visible memberships and [documented routes](network-paths.md#reading-the-result).
Omit `destination` for an inventory or supply one unscoped IPv4 or IPv6 address
for a longest-prefix lookup. This is not a reachability check.

### `GET /api/v1/objects/{object_id}/topology`

Returns the canonical host → system → service topology for one object. This is
a single resource rather than a page.

### `GET /api/v1/objects/{object_id}/device-graph`

Returns the readable connected `attached_to` component for one anchor. The
response contains canonical edge metadata, a deterministic preferred upstream
path, and every reachable downstream reference. Non-placement edges require
`read` on both endpoints.

### `GET /api/v1/objects/{object_id}/network-topology`

Returns the policy-first network resolution for one readable host, system,
service, or network device. Systems use their own `attached_to` edge when one
exists and otherwise inherit the placement host; services inherit the explicit
system attachment or placement host. Every readable `uplinks_to` alternative
is retained and sorted deterministically, while `primary` affects order only.

The response records `direct|inherited`, the exact resolution source and
placement path, authorized nodes and edges, all bounded paths, per-path
`complete|incomplete`, overall `complete|incomplete|unconnected`, and an
explicit `truncated` flag. A terminal router or gateway is complete; another
device without an uplink is incomplete. Traversal stops before an unreadable
endpoint without disclosing its identity, category, metadata, path, or count.
The existing `/topology` resource is unchanged.

## Errors and boundary

All v1 errors use the shared REST envelope and `X-Correlation-ID`. Missing
objects return `404 not_found`, query validation returns
`422 validation_error`, and incompatible cursors return
`400 invalid_request`.

A rejected search `limit` on `/api/v1/objects`, `/api/v1/context`,
`/api/agent/search`, or `/api/agent/context` adds one narrowly scoped detail to
the standard `validation_error` envelope. Beyond the canonical detail fields it
carries `field` (`limit`), the server-declared `minimum` and `maximum`, and
`received`, which is the sent value re-derived as an integer between
−1,000,000 and 1,000,000 inclusive or `null`. OpenAPI represents this as
`SearchLimitErrorDetail` alongside the ordinary `ApiErrorDetail`.
No other parameter and no other resource is described this way, and no other
rejected input is echoed; see
[API boundary contract](api-boundary-contract.md).

Missing or invalid bearer credentials return `401 unauthorized` with
`WWW-Authenticate: Bearer`. Authorized responses are private and non-cacheable
across principals.

Undocumented methods remain unavailable. In particular, collection-level
`POST /api/v1/objects` and all `PATCH` requests return
`405 method_not_allowed`.

## Compatibility

The existing `/api/objects` catalog representation and `/api/agent/*`
responses remain available without a removal date. They delegate to the same
catalog, placement, and Agent query services. Their endpoints and response
envelopes remain stable; readable Agent detail/context objects add the strong
`etag` field documented above.

New integrations should use `/api/v1`. The MCP wrapper now reads v1 and maps
the page items back to its established `results`/`objects` payload fields,
while also returning `next_cursor`, optional `total`, sort, and direction.


### Global sources in access explanations (#297)

Each `effective_access` entry in object access and principal assignment views
adds `global_authorities: [{source, permissions, root_kinds}]`, independently
of its real local/inherited `sources`. `catalog_owner` means Global Catalog
Owner; `catalog_viewer` means explicitly assigned Global Catalog Reader. No
grant ID is synthesized. Owner coverage adds `actor_has_global_authority`;
`actor_has_owner_source` and coverage counts retain their local-grant meaning.
MCP forwards these additive fields unchanged. Existing-object canonical
placement changes additionally require pre-change effective child Ownership
or global Owner and appropriate current/destination parent authority; see
[the consolidated contract](auth-rbac.md#consolidated-role-contract-297).


Creation replay security: the parent/root creation permission is not continuing
authority over the created result. Root, child, attached-device and service
credential-reference replays require current readability of the same object
instance. The returned object and its ETag/capabilities are re-projected from
current authorized state, so a retained Viewer cannot receive historical Owner
capabilities. Missing, replaced or now-concealed results fail closed; no second
creation or link mutation occurs. Stored operation/link metadata remains the
original operation result.

Manual release checks in UI/REST use short current-authority/lease transactions,
with no database transaction across the provider request. Current authority and
object instance/revision are rechecked before persistence. Revoked/deactivated
contexts are refused before acquisition; revocation during an already-started
GET prevents storing its result and releases the caller's lease. Changed source
objects return `skipped/changed`. Scheduled checks keep short lease transactions.

Project GitHub sync similarly separates read-only idempotency/CAS preflight,
external acquisition and a freshly authorized completion transaction. Project
revision plus record ETag bind the source snapshot; source changes reject the
completion rather than overwriting changes. Each further credential/GET phase
checks current authority. No record/event/idempotency mutation is committed
before acquisition, and a successful cached replay performs no external GET.

### Owner responsibility scope

Grant scope accepts `self`, `subtree`, and Owner-only `responsibility` for a
host/system/service anchor. The same role-aware preview includes canonical
children and explicitly assigned Operations Runbooks, never credential ownership.
Existing scopes are unchanged. `operations_runbook_for` uses the normal
relationship commands from Runbook to its one responsible infrastructure target;
these commands require prior Owner authority on both endpoints (or Global Catalog
Owner), retain ETag/audit/coverage protections, and reject editor-only capture.
See [the complete shared contract](auth-rbac.md#explicit-operational-responsibility-revision-0032).
