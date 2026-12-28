(() => {
  const root = document.documentElement;
  const storageKey = document.currentScript.dataset.storageKey;

  function applyTheme(theme) {
    if (theme === "light") {
      root.dataset.theme = "light";
    } else {
      root.removeAttribute("data-theme");
    }
    const current = root.dataset.theme || "dark";
    document.querySelectorAll("[data-theme-value]").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.themeValue === current));
    });
  }

  function restoreTheme() {
    try {
      applyTheme(localStorage.getItem(storageKey));
    } catch {
      // Storage can be disabled. Keep the current document usable.
    }
  }

  // This script runs before the first stylesheet, before controls exist.
  restoreTheme();
  document.addEventListener("DOMContentLoaded", () => {
    applyTheme(root.dataset.theme);
    document.querySelectorAll("[data-theme-value]").forEach((button) => {
      button.addEventListener("click", () => {
        applyTheme(button.dataset.themeValue);
        try {
          localStorage.setItem(storageKey, button.dataset.themeValue);
        } catch {
          // A change can still apply to this page.
        }
      });
    });
  });
  window.addEventListener("pageshow", restoreTheme);
  window.addEventListener("storage", (event) => {
    if (event.key === storageKey) applyTheme(event.newValue);
  });
})();
