import { chromium } from "playwright-core";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { de } from "../web/de.js";
import { fields } from "../web/fields.js";
import { readFileSync, readdirSync } from "node:fs";

assert(existsSync("test-runtime/suite/running") && !existsSync("test-runtime/suite/done"));
for (const name of readdirSync("web").filter((name) => name.endsWith(".svelte") || name === "api.js")) {
  const source = readFileSync("web/" + name, "utf8");
  for (const [_, text] of source.matchAll(/(?:\bt|\$translator)\(\s*("(?:[^"\\]|\\.)*")/g)) {
    assert(Object.hasOwn(de, JSON.parse(text)), name + " missing translation " + text);
  }
}
for (const label of Object.values(fields)) assert(de["field|" + label]);
const contract = JSON.parse(readFileSync("agents/tools.json", "utf8"));
const edgeTypes = contract.find((tool) => tool.name === "blockwart.link").inputSchema.properties.add.items
  .properties.kind.enum;
const uiSource = readFileSync("web/api.js", "utf8");
const options = uiSource.match(/export const relations = (\[[^;]+\]);/)[1];
const kinds = JSON.parse(options.replace(/,\s*]/, "]"));
assert.deepEqual([...edgeTypes].sort(), [...kinds].sort(), "Relationship options differ");
const url = "http://127.0.0.1:39764/";
const browser = await chromium.launch({ channel: "chrome", args: ["--disable-background-networking"] });
const context = await browser.newContext({
  locale: "de-DE",
  colorScheme: "light",
  viewport: { width: 1360, height: 890 },
});
const errors = [];
context.on("page", (p) => p.on("pageerror", (e) => errors.push(e.message)));
const page = await context.newPage();
context.setDefaultTimeout(5000);
const btn = (name) => page.getByRole("button", { name, exact: true });
const head = (name) => page.getByRole("heading", { name, exact: true }).first().waitFor();
const check = async (lang, theme, tab = page) => {
  await tab.locator('html[lang="' + lang + '"][data-theme="' + theme + '"]').waitFor();
  assert.equal(await tab.evaluate(() => getComputedStyle(document.documentElement).colorScheme), theme);
};
try {
  await page.goto(url);
  await head("Sign in");
  await check("en", "light");
  const favicon = await page.request.get(url + "plattenblick.svg");
  assert.equal(favicon.status(), 200);
  assert.equal(favicon.headers()["content-type"], "image/svg+xml");
  assert(await page.locator(".brand img").evaluate((img) => img.complete && img.naturalWidth > 0));
  await page.emulateMedia({ colorScheme: "dark" });
  await check("en", "dark");
  await btn("Light mode").click();
  await page.getByLabel("Username").fill("Admin");
  await btn("Deutsch").click();
  await check("de", "light");
  assert.equal(await page.getByLabel("Benutzername").inputValue(), "Admin");
  await btn("Dunkler Modus").click();
  await page.reload();
  await check("de", "dark");
  await head("Anmelden");
  await page.screenshot({ path: "test-runtime/login-dark.png" });
  await btn("English").click();
  await page.getByLabel("Username").fill("Admin");
  await page.getByLabel("Password", { exact: true }).fill("Example-only-admin-123");
  await btn("Sign in").click();
  await head("Inventory");
  await check("en", "dark");
  await btn("Administration").click();
  const nav = page.locator("nav [data-page]");
  assert.equal(await nav.count(), 15);
  const english = await nav.allTextContents();
  for (let i = 0; i < 15; i++) {
    await nav.nth(i).click();
    await head(english[i].trim());
    await btn("Deutsch").click();
    await check("de", "dark");
    await head((await nav.nth(i).textContent()).trim());
    await btn("English").click();
    await check("en", "dark");
    await head(english[i].trim());
  }
  const updates = page.locator("[data-updates]");
  await updates.getByText("Installed version · " + readFileSync("VERSION", "utf8").trim()).waitFor();
  let requests = 0;
  await page.route("**/api/updates", async (route) => {
    requests++;
    if (requests === 1) return route.fulfill({ json: { installed: "0.3.1", state: "unavailable" } });
    if (requests === 2) return route.fulfill({ status: 503, json: { error: "network" } });
    return route.fulfill({
      json: {
        installed: "0.3.1",
        state: "available",
        available: "0.99.2",
        link: "https://github.com/reisball/blockwart/releases/tag/v0.99.2",
        notes: "Test release <script>literal</script>",
      },
    });
  });
  await btn("Check for updates").click();
  await updates.getByText("No compatible stable package has been published.").waitFor();
  await btn("Deutsch").click();
  await btn("Nach Updates suchen").click();
  await updates.getByText(/Update-Prüfung fehlgeschlagen/).waitFor();
  await btn("Nach Updates suchen").click();
  await updates.getByText("Update verfügbar · 0.99.2").waitFor();
  await updates.getByText("Änderungen · 0.99.2").click();
  await updates.getByText("Test release <script>literal</script>").waitFor();
  await updates.getByText("Update durchführen").click();
  const choice = updates.getByLabel("Vor dem Update sichern");
  assert.equal(await choice.inputValue(), "default");
  await choice.selectOption("no");
  await updates.getByText(/Ohne Sicherung/).waitFor();
  assert.deepEqual(await updates.locator("code").allTextContents(), [
    "./blockwart update --no-backup",
    "sudo /opt/blockwart/blockwart update --no-backup",
    ".\\Update.ps1 -NoBackup",
  ]);
  await updates.getByLabel("Als Standard für diesen Host festlegen").check();
  await updates.getByText(".\\Update.ps1 -SetBackup no", { exact: true }).waitFor();
  await updates.getByText("./blockwart update --set-backup no", { exact: true }).waitFor();
  await page.setViewportSize({ width: 320, height: 820 });
  assert(
    await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    "narrow update settings",
  );
  await choice.selectOption("yes");
  await updates.getByText(".\\Update.ps1 -Backup", { exact: true }).waitFor();
  await choice.selectOption("default");
  await updates.getByText("./blockwart update", { exact: true }).waitFor();
  assert.equal(requests, 3);
  await page.setViewportSize({ width: 1360, height: 890 });
  await btn("English").click();
  const theme = page.getByRole("combobox", { name: "Appearance", exact: true });
  await theme.selectOption("system");
  await page.emulateMedia({ colorScheme: "light" });
  await check("en", "light");
  await theme.selectOption("dark");
  await check("en", "dark");
  const guide = await context.newPage();
  await guide.goto(url + "?agent=setup");
  await guide.getByText("Set up with an agent", { exact: true }).waitFor();
  await check("en", "dark", guide);
  await btn("Inventory").click();
  await head("Inventory");
  await page.screenshot({ path: "test-runtime/inventory-dark-en.png" });
  await btn("New item").click();
  await page.getByLabel("Name or title").fill("Draft-42");
  await guide.getByRole("button", { name: "Deutsch" }).click();
  await check("de", "dark");
  assert.equal(await page.getByLabel("Name oder Titel").inputValue(), "Draft-42");
  await guide.getByRole("button", { name: "Heller Modus" }).click();
  await check("de", "light");
  await guide.close();
  page.once("dialog", (d) => d.accept());
  await btn("Schließen").click();
  await btn("Abmelden").click();
  await head("Anmelden");
  await check("de", "light");
  await page.reload();
  await head("Anmelden");
  await check("de", "light");
  for (const width of [320, 390, 768, 1440]) {
    await page.setViewportSize({ width, height: 844 });
    assert(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      "overflow " + width,
    );
  }
  assert.deepEqual(errors, []);
  console.log(
    "OK English default on German OS, Plattenblick, sign-in, device/light/dark, 15 sections, settings, draft across tabs, logout, reload, four widths",
  );
} finally {
  await browser.close();
}
