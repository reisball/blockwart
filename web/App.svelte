<script>
  import { endpointPort, endpointType, schemes, protocol } from "./endpoints.js";
  import { types, states, descendants, inventoryStatus } from "./compute.js";
  let filterOpen = false,
    computeType = "",
    runtime = "",
    tech = "",
    execution = "",
    recursive = false;
  $: below = descendants(snap, execution, recursive);
  import InventoryCards from "./InventoryCards.svelte";
  import InventoryTypes from "./InventoryTypes.svelte";
  import Updates from "./Updates.svelte";
  import Preferences from "./Preferences.svelte";
  import { translator } from "./preferences.js";
  import Setup from "./Setup.svelte";
  import Sources from "./Sources.svelte";
  import Safe from "./Safe.svelte";
  import Icon from "./Icon.svelte";
  import Graph from "./Graph.svelte";
  import Schema from "./Schema.svelte";
  import Users from "./Users.svelte";
  import Editor from "./Editor.svelte";
  import Responsible from "./Responsible.svelte";
  import Detail from "./Detail.svelte";
  import Import from "./Import.svelte";
  import {
    api,
    problem,
    lang,
    session,
    setSession,
    icon,
    work,
    kinds,
    inventoryKinds,
    projectStates,
    labels,
  } from "./api.js";
  import { onMount, tick } from "svelte";
  let wizard = false;
  let initialSafe = "",
    activityQuery = "",
    graphSettings = {},
    graphStart = "",
    graphMode = true,
    intranet = false;
  let page = "inventory",
    sid = "",
    q = "",
    kind = "",
    inventoryTypes = [],
    projectTag = "",
    status = "",
    menu = false,
    sidebar = "expanded",
    setup = false,
    name = "",
    password = "",
    remember = false,
    key = "",
    snap = null,
    loading = true,
    err = "",
    busy = false,
    edit = null,
    events = [],
    audit = false,
    msg = "",
    current = "",
    next = "",
    scope = "",
    scheme = "",
    port = "",
    origin = null;
  const nav = [
    ["inventory", "Boxes", "Inventory"],
    ["search", "Search", "Search catalog"],
    ["external", "Globe", "Endpoints"],
    ["topology", "Network", "Topology"],
    ["monitor", "Activity", "Monitoring"],
    ["projects", "FolderKanban", "Projects"],
    ["runbooks", "BookOpen", "Runbooks"],
    ["reports", "ChartNoAxesColumn", "Reports"],
    ["history", "History", "Activity"],
    ["sources", "Database", "Data sources"],
    ["safe", "LockKeyhole", "Local safe"],
    ["accounts", "Users", "Users & agents"],
    ["schema", "SlidersHorizontal", "Field schema"],
    ["import", "Upload", "Import"],
    ["settings", "Settings", "Settings"],
  ];
  $: t = $translator;
  $: label = (k) =>
    k === "vm"
      ? "VM"
      : $lang === "de"
        ? labels[k] || k
        : k?.replaceAll("_", " ").replace(/^./, (m) => m.toUpperCase()) || "";
  $: dest = nav.find((x) => x[0] === page) || nav[0];
  $: me = snap?.me || {};
  $: rows = Object.values(snap?.items || {}).sort((a, b) =>
    a.data.name.localeCompare(b.data.name, $lang, { numeric: true }),
  );
  function normalized(value) {
    return value.toLowerCase().replace(/[^\p{Alphabetic}\p{Number}]/gu, "");
  }
  $: words = q.split(/\s+/).map(normalized).filter(Boolean);
  $: filtered = rows.filter(({ data: d, compute, sync, responsible }) => {
    if (
      page === "inventory" &&
      ((computeType && compute?.type !== computeType) ||
        (runtime && compute?.state !== runtime) ||
        (tech && compute?.technology !== tech) ||
        (below && !below.has(d.id)))
    )
      return false;
    if (!status && d.status === "archived") return false;
    if ((status && d.status !== status) || (kind && kind !== d.kind)) return false;
    if (words.length && !matches(d, sync, words, responsible)) return false;
    if (page === "inventory")
      return inventoryKinds.includes(d.kind) && (!inventoryTypes.length || inventoryTypes.includes(d.kind));
    if (page === "projects") return d.kind === "project" && (!projectTag || d.tags.includes(projectTag));
    if (page === "runbooks") return ["runbook", "document", "page", "research"].includes(d.kind);
    if (page === "monitor")
      return (
        d.fields.monitor ||
        d.fields.release_url ||
        (d.kind === "service" && d.fields.repository) ||
        d.fields.health
      );
    return true;
  });
  $: external = filtered.flatMap((r) =>
    r.data.endpoints
      .filter((ep) => {
        return (
          (intranet ? ["lan", "internal", "local", "vpn"].includes(ep.scope) : ep.scope === "public") &&
          (!scheme || protocol(ep.uri) === scheme) &&
          (!port || Number(port) === Number(endpointPort(ep.uri)))
        );
      })
      .map((ep) => ({ ...r, ep })),
  );
  $: listing = page === "external" ? external : filtered;
  $: if (!$session) {
    snap = null;
    name = password = current = next = "";
    q = kind = status = projectTag = activityQuery = "";
    inventoryTypes = [];
    audit = false;
    msg = "";
    adminOpen = false;
    searchOpen = false;
    term = "";
    graphSettings = {};
    graphStart = "";
    wizard = false;
    edit = null;
    sid = "";
    events = [];
    page = "inventory";
  }
  $: fmt = new Intl.DateTimeFormat($lang, { day: "2-digit", month: "short", year: "numeric" }).format;
  async function start() {
    try {
      key = "";
      history.replaceState({ page: "inventory" }, "", location.pathname);
      setup = (await api("status")).setup;
      if ($session && !setup) await refresh();
    } catch (e) {
      if (e.message !== "login") err = problem(e, t);
    } finally {
      loading = false;
    }
  }
  let backgroundCheck = false;
  let refreshId = 0;
  async function checkForChanges() {
    if (backgroundCheck || !$session || !snap || document.hidden || wizard) return;
    backgroundCheck = true;
    try {
      await refresh(true);
    } catch (e) {
      if ($session) err = problem(e, t);
    } finally {
      backgroundCheck = false;
    }
  }
  onMount(() => {
    start();
    const timer = setInterval(checkForChanges, 10000);
    window.addEventListener("focus", checkForChanges);
    document.addEventListener("visibilitychange", checkForChanges);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", checkForChanges);
      document.removeEventListener("visibilitychange", checkForChanges);
    };
  });
  async function refresh(conditional = false) {
    const sessionId = $session;
    const stamp = ++refreshId;
    const data = await api("snapshot", conditional && snap?.etag ? { if_none_match: snap.etag } : {});
    if (sessionId !== $session || stamp !== refreshId || data.unchanged) return;
    const lostAccess =
      snap &&
      ((snap.me.admin && !data.me.admin) ||
        Object.keys(snap.items).some((id) => !data.items[id] || data.items[id].level < snap.items[id].level));
    snap = data;
    if (lostAccess) {
      if (edit && (edit.rev ? !(data.items[edit.data.id]?.level >= 3) : !data.me.create)) edit = null;
      if (sid && !data.items[sid]) sid = "";
      events = [];
      if (!data.me.admin) audit = false;
      if (page === "history") await activity();
    }
    if (!data.me.admin && ["accounts", "sources", "schema", "import"].includes(page)) go("inventory");
  }
  async function welcome() {
    await refresh();
    key = "";
    wizard = true;
    setup = false;
  }
  async function finishWizard(dest) {
    await refresh();
    wizard = false;
    go(dest);
  }
  async function login() {
    busy = true;
    err = "";
    try {
      const answer = await api("login", { name, password, setup: key, remember });
      setSession(answer.session, answer.remembered);
      remember = false;
      password = "";
      key = "";
      setup = false;
      await refresh();
    } catch (e) {
      err = problem(e, t);
    } finally {
      busy = false;
    }
  }
  async function logout() {
    try {
      await api("logout");
    } finally {
      endSession();
    }
  }
  function endSession() {
    setSession("");
    err = "";
    history.replaceState({ page: "inventory" }, "", "/");
  }
  let hideSidebar,
    showSidebar,
    previousSidebar = "expanded",
    adminOpen = false,
    searchOpen = false,
    searchInput,
    searchButton,
    term = "";
  $: liveSearch = !sid && (page === "inventory" || page === "search");
  $: query = liveSearch ? q : term;
  $: suggestions =
    searchOpen && query.trim() && (page !== "search" || sid)
      ? rows
          .filter(
            (r) =>
              r.data.status !== "archived" &&
              matches(r.data, r.sync, query.split(/\s+/).map(normalized).filter(Boolean), r.responsible),
          )
          .slice(0, 5)
      : [];
  function matches(d, sync, words, responsible) {
    const text = normalized(JSON.stringify([d,sync,responsible?.name]));
    return words.every((word) => text.includes(word));
  }
  async function beginSearch() {
    menu = false;
    searchOpen = true;
    await tick();
    searchInput?.focus();
    searchInput?.select();
    try {
      await refresh(true);
    } catch (e) {
      err = problem(e, t);
    }
  }
  async function endSearch() {
    if (liveSearch) q = "";
    term = "";
    searchOpen = false;
    await tick();
    searchButton?.focus();
  }
  async function setSidebarHidden(hidden) {
    if (hidden) previousSidebar = sidebar;
    sidebar = hidden ? "hidden" : previousSidebar;
    await tick();
    (hidden ? showSidebar : hideSidebar)?.focus({ preventScroll: true });
  }
  function siteOf(row, snap) {
    let x = row;
    while (x) {
      if (x.data.kind === "site") return x.data.id;
      x = snap.items[x.data.parent];
    }
  }
  function track() {
    history.replaceState(
      {
        page,
        sid,
        q,
        kind,
        inventoryTypes,
        projectTag,
        status,
        intranet,
        scheme,
        port,
        filterOpen,
        computeType,
        runtime,
        tech,
        execution,
        recursive,
        scroll: window.scrollY,
        focus: document.activeElement?.dataset?.item,
      },
      "",
      "/",
    );
  }
  let navigationId = 0;
  async function navigate(state) {
    // Back and Forward may complete in a different order than their refreshes.
    const request = ++navigationId;
    const sessionId = $session;
    const currentNavigation = () => request === navigationId && sessionId === $session;
    if (!state) return;
    try {
      if ($session && snap) await refresh(true);
    } catch (e) {
      if (currentNavigation()) err = problem(e, t);
      return;
    }
    if (!currentNavigation() || !$session || !snap) return;
    ({
      filterOpen = false,
      computeType = "",
      runtime = "",
      tech = "",
      execution = "",
      recursive = false,
    } = state);
    page = state.page || "inventory";
    if (!snap.me.admin && ["accounts", "sources", "schema", "import"].includes(page)) page = "inventory";
    sid = state.sid || "";
    q = state.q || "";
    if (nav.slice(9).some(([p]) => p === page)) adminOpen = true;
    term = "";
    searchOpen = !sid && (page === "search" || (page === "inventory" && !!q));
    kind = state.kind || "";
    inventoryTypes = state.inventoryTypes || [];
    projectTag = state.projectTag || "";
    status = state.status || "";
    intranet = !!state.intranet;
    scheme = state.scheme || "";
    port = state.port || "";
    err = "";
    msg = "";
    menu = false;
    edit = null;
    if (page === "history") await activity();
    await tick();
    if (!currentNavigation()) return;
    if (page === "search" && !sid && !state.focus) searchInput?.focus({ preventScroll: true });
    window.scrollTo(0, state.scroll || 0);
    if (state.focus)
      document.querySelector('[data-item="' + CSS.escape(state.focus) + '"]')?.focus({ preventScroll: true });
  }
  function go(p, id = "", safeTarget = "", queryText = "") {
    initialSafe = safeTarget;
    track();
    const state = {
      page: p,
      q: queryText,
      sid: id,
      ...(id
        ? {
            q,
            kind,
            inventoryTypes,
            projectTag,
            status,
            port,
            intranet,
            scheme,
            filterOpen,
            computeType,
            runtime,
            tech,
            execution,
            recursive,
          }
        : {}),
    };
    history.pushState(state, "", "/");
    navigate(state);
  }
  function open(id) {
    go(page, id);
  }
  function mapObject(id) {
    graphStart = id;
    graphSettings = {};
    graphMode = true;
    go("topology");
  }
  function back() {
    history.back();
  }
  function create(k, parent = "") {
    edit = {
      rev: 0,
      data: {
        id: "",
        name: "",
        kind: k,
        parent,
        status: k === "project" ? "idea" : work.includes(k) ? "open" : "active",
        fields: {},
        text: "",
        endpoints: [],
        tags: [],
      },
    };
  }
  function close() {
    if (confirm(t("Discard draft?"))) edit = null;
  }
  async function saved(id) {
    await refresh();
    edit = null;
    if (snap.items[sid]?.data.kind === "project" && snap.items[id]?.data.parent === sid) return;
    if (sid !== id) open(id);
  }
  async function activity() {
    try {
      events = await api("history", { audit });
    } catch (e) {
      err = problem(e, t);
    }
  }
  function keyboard(e) {
    if ($session && !edit && !wizard && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      beginSearch();
      return;
    }
    if (e.key === "Escape") {
      if (edit) close();
      else if (menu) menu = false;
      else if (searchOpen && e.target.closest?.(".head-search")) endSearch();
      else if (sid) back();
    }
  }
  async function change() {
    try {
      await api("password", { current, password: next });
      endSession();
    } catch (e) {
      err = problem(e, t);
    }
  }
  async function backup() {
    try {
      msg = "runtime/" + (await api("backup")).file;
    } catch (e) {
      err = problem(e, t);
    }
  }
