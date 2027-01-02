<script>
  import Icon from "./Icon.svelte";
  import Fold from "./Fold.svelte";
  export let rows, grants, role, t, label;
  const levels = ["read", "comment", "edit", "manage"];
  const included = { scoped: 0, reader: 1, editor: 3, admin: 4 };
  $: extra = levels.slice(included[role]);
  $: parents = new Map(rows.map(({ data }) => [data.id, data.parent]));
  function affected({ target, tree }, { id }, parents) {
    while (id) {
      if (id === target) return true;
      if (!tree) break;
      id = parents.get(id);
    }
    return false;
  }
  $: matches = grants.map((grant) => rows.filter(({ data }) => affected(grant, data, parents)));
  $: count = new Set(matches.flat()).size;
</script>

{#if role !== "admin" || grants.length}
  <Fold
    title={role === "scoped" ? t("Object access") : t("Extra object permissions")}
    expanded={role === "scoped" || grants.length > 0}
    hint={String(grants.length)}
  >
    <small>
      {#if role === "scoped"}
        {t("Select an object and its permission. Include descendants to cover current and future children.")}
      {:else if role === "reader"}
        {t("Add commenting or editing on specific objects. All other objects stay readable.")}
      {:else if role === "editor"}
        {t("Editors can already edit every object. Only Manage adds access.")}
      {:else}
        {t("Administrators already manage all objects. These grants remain if the role changes.")}
      {/if}
    </small>
    {#each grants as g, j}
      <div class="subpanel">
        <label>
          {t("Target")}
          <select required bind:value={g.target}>
            <option value="">{t("Select object")}</option>
            {#each rows as r}<option value={r.data.id}>{r.data.name} · {r.data.id}</option>{/each}
          </select>
        </label>
        <div class="line">
          <select aria-label={t("Level")} bind:value={g.level}>
            {#each levels.filter((p) => extra.includes(p) || p === g.level) as p}
              <option value={p}>{label(p)}</option>
            {/each}
          </select>
          <button
            type="button"
            aria-label={t("Remove")}
            on:click={() => (grants = grants.filter((_, k) => k !== j))}
          >
            <Icon name="Trash2" />
          </button>
        </div>
        {#if !extra.includes(g.level)}
          <small>{t("Already included in this role. A grant cannot limit the role.")}</small>
        {:else if g.level === "manage"}
          <small>{t("Manage also shows who has credential references. The secrets stay protected.")}</small>
        {/if}
        <label class="inline">
          <input type="checkbox" bind:checked={g.tree} />{t("Include descendants")}
        </label>
        {#if g.target}
          <small class="targets">{matches[j].map((r) => r.data.name).join(" · ")}</small>
        {/if}
      </div>
    {/each}
    {#if extra.length}
      <div class="line">
        <small>{t("Objects in these grants")} · {count} / {rows.length}</small>
        <button
          type="button"
          on:click={() => (grants = [...grants, { target: "", level: extra[0], tree: false }])}
        >
          <Icon name="Plus" />{t("Grant")}
        </button>
      </div>
    {/if}
  </Fold>
{/if}

<style>
  .targets {
    max-height: 6rem;
    overflow: auto;
    overflow-wrap: anywhere;
  }
</style>
