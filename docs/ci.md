# Reproducible Builds And CI

Blockwart targets Python 3.12 on Linux. Runtime and development dependency graphs are committed as
exact constraints in `requirements/runtime.txt` and `requirements/dev.txt`. The Docker base image
is pinned by digest, and the Python build backend versions are exact.

The package version is read statically from `blockwart.__version__` by
setuptools. The installed-wheel smoke checks that distribution metadata,
OpenAPI, liveness/readiness and the MCP initialization handshake agree.
See [Versioning](versioning.md) for release gates and version bumps.

## Install From The Committed Locks

For development:

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --constraint requirements/dev.txt ".[dev]"
```

For a runtime-only package install:

```bash
python -m pip install --constraint requirements/runtime.txt .
```

Do not update individual transitive versions by hand. The committed files are generated together
from `pyproject.toml`.

## Controlled Dependency Update

Use Python 3.12 on Linux and the exact compiler version:

```bash
python3.12 -m venv /tmp/blockwart-lock-venv
/tmp/blockwart-lock-venv/bin/python -m pip install --constraint requirements/dev.txt \
  "pip==26.3.1" "pip-tools==7.6.1"
PYTHON_BIN=/tmp/blockwart-lock-venv/bin/python \
  ./scripts/update-dependency-locks.sh --preserve
PYTHON_BIN=/tmp/blockwart-lock-venv/bin/python \
  ./scripts/update-dependency-locks.sh --check
```

The lock script requires pip 26.3.1 and pip-tools 7.6.1. Keep both versions aligned
with the bootstrap and development extra: pip-tools uses private pip APIs.
The bootstrap also constrains transitive dependencies such as Click to the development lock.

Pip vendors its own certifi bundle, independent of the project's certifi dependency
and the system trust store. Pip 26.3.1 vendors certifi 2026.10.23. The dependency
lock tests inspect the installed pip bundle for the absence of emSign G3
([GHSA-6q48-6c7w-9gw2](https://github.com/advisories/GHSA-6q48-6c7w-9gw2))
and C1/C3, matching the project's locked certifi policy. Pip 26.2.2 removed G3
but still included C1 and C3. This check does not cover the initial installer
used to create the development environment or the container base image.

For setuptools updates, keep `[build-system].requires`, the development extra, and the
generated development lock aligned; a lock-only bump makes the constrained development
install fail with `ResolutionImpossible`.

The `--preserve` command seeds each temporary body from its committed lock and passes
`--no-upgrade`, retaining compatible versions during focused updates. The default update
command starts from empty temporary lock bodies and passes `--upgrade` to resolve the newest
compatible runtime and development graphs. Both update modes stage both results before
copying either lock into the repository. A resolver failure leaves both files untouched.
Check mode also uses the committed versions and
fails for missing locks or graph changes caused by stale, removed, or incompatible requirements.
It does not modify committed lock files: it renders comparison candidates below a temporary
directory and compares them byte for byte with the committed locks. `pip` and `pip-tools` may
cache elsewhere.

Review the complete dependency diff, run the full proof below, and commit `pyproject.toml` and both
generated files together. A dependency update is not a deployment.

Routine version updates are reviewed and initiated deliberately; this
repository does not schedule Dependabot version-update pull requests.
Repository-level Dependabot alerts and security updates may still open a
focused pull request for a dependency with a known vulnerability.

## Disposable PostgreSQL prerequisite

PostgreSQL is the only application backend. The test suite, including
the installed-wheel proof, needs an explicit **disposable local server**.
Never use a production URL. Run as a **non-root user**: the release
rehearsal starts its own private PostgreSQL server with `initdb`.
Install PostgreSQL 17 server and client tools locally, including
`pg_dump` and `pg_restore` with `--restrict-key` support, `psql`, `initdb`
and `postgres` in the same bin directory. The test role must be able to
connect to `postgres` and create databases (`CREATEDB` or superuser).
For example, with Docker and matching local PostgreSQL tools:

```bash
docker run --detach --rm --name blockwart-dev-postgres \
  --publish 127.0.0.1:55432:5432 \
  --env POSTGRES_USER=blockwart --env POSTGRES_PASSWORD=blockwart \
  --env POSTGRES_DB=blockwart postgres:17
