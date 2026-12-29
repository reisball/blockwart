# Reviewed Knowledge source coverage

`blockwart-source-coverage` is the offline, dry-run-first collector for a
complete reviewed Knowledge inventory. It records inventory coverage only. It
does not plan or apply catalog objects and it is not a crawler available to the
API, MCP server, UI, or normal runtime requests.

## Version 1 manifest

The v1 manifest is a closed JSON/YAML contract. Print its machine-readable
schema with:

```console
blockwart-source-coverage --print-schema manifest
```

The top-level expected source and entry counts must equal the declared arrays.
Each source belongs to exactly one declared closed directory. At collection
time, the matching direct child files in every closed directory must equal the
declared paths exactly, and every file SHA-256 must match. Files outside those
closed directories are neither crawled nor opened.

Sources use stable sanitized `knowledge://`, `repository://`, or
`workspace://` URIs, never an absolute local path. Use lowercase throughout:
after `://` use `a-z`, digits, `.`, `_`, `-` and `/`, starting and ending with
a letter or digit. Empty, `.` and `..` path segments are forbidden. For example,
`workspace://tools.md` is valid; the Markdown collector's default
`workspace://TOOLS.md` fails with `invalid_manifest`. Changing case creates a
different coverage identity.

Every entry has a stable ID, `present`/`absent` presence, an opaque SHA-256
fingerprint, one controlled classification/intent/reason decision, and either
explicit primary/derived catalog mappings or the explicit `no_catalog_object`
decision. Mapping target kinds and imported entry fingerprints are reviewed
facts. Unknown fields,
duplicate keys and identities, incomplete counts, unstable paths/URIs/IDs,
unclassified decisions, raw secret-shaped values, ACL-shaped data, and
unbounded inputs are rejected.

YAML mappings must have unique keys at every depth, even after expanding
merge keys (`<<`). Knowledge planning, source coverage, Network classification
and Runbook migration share this rule. Each reader keeps its own schema and
diagnostics; the coverage collector also checks input size before parsing.

The public synthetic example is
[`examples/source-coverage/manifest.json`](../examples/source-coverage/manifest.json).
It is intentionally excluded from the catalog and contains no private
instance facts.

## Deterministic dry run

Dry-run is the default and is write-free. Both commands below require an
explicit PostgreSQL URL. Use a URL without credentials in argv and configure
authentication separately, for example through a protected libpq password file:

```console
blockwart-source-coverage \
  --database-url "$BLOCKWART_DATABASE_URL" \
  --manifest reviewed-coverage.json \
  --source-root /path/to/reviewed/source-snapshot \
  --principal-id "$BLOCKWART_PRINCIPAL_ID"
```

JSON is the default output. It contains the canonical manifest and input
digests, normalized source snapshot digest and counts, classification/state/
presence counts, missing targets, ambiguous and duplicate mappings, sanitized
unsafe-finding codes, blockers, semantic no-op status, and complete sanitized
target evidence. Row, source, and mapping order do not affect any digest or
output order. Both record checks compare the complete retained and current
target evidence in object ID order. Reordering entries is harmless; duplicate
IDs, missing targets and changed revisions or fingerprints still fail validation.
Source bytes, excerpts, secret values, private paths, catalog object bodies,
and ACL rows are never printed or stored.

