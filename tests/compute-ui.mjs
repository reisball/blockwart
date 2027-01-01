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
  const file = JSON.parse(readFileSync("examples/compute.json", "utf8"));
  const upload = async (data) => {
    const r = await page.request.post(url + "api/import", {
      headers: { Authorization: "Bearer " + session },
      data,
    });
    assert.equal(r.status(), 200);
    return r.json();
  };
  const { plan } = await upload({ file });
  await upload({ file, plan, apply: true });
  await page.goto(url);
  await page.getByLabel("Username").fill(login.name);
  await page.getByLabel("Password", { exact: true }).fill(login.password);
  await btn("Sign in").click();
  const controls = page.locator(".compute-filter");
  await controls.locator("summary").focus();
  await page.keyboard.press("Enter");
  const type = controls.getByLabel("Compute type");
  await type.selectOption("physical_host");
  for (const id of ["metal-a", "metal-b", "metal-c"])
    await page.locator('[data-item="' + id + '"]').waitFor();
  assert.equal(await page.locator('[data-item="platform-a"]').count(), 0);
  await page.locator('[data-item="metal-a"]').click();
  for (const amount of ["64 GiB", "62 GiB", "60 GiB", "2048 GiB"])
    await page.getByText(amount, { exact: true }).waitFor();
  await page.locator(".chain").getByRole("button", { name: "Lab web", exact: true }).click();
  await page.locator(".chain").getByRole("button", { name: "Metal A", exact: true }).waitFor();
  await page.goBack();
  await page.goBack();
  assert.equal(await type.inputValue(), "physical_host");
  await type.selectOption("");
  await controls.getByLabel("Execution host").selectOption("metal-a");
  assert.equal(await page.locator("button.itemrow").count(), 1);
  await controls.getByLabel("Include nested workloads").check();
  assert.equal(await page.locator("button.itemrow").count(), 6);
  await controls.getByLabel("Runtime state").selectOption("stopped");
  assert.equal(await page.locator("button.itemrow").count(), 2);
  await type.selectOption("system_container");
  await page.setViewportSize({ width: 320, height: 780 });
  await page.emulateMedia({ colorScheme: "dark" });
  await btn("Deutsch").click();
  await controls.getByLabel("Ausführungstyp").waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), 0);
  await page.locator('[data-item="guest-lxc"]').click();
  await page.getByText(/Laufzeitstatus/).waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), 0);
  await btn("Bearbeiten").first().click();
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
    "OK localhost, independent compute filters, 3 hosts, full paths, keyboard, back, resources, mobile, DE/EN, dark/light and typed edits",
  );
} finally {
  await browser.close();
}
