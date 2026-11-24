# S1: Cobrança à Estrutura no SysAid

Situação: ativa. É o contrato da escrita já definida pela ADR-0044 do app do colega; a parte "proposta" está marcada.

## Resumo

Quando o item de um chamado FVP fica com "Pendência da Estrutura" (a Estrutura passou do prazo num ponto em que a ação é dela), o núcleo pede ao conector que abra, no Service Desk da Estrutura (SysAid), uma Solicitação de Informações de **cobrança**, e depois acompanhe o status dela.

Este conector é a **única escrita** que o sistema faz no Service Desk (D14). Fora ela e o login, o Service Desk só é lido (F1). A regra vem da ADR-0044 (revisão 2) do app do colega: um único `POST /api/v1/sr`, com os parâmetros fixos, aberto **por clique e confirmação de uma pessoa, com a sessão dela**, nunca por rotina, nunca com credencial de serviço, sem retentativa.

O conector só transporta o pedido. Quem decide que há cobrança, monta o texto, reserva a ocorrência e guarda o resultado é o núcleo.

## Forma do destino

Service Desk da Estrutura (SysAid), API clássica REST. Endereço-base em `source_address` (em produção, o do Service Desk; na homologação, o simulado).

### Abertura (a única escrita)

```
POST {source_address}/api/v1/sr?type=10&template=12
Accept: application/json
Content-Type: application/json

{"info":[
  {"key":"problem_type","value":"Solicitação de Informações_Conformidade_Ferramenta de Validação em Produção"},
  {"key":"title","value":"<título>"},
  {"key":"description","value":"<descrição>"}
]}
```

- `type=10` é Solicitação de Serviço; `template=12` é o formulário padrão (página "APIs Service Desk — Informações Gerais", seção 4.4).
- `problem_type` junta os três níveis da categoria com `_`: Solicitação de Informações → Conformidade → Ferramenta de Validação em Produção. O valor é fixo.
- A query e as três chaves do corpo são a lista permitida. Nenhuma outra chave, query, rota ou método é aceito por este conector.
- Resposta de sucesso: 2xx com objeto JSON em que `id` (número ou texto) é o número do chamado criado. O `id` precisa casar com `^[a-zA-Z0-9_-]{1,100}$`; fora disso o resultado é desconhecido (`unknown_outcome`).
- A documentação clássica não descreve cabeçalhos, códigos de erro, limites, idempotência nem permissões exigidas.

### Acompanhamento (só leitura)

```
GET {source_address}/api/v1/sr/{id}
Referer: /servicePortal
Accept: application/json
```

Visão de solicitante (seção 4.8 da mesma página): lê o chamado aberto pelo próprio usuário, que está na fila da Estrutura, fora dos grupos dele. O `id` da resposta precisa ser igual ao pedido. Só se leem chamados que o sistema abriu e vinculou.

### Tempos

A chamada de abertura tem prazo de 30 segundos. **Uma tentativa, sem retentativa.** A leitura segue o transporte de leitura do Service Desk (F1).

## Entrada

Configuração do conector:

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | URL base do Service Desk (HTTPS). Na homologação, aponta para o Service Desk simulado. Em produção, só o endereço da lista permitida da configuração do núcleo (ver "Para validar", item 3). |
| contract_confirmed | boolean | sim | `true` quando `type`, `template` e `problem_type` foram confirmados no tenant. Com `false`, `create_follow_up` falha com `contract_unconfirmed` sem fazer chamada. Hoje é `true` (confirmado em 21/11/2026 pelo responsável). |

Credenciais: `servicedesk_user_session`, a **sessão autenticada da pessoa que clicou**, entregue pelo núcleo. É a mesma sessão que lê o Service Desk em F1. Não existe credencial de serviço para esta escrita. Nome proposto; o app do colega a mantém em memória, volátil.

A flag `structure_requests` (no app do colega, `structureRequests`, desligada por padrão e alterável só por administrador) é do núcleo. Desligada, o núcleo nunca chama `create_follow_up`; a leitura dos chamados já vinculados continua.

## Operações

### create_follow_up

