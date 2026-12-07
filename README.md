# Gate — aprovação de deploy com Laravel Rust

**Gate** é o portão entre uma mudança pronta e o deploy: nada passa sem uma decisão humana registrada. Esta é a edição em **Laravel Rust**; a [edição Go](https://github.com/lucaswilliameufrasio/laravel-go-approvals) implementa o mesmo produto e o mesmo [contrato de aprovação](docs/contrato-de-aprovacao.md).

![Fila de solicitações do Gate](docs/screenshots/02-solicitacoes.png)

## O nome

Um *gate* é o portão que separa o que está pronto do que pode entrar em produção. A demo mostra exatamente essa passagem: o solicitante descreve a mudança, um segundo aprovador decide e só a aprovação registrada libera o efeito — aqui, um deploy simulado.

O nome também lembra o que o projeto **não** é: não é uma esteira de deploy nem um painel de infraestrutura. É a barreira auditável de aprovação entre os dois.

## O que resolve

- **Separação de funções**: quem pede não pode aprovar a própria solicitação; o aprovador precisa ser outro usuário elegível.
- **Prazo explícito**: a solicitação nasce com 24 horas para decidir; depois disso ela expira e não aceita mais decisão.
- **Decisão durável e auditável**: estado e evento final são gravados na mesma transação, com ator, horário e motivo.
- **Retomada após queda**: o workflow espera a decisão; o worker pode reiniciar, e `gate:reconcile` recupera intenções de início/sinal persistidas.
- **Idempotência**: uma chave de envio evita duplicar a solicitação; uma chave de decisão evita duplicar a decisão.
- **Deploy simulado**: a aprovação não chama infraestrutura real; grava um efeito local único (`simulated_deploys`) para provar o fluxo.
- **Falha do efeito não apaga a decisão**: a decisão continua válida e a interface mostra o resultado do deploy separadamente.
- **SQLite em WAL**: a base local mantém fila, workflow e auditoria no mesmo arquivo durante a demo.

## Jornada

```mermaid
flowchart LR
  A[Solicitante] -->|nova solicitação| B[Pendente]
  B -->|aprovar| C[Aprovada]
  B -->|rejeitar com motivo| D[Rejeitada]
  B -->|24h sem decisão| E[Expirada]
  C --> F[Deploy simulado registrado]
  D --> G[Sem deploy]
  E --> G
```

## Por dentro

<p align="center">
  <img src="docs/screenshots/01-login.png" alt="Login com contas de demonstração" width="49%">
  <img src="docs/screenshots/03-nova-solicitacao.png" alt="Formulário de nova solicitação" width="49%">
</p>
<p align="center">
  <img src="docs/screenshots/04-solicitacao-pendente.png" alt="Detalhe de uma solicitação pendente" width="49%">
  <img src="docs/screenshots/05-decisao.png" alt="Aprovador registrando a decisão" width="49%">
</p>
<p align="center">
  <img src="docs/screenshots/06-deploy-aprovado.png" alt="Solicitação aprovada com deploy simulado registrado" width="82%">
</p>

## Rodar

Requisitos: a [CLI oficial](https://laravel.com/rust/docs/installation) no `PATH`, mise 2026.12.1 ou posterior, Rust 1.100 e Node.js 26.

```sh
mise trust
mise install
mise run check

test -f .env || cp .env.example .env
mise exec -- laravel key:generate   # só na primeira vez
mise exec -- laravel migrate
mise exec -- laravel db:seed demo
mise exec -- laravel serve --host 127.0.0.1 --port 8000
```

Em outros dois terminais, suba o worker e o scheduler:

```sh
mise exec -- laravel queue:work database --sleep=1
mise exec -- laravel schedule:work --quiet
```

Abra [http://127.0.0.1:8000/login](http://127.0.0.1:8000/login).

| Conta | Papel | Uso |
| --- | --- | --- |
| `alice@gate.test` | solicitante | cria e acompanha solicitações |
| `bruno@gate.test` | aprovador | aprova ou rejeita solicitações de outra pessoa |

Senha das duas contas: `gate-demo-2026`.

Pare o worker depois que a solicitação estiver em espera e antes da decisão; ao reiniciá-lo, o histórico mostra a retomada e o deploy simulado.

## Verificar

```sh
mise run check
mise run integration   # requer o CLI sqlite3
mise run perf -- --profile smoke
```

- `check`: svelte-check, build do Vite, `cargo fmt`, `cargo check`, clippy com `-D warnings`, `cargo test` e `cargo build`.
- `integration`: prova de durabilidade com `sqlite3` e jornadas HTTP reais (login/CSRF, replay de criação, filtros, 403/404, autoaprovação, decisão concorrente, retomada após queda, timeout, rejeição e lote).
- `perf`: build release, jornada com k6 e relatório de CPU/RSS/fila.

O Python, o Bash e o k6 em `scripts/` não são dependência do app. São a esteira **preta no branco**: `verify-approvals.py` dirige os processos reais e o SQLite, `verify-durability.sh` prova a retomada no arquivo, e `benchmark-gate.py` mede o comportamento com carga. Testes in-process não provariam queda de worker, retomada nem recuperação de lote.

## Estrutura

Package by feature em `src/`, com `app.rs` como composição:

```text
src/
  app.rs                     # configuração e composição
  web.rs                     # rotas e middleware Inertia
  identity/                  # User, login/logout, seed
  approvals/                 # modelo, inputs, decisão durável, HTTP
  deployments/               # workflow, relay/reconciliação, comando
  proof/                     # workflow de prova, comandos, job de controle
database/migrations/         # SQLite (o macro lê um diretório plano)
resources/js/pages/          # páginas Svelte
```

## Limites da demo

- O deploy é **simulado** (`simulated_deploys`); nada é enviado para produção.
- O cenário suportado é uma instância, um worker e SQLite local em WAL.
- A decisão e o efeito são duráveis no banco; efeitos externos reais exigiriam idempotência no destino ou reconciliação explícita.
- NATS é opcional apenas na [edição Go](https://github.com/lucaswilliameufrasio/laravel-go-approvals#nats-core-opcional).

## Documentação

[Contrato de aprovação](docs/contrato-de-aprovacao.md) · [Desenvolvimento local](docs/desenvolvimento-local.md) · [Performance](docs/performance.md) · [Plano](docs/plano-de-desenvolvimento.md) · [Edição Go](https://github.com/lucaswilliameufrasio/laravel-go-approvals) · [Licença MIT](LICENSE)
