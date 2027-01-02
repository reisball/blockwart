# MCP and the JSON API

[Documentation](README.md) · [Setup guide](agent-setup.md) · [Tool schemas](../agents/tools.json) · [Skill](../skills/blockwart/SKILL.md)

## Connect an agent

Create a separate account and token under **Users & agents**. The first-run assistant can do this too. Start with the narrowest rights that support the task. Save the secret directly to the intended client's protected store. Use the generated configuration with its environment variable reference.

Use Streamable HTTP at `http://127.0.0.1:39741/mcp` on the same host and network namespace. For other ports use the URL from setup. A container or another machine has its own loopback. Keep the UI and API private. A remote connection requires a separately approved and verified private path to MCP.

For OpenClaw, use the generated task and [preview helper](../agents/openclaw_setup.py). Check the profile and existing registrations. Apply the other agents' deny rules before adding a server, only after approval. Recheck when adding agents. The helper does not change the gateway. Confirm token validation, registration and a successful search from a fresh session separately.

For stdio use Python 3.10+ with arguments `-X`, `utf8` and the absolute path to [mcp.py](../agents/mcp.py). Pass the token in the protected process environment as `BLOCKWART_TOKEN`. The optional `BW_TOOLS` allowlist narrows what the adapter advertises. Server permission checks still apply.

## Choose a small response

| Need | First request |
| --- | --- |
| Find by name or alias | `blockwart.find` with `{"q":"Atlas"}` |
| Select from several results | Add `"names_only":true` |
| Inspect a known service | `blockwart.inspect` with `{"id":"photos","sections":["name","data"]}` |
| Check a group of known objects | Send up to 12 IDs in `ids` with selected `sections` |
| Identify a dependency or route | `blockwart.trace` with `id` and either `to` or `ip` |
| Review a version change | `blockwart.history` with the object ID and `field` set to `version` |

After a successful authorized update, use `blockwart.save_object` with the current `id`, `rev`, a unique operation `key` and only the changed `fields`. Full `data` replaces a record. Reuse an operation key only for an identical retry. On conflict, refresh and reconcile. Links need current source bases. The [schemas](../agents/tools.json) define the remaining inputs.

The four standard read tools expand to eight for ordinary editors and up to 21 for fully entitled administrators. Use `tools/list` for the actual token. Responses contain one JSON text payload. Requests supporting `if_none_match` can reuse the previous ETag.

## Optional private memory

Offer the [skill](../skills/blockwart/SKILL.md) and ask before managing a private shortlist. Use [blockwart_memory.py](../agents/blockwart_memory.py) with the generated agent, URL and public token ID. Preview up to eight pinned IDs, then apply. For a daily refresh use the same command with `--apply` and omit `--pin`. Keep unrelated notes and the rest of MEMORY.md private. Review failed runs and perform a fresh lookup for stale facts. Scheduling is opt-in and happens outside the server.

## JSON API

Use POST to `/api/<operation>` with JSON and the Authorization Bearer header. For example send `{"q":"Atlas","names_only":true}` to `/api/find`. Use `/api/status` locally for basic startup and setup status. A 409 indicates a conflicting revision or identifier. A 401 requires fresh authentication. The server checks authorization on every operation. Do not copy tokens or plaintext safe results into chat or logs.

## Projects

