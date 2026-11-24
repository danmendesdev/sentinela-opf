# S3: Item no Azure DevOps

Situação: ativa. A base é o que o app do colega já faz com as ações do roadmap regulatório (a classe `WorkspaceConnectors`, método `SyncAzure`). O que o app não faz e este contrato acrescenta está marcado como **proposta**, e as diferenças estão em "Divergências com o app do colega".

## Resumo

O núcleo pede que exista um *work item* no Azure DevOps para um **problema** ou para um **item do roadmap**, e acompanha o estado dele. O conector garante um work item por pedido (cria se não existe, reaproveita se existe), mantém o título em sincronia sem sobrescrever uma mudança feita do outro lado, e devolve o estado.

Pela D14, é um conector de saída distinto. O roadmap é mostrado na tela, e o envio **não é automático por padrão**. O núcleo decide quando chamar, monta o título e a descrição, guarda o vínculo (o id do work item), a linha de base do título e o registro de envio incerto. O conector não conhece tema, etapa nem marco.

Operações: `ensure_work_item` e `get_work_item_status`.

## Forma do destino

API REST do Azure DevOps Services, versão `7.1`, na raiz `https://dev.azure.com/{organization}/{project}`. A autenticação é por token do Microsoft Entra (fluxo de credenciais de cliente), obtido assim:

```
POST {identity_address}/{tenant_id}/oauth2/v2.0/token
client_id=<client_id>&client_secret=<segredo>&grant_type=client_credentials&scope=499b84ac-1321-427f-aa17-267ca6975798/.default
```

O `scope` é o recurso do Azure DevOps. A resposta traz `access_token`. As chamadas seguintes levam `Authorization: Bearer <access_token>`.

### Procurar pelo marcador de correlação

```
POST {root}/_apis/wit/wiql?api-version=7.1
{"query": "SELECT [System.Id] FROM WorkItems WHERE [System.Tags] CONTAINS '<correlation_tag>'"}
```

Resposta: `workItems[]` com `id`.

### Criar

```
POST {root}/_apis/wit/workitems/${work_item_type}?api-version=7.1
Content-Type: application/json-patch+json
[
  {"op":"add","path":"/fields/System.Title","value":"<título>"},
  {"op":"add","path":"/fields/System.Tags","value":"<correlation_tag>"},
  {"op":"add","path":"/fields/System.Description","value":"<descrição em HTML>"}
]
```

Resposta: objeto com `id`, `rev`, `fields` (entre eles `System.Title` e `System.State`) e `_links.html.href`.

### Ler

```
GET {root}/_apis/wit/workitems/{id}?api-version=7.1
```

### Atualizar o título

```
PATCH {root}/_apis/wit/workitems/{id}?api-version=7.1
Content-Type: application/json-patch+json
[
  {"op":"test","path":"/rev","value":<rev lida>},
  {"op":"replace","path":"/fields/System.Title","value":"<novo título>"}
]
```

O `test` em `/rev` faz a atualização falhar se alguém mudou o work item depois da leitura.

## Entrada

Configuração do conector (no app do colega, as "Configurações" do espaço de trabalho; aqui, a do núcleo):

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | URL base do Azure DevOps (padrão `https://dev.azure.com`). Na homologação, aponta para o simulado. |
| identity_address | string | sim | URL base do Entra (padrão `https://login.microsoftonline.com`). Na homologação, aponta para o simulado. |
| organization | string | sim | Organização. Deve casar com `^[A-Za-z0-9][A-Za-z0-9-]{0,99}$`. |
| project | string | sim | Projeto, até 200 caracteres, não vazio. Vai na URL com escape. |
| tenant_id | string | sim | GUID do locatário do Entra. |
| client_id | string | sim | GUID do aplicativo registrado no Entra. |
| work_item_type | string | sim | Tipo do work item, até 100 caracteres. Padrão do app do colega: `Task`. |
| enabled | boolean | sim | `false` desliga o conector: toda chamada falha com `disabled`, sem rede. |

