(() => {
  const root = document.documentElement;
  const PIN_KEY = "blockwart-sidebar-pinned";

  // ---------- PINNABLE SIDEBAR ----------
  const sidebar = document.getElementById("bw-sidebar");
  const backdrop = document.getElementById("bw-sidebar-backdrop");
  const pinButtons = Array.from(document.querySelectorAll("[data-sidebar-pin]"));
  const mobileOpenButtons = Array.from(document.querySelectorAll("[data-sidebar-mobile-open]"));
  const mobileCloseButtons = Array.from(document.querySelectorAll("[data-sidebar-mobile-close]"));

  function readPinned() {
    try {
      return localStorage.getItem(PIN_KEY) !== "false";
    } catch {
      return true;
    }
  }

  let isPinned = readPinned();

  function applyPinnedState() {
    root.dataset.sidebarPinned = isPinned ? "true" : "false";
    for (const btn of pinButtons) {
      btn.dataset.pinned = isPinned ? "true" : "false";
      btn.setAttribute("aria-pressed", isPinned ? "true" : "false");
      const title = isPinned ? btn.dataset.unpinTitle : btn.dataset.pinTitle;
      if (title) btn.title = title;
      const labelEl = btn.querySelector("[data-pin-label]");
      if (labelEl) {
        labelEl.textContent = isPinned
          ? (btn.dataset.pinnedLabel || "Pinned")
          : (btn.dataset.compactLabel || "Pin menu");
      }
    }
    if (isPinned && sidebar) {
      sidebar.dataset.peek = "false";
    }
  }

  function togglePinned() {
    isPinned = !isPinned;
    try {
      localStorage.setItem(PIN_KEY, String(isPinned));
    } catch {
      // Ignore storage failures in restricted contexts.
    }
    applyPinnedState();
  }

  function setMobileOpen(open) {
    if (!sidebar) return;
    sidebar.classList.toggle("mobile-open", open);
    backdrop?.classList.toggle("open", open);
  }

  for (const btn of pinButtons) {
    btn.addEventListener("click", togglePinned);
  }
  for (const btn of mobileOpenButtons) {
    btn.addEventListener("click", () => setMobileOpen(true));
  }
  for (const btn of mobileCloseButtons) {
    btn.addEventListener("click", () => setMobileOpen(false));
  }
  backdrop?.addEventListener("click", () => setMobileOpen(false));

  if (sidebar) {
    sidebar.addEventListener("mouseenter", () => {
      if (!isPinned) sidebar.dataset.peek = "true";
    });
    sidebar.addEventListener("mouseleave", () => {
      sidebar.dataset.peek = "false";
    });
  }

  applyPinnedState();

  // ---------- COMMAND PALETTE (CMD/CTRL + K) ----------
  const cmdOverlay = document.getElementById("bw-cmd-overlay");
  const cmdInput = document.getElementById("bw-cmd-input");
  const cmdItems = Array.from(document.querySelectorAll("[data-cmd-item]"));
  const cmdCatalogLink = document.getElementById("bw-cmd-catalog-search");
  const cmdWorkspaceLink = document.getElementById("bw-cmd-workspace-search");

  function openCmd() {
    if (!cmdOverlay) return;
    cmdOverlay.setAttribute("role", "dialog");
    cmdOverlay.setAttribute("aria-modal", "true");
    cmdOverlay.hidden = false;
    if (cmdInput) {
      cmdInput.value = "";
      filterCmd("");
      requestAnimationFrame(() => cmdInput.focus());
    }
  }

  function closeCmd() {
    if (!cmdOverlay) return;
    cmdOverlay.hidden = true;
    cmdOverlay.removeAttribute("role");
    cmdOverlay.removeAttribute("aria-modal");
  }

  function filterCmd(rawQuery) {
    const q = (rawQuery || "").trim().toLowerCase();
    for (const item of cmdItems) {
      const hay = (item.dataset.cmdSearch || item.textContent || "").toLowerCase();
      item.hidden = Boolean(q && !hay.includes(q));
    }
    const encoded = encodeURIComponent((rawQuery || "").trim());
    if (cmdCatalogLink) {
      cmdCatalogLink.href = encoded ? `/?view=catalog&q=${encoded}` : "/?view=catalog&q=&kind=";
    }
    if (cmdWorkspaceLink) {
      cmdWorkspaceLink.href = encoded ? `/workspace/search?q=${encoded}` : "/workspace/search";
    }
  }

  document.querySelectorAll("[data-cmd-open]").forEach((btn) => {
    btn.addEventListener("click", openCmd);
  });
  document.querySelectorAll("[data-cmd-close]").forEach((btn) => {
    btn.addEventListener("click", closeCmd);
  });
  cmdOverlay?.addEventListener("click", (event) => {
    if (event.target === cmdOverlay) closeCmd();
  });
  cmdInput?.addEventListener("input", () => filterCmd(cmdInput.value));
  cmdInput?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      const q = cmdInput.value.trim();
      const firstVisible = cmdItems.find((item) => !item.hidden);
      if (q && cmdCatalogLink && !firstVisible) {
        window.location.assign(cmdCatalogLink.href);
      } else if (firstVisible) {
        window.location.assign(firstVisible.href);
      }
    }
  });

  document.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "b") {
      if (sidebar) {
        event.preventDefault();
        togglePinned();
      }
    } else if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      if (cmdOverlay) {
        event.preventDefault();
        event.stopImmediatePropagation();
        if (cmdOverlay.hidden) openCmd();
        else closeCmd();
      }
    } else if (event.key === "Escape") {
      closeCmd();
      setMobileOpen(false);
    }
  }, true);

  const TAB_ICONS = {
    overview: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="7" height="9" rx="1.5"></rect><rect x="14" y="3" width="7" height="5" rx="1.5"></rect><rect x="14" y="12" width="7" height="9" rx="1.5"></rect><rect x="3" y="16" width="7" height="5" rx="1.5"></rect></svg>',
    architecture: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="2.5"></circle><circle cx="19" cy="6" r="2.5"></circle><circle cx="19" cy="18" r="2.5"></circle><path d="M7.5 11 16.5 7M7.5 13l9 4"></path></svg>',
    monitoring: '<svg viewBox="0 0 24 24" aria-hidden="true"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"></polyline></svg>',
    permissions: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"></path></svg>',
    activity: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2Z"></path></svg>',
    account: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"></path><circle cx="12" cy="7" r="4"></circle></svg>',
    tokens: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="7.5" cy="15.5" r="4.5"></circle><path d="m21 2-9.6 9.6"></path><path d="m15.5 7.5 3 3L22 7l-3-3"></path></svg>',
    grants: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"></path><path d="m9 12 2 2 4-4"></path></svg>',
    all: '<svg viewBox="0 0 24 24" aria-hidden="true"><line x1="8" y1="6" x2="21" y2="6"></line><line x1="8" y1="12" x2="21" y2="12"></line><line x1="8" y1="18" x2="21" y2="18"></line><line x1="3" y1="6" x2="3.01" y2="6"></line><line x1="3" y1="12" x2="3.01" y2="12"></line><line x1="3" y1="18" x2="3.01" y2="18"></line></svg>',
  };

  // ---------- PROGRESSIVE TABS FOR OBJECT DETAIL & PRINCIPAL DETAIL ----------
  function initTabGroup(container) {
    const sections = Array.from(container.querySelectorAll("[data-bw-tab-section]"));
    if (sections.length < 2) return;

    const labelsAttr = container.dataset.bwTabLabels;
    let labelMap = {};
    try {
      labelMap = labelsAttr ? JSON.parse(labelsAttr) : {};
    } catch {
      labelMap = {};
    }

    const order = [];
    const grouped = new Map();
    for (const sec of sections) {
      const key = sec.dataset.bwTabSection || "overview";
      if (!grouped.has(key)) {
        grouped.set(key, []);
        order.push(key);
      }
      grouped.get(key).push(sec);
    }
    if (order.length < 2) return;

    const bar = document.createElement("div");
    bar.className = "bw-tabs-bar";
    bar.setAttribute("role", "tablist");

    const allKeys = [...order, "all"];
    const buttons = new Map();

    function activate(targetKey) {
      for (const [key, btn] of buttons) {
        btn.setAttribute("aria-selected", key === targetKey ? "true" : "false");
      }
      for (const sec of sections) {
        const key = sec.dataset.bwTabSection || "overview";
        sec.hidden = targetKey !== "all" && key !== targetKey;
      }
    }

    for (const key of allKeys) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "bw-tab-btn";
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-selected", "false");
      const label = labelMap[key] || key;
      const count = key === "all" ? sections.length : (grouped.get(key)?.length || 0);
      if (TAB_ICONS[key]) {
        const iconHost = document.createElement("span");
        iconHost.innerHTML = TAB_ICONS[key];
        if (iconHost.firstElementChild) btn.append(iconHost.firstElementChild);
      }
      btn.append(document.createTextNode(label));
      if (key !== "all") {
        const pill = document.createElement("span");
        pill.className = "bw-tab-count";
        pill.textContent = String(count);
        btn.append(pill);
      }
      btn.addEventListener("click", () => activate(key));
      buttons.set(key, btn);
      bar.append(btn);
    }

    const anchor = container.querySelector("[data-bw-tabs-anchor]")
      || container.closest(".integrated-detail")?.querySelector("[data-bw-tabs-anchor]");
    if (anchor) {
      anchor.replaceWith(bar);
    } else {
      sections[0].before(bar);
    }

    // Choose smartest initial tab: explicit priority (edit form / error / hash / default)
    let initial = container.dataset.bwInitialTab || order[0];
    const hash = window.location.hash.replace(/^#/, "");
    if (hash) {
      const hashTarget = document.getElementById(hash);
      const hashSection = hashTarget?.closest("[data-bw-tab-section]");
      if (hashSection) initial = hashSection.dataset.bwTabSection;
    }
    const urlParams = new URLSearchParams(window.location.search);
    const editParam = urlParams.get("edit");
    if (editParam) {
      if (editParam === "permissions") initial = "permissions";
      else if (editParam === "monitoring" || editParam === "release-monitoring") initial = "monitoring";
      else if (["relationship-add", "relationships", "components", "installed-software"].includes(editParam)) initial = "architecture";
      else initial = "overview";
    }
    const errorSec = sections.find((sec) => sec.querySelector(".error, [role='alert']"));
    if (errorSec && !editParam) {
      initial = errorSec.dataset.bwTabSection;
    }
    if (!grouped.has(initial)) initial = order[0];
    activate(initial);
  }

  document.querySelectorAll("[data-bw-tabs-root]").forEach(initTabGroup);

  // ---------- AUTO-GROUP OBJECT DETAIL SECTIONS INTO CONTEXTUAL TABS ----------
  const detailStack = document.querySelector("[data-bw-detail-stack]");
  if (detailStack && !detailStack.hasAttribute("data-bw-tabs-root")) {
    const directPanels = Array.from(detailStack.children).filter(
      (el) => el.tagName === "SECTION" && el.classList.contains("panel"),
    );
    if (directPanels.length >= 2) {
      for (const panel of directPanels) {
        if (!panel.dataset.bwTabSection) {
          panel.dataset.bwTabSection = "overview";
        }
      }
      detailStack.setAttribute("data-bw-tabs-root", "true");
      const tabLabels = window.BLOCKWART_DETAIL_TAB_LABELS || {
        overview: "Overview",
        architecture: "Architecture & relations",
        monitoring: "Monitoring & releases",
        permissions: "Permissions",
        activity: "Comments & audit",
        all: "All sections",
      };
      detailStack.dataset.bwTabLabels = JSON.stringify(tabLabels);
      initTabGroup(detailStack);
    }
  }

  // ---------- COPY BUTTONS ----------
  document.querySelectorAll("[data-copy-target]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const target = document.getElementById(btn.dataset.copyTarget);
      if (!target) return;
      try {
        await navigator.clipboard.writeText(target.textContent || "");
        const prev = btn.textContent;
        btn.textContent = btn.dataset.copiedLabel || "Copied";
        setTimeout(() => {
          btn.textContent = prev;
        }, 1600);
      } catch {
        // Clipboard unavailable in insecure context.
      }
    });
  });

  // ---------- PREVENT ROW CLICK ON NESTED ACTION LINKS ----------
  document.addEventListener("click", (ev) => {
    if (ev.target && ev.target.closest("[data-stop-row]")) {
      ev.stopPropagation();
    }
  });

  // ---------- LOCALIZED RELATIVE TIMESTAMPS ----------
  function formatRelativeTs(isoStr, lang) {
    const ms = Date.parse(isoStr);
    if (Number.isNaN(ms)) return null;
    const diffSec = Math.max(0, Math.round((Date.now() - ms) / 1000));
    const isDe = (lang || "").toLowerCase().startsWith("de");
    if (diffSec < 60) {
      return isDe ? `vor ${diffSec} Sek.` : `${diffSec}s ago`;
    }
    const diffMin = Math.round(diffSec / 60);
    if (diffMin < 60) {
      return isDe ? `vor ${diffMin} Min.` : `${diffMin} min ago`;
    }
    const diffHr = Math.round(diffMin / 60);
    if (diffHr < 48) {
      return isDe ? `vor ${diffHr} Std.` : `${diffHr}h ago`;
    }
    const diffDay = Math.round(diffHr / 24);
    if (diffDay < 30) {
      return isDe ? `vor ${diffDay} Tagen` : `${diffDay}d ago`;
    }
    return isoStr.slice(0, 10);
  }

  function formatDurationSince(isoStr, lang) {
    const ms = Date.parse(isoStr);
    if (Number.isNaN(ms)) return null;
    const diffSec = Math.max(0, Math.round((Date.now() - ms) / 1000));
    const isDe = (lang || "").toLowerCase().startsWith("de");
    if (diffSec < 60) {
      return isDe ? `${diffSec} Sek.` : `${diffSec}s`;
    }
    const diffMin = Math.round(diffSec / 60);
    if (diffMin < 60) {
      return isDe ? `${diffMin} Min.` : `${diffMin} min`;
    }
    const diffHr = Math.round(diffMin / 60);
    if (diffHr < 48) {
      return isDe ? `${diffHr} Std.` : `${diffHr}h`;
    }
    const diffDay = Math.round(diffHr / 24);
    return isDe ? `${diffDay} Tagen` : `${diffDay}d`;
  }

  function formatHumanDateTime(isoStr, lang) {
    const ms = Date.parse(isoStr);
    if (Number.isNaN(ms)) return null;
    try {
      const locale = (lang || "").toLowerCase().startsWith("de") ? "de-DE" : "en-US";
      return new Intl.DateTimeFormat(locale, {
        dateStyle: "short",
        timeStyle: "short",
      }).format(new Date(ms));
    } catch {
      return isoStr.slice(0, 16).replace("T", " ");
    }
  }

  function initRelativeTimestamps() {
    const lang = document.documentElement.lang || "en";
    const isoRe = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;
    document.querySelectorAll("[data-relative-ts]").forEach((el) => {
      const iso = el.dataset.relativeTs;
      if (!iso) return;
      const prefix = el.dataset.tsPrefix || "";
      const isSince = el.classList.contains("bw-status-since");
      const formatted = isSince ? formatDurationSince(iso, lang) : formatRelativeTs(iso, lang);
      if (formatted) {
        el.textContent = prefix ? `${prefix} ${formatted}` : formatted;
      }
      if (!el.title) {
        el.title = formatHumanDateTime(iso, lang) || iso;
      }
    });
    // Also clean up raw microsecond RFC3339 timestamps inside <time> and table cells
    document.querySelectorAll("time").forEach((el) => {
      if (el.hasAttribute("data-relative-ts")) return;
      const raw = (el.textContent || "").trim();
      if (!isoRe.test(raw)) return;
      const human = formatHumanDateTime(raw, lang);
      if (human) {
        el.title = raw;
        el.textContent = human;
      }
    });
  }
  initRelativeTimestamps();

  // ---------- CATALOG COLUMN PICKER ----------
  function initCatalogColumnPicker() {
    const picker = document.querySelector("[data-col-picker]");
    const table = document.querySelector("[data-catalog-table]");
    if (!picker || !table) return;

    const COL_STORAGE_KEY = "blockwart-catalog-cols-v1";
    const toggleBtn = picker.querySelector("[data-col-picker-toggle]");
    const menu = picker.querySelector("[data-col-picker-menu]");
    const closeBtn = picker.querySelector("[data-col-picker-close]");
    const countEl = picker.querySelector("[data-col-picker-count]");
    const allBtn = picker.querySelector("[data-col-picker-all]");
    const resetBtn = picker.querySelector("[data-col-picker-reset]");
    const checkboxes = Array.from(picker.querySelectorAll("[data-col-toggle]"));

    const defaults = {};
    checkboxes.forEach((cb) => {
      defaults[cb.dataset.colToggle] = cb.dataset.colDefault === "true";
    });

    let colState = { ...defaults };
    try {
      const saved = JSON.parse(localStorage.getItem(COL_STORAGE_KEY) || "null");
      if (saved && typeof saved === "object") {
        colState = { ...defaults, ...saved };
      }
    } catch {
      // Ignore unavailable storage.
    }

    function applyColumns() {
      let enabledCount = 0;
      checkboxes.forEach((cb) => {
        const key = cb.dataset.colToggle;
        const visible = Boolean(colState[key]);
        cb.checked = visible;
        if (visible) enabledCount += 1;
        table.querySelectorAll(`[data-col="${key}"]`).forEach((cell) => {
          cell.hidden = !visible;
        });
      });
      if (countEl) {
        countEl.textContent = `${enabledCount}/${checkboxes.length}`;
      }
      // Total visible columns = Object + Type + Action (3 fixed) + enabled configurable columns
      const totalVisible = 3 + enabledCount;
      table.querySelectorAll("tr.group-row td[colspan], tr.empty-row td[colspan]").forEach((td) => {
        td.colSpan = totalVisible;
      });
      // Stub rows cover all configurable columns except status
      const stubSpan = Math.max(1, enabledCount - (colState.status ? 1 : 0));
      table.querySelectorAll("td[data-stub-colspan]").forEach((td) => {
        td.colSpan = stubSpan;
      });
    }

    function persist() {
      try {
        localStorage.setItem(COL_STORAGE_KEY, JSON.stringify(colState));
      } catch {
        // Ignore unavailable storage.
      }
    }

    function setOpen(open) {
      if (!menu || !toggleBtn) return;
      menu.hidden = !open;
      toggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
    }

    checkboxes.forEach((cb) => {
      cb.addEventListener("change", () => {
        colState[cb.dataset.colToggle] = cb.checked;
        persist();
        applyColumns();
      });
    });

    if (toggleBtn) {
      toggleBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        setOpen(menu.hidden);
      });
    }
    if (closeBtn) {
      closeBtn.addEventListener("click", () => setOpen(false));
    }
    if (menu) {
      menu.addEventListener("click", (ev) => ev.stopPropagation());
    }
    if (allBtn) {
      allBtn.addEventListener("click", () => {
        checkboxes.forEach((cb) => {
          colState[cb.dataset.colToggle] = true;
        });
        persist();
        applyColumns();
      });
    }
    if (resetBtn) {
      resetBtn.addEventListener("click", () => {
        colState = { ...defaults };
        persist();
        applyColumns();
      });
    }

    document.addEventListener("click", () => setOpen(false));
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") setOpen(false);
    });

    applyColumns();
  }
  initCatalogColumnPicker();

  // ---------- CLICKABLE SORTABLE TABLES (A→Z / Z→A) ----------
  const SORT_ICONS = {
    none: '<svg class="bw-sort-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m7 15 5 5 5-5"></path><path d="m7 9 5-5 5 5"></path></svg>',
    ascending: '<svg class="bw-sort-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"><path d="m18 15-6-6-6 6"></path></svg>',
    descending: '<svg class="bw-sort-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"><path d="m6 9 6 6 6-6"></path></svg>',
  };

  function cellSortValue(row, colIndex, sortType) {
    const cell = row.children[colIndex];
    if (!cell) return sortType === "number" || sortType === "rank" ? Number.MAX_SAFE_INTEGER : "";
    const raw = (cell.dataset.sortValue !== undefined ? cell.dataset.sortValue : cell.textContent || "").trim();
    if (sortType === "number" || sortType === "rank") {
      const n = Number(raw);
      return Number.isNaN(n) ? Number.MAX_SAFE_INTEGER : n;
    }
    if (sortType === "date") {
      if (!raw) return 0;
      const t = Date.parse(raw);
      return Number.isNaN(t) ? 0 : t;
    }
    return raw.toLowerCase();
  }

  function compareRows(a, b, colIndex, sortType, dir, lang) {
    const va = cellSortValue(a, colIndex, sortType);
    const vb = cellSortValue(b, colIndex, sortType);
    const mult = dir === "asc" ? 1 : -1;
    if (typeof va === "number" && typeof vb === "number") {
      return (va - vb) * mult;
    }
    return String(va).localeCompare(String(vb), lang || "de", { numeric: true, sensitivity: "base" }) * mult;
  }

  function sortGroupedCatalogBody(tbody, colIndex, sortType, dir, lang) {
    const allRows = Array.from(tbody.children);
    // Partition into top-level sections starting at each .group-row
    const sections = [];
    let current = null;
    for (const row of allRows) {
      if (row.classList.contains("group-row")) {
        current = { header: row, items: [] };
        sections.push(current);
      } else if (current) {
        current.items.push(row);
      } else {
        sections.push({ header: null, items: [row] });
      }
    }
    for (const section of sections) {
      if (section.items.length < 2) continue;
      // Group depth-1 rows with their attached depth-2 children so tree hierarchy stays intact
      const bundles = [];
      let bundle = null;
      for (const row of section.items) {
        const depth = Number(row.dataset.treeDepth || 1);
        if (depth <= 1 || !bundle) {
          bundle = { head: row, children: [] };
          bundles.push(bundle);
        } else {
          bundle.children.push(row);
        }
      }
      bundles.forEach((b) => {
        if (b.children.length > 1) {
          b.children.sort((x, y) => compareRows(x, y, colIndex, sortType, dir, lang));
        }
      });
      bundles.sort((x, y) => compareRows(x.head, y.head, colIndex, sortType, dir, lang));
      section.items = bundles.flatMap((b) => [b.head, ...b.children]);
    }
    const frag = document.createDocumentFragment();
    for (const section of sections) {
      if (section.header) frag.append(section.header);
      for (const row of section.items) frag.append(row);
    }
    tbody.append(frag);
  }

  function initSortableTables() {
    const lang = document.documentElement.lang || "de";
    document.querySelectorAll("table[data-sortable-table]").forEach((table) => {
      const headers = Array.from(table.querySelectorAll("thead th[data-sort-col]"));
      const tbody = table.querySelector("tbody");
      if (!headers.length || !tbody) return;

      headers.forEach((th) => {
        const label = th.textContent.trim();
        th.setAttribute("aria-sort", "none");
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "bw-sort-btn";
        btn.innerHTML = `<span></span>${SORT_ICONS.none}`;
        btn.querySelector("span").textContent = label;
        th.textContent = "";
        th.append(btn);

        btn.addEventListener("click", () => {
          const colIndex = Number(th.dataset.sortCol);
          const sortType = th.dataset.sortType || "text";
          const nextDir = th.getAttribute("aria-sort") === "ascending" ? "desc" : "asc";
          const nextAria = nextDir === "asc" ? "ascending" : "descending";

          headers.forEach((other) => {
            other.setAttribute("aria-sort", "none");
            const otherIcon = other.querySelector(".bw-sort-icon");
            if (otherIcon) {
              const host = document.createElement("span");
              host.innerHTML = SORT_ICONS.none;
              otherIcon.replaceWith(host.firstElementChild);
            }
          });
          th.setAttribute("aria-sort", nextAria);
          const activeIcon = th.querySelector(".bw-sort-icon");
          if (activeIcon) {
            const host = document.createElement("span");
            host.innerHTML = SORT_ICONS[nextAria];
            activeIcon.replaceWith(host.firstElementChild);
          }

          if (tbody.querySelector("tr.group-row")) {
            sortGroupedCatalogBody(tbody, colIndex, sortType, nextDir, lang);
          } else {
            const rows = Array.from(tbody.querySelectorAll("tr")).filter(
              (row) => !row.classList.contains("empty-row"),
            );
            rows.sort((a, b) => compareRows(a, b, colIndex, sortType, nextDir, lang));
            const frag = document.createDocumentFragment();
            rows.forEach((row) => frag.append(row));
            tbody.append(frag);
          }
        });
      });
    });
  }
  initSortableTables();

  // ---------- SLIDE-OVER QUICK INSPECTOR DRAWER ON CATALOG ----------
  function initCatalogInspectorDrawer() {
    const table = document.querySelector("[data-catalog-table]");
    const inspector = document.querySelector(".catalog-shell .asset-inspector");
    const backdrop = document.getElementById("bw-inspector-backdrop");
    if (!table || !inspector) return;

    function openDrawer() {
      root.dataset.inspectorOpen = "true";
    }
    function closeDrawer() {
      delete root.dataset.inspectorOpen;
    }

    table.addEventListener("click", (ev) => {
      const target = ev.target;
      if (!target) return;
      if (target.closest("[data-stop-row], [data-tree-toggle], a, button")) return;
      const row = target.closest("tr.asset-row");
      if (row) {
        openDrawer();
      }
    });

    if (backdrop) {
      backdrop.addEventListener("click", closeDrawer);
    }
    inspector.querySelectorAll("[data-inspector-close]").forEach((btn) => {
      btn.addEventListener("click", closeDrawer);
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && root.dataset.inspectorOpen === "true") {
        closeDrawer();
      }
    });
  }
  initCatalogInspectorDrawer();

  // ---------- CATALOG HEALTH SUMMARY STRIP FILTER ----------
  function initCatalogHealthFilter() {
    const table = document.querySelector("[data-catalog-table]");
    const chips = Array.from(document.querySelectorAll("[data-health-filter]"));
    const resetBtn = document.querySelector("[data-health-filter-reset]");
    if (!table || !chips.length) return;

    let activeHealth = "";
    const rows = Array.from(table.querySelectorAll("tbody tr.asset-row"));

    function applyFilter() {
      chips.forEach((btn) => {
        btn.setAttribute("aria-pressed", btn.dataset.healthFilter === activeHealth ? "true" : "false");
      });
      if (resetBtn) {
        resetBtn.hidden = !activeHealth;
      }
      rows.forEach((row) => {
        if (!activeHealth) {
          row.style.display = "";
          return;
        }
        const match = (row.dataset.health || "") === activeHealth;
        row.style.display = match ? "" : "none";
        if (match && row.hidden) {
          row.hidden = false;
        }
      });
    }

    chips.forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = btn.dataset.healthFilter || "";
        activeHealth = activeHealth === val ? "" : val;
        applyFilter();
      });
    });

    if (resetBtn) {
      resetBtn.addEventListener("click", () => {
        activeHealth = "";
        applyFilter();
      });
    }
  }
  initCatalogHealthFilter();
})();
