<script>
  import { formatTime } from "./preferences.js";
  import { onMount, onDestroy } from "svelte";
  import { api, problem } from "./api.js";
  import Icon from "./Icon.svelte";
  export let snap,
    rows,
    t,
    open,
    initial = "";
  let filterId = initial,
    areaDraft = null,
    state = null,
    people = [],
    error = "",
    busy = false,
    passphrase = "",
    repeat = "",
    value = "",
    edit = null,
    revealed = "",
    timer,
    query = "",
    show = false;
  const own = snap.me.id;
  async function load() {
    state = await api("safe", { mode: "list" });
    if (snap.me.admin) people = (await api("accounts")).filter((p) => p.active);
  }
  function clear() {
    clearTimeout(timer);
    revealed = "";
    value = "";
    show = false;
    passphrase = "";
    repeat = "";
  }
  $: grouped = rows
    .map(({ data: d }) => ({
      d,
      entries: (state?.entries || [])
        .filter(
          (e) =>
            e.id === d.id &&
            (!filterId || filterId === d.id) &&
            [e.label, d.name, e.principal].join(" ").toLowerCase().includes(query.toLowerCase()),
        )
        .sort((a, b) => a.principal.localeCompare(b.principal) || a.label.localeCompare(b.label)),
    }))
    .filter((g) => g.entries.length);
  function areaForm(a) {
    clear();
    edit = null;
    areaDraft = a ? structuredClone(a) : { area: "", rev: 0, name: "", members: { [own]: "write" } };
  }
  function begin(e = null, copy = false) {
    clear();
    error = "";
    areaDraft = null;
    edit = e
      ? {
          entry: copy ? "" : e.entry,
          id: e.id,
          label: copy ? "" : e.label,
          rev: copy ? 0 : e.rev,
          area: e.area,
          principal: people.find((p) => p.name === e.principal)?.id || own,
        }
      : { entry: "", rev: 0, label: "", id: filterId, area: "", principal: own };
  }
  async function act(mode, args = {}) {
    busy = true;
    error = "";
    try {
      const r = await api("safe", { mode, ...args });
      clear();
      edit = null;
      areaDraft = null;
      if (mode === "read") {
        revealed = args.entry;
        value = r.value;
        timer = setTimeout(clear, 30000);
      }
      await load();
    } catch (e) {
      error = problem(e, t);
      clear();
    } finally {
      busy = false;
    }
  }
  onMount(() => {
    load().catch((e) => (error = problem(e, t)));
  });
  onDestroy(clear);
</script>

