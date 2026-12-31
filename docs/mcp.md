# MCP Server

**New integration? Start with the [Agent quickstart](agent-quickstart.md)** for
operator prerequisites, Python wrapper installation, a complete stdio client
configuration, and your first read-only search → full-context result. To set up
the application and create Example service first, use the
[human quickstart](quickstart.md).

Blockwart ships a local MCP stdio server named `blockwart-mcp`. Your client runs
this wrapper locally; it connects to the separately running Blockwart HTTP API.
No LLM is required on the Blockwart server. Transport and protocol lifecycle are
implemented by the official Python MCP SDK.

This page is the detailed reference: [configuration](#configuration),
[tool map](#tool-map), [tool selection](#agent-intent-guide), and
[wrapper/API compatibility](#wrapperapi-contract-evidence-and-controlled-refresh)
and the [client cutover checklist](#client-cutover-checklist).

See the [tool-by-tool assessment and workflow checks](mcp-tool-assessment.md)
for selection trade-offs and synthetic verification scenarios.

## Streamable HTTP

For a compatible remote client, use **`https://blockwart.example.org/mcp`**.
Neither the site root nor the REST base URL (`/api/v1`) speaks MCP. This
transport is optional; the local stdio wrapper still works independently.

1. To enable the route on the existing application listener, configure
   `BLOCKWART_MCP_HTTP_HOST=blockwart.example.org` (the exact Host header,
   including a non-default port if used, not a URL). Empty or unset disables it.
   The supplied Compose files do not forward this setting from `.env`.
   For Compose, explicitly set `BLOCKWART_MCP_HTTP_HOST` in the
   `blockwart` service's `environment` in a local override file.
2. Terminate HTTPS at a trusted reverse proxy. Forward POST to **/mcp**
   without redirects. Restrict backend access to that proxy, validate the
   public host and preserve Host, Authorization, Accept, Content-Type, Origin
   and MCP headers. Do not remove Origin: this non-browser endpoint rejects
   browser origins. Replace untrusted forwarding headers and configure
   `BLOCKWART_AUTH_TRUSTED_PROXY_CIDRS` only for actual trusted peers.
   Disable caching and request/response body and authorization logging.
   Limit body size to 1 MiB and set connection, upload and upstream timeouts.
   The application also caps request bodies at 1 MiB and admits at most 16
   concurrent MCP POSTs per worker (503 when busy).
3. Issue a **dedicated** service-account token with audience `mcp`. Use a
   separate account with only `catalog_viewer` for read-only access to current
   and future objects, Projects and their workspace content. This role alone
   cannot write, create Projects or read protected credential values. Audience
   is not a grant. Additional grants still apply. Send the bearer on **every**
   POST; never put it in a URL. No cookies or local wrapper are needed.
   Revocation, expiry and permission changes take effect on subsequent requests,
   not retroactively on completed or already authorized operations.

The official Python SDK (1.30.0) negotiates `2024-11-05`, `2025-03-26`,
`2025-06-18` and `2025-11-25` (default). Use a Streamable HTTP client
(2025-03-26 or later), not a legacy SSE client. Send JSON-RPC with
`Content-Type: application/json`, `Accept: application/json, text/event-stream`
and the negotiated `MCP-Protocol-Version` after initialization. Responses
use JSON; accepted notifications have no result. There is no long-lived
GET stream or DELETE endpoint (405), no issued session ID, and any supplied
`Mcp-Session-Id` is refused (404). Tools, schemas and errors are shared with
stdio; calls run through the same authenticated v1 routes in-process.
Successful HTTP admission alone does not write token-use timestamps. The
dispatched v1 route accounts for ordinary token use, so object update and
rename previews stay read-only across both transports. Invalid credentials
still use normal failure accounting.

The admission dependency must remain active until response processing ends.
This requires [FastAPI 0.118.0 or later](https://fastapi.tiangolo.com/advanced/advanced-dependencies/).
The supported lower bound is not a claim that every framework version was tested.

### Codex CLI example

Make the token available to the client as `BLOCKWART_MCP_TOKEN` through a
secret manager, then register only its variable name:

```bash
codex mcp add blockwart --url https://blockwart.example.org/mcp --bearer-token-env-var BLOCKWART_MCP_TOKEN
codex mcp get blockwart
```

Start a new client session with that environment and check the tool inventory.
For a first read use `blockwart.get_object_context` with an accessible object ID,
then `blockwart.list_project_records` with a Project ID and `kind: "page"`.

**Smoke evidence (2026-12-22):** In a disposable profile, Codex CLI 0.170.0
discovered the exact 49 tool names via its app-server. A separate Python MCP
SDK 1.30.0 client negotiated protocol `2025-11-25` without a session ID,
listed the same tools and read a host, the project list and a workspace page
as a catalog viewer. Both used ephemeral loopback HTTP and fixture data,
not a public HTTPS deployment.

Set up [disposable PostgreSQL](ci.md#disposable-postgresql-prerequisite) and
keep `BLOCKWART_TEST_PG_URL` exported. Run `pytest -q tests/test_mcp_http.py` to
repeat the [SDK socket smoke and authorization checks](../tests/test_mcp_http.py).
The HTTP tool tests also check that a viewer sees an owner's change to a
host's operating environment but cannot overwrite it, even with the current ETag.

## Wrapper/API contract evidence and controlled refresh

The registered `TOOLS` source produces one canonical manifest. It contains
only the tool name, description, input schema, and MCP annotations; tool and
JSON-object order are canonically serialized before its SHA-256 digest is
calculated. The explicit MCP contract version is currently `1`. The manifest
contains no token, header, API base URL, private endpoint parameter, principal,
agent, catalog record, credential, host, environment value, or timestamp.
The digest is an equality check, not a signature, provenance attestation, or
supply-chain proof.

The authenticated `GET /api/v1/mcp-contract` read returns the API build
revision, contract version, manifest digest, and tool count. The local wrapper
publishes the same four non-secret fields without extending MCP itself.

For stdio, set `BLOCKWART_BUILD_REVISION` in the [client environment](agent-quickstart.md#configure-a-stdio-mcp-client)
and in the shell running diagnostics. Use the full commit ID recorded with
`git rev-parse HEAD` in the clean checkout used to install **that wrapper**.
`pip install` does not set it. Replace the placeholder below and use the same
API URL and protected token source as the client:

```bash
export BLOCKWART_BUILD_REVISION=FULL_COMMIT_ID_HERE
blockwart-mcp --metadata
blockwart-mcp --doctor
```

`--doctor` uses the wrapper's already-configured authorized API connection and
prints one JSON diagnostic with exactly one `status`: `compatible`,
`incompatible`, or `unknown`. Compatibility is determined by build revision,
contract version, and manifest digest; tool count is evidence only. An
unavailable or malformed API metadata response is `unknown`, and does not
affect API readiness or normal MCP tool use.

If `manifest_digest` and `contract_version` agree but `build_revision` differs,
`--doctor` still reports `incompatible` / `wrapper_drift`. Check both builds:
an unset wrapper revision defaults to `unknown`, while the
[container quickstart](quickstart.md) supplies a commit ID. Verify the actual
installed revisions rather than copying the API's value to force a match.

To verify a separately materialized runtime tool list without exposing its
contents in the output, save its MCP `tools/list` result or its `tools` array
to a protected local file and run:

```bash
blockwart-mcp --validate-runtime-catalog /protected/path/mcp-tools.json
blockwart-mcp --doctor --runtime-catalog /protected/path/mcp-tools.json
```

The verifier exposes only the digest and count of the supplied list. Read
`runtime_catalog_status` for its comparison with the wrapper.
`--validate-runtime-catalog` makes no API call: a match gives
`runtime_catalog_status: compatible` but overall `status: unknown`. A mismatch
gives `incompatible` / `stale_runtime_catalog`. With `--doctor --runtime-catalog`,
`wrapper_drift` takes precedence over `stale_runtime_catalog`; check
`runtime_catalog_status` even when the API and wrapper disagree.

Controlled rollout is intentionally narrow:

1. Build/install the approved API and wrapper from the same revision, then
   run `blockwart-mcp --doctor` with the wrapper's updated build revision and
   existing protected token source.
2. If the wrapper is compatible but its materialized runtime list is stale,
   invalidate and refresh only that affected agent-scoped tool catalog. Keep
   the Telegram/OpenClaw conversation; `/new` and `/reset` are not required.
3. Re-run the diagnostic. Do not restart the global Gateway, Blockwart API,
   or other agents. If the scoped hot reload does not reach a long-lived
   process, restarting only the affected agent's Codex app server is the
   documented last-resort fallback.

This repository supplies the evidence and verifier only. It does not edit
OpenClaw configuration, refresh a foreign runtime, restart a process, deploy,
or obtain cross-agent rights.

CI proves two contract properties against an installed wheel from the same
commit: (1) the installed wrapper and the running API publish identical
metadata, and (2) a deliberately reduced materialized tool catalog (mirroring
the 2026-08-13 production drift of 26 API tools versus 21 wrapper tools) is
diagnosed `incompatible` through both the installed
`blockwart-mcp --validate-runtime-catalog` and the live
`blockwart-mcp --doctor` paths. The installed integration test proves that a
reduced catalog is rejected against a same-commit API; a genuinely stale
wrapper against a newer API is covered by the unit tests in
`tests/test_mcp_manifest_contract.py`, not by the installed smoke.

## Client cutover checklist

For an [offline cutover](deployment.md#offline-cutover-from-02), check **every**
installed client, including idle agents, shared launchers and automation.
Keep a private result per client and agent; one working wrapper is not proof
for the others.

1. **Inventory before downtime.** Record each transport, API target, actual
   executable and virtual environment or HTTP endpoint, installed revisions,
   package locks, Git and image pins, tool cache and approved service account.
   Check its [token source and audience](#configuration). Preserve previous
   settings and pins; record credential references only, never token values.
2. **Align and test on the isolated restore.** Use each real client runtime
   with its own authorized identity, isolated from live endpoints. For stdio,
   align the installed wrapper **and its launch/install pins** with the approved
   API commit. Verify `BLOCKWART_BUILD_REVISION` against that installation.
   Follow the [metadata and runtime catalog checks](#wrapperapi-contract-evidence-and-controlled-refresh);
   require `status` and `runtime_catalog_status` both `compatible` from
   `--doctor --runtime-catalog`. For [Streamable HTTP](#streamable-http),
   verify the server build and client protocol, not a local wrapper. For both,
   initialize a fresh connection, compare `tools/list` and schemas with the
   approved manifest and check the tools actually exposed to that agent.
3. **Check authority, not just discovery.** Run `blockwart.search` and
   `blockwart.get_object_context` on approved fixtures. Compare returned
   capabilities, visible detail, discover-only stubs and concealed results
   with that principal's expected scope. Include a permitted read and a
   denied or concealed control where applicable. For Project access check
   `blockwart.list_project_records` too. Direct grants alone omit inherited
   and global rights. Do not broaden grants, reveal Safe values or test
   mutations. Even authenticated reads and diagnostics can write usage
   or audit data; keep them off the live target before acceptance.
4. **Gate reconnection.** Confirm the intended live endpoint, pins and token
   binding without connecting. Stop on missing evidence, drift, unknown status
   or unexpected access. After acceptance repeat the read checks on the live
   route before releasing that client to automation. Writes require separate
   approval.

## Tool map

Both transports expose the same tools. The following list maps each tool to
its v1 API route or local implementation:

- blockwart.describe_schema -> local projection of the canonical domain object and
  relationship contracts (no API call)
- blockwart.search -> GET /api/v1/objects
- blockwart.get_inventory -> GET /api/v1/inventory (see [equipment and endpoints](home-inventory.md))
- blockwart.get_object_context -> GET /api/v1/objects/{object_id}
- blockwart.get_object_contexts -> POST /api/v1/object-contexts
- blockwart.list_projects -> GET /api/v1/projects
- blockwart.get_project_record -> GET /api/v1/projects/{object_id}/workspace/record/{record_id}
  (with `link_direction`: GET /api/v1/projects/{object_id}/workspace/research-links/{record_id})
- blockwart.get_project_overview -> GET /api/v1/projects/{object_id}/workspace/overview
- blockwart.list_project_record_events -> GET /api/v1/projects/{object_id}/workspace/events/{record_id}
- blockwart.act_on_project_record -> POST /api/v1/projects/{object_id}/workspace/actions/{record_id}
- blockwart.import_project_legacy -> POST /api/v1/projects/{object_id}/workspace/import-legacy
- blockwart.list_project_records -> GET /api/v1/projects/{object_id}/workspace/{kind}
- blockwart.save_project_record -> POST or PUT /api/v1/projects/{object_id}/workspace/{kind}[/{record_id}]
  (with `kind=research_link`: POST /api/v1/projects/{object_id}/workspace/research-links;
  [preview and commit](project-research-links.md))
- blockwart.list_project_record_history -> GET /api/v1/projects/{object_id}/workspace/history/{record_id}
- blockwart.search_project_workspace -> GET /api/v1/projects/{object_id}/workspace/search
- blockwart.search_workspaces -> GET /api/v1/workspace/search
- blockwart.list_project_chronology -> GET /api/v1/projects/{object_id}/chronology
- blockwart.append_project_chronology -> POST /api/v1/projects/{object_id}/chronology
- blockwart.list_comments -> GET /api/v1/objects/{object_id}/comments
- blockwart.list_audit_events -> GET /api/v1/objects/{object_id}/audit-events
- blockwart.add_comment -> POST /api/v1/objects/{object_id}/comments
- blockwart.get_context -> GET /api/v1/context
- blockwart.get_attention -> GET /api/v1/attention
- blockwart.get_activity -> GET /api/v1/activity
- blockwart.get_source_coverage -> GET /api/v1/source-coverage
- blockwart.query_graph -> GET /api/v1/graph
- blockwart.credential_safe -> POST /api/v1/objects/{object_id}/safe
- blockwart.create_child -> POST /api/v1/objects/{parent_id}/children
- blockwart.create_root -> POST /api/v1/roots
- blockwart.service_version -> GET or POST /api/v1/objects/{object_id}/service-version, POST /api/v1/objects/{object_id}/service-version-preview
- blockwart.update_object -> PUT /api/v1/objects/{object_id}
- blockwart.preview_object_update -> POST /api/v1/objects/{object_id}/update-preview
- blockwart.rename_object -> POST /api/v1/objects/{object_id}/rename
- blockwart.preview_object_rename -> POST /api/v1/objects/{object_id}/rename-preview
- blockwart.delete_object -> DELETE /api/v1/objects/{object_id}
- blockwart.relationship_batch -> POST /api/v1/relationship-batch
  ([preview, apply and recovery example](api-v1.md#atomic-relationship-batches);
  up to 32 ordered upserts, no deletes; check every outcome before applying).
- blockwart.create_relationship -> POST /api/v1/objects/{object_id}/relationships
- blockwart.delete_relationship -> DELETE /api/v1/objects/{object_id}/relationships
- blockwart.create_attached_device -> POST /api/v1/objects/{parent_id}/attached-devices
- blockwart.create_service_credential_reference -> POST /api/v1/objects/{service_id}/credential-references
- blockwart.get_device_graph -> GET /api/v1/objects/{object_id}/device-graph
- blockwart.get_network_path -> GET /api/v1/objects/{object_id}/network-path
- blockwart.get_network_topology -> GET /api/v1/objects/{object_id}/network-topology
- blockwart.get_object_access -> GET /api/v1/objects/{object_id}/access
- blockwart.search_principals -> GET /api/v1/objects/{object_id}/access/principals
- blockwart.list_admin_principals -> GET /api/v1/admin/principals
- blockwart.get_admin_principal -> GET /api/v1/admin/principals/{principal_id}
- blockwart.list_own_direct_grants -> GET /api/v1/auth/me/direct-grants
- blockwart.list_admin_principal_assignments -> GET /api/v1/admin/principals/{principal_id}/assignments
- blockwart.preview_grant_scope -> GET /api/v1/objects/{object_id}/access/preview
- blockwart.create_grant -> POST /api/v1/objects/{object_id}/access/grants
- blockwart.update_grant -> PUT /api/v1/objects/{object_id}/access/grants/{grant_id}
- blockwart.revoke_grant -> DELETE /api/v1/objects/{object_id}/access/grants/{grant_id}
- blockwart.adopt_ownerless_object -> POST /api/v1/objects/{object_id}/access/adoption

All read tools consume the API's current shared policy. An explicit active
`catalog_viewer` service principal therefore receives exactly `discover` and
`read` across current and future catalog objects for search, context, counts,
relationships, comments, audit, and coverage, with the same concealment and
field redaction as REST and UI. Additive object grants can authorize existing
write tools only at their explicit object/subtree scope; the global viewer
source itself never authorizes a write. An MCP token, platform admin, or login
alone never implies catalog viewing, and role revocation applies on the next
upstream request and invalidates policy-bound cursors.

## Versioned agent read projections

`blockwart.search`, `blockwart.get_context`, and
`blockwart.get_object_contexts` accept the versioned closed `projection`
profile (`compact`, `context`, or `full`) and the closed `fields` mask.
Projected pages publish one `capability_sets` table; each item refers to its
exact effective permission set with `capability_set`. This saves repeated
capability blocks without conflating different rights. Identity, revision,
visibility, authorization, cursor, concealment, and strong ETag semantics are
unchanged. No projection argument retains the historical complete response.

The bounded comment/chronology preview is independently controlled by
`include_recent_comments`. It is off by default for `compact` and `context`,
so discovery and batch reads do not fetch it unnecessarily. `list_comments`
remains the full opaque-cursor history. `get_object_context` remains a
single-object full read.

`blockwart.describe_schema` can narrow its local generated contract to one
`kind`, one `write_intent`, and closed `sections`: `object_fields`,
`write_intents`, `minimal_example`, `relationships`, and `errors`. See
[Agent read projections](agent-read-projections.md) for the precise profiles,
field-mask vocabulary, synthetic budget evidence, and recommended adoption
ladder.

### Fit a batch into a client result budget

For example, call `blockwart.get_object_contexts` with
`{"object_ids":["orbit","relay"],"max_result_bytes":48000}`. Omitting the
option adds no client limit. The inclusive range is 512–262144 bytes; 512
leaves room for either budget error. The wrapper counts the complete compact
UTF-8 JSON serialization of the MCP `CallToolResult`, including `isError`,
the content array, text block, nulls in the payload and escaping the inner
JSON as a string. Quotes, backslashes and Unicode escapes can make this much
larger than the REST response. Leave headroom for JSON-RPC, transport and
client formatting **outside** this count. A 64,000-character display limit
is not 64 KiB. This option is not sent to REST or used to paginate a query.

1. Deduplicate IDs by first occurrence *before* grouping. On `isError` with
   `error.code=batch_result_too_large`, halve the group and retry both halves
   with the same profile, field mask and comments option. Preserve order;
   resolve each page's capability references against its own table.
2. On `object_result_too_large` there is only one unique ID. Stop splitting.
   For a status question try `"projection":"context","fields":["monitoring"]`;
   for a replacement write use a client that can receive the entire authorized
   full read with its current strong ETag. Never submit a clipped or projected
   document, stub or concealed placeholder as a replacement.
3. The independent [HTTP response ceiling](api-v1.md#post-apiv1object-contexts)
   can reject a request first with `413 payload_too_large`. Reduce groups as
   above; for one ID try a full single-object read with adequate client space.
   No automatic downgrade or partial success. Separate calls are not a
   snapshot; re-read changed revisions before acting.

## Agent intent guide

For the end-to-end read/prepare/write/verify sequence and error recovery, start
with the [Agent quickstart](agent-quickstart.md).

Choose the smallest tool that directly answers the intent:

- Call `blockwart.describe_schema` before any object or relationship write. It
  returns the canonical writable kind contract (required, optional, and
  forbidden nested data paths, JSON types, enums, reference kinds, bounds,
  normalization, forbidden secret key names, lifecycle/health semantics, and
  one minimal valid example per write intent) and, under `relationships`, the
  canonical relationship contract (the closed relationship vocabulary, the
  accepted directed endpoint kinds per type, the endpoint predicates, the
  type-dependent metadata fields and enums, the graph rules, the
  revision/no-op semantics, and the rejection catalog). Both are generated
  from the domain registries with no catalog data or credentials, so a
  published contract cannot drift from server-side validation. The optional
  `kind` argument narrows both the kind contract and the relationship types
  that accept that kind as an endpoint; the published relationship vocabulary
  stays complete. For object creation or replacement, request one `kind`, one
  `write_intent`, and `sections: ["object_fields", "write_intents", "minimal_example"]`; add
  `relationships` or `errors` only when that write needs them. Every write
  intent also publishes its `creation_path` (`placement_child`,
  `disconnected_root`, `attached_device`, `service_bound_reference`, or `null`
  for an update) and an `authorization` block naming the object permission and
  the argument whose object must hold it, the grant roles and catalog roles
  that carry it, or — for root creation — the root kinds each catalog authority
  covers. Compare it with the target object's `capabilities` before writing
  instead of discovering a missing capability through denials.
  For relationship changes omit `write_intent`; neither relationship tool is
  an object write intent. For example, use
  `{"relation_type":"depends_on","sections":["relationships","errors"]}`.
  The optional `relation_type` (enum generated from the relationship registry)
  narrows only the `relationships` section to that one type: its `types` entry
  plus just the endpoint predicate and graph rules it uses; the closed
  `relation_types` vocabulary, `metadata_policy`, and `command_semantics` stay
  intact and `errors` stays independent and unfiltered. An unknown value, a
  type that does not accept `kind`, or a `sections` list without
  `relationships` is rejected as `invalid_arguments` with one detail located at
  `relation_type` (`value_not_allowed` or `field_not_allowed`); the request is
  never broadened. Omitting it keeps the existing payload byte-for-byte.
  Synthetic sizes (compact JSON): complete contract 158167 bytes;
  `kind=device` + `sections=["relationships"]` 17997 bytes; adding
  `relation_type=attached_to` 4830 bytes (~4 bytes/token: ~39.5k, ~4.5k, ~1.2k).
- Use `blockwart.get_object_context` when the exact object ID is already known.
- Use `blockwart.get_object_contexts` when several exact object IDs are already
  known and their authorized contexts must be retrieved in one bounded
  read-only roundtrip. It accepts up to 20 IDs, preserves input order after
  deduplicating by first occurrence, and returns one result item per unique ID:
  a full detail context (field-equivalent to `get_object_context`, including the
  write-ready ETag and the five newest comments) for readable objects, a strict
  stub for discover-only objects, and a concealed placeholder for objects the
  caller cannot discover or IDs that do not exist. Concealed and missing IDs are
  indistinguishable; the placeholder carries only the requested ID. Use
  `get_object_context` for a single ID and `get_context` to search by attribute.
  For a candidate batch, set `projection=compact`; use `context` only after
  narrowing the set, and request the comment preview explicitly when needed.
- Use `blockwart.get_context` to find assets or services by name, kind, parent,
  endpoint, state, or provenance. Start with `projection=compact` for broad
  discovery, then use `projection=context` for a bounded working set.
- Use `blockwart.search` with `projection=compact` for candidate lists. With a
  `q` term, pass `sort=relevance` to receive the published rank ladder instead
  of the default `id` order.
- Use `blockwart.get_attention` first when the intent is "what needs work?".
  It returns one deduplicated, severity-ordered list over the signals
  Blockwart already records, so an agent does not have to page the whole
  catalog and re-derive them. It performs no probe and no source read.
- Use `blockwart.get_source_coverage` to inspect the latest recorded inventory
  coverage/drift snapshot. Its default mapped scope follows object visibility;
  the full source-only scope requires platform-admin authority.
- Use `blockwart.query_graph` with a typed `start_ref` for [paths and
  backlinks](graph-queries.md), or open the [Graph explorer](graph-explorer.md)
  in the browser. Set `direction="impact"` to trace possible
  effects across documented dependencies and Project links, not observed
  failures. Check `truncated` before reporting coverage; a truncated result
  is incomplete.
- Use `blockwart.get_device_graph` for attachments, `blockwart.get_network_topology`
  for network memberships and uplinks, and `blockwart.get_network_path` for a
  documented route to a destination. None tests live reachability.
- Use `blockwart.get_object_access` only for grants and effective permissions;
  access data is deliberately separate from catalog details.
- Before any Owner-grant change, read `owner_coverage` from
  `blockwart.get_object_access`. When `state` is `ownerless`, stop: ordinary
  grant tools return `object_has_no_owner_use_adoption_flow` and retrying does
  not help. Only when `adoption_available` is true may the caller use
  `blockwart.adopt_ownerless_object` with the access ETag; afterwards read the
  access resource again and verify the target principal's effective Owner
  source. `get_attention` lists such objects as `access_owner_missing`.
- Use `blockwart.list_comments` for the complete newest-first operational
  comment timeline and `blockwart.add_comment` to append a Markdown work note.
  Use `blockwart.list_audit_events` for the separate immutable system audit
  timeline. The five newest comments are already included by
  `get_object_context`; audit events are not.
- Use `blockwart.list_projects` for the focused, authorized Project overview.
  For [triage](projects.md#compact-project-triage) try `projection=compact`,
  `project_status=active`, `max_result_bytes=48000` and follow every cursor.
  Actions are never shortened. On `payload_too_large` increase the budget
  and retry the same cursor rather than skipping a project.
  Use `blockwart.list_project_chronology` and
  `blockwart.append_project_chronology` for the seven-kind professional history;
  this never promotes text into reviewed canonical Project fields. Project
  contexts also carry the five newest entries.

For example, `blockwart.get_context` with `q="n8n"` and `kind="service"`
returns matching service details in one MCP call. Type-specific aliases such as
`get_service_details` or `get_asset_details` would duplicate this contract and
are intentionally not added.

Every readable full detail contains `revision` and its current strong `etag`
(`"rev-N"`). Pass that `etag` byte-for-byte as `if_match` to `update_object`,
`delete_object`, `create_service_credential_reference` or relationship tools.
Use the access-resource ETag for access-management writes. A fresh read after
a successful non-delete mutation supplies the next current value;
deletion leaves no object or successor ETag to read. Discover-only stubs
contain neither field, so they cannot be used to infer or attempt a write
precondition.

Build a replacement from the full `objects[0]` returned by
`blockwart.get_object_context`, using the [REST writable fields](api-v1.md#put-apiv1objectsobject_id).
For assets, set `object.health` from the read's `manual_health`, **not** its
effective `health`. Do not send `manual_health` itself. For a summary-only edit
check that the preview changes neither `/health` nor `/status`. To place the
service in maintenance instead, explicitly set `object.health` to `maintenance`.

For Project and Runbook replacements, also pass `links_tag` from
the **same full read** as `if_links_match` on both `preview_object_update`
and `update_object`. This [link condition](security.md) is required to remove
or replace visible links. A missing or stale condition can cause `412` even
with an unchanged object ETag: re-read, reconcile the links and preview again.

For *only* a Service's reported running version, use
[`blockwart.service_version`](service-version-update.md): read the current value,
preview and apply with the same object ETag, then read back. The tool is
write-capable even though read and preview do not mutate the object.
This does not deploy software. Keep [deployment history](deployment-history.md)
separate where appropriate.

`blockwart.preview_object_update` takes the same arguments as
`blockwart.update_object`: `object_id`, `if_match`, the complete `object` and,
when applicable, `if_links_match`. It requires the same effective metadata or
content update authority but is annotated read-only. It returns REST's bounded
redacted diff, canonical no-op answer, base and expected result revision/ETag,
complete safe-diff digest and versioned preview digest. A preview creates no
lock or reservation. Use the original conditions for the real update; if they
no longer match, the update fails.

For `credential_reference`, `data.reference` is protected separately from
metadata. `read_reference_content` controls its values in direct, batch and
context reads, responses, previews and history. `write_reference_content`
controls replacement through `update_object` without implying content read;
a content-only writer must preserve all metadata. Omitted `reference` is
preserved; explicit `{}` clears it. Ordinary `write` cannot change it.
Explicit blind replacements always advance the revision, including equal values;
previews publish one fixed redacted replacement, never equality, existence, or
shape of hidden content. History/activity likewise show one opaque replacement,
not hidden equality or leaf counts. Typed target checks never exempt an explicit
blind proposal merely because its value matches hidden content; exemptions are
location-specific for unchanged, preserved fields. Omission retains normal no-op behavior.
Delegate the additive `reference_content_reader` / `reference_content_editor`
roles with `self` scope on the reference itself. Existing Viewer/Editor and
Global Catalog Reader grants gain neither capability; Owner and Global Catalog
Owner keep both. `get_object_access` includes effective permissions, and
`preview_grant_scope` accepts an optional `role` to validate the target and
return its proposed permissions. The stored field schema and provider set
remain unchanged. See [the field boundary and migration policy](auth-rbac.md).

For an Owner assignment on a Host or System that includes its placed services,
use `role: owner` and `scope: subtree`. First call `blockwart.preview_grant_scope`
with both fields and inspect the affected objects. Then pass the same role and
scope explicitly to `blockwart.create_grant` with the current ETag; MCP does not
supply a scope default. `owner/self` covers only the anchor. `owner/subtree`
follows only canonical `hosts` placement, including future descendants; it does
not follow other links. Use `owner/responsibility` only when the broader
[operational scope](auth-rbac.md#explicit-operational-responsibility-revision-0032)
is intended.

To change only a display name, `blockwart.rename_object` takes `object_id`,
`new_label`, and `if_match` and nothing else, for every nameable kind. It
requires the dedicated `rename` capability rather than general `write`, changes
only the common top-level `label`, and leaves object ID, kind, references,
relationships, placement, status, lifecycle, health, summary, kind-specific
data, and grants untouched. Renaming to the current label reports
`changed = false` without advancing the revision.
`blockwart.preview_object_rename` takes the same arguments, is annotated
read-only, and returns the exact rename diff, the canonical no-op answer, the
base and expected result revision/ETag, and the same digests as the update
preview. It creates no lock or reservation either.

For `service`, the same generic context and object write tools carry the
canonical bounded `data.components` document. `blockwart.describe_schema`
publishes its local identity, role, direction, cycle, limit, ordering, and
inheritance contract. No component-specific MCP tool is added; discover-only
stubs expose no component count or structure. See
[Service-local components](service-components.md).

Those same generic tools carry opt-in `data.monitoring`; no monitoring-specific
MCP tool is added. `blockwart.describe_schema` publishes its closed document,
provider, interval bounds, target semantics, observation vocabulary, and
maintenance precedence. Readable service summaries/contexts return the same
provider-neutral monitoring projection and effective health as REST v1.
Compare `monitoring.manual_health` with the current check state and freshness;
`health_disagreement` flags a fresh healthy/down conflict. The same evidence
appears in `service_status` on [relevant attention rows](attention.md).
It does not create another incident or change operational filtering.
Discover-only stubs receive no configuration, target, observation, freshness,
timestamp, or count. Acquisition, force-check, allowlist mutation, and Gatus
runtime-source registration are not MCP operations. See
[Service monitoring](service-monitoring.md).
A malformed present monitoring document uses the same redacted
`invalid_monitoring_config` projection as REST and never falls back to a
provider or interval.

For `host` and `system`, the generic object read/write tools preserve the
ordered manual `data.installed_software` list byte-for-byte, including opaque
version strings. `blockwart.describe_schema` publishes its closed entry shape,
required fields, HTTP(S)-only URL format, kind restrictions, and field-accurate
violations directly from the domain registry. Its URL field retains
`format: uri` and adds the same JSON Schema HTTP(S)-prefix `pattern` published
through OpenAPI. MCP performs no URL retrieval, software discovery, release
monitoring, or update operation.

## Tool assessment

This table assesses **selected tools**, not the complete [tool map](#tool-map).
`directly sufficient` means the tool already performs one bounded intent.
`response improved` means the operation now returns a complete result proof.
An `intent tool` bundles lower-level API concerns behind one agent call.

| Tool | Primary agent intent | Assessment | Rationale |
|---|---|---|---|
| `describe_schema` | Read the writable object and relationship contract | `directly sufficient` | Projects the canonical domain schema and relationship registries locally with no catalog data, so the published contract cannot drift from server-side validation. |
| `search` | Find compact candidates | `directly sufficient` | Avoids full detail payloads when selecting an object; the shared search contract adds exact ref/label modes, the operational filter, and the published relevance ladder. |
| `get_object_context` | Read one known object | `directly sufficient` | Returns full authorized catalog context and its write-ready ETag by ID. |
| `get_object_contexts` | Read several known objects | `directly sufficient` | One bounded roundtrip for up to 20 known IDs; each detail item is field-equivalent to `get_object_context`, stubs and concealed/missing IDs keep the exact single-read concealment rules, and comments/objects/relationships are loaded in bounded snapshots. |
| `list_comments` | Read an object's operational timeline | `directly sufficient` | Preserves the dedicated newest-first, opaque-cursor resource. |
| `list_audit_events` | Read an object's system audit timeline | `directly sufficient` | Projects the existing redacted newest-first audit page without mixing in comment content. |
| `add_comment` | Append an operational work note | `directly sufficient` | Keeps Markdown source and idempotency explicit without exposing audit internals. |
| `get_context` | Find objects and read details | `directly sufficient` | Search, filters, full details, and per-object write-ready ETags already share one call. |
| `get_attention` | Find what currently needs work | `directly sufficient` | Projects the shared application attention resolver: one closed category, severity, reason-code, and signal-state vocabulary over record and relationship integrity, placement, manual lifecycle, monitoring, endpoints, provenance, critical-service Runbook readiness, knowledge review, task deadlines, and source coverage, deduplicated to one item per target and category. |
| `get_source_coverage` | Inspect source inventory coverage and drift | `directly sufficient` | Projects the authorized REST snapshot with identical filters, state vocabulary, digest-bound cursor, and no workspace access. |
| `create_child` | Create a placed child | `intent tool`, `response improved` | Resolves the parent internally and proves placement, ownership, revision, and idempotency. |
| `create_root` | Create a disconnected catalog root | `intent tool`, `response improved` | Requires an already active principal whose catalog role covers the kind: `catalog_owner` for every kind, `project_creator` for `project` only. Proves ownership, revision, idempotency, and the absence of a placement parent at creation. Never mutates any catalog role. |
| `service_version` | Record a running version | `directly sufficient` | Read, preview and conditionally set or clear only the version; no deployment. |
| `update_object` | Update one known object | `directly sufficient` | Uses the current object ETag plus `if_links_match` for visible link removals or replacements. |
| `preview_object_update` | Review one proposed full-object update | `directly sufficient` | Uses the exact update arguments and shared plan, but returns only the bounded redacted diff and digest without mutating catalog or authentication state. |
| `rename_object` | Change only one object's display name | `directly sufficient` | Carries the resource, the proposed label, and the precondition only, so a display-name change needs neither a reconstructed object document nor general write authority. |
| `preview_object_rename` | Review one proposed rename | `directly sufficient` | Uses the exact rename arguments and shared plan, and its single `/label` diff entry is also the published evidence that no other path changes. |
| `delete_object` | Delete one known object | `directly sufficient` | The destructive action and current ETag remain explicit. |
| `create_relationship` | Link existing objects | `directly sufficient` | Its flat agent schema carries the closed relationship vocabulary and metadata fields; `describe_schema` exposes the type-dependent rules. Its response contains the exact relationship, metadata, revision, and ETag. |
| `delete_relationship` | Unlink existing objects | `directly sufficient` | The exact edge and current ETag remain explicit; the same closed vocabulary applies. |
| `create_attached_device` | Create and attach one device | `intent tool`, `response improved` | Resolves the parent internally and proves the attachment, metadata, ownership, revision, and idempotency. |
| `create_service_credential_reference` | Record where one service access method's credential is kept | `intent tool`, `response improved` | Bundles metadata creation, the single access-method link, and the caller's Owner/self assignment into one atomic, idempotent, ETag-bound call that needs only the service-scoped `create_credential_reference` capability, never `catalog_owner` or `write` on the service. |
| `query_graph` | Trace dependencies and possible impact | `directly sufficient` | Returns bounded paths through visible catalog and Project links; check `truncated`. |
| `get_device_graph` | Inspect device attachments | `directly sufficient` | Returns the authorized `attached_to` graph with link metadata. |
| `get_inventory` | Find equipment or published listeners | `directly sufficient` | Same-row endpoint filters and documented targets; no live checks. |
| `get_network_path` | Explain a documented destination | `directly sufficient` | Visible memberships, longest prefix and routing dependencies; no probes. |
| `get_network_topology` | Inspect network paths | `directly sufficient` | Returns bounded direct or inherited paths with metadata and truncation state. |
| `get_object_access` | Inspect access | `directly sufficient` | Separates direct grants from effective permissions. |
| `search_principals` | Select a grant principal | `directly sufficient` | Keeps principal choice explicit before a security write. |
| `list_admin_principals` | List platform principals | `directly sufficient` | Provides bounded, cursor-paginated administrator discovery. |
| `get_admin_principal` | Read one platform principal | `directly sufficient` | Legacy full detail remains unchanged; large assignment lists may exceed tool output limits. |
| `list_admin_principal_assignments` | Page principal assignments | `directly sufficient` | Separately pages direct grants or individual effective grant sources with bounded cursor results. |
| `list_own_direct_grants` | Inventory the caller's own direct grants | `directly sufficient` | Self-only, read-only, cursor-paginated `{target_kind, target_id, role, scope}` items with optional `role` filter; takes no principal argument and needs no platform or catalog role. |
| `preview_grant_scope` | Preview grant coverage | `directly sufficient` | Makes subtree impact visible before mutation. |
| `create_grant` | Add object access | `directly sufficient` | Principal selection and the access-resource ETag stay explicit. |
| `update_grant` | Change object access | `directly sufficient` | No hidden create/update branching or automatic CAS retry is introduced. |
| `revoke_grant` | Remove object access | `directly sufficient` | Destructive intent, grant ID, and current ETag stay explicit. |
| `adopt_ownerless_object` | Recover an ownerless object | `directly sufficient` | Catalog-owner only; refuses once any Owner exists, so it never bypasses Owner-only grant rules. |

`blockwart.search` and `blockwart.get_context` accept every catalog kind, including
`runbook` and `project`.

Both tools share one typed search contract with REST v1 and the Agent API. The
`q` term is at most 200 characters and is compared only against the closed
server-defined projection: the canonical `kind:id` reference, the id, the
label, structured domain fields, the top-level summary, and explicitly
allowlisted bounded fields. The serialized data document, the provenance
header, and imported source or migration metadata are never searched, so
generic boilerplate cannot match or outrank a useful record.

`match` selects `normal` (default), `exact_ref` for an exact canonical
`kind:id` or exact id, or `exact_label` for an exact normalized label (Unicode
NFKC, collapsed whitespace, trimmed, case-folded). `operational_only=true`
excludes inactive and deleted status, the retired asset lifecycle, and the
retired canonical Runbook and Project states; it is a detail filter
and therefore excludes discover-only stubs. `sort` additionally accepts
`relevance`, whose precedence is exact ref/id, exact label, identity,
structured domain field, summary, and other allowlisted field, with the label
and then the id as the stable tie-breaker. The default sort stays `id`, so an
existing call keeps its order. Readable results carry the bounded
`search_snippet` documented in `api-v1.md`; discover-only stubs never do.

Both tools publish hard page-size bounds in their schema: `search` accepts
`limit` 1..50 (default 10) and `get_context` accepts 1..20 (default 5). A
rejected `limit` returns the narrowly scoped field-accurate error described in
`api-boundary-contract.md`, carrying the field name, the allowed range, and the
received value as a bounded integer. Every other rejected read argument keeps
the opaque `invalid_arguments` shape and is never echoed.
Both tools also forward v1's structured `parent`, `ip`, `port`,
`endpoint_type`, `protocol`, `exposure`, `status`, `lifecycle`, and `health`
filters; canonical Project `project_category` and `project_status`; canonical
Runbook `runbook_status` and `runbook_risk`; authorized `related_object` for
Projects and Runbooks; plus canonical `source_type` and computed `stale`,
`cursor`, `sort`, `direction`, and optional `include_total`.
Resolved context comes from the same service implementation used by REST.
`blockwart.get_network_topology` returns the same policy-projected direct or
inherited paths, completion states, relationship metadata, and truncation signal
as API v1; it does not reconstruct topology in the MCP wrapper.
`blockwart.get_network_path` accepts `object_id` and an optional destination IP
(`destination`); see [documented network paths](network-paths.md) for examples.
All tools require a service-account token and receive exactly that
principal's authorized detail/stub projection.

`blockwart.get_attention` accepts exact `category`, `severity`, `reason_code`,
`signal_state`, and `kind` filters plus `limit`, `cursor`, `direction`, and
`include_total`. It returns REST's `summary` and item page unchanged, so the
tool cannot hold a second copy of the vocabulary. Every item is bounded: a
closed classification, a fixed English description, an optional `detail_code`
from an existing closed domain vocabulary, an optional evidence timestamp, and
one authorized `kind:id` navigation reference. No message, exception text,
endpoint, path, credential, or source excerpt is part of the contract.

Overdue project tasks use the shared `task_deadline_overdue` reason
(`task_deadline`, `warning`, `current`). The target is a `project_record` UUID
with direct workspace `detail_path`, `record_id`, and `project_label`;
`object_id`/`kind=project` name its containing Project. `kind=project` includes
these tasks. READ authorization, effective status, strict due-date boundary,
and next-query lifecycle updates are identical to REST and the browser.

`blockwart.get_activity` forwards REST's authorized activity page and its
`total_status`: `not_requested`, `exact`, or `budget_exhausted`. When the
bounded exact count cannot finish, `total` is `null`; pagination remains
available through `next_cursor`.

The call is a read. It triggers no probe, no source file access, no network
lookup, and no catalog, audit, comment, coverage, or observation write, and it
has no remediation mode: correcting a signal uses the ordinary authorized write
tools. Only readable objects contribute items; discover-only stubs contribute
none. Applicable Runbooks and canonical relationship diagnostics are resolved
from the authorized source projection. Concealed and absent relationship
targets both produce the same generic unresolved signal on a readable
source/endpoint; diagnostic prose, target identity, existence state, and related
references are not returned. Source-only coverage facts stay behind the
platform-admin `scope=all` boundary of `blockwart.get_source_coverage`. Planned,
retired, and finished records, and services without enabled monitoring, are
excluded rather than reported as incidents; declared maintenance suppresses
the observed incident; stale or missing evidence stays `stale` or `unknown`.
See `attention.md`.

`blockwart.get_source_coverage` accepts exact `source`, `classification`,
`state`, and `target_kind` filters plus `scope`, `limit`, `cursor`, `direction`,
and `include_total`. It directly returns REST's compact summary and detail page.
The default `mapped` scope contains only mappings to objects the principal may
read. `scope=all` includes unmapped, intentionally excluded, missing, and
orphaned source facts and requires the explicit platform `admin` role. Counts
are computed after that authorization from the same filtered rows as the page.
The platform role does not bypass object ACLs; concealed existing mappings stay
absent in both scopes.
Cursors bind the principal/policy, normalized filters, ordering, page size, and
authorized snapshot digest.

The MCP process does not read source files for this tool. It only performs the
authenticated API GET; the API in turn projects an already-recorded sanitized
snapshot. Coverage means an inventory entry is accounted for, not that the
linked reference content has been stored. Neither the tool schema nor its
output contains source excerpts, arbitrary private file content, or credential
values.

Each tool call validates an upstream correlation ID or generates one, then sends
`X-Correlation-ID` on every outgoing API request. API security events and object
audits therefore retain the same context. Production MCP errors and logs contain
only operation, stable code, channel, and correlation ID; exception text,
tracebacks, headers, cookies, tokens, and payloads are excluded.

Write tools use the same command, validation, policy, ETag, idempotency, audit,
and rollback implementation as REST and the browser UI. Update and delete
arguments carry the last full-read body `etag` unchanged as `if_match`.
To remove or replace visible Project or Runbook links, also pass that
read's `links_tag` as `if_links_match` on preview and update. Child creation
carries an `idempotency_key`; the API bearer token remains runtime configuration,
never a tool argument. Delete tools publish MCP's destructive annotation.

The preview tool uses the planning half of that update command and the same
field-accurate failures, but performs no write, token-use timestamp update, or
denial audit. Its output and digests use only the safe redacted preview
contract; raw object documents and concealed typed identities are absent.

`blockwart.add_comment` carries `object_id`, exact Markdown `body`, and
`idempotency_key`. It intentionally has no `if_match`: appends are independent,
advance the object revision atomically, and never overwrite timeline entries.
The result and `blockwart.list_comments` return source plus format, not rendered
HTML. Markdown safety and migration behavior are specified in
`object-comments.md`.

`blockwart.create_relationship` and `blockwart.delete_relationship` publish
flat, agent-readable input schemas with the five required arguments:
`object_id`, `if_match` (the current ETag), `from_ref`, `relation_type`, and
`to_ref`. The closed `relation_type` enum and union of published `metadata`
fields come from the domain registry. Type-dependent metadata rules remain in
`blockwart.describe_schema` and in the server's registry-derived validation
schema; they are enforced before any upstream request. The public input schema
omits top-level `allOf` conditions because the agent-tool projection renders
them as `unknown` intersections. `depends_on` and the other non-link types
therefore still accept no link metadata, `attached_to` exactly its five link
fields, and `uplinks_to` those plus `mode`. `blockwart.create_attached_device`
publishes exactly the `attached_to` metadata fields. Creating an existing
triplet replaces its canonical metadata and an identical document is a no-op
with `changed: false`; delete matches the triplet only, independent of metadata.
Endpoint predicates, duplicates, primary conflicts, and cycles depend on
stored state and remain upstream conflicts.

For a limited client, use [audit summaries and event parts](audit-event-parts.md):
`projection=summary` pages the timeline. Use `projection=part` with the selected
`event_id` and only its continuation cursor to read the complete redacted event.

By default, `blockwart.list_audit_events` carries `object_id`, `limit`, the opaque
`cursor`, and optional `include_total`. It directly projects
`GET /api/v1/objects/{object_id}/audit-events`, preserving the REST default
limit of 50, the 1..100 bounds, fixed `created_at desc` order, redacted event
shape, and page metadata. Missing, undiscoverable, and discover-only objects
all remain concealed as `404 not_found`; cursors remain bound to the principal,
effective policy, object, resource, sort, and direction. Audit events never
contain or inline operational comment bodies.

`blockwart.create_child` and `blockwart.create_attached_device` execute the
unchanged API command and resolve its authoritative typed parent inside the
same MCP call. Their additive result fields are:

- `parent_ref`: the typed parent reference;
- `relationship`: the exact `hosts` or `attached_to` edge and metadata;
- `owner_assignment`: the API command's atomic Owner/self assignment to the
  authenticated caller; and
- `revision`: the created object's explicit revision alongside the existing
  `etag`, `changed`, and `replayed` fields.

The established `catalog_object`, `etag`, `changed`, and `replayed` fields stay
unchanged for compatibility. The compact proof follows from the successful
atomic API command; neither tool loads a complete device graph or retries a
failed concurrency precondition. Attachment metadata is canonical (for example,
interface names and notes have surrounding whitespace removed). A retry
reports the original attachment, not later edits; use `blockwart.get_device_graph`
for the current edge.

`blockwart.create_service_credential_reference` executes the shared
service-bound credential-reference command of
`POST /api/v1/objects/{service_id}/credential-references`. It takes `service_id`,
the service's current strong `if_match` ETag, the zero-based
`access_method_index` into that revision's `data.access_methods`, an
`idempotency_key`, and `credential_reference`, the canonical object document
with `kind` pinned to `credential_reference`. It requires the
`create_credential_reference` capability on that service — the
`credential_reference_creator` grant role, `owner`, or `catalog_owner` — and
never `create_child`, a root-creation authority, or `write` on the service. A
caller without it receives `create_credential_reference_required`; the other
stable codes are `access_method_not_found`,
`credential_reference_id_unavailable`, `credential_reference_requires_service`,
and `service_record_invalid`. The new reference gets no placement parent and no
relationship; exactly one typed reference is appended to the chosen access
method, the service revision advances once, and nothing else changes. The
result carries the created object and its `etag`, `service_etag` and
`service_revision`, `link_path`, the REST `owner_grant`, and the additive
`service_ref`, `owner_assignment`, and `revision` proofs. A replay with the same
key returns `replayed = true` without another mutation. The same created
reference instance must remain readable; its object representation/capabilities
and ETag are current, while original link-operation metadata (including
`service_etag`) is retained. Re-read the service before a later conditional
write. The tool stores metadata
only and grants no secret-store or target-system access; see
[Service-bound credential-reference creation](auth-rbac.md#service-bound-credential-reference-creation).

`blockwart.create_root` executes the same shared `create_root` command as REST
and the browser UI. It requires an already active service principal with an
`mcp`-audience token, an `idempotency_key`, and authority covering the requested kind:
`catalog_owner` for every kind, or the independent `project_creator = true`
capability (or legacy role) for `object.kind = project` only. A `project_creator` agent creating any other
root kind receives the same denial as a principal with no catalog role, and the
role adds no catalog-wide read, write, delete, or access-management authority to
any other tool. The tool never assigns or removes any catalog role. Its additive
result fields are `parent_ref` (always `null`, describing the original creation),
the same `owner_assignment` Owner/self proof — written for a project creator
exactly as for a catalog owner — and `revision` alongside `etag`, `changed`, and
`replayed`. A replay returns the current readable object, revision and ETag,
even if `catalog_object.parent_path` now shows a placement parent.
The catalog role (`catalog_owner`, `catalog_viewer`,
`project_creator`, or none) itself remains read-only in MCP through the admin
principal projections, which also report the role's creatable root kinds.

Grant read tools expose only minimized principal identity, separated direct
grants and effective access, and safe canonical-scope previews. Grant write
tools use the same `manage_access`, Owner-only, last-owner, self-lockout,
revision, and audit rules as REST and UI. Their `if_match` argument carries the
last access-resource ETag. The service token remains runtime transport
configuration and is never accepted as a tool argument. Structured REST error
codes such as `owner_required_to_manage_owner_grants`,
`object_has_no_owner_use_adoption_flow`, `adoption_requires_catalog_owner`, and
`object_has_owner_coverage` pass through unchanged as the MCP error `code`.
`blockwart.adopt_ownerless_object` is the MCP form of the audited adoption
command and carries exactly its REST authority, ETag, and refusal rules.

The platform-admin MCP read tools are read-only. They require the calling
service account to have the explicit `admin` platform role, and assignment
rows remain filtered by that same principal's object `manage_access` policy.
`blockwart.list_admin_principals` forwards `query`, `principal_type`, `active`,
`limit`, and the opaque `cursor`, returning `next_cursor` without a total count.
Use that list for discovery and role flags. For an exact ID, call
`blockwart.get_admin_principal` with
`{"principal_id":"…","projection":"metadata"}` to get the same principal
summary (including active state, revision and ETag) and `global_authorities`
without expanding target assignments or a service-token inventory.
`assignments:"not_requested"` does **not** mean no grants. Omit the projection
or specify `full` for the original detail. Neither a platform role nor global
catalog authority is a direct object grant.

For a complete assignment audit, call `blockwart.list_admin_principal_assignments`
with `assignment_type=direct` and then `assignment_type=effective`, following
each `next_cursor` until null. Pages default to 20 items and are capped at 50,
but may be shorter to keep serialized MCP output below 64 KiB. Each effective
row contains at most one grant source, so the same `object_id` may occur on
multiple pages. Combine sources and deduplicate repeated permissions by
`object_id` for an object-level view. An effective object with no visible
source appears once with an empty `sources` list. Cursors are bound to the
calling admin, target principal, and assignment type. The original
`get_admin_principal` remains unchanged for existing callers, but its complete
embedded lists can exceed a tool output limit.

`blockwart.list_own_direct_grants` is not admin-only: it forwards `role`, `limit`, and
`cursor` to the self-scoped REST route and returns the caller's own direct grants only.
Only cross-check the direct Owner subset against this list for the *same*
principal and same visibility scope, after exhausting both cursors. Compare
target and scope, not effective or inherited rows.
MCP provides no operation to reveal Blockwart login passwords, browser-session
secrets or its authentication service-token values. The separate opt-in
`blockwart.credential_safe` operation can transport credential-safe values under
the existing reference-content permissions; it does not change catalog grants
or provide an authentication-administration endpoint.

For compatibility, MCP output retains the established `results` and `objects`
fields. It additionally returns v1 `next_cursor`, `total`, `sort`, and
`direction` metadata.

## Local Usage

Start Blockwart separately. With the installed wrapper on `PATH`, substitute
its [actual build revision](#wrapperapi-contract-evidence-and-controlled-refresh)
and protected token-file path, then run:

```bash
BLOCKWART_API_BASE_URL=http://127.0.0.1:8000 \
BLOCKWART_API_TOKEN_FILE=/absolute/path/to/protected/blockwart-mcp-token \
BLOCKWART_BUILD_REVISION=FULL_COMMIT_ID_HERE \
blockwart-mcp
```

The local wrapper speaks MCP over stdio. Each compact JSON-RPC message occupies exactly one UTF-8 line;
`Content-Length` headers are not used. Standard output is reserved for MCP messages. Library and
application logs go to standard error. During protocol serving, SDK/transport
log records (including SDK calls to the root logger) are reduced to a fixed
`mcp_sdk_event` marker before handlers run. Raw validation exceptions, protocol
messages and tracebacks are not emitted, even with DEBUG or separately configured
SDK handlers. Blockwart's own tool errors retain their value-free operation and
correlation diagnostics.

Protocol versions are negotiated during `initialize`. The minimum supported SDK version
(`mcp` 1.30.0) supports `2024-11-05`, `2025-03-26`, `2025-06-18`, and `2025-11-25`; its current
client and server default is `2025-11-25`. The server also handles the standard initialized
notification and ping request through the SDK protocol implementation.

## Configuration

- BLOCKWART_API_BASE_URL: absolute HTTP(S) base URL for the Blockwart HTTP API;
  an optional deployment path prefix is supported. Query strings, fragments,
  embedded user credentials, invalid hosts/ports and control characters are
  rejected before network access.
- default: http://127.0.0.1:8000
- BLOCKWART_BUILD_REVISION: full commit ID of the installed wrapper for
  [contract checks](#wrapperapi-contract-evidence-and-controlled-refresh);
  defaults to `unknown`
- BLOCKWART_API_TOKEN_FILE: protected file containing one service-account
  bearer token; preferred for deployed runtimes and re-read on every request
- BLOCKWART_API_TOKEN: direct bearer-token environment fallback for runtimes
  without secret files

Configure at most one token source. If both are present, the wrapper fails
closed with `credential_configuration_error`. Token values are never MCP tool
arguments and never appear in tool output. File re-reading allows credential
rotation without restarting the MCP process.

Tokens used by this wrapper must be issued with the server-stored `mcp`
audience for channel-sensitive writes: root creation, ownerless adoption,
comments, Project chronology and Project-workspace mutations/actions. It does
not add permissions. Revision `20260804_0014` conservatively marks all
pre-existing tokens as `api`; rotate the exact deployed MCP token with
`--audience mcp` under the normal credential/deployment approval before
enabling those writes. For a time-limited replacement, also pass
`--expires-in-seconds`. [CLI rotation without a lifetime](auth-rbac.md#service-account-credentials)
removes any expiration. A caller-controlled header cannot change a
token's audience.

Bearer credentials may use plain HTTP only for trusted loopback targets.
Non-loopback targets require HTTPS. Safe operations require configured bearer
credentials and enforce this transport rule before any network access, including
when credentials are absent. Loopback is a trusted local-host boundary, not an
unauthenticated safe mode. The MCP client rejects redirects and ignores
environment proxies to prevent credential forwarding across an origin or scheme
boundary.

## Secret Handling

Generic catalog MCP tools return sanitized object context, relationships and
credential-reference IDs/locators according to current permissions, not safe
values. Canonical provenance is returned unchanged from v1; secret-shaped stored
provenance is handled by the same safe record-integrity boundary. Generic catalog
write tools reject secret-shaped payloads and require the corresponding object
permission. Read tools conceal no-discover objects, emit strict discover-only
stubs, and return authorized detail for readable objects.

The explicit opt-in `blockwart.credential_safe` tool is the exception to generic
catalog secret rejection. It accepts named string values for authorized writes
and returns current or historical values only for explicit reads authorized by
`read_reference_content`. Mutations require `write_reference_content`, never
implicitly return values to a write-only caller, and use the dedicated safe
POST endpoint rather than catalog object storage. History returns metadata, not
values. See [Credential safe](credential-safe.md) for CAS, retention and backend
boundaries. Gateway registration and external target-system provisioning remain
out of scope.

The authentication bearer token is wrapper configuration, never a tool argument
or result. Safe field values are intentional tool inputs/outputs: the MCP client,
agent/model provider, conversation history, recording integrations or local host
may retain them. Blockwart's catalog nonpersistence and `no-store` HTTP responses
do not control that external retention. Only invoke safe read/write when this
client and conversation are approved to receive the values; do not copy them to
issues, Markdown, exports, screenshots or diagnostic logs. Protect clients and
disable payload recording in surrounding infrastructure as appropriate.

## Error Contract

Local tool validation, unknown-tool, and internal failures use stable public MCP error codes and do
not include exception text. Structured Agent API errors preserve the public REST code, message,
and validated correlation ID. Legacy or malformed upstream error bodies become
`upstream_http_error`. Catalog record-integrity markers and RFC3339 UTC timestamps pass through
unchanged. See `api-boundary-contract.md`.

The stdio wrapper reports API timeouts, disconnects and incomplete HTTP responses as
`upstream_unavailable` with a correlation ID. For writes the outcome is unknown: the
server may already have applied the change. Verify the result before retrying; never
replay blindly or substitute a new idempotency key. The wrapper does not retry.
For `save_project_record` with `kind=research_link`, only `preview=false`
carries this warning; the default and explicit previews do not commit.
`--doctor` reports an unknown API status if it cannot retrieve a valid
metadata object, including when a successful response contains non-object
JSON. Local and runtime catalog evidence remain available.

Local validation failures for these tools return field-accurate, sanitized
`details` on the `invalid_arguments` error: `blockwart.create_root`,
`blockwart.create_child`, `blockwart.update_object`, `blockwart.preview_object_update`,
`blockwart.rename_object`, `blockwart.preview_object_rename`,
`blockwart.create_attached_device`, `blockwart.create_service_credential_reference`,
`blockwart.create_relationship`, `blockwart.delete_relationship` and
`blockwart.save_project_record`.

Each detail carries `code` (stable violation type), `location` (rejected argument
path), `message` (published description), `path` (canonical object, relationship
or record path, or `null`) and `rule` (published schema-rule name, or `null`).
Examples of `path` are `data.network.category`, `relation_type` and
`metadata.link_kind`. Rejected values and jsonschema messages are not returned.

For `blockwart.save_project_record`, `location` can be `record.body` while
`path` is `body`. A local `maxLength` violation also returns `maximum` from the
schema, not the submitted length. See [Project-record argument diagnostics](api-boundary-contract.md#project-record-mcp-argument-diagnostics).

Read tools keep their opaque `invalid_arguments` shape except for the search
`limit` details on `blockwart.search`/`blockwart.get_context` and schema
`relation_type` details on `blockwart.describe_schema` (`value_not_allowed` or
`field_not_allowed`); see the [boundary contract](api-boundary-contract.md).

When the Agent API returns an HTTP 422 validation failure, MCP forwards sanitized field `details`
from the upstream response onto the same canonical contract. MCP re-derives each detail locally:
only a published violation `code`, a canonical `path`, and a published `rule` survive, and
`message` is regenerated from the domain violation catalog, so an upstream message is never
forwarded verbatim. Arbitrary upstream details, raw inputs, secret values, Pydantic context,
internal validation types, and database diagnostics are never forwarded; an upstream detail that
does not name a published violation code is dropped, and unknown violations fall back to the
generic `invalid_value` code. Upstream errors without a recognized structured error body remain
the generic `upstream_http_error` without `details`.

Project record permissions, shared payload schemas, ETag/idempotency requirements and
compatibility are specified in [Project workspace](project-workspace.md).

## SDK 1.30 compatibility (Refs #284, PR #266)

The runtime/dev locks select MCP SDK 1.30.0. Both transports use the low-level
`mcp.server.Server` and the same tool registry, schemas and version handshake.
Check the installed revision's `tools/list` and manifest, not just the SDK
version or a historical tool count.

- **stdio:** The wrapper calls REST through its own HTTP client, not the SDK's
  Streamable HTTP/SSE client. It rejects redirects, including same-origin ones.
- **[Streamable HTTP](#streamable-http):** The optional `/mcp` route uses the SDK's
  `StreamableHTTPSessionManager` in stateless mode. No session ID is issued or
  accepted; FastMCP idle-session expiry and session caps do not apply. The
  endpoint checks the configured Host, rejects Origin headers and limits
  request bodies to 1 MiB.

Blockwart does not instantiate SDK OAuth client providers or `AuthSettings`.
SDK issuer discovery and resource-validation defaults are not Blockwart
authentication settings.

The upgrade is checked against the current main integration, locked runtime/dev
parity, actual MCP tests/handshake, Project workspace tools and package version
surfaces. Installed-wheel checks run outside the source tree, followed by
container build/smoke and exact-revision independent review. A dependency PR does
not itself refresh OpenClaw runtimes, deploy wrappers or close tracking issues.

### Owner responsibility scope

Grant scope accepts `self`, `subtree`, and Owner-only `responsibility` for a
host/system/service anchor. The same role-aware preview includes canonical
children and explicitly assigned Operations Runbooks, never credential ownership.
Existing scopes are unchanged. `operations_runbook_for` uses the normal
relationship commands from Runbook to its one responsible infrastructure target;
these commands require prior Owner authority on both endpoints (or Global Catalog
Owner), retain ETag/audit/coverage protections, and reject editor-only capture.
See [the complete shared contract](auth-rbac.md#explicit-operational-responsibility-revision-0032).

### Cross-project workspace search

- `blockwart.search_workspaces` → `GET /api/v1/workspace/search`
- Requires `q`; optional `project_id`, `kind` (`item`, `page`, `chronology`),
  `limit` (1–100, default 50) and query/authorization-bound `cursor`.
- Searches only current records and chronology in readable projects; never
  discover-only content, credentials, secret locations, imported extensions or
  old versions. Returns project identity, kind, a bounded match excerpt and a
  direct browser URL. Orders by `(project_id, kind, id)` ascending.
- Separate from `blockwart.search` (ranked catalog) and
  `blockwart.search_project_workspace` (one project's curated local scope).

See [the workspace search contract](project-workspace.md#cross-project-workspace-search)
for the exact field projection, exclusions and pagination behavior.

## Adding a tool handler

Keep the published definition and validation contract in `mcp/server.py`.
Register the handler once in the appropriate family module under `mcp/`
(`read_tools`, `project_tools`, `write_tools` or `access_tools`). Use the
provided fetch and request callables for upstream work. The server owns
correlation IDs, transport, error mapping and the local schema handler.
Shared argument and payload adapters live in `tool_support.py`. The registry
checks for missing, extra or duplicate registrations on import.

### Credential safe action metadata

The credential safe tool advertises the most consequential action it supports,
including deletion. Its destructive hint applies to the combined tool, not to
every individual action. Client hints never grant authority or replace the
server's action-specific permission and version checks.
