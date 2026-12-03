# Plano de desenvolvimento do Gate

## Objetivo

Demonstrar quanto trabalho de aplicação o Laravel Rust já resolve para um fluxo que aguarda decisão humana. Manter um caso de uso de ponta a ponta, do login de duas pessoas à decisão auditável, incluindo a interrupção do worker e a concorrência. A comparação com Axum + SQLx vai documentar quais peças teriam de ser montadas e mantidas pela aplicação, com exemplos do código que realmente foi entregue.

## Escopo e decisões

- MVP de uma instância, SQLite em disco e fila de banco. A persistência usa o ORM e as migrations do Laravel Rust. Inertia + Svelte 5 fornece as páginas quando o frontend entrar no plano.
- A instalação local roda com contas fictícias e um worker. O exemplo usa somente deploy simulado. Anexos, provedores externos, fluxo de despesas/acessos, PostgreSQL e múltiplos aprovadores podem ser avaliados após a demo.
- Decisões vivem no domínio de aprovações. O workflow coordena espera, expiração e efeitos. A UI lê o estado do domínio. Usar APIs do Laravel com a menor cola necessária e registrar limitações do beta com reprodução e versão.
- A primeira dependência é `laravel-rust =0.1.4` com suporte a SQLite. Introduzir dependências do frontend apenas na etapa de UI, após verificar compatibilidade upstream e fixar o lockfile. O plano privilegia o fluxo recuperável sobre a quantidade de recursos que aparecem na demo.

O [contrato de aprovação](contrato-de-aprovacao.md) detalha papéis, rotas, invariantes e efeitos. Cada etapa abaixo termina com uma verificação observável.

## Etapas

| Etapa | Entrega | Evidência para concluir | Estado |
| --- | --- | --- | --- |
| 0. Base | Repo Git, manifesto, rota inicial, licença e documentação. Confirmar inicialização da versão fixada e gerar lockfile. | Formatação, compilação, inicialização e GET local devolvendo a identificação do Gate. | Verificada. |
| 1. Prova de durabilidade | Provar fila database e workflow suspenso com SQLite em disco. Confirmar API de sinal, timeout, chave de execução e possibilidade de transação com a versão fixada. | Dois processos sucessivos do worker com a mesma base, pausa durável, trabalho independente durante a espera, sinal/timeout e reinício. Documentar semântica de replay e janela commit/despacho. | Verificada por CLI com SQLite em disco. |
| 2. Solicitar e visualizar | Migrations, modelos tipados, login local, autorização, criação idempotente e lista/detalhe Inertia. | Em navegador, solicitante cria uma pendência e consegue reabrir a página. Reenvio conserva um único ID. Outro usuário fora do fluxo recebe 404. | Verificada com navegador e HTTP. |
| 3. Decidir e retomar | Aprovar ou rejeitar com trilha, retomar workflow, expirar e emitir efeito simulado quando aprovado. | Duas sessões independentes, duas decisões concorrentes, conflito com expiração e recuperação depois de reinício. Conferir banco, evento e efeito. | Verificada com dois workers sucessivos, HTTP concorrente e falhas injetadas em SQLite. |
| 4. Qualificar e empacotar a demo | Roteiro reproduzível, testes de regressão, CI para a stack efetivamente adotada e registro das limitações do beta. | Cópia limpa reproduz o roteiro. CI roda formatação, Clippy, testes Rust, checks do frontend e smoke com SQLite em disco. | Verificada em cópia limpa; CI configurada, sem execução hospedada. |
| 5. Experimentos posteriores | Avaliar GitHub OAuth, mailer de log, atualização via broadcasting e tracing. | Cada experimento deve melhorar uma parte observável do fluxo e incluir verificação própria. | Avaliação registrada; inspeção nativa do workflow verificada. Integrações opcionais seguem fora da demo. |

## Evidência das etapas 0 e 1

Verificado com Rust 1.100.0 e Laravel Rust `=0.1.4`. Comandos abaixo em Bash.

