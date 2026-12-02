<script lang="ts">
  import { Link, usePage } from '@inertiajs/svelte';
  import type { Snippet } from 'svelte';

  let { children }: { children: Snippet } = $props();
  const page = usePage<{ user: { name: string; role: string } | null }>();
</script>

<a class="skip" href="#conteudo">Pular para o conteúdo</a>
<header class="bar">
  <div class="wrap bar-inner">
    <Link class="brand" href="/approvals" aria-label="Gate: solicitações">
      <svg width="27" height="27" viewBox="0 0 27 27" fill="none" aria-hidden="true">
        <path d="M3 24V3h21v8M24 17v7H9V9h9v5h9" stroke="currentColor" stroke-width="2.5"/>
      </svg>
      Gate<span> / Aprovações de deploy</span>
    </Link>
    {#if page.props.user}
      <div class="identity">
        <span>{page.props.user.name}</span>
        <Link class="exit" href="/logout" method="post" as="button">Sair</Link>
      </div>
    {/if}
  </div>
</header>
<main id="conteudo" class="wrap">
  {@render children()}
</main>
<footer class="wrap footer">
  <span>Gate</span><span>Ambiente de demonstração · Deploy simulado</span>
</footer>
