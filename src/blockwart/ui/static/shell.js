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

    const anchor = container.querySelector("[data-bw-tabs-anchor]");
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
      else if (["relationship-add", "components", "installed-software"].includes(editParam)) initial = "architecture";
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
