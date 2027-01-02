import { chromium } from "playwright-core";
import { readFileSync, existsSync, writeFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import assert from "node:assert/strict";
assert(existsSync("test-runtime/suite/running") && !existsSync("test-runtime/suite/done"));
const url = "http://127.0.0.1:39764/",
  id = readFileSync("test-runtime/ui-id", "utf8");
const browser = await chromium.launch({
  channel: "chrome",
  headless: true,
  args: ["--disable-background-networking"],
});
const result = {};
try {
  const page = await browser.newPage({ colorScheme: "light", viewport: { width: 1360, height: 910 } });
  page.setDefaultTimeout(4500);
  const btn = (name) => page.getByRole("button", { name, exact: true });
  const request = async (op, data, auth = "") => {
    const r = await page.request.post(url + "api/" + op, {
      data,
      headers: { Authorization: "Bearer " + auth },
    });
    assert.equal(r.status(), 200, op);
    return await r.json();
  };
  const login = async (name, password) => {
    await page.goto(url);
    await page.locator("form").waitFor();
    if (await btn("Deutsch").count()) await btn("Deutsch").click();
    await page.getByLabel("Benutzername").fill(name);
    await page.getByLabel("Passwort", { exact: true }).fill(password);
    await btn("Anmelden").click();
    await page.locator(".head-search input").waitFor();
  };
  const adminInfo = { name: "Admin", password: "Example-only-admin-123" };
  const admin = (await request("login", adminInfo)).session;
  await login(adminInfo.name, adminInfo.password);
  await page.locator(".head-search input").focus();
  const value = page.locator("main .search input");
  const item = page.locator('[data-item="' + id + '"]');
  await value.fill("QA-Alphastelle");
  await item.waitFor();
  await value.fill("QAAlphastelle");
  await item.waitFor();
  result.web_search = await item.count();
  await value.fill("QA-Alphastelle");
  const prev = await request("inspect", { id, sections: ["data"] }, admin);
  await request(
    "save_object",
    { data: { ...prev.data, name: "QA-Gerät-Neu" }, rev: prev.rev, key: randomUUID() },
    admin,
  );
  await item.click();
  // The search page already has an h1. Wait for the detail view after the
  // asynchronous snapshot refresh, then check its title independently.
  await btn("Bearbeiten").waitFor();
  result.web_name_after_external_edit = await page.locator("main h1").innerText();
  await btn("Bearbeiten").click();
  await page.getByLabel("Name oder Titel").fill("Mein Entwurf");
  const active = await request("inspect", { id, sections: ["data"] }, admin);
  await request("save_object", { id, rev: active.rev, fields: { version: "2.4" }, key: randomUUID() }, admin);
  await btn("Speichern").click();
  await page.getByText(/Gespeicherte Fassung/).waitFor();
  result.draft_after_conflict = (await page.getByLabel("Name oder Titel").inputValue()) === "Mein Entwurf";
  await page.reload();
  await page.locator("nav").getByRole("button", { name: "Inventar", exact: true }).waitFor();
  await item.click();
  await page.getByRole("heading", { name: "QA-Gerät-Neu", exact: true }).waitFor();
  result.web_name_after_reload = await page.locator("main h1").innerText();
  await btn("Abmelden").click();
  const user = {
    name: "Beobachter-" + randomUUID().slice(0, 6),
    password: "Test-synthetic-12345",
    kind: "human",
    role: "scoped",
    active: true,
    grants: [{ target: id, level: "read", tree: false }],
  };
  const created = await request("account", user, admin);
  await login(user.name, user.password);
  await item.waitFor();
  const who = (await request("login", { name: user.name, password: user.password })).session;
  await request("account", { ...user, ...created, password: "", grants: [] }, admin);
  result.fresh_api_after_revoke = Object.keys((await request("snapshot", {}, who)).items).length;
  await page.locator(".head-search input").focus();
  await value.fill("QA-Gerät-Neu");
  await item.waitFor({ state: "detached" });
  result.web_after_revoke = await item.count();
  await page.reload();
  await page.locator(".head-search input").waitFor();
  result.web_after_reload = await item.count();
  await btn("English").click();
  await btn("Dark mode").click();
  await page.reload();
  await btn("Deutsch").waitFor();
  result.theme = await page.locator("html").getAttribute("data-theme");
  result.lang = await page.locator("html").getAttribute("lang");
  result.widths = {};
  for (const width of [320, 390, 768, 1024, 1440, 2560]) {
    await page.setViewportSize({ width, height: 840 });
    result.widths[width] = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  }
  assert.equal(result.web_search, 1);
  assert.equal(result.web_name_after_external_edit, "QA-Gerät-Neu");
  assert.equal(result.draft_after_conflict, true);
  assert.equal(result.web_name_after_reload, "QA-Gerät-Neu");
  assert.equal(result.lang, "en");
  assert.equal(result.theme, "dark");
  assert(Object.values(result.widths).every((px) => px === 0));
  assert.equal(result.web_after_revoke, 0);
  assert.equal(result.fresh_api_after_revoke, 0);
  console.log(JSON.stringify(result));
  writeFileSync("test-runtime/qa-web.json", JSON.stringify(result, null, 2));
} finally {
  await browser.close();
}
