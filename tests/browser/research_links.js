const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

const [, , baseURL, source, workspace, home] = process.argv;
const destination = workspace + "/record/" + home;
const queue = workspace + "/research-links";
const title = "Review terms & consent";

async function preview(page, reference, kind) {
  if (kind === "review") {
    await page.goto(queue);
    await page.locator('form[action="' + queue + '"] button').click();
  } else {
    await page.goto(kind === "task" ? workspace : destination);
    const form = page.locator("#research-link-" + kind);
    await form.locator("summary").first().click();
    await form.locator("[name=source_reference]").fill(reference);
    if (kind === "task") await form.locator("[name=new_task_title]").fill(title);
    await form.locator("button").click();
  }
  await page.waitForURL(queue);
  await page.locator("#research-cancel").waitFor();
}

async function journey(browser) {
  const page = await browser.newPage({ baseURL });
  page.setDefaultTimeout(5000);
  const errors = [];
  const requests = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", request => requests.push([request.method(), request.url()]));
  await page.goto("/auth?lang=en");
  await page.locator("[name=login]").fill("human.owner");
  await page.locator("[name=password]").fill("root-owner-password-1");
  await page.keyboard.press("Enter");
  await page.waitForURL("/");
  await page.goto(source + "?version=1");
  const reference = await page.locator("#research-reference").inputValue();
  assert.equal(reference, source + "?version=1");

  // Hiding a preview must still discard it and return by GET, never resubmit.
  await preview(page, reference, "task");
  assert.equal(await page.locator('a[href="' + reference + '"]').count(), 1);
  // Headless tabs may all stay visible. Simulate the tab visibility events.
  requests.length = 0;
  assert.equal(await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    document.dispatchEvent(new Event("visibilitychange"));
    const remaining = document.querySelector("main").childElementCount;
    delete document.hidden;
    document.dispatchEvent(new Event("visibilitychange"));
    return remaining;
  }), 0);
  await page.waitForURL(workspace + "?kind=item");
  assert.ok(requests.every(([method]) => method === "GET"));
  assert.equal(await page.locator("#research-cancel").count(), 0);
  console.log("Hidden preview discarded");

  for (const kind of ["existing", "review", "task"]) {
    for (const confirm of [false, true]) {
      await preview(page, reference, kind);
      requests.length = 0;
      const details = page.locator("main details");
      assert.equal(await details.count(), kind === "task" ? 2 : 3, kind);
      for (const view of await details.all()) {
        await view.locator("summary").press("Enter");
      }
      const contents = await details.allInnerTexts();
      assert.match(contents.at(-2), /v1 .*First proposal[\s\S]*Original rationale/);
      assert.match(contents.at(-1), /v2 .*Second proposal[\s\S]*New rationale/);
      if (kind !== "task") assert.match(contents[0], /Plan for pilot/);
      else assert.equal(await page.locator("[name=new_task_title]").inputValue(), title);
      assert.deepEqual(requests, [], "Inspecting versions should not navigate or fetch");
      if (confirm) {
        await page.locator('button[value="apply"]').click();
        await page.waitForURL(url => url.pathname.startsWith(queue + "/") &&
          url.search === "?direction=outgoing");
        assert.deepEqual(requests.filter(([method]) => method === "POST"), [["POST", baseURL + queue]]);
      } else {
        await page.locator("#research-cancel").click();
        await page.waitForURL(kind === "task" ? workspace + "?kind=item" : destination);
        assert.ok(requests.every(([method]) => method === "GET"));
      }
      console.log(kind, confirm ? "confirmed" : "cancelled");
    }
  }
  assert.deepEqual(errors, []);
}

async function main() {
  assert.ok(process.env.BLOCKWART_CHROMIUM);
  const browser = await chromium.launch({ executablePath: process.env.BLOCKWART_CHROMIUM });
  try {
    console.log("Chromium", browser.version());
    await journey(browser);
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
