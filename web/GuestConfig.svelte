<script>
  export let config,
    reported = null,
    t,
    part = "all";
  function address(ip) {
    return ip === "dhcp" ? "DHCP" : ip === "auto" ? t("Automatic") : ip === "manual" ? t("Manual") : ip;
  }
  $: f = config?.features;
  $: onOff = (flag) => (flag ? t("On") : t("Off"));
</script>

{#if config}
  {#if config.status === "unavailable" && part !== "network"}
    <p class="notice">{t("Guest configuration unavailable. Check VM.Audit and connectivity.")}</p>
  {:else}
    {#if config.interfaces && part !== "system"}
      <section class="guest-group">
        <strong>{t("Configured network cards")}</strong>
        {#each config.interfaces as nic}
          <div class="guest-row">
            <b>{[nic.slot, nic.name, nic.model || nic.type].filter(Boolean).join(" · ")}</b>
            <span
              >{[
                nic.mac,
                nic.bridge && t("Bridge") + " " + nic.bridge,
                nic.vlan && "VLAN " + nic.vlan,
                nic.trunks && "Trunk " + nic.trunks,
              ]
                .filter(Boolean)
                .join(" · ")}</span
            >
            {#if nic.origin}
              <span
                >{nic.origin === "cloud-init" ? "Cloud-Init" : "LXC"} · {[
                  nic.ip && "IPv4 " + address(nic.ip),
                  nic.ip6 && "IPv6 " + address(nic.ip6),
                ]
                  .filter(Boolean)
                  .join(" · ")}</span
              >
              {#if nic.gw || nic.gw6}<span>Gateway · {[nic.gw, nic.gw6].filter(Boolean).join(" · ")}</span
                >{/if}
            {/if}
            {#if nic.firewall !== undefined || nic.link_down}
              <small
                >{[
                  nic.firewall !== undefined && t("Firewall") + " " + onOff(nic.firewall),
                  nic.link_down && t("Link down"),
                ]
                  .filter(Boolean)
                  .join(" · ")}</small
              >
            {/if}
          </div>
        {:else}<small>{t("No configured interfaces reported.")}</small>{/each}
        {#if config.interfaces.length}<small
            >{t("Configured addresses only. DHCP and cloud-init do not confirm a live address.")}</small
          >{/if}
      </section>
    {/if}
    {#if f && part !== "network"}
      <section class="guest-group">
        <strong>{t("Guest options")}</strong>
        <div class="chips">
          {#if f.os_type}<span class="badge">{f.os_type}</span>{/if}
          {#if f.privileged !== undefined}<span class="badge"
              >{f.privileged ? t("Privileged") : t("Unprivileged")}</span
            >{/if}
          {#each [["nesting", t("Nesting")], ["keyctl", "Keyctl"], ["fuse", "FUSE"], ["on_boot", t("Start on boot")], ["guest_agent", t("Guest agent configured")]] as [key, title]}
            {#if f[key] !== undefined}<span class="badge">{title} · {onOff(f[key])}</span>{/if}
          {/each}
        </div>
      </section>
    {/if}
    {#if config.devices && part !== "network"}
      <section class="guest-group">
        <strong>{t("PCI and devices")}</strong>
        {#each config.devices as device}
          <div class="guest-row">
            <b>{device.slot}</b>
            <span
              >{[
                device.path,
                device.pci,
                device.mapping,
                device.pcie && "PCIe",
                device["x-vga"] && t("Primary GPU (x-vga)"),
              ]
                .filter(Boolean)
                .join(" · ") || t("Unavailable")}</span
            >
          </div>
        {:else}<small>{t("No configured devices reported.")}</small>{/each}
      </section>
    {/if}
  {/if}
{/if}

{#if reported && part !== "system"}
  <section class="guest-group">
    <strong>{t("Reported IP addresses")}</strong>
    {#if reported.status === "unavailable"}
      <p class="notice">
        {t("Guest address lookup unavailable. Check guest agent, permissions and connectivity.")}
      </p>
    {:else if reported.status === "not_running"}
      <small>{t("Only running guests are queried.")}</small>
    {:else}
      {#each reported.interfaces as nic}
        <div class="guest-row">
          <b>{[nic.name, nic.mac].filter(Boolean).join(" · ")}</b>
          <span>{nic.addresses.join(" · ")}</span>
        </div>
      {:else}<small>{t("No addresses reported.")}</small>{/each}
    {/if}
  </section>
{/if}

<style>
  .guest-group,
  .guest-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 0.45rem;
    overflow-wrap: anywhere;
    min-width: 0;
  }
  .guest-group {
    margin-block: 0.45rem;
  }
  .guest-row {
    gap: 0.18rem;
    border-inline-start: 2px solid var(--teal);
    padding-inline-start: 0.75rem;
    font-size: 0.92em;
  }
  .badge {
    white-space: normal;
  }
</style>
