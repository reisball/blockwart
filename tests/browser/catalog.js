const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

async function login(browser, username, language) {
  const page = await browser.newPage({ baseURL: process.argv[2] });
  page.setDefaultTimeout(5000);
  await page.goto("/auth?lang=" + language);
  await page.locator("[name=login]").fill(username);
  await page.locator("[name=password]").fill("synthetic-browser-password");
  await page.keyboard.press("Enter");
  await page.waitForURL("/");
  assert.equal(await page.locator("html").getAttribute("lang"), language);
  return page;
}

const widths = [320, 390, 768, 1280, 1440];
const search = '.top-search input[type="search"]';
const selected = 'tr[data-asset-ref="host:edge-b"]';
const impact = '#impact-analysis a[href*="analysis=impact"]';

async function withinPage(page) {
  const { width } = page.viewportSize();
  const geometry = await page.evaluate(() => {
    const doc = document.documentElement;
    const clipped = [...document.querySelectorAll(
      ".explorer-topbar a, .top-search input[type=search], .top-search button, " +
      ".rail-nav a, .query-pill, .tree-controls button, .asset-inspector, " +
      "[data-inspector-details], [data-detail-back], [data-detail-heading], #impact-analysis a"
    )].filter(element => {
      const box = element.getBoundingClientRect();
      return !box.width || box.left < 0 || box.right > doc.clientWidth;
    }).map(element => element.outerHTML.slice(0, 100));
    const main = document.querySelector("[data-main-scroll]");
    return {
      width: doc.scrollWidth,
      viewport: doc.clientWidth,
      x: scrollX,
      mainOverflow: main ? main.scrollWidth - main.clientWidth : 0,
      clipped,
    };
  });
  assert.deepEqual(geometry, { width, viewport: width, x: 0, mainOverflow: 0, clipped: [] },
    `${page.url()} at ${width}px`);
}

async function visibleFocus(page, selector) {
  await page.waitForFunction(selector => {
    const e = document.activeElement;
    if (!e.matches(selector) || !e.matches(":focus-visible")) return false;
    // The row spans the scrollable table; the name identifies it to the user.
    const box = (e.querySelector(".asset-name") || e).getBoundingClientRect();
    const style = getComputedStyle(e);
    const center = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
    return box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= innerHeight &&
      e.contains(center) && style.outlineStyle !== "none" && parseFloat(style.outlineWidth) > 0;
  }, selector);
}

async function tabTo(page, selector, key = "Tab") {
  for (let i = 0; i < 45; i++) {
    await page.keyboard.press(key);
    if (await page.locator(selector + ":focus").count()) return;
  }
  assert.fail(`${key} did not reach ${selector} on ${page.url()}`);
}

async function activate(page, selector, url) {
  await visibleFocus(page, selector);
  await page.keyboard.press("Enter");
  await page.waitForURL(url);
  await withinPage(page);
}

async function checkSelection(page) {
  const url = new URL(page.url());
  assert.equal(url.searchParams.get("q"), "Edge");
  assert.equal(url.searchParams.get("kind"), "host");
  assert.equal(await page.locator(search).inputValue(), "Edge");
  assert.equal(await page.locator(".query-pill.active[href*='kind=host']").count(), 1);
  assert.equal(await page.locator(selected + ".selected").count(), 1);
  assert.equal(await page.locator("[data-inspector-ref]").innerText(), "host:edge-b");
  assert.ok(await page.locator(selected + " .asset-name").evaluate(e => {
    const box = e.getBoundingClientRect();
    return box.left >= 0 && box.right <= innerWidth;
  }), "The selected host name must stay in the visible part of the table");
}

