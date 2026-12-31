(() => {
  const view = document.querySelector(".site-view");
  if (!view) return;
  const board = view.querySelector("[data-site-board]");
  const links = view.querySelector("[data-site-links]");
  const wire = board.querySelector("svg.site-wires");
  const route = view.querySelector("[data-site-route]");
  const cards = [...board.querySelectorAll("[data-asset-ref]")];
  const edges = [...links.querySelectorAll("[data-edge-kind]")].map(el => el.dataset);
  const routes = [...view.querySelectorAll("[data-route-row]")];
  let selected = view.querySelector(".selected[data-asset-ref]")?.dataset.assetRef;
  let frame;

  function redraw() {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(draw);
  }

  function draw() {
    wire.replaceChildren();
    if (board.hidden) return;
    const origin = board.getBoundingClientRect();
    const nodes = new Map();
    const current = route?.selectedOptions[0]?.dataset;
    const path = current?.source ? [current.source, current.via, current.destination] : [];
    for (const card of cards) {
      const ref = card.dataset.assetRef;
      const step = path.indexOf(ref);
      if (step === -1) delete card.dataset.step;
      else card.dataset.step = step + 1;
      card.classList.remove("neighbor");
      if (!card.getClientRects().length) continue;
      if (!nodes.has(ref)) nodes.set(ref, []);
      nodes.get(ref).push(card);
    }

    // Only the recorded route source and its gateway form a routing edge.
    // Repeated endpoint cards denote identity, not a tunnel between two LANs.
    function connect(a, b, style) {
      if (!a || !b || a === b) return;
      const from = a.getBoundingClientRect();
      const to = b.getBoundingClientRect();
      let x = from.left + from.width / 2 - origin.left;
      let y = from.top + from.height / 2 - origin.top;
      let u = to.left + to.width / 2 - origin.left;
      let v = to.top + to.height / 2 - origin.top;
      const sideways = Math.abs(u - x) > Math.abs(v - y);
      if (sideways) {
        const sign = Math.sign(u - x);
        x += sign * from.width / 2;
        u -= sign * to.width / 2;
      } else {
        const sign = Math.sign(v - y);
        y += sign * from.height / 2;
        v -= sign * to.height / 2;
      }
      const line = document.createElementNS("http://www.w3.org/2000/svg", "path");
      const mx = (x + u) / 2, my = (y + v) / 2;
      const arc = sideways ? [mx, y, mx, v] : [x, my, u, my];
      line.setAttribute("d", "M" + x + " " + y + " C" + arc.join(" ") + " " + u + " " + v);
      line.setAttribute("class", style);
      wire.append(line);
    }

    for (const {source, target, edgeKind} of edges) {
      const a = nodes.get(source) || [];
      const b = nodes.get(target) || [];
      const adjacent = source === selected || target === selected;
      const overlay = edgeKind === "member_of" && b[0]?.classList.contains("role-overlay");
      if (adjacent) {
        for (const peer of source === selected ? b : a) peer.classList.add("neighbor");
      }
      if (overlay) {
        // A member can occur under several overlays. Only join this
        // overlay's occurrence to local copies, never to another overlay.
        const branch = b[0].closest(".site-branch");
        const peer = a.find(card => branch?.contains(card));
        for (const twin of a) {
          if (!twin.closest(".cross")) connect(peer, twin, "overlay-wire");
        }
      } else if (["attached_to", "uplinks_to"].includes(edgeKind)) {
        connect(a[0], b[0], adjacent ? "active-wire" : "cable");
      }
    }
    if (path.length) connect(nodes.get(path[0])?.[0], nodes.get(path[1])?.[0], "route-wire");
  }

  function fold(button, expanded) {
    button.setAttribute("aria-expanded", String(expanded));
    document.getElementById(button.getAttribute("aria-controls")).hidden = !expanded;
    redraw();
  }
  for (const button of board.querySelectorAll("[data-fold-site]")) {
    button.addEventListener("click", () => fold(button, button.getAttribute("aria-expanded") !== "true"));
  }

  function refreshRoutes() {
    for (const row of routes) {
      row.hidden = !board.hidden && row.dataset.routeRow !== route.value;
      row.classList.toggle("highlight", row.dataset.routeRow === route.value);
    }
    redraw();
  }
  const modes = view.querySelectorAll("[data-site-view]");
  function show(mode) {
    board.hidden = mode !== "map";
    links.hidden = !board.hidden;
    for (const control of modes) {
      control.setAttribute("aria-pressed", String(control.dataset.siteView === mode));
    }
    refreshRoutes();
  }
  for (const button of modes) {
    button.addEventListener("click", () => show(button.dataset.siteView));
  }
  view.addEventListener("blockwart:restore-sites", ({detail}) => {
    const folded = new Set(Array.isArray(detail.folded) ? detail.folded : []);
    for (const button of board.querySelectorAll("[data-fold-site]")) {
      if (folded.has(button.dataset.foldSite)) fold(button, false);
    }
    if (route && detail.route) route.value = detail.route;
    show(detail.links ? "links" : "map");
  });
  route?.addEventListener("change", () => {
    const {source, via, destination} = route.selectedOptions[0].dataset;
    for (const card of cards) {
      if ([source, via, destination].includes(card.dataset.assetRef)) {
        fold(card.closest(".site-card").querySelector("[data-fold-site]"), true);
      }
    }
    refreshRoutes();
  });
  document.addEventListener("blockwart:inspecting", event => {
    selected = cards.find(card => window.BLOCKWART_EXPLORER_ASSETS[card.dataset.assetRef]?.id === event.detail.id)?.dataset.assetRef;
    redraw();
  });
  document.addEventListener("blockwart:dismiss", () => {
    selected = null;
    redraw();
  });
  const resize = new ResizeObserver(redraw);
  resize.observe(board);
  board.querySelectorAll(".site-card").forEach(card => resize.observe(card));
  redraw();
})();
