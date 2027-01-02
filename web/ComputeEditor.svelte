<script>
  import { types, states, primaryScope } from "./compute.js";
  export let d, t, label, locks;
  $: type =
    d.kind === "host" ? "physical_host" : d.kind === "service" ? "service" : d.compute?.type || "unknown";
  $: scopes =
    d.kind === "system"
      ? type === "platform"
        ? ["datastore", "usage"]
        : ["usage"]
      : type === "physical_host"
        ? ["installed", "usage"]
        : type === "platform"
          ? ["capacity", "root_filesystem", "datastore", "usage"]
          : ["vm", "system_container", "application_container"].includes(type)
            ? ["allocation", "usage"]
            : ["usage"];
  function change(key, value) {
    d.compute = { ...d.compute, [key]: value };
    if (key === "type" && value !== "platform") delete d.compute.function;
  }
  function add() {
    change("resources", [
      ...(d.compute?.resources || []),
      { metric: "memory", value: 0, unit: "GiB", scope: d.kind === "system" ? "usage" : scopes[0] },
    ]);
  }
</script>

<div class="subpanel">
  {#if d.kind === "system"}
    <label
      >{t("Compute type")}<select
        disabled={locks.includes("compute.type")}
        value={type}
        on:change={(e) => change("type", e.target.value)}
      >
        {#each types.filter((k) => !["physical_host", "service"].includes(k)) as k}<option value={k}
            >{label(k)}</option
          >{/each}
      </select></label
    >
  {/if}
  {#if type === "platform"}
    <label
      >{t("Platform function")}<select
        value={d.compute?.function || ""}
        on:change={(e) => change("function", e.target.value)}
      >
        <option value="">—</option>{#each ["virtualization", "container_runtime", "other"] as k}<option
            value={k}>{label(k)}</option
          >{/each}</select
      ></label
    >
  {/if}
  <div class="pair">
    <label
      >{t("Technology")}<input
        maxlength="96"
        value={d.compute?.technology || ""}
        on:input={(e) => change("technology", e.target.value)}
      /></label
    >
    <label
      >{t("Product")}<input
        maxlength="120"
        value={d.compute?.product || ""}
        on:input={(e) => change("product", e.target.value)}
      /></label
    >
  </div>

  <label data-sync-path="compute.state"
    >{t("Runtime state")}<select
      disabled={locks.includes("compute.state")}
      value={d.compute?.state || ""}
      on:change={(e) => change("state", e.target.value)}
    >
      <option value="">—</option>{#each states as k}<option value={k}>{label(k)}</option>{/each}</select
    ></label
  >
  <small>{t("Use a runs_on link for execution. The parent controls grouping and inherited access.")}</small>
  {#each d.compute?.resources || [] as fact, i}
    {#if d.kind !== "system" || fact.scope !== primaryScope(type, fact.metric) || d.compute.resources.findIndex((r) => r.metric === fact.metric && r.scope === fact.scope) !== i}
      <div class="compute-controls">
        <label
          >{t("Scope")}<select required bind:value={fact.scope}
            >{#each [...new Set([fact.scope, ...scopes])] as k}<option value={k}>{label(k)}</option
              >{/each}</select
          ></label
        >
        <label
          >{t("Metric")}<select
            required
            bind:value={fact.metric}
            on:change={(e) => (fact.unit = e.target.value === "cpu" ? "cores" : "GiB")}
            >{#each ["memory", "storage", "cpu"] as k}<option value={k}>{label(k)}</option>{/each}</select
          ></label
        >
        <label
          >{t("Value")}<input
            disabled={locks.includes("resources." + fact.metric) &&
              fact.scope === primaryScope(type, fact.metric)}
            type="number"
            min="0"
            step="any"
            required
            bind:value={fact.value}
          /></label
        >
        <label
          >{t("Unit")}<select required bind:value={fact.unit}
            >{#each fact.metric === "cpu" ? ["count", "cores", "logical_cpu", "vcpu", "percent"] : ["bytes", "GiB"] as k}<option
                value={k}>{k}</option
              >{/each}</select
          ></label
        >
        <button
          type="button"
          on:click={() =>
            change(
              "resources",
              d.compute.resources.filter((_, j) => j !== i),
            )}>{t("Remove")}</button
        >
      </div>{/if}
  {/each}
  <button type="button" on:click={add}>{t("Add resource")}</button>
</div>
