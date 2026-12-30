<h1 align="center">Blockwart</h1>

<p align="center">
  <strong>Know what runs where, what depends on it, and how to keep it running.</strong><br>
  A self-hosted infrastructure knowledge base for people and AI agents.
</p>

<div align="center">

[![CI on main](https://github.com/reisball/blockwart/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/reisball/blockwart/actions/workflows/ci.yml)
[![Apache License 2.0](https://img.shields.io/badge/license-Apache%202.0-0969da)](LICENSE)

[Features](#features) · [Screenshots](#screenshots) · [Quickstart](docs/quickstart.md) · [Documentation](docs/README.md)

</div>

## 💡 Why Blockwart?

**What could go offline if I reboot this server?**

Start with the physical machine. Follow its virtual machines and containers to the
services they host, then see which other services depend on them. Open the linked
runbook to find out what to check after the reboot.

Whether you run a home lab or share operations with a team, Blockwart keeps that
knowledge with the systems it describes. You can explore the connections in the
browser or ask an AI assistant to look them up in the same catalog.

<a name="features"></a>

## ✨ Features

### Understand your infrastructure

- **[Infrastructure catalog](docs/domain-model.md)** — Find a service by name, address or port and trace it back to the hardware it runs on. Keep track of attached devices, from sensors to power supplies.
- **[Network paths](docs/network-paths.md)** — See which networks a system belongs to and which documented route matches a destination IP.
- **[Dependencies and impact](docs/graph-explorer.md)** — Explore connections in a diagram or a text list. Follow each link to see why a change might affect another service.
- **[Monitoring](docs/service-monitoring.md) and [release tracking](docs/release-monitoring.md)** — Track service health with HTTP or Gatus and spot new releases on GitHub. Find failed checks and overdue reviews in [Needs attention](docs/attention.md).

### Document decisions and manage projects

- **[Runbooks](docs/runbooks.md) and [decisions](docs/decisions.md)** — Attach recovery steps and verification checks to a service. Record why you chose a particular design and which decision replaced it.
- **[Projects and tasks](docs/project-management.md)** — Track requirements, blockers and evidence alongside the systems a project changes. [Search across projects](docs/project-workspace.md#cross-project-workspace-search) to find a task or a project milestone.
- **[Research](docs/project-research.md) and [experiments](docs/project-experiments.md)** — Connect a question to its sources, test runs and observations so others can see how you reached an answer.

### Work with people, agents and tools

- **[Permissions](docs/auth-rbac.md) and [credentials](docs/credential-safe.md)** — Grant access to individual objects or a whole branch of the catalog. Reference credentials in your existing store or use the optional OpenBao safe.
- **[AI assistants](docs/mcp.md)** — Let an assistant find a runbook, explain dependencies or update a task through the Model Context Protocol (MCP), within its own permissions.
- **[REST API](docs/api-v1.md) and [imports](docs/markdown-import.md)** — Connect your own tools, preview catalog edits and bring in structured Markdown and YAML records.
- **[Activity](docs/activity-feed.md) and [audit history](docs/audit-event-parts.md)** — See what changed across the catalog, then open a record’s history to find out who edited it and when.

<a name="screenshots"></a>

## 📸 Screenshots

**What runs where?** Select a row to see its placement, status and visible
relationships. Edit the overview in place or open the full object for more.

![The example inventory with the selected service on the right](docs/images/quickstart-table.png)

**Where does the service run?** The topology view shows a fictional service,
its runtime and the physical machine underneath.

![Topology connecting Example host to Example runtime and Example service](docs/images/quickstart-topology.png)

<details>
<summary><strong>How are these objects connected?</strong> Explore documented paths</summary>

The [graph](docs/graph-explorer.md) distinguishes placement, operational dependencies
and references. Follow the arrows or use the text view to inspect each step.

![Graph centered on the example service, showing its runtime and runbook](docs/images/quickstart-graph.png)

</details>

<details>
<summary><strong>How do I check it?</strong> View the linked inspection runbook</summary>

The draft runbook lists the access needed, what to inspect and how to verify the result.
Blockwart shows the instructions without executing them.

![Inspect Example service runbook with prerequisites, inspection steps and verification](docs/images/quickstart-runbook.png)

</details>

## 📚 Documentation

[Take the guided tour](docs/quickstart.md#4-take-the-tour) ·
[Install and operate Blockwart](docs/deployment.md) ·
[Connect an AI agent](docs/agent-quickstart.md) ·
[Browse all guides](docs/README.md)