```bash
curl --fail https://index.crates.io/config.json
cargo generate-lockfile
cargo build --locked
cargo fmt --all -- --check
cargo check --locked
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
bash scripts/verify-durability.sh
```

- **Base:** `cargo generate-lockfile` resolveu as dependências e `cargo build --locked` compilou o binário. O smoke da rota inicial confirma `HTTP 200` com o corpo `Gate — deployment approvals`.
- **Migrations:** geradas com `make:migration`, registradas com `db::migrations!` e aplicadas com `migrate`. `migrate:status` marcou as três como `ran`. Na base de smoke descartável, `migrate:fresh` recriou as tabelas e `migrate:status` voltou a mostrar as três aplicadas. A API de migration da versão fixada fornece `migrate` sem função `down`.
- **Checks:** a cobertura de integração está nos roteiros que executam HTTP, workers e SQLite em processos reais. O Cargo ainda reporta zero testes Rust.

O [roteiro executável](../scripts/verify-durability.sh) registra os comandos, os PIDs e as consultas que comprovam estes resultados:

| Cenário | Comandos principais | Resultado observado |
| --- | --- | --- |
| Suspensão e job independente | `gate:proof-start 1` (duas vezes), `queue:work database --concurrency=1 --sleep=1`, `gate:proof-control 1` | Uma execução ativa, estado `waiting`, espera e job de timeout gravados. O mesmo worker processou o job de controle enquanto a aprovação seguia em espera, com zero efeitos. |
| Reinício e decisão | `SIGTERM` no worker 1, novo `queue:work database`, `gate:proof-approve 1 --persist-only`, `gate:proof-approve 1` | O roteiro confere PIDs distintos, mesmo SQLite e mesmo ID de execução. Apenas persistir a decisão deixa o workflow em espera. Repetir a aprovação entrega o sinal e completa o workflow com um único registro de deploy. Após o fim, repetir devolve `NotFound` e a contagem continua em um. |
| Sinal antecipado e repetido | `gate:proof-start 2 --persist-only`, `gate:proof-approve 2`, depois `gate:proof-start 2` e duas aprovações com worker desligado | Antes de o workflow possuir o token, `NotFound`. Após `.claim(...)` e antes do primeiro `wait_for`, ambos os sinais retornaram `Delivered` e foram gravados em `workflow_resumes`. O worker consumiu o sinal na espera, leu a decisão persistida e gravou um único deploy. |
| Falha entre persistência e fila | Trigger SQLite recusou `INSERT` em `jobs` durante `gate:proof-start 3`; depois `workflow:recover` e `queue:work database --stop-when-empty` | O comando informou erro no callback pós-commit. A aprovação e a execução continuaram gravadas em `pending`. Retirado o trigger, `workflow:recover` acordou uma execução; ela entrou em espera e pôde ser aprovada com um único efeito. |
| Expiração | `gate:proof-start 4 --seconds 5`, `queue:work database --max-jobs=1 --stop-when-empty`, tentativa de aprovação depois do prazo, novo worker | A tentativa retornou erro mesmo antes de o worker aplicar a expiração. O timeout nativo concluiu a espera sem valor, mudou a aprovação para `expired` e não gravou deploy. A base terminou com zero `failed_jobs`. |

### Semântica e limites do beta

