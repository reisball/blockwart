# Build, test and package

[Documentation](README.md) · [Architecture](architecture.md) · [Verification](verification.md)

Use a clean source checkout. The development workflow uses Ubuntu x86-64 in WSL for Rust, Python 3.10+ and OpenSSL for integration tests, and Windows with Node.js, npm and Chrome for browser tests. Rust must support edition 2024. Keep build artifacts and local catalogs outside commits. Never point tests at a running user catalog.

## Repository layout

| Directory | Contents |
| --- | --- |
| `src/`, `web/` | Rust server and Svelte application |
| `agents/`, `skills/` | MCP schema, stdio adapter, OpenClaw helpers and the Blockwart skill |
| `deploy/` | Package templates, installer, access settings and updater. Platform launchers and the service unit live in `windows/` and `linux/` |
| `scripts/` | UI build and local ZIP assembly |
| `docs/`, `examples/` | Guides, verification notes and synthetic catalogs |
| `tests/`, `.github/ci/` | Test suites and CI orchestration |

Use the checkout for development. Run the installation and startup commands from the extracted package. The packager puts the launchers and agent helpers beside the installed program and preserves the paths required by existing 0.3.1 updaters. Editing a template under `deploy/` changes the next build.

## Build from source

In PowerShell, from the checkout root, install the locked UI dependencies and compile the browser assets.

```powershell
npm ci
npm run build
python -X utf8 tests/docs.py
```

In Ubuntu from the same directory, build the Rust binary, run unit tests and copy the executable to the path used by the launcher. These commands assume Cargo's default target directory.

```bash
cargo build --locked
cargo test --locked
install -Dm755 target/debug/blockwart-local bin/blockwart-mcp
```

The embedded database makes the first build resource intensive. The pilot package uses the development profile. If using a custom Cargo target directory, substitute its path. Rebuild Rust after editing [tools.json](../agents/tools.json), which the server embeds at compile time. Rebuild the UI after editing browser source, either setup guide, the SVG or the skill.

## Continuous integration

Batch related issues in one PR, keep their commits and closing references distinct, and use draft mode for intermediate pushes. Blockwart CI runs on opening, reopening, updating or marking a non-draft PR ready. New runs supersede older ones on the same PR. Branch pushes without a PR are quiet. Manual dispatch always requests the full checks.

The PR checks GitHub's proposed merge. After a normal merge to `main`, CI compares both parents, the pushed base and the resulting tree with the latest successful PR run and its completed `verify` job. A match needs only a dependency cache check. Direct pushes, squash or rebase merges, changed results, missing evidence and API errors run the full suite.

The cache holds Cargo registry downloads and compiled dependencies on Ubuntu, keyed by architecture, Rust version and Cargo inputs. Cargo revalidates partial matches. The workspace binary is removed from new cache entries after copying it to `bin/`. A cache miss on a verified merge builds the shared dependencies on `main` because other PRs cannot reuse a PR's private cache.

The scheduler restart test runs from `cargo test --locked` and needs Python 3 and OpenSSL. Its controlled clock exists only in the Rust test executable. The fixture uses disposable storage and loopback ports.

The full job builds the UI and Rust server once and checks documentation, unit tests and first-run setup. It runs the API/MCP, Chrome and package suites in parallel on the same runner. Each has a separate catalog. API tests use port 39742 with `--parallel-ui`, Chrome uses 39764, and packaging uses temporary ports. Every suite must pass. CI publishes no installation package and performs no deployment.

To reproduce the CI checks on Linux x86-64, use a fresh checkout with Rust 1.101.0, Node.js 24, Python 3.11+ (for `tomllib`), OpenSSL and Google Chrome. Run both build blocks above, then:

```bash
node tests/setup-passwords.mjs
bash .github/ci/suites.sh
```

The browser runner starts and stops the fixture described below. Use **either** this runner **or** the manual browser steps, not both. The package check exercises the Linux server and web assets, not the Windows launcher.

## Regression tests

Use free loopback ports 39743–39746, 39764 and 39765. Run one command at a time in Ubuntu. The first two commands create new disposable directories and stop their own servers.

```bash
python3 tests/verify.py
python3 tests/catalog.py
python3 tests/ui_fixture.py
```

The third command expects a fresh `test-runtime/suite`. It keeps a synthetic instance on 39764 until a done file appears or the timeout expires. Use a fresh checkout for a repeat. After the running marker appears, use a second terminal in PowerShell.

```powershell
$env:BW_TEST_PORT = '39764'
node tests/preferences.mjs
node tests/browser.mjs
node tests/graph.mjs
node tests/wallet.mjs
node tests/source-ui.mjs
python -X utf8 tests/workflows.py
node tests/live-ui.mjs
Set-Content -LiteralPath 'test-runtime/suite/done' -Value 'ok'
```

The tests use disposable account names and synthetic values. Treat test files and screenshots as private. Recovery and provider tests use temporary catalogs and loopback fixtures. See the [German test notes](verification-de.md) for the optional isolated OpenClaw and Python MCP dependencies.

## UI conventions

English is the source language. Add interface strings with the translator and pair them in the German dictionary. Use the shared preference controls, theme variables and date formatters. Keep technical keys stable across languages. Verify both themes, a new English session, saved preferences, focus and a narrow viewport.

## Package

Run `python -X utf8 scripts/package-local.py` from the root after the builds. It writes the local ZIP, checksum and separate skill ZIP. The packager reads explicit application files, tests and documentation and verifies the archive byte for byte. Extract a new test copy and repeat the checks. The installer copies only runtime files and documentation. No publication step runs.
