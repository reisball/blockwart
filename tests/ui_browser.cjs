// Run via pytest: the harness sends rendered responses over stdin.
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { before, after, test } = require("node:test");
const { chromium } = require("playwright-core");

const responses = JSON.parse(readFileSync(0, "utf8"));
const origin = "https://blockwart.test";
const host = 'tr[data-asset-ref="host:billing-host"]';
const service = 'tr[data-asset-ref="service:billing-api"]';
let browser;

before(async () => {
  browser = await chromium.launch({ executablePath: process.argv[2] });
});
after(async () => browser?.close());

function check(name, width, run, path = "/?lang=en") {
  test(name, async (t) => {
    const page = await browser.newPage({ viewport: { width, height: 844 }, serviceWorkers: "block" });
    t.after(() => page.close());
    page.setDefaultTimeout(3000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/*", (route) => {
      const url = new URL(route.request().url());
      const response = url.origin === origin && responses[url.pathname + url.search];
      if (response) return route.fulfill(response);
      errors.push("Unexpected request: " + url);
      return route.abort();
    });
    await page.goto(origin + path);
    await run(page);
    assert.deepEqual(errors, []);
  });
}

// Offscreen drawers can still pass Playwright's visibility check. Wait for the
// transition and hit-test the close control before Playwright can scroll to it.
async function inspect(page, ref, close) {
  const button = "[data-inspector-close]";
  await page.waitForFunction((selector) => {
    const node = document.querySelector(selector);
    const rect = node.getBoundingClientRect();
    const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
    return node.contains(hit);
  }, button);
  assert.equal(await page.locator("[data-inspector-ref]").innerText(), ref);
  assert.ok(await page.locator("[data-inspector-title]").isVisible());
  if (close === "Escape") await page.keyboard.press("Escape");
  else await page.locator(button).click();
  await page.waitForFunction(() => {
    const rect = document.querySelector("[data-inspector]").getBoundingClientRect();
    return rect.width === 0 || rect.left >= window.innerWidth;
  });
}

for (const width of [390, 1024, 1440]) {
  check("host group click opens a closable inspector at " + width, width, async (page) => {
    await page.locator(host + " strong").click();
    await inspect(page, "host:billing-host");
  });

  check("service Enter and Space open a closable inspector at " + width, width, async (page) => {
    await page.locator(host + " [data-tree-toggle]").click();
    const row = page.locator(service);
    await row.waitFor();
    await row.press("Enter");
    await inspect(page, "service:billing-api", "Escape");
    await row.press("Space");
    await inspect(page, "service:billing-api");
  });
}

check("health reset restores the collapsed tree", 1440, async (page) => {
  const row = page.locator(service);
  const toggle = page.locator(host + " [data-tree-toggle]");
  const healthy = page.locator('[data-health-filter="healthy"]');
  assert.equal(await row.isVisible(), false);
  await healthy.click();
  assert.ok(await row.isVisible());
  assert.equal(await page.locator('tr[data-asset-ref="service:ledger-api"]').isVisible(), false);
  await page.locator("[data-health-filter-reset]").click();
  assert.equal(await healthy.getAttribute("aria-pressed"), "false");
  assert.equal(await toggle.getAttribute("aria-expanded"), "false");
  assert.equal(await row.isVisible(), false);
  await toggle.click();
  assert.ok(await row.isVisible());
});

check("health matches update the heading and footer until reset", 1440, async (page) => {
  const heading = page.locator(".content-heading h1 + span");
  const footer = page.locator(".table-footer");
  const original = await heading.innerText();
  assert.equal(await footer.innerText(), "5 matching assets");
  for (const [health, count] of [["healthy", 2], ["degraded", 0]]) {
    await page.locator(`[data-health-filter="${health}"]`).click();
    assert.equal(await footer.innerText(), `${count} matching assets`);
    assert.equal(await heading.innerText(), `${count} matching assets`);
  }
  await page.locator("[data-health-filter-reset]").click();
  assert.equal(await footer.innerText(), "5 matching assets");
  assert.equal(await heading.innerText(), original);
});

for (const sortFirst of [false, true]) {
  const order = sortFirst ? "before" : "after";
  check(`Updated sorted ${order} Down interleaves hosts and services`, 1440, async (page) => {
    const updated = page.locator('th[data-col="updated"] button');
    const refs = () => page.locator("[data-catalog-table] tbody tr:visible")
      .evaluateAll((rows) => rows.map((row) => row.dataset.assetRef));
    const ascending = ["host:reports-host", "service:ledger-api", "host:billing-host"];
    if (sortFirst) await updated.click();
    await page.locator('[data-health-filter="down"]').click();
    if (!sortFirst) await updated.click();
    assert.deepEqual(await refs(), ascending);
    await updated.click();
    assert.deepEqual(await refs(), [...ascending].reverse());
    await page.locator("[data-health-filter-reset]").click();
    assert.deepEqual(await refs(), ["host:billing-host", "host:reports-host"]);
  });

  check(`Updated sorted ${order} Healthy orders matches across hosts`, 1440, async (page) => {
    const updated = page.locator('th[data-col="updated"] button');
    const healthy = page.locator('[data-health-filter="healthy"]');
    const refs = () => page.locator("[data-catalog-table] tbody tr:visible")
      .evaluateAll((rows) => rows.map((row) => row.dataset.assetRef));
    const newer = "service:billing-api";
    const older = "service:reports-api";
    await page.locator('[data-tree-level="2"]').click();
    if (sortFirst) await updated.click();
    const tree = await refs();
    assert.deepEqual(tree, ["host:billing-host", newer, "service:ledger-api", "host:reports-host", older]);
    await healthy.click();
    if (!sortFirst) await updated.click();
    assert.deepEqual(await refs(), [older, newer]);
    await updated.click();
    assert.deepEqual(await refs(), [newer, older]);
    await page.locator("[data-health-filter-reset]").click();
    assert.deepEqual(await refs(), tree);
    const header = page.locator('th[data-col="updated"]');
    assert.equal(await header.getAttribute("aria-sort"), sortFirst ? "ascending" : "none");
    await healthy.click();
    if (!sortFirst) await updated.click();
    assert.deepEqual(await refs(), [older, newer]);
    await healthy.click();
    assert.deepEqual(await refs(), tree);
  });
}

check("mobile column picker is not clipped by the toolbar", 390, async (page) => {
  await page.locator("[data-col-picker-toggle]").click();
  const box = await page.locator("[data-col-picker-menu]").boundingBox();
  assert.ok(box.x >= 0 && box.x + box.width <= 390, JSON.stringify(box));
  const reset = page.locator("[data-col-picker-reset]");
  assert.ok(await reset.evaluate((button) => {
    const rect = button.getBoundingClientRect();
    return button.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
  }));
  const checkbox = page.locator('[data-col-toggle="labels"]');
  await checkbox.check();
  await reset.click();
  assert.equal(await checkbox.isChecked(), false);
}, "/?lang=de");

check("German activity dates sort chronologically in both directions", 1440, async (page) => {
  assert.equal(await page.locator("html").getAttribute("lang"), "de");
  const dates = page.locator("tbody time");
  const timestamps = () => dates.evaluateAll((nodes) => nodes.map((node) => Date.parse(node.title)));
  const newestFirst = await timestamps();
  assert.ok(newestFirst.length > 1 && newestFirst.every(Number.isFinite));
  const sort = page.locator('th[data-sort-type="date"] button');
  await sort.click();
  assert.deepEqual(await timestamps(), [...newestFirst].sort((a, b) => a - b));
  await sort.click();
  assert.deepEqual(await timestamps(), newestFirst);
}, "/activity?lang=de");

check("column picker persists across reload and resets to defaults", 1440, async (page) => {
  const toggle = page.locator("[data-col-picker-toggle]");
  const checkbox = page.locator('[data-col-toggle="labels"]');
  const header = page.locator('th[data-col="labels"]');
  assert.equal(await header.isVisible(), false);
  await toggle.click();
  await checkbox.check();
  assert.ok(await header.isVisible());
  await page.reload();
  assert.ok(await header.isVisible());
  await page.locator(host + " [data-tree-toggle]").click();
  assert.ok(await page.locator(service + ' td[data-col="labels"]').isVisible());
  await toggle.click();
  assert.ok(await checkbox.isChecked());
  await page.locator("[data-col-picker-reset]").click();
  assert.equal(await header.isVisible(), false);
});

const detail = "/objects/billing-api?lang=en";
check("detail tabs and direct hash navigation", 1440, async (page) => {
  const monitoring = page.getByRole("tab", { name: /Monitoring/ });
  const title = page.locator("#monitoring-title");
  assert.equal(await title.isVisible(), false);
  await monitoring.click();
  assert.ok(await title.isVisible());
  await page.getByRole("tab", { name: /Overview/ }).click();
  assert.equal(await title.isVisible(), false);
  await page.goto(origin + "/?lang=en");
  await page.goto(origin + detail + "#monitoring-title");
  assert.equal(await monitoring.getAttribute("aria-selected"), "true");
  assert.ok(await title.isVisible());
}, detail);

check("validation response reveals the tab with the alert", 1440, async (page) => {
  const tab = page.getByRole("tab", { name: /Monitoring/ });
  assert.equal(await tab.getAttribute("aria-selected"), "true");
  assert.ok(await page.locator('[data-bw-tab-section="monitoring"] [role="alert"]').isVisible());
}, "/objects/billing-api/monitoring?lang=en");
