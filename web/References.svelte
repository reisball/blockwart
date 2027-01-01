<script>
  import { api, problem, uuid } from "./api.js";
  export let row, snap, t, access, load, showSafe;
  let edit = null,
    users = [],
    error = "",
    busy = false;
  const stores = {
    credential_safe: "Credential Safe",
    vaultwarden: "Vaultwarden",
    openbao: "OpenBao",
    other: "Extern",
  };
  const methods = {
    ssh_public_key: "SSH Public Key",
    certificate: "TLS / X.509",
    api: "API",
    login: "Login",
    other: "Extern",
  };
  async function begin(r) {
    error = "";
    try {
      if (snap.me.admin) users = (await api("accounts")).filter((u) => u.active);
      edit = r
        ? { reference: r.id, rev: r.rev, store: r.store, method: r.method, locator: r.locator }
        : { rev: 0, principal: snap.me.id, store: "vaultwarden", method: "login", locator: "" };
    } catch (e) {
      error = problem(e, t);
    }
  }
  async function save(params) {
    busy = true;
    error = "";
    try {
      await api("reference", { id: row.data.id, key: uuid(), ...params });
      edit = null;
      await load();
    } catch (e) {
      error = problem(e, t);
    } finally {
      busy = false;
    }
  }
</script>

<section class="panel content">
  <h3>{t("Credentials & references")}</h3>
  {#if error}<p class="error">{error}</p>{/if}
  {#if !access.documented}<small>{t("No personal access documented.")}</small>{/if}
  {#each access.local as e}<div class="minor">
      <strong>{e.label}</strong><small>{t("Local safe")} · v{e.rev}</small>
    </div>{/each}
  {#each access.own as r}<div class="minor">
      <strong>{stores[r.store]} · {methods[r.method]}</strong><code>{r.locator}</code>
      {#if row.level >= 3}<div class="chips">
          <button class="plain" on:click={() => begin(r)}>{t("Modify")}</button>
          <button
            class="plain danger"
            on:click={() => {
              if (confirm(t("Remove reference only?"))) save({ reference: r.id, rev: r.rev, remove: true });
            }}>{t("Remove")}</button
          >
        </div>{/if}
    </div>{/each}
  {#each access.others as name}<small>{name} · {t("Credential documented")}</small>{/each}
  <button on:click={() => showSafe(row.data.id)}>{t("Local safe")}</button>
  {#if row.level >= 3 && !edit}<button on:click={() => begin(null)}>{t("Add reference")}</button>{/if}
  {#if edit}
    <form class="stack" on:submit|preventDefault={() => save(edit)}>
      {#if snap.me.admin && !edit.reference}<label
          >{t("For account")}<select bind:value={edit.principal}
            >{#each users as u}<option value={u.id}>{u.name}</option>{/each}</select
          ></label
        >{/if}
      <label
        >{t("Store")}<select bind:value={edit.store}
          >{#each Object.entries(stores) as [k, name]}<option value={k}>{name}</option>{/each}</select
        ></label
      >
      <label
        >{t("Method")}<select bind:value={edit.method}
          >{#each Object.entries(methods) as [k, name]}<option value={k}>{name}</option>{/each}</select
        ></label
      >
      <label
        >{t("Item ID or path")}<input
          required
          maxlength="240"
          autocomplete="off"
          bind:value={edit.locator}
        /></label
      >
      <small
        >{t(
          "Only the selected account sees the locator here. Do not enter passwords, tokens or keys.",
        )}</small
      >
      <button class="primary" disabled={busy}>{t("Save reference")}</button><button
        type="button"
        on:click={() => (edit = null)}>{t("Cancel")}</button
      >
    </form>{/if}
</section>
