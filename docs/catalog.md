# Model a service and its context

[Documentation](README.md) · [Examples](../examples/kontext.json) · [Access rules](security.md)

## Work in Inventory

- Open **Quick filters** above the cards to choose any of the eight standard inventory types. The initial four are hosts, devices, networks and services. Hiding all cards keeps the settings control. Your selection is saved per account in this browser. Counts include the visible, non-archived inventory for that type regardless of the current search.
- Use the type picker or cards to toggle one or more types. A host or service matches when both are selected. Search, status and compute filters further narrow that set. **All types** clears only the type selection. Use the reset button to clear all filters.
- On a wide screen use **Icons only**, **Expand sidebar** or **Hide sidebar** in the top bar. Focus or hover an icon to reveal its label. **Show sidebar** restores hidden navigation. Small screens use **Menu**. Changing the layout leaves the page and form state intact.
- **Overview** and **Edit** use the same applicable fields, including role-specific definitions. A missing optional value shows **Not set**. Compare the revision number when checking a change. Source fields are read-only and manual specifications stay independent of observed capacity. Object permissions determine whether **Edit** is available.

## Compute and placement

Import [the mixed example](../examples/compute.json) into a disposable catalog. Use **Inventory → Compute filters**. Choose physical host to see three machines. Choose Metal A and enable nested workloads to find the web application and database. Open either one to trace each layer. Metal B and Metal C host services directly.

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

## Resource observations

Enter manual facts under **Add resource**. Use installed for physical specifications, capacity for platform-visible CPU and memory, allocation for guest limits, and usage only for a measurement. Root filesystem and datastore are separate storage scopes. Facts carry a subject, metric, scope, value, unit, source and observation time (null when unknown). The host can show both installed 64 GiB and platform-reported 62 GiB. Never add those figures. A 60 GiB root filesystem says nothing about total datastore space. A missing observation differs from zero.

Lifecycle status, runtime state and service health are independent. An active guest can be stopped. A running guest can contain a stopped service. Source freshness is observed, stale, paused, missing or disconnected. A failed refresh retains the last successful measurement and timestamp. Scheduled results age out after the interval plus 60 seconds, manual sync results after 24 hours. Locking a scheduled source's safe pauses refreshes. Manual facts remain independent.

## Build the chain

Start with a site and a physical host. Add the CPU, RAM, storage, OS and an alias people actually use. Add systems for the hypervisor, a VM or LXC and any nested container. Add a service with its installed version, repository URL and a short description.

Use the parent for ownership and navigation. Use typed edges to record technical facts. A service can run on a container and depend on another service. A USB coordinator can be attached to a host and passed through to a guest. Connecting two entries does not grant access to either one.

**Try it.** Preview the [service and network example](../examples/betrieb.json), then open the topology. Select a starting point and a destination. Inspect individual links for direction, ports and provenance. The graph shows at most 90 nodes and 180 links in a view. Narrow the starting point for larger sites.

## Endpoints and routes

Give each endpoint an ID, a URL and a scope. A service with an internal HTTP endpoint and a public HTTPS endpoint shows both in its full details. **Public endpoints** filters by documented reachability. **Internal · Web** selects HTTP or HTTPS services marked internal, LAN or local. Scope does not determine read permissions.

For a reverse proxy, record the public and internal endpoints and link to the proxy with `via`. Without permission on the proxy, readers still see the service's own endpoints. A hidden intermediate cannot serve as a visible path.

For a reserved IP, set the assignment mode and link to the router with `reserved_by`. Use network membership for subnets and separate route and tunnel links for cross-site connectivity. Route lookup uses the longest matching visible prefix and can return ties. Paths describe the catalog. Check the latest observation separately before asserting current reachability.

## Custom fields

In **Field schema** preview the switch VLAN template and save it. On a device or network, set the role to Switch and enter a list such as `10,20,30-34`. The server validates the range 1–4094 and rejects overlaps. The field is also available to agents through schema inspection. Changing labels preserves the field key. Keep secrets out of fields and help text.

## Knowledge and projects

Attach documents and runbooks to the objects they describe. Record prerequisites, steps, success checks and rollback. Review the date after editing. A copied date alone does not establish verification of the new text.

Create a project and attach questions, research, requirements, decisions, tasks, experiments and evidence under that project. Keep GitHub issue, commit and version references alongside the work. Chronology entries are append-only. A link from evidence to a requirement identifies both revisions. Changing the requirement leaves its historical evidence intact and reopens the current evidence gap.

Use **Activity** for actor, time, field and value. On a conflict, compare the saved revision with your draft before submitting again. Reports summarize visible types and selected gaps, including missing scope, service documentation and evidence.
