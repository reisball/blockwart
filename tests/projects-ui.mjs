import { chromium } from "playwright-core";
import { existsSync, readFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import assert from "node:assert/strict";
assert(existsSync("test-runtime/suite/running") && !existsSync("test-runtime/suite/done"));
const url = "http://localhost:39764/";
const browser = await chromium.launch({ channel: "chrome", args: ["--disable-background-networking"] });
const page = await browser.newPage({ viewport: { width: 1440, height: 940 }, colorScheme: "light" });
page.setDefaultTimeout(5800);
const btn = (name) => page.getByRole("button", { name, exact: true });
const errors = [];
page.on("pageerror", (err) => errors.push(err.message));
const login = { name: "Admin", password: "Example-only-admin-123" };
async function signIn(tab, person) {
  await tab.goto(url);
  await tab.getByLabel("Username").fill(person.name);
  await tab.getByLabel("Password", { exact: true }).fill(person.password);
  await tab.getByRole("button", { name: "Sign in", exact: true }).click();
  if (tab.viewportSize().width < 700) await tab.getByRole("button", { name: "Menu", exact: true }).click();
  await tab.getByRole("button", { name: "Projects", exact: true }).click();
}
const width = async () =>
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), 0);
const dialog = page.getByRole("dialog");
const tag = () => dialog.getByLabel("Tags", { exact: true });
const field = (k) => dialog.locator('[data-field="' + k + '"] :is(textarea,input,select)');
const group = (k) => page.locator('[data-group="' + k + '"]');
const ref = (k) => page.locator('[data-ref="' + k + '"]');
const title = "Compare local speech models " + randomUUID().slice(0, 5);
const finding = page.locator("[data-finding]");
const save = async (name = "Save") => {
  await dialog.getByRole("button", { name, exact: true }).click();
  await dialog.waitFor({ state: "detached" });
};
try {
  const session = (await (await page.request.post(url + "api/login", { data: login })).json()).session;
  const api = async (op, data) => {
    const r = await page.request.post(url + "api/" + op, {
      headers: { Authorization: "Bearer " + session },
      data,
    });
    assert.equal(r.status(), 200, op);
    return r.json();
  };
  const make = async (kind, name, type) =>
    (
      await api("save_object", {
        key: randomUUID(),
        data: { kind, name, compute: type ? { type } : undefined },
      })
    ).id;
  const dev = await make("system", "Dev guest", "system_container");
  const runtime = await make("system", "Actual runtime", "vm");
  const svc = await make("service", "Test notifier");
  const prior = await api("inspect", { id: svc });
  await api("link", {
    key: randomUUID(),
    add: [{ kind: "runs_on", from: svc, to: runtime }],
    remove: [],
    bases: { [svc]: prior.base },
  });
  await signIn(page, login);
  await btn("New item").click();
  await dialog.getByLabel("Name or title").fill(title);
  assert(await field("summary").evaluate((n) => n.required));
  await field("summary").fill("Offline first");
  await save();
  const brief = page.locator("[data-brief]");
  await brief.getByText("Offline first").waitFor();
  assert.equal(await page.getByLabel("Project status").inputValue(), "idea");
  await btn("Edit").first().click();
  await field("motivation").fill("Privacy");
  await field("goal").fill("Run a benchmark");
  await tag().fill("speech, local");
  await save();
  await brief.getByText("Privacy").waitFor();
  const work = [
    ["tasks", "Benchmark"],
    ["questions", "Does it work offline?"],
    ["next_steps", "Test smaller model"],
  ];
  for (const [key, name] of work) {
    await group(key).locator("button").first().click();
    await dialog.getByLabel("Name or title").fill(name);
    if (key === "tasks") {
      await field("assignee_ref").fill("ref:bench");
      await field("waiting_on_ref").fill("ref:approval");
      await field("work_priority").selectOption("high");
    }
    await save();
    await group(key).getByText(name, { exact: true }).waitFor();
  }
  await group("tasks")
    .getByText(/ref:bench.*ref:approval.*High/)
    .waitFor();
  await btn("Add entry").click();
  await dialog.getByLabel("Name or title").fill("Memory");
  await dialog.getByLabel("Content and notes").fill("4 GiB");
  await tag().fill("measurement");
  await field("source").fill("https://model.example/info");
  await save();
  await finding.getByText("4 GiB").waitFor();
  await finding.getByLabel("Link task").selectOption({ label: "Benchmark" });
  await finding.getByText("Benchmark", { exact: true }).waitFor();
  const report = Buffer.from("Synthetic benchmark\n");
  await finding
    .locator("input[type=file]")
    .setInputFiles({ name: "benchmark.txt", mimeType: "text/plain", buffer: report });
  const download = finding.getByRole("button", { name: /^benchmark.txt/ });
  await download.waitFor();
  const [file] = await Promise.all([page.waitForEvent("download"), download.click()]);
  assert.deepEqual(readFileSync(await file.path()), report);
  await group("tasks").getByRole("checkbox").check();
  await group("completed").getByText("Benchmark").waitFor();
  for (const kind of ["github", "gitea"]) {
    await page.getByText("Add web link", { exact: true }).click();
    await page.getByLabel("Link type").selectOption(kind);
    await page.getByLabel("Link title").fill(kind + " model");
    await page.locator("[data-references] input[type=url]").fill("https://" + kind + ".example/lab/test");
    await btn("Save link").click();
    await ref("source_code")
      .getByText(new RegExp(kind + " model"))
      .waitFor();
  }
  for (const [id, name, key] of [
    [dev, "Dev guest", "infrastructure"],
    [svc, "Test notifier", "services"],
    [runtime, "Actual runtime", "infrastructure"],
  ]) {
    await page.getByLabel("Existing item").selectOption(id);
    await btn("Link").click();
    await ref(key).getByText(name, { exact: true }).waitFor();
  }
  assert.match(await ref("services").innerText(), /Actual runtime/);
  assert.doesNotMatch(await ref("services").innerText(), /Dev guest/);
  await page.getByLabel("Project status").selectOption("active");
  await page
    .getByText(/Project · Active/)
    .first()
    .waitFor();
  await width();
  assert.equal(
    await page
      .locator(".project-grid")
      .evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(" ").length),
    2,
  );
  await page.screenshot({ path: "test-runtime/project.png" });
  await page.reload();
  await btn("Projects").click();
  await page.locator('.tools select[aria-label="Status"]').selectOption("active");
  await page.getByLabel("Filter by tag").selectOption("speech");
  const selected = page.locator("button.itemrow").filter({ hasText: title });
  const id = await selected.getAttribute("data-item");
  await selected.click();
  await download.waitFor();
  await page.setViewportSize({ width: 320, height: 780 });
  await width();
  await btn("Deutsch").click();
  await page.emulateMedia({ colorScheme: "dark" });
  await width();
  await btn("Bearbeiten · Memory").click();
  await dialog.getByLabel("Inhalt und Notizen").fill("3 GiB");
  await save("Speichern");
  await finding.getByText("3 GiB").waitFor();
  await finding.getByText("measurement").waitFor();
  await finding.locator('a[href="https://model.example/info"]').waitFor();
  await group("questions").getByText("Does it work offline?").waitFor();
  await group("completed").getByText("Benchmark").waitFor();
  await brief.getByText("Run a benchmark").waitFor();
  await width();
  await page.screenshot({ path: "test-runtime/project-de.png" });
  for (const [name, key] of [
    ["github model", "source_code"],
    ["gitea model", "source_code"],
    ["Dev guest", "infrastructure"],
    ["Actual runtime", "infrastructure"],
    ["Test notifier", "services"],
  ]) {
    await btn("Verknüpfung lösen · " + name).click();
    await ref(key).getByText(new RegExp(name)).waitFor({ state: "detached" });
  }
  assert.deepEqual((await api("inspect", { id: svc })).compute.direct, [runtime]);
  const user = { name: "project-" + randomUUID().slice(0, 6), password: login.password };
  await api("account", {
    ...user,
    kind: "human",
    role: "scoped",
    active: true,
    grants: [{ target: id, tree: false, level: "read" }],
  });
  const viewer = await browser.newPage({ viewport: { width: 320, height: 780 } });
  viewer.setDefaultTimeout(5000);
  await signIn(viewer, user);
  await viewer.locator('[data-item="' + id + '"]').click();
  await viewer.locator("[data-brief]").waitFor();
  assert.doesNotMatch(
    await viewer.locator("body").innerText(),
    /benchmark.txt|Attach report|3 GiB|Does it work offline|measurement/,
  );
  assert.deepEqual(errors, []);
  console.log(
    "OK idea and brief, tasks, finding, partial edit, source, tag and status, report download, scoped user, optional service and infrastructure links, 320px DE/EN",
  );
} catch (e) {
  console.log(errors, await page.locator(".error").allInnerTexts());
  await page.screenshot({ path: "test-runtime/project-error.png" });
  throw e;
} finally {
  await browser.close();
}
