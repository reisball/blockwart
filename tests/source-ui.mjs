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

  const name = "Loopback-" + suffix;
  await click("Lokaler Tresor");
  await click("Zugang hinterlegen");
  await page.getByLabel(/Zielobjekt/).selectOption("nas");
  await page.getByLabel("Bezeichnung", { exact: true }).fill(name);
  await page.getByLabel("Neuer geschützter Wert", { exact: true }).fill("fixture@pve!api=" + randomUUID());
  await click("Verschlüsselt speichern");
  await page.getByText(name, { exact: true }).waitFor();
  await click("Datenquellen");
  await click("Quelle hinzufügen");
  await page.getByLabel("Name der Quelle").fill(name);
  await page.getByLabel("Basisadresse").fill("https://127.0.0.1:39749");
  await page.getByLabel(/Host oder Standort/).selectOption("nas");
  await page.getByLabel(/Persönlicher Tresoreintrag/).selectOption({ label: name });
  page.on("dialog", (d) => d.accept());
  await click("Quelle registrieren");
  await page.getByRole("heading", { name }).waitFor();
  await page
    .locator("section")
    .filter({ has: page.getByRole("heading", { name }) })
    .getByRole("button", { name: "Quelle trennen" })
    .click();
  await page.getByRole("heading", { name }).waitFor({ state: "detached" });
  await click("Lokaler Tresor");
  const item = page.locator(".minor").filter({ hasText: name }).last();
  await item.getByRole("button", { name: "Löschen" }).click();
  await item.waitFor({ state: "detached" });
  assert.deepEqual(errors, []);
  console.log("OK UI personal safe, data source registration and disconnect without external request");
} finally {
  await browser.close();
}
