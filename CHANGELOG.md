# Changelog

Notable product changes are recorded here. Versions follow the
[versioning policy](docs/versioning.md); publication does not deploy an instance.

## [Unreleased]

### Breaking changes

- `blockwart-seed` imports require an explicit `--seed FILE`; no demo
  inventory is selected by default. Update import scripts before use.
  `--summary-only` still works without a seed file.

- **Existing 0.3 graphs:** before using research links, pause writers, verify
  a backup and run [`blockwart-db upgrade`](docs/graph-migration.md#upgrading-an-existing-03-graph).
  The revision stays at `20261223_0034`; readiness alone does not confirm
  that the research-link extension is installed.

### Added

- Explore authorized connections in the [graph explorer](docs/graph-explorer.md)
  as a diagram or text (#444).
- [Compare research findings](docs/project-research.md) with pinned citations
  and [reassess answers against experiment evidence](docs/project-experiments.md)
  (#445, #446).

### Changed

- Edit asset lifecycle and manual health separately in the UI (#466).

## [0.3.0] - 2026-12-27

### Breaking changes

- PostgreSQL is now the only application database. Configure
  `BLOCKWART_DATABASE_URL` explicitly. Startup checks readiness and never
  initializes or converts an existing database. New installations require
  an explicit `blockwart-db upgrade` and owner setup.
- Existing PostgreSQL and SQLite catalogs require the
  [offline graph migration](docs/graph-migration.md) with an independently
  verified backup and a separate target. Keep the source unchanged. Recover
  forward; there is no conversion back to SQLite. See the updated
  [deployment](docs/deployment.md) and [release workflow](docs/release-workflow.md)
  for PostgreSQL backup and restore requirements.

### Added

- [Workspace search](docs/project-workspace.md#cross-project-workspace-search)
  across readable projects (#311).
- Owner grants can cover operational responsibility for hosts, systems and
  services, including their operations runbooks (migration `20261028_0032`,
  #320). The UI preselects `subtree` for new Owner grants on hosts and
  systems (#352). Check the [scope](docs/auth-rbac.md) before saving.

- [Typed graph](docs/graph-contract.md) traversal over catalog and project
  data with permission-filtered paths via REST, the agent API and MCP
  (`blockwart.query_graph`). Impact describes possible dependencies, not outages.

- [Documented network paths](docs/network-paths.md): per-interface logical
  membership and source-specific IPv4/IPv6 routes in the UI, API and MCP.
  Migration 20261223_0034 preserves existing attachment data (#419).

- Optional [Streamable HTTP endpoint](docs/mcp.md#streamable-http) for MCP
  clients with per-request bearer authentication. Disabled by default; local
  stdio remains available (#371).

- Hosts, systems and services can each be classified as production, test or
  unclassified in the UI, REST API and MCP. Classifications do not propagate
  or change permissions (#358).

- Opt-in integrated credential safe with an internal, pinned OpenBao KV-v2 backend,
  explicit UI/REST/MCP value actions, existing content rights, CAS version history,
  reversible deletion and static-key auto-unseal (#335). Existing references and
  deployments stay unchanged until explicitly configured.

- Optional multiline Project Instructions in DE/EN create/edit and detail views,
  with complete authorized REST/MCP context and Project overview exposure (#333).
  Instructions are project-specific user context, not permission or policy overrides.

- Portable agent-skill template and optional, scoped quick-reference workflow,
  linked from the agent onboarding documentation (#317).

- End-to-end local evaluation guide with HTTPS, a small fictional catalog and UI
  tour; clearer product boundaries and agent connection/first-read instructions.

- Independently delegated read/update permissions for existing credential-reference
  locator content across the web UI, REST API and MCP (#315).

### Changed

- Credential-reference metadata grants no longer expose or modify `data.reference`.
  Existing Viewer/Editor and Global Catalog Reader grants remain metadata-only;
  Owners retain full control. Migration `20261026_0031` preserves existing grants
  and supports explicit assignment of the new content roles. Omitted locator
  content is preserved during metadata updates; see `docs/auth-rbac.md`.

### Fixed

- Catalog and principal forms now translate validation and conflict messages
  without displaying internal exception text or raw validation details (#391).

- Runbook normalization now has a German and English audit summary on object
  detail pages. Technical event identifiers are unchanged (#413).

- The catalog role form rejects unsupported roles with a localized validation
  message instead of an internal error (#412).

- Credential-safe traffic ignores environment proxies and redirects; backend login
  failures fail closed. Safe operations release catalog locks during backend I/O
  and reauthorize before returning results. Operator recovery shares remain in
  private control storage, separate from application runtime credentials (#335).

- Explorer shows explicit network addresses and known product models when no platform is recorded; missing values are not guessed.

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

[Unreleased]: https://github.com/reisball/blockwart/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/reisball/blockwart/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/reisball/blockwart/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/reisball/blockwart/releases/tag/v0.1.0
