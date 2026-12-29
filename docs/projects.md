# Canonical Project Knowledge

Project is Blockwart's canonical container for reviewed work knowledge. It keeps the existing
top-level `project` kind and uses `data.category` to distinguish implementation, migration,
research, experiment, incident-review, and other work. A Project is not an asset: top-level
`lifecycle` and `health` are rejected, while the legacy catalog `status` remains separate from
the Project lifecycle described here.

`blockwart.domain.object_schema` is the single validation source for the UI, REST/API v1, Agent
API, MCP, search/context, seed and import services, migration tooling, and OpenAPI. MCP
`blockwart.describe_schema(kind="project")` publishes the fields, bounds, typed-reference kinds,
normalization, conditional rules, and the Project-specific contract from that registry.

## Common contract

Every canonical Project requires one closed `category` and one closed
`project_status`. If supplied, `schema_version` must be `1`.

| Field | Shape | Contract |
|---|---|---|
| `category` | enum | `implementation`, `migration`, `research`, `experiment`, `incident_review`, or `other` |
| `project_status` | enum | `planned`, `active`, `paused`, `completed`, `cancelled`, or `archived` |
| `objective` | text | Reviewed purpose, at most 4,000 characters |
| `in_scope`, `out_of_scope` | text arrays | Explicit scope, up to 50 nonblank entries of at most 2,000 characters |
| `managed_by` | closed object | Provenance only: `{kind: principal, principal_id: ...}` or `{kind: person|team, label: ...}`; it grants no access and carries no credentials |
| `started_at`, `completed_at`, `review_after` | RFC 3339 timestamps | Timezone required and normalized to UTC |
| `related_assets` | typed-reference array | Existing `host`, `system`, `network`, `device`, or `service` targets |
| `related_runbooks` | typed-reference array | Existing `runbook` targets |
| `related_decisions` | typed-reference array | Existing `decision` targets |
| `related_projects` | typed-reference array | Existing `project` targets |
| `sources` | source-entry array | Up to 50 closed, safe external references; Blockwart never fetches them |
| `agent_instructions` | multiline text | Optional project-specific user context, at most 16,000 characters; no permission or policy overrides |
| `current_summary` | text | Current reviewed state, at most 4,000 characters |
| `open_questions`, `blockers`, `recommendations`, `next_actions` | text arrays | Distinct machine-readable current knowledge, impediments, and follow-up lists |
| `lessons_learned` | text array | Retrospective knowledge shared by all categories |

`planned` rejects `started_at` and `completed_at`. Active and paused work requires
`started_at` and rejects `completed_at`. Completed work requires both timestamps. Cancelled and
archived records may represent work that never started, but if `completed_at` is present then
`started_at` is also required. Completion cannot precede start, and `review_after` cannot precede
completion (or start when there is no completion).

Unknown extension fields are additively preserved, but cannot replace these fields or bypass the
global nested secret checks. A field belonging to a different category is rejected at its exact
path rather than retained as contradictory canonical content.

## Safe sources and evidence

Each `sources` item requires a unique local `id`, `source_type`, `title`, and `url`. Source type is
the #144 shared vocabulary: `original`, `documentation`, or `reference`. A Project source may
also declare the optional closed `reference_kind`: `document`, `repository`, `issue`,
`pull_request`, `commit`, or `deployment`. This remains descriptive metadata and never defines
Project identity or triggers a fetch. Optional provenance is `author`, `publisher`,
`published_at`, and `retrieved_at`. Timestamps are timezone-aware;
retrieval cannot precede publication. Entries are closed, titles and provenance are bounded, and
URLs must be absolute HTTP(S) URLs without embedded credentials or secret-shaped query
parameters. Ordinary document selectors such as `?raw=true` or `?value=guide`
are valid, including on workspace and research sources.
Active-content schemes, executable/body fields, and secret-shaped keys or values at
any depth fail validation. The URL is stored and rendered as a safe external link only; Blockwart
does not download, preview, or import the original text.