docker exec blockwart-dev-postgres pg_isready -h 127.0.0.1 -U blockwart
export BLOCKWART_TEST_PG_URL='postgresql+psycopg2://blockwart:blockwart@127.0.0.1:55432/blockwart'
```

Wait until PostgreSQL accepts connections. The example password is disposable
test data. Check the actual server, tools and role before running the proof:

```bash
pg_bin=$(./scripts/ci/pg-client.sh) || exit 1
export PATH="$pg_bin:$PATH"
python - <<'PYTHON'
import os
from sqlalchemy import create_engine, make_url, text
url = make_url(os.environ["BLOCKWART_TEST_PG_URL"]).set(database="postgres")
with create_engine(url).connect() as connection:
    assert connection.dialect.server_version_info[0] == 17
    assert connection.scalar(text(
        "SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname = current_user"
    )), "The disposable test role needs CREATEDB"
print("PostgreSQL test prerequisite passed")
PYTHON
```

Keep `BLOCKWART_TEST_PG_URL` exported. The full launcher and wheel smoke
refuse to run without it. It is not a fallback for the runtime setting
`BLOCKWART_DATABASE_URL`. In GitHub Actions the PostgreSQL 17 service
listens on port 5432. The tests run native programs, not client containers:
the release subprocesses use a clean environment and private Unix sockets.
Release workflow tests use synthetic Owners and run the application's database
readiness check against the candidate, published and restored catalogs. A matching
schema revision alone does not establish readiness. Temporary Git fixtures disable
commit signing locally; no developer signing key or global Git change is needed.
`scripts/ci/pg-client.sh` checks the installation next to `initdb` on PATH
and then `/usr/lib/postgresql/17/bin`. Without arguments it never installs
anything. The full Actions job uses `--provision` on disposable Ubuntu
runners only: if the tools are missing or outdated, it needs noninteractive
`sudo` and APT access to install the PostgreSQL 17 packages (using the
official PostgreSQL APT repository if needed) without creating a default
cluster. Preinstall the tools on runners without that access.
Remove only your example server after
testing with `docker stop blockwart-dev-postgres`.

## Shared controls in CI

Full CI and the presentation and graph PR profiles require a small Chrome
check using the disposable test database. It exercises search, inspection,
opening and return across Inventory, Projects and Runbooks. It compares
the open inventory menu with the catalog control, checks placement and
focus, and compares trigger images before and after dismissal in the same
browser. This avoids machine-specific reference images; it does not detect
a redesign of all controls together. Also use the
[visual comparison checklist](browser-ui.md#comparing-a-change).

To reproduce with Node, npm and Chrome, use the test database and Python
environment above and run `bash scripts/ci/browser-controls.sh`. This installs
only the locked test dependency in a temporary directory. With an existing
installation as below, run
`python -m pytest -q -s tests/test_ui_shared_layout.py tests/browser/inventory.py`.

## Local browser check: catalog and impact

Use the disposable PostgreSQL server and locked development install above.
The optional browser check also needs Node.js, a locally installed Chromium or
Chrome executable, and `playwright-core` available to Node. For example, with
a separate directory containing the Node module:

```bash
export NODE_PATH=/path/to/browser-tools/node_modules
export BLOCKWART_CHROMIUM=/path/to/chromium
node -p 'require("playwright-core/package.json").version'
python -m pytest -q -s tests/browser/catalog.py
```

The check starts the application on a temporary loopback port with seven synthetic
objects in a fresh test database. It signs in as a German-speaking viewer and
an English-speaking catalog owner. At 320, 390, 768, 1280 and 1440 CSS pixels
it filters by hardware, searches with **Ctrl+K**, selects the second host with
**Space**, opens details and impact with **Enter**, then uses **Shift+Tab**
and the catalog back link. It checks focus visibility, selected host, filters,
permission-dependent actions, table scrolling and page widths, including graph,
projects and workspace search. At 390 pixels the viewer has no editing
controls. The owner checks required-field feedback, adds and removes a
dependency, verifies both endpoints, starts and ends maintenance and checks
the active lifecycle and saved manual state after reload. These are emulated
viewports, not physical devices.

On an unlinked test host the browser also checks that the reader cannot
delete, that Escape and Cancel restore keyboard focus without a request,
and that explicit confirmation submits the intended revision exactly once.

For structured catalog edits, run
`python -m pytest -q -s tests/browser/structured_forms.py` in the same setup.
It verifies explicit UTC offsets outside the browser timezone, label selection,
keyboard navigation, a rejected route and its corrected JSON round trip.
It also submits blank research findings and checks stored command text
after native Runbook form submissions.

For [research previews](project-research-links.md), run
`python -m pytest -q -s tests/browser/research_links.py` with the same setup.
Two synthetic projects exercise in-place inspection followed by cancellation
and confirmation for a citation, its replacement and a new task. The check
also simulates hiding and restoring the tab to verify that the preview is
discarded without resubmitting the form.

Run `python -m pytest -q -s tests/browser/guided_creation.py` with the same
setup for guided catalog creation. It checks keyboard navigation, placement
and ownership hints, local ID suggestions, duplicate recovery, cancellation
and both write paths in English and German at 1280 and 320 CSS pixels.
It also submits Runbook forms with untouched and incomplete
sources through both the dialog and the direct root form. It exercises
direct Host and System creation without JavaScript, required categories,
kind switches and a Network creation retry. Run
`python -m pytest -q tests/test_guided_creation.py` for database checks of
parent replacement and permission changes during submission.

For the combined table, topology and graph, run
`python -m pytest -q -s tests/browser/explorer.py` in the same setup.
This exercises keyboard selection, mobile details, the two themes and languages,
read-only vs writable access, draft cancellation, retaining the selection across
views and a concurrent edit rejected with the original draft intact. It checks
contextual return from details, including filtered table state, topology and
graph selection, zoom and scroll. Run
`python -m pytest -q -s tests/browser/inspector.py` for the counted sections,
fixed action bar, inline hardware, software, network and connection forms,
including both read-only and writable sessions.

For the inventory and the Projects and Runbooks workspaces, run
`python -m pytest -q -s tests/browser/knowledge.py` with that setup. It checks
normal opening from the table, inspector and area navigation, keyboard
access to the compact filters and quick previews, and return to the selected
row at mobile and desktop widths. It exercises filtered lists without implicit
selection, native creation dialog dismissal, section changes and return to
the selected row. It also checks the shared graph navigation and compares
the reading track across entry points at 2560 CSS pixels. Use the
[interaction matrix](browser-ui.md) for cross-area visual acceptance.

For the networks table and site map, run
`python -m pytest -q -s tests/browser/sites.py` with that setup. It checks
selection across a multi-homed asset's occurrences, keyboard navigation,
collapsing sites, route highlighting, connections and graph links in German
and English at 320, 768 and 1440 CSS pixels.

For shared navigation, run `python -m pytest -q -s tests/browser/navigation.py`
in the same setup. It follows catalog → attention → object → projects → project
workspace → activity and back with both languages and both themes. It checks
keyboard access to content, language and settings, links and browser history,
filters, selection, permission-dependent actions and header bounds at emulated
320 and 1280 CSS pixels. It also checks grant previews before and after a
conflicting edit in another tab, then searches for a recipient and previews
a scope before returning to the filtered network topology.

The normal CI suite covers server-rendered pages, permissions and impact queries;
its Node field-order checks do not run a browser. This local check requires the
explicit file path and is not part of default pytest discovery or the CI gate.

## Choosing a CI proof

GitHub Actions retains the required **`verify`** check. Pull requests and pushes to
`main` always create a workflow. New revisions supersede older runs **of the
same PR only**. Manual dispatch (including pre-release validation) and the
nightly schedule at 02:23 UTC select full verification. For a release, run
the manual workflow **on the intended revision**, check its SHA and require
a passing full run. Dispatch does not build a release or deploy anything.

The dependency-free decision uses exact sets in
[`focus.py`](../scripts/ci/focus.py) and [the classifier](../scripts/ci/classify_changes.py).
Do not infer safety from a file extension. Recheck packaging and consumers
before adding a path or changing how a listed file is used.

- **Docs**: contributor/security-reporting prose (`CONTRIBUTING.md`,
  `SECURITY.md`) or changes confined to the audited user guides. Guides
  copied into images receive content checks, **not** a fresh image build.
  Do not list release evidence, package metadata or executable examples as guides.
- **Focused / client**: the specific skill guides, client selection example
  and its test from #459. Exercise the selection, full MCP workflows, manifest
  and project instructions. Only this profile allows new named files.
- **Focused / presentation**: existing app/explorer styles. Check key and
  placeholder parity, stylesheet and personalized caching, instruction
  paragraph formatting, rendering, field ordering, UI access, project
  context and graph views.
- **Focused / graph**: graph navigation script, styles and three display
  templates, optionally together with their two guides and presentation
  assets. Include path traversal, query limits, client parity and the English and
  German Project record → context → object → original record round trips.
  Authorization handlers, Python services and shared templates are not listed.
- **Full**: every other change, including the CI itself, mixed profiles,
  auth, shared code, packaging, lock files, migration, configuration, unknown
  paths and uncertain Git history. The DE/EN catalogs supply text asserted
  across features; `docs/runbooks.md` contains schema-checked examples.
  Both require full verification. New profiles exclude file deletions,
  renames, symlinks, submodules and executable files. The original two root
  prose files still permit deletions and renames within that pair.

Focused PRs use the locked install and PostgreSQL 17. They run prose,
routing, lint and field-order checks and compare the selected JUnit
report with an independent collection, rejecting skipped or missing cases.
They do **not** attest to the entire product, container or wheel.
Reproduce after configuring the disposable database described above:

```bash
python scripts/ci/focus.py guides
python scripts/ci/focus.py client
python scripts/ci/focus.py presentation
python scripts/ci/focus.py graph
```

### Measurement (#503)

The ten successful PRs immediately before #502 took a median 28m55s;
the combined backend smoke and pytest step accounted for 88% of aggregate
elapsed time. Replaying the 40 most recent first-parent merges through #502
selected client for #459 and full for the other 39, including #424, #460
and #502. File selection alone cannot fix full-run latency.

The client command on the combined change set took 48s for 72 tests; the
presentation command took 4m53s for 196 tests and the graph profile took
5m07s for 262 tests. These local diagnostics
include disposable PostgreSQL startup and teardown but not hosted queue,
checkout, install or the final gate. The under-two-minute docs and three-
to-eight-minute focused goals are targets, not timing assertions. Compare
workflow creation through completion and individual job durations; parallel
jobs may spend more total runner time even when elapsed time drops.

### Reusing an exact PR proof on main

An ordinary two-parent merge into a public GitHub repository can reuse the
tested result without a second application build. The PR job records its
number and checked-out test merge SHA in a successful final step. Focused runs
also record their profile. The PR head alone is **not** the tested revision. On a main
push, `scripts/ci/merge_proof.py` checks the merged PR, the unique successful
first-attempt pull request run of this workflow for that head, successful
classification, verification, matching proof job and marker. A focused marker
can only be used for the same independently selected profile, never a full proof. It resolves the test merge
commit and requires exactly the same ordered parents (previous main, PR head)
and Git tree as the pushed merge. A different commit message or timestamp is OK.

The main run links the original proof in the classification summary. Its
`merge` job verifies the checkout SHA and runs the routing tests. No new package or
container is built for distribution. A passing merge check is not a release
artifact or evidence that a container was rebuilt with the main SHA.

The lookup reads public GitHub REST metadata without credentials or additional
workflow permissions. Transient network errors, HTTP 404/408/429 and selected
server errors get up to two retries with short delays. If unavailable, rate
limited, missing, ambiguous or
inconsistent, it keeps the full run. This also applies to direct pushes,
rebases, squashes, changed bases, older PRs without the marker, fork PRs
and private repositories. The existing audited prose path is unchanged.
The required `verify` check still runs on the exact main commit.

### Reliable changed-file detection

Checkout fetches complete history. The dependency-free classifier reads the
host's event JSON rather than interpolating event data into shell commands:

- Pull requests use the merge base of the event's base/head commit IDs through
  the head, not merely the last commit. A head checkout is supported. For a
  synthetic merge checkout, both parents must match the event base/head, and
  the diff from base to the actual merge result is also checked.
- Pushes use the complete event `before..after` range, require `after` to match
  the checkout and require a fast-forward history. This includes every commit
  in a multi-commit push.
- Missing/invalid event fields or commits, shallow or unrelated history,
  ambiguous merge bases, new-branch/all-zero `before`, force pushes, unexpected checkout shapes,
  unsupported events, empty diffs and any other uncertain diff select `full`.
  An actual classifier job error (for example, failed checkout or failure to
  write its output) fails the final gate instead of silently skipping proof.

### Lightweight proof and the required gate

The docs job has **no PostgreSQL service, dependency/application install, pytest
application suite, wheel build, Docker build or smoke tests**. It sets up Python
3.12 and runs only these offline, standard-library checks:

```bash
python scripts/ci/check_docs.py
python scripts/ci/focus.py guides
python -m unittest discover -s tests/ci -p 'test_*.py' -v
```

The prose checker verifies UTF-8, nonempty files with final newlines, no trailing
whitespace/conflict markers, closed fenced code blocks and existing in-repository
inline local Markdown link targets (outside code fences). It does not fetch
remote URLs or validate fragment anchors. Absent/deleted prose files are allowed.
The regression suite builds disposable local Git histories to exercise PR and
push ranges, merged/diverged PRs, mixed changes, renames, deletions, file modes,
missing/shallow history, malformed events and fallback behavior.

`verify` succeeds only when classification succeeded, all selected jobs succeeded
and all unselected jobs were skipped. Full runs must also provide all four
individual partition receipts. A failed, cancelled, unexpectedly skipped or
missing required job, or a missing/unknown mode, is never accepted. Expected
heavy-job skipping on the docs path is distinguished from missing required
proof. Whole-workflow cancellation likewise cannot supply a successful required
check. No branch-protection change is needed; `verify` keeps its existing name.
The full job retains its **60-minute** timeout.

Focused local routing/workflow checks (using the locked development environment)
are:

```bash
python -m unittest discover -s tests/ci -p 'test_*.py' -v
pytest -q -ra tests/ci/test_docs_ci.py tests/test_ci_workflow.py
actionlint .github/workflows/ci.yml
```

The workflow tests execute the actual required-gate shell across all combinations
of routing and proof outcomes (93,750 combinations plus 16 malformed or
missing partition results), and execute the actual lightweight shell in a
disposable repository after a concrete prose-only push. This is local routing
and command proof, not a claim that a hosted GitHub run has completed.

## Contract Proof

The local equivalent of the [GitHub workflow](../.github/workflows/ci.yml) assumes
the locked development install,
`actionlint`, Node.js, a working Docker daemon and the PostgreSQL prerequisite above.
Command-scoped `PYTHONPATH=src` makes local OpenAPI checks inspect the working
tree after edits to a non-editable install; do not export it globally into the
installed-package smoke.

```bash
./scripts/update-dependency-locks.sh --check
actionlint .github/workflows/ci.yml
python scripts/ci/check_docs.py
ruff check --no-cache .
python -m compileall -q src tests scripts
BLOCKWART_DATABASE_URL="$BLOCKWART_TEST_PG_URL" PYTHONPATH=src python scripts/update_openapi_contract.py --check
node tests/test_create_field_order.js
(
  set -e
  proof=$(mktemp -d)
  trap 'rm -rf "$proof"' EXIT
  BLOCKWART_DATABASE_URL="$BLOCKWART_TEST_PG_URL" \
    PYTHONPATH=src python scripts/ci/credential_safe_smoke.py --export-bao "$proof/bao"
  export BLOCKWART_TEST_BAO_BINARY="$proof/bao"
  bash scripts/ci/run-tests.sh
)
./scripts/ci/package-smoke.sh
REVISION="$(git rev-parse HEAD)"
docker build \
  --build-arg "BLOCKWART_BUILD_REVISION=$REVISION" \
  --tag "blockwart-ci:$REVISION" \
  .
