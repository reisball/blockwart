# Agent API

For new integrations, start with the [Agent quickstart](agent-quickstart.md).

Blockwart exposes a read-only compatibility agent namespace under /api/agent.

The namespace is intentionally separate from the catalog read API. Authorized
machine commands live in `/api/v1` and are documented in `api-v1.md`; agents
and integrations never resolve credential values. Every request requires a service-account bearer
token and is filtered by its current effective policy: additive object grants
plus an explicit `catalog_owner` or `catalog_viewer` role when present. A
`catalog_viewer` contributes exactly `discover` and `read` over all current and
future objects; independent `project_creator = true` contributes no read
authority at all, because its only authority is creating root Projects on the
command surfaces. It can coexist with `catalog_viewer`;
token possession and platform admin alone contribute nothing.
Catalog changes are
restricted to the authenticated `/api/v1`, MCP, and UI command surfaces.

The catalog model is the faithful stored-object projection: validated data, canonical asset and
placement state, timestamps, parent path, and safe integrity diagnostics. Agent context is a
different compact projection with resolved endpoint, network, dependency, child, and
credential-reference summaries plus defensive secret redaction. Both use the same canonical
placement graph; neither response shape is derived from the HTML UI. See `read-models.md`.

Readable service context includes its canonical local component document inside
`data`. Discover-only stubs expose neither component counts nor structure. See
[Service-local components](service-components.md).

Readable service summaries and contexts also include the provider-neutral
`monitoring` projection and effective top-level health. Manual maintenance
wins; stale observations become effective unknown while the last observed
result remains available. Discover-only stubs receive no monitoring
configuration, target, result, freshness, count, or timestamp. See
[Service monitoring](service-monitoring.md).

`/api/agent` is the compatibility namespace. New clients should use the
cursor-paginated `/api/v1/objects`, `/api/v1/context`, and object-resource
endpoints documented in `api-v1.md`. Both namespaces delegate to the same
Agent query service.

Authorization is projection-based: `read` returns the documented summary or
context, `discover` returns only a strict identity/placement/capability stub,
and no `discover` is indistinguishable from an absent object. Detail filters
never evaluate stub-only objects.

The Agent API builds that policy from current database state for each request,
so viewer revocation takes effect on the next call and invalidates any
policy-bound cursor. Its context, relationship, count, comment, audit, and
coverage-related projections retain the shared concealment and secret-redaction
contracts; the role never enables an Agent write path.

## Endpoints

### GET /api/agent/search

Returns compact object summaries with canonical parent, explicit placement state, resolved
IPs/hostnames, primary endpoint, lifecycle, and health where those values are available.

Query parameters:

- q: optional search term, at most 200 characters
- match: optional `normal` (default), `exact_ref`, or `exact_label`
- operational_only: optional flag that excludes non-operational records
- kind: optional object kind filter
- parent: optional typed ancestor reference such as `host:fabrik-01`
- ip: optional exact resolved IP address
- port: optional exact endpoint or declared port
- endpoint_type: optional exact endpoint capability such as `REST API`, `SMB`, or `HTTP`
- protocol: optional exact application protocol such as `https`, `ssh`, or `smb`
- exposure: optional exact `loopback`, `lan`, `vpn`, `internal`, `public`, or `unknown`
- status: optional catalog status
- lifecycle: optional exact `planned`, `active`, or `retired`
- health: optional exact `unknown`, `healthy`, `degraded`, `down`, or `maintenance`
- decision_status: optional exact canonical Decision lifecycle value
- applies_to: optional exact authorized asset `kind:id` Decision scope
- runbook_status: optional exact canonical Runbook lifecycle value
- runbook_risk: optional exact canonical Runbook risk value
- project_category: optional exact canonical Project category
- project_status: optional exact canonical Project lifecycle value
- related_object: optional exact authorized Project or Runbook relationship `kind:id`
- source_type: optional exact `unknown`, `manual`, `import`, or `discovery`
- stale: optional exact computed freshness state
- limit: optional result limit, 1..50, default 10

Results with a search term are ordered by the shared relevance ladder
documented in `api-v1.md`: exact canonical `kind:id` or ID, exact normalized
label, the term inside the ID or label, a structured domain field, the
top-level summary, and finally another allowlisted bounded field, with the
label and then the ID as the stable tie-breaker. A request without a term keeps
its historical kind grouping. The serialized data document, the provenance
header, and imported source or migration metadata are never searched, so
generic boilerplate cannot match or outrank a useful record. This namespace
publishes no sort parameter; new clients that need an explicit ordering knob
use `/api/v1/objects?sort=relevance`.

`match=exact_ref` accepts only the exact canonical `kind:id` reference or the
exact ID; `match=exact_label` accepts only the exactly normalized label
(Unicode NFKC, collapsed whitespace, trimmed, case-folded).
`operational_only=true` removes inactive and deleted status, the retired asset
lifecycle, and the retired canonical Runbook, Decision, and Project states. It
is a detail filter and therefore excludes discover-only stubs; the default
result set is unchanged. Both parameters appear in the response `filters`
object only when they leave their default, so an unchanged request keeps its
historical response body.

Readable summaries also carry the bounded `search_snippet` described in
`api-v1.md`: the top-level summary, or the authorized Runbook `purpose`,
Decision `decision`, or Project `current_summary` when no summary exists.
Discover-only stubs never carry it.

The parent filter matches the complete canonical parent path, not only the immediate parent.
Lifecycle and health are canonical catalog columns, not free-form object-data fields. Asset writes
that omit them keep an existing canonical pair; new legacy-style writes are mapped
deterministically from `status`. See `domain-model.md`.

