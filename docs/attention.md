# Needs attention

The attention view is one authorized, read-only answer to "what should someone
look at right now?". It introduces no new truth: it classifies the canonical
signals Blockwart already records into one deduplicated, severity-ordered list
that the HTML UI, REST v1, and MCP share.

An attention read is strictly a read. It runs no probe, opens no source file,
performs no DNS or network access, claims no lease, and writes no catalog,
audit, comment, coverage, or observation row. It also has no remediation model:
correcting a signal still uses the ordinary authorized write path of the domain
that owns it.

## Signals

`blockwart.domain.attention` owns the closed vocabulary; `blockwart.services.attention`
is the FastAPI-independent application resolver every surface consumes. The
categories stay semantically distinct, because they answer different questions
and are corrected in different places:

| Category | Question | Source of truth |
|---|---|---|
| `record_integrity` | Does the stored row satisfy the canonical schema? | catalog record diagnostics |
| `access` | Does an active Owner cover the object? | direct and inherited Owner grants |
| `monitoring` | What does the current observation say? | the provider-neutral projection (`service-monitoring.md`) |
| `release` | Is a newer stable upstream release safely proven? | the separate public release projection (`release-monitoring.md`) |
| `lifecycle` | What did an operator manually record? | canonical `lifecycle`/`health` |
| `endpoint` | Does the endpoint contract resolve one target? | monitoring target resolution |
| `placement` | Is the object placed in the canonical hierarchy? | canonical placement state |
| `relationship_integrity` | Do authorized relationships and typed references satisfy the domain rules? | canonical relationship diagnostics |
| `provenance` | Is the recorded provenance still fresh? | `provenance.md` |
| `runbook` | Is the Runbook reviewed and verified, and does a critical service have one? | `runbooks.md` and explicit service criticality |
| `knowledge` | Is the Decision/Project review current? | canonical review timestamps |
| `source_coverage` | Does the mapped inventory still match? | `source-coverage.md` |
| `task_deadline` | Which unfinished project tasks passed their deadline? | structured task due dates and canonical effective status |

Severities are `critical`, `warning`, and `info`. Item signal states are
`current` (present evidence asserts the problem now), `stale` (evidence exists
but passed its freshness boundary), and `unknown` (the signal applies but no
usable evidence exists). A whole category may additionally be
`not_applicable` in the summary when nothing in the authorized scope was
evaluated for that category; an item never carries that value. For example,
`access` is evaluated only on readable objects where the caller also has
`manage_access`. If none qualify, `not_applicable` does not mean every object
has an Owner.

The closed reason codes are:

| Reason | Category | Severity | Signal state |
|---|---|---|---|
| `record_corrupt` | `record_integrity` | `critical` | `current` |
| `access_owner_missing` | `access` | `warning` | `current` |
| `monitoring_observed_down` | `monitoring` | `critical` | `current` |
| `monitoring_check_error` | `monitoring` | `warning` | `current` |
| `monitoring_config_invalid` | `monitoring` | `warning` | `unknown` |
| `monitoring_observation_stale` | `monitoring` | `warning` | `stale` |
| `monitoring_never_observed` | `monitoring` | `info` | `unknown` |
| `release_update_available` | `release` | `warning` | `current` |
| `lifecycle_health_down` | `lifecycle` | `critical` | `current` |
| `lifecycle_health_degraded` | `lifecycle` | `warning` | `current` |
| `lifecycle_health_unknown` | `lifecycle` | `info` | `unknown` |
| `lifecycle_maintenance` | `lifecycle` | `info` | `current` |
| `endpoint_target_unresolved` | `endpoint` | `warning` | `unknown` |
| `placement_missing` | `placement` | `warning` | `unknown` |
| `placement_relationship_invalid` | `placement` | `warning` | `current` |
| `relationship_target_unresolved` | `relationship_integrity` | `warning` | `unknown` |
| `relationship_primary_ambiguous` | `relationship_integrity` | `warning` | `current` |
| `knowledge_relationship_invalid` | `relationship_integrity` | `warning` | `current` |
| `relationship_domain_invalid` | `relationship_integrity` | `warning` | `current` |
| `provenance_stale` | `provenance` | `warning` | `stale` |
| `provenance_unverified` | `provenance` | `info` | `unknown` |
| `runbook_review_overdue` | `runbook` | `warning` | `stale` |
| `runbook_unverified` | `runbook` | `warning` | `unknown` |
| `runbook_deprecated_unresolved` | `runbook` | `info` | `current` |
| `critical_service_runbook_missing` | `runbook` | `warning` | `unknown` |
| `knowledge_review_overdue` | `knowledge` | `warning` | `stale` |
| `knowledge_review_unscheduled` | `knowledge` | `info` | `unknown` |
| `coverage_import_drift` | `source_coverage` | `warning` | `stale` |
| `coverage_mapping_ambiguous` | `source_coverage` | `warning` | `current` |
| `coverage_not_collected` | `source_coverage` | `info` | `unknown` |
| `task_deadline_overdue` | `task_deadline` | `warning` | `current` |

