# Using research from another project

Open a research page and select **Research links → Used by**.
To see the impact of a correction,
filter by the **old** version. Open the linked and current versions side by
side. The comparison covers **only the directly cited page**. A newer
version calls for checking that link, not for rejecting the original result.
Use **Cited research and ideas** on the other record to follow the same edge
back. Older destination revisions remain in history.
See the [worked example](research-journeys.md).

For example, if you cite answer v1 and its observation changes from v1 to v2,
the **answer page version is unchanged**. Select **Check evidence for answers**
to find the answer in the source project's reassessment list. The separate
**Answers affected by changes to this page** link filters that list by the
changed input: follow it from the observation, not from the unchanged answer.
If the answer itself later changes to v2, **Linked version** still opens v1
and **Current version** opens v2. Neither comparison reassesses the answer.

## Cite or take up an idea

1. On a [structured research page](project-research.md) or one of its
   historical versions, copy the field **Copy this version reference**.
   The reference is a local inspection path ending in `?version=…`, not
   an external URL. Open the destination page or item, choose **Link research
   to this record** and paste the reference. Alternatively, expand the
   manual fields and enter the project ID, page UUID and version instead.
   Cite a page in another project; for local citations use **Informed by**.
2. To take up an idea, choose an existing task or decision, or use **New
   task from an idea** in the destination workspace, paste the idea reference
   and supply the title. Promotion accepts an idea from this or another
   project. It does not copy
   the source title, change the idea's state, create an assignment, accept a
   requirement, provision anything or contact anyone.
3. **Preview link** checks permission and shows both the linked version
   and the current version with their titles. Expand **Inspect here** on
   the source and destination to read the saved versions without leaving
   the confirmation form or losing a proposed task title. **Cancel** saves
   nothing. **Save link** creates only the
   permanent reference, even if the source is an idea; **Create task and
   save link** is the separate task action. Confirming rechecks permissions,
   the destination project’s identity and revision, and the current source
   version seen in the preview. If anything changed, even if a new project
   uses the same ID, preview again. A historical pin stays historical.
   Reopen the destination’s outgoing links to verify the result.

The full record and version links remain available for deeper inspection.
For privacy, leaving the page or switching tabs discards the preview,
including any task title. After following a link, return to the destination
and start a new preview. Expanding a version in place makes no request and
does not open any URLs in the record.

One project owns the authoritative page. You need detail access to both
projects and write permission on the **destination**. Linking never grants
access. Both sides are checked on every request, including retries. Links
are not copied into text, ordinary record history, search excerpts, or
operational impact. An ordinary edit by an older client cannot drop them.
Losing access, deleting a project or reusing its public ID cannot redirect
a citation. A reader sees only the links they can still follow. Avoid
copying private source content into public titles, tasks or notes yourself.

## Review a single use

In any destination workspace, open **External citations to review**. This
browser list shows only unresolved citations you can still read, not task
promotions. It returns 20 at a time (1–50 with `limit`), with no hidden
count; restart the list after permission changes. Follow the links to the
destination and source, including the exact versions originally linked.

With write access to the destination, choose **Preview replacement for this
citation** here or in the record’s outgoing links. Use **Inspect here** to
compare the old pair with the two current versions. Each distinct version
is shown once per record. **Confirm replacement** adds the new citation
(or reuses that exact pair if already linked) and marks only the selected
old citation as historical. The two project instances and record UUIDs
must match. Different destination revisions, records and projects are
separate uses. The old link stays readable in both directions. Neither
record changes. If either side changed during review, refresh and check
again.

Publishing a new source version, editing the destination or saving another
link — even to the same page — never closes a reminder. A later source
change can open one for the replacement. This is not an evidence review.

## API and MCP

Use the usual authenticated workspace routes under
`/api/v1/projects/{object_id}/workspace`. No new MCP tool is required.
Check the installed tools' input schemas before using these optional modes.
On an older graph the new operations return a conflict pending an explicit
[schema upgrade](graph-migration.md), not an empty list. Ordinary record
operations remain available.

- **Read:** `GET /research-links/{record_id}?direction=incoming&version=2&limit=10`
  or `blockwart.get_project_record` with `object_id`, `record_id`,
  `link_direction="incoming"`, `version=2`, `limit=10`. Use `outgoing`
  to follow sources. The anchor accepts a UUID or local short code.
  Omit `version` to see all pins for that anchor. Each entry describes
  `home` (citing), `source` (cited), the relation, whether the link created
  a task and the direct version comparison. For a historical citation,
  `superseded_by` identifies the replacement’s `home_version` and
  `source_version` on those same records and `needs_review` is false.
  Otherwise `superseded_by` is null and `needs_review` reports
  `source.version != source.current_version`. It can be false while the answer’s
  own `context.research.needs_review` is true. Read that record directly or
  search the source project for [`research:changes`](project-experiments.md#read-and-reassess)
  via `GET /search` or `blockwart.search_project_workspace`.
  At most 50 links, default 20. Continue with `next_cursor` as `cursor` on the same query. There is
  no hidden count. Restart without a cursor if permissions change.
- **Write:** `POST /research-links` with the destination project's current
  `If-Match` and an `Idempotency-Key` (16–128 visible ASCII characters).
  For MCP pass the body as `record` in `blockwart.save_project_record`
  with `object_id`, `if_match` and `idempotency_key`. Do **not** set the
  outer `record_id`. These writes do not supersede citations; use the browser
  review above for that explicit choice. Example preview (replace the illustrative IDs):

```json
{
  "kind": "research_link",
  "relation": "cite",
  "source_project_id": "study",
  "source_record_id": "2c341384-8ad5-4db8-a3aa-99a52a433f18",
  "source_version": 2,
  "home_record_id": "361ac2f8-0f96-4636-8847-bc92c6531ab0",
  "preview": true
}
```

For `promote`, use an idea as the source and a task or decision as the
destination. For a new task **replace** `home_record_id` with
`new_task_title`. Preview is the default and does not reserve anything.
Set `preview: false` only for an intentional write. After a lost response,
retry the identical write with the original key, body and precondition.
The task and link commit together; a failed write leaves neither. At most
one new task per destination project and originating idea can be generated.
On a conflict, read back and reconcile instead of inventing new keys.
On a stale project revision, refresh and preview again.

## Scope of review

A link records **both** immutable project instances, record UUIDs and
versions. A single request takes one step; cycles do not expand recursively.
A page can be cited by several projects or at several versions. Historical
edges are retained rather than retargeted. A title edit does not certify
inspection of changed evidence. Use the existing [explicit reassessment](project-experiments.md)
for a local answer, and cite the new version on the intended revision when
appropriate. The cross-project view shows direct references, not transitive
claims about external evidence. Inspect local findings and affected answers
inside their authorized project. No change propagates automatically.
