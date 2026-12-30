# ADR: Blockwart 0.3 — one typed graph on PostgreSQL

Target decision for #425 / #426. This document fixes the input and acceptance
contract before changing runtime behavior. The baseline is main at 36d3c11.
No public method, schema or supported deployment changes in this step.

## Decision and consequences

Use PostgreSQL as the only 0.3 application store. A graph is a domain model,
not another server. Keep relational keys, uniqueness, transactions and access
rules. Use JSONB for validated properties. Do not copy every table into a second
writable graph, or support two interpretations of a fact. Keep the existing UI,
REST, agent and MCP contracts. The cost is a PostgreSQL service even for small
installations. A separate native graph store would add a second consistency and
recovery boundary; a file graph would not replace concurrent transactions.

Upgrade current PostgreSQL installations forward. Import SQLite once offline
into a new PostgreSQL target; no live synchronization, downgrade or reverse
migration. Freeze writes, validate the backup and preflight all references and
JSONB conversions before publishing the target. Reject lossy conversions,
ambiguous live identity or incomplete copies with non-sensitive diagnostics. Leave
the source intact. Retrying a failed attempt must not duplicate history or
overwrite unrelated data. Verify counts, normalized content, authorization and
history before accepting writes. After cutover recover forward from PostgreSQL
backups, not by resuming writes on stale SQLite. #428 implements this; #432
owns final validation and retirement of the runtime backend.

## Identity and ownership

- An object instance is the node, not its label, position or reusable public
  kind:id. Preserve instance_id; resolve public references against the current
  instance only at the authorized boundary. Edges bind to instance keys. Never
  relink historical edges or events on ID reuse.
- Preserve object_revision_clocks keyed by public ID, including deleted IDs.
  The next revision must exceed the recorded high-water mark, so an old ETag
  cannot authorize a write to a replacement instance. Keep source snapshots,
  entries and source_entry_mappings in source coverage. An orphan mapping is
  valid history, not a missing live endpoint or a reason to fail preflight.
- 0.2 catalog audit lookup by object_id can mix lifetimes. Retain every original
  row, ID, timestamp and payload, including events for deleted objects. In 0.3
  bind new events to the participating instances at write time. For old events
  accept only verifiable instance evidence (e.g. explicit network relationship
  instance keys or an unambiguous record UUID with its owning project instance).
  Never infer identity from public ID, label or event time alone. Keep events
  without sufficient evidence as unbound legacy audit, counted and reconciled
  separately in migration, not as preflight failures. Keep them available for
  restricted audit reconciliation only, never in object history, feed, search,
  graph or counts visible through a grant to a replacement. Preserve stricter
  peer checks. The 0.2 fixture records the input ambiguity, not a requirement
  to reproduce it in 0.3.
- host, system, network, device and service are assets. credential_reference,
  runbook and project are distinct non-asset kinds. The existing
  object row owns identity, state, revision and properties. A new node type is
  a versioned declaration, not a new table. Keep the meaning of absent vs null.
- Project record key: (project instance, record UUID), not a short code. Keep
  item (task, question, blocker, use case, requirement group, requirement,
  decision, evidence), page, access and repository separate. Use the record
  version for citations; requirement revisions and criterion bindings remain
  separate. A project decision is a workspace item only.
- Record parentage derives from parent_id; project membership from the owning
  instance. Comments, chronology, revisions, grants, audit events, assessments,
  idempotency records, monitoring observations and provider state stay with
  their owning services. They are not freely traversable nodes. Keep write,
  ETag, revision and audit changes atomic. No-op and stale-write behavior must
  remain unchanged. Never project credential values or protected locators.
- One named forward edge is sufficient. The inverse is a query direction, never
  another row. Use a domain namespace to distinguish equally named relations.
  Names below are semantic projections, not new wire values.

## Catalog mapping

The frozen [inventory](../tests/fixtures/graph_v02.json) enumerates legal kind
pairs, additional endpoint predicates, graph constraints, metadata and embedded
reference targets. Pair strings mean source:target kinds, not object IDs.
Metadata tuples mean type, required, maximum length, enum and nested model.
Built-in rule and field validators remain authoritative.

| Forward | Reverse | Semantics beyond source/type/target uniqueness |
|---|---|---|
| hosts | hosted_by | One placement parent per child; only supported placement pairs |
| operations_runbook_for | has_operations_runbook | At most one target per operations runbook; preserve responsibility rules |
| depends_on | required_by | Consumer to dependency, not proof of failure |
| supports | supported_by | Service support, not placement |
| feeds | fed_by | Service data direction |
| exposes | exposed_by | Service exposure |
| documents | documented_by | Knowledge reference, not an access grant |
| uses | used_by | Explicit use, distinct from embedded references |
| related_to | related_from | Keep original direction, no inferred symmetry |
| attached_to | has_attachment | Endpoint predicate, acyclic, one primary per source |
| uplinks_to | has_downlink | Network devices only, acyclic, one primary per source |
| member_of | has_member | Logical segment; preserve multiple interface memberships |
| routes_via | routes_for | Gateway predicate; multiple prefixes via one gateway |

