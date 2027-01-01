<script>
  import { formatTime } from "./preferences.js";
  import { displayUnit } from "./compute.js";
  import GuestConfig from "./GuestConfig.svelte";
  export let c, t, label, open, snap, sync, name;
  $: reportedName = sync?.reported_name !== name && sync?.reported_name;
</script>

<section class="panel content">
  <div class="line">
    <strong>{label(c.type)}</strong><small
      >{[c.product, c.technology, label(c.function)].filter(Boolean).join(" · ")}</small
    >
  </div>
  {#if sync?.label || sync?.external_id || reportedName}
    <div>
      {[
        sync.label,
        sync.external_id && t("External ID") + " · " + sync.external_id,
        reportedName && t("Reported name") + " · " + reportedName,
      ]
        .filter(Boolean)
        .join(" · ")}
    </div>
  {/if}
  <div>
    {t("Runtime state")} · {label(c.state)}
    <small
      >{[
        sync ? "" : label(c.source),
        label(c.freshness),
        c.observed_at ? $formatTime(c.observed_at) : label("unknown"),
      ]
        .filter(Boolean)
        .join(" · ")}</small
    >
  </div>
  {#if sync?.missing_since}<p class="notice">{t("Missing since")} · {$formatTime(sync.missing_since)}</p>
  {:else if sync && ["stale", "missing", "paused", "disconnected"].includes(c.freshness)}<p class="notice">
      {t("Last known state. Current operation unconfirmed.")}
    </p>{/if}
  <GuestConfig part="system" config={sync?.config} {t} />
  {#each ["up", "down"] as dir}
    {@const list = c[dir]}
    {#if list.rows.length || (dir === "up" && c.type !== "physical_host")}
      <div class="line">
        <strong>{dir === "up" ? t("Runs on") : t("Workloads")}</strong><small
          >{t("Direct")} · {list.direct_count}{dir === "up" ? " · " + label(c.placement) : ""}</small
        >
      </div>
      <div class="chain">
        {#each list.rows as r}
          <div class="chain-item">
            <button class="plain" on:click={() => open(r.id)}>{r.name}</button>
            <small
              >{label(r.type)} · {r.depth === 1
                ? t("Direct")
                : t("Via") + " " + snap.items[r.via].data.name}{r.placement === "ambiguous"
                ? " · " + label(r.placement)
                : ""}</small
            >
            <small class="compute-source">{r.id}</small>
          </div>
        {/each}
      </div>
      {#if list.limited}<small>{t("Showing the first 64. Use the inventory filters for more.")}</small>{/if}
    {/if}
  {/each}
  {#if c.resources.length}
    <strong>{t("Resources")}</strong>
    {#each c.resources as r}
      <div>
        {label(r.scope)} · {label(r.metric)} · <b>{displayUnit(r)}</b>
        <small class="compute-source"
          >{snap.items[r.subject].data.name} · {r.subject} · {r.source === "manual"
            ? label(r.source)
            : snap.items[r.subject].sync?.label || t("Source observation")}
          {label(r.freshness)} · {r.observed_at ? $formatTime(r.observed_at) : label("unknown")}</small
        >
      </div>
    {/each}
    {#if !c.resources.some((r) => r.scope === "usage")}<small>{t("Usage unknown")}</small>{/if}
    {#if c.resources.some((r) => r.scope === "root_filesystem") && !c.resources.some((r) => r.scope === "datastore")}<small
        >{t("Datastore size unknown")}</small
      >{/if}
  {/if}
</section>
