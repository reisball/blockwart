const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

async function tabTo(page, selector, key = "Tab") {
  for (let i = 0; i < 30; i++) {
    await page.keyboard.press(key);
    if (await page.locator(selector + ":focus-visible").count()) {
      assert.ok(await page.evaluate(() => {
        const element = document.activeElement;
        const box = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        return style.outlineStyle !== "none" && parseFloat(style.outlineWidth) > 0 &&
          element.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2));
      }), selector);
      return;
    }
  }
  assert.fail("Cannot tab to " + selector);
}

async function check(page, section, language, theme) {
  const snapshot = await page.evaluate(() => {
    const doc = document.documentElement;
    const clipped = [...document.querySelectorAll(".explorer-topbar a, .explorer-topbar button:not([hidden])")]
      .filter(el => {
        const rect = el.getBoundingClientRect();
        return !rect.width || rect.left < 0 || rect.right > doc.clientWidth;
      }).map(el => el.innerText);
    return {
      lang: doc.lang,
      scheme: getComputedStyle(doc).colorScheme,
      current: [...document.querySelectorAll('.explorer-topbar [aria-current="page"]')]
        .map(link => link.pathname),
      overflow: doc.scrollWidth - doc.clientWidth,
      clipped,
    };
  });
  assert.deepEqual(snapshot, { lang: language, scheme: theme, current: [section], overflow: 0, clipped: [] },
    page.url());
}

async function journey(browser, language, theme, user, width) {
  const page = await browser.newPage({ baseURL: process.argv[2], viewport: { width, height: 720 } });
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const other = language === "en" ? "de" : "en";
  await page.goto("/auth?lang=" + other);
  await page.locator("[name=login]").fill(user);
  await page.locator("[name=password]").fill("synthetic-browser-password");
  await page.keyboard.press("Enter");
  await page.waitForURL("/");
  assert.ok(await page.locator("[data-page-back]").isHidden(), "No return to sign-in");
  await page.goto("/?view=catalog&q=Edge&kind=host&lang=" + other);
  await page.keyboard.press("Tab");
  assert.equal(await page.locator(".skip-link:focus-visible").count(), 1);
  await page.keyboard.press("Enter");
  await page.locator("#main-content:focus").waitFor();
  await page.goto("/?view=catalog&q=Edge&kind=host&lang=" + other);
  const selected = 'tr[data-asset-ref="host:edge-b"]';
  await page.locator(selected).press("Space");
  await page.locator(selected + ".selected").waitFor();
  await tabTo(page, '.language-switcher a[lang="' + language + '"]', "Shift+Tab");
  await page.keyboard.press("Enter");
  await page.locator('html[lang="' + language + '"]').waitFor();
  await page.locator(selected + ".selected").waitFor();
  await tabTo(page, '.explorer-topbar a[href="/settings"]');
  await page.keyboard.press("Enter");
  await page.waitForURL("/settings");
  const button = '[data-theme-value="' + theme + '"]';
  await tabTo(page, button);
  await page.keyboard.press("Space");
  assert.equal(await page.locator(button).getAttribute("aria-pressed"), "true");
  await check(page, "/settings", language, theme);
  await page.locator("[data-page-back]").click();
  await page.waitForURL(url => url.pathname === "/");
  await check(page, "/", language, theme);
  await page.locator(selected + ".selected").waitFor();
  const attention = '.mode-nav a[href="/attention"]';
  await page.locator(attention).click();
  await check(page, "/attention", language, theme);
  // The unverified host should land directly on its documentation panel.
  await page.locator('.attention-table a[href="/objects/edge-a#documentation"]').first().click();
  await page.waitForURL("/objects/edge-a#documentation");
  assert.ok(await page.locator("#documentation").isVisible());
  await check(page, "/", language, theme);
  assert.equal(await page.locator('a[href*="edit=overview"]').count(), user === "operator" ? 1 : 0);
  await page.locator('.mode-nav a[href="/projects"]').click();
  await check(page, "/projects", language, theme);
  assert.equal(await page.locator('a[href*="create_root=1"]').count(), user === "operator" ? 1 : 0);
  await page.locator('main a[href="/projects/plan"]').click();
  await check(page, "/projects", language, theme);
  await page.locator('.mode-nav a[href="/activity"]').click();
  await check(page, "/activity", language, theme);
  await page.locator("[data-page-back]").click();
  await page.waitForURL("/projects/plan");
  await check(page, "/projects", language, theme);
  for (const section of ["/projects", "/", "/attention", "/"]) {
    await page.goBack();
    await check(page, section, language, theme);
  }
  await page.locator(selected + ".selected").waitFor();
  assert.equal(new URL(page.url()).searchParams.get("q"), "Edge");
  assert.equal(new URL(page.url()).searchParams.get("kind"), "host");
  await page.goForward();
  await check(page, "/attention", language, theme);
  await page.goto("/attention?kind=host&category=lifecycle#main-content");
  await page.locator('.language-switcher a[lang="' + other + '"]').click();
  await check(page, "/attention", other, theme);
  assert.equal(new URL(page.url()).hash, "#main-content");
  assert.equal(await page.locator("select[name=kind]").inputValue(), "host");
  assert.equal(await page.locator("select[name=category]").inputValue(), "lifecycle");
  await page.goBack();
  await check(page, "/attention", other, theme);
  assert.deepEqual(errors, []);
  await page.close();
}

