const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.BLOCKWART_CHROMIUM });
  try {
    const page = await browser.newPage({ baseURL: process.argv[2], timezoneId: "America/New_York" });
    page.setDefaultTimeout(7500);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto("/auth?lang=en");
    await page.locator("[name=login]").fill("operator");
    await page.locator("[name=password]").fill("synthetic-browser-password");
    await page.keyboard.press("Enter");
    await page.waitForURL("/");

    const save = async (form, expected) => {
      const response = page.waitForResponse((r) => r.request().method() === "POST");
      await form.locator("button[type=submit]").press("Enter");
      assert.equal((await response).status(), expected, (await page.locator('[role="alert"]').allTextContents()).join(" "));
    };
    await page.goto("/objects/study?edit=project");
    const study = page.locator("form:has([name=project_status])");
    await study.locator("[name=current_summary]").fill("No findings yet");
    await study.locator("[data-add-row=project-findings]").click();
    const grades = study.locator("[name=finding_evidence_grade]");
    assert.equal(await grades.count(), 2);
    assert.deepEqual(await grades.evaluateAll(fields => fields.map(f => f.value)), ["", ""]);
    await save(study, 303);

    const manual = "/objects/manual?edit=runbook";
    await page.goto(manual);
    const form = page.locator("form:has([name=runbook_status])");
    assert.equal(await form.locator("[name=step_command]").first().inputValue(), "\n  first\nsecond\n");
    await form.locator("[name=purpose]").fill("New purpose");
    await save(form, 303);
    await page.goto(manual);
    await form.locator("[name=rollback_command]").last().fill("\n  edited  \n");
    const verified = form.locator("[data-timestamp]:has([name=last_verified_at])");
    await verified.locator("[type=datetime-local]").fill("2028-03-01T00:15:12");
    const zone = verified.locator("[data-offset]");
    await zone.fill("+05:99");
    assert.equal(await zone.evaluate((field) => field.checkValidity()), false);
    await zone.fill("+05:45");
    const picker = form.locator("[data-reference-for=applies_to]");
    await picker.locator("select").focus();
    await page.keyboard.type("Unlinked spare");
    assert.equal(await picker.locator("select").inputValue(), "host:spare");
    await page.keyboard.press("Tab");
    assert.equal(await picker.locator("button").evaluate((el) => el.matches(":focus")), true);
    await page.keyboard.press("Enter");
    assert.equal(await form.locator("[name=applies_to]").inputValue(), "host:edge-a\nhost:spare");
    await save(form, 303);
    await page.goto(manual);
    assert.equal(await verified.locator("[type=datetime-local]").inputValue(), "2028-02-29T18:30:12");
    assert.equal(await zone.inputValue(), "Z");
    assert.equal(await form.locator("[name=applies_to]").inputValue(), "host:edge-a\nhost:spare");

    await verified.locator("[type=datetime-local]").fill("");
    await save(form, 303);
    await page.goto(manual);
    assert.equal(await verified.locator("[type=datetime-local]").inputValue(), "");

    await page.goto("/objects/renumber?edit=runbook");
    await form.locator("[name=purpose]").fill("Renumbered");
    const tables = [["steps", "step"], ["rollback", "rollback"], ["recovery", "recovery"]];
    for (const [table, prefix] of tables) {
      const list = form.locator("[data-row-list=runbook-" + table + "-edit]");
      await list.locator("[data-remove-row]").first().click();
      // Move the entire row, as opposed to just editing its visible ID.
      await list.evaluate(body => body.prepend(body.lastElementChild));
      const ids = list.locator("[name=" + prefix + "_id]");
      await ids.first().fill("c1");
      await ids.last().fill("updated");
      await form.locator("[data-add-row=runbook-" + table + "-edit]").click();
      await ids.last().fill("c0");
      await list.locator("[name=" + prefix + "_title]").last().fill("Check");
      await list.locator("[name=" + prefix + "_command]").last().fill("first\nsecond\n");
      if (table !== "steps") {
        await list.locator("[name=" + prefix + "_expected_effect]").last().fill("None");
      }
    }
    await save(form, 422);
    assert.equal(await form.locator("[name=purpose]").inputValue(), "Renumbered");
    for (const [, prefix] of tables) {
      const values = name => form.locator("[name=" + prefix + "_" + name + "]")
        .evaluateAll(fields => fields.map(f => f.value));
      assert.deepEqual(await values("id"), ["c1", "updated", "c0"]);
      assert.deepEqual(await values("command"), Array(3).fill("first\nsecond\n"));
      assert.deepEqual(await values("title"), Array(3).fill("Check"));
    }
    await form.locator("[name=step_expected_effect]").last().fill("None");
    await save(form, 303);

    const legacy = "/objects/legacy?edit=overview";
    const overview = page.locator("form:has(select[name=platform])");
    const platform = overview.locator("select[name=platform]");
    await page.goto(legacy);
    await overview.locator("[name=summary]").fill("Changed");
    await save(overview, 303);
    await page.goto(legacy);
    assert.equal(await platform.inputValue(), "KVM");
    assert.equal(await platform.locator("option:checked").evaluate(option => option.disabled), true);
    assert.equal(await overview.evaluate(el => new FormData(el).has("platform")), false);
    await platform.selectOption({ value: "" });
    await save(overview, 303);
    await page.goto("/objects/replace?edit=overview");
    await platform.selectOption("VM");
    await save(overview, 303);

    const path = "/objects/sensor?edit=relationship-add";
    await page.goto(path);
    const routes = page.locator('form:has([name=relation_type][value=routes_via])');
    const add = routes.filter({ has: page.locator("select[name=target_ref]") });
    await add.locator("..").locator("summary").first().press("Enter");
    await add.locator("[name=target_ref]").selectOption("service:web");
    await add.locator("[data-path-column=destination]").fill("192.0.2.1/24");
    await add.locator("[data-path-column=egress_interface]").fill("lan0");
    await add.locator("[data-path-column=snat]").selectOption("false");
    await save(add, 422);
    const dest = add.locator("[data-path-column=destination]").first();
    assert.equal(await dest.inputValue(), "192.0.2.1/24");
    assert.equal(await dest.getAttribute("aria-invalid"), "true");
    assert.equal(await add.locator("[data-path-column=egress_interface]").inputValue(), "lan0");
    await dest.fill("192.0.2.0/24");
    await add.locator("[data-path-add]").press("Enter");
    await page.keyboard.type("2001:db8::/64");
    await save(add, 303);
    await page.goto(path);
    const edit = routes.filter({ has: page.locator('input[name=target_ref][value="service:web"]') });
    await edit.locator("..").locator("summary").first().press("Enter");
    await edit.locator("[data-path-json]").press("Enter");
    const fallback = edit.locator("[name=entries_json]");
    assert.equal(await fallback.isVisible(), true);
    assert.deepEqual(JSON.parse(await fallback.inputValue()), [
      { destination: "192.0.2.0/24", egress_interface: "lan0", snat: false },
      { destination: "2001:db8::/64" }
    ]);
    const plain = await browser.newPage({
      baseURL: process.argv[2], javaScriptEnabled: false,
      storageState: await page.context().storageState()
    });
    await plain.goto(path);
    const plainEdit = plain.locator('form:has([name=relation_type][value=routes_via]):has(input[value="service:web"])');
    await plainEdit.locator("..").locator("summary").first().press("Enter");
    const plainJson = plainEdit.locator("[name=entries_json]");
    assert.equal(await plainJson.isVisible(), true);
    assert.deepEqual(JSON.parse(await plainJson.inputValue()), JSON.parse(await fallback.inputValue()));
    await plain.goto(manual);
    assert.equal(await plain.locator("input[name=last_verified_at]").isVisible(), true);
    assert.equal(await plain.locator("textarea[name=applies_to]").isVisible(), true);
    assert.deepEqual(errors, []);
    console.log("Chromium", browser.version(), "offset, labels, keyboard, retry, JSON passed");
  } finally {
    await browser.close();
  }
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
