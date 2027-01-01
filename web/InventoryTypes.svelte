<script>
  import { inventoryKinds } from "./api.js";
  export let t, label, selected;
  let choices;
  function close(event) {
    if (event.key === "Escape" && choices.open) {
      event.stopPropagation();
      choices.open = false;
      choices.querySelector("summary").focus();
    }
  }
</script>

<svelte:window
  on:click={(e) => {
    if (choices && !choices.contains(e.target)) choices.open = false;
  }}
  on:keydown={close}
/>
<details class="type-picker" bind:this={choices}>
  <summary>{selected.length ? selected.map(label).join(" · ") : t("All types")}</summary>
  <div class="type-options">
    <button class="plain" type="button" on:click={() => (selected = [])}>{t("All types")}</button>
    {#each inventoryKinds as k}
      <label class="inline"><input type="checkbox" value={k} bind:group={selected} />{label(k)}</label>
    {/each}
  </div>
</details>
