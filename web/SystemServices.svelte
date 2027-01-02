<script>
  import Responsible from "./Responsible.svelte";
  import Icon from "./Icon.svelte";
  import { fieldLabel } from "./fields.js";
  export let row, rows, snap, services, open, act, t;
  let selected = "",
    choosing = false,
    expanded = false;
  $: d = row.data;
  $: candidates = rows.filter(
    (r) => r.data.kind === "service" && r.level >= 3 && !services.includes(r.data.id),
  );
  $: existing = [
    "software",
    ...(["platform", "application_container"].includes(d.compute?.type) ? [] : ["version"]),
  ].filter((k) => d.fields[k]);
  async function attach() {
    if (!selected || !candidates.some((r) => r.data.id === selected)) return;
    await act("link", {
      add: [{ kind: "runs_on", from: selected, to: d.id }],
      remove: [],
      bases: { [selected]: snap.bases[selected] },
    });
    selected = "";
    choosing = false;
  }
</script>

<section class="panel content" data-services>
  <div class="line">
    <h3>{t("Services", "group")}</h3>
    {#if candidates.length}
      <button aria-expanded={choosing} on:click={() => (choosing = !choosing)}
        ><Icon name="Plus" />{t("Link service")}</button
      >
    {/if}
  </div>
  {#if choosing && candidates.length}
    <form class="stack" on:submit|preventDefault={attach}>
      <label
        >{t("Select service")}<select required bind:value={selected}
          ><option value="">—</option>
          {#each candidates as item}<option value={item.data.id}>{item.data.name} · {item.data.id}</option
            >{/each}
        </select></label
      >
      <small
        >{t("Use a runs_on link for execution. The parent controls grouping and inherited access.")}</small
      >
      <button class="primary" disabled={!selected}>{t("Save link")}</button>
    </form>
  {/if}
  {#each services.slice(0, expanded ? undefined : 5) as id}
    {@const service = snap.items[id].data}
    <button class="plain minor line" data-service={id} on:click={() => open(id)}>
      <span
        ><strong>{service.name}</strong><Responsible
          person={snap.items[id].responsible}
          {t}
        />{#if service.fields.summary}<small>{service.fields.summary}</small>{/if}</span
      >
      {#if service.fields.version}<span class="badge">{service.fields.version}</span>{/if}
      <Icon name="ChevronRight" />
    </button>
  {:else}
    <small>{t("No direct services documented.")}</small>
  {/each}
  {#if services.length > 5}<button
      class="plain"
      aria-expanded={expanded}
      on:click={() => (expanded = !expanded)}
      >{expanded ? t("Show fewer") : t("Show more") + " · " + (services.length - 5)}</button
    >{/if}
  {#if existing.length}
    <div class="minor">
      <strong>{t("Existing software notes")}</strong>
      <dl class="field-grid">
        {#each existing as k}<div data-field={k}>
            <dt>{fieldLabel(k, snap.definitions, t)}</dt>
            <dd>{d.fields[k]}</dd>
          </div>{/each}
      </dl>
    </div>
  {/if}
</section>
