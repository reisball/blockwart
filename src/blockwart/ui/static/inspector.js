(() => {
  const panel = document.querySelector("[data-inspect-body]")?.closest("[data-inspector]");
  if (!panel) return;

  const body = panel.querySelector("[data-inspect-body]");
  const status = panel.querySelector("[data-inspect-status]");
  const edit = panel.querySelector("[data-inspect-edit]");
  const details = panel.querySelector("[data-inspector-details]");
  const kind = panel.querySelector("[data-inspector-kind]");
  const reference = panel.querySelector("[data-inspector-ref]");
  const narrow = matchMedia("(max-width: 900px)");
  const lenses = [...document.querySelectorAll("[data-lens], .topology-mode-switch a")];
  const initialLinks = new Map(lenses.map(link => [link, {href: link.href, title: link.title}]));
  const close = panel.querySelector("[data-inspect-close]");
  let pending;
  let current;
  let returnTo;
  let dirty = false;
  let saving = false;
  let isolated = false;

  function message(text, retry = false) {
    status.hidden = !text;
    status.textContent = text;
    if (retry) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = panel.dataset.reload;
      button.addEventListener("click", () => {
        if (canLeave()) inspect(current, returnTo);
      });
      status.append(" ", button);
    }
  }

  function canLeave() {
    if (saving || (dirty && !confirm(panel.dataset.discard))) return false;
    dirty = false;
    panel.removeAttribute("data-dirty");
    if (isolated) {
      location.reload();
      return false;
    }
    return true;
  }

  function switchLinks(id, graph) {
    for (const link of lenses) {
      if (link.dataset.lens === "graph") {
        link.title = graph ? link.textContent.trim() : initialLinks.get(link).title;
        if (graph) link.href = graph;
        else link.removeAttribute("href");
        link.setAttribute("aria-disabled", String(!graph));
      } else {
        const url = new URL(initialLinks.get(link).href);
        if (id) url.searchParams.set("selected", id);
        else url.searchParams.delete("selected");
        link.href = url.href;
      }
    }
  }

  function clear() {
    pending?.abort();
    pending = null;
    body.replaceChildren();
    kind.textContent = "";
    reference.textContent = "";
    details.removeAttribute("href");
    edit.hidden = true;
    edit.removeAttribute("href");
    message("");
  }

  function dismiss() {
    if (!canLeave()) return;
    clear();
    current = null;
    document.body.classList.remove("has-selection");
    panel.setAttribute("inert", "");
    document.querySelectorAll(".is-inspected").forEach(el => el.classList.remove("is-inspected"));
    switchLinks(null, null);
    document.dispatchEvent(new CustomEvent("blockwart:dismiss"));
    if (returnTo?.isConnected) returnTo.focus({preventScroll: true});
  }

  // Never send cookies or form contents to a destination supplied by a query string.
  function objectURL(value) {
    const url = new URL(value, location.href);
    if (url.origin !== location.origin || !/^\/objects\/[^/]+$/.test(url.pathname)) return null;
    return url;
  }

  async function inspect(value, trigger, asset) {
    const url = objectURL(value);
    if (!url) return;
    const editing = url.searchParams.get("edit") === "overview";
    if (!editing) {
      current = url.href;
      if (trigger && !panel.contains(trigger)) returnTo = trigger;
    }
    clear();
    document.body.classList.add("has-selection");
    panel.removeAttribute("inert");
    const id = decodeURIComponent(url.pathname.split("/").pop());
    const ref = asset?.ref;
    details.href = current;
    reference.textContent = ref || id;
    kind.textContent = asset ? window.BLOCKWART_KIND_LABELS[asset.kind] : "";
    switchLinks(id, ref && asset.visibility === "detail"
      ? "/objects/graph/explore?start_ref=" + encodeURIComponent(ref) : null);
    for (const el of document.querySelectorAll("[data-inspect-url]")) {
      el.classList.toggle("is-inspected", objectURL(el.dataset.inspectUrl)?.pathname === url.pathname);
    }
    document.dispatchEvent(new CustomEvent("blockwart:inspecting", {detail: {id}}));
    const request = new AbortController();
    pending = request;
    url.searchParams.set("inspector", "1");
    message(panel.dataset.loading);
    try {
      const response = await fetch(url, {cache: "no-store", signal: request.signal, redirect: "error"});
      if (!response.ok) throw Error();
      const html = await response.text();
      if (pending !== request) return;
      const article = new DOMParser().parseFromString(html, "text/html").querySelector("[data-inspected]");
      if (!article || article.dataset.inspected.split(":").slice(1).join(":") !== id) throw Error();
      const data = article.dataset;
      reference.textContent = data.inspected;
      kind.textContent = data.kind;
      switchLinks(id, data.graphHref);
      const form = article.querySelector("form");
      if (data.editHref && !form) {
        edit.href = data.editHref;
        edit.hidden = false;
      }
      body.replaceChildren(article);
      message("");
      body.parentElement.scrollTop = 0;
      if (form) form.querySelector("input:not([type=hidden])")?.focus({preventScroll: true});
      else if (editing) close.focus({preventScroll: true});
    } catch {
      if (pending !== request) return;
      reference.textContent = "";
      kind.textContent = "";
      switchLinks(null, null);
      message(panel.dataset.missing, true);
    }
  }

  function select(url, trigger, asset) {
    if (!canLeave()) return;
    inspect(url, trigger, asset);
  }

  function ordinary(event) {
    return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey;
  }
  document.addEventListener("click", event => {
    if (!ordinary(event) || event.defaultPrevented) return;
    const target = event.target.closest("[data-inspect-url]");
    if (target && !target.matches("[data-asset-ref]")) {
      event.preventDefault();
      select(target.dataset.inspectUrl, target);
      if (panel.contains(target)) close.focus({preventScroll: true});
    }
  });
  close.addEventListener("click", dismiss);
  edit.addEventListener("click", event => {
    if (!ordinary(event)) return;
    event.preventDefault();
    select(edit.href, returnTo);
  });
  body.addEventListener("click", event => {
    if (event.target.closest("form a") && ordinary(event)) {
      event.preventDefault();
      select(current, returnTo);
    }
  });
  body.addEventListener("input", () => {
    dirty = true;
    panel.setAttribute("data-dirty", "");
  });
  // A background graph tab must forget all paths. After a tab switch, only
  // reveal the outstanding form if the same session can still edit it.
  // Never rebase a draft onto a newer ETag, nor put fields in browser storage.
  panel.addEventListener("blockwart:resume", async () => {
    isolated = true;
    const draft = body.querySelector("form");
    const url = objectURL(current);
    url.searchParams.set("edit", "overview");
    url.searchParams.set("inspector", "1");
    try {
      const response = await fetch(url, {cache: "no-store", redirect: "error"});
      const check = new DOMParser().parseFromString(await response.text(), "text/html")
        .querySelector("[data-inspected] form");
      if (!response.ok || !draft || !check ||
          check.elements.csrf_token.value !== draft.elements.csrf_token.value ||
          objectURL(check.action)?.pathname !== url.pathname) throw Error();
      const stale = draft.elements.if_match.value !== check.elements.if_match.value;
      document.querySelector("main").replaceChildren(panel);
      message(stale ? panel.dataset.conflict : panel.dataset.resume, stale);
      draft.querySelector("textarea")?.focus({preventScroll: true});
    } catch {
      dirty = false;
      clear();
      location.reload();
    }
  });
  panel.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      if (body.querySelector("form")) select(current, returnTo);
      else dismiss();
    }
  });
  window.addEventListener("beforeunload", e => {
    if (dirty || saving) { e.preventDefault(); e.returnValue = true; }
  });
  body.addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.target;
    const action = objectURL(form.action);
    if (saving || !action || action.pathname !== objectURL(current).pathname) return;
    const fields = new FormData(form);
    const controls = [...form.elements].filter(field => !field.disabled);
    controls.forEach(field => { field.disabled = true; });
    saving = true;
    message(panel.dataset.saving);
    body.parentElement.scrollTop = 0;
    try {
      const response = await fetch(action, {method: "POST", body: fields, cache: "no-store"});
      if (response.ok && response.redirected && new URL(response.url).pathname === action.pathname) {
        dirty = false;
        saving = false;
        document.dispatchEvent(new CustomEvent("blockwart:saved"));
        // Rebuild every view from the canonical projection, including the tree
        // and any filtered result from which the renamed object may have left.
        location.reload();
        return;
      }
      const result = new DOMParser().parseFromString(await response.text(), "text/html");
      const reason = result.querySelector(".error")?.textContent.trim();
      message(response.status === 412 ? panel.dataset.conflict : reason || panel.dataset.failed, true);
    } catch {
      message(panel.dataset.failed, true);
    } finally {
      controls.forEach(field => { field.disabled = false; });
      saving = false;
    }
  });

  panel.setAttribute("inert", "");
  switchLinks(null, null);
  document.addEventListener("blockwart:select", e => select(e.detail.url, e.detail.node, e.detail.asset));
  const initial = document.querySelector("[data-default-inspect]");
  if (initial) {
    if (narrow.matches) switchLinks(objectURL(initial.dataset.defaultInspect)?.pathname.split("/").pop());
    else select(initial.dataset.defaultInspect, initial);
  }
  // No read model or editor survives back/forward cache restoration.
  window.addEventListener("pagehide", clear);
  window.addEventListener("pageshow", e => {
    if (e.persisted) { dirty = false; location.reload(); }
  });
})();
