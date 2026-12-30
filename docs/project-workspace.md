# Project items, knowledge pages and external accesses

Choose a project at `/projects` to open its home at `/projects/{id}`. This is a deliberately small
project-management layer, not an issue-tracker replacement. It supports English and German.

The typed PM extension (#287) is described in [project-management.md](project-management.md).
It adds semantic requirements, safe single-record actions, task discussion, explicit acceptance,
legacy adoption and opt-in repository observations while preserving the original contracts below.

For ideas, source revisions, comparison cells and provisional recommendations, see
[Research in the workspace](project-research.md). This opt-in page format reuses the
existing page, search, history and record-detail operations.
For versioned citations across projects or explicitly promoting an idea,
see [Research links](project-research-links.md).

## Reading and editing a project

Choose **Projects** and follow a name. On project home, search the side list
by name or ID to switch projects. On narrow screens, expand the switcher first.
The eye previews a different project without replacing the open one.

On **Overview**, use the edit action beside the objective or current summary.
Save the selected field with the button or Ctrl/Cmd+S. Other fields, including
instructions, lists and links, stay untouched. **Project details** groups the
full editor and links to the catalog editors for name and category.
**Tasks**, **Documentation** and **Decisions** link to the corresponding
records, while **Chronology** appends entries rather than rewriting history.
Use the full workspace for other record types and advanced workflows.
If someone else saves first, check the conflict before retrying. Unsaved
input is not a persistent draft.

## Finding the right place to update work

Project home, the workspace, context and the full catalog record share project navigation.
For example, open **Project workspace** → a record → **Record context** → a related host.
**Audit** shows that host's technical history; follow the project name and record code back
to the same record. **Version history** belongs to the record, while **Professional chronology**
belongs to the project. The existing UUID and short-code links still work directly. Following
a link neither updates state nor grants access. A missing or unreadable origin or mismatched
record does not provide a return link.

In record details, filtering or paging events leaves the displayed version history
in place. This also applies to **View import details**. A cited revision stays
expanded until you select **All versions**. Browsing history does not reset the
event filter or page. History preserves literal titles, descriptions and other
free text, including line breaks in nested fields, even when the text matches
an option or a record ID.
Only option fields are localized and only record references become record links.

The next action on the Projects list is a source preview, not a live task status. Follow it
to the lists on Project home. For example, suppose *When can we switch?* occurs twice:

1. Until explicitly imported, each occurrence belongs to the project list. Edit the list text
   on Project home; there is no separate work status yet.
2. Import only the second occurrence in the workspace. Its original text stays visible, but
   its link now leads to the record for status updates, even after completion. The first
   occurrence still belongs to the list. The record shows the original position, source
   text and import event. If identity becomes ambiguous, reconcile it instead of importing again.

For a GitHub-led task, change the effective status on the leading issue. The local status
remains editable on that same record but does not override the issue.
See [canonical homes and explicit adoption](project-management.md#canonical-homes-and-explicit-legacy-adoption)
for the authority rules, including how to link a project decision to a service.

## Compatibility and persistence

Revision `20261022_0027` creates only `project_records`, their instance/kind index, and
`project_record_versions` with append-only history guards. It does **not** rewrite a Project,
change its canonical schema version, migrate text lists, touch existing chronology, grants,
relationships or timestamps, or require a canonical category/status on a legacy Project merely
to use its new workspace. Tests compare every pre-existing table before and after an upgrade.

Records have stable UUIDs and belong to the Project's immutable `instance_id`, not just its
reusable catalog ID. Deleting and recreating a Project ID cannot expose the former instance's
items or history. Records are not placement children or independently grantable catalog assets.
Existing generic APIs and Project/Research fields keep their contracts.

Old `open_questions`, `blockers` and `next_actions` remain authoritative for **non-adopted**
entries. The PM extension provides explicit, deduplicated adoption into structured records with
source provenance. The original list text remains a historical/reference source; the adopted
record leads current work state. There is no automatic conversion, synchronization, list removal
or interpretation of chronology. See the canonical-home table in the PM extension.

Preserve the workspace and version tables together. The
[offline migration](graph-migration.md) is forward-only; use a verified full
PostgreSQL backup for [recovery](deployment.md#backup-and-forward-recovery).

## Records and workflows

All record payloads are closed, validated models in `schemas/project_workspace.py`.
The `kind` discriminator is mandatory for every REST/MCP record input; omitted kinds are
rejected during argument validation, before any REST request or mutation.

- **Item (original compatibility fields):** title, Markdown description, `item_type`
  (originally `task`, `question`, `blocker`; current additional types are in
  [Project management](project-management.md)), `status`
  (`open`, `in_progress`, `blocked`, `done`, `deferred`), responsibility label, optional timezone-aware
  `due_at`, parent item UUID, safe issue URL and typed object references. Responsibility is
  descriptive metadata, not an ACL or an automatic assignment notification. Any state can be
  explicitly selected. Marking done records completion time; reopening clears current completion
  time but preserves prior completion in history. Parents must be items of the same Project;
  cycles and cross-Project edits/parents fail. Lists filter type, status and overdue state.
- **Knowledge page:** title, Markdown body, optional timezone-aware `review_after`, typed object
  references to existing Runbooks or other relevant catalog objects. This is current
  documentation, separate from the append-only chronology. Each edit keeps the previous version.
- **External access:** title/system name, safe HTTP(S) URL, purpose, descriptive account/role and
  optional `credential_reference:ID`. No Host or Service is required. Vaultwarden reference
  metadata may be created and linked atomically in the same command when permitted. The browser
  exposes a Vaultwarden item hint; REST/MCP accept the existing complete credential-reference
  model, including its other providers. This is not a new secret store. Never paste secret values.

- **Repository:** title, GitHub owner and repository name, optional numeric
  `github_id`, sync opt-in, credential reference and archive state.
  See [Project management](project-management.md) for private access and sync.

Each record exposes creation/update times, version number, current completion time and overdue
state. Every version retains its safe payload, author ID/display-name snapshot, origin and
server timestamp. The origin is bound to the authenticated token audience (`api`/`mcp`)
or a browser session (`ui`), and mismatches fail before mutation or idempotent replay.
History is read-only and guarded against SQL UPDATE/DELETE on PostgreSQL.
Technical audit stores only record identity/kind/version/revision metadata, never
page bodies or a second credential payload. No delete-record operation is provided; completed
items remain available, and pages/accesses retain their history.

## Rights and atomic writes

Detail visibility (`read`) on the exact Project is required for every record, history, search,
filter, total and cursor. Discover-only Projects expose none of this data.
`write` on that Project permits record creation and replacement without a global catalog role.
Typed targets must exist with the asserted kind and be readable; concealed or missing targets
have the same not-found result. Reads omit concealed references, including historical versions.
A projected browser edit preserves an existing concealed link instead of silently deleting it.
Live record references participate in catalog deletion/kind-change guards.

Creating new credential-reference metadata additionally requires
`create_credential_reference` **on this Project**. Owner/self already carries it; Editor does not.
A separately scoped `credential_reference_creator` grant can add only that permission. Nothing
changes service-bound credential creation or any global role. The creator receives Owner/self
on the one new disconnected reference; neither other Project readers nor the Project itself
receive permissions on the referenced object or external system. Existing references require
read access and never cause an implicit grant. A reference ID already used or held by a typed
reference cannot be claimed. The reference, its Owner grant, record, history, revision, audit and
idempotency result commit together or roll back together.

Legacy full-record POST/PUT requires the current **Project** `If-Match: "rev-N"` and an
`Idempotency-Key` (16–128 visible ASCII characters). A successful mutation advances the Project
revision once; concurrent full writes with the same revision have one winner and a 412 loser.
Targeted PM actions instead require a record-scoped ETag while retaining atomic project invariants.
Authorization is refreshed after acquiring the shared principal/project locks. Identical retries
return the same record/version; changed retries conflict. Keys are bound to the Project instance,
so an ID reused for a different Project cannot replay old records. Current visibility is applied
again to references in an idempotent response.

## REST and MCP

| REST v1 resource | Operation |
| --- | --- |
| `GET /projects/{id}/workspace/{kind}` | Choose `item`, `page`, `access` or `repository`; supports `limit` and `cursor`; includes Project ETag |
| `POST /projects/{id}/workspace/{kind}` | Create one record; JSON `kind` must match path |
| `PUT /projects/{id}/workspace/{kind}/{record_id}` | Fully replace one record of that kind |
| `GET /projects/{id}/workspace/history/{record_id}` | Immutable versions, newest first; paginated |
| `GET /projects/{id}/workspace/search?q=...` | Authorized project-local documentation search; paginated |

Paths above are relative to `/api/v1`. List/history/search page size is 1–100 (default 50).
Responses contain `items`, `total`, `next_cursor`; cursors bind principal/policy, Project instance,
resource and filters. Record-list ordering is stable `(created_at, id)`; version ordering is
stable numeric version descending. Writes return `record`, Project `revision`, `etag`, `replayed`.

For items, filter by `status`, `item_type`, `overdue`, `priority`, `archived`,
`depends_on` (direct dependency) or `blocked` (effective blockers).
For example, to register a repository **without** enabling sync, send
`POST /api/v1/projects/{id}/workspace/repository` with the current Project
`If-Match`, a fresh `Idempotency-Key` and this JSON body:

```json
{"kind":"repository","title":"Example service","owner":"example","name":"service","sync_enabled":false}
```

MCP registers `blockwart.list_project_records`, `blockwart.save_project_record`,
`blockwart.list_project_record_history` and `blockwart.search_project_workspace`. `save` selects
creation versus replacement by optional `record_id`; `record` is the same discriminated payload
as REST. It forwards ETag, idempotency and MCP origin through the same API. The published input
schema is generated from the shared payload models. The save, action and legacy import tools
validate `idempotency_key` locally before sending it: 16–128 visible ASCII characters
(`!` through `~`), without whitespace or trimming. The current additional
detail/overview/event/action/import tools are listed in
[Project management](project-management.md#restmcp-addition-map) and the complete
[MCP map](mcp.md). After a wrapper/API upgrade, verify the manifest and refresh
only a stale client catalog as described there; do not infer compatibility from
a historical tool count.

Example item payload:

```json
{
  "kind": "item",
  "title": "Review migration rehearsal",
  "description": "Compare the synthetic before/after snapshot.",
  "item_type": "task",
  "status": "open",
  "assignee": "Example team",
  "due_at": "2027-01-15T09:00:00Z",
  "issue_url": "https://issues.example.test/project/42"
}
```

## Project view, chronology and search

The focused Project view shows pending/overdue counts and a five-item preview, links to all four
record collections, and edits canonical lifecycle status, responsibility and timestamps with the
existing Project validator and optimistic concurrency. Omitted controls in older form clients do
not erase these fields. Submitted empty date/responsibility controls explicitly clear their
stored values, so completed Projects can be reopened without retaining a completion timestamp.
Category-specific fields and additive extensions remain untouched.

Chronology retains its existing 100-entry API page and immutable seven-kind contract. The browser
now follows `chronology_cursor` to every older page. Invalid or cross-resource cursors fail;
there is no offset traversal that duplicates or skips entries when newer chronology is appended.

Project-local search covers all declared canonical Project fields, current item/page/access text,
and the entire instance's chronology (including entries older than page 1). It does not change
the global ranked catalog search contract. Both workspace searches use the same current item
prose, including blocked reasons, criteria, requirements and evidence (see below). Project field
matches use individual values at declared paths, never JSON syntax or property names. Newlines
within a value count as whitespace and quotes are literal. Several matching values in one field
produce one hit identified by the top-level field name, such as `next_actions` or `sources`.
Search excludes unknown extension payloads, previous record versions, credential-reference IDs
and secret-store locations. Search never contacts an external
system or synchronizes a linked repository issue. Normalized Unicode/case-insensitive substring
matching and stable `(kind,id)` pagination are deterministic; there is no model/semantic search.

## Verification map

`tests/test_workspace_search.py` checks current item parity, declared Project values, access
and cursor scope. `tests/test_project_objects.py` compares filtered project IDs through REST,
Agent API and MCP. `tests/test_project_workspace_cost.py` counts review evaluations, version
lookups, assessment event loads and projections for bounded history and event reads.

`tests/test_project_work_authority.py` follows English and German links through the project
and catalog views and covers permissions, occurrence identity, source preservation, status
authority and explicit object references on project decisions.

`tests/test_project_records.py` covers lifecycles/reopening, stable IDs, status history, deadlines,
filters, hierarchy cycles and cross-Project isolation, pages/version pagination, search,
optimistic concurrency, idempotency, delegated writes, credential creation isolation, metadata
rejection, empty-versus-omitted browser controls, trusted history origins (including replay),
required MCP record discriminators, rendered browser creation and safe Markdown,
MCP-to-real-API calls, and a populated
0026→0027 table-for-table compatibility snapshot. Existing Project/Research, chronology,
authorization, migration and machine-contract suites remain regression requirements.

### Empty source rows (Refs #275)

Both Project editing surfaces and their add-row templates start the source-type
selector at an empty option. An untouched source row is therefore ignored by the
existing form parser and cannot block an ordinary work-state save. Selecting a
source type or entering any other metadata still creates an explicit source
candidate, so incomplete entries remain validation errors. Existing selected
source types and legacy metadata preservation are unchanged.

### Cross-project workspace search

`GET /api/v1/workspace/search?q=...` and MCP `blockwart.search_workspaces`
search project content without first choosing a project. The browser has a
separate **Workspace search** link from the catalog and Projects overview at
`/workspace/search`. This is separate from ranked catalog search and project-local search.

The scope is the **current stored version** of items (including requirements,
evidence and archived/completed items), knowledge pages (including pages marked
historical/superseded), and complete project chronology (including legacy notes).
It does not search catalog fields, access/repository records, record events,
historical record/page versions, related-object/reference identifiers,
credential-reference identifiers, secret-store locations or unknown extension
payloads. Only explicitly curated prose fields are searched: title, description,
assignee, blocked reason, body and issue URL; requirement original/change reason/
source URL; evidence subject/scope/limitations/source URL; criterion descriptions;
and chronology body. The projection never recursively indexes arbitrary JSON.
Secret-looking free text remains subject to the existing write-time validation.

A nonblank `q` (1–200 characters) is required. Matching uses a literal substring
after Unicode NFKC normalization, case folding and whitespace collapsing; there
is no semantic matching or relevance ranking. Optional filters are `project_id`
(exact id) and `kind` (`item`, `page`, `chronology`). No filter includes all eligible
content. An inaccessible, discover-only or nonexistent `project_id` returns the
same empty page. Authorization requires DETAIL access **before** matching,
project labels, excerpts, totals or pagination are computed.

Each result has `project_id`, `project_label`, `kind`, record/entry `id`, `title`,
a match-centered, case-preserving `excerpt` of at most 300 characters and a
relative browser `url`. For chronology hits, `title` is the machine kind code
(such as `note` or `milestone`), not a separately curated title.
Record URLs open the existing record detail; chronology
URLs open the exact instance-scoped entry, including entries older than the
project timeline's first page. Browser output escapes prose and uses the existing
safe chronology Markdown renderer.

Results sort by ascending `(project_id, kind, id)`, not project label or activity.
`limit` defaults to 50 and is constrained to 1–100. Pass `next_cursor` as `cursor`
to continue; `total` always counts only authorized matches before pagination.
Cursors are bound to the normalized query, filters, principal, current permission
snapshot and selected project incarnations. Changing any of those invalidates a
cursor (HTTP 400); changing only page size is allowed. Results are not a frozen
snapshot: concurrent writes may change totals or subsequent pages. Filtering and
matching scan the current authorized workspace rows in-process; no external index,
embedding service, schema migration or background job is added.

## External-access preview on Project reads

Detail-authorized Project reads derive `external_access` from existing `access`
records. This is not a new mutable Project field and does not change Project
instructions. Use access titles and purposes to describe external environments;
no Host or Service registration or duplicate environment configuration is needed.

The preview is present on `/api/v1/objects/{id}`, `/api/v1/context`, and
`/api/v1/object-contexts`, and their existing agent/MCP context wrappers
(`get_object_context`, `get_context`, `get_object_contexts`). It is also shown
on the Project overview and object detail UI. Search summaries (`/api/v1/objects`
and `blockwart.search`) are unchanged. Non-Project contexts have no preview value.

`external_access` contains:

- `items`: the first five records in ascending `(created_at, id)` order, matching
  the unfiltered access collection. Each has `id`, `title`, `purpose`, optional
  `url`, record-detail `href`, and optional `credential` metadata.
- `has_more`: whether a sixth access record exists; no exact count is calculated.
- `limit`: `5`, including for empty collections.
- `collection_href` and `collection_api_path`: navigation to the full existing
  access collection. Use that collection's existing cursor pagination to continue;
  the preview does not issue a separate cursor or change collection semantics.

All three context profiles (`compact`, `context`, `full`) retain this preview in
section `knowledge`. A `fields` mask excluding `knowledge` omits it and skips its
record query. Access records are fetched in one instance-scoped window query per
context page/batch, returning at most six rows per readable Project. Credential
metadata reuses the resolver's existing object snapshot (or one bounded batch
lookup for UI rendering). Read operations do not write, call external targets,
resolve Safe values, or alter Project revisions/ETags. Existing access-record
writes still advance their Project revision; changes to independently permissioned
credential metadata do not advance the Project revision. A Project ETag is an
optimistic-write revision, not a validator for this derived authorization-dependent
preview.

Project read permission reveals the access records, not implicit credential
permissions. A credential appears only if its exact kind/id target is readable in
full; discover-only, concealed, missing, and absent references all produce no
credential metadata. Visible credentials expose only `ref`, `label`, object `href`
and optional `scope.access_type` as `access_type`. Neither `data.reference`, backend
storage locations, account details, secret values nor secret-content permissions
are copied into the preview. Metadata-only and secret-content readers receive the
same preview; content permission never triggers a secret read. Discover-only
Projects remain strict stubs and concealed Projects remain indistinguishable from
missing ones. Records are scoped by Project instance, preventing cross-Project
and deleted/recreated-Project reuse. UI permission guidance is unconditional and
does not reveal whether a hidden credential exists.

## Form execution

FastAPI reads repeated form fields asynchronously, then runs the synchronous
handler in a worker thread. This keeps database operations and optional GitHub
requests off the event loop. Each command uses its request session sequentially.
The GitHub workflow releases its database transaction before network I/O and
rechecks authority and revisions before storing observations.
