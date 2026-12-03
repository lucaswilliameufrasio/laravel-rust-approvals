# Performance do Gate

O benchmark mede duas perguntas: quanto custa abrir a fila e o detalhe com sessão autenticada, e quanto tempo leva da submissão até um deploy simulado aparecer para o solicitante. Ele inicia uma cópia **release** do Gate com SQLite em disco, fila de banco, um worker com concorrência 1 e scheduler reais. Cada fase recebe uma base descartável, contas fictícias, sessões separadas por usuário virtual e porta loopback efêmera. A prévia e o banco de desenvolvimento ficam fora da carga.

## Executar

```sh
mise install
mise run perf
mise run perf -- --profile baseline
mise run perf -- --profile baseline --backend go
mise run perf -- --profile ladder
```

O runner compila o mesmo frontend e o backend selecionado: Rust em `--release` ou Go com `-trimpath` e otimizações padrão. Não é preciso subir serviços à parte. Cada fase espera uma solicitação de aquecimento entrar em espera. Login e aquecimento não entram nos percentis específicos do Gate. O hash de senha das sessões de teste usa custo 4 para reduzir o tempo inicial de preparação.

| Perfil | Consulta autenticada | Jornada de aprovação | Uso |
| --- | --- | --- | --- |
| `smoke` | 5 iterações/s por 20 s | 0,4 iteração/s por 20 s | Pull request, push para `main` e execução local rápida |
| `baseline` | 20 iterações/s por 40 s | 0,8 iteração/s por 40 s | Execução semanal e manual |
| `ladder` | 5, 20 e 80 iterações/s | 0,4, 0,8, 1,6 e 3,2 iterações/s | Execução manual, fases independentes de 30 s; interrompe a subida de cada cenário no primeiro degrau que falhar |

Nos três perfis, o k6 oferece chegadas em taxa constante com até cinco usuários virtuais por fase. Uma iteração de consulta abre lista filtrada e detalhe. Uma iteração de aprovação cria a solicitação, aguarda o workflow suspender, decide em outra sessão e consulta o detalhe até observar a execução concluída e o deploy gravado. O k6 consulta a cada 250 ms. O relatório apresenta separadamente o ciclo inteiro, o POST de decisão, o tempo até a suspensão e o tempo da decisão (início e resposta HTTP) até o deploy observado.

Para testar capacidade HTTP de leitura, ofereça uma taxa explícita em **requisições/s**. Cada iteração tem duas requisições em sequência, então a taxa de iterações é metade da taxa HTTP solicitada. Até dez sessões autenticadas de leitura são reutilizadas entre os VUs; o login fica fora da medição. As listas de CPU são opcionais e usam a sintaxe do `taskset`. Se usar afinidade, escolha núcleos físicos distintos para aplicação e gerador, sem usar os dois threads do mesmo núcleo em grupos diferentes.

```sh
mise run perf -- --backend rust --read-http-rps 6000 --duration 45 --vus 512
mise run perf -- --backend go --read-http-rps 6000 --duration 45 --vus 512
```

Para medir os marcos no servidor e repetir o mesmo cenário com outro intervalo de consulta:

```sh
mise run perf -- --profile baseline --backend rust --server-timing
mise run perf -- --profile baseline --backend rust --server-timing --poll-ms 50
```

`--server-timing` adiciona triggers apenas à base descartável da jornada de aprovação. Eles registram, na própria transação, os instantes de submissão, suspensão, decisão, gravação do deploy e conclusão do workflow. Os percentis SQLite medem intervalos entre esses marcos; os percentis do k6 medem quando o cliente observa o resultado via HTTP. Os triggers adicionam trabalho ao SQLite: compare campanhas com a mesma configuração de instrumentação. Reduzir o intervalo de consulta pode reduzir a espera do cliente e aumentar o número de requisições.

## Critérios

- Zero iterações descartadas ou interrompidas; 100% das chegadas oferecidas devem terminar com sucesso. O relatório distingue a contagem planejada da observada: o k6 pode agendar uma chegada adicional no limite da janela.
- p95 da iteração completa abaixo de 300 ms em leitura e de 8 s na aprovação. São limites iniciais de smoke, sem equivalência com um SLO de produção.
- Cada jornada concluída deve corresponder a uma solicitação aprovada, um evento final e um deploy simulado no SQLite. Depois da drenagem, não devem sobrar jobs prontos, reservados ou intenções não entregues. Jobs futuros de timeout são esperados, inclusive após a conclusão antecipada (comportamento do beta).
- `ladder` retorna falha se encontrar degrau não saudável. O relatório preserva os degraus anteriores. Se o último degrau passar, a capacidade saudável observada é um limite inferior. Com cinco usuários virtuais, descartes também podem indicar saturação do gerador; não significam por si só um limite do Gate.
- Para delimitar a capacidade de leitura, repita o maior degrau saudável em janelas mais longas e confira o primeiro degrau acima que falha. Registre as requisições HTTP `200` por segundo, p95/p99, descartes, VUs e CPU do servidor e do k6. Se o k6 esgotar CPU ou VUs antes do servidor, reporte a capacidade confirmada como limite inferior para o backend.

