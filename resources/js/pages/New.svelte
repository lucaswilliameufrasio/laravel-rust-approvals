<script lang="ts">
  import { Link, useForm } from '@inertiajs/svelte';
  import { labels } from '../approval';
  import FieldError from '../FieldError.svelte';
  import Shell from '../Shell.svelte';

  let { services, environments, submission_key, has_approver }: {
    services: string[];
    environments: string[];
    submission_key: string;
    has_approver: boolean;
  } = $props();

  const form = useForm({
    service: '', version: '', environment: '', justification: '',
    get submission_key() { return submission_key; },
  });

  function submit(event: SubmitEvent) {
    event.preventDefault();
    form.post('/approvals');
  }
</script>

<svelte:head><title>Nova solicitação | Gate</title></svelte:head>
<Shell>
  <Link class="back" href="/approvals">‹ Solicitações</Link>
  <div class="heading">
    <div><h1>Nova solicitação</h1><p>Informe o que vai mudar e por que a versão deve ser liberada.</p></div>
  </div>
  <div class="detail-grid">
    <section class="panel inset">
      {#if has_approver}
        <form class="fields" onsubmit={submit}>
          <div class="field-pair">
            <div>
              <label for="service">Serviço</label>
              <select id="service" bind:value={form.service} required aria-invalid={Boolean(form.errors.service)}
                aria-describedby={form.errors.service ? 'error-service' : undefined}>
                <option value="">Selecione</option>
                {#each services as service (service)}<option value={service}>{labels[service]}</option>{/each}
              </select>
              <FieldError field="service" error={form.errors.service}/>
            </div>
            <div>
              <label for="environment">Ambiente</label>
              <select id="environment" bind:value={form.environment} required aria-invalid={Boolean(form.errors.environment)}
                aria-describedby={form.errors.environment ? 'error-environment' : undefined}>
                <option value="">Selecione</option>
                {#each environments as environment (environment)}<option value={environment}>{labels[environment]}</option>{/each}
              </select>
              <FieldError field="environment" error={form.errors.environment}/>
            </div>
          </div>
          <div>
            <label for="version">Versão</label>
            <input id="version" bind:value={form.version} required maxlength="64" placeholder="Ex.: v2.4.0"
              aria-invalid={Boolean(form.errors.version)} aria-describedby={form.errors.version ? 'error-version' : undefined}/>
            <FieldError field="version" error={form.errors.version}/>
          </div>
          <div>
            <label for="justification">Justificativa</label>
            <textarea id="justification" bind:value={form.justification} required maxlength="1000" rows="4"
              aria-invalid={Boolean(form.errors.justification)} aria-describedby={form.errors.justification ? 'error-justification' : undefined}></textarea>
            <FieldError field="justification" error={form.errors.justification}/>
          </div>
          <FieldError field="submission_key" error={form.errors.submission_key}/>
          <div class="actions">
            <button class="button primary" disabled={form.processing}>{form.processing ? 'Enviando…' : 'Enviar para aprovação'}</button>
            <Link class="button" href="/approvals">Cancelar</Link>
          </div>
        </form>
      {:else}
        <h2>Sem outro aprovador elegível</h2>
        <p>É preciso ter outro aprovador para revisar um deploy que você solicitar.</p>
      {/if}
    </section>
    <aside class="panel inset note"><h2>Depois do envio</h2><p>O aprovador tem 24 horas para decidir. A aprovação gera um deploy simulado e a decisão fica no histórico.</p></aside>
  </div>
</Shell>
