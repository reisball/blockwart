<script>
  import { formatTime } from "./preferences.js";
  import { displayUnit } from "./compute.js";
  export let subject, c, t, label, snap, sync;
  $: extras = c.resources.filter(
    (r) =>
      r.source === "manual" ||
      r.subject !== subject ||
      !sync?.locked?.includes("fields." + (r.metric === "storage" ? "disk" : r.metric)),
  );
</script>

{#if extras.length}<section class="panel content">
    <strong>{t("Resources")}</strong>
    {#each extras as r}
      <div class="line">
        <span>{label(r.scope)} · {label(r.metric)}</span><b>{displayUnit(r)}</b>
        {#if r.source !== "manual"}<small>{snap.items[r.subject].data.name}</small>{/if}
        {#if r.observed_at}<small>{$formatTime(r.observed_at)}</small>{/if}
      </div>
    {/each}
  </section>{/if}
