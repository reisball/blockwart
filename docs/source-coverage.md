# Source coverage and import drift

Source coverage is a read-only inventory contract. It answers whether each
configured source entry is current, stale, absent, ambiguous, duplicated,
intentionally excluded, or orphaned from the visible catalog. It never creates,
updates, or deletes a catalog object. [Reviewed Knowledge apply](knowledge-apply.md)
and [Markdown apply](markdown-import.md#apply) are separate workflows.

## Snapshot model

An explicit collector records an immutable snapshot with a content-based SHA-256
digest. Each entry has a stable sanitized source URI, optional stable entry ID,
controlled classification and catalog intent, controlled decision reason,
presence, observed time, and opaque entry/source fingerprints. Mapping edges
form an explicit many-to-many registry and carry object ID, primary/derived
role, imported entry fingerprint, and import/verification times.

The database stores no Markdown row, excerpt, reference prose, arbitrary source
file, or credential value. `CatalogProvenance.source_ref` remains object
provenance and is not this mapping registry. Coverage of an inventory URI also
does not mean its reference content is stored in Blockwart.

Classifications are `operational`, `retired`, `historical`, `research`,
`migration`, `generated`, and `ignored`. States are `mapped_current`,
`mapped_stale`, `unmapped_operational`, `intentionally_unmapped`,
`orphaned_catalog_reference`, `missing_source`, `ambiguous_mapping`,
`duplicate_mapping`, and `source_changed_since_import`. The domain resolver is
the only implementation of this vocabulary; Markdown dry-run, REST, and MCP
project it rather than maintaining separate rules.

An identical normalized inventory has the same digest regardless of collector
row order, database row order, mapping order, or collection timestamp. A new
semantic snapshot becomes current by `collected_at`, with digest as the stable
tie-breaker. Both collectors share one current snapshot. They retain prior
entries missing from their input as `missing_source`, including entries from
other inventories. They keep their entry fingerprints and mapping evidence
but disappear from the `mapped` view. For an omitted source the Markdown
collector retains its last observation time; the manifest collector uses its
new collection time. The aggregate fingerprint for either represents an empty
set of present entries. Earlier snapshots are unchanged. Source content itself
is not retained.

The recorder batches entry inserts, then writes the mappings against the
generated entry IDs in the same transaction. A failure rolls back the entire
snapshot. Replaying the current digest inserts no rows.

## Trust and authorization boundary

Only the explicit offline collectors open declared source files:
`blockwart-import-markdown` opens the selected inventory (default `TOOLS.md`), and
`blockwart-source-coverage` hashes the exact closed source set declared by a
reviewed manifest. Their record operations are separate from catalog apply.
API, MCP, UI, and other runtime requests read only the recorded snapshot and
referenced catalog rows; they do not crawl a workspace, open source URIs, or
persist a refreshed result. See [Reviewed Knowledge source
coverage](source-coverage-manifest.md) for the generic collector contract.

The ordinary `mapped` projection removes mappings without object `read`
permission before state resolution. Entries left without a visible mapping are
omitted. Thus hidden object existence cannot affect ordinary details, states,
counts, response digests, cursors, or errors. Source-only facts have no object
ACL: only the explicit existing platform `admin` authority may request
`scope=all`. That platform role does not bypass catalog ACLs: concealed existing
mappings remain absent, while missing targets and entries without object edges
use the source-only authority.

Authorization and exact filters precede summary/count calculation. The summary,
snapshot counts, optional total, and every paginated detail page therefore
describe the same authorized filtered set. Coverage cursors bind principal and
effective policy, normalized filters, scope, direction, page size, ordering,
and the authorized projection digest.

The catalog-wide attention view reuses the same authorized resolver through one
shared seam and consumes only the object-scoped `mapped` projection. Source-only
facts stay behind the platform-admin `scope=all` boundary and never reach it.
Its collection state is based on authorized mapped evidence and exposes no
global snapshot timestamp. When no snapshot has been recorded, attention
reports an explicit "not collected" state rather than zero coverage problems.
`mapped_stale` is reported there as object provenance, not a second time as
coverage. See [Needs attention](attention.md).

## Lifecycle

1. [Preview the Markdown inventory](markdown-import.md#dry-run) with any
   required Network mapping and without `--apply` or `--record-coverage`.
   The preview cannot check the live catalog or previous mappings.
2. Run it again with the reviewed inputs, database URL, and
   [`--record-coverage`](markdown-import.md#record-coverage) to persist only
   the snapshot.
3. Query `GET /api/v1/source-coverage` or
   `blockwart.get_source_coverage`; use `scope=all` only from a platform-admin
   principal when source-only gaps are required.
4. Re-collect to observe changes. Runtime requests never refresh the snapshot
   implicitly. Recording an observation is not the same as accepting a new
   import fingerprint.

See [inventory columns](markdown-import.md#inventory-columns),
[REST pagination](api-v1.md), [MCP](mcp.md) and
[object provenance](provenance.md#source-coverage-is-a-separate-registry).

## Handling import drift

For a given source URI and entry ID, the Markdown collector can fill an
unmapped gap but **never replaces an existing mapping or its imported
fingerprint**. Markdown `--apply` does not write coverage. An edited row can
therefore remain `source_changed_since_import` after apply and re-collection,
including in Needs attention for visible mapped entries.

1. Compare the source with the reviewed original and all mapped objects,
   including any derived service. For an unintended edit, restore the original
   row, reconcile the catalog if necessary and record the full inventory again.
   The drift clears when the row fingerprint matches every imported fingerprint.
2. For an intended change, verify the import separately. There is no Markdown
   command to accept a new baseline for that key. To manage baselines explicitly,
   consider a [complete reviewed manifest](source-coverage-manifest.md#version-1-manifest)
   for subsequent collections. First check whether the URI and entry ID meet
   the manifest rules. The Markdown default `workspace://TOOLS.md` does not.
   A different URI or ID starts a new identity and leaves the omitted old
   one as `missing_source`.
3. If switching to the manifest collector, supply the current `entry_fingerprint`
   as `imported_entry_fingerprint` only for mappings verified against that
   version. Review the dry-run states and follow the
   [record gates](source-coverage-manifest.md#explicit-record-gates).
   The collectors compute different fingerprints; switching back to Markdown
   can show drift again. Do not edit snapshot tables to clear a warning.
