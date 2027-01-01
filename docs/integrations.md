# Imports and data sources

[Documentation](README.md) · [Access and credentials](security.md) · [Recovery](operations.md)

## Choose an input

| Format | Contents |
| --- | --- |
| [JSON](../examples/beispiel.json) | Catalog items, links and field definitions. A catalog export can also contain earlier revisions. |
| UTF-8 CSV | Required columns `id,kind,name`. Optional `parent,status,text,tags` and `field.<key>`. Use commas or semicolons between columns and a vertical bar between tags. |
| Markdown | One document draft. Internal references remain text. |

Preview the plan under **Import** and check identities, changed fields and links. Confirm only a current plan. Updating a matching ID replaces the full content record. Use a field patch for incremental changes. Catalog exports omit accounts, tokens, safe values, access references, comments and active schedules. Use the separate backup workflow for recovery.

Explore the [hosting chain](../examples/betrieb.json), [service relationships](../examples/kontext.json) and [two sites](../examples/netz.json) in a disposable catalog.

## Proxmox

1. Choose a host for one node or a site for several. Check the target's subtree grants.
2. Put a dedicated read token into your own personal safe on the target. Store the complete value in the safe. Keep it out of object descriptions and URLs.
3. In **Data sources** choose the HTTPS base URL and the entry. Supply only a public CA certificate in PEM format for a private certificate authority. Keep certificate verification enabled.
4. Preview the API version, nodes and guests. The observed version belongs to the queried API server. Confirm object creation and placement.
5. Optionally schedule refreshes every 300 seconds or longer. The initial setting is 900 seconds. Unlock the safe after restarts.

Every active administrator can use **Edit source**, inspect non-secret settings, review and apply an import, pause, resume or disconnect. A full agent token also needs safe permission. The creator remains in the audit trail. The server may use the bound credential only for the configured connector. Another administrator cannot read that personal entry. After deactivation or loss of admin rights, select your own authorized replacement. For a changed URL, CA or target explicitly rebind. Such changes and node mapping changes pause scheduling until a reviewed import. The existing source ID, object IDs and catalog parents remain stable.

For a site, enter one `node=host-id` pair per line. Unmapped nodes have no inferred physical location. A single host target accepts one node. By default the adapter reads `version` and `cluster/resources` only. It maps each node to an installed platform, QEMU to a VM and LXC to a system container. CPU, memory and disk limits describe node-visible capacity or guest allocation. Node disk scope is the root filesystem. The defaults need no SSH, guest agent or storage-specific privileges.

### Choose source observations

Under **Data sources → Edit source → Imported data**, select what to collect. The same choices are available in `blockwart.source` and `POST /api/source`. The external ID is displayed by default. Hiding it leaves the internal identity mapping intact. The optional object label is public to readers of that object. The connection name, credential binding, API version and server URL stay with the administration of the source. Initial names are editable. Tracking the provider's current name adds a separate observation.

