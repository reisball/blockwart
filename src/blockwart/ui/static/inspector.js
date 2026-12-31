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
  let editorURL;
  let activeGroup;
  let returnTo;
  const dirty = new Set();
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
    if (saving || (dirty.size && !confirm(panel.dataset.discard))) return false;
    resetDrafts();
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
    details.removeAttribute("aria-disabled");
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

  // Only forms rendered for the selected object may use the inline save path.
  function editorAction(form) {
    const target = new URL(form.action, location.href);
    const selected = objectURL(current);
    if (!selected || target.origin !== selected.origin) return null;
    const sections = {
      overview: [""], hardware: [""], device: [""],
      network: ["/network"], "installed-software": ["/installed-software"],
      "relationship-add": ["/relationships", "/relationships/remove",
        "/relationships/detach", "/relationships/remove-path"],
    };
    const editor = form.closest("[data-inspected]")?.dataset.editor;
    return sections[editor]?.some(path => target.pathname === selected.pathname + path)
      ? target : null;
  }

  async function inspect(value, trigger, asset) {
    const url = objectURL(value);
    if (!url) return;
    const editing = url.searchParams.has("edit");
    editorURL = editing ? url.href : null;
    if (!editing) {
      if (current !== url.href) activeGroup = null;
      current = url.href;
      if (trigger && !panel.contains(trigger)) returnTo = trigger;
    }
    clear();
    document.body.classList.add("has-selection");
    panel.removeAttribute("inert");
    const id = decodeURIComponent(url.pathname.split("/").pop());
    const ref = asset?.ref;
    // Keyboard activation can precede the fragment response. Use the same
    // authorized target as the row; wait for the fragment for unknown nodes.
    if (asset) details.setAttribute("href", asset.workspace_url || current);
    else details.setAttribute("aria-disabled", "true");
    reference.textContent = ref || id;
    kind.textContent = asset ? window.BLOCKWART_KIND_LABELS?.[asset.kind] || asset.kind : "";
    switchLinks(id, ref && asset.visibility === "detail"
      ? "/objects/graph/explore?start_ref=" + encodeURIComponent(ref) : null);
    for (const el of document.querySelectorAll("[data-inspect-url]")) {
      el.classList.toggle("is-inspected", objectURL(el.dataset.inspectUrl)?.pathname === url.pathname);
    }
    document.dispatchEvent(new CustomEvent("blockwart:inspecting", {detail: {id, trigger}}));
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
      const listed = asset?.workspace_url;
      // Preserve list filters only for the corresponding authorized link.
      // A restricted runbook has its own identity-only document.
      const workspace = listed && (asset.visibility === "stub" || listed.split("?")[0] === data.workspace)
        ? listed : data.workspace;
      details.setAttribute("href", workspace || current);
      const open = article.querySelector(".inspect-open");
      if (open && workspace) open.setAttribute("href", workspace);
      details.removeAttribute("aria-disabled");
      reference.textContent = data.inspected;
      kind.textContent = data.kind;
      switchLinks(id, data.graphHref);
      const form = article.querySelector("form");
      if (data.editHref && !data.editor) {
        edit.href = data.editHref;
        edit.hidden = false;
      }
      body.replaceChildren(article);
      message("");
      body.parentElement.scrollTop = 0;
      if (data.editor) {
        article.dispatchEvent(new CustomEvent("blockwart:editor", {bubbles: true}));
        const first = activeGroup === "endpoints"
          ? article.querySelector("[name=endpoint_type]") : null;
        const field = first || article.querySelector("[data-cancel-edit]") ||
          form?.querySelector("input:not([type=hidden],[readonly]),select,textarea");
        if (field) {
          field.focus({preventScroll: true});
          if (first) first.scrollIntoView({block: "center"});
        }
      } else if (activeGroup) {
        const group = article.querySelector('[data-inspect-group="' + activeGroup + '"]');
        if (group) {
          group.open = true;
          group.querySelector("summary").focus();
        }
      } else if (editing) close.focus({preventScroll: true});
    } catch {
      if (pending !== request) return;
      reference.textContent = "";
      kind.textContent = "";
      switchLinks(null, null);
      // A failed preview must not strand the user. The same-origin object
      // endpoint still checks access independently on every full request.
      if (current && !details.hasAttribute("href")) {
        details.setAttribute("href", current);
        details.removeAttribute("aria-disabled");
      }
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
    activeGroup = null;
    select(edit.href, returnTo);
  });
  body.addEventListener("click", event => {
    const link = event.target.closest("[data-section-edit]");
    if (link && ordinary(event)) {
      event.preventDefault();
      activeGroup = link.dataset.sectionEdit;
      select(link.href, returnTo);
    } else if (event.target.closest("form a, [data-cancel-edit]") && ordinary(event)) {
      event.preventDefault();
      select(current, returnTo);
    }
  });
  function resetDrafts() {
    dirty.clear();
    panel.removeAttribute("data-dirty");
  }
  body.addEventListener("input", event => {
    const form = event.target.closest("form");
    if (!form) return;
    dirty.add(form);
    panel.setAttribute("data-dirty", "");
  });
  // Target visibility can change independently of write access to this
  // object. Do not redisplay removed candidates from a detached graph.
  function relationshipTargets(form) {
    const targets = form.closest("[data-inspected]").querySelectorAll(
      "select[name=target_ref] option, input[type=hidden]:is([name=target_ref],[name=from_ref],[name=to_ref],[name=relation_type],[name=direction])"
    );
    return JSON.stringify([...targets].map(el => [el.name, el.value, el.textContent]));
  }

  // A background graph tab must forget all paths. After a tab switch, only
  // reveal the outstanding form if the same session can still edit it.
  // Never rebase a draft onto a newer ETag, nor put fields in browser storage.
  panel.addEventListener("blockwart:resume", async () => {
    isolated = true;
    const draft = body.querySelector("form");
    const url = objectURL(editorURL);
    if (!url || !draft) { location.reload(); return; }
    url.searchParams.set("inspector", "1");
    try {
      const response = await fetch(url, {cache: "no-store", redirect: "error"});
      const check = new DOMParser().parseFromString(await response.text(), "text/html")
        .querySelector("[data-inspected] form");
      if (!response.ok || !draft || !check ||
          check.elements.csrf_token.value !== draft.elements.csrf_token.value ||
          !editorAction(draft) || check.action !== draft.action ||
          check.closest("[data-inspected]").dataset.editor !== url.searchParams.get("edit")) throw Error();
      if (url.searchParams.get("edit") === "relationship-add" &&
          relationshipTargets(draft) !== relationshipTargets(check)) throw Error();
      const stale = draft.elements.if_match.value !== check.elements.if_match.value;
      document.querySelector("main").replaceChildren(panel);
      message(stale ? panel.dataset.conflict : panel.dataset.resume, stale);
      draft.querySelector("textarea")?.focus({preventScroll: true});
    } catch {
      resetDrafts();
      clear();
      location.reload();
    }
  });
  panel.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      if (editorURL) select(current, returnTo);
      else dismiss();
    }
  });
  window.addEventListener("beforeunload", e => {
    if (dirty.size || saving) { e.preventDefault(); e.returnValue = true; }
  });
  body.addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.target;
    const action = editorAction(form);
    if (saving || !action) return;
    // A successful POST refreshes the whole inspector, not just this form.
    if ([...dirty].some(other => other !== form) && !confirm(panel.dataset.discardOthers)) return;
    const fields = new FormData(form);
    const controls = [...body.querySelectorAll("form")].flatMap(f => [...f.elements])
      .filter(field => !field.disabled);
    controls.forEach(field => { field.disabled = true; });
    saving = true;
    message(panel.dataset.saving);
    body.parentElement.scrollTop = 0;
    try {
      const response = await fetch(action, {method: "POST", body: fields, cache: "no-store"});
      if (response.ok && response.redirected && objectURL(response.url)?.pathname === objectURL(current).pathname) {
        resetDrafts();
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
    if (e.persisted) { resetDrafts(); location.reload(); }
  });
})();
