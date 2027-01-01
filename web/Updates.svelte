<script>
  import { api } from "./api.js";
  import { onMount } from "svelte";
  import Icon from "./Icon.svelte";
  export let t;
  let installed = "",
    busy = false,
    release,
    failed = false;
  onMount(() => {
    api("build")
      .then((data) => (installed = data.version))
      .catch(() => (failed = true));
  });
  async function check() {
    busy = true;
    failed = false;
    release = null;
    try {
      release = await api("updates");
      installed = release.installed;
    } catch {
      failed = true;
    } finally {
      busy = false;
    }
  }
</script>

<section class="panel content" data-updates>
  <h2>{t("Software updates")}</h2>
  <div class="line">
    <strong>Blockwart</strong><span class="badge">{t("Installed version")} · {installed || "…"}</span>
  </div>
  <small>{t("Checks GitHub on request. Only an operator on the host can install updates.")}</small>
  <button type="button" disabled={busy} on:click={check}
    ><Icon name="RefreshCw" />{busy ? t("Checking…") : t("Check for updates")}</button
  >
  <div aria-live="polite">
    {#if failed}
      <p class="error">{t("Update check failed. Try again later.")}</p>
    {:else if release?.state === "unavailable"}
      <p>{t("No compatible stable package has been published.")}</p>
    {:else if release}
      {#if release.state === "available"}
        <strong>{t("Update available")} · {release.available}</strong>
      {:else}
        <p>{t("Blockwart is up to date.")}</p>
      {/if}
      <details>
        <summary>{t("Release notes")} · {release.available}</summary>
        <p class="notes">{release.notes}</p>
        <a href={release.link} target="_blank" rel="noopener noreferrer">{t("View release on GitHub")}</a>
      </details>
    {/if}
  </div>
  <details>
    <summary>{t("How to update")}</summary>
    <p>
      {t(
        "In the installation directory, run the command as the installation owner. Expect a short interruption. Sign in again and unlock the safe afterwards.",
      )}
    </p>
    <p>Linux · <code>./blockwart update</code></p>
    <p>systemd · <code>sudo /opt/blockwart/blockwart update</code></p>
    <p>Windows · <code>.\Update.ps1</code></p>
  </details>
</section>

<style>
  section,
  details,
  .line {
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .notes,
  code {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  summary {
    cursor: pointer;
    color: var(--teal);
  }
</style>
