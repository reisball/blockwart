<script>
  import { vlanSummary } from "./graph.js";
  import { lang } from "./api.js";
  import { formatTime } from "./preferences.js";
  import GuestConfig from "./GuestConfig.svelte";
  $: observed =
    row.sync?.config?.interfaces ||
    row.sync?.reported_network?.interfaces ||
    row.sync?.reported_network?.status === "unavailable";
  export let view, row, open, create, t, label;
  $: d = row.data;
  $: site = d.kind === "site";
  $: owner = ["host", "device", "system"].includes(d.kind);
  function value(raw) {
    if (raw == null) return t("Unknown");
    if (!raw.length) return t("None");
    return Array.isArray(raw) ? raw.join(", ") : raw;
  }
</script>

{#if site || view.networks.length}
  <section class="panel content" data-networks>
    <div class="line">
      <h3>{site ? t("Site networks") : t("Network connections")}</h3>
      {#if site && row.level >= 3}<button on:click={() => create("network", d.id)}>{t("Add network")}</button
        >{/if}
    </div>
    {#each view.networks as net}
      <div class="subpanel stack" data-network={net.id}>
        <div class="line">
          {#if net.id === d.id}<strong>{net.name}</strong>{:else}<button on:click={() => open(net.id)}
              >{net.name}</button
            >{/if}
          <code>{net.prefix || t("Unknown")}</code>
        </div>
        {#each [[t("Gateway"), net.gateways], [t("Internet uplink"), net.uplinks]] as [title, targets]}
          <div class="chips">
            <small>{title}</small>
            {#each targets as target}<button class="plain" on:click={() => open(target.id)}
                >{target.name}</button
              >{:else}<small>{t("Not set")}</small>{/each}
          </div>
        {/each}
        <strong>{t("Member interfaces")}</strong>
        {#each net.members as member}
          <div class="minor chips">
            <button on:click={() => open(member.id)}>{member.name}</button>
            {#if member.owner}<button class="plain" on:click={() => open(member.owner.id)}
                >{member.owner.name}</button
              >{/if}
            <code>{value(member.nic.addresses)}</code>
          </div>
        {:else}<small>{t("Not set")}</small>{/each}
      </div>
    {:else}<small>{t("Not set")}</small>{/each}
  </section>
{/if}
{#if site}
  <section class="panel content">
    <div class="line">
      <h3>{t("Internet uplinks")}</h3>
      {#if row.level >= 3}<button on:click={() => create("uplink", d.id)}>{t("Add uplink")}</button>{/if}
    </div>
    {#each view.uplinks as u}<div class="line">
        <button class="plain" on:click={() => open(u.id)}>{u.name}</button>{u.isp || t("Unknown")}
      </div>{:else}<small>{t("Not set")}</small>{/each}
  </section>
{/if}
{#if owner || view.interfaces.length}
  <section class="panel content" data-interfaces>
    <div class="line">
      <h3>{t("Interfaces")}</h3>
      {#if owner && row.level >= 3}<button on:click={() => create("interface", d.id)}
          >{t("Add interface")}</button
        >{/if}
    </div>
    {#if d.kind==="system" && (d.fields.address || d.fields.address_mode || d.fields.reported_addresses)}
      <dl class="field-grid" data-network-addresses>
        {#each [["address",t("Primary address")],["address_mode",t("IP assignment")],["reported_addresses",t("Reported IP addresses")]] as [key,title]}
          {#if d.fields[key]}<div data-field={key} class:wide={key==="reported_addresses"}><dt>{title}</dt><dd>{key==="address_mode"?label(d.fields[key]):d.fields[key]}</dd></div>{/if}
        {/each}
      </dl>
    {/if}
    {#if observed}
      <small
        >{[
          row.sync.label || t("Source observation"),
          label(row.compute?.freshness),
          row.compute?.observed_at && $formatTime(row.compute.observed_at),
        ]
          .filter(Boolean)
          .join(" · ")}</small
      >
      <GuestConfig part="network" config={row.sync.config} reported={row.sync.reported_network} {t} />
      {#if view.interfaces.length}<strong>{t("Documented interfaces")}</strong>{/if}
    {/if}
    {#if view.interfaces.length}<small
        >{t("Documented connections do not establish forwarding or live reachability.")}</small
      >{/if}
    {#each view.interfaces as port}
      {@const nic = port.nic}
      <div class="subpanel stack" data-port={port.id}>
        <div class="line">
          {#if port.id === d.id}<strong>{port.name}</strong>{:else}<button on:click={() => open(port.id)}
              >{port.name}</button
            >{/if}
          <span class="badge">{label(nic.type)}</span>
          {#if port.owner && port.owner.id !== d.id}<button on:click={() => open(port.owner.id)}
              >{port.owner.name}</button
            >{/if}
        </div>
        {#if owner}
          <div class="chips">
            {#if nic.addresses?.length}<code>{value(nic.addresses)}</code>{/if}
            {#if nic.assignment && nic.assignment !== "unknown"}<small>{label(nic.assignment)}</small>{/if}
            {#if nic.mac}<small>{nic.mac}</small>{/if}
            {#if vlanSummary(nic, $lang)}<small>{vlanSummary(nic, $lang)}</small>{/if}
            {#each port.networks as item}<button class="plain" on:click={() => open(item.id)}
                >{item.name}</button
              >{/each}
          </div>
        {:else}
          <dl class="field-grid">
            {#each [[t("Addresses with prefix"), value(nic.addresses)], [t("IP assignment"), label(nic.assignment || "unknown")], ["MAC", value(nic.mac)], [t("Tagged VLANs"), value(nic.tagged)], [t("Untagged traffic"), nic.untagged === "none" ? t("None") : nic.untagged === "plain" ? t("Untagged without VLAN ID") : (nic.untagged ?? t("Unknown"))], [t("Ingress PVID"), nic.pvid ?? t("Unknown")]] as [title, content]}
              <div>
                <dt>{title}</dt>
                <dd>{content}</dd>
              </div>
            {/each}
          </dl>
          {#each [[t("Network membership"), port.networks], [t("Gateway"), port.gateways]] as [title, targets]}
            <div class="chips">
              <small>{title}</small>
              {#each targets as item}<button class="plain" on:click={() => open(item.id)}>{item.name}</button
                >{:else}<small>{t("Not set")}</small>{/each}
            </div>
          {/each}
        {/if}
        <div class="chips">
          <small>{t("Attachment path")}</small>
          {#each port.path as step}
            {#if port.ambiguous}<span
                >{step.from === port.id ? port.name : port.path.find((s) => s.id === step.from)?.name}</span
              >{/if}
            → <button on:click={() => open(step.id)}>{step.name}</button>
            {#if vlanSummary(step, $lang)}<small>{vlanSummary(step, $lang)}</small>{/if}
          {:else}<small
              >{nic.connection === "unused" ? label("unused") : t("No outgoing attachment documented")}</small
            >{/each}
        </div>
        {#if port.ambiguous}<small>{t("Multiple branches or a loop. Check the individual links.")}</small
          >{/if}
        {#if port.limited}<small>{t("Partial graph")}</small>{/if}
        {#if port.attached.length}<div class="chips">
            {t("Attached interfaces")}
            {#each port.attached as item}<button on:click={() => open(item.id)}>{item.name}</button>{/each}
          </div>{/if}
        {#each port.routes as route}<div class="chips">
            {t("Documented route")} · {route.prefix} →
            <button on:click={() => open(route.target.id)}>{route.target.name}</button>
          </div>{/each}
      </div>
    {:else}{#if !observed && row.sync?.config?.status !== "unavailable"}<small>{t("Not set")}</small
        >{/if}{/each}
  </section>
{/if}
{#if view.tunnels.length || view.incoming_tunnels.length || (view.routes.length && !d.nic)}
  <section class="panel content">
    {#each view.tunnels as peer}<div class="chips">
        {t("Tunnel peer")} → <button on:click={() => open(peer.id)}>{peer.name}</button>
      </div>{/each}
    {#each view.incoming_tunnels as peer}<div class="chips">
        {t("Tunnel peer")} ← <button on:click={() => open(peer.id)}>{peer.name}</button>
      </div>{/each}
    {#if !d.nic}
      {#each view.routes as route}<div class="chips">
          {t("Documented route")} · {route.prefix} →
          <button on:click={() => open(route.target.id)}>{route.target.name}</button>
        </div>{:else}<small>{t("No visible route documented")}</small>{/each}
    {/if}
  </section>
{/if}

<style>
  code,
  dd,
  button {
    overflow-wrap: anywhere;
    white-space: normal;
  }
  .subpanel {
    gap: 8px;
    min-width: 0;
  }
</style>
