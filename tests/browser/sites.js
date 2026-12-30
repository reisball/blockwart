const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

async function main() {
  const browser = await chromium.launch({executablePath: process.env.BLOCKWART_CHROMIUM});
  try {
    for (const [width, lang] of [[320, "de"], [768, "en"], [1440, "de"]]) {
      const page = await browser.newPage({baseURL: process.argv[2], viewport: {width, height: 900}});
      const errors = [];
      page.on("pageerror", e => errors.push(e.message));
      page.setDefaultTimeout(5000);
      await page.goto("/auth?lang=" + lang);
      await page.locator("[name=login]").fill("operator");
      await page.locator("[name=password]").fill("synthetic-browser-password");
      await page.keyboard.press("Enter");
      await page.waitForURL("/");
      await page.goto("/?view=catalog&kind=network");
      const copies = page.locator('tr[data-asset-ref="host:relay"]');
      assert.equal(await copies.count(), 3);
      await page.locator('tr[data-asset-ref="network:hill"] [data-tree-toggle]').click();
      assert.equal(await copies.evaluateAll(rows => rows.filter(row => row.hidden).length), 2);
      await page.locator('[data-tree-level="3"]').click();
      await copies.nth(1).press("Enter");
      await page.locator('[data-inspected="host:relay"]').waitFor();
      await page.locator('[data-lens=topology]').click();
      await page.locator('[data-inspected="host:relay"]').waitFor();
      assert.equal(await page.locator('.site-grid .selected').count(), 3);
      const close = page.locator("[data-inspect-close]");
      if (width <= 900) await close.click();
      const fold = page.locator(".site-card:not([data-site-group]) [data-fold-site]").first();
      await fold.press("Enter");
      assert.equal(await fold.getAttribute("aria-expanded"), "false");
      const route = page.locator("[data-site-route]");
      await route.selectOption({label: "Desktop → Gateway → 192.0.2.42/32"});
      await page.locator('.site-grid [data-step="3"][data-asset-ref="host:storage"]').waitFor();
      await page.locator(".route-wire").waitFor({state: "attached"});
      assert.equal(await fold.getAttribute("aria-expanded"), "true");
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
      await route.selectOption({label: "Desktop → Gateway → 198.51.100.0/24"});
      await page.locator('.site-grid [data-step="3"]').waitFor({state: "detached"});
      await page.locator("[data-site-view=links]").click();
      await page.locator('[data-edge-kind="vpn_on"] [data-asset-ref="network:remote"]').click();
      await page.locator('[data-inspected="network:remote"]').waitFor();
      assert.match(await page.locator("[data-lens=graph]").getAttribute("href"), /network%3Aremote/);
      await page.locator("[data-lens=graph]").click();
      const entry = page.locator(".graph-start");
      await entry.locator(".graph-role").waitFor();
      await entry.locator('a.graph-networks[href*="view=catalog"]').click();
      await page.locator('[data-inspected="network:remote"]').waitFor();
      assert.equal(await page.locator('tr.selected[data-asset-ref="network:remote"]').count(), 1);
      await page.locator("[data-inspect-edit]").click();
      const editor = page.locator('[data-inspected="network:remote"]');
      assert.equal(await editor.locator("[name=network_role]").inputValue(), "vpn_access");
      await editor.locator('[name=primary_name]').fill("Access " + width);
      await editor.locator('button[type="submit"]').click();
      await page.locator('tr[data-asset-ref="network:remote"] .asset-name strong')
        .filter({hasText: "Access " + width}).waitFor({state: "attached"});
      assert.deepEqual(errors, []);
      await page.close();
    }
  } finally { await browser.close(); }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
