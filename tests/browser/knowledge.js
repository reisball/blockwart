const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

async function inventory(page, kind, id) {
  const path = "/" + kind + "s/" + id;
  const types = page.locator(".filter-menu").first();
  await types.locator("summary").click();
  await types.locator('a[href*="kind=' + kind + '"]').press("Escape");
  assert.equal(await types.getAttribute("open"), null);
  await types.locator("summary").press("Enter");
  await types.locator('a[href*="kind=' + kind + '"]').click();
  await page.waitForURL(url => url.searchParams.get("kind") === kind);
  const row = page.locator('tr[data-asset-ref="' + kind + ':' + id + '"]');
  const current = page.url();
  const link = row.locator(".workspace-link");
  assert.equal(await link.getAttribute("href"), path);
  await row.locator(".quick-preview").click();
  const open = page.locator('[data-inspected="' + kind + ':' + id + '"] .inspect-open');
  await open.waitFor();
  assert.equal(page.url(), current);
  assert.equal(await open.getAttribute("href"), path);
  const details = page.locator("[data-inspector-details]");
  assert.equal(await details.getAttribute("href"), path);
  await details.click();
  await page.waitForURL(path);
  const primary = page.locator(".explorer-topbar .mode-nav:not(.utility-nav) a");
  const heading = await page.locator("main h1").innerText();
  assert.deepEqual(await primary.evaluateAll(links => links.map(a => a.dataset.area)),
    ["inventory", "projects", "runbooks"]);
  assert.equal(await page.locator("main .shell-tabs").count(), 1);
  await page.locator("[data-page-back]").click();
  await page.waitForURL(current);
  await open.waitFor();
  assert.equal(await row.evaluate(node => node.classList.contains("selected")), true);
  await open.click();
  await page.waitForURL(path);
  await page.goBack();
  assert.equal(page.url(), current);
  if (await page.locator("[data-inspect-close]").isVisible()) {
    await page.locator("[data-inspect-close]").click();
  }
  await link.click();
  await page.waitForURL(path);
  assert.equal(await page.locator('.explorer-topbar [aria-current="page"]').getAttribute("href"), "/" + kind + "s");
  assert.equal(await page.locator("main h1").innerText(), heading);
  await page.locator('[data-area="' + kind + 's"]').click();
  await page.waitForURL("/" + kind + "s");
  await page.locator('main a[href="' + path + '"]:visible').first().click();
  await page.waitForURL(path);
  assert.equal(await page.locator("main h1").innerText(), heading);
  // A keyboard user must reach the document without traversing the switcher.
  const skip = page.locator(".skip-link");
  await skip.focus();
  await skip.press("Enter");
  await page.locator("#main-content:focus").waitFor();
  await page.keyboard.press("Tab");
  assert.equal(await page.locator(".shell-document :focus").count(), 1);
}

async function checkContrastIcons(page) {
  await page.emulateMedia({forcedColors: "active"});
  try {
    const icons = await page.locator(".explorer-topbar").evaluate(header => {
      const canvas = getComputedStyle(header).backgroundColor;
      return [...header.querySelectorAll(".utility-nav a, a.icon-button")].map(link => {
        const glyph = getComputedStyle(link, "::before");
        return {name: link.title, mask: glyph.maskImage, ink: glyph.backgroundColor, canvas};
      });
    });
    assert.equal(icons.length, 6);
    for (const {name, mask, ink, canvas} of icons) {
      assert.notEqual(mask, "none", name);
      assert.notEqual(ink, canvas, name + " disappears in forced colors");
    }
  } finally {
    await page.emulateMedia({forcedColors: null});
  }
}

async function noOverflow(page) {
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), page.viewportSize().width, page.url());
}

async function answerDiscard(page, discard) {
  const question = page.waitForEvent("dialog");
  const escape = page.keyboard.press("Escape");
  const dialog = await question;
  assert.equal(dialog.type(), "confirm");
  await (discard ? dialog.accept() : dialog.dismiss());
  await escape;
}

async function keepRejectedDraft(page) {
  await page.goto("/?kind=project&create_root=1");
  const create = page.locator('[aria-labelledby="create-root-title"]');
  const input = create.locator("[name=primary_name]");
  await input.fill("Keep rejected draft");
  await create.locator("[name=object_id]").fill("plan");
  const [rejected] = await Promise.all([
    page.waitForNavigation(), create.locator("button[type=submit]").click(),
  ]);
  assert.equal(rejected.status(), 409);
  // No interaction or DOM evaluation before Escape on the new document.
  await answerDiscard(page, false);
  assert.ok(await create.evaluate(el => el.matches(":modal")));
  assert.ok(await create.locator("[role=alert]").isVisible());
  assert.equal(await input.inputValue(), "Keep rejected draft");
}