Research `findings` are an ordered array. Each finding has a unique local `id`, a nonblank
`statement`, and one evidence grade:

- `source_backed` requires one or more unique `source_ids` that resolve to entries in `sources`;
- `observed` records a direct observation;
- `inferred` records an interpretation rather than presenting it as observation.

Optional `observed_at` and `verified_at` remain distinct from the catalog object's `updated_at`;
verification cannot precede observation. Multiple findings may conflict. Blockwart preserves
their separate IDs, statements, grades, sources, and timestamps and never merges one over another.

The catalog detail view validates source entries once and checks each finding against
the resulting source IDs. Display and edit views omit malformed historical rows and
flag affected sections without changing stored data. A Project with an additive
`endpoints` field can display its endpoints without gaining asset editing controls.

## Category fields

The category discriminator controls the allowed result fields:

| Category | Additional fields |
|---|---|
| `research` | `research_questions`, `hypotheses`, `methodology`, `findings`, `limitations`, `conclusions` |
| `experiment` | `hypothesis`, `setup`, `expected_result`, `observed_result`, `measurements`, `conclusion`, `reproducibility_notes` |
| `incident_review` | `incident_window`, `impact`, `detection`, `timeline_reference`, `root_cause`, `contributing_factors`, `remediation`, `prevention` |
| `migration` | `source_state`, `target_state`, `migration_plan`, `verification`, `rollback`, `outcome` |
| `implementation`, `other` | Common fields only |

An `incident_window`, when present, requires both ordered timestamps. A completed incident review
cannot complete before the incident ended. `timeline_reference` either names the append-only
object comments (`type: object_comments`) or one declared source (`type: source` plus
`source_id`). Experiment measurements are closed entries with a required name and quantity plus
optional unit and observation time; repeating the same name at the same time is ambiguous and is
rejected.

## Knowledge layers and authorization

Project fields are the current reviewed result state. Object comments are append-only chronology
and discussion. No comment or LLM output is automatically promoted into a finding,
recommendation, conclusion, status, or Decision. Audit records material canonical-field changes
and minimal comment metadata; it does not copy comment bodies or secret content. Typed Decision
links point to binding choices, and typed Runbook links point to resulting operational or recovery
procedures. Large originals stay in external documentation and only their safe minimized source
metadata is stored here.

Writes require every typed target to exist with the asserted kind. Authorized commands also
require read access to each target. Missing, wrong-kind, unauthorized, and concealed targets have
the same fail-closed public result. Read projections remove concealed typed links. Structured
`project_category`, `project_status`, and `related_object` filters require detail visibility;
discover-only stubs never expose or match hidden Project fields, evidence, source data, counts, or
relationship targets. Compact stubs contain no comments, while detail context returns
`recent_comments` separately from canonical `data`.

## Focused workspace and professional chronology

`/projects` is the authorized Project overview. It presents status, category, current summary,
next action, and latest authorized professional activity, with exact status/category filters.
Standalone roots and related Projects use the same projection. Filtering, activity lookup,
counts, ordering, and pagination happen only after detail authorization; discover-only Projects
do not appear or contribute a timestamp, count, relationship, or filter match.

`/projects/{id}` is the focused work view for objective, in/out of scope, current summary, open
questions, blockers, next actions, canonical typed object links, and safe external sources. Its
editor changes those reviewed canonical fields plus lifecycle status, responsibility and dates and preserves category-specific and additive
extension fields. To create unplaced Projects, grant the narrower
[`project_creator` capability](auth-rbac.md) rather than catalog-wide ownership.
Project creators and catalog owners can use the root-creation form or
`POST /api/v1/roots`. The creator receives Owner rights on the new Project,
not on other Projects.

The root-creation form is one form for every object kind, and several canonical paths belong to
more than one kind: `review_after` and the typed `related_*` links are Decision, Project, and
Runbook fields, while `in_scope` and `out_of_scope` are Project and Runbook fields. The form
therefore renders the union of those kinds' create fields once, with exactly one control per
canonical data path, so no second control can decide a submitted value or overwrite it with an
empty one. Labels and help text stay scoped to each kind's own schema and follow the selected
kind; the Project editor keeps the same one-control-per-path rule.

