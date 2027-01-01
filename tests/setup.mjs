import { readFileSync } from "node:fs";
import { chromium } from "playwright-core";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
const browser = await chromium.launch({
  channel: "chrome",
  headless: true,
  args: ["--disable-background-networking"],
});
const page = await browser.newPage({ colorScheme: "light", viewport: { width: 1440, height: 950 } });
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
  const copy = process.env.BW_TEST_COPY || "Setup Probe 2";
  if (!/^Setup Probe [0-9]+$/.test(copy)) throw Error("synthetic folder required");
  const port = readFileSync("test-runtime/" + copy + "/Port.txt", "ascii");
  assert(/^(397(47|5[1-9])|39871)$/.test(port));
  const addr = "http://127.0.0.1:" + port + "/";
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"], { origin: addr });
  const response = await page.goto(addr + "?agent=setup");
  const guide = await response.text();
  assert(
    guide.includes("Install.ps1") && guide.includes("weitere Agenten") && guide.includes("openclaw_setup.py"),
  );
  await page.getByRole("heading", { name: "Set up with an agent" }).waitFor();
  await click("Deutsch");
  await page.getByRole("heading", { name: "Einrichtung mit Agent" }).waitFor();
  await page.locator("main").getByText("Zum Katalog", { exact: true }).click();
  await page.getByRole("heading", { name: "Willkommen bei Blockwart" }).waitFor();
  await click("English");
  await page.getByRole("heading", { name: "Welcome to Blockwart" }).waitFor();
  await click("Dark mode");
  await page.locator('html[data-theme="dark"]').waitFor();
  await page.screenshot({ path: "test-runtime/setup-dark-en.png" });
  await click("Light mode");
  await click("Deutsch");
  await page.screenshot({ path: "test-runtime/setup.png" });
  await page.setViewportSize({ width: 390, height: 844 });
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: "test-runtime/setup-mobile.png", fullPage: true });
  await page
    .getByLabel("Einrichtungsschlüssel", { exact: true })
    .fill(readFileSync("test-runtime/" + copy + "/runtime/setup.key", "utf8"));
  await page.getByLabel("Benutzername").fill("TestAdmin");
  await page.getByLabel("Passwort", { exact: true }).fill("Wizard-test-only-" + suffix);
  await page.getByLabel("Passwort wiederholen").fill("Mismatch-test-only");
  await click("Administrator anlegen");
  await page.getByRole("alert").waitFor();
  await page.getByLabel("Passwort wiederholen").fill("Wizard-test-only-" + suffix);
  await click("Administrator anlegen");
  await page.getByRole("heading", { name: "Einen Agenten verbinden" }).waitFor();
  await page.setViewportSize({ width: 1240, height: 900 });
  await page.locator("main").getByText("Vorhandene OpenClaw-Agenten prüfen", { exact: true }).click();
  const report = page.getByLabel("Abgleich aus OpenClaw");
  await report.fill("invalid");
  await click("Agenten abgleichen");
  await page
    .locator("main")
    .getByText(/Nur die JSON-Ausgabe von/)
    .waitFor();
  await report.fill(
    JSON.stringify({
      format: "blockwart-openclaw-1",
      agents: [
        { id: "nova", status: "missing" },
        { id: "luna", status: "missing" },
        { id: "peer", status: "registered" },
        { id: "other", status: "disabled" },
      ],
    }),
  );
  await click("Agenten abgleichen");
  await page.locator("main").getByText("In OpenClaw eingetragen").waitFor();
  await page.locator("main").getByText("In OpenClaw deaktiviert").waitFor();
  await click("Zugang anlegen · nova");
  assert.equal(await page.getByLabel("Name des Agenten").inputValue(), "nova");
  await page.locator("select").selectOption("admin");
  assert(await button("Agentenzugang erstellen").isDisabled());
  await page.locator("select").selectOption("reader");
  await page.screenshot({ path: "test-runtime/setup-agent.png" });
  await click("Agentenzugang erstellen");
  await page.getByRole("heading", { name: "Dein Katalog ist bereit" }).waitFor();
  const token = await page.getByLabel("Agententoken", { exact: true }).inputValue();
  assert(token.startsWith("bw_"));
  assert(await button("Zum Inventar").isDisabled());
  await click("Token testen");
  await page
    .locator("main")
    .getByText(/4 MCP-Werkzeuge/)
    .waitFor();
  await page
    .locator("main")
    .getByText(/Seit dem Start noch kein/)
    .waitFor();
  await page.setViewportSize({ width: 390, height: 844 });
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({
    path: "test-runtime/mcp-mobile.png",
    fullPage: true,
    mask: [page.getByLabel("Agententoken", { exact: true })],
  });
  await click("Andere");
  await click("URL kopieren");
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), addr + "mcp");
  await click("OpenClaw");
  await page
    .locator("main")
    .getByText(/Gateway auf einem/)
    .click();
  const target = page.getByLabel("Private HTTPS-Adresse");
  await target.fill("http://insecure.example/mcp");
  assert.equal(await button("Auftrag für OpenClaw kopieren").count(), 0);
  await target.fill("https://lab.example/mcp");
  await click("Auftrag für OpenClaw kopieren");
  const skill = await page.request.get(addr + "SKILL.md");
  assert.equal(await skill.text(), readFileSync("skills/blockwart/SKILL.md", "utf8"));
  const task = await page.evaluate(() => navigator.clipboard.readText());
  assert(
    task.includes("--agent nova --url https://lab.example/mcp") &&
      task.includes("BLOCKWART_BW_NOVA_TOKEN") &&
      task.includes("weiteren Agenten") &&
      !task.includes(token),
  );
  assert(task.includes("skills/blockwart/SKILL.md") && task.includes("blockwart_memory.py"));
  await page.getByLabel("Private Schnellreferenz").selectOption("off");
  await click("Auftrag für OpenClaw kopieren");
  assert(!(await page.evaluate(() => navigator.clipboard.readText())).includes("blockwart_memory.py"));
  await page.locator("main summary").filter({ hasText: "Selbst einrichten" }).click();
  await click("MCP-Konfiguration kopieren");
  const config = JSON.parse(await page.evaluate(() => navigator.clipboard.readText()));
  assert.equal(config.mcp.servers.bw_nova.headers.Authorization, "Bearer $" + "{BLOCKWART_BW_NOVA_TOKEN}");
  assert(await button("Weiteren Agenten anlegen").isDisabled());
  const list = await page.request.post(addr + "mcp", {
    headers: { Authorization: "Bearer " + token, Accept: "application/json, text/event-stream" },
    data: { jsonrpc: "2.0", method: "tools/list", id: 9 },
  });
  assert.equal(list.status(), 200);
  await click("Clientstatus prüfen");
  await page
    .locator("main")
    .getByText(/Letzter HTTP-MCP-Abruf/)
    .waitFor();
  assert(!JSON.stringify(await page.evaluate(() => [sessionStorage, localStorage])).includes(token));
  await page.locator("main").getByText("Ich habe den Token gesichert.").click();
  await click("Weiteren Agenten anlegen");
  assert.equal(await page.getByLabel("Name des Agenten").inputValue(), "");
  await click("Zugang anlegen · luna");
  await page.locator("select").selectOption("editor");
  await click("Agentenzugang erstellen");
  await page.locator("main").getByText("BLOCKWART_BW_LUNA_TOKEN", { exact: true }).waitFor();
  assert((await page.getByLabel("Agententoken", { exact: true }).inputValue()) !== token);
  await click("Token testen");
  await page
    .locator("main")
    .getByText(/8 MCP-Werkzeuge/)
    .waitFor();
  await page.locator("main").getByText("Ich habe den Token gesichert.").click();
  await page.setViewportSize({ width: 1240, height: 950 });
  await page.screenshot({
    path: "test-runtime/mcp-connect.png",
    fullPage: true,
    mask: [page.getByLabel("Agententoken", { exact: true })],
  });
  await click("Zum Inventar");
  await click("Verwaltung");
  await click("Einstellungen");
  await click("Einrichtung öffnen");
  await click("Überspringen");
  await click("Beispiele ansehen");
  await button("Beispiel prüfen").waitFor();
  await page.reload();
  await click("Verwaltung");
  await button("Benutzer & Agenten").waitFor();
  await click("Benutzer & Agenten");
  await page.locator("main").getByText("nova", { exact: true }).waitFor();
  assert.equal(await page.locator("main").getByText("luna", { exact: true }).count(), 1);
  assert.equal(await page.locator("main").getByText("peer", { exact: true }).count(), 0);
  await page.locator("main").getByText("nova", { exact: true }).click();
  await click("MCP einrichten");
  await page
    .locator("main")
    .getByText(/Letzter HTTP-MCP-Abruf/)
    .waitFor();
  assert(!(await page.locator("body").innerText()).includes(token));
  assert.deepEqual(errors, []);
  console.log(
    "OK guide, mobile, first admin, discovery, reader + editor, client status, safe handoff, remote validation, settings, skip and existing account",
  );
} finally {
  await browser.close();
}
