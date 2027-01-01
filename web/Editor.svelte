<script>
  import InterfaceEditor from "./InterfaceEditor.svelte";
  import ComputeEditor from "./ComputeEditor.svelte";
  import { applicableFields, fieldLabel, flags } from "./fields.js";
  import Icon from "./Icon.svelte";
  import { api, problem, kinds, work, uuid, projectStates } from "./api.js";
  export let snap, definitions, edit, rows, t, label, close, saved, admin;
  $: locks = edit.sync?.locked || [];
  let latest = null,
    wiring = {},
    base = snap.bases[edit.data.id],
    edges = snap.edges;
  function parentAllowed(kind, owner) {
    if (kind === "interface") return ["host", "device", "system"].includes(owner);
    if (kind === "uplink") return owner === "site";
    return !work.includes(kind) || owner === "project";
  }
  function changeKind(e) {
    if (e.currentTarget.value === "project") d.status = "idea";
    else if (d.kind === "project") d.status = "active";
    delete d.compute;
    delete d.nic;
    wiring = {};
    if (!parentAllowed(e.currentTarget.value, snap.items[d.parent]?.data.kind)) d.parent = "";
  }
  $: if (d.kind === "interface" && !d.nic)
    d.nic = { type: "unknown", assignment: "unknown", connection: "unknown" };
  let d = structuredClone(edit.data),
    busy = false,
    error = "",
    tags = d.tags.join(", "),
    key = uuid(),
    custom = "";
  $: ({ fieldKeys, customFields } = applicableFields(d, definitions));
  function setField(k, value) {
    d.fields = { ...d.fields, [k]: value };
  }
  async function save() {
    busy = true;
    error = "";
    try {
      let data = structuredClone(d);
      data.tags = tags
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean);
      data.fields = Object.fromEntries(Object.entries(data.fields).filter(([k, v]) => v));
      for (const [k, value] of Object.entries(edit.data.fields)) {
        if (value === "" && d.fields[k] === "") data.fields[k] = "";
      }
      const answer = await api("save_object", {
        key,
        data,
        rev: edit.rev,
        wiring: Object.keys(wiring).length ? { base, ...wiring } : undefined,
      });
      await saved(answer.id);
    } catch (e) {
      error = problem(e, t);
      if (e.message === "conflict" && d.id) latest = await api("inspect", { id: d.id }).catch(() => null);
    } finally {
      busy = false;
    }
  }
  function addField() {
    if (/^[a-zA-Z0-9_-]+$/.test(custom) && !Object.hasOwn(d.fields, custom) && custom !== "__proto__") {
      d.fields[custom] = "";
      custom = "";
    }
  }
</script>

