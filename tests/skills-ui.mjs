import { chromium } from "playwright-core";
import { existsSync } from "node:fs";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
assert(existsSync("test-runtime/suite/running") && !existsSync("test-runtime/suite/done"));
const browser = await chromium.launch({ channel: "chrome", args: ["--disable-background-networking"] });
const page = await browser.newPage({ viewport: { width: 1360, height: 890 } });
page.setDefaultTimeout(5000);
const btn = (name, root = page) => root.getByRole("button", { name, exact: true });
const modal = page.getByRole("dialog"),
  title = modal.getByLabel("Name or title");
const click = (name) => btn(name, modal).click();
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
const suffix = randomUUID().slice(0, 6);
try {
  await page.goto("http://127.0.0.1:39764/");
  await page.getByLabel("Username").fill("Admin");
  await page.getByLabel("Password", { exact: true }).fill("Example-only-admin-123");
  await btn("Sign in").click();
  assert.equal(await btn("Documentation").count(), 0);
  await btn("New item").click();
  await title.fill("Terminal-" + suffix);
  await click("Endpoints");
  await click("Address");
  await modal.getByLabel("Protocol").selectOption("ssh");
  assert.equal(await modal.getByLabel("URL").inputValue(), "ssh://");
  await modal.getByLabel("URL").fill("");
  await click("Endpoints");
  await click("Save");
  await modal.getByLabel("URL").waitFor();
  await modal.getByLabel("URL").fill("ssh://terminal.example");
  await modal.getByLabel("Scope").selectOption("internal");
  await modal.getByLabel("Access type").fill("SSH");
  await click("Basic information");
  await click("Basic information");
  assert.equal(await title.inputValue(), "Terminal-" + suffix);
  await click("Save");
  await page.getByText("Port 22", { exact: true }).waitFor();
  await btn("Endpoints").click();
  await btn("Internal").click();
  await page.getByLabel("Protocol").selectOption("ssh");
  await page.getByLabel("Port", { exact: true }).fill("22");
  await page
    .locator("button.itemrow")
    .filter({ hasText: "Terminal-" + suffix })
    .waitFor();
  await btn("Public").click();
  assert.equal(
    await page
      .locator("button.itemrow")
      .filter({ hasText: "Terminal-" + suffix })
      .count(),
    0,
  );
  await btn("Runbooks").click();
  await page.getByRole("heading", { name: "Runbooks" }).waitFor();
  await btn("New item").click();
  await title.fill("Test skill " + suffix);
  await modal.locator('[data-field="summary"] textarea').fill("When testing a change");
  await modal.locator('[data-field="steps"] textarea').fill("Check the fixture");
  await modal.getByLabel("Attach object").selectOption("nas");
  await click("Save");
  await page.locator(".skill-preview").filter({ hasText: "Check the fixture" }).waitFor();
  assert.match(await page.locator(".skill-preview").innerText(), /Blockwart ID .*nas/);
  await page
    .locator("[data-reports] input[type=file]")
    .setInputFiles({ name: "config.j2", mimeType: "text/plain", buffer: Buffer.from("{{ service }}") });
  await page.locator(".skill-preview").filter({ hasText: "assets/config.j2" }).waitFor();
  const download = page.waitForEvent("download");
  await btn("Download skill").click();
  assert.equal((await download).suggestedFilename(), "SKILL.md");
  await btn("Deutsch").click();
  await page.setViewportSize({ width: 320, height: 780 });
  await btn("Datei anhängen").waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), 0);
  await page.setViewportSize({ width: 1360, height: 890 });
  await page.screenshot({ path: "test-runtime/skill-de.png" });
  await btn("Bearbeiten").first().click();
  await modal.locator('[data-field="steps"] textarea').fill("Changed instructions");
  assert.equal(await modal.getByText("config.j2").count(), 0);
  await click("Speichern");
  await page.locator(".skill-preview").filter({ hasText: "Changed instructions" }).waitFor();
  assert.deepEqual(errors, []);
  console.log(
    "OK #816 SSH endpoint, port filter, scope, invalid input reveal and retained drafts, #823 assigned skill, immutable attachment and download",
  );
} finally {
  await browser.close();
}
