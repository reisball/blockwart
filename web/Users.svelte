<script>
  import McpConnect from "./McpConnect.svelte";
  import Fold from "./Fold.svelte";
  import ObjectGrants from "./ObjectGrants.svelte";
  import TokenAccess from "./TokenAccess.svelte";
  import Icon from "./Icon.svelte";
  import { api, problem, lang } from "./api.js";
  import { onMount } from "svelte";
  export let t, label, rows, me, refresh;
  let users = [],
    edit = null,
    issue = false,
    token = {},
    secret = "",
    tokenId = "",
    connect = "",
    error = "",
    q = "",
    busy = false,
    copied = false,
    flash = "",
    confirmOff = false;
  const blank = () => ({ label: "", mode: "read", days: 90, confirmed: false });
  async function load() {
    users = await api("accounts");
  }
  onMount(() => {
    load().catch((e) => (error = problem(e, t)));
  });
  function open(user) {
    connect = tokenId = "";
    edit = user
      ? structuredClone(user)
      : {
          kind: "agent",
          role: "scoped",
          name: "",
          active: true,
          grants: [],
          tokens: [],
          create: false,
          vault: "",
          personal: "",
          schema: false,
        };
    edit.password = "";
    issue = !user;
    token = blank();
    if (!user) token.label = "MCP";
    confirmOff = false;
    secret = "";
    error = "";
    flash = "";
  }
  function close() {
    if (secret && !copied && !confirm(t("Close? You cannot see this value again."))) return;
    edit = null;
    secret = "";
    copied = false;
    error = "";
  }
  function tokenData() {
    const { expires, days, permanent, ...data } = token;
    if (token.adjust) return data;
    return edit.kind === "agent" && permanent ? { ...data, permanent: true } : { ...data, days };
  }
  function permissions(user) {
    if (!user) return "";
    const { active, role, grants, create, schema, personal, vault } = user;
    return JSON.stringify({ active, role, grants, create, schema, personal, vault });
  }
  $: saved = users.find((user) => user.id === edit?.id);
  $: pending = edit?.id && (edit.password || permissions(edit) !== permissions(saved));
  $: roleName = (role) =>
    role === "scoped" ? t("Selected objects") : role === "admin" ? t("Administrator") : label(role);
  $: if (edit && !edit.schema && token.mode === "schema") token.mode = "read";
  async function save() {
    if (busy) return;
    if (edit.id && issue && !pending) return;
    if (edit.id && !edit.active && !confirm(t("Disable access and revoke all tokens?"))) return;
    if (edit.id && edit.password && !confirm(t("Reset password and revoke tokens?"))) return;
    busy = true;
    error = "";
    try {
      const out = await api("account", {
        ...edit,
        tokens: undefined,
        token: issue && !edit.id ? tokenData() : undefined,
      });
      secret = out.token?.value || "";
      tokenId = out.token?.id || "";
      copied = false;
      edit.password = "";
      if (!secret) {
        edit = null;
        flash = t("Access saved.");
      }
      await load();
      await refresh();
    } catch (e) {
      error = problem(e, t);
    } finally {
      busy = false;
    }
  }
  async function issueToken(revoke = false, old = "") {
    if (busy) return;
    if (
      (revoke || (token.old && !token.adjust)) &&
      !confirm(t("The old token becomes invalid immediately. Continue?"))
    )
      return;
    busy = true;
    error = "";
    try {
      const out = await api("token", { id: edit.id, ...tokenData(), old: old || token.old, revoke });
      secret = out.value || "";
      tokenId = out.id || "";
      copied = false;
      issue = false;
      await load();
      edit.tokens = users.find((u) => u.id === edit.id).tokens;
      token = blank();
    } catch (e) {
      error = problem(e, t);
    } finally {
      busy = false;
    }
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(secret);
      copied = true;
    } catch {
      error = t("Copy the value manually.");
    }
  }
  $: visible = users.filter((u) => u.name.toLowerCase().includes(q.toLowerCase()));
</script>

<div class="tools">
  <div class="search">
    <Icon name="Search" /><input placeholder={t("Search accounts")} bind:value={q} />
  </div>
  <button class="primary" on:click={() => open()}><Icon name="Plus" />{t("Add access")}</button>
