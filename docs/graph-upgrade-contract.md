# Upgrading an installed PostgreSQL graph

[Deutsch](graph-upgrade-contract.de.md) · [Current migration runbook](graph-migration.md)

These instructions cover [0.3.0 development builds](../CHANGELOG.md#unreleased).
The published v0.2.0 stops at 0030. For 0030 through 0033,
[prepare a working copy at 0034](graph-migration.md#prepare-a-0034-working-copy)
first. Preparation does not install a graph.

**Decision:** keep the legacy import boundary fixed at `20261223_0034`
(0034). Today this is also the single packaged Alembic head. These are
different responsibilities: changing the import revision to follow a new head
would run graph-dependent migrations before the graph exists. The successor
below is a **proposal**, not a shipping migration or a new command.

## Choose the starting state

For an installed generation-1 graph, [reconcile retired catalog
decisions](retiring-catalog-decisions.md) first. The explicit upgrade
transitions a known clean generation 1 or 2 registry to generation 3 at
0034, with or without research links. Generation 2 includes both the
pre-household declarations and the fresh-install definitions from #778.
Unknown or mixed definitions abort the transaction, as does a stored node
pin that no longer matches its properties. For example, reconcile a project
or runbook using `publications` as an extension on the old build before
upgrading. An unchanged Alembic
head does **not** establish application compatibility: rehearse the upgrade
and verify the actual candidate's `/api/health/ready` on the isolated copy.

Confirm database identity, search path and provenance first. Use a dedicated
PostgreSQL target and its schema owner. For installation, upgrade and checks,
set `BLOCKWART_DATABASE_URL` explicitly. For imports, use only the separate
[source, backup and target URLs](graph-migration.md#prepare-independent-copies).

A **graph** requires graph storage with the expected type registry. **Links**
require the `project_research_links` extension, not a row in it. On every
existing graph, stop writers, take a [full backup and verify a separate
restore](deployment.md#backup-and-forward-recovery), then rehearse on that
restore before touching the intended target. Keep the backup and matching
application. A data-only archive is not a substitute.

| Starting state | Explicit action today | Required result today |
| --- | --- | --- |
| New, confirmed empty target | `blockwart-db upgrade`; no prior catalog to back up | 0034, graph and links in one commit |
| Pre-graph SQLite or PostgreSQL at 0030 (v0.2.0) through 0033 | [Prepare a separate working restore](graph-migration.md#prepare-a-0034-working-copy) with `blockwart-db prepare-legacy`, then `--apply` | Verified 0034 copy without graph. Keep the original and backup; use a new backup and target for import |
| Frozen pre-graph SQLite source at 0034 | Verify an independent SQLite backup. On an empty PostgreSQL target run `blockwart-db prepare-import` once | 0034 staging only, **no graph**; continue with import |
| Staged SQLite transfer or frozen pre-graph PostgreSQL source at 0034 | For PostgreSQL use two distinct full restores as backup and target. For either path run `blockwart-db migrate-graph`, review the report, then `blockwart-db migrate-graph --apply` | New conversion: 0034, graph and empty links. Recheck with the same frozen inputs before any further changes |
| Installed 0034 graph without links | `blockwart-db upgrade` | Still 0034; validate registry, add empty links with indexes and triggers |
| Installed 0034 graph with links | `blockwart-db upgrade` | Still 0034; validate registry and link layout, retain existing links and history |
| Unexpected, missing or multiple revisions on an existing catalog, ambiguous origin or invalid layout | Stop. Preserve evidence and backups; identify a supported source procedure or recover a verified copy | No repair, overwrite, downgrade or change of marker |

Never convert a legacy source in place. A matching `already_migrated` retry
does not add missing links. Finish [import verification](graph-migration.md#interrupted-or-repeated-execution)
at 0034; treat the result as an installed graph thereafter.

## Proposed first successor

Only a future package implementing this contract would advance to its single
new head via an explicit **`blockwart-db upgrade`**. Keep the old service
offline throughout. Never run raw Alembic upgrades, stamp or edit markers.

1. For a fresh install, build 0034 first and install graph storage including
   links. For an existing 0034 graph, check the registry and validate the
   link layout or install the absent extension. Never infer a graph from
   0034 alone. Keep import preparation and conversion pinned to 0034.
2. On the same PostgreSQL connection, in the same transaction, run the
   successor via Alembic. Verify the exact new head, registry, links and
   new capability before commit. At that head, repeat verification only.
   Reject any other revision or missing required capability. Do not repair
   partial states by guessing.
3. On interruption keep traffic off. If commit is uncertain, reconnect and
   inspect revision **and** capabilities. Retry the explicit command only
   from a confirmed unchanged starting state after resolving the cause;
   a complete new state needs verification, not replay. Otherwise stop.
   Before writes resume, recovery can use the verified pre-upgrade backup
   with its matching build; after writes resume, recover forward.

## Compatibility and evidence

Today `blockwart-db check` compares revisions; [readiness](deployment.md#liveness-and-readiness)
also checks the registry, write access and ownership, **not links**. The
[release target gate](release-workflow.md#target-compatibility-and-explicit-upgrade)
checks the actual target's revision and link layout before cutover. Upgrading
a candidate copy proves nothing about the target's upgrade status. Startup
and release never migrate that target automatically.

Before shipping a successor, align installation, the packaged head, release
`expected_schema_revision`, wheel/container smoke expectations and database
checks. Require the same head and capabilities on the upgraded copy and the
actual target, including a read-only target check for the new capability.
Do not start the old build against a new head. Check integrity and owners
with `blockwart-db integrity` and `blockwart-db owners`, reconcile history and
require readiness before traffic.

With the [disposable PostgreSQL prerequisites](ci.md#disposable-postgresql-prerequisite),
run `python -m pytest -q tests/test_graph_upgrade_contract.py`. The test adds
an index on link creation time only in a temporary Alembic tree. It exercises
fresh setup, offline import, both restored graph layouts, interruption before
commit, retry, repeat, missing index and an unrelated head. It does not test
a production successor, a server crash or a live cutover.
