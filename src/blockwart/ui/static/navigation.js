(() => {
  // GET pages without a global Back still participate in language changes
  // and must remain reachable from the next page. Never mark a POST.
  const back = document.querySelector("[data-page-back]");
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
  const previous = navigation.entries()[navigation.currentEntry.index - 1];
  if (back && back.id !== "graph-back" && previous?.getState()?.blockwartPage) {
    back.hidden = false;
    back.addEventListener("click", () => navigation.traverseTo(previous.key));
  }
})();
