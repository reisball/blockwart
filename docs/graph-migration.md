# Preparing the 0.3 graph database

This offline operation prepares a dedicated PostgreSQL target. It is not
called by the 0.2 server or by a normal schema upgrade. It does **not** switch
traffic, change the application configuration, move external data or provide
a downgrade. See the [graph contract](graph-contract.md). Do not point the
0.2 application at the converted database. Runtime cutover is a separate step.

## Fresh installation versus import

For a **new** catalog, point `BLOCKWART_DATABASE_URL` at a dedicated empty
PostgreSQL database and explicitly run `blockwart-db upgrade`. The base schema
and graph storage commit together. If installation fails, resolve the cause and
retry on the still-empty database. An already converted database is checked,
not reseeded. The server start command does not initialize PostgreSQL.
Complete principal and owner setup before opening traffic.

Do **not** use this command to convert an existing 0.2 database. The legacy
revision marker alone does not establish that graph storage is present.
Use the verified offline workflow below instead. A separately prepared import
target is not a ready application database.

## Prepare independent copies

1. Rehearse on disposable copies first. The input must be a dedicated Blockwart
   database at Alembic revision `20261223_0034`. Upgrade older sources with
   their supported procedures before this operation. Use trusted standard
   schemas and resolve malformed records in the source application. Do not
   adjust the revision marker by hand.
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

- `BLOCKWART_MIGRATION_SOURCE_URL`: original SQLite file.
- `BLOCKWART_MIGRATION_BACKUP_URL`: an independent, complete SQLite backup
  made using the SQLite backup API. Never copy just the main file of a running
  WAL database. The source and backup must not refer to the same file.
- `BLOCKWART_MIGRATION_TARGET_URL`: a dedicated empty PostgreSQL database.
  Run `blockwart-db prepare-import` once with this variable set. It creates
  the 0034 staging schema without graph storage or user data. It refuses
  nonempty schemas and never falls back to the application URL. If the
  subsequent transfer fails, retry `migrate-graph`, not `prepare-import`.

### PostgreSQL source

- `BLOCKWART_MIGRATION_SOURCE_URL`: frozen original PostgreSQL database.
- `BLOCKWART_MIGRATION_BACKUP_URL`: a separate restoration of a verified
  dump of that source. This is a database URL, not a path to a dump.
- `BLOCKWART_MIGRATION_TARGET_URL`: another full restoration of the same
  dump, with the original constraints, triggers, sequences and data.
  Never upgrade the original in place.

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
as well as comparing every original event in full. It never rewrites history.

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
It compares original JSON text, not just parsed object equivalence.
Reports do not include row contents or connection strings.

## Interrupted or repeated execution

On failure, keep the target offline. A failed transaction leaves no partial
import. If the connection dropped at commit, do not assume failure: run the
read-only check with the same three inputs. A matching completed target reports
`already_migrated`; applying again does not recopy it. A mismatch stops the
operation. Investigate it rather than overwriting the target. For a new attempt
after changing source data, make a new backup and prepare a fresh target.
Never merge two installations by rerunning this command.

Before reopening writes, independently reconcile counts, test reads, permissions,
relationships and audit history with the 0.3 application, check backup and
restore of the new target, and verify any external dependencies. Only then
switch the application to that target. Retain the protected backup according
to the installation's policy. After new writes, recover forward from PostgreSQL
backups and logs. There is no reverse conversion to SQLite.