- `Application::configure()` descobre automaticamente comandos do crate `app`. Como o crate do Gate tem outro nome, o bootstrap chama `discover(env!("CARGO_CRATE_NAME"))`. O cache em memória se chama `memory` nesta versão.
- `.unique(...)` deduplica execuções **ativas**. Ao terminar, a execução libera a chave e o token. Dentro de `db::transaction`, `start` retorna `Started::Pending`, com ID provisório: a checagem de unicidade, a gravação da execução e o enfileiramento são pós-commit. Na fonte publicada da 0.1.4, `workflow::resume` também usa `after_commit` quando chamado em transação e retorna `Resumed::Pending`. A prova chama `resume` depois da gravação da decisão para observar `Delivered` e `NotFound`. Nenhum dos dois fecha atomicamente a janela entre commit do domínio e despacho.
- `workflow:recover` atua em execuções que o framework já gravou. Se a execução ainda não existir, repetir `gate:proof-start` com o mesmo ID preserva a linha e o prazo. Repetir `gate:proof-approve` reenvia o sinal da decisão já gravada; o sinal por si só não aprova. O roteiro exercita esses reparos manuais. Reconciliação automática da intenção ainda pertence ao fluxo de negócio das próximas etapas.
- A cada avanço, `handle` reinicia do topo e as etapas concluídas retornam o resultado gravado. Uma falha entre gravar o efeito e registrar a etapa pode reexecutar a gravação: a chave primária de `proof_deploys` e `ON CONFLICT DO NOTHING` limitam o efeito a uma linha por aprovação. Isso é uma garantia do efeito local. O nome do workflow e os nomes e tipos de saída das etapas fazem parte dos dados de replay.
- `wait_for().timeout(...)` recebe duração relativa. O prazo de negócio é conferido no próprio `UPDATE` usando o relógio do SQLite; no segundo do prazo, a aprovação já é recusada. A transição para `expired` depende do worker disponível. Arredondamento, polling e atraso entre a leitura do tempo restante e a primeira espera podem atrasar essa transição. A retomada também pode deixar um job de timeout já agendado até ele vencer; ele não altera uma execução concluída.

## Evidência das etapas 2 a 4

