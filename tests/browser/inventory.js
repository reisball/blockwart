const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

// Wait for two identical frames: Chromium can still be painting the focus ring.
async function stableImage(trigger) {
  let previous;
  for (let frame = 0; frame < 4; frame++) {
    const current = await trigger.screenshot({ animations: "disabled" });
    if (previous && current.equals(previous)) return current;
    previous = current;
  }
  assert.fail("filter did not settle");
}

// Compare with the real catalog control under the same browser, font and theme.
async function checkMenu(page, menu) {
  const trigger = menu.locator("summary");
  const heading = page.locator(".query-bar");
  const top = (await heading.boundingBox()).y;
  const before = await stableImage(trigger);
  await trigger.press("Enter");
  assert.equal((await heading.boundingBox()).y, top, "opening a filter must not displace results");
  const panel = menu.locator(".filter-options");
  const box = await panel.boundingBox();
  assert.ok(box && box.width && box.height && box.x >= 0 && box.x + box.width <= page.viewportSize().width);
  assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth));
  // Even an empty inventory must fit a label and its selection side by side.
  const exposure = panel.locator("select[name=exposure]");
  if (await exposure.count()) {
    assert.ok(await exposure.evaluate(el => {
      const label = document.createRange();
      label.selectNodeContents(el.parentElement.firstChild);
      return label.getClientRects().length === 1;
    }), "exposure label split across lines");
  }
  const frame = await panel.evaluate(el => {
    const {position, borderRadius, padding, backgroundColor, boxShadow} = getComputedStyle(el);
    return {position, borderRadius, padding, backgroundColor, boxShadow};
  });
  assert.equal(frame.position, "absolute");
  assert.equal(frame.borderRadius, "8px");
  assert.equal(frame.padding, "5px");
  const style = await trigger.evaluate(el => {
    const {backgroundColor, color, border, padding, font} = getComputedStyle(el);
    return {backgroundColor, color, border, padding, font};
  });
  await page.keyboard.press("Tab");
  assert.ok(await panel.evaluate(el => el.contains(document.activeElement)));
  await page.keyboard.press("Escape");
  assert.ok(await trigger.evaluate(el => el === document.activeElement && !el.parentNode.open));
  await trigger.evaluate(el => el.blur());
  assert.ok(before.equals(await stableImage(trigger)), "filter did not reset");
  return {style, frame};
}

async function checkCollection(page, path, term, ref) {
  await page.goto(path);
  const surface = page.locator("main.catalog-shell");
  for (const part of [".filter-rail", ".query-bar", ".asset-table", "[data-inspector]"]) {
    assert.equal(await surface.locator(part).count(), 1, path + " " + part);
  }
  const search = page.getByRole("searchbox");
  await search.fill(term);
  await search.press("Enter");
  await page.waitForURL(url => url.searchParams.get("q") === term);
  await page.waitForLoadState("load");
  assert.equal(await surface.locator(".asset-row.selected").count(), 0);
  const current = page.url();
  const row = surface.locator('tr[data-asset-ref="' + ref + '"]');
  await row.press("Space");
  await surface.locator('[data-inspected="' + ref + '"]').waitFor();
  assert.equal(page.url(), current);
  await surface.locator("[data-inspector-details]").click();
  await page.locator("[data-detail-back], [data-page-back]").click();
  await surface.locator("tr.asset-row.selected").waitFor();
  const original = new URL(current);
  const returned = new URL(page.url());
  assert.equal(returned.pathname, original.pathname);
  assert.deepEqual([...returned.searchParams].sort(), [...original.searchParams].sort());
  assert.ok(await row.evaluate(el => el.classList.contains("selected")));
  assert.equal(await search.inputValue(), term);
}