Credenciais: `azure_devops_client_secret`, o segredo do aplicativo do Entra. Nome proposto.

## Operações

### ensure_work_item

Pedido, `work_item_request`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| correlation_key | string | sim | Chave estável da origem (`problem:<id>` ou `roadmap_item:<id>`). O conector deriva `correlation_tag` dela. |
| origin | object | sim | `kind` (`problem` ou `roadmap_item`), `id` (string) e `url` (link para a tela do núcleo, opcional). |
| title | string | sim | De 1 a 255 caracteres, depois de aparado. O Azure DevOps limita o título a 255. |
| description | string | sim | Texto simples, de 1 a 30000 caracteres. O conector escapa o HTML e troca cada quebra de linha por `<br>`. **Proposta** (ver divergência 4). |
| last_synced_title | string | não | O título que o núcleo guardou da última sincronização bem-sucedida (a linha de base). Vazio no primeiro envio. |
| previous_attempt_unknown | boolean | sim | `true` quando o núcleo tem um envio anterior desta chave com resultado desconhecido (o app do colega grava o estado "enviando" antes da chamada). |
| trigger | enum | sim | `user` (uma pessoa confirmou) ou `automatic`. **Proposta.** |
| confirmed_by_user | boolean | com `trigger=user` | Deve ser `true`. |
| actor_id | string | com `trigger=user` | Quem confirmou. Só auditoria. |
| work_item_id | integer | não | Id do work item já vinculado, se o núcleo o conhece. Com ele, o conector não procura por marcador. |
| due_date | date | não | Prazo (campo `Microsoft.VSTS.Scheduling.DueDate`). **Proposta**, ver divergência 2. |

`correlation_tag` é `sopf-` mais os 24 primeiros caracteres hexadecimais do SHA-256 de `<tenant_id>:<correlation_key>`. O app do colega usa `ofii-` e o mesmo método com o texto `<origem da sessão>:<tema>:<ação>`. Os dois prefixos são independentes (ver "Para validar", item 3).

Resposta, `work_item_result`:

| Campo | Tipo | Descrição |
|---|---|---|
| work_item_id | integer | Id do work item. |
| work_item_url | string | Endereço de navegação (`_links.html.href`). |
| created | boolean | `true` se esta chamada criou o work item. |
| remote_title | string | Título atual no Azure DevOps, depois da chamada. O núcleo o guarda como nova linha de base. |
| remote_state | string | `System.State`, como o Azure DevOps informa. |
| state_category | enum | `todo`, `in_progress`, `done` ou `unknown`. Ver "Mapeamento de estado". |
| revision | integer | `rev` do work item. |
| title_updated | boolean | `true` se o conector trocou o título no Azure DevOps. |

Algoritmo (cada passo, na ordem):

1. `enabled=false`: `disabled`. Configuração inválida (organização fora do padrão, projeto vazio, `tenant_id` ou `client_id` que não são GUID): `invalid_configuration`. Pedido inválido: `invalid_request`. `trigger=user` sem confirmação, ou `trigger=automatic` com `allow_automatic` desligado: `confirmation_required`. Nenhum destes faz chamada.
2. Obtém o token do Entra.
3. Resolve o id:
   - com `work_item_id`, usa-o;
   - senão consulta o WIQL pelo marcador. Dois ou mais resultados: `duplicate_correlation`, sem criar. Um: usa-o.
   - nenhum resultado e `previous_attempt_unknown=true`: `requires_reconciliation`, sem criar. O WIQL pode demorar a enxergar um item recém-criado, então "não achei" não prova que não existe; uma pessoa confere no Azure DevOps.