async function collectionJourney(page, kind, id, term) {
  const path = "/" + kind + "s";
  await page.locator('[data-area="' + kind + 's"]').click();
  await page.waitForURL(path);
  const surface = page.locator("main.catalog-shell");
  assert.equal(await surface.locator(".asset-row.selected, [data-inspected], dialog").count(), 0);
  assert.ok(await surface.locator("[data-inspector]").isHidden());
  const search = page.locator('.top-search input[type="search"]');
  await search.fill("missingcollectionitem");
  await search.press("Enter");
  await page.waitForURL(url => url.searchParams.get("q") === "missingcollectionitem");
  const empty = await surface.locator(".empty-row span").boundingBox();
  assert.ok(empty && empty.x >= 0 && empty.x + empty.width <= page.viewportSize().width);
  assert.ok(await surface.locator("[data-inspector]").isHidden());
  await search.fill(term);
  await search.press("Enter");
  await page.waitForURL(url => url.pathname === path && url.searchParams.get("q") === term);
  const current = page.url();
  await page.locator('.explorer-top-actions [href*="create_root=1"]').click();
  const create = page.locator('[aria-labelledby="create-root-title"]');
  await create.waitFor();
  assert.ok(await create.evaluate(el => el.matches(":modal") && el.contains(document.activeElement)));
  await page.keyboard.press("Escape");
  await page.waitForURL(current);
  await page.locator('.explorer-top-actions [href*="create_root=1"]').click();
  await create.waitFor();
  // Escape on a draft must offer a way to stay. No draft enters history.
  const input = create.locator("[name=primary_name]");
  await input.fill("Unfinished draft");
  // DOM reads between key presses can grant a fresh user activation in Chromium.
  await answerDiscard(page, false);
  await answerDiscard(page, false);
  assert.ok(await create.evaluate(el => el.matches(":modal")));
  assert.equal(await input.inputValue(), "Unfinished draft");
  await answerDiscard(page, true);
  await page.waitForURL(current);
  assert.equal(await search.inputValue(), term);
  const row = surface.locator('tr[data-asset-ref="' + kind + ':' + id + '"]');
  const name = row.locator(".workspace-link");
  const destination = await name.getAttribute("href");
  assert.equal(new URL(destination, current).pathname, path + "/" + id);
  const card = page.locator('[data-inspected="' + kind + ':' + id + '"]');
  await row.locator(".quick-preview").press("Enter");
  await card.waitFor();
  assert.equal(page.url(), current);
  assert.equal(await card.locator(".inspect-open").getAttribute("href"), destination);
  await page.locator("[data-inspect-close]").click();
  await row.press("Space");
  await card.waitFor();
  const open = page.locator("[data-inspector-details]");
  assert.equal(await open.getAttribute("href"), destination);
  await open.click();
  await page.waitForURL(destination);
  await page.locator(".shell-tabs a").nth(1).click();
  await page.waitForURL(url => url.searchParams.has("section") || url.searchParams.has("tab"));
  await page.locator("[data-document-parent]").click();
  await page.waitForURL(current);
  await card.waitFor();
  assert.equal(await search.inputValue(), term);
  assert.ok(await row.evaluate(node => node.classList.contains("selected")));
  await noOverflow(page);
  await page.locator("[data-inspect-close]").click();

  // Resetting the search through the active area must not carry a stale
  // token that would shadow the next explicit selection.
  await page.locator('[data-area="' + kind + 's"]').click();
  await page.waitForURL(path);
  await row.press("Space");
  await card.waitFor();
  await open.click();
  await page.waitForURL(path + "/" + id);
  await page.locator("[data-document-parent]").click();
  await page.waitForURL(path);
  await card.waitFor();
  await page.locator("[data-inspect-close]").click();
}

