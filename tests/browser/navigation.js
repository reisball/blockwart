const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

async function tabTo(page, selector, key = "Tab") {
  for (let i = 0; i < 30; i++) {
    await page.keyboard.press(key);
    if (await page.locator(selector + ":focus-visible").count()) {
      assert.ok(await page.evaluate(() => {
        const element = document.activeElement;
        const box = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        return style.outlineStyle !== "none" && parseFloat(style.outlineWidth) > 0 &&
          element.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2));
      }), selector);
      return;
    }
  }
  assert.fail("Cannot tab to " + selector);
}

async function check(page, section, language, theme) {
  const snapshot = await page.evaluate(() => {
    const doc = document.documentElement;
    const clipped = [...document.querySelectorAll(".explorer-topbar a, .explorer-topbar button:not([hidden])")]
      .filter(el => {
        const rect = el.getBoundingClientRect();
        return !rect.width || rect.left < 0 || rect.right > doc.clientWidth;
      }).map(el => el.innerText);
    return {
      lang: doc.lang,
      scheme: getComputedStyle(doc).colorScheme,
      current: [...document.querySelectorAll('.explorer-topbar [aria-current="page"]')]
        .map(link => link.pathname),
      overflow: doc.scrollWidth - doc.clientWidth,
      clipped,
    };
  });
  assert.deepEqual(snapshot, { lang: language, scheme: theme, current: [section], overflow: 0, clipped: [] },
    page.url());
}

async function journey(browser, language, theme, user, width) {
  const page = await browser.newPage({ baseURL: process.argv[2], viewport: { width, height: 720 } });
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const other = language === "en" ? "de" : "en";
  await page.goto("/auth?lang=" + other);
  await page.locator("[name=login]").fill(user);
  await page.locator("[name=password]").fill("synthetic-browser-password");
  await page.keyboard.press("Enter");
  await page.waitForURL("/");
  assert.ok(await page.locator("[data-page-back]").isHidden(), "No return to sign-in");
  await page.goto("/?view=catalog&q=Edge&kind=host&lang=" + other);
  await page.keyboard.press("Tab");
  assert.equal(await page.locator(".skip-link:focus-visible").count(), 1);
  await page.keyboard.press("Enter");
  await page.locator("#main-content:focus").waitFor();
  await page.goto("/?view=catalog&q=Edge&kind=host&lang=" + other);
  const selected = 'tr[data-asset-ref="host:edge-b"]';
  await page.locator(selected).press("Space");
  await page.locator(selected + ".selected").waitFor();
  await tabTo(page, '.language-switcher a[lang="' + language + '"]', "Shift+Tab");
  await page.keyboard.press("Enter");
  await page.locator('html[lang="' + language + '"]').waitFor();
  await page.locator(selected + ".selected").waitFor();
  await tabTo(page, '.explorer-topbar a[href="/settings"]');
  await page.keyboard.press("Enter");
  await page.waitForURL("/settings");
  const button = '[data-theme-value="' + theme + '"]';
  await tabTo(page, button);
  await page.keyboard.press("Space");
  assert.equal(await page.locator(button).getAttribute("aria-pressed"), "true");
  await check(page, "/settings", language, theme);
  await page.locator("[data-page-back]").click();
  await page.waitForURL(url => url.pathname === "/");
  await check(page, "/", language, theme);
  await page.locator(selected + ".selected").waitFor();
  const attention = '.mode-nav a[href="/attention"]';
  await page.locator(attention).click();
  await check(page, "/attention", language, theme);
  // The unverified host should land directly on its documentation panel.
  await page.locator('.attention-table a[href="/objects/edge-a#documentation"]').first().click();
  await page.waitForURL("/objects/edge-a#documentation");
  assert.ok(await page.locator("#documentation").isVisible());
  await check(page, "/", language, theme);
  assert.equal(await page.locator('a[href*="edit=overview"]').count(), user === "operator" ? 1 : 0);
  await page.locator('.mode-nav a[href="/projects"]').click();
  await check(page, "/projects", language, theme);
  assert.equal(await page.locator('a[href*="create_root=1"]').count(), user === "operator" ? 1 : 0);
  await page.locator('main a[href="/projects/plan"]').click();
  await check(page, "/projects", language, theme);
  await page.locator('.mode-nav a[href="/activity"]').click();
  await check(page, "/activity", language, theme);
  await page.locator("[data-page-back]").click();
  await page.waitForURL("/projects/plan");
  await check(page, "/projects", language, theme);
  for (const section of ["/projects", "/", "/attention", "/"]) {
    await page.goBack();
    await check(page, section, language, theme);
  }
  await page.locator(selected + ".selected").waitFor();
  assert.equal(new URL(page.url()).searchParams.get("q"), "Edge");
  assert.equal(new URL(page.url()).searchParams.get("kind"), "host");
  await page.goForward();
  await check(page, "/attention", language, theme);
  await page.goto("/attention?kind=host&category=lifecycle#main-content");
  await page.locator('.language-switcher a[lang="' + other + '"]').click();
  await check(page, "/attention", other, theme);
  assert.equal(new URL(page.url()).hash, "#main-content");
  assert.equal(await page.locator("select[name=kind]").inputValue(), "host");
  assert.equal(await page.locator("select[name=category]").inputValue(), "lifecycle");
  await page.goBack();
  await check(page, "/attention", other, theme);
  assert.deepEqual(errors, []);
  await page.close();
}

async function main() {
  assert.ok(process.env.BLOCKWART_CHROMIUM);
  const browser = await chromium.launch({ executablePath: process.env.BLOCKWART_CHROMIUM });
  try {
    console.log("Chromium", browser.version());
    for (const lang of ["de", "en"]) {
      for (const theme of ["light", "dark"]) {
        const narrow = (lang === "de") === (theme === "light");
        const width = narrow ? 320 : 1280;
        const user = narrow ? "operator" : "reader";
        console.log(lang, theme, width, user);
        await journey(browser, lang, theme, user, width);
      }
    }
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
