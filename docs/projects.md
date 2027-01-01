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
