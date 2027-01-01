<script>
  import McpConnect from "./McpConnect.svelte";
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
  function grant() {
    edit.grants = [...edit.grants, { target: "", level: "read", tree: false }];
  }
  function affected(g, d) {
    let r = d;
    while (r) {
      if (r.id === g.target) return true;
      if (!g.tree) break;
      r = rows.find((x) => x.data.id === r.parent)?.data;
    }
    return false;
  }
  async function save() {
    if (busy) return;
    if (edit.id && !edit.active && !confirm(t("Disable access and revoke all tokens?"))) return;
    if (edit.id && edit.password && !confirm(t("Reset password and revoke tokens?"))) return;
    busy = true;
    error = "";
    try {
      const out = await api("account", {
        ...edit,
        tokens: undefined,
        token: issue && !edit.id ? token : undefined,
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
      const out = await api("token", { id: edit.id, ...token, old: old || token.old, revoke });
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
  $: count = edit
    ? rows.filter((r) => edit.role !== "scoped" || edit.grants.some((g) => affected(g, r.data))).length
    : 0;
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
        >{label(u.role)}<small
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
              placeholder={edit.kind === "agent" ? "z. B. Lesebot" : "Name"}
              bind:value={edit.name}
            /></label
          >
          {#if edit.kind === "human"}<label
              >{edit.id ? t("Reset password (optional)") : t("Password")}<input
                type="password"
                minlength="12"
                required={!edit.id}
                autocomplete="new-password"
                placeholder={t("At least 12 characters")}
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
                  >{label(role)}</option
                >{/each}</select
            ></label
          >
          <div class="notice">
            {edit.role === "scoped"
              ? t("Only owned and explicitly shared entries.")
              : edit.role === "reader"
                ? t("Can read the entire catalog.")
                : edit.role === "editor"
                  ? t("Can read, create and edit all items.")
                  : t("Full catalog. Agent administration requires a full access token.")}
          </div>
          {#if edit.role === "scoped" || edit.role === "reader"}<label class="inline"
              ><input type="checkbox" bind:checked={edit.create} />{t("Create items and projects")}</label
            >{/if}
          <label class="inline"
            ><input type="checkbox" bind:checked={edit.schema} />{t(
              "Allow a dedicated schema extension token",
            )}</label
          >
          <small>{t("A schema token can add optional fields but cannot change values.")}</small>
          <label
            >{t("Personal wallet")}<select bind:value={edit.personal}
              ><option value="">{t("No access")}</option><option value="read">{t("Read")}</option><option
                value="write">{t("Read and save")}</option
              ></select
            ></label
          >
          <small>{t("Manage shared areas in the local safe. Agents also need a safe-enabled token.")}</small>
          {#if edit.kind === "human" || edit.role === "admin"}<label
              >OpenBao<select bind:value={edit.vault}
                ><option value="">{t("No access")}</option><option value="read">{label("read")}</option
                ><option value="manage">{t("Manage")}</option></select
              ></label
            >{/if}
          <div class="line">
            <strong>{t("Additional grants")}</strong><button type="button" on:click={grant}
              ><Icon name="Plus" />{t("Grant")}</button
            >
          </div>
          {#each edit.grants as g, j}
            <div class="subpanel">
              <label
                >{t("Target")}<select required bind:value={g.target}
                  ><option value="">{t("Select object")}</option>{#each rows as r}<option value={r.data.id}
                      >{r.data.name} · {r.data.id}</option
                    >{/each}</select
                ></label
              >
              <div class="line">
                <select aria-label={t("Level")} bind:value={g.level}
                  >{#each ["read", "comment", "edit", "manage"] as p}<option value={p}>{label(p)}</option
                    >{/each}</select
                >
                <button
                  type="button"
                  aria-label={t("Remove")}
                  on:click={() => (edit.grants = edit.grants.filter((_, k) => k !== j))}
                  ><Icon name="Trash2" /></button
                >
              </div>
              <label class="inline"
                ><input type="checkbox" bind:checked={g.tree} />{t("Include descendants")}</label
              >
              {#if g.target}<small
                  >{rows
                    .filter((r) => affected(g, r.data))
                    .map((r) => r.data.name)
                    .join(" · ")}</small
                >{/if}
            </div>
          {/each}
          <small>{t("Visible via role and grants")} · {count} / {rows.length}</small>
          {#if edit.id}<label class="inline"
              ><input type="checkbox" bind:checked={edit.active} />{t("Account active")}</label
            >{/if}
          {#if edit.kind === "agent" && edit.role === "scoped" && !edit.grants.length && !edit.create}<div
              class="notice"
            >
              {t("This agent has no items until you grant access.")}
            </div>{/if}
          <h3>{t("Access tokens")}</h3>
          {#if edit.id}<small>{t("Token changes apply immediately. Save new roles first.")}</small>{/if}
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
                  on:click={() => {
                    issue = true;
                    token = {
                      ...blank(),
                      label: tok.label,
                      mode: tok.mode,
                      safe: tok.safe,
                      old: tok.id,
                      rev: tok.rev,
                      adjust: true,
                    };
                  }}>{t("Edit permissions")}</button
                >
                <button
                  type="button"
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
          {:else if !issue && edit.active}<button
              type="button"
              on:click={() => {
                issue = true;
                token = blank();
              }}><Icon name="Plus" />{t("New token")}</button
            >{/if}
          {#if issue}
            <div class="subpanel">
              <label
                >{t("Token name")}<input
                  required
                  placeholder={t("e.g. MCP Desktop")}
                  disabled={token.adjust}
                  bind:value={token.label}
                /></label
              >
              <div class="pair">
                <label
                  >{t("Permission")}<select bind:value={token.mode}
                    ><option value="read">{t("Read only")}</option><option value="write"
                      >{t("Allow editing")}</option
                    >
                    {#if edit.schema}<option value="schema">{t("Read + extend schema")}</option>{/if}
                    {#if edit.role === "admin"}<option value="full">{t("Full access (admin)")}</option
                      >{/if}</select
                  ></label
                >
                <label
                  >{token.adjust ? t("Expiry unchanged") : t("Days valid")}<input
                    disabled={token.permanent || token.adjust}
                    required
                    type="number"
                    min="1"
                    max="365"
                    bind:value={token.days}
                  /></label
                >
              </div>
              {#if edit.kind === "agent" && !token.adjust}<label class="inline"
                  ><input type="checkbox" bind:checked={token.permanent} />{t("Valid until revoked")}</label
                >{/if}
              {#if token.mode !== "schema"}<label class="inline"
                  ><input type="checkbox" bind:checked={token.safe} />{t(
                    "Local safe · retrieve assigned values",
                  )}</label
                >
                <small
                  >{t(
                    "This token can retrieve assigned secrets in plain text. Enable only for trusted clients.",
                  )}</small
                >{/if}
              {#if token.mode === "full"}
                <div class="error">
                  {t(
                    "Can read, modify, import, export and delete all data, manage accounts and tokens, and grant rights. Enable OpenBao separately above.",
                  )}
                </div>
                <label class="inline"
                  ><input type="checkbox" required bind:checked={token.confirmed} />{t(
                    "Explicitly grant full access",
                  )}</label
                >
              {:else}<small>{t("Limited by account permissions. No account administration.")}</small>{/if}
              {#if edit.id}<button
                  class="primary"
                  type="button"
                  disabled={busy || (token.mode === "full" && !token.confirmed)}
                  on:click={() => issueToken()}
                  >{token.adjust
                    ? t("Apply permissions")
                    : token.old
                      ? t("Replace token")
                      : t("Create token")}</button
                >{/if}
            </div>
          {/if}
          {#if error}<div class="error">{error}</div>{/if}
          <footer>
            <button type="button" on:click={close}>{t("Cancel")}</button><button
              class="primary"
              disabled={busy}>{edit.id ? t("Save changes") : t("Create account")}</button
            >
          </footer>
        </form>{/if}
    </section>
  </div>
{/if}
