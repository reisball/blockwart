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
    editableFields(row).forEach((field) => {
      field.addEventListener("input", () => updateRequiredFields(row));
      field.addEventListener("change", () => updateRequiredFields(row));
    });
    updateRequiredFields(row);
  };

  document.querySelectorAll("[data-row-list] > tr").forEach(prepareRow);

  document.querySelectorAll("[data-add-row]").forEach((button) => {
    button.addEventListener("click", () => {
      const group = button.dataset.addRow;
      const list = document.querySelector(`[data-row-list="${group}"]`);
      const template = document.querySelector(`[data-row-template="${group}"]`);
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

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove-row]");
    if (!button) {
      return;
    }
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
      const url = new URL(window.location.href);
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
