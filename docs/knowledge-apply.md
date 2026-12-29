# Reviewed Knowledge apply and rollback

`blockwart-knowledge-apply` is the offline, explicitly mutating companion to
the write-free [`blockwart-knowledge-plan`](knowledge-planning.md) command. It
does not add an apply flag to the planner and is not exposed by the running
HTTP, UI, or MCP service. Both subcommands require an explicit PostgreSQL URL pointing
to an existing, migrated Blockwart graph. They never initialize an empty
catalog. For an older installation use the separate
[offline migration](graph-migration.md) first. Finish or abandon any pending
old-format recovery **before** migration: a paired rollback is not a schema
downgrade or a reverse transfer to SQLite.

Stop all writers (including workers and login traffic) until verification is
complete. Use a dedicated Blockwart schema, the schema/table owner with
temporary-table privileges and a protected libpq passfile, not a password
in the command line. The database role does not replace the required
Blockwart principal. Provide space for temporary tables, indexes, transaction
logs and an uncompressed local archive. Retain the normal independent
PostgreSQL backup as well: the paired archive contains data, **not** DDL,
roles, sequence positions, external files or secret-store contents.

The command is dry-run-first by construction. A controller must retain the
three independent digests from an apply-ready Phase-A result and supply all of
them to `apply`: `classification_digest`, `target_snapshot_digest`, and
`plan_digest`. Apply reloads the reviewed manifest and sanitized target
snapshot, re-hashes the closed source bundle, verifies the implementation
commit/tree and every schema/planner version, and rebuilds the complete Phase-A
plan. A mismatch or `apply_ready=false` stops before backup or mutation.

## Apply contract

Apply accepts at most **1,000 manifest entries** (including skipped entries),
**500 distinct planned targets** and **1,000 distinct planned relationships**
(including unchanged ones). The planner does not enforce these limits:
`apply_ready=true` can still lead to `apply_batch_too_large`. Split oversized
inventories into separate, complete manifests with disjoint source entries.
Keep dependent changes together or apply prerequisites first. Review each
batch with an up-to-date target snapshot and its own plan digests.

The read-only preflight compares every declared object kind, revision, and
sanitized canonical field with the live catalog and verifies every declared
relationship presence and metadata value. This includes objects referenced
only in candidate data. Comparisons ignore JSON object key order but distinguish
booleans from numbers, including inside arrays. It rejects stale or invalid state,
manual-override drift, missing relationship evidence, unsafe or ACL-shaped
content, incomplete provenance, unresolved classification, source-entry
idempotency conflicts, and relationship-integrity failures. Authorization is
recomputed from the current principal and grant tables. All existing objects in the snapshot,
including data-only references, require `discover` and `write`; creating
a new Runbook, Decision, or Project additionally requires an active global
Catalog Owner. Every denial has the same concealed error.

Only Runbook, Decision, and Project objects may be created. Asset facts may
update an existing asset's explicitly mapped `data.*` fields while preserving
its provenance. Secret values, ACL fields, authors, source timestamps, and
comments are never imported. Every candidate still passes the ordinary
canonical object, provenance, typed-reference, and relationship validators.
Preflight checks the combined supersession graph against stored peers for
all reviewed Decisions and Runbooks, including unchanged targets. A self-link
or cycle through a reviewed target blocks apply before backup.

Before mutation, apply locks all Blockwart tables in one PostgreSQL
transaction (`EXCLUSIVE NOWAIT`; a competing writer gives `catalog_busy`)
and repeats the preflight. It streams each table through PostgreSQL COPY
into a new local ZIP file, loads the archive into temporary tables with
generated columns, checks and indexes, and compares the complete logical
digest with the locked source. The digest covers table and column identities,
all rows, including authentication, audit, revision clocks and graph pins,
but not physical ordering or sequence counters. The current audit's own
digest field is normalized to avoid a circular reference and checked
separately. Never share the archive: it contains sensitive authentication data.

Use an existing directory owned by the user running Apply, not writable by
group or others (prefer mode `0700`), on a filesystem supporting hard links
and fsync. Both the archive and its JSON receipt are synced, published without
overwriting existing files and protected with mode `0400`. Keep the pair
together, and retain the result digests separately.
Preserve files left by a failed attempt. Choose a new backup path for a fresh
attempt only after confirming the first did not commit.

Apply validates all reviewed targets under lock, but skips object writes for
canonically unchanged payloads. Differences in JSON formatting alone never
advance a revision. Creating a relationship can still advance its endpoint
revisions independently of the object change count.

The same transaction checks the planned deltas, owner coverage, comments, and
relationship integrity. It finalizes one bounded audit record using the ID
returned by the insert, even if older records have higher IDs. Audit evidence contains only
digests, counts, IDs, and typed relationship identities. Each identity holds
its endpoint references and relation type plus a domain-separated digest of
canonical metadata; canonical metadata and mapped values are never included.
Document bodies are never included either.

