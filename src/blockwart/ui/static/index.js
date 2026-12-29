(() => {
  const assets = window.BLOCKWART_EXPLORER_ASSETS || {};
  const kindLabels = window.BLOCKWART_KIND_LABELS || {};
  const copy = window.BLOCKWART_UI_COPY || {};
  const uiSchemas = window.BLOCKWART_UI_SCHEMAS || {};
  const explorerContext = window.BLOCKWART_EXPLORER_CONTEXT || {};
  const detailQuery = window.BLOCKWART_DETAIL_QUERY || "";
  const selectableNodes = Array.from(document.querySelectorAll("[data-asset-ref]"));
  const stateStoragePrefix = "blockwart-explorer-state:";
  let selectedAssetRef = "";

  function setInspectorValue(root, selector, value) {
    const target = root.querySelector(selector);
    if (target) {
      target.textContent = value || copy.noValue || "—";
    }
  }

  function updateHealth(root, health) {
    const target = root.querySelector("[data-inspector-health]");
    if (!target) {
      return;
    }
    const normalizedHealth = health || "unknown";
    const badge = document.createElement("span");
    const dot = document.createElement("i");
    badge.className = `state-badge state-${normalizedHealth}`;
    badge.append(dot, document.createTextNode(
      copy.health?.[normalizedHealth] || normalizedHealth,
    ));
    target.replaceChildren(badge);
  }

  function updateInspector(root, asset) {
    if (!root || !asset) {
      return;
    }
    setInspectorValue(root, "[data-inspector-kind]", kindLabels[asset.kind] || asset.kind);
    setInspectorValue(root, "[data-inspector-title]", asset.label);
    setInspectorValue(root, "[data-inspector-summary]", asset.summary);
    setInspectorValue(root, "[data-inspector-address]", asset.address);
    setInspectorValue(root, "[data-inspector-platform]", asset.platform);
    const lifecycle = asset.lifecycle
      ? (copy.lifecycle?.[asset.lifecycle] || asset.lifecycle)
      : (copy.status?.[asset.status] || asset.status);
    setInspectorValue(root, "[data-inspector-lifecycle]", lifecycle);
    setInspectorValue(root, "[data-inspector-endpoint]", asset.endpoint);
    setInspectorValue(root, "[data-inspector-ref]", asset.ref);
    updateHealth(root, asset.health);
    const detailsLink = root.querySelector("[data-inspector-details]");
    if (detailsLink) {
      detailsLink.href = `/objects/${encodeURIComponent(asset.id)}?${detailQuery}`;
    }
  }

  function selectAsset(ref) {
    const asset = assets[ref];
    if (!asset) {
      return;
    }
    selectedAssetRef = ref;
    for (const node of selectableNodes) {
      node.classList.toggle("selected", node.dataset.assetRef === ref);
    }
    for (const inspector of document.querySelectorAll("[data-inspector]")) {
      updateInspector(inspector, asset);
    }
  }

  for (const node of selectableNodes) {
    node.addEventListener("click", (event) => {
      const interactiveTarget = event.target.closest("a, button");
      if (interactiveTarget && interactiveTarget !== node) {
        return;
      }
      selectAsset(node.dataset.assetRef);
    });
    if (node.tagName !== "BUTTON") {
      node.addEventListener("keydown", (event) => {
        if (event.target !== node || (event.key !== "Enter" && event.key !== " ")) {
          return;
        }
        event.preventDefault();
        selectAsset(node.dataset.assetRef);
      });
    }
  }

  const treeRows = Array.from(document.querySelectorAll("[data-tree-row]"));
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
  let maximumTreeDepth = 0;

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
    for (const row of treeRows) {
      row.hidden = !treeRowIsVisible(row);
    }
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
      maximumTreeDepth = 2;
      treeExpanded.set(treeNode, !treeNodeIsExpanded(treeNode));
      applyTreeState();
    });
  }
  for (const button of treeLevelButtons) {
    button.addEventListener("click", () => setTreeLevel(Number(button.dataset.treeLevel)));
  }
  if (treeNodes.size) {
    setTreeLevel(0);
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

  const navigationLinks = Array.from(document.querySelectorAll(".explorer-topbar a"));

  function captureExplorerState(trigger) {
    const triggerAsset = trigger.closest("[data-asset-ref]")?.dataset.assetRef
      || selectedAssetRef
      || explorerContext.selectedRef
      || "";
    if (triggerAsset && assets[triggerAsset]) {
      selectAsset(triggerAsset);
    }
    const token = stateToken();
    const mainScroll = document.querySelector("[data-main-scroll]");
    const state = {
      version: 1,
      view: explorerContext.view || "catalog",
      query: explorerContext.query || "",
      kind: explorerContext.kind || "",
      selectedRef: triggerAsset,
      navigationIndex: navigationLinks.indexOf(trigger),
      scrollTop: Number(mainScroll?.scrollTop || 0),
      windowScrollY: Number(window.scrollY || 0),
      maximumTreeDepth,
      expandedTreeNodes: Array.from(treeExpanded)
        .filter(([, expanded]) => expanded)
        .map(([treeNode]) => treeNode),
      triggerKind: trigger.classList.contains("row-detail") ? "row-detail" : "inspector",
    };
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
      maximumTreeDepth = Number.isInteger(restoredDepth)
        ? Math.max(0, Math.min(2, restoredDepth))
        : 0;
      const expandedNodes = new Set(
        Array.isArray(state.expandedTreeNodes) ? state.expandedTreeNodes : [],
      );
      for (const treeNode of treeNodes.keys()) {
        treeExpanded.set(treeNode, expandedNodes.has(treeNode));
      }
      applyTreeState();
    }
    if (typeof state.selectedRef === "string" && assets[state.selectedRef]) {
      selectAsset(state.selectedRef);
    }
    history.replaceState(
      {...(history.state || {}), blockwartExplorerState: token},
      "",
      (() => {
        const cleanUrl = new URL(location.href);
        cleanUrl.searchParams.delete("restore");
        return `${cleanUrl.pathname}${cleanUrl.search}${cleanUrl.hash}`;
      })(),
    );
    requestAnimationFrame(() => {
      const mainScroll = document.querySelector("[data-main-scroll]");
      if (mainScroll && Number.isFinite(Number(state.scrollTop))) {
        mainScroll.scrollTop = Math.max(0, Number(state.scrollTop));
      }
      if (Number.isFinite(Number(state.windowScrollY))) {
        window.scrollTo({top: Math.max(0, Number(state.windowScrollY))});
      }
      const selectedSelector = state.selectedRef
        ? `[data-asset-ref="${CSS.escape(state.selectedRef)}"]`
        : "";
      const focusTarget = navigationLinks[state.navigationIndex] ||
        (state.triggerKind === "row-detail" && selectedSelector
          ? document.querySelector(`${selectedSelector} .row-detail`)
          : document.querySelector("[data-inspector-details]"));
      focusTarget?.focus({preventScroll: true});
      // Keep the trigger visible even when the inspector moved below the table.
      focusTarget?.scrollIntoView({block: "nearest", inline: "nearest", behavior: "instant"});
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
      const heading = document.querySelector(impact ? "#impact-title" : "[data-detail-heading]");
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
  window.addEventListener("pageshow", (event) => {
    if (isDetailPage) {
      focusDetailHeading(event);
    } else if (restoredStateToken()) {
      restoreExplorerState();
    }
  });
  if (!restored) {
    const contextSelected = explorerContext.selectedRef
      && assets[explorerContext.selectedRef]
      ? explorerContext.selectedRef
      : "";
    const initiallySelected = selectableNodes.find((node) => (
      !node.hidden && node.classList.contains("selected") && assets[node.dataset.assetRef]
    )) || selectableNodes.find((node) => !node.hidden && assets[node.dataset.assetRef]);
    if (contextSelected) {
      selectAsset(contextSelected);
    } else if (initiallySelected) {
      selectAsset(initiallySelected.dataset.assetRef);
    }
  }

  if (!isDetailPage) {
    for (const trigger of [...navigationLinks, ...document.querySelectorAll("[data-detail-trigger]")]) {
      trigger.addEventListener("click", (event) => {
        if (
          event.defaultPrevented
          || event.button !== 0
          || event.metaKey
          || event.ctrlKey
          || event.shiftKey
          || event.altKey
          || trigger.lang === document.documentElement.lang
        ) {
          return;
        }
        const token = captureExplorerState(trigger);
        if (!token) {
          return;
        }
        const target = new URL(trigger.href, location.href);
        if (target.origin !== location.origin) {
          return;
        }
        if (trigger.matches(".mode-nav a.active, .language-switcher a")) {
          // Same view, possibly in another language. Reuse the normal restore path.
          target.searchParams.set("restore", token);
          trigger.href = target.href;
          return;
        }
        if (!trigger.hasAttribute("data-detail-trigger")) return;
        event.preventDefault();
        target.searchParams.set("return_state", token);
        location.assign(target.href);
      });
    }
  } else {
    focusDetailHeading();
  }

  const searchInput = document.querySelector('.top-search input[type="search"]');
  document.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      searchInput?.focus();
    }
  });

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