For each mapped entry the manifest supplies the reviewed import baseline.
The collector binds both `entry_fingerprint` and each
`imported_entry_fingerprint` to the same declared file SHA-256 before comparing
them. The snapshot digest therefore also covers the verified file bytes. See
[Handling import drift](source-coverage.md#handling-import-drift) before
switching collectors.

The input digest binds the canonical manifest, exact verified file hashes, and
the previous current coverage snapshot used to create deterministic absent
tombstones. The target evidence digest binds the effective principal, its
policy fingerprint, every mapped target's existence/visibility, expected and
actual kind, revision, and an opaque fingerprint of its exact current catalog
row.

Retain the complete `target_evidence` object as JSON along with all four
digests. For example, when the dry-run result is saved as `coverage-plan.json`:

```console
jq '.target_evidence' coverage-plan.json > reviewed-target-evidence.json
```

## Explicit record gates

**There is one current snapshot, not one per manifest or URI.** Include all
sources that must remain present in the same manifest. Entries omitted from
the new collection, including those from Markdown inventories, become
`missing_source` and disappear from the default `mapped` view. A later Markdown
collection can likewise displace these entries.

Recording is a separate `record` action and requires every retained digest and
the complete evidence document:

```console
blockwart-source-coverage record \
  --database-url "$BLOCKWART_DATABASE_URL" \
  --manifest reviewed-coverage.json \
  --source-root /path/to/reviewed/source-snapshot \
  --principal-id "$BLOCKWART_PRINCIPAL_ID" \
  --target-evidence reviewed-target-evidence.json \
  --expected-manifest-digest "$MANIFEST_DIGEST" \
  --expected-input-digest "$INPUT_DIGEST" \
  --expected-snapshot-digest "$SOURCE_SNAPSHOT_DIGEST" \
  --expected-target-digest "$TARGET_SNAPSHOT_DIGEST"
```

Before opening a write transaction, the command repeats the exact dry-run and
checks all retained evidence. It repeats the check again in the transaction.
Recording fails closed for source or prior-snapshot drift; stale, missing,
concealed, kind-mismatched, incomplete, ambiguous, or duplicate target
evidence; an inactive/missing principal; or any dry-run blocker. Omitted
entries are carried forward with `presence=absent`. A deleted target referenced
only by absent entries stays in the reviewed target evidence but not in
`missing_targets` or the blockers. Any present entry referencing it, even in a
derived mapping, still blocks recording.
New and changed entries continue to use the canonical source-coverage drift
resolver. A semantically changed collection must use a `collected_at` later
than the current snapshot; this prevents equal-time digest tie-breaking from
leaving an older inventory current.

The transaction calls the existing `record_source_snapshot` service and may
write only `source_snapshots`, `source_entries`, and
`source_entry_mappings`. It never mutates catalog objects, relationships,
grants, comments, audit events, runtime state, or Knowledge source files. An
identical normalized snapshot is a semantic no-op.

## Runtime boundary and workflow separation

Only the two explicit offline collectors may open their declared inputs:
`blockwart-import-markdown` for `TOOLS.md`, and
`blockwart-source-coverage` for an exact reviewed manifest source set. REST
`GET /api/v1/source-coverage`, MCP `blockwart.get_source_coverage`, the UI, and
all other runtime requests read only already-recorded sanitized database rows.
They never resolve source URIs or inspect a workspace.

The workflows remain separate:

1. `blockwart-knowledge-plan` classifies and previews potential Knowledge
   catalog changes without writing.
2. `blockwart-knowledge-apply` explicitly applies a reviewed plan and owns its
   object/relationship backup and rollback contract.
3. `blockwart-source-coverage record` records only sanitized coverage facts
   after the catalog state exists and is visible to the effective principal.
4. Any later private instance collection is a separately reviewed operational
   run. It is not part of a public code change or release.

## Backup and recovery

Before a production record operation, follow the
[backup and recovery procedure](deployment.md#backup-and-forward-recovery).
Take a consistent PostgreSQL `pg_dump` or managed snapshot that includes
`source_snapshots`, `source_entries`, and `source_entry_mappings` and their
constraints. Record the backup identifier, database revision, dry-run digests,
and target-evidence digest outside Blockwart.

Recovery restores the database backup using the platform's normal maintenance
procedure, runs `blockwart-db check` and `blockwart-db integrity`, then reruns a
write-free coverage dry run. Do not repair coverage by editing rows manually:
the three tables are an immutable snapshot set with foreign-key and digest
relationships. Because recording does not mutate catalog/runtime data and old
snapshots remain immutable, a semantic replay normally requires no recovery.
