<script>
  import { api, problem, uuid, projectStates } from "./api.js";
  import ProjectReports from "./ProjectReports.svelte";
  import Icon from "./Icon.svelte";
  export let p, row, snap, rows, t, label, edit, create, open, refresh;
  let error = "",
    busy = false,
    target = "",
    url = "",
    title = "",
    category = "github",
    findingKind = "finding";
  $: d = row.data;
  $: canEdit = row.level >= 3;
  $: groups = [
    ["tasks", t("Tasks"), "task"],
    ["questions", t("Open questions"), "question"],
    ["next_steps", t("Next steps"), "next_step"],
    ["completed", t("Completed work"), ""],
    ["goals", t("Requirements"), "requirement"],
  ];
  $: refs = [
    ["source_code", t("Source code")],
    ["services", t("Related services")],
    ["infrastructure", t("Infrastructure links")],
    ["references", t("References")],
  ];
  function href(value) {
    try {
      const u = new URL(value);
      if (["http:", "https:"].includes(u.protocol) && !u.username && !u.password) return u.href;
    } catch {}
    return "";
  }
  async function write(op, args) {
    if (busy) return false;
    busy = true;
    error = "";
    try {
      await api(op, { ...args, key: uuid() });
      await refresh();
      return true;
    } catch (e) {
      error = problem(e, t);
      if (e.message === "conflict") await refresh();
      return false;
    } finally {
      busy = false;
    }
  }
  const save = (entry, params) => write("save_object", { id: entry.id, rev: entry.rev, ...params });
  const patch = (entry, fields) => save(entry, { patch: fields });
  const linked = (from, to) =>
    snap.edges.find((e) => e.from === from && e.to === to && e.kind === "related_to");
  async function link(from, to, remove = "") {
    const ok = await write("link", {
      bases: { [from]: snap.bases[from] },
      add: remove ? [] : [{ from, to, kind: "related_to" }],
      remove: remove ? [remove] : [],
    });
    if (ok) target = "";
  }
  async function addUrl() {
    if (
      await patch(p.brief, {
        urls: [...(d.urls || []), { id: uuid(), kind: category, name: title.trim(), url: url.trim() }],
      })
    ) {
      title = "";
      url = "";
    }
  }
  function provider(kind) {
    return kind === "github" ? "GitHub" : kind === "gitea" ? "Gitea" : label(kind);
  }
</script>

