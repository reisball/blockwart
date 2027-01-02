import { chromium } from "playwright-core";
import { existsSync } from "node:fs";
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
  await page.goto(url);
  await page.getByLabel("Username").fill(login.name);
  await page.getByLabel("Password", { exact: true }).fill(login.password);
  await btn("Sign in").click();
  await btn("Administration").click();
  await btn("Import").click();
  await page.getByLabel("Optional sample data").selectOption("compute");
  await btn("Preview example").click();
  await btn("Confirm import").click();
  await btn("Open inventory").click();
  const controls = page.locator(".inventory-filters");
  await btn("Filters").focus();
  await page.keyboard.press("Enter");
  const type = controls.getByRole("combobox", { name: "Compute type" });
  await type.selectOption("physical_host");
  for (const id of ["metal-a", "metal-b", "metal-c"])
    await page.locator('[data-item="' + id + '"]').waitFor();
  assert.equal(await page.locator('[data-item="platform-a"]').count(), 0);
  await page.locator('[data-item="metal-a"]').click();
  for (const amount of ["64 GiB", "62 GiB", "60 GiB", "2048 GiB"])
    await page.getByText(amount, { exact: true }).waitFor();
  await page.getByRole("button", { name: /^Show more/ }).click();
  await page.locator(".chain").getByRole("button", { name: "Lab web", exact: true }).click();
  await page.locator(".chain").getByRole("button", { name: "Metal A", exact: true }).waitFor();
  // A slow first refresh must not replace the filters after the second Back.
  let resume;
  const paused = new Promise((resolve) => (resume = resolve));
  const pending = page.waitForRequest("**/api/snapshot");
  await page.route(
    "**/api/snapshot",
    async (route) => {
      await paused;
      await route.continue();
    },
    { times: 1 },
  );
  await page.goBack();
  const delayed = await pending;
  await page.goBack();
  await type.waitFor();
  resume();
  await (await delayed.response()).finished();
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))),
  );
  assert.equal(await type.inputValue(), "physical_host");
  await type.selectOption("");
  await controls.getByLabel("Execution host").selectOption("metal-a");
  assert.equal(await page.locator("button.itemrow").count(), 1);
  await controls.getByLabel("Include nested workloads").check();
  assert.equal(await page.locator("button.itemrow").count(), 6);
  await controls.getByRole("combobox", { name: "Runtime state" }).selectOption("stopped");
  assert.equal(await page.locator("button.itemrow").count(), 2);
  await type.selectOption("system_container");
  await btn("Filters").click();
  assert.equal(await btn("Filters").getAttribute("aria-expanded"), "false");
  await controls.getByRole("button", { name: /Remove filter · Runtime state/ }).click();
  assert.equal(await controls.getByRole("button", { name: /Remove filter · Runtime state/ }).count(), 0);
  assert.equal(await controls.getByRole("button", { name: /Remove filter · Execution host/ }).count(), 2);
  await btn("Filters").click();
  await controls.getByRole("combobox", { name: "Runtime state" }).selectOption("stopped");
  await page.setViewportSize({ width: 320, height: 780 });
  await page.emulateMedia({ colorScheme: "dark" });
  await btn("Deutsch").click();
  await controls.getByRole("combobox", { name: "Ausführungstyp" }).waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), 0);
  await page.locator('[data-item="guest-lxc"]').click();
  await page.getByText(/Laufzeitstatus/).waitFor();
  assert.equal(await page.locator(".runtime b").innerText(), "Aus");
  assert.equal(await page.getByText("Aktiv", { exact: true }).count(), 0);
  await page.screenshot({ path: "test-runtime/stopped-de.png", animations: "disabled" });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), 0);
  await btn("Bearbeiten").first().click();
  await btn("Ausführung").click();
  await page.getByRole("dialog").getByLabel("Ausführungstyp").selectOption("application_container");
  await page.getByRole("dialog").getByLabel("Technologie").fill("OCI");
  await page.getByRole("dialog").getByRole("button", { name: "Speichern" }).click();
  await page.getByRole("dialog").waitFor({ state: "detached" });
  await page
    .getByText(/Anwendungscontainer/)
    .first()
    .waitFor();
  assert.deepEqual(errors, []);
  console.log(
    "OK localhost, unified inventory filters, 3 hosts, full paths, keyboard, back, resources, mobile, DE/EN, dark/light and typed edits",
  );
} finally {
  await browser.close();
}
