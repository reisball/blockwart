import { chromium } from "playwright-core";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { readFileSync, existsSync } from "node:fs";
assert(
  process.env.BW_TEST_PORT === "39764" &&
    existsSync("test-runtime/suite/running") &&
    !existsSync("test-runtime/suite/done"),
);
const pve = JSON.parse(readFileSync("test-runtime/suite/pve.json", "utf8"));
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
  const base = "http://127.0.0.1:39764";
  await page.goto(base + "/");
  await page.getByRole("button", { name: "Deutsch", exact: true }).click();
  await page.getByLabel("Benutzername").fill("Admin");
  await page.getByLabel("Passwort").fill("Example-only-admin-123");
  await click("Anmelden");

  await button("Verwaltung").waitFor();
  const manualName = "Saved VM " + suffix;
  const manual = await page.request.post(base + "/api/save_object", {
    headers: { Authorization: "Bearer " + (await page.evaluate(() => sessionStorage.bwSession)) },
    data: {
      key: randomUUID(),
      data: {
        kind: "system",
        name: manualName,
        compute: { type: "vm" },
        text: "Keep these notes",
        fields: { monitor: "http://127.0.0.1:1/" },
      },
    },
  });
  assert.equal(manual.status(), 200);
  const manualId = (await manual.json()).id;
  const blocked = await page.request.post(base + "/api/probe", {
    headers: { Authorization: "Bearer " + (await page.evaluate(() => sessionStorage.bwSession)) },
    data: { id: manualId, field: "monitor" },
  });
  assert.equal((await blocked.json()).code, "approval_required");
  await page.reload();
  await click("Verwaltung");
  const name = "Loopback-" + suffix;
  await click("Lokaler Tresor");
  await click("Zugang hinterlegen");
  await page.getByLabel(/Zielobjekt/).selectOption("nas");
  await page.getByLabel("Bezeichnung", { exact: true }).fill(name);
  await page.getByLabel("Neuer geschützter Wert", { exact: true }).fill(pve.token);
  await click("Verschlüsselt speichern");
  await page.getByText(name, { exact: true }).waitFor();
  await click("Datenquellen");
  await click("Quelle hinzufügen");
  await page.getByLabel("Name der Quelle").fill(name);
  await page.getByLabel("Basisadresse").fill("https://127.0.0.1:" + pve.port);
  await page.getByLabel(/Host oder Standort/).selectOption("nas");
  await page.getByLabel(/Persönlicher Tresoreintrag/).selectOption({ label: name });
  await page.getByText("Eigene Zertifizierungsstelle", { exact: true }).click();
  await page.getByLabel("CA · PEM").fill(pve.ca);
  assert(await page.getByLabel("Externe ID anzeigen").isChecked());
  assert(!(await page.getByLabel("Schnittstellen und konfigurierte IP-Adressen").isChecked()));
  await page.getByLabel("Bezeichnung am Objekt (optional)").fill("Lab source");
  await page.getByLabel("Speicherplatz", { exact: true }).uncheck();
  for (const key of [
    "Schnittstellen und konfigurierte IP-Adressen",
    "Privilegien, Nesting und Startoptionen",
    "PCI- und Geräteweitergabe",
    "Adressen laufender Gäste abfragen",
  ])
    await page.getByLabel(key).check();
  page.on("dialog", (d) => d.accept());
  await click("Quelle registrieren");
  await page.getByRole("heading", { name }).waitFor();
  await click("Datenquelle bearbeiten");
  assert(await page.getByLabel("Adressen laufender Gäste abfragen").isChecked());
  assert(!(await page.getByLabel("Speicherplatz", { exact: true }).isChecked()));
  await page.getByLabel("Namensänderungen des Gasts oder Knotens anzeigen").check();
  await click("Speichern");
  await page.getByLabel("Externe ID anzeigen").waitFor({ state: "detached" });
  await click("Import prüfen");
  await page.getByText("Unprivilegiert", { exact: true }).waitFor();
  await page.getByText(/Primäre GPU/).waitFor();
  await page.getByText("Vorhandenen Gast zuordnen").click();
  await page.getByLabel("Gefundener Gast").selectOption("qemu/105");
  assert(await button("Übernehmen").isDisabled());
  await page.getByLabel("Manuellen Eintrag behalten").selectOption(manualId);
  await click("Zuordnung prüfen");
  await page.locator("[data-adoption]").filter({ hasText: manualName }).waitFor();
  await click("Übernehmen");
  await page.getByText("Abgleich abgeschlossen.", { exact: true }).waitFor();
  await click("Inventar");
  await page.locator('[data-item="' + manualId + '"]').click();
  await page.getByText("Keep these notes", { exact: true }).waitFor();
  assert.equal(await page.locator(".runtime b").innerText(), "Aus");
  await click("Feldänderungen anzeigen");
  await page.screenshot({ path: "test-runtime/stopped-vm-de.png", animations: "disabled", fullPage: true });
  await page.getByText(/Nicht geprüft. Das Ziel muss freigegeben werden/).waitFor();
  await click("English");
  await page.getByText(/Not checked. Destination approval required/).waitFor();
  await click("Deutsch");
  await page
    .getByText(/qemu\/105/)
    .first()
    .waitFor();
  await click("Inventar");
  await click("Suche");
  await page.locator(".search input").first().fill("192.0.2.201");
  await page
    .locator("button.itemrow")
    .filter({ hasText: new RegExp("^" + pve.guest) })
    .click();
  await page.locator('[data-field="nesting"] dd').filter({ hasText: "Ja" }).waitFor();
  await page.locator("[data-port]").first().waitFor();
  const interfaces = await page.locator("[data-interfaces]").innerText();
  assert(interfaces.includes("DHCP") && interfaces.includes("192.0.2.31/24"), interfaces);
  assert.equal(await page.locator("[data-port]").count(), 2);
  assert.equal(await page.locator('[data-field="cpu"] dd').innerText(), "2 vCPU");
  assert.equal(await page.locator('[data-field="memory"] dd').innerText(), "1 GiB");
  assert.equal(await page.locator('[data-field="disk"]').count(), 0);
  await page.getByRole("button", { name: /Leere Felder anzeigen/ }).click();
  assert.equal(await page.locator('[data-field="disk"]').count(), 1);
  await page.getByRole("button", { name: /Leere Felder ausblenden/ }).click();
  await page.locator("aside .chain").first().waitFor();
  assert(interfaces.includes("02:00:00:00:00:11"));
  await click("Feldänderungen anzeigen");
  assert.match(await page.locator("[data-source-details]").innerText(), /CPU/);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: "test-runtime/inventory-sync-de.png" });
  assert.equal(await page.getByText(/192\.0\.2\.201\/24/).count(), 1);
  const text = await page.locator("body").innerText();
  for (const word of [
    "Lab source",
    "lxc/101",
    "192.0.2.31/24",
    "Ungetaggt 17",
    "/dev/dri/renderD128",
    "192.0.2.201/24",
    "Nesting",
  ])
    assert(text.includes(word), word);
  for (const word of ["9.1.1", "Proxmox VE", "pve_cpu", "pve_ram"]) assert(!text.includes(word), word);
  await click("English");
  await page.getByText("Reported IP addresses", { exact: true }).waitFor();
  await page.setViewportSize({ width: 320, height: 780 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), 0);
  await page.setViewportSize({ width: 1440, height: 950 });
  await click("Deutsch");
  await button("Bearbeiten").first().click();
  const dialog = page.getByRole("dialog");
  await click("Ausführung");
  await dialog.getByRole("button", { name: "Details" }).click();
  assert(await dialog.getByLabel("Ausführungstyp").isDisabled());
  const cpu = dialog.locator('[data-field="cpu"] input');
  assert.equal(await cpu.inputValue(), "2 vCPU");
  assert((await cpu.isDisabled()) && (await dialog.locator('[data-field="nesting"] select').isDisabled()));
  assert(await dialog.locator('[data-field="disk"] input').isEnabled());
  await dialog.getByLabel("Technologie").fill("Custom Linux");
  await dialog.getByLabel("Produkt", { exact: true }).fill("Manual product");
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await dialog.waitFor({ state: "detached" });
  await page.getByText(/Manual product · Custom Linux/).waitFor();
  await click("Datenquellen");
  const sourcePanel = page.locator("section").filter({ has: page.getByRole("heading", { name }) });
  await sourcePanel.getByRole("button", { name: "Deaktivieren" }).click();
  await page.getByText(/Inaktiv. Zum Fortsetzen/).waitFor();
  await click("Inventar");
  await page
    .locator("button.itemrow")
    .filter({ hasText: new RegExp("^" + pve.guest) })
    .click();
  await button("Bearbeiten").first().click();
  await dialog.getByRole("button", { name: "Details" }).click();
  assert(await cpu.isEnabled());
  assert.equal(await cpu.inputValue(), "2 vCPU");
  await cpu.fill("6 vCPU");
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await dialog.waitFor({ state: "detached" });
  await page.locator('[data-field="cpu"] dd').filter({ hasText: "6 vCPU" }).waitFor();
  await click("Datenquellen");
  await sourcePanel.getByRole("button", { name: "Quelle trennen" }).click();
  await page.getByRole("heading", { name }).waitFor({ state: "detached" });
  await click("Lokaler Tresor");
  const item = page.locator(".minor").filter({ hasText: name }).last();
  await item.getByRole("button", { name: "Löschen" }).click();
  await item.waitFor({ state: "detached" });
  assert.deepEqual(errors, []);
  console.log(
    "OK local TLS, personal safe, field selection, preview, real sync, address search, typed edits, EN/DE, 320px, disconnect",
  );
} finally {
  await browser.close();
}
