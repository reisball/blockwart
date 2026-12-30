# Documented network paths

Network topology describes physical attachments and uplinks. A documented
path answers a different question: **which gateway or service is recorded for
this source and destination IP?** It does not probe a host, change routing,
check policy, or prove reachability.

## Sites, LANs, overlays and VPN access

Open **Inventory → Networks** in the table or choose **Topology → Sites**.
The table and map use the same authorized catalog. Expand a site to see its
local networks. A device in two LANs and an overlay appears three times, but
all occurrences open the **same record**. The map can fold sites, list
connections, and highlight a documented route. The physical network paths view
remains separate. Switching from Sites to Placement or Network keeps the
search without limiting it to network objects. From a member's details,
open Graph to start at that member. Overlay lines identify the same member
at a site, not connections between overlays. The graph shows the underlying
directed catalog links and labels their network meaning; site assignment is
not containment or ownership.

1. With permission to create roots, add a Network and choose **Site** in the
   network profile group. Add each LAN, overlay and VPN access point as its own
   Network in the same way. To classify an existing segment, edit its overview.
   A profile is optional. To change an eligible segment to a different object
   type, clear its profile in the same form. Do not copy credentials or VPN
   keys into the catalog.
2. On the LAN, add a relationship assigning it to the site. On a network
   device (such as a switch or router), assign its LAN or site. These are
   directed `related_to` links from LAN to site, device to LAN, or device to
   site. A segment without a profile may also be assigned to a site. Do not
   add a second, direct site link merely to repeat a LAN's assignment.
3. On the VPN access object select its gateway, router or firewall. This is a
   `uses` link **from the VPN access to the network device**. It does not
   grant access or create a tunnel. Connections with other endpoint types
   retain their generic meaning.
4. Record direct `member_of` links from hosts, systems, services or devices
   to LANs (kind `segment`) and overlays (kind `overlay`). A site or VPN access
   is not a membership target. Keep physical `attached_to` and `uplinks_to`
   links distinct from membership. Record forwarding separately as below.
5. To move an assignment, remove the old link and add the intended one.
   Changing or clearing a profile can reclassify existing generic links, not
   delete them. Resolve incompatible memberships before changing the profile.
   Existing catalogs need no automatic migration: unassigned networks remain
   visible. An unprofiled, unassigned segment with exclusively visible
   overlay memberships appears in the cross-site group. No site is inferred
   from a name, free-text location or address.

For REST, create a root with `POST /api/v1/roots` and a fresh `Idempotency-Key`.
For example:

```json
{
  "id": "harbor",
  "kind": "network",
  "label": "Harbor",
  "data": {"schema_version": 1, "network": {
    "category": "segment", "topology_v1": {"role": "site"}
  }}
}
```

The role is one of `site`, `lan`, `overlay` or `vpn_access`, only on segment
networks. Read the full object and use `PUT /api/v1/objects/{id}` with the
current `If-Match` and all unrelated writable fields preserved. Use
`POST /api/v1/objects/{id}/relationships` on the source with its current
`If-Match`, for example:

```json
{"from_ref":"network:home","relation_type":"related_to","to_ref":"network:harbor"}
```

With MCP use `blockwart.describe_schema` for kind `network` (see
`network_topology_v1`), `blockwart.create_root`, `blockwart.get_object_context`,
`blockwart.update_object`, `blockwart.create_relationship` and
`blockwart.delete_relationship`. Re-read after writing. Use the existing
graph query for catalog links. Access to a site does not confer access to
its members. Hidden endpoints are not a basis for deriving associations.

In the map, a routing service can be shown below its nearest readable
membership source. This does not transfer a route to the parent. A single
visible address match for a /32 or /128 is marked as an **IP match** only.
An ambiguous address or a broader prefix never selects a destination object.

## Recording the example

In the source object's relationship editor choose the logical membership or
route section and select a target. Add one row per entry. For a route, enter
the destination network (for example `192.0.2.0/24`, not `192.0.2.1/24`).
Interfaces are optional. Leaving SNAT blank means it is not documented;
choosing **No** records an explicit `false`. Tab between controls and activate
**Add entry** with Enter to focus the next row. Correct any highlighted field
and save again. **Edit as JSON** transfers the current rows to the text field;
this field also works without JavaScript.

Saving an existing target replaces its complete list: keep the entries you
still need. The REST and MCP relationship commands use the same lists in metadata;
use the current source ETag. Each directed triplet holds one list of 1–128
distinct entries. Delete by triplet, without resending the list. In the UI,
remove the entire direct link to withdraw its last entry.

Create, replace and delete links on the source, with write access there and
read access to the target. Detail history requires read access to both original
object instances. Reusing an ID does not carry over that link history.
The activity feed instead groups generic change notices by visible object ID;
a notice does not identify a peer or prove a link on the current instance.

For example, create separate network objects of category `segment` for two
LANs and an overlay. Record the VM's three `member_of` relationships:
`eth0` on LAN A, `eth1` on LAN B (both kind `segment`), and `vpn0` on the
overlay. The client's membership might look like this:

```json
{
  "from_ref": "host:client",
  "relation_type": "member_of",
  "to_ref": "network:overlay",
  "metadata": {"memberships": [{"interface": "vpn0", "kind": "overlay"}]}
}
```

Record a route **from the client** to the VM's subnet router service:

```json
{
  "from_ref": "host:client",
  "relation_type": "routes_via",
  "to_ref": "service:subnet-router",
  "metadata": {"routes": [{
    "destination": "192.0.2.42/32",
    "ingress_interface": "vpn0",
    "egress_interface": "eth0",
    "snat": true
  }]}
}
```