No catalog self-edge. Preserve metadata list order and the atomic replacement
and deletion unit of a relationship triplet. Keep route selection by address
family and longest prefix with ties; never use graph distance for #419.
Inherited attachment is not an explicit route. Physical and logical links
are distinct. Only canonical placement carries placement semantics.

Only two relations extend Owner reach (see grant_reach). SELF never
expands. SUBTREE and RESPONSIBILITY follow hosts forward from host to system
or service and system to service. RESPONSIBILITY alone also follows
operations_runbook_for in reverse from a reached host, system or service
to its operations runbook. Owner reach stops there. No other edge or
embedded reference extends Owner reach.

Preserve the [credential exception](auth-rbac.md#credential-exception).
RESPONSIBILITY alone adds effective Viewer (discover/read) on existing
credential references listed in `data.credential_references`,
`data.auth.credential_references` or `data.access_methods[].credential_references`
of covered objects, including the operations runbook. This metadata access
is non-recursive and retains the original grant ID, anchor and scope.
It grants no ownership, write, access management, delegation or protected
content rights. SELF and SUBTREE do not confer this metadata access.

## Embedded and project links

Derive reference edges from the field paths in the inventory, retaining source
revision, path and occurrence. Reverse lookup is referenced_by with the same
field provenance. Do not scan free text for new cross-project links. Preserve
scope, access method, auth, applies-to, supersession and related-object
distinctions. Handle legacy upstream/downstream through the existing dependency
normalizer, without creating a second editable copy of depends_on.

Project edge endpoint sets in the inventory are [sources, targets]. Inverse
names: implements → implemented_by, applies_to → has_applicable_requirement,
depends_on → required_by, precedes → follows, blocked_by → blocks, supersedes →
superseded_by, informed_by → informs, documents → documented_by, evidence_for →
has_evidence. Source and target sets are necessary but not sufficient.
Validate both inbound and outbound links within one project instance. Reject
self-links. depends_on and blocked_by together must be acyclic; precedes and
supersedes each form a separate acyclic graph. Check hierarchy separately.
supersedes also requires equal semantic types. Only documents and informed_by
may carry target_version, which must exist. Capture the target version on
creation and retain the pin until explicitly refreshed.
Derive related_objects and credential_reference from their owner. Evidence
bindings retain the requirement, version and criteria; never infer acceptance
from an edge. [Cross-project research citations](project-research-links.md)
pin both project instances, records and versions in `project_research_links`,
separate from the operational graph. They grant no access.

## Type evolution and access

A declaration has a stable namespaced key and positive version, field path,
type, required flag, bounds and targets as appropriate. Directed edge definitions
include allowed ordered pairs, inverse, metadata and multiplicity. Pin each
stored record to its declaration version. Publish compatible optional additions
as a new version; changes to required fields, meaning or cardinality need an
explicit data conversion and validation. Reject unknown versions rather than
silently applying newer rules. Preserve existing extension fields. The
[license example](../tests/fixtures/graph_license.json) exercises ordinary
fields using the existing TypeSchema and FieldSpec without a database change.
Namespaced declaration keys are separate from short wire names. The example
is not a runtime plugin or public kind. The 0.2 database still constrains
relationship names (ck_relationships_known_type); #427 must replace that
fixed check with registry-backed integrity before new edge declarations can
be persisted without a table migration.

Pin records accepted only by the 0.2 stored-data reader to an immutable
legacy declaration (legacy.v02.<kind>, version 2), separate from the write
schema and the original payload's schema_version. This includes runbooks
missing status and projects and networks missing category. The frozen
0.2 fixture describes the old input, not a way to import a
[retired catalog kind](retiring-catalog-decisions.md).
Preserve the original JSON and read semantics; never invent missing values.
New writes use the current validators. Upgrade the pin only with a valid
explicit conversion. Unreadable records require preflight diagnostics, not
a blanket legacy exemption.

Keep conditional validators, cycle and placement checks, typed endpoint
predicates, secret handling, approvals and optimistic concurrency in code.
Apply current read policy **before** expansion, tie breaking, pagination,
aggregation and reverse lookup. Never walk through discovery stubs or hidden
bridges. Never let a graph write bypass the owning command. On grant revocation
no cached path, count or title may remain accessible.

## Reference workloads and gates

Use synthetic instances only. Baseline tests exercise both legacy backends.
Use these deterministic PostgreSQL workloads for the [bounded graph query](graph-queries.md):

1. One host → one system → 10 hosted services; nine depend on the first.
   Nine distinct projects each reference one distinct consumer. Follow only
   inverse depends_on then inverse project references from the first service:
   nine consumers (nine one-hop paths), nine projects (nine two-hop paths).
   Hide one consumer: eight consumers, eight projects, eight paths of each
   length, no indication of the hidden branch. Repeat with 1,000 disjoint
   copies, querying only the original component.
2. Follow outgoing dependencies at depth four. On a directed three-service
   ring return two other services without repeating the start or truncating.
   On a 100-service ring return four successors and signal depth truncation.
   Separately test a star with 1,000 incoming consumers for bounded results,
   explicit truncation and stable ordering. In a diamond preserve both equal
   paths but return the shared node only once.
3. Two logical memberships, identical destination prefixes through different
   gateways and a more specific route. Compare with #419 for two readers,
   then revoke a grant. Repeat with a reused project ID and stale revision.

Initial budgets for a bounded neighborhood: default depth two, maximum four,
at most 512 visited visible nodes and 256 returned paths. Budget exhaustion
must be explicit, not an apparent negative answer. For the first workload
target at most 12 graph-data queries at depth two (record authorization
queries separately), no catalog-wide materialization and no per-result
round trips. Report p95 over 30 warmed reads, total SQL count and peak memory
on the same runner. Investigate >2x p95 growth on the disjoint set before
cutover. These are design targets, not measurements. Existing stricter
endpoint limits and performance checks still apply.

## PostgreSQL storage step (#427)

The internal `blockwart.db.graph_storage.install_graph_storage(connection)`
step runs in a PostgreSQL transaction on an isolated target at revision
`20261223_0034`. For a new store, `blockwart-db upgrade` creates that empty
schema and installs graph storage in one transaction. For a legacy catalog,
[check the source revision](graph-migration.md#check-the-legacy-source-revision)
and use the offline coordinator on a prepared target, never the active source.
It verifies the independent backup and source before conversion and checks
retries; operators handle backup and cutover separately. The storage step
takes exclusive locks. It is **not** an automatic 0.2 upgrade or a public
write API. SQLite never executes this DDL.

- `graph_types` contains immutable, namespaced declarations. The field,
  predicate, metadata and cardinality descriptions come from the domain
  schemas. The storage step checks them against the installed definitions;
  use `check_graph_types` before accepting a target. A reader must understand
  every installed version. A new declaration does not reinterpret existing
  rows. Legacy-only payloads have explicit read-only pins. Converting one
  requires a validated migration, not an ordinary property update.
  All eight supported catalog kinds can have stale access aliases: when a stored
  endpoint ID still resolves, the reader uses its current URL without
  rewriting the original JSON. This does not relax validation on new writes.
  Under the target's exclusive lock, only the storage-pin backfill runs
  without the catalog revision-advance trigger. Object revisions and their
  per-ID clocks stay unchanged. Subsequent edits advance both as usual.
- Catalog objects, relationships and current project records carry their
  type and version. The original JSON text is the single writable source;
  stored generated JSONB columns provide typed access without changing
  canonical text comparisons or allowing separate writes. Like the source
  tables, these columns are internal: do not expose raw rows as graph results.
  Ordinary same-project links remain derived from the record under its
  pinned schema.
- Research provenance is separate from those links and from operational
  impact. The append-only `project_research_links` table records the citing
  record or promotion target (`home`) and the cited record or original idea
  (`source`). Both ends pin a project instance, record UUID and immutable
  version. The forward primary key includes both pins and the relation
  (`cite` or `promote`); a reverse index supports backlinks. Only a promotion
  may mark `created_task`. Its partial unique index allows one generated
  task per destination instance and original idea, even across revisions.
  Actor and timestamp belong to the link. The database checks each record's
  instance on insert and both pins against record history, not live public
  project IDs. Deleting or recreating a project cannot rebind the history.
  These rows grant no access. See the [upgrade procedure](graph-migration.md#upgrading-an-existing-03-graph).
  An [explicit citation review](project-research-links.md#review-a-single-use)
  appends a private `citation_review` project record event in the same
  transaction as the replacement. It binds the old and new version pairs
  on the same records and project instances. Ordinary workspace event
  queries exclude it; only the two-sided link query projects the replacement.
  Publishing a revision or adding a link alone does not imply a review.
- The relationship registry replaces the fixed name list. Ordered endpoint
  pairs are checked by equality (JSONB containment ignores array order).
  Composite foreign keys bind each typed reference to its original instance.
  Inserts resolve omitted instance IDs but reject supplied IDs that no
  longer match, including after reuse of an object ID.
  The two traversal indexes start with the source or target instance followed
  by the type and the opposite instance. Placement, runbook, primary-link and
  triplet uniqueness remain database constraints. Route lists remain ordered
  and atomic. Neither an inverse edge nor a second object table is needed.
- Domain commands still enforce permissions, current write schemas, category
  predicates, metadata, project semantics, cycle detection, revision checks
  and atomic audit. Direct SQL is not a supported command interface. Never
  grant access by following an unfiltered foreign key. The service uses
  [authorized projections and instance-aware history](graph-relationships.md)
  to exclude unreadable participants and stale instance bindings.

The PostgreSQL storage tests upgrade populated and fresh schemas, check
rollback on incompatible JSON and inspect both query plans on a 2,000-edge
chain without disabling sequential scans. The transaction tests use separate
sessions and the real catalog commands to exercise conflicting writers,
replay and rollback after an audit failure.