4. Sem id: cria o work item (POST de criação) e usa o `id` da resposta.
5. Lê o work item.
6. Reconcilia o título, quando há `last_synced_title`:
   - título do pedido igual ao remoto: nada a fazer;
   - os dois mudaram, cada um para um texto diferente da linha de base (pedido ≠ base, remoto ≠ base, pedido ≠ remoto): `title_conflict`, sem atualizar;
   - só o pedido mudou (pedido ≠ base e remoto = base): `PATCH` com `test /rev`, e o título remoto passa a ser o do pedido;
   - só o remoto mudou (pedido = base e remoto ≠ base): nada a fazer no Azure DevOps. O núcleo recebe o título remoto em `remote_title`.
   - Sem `last_synced_title` e com título remoto diferente do pedido: nada a fazer; `remote_title` mostra o remoto.
7. Devolve o resultado.

Regras:

- **Uma chamada por vez por conector.** O app do colega serializa tudo com um semáforo. O contrato exige que duas chamadas simultâneas a `ensure_work_item` na mesma instância esperem uma pela outra.
- **A descrição só é gravada na criação.** O conector não atualiza a descrição, os campos nem o estado de um work item existente.
- **O conector não muda estado.** O fechamento do work item é feito no Azure DevOps por quem trabalha nele.
- **Sem retentativa automática.** Falha de rede, tempo esgotado ou erro de servidor depois do POST de criação é `unknown_outcome`: o work item pode ter sido criado. O núcleo repete com `previous_attempt_unknown=true`.
- Resposta com mais de 8 MB: `response_too_large`.

### get_work_item_status

Entrada: `work_item_id` (integer). Resposta, `work_item_status`: `work_item_id`, `remote_title`, `remote_state`, `state_category`, `revision`, `work_item_url`. Só lê. Work item inexistente: `not_found`.

#### Mapeamento de estado

O app do colega mapeia `System.State` assim e, para qualquer outro valor, mantém o estado que a ação já tinha:

| `System.State` | Estado da ação no app |
|---|---|
| `Done`, `Closed`, `Resolved` | `DONE` |
| `Active`, `Doing`, `In Progress` | `IN_PROGRESS` |
| qualquer outro | sem mudança |

Este contrato devolve `state_category` com o mesmo mapeamento e acrescenta (**proposta**): `New`, `To Do` e `Proposed` são `todo`; qualquer outro é `unknown` (o núcleo mantém o estado que tinha). Os nomes dos estados dependem do modelo de processo do projeto (Agile, Scrum, Basic): ver "Para validar", item 5.

## Saída

Erros, `error` com `code` e `message` (sem o conteúdo do work item). O código do app do colega ao lado, quando existe.

| code | Código no app do colega | Quando | Chamada à rede |
|---|---|---|---|
| disabled | `AZURE_DISABLED` | `enabled=false` | não |
| invalid_configuration | `INVALID_AZURE_CONFIGURATION` | organização, projeto, `tenant_id` ou `client_id` inválidos | não |
| invalid_request | (sem equivalente; no app, o título vem sem validação de tamanho) | título ou descrição vazios ou acima do limite; `correlation_key` fora do formato; `origin.kind` fora da lista | não |
| confirmation_required | (sem equivalente) | ver o passo 1 | não |
| credential_missing | `CONNECTOR_NOT_CONFIGURED` | o segredo não existe | não |
| access_denied | `CONNECTOR_ACCESS_DENIED` | 401 ou 403, no Entra ou no Azure DevOps | sim |
| rate_limited | `CONNECTOR_RATE_LIMITED` | 429 | sim |
| duplicate_correlation | `AZURE_DUPLICATE_CORRELATION` | mais de um work item com o marcador | sim |
| requires_reconciliation | `AZURE_OUTCOME_REQUIRES_RECONCILIATION` | envio anterior incerto e nenhum work item achado | sim |
| title_conflict | `AZURE_TITLE_CONFLICT` | os dois títulos mudaram | sim |
| revision_conflict | (no app, o PATCH falha como erro genérico) | o `test /rev` falhou (alguém mudou o work item entre a leitura e o PATCH). **Proposta**: é erro à parte para o núcleo repetir a leitura | sim |
| not_found | (no app, vira erro genérico) | só em `get_work_item_status`: o work item não existe | sim |
| response_too_large | `CONNECTOR_RESPONSE_TOO_LARGE` | resposta acima de 8 MB | sim |
| unavailable | `CONNECTOR_REQUEST_FAILED` | outro erro HTTP em chamada que não cria | sim |
| unknown_outcome | (no app, vira `CONNECTOR_REQUEST_FAILED`, e o estado "enviando" no cofre impede a repetição) | falha de rede, tempo esgotado ou erro de servidor no POST de criação | sim |

