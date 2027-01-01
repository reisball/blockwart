<script>
  import Icon from "./Icon.svelte";
  import { tick } from "svelte";
  export let title,
    expanded = false,
    hint = "";
  function revealInvalid(node) {
    async function reveal(e) {
      if (expanded) return;
      expanded = true;
      const field = e.target;
      await tick();
      if (node.closest("form").querySelector(":invalid") === field) {
        field.focus({ preventScroll: true });
        field.scrollIntoView({ block: "center" });
      }
    }
    node.addEventListener("invalid", reveal, true);
    return {
      destroy() {
        node.removeEventListener("invalid", reveal, true);
      },
    };
  }
</script>

<div class="disclosure">
  <button
    type="button"
    class="plain"
    aria-label={title}
    aria-expanded={expanded}
    on:click={() => (expanded = !expanded)}
  >
    <strong>{title}</strong><small>{hint}</small><i class:turned={expanded}
      ><Icon name="ChevronRight" size={16} /></i
    >
  </button>
  <div class="fold" class:expanded inert={!expanded} use:revealInvalid>
    <div><div class="stack"><slot /></div></div>
  </div>
</div>

<style>
  .disclosure {
    border: 1px solid var(--line);
    border-radius: 11px;
    min-width: 0;
  }
  .disclosure > button {
    width: 100%;
    display: flex;
    justify-content: space-between;
    padding: 12px 14px;
    text-align: left;
  }
  .disclosure > button small {
    margin-left: auto;
    max-width: 45%;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  i {
    display: flex;
    transition: transform var(--motion);
  }
  i.turned {
    transform: rotate(90deg);
  }
  .stack {
    padding: 4px 14px 16px;
  }
</style>
