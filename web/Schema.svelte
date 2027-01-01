<script>
  import Icon from "./Icon.svelte";
  import { api, problem, kinds, work } from "./api.js";
  export let snap, t, label, refresh;
  const empty = () => ({
    key: "x_",
    label: "",
    help: "",
    kind: "device",
    role: "",
    widget: "text",
    choices: [],
    required: false,
    rev: 0,
  });
  let draft = null,
    options = "",
    result = null,
    err = "",
    busy = false,
    done = "";
  function open(d = empty()) {
    draft = structuredClone(d);
    options = d.choices.join(", ");
    result = null;
    err = "";
    done = "";
  }
  function preset() {
    open({
      ...empty(),
      label: "VLANs",
      key: "x_vlans",
      kind: "hardware",
      role: "Switch",
      help: t("VLAN IDs, e.g. 10, 20, 30-34"),
      widget: "vlans",
    });
  }
  async function submit() {
    busy = true;
    err = "";
    try {
      const field = {
        ...draft,
        choices:
          draft.widget === "select"
            ? options
                .split(",")
                .map((x) => x.trim())
                .filter(Boolean)
            : [],
      };
      const reply = await api("define_field", { field, preview: !result, plan: result?.plan });
      if (!result) result = reply;
      else {
        await refresh();
        done = field.label + " · " + t("Field saved");
        draft = null;
        result = null;
      }
    } catch (e) {
      err = problem(e, t);
      result = null;
    } finally {
      busy = false;
    }
  }
</script>

<div class="duo">
  <section class="panel content">
    <h2>{t("Custom fields")}</h2>
    <p>
      {t("Define once for matching forms, details, imports and agent queries.")}
    </p>
    <div class="chips">
      <button class="primary" on:click={() => open()}><Icon name="Plus" />{t("New field")}</button>
      {#if !snap.definitions.x_vlans}<button on:click={preset}
          ><Icon name="Network" />{t("Switch VLANs")}</button
        >{/if}
    </div>
    {#if done}<div class="success">{done}</div>{/if}
    {#each Object.values(snap.definitions) as d}
      <button class="line plain minor" on:click={() => open(d)}
        ><span
          ><strong>{d.label}</strong> · {label(d.kind)}
          {d.role} <small>{d.key} · {d.widget} · v{d.rev}</small></span
        ><Icon name="Pencil" /></button
      >
    {/each}
  </section>
  {#if draft}
    <form class="panel content" on:submit|preventDefault={submit} on:input={() => (result = null)}>
      <h2>{draft.rev ? t("Edit field") : t("Define field")}</h2>
      <label>{t("Label")}<input required bind:value={draft.label} /></label>
      <label
        >{t("Field key")}<input
          required
          disabled={!!draft.rev}
          bind:value={draft.key}
          pattern="x_[a-z0-9_]+"
        /></label
      >
      <label
        >{t("Object type")}<select disabled={!!draft.rev} bind:value={draft.kind}
          >{#each ["hardware", ...kinds, ...work] as k}<option value={k}>{label(k)}</option>{/each}</select
        ></label
      >
      <label
        >{t("Only for role (optional)")}<input
          placeholder="Switch"
          disabled={!!draft.rev}
          bind:value={draft.role}
        /></label
      >
      <label
        >{t("Field type")}<select disabled={!!draft.rev} bind:value={draft.widget}>
          {#each [["text", "Text"], ["integer", "Integer"], ["select", "Selection"], ["boolean", "Yes / No"], ["vlans", "VLAN list"], ["ipv4", "IPv4"], ["cidr", "IP prefix"], ["url", "Web address"]] as k}<option
              value={k[0]}>{t(k[1], "k")}</option
            >{/each}
        </select></label
      >
      {#if draft.widget === "select"}<label
          >{t("Comma-separated options")}<input required bind:value={options} /></label
        >{/if}
      <label>{t("Help")}<input bind:value={draft.help} /></label>
      <label class="inline"
        ><input type="checkbox" bind:checked={draft.required} />{t("Required field")}</label
      >
      {#if result}
        <div class="notice">
          {result.visible}
          {t("matching items. Existing values remain unchanged.")}
        </div>
      {/if}
      {#if err}<div class="error">{err}</div>{/if}
      <button class="primary" disabled={busy}>{result ? t("Save definition") : t("Preview impact")}</button>
    </form>
  {:else}<section class="panel content">
      <h3>{t("Example · Switch")}</h3>
      <p>
        {t(
          "Choose the Switch VLANs template. Set the role of a device or network to Switch. The VLAN list appears automatically.",
        )}
      </p>
      <small>{t("Field labels and help are catalog metadata. Do not enter secrets.")}</small>
    </section>
  {/if}
</div>
