(() => {
  // A dialog never changes the current selection, URL, filters or form.
  const dialog = document.querySelector("[data-project-dialog]");
  if (dialog?.showModal) {
    const open = dialog.querySelector("[data-project-open]");
    dialog.querySelector("[data-project-close]").addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => open.removeAttribute("href"));
    for (const button of document.querySelectorAll("[data-project-preview]")) {
      button.hidden = false;
      button.addEventListener("click", () => {
        const row = button.closest("[data-project-row]");
        const link = row.querySelector("[data-project-link]");
        dialog.querySelector("h2").textContent = link.querySelector("strong").textContent;
        dialog.querySelector("[data-preview-ref]").textContent = "project:" + row.dataset.projectRow;
        dialog.querySelector("[data-preview-state]").textContent =
          button.dataset.status + " · " + button.dataset.category;
        dialog.querySelector("[data-preview-summary]").textContent = button.dataset.summary;
        open.href = link.getAttribute("href");
        dialog.showModal();
      });
    }
  }

  const rail = document.querySelector("[data-project-rail]");
  if (rail) {
    const compact = matchMedia("(max-width: 760px)");
    const fitRail = () => { rail.open = !compact.matches; };
    compact.addEventListener("change", fitRail);
    fitRail();

    const search = rail.querySelector("[data-project-search]");
    search.closest("label").hidden = false;
    function filter() {
      const term = search.value.trim().toLocaleLowerCase();
      let total = 0;
      for (const group of rail.querySelectorAll("[data-project-group]")) {
        let count = 0;
        for (const row of group.querySelectorAll("[data-project-row]")) {
          const key = row.querySelector("strong").textContent + " project:" + row.dataset.projectRow;
          row.hidden = !key.toLocaleLowerCase().includes(term);
          if (!row.hidden) count++;
        }
        group.hidden = !count;
        group.querySelector("[data-group-count]").textContent = count;
        total += count;
      }
      rail.querySelector("[data-project-count]").textContent = total;
      rail.querySelector("[data-project-empty]").hidden = total !== 0;
    }
    search.addEventListener("input", filter);
    window.addEventListener("pageshow", filter);
  }

  const sheet = document.querySelector(".pw-sheet");
  if (!sheet) return;
  // Older bookmarks can point at an individual entry in a disclosure.
  function revealTarget() {
    const target = document.getElementById(location.hash.slice(1));
    const details = target?.closest("details.pw-more");
    if (details && !details.open) {
      details.open = true;
      target.scrollIntoView();
    }
  }
  window.addEventListener("hashchange", revealTarget);
  revealTarget();

  // Keep the draft in its original form and revision, never in browser storage.
  const dirty = new Set();
  for (const form of sheet.querySelectorAll('form[method="post"]')) {
    if (sheet.querySelector("[data-project-error]") && !form.closest("details")) dirty.add(form);
    const changed = () => dirty.add(form);
    form.addEventListener("input", changed);
    form.addEventListener("change", changed);
    form.addEventListener("click", event => {
      if (event.target.closest("[data-add-row], [data-remove-row], [data-add-reference]")) changed();
      if (event.target.closest("[data-project-cancel]") && !event.ctrlKey && !event.metaKey &&
          !event.altKey && !event.shiftKey && !event.button) dirty.delete(form);
    });
    form.addEventListener("submit", event => {
      if (!event.defaultPrevented) dirty.delete(form);
    });
  }
  window.addEventListener("beforeunload", event => {
    if (!dirty.size) return;
    event.preventDefault();
    event.returnValue = true;
  });
  const editor = sheet.querySelector("[data-project-editor]");
  if (editor) {
    editor.querySelector("[data-project-shortcut]").hidden = false;
    editor.addEventListener("keydown", event => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        if (!event.repeat) editor.requestSubmit();
      }
    });
  }
})();
