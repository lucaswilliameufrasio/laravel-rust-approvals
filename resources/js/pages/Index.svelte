<script lang="ts">
  import { Link } from '@inertiajs/svelte';
  import Shell from '../Shell.svelte';
  import { dateTime, labels, statuses, type Approval, type Status } from '../approval';

  let { approvals, status, next }: {
    approvals: Approval[];
    status: Status | null;
    next: number | null;
  } = $props();
</script>

<svelte:head><title>Solicitações | Gate</title></svelte:head>
<Shell>
  <div class="heading">
    <div>
      <h1>Solicitações</h1>
      <p>Consulte os deploys que você solicitou ou está encarregado de revisar.</p>
    </div>
    <Link class="button primary" href="/approvals/new">Nova solicitação</Link>
  </div>
  <nav class="filters" aria-label="Filtrar por estado">
    <Link href="/approvals" aria-current={!status ? 'page' : undefined}>Todas</Link>
    {#each Object.entries(statuses) as [key, label] (key)}
      <Link href={'/approvals?status=' + key} aria-current={status === key ? 'page' : undefined}>{label}</Link>
    {/each}
  </nav>
  <section class="panel queue" aria-label="Fila de solicitações">
    {#if approvals.length === 0}
      <div class="empty">
        <h2>{status ? 'Nenhuma solicitação nesse estado' : 'Nenhuma solicitação nesta página'}</h2>
        <p>{status ? 'Veja todas as solicitações ou escolha outro estado.' : 'Inicie um pedido ou volte à lista completa.'}</p>
        <Link class="button" href={status ? '/approvals' : '/approvals/new'}>{status ? 'Ver todas' : 'Nova solicitação'}</Link>
      </div>
    {:else}
      <ul class="rows">
        {#each approvals as approval (approval.id)}
          <li>
            <Link class="queue-row" href={'/approvals/' + approval.id} prefetch="hover">
              <span class="identifier">#{approval.id}</span>
              <span><strong>{labels[approval.service]}</strong><small>{approval.version} · {labels[approval.environment]}</small></span>
              <span class="row-date">{dateTime(approval.requested_at)}</span>
              <span class={'pill ' + approval.status}>{statuses[approval.status]}</span>
            </Link>
          </li>
        {/each}
      </ul>
    {/if}
  </section>
  {#if next}
    <div class="pager">
      <Link class="button" href={'/approvals?before=' + next + (status ? '&status=' + status : '')}>Mais antigas</Link>
    </div>
  {/if}
</Shell>
