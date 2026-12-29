# Gitea To GitHub Migration Runbook

> **Status:** Completed on 2026-08-02. GitHub `reisball/blockwart` is the
> canonical repository. The validated source snapshot used Gitea `main`
> `8d0bd2fcb097c09f1be8863539ef6527f3745d82` and preserved 114 numbered
> items, 320 comments, 48 target labels, seven attachments, the complete
> `main` history, and the historical `task-070` branch. Gitea remains an
> archived read-only rollback source.

## Archived procedure and evidence

Use the [pre-cleanup runbook](https://github.com/reisball/blockwart/blob/6ac83a4f4f2de344c3f68d89b0a0533f7e0bc28e/docs/github-migration.md),
[exporter](https://github.com/reisball/blockwart/blob/6ac83a4f4f2de344c3f68d89b0a0533f7e0bc28e/scripts/migration/export_gitea.py) and
[offline tests](https://github.com/reisball/blockwart/blob/6ac83a4f4f2de344c3f68d89b0a0533f7e0bc28e/tests/test_gitea_migration_export.py)
together at the [verified revision](https://github.com/reisball/blockwart/actions/runs/52554716134).
These links preserve the procedure, not the private export or its credentials.
The historical tools and duplicate workflow are no longer maintained on the default branch.
See [CI](ci.md) for current verification.
