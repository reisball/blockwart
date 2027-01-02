<script>
  export let edges, snap, rows, d, wiring, t, label, locks;
  $: locked = (k) => locks.includes("nic." + k);
  let untagged = typeof d.nic?.untagged === "number" ? "vlan" : d.nic?.untagged || "";
  function setUntagged(mode) {
    untagged = mode;
    d.nic.untagged = mode === "vlan" ? null : mode || null;
  }
  const types = ["unknown", "physical", "virtual", "bridge", "switch_port", "vlan", "tunnel"];
  const assignment = ["unknown", "none", "dhcp", "reserved", "static", "slaac", "mixed"];
  const allowed = {
    attached_to: ["interface"],
    member_of: ["network"],
    gateway: ["device", "host", "system", "interface"],
    uplinks_to: ["uplink"],
  };
  const existing = edges.filter((e) => e.from === d.id);
  const fields = d.kind === "interface" ? ["member_of", "attached_to", "gateway"] : ["gateway", "uplinks_to"];
  function display(target) {
    const parent = snap.items[target.parent]?.data.name;
    return [parent, target.name].filter(Boolean).join(" / ");
  }
  function change(k, next, prior) {
    wiring = { ...wiring, [k]: next };
    if (prior === next) delete wiring[k];
  }
  function input(k, value) {
    const raw = value.trim();
    d.nic[k] = !raw ? null : k === "addresses" ? raw.split(/[\s,]+/) : raw;
  }
  const empty = (v) => v != null && !v.length;
</script>

<fieldset class="subpanel stack">
  <legend>{t("Network connections")}</legend>
  {#if d.nic}
    <div class="pair">
      <label data-sync-path="nic.type"
        >{t("Interface type")}<select disabled={locked("type")} bind:value={d.nic.type}>
          {#each types as k}<option value={k}>{label(k)}</option>{/each}
        </select></label
      >
      <label
        >{t("Port state")}<select
          value={d.nic.connection || "unknown"}
          on:change={(e) => (d.nic.connection = e.currentTarget.value)}
        >
          <option value="unknown">{t("Unknown or linked")}</option><option value="unused"
            >{label("unused")}</option
          >
        </select></label
      >
    </div>
    <label data-sync-path="nic.assignment"
      >{t("IP assignment")}<select
        disabled={locked("assignment")}
        value={d.nic.assignment || "unknown"}
        on:change={(e) => (d.nic.assignment = e.currentTarget.value)}
        >{#each assignment as k}<option value={k}>{label(k)}</option>{/each}</select
      ></label
    >
    {#each [["addresses", t("Addresses with prefix"), "192.0.2.7/24, 2001:db8::7/64"], ["mac", "MAC", "02:00:00:00:00:01"], ["tagged", t("Tagged VLANs"), "20, 30-32"]] as [k, title, hint]}
      <div data-sync-path={"nic."+k}>
        <label
          >{title}<input
            data-nic={k}
            placeholder={hint}
            disabled={locked(k) || empty(d.nic[k])}
            value={k === "addresses" ? d.nic[k]?.join(", ") || "" : d.nic[k] || ""}
            on:change={(e) => input(k, e.currentTarget.value)}
          /></label
        >
        <label class="inline"
          ><input
            type="checkbox"
            disabled={locked(k)}
            checked={empty(d.nic[k])}
            on:change={(e) => (d.nic[k] = e.currentTarget.checked ? (k === "addresses" ? [] : "") : null)}
          />{t("Explicitly absent")} · {title}</label
        >
      </div>
    {/each}
    <small>{t("Leave blank for unknown. Separate addresses with commas.")}</small>
    <div class="pair">
      <label data-sync-path="nic.untagged"
        >{t("Untagged traffic")}<select
          data-nic="untagged"
          disabled={locked("untagged")}
          value={untagged}
          on:change={(e) => setUntagged(e.currentTarget.value)}
        >
          <option value="">{t("Unknown")}</option>
          <option value="none">{t("None")}</option>
          <option value="plain">{t("Untagged without VLAN ID")}</option>
          <option value="vlan">{t("Untagged VLAN")}</option>
        </select></label
      >
      {#if untagged === "vlan"}
        <label
          >{t("Untagged VLAN")}<input
            data-nic="native"
            disabled={locked("untagged")}
            type="number"
            min="1"
            max="4094"
            required
            bind:value={d.nic.untagged}
          /></label
        >
      {/if}
      <label
        >{t("Ingress PVID")}<input
          data-nic="pvid"
          type="number"
          min="1"
          max="4094"
          bind:value={d.nic.pvid}
        /></label
      >
    </div>
    <small>{t("Tagging applies to this interface only. Record the peer separately.")}</small>
  {/if}
  {#each fields as k}
    {@const links = existing.filter((e) => e.kind === k)}
    {@const prior = links[0]?.to || ""}
    <label
      >{k === "attached_to"
        ? t("Peer interface")
        : k === "member_of"
          ? t("Network membership")
          : k === "gateway"
            ? t("Gateway")
            : t("Internet uplink")}
      <select
        data-wire={k}
        disabled={links.length > 1}
        value={wiring[k] ?? prior}
        on:change={(e) => change(k, e.currentTarget.value, prior)}
      >
        <option value="">{t("Not set")}</option>
        {#each rows
          .map((r) => r.data)
          .filter((obj) => obj.id !== d.id && (allowed[k].includes(obj.kind) || obj.id === prior)) as target}
          <option value={target.id}>{display(target)}</option>
        {/each}
      </select>
    </label>
    {#if links.length > 1}<small>{t("Several links exist. Edit them in Links.")}</small>{/if}
  {/each}
  <small>{t("Use Links for explicit routes and tunnels.")}</small>
</fieldset>

<style>
  fieldset {
    min-width: 0;
    margin: 0;
  }
  legend {
    font-weight: 600;
  }
</style>
