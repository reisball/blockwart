<p align="center"><img src="web/plattenblick.svg" alt="Plattenblick, a watchful apartment block" width="82"></p>

# Blockwart

**0.3.5 · development build.** For a new installation use an empty folder and synthetic data. Already running the embedded 0.3.0 package? Follow the [first update guide](docs/updates.md#first-update-from-030-or-offline-update). Later packages include `./blockwart update` and `.\Update.ps1`. A build on main does not publish a release.

**A local infrastructure catalog for people and agents.** Follow a service from its public URL through a proxy to a container and its host. Check the installed version, see who changed it and open the relevant runbook. The web app, JSON API and MCP tools use the same Rust process and catalog permissions.

[Get started](docs/getting-started.md) · [Documentation](docs/README.md) · [Agent setup](docs/agent-setup.md) · [Repository layout](docs/development.md#repository-layout) · [Build and test](docs/development.md) · [CI](docs/development.md#continuous-integration) · [Deutsch](README.de.md)

![English inventory with synthetic hosts, devices, networks and services in dark mode](docs/inventory.png)

## First run

**Only on this computer or also from other devices on your LAN?** [Plan access before installation](docs/getting-started.md#plan-access-before-installation). Local access is the default. A second private HTTPS listener requires a confirmed address, certificate and per-client permissions.

**Local pilot** on Linux x86-64 or Windows with WSL Ubuntu. The catalog starts empty. No network scan, remote provisioning or database migration runs at startup.

- **On Linux** — [verify the ZIP and install](docs/linux.md) with `python3 install.py ~/blockwart`. Choose standalone startup or the supplied systemd service.
- **On Windows** — extract `Blockwart-lokal.zip` into a new private folder, enter `Blockwart` and open [Start.cmd](deploy/windows/Start.cmd). Use [http://127.0.0.1:39741/](http://127.0.0.1:39741/) by default. You can also use `localhost` with IPv4 on the same port. Use [Stop.cmd](deploy/windows/Stop.cmd) from the same folder to stop it.
- **Using a source checkout** — follow [Build from source](docs/development.md) before starting. Generated assets, runtime files, credentials and binaries are excluded from Git.
- **With an agent** — give it the [installation guide](docs/agent-setup.md). It can check prerequisites and prepare OpenClaw configuration. The first human administrator sets the password locally.

On the server, privately retrieve `setup.key` from the data directory. The Windows launcher opens the file. Create your administrator, optionally add an agent, then choose **Import → Preview example**. English is the default even on a German system. Switch to Deutsch or change the theme before signing in. Settings also supports following the device theme.

On a trusted device, select **Keep me signed in** to reopen Blockwart in the same browser at the same address for up to 30 days. The default [browser session](docs/security.md#browser-sessions) lasts up to eight hours in the current tab. Restarting Blockwart ends both types of session.

## What you can do

| Task | Where to start |
| --- | --- |
| Find a machine by alias, follow a VPN route or inspect a public path | [Inventory and topology](docs/catalog.md) |
| Save an idea, check off work, link services and attach a test report | [Project walkthrough and MCP examples](docs/projects.md) |
| Track project decisions, revisions, evidence and runbooks | [Knowledge and projects](docs/catalog.md#knowledge-and-projects) |
| Identify the VM interface on a LAN, its bridge, physical port, gateway and Internet uplink | [Interfaces and uplinks](docs/catalog.md#interfaces-and-uplinks) · [API example](docs/agents.md#interface-lookup) |
| Identify physical hosts, virtual machines, containers and direct or nested services | [Compute and placement](docs/catalog.md#compute-and-placement) |
| Add a VLAN field to switches without changes to the database or forms | [Custom fields](docs/catalog.md#custom-fields) |
| Assign a human or agent access to a subtree or a shared secret | [Access and credentials](docs/security.md) |
| Import JSON, CSV or Markdown, sync Proxmox, check HTTP, Gatus and releases | [Sources and checks](docs/integrations.md) |
| Ask an agent for a short profile, record an update or review the audit trail | [MCP and API](docs/agents.md) · [Skill](skills/blockwart/SKILL.md) |
| Update an installed package or recover an interrupted update | [Updates](docs/updates.md) |
| Back up the catalog and rehearse recovery | [Operations](docs/operations.md) |

## Scope and trust

Use this build for a supervised single-host pilot. The UI refreshes visible inventory during navigation and periodically. Already delivered information can persist in an open client. Authorized safe reads return plaintext to that client. Use test secrets and start on loopback. Read the [release checks and outstanding work](docs/verification.md) before enabling real integrations or delegating administration.

Built with Rust, Axum, embedded SurrealDB with SurrealKV and Svelte. [Architecture](docs/architecture.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)
