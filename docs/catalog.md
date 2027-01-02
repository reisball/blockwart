# Model a service and its context

[Documentation](README.md) · [Examples](../examples/kontext.json) · [Access rules](security.md)

## Work in Inventory

- Open **Customize cards** above the cards to choose any of the ten standard inventory types. The initial four are hosts, devices, networks and services. Hiding all cards keeps the settings control. Your selection is saved per account in this browser. Counts include the visible, non-archived inventory for that type regardless of the current search.
- Open **Filters** or use the cards to select one or more object types. A host or service matches when both are selected. Search, status and compute filters further narrow that set. **All types** clears only the type selection. The active filters stay visible when the panel is closed. Remove one with its × or use **Reset all** to clear every filter including the search.
- Type directly into the search field in the header or press Ctrl/Cmd+K. Typing in Inventory narrows its list and suggests catalog entries. Enter opens the full catalog results. **Infrastructure → Search catalog** opens that view directly. Escape clears a header search.
- The compact controls below the logo switch to icons or hide the sidebar. Restore the previous width from the left edge. Mobile uses **Menu**. The layout respects reduced motion and retains drafts. Expand **Administration** to reach sources, safe, accounts, field schema, import and settings. Availability depends on your rights.
- **Overview** and **Edit** use the same applicable fields, including role-specific definitions. For imported records, **Show empty fields** reveals missing optional values. A lock marks a source-managed field. Deselect it or deactivate the source to keep the value and edit it locally. Compare the revision number when checking a change. Source fields are read-only and manual specifications stay independent of observed capacity. Object permissions determine whether **Edit** is available.

The editor uses collapsible groups. A hidden required field opens its group on validation. Motion follows the system preference. The title and inventory use runtime state where known. Archive and maintenance remain explicit. Inspect source details for the last change, time, external ID and managed field list. The right column groups execution paths and workloads, with the first five visible by default.

## Skills and runbooks

**Runbooks → New item** creates an editable skill. Supply a short description, when to use it, prerequisites, steps, verification and rollback. Text accepts Markdown. **Related objects** assigns existing inventory and nested skills. A user sees only accessible targets. Earlier documents, pages and research are available in the same list. Filter by type to narrow the results.

Use **Attach file** after saving. Each attachment is an opaque download up to 1 MiB, sharing the catalog attachment budget with project reports. Remove and attach another file to replace it. The history contains names and metadata. Removed bytes are recoverable only from an earlier backup. Keep secrets in the safe. Review all scripts and templates before use. Blockwart never executes them. Download SKILL.md and put the files it names under `assets/`.

For agents request `blockwart.inspect` with `sections:["skill"]`. Follow visible nested IDs only as needed and keep a visited set. File bytes require an explicit `report_id` and the runbook ID. Send `assignments.ids` with `blockwart.save_object` and the current `assignments.base` on edits. The list replaces visible assignments only. Omit it for an instructions-only change. The existing `report` and `remove_report` operations use the current object revision.

## Compute and placement

Import [the mixed example](../examples/compute.json) into a disposable catalog. Use **Inventory → Filters**. Choose physical host to see three machines. Choose Metal A and enable nested workloads to find the web application and database. Open either one to trace each layer. Metal B and Metal C host services directly.

The object ID stays stable across renames and moves. A host represents one machine with location, hardware, management references and optional OS. A service represents an application with its own endpoints and health checks. The `host` and `service` kinds determine the compute types `physical_host` and `service`. Use a `system` with `compute.type` for the other layers.

| Type | Meaning and examples |
| --- | --- |
| platform | Installation with function virtualization, container_runtime or other. Record product, version, management endpoint and references here. A monitored management UI may be a separate service. |
| vm | VM with a guest OS, technology such as QEMU and its own access. |
| system_container | System container such as LXC. |
| application_container | Application container such as OCI. |
| unknown | Unclassified system. Historic systems default to this. A role, product name or vendor field alone cannot classify a record. |

Use **Links** to create a `runs_on` edge from workload to host or system. The inverse `hosts` means the same thing. One direction suffices. Physical hosts are roots. VMs can run on platforms, hosts or unclassified systems. A runtime may live in a VM. Omit undocumented layers. Multiple service targets are valid. Classified systems have at most one direct target. A site or administrative parent only groups objects and governs subtree grants. Keep roles and custom field definitions independent. Attach access references at the relevant object. Read permission on a guest grants no access to the host.