{#if error}<p class="error">{error}</p>{/if}
{#if state}
  <div class="duo">
    <div class="stack">
      <section class="panel content">
        <div class="line">
          <strong
            ><Icon name="LockKeyhole" />
            {state.locked ? t("Locked") : t("Unlocked")}</strong
          >
          {#if !state.locked && snap.me.admin}<button disabled={busy} on:click={() => act("lock")}
              >{t("Lock now")}</button
            >{/if}
        </div>
        {#if state.locked && snap.me.admin}
          <form
            class="stack"
            on:submit|preventDefault={() => act(state.initialized ? "unlock" : "initialize", { passphrase })}
          >
            {#if !state.initialized}<p>
                {t(
                  "Use a separate passphrase of at least 16 characters. Keep it separately. Backups also require this passphrase.",
                )}
              </p>{/if}
            <label
              >{t("Passphrase")}<input
                type="password"
                autocomplete="off"
                required
                minlength="16"
                bind:value={passphrase}
              /></label
            >
            {#if !state.initialized}<label
                >{t("Repeat passphrase")}<input
                  type="password"
                  autocomplete="off"
                  required
                  bind:value={repeat}
                /></label
              >{/if}
            <button class="primary" disabled={busy || (!state.initialized && passphrase !== repeat)}
              >{state.initialized ? t("Unlock") : t("Initialize safe")}</button
            >
          </form>
        {:else if state.locked}<p>
            {t("An administrator must unlock the safe.")}
          </p>
        {:else}<small
            >{t(
              "Remains available for authorized accounts until locked or restarted. Logging out does not lock the safe.",
            )}</small
          >{/if}
      </section>
      <section class="panel content">
        <div class="line">
          <h3>{t("My entries")}</h3>
          {#if rows.length}<button disabled={busy || state.locked} on:click={() => begin()}
              ><Icon name="Plus" />{t("Store credential")}</button
            >{/if}
        </div>
        <select aria-label={t("Object filter")} bind:value={filterId} on:change={clear}
          ><option value="">{t("All objects")}</option>{#each rows as row}<option value={row.data.id}
              >{row.data.name}</option
            >{/each}</select
        >
        <input type="search" placeholder={t("Object, label, account")} bind:value={query} />
        {#each grouped as group}
          <div class="line">
            <button class="plain" on:click={() => open(group.d.id)}
              ><Icon name="KeyRound" />{group.d.name}</button
            ><small>{group.entries.length}</small>
          </div>
          {#each group.entries as e, j}
            {#if j === 0 || group.entries[j - 1].principal !== e.principal}
              <div class="line">
                <strong>{e.principal} {e.area ? " · " + t("Shared") : ""}</strong>
                {#if !state.locked && e.editable}<button
                    aria-label={t("Add another for ") + e.principal}
                    on:click={() => begin(e, true)}><Icon name="Plus" /></button
                  >{/if}
              </div>{/if}
            <div class="minor">
              <strong>{e.label}</strong>

              <small>v{e.rev} · {$formatTime(e.changed)} · {t("Managed by")} {e.manager}</small>
              {#if revealed === e.entry}
                <textarea readonly rows="3" {value}></textarea>
                <button on:click={clear}>{t("Hide")}</button>
              {:else if !state.locked}
                <div class="chips">
                  <button disabled={busy} on:click={() => act("read", { entry: e.entry, id: e.id })}
                    >{t("Show for 30 s")}</button
                  >
                  {#if e.editable}<button disabled={busy} on:click={() => begin(e)}>{t("Replace")}</button>
                    <button
                      disabled={busy}
                      class="plain danger"
                      on:click={() => {
                        if (confirm(t("Delete this entry?")))
                          act("delete", { entry: e.entry, id: e.id, rev: e.rev, confirmed: true });
                      }}>{t("Delete")}</button
                    >{/if}
                </div>
              {/if}
            </div>
          {/each}
        {:else}<small>{t("No matching entries.")}</small>{/each}
      </section>
    </div>
    <aside class="stack">
      {#if snap.me.admin}
        <section class="panel content">
          <div class="line">
            <h3>{t("Shared areas")}</h3>
            <button on:click={() => areaForm(null)}>{t("New area")}</button>
          </div>
          <small
            >{t(
              "One entry per secret. Members also need object access. Changes take effect on the next request.",
            )}</small
          >
          {#each state.areas as a}<button class="minor plain" on:click={() => areaForm(a)}
              >{a.name} · {Object.keys(a.members).length}<Icon name="Pencil" /></button
            >{/each}
          {#if areaDraft}
            <form
              class="stack"
              on:submit|preventDefault={() =>
                act("area", {
                  area: areaDraft.area,
                  rev: areaDraft.rev,
                  name: areaDraft.name,
                  members: Object.fromEntries(Object.entries(areaDraft.members).filter(([, v]) => v)),
                })}
            >
              <label>{t("Area name")}<input required maxlength="90" bind:value={areaDraft.name} /></label>
              <small>{t("Keep at least one writer. Grants cover every entry in this area.")}</small>
              {#each people as u}
                <label
                  >{u.name}<select
                    aria-label={u.name}
                    value={areaDraft.members[u.id] || ""}
                    on:change={(e) => (areaDraft.members[u.id] = e.currentTarget.value)}
                    ><option value="">{t("No access")}</option><option value="read">{t("Read")}</option
                    ><option value="write">{t("Read and write")}</option></select
                  ></label
                >
              {/each}
              <button class="primary" disabled={busy}>{t("Save area")}</button>
              <button type="button" on:click={() => (areaDraft = null)}>{t("Cancel")}</button>
            </form>
          {/if}
        </section>
      {/if}
      {#if edit && !state.locked}
        <form class="panel content" on:submit|preventDefault={() => act("write", { ...edit, value })}>
          <h3>
            {edit.entry ? t("Replace credential") : t("New safe entry")}
          </h3>
          <label
            >{t("Target object")}<select required disabled={!!edit.entry} bind:value={edit.id}
              ><option value="">{t("Select an option")}</option>{#each rows as r}<option value={r.data.id}
                  >{r.data.name}</option
                >{/each}</select
            ></label
          >
          <label
            >{t("Wallet")}<select disabled={!!edit.entry} bind:value={edit.area}
              ><option value="">{t("Personal")}</option
              >{#each state.areas.filter((a) => a.right === "write") as a}<option value={a.area}
                  >{a.name}</option
                >{/each}</select
            ></label
          >
          {#if snap.me.admin && !edit.area}<label
              >{t("Assign to")}<select disabled={!!edit.entry} bind:value={edit.principal}
                >{#each people.filter((u) => u.personal) as u}<option value={u.id}>{u.name} · {u.kind}</option
                  >{/each}</select
              ></label
            >{/if}
          <label>{t("Label")}<input required maxlength="90" bind:value={edit.label} /></label>
          <small>{t("Labels and assignments are metadata. Only the following value is encrypted.")}</small>
          <label
            >{t("New protected value")}{#if show}<textarea
                required
                rows="5"
                autocomplete="off"
                spellcheck="false"
                bind:value
              ></textarea>{:else}<input
                required
                type="password"
                autocomplete="new-password"
                bind:value
              />{/if}</label
          >
          <label class="inline"
            ><input type="checkbox" bind:checked={show} />{t("Edit multiline value in plain text")}</label
          >
          {#if edit.area}<small>{t("All authorized area members can use this value.")}</small>{:else}<small
              >{t(
                "You can manage and read this entry. The assigned account needs read access to the object and an enabled token for API access.",
              )}</small
            >{/if}
          <div class="chips">
            <button class="primary" disabled={busy}>{t("Save encrypted")}</button><button
              type="button"
              on:click={() => {
                clear();
                edit = null;
              }}>{t("Cancel")}</button
            >
          </div>
        </form>
      {:else}
        <section class="panel content">
          <h3>{t("Agent credentials")}</h3>
          <p>
            {t(
              "Grant read access on the object, enable local safe access when issuing a token, then assign the new entry to the agent.",
            )}
          </p>
          <small
            >{t(
              "You can link existing credentials in Vaultwarden, OpenBao or another store directly from the object.",
            )}</small
          >
        </section>
      {/if}
    </aside>
  </div>
{/if}
