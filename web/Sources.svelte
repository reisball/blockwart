<script>
  import { formatTime } from "./preferences.js";
  import { onMount } from "svelte";
  import { api, problem } from "./api.js";
  import Icon from "./Icon.svelte";
  import GuestConfig from "./GuestConfig.svelte";
  import { displayUnit } from "./compute.js";
  let options = {};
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
    separate = false,
    editing = null,
    rebind = false,
    mapping = "",
    form,
    draft = false,
    notice = "",
    interval = {},
    plans = {},
    same = false;
  let review = {};
  function candidates(items, plan, key) {
    const type = plan.rows.find((r) => r.key === key)?.type;
    return items.filter(
      (r) =>
        r.data.kind === "system" &&
        !r.sync &&
        r.data.status !== "archived" &&
        ["unknown", type].includes(r.compute?.type || "unknown"),
    );
  }
  $: messages = {
    adoption_access: t("Access differs. Review ownership and grants on both records first."),
    adoption_wallet: t("A wallet entry cannot be moved with your permissions."),
    adoption_identity: t("Check the guest type, previous source and identity before matching."),
    adoption_fields: t("Conflicting local values, links or checks. Resolve the differences before matching."),
    source_reuse: t("This URL was disconnected. Confirm a separate inventory with new identities."),
    rebind_required: t("Select a personal credential and confirm the new binding."),
    source_ca: t("Invalid CA certificate. Supply the public PEM certificate only."),
    source_http: t("The API rejected the request. Check the target, token and read permissions."),
    source_network: t("No response. Check the address, connectivity, certificate chain and hostname."),
    source_nodes: t("Missing nodes. Check read permissions in Proxmox."),
    source_anchor: t("Select a site as parent for multiple nodes."),
    source_format: t("Incomplete API response. Existing inventory retained."),
    source_token: t("Store the full user@realm!token-id=secret value in the safe."),
    source_url: t("Use the base HTTPS URL without a path or credentials."),
  };
  let loadId = 0;
  async function load() {
    const id = ++loadId;
    const result = await api("source", { mode: "list" });
    const safe = await api("safe", { mode: "list" });
    if (id !== loadId) return;
    sources = result.sources;
    wallet = safe;
    for (const src of sources) interval[src.id] = src.seconds || 900;
  }
  // Called by the existing foreground refresh. Keep drafts and unsaved intervals.
  export async function refreshStatus() {
    if (busy || !wallet) return;
    const id = loadId;
    const result = await api("source", { mode: "list" });
    if (busy || id !== loadId) return;
    const previous = new Map(sources.map((source) => [source.id, source]));
    for (const src of result.sources) {
      const old = previous.get(src.id);
      if (!old || interval[src.id] === (old.seconds || 900)) interval[src.id] = src.seconds || 900;
      if (old && old.rev !== src.rev) delete plans[src.id];
    }
    sources = result.sources;
    wallet.locked = result.safe_locked;
  }
  onMount(() => {
    load().catch((e) => (error = problem(e, t)));
  });
  async function configure(src = null) {
    separate = false;
    editing = src;
    draft = true;
    ({ name = "", base = "", ca = "", target = "" } = src || {});
    options = {
      label: "",
      show_id: true,
      show_name: false,
      cpu: true,
      memory: true,
      storage: true,
      network: false,
      reported_ips: false,
      features: false,
      devices: false,
      ...src?.options,
      os: src?.options?.os ?? src?.options?.features ?? true,
    };
    rebind = !src;
    entry = "";
    mapping = Object.entries(src?.node_hosts || {})
      .map(([k, v]) => k + "=" + v)
      .join("\n");
    await Promise.resolve();
    form?.querySelector("input")?.focus();
  }
  function replacement(v) { return v?.metric && v?.unit ? displayUnit(v) : JSON.stringify(v); }
  function submit() {
    let node_hosts = Object.create(null);
    if (snap.items[target]?.data.kind === "site") {
      for (const line of mapping.split("\n").filter((x) => x.trim())) {
        const [node, id, ...other] = line.split("=").map((x) => x.trim());
        if (!node || !id || node_hosts[node] || other.length) {
          error = t("Use one node=host ID per line.");
          return;
        }
        node_hosts[node] = id;
      }
    }
    act(editing ? "configure" : "register", editing || {}, {
      provider: "proxmox",
      base,
      target,
      entry: rebind ? entry : "",
      rebind,
      name,
      ca,
      node_hosts,
      options,
      confirm_new_source: separate,
    });
  }
  async function act(mode, src = {}, args = {}) {
    if (busy) return;
    if (
      ["register", "configure"].includes(mode) &&
      !confirm(
        rebind
          ? t("Bind the Proxmox credential to this endpoint?") + "\n" + base
          : t("Update this connection?") + "\n" + base,
      )
    )
      return;
    if (
      mode === "disconnect" &&
      !confirm(t("Disconnect source? Imported records and last values will remain."))
    )
      return;
    if (
      mode === "schedule" &&
      !args.seconds &&
      !confirm(t("Deactivate and unlock all synced fields? Their values will be kept."))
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
      if (mode === "list") {
        await load();
        await refresh();
        return;
      }
      const r = await api("source", { mode, id: src.id, rev: src.rev, ...args, confirmed: true });
      if (mode === "preview") {
        plans[src.id] = r;
        review = { ...review, [src.id]: { key: "", manual: "" } };
        return;
      }
      plans = {};
      if (["register", "configure"].includes(mode)) {
        draft = false;
        name = base = entry = target = ca = "";
        notice = t("Registered. Preview the import now.");
      }
      if (mode === "apply") notice = t("Sync complete.");
      await load();
      await refresh();
    } catch (e) {
      error = messages[e.message] || problem(e, t);
      if (e.message === "conflict" || mode === "preview" || mode === "apply") {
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
        <strong>{t("Connected systems")}</strong><button class="primary" on:click={() => configure()}
          ><Icon name="Plus" />{t("Add source")}</button
        >
      </div>
      <small
        >{t("Read-only Proxmox VE access. Status and resources reflect the last successful request.")}</small
      >
      {#if wallet?.locked}
        <div class="notice">
          {t("The safe is locked. An administrator can unlock it to resume automatic sync and enable previews.")}
          <button class="plain" on:click={() => go("safe")}>{t("Open local safe")}</button>
        </div>
      {/if}
      <button class="plain" disabled={busy} on:click={() => act("list")}
        ><Icon name="RefreshCw" />{t("Refresh view")}</button
      >
    </section>
    {#each sources as src}
      {@const plan = plans[src.id]}
      {@const schedule = src.schedule}
      <section class="panel content">
        <div class="line">
          <h3>{src.name}</h3>
          <span class="badge" class:good={!!src.success && !src.error && !wallet?.locked && !schedule.due && !src.paused && !src.review}
            >{t("API version")} · {src.version || "—"}</span
          >
        </div>
        {#if src.base}<code>{src.base}</code>{/if}
        <button class="plain" on:click={() => open(src.target)}>{snap.items[src.target]?.data.name}</button>
        <div class="source-status" data-schedule={src.id} class:blocked={!!schedule.blocked_reason}>
          {#if schedule.enabled}
            <strong>{t("Scheduled every")} {src.seconds % 60 === 0 ? src.seconds / 60 + " min" : src.seconds + " s"}</strong>
            {#if schedule.blocked_reason === "safe_locked"}
              <b>{t("Blocked by locked safe")}</b>
            {/if}
            {#if schedule.due_at !== null}
              <span>{schedule.overdue ? t("Overdue since") : t("Next run")} · {$formatTime(schedule.due_at * 1000)}</span>
            {:else if schedule.due}
              <span>{t("Due now")}</span>
            {/if}
          {:else}
            <strong>{src.paused ? t("Inactive. Preview and apply to resume.") : t("Manual")}</strong>
          {/if}
          <span>{t("Last success")} · {src.success ? $formatTime(src.success) : t("No successful sync yet")}</span>
          <small>{src.count} {t("items")}</small>
        </div>
        {#if src.error}<p class="error">
            {$formatTime(src.attempt)} · {messages[src.error] || src.error}
          </p>{/if}
        {#if src.unavailable}<p class="notice">
            {src.unavailable} · {t("Guest configuration unavailable. Check VM.Audit and connectivity.")}
          </p>{/if}
        {#if src.ip_unavailable}<p class="notice">
            {src.ip_unavailable} · {t(
              "Guest address lookup unavailable. Check guest agent, permissions and connectivity.",
            )}
          </p>{/if}
        {#if src.pending}<p class="notice">
            {src.pending} · {t("Review incoming items")}
          </p>{/if}
        <button on:click={() => configure(src)}>{t("Edit source")}</button>
        {#if src.review}<p class="notice">{t("Review changes before restarting sync.")}</p>{/if}
        <div class="line">
          <button disabled={busy || wallet?.locked} on:click={() => act("preview", src)}
            >{src.count ? t("Preview sync") : t("Preview import")}</button
          >
        </div>
        {#if plan}
          <div class="subpanel">
            <h3>{t("Preview")} · {t("API version")} {plan.version}</h3>
            <small
              >{t(
                "Local notes are preserved. Missing guests retain last known facts. Verify returning IDs before applying.",
              )}</small
            >
            {#if plan.adoptions}
              {#each plan.adoptions as match}
                <div class="notice" data-adoption>
                  <strong>{match.key} → {snap.items[match.survivor]?.data.name} · {match.survivor}</strong>
                  <p>{t("Keep manual ID, parent and access. Confirm the guest identity before applying.")}</p>
                  {#if match.archived}<p>{t("Archive duplicate")} · {match.archived}</p>{/if}
                  <small
                    >{t("Credential references")} · {match.references} · {t("Wallet entries")} · {match.wallet_entries}</small
                  >
                  {#each match.links as link}<small
                      >{snap.items[link.from]?.data.name} → {snap.items[link.to]?.data.name} · {link.kind} · {link.action ===
                      "keep_revision"
                        ? t("Keep pinned revision")
                        : link.action === "refresh"
                          ? t("Refresh placement")
                          : t("Redirect link")}</small
                    >{/each}
                  {#each match.children as id}<small>{t("Move child")} · {snap.items[id]?.data.name}</small
                    >{/each}
                  {#each match.schedules as key}<small>{t("Keep schedule")} · {key}</small>{/each}
                </div>
              {/each}
            {:else if plan.rows.some((r) => r.type && r.type !== "platform" && !r.review_identity)}
              <details class="minor">
                <summary>{t("Match an existing guest")}</summary>
                <label
                  >{t("Discovered guest")}<select
                    disabled={busy}
                    value={review[src.id].key}
                    on:change={(e) => (review[src.id] = { key: e.currentTarget.value, manual: "" })}
                  >
                    <option value="">—</option>
                    {#each plan.rows.filter((r) => r.type && r.type !== "platform" && !r.review_identity) as r}
                      <option value={r.key}>{r.name} · {r.key} · {r.node}</option>
                    {/each}
                  </select></label
                >
                {#if review[src.id].key}
                  <label
                    >{t("Keep manual record")}<select
                      disabled={busy}
                      value={review[src.id].manual}
                      on:change={(e) => (review[src.id].manual = e.currentTarget.value)}
                    >
                      <option value="">—</option>
                      {#each candidates(rows, plan, review[src.id].key) as r}
                        <option value={r.data.id}>{r.data.name} · {r.data.id}</option>
                      {/each}
                    </select></label
                  >
                  <button
                    disabled={busy || !review[src.id].manual}
                    on:click={() =>
                      act("preview", src, { adopt: { [review[src.id].key]: review[src.id].manual } })}
                    >{t("Review match")}</button
                  >
                {/if}
              </details>
            {/if}
            <label class="inline"><input type="checkbox" bind:checked={same} />{t("Show unchanged")}</label>
            {#each plan.rows.filter((r) => same || r.action !== "same") as r}
              <div class="minor">
                <strong>{r.name}</strong> · {{
                  classify: t("Classify"),
                  conflict: t("Placement conflict"),
                  new: t("New"),
                  returned: t("Returned"),
                  missing: t("Missing"),
                  update: t("Changed"),
                  same: t("Unchanged"),
                }[r.action] || r.action}
                <small
                  >{[
                    r.key,
                    r.type,
                    r.previous !== r.to ? (r.previous || "—") + " → " + (r.to || "—") : "",
                    r.node,
                    r.sample?.state,
                    ...(r.sample?.resources || []).map(
                      (fact) =>
                        ({ cpu: "CPU", memory: t("Memory"), storage: t("Storage") })[fact.metric] +
                        " " +
                        displayUnit(fact),
                    ),
                  ]
                    .filter(Boolean)
                    .join(" · ")}</small
                >
                {#each r.replace || [] as change}<div class="notice">
                    {t("Replace local values")} · {change.object} · {change.path} · {replacement(change.before)} → {replacement(change.after)}
                  </div>{/each}
                <GuestConfig config={r.sample?.config} reported={r.sample?.reported_network} {t} />
              </div>
            {:else}<p>{t("No changes.")}</p>{/each}
            <div class="chips">
              <button
                class="primary"
                disabled={busy || wallet?.locked || !!review[src.id]?.key || plan.rows.some((r) => r.conflict)}
                on:click={() =>
                  act("apply", src, {
                    plan: plan.plan,
                    adopt: plan.adoptions
                      ? Object.fromEntries(plan.adoptions.map((x) => [x.key, x.survivor]))
                      : undefined,
                  })}>{src.paused ? t("Resume and apply") : t("Apply")}</button
              ><button on:click={() => (plans = {})}>{t("Cancel")}</button>
            </div>
          </div>
        {/if}
        {#if src.count && !src.paused}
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
              <button disabled={busy || src.review || src.seconds === interval[src.id]}
                >{t("Schedule sync")}</button
              >
              <button type="button" disabled={busy} on:click={() => act("schedule", src, { seconds: 0 })}
                >{t("Deactivate")}</button
              >
            </div>
          </form>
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
      <form class="panel content" bind:this={form} on:submit|preventDefault={submit}>
        <h3>{editing ? t("Edit source") : t("Add source")} · Proxmox</h3>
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
        {#if snap.items[target]?.data.kind === "site"}
          <label
            >{t("Node mapping")}<textarea bind:value={mapping} placeholder="node=host-id" rows="3"
            ></textarea></label
          >
          <small>{t("Use one node=host ID per line.")}</small>
          {#each rows.filter((r) => r.data.kind === "host") as host}<small
              >{host.data.name} · {host.data.id}</small
            >{/each}
        {/if}
        {#if editing}
          <label class="inline"
            ><input type="checkbox" bind:checked={rebind} />{t("Bind my own credential")}</label
          >
          <small
            >{t(
              "Changing the URL, CA or target requires a new binding. Existing catalog parents stay unchanged.",
            )}</small
          >
        {/if}
        {#if rebind}<label
            >{t("Personal safe entry")}<select required bind:value={entry}
              ><option value="">{t("Choose")}</option
              >{#each (wallet?.entries || []).filter((e) => e.mine && !e.area && e.manager === snap.me.name && e.id === target) as e}<option
                  value={e.entry}>{e.label}</option
                >{/each}</select
            ></label
          >
        {/if}
        <details>
          <summary>{t("Custom certificate authority")}</summary><label
            >CA · PEM<textarea rows="5" spellcheck="false" bind:value={ca}></textarea></label
          >
        </details>
        <div class="subpanel stack">
          <strong>{t("Imported data")}</strong>
          <label>{t("Object label (optional)")}<input maxlength="90" bind:value={options.label} /></label>
          <small
            >{t(
              "Selected values are locked after sync. Deselect to keep a value and edit it locally.",
            )}</small
          >
          <label class="inline"
            ><input type="checkbox" bind:checked={options.show_id} />{t("Show external ID")}</label
          >
          <label class="inline"
            ><input type="checkbox" bind:checked={options.show_name} />{t("Track source name changes")}</label
          >
          <label class="inline"
            ><input type="checkbox" bind:checked={options.cpu} />{t("CPU allocation or capacity")}</label
          >
          <label class="inline"><input type="checkbox" bind:checked={options.memory} />{t("Memory")}</label>
          <label class="inline"><input type="checkbox" bind:checked={options.storage} />{t("Storage")}</label>
          <strong>{t("Guest configuration")}</strong>
          <label class="inline"><input type="checkbox" bind:checked={options.os} />{t("Configured OS type")}</label>
          <label class="inline"
            ><input type="checkbox" bind:checked={options.network} />{t(
              "Interfaces and configured IPs",
            )}</label
          >
          <label class="inline"
            ><input type="checkbox" bind:checked={options.features} />{t(
              "Privilege, nesting and boot settings",
            )}</label
          >
          <label class="inline"
            ><input type="checkbox" bind:checked={options.devices} />{t("PCI and device passthrough")}</label
          >
          <small
            >{t(
              "Object readers can see selected details. Guest settings require VM.Audit and one extra request per guest.",
            )}</small
          >
          <label class="inline"
            ><input type="checkbox" bind:checked={options.reported_ips} />{t(
              "Read addresses from running guests",
            )}</label
          >
          <small
            >{t(
              "One more read per running guest. LXC requires VM.Audit. VMs require the QEMU Guest Agent and VM.GuestAgent.Audit.",
            )}</small
          >
          {#if editing}<small
              >{t(
                "Clearing a selection removes its current values on save. New selections take effect at the next sync.",
              )}</small
            >{/if}
        </div>
        {#if !editing && (separate || error === messages.source_reuse)}<label class="inline"
            ><input type="checkbox" bind:checked={separate} />{messages.source_reuse}</label
          >{/if}
        <button class="primary" disabled={busy || (rebind && wallet?.locked)}
          >{editing ? t("Save") : t("Register source")}</button
        >
        <button type="button" on:click={() => (draft = false)}>{t("Cancel")}</button>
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
      {#if !wallet?.locked}<button on:click={() => go("safe", "", target)}>{t("Open local safe")}</button>{/if}
      <small
        >{t(
          "Intervals start at five minutes. New and returning guests wait for review. No automatic deletions.",
        )}</small
      >
    </section>
  </aside>
</div>

<style>
  .source-status {
    display: grid;
    gap: 5px;
    background: var(--bg);
    color: var(--muted);
    padding: 12px 14px;
    border-radius: 9px;
    border-left: 3px solid var(--line);
    font-size: 13px;
  }
  .source-status strong { color: var(--ink); }
  .source-status.blocked { border-left-color: #cb8b27; }
  .source-status b { color: var(--ink); }
</style>