async function editProject(page, width) {
  const objective = page.locator('[data-project-field="objective"]');
  await noOverflow(page);
  const rail = page.locator("[data-project-rail]");
  await rail.locator("summary").click();
  const search = rail.locator("[data-project-search]");
  await search.fill("missing");
  assert.equal(await rail.locator("[data-project-row]:visible").count(), 0);
  await search.fill("Rollout");
  await rail.locator("[data-project-preview]").press("Enter");
  await page.locator("[data-project-dialog][open]").waitFor();
  assert.equal(await page.locator("[data-project-open]").getAttribute("href"), "/projects/plan");
  await page.keyboard.press("Escape");
  await rail.locator("summary").click();
  await objective.locator('[href*="edit_section=objective"]').click();
  const field = objective.locator("textarea");
  await field.fill("Storage inventory " + width);
  const warning = page.waitForEvent("dialog");
  const exit = page.locator('[data-area="runbooks"]').click({noWaitAfter: true});
  const question = await warning;
  assert.equal(question.type(), "beforeunload");
  await question.dismiss();
  await exit;
  assert.equal(await field.inputValue(), "Storage inventory " + width);
  await noOverflow(page);
  await objective.locator("button[type=submit]").click();
  await field.waitFor({state: "detached"});
  await page.reload();
  assert.ok((await objective.innerText()).includes("Storage inventory " + width));
  await page.locator('a[href$="?edit=true#project-links-editor"]').click();
  await page.locator("#project-links-editor").waitFor();
  await noOverflow(page);
  assert.equal(await page.locator(".project-state [name=objective]").inputValue(), "Storage inventory " + width);
  const editor = page.locator(".project-state");
  const picker = editor.locator("[data-reference-for=related_assets]");
  await picker.locator("select").selectOption("host:edge-a");
  await picker.locator("button").click();
  assert.ok((await editor.locator("[name=related_assets]").inputValue()).includes("host:edge-a"));
  assert.equal(await editor.locator("[data-offset]:visible").count(), 3);
  const add = editor.locator("[data-add-row=workspace-sources]");
  await editor.locator("details:has([data-add-row=workspace-sources]) > summary").click();
  const sources = editor.locator("[data-row-list=workspace-sources] tr");
  const count = await sources.count();
  await add.click();
  assert.equal(await sources.count(), count + 1);
  await sources.last().locator("[data-remove-row]").click();
  assert.equal(await sources.count(), count);
  await page.locator(".project-state [data-project-cancel]").click();
  await page.waitForURL("/projects/plan");
  await page.locator("[data-area=topology]").click();
  await page.waitForURL(url => url.searchParams.get("view") === "topology");
  await page.locator("[data-page-back]").click();
  await page.waitForURL("/projects/plan");
  for (const section of ["tasks", "documentation", "decisions", "chronology"]) {
    await page.locator('[data-project-section="' + section + '"]').click();
    await page.waitForURL(url => url.searchParams.get("section") === section);
    await noOverflow(page);
  }
  await page.locator('[data-area="runbooks"]').click();
  await page.waitForURL("/runbooks");
  await page.locator(".workspace-link").click();
  await page.waitForURL("/runbooks/check");
  await page.locator(".shell-switcher > summary").click();
  await page.locator("[data-runbook-preview]").press("Enter");
  const preview = page.locator("dialog[open] [data-runbook-open]");
  await preview.waitFor();
  assert.equal(await preview.getAttribute("href"), "/runbooks/check");
  await page.keyboard.press("Escape");
  assert.equal(new URL(page.url()).pathname, "/runbooks/check");
  await noOverflow(page);
}

async function editStep(page, width) {
  const editor = page.locator("[data-runbook-editor]");
  await noOverflow(page);
  await page.locator('[data-runbook-edit-step="1"]').click();
  const field = editor.locator('[name="step_expected_effect"]');
  await field.fill("Sufficient space " + width);
  await noOverflow(page);
  await editor.locator("button[type=submit]").click();
  await field.waitFor({state: "detached"});
  await page.reload();
  assert.ok((await page.locator("#runbook-step-1").innerText()).includes("Sufficient space " + width));
  assert.ok((await page.locator("#runbook-step-2").innerText()).includes("No errors"));
}

async function reportReturn(page) {
  await page.goto("/activity");
  const scroll = page.locator(".collection-scroll");
  const target = scroll.locator("tbody a").last();
  await target.scrollIntoViewIfNeeded();
  const offset = await scroll.evaluate(el => el.scrollTop);
  assert.ok(offset > 0);
  for (const inApp of [true, false]) {
    await target.click();
    await page.waitForURL(url => url.pathname.startsWith("/objects/"));
    if (inApp) await page.locator("[data-detail-back]").click();
    else await page.goBack();
    await page.waitForURL("/activity");
    await page.waitForLoadState("load");
    assert.equal(await scroll.evaluate(el => el.scrollTop), offset);
  }
}

