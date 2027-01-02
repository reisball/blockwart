<script>
  import Icon from "./Icon.svelte";
  import { inventoryKinds } from "./api.js";
  import { states, types } from "./compute.js";
  export let rows,
    t,
    label,
    count,
    expanded,
    selected,
    runtime,
    computeType,
    tech,
    status,
    execution,
    recursive,
    q;
  let toggle;
  $: hosts = rows.filter((r) => ["host", "system"].includes(r.data.kind));
  $: technologies = [...new Set(rows.map((r) => r.compute?.technology).filter(Boolean))].sort();
  $: host = hosts.find((r) => r.data.id === execution);
  function clearHost() {
    execution = "";
    recursive = false;
  }
  function reset() {
    selected = [];
    q = runtime = computeType = tech = status = "";
    clearHost();
    toggle.focus();
  }
  function escape(e) {
    if (expanded && e.key === "Escape") {
      e.stopPropagation();
      expanded = false;
      toggle.focus();
    }
  }
  $: active = [
    ...(q ? [[t("Search"), q, () => (q = "")]] : []),
    ...selected.map((k) => [
      t("Object type"),
      label(k),
      () => (selected = selected.filter((item) => item !== k)),
    ]),
    runtime && [t("Runtime state"), label(runtime), () => (runtime = "")],
    computeType && [t("Compute type"), label(computeType), () => (computeType = "")],
    tech && [t("Technology"), tech, () => (tech = "")],
    status && [t("Special marking"), label(status), () => (status = "")],
    execution && [t("Execution host"), host?.data.name || t("Unknown"), clearHost],
    execution && recursive && [t("Execution host"), t("Include nested workloads"), () => (recursive = false)],
  ].filter(Boolean);
</script>

<section class="inventory-filters panel" aria-label={t("Inventory filters")} on:keydown={escape}>
  <div class="filter-bar">
    <button
      class="plain"
      bind:this={toggle}
      type="button"
      aria-expanded={expanded}
      aria-controls="inventory-options"
      on:click={() => (expanded = !expanded)}
    >
      <Icon name="SlidersHorizontal" size={16} />{t("Filters")}<i class:turned={expanded}
        ><Icon name="ChevronRight" size={15} /></i
      >
    </button>
    <small aria-live="polite">{t("Results")} · {count}</small>
    {#if active.length}<button class="plain reset" type="button" on:click={reset}>{t("Reset all")}</button
      >{/if}
  </div>
  {#if active.length}
    <div class="applied">
      {#each active as [field, value, remove]}
        <button
          type="button"
          title={field + " · " + value}
          aria-label={t("Remove filter") + " · " + field + " · " + value}
          on:click={() => {
            remove();
            toggle.focus();
          }}><span>{value}</span><Icon name="X" size={13} /></button
        >
      {/each}
    </div>
  {/if}
  <div class="fold" class:expanded inert={!expanded} id="inventory-options">
    <div>
      <div class="options">
        <div class="type-options" role="group" aria-label={t("Object type")}>
          <button type="button" class="plain" aria-pressed={!selected.length} on:click={() => (selected = [])}
            >{t("All types")}</button
          >
          {#each inventoryKinds as k}
            <label class="inline"><input type="checkbox" value={k} bind:group={selected} />{label(k)}</label>
          {/each}
        </div>
        <div class="criteria">
          <label
            >{t("Runtime state")}<select bind:value={runtime}>
              <option value="">{t("Any")}</option>{#each states as k}<option value={k}>{label(k)}</option
                >{/each}
            </select></label
          >
          <label
            >{t("Compute type")}<select bind:value={computeType}>
              <option value="">{t("Any")}</option>{#each types as k}<option value={k}>{label(k)}</option
                >{/each}
            </select></label
          >
          <label
            >{t("Technology")}<select bind:value={tech}>
              <option value="">{t("Any")}</option>{#each technologies as k}<option value={k}>{k}</option
                >{/each}
            </select></label
          >
          <label
            >{t("Special marking")}<select bind:value={status}>
              <option value="">{t("Except archived")}</option>{#each ["maintenance", "archived"] as k}<option
                  value={k}>{label(k)}</option
                >{/each}
            </select></label
          >
          <label
            >{t("Execution host")}<select
              bind:value={execution}
              on:change={(event) => {
                if (!event.currentTarget.value) recursive = false;
              }}
            >
              <option value="">{t("Any")}</option>
              {#each hosts as r}<option value={r.data.id}>{r.data.name} · {r.data.id}</option>{/each}
            </select></label
          >
          {#if execution}<label class="inline"
              ><input type="checkbox" bind:checked={recursive} />{t("Include nested workloads")}</label
            >{/if}
        </div>
      </div>
    </div>
  </div>
</section>

<style>
  .inventory-filters {
    margin-bottom: 16px;
    min-width: 0;
  }
  .filter-bar,
  .applied {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
    padding: 6px 10px;
  }
  .filter-bar button {
    min-height: 34px;
    padding: 5px 8px;
  }
  .filter-bar i {
    display: flex;
    transition: transform var(--motion);
  }
  .filter-bar .turned {
    transform: rotate(90deg);
  }
  .reset {
    margin-left: auto;
    color: var(--teal);
  }
  .applied {
    padding: 0 16px 12px;
  }
  .applied button {
    max-width: 100%;
    font-size: 12px;
    background: var(--soft);
    color: var(--teal);
    min-height: 30px;
    padding: 5px 9px;
    border: 0;
  }
  .applied span {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .options {
    padding: 8px 16px 16px;
    border-top: 1px solid var(--line);
  }
  .criteria {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(158px, 100%), 1fr));
    align-items: end;
    gap: 12px;
    margin-top: 8px;
  }
  select {
    min-width: 0;
    width: 100%;
  }
  @media (max-width: 500px) {
    .type-options {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 0 6px;
    }
    .type-options label {
      overflow-wrap: anywhere;
      font-size: 12px;
    }
    .type-options input {
      flex: none;
    }
    .filter-bar {
      gap: 3px;
      padding-inline: 5px;
    }
    .filter-bar button,
    .filter-bar small {
      font-size: 12px;
    }
  }
</style>
