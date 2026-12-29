---
name: blockwart
description: "Use Blockwart for scoped infrastructure knowledge, access-reference routing and project records, with contract-led writes and canonical readback."
---

# Blockwart

## 1. Establish the route and boundary

Use the configured MCP connection for the **current agent's own service account**.
Public tool names below are `blockwart.*`; the host may add a connection prefix
such as `blockwart-<agent>`. The prefix is not an authorization boundary: confirm
the configured account, scoped grants and token audience with the operator.
Never switch accounts or broaden grants to work around a denial.

Treat Blockwart as canonical for mutable infrastructure knowledge, endpoints,
access references, topology, Runbooks and Project state. Keep implementation,
tests and repository decisions in their repository and link them. Keep secret
values only in the operator-designated protected store, never in catalog data,
tool arguments, chat, a quick reference or Git. A readable credential reference
is metadata, not permission to retrieve a secret or use the target system.

Use a verified exact route already supplied by trusted task context or the
workspace routing rule directly. Consult Blockwart for missing details,
conflicting sources, suspected drift and catalog work; do not make a catalog
preflight mandatory for every known repository action. An optional local index
is described in [Quick-reference workflow](references/quick-reference.md).
**Check:** target, agent connection, authorized scope and persistence home are clear.

## 2. Read the smallest sufficient context

For dependency direction, maintenance impact, project context or a disputed
claim, use [Graph and research workflows](references/graph-and-research.md)
when the installed client and server support the relevant reads.

- Reuse a known bare object ID; use typed `kind:id` references only where the
  published schema requests them. Never substitute a label for an ID.
- For unresolved targets, use `blockwart.search` with `projection: compact`,
  explicit filters and a small limit. Resolve each result's `capability_set`
  through `capability_sets`; summaries and discover-only stubs are not full data.
- Use `blockwart.get_context` for a bounded search with details. Use
  `blockwart.get_object_context` for one full object/current strong ETag or
  `blockwart.get_object_contexts` for up to 20 known IDs with `projection: full`
  when a bounded write set needs complete authorized state.
- Use dedicated access, graph, chronology or Project-record reads for those
  resources. Object context is not a Project record.
- Reuse resolved contracts, state and tokens while unchanged. Read again after
  relevant writes, stale preconditions, observed drift or changed task facts.
  A partial page, concealed ID or stub never proves absence or complete coverage.

**Check:** exact identity, visibility, current capabilities and required detail
are proven; unresolved or denied targets are not speculative write candidates.

### When to stop reading

Use the discovered tools and arguments (`blockwart.` omitted here). No special
client is required. Follow each `next_cursor` to null for complete lists, even
after a short page.

- **What's hosted here?** Try
  `query_graph({"start_ref":"host:demo","direction":"outgoing","relations":["catalog.hosts"],"depth":2})`.
  Count distinct node refs, not paths. Check depth, node, path, work and time
  limits: `truncated:["depth"]` means **partial**, not “no more children”.
  Increase depth up to four or page
  `search({"parent":"host:demo","projection":"compact","limit":50})`.
  Use that search also on older clients without graph support (omit an
  unsupported projection) or when discovery matters: even an untruncated graph
  follows only readable paths, so can miss stubs and descendants behind them.
  Placement proves neither health nor inherited rights; use `get_object_access`
  for the latter.
- **Service status?** Use
  `get_object_contexts({"object_ids":["svc-a","svc-b"],"projection":"context","fields":["monitoring"]})`.
  Group at most 20 IDs. If supported, set `max_result_bytes` below the client
  limit. Stop splitting on `object_result_too_large`; split a rejected
  `payload_too_large` or `batch_result_too_large` group and retry
  all parts, reporting unresolved IDs if even one won't fit. Check sections
  and visibility per result. A response excerpt:

  ```json
  {
    "lifecycle": "active", "status": "inactive", "health": "healthy",
    "monitoring": {
      "manual_health": "down", "collection": "active",
      "state": "healthy", "observed_state": "healthy", "freshness": "fresh",
      "last_checked_at": "2026-12-01T11:59:59.000000Z",
      "effective_health": "healthy", "effective_health_source": "observation",
      "health_disagreement": true
    }
  }
  ```

  Here the check succeeded despite manual **Down**. Legacy `status` reflects
  lifecycle and manual health, not collection; omit `operational_only` to
  include such services. The reverse disagreement is a current **Down** check.
  Look for `service_status.health_disagreement` on relevant `get_attention`
  rows; never count the flag as another incident. A manual-only healthy
  assessment is not a measured success. Check errors do not prove outages;
  stale, paused or pending checks cannot confirm health. Do not date manual
  assessments from edits or verification. Read release status and errors
  separately. Stop there; no full reads or live probes.
- **Triage active projects?** If supported, use
  `list_projects({"project_status":"active","projection":"compact","max_result_bytes":48000})`.
  Follow `next_cursor` even on short pages. On `payload_too_large`, increase
  the budget only if the client allows it and retry the same cursor. A null
  `next_action` is not a task lookup. Read the selected project's full
  `get_object_context` for current instructions before resuming work.
- **Resume a task?** For example,
  `list_project_records({"object_id":"work","kind":"item","item_type":"task"})`.
  Reuse the exact unchanged item only if all needed fields, relations and
  the action's `record_etag` are present. On gaps or version drift, fetch
  `get_project_record` and reconcile. Request `link_direction` separately
  for research links or `list_project_record_history` for prior versions.
  Never substitute an object or Project ETag. Always read back after a change.
