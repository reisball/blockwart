<script>
  import { formatTime } from "./preferences.js";
  import { displayUnit } from "./compute.js";
  export let c, t, label, open, snap;
</script>

<section class="panel content">
  <div class="line">
    <strong>{label(c.type)}</strong><small
      >{[c.product, c.technology, label(c.function)].filter(Boolean).join(" · ")}</small
    >
  </div>
  <div>
    {t("Runtime state")} · {label(c.state)}
    <small
      >{[label(c.source), label(c.freshness), c.observed_at ? $formatTime(c.observed_at) : label("unknown")]
        .filter(Boolean)
        .join(" · ")}</small
    >
  </div>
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
          >{snap.items[r.subject].data.name} · {r.subject} · {label(r.source)}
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
