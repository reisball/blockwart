# Using research from another project

Open a research page, note its **project ID, page UUID and version** and
select **Research links → Used by**. To see the impact of a correction,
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

1. Open a page or item in the project where the reference should live.
   Choose **Link research to this record** and enter the three source fields.
   For a citation the source must be a [structured research page](project-research.md)
   in another project. For a local citation keep using **Informed by**.
2. To take up an idea, choose an existing task or decision, or use **New
   task from an idea** in the destination workspace and supply the title.
   Promotion accepts an idea from this or another project. It does not copy
   the source title, change the idea's state, create an assignment, accept a
   requirement, provision anything or contact anyone.
3. **Preview link** checks permission and shows the proposed action. Inspect
   the source version and destination. Cancel to leave both alone or explicitly
   confirm. Reopen the destination's outgoing links to verify the result.

One project owns the authoritative page. You need detail access to both
projects and write permission on the **destination**. Linking never grants
access. Both sides are checked on every request, including retries. Links
are not copied into text, ordinary record history, search excerpts, or
operational impact. An ordinary edit by an older client cannot drop them.
Losing access, deleting a project or reusing its public ID cannot redirect
a citation. A reader sees only the links they can still follow. Avoid
copying private source content into public titles, tasks or notes yourself.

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
  a task and the direct version comparison. Link `needs_review` is exactly
  `source.version != source.current_version`. It can be false while the answer's
  own `context.research.needs_review` is true. Read that record directly or
  search the source project for [`research:changes`](project-experiments.md#read-and-reassess)
  via `GET /search` or `blockwart.search_project_workspace`.
  At most 50 links, default 20. Continue with `next_cursor` as `cursor` on the same query. There is
  no hidden count. Restart without a cursor if permissions change.
- **Write:** `POST /research-links` with the destination project's current
  `If-Match` and an `Idempotency-Key` (16–128 visible ASCII characters).
  For MCP pass the body as `record` in `blockwart.save_project_record`
  with `object_id`, `if_match` and `idempotency_key`. Do **not** set the
  outer `record_id`. Example preview (replace the illustrative IDs):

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