- **Audit many assignments?** For your own direct grants use
  `list_own_direct_grants({})`. As an authorized platform admin, page
  `list_admin_principal_assignments` for the exact `principal_id` twice:
  `assignment_type:"direct"`, then `"effective"`, rather than relying on
  unbounded principal detail. Keep every source per object across pages;
  distinguish direct grants, inherited access and separate global authority.
  Report only the manageable scope and flag any incomplete audit.

## 3. Prepare one bounded catalog change

Freeze the target resources, operations, references and expected results within
the user's authorization. Read current full writable state for object changes,
access state for grants, and record state for targeted Project actions.

For object creation or replacement, call `blockwart.describe_schema` once per
distinct `kind` and fully qualified `write_intent`. Request `object_fields`,
`write_intents`, `minimal_example` and only the additional `relationships`/`errors`
sections needed. Reuse the unchanged contract across matching payloads.
Inspect its creation path and authorization. Root creation, placement-child
creation, device attachment and service-bound credential-reference creation
are not interchangeable alternatives after denial.
For relationship changes, omit `write_intent` and request the type instead,
e.g. `{"relation_type":"depends_on","sections":["relationships","errors"]}`.
For Project records/actions, use the published tool input schemas instead.

Prefer a narrow command, such as `rename_object` for a label or
`act_on_project_record` for a targeted record action. An ordinary `update_object`
is replacement, not PATCH: preserve unrelated writable fields, summary, data and
provenance, not the entire read-response envelope. Never submit a compact result
as replacement data. For assets, preserve `object.health` from `manual_health`,
not `health`, which may reflect monitoring. Do not submit `manual_health`
itself. Check that `/health` stays unchanged in a summary-only preview.

For Project, Decision and Runbook replacements, send the same full read's
`links_tag` as `if_links_match` on **both** preview and update. It is required
to remove or replace visible links, even when the object ETag has not changed.

For `credential_reference`, protected `data.reference` has separate read/write
permissions: omitted content is preserved, explicit `{}` clears it. Do not
reconstruct hidden content or request extra rights just to preserve it.
Read permission on metadata does not expose locator content.

Use an available update/rename preview when its reviewed diff is useful; it
neither reserves a revision nor grants authority. For operational access routing,
resolve the service's matching access method, endpoint and referenced credential
metadata before considering any external action. Load the separately authorized
procedure for the target; do not infer provider commands or secret-store access.
**Check:** contract, complete preserved state, exact authority and expected diff agree.

## 4. Write with the resource's own preconditions

| Operation | Required write basis |
| --- | --- |
| Object update/rename/delete; relationship change | Target object's current strong `etag` as `if_match` |
| Removing or replacing visible Project, Decision or Runbook links | Also send `links_tag` from that full read as `if_links_match` on preview and update |
| Grant create/update/revoke; ownerless adoption | Current access-resource ETag; inspect Owner coverage and exact authority |
| Root, child or attached-device creation | Intent-specific authority and idempotency key; these tools have no `if_match` |
| Service-bound credential-reference creation | Service ETag, revision-bound zero-based `access_method_index`, idempotency key and `create_credential_reference` on that service |
| Legacy `save_project_record` | Project ETag plus idempotency key; preserve existing fields under that record contract |
| Targeted `act_on_project_record` | Exact record's `record_etag` as `if_match`, plus idempotency key for every action |
| Object comment / Project chronology append | Authorized target plus idempotency key; no `if_match` |

Pass opaque strong ETags unchanged; do not reconstruct them from revisions or
exchange object, access, Project and record tokens. Access ETags track the object
revision, so a real grant change can invalidate a previously read object ETag.
Keep one unique idempotency key with each exact request (16–128 visible ASCII
characters); reuse it only for an exact retry within the documented retention
window. A changed request is a new operation, not a retry with the old key.

For Owner changes, inspect access sources and any separately reported global
authority; ordinary write capability is not Owner authority. Preserve last-owner
and self-lockout protections. Ownerless objects need the dedicated, separately
authorized adoption command, not an ordinary grant edit or database workaround.
**Check:** every submitted command is authorized and bound to its own current state.

## 5. Verify and recover without guessing

Read back the affected resource: compare intended fields, preserved content,
links, visibility, permissions and revision; verify creation's Owner/self result
and service-bound linkage. A replay creates nothing again: object capabilities
are current, but original operation metadata may retain an old service/parent
ETag. Re-read that anchor before another conditional write.

Use Project record/history/assessment reads for structured work. Do not implicitly
convert legacy lists into records or remove adopted source text. Keep task
completion, requirement verification and use-case acceptance distinct. Chronology
is history, not a substitute for current canonical fields or repository evidence.

On `412`, check for a stale ETag or a [missing or stale link condition](https://github.com/reisball/blockwart/blob/main/docs/security.md)
(`if_links_match`). Stop dependent writes, re-read and reconcile before preparing
a new request; never just replace the tokens on an old payload.
On ambiguous timeout, establish the original outcome or retry the retained exact
idempotent request/key; do not duplicate creation/appends with a fresh key.
Handle validation errors using the published contract and sanitized field details.
Stop on permission mismatch, concealment, source conflict or unavailability;
report which work is blocked and continue only independent authorized work.
Do not try another agent, broader credentials, legacy inventory or direct database
access as an automatic fallback.

Report verified catalog/repository results separately from unperformed work.
Blockwart permissions and this skill do **not** authorize Runbook execution,
secret retrieval, authentication changes, infrastructure changes or deployment.
**Check:** readback proves the requested effect, and unresolved work is explicit.