<div class="veil">
  <section class="drawer" role="dialog" aria-modal="true" aria-label="Editor">
    <header>
      <h2>
        {edit.rev ? t("Edit") : t("New item")}{#if edit.rev}<small> Rev. {edit.rev}</small>{/if}
      </h2>
      <button aria-label={t("Close")} on:click={close}><Icon name="X" /></button>
    </header>
    <form on:submit|preventDefault={save} class="content">
      <label>{t("Name or title")}<input required maxlength="240" bind:value={d.name} /></label>
      <div class="pair">
        <label
          >{t("Type")}<select disabled={!!edit.rev} bind:value={d.kind} on:change={changeKind}
            >{#each work.includes(d.kind) ? work : kinds as k}<option value={k}>{label(k)}</option
              >{/each}</select
          ></label
        >
        <label
          >Status<select bind:value={d.status}
            >{#each d.kind === "project" ? [...new Set([...projectStates, ...(edit.rev ? [edit.data.status] : [])].filter(Boolean))] : ["active", "open", "draft", "maintenance", "done", "archived"] as k}<option
                value={k}>{label(k)}</option
              >{/each}</select
          ></label
        >
      </div>
      {#if ["host", "system", "service"].includes(d.kind)}<ComputeEditor bind:d {t} {label} {locks} />{/if}
      <label
        >{t("Parent")}<select
          required={work.includes(d.kind) || ["interface", "uplink"].includes(d.kind)}
          disabled={!!edit.rev && (!admin || d.kind === "interface")}
          bind:value={d.parent}
        >
          <option value="">{t("No parent")}</option>
          {#each rows.filter((r) => r.data.id !== d.id && parentAllowed(d.kind, r.data.kind)) as row}<option
              value={row.data.id}>{row.data.name} · {label(row.data.kind)}</option
            >{/each}
        </select></label
      >
      {#if ["interface", "network"].includes(d.kind)}
        {#key key + d.kind}<InterfaceEditor
            {locks}
            {edges}
            {snap}
            {rows}
            bind:d
            bind:wiring
            {t}
            {label}
          />{/key}
      {/if}
      {#if d.kind === "project"}
        {#each ["summary", "motivation", "goal"] as k}
          <label data-field={k}
            >{fieldLabel(k, definitions, t)}
            <textarea
              required={k === "summary"}
              maxlength={k === "summary" ? 500 : 60000}
              rows="2"
              value={d.fields[k] || ""}
              on:input={(e) => setField(k, e.currentTarget.value)}
            ></textarea>
          </label>
        {/each}
      {/if}
      <label>{t("Tags")}<input placeholder="LAN, Linux" bind:value={tags} /></label>
      {#if d.kind === "credential"}<div class="notice">
          {t("Metadata only. Store secrets in the local safe or OpenBao.")}
        </div>{/if}
      <label
        >{t("Content and notes")}<textarea
          rows={["document", "runbook", "page"].includes(d.kind) ? 10 : 4}
          bind:value={d.text}
        ></textarea></label
      >
      {#if !edit.sync?.managed && Object.keys(d.fields).some((k) => k.startsWith("pve_"))}
        <details>
          <summary>{t("Source values · read only")}</summary>
          {#each Object.entries(d.fields).filter(([k]) => k.startsWith("pve_")) as [k, value]}
            <div class="minor"><strong>{fieldLabel(k, definitions, t)}</strong> {value}</div>
          {/each}
        </details>
      {/if}
      {#each fieldKeys.filter((k) => d.kind !== "project" || !["summary", "motivation", "goal"].includes(k)) as k (k)}
        {@const locked = locks.includes("fields." + k)}
        <label data-field={k}
          >{fieldLabel(k, definitions, t)}
          {#if locked}<small class="source-lock">{t("Locked by data source")} {edit.sync?.label || ""}</small
            >{/if}
          {#if flags.includes(k) && ["true", "false", ""].includes(d.fields[k] || "")}<select
              disabled={locked}
              value={d.fields[k] || ""}
              on:change={(e) => setField(k, e.currentTarget.value)}
              ><option value="">{t("Unknown")}</option><option value="true">{t("Yes")}</option><option
                value="false">{t("No")}</option
              ></select
            >
          {:else if k === "installed_at"}<input
              type="date"
              value={d.fields[k] ?? ""}
              on:input={(e) => setField(k, e.currentTarget.value)}
            />
          {:else if k === "address_mode"}<select
              disabled={locked}
              value={d.fields[k] ?? ""}
              on:change={(e) => setField(k, e.currentTarget.value)}
            >
              <option value="">{t("Unknown")}</option><option value="dynamic">DHCP</option><option
                value="reserved">{t("DHCP reservation at router")}</option
              ><option value="static">{t("Static on device")}</option></select
            >
          {:else if k === "provider"}<select
              value={d.fields[k] ?? ""}
              on:input={(e) => setField(k, e.currentTarget.value)}
              ><option value="">{t("Not set")}</option><option value="http">HTTP</option><option value="gatus"
                >Gatus</option
              ></select
            >
          {:else if ["steps", "check", "rollback", "criteria", "result", "answer", "goal", "conditions", "prerequisites", "reported_addresses", "passthrough"].includes(k)}<textarea
              disabled={locked}
              rows="3"
              value={d.fields[k] ?? ""}
              on:input={(e) => setField(k, e.currentTarget.value)}
            ></textarea>
          {:else if k === "role"}<input
              list="roles"
              value={d.fields[k] ?? ""}
              on:input={(e) => setField("role", e.currentTarget.value)}
            /><datalist id="roles"
              >{#each new Set( ["Switch", "Router", "Proxmox", "VM", "LXC", "Docker", "Gateway", ...Object.values(definitions)
                    .map((f) => f.role)
                    .filter(Boolean)], ) as role}<option value={role}></option>{/each}</datalist
            >
          {:else}<input
              disabled={locked}
              value={d.fields[k] ?? ""}
              on:input={(e) => setField(k, e.currentTarget.value)}
            />{/if}</label
        >
      {/each}
      {#each customFields as f (f.key)}
        <label data-field={f.key}
          >{f.label}{f.required ? " *" : ""}
          {#if ["select", "boolean"].includes(f.widget)}
            <select
              value={d.fields[f.key] ?? ""}
              required={f.required}
              on:change={(e) => setField(f.key, e.currentTarget.value)}
              ><option value="">—</option>
              {#each f.widget === "select" ? f.choices : ["true", "false"] as opt}<option value={opt}
                  >{f.widget === "boolean" ? (opt === "true" ? t("Yes") : t("No")) : opt}</option
                >{/each}</select
            >
          {:else}
            <input
              type={f.widget === "integer" ? "number" : f.widget === "url" ? "url" : "text"}
              required={f.required}
              value={d.fields[f.key] ?? ""}
              placeholder={f.widget === "vlans" ? "10, 20, 30-34" : f.label}
              on:input={(e) => setField(f.key, e.currentTarget.value)}
            />
          {/if}
          <small>{f.help}</small>
        </label>
      {/each}
      {#each Object.keys(d.fields).filter((k) => definitions[k] && d.fields[k] && !customFields.some((f) => f.key === k)) as old}<div
          class="notice"
        >
          {definitions[old].label} · {d.fields[old]}<button type="button" on:click={() => setField(old, "")}
            >{t("Remove value")}</button
          >
        </div>{/each}
      <div class="line">
        <input aria-label={t("Field")} placeholder={t("Additional field")} bind:value={custom} /><button
          type="button"
          on:click={addField}><Icon name="Plus" />{t("Field")}</button
        >
      </div>
      {#if !["site", "interface", "uplink", "project", ...work].includes(d.kind)}
        <div class="line">
          <h3>{t("Endpoints")}</h3>
          <button
            type="button"
            on:click={() => (d.endpoints = [...d.endpoints, { id: uuid(), uri: "", scope: "unknown" }])}
            ><Icon name="Plus" />{t("Address")}</button
          >
        </div>
        {#each d.endpoints as ep, j}
          <div class="subpanel">
            <label
              >URL<input
                required
                type="url"
                bind:value={ep.uri}
                placeholder="https://photos.example/album"
              /></label
            >
            <div class="line">
              <select aria-label={t("Scope")} bind:value={ep.scope}
                >{#each ["internal", "public", "unknown", "lan", "vpn", "local"] as k}<option value={k}
                    >{label(k)}</option
                  >{/each}</select
              >
              <button
                type="button"
                aria-label={t("Remove")}
                on:click={() => (d.endpoints = d.endpoints.filter((_, n) => n !== j))}
                ><Icon name="Trash2" /></button
              >
            </div>
          </div>
        {/each}
      {:else if d.endpoints.length}<small>{t("Existing endpoints are preserved in Overview.")}</small>{/if}
      {#if error}<div class="error">{error}</div>{/if}
      {#if latest}
        <details open>
          <summary>{t("Current revision")} · v{latest.rev}</summary>
          <pre>{JSON.stringify(latest.data, null, 2)}</pre>
        </details>
        <details>
          <summary>{t("Your draft")} · v{edit.rev}</summary>
          <pre>{JSON.stringify(d, null, 2)}</pre>
        </details>
        <button
          type="button"
          on:click={() => {
            if (confirm(t("Replace draft with current revision?"))) {
              wiring = {};
              base = latest.base;
              edges = latest.links;
              d = structuredClone(latest.data);
              tags = d.tags.join(", ");
              edit = { data: d, rev: latest.rev };
              key = uuid();
              error = "";
              latest = null;
            }
          }}>{t("Load current revision")}</button
        >
      {/if}
      <footer>
        <button type="button" on:click={close}>{t("Cancel")}</button><button class="primary" disabled={busy}
          ><Icon name="Check" />{t("Save")}</button
        >
      </footer>
    </form>
  </section>
</div>
