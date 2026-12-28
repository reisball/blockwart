// No prefetch: only an explicit reveal response contains copyable fields.
(() => {
  const editor = document.querySelector("[data-safe-editor]");
  if (editor) {
    const preset = editor.querySelector("[data-safe-preset]");
    const add = editor.querySelector("[data-safe-add]");
    const activeFields = () => editor.querySelector("[data-safe-fields]:enabled");
    const rows = () => activeFields().querySelectorAll("[data-safe-row]");
    const fields = () => Array.from(rows(), row => {
      const input = row.querySelector("[data-safe-name]");
      const value = row.querySelector("[data-safe-value]");
      return {input, value, name: input ? input.value : value.dataset.safeValue};
    });
    const updateLimit = () => { add.disabled = rows().length >= 64; };
    const selectPreset = () => {
      for (const group of editor.querySelectorAll("[data-safe-fields]")) {
        group.hidden = group.disabled = group.dataset.safeFields !== preset.value;
      }
      updateLimit();
    };
    selectPreset();
    preset.addEventListener("change", selectPreset);
    add.addEventListener("click", () => {
      const row = editor.querySelector("[data-safe-extra]").content.firstElementChild.cloneNode(true);
      row.querySelector("[data-safe-remove]").addEventListener("click", () => {
        row.remove();
        // Removing the first occurrence can fix a duplicate without an
        // input event on the remaining row. Revalidate at next submit.
        for (const {input} of fields()) input?.setCustomValidity("");
        updateLimit();
        add.focus();
      });
      activeFields().append(row);
      updateLimit();
      row.querySelector("[data-safe-name]").focus();
    });

    editor.addEventListener("submit", (event) => {
      const names = new Set();
      for (const {input, value, name} of fields()) {
        const duplicate = names.has(name);
        // Count code points like the server, not UTF-16 units. Never truncate pasted text.
        const invalid = duplicate || [...name].length > 128 ? input :
          [...value.value].length > 65536 ? value : null;
        if (invalid) {
          event.preventDefault();
          invalid.setCustomValidity(duplicate ? editor.dataset.duplicate : editor.dataset.invalid);
          invalid.reportValidity();
          editor.addEventListener("input", () => invalid.setCustomValidity(""), {once: true});
          return;
        }
        names.add(name);
      }
      if (fields().every(({value}) => value.value === "") &&
          !window.confirm(editor.dataset.confirmEmpty)) {
        event.preventDefault();
      }
    });
    // The controls have no transport names. Encode only the active preset, before
    // form submission could convert literal textarea line feeds to CRLF.
    editor.addEventListener("formdata", ({formData}) => {
      const entries = fields().map(({name, value}) => [name, value.value]);
      formData.set("fields_json", JSON.stringify(Object.fromEntries(entries)));
    });
    editor.querySelector('[value="write"]').disabled = false;
  }

  const recovery = document.querySelector("[data-safe-recovery]");
  if (recovery) {
    recovery.addEventListener("submit", (event) => {
      const current = recovery.elements.cas.valueAsNumber;
      const message = recovery.dataset.confirm
        .replace("{source}", recovery.elements.version.valueAsNumber)
        .replace("{current}", current)
        .replace("{next}", current + 1);
      if (!window.confirm(message)) event.preventDefault();
    });
    recovery.querySelector('[value="restore"]').disabled = false;
  }

  for (const button of document.querySelectorAll("[data-safe-copy]")) {
    button.addEventListener("click", async () => {
      const field = button.closest("[data-safe-field]");
      const status = field.querySelector("[role=status]");
      try {
        await navigator.clipboard.writeText(field.querySelector("code").textContent);
        status.textContent = button.dataset.copied;
      } catch {
        status.textContent = button.dataset.failed;
      }
    });
    button.hidden = false;
  }
})();