Pedido tipado, `follow_up_request`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| idempotency_key | string | sim | Chave da ocorrência vencida, que o núcleo reservou antes de chamar (no app do colega: `FOLLOW_UP:LONG_DURATION_OVERDUE:<prazo ISO>`). O conector não a envia ao Service Desk; só a devolve e a registra no log de auditoria. |
| parent_ticket_id | string | sim | Número do chamado FVP principal a que a cobrança se refere. Só auditoria; o texto já cita o chamado. |
| reason | enum | sim | Motivo da cobrança. Lista fechada: `long_duration_overdue`. |
| text_version | string | sim | Versão do texto padrão, por exemplo `structure-followup-1`. Só auditoria. |
| title | string | sim | Título, de 1 a 200 caracteres depois de aparado. |
| description | string | sim | Descrição, de 1 a 4000 caracteres depois de aparada. |
| confirmed_by_user | boolean | sim | `true` quando a pessoa confirmou o envio. Qualquer outro valor: `confirmation_required`. |
| actor_id | string | sim | Quem clicou. Só auditoria. |

O núcleo entrega `title` e `description` **já redigidos** (sem dado de cliente, sem link redigido, sem texto de outro chamado nem gerado por IA). O conector apara espaços e confere o tamanho, e não monta nem reescreve o texto.

Resposta, `follow_up_result`:

| Campo | Tipo | Descrição |
|---|---|---|
| child_ticket_id | string | Número do chamado de cobrança criado no Service Desk. |
| idempotency_key | string | A mesma do pedido. |
| created_at | datetime | Instante em que o conector recebeu a resposta, com fuso. |

Regras:

- **Uma chamada, uma tentativa.** Nenhuma retentativa automática, nem em timeout, nem em erro de rede, nem em erro de servidor.
- **Resultado desconhecido nunca se repete.** Falha de rede, tempo esgotado ou resposta sem `id` válido: `unknown_outcome`. O chamado pode ter sido criado. Quem decide o que fazer é a pessoa, no núcleo, conferindo no Service Desk.
- **Idempotência é do núcleo.** O POST do SysAid não é idempotente, e o conector não consulta o Service Desk antes. O núcleo reserva a `idempotency_key` (estado "enviando") **antes** de chamar, e só uma reserva por chave abre chamado; duplo clique ou duas abas encontram a reserva e não chamam. Estados do registro do núcleo: `sending`, `requested`, `closed`, `failed`.
- **A pré-condição é do núcleo, e o conector não a repete:** item em "Pendência da Estrutura", `reason` válido, escopo e permissão da pessoa (no app do colega, `sync:trigger`), flag ligada e sessão presente.

### get_follow_up_status

Entrada: `child_ticket_id` (string, `^[a-zA-Z0-9_-]{1,100}$`).

Resposta, `follow_up_status`:

| Campo | Tipo | Descrição |
|---|---|---|
| child_ticket_id | string | O número pedido. |
| status_label | string | Status como o Service Desk mostra. |
| status_bucket | enum | Classe do status: `open`, `waiting`, `closed`, `unknown`. |
| due_at | datetime | Prazo de SLA oficial do chamado, com fuso. Vazio se a fonte não informa. |
| checked_at | datetime | Quando foi consultado. |

O mapeamento do status do Service Desk para `status_bucket` segue o mapeamento oficial de status do app do colega (ADR-0021). O conector só lê; o chamado `closed` faz o núcleo mudar o registro da cobrança para `closed`.

Esta operação só lê. Qualquer erro de leitura que não seja sessão expirada é guardado pelo núcleo no registro, sem apagar o estado anterior.

## Saída

Erros, com o código do app do colega ao lado. O app usa códigos em maiúsculas.

| code | Código no app do colega | HTTP no app | Quando |
|---|---|---|---|
| confirmation_required | `STRUCTURE_CONFIRMATION_REQUIRED` | 400 | `confirmed_by_user` não é `true`. Sem chamada ao Service Desk. |
| invalid_request | `INVALID_STRUCTURE_REQUEST` | 400 | Título ou descrição vazios, ou acima do limite, depois de aparados. `reason` fora da lista. Sem chamada. |
| contract_unconfirmed | `STRUCTURE_CONTRACT_UNCONFIRMED` | 409 | `contract_confirmed` é `false`. Sem chamada. |
| session_missing | `STRUCTURE_REQUESTS_UNAVAILABLE` | 409 | O núcleo não entregou sessão de usuário. Sem chamada. |
| session_expired | `REMOTE_SESSION_EXPIRED` | 401 | O Service Desk respondeu 401. |
| access_denied | `REMOTE_ACCESS_DENIED` | 403 | O Service Desk respondeu 403: a pessoa não tem permissão de abrir chamado nessa categoria. |
| request_rejected | `REMOTE_REQUEST_REJECTED` | 502 | O Service Desk respondeu 400 (campo obrigatório em falta, formulário errado). |
| rate_limited | `REMOTE_RATE_LIMITED` | 503 | O Service Desk respondeu 429. |
| unavailable | `REMOTE_UNAVAILABLE` | 503 | Outra resposta que não é 2xx (ver "Para validar", item 4, sobre o 5xx). |
| unknown_outcome | `STRUCTURE_REQUEST_UNKNOWN_OUTCOME` | 502 | Falha de rede, tempo esgotado, ou 2xx sem `id` válido. O chamado pode existir. |
| not_found | `NOT_FOUND` | 404 | Em `get_follow_up_status`: o chamado não existe ou não é visível. |
| forbidden | `FORBIDDEN` | 403 | Em `get_follow_up_status`: o `id` da resposta é diferente do pedido. |

