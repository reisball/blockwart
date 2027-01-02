import { chromium } from "playwright-core";
import { existsSync } from "node:fs";
import { randomUUID } from "node:crypto";
import assert from "node:assert/strict";

assert(existsSync("test-runtime/suite/running") && !existsSync("test-runtime/suite/done"));
const url = "http://127.0.0.1:39764/";
const browser = await chromium.launch({ channel: "chrome", args: ["--disable-background-networking"] });
const page = await browser.newPage({
  viewport: { width: 1440, height: 940 },
  colorScheme: "light",
  hasTouch: true,
});
const errors = [];
page.on("pageerror", (err) => {
  errors.push(err.message);
  console.log(err.message);
});
page.setDefaultTimeout(5200);
const btn = (name) => page.getByRole("button", { name, exact: true });
const items = page.locator("button.itemrow");
const cards = page.locator(".summary button");
const quick = page.locator(".quick-settings");
const picker = page.locator(".inventory-filters");
const q = page.locator(".search input").first();
const suffix = randomUUID().slice(0, 7);
const prefix = "UIcheck-" + suffix;
const user = "Reader-" + suffix;
const password = "Example-only-admin-123";
const field = "x_lab_" + suffix;
let session = "";
async function api(op, data) {
  const r = await page.request.post(url + "api/" + op, {
    data,
    headers: { Authorization: "Bearer " + session },
  });
  assert.equal(r.status(), 200, op);
  return r.json();
}
async function login(name) {
  await page.getByLabel("Username").fill(name);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await btn("Sign in").click();
  await quick.waitFor();
}
const width = async () =>
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), 0);
try {
  session = (await api("login", { name: "Admin", password })).session;
  const definition = { kind: "host", role: "Testing", key: field, label: "Lab rack", widget: "text" };
  const plan = await api("define_field", { field: definition, preview: true });
  await api("define_field", { field: definition, plan: plan.plan });
  const fields = {
    os: "FixtureOS",
    memory: "16 GiB",
    cpu: "FixtureCPU",
    role: "Testing",
    address_mode: "static",
    installed_at: "2026-01-03",
    [field]: "S4",
    extra: "manual",
  };
  const host = (
    await api("save_object", { data: { kind: "host", name: prefix + " server", fields }, key: randomUUID() })
  ).id;
  for (const kind of ["service", "device", "network"])
    await api("save_object", { key: randomUUID(), data: { kind, name: prefix + " " + kind } });
  await api("account", {
    name: user,
    password,
    active: true,
    kind: "human",
    role: "scoped",
    grants: [{ target: host, tree: false, level: "read" }],
  });
  const record = () => api("inspect", { id: host });
  await page.goto(url);
  await login("Admin");
  assert.deepEqual(
    await page
      .locator("nav .main-links [data-page]")
      .evaluateAll((nodes) => nodes.map((n) => n.dataset.page)),
    ["inventory", "topology", "external", "monitor", "search", "projects", "runbooks", "history", "reports"],
  );
  assert.equal(await btn("Administration").getAttribute("aria-expanded"), "false");
  assert.equal(await btn("Import").count(), 0);
  assert.equal(await page.locator(".tools .search").count(), 0);
  assert(await q.isVisible());
  await q.fill(prefix);
  assert(await page.locator(".top .search input").isVisible());
  await q.press("Enter");
  await page.getByRole("heading", { name: "Search catalog" }).waitFor();
  assert.equal(await q.inputValue(), prefix);
  await btn("Inventory").click();
  await btn("Search catalog").click();
  await page.getByRole("heading", { name: "Search catalog" }).waitFor();
  await page.keyboard.press("Control+k");
  assert(await q.evaluate((input) => document.activeElement === input));
  await page.keyboard.press("Escape");
  assert(await q.isVisible());
  assert.equal(await q.inputValue(), "");
  await btn("Administration").click();
  await btn("Settings").click();
  const draft = page.getByLabel("Current password", { exact: true });
  await draft.fill("unsaved-fixture");
  assert.equal(await page.locator(".top .navigation-tools, .top .restore-sidebar").count(), 0);
  assert.equal(await page.locator("nav .navigation-tools button").count(), 2);
  for (const name of ["Icons only", "Expand sidebar", "Hide sidebar", "Show sidebar"]) {
    assert(
      await btn(name).evaluate(
        (b, selector) => !!b.closest(selector),
        name === "Show sidebar" ? ".restore-sidebar" : "nav",
      ),
    );
    await btn(name).click();
    assert.equal(await draft.inputValue(), "unsaved-fixture");
  }
  await btn("Inventory").click();
  await quick.waitFor();
  assert.equal(await cards.count(), 4);
  await quick.locator("summary").click();
  for (const kind of ["Device", "Network"]) await quick.getByLabel(kind, { exact: true }).uncheck();
  assert.equal(await cards.count(), 2);
  await page.reload();
  await quick.waitFor();
  assert.equal(await cards.count(), 2);
  await quick.locator("summary").click();
  await quick.getByLabel("Device", { exact: true }).check();
  assert.equal(await cards.count(), 3);
  await quick.locator("summary").click();
  assert(await q.isVisible());
  await q.fill(prefix);
  assert.equal(await items.count(), 4);
  await page.locator('[data-card="host"]').click();
  assert.equal(await items.count(), 1);
  assert(await picker.getByRole("button", { name: /Remove filter · Object type · Host/ }).isVisible());
  await btn("Filters").focus();
  await page.keyboard.press("Enter");
  const services = picker.getByLabel("Service", { exact: true });
  await services.focus();
  await page.keyboard.press("Space");
  assert.equal(await items.count(), 2);
  await page.keyboard.press("Escape");
  assert(await picker.getByRole("button", { name: /Remove filter · Object type · Service/ }).isVisible());
  assert.equal(await btn("Filters").getAttribute("aria-expanded"), "false");
  await q.fill("no-results-" + suffix);
  assert.equal(await items.count(), 0);
  await q.fill(prefix);
  await btn("Icons only").click();
  const nav = page.locator("nav");
  const active = nav.locator('[aria-current="page"]');
  await active.focus();
  await active.locator("span").waitFor();
  await active.hover();
  await active.locator("span").waitFor();
  await btn("Hide sidebar").click();
  await nav.waitFor({ state: "hidden" });
  assert(await btn("Show sidebar").evaluate((b) => b === document.activeElement));
  await page.keyboard.press("Enter");
  assert(await nav.isVisible());
  assert(await btn("Hide sidebar").evaluate((b) => b === document.activeElement));
  assert.equal(await q.inputValue(), prefix);
  assert.equal(await items.count(), 2);
  await btn("Filters").click();
  await services.uncheck();
  assert.equal(await items.count(), 1);
  await picker.getByRole("button", { name: "All types" }).click();
  assert.equal(await items.count(), 4);
  assert.equal(await q.inputValue(), prefix);
  await services.check();
  await btn("Reset all").click();
  assert.equal(await q.inputValue(), "");
  assert.equal(await picker.locator(".applied").count(), 0);
  await q.fill(prefix);
  await page.locator('[data-item="' + host + '"]').click();
  const overview = page.locator(".field-grid");
  const value = (k) => overview.locator('[data-field="' + k + '"] dd');
  const input = (k) => page.locator('.drawer [data-field="' + k + '"] :is(input,select,textarea)').first();
  await value("gpu").waitFor();
  assert.equal((await value("gpu").innerText()).trim(), "Not set");
  assert.deepEqual((await record()).data.fields, fields);
  for (const key of ["cpu", "os", "memory", "extra", field])
    assert.equal((await value(key).innerText()).trim(), fields[key]);
  await btn("Edit").first().click();
  await page.getByRole("dialog").getByRole("button", { name: "Details" }).click();
  for (const [k, v] of Object.entries(fields)) assert.equal(await input(k).inputValue(), v, k);
  assert.equal(await input("gpu").inputValue(), "");
  await input("cpu").fill("Updated CPU");
  await page.getByRole("dialog").getByRole("button", { name: "Save", exact: true }).click();
  await page.getByRole("dialog").waitFor({ state: "detached" });
  assert.deepEqual((await record()).data.fields, { ...fields, cpu: "Updated CPU" });
  await page.reload();
  await quick.waitFor();
  await btn("Hide sidebar").click();
  await page.setViewportSize({ width: 320, height: 780 });
  await btn("Deutsch").tap();
  await btn("Dunkler Modus").tap();
  await btn("Menü").tap();
  await btn("Inventar").tap();
  await nav.waitFor({ state: "hidden" });
  await quick.locator("summary").tap();
  const extra = await quick
    .locator("input:not(:checked)")
    .evaluateAll((inputs) => inputs.map((input) => input.parentElement.innerText.trim()));
  for (const name of extra) await quick.getByLabel(name, { exact: true }).check();
  assert.equal(await cards.count(), 10);
  await width();
  assert(
    await page
      .locator(".summary small")
      .evaluateAll((nodes) => nodes.every((node) => node.clientHeight <= 18)),
  );
  for (const name of extra) await quick.getByLabel(name, { exact: true }).uncheck();
  await quick.locator("summary").tap();
  assert(await q.isVisible());
  await q.fill(prefix);
  assert.equal(await items.count(), 4);
  await btn("Filter").tap();
  await picker.getByLabel("Host", { exact: true }).tap();
  assert.equal(await items.count(), 1);
  await picker.getByLabel("Dienst", { exact: true }).tap();
  assert.equal(await items.count(), 2);
  await width();
  await picker.getByLabel("Dienst", { exact: true }).tap();
  await picker.getByLabel("Host", { exact: true }).tap();
  assert.equal(await items.count(), 4);
  await page.locator('[data-item="' + host + '"]').tap();
  await value("cpu").waitFor();
  assert.equal((await value("cpu").innerText()).trim(), "Updated CPU");
  assert.equal((await value("gpu").innerText()).trim(), "Nicht eingetragen");
  await width();
  await btn("Bearbeiten").first().tap();
  await page.getByRole("dialog").getByRole("button", { name: "Details" }).tap();
  assert.equal(await input("cpu").inputValue(), "Updated CPU");
  assert.equal(await input(field).inputValue(), "S4");
  await width();
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("dialog").getByRole("button", { name: "Schließen", exact: true }).tap();
  await page.setViewportSize({ width: 1280, height: 900 });
  await btn("Seitenleiste anzeigen").click();
  await page.waitForFunction(() => document.querySelector("nav").getAnimations().length === 0);
  const tools = nav.locator(".navigation-tools");
  assert(await tools.evaluate((el) => el.scrollWidth <= el.clientWidth));
  const lastItem = nav.locator(".admin-toggle");
  assert(
    await nav
      .locator("[data-page]")
      .evaluateAll((links) =>
        links.every(
          (b) => b.getBoundingClientRect().right <= b.closest("nav").getBoundingClientRect().right + 1,
        ),
      ),
  );
  const fits = async () =>
    assert(
      (await lastItem.boundingBox()).y + (await lastItem.boundingBox()).height <=
        (await nav.locator(".profile").boundingBox()).y,
    );
  await fits();
  await page.screenshot({ path: "test-runtime/sidebar-expanded-de.png" });
  await tools.getByRole("button", { name: "Nur Symbole" }).click();
  await tools.getByRole("button", { name: "Seitenleiste erweitern" }).hover();
  await tools.getByText("Seitenleiste erweitern").waitFor();
  await page.waitForFunction(() => document.querySelector("nav").getAnimations().length === 0);
  await fits();
  await page.screenshot({ path: "test-runtime/sidebar-icons-de.png" });
  await btn("Seitenleiste ausblenden").focus();
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "Seitenleiste anzeigen" }).waitFor();
  await page.keyboard.press("Enter");
  await tools.waitFor();
  await page.setViewportSize({ width: 901, height: 768 });
  assert(await tools.evaluate((el) => el.scrollWidth <= el.clientWidth));
  await tools.getByRole("button", { name: "Seitenleiste ausblenden" }).click();
  await page.getByRole("button", { name: "Seitenleiste anzeigen" }).click();
  await page.setViewportSize({ width: 1280, height: 900 });
  await btn("English").click();
  await btn("Logout").click();
  await login(user);
  assert.equal(await cards.count(), 4);
  assert.equal(await page.locator('[data-card="host"] strong').textContent(), "1");
  assert.equal(await page.locator('[data-card="service"] strong').textContent(), "0");
  await quick.locator("summary").click();
  for (const box of await quick
    .locator("input:checked")
    .all()
    .then((list) => list.reverse()))
    await box.uncheck();
  assert.equal(await cards.count(), 0);
  assert.equal(await items.count(), 1);
  await quick.getByLabel("Host", { exact: true }).check();
  await page.locator('[data-item="' + host + '"]').click();
  await value(field).waitFor();
  assert.equal(await btn("Edit").count(), 0);
  assert.equal(await nav.getByRole("button", { name: "Data sources" }).count(), 0);
  await btn("Logout").click();
  await login("Admin");
  assert.equal(await cards.count(), 3);
  assert.deepEqual(errors, []);
  console.log(
    "OK #798 saved, empty and custom values, isolated edit and read-only view, #799 rail, keyboard, restore and mobile, #800 per-user cards, #801 multi-type search, touch, EN/DE and themes",
  );
} catch (e) {
  console.log(await page.locator("h1").allTextContents());
  throw e;
} finally {
  await browser.close();
}
