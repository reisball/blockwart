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

For a site, enter one `node=host-id` pair per line. Unmapped nodes have no inferred physical location. A single host target accepts one node. With guest options disabled the adapter reads only `version` and `cluster/resources`. It maps each node to an installed platform, QEMU to a VM and LXC to a system container. CPU, memory and disk limits describe node-visible capacity or guest allocation. Node disk scope is the root filesystem. The defaults need no SSH, guest agent or storage-specific privileges.

### Scheduled sync after a restart

Open **Data sources** to see the configured interval, whether a locked safe blocks the next run, its deadline, the last actual success and any previous error. Unlock the safe as an authorized administrator to resume. After an intentional lock, keep it locked until you want scheduled reads to resume. No manual preview is necessary. A due source gets one normal run even after several missed intervals. Unlocking alone never updates observations.

Use `POST /api/source` or `blockwart.source` with `{"mode":"list"}` under the same source administration permissions. The list includes `safe_locked`. Every source summary retains `seconds`, `attempt`, `success` and `error` and adds `schedule`.

| Field | Meaning |
| --- | --- |
| `enabled` | A positive interval is configured. A disabled schedule is never blocked or overdue. |
| `blocked_reason` | `safe_locked` for an enabled schedule with a locked safe, even before its deadline. Otherwise null. |
| `due_at` | Persisted deadline in Unix seconds. Null when disabled or due immediately after scheduling. |
| `due` | The scheduler would be due now, independently of the lock. A newly enabled schedule is due immediately. |
| `overdue` | The stored deadline has been reached. An immediate first run has no missed timestamp. |

An empty `success` means no successful sync yet. A skipped tick makes no provider request or change to the revision, audit history, deadlines or observations. Overdue observations are stale. A failed request retains the previous success and records its own attempt, error and retry deadline. The lock and that previous failure can appear together. The existing foreground refresh updates this view without contacting Proxmox.

### Choose source observations

Under **Data sources → Edit source → Imported data**, select what to collect. The same choices are available in `blockwart.source` and `POST /api/source`. The external ID is displayed by default. Hiding it leaves the internal identity mapping intact. The optional object label is public to readers of that object. The connection name, credential binding, API version and server URL stay with the administration of the source. Initial names are editable. Tracking the provider's current name adds a separate observation.

