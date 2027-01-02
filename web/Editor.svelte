<script>
  import Fold from "./Fold.svelte";
  import { schemes, protocol, endpointType, changeProtocol } from "./endpoints.js";
  import InterfaceEditor from "./InterfaceEditor.svelte";
  import ComputeEditor from "./ComputeEditor.svelte";
  import SystemResources from "./SystemResources.svelte";
  import { applicableFields, fieldGroup, systemLabel, fieldLabel, flags } from "./fields.js";
  import Icon from "./Icon.svelte";
  import { api, problem, kinds, work, uuid, projectStates } from "./api.js";
  export let snap, definitions, edit, rows, t, label, close, saved, admin;
  $: inventory = [
    "site",
    "uplink",
    "component",
    "system",
    "host",
    "device",
    "service",
    "network",
    "interface",
  ].includes(d.kind);
  let people = null;
  $: states = snap.work_schema?.states[d.kind];
  $: if ((states || inventory) && !people) {
    people = [snap.me];
    if (snap.me.admin)
      api("accounts", { compact: true })
        .then((list) => (people = list.filter((account) => account.active)))
        .catch(() => {});
  }
  import { adjustable, fieldShortcut, syncLabel } from "./sync.js";
  import { tick, onMount } from "svelte";
  import { primaryScope } from "./compute.js";
  let syncFields = edit.overridePath ? { [edit.overridePath]: "manual" } : {};
  let reveal = edit.overridePath || "";
  let form;
  $: originalLocks = [...(edit.sync?.locked || []), ...(edit.sync?.resuming || [])];
  $: paths = [...originalLocks, ...(edit.sync?.overridden || [])].filter(adjustable);
  $: locks = [
    ...originalLocks.filter((k) => syncFields[k] !== "manual"),
    ...Object.keys(syncFields).filter((k) => syncFields[k] === "source"),
  ];
  function groupOf(path) {
    if (path.startsWith("resources.")) return "system";
    if (path.startsWith("fields.")) return fieldGroup(d, path.slice(7));
    return path === "compute.state" ? "execution" : "nic";
  }
  async function focusField(path) {
    await tick();
    const [type, key] = path.split(".");
    const attr = type === "resources" ? "resource" : type === "fields" ? "field" : "sync-path";
    const node = form.querySelector("[data-" + attr + '="' + (attr === "sync-path" ? path : key) + '"]');
    const control = node?.querySelector("input,textarea,select");
    if (control) {
      control.focus({ preventScroll: true });
      control.scrollIntoView({ block: "center" });
    }
  }
  onMount(() => {
    if (reveal) focusField(reveal);
  });
  function unlock(path) {
    if (!originalLocks.includes(path) || syncFields[path]) return;
    syncFields = { ...syncFields, [path]: "manual" };
    reveal = path;
    focusField(path);
  }
  function resetValue(path) {
    const [group, key] = path.split(".");
    if (group === "resources") {
      const match = (r) => r.metric === key && r.scope === primaryScope(d.compute.type, key);
      const old = edit.data.compute.resources?.find(match);
      const rest = d.compute.resources.filter((r) => !match(r));
      d.compute.resources = old ? [...rest, structuredClone(old)] : rest;
    } else {
      const current = { ...d[group] };
      if (Object.hasOwn(edit.data[group], key)) current[key] = structuredClone(edit.data[group][key]);
      else delete current[key];
      d[group] = current;
    }
  }
  function toggle(path) {
    if (syncFields[path]) {
      if (syncFields[path] === "manual") resetValue(path);
      delete syncFields[path];
      syncFields = { ...syncFields };
    } else if (originalLocks.includes(path)) unlock(path);
    else if (confirm(t("Use the next available value from the source?"))) {
      resetValue(path);
      syncFields = { ...syncFields, [path]: "source" };
    }
  }
  let latest = null,
    wiring = {},
    base = snap.bases[edit.data.id],
    edges = snap.edges;
  let assigned = [
    ...new Set(
      edges
        .filter(
          (e) => e.from === edit.data.id && ["applies_to", "operations_runbook_for", "uses"].includes(e.kind),
        )
        .map((e) => e.to),
    ),
  ];
  let assignmentsChanged = false;
  function parentAllowed(kind, owner) {
    if (kind === "interface") return ["host", "device", "system"].includes(owner);
    if (kind === "uplink") return owner === "site";
    return !work.includes(kind) || owner === "project";
  }
  function changeKind(e) {
    if (e.currentTarget.value === "project") d.status = "idea";
    else if (d.kind === "project") d.status = "active";
    delete d.responsible_id;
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
  $: sections =
    d.kind === "system"
      ? [
          ["details", "Object information"],
          ["system", "System information"],
          ["network", "Network addresses"],
          ["software", "Existing software notes"],
        ].filter(([group]) => group !== "software" || fieldKeys.some((k) => fieldGroup(d, k) === "software"))
      : [["details", "Details"]];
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
        sync_fields: Object.keys(syncFields).length ? syncFields : undefined,
        assignments: d.kind === "runbook" && assignmentsChanged ? { ids: assigned, base } : undefined,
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
    <form bind:this={form} use:fieldShortcut={unlock} on:submit|preventDefault={save} class="content">
      {#if locks.length}<small>{t("Locked by data source")} · {edit.sync.label || "Proxmox"}</small>{/if}
      {#if paths.length}
        <Fold title={t("Field sync")} hint={String(paths.length)}>
          <small>{t("Use a double-click or choose Override to manage one field manually.")}</small>
          {#each paths as path (path)}
            <div class="line">
              <span
                >{syncLabel(path, definitions, t)}
                {#if syncFields[path] === "manual" || (!syncFields[path] && edit.sync.overridden?.includes(path))}<small
                    >{t("Manual override")}</small
                  >
                {:else if syncFields[path] === "source" || edit.sync.resuming?.includes(path)}<small
                    >{t("Waiting for next sync")}</small
                  >{/if}
              </span>
              <button
                type="button"
                data-sync-control={path}
                disabled={edit.sync.disabled?.includes(path)}
                on:click={() => toggle(path)}
              >
                {syncFields[path]
                  ? t("Cancel")
                  : originalLocks.includes(path)
                    ? t("Override")
                    : t("Resume sync")}
              </button>
            </div>
          {/each}
        </Fold>
        {#each Object.entries(syncFields) as [path, mode]}
          <div class="notice">
            <strong>{syncLabel(path, definitions, t)}</strong>
            <small
              >{mode === "manual"
                ? t("Override this value and stop syncing this field on save.")
                : t("Waiting for next sync")}</small
            >
          </div>
        {/each}
      {/if}
      <Fold title={t("Basic information")} expanded={true}>
        <label>{t("Name or title")}<input required maxlength="240" bind:value={d.name} /></label>
        <div class="pair">
          <label
            >{t("Type")}<select disabled={!!edit.rev} bind:value={d.kind} on:change={changeKind}
              >{#each work.includes(d.kind) ? work : kinds as k}<option value={k}>{label(k)}</option
                >{/each}</select
            ></label
          >
          <label
            >{inventory ? t("Mark as") : "Status"}<select bind:value={d.status}
              >{#each d.kind === "project" ? [...new Set([...projectStates, ...(edit.rev ? [edit.data.status] : [])].filter(Boolean))] : states ? [...new Set( [...states, ...(edit.rev ? [edit.data.status] : [])], )] : inventory ? [...new Set(["active", "maintenance", "archived", d.status].filter(Boolean))] : ["active", "open", "draft", "maintenance", "done", "archived"] as k}<option
                  value={k}>{k === "active" && inventory ? t("No special status") : label(k)}</option
                >{/each}</select
            ></label
          >
        </div>
        {#if inventory}
          <label>
            {t("Responsible")}
            <select
              data-assign
              value={d.responsible_id || ""}
              on:change={(e) => (d.responsible_id = e.currentTarget.value)}
            >
              <option value="">{t("Inherit if available")}</option>
              {#if d.responsible_id && !people?.some((person) => person.id === d.responsible_id)}
                <option value={d.responsible_id} disabled
                  >{edit.responsible?.name || d.responsible_id}{edit.responsible?.active === false
                    ? " · " + t("Inactive account")
                    : ""}</option
                >
              {/if}
              {#each people || [] as person}
                <option value={person.id}
                  >{person.name} · {person.kind === "agent" ? t("Agent") : t("Person")}</option
                >
              {/each}
            </select>
          </label>
          {#if edit.responsible?.inherited && !d.responsible_id}
            <small
              >{edit.responsible.ambiguous
                ? t("Conflicting assignments")
                : t("Inherited") + " · " + edit.responsible.name}</small
            >
          {/if}
          <small>{t("Assignments grant no access.")}</small>
        {/if}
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
      </Fold>
      {#if ["host", "system", "service"].includes(d.kind)}<Fold
          title={t("Execution")}
          expanded={reveal === "compute.state"}
          hint={label(d.compute?.type || d.kind)}><ComputeEditor bind:d {t} {label} {locks} /></Fold
        >{/if}
      {#if ["interface", "network"].includes(d.kind)}
        <Fold title={t("Interfaces")} expanded={true}>
          {#key key + d.kind}<InterfaceEditor
              {locks}
              {edges}
              {snap}
              {rows}
              bind:d
              bind:wiring
              {t}
              {label}
            />{/key}</Fold
        >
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
      {#if d.kind === "runbook"}
        <Fold title={t("Related objects")} expanded={true} hint={String(assigned.length)}>
          <label
            >{t("Attach object")}<select
              value=""
              on:change={(e) => {
                if (e.currentTarget.value) {
                  assigned = [...assigned, e.currentTarget.value];
                  assignmentsChanged = true;
                  e.currentTarget.value = "";
                }
              }}
            >
              <option value="">—</option>
              {#each rows.filter((r) => r.data.id !== d.id && !assigned.includes(r.data.id)) as r}<option
                  value={r.data.id}>{r.data.name} · {label(r.data.kind)}</option
                >{/each}
            </select></label
          >
          {#each assigned.filter((i) => snap.items[i]) as i}
            <div class="line">
              <span>{snap.items[i].data.name} · {label(snap.items[i].data.kind)}</span>
              <button
                type="button"
                class="plain"
                aria-label={t("Remove") + " " + snap.items[i].data.name}
                on:click={() => {
                  assigned = assigned.filter((id) => id !== i);
                  assignmentsChanged = true;
                }}><Icon name="X" /></button
              >
            </div>
          {/each}
          <small>{t("Attach a file after saving.")}</small>
        </Fold>
      {/if}
      <Fold
        title={t("Text and tags")}
        expanded={["document", "page", "project", "runbook", ...work].includes(d.kind)}
      >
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
      </Fold>
      {#each sections as [group, title] (group)}
        <Fold
          title={t(title)}
          expanded={!["host", "system", "service"].includes(d.kind) ||
            (!!reveal && groupOf(reveal) === group)}
        >
          {#if group === "system"}
            <SystemResources bind:d {t} {locks} />
          {/if}
          {#if group === "details"}
            {#if !edit.sync?.managed && Object.keys(d.fields).some((k) => k.startsWith("pve_"))}
              <details>
                <summary>{t("Source values · read only")}</summary>
                {#each Object.entries(d.fields).filter(([k]) => k.startsWith("pve_")) as [k, value]}
                  <div class="minor"><strong>{fieldLabel(k, definitions, t)}</strong> {value}</div>
                {/each}
              </details>
            {/if}
            {#if states}
              <datalist id="work-accounts"
                >{#each people || [] as person}<option value={"account:" + person.id}>{person.name}</option
                  >{/each}</datalist
              >
              <div class="pair">
                {#each ["assignee_ref", "waiting_on_ref"] as k}
                  <label data-field={k}
                    >{fieldLabel(k, definitions, t)}
                    <input
                      list="work-accounts"
                      placeholder="ref:team"
                      value={d.fields[k] || ""}
                      on:input={(e) => setField(k, e.currentTarget.value)}
                    />
                  </label>
                {/each}
              </div>
              <small
                >{t(
                  "Choose an account or enter a stable ref: key. Readers see the reference. Permissions stay unchanged.",
                )}</small
              >
              <label data-field="work_priority"
                >{fieldLabel("work_priority", definitions, t)}
                <select
                  value={d.fields.work_priority || ""}
                  on:change={(e) => setField("work_priority", e.currentTarget.value)}
                >
                  <option value="">—</option>
                  {#each snap.work_schema.priorities as priority}<option value={priority}
                      >{label(priority)}</option
                    >{/each}
                </select>
              </label>
            {/if}
          {/if}
          {#each fieldKeys.filter((k) => (fieldGroup(d, k) === group || (group === "system" && fieldGroup(d, k) === "date")) && (!states || !["assignee_ref", "waiting_on_ref", "work_priority"].includes(k)) && (d.kind !== "project" || !["summary", "motivation", "goal"].includes(k))) as k (k)}
            {@const locked = locks.includes("fields." + k)}
            <label data-field={k}
              >{systemLabel(d, k, definitions, t)}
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
                  ><option value="">{t("Not set")}</option><option value="http">HTTP</option><option
                    value="gatus">Gatus</option
                  ></select
                >
              {:else if ["steps", "summary", "when", "check", "rollback", "criteria", "result", "answer", "goal", "conditions", "prerequisites", "reported_addresses", "passthrough"].includes(k)}<textarea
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
                />{/if}
              {#if k === "aliases"}<small>{t("Other names for finding this object")}</small>{/if}
            </label>
          {/each}
          {#if group === "details"}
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
                {definitions[old].label} · {d.fields[old]}<button
                  type="button"
                  on:click={() => setField(old, "")}>{t("Remove value")}</button
                >
              </div>{/each}
            <div class="line">
              <input aria-label={t("Field")} placeholder={t("Additional field")} bind:value={custom} /><button
                type="button"
                on:click={addField}><Icon name="Plus" />{t("Field")}</button
              >
            </div>
          {/if}
        </Fold>
      {/each}
      {#if !["site", "interface", "uplink", "project", "runbook", "document", ...work].includes(d.kind)}
        <Fold title={t("Endpoints")} hint={String(d.endpoints.length)}>
          <datalist id="access-kinds"
            >{#each ["Web", "SSH", "API", "RDP", "MQTT", "SFTP", "VNC", "SMB"] as k}<option value={k}
              ></option>{/each}</datalist
          >
          <div class="line">
            <button
              type="button"
              on:click={() => (d.endpoints = [...d.endpoints, { id: uuid(), uri: "", scope: "unknown" }])}
              ><Icon name="Plus" />{t("Address")}</button
            >
          </div>
          {#each d.endpoints as ep, j}
            <div class="subpanel">
              <div class="pair">
                <label
                  >{t("Access type")}<input
                    list="access-kinds"
                    maxlength="64"
                    placeholder={endpointType(ep) || "Web, SSH, API…"}
                    value={ep.kind || ""}
                    on:input={(e) => {
                      ep.kind = e.currentTarget.value;
                      if (!ep.uri && schemes.includes(ep.kind.toLowerCase()))
                        ep.uri = ep.kind.toLowerCase() + "://";
                    }}
                  /></label
                >
                <label
                  >{t("Protocol")}<select
                    value={protocol(ep.uri)}
                    on:change={(e) => (ep.uri = changeProtocol(ep, e.currentTarget.value))}
                  >
                    <option value="">{t("Custom protocol")}</option>
                    {#each new Set( [...schemes, ...(protocol(ep.uri) ? [protocol(ep.uri)] : [])], ) as scheme}<option
                        value={scheme}>{scheme.toUpperCase()}</option
                      >{/each}
                  </select></label
                >
              </div>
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
        </Fold>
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
              edit = {
                data: structuredClone(d),
                rev: latest.rev,
                sync: latest.sync,
                responsible: latest.responsible,
              };
              syncFields = {};
              reveal = "";
              assigned = [
                ...new Set(
                  edges
                    .filter(
                      (e) =>
                        e.from === d.id && ["applies_to", "operations_runbook_for", "uses"].includes(e.kind),
                    )
                    .map((e) => e.to),
                ),
              ];
              assignmentsChanged = false;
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
