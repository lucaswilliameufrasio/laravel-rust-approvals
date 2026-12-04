# Gate — Laravel Rust

Demonstração de aprovação de deploy com Laravel Rust, Inertia, Svelte e SQLite.
Projeto gerado com a CLI oficial v0.4.2: `laravel new --rust laravel-rust-approvals`.
A [edição Go](https://github.com/lucaswilliameufrasio/laravel-go-approvals) tem seu próprio repositório.

## Rodar

Com a [CLI oficial](https://laravel.com/rust/docs/installation) no `PATH` e o mise 2026.12.1 ou posterior:

```sh
mise trust
mise install
mise run check
test -f .env || cp .env.example .env
mise exec -- laravel key:generate  # só na primeira vez
mise exec -- laravel migrate
mise exec -- laravel db:seed demo
mise exec -- laravel serve --host 127.0.0.1 --port 8000
```

Em outros dois terminais, rode:

```sh
mise exec -- laravel queue:work database --sleep=1
mise exec -- laravel schedule:work --quiet
```

Abra [Entrar](http://127.0.0.1:8000/login). Use Alice para criar o pedido e
Bruno, em outra sessão, para aprovar. O resultado aparece no histórico.
Pare o worker após a suspensão e antes da decisão para demonstrar a retomada
durável quando ele voltar.

## Verificar

```sh
mise run check
mise run integration  # requer o CLI sqlite3
mise run perf -- --profile smoke
```

[Contrato de aprovação](docs/contrato-de-aprovacao.md) · [Desenvolvimento local](docs/desenvolvimento-local.md) · [Performance](docs/performance.md) · [Licença MIT](LICENSE)