## Semântica e armadilhas conhecidas

- **O marcador é uma etiqueta (*tag*) do work item.** Quem apagar a etiqueta no Azure DevOps rompe a correlação; o `work_item_id` guardado pelo núcleo é o que evita isso. A consulta WIQL do app do colega não filtra por projeto: confirmar se a consulta, feita na raiz do projeto, enxerga work items de outros projetos da organização (ver "Para validar", item 6).
- **Título, não campo a campo.** A reconciliação de três pontas vale só para o título. Os demais campos são gravados uma vez.
- **Estado nunca regride sozinho.** O núcleo, ao receber `unknown`, mantém o que tinha.
- **O app do colega leva todas as ações concluídas para "Aguardando validação"** (uma regra do tema, não do conector) e exige validação humana para encerrar. Esse comportamento é do núcleo e não faz parte deste contrato.
- **Dado que não sai.** Mesma regra de S2: texto livre de chamado, descrição e dono de risco, evidência e dado de cliente ficam fora do título e da descrição. O app do colega envia no corpo o endereço da fonte e a descrição do tema, que são públicos; o Sentinela pode ter dado interno do Dream Bank.
- **Teste nunca escreve no Azure DevOps real.** A conformidade roda só contra o Azure DevOps e o Entra simulados (o app do colega adota a mesma disciplina para o SysAid em ADR-0044).

## Vigilância em produção

- Schema: a criação devolve `id` inteiro; a leitura traz `System.Title` e `System.State`.
- Invariantes:
  - todo work item criado tem o marcador no `System.Tags`;
  - nunca dois work items com o mesmo marcador (conferência periódica por WIQL);
  - nenhuma criação com `enabled=false`, nem com `trigger=automatic` sem a configuração.
- Volume (limites propostos): mais de 20 criações por hora é alerta; `requires_reconciliation` ou `duplicate_correlation` em qualquer ocorrência é alerta imediato.

## Conformidade

O Azure DevOps simulado e o Entra simulado guardam cada requisição (método, caminho, query, cabeçalhos e corpo) e respondem conforme o cenário. Dados fictícios.

Configuração base: `organization=dream-bank-ofi`, `project=Open Finance`, GUIDs fictícios de locatário e aplicativo, `work_item_type=Task`, `enabled=true`.

Pedido base: `correlation_key=roadmap_item:RM-014`, `origin={kind: roadmap_item, id: RM-014}`, `title="Publicar versão 3 da API de contas"`, `description="Prazo: 2026-12-15\nDetalhe: https://sentinela.dream-bank.example/roadmap/RM-014"`, `previous_attempt_unknown=false`, `trigger=user`, `confirmed_by_user=true`, `actor_id=user-001`.