## Ler e comparar os resultados

O [workflow](../.github/workflows/performance.yml) executa Rust e Go em sequência no mesmo runner e guarda os relatórios por 30 dias, inclusive quando uma fase falha. Consulte o resumo, o SHA e o artefato na página da execução. Cada campanha gera:

| Arquivo | Conteúdo |
| --- | --- |
| `summary.md` | Taxa alvo, jornadas concluídas/s e requisições HTTP/s; oferecidas, iniciadas, concluídas, incompletas e descartadas; latências p50/p95/p99/máximo por operação; códigos HTTP, erros de jornada, fila, armazenamento e recursos |
| `summary.json` | Métricas estruturadas (`schema_version: 3`), backend, SHA, ambiente, tamanho do binário e checagem do SQLite |
| `<fase>/k6.json` | Métricas e metadados do k6, sem os dados de preparação das sessões |
| `<fase>/resources.csv` | Amostras por segundo: processos HTTP/worker/scheduler/k6, RSS, CPU acumulada, jobs prontos/futuros/reservados, idade do job pronto mais antigo, workflows em espera e intenções pendentes |

Compare a mesma versão do perfil, toolchain e runner. Para mudanças importantes, execute a base e a candidata pelo menos três vezes em condições equivalentes; compare a mediana do p95/p99 entre rodadas, o número de chegadas atendidas, os limites de recursos e o comportamento da fila. A leitura mede uma solicitação aquecida, sem um histórico grande. A amostra de recursos acompanha o processo principal do scheduler, sem somar subprocessos de curta duração. O teste compartilha máquina com o k6 e usa loopback, sem TLS e sem renderização do navegador. Preserve esses limites ao interpretar os resultados.

Para extrair uma linha por fase dos relatórios que vai comparar (com `jq`):

```sh
jq -r '(.backend // "rust") as $backend | .commit as $sha | .phases[] |
  [$backend, $sha, .scenario, .arrivals_per_second, .completed, .dropped,
   .metrics.gate_journey_ms["p(95)"], .metrics.gate_journey_ms["p(99)"]] | @tsv' \
  target/performance/*/summary.json
```

## Versões e esteira

