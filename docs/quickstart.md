# First useful catalog

This guide tests the [unreleased 0.3.0 source](../CHANGELOG.md#unreleased).
For the published version, follow the
[v0.2.0 documentation](https://github.com/reisball/blockwart/blob/v0.2.0/docs/README.md) instead.

Go from a source checkout to a signed-in browser, then answer: **Where does this
service run, and how do I inspect it?** This is a local evaluation, not a production
deployment. It uses four fictional objects and does not probe any catalog targets.
For an existing instance, ask its operator for access and skip to [the tour](#4-take-the-tour).
For an agent, continue with the [agent quickstart](agent-quickstart.md).

## Before downloading

- Use a Linux machine with Git, Python **3.12 or newer** and Python venv support,
  or Git and Docker Engine with Compose v2 for the container alternative below.
  Linux is the CI target; native Windows/macOS installation is not verified here.
- Install [Caddy](https://caddyserver.com/docs/install) on that same machine for
  local HTTPS. Browser identity cookies always require HTTPS; a running container
  alone is not a usable browser trial. The example uses ports **8000** and **8443**, plus Caddy's loopback admin
  endpoint on **2019**.
- Both paths need **PostgreSQL**. For Python, have a local server running,
  the `createdb` client and a matching local role allowed to create a database,
  or ask the database operator to provision a dedicated empty database for you.
  For Compose, have an empty database accessible **from the container**.
- Allow dependency/image downloads, local disk for the checkout, environment and
  PostgreSQL data, and certificate trust setup. No model, GPU, cloud account,
  or paid service is required for this example.
- This is an operator-level setup: install, migrate, bootstrap an owner, seed,
  start HTTPS, sign in. Installation time and minimum RAM/disk have **not been
  benchmarked**; they depend on the host and downloads, not just the application.

Get the repository and record the exact revision:

```bash
git clone https://github.com/reisball/blockwart.git
cd blockwart
git rev-parse HEAD
```

Keep the commit ID: different development builds can report the same
product version. The container path below builds from this checkout, not
from a published image.

## 1. Install and initialize (Python path)

Run these commands from the repository root. This example uses the local
PostgreSQL socket with the current OS user's role and default connection
settings. Check that they select your **test** server. If the database was
provisioned for you, skip `createdb` and set [its URL](config.md#application-database-lifetime)
instead. Stop on any error, including an existing database name. Keep the
same environment for all steps. For a legacy catalog, use the
[offline migration](graph-migration.md), **not** this demo.

```bash
python3.12 -m venv .venv &&
. .venv/bin/activate &&
python -m pip install --constraint requirements/runtime.txt . &&
createdb --template=template0 blockwart_demo &&
export BLOCKWART_DATABASE_URL='postgresql+psycopg2:///blockwart_demo' &&
blockwart-db upgrade &&
blockwart-auth bootstrap-owner --login example-owner --display-name "Example Owner" --catalog-owner &&
blockwart-seed --seed seeds/quickstart.yaml --owner-login example-owner
```

Choose a password when prompted; it is not a command argument. The protected first
human is platform admin and global catalog owner; the seed gives that human direct
Owner grants on all four demo objects. An empty catalog cannot start: ownership and
catalog-owner readiness checks are intentional, not steps to bypass.
Expect `seed_imported objects=4 relationships=3`.

Start the application with its readiness gates and a loopback-only bind:

```bash
blockwart-db check &&
  python -c 'from blockwart.config import get_settings; from blockwart.db.readiness import check_database_readiness; check_database_readiness(get_settings())' &&
  python -m uvicorn blockwart.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Leave it running. Do not substitute `blockwart-start` on the host: that launcher
binds `0.0.0.0` and has no host option. Use it only inside the loopback-published
container alternative or another deliberately configured network boundary.

### Alternative: build and initialize a container

Use this **instead of** the Python steps, in a fresh evaluation checkout.
[Compose](../compose.example.yaml) runs the app, not PostgreSQL. Before
building, export `BLOCKWART_DATABASE_URL` in this terminal for the dedicated
empty demo database. For example, replace the reserved host below with a
database server reachable from the Compose network. Container `localhost` and
the host's default Unix socket do not identify a separate PostgreSQL server.

For password authentication, store the **complete** URL on one line in a
private file outside the checkout (mode `0600`). Use the form
`postgresql+psycopg2://blockwart:PASSWORD@db.example.invalid/blockwart_demo`,
percent-encoding special characters in the password. Compose passes the URL
to the container, **not** a host-side `PGPASSWORD`. Treat the container
environment as sensitive; do not print the resolved configuration.

```bash
export BLOCKWART_DATABASE_URL="$(cat "$HOME/.config/blockwart/demo-database-url")"
```

Use the same URL and project directory throughout. Stop on any error.

```bash
BLOCKWART_BUILD_REVISION="$(git rev-parse HEAD)" docker compose -f compose.example.yaml build &&
docker compose -f compose.example.yaml run --rm blockwart blockwart-db upgrade &&
docker compose -f compose.example.yaml run --rm blockwart blockwart-auth bootstrap-owner --login example-owner --display-name "Example Owner" --catalog-owner &&
docker compose -f compose.example.yaml run --rm blockwart blockwart-seed --seed seeds/quickstart.yaml --owner-login example-owner &&
docker compose -f compose.example.yaml up
```

The application is published on `127.0.0.1:8000`; continue with host-side Caddy.
Do not import the demo into an existing catalog. The older larger
`seeds/pilot_objects.yaml` is not needed for this tour.

## 2. Start local HTTPS

In a second terminal, from the repository root, run Caddy as your normal user:

```bash
caddy run --config examples/quickstart/Caddyfile --adapter caddyfile
```

Caddy creates a **local** certificate authority and may request permission to add
its root certificate to your trust store. If automatic installation is unavailable,
run `caddy trust` as that same user, authorize the trust-store operation when
requested, and follow Caddy's instructions for browsers with a separate trust store.
Trust only this evaluation CA; do not bypass certificate validation. Keep Caddy
running and browse on the **same machine** as the two processes.

The complete example [Caddyfile](../examples/quickstart/Caddyfile) terminates TLS
on loopback `https://localhost:8443` and proxies to the loopback application. It is not a
public-domain HTTPS/HSTS or multi-host production recipe. Automatic HTTP redirects
are disabled, so the example does not also try to bind privileged port 80. Forwarded source headers
are overwritten; Blockwart's proxy trust allowlist stays empty for this local
trial, so source limiting uses the loopback peer. Production requires the exact
[trusted-proxy and HTTPS contract](deployment.md#https-reverse-proxy-contract).

## 3. Verify readiness and sign in

A local process probe can use HTTP without browser cookies:

```bash
curl --fail http://127.0.0.1:8000/api/health/ready
```

Expect HTTP 200 and `ok: true`. This proves readiness, **not** successful login.
Open **https://localhost:8443/auth**, sign in as `example-owner` with the password
you chose, then open **https://localhost:8443/**. Use HTTPS for the whole tour.

## 4. Take the tour

UI labels below use English; the language switcher also offers German. In this
UI, **Hardware** means the catalog kind `host` (physical machine), and **Host**
means `system` (runtime such as a VM/container). The example names make that
distinction explicit.

1. Start in **Inventory → Table**. Search for **Example service** and select its row
   (Enter or Space also works). The panel on the right, or at the bottom on a
   phone, shows **Example runtime** on **Example host** and the visible links.
   Close it with × to get the full table back. With no search, sort siblings by
   clicking a column heading or narrow the tree by health. **Unknown** matches
   assets without a known health state, not projects or runbooks. Following a
   connection in the panel opens the path to its row in the unfiltered tree.
2. Clear the search to see the whole example, select the service and switch to
   **Topology** (`/?view=topology`). Switching between placement and network
   keeps the selection without inferring any missing links. Follow the placement chain:
   **Example host → Example runtime → Example service**. Health stays **unknown**:
   importing a record is not evidence that a real service is healthy.
3. Switch to [**Graph**](graph-explorer.md). The runtime hosts the service;
   the runbook documents it. These arrows have different meanings. Neither
   means that the service depends on the runbook.
4. Select **Inspect Example service** and choose **Open details**. Read its
   purpose, inspection step, expected effect and verification. It is a **draft**.
   Blockwart stores the instruction but does not execute it, request a secret,
   or inspect your actual service.
5. Return to **Table**, select **Example service**, choose **Edit** in the
   panel, change **Summary** and save. Reload and check the new summary.
   This changes the catalog, not the service itself. For more than the overview,
   choose **Open details**. For a project or runbook this opens the same
   workspace as its name in the table or its entry in the main navigation.
   The workspace also links to the full catalog record. A preview keeps you
   in your current list.

![Fictional host, runtime and service in the placement view](images/quickstart-topology.png)

*Where does the service run? The same four-object seed used above, in the actual UI.*

![Draft inspection runbook linked to Example service](images/quickstart-runbook.png)

*How is it inspected? A linked, inert procedure, with separate expected effects and verification.*

### Navigate the inventory and knowledge workspaces

**Inventory** keeps **Table**, **Topology** and **Graph** together. **More types**
lists the remaining object kinds and counts; **Overview** shows connections
and health totals. Health is an asset property, not the progress of a project
or the approval state of a runbook.

Select **Projects** or **Runbooks** in the top navigation to browse those
areas directly. In the table, follow a project or runbook **name** to open
its contents. The **eye** or selecting the row instead opens a quick preview
without leaving the list. Use **Open project** or **Open runbook** in the
preview to continue. **Open details** still opens the full catalog object.
Visibility and edit actions depend on your permissions.

### Add your own first useful knowledge

Use a separate fresh database for a real catalog, following the
[installation and ownership bootstrap](deployment.md#local-package-run). An initial
reviewed seed/import is needed before startup; do not start empty and expect the UI
to bypass ownership readiness. Start with a **copy** of the
[single-host template](../seeds/first-host.example.yaml) and your own ID
and label, without secrets. For an existing source collection use the
[reviewed Markdown/YAML workflow](markdown-import.md).

In the demo catalog, choose **Add object**, then **Hardware** (`host`).
The placement is **At the top level, without a parent**. Enter a **Hostname**,
check or change the suggested ID, add a **Summary**, and save. If the ID is
already in use, change it in the returned form and try again. Blockwart does
not reserve IDs or create objects while you choose.

Use **Add object** again for a **Host** (`system`) under that machine, then
a **Service** under the runtime. Only permitted types and compatible parents
are offered. You become Owner of each new object. A placed child also inherits
subtree permissions; a top-level object or attached device does not. If the
parent becomes unavailable or is replaced, choose a placement again before
saving.

Create a draft Runbook root, fill its purpose/steps/verification, and enter
`service:demo-service` in **Applies to** (replace that reference when recording
your own service). You can leave the default source row untouched.
If you start a source, enter its title, URL and source ID, or remove that row.
Reopen those records and confirm placement and references. The bootstrap human
has these rights; other accounts need explicit object grants/root authority.

### Which search should I use?

Catalog search finds objects. [Workspace search](project-workspace.md#cross-project-workspace-search)
finds tasks, pages and chronology across readable projects. The following examples
use illustrative terms that are not in the four-object demo.

- **Find a physical host.** In the [catalog](api-v1.md#search-projection-matching-and-relevance),
  select **Hardware** (`kind=host`) and search for `Büro` (for example, in the
  location). The **Hosts** filter lists runtimes (`kind=system`) instead. Use
  `GET /api/v1/objects?kind=host&q=B%C3%BCro` or MCP `blockwart.search`
  with `kind=host` and `q=Büro`. Discovery alone permits identity matches,
  not matches on location or other details.
- **Find a task across projects.** Open [Workspace search](project-workspace.md#cross-project-workspace-search)
  at `/workspace/search?q=Renewal&kind=item`. Use the same query on
  `GET /api/v1/workspace/search` or MCP `blockwart.search_workspaces`.
  Items include tasks. Only projects you can read in detail contribute
  results. Add `project_id` to narrow this search to one project.
- **Search within a project.** The project's own workspace search also
  covers its curated project fields and access metadata. Use
  `GET /api/v1/projects/{id}/workspace/search?q=Renewal` or MCP
  `blockwart.search_project_workspace` with `object_id` and `q`. Filtering
  cross-project results by project does not expand their searchable fields.

## Troubleshooting and cleanup

- **Certificate warning:** finish local CA trust for this browser. Do not switch
  the login URL to HTTP; Secure cookies are intentional.
- **Login does not stick:** use `https://localhost:8443`, not a different host or
  direct HTTP; check both foreground process logs for startup errors.
- **Database errors:** check the named PostgreSQL database, authentication,
  network or socket access, and role permissions. The server does not
  initialize a database. For `graph_migration_required`, check whether this
  is a [legacy catalog](graph-migration.md) or a [recovery case](deployment.md#backup-and-forward-recovery).
  Do not seed an existing database.
- **`owner_catalog_empty` / `catalog_owner_missing`:** verify all commands used the
  same PostgreSQL database, that bootstrap included `--catalog-owner`, and
  that the seed import succeeded. Never weaken the readiness gate.
- **Seed input errors:** exit code 2 with `seed_error=unreadable_file`,
  `seed_error=invalid_yaml` or `seed_error=invalid_payload` means to check file
  access and UTF-8 encoding, YAML syntax, or the seed schema and references,
  respectively. The failed import commits no catalog changes.
- **No objects for another account:** authentication does not grant catalog
  visibility. Ask the operator to check scoped grants; do not broaden access just
  to make a demo query succeed.
- **Port already occupied:** stop this attempt and choose unused application/proxy
  ports consistently in both commands and the Caddyfile; do not stop unrelated services.

Stop Uvicorn and Caddy with Ctrl-C; for containers run
`docker compose -f compose.example.yaml down`. Preserve any data you want to keep.
Neither stopping the host process nor Compose cleanup removes the PostgreSQL
database. Keep it separate from a real catalog. See
[Caddy local HTTPS](https://caddyserver.com/docs/automatic-https#local-https) for
removing its evaluation CA trust when no longer needed. For production, continue
with [deployment](deployment.md), [backups](deployment.md#backup-and-forward-recovery),
[configuration](config.md) and [permissions](auth-rbac.md).