async function main() {
  const browser = await chromium.launch({executablePath: process.env.BLOCKWART_CHROMIUM});
  try {
    for (const [width, lang, account] of [
      [320, "de", "operator"], [1440, "en", "operator"], [390, "en", "reader"], [320, "de", "empty"]
    ]) {
      const page = await browser.newPage({baseURL: process.argv[2], viewport: {width, height: 844},
        colorScheme: width === 320 ? "dark" : "light"});
      page.setDefaultTimeout(7500);
      const errors = [];
      page.on("pageerror", e => errors.push(e.message));
      await page.goto("/auth?lang=" + lang);
      const theme = width === 320 ? "dark" : "light";
      await page.locator("[data-theme-value=" + theme + "]").click();
      await page.locator("[name=login]").fill(account);
      await page.locator("[name=password]").fill("synthetic-browser-password");
      await page.keyboard.press("Enter");
      await page.waitForURL("/");
      const types = page.locator(".filter-menu").first();
      const reference = await checkMenu(page, types);
      const refine = page.locator(".inventory-refine");
      await page.locator('.inventory-views a[href="/?inventory=endpoints&exposure=public"]').click();
      await page.waitForURL(url => url.searchParams.get("exposure") === "public");
      await page.waitForLoadState("load");
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme), theme);
      const rows = page.locator("tr[data-endpoint-id]");
      assert.deepEqual(await checkMenu(page, refine), reference);
      if (account === "reader" || account === "empty") {
        assert.equal(await rows.count(), 0);
        assert.ok(!(await page.content()).includes("demo.example.test"));
        assert.deepEqual(errors, []);
        await page.close();
        continue;
      }
      assert.equal(await rows.count(), 1);
      await types.locator("summary").click();
      await types.locator('a[href*="kind=service"]').click();
      await page.waitForURL(url => url.searchParams.get("kind") === "service");
      assert.equal(new URL(page.url()).searchParams.get("exposure"), "public");
      assert.equal(await rows.count(), 1);
      assert.match(await page.locator("[data-status-select] option[value=unknown]").innerText(), /\(1\)/);
      if (width <= 390) {
        assert.ok(await rows.evaluate(row => [...row.cells].every(cell => {
          const box = cell.getBoundingClientRect();
          return box.left >= 0 && box.right <= innerWidth && cell.scrollWidth <= cell.clientWidth;
        })));
      }
      assert.match(await rows.innerText(), /demo\.example\.test\/data/);
      assert.doesNotMatch(await rows.innerText(), /app\.example\.test/);
      if (width === 1440) {
        await rows.locator('a[href$="#publications"]').click();
        const section = page.locator('[aria-labelledby="publications"]');
        await section.locator('a[href*="edit=publications"]').click();
        await section.locator('[name=public_endpoint_id]').selectOption("public");
        await section.locator('[name=backend_endpoint_id]').selectOption("local");
        await section.locator('[name=tls]').selectOption("terminate");
        await section.locator('[name=match_path]').fill("/data");
        await section.locator('button[value=save]').click();
        await section.locator(".component-editor-card").waitFor();
        await page.locator("[data-detail-back]").click();
        await page.waitForURL(url => url.pathname === "/" && url.searchParams.get("exposure") === "public");
        assert.equal(await rows.count(), 1);
        assert.match(await rows.locator('.inventory-backend[data-tls="terminate"]').innerText(),
          /app\.example\.test:8081\/inside/);
      }
      await page.locator(".inventory-refine summary").click();
      await page.locator('form#collection-query select[name=protocol]').selectOption("http");
      await page.locator("#collection-query button").click();
      await page.waitForURL(url => url.searchParams.get("protocol") === "http");
      assert.equal(await rows.count(), 0);
      assert.equal(new URL(page.url()).searchParams.get("kind"), "service");
      assert.equal(new URL(page.url()).searchParams.get("exposure"), "public");
      assert.equal(await page.locator(".inventory-views [aria-current]").getAttribute("href"),
        "/?inventory=endpoints&exposure=public");
      await refine.locator("summary").click();
      assert.equal(await refine.getByRole("link").getAttribute("href"), "/?inventory=endpoints");
      await page.keyboard.press("Escape");
      await page.locator('.inventory-views a[href="/?inventory=endpoints"]').click();
      await page.waitForURL("/?inventory=endpoints");
      await page.waitForLoadState("load");
      assert.deepEqual(await checkMenu(page, refine), reference);
      assert.equal(await rows.count(), 2);
      assert.match(await page.locator("[data-results]").textContent(), /2/);
      assert.ok(await page.locator("th:last-child").evaluate(el => getComputedStyle(el).right === "auto"));
      const endpoint = page.locator('[data-endpoint-id="public"]');
      await endpoint.press("Enter");
      await page.locator('[data-inspected="service:gate-demo"]').waitFor();
      assert.equal(await page.locator("tr.asset-row.selected").count(), 1);
      await page.locator("[data-inspector-details]").click();
      await page.locator("[data-detail-back]").click();
      await page.waitForURL(url => url.pathname === "/" && url.searchParams.get("inventory") === "endpoints");
      await page.locator('[data-endpoint-id="public"].selected').waitFor();
      await page.locator("[data-inspect-close]").click();
      await page.locator('.inventory-views a[href="/?inventory=assets"]').click();
      assert.deepEqual(await checkMenu(page, refine), reference);
      await page.locator(".inventory-refine summary").click();
      await page.locator('#collection-query select[name=role]').selectOption("tv");
      await page.locator('.top-search input').fill("Studio");
      await page.locator('.top-search input').press("Enter");
      await page.waitForURL(url => url.searchParams.get("role") === "tv" && url.searchParams.get("q") === "Studio");
      const screen = page.locator('[data-asset-ref="host:screen"]');
      await screen.locator('[data-icon="tv"]').waitFor();
      await screen.press("Space");
      await page.locator('[data-inspected="host:screen"]').waitFor();
      await page.locator("[data-inspect-edit]").click();
      await page.locator('[name=equipment_room]').fill("Hall");
      await page.locator('.inspect-editor button[type=submit]').first().click();
      await screen.waitFor({state: "detached"});
      await page.goto("/?inventory=assets&room=Hall");
      await screen.waitFor();
      if (width === 1440) {
        await page.goto("/?view=topology");
        const branch = page.locator('[data-placement-fold="host:edge-a"]');
        assert.equal(await branch.evaluate(el => el.open), false);
        await branch.locator(":scope > summary").press("Enter");
        assert.ok(await branch.evaluate(el => el.open));
        await page.locator('[data-asset-ref="host:screen"]').first().press("Enter");
        await page.locator('[data-inspected="host:screen"]').waitFor();
        await page.locator("[data-inspector-details]").click();
        await page.locator("[data-detail-back]").click();
        await page.waitForURL(url => url.searchParams.get("view") === "topology");
        await page.waitForLoadState("load");
        assert.ok(await branch.evaluate(el => el.open), "unrelated branch stayed open");
      }
      await checkCollection(page, "/", "Screen", "host:screen");
      await checkCollection(page, "/projects", "Rollout", "project:plan");
      await checkCollection(page, "/runbooks", "storage", "runbook:check");
      assert.deepEqual(errors, []);
      console.log(width, lang, "one endpoint selected, filter return and room saved");
      await page.close();
      // The next account starts from the same fixture.
      if (width === 320) {
        const reset = await browser.newPage({baseURL: process.argv[2]});
        await reset.goto("/auth?lang=en");
        await reset.locator("[name=login]").fill(account);
        await reset.locator("[name=password]").fill("synthetic-browser-password");
        await reset.keyboard.press("Enter");
        await reset.waitForURL("/");
        await reset.goto("/objects/screen?edit=overview");
        const room = reset.locator("[name=equipment_room]");
        await room.fill("Studio");
        await room.locator("xpath=ancestor::form").locator("button[type=submit]").first().click();
        await reset.waitForURL(url => !url.searchParams.has("edit"));
        await reset.close();
      }
    }
  } finally { await browser.close(); }
}
main().catch(e => { console.error(e); process.exitCode = 1; });
