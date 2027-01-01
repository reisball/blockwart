import { chromium } from "playwright-core";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
const browser = await chromium.launch({
  channel: "chrome",
  headless: true,
  args: ["--disable-background-networking"],
});
const page = await browser.newPage({ viewport: { width: 1360, height: 850 } });
page.setDefaultTimeout(5000);
const errors = [];
page.on("pageerror", (err) => {
  errors.push(err.message);
  console.log(err.stack);
});
const button = (name) => page.getByRole("button", { name, exact: true });
const click = async (name) => button(name).click();
const fill = (locator, value) => locator.fill(value);
const account = "Agent-" + randomUUID().slice(0, 6);
try {
  const base = "http://127.0.0.1:" + (process.env.BW_TEST_PORT === "39764" ? "39764" : "39742");
  await page.goto(base + "/");
  await page.getByRole("button", { name: "Deutsch", exact: true }).click();
  await fill(page.getByLabel("Benutzername"), "Admin");
  await fill(page.getByLabel("Passwort"), "Example-only-admin-123");
  await click("Anmelden");
  await click("Verwaltung");
  await button("Benutzer & Agenten").waitFor();
  await page.screenshot({ path: "test-runtime/inventory.png" });
  await click("Öffentliche Zugänge");
  await page.locator(".row").filter({ hasText: "Fotodienst" }).click();
  await page.getByText("http://inside.example:8080/", { exact: true }).waitFor();
  await click("Zurück");
  await click("Benutzer & Agenten");
  await click("Zugang anlegen");
  await fill(page.getByLabel("Anzeigename und Login"), account);
  await click("Freigabe");
  await page.locator("select[required]").selectOption("nas");
  await page.getByText("Untergeordnete Einträge einschließen").click();
  await fill(page.getByLabel("Tokenname"), "Desktop");
  await page.screenshot({ path: "test-runtime/access.png" });
  await click("Zugang erstellen");
  await page.getByText("Nur einmal sichtbar").waitFor();
  const secret = await page.locator("textarea").inputValue();
  assert(secret.startsWith("bw_"));
  page.on("dialog", (d) => d.accept());
  await click("Fertig");
  const auth = await page.request.post(base + "/api/snapshot", {
    data: {},
    headers: { Authorization: "Bearer " + secret },
  });
  assert.equal(Object.keys((await auth.json()).items).length, 3);
  await page.locator(".row").filter({ hasText: account }).click();
  await click("Widerrufen");
  await button("Widerrufen").waitFor({ state: "detached" });
  const invalid = await page.request.post(base + "/api/snapshot", {
    data: {},
    headers: { Authorization: "Bearer " + secret },
  });
  assert.equal(invalid.status(), 401);
  await click("Abbrechen");
  await click("Datenimport");
  await click("Beispiel prüfen");
  await page.getByText("24 unverändert").waitFor();
  await click("Inventar");
  await click("Neuer Eintrag");
  await fill(page.getByLabel("Name oder Titel"), "Testgerät");
  await click("Speichern");
  await page.getByRole("heading", { name: "Testgerät" }).waitFor();
  await click("Eintrag löschen");
  await page.getByRole("heading", { name: "Inventar" }).waitFor();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "test-runtime/mobile.png" });
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  await click("Menü");
  await click("Benutzer & Agenten");
  await click("Zugang anlegen");
  await click("Person");
  assert(await page.getByLabel("Passwort").isVisible());
  assert.deepEqual(errors, []);
  console.log(
    "OK UI: login, endpoints, back, agent, subtree, token creation + revoke, import preview, create/delete, mobile",
  );
} finally {
  console.log("Page errors:", errors);
  await browser.close();
}
