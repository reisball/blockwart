# Preparing the 0.3 graph database

**Scope: [0.3.0 in development](../CHANGELOG.md#unreleased).** An existing
0.3 graph here means a database created by an earlier development build.
For v0.2.0, [prepare a separate 0034 working copy](#prepare-a-0034-working-copy)
before importing. Never upgrade the original in place.
[Reconcile retired catalog decisions](retiring-catalog-decisions.md)
with the previous writer before freezing the import source.

This offline operation prepares a dedicated PostgreSQL target. It is not
called by server startup or a normal schema upgrade. It does **not** switch
traffic, change the application configuration, move external data or provide
a downgrade. See the [graph contract](graph-contract.md). Do not point the
0.2 application at the converted database. Runtime cutover is a separate step.

For a comparison of starting states and the **proposed** first successor,
see the [installed graph upgrade contract](graph-upgrade-contract.md)
([Deutsch](graph-upgrade-contract.de.md)).

## Fresh installation versus import

For a **new** catalog, point `BLOCKWART_DATABASE_URL` at a dedicated empty
PostgreSQL database and explicitly run `blockwart-db upgrade`. The base schema
and graph storage commit together. If installation fails, resolve the cause and
retry on the still-empty database. An already converted database is never
reseeded. The server start command does not initialize PostgreSQL.
Complete principal and owner setup before opening traffic.

Do **not** use this command to convert an existing 0.2 database. The legacy
revision marker alone does not establish that graph storage is present.
Use the verified offline workflow below instead. A separately prepared import
target is not a ready application database.

## Upgrading an existing 0.3 graph

For any earlier development graph at 0034, pause writers, take
and [verify a full backup](deployment.md#backup-and-forward-recovery), and
rehearse on an isolated restoration. With `BLOCKWART_DATABASE_URL` pointing
at the intended graph, run **`blockwart-db upgrade`** as the schema owner.
It verifies the registry and base revision and, if absent, adds the empty
`project_research_links` table, indexes and triggers in one transaction.
The research-link extension itself does not rewrite records or history.
For a [reconciled generation 1](retiring-catalog-decisions.md#which-operation-to-run)
or a known generation 2 registry (before #778 or installed fresh with it),
the same transaction updates declarations and repins objects, relationships
and project records to generation 3. It does not populate missing household
data. Do not edit declarations or version pins by hand. A failure rolls
back the transaction. Resolve the cause before retrying. Repeating the command
preserves any links. Both the upgrade and the release target probe check the
existing table layout, both history foreign keys, the partial unique index
for task creation and the active instance and immutability triggers. An
incomplete installation fails verification; it is not an absent extension
and is not repaired automatically.

The Alembic revision stays at `20261223_0034`. A successful `blockwart-db check`
does **not** prove registry compatibility. Start the new image on the isolated
copy with pollers disabled and verify `/api/health/ready`, including the graph
check. An old registry can prevent startup with `graph_migration_required`.
Graph readiness alone does not establish research-link installation. Check for the table
with `SELECT to_regclass('project_research_links') IS NOT NULL;` on the
application search path. Confirm the upgrade before enabling link writes.
A successful candidate rehearsal upgrades only the candidate copy.

Keep the pre-upgrade backup. For rollback before writes resume, restore it
with the matching application version. After new writes, use forward recovery.
Full PostgreSQL backups include the links. Knowledge Apply data-only archives
are bound to their original table set: do not use a pre-extension archive
against an upgraded graph or vice versa.

**Privacy warning for [citation reviews](project-research-links.md#review-a-single-use):**
Even without a schema change, do not roll back the application alone after
a review has been saved. Older code does not filter private `citation_review`
events out of the destination record’s event history. It can expose the source
project instance and record IDs to readers who have access only to the
destination. Never run such a version against a database containing these
events. A rollback requires the paired database backup from before review
writes, restored before starting the older code. To preserve subsequent
writes, recover forward instead.

## Check the legacy source revision

Check a verified copy with `SELECT version_num FROM alembic_version;`.
Require exactly one revision and its matching standard pre-graph schema:

- `20261023_0030` (v0.2.0), `20261026_0031`, `20261028_0032` or
  `20261111_0033`: [prepare a working copy](#prepare-a-0034-working-copy) first.
- `20261223_0034`: skip preparation and [prepare independent copies](#prepare-independent-copies)
  for the graph import. If graph storage already exists, use the
  [installed graph procedure](#upgrading-an-existing-03-graph) instead.
- Anything else: stop and retain the original, verified backup and matching
  application. Never edit the marker, stamp a revision or run Alembic directly.

## Prepare a 0034 working copy

This extra step is **only for 0030–0033**. First rehearse on disposable copies.
Stop all writers, freeze the inputs and separately protect configuration,
keys and the external Safe as described [below](#prepare-independent-copies).
Keep the original backup and matching application for recovery.

Use three **distinct databases of the same kind at the same old revision**.
Set the following environment variables for the preparation process only.
Use read-only access for the first two. Verify the identities before applying;
the last one must be a disposable working restore, never the running catalog.

| Variable | SQLite | PostgreSQL |
| --- | --- | --- |
| `BLOCKWART_MIGRATION_SOURCE_URL` | Frozen original file | Frozen original database |
| `BLOCKWART_MIGRATION_BACKUP_URL` | Independent SQLite backup | Independent restore of the full dump |
| `BLOCKWART_MIGRATION_TARGET_URL` | Separate existing working copy, plain `sqlite:////absolute/path` URL without options | Second full restore, owned by the migration role |

Create SQLite copies with the SQLite backup API, not by copying a live file.
Use distinct PostgreSQL database names, even on different clusters. Preserve
sequences, constraints and triggers. Preparation checks the PostgreSQL
auto-increment sequences against the source, including `last_value` and
`is_called`. Provide enough space for table rebuilds.

1. Run `blockwart-db prepare-legacy` with no arguments. Require `ready`,
   inspect `from_revision`, `to_revision` and the original table counts.
   This compares all application rows across the three databases, not just
   counts. It does not test write permissions or reserve the target.
2. With those inputs still frozen, run `blockwart-db prepare-legacy --apply`.
   It repeats the checks, runs the packaged migrations through 0034 on the
   working restore only, then verifies its layout and contents before commit.
   Before 0033 there was no `safe_operations` table: the new table must be
   empty. Existing operation receipts must be retained. Require `prepared`.
   On failure or an uncertain outcome, keep the evidence and start preparation
   again with a fresh working restore from the original backup. Do not reuse a
   partially prepared database or change its revision manually.
3. **Change all three URLs for the import phase.** Freeze the prepared 0034
   copy as the new source. Make a **new** independent backup of it. For
   SQLite use a new empty PostgreSQL target and `prepare-import`; for
   PostgreSQL use two fresh restores of the prepared dump as backup and
   target. Never mix revisions or overwrite the original recovery set.

A nonzero exit means stop. For `database_prepare_legacy_error`, check the
revision, layout and identity of all three inputs. `invalid_working_copy`
requires a plain SQLite file URL. For `backup_mismatch` or `target_mismatch`,
verify the rows and sequence state, then restore again from the frozen source.
For `preparation_failed`, check disk space, access and locks privately; do
not put connection URLs in incident reports.

Preparation produces **no graph** and does not check all target domain rules.
Continue with the normal offline import below. Only `migrate-graph` performs
the SQLite endpoint reconstruction and graph conversion.

## Prepare independent copies

In this section **source** means a frozen pre-graph database at 0034,
including the prepared working copy if you started below 0034.

1. Rehearse on disposable copies first. Use a dedicated Blockwart database
   with the [required source revision](#check-the-legacy-source-revision)
   and standard schema. Resolve malformed records in the source application.
2. Stop writes, including workers, integrations and monitoring jobs. Keep
   all inputs frozen until cutover. The command checks a consistent view of
   each input; it cannot stop other writers or compare changes made later.
3. Create and keep an independent backup. Treat all copies like the original:
   use restricted storage, protect credentials and provision space for
   snapshots, the target, generated properties, indexes and transaction logs.
   Database verification covers only the database. Independently back up and
   check external files, configuration, keys and any external secret store.
4. Choose **one** path. Supply the connection URLs through the process
   environment, not command-line arguments. Do not reuse the application URL
   implicitly. Use distinct PostgreSQL database names, even on different
   clusters. Use read-only credentials for the source and backup. The target
   needs schema ownership for apply.

### SQLite source

- `BLOCKWART_MIGRATION_SOURCE_URL`: frozen 0034 SQLite file.
- `BLOCKWART_MIGRATION_BACKUP_URL`: an independent, complete SQLite backup
  made using the SQLite backup API. Never copy just the main file of a running
  WAL database. The source and backup must not refer to the same file.
- `BLOCKWART_MIGRATION_TARGET_URL`: a dedicated empty PostgreSQL database.
  Run `blockwart-db prepare-import` once with this variable set. It creates
  the 0034 staging schema without graph storage or user data. It refuses
  nonempty schemas and never falls back to the application URL. If the
  subsequent transfer fails, retry `migrate-graph`, not `prepare-import`.

### PostgreSQL source

- `BLOCKWART_MIGRATION_SOURCE_URL`: frozen 0034 PostgreSQL database.
- `BLOCKWART_MIGRATION_BACKUP_URL`: a separate restoration of a verified
  dump of that source. This is a database URL, not a path to a dump.
- `BLOCKWART_MIGRATION_TARGET_URL`: another full restoration of the same
  dump, with the original constraints, triggers, sequences and data.
  Never upgrade the original in place.

On a restored or already migrated target, the inspection role needs read
access to the generated-ID sequences. Both preview and apply check that each
ascending sequence can issue an ID above the largest stored ID. A sequence
may be ahead; its next value need not be consecutive. Inspection reads
sequence state without consuming or resetting values.

## Verify and apply

Run `blockwart-db migrate-graph` first. The default is read-only. Check the
reported source backend, per-table counts and readiness. The additional
`counts.unbound_legacy_audit` is a **subset** of `audit_events`, not another
table. It counts events lacking verifiable instance evidence. Evidence can be a matching
network endpoint instance pair, a project record UUID with its owning
live project instance, or a comment or credential operation receipt matching
the original object instance and event metadata. For record saves, `version` is the
record revision, so edits count just like the initial save.
A public ID alone is insufficient, even
if it currently exists. Compare this number before and after the migration.
The command checks the subset against the backup and the populated target,
as well as comparing every original event in full. After installation and
on retries it also checks each stored anchor and peer list against the frozen
source evidence. Both fields must remain null for unbound events. It never
rewrites history.

SQLite source and backup values must both pass the same lossless transfer
checks before the target is changed. In legacy knowledge lists free-form
prose is retained, not resolved as an object. Typed links are checked; a bare
object ID in a list is ambiguous and must be clarified before proceeding.
An empty optional workspace credential reference means no link, as in 0.2.
Treat every error as
a stop condition. This check is not a reservation or proof that DDL, available
space and all PostgreSQL conversions will succeed.

Run `blockwart-db migrate-graph --apply` only with the inputs still frozen.
It repeats verification, locks the target, imports SQLite rows if needed,
installs the graph storage and verifies the result before committing one
target transaction. Source properties remain authoritative; JSONB projections
are generated, not separately editable. The comparison includes primary keys,
links, revisions, grants, project history, reference metadata and audit rows.
The frozen source and backup must match, including the original JSON text.
Reports do not include row contents or connection strings.

### Missing legacy access endpoints (SQLite only)

Some earlier readers derived a listener from an access method's inline
`endpoint` URL without storing the declaration in `endpoints`. If a stored
`endpoint_id` is missing from the declarations, the importer replays listener
generation in source order. Each affected method must supply a URL and resolve
to its original ID. A listener shared by multiple methods is added only once.
A duplicate URL does not free a declaration's explicit or derived ID for
another listener. Unresolved or conflicting bindings still fail validation.
Do not remove IDs or run a catalog-wide normalization to force the import.

When present, `counts.restored_access_endpoints` counts added declarations,
not objects. Check this count in the dry run and again after applying. Neither
input is edited: a temporary view adds only the missing declarations. Existing
listeners, access methods, unrelated fields and revisions are retained.
The affected JSON text may be compacted. Verification and reruns compare the
target against the exact projected text, not just parsed object equivalence;
all other JSON text must match the source unchanged. PostgreSQL source
databases do not use this conversion.

## Reading a failed check

Stop on a nonzero exit. The CLI writes a stable error code to stderr. For
example, this identifies the **second** entry on the owning object, not the
rejected reference or its target:

~~~text
database_migrate_graph_error=invalid_source stage=catalog_identity_and_references object_id=guide field=data.related_assets[1]
~~~

- `invalid_source`: inspect the frozen source at the reported stage.
  `catalog_nodes_and_relationships` checks stored node types and the edge
  collection; `catalog_identity_and_references` checks identities, revisions
  and catalog links; `project_records_and_history` checks workspaces and
  their history. Where safe, `object_id` and `field` identify a declared
  reference, with zero-based list indices. A workspace path can include a
  validated record UUID. A collection, invalid identifier or history error
  may have no safe location. Review that stage in the source application.
  Confirm the intended kind and target before correcting any ambiguous link;
  the importer never guesses. Freeze again, make a new backup and prepare a
  fresh target after changes.
- `backup_mismatch`: the independent copy differs. Check the selected
  databases and any listed tables. Keep writers stopped and verify a new
  backup against the frozen source before retrying.
- `target_not_empty`: the SQLite import requires an empty staging target.
  Check the destination and prepare a new, dedicated one. Do not clear or
  overwrite the existing database.
- `target_mismatch`: check the listed tables in the offline target, including
  generated-ID sequence positions and, on retries, stored audit bindings.
  Verify the restore procedure and prepare a fresh target rather than
  advancing sequences or rewriting history during inspection.
- `migration_failed`: the coordinator could not safely report more detail
  (for example a connection or installation failure). `failed` is the
  outer CLI fallback for unexpected command failures. Check reachability,
  permissions, locks and free space privately. Keep the target offline and
  rerun the read-only check before another apply, especially if commit
  status is uncertain.

| Additional code | What to check before retrying |
| --- | --- |
| `invalid_arguments`, `missing_urls`, `missing_database` | Set all three [migration URLs](#prepare-independent-copies) in the environment. Use only `blockwart-db migrate-graph` for preview. |
| `unsupported_backend` | Source and backup must use the same backend (SQLite or PostgreSQL); the target must be PostgreSQL. |
| `distinct_databases_required` | Use different SQLite files for source and backup, and distinct PostgreSQL database names even across clusters. |
| `unsupported_revision` | [Check the revision](#check-the-legacy-source-revision). For 0030–0033 use `prepare-legacy` on a separate restore first. Graph import requires all three inputs at `20261223_0034`. Never edit a revision marker. |
| `unexpected_schema`, `unexpected_columns` | Check the selected databases, search paths, table sets and columns of the listed tables against the expected layout. Recover a verified copy, not a hand-edited schema. |
| `invalid_sqlite`, `invalid_foreign_key` | Check both SQLite copies for integrity or foreign key failures. Recover an intact source and verify a new backup. |
| `invalid_sqlite_value`, `invalid_json` | Inspect the listed tables for values that cannot transfer losslessly or invalid JSON, including duplicate keys. After a source correction, freeze again, back up and prepare a fresh target. |
| `verification_failed` | Data or audit evidence did not match during verification. Keep the target offline, investigate the listed tables against the frozen inputs and repeat preview on a fresh target. |

### Fehlerbehebung auf Deutsch

Bei einem Fehler die Migration anhalten und das Ziel offline lassen.

- `invalid_source`: `stage` grenzt die Prüfung auf Knoten und Beziehungen
  (`catalog_nodes_and_relationships`), Identitäten und Verweise
  (`catalog_identity_and_references`) oder Projektdaten und Verlauf
  (`project_records_and_history`) ein. Soweit sicher, nennen `object_id`
  und `field` das betroffene Objekt und Feld. Listen beginnen bei Index 0.
  Andernfalls den angegebenen Bereich in der Quellanwendung prüfen.
  Mehrdeutige Verweise nicht erraten. Nach einer bestätigten Korrektur
  Schreibzugriffe wieder anhalten, neu sichern und ein frisches Ziel vorbereiten.
- `backup_mismatch`: Auswahl der Datenbanken und genannte Tabellen prüfen.
  Eine neue Sicherung der unveränderten Quelle verifizieren.
- `target_not_empty`: Für den SQLite-Import ein eigenes, leeres Ziel
  vorbereiten. Die vorhandene Datenbank nicht leeren oder überschreiben.
- `target_mismatch`: Die genannten Tabellen im Offline-Ziel prüfen, auch
  die Sequenzstände für automatisch vergebene IDs und bei Wiederholungen
  die gespeicherten Zuordnungen der Auditereignisse. Wiederherstellung
  prüfen und ein frisches Ziel vorbereiten. Sequenzen nicht von Hand
  weitersetzen und die Historie nicht umschreiben.
- `migration_failed` oder `failed`: Verbindung, Rechte, Sperren und freien
  Speicherplatz in geschützter Umgebung prüfen. Vor einem weiteren Versuch
  die Prüfung ohne `--apply` wiederholen.

| Weiterer Fehlercode | Prüfung vor dem nächsten Versuch |
| --- | --- |
| `invalid_arguments`, `missing_urls`, `missing_database` | Alle drei [Migrations-URLs](#prepare-independent-copies) in der Umgebung setzen. Zur Vorschau nur `blockwart-db migrate-graph` ausführen. |
| `unsupported_backend` | Quelle und Sicherung müssen dasselbe Datenbanksystem nutzen (SQLite oder PostgreSQL), das Ziel PostgreSQL. |
| `distinct_databases_required` | Für SQLite zwei verschiedene Dateien verwenden. PostgreSQL-Datenbanken auch über Cluster hinweg unterschiedlich benennen. |
| `unsupported_revision` | [Revision prüfen](#check-the-legacy-source-revision): Alle drei Eingaben benötigen genau `20261223_0034`. Bei 0030–0033 zuerst [eine Arbeitskopie vorbereiten](#prepare-a-0034-working-copy). Die Markierung nicht ändern. |
| `unexpected_schema`, `unexpected_columns` | Datenbanken, Suchpfade, Tabellen und Spalten der genannten Tabellen prüfen. Eine verifizierte Kopie wiederherstellen, nicht das Schema von Hand ändern. |
| `invalid_sqlite`, `invalid_foreign_key` | Beide SQLite-Kopien auf Integritäts- oder Fremdschlüsselfehler prüfen. Eine intakte Quelle wiederherstellen und neu sichern. |
| `invalid_sqlite_value`, `invalid_json` | Genannte Tabellen auf nicht verlustfrei übertragbare Werte oder ungültiges JSON einschließlich doppelter Schlüssel prüfen. Nach einer Korrektur der Quelle Schreibzugriffe wieder anhalten, neu sichern und ein frisches Ziel vorbereiten. |
| `verification_failed` | Daten oder Auditnachweise stimmen nicht überein. Ziel offline lassen, genannte Tabellen mit den unveränderten Eingaben abgleichen und die Vorschau auf einem frischen Ziel wiederholen. |

## Interrupted or repeated execution

On failure, keep the target offline. A failed transaction leaves no partial
import. If the connection dropped at commit, do not assume failure: run the
read-only check with the same three inputs. A matching completed target reports
`already_migrated`; applying again does not recopy it. A mismatch stops the
operation. The new table is target-only and initially empty; even a new link
alone invalidates a repeat comparison. An older matching graph without that
table remains unchanged on retry; use the explicit graph upgrade above.
Investigate discrepancies rather than overwriting the target. For a new attempt
after changing source data, make a new backup and prepare a fresh target.
Never merge two installations by rerunning this command.

Before reopening writes, independently reconcile counts, test reads, permissions,
relationships and audit history with the target build. Use the
[read-only network path coverage checklist](network-paths.md#post-upgrade-coverage-checklist)
for approved source/destination pairs: physical links do not become routes.
Check backup and restore of the new target and verify any external dependencies.
Only then switch the application to that target. Retain the protected backup
according to the installation's policy. After new writes, recover forward from
PostgreSQL backups and logs. There is no reverse conversion to SQLite.