Alternatively, a route can point to a network object classified as
`router` or `gateway`. Interface names are documented labels (1–128
characters), not discovered interfaces. Ingress and egress describe the
routing hop. Both and the boolean SNAT flag are optional; absence does not
mean false. Use explicit IPv4 or IPv6 CIDR prefixes with no host bits,
including /32 and /128 for individual addresses. Scoped IPv6 literals and
hostnames are not accepted.

Sources can be hosts, systems, devices or services. Direct visible memberships
take precedence; otherwise the nearest readable placement ancestor with
visible memberships supplies them. Inherited entries name that ancestor.
**Routes never inherit** through placement, shared membership, attachment,
uplink mode or service dependency. Record a backup mount's `depends_on`
relationship to the subnet router separately, not to an unrelated automation
agent on the same VM.

## Reading the result

Use the source detail page, `GET /api/v1/objects/client/network-path?destination=192.0.2.42`
or MCP `blockwart.get_network_path` with `object_id` and optional `destination`.
The agent API exposes the same resource under `/api/agent`. Supply a single
IP address (not a CIDR) or omit it for `inventory`. Only readable endpoints
participate. The most specific visible matching prefix wins (`matched`).
Equally specific candidates are all returned (`ambiguous`), with no inferred
tie breaker. Each route names the exact source and its `via_ref` dependency.

In the example, .42 matches, while .43, LAN B and an unrelated client produce
`no_match`. This means **no visible documented route**, not “unreachable”.
No further transit is assumed.

## Post-upgrade coverage checklist

This is a **read-only** review of catalog evidence, not a connectivity test.
Do not probe destinations, change the network or backfill routes.

1. Start with a small, operator-approved list of source/IP pairs from
   independent evidence, such as a reviewed routing plan. Do not enumerate
   the catalog or scan address ranges. Keep real inventories and findings
   outside this repository. Record the reader and review date, then use one
   row per pair (synthetic example):

   | Source | Destination | Expected visible gateway and prefix, if known | Evidence | Observed result | Remaining uncertainty |
   | --- | --- | --- | --- | --- | --- |
   | `demo-client` | `192.0.2.42` | `network:demo-gateway`, `192.0.2.42/32` | Demo route plan, row 1 | `no_match` | No visible documentation; forwarding unknown |

2. With the same reader and source, compare `blockwart.get_network_topology`
   and `blockwart.get_network_path`, both with `{"object_id":"demo-client"}`.
   Even a complete attachment/uplink chain need not have any logical routes.
   In the path `inventory`, note each membership's `network_ref`, interface and
   `source_ref`. Direct memberships have `inherited: false`; otherwise the
   nearest readable placement ancestor with visible memberships supplies
   them (`inherited: true`). Routes belong only to the exact source.
3. Call `blockwart.get_network_path` with
   `{"object_id":"demo-client","destination":"192.0.2.42"}`, substituting
   each approved pair. Record the status and every returned `via_ref` and
   destination prefix. Only readable peers participate; do not infer hidden
   entries from the response.
4. Compare with the expectation, not just the status:
   - **Confirmed:** `matched` agrees with the expected gateway and prefix.
   - **Ambiguous:** `ambiguous` returns tied longest prefixes. Record all
     candidates rather than choosing one.
   - **Missing visible documentation:** `no_match` means **no visible
     documented route**, never “unreachable”. A different gateway or broader
     prefix is a discrepancy; record the actual match, not a confirmation.
   - **Unknown expectation:** if independent evidence is missing or incomplete,
     retain the observation and open question without claiming a pass or failure.
     Record an unreadable source or failed lookup separately, not as `no_match`.

An empty inventory alone is not a health issue. Report coverage only for the
reviewed pairs and reader.

### Separately approved correction

Only after approval, verify the membership and route independently. Never
infer a gateway, interface or SNAT from physical links. Leave unknown optional
fields unset. For each change, read the full source with
`blockwart.get_object_context`, check source write and target read permissions,
and use the current strong source ETag as `if_match`. On the source,
`blockwart.create_relationship` replaces the entire list for a
`(from_ref, relation_type, to_ref)` triplet. Preserve **all** existing
`memberships` or `routes` entries when adding one. Re-read before the next
write or after a conflict and reconcile rather than replaying stale data.
Repeat the inventory and approved destination lookups as the original reader,
checking that previous entries remain and the expected prefix and gateway win.

### Reproduce with synthetic data

With the [test dependencies](ci.md#install-from-the-committed-locks) and
[disposable PostgreSQL](ci.md#disposable-postgresql-prerequisite) configured,
run from the repository root, never against a real catalog:

```bash
python -m pytest -q tests/test_network_path_coverage.py tests/test_network_path_api.py
```

The fixture starts with a complete physical path but no visible route.
Its synthetic plan then specifies a segment membership and a host route
via `network:demo-gateway`. Only .42 matches; .43 and the placed child
do not. The child inherits membership, not routes. Adding a /24 covers .43
without displacing the /32 for .42. A second visible /32 makes .42 ambiguous;
a reader without access to that peer sees no change.

## Compatibility

Migration `20261223_0034` extends the relationship type constraint. It does
not convert existing links or infer routes. Existing attachment-only catalogs
retain their topology. The historical downgrade guard refused to discard
logical links. Keep them intact during the [forward-only migration](graph-migration.md).
