const schemaKind = document.querySelector('form[action="/settings/schema"] select[name="kind"]');
schemaKind?.addEventListener("change", () => schemaKind.form.requestSubmit());
