const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.BLOCKWART_CHROMIUM });
  const errors = [];
  try {
    for (const [user, locale, width, theme] of [
      ["reader", "en", 320, "dark"],
      ["operator", "de", 390, "light"],
      ["reader", "de", 1024, "light"],
      ["operator", "en", 1440, "dark"],
    ]) {
      const context = await browser.newContext({ baseURL: process.argv[2], viewport: {width, height: 800} });
      const page = await context.newPage();
      page.on("pageerror", e => errors.push(e.message));
      page.setDefaultTimeout(6500);
      await page.goto("/auth?lang=" + locale);
      await page.locator("[data-theme-value=" + theme + "]").click();
      await page.locator("[name=login]").fill(user);
      await page.locator("[name=password]").fill("synthetic-browser-password");
      await page.keyboard.press("Enter");
      await page.waitForURL("/");
      const row = page.locator('tr[data-asset-ref="service:web"]');
      const panel = page.locator('[data-inspected="service:web"]');
      const edit = page.locator("[data-inspect-edit]");
      // A project has a workflow status, not an "unknown" health reading.
      await page.locator("[data-status-select]").selectOption("unknown");
      const total = await page.locator('[data-filter-health="unknown"] b').textContent();
      const results = page.locator("[data-results]");
      assert.equal(await results.textContent(), (await results.getAttribute("data-pattern")).replace("{count}", total));
      assert.ok(await page.locator('tr[data-asset-ref="project:plan"]').isHidden());
      await page.locator("[data-status-select]").selectOption("");

      // Following the inspector into a collapsed branch must reveal its path.
      await page.locator('[data-tree-level="0"]').click();
      await page.locator('tr[data-asset-ref="host:edge-b"]').press("Enter");
      await page.locator('[data-inspected="host:edge-b"] [data-inspect-group=connections] summary').click();
      await page.locator('.inspect-connection[href^="/objects/runtime"]').click();
      const runtime = page.locator('tr[data-asset-ref="system:runtime"]');
      await page.locator('[data-inspected="system:runtime"]').waitFor();
      assert.equal(await page.locator('[data-tree-target="host:edge-b"]').getAttribute("aria-expanded"), "true");
      assert.ok(await runtime.isVisible());
      await page.locator('[data-inspected="system:runtime"] [data-inspect-group=connections] summary').click();
      await page.locator('.inspect-connection[href^="/objects/web"]').click();
      await panel.waitFor();
      assert.ok(await row.isVisible());
      await page.locator("[data-inspect-close]").click();
      await page.locator('[data-tree-level="2"]').click();
      await page.locator(".tree-column button").click();
      await page.locator("[data-status-select]").selectOption("unknown");
      await row.press("Enter");
      await panel.waitFor();
      assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme), theme);
      assert.equal(await edit.isVisible(), user === "operator");
      assert.equal(await page.locator("html").getAttribute("lang"), locale);
      if (user === "operator") {
        await edit.click();
        const draft = panel.locator('[name=summary]');
        const value = "Updated " + width;
        await draft.fill(value);
        await page.locator("[data-inspect-close]").click(); // dismiss confirmation, not draft
        assert.equal(await draft.inputValue(), value);
        let reads = 0;
        const countReads = request => {
          const url = new URL(request.url());
          if (url.pathname === "/objects/web" && url.searchParams.has("inspector")) reads++;
        };
        page.on("request", countReads);
        await panel.locator('button[type="submit"]').click();
        await panel.getByText(value, {exact: true}).waitFor();
        await page.waitForLoadState("load");
        page.off("request", countReads);
        assert.equal(reads, 1, "restore should request details only once");
        assert.equal(await page.locator("[data-status-select]").inputValue(), "unknown");
        assert.equal(await page.locator(".tree-column").getAttribute("aria-sort"), "ascending");
      }
      await page.locator('[data-lens="topology"]').click();
      await panel.waitFor();
      assert.equal(await page.locator('.selected[data-asset-ref="service:web"]').count(), 1);
      for (const mode of ["network", "placement"]) {
        await page.locator('.topology-mode-switch a[href*="topology_mode=' + mode + '"]').click();
        await page.waitForURL(url => url.searchParams.get("topology_mode") === mode);
        assert.equal(new URL(page.url()).searchParams.get("selected"), "web");
        await panel.waitFor();
      }
      await page.locator('[data-lens="graph"]').click();
      const neighbor = page.locator('.graph-vertex[data-inspect-url^="/objects/db"]');
      await neighbor.waitFor();
      await neighbor.press("Enter");
      await page.locator('[data-inspected="service:db"]').waitFor();
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
      if (width === 1440) {
        // Simulate the visibility events headless Chromium would otherwise
        // suppress. A suspended draft must not bring old graph paths back.
        await edit.click();
        const summary = page.locator('[data-inspected="service:db"] [name=summary]');
        await summary.fill("Graph draft");
        const visibility = hidden => page.evaluate(value => {
          Object.defineProperty(document, "hidden", {configurable: true, value});
          document.dispatchEvent(new Event("visibilitychange"));
        }, hidden);
        await visibility(true);
        assert.equal(await page.locator("main > *").count(), 0);
        await visibility(false);
        await summary.waitFor();
        assert.equal(await summary.inputValue(), "Graph draft");
        assert.equal(await page.locator(".graph-vertex").count(), 0);
        await page.locator('[data-inspected] button[type="submit"]').click();
        await page.locator('[data-inspected="service:db"]').getByText("Graph draft").waitFor();
        await neighbor.waitFor();
      }
      await page.locator('[data-lens="catalog"]').click();
      await page.locator('[data-inspected="service:db"]').waitFor();
      assert.ok(await page.locator('tr.selected[data-asset-ref="service:db"]').isVisible());
      await page.locator("[data-inspect-close]").click();
      assert.ok(!await page.locator("[data-inspector]").isVisible());
      if (width === 1440) {
        const second = await page.context().newPage();
        await second.goto(new URL("/?selected=web", page.url()).href);
        await second.locator("[data-inspect-edit]").click();
        await second.locator('[data-inspected] [name=summary]').fill("Conflicting change");
        await row.click();
        await edit.click();
        await panel.locator('[name=summary]').fill("Canonical change");
        await panel.locator('button[type="submit"]').click();
        await panel.getByText("Canonical change", {exact: true}).waitFor();
        await second.locator('[data-inspected] button[type="submit"]').click();
        await second.locator('[data-inspect-status] button').waitFor();
        assert.equal(await second.locator('[data-inspected] [name=summary]').inputValue(), "Conflicting change");
        await second.close();
        await page.reload();
        await panel.getByText("Canonical change", {exact: true}).waitFor();
      }
      await require("./context_return")(page, locale);
      await context.close();
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}

main().catch(e => { console.error(e); process.exitCode = 1; });
