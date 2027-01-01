<script>
  import Icon from "./Icon.svelte";
  import Preferences from "./Preferences.svelte";
  import { lang, translator } from "./preferences.js";
  $: t = $translator;
  $: guide = document.getElementById("agent-start-" + $lang).textContent.trim();
  let copied = "";
  async function copy() {
    try {
      await navigator.clipboard.writeText(guide);
      copied = guide;
    } catch {
      document.getSelection().selectAllChildren(document.getElementById("agent-instructions"));
    }
  }
</script>

<main class="welcome">
  <div class="guide">
    <div class="line">
      <div class="brand"><img src="/plattenblick.svg" alt="" width="40" height="40" />Blockwart</div>
      <Preferences />
    </div>
    <section class="panel setup-body stack">
      <a href="/">{t("Open catalog")}</a>
      <h1>{t("Set up with an agent")}</h1>
      <p>{t("Your local agent can read this guide at this URL. You can also copy the instructions.")}</p>
      <button class="primary" on:click={copy}
        ><Icon name="Copy" />{copied === guide ? t("Copied") : t("Copy instructions")}</button
      >
      <a href="/SKILL.md" download="SKILL.md"
        ><Icon name="Download" size={16} /> {t("Download Blockwart skill")}</a
      >
      <div id="agent-instructions" class="stack">
        {#each guide.split("\n\n") as block}
          {#if block.startsWith("## ")}<h2>{block.slice(3)}</h2>
          {:else if block.startsWith("    ")}<code>{block.trim()}</code>
          {:else if !block.startsWith("# ")}<p>{block}</p>{/if}
        {/each}
      </div>
    </section>
  </div>
</main>
