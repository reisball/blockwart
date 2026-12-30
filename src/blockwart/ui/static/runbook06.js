(() => {
  // Native modal focus, Escape and focus return keep the current runbook and draft in place.
  for (const button of document.querySelectorAll("[data-runbook-preview]")) {
    const preview = document.getElementById(button.getAttribute("aria-controls"));
    button.addEventListener("click", () => preview.showModal());
  }

  const editor = document.querySelector("[data-runbook-editor]");
  if (!editor) return;
  let saving = false;
  editor.addEventListener("submit", () => { saving = true; });
  window.addEventListener("pageshow", () => { saving = false; });
  window.addEventListener("beforeunload", event => {
    if (saving) return;
    const changed = [...editor.querySelectorAll("textarea")].some(
      input => input.value !== input.defaultValue
    );
    if (changed || editor.hasAttribute("data-rejected")) {
      event.preventDefault();
      event.returnValue = true;
    }
  });
})();
