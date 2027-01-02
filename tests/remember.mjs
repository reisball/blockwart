import { chromium, request } from "playwright-core";
import assert from "node:assert/strict";
import { existsSync, mkdtempSync } from "node:fs";
import { resolve } from "node:path";

const root = "test-runtime/suite";
assert(existsSync(root + "/running") && !existsSync(root + "/done"));
const url = "http://127.0.0.1:39764/";
const profile = mkdtempSync(resolve(root, "profile-"));
const password = "Example-only-admin-123";
const client = await request.newContext();
let context, page;
async function start() {
  context = await chromium.launchPersistentContext(profile, {
    channel: "chrome",
    args: ["--disable-background-networking"],
    viewport: { width: 320, height: 800 },
  });
  context.setDefaultTimeout(7000);
  page = context.pages()[0] || (await context.newPage());
  await page.goto(url);
}
const box = () => page.getByRole("checkbox", { name: "Keep me signed in" });
const button = (name) => page.getByRole("button", { name, exact: true });
const heading = (name, tab = page) => tab.getByRole("heading", { name, exact: true }).first().waitFor();
async function login() {
  await page.getByLabel("Username").fill("Admin");
  await page.getByLabel("Password", { exact: true }).fill(password);
  await button("Sign in").click();
  await heading("Inventory");
}
try {
  await start();
  await heading("Sign in");
  assert(!(await box().isChecked()));
  await login();
  assert.equal((await context.cookies()).length, 0);
  await page.reload();
  await heading("Inventory");
  await context.close();

  await start();
  await heading("Sign in");
  await box().check();
  await button("Deutsch").click();
  assert(await page.getByLabel("Angemeldet bleiben").isChecked());
  await page.getByText(/Bis zu 30 Tage/).waitFor();
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: "test-runtime/remember-de.png" });
  await button("English").click();
  await login();
  const [cookie] = await context.cookies(url + "api/snapshot");
  assert(cookie.httpOnly && cookie.sameSite === "Strict" && cookie.path === "/api/");
  assert(Math.abs(cookie.expires - Date.now() / 1000 - 30 * 86400) < 60);
  assert.equal((await context.cookies(url + "mcp")).length, 0);
  const stores = await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]));
  assert(!stores.includes(password) && !stores.includes(cookie.value) && !stores.includes("bwSession"));
  const authorization = await page.evaluate(() => localStorage.bwRemembered);
  assert(!cookie.name.includes(authorization.split(" ")[1]));
  const headers = { origin: new URL(url).origin, authorization, cookie: cookie.name + "=" + cookie.value };
  const status = async (h) => (await client.post(url + "api/snapshot", { headers: h, data: {} })).status();
  assert.equal(await status(headers), 200);
  assert.equal(await status({ ...headers, authorization: "" }), 401);
  assert.equal(await status({ ...headers, cookie: "" }), 401);
  assert.equal(await status({ ...headers, origin: "http://127.0.0.1:39760" }), 403);
  await context.close();

  await start();
  await heading("Inventory");
  const second = await context.newPage();
  await second.goto(url);
  await heading("Inventory", second);
  await page.setViewportSize({ width: 1360, height: 890 });
  await button("Logout").click();
  await heading("Sign in");
  await heading("Sign in", second);
  assert.equal((await context.cookies()).length, 0);
  assert.equal(await status(headers), 401);
  assert(!(await box().isChecked()));
  await context.close();

  await start();
  await heading("Sign in");
  assert(!(await box().isChecked()));
  console.log(
    "OK opt-in, real Chrome restarts, narrow DE login, cookie binding, two-tab sign-out and revoked session",
  );
} finally {
  await context?.close();
  await client.dispose();
}
