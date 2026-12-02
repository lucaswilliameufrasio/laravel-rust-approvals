# Gate

Gate é uma demonstração de aprovação de deploy com [Laravel Rust](https://github.com/laravel/rust-framework). A demo vai deixar uma solicitação aguardando enquanto o worker é reiniciado, retomar com a decisão de outra pessoa e registrar um único resultado para o deploy simulado.

## Estado

O MVP tem login de demonstração e interface Inertia + Svelte para criar, revisar e acompanhar solicitações. Usa Laravel Rust, SQLite em disco e a fila nativa de banco. O [plano de desenvolvimento](docs/plano-de-desenvolvimento.md) registra as verificações e os limites do beta; o [contrato de aprovação](docs/contrato-de-aprovacao.md) descreve as regras.

## Primeira execução

Com Rust 1.100.0, Node.js 24 (versão em `.node-version`) e npm:

```sh
test -f .env || cp .env.example .env
npm ci
npm run build
cargo build --locked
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

Consulte o [guia local](docs/desenvolvimento-local.md) para o roteiro de reinício do worker e os checks.

Licença [MIT](LICENSE).