An identical invocation finds the durable batch audit by `plan_digest`, checks
ownership of each `(source_id, entry_id)` pair and the current post-state digest, and
returns `changed=false`, `replayed=true` without a write transaction, audit, or new
backup. The stored classification, target snapshot, source bundle, source count
and change summary must agree with the reviewed plan. The digest covers target revisions and canonical payloads, plus the
presence and metadata of planned edges. Authorization, batch identities,
target owner coverage and relationship integrity are still checked. Unrelated
writes such as login activity do not invalidate replay. The returned
`database_state_digest` is the original apply audit's rollback evidence, not
a fresh snapshot. Reusing a source entry under another plan fails closed.

New audits separate the two IDs with `|`, which neither ID permits. For example,
`ops/net|check` and `ops|net/check` are distinct even across batches. Earlier
slash-separated audits remain readable. An old key with multiple slashes
cannot reveal the original split, so it still blocks any other plan that
would have produced that same old key.

```bash
blockwart-knowledge-apply apply \
  --database-url postgresql+psycopg2:///blockwart \
  --manifest /review/manifest.json \
  --source-root /read-only/source-bundle \
  --target-snapshot /review/target-snapshot.json \
  --expected-classification-digest "$CLASSIFICATION_DIGEST" \
  --expected-target-digest "$TARGET_DIGEST" \
  --expected-plan-digest "$PLAN_DIGEST" \
  --implementation-commit "$IMPLEMENTATION_COMMIT" \
  --implementation-tree "$IMPLEMENTATION_TREE" \
  --principal-id "$CATALOG_OWNER_ID" \
  --backup /protected/backups/knowledge-before.zip
```

### If the Apply result is missing

Keep writers stopped. For `apply`, `database_replaced=false` does **not** rule
out a commit: `apply_evidence_drift` can occur before commit or during readback
afterwards. Check the database for a single `knowledge_apply` audit with the
reviewed `plan_digest` and verify the affected objects and relationships.
Backup files alone do not prove a commit.

If that audit exists and the post-state is intact, repeat the **identical**
Apply command with the original inputs and backup path. Expect `changed=false`
and `replayed=true`. Retain the returned `backup_receipt_digest`,
`post_state_digest` and `database_state_digest` with the plan digest for
rollback. Replay does not prove that the entire database still matches. If the
outcome remains unclear or replay reports drift, investigate before retrying
or resuming writes.

## Explicit paired rollback

Rollback is a different subcommand. It requires the protected receipt, its
independently retained digest, the plan and post-state digests, and the exact
whole-database digest returned by apply. It revalidates the receipt, backup
file mode and content digest, backup integrity, current Catalog Owner, unique
apply audit, current post state, and the whole live database. Any intervening
catalog or audit change prevents rollback. Rollback acquires
the same locks, binds both file digests to the recorded Apply audit, and
rechecks all logical data before changing any rows. It stages the COPY
archive in private temporary tables, removes the additions from this batch,
and restores affected catalog fields and revision clocks. To restore the
exact old revisions, only the `catalog_revision_advance` update trigger is
suspended and re-enabled inside that locked transaction. Graph identity and
foreign-key constraints stay enabled. Sequence numbers are never rewound;
gaps after a rollback or failed write are normal.

The rollback summary counts the object writes and new relationships reversed
from the paired apply. Its evidence lists all reviewed targets and relationships,
including unchanged ones.

The complete pre-Apply logical state must match before a bounded rollback
audit is added. Only then can a single commit publish the result. A fresh
read-only connection checks the final digest and audit. No post-Apply rows
are merged or overwritten. A second rollback fails because the restored
state no longer contains the Apply evidence. For `rollback` only, the legacy
CLI field `database_replaced=false` indicates a pre-commit failure;
`true` means the recovery committed or the commit acknowledgement was lost.
For `true` or `unknown`, keep writers stopped and inspect the database and
audit before any retry. No database or filesystem swap is performed.

```bash
blockwart-knowledge-apply rollback \
  --database-url postgresql+psycopg2:///blockwart \
  --receipt /protected/backups/knowledge-before.zip.receipt.json \
  --expected-receipt-digest "$RECEIPT_DIGEST" \
  --expected-plan-digest "$PLAN_DIGEST" \
  --expected-post-state-digest "$POST_STATE_DIGEST" \
  --expected-database-state-digest "$DATABASE_STATE_DIGEST" \
  --principal-id "$CATALOG_OWNER_ID"
```

Machine contracts are available without opening any database:

```bash
blockwart-knowledge-apply --print-schema apply-result
blockwart-knowledge-apply --print-schema backup-receipt
blockwart-knowledge-apply --print-schema rollback-result
```

This workflow does not change data routing, delete source files, deploy code,
contact the application runtime, or change any other database. Backup
retention and any later routing cutover remain separate reviewed operations.
