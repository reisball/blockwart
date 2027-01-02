<script>
  export let person,
    t,
    detail = false;
</script>

{#if person}
  <small data-responsible>
    {t("Responsible")} · {#if person.ambiguous}{t("Conflicting assignments")}{:else}<b>{person.name}</b>
      {#if detail}
        · {person.kind === "agent" ? t("Agent") : t("Person")}{/if}
      {#if person.inherited}
        · {t("Inherited")}{/if}
      {#if !person.active}
        · {t("Inactive account")}{/if}
    {/if}
  </small>
{/if}

<style>
  small {
    display: block;
    overflow-wrap: anywhere;
    white-space: normal;
  }
  b {
    color: var(--ink);
    font-weight: 600;
  }
</style>
