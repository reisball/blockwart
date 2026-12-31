(() => {
  // GET pages without a global Back still participate in language changes
  // and must remain reachable from the next page. Never mark a POST.
  // An explicit explorer return (including topology/graph) owns its link.
  const detail = document.querySelector(
    '[data-integrated-detail][data-return-view="catalog"][data-return-state=""] [data-detail-back]'
  );
  const parent = detail || document.querySelector("[data-document-parent]");
  if (parent && !parent.closest("[data-back-label]")) return;
  const back = parent || document.querySelector("[data-page-back]");
  if (!back && !document.querySelector(".explorer-top-actions .language-switcher")) return;

  const cookieLocale = () => document.cookie.match(/(?:^|;\s*)blockwart-language=([^;]+)/)?.[1];
  const locale = document.documentElement.lang;
  const current = new URL(location.href);
  if (current.searchParams.has("lang") && cookieLocale() === locale) {
    // Once persisted, an old language selection must not override a newer
    // preference when the browser fetches this history entry again.
    current.searchParams.delete("lang");
    history.replaceState(history.state, "", current);
  }
  for (const link of document.querySelectorAll(".language-switcher a")) {
    link.addEventListener("click", (event) => {
      if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey ||
          event.shiftKey || event.altKey || link.origin !== location.origin) return;
      event.preventDefault();
      if (link.lang === locale) return;
      link.hash = location.hash;
      location.replace(link.href);
    });
  }

  window.addEventListener("pageshow", (event) => {
    if (event.persisted && cookieLocale() && cookieLocale() !== locale) location.reload();
  });

  // Offer Back only for an adjacent, same-origin shell entry. Direct links
  // and browsers without the Navigation API retain the ordinary parent links.
  if (!window.navigation?.currentEntry) return;
  const report = document.querySelector(".collection-scroll");
  function markPage() {
    const state = navigation.currentEntry.getState();
    if (!state?.blockwartPage) {
      // Report routes are fixed. Never store their filters or a document ID.
      navigation.updateCurrentEntry({state: {
        ...state, blockwartPage: true, blockwartReportPath: report ? location.pathname : null,
      }});
    }
  }
  // history.replaceState (e.g. explorer selection) clears Navigation API state.
  markPage();
  navigation.addEventListener("currententrychange", markPage);
  if (report) {
    // Desktop reports scroll inside the shared frame. Keep just the offset
    // on this GET entry, never its filters, row contents or form values.
    const top = navigation.currentEntry.getState()?.reportTop;
    if (top) report.scrollTop = top;
    navigation.addEventListener("navigate", () => {
      const state = navigation.currentEntry.getState();
      navigation.updateCurrentEntry({state: {...state, reportTop: report.scrollTop}});
    });
  }
  // A document can have several tabs or a post/redirect/get before the
  // user returns. Only traverse to marked application GETs, never a POST
  // or a destination supplied in a query parameter.
  const entries = navigation.entries();
  let index = navigation.currentEntry.index - 1;
  if (parent) {
    // Never skip past a concealed entry. After filtering a protected
    // report the ordinary parent must win over an older, unrelated list.
    while (entries[index]?.url && entries[index].getState()?.blockwartPage &&
           new URL(entries[index].url).pathname === location.pathname) index--;
  }
  const previous = entries[index];
  // Close or cancel creation back to the exact filtered list. Never take
  // a destination from form data or traverse through an unmarked entry.
  const creation = document.querySelector('dialog[aria-labelledby="create-root-title"]');
  if (creation && previous?.url && previous.getState()?.blockwartPage) {
    const kind = current.searchParams.get("kind");
    if (["project", "runbook"].includes(kind) &&
        new URL(previous.url).pathname === "/" + kind + "s") {
      creation.addEventListener("click", event => {
        if (!event.target.closest("[data-create-exit], .modal-backdrop") ||
            event.defaultPrevented || event.button || event.metaKey || event.ctrlKey ||
            event.shiftKey || event.altKey) return;
        event.preventDefault();
        navigation.traverseTo(previous.key);
      });
    }
  }
  if (back && back.id !== "graph-back" && previous?.getState()?.blockwartPage) {
    back.hidden = false;
    if (parent) {
      // Keep direct-entry and modified-click links meaningful. A history
      // return is only appropriate for the parent or the source collection.
      // A concealed report may restore its own list, not override an
      // unrelated parent (e.g. Settings must not return to Principals).
      const reportPath = previous.getState().blockwartReportPath;
      if (detail && !reportPath) return;
      const source = previous.url ? new URL(previous.url) : null;
      const path = source?.pathname ?? reportPath;
      const isList = source && (reportPath || ["/", "/projects", "/runbooks",
        "/objects/graph/explore"].includes(path));
      if (path !== parent.pathname && !isList) return;
      if (source && ["add", "create", "create_root"].some(key => source.searchParams.has(key))) return;
      if (path !== parent.pathname || path === "/") {
        parent.textContent = "← " + parent.closest("[data-back-label]").dataset.backLabel;
      }
      if (!detail) parent.dataset.pageBack = "";
    }
    back.addEventListener("click", event => {
      if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey ||
          event.shiftKey || event.altKey) return;
      event.preventDefault();
      navigation.traverseTo(previous.key);
    });
  }
})();
