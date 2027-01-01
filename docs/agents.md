# MCP and the JSON API

[Documentation](README.md) · [Setup guide](../Agent-Start.md) · [Tool schemas](../tools.json) · [Skill](../skills/blockwart/SKILL.md)

## Connect an agent

Create a separate account and token under **Users & agents**. The first-run assistant can do this too. Start with the narrowest rights that support the task. Save the secret directly to the intended client's protected store. Use the generated configuration with its environment variable reference.

Use Streamable HTTP at `http://127.0.0.1:39741/mcp` on the same host and network namespace. For other ports use the URL from setup. A container or another machine has its own loopback. Keep the UI and API private. A remote connection requires a separately approved and verified private path to MCP.

For OpenClaw, use the generated task and [preview helper](../openclaw_setup.py). Check the profile and existing registrations. Apply the other agents' deny rules before adding a server, only after approval. Recheck when adding agents. The helper does not change the gateway. Confirm token validation, registration and a successful search from a fresh session separately.

For stdio use Python 3.10+ with arguments `-X`, `utf8` and the absolute path to [mcp.py](../mcp.py). Pass the token in the protected process environment as `BLOCKWART_TOKEN`. The optional `BW_TOOLS` allowlist narrows what the adapter advertises. Server permission checks still apply.

## Choose a small response

| Need | First request |
| --- | --- |
| Find by name or alias | `blockwart.find` with `{"q":"Atlas"}` |
| Select from several results | Add `"names_only":true` |
| Inspect a known service | `blockwart.inspect` with `{"id":"photos","sections":["name","data"]}` |
| Check a group of known objects | Send up to 12 IDs in `ids` with selected `sections` |
| Identify a dependency or route | `blockwart.trace` with `id` and either `to` or `ip` |
| Review a version change | `blockwart.history` with the object ID and `field` set to `version` |

After a successful authorized update, use `blockwart.save_object` with the current `id`, `rev`, a unique operation `key` and only the changed `fields`. Full `data` replaces a record. Reuse an operation key only for an identical retry. On conflict, refresh and reconcile. Links need current source bases. The [schemas](../tools.json) define the remaining inputs.

The four standard read tools expand to eight for ordinary editors and up to 21 for fully entitled administrators. Use `tools/list` for the actual token. Responses contain one JSON text payload. Requests supporting `if_none_match` can reuse the previous ETag.

## Optional private memory

Offer the [skill](../skills/blockwart/SKILL.md) and ask before managing a private shortlist. Use [blockwart_memory.py](../blockwart_memory.py) with the generated agent, URL and public token ID. Preview up to eight pinned IDs, then apply. For a daily refresh use the same command with `--apply` and omit `--pin`. Keep unrelated notes and the rest of MEMORY.md private. Review failed runs and perform a fresh lookup for stale facts. Scheduling is opt-in and happens outside the server.

## JSON API

Use POST to `/api/<operation>` with JSON and the Authorization Bearer header. For example send `{"q":"Atlas","names_only":true}` to `/api/find`. Use `/api/status` locally for basic startup and setup status. A 409 indicates a conflicting revision or identifier. A 401 requires fresh authentication. The server checks authorization on every operation. Do not copy tokens or plaintext safe results into chat or logs.

## Execution lookup

Use the [mixed example](../examples/compute.json) to reproduce these JSON arguments through either HTTP POST /api/find or MCP blockwart.find. Use the same caller and apply normal pagination.

- `{"compute_type":"physical_host","parent":"lab-group"}` finds three machines.
- `{"execution_host":"metal-a","recursive":true,"compute_type":"service"}` finds the nested web and database services. Omit recursive for direct children only.
- `{"compute_type":"system_container","technology":"LXC","status":"active","runtime_state":"stopped"}` selects stopped, active LXC records independently of the provider.
- Use `blockwart.inspect` with `{"id":"lab-web","sections":["compute"]}`. Direct targets are in compute.direct. Up and down each include unique rows, depth, predecessor via, direct_count and limited. Each direction returns up to 64 rows. Use find for more. Unknown means no visible confirmed placement. Grouping and dependencies do not establish execution. Use inspect with schema=true for stable codes. Short search rows include classification and source. names_only omits this context.

For a shared source use blockwart.source with mode list, then configure with the ID, rev, provider, name, HTTPS base, target, ca, node_hosts and confirmed=true. Supply rebind=true and your own entry ID for changed trust or a replacement credential. Preview again and apply with the current plan. A disconnected URL requires confirm_new_source=true for a distinct inventory. Never send a credential value in source settings. Keep the 21-tool catalog small by using filters and sections.

For a remote client use only its approved [private MCP address](linux.md#private-lan). The host token test does not verify connectivity from another device.