async function principalReturn(browser) {
  const page = await browser.newPage({baseURL: process.argv[2]});
  page.setDefaultTimeout(5000);
  await page.goto("/auth?lang=en");
  await page.locator("[name=login]").fill("listadmin");
  await page.locator("[name=password]").fill("synthetic-browser-password");
  await page.keyboard.press("Enter");
  await page.waitForURL("/");
  const list = "/admin/principals?q=operator&active=active";
  await page.goto(list);
  await page.locator("tbody a").click();
  await page.waitForURL(url => url.pathname.startsWith("/admin/principals/"));
  assert.equal(await page.evaluate(() => document.referrer), "");
  const parent = page.locator("[data-document-parent]");
  assert.equal(await parent.getAttribute("href"), "/admin/principals");
  await parent.click();
  await page.waitForURL(list);
  assert.equal(await page.locator("[name=q]").inputValue(), "operator");
  assert.equal(await page.locator("[name=active]").inputValue(), "active");
  const state = await page.evaluate(() => navigation.currentEntry.getState());
  assert.ok(!JSON.stringify(state).includes("operator"));

  // A concealed filter entry must not expose an older unrelated collection.
  await page.goto("/");
  await page.goto("/admin/principals");
  const search = page.locator('form[action="/admin/principals"] [name=q]');
  await search.fill("operator");
  await search.press("Enter");
  await page.waitForURL(url => url.searchParams.get("q") === "operator");
  await parent.click();
  await page.waitForURL("/settings");
  await parent.click();
  await page.waitForURL("/");

  for (const filter of [false, true]) {
    await page.locator('a.icon-button[href="/settings"]').click();
    await page.waitForURL("/settings");
    await page.locator('a[href="/admin/principals"]').click();
    await page.waitForURL("/admin/principals");
    if (filter) {
      await search.fill("operator");
      await search.press("Enter");
      await page.waitForURL(url => url.searchParams.get("q") === "operator");
    }
    await parent.click();
    await page.waitForURL("/settings");
    await parent.click();
    await page.waitForURL("/");
  }
  await page.close();
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.BLOCKWART_CHROMIUM });
  try {
    for (const [width, language] of [[320, "de"], [1440, "en"]]) {
      const page = await browser.newPage({ baseURL: process.argv[2], viewport: {width, height: 800} });
      const errors = [];
      page.on("pageerror", error => errors.push(error.message));
      page.setDefaultTimeout(5000);
      await page.goto("/auth?lang=" + language);
      await page.locator("[name=login]").fill("operator");
      await page.locator("[name=password]").fill("synthetic-browser-password");
      await page.keyboard.press("Enter");
      await page.waitForURL("/");
      await checkContrastIcons(page);
      if (width === 1440) {
        await page.setViewportSize({width: 2560, height: 900});
        const tracks = [];
        for (const url of ["/objects/edge-a", "/objects/edge-a?view=topology", "/projects/plan", "/runbooks/check"]) {
          await page.goto(url);
          tracks.push(await page.locator("main").evaluate(el => el.clientWidth));
          assert.equal(await page.locator("main .shell-heading").count(), 1);
          assert.equal(await page.locator("main .shell-switcher:not([open])").count(), 1);
        }
        assert.ok(tracks[0] > 900 && tracks[0] < 1600);
        assert.equal(new Set(tracks).size, 1, "same reading width in all three views");
        await page.goto("/objects/graph/explore?start_ref=host:edge-a");
        assert.equal(await page.locator(".explorer-topbar").count(), 1);
        assert.equal(await page.locator(".inventory-views").count(), 1);
        await page.locator('[data-lens="catalog"]').click();
        await page.waitForURL(url => url.pathname === "/");
        await page.setViewportSize({width, height: 800});
        await reportReturn(page);
      }
      await page.goto("/settings");
      await page.locator('a[href="/settings/password"]').click();
      await page.waitForURL("/settings/password");
      await page.locator("[data-document-parent]").click();
      await page.waitForURL("/settings");
      assert.deepEqual(errors, []);
      await collectionJourney(page, "project", "plan", "Rollout");
      await collectionJourney(page, "runbook", "check", "storage");
      await page.goto("/");
      await inventory(page, "project", "plan");
      await editProject(page, width);
      await page.locator('[data-area="inventory"]').click();
      await inventory(page, "runbook", "check");
      await editStep(page, width);
      await keepRejectedDraft(page);
      assert.deepEqual(errors, []);
      await page.close();
    }
    await principalReturn(browser);
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
