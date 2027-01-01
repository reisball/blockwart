// Exercise first-run UI and the password API against a disposable, loopback-only server.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright-core";

const dir = mkdtempSync(join(tmpdir(), "blockwart-setup-"));
const port = "39765";
const base = "http://127.0.0.1:" + port + "/";
const server = spawn("./bin/blockwart-mcp", [], {
  env: { BW_DIR: dir, BW_PORT: port },
  stdio: ["ignore", "pipe", "inherit"],
});
const exited = once(server, "exit");
let browser;

async function post(op, args, session = "", status = 200) {
  const headers = { "Content-Type": "application/json" };
  if (session) headers.Authorization = "Bearer " + session;
  const response = await fetch(base + "api/" + op, { method: "POST", headers, body: JSON.stringify(args) });
  assert.equal(response.status, status, op);
  return response.json();
}

try {
  const [line] = await Promise.race([
    once(server.stdout, "data"),
    exited.then(() => {
      throw Error("Server failed to start");
    }),
  ]);
  assert.equal(line.toString().trim(), "Blockwart " + base);
  const keyFile = join(dir, "setup.key");
  const setup = readFileSync(keyFile, "utf8").trim();
  const name = "Fixture";
  const password = "test-ü08";
  const short = password.slice(0, -1); // Seven characters but eight UTF-8 bytes.
  assert.equal((await post("login", { setup, name, password: short }, "", 400)).error, "password");
  const { setup: pending } = await post("status", {});
  assert(pending && existsSync(keyFile));

  browser = await chromium.launch({ channel: "chrome", args: ["--disable-background-networking"] });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, colorScheme: "light" });
  page.setDefaultTimeout(6000);
  const web = "http://localhost:" + port + "/";
  await page.goto(web);
  await page.locator("#hint").filter({ hasText: "/var/lib/blockwart/setup.key" }).waitFor();
  await page.getByText("Only on this computer", { exact: true }).waitFor();
  const key = page.getByLabel("Setup key", { exact: true });
  assert.equal(await key.getAttribute("type"), "text");
  assert.equal(await key.inputValue(), "");
  await key.fill("invalid-fixture-key");
  await page.getByLabel("Username").fill(name);
  const fields = page.locator('input[autocomplete="new-password"]');
  assert.equal(await fields.count(), 2);
  for (const field of await fields.all()) {
    assert.equal(await field.getAttribute("type"), "password");
    await field.fill("test-07");
    assert(await field.evaluate((input) => input.validity.tooShort));
    await field.fill(password);
    assert(await field.evaluate((input) => input.validity.valid));
  }
  await page.getByText("Use at least 8 characters.", { exact: false }).waitFor();
  const button = (name) => page.getByRole("button", { name, exact: true }).click();
  await button("Deutsch");
  await page.locator("#hint").filter({ hasText: "Auf dem Server" }).waitFor();
  await page.setViewportSize({ width: 320, height: 760 });
  await button("Dunkler Modus");
  await page.getByText("Mindestens 8 Zeichen.", { exact: false }).waitFor();
  const submit = async () => {
    const response = page.waitForResponse(web + "api/login");
    await button("Administrator anlegen");
    return response;
  };
  assert.equal((await submit()).status(), 403);
  const visibleKey = page.getByLabel("Einrichtungsschlüssel", { exact: true });
  await visibleKey.fill(setup);
  assert.equal((await submit()).status(), 200);
  await visibleKey.waitFor({ state: "detached" });
  assert(!existsSync(keyFile));

  const admin = (await post("login", { name, password })).session;
  const human = { kind: "human", role: "reader", name: "Reader" };
  assert.equal((await post("account", { ...human, password: short }, admin, 400)).error, "password");
  await post("account", { ...human, password }, admin);
  const user = (await post("login", { name: human.name, password })).session;
  assert.equal((await post("password", { current: password, password: short }, user, 400)).error, "password");
  await post("password", { current: password, password: "test-008" }, user);
  await post("login", { name: human.name, password: "test-008" });
  const safe = { mode: "initialize", passphrase: "x".repeat(15) };
  assert.equal((await post("safe", safe, admin, 400)).error, "passphrase");
  await post("safe", { ...safe, passphrase: "x".repeat(16) }, admin);
  console.log("OK setup key, masked passwords, setup and account boundaries (7/8), safe (15/16)");
} finally {
  if (browser) await browser.close();
  if (server.exitCode === null) server.kill();
  await exited;
  rmSync(dir, { recursive: true, force: true });
}
