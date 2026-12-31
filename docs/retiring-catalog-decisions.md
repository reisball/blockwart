# Retiring catalog decisions

**Breaking change in 0.3 development.** The standalone catalog kind
`decision` and the top-level `data.related_decisions` link are no longer
supported. This also removes the old catalog filter parameters
`decision_status` and `applies_to` and the `blockwart-db decisions` command.
Runbook scope (`data.applies_to`) and project relationships are unaffected.
[Project workspace](projects.md) decision items (`DEC`), project chronology
entries, prior revisions, audit events and ordinary comments are not catalog
decisions. Do not remove them.

## Before changing binaries

1. Stop other writers. Preserve the matching old application, configuration
   and a [complete backup](deployment.md#backup-and-forward-recovery). Verify
   a separate restore, including any external storage. Rehearse on an
   isolated copy, never on the only original.
2. With the **previous** compatible application and an authorized operator
   with complete visibility, inventory standalone decisions in all states,
   their grants, comments, history, supersession chains, links in both
   directions, project record references and source mappings. Partial
   search results do not prove absence.
3. Agree on retention with each owner. For example, copy the substance and
   rationale into an appropriate project item **only** if its readers are
   authorized; otherwise keep it in a restricted archive. A new item has a
   different identity, history and permissions. Keep an access-controlled
   crosswalk and the original backup. Check the content and effective access
   independently before removing anything.
4. Only with explicit approval, use the old writer and its normal concurrency
   checks to resolve links and remove the retired objects on the working copy.
   Remove the top-level key, even when its value is empty. Update current
   project records, imports, seed files and clients. Never rewrite historical
   versions, assume a new owner or bypass a blocked deletion. If the old
   writer cannot express a required change, **stop** and retain the old
   deployment until a reviewed transfer is available.
5. Freeze that reconciled copy and take a new independently verified backup.
   Retain the original separately. Use the same frozen inputs throughout
   migration. A preflight refusal is not permission to discard data.

## Saved UI layouts

For a configured `BLOCKWART_SCHEMA_OVERRIDES_PATH`, keep the original file
with the old build. The new build reads v1 and v2 layouts without changing
the file. It ignores the retired kind's layout and removes the obsolete
`related_decisions` control from saved Project and Runbook layouts in memory.
This affects presentation only, not catalog data. On the isolated copy,
run `blockwart-schema-overrides` to preview changes. To persist them, use
`blockwart-schema-overrides --apply`, which first saves a protected backup
(`.v1.bak` or `.v2.bak`). Verify the remaining layouts and repeat the dry run.
See [schema override migration](internationalization.md).

## Which operation to run

- **New empty PostgreSQL database:** `blockwart-db upgrade` creates the
  current graph directly.
- **Pre-graph SQLite or PostgreSQL (including v0.2.0):** follow the
  [offline preparation and import](graph-migration.md) on independent copies
  after reconciliation. Unresolved data must not be imported as another kind.
- **Earlier installed PostgreSQL development graph at 0034:** with the app
  stopped, use the new package's explicit `blockwart-db upgrade`. This is
  not a startup migration. It recognizes the complete previous registry,
  checks the stored data, replaces the catalog link index definition for
  generation 1, and repins the remaining objects, relationships and project
  records from generation 1 or 2 to 3 in a single transaction. It does not move
  content, change object revisions or advance the Alembic marker.
  `transfer_retired_catalog_entries_with_previous_build` means the previous
  writer is still needed. Unknown declarations, invalid data or a failed
  conversion abort the transaction. Repeating a successful upgrade validates
  the resulting registry without repinning again.

Verify application readiness, integrity, effective access, counts, links,
history and existing project decisions on the new target. A matching Alembic
marker alone is insufficient. Regenerate consumers of the
[API contract](api-v1.md) and check [MCP clients](mcp.md) against the new build.
Keep traffic on the old installation until verification is complete. Before
accepting new writes, rollback means restoring the matching software **and**
verified pre-change database and storage, not running the old binary on
generation 3. After new writes, preserve them and recover forward.
