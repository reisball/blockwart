<script>
  import { inventoryStatus } from "./compute.js";
  import Responsible from "./Responsible.svelte";
  import Placement from "./Placement.svelte";
  import SystemServices from "./SystemServices.svelte";
  import GuestConfig from "./GuestConfig.svelte";
  import ProjectReports from "./ProjectReports.svelte";
  import Fold from "./Fold.svelte";
  import { endpointType, endpointPort } from "./endpoints.js";
  let showEmpty = false;
  import {syncLabel,fieldShortcut} from "./sync.js";
  function prettyField(path) { return syncLabel(path,snap.definitions,t); }
  function override(path) {
    if (row.level>=3 && row.sync?.locked?.includes(path)) edit({...row,overridePath:path});
  }
  function downloadSkill(skill) {
    const link = document.createElement("a");
    link.download = "SKILL.md";
    link.href = URL.createObjectURL(new Blob([skill.markdown], { type: "text/markdown;charset=utf-8" }));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  }
  import { applicableFields, fieldGroup, fieldLabel, flags } from "./fields.js";
  import { formatTime } from "./preferences.js";
  import ProjectView from "./ProjectView.svelte";
  import NetworkView from "./NetworkView.svelte";
  import Operations from "./Operations.svelte";
  import References from "./References.svelte";
  import { caption } from "./graph.js";
  import Icon from "./Icon.svelte";
  import { api, problem, icon, work, uuid, relations, lang } from "./api.js";
  export let showSafe, mapObject, snap, rows, row, t, label, edit, create, open, back, refresh;
  let info = null,
    eventQuery = "",
    remote = "",
    protocol = "",
    port = "",
    source = "",
    verified = "",
    rewrite = "",
    tls = "",
    auth = "",
    graph = null,
    depth = 3,
    error = "",
    events = [],
    comment = "",
    relation = "related_to",
    target = "",
    note = "",
    prefix = "",
    pub = "",
    internal = "",
    ip = "",
    routes = null,
    mode = "info",
    secret = "",
    version = 0,
    notice = "",
    past = null;
  $: d = row.data;
  $: links = snap.edges.filter((l) => l.from === d.id || l.to === d.id);
  $: services = d.kind==="system" ? [...new Set(links.map(l=> l.kind==="runs_on" && l.to===d.id ? l.from : l.kind==="hosts" && l.from===d.id ? l.to : null).filter(i=>i && snap.items[i]?.data.kind==="service"))] : [];
  $: children = rows.filter(
    (r) =>
      r.data.parent === d.id &&
      r.data.kind !== "interface" && !services.includes(r.data.id) &&
      !(d.kind === "site" && ["network", "uplink"].includes(r.data.kind)),
  );
  $: parent = snap.items[d.parent];
  $: related = links
    .map((l) => ({ l, other: snap.items[l.from === d.id ? l.to : l.from] }))
    .filter((x) => x.other);
  $: linked = related.filter(
    (x) => mode !== "info" || !info?.compute || !["runs_on", "hosts"].includes(x.l.kind),
  );
  let request = 0;
  async function load() {
    const n = ++request;
    const [history, detail] = await Promise.all([api("history", { id: d.id }), api("inspect", { id: d.id })]);
    if (n === request) {
      events = history;
      info = detail;
    }
  }
  $: etag = snap.etag;
  $: if (etag) {
    info = null;
    events = [];
    graph = null;
    routes = null;
    load().catch((e) => (error = problem(e, t)));
  }
  async function act(op, params = {}) {
    error = "";
    notice = "";
    try {
      const out = await api(op, { id: d.id, key: uuid(), ...params });
      if (op === "trace") {
        if (out.routes) routes = out;
        else graph = params.continuation ? { ...out, edges: [...graph.edges, ...out.edges] } : out;
        return;
      }
      if (op === "vault") {
        secret = out.value || "";
        version = out.version || 0;
        notice = t("Vault operation completed.");
      }
      if (op === "comment") comment = "";
      if (op === "link") {
        target = "";
        note = "";
        prefix = "";
      }
      await refresh();
      if (op === "retire") {
        back();
        return;
      }
      await load();
    } catch (e) {
      error = problem(e, t);
    }
  }
  function link() {
    const pin = ["evidence_for", "cites", "informed_by"].includes(relation);
    const l = {
      from: d.id,
      to: target,
      kind: relation,
      note,
      protocol,
      remote_interface: remote,
      interface: port,
      source,
      verified_at: verified,
      ...(relation === "via" ? { rewrite, tls, auth } : {}),
      prefix: ["routes_via", "routes_to"].includes(relation) ? prefix : "",
      public: relation === "via" ? pub : "",
      internal: relation === "via" ? internal : "",
      source_rev: pin ? row.rev : 0,
      target_rev: pin ? snap.items[target]?.rev || 0 : 0,
    };
    act("link", { add: [l], remove: [], bases: { [d.id]: snap.bases[d.id] } });
  }
  function remove(l) {
    if (confirm(t("Remove link?")))
      act("link", { add: [], remove: [l.id], bases: { [l.from]: snap.bases[l.from] } });
  }
  function vault(action) {
    if (action === "read" || confirm(t("Change vault?")))
      act("vault", { mode: action, version, value: action === "write" ? secret : undefined });
  }
