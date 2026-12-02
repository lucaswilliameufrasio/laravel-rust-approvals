<script lang="ts">
  import { useForm } from '@inertiajs/svelte';
  import FieldError from '../FieldError.svelte';
  import Shell from '../Shell.svelte';

  let { demo }: { demo: boolean } = $props();
  const form = useForm({ email: '', password: '' });

  function submit(event: SubmitEvent) {
    event.preventDefault();
    form.post('/login', { onFinish: () => form.reset('password') });
  }
</script>

<svelte:head><title>Entrar | Gate</title></svelte:head>
<Shell>
  <div class="login-grid">
    <section class="login-intro">
      <span class="tag">Demonstração</span>
      <h1>Aprovação de deploy, do pedido ao registro.</h1>
      <p>Envie uma versão para revisão, acompanhe a decisão e veja o resultado do deploy simulado.</p>
      <ol class="release-track" aria-label="Fluxo de aprovação">
        <li>Solicitação</li><li>Revisão</li><li>Resultado</li>
      </ol>
    </section>
    <section class="panel auth-panel">
      <h2>Entrar</h2>
      <form class="fields" onsubmit={submit}>
        <div>
          <label for="email">E-mail</label>
          <input id="email" type="email" autocomplete="username" bind:value={form.email} required
            aria-invalid={Boolean(form.errors.email)} aria-describedby={form.errors.email ? 'error-email' : undefined}/>
          <FieldError field="email" error={form.errors.email}/>
        </div>
        <div>
          <label for="password">Senha</label>
          <input id="password" type="password" autocomplete="current-password" bind:value={form.password} required
            aria-invalid={Boolean(form.errors.password)} aria-describedby={form.errors.password ? 'error-password' : undefined}/>
          <FieldError field="password" error={form.errors.password}/>
        </div>
        <button class="button primary" disabled={form.processing}>{form.processing ? 'Entrando…' : 'Entrar'}</button>
      </form>
      {#if demo}
        <div class="demo">
          <strong>Contas de demonstração</strong>
          <div class="demo-actions">
            <button class="button" type="button" onclick={() => { form.email = 'alice@gate.test'; form.password = 'gate-demo-2026'; }}>
              Alice · solicitante
            </button>
            <button class="button" type="button" onclick={() => { form.email = 'bruno@gate.test'; form.password = 'gate-demo-2026'; }}>
              Bruno · aprovador
            </button>
          </div>
        </div>
      {/if}
    </section>
  </div>
</Shell>
