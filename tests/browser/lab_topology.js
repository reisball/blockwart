const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright-core");

async function main() {
  const pages = JSON.parse(fs.readFileSync(0, "utf8"));
  const browser = await chromium.launch({executablePath: process.env.BLOCKWART_CHROMIUM});
  try {
    for (const [width, lang] of [[320, "de"], [1280, "en"]]) {
      const page = await browser.newPage({
        baseURL: "https://inventory.invalid", viewport: {width, height: 900},
      });
      const errors = [];
      page.on("pageerror", e => errors.push(e.message));
      page.setDefaultTimeout(4000);
      await page.route("**/*", route => {
        const url = new URL(route.request().url());
        if (url.pathname.startsWith("/static/")) {
          return route.fulfill({path: path.join(__dirname, "../../src/blockwart/ui/static", path.basename(url.pathname))});
        }
        const body = pages[url.pathname + url.search] || pages[url.pathname];
        if (!body) return route.abort();
        return route.fulfill({body, contentType: "text/html; charset=utf-8"});
      });
      const open = async url => {
        await page.goto(url + "&lang=" + lang);
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
      };
      const placement = "/?view=topology";
      await open(placement);
      const host = page.locator('[data-placement-fold="host:two"] > summary');
      const system = page.locator('[data-placement-fold="system:vm-a"] > summary');
      const api = page.locator('[data-asset-ref="service:api"]');
      assert.ok(await system.isHidden());
      await host.press("Enter");
      assert.ok(await system.isVisible() && await api.isHidden());
      await system.press("Space");
      assert.ok(await api.isVisible());
      await host.press("Enter");
      assert.ok(await api.isHidden());
      await host.press("Enter");
      assert.ok(await api.isVisible());
      await api.press("Enter");
      await page.locator('[data-inspected="service:api"]').waitFor();
      await system.press("Enter");
      await page.locator('[data-zoom-action="out"]').press("Enter");
      assert.ok(await api.isHidden());
      await page.locator('[data-zoom-action="center"]').press("Enter");
      assert.ok(await api.isVisible());
      await page.locator("[data-inspect-close]").click();
      const old = page.locator("[data-historical]");
      const style = await old.evaluate(el => ({
        checked: document.querySelector(".topology-history input").checked,
        hover: el.matches(":hover"), focus: el.matches(":focus-visible"),
        selected: el.matches(".is-inspected"), border: getComputedStyle(el).borderTopStyle,
      }));
      assert.equal(style.border, "dashed", JSON.stringify(style));
      await page.locator(".topology-history input").uncheck();
      assert.equal(await old.evaluate(el => getComputedStyle(el).borderTopStyle), "solid");
      for (const query of ["&q=api", "&selected=api"]) {
        await open(placement + query);
        assert.ok(await api.isVisible());
      }
      await open(placement + "&topology_mode=network&q=switch");
      await page.locator('[data-peers="downstream"] [data-asset-ref="host:desk"]').press("Enter");
      await page.locator('[data-inspected="host:desk"]').waitFor();
      await open(placement + "&topology_mode=network&network_view=sites&q=legacy");
      assert.ok(await page.locator(".site-assignment").isVisible());
      await open("/objects/graph/explore?start_ref=network:switch&layout=list");
      assert.ok(await page.locator(".graph-source").first().isVisible());
      assert.deepEqual(errors, []);
      await page.close();
    }
  } finally { await browser.close(); }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
