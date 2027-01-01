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

For a site, enter one `node=host-id` pair per line. Unmapped nodes have no inferred physical location. A single host target accepts one node. The adapter reads only `version` and `cluster/resources`. It maps each node to an installed platform, QEMU to a VM and LXC to a system container. CPU, memory and disk limits describe node-visible capacity or guest allocation. Node disk scope is the root filesystem. No SSH, guest access or extra storage privileges are used.

### Upgrade an existing catalog

Make a [protected backup](operations.md) and retain the prior build. Preview each source with the same identity. The source's existing mapping supplies the only automatic classification proposals. Check **Classify**, unresolved nodes, proposed placements, conflicting links and returned IDs. Resolve manual conflicts first. Apply only the reviewed plan. Re-preview after any edit. Old manually entered systems remain unknown until classified in Edit. Exported JSON keeps the type and manual resources. Use backups for bindings, observations, grants and history. For recovery restore the prior backup with its matching build into a fresh directory, verify the result, then explicitly re-enable the desired schedules. Never reopen an upgraded data directory with an older binary.

Observations use separate `pve_` fields. The connector does not modify Proxmox. A guest is identified by source, guest type and VM ID. A move changes placement. Missing guests retain last observations and need review when they return. A reused ID without a detected gap can be ambiguous. A newly registered source gets a separate identity. No automatic merge with manually entered guests.

## HTTP, Gatus and releases

A service can have an HTTP or Gatus target and a GitHub repository or explicit release URL. Targets start inactive. An administrator confirms the exact destination. Changes to the target reset the approval. Minimum intervals are 60 seconds for health and 900 for release checks. Jobs run sequentially.

The release comparison strips a leading lowercase v and compares strings. A difference alone does not establish that one version is newer. An agent or user records the installed version after the update. The latest observation contains no uptime history.

## OpenBao

The optional adapter uses server-side `BAO_ADDR` and `BAO_TOKEN`, KV v2 at `secret` and a key under `blockwart/<object-id>`. Keep these values outside the repository. If the result of a write is uncertain, reconcile its version in OpenBao before retrying. Back up the external store independently.
