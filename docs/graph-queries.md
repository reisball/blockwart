# Bounded graph queries in 0.3

For interactive diagram and text navigation, see the [graph explorer](graph-explorer.md).

The internal Python entry point is
`blockwart.services.graph_query.query_graph(engine, principal, start_ref, ...)`.
Use an authenticated principal and a typed catalog reference. Supply a record
UUID in `record_id` only with its current project. A hidden or unknown start
raises the same lookup error. Supply `expected_instance` and
`expected_revision` together to reject replacement or stale starts (record
version for a record). Never cache results across requests. This service is
not an API response schema.

Use depth 1 for neighbors. Directions are outgoing (default), incoming
(backlinks), both and impact. The optional tuple of canonical relation keys
filters every hop. Impact follows hosting forward, dependencies and catalog
or project references backward, and records back to their containing project.
It describes **possible documented impact**, not failure, reachability or
an accepted evidence assessment. For example, from a host, a four-hop proof
can show the hosted system, its service, a dependent service and the project
referencing that dependent. Only the last two steps are reversed. Use the
[network path resolver](network-paths.md) for addresses: membership and
route edges do not select a gateway or break a prefix tie.

The result contains unique nodes (excluding the start), shortest paths of
steps and explicit truncation reasons. Steps keep canonical source, relation,
target, traversal direction, origin and optional target version. Internal
field paths, stored keys and payloads are not returned. Equal shortest paths
survive, identical steps collapse. Each breadth-first level orders by
destination then predecessor (typed reference, instance, record identity and
revision), relation, direction, origin and pin. A path never repeats a node.
A final lookahead distinguishes a complete ring from an unexplored successor.

For **impact** only, shortest distances are tracked separately for two
kinds of explanation. An operational path uses only `catalog.hosts` and
`catalog.depends_on`. A path with a reference or project containment step
provides context, even if a later step crosses a dependency. For example,
if S hosts A and C depends on A, a direct reference from C to S does not
replace the two-hop explanation through A. Both paths can appear for C,
which still occupies one node slot. Both kinds share all limits below.
Filters still apply to every step; the response shape does not change.

- Depth defaults to 2 (1–4), node limit to 512 (2–512 including the start),
  path limit to 256 (1–256). Reasons: `depth`, `nodes`, `paths`.
- Time budget defaults to 2,000 ms (1–5,000). A monotonic deadline bounds
  expansion and PostgreSQL limits each statement. A blocking call can finish
  after the deadline; this is not a hard end-to-end response-time guarantee.
- `time` or `work` signals incomplete execution, never a definitive negative.
  Each SQL batch accepts up to 4,096 candidates. An overflow discards the
  incomplete batch, retaining proofs from completed levels. Direction filters
  avoid loading contained records on a reverse-only project lookup.

## REST, agent and MCP reads

Use authenticated GET requests to `/api/v1/graph` or `/api/agent/graph`,
or the read-only MCP tool `blockwart.query_graph` with the same keys.
For example:

```text
GET /api/v1/graph?start_ref=host:machine&direction=impact&depth=3&relations=catalog.hosts&relations=catalog.depends_on
```

```json
{
  "start_ref": "host:machine",
  "direction": "impact",
  "depth": 3,
  "relations": ["catalog.hosts", "catalog.depends_on"]
}
```

Use a typed `start_ref` and optionally a `record_id` inside that project.
Send up to 32 canonical forward keys in `relations` (repeat the HTTP
parameter, use an array in MCP). Omit it for all applicable relations.
Pass `depth`, `max_paths`, `max_nodes` and `timeout_ms` within the bounds
above. The server resolves permissions anew. No raw query language, write
commands or caller-supplied grants are accepted.

The response contains `start_ref`, `direction`, `nodes`, `paths`,
`truncated` and `observed: false`. Every node includes `ref` and `revision`;
records also include `record_id` and `record_kind`. A path is an array of
steps with `source`, `target`, `relation`, `origin`, `incoming` and, for
pinned links, `target_version`. Internal instance identifiers are omitted.
Check `truncated` even on success. A missing and a concealed start both
return HTTP 404. Invalid options return 422. Until graph storage is
installed, the new endpoints return 503 without creating a database or
changing the existing catalog views. Existing topology and device views
retain placement stubs, metadata, sorting and links. They do not inherit
the new shortest-path limits.

## Read plan

A read-only repeatable-read transaction resolves current policy without
enumerating all objects for a global reader. Scoped grants still incur their
normal policy cost. Each frontier batches explicit edges, potential reference
owners and project records, fetching additional endpoint identities only
where necessary. GIN expression indexes find candidate reference values;
the pinned schema and [authorized relationship rules](graph-relationships.md)
determine the edges, not string matches. The knowledge projection drops
partly concealed legacy entries before expansion. Only readable endpoints
participate. No generic mutation or additional relationship store is involved.

