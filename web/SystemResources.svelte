<script>
  import { primaryScope, byteScale, sizeUnit, cpuUnit } from "./compute.js";
  import { fieldLabel } from "./fields.js";
  export let d, t, locks;

  let units = {};
  $: type = d.compute?.type;
  $: resources = d.compute?.resources || [];
  function change(metric, fact, unit, value) {
    // Keep the chosen unit while the input is temporarily empty or fractional.
    units = { ...units, [metric]: unit };
    const next = resources.slice();
    const index = next.indexOf(fact);
    if (value === "") {
      if (index >= 0) next.splice(index, 1);
    } else {
      const row = {
        ...fact,
        scope: primaryScope(type, metric),
        metric,
        unit: metric === "cpu" ? unit : "bytes",
        value: Number(value) * (byteScale[unit] || 1),
      };
      if (index >= 0) next[index] = row;
      else next.push(row);
    }
    d.compute = { ...d.compute, resources: next };
  }
  function choose(metric, fact, unit) {
    units = { ...units, [metric]: unit };
    if (metric === "cpu" && fact) change(metric, fact, unit, fact.value);
  }
</script>

{#if primaryScope(type, "cpu")}
  {#each ["cpu", "memory", "storage"] as metric}
    {@const cpu = metric === "cpu"}
    {@const field = metric === "storage" ? "disk" : metric}
    {@const fact = resources.find((r) => r.scope === primaryScope(type, metric) && r.metric === metric)}
    {@const locked = locks.includes("resources." + metric) || locks.includes("fields." + field)}
    {@const unit =
      (!locked && units[metric]) ||
      (cpu ? fact?.unit || "count" : fact?.unit === "bytes" ? sizeUnit(fact.value) : "GiB")}
    {@const value = fact ? (cpu ? fact.value : (fact.value * byteScale[fact.unit]) / byteScale[unit]) : ""}
    <div class="pair" data-resource={metric}>
      <label
        >{cpu
          ? t("CPU count")
          : type === "platform" && metric === "storage"
            ? t("Root filesystem")
            : fieldLabel(field, {}, t)}
        <input
          type="number"
          disabled={locked}
          min="0"
          step="any"
          {value}
          on:input={(e) => change(metric, fact, unit, e.currentTarget.value)}
        />
      </label>
      <label
        >{t(cpu ? "CPU unit" : metric === "storage" ? "Unit of storage" : "Unit of memory")}
        <select disabled={locked} value={unit} on:change={(e) => choose(metric, fact, e.currentTarget.value)}>
          {#each cpu ? ["count", "vcpu", "cores", "logical_cpu"] : Object.keys(byteScale) as u}
            <option value={u}>{cpu ? cpuUnit(u, t) : u === "bytes" ? "B" : u}</option>
          {/each}
        </select>
      </label>
    </div>
  {/each}
{/if}
