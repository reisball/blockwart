<script>
  import { formatTime } from "./preferences.js";
  import { onMount } from "svelte";
  import { api, problem } from "./api.js";
  import Icon from "./Icon.svelte";
  export let snap, rows, t, refresh, go, open;
  let name = "",
    base = "",
    target = "",
    entry = "",
    ca = "",
    sources = [],
    wallet = null,
    error = "",
    busy = false,
    draft = false,
    notice = "",
    interval = {},
    plans = {},
    same = false;
  $: messages = {
    source_ca: t("Invalid CA certificate. Supply the public PEM certificate only."),
    source_http: t("The API rejected the request. Check the target, token and read permissions."),
    source_network: t("No response. Check the address, connectivity, certificate chain and hostname."),
    source_nodes: t("Missing nodes. Check read permissions in Proxmox."),
    source_anchor: t("Select a site as parent for multiple nodes."),
    source_format: t("Incomplete API response. Existing inventory retained."),
    source_token: t("Store the full user@realm!token-id=secret value in the safe."),
    source_url: t("Use the base HTTPS URL without a path or credentials."),
  };
  async function load() {
    const result = await api("source", { mode: "list" });
    sources = result.sources;
    wallet = await api("safe", { mode: "list" });
    for (const src of sources) interval[src.id] = src.seconds || 900;
  }
  onMount(() => {
    load().catch((e) => (error = problem(e, t)));
  });
  async function act(mode, src = {}, args = {}) {
    if (busy) return;
    if (mode === "register" && !confirm(t("Bind the Proxmox credential to this endpoint?") + "\n" + base))
      return;
    if (
      mode === "disconnect" &&
      !confirm(t("Disconnect source? Imported records and last values will remain."))
    )
      return;
    if (
      mode === "schedule" &&
      args.seconds &&
      !confirm(t("Enable regular refreshes of known guests and nodes?"))
    )
      return;
    busy = true;
    error = notice = "";
    try {
      const r = await api("source", { mode, id: src.id, rev: src.rev, ...args, confirmed: true });
      if (mode === "preview") {
        plans[src.id] = r;
        return;
      }
      plans = {};
      if (mode === "register") {
        draft = false;
        name = base = entry = target = ca = "";
        notice = t("Registered. Preview the import now.");
      }
      if (mode === "apply") notice = t("Sync complete.");
      await load();
      await refresh();
    } catch (e) {
      error = messages[e.message] || problem(e, t);
      if (e.message === "conflict") {
        plans = {};
        await load();
      }
    } finally {
      busy = false;
    }
  }
</script>

