# Gate

Gate é uma demonstração de aprovação de deploy com [Laravel Rust](https://github.com/laravel/rust-framework). A demo vai deixar uma solicitação aguardando enquanto o worker é reiniciado, retomar com a decisão de outra pessoa e registrar um único resultado para o deploy simulado.

## Estado

O MVP tem login de demonstração e interface Inertia + Svelte para criar, revisar e acompanhar solicitações. As versões **Laravel Rust** e **Laravel Go** usam SQLite em disco, fila e workflow nativos, com a mesma interface e bancos separados. O [plano de desenvolvimento](docs/plano-de-desenvolvimento.md) registra as verificações e os limites do beta.

## Primeira execução

O [`mise.toml`](mise.toml) fixa Rust, Go, Node.js 26, Python e k6. Instale o [mise](https://mise.jdx.dev/getting-started.html) 2026.12.1 ou posterior e rode em Bash ou shell compatível:

```sh
test -f .env || cp .env.example .env
mise trust
mise install
mise run check
./target/debug/laravel-rust-approvals key:generate # apenas na primeira vez
./target/debug/laravel-rust-approvals migrate
./target/debug/laravel-rust-approvals db:seed demo
./target/debug/laravel-rust-approvals serve --host 127.0.0.1 --port 8000
```

Em dois terminais adicionais, rode um processo por comando:

```sh
./target/debug/laravel-rust-approvals queue:work database --sleep=1
./target/debug/laravel-rust-approvals schedule:work --quiet
```

Abra [Entrar](http://127.0.0.1:8000/login). Use **Alice · solicitante** para criar e **Bruno · aprovador** em outro perfil ou janela privativa para decidir. Os atalhos da tela de login preenchem as credenciais fictícias. O resultado aparece no histórico de ambos.

Para rodar a [versão Go](docs/desenvolvimento-local.md#executar-o-gate-em-go), use o binário `target/gate-go` e acesse a porta 8001.

Consulte o [guia local](docs/desenvolvimento-local.md) para o roteiro de reinício do worker e os checks. Para medir HTTP e retomada do workflow, rode `mise run perf`; os perfis, limites e artefatos estão no [guia de performance](docs/performance.md).

Licença [MIT](LICENSE).
