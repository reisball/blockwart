<script>
  import { formatTime } from "./preferences.js";
  import Icon from "./Icon.svelte";
  import { api, problem } from "./api.js";
  import { onMount } from "svelte";
  export let t,
    agent,
    tokenId,
    secret = "",
    initialId = "",
    initialUrl = "";
  export let remoteUrl = initialUrl;
  let claw = true,
    includeSkill = true,
    memory = "ask",
    remote = !!remoteUrl,
    copied = "",
    error = "",
    checked = null,
    busy = false,
    last = null;
  let id =
    initialId ||
    agent
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "-")
      .replace(/^[^a-z0-9]+|[-_]+$/g, "")
      .slice(0, 48);
  $: validId = /^[a-z0-9][a-z0-9_-]{0,47}$/.test(id) && !["constructor", "prototype"].includes(id);
  $: server = "bw_" + id.replaceAll("_", "_u").replaceAll("-", "_h");
  $: env = "BLOCKWART_" + server.toUpperCase() + "_TOKEN";
  let network;
  $: local = (network?.local || location.origin + "/") + "mcp";
  $: canTest = location.protocol === "http:" || network?.test_mcp;
  $: url = remote ? remoteUrl : local;
  function validRemote(value) {
    try {
      const u = new URL(value);
      return (
        /^https:\/\/[a-zA-Z0-9.-]+(:\d{1,5})?\/mcp$/.test(value) && u.port !== "0" && u.pathname === "/mcp"
      );
    } catch {
      return false;
    }
  }
  $: valid = validId && (!remote || validRemote(url));
  $: command = "python -X utf8 openclaw_setup.py --agent " + id + " --url " + url + " --token-id " + tokenId;
  $: config = JSON.stringify(
    {
      mcp: {
        servers: {
          [server]: {
            transport: "streamable-http",
            url,
            headers: { Authorization: "Bearer $" + "{" + env + "}" },
          },
        },
      },
    },
    null,
    2,
  );
  $: memoryCommand = command.replace("openclaw_setup.py", "blockwart_memory.py");
  $: memoryPlan =
    memory === "off"
      ? t("Skip quick reference.")
      : (memory === "ask"
          ? t("Ask whether to maintain a private daily quick reference.")
          : t("Maintain a daily private quick reference.")) +
        " " +
        t(
          "If approved, select up to eight important machines together. Append --pin ID per item to this initial preview, then --apply after review.",
        ) +
        "\n" +
        memoryCommand +
        "\n" +
        t(
          "Check private MEMORY.md and existing automations. With approval, run daily with --apply and no --pin as a command without a model. Refresh immediately after renaming or deletion. Keep tokens out of jobs.",
        );
  $: handoff =
    t(
      "Set up Blockwart for my OpenClaw agent. First check existing agents and MCP entries on the gateway with",
    ) +
    " python -X utf8 openclaw_setup.py. " +
    t(
      "Ask whether to configure access in OpenClaw and which other agents need separate permissions. Show the preview without replacing existing entries.",
    ) +
    "\n" +
    command +
    "\n" +
    t("Confirm the destination with me. Store the token only in secure gateway storage as") +
    " " +
    env +
    ". " +
    t(
      "Use --test to check. After approval run the proposed argument lists in order, restrictions first. Stop on failure. Test search and isolation in a new session. Keep secrets out of chat.",
    ) +
    "\n" +
    (includeSkill
      ? t(
          "Install skills/blockwart/SKILL.md in this agent’s private workspace only. Compare existing files first.",
        ) + "\n"
      : "") +
    memoryPlan;
  async function copy(value, what) {
    try {
      await navigator.clipboard.writeText(value);
      copied = what;
      error = "";
    } catch {
      window.prompt(t("Copy"), value);
    }
  }
  async function status() {
    try {
      last = (await api("mcp_status", { id: tokenId })).last;
    } catch (e) {
      error = e.message === "format" ? t("Start the new Blockwart version to use HTTP MCP.") : problem(e, t);
    }
  }
  onMount(() => {
    api("connection")
      .then((r) => (network = r))
      .catch(() => {});
    status();
    const timer = setInterval(() => {
      if (!document.hidden && !last && !error) status();
    }, 5000);
    return () => clearInterval(timer);
  });
  async function test() {
    if (busy) return;
    error = "";
    checked = null;
    busy = true;
    const call = async (method, params, id) => {
      const response = await fetch("/mcp", {
        method: "POST",
        redirect: "error",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json, text/event-stream",
          Authorization: "Bearer " + secret,
          "X-Blockwart-Check": "wizard",
          "MCP-Protocol-Version": "2025-11-25",
        },
        body: JSON.stringify({ jsonrpc: "2.0", method, params, id }),
      });
      if (!response.ok)
        throw Error(
          response.status === 401
            ? "login"
            : response.status === 404 || response.status === 405
              ? "old"
              : "format",
        );
      if (!id && response.status === 202) return;
      const r = await response.json();
      if (r.id !== id || !r.result) throw Error("format");
      return r.result;
    };
    try {
      const init = await call(
        "initialize",
        {
          protocolVersion: "2025-11-25",
          capabilities: {},
          clientInfo: { name: "blockwart-setup", version: "1" },
        },
        1,
      );
      if (init._meta?.["blockwart/tokenId"] !== tokenId) throw Error("login");
      await call("notifications/initialized", {});
      checked = (await call("tools/list", {}, 2)).tools.length;
    } catch (e) {
      error = e.message === "old" ? t("HTTP MCP requires restarting with the new version.") : problem(e, t);
    } finally {
      busy = false;
    }
  }
