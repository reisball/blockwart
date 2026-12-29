# Documentation Index

These guides describe [0.3.0 in development](../CHANGELOG.md#unreleased).
For the latest published release, use the
[v0.2.0 documentation](https://github.com/reisball/blockwart/blob/v0.2.0/docs/README.md).
The operating guides below are separate from historical plans and verification evidence.

## Is it for you?

Blockwart is for self-hosters and teams who maintain a catalog of their infrastructure.
Start with a question such as “Where does this service run, what depends on it,
and which operating instruction applies?”

- **Inventory:** You or your integrations maintain the catalog. Optional health
  checks do not discover infrastructure. [Network paths](network-paths.md)
  describe recorded routes, not live reachability.
- **Operations:** [Runbooks](runbooks.md) describe steps; Blockwart does not
  execute them. By default the catalog stores credential references, not
  passwords, tokens or private keys. An optional [OpenBao safe](credential-safe.md)
  supports explicit credential operations with separate permissions.
- **Search and import:** [Search](quickstart.md#which-search-should-i-use) covers
  defined fields, not arbitrary documents. The [reviewed import](markdown-import.md)
  accepts structured Markdown and YAML, not arbitrary folders.
- **Existing tools:** [Project work](project-management.md) complements issue
  trackers. Optional [HTTP and Gatus observations](service-monitoring.md)
  complement your monitoring stack. [GitHub release checks](release-monitoring.md)
  report available updates without installing them.

## Start here

| You want to… | Read first | Then |
| --- | --- | --- |
| Understand Blockwart and try the catalog | [Project overview](../README.md) | [First useful catalog, local HTTPS and UI tour](quickstart.md) |
| Install or operate an instance | [Deployment](deployment.md) | [Configuration](config.md), [security model](security.md), [readiness](deployment.md#liveness-and-readiness) |
| Upgrade a PostgreSQL graph from an earlier development build | [Backup and recovery](deployment.md#backup-and-forward-recovery) | [Graph upgrade and checks](graph-migration.md#upgrading-an-existing-03-graph), [container release workflow](release-workflow.md#target-compatibility-and-explicit-upgrade) |
| Check a pre-graph catalog for migration | [Required source revision](graph-migration.md#check-the-legacy-source-revision) | [Cutover](deployment.md#offline-cutover-from-02), [recovery](deployment.md#backup-and-forward-recovery) |
| Connect an AI agent or automate catalog work | [Agent quickstart](agent-quickstart.md) | [Optional agent-skill template](agent-skill.md), [MCP](mcp.md), [REST v1](api-v1.md), [permissions](auth-rbac.md) |
| Contribute code or documentation | [Contributing](../CONTRIBUTING.md) | [Development and CI checks](ci.md), [versioning](versioning.md) |

For typed project requirements, evidence, acceptance and GitHub observations,
use [Project management](project-management.md). The older
[Agent API](agent-api.md) is a read-only compatibility interface; new REST
integrations use `/api/v1`.

Generated discovery (`blockwart.describe_schema`, OpenAPI and MCP `tools/list`)
provides the machine contract for the installed revision. Examples are not
permission grants, and a historical test result is not evidence for your build.

For bugs and feature requests, search or open a [GitHub issue](https://github.com/reisball/blockwart/issues).
Report vulnerabilities through the [security policy](../SECURITY.md), not a public issue.
See the [changelog](../CHANGELOG.md), [releases](https://github.com/reisball/blockwart/releases)
and [Apache 2.0 license](../LICENSE).

## Active Operating Documentation

- [Updating a running version](service-version-update.md) and
  [keeping deployment history separately](deployment-history.md)
- [Reading large audit events](audit-event-parts.md)

- [Local evaluation and first useful catalog](quickstart.md), including prerequisites,
  Python/container alternatives, local HTTPS and an optional fictional demo

- [Product versioning, changelog and GitHub releases](versioning.md)
- [Configuration](config.md) and [deployment readiness](deployment.md)
- [Offline migration from eligible pre-graph catalogs](graph-migration.md) and [PostgreSQL backup and forward recovery](deployment.md#backup-and-forward-recovery)
- [Optional credential safe](credential-safe.md) and [Safe operations and recovery](credential-safe-operations.md)
- [Container trust](container-trust.md) and the [PostgreSQL graph upgrade contract](graph-upgrade-contract.md)
  ([Deutsch](graph-upgrade-contract.de.md))
- [Reproducible builds and CI](ci.md), including the [GitHub Actions workflow](../.github/workflows/ci.yml)
- [Release workflow](release-workflow.md): operator procedure and release boundaries
- [Markdown import](markdown-import.md) and [canonical English/UI
  localization](internationalization.md)
- [Write-free Knowledge planning](knowledge-planning.md)
- [Reviewed Knowledge apply and rollback](knowledge-apply.md) / [Geprüftes
  Knowledge-Apply und Rollback](knowledge-apply.de.md)

## Active API Documentation

- [Agent quickstart](agent-quickstart.md) and [optional reusable skill / quick-reference workflow](agent-skill.md)
- [Agent API](agent-api.md), [API v1](api-v1.md), and the [API boundary
  contract](api-boundary-contract.md)
- [MCP server](mcp.md), [tool selection](mcp-tool-assessment.md) and
  [client workflow comparison](mcp-workflow-comparison.md)
- [Agent read projections](agent-read-projections.md), including the versioned
  compact/context/full profiles, the closed field mask, capability
  deduplication, scoped schema reads, and the synthetic context budgets
- [Object comments](object-comments.md) and [concurrent updates](object-concurrency.md)

## Active Security Documentation

- [Authentication and object authorization](auth-rbac.md)
- [Security policy](security.md)
- [Catalog object validation](object-validation.md)
- [Public repository publication checklist](public-release.md) (reusable visibility
  gate; the canonical repository is already public)

## Active Architecture And Data Documentation

**Field reference for integrators:** in the signed-in browser, open
**Settings → Schema settings** (`/settings/schema`) to inspect the installed object
types. This is a read-only reference, not a schema editor. Use
[object validation](object-validation.md) and the installed
`blockwart.describe_schema` contract when preparing writes. You do not need
to customize a schema to install the application.

- [Asset domain model](domain-model.md) and [relationship
  integrity](relationship-integrity.md)
- [Graph explorer](graph-explorer.md), [queries](graph-queries.md),
  [relationships](graph-relationships.md) and [graph contract](graph-contract.md)
- [Network paths](network-paths.md) and [catalog scale measurements](catalog-scale.md)
- [Service-local components](service-components.md), including local identity,
  directed dependencies, bounds, cycle semantics, and the global-service boundary
- [Service monitoring](service-monitoring.md) and the [Gatus pull
  adapter](gatus-pull.md), including provider-neutral observations,
  deterministic targets, leased polling, SSRF policy, and recovery
- [Public GitHub release monitoring](release-monitoring.md), including the
  service-only opt-in, conservative comparison, fixed provider boundary,
  leased scheduling, authorized views, rate limits, and recovery
- [Canonical Decision objects](decisions.md), including lifecycle, links, and
  dry-run-first legacy classification
- [Canonical Project knowledge](projects.md), including category-specific results,
  evidence, typed links, and reviewed migration
- [Typed project management](project-management.md): requirements, evidence,
  record-scoped actions, acceptance and opt-in GitHub observations
- [Research workflows](research-journeys.md): [findings and answers](project-research.md),
  [cross-project links](project-research-links.md) and [experiments](project-experiments.md)
- [Project workspace](project-workspace.md): items, versioned knowledge
  pages, external accesses and repositories, with shared UI/REST/MCP
  authorization and append-only history
- [Canonical Runbook contracts / Kanonische Runbook-Verträge](runbooks.md), including
  operating, rollback, recovery, authorization, and reviewed legacy migration
- [Application read models](read-models.md), [agent read
  projections](agent-read-projections.md), and [service
  interfaces](service-interfaces.md)
- [Needs attention](attention.md)
- [Agent activity feed](activity-feed.md)
- [Source coverage and import drift](source-coverage.md)
- [Reviewed Knowledge source coverage](source-coverage-manifest.md), including
  the closed manifest, dry-run evidence, record gates, and recovery boundary
- [Append-only object comments](object-comments.md)
- [Catalog provenance and freshness](provenance.md)

## Historical plans and verification evidence

These documents explain past implementation and cutover work; they are not
current installation instructions or an authorization to repeat operations.
Current behavior is documented in the active references above.

- [Onboarding verification](planning/onboarding-verification.md)
- [Agent skill verification](planning/agent-skill-verification.md)
- [Owner responsibility plan](planning/320-owner-responsibility.md)
- [Project-management implementation plan](planning/project-management-287.md)
- [Project-management review evidence](planning/project-management-287-review.md)

### Migration evidence

The [GitHub migration record](github-migration.md) links the original procedure,
exporter and tests at a fixed revision. They are not part of current CI.

## Raw And Reference Material

These are design inputs for contributors, not instructions for operators:

- [UI requirements — raw notes](ui-requirements-raw.md) preserve the original
  requests. For current navigation, start with the [catalog tour](quickstart.md#4-take-the-tour).
- [Type field schema analysis](type-field-schema-analysis.md) describes a
  proposal. See the [current field reference](#active-architecture-and-data-documentation)
  before assuming an editing feature exists.

These historical and raw/reference documents are classified for discovery;
they are retained rather than removed.
