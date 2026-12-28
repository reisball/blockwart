# Documented network paths

Network topology describes physical attachments and uplinks. A documented
path answers a different question: **which gateway or service is recorded for
this source and destination IP?** It does not probe a host, change routing,
check policy, or prove reachability.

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

## Compatibility

Migration `20261223_0034` extends the relationship type constraint. It does
not convert existing links or infer routes. Existing attachment-only catalogs
retain their topology. The historical downgrade guard refused to discard
logical links. Keep them intact during the [forward-only migration](graph-migration.md).