async function grantNavigation(browser) {
  const context = await browser.newContext({ baseURL: process.argv[2] });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  await page.goto("/auth?lang=en");
  await page.locator("[name=login]").fill("operator");
  await page.locator("[name=password]").fill("synthetic-browser-password");
  await page.keyboard.press("Enter");
  await page.waitForURL("/");

  const filters = {
    view: "topology", q: "Edge", kind: "host", topology_mode: "network",
    network_category: "switch", services: "1",
  };
  await page.goto("/?" + new URLSearchParams(filters));
  const selected = '[data-asset-ref="host:edge-a"]';
  await page.locator(selected).first().click();
  await page.locator("[data-inspector-details]").click();
  await page.locator('a[href*="edit=permissions"]').click();
  const editor = page.url();
  const state = new URL(editor).searchParams.get("return_state");
  assert.ok(state);
  const checkFilters = (expected) => {
    const url = new URL(page.url());
    for (const [key, value] of Object.entries(expected)) {
      assert.equal(url.searchParams.get(key), value, key);
    }
  };
  const existing = 'tr:has-text("Reader") [data-grant-form]';
  const grant = page.locator(existing);
  const revision = grant.locator("[name=if_match]");
  const original = await revision.inputValue();
  async function submit(button, expectedStatus) {
    const [response] = await Promise.all([
      page.waitForNavigation({ waitUntil: "domcontentloaded" }), button.click(),
    ]);
    assert.equal(response.status(), expectedStatus);
  }
  async function preview(expectedRevision) {
    await grant.locator("[name=role]").selectOption("viewer");
    await grant.locator("[name=scope]").selectOption("subtree");
    await submit(grant.locator("[data-preview-grant]"), 200);
    const url = new URL(page.url());
    assert.equal(url.pathname, "/objects/edge-a");
    assert.equal(url.hash, "#grant-scope-preview");
    await page.waitForFunction(() => {
      const box = document.querySelector("#grant-scope-preview").getBoundingClientRect();
      return box.bottom > 0 && box.top < innerHeight;
    });
    assert.ok(!url.searchParams.has("csrf_token") && !url.searchParams.has("if_match"));
    checkFilters({ ...filters, return_state: state, preview_role: "viewer", preview_scope: "subtree" });
    assert.equal(await page.locator("[data-grant-scope]").inputValue(), "subtree");
    assert.equal(await grant.locator("[name=role]").inputValue(), "viewer");
    assert.equal(await grant.locator("[name=scope]").inputValue(), "self");
    assert.equal(await revision.inputValue(), expectedRevision);
  }
  await preview(original);

  // A second tab changes another grant, making the original editor stale.
  const second = await context.newPage();
  await second.goto(editor);
  const owner = second.locator('tr:has-text("Operator") [data-grant-form]');
  await owner.locator("[name=scope]").selectOption("subtree");
  await owner.locator("button[type=submit]").click();
  const changed = await owner.locator("[name=if_match]").inputValue();
  assert.notEqual(changed, original);
  await second.close();
  await submit(grant.locator("button[type=submit]"), 412);
  await preview(changed);

  const search = page.locator("input[name=principal_q]:not([type=hidden])");
  await search.fill("er");
  await submit(page.locator("form").filter({ has: search }).locator("button"), 200);
  checkFilters({ ...filters, return_state: state });
  const principal = page.locator("[data-grant-new] [name=principal_id]");
  await principal.selectOption({ index: 1 });
  const recipient = await principal.inputValue();
  assert.ok(recipient);
  await page.locator("[data-grant-role]").selectOption("viewer");
  await submit(page.locator("[data-grant-preview-form] button"), 200);
  checkFilters({ ...filters, return_state: state, preview_principal: recipient });
  assert.equal(await principal.inputValue(), recipient);
  await page.locator("[data-detail-back]").click();
  await page.locator(selected + ".selected").first().waitFor();
  assert.equal(await page.evaluate(() => history.state.blockwartExplorerState), state);
  checkFilters(filters);
  await context.close();
}

async function main() {
  assert.ok(process.env.BLOCKWART_CHROMIUM);
  const browser = await chromium.launch({ executablePath: process.env.BLOCKWART_CHROMIUM });
  try {
    console.log("Chromium", browser.version());
    await grantNavigation(browser);
    for (const lang of ["de", "en"]) {
      for (const theme of ["light", "dark"]) {
        const narrow = (lang === "de") === (theme === "light");
        const width = narrow ? 320 : 1280;
        const user = narrow ? "operator" : "reader";
        console.log(lang, theme, width, user);
        await journey(browser, lang, theme, user, width);
      }
    }
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
