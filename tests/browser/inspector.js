const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

async function connectionDrafts(page) {
  await page.goto("/?selected=desk");
  const editor = page.locator('[data-inspected="host:desk"]');
  const group = editor.locator("[data-inspect-group=connections]");
  await group.locator("summary").click();
  await group.locator("[data-section-edit]").click();
  const path = ref => editor.locator("details").filter({
    has: page.locator('form:has([data-path-editor]) input[name=target_ref][value="' + ref + '"]')
  });
  const route = path("network:gate");
  await route.locator(":scope > summary").click();
  const rows = route.locator("[data-path-remove]");
  assert.equal(await rows.count(), 2);
  await rows.last().click();
  const prompts = [];
  const cancel = async dialog => {
    prompts.push(dialog.type());
    await dialog.dismiss();
  };
  page.on("dialog", cancel);
  await page.locator("[data-inspect-close]").click();
  assert.deepEqual(prompts, ["confirm"]);
  assert.equal(await rows.count(), 1);
  const other = path("network:blue");
  await other.locator(":scope > summary").click();
  const field = other.locator("[data-path-column=interface]");
  await field.fill("test1");
  await other.locator("form:has([data-path-editor]) [type=submit]").click();
  assert.deepEqual(prompts, ["confirm", "confirm"]);
  assert.equal(await field.inputValue(), "test1");
  assert.equal(await rows.count(), 1);
  page.off("dialog", cancel);
  page.once("dialog", dialog => dialog.accept());
  await page.locator("[data-inspect-close]").click();
  assert.ok(await page.locator("[data-inspector]").isHidden());
}

async function referenceReturn(page) {
  const ref = "credential_reference:test-ref";
  await page.goto("/?view=catalog&kind=credential_reference&q=Safe%20entry");
  const row = page.locator('tr[data-asset-ref="' + ref + '"]');
  await row.locator(".asset-name").click();
  const panel = page.locator('[data-inspected="' + ref + '"]');
  await panel.waitFor();
  await page.locator("[data-inspector-details]").click();
  await page.locator("[data-detail-back]").waitFor();
  const detail = new URL(page.url());
  assert.equal(detail.pathname, "/objects/test-ref");
  assert.ok(detail.searchParams.get("return_state"));
  await page.locator("[data-detail-back]").click();
  await panel.waitFor();
  const catalog = new URL(page.url());
  assert.equal(catalog.pathname, "/");
  assert.equal(catalog.searchParams.get("kind"), "credential_reference");
  assert.equal(catalog.searchParams.get("q"), "Safe entry");
  assert.ok(await row.evaluate(el => el.classList.contains("selected")));
}