Follow the [project workflow](projects.md#agent-workflow) for structured briefs, work, findings, links, placements and downloads. Use the same tools with selected sections. Report bytes require an explicit read.

## Interface lookup

Use the [two-site example](catalog.md#interfaces-and-uplinks). POST the same arguments to `/api/inspect` or call `blockwart.inspect`. Object and subtree grants apply before resolving links or computing path flags.

- `{"id":"nw-b","sections":["topology"]}` returns site networks with prefixes, explicit gateways, uplinks and member interfaces. Each member has its own addresses. The owner summary can be null.
- `{"id":"nw-vm","sections":["compute","topology"]}` separates execution placement from interfaces. Each attachment hop includes `from`, `id`, `depth` and `type`. A walk stops at 32 visible edges per interface. Check `limited` and `ambiguous` before describing a path. Empty means no visible record. The separate `networks` section holds only direct memberships on the queried object.
- `blockwart.find` accepts `{"kind":"interface","vlan":20}`. Use `blockwart.trace` with `{"id":"nw-peer","ip":"10.20.0.7"}` to check outgoing route prefixes. Empty routes are a valid answer. Use `tunnels` and `incoming_tunnels` for VPN peers independently.

Create a new adapter with `blockwart.save_object` or `POST /api/save_object` using a fresh operation key. The server allocates the ID.

```json
{
  "key": "fixture-only-create-extra-nic",
  "rev": 0,
  "data": {
    "kind": "interface", "parent": "nw-vm", "name": "net2",
    "nic": {
      "type": "virtual", "addresses": ["10.20.0.8/24"],
      "assignment": "static", "mac": null, "tagged": "20"
    }
  },
  "wiring": {"member_of": "nw-lan-b", "attached_to": "nw-br-b"}
}
```

For edits request sections `data`, `rev`, `base` and `links`. Preserve the returned ID, parent and other data. Supply `rev` and `wiring.base` from that read. Only include links to change. An empty target removes a link. A stale base or an ambiguous replacement fails the entire save. A NIC has at most one direct network. Use `gateway` for its gateway or a network gateway. On a network use `uplinks_to` for its site uplink. Use `blockwart.link` with explicit edges and source bases for routes, tunnels and individual changes in a set. History records the item revision and link changes.

Omitted or null `mac`, `addresses` and `tagged` mean unknown. Use empty strings or an empty address array for explicit absence. Each address requires a prefix. Tagged VLAN lists support non-overlapping ranges from 1 through 4094. Set `untagged` to an integer VLAN ID, `"plain"` (frames without a VLAN ID), `"none"`, or null (unknown). Optional `pvid` records the ingress ID separately. For example `{"type":"switch_port","untagged":10,"pvid":10,"tagged":""}` models SW1. The other end can be `{"type":"physical","untagged":"plain","tagged":""}`. A path hop describes only that port's tagging. A VLAN number can occur at multiple sites. Filter by owner or check network identity before acting. Set `connection` to `unused` for a known spare port. See [tool schemas](../agents/tools.json) for the value sets.

## Execution lookup

Use the [mixed example](../examples/compute.json) to reproduce these JSON arguments through either HTTP POST /api/find or MCP blockwart.find. Use the same caller and apply normal pagination.

- `{"compute_type":"physical_host","parent":"lab-group"}` finds three machines.
- `{"execution_host":"metal-a","recursive":true,"compute_type":"service"}` finds the nested web and database services. Omit recursive for direct children only.
- `{"compute_type":"system_container","technology":"LXC","status":"active","runtime_state":"stopped"}` selects stopped, active LXC records independently of the provider.
- Use `blockwart.inspect` with `{"id":"lab-web","sections":["compute"]}`. Direct targets are in compute.direct. Up and down each include unique rows, depth, predecessor via, direct_count and limited. Each direction returns up to 64 rows. Use find for more. Unknown means no visible confirmed placement. Grouping and dependencies do not establish execution. Use inspect with schema=true for stable codes. Short search rows include classification and source. names_only omits this context.

For a shared source use blockwart.source with mode list, then configure with the ID, rev, provider, name, HTTPS base, target, ca, node_hosts and confirmed=true. Supply rebind=true and your own entry ID for changed trust or a replacement credential. Preview again and apply with the current plan. A disconnected URL requires confirm_new_source=true for a distinct inventory. Never send a credential value in source settings. Keep the 21-tool catalog small by using filters and sections.

For a remote client use only its approved [private MCP address](linux.md#private-lan). The host token test does not verify connectivity from another device.

## Inventory contacts

`blockwart.find` includes the effective `responsible` contact when known. Use the same parameters for REST at `POST /api/find`. To get only the contact and the object identity, send the following request.

```json
{"q":"example-service","select":["id","name","responsible"]}
```

Filter by exact account name, ID or `me` using `{"responsible":"example-agent","kind":"service"}`. For one known object use `blockwart.inspect` with `{"id":"service-id","sections":["responsible"]}`. The result includes account ID, current name, kind, active status and `inherited`. A missing contact is null in an explicit projection. If `ambiguous` is true, ask for a direct assignment. See [inheritance and access](catalog.md#inventory-contacts).

With the required rights, set `patch.responsible_id` to an active account ID using `blockwart.save_object` and the current revision. An empty string restores inheritance. Administrators can resolve the ID via the existing compact account list. History on the directly edited record tracks `responsible_id`. Re-read the effective contact when a placement or parent changes.

## Field ownership

Inspect the current revision and `sync.locked` before editing a managed object. CPU, memory and disk locks use `resources.cpu`, `resources.memory` and `resources.storage`, independent of array order. For an OS version alone, send `fields: {"os_version":"13"}` with the current ID, revision and a new key. Reserve `version` for the installed product.

Only when explicitly asked to take over a managed value, include the policy in the same `blockwart.save_object` request. An example for an authorized OS correction follows.

```json
{"id":"guest-id","rev":7,"key":"unique-operation-key","fields":{"os":"Debian GNU/Linux"},"sync_fields":{"fields.os":"manual"}}
```

Preview with `preview: true` to inspect effects. Use a fresh key for the committed write. The exception appears in `sync.overridden`. To cancel an exception, send `sync_fields: {"fields.os":"source"}` with the latest revision and no change to that value. `sync.resuming` lists fields waiting for a source value. A disabled option must first be enabled by an administrator. The entry in `history` records the account, access and `changes["fields.os"].sync`. The normal revision and edit checks apply to both actions. A manual policy never grants source administration.
