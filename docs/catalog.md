# Model a service and its context

[Documentation](README.md) · [Examples](../examples/kontext.json) · [Access rules](security.md)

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