## Synthetic reference run (initial #430 implementation)

PostgreSQL 17, same runner, [workload 1](graph-contract.md), 21 catalog
objects per component. Each row uses 3 warm-ups and 30 timed reads; Python
allocation peak is a separate traced read, not database or process RSS.
SQL total includes policy and setup. Reproduce in a disposable PostgreSQL
test environment with
`BW_GRAPH_BENCH=1 pytest -s -q tests/test_graph_query_benchmark.py`.

| Components | Consumers visible | Depth | p95 ms | Peak bytes | SQL total | Graph SQL |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 9 | 1 | 13.663 | 210624 | 9 | 5 |
| 1 | 9 | 2 | 17.571 | 206394 | 12 | 8 |
| 1 | 8 | 1 | 16.073 | 209483 | 9 | 5 |
| 1 | 8 | 2 | 17.154 | 215952 | 12 | 8 |
| 1000 | 9 | 1 | 17.590 | 200927 | 9 | 5 |
| 1000 | 9 | 2 | 22.567 | 204161 | 12 | 8 |
| 1000 | 8 | 1 | 15.397 | 209498 | 9 | 5 |
| 1000 | 8 | 2 | 17.883 | 212955 | 12 | 8 |

Depth two returned exactly 18 or 16 paths to as many distinct nodes. The
hidden consumer's project remained readable but unreachable via that branch.
Growth was at most 1.29× in this run. EXPLAIN ANALYZE used sequential scans
on small tables; with 1,000 components the relationship lookup used
graph_forward and graph_reverse, and catalog candidates used the reference
and graph_catalog_backlinks indexes or the limited reader's primary-key
set. These are measurements, not guarantees on other datasets.

## Maintenance planning in object details

Open **Possible impact** to follow hosting forward and dependencies and
references in reverse. For example, taking a host offline might affect a
system and its provider service. A consumer on another host can depend on
that provider. A project referencing the consumer appears as context, not
as a failed service. Two hops reach the provider; choose **Check up to four
hops** to include the consumer and project. Expand a result to inspect each
shortest explanation. Operational paths and context show their own hop
counts. A linked record opens its project workspace entry.

**Prerequisites** instead follows only explicit outgoing dependencies.
Neither view diagnoses outages or selects network routes. An empty answer
does not establish independence. Only paths visible to the current reader
can appear. Reopen the analysis to refresh it. The default detail view
does not run a graph query.

A switch can have an empty impact list and still have connected equipment.
Neither analysis follows `attached_to` or `uplinks_to`. On network objects,
choose **Attachments** or **Uplinks** to see documented, visible neighbors
one hop away in either direction. The links open the graph explorer even
when no neighbors are visible. A connection alone does not prove a service
dependency, an outage or a route.

For the same result with the same permissions, use the graph GET or
`blockwart.query_graph` with the object's typed `start_ref` and depth 2
(or 4 after expanding). Use `direction=impact` without a relation filter,
or `direction=outgoing` with just `catalog.depends_on` in `relations`.
Both views use the default node, path and time budgets above. Incomplete
results name the limit. Even an empty partial list is inconclusive.

- After a timeout, **Retry with the same limits** repeats the current
  analysis, depth and catalog filters once. There is no automatic retry.
- At a node, path or candidate limit, open a filtered one-hop view in the
  [graph explorer](graph-explorer.md). Check direct dependents or hosted
  objects for impact, or direct prerequisites for outgoing dependencies.
  The explorer has its own smaller limits.
- On a partial list, **Continue here** starts the same analysis from a
  visible object at two hops. This is a new query, not an extension of
  the original snapshot. Use Tab and Enter to follow a link and choose
  **Previous analysis** to go back. If the browser does not share the
  previous page or JavaScript is off, use browser Back instead.

## Project context

Open **Project context** from the project, a workspace record, or a project
or record listed under **Possible impact** on an asset. **Linked from here**
shows up to two steps. The first step can be a project record and the
second an asset referenced by that record. **Referring to this selection**
shows direct incoming links in their documented direction. Open a record's
context to see its blockers, sources or evidence even when both records
are already one hop from the enclosing project.

These are shortest paths through **current** records. A separate **Cited
version** link opens the exact saved version, even outside the first page
of history. A changed target is marked: subsequent steps through the current
target are not evidence about its older version. A completed task, a proposal
or a passing check is not acceptance. Use the record's assessment and check
whether it needs review. The context page offers no edit or assessment action.

For the same reader, use the graph GET or `blockwart.query_graph` with
`start_ref=project:<id>`, optionally the current `record_id`, and these
parameters:

- `direction=outgoing`, `depth=2` or `direction=incoming`, `depth=1`.
- `max_nodes=64` including the start, `max_paths=96`, `timeout_ms=2000`.
- `relations`: catalog keys `catalog.references`, `catalog.depends_on`,
  `catalog.uses`, `catalog.documents`, `catalog.operations_runbook_for`;
  project keys `project.references`, `project.parent`,
  `project.evidence_binding`, `project.applies_to`, `project.blocked_by`,
  `project.depends_on`, `project.documents`, `project.evidence_for`,
  `project.implements`, `project.informed_by`, `project.precedes` and
  `project.supersedes`. Add `project.contains` only for a project start.

For titles, effective statuses and assessments, use the corresponding
workspace record read. The page reuses the existing project snapshot for
local summaries only. Its graph budget does not cap that workspace read.
Records in other projects link to their own workspace without loading it.
If a large project fills the graph with workspace records, choose **Linked
objects only** on the incomplete outgoing view. This uses the same limits and
direction without `project.contains` (`?direction=outgoing&scope=objects`).
It excludes links reached through contained records. Use the workspace lists
to browse those records and open their own context. Other limits can still
apply; narrow the next read by following a visible link.

For older evidence, compare the bound requirement revision with the current
one. Explicit reuse is shown only for the reviewed evidence version and
requirement revision; it does not imply acceptance. An unknown external
status is not counted as open work.
An unavailable view or an empty visible result does not prove that the
project has no dependencies.

## Link coverage on a service or project

Expand **Link coverage** below Maintenance planning. This is a review of
one object's documentation, not a health signal, a task or an incident.
Opening the panel never changes a record. **Inspect links** opens the
existing relationship list or the project's typed references. **Needs
attention → Relationship integrity** opens the existing diagnostics for
that kind of object, not just this record.

- For a **service**, check direct outgoing `depends_on` relationships.
  An incoming dependency answers a different question. A visible placement
  parent is context only. A complete hosting tree, service components,
  shared networks, traffic, text mentions and citations cannot establish
  prerequisites. **Add confirmed prerequisite** opens the relationship
  editor for writers. Select the required asset and save explicitly.
  The existing command checks authorization, CSRF and the current revision.
- For a **project**, check the direct typed list `data.related_assets`.
  No visible assets can be intentional, for example in a research project.
  This check does not evaluate workspace records or infer scope from
  other links. Writers can use **Edit asset references**.
- A readable target with the wrong kind is an **invalid link**. For
  example, `host:reader` cannot refer to a service with ID `reader`.
  Corrupt records or unsupported legacy shapes make the evidence
  **unavailable**, not an empty list. A review prompt for **no visible
  links** does not say whether another reader could see more. Missing,
  concealed and discovery-only targets supply no proof, count, suggestion
  or overflow signal. Check the existing integrity view for unresolved
  references; it cannot tell you whether a target is missing or concealed.

### Recording independence

After confirming that a service has no operational prerequisites, a writer
can explicitly maintain this convention in the existing open service
information document using the normal revision-checked object update
(REST or MCP). Preserve the rest of the object and its other service
information. The fragment below is **not** a replacement document.

```json
{"service_information": {"dependency_review": "standalone"}}
```

Only this exact value in `data.service_information.dependency_review`
counts. It is an operator declaration, not a new schema field, an
independently verified fact or an exemption from integrity checks.
Remove it when no longer accurate. A visible dependency alongside it
prompts review of the conflict; neither the edge nor the declaration is
changed automatically. The absence of an edge alone never establishes independence.

### Scope and synthetic check

The panel reuses the authorized object-detail read, with no new SQL,
network round trip, graph traversal or cross-request cache. It checks up
to 12 visible entries, in relationship or stored list order, collapses
duplicate targets for display and marks a further visible entry as
partial. It may skip other entries of the selected object while filtering.
This bounds the check, not the existing catalog and navigation reads of
the whole detail page. Reload to reflect changes to records and grants.

With [disposable PostgreSQL 17](ci.md#disposable-postgresql-prerequisite),
run `pytest -q tests/test_link_coverage_ui.py tests/test_impact_ui.py`.
Initially the host `machine` reaches only `provider` and `solo` by placement.
After confirming that remote service `reader` depends on `provider`,
**Possible impact** at depth four also reaches `reader` and project `work`
in the UI, REST and MCP. Revoking visibility of the provider removes that
path. Marking `solo` standalone creates no path. The cost test compares
empty and overflowing lists, then adds 250 unrelated hosts: no additional
SELECTs or ORM loads for the check and less than 4 KiB of panel content
on the synthetic overflowing examples, not a general response-size limit.
