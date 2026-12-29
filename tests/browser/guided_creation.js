const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

async function create(browser, language, width) {
  const page = await browser.newPage({ baseURL: process.argv[2], viewport: { width, height: 720 } });
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.goto("/auth?lang=" + language);
  await page.locator("[name=login]").fill("operator");
  await page.locator("[name=password]").fill("synthetic-browser-password");
  await page.keyboard.press("Enter");
  await page.waitForURL("/");
  const button = page.locator("[data-add-object]");
  const dialog = page.locator("[data-add-dialog]");
  const kind = dialog.locator("select[name=kind]");
  const placement = dialog.locator("[name=relation_target_ref]");
  const name = dialog.locator("[name=primary_name]");
  const id = dialog.locator("[name=object_id]");
  const save = dialog.locator("[type=submit]");
  const events = [];
  const track = req => events.push([req.method(), new URL(req.url()).pathname]);
  assert.equal(await page.locator(".explorer-top-actions .primary-button:visible").count(), 1);
  assert.match(await button.innerText(), language === "en" ? /Add object/ : /Objekt hinzufügen/);
  await button.press("Enter");
  await dialog.locator("[name=kind]:focus").waitFor();
  page.on("request", track);
  await page.keyboard.press("ArrowDown");
  assert.equal(await kind.inputValue(), "host");
  assert.equal(await placement.inputValue(), "root");
  assert.ok(await dialog.locator('[data-owner="root"]').isVisible());
  await page.keyboard.press("ArrowDown");
  assert.equal(await kind.inputValue(), "system");
  assert.equal(await placement.locator('option[value="system:runtime"]').count(), 0);
  await page.keyboard.press("Tab");
  assert.ok(await placement.evaluate(e => e === document.activeElement));
  await page.keyboard.press("End");
  assert.match(await placement.inputValue(), /^host:/);
  assert.ok(await dialog.locator('[data-owner="hosts"]').isVisible());
  await kind.selectOption("device");
  assert.equal(await dialog.locator("[name=device_category]").isEnabled(), true);
  await placement.selectOption("system:runtime");
  assert.ok(await dialog.locator('[data-owner="attached_to"]').isVisible());
  assert.equal(await dialog.locator("[name=relation_type]").inputValue(), "attached_to");
  await kind.selectOption("project");
  assert.equal(await placement.inputValue(), "root");
  assert.equal(await placement.locator("option[value^='host:']").count(), 0);
  assert.ok(await dialog.locator("[name=category]").isVisible());
  await kind.selectOption("network");
  assert.ok(await dialog.locator("[name=new_network_category]").isVisible());
  await kind.selectOption("service");
  await placement.selectOption("system:runtime");
  assert.ok(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth), "No horizontal scroll");
  await name.fill("### Höhe Straße / " + "A".repeat(118) + " -");
  assert.match(await id.inputValue(), /^hohe-strasse-a+$/);
  assert.ok((await id.inputValue()).length <= 128);
  await name.fill("Edge A");
  assert.equal(await id.inputValue(), "edge-a");
  await id.fill("web");
  await name.fill("My proxy");
  assert.equal(await id.inputValue(), "web");
  assert.deepEqual(events, [], "No requests while previewing or suggesting an ID");
  const [conflict] = await Promise.all([page.waitForNavigation(), save.press("Enter")]);
  assert.equal(conflict.status(), 409);
  const submitted = new URLSearchParams(conflict.request().postData());
  const parentInstance = submitted.get("parent_instance_id");
  assert.ok(parentInstance);
  assert.equal(parentInstance, await placement.locator("option:checked").getAttribute(
    "data-parent-instance-id",
  ));
  await dialog.locator('[role="alert"]:focus').waitFor();
  assert.equal(await kind.inputValue(), "service");
  assert.equal(await placement.inputValue(), "system:runtime");
  assert.equal(await name.inputValue(), "My proxy");
  assert.equal(await id.inputValue(), "web");
  await id.fill("my-proxy-" + language);
  await save.press("Enter");
  await page.waitForURL(url => url.pathname === "/objects/my-proxy-" + language);
  await page.goto("/?kind=host&q=Edge&add=1");
  await dialog.locator("[name=kind]:focus").waitFor();
  await page.keyboard.press("Escape");
  await page.waitForURL("/?view=catalog&q=Edge&kind=host");
  await button.press("Enter");
  await dialog.locator("[name=kind]:focus").waitFor();
  await name.fill("New server " + language);
  await save.press("Enter");
  await page.waitForURL(url => url.pathname === "/objects/new-server-" + language);
  assert.deepEqual(events.filter(([method]) => method === "POST"),
    [["POST", "/objects"], ["POST", "/objects"], ["POST", "/roots"]]);
  assert.deepEqual(errors, []);
  console.log("Guided creation", language, width, "keyboard, local preview, duplicate + retry, root");
  page.off("request", track);
  for (const kind of ["runbook", "decision"]) {
    await optionalSources(page, kind, language === "en");
  }
  assert.deepEqual(errors, []);
  await page.close();
}