{#if error}<p class="error">{error}</p>{/if}
{#if notice}<p class="success">{notice}</p>{/if}
<div class="duo">
  <div class="stack">
    <section class="panel content">
      <div class="line">
        <strong>{t("Connected systems")}</strong><button class="primary" on:click={() => (draft = !draft)}
          ><Icon name="Plus" />{t("Add source")}</button
        >
      </div>
      <small
        >{t("Read-only Proxmox VE access. Status and resources reflect the last successful request.")}</small
      >
      {#if wallet?.locked}<p class="notice">
          {t("Safe locked. Sync paused.")}
        </p>{/if}
      <button class="plain" disabled={busy} on:click={() => act("list")}
        ><Icon name="RefreshCw" />{t("Refresh view")}</button
      >
    </section>
    {#each sources as src}
      {@const plan = plans[src.id]}
      <section class="panel content">
        <div class="line">
          <h3>{src.name}</h3>
          <span class="badge" class:good={!!src.success && !src.error && !wallet?.locked}
            >Proxmox VE {src.version}</span
          >
        </div>
        {#if src.base}<code>{src.base}</code>{/if}
        <button class="plain" on:click={() => open(src.target)}>{snap.items[src.target]?.data.name}</button>
        <small
          >{t("Last success")} · {$formatTime(src.success)} · {src.count}
          {t("items")}</small
        >
        {#if src.error}<p class="error">
            {$formatTime(src.attempt)} · {messages[src.error] || src.error}
          </p>{/if}
        {#if src.pending}<p class="notice">
            {src.pending} · {t("Review incoming items")}
          </p>{/if}
        {#if src.own}
          <div class="line">
            <button disabled={busy || wallet?.locked} on:click={() => act("preview", src)}
              >{src.count ? t("Preview sync") : t("Preview import")}</button
            >
            <small>{src.seconds ? src.seconds + " s" : t("Manual")}</small>
          </div>
          {#if plan}
            <div class="subpanel">
              <h3>{t("Preview")} · {plan.version}</h3>
              <small
                >{t(
                  "Local notes are preserved. Missing guests retain last known facts. Verify returning IDs before applying.",
                )}</small
              >
              <label class="inline"><input type="checkbox" bind:checked={same} />{t("Show unchanged")}</label>
              {#each plan.rows.filter((r) => same || r.action !== "same") as r}
                <div class="minor">
                  <strong>{r.name}</strong> · {{
                    new: t("New"),
                    returned: t("Returned"),
                    missing: t("Missing"),
                    update: t("Changed"),
                    same: t("Unchanged"),
                  }[r.action] || r.action}
                  <small
                    >{[
                      r.key,
                      r.node,
                      r.fields?.pve_status,
                      r.fields?.pve_cpu && r.fields.pve_cpu + " CPU",
                      r.fields?.pve_ram,
                      r.fields?.pve_disk,
                    ]
                      .filter(Boolean)
                      .join(" · ")}</small
                  >
                </div>
              {:else}<p>{t("No changes.")}</p>{/each}
              <div class="chips">
                <button
                  class="primary"
                  disabled={busy}
                  on:click={() => act("apply", src, { plan: plan.plan })}>{t("Apply")}</button
                ><button on:click={() => (plans = {})}>{t("Cancel")}</button>
              </div>
            </div>
          {/if}
          {#if src.count}
            <form
              class="stack"
              on:submit|preventDefault={() => act("schedule", src, { seconds: interval[src.id] })}
            >
              <label
                >{t("Sync interval in seconds")}<input
                  type="number"
                  min="300"
                  max="604800"
                  required
                  bind:value={interval[src.id]}
                /></label
              >
              <div class="chips">
                <button disabled={busy || src.seconds === interval[src.id]}>{t("Schedule sync")}</button>
                {#if src.seconds}<button
                    type="button"
                    disabled={busy}
                    on:click={() => act("schedule", src, { seconds: 0 })}>{t("Pause")}</button
                  >{/if}
              </div>
            </form>
          {/if}
        {/if}
        <button class="plain danger" disabled={busy} on:click={() => act("disconnect", src)}
          >{t("Disconnect")}</button
        >
      </section>
    {:else}<section class="panel content">
        {t("No sources registered.")}
      </section>{/each}
  </div>
  <aside class="stack">
    {#if draft}
      <form
        class="panel content"
        on:submit|preventDefault={() =>
          act("register", {}, { provider: "proxmox", base, target, entry, name, ca })}
      >
        <h3>Proxmox VE</h3>
        <label>{t("Source name")}<input required maxlength="90" bind:value={name} /></label>
        <label
          >{t("Base URL")}<input
            type="url"
            required
            bind:value={base}
            placeholder="https://pve.example:8006"
          /></label
        >
        <label
          >{t("Host or site")}<select required bind:value={target} on:change={() => (entry = "")}
            ><option value="">{t("Choose")}</option
            >{#each rows.filter((r) => ["host", "site"].includes(r.data.kind)) as r}<option value={r.data.id}
                >{r.data.name}</option
              >{/each}</select
          ></label
        >
        <label
          >{t("Personal safe entry")}<select required bind:value={entry}
            ><option value="">{t("Choose")}</option
            >{#each (wallet?.entries || []).filter((e) => e.mine && !e.area && e.manager === snap.me.name && e.id === target) as e}<option
                value={e.entry}>{e.label}</option
              >{/each}</select
          ></label
        >
        <details>
          <summary>{t("Custom certificate authority")}</summary><label
            >CA · PEM<textarea rows="5" spellcheck="false" bind:value={ca}></textarea></label
          >
        </details>
        <button class="primary" disabled={busy || wallet?.locked}>{t("Register source")}</button>
      </form>
    {/if}
    <section class="panel content">
      <h3>{t("Preparation")}</h3>
      <ol>
        <li>
          {t("Create a host for one node or a site for a cluster.")}
        </li>
        <li>
          {t(
            "Create a personal safe entry on this object. Use a dedicated read-only Proxmox API token.",
          )}<code>user@realm!id=…</code>
        </li>
        <li>
          {t("Register, then preview. New entries inherit subtree permissions from the target.")}
        </li>
      </ol>
      <button on:click={() => go("safe", "", target)}>{t("Open local safe")}</button>
      <small
        >{t(
          "Intervals start at five minutes. New and returning guests wait for review. No automatic deletions.",
        )}</small
      >
    </section>
  </aside>
</div>