{#if error}<p class="error" role="alert">{error}</p>{/if}
{#if p}
  <section class="panel content brief" data-brief>
    <div class="line">
      <strong>{t("Project brief")}</strong>
      {#if canEdit}<select
          aria-label={t("Project status")}
          disabled={busy}
          value={p.brief.status}
          on:change={(e) => patch(p.brief, { status: e.currentTarget.value })}
        >
          {#each [...new Set([...projectStates, p.brief.status])] as state}<option value={state}
              >{label(state) || "—"}</option
            >{/each}
        </select>{:else}<span class="badge">{label(p.brief.status)}</span>{/if}
    </div>
    <div class="brief-grid">
      {#each [[t("Summary"), p.brief.summary], [t("Motivation"), p.brief.motivation], [t("Possible goals"), p.brief.goals]] as [heading, body]}
        <div>
          <small>{heading}</small>
          <p class="prose">{body || t("Not set")}</p>
        </div>
      {/each}
    </div>
    {#if p.brief.tags.length}<div class="chips">
        {#each p.brief.tags as tag}<span class="badge">{tag}</span>{/each}
      </div>{/if}
    <ProjectReports entry={p.brief} reports={p.reports} {canEdit} {save} {t} />
  </section>
  <div class="project-grid">
    <div class="stack">
      <section class="panel content" data-work>
        <div class="line">
          <h3>{t("Project work")}</h3>
          {#if p.completed.length + p.tasks.length + p.questions.length + p.next_steps.length}
            <small
              >{p.completed.length} / {p.completed.length +
                p.tasks.length +
                p.questions.length +
                p.next_steps.length}
              {t("done")}</small
            >
          {/if}
        </div>
        {#each groups as [group, heading, kind]}
          {#if p[group].length || (canEdit && kind)}
            <div class="minor" data-group={group}>
              <div class="line">
                <strong>{heading}</strong>
                {#if canEdit && kind}<button
                    class="plain"
                    aria-label={t("Add") + " · " + label(kind)}
                    on:click={() => create(kind, d.id)}><Icon name="Plus" size={16} />{label(kind)}</button
                  >{/if}
              </div>
              {#each p[group] as item}
                {@const record = snap.items[item.id]}
                <div class="line task">
                  {#if group !== "goals"}
                    <input
                      type="checkbox"
                      aria-label={item.name}
                      checked={group === "completed"}
                      disabled={busy || !(record?.level >= 3)}
                      on:change={async (e) => {
                        const box = e.currentTarget;
                        const ok = await patch(item, { status: box.checked ? "done" : "open" });
                        if (!ok) box.checked = group === "completed";
                      }}
                    />
                  {/if}
                  <button
                    class="plain task-name"
                    class:done={group === "completed"}
                    on:click={() => open(item.id)}>{item.name}</button
                  >
                  {#if record?.level >= 3}<button
                      class="plain"
                      aria-label={t("Edit") + " · " + item.name}
                      on:click={() => edit(record)}><Icon name="Pencil" size={14} /></button
                    >{/if}
                </div>
                {#if item.fields?.assignee_ref || item.fields?.waiting_on_ref || item.fields?.work_priority || ["blocked", "waiting", "in_progress"].includes(item.status)}
                  <small
                    >{[
                      label(item.status),
                      item.fields?.assignee_ref,
                      item.fields?.waiting_on_ref && t("Waiting for") + " " + item.fields.waiting_on_ref,
                      label(item.fields?.work_priority),
                    ]
                      .filter(Boolean)
                      .join(" · ")}</small
                  >
                {/if}
              {/each}
            </div>
          {/if}
        {/each}
        {#each p.other as child}<button class="plain" on:click={() => open(child.id)}
            >{label(child.kind)} · {child.name}</button
          >{/each}
      </section>
      <section class="panel content" data-findings>
        <h3>{t("Notes and findings")}</h3>
        {#if canEdit}
          <div class="line">
            <select aria-label={t("Entry type")} bind:value={findingKind}
              >{#each ["finding", "research", "decision", "experiment", "evidence", "page", "chronicle", "blocker", "issue", "repository", "article"] as kind}<option
                  value={kind}>{label(kind)}</option
                >{/each}</select
            >
            <button on:click={() => create(findingKind, d.id)}
              ><Icon name="Plus" size={15} />{t("Add entry")}</button
            >
          </div>
        {/if}
        {#each p.findings as finding}
          {@const record = snap.items[finding.id]}
          {@const writable = record?.level >= 3}
          {@const source = finding.fields?.source}
          <article class="minor stack" data-finding={finding.id}>
            <div class="line">
              <small>{label(finding.kind)}</small>
              {#if writable}<button
                  class="plain"
                  aria-label={t("Edit") + " · " + finding.name}
                  on:click={() => edit(record)}><Icon name="Pencil" size={14} />{t("Edit")}</button
                >{/if}
            </div>
            <button class="plain task-name" on:click={() => open(finding.id)}>{finding.name}</button>
            {#if finding.text}<p class="prose">{finding.text}</p>{/if}
            {#each Object.entries(finding.fields || {}).filter( ([k]) => ["result", "question", "answer", "conditions"].includes(k), ) as [k, v]}<div
              >
                <small>{label(k)}</small>
                <p class="prose">{v}</p>
              </div>{/each}
            {#if source}{#if href(source)}<a href={href(source)} target="_blank" rel="noreferrer noopener"
                  >{source}</a
                >{:else}<small>{source}</small>{/if}{/if}
            <div class="chips">
              {#each finding.tags || [] as tag}<span class="badge">{tag}</span>{/each}
              {#each finding.tasks as id}
                <button on:click={() => open(id)}>{snap.items[id]?.data.name}</button>
                {#if writable}<button
                    class="plain"
                    aria-label={t("Unlink task")}
                    on:click={() => link(finding.id, id, linked(finding.id, id).id)}
                    ><Icon name="X" size={14} /></button
                  >{/if}
              {/each}
            </div>
            {#if writable && p.tasks.length + p.completed.length}
              <select
                aria-label={t("Link task")}
                value=""
                on:change={(e) => e.currentTarget.value && link(finding.id, e.currentTarget.value)}
              >
                <option value="">{t("Link task")}</option>
                {#each [...p.tasks, ...p.completed].filter((i) => i.kind === "task" && !finding.tasks.includes(i.id)) as task}<option
                    value={task.id}>{task.name}</option
                  >{/each}
              </select>
            {/if}
            <ProjectReports entry={finding} reports={finding.reports} canEdit={writable} {save} {t} />
          </article>
        {:else}<small>{t("Not set")}</small>{/each}
      </section>
    </div>
    <section class="panel content" data-references>
      <h3>{t("References")}</h3>
      {#if canEdit}
        <form class="line" on:submit|preventDefault={() => link(d.id, target)}>
          <select aria-label={t("Existing item")} required bind:value={target}>
            <option value="">{t("Existing item")}</option>
            {#each rows.filter((r) => r.data.id !== d.id && r.data.parent !== d.id && !linked(d.id, r.data.id)) as r}
              <option value={r.data.id}>{r.data.name} · {label(r.compute?.type || r.data.kind)}</option>
            {/each}
          </select>
          <button disabled={busy || !target}>{t("Link")}</button>
        </form>
        <details>
          <summary>{t("Add web link")}</summary>
          <form class="stack" on:submit|preventDefault={addUrl}>
            <label
              >{t("Link type")}<select bind:value={category}
                >{#each ["github", "gitea", "repository", "issue", "article", "documentation"] as k}<option
                    value={k}>{provider(k)}</option
                  >{/each}</select
              ></label
            >
            <label>{t("Link title")}<input required maxlength="240" bind:value={title} /></label>
            <label>URL<input type="url" required bind:value={url} /></label>
            <button disabled={busy}>{t("Save link")}</button>
          </form>
        </details>
      {/if}
      {#each refs as [group, heading]}
        <div class="minor stack" data-ref={group}>
          <strong>{heading}</strong>
          {#each p[group] as ref}
            <div>
              <div class="line">
                {#if ref.url}<a href={href(ref.url)} rel="noreferrer noopener" target="_blank"
                    >{provider(ref.kind)} · {ref.name}</a
                  >
                  {#if canEdit}<button
                      class="plain"
                      aria-label={t("Unlink") + " · " + ref.name}
                      on:click={() => patch(p.brief, { urls: d.urls.filter((u) => u.id !== ref.id) })}
                      ><Icon name="X" size={14} /></button
                    >{/if}
                {:else}
                  <button class="plain task-name" on:click={() => open(ref.id)}>{ref.name}</button>
                  <small>{label(ref.type || ref.kind)}</small>
                  {#if ref.link && snap.items[ref.from]?.level >= 3}
                    <button
                      class="plain"
                      aria-label={t("Unlink") + " · " + ref.name}
                      on:click={() => link(ref.from, ref.id, ref.link)}><Icon name="X" size={14} /></button
                    >
                  {/if}
                {/if}
              </div>
              {#if ref.runs_on}
                <div class="chips">
                  <small>{t("Runs on")}</small>
                  {#each ref.runs_on as host}<button on:click={() => open(host.id)}
                      >{host.name} · {label(host.type)}</button
                    >{:else}<small>{t("Unknown")}</small>{/each}
                </div>
              {/if}
            </div>
          {:else}<small>{t("Not set")}</small>{/each}
        </div>
      {/each}
    </section>
  </div>
{/if}

<style>
  .brief {
    margin-bottom: 14px;
  }
  .brief-grid,
  .project-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 16px;
    align-items: start;
  }
  .project-grid {
    grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr);
    margin-bottom: 16px;
  }
  .stack,
  .content {
    gap: 10px;
  }
  .task {
    justify-content: flex-start;
    gap: 6px;
  }
  .task input[type="checkbox"] {
    flex: 0 0 16px;
  }
  .brief .line select {
    flex: 0 1 11rem;
  }
  .task-name {
    flex: 1;
    text-align: left;
    justify-content: flex-start;
    padding: 4px;
    font-weight: 600;
  }
  .done {
    text-decoration: line-through;
    color: var(--muted);
  }
  .line select {
    width: auto;
    min-width: 0;
    max-width: 100%;
  }
  form.line select {
    flex: 1;
  }
  section,
  article,
  button,
  a,
  p {
    overflow-wrap: anywhere;
    white-space: normal;
    min-width: 0;
  }
  .prose {
    white-space: pre-wrap;
    margin: 2px 0;
  }
  summary {
    cursor: pointer;
    color: var(--teal);
    margin-bottom: 8px;
  }
  @media (max-width: 900px) {
    .project-grid,
    .brief-grid {
      grid-template-columns: minmax(0, 1fr);
    }
  }
</style>