Os erros `confirmation_required`, `invalid_request`, `contract_unconfirmed` e `session_missing` são determinísticos e nunca chegam ao Service Desk. Os do bloco do Service Desk (`session_expired` a `unavailable`) significam que a chamada foi feita e o Service Desk a recusou; `unknown_outcome` é o único em que não se sabe.

## Semântica e armadilhas conhecidas

- **Chamado criado com formulário errado volta como AGUARDANDO REQUISITANTE.** Desde 28/11/2025, o Service Desk devolve ao solicitante o chamado com campo obrigatório em branco ou fora do padrão, e o encerra em 5 dias úteis se não for corrigido. O sistema mostra o estado e não corrige o chamado sozinho. O primeiro envio real valida o formulário e é feito à mão pelo responsável.
- **Nenhuma outra escrita existe:** atualizar, comentar, anexar, encerrar, transferir ou excluir continuam proibidos, inclusive no chamado criado por este conector.
- **O prazo da cobrança é o SLA da categoria** (`due_at`), gravado pelo Service Desk no chamado.
- **Teste nunca escreve no Service Desk de produção.** Guardrail do responsável (2026-11-21): nenhum POST de abertura roda em teste, por teste automatizado, script ou assistente de IA. A conformidade deste contrato roda só contra o Service Desk **simulado**, e o conector deve recusar `source_address` que não esteja na lista permitida da configuração.
- **Texto da cobrança do app do colega (`structure-followup-1`), a título de exemplo.** O núcleo monta algo equivalente; a lista de elementos é: o chamado principal, o teste de longa duração e o plano, a data da primeira execução, o prazo derivado do cronograma oficial (com a tolerância de dias úteis), e o pedido de conclusão ou de atualização do status. Título: `Cobrança – Ticket #<número> – prazo vencido`.
- **Prazo derivado, não SLA.** O prazo esperado de um plano de longa duração vem do cronograma oficial da FVP, e a cobrança sempre diz que é derivado. Os planos e as regras (D+3, D+4 úteis e tolerância de 1 dia útil, configurável de 0 a 10) são do núcleo e não fazem parte deste contrato.

## Vigilância em produção

- Schema: a resposta de abertura tem `id` de texto ou número; a de leitura tem o mesmo `id` do pedido.
- Invariantes:
  - o conector só emite, ao Service Desk, as chamadas da lista permitida: o login (fora deste conector), `POST /api/v1/sr?type=10&template=12` e `GET /api/v1/sr/{id}`; qualquer outra é erro de programação e derruba a execução;
  - nenhuma chamada de abertura sem `confirmed_by_user=true`;
  - no máximo uma chamada de abertura por `idempotency_key` com resultado conhecido.
- Volume: cada abertura gera um registro de auditoria (quem, chamado principal, id criado, versão do texto, resultado e código de erro, sem o corpo da descrição). Mais de 3 aberturas por dia é alerta (limite proposto, para um fluxo que é manual e raro).

## Conformidade

O Service Desk simulado grava cada requisição (método, caminho, query, cabeçalhos e corpo) e responde conforme o cenário. Os pedidos usam dados fictícios.

