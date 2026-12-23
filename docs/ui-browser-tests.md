# UI browser regression tests

From the repository root, use the normal Python development environment plus
Node.js (22 or 24), a locally installed Google Chrome and a compatible
`playwright-core` module resolvable by Node from `tests/`. To use an existing
installation outside the module search path, set `NODE_PATH` to the
`node_modules` directory containing `playwright-core`. Set `CHROME_BIN` to
the browser executable if it is not on PATH as `google-chrome`.

```sh
BLOCKWART_UI_BROWSER=1 python -m pytest -q -rs -s tests/test_ui_browser.py
```

The test skips with a reason without opt-in or when an executable or the module
is missing. Check for **passed**, not just a zero exit status. With prerequisites
present, launch errors and failed browser assertions fail pytest. Use `-s` to
see individual Node test results. No browser download or running server is needed.

The FastAPI TestClient renders the catalog, activity and service detail pages against
a temporary migrated SQLite database using synthetic records and test permissions.
It also renders the HTTP 422 response to an invalid monitoring interval. Chrome
receives these responses and their actual CSS and JavaScript via Playwright
request interception. Unexpected page requests are blocked and fail the test.
Each case gets an isolated browser context.

The tests cover host clicks and keyboard selection of services, including
inspector visibility and dismissal at 390, 1024 and 1440 CSS pixels wide.
A 390 px check exercises the column picker and its reset control. Desktop cases
cover health filtering, result counts, sorting services across hosts and interleaving
matching hosts with services before and after filtering, tree restoration, chronological sorting
of localized German activity dates, column preferences
across a reload, detail tabs, fragment navigation and the tab containing the
validation error. These are rendering and interaction checks, not tests of
live authentication, network transport or browser form submission.
