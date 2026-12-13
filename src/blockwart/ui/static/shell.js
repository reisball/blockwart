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
})();
