<script lang="ts">
  import { Link, router, useForm } from '@inertiajs/svelte';
  import { dateTime, labels, statuses, type Approval, type ApprovalEvent } from '../approval';
  import FieldError from '../FieldError.svelte';
  import Shell from '../Shell.svelte';

  let { approval, events, requester, approver, deployed_at, workflow_status, can_decide, conflict, decision_key }: {
    approval: Approval;
    events: ApprovalEvent[];
    requester: string;
    approver: string;
    deployed_at: number | null;
    workflow_status: string | null;
    can_decide: boolean;
    conflict: boolean;
    decision_key: string;
  } = $props();
  const form = useForm({ outcome: '', reason: '', get decision_key() { return decision_key; } });

  const deployLabel = $derived(
    deployed_at ? 'Deploy registrado' :
      workflow_status === 'failed' ? 'Execução com falha' :
        approval.status === 'approved' ? 'Deploy na fila' :
          approval.status === 'pending' ? 'Aguardando decisão' : 'Sem deploy',
  );

  $effect(() => {
    const awaitingDecision = approval.status === 'pending';
    const awaitingDeploy = approval.status === 'approved' && !deployed_at && workflow_status !== 'failed';
    if (!awaitingDecision && !awaitingDeploy) {
      return;
    }

    let refreshing = false;
    const refresh = window.setInterval(() => {
      if (refreshing || form.processing || document.hidden) {
        return;
      }
      refreshing = true;
      router.reload({
        only: ['approval', 'events', 'deployed_at', 'workflow_status', 'can_decide'],
        onFinish: () => { refreshing = false; },
      });
    }, awaitingDeploy ? 500 : 4000);
    return () => window.clearInterval(refresh);
  });

  function submit(event: SubmitEvent) {
    event.preventDefault();
    form.post(`/approvals/${approval.id}/decision`, { preserveScroll: true });
  }

  function actorName(id: number | null) {
    if (id === approval.requester_id) {
      return requester;
    }
    if (id === approval.approver_id) {
      return approver;
    }
    return 'Sistema';
  }
</script>

<svelte:head><title>Solicitação #{approval.id} | Gate</title></svelte:head>
<Shell>
  <Link class="back" href="/approvals">‹ Solicitações</Link>
  <div class="heading">
    <div>
      <span class="identifier">Solicitação #{approval.id}</span>
      <h1>{labels[approval.service]} <span class="version">{approval.version}</span></h1>
      <p>{labels[approval.environment]} · {requester}</p>
    </div>
    <span aria-live="polite" class={'pill ' + approval.status}>{statuses[approval.status]}</span>
  </div>

  {#if conflict}
    <p class="notice" role="alert">A decisão não foi aplicada. Confira o estado atual abaixo.</p>
  {/if}

  <ol class="release-track tracking" aria-label="Etapas do deploy">
    <li>Solicitação <strong>Registrada</strong></li>
    <li>Revisão <strong>{statuses[approval.status]}</strong></li>
    <li>Resultado <strong>{deployLabel}</strong></li>
  </ol>

  <div class="detail-grid">
    <div class="stack">
      <section class="panel inset">
        <h2>Justificativa</h2>
        <p class="prose">{approval.justification}</p>
        <dl class="facts">
          <div><dt>Aprovador</dt><dd>{approver}</dd></div>
          <div><dt>Prazo da decisão</dt><dd>{dateTime(approval.deadline)}</dd></div>
        </dl>
      </section>
      <section class="panel inset">
        <h2>Histórico</h2>
        <ol class="timeline">
          {#each events as event (event.id)}
            <li>
              <div><strong>{event.kind === 'created' ? 'Solicitação criada' : statuses[event.kind]}</strong>
                <small>{actorName(event.actor_id)} · {dateTime(event.occurred_at)}</small></div>
              {#if event.reason}<p class="prose">{event.reason}</p>{/if}
            </li>
          {/each}
          {#if deployed_at}
            <li><strong>Deploy simulado registrado</strong><small>Sistema · {dateTime(deployed_at)}</small></li>
          {/if}
        </ol>
      </section>
    </div>
    <aside class="panel inset note">
      {#if can_decide}
        <h2>Registrar decisão</h2>
        <p>A decisão é definitiva. A aprovação só registra um deploy simulado.</p>
        <form class="fields decision" onsubmit={submit}>
          <fieldset>
            <legend>Decisão</legend>
            <label class="radio"><input type="radio" bind:group={form.outcome} value="approved" required/> Aprovar</label>
            <label class="radio"><input type="radio" bind:group={form.outcome} value="rejected"/> Rejeitar</label>
            <FieldError field="outcome" error={form.errors.outcome}/>
          </fieldset>
          {#if form.outcome === 'rejected'}
            <div>
              <label for="reason">Motivo da rejeição</label>
              <textarea id="reason" bind:value={form.reason} required maxlength="1000" rows="3"
                aria-invalid={Boolean(form.errors.reason)} aria-describedby={form.errors.reason ? 'error-reason' : undefined}></textarea>
              <FieldError field="reason" error={form.errors.reason}/>
            </div>
          {/if}
          <FieldError field="decision_key" error={form.errors.decision_key}/>
          <button class="button primary" disabled={form.processing}>{form.processing ? 'Registrando…' : 'Registrar decisão'}</button>
        </form>
      {:else}
        <h2 aria-live="polite">{deployLabel}</h2>
        {#if approval.status === 'pending'}
          <p>{approver} pode revisar esta solicitação até o prazo indicado.</p>
        {:else if deployed_at}
          <p>O resultado ficou registrado em {dateTime(deployed_at)}.</p>
        {:else if workflow_status === 'failed'}
          <p>A decisão continua registrada. Consulte o histórico antes de tentar novamente.</p>
        {:else if approval.status === 'approved'}
          <p>A aprovação já foi registrada. Esta página atualiza quando o worker concluir.</p>
        {:else}
          <p>A decisão ficou no histórico. Nenhum deploy foi registrado.</p>
        {/if}
      {/if}
    </aside>
  </div>
</Shell>
