import { chromium } from "playwright-core";
import { existsSync, readFileSync } from "node:fs";
import assert from "node:assert/strict";
assert(existsSync("test-runtime/suite/running") && !existsSync("test-runtime/suite/done"));
const url = "http://localhost:39764/";
const browser = await chromium.launch({ channel: "chrome", args: ["--disable-background-networking"] });
const page = await browser.newPage({ viewport: { width: 1440, height: 910 }, colorScheme: "light" });
page.setDefaultTimeout(5000);
const btn = (name) => page.getByRole("button", { name, exact: true });
const errors = [];
page.on("pageerror", (err) => errors.push(err.message));
try {
  const login = { name: "Admin", password: "Example-only-admin-123" };
  const session = (await (await page.request.post(url + "api/login", { data: login })).json()).session;
  const file = JSON.parse(readFileSync("examples/interfaces.json", "utf8"));
  file.items.find((d) => d.id === "nw-b").endpoints = [
    { id: "old", scope: "unknown", uri: "https://site.example/" },
  ];
  const upload = async (data) => {
    const r = await page.request.post(url + "api/import", {
      headers: { Authorization: "Bearer " + session },
      data,
    });
    assert.equal(r.status(), 200);
    return r.json();
  };
  await page.goto(url);
  await page.getByLabel("Username").fill(login.name);
  await page.getByLabel("Password", { exact: true }).fill(login.password);
  await btn("Sign in").click();

  await btn("Administration").click();
  await btn("Import").click();
  await page.getByLabel("Optional sample data").selectOption("interfaces");
  await btn("Preview example").click();
  await btn("Confirm import").waitFor();
  const { plan } = await upload({ file });
  await upload({ file, plan, apply: true });
  // Type while the navigation refresh is still pending.
  let resume;
  const paused = new Promise((resolve) => (resume = resolve));
  const pending = page.waitForRequest("**/api/snapshot");
  await page.route("**/api/snapshot", async (route) => {
    await paused;
    await route.continue();
  }, { times: 1 });
  await btn("Inventory").click();
  await pending;
  const dialog = page.getByRole("dialog");
  const save = async (name = "Save") => {
    await dialog.getByRole("button", { name, exact: true }).click();
    await dialog.waitFor({ state: "detached" });
  };
  const wire = (k) => dialog.locator('[data-wire="' + k + '"]');
  const input = (k) => dialog.locator('[data-nic="' + k + '"]');
  const press = async (el) => {
    await el.focus();
    await page.keyboard.press("Enter");
  };
  const width = async () =>
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), 0);
  const q = page.locator(".search input").first();
  const lan = page.locator('[data-network="nw-lan-b"]');
  const port = page.locator('[data-port="nw-v1"]');
  const path = page.locator("[data-interfaces]");
  const site = page.locator('[data-item="nw-b"]');
  assert(await q.isVisible());
  await q.fill("Site B");
  resume();
  await site.waitFor();
  assert.equal(await q.inputValue(), "Site B");
  await press(site);
  await lan.waitFor();
  assert.match(await lan.innerText(), /10\.20\.0\.7/);
  assert.doesNotMatch(await lan.innerText(), /10\.10\.0\.7/);
  await press(lan.getByText("LAN B", { exact: true }));
  await page.getByRole("heading", { level: 1, name: "LAN B" }).waitFor();
  await press(lan.getByText("net1", { exact: true }));
  await press(port.getByText("Dual NIC guest", { exact: true }));
  await path.locator('[data-port="nw-v0"]').waitFor();
  assert.match(await port.innerText(), /Bridge B[\s\S]*Port 2/);
  await page.screenshot({ path: "test-runtime/network-ui.png", fullPage: true });
  await btn("Show on graph").click();
  await page.locator("svg .edge title").filter({ hasText: /net1/ }).first().waitFor({ state: "attached" });
  const graph = page.locator(".graph-controls select");
  await graph.nth(1).selectOption("nw-sw2");
  await page
    .locator("svg .vertex title")
    .filter({ hasText: /SW2.*Tagged 20,30-32/ })
    .waitFor({ state: "attached" });
  await graph.nth(1).selectOption("nw-p2");
  await press(page.locator("svg .vertex").filter({ hasText: "Port 2" }));
  await btn("Open details").click();
  await page.getByRole("heading", { level: 1, name: "Port 2" }).waitFor();
  await page.goBack();
  assert.equal(await graph.nth(0).inputValue(), "nw-vm");
  assert.equal(await graph.nth(1).inputValue(), "nw-p2");
  for (const name of ["Dual NIC guest", "net1", "LAN B", "Site B"]) {
    await page.goBack();
    await page.getByRole("heading", { level: 1, name, exact: true }).waitFor();
  }
  await page.goBack();
  await site.waitFor();
  assert.equal(await q.inputValue(), "Site B");
  await q.fill("Core switch");
  await page.locator('[data-item="nw-switch"]').click();
  await path.getByText("SW1", { exact: true }).click();
  await btn("Edit").first().click();
  assert.equal(await input("untagged").inputValue(), "vlan");
  assert.equal(await input("native").inputValue(), "10");
  assert.equal(await input("pvid").inputValue(), "10");
  await save();
  await page.goBack();
  await path.getByText("SW2", { exact: true }).click();
  await path.getByText("Port 2", { exact: true }).waitFor();
  await btn("Edit").first().click();
  assert.equal(await input("tagged").inputValue(), "20,30-32");
  await input("tagged").fill("20,30,32");
  await save();
  await path.getByText("20,30,32", { exact: true }).waitFor();
  await page.goBack();
  await path.getByText(/Untagged 10.*PVID 10/).waitFor();
  await page.goBack();
  await q.fill("Site B");
  await site.click();
  await btn("Edit").first().click();
  assert.equal(await dialog.locator('input[type="url"]').count(), 0);
  await save();
  await page.getByText("https://site.example/", { exact: true }).waitFor();
  await press(btn("Add network"));
  assert.equal(await dialog.getByRole("combobox", { name: "Type", exact: true }).inputValue(), "network");

  assert.equal(await dialog.getByRole("combobox", { name: "Parent", exact: true }).inputValue(), "nw-b");
  await dialog.getByLabel("Name or title").fill("Test LAN");
  await dialog.locator('[data-field="prefix"] input').fill("203.0.113.0/24");
  await wire("gateway").selectOption("nw-router-a");
  await wire("uplinks_to").selectOption("nw-isp-a");
  await save();
  await page.getByRole("heading", { name: "Test LAN", level: 1 }).waitFor();
  await page.locator("[data-networks]").getByText("Internet A").waitFor();
  await page.goBack();
  await press(lan.getByText("Dual NIC guest", { exact: true }));
  for (const de of [false, true]) {
    if (de) {
      await page.setViewportSize({ width: 320, height: 780 });
      await page.emulateMedia({ colorScheme: "dark" });
      await btn("Deutsch").click();
      await width();
    }
    const add = btn(de ? "Schnittstelle hinzufügen" : "Add interface");
    await press(add);
    const title = dialog.getByLabel(de ? "Name oder Titel" : "Name or title");
    const name = de ? "Netzkarte 3" : "Third adapter";
    await title.fill(name);
    await dialog
      .getByRole("combobox", { name: de ? "Schnittstellentyp" : "Interface type", exact: true })
      .selectOption("virtual");
    await input("addresses").fill("10.20.0.71/24, 2001:db8:2::71/64");
    await input("tagged").fill("21, 30-32");
    await wire("member_of").selectOption("nw-lan-b");
    await wire("attached_to").selectOption("nw-br-b");
    await width();
    assert(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth));
    await save(de ? "Speichern" : "Save");
    await page.getByRole("heading", { level: 1, name }).waitFor();
    await path.getByText("Bridge B", { exact: true }).waitFor();
    await width();
    await btn(de ? "Bearbeiten" : "Edit")
      .first()
      .click();
    assert.equal(await input("addresses").inputValue(), "10.20.0.71/24, 2001:db8:2::71/64");
    assert.equal(await wire("attached_to").inputValue(), "nw-br-b");
    await title.fill(name + " updated");
    await wire("member_of").selectOption("nw-lan-a");
    await wire("attached_to").selectOption("nw-br-a");
    await input("addresses").fill("10.10.0.71/24");
    await save(de ? "Speichern" : "Save");
    await path.getByText("Bridge A", { exact: true }).waitFor();
    assert.match(await path.innerText(), /10\.10\.0\.71/);
    await width();
    if (de) await page.screenshot({ path: "test-runtime/network-de.png", fullPage: true });
    await page.goBack();
    await add.waitFor();
  }
  for (const id of ["nw-vm", "nw-lan-a"]) {
    const reader = "reader-" + id;
    const response = await page.request.post(url + "api/account", {
      headers: { Authorization: "Bearer " + session },
      data: {
        name: reader,
        password: login.password,
        role: "scoped",
        kind: "human",
        active: true,
        grants: [{ target: id, tree: false, level: "read" }],
      },
    });
    assert.equal(response.status(), 200);
    const limited = await browser.newPage();
    limited.setDefaultTimeout(5000);
    await limited.goto(url);
    await limited.getByLabel("Username").fill(reader);
    await limited.getByLabel("Password", { exact: true }).fill(login.password);
    await limited.getByRole("button", { name: "Sign in" }).click();
    await limited.locator('[data-item="' + id + '"]').click();
    await limited.locator(id === "nw-vm" ? "[data-interfaces]" : "[data-networks]").waitFor();
    assert.doesNotMatch(
      await limited.locator("body").innerText(),
      /net1|Bridge A|10\.10\.0\.7|Four-port NAS|SW1|Router A/,
    );
    assert.equal(await limited.getByRole("button", { name: "Edit", exact: true }).count(), 0);
    await limited.getByRole("button", { name: "Show on graph" }).click();
    await limited.locator(".vertex").waitFor();
    assert.equal(await limited.locator(".vertex").count(), 1);
    assert.equal(await limited.locator("svg .edge").count(), 0);
    await limited.close();
  }
  assert.deepEqual(errors, []);
  console.log(
    "OK networks, legacy endpoints, keyboard, filters, graph, EN + DE creation and edits, mobile dark and desktop light",
  );
} catch (e) {
  console.log(errors, await page.locator(".error").allInnerTexts());
  await page.screenshot({ path: "test-runtime/network-error.png" });
  throw e;
} finally {
  await browser.close();
}
