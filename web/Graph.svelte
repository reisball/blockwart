<script>
  import Icon from "./Icon.svelte";
  import { draw, site, colors, vlanSummary } from "./graph.js";
  import { lang, icon } from "./api.js";
  import { tick } from "svelte";
  export let snap,
    rows,
    t,
    label,
    open,
    settings = {},
    initial = "";
  let root = snap.items[settings.root] ? settings.root : initial,
    end = snap.items[settings.end] ? settings.end : "",
    depth = settings.depth ?? (snap.items[initial]?.data.compute?.type === "vm" ? 3 : 2),
    selected = settings.selected ?? Object.keys(colors).filter((x) => x !== "grouping"),
    viewer,
    w = 0,
    h = 0,
    zoom = 1,
    info = null,
    pan = null,
    term = settings.term || "";
  $: settings = { root, end, depth, selected, term };
  $: if (root && !snap.items[root]) root = "";
  $: if (end && !snap.items[end]) end = "";
  $: graph = draw(snap, root, end, Number(depth), selected, $lang);
  $: if (graph && w && h) fit(graph, w, h);
  $: targets = rows.filter((r) =>
    (r.data.name + " " + r.data.fields.aliases + " " + r.data.fields.role)
      .toLowerCase()
      .includes(term.toLowerCase()),
  );
  function fit(g, width, height) {
    zoom = g.none ? 1 : Math.max(0.68, Math.min(1.12, width / g.width, height / g.height));
    info = null;
    const origin = g.nodes.find((n) => n.id === root);
    tick().then(() => {
      if (viewer) {
        viewer.scrollTop = origin ? origin.y * zoom - height / 2 : 0;
        viewer.scrollLeft = origin ? origin.x * zoom - width / 2 : 0;
      }
    });
  }
  function toggle(name) {
    selected = selected.includes(name) ? selected.filter((x) => x !== name) : [...selected, name];
  }
  function focus(id) {
    term = settings.term || "";
    $: settings = { root, end, depth, selected, term };
    $: if (root && !snap.items[root]) root = "";
    $: if (end && !snap.items[end]) end = "";
    end = "";
    root = id;
    info = null;
  }
  function start(e) {
    if (e.pointerType !== "mouse" || e.target.closest("[role=button]")) return;
    pan = [e.clientX, e.clientY, viewer.scrollLeft, viewer.scrollTop];
    viewer.setPointerCapture(e.pointerId);
  }
  function move(e) {
    if (pan) {
      viewer.scrollLeft = pan[2] + pan[0] - e.clientX;
      viewer.scrollTop = pan[3] + pan[1] - e.clientY;
    }
  }
  function shorten(s, n) {
    return s.length > n ? s.slice(0, n - 1) + "…" : s;
  }
</script>