| Option | Default | Scope |
| --- | --- | --- |
| `show_id`, `show_name`, `label` | On, off, empty | Object display and search. Administrative previews always identify candidates. |
| `cpu`, `memory`, `storage` | On | Independent observations with units and scopes. |
| `network` | Off | NIC slots, bridge, MAC, VLAN, trunks, firewall and link flags when present. Static IP, gateway, DHCP and IPv6 auto configuration from LXC or [VM cloud-init](https://github.com/proxmox/qemu-server/blob/master/src/PVE/QemuServer/Cloudinit.pm). |
| `features` | Off | OS type and autostart, [LXC privileges, nesting, keyctl and FUSE](https://github.com/proxmox/pve-container/blob/master/src/PVE/LXC/Config.pm) or configured QEMU guest agent. |
| `devices` | Off | LXC `devN` paths and [VM PCI assignments](https://github.com/proxmox/qemu-server/blob/master/src/PVE/QemuServer/PCI.pm) including mappings, PCIe and explicit primary GPU flag. A slot alone gives no card model. |
| `reported_ips` | Off | Addresses reported by running guests. A successful response may be empty. Loopback and unspecified addresses are excluded. |

With any of the three configuration groups enabled, each fetch adds one GET per guest to `nodes/{node}/{lxc|qemu}/{vmid}/config?current=1`. Both [LXC](https://github.com/proxmox/pve-container/blob/master/src/PVE/API2/LXC/Config.pm) and [QEMU](https://github.com/proxmox/qemu-server/blob/master/src/PVE/API2/Qemu.pm) require `VM.Audit` for current values. Configured DHCP or cloud-init alone cannot confirm a live address. The separate address option adds one GET per running guest to [LXC interfaces](https://github.com/proxmox/pve-container/blob/master/src/PVE/API2/LXC.pm) with `VM.Audit` or [QEMU agent/network-get-interfaces](https://github.com/proxmox/qemu-server/blob/master/src/PVE/API2/Qemu/Agent.pm) with a working guest agent and `VM.GuestAgent.Audit`. Check the installed version's available read rights. Leave this option off if the rights are unavailable.

Each preview, apply and scheduled sync reads the provider independently. Optional requests run four at a time under an eight-second total deadline. A failed optional lookup shows **Unavailable** and clears the affected current detail on apply. A stopped guest skips address collection. An overall provider failure retains the prior sample and marks it stale. Raw configuration, passwords, SSH keys, arbitrary arguments and descriptions are excluded. Clearing a selection removes its current values immediately. Enabling one collects values on the next sync. Historical revisions, audit and earlier backups remain.

**Visibility matters.** These are observations on the guest. Anyone who can read the guest can see selected details. No network membership, separate interface object, route, host permission or bridge link is inferred. Keep sensitive categories off if they require separate access. [Model interfaces explicitly](catalog.md) when independent grants or topology are important.

For an agent, use `blockwart.source` with `mode=list`, retain the current settings and revision for `configure`, then send only changed keys inside `options`, for example `{"network":true,"features":true,"devices":true,"reported_ips":false}`. Confirm, preview and apply the reviewed plan. A concurrent change to permissions, credentials, source revision or the proposed content can invalidate the result. Inspect by IP, ID or name using `blockwart.find`. Compact results include up to six configured and six reported address values. Request `blockwart.inspect` with `sections=["compute","sync"]` for full values, scope, times, freshness, devices and interfaces. The runtime adapter accepts up to 128 interfaces and 128 addresses per interface. Use the observation time to judge freshness.

### Upgrade an existing catalog

Make a [protected backup](operations.md) and retain the prior build. Preview each source with the same identity. The source's existing mapping supplies the only automatic classification proposals. Check **Classify**, unresolved nodes, proposed placements, conflicting links and returned IDs. Resolve manual conflicts first. Apply only the reviewed plan. Re-preview after any edit. Old manually entered systems remain unknown until classified in Edit. Exported JSON keeps the type and manual resources. Use backups for bindings, observations, grants and history. For recovery restore the prior backup with its matching build into a fresh directory, verify the result, then explicitly re-enable the desired schedules. Never reopen an upgraded data directory with an older binary.

On the next accepted refresh of a known object, the source removes its former duplicate `pve_*` fields. Existing editable names and products remain as entered. Update any old node name or product in Edit. The identity, compute type and managed placement remain protected. Measurements now live outside the editable record. An observation can change without incrementing the manual record revision. Search history by `resources.cpu`, `resources.memory`, `resources.storage`, `sync.state` or `sync.missing`. Network and configuration changes leave audit markers without copying device paths or addresses into permanent history. The connector does not modify Proxmox. A guest is identified by source, guest type and VM ID. A move changes placement. Missing guests retain last observations and need review when they return. A reused ID without a detected gap can be ambiguous. A newly registered source gets a separate identity. No automatic merge with manually entered guests.

## HTTP, Gatus and releases

A service can have an HTTP or Gatus target and a GitHub repository or explicit release URL. Targets start inactive. An administrator confirms the exact destination. Changes to the target reset the approval. Minimum intervals are 60 seconds for health and 900 for release checks. Jobs run sequentially.

The release comparison strips a leading lowercase v and compares strings. A difference alone does not establish that one version is newer. An agent or user records the installed version after the update. The latest observation contains no uptime history.

## OpenBao

The optional adapter uses server-side `BAO_ADDR` and `BAO_TOKEN`, KV v2 at `secret` and a key under `blockwart/<object-id>`. Keep these values outside the repository. If the result of a write is uncertain, reconcile its version in OpenBao before retrying. Back up the external store independently.
