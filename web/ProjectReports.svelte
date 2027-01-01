<script>
  import { api, problem } from "./api.js";
  import Icon from "./Icon.svelte";
  export let entry,
    reports,
    t,
    canEdit,
    save,
    skill = false;
  let busy = false,
    error = "",
    picker;
  async function send(file) {
    if (!file) return;
    busy = true;
    error = "";
    try {
      if (file.size > 1024 * 1024 || !file.size) throw Error("report");
      const data = await new Promise((ok, fail) => {
        const reader = new FileReader();
        reader.onload = () => ok(reader.result.split(",")[1]);
        reader.onerror = () => fail(Error("report"));
        reader.readAsDataURL(file);
      });
      await save(entry, { report: { name: file.name, base64: data } });
    } catch (e) {
      error = problem(e, t);
    } finally {
      busy = false;
    }
  }
  async function get(id) {
    error = "";
    try {
      const data = await api("inspect", { id: entry.id, report_id: id });
      const link = document.createElement("a");
      link.download = data.name;
      link.href = URL.createObjectURL(
        new Blob([Uint8Array.from(atob(data.base64), (c) => c.charCodeAt(0))], {
          type: "application/octet-stream",
        }),
      );
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 5000);
    } catch (e) {
      error = problem(e, t);
    }
  }
</script>

{#if canEdit || reports.length}
  <div class="chips" data-reports={entry.id}>
    {#each reports as r}
      <button on:click={() => get(r.id)}><Icon name="Download" size={14} />{r.name} · {r.bytes} B</button>
      {#if canEdit}<button
          class="plain"
          aria-label={(skill ? t("Remove file") : t("Remove report")) + " " + r.name}
          on:click={() =>
            confirm(skill ? t("Remove file?") : t("Remove report?")) && save(entry, { remove_report: r.id })}
          ><Icon name="Trash2" size={14} /></button
        >{/if}
    {/each}
    {#if canEdit}
      <input
        hidden
        type="file"
        accept={skill ? undefined : ".pdf,.md,.txt,.csv,.json"}
        bind:this={picker}
        on:change={(e) => {
          send(e.currentTarget.files[0]);
          e.currentTarget.value = "";
        }}
      />
      <button
        class="plain"
        title={skill
          ? t("Upload a file up to 1 MiB. Review attachments before use.")
          : t("Choose a PDF, TXT, MD, JSON or CSV report up to 1 MiB.")}
        disabled={busy}
        on:click={() => picker.click()}
        ><Icon name="Upload" size={14} />{skill ? t("Attach file") : t("Attach report")}</button
      >
    {/if}
  </div>
{/if}
{#if error}<small role="alert" class="error">{error}</small>{/if}

<style>
  input[hidden] {
    display: none;
  }
  button {
    font-size: 12px;
    overflow-wrap: anywhere;
    white-space: normal;
  }
</style>