async function catalogFlow(page, language, operator) {
  await page.goto("/");
  await withinPage(page);
  const actions = page.locator(".explorer-top-actions .primary-button");
  assert.equal(await actions.count(), operator ? 1 : 0);
  assert.equal(await page.locator("[data-add-object]").count(), operator ? 1 : 0);
  if (operator) {
    await actions.press("Enter");
    const dialog = page.locator("[data-add-dialog]");
    const kind = dialog.locator("select[name=kind]");
    const placement = dialog.locator("[name=relation_target_ref]");
    await kind.selectOption("host");
    assert.equal(await placement.inputValue(), "root");
    assert.ok(await dialog.locator('[data-owner="root"]').isVisible());
    await kind.selectOption("system");
    await placement.selectOption("host:edge-a");
    assert.equal(await placement.inputValue(), "host:edge-a");
    assert.ok(await dialog.locator('[data-owner="hosts"]').isVisible());
    await page.keyboard.press("Escape");
    await dialog.waitFor({state: "hidden"});
    await visibleFocus(page, "[data-add-object]");
  }
  assert.equal(await page.locator(".top-search button").innerText(),
    language === "de" ? "Suchen" : "Search");
  assert.ok(await page.locator('.mode-nav a[href="/workspace/search"]').isVisible());
  assert.ok(await page.locator('.mode-nav a[href="/release-updates"]').isVisible());
  if (page.viewportSize().width === 320) {
    const wide = await page.locator(".catalog-main > .table-wrap").evaluate(e =>
      e.scrollWidth > e.clientWidth && getComputedStyle(e).overflowX === "auto");
    assert.ok(wide, "The table must scroll inside its own region");
  }

  const hosts = '.rail-nav a[href*="kind=host"]';
  await tabTo(page, hosts);
  await activate(page, hosts, /kind=host/);
  await page.keyboard.press("Control+k");
  await visibleFocus(page, search);
  await page.keyboard.type("Edge");
  await activate(page, search, /q=Edge/);
  assert.equal(await page.locator(".asset-row").count(), 2);

  await tabTo(page, selected);
  await visibleFocus(page, selected);
  await page.keyboard.press("Space");
  await checkSelection(page);
  await withinPage(page);
  assert.equal(await page.locator(selected + " .row-detail").count(), 0);
  const trigger = "[data-inspector-details]";
  await tabTo(page, trigger);
  await activate(page, trigger, /\/objects\/edge-b\?.*return_state=/);
  await visibleFocus(page, "[data-detail-heading]");
  assert.ok((await page.locator("[data-detail-heading]").innerText()).length > 100);
  assert.equal(await page.locator('a[href*="edit=overview"]').count(), operator ? 1 : 0);
  assert.equal(await page.locator(impact).innerText(),
    language === "de" ? "Mögliche Auswirkungen" : "Possible impact");
  await tabTo(page, impact);
  await activate(page, impact, /analysis=impact#impact-analysis$/);
  await visibleFocus(page, "#impact-title");
  assert.equal(await page.locator(impact).getAttribute("aria-current"), "true");
  assert.ok(await page.locator('#impact-analysis a[href^="/objects/runtime?"]').first().isVisible());

  await tabTo(page, "[data-detail-back]", "Shift+Tab");
  await activate(page, "[data-detail-back]", url => url.pathname === "/");
  await visibleFocus(page, trigger);
  await checkSelection(page);
}

async function detailScroll(page) {
  // Allow the pageshow callback and its animation frame to run before measuring.
  const position = () => page.evaluate(async () => {
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    return window.scrollY;
  });
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const width of [390, 1280]) {
    await page.setViewportSize({ width, height: 520 });
    await page.goto("/objects/edge-b");
    await position();
    await page.evaluate(() => window.scrollTo({ top: 560, behavior: "instant" }));
    const before = await position();
    assert.equal(before, 560);
    await page.reload();
    assert.equal(await position(), before, "Reload should preserve the detail position");
    await page.goto("/objects/runtime");
    await page.goBack();
    assert.equal(await position(), before, "Back should preserve the detail position");
  }
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.setViewportSize({ width: 1440, height: 720 });
  console.log("Detail scroll restored on reload and Back at 390 and 1280 CSS px");
}

async function save(page, control) {
  const [response] = await Promise.all([
    page.waitForNavigation({ waitUntil: "domcontentloaded" }),
    control.click(),
  ]);
  assert.equal(response.status(), 200);
  assert.equal(await page.locator('[role="alert"].error').count(), 0);
  assert.equal((await page.reload()).status(), 200);
}