| # | Cenário | Simulado | Saída esperada |
|---|---|---|---|
| 1 | Criação | Entra devolve token; WIQL devolve 0 resultados; POST de criação devolve `id=501`, `rev=1`, `System.State=New` | `work_item_id=501`, `created=true`, `state_category=todo`. O simulado viu: o pedido ao Entra com o `scope` `499b84ac-1321-427f-aa17-267ca6975798/.default`; o WIQL com `System.Tags CONTAINS 'sopf-<24 hex>'`; o POST em `/_apis/wit/workitems/$Task`, `Content-Type: application/json-patch+json`, com exatamente três operações `add` (título, etiqueta e descrição); a descrição com `<br>` no lugar da quebra de linha e `&` e `<` escapados |
| 2 | Já existe | WIQL devolve `501`; GET devolve título igual ao do pedido, `System.State=Active` | `created=false`, `state_category=in_progress`; nenhum POST de criação, nenhum PATCH |
| 3 | Duplicado | WIQL devolve `501` e `502` | `duplicate_correlation`; nenhum POST de criação |
| 4 | Envio anterior incerto, nada achado | `previous_attempt_unknown=true`; WIQL devolve 0 | `requires_reconciliation`; nenhum POST de criação |
| 5 | Envio anterior incerto, item achado | `previous_attempt_unknown=true`; WIQL devolve `501` | Resultado com `created=false`; nenhum POST de criação |
| 6 | Título mudou só no núcleo | `last_synced_title="Publicar v2"`, `title="Publicar versão 3"`; remoto está em `Publicar v2`, `rev=4` | PATCH com `test /rev` em 4 e `replace` do título; `title_updated=true`, `remote_title="Publicar versão 3"` |
| 7 | Título mudou só no Azure DevOps | `last_synced_title="Publicar v2"`, `title="Publicar v2"`; remoto está em `Publicar v2 (revisado)` | Nenhum PATCH; `remote_title="Publicar v2 (revisado)"`, `title_updated=false` |
| 8 | Título mudou nos dois | `last_synced_title="Publicar v2"`, `title="Publicar versão 3"`; remoto em `Publicar v2 (revisado)` | `title_conflict`; nenhum PATCH |
| 9 | Alteração concorrente | Como o cenário 6, mas o PATCH recebe a resposta de que o `test` falhou | `revision_conflict` |
| 10 | Mapeamento de estado | Quatro leituras com `System.State` = `Closed`, `Doing`, `To Do` e `Removed` | `done`, `in_progress`, `todo`, `unknown` |
| 11 | Sem confirmação | `trigger=user`, `confirmed_by_user=false` | `confirmation_required`; 0 requisições |
| 12 | Desligado | `enabled=false` | `disabled`; 0 requisições |
| 13 | Configuração inválida | `organization="dream/bank"` | `invalid_configuration`; 0 requisições |
| 14 | Título grande demais | `title` com 256 caracteres | `invalid_request`; 0 requisições |
| 15 | Acesso negado | O Entra responde 401; noutro caso, o Azure DevOps responde 403 | `access_denied` nos dois |
| 16 | Limite de taxa | O Azure DevOps responde 429 | `rate_limited` |
| 17 | Servidor falha na criação | O POST de criação responde 503 | `unknown_outcome` |
| 18 | Tempo esgotado na criação | O POST não responde em 30 s | `unknown_outcome`; 1 tentativa |
| 19 | Resposta enorme | O GET responde 9 MB | `response_too_large` |
| 20 | Serialização | Duas chamadas simultâneas | A segunda só começa depois que a primeira termina (a ordem das requisições no simulado não se intercala) |
| 21 | Estado de um item | `get_work_item_status(501)` com o item em `Resolved` | `state_category=done` |
| 22 | Item inexistente | `get_work_item_status(999)` e o simulado responde 404 | `not_found` |

## Divergências com o app do colega

O que o app do colega faz (`WorkspaceConnectors.SyncAzure`, `WorkspaceCoordinator`, `RegulatoryAction`) e o que este contrato muda.

