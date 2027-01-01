# Capture an idea and return to it later

[Documentation](README.md) · [Catalog](catalog.md#knowledge-and-projects) · [MCP and API](agents.md) · [Verification](verification.md#regression-map)

## One project, one identity

1. Open **Projects → New item**. Enter *Compare local speech models* and a summary such as *Compare offline recognition on a small computer*. Save. This starts an **Idea** with a stable project ID. The summary is required and limited to 500 characters. Motivation, possible goals, tags and links can wait.
2. Choose **Edit**. Enter the motivation *Keep audio local*, the goal *Compare accuracy and memory usage* and the tag **speech**. Find the idea again with the status and tag filters. A status change keeps the same project and all its entries. Choose Idea, Planned, Active, Paused, Completed or Discarded directly. No sequence is mandatory.
3. Add a task *Benchmark*, a question *Does it work offline?* and a next step *Try a smaller model*. Add a requirement when a goal needs its own acceptance criteria or pinned evidence. Check off the task. Completed work remains on the page and can be reopened.
4. Under **Notes and findings**, choose a finding, research note, decision, experiment or evidence. Enter a title, a short result, optional tags and a source. Record facts and models as individual findings. Choose **Link task** to relate a finding to the benchmark. Use its pencil to revise just that entry. A chronicle entry remains append-only.
5. Attach the generated benchmark report to the finding or to the whole project. Open the project again and download the report by name. A finding report requires read access to both the project and the finding. Project-only readers see no hidden findings or report names.

Older projects without a summary remain readable. Supply the short summary the next time you edit their brief. Historical descriptions stay available under Details. Existing requirements, research, evidence, repository records and issues remain independent catalog items.

## References and placement

Use **Add web link** for a GitHub or Gitea repository, issue, article or documentation. Give each URL a short title. Keep credentials and signed URLs out of this field. Web links are stored on the project and visible to its readers. The server does not contact the URL.

Use **Existing item** to reference a catalog record. For example link a notification service, a development LXC and a lab VM. The project shows these associations separately. If the service has a visible `runs_on` edge to another VM, that VM appears below the service. Missing placement means no visible record. Removing a reference keeps the target and its placement intact. A project grant does not grant access to linked items. No repositories or compute records are required for an idea.

## Agent workflow

Use the usual MCP tools or send the same JSON arguments to `POST /api/<operation>`. Inspect `schema=true` for current project states and work types. An example first call to `blockwart.save_object` follows.

```json
{
  "rev": 0,
  "key": "sample-speech-idea",
  "data": {
    "kind": "project",
    "name": "Compare local speech models",
    "fields": {"summary": "Compare offline recognition on a small computer"}
  }
}
```

Generate a new key for each write. Use the returned ID wherever this example refers to the project. Read the current revision before editing. A conflict requires another read.

| Operation | Arguments and effect |
| --- | --- |
| `find` | `{"kind":"project","status":"idea","tag":"speech"}` filters by both values. Omit the tag before adding it. |
| `inspect` | Request `id` and `sections:["project","base"]`. The project contains brief, goals, tasks, questions, next_steps, completed, findings, source_code, services, infrastructure, references, other entries and report metadata. Request `data` for a full replacement or to edit the URL list. |
| `save_object` | Send `id`, `rev`, `key`, `patch:{"status":"active","tags":["speech"]}` and `fields:{"motivation":"Keep audio local","goal":"Measure RAM"}`. Unspecified values remain unchanged. Arrays in a patch replace the corresponding array. |
| `save_object` | Create work with `rev:0` and `data` containing the project ID as parent, a name and a kind such as `task`, `question`, `next_step`, `requirement` or `finding`. Include `text`, `tags` and `fields.source` on a finding. |
| `save_object` | Send the **task's** ID and revision with `patch:{"status":"done"}`. Send the finding's own ID and revision with `patch:{"text":"Measured 3 GiB"}` to update only the result. |
| `save_object` | Add or remove a URL by patching the project's `urls` array. Each entry has a stable local `id`, `name`, `url` and `kind` from github, gitea, repository, article, issue or documentation. |
| `link` | Add a `related_to` edge from project to an existing item or from finding to task. Use `bases` with the source ID and current base. To detach, send the edge ID in `remove`, an empty `add` list and a fresh base. Hosting stays independent. |
| `save_object` | To attach a report send only the target `id`, `rev`, `key` and `report:{"name":"result.txt","base64":"T0sK"}`. To remove one supply `remove_report` with its ID instead. Each action increments the target revision. |
| `inspect` | Request `sections:["reports"]` on a target to list metadata. Supply its `id` and the selected `report_id` to retrieve the base64 payload. Permission is checked again. |

Reports are small catalog attachments. The limit is 1 MiB per file and 8 MiB of base64 data in total per catalog. Use PDF, UTF-8 TXT, MD, CSV or valid JSON. Downloads are saved as files. The app does not render uploads or scan their contents for malware. Treat them as untrusted. Administrator backups and JSON exports include report data. Protect both accordingly. Removal does not erase older backups.

See the [MCP example test](../tests/projects.py) and [browser test](../tests/projects-ui.mjs) for full requests, denied cases and reopening the same project.

## Bounded project reads

Send the JSON below to POST `/api/inspect` or MCP `blockwart.inspect`. Replace the IDs with visible records. Omitting project_sections retains the full project view. Compact project rows contain stable IDs, revisions and statuses, with responsibility where present. Read a particular work ID for its text. Report rows contain metadata only.

| Need | Request |
| --- | --- |
| Brief and open work | `{"id":"p","sections":["project","checkpoint"],"project_sections":["brief","tasks","questions","next_steps","blockers"],"project_limit":10}` |
| Outstanding blockers | `{"id":"p","sections":["project"],"project_sections":["blockers"]}` |
| Decisions | `{"id":"p","sections":["project"],"project_sections":["decisions"]}` |
| Infrastructure | `{"id":"p","sections":["project"],"project_sections":["infrastructure"]}` |
| Multiple projects | `{"ids":["p","q"],"sections":["project"],"project_sections":["tasks","completed"]}` |

Up to 12 IDs share the section selection. Other available sections are goals, findings, services, references, source_code, reports and other. Each section returns its own visible count, rows and continuation in stable catalog order. Brief is one row. The limit applies per section, defaults to 10 and tops out at 50. To continue tasks on p, repeat the query with `"project_cursors":{"p":{"tasks":"<continuation>"}}`. A changed visible section invalidates its continuation. Restart that section. Validators cover the requested projection. In [the synthetic batch](../tests/handoff.py) of 12 projects, each with eight 500-character completed tasks and one open task, the full response measured 61,934 UTF-8 bytes versus 3,894 for brief and tasks. Both measurements use compact JSON serialization without HTTP or MCP framing.

### Handoff between agents

Each agent keeps its own checkpoint from inspect. With the same account, POST `/api/history` or use `blockwart.history` with `{"id":"p","project_feed":true,"checkpoint":"<saved>","limit":20}`. Omitting checkpoint starts at the beginning. Read events in stored order, including equal timestamps. While more is true, send the last checkpoint and the same through value to keep the upper boundary fixed. Finish that batch before polling again without through. Limit is 1–100 with a default of 10.

The feed includes visible project and direct work-item changes, comments (first 180 characters), report metadata and link/unlink events in either direction when both endpoints are visible. A blocked_by link identifies that specific dependency. It does not update other tasks or their explicit status. Retrieve a work ID's history for full details. Work moving in joins with the move. Removal, movement out or permission changes can invalidate older checkpoints. On `refresh_required` discard cached membership, read a fresh index and checkpoint, then resume. A missing project requires checking access. Hidden-only events and unrelated projects do not advance the marker. Without project_feed, history remains object-scoped.

### Linked machines and maintenance

Use POST `/api/inspect` or MCP `blockwart.inspect`. These queries follow stored direct edges, excluding text mentions, implicit parentage and inferred hosting.

| Question | Request |
| --- | --- |
| What machines are linked? | `{"id":"p","sections":["neighbors"],"neighbors":{"compute_types":["physical_host","vm","system_container"]}}` |
| Which projects refer to the VM? | `{"id":"vm","sections":["neighbors"],"neighbors":{"kinds":["project"],"statuses":["active","planned","paused"]}}` |
| What runbooks apply? | `{"id":"vm","sections":["neighbors"],"neighbors":{"direction":"in","kinds":["runbook"],"relations":["operations_runbook_for","applies_to"]}}` |

Direction defaults to both. Use out on a runbook for its assignments. Status filters refer to the neighbor's catalog value. Each matching link counts once, including multiple edges to one object. Rows identify link, direction, relation and target. Repeat the neighbors object with its continuation. Limit defaults to 10 and tops out at 50. The original `trace` query with direction in, depth 1 and kind operations_runbook_for remains available.

POST `/api/find` or use MCP `blockwart.find` with `{"execution_host":"platform","select":["id","name"],"relationships":true}`. Each row includes distinct visible direct projects by state and assigned runbooks, plus up to three examples per group. Open includes idea, planned, active and paused, even without tasks. Completed and discarded are excluded. Explicit zero means none visible. An omitted summary means it was not requested. For the remaining matches use neighbors.

### Responsibility and workflow

Inspect with schema true for work_schema. Tasks, questions, next steps, blockers and decisions accept open, planned, active, in_progress, blocked, waiting, done, completed, cancelled and archived. New tracked work defaults to open. Done, completed, cancelled and archived are closed. Change the status to open to reopen. Decisions stay under decisions. The blocked filter tests explicit status. Notes and research do not require a workflow. Unchanged legacy values remain readable and editable. Correct unknown states deliberately before relying on open counts. A new unsupported state fails validation even in preview.

Use the work editor or `save_object` with the work ID, revision and fresh key. For example send `{"id":"task","rev":2,"key":"review-7","fields":{"assignee_ref":"account:agent-id","waiting_on_ref":"ref:reviewer","work_priority":"high"}}`. Null clears a field. Legacy free-text assignment and priority keys are left untouched. Priority is low, normal, high or urgent. Account references use the stable ID. Administrators may select active accounts. Other writers can reference themselves or use a documented external key such as ref:reviewer. Existing account references survive renaming and deactivation. Readers see the stored reference, so keep private details elsewhere. No assignment grants access or exposes an account directory.

| Question | POST `/api/find` or MCP `blockwart.find` |
| --- | --- |
| My open tasks | `{"kind":"task","work":{"assignee":"me","progress":"open"}}` |
| Decisions waiting on a person | `{"kind":"decision","work":{"waiting_on":"ref:reviewer","project_states":["active"],"progress":"open"}}` |
| High-priority unassigned work in a project | `{"parent":"p","work":{"assignee":"none","priority":"high","progress":"open"}}` |

Both party filters also accept any for a nonempty reference. Work search requires visibility of both parent and child. Combine with status for an exact work state. Use limit and next as offset. Each row gives the work ID, revision, project ID, statuses and responsibility. Use the same ID and current revision for follow-up edits.
