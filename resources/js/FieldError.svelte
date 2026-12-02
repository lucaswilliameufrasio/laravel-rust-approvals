<script lang="ts">
  let { field, error }: { field: string; error?: string | string[] } = $props();
</script>

{#if error}
  <p class="error" id={'error-' + field} role="alert">{Array.isArray(error) ? error[0] : error}</p>
{/if}
