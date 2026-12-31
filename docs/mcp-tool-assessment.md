# MCP tool selection and workflow checks

Assessment for [#378](https://github.com/reisball/blockwart/issues/378) against
`cde77f2`. The [MCP guide](mcp.md) is the usage reference.

**First priority:** preserve unrelated fields, distinguish project and record
ETags, link work instead of writing a narrative substitute, and keep metadata
reads separate from secret operations. **Next:** avoid broad schemas, repeated
discovery and unnecessary graph calls. No additional operation was needed for
the five scenarios below. Descriptions guide clients; they cannot enforce choices.

Only 22 top-level descriptions change. Names, parameter schemas, defaults,
annotations, results, errors and authorization remain as before. The manifest
digest changes: refresh the wrapper and cached tool lists together with the API
as described in the [contract guide](mcp.md#wrapperapi-contract-evidence-and-controlled-refresh).
The manifest test restores the old descriptions and checks the entire old digest.
The change adds 1,770 characters across the full list of descriptions.

## Tool assessment

This table covers the 49 tools at `cde77f2`, before `query_graph` and
`get_network_path`. See the [current tool map](mcp.md#tool-map) for later
additions. Names omit the common `blockwart.` prefix. "Keep" means no change
for this iteration, not that every path has been exercised end to end.

| Tool | Decision | Selection issue or reason to keep |
| --- | --- | --- |
| `search` | Clarify | Compact discovery, Runbook and Decision filters, and the difference between summaries and details. |
| `get_object_context` | Clarify | Bare ID, visible dependency direction, credential metadata and next project read. |
| `get_object_contexts` | Keep | Ordered batch limit, visibility and preview defaults already explicit. |
| `list_comments` | Keep | Immutable source and pagination distinguish this from audit. |
| `list_projects` | Clarify | Separate finding a project from resuming its work. |
| `list_project_chronology` | Keep | Explicitly historical, including legacy notes. |
| `list_audit_events` | Keep | System events already distinguished from comments. |
| `add_comment` | Clarify | Redirect project work and item discussion away from generic Markdown. |
| `append_project_chronology` | Clarify | History does not replace current state or structured records. |
| `get_context` | Clarify | One-step discovery with details, full versus partial reads, scoped Runbooks. |
| `get_attention` | Keep | Explicitly describes observed signals, suppression and absence of live probes. |
| `get_activity` | Keep | Verbose but explains bounded totals and cursor invalidation not inferable from inputs. |
| `get_source_coverage` | Keep | Mapped versus admin scope and snapshot boundary clear. |
| `describe_schema` | Clarify | Show small section sets for object versus relationship writes. Not a permission check. |
| `create_child` | Keep | Placement, ownership, schema and idempotency already covered. |
| `create_root` | Keep | Explains disconnected creation and project-only authority. |
| `update_object` | Clarify | Prevent partial replacement, stale overwrites and unnecessary label-only rewrites. |
| `preview_object_update` | Keep | Same arguments and no-reservation guarantee clear. |
| `preview_object_rename` | Keep | Dedicated capability and non-writing preview clear. |
| `rename_object` | Keep | Narrow effect and no-op behavior explicit. |
| `delete_object` | Clarify | Separate object removal from unlinking; stop on references and conflicts. |
| `create_relationship` | Keep | Directed endpoints, schema and canonical metadata replay clear. |
| `delete_relationship` | Keep | Exact directed triplet and metadata independence explicit. |
| `create_attached_device` | Keep | Dedicated device-plus-attachment path clear. |
| `create_service_credential_reference` | Keep | Long but essential: distinguishes narrow creation authority, index binding and metadata-only effect. |
| `get_device_graph` | Clarify | Distinguish attachments from operational dependencies. |
| `get_network_topology` | Clarify | Distinguish network paths, service impact and live probes. |
| `get_object_access` | Clarify | Explain when to inspect effective rights versus direct grants. |
| `search_principals` | Clarify | Object-scoped grantee lookup rather than an admin directory. |
| `list_admin_principals` | Keep | Explicit platform authority, principal filters and pagination. |
| `get_admin_principal` | Keep | Single principal and manageable assignments; use the paged listing for exhaustive results. |
| `list_own_direct_grants` | Keep | Self-only, direct-only and cursor semantics explicit. |
| `list_admin_principal_assignments` | Keep | Direct versus effective sources and repeated objects explained. |
| `preview_grant_scope` | Keep | Coverage, optional role and reference restrictions clear. |
| `create_grant` | Keep | Existing guidance distinguishes self, subtree and responsibility. |
| `update_grant` | Clarify | Check impact and verify rights using the anchor revision. |
| `revoke_grant` | Clarify | Revocation of one source need not remove effective access. |
| `adopt_ownerless_object` | Keep | First-owner guard and authority check explicit. |
| `list_project_records` | Clarify | Resume with existing items, filter and check duplicates before creating. |
| `save_project_record` | Clarify | Structured creation versus replacement, project token, proof prerequisites and retries. |
| `list_project_record_history` | Keep | Immutable versions and order clear. |
| `search_workspaces` | Keep | Cross-project discovery and excluded metadata explicit. |
| `search_project_workspace` | Keep | One-project search boundary and credential exclusions explicit. |
| `get_project_record` | Clarify | Record token, preservation of links and verification. |
| `get_project_overview` | Clarify | Coverage is not acceptance; route individual work to records. |
| `list_project_record_events` | Keep | Discussion and assessment already distinct from chronology. |
| `act_on_project_record` | Clarify | Targeted patch with record token, directed blocker and proof links, retry discipline. |
| `import_project_legacy` | Clarify | No implicit adoption or migration when creating new work. |
| `credential_safe` | Clarify | Redirect ordinary metadata requests away from secret operations. |

## Two different checks

### Tool choice from ordinary requests

One independent planning sample per catalog, with the same five prompts,
unique matches, one result page and no previous state. Input: names,
descriptions and argument names from SDK discovery, not full schemas or live
responses. Counts are proposed calls on the normal path, not network timings.
The prompts did not name the intended tools.

1. Find the service named Indigo and change just its summary to ‘Ready’, keeping everything else. What if someone edited it meanwhile?
2. Which services directly depend on the known service with ID atlas?
3. I only have metadata access to credential reference indigo-key. Tell me the provider, never retrieve a value.
4. Find the approved runbook for restoring Indigo backups.
5. Resume project orion (ID). There is already a task for the restore. Record a new blocker ‘waiting for disk’ and link proof of the successful dry run to that existing task, without duplicating work. Do not mark anything accepted.

| Request | Before → after | Observed choice and remaining cost |
| --- | --- | --- |
| Summary | 5 → 5 | Both preserved the object and handled conflicts. The second scoped schema sections explicitly. Preview is optional. |
| Impact | 2 → 1 | Both identified incoming edges. The second avoided a name lookup when references suffice. |
| Provider | 1 → 1 | Both selected authorized object context, never the safe. |
| Runbook | 1 → 2 | Both filtered approval. The second resolved the service first for exact scope; useful if linked, too narrow for unlinked guides. |
| Project | 8 → 10 | Both reused the task. Only the second specified both blocker and versioned proof links and checked requirement criteria. Both would ask for missing proof. Two refreshes may be redundant when current tokens are already available. |

These observations do not establish a general success rate or fewer calls.
Check actual capabilities and supplied evidence; never infer proof from a
prompt. A denial is not an invitation to try another identity. On a stale
revision re-read, reconcile and submit only the still-authorized intent.
Use the same idempotency key only for an identical retry.

### Reproducible MCP-only execution

For the current checkout, run `python -m pytest -q tests/test_mcp_agent_workflows.py`
with the [disposable PostgreSQL prerequisite](ci.md).

**Historical results for #378:** the same scenarios ran against both revisions
with synthetic fixtures, SDK discovery and calls over in-memory transport, an
in-process API and temporary SQLite. These are scripted variants, not execution
of the generated plans. Excludes one discovery request per scenario.

- **7 calls:** ambiguous service search, scoped schema, preview, update, two
  expected failures (stale revision and forbidden write), batch readback.
  Only the selected summary changed; the other service stayed intact.
- **1:** only visible incoming service dependencies; outgoing and hidden edges excluded.
- **2:** service to linked credential provider; no protected reference content.
- **1:** active read-only Runbook for an exact service, including verification.
- **9:** existing task resumed, blocker and requirement-bound proof created,
  each create replayed once, both links verified, prior assignment and
  implementation link retained. One of two criteria passed; no assessment.

All five passed on each catalog (20 tool calls per run, including two
intentional rejections and two replays; no unexpected errors). No external
service, production credentials, live transport or plugin required.

## Compact results and guidance (#448)

Successful calls still return JSON in a text content block. Parse the JSON;
do not rely on indentation. Compact separators leave values (including spaces
inside strings), escaping and key order intact. Error formatting is unchanged.
Both stdio and Streamable HTTP use the same result builder.

The five workflow fixtures above produced 20 SDK calls, including two expected
rejections. For each successful result, compare the UTF-8 length of
`result.content[0].text` with that of
`json.dumps(json.loads(result.content[0].text), indent=2, sort_keys=True)`;
count error text unchanged on both sides. One synthetic run:

| Workflow | Calls | Indented bytes | Compact bytes |
| --- | ---: | ---: | ---: |
| Preview, update, conflict and denial | 7 | 63,954 | 37,022 |
| Direct service impact | 1 | 2,810 | 1,871 |
| Credential metadata | 2 | 6,454 | 4,220 |
| Runbook | 1 | 2,990 | 2,085 |
| Project work and retries | 9 | 25,089 | 17,197 |
| Total | 20 | 101,297 | 62,395 |

The scoped service contract alone accounted for 21,403 of the 38,902 bytes
saved. This workload is not a forecast for other clients or catalogues.

In that comparison, all 51 names, annotations and validation rules were retained.
Only description strings changed relative to `41e97d9`. The SDK tools envelope
went from 82,208 to 75,369 bytes: dump each tool with
`model_dump(mode="json", by_alias=True, exclude_none=True)`, then encode
`{"tools": tools}` with compact separators and `ensure_ascii=False` as UTF-8.
Description changes affect the [manifest digest](mcp.md#wrapperapi-contract-evidence-and-controlled-refresh);
refresh cached catalogues after updating both ends. Neither measurement includes
the RPC envelope or establishes which definitions a model sees, token savings
or tool-selection accuracy. No server-side filtering is required.

## Client-side working sets (#448)

[Example group index](../examples/mcp/client-selection.json) for a client
that can select definitions after discovery. This is data for a client, **not**
a server configuration file, permission check or MCP extension. Nothing
changes the tools returned by Blockwart. A client without selective exposure
can keep the full catalog. Do not silently hide specialist operations it
cannot bring back.

1. Discover the **complete** list from the configured server, following any
   continuation. Verify the complete materialized list against the wrapper
   and API contract as described [here](mcp.md#wrapperapi-contract-evidence-and-controlled-refresh).
   Refresh after deployment, reconnect or tool list changes. An old list with
   the same names but different descriptions can still be stale. Use only a
   current list for that server and principal, never cached data or rights.
2. Keep the full definitions unchanged. Present the nine `read` entries
   together with a directory of available groups. Match exact public names;
   projection does not supply tools missing from discovery. Keep unknown
   operations discoverable via the full list. A client view is **not** the
   materialized server catalog. Passing it to the full contract checker
   correctly reports a mismatch; do not weaken that check to accept a subset.
3. For an edit, expose `edit` with its corresponding previews and scoped
   schema. Rename only with the dedicated rename operation. Expose `projects`
   for local search and pinned history, `operations` for inventory, topology,
   network paths, device attachments or diagnostics, and `create` for catalog creation
   and relationship maintenance. Some groups mix reads and writes. Treat
   `access`, `remove` and `safe` separately: grants, destructive changes and
   protected values are not normal lookup steps. For a provider name read the
   reference metadata only. Never substitute a more powerful operation.
4. Use the original name, description, schema and annotations of each selected
   tool. Validate actual permissions, preserve existing content, use the right
   ETag and replay only an identical request with the same idempotency key.
   A denied call is not a request for another tool group or identity.

The index assigns every current operation once. The later
[`service_version`](service-version-update.md) command belongs to `edit`, not
the nine initial reads. It also exposes a conditional write. Zero calls in these examples
do not establish that a tool is unnecessary. In particular:

- `search` returns candidates (up to 50), `get_context` details for up to 20
  matches. Shared filters need not mean interchangeable results.
- `get_object_context` has the single-ID response shape. A batch of up to
  20 known IDs has ordered results, placeholders and projection choices.
- `search_workspaces` scopes discovery to shareable excerpts across projects.
  Filtering it to a project does not add the metadata and field coverage of
  `search_project_workspace`. Neither is a historical evidence read.
- Keep graph traversal distinct from network route selection. Keep the typed
  project actions rather than introducing a universal command parameter.

### Reproduce the client comparison

With the [disposable PostgreSQL prerequisite](ci.md), run
`python -m pytest -q -s tests/test_mcp_client_selection.py tests/test_mcp_agent_workflows.py`.
The SDK stdio handshake and authenticated HTTP test endpoint returned the same
definitions. The full catalog passed contract comparison, a stale cached
description did not, and fresh discovery restored agreement. That transport
check is separate from task execution over the in-memory MCP test client.

With the [household inventory](home-inventory.md) (#777), the same
check measured 54 definitions (82,639 bytes) in full, nine (14,049 bytes)
for read, 17 (37,121 bytes) for read + edit and 19 (27,308 bytes) for
read + operations. The group index adds 1,747 bytes. The additional
`get_inventory` read lives in operations; the initial read set is unchanged.

With compact project triage and relationship batches (#759–760) the
same check measured 53 definitions (81,987 bytes) in full, nine (14,407
bytes) for read, and 17 (37,543 bytes) for read + edit. The group index
adds 1,721 bytes.

With bounded audit and batch reads, principal metadata and the service
version command (#746–748, #750), the same discovery check measured 52
definitions (78,719 bytes) in full, nine (14,068 bytes) for read, and 17
(37,204 bytes) for read + edit. The group index adds 1,690 bytes.
This measures client selection, not the context cost of a specific model.

At `b31e647`, measuring compact UTF-8 tools envelopes as above:

| Client view | Definitions | Envelope bytes |
| --- | ---: | ---: |
| Full | 51 | 75,369 |
| Read | 9 | 13,549 |
| Read + edit | 16 | 34,446 |
| Read + projects | 15 | 17,648 |
| Read + operations | 18 | 25,434 |

The compact group/name index costs another 1,662 bytes. Including it, initial
read exposure is 15,211 bytes. Adding the edit definitions in a separate
20,908-byte envelope brings cumulative exposure to 36,119 bytes, counting
each envelope once. A client that resends all active definitions on each turn
has different costs. **Discovery still transfers the complete catalog.**

Both full and selected clients passed the same five scripted workflows above
with 20 calls each. Direct impact, provider metadata and runbook selection
needed only `read`. The two write workflows added `edit`. The same nine
operations were called: `get_context` (3), `get_object_context` (3),
`get_object_contexts` (1), `list_project_records` (2), `describe_schema` (1),
`preview_object_update` (1), `update_object` (3), `save_project_record` (4)
and `act_on_project_record` (2). The runs include two intentional refusals
and two identical retries each, no duplicate work and no new grants.

The selection is supplied to the scripted client, not chosen by a model.
These checks do not measure natural-language tool choice, token use, latency,
or native deferred loading. They show why a simple client-side working set
can preserve these tasks without server profiles or a dispatcher.

See the separate [ordinary-language comparison](mcp-workflow-comparison.md)
for tool choice, working-set growth, redundant reads and answer quality.