Versões verificadas em 2 de dezembro de 2026: [Node.js 26.14.0](https://nodejs.org/dist/index.json), [k6 2.4.0](https://github.com/grafana/k6/releases/tag/v2.4.0), [mise 2026.12.1](https://github.com/jdx/mise/releases/tag/v2026.12.1) e imagem oficial [Ubuntu 26.04](https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2604-Readme.md). Actions fixadas aos SHAs dos releases [checkout 7.0.1](https://github.com/actions/checkout/releases/tag/v7.0.1), [mise-action 5.5.0](https://github.com/jdx/mise-action/releases/tag/v5.5.0) e [upload-artifact 7.0.2](https://github.com/actions/upload-artifact/releases/tag/v7.0.2).

## Capacidade de leitura autenticada

Em 3 de dezembro de 2026, **Rust e Go entregaram 12.000 requisições HTTP 200/s em duas rodadas de 45 s cada**, sem descartes. Rust falhou nas três tentativas a 13.000 req/s. Go passou em três de quatro a 13.000 req/s e falhou nas duas tentativas a 14.000 req/s. Assim, 12.000 req/s foi a maior taxa confirmada nas duas versões pelo critério de duas rodadas de 45 s sem perdas. Os limites foram medidos para esta configuração completa, incluindo o gerador de carga.

**Ambiente.** Execução local sequencial dos dois binários release do commit `0ba51754d0aa50a23fc683a8716097007848397c`. Linux 7.3 x86-64, 12 núcleos físicos, 24 CPUs lógicas e cerca de 61 GiB de RAM visível ao sistema. A aplicação e o k6 usaram seis núcleos físicos distintos cada, um thread por núcleo, na mesma máquina. Rust 1.100.0, Go 1.27.4, Node 26.14.0, Python 3.14.10, k6 2.4.0 e mise 2026.12.1. SQLite em WAL sobre Btrfs, uma base descartável por rodada, um worker com concorrência 1, scheduler real e NATS desativado.

**Carga.** HTTP em loopback, sem TLS, 50% lista filtrada e 50% detalhe da mesma aprovação sintética aquecida. Uma iteração faz dois GETs em sequência. Login, aquecimento e tempo de preparação ficam fora da medição de requisições. O k6 limita os VUs a 512–1.536 conforme o degrau. Critério: todas as chegadas concluídas, sem erros ou descartes, e p95 da iteração abaixo de 300 ms.

| Backend / degrau | Duração por rodada | HTTP 200/s | Iterações descartadas por rodada | p95 / p99 da iteração (ms) | Pico de CPU servidor / k6 (núcleos) | Pico de VUs / limite |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Rust · 12.000, 2/2 | 45 s | 12.000,1 | 0 | 3 / 5–6 | 4,63–4,72 / 2,75–2,81 | 23–68 / 768 |
| Rust · 13.000, 0/2 | 25 e 35 s | 12.181,6–12.391,2 | 10.231–10.655 | 129–134 / 132–141 | 5,51 / 2,94–2,98 | 768 / 768 |
| Rust · 13.000, reteste com mais VUs, 0/1 | 45 s | 10.418,3 | 58.089 | 499 / 690 | 5,50 / 3,18 | 1.536 / 1.536 |
| Go · 12.000, 2/2 | 45 s | 12.000,1 | 0 | 2 / 3–22 | 3,90–3,94 / 2,63–2,66 | 10–12 / 1.536 |
| Go · 13.000, 3/4 | 30 ou 45 s | 12.944,3–13.000,1 | 0 ou 1.254 | 2–5 / 5–190 | 4,35–5,51 / 2,93–3,62 | 12–1.536 / 1.536 |
| Go · 14.000, 0/2 | 25 e 30 s | 12.149,2–13.557,3 | 6.641–23.136 | 278–291 / 412–422 | 5,54–5,70 / 3,71–4,06 | 1.024 / 1.024 e 1.524 / 1.536 |

O aproveitamento `N/M` indica rodadas que passaram. Os picos de CPU vêm de amostras de aproximadamente um segundo. Cada confirmação a 12.000 req/s registrou **540.004 respostas HTTP 200**. Nessa taxa, o p95 da lista e do detalhe foi de **1,27–1,28 ms / 1,52–1,53 ms** em Rust e **0,68–0,77 ms / 0,69–0,77 ms** em Go. O RSS de pico do servidor foi de **74–80 MiB** em Rust e **103–109 MiB** em Go; as confirmações usaram limites de VUs diferentes.

Todas as requisições medidas nos degraus da tabela retornaram HTTP 200. Nos degraus com falha, a fila de requisições em voo cresceu, o servidor chegou a usar 5,5–5,7 dos seis núcleos e o k6 atingiu ou se aproximou do limite de VUs. Aumentar o limite de 768 para 1.536 VUs não fez Rust passar a 13.000 req/s. No Go, uma falha inicial a 6.000 req/s com 512 VUs não se repetiu com 768. Esses resultados delimitam a capacidade deste teste de leitura; não medem a capacidade de escrita nem um limite isolado do servidor.

**Reproduzir.** Em uma máquina com a mesma topologia de CPU, repita duas vezes as janelas de 45 s e alterne a ordem dos backends. Use listas equivalentes da sua máquina caso a numeração dos núcleos seja diferente. Repita a 13.000 e 14.000 req/s para testar a fronteira.

```sh
mise run perf -- --backend rust --read-http-rps 12000 --duration 45 --vus 768 --app-cpus 0-5 --k6-cpus 6-11
mise run perf -- --backend go --read-http-rps 12000 --duration 45 --vus 1536 --app-cpus 0-5 --k6-cpus 6-11
```

## Diagnóstico da retomada

A reconciliação roda a cada 100 ms no próprio worker. Ela usa um índice parcial para encontrar as intenções pendentes e grava, em uma transação por lote, os vínculos e as confirmações de entrega. Não há espera para o lote encher. O SQLite roda em WAL nos dois backends.

No perfil padrão, o worker consulta a fila a cada segundo quando está ocioso. A [opção NATS no Go](desenvolvimento-local.md#acordar-o-worker-go-com-nats-core) permite acordá-lo assim que um job fica disponível. Use a latência do POST de decisão para avaliar o caminho síncrono e o intervalo da confirmação ao deploy para avaliar a retomada. Compare campanhas com o mesmo perfil, versão de métricas e configuração do worker.
