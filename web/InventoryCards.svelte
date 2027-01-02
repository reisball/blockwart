<script>
  import { inventoryKinds, icon } from "./api.js";
  import Icon from "./Icon.svelte";
  export let uid, rows, t, label, selected;
  const defaults = ["host", "device", "network", "service"];
  const options = [...defaults, ...inventoryKinds.filter((k) => !defaults.includes(k))];
  const groups = {
    interface: "Interfaces",
    uplink: "Uplinks",
    host: "Hosts",
    device: "Devices",
    network: "Networks",
    service: "Services",
    system: "Systems",
    component: "Components",
    site: "Sites",
    credential: "Credential references",
  };
  const key = "bwInventoryCards:" + uid;
  function load() {
    try {
      const saved = JSON.parse(localStorage.getItem(key));
      if (Array.isArray(saved)) return options.filter((k) => saved.includes(k));
    } catch {}
    return defaults;
  }
  let cards = load(),
    failed = false;
  function toggle(type) {
    cards = options.filter((k) => (k === type ? !cards.includes(k) : cards.includes(k)));
    try {
      localStorage.setItem(key, JSON.stringify(cards));
      failed = false;
    } catch {
      failed = true;
    }
  }
</script>

<details class="quick-settings">
  <summary><Icon name="SlidersHorizontal" size={15} />{t("Customize cards")}</summary>
  <div class="type-options">
    {#each options as k}
      <label class="inline"
        ><input type="checkbox" checked={cards.includes(k)} on:change={() => toggle(k)} />{label(k)}</label
      >
    {/each}
  </div>
  <small>{failed ? t("Unable to save in this browser.") : t("Saved for your account in this browser.")}</small
  >
</details>
{#if cards.length}
  <div class="summary">
    {#each cards as k (k)}
      {@const active = selected.includes(k)}
      <button
        data-card={k}
        aria-pressed={active}
        class:selected={active}
        on:click={() => (selected = active ? selected.filter((type) => type !== k) : [...selected, k])}
      >
        <b class="tile"><Icon name={icon[k]} size={21} /></b>
        <span
          ><small>{t(groups[k], "group")}</small><strong
            >{rows.filter((r) => r.data.kind === k && r.data.status !== "archived").length}</strong
          ></span
        >
      </button>
    {/each}
  </div>
{/if}
