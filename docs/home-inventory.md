# Household equipment and published services

Start with the existing Inventory. The views alongside **Table** use the
same objects, inspector, detail editors and return path; they are not copies
of the catalog. At phone widths the new rows wrap under the object name.
To return to the hierarchy choose Table. The primary search above these
views submits their filters. The type and health controls work on the
current list. Open **Filters** for additional criteria; Escape closes the
menu and returns focus. Switching views starts the chosen list; use Back
to return to the previous selection.

For an existing development graph, complete the [offline registry upgrade](graph-migration.md#upgrading-an-existing-03-graph)
before starting the new package. No rooms, uplinks or publications are inferred
by this upgrade.

## Which device is this?

In Overview set the household role and room on a **host or device**. A TV
that runs a service can remain a host. A speaker need not host a system.
Use Roles & sites (`/?inventory=assets`) and filter by role, room, site or
network. For example, `/?inventory=assets&role=tv` can show both kinds.

These are ordinary labels (e.g. `role:tv`, `room:Studio`). The first valid
value wins. Editing a field replaces that key's valid labels only; clearing
it restores the default. Use lowercase keys such as `desktop`, `speaker`,
`mesh_node` or `access_point`. A device falls back to its category.
Network rows use their existing profile or category. A room is not a site.

For a managed switch, keep its network identity. Record the web or SSH
endpoint and its documented exposure in Network, and the access method and
a readable existing credential reference under Access. Never put a secret
in a URL, label or proxy rule. A port on a cable and a TCP port on a
listener are different fields. Missing access/attachment flags mean missing
**visible documentation**, not a failed probe.

## How are two sites connected?

1. Give each location a site profile. Assign its LAN to that site. Associate
   appliances with a LAN or site. A host may be physically attached to a
   mesh node while its Ethernet interface belongs to the same LAN as a PC.
   Document physical attachment and uplink separately from membership.
2. Model a VPN entry as VPN access **using** its gateway. Model a shared
   overlay separately. An overlay does not put its members at one site.
   A source route to `192.0.2.42/32` describes one IPv4 destination, not
   the whole remote LAN. It does not exclude other real connections.
3. In Topology, placement groups start folded and sort by label with
   numeric ordering. Search or selection reveals ancestors. Network paths
   distinguish direct participants from physical paths. The site map
   separates shared overlays and missing assignments. Use an object's
   network details for source routes; the graph is bounded by its focus,
   direction and limits, not an inventory of everything.

The nearest readable placement object with membership supplies network
context. A child's own memberships replace inherited ones. Routes and cables
are never inherited by this inventory. A VPN may show the gateway's site
without joining its LAN. Assignment depends on explicit links, not addresses.
Do not infer isolation or reachability from a missing row.

## What is documented as public?

Choose **Public entry points** (`/?inventory=endpoints&exposure=public`). One row
is one visible endpoint. Read host, path, protocol, transport, port and
exposure together. Missing or unknown exposure is **not** public. Endpoints
without a safe display host may have no host or be omitted. This is not a
DNS, firewall or proxy scan.

For a reverse proxy, record both listeners on the target service. A readable
incoming service `exposes` edge suggests a possible proxy, **not** a verified
forwarding rule. Open Reverse proxy rules on that target and select the two
declared endpoints. Saving can assign stable IDs to the selected rows.
An example of the relevant service data (not a server configuration):

```json
{
  "schema_version": 1,
  "endpoints": [
    {"id":"web","type":"web","url":"https://photos.example.test/","exposure":"public"},
    {"id":"app","type":"web","url":"http://192.0.2.10:8080/","exposure":"lan"}
  ],
  "publications": [
    {"public_endpoint_id":"web","backend_endpoint_id":"app",
     "match_path":"/photos","rewrite_path":"/","tls":"terminate","auth":"backend"}
  ]
}
```

These are local endpoint IDs, not references to other services. An edge
cannot identify which proxy serves an individual route. Each combination
of entry ID and optional match path must be unique. Use simple absolute
paths, not expressions, queries, credentials or pasted configuration.
TLS: `terminate`, `passthrough`, `off`. Authentication: `proxy`, `backend`,
`none`. Omitting either means unknown. A rule does not set exposure,
activate a proxy or prove that the declared endpoints are reachable.

## Same question from an agent

Use `blockwart.get_inventory` or `GET /api/v1/inventory` (also
`GET /api/agent/inventory`) with equivalent read permissions. For example:

```json
{"inventory":"endpoints","exposure":"public","protocol":"https","port":443}
```

- Default `inventory=assets`; `endpoints` returns the matching rows instead.
  Optional selectors: `kind`, `role`, `room`, `site`, `network`, `q`,
  `exposure`, `endpoint_type`, `protocol`, `port`. Site and network accept
  an ID or a typed network reference. The latter filters on membership or
  documented LAN association. `active_only=false` includes non-operational
  rows. Planned assets remain included by default. Only readable, valid assets are eligible. No traversal through
  discover-only parents. This does not change general catalog search.
- All endpoint predicates apply to **the same endpoint**. An HTTPS public
  entry and an HTTP backend cannot satisfy public + HTTP. A nested backend
  explains a publication; it is not another hit. The result includes
  `proxy_candidates` separately. Asset rows give documented attachment,
  uplink, VPN gateway, direct route count, membership source and gaps.
- The API returns `total`, `count`, `results` and `next_offset`. Keep filters
  fixed and follow `offset` until null (default 20, maximum 50 rows).
  Live pages are not snapshots. The inventory reads the visible catalog
  before paging; the web table displays all matching rows. Use
  `blockwart.get_network_path` for interfaces, source routes and a specific
  destination, and `blockwart.get_network_topology` for physical paths.
- Use [the current schema and MCP contract](mcp.md) before writes. The new
  read tool requires a matching server and client. **Before upgrading the
  server**, check legacy device `data.network` and asset `data.publications`
  extensions against the new schema (publication rules are service-only).
  Reads also validate these keys: an incompatible record can appear as
  corrupt and block section edits even before the first write. The upgrade
  does not convert or backfill these fields.
