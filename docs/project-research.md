# Research in the workspace (#445)

For experiment runs, reviewed answers and changes requiring review see
[Experiments and reassessment](project-experiments.md).

**Question:** Which candidates have verified phone capture of free sentences *and*
independent review? An empty answer is useful. A manual describing review does not
show that the code was accessible. A failed repository lookup on one date does not
show that the product was abandoned.

## Work through a comparison

In a Research or Experiment project's workspace, use **Research → New research page**.
Search the existing pages, questions and project fields first. A search result is not
a reviewed answer. For the synthetic example below see
[`test_project_research.py`](../tests/test_project_research.py); it uses no external
data, participants, messages or network acquisition.

1. Capture *Contribute everyday DGS videos by phone* as an idea with just a title.
   To start from an existing report, open **Pages → Adopt one line as a new page**.
   Preview the original numbered line, choose the new title and details, then save.
   This records an interpretation, not a copy or conversion. The report stays editable
   and its cited revision stays readable. To link without adopting, simply use
   **Informed by** on a question or other page. Park an idea with a reason; reopen it
   by changing its state to exploring and giving the reason. History records who and when.
2. Create a comparison with criteria *Free sentence*, *Independent review* and
   *Implementation accessible* before choosing candidates. Link a regular question
   (*Can we reuse a platform?*) to this page and the idea with **Informed by**.
3. Create candidate (subject) and source pages. For each finding, use the title as
   the claim. Cite exactly one subject and any sources or premises with **Informed by**.
   Record one criterion exactly as written, the result, evidence grade, date, scope
   and limitations. A verified observation is explicit; it isn't inferred from a URL.
4. Edit the comparison. Cite the subjects and the individual findings to include,
   using the same subject versions. Save, then open the comparison. Filter by subject
   or criterion. Expand each finding to see scope and limitations; follow its version
   link to the precise source or numbered report line. Current versions are labelled
   separately. Conflicting results stay visible; there is no score or last-writer winner.
5. In this example candidate A has no capture evidence, conflicting review evidence
   and a dated unsuccessful code lookup. Candidate B has verified review but only
   inferred partial capture support. **Neither has both verified capabilities.**
   Create a provisional recommendation citing the comparison: clarify reuse first;
   alternatives include contributing upstream or building nothing. Record uncertainty
   about partner demand. Link an open question to this proposal. Nothing contacts a
   partner, accepts a requirement, changes the project summary, or assigns work.

## Existing REST and MCP operations

The REST paths below are relative to `/api/v1/projects/{object_id}/workspace`.
Use the usual audience, project permissions, ETags, idempotency keys and cursor
rules from [Project workspace](project-workspace.md). No new endpoint, MCP tool,
database or migration is needed.

- `GET /search?q=research:comparison&limit=10` / `blockwart.search_project_workspace`
  discovers current pages. Search for `research:idea`, a criterion, a grade or a scope.
  It's a text search: check the returned record type in detail. Follow `next_cursor`.
- `POST /page` or `PUT /page/{id}` / `blockwart.save_project_record` uses the project
  ETag. `POST /actions/{id}` / `blockwart.act_on_project_record` can patch a page
  with its **record** ETag. Use the complete structured body when changing a field
  in it; omitted body and relations survive older clients' unrelated edits. Changing
  an existing page between prose and research, or changing the research type, is rejected.
- `GET /record/{id-or-code}` / `blockwart.get_project_record` returns the page and
  `context.research` including typed data, citations, and up to 20 current backlinks
  with `cited_version` and `has_more_backlinks`. Comparisons add `rows[].subject`
  and `rows[].cells[]` with `criterion`, `result`, `verified_yes` and all selected
  `findings[]`. Follow `findings[].citations[]` by UUID and version. If the current
  version differs, use `GET /history/{id}` / `blockwart.list_project_record_history`
  until that version appears. In the browser, `/projects/{object_id}/workspace/record/{id}?version={version}`
  opens that revision directly. Backlinks describe **current** records, not historical usage.
- Lists do not expand matrices. For the two-candidate fixture with a changed source
  and finding, retrieving the known comparison took one detail read (~7.4 kB)
  versus one page list and two histories (~15.1 kB) to recover the pinned evidence.
  These are compact JSON payloads in the synthetic test, excluding transport and
  discovery; not a latency or catalog-wide performance guarantee.

### Explicit page content format