async function editFlow(page, operator) {
  await page.setViewportSize({ width: 390, height: 720 });
  const overview = page.locator('a[href*="edit=overview"]');
  const add = page.locator('#relationships + a[href*="edit=relationship-add"]');
  const removal = page.locator(
    '.relationship-removal:has([name=relation_type][value=depends_on]):has([name=to_ref][value="service:db"])',
  );
  const checkLink = async expected => {
    for (const [object, peer] of [["web", "db"], ["db", "web"]]) {
      assert.equal((await page.goto("/objects/" + object)).status(), 200);
      const dependency = page.locator("ul.rel > li").filter({ hasText: "depends_on" })
        .filter({ hasText: "service:" + peer });
      assert.equal(await dependency.count(), expected);
    }
  };

  await page.goto("/objects/web");
  if (!operator) {
    for (const control of [overview, add, removal, page.locator("select[name=health]")]) {
      assert.equal(await control.count(), 0);
    }
    return;
  }
  await add.click();
  const form = page.locator("form#dependency-editor");
  const target = form.locator("select[name=target_ref]");
  const submit = form.locator("button[type=submit]");
  await submit.click();
  assert.ok(await target.evaluate(e => e.validity.valueMissing && !!e.validationMessage
    && document.activeElement === e));
  await target.selectOption("service:db");
  await save(page, submit);
  await checkLink(1);
  await page.goto("/objects/web");
  await removal.locator("summary").click();
  assert.ok(await removal.locator("form").isVisible());
  await save(page, removal.locator("button[type=submit]"));
  await checkLink(0);

  await page.goto("/objects/edge-a");
  await overview.click();
  const editor = page.locator("form:has(select[name=health])");
  const health = editor.locator("select[name=health]");
  const original = await health.inputValue();
  assert.notEqual(original, "maintenance");
  for (const value of ["maintenance", original]) {
    await health.selectOption(value);
    await save(page, editor.locator("button[type=submit]"));
    await overview.click();
    assert.equal(await health.inputValue(), value);
    assert.equal(await editor.locator("select[name=lifecycle]").inputValue(), "active");
  }
  console.log("Dependency added/removed and maintenance started/ended after reload");
}

async function deletionFlow(page, operator) {
  await page.setViewportSize({ width: 390, height: 720 });
  await page.goto("/objects/spare");
  const box = page.locator("[data-object-delete]");
  if (!operator) {
    assert.equal(await box.count(), 0);
    return;
  }
  const sent = [];
  page.on("request", r => {
    if (r.method() === "POST" && new URL(r.url()).pathname.endsWith("/delete")) {
      const fields = new URLSearchParams(r.postData());
      sent.push([new URL(r.url()).pathname, fields.get("confirm_delete"), fields.get("if_match")]);
    }
  });
  const trigger = box.locator("summary");
  await trigger.focus();
  for (const key of ["Escape", "Enter"]) {
    await page.keyboard.press("Enter");
    await page.keyboard.press("Tab");
    assert.ok(await box.locator("[data-delete-cancel]").evaluate(e => e === document.activeElement));
    await page.keyboard.press(key);
    assert.ok(await trigger.evaluate(e => e === document.activeElement && !e.parentElement.open));
    assert.deepEqual(sent, []);
  }
  await page.keyboard.press("Enter");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Tab");
  assert.ok(await box.locator("button").evaluate(e => e === document.activeElement));
  const tag = await box.locator("[name=if_match]").inputValue();
  assert.ok(tag);
  await Promise.all([
    page.waitForURL("/?notice=object-deleted"),
    page.keyboard.press("Enter"),
  ]);
  assert.equal(await page.locator(".notice[role=status]").innerText(), "Catalog object deleted.");
  assert.deepEqual(sent, [["/objects/spare/delete", "spare", tag]]);
  console.log("Deletion: Escape, cancel, focus return, one explicit revision-bound POST");
}

async function main() {
  assert.ok(process.env.BLOCKWART_CHROMIUM, "Set BLOCKWART_CHROMIUM to the browser executable");
  const browser = await chromium.launch({ executablePath: process.env.BLOCKWART_CHROMIUM });
  try {
    console.log("Chromium", browser.version());
    for (const [user, language] of [["reader", "de"], ["operator", "en"]]) {
      const page = await login(browser, user, language);
      const errors = [];
      page.on("pageerror", error => errors.push(error.message));
      for (const width of widths) {
        console.log(user, language, width);
        await page.setViewportSize({ width, height: 720 });
        await catalogFlow(page, language, user === "operator");
      }
      for (const path of [
        "/objects/graph/explore?start_ref=host:edge-b",
        "/projects", "/projects/plan", "/projects/plan/workspace", "/workspace/search?q=edge",
      ]) {
        assert.equal((await page.goto(path)).status(), 200);
        assert.ok(await page.locator("main h1").first().isVisible());
        for (const width of widths) {
          await page.setViewportSize({ width, height: 720 });
          await withinPage(page);
        }
      }
      if (user === "operator") await detailScroll(page);
      await editFlow(page, user === "operator");
      await deletionFlow(page, user === "operator");
      assert.deepEqual(errors, []);
      await page.close();
    }
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
