(() => {
  const deletion = document.querySelector("[data-object-delete]");
  if (deletion) {
    const cancel = (event) => {
      event.preventDefault();
      deletion.open = false;
      deletion.querySelector("summary").focus();
    };
    deletion.querySelector("[data-delete-cancel]").addEventListener("click", cancel);
    deletion.addEventListener("keydown", (event) => {
      if (deletion.open && event.key === "Escape") cancel(event);
    });
    let submitted = false;
    deletion.querySelector("form").addEventListener("submit", (event) => {
      if (!deletion.open || submitted || event.submitter?.name !== "confirm_delete") {
        event.preventDefault();
        return;
      }
      submitted = true;
    });
    window.addEventListener("pageshow", () => {
      submitted = false;
      deletion.open = false;
    });
  }

  // Enhance the existing named controls. Never convert wall time through the
  // browser zone or silently round a value the native input cannot represent.
  document.querySelectorAll("[data-timestamp]").forEach((group) => {
    const raw = group.querySelector("input[name]");
    const local = group.querySelector("[type=datetime-local]");
    const offset = group.querySelector("[data-offset]");
    if (local.type !== "datetime-local" || !window.FormDataEvent) return;
    const match = raw.value.match(/^(\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d{1,3})?)?)(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/);
    if (raw.value && !match) return;
    if (match) {
      local.value = match[1];
      if (!local.value) return; // Keep invalid dates visible on a rejected draft.
      offset.value = match[2];
    }
    const original = local.value;
    const enableOffset = () => { offset.disabled = !local.value; };
    local.addEventListener("input", enableOffset);
    enableOffset();
    offset.required = true;
    raw.form.addEventListener("formdata", ({ formData }) => {
      let wall = local.value;
      if (match && wall === original) wall = match[1];
      else if (wall.length === 16) wall += ":00";
      formData.set(raw.name, wall ? wall + offset.value : "");
    });
    raw.closest("label").hidden = true;
    group.querySelector("div").hidden = false;
  });

  document.querySelectorAll("[data-reference-for]").forEach((picker) => {
    const control = picker.closest("form").elements.namedItem(picker.dataset.referenceFor);
    const select = picker.querySelector("select");
    const button = picker.querySelector("button");
    select.addEventListener("change", () => { button.disabled = !select.value; });
    button.addEventListener("click", () => {
      if (!select.value) return;
      if (control instanceof HTMLTextAreaElement) {
        const existing = control.value.split("\n").map((line) => line.trim());
        if (!existing.includes(select.value)) {
          control.value += (control.value && !control.value.endsWith("\n") ? "\n" : "") + select.value;
        }
      } else {
        control.value = select.value;
      }
      select.value = "";
      button.disabled = true;
      control.focus();
    });
    picker.hidden = false;
  });

  // Static detail forms and freshly fetched inspector sections use the
  // same validation, row templates and structured network path editor.
  function prepareEditors(root) {
    root.querySelectorAll("[data-path-editor]").forEach((editor, number) => {
      if (!window.FormDataEvent) return;
      const raw = editor.querySelector("textarea");
      const controls = editor.querySelector("fieldset");
      const list = editor.querySelector("[data-path-list]");
      const template = editor.querySelector("template").content.firstElementChild;
      const add = editor.querySelector("[data-path-add]");
      const columns = (row) => [...row.querySelectorAll("[data-path-column]")];
      const heading = template.querySelector("legend").textContent;
      const renumber = () => {
        [...list.children].forEach((row, i) => {
          row.querySelector("legend").textContent = heading.replace("#", i + 1);
          row.querySelector("button").disabled = list.children.length === 1;
        });
        add.disabled = list.children.length >= 128;
      };
      const append = (entry) => {
        const row = template.cloneNode(true);
        const fields = columns(row);
        // Fall back to the complete JSON instead of discarding unfamiliar data.
        if (!entry || typeof entry !== "object" || Array.isArray(entry)) return false;
        for (const [key, value] of Object.entries(entry)) {
          const field = fields.find((input) => input.dataset.pathColumn === key);
          if (!field || typeof value !== (key === "snat" ? "boolean" : "string")) return false;
          field.value = String(value);
          if (field.value !== String(value)) return false;
        }
        row.querySelector("[data-path-remove]").addEventListener("click", () => {
          const next = row.nextElementSibling || row.previousElementSibling;
          row.remove();
          renumber();
          raw.form.dispatchEvent(new Event("input", {bubbles: true}));
          columns(next)[0].focus();
        });
        list.append(row);
        return true;
      };

      let entries;
      try {
        entries = JSON.parse(raw.value || "[]");
      } catch {
        return;
      }
      if (!Array.isArray(entries) || entries.length > 128 || !entries.every(append)) {
        list.replaceChildren();
        return;
      }
      if (!entries.length) append({});
      renumber();
      add.addEventListener("click", () => {
        append({});
        renumber();
        columns(list.lastElementChild)[0].focus();
      });
      editor.querySelectorAll("[data-path-error]").forEach((error, index) => {
        const [i, key] = error.dataset.pathError.split(":");
        const field = list.children[i]?.querySelector('[data-path-column="' + key + '"]');
        if (!field) return;
        error.id = "path-error-" + number + "-" + index;
        field.setAttribute("aria-invalid", "true");
        field.setAttribute("aria-describedby", error.id);
      });

      const serialize = () => JSON.stringify([...list.children].map((row) => {
        const entry = {};
        for (const field of columns(row)) {
          const key = field.dataset.pathColumn;
          if (field.value) entry[key] = key === "snat" ? field.value === "true" : field.value;
        }
        return entry;
      }), null, 2);
      raw.form.addEventListener("formdata", ({ formData }) => {
        if (!controls.hidden) formData.set(raw.name, serialize());
      });
      editor.querySelector("[data-path-json]").addEventListener("click", () => {
        raw.value = serialize();
        controls.disabled = controls.hidden = true;
        raw.closest("label").hidden = false;
        raw.required = true;
        raw.focus();
      });
      raw.required = false;
      raw.closest("label").hidden = true;
      controls.hidden = false;
    });

    const editableFields = (row) =>
      Array.from(row.querySelectorAll("input:not([type='hidden']), select, textarea"));

    const rowHasValue = (row) =>
      editableFields(row).some((field) => {
        const value = String(field.value || "").trim();
        return value && value !== field.dataset.emptyValue;
      });

    const updateRequiredFields = (row) => {
      const remove = row.querySelector("[name='method_remove']");
      const required = remove ? remove.value === "" : rowHasValue(row);
      row.querySelectorAll("[data-required-when-row-filled]").forEach((field) => {
        field.required = required;
      });
    };

    const prepareRow = (row) => {
      if (row.closest(".inspect-editor")) {
        const headings = row.closest("table").tHead?.rows[0].cells;
        for (const cell of row.cells) {
          const field = cell.querySelector("input,select,textarea");
          const header = headings?.[cell.cellIndex]?.cloneNode(true);
          header?.querySelectorAll(".visually-hidden").forEach(el => el.remove());
          const label = header?.textContent.trim();
          if (field && label) {
            cell.dataset.label = label;
            field.setAttribute("aria-label", label);
          }
        }
      }
      editableFields(row).forEach((field) => {
        field.addEventListener("input", () => updateRequiredFields(row));
        field.addEventListener("change", () => updateRequiredFields(row));
      });
      updateRequiredFields(row);
    };

    root.querySelectorAll("[data-row-list] > tr").forEach(prepareRow);

    root.querySelectorAll("[data-add-row]").forEach((button) => {
      button.addEventListener("click", () => {
        const group = button.dataset.addRow;
        const list = root.querySelector(`[data-row-list="${group}"]`);
        const template = root.querySelector(`[data-row-template="${group}"]`);
        const row = template?.content.firstElementChild?.cloneNode(true);
        if (!list || !row) {
          return;
        }

        if (group === "access-methods") {
          const ref = row.querySelector("[name='method_ref']")?.value;
          const indexInput = row.querySelector("[name='method_index']");
          const indexes = Array.from(
            list.querySelectorAll("[name='method_index']"),
          )
            .filter(
              (candidate) =>
                candidate
                  .closest("tr")
                  ?.querySelector("[name='method_ref']")
                  ?.value === ref,
            )
            .map((candidate) => Number.parseInt(candidate.value, 10))
            .filter(Number.isInteger);
          if (indexInput) {
            indexInput.value = String(
              indexes.length ? Math.max(...indexes) + 1 : Number(indexInput.value || 0),
            );
          }
        }

        list.append(row);
        prepareRow(row);
        editableFields(row)[0]?.focus();
      });
    });
  }
  prepareEditors(document);
  document.addEventListener("blockwart:editor", event => prepareEditors(event.target));

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove-row]");
    if (!button) {
      return;
    }
    button.closest("form")?.dispatchEvent(new Event("input", {bubbles: true}));
    button.closest("tr")?.remove();
  });

  document.querySelectorAll("[data-grant-form]").forEach((form) => {
    const role = form.querySelector("[name='role'], [data-grant-role]");
    const scope = form.querySelector("[name='scope'], [data-grant-scope]");
    if (!role || !scope) return;
    const responsibility = scope.querySelector("[value='responsibility']");
    const ownerDefault = form.dataset.ownerDefaultScope;
    const save = form.querySelector("[data-save-grant]");
    const previewNeeded = form.querySelector("[data-preview-needed]");
    let previousRole = role.value;
    let scopeChosen = ownerDefault === "subtree" && role.value === "owner" &&
      scope.value === "self";
    const updatePreviewState = () => {
      if (!save || !previewNeeded) return;
      const needsPreview = ownerDefault === "subtree" && role.value === "owner" && (
        role.value !== form.dataset.previewRole || scope.value !== form.dataset.previewScope
      );
      save.disabled = needsPreview;
      previewNeeded.hidden = !needsPreview;
    };
    const updateScope = (roleChanged = false) => {
      const owner = role.value === "owner";
      const eligible = form.dataset.responsibilityEligible === "true" && owner;
      if (responsibility) responsibility.disabled = !eligible;
      if (!eligible && scope.value === "responsibility") {
        scope.value = "self";
        scopeChosen = false;
      }
      if (roleChanged && ownerDefault && !scopeChosen) {
        if (owner && scope.value === "self") scope.value = ownerDefault;
        if (previousRole === "owner" && !owner && scope.value === ownerDefault) {
          scope.value = "self";
        }
      }
      previousRole = role.value;
      updatePreviewState();
    };
    role.addEventListener("change", () => updateScope(true));
    scope.addEventListener("change", () => {
      scopeChosen = true;
      updatePreviewState();
    });
    updateScope();
    const previewPrincipal = form.querySelector("[name='preview_principal']");
    if (previewPrincipal) {
      form.addEventListener("submit", () => {
        const selected = document.querySelector("[data-grant-new] [name='principal_id']");
        if (selected) previewPrincipal.value = selected.value;
      });
    }
    form.querySelector("[data-preview-grant]")?.addEventListener("click", () => {
      // A failed save renders the editor at the POST-only mutation URL.
      const url = new URL(document.querySelector("[data-grant-preview-form]").action);
      url.search = window.location.search;
      url.searchParams.set("edit", "permissions");
      url.searchParams.set("preview_role", role.value);
      url.searchParams.set("preview_scope", scope.value);
      const principal = form.querySelector("[name='principal_id']");
      if (principal) url.searchParams.set("preview_principal", principal.value);
      url.hash = "grant-scope-preview";
      // Never serialize a mutation form: it contains private CSRF state.
      window.location.assign(url.toString());
    });
  });

})();