<section class="panel graph">
  <div class="graph-controls">
    <div class="tools">
      <label
        >{t("Filter start")}<input type="search" placeholder={t("Name or role")} bind:value={term} /></label
      >
      <label
        >{t("Start")}<select bind:value={root} on:change={() => (end = "")}>
          <option value="">{t("All nodes")}</option>
          {#each targets as row}<option value={row.data.id}
              >{row.data.name} · {label(row.compute?.type || row.data.kind)}</option
            >{/each}</select
        ></label
      >
      <label
        >{t("Destination (optional)")}<select disabled={!root} bind:value={end}
          ><option value="">{t("Neighborhood")}</option>
          {#each rows.filter((r) => r.data.id !== root) as r}<option value={r.data.id}>{r.data.name}</option
            >{/each}</select
        ></label
      >
      <label
        >{t("Depth")}<select disabled={!root || !!end} bind:value={depth}
          >{#each [1, 2, 3, 4, 5, 6, 7, 8] as n}<option value={n}>{n}</option>{/each}</select
        ></label
      >
    </div>
    <div class="chips">
      {#each [["physical", "Physical"], ["placement", "Placement"], ["grouping", "Grouping"], ["network", "Networks & routes"], ["apps", "Services"], ["other", "Other"]] as tab}
        <button class="layer" aria-pressed={selected.includes(tab[0])} on:click={() => toggle(tab[0])}
          ><i style:background={colors[tab[0]]}></i>{t(tab[1], "tab")}</button
        >
      {/each}
      <span class="spacer"></span><button
        aria-label={t("Zoom out")}
        on:click={() => (zoom = Math.max(0.15, zoom / 1.3))}>−</button
      >
      <button
        on:click={() => {
          if (!graph.none) zoom = Math.min(1.5, w / graph.width, h / graph.height);
        }}>{Math.round(zoom * 100)}% · {t("Fit")}</button
      ><button aria-label={t("Zoom in")} on:click={() => (zoom = Math.min(3, zoom * 1.3))}>+</button>
    </div>
  </div>
  {#if root && end}<div class="notice">
      {t(
        "Shortest documented connection across shown layers, traversed in either direction. Does not verify reachability.",
      )}
    </div>{/if}
  <div
    class="viewport"
    bind:this={viewer}
    bind:clientWidth={w}
    bind:clientHeight={h}
    on:pointerdown={start}
    on:pointermove={move}
    on:pointerup={() => (pan = null)}
    on:lostpointercapture={() => (pan = null)}
  >
    {#if graph.none}<div class="empty">
        <Icon name="Network" size={32} />{t("No visible connection for this selection")}
      </div>
    {:else}
      <svg
        width={Math.max(w, graph.width * zoom)}
        height={Math.max(h, graph.height * zoom)}
        xmlns="http://www.w3.org/2000/svg"
        aria-label="Graph"
      >
        <defs
          >{#each Object.values(colors) as color}<marker
              id={"arr" + color.slice(6, -1)}
              markerWidth="7"
              markerHeight="7"
              refX="7"
              refY="3"
              orient="auto"><path d="M0,0 L7,3 L0,6" fill={color} /></marker
            >{/each}</defs
        >
        <g
          transform={"translate(" +
            Math.max(0, (w - graph.width * zoom) / 2) +
            " " +
            Math.max(0, (h - graph.height * zoom) / 2) +
            ") scale(" +
            zoom +
            ")"}
        >
          {#each graph.edges as l}
            <g
              class="edge"
              role="button"
              tabindex="0"
              on:click={() => (info = l)}
              on:keydown={(e) => e.key === "Enter" && (info = l)}
            >
              <title>{l.text}</title>
              <polyline
                points={l.points}
                fill="none"
                stroke={l.color}
                stroke-width="2"
                stroke-dasharray={l.kind === "contains" || l.kind === "tunnel_to" ? "6 4" : "none"}
                marker-end={"url(#arr" + l.color.slice(6, -1) + ")"}
              />
              <rect
                x={l.x - l.width / 2}
                y={l.y - 11}
                width={l.width}
                height="22"
                rx="6"
                fill="var(--paper)"
                stroke={l.color}
              />
              <text x={l.x} y={l.y + 4} text-anchor="middle" font-size="11" fill="var(--ink)"
                >{shorten(l.text, 26)}</text
              >
            </g>
          {/each}
          {#each graph.nodes as n}
            <g
              transform={"translate(" + (n.x - 94) + " " + (n.y - 35) + ")"}
              class="vertex"
              tabindex="0"
              role="button"
              on:click={() => (info = n)}
              on:keydown={(e) => e.key === "Enter" && (info = n)}
            >
              <title>{[n.data.name, vlanSummary(n.data.nic, $lang)].filter(Boolean).join(" · ")}</title>
              <rect
                width="188"
                height="70"
                rx="10"
                stroke={n.id === root || n.id === end ? "var(--teal)" : "var(--line)"}
                stroke-width="2"
                fill={n.id === root ? "var(--soft)" : "var(--paper)"}
              />
              <text x="13" y="19" font-size="11" fill="var(--muted)"
                >{shorten(label(snap.items[n.id].compute?.type || n.data.kind), 28)}</text
              >
              <text x="13" y="39" font-size="14" font-weight="650" fill="var(--ink)"
                >{shorten(n.data.name, 21)}</text
              >
              <text x="13" y="57" font-size="11" fill="var(--teal)"
                >{shorten(
                  vlanSummary(n.data.nic, $lang) ||
                    n.data.nic?.addresses?.[0] ||
                    n.data.fields.address ||
                    n.data.fields.prefix ||
                    site(n.data, snap)?.name ||
                    "",
                  28,
                )}</text
              >
            </g>
          {/each}
        </g>
      </svg>
    {/if}
  </div>
  {#if info}
    <div class="graph-controls">
      <div class="line">
        <strong>{info.data ? info.data.name : info.text}</strong><button on:click={() => (info = null)}
          ><Icon name="X" /></button
        >
      </div>
      {#if info.data}<p>
          {vlanSummary(info.data.nic, $lang) ||
            info.data.fields.summary ||
            info.data.fields.hardware ||
            info.data.fields.role ||
            ""} · {site(info.data, snap)?.name || "—"}
        </p>
        <div class="chips">
          <button on:click={() => focus(info.id)}>{t("Set start")}</button
          >{#if root && info.id !== root}<button on:click={() => (end = info.id)}
              >{t("Set destination")}</button
            >{/if}
          <button class="primary" on:click={() => open(info.id)}>{t("Open details")}</button>
        </div>
      {:else}<p>{snap.items[info.from].data.name} → {snap.items[info.to].data.name}</p>
        <small>{[info.note, info.source, info.verified_at].filter(Boolean).join(" · ")}</small>{/if}
    </div>
  {/if}
  <div class="graph-controls">
    <small
      >{graph.nodes.length}
      {t("nodes")} · {graph.edges.length}
      {t("links")}
      {graph.limited ? t("· limited, choose a start") : ""} · {t(
        "Arrows show documented direction. Grouping adds the organizational hierarchy.",
      )}</small
    >
  </div>
</section>
