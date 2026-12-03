<script lang="ts">
  import { Link } from '@inertiajs/svelte';
  import Shell from '../Shell.svelte';

  let { status, error }: { status?: number; error?: { status: number } } = $props();
  const code = $derived(status ?? error?.status ?? 500);
  const messages: Record<number, string> = {
    403: 'Você não tem permissão para executar esta ação.',
    404: 'Não encontramos essa página ou solicitação.',
    419: 'Sua sessão expirou. Entre novamente para continuar.',
    429: 'Muitas tentativas. Aguarde um minuto e tente novamente.',
  };
</script>

<svelte:head><title>{code} | Gate</title></svelte:head>
<Shell>
  <section class="panel empty error-page">
    <span class="identifier">{code}</span>
    <h1>{messages[code] ?? 'Não foi possível concluir a operação.'}</h1>
    <Link class="button primary" href="/approvals">Voltar às solicitações</Link>
  </section>
</Shell>