| Option | Default | Scope |
| --- | --- | --- |
| `show_id`, `show_name`, `label` | On, off, empty | Object display and search. Administrative previews always identify candidates. |
| `cpu`, `memory`, `storage` | On | Inventory CPU, memory and disk. Platform disk means root filesystem. |
| `network` | Off | NIC slots, bridge, MAC, VLAN, trunks, firewall and link flags when present. Static IP, gateway, DHCP and IPv6 auto configuration from LXC or [VM cloud-init](https://github.com/proxmox/qemu-server/blob/master/src/PVE/QemuServer/Cloudinit.pm). |
| `os` | Selected in the new source form | Configured guest `ostype` in `fields.os`. Existing sources and API requests that omit `os` keep the previous `features` setting for this field. |
| `features` | Off | Autostart, [LXC privileges, nesting, keyctl and FUSE](https://github.com/proxmox/pve-container/blob/master/src/PVE/LXC/Config.pm) or configured QEMU guest agent. |
| `devices` | Off | LXC `devN` paths and [VM PCI assignments](https://github.com/proxmox/qemu-server/blob/master/src/PVE/QemuServer/PCI.pm) including mappings, PCIe and explicit primary GPU flag. A slot alone gives no card model. |
| `reported_ips` | Off | Addresses reported by running guests. A successful response may be empty. Loopback and unspecified addresses are excluded. |

With `os`, `features`, `network` or `devices` enabled, each fetch adds one GET per guest to `nodes/{node}/{lxc|qemu}/{vmid}/config?current=1`. Both [LXC](https://github.com/proxmox/pve-container/blob/master/src/PVE/API2/LXC/Config.pm) and [QEMU](https://github.com/proxmox/qemu-server/blob/master/src/PVE/API2/Qemu.pm) require `VM.Audit` for current values. Configured DHCP or cloud-init alone cannot confirm a live address. The separate address option adds one GET per running guest to [LXC interfaces](https://github.com/proxmox/pve-container/blob/master/src/PVE/API2/LXC.pm) with `VM.Audit` or [QEMU agent/network-get-interfaces](https://github.com/proxmox/qemu-server/blob/master/src/PVE/API2/Qemu/Agent.pm) with a working guest agent and `VM.GuestAgent.Audit`. Check the installed version's available read rights. Leave this option off if the rights are unavailable.

Each preview, apply and scheduled sync reads the provider independently. Optional requests run four at a time under an eight-second total deadline. An unavailable lookup preserves the last value. A stopped guest skips address collection. A failed provider refresh marks the previous result stale. Raw configuration, passwords, SSH keys, arbitrary arguments and descriptions are excluded.

**Field ownership** starts with a confirmed import, including a manual one. The adapter writes numeric CPU, memory and storage facts to `data.compute.resources`, along with ordinary inventory fields (`os`, `address`, `address_mode`), compute state and selected guest settings. Configured adapters become child interfaces keyed by guest and slot. The primary configured address and reported IPs are guest facts. Interface details follow the child object's own visibility. Linking a bridge, routing or granting access still requires an explicit action. Verify inherited grants. A removed slot leaves the last interface record available for review.

**Override one field.** With edit access, double-click a managed value or open **Edit → Field sync → Override**. Edit the value and save. This changes only the selected field. Source details show the exception. History records the account, access method, time, policy change and value. To return to the source, choose **Resume sync** and save. The current value stays visible until a successful read supplies the field. Deactivating the source or disabling that option cancels a pending resumption. Type and interface slot identify provider records and stay protected.

For example, the configured [LXC OS type](https://github.com/proxmox/pve-docs/blob/master/generated/pct.conf.5-opts.adoc) may be `debian`. Set `fields.os_version` to `"13"` separately. Blockwart leaves the version unknown until supplied. VM types such as `l26` describe the configured guest family, without identifying a particular distribution. A service has its own `fields.version`.

Use **Edit source** to deselect an option and keep its last values as editable fields. **Deactivate** releases all field locks and stops scheduled reads. **Disconnect** also removes the binding. Neither deletes inventory or history. To resume, preview, examine proposed replacements of local edits and apply. Schedule refreshes again if desired. A temporarily locked safe pauses scheduled reads and retains source ownership. Confirmed upstream configuration changes can remove obsolete settings, for example when a static address becomes dynamic.

Use `blockwart.source` with `mode=list`, retain settings and revision for `configure`, then send only changed keys inside `options`, for example `{"network":true,"features":true}`. Check `preview.rows[].replace` and apply the reviewed plan. Concurrent permission, credential or inventory changes can invalidate it. Use `schedule` with `seconds=0` to deactivate. Find by IP, ID or name using `blockwart.find`. Inspect the object for fields, topology, compute and `sync.locked`. Ordinary writes reject changes to locked fields with `source_locked`. [Explicit save policies](agents.md#field-ownership) require edit access and the current revision. A successful change advances the normal object revision. Unchanged refreshes update freshness only.

### Match a manual VM or system container

1. Back up the catalog before making identity changes. In Data sources open **Preview import** or **Preview sync**, then **Match an existing guest**. Choose the guest by source, node, type and provider ID. Independently confirm its identity. Choose the manual object to keep. No automatic name, IP or number match occurs.
2. Select **Review match**. Check the surviving ID, parent, placement, changed fields, links, children and schedule. For a previously imported duplicate, the second ID will be archived. Review credential and wallet counts. Cancel to leave inventory unchanged. A preview is recorded in the administrative audit.
3. Apply the reviewed plan. The manual name, ID, administrative parent, endpoints, notes and custom values survive. Proxmox maintains execution placement and the selected fields. Redirected links retain IDs. Evidence pinned to a revision stays with the archived original. Children and interface IDs survive. Historical events stay on their original records. Find both IDs in **Audit** under `source.adopt`. Use the archived filter to inspect the original record.
4. Recheck the next refresh and any checks or references. To reverse a mistaken identity decision, stop refreshes, keep the current catalog for comparison and restore the protected pre-change backup into an empty directory with the matching build. Verify both histories and reauthorize the intended schedules. A disconnect alone keeps the merged data.

API and MCP use the same flow with POST `/api/source` or `blockwart.source`. For example, preview with `{"mode":"preview","id":"source-id","rev":3,"adopt":{"qemu/105":"manual-id"}}`. Review `adoptions` and `rows[].replace`. Repeat the same mapping and revision with mode apply, the returned plan and confirmed true. The UI reviews one guest at a time. The API accepts up to 16 per plan. Re-preview after a conflict. The plan is intentionally conservative and may expire on unrelated catalog edits.

This requires source administration and access to every affected record. Adoption checks effective and inherited rights, including disabled accounts. Reconciliation requires matching access and rejects competing bindings, missing or returning identities, mismatched guest classes, competing checks, incompatible local values and conflicting placements. Resolve the cause and preview again. Never broaden access to force reconciliation. Credential references move without displaying locators. A local wallet entry requires the operator's own existing write permission and is re-encrypted for the surviving target. The procedure does not request additional provider privileges. The usual limitations around an undetected ID reuse still apply.

### Upgrade an existing catalog

Make a [protected backup](operations.md) and retain the prior build. Preview each source with the same identity. The source's existing mapping supplies the only automatic classification proposals. Check **Classify**, unresolved nodes, proposed placements, conflicting links and returned IDs. Resolve manual conflicts first. Apply only the reviewed plan. Re-preview after any edit. Old manually entered systems remain unknown until classified in Edit. Exported JSON keeps the type and manual resources. Use backups for bindings, observations, grants and history. For recovery restore the prior backup with its matching build into a fresh directory, verify the result, then explicitly re-enable the desired schedules. Never reopen an upgraded data directory with an older binary.

On the next accepted refresh of a known object, the source removes its former duplicate `pve_*` fields. Existing editable names and products remain as entered. Update any old node name or product in Edit. The identity, compute type and managed placement remain protected. When upgrading from 0.3.1 the server uses saved observations offline to populate inventory for active administrative bindings. Manual differences await review. Preview and apply after the upgrade, especially for previously missing or unavailable data. Search history by inventory field, `resources.cpu`, `resources.memory`, `resources.storage`, `sync.state` or `sync.missing`. Inventory revisions and exports now include selected addresses and configuration. Protect them like backups. The connector does not modify Proxmox. A guest is identified by source, guest type and VM ID. A move changes placement. Missing guests retain last observations and need review when they return. A reused ID without a detected gap can be ambiguous. A newly registered source gets a separate identity. No automatic merge with manually entered guests.

## HTTP, Gatus and releases

See [probe approvals and release availability](catalog.md#health-and-release-sources) for response codes and JSON feeds. A service can have an HTTP or Gatus target and a GitHub repository or explicit release URL. Targets start inactive. An administrator confirms the exact destination. Changes to the target reset the approval. Minimum intervals are 60 seconds for health and 900 for release checks. Jobs run sequentially.

The release comparison strips a leading lowercase v and compares strings. A difference alone does not establish that one version is newer. An agent or user records the installed version after the update. The latest observation contains no uptime history.

## OpenBao

The optional adapter uses server-side `BAO_ADDR` and `BAO_TOKEN`, KV v2 at `secret` and a key under `blockwart/<object-id>`. Keep these values outside the repository. If the result of a write is uncertain, reconcile its version in OpenBao before retrying. Back up the external store independently.
