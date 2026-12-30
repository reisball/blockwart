const assert = require("node:assert/strict");

// Runs against the shared explorer fixture in both languages and at phone
// and desktop widths. Never rely on the adjacent browser history entry.
module.exports = async function contextualReturn(page, locale) {
  const de = locale === "de";
  const inventory = de ? "Zurück zum Bestand" : "Back to inventory";
  const back = page.locator("[data-detail-back]");
  const inspected = ref => page.locator('[data-inspected="' + ref + '"]');
  async function detail(label) {
    await back.waitFor();
    assert.equal(await page.locator("[data-page-back]").count(), 0);
    assert.equal(await back.count(), 1);
    assert.equal(await page.locator("[data-inspect-body]").count(), 0);
    const overview = page.locator(".detail-overview");
    await overview.locator("[data-section-links] a").first().waitFor();
    assert.ok(await overview.evaluate(panel => {
      const area = panel.closest(".catalog-shell, .topology-detail-main");
      return area && panel.clientWidth >= area.clientWidth - 64 &&
        panel.getBoundingClientRect().right <= innerWidth + 1;
    }), "The overview uses the full track instead of a separate inspector column");
    assert.equal(await back.innerText(), "← " + label);
    assert.ok(await back.evaluate(link => !!(link.compareDocumentPosition(
      document.querySelector("[data-detail-heading]")) & Node.DOCUMENT_POSITION_FOLLOWING)));
  }

  await page.goto("/objects/web?view=graph&return_state=https://invalid.example");
  await detail(inventory);
  assert.equal(await back.getAttribute("href"), "/?view=catalog&q=&kind=");

  await page.goto("/?view=catalog&q=Edge&kind=host&selected=edge-a");
  await inspected("host:edge-a").waitFor();
  assert.equal(await page.locator("[data-page-back]").count(), 0);
  await page.locator("[data-status-select]").selectOption("unknown");
  const table = page.locator(".asset-table");
  const left = await table.evaluate(el => {
    el.parentElement.scrollLeft = 64;
    return el.parentElement.scrollLeft;
  });
  await page.locator("[data-inspector-details]").press("Enter");
  await detail(inventory);
  await back.press("Enter");
  await inspected("host:edge-a").waitFor();
  assert.equal(new URL(page.url()).searchParams.get("q"), "Edge");
  assert.equal(new URL(page.url()).searchParams.get("kind"), "host");
  assert.equal(await page.locator("[data-status-select]").inputValue(), "unknown");
  assert.equal(await table.evaluate(el => el.parentElement.scrollLeft), left);

  if (page.viewportSize().width > 900) {
    await page.goto("/?selected=web");
    await inspected("service:web").waitFor();
    const updated = page.locator("th.updated-column");
    assert.equal(await updated.locator("button").count(), 1);
    for (const direction of ["ascending", "descending"]) {
      await updated.locator("button").click();
      assert.equal(await updated.getAttribute("aria-sort"), direction);
    }
    await page.locator('[data-tree-level="0"]').click();
    await page.locator("[data-inspector-details]").click();
    await detail(inventory);
    await back.click();
    await inspected("service:web").waitFor();
    assert.equal(await updated.getAttribute("aria-sort"), "descending");
    assert.equal(await page.locator('[data-tree-target="host:edge-b"]').getAttribute("aria-expanded"), "false");
    assert.ok(await page.locator('tr.selected[data-asset-ref="service:web"]').isHidden());
  }

  await page.goto("/?view=topology&selected=web");
  await inspected("service:web").waitFor();
  await page.locator("[data-inspector-details]").click();
  await detail(de ? "Zurück zur Topologie" : "Back to topology");
  await back.click();
  await inspected("service:web").waitFor();
  assert.equal(new URL(page.url()).searchParams.get("view"), "topology");

  await page.goto("/objects/graph/explore?start_ref=service%3Aweb" +
    "&direction=outgoing&relation=catalog.depends_on&depth=2");
  await page.locator(".graph-zoom button").nth(1).click();
  await page.locator('.graph-vertex[data-inspect-url^="/objects/db"]').press("Enter");
  await inspected("service:db").waitFor();
  const origin = await page.locator(".graph-refresh").evaluate(link => link.href);
  assert.ok(new URL(origin).searchParams.has("selected"));
  const graph = page.locator(".graph");
  const top = await graph.evaluate(el => {
    el.scrollTop = 55;
    return el.scrollTop;
  });
  await page.locator("[data-inspector-details]").click();
  await detail(de ? "Zurück zum Graphen" : "Back to graph");
  await back.click();
  await inspected("service:db").waitFor();
  await page.waitForFunction(() => document.querySelector(".graph-zoom output")?.value === "125 %");
  assert.equal(page.url(), origin);
  assert.equal(await graph.evaluate(el => el.scrollTop), top);
};