On a validation error or revision conflict, the catalog detail page reopens the
stored object's Project, Runbook or Decision editor with the error and safe
submitted values. Shared fields such as `review_after` do not select the editor.
Compare concurrent changes before resubmitting.

The Project professional chronology reuses `object_comments` and has exactly seven stable kinds:
`intent`, `implementation`, `result`, `decision`, `milestone`, `blocker`, and `note`. Each entry
retains its immutable ID, author snapshot, server-derived origin, source format, source text, and
timestamp. It is append-only and idempotent. The UI makes the common
**intent → implementation → result** sequence explicit, but no chronology entry is automatically
promoted into a canonical Project field. The immutable technical object-audit timeline remains a
separate resource and stores only minimized append metadata, never entry text.

REST v1 exposes the overview at `GET /api/v1/projects` and chronology at
`GET|POST /api/v1/projects/{id}/chronology`. Agent detail/context includes the five newest
authorized entries as `recent_project_chronology`. MCP maps the same contract through
`blockwart.list_projects`, `blockwart.list_project_chronology`, and
`blockwart.append_project_chronology`.

The compatibility rule is explicit and non-destructive. Revision `20260818_0018` adds a nullable
kind column and a closed database constraint. A Project comment whose kind is null—including all
pre-0018 Project comments and comments appended through the unchanged generic comment API—is
projected as `note`; its text and all immutable metadata remain untouched. Existing Project rows
remain readable with absent optional workspace fields. Non-Project comments retain their existing
schema, response, authorization, idempotency, and audit contracts and are never projected as
Project chronology. PostgreSQL retains the direct update/delete guards.
The historical downgrade guard refused to discard typed chronology; the
[0.3 migration](graph-migration.md) is forward-only.

### Compact project triage

For active projects, try
`GET /api/v1/projects?project_status=active&projection=compact&max_result_bytes=48000`
or `blockwart.list_projects({"project_status":"active","projection":"compact","max_result_bytes":48000})`.
Omit `projection` or use `full` for the unchanged overview. The compact page
adds `projection: "compact"`. Each row contains only `id`, `ref`, `label`,
`revision`, `category`, `project_status`, `next_action` and `last_activity_at`
(the latest chronology timestamp or `null`). The action is the first string
in the canonical `next_actions` list, or `null` if missing. It is never
shortened, inferred from chronology or replaced by a workspace task.

Optional `max_result_bytes` (512–262144) bounds either projection in UTF-8
bytes, not client characters. REST measures the JSON body; MCP measures the
serialized SDK tool result including the escaped JSON text, not the outer
JSON-RPC frame. Both include the envelope and cursor. Only complete rows
are returned, so follow `next_cursor` even on short pages, until it is
`null`. Keep the same principal, permissions, filters, sort and direction;
the budget, projection and row limit can change. If requested, `total`
remains the authorized filtered count, not the page length.

If no nonempty page fits, REST returns HTTP 413 and MCP returns a tool
error, both with code `payload_too_large`. Retry from the same input cursor
(or the start) with `compact` or a larger budget. If even one action is too
large for the client, report an incomplete list rather than skipping it.

## Research example

This completed research keeps questions, evidence, limitations, conclusions, and next steps
separate:

