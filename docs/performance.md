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

O k6 oferece chegadas em taxa constante com até cinco usuários virtuais por fase. Uma iteração de consulta abre lista filtrada e detalhe. Uma iteração de aprovação cria a solicitação, aguarda o workflow suspender, decide em outra sessão e consulta o detalhe até observar a execução concluída e o deploy gravado. O k6 consulta a cada 250 ms. O relatório apresenta separadamente o ciclo inteiro, o POST de decisão, o tempo até a suspensão e o tempo da decisão (início e resposta HTTP) até o deploy observado. Uma iteração pode fazer várias requisições.

## Critérios

- Zero iterações descartadas ou interrompidas; 100% das chegadas oferecidas devem terminar com sucesso. O relatório distingue a contagem planejada da observada: o k6 pode agendar uma chegada adicional no limite da janela.
- p95 da iteração completa abaixo de 300 ms em leitura e de 8 s na aprovação. São limites iniciais de smoke, sem equivalência com um SLO de produção.
- Cada jornada concluída deve corresponder a uma solicitação aprovada, um evento final e um deploy simulado no SQLite. Depois da drenagem, não devem sobrar jobs prontos, reservados ou intenções não entregues. Jobs futuros de timeout são esperados, inclusive após a conclusão antecipada (comportamento do beta).
- `ladder` retorna falha se encontrar degrau não saudável. O relatório preserva os degraus anteriores. Se o último degrau passar, a capacidade saudável observada é um limite inferior. Com cinco usuários virtuais, descartes também podem indicar saturação do gerador; não significam por si só um limite do Gate.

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

## Diagnóstico da retomada

A reconciliação roda a cada 100 ms no próprio worker. Ela usa um índice parcial para encontrar as intenções pendentes e grava, em uma transação por lote, os vínculos e as confirmações de entrega. Não há espera para o lote encher. O SQLite roda em WAL nos dois backends.

No perfil padrão, o worker consulta a fila a cada segundo quando está ocioso. A [opção NATS no Go](desenvolvimento-local.md#acordar-o-worker-go-com-nats-core) permite acordá-lo assim que um job fica disponível. Use a latência do POST de decisão para avaliar o caminho síncrono e o intervalo da confirmação ao deploy para avaliar a retomada. Compare campanhas com o mesmo perfil, versão de métricas e configuração do worker.
