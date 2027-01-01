import { readFileSync } from "node:fs";
import { chromium } from "playwright-core";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
const browser = await chromium.launch({
  channel: "chrome",
  headless: true,
  args: ["--disable-background-networking"],
});
const page = await browser.newPage({ viewport: { width: 1440, height: 950 } });
page.setDefaultTimeout(4500);
const errors = [];
page.on("pageerror", (err) => {
  errors.push(err.message);
  console.log(err.stack);
});
const button = (name) => page.getByRole("button", { name, exact: true });
const click = async (name) => button(name).click();
const suffix = randomUUID().slice(0, 5);
try {
  const base = "http://127.0.0.1:" + (process.env.BW_TEST_PORT === "39764" ? "39764" : "39742");
  await page.goto(base + "/");
  await page.getByRole("button", { name: "Deutsch", exact: true }).click();
  await page.getByLabel("Benutzername").fill("Admin");
  await page.getByLabel("Passwort").fill("Example-only-admin-123");
  await click("Anmelden");

  const item = readFileSync("test-runtime/suite/ops-id", "utf8");
  const person = "Writer-" + item.split("-")[1];
  await page.locator('[data-item="' + item + '"]').click();
  await page.getByText("Port 8080", { exact: true }).waitFor();
  await page.getByText(/Letzter Versionswechsel/).waitFor();
  await page.getByRole("link", { name: /github.com/ }).waitFor();
  assert((await button("Aktivieren").count()) === 2);
  await page.getByText("Aus dem Repository vorgeschlagen").waitFor();
  await click("English");
  await page.getByText("Suggested from repository").waitFor();
  await click("Deutsch");
  await page.screenshot({ path: "test-runtime/operations.png" });
  await click("Verlauf");
  await page.getByPlaceholder(/Feld, Wert/).fill("Client Writer");
  await page.getByText("0.4.2 → 0.4.3", { exact: true }).waitFor();
  await page.locator("aside").getByRole("button", { name: "Lokaler Tresor" }).click();
  await button("Zugang hinterlegen").waitFor();
  assert((await page.getByLabel("Objektfilter").inputValue()) === item);
  assert((await button("30 s anzeigen").count()) >= 5);
  await page.screenshot({ path: "test-runtime/wallet.png" });
  await click("Weiteren Zugang für " + person);
  const name = "Access-" + suffix;
  await page.getByLabel("Bezeichnung", { exact: true }).fill(name);
  const marker = randomUUID();
  await page.getByLabel("Neuer geschützter Wert", { exact: true }).fill(marker);
  await click("Verschlüsselt speichern");
  const row = page.locator(".minor").filter({ hasText: name }).last();
  await row.waitFor();
  assert(!(await page.locator("body").innerText()).includes(marker));
  await row.getByRole("button", { name: "30 s anzeigen" }).click();
  await button("Ausblenden").waitFor();
  assert((await row.locator("textarea").inputValue()) === marker);
  await click("Ausblenden");
  await row.getByRole("button", { name: "Ersetzen" }).click();
  await page.getByLabel("Neuer geschützter Wert", { exact: true }).fill(randomUUID());
  await click("Verschlüsselt speichern");
  await row.getByText(/v2 ·/).waitFor();
  page.on("dialog", (d) => d.accept());
  await row.getByRole("button", { name: "Löschen" }).click();
  await row.waitFor({ state: "detached" });
  await click("Neuer Bereich");
  await page.getByLabel("Bereichsname").fill(name);
  await page.getByLabel(person, { exact: true }).selectOption("read");
  await click("Bereich speichern");
  await page.getByRole("button", { name: new RegExp(name + " · 2") }).waitFor();
  await click("Benutzer & Agenten");
  await page.locator(".userrow").filter({ hasText: person }).first().click();
  await click("Rechte ändern");
  await page
    .getByRole("dialog")
    .getByLabel(/Berechtigung/)
    .selectOption("read");
  await click("Rechte übernehmen");
  await button("Rechte ändern").waitFor();
  await page
    .getByRole("dialog")
    .getByText(/Lesen · Bis Widerruf/)
    .waitFor();
  assert(errors.length === 0);
  console.log(
    "OK UI placement, checks, version audit, grouped wallet, add, reveal, replace, delete, shared area and in-place token permission change",
  );
} catch (e) {
  await page.screenshot({ path: "test-runtime/wallet-failed.png" });
  throw e;
} finally {
  await browser.close();
}
