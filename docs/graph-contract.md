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
ambiguous identity or incomplete copies with non-sensitive diagnostics. Leave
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
- host, system, network, device and service are assets. credential_reference,
  runbook, decision and project are distinct non-asset kinds. The existing
  object row owns identity, state, revision and properties. A new node type is
  a versioned declaration, not a new table. Keep the meaning of absent vs null.
- Project record key: (project instance, record UUID), not a short code. Keep
  item (task, question, blocker, use case, requirement group, requirement,
  decision, evidence), page, access and repository separate. Use the record
  version for citations; requirement revisions and criterion bindings remain
  separate. A project decision is not a catalog decision.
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
has_evidence. Preserve item-specific validation and ordering vs blocking.
Derive related_objects and credential_reference from their owner. Evidence
bindings retain the requirement, version and criteria; never infer acceptance
from an edge. Future #377 citations pin project instance, record and version,
not arbitrary writes or permissions across projects.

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
It is a contract example only, not a runtime plugin or public kind.

Keep conditional validators, cycle and placement checks, typed endpoint
predicates, secret handling, approvals and optimistic concurrency in code.
Apply current read policy **before** expansion, tie breaking, pagination,
aggregation and reverse lookup. Never walk through discovery stubs or hidden
bridges. Never let a graph write bypass the owning command. On grant revocation
no cached path, count or title may remain accessible.

## Reference workloads and gates

Use synthetic instances only. Baseline tests exercise both legacy backends.
For #430 build the same deterministic workloads on PostgreSQL:

1. One host → one system → 10 hosted services; nine depend on the first.
   One project references each dependent service. Starting at the first
   service expect nine consumers and nine projects. Hide one consumer: eight
   visible paths, no indication of the ninth. Repeat with 1,000 disjoint
   copies, querying only the original component.
2. Ring of 100 services with directed dependencies, then a star with 1,000
   incoming consumers. Check cycle termination, stable ordering, explicit
   truncation and no duplicate nodes. Include a diamond with two equal paths.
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