An item carries only bounded safe content: the closed classification, a fixed
English `description`, an optional `detail_code` taken from an existing closed
domain vocabulary, an optional evidence timestamp, one authorized
navigation reference (`kind:id` plus its detail path), and the bounded service
evidence below where applicable. No message, exception
text, endpoint, path, credential, source excerpt, or private mapping is part of
this contract. The browser view translates `reason_code` through the EN/DE
catalogs rather than rendering the machine `description`.

## Compare service health in one read

Service rows in `lifecycle`, `monitoring` and `endpoint` include a
`service_status` object. Other rows omit it. In the browser, see **Evidence**
or open the service's **Monitoring** panel. A critical row is **not**
necessarily a measured outage. For example, this is an excerpt from
`GET /api/v1/attention?kind=service&severity=critical` or
`blockwart.get_attention({"kind":"service","severity":"critical"})`:

```json
{
  "reason_code": "lifecycle_health_down",
  "observed_at": null,
  "service_status": {
    "lifecycle": "active",
    "compatibility_status": "inactive",
    "manual_health": "down",
    "collection": "active",
    "state": "healthy",
    "observed_state": "healthy",
    "freshness": "fresh",
    "last_checked_at": "2026-12-01T11:59:59.000000Z",
    "effective_health": "healthy",
    "effective_health_source": "observation",
    "health_disagreement": true
  }
}
```

The operator recorded **Down**, but the current check succeeded. The reverse
case (manual **Healthy**, current **Down**) appears as
`monitoring_observed_down`. Select rows with
`service_status.health_disagreement == true` on each page. This is context on
an existing signal, **not** an additional reason or count. The compatibility
status is derived from lifecycle and manual health, not evidence that checks
are off. A change to visible evidence invalidates the filtered cursor; start
again with the same filters.