```json
{
  "id": "cache-read-path-research",
  "kind": "project",
  "label": "Shared-cache read-path research",
  "data": {
    "schema_version": 1,
    "category": "research",
    "project_status": "completed",
    "objective": "Determine whether a shared cache should be piloted for read-heavy APIs.",
    "in_scope": ["Search and catalog-read endpoints", "p95 and p99 latency"],
    "out_of_scope": ["Write-heavy batch jobs", "A production rollout"],
    "managed_by": {"kind": "team", "label": "Platform Engineering"},
    "started_at": "2026-05-01T09:00:00Z",
    "completed_at": "2026-05-16T15:00:00Z",
    "review_after": "2026-08-16T15:00:00Z",
    "research_questions": [
      "Which read paths gain enough latency headroom to justify a shared cache?",
      "What invalidation risks appear during write bursts?"
    ],
    "hypotheses": [
      "A shared cache lowers p99 for repeated catalog reads.",
      "Write bursts temporarily erase that benefit."
    ],
    "methodology": "Replay an anonymized week of request shapes against an isolated two-node setup.",
    "sources": [
      {
        "id": "http-semantics",
        "source_type": "original",
        "title": "HTTP Semantics",
        "url": "https://standards.example/rfc/http-semantics",
        "author": "HTTP Working Group",
        "publisher": "Standards Archive",
        "published_at": "2022-06-01T00:00:00Z",
        "retrieved_at": "2026-05-02T09:30:00Z"
      },
      {
        "id": "replay-report",
        "source_type": "original",
        "title": "Isolated cache replay report",
        "url": "https://engineering.example/reports/cache-replay-2026-05",
        "publisher": "Platform Engineering",
        "published_at": "2026-05-10T10:00:00Z",
        "retrieved_at": "2026-05-10T10:05:00Z"
      }
    ],
    "findings": [
      {
        "id": "read-tail-improved",
        "statement": "Repeated catalog reads showed a 31 percent lower p99.",
        "evidence_grade": "source_backed",
        "source_ids": ["replay-report"],
        "observed_at": "2026-05-08T11:00:00Z",
        "verified_at": "2026-05-12T14:00:00Z"
      },
      {
        "id": "write-burst-regression",
        "statement": "Invalidation traffic raised p99 during the largest write burst.",
        "evidence_grade": "observed",
        "source_ids": ["replay-report"],
        "observed_at": "2026-05-09T13:00:00Z"
      },
      {
        "id": "bounded-pilot-inference",
        "statement": "A read-only pilot is safer than enabling the cache for every endpoint.",
        "evidence_grade": "inferred",
        "source_ids": ["http-semantics", "replay-report"]
      }
    ],
    "limitations": ["The replay excluded production user identifiers.", "Only two nodes were tested."],
    "conclusions": ["Pilot the cache on read-only catalog endpoints only."],
    "lessons_learned": ["Measure invalidation traffic independently from cache hit rate."],
    "current_summary": "Research is reviewed; a bounded pilot is recommended.",
    "open_questions": ["What is the acceptable stale-read budget?"],
    "recommendations": ["Create a binding Decision before the pilot."],
    "next_actions": ["Draft the cache pilot Decision.", "Write the cache-disable Runbook."],
    "related_assets": ["service:catalog-api"],
    "related_decisions": ["decision:cache-pilot-scope"],
    "related_runbooks": ["runbook:disable-shared-cache"]
  }
}
```

A comment such as “Replay rerun queued after the write-burst anomaly” is chronology on this
object. It does not replace either finding or change the recommendation.

## Incident-review example

```json
{
  "id": "upload-outage-review-2026-04",
  "kind": "project",
  "label": "Upload outage review",
  "data": {
    "schema_version": 1,
    "category": "incident_review",
    "project_status": "completed",
    "objective": "Explain the upload outage and prevent recurrence.",
    "managed_by": {"kind": "person", "label": "Incident Commander"},
    "started_at": "2026-04-02T03:00:00Z",
    "completed_at": "2026-04-09T12:00:00Z",
    "incident_window": {
      "started_at": "2026-04-02T01:10:00Z",
      "ended_at": "2026-04-02T02:40:00Z"
    },
    "impact": "Uploads failed for 38 percent of requests for ninety minutes.",
    "detection": "The synthetic upload probe alerted six minutes after the first failure.",
    "timeline_reference": {
      "type": "object_comments",
      "note": "Timestamped responder chronology is retained in this object's comments."
    },
    "root_cause": "A stale database connection pool was not recycled after failover.",
    "contributing_factors": ["The pool had no post-failover health check.", "The alert omitted the pool generation."],
    "remediation": ["Recycled the pool and drained failed workers."],
    "prevention": ["Add pool-generation health checks.", "Exercise failover quarterly."],
    "lessons_learned": ["Recovery checks must validate new connections, not only process health."],
    "current_summary": "Review approved and prevention work assigned.",
    "related_assets": ["service:upload-api", "system:upload-db-primary"],
    "related_decisions": ["decision:database-pool-health-policy"],
    "related_runbooks": ["runbook:recover-upload-db-failover"]
  }
}
```

