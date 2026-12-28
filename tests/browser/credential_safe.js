const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

const detail = "/objects/synthetic-safe";
const text = '\n  synthetic "quoted" \\path\nÜnicode 🦊 </code><b>plain text</b>  \n';
const errors = [];

async function login(browser, username, language) {
  const page = await browser.newPage({ baseURL: process.argv[2] });
  page.on("pageerror", error => errors.push(error.name));
  page.setDefaultTimeout(7500);
  await page.addInitScript(() => {
    window.copies = [];
    Object.defineProperty(navigator, "clipboard", {value: {
      async writeText(value) {
        if (window.deny) throw new Error("synthetic clipboard failure");
        window.copies.push(value);
      },
    }});
  });
  await page.goto("/auth?lang=" + language);
  await page.locator("[name=login]").fill(username);
  await page.locator("[name=password]").fill("synthetic-browser-password");
  await page.keyboard.press("Enter");
  await page.waitForURL("/");
  await page.goto(detail);
  assert.equal(await page.locator("html").getAttribute("lang"), language);
  return page;
}

async function submit(page, action) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith(detail + "/safe")),
    page.locator(`button[name=action][value=${action}]`).click(),
  ]);
  assert.equal(response.status(), 200);
  assert.match(response.headers()["cache-control"], /no-store/);
  const params = new URLSearchParams(response.request().postData());
  assert.equal(params.get("action"), action);
  assert.equal(params.has("fields_json"), action === "write");
  await page.waitForURL(detail + "/safe");
  if (action !== "read") {
    assert.equal(await page.locator("[data-safe-copy]").count(), 0);
    assert.ok(!(await page.content()).includes("synthetic-password"));
    assert.ok(!(await page.content()).includes("quoted"));
  }
}