./scripts/ci/container-smoke.sh "blockwart-ci:$REVISION" "$REVISION"
```

The package smoke builds a wheel, installs it into a clean virtual environment, changes to a
directory outside the repository, initializes a fresh PostgreSQL database
with the installed `blockwart-db upgrade`, starts `blockwart-start`, loads packaged templates and static
assets, runs the relationship-integrity diagnostic, and verifies the complete
MCP tool catalog. Its read/write, preview, Project-workspace, coverage, attention,
activity, comment, audit, grant-management, and ownerless-adoption calls use the
installed `blockwart-mcp` console command. The stdio client and `--doctor` both use
the disposable API URL and fixture token, not inherited client settings.
The smoke's `mcp_calls` summary is a
fixed label, not an independently measured count of calls or per-tool coverage.
It also proves identical same-commit
wrapper/API metadata and a fail-fast incompatible diagnosis for a deliberately
reduced materialized tool catalog through both installed CLI paths. Before
seeding it bootstraps the first catalog owner without an anchor, proves that
`blockwart-seed` refuses to run without `--owner-login` (exit 2,
`seed_error=owner_principal_required`), seeds with that explicit first Owner,
and runs the read-only `blockwart-db owners` report. Before starting, it plants
one legacy ownerless object. The report must exit 1, name that object and emit
`database_owners_attention`. Both wheel and container startup must exit 1 with
`startup_error=owner_coverage_incomplete`; a timeout is not a refusal. Then the installed
`blockwart-db adopt-owners` previews it for the explicit catalog owner, applies
it with the preview's plan digest, and a rerun adopts nothing.
The MCP proof then recovers a second, post-start legacy ownerless object through
`blockwart.adopt_ownerless_object` and verifies its resulting Owner coverage.
It additionally proves the delegated root-Project authority over REST:
a principal holding only `catalog_role = project_creator` creates one root
Project with Owner/self, is refused a root host, and sees no other object. It
also runs the read-only service-interface
normalization, placement-state, network-classification, and canonical-Project plans from outside
the source tree, plus the canonical-Runbook classification plan, the write-free synthetic
Knowledge plan, and the installed reviewed-apply machine schemas. Productive Knowledge apply is
covered only with synthetic PostgreSQL catalogs in pytest; package smoke never mutates its seeded
catalog through this workflow.
The installed-package proof also resolves `blockwart-source-coverage` and validates that its
manifest, target-evidence, and result schemas can be printed outside the source tree; it does not
perform a private collection or coverage record.
It also resolves the installed `blockwart-release` entry point and validates
that the release specification, manifest, report, pointer, status, and error
JSON Schemas can be printed outside the source tree. CI never invokes its apply
mode or touches a host service.

The wheel smoke compares a seeded graph query over REST and MCP. A second
fresh database proves that the normal installer creates the graph declarations
and supports a three-hop impact path over both transports. Both databases
are generated and dropped by the smoke; the supplied database is not upgraded.

The container smoke runs a separate PostgreSQL 17 instance on an internal
Docker network without published ports. Startup must reject an uninitialized
database and, after explicit installation, an empty catalog without an Owner.
The smoke writes legacy objects at the historical Alembic baseline, advances
to the supported 0034 source revision, dumps it, restores separate backup
and target databases and runs the packaged [offline migration](graph-migration.md)
in preview and apply modes. It explicitly selects the target catalog owner.
Next it proves that the image refuses to start with `startup_error=owner_coverage_incomplete`,
and repairs it with the packaged `blockwart-db adopt-owners` preview, digest-bound apply, and
no-op rerun before starting that candidate. It checks the graph declarations,
unchanged legacy JSON and PostgreSQL heap/index integrity (`pg_amcheck`).
The smoke reports success only after removing its containers and network.
A failed removal requires confirmation that the resource is absent. Otherwise
cleanup reports the failure and preserves any earlier verification exit code.
The candidate must also pass
`blockwart-db integrity` plus the read-only `blockwart-db interfaces` and
`blockwart-db placements` and `blockwart-db monitoring` plans. The monitoring
plan is read-only and never resolves or contacts a catalog target.

The OpenAPI snapshot at `tests/contracts/openapi.json` is an intentionally reviewed machine
contract. After an approved API change, update and review it with:

```bash
BLOCKWART_DATABASE_URL="$BLOCKWART_TEST_PG_URL" PYTHONPATH=src python scripts/update_openapi_contract.py
```

CI uses no live Blockwart instance, production database, or production secret. A
trusted Linux runner labeled `ubuntu-latest` must support the immutable
`actions/checkout` v4.4.0 and `actions/setup-python` v5.6.0 commit pins, Python
3.12, `curl`, and a working Docker daemon. The workflow grants only read access
to repository contents and never exposes a repository secret to pull requests.
Before installing
dependencies, the workflow records load average, Linux pressure-stall information,
root-filesystem usage, and a compact Docker summary so host-level resource starvation can be
distinguished from product failures. Runner provisioning and automated deployment are separate
infrastructure tasks.

Service-monitoring tests never contact a live target. They inject deterministic
resolver/socket adapter results and use documentation address ranges only. The
package and container smoke paths leave the poller disabled and the target
allowlist empty; their monitoring database plan is read-only.

`actionlint` checks workflow syntax; runtime
success is tied to the exact CI revision, not to a historical migration run.
CI success does not imply deployment or production readiness.

## Historical migration verification

The completed [GitHub migration](github-migration.md) retained successful
same-source parity runs on:

- imported commit `8d0bd2fcb097c09f1be8863539ef6527f3745d82`
  ([run #1](https://github.com/reisball/blockwart/actions/runs/30751416724));
- post-cutover commit `ca83e17a0c8bb8b605ab661d8c9e57fe883bbcb9`
  ([run #2](https://github.com/reisball/blockwart/actions/runs/30752565755)).

These are historical evidence only, not verification of current HEAD or a
requirement to recreate the original host environment.

### Credential-safe review regressions

The focused suite covers local synthetic HTTP proxy/redirect/error boundaries,
bootstrap recovery files and API/UI/MCP authorization across the backend gap:

```bash
pytest -q tests/test_credential_safe.py tests/test_credential_safe_ui.py tests/test_safe_transport.py tests/test_safe_backend_bootstrap.py tests/test_safe_postgresql.py
```

The PostgreSQL module uses `BLOCKWART_TEST_PG_URL` above and creates/drops its own
random databases. Skipped tests never prove the PostgreSQL lock behavior. The real optional-backend smoke
also checks operator recovery-share persistence and the runtime-only credential
directory, without printing initialization material. It records each long-running
container ID before starting it, so even a failed start can be cleaned up before
image removal. The audit fault check waits for HTTP 503 and verifies recovery.
For each of nine supervisor rotations, a fresh operation must grow the replacement
file within the deadline; a changed inode alone is not enough.

## Read performance regression tests

Run `pytest -q -ra tests/test_read_cost.py tests/test_read_projection_budget.py`
with the disposable PostgreSQL server described above. These tests are part
of normal pytest discovery. Keep response byte budgets separate from read costs.

- Compare 10 and 300 tasks. The project lookup, current records and ordered
  events need three SELECTs per page or standalone hierarchy. The fixture
  has no external references. The larger tree spans multiple UI pages.
- Add 5,000 unrelated hosts and 2,500 relationships to a fixed neighborhood.
  A one-ID summary page including its total needs at most four SELECTs
  (count, IDs, placement edges, objects). A mixed known-ID batch needs at
  most three (edges, objects, comments). Count ORM loads too, so one unbounded
  SELECT cannot pass just because it executes once.

Use `measure_reads` from `tests/read_cost.py` inside a fresh session per call.
Construct fixtures and the synthetic policy before measuring. Authentication,
global permission materialization and template rendering are separate costs.
The resolver still computes the policy fingerprint for a page. Report elapsed
time only as a local diagnostic. Never use wall-clock timing as a CI threshold.


### Required execution evidence and test isolation

Full verification runs the field-order JavaScript assertions directly and requires
the Node-backed event test. It reuses the executable already verified during
the pinned optional backend image build. The native tests start disposable
loopback instances with fresh data, not a deployed service. Five audit cases
cover session expiry, audit failures, lost responses and pre-send outcomes;
five maintenance cases exercise restart and interrupted initialization.
Full verification also requires the PostgreSQL archive recovery cases for clean
installation and both legacy backends, interrupted installation and explicit
staging. SQLite files serve only as offline import fixtures, never as the
application database. These checks are required on **every full run**, in
addition to the container smoke.
The disposable server processes use a private home; the development server
does not store a CLI token. The evidence checker independently collects the
suite without subset options and compares exact class and parameterized case
names against JUnit results. Mandatory backend and Node cases remain required
even if a module disappears. Missing, duplicate, unexpected, failed and skipped cases
fail the proof. Reports are temporary and not published. For a local subset, plain pytest still
supports optional prerequisites; retain skip reasons and do not claim a full
proof for that run.

On the full path, plan the complete test inventory once in `classify`.
Run the contract, package and container checks alongside a four-job
regression matrix, each with its own PostgreSQL service. Test counts and
database fixture use estimate load; they do not decide eligibility. Each
partition independently reconstructs the plan and verifies the same digest
over all case identities and assignments. Missing, duplicate
or overlapping assignments fail. A collection-time skip fails both planning
and independent inventory reconstruction with the skipped path, even when
the module contributes no test cases. Only partition 0 needs the real native
backend. The faster parallel group from `scripts/ci/parallel-tests.txt` and
the remaining tests each retain one worker per runner. New files go into
the remaining group, which keeps shared external resources apart from the
parallel group. Both workers must pass, with private caches and temporary
directories. Collection and execution ignore pytest subset options.

For matrix reproduction use the same test dependencies and PostgreSQL 17
client tools as above. Provide the verified binary from the native smoke
via `BLOCKWART_TEST_BAO_BINARY` on partition 0. Use a separate disposable
database service per concurrent partition.

```bash
python scripts/ci/regression.py plan
# Set EXPECTED_INVENTORY to the printed inventory digest.
python scripts/ci/regression.py run 0  # repeat with 1, 2 and 3
```

The two-process `bash scripts/ci/run-tests.sh` remains the single-runner
alternative. For serial diagnosis use `python -m pytest -q -ra` with the same
prerequisites.

Both workers use PostgreSQL. The standard Alembic fixture clones an empty
graph database migrated once per pytest process. Each case opens its own
randomly named database and engine. The explicit factory performs a fresh
installation per call; tests that need a blank database use `pg_url_factory`.
For a pre-graph database use the legacy fixture or run Alembic to the specific
historical revision. Shared API client and catalog-root fixtures live in test
support modules, outside the collected tests that use them.

## Household inventory and topology

Use the same isolated PostgreSQL and Chromium browser setup described
above. Run `python -m pytest -q -s tests/browser/inventory.py tests/browser/lab_topology.py`.
Exercise restricted access, same-listener filters, inspector selection and
return, rule and room changes, placement folds, category counts, site links
and graph scope. The companion `tests/test_lab_*.py` and
`tests/test_inventory_views.py` cover shared queries, permissions and writes.
See the [cross-view acceptance list](browser-ui.md).
