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
  const adminButton = page.locator(".admin-toggle");
  const adminAnimation = async () => {
    const pos = async () => (await adminButton.boundingBox()).y;
    const end = async () =>
      page.locator("#admin-menu").evaluate(async (el) => {
        el.getBoundingClientRect();
        await Promise.all(el.getAnimations().map((anim) => anim.finished));
      });
    const bottom = await pos();
    const profile = await page.locator("nav .profile").boundingBox();
    assert(profile.y - bottom < 82);
    await adminButton.click();
    await end();
    assert((await pos()) < bottom - 80);
    assert.equal((await page.locator("nav .profile").boundingBox()).y, profile.y);
    await adminButton.click();
    await end();
    assert(Math.abs((await pos()) - bottom) < 1);
  };
  await adminAnimation();
  await click("Nur Symbole");
  await page.setViewportSize({ width: 1024, height: 530 });
  await adminAnimation();
  await click("Seitenleiste erweitern");
  await page.setViewportSize({ width: 1440, height: 950 });
  const sunday = "Sunday-" + suffix;
  const person = await page.request.post(base + "/api/account", {
    headers: { Authorization: "Bearer " + (await page.evaluate(() => sessionStorage.bwSession)) },
    data: { name: sunday, kind: "agent", role: "scoped" },
  });
  assert.equal(person.status(), 200);
  const contact = (await person.json()).id;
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
  const deployed = await page.request.post(base + "/api/save_object", {
    headers: { Authorization: "Bearer " + (await page.evaluate(() => sessionStorage.bwSession)) },
    data: {
      key: randomUUID(),
      data: {
        kind: "service",
        name: "Inventory service " + suffix,
        fields: { version: "4.3", summary: "Local search" },
      },
    },
  });
  assert.equal(deployed.status(), 200);
  const deployment = (await deployed.json()).id;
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
  await page.getByText(/Noch kein erfolgreicher Abgleich/).waitFor();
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
  await page.locator(".head-search input").waitFor();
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
  assert.equal(await page.locator('[data-field="cpu"] dd').innerText(), "2");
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
  await dialog.locator("[data-assign]").selectOption(contact);
  await click("Ausführung");
  await dialog.getByRole("button", { name: "Systeminformationen" }).click();
  assert(await dialog.getByLabel("Ausführungstyp").isDisabled());
  const cpu = dialog.locator('[data-resource="cpu"] input');
  assert.equal(await cpu.inputValue(), "2");
  assert((await cpu.isDisabled()) && (await dialog.locator('[data-field="nesting"] select').isDisabled()));
  assert(await dialog.locator('[data-resource="storage"] input').isEnabled());
  assert(await dialog.locator('[data-field="os"] input').isDisabled());
  await dialog.locator('[data-field="os_version"] input').fill("13");
  await dialog.getByLabel("Technologie").fill("Custom Linux");
  await dialog.getByLabel("Produkt", { exact: true }).fill("Manual product");
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await dialog.waitFor({ state: "detached" });
  await page.getByText(/Manual product · Custom Linux/).waitFor();
  const osValue = page.locator('[data-field="os"] dd');
  assert.equal(await osValue.innerText(), "Debian");
  assert.equal(await page.locator('[data-field="os_version"] dd').innerText(), "13");
  await osValue.dblclick();
  await dialog.locator('[data-field="os"] input').fill("Custom Linux");
  assert(await cpu.isDisabled());
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await dialog.waitFor({ state: "detached" });
  await page.locator("[data-source-details]").getByText("Manuell überschrieben").waitFor();
  assert.equal(await osValue.innerText(), "Custom Linux");
  await click("Dienst verknüpfen");
  await page.locator("[data-services] select").selectOption(deployment);
  await page.locator("[data-services]").getByRole("button", { name: "Link speichern" }).click();
  const linked = page.locator('[data-service="' + deployment + '"]');
  await linked.waitFor();
  assert.match(await linked.innerText(), /4\.3/);
  assert.match(await linked.innerText(), /Local search/);
  assert.match(await linked.locator("[data-responsible]").innerText(), /Sunday-.+Geerbt/);
  assert.match(await page.locator(".title [data-responsible]").innerText(), /Sunday-.+Agent/);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page
    .locator("main.app")
    .evaluate(async (el) => Promise.all(el.getAnimations().map((anim) => anim.finished)));
  assert(
    (await page.locator("main.app").boundingBox()).x >= (await page.locator("nav").boundingBox()).width - 1,
  );
  await page.screenshot({ path: "test-runtime/lxc-edit-de.png", fullPage: true, animations: "disabled" });
  await click("Verwaltung");
  await page.screenshot({ path: "test-runtime/admin-collapsed-de.png", animations: "disabled" });
  await click("Verwaltung");
  await button("Bearbeiten").first().click();
  await click("Feldabgleich");
  await dialog.locator('[data-sync-control="fields.os"]').click();
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await dialog.waitFor({ state: "detached" });
  await page.locator("[data-source-details]").getByText("Wartet auf nächsten Abgleich").waitFor();
  await click("Datenquellen");
  const sourcePanel = page.locator("section").filter({ has: page.getByRole("heading", { name }) });
  // Replay schedule projections only. The controlled-clock test checks the
  // scheduler, provider request counts and API/MCP equality independently.
  const status = sourcePanel.locator("[data-schedule]");
  const actual = await (
    await page.request.post(base + "/api/source", {
      data: { mode: "list" },
      headers: { Authorization: "Bearer " + (await page.evaluate(() => sessionStorage.bwSession)) },
    })
  ).json();
  const saved = actual.sources.find((source) => source.name === name);
  assert(saved.success && !saved.schedule.enabled);
  const due = 1800000000;
  let sample = {
    ...saved,
    seconds: 900,
    success: new Date((due - 900) * 1000).toISOString(),
    schedule: { enabled: true, blocked_reason: "safe_locked", due_at: due, due: false, overdue: false },
  };
  const path = "**/api/source";
  const replay = async (route) => {
    if (route.request().postDataJSON().mode !== "list") return route.continue();
    return route.fulfill({ json: { sources: [sample], safe_locked: !!sample.schedule.blocked_reason } });
  };
  await page.route(path, replay);
  // A foreground refresh preserves the operator's draft interval.
  const interval = sourcePanel.getByLabel("Abgleich in Sekunden");
  await interval.fill("1200");
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await status.getByText(/Geplant alle 15 min/).waitFor();
  await status.getByText(/Blockiert durch gesperrten Tresor/).waitFor();
  await status.getByText(/Nächster Lauf/).waitFor();
  assert.equal(await interval.inputValue(), "1200");
  assert.doesNotMatch(await status.innerText(), /Überfällig/);
  sample.schedule.due = sample.schedule.overdue = true;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await status.getByText(/Überfällig seit/).waitFor();
  await click("English");
  await status.getByText("Blocked by locked safe").waitFor();
  const format = (seconds) =>
    page.evaluate(
      (s) =>
        new Intl.DateTimeFormat("en", { dateStyle: "medium", timeStyle: "short" }).format(new Date(s * 1000)),
      seconds,
    );
  await status.getByText("Overdue since · " + (await format(due))).waitFor();
  await status.getByText("Last success · " + (await format(due - 900))).waitFor();
  sample.error = "source_http";
  sample.attempt = new Date(due * 1000).toISOString();
  await click("Refresh view");
  await sourcePanel.getByText(/The API rejected/).waitFor();
  assert.match(await status.innerText(), /Blocked by locked safe/);
  sample.schedule.blocked_reason = null;
  await click("Refresh view");
  await status.getByText("Blocked by locked safe").waitFor({ state: "detached" });
  await status.getByText(/Overdue since/).waitFor();
  sample.error = "";
  sample.schedule = { enabled: true, blocked_reason: null, due_at: due + 900, due: false, overdue: false };
  sample.success = sample.attempt;
  await click("Refresh view");
  await status.getByText("Next run · " + (await format(due + 900))).waitFor();
  await status.getByText("Last success · " + (await format(due))).waitFor();
  await page.unroute(path, replay);
  await click("Deutsch");
  await click("Ansicht aktualisieren");
  await status.getByText("Manuell").waitFor();
  await sourcePanel.getByRole("button", { name: "Deaktivieren" }).click();
  await page.getByText(/Inaktiv. Zum Fortsetzen/).waitFor();
  await click("Inventar");
  await page
    .locator("button.itemrow")
    .filter({ hasText: new RegExp("^" + pve.guest) })
    .click();
  await button("Bearbeiten").first().click();
  await dialog.getByRole("button", { name: "Systeminformationen" }).click();
  assert(await cpu.isEnabled());
  assert.equal(await cpu.inputValue(), "2");
  await cpu.fill("");
  await cpu.fill("6");
  assert.equal(await dialog.locator('[data-resource="cpu"] select').inputValue(), "vcpu");
  const memory = dialog.locator('[data-resource="memory"]');
  await memory.locator("select").selectOption("MiB");
  assert.equal(await memory.locator("input").inputValue(), "1024");
  await memory.locator("input").fill("1536");
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await dialog.waitFor({ state: "detached" });
  await page.locator('[data-field="cpu"] dd').filter({ hasText: "6" }).waitFor();
  await click("Inventar");
  await page.locator(".head-search input").waitFor();
  await page.locator(".search input").first().fill(sunday);
  await page.locator('[data-item="' + deployment + '"] [data-responsible]').waitFor();
  assert.match(await page.locator('[data-item="' + deployment + '"]').innerText(), /Geerbt/);
  await page.getByText("Abgleich pausiert", { exact: true }).first().waitFor();
  await page.screenshot({ path: "test-runtime/owner-search-de.png", animations: "disabled" });
  await page
    .locator("button.itemrow")
    .filter({ hasText: new RegExp("^" + pve.guest) })
    .click();
  assert.equal(await page.locator('[data-field="memory"] dd').innerText(), "1536 MiB");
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