### GET /api/agent/objects/{object_id}

Returns one object as agent context:

- summary fields
- the monotone revision and current strong `etag` (`"rev-N"`), byte-identical
  to the HTTP `ETag` header and reusable unchanged as `If-Match`
- sanitized data
- raw direct relationships
- canonical root-to-parent path and immediate parent
- direct placement children
- normalized endpoints with stable ID, capability, URL/host/port, application
  protocol, TCP/UDP transport, exposure and optional health URL
- source references, last update timestamp, and structured upstream/downstream dependencies
- canonical provenance and computed freshness
- extracted credential-reference IDs
- the five newest authorized object comments as exact source plus format
- for Projects, the five newest professional chronology entries with their
  stable semantic kind; non-Projects return this additive field as null

Placement resolution uses only canonical `hosts` relationships. It supports
`host -> system -> service` as well as a service placed directly on a host. The
catalog REST API exposes the same `parent_path`; the UI and MCP use the same
placement graph. Legacy `provides` and `data.system_id` values are migrated by
Alembic and are not read fallbacks.

### GET /api/agent/objects/{object_id}/network-topology

Returns the same authorized network-topology resource as API v1. It resolves
direct host/system attachments, placement inheritance for systems and services,
all readable uplink alternatives, completion state, and deterministic bounds.
Network neighbors and edge metadata require `read` on both endpoints; a
discover-only anchor is concealed. New integrations may use the equivalent
`/api/v1/objects/{object_id}/network-topology` resource directly.

`placement_state` is derived as `root` for hardware, `assigned` for a system or
service with one canonical parent, `unassigned` for an explicit unassigned
marker without a parent, and `unknown` for legacy inventory that has neither a
parent nor an explicit decision. MCP returns the same field unchanged.

Dependency resolution uses only canonical `depends_on` relationships. The source object depends on
the target; Agent API `upstream` lists outgoing targets and `downstream` lists incoming sources.
Legacy `data.dependencies` is migrated and rejected on new object writes.

Endpoint resolution uses the shared service-interface contract. Legacy access
method URLs are promoted into the normalized endpoint view and exact duplicate
URLs are returned once. Generic HTTP endpoints remain `HTTP`; the read layer
does not guess whether they are Web, REST, metrics, or webhooks. See
`service-interfaces.md`.

### GET /api/agent/graph

Supply a typed `start_ref` for a bounded traversal of visible relationships.
Use `depth=1` for neighbors or `direction=impact` for possible documented
impact. See [Graph queries](graph-queries.md#rest-agent-and-mcp-reads).

### GET /api/agent/objects/{object_id}/network-path

Omit `destination` for a route inventory or supply one unscoped IPv4 or IPv6
address for a longest-prefix lookup. This reads
[documented network paths](network-paths.md#reading-the-result), not live
reachability.

### GET /api/agent/context

Returns a small context bundle for a search query.

Query parameters:

- q: optional search term, at most 200 characters
- match, operational_only: same search modes as search
- kind: optional object kind filter
- parent, ip, port, endpoint_type, protocol, exposure, status, lifecycle,
  health, decision_status, applies_to, runbook_status, runbook_risk,
  project_category, project_status, related_object, source_type, stale: same
  structured filters as search
- limit: optional object limit, 1..20, default 5

Search and context use the same resolver and filter semantics. All Agent API
routes remain GET-only and require
`Authorization: Bearer <service-account token>`.

Every readable full context in this bundle carries the same strong `etag`
field as the single-object resource. Discover-only stubs expose neither
`revision` nor body `etag`; the single-object stub response also omits the HTTP
`ETag` header. Concealed objects remain omitted from collections and return
the same `404` as absent IDs on direct reads.

Full readable contexts expose `recent_comments`; discover-only stubs do not. The
complete timeline and append command live only in REST v1 and MCP. Agent
responses return Markdown or legacy plain-text source, never rendered HTML;
see `object-comments.md`.

Readable Project contexts also expose `recent_project_chronology`. Its kinds
are `intent`, `implementation`, `result`, `decision`, `milestone`, `blocker`,
and `note`; legacy or generic Project comments project as `note`. It is absent
from strict stubs, and chronology never changes canonical `data` automatically.

All Agent timestamps use RFC3339 UTC with `Z`. Every summary and context object also exposes
`record_state` plus `diagnostics`. A damaged `data_json` row remains discoverable by ID, label, or
summary, but its data is returned as an empty object with a `corrupt_record` diagnostic; raw broken
JSON is never returned. See `api-boundary-contract.md`.

`updated_at`, `observed_at`, `verified_at`, and `stale_after` have distinct
meanings. The canonical header, migration rules, manual-override behavior, and
freshness calculation are documented in `provenance.md`.

## Secret Handling

Agent responses are defensive:

- credential references are returned as reference strings only
- raw credential values are never resolved
- secret-shaped keys and values are redacted in agent output as [redacted-secret-field]

This is a last-resort guard. Normal writes should still reject secret-shaped payloads before data
enters the catalog.

## MCP Direction

The MCP server wraps these read-only operations through `/api/v1` while
preserving its established `results` and `objects` payload fields:

- blockwart.search
- blockwart.get_object_context
- blockwart.get_object_contexts
- blockwart.get_context

The MCP server also exposes authorized create, update, relationship, and delete
commands through the shared `/api/v1` command surface. See `mcp.md`.

MCP read tools additionally support the versioned closed compact/context/full
projection contract, capability-set deduplication, explicit comment previews,
and scoped generated schema reads. The legacy Agent API namespace keeps its
established full response shape. See `agent-read-projections.md`.
