# Application Read Models

Blockwart separates HTTP and template delivery from catalog read orchestration.
`blockwart.services.queries` owns the FastAPI-independent query boundary used by
the current catalog JSON API and the HTML UI.

## UI module responsibilities

Keep HTTP routing, dependencies, response rendering and redirects in
`ui/routes.py`. Add object detail context and navigation to `ui/object_detail.py`,
form parsers to `ui/object_forms.py`, and reusable object field definitions
and value adapters to `ui/object_fields.py`. Keep database queries in services.

## Catalog read model

[Catalog scale baseline / Messung der Katalogkosten](catalog-scale.md)

The catalog model is the faithful read representation of a stored object. It
includes the validated catalog data, canonical lifecycle and health, placement
state, root-to-parent path, timestamps, and safe record-integrity diagnostics.
The unversioned `GET /api/objects` compatibility routes expose this model only
with `read`. `discover` produces a separate strict stub model; no-discover
objects are omitted or concealed.

Catalog browse and detail queries additionally resolve these internal models:

- public object counts and deterministic browse ordering;
- all relationships for one object, grouped by direction;
- object audit history;
- the five newest append-only object comments;
- the canonical host → system → service topology;
- an optional relationship card index for application callers.

The HTML explorer uses the shared hierarchy, not individual relationship cards.
Only reading `browse.index_relationships` builds and caches that index from the
already authorized snapshot, without further database access.

Readable service nodes may project their bounded embedded component document for
the detail and expandable topology views. Stub nodes never receive this field,
so component names, counts, and edges cannot become discover-only hints.

Readable services also project one provider-neutral monitoring model. The
catalog state column and counts use effective health for enabled services;
manual maintenance wins. Service detail retains the observed state, status,
latency, stable error, target, freshness, and timestamps. REST v1, Agent, and
MCP consume that same resolver. Stub and concealed objects receive no monitoring
field, target, count, timestamp, or observation lookup shortcut.
Malformed present monitoring configuration projects one redacted
`invalid_monitoring_config` check error only on those same readable surfaces;
it does not fall back to an effective provider or interval.

The query module does not import FastAPI requests, responses, templates, or form
types. Routers parse transport input and render a response; they do not query
relationships or build placement graphs themselves.

One typed search-query contract (`blockwart.domain.search`) is shared by REST
v1, the Agent compatibility namespace, and MCP. It owns the match modes, the
operational filter, the closed searched field projection, the deterministic
rank ladder, and the bounded `search_snippet`, so the three surfaces cannot
drift apart. It performs no semantic, vector, or model-based ranking.

The query boundary receives one immutable principal/policy snapshot. Counts,
search, ranking, topology, relationships, audit, and pagination operate on its
authorized projection. Detail predicates exclude stubs, placement edges
require discoverable endpoints, and non-placement edges require readable
endpoints.

## Attention read model

`blockwart.services.attention` is one further FastAPI-independent application
resolver. It owns no new truth: it classifies the canonical signals the other
read models already publish - record integrity, canonical placement, manual
lifecycle/health, the provider-neutral monitoring projection, endpoint target
diagnostics, canonical relationship diagnostics, provenance freshness, Runbook
readiness (including explicitly critical services), knowledge review state, and
the authorized source-coverage projection - into one deduplicated,
severity-ordered set with a matching summary.

`blockwart.domain.attention` owns the closed categories, severities, reason
codes, signal states, priority order, and bounded descriptions, so the HTML
view, REST v1, and MCP cannot drift apart. The derivation is pure: it performs
no I/O, projects typed references and relationships through READ authorization
before invoking the canonical relationship diagnostics, replaces every
unresolvable endpoint with one opaque impossible reference, and attributes only
the generic unresolved signal to a valid readable source/endpoint. Existing
concealed and absent endpoints are therefore indistinguishable. It also takes
the canonical placement state of the stored row instead of the projected one.
Concealment therefore removes an object's own items and changes no other item,
count, signal state, order, cursor, or error. Catalog rows and relationships are
each loaded once and reused; observations and the coverage snapshot are also
loaded in bounded batches, so access does not grow per readable object. See
`attention.md`.

## Agent context

Agent context is intentionally not the catalog record with a different route.
It is a compact, defensively sanitized projection for agents and MCP. It adds
resolved endpoint, network, dependency, child, and credential-reference
summaries while preserving the canonical parent path and placement state.
It applies the same object visibility decision and strict stub fields as the
catalog/UI projection.

A full readable detail adds the five newest entries as `recent_comments`. The
entries remain exact Markdown or legacy plain-text source plus a format marker;
rendered HTML is a browser-only projection. Discover-only stubs never contain
comments. The exhaustive newest-first timeline is a separate opaque-cursor
resource; see `object-comments.md`.

The known-ID batch context surface (`POST /api/v1/object-contexts` and
`blockwart.get_object_contexts`) reuses the same Agent resolver, visibility
decision, strict stub fields, and `recent_comments` projection. It loads
objects, relationships, and the five newest comments for every authorized
detail object in bounded snapshots, so database access does not grow per
requested ID. Concealed and missing IDs both return a concealed placeholder
that carries only the requested ID; the batch never becomes an existence
oracle through status, text, counts, order, or metadata. Missing and
existing-but-concealed IDs receive equivalent bounded policy-shaped work:
``visibility_for`` is called for every requested ID regardless of whether the
object row exists, so the two cases do not take observably different
shortcuts.

The versioned compact/context/full agent read projections can instead omit the
preview before it is fetched; compact and context batch/discovery reads default
to no preview, and `include_recent_comments` makes it explicit. Their closed
field mask only narrows authorized serialization. See
`agent-read-projections.md`; `list_comments` remains the complete timeline.

Catalog topology and Agent context both resolve placement through
`blockwart.domain.placement.PlacementGraph`. This keeps placement semantics in
one domain implementation without forcing the two public response shapes to be
identical.

## HTTP boundary

The versioned `/api/v1` object, Relationship, Audit, and Topology resources
consume this query layer without importing UI code. Agent summaries and
contexts use the shared Agent resolver on top of the same placement and
endpoint domain contracts. See `api-v1.md`.

The existing `/api`, UI URL, redirect, form, and template contracts remain
compatible. Query extraction and v1 delivery do not make HTML templates part
of the machine API.

## Project workspace

After checking detail access, the workspace loads one project instance's
current records and ordered events once per request. A request-local
`ProjectSnapshot` indexes records, events, successors, evidence and implementations.
The list, overview, edit form and hierarchy share it. Tree and selector rows
project only the fields used for links and choices. External references still
require detail access to the matching kind. Derived filters run before pagination.
Never cache a snapshot across writes, sessions or requests.
