<script>
  import { lang, theme, appearance, translator, languages } from "./preferences.js";
  import Icon from "./Icon.svelte";
  export let compact = false;
  export let settings = false;
  $: nextLocale = $lang === "de" ? "en" : "de";
  $: nextTheme = $theme === "dark" ? "light" : "dark";
  $: action = nextTheme === "light" ? $translator("Light mode") : $translator("Dark mode");
</script>

{#if settings}
  <section class="panel content">
    <h2>{$translator("Language and appearance")}</h2>
    <label
      >{$translator("Language")}
      <select aria-label={$translator("Language")} bind:value={$lang}>
        {#each Object.entries(languages) as [id, name]}<option value={id} lang={id}>{name}</option>{/each}
      </select>
    </label>
    <label
      >{$translator("Appearance")}
      <select aria-label={$translator("Appearance")} bind:value={$appearance}>
        <option value="system">{$translator("Use device settings")}</option>
        <option value="light">{$translator("Light mode")}</option>
        <option value="dark">{$translator("Dark mode")}</option>
      </select>
    </label>
    <small>{$translator("Saved in this browser, including on the sign-in screen.")}</small>
  </section>
{:else}
  <div class="preferences">
    <button
      class="plain"
      class:compact
      type="button"
      lang={nextLocale}
      title={languages[nextLocale]}
      aria-label={languages[nextLocale]}
      on:click={() => ($lang = nextLocale)}
    >
      {#if !compact}<Icon name="Globe" size={16} />{/if}
      {compact ? nextLocale.toUpperCase() : languages[nextLocale]}
    </button>
    <button
      class="plain"
      type="button"
      title={action}
      aria-label={action}
      on:click={() => ($appearance = nextTheme)}
    >
      <Icon name={nextTheme === "dark" ? "Moon" : "Sun"} size={18} />
    </button>
  </div>
{/if}

<style>
  .preferences {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    flex: none;
  }
  .preferences button {
    padding: 0 9px;
    gap: 6px;
    min-width: 36px;
    min-height: 38px;
  }
  .preferences button.compact {
    font-size: 13px;
    font-weight: 650;
  }
</style>