</script>

<section class="stack mcp">
  <div class="line">
    <h3><Icon name="Link" />{t("Set up MCP")}</h3>
    <div class="seg">
      <button type="button" class:chosen={claw} aria-pressed={claw} on:click={() => (claw = true)}
        >OpenClaw</button
      >
      <button type="button" class:chosen={!claw} aria-pressed={!claw} on:click={() => (claw = false)}
        >{t("Other")}</button
      >
    </div>
  </div>
  {#if claw}
    <label
      >{t("OpenClaw agent ID")}<input
        bind:value={id}
        autocomplete="off"
        maxlength="48"
        on:input={() => (copied = "")}
      /></label
    >
    {#if !validId}<small>{t("Enter the ID from openclaw agents list, e.g. main.")}</small>{/if}
    <label class="inline"
      ><input type="checkbox" bind:checked={remote} on:change={() => (copied = "")} />{t(
        "Gateway on another machine or in a container",
      )}</label
    >
    {#if network?.private?.mcp}
      <button
        type="button"
        on:click={() => {
          remote = true;
          remoteUrl = network.private.mcp;
          copied = "";
        }}>{t("Private LAN")} · {network.private.mcp}</button
      >
    {/if}
    {#if remote}
      <label
        >{t("Private HTTPS URL")}<input
          placeholder="https://blockwart.example/mcp"
          bind:value={remoteUrl}
          on:input={() => (copied = "")}
        /></label
      >
      <small
        >{t(
          "Use a trusted private HTTPS route to /mcp. Blockwart does not expose a network listener.",
        )}</small
      >
      {#if remoteUrl && !validRemote(remoteUrl)}<small class="error"
          >{t("Use https://hostname/mcp without extra parameters.")}</small
        >{/if}
    {:else}
      <small>{t("Gateway and Blockwart share the local address")} <code>{local}</code>.</small>
    {/if}
    <div class="line">
      <label class="inline"
        ><input type="checkbox" bind:checked={includeSkill} on:change={() => (copied = "")} />{t(
          "Include Blockwart skill",
        )}</label
      >
      <a href="/SKILL.md" download="SKILL.md"><Icon name="Download" size={15} /> SKILL.md</a>
    </div>
    <label
      >{t("Private quick reference")}
      <select bind:value={memory} on:change={() => (copied = "")}>
        <option value="ask">{t("Ask during setup")}</option>
        <option value="daily">{t("Set up and refresh daily")}</option>
        <option value="off">{t("No local list")}</option>
      </select>
    </label>
    {#if memory !== "off"}<small
        >{t(
          "Up to eight selected objects in private MEMORY.md. Sync removes deleted or inaccessible items. Setup requires approval.",
        )}</small
      >{/if}
    {#if valid}
      <div class="subpanel">
        <strong>{t("On the gateway")} · {server}</strong>
        <p>
          {t("Store the token securely for this variable. Only send the instructions to the agent.")}
        </p>
        <div class="line">
          <code>{env}</code><button
            type="button"
            aria-label={t("Copy variable name")}
            on:click={() => copy(env, "env")}><Icon name={copied === "env" ? "Check" : "Copy"} /></button
          >
        </div>
        <button type="button" class="primary" on:click={() => copy(handoff, "handoff")}
          ><Icon name={copied === "handoff" ? "Check" : "Bot"} />{copied === "handoff"
            ? t("Instructions copied")
            : t("Copy OpenClaw instructions")}</button
        >
        <small
          >{t("No credentials included. The agent checks the setup and asks about additional agents.")}</small
        >
        <details>
          <summary>{t("Configure manually")}</summary>
          <p>
            {t("Preview in the package folder on the gateway. Requires Python 3.10+ and OpenClaw CLI.")}
          </p>
          <code>{command}</code>
          <button type="button" on:click={() => copy(command, "command")}
            ><Icon name="Copy" />{copied === "command" ? t("Copied") : t("Copy preview")}</button
          >
          <p>
            {t(
              "Use --test to check connectivity. Apply reviewed commands in order, restrictions first. Use the snippet below for single-agent profiles only.",
            )}
          </p>
          <code>{config}</code>
          <button type="button" on:click={() => copy(config, "config")}
            ><Icon name="Copy" />{copied === "config" ? t("Copied") : t("Copy MCP configuration")}</button
          >
        </details>
      </div>
    {/if}
  {:else}
    <a href="/SKILL.md" download="SKILL.md"
      ><Icon name="Download" size={15} /> {t("Download Blockwart skill")}</a
    >
    <p>
      {t("Choose Streamable HTTP. Store the bearer token in the client.")}
    </p>
    <div class="line">
      <code>{network?.private?.mcp || local}</code><button
        type="button"
        on:click={() => copy(network?.private?.mcp || local, "url")}
        ><Icon name="Copy" />{copied === "url" ? t("Copied") : t("Copy URL")}</button
      >
    </div>
    <details>
      <summary>{t("Local stdio")}</summary>
      <p>
        {t(
          "Use python with -X, utf8 and the absolute path to mcp.py next to Start.cmd. Set BLOCKWART_TOKEN securely.",
        )}
      </p>
    </details>
  {/if}
  {#if secret && canTest}
    <div class="chips">
      <button type="button" disabled={busy} on:click={test}
        ><Icon name="ShieldCheck" />{t("Test token")}</button
      >
      {#if checked !== null}<small role="status">{t("Valid locally")} · {checked} {t("MCP tools")}</small
        >{/if}
    </div>
  {/if}
  <div class="line">
    <small role="status"
      >{last
        ? t("Last HTTP MCP request") + " · " + $formatTime(last.at) + " · " + last.method
        : t("No HTTP MCP client request since startup.")}</small
    >
    <button type="button" on:click={status} aria-label={t("Check client status")}
      ><Icon name="RefreshCw" size={16} /></button
    >
  </div>
  {#if error}<p class="error" role="alert">{error}</p>{/if}
</section>

<style>
  .mcp {
    border-top: 1px solid var(--line);
    padding-top: 18px;
    gap: 12px;
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .mcp code {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    font-size: 12px;
    user-select: all;
    min-width: 0;
  }
  .mcp .line {
    flex-wrap: wrap;
    gap: 8px;
  }
  .mcp .line small,
  .mcp .line code {
    flex: 1;
  }
  .mcp .seg button {
    min-height: 32px;
    padding: 4px 10px;
  }
  .mcp summary {
    font-weight: 600;
    color: var(--teal);
  }
  .mcp details > * + * {
    display: block;
    margin-top: 8px;
  }
  .mcp .subpanel {
    gap: 9px;
  }
  .mcp p {
    font-size: 13px;
  }
  .mcp .primary {
    white-space: normal;
    height: auto;
  }
</style>