| # | App do colega | Este contrato | Motivo |
|---|---|---|---|
| 1 | **Sincronização automática por agendamento.** O coordenador roda `SyncAzure` a cada `VstsIntervalMinutes`, para todo tema que já tem uma ação vinculada. Como `SyncAzure` percorre todas as ações do tema, as ações sem work item também são criadas nesse ciclo. | `trigger=user` por padrão. `trigger=automatic` só com `allow_automatic` ligado na configuração do núcleo. | D14: o roadmap é mostrado na tela, sem envio automático por padrão. |
| 2 | **Só título, etiqueta e descrição.** O dono (`Owner`) e a data planejada (`PlannedDate`) da ação existem no modelo e não são enviados. Não há área, iteração, responsável, prazo nem pai. | Acrescenta `due_date` como opcional (**proposta**). Área, iteração, responsável e pai ficam fora, e entram em "Para validar", item 4. | Prazo é o dado que mais importa a quem executa. |
| 3 | **A origem é só a ação de um tema regulatório** (`RegulatoryAction`), um tipo só de conteúdo. | A origem é `problem` ou `roadmap_item`. O núcleo traduz as duas para título e descrição. | D14 pede os dois. |
| 4 | **Descrição:** `HtmlEncode(<endereço da fonte> + "\n" + <descrição do tema>)`. A quebra de linha não vira `<br>`, então o Azure DevOps a exibe numa linha só. | O conector escapa o HTML e converte a quebra de linha em `<br>` (**proposta**). | Legibilidade. |
| 5 | **Prefixo e base da etiqueta:** `ofii-` + 24 primeiros caracteres do hash de `<origem>:<tema>:<ação>`. | `sopf-` + 24 primeiros do hash de `<tenant>:<chave>`. | Evita colisão entre os dois sistemas no mesmo projeto. |
| 6 | **Estado:** só `DONE` e `IN_PROGRESS`, e o resto não muda o estado da ação. | Acrescenta `todo` para `New`, `To Do` e `Proposed`. O núcleo decide se aceita o retorno a "a fazer". | Mostrar o item reaberto. |
| 7 | **Tamanho do título e da descrição sem validação.** Falha, se falhar, no Azure DevOps. | Limites de 255 e 30000 caracteres, validados antes de qualquer chamada. | Erro claro e sem chamada à toa. |
| 8 | **Erro de criação com resultado incerto é erro genérico**, e o estado "enviando" no cofre bloqueia a repetição. | `unknown_outcome` à parte, e `previous_attempt_unknown` na entrada. O conector reproduz a trava (`requires_reconciliation`). | O núcleo precisa saber o que fazer, não só que falhou. |
| 9 | **Falha do PATCH por revisão** não é distinguida. | `revision_conflict`. | O núcleo pode reler e repetir. |
| 10 | **Permissão:** exige `classification:review` na sessão. | Permissão é do núcleo. O conector exige a confirmação de uma pessoa (`confirmed_by_user`). | Cada sistema tem seu modelo de permissão. |
| 11 | **Segredo e configuração:** por ator, no cofre cifrado do app. | `azure_devops_client_secret` por nome; o cofre é do núcleo. | Mesma ideia, nome do cofre diferente. |
| 12 | **Descoberta pelo WIQL sem escopo de projeto** (a consulta não tem `System.TeamProject`). | Acrescenta `AND [System.TeamProject] = @project` à consulta (**proposta**), a confirmar em "Para validar", item 6. | Não herdar um possível erro. |

## Para validar

1. **Mesmo projeto do Azure DevOps ou outro?** Se o Sentinela e o app do colega gravarem no mesmo projeto, valem os prefixos distintos (divergência 5), mas as pessoas verão dois conjuntos de work items parecidos. Opções:
   - A: um projeto próprio do Sentinela;
   - B: o mesmo projeto do colega, com os prefixos distintos;
   - C: o Sentinela absorve a sincronização do roadmap do colega, e o app do colega deixa de gravar no Azure DevOps.
   - Recomendação: C para o roadmap regulatório, porque a spec une os dois sistemas num repositório só; até lá, A. Os itens já criados com `ofii-` precisam de uma migração (adotar a etiqueta antiga) se for C.
