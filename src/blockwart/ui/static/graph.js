(() => {
  // Browser history owns navigation. Never restore an old graph from it.
  const back = document.querySelector("#graph-back");
  if (history.length > 1 && document.referrer &&
      new URL(document.referrer).origin === location.origin) {
    back.hidden = false;
    back.addEventListener("click", () => history.back());
  }

  let observer;
  let selectionEvents;
  let discarded = false;
  let editor;
  function discard(event) {
    const main = document.querySelector("main");
    // Discard the graph on every hide. A dirty editor is not a graph
    // snapshot: keep only that detached form for the same document.
    if (event?.type === "pagehide") editor = null;
    else if (!discarded) editor = main.querySelector?.("[data-inspector][data-dirty]");
    discarded = true;
    observer?.disconnect();
    observer = undefined;
    selectionEvents?.abort();
    selectionEvents = undefined;
    main.replaceChildren();
  }
  function refresh() {
    if (discarded && !document.hidden) {
      discarded = false;
      if (editor) {
        const panel = editor;
        editor = null;
        panel.dispatchEvent(new Event("blockwart:resume"));
      } else {
        location.reload();
      }
    }
  }

  window.addEventListener("pagehide", discard);
  window.addEventListener("pageshow", refresh);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) discard();
    else refresh();
  });
  if (document.hidden) discard();

  const icons = {
    host: "M3 3h18v7H3zM3 14h18v7H3zM6 6.5h2M6 17.5h2",
    system: "M3 4h18v13H3zM12 17v4M7 21h10M6 8l2 2-2 2m5 0h5",
    device: "M5 5h14v14H5zM9 9h6v6H9zM8 2v3m8-3v3M8 19v3m8-3v3M2 8h3m14 0h3M2 16h3m14 0h3",
    network: "M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4M6 16v-4h12v4",
    service: "M7 7l-5 5 5 5M17 7l5 5-5 5M14 4l-4 16",
    project: "M3 6h7l2 3h9v11H3zM3 12h18",
    runbook: "M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14",
    decision: "M12 2l10 10-10 10L2 12zM8 12l3 3 5-6",
    credential_reference: "M12 13a5 5 0 1 1-2-2L19 2l3 3-2 2-1-1-2 2 1 1z",
    record: "M5 3h10l4 4v14H5zM14 3v5h5M9 12h6M9 16h4",
  };
  function svg(tag, attributes = {}) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attributes)) el.setAttribute(key, value);
    return el;
  }

  // Reuse the server's ordinary detail links, including separate project record links.
  function vertex(row) {
    const { kind, hops, caption, type } = row.dataset;
    const frame = svg("foreignObject", { width: 1, height: 1 });
    const link = row.querySelector(".graph-detail").cloneNode(false);
    link.className = "graph-vertex";
    link.dataset.kind = kind;
    link.dataset.hops = hops;
    link.title = link.getAttribute("aria-label");
    const orb = document.createElement("span");
    orb.className = "graph-orb";
    const icon = svg("svg", { viewBox: "0 0 24 24", "aria-hidden": true });
    icon.append(svg("path", { d: icons[kind] }));
    orb.append(icon);
    const label = document.createElement("span");
    label.className = "graph-caption";
    const text = document.createElement("strong");
    text.textContent = caption;
    label.append(text);
    const role = row.querySelector(".graph-role");
    if (role) {
      label.append(role.cloneNode(true));
      link.title += " · " + role.textContent;
      link.setAttribute("aria-label", link.title);
    } else if (+hops < 2) {
      const sub = document.createElement("small");
      sub.textContent = type;
      label.append(sub);
    }
    link.append(orb, label);
    frame.append(link);
    return { row, frame, link, label, orb, hops: +hops, children: [], routes: new Set() };
  }

  // These are the rendered proofs, not a reconstruction of other possible routes.
  // Shared prefixes draw once; different types and opposite directions stay separate.
  function connections(nodes, legend) {
    const lines = new Map();
    const types = new Set();
    const pairs = new Map();
    for (const node of nodes) {
      for (const step of node.row.querySelectorAll(".lane .edge")) {
        const { source, target, relation, association } = step.dataset;
        const key = [source, target, relation].join(":");
        if (!lines.has(key)) {
          const from = nodes[source];
          const to = nodes[target];
          const name = step.querySelector("strong").textContent;
          const group = svg("g", { "data-relation": relation });
          if (association) group.dataset.association = association;
          const title = svg("title");
          title.textContent = from.row.dataset.caption + " · " + name + " → " + to.row.dataset.caption;
          const path = svg("path", { class: "graph-line" });
          const tip = svg("path", { class: "graph-tip" });
          group.append(title, path, tip);
          const line = { from, to, group, path, tip };
          lines.set(key, line);
          const pair = [source, target].sort().join(":");
          if (!pairs.has(pair)) pairs.set(pair, []);
          pairs.get(pair).push(line);
          // One canonical relation can have several documented network meanings.
          const meaning = association || relation;
          if (!types.has(meaning)) {
            const item = document.createElement("span");
            item.setAttribute("role", "listitem");
            item.dataset.relation = relation;
            if (association) item.dataset.association = association;
            item.textContent = name;
            legend.append(item);
            types.add(meaning);
          }
          // The first predecessor assigns a sector only, never the highlighted routes.
          const parent = from.hops < to.hops ? from : to;
          const child = parent === from ? to : from;
          if (!child.parent) {
            child.parent = parent;
            parent.children.push(child);
          }
        }
        node.routes.add(lines.get(key));
      }
    }
    for (const group of pairs.values()) {
      group.forEach((line, i) => {
        const direction = line.from === group[0].from ? 1 : -1;
        line.bend = group.length === 1 ? 0.06 : (i - (group.length - 1) / 2) * direction * 0.26;
      });
    }
    return [...lines.values()];
  }

  function drawLine(line) {
    const { from, to, bend } = line;
    const dx = to.x - from.x, dy = to.y - from.y;
    const x = (from.x + to.x) / 2 - dy * bend, y = (from.y + to.y) / 2 + dx * bend;
    const a = Math.atan2(y - from.y, x - from.x);
    const b = Math.atan2(to.y - y, to.x - x);
    const startX = from.x + (from.r + 2) * Math.cos(a);
    const startY = from.y + (from.r + 2) * Math.sin(a);
    const endX = to.x - (to.r + 3) * Math.cos(b);
    const endY = to.y - (to.r + 3) * Math.sin(b);
    line.path.setAttribute("d", `M${startX} ${startY}Q${x} ${y} ${endX} ${endY}`);
    line.tip.setAttribute("d", "M0 0l-9-3.8 2 3.8-2 3.8z");
    line.tip.setAttribute("transform", `translate(${endX} ${endY}) rotate(${b * 180 / Math.PI})`);
  }

  // Allocate nested sectors by leaf count rather than forcing each level into equal slots.
  function spread(node, angle, span) {
    node.angle = angle;
    let left = angle - span / 2;
    for (const child of node.children) {
      const width = span * child.weight / node.weight;
      spread(child, left + width / 2, Math.min(Math.PI, width));
      left += width;
    }
  }

  function overlap(a, b) {
    return Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) *
      Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
  }

  // Try each caption position against the viewport, all icons, earlier captions and arrows.
  function position(node, bounds, occupied, arrows) {
    const { x, y, r, w, h } = node;
    const gap = r + 6;
    const candidates = [
      { side: "below", x: x - w / 2, y: y + gap, w, h },
      { side: "above", x: x - w / 2, y: y - gap - h, w, h },
      { side: "left", x: x - gap - w, y: y - h / 2, w, h },
      { side: "right", x: x + gap, y: y - h / 2, w, h },
    ];
    if (w > 2 * r) {
      for (const box of candidates.slice(0, 2)) {
        candidates.push({ ...box, x: x - r, align: "start" },
          { ...box, x: x + r - w, align: "end" });
      }
    }
    for (const box of candidates) {
      box.blocked = Math.max(0, w * h - overlap(box, bounds));
      for (const other of occupied) box.blocked += overlap(box, other);
      box.loss = box.blocked * 100 + (box.align ? 24 : 0);
      for (const arrow of arrows) box.loss += overlap(box, arrow);
    }
    const best = candidates.sort((a, b) => a.loss - b.loss)[0];
    occupied.push(best);
    node.link.dataset.side = best.side;
    node.link.dataset.align = best.align || "center";
    node.frame.setAttribute("x", Math.min(best.x, x - r));
    node.frame.setAttribute("y", Math.min(best.y, y - r));
    node.frame.setAttribute("width", Math.max(best.x + w, x + r) - Math.min(best.x, x - r));
    node.frame.setAttribute("height", Math.max(best.y + h, y + r) - Math.min(best.y, y - r));
    return best.blocked > 1;
  }

  function layout(nodes, lines, width, height) {
    const root = nodes[0];
    const depth = Math.max(...nodes.map(node => node.hops));
    for (const node of nodes.slice().reverse()) {
      node.weight = node.children.reduce((sum, child) => sum + child.weight, 0) || 1;
      node.r = node.orb.offsetWidth / 2;
      node.w = node.label.offsetWidth;
      node.h = node.label.offsetHeight;
    }
    const axis = width >= height ? 0 : -Math.PI / 2;
    const offset = root.children.length === 4 ? Math.PI / 4 : 0;
    spread(root, axis + Math.PI * (1 - root.children[0].weight / root.weight) + offset, 2 * Math.PI);
    const rx = Math.min(560, width * 0.40);
    const ry = Math.min(400, height * 0.37);
    let scale = 1;
    for (const [index, node] of nodes.entries()) {
      node.dx = rx * Math.cos(node.angle) * node.hops / depth;
      node.dy = ry * Math.sin(node.angle) * node.hops / depth;
      for (const other of nodes.slice(0, index)) {
        const distance = Math.hypot(node.dx - other.dx, node.dy - other.dy);
        scale = Math.max(scale, (node.r + other.r + 16) / distance);
      }
    }
    // Keep dense sectors legible by expanding the internal drawing area when needed.
    for (let attempt = 0; attempt < 4; attempt++) {
      if (attempt) scale *= 1.15;
      if (!place(nodes, lines, width, height, scale)) break;
    }
    return { width: Math.ceil(width * scale), height: Math.ceil(height * scale) };
  }

  function place(nodes, lines, width, height, scale) {
    width *= scale;
    height *= scale;
    const bounds = { x: 4, y: 4, w: width - 8, h: height - 8 };
    const occupied = nodes.map(node => {
      node.x = width / 2 + node.dx * scale;
      node.y = height / 2 + node.dy * scale;
      const r = node.r + 5;
      return { x: node.x - r, y: node.y - r, w: 2 * r, h: 2 * r };
    });
    const arrows = [];
    for (const line of lines) {
      drawLine(line);
      const length = line.path.getTotalLength();
      for (let d = 0; d <= length; d += 8) {
        const point = line.path.getPointAtLength(d);
        arrows.push({ x: point.x - 4, y: point.y - 4, w: 8, h: 8 });
      }
    }
    let blocked = false;
    for (const node of nodes) {
      if (position(node, bounds, occupied, arrows)) blocked = true;
    }
    return blocked;
  }

  function setup(graph, map) {
    const viewport = map.querySelector(".graph-viewport");
    const canvas = map.querySelector(".graph-canvas");
    const nodes = [...graph.querySelectorAll("[data-vertex]")].map(vertex);
    const lines = connections(nodes, map.querySelector(".graph-legend"));
    canvas.append(...lines.map(line => line.group), ...nodes.map(node => node.frame));

    function select(active) {
      canvas.classList.toggle("has-path", active !== nodes[0]);
      for (const node of nodes) {
        node.link.classList.toggle("is-current", node === active);
        node.link.setAttribute("aria-current", String(node === active));
      }
      for (const line of lines) line.group.classList.toggle("is-path", active.routes.has(line));
      const pick = map.querySelector(".graph-pick");
      pick.replaceChildren();
      if (active === nodes[0]) {
        pick.append(graph.querySelector('a[href="#results"]').cloneNode(true));
      } else {
        const title = document.createElement("strong");
        title.textContent = active.row.dataset.caption;
        pick.append(title, active.row.querySelector("[data-focus]").cloneNode(true));
        for (const link of active.row.querySelectorAll(".graph-networks")) {
          pick.append(link.cloneNode(true));
        }
        const explain = active.row.querySelector("[data-explain]");
        if (explain) pick.append(explain.cloneNode(true));
        else {
          const link = graph.querySelector('a[href="#results"]').cloneNode(true);
          link.href = "#selected";
          pick.append(link);
        }
      }
    }
    select(nodes.find(node => node.row.id === "selected") || nodes[0]);

    let size;
    let zoom = 100;
    const [minus, plus, reset] = map.querySelectorAll(".graph-zoom button");
    function resize(percent, center = false) {
      const width = viewport.clientWidth, height = viewport.clientHeight;
      const midpoint = (extent, visible, scroll) => center || extent * zoom / 100 <= visible
        ? extent / 2 : (scroll + visible / 2) * 100 / zoom;
      const previousX = midpoint(size.width, width, viewport.scrollLeft);
      const previousY = midpoint(size.height, height, viewport.scrollTop);
      zoom = percent;
      canvas.setAttribute("width", size.width * zoom / 100);
      canvas.setAttribute("height", size.height * zoom / 100);
      viewport.scrollLeft = previousX * zoom / 100 - width / 2;
      viewport.scrollTop = previousY * zoom / 100 - height / 2;
      map.querySelector("output").value = zoom + " %";
      minus.disabled = zoom <= 50;
      plus.disabled = zoom >= 200;
    }
    minus.addEventListener("click", () => resize(zoom - 25));
    plus.addEventListener("click", () => resize(zoom + 25));
    reset.addEventListener("click", () => resize(100, true));

    map.hidden = false;
    observer = new ResizeObserver(() => {
      const width = viewport.offsetWidth, height = viewport.offsetHeight;
      if (!width || !height || discarded) return;
      // At 100% the entire diagram fits, including expanded label positions.
      const bounds = layout(nodes, lines, width, height);
      canvas.setAttribute("viewBox", `0 0 ${bounds.width} ${bounds.height}`);
      size = { width, height };
      resize(zoom, true);
    });
    observer.observe(viewport, { box: "border-box" });
    return row => select(nodes.find(node => node.row === row) || nodes[0]);
  }

  document.addEventListener("DOMContentLoaded", () => {
    const graph = document.querySelector(".graph");
    if (!graph) return;
    const map = graph.querySelector("#graph-map");
    const highlight = map && "ResizeObserver" in window ? setup(graph, map) : null;
    // The inspector can decline a change (e.g. unsaved edits). Follow accepted
    // selections only. Mode switches and refresh retain the opaque server key.
    selectionEvents = new AbortController();
    document.addEventListener("blockwart:inspecting", () => {
      const row = graph.querySelector(".graph-detail.is-inspected")?.closest("[data-choice]");
      for (const item of graph.querySelectorAll("[data-choice]")) {
        item.classList.toggle("is-current", item === row);
      }
      highlight?.(row);
      for (const link of document.querySelectorAll("[data-keep-choice], .graph-menu .language-switcher a")) {
        const url = new URL(link.href);
        if (row) url.searchParams.set("selected", row.dataset.choice);
        else url.searchParams.delete("selected");
        link.href = url.href;
      }
      // On save or automatic refresh return to this authorized selection.
      // Only a server-issued selection key is retained, never path data.
      const refreshLink = graph.querySelector(".graph-refresh");
      if (refreshLink) history.replaceState(history.state, "", refreshLink.href);
    }, { signal: selectionEvents.signal });
  });
})();
