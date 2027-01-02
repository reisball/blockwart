<script>
  import Preferences from "./Preferences.svelte";
  import McpConnect from "./McpConnect.svelte";
  import Icon from "./Icon.svelte";
  import { api, problem, setSession } from "./api.js";
  import { tick, onDestroy } from "svelte";
  export let t, first, setupKey, me, ready, finish;
  let network;
  api("connection")
    .then((info) => (network = info))
    .catch(() => {});
  const agentUrl = location.origin + "/?agent=setup";
  let urlCopied = false;
  async function copyUrl() {
    try {
      await navigator.clipboard.writeText(agentUrl);
      urlCopied = true;
    } catch {
      window.prompt(t("Copy link"), agentUrl);
    }
  }
  let step = first ? 1 : 2,
    username = "",
    password = "",
    again = "",
    key = setupKey,
    agent = "",
    role = "reader",
    permanent = false,
    allowSafe = false,
    personal = "read",
    confirmed = false,
    secret = "",
    copied = false,
    secured = false,
    tokenId = "",
    reportText = "",
    discovered = [],
    reportError = "",
    known = [],
    target = "",
    remoteUrl = "",
    created = [],
    busy = false,
    error = "",
    title,
    show = false,
    tokenName = "MCP";
  $: stages = [t("Admin"), t("Agent"), t("MCP & start")];
  $: roles = [
    ["reader", t("Read only"), t("Reads all catalog objects and visible relationships.")],
    [
      "scoped",
      t("Selected objects"),
      t("Starts with no object grants. Choose permitted objects later in Users & agents."),
    ],
    ["editor", t("Read and edit"), t("Can read, create and edit all items. No account administration.")],
    [
      "admin",
      t("Administrator"),
      t("Can manage all catalog data, users, tokens and permissions, including its own grants."),
    ],
  ];
  async function next(n) {
    step = n;
    error = "";
    await tick();
    window.scrollTo(0, 0);
    title?.focus({ preventScroll: true });
  }
  function protect(e) {
    if (secret && !secured) {
      e.preventDefault();
      e.returnValue = true;
    }
  }
  onDestroy(() => {
    secret = key = password = again = "";
  });
  async function createAdmin() {
    if (busy) return;
    if (password !== again) {
      error = t("Passwords do not match.");
      return;
    }
    error = "";
    busy = true;
    try {
      const r = await api("login", { name: username.trim(), password, setup: key.trim() });
      setSession(r.session);
      key = password = again = "";
      await ready();
      await next(2);
    } catch (e) {
      error = problem(e, t);
    } finally {
      busy = false;
    }
  }
  async function createAgent() {
    if (busy) return;
    busy = true;
    error = "";
    try {
      const answer = await api("account", {
        kind: "agent",
        role,
        name: agent.trim(),
        active: true,
        grants: [],
        personal: allowSafe ? personal : "",
        token: {
          mode: role === "admin" ? "full" : role === "reader" ? "read" : "write",
          label: tokenName.trim(),
          safe: allowSafe,
          days: permanent ? undefined : 90,
          permanent,
          confirmed,
        },
      });
      secret = answer.token.value;
      tokenId = answer.token.id;
      created = [...created, agent.trim()];
      if (target)
        discovered = discovered.map((row) => (row.id === target ? { ...row, status: "created" } : row));
      await next(3);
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
      error = "";
    } catch {
      show = true;
      error = t("Select and copy the token in the field.");
    }
  }
  async function compare() {
    reportError = "";
    discovered = [];
    target = "";
    try {
      const r = JSON.parse(reportText);
      const states = ["registered", "missing", "disabled"];
      if (
        r.format !== "blockwart-openclaw-1" ||
        !Array.isArray(r.agents) ||
        !r.agents.length ||
        r.agents.length > 250 ||
        new Set(r.agents.map((row) => row.id)).size !== r.agents.length ||
        r.agents.some(
          (row) =>
            typeof row.id !== "string" ||
            !/^[a-z0-9][a-z0-9_-]{0,47}$/.test(row.id) ||
            !states.includes(row.status),
        )
      )
        throw Error();
      const users = await api("accounts");
      known = users.map((u) => u.name.toLowerCase());
      discovered = r.agents.map(({ id, status }) => ({
        id,
        status: status === "missing" && known.includes(id) ? "existing" : status,
      }));
      reportText = "";
      if (r.review) reportError = t("Another Blockwart entry exists. Review the gateway mapping.");
    } catch {
      reportError = t("Paste the JSON output of openclaw_setup.py only.");
    }
  }
  function choose(id) {
    target = id;
    agent = id;
    tokenName = "OpenClaw · " + id;
  }
  function another() {
    if (!secured || busy) return;
    secret = target = agent = tokenId = "";
    show = secured = copied = confirmed = allowSafe = permanent = false;
    role = "reader";
    personal = "read";
    tokenName = "MCP";
    next(2);
  }
  $: statusName = {
    registered: t("Registered in OpenClaw"),
    disabled: t("Disabled in OpenClaw"),
    existing: t("Account exists"),
    created: t("Access created"),
    missing: t("Create access"),
  };
  async function leave(page) {
    if (busy || (secret && !secured)) return;
    busy = true;
    try {
      await finish(page);
      secret = "";
    } catch (e) {
      error = problem(e, t);
    } finally {
      busy = false;
    }
  }
