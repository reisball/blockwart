# Blockwart

**Infrastructure knowledge for humans and AI agents.**

Blockwart is a self-hosted infrastructure knowledge base that connects your
systems, services, networks, and devices with the knowledge needed to operate
them. Keep dependencies, runbooks, decisions, and project documentation in one
connected catalog — accessible through a web interface, a REST API, and the
Model Context Protocol (MCP).

[Documentation](docs/README.md) ·
[Try it locally](docs/quickstart.md) ·
[Installation](docs/deployment.md) ·
[MCP integration](docs/mcp.md) ·
[Releases](https://github.com/reisball/blockwart/releases)

**0.3.0 is in preparation, not released.** This README describes the
[development version](CHANGELOG.md#unreleased). For the latest published
version, use [v0.2.0](https://github.com/reisball/blockwart/releases/tag/v0.2.0)
and its [matching documentation](https://github.com/reisball/blockwart/blob/v0.2.0/docs/README.md).

## Why Blockwart?

Infrastructure documentation is most useful when it explains both what exists
and how it fits together. Blockwart links operational knowledge directly to the
systems and services it describes, giving people and agents a shared source of
context.

- **Understand your infrastructure.** Catalog hosts, systems, services, networks,
  and devices. Explore their placement, dependencies, and network topology.
- **Keep knowledge connected.** Link runbooks and decisions to the infrastructure
  they describe, with lifecycle and review information.
- **Organize project work.** Track tasks, questions, and blockers alongside
  versioned knowledge pages, external access references, and project history.
- **Give agents scoped access.** Let AI tools search and maintain authorized
  catalog data through MCP or REST, using object-level permissions.
- **Spot what needs attention.** Review documentation and catalog issues, with
  optional service-health checks and GitHub release observations.
- **Keep changes accountable.** Manage human and service accounts with
  role-based access, object grants, and an audit trail.

By default, Blockwart stores **credential references, not secrets**. Passwords,
tokens, and private keys stay in your existing secret store unless you enable the
[optional credential safe](#optional-credential-safe).

## Is it for you?

For self-hosters, infrastructure operators and teams maintaining **curated**
operational knowledge. Start with a question such as: “Where does this service
run, what depends on it, and which operating instruction applies?”

- **Not automatic inventory discovery.** You or your integrations maintain the
  catalog; optional health observations do not discover your infrastructure.
- **Not an executor.** Runbooks are inert instructions, not jobs; catalog
  credential references identify secrets held outside the catalog.
- **Not a general document/RAG engine.** Catalog and workspace search use
  defined fields, not an index of arbitrary documents. The reviewed import
  accepts documented structured Markdown/YAML shapes, not arbitrary folders.
- **Not a replacement for an issue tracker or monitoring stack.** Project work
  complements external tracking. HTTP/Gatus service observations and public
  GitHub stable-release checks are opt-in; release checks do not install updates.

## Which search should I use?

- **Find a physical host.** In the [catalog](docs/api-v1.md#search-projection-matching-and-relevance),
  select **Hardware** (`kind=host`) and search for `Büro` (for example, in the
  location). The **Hosts** filter lists runtimes (`kind=system`) instead. Use
  `GET /api/v1/objects?kind=host&q=B%C3%BCro` or MCP `blockwart.search`
  with `kind=host` and `q=Büro`. Discovery alone permits identity matches,
  not matches on location or other details.
- **Find a task across projects.** Open [Workspace search](docs/project-workspace.md#cross-project-workspace-search)
  at `/workspace/search?q=Renewal&kind=item`. Use the same query on
  `GET /api/v1/workspace/search` or MCP `blockwart.search_workspaces`.
  Items include tasks. Only projects you can read in detail contribute
  results. Add `project_id` to narrow this search to one project.
- **Search within a project.** The project's own workspace search also
  covers its curated project fields and access metadata. Use
  `GET /api/v1/projects/{id}/workspace/search?q=Renewal` or MCP
  `blockwart.search_project_workspace` with `object_id` and `q`. Filtering
  cross-project results by project does not expand their searchable fields.

## Getting started

**Human evaluation:** follow [First useful catalog](docs/quickstart.md), from
checkout and local HTTPS to a signed-in browser, a host → runtime → service
chain, a linked runbook, and your first saved catalog edit. The guide includes
an optional four-object fictional seed and screenshots of the actual UI.

**Agent integration:** use the [Agent quickstart](docs/agent-quickstart.md) for
client configuration, scoped access, and a first read-only result. The stdio
wrapper runs beside your MCP client and connects to the separately running API. Alternatively, enable the [native HTTP endpoint](docs/mcp.md#streamable-http)
for remote clients without a local wrapper. Blockwart itself requires no model, GPU or paid service.

**Installation effort:** choose Python **3.12+** or a source-built container.
You need PostgreSQL, an initial owner and owned catalog data, and HTTPS for
browser login. Docker alone provides neither the database nor browser HTTPS.
The local guide uses PostgreSQL and Caddy; Linux is the CI target. Setup time and minimum
hardware have not been benchmarked. See [prerequisites](docs/quickstart.md#before-downloading)
before choosing a path.

For an operated instance, start with [Installation and operation](docs/deployment.md)
and choose the path for the database you have:

- **New installation:** use a dedicated empty PostgreSQL database. Follow the
  [package](docs/deployment.md#local-package-run) or
  [container](docs/deployment.md#container-example) instructions, create an
  owner and check [readiness](docs/deployment.md#liveness-and-readiness).
- **Graph from an earlier 0.3 development build:** pause writers, [verify a backup and rehearse recovery](docs/deployment.md#backup-and-forward-recovery).
  Follow the [graph upgrade and capability checks](docs/graph-migration.md#upgrading-an-existing-03-graph).
  Readiness alone does not confirm research-link support. Do not reseed.
- **Pre-graph catalog?** [Check the source revision](docs/graph-migration.md#check-the-legacy-source-revision)
  before planning an offline migration. For v0.2.0 (0030) or 0031–0033, run
  [`blockwart-db prepare-legacy`](docs/graph-migration.md#prepare-a-0034-working-copy)
  on a separate restore first. Only frozen 0034 catalogs can enter the graph
  importer. See [cutover checks](docs/deployment.md#offline-cutover-from-02).

Keep [PostgreSQL recovery](docs/deployment.md#backup-and-forward-recovery) handy
for all three paths.

### See the connected catalog

![Fictional host, runtime and service in the Blockwart UI](docs/images/quickstart-topology.png)

*Where does the service run? Follow placement, then open the service and its
linked operating knowledge. [Take the complete tour](docs/quickstart.md#4-take-the-tour).*

## Connect your tools

Use the web interface for interactive catalog and project work. Use the
[REST API](docs/api-v1.md) for integrations and automation, or the
[MCP server](docs/mcp.md) to connect compatible AI assistants.

All three interfaces use the same authorization model. Agent access is assigned
to service accounts and limited by their granted permissions; connecting an
agent does not give it unrestricted access to the catalog.

Existing documentation can be brought into the catalog through the
[reviewed Markdown/YAML import workflow](docs/markdown-import.md).

## Documentation

- [Documentation index](docs/README.md)
- [Installation and operation](docs/deployment.md)
- [Configuration](docs/config.md)
- [Authentication and permissions](docs/auth-rbac.md)
- [REST API](docs/api-v1.md) and [MCP integration](docs/mcp.md)
- [Project workspace](docs/project-workspace.md)

For changes between versions, see the [changelog](CHANGELOG.md) and
[GitHub releases](https://github.com/reisball/blockwart/releases).

## Contributing and support

Found a bug or have an idea? Search the existing
[issues](https://github.com/reisball/blockwart/issues) or open a new one.
For development setup, checks, and the contribution workflow, see
[Contributing](CONTRIBUTING.md).

Please report vulnerabilities through the process described in the
[security policy](SECURITY.md), rather than a public issue.

## License

Blockwart is licensed under the [Apache License 2.0](LICENSE).

## Optional credential safe

An opt-in internal OpenBao backend supports explicit credential value actions over
the UI, REST and MCP. Existing deployments and references are unchanged. See
[Credential safe](docs/credential-safe.md) for the bundle, rights and limits.