async function optionalSources(page, kind, guided) {
  const mode = guided ? "add" : "create_root";
  const form = page.locator(guided ? "[data-add-dialog] form" : "[data-create-root-form]");
  const prefix = kind === "runbook" ? "runbook_source" : "doc";
  const save = form.locator("[type=submit]");
  for (const partial of [false, true]) {
    const id = [kind, mode.replace("_", "-"), partial ? "partial" : "empty"].join("-");
    await page.goto("/?" + mode + "=1&kind=" + kind);
    await form.locator("[name=primary_name]").fill(id);
    await form.locator("[name=object_id]").fill(id);
    await form.locator("[name=" + kind + "_status]").selectOption(
      kind === "runbook" ? "draft" : "proposed",
    );
    const title = form.locator("[name=" + prefix + "_title]");
    assert.equal(await title.inputValue(), "");
    if (partial) {
      await title.fill("Incomplete source");
      const [rejected] = await Promise.all([page.waitForNavigation(), save.click()]);
      assert.equal(rejected.status(), 422);
      assert.equal(await title.inputValue(), "Incomplete source");
      if (kind === "runbook") {
        await form.locator('[data-row-list="runbook-sources-create"] [data-remove-row]').click();
        await form.locator("[name=object_id]").fill("invalid id");
        const [invalid] = await Promise.all([page.waitForNavigation(), save.click()]);
        assert.equal(invalid.status(), 422);
        assert.equal(await title.count(), 0, "A removed source must not return on a retry");
        await form.locator("[name=object_id]").fill(id);
      } else {
        await title.fill("");
        await form.locator('[data-add-row="decision-docs-create"]').click();
        assert.equal(await title.count(), 2);
      }
    }
    const [saved] = await Promise.all([page.waitForNavigation(), save.click()]);
    assert.equal(saved.status(), 200, id + " should save without a source");
    assert.equal(new URL(page.url()).pathname, "/objects/" + id);
  }
  console.log("Optional sources", kind, mode, "untouched, incomplete and removed or cleared on retry");
}

async function directCreation(browser, javaScriptEnabled) {
  const page = await browser.newPage({ baseURL: process.argv[2], javaScriptEnabled });
  page.setDefaultTimeout(5000);
  await page.goto("/auth?lang=en");
  await page.locator("[name=login]").fill("operator");
  await page.locator("[name=password]").fill("synthetic-browser-password");
  await page.keyboard.press("Enter");
  await page.waitForURL("/");
  const form = page.locator('form[action="/roots"], form[action="/objects"]');
  const valid = () => form.evaluate(f => f.checkValidity());
  const submitted = name => form.evaluate((f, key) => new FormData(f).has(key), name);
  const save = form.locator("[type=submit]");
  const kind = form.locator("[name=kind]");
  if (!javaScriptEnabled) {
    for (const [type, link] of [["host", "create_root"], ["system", "create"]]) {
      await page.goto("/?kind=" + type);
      await page.locator('.explorer-top-actions a[href*="' + link + '=1"]').click();
      assert.equal(await kind.inputValue(), type);
      await form.locator("[name=primary_name]").fill("No script " + type);
      await form.locator("[name=object_id]").fill("direct-" + type);
      if (type === "system") {
        await form.locator("[name=relation_target_ref]").selectOption("host:direct-host");
      }
      assert.equal(await valid(), true, "Visible fields suffice for " + type);
      assert.equal(await submitted("device_category"), false);
      assert.equal(await submitted("new_network_category"), false);
      await save.click();
      await page.waitForURL(url => url.pathname === "/objects/direct-" + type);
    }
    await page.goto("/?create_root=1&kind=device");
    await form.locator("[name=primary_name]").fill("Sensor");
    await form.locator("[name=object_id]").fill("sensor");
    assert.equal(await valid(), false);
    await form.locator("[name=device_category]").selectOption("sensor");
    assert.equal(await valid(), true);
  } else {
    await page.goto("/?create_root=1&kind=network");
    const category = form.locator("[name=new_network_category]");
    await form.locator("[name=primary_name]").fill("Segment");
    await form.locator("[name=object_id]").fill("bad id");
    assert.equal(await valid(), false);
    await category.selectOption("segment");
    assert.equal(await valid(), true);
    await kind.selectOption("device");
    assert.equal(await submitted("new_network_category"), false);
    assert.equal(await valid(), false);
    await form.locator("[name=device_category]").selectOption("sensor");
    assert.equal(await submitted("device_category"), true);
    assert.equal(await valid(), true);
    await kind.selectOption("host");
    assert.equal(await submitted("device_category"), false);
    assert.equal(await submitted("new_network_category"), false);
    assert.equal(await valid(), true);
    await kind.selectOption("network");
    const [rejected] = await Promise.all([page.waitForNavigation(), save.click()]);
    assert.equal(rejected.status(), 422);
    assert.equal(await category.inputValue(), "segment");
    await form.locator("[name=object_id]").fill("direct-segment");
    await save.click();
    await page.waitForURL(url => url.pathname === "/objects/direct-segment");
  }
  await page.close();
}

async function main() {
  assert.ok(process.env.BLOCKWART_CHROMIUM);
  const browser = await chromium.launch({ executablePath: process.env.BLOCKWART_CHROMIUM });
  try {
    console.log("Chromium", browser.version());
    await directCreation(browser, false);
    await directCreation(browser, true);
    await create(browser, "en", 1280);
    await create(browser, "de", 320);
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