2. **Prazo e roadmap.** Enviar o prazo oficial ou o planejado interno? O app do colega diz que "prazos oficiais não são sobrescritos pelo planejamento interno". Recomendação: `due_date` é a data planejada; o prazo oficial vai na descrição.
3. **Prefixo da etiqueta.** Confirmar com quem administra o Azure DevOps que a etiqueta `sopf-*` não conflita com política da organização (algumas restringem etiquetas). Recomendação: perguntar antes de implementar.
4. **Campos do processo.** Área, iteração, responsável e pai (para ligar ao épico, por exemplo) dependem do modelo de processo e do que o time do banco usa. Recomendação: o contrato recebe um mapa opcional `extra_fields` (campo do Azure DevOps para valor) só quando houver necessidade confirmada. Não é parte deste contrato agora.
5. **Modelo de processo e nomes de estado.** O mapeamento do app do colega usa nomes do modelo Agile/Basic (`Active`, `Done`, `Closed`, `Resolved`, `Doing`). No Scrum (`Approved`, `Committed`) os estados são outros, e o mapeamento daria `unknown`. Opções:
   - A: manter o mapeamento por nome, configurável pelo núcleo;
   - B: ler as categorias de estado do tipo de work item (cada estado pertence a uma categoria: Proposed, InProgress, Resolved, Complete, Removed) e mapear pela categoria.
   - Recomendação: B, porque não depende do modelo de processo. Custa uma chamada a mais (metadados do tipo, com cache). Se B for adotado, o contrato muda só o jeito de calcular `state_category`.
6. **A consulta WIQL cobre outros projetos?** A consulta do app do colega não filtra por projeto. Se a chamada feita na raiz de um projeto enxergar toda a organização, o `duplicate_correlation` pode disparar por item de outro projeto. Recomendação: acrescentar `AND [System.TeamProject] = @project` à consulta (proposta) e conferir com um teste de homologação no ambiente real.
7. **Quem confirma.** `trigger=user` exige a pessoa. Se a decisão for enviar o roadmap em lote (muitas ações de um tema), o núcleo envia uma chamada por ação, cada uma com a mesma confirmação da pessoa. Recomendação: uma confirmação por lote, registrada com a lista de chaves, e o conector não muda.
8. **Aplicativo do Entra do Sentinela.** O app do colega usa um aplicativo registrado com escopo do Azure DevOps. O Sentinela precisa do próprio (ou o mesmo, com o segredo compartilhado, o que não é boa prática). Recomendação: um aplicativo por sistema.

## Origem

- `openfinance-incident-intelligence/apps/api/WorkspaceConnectors.cs`:
  - `AzureRoot` (organização, projeto, URL);
  - `AzureToken` (credenciais de cliente, escopo do Azure DevOps);
  - `SyncAzure` (etiqueta de correlação, WIQL, criação com `json-patch+json`, leitura, três pontas no título, `test /rev`, mapeamento de estado, semáforo, envio incerto);
  - `Json` (limite de 8 MB, códigos de erro `CONNECTOR_*`).
- `openfinance-incident-intelligence/apps/api/WorkspaceSettings.cs`: `AzureSettings` (organização, projeto, tenant, client, tipo de work item `Task` por padrão, habilitado) e os limites de tamanho dos campos.
- `openfinance-incident-intelligence/packages/core/Workspace.cs`: `RegulatoryAction` (id, título, estado, dono, data planejada, id do work item) e `RegulatoryTheme` (a origem do conteúdo).
- `openfinance-incident-intelligence/apps/api/WorkspaceCoordinator.cs`: a sincronização agendada (`VstsIntervalMinutes`).
- `openfinance-incident-intelligence/apps/api/WorkspaceEndpoints.cs`: `POST /api/regulatory/themes/{id}/vsts` (a sincronização manual).
- `openfinance-incident-intelligence/docs/dominio/regulatorio.md`, seção 8 ("Encerramento e Azure DevOps") e seção 6 (roadmap).
- `openfinance-incident-intelligence/adr/0036-consolidacao-decisoes-novembro-2026.md`, item 6 (credenciais de conectores no cofre). Não há ADR própria do roadmap nem do Azure DevOps: a regra está nas seções de domínio e no código.
- `sentinela-opf/docs/spec.md`: D14 e seção 7 ("Item no Azure DevOps", a especificar).
- Proposta deste contrato: tudo o que está marcado como **proposta**, os nomes em inglês, a lista de cenários e a tabela de divergências.
- API do Azure DevOps (work items e WIQL, versão 7.1): documentação pública.
