<script>
  export let c, t, label, open, snap;
  let shown = {};
</script>

{#each ["up", "down"] as dir}
  {@const list = c[dir]}
  {#if list.rows.length}
    <section class="panel content">
      <div class="line">
        <strong>{dir === "up" ? t("Runs on") : t("Workloads")}</strong><small
          >{list.rows.length}
          {dir === "up" && c.placement === "ambiguous" ? " · " + label(c.placement) : ""}</small
        >
      </div>
      <div class="chain">
        {#each list.rows.slice(0, shown[dir] ? undefined : 5) as r}
          <div class="chain-item">
            <button class="plain" on:click={() => open(r.id)}>{r.name}</button>
            <small
              >{label(r.type)} · {r.depth === 1
                ? t("Direct")
                : t("Via") + " " + snap.items[r.via].data.name}{r.placement === "ambiguous"
                ? " · " + label(r.placement)
                : ""}</small
            >
          </div>
        {/each}
      </div>
      {#if list.rows.length > 5}<button
          class="plain"
          aria-expanded={!!shown[dir]}
          on:click={() => (shown[dir] = !shown[dir])}
          >{shown[dir] ? t("Show fewer") : t("Show more") + " · " + (list.rows.length - 5)}</button
        >{/if}
      {#if list.limited}<small>{t("Showing the first 64. Use the inventory filters for more.")}</small>{/if}
    </section>{/if}
{/each}
