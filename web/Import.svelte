<script>
  import exampleOps from "../examples/betrieb.json";
  import context from "../examples/kontext.json";
  import network from "../examples/netz.json";
  import compute from "../examples/compute.json";
  import interfaces from "../examples/interfaces.json";
  const samples = { betrieb: exampleOps, kontext: context, netz: network, compute, interfaces };
  import Icon from "./Icon.svelte";
  import { api, problem, download } from "./api.js";
  export let refresh, t, go;
  let demo = "beispiel",
    file = null,
    plan = null,
    error = "",
    name = "",
    update = false,
    busy = false,
    done = "";
  async function check() {
    error = "";
    plan = null;
    done = "";
    busy = true;
    try {
      plan = await api("import", { ...file, update });
    } catch (e) {
      error = problem(e, t);
    } finally {
      busy = false;
    }
  }
  async function load(input) {
    error = "";
    file = null;
    plan = null;
    done = "";
    name = input?.name || "";
    try {
      if (!input) return;
      if (input.size > 14 * 1024 * 1024) throw Error("size");
      const text = new TextDecoder("utf-8", { fatal: true }).decode(await input.arrayBuffer());
      if (text.includes("\0")) throw Error("format");
      file = { filename: name, text };
      await check();
    } catch (e) {
      error = problem(e, t);
    }
  }
  async function sample() {
    update = false;
    file = { file: samples[demo] ?? (await (await fetch("/example.json")).json()) };
    name = demo + ".json";
    await check();
  }
  async function apply() {
    busy = true;
    try {
      const result = await api("import", { ...file, update, apply: true, plan: plan.plan });
      done =
        t("Imported") +
        " · " +
        (result.new.length + result.changed.length + result.reports.length) +
        " / " +
        t("Links") +
        " · " +
        result.edges.length;
      file = null;
      plan = null;
      name = "";
      await refresh();
    } catch (e) {
      error = problem(e, t);
      plan = null;
    } finally {
      busy = false;
    }
  }
</script>

<div class="duo">
  <section class="panel content">
    <h2>{t("Read file")}</h2>
    <label
      class="drop"
      on:dragover|preventDefault
      on:drop|preventDefault={(e) => load(e.dataTransfer.files[0])}
    >
      <b class="tile"><Icon name="FileUp" size={26} /></b>
      <strong>{name || t("Select a file or drop it here")}</strong>
      <small>JSON · CSV · Markdown · UTF-8</small>
      <input
        type="file"
        accept=".json,.md,.csv"
        on:change={(e) => {
          load(e.target.files[0]);
          e.target.value = "";
        }}
      />
    </label>
    <label class="inline"
      ><input
        type="checkbox"
        bind:checked={update}
        on:change={() => {
          plan = null;
          setTimeout(() => file && check(), 0);
        }}
      />{t("Replace matching items by ID")}</label
    >
    <small
      >{t(
        "Replaces all content fields on confirmation. Does not import accounts, permissions or tokens.",
      )}</small
    >
    <label
      >{t("Optional sample data")}<select bind:value={demo}
        ><option value="beispiel">{t("Catalog and knowledge")}</option><option value="netz"
          >{t("Two sites and routing")}</option
        ><option value="kontext">{t("Services and links")}</option><option value="betrieb"
          >{t("Deployment and IP assignments")}</option
        ><option value="compute">{t("Hosts and workloads")}</option><option value="interfaces"
          >{t("Interfaces and uplinks")}</option
        ></select
      ></label
    >
    <div class="line">
      <button on:click={sample} disabled={busy}>{t("Preview example")}</button>
      <button on:click={async () => download(await api("export"), "blockwart.json")}
        ><Icon name="Download" />{t("Export")}</button
      >
    </div>
    {#if error}<div class="error">{error}</div>{/if}
    {#if done}<div class="success">{done}</div>
      <button on:click={() => go("inventory")}>{t("Open inventory")}</button>{/if}
  </section>
  <section class="panel content">
    <h2>{t("Preview")}</h2>
    {#if plan}
      <div class="chips">
        <span class="badge good">{plan.new.length} {t("new")}</span><span class="badge"
          >{plan.changed.length} {t("changed")}</span
        ><span class="badge">{plan.skipped} {t("unchanged")}</span>
      </div>
      {#if plan.versions}<small>{plan.versions} {t("earlier revisions")}</small>{/if}
      <div class="scroll">
        {#each plan.definitions as f}<div class="minor">
            + {f.label} · {f.widget} · {f.kind}
          </div>{/each}{#each plan.new as r}<div class="minor">
            + {r.name} <small>{r.kind} · {r.id}</small>
          </div>{/each}
        {#each plan.changed as r}<details>
            <summary>{r.after.name} · {r.id}</summary>
            <pre>{JSON.stringify(r, null, 2)}</pre>
          </details>{/each}
        {#each plan.reports as r}<div class="minor">{r.name} → {r.target}</div>{/each}
        {#each plan.edges as r}<div class="minor">{r.from} → {r.to} <small>{r.kind}</small></div>{/each}
      </div>
      <button
        class="primary"
        on:click={apply}
        disabled={busy ||
          !(
            plan.new.length +
            plan.changed.length +
            plan.reports.length +
            plan.edges.length +
            plan.definitions.length
          )}><Icon name="Check" />{t("Confirm import")}</button
      >
    {:else}<p>
        {t("IDs, relationships, endpoints and the hierarchy are validated before saving.")}
      </p>
      <h3>CSV</h3>
      <pre>id;kind;name;status;parent
lab;site;Labor;active;
nas;host;NAS;active;lab</pre>
      <small>{t("Markdown creates a document draft. JSON also supports links.")}</small>
      <a href="/example.json" download="beispiel.json">{t("Download JSON example")}</a>{/if}
  </section>
</div>