async function run(browser) {
  const viewer = await login(browser, "viewer", "de");
  assert.equal(await viewer.locator(`form[action="${detail}/safe"]`).count(), 0);
  const writer = await login(browser, "writer", "de");
  const reader = await login(browser, "reader", "en");
  assert.equal(await writer.locator("button[value=read], button[value=history]").count(), 0);
  assert.equal(await reader.locator("[data-safe-editor], [data-safe-recovery]").count(), 0);
  const editor = writer.locator("[data-safe-editor]");
  const fill = (name, value) => editor.locator(`[data-safe-value="${name}"]`).fill(value);
  async function save(cas) {
    await editor.locator("[name=cas]").fill(String(cas));
    await submit(writer, "write");
    assert.equal(await writer.getByRole("status").textContent(), `Version ${cas + 1} gespeichert.`);
    await writer.goto(detail);
  }

  await editor.locator("select").selectOption("key");
  await fill("key", text);
  await fill("passphrase", "synthetic-passphrase");
  await editor.locator("select").selectOption("other");
  await editor.locator("textarea:visible").fill("different draft");
  await editor.locator("select").selectOption("key");
  await save(0);
  await submit(reader, "read");
  const key = reader.locator("[data-safe-field]").filter({hasText: "quoted"});
  assert.equal(await key.locator("code").textContent(), text);
  assert.equal(await key.locator("b").count(), 0);
  assert.deepEqual(await reader.evaluate(() => window.copies), []);
  await key.getByRole("button").click();
  assert.deepEqual(await reader.evaluate(() => window.copies), [text]);
  await reader.evaluate(() => { window.deny = true; });
  await key.getByRole("button").click();
  assert.match(await key.getByRole("status").textContent(), /manually/);
  await reader.goto(detail);

  // No input other than a valid current version: Enter must ask before
  // replacing every stored field. Never send the accidental write.
  const attempted = [];
  const prompts = [];
  const intercept = route => {
    attempted.push(route.request().method());
    return route.fulfill({ status: 204 });
  };
  await writer.route("**/safe", intercept);
  const cancel = async dialog => {
    prompts.push(dialog.message());
    await dialog.dismiss();
  };
  writer.on("dialog", cancel);
  const current = editor.locator("[name=cas]");
  await current.fill("1");
  await current.press("Enter");
  await writer.evaluate(() => new Promise(resolve => requestAnimationFrame(resolve)));
  writer.off("dialog", cancel);
  const cancelled = prompts.length === 1 && /leer/.test(prompts[0]) && !attempted.length;
  // Empty strings remain a valid *deliberate* choice.
  if (cancelled) {
    writer.once("dialog", dialog => dialog.accept());
    const posted = writer.waitForRequest(r => r.method() === "POST");
    await current.press("Enter");
    const payload = new URLSearchParams((await posted).postData());
    assert.deepEqual(JSON.parse(payload.get("fields_json")), {value: ""});
  }
  await writer.unroute("**/safe", intercept);
  await writer.goto(detail);
  await current.fill("1");
  for (let i = 0; i < 2; i++) {
    await editor.locator("[data-safe-add]").click();
    await editor.locator("[data-safe-name]:visible").last().fill("note");
  }
  const last = editor.locator("[data-safe-name]:visible").last();
  await editor.locator("[value=write]").click();
  assert.ok(await last.evaluate(el => el.validity.customError));
  await editor.locator("[data-safe-remove]:visible").first().click();
  const valid = await editor.evaluate(form => form.checkValidity());
  assert.deepEqual({cancelled, valid}, {cancelled: true, valid: true});
  await writer.goto(detail);

  await editor.locator("select").selectOption("login");
  await fill("username", "sample");
  await fill("password", "synthetic-password");
  await save(1);
  await editor.locator("select").selectOption("token");
  await fill("token", "synthetic-token");
  await save(2);
  await editor.locator("[data-safe-name]:visible").fill("example");
  await editor.locator("textarea:visible").fill("one\ntwo\n");
  await editor.locator("[data-safe-add]").click();
  const extra = editor.locator("[data-safe-name]:visible").last();
  await extra.fill("example");
  await editor.locator("[name=cas]").fill("3");
  await editor.locator("[value=write]").click();
  assert.ok(await extra.evaluate(el => el === document.activeElement));
  assert.match(await extra.evaluate(el => el.validationMessage), /eigenen Namen/);
  await extra.fill("__proto__");
  await editor.locator("textarea:visible").last().fill("custom");
  await save(3);

  await writer.locator("form").filter({has: writer.locator("button[value=delete]")})
    .locator("[name=cas]").fill("4");
  await submit(writer, "delete");
  await writer.goto(detail);
  await editor.locator("textarea:visible").fill("unsubmitted draft");
  const recovery = writer.locator("[data-safe-recovery]");
  await recovery.locator("[name=version]").fill("1");
  await recovery.locator("[name=cas]").fill("5");
  let confirmations = [];
  writer.on("dialog", async dialog => {
    confirmations.push(dialog.message());
    if (confirmations.length === 1) await dialog.dismiss();
    else await dialog.accept();
  });
  const posts = [];
  writer.on("request", r => { if (r.method() === "POST") posts.push(r.url()); });
  await recovery.locator("button").click();
  assert.match(confirmations[0], /Quellversion 1.*Version 6.*Version 5/);
  assert.deepEqual(posts, []);
  await submit(writer, "restore");
  assert.deepEqual(confirmations, [confirmations[0], confirmations[0]]);
  assert.equal(posts.length, 1);
  await reader.locator("[form=safe-reveal]").fill("0");
  await submit(reader, "history");
  assert.match(await reader.locator("main").textContent(), /Current version: 6/);
  await reader.goto(detail);
  await reader.locator("[form=safe-reveal]").fill("6");
  await submit(reader, "read");
  assert.equal(await key.locator("code").textContent(), text);
  assert.deepEqual(errors, []);
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.BLOCKWART_CHROMIUM});
  try {
    await run(browser);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