</div>
{#if flash}<p class="success">{flash}</p>{/if}
{#if error && !edit}<p class="error">{error}</p>{/if}
<div class="panel list">
  <div class="userrow headings">
    <span>{t("Account")}</span><span>{t("Role")}</span><span>Tokens</span><span>Status</span><span></span>
  </div>
  {#each visible as u}
    <button class="userrow row" on:click={() => open(u)}>
      <span class="identity"
        ><b class="tile" class:purple={u.kind === "agent"}
          ><Icon name={u.kind === "agent" ? "Bot" : "User"} size={21} /></b
        ><span
          ><strong>{u.name}</strong><small
            >{u.kind === "agent" ? "Agent" : t("Person")}
            {u.id === me.id ? "· " + t("You") : ""}</small
          ></span
        ></span
      >
      <span
        >{roleName(u.role)}<small
          >{u.grants.length}
          {u.grants.length === 1 ? t("grant") : t("grants")}</small
        ></span
      >
      <span>{u.tokens.filter((t) => !t.expires || t.expires * 1000 > Date.now()).length}</span>
      <span><span class="badge" class:good={u.active}>{u.active ? t("Active") : t("Disabled")}</span></span>
      <Icon name="ChevronRight" />
    </button>
  {/each}
</div>
{#if edit}
  <div class="veil">
    <section class="drawer" role="dialog" aria-modal="true" aria-label={t("Access")}>
      <header>
        <h2>
          {secret ? t("Save token") : edit.id ? edit.name : t("New access")}
        </h2>
        <button aria-label={t("Close")} on:click={close}><Icon name="X" /></button>
      </header>
      {#if secret}
        <div class="content">
          <b class="tile"><Icon name="KeyRound" /></b>
          <h3>{t("Shown once")}</h3>
          <p>
            {t("Save the token securely before closing this window.")}
          </p>
          <textarea readonly value={secret} rows="4" class="mono"></textarea>
          <button class="primary" on:click={copy}
            ><Icon name="Copy" />{copied ? t("Copied") : t("Copy token")}</button
          >
          <p class="muted">
            {t("Use as a bearer token for REST and MCP.")}
          </p>
          {#if edit.kind === "agent"}<McpConnect {t} {secret} {tokenId} agent={edit.name} />{/if}
          <button on:click={close}>{t("Done")}</button>
        </div>
      {:else}
        <form class="content" on:submit|preventDefault={save}>
          {#if !edit.id}
            <div class="seg" role="group">
              {#each ["agent", "human"] as k}<button
                  type="button"
                  class:chosen={edit.kind === k}
                  on:click={() => {
                    edit.kind = k;
                    edit.personal = k === "human" ? "write" : "";
                    issue = k === "agent";
                    token = { ...blank(), label: k === "agent" ? "MCP" : "" };
                    edit.password = "";
                    edit.vault = "";
                  }}
                  ><Icon name={k === "agent" ? "Bot" : "User"} />{k === "agent" ? "Agent" : "Person"}</button
                >{/each}
            </div>{/if}
          <label
            >{t("Name and login")}<input
              required
              maxlength="90"
              placeholder={edit.kind === "agent" ? t("e.g. Lab assistant") : "Name"}
              bind:value={edit.name}
            /></label
          >
          {#if edit.kind === "human"}<label
              >{edit.id ? t("Reset password (optional)") : t("Password")}<input
                type="password"
                minlength="8"
                required={!edit.id}
                autocomplete="new-password"
                placeholder={t("At least 8 characters")}
                bind:value={edit.password}
              /></label
            >{/if}
          <h3>{t("Role and permissions")}</h3>
          <label
            >{t("Catalog role")}<select
              bind:value={edit.role}
              on:change={() => {
                token.mode = "read";
                token.confirmed = false;
                if (edit.kind === "agent") edit.vault = "";
              }}
            >
              {#each ["scoped", "reader", "editor", "admin"] as role}<option value={role}
                  >{roleName(role)}</option
                >{/each}</select
            ></label
          >
          <div class="notice" data-account-access>
            {#if edit.role === "scoped"}
              {t("Only objects this account created or was granted access to.")}
            {:else if edit.role === "reader"}
              {t("Can read the entire catalog.")}
            {:else if edit.role === "editor"}
              {t("Can read, create and edit all objects without extra grants. No account administration.")}
            {:else}
              {t("Full catalog. Agent administration requires a full access token.")}
            {/if}
          </div>
          {#if edit.role === "scoped" || edit.role === "reader"}
            <label class="inline"
              ><input type="checkbox" bind:checked={edit.create} />{t(
                "Create top-level objects and projects",
              )}</label
            >
          {/if}
          <ObjectGrants {rows} {t} {label} role={edit.role} bind:grants={edit.grants} />
          <Fold
            title={t("Safe and custom fields")}
            hint={[
              edit.personal && t("Personal wallet"),
              edit.vault && "OpenBao",
              edit.schema && t("Custom fields"),
            ]
              .filter(Boolean)
              .join(" · ")}
          >
            <label>
              {t("Personal wallet")}
              <select bind:value={edit.personal}>
                <option value="">{t("No access")}</option>
                <option value="read">{t("Read")}</option>
                <option value="write">{t("Read and save")}</option>
              </select>
            </label>
            <small
              >{t(
                "This is the account’s own area in the local safe. Shared areas are assigned in the safe. Tokens need separate safe access.",
              )}</small
            >
            {#if edit.kind === "human" || edit.role === "admin"}
              <label>
                OpenBao
                <select bind:value={edit.vault}>
                  <option value="">{t("No access")}</option><option value="read">{label("read")}</option>
                  <option value="manage">{t("Manage")}</option>
                </select>
              </label>
            {/if}
            <label class="inline"
              ><input type="checkbox" bind:checked={edit.schema} />{t(
                "Allow a separate token to add optional fields",
              )}</label
            >
            <small
              >{t(
                "Choose “Read and add optional fields” when issuing the token. It can add a field like VLANs to switches, but cannot fill it in.",
              )}</small
            >
            {#if saved?.schema && !edit.schema && saved.tokens.some((item) => item.mode === "schema")}
              <small class="error">{t("Saving will revoke existing field tokens.")}</small>
            {/if}
          </Fold>
          {#if edit.id}
            <label class="inline"
              ><input type="checkbox" bind:checked={edit.active} />{t("Account active")}</label
            >
          {:else if edit.kind === "agent" && edit.role === "scoped" && !edit.grants.length && !edit.create}
            <small>{t("This agent has no items until you grant access.")}</small>
          {/if}
          <h3>{t("Access tokens")}</h3>
          {#if edit.id && pending}
            <div class="notice">{t("Save account permissions before issuing or editing tokens.")}</div>
          {:else if edit.id}
            <small>{t("Token changes apply immediately. Save new roles first.")}</small>
          {/if}
          {#each edit.tokens as tok}
            <div class="subpanel">
              <strong>{tok.label}{tok.safe ? " · " + t("Safe") : ""}</strong><small
                >{label(tok.mode)} · {tok.expires
                  ? new Date(tok.expires * 1000).toLocaleDateString($lang)
                  : t("Until revoked")}
                {tok.expires && tok.expires * 1000 < Date.now() ? t("(expired)") : ""}</small
              >
              {#if edit.kind === "agent" && (!tok.expires || tok.expires * 1000 > Date.now())}
                <button
                  type="button"
                  aria-expanded={connect === tok.id}
                  on:click={() => (connect = connect === tok.id ? "" : tok.id)}
                  ><Icon name="Link" />{t("Set up MCP")}</button
                >
                {#if connect === tok.id}<McpConnect {t} tokenId={tok.id} agent={edit.name} />{/if}
              {/if}
              <div class="chips">
                <button
                  type="button"
                  disabled={!!pending || !edit.active || !!(tok.expires && tok.expires * 1000 <= Date.now())}
                  on:click={() => {
                    issue = true;
                    token = {
                      ...blank(),
                      label: tok.label,
                      mode: tok.mode,
                      safe: tok.safe,
                      old: tok.id,
                      rev: tok.rev,
                      expires: tok.expires,
                      adjust: true,
                    };
                  }}>{t("Edit permissions")}</button
                >
                <button
                  type="button"
                  disabled={!!pending || !edit.active}
                  on:click={() => {
                    issue = true;
                    token = { ...blank(), label: tok.label, mode: tok.mode, old: tok.id };
                  }}>{t("Replace")}</button
                ><button type="button" disabled={busy} on:click={() => issueToken(true, tok.id)}
                  >{t("Revoke")}</button
                >
              </div>
            </div>
          {/each}
          {#if !edit.id}<label class="inline"
              ><input type="checkbox" bind:checked={issue} />{t("Create a token now")}</label
            >
          {:else if !issue && edit.active && !pending}<button
              type="button"
              on:click={() => {
                issue = true;
                token = blank();
              }}><Icon name="Plus" />{t("New token")}</button
            >{/if}
          {#if issue && !pending}
            <TokenAccess {t} account={edit} bind:token {busy} {issueToken} />
          {/if}
          {#if error}<div class="error">{error}</div>{/if}
          <footer>
            <button type="button" on:click={close}>{t("Cancel")}</button><button
              class="primary"
              disabled={busy || (edit.id && issue && !pending)}
              >{edit.id ? t("Save changes") : t("Create account")}</button
            >
          </footer>
        </form>{/if}
    </section>
  </div>
{/if}
