# Changelog

Notable product changes are recorded here. Versions follow the
[versioning policy](docs/versioning.md); publication does not deploy an instance.

## [Unreleased]

**0.3.0 is in preparation.** These changes are on `main`, not in a published
release. The latest release is [v0.2.0](https://github.com/reisball/blockwart/releases/tag/v0.2.0).

### Breaking changes and upgrade notes

- **Household graph declarations.** Installed development graphs at 0034
  need an [explicit offline upgrade](docs/graph-upgrade-contract.md) to
  generation 3, including fresh databases initialized with #778. Verify
  application readiness on a restored copy; the Alembic head alone is not
  sufficient. ([#779](https://github.com/reisball/blockwart/issues/779))

- **Catalog decisions retired.** Project decisions and chronology remain.
  [Reconcile existing records and links with the old writer](docs/retiring-catalog-decisions.md)
  before importing or upgrading. Installed development graphs need an
  explicit registry upgrade even though the Alembic revision is unchanged.
  ([#769](https://github.com/reisball/blockwart/issues/769))

- **Offline upgrade from v0.2.0.** For SQLite or PostgreSQL at 0030–0033,
  [`blockwart-db prepare-legacy`](docs/graph-migration.md#prepare-a-0034-working-copy)
  verifies a separate working restore against the frozen source and independent
  backup. Only `--apply` upgrades that restore to 0034. Back it up separately
  before the graph import. Do not upgrade the original in place. At cutover,
  [switch scheduled backups and check every MCP client](docs/deployment.md#offline-cutover-from-02).
  After writes resume, recover forward on PostgreSQL.
  ([#435](https://github.com/reisball/blockwart/pull/435), [#439](https://github.com/reisball/blockwart/pull/439), [#744](https://github.com/reisball/blockwart/issues/744))
- The SQLite 0034 graph importer now [restores missing access endpoints](docs/graph-migration.md#missing-legacy-access-endpoints-sqlite-only)
  when the stored URLs reproduce their original IDs. Check the reported count
  before applying; neither the source nor its backup is changed.
- **PostgreSQL is the only runtime database.** For a [new installation](docs/deployment.md#choose-the-database-path-first),
  set `BLOCKWART_DATABASE_URL`, run `blockwart-db upgrade` on an empty
  database and create an owner. Startup checks readiness; it does not
  initialize or convert a catalog. `blockwart-seed` imports now require `--seed FILE`;
  `--summary-only` still works without a file. ([#508](https://github.com/reisball/blockwart/pull/508))
- **Earlier development builds:** if a graph predates research links, pause
  writers, verify a backup and rehearse the [explicit graph upgrade](docs/graph-migration.md#upgrading-an-existing-03-graph).
  Run `blockwart-db upgrade` on the intended graph. The revision stays at
  0034, so readiness alone cannot confirm link support. ([#504](https://github.com/reisball/blockwart/pull/504), [#721](https://github.com/reisball/blockwart/pull/721))
- **Access:** credential-reference metadata permissions no longer expose or
  change the locator. Owners retain control; delegate [content access](docs/auth-rbac.md)
  separately. Check new Owner grants on hosts and systems: the UI now
  preselects the placement subtree. ([#316](https://github.com/reisball/blockwart/pull/316), [#354](https://github.com/reisball/blockwart/pull/354))
- **Clients:** removing or replacing visible links on Projects or
  Runbooks requires [both conditions](docs/api-v1.md#put-apiv1objectsobject_id)
  on preview and update: the ETag and `If-Links-Match` (MCP: `if_links_match`).
  When replacing assets, copy `manual_health` into `health` rather than
  writing back an observed value.
  The public `/docs`, `/redoc` and `/openapi.json` routes are disabled.
  ([#328](https://github.com/reisball/blockwart/pull/328), [#712](https://github.com/reisball/blockwart/pull/712))

### New

- **Inventory and object details.** Select a row to inspect counted sections
  and edit them in place. Compact type icons also appear in topology and graph.
  Open full details from the fixed action bar and return to the same view
  from the full-width overview.
  ([#771](https://github.com/reisball/blockwart/issues/771))

- [Service health evidence](docs/attention.md) shows manual and observed health,
  freshness and effective state together. Fresh opposing healthy/down verdicts
  are flagged, not counted as another incident (#758).
- [Atomic relationship batches](docs/api-v1.md#atomic-relationship-batches)
  preview and apply up to 32 explicit upserts with one revision-bound digest.
  Existing single-edge commands remain available (#759).
- [Compact project triage](docs/projects.md#compact-project-triage) lists next
  actions without long summaries or chronology bodies, with optional byte-bounded
  pages over REST and MCP (#760). Upgrade the API before refreshing MCP clients.

- Page [audit summaries and redacted event parts](docs/audit-event-parts.md),
  set a [client byte budget for MCP batches](docs/mcp.md#fit-a-batch-into-a-client-result-budget)
  and request admin principal metadata without expanding assignments (#746–748).
  Update the API before refreshing MCP clients: an older API can ignore the
  audit and principal projections and return the full response instead.
- [Read, preview and record a running version](docs/service-version-update.md)
  without transferring the full Service (#750). Refresh the MCP client and
  rediscover tools after updating the API; full replacements are still supported.
- Explore [authorized paths](docs/graph-explorer.md) in diagrams or text,
  check service prerequisites and distinguish possible maintenance impact
  from references. Check [link coverage](docs/graph-queries.md#link-coverage-on-a-service-or-project)
  or record independence explicitly. Query the graph via REST, the agent API or MCP
  (`blockwart.query_graph`). ([#438](https://github.com/reisball/blockwart/pull/438), [#453](https://github.com/reisball/blockwart/pull/453), [#456](https://github.com/reisball/blockwart/pull/456), [#457](https://github.com/reisball/blockwart/pull/457))
- Record interface memberships and source-specific [IPv4/IPv6 routes](docs/network-paths.md).
  Classify hosts, systems and services by environment without changing
  permissions. Edit lifecycle and manual health separately. ([#423](https://github.com/reisball/blockwart/pull/423), [#375](https://github.com/reisball/blockwart/pull/375), [#510](https://github.com/reisball/blockwart/pull/510))
- Search [across project workspaces](docs/project-workspace.md#cross-project-workspace-search),
  find overdue tasks in Needs attention and provide project instructions
  to readers and agents. Instructions do not grant permissions. ([#326](https://github.com/reisball/blockwart/pull/326), [#334](https://github.com/reisball/blockwart/pull/334))
- Compare [research findings](docs/project-research.md), reassess answers
  against [experiment evidence](docs/project-experiments.md) and
  [cite exact versions across projects](docs/project-research-links.md).
  Turn an idea into a task explicitly. ([#455](https://github.com/reisball/blockwart/pull/455), [#458](https://github.com/reisball/blockwart/pull/458), [#460](https://github.com/reisball/blockwart/pull/460))
- Preview placement and grant scope, change your own local password and
  assign operational responsibility for hosts, systems and services,
  including their operations runbooks. ([#323](https://github.com/reisball/blockwart/pull/323), [#511](https://github.com/reisball/blockwart/pull/511), [#515](https://github.com/reisball/blockwart/pull/515))
- Optionally enable the [OpenBao credential safe](docs/credential-safe.md)
  for versioned values with conditional writes and reversible deletion.
  Existing references remain external by default. Keep the static auto-unseal
  key and operator recovery shares separate from runtime credentials. ([#336](https://github.com/reisball/blockwart/pull/336))
- Allow HTTP monitoring for an exact public DNS name and port. The catalog
  explorer shows known addresses and models without guessing missing values.
  ([#355](https://github.com/reisball/blockwart/pull/355), [#332](https://github.com/reisball/blockwart/pull/332))
- Connect MCP clients over [Streamable HTTP](docs/mcp.md#streamable-http)
  with per-request bearer authentication. The HTTP endpoint is off by default; local
  stdio remains available. ([#375](https://github.com/reisball/blockwart/pull/375))

### Fixes

- Browser, REST and MCP searches now agree on Unicode matches. Guided
  creation and form retries preserve selections, revisions and endpoint
  settings. Validation errors are localized without exposing internal
  details. ([#507](https://github.com/reisball/blockwart/pull/507), [#513](https://github.com/reisball/blockwart/pull/513), [#720](https://github.com/reisball/blockwart/pull/720), [#733](https://github.com/reisball/blockwart/pull/733))
- Runbook normalization has German and English audit summaries. The catalog
  role form rejects unsupported roles with a localized message.
  ([#422](https://github.com/reisball/blockwart/pull/422))
- Safe clients reject redirects and ignore environment proxies. Access is
  checked again after backend calls. To [reconcile an interrupted write](docs/credential-safe-operations.md),
  Blockwart compares the operation ID with the one stored in OpenBao at
  version `CAS+1`. A missing version leaves the outcome pending (HTTP 409).
  Audit records help trace requests but do not determine the outcome. ([#336](https://github.com/reisball/blockwart/pull/336), [#338](https://github.com/reisball/blockwart/pull/338))
- Browser token rotation keeps the audience and unexpired deadline by
  default. [CLI and REST rotation](docs/auth-rbac.md#service-account-credentials)
  still require an explicit lifetime to avoid removing the deadline. ([#505](https://github.com/reisball/blockwart/pull/505))
- Project edits and retries preserve evidence revisions, citations and
  work lists. History stays tied to the correct object instance.
  ([#436](https://github.com/reisball/blockwart/pull/436), [#713](https://github.com/reisball/blockwart/pull/713), [#514](https://github.com/reisball/blockwart/pull/514), [#722](https://github.com/reisball/blockwart/pull/722), [#731](https://github.com/reisball/blockwart/pull/731))
- Markdown imports reject ambiguous placement and malformed inventory
  headers. Source coverage retains earlier evidence for unrelated sources.
  ([#516](https://github.com/reisball/blockwart/pull/516), [#716](https://github.com/reisball/blockwart/pull/716), [#735](https://github.com/reisball/blockwart/pull/735))
- Monitoring distinguishes paused checks from stale observations and binds
  results to the current target. Container updates verify the target database
  before cutover and require fresh health probes during cutover and rollback.
  ([#509](https://github.com/reisball/blockwart/pull/509), [#715](https://github.com/reisball/blockwart/pull/715), [#718](https://github.com/reisball/blockwart/pull/718), [#726](https://github.com/reisball/blockwart/pull/726))

### Maintenance and documentation

- Added [deployment history guidance](docs/deployment-history.md),
  [measured read workflows](docs/mcp-workflow-comparison.md) and a
  [read-only post-upgrade network checklist](docs/network-paths.md#post-upgrade-coverage-checklist)
  (#749, #751, #752).
- Follow the [local catalog tour](docs/quickstart.md) or the
  [agent quickstart](docs/agent-quickstart.md) with a reusable
  [skill template](docs/agent-skill.md). Updated examples cover conditional
  writes, backups, import recovery and migration limits. ([#319](https://github.com/reisball/blockwart/pull/319), [#738](https://github.com/reisball/blockwart/pull/738))
- MCP results use more compact JSON. CI runs focused checks for eligible
  changes and can reuse full verification for identical merge trees.
  ([#452](https://github.com/reisball/blockwart/pull/452), [#451](https://github.com/reisball/blockwart/pull/451), [#506](https://github.com/reisball/blockwart/pull/506))

## [0.2.0] - 2026-10-26

Project management workflows, stronger access controls, and clearer validation errors.

### New

- [#298](https://github.com/reisball/blockwart/pull/298) — Add typed requirements, decisions, evidence, and task workflows with API/MCP support.

### Fixes

- [#301](https://github.com/reisball/blockwart/pull/301) — Strengthen authorization checks and clarify global catalog roles.
- [#300](https://github.com/reisball/blockwart/pull/300) — Return structured validation errors across REST and MCP.
- [#303](https://github.com/reisball/blockwart/pull/303) — Identify invalid project-record fields and length limits precisely.
- [#279](https://github.com/reisball/blockwart/pull/279) — Prevent stale ETags from becoming valid after object recreation.
- [#280](https://github.com/reisball/blockwart/pull/280) — Prevent changed monitoring targets from inheriting old health results.
- [#282](https://github.com/reisball/blockwart/pull/282) — Keep release-data freshness independent of retry delays.
- [#281](https://github.com/reisball/blockwart/pull/281) — Allow project saves with untouched empty source rows.
- [#283](https://github.com/reisball/blockwart/pull/283) — Reliably reject circular decision and runbook supersessions.
- [#286](https://github.com/reisball/blockwart/pull/286) — Show form errors instead of server errors for non-object JSON.

### Maintenance & documentation

- [#266](https://github.com/reisball/blockwart/pull/266) — Update the MCP SDK to 1.30.0.
- [#285](https://github.com/reisball/blockwart/pull/285) — Validate OpenAPI against the current source checkout.
- [#305](https://github.com/reisball/blockwart/pull/305) — Restructure the README around capabilities and getting started.
- [#307](https://github.com/reisball/blockwart/pull/307) — Align API/MCP and operating guides, and add an agent quickstart.

**Upgrade:** Database migrations are required. REST endpoints remain under `/api/v1`.

## [0.1.0] - 2026-10-22

First versioned public release. This is a baseline of the existing product,
not a claim that every capability was introduced on this date or that the
Development/Staging pilot has become a production service.

### Included

- Typed infrastructure catalog, relationships, placement and network topology.
- Human UI, object-authorized REST API v1 and stdio MCP server.
- Human/service identities, scoped grants, credential-reference metadata,
  audit, optimistic concurrency and idempotent commands; no stored secret values.
- Canonical Projects, Decisions and Runbooks, append-only chronology and comments.
- Project workspace with tasks/questions/blockers, versioned Markdown knowledge
  pages, external accesses and append-only record history.
- Service health observations and public GitHub stable-release monitoring.
- Reviewed import, knowledge planning/apply, source coverage and explicit
  container deployment/backup/rollback tooling.
- One product-version source for Python package metadata, API/OpenAPI, health
  responses and the MCP handshake; documented versioning and publication rules.

### Compatibility and known limitations

- REST remains `/api/v1`; product version `0.1.0` is not an API path version.
- The included database head is `20261022_0027`. Upgrade/rollback requirements
  remain those in [deployment](docs/deployment.md) and the
  [Project workspace contract](docs/project-workspace.md).
- The pilot remains Development/Staging; publication alone changes no instance.
- Known open bugs at this baseline include
  [release-monitoring freshness (#268)](https://github.com/reisball/blockwart/issues/268),
  [monitoring target attribution (#269)](https://github.com/reisball/blockwart/issues/269),
  [non-object JSON in UI creation (#270)](https://github.com/reisball/blockwart/issues/270),
  [knowledge supersession cycles (#271)](https://github.com/reisball/blockwart/issues/271),
  [ETag reuse after recreation (#272)](https://github.com/reisball/blockwart/issues/272),
  and [empty workspace source rows (#275)](https://github.com/reisball/blockwart/issues/275).
  They are not fixed by this versioning/documentation change.

[Unreleased]: https://github.com/reisball/blockwart/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/reisball/blockwart/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/reisball/blockwart/releases/tag/v0.1.0
