# Desenvolvimento local

## Versões verificadas em 2 de dezembro de 2026

- Laravel Rust 0.1.4, fixado no manifesto com `database-sqlite`. A versão do crate é independente da versão do esqueleto oficial v0.1.2. [API do crate](https://docs.rs/laravel-rust/0.1.4/laravel/) · [Manifesto do esqueleto](https://github.com/laravel/rust/blob/v0.1.2/Cargo.toml).
- Rust 1.100.0, Node.js 26.14.0, Python 3.14.10 e k6 2.4.0 são instalados pelo [`mise.toml`](../mise.toml). A esteira usa [Ubuntu 26.04](https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2604-Readme.md).
- Framework em beta. O [anúncio oficial](https://laravel.com/blog/introducing-laravel-for-rust) descreve workflows, filas e Inertia. O [plano](plano-de-desenvolvimento.md#evidência-das-etapas-0-e-1) registra a semântica observada na versão fixada.
- Frontend: `@inertiajs/svelte` 3.11.0, Svelte 5.59.2, Vite 8.4.1, plugin Svelte 7.3.2, TypeScript 6.0.3 e `svelte-check` 4.7.9. O `package-lock.json` fixa a resolução.

## Checks

```sh
mise trust
mise install
mise run check
mise run integration
```

`check` valida e compila o frontend e executa formatação, análise estática, testes e build de Rust. `integration` precisa do binário e dos assets desse passo. Os testes criam bancos descartáveis. A prova de durabilidade usa Bash e o CLI `sqlite3` (`apt install sqlite3` no Ubuntu); o teste HTTP usa Python. A [CI](../.github/workflows/checks.yml) roda a mesma sequência.

## Executar o Gate em Go

O [Gate em Laravel Go](https://github.com/lucaswilliameufrasio/laravel-go-approvals) tem seu próprio checkout, banco e testes.

### Acordar o worker Go com NATS Core

Siga a [configuração NATS do projeto Go](https://github.com/lucaswilliameufrasio/laravel-go-approvals#nats-core-opcional).

## Demonstração de reinício e retomada

1. Suba HTTP, worker e scheduler conforme o [README](../README.md). O worker entrega as intenções persistidas no seu primeiro tick e depois a cada 100 ms. `gate:reconcile` permite rodar uma passagem manual. O scheduler roda `workflow:recover` a cada minuto, para recuperar execuções que ficaram sem job de avanço.
2. Entre como Alice e envie uma versão de teste. Aguarde `workflow:list --status=waiting` listar `gate.deployment.v1`. Anote o ID exibido e mantenha a página aberta.
3. Pare somente o worker com `Ctrl+C`. Em outra sessão entre como Bruno e aprove. A página mostra **Deploy na fila** enquanto o worker está parado.
4. Reinicie `queue:work database --sleep=1` no mesmo diretório. O histórico mostra uma aprovação e um deploy simulado. Consulte `workflow:show <id> --json` para ver as etapas persistidas da mesma execução.
5. Confira a base: `sqlite3 database/gate.sqlite 'select approval_id, deployed_at from simulated_deploys;'`.

A criptografia do histórico Inertia requer HTTPS e fica desabilitada em HTTP. Reinicie servidor, scheduler e worker após substituir o binário; o scheduler da 0.1.4 precisa que o caminho do executável continue válido.

Na atualização de um banco Rust existente, pare HTTP, worker e scheduler antes de `migrate`: a migration troca o SQLite para WAL e precisa de acesso exclusivo durante a troca. Faça backup do banco se quiser preservar a demo antiga. Essa migration não reduz o nível de sincronização do SQLite.
