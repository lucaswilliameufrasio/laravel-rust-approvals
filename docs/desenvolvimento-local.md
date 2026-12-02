# Desenvolvimento local

## Versões verificadas em 2 de dezembro de 2026

- Laravel Rust 0.1.4, fixado no manifesto com `database-sqlite`. A versão do crate é independente da versão do esqueleto oficial v0.1.2. [API do crate](https://docs.rs/laravel-rust/0.1.4/laravel/) · [Manifesto do esqueleto](https://github.com/laravel/rust/blob/v0.1.2/Cargo.toml).
- Rust 1.100.0, fixado em `rust-toolchain.toml`. O esqueleto oficial declara Rust 1.99 como mínimo. [Rust 1.100.0](https://github.com/rust-lang/rust/releases/tag/1.100.0).
- Framework em beta. O [anúncio oficial](https://laravel.com/blog/introducing-laravel-for-rust) descreve workflows, filas e Inertia. O [plano](plano-de-desenvolvimento.md#evidência-das-etapas-0-e-1) registra a semântica observada na versão fixada.
- Frontend: Node.js 24.23.0 (LTS), `@inertiajs/svelte` 3.11.0, Svelte 5.59.2, Vite 8.4.1, plugin Svelte 7.3.2, TypeScript 6.0.3 e `svelte-check` 4.7.9. Versões e compatibilidade consultadas no [registro npm](https://www.npmjs.com/) e no [índice oficial do Node.js](https://nodejs.org/dist/index.json); o `package-lock.json` fixa a resolução.

## Checks

```sh
npm ci
npm run check
npm run build
cargo fmt --all -- --check
cargo build --locked
cargo check --locked
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
bash scripts/verify-durability.sh
python3 scripts/verify-approvals.py
```

Os smokes criam bancos descartáveis em `target/durability.*` e `target/approvals.*` e mantêm os logs dos processos. O primeiro usa Bash e `sqlite3`; o segundo usa Python 3 e a biblioteca padrão. Ambos executam a fila real. A [CI](../.github/workflows/checks.yml) roda a mesma sequência.

## Demonstração de reinício e retomada

1. Suba HTTP, worker e scheduler conforme o [README](../README.md). O scheduler pode esperar até a próxima virada de minuto no primeiro arranque. `./target/debug/laravel-rust-approvals gate:reconcile` permite rodar uma passagem na hora.
2. Entre como Alice e envie uma versão de teste. Aguarde `workflow:list --status=waiting` listar `gate.deployment.v1`. Anote o ID exibido e mantenha a página aberta.
3. Pare somente o worker com `Ctrl+C`. Em outra sessão entre como Bruno e aprove. A página mostra **Deploy na fila** enquanto o worker está parado.
4. Reinicie `queue:work database --sleep=1` no mesmo diretório. O histórico mostra uma aprovação e um deploy simulado. Consulte `workflow:show <id> --json` para ver as etapas persistidas da mesma execução.
5. Confira a base: `sqlite3 database/gate.sqlite 'select approval_id, deployed_at from simulated_deploys;'`.

Para a prévia HTTP via IP, defina `APP_URL` com o endereço Tailscale e passe o mesmo IP a `serve --host`. Use só as contas da demo. A criptografia do histórico Inertia requer HTTPS e fica desabilitada em HTTP. Reinicie servidor, scheduler e worker após substituir o binário; o scheduler da 0.1.4 também precisa que o caminho do executável continue válido.

## Evidência do bootstrap

A primeira sessão encontrou falha de DNS no registry. Na sessão seguinte, o crates.io respondeu, o lockfile foi gerado, o binário compilou e a rota inicial respondeu `HTTP 200`. Nesse ambiente `/tmp` estava cheio; `mkdir -p target/tmp` seguido de `export TMPDIR="$PWD/target/tmp"` resolveu o erro do compilador C.
