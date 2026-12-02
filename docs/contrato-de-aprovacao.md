# Contrato de aprovação

## Pessoas e jornada

| Ator | Responsabilidade |
| --- | --- |
| Solicitante | Submete serviço, versão, ambiente e justificativa. Acompanha as próprias solicitações. |
| Aprovador | Consulta a fila atribuída e aprova ou rejeita. Pode solicitar uma liberação própria, mas ela deve ser decidida por outro aprovador elegível. |
| Worker | Suspende e retoma o workflow, aplica expiração e registra efeitos simulados recuperáveis. |

A demo começa com duas identidades locais e um catálogo mínimo de serviços fictícios. A solicitação nasce com um aprovador fixado e um prazo de 24 horas em UTC. Validar versão, ambiente e justificativa no servidor. O cliente não escolhe autor, papel, aprovação, data de expiração ou estado.

## Estados e regras

| Estado | Gatilho | Resultado visível |
| --- | --- | --- |
| Pendente | Solicitação persistida | Detalhes, prazo, responsável e histórico. A fila pode estar iniciando a execução. |
| Aprovada | Aprovador elegível confirma antes do prazo | Decisão final, seguida do resultado do deploy simulado. |
| Rejeitada | Aprovador elegível rejeita antes do prazo, com motivo | Decisão, autor, motivo e horário. |
| Expirada | Prazo chega sem decisão vencedora | Expiração com data e evento de sistema. |

Estados finais são imutáveis. À hora exata do prazo, a expiração vence. A ordem oficial usa o relógio no momento da operação transacional. Aprovação tardia ou uma segunda decisão conflitam com o estado atual. Uma decisão aprovada continua válida se o efeito simulado falhar. A interface mostra o efeito como pendente, concluído ou falho de forma independente. Rejeição e expiração não criam efeito de deploy.

## Superfícies web

| Entrada | Ação |
| --- | --- |
| `GET /login` e `POST /login` | Entrar com uma conta local. |
| `POST /logout` | Encerrar a sessão. |
| `GET /approvals` | Listar solicitações visíveis e filtrar por estado. |
| `GET /approvals/new` e `POST /approvals` | Exibir formulário e criar uma solicitação. |
| `GET /approvals/{id}` | Exibir situação, prazo, histórico e ações permitidas. |
| `POST /approvals/{id}/decision` | Validar e persistir aprovação ou rejeição. |

Usar sessão, proteção CSRF e autorização server-side. Detalhe fora da visibilidade retorna 404. Usuário com visibilidade e sem permissão de decidir recebe 403. Sessão ausente volta ao login. A validação reapresenta o formulário com erros de campo. Uma decisão concorrente devolve conflito e oferece o resultado atual. Um mesmo identificador de envio, vinculado ao solicitante, retorna a solicitação já criada se o formulário for reenviado. Um replay da mesma decisão com a mesma chave e conteúdo retorna a decisão já aplicada. Reutilizar chave com conteúdo diferente gera conflito.

## Persistência e recuperação

- `users` mantém identidade e papel. `approval_requests` mantém serviço, versão, ambiente, solicitante, aprovador, prazo e estado canônico.
- `approval_events` guarda criação e decisão/expiração com ator, data e motivo. A alteração de estado e o evento final pertencem à mesma transação. Aplicar atualização condicional em pendente e restrição de unicidade para o evento final.
- As tabelas do Laravel guardam jobs, falhas e execução/etapas do workflow. Uma chave estável por aprovação identifica a execução e permite reconciliar sua criação depois de uma falha.
- Validar na primeira etapa técnica se start/resume podem compartilhar a transação ou se uma caixa de entrada persistida elimina a corrida entre estado de negócio e sinal. Se a versão fixada não der essa garantia, gravar a intenção de início ou retomada na transação do negócio e processá-la via job idempotente com reconciliação de pendências. Provar queda após commit e antes do despacho.
- O workflow consulta a decisão durável ao iniciar e retomar. Um sinal duplicado só acorda a execução. Um sinal que chegue cedo não substitui a leitura do estado canônico. Usar a espera/timeout do framework e explicitar a estratégia comprovada para início, sinal antecipado e expiração.
- O deploy simulado faz uma gravação local com unicidade por solicitação. Uma falha depois dessa gravação e antes do ACK do job deve poder ser repetida sem novo efeito. Efeitos externos futuros exigem idempotência no destino ou reconciliação explícita.