</script>

<svelte:window on:keydown={keyboard} on:popstate={(e) => navigate(e.state)} />
{#if loading}<main class="center">Blockwart</main>
{:else if setup || (wizard && $session && me.admin)}
  <Setup first={setup} setupKey={key} {t} {me} ready={welcome} finish={finishWizard} />
{:else if !$session || !snap}
  <main class="login center">
    <form class="panel content" on:submit|preventDefault={login}>
      <div class="brand"><img src="/plattenblick.svg" alt="" width="40" height="40" />Blockwart</div>
      <div class="line">
        <h1>{t("Sign in")}</h1>
        <Preferences />
      </div>
      <label>{t("Username")}<input required autocomplete="username" bind:value={name} /></label>
      <label
        >{t("Password")}<input
          required
          type="password"
          minlength="1"
          autocomplete="current-password"
          bind:value={password}
        /></label
      >
      <div class="remember">
        <label class="inline">
          <input
            type="checkbox"
            bind:checked={remember}
            disabled={busy}
            aria-describedby={remember ? "remember-info" : undefined}
          />
          {t("Keep me signed in")}
        </label>
        {#if remember}
          <small id="remember-info">{t("Up to 30 days or until Blockwart restarts. Only use on a trusted device.")}</small>
        {/if}
      </div>
      {#if err}<div class="error">{err}</div>{/if}
      <button class="primary" disabled={busy}>{t("Sign in")}<Icon name="ArrowRight" /></button>
    </form>
  </main>
{:else}
  {#if menu}<button class="scrim" aria-label={t("Close")} on:click={() => (menu = false)}></button>{/if}
  <nav
    id="navigation"
    class:shown={menu}
    class:rail={sidebar === "icons"}
    class:concealed={sidebar === "hidden"}
  >
    <div class="brand">
      <img src="/plattenblick.svg" alt="" width="40" height="40" /><span>Blockwart</span>
    </div>
    <div class="navigation-tools">
      <button
        class="plain"
        aria-controls="navigation"
        title={sidebar === "icons" ? t("Expand sidebar") : t("Icons only")}
        aria-label={sidebar === "icons" ? t("Expand sidebar") : t("Icons only")}
        on:click={() => (sidebar = sidebar === "icons" ? "expanded" : "icons")}
      >
        <Icon name={sidebar === "icons" ? "PanelLeftOpen" : "PanelLeftClose"} size={17} />
        <span>{sidebar === "icons" ? t("Expand sidebar") : t("Icons only")}</span>
      </button>
      <button
        bind:this={hideSidebar}
        class="plain"
        aria-controls="navigation"
        aria-expanded="true"
        title={t("Hide sidebar")}
        aria-label={t("Hide sidebar")}
        on:click={() => setSidebarHidden(true)}
      >
        <Icon name="PanelLeft" size={17} />
        <span>{sidebar === "icons" ? t("Hide sidebar") : t("Hide")}</span>
      </button>
    </div>
    <div class="navlinks">
      {#each [nav.slice(0,9),nav.slice(9)] as group, j}
        {#if j === 1}
          <button
            class="admin-toggle"
            aria-expanded={adminOpen}
            aria-controls="admin-menu"
            aria-label={t("Administration")}
            on:click={() => (adminOpen = !adminOpen)}
          >
            <Icon name="SlidersHorizontal" /><span>{t("Administration")}</span><i class:turned={adminOpen}
              ><Icon name="ChevronRight" size={15} /></i
            >
          </button>
        {/if}
        <div
          class:main-links={j===0} id={j === 1 ? "admin-menu" : undefined}
          class:fold={j === 1}
          class:expanded={adminOpen}
          inert={j === 1 && !adminOpen}
        >
          <div>
            {#each group as item,index}
              {#if j===0 && (index===0 || index===5)}<div class="group">{index===0 ? t("Infrastructure") : t("Workspace")}</div>{/if}
              {#if !["accounts", "sources", "schema", "import"].includes(item[0]) || me.admin}
                <button
                  data-page={item[0]}
                  aria-current={page === item[0] ? "page" : undefined}
                  aria-label={t(item[2], "item")}
                  class:active={page === item[0]}
                  on:click={() => go(item[0], "", "", item[0] === "search" && page === "inventory" ? q : "")}
                >
                  <Icon name={item[1]} /><span>{t(item[2], "item")}</span>
                </button>
              {/if}
            {/each}
          </div>
        </div>
      {/each}
    </div>
    <div class="profile">
      <span class="avatar">{me.name?.slice(0, 2).toUpperCase()}</span>
      <div><strong>{me.name}</strong><small>{me.role === "scoped" ? t("Selected objects") : label(me.role)}</small></div>
      <button aria-label={t("Logout")} class="plain" on:click={logout}><Icon name="LogOut" /></button>
    </div>
  </nav>
  <main class="app" class:rail={sidebar === "icons"} class:concealed={sidebar === "hidden"}>
    {#if sidebar === "hidden"}
      <button
        bind:this={showSidebar}
        class="restore-sidebar"
        aria-label={t("Show sidebar")}
        title={t("Show sidebar")}
        aria-controls="navigation"
        aria-expanded="false"
        on:click={() => setSidebarHidden(false)}
      >
        <Icon name="PanelLeftOpen" size={16} />
      </button>
    {/if}
    <div class="top" class:searching={searchOpen}>
      <button
        class="mobile"
        aria-controls="navigation"
        aria-expanded={menu}
        aria-label={t("Menu")}
        on:click={() => (menu = true)}><Icon name="Menu" /></button
      >
      <button class="plain crumb" on:click={() => go("inventory")}
        ><Icon name="Database" size={16} /> {t("Local catalog")}</button
      ><Icon name="ChevronRight" size={14} /><strong
        >{page === "search" ? t("Search") : t(dest[2], "item")}</strong
      >
      <span class="spacer"></span>
      {#if searchOpen}
        <form
          class="search head-search"
          role="search"
          on:submit|preventDefault={() => go("search", "", "", query)}
        >
          <Icon name="Search" />
          <input
            bind:this={searchInput}
            value={query}
            on:input={(e) => {
              if (liveSearch) q = e.currentTarget.value;
              else term = e.currentTarget.value;
            }}
            placeholder={t("Search …")}
            aria-label={t("Search catalog")}
            autocomplete="off"
          />
          <button class="plain clear-search" type="button" aria-label={t("Close search")} on:click={endSearch}
            ><Icon name="X" size={16} /></button
          >
          {#if query.trim() && (page !== "search" || sid)}
            <div class="panel suggestions">
              {#each suggestions as hit}
                <button class="plain" type="button" on:click={() => go("search", hit.data.id, "", query)}>
                  <strong>{hit.data.name}</strong><small>{label(hit.data.kind)}</small>
                    <Responsible person={hit.responsible} {t}/>
                </button>
              {/each}
              <button type="submit">{t("Show all matches")} ↵</button>
            </div>
          {/if}
        </form>
      {:else}
        <button
          bind:this={searchButton}
          class="plain"
          aria-label={t("Search")}
          title={t("Search") + " · Ctrl K"}
          on:click={beginSearch}><Icon name="Search" /></button
        >
      {/if}
      <Preferences compact />
    </div>
    <div class="wrap">
      {#if err}<p class="error">{err}</p>{/if}
      {#if sid && snap.items[sid]}
        {#key sid + ":" + snap.items[sid].level}<Detail
            showSafe={(id) => go("safe", "", id)}
            {snap}
            {rows}
            row={snap.items[sid]}
            {t}
            {label}
            edit={(r) => (edit = r)}
            {open}
            {mapObject}
            {create}
            {back}
            {refresh}
          />{/key}
      {:else}
        <div class="line title">
          <div>
            <h1>
              {page === "search" ? t("Search catalog") : t(dest[2], "item")}
            </h1>
            {#if page === "accounts"}<p>
                {t("Manage access, grants and personal tokens.")}
              </p>
            {:else if page === "inventory"}<p>
                {t("Devices, systems and services in one place.")}
              </p>
            {:else if page === "external"}<p>
                {t("Documented endpoints · no live probe")}
              </p>{/if}
          </div>
          {#if ["inventory", "projects", "runbooks", "topology"].includes(page) && me.create}
            <button
              class="primary"
              on:click={() =>
                create({ projects: "project", runbooks: "runbook", topology: "network" }[page] || "host")}
              ><Icon name="Plus" />{t("New item")}</button
            >
          {/if}
        </div>
        {#if page === "sources" && me.admin}<Sources {snap} {rows} {refresh} {open} {go} {t} />
        {:else if page === "safe"}<Safe {snap} {rows} {t} {open} initial={initialSafe} />
        {:else if page === "accounts" && me.admin}<Users {rows} {me} {t} {label} {refresh} />
        {:else if page === "schema" && me.admin}<Schema {snap} {refresh} {label} {t} />
        {:else if page === "import" && me.admin}<Import {refresh} {go} {t} />
        {:else if page === "settings"}
          <div class="duo">
            <Preferences settings />
            <form class="panel content" on:submit|preventDefault={change}>
              <h2>{t("Change password")}</h2>
              <label
                >{t("Current password")}<input
                  type="password"
                  autocomplete="current-password"
                  bind:value={current}
                  required
                /></label
              >
              <label
                >{t("New password")}<input
                  type="password"
                  autocomplete="new-password"
                  bind:value={next}
                  required
                  minlength="8"
                /></label
              >
              <small>{t("All your sessions and tokens will expire.")}</small><button
                >{t("Change password")}</button
              >
            </form>
            <section class="panel content">
              <h2>{t("Local storage")}</h2>
              <p>SurrealDB · SurrealKV</p>
              {#if me.admin}<button
                  on:click={() => {
                    wizard = true;
                    window.scrollTo(0, 0);
                  }}><Icon name="Bot" />{t("Open setup")}</button
                >{/if}
              {#if me.admin}<button on:click={backup}><Icon name="Database" />{t("Create backup")}</button
                ><small
                  >{msg ||
                    t(
                      "Includes password hashes, references and encrypted local secrets. Access tokens and schedules are disabled on restore.",
                    )}</small
                >{/if}
            </section>
            {#if me.admin}<Updates {t} />{/if}
          </div>
        {:else if page === "history"}
          {#if me.admin}<label class="inline"
              ><input
                type="checkbox"
                bind:checked={audit}
                on:change={() => setTimeout(activity, 0)}
              />Audit</label
            >{/if}
          <div class="panel content">
            <input
              type="search"
              bind:value={activityQuery}
              placeholder={t("Object, account, field or value")}
            />
            {#each events.filter((e) => [JSON.stringify(e), snap.items[e.target]?.data.name]
                .join(" ")
                .toLowerCase()
                .includes(activityQuery.toLowerCase())) as e}<details class="minor">
                <summary
                  >{fmt(new Date(e.at))} · {e.actor}
                  {e.access?.label || ""} · {e.action}
                  {e.imported ? " · Import" : ""}
                  {e.changes?.["fields.version"]
                    ? (e.changes["fields.version"].before ?? "—") +
                      " → " +
                      (e.changes["fields.version"].after ?? "—")
                    : ""} · {snap.items[e.target]?.data.name || e.detail?.name || ""}</summary
                >
                <pre>{JSON.stringify(e, null, 2)}</pre>
              </details>{:else}<p>{t("No events")}</p>{/each}
          </div>
        {:else if page === "reports"}
          <div class="duo">
            <section class="panel content">
              <h2>{t("Items by type")}</h2>
              {#each [...kinds, ...work] as k}{@const n = rows.filter((r) => r.data.kind === k).length}
                {#if n}<div class="stat">
                    <strong>{label(k)}</strong><progress value={n} max={rows.length}></progress><b>{n}</b>
                  </div>{/if}
              {/each}
            </section>
            <section class="panel content">
              <h2>{t("Needs attention")}</h2>
              {#each rows as r}
                {@const gaps = [
                  r.data.endpoints.some((e) => e.scope === "unknown") && t("Unknown scope"),
                  r.data.kind === "service" &&
                    !snap.edges.some(
                      (e) =>
                        ["documents", "operations_runbook_for", "applies_to"].includes(e.kind) &&
                        (e.from === r.data.id || e.to === r.data.id),
                    ) &&
                    t("No visible documentation"),
                  r.data.kind === "requirement" &&
                    !snap.edges.some(
                      (e) =>
                        e.kind === "evidence_for" &&
                        e.to === r.data.id &&
                        e.target_rev === r.rev &&
                        snap.items[e.from].rev === e.source_rev,
                    ) &&
                    t("Missing current evidence"),
                ].filter(Boolean)}
                {#if gaps.length}<button class="plain minor" on:click={() => open(r.data.id)}
                    >{r.data.name} · {gaps.join(", ")}</button
                  >{/if}
              {/each}
            </section>
          </div>
        {:else}
          {#if page === "topology"}
            <div class="tabs">
              <button class:active={graphMode} on:click={() => (graphMode = true)}>{t("Graph")}</button
              ><button class:active={!graphMode} on:click={() => (graphMode = false)}>{t("Sites")}</button>
            </div>
          {/if}
          {#if page === "external"}<div class="tabs">
              <button class:active={!intranet} on:click={() => (intranet = false)}>{t("Public")}</button
              ><button class:active={intranet} on:click={() => (intranet = true)}>{t("Internal")}</button>
            </div>{/if}
          {#if page === "topology" && graphMode}<Graph
              {snap}
              {rows}
              {t}
              {label}
              {open}
              bind:settings={graphSettings}
              initial={snap.items[graphStart] ? graphStart : ""}
            />
          {:else}
            {#if page === "inventory"}
              {#key me.id}<InventoryCards
                  uid={me.id}
                  {rows}
                  {t}
                  {label}
                  bind:selected={inventoryTypes}
                />{/key}
            {/if}
            <div class="tools">
              {#if !["inventory", "search"].includes(page)}
                <div class="search">
                  <Icon name="Search" /><input placeholder={t("Search …")} bind:value={q} />
                </div>
              {/if}
              {#if page === "external"}
                <select aria-label={t("Protocol")} bind:value={scheme}
                  ><option value="">{t("Protocol")}</option
                  >{#each new Set( [...schemes, ...rows.flatMap( (r) => r.data.endpoints.map( (e) => protocol(e.uri), ), )], ) as p}<option
                      value={p}>{p.toUpperCase()}</option
                    >{/each}</select
                >
                <input
                  aria-label="Port"
                  type="number"
                  placeholder="Port"
                  min="1"
                  max="65535"
                  bind:value={port}
                />
              {:else if page === "inventory"}
                <InventoryTypes {t} {label} bind:selected={inventoryTypes} />
              {:else if page === "projects"}
                <select aria-label={t("Filter by tag")} bind:value={projectTag}>
                  <option value="">{t("All tags")}</option>
                  {#each [...new Set(rows
                        .filter((r) => r.data.kind === "project")
                        .flatMap((r) => r.data.tags))].sort() as tag}<option value={tag}>{tag}</option>{/each}
                </select>
              {:else if page === "runbooks"}<select bind:value={kind} aria-label={t("Type")}
                  ><option value="">{t("All types")}</option
                  >{#each ["runbook", "document", "page", "research"] as k}<option value={k}
                      >{label(k)}</option
                    >{/each}</select
                >
              {:else}
                <select aria-label={t("Type")} bind:value={kind}
                  ><option value="">{t("All types")}</option>
                  {#each [...kinds, ...work] as k}<option value={k}>{label(k)}</option>{/each}</select
                >
              {/if}
              {#if page === "inventory"}
                <select aria-label={t("Runtime state")} bind:value={runtime}>
                  <option value="">{t("Runtime state")}</option>
                  {#each states as k}<option value={k}>{label(k)}</option>{/each}
                </select>
              {:else}
                <select aria-label="Status" bind:value={status}
                  ><option value="">{t("Status")}</option
                  >{#each page === "projects" ? [...new Set([...projectStates, ...rows
                            .filter((r) => r.data.kind === "project")
                            .map((r) => r.data.status)
                            .filter(Boolean)])] : ["active", "open", "draft", "maintenance", "done", "archived"] as k}<option
                      value={k}>{label(k)}</option
                    >{/each}</select
                >
              {/if}
              {#if q || kind || projectTag || inventoryTypes.length || status || scheme || port || computeType || runtime || tech || execution}<button
                  aria-label={t("Reset")}
                  on:click={() => {
                    q = "";
                    kind = "";
                    inventoryTypes = [];
                    projectTag = "";
                    status = "";
                    port = "";
                    scheme = computeType = runtime = tech = execution = "";
                    recursive = false;
                  }}><Icon name="X" /></button
                >{/if}
            </div>
            {#if page === "inventory"}
              <details class="compute-filter" bind:open={filterOpen}>
                <summary>{t("Compute filters")} · {listing.length}</summary>
                <div class="compute-controls">
                  <label
                    >{t("Compute type")}<select bind:value={computeType}
                      ><option value="">{t("All types")}</option>{#each types as k}<option value={k}
                          >{label(k)}</option
                        >{/each}</select
                    ></label
                  >
                  <label
                    >{t("Technology")}<select bind:value={tech}
                      ><option value="">—</option>{#each [...new Set(rows
                            .map((r) => r.compute?.technology)
                            .filter(Boolean))].sort() as k}<option value={k}>{k}</option>{/each}</select
                    ></label
                  >
                  <label
                    >{t("Special marking")}<select bind:value={status}
                      ><option value="">—</option>{#each ["maintenance", "archived"] as k}<option value={k}
                          >{label(k)}</option
                        >{/each}</select
                    ></label
                  >
                  <label
                    >{t("Execution host")}<select bind:value={execution}
                      ><option value="">—</option
                      >{#each rows.filter((r) => ["host", "system"].includes(r.data.kind)) as r}<option
                          value={r.data.id}>{r.data.name} · {r.data.id}</option
                        >{/each}</select
                    ></label
                  >
                  <label class="inline"
                    ><input type="checkbox" bind:checked={recursive} />{t("Include nested workloads")}</label
                  >
                </div>
              </details>
            {/if}
            {#if page === "topology"}
              <div class="topology">
                {#each [null, ...rows.filter((r) => r.data.kind === "site")] as site}
                  {@const members = filtered.filter(
                    (r) => r.data.kind !== "site" && siteOf(r, snap) === site?.data.id,
                  )}
                  {#if members.length || site}<section class="panel content">
                      <h3><Icon name="MapPin" />{site?.data.name || t("Unassigned")}</h3>
                      {#if site}<button class="plain" on:click={() => open(site.data.id)}
                          >{t("Open site")}</button
                        >{/if}
                      {#each members as r}<div class="minor">
                          <button class="plain" on:click={() => open(r.data.id)}
                            ><Icon name={icon[r.data.kind]} />{r.data.name}</button
                          >
                          <small>{snap.items[r.data.parent]?.data.name || ""}</small>
                          {#each snap.edges.filter((l) => l.from === r.data.id || l.to === r.data.id) as l}
                            {@const other = l.from === r.data.id ? l.to : l.from}
                            <button class="plain small" on:click={() => open(other)}
                              >{l.from === r.data.id ? "→" : "←"}
                              {l.kind}
                              {l.prefix} · {snap.items[other].data.name}</button
                            >{/each}
                        </div>{/each}
                    </section>{/if}{/each}
              </div>
            {:else}
              <section class="panel list" class:endpointlist={page === "external"}>
                <div class="itemrow headings">
                  <span>Name · {listing.length}</span><span
                    >{page === "external" ? t("Address") : t("Type")}</span
                  ><span
                    >{page === "monitor"
                      ? "Monitor"
                      : page === "external"
                        ? t("Access type")
                        : "Status"}</span
                  ><span>{t("Modified")}</span><span></span>
                </div>
                {#each listing as row}
                  {@const d = row.data}
                  <button
                    class="row itemrow"
                    data-item={d.id + (row.ep?.id || "")}
                    on:click={() => open(d.id)}
                  >
                    <span class="identity"
                      ><b class="tile" class:purple={d.kind === "service"}
                        ><Icon name={icon[d.kind]} size={19} /></b
                      ><span
                        ><strong>{d.name}</strong>{#if page === "inventory"}<small class="compact-type"
                            >{label(row.compute?.type || d.kind)}</small
                          >{/if}<small
                          >{row.ep || d.kind === "project"
                            ? [d.fields.summary, ...d.tags].filter(Boolean).join(" · ")
                            : d.fields.address ||
                              snap.items[d.parent]?.data.name ||
                              d.tags.join(" · ")}</small>
                        <Responsible person={row.responsible} {t}/></span
                      ></span
                    >
                    <span
                      >{row.ep?.uri || label(row.compute?.type || d.kind)}{#if row.ep}<small
                          class="compact-type">{endpointType(row.ep)}</small
                        ><small
                          >{[
                            ...snap.edges
                              .filter((l) => l.kind === "runs_on" && l.from === d.id)
                              .map((l) => snap.items[l.to].data.name),
                            ...snap.edges
                              .filter((l) => l.kind === "hosts" && l.to === d.id)
                              .map((l) => snap.items[l.from].data.name),
                          ]
                            .filter(Boolean)
                            .join(" · ")}</small
                        >{/if}</span
                    >
                    <span
                      >{#if page === "monitor"}{label(row.observations?.monitor?.state) || "—"}<small
                          >{[d.fields.version, row.observations?.release_url?.version]
                            .filter(Boolean)
                            .join(" → ")}</small
                        >
                      {:else if row.ep}<span class="badge">{endpointType(row.ep)}</span><small
                          >{label(row.ep.scope)}</small
                        >
                      {:else if row.compute}
                        {#if inventoryStatus(row, label)}<span
                            class="badge"
                            class:good={["online", "running"].includes(row.compute.state) &&
                              (!row.compute.freshness || row.compute.freshness === "observed")}
                            >{inventoryStatus(row, label)}</span
                          >{/if}
                        {#if row.compute.freshness && row.compute.freshness !== "observed"}<small
                            >{row.compute.freshness === "paused" ? t("Sync paused") : label(row.compute.freshness)}</small
                          >{/if}
                      {:else if d.status !== "active" || !inventoryKinds.includes(d.kind)}<span class="badge"
                          >{label(d.status) || "—"}</span
                        >
                      {:else}—{/if}</span
                    >
                    <span class="muted">{fmt(new Date(row.modified))}</span><Icon
                      name="ChevronRight"
                      size={16}
                    /></button
                  >
                {:else}
                  <div class="empty">
                    <b class="tile large"><Icon name={rows.length ? "Search" : "Boxes"} size={29} /></b>
                    <h2>
                      {rows.length ? t("No matches") : t("Your catalog is empty")}
                    </h2>
                    {#if !rows.length && me.admin}<p>
                        {t("Create an item or preview an example import.")}
                      </p>
                      <button on:click={() => go("import")}><Icon name="Upload" />{t("Open import")}</button
                      >{/if}
                  </div>{/each}
              </section>
            {/if}
          {/if}
        {/if}
      {/if}
    </div>
  </main>
  {#if edit}<Editor
      {snap}
      definitions={snap.definitions}
      {edit}
      {rows}
      {t}
      {label}
      {close}
      {saved}
      admin={me.admin}
    />{/if}
{/if}