The Decision is the binding health-policy choice. The Runbook is the executable recovery
procedure. Responder comments remain the append-only timeline; none becomes `root_cause` or
`prevention` without an explicit, audited Project update.

## Migration example

```json
{
  "id": "postgres-14-to-16",
  "kind": "project",
  "label": "PostgreSQL 14 to 16 migration",
  "data": {
    "schema_version": 1,
    "category": "migration",
    "project_status": "completed",
    "objective": "Move the catalog database to PostgreSQL 16 without data loss.",
    "in_scope": ["Catalog database", "Audit and comment history", "Rollback rehearsal"],
    "out_of_scope": ["Application feature changes"],
    "managed_by": {"kind": "principal", "principal_id": "svc-database-migration"},
    "started_at": "2026-06-01T08:00:00Z",
    "completed_at": "2026-06-12T22:00:00Z",
    "source_state": "PostgreSQL 14 single primary with nightly backups.",
    "target_state": "PostgreSQL 16 primary and verified streaming replica.",
    "migration_plan": [
      "Restore a production-shaped backup into the rehearsal environment.",
      "Run the schema and data verification suite.",
      "Freeze writes, perform the cutover, and retain the old primary read-only."
    ],
    "verification": [
      "Compare per-table row counts and foreign-key integrity.",
      "Verify IDs, grants, comments, audit events, and sequence next values.",
      "Run API, MCP, and installed-package smoke checks."
    ],
    "rollback": "Stop writes, point the application at the retained PostgreSQL 14 primary, and replay no partial changes.",
    "outcome": "Cutover completed in the maintenance window; all integrity checks passed.",
    "lessons_learned": ["Sequence verification belongs in every populated rehearsal."],
    "related_assets": ["system:catalog-db-primary", "system:catalog-db-replica"],
    "related_decisions": ["decision:adopt-postgresql-16"],
    "related_runbooks": ["runbook:rollback-postgresql-cutover"],
    "sources": [
      {
        "id": "pg16-upgrade",
        "source_type": "documentation",
        "title": "PostgreSQL 16 upgrading guidance",
        "url": "https://database.example/docs/postgresql-16/upgrading",
        "publisher": "Database Documentation Team",
        "published_at": "2026-01-10T00:00:00Z",
        "retrieved_at": "2026-05-20T09:00:00Z"
      }
    ],
    "current_summary": "Migration completed and the rollback window closed.",
    "next_actions": ["Archive the retained PostgreSQL 14 volume after the approved retention period."]
  }
}
```

## Legacy classification and migration

Existing free-form Project rows remain readable with the same IDs and data. Any rewrite must
satisfy the canonical contract. Blockwart never guesses category or status and never imports
external source text. `blockwart-db projects` performs a deterministic, read-only dry run by
default and reports blockers for missing or invalid category/status, ambiguous or contradictory
category fields, malformed source/evidence sections, invalid canonical lifecycle, stale digests,
and mappings for unknown or already-canonical objects.

A reviewed version-1 YAML mapping binds a shallow `data_patch` to the SHA-256 of the exact old
canonical JSON data. Unmentioned extension fields are preserved:

```yaml
version: 1
projects:
  - object_id: postgres-14-to-16
    expected_data_sha256: 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
    data_patch:
      category: migration
      project_status: completed
      started_at: "2026-06-01T08:00:00Z"
      completed_at: "2026-06-12T22:00:00Z"
      source_state: PostgreSQL 14 single primary
      target_state: PostgreSQL 16 primary and replica
```