- **AC-01 e AC-02:** `migrate` aplicou seis migrations e `db:seed demo` repetido preservou as duas contas de demonstração. O smoke confirmou login em contextos isolados, redirecionamento de visitante, `419` sem token CSRF, `422` para formulário inválido, `403` para solicitante e autoaprovação e `404` para terceiro, inclusive outro aprovador. A terceira conta é uma fixture exclusiva do smoke. Na demo com duas contas, Bruno vê que precisa de um segundo aprovador para abrir um pedido próprio.
- **AC-03 a AC-06:** `python3 scripts/verify-approvals.py` executa HTTP, worker e SQLite em disco. Prova reenvio da criação com o mesmo ID, job independente enquanto o workflow espera, reinício do worker, decisões concorrentes com uma vencedora e um `409`, replay aceito com chave e conteúdo iguais e colisão com conteúdo diferente recusada. Verifica também aprovação anterior ao start, recuperação de um ID de execução ainda não vinculado, expiração pelo timeout nativo e rejeição com motivo. Um trigger em `workflow_steps` interrompe o checkpoint depois do `INSERT` em `simulated_deploys`: o job refaz a etapa e o timestamp do único deploy permanece igual.
- **AC-07:** o [guia local](desenvolvimento-local.md#demonstração-de-reinício-e-retomada) registra o arranque e a parada do worker. O navegador percorreu criação, reabertura do detalhe, aprovação e observação do resultado em duas sessões separadas, além de erro de formulário, rejeição com motivo e conflito renderizado na página. A solicitação fictícia `#2` terminou com um deploy e `#3` terminou sem deploy. Layout conferido em 1366 e 390 px. No GitHub Actions, `checkout` e `setup-node` estão fixados aos SHAs dos releases [v7.0.1](https://github.com/actions/checkout/releases/tag/v7.0.1) e [v7.2.0](https://github.com/actions/setup-node/releases/tag/v7.2.0), consultados em 2 de dezembro de 2026.
- **Checks em cópia limpa (setup original):** `npm ci`, `npm run check`, `npm run build`, formatação, `cargo check`, Clippy, `cargo test`, `cargo build`, `actionlint` e os dois smokes passaram. Essa rodada usou Node 24.23.0, com lockfiles preservados e bases recriadas do zero, antes do primeiro push.

### Responsabilidades: Laravel Rust e alternativa Axum + SQLx

| O que o Gate usa | Laravel Rust 0.1.4 | O que seria necessário com Axum + SQLx |
| --- | --- | --- |
| Login, autorização e entrada | Guard, autenticação por sessão, CSRF e validação do framework (`src/web.rs`, `src/users.rs`). O Gate define visibilidade e regra de decisão. | Selecionar e integrar middleware de sessão, cookie, CSRF, hash e validação; implementar redirecionamento de visitante e contrato de erro dos formulários. |
| Persistência de negócio | Migrations, modelos e transações registradas pelo framework. O Gate escreve a atualização condicional e o evento final na mesma transação (`src/approvals.rs`). | SQLx oferece conexão, migrations e transações, e o Gate ainda escreveria atualização e evento; o mapeamento e a integração com a aplicação seriam explícitos. |
| Suspensão, retries e recuperação | Fila de banco, worker, stores de workflow, timeout, recuperação e replay do framework (`src/deployment.rs`). O Gate mantém as intenções de início/sinal na tabela de aprovações até despacho e usa unicidade para o efeito local. | Adotar ou construir fila e motor de workflow; integrar leases, checkpoints, wake-ups, deduplicação, recuperação, inspeção e desligamento. As mesmas invariantes de negócio e de idempotência continuariam necessárias. |
| Interface | Middleware Inertia monta as páginas Svelte, transmite props e encaminha erros e redirecionamentos. | Adotar um adaptador Inertia compatível ou implementar negociação de respostas, manifesto, versão de assets e propagação de erros e sessão. |

A reconciliação de `gate:reconcile` usa um lock no cache de banco. `workflow:recover` é a segunda linha de recuperação quando o framework persistiu antes de enfileirar. O vínculo após falha antes de gravar `workflow_id` usa o payload SQLite da execução `gate.deployment.v1`; valide essa consulta e os formatos de replay antes de atualizar o beta. O cenário suportado continua sendo uma instância e um worker. O CSS usa azul para ações, fundo cinza-azulado e o trilho Solicitação → Revisão → Resultado como estrutura compartilhada; cada estado também tem texto, inclusive sem cor.

### Toolchain e esteira de performance

O setup original de Node 24 foi substituído pelo [`mise.toml`](../mise.toml) com Node 26.14.0 LTS e pelos runners Ubuntu 26.04. O [guia de performance](performance.md) descreve os cenários, os critérios e como comparar campanhas.

### Versão Laravel Go e paridade

O módulo em [`go/`](../go/) usa Laravel Go `v0.1.1`. As rotas, sessão, CSRF, validação, Inertia, fila, scheduler e workflow são do framework Go. A web usa as mesmas páginas Svelte. Tabelas de cache, fila e workflow são criadas pelas migrations nativas de cada framework.

| Contrato | Prova comum em Rust e Go |
| --- | --- |
| Login, visibilidade e criação | Sessões independentes; `419`, `422`, `403` e `404`; filtro e replay de criação com o mesmo ID. |
| Retomada e decisão concorrente | Worker real entra em espera, processa o job de controle e é parado; duas decisões concorrem, só uma vence; worker reiniciado entrega a intenção persistida. |
| Recuperação e timeout | Decisão antes do start, ID órfão, repetição após falha no checkpoint, expiração e rejeição sem deploy. |
| Interface Go | Firefox, com os assets compartilhados: Alice criou o pedido; Bruno entrou, aprovou e viu o registro do deploy no histórico. |

As duas versões podem rodar lado a lado. Elas não compartilham bancos, sessões ou jobs. A paridade é de comportamento; os formatos internos dos betas não constituem um contrato de migração.

## Etapa 5 — avaliação de extensões

| Extensão | Avaliação e evidência |
| --- | --- |
| Tracing e diagnóstico | Na demo, `workflow:show <id> --json` para a solicitação `#2` mostrou a espera, a leitura do resultado e o passo de deploy concluídos no mesmo `RunId`. O log do worker do smoke também registrou `injected checkpoint failure` e o retry. O [exportador OTLP](https://github.com/laravel/rust-framework/blob/0.x/docs/tracing.md) exige a feature `opentelemetry` e um coletor; exportação não foi ativada. |
| Mailer de log | A [0.1.4 fornece o driver `log`](https://github.com/laravel/rust-framework/blob/0.x/docs/mail.md). Vale testar como notificação de nova solicitação quando houver um requisito de comunicação; o histórico já cobre a demo. Nenhum e-mail foi emitido. |
| Broadcasting | A [0.1.4 oferece `log` e Reverb](https://github.com/laravel/rust-framework/blob/0.x/docs/broadcasting.md). Reverb exigiria canal privado por solicitação e o mesmo controle de visibilidade do detalhe. A demo usa atualização parcial do Inertia a cada quatro segundos enquanto o detalhe ainda está em andamento; foi possível observar o resultado em ambas as sessões sem recarregar manualmente. |
| GitHub OAuth | O [provedor nativo](https://github.com/laravel/rust-framework/blob/0.x/docs/social-login.md) precisa de uma aplicação OAuth registrada e callback autorizado. Uma futura adoção precisa vincular o identificador do GitHub à conta local e preservar os papéis do Gate. Avaliação documental, sem credenciais ou provider configurado. |

## Critérios de aceite do MVP

| ID | Resultado observável | Prova |
| --- | --- | --- |
| AC-01 | Uma instalação nova sobe com SQLite e duas contas de demonstração. | Setup em diretório limpo, migrations, seeds idempotentes e login em dois contextos. |
| AC-02 | Sessão e papéis limitam leitura e decisão. | Testes HTTP para sessão ausente, CSRF inválido, autoaprovação, terceiro sem acesso e aprovador correto. |
| AC-03 | Uma solicitação pode ficar pendente durante parada e reinício do worker. | Integração real com SQLite em disco, worker em processo separado e um job independente concluído durante a espera da aprovação. |
| AC-04 | Aprovar ou rejeitar concorrendo grava um só resultado final. | Duas requisições sobre a mesma pendência, uma decisão vencedora, um evento final e, se aprovada, um efeito simulado. |
| AC-05 | A expiração respeita o deadline e a decisão tardia é recusada. | Relógio controlado para limites e integração de decisão contra expiração. |
| AC-06 | Repetição de formulário, sinal precoce, job repetido e queda entre persistência e despacho não perdem nem duplicam o resultado. | Testes de integração com falhas inseridas em cada fronteira e leitura posterior do banco. |
| AC-07 | Outra pessoa consegue reproduzir a demo e entender as peças fornecidas pelo framework. | Roteiro com comandos, resultado esperado, versões e comparação de responsabilidades. |

## Roteiro de demonstração para a etapa 4

1. Subir HTTP e worker conectados ao mesmo arquivo SQLite. Abrir sessões separadas de solicitante e aprovador.
2. Criar solicitação com serviço e versão fictícios. Aguardar a execução entrar em espera. Enfileirar um job de controle e confirmar que ele é processado.
3. Parar o processo do worker, confirmar que a solicitação segue pendente e reiniciar o worker mantendo o banco.
4. Aprovar uma vez e repetir a mesma decisão. Conferir um evento final e um registro de deploy simulado. Repetir com rejeição, expiração e concorrência para reproduzir as outras saídas.
5. Registrar versões, comandos e resultado. Separar falhas de integração da aplicação de divergências reproduzíveis do beta.

## Limites para evoluir

Para uma integração real, definir credencial, autorização por ambiente, idempotência do destino e reconciliação quando o resultado for incerto. Antes de suportar PostgreSQL, executar a mesma suíte de concorrência e recuperação nesse banco. A mudança de versão do framework precisa testar execuções já suspensas, especialmente se mudar o nome ou o formato das etapas.