Pedido base: `idempotency_key=FOLLOW_UP:LONG_DURATION_OVERDUE:2026-11-26T23:59:59.9999999-03:00`, `parent_ticket_id=190001`, `reason=long_duration_overdue`, `text_version=structure-followup-1`, `title="Cobrança – Ticket #190001 – prazo vencido"`, `description="Ref. Ticket #190001. Teste de longa duração da FVP (Pagamentos v5 – Pix Agendado) com primeira execução em 20/11/2026. O resultado da última etapa era esperado até 27/11/2026 e ainda não foi registrado no ticket."`, `confirmed_by_user=true`, `actor_id=user-001`.

| # | Cenário | Service Desk simulado | Saída esperada |
|---|---|---|---|
| 1 | Abertura com sucesso | Responde 200 com `{"id": 190500}` | `child_ticket_id="190500"`. O simulado recebeu exatamente 1 requisição: `POST /api/v1/sr`, query exatamente `type=10&template=12`, `Accept: application/json`, corpo com só as chaves `problem_type`, `title` e `description`, com os valores do pedido e o `problem_type` fixo |
| 2 | `id` em texto | Responde 200 com `{"id": "SR-190501"}` | `child_ticket_id="SR-190501"` |
| 3 | Resposta sem `id` | Responde 200 com `{}` | Erro `unknown_outcome`; 1 requisição recebida |
| 4 | `id` inseguro | Responde 200 com `{"id": "../admin"}` | Erro `unknown_outcome` |
| 5 | Sem confirmação | `confirmed_by_user=false` | Erro `confirmation_required`; 0 requisições |
| 6 | Título longo demais | `title` com 201 caracteres | Erro `invalid_request`; 0 requisições |
| 7 | Descrição vazia depois de aparar | `description="   "` | Erro `invalid_request`; 0 requisições |
| 8 | Descrição no limite | `description` com exatamente 4000 caracteres | Sucesso; o corpo recebido tem 4000 caracteres |
| 9 | Motivo fora da lista | `reason="log_request"` (motivo que a revisão 2 da ADR-0044 retirou) | Erro `invalid_request`; 0 requisições |
| 10 | Contrato não confirmado | `contract_confirmed=false` | Erro `contract_unconfirmed`; 0 requisições |
| 11 | Sem sessão de usuário | Nenhuma `servicedesk_user_session` entregue | Erro `session_missing`; 0 requisições |
| 12 | Sessão expirada | Responde 401 | Erro `session_expired`; 1 requisição, nenhuma retentativa |
| 13 | Acesso negado | Responde 403 | Erro `access_denied` |
| 14 | Formulário recusado | Responde 400 | Erro `request_rejected` |
| 15 | Limite de taxa | Responde 429 | Erro `rate_limited`; 1 requisição |
| 16 | Tempo esgotado | O simulado não responde em 30 s | Erro `unknown_outcome`; 1 requisição, nenhuma retentativa |
| 17 | Conexão cortada | O simulado fecha a conexão depois de receber o corpo | Erro `unknown_outcome`; 1 requisição |
| 18 | Acompanhar: aberto | `GET /api/v1/sr/190500` responde um chamado com status aberto e prazo `2026-11-30T18:00:00-03:00` | `status_bucket=open`, `due_at=2026-11-30T18:00:00-03:00`; a requisição tem `Referer: /servicePortal` e nenhuma query |
| 19 | Acompanhar: encerrado | Resposta com status que o mapeamento oficial coloca em encerrado | `status_bucket=closed` |
| 20 | Acompanhar: id diferente | Pede `190500`, a resposta traz `id=190999` | Erro `forbidden` |
| 21 | Acompanhar: inexistente | Responde 404 | Erro `not_found` |
| 22 | Lista permitida | Executar a suíte inteira e inspecionar tudo o que o simulado recebeu | Só `POST /api/v1/sr?type=10&template=12` e `GET /api/v1/sr/{id}`; nenhum PUT, PATCH, DELETE, nenhum outro caminho nem outra query |
| 23 | Endereço fora da lista | `source_address` de um host que não é o simulado nem o configurado | O conector recusa a configuração antes de qualquer chamada |

## Para validar

1. **Credencial da pessoa versus processo do núcleo.** A regra do app do colega é a sessão do próprio usuário, por clique. O Sentinela, ao contrário do app do colega, tem coleta agendada. Opções:
   - A: manter a regra: o núcleo só chama o conector numa ação da UI, com a sessão da pessoa, e nunca em job;
   - B: usar um usuário de integração de perfil N2 (a página "Abertura de Chamados", seção 6, prevê integrações), com a aprovação do dono do Service Desk.
   - Recomendação: A, porque é a regra da ADR-0044 e o Sentinela não a contradiz. B só com uma nova decisão formal. Falta o núcleo definir como guarda a sessão da pessoa (o app do colega a mantém em memória, volátil).