Replace the example digest before review. Hash only the old `data` object,
not the full record, the proposed patch or the stored JSON string. The
migration sorts keys, escapes non-ASCII characters, uses compact separators
(`,` and `:`) and hashes the UTF-8 bytes without a trailing newline.
The dry run reports mismatches, not the expected digest.

As an authorized operator, use the matching Blockwart installation and a
read-only connection to the database being reviewed. This example prints
only the digest; replace the example ID with the exact Project ID.

```bash
python - postgres-14-to-16 <<'PY'
import json, os, sys
from sqlalchemy import create_engine, text
from blockwart.services.project_migration import project_data_sha256

engine = create_engine(os.environ["BLOCKWART_DATABASE_URL"])
with engine.connect() as conn:
    conn.execute(text("SET TRANSACTION READ ONLY"))
    data = conn.execute(
        text("SELECT data_json FROM catalog_objects WHERE kind = 'project' AND id = :id"),
        {"id": sys.argv[1]},
    ).scalar_one()
    print(project_data_sha256(json.loads(data)))
PY
```

If the digest changes, review the changed data and patch together before
updating the mapping. Review without writes:

```bash
blockwart-db --mapping projects.yaml projects
```

Apply is separately explicit:

```bash
blockwart-db --mapping projects.yaml --apply projects
```

Both modes reject duplicate YAML keys at any depth. Before writing, apply locks
the batch rows and their typed data references in ID order and checks each
reference against the current catalog. A missing or wrong-kind target aborts the
whole batch; the locks last until the transaction ends.

Apply rejects every plan with a blocker and rejects a plan if any source row changed after
planning. The enclosing transaction makes a multi-row apply all-or-nothing. Successful changes
preserve IDs and unknown fields, increment the existing revision exactly once, and add a minimal
`project_normalize` audit event. There is no table-shape change, so #145 adds no Alembic revision;
the PostgreSQL data-only workflow leaves unrelated rows unchanged, along with
relationships, grants, comments, audit history, sequences, or foreign keys.


## Project management extension

The additive record layer, its non-destructive compatibility contract, rights, REST/MCP APIs,
versioned knowledge pages, external accesses, search and browser workflows are specified in
[Project workspace](project-workspace.md). Existing text lists are never converted implicitly.

## Project Instructions for agents

The optional common `data.agent_instructions` field stores up to 16,000
characters of multiline, plain-text project-specific user context, across all
Project categories. Create/edit forms and both Project detail views have a
labelled **Project Instructions** section (German: **Projektanweisungen**).
Existing Projects need no migration; absent instructions remain absent. The
browser editors preserve instructions when an older submission omits the
control; submitting an empty control clears it. Browser submissions normalize
CRLF and CR line endings to LF before the character-limit check, matching the
textarea length. Full-object REST/MCP writes retain their existing text and
replacement semantics: include fields you want to keep. Historical non-text
values under this newly reserved name remain stored but are not presented as
Project Instructions in the UI or typed API context fields.

For example, a fictional prototype can record:

```text
This is a PoC. Prefer mocks for external dependencies.
Use proportional checks focused on the changed behavior.
```

This is user context, not executable policy or a new source of authority. It
cannot override higher-priority instructions, grant permissions, authorize
infrastructure changes, or waive required checks. Editing it uses the existing
Project write permission and ETag checks. Display is escaped plain text, not
rendered HTML or Markdown.

Normal authorized object context and summary reads expose the complete field
as `agent_instructions`, including compact/context/full REST and MCP reads,
Project lists and the workspace coverage overview. Context detail documents
also retain `data.agent_instructions`. Projected reads put it in the `knowledge`
section: a field mask excluding `knowledge` omits the top-level field; selecting
`detail` still includes the canonical data document. Discover-only stubs
and concealed Projects never expose instructions; Project lists remain detail-only.
Instructions are not added to the catalog free-text search index or search
snippets. The dedicated single-Project workspace search continues its existing
policy of searching all canonical curated Project fields for detail-authorized
readers, so it also finds these instructions.
