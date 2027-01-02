<script>
  import { formatTime } from "./preferences.js";
  import { displayUnit, primaryScope, cpuUnit } from "./compute.js";
  import { systemKeys, systemLabel, fieldLabel, flags } from "./fields.js";
  export let subject,
    c,
    t,
    label,
    snap,
    sync,
    showEmpty = false;
  $: d = snap.items[subject].data;
  $: system = d.kind === "system";
  $: primary = c.resources.filter(
    (r) => system && r.subject === subject && primaryScope(c.type, r.metric) === r.scope,
  );
  $: facts = systemKeys.filter(
    (k) => d.fields[k] || (showEmpty && ["os", "os_version", "cpu_model"].includes(k)),
  );
  $: extras = c.resources.filter((r) => !primary.includes(r));
  function osName(value) {
    return (
      {
        debian: "Debian",
        ubuntu: "Ubuntu",
        alpine: "Alpine Linux",
        archlinux: "Arch Linux",
        centos: "CentOS",
        fedora: "Fedora",
        opensuse: "openSUSE",
        nixos: "NixOS",
        gentoo: "Gentoo",
        devuan: "Devuan",
      }[value] || value
    );
  }
</script>

{#if system}
  <section class="panel content" data-system-information>
    <div class="line"><h3>{t("System information")}</h3></div>
    {#if !facts.length && !primary.length && !showEmpty}<small>{t("No system information recorded.")}</small
      >{/if}
    <dl class="field-grid">
      {#each ["cpu", "memory", "storage"] as metric}
        {@const key = metric === "storage" ? "disk" : metric}
        {@const records = primary.filter((r) => r.metric === metric)}
        {#each records as r}
          <div data-field={key} data-resource={metric}>
            <dt>
              {r.scope === "root_filesystem"
                ? t("Root filesystem")
                : fieldLabel(key, snap.definitions, t)}{#if metric === "cpu"}
                · {cpuUnit(r.unit, t)}{/if}
            </dt>
            <dd class="quantity">{metric === "cpu" ? r.value : displayUnit(r)}</dd>
          </div>
        {:else}
          {#if showEmpty && !d.fields[key] && primaryScope(c.type, metric)}
            <div data-field={key}>
              <dt>{fieldLabel(key, snap.definitions, t)}</dt>
              <dd class="muted">{t("Not set")}</dd>
            </div>
          {/if}
        {/each}
      {/each}
      {#each facts as k}
        {@const value = d.fields[k]}
        <div data-field={k} class:wide={k === "passthrough" || value?.length > 54}>
          <dt>{systemLabel(d, k, snap.definitions, t)}</dt>
          <dd>
            {#if !value}<span class="muted">{t("Not set")}</span>
            {:else if flags.includes(k) && ["true", "false"].includes(value)}{value === "true"
                ? t("Yes")
                : t("No")}
            {:else if k === "os" && sync?.locked?.includes("fields.os")}{osName(value)}
            {:else}{value}{/if}
          </dd>
        </div>
      {/each}
    </dl>
  </section>
{/if}
{#if extras.length}
  <section class="panel content">
    <strong>{system ? t("Additional measurements") : t("Resources")}</strong>
    {#each extras as r}
      <div class="line">
        <span>{label(r.scope)} · {label(r.metric)}</span><b>{displayUnit(r)}</b>
        {#if r.subject !== subject}<small>{snap.items[r.subject].data.name}</small>{/if}
        {#if r.observed_at}<small>{$formatTime(r.observed_at)}</small>{/if}
      </div>
    {/each}
  </section>
{/if}

<style>
  .quantity {
    font-size: 1.13rem;
    font-weight: 650;
    font-variant-numeric: tabular-nums;
  }
</style>