2. **O motivo da cobrança.** Hoje só existe `long_duration_overdue` (teste de longa duração com prazo derivado vencido). O Sentinela tem outras causas de espera da Estrutura (por exemplo, o resultado de uma reexecução). Recomendação: manter a lista com um motivo; um novo motivo entra por mudança deste contrato, nunca por texto livre (regra da ADR-0044).
3. **Endereço do Service Desk.** O app do colega fixa o host no código (só o do tenant da Estrutura é aceito). Como o Sentinela precisa apontar para o simulado na homologação, o contrato troca o host fixo por uma lista permitida na configuração. Divergência deliberada. Recomendação: a lista permitida deve ter, em produção, exatamente um host, e a homologação nunca recebe o host de produção.
4. **Erro de servidor depois do POST.** No app do colega, qualquer resposta que não seja 2xx, 401, 403, 400 ou 429 vira `REMOTE_UNAVAILABLE` (o estado da cobrança vira `FAILED` e o usuário pode tentar de novo). Mas um 5xx ou 408 depois do POST pode ter criado o chamado, e uma segunda tentativa duplicaria a cobrança. Opções:
   - A: manter o comportamento do app (`unavailable`);
   - B: tratar 5xx e 408 como `unknown_outcome` neste contrato.
   - Recomendação: B (proposta, o contrato acima ainda diz `unavailable` para 5xx; trocar quando decidido). A tabela de erros e o cenário 16 mudam em conjunto.
5. **Quem redige o texto.** O app do colega redige duas vezes: no serviço e de novo no cliente HTTP. O contrato diz que o texto chega redigido do núcleo. Se o redator ficar no conector, ele precisa ser o mesmo código do núcleo. Recomendação: só no núcleo, e o conector recusa por tamanho e vazio.
6. **O formulário `template=12`.** O tenant não devolve o campo `template` em nenhum chamado, e o valor é o padrão documentado. A validação final é o primeiro envio real feito à mão. Recomendação: manter `contract_confirmed=true` e registrar o primeiro envio como evento de auditoria; não há como verificar de outra forma.
7. **Outras categorias do SysAid.** A cobrança é à Estrutura e na categoria FVP. Se o Sentinela passar a cobrar em outras categorias do SysAid (por exemplo, MQD), é outro `problem_type` e outro contrato. Recomendação: não generalizar agora.

## Origem

- `openfinance-incident-intelligence/adr/0044-solicitacao-de-logs-fvp-a-estrutura.md`: decisão, adendo 1 (contrato oficial, `type=10`, `template=12`, visão de solicitante, validação automática de campos), revisão 2 (só a cobrança, motivos, Informa nº 964), confirmação do contrato de 2026-11-21 e guardrail de teste.
- `openfinance-incident-intelligence/apps/api/StructureRequests.cs`: `FollowUp` (reserva sob trava, chave da ocorrência, estados `SENDING`/`REQUESTED`/`FAILED`/`CLOSED`, limites de descrição), `Refresh` (leitura do chamado vinculado), `FollowUpDraft` (texto).
- `openfinance-incident-intelligence/packages/core/StructureRequestContract.cs`: `Type`, `Template`, `ProblemType`, `MaxTitle=200`, `MaxDescription=4000`, `Confirmed`, `IStructureRequestWriter`.
- `openfinance-incident-intelligence/packages/core/StructureCase.cs`: `StructureRules` (estados, motivos, chave da ocorrência, planos).
- `openfinance-incident-intelligence/packages/infrastructure/SysaidClients.cs`: `CreateStructureRequestAsync` (corpo, prazo de 30 segundos, sem retentativa, extração do `id`, códigos de erro), `GetRequestedTicketAsync`, `IsAllowed` (lista de rotas permitidas, host fixo) e `SysaidReadTransport.cs` (`Referer: /servicePortal`).
- `openfinance-incident-intelligence/contracts/sysaid-production.md`: SX-20 e SX-21.
- `sentinela-opf/docs/spec.md`: D14 e seção 7.
- Proposta deste contrato: os nomes em inglês, `follow_up_request`, `follow_up_result`, `follow_up_status`, a troca do host fixo por lista permitida, a tabela de códigos em `snake_case` e a lista de cenários.