`observed_at` still belongs to the **reason** (for example a failed pull's
receipt time). `last_checked_at` dates the **measurement**, never the manual
assessment. A check error is not proof of failure. Disabled or paused checks,
stale or pending evidence, maintenance and non-comparable manual states do
not establish disagreement. See [service health evidence](service-monitoring.md#reading-service-health)
for interpretation and the bounded read for services without attention rows.

## Project-task deadlines

`task_deadline_overdue` is a `warning` with `current` evidence, distinct from
Project knowledge-review signals. A structured `item` whose `item_type` is
`task` contributes when it is not archived, has `due_at < generated_at`, and
its canonical effective status is not `done`. The instant exactly equal to
`due_at` is **not** overdue; timestamp offsets represent the same instant.
Undated tasks, future deadlines, completed tasks, archived tasks, and other
item types produce no deadline signal. The containing Project must be readable,
schema-valid and live (`planned`, `active`, or `paused`); finished Projects
produce no task signals.

Effective status uses the same resolver as the project workspace: local
authority uses the local status, while GitHub authority uses the fresh leading
issue observation, including repository-version validity. Unknown effective
status is not proof of completion, so it retains the overdue signal, just as
the workspace overdue flag does. Attention does not fetch GitHub or schedule
anything. Completing or reopening a task, archiving or unarchiving it, changing
or clearing its due date, or changing its effective external status is visible
on the next query.

Task targets have `scope="project_record"`, `ref="project_record:<UUID>"`,
`record_id`, and a direct `/projects/<project-id>/workspace/record/<UUID>`
`detail_path`. `object_id` and `kind="project"` identify the containing Project;
`label` is the task title and `project_label` identifies the Project in the UI.
Consequently `kind=project` includes its task deadlines. These two optional
record/context fields are null for ordinary object and catalog targets.
The target identity is the task UUID, not the Project, so multiple overdue
tasks in a Project each appear once without collapsing into a project-wide
review signal.

Project READ authorization is applied before workspace records/events are
loaded, then records are bound to the Project's immutable current instance.
Discover-only and concealed Projects, and orphaned records of older instances,
cannot contribute items, counts, evaluation states, or cursor contents. Only
the task's safe title, deadline and derived status reach the classifier;
external observation payloads and related references are never returned.
Filtered summaries, ordering, and keyset pagination use the same shared item
set as the browser, REST and MCP. `signals.task_deadline.evaluated` counts
non-archived tasks of readable, live Projects before item filters.

## Deduplication and ordering

Raw signals are collapsed to at most one item per target and category. Within a
category the registry order in `blockwart.domain.attention` is the published
priority, so the strongest raw signal wins and the weaker ones disappear
instead of repeating the same cause.

Ordering is severity, then category declaration order, then reason declaration
order, then the target reference. That total order is stable and does not
depend on database row order or dictionary iteration. Two facts are
deliberately reported in exactly one place: `mapped_stale` coverage is object
provenance and belongs to `provenance`; declared maintenance suppresses the
observed monitoring incident and is reported once as `lifecycle_maintenance`.

## Resolve a reminder in the browser

Follow the object name in the relevant row. **Manual health unknown** opens
the overview; use **Edit** to record an assessment. Measurement reminders
open monitoring, where you can see if automatic checks are off and when the
last result was collected. A healthy measurement and an unknown manual
assessment can both be true.

For **Documentation not verified** or **Documentation review overdue**, the
link opens the source and verification date. After checking the facts, an
editor can choose [**Verified today**](provenance.md#verify-the-documented-facts).
Only the documentation reminder clears. A missing measurement, a real outage,
a separate knowledge review or a source mapping discrepancy still needs its own
resolution.

## Start and end maintenance in the browser

Open a host, system, network, device or service and choose **Overview → Edit**.
Keep **Lifecycle** set to **Active**, set **Manual health** to **Maintenance**
and save. Check the saved values in Overview and the **Declared maintenance**
entry in **Needs attention**. **Planned** and **Retired** are lifecycle changes,
not a way to silence an incident.

Maintenance applies to this asset only. For a monitored service it takes
precedence over the observed state in effective health and suppresses observed
incidents in Needs attention. The last observation and its freshness remain
visible. To end maintenance, save another manual health value (**Unknown** if
not assessed). Effective health and attention then reflect the current evidence
again: for example, with automatic checks running, a fresh **Down**
observation takes effect even if the manual value is **Healthy**.

The saved status for older clients is read-only here: both **Maintenance** and
**Down** on an active asset map to **Inactive**. Older forms can still post
`status` alone. Changing it from `active` to `inactive` means `planned` with
`unknown` health; reposting an unchanged status preserves both dimensions.

## Not an incident

An intentional state must never be published as a problem:

- planned and retired assets, and finished or withdrawn Runbooks, Decisions,
  and Projects, still undergo record integrity and authorized Owner checks
  (`access_owner_missing`) before the lifecycle filter excludes other signals;
- an active asset whose manual health has never been assessed remains
  `unknown`; this is distinct from disabled monitoring and from an observed
  incident;
- service Runbook readiness applies only when the schema-valid service document
  explicitly declares `criticality="critical"`; a missing value means
  `standard`, and no name, prose, tag, health, or monitoring state is used to
  infer criticality;
- a service without a monitoring document, or with `enabled=false`, is exactly
  "not monitored" and produces no monitoring or endpoint signal;
- when the [application poller is off](service-monitoring.md#configuration-and-compatibility)
  (the default), a valid enabled service still gets endpoint diagnostics, but
  its observations do not count toward `monitoring`. Even a previous **Down**
  result is historical. No down, check-error, stale or missing-observation
  reminders appear. Invalid configurations still count and produce
  `monitoring_config_invalid`; without any evaluated service, `monitoring`
  is `not_applicable`;
- declared `maintenance` is authoritative and silences the observed incident
  without deleting or hiding the observation;
- an explicitly declared unassigned placement is a reviewed decision, not a
  gap; only a missing parent without that declaration is reported;
- when evaluated, stale or missing evidence is reported as `stale` or
  `unknown`, never as healthy;
- when no coverage snapshot exists at all, or the current snapshot contains no
  authorized mapped evidence, the summary reports
  `coverage_snapshot_state="not_collected"` and one `coverage_not_collected`
  item instead of claiming zero coverage problems or revealing source-only
  collection facts.

## Authorization and concealment

Authorization precedes items, counts, ordering, cursor binding, and errors. Only
objects the caller may read contribute signals; discover-only stubs contribute
nothing, so a detail-only fact cannot become a discover-only hint.

The derivation is authorization-stable by construction. Scalar signals are
read only after the object is readable. A stored typed reference on that
readable source remains a source-owned integrity fact even when its endpoint is
not readable. Before canonical diagnosis, every concealed, discover-only,
missing, deleted, or otherwise unresolvable endpoint is replaced by the same
impossible opaque reference. A stored relationship is treated the same way
when at least one valid readable endpoint can own the generic signal. The
canonical resolver therefore reports `dangling_typed_reference` identically for
an existing concealed endpoint and an absent endpoint; Attention publishes only
`relationship_target_unresolved` on the readable source/endpoint. Endpoint ids,
references, labels, existence state, diagnostic messages, and locations are
never returned or included in cursor material. Relationships with no readable
endpoint remain absent entirely. Runbook applicability still uses only fully
READ-authorized Runbooks and targets. The resolver reads the canonical
placement state of the stored row rather than the projected one, because a
concealed parent downgrades the projected state to `unknown`. Coverage rows
come from the existing authorized resolver, which removes concealed mappings
before state resolution. Concealing an object therefore changes no item, count,
signal state, order, cursor, or error except for removing that object's own
readable detail signals.

Attention consumes only the object-scoped `mapped` coverage projection. Its
`collected` state is derived from that authorized projection and carries no
global snapshot timestamp. Source-only facts — unmapped operational entries,
missing sources, and orphaned references — stay behind the existing
platform-admin boundary of
`GET /api/v1/source-coverage?scope=all` and never appear here.

## Cost

The resolver loads catalog rows and relationships once and reuses that snapshot
for placement, Runbook applicability, and relationship diagnostics. It also
loads the observation index and bounded coverage snapshot once per request.
Project workspace records and events are loaded in two additional batched
queries, never per Project or per task; no full record-context graph is derived.
Database access does not grow per readable object, and concealed and absent
single objects take the same statement path.

## Surfaces

- `GET /api/v1/attention` — see `api-v1.md`.
- `blockwart.get_attention` — see `mcp.md`.
- `/attention` in the browser UI, linked from the catalog navigation, with EN
  and DE labels for every category, severity, signal state, and reason.

All three call `blockwart.services.attention.query_attention_page` and therefore
share one vocabulary, one deduplication rule, one order, and one authorization
decision.

## Browser filters

The browser filter form exposes object kind (`kind`) and reason code
(`reason_code`) alongside category, severity, and signal state. Its options
come from the canonical object-kind and attention-reason vocabularies, with
English and German labels. Filters can be combined; an empty selection imposes
no restriction. Unsupported values receive the existing HTTP 400 invalid-filter
response through the shared resolver.

The summary and rows describe the same authorized, filtered set. Next-page
links retain every selected filter. Submitting the form normalizes non-empty
values and starts a new result set without the previous cursor; reusing a
cursor with changed filters is rejected. **Clear filters** returns to
`/attention`. The REST and MCP filtering contracts are unchanged.