</script>

<svelte:window on:beforeunload={protect} />
<main class="welcome">
  <div class="guide">
    <div class="line">
      <div class="brand"><img src="/plattenblick.svg" alt="" width="40" height="40" />Blockwart</div>
      <Preferences />
    </div>
    <div class="panel setup-card">
      <ol class="steps" aria-label={t("Setup")}>
        {#each stages as stage, i}
          <li
            class:current={step === i + 1}
            class:done={i + 1 < step}
            aria-current={step === i + 1 ? "step" : undefined}
          >
            <span
              >{#if i + 1 < step}<Icon name="Check" size={15} />{:else}{i + 1}{/if}</span
            >{stage}
          </li>
        {/each}
      </ol>
      <div class="setup-body stack">
        <div>
          <h1 tabindex="-1" bind:this={title}>
            {step === 1
              ? t("Welcome to Blockwart")
              : step === 2
                ? t("Connect an agent")
                : t("Your catalog is ready")}
          </h1>
          {#if step === 1}
            <p>
              {t(
                "Your first account is the administrator. It manages all objects, users, agents and permissions.",
              )}
            </p>
          {:else if step === 2}
            <p>
              {t("Signed in as administrator.")}
              <strong>{me.name}</strong>
            </p>
            <p>
              {t(
                "Connect OpenClaw or another MCP client. Each agent gets a separate account. You can skip this step.",
              )}
            </p>
          {:else}
            <div class="chips">
              <span class="badge good"><Icon name="ShieldCheck" /> {me.name} · Admin</span>
              {#if secret}<span class="badge"
                  ><Icon name="Bot" />{agent} · {roles.find((r) => r[0] === role)[1]}</span
                >{/if}
            </div>
          {/if}
        </div>
        {#if network}
          <div class="minor">
            <strong>{network.private ? t("Private LAN and local access") : t("Only on this computer")}</strong
            >
            <small>{t("On server")} · {network.local} · {network.local}mcp</small>
            {#if network.private?.web}<small>Web · {network.private.web}</small>{/if}
            {#if network.private?.mcp}<small>MCP · {network.private.mcp}</small>{/if}
          </div>
        {/if}
        {#if error}<p role="alert" class="error">{error}</p>{/if}
        {#if step === 1}
          <form class="stack" on:submit|preventDefault={createAdmin}>
            <label
              >{t("Setup key")}<input
                type="text"
                bind:value={key}
                autocomplete="off"
                autocapitalize="off"
                autocorrect="off"
                spellcheck="false"
                required
                aria-describedby="hint"
              /></label
            >
            <small id="hint">
              {t(
                "On the server, use runtime/setup.key or setup.key in the configured data directory. Windows Start.cmd opens it. For the Linux service use /var/lib/blockwart/setup.key.",
              )}
              {t(
                "A restart replaces an unused key. Creating the administrator removes it. Receive it privately and enter your own password.",
              )}
            </small>
            <label
              >{t("Username")}<input
                maxlength="90"
                autocomplete="username"
                required
                bind:value={username}
              /></label
            >
            <div class="pair">
              <label
                >{t("Password")}<input
                  type="password"
                  required
                  autocomplete="new-password"
                  minlength="8"
                  bind:value={password}
                /></label
              >
              <label
                >{t("Repeat password")}<input
                  type="password"
                  required
                  autocomplete="new-password"
                  minlength="8"
                  bind:value={again}
                /></label
              >
            </div>
            <small>{t("Use at least 8 characters. You can set up the local safe separately later.")}</small>
            <button class="primary" disabled={busy}
              >{t("Create administrator")}<Icon name="ArrowRight" /></button
            >
          </form>
        {:else if step === 2}
          {#if created.length}<small>{t("Already created")} · {created.join(", ")}</small>{/if}
          <details class="subpanel discovery" open={discovered.length > 0}>
            <summary
              ><Icon name="Bot" />
              {t("Check existing OpenClaw agents")}</summary
            >
            <p>
              {t("Ask the installing agent to run this command in the package folder on the gateway.")}
            </p>
            <code>python -X utf8 openclaw_setup.py</code>
            <label
              >{t("OpenClaw report")}<textarea
                rows="2"
                placeholder={t("Only the JSON result without credentials")}
                bind:value={reportText}
              ></textarea></label
            >
            <button type="button" disabled={!reportText.trim()} on:click={compare}
              >{t("Compare agents")}</button
            >
            {#if reportError}<p class="error">{reportError}</p>{/if}
            {#each discovered as row}
              <div class="line">
                <strong>{row.id}</strong>
                {#if row.status === "missing"}<button
                    type="button"
                    aria-label={statusName.missing + " · " + row.id}
                    on:click={() => choose(row.id)}><Icon name="Plus" />{statusName.missing}</button
                  >
                {:else}<small>{statusName[row.status]}</small>{/if}
              </div>
            {/each}
            {#if discovered.length}<small
                >{t("Review existing accounts in Users & agents. Comparison makes no changes.")}</small
              >{/if}
          </details>
          <form class="stack" on:submit|preventDefault={createAgent}>
            <div class="pair">
              <label
                >{t("Agent name")}<input
                  required
                  maxlength="90"
                  placeholder={t("e.g. Lab assistant")}
                  on:input={() => {
                    target = "";
                    tokenName = "MCP";
                  }}
                  bind:value={agent}
                /></label
              >
              <label>{t("Token name")}<input required maxlength="80" bind:value={tokenName} /></label>
            </div>
            <label
              >{t("Permissions")}<select
                bind:value={role}
                on:change={() => {
                  confirmed = false;
                  personal = "read";
                }}
                >{#each roles as r}<option value={r[0]}>{r[1]}</option>{/each}</select
              ></label
            >
            <div class={role === "admin" ? "error" : "notice"}>{roles.find((r) => r[0] === role)[2]}</div>
            {#if role === "admin"}<label class="inline"
                ><input required type="checkbox" bind:checked={confirmed} />{t(
                  "Explicitly allow full access",
                )}</label
              >{/if}
            <label class="inline"
              ><input type="checkbox" bind:checked={permanent} />{t(
                "Valid until revoked",
              )}</label
            >
            {#if !permanent}<small>{t("Days valid")} · 90</small>{/if}
            <label class="inline"
              ><input type="checkbox" bind:checked={allowSafe} />{t("Retrieve assigned local secrets")}</label
            >
            {#if allowSafe}
              <small
                >{t(
                  "The agent can retrieve assigned secrets in plain text while the safe is unlocked.",
                )}</small
              >
              {#if role !== "reader"}<label class="inline"
                  ><input
                    type="checkbox"
                    checked={personal === "write"}
                    on:change={(e) => (personal = e.currentTarget.checked ? "write" : "read")}
                  />{t("Also save in personal wallet")}</label
                >{/if}
            {/if}
            <div class="line setup-actions">
              <button
                type="button"
                class="plain"
                disabled={busy}
                on:click={() => {
                  next(3);
                }}>{t("Skip")}</button
              >
              <button class="primary" disabled={busy || (role === "admin" && !confirmed)}
                >{t("Create agent access")}<Icon name="ArrowRight" /></button
              >
            </div>
          </form>
        {:else}
          {#if secret}
            <div class="subpanel">
              <strong>{t("Save this token now")}</strong>
              <div class="line">
                <input
                  aria-label={t("Agent token")}
                  type={show ? "text" : "password"}
                  autocomplete="off"
                  readonly
                  value={secret}
                  on:focus={(e) => e.currentTarget.select()}
                />
                <button aria-label={t("Show token")} on:click={() => (show = !show)}
                  ><Icon name="Eye" /></button
                >
                <button on:click={copy}><Icon name="Copy" />{copied ? t("Copied") : t("Copy")}</button>
              </div>
              <small>{t("After leaving you can only issue a replacement.")}</small>
              <label class="inline"
                ><input type="checkbox" bind:checked={secured} />{t("I have saved the token.")}</label
              >
            </div>
            <McpConnect {t} {agent} {tokenId} {secret} initialId={target} bind:remoteUrl />
            <div class="line setup-actions">
              <strong>{t("Connect more agents?")}</strong>
              <button disabled={busy || !secured} on:click={another}
                ><Icon name="Plus" />{t("Add another agent")}</button
              >
            </div>
            {#if role === "scoped"}<p class="notice">
                {t("Assign explicit object grants next.")}
              </p>{/if}
          {:else}
            <p>
              {t(
                "You can add an agent at any time under Users & agents. Select a role, grant objects and issue a token.",
              )}
            </p>
            <button
              class="plain"
              on:click={() => {
                next(2);
              }}><Icon name="ArrowLeft" />{t("Back to agent setup")}</button
            >
          {/if}
          <div class="subpanel">
            <strong>{t("Using Proxmox VE?")}</strong>
            <small
              >{t(
                "Import nodes, VMs and LXC via API. Review the preview before accepting. Automatic sync is optional.",
              )}</small
            >
            <div class="chips">
              <button disabled={busy || (secret && !secured)} on:click={() => leave("sources")}
                ><Icon name="Database" />{t("Set up Proxmox")}</button
              >
              <button disabled={busy || (secret && !secured)} on:click={() => leave("safe")}
                ><Icon name="LockKeyhole" />{t("Set up safe")}</button
              >
            </div>
          </div>
          <div class="chips setup-actions">
            <button disabled={busy || (secret && !secured)} on:click={() => leave("import")}
              >{t("Explore samples")}</button
            >
            <button disabled={busy || (secret && !secured)} on:click={() => leave("accounts")}
              >{t("Users & agents")}</button
            >
            <button
              disabled={busy || (secret && !secured)}
              class="primary"
              on:click={() => leave("inventory")}>{t("Open inventory")}<Icon name="ArrowRight" /></button
            >
          </div>
        {/if}
      </div>
    </div>
    {#if !secret}<div class="line guide-link">
        <a href={agentUrl} target="_blank" rel="noopener noreferrer"
          ><Icon name="Bot" /> {t("Guided setup with an agent")}</a
        ><button type="button" class="plain" on:click={copyUrl}
          ><Icon name="Copy" />{urlCopied ? t("Copied") : t("Copy link")}</button
        >
      </div>{/if}
    <small class="guide-bottom"
      ><Icon name="LockKeyhole" size={14} />{t("Local setup")} · {location.host}</small
    >
  </div>
</main>

<style>
  .discovery summary {
    color: var(--teal);
    font-weight: 620;
  }
  .discovery[open] > * + * {
    margin-top: 10px;
  }
  .discovery .line {
    flex-wrap: wrap;
    overflow-wrap: anywhere;
  }
  .discovery code {
    user-select: all;
    overflow-wrap: anywhere;
  }
  .discovery textarea {
    resize: vertical;
  }
</style>
