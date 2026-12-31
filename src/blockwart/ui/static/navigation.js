(() => {
  // GET pages without a global Back still participate in language changes
  // and must remain reachable from the next page. Never mark a POST.
  const parent = document.querySelector("[data-document-parent]");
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
  function markPage() {
    const state = navigation.currentEntry.getState();
    if (!state?.blockwartPage) {
      navigation.updateCurrentEntry({state: {...state, blockwartPage: true}});
    }
  }
  // history.replaceState (e.g. explorer selection) clears Navigation API state.
  markPage();
  navigation.addEventListener("currententrychange", markPage);
  // A document can have several tabs or a post/redirect/get before the
  // user returns. Only traverse to marked application GETs, never a POST
  // or a destination supplied in a query parameter.
  const entries = navigation.entries();
  let index = navigation.currentEntry.index - 1;
  if (parent) {
    // A no-referrer document can have a marked entry but no exposed URL.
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
      if (!previous.url) return;
      const source = new URL(previous.url);
      const isList = ["/", "/projects", "/runbooks", "/attention", "/activity",
        "/release-updates", "/workspace/search", "/admin/principals",
        "/objects/graph/explore"].includes(source.pathname);
      if (source.pathname !== parent.pathname && !isList) return;
      if (source.searchParams.has("add") || source.searchParams.has("create") ||
          source.searchParams.has("create_root")) return;
      if (source.pathname !== parent.pathname || source.pathname === "/") {
        parent.textContent = "← " + parent.closest("[data-back-label]").dataset.backLabel;
      }
      parent.dataset.pageBack = "";
    }
    back.addEventListener("click", event => {
      if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey ||
          event.shiftKey || event.altKey) return;
      event.preventDefault();
      navigation.traverseTo(previous.key);
    });
  }
})();