</script>

<button class="plain" on:click={back}><Icon name="ArrowLeft" />{t("Back")}</button>
<div class="line title">
  <div class="identity">
    <b class="tile large"><Icon name={icon[d.kind]} size={26} /></b>
    <div>
      <h1>{d.name}</h1>
      <small
        >{[
          label(row.compute?.type || d.kind),
          d.kind!=="system" && row.compute?.product,
          d.kind!=="system" && row.compute?.technology,
          label(row.compute?.function),
        ]
          .filter(Boolean)
          .join(" · ")}{d.status === "active" && d.kind !== "project" ? "" : " · " + label(d.status)} · Rev. {row.rev}</small
      >
      <Responsible person={row.responsible} {t} detail={true}/>
      {#if row.compute && (row.sync || row.compute.state !== "unknown")}
        {@const current = !["missing", "disconnected", "paused", "stale"].includes(row.compute.freshness)}
        <div class="runtime">
          <span>{t("Runtime state")}</span><b
            class="badge"
            class:good={current && ["online", "running"].includes(row.compute.state)}
            ><i></i>{label(row.compute.state)}</b
          >{#if !current}<small>{t("Last known state. Current operation unconfirmed.")}</small>{/if}
        </div>
      {/if}
    </div>
  </div>
  {#if row.level >= 3 && d.fields && d.kind !== "chronicle"}<button on:click={() => edit(row)}
      ><Icon name="Pencil" />{t("Edit")}</button
    >{/if}
</div>
<div class="tabs">
  {#each [["info", t("Overview")], ["links", t("Links")], ["history", t("History")]] as tab}
    <button
      class:active={mode === tab[0]}
      on:click={() => {
        mode = tab[0];
        secret = "";
        past = null;
      }}>{tab[1]}</button
    >{/each}
</div>
{#if error}<p class="error">{error}</p>{/if}{#if notice}<p class="success">{notice}</p>{/if}
{#if d.kind === "project" && mode === "info"}
  <ProjectView p={info?.project} {row} {snap} {rows} {t} {label} {edit} {create} {open} {refresh} />
{/if}
<div class="duo" use:fieldShortcut={override}>
  <div class="stack">
    {#if mode === "info"}
      {#if d.kind === "runbook" && info?.skill}
        <section class="panel content">
          <div class="line">
            <strong>SKILL.md</strong><button on:click={() => downloadSkill(info.skill)}
              ><Icon name="Download" />{t("Download skill")}</button
            >
          </div>
          <pre class="skill-preview">{info.skill.markdown}</pre>
          {#each info.skill.nested as nested}<button on:click={() => open(nested.id)}
              ><Icon name="BookOpen" />{nested.name} · v{nested.rev}</button
            >{/each}
          <strong>{t("Skill files")}</strong>
          <small>{t("Upload a file up to 1 MiB. Review attachments before use.")}</small>
          <ProjectReports
            skill={true}
            entry={d}
            reports={info.reports}
            canEdit={row.level >= 3}
            save={(_, params) => act("save_object", { rev: row.rev, ...params })}
            {t}
          />
        </section>
      {/if}
      {@const keys = applicableFields(d, snap.definitions).keys.filter(
        (k) =>
          !(
            d.kind === "runbook" &&
            ["summary", "when", "steps", "check", "rollback", "prerequisites"].includes(k)
          ) &&
          fieldGroup(d,k)==="details" && !(row.sync && k.startsWith("pve_")) &&
          (d.kind !== "project" || !["summary", "motivation", "goal"].includes(k)),
      )}
      {#if (!d.nic && d.kind !== "project") || d.text || d.endpoints.length || keys.some((k) => d.kind !== "project" || d.fields[k]) || (d.kind !== "project" && d.tags.length)}
        <section class="panel content">
          <div class="line">
            <h3>{d.kind==="system" ? t("Object information") : t("Details")}</h3>
            {#if d.kind==="system"}<button class="plain" aria-expanded={showEmpty} on:click={()=>showEmpty=!showEmpty}>{showEmpty?t("Hide empty fields"):t("Show empty fields")}</button>{/if}
          </div>
          {#if d.kind !== "project" && d.tags.length}<div class="chips">
              {#each d.tags as tag}<span class="badge">{tag}</span>{/each}
            </div>{/if}
          {#if d.text && d.kind !== "runbook"}<p class="prose">{d.text}</p>{/if}
          {#if d.fields}
            <dl class="field-grid">
              {#if d.kind==="system"}
                {#if row.compute?.product || row.compute?.technology}
                  <div><dt>{[row.compute.product && t("Product"),row.compute.technology && t("Technology")].filter(Boolean).join(" · ")}</dt><dd>{[row.compute.product,row.compute.technology].filter(Boolean).join(" · ")}</dd></div>
                {:else if !keys.some(k=>d.fields[k])}
                  <div><dt>{t("Compute type")}</dt><dd>{label(row.compute?.type || d.kind)}</dd></div>
                {/if}
              {/if}
              {#each keys.filter((k) => (!row.sync && d.kind!=="system") || showEmpty || d.fields[k]) as k (k)}
                {@const value = d.fields[k]}
                <div data-field={k} class:wide={k === "steps" || value?.length > 54}>
                  <dt>
                    {fieldLabel(k, snap.definitions, t)}
                  </dt>
                  <dd>
                    {#if !value}<span class="muted">{t("Not set")}</span>
                    {:else if k === "steps"}<ol>
                        {#each value.split("\n").filter(Boolean) as step}<li>{step}</li>{/each}
                      </ol>
                    {:else if k === "address_mode"}{label(value)}
                    {:else if snap.definitions[k]?.widget === "boolean" || (flags.includes(k) && ["true", "false"].includes(value))}{value ===
                      "true"
                        ? t("Yes")
                        : t("No")}
                    {:else}{value}{/if}
                  </dd>
                </div>
              {/each}
            </dl>
          {:else}<p role="alert" class="error">{t("Fields unavailable. Reload the object.")}</p>{/if}
          {#if d.endpoints.length}<h3>{t("All endpoints")}</h3>
            {#each d.endpoints as ep}
              <div class="minor">
                <span class="badge" class:good={ep.scope === "public"}>{label(ep.scope)}</span>
                <b>{endpointType(ep)}</b> <code>{ep.uri}</code>{#if endpointPort(ep.uri)}<small
                    >Port {endpointPort(ep.uri)}</small
                  >{/if}
                {#each related.filter((x) => x.l.kind === "via" && x.l.from === d.id && x.l.public === ep.id) as x}<small
                    >→ {x.other.data.name} → {d.endpoints.find((e) => e.id === x.l.internal)?.uri} · {x.l
                      .note}</small
                  >{/each}
              </div>
            {/each}{/if}
          {#if !d.nic && snap.networks[d.id]}{@const net = snap.networks[d.id]}
            <div class="minor">
              <strong>{t("Networks")}</strong>
              {#each net.ids as i}<button class="plain" on:click={() => open(i)}
                  >{snap.items[i].data.name}</button
                >{/each}
            </div>{/if}
          {#if links.some((l) => l.kind === "via" && l.to === d.id)}
            <h3>{t("Documented rules")}</h3>
            {#each links.filter((l) => l.kind === "via" && l.to === d.id) as l}
              {@const svc = snap.items[l.from].data}
              <div class="subpanel">
                <button class="plain" on:click={() => open(svc.id)}
                  >{svc.name}<Icon name="ChevronRight" /></button
                >
                <p>{svc.fields.summary || ""}</p>
                <code
                  >{svc.endpoints.find((e) => e.id === l.public)?.uri} → {svc.endpoints.find(
                    (e) => e.id === l.internal,
                  )?.uri}</code
                >
                <small
                  >{[l.rewrite, l.tls, l.auth, l.note, l.source, l.verified_at]
                    .filter(Boolean)
                    .join(" · ")}</small
                >
              </div>
            {/each}{/if}
          {#if d.kind!=="system" && row.sync && keys.some((k) => !d.fields[k])}<button
              class="plain"
              aria-expanded={showEmpty}
              on:click={() => (showEmpty = !showEmpty)}
              >{showEmpty ? t("Hide empty fields") : t("Show empty fields")} · {keys.filter(
                (k) => !d.fields[k],
              ).length}</button
            >{/if}
        </section>
      {/if}
      {#if info}<Operations {showEmpty} {snap} {info} {row} {open} {act} {refresh} {load} {label} {t} />{/if}
      {#if d.kind==="system"}<SystemServices {services} {row} {rows} {snap} {open} {act} {t}/>{/if}
      {#if info?.topology}<NetworkView view={info.topology} {row} {open} {create} {t} {label} />{/if}
      {#if d.kind === "credential" && snap.me.vault}
        <section class="panel content">
          <h3>OpenBao</h3>
          <label>{t("Protected value")}<input type="password" autocomplete="off" bind:value={secret} /></label
          >
          <label>Version<input type="number" min="0" bind:value={version} /></label>
          <div class="chips">
            <button on:click={() => vault("read")}>{t("Read")}</button><button
              on:click={() => navigator.clipboard.writeText(secret)}>{t("Copy")}</button
            >
            {#if snap.me.vault === "manage" && row.level >= 3}{#each ["write", "delete", "restore"] as op}<button
                  on:click={() => vault(op)}>{op}</button
                >{/each}{/if}
          </div>
        </section>
      {/if}
      {#if ["site", "host", "system"].includes(d.kind) || (children.length && d.kind !== "project")}
        <section class="panel content">
          <div class="line">
            <h3>{d.kind === "project" ? t("Project work") : t("Children")}</h3>
            {#if row.level >= 3}<button
                on:click={() =>
                  create(
                    d.kind === "project" ? "task" : ["host", "system"].includes(d.kind) ? "system" : "device",
                    d.id,
                  )}><Icon name="Plus" />{t("Add")}</button
              >{/if}
          </div>
          {#each children as child}<button class="minor line plain" on:click={() => open(child.data.id)}
              ><span
                >{child.data.name}<small
                  >{[label(child.compute?.type || child.data.kind), inventoryStatus(child, label)]
                    .filter(Boolean)
                    .join(" · ")}</small
                ></span
              ><Icon name="ChevronRight" /></button
            >{/each}
        </section>{/if}
    {:else if mode === "links"}
      {#if row.level >= 3}<form class="panel content" on:submit|preventDefault={link}>
          <h3>{t("New link")}</h3>
          <label
            >{t("Relation")}<select bind:value={relation}
              >{#each relations as type}<option value={type}>{caption({ kind: type }, $lang)} · {type}</option
                >{/each}</select
            ></label
          >
          <label
            >{t("Target")}<select required bind:value={target}
              ><option value="">{t("Select target")}</option
              >{#each rows.filter((r) => r.data.id !== d.id) as r}<option value={r.data.id}
                  >{r.data.name} · {label(r.compute?.type || r.data.kind)} · {r.data.id} · v{r.rev}</option
                >{/each}</select
            ></label
          >
          {#if ["routes_via", "routes_to"].includes(relation)}<input
              required
              placeholder="192.0.2.42/32"
              bind:value={prefix}
            />{/if}
          {#if relation === "via"}
            <select required bind:value={pub}
              ><option value="">{t("Public")}</option
              >{#each d.endpoints.filter((e) => e.scope === "public") as ep}<option value={ep.id}
                  >{ep.uri}</option
                >{/each}</select
            >
            <select required bind:value={internal}
              ><option value="">{t("Internal")}</option
              >{#each d.endpoints.filter((e) => e.scope !== "public") as ep}<option value={ep.id}
                  >{ep.uri}</option
                >{/each}</select
            >{/if}
          {#if relation === "via"}<label>Rewrite<input bind:value={rewrite} /></label>
            <div class="pair">
              <label>TLS<input bind:value={tls} /></label><label>Auth<input bind:value={auth} /></label>
            </div>{/if}
          <div class="pair">
            <label>{t("Protocol")}<input bind:value={protocol} /></label><label
              >{t("Interface / port")}<input bind:value={port} /></label
            >
          </div>
          <label>{t("Remote port")}<input bind:value={remote} /></label>
          <div class="pair">
            <label>{t("Source")}<input bind:value={source} /></label><label
              >{t("Verified")}<input type="date" bind:value={verified} /></label
            >
          </div>
          <label
            >{t("Notes or criteria")}<input required={relation === "evidence_for"} bind:value={note} /></label
          >
          <button class="primary">{t("Link")}</button>
        </form>{/if}
      <section class="panel content">
        <h3>{t("Trace links")}</h3>
        <div class="line">
          <input type="number" min="1" max="8" bind:value={depth} /><button
            on:click={() => act("trace", { depth })}>{t("Show hops")}</button
          >
        </div>
        {#if graph}
          {#each graph.edges as l}<div class="minor">
              <small>{t("Hop")} {l.hop} · {caption({ kind: l.kind }, $lang)}</small>
              <button class="plain" on:click={() => open(l.from)}>{snap.items[l.from]?.data.name}</button> →
              <button class="plain" on:click={() => open(l.to)}>{snap.items[l.to]?.data.name}</button>
              <small>{[l.protocol, l.interface, l.note, l.source].filter(Boolean).join(" · ")}</small>
            </div>{/each}
          {#if graph.limited}<small>{t("Partial graph")}</small>
            <button on:click={() => act("trace", { depth: graph.depth, continuation: graph.continuation })}
              >{t("Show more")}</button
            >{/if}
        {/if}
      </section>
      <section class="panel content">
        <h3>{t("Documented route")}</h3>
        <div class="line">
          <input placeholder="IPv4 / IPv6" bind:value={ip} /><button
            disabled={!ip}
            on:click={() => act("trace", { ip })}>{t("Check")}</button
          >
        </div>
        {#if routes}
          <small
            >{[
              snap.items[routes.origin]?.data.name,
              {
                connected: t("Directly connected"),
                explicit: t("Explicit route"),
                missing_context: t("Missing network or placement information"),
                ambiguous: t("Multiple paths"),
                multiple_targets: t("Multiple execution targets"),
                conflicting_evidence: t("Conflicting network information"),
              }[routes.resolution],
            ]
              .filter(Boolean)
              .join(" · ")}</small
          >
          {#each routes.routes as route}<p>
              {route.prefix} → {snap.items[route.to]?.data.name}
              {#if route.basis === "connected"}<small
                  >{snap.items[route.interface]?.data.name} · {route.address}</small
                >{/if}
            </p>{:else}<small>{t("No visible route documented")}</small>{/each}{/if}
      </section>
    {:else}
      <section class="panel content">
        <h3>{t("Changes and discussion")}</h3>
        <input
          type="search"
          placeholder={t("Field, value, account or token label")}
          bind:value={eventQuery}
        />
        {#each events.filter((e) => JSON.stringify(e)
            .toLowerCase()
            .includes(eventQuery.toLowerCase())) as e}<div class="minor">
            <strong>{e.actor}</strong> · {e.action}
            {e.rev ? "· v" + e.rev : ""}
            <small
              >{$formatTime(e.at)} · {e.access?.label || e.access?.kind || ""}
              {e.imported ? " · Import" : ""}</small
            >
            {#each Object.entries(e.changes || {}) as [field, delta]}
              <div class="minor">
                <strong>{field==="responsible_id"?t("Responsible"):delta.sync ? prettyField(field) : field.replace(/^fields\./, "")}</strong>
                {#if delta.sync}<span class="badge">{delta.sync==="manual"?t("Manual override"):t("Resume sync")}</span>{/if}
                <p class="prose">
                  {typeof delta.before === "object" ? JSON.stringify(delta.before) : delta.before} → {typeof delta.after ===
                  "object"
                    ? JSON.stringify(delta.after)
                    : delta.after}
                </p>
              </div>
            {/each}
            {#if ["link", "unlink"].includes(e.action)}<p>
                {caption({ kind: e.detail.kind }, $lang)} · {snap.items[e.detail.to]?.data.name}
                {e.detail.protocol || ""}
              </p>{/if}
            {#if e.action === "comment"}<p class="prose">{e.detail.text}</p>
            {:else}<details>
                <summary>{t("Show revision")}</summary>
                <pre>{JSON.stringify(e.detail, null, 2)}</pre>
              </details>{/if}
          </div>
        {/each}
      </section>
    {/if}
  </div>
  <aside class="stack">
    <button on:click={() => mapObject(d.id)}><Icon name="Network" />{t("Show on graph")}</button>
    {#if mode === "info" && info?.compute}<Placement {services} c={info.compute} {snap} {open} {label} {t} />{/if}
    {#if info?.access}<References {row} {snap} {t} access={info.access} {load} {showSafe} />{/if}
    {#if parent || linked.length || mode === "links"}
      <section class="panel content">
        <Fold
          title={t("Linked")}
          expanded={linked.length <= 6 || mode === "links"}
          hint={String(linked.length + (parent ? 1 : 0))}
        >
          {#if parent}<button class="plain minor" on:click={() => open(d.parent)}
              ><Icon name="Boxes" />{t("Catalog parent")} · {parent.data.name}</button
            >{/if}
          {#each linked as x}
            {@const managed = x.l.id === "pve-" + x.l.from && snap.items[x.l.from].sync?.managed}
            <div class="minor">
              <div class="line">
                <button class="plain" on:click={() => open(x.other.data.id)}
                  ><Icon name={icon[x.other.data.kind]} />{x.other.data.name}</button
                >
                {#if mode === "links" && !managed && snap.items[x.l.from].level >= 3}<button
                    aria-label={t("Remove")}
                    on:click={() => remove(x.l)}><Icon name="Trash2" /></button
                  >{/if}
              </div>
              <small
                >{x.l.from === d.id ? "→" : "←"}
                {[caption({ kind: x.l.kind }, $lang), inventoryStatus(x.other, label)]
                  .filter(Boolean)
                  .join(" · ")}
                {[
                  x.l.prefix,
                  x.l.protocol,
                  x.l.interface,
                  x.l.remote_interface,
                  x.l.note,
                  managed ? "" : x.l.source,
                ]
                  .filter(Boolean)
                  .join(" · ")}</small
              >
              {#if x.l.target_rev}
                <small
                  >v{x.l.source_rev} → v{x.l.target_rev}
                  {x.l.target_rev !== snap.items[x.l.to].rev || x.l.source_rev !== snap.items[x.l.from].rev
                    ? t("· earlier version")
                    : ""}</small
                >
                <button
                  class="plain"
                  on:click={async () =>
                    (past = await api("inspect", {
                      id: x.other.data.id,
                      rev: x.l.from === d.id ? x.l.target_rev : x.l.source_rev,
                    }))}>{t("Read revision")}</button
                >{/if}
            </div>
          {:else}{#if !parent}<small>{t("No visible links")}</small>{/if}{/each}
        </Fold>
        {#if past}<pre>{JSON.stringify(past.data, null, 2)}</pre>{/if}
      </section>
    {/if}
    <section class="panel content" data-source-details>
      <h3>{t("Source details")}</h3>
      {#if row.sync?.provider}
        <span
          >{t("Updated by")}
          {row.sync.label || "Proxmox"}{#if row.sync.updated_at} · {$formatTime(row.sync.updated_at)}{/if}</span
        >
        <Fold title={t("Show field changes")}>
          {#each [[t("Last changed fields"), row.sync.changed], [t("Managed fields"), row.sync.locked]] as [title, paths]}
            {#if paths?.length}<div><small>{title}</small>{paths.map(prettyField).join(" · ")}</div>{/if}
          {/each}
        </Fold>
      {:else}<small>{t("Last updated")} · {$formatTime(row.modified)}</small>{/if}
      {#each [[t("Manual override"),row.sync?.overridden],[t("Waiting for next sync"),row.sync?.resuming]] as [title,paths]}
        {#if paths?.length}<div class="notice"><strong>{title}</strong><small>{paths.map(prettyField).join(" · ")}</small></div>{/if}
      {/each}
      {#if row.sync?.external_id}<span>{t("External ID")} · {row.sync.external_id}</span>{/if}
      {#if row.sync?.reported_name && row.sync.reported_name !== d.name}<span
          >{t("Reported name")} · {row.sync.reported_name}</span
        >{/if}
      {#if row.sync?.missing_since}<span>{t("Missing since")} · {$formatTime(row.sync.missing_since)}</span
        >{/if}
      {#if row.compute?.observed_at && (row.sync?.updated_at !== row.compute.observed_at || row.compute.freshness !== "observed")}<small
          >{t("Last sync")} · {$formatTime(row.compute.observed_at)}{row.compute.freshness === "observed"
            ? ""
            : " · " + label(row.compute.freshness)}</small
        >{/if}
      {#if row.sync?.config?.status === "unavailable"}<GuestConfig
          part="system"
          config={row.sync.config}
          {t}
        />{/if}
      <small>ID · {d.id}</small>
    </section>
    <section class="panel content">
      <h3>{t("Comments")}</h3>
      {#if row.level >= 2}<form
          class="stack"
          on:submit|preventDefault={async () => {
            if (comment.trim()) await act("comment", { text: comment });
          }}
        >
          <textarea required bind:value={comment} placeholder={t("Write a comment …")}></textarea><button
            >{t("Comment")}</button
          >
        </form>{/if}
      {#each events.filter((e) => e.action === "comment") as e}<div class="minor">
          <strong>{e.actor}</strong><small>{$formatTime(e.at)}</small>
          <p class="prose">{e.detail.text}</p>
        </div>{/each}
    </section>
    {#if snap.me.admin}<button
        class="plain danger"
        on:click={() => {
          if (confirm(t("Delete item and links?"))) act("retire", { rev: row.rev });
        }}><Icon name="Trash2" />{t("Delete item")}</button
      >{/if}
  </aside>
</div>