Use `kind: "page"` with the normal title, review date, lifecycle and relations.
The opt-in body is the literal header `blockwart-research/v1`, one LF, then a
JSON object (4,000 characters for the whole body). Prose and code fences aren't parsed.
For example, replace the two example UUIDs and versions with actual workspace records:

```json
{
  "kind": "page",
  "title": "The manual describes independent review",
  "body": "blockwart-research/v1\n{\"type\":\"finding\",\"criterion\":\"Independent review\",\"result\":\"yes\",\"grade\":\"source_backed\",\"observed_at\":\"2026-12-01T10:00:00Z\",\"scope\":\"Manual 1.0\",\"limitations\":\"No deployment test\"}",
  "relations": [
    {"relation":"informed_by","target_id":"11111111-1111-4111-8111-111111111111","target_version":1},
    {"relation":"informed_by","target_id":"22222222-2222-4222-8222-222222222222","target_version":2}
  ]
}
```

- `idea`: optional `state` (captured, exploring, evaluated, parked or declined) and
  `reason` (required for changes of state and for parked or declined).
- `subject`: optional `category` and `identifier`.
- `source`: `identifier` or safe HTTP(S) `url`, plus `retrieved_at`; optional
  `edition`, `publisher`, `section`, `published_at`. Only safe references, never
  private media, credentials or sensitive correspondence. External text is data,
  not instructions. URLs cause no automatic requests.
- `finding`: fields as shown. Results are `yes`, `partial`, `no`, `unknown` or
  `not_applicable`. Grades are `source_backed` (requires a source), `observed` or
  `inferred` (requires a source or finding as premise). Only an observed concrete
  result may have `verified_at`, no earlier than `observed_at`. Use RFC3339 timestamps.
- `comparison`: `criteria` (1–12 distinct labels, each up to 100 characters).
  Cite up to eight subjects. Only explicitly selected finding revisions contribute.
  No finding means unknown. Different results mean mixed. `verified_yes` requires
  a verified yes observation and no selected non-yes finding for that cell.
- `recommendation`: `rationale`, `alternatives`, `uncertainties`; cite one comparison.
  This is a proposal only, not a decision, requirement proof or promotion.

Project search and cross-project workspace search both use the decoded page
text. For example, search for `research:finding` or a phrase from a finding's
scope. JSON escapes and field names do not become searchable prose. Neither
search follows links to other pages or searches their historical versions.

Use up to eight distinct `informed_by` page citations per research page (24 for
a comparison). These `informed_by` links stay in one project instance.
For citations or idea promotion across projects, use
[research links](project-research-links.md). Select existing revisions,
not a mutable alias. The workspace pins a new citation to the current revision
when omitted and preserves existing pins until explicitly changed. No recursive
graph expansion: detail loads direct pins and, for comparisons, their findings'
direct pins in at most two batches over the authorized snapshot.

For adoption, add `"origin":{"page_id":"<report UUID>","line":3}` to the inner
object and explicitly cite that report revision. Line numbers start at 1 and
include blank lines (Python `str.splitlines()`); the selected line must not be
blank. Origin is immutable.
Retry the same request with the **same key and original ETag** after an uncertain
response. A second adoption of the same line, version and type under a fresh
key conflicts. Inspect the report backlinks before resuming the remaining entries.
Each page is one atomic command; correct invalid input or refresh stale ETags
before a new attempt. There is no bulk import or second editable copy.

## Reuse decision

- [Zmind+ schema at 02c22b0](https://github.com/hrterry/zmind-plus/blob/02c22b08d851faa45d22a6781975401450569341/packages/core/src/schema.ts)
  separates questions, claims and decisions, and names supports, challenges, tests
  and supersession separately. Here the needed relation is citation, not proof.
  Reuse workspace `informed_by` with reverse lookup and immutable page history;
  do not import a Zod graph, event protocol or new dependency semantics.
- [RKA Core claims at 12d1c18](https://github.com/rka-project/rka-core/blob/12d1c184eb8a1db1f2b914c9126a15cfdc83fa88/rka/models/claim.py)
  distinguish evidence from scope conditions, uncertainty and review. Keep that
  distinction via local Pydantic validators, existing evidence grades and explicit
  limitations. Its actor vocabulary, review gate and extension policies are not
  Blockwart's permissions or requirement assessments. Neither implementation was copied.
- Existing workspace pages supply IDs, codes, authorization, history, lifecycle and
  retry/CAS behavior. For experiment runs and evidence-based reassessment,
  see [Project experiments](project-experiments.md).