async function main() {
  const browser = await chromium.launch({executablePath: process.env.BLOCKWART_CHROMIUM});
  const errors = [];
  try {
    for (const [user, locale, width] of [["reader", "en", 320], ["operator", "de", 390], ["operator", "en", 1366]]) {
      const page = await browser.newPage({baseURL: process.argv[2], viewport: {width, height: 800}});
      page.on("pageerror", e => errors.push(e.message));
      page.setDefaultTimeout(7500);
      await page.goto("/auth?lang=" + locale);
      await page.locator("[name=login]").fill(user);
      await page.locator("[name=password]").fill("synthetic-browser-password");
      await page.keyboard.press("Enter");
      await page.waitForURL("/");
      const row = page.locator('tr[data-asset-ref="host:edge-b"]');
      const panel = page.locator('[data-inspected="host:edge-b"]');
      const group = name => panel.locator('[data-inspect-group="' + name + '"]');
      const open = async name => {
        await group(name).locator("summary").click();
        await group(name).locator("[data-section-edit]").click();
      };
      const save = async () => {
        await Promise.all([page.waitForNavigation(), panel.locator('button[type=submit]').click()]);
        if (!await panel.isVisible()) await row.click();
        await panel.waitFor();
      };
      await row.click();
      await panel.waitFor();
      assert.equal(await row.locator("svg.object-icon[data-icon=host]").count(), 1);
      assert.equal(await panel.locator("svg.object-icon[data-icon=host]").count(), 1);
      assert.equal(await row.locator("[data-detail-trigger]").count(), 0);
      assert.equal(await panel.locator("details.inspect-group[open]").count(), 0);
      assert.equal(await panel.locator("details.inspect-group").count(), 5);
      await group("connections").locator("summary").click();
      await panel.locator('.inspect-connection[href^="/objects/runtime"]').waitFor();
      await panel.evaluate(el => {el.parentElement.parentElement.scrollTop = 5000;});
      for (const control of ["[data-inspector-details]", "[data-inspect-close]"]) {
        const box = await page.locator(control).boundingBox();
        assert.ok(box && box.x >= 0 && box.x + box.width <= width && box.y + box.height <= 800);
      }
      if (user === "reader") {
        assert.equal(await panel.locator("[data-section-edit]").count(), 0);
        assert.ok(await page.locator("[data-inspect-edit]").isHidden());
      } else {
        const version = String(width);
        await open("hardware");
        await panel.locator("[name=hardware_model]").fill("Sample " + width);
        await save();
        await panel.getByText("Sample " + width, {exact:true}).first().waitFor();
        await open("installed-software");
        await panel.locator("[data-add-row]").click();
        await panel.locator("[name=software_name]").last().fill("Example " + width);
        await panel.locator("[name=software_version]").last().fill(version);
        await save();
        await group("installed-software").locator("summary").click();
        await panel.getByText("Example " + width, {exact:true}).waitFor();
        await open("endpoints");
        await panel.locator("[name=endpoint_type]").first().waitFor();
        assert.equal(await page.evaluate(() => document.activeElement.name), "endpoint_type");
        await panel.locator("[name=endpoint_type]").first().selectOption("SSH");
        await panel.locator("[name=endpoint_url]").first().fill("ssh://demo.invalid");
        await panel.locator("[name=endpoint_port]").first().fill("22");
        await panel.locator("[name=address_ip]").first().fill("192.0.2.3");
        await save();
        await panel.getByText("192.0.2.3", {exact:true}).first().waitFor();
        await open("network");
        assert.equal(await panel.locator("[name=address_ip]").first().inputValue(), "192.0.2.3");
        assert.equal(await panel.locator("[name=endpoint_url]").first().inputValue(), "ssh://demo.invalid");
        await panel.locator('[name=address_ip]').first().press("Escape");
        await open("connections");
        await panel.locator("[data-cancel-edit]").click();
        await group("connections").locator("summary").waitFor();
      }
      await page.locator("[data-inspect-close]").click();
      assert.ok(await page.locator("[data-inspector]").isHidden());
      if (user === "operator" && width === 1366) {
        const project = page.locator('tr[data-asset-ref="project:plan"]');
        const preview = await project.locator(".quick-preview").boundingBox();
        const name = await project.locator(".workspace-link").boundingBox();
        assert.ok(preview.x >= name.x + name.width && preview.y < name.y + name.height &&
          name.y < preview.y + preview.height, "The preview sits next to the project name");
        const service = page.locator('[data-inspected="service:web"]');
        const connections = service.locator("[data-inspect-group=connections]");
        const link = connections.locator('a[href^="/objects/db"]');
        await page.locator('tr[data-asset-ref="service:web"]').click();
        await connections.locator("summary").click();
        await link.waitFor();
        await connections.locator("[data-section-edit]").click();
        const remove = service.locator(".relationship-removal").filter({
          has: page.locator('input[name=to_ref][value="service:db"]')
        });
        await remove.locator("summary").click();
        await Promise.all([page.waitForNavigation(), remove.locator("button[type=submit]").click()]);
        await connections.locator("summary").click();
        assert.equal(await link.count(), 0);
        await connections.locator("[data-section-edit]").click();
        const add = service.locator("#dependency-editor");
        await add.locator("[name=target_ref]").selectOption("service:db");
        await Promise.all([page.waitForNavigation(), add.locator("button[type=submit]").click()]);
        await connections.locator("summary").click();
        await link.waitFor();
        assert.equal(new URL(page.url()).pathname, "/");
        await page.locator("[data-inspector-details]").click();
        await page.locator('[data-section-links] a[href="#endpoints-title"]').click();
        await page.locator('[aria-labelledby="endpoints-title"] a[href*="edit=network"]').click();
        await page.locator('#endpoints-title:focus').waitFor();
        assert.ok(await page.locator('[name=endpoint_type]').first().isVisible());
        await connectionDrafts(page);
      }
      if (user === "operator") await referenceReturn(page);
      await page.close();
    }
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
}

main().catch(e => {console.error(e); process.exitCode = 1;});