To move a workload atomically send `link` with old IDs in `remove`, new edges in `add` and current outgoing link hashes in `bases`. Only the source can move its own edge. Conflicting manual edges block the change. Review the actor, time, unlink and link in history. New cycles, self-links and contradictory placements are rejected. An ambiguous legacy placement is labeled. Resolve conflicting edges before relying on its path.

## Inventory contacts

Use **Edit → Responsible** to choose an existing active user or agent. Administrators can select any active account. Editors can assign themselves or restore inheritance. The assignment is visible contact information. It leaves creator ownership, role, access grants and secret permissions unchanged. It is independent of task assignment.

Blockwart uses the nearest visible assignment across administrative parent links and execution links (`runs_on` and inverse `hosts`). A direct assignment wins. Two equally near different accounts give an explicit conflict. Multiple paths to the same account agree. Readers cannot infer contacts through invisible objects. This can change the answer for a scoped reader. Changes to links or assignments take effect on the next read without rewriting children. Renames follow the account ID. A disabled contact remains marked inactive until replaced. Select **Inherit if available** to remove a direct assignment.

Only direct account IDs are stored on objects. For a cross-catalog import, map these IDs to existing active accounts at the destination or omit the assignments. Never identify an account by matching its display name during import.

## Resource observations

For systems, **Object information** contains the role and alternate search names. **System information** separates OS family, OS version and CPU description from numeric measurements. **Interfaces** carries the configured primary address, assignment and reported addresses. **Services** lists visible services directly connected by `runs_on` or `hosts`. **Link service** adds a placement from an editable service. It leaves administrative grouping and access unchanged. Existing software notes and legacy version text remain editable. Manage application versions and endpoints at the service.

Edit the main measurements under **System information**. Store the number in `value` and its unit in `unit` on each `compute.resources` entry. A guest CPU can be `{"scope":"allocation","metric":"cpu","value":6,"unit":"vcpu"}`. Use `count` when the provider gives no more specific CPU unit. The Proxmox adapter keeps RAM and disk in bytes. In the editor, selecting a different storage unit converts the display. Manual notes and offline objects retain their original text.

Enter additional measurements under **Execution → Add resource**. Use installed for physical specifications, capacity for platform-visible CPU and memory, allocation for guest limits, and usage only for a measurement. Root filesystem and datastore are separate storage scopes. Facts carry a subject, metric, scope, value, unit, source and observation time (null when unknown). The host can show both installed 64 GiB and platform-reported 62 GiB. Never add those figures. A 60 GiB root filesystem says nothing about total datastore space. A missing observation differs from zero.

Inventory shows one primary runtime state. Ordinary records need no status label. Archive and maintenance are explicit markings. For programmatic reads use runtime_state for power state and status for project lifecycle or inventory markings. A running guest can contain a stopped service. Source freshness is observed, stale, paused, missing or disconnected. A failed refresh retains the last successful measurement and timestamp. Scheduled results age out after the interval plus 60 seconds, manual sync results after 24 hours. Locking a scheduled source's safe pauses refreshes. Manual facts remain independent.

## Build the chain

Start with a site and a physical host. Add the CPU, RAM, storage, OS and an alias people actually use. Add systems for the hypervisor, a VM or LXC and any nested container. Add a service with its installed version, repository URL and a short description.

Use the parent for ownership and navigation. Use typed edges to record technical facts. A service can run on a container and depend on another service. A USB coordinator can be attached to a host and passed through to a guest. Connecting two entries does not grant access to either one.

**Try it.** Preview the [service and network example](../examples/betrieb.json), then open the topology. Select a starting point and a destination. Inspect individual links for direction, ports and provenance. The graph shows at most 90 nodes and 180 links in a view. Narrow the starting point for larger sites.

## Interfaces and uplinks

