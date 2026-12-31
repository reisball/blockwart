(() => {
  const assets = window.BLOCKWART_EXPLORER_ASSETS || {};
  const copy = window.BLOCKWART_UI_COPY || {};
  const uiSchemas = window.BLOCKWART_UI_SCHEMAS || {};
  const explorerContext = window.BLOCKWART_EXPLORER_CONTEXT || {};
  const detailQuery = window.BLOCKWART_DETAIL_QUERY || "";
  // Workspace lists expose just the rows already in the document. Their
  // inspector content comes from the same authorized endpoint as inventory.
  const collection = document.querySelector("[data-workspace-list]");
  if (collection) {
    collection.querySelectorAll(".quick-preview").forEach(button => { button.hidden = false; });
    explorerContext.view = collection.dataset.workspaceList;
    explorerContext.kind = collection.dataset.kind;
    explorerContext.query = document.querySelector(".top-search input[type=search]").value;
    for (const row of collection.querySelectorAll("tr[data-asset-ref]")) {
      const ref = row.dataset.assetRef;
      const link = row.querySelector(".workspace-link");
      assets[ref] = {
        ref, id: ref.slice(ref.indexOf(":") + 1), kind: explorerContext.kind,
        label: link.textContent.trim(), visibility: row.dataset.visibility,
        workspace_url: link.getAttribute("href"),
      };
    }
  }
  const selectableNodes = Array.from(document.querySelectorAll("[data-asset-ref]"));
  const stateStoragePrefix = "blockwart-explorer-state:";
  // Graph shares the explorer's opaque per-tab return token, but not its
  // catalog data, creation forms or selection handlers.
  if (document.body.classList.contains("graph-page")) {
    const graph = document.querySelector(".graph");
    if (graph) setupGraphReturn(graph);
    return;
  }
  let selectedAssetRef = "";
  let selectedEndpoint = "";
  let restoringSelection = false;

  const catalog = document.querySelector(".asset-table");
  const isCompact = matchMedia("(max-width: 900px)");
  const sectionLinks = document.querySelector("[data-section-links]");
  if (sectionLinks) {
    for (const heading of document.querySelectorAll(".integrated-detail h2[id]")) {
      const link = document.createElement("a");
      link.textContent = heading.textContent;
      link.href = "#" + heading.id;
      sectionLinks.append(link);
    }
  }

  // Reveal the name, not the midpoint of the horizontally scrollable row.
  // Don't call scrollIntoView on the default selection: it would make the
  // next Tab start at that row rather than the skip link.
  function revealRow(row) {
    if (!catalog || !row || row.hidden) return;
    const table = catalog.parentElement;
    const name = row.querySelector(".asset-name");
    if (!name) return;
    table.scrollLeft = 0;
    const box = name.getBoundingClientRect();
    if (isCompact.matches) {
      const bottom = document.querySelector("[data-inspector]:not([inert])")?.getBoundingClientRect().top || innerHeight;
      if (box.bottom > bottom - 24) window.scrollBy({top: box.bottom - bottom + 24, behavior: "instant"});
      else if (box.top < 12) window.scrollBy({top: box.top - 12, behavior: "instant"});
    } else {
      const bounds = table.getBoundingClientRect();
      if (box.bottom > bounds.bottom) table.scrollTop += box.bottom - bounds.bottom + 16;
      else if (box.top < bounds.top + 40) table.scrollTop += box.top - bounds.top - 56;
    }
  }
  catalog?.addEventListener("focusin", event => {
    if (event.target.matches("tr[data-asset-ref], .row-detail")) revealRow(event.target.closest("tr"));
  });

  function markSelected(ref) {
    selectedAssetRef = ref;
    if (!ref) selectedEndpoint = "";
    for (const el of selectableNodes) {
      el.classList.toggle("selected", el.dataset.assetRef === ref &&
        (!el.dataset.endpointId || el.dataset.endpointId === selectedEndpoint));
    }
  }

  function selectAsset(ref, node = null) {
    const asset = assets[ref];
    if (!asset || !document.querySelector("[data-inspect-body]")) return;
    const url = "/objects/" + encodeURIComponent(asset.id) + "?" + detailQuery;
    document.dispatchEvent(new CustomEvent("blockwart:select", {detail: {asset, url, node}}));
  }

  document.addEventListener("blockwart:inspecting", event => {
    const match = Object.values(assets).find(asset => asset.id === event.detail.id);
    const trigger = event.detail.trigger?.closest("tr[data-endpoint-id]");
    if (trigger && trigger.dataset.assetRef === match?.ref) selectedEndpoint = trigger.dataset.endpointId;
    else if (selectedAssetRef !== match?.ref) selectedEndpoint = "";
    markSelected(match?.ref || "");
    if (match && catalog && !restoringSelection) {
      const row = trigger || selectableNodes.find(node => node.dataset.assetRef === match.ref && node === document.activeElement)
        || selectableNodes.find(node => node.dataset.assetRef === match.ref && !node.hidden)
        || selectableNodes.find(node => node.dataset.assetRef === match.ref);
      // A connection can select a descendant below the last tree preset.
      if (row?.dataset.treeDepth) {
        maximumTreeDepth = Math.max(maximumTreeDepth, Number(row.dataset.treeDepth));
      }
      for (let parent = row?.dataset.treeParent; parent; parent = treeNodes.get(parent)?.dataset.treeParent) {
        treeExpanded.set(parent, true);
      }
      applyTreeState();
      revealRow(row);
    }
  });
  document.addEventListener("blockwart:dismiss", () => {
    markSelected("");
    const url = new URL(location.href);
    url.searchParams.delete("selected");
    history.replaceState(history.state, "", url);
    captureExplorerState(document.querySelector("[data-inspect-close]"));
  });
  document.addEventListener("blockwart:saved", () => {
    captureExplorerState(document.querySelector("[data-inspector-details]"));
  });

  for (const node of selectableNodes) {
    node.addEventListener("click", (event) => {
      const interactiveTarget = event.target.closest("a, button");
      if (interactiveTarget && interactiveTarget !== node) {
        // Use the row's authorized destination (including workspace filters)
        // for its preview control as well as for Space/Enter on the row.
        if (interactiveTarget.matches(".quick-preview") && ordinaryClick(event)) {
          event.preventDefault();
          selectAsset(node.dataset.assetRef, interactiveTarget);
        }
        return;
      }
      selectAsset(node.dataset.assetRef, node);
    });
    if (node.tagName !== "BUTTON") {
      node.addEventListener("keydown", (event) => {
        if (event.target !== node || (event.key !== "Enter" && event.key !== " ")) {
          return;
        }
        event.preventDefault();
        selectAsset(node.dataset.assetRef, node);
      });
    }
  }

  const treeNodes = new Map(
    Array.from(document.querySelectorAll("[data-tree-node]")).map((node) => [
      node.dataset.treeNode,
      node,
    ]),
  );
  const treeExpanded = new Map(
    Array.from(treeNodes.keys()).map((treeNode) => [treeNode, false]),
  );
  const treeToggles = Array.from(document.querySelectorAll("[data-tree-toggle]"));
  const treeLevelButtons = Array.from(document.querySelectorAll("[data-tree-level]"));
  const treeLimit = catalog?.hasAttribute("data-sites") ? 3 : 2;
  let maximumTreeDepth = 0;
  let sortColumn = -1;
  let ascending = true;
  const statusFilter = document.querySelector("[data-status-select]");
  const healthLinks = document.querySelectorAll("[data-filter-health]");
  const result = document.querySelector("[data-results]");
  const rows = [...(catalog?.tBodies[0].rows || [])];
  const groups = new Map();
  for (const row of rows) {
    const key = row.dataset.treeParent || "";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }

  // Sort siblings, not the flattened DOM: a service always follows its parent.
  const collator = new Intl.Collator(document.documentElement.lang, {numeric: true});
  const headings = [...(catalog?.tHead.rows[0].cells || [])];
  // Only the project/runbook lists have a trailing preview column.
  if (catalog?.hasAttribute("data-knowledge")) headings.pop();
  function sortRows(index, forward) {
    if (!headings[index]) return;
    sortColumn = index;
    ascending = forward;
    headings.forEach(h => h.removeAttribute("aria-sort"));
    headings[index].setAttribute("aria-sort", forward ? "ascending" : "descending");
    function value(row) {
      if (!index) return assets[row.dataset.assetRef]?.label || row.dataset.treeLabel || "";
      const cell = row.cells[index];
      return cell?.dataset.sortValue ?? cell?.textContent.trim() ?? "";
    }
    const ordered = document.createDocumentFragment();
    function visit(parent) {
      const siblings = [...(groups.get(parent) || [])];
      siblings.sort((a, b) => collator.compare(value(a), value(b)) * (forward ? 1 : -1));
      for (const row of siblings) {
        ordered.append(row);
        if (row.dataset.treeNode) visit(row.dataset.treeNode);
      }
    }
    visit("");
    catalog.tBodies[0].append(ordered);
  }
  headings.forEach((heading, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = heading.textContent;
    button.addEventListener("click", () => sortRows(index, index !== sortColumn || !ascending));
    heading.replaceChildren(button);
  });
  for (const menu of document.querySelectorAll(".filter-menu")) {
    const dismiss = () => {
      menu.open = false;
      menu.querySelector("summary").focus();
    };
    menu.addEventListener("keydown", event => {
      if (event.key === "Escape" && menu.open) {
        event.stopPropagation();
        dismiss();
      }
    });
    document.addEventListener("click", event => {
      if (menu.open && !menu.contains(event.target)) menu.open = false;
    });
    menu.addEventListener("click", event => {
      if (event.target.closest("[data-filter-health]")) dismiss();
    });
    menu.addEventListener("focusout", event => {
      if (event.relatedTarget && !menu.contains(event.relatedTarget)) menu.open = false;
    });
  }

  function filterStatus(value) {
    if (!statusFilter) return;
    statusFilter.value = value;
    for (const button of healthLinks) {
      button.setAttribute("aria-pressed", String(button.dataset.filterHealth === value));
    }
    applyTreeState();
  }
  statusFilter?.addEventListener("change", () => filterStatus(statusFilter.value));
  for (const button of healthLinks) {
    button.addEventListener("click", () => {
      if (!statusFilter) return;
      filterStatus(button.getAttribute("aria-pressed") === "true" ? "" : button.dataset.filterHealth);
    });
  }

  function treeNodeIsExpanded(treeNode) {
    return treeExpanded.get(treeNode) === true;
  }

  function treeRowIsVisible(row) {
    if (Number(row.dataset.treeDepth) > maximumTreeDepth) {
      return false;
    }
    let parent = row.dataset.treeParent;
    while (parent) {
      if (!treeNodeIsExpanded(parent)) {
        return false;
      }
      parent = treeNodes.get(parent)?.dataset.treeParent;
    }
    return true;
  }

  function updateTreeToggle(toggle) {
    const treeNode = toggle.dataset.treeTarget;
    const node = treeNodes.get(treeNode);
    const expanded = treeNodeIsExpanded(treeNode);
    const label = node?.dataset.treeLabel || "";
    toggle.setAttribute("aria-expanded", String(expanded));
    toggle.setAttribute(
      "aria-label",
      ((expanded ? copy.tree?.collapse : copy.tree?.expand) || "{label}")
        .replace("{label}", label),
    );
  }

  function applyTreeState() {
    const health = statusFilter?.value;
    const matches = health
      ? rows.filter(row => {
          // Only visible assets have a lifecycle. Workflow status is not health.
          const asset = assets[row.dataset.assetRef];
          return asset?.lifecycle && asset.health === health;
        })
      : rows.filter(row => row.dataset.assetRef);
    if (health) {
      const direct = new Set(matches);
      const shown = new Set(direct);
      for (const row of matches) {
        let parent = treeNodes.get(row.dataset.treeParent);
        while (parent && !shown.has(parent)) {
          shown.add(parent);
          parent = treeNodes.get(parent.dataset.treeParent);
        }
      }
      for (const row of rows) {
        row.hidden = !shown.has(row);
        row.classList.toggle("filter-context", !direct.has(row));
      }
    } else {
      for (const row of rows) {
        row.hidden = row.hasAttribute("data-tree-row") && !treeRowIsVisible(row);
        row.classList.remove("filter-context");
      }
    }
    if (result) {
      const distinct = new Set(matches.map(row => row.dataset.assetRef));
      const count = matches.some(row => row.dataset.endpointId) ? matches.length : distinct.size;
      result.textContent = result.dataset.pattern.replace("{count}", count);
    }
    for (const control of [...treeToggles, ...treeLevelButtons]) control.disabled = !!health;
    for (const toggle of treeToggles) {
      updateTreeToggle(toggle);
    }
    for (const button of treeLevelButtons) {
      button.classList.toggle(
        "active",
        Number(button.dataset.treeLevel) === maximumTreeDepth,
      );
    }
  }

  function setTreeLevel(level) {
    maximumTreeDepth = level;
    for (const [treeNode, node] of treeNodes) {
      treeExpanded.set(treeNode, Number(node.dataset.treeDepth) < level);
    }
    applyTreeState();
  }

  for (const toggle of treeToggles) {
    toggle.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      const treeNode = toggle.dataset.treeTarget;
      maximumTreeDepth = treeLimit;
      treeExpanded.set(treeNode, !treeNodeIsExpanded(treeNode));
      applyTreeState();
    });
  }
  for (const button of treeLevelButtons) {
    button.addEventListener("click", () => setTreeLevel(Number(button.dataset.treeLevel)));
  }
  if (treeNodes.size) {
    setTreeLevel(treeLimit);
  }

  function readStoredState(token) {
    if (!token || !/^[A-Za-z0-9_-]{12,64}$/.test(token)) {
      return null;
    }
    try {
      const parsed = JSON.parse(sessionStorage.getItem(`${stateStoragePrefix}${token}`) || "null");
      return parsed && typeof parsed === "object" ? parsed : null;
    } catch {
      return null;
    }
  }

  function stateToken() {
    if (typeof crypto.randomUUID === "function") {
      return crypto.randomUUID().replaceAll("-", "");
    }
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
  }

  const navigationLinks = Array.from(document.querySelectorAll(".explorer-topbar a, .inventory-views a"));

  function captureExplorerState(trigger) {
    const triggerAsset = trigger.closest("[data-asset-ref]")?.dataset.assetRef
      || selectedAssetRef
      || "";
    const table = catalog?.parentElement;
    const mainScroll = document.querySelector("[data-main-scroll]");
    const state = {
      version: 1,
      view: explorerContext.view || "catalog",
      query: explorerContext.query || "",
      kind: explorerContext.kind || "",
      selectedRef: triggerAsset, selectedEndpoint,
      status: statusFilter?.value, sortColumn, ascending,
      tableTop: table?.scrollTop, tableLeft: table?.scrollLeft,
      navigationIndex: navigationLinks.indexOf(trigger),
      scrollTop: Number(mainScroll?.scrollTop || 0),
      scrollLeft: Number(mainScroll?.scrollLeft || 0),
      topologyScale: document.getElementById("topology-scene")?.dataset.scale,
      windowScrollY: Number(window.scrollY || 0),
      maximumTreeDepth,
      expandedTreeNodes: Array.from(treeExpanded)
        .filter(([, expanded]) => expanded)
        .map(([treeNode]) => treeNode),
      triggerKind: trigger.matches(".workspace-link") ? "workspace-link"
        : trigger.classList.contains("row-detail") ? "row-detail" : "inspector",
    };
    const folds = document.querySelectorAll("[data-placement-fold]");
    if (folds.length) {
      state.openPlacement = Array.from(folds).filter(fold => fold.open)
        .map(fold => fold.dataset.placementFold);
    }
    if (mainScroll?.matches(".site-view")) {
      state.sites = {
        folded: Array.from(mainScroll.querySelectorAll('[data-fold-site][aria-expanded="false"]'),
          button => button.dataset.foldSite),
        links: mainScroll.querySelector("[data-site-board]").hidden,
        route: mainScroll.querySelector("[data-site-route]")?.value,
      };
    }
    return storeState(state);
  }

  function storeState(state) {
    const token = stateToken();
    try {
      sessionStorage.setItem(`${stateStoragePrefix}${token}`, JSON.stringify(state));
      history.replaceState(
        {...(history.state || {}), blockwartExplorerState: token},
        "",
        location.href,
      );
    } catch {
      return "";
    }
    return token;
  }

  function restoredStateToken() {
    const url = new URL(location.href);
    return url.searchParams.get("restore")
      || history.state?.blockwartExplorerState
      || "";
  }

  function markRestored(token) {
    const url = new URL(location.href);
    url.searchParams.delete("restore");
    history.replaceState({...history.state, blockwartExplorerState: token}, "", url);
  }

  function setupGraphReturn(graph) {
    // Use the canonical refresh parameters (including the opaque selection
    // and instance anchor). Never cache paths, objects or editable fields.
    const refresh = graph.querySelector(".graph-refresh");
    // Discard the listener with the results when the graph is hidden.
    graph.parentElement.addEventListener("click", event => {
      const trigger = event.target.closest("[data-detail-trigger]");
      if (!trigger?.hasAttribute("href") || !ordinaryClick(event)) return;
      const viewport = graph.querySelector(".graph-viewport");
      openDetail(event, trigger, storeState({
        version: 1, view: "graph", query: refresh.search,
        scrollTop: graph.scrollTop, scrollLeft: graph.scrollLeft,
        zoom: parseInt(graph.querySelector(".graph-zoom output")?.value, 10),
        mapLeft: viewport?.scrollLeft, mapTop: viewport?.scrollTop,
      }));
    });

    const token = restoredStateToken();
    const state = readStoredState(token);
    if (state?.version !== 1 || state.view !== "graph" || state.query !== refresh.search) return;
    markRestored(token);
    document.addEventListener("DOMContentLoaded", () => {
      if (!graph.isConnected) return;
      const main = document.querySelector("[data-default-inspect]");
      if (main && !document.body.classList.contains("has-selection")) {
        document.dispatchEvent(new CustomEvent("blockwart:select", {
          detail: {url: main.dataset.defaultInspect, node: main},
        }));
      }
      graph.dispatchEvent(new CustomEvent("blockwart:restore-graph", {detail: state}));
      requestAnimationFrame(() => {
        graph.scrollTop = state.scrollTop;
        graph.scrollLeft = state.scrollLeft;
        document.querySelector("[data-inspector-details]")?.focus({preventScroll: true});
      });
    }, {once: true});
  }

  function setGraphReturn() {
    const detail = document.querySelector("[data-integrated-detail]");
    const token = detail?.dataset.returnState;
    const state = readStoredState(token);
    if (state?.version !== 1 || state.view !== "graph" || typeof state.query !== "string") return;
    // The destination is fixed, never a URL from storage or the request.
    const url = new URL("/objects/graph/explore", location.origin);
    url.search = state.query;
    if (!url.searchParams.get("start_ref") || !url.searchParams.get("anchor")) return;
    url.searchParams.set("restore", token);
    const back = document.querySelector("[data-detail-back]");
    detail.dataset.returnView = "graph";
    back.href = url.href;
    back.textContent = back.dataset.graphLabel;
  }

  function restoreExplorerState() {
    const token = restoredStateToken();
    const state = readStoredState(token);
    if (
      !state
      || state.version !== 1
      || state.view !== explorerContext.view
      || state.query !== explorerContext.query
      || state.kind !== explorerContext.kind
    ) {
      return false;
    }
    if (treeNodes.size) {
      const restoredDepth = Number(state.maximumTreeDepth);
      // A linked selection can have revealed rows below the last preset.
      const deepest = rows.reduce((depth, row) =>
        Math.max(depth, Number(row.dataset.treeDepth || 0)), treeLimit);
      maximumTreeDepth = Number.isInteger(restoredDepth)
        ? Math.max(0, Math.min(deepest, restoredDepth))
        : 0;
      const expandedNodes = new Set(
        Array.isArray(state.expandedTreeNodes) ? state.expandedTreeNodes : [],
      );
      for (const treeNode of treeNodes.keys()) {
        treeExpanded.set(treeNode, expandedNodes.has(treeNode));
      }
      applyTreeState();
    }
    if (Array.isArray(state.openPlacement)) {
      const expanded = new Set(state.openPlacement);
      for (const fold of document.querySelectorAll("[data-placement-fold]")) {
        fold.open = expanded.has(fold.dataset.placementFold);
      }
    }
    if (Number.isInteger(state.sortColumn)) sortRows(state.sortColumn, !!state.ascending);
    if (state.status) filterStatus(state.status);
    if (typeof state.selectedRef === "string" && assets[state.selectedRef]) {
      // Selecting a hidden child must not re-open a branch the user folded.
      restoringSelection = true;
      const endpoint = state.selectedEndpoint && selectableNodes.find(node =>
        node.dataset.assetRef === state.selectedRef && node.dataset.endpointId === state.selectedEndpoint);
      selectAsset(state.selectedRef, endpoint || null);
      restoringSelection = false;
    } else {
      markSelected("");
    }
    markRestored(token);
    const scene = document.getElementById("topology-scene");
    if (scene && state.topologyScale) scene.dataset.scale = state.topologyScale;
    if (state.sites) {
      document.addEventListener("DOMContentLoaded", () => {
        document.querySelector(".site-view")?.dispatchEvent(
          new CustomEvent("blockwart:restore-sites", {detail: state.sites}),
        );
      }, {once: true});
    }
    requestAnimationFrame(() => {
      const mainScroll = document.querySelector("[data-main-scroll]");
      if (mainScroll && Number.isFinite(Number(state.scrollTop))) {
        mainScroll.scrollTop = Math.max(0, Number(state.scrollTop));
        mainScroll.scrollLeft = state.scrollLeft || 0;
      }
      if (catalog) {
        catalog.parentElement.scrollTop = state.tableTop || 0;
        catalog.parentElement.scrollLeft = state.tableLeft || 0;
      }
      if (Number.isFinite(Number(state.windowScrollY))) {
        window.scrollTo({top: Math.max(0, Number(state.windowScrollY)), behavior: "instant"});
      }
      const selectedSelector = state.selectedRef
        ? `[data-asset-ref="${CSS.escape(state.selectedRef)}"]`
        : "";
      const rowAction = state.triggerKind === "workspace-link" || state.triggerKind === "row-detail";
      const focusTarget = navigationLinks[state.navigationIndex] ||
        (rowAction && selectedSelector
          ? document.querySelector(selectedSelector + " ." + state.triggerKind)
          : document.querySelector("[data-inspector-details]"));
      focusTarget?.focus({preventScroll: true});
      // Keep the trigger visible even when the inspector moved below the table.
      if (focusTarget?.matches(".row-detail, .workspace-link")) revealRow(focusTarget.closest("tr"));
      else if (focusTarget && !focusTarget.closest("[inert]")) {
        focusTarget.scrollIntoView({block: "nearest", inline: "nearest", behavior: "instant"});
      }
    });
    return true;
  }

  function focusDetailHeading(event) {
    // Let Chrome and other browsers restore scroll and the user's last
    // focused control on history traversal, rather than jumping to the title.
    const navigation = performance.getEntriesByType("navigation")[0];
    if (event?.persisted || navigation?.type === "back_forward" || navigation?.type === "reload") {
      return;
    }
    requestAnimationFrame(() => {
      const impact = location.hash === "#impact-analysis";
      const heading = document.querySelector(impact ? "#impact-title"
        : location.hash === "#endpoints-title" ? "#endpoints-title" : "[data-detail-heading]");
      heading?.focus({preventScroll: Boolean(location.hash) && !impact});
    });
  }

  const impactBack = document.querySelector("[data-impact-back]");
  if (impactBack && history.length > 1 && document.referrer) {
    const previous = new URL(document.referrer);
    if (previous.origin === location.origin && previous.pathname !== location.pathname
        && previous.pathname.startsWith("/objects/") && previous.searchParams.has("analysis")) {
      impactBack.hidden = false;
      impactBack.addEventListener("click", () => history.back());
    }
  }

  const isDetailPage = document.documentElement.dataset.page === "detail";
  const restored = !isDetailPage && restoreExplorerState();
  // Initial loads restore once above. On a persisted pageshow the inspector
  // reloads the document to recheck access before showing any object data.
  if (isDetailPage) window.addEventListener("pageshow", focusDetailHeading);
  if (!restored) {
    const contextSelected = explorerContext.selectedRef
      && assets[explorerContext.selectedRef]
      ? explorerContext.selectedRef
      : "";
    const initiallySelected = selectableNodes.find((node) => (
      !node.closest("[hidden]") && node.classList.contains("selected") && assets[node.dataset.assetRef]
    )) || selectableNodes.find((node) => !node.closest("[hidden]") && assets[node.dataset.assetRef]);
    const requested = new URL(location.href).searchParams.get("selected");
    const chosen = Object.values(assets).find(asset => asset.id === requested || asset.ref === requested);
    if (isDetailPage) {
      const graph = document.querySelector('[data-lens="graph"]');
      const asset = assets[contextSelected];
      if (asset && asset.visibility === "detail" && graph) {
        graph.href = "/objects/graph/explore?start_ref=" + encodeURIComponent(asset.ref);
        graph.removeAttribute("aria-disabled");
      }
    } else if (chosen) {
      selectAsset(chosen.ref);
    } else if (requested) {
      markSelected("");
    } else if (!catalog && !isCompact.matches) {
      selectAsset(explorerContext.query ? contextSelected : initiallySelected?.dataset.assetRef || contextSelected);
    } else {
      markSelected("");
    }
  }

  function ordinaryClick(event) {
    return !event.defaultPrevented && event.button === 0 && !event.metaKey &&
      !event.ctrlKey && !event.shiftKey && !event.altKey;
  }

  function openDetail(event, trigger, token) {
    // The source history entry already holds the return state for workspace links.
    const target = new URL(trigger.href, location.href);
    if (!token || target.origin !== location.origin || !/^\/objects\/[^/]+$/.test(target.pathname)) return;
    event.preventDefault();
    target.searchParams.set("return_state", token);
    location.assign(target.href);
  }

  if (!isDetailPage) {
    // Inspector sections can be replaced asynchronously.
    document.addEventListener("click", event => {
      const trigger = event.target.closest("[data-detail-trigger]");
      if (trigger?.hasAttribute("href") && ordinaryClick(event)) {
        openDetail(event, trigger, captureExplorerState(trigger));
      }
    });
    for (const trigger of navigationLinks) {
      trigger.addEventListener("click", (event) => {
        if (!ordinaryClick(event) || trigger.lang === document.documentElement.lang) return;
        const token = captureExplorerState(trigger);
        if (!token) {
          return;
        }
        const target = new URL(trigger.href, location.href);
        if (target.origin !== location.origin) {
          return;
        }
        // Workspace area links reset filters. A token for the previous query
        // would mask any newer selection made on that unfiltered list.
        if (trigger.matches(".language-switcher a") ||
            (!collection && trigger.matches(".mode-nav a.active, .inventory-views a.active"))) {
          target.searchParams.set("restore", token);
          trigger.href = target.href;
        }
      });
    }
  } else {
    setGraphReturn();
    focusDetailHeading();
  }

  const searchInput = document.querySelector('.top-search input[type="search"]');
  document.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      searchInput?.focus();
    }
  });

  // Keep the open, server-rendered form for non-scripted clients and
  // validation failures. Native modals keep focus within the form.
  for (const modal of document.querySelectorAll("dialog.modal-overlay[open]")) {
    if (!modal.showModal) continue;
    modal.close();
    let changed = !!modal.querySelector("[role=alert]");
    modal.addEventListener("input", () => { changed = true; });
    modal.addEventListener("click", event => {
      if (changed && ordinaryClick(event) && event.target.closest("[data-create-exit], .modal-backdrop") &&
          !confirm(copy.discard)) event.preventDefault();
    });
    // A native cancel can be non-cancelable after a rejected POST or a
    // previous Escape. Handle the key before that close request so choosing
    // to stay keeps the same modal, focus and fields. Reuse the exit link
    // for the discard question and the return to the originating list.
    const requestExit = event => {
      event.preventDefault();
      modal.querySelector("[data-create-exit]").click();
    };
    modal.addEventListener("keydown", event => {
      if (event.key === "Escape" && !event.defaultPrevented && !event.isComposing) requestExit(event);
    });
    modal.addEventListener("cancel", requestExit);
    modal.showModal();
  }
  const addObject = document.querySelector("[data-add-object]");
  if (addObject) addObject.hidden = false;
  const addDialog = document.querySelector("[data-add-dialog]");
  if (addObject && !addDialog && location.hash === "#add-object") {
    // Restore the opener after closing, without changing the saved catalog URL.
    addObject.focus();
    history.replaceState(history.state, "", location.pathname + location.search);
  }
  const createKindSelect = document.querySelector("[data-kind-select]");
  const platformField = document.querySelector("[data-platform-field]");
  const primaryNameLabel = document.querySelector("[data-primary-name-label]");
  const relationshipLabel = document.querySelector("[data-relationship-label]");
  const relationTargetSelect = document.querySelector("[data-relation-target-select]");
  const relationTypeInput = document.querySelector("[data-relation-type-input]");
  const orderedFields = document.querySelector("[data-create-root-form], [data-ordered-fields]");
  const createFields = Array.from(document.querySelectorAll("[data-create-field]"));
  const createGuide = document.querySelector("[data-create-guide]");
  const createParentSummary = document.querySelector("[data-create-parent-summary]");

  function optionChildKinds(option) {
    return (option.dataset.childKinds || "").split(" ").filter(Boolean);
  }

  function updateCreateGuide(guide) {
    if (!createGuide || !guide) {
      return;
    }
    const texts = {
      "[data-create-guide-purpose]": guide.purpose,
      "[data-create-guide-relation]": guide.relation_label,
      "[data-create-guide-placement]": guide.placement,
      "[data-create-guide-later-summary]": guide.deferred_summary,
      "[data-create-guide-later-hint]": guide.deferred_hint,
      "[data-create-guide-panels]": guide.panels,
    };
    for (const [selector, text] of Object.entries(texts)) {
      const target = createGuide.querySelector(selector);
      if (target) {
        target.textContent = text || "";
      }
    }
    const note = createGuide.querySelector("[data-create-guide-note]");
    if (note) {
      note.textContent = guide.parent_note || "";
      note.hidden = !guide.parent_note;
    }
    const deferredList = createGuide.querySelector("[data-create-guide-later-list]");
    if (deferredList) {
      deferredList.replaceChildren(...(guide.deferred_labels || []).map((label) => {
        const item = document.createElement("li");
        item.textContent = label;
        return item;
      }));
    }
  }

  function updateCreateParentSummary(relationType) {
    if (!createParentSummary) {
      return;
    }
    const selected = relationTargetSelect?.selectedOptions[0];
    const template = copy.createParent || {};
    if (!selected || selected.disabled) {
      createParentSummary.textContent = template.none || "";
      return;
    }
    const parent = `${selected.dataset.parentLabel || selected.textContent.trim()} · ${selected.value}`;
    createParentSummary.textContent = (template[relationType] || "{parent}")
      .replace("{parent}", parent);
  }

  function setFieldEnabled(field, enabled) {
    field.hidden = !enabled;
    if (field.tagName === "FIELDSET") field.disabled = !enabled;
    for (const input of field.querySelectorAll("input, select, textarea")) {
      input.disabled = !enabled;
    }
  }

  function reorderCreateControls(schema) {
    const anchor = orderedFields?.querySelector("[data-create-field-order-anchor]");
    const reorderCreateFields = window.BlockwartCreateFieldOrder?.reorderCreateFields;
    if (!anchor || !reorderCreateFields) {
      return;
    }
    const fieldsByKey = new Map(
      createFields.filter(field => orderedFields.contains(field))
        .map(field => [field.dataset.createField, field]),
    );
    reorderCreateFields(orderedFields, anchor, fieldsByKey, schema.create_field_definitions);
  }

  function updateCreateFields() {
    if (!createKindSelect) {
      return;
    }
    const selectedKind = createKindSelect.value || addDialog?.dataset.draftKind;
    const equipment = addDialog?.querySelector("[data-equipment-fields]");
    if (equipment) setFieldEnabled(equipment, ["host", "device"].includes(selectedKind));
    const schema = uiSchemas[selectedKind] || {};
    const guide = schema.create_guide || null;
    const relationType = guide?.relation_type || "hosts";
    const attaches = relationType === "attached_to";
    const allowedFields = new Set(schema.create_fields || []);
    const fieldDefinitions = new Map(
      (schema.create_field_definitions || []).map((field) => [field.key, field]),
    );
    reorderCreateControls(schema);
    if (primaryNameLabel && schema.primary_name_label) {
      primaryNameLabel.textContent = schema.primary_name_label;
    }
    for (const field of createFields) {
      const key = field.getAttribute("data-create-field");
      setFieldEnabled(field, !key || allowedFields.has(key));
      const definition = key ? fieldDefinitions.get(key) : null;
      const label = key
        ? field.querySelector(`[data-field-label="${CSS.escape(key)}"]`)
        : null;
      const input = key
        ? field.querySelector(`[data-field-input="${CSS.escape(key)}"]`)
        : null;
      // A canonical path shared by several kinds has exactly one control, so
      // its help text has to follow the selected kind instead of staying on
      // whichever kind rendered the page.
      const help = key
        ? field.querySelector(`[data-field-help="${CSS.escape(key)}"]`)
        : null;
      if (label && definition?.label) {
        label.textContent = definition.label;
      }
      if (input && definition) {
        input.placeholder = definition.placeholder || "";
        input.required = Boolean(definition.required);
      }
      if (help && definition) {
        help.textContent = definition.placeholder || "";
      }
    }
    const category = document.querySelector("[data-network-category]");
    if (category) setFieldEnabled(category, createKindSelect.value === "network");
    if (platformField) {
      platformField.hidden = !allowedFields.has("platform");
    }
    if (relationshipLabel) {
      relationshipLabel.textContent = attaches
        ? (copy.attachmentParent || relationshipLabel.textContent)
        : (copy.placementParent || relationshipLabel.textContent);
    }
    if (relationTypeInput) {
      relationTypeInput.value = relationType;
    }
    if (relationTargetSelect) {
      for (const option of relationTargetSelect.options) {
        option.disabled = !optionChildKinds(option).includes(selectedKind);
      }
      if (relationTargetSelect.selectedOptions[0]?.disabled) {
        const firstEnabled = Array.from(relationTargetSelect.options).find(
          (option) => !option.disabled,
        );
        if (firstEnabled) {
          relationTargetSelect.value = firstEnabled.value;
        }
      }
    }
    updateCreateGuide(guide);
    updateCreateParentSummary(relationType);
  }

  createKindSelect?.addEventListener("change", updateCreateFields);
  relationTargetSelect?.addEventListener("change", () => {
    const schema = uiSchemas[createKindSelect?.value] || {};
    updateCreateParentSummary(schema.create_guide?.relation_type || "hosts");
  });
  updateCreateFields();

  if (addDialog) {
    const form = addDialog.querySelector("form");
    const placement = form.elements.relation_target_ref;
    const [prompt, ...candidates] = Array.from(placement.options);
    const name = form.elements.primary_name;
    const id = form.elements.object_id;
    // A suggested ID follows the name only until edited. Posted IDs always win.
    let manual = Boolean(id.value);
    id.addEventListener("input", () => { manual = Boolean(id.value); });
    name.addEventListener("input", () => {
      if (manual) return;
      const slug = name.value.normalize("NFKD").toLowerCase()
        .replace(/ß/g, "ss").replace(/\p{M}/gu, "").replace(/[^a-z0-9]+/g, "-")
        .slice(0, id.maxLength).replace(/^-|-$/g, "");
      id.value = slug || (name.value.trim() ? createKindSelect.value : "");
    });

    function previewPlacement() {
      const root = placement.value === "root";
      const instance = placement.selectedOptions[0]?.dataset.parentInstanceId || "";
      form.elements.parent_instance_id.value = instance;
      const mode = root ? "root" : instance && relationTypeInput.value;
      const action = new URL(form.action);
      action.pathname = root ? "/roots" : "/objects";
      form.action = action.href;
      form.querySelector('[type="submit"]').disabled = !mode || !createKindSelect.value;
      for (const hint of form.querySelectorAll("[data-owner]")) {
        hint.hidden = hint.dataset.owner !== mode;
      }
      createGuide.querySelector(".create-guide-placement").hidden = !mode || root;
      const note = createGuide.querySelector("[data-create-guide-note]");
      note.hidden = !mode || root || !note.textContent.trim();
    }

    function chooseKind(initial) {
      const kind = createKindSelect.value;
      const previous = placement.value;
      const options = candidates.filter(option => optionChildKinds(option).includes(kind));
      placement.replaceChildren(prompt, ...options);
      // Do not turn a revoked/removed parent into consent to another placement.
      const retry = initial && addDialog.hasAttribute("data-draft-kind");
      placement.value = retry ? previous : options.length === 1 ? options[0].value : "";
      form.querySelector("[data-placement]").hidden = !kind;
      createGuide.hidden = !uiSchemas[kind]?.create_guide;
      form.querySelector("[data-add-details]").hidden = !kind && !addDialog.dataset.draftKind;
      previewPlacement();
    }

    createKindSelect.addEventListener("change", () => chooseKind(false));
    placement.addEventListener("change", previewPlacement);
    chooseKind(true);
    addDialog.addEventListener("cancel", event => {
      event.preventDefault();
      addDialog.querySelector("[data-add-close]").click();
    });
    addDialog.showModal();
  }
})();
