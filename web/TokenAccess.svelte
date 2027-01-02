<script>
  import { lang } from "./api.js";
  export let token, account, t, busy, issueToken;
  $: agent = account.kind === "agent";
  $: whole = account.role === "editor" || account.role === "admin";
  $: editing = token.mode === "write" || token.mode === "full";
  $: schema = token.mode === "schema";
</script>

<div class="subpanel">
  <label>
    {t("Token name")}
    <input
      required
      maxlength="80"
      placeholder={t("e.g. MCP Desktop")}
      disabled={token.adjust}
      bind:value={token.label}
    />
  </label>
  <label>
    {t("Token permission")}
    <select
      bind:value={token.mode}
      on:change={(event) => {
        token.confirmed = false;
        if (event.currentTarget.value === "schema") token.safe = false;
      }}
    >
      <option value="read">{t("Read only")}</option>
      <option value="write">{t("Edit within account permissions")}</option>
      {#if account.schema}<option value="schema">{t("Read and add optional fields")}</option>{/if}
      {#if account.role === "admin"}<option value="full">{t("Full access (admin)")}</option>{/if}
    </select>
  </label>
  <div class={token.mode === "full" ? "error" : "notice"} aria-live="polite" data-token-access>
    {#if token.mode === "full"}
      {t(
        "Can read, modify, import, export and delete all data, manage accounts and tokens, and grant rights. Enable OpenBao separately above.",
      )}
    {:else if schema}
      {t(
        "Can read visible objects and add optional fields for everyone. Cannot edit objects or access the safe.",
      )}
    {:else if !editing}
      {whole
        ? t("This token can read all objects. It cannot edit them or administer accounts.")
        : t("This token can only read objects visible to the account, even where editing is allowed.")}
    {:else if whole}
      {t("This token can read, create and edit all objects. It cannot administer accounts.")}
    {:else}
      {t("This token can only make changes where the account has permission. It cannot administer accounts.")}
    {/if}
  </div>
  {#if token.mode === "full"}
    <label class="inline"
      ><input type="checkbox" required bind:checked={token.confirmed} />{t(
        "Explicitly grant full access",
      )}</label
    >
  {/if}
  {#if token.adjust}
    <small
      >{t("Expiry unchanged")} · {token.expires
        ? new Date(token.expires * 1000).toLocaleDateString($lang)
        : t("Until revoked")}</small
    >
  {:else}
    {#if agent}
      <label class="inline"
        ><input type="checkbox" bind:checked={token.permanent} />{t("Valid until revoked")}</label
      >
    {/if}
    {#if !agent || !token.permanent}
      <label
        >{t("Days valid")}<input required type="number" min="1" max="365" bind:value={token.days} /></label
      >
    {/if}
  {/if}
  {#if !schema}
    <label class="inline">
      <input type="checkbox" bind:checked={token.safe} />{t("Allow this token to use the local safe")}
    </label>
    {#if token.safe}
      <small>
        {t(
          "When unlocked, the safe returns assigned passwords and API keys in plain text. The account must see the linked object.",
        )}
        {#if token.mode === "full"}
          {t("Full access also allows safe administration.")}
        {:else if editing}
          {t("Can also save secrets in writable areas.")}
        {:else}
          {t("This token cannot save secrets.")}
        {/if}
      </small>
      {#if !account.personal}
        <small>{t("Personal wallet off. Shared areas are assigned separately in the safe.")}</small>
      {/if}
    {:else}
      <small>{t("This token cannot retrieve secrets from the local safe.")}</small>
    {/if}
  {/if}
  {#if account.id}
    <button
      class="primary"
      type="button"
      disabled={busy || (token.mode === "full" && !token.confirmed)}
      on:click={(event) => {
        if (event.currentTarget.form.reportValidity()) issueToken();
      }}>{token.adjust ? t("Apply permissions") : token.old ? t("Replace token") : t("Create token")}</button
    >
  {/if}
</div>