In a disposable catalog open **Import → Optional sample data → Interfaces and uplinks**. Check **Preview example** and confirm. The [JSON fixture](../examples/interfaces.json) also works through the [API and MCP](agents.md#interface-lookup).

1. Site A has one LAN. Site B has two. Open **Site B → LAN B → net1 → Dual NIC guest**. The VM also has net0 on LAN A. Network views list only their own member interfaces. The VM overview shows the two attachment paths. Net1 attaches to Bridge B and then Port 2 on the four-port NAS. Port 3 is unused and Port 4 is undocumented.
2. Open **Show on graph**. Choose a destination or inspect the neighborhood. Interface ownership appears with networking. General catalog grouping has its own layer. Arrows record individual claims. Multiple branches, loops and truncated walks are marked. Use Back to return to the selected objects and filters.
3. At **VPN peer → Links** check the documented route to `10.20.0.7`. Initially there is none. Add `routes_to` from the peer to LAN B with prefix `10.20.0.0/24`. Check again and remove that route. The tunnel to Site A and the two VM memberships remain. A path through a bridge, a shared computer, or a VPN alone establishes no forwarding. Use a separate observation for live reachability.

### Record your own connections

- Add each Internet connection under its site with **Add uplink**. Use **Add network** to preselect the site and type. Record a CIDR prefix, a gateway and an uplink independently. Multiple networks may select the same uplink. **Children → Add** still creates other objects. Existing site endpoints remain visible and are preserved on edit. Create new endpoints on services.
- On a host, device or system choose **Add interface**. Each record has a stable ID and fixed owner. Use a distinct VLAN interface for a different routed subnet. Enter IPv4 and IPv6 addresses with prefixes, assignment method, MAC, VLANs, gateway and the exact peer interface. Multiple guest adapters may point to one bridge. Use **Links** for explicit routes, tunnels and branching attachments.
- A blank MAC, address list or VLAN list means unknown. Mark **Explicitly absent** for a confirmed empty value. Set **Unused** only after disconnecting membership and attachment links. Remove all links before deleting an interface.
- Ownership controls subtree access. A grant on the guest alone leaves interface objects private. Grant a specific interface or the guest subtree where needed. Seeing a port alone gives no access to the owner, network, bridge or siblings. Network links never change grants. Old free-text port labels remain unchanged. Review legacy memberships explicitly. Parent groups and execution hosts no longer supply inferred memberships.

### VLANs on individual ports

Follow **Dual NIC guest → net0 → Bridge A → Port 1 → SW1**. The NAS sends untagged traffic. SW1 has untagged VLAN 10 and ingress PVID 10. SW2 carries tagged VLANs `20,30-32`. The two sides of each connection are documented independently. In the graph select a port to see the full VLAN summary. No role or custom field is required for per-port VLANs.

On SW2 replace the tagged list with `20,30,32` to remove VLAN 31. Reopen SW1 and the NAS. Their values remain unchanged. Set untagged traffic to **Unknown** for an undocumented port, **None** to document an absence or **Untagged without VLAN ID** for an ordinary NIC. An assigned untagged VLAN cannot also appear in the tagged list. PVID records ingress handling separately. A matching VLAN number at a different site establishes no connection. The optional switch-wide `x_vlans` list stays independent.

## Endpoints and routes

Give each endpoint an ID, a URL and a scope. A service with an internal HTTP endpoint and a public HTTPS endpoint shows both in its full details. **Endpoints** filters all visible addresses by **Public** or **Internal** (internal, LAN, local and VPN). Leave unknown scopes unclassified. The protocol is the URI scheme. The optional access type `kind` can describe an API, SSH access or a custom purpose. Without a type, HTTP(S) defaults to Web, other schemes to their protocol. For example, `{"unit":"endpoint","scope":"intranet","scheme":"ssh","port":22}` also finds `ssh://host.example`. `endpoint_type` filters by effective type. An explicit port takes priority. Scope does not determine read permissions.

For a reverse proxy, record the public and internal endpoints and link to the proxy with `via`. Without permission on the proxy, readers still see the service's own endpoints. A hidden intermediate cannot serve as a visible path.

For a reserved IP, set the assignment mode and link to the router with `reserved_by`. Use network membership for subnets and separate route and tunnel links for cross-site connectivity. Route lookup uses the longest matching visible prefix and can return ties. Paths describe the catalog. Check the latest observation separately before asserting current reachability.

## Custom fields

In **Field schema** preview the switch VLAN template and save it. On a device or network, set the role to Switch and enter a list such as `10,20,30-34`. The server validates the range 1–4094 and rejects overlaps. The field is also available to agents through schema inspection. Changing labels preserves the field key. Keep secrets out of fields and help text.

## Knowledge and projects

Start with the [compact project page](projects.md) to record an idea, source links, findings, tasks and reports.

Attach documents and runbooks to the objects they describe. Record prerequisites, steps, success checks and rollback. Review the date after editing. A copied date alone does not establish verification of the new text.

Create a project and attach questions, research, requirements, decisions, tasks, experiments and evidence under that project. Keep GitHub issue, commit and version references alongside the work. Chronology entries are append-only. A link from evidence to a requirement identifies both revisions. Changing the requirement leaves its historical evidence intact and reopens the current evidence gap.

Use **Activity** for actor, time, field and value. On a conflict, compare the saved revision with your draft before submitting again. Reports summarize visible types and selected gaps, including missing scope, service documentation and evidence.

## Bounded reads and previews

Use the same JSON for POST `/api/find` or MCP `blockwart.find`.

```json
{"execution_host":"platform-a","select":["id","name","external_id","runtime_state"],"limit":50}
```

The catalog ID is stable. The provider ID is local to the source. Missing or withheld values are null. Additional selectors are `kind`, `rev`, `status`, `compute_type`, `technology`, `address` and `version`. Choose distinct fields on object queries without compact, context, endpoint or names-only options. On the same two synthetic guests in tests/proxmox.py the default, compact and selected responses measured 755, 2087 and 307 UTF-8 bytes including metadata (minified JSON, no transport envelope). Sizes vary with the data.

Use `{"exact_name":"Search","kind":"service","select":["id","rev"]}` for editing. This trims outer whitespace on both names and applies Unicode lowercase, preserving accents, composition, punctuation and internal spaces. Free text `q` adds a separate AND predicate. Visibility and all filters precede counting. Follow next offsets and narrow by parent or execution_host. Never choose the first of several matches for a write. Read the chosen ID and use its current revision.

POST `/api/save_object` or call `blockwart.save_object` with preview true to see the proposed revision, changed values and effects. The diff omits parent IDs and limits itself to 64 entries with an 8 KiB approximate budget. Inspect omitted values separately. A proposed ID is temporary. Save the parent first and use its returned ID, or check access. Repeat the write without preview at the reviewed revision. A stale revision needs fresh review.

POST `/api/trace` or call `blockwart.trace` with `{"id":"metal-a","direction":"in","depth":5}`. While complete is false, resend the original request with the returned continuation. Each page contains at most 60 edges. Accumulate nodes by ID across pages, including start. Breadth-first traversal emits each visible edge once. Discard partial results and restart on a continuation error (changed visible graph, actor or query). Dependency evidence alone cannot predict an outage.

With `{"id":"lab-db","ip":"192.0.2.20"}`, resolution describes the most specific visible routes. Explicit routes take part alongside connected prefixes from an assigned interface and its network membership. Connected rows include the address, interface and membership ID. The service's own routes take priority over resolving a unique direct execution target (origin, placement). Multiple targets, missing evidence, contradicting prefixes, no match and tied alternatives have separate results. No parent traversal, inferred gateway, VM boundary crossing or connectivity test occurs.

## Health and release sources

A saved repository may suggest a GitHub latest-release URL. An explicit release_url takes precedence. checks.release_url reports inferred or explicit, verification from a successful stable release, and seconds (zero means off). Keep the repository and installed version with the schedule off indefinitely. Saving a link sends no requests. An explicit JSON release feed may supply a single release or a newest-first array with tag_name and optional draft and prerelease flags. Only the first stable release in that response counts. Empty or prerelease-only results give no_stable_release. A 404 gives release_unavailable because access and content cannot be disambiguated. Rate limiting, access refusal and network errors remain distinct. These states leave health independent and update comparison unknown.

For a one-off check in the UI, verify the destination under Checks and approve Check now. API and MCP administrators use probe with id, field, exact checks[field].url, current rev and confirmed=true. This never enables a schedule. Without approval, a schedule or an operator allowlist, no request leaves the server. The result is not_probed with approval_required. Inspect observations.monitor_attempt (or checks.monitor_attempt on a compact card) separately from the latest measurement. Invalid URLs, timeouts, network errors and HTTP responses use invalid_url, timeout, network and HTTP-specific codes. Changing a destination clears its prior measurement and approval. See [loopback checks](../tests/probes.py).
