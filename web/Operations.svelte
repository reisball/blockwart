<script>
  import ComputeView from "./ComputeView.svelte";
  import { formatTime } from "./preferences.js";
  import { onMount } from "svelte";
  export let info, snap, row, t, open, act, label, refresh, load, showEmpty=false;
  let intervals = {
    monitor: row.checks.monitor?.seconds || 60,
    release_url: row.checks.release_url?.seconds || 3600,
  };
  $: op = info.operations;
  $: change = op?.last_version_change;
  $: infra = info.infrastructure;
  $: connections =
    infra?.connections.filter((l) => {
      if (row.data.nic && ["gateway", "member_of"].includes(l.relation)) return false;
      if (row.data.kind === "network" && ["gateway", "uplinks_to"].includes(l.relation)) return false;
      return !(l.relation === "member_of" && l.other.kind === "interface");
    }) || [];
  function reason(code) {
    return (
      {
        approval_required: t("Not checked. Destination approval required."),
        invalid_url: t("Invalid check URL"),
        network: t("Connection failed"),
        timeout: t("Request timed out"),
        no_stable_release: t("No stable release in this response"),
        release_unavailable: t("Release information unavailable. Check the URL and permissions."),
        rate_limited: t("Rate limit reached"),
        access_denied: t("Access denied by destination"),
        http_error: t("HTTP request failed"),
        format: t("Unexpected response format"),
      }[code] || code
    );
  }
  let pending = false;
  onMount(() => {
    let timer = setInterval(async () => {
      if (document.hidden || pending || !Object.values(row.checks).some((c) => c.seconds)) return;
      pending = true;
      try {
        await refresh();
        await load();
      } catch {
      } finally {
        pending = false;
      }
    }, 10000);
    return () => clearInterval(timer);
  });
  async function check(k, config, seconds) {
    if (seconds !== 0 && !confirm(t("Allow HTTP request from this server?") + "\n" + config.url)) return;
    await act(seconds === undefined ? "probe" : "schedule", {
      field: k,
      rev: row.rev,
      url: config.url,
      confirmed: true,
      seconds,
      previous: config.seconds,
    });
  }
</script>

{#if info.compute}<ComputeView
    {showEmpty}
    subject={row.data.id}
    c={info.compute}
    sync={info.sync}
    {snap}
    {t}
    {label}
  />{/if}
{#if op || connections.length || row.data.fields.installed_at}
  <section class="panel content">
    <div class="line">
      <strong>{t("Environment")}</strong><small>{t("Recorded")} · {$formatTime(infra.created_at)}</small>
    </div>
    {#if infra.installed_at}<div>{t("Installation date")} · {infra.installed_at}</div>{/if}
    {#each connections as l}
      <div class="minor">
        <strong
          >{l.relation === "reserved_by"
            ? l.from === row.data.id
              ? t("IP reserved by")
              : t("Reserves IP for")
            : l.relation}</strong
        >
        <button class="plain" on:click={() => open(l.other.id)}>{l.other.name}</button>
        <small
          >{[
            l.protocol,
            l.other.facts.address,
            l.recorded_at && $formatTime(l.recorded_at),
            l.by,
            l.imported && "Import",
          ]
            .filter(Boolean)
            .join(" · ")}</small
        >
      </div>
    {/each}
    {#if op}
      {#if op.endpoints.length}<div class="chips">
          {#each op.endpoints as ep}<span class="badge"
              >{label(ep.scope)} · {ep.protocol.toUpperCase()} {ep.port || ""}</span
            >{/each}
        </div>{/if}
      <div class="minor">
        <strong>{t("Installed version")} · {op.installed || "—"}</strong>
        {#if op.repository && /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/?$/.test(op.repository)}
          <a class="source-url" href={op.repository} rel="noreferrer noopener" target="_blank"
            >{op.repository}</a
          >
        {/if}
        {#if op.latest_tag}<small
            >Release · {op.latest_tag} · {op.comparison === "equal"
              ? t("Matches")
              : op.comparison === "different"
                ? t("Different version")
                : t("Comparison pending")}</small
          >{/if}
        {#if change}<p>
            {change.imported ? t("Imported change") : t("Last version change")} · {change.change.before ??
              "—"} → {change.change.after ?? "—"}
          </p>
          <small
            >{[$formatTime(change.at), change.actor, change.access?.label].filter(Boolean).join(" · ")}</small
          >{/if}
      </div>
    {/if}
  </section>
{/if}
{#if Object.keys(row.checks).length}
  <section class="panel content">
    <h3>{t("Checks")}</h3>
    {#each Object.entries(row.checks) as [k, config]}
      {@const result = row.observations?.[k]}
      {@const attempt = row.observations?.[k + "_attempt"]}
      <div class="minor">
        <div class="line">
          <strong>{k === "monitor" ? "Health · " + (row.data.fields.provider || "HTTP") : "Release"}</strong
          ><span class="badge" class:good={config.seconds}
            >{config.seconds ? config.seconds + " s" : t("Off")}</span
          >
        </div>
        {#if config.source}<small
            >{config.source === "explicit"
              ? t("Explicit release feed")
              : t("Suggested from repository")}{config.verified ? " · " + t("Release verified") : ""}</small
          >{/if}
        {#if config.url}<code>{config.url}</code>{/if}
        {#if config.code || attempt}<small>{reason(config.code || attempt.code)}</small>
          {#if snap.me.admin && attempt?.code === "approval_required"}<small
              >{t("Verify the exact URL and choose Check now to approve a single request.")}</small
            >{/if}
        {/if}
        {#if result}<small
            >{[
              result.code ? reason(result.code) : label(result.state),
              result.http,
              result.version,
              $formatTime(result.at),
            ]
              .filter(Boolean)
              .join(" · ")}</small
          >{/if}
        {#if snap.me.admin && config.url}
          <form class="stack" on:submit|preventDefault={() => check(k, config, intervals[k])}>
            <label
              >{t("Interval in seconds")}<input
                type="number"
                min={k === "monitor" ? 60 : 900}
                max="604800"
                required
                bind:value={intervals[k]}
              /></label
            >
            <div class="chips">
              <button disabled={config.seconds === intervals[k]}
                >{config.seconds ? t("Change interval") : t("Enable")}</button
              >
              {#if config.seconds}<button type="button" on:click={() => check(k, config, 0)}
                  >{t("Disable")}</button
                >{/if}
              <button type="button" on:click={() => check(k, config)}>{t("Check now")}</button>
            </div>
          </form>
        {/if}
      </div>
    {/each}
  </section>
{/if}
