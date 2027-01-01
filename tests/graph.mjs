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
  await click("Topologie");
  await page.locator(".vertex").first().waitFor();
  await page.locator(".graph-controls select").nth(0).selectOption("edge");
  await page.locator(".graph-controls select").nth(2).selectOption("3");
  await page.locator(".vertex").filter({ hasText: "Kamera B" }).waitFor();
  await page.screenshot({ path: "test-runtime/graph.png" });
  await page.locator(".graph-controls select").nth(1).selectOption("cam2");
  await page.locator(".vertex").filter({ hasText: "Kamera B" }).click();
  await page.screenshot({ path: "test-runtime/path.png" });
  await click("Details öffnen");
  await page.getByRole("heading", { name: "Kamera B" }).waitFor();
  await click("Verwaltung");
  await click("Feldschema");
  await page.getByRole("heading", { name: "Feldschema", exact: true }).waitFor();
  if (await button("VLANs für Switches").count()) {
    await click("VLANs für Switches");
    await click("Auswirkungen prüfen");
    await click("Definition speichern");
    await page.getByText("VLANs · Feld gespeichert").waitFor();
  }
  await click("Inventar");
  await click("Neuer Eintrag");
  await page.locator(".drawer select").nth(0).selectOption("device");
  await page.getByLabel("Name oder Titel").fill("Switch " + suffix);
  await page.locator("input[list=roles]").fill("Switch");
  await page.getByRole("textbox", { name: /^VLANs/ }).fill("10, 30-34");
  await click("Speichern");
  await page.getByText("10, 30-34", { exact: true }).waitFor();
  await click("Benutzer & Agenten");
  await click("Zugang anlegen");
  await page.getByLabel("Anzeigename und Login").fill("AdminAgent-" + suffix);
  await page.locator(".drawer select").first().selectOption("admin");
  await page.locator(".drawer select").last().selectOption("full");
  await page.getByText("Vollzugriff ausdrücklich erteilen").click();
  await click("Zugang erstellen");
  await page.getByText("Nur einmal sichtbar").waitFor();
  const secret = await page.locator("textarea").inputValue();
  const userCheck = await page.request.post(base + "/api/accounts", {
    data: {},
    headers: { Authorization: "Bearer " + secret },
  });
  assert.equal(userCheck.status(), 200);
  page.on("dialog", (d) => d.accept());
  await click("Fertig");
  await page
    .locator(".row")
    .filter({ hasText: "AdminAgent-" + suffix })
    .click();
  await click("Widerrufen");
  await button("Widerrufen").waitFor({ state: "detached" });
  await click("Abbrechen");
  await click("Öffentliche Zugänge");
  await click("Intern · Web");
  await page.locator(".row").filter({ hasText: "Splunk" }).waitFor();
  await click("Datenimport");
  for (const [ext, content] of [
    ["csv", "id;kind;name;field.role\ncsv-" + suffix + ';host;"Gerät; Test";Desktop'],
    ["md", "# Doku " + suffix + "\nText"],
  ]) {
    await page
      .locator("input[type=file]")
      .setInputFiles({ name: suffix + "." + ext, mimeType: "text/plain", buffer: Buffer.from(content) });
    await click("Import bestätigen");
    await page.getByText(/Übernommen/).waitFor();
  }
  assert.deepEqual(errors, []);
  console.log(
    "OK UI graph, path, details, schema editor, VLAN field, admin agent approval and revoke, internal web, CSV and MD",
  );
} finally {
  await browser.close();
}
