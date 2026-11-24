# F1: Chamado do Service Desk

Situação: ativa

## Resumo

O chamado é o registro do Service Desk (SysAid) que abre, acompanha e encerra cada ocorrência regulatória do Dream Bank: desconformidades do Manual, falhas da FVP e do MQD, dúvidas e solicitações. O núcleo usa o chamado para:

- listar o que está aberto e o que mudou;
- ligar o chamado ao item do Manual (campo "itens monitorados");
- achar os anexos que alimentam F2 (log da FVP) e F3 (CSVs do MQD);
- contar reincidência pelo histórico.

Há **duas origens** que devolvem o **mesmo dado tipado** (D3):

| Origem | Cobre | Operações do contrato |
|---|---|---|
| API REST v1 do SysAid | chamados abertos e recentes, com a lista de anexos | `list_tickets`, `download_attachment` |
| Painel "Controle de Tickets do Service Desk (SysAid)" do QuickSight | histórico desde 07/2024, encerrados inclusive | `read_history` (só o "interpretar") |

Nas duas origens, a saída de chamado é o mesmo objeto `ticket` (seção "Saída"). O que uma origem não traz fica `null`.

Escopo e limites:

- **QuickSight:** este contrato cobre só o **interpretar**, ou seja, ler o CSV já exportado. O **obter**, que é a exportação, é do contrato `QS-obter-quicksight.md`.
- **Anexos (D6):** a lista de anexos é atributo do chamado. Baixar o conteúdo de um anexo é a segunda operação (`download_attachment`).
- **Somente leitura:** a implementação só faz `GET` e o `POST /login`. A abertura de cobrança à Estrutura no SysAid é outro contrato (`S1-*`).
- **Fora do contrato:** decidir o que é incidente, problema ou risco; escolher qual chamado é MQD ou FVP pela categoria; calcular prazo vencido. Isso é do núcleo (D3).

## Forma da fonte

### Origem 1: API REST v1 do SysAid (versão 24.4)

`source_address` é a URL base da API, terminada em `/api/v1` (na produção, o host único do Service Desk; na homologação, a fonte simulada). Todas as rotas abaixo são relativas a ela.

**Autenticação.** `POST /login`, `Content-Type: application/json`:

```json
{"account_id": "<id-da-conta>", "user_name": "<usuário>", "password": "<senha>"}
```

- Sucesso: HTTP 200 com o cookie `JSESSIONID` (`Set-Cookie: JSESSIONID=...; Path=/; Secure; HttpOnly`) e um JSON de envelope, por exemplo `{"accountId": "...", "sysaid_version": "v24.4.60"}`. O cookie precisa estar presente; HTTP 200 sem cookie é falha de login.
- Recusa: HTTP 401, `{"status": 401, "message": "Usuário ou senha inválidos"}`.
- Sessão ausente ou expirada nas demais rotas: HTTP 401, `{"status": 401, "message": "Non authenticated user"}`.
- O envelope do login pode trazer a lista de grupos do usuário em `info[].key == "user_groups"` (ou em `user.info[]`). O contrato só usa os grupos quando `assigned_group_ids` for informado (ver "Para validar", item 2).

**Contagem.** `GET /sr/count?type=all` devolve `{"count": 523}`. Serve de conferência de volume, não de condição de parada.

**Listagem.** `GET /sr?type=all&fields=<lista>&offset=<n>&limit=<n>` devolve um array JSON de objetos `sr`. Sem `sort`, a ordem observada é por id crescente.

```json
[{"id": "900001", "canUpdate": false, "canDelete": false, "canArchive": false, "hasChildren": false,
  "info": [
    {"key": "title",  "keyCaption": "Título", "value": "Falha fictícia no teste de contas", "valueCaption": "Falha fictícia no teste de contas"},
    {"key": "status", "keyCaption": "Status", "value": 6, "valueCaption": "ENCAMINHADO N2 ATENDIMENTO"},
    {"key": "sr_type", "keyCaption": "Tipo", "value": 1, "valueCaption": "Incidente"},
    {"key": "problem_type", "value": "Conformidade", "valueCaption": "Conformidade"},
    {"key": "problem_sub_type", "value": "Ferramenta de Validação em Produção", "valueCaption": "Ferramenta de Validação em Produção"},
    {"key": "third_level_category", "value": "", "valueCaption": ""},
    {"key": "insert_time", "value": 1787140800000, "valueCaption": "19-08-2026 09:00"},
    {"key": "update_time", "value": 1794661200000, "valueCaption": "14-11-2026 10:00"},
    {"key": "due_date", "value": 1796126400000, "valueCaption": "01-12-2026 09:00"},
    {"key": "close_time", "value": null, "valueCaption": ""}
  ]}]
```

Lista de `fields` usada na listagem: `title,status,sr_type,problem_type,problem_sub_type,third_level_category,insert_time,update_time,due_date,close_time`.

**Detalhe.** `GET /sr/{id}?fields=update_time,attachments` (projeção mínima) ou `GET /sr/{id}` (completo, sem `fields`). O campo de anexos:

```json
{"key": "attachments", "value": [
  {"fileId": "9000010000_-1", "fileName": "NOK_-_Instituicao_Ficticia_-_PF.zip", "realFileName": "2026\\11\\x.dat_",
   "chatSessionId": null, "fileDate": "17-11-2026 09:30"}], "valueCaption": null}
```

O detalhe completo traz também, quando existirem: `description`, `solution`, `notes` (`[{"userName", "createDate" (epoch ms), "text"}]`), `activities`, `assigned_group`, `template`, `current_support_level`, `reopen_counter`, `archive` (ou `arquive`) e as colunas personalizadas `CustomColumn<N>sr`.

**Download de anexo.** `GET /sr/{id}/attachment/{fileId}` devolve o binário (`application/octet-stream`). Anexo inexistente ou sessão sem direito devolve HTML (`text/html`), às vezes com HTTP 200 (ver armadilhas). O `fileId` pode conter caracteres que exigem codificação de URL.

**Convenções de `info[]`:**

- Cada item tem `key`, `keyCaption`, `value` e `valueCaption`.
- Para texto, vale `valueCaption` quando preenchido e escalar, senão `value`.
- Para status, `value` é o id numérico e `valueCaption` o nome.
- Datas são epoch em milissegundos (UTC). A exceção é a data do anexo (`fileDate`), que é texto `dd-MM-yyyy HH:mm` em horário de Brasília.
- `info[]` com a mesma `key` repetida, ou item sem `key`/`value`, é resposta malformada (`SCHEMA_DUPLICATE_KEY`).

### Origem 2: painel do QuickSight (só o CSV já exportado)

`source_address` é a pasta com os CSVs exportados do dashboard "Controle de Tickets do Service Desk (SysAid)". Cada visual exportado é um CSV com UTF-8 (com ou sem BOM) e cabeçalho na primeira linha. A implementação recebe a relação dos CSVs com a aba e o nome do visual (formato final no contrato `QS-obter-quicksight.md`; ver "Para validar", item 14).

O visual que interessa é a **tabela de detalhe da aba "Visão GERAL"** ("Tabela de Detalhes Tickets"), com uma linha por chamado. Cabeçalho observado (a ordem das colunas varia):

```
SLA ESTIMADO,Status SLA Calculado,Nr. TICKET,Data de solicitação,Status,Usuário Solicitante,Nome (Requisitante),Equipe de atendimento,Título,Tipo de Registro de Serviço,Descrição,Categoria,Subcategoria,Categoria de terceiro nível,Prazo de SLA,Data de encerramento,Solução,Qtd Reabertura,Analista Responsável
```

Outras colunas que podem existir: `Status SLA`, `Grupo Requisitante`, `Equipe Solucionadora`, `Tipo de Erro`, `Nome e Versão da API`, `Produto/Funcionalidade`.

Visuais agregados da mesma aba trazem `Categoria` e `Nr. TICKET (DISTINCT_COUNT)` e servem para o total que o painel conta (`panel_total`).

Outras abas têm tabelas parecidas, mas incompletas e **não** devem ser usadas:

- **Estoque:** não tem a data de encerramento.
- **GT e Squad Sandbox:** não têm o tipo de registro.

## Entrada

### Parâmetros comuns

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | `list_tickets` e `download_attachment`: URL base da API (`.../api/v1`). `read_history`: pasta com os CSVs exportados. Na homologação, aponta para a fonte simulada |
| text_policy | enum | não (padrão `redacted`) | O que fazer com texto livre e pessoas: `full`, `redacted` ou `none` (ver "Semântica", política de texto) |

### `list_tickets`

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| account_id | string | sim | `accountID` público da tela de login do Service Desk |
| page_size | integer | não (padrão 200) | Registros por página da listagem, de 1 a 500 |
| detail_level | enum | não (padrão `attachments_only`) | `attachments_only`: o detalhe lê só `update_time` e `attachments`. `full`: o detalhe completo, sem `fields`, com texto, notas e colunas personalizadas |
| known_versions | map<string, integer> | não | `ticket_id` → `update_version` (epoch ms) que o núcleo já processou com a lista de anexos lida. Quando a versão atual for igual, o detalhe não é relido |
| assigned_group_ids | list<string> | não | Se informado, lista por grupo (`assigned_group=<id>`) e une os resultados por `ticket_id`. Vazio: lista tudo o que o usuário enxerga |
| include_archived | boolean | não (padrão `false`) | Se `true`, acrescenta `archive=0,1` à listagem |
| request_interval_ms | integer | não (padrão 300) | Pausa mínima entre requisições |
| request_timeout_s | integer | não (padrão 120) | Prazo por tentativa, incluindo o corpo |
| max_attempts | integer | não (padrão 3) | Tentativas por requisição em timeout, erro de rede, 429 e 5xx, com espera de `2 s × número da tentativa` |

### `download_attachment`

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| account_id | string | sim | Como em `list_tickets` |
| ticket_id | string | sim | Chamado dono do anexo |
| file_id | string | sim | `attachments[].file_id` devolvido por `list_tickets` |
| file_name | string | sim | Nome original, usado para compor o nome do arquivo gravado |
| destination_dir | string | sim | Pasta onde gravar. O arquivo vai por um temporário `.parcial` e é renomeado ao fim |
| max_bytes | integer | não (padrão 524288000) | Limite de 500 MiB |
| request_interval_ms, request_timeout_s, max_attempts | | não | Como em `list_tickets` |

### `read_history`

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| dashboard_name | string | não (padrão `Controle de Tickets do Service Desk (SysAid)`) | Nome do painel dono dos CSVs |
| visuals | list<object> | sim | Cada item: `visual_id`, `tab`, `name`, `path` (arquivo CSV) e `exported_at` (datetime, pode ser `null`) |

### Credenciais

Nome: `servicedesk`, com dois segredos: `user_name` e `password`. O `account_id` não é segredo e vai como parâmetro. `read_history` não usa credencial.

## Operações

### `list_tickets`

Devolve todos os chamados que o usuário enxerga, com a lista de anexos.

Passos:

1. **Login.** Uma única tentativa (ver armadilhas).
2. **Listagem completa.** Lê as páginas com `offset` e `limit` até uma página vazia ou até uma página sem nenhum `ticket_id` novo. Une por `ticket_id`.
3. **Detalhe só do que mudou.** Para cada chamado da listagem, relê o detalhe quando:
   - o `ticket_id` não está em `known_versions`; ou
   - `update_version` difere de `known_versions[ticket_id]`.

   Os demais ficam com `attachments_state = "unchanged"`.
4. **Resultado por chamado.** Se o detalhe falhar para um chamado, o chamado sai com `attachments_state = "error"` e o erro resumido (até 300 caracteres). O erro de um chamado não derruba os outros.
5. **Sessão expirada no meio.** HTTP 401 numa rota que não é o login faz **um** novo login por execução e repete a requisição. Um segundo 401 encerra com `SESSION_EXPIRED`.

### `download_attachment`

Baixa o conteúdo de um anexo em streaming para um arquivo e devolve tamanho e SHA-256. Mesmo login, mesma regra de repetição.

### `read_history`

Interpreta o CSV já exportado e devolve um `ticket` por linha válida, mais o resumo da leitura. Não acessa a rede.

## Saída

### `list_tickets`: objeto `ticket_listing`

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| tickets | list<ticket> | sim | Um item por chamado listado, sem repetição de `ticket_id` |
| reported_count | integer | não | `count` de `/sr/count`; `null` se a rota falhar |
| listed_count | integer | sim | Quantidade de `ticket_id` distintos listados |
| pages_read | integer | sim | Páginas lidas |
| details_read | integer | sim | Detalhes lidos com sucesso |
| details_failed | integer | sim | Detalhes que falharam |
| logins | integer | sim | Logins feitos (1, ou 2 se a sessão expirou) |
| requests | integer | sim | Requisições feitas, com as repetições |
| collected_at | datetime | sim | Início da coleta, em UTC |

### `ticket`: o chamado, comum às duas origens

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| ticket_id | string | sim | Número do chamado, só dígitos. Na API vem como string; no CSV pode vir `"101"` ou `"101.0"` |
| origin | enum | sim | `api` ou `history` |
| title | string | não | Título. Sujeito à política de texto. `null` quando ausente: não inventar título |
| status_caption | string | não | Nome do status como a fonte escreve (`valueCaption` na API, coluna `Status` no CSV) |
| status_id | integer | não | Id numérico do status. Só na API |
| status_bucket | enum | sim | Classe do status pela tabela oficial (ver "Mapeamento de status") |
| record_type | enum | sim | `incident`, `service_request`, `other` ou `unknown` |
| record_type_caption | string | não | Nome do tipo (`Incidente`, `Solicitação de Serviço`, ...) |
| record_type_code | integer | não | `sr_type` numérico. Só na API |
| category | string | não | Categoria (nível 1) |
| subcategory | string | não | Subcategoria (nível 2) |
| third_level_category | string | não | Terceiro nível. `""` vira `null` |
| opened_at | datetime | não | Abertura (`insert_time`), em UTC. Só na API |
| opened_on | date | não | Dia de abertura em `America/Sao_Paulo`. Na API, derivado de `opened_at`; no CSV, a coluna `Data de solicitação`. Obrigatório na origem `history` |
| closed_at | datetime | não | Encerramento (`close_time`), em UTC. Só na API |
| closed_on | date | não | Dia de encerramento em `America/Sao_Paulo`. No CSV, `Data de encerramento` |
| due_at | datetime | não | Prazo do SLA (`due_date`), em UTC. Só na API |
| due_on | date | não | Dia do prazo do SLA em `America/Sao_Paulo`. No CSV, `Prazo de SLA` |
| updated_at | datetime | não | Última alteração (`update_time`), em UTC. Só na API |
| update_version | integer | não | `update_time` em epoch ms, sem conversão. É a versão do chamado para `known_versions`. Só na API |
| reopen_count | integer | não | Reaberturas (`reopen_counter` / `Qtd Reabertura`), nunca negativo. Ausente ou vazio no CSV vira `0`; na API, só vem com `detail_level = full`, senão `null` |
| sla_status | string | não | Situação do SLA (`Status SLA Calculado`; se vazia, `Status SLA`). Só no CSV |
| attachments_state | enum | sim na API | `read`, `unchanged` ou `error`. Na origem `history`, `null` |
| attachments_error | string | não | Motivo, quando `attachments_state = error` |
| attachments | list<attachment> | não | Preenchida só quando `attachments_state = read` |
| description | string | não | Sujeito à política de texto. Na API, só com `detail_level = full` |
| solution | string | não | Sujeito à política de texto. Mantém as quebras de linha |
| notes | list<note> | não | Só na API com `detail_level = full`. Sujeito à política de texto |
| people | object | não | Pessoas e equipes (tabela abaixo). Só com `text_policy = full`, e só no CSV |
| requesting_institution | string | não | Campo `CustomColumn155sr`. Só na API com `detail_level = full` |
| fvp_test_module | string | não | Campo `CustomColumn210sr`: identificador do módulo de teste da FVP |
| monitored_items | list<monitored_item> | não | Campo `CustomColumn150sr` interpretado (tabela abaixo) |
| implementation_eta | datetime | não | Campo `CustomColumn82sr`: data prevista de correção, epoch ms convertido para UTC |
| claim_validity | string | não | Campo `CustomColumn129sr`: procedência da reclamação, preenchido ao encerrar incidente |
| error_type | string | não | Campo `CustomColumn119sr` na API ou coluna `Tipo de Erro` no CSV |
| api_fields | list<api_field> | não | Nome e versão da API informados no formulário (tabela abaixo) |
| product_feature | string | não | Coluna `Produto/Funcionalidade`. Só no CSV |
| template_id | string | não | `template` (formulário). Só na API com `detail_level = full` |
| current_support_level | string | não | `current_support_level` (N1, N2, N3). Só na API com `detail_level = full` |
| archived | boolean | não | `archive`/`arquive` igual a `"1"`. Só na API com `detail_level = full` |
| assigned_group_id | string | não | Grupo atribuído (`assigned_group`) |
| custom_fields | map<string, string> | não | Colunas `CustomColumn<N>sr` escalares, **texto bruto, sem normalizar sentinelas**, sujeito à política de texto. Só na API com `detail_level = full` |

`attachment`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| file_id | string | sim | `fileId` do SysAid, identifica o anexo. Anexo sem `fileId` é ignorado |
| file_name | string | sim | `fileName`; se vazio, o próprio `file_id` |
| sent_at | datetime | não | `fileDate` convertido de Brasília para UTC. Precisão de minuto. `null` se o texto não tiver um dos formatos `dd-MM-yyyy HH:mm:ss` ou `dd-MM-yyyy HH:mm` |

`note` (só com `detail_level = full`):

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| author | string | não | `userName`. Só com `text_policy = full` |
| created_at | datetime | não | `createDate` (epoch ms) em UTC. Se não for inteiro positivo, `null` |
| text | string | não | `text`, sujeito à política de texto. Nota sem texto é descartada |

`monitored_item` (campo `CustomColumn150sr`):

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| item | string | sim | Primeira coluna da linha: o item monitorado, ou seja, o item do Manual que o chamado trata |
| correction_date | string | não | Segunda coluna, **texto como a fonte escreve** (formato não confirmado) |
| justification | string | não | Terceira coluna. Sujeito à política de texto |

`api_field`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| key | string | sim | Chave remota (`CustomColumn<N>sr`) |
| label | string | sim | `keyCaption` ("Nome da API", "Versão da API"...) |
| value | string | sim | Valor não ausente (ver sentinelas) |

`people` (só CSV, só com `text_policy = full`; coluna ausente vira `null`):

| Campo | Tipo | Coluna do CSV |
|---|---|---|
| requester | string | `Usuário Solicitante`; se vazia, `Nome (Requisitante)` |
| requester_group | string | `Grupo Requisitante` |
| service_team | string | `Equipe de Atendimento` |
| solving_team | string | `Equipe Solucionadora` |
| analyst | string | `Analista Responsável` |

### `list_tickets`: o que cada nível de detalhe preenche

- Listagem (sempre): `ticket_id`, `title`, `status_*`, `record_type*`, `category`, `subcategory`, `third_level_category`, `opened_*`, `closed_*`, `due_*`, `updated_at`, `update_version`.
- Detalhe `attachments_only`: `attachments_*`.
- Detalhe `full`: o restante da API. **Esses campos do detalhe completo não foram verificados no tenant pelo v1** (ver "Para validar", item 9).

### `read_history`: objeto `history_reading`

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| tickets | list<ticket> | sim | Um `ticket` por número, `origin = history`. Repetição do mesmo número: vale a última linha do arquivo |
| table_visual_id | string | não | Visual escolhido como tabela de detalhe; `null` se nenhum serve |
| rows_read | integer | sim | Linhas válidas |
| rows_ignored | integer | sim | Linhas sem número ou sem data de solicitação válida |
| panel_total | integer | não | Chamados que o painel conta (ver semântica). `null` sem agregado |
| base_date | date | não | Maior data (solicitação ou encerramento) da tabela: até onde o painel enxerga |
| exported_at | datetime | não | `exported_at` do visual escolhido |
| warnings | list<string> | sim | Avisos de leitura (coluna preferida ausente, tabela com menos chamados que o total) |

### `download_attachment`: objeto `attachment_download`

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| path | string | sim | Caminho final: `<destination_dir>/<ticket_id>/<file_id seguro>__<file_name seguro>` |
| size_bytes | integer | sim | Bytes gravados |
| sha256 | string | sim | SHA-256 em hexadecimal minúsculo |
| content_type | string | não | `Content-Type` da resposta |

Nome seguro: troca qualquer sequência fora de `[A-Za-z0-9_.-]` por `_`, tira `.` e `_` das pontas, usa os últimos 120 caracteres e cai para `anexo` se ficar vazio.

### Erros

Formato: `{"error": {"code": "<CODE>", "message": "<texto sem credencial, sem URL com token, sem corpo>"}}`.

| code | Quando |
|---|---|
| HOST_NOT_ALLOWED | o host de `source_address` não está na lista de hosts permitidos da configuração |
| LOGIN_REFUSED | login com HTTP diferente de 200 ou sem `JSESSIONID`. Não é repetido |
| LOGIN_NETWORK_ERROR | falha de rede no login. Não é repetido |
| SESSION_EXPIRED | segundo HTTP 401 depois do novo login |
| SOURCE_UNAVAILABLE | a requisição esgotou as tentativas (timeout, rede, 429, 5xx) ou recebeu 4xx que não é 401 |
| LISTING_NOT_A_LIST | a listagem não veio como array |
| EMPTY_LISTING | a listagem inteira veio vazia (a credencial perdeu o acesso?) |
| TICKET_WITHOUT_ID | objeto `sr` sem `id` numérico |
| SCHEMA_DUPLICATE_KEY | `info[]` com chave repetida ou item sem `key`/`value` |
| DETAIL_WITHOUT_ATTACHMENTS_FIELD | detalhe com `fields=attachments` sem o campo (vira `attachments_state = error`, não encerra a execução) |
| ATTACHMENT_HTML_RESPONSE | o download devolveu `text/html` |
| ATTACHMENT_TOO_LARGE | passou de `max_bytes` |
| ATTACHMENT_NETWORK_ERROR | falha de rede durante o download |
| HISTORY_TABLE_NOT_FOUND | nenhum visual traz as colunas exigidas |
| HISTORY_FILE_UNREADABLE | o CSV escolhido não abre ou não decodifica |

`DETAIL_WITHOUT_ATTACHMENTS_FIELD`, o erro de rede do detalhe e o HTTP de erro do detalhe de **um** chamado ficam em `attachments_error` desse chamado. Os demais erros encerram a operação.

## Semântica e armadilhas conhecidas

### Garantias do contrato

- **A lista é sempre completa.** A cada `list_tickets`, a implementação lê a listagem inteira. O contrato não oferece, e a implementação **não deve enviar**, o filtro por data de alteração (ver armadilha 1).
- **O incremental está no detalhe.** O núcleo passa `known_versions`. Só o chamado novo ou com `update_version` diferente tem o detalhe e os anexos relidos.
- **`ticket_id` é único** na saída.
- **O contrato não fabrica dado.** Campo ausente na fonte fica `null`. Isso vale para título, categoria e datas. Não vale `"Chamado 123"`, `"Não informado"` nem `"sem categoria"`.
- **Datas:**
  - Na API: `*_at` em UTC (`Z`) e `*_on` no dia de Brasília. Um chamado aberto às 02:30 UTC de 10/11 tem `opened_on = 2026-11-09`.
  - No CSV: o painel só tem dia, sem fuso, e é o dia de Brasília. Os `*_at` ficam `null`.
  - Datas do CSV aceitam `aaaa-mm-dd`, `aaaa-mm-dd hh:mm:ss` e `dd/mm/aaaa`; qualquer outra vira `null`.
- **Um anexo é identificado pelo `file_id`.** O mesmo arquivo reenviado tem outro `file_id`.

### Mapeamento de status (oficial, ADR-0021 do app do Caetano, versão 3 de 16/11/2026)

Normalização da chave antes de comparar: Unicode NFC; `–` e `—` viram `-`; espaços colapsados; maiúsculas. A comparação é **exata**, sem substring, sem prefixo e sem inferir por id, por data de fechamento ou por arquivamento.

| `status_bucket` | Captions (depois de normalizar) |
|---|---|
| `OPEN` | `NOVO`, `EM ANÁLISE N1`, `EM ATENDIMENTO N1`, `ENCAMINHADO N1 ANÁLISE`, `ENCAMINHADO N1 ENCERRAMENTO`, `ENCAMINHADO N2 ATENDIMENTO`, `EM ANÁLISE N2`, `EM ATENDIMENTO N2`, `ENCAMINHADO N3 ATENDIMENTO`, `ATUALIZADO PELO REQUISITANTE`, `REABERTO PELO REQUISITANTE` |
| `WAITING` | `AGUARDANDO REQUISITANTE`, `AGUARDANDO REQUISITANTE - ESSENCIAL`, `AGUARDANDO REQUISITANTE - VALIDAÇÃO DA IMPLEMENTAÇÃO`, `AGUARDANDO IMPLEMENTAÇÃO N2`, `AGUARDANDO REEXECUÇÃO/CONTESTAÇÃO` |
| `CLOSED` | `ATENDIMENTO ENCERRADO`, `ENCERRADO PELO REQUISITANTE`, `CANCELADO EMAIL RULES`, `CANCELADO`, `CANCELADO PELO REQUISITANTE` |
| `UNKNOWN` | qualquer outro caption, inclusive vazio ou `null` |

Significado:

- `OPEN` e `WAITING` compõem o estoque aberto. `WAITING` não implica pausa de SLA.
- `CLOSED` é terminal. `ENCAMINHADO N1 ENCERRAMENTO` **não** é terminal: é `OPEN`.
- `UNKNOWN` **não** é aberto nem encerrado. O contrato não decide; o núcleo trata como pendência de verificação e a vigilância alerta (ver abaixo).

O mesmo mapeamento vale para o caption do CSV do painel, que repete os nomes do Service Desk.

### Tipo do registro

| `record_type` | API (`sr_type`) | CSV (`Tipo de Registro de Serviço`, comparado sem diferenciar maiúsculas e acentos) |
|---|---|---|
| `incident` | `1` | `Incidente` |
| `service_request` | `10` | `Solicitação de Serviço` |
| `other` | qualquer outro inteiro | qualquer outro texto não vazio |
| `unknown` | ausente, nulo ou inválido | coluna ausente ou vazia |

O contrato devolve **todos os tipos**; filtrar para incidentes é do núcleo (ver "Para validar", item 2). `sr_type` e `type` na mesma resposta precisam concordar; se divergirem, `record_type = unknown`.

### Política de texto (`text_policy`)

Controla o texto livre e as pessoas. Vale para `title`, `description`, `solution`, `notes[*]`, `monitored_items[*].justification`, `custom_fields`, `people` e `api_fields[*].value`.

| Valor | Efeito |
|---|---|
| `full` | Texto como veio, com quebras de linha. `people` e `notes[].author` preenchidos |
| `redacted` | Texto passa pelo redator (regras abaixo). `people` e `notes[].author` são `null` |
| `none` | `title`, `description`, `solution`, `notes`, `justification` e `custom_fields` são `null`/vazios. `people` e `author` são `null` |

Regras do redator `redacted` (as do app do Caetano), na ordem:

1. `authorization|cookie|set-cookie` seguido de `:` ou `=` e o resto da linha: `[SECRET REDACTED]`.
2. `password|senha|JSESSIONID|access_token|refresh_token|client_secret|token|consent_id|account_id|cpf|conta|agencia|agência|pix` seguido de `:` ou `=` e o valor: `[REDACTED]`.
3. CPF com ou sem pontuação: `[CPF REDACTED]`.
4. E-mail: `[EMAIL REDACTED]`.
5. URL `http(s)://...`: `[URL REDACTED]`.
6. Querystring `?...` solta: `?[REDACTED]`.
7. JWT (`eyJ...<ponto>...<ponto>...`): `[TOKEN REDACTED]`.

O padrão é `redacted` porque a decisão sobre texto completo está aberta (4º item de "Para validar" do `docs/spec.md` e item 1 de "Para validar" deste contrato). O título gravado hoje pelo v1 corresponde a `full`.

### Valor ausente ("sentinela")

O Service Desk preenche campo oficial vazio, em especial nome e versão da API, com `"0"`. Para os campos tipados (`api_fields`, `fvp_test_module`, `requesting_institution`, `claim_validity`, `error_type`, `monitored_items`, `product_feature`) vale a regra: depois de `trim`, o valor `""`, `"0"`, `"UNKNOWN"`, `"N/A"` ou `"NULL"` (sem diferenciar maiúsculas) é **ausência** e o campo sai `null` (ou fica fora de `api_fields`). Em `custom_fields` o texto bruto é preservado.

### Colunas personalizadas conferidas pelo colega

| Campo remoto | Campo do contrato | Observação |
|---|---|---|
| `CustomColumn150sr` | `monitored_items` | Formulário de Monitoramento ("Itens Monitorados"). Linhas separadas por `\n`; cada linha é `item---data---justificativa`, e colunas vazias ficam em branco entre os separadores. Interpretação: ignora linhas vazias; no máximo 10 linhas; texto bruto de até 4000 caracteres, senão o campo sai `null`; linha com `item` ausente, com mais de 300 caracteres ou com caracteres de controle é ignorada; qualquer coluna com mais de 600 caracteres vira `null`. Sem nenhuma linha válida, `monitored_items = null` |
| `CustomColumn155sr` | `requesting_institution` | Nome da instituição requerente. Vazio não gera valor |
| `CustomColumn210sr` | `fvp_test_module` | Módulo do teste executado (FVP). Só texto; até 600 caracteres, sem caracteres de controle; número JSON vira `null` |
| `CustomColumn82sr` | `implementation_eta` | Data prevista de correção (epoch ms). O nome da regra diverge entre documentos ("Aguardando Implementação N2" ou "Aguardando Correção N2") |
| `CustomColumn129sr` | `claim_validity` | Reclamação procedente; pedida ao encerrar incidente |
| `CustomColumn119sr` | `error_type` | Tipo de erro; só em certas categorias |
| `info[].keyCaption` em ("api", "nome da api", "nome api", "api afetada", "api envolvida", "api name", "versao da api", "versao api", "api version", "nome e versao da api", "api e versao") | `api_fields` | A chave `CustomColumn<N>sr` de nome e versão da API **não está documentada**: identifica-se pelo `keyCaption`, comparado sem acento, sem maiúsculas, sem `:` e `*` e com espaços colapsados |

### Armadilhas

1. **O filtro por `update_time` na listagem não funciona neste tenant.** O v1 conferiu na instalação real em 17/11/2026 que a API ignora ou rejeita o filtro; por isso lê a lista inteira a cada coleta (são poucas centenas de chamados). O app do Caetano registra o filtro `update_time=<corte-1>,0` como **inferência não verificada** (ADR-0028, "suporte no tenant UNVERIFIED"). **O contrato adota a versão conferida: a implementação nunca envia `update_time` na listagem.** Se o filtro for provado, o contrato muda por revisão, não por decisão da implementação.
2. **Login: uma tentativa só.** Falhas seguidas ativam o captcha da tela de login. Login recusado nunca é repetido, nem pela repetição de requisições. A única repetição de login é a de sessão expirada no meio da execução, uma vez, com a credencial que acabou de funcionar.
3. **Credencial nunca vaza.** Usuário, senha e cookie não vão para log, mensagem de erro, exceção nem banco. A mensagem de `LOGIN_REFUSED` cita só o HTTP e o nome da credencial.
4. **Host único.** O host de `source_address` precisa estar na lista de hosts permitidos (um só em produção), para a credencial não ir para outro lugar. Redirecionamento para outro host é erro. Cookie e `Authorization` não seguem para host diferente.
5. **Paginação.** Parar só em página vazia ou sem `ticket_id` novo; **página curta não prova o fim**, porque a API pode limitar a página abaixo de `limit` sem avisar. `reported_count` não é critério de parada, só conferência. Repetição de `ticket_id` na mesma página ou entre páginas é desduplicada, sem erro. A ordem remota não é garantida (a ordem por id crescente é só observada).
6. **Listagem vazia é erro (`EMPTY_LISTING`)**, não "nenhum chamado". Conta sem acesso devolve lista vazia. (Isso difere do incremental por `update_time` do colega, em que lista vazia é válida; como o contrato não tem incremental na listagem, vale a regra do v1.)
7. **`fields` aceita só chaves conhecidas.** O tenant respondeu HTTP 400 a `fields=type,assigned_group` no detalhe e a uma projeção ampla (ADR-0009 do colega). Use apenas as listas deste contrato: `title,status,sr_type,problem_type,problem_sub_type,third_level_category,insert_time,update_time,due_date,close_time` (listagem), `update_time,attachments` ou nenhuma projeção (detalhe).
8. **Tipo do registro.** O tipo está em `sr_type` (1 incidente, 10 solicitação). Não inferir por categoria, rótulo ou `sub_type`.
9. **Categoria.** `problem_type` pode chegar como caminho separado por `_` na documentação OFB; o contrato usa os três campos separados (`problem_type`, `problem_sub_type`, `third_level_category`) e preserva o texto. Para o núcleo comparar categorias: caminho `categoria / subcategoria [/ terceiro nível]`, comparado sem diferenciar maiúsculas, com espaços colapsados, por prefixo de segmento.
10. **Download pode devolver HTML com HTTP 200.** Qualquer resposta com `Content-Type: text/html` é `ATTACHMENT_HTML_RESPONSE`, nunca um anexo. O download vai por arquivo temporário `.parcial` e só vira definitivo ao terminar; o temporário é apagado em qualquer falha.
11. **Repetição.** Timeout, erro de rede, HTTP 429, 500, 502, 503 e 504 são repetidos até `max_attempts`, com espera de `2 s × tentativa` e a pausa mínima de `request_interval_ms`. `Retry-After` acima de 30 s encerra com `SOURCE_UNAVAILABLE`, sem esperar. Outros 4xx não são repetidos.
12. **A lista da API traz só os abertos e alguns recentes.** O histórico completo vem do painel (`read_history`). O contrato não promete que a API enxergue chamado que saiu do grupo.
13. **Estados que a API não expõe:** a aba "Histórico" (alterações) e a lista completa de atividades não têm endpoint oficial; o contrato não as cobre.
14. **Painel: o CSV pode vir cortado.** Se `rows_read` for menor que `panel_total`, o aviso é "o CSV pode ter vindo cortado" e a leitura continua.
15. **Painel, escolha da tabela:** entre os visuais, o escolhido é o que tem **todas** as colunas exigidas (`nr. ticket`, `data de solicitação`, `data de encerramento`, `status`, `categoria`, `tipo de registro de serviço`, comparadas sem diferenciar maiúsculas); em caso de vários, o que tem mais colunas preferidas (`subcategoria`, `categoria de terceiro nível`, `prazo de sla`, `status sla calculado`, `qtd reabertura`, `título`, `descrição`) e, no empate, o de menos colunas. Cabeçalhos são comparados em minúsculas, com acento.
16. **Painel, `panel_total`:** a maior soma entre os visuais **da mesma aba** da tabela escolhida que têm as colunas `categoria` e `nr. ticket (distinct_count)`, somando essa contagem. O agregado do Estoque (outra aba) conta só abertos e **não** entra.
17. **Painel, linha inválida:** número que não seja `^\d+(\.0+)?$` ou data de solicitação inválida: a linha é ignorada e contada em `rows_ignored`.
18. **Painel, texto longo:** em `description` e `solution` preservam-se as quebras de linha (`\r\n` e `\r` viram `\n`), com espaços colapsados em cada linha e no máximo uma linha vazia seguida; nos demais campos, todo espaço é colapsado. A coluna de pessoa/texto ausente fica `null`, nunca erro.
19. **Painel, status e encerramento:** `status_bucket` vem do caption como na API. `closed_on` é a data da coluna, que pode estar preenchida com um status não `CLOSED` (reaberto) ou vazia com status `CLOSED`; o contrato devolve os dois como estão e o núcleo decide (ver "Para validar", item 7).
20. **Anexo e `known_versions`:** `unchanged` só se aplica a chamado que o núcleo já leu com sucesso. Um chamado cujo detalhe falhou antes não entra em `known_versions` e é relido.

## Vigilância em produção

**Schema:** a coleta confere os tipos e enums da saída. Resposta fora do formato (`LISTING_NOT_A_LIST`, `TICKET_WITHOUT_ID`, `SCHEMA_DUPLICATE_KEY`, status HTTP inesperado) reprova a coleta.

**Invariantes** (violação manda a coleta para a quarentena e gera alerta):

- `ticket_id` presente, só dígitos e único.
- `status_bucket` presente em todo chamado. Chamado `UNKNOWN` não reprova, mas **alerta** com os captions novos, para o mapa ser revisado.
- `record_type` presente.
- `listed_count == len(tickets)`.
- `reported_count`, quando existir, não pode ser maior que `listed_count` (listagem menor que a contagem sugere truncamento).
- `opened_on` ≤ `closed_on` quando os dois existem.
- `attachments_state` obrigatório na origem `api`; `attachments` só quando `read`.
- `history`: `rows_read > 0`; `table_visual_id` presente; `opened_on` presente; `ticket_id` único; nenhuma `opened_on` anterior a 2024-07-01 (início do painel) sem aviso.

**Volume** (limiares iniciais, ajustáveis sem mudar o contrato):

- Zero chamados na listagem é sempre suspeito (`EMPTY_LISTING`).
- Ordem de grandeza observada: de centenas a poucos milhares de chamados na listagem. Queda de mais de 20% do total entre duas coletas seguidas gera alerta.
- `details_failed` maior que 5% de `details_read + details_failed` gera alerta.
- Histórico: `rows_read` menor que `panel_total`, ou queda de `rows_read` em relação à leitura anterior (o histórico só cresce), gera alerta.

## Conformidade

Fonte simulada: um servidor HTTP no host `servicedesk.exemplo.test`, base `/api/v1`, e uma pasta de CSVs. Credencial fictícia `usuario.ficticio` / `Senha-Ficticia-#123`, `account_id = conta-ficticia`. Instante de referência da coleta: `2026-11-17T12:00:00Z`. Todo texto é fictício.

Chamados simulados (`update_time` em ms; `sr_type` 1 salvo indicação):

| id | título | status (id, caption) | categoria / sub | `insert_time` | `update_time` | `due_date` | `close_time` | anexos |
|---|---|---|---|---|---|---|---|---|
| 900001 | Falha fictícia no teste de contas | 6, `ENCAMINHADO N2 ATENDIMENTO` | Conformidade / Ferramenta de Validação em Produção | 1787140800000 | 1794661200000 | 1796126400000 | nulo | `9000010000_-1` "NOK_-_Instituicao_Ficticia_-_PF.zip" (17-11-2026 09:30) |
| 900002 | Divergência fictícia de dados | 3, `EM ANÁLISE N2` | Incidentes / Motor de Qualidade de Dados | 1794277800000 | 1795200300000 | nulo | nulo | `9000020000_-2` "endpointDetails.csv", `9000020001_-3` "endpoints.csv" |
| 900003 | Dúvida fictícia sobre certificação | 9, `ATENDIMENTO ENCERRADO` | Dúvidas / Certificação | 1788264000000 | 1795348800000 | 1795348800000 | 1795348800000 | nenhum |

| # | Cenário | Fonte simulada | Saída esperada |
|---|---|---|---|
| 1 | Caminho feliz: listagem completa, paginada | Os 3 chamados; `page_size = 2`; `/sr/count` devolve `{"count": 3}`; cada chamado com o detalhe `update_time,attachments` | `listed_count = 3`, `reported_count = 3`, `pages_read = 3` (a terceira, vazia, é a que encerra a leitura), `logins = 1`, `details_read = 3`. Chamado 900001: `status_bucket = OPEN`, `record_type = incident`, `opened_at = 2026-08-19T12:00:00Z`, `opened_on = 2026-08-19`, `due_on = 2026-12-01`, `attachments_state = read`, `attachments[0] = {file_id: "9000010000_-1", file_name: "NOK_-_Instituicao_Ficticia_-_PF.zip", sent_at: "2026-11-17T12:30:00Z"}` (09:30 em Brasília). Chamado 900003: `status_bucket = CLOSED`, `closed_at = 2026-11-22T12:00:00Z`, `attachments = []` com `attachments_state = read` |
| 2 | Fuso: dia de Brasília | Chamado 900002 (`insert_time = 1794277800000`, 2026-11-10T02:30Z) | `opened_at = 2026-11-10T02:30:00Z` e `opened_on = 2026-11-09` |
| 3 | Incremental pelo detalhe, sem filtro na listagem | `known_versions = {"900001": 1794661200000, "900003": 1795348800000}`; 900002 não está no mapa; 900003 tem `update_time` igual | Detalhe lido só para 900002 (`details_read = 1`). 900001 e 900003 saem com `attachments_state = unchanged` e `attachments = null`. Nenhuma requisição à listagem contém o parâmetro `update_time` |
| 4 | Versão mudou: detalhe relido | Como o cenário 3, mas 900001 com `update_time = 1794661200001` na fonte | 900001 volta com `attachments_state = read` e a lista nova; `update_version = 1794661200001` |
| 5 | Login recusado | `/login` devolve 401 | Erro `LOGIN_REFUSED` com `HTTP 401` na mensagem. **Uma** chamada a `/login` (`logins = 1`), nenhuma outra rota chamada. A mensagem não contém `usuario.ficticio` nem `Senha-Ficticia-#123` |
| 6 | Sessão expira no meio | Depois da 2ª requisição, a sessão é invalidada e a rota devolve 401 `Non authenticated user`; o segundo login funciona | A coleta termina com sucesso, `logins = 2`; a requisição que falhou foi repetida. Com outra invalidação logo depois: `SESSION_EXPIRED` |
| 7 | Listagem vazia | `/sr` devolve `[]` na primeira página e `/sr/count` `{"count": 0}` | Erro `EMPTY_LISTING` |
| 8 | Detalhe de um chamado falha | O detalhe de 900002 devolve 500 em todas as tentativas; os outros respondem | 900002: `attachments_state = error`, `attachments_error` contendo `HTTP 500`; 900001 e 900003 normais; `details_failed = 1`. A operação não falha |
| 9 | Falha transitória | `/sr` devolve 503 na 1ª tentativa e 200 na 2ª | Sucesso; `requests` conta a repetição |
| 10 | Detalhe sem o campo de anexos | O detalhe de 900001 vem sem `attachments` | 900001: `attachments_state = error`; `attachments_error` cita que o detalhe veio sem anexos |
| 11 | Mapeamento de status (tabela exata) | Chamados com os captions: `Em Análise N2`, `ENCAMINHADO  N1  ENCERRAMENTO` (espaços duplos), `AGUARDANDO REQUISITANTE – ESSENCIAL` (travessão `–`), `AGUARDANDO REEXECUÇÃO/CONTESTAÇÃO`, `CANCELADO EMAIL RULES`, `ENCERRADO`, `Aguardando algo novo`, caption vazio | `OPEN`, `OPEN`, `WAITING`, `WAITING`, `CLOSED`, `UNKNOWN` (`ENCERRADO` não está na tabela), `UNKNOWN`, `UNKNOWN` |
| 12 | Campos oficiais do detalhe completo | `detail_level = full`; 900001 com `CustomColumn150sr = "2.2 II---15/12/2026---Plano de ajuste\nItem fictício B------"`, `CustomColumn155sr = "Instituição Fictícia"`, `CustomColumn210sr = "fvp-accounts_api_core_test-module"`, `CustomColumn82sr = 1796126400000`, campo "Nome da API" (`CustomColumn900sr`) = `"0"` e "Versão da API" (`CustomColumn901sr`) = `"V2"` | `monitored_items = [{item: "2.2 II", correction_date: "15/12/2026", justification: "Plano de ajuste"}, {item: "Item fictício B", correction_date: null, justification: null}]`, `requesting_institution = "Instituição Fictícia"`, `fvp_test_module = "fvp-accounts_api_core_test-module"`, `implementation_eta = 2026-12-01T12:00:00Z`, `api_fields = [{key: "CustomColumn901sr", label: "Versão da API", value: "V2"}]` (o `"0"` some), `custom_fields["CustomColumn900sr"] = "0"` |
| 13 | Política de texto | 900001 com `description = "Contato pessoa.ficticia@exemplo.com.br, CPF 123.456.789-09, ver https://x.exemplo.test/y?t=1"` e uma nota de `userName = "Pessoa Ficticia"` | `redacted`: `description = "Contato [EMAIL REDACTED], CPF [CPF REDACTED], ver [URL REDACTED]"`, `notes[0].author = null`. `none`: `description = null`, `notes = []`. `full`: texto e autor como vieram |
| 14 | Download feliz | `GET /sr/900001/attachment/9000010000_-1` devolve 41 bytes `application/octet-stream` | `path` termina em `900001/9000010000_-1__NOK_-_Instituicao_Ficticia_-_PF.zip`; `size_bytes = 41`; `sha256` igual ao hash do conteúdo; nenhum `.parcial` sobra na pasta |
| 15 | Download devolve HTML | A rota devolve HTTP 200 `text/html` | `ATTACHMENT_HTML_RESPONSE`; nenhum arquivo nem `.parcial` na pasta |
| 16 | Download acima do limite | `max_bytes = 10`; anexo de 41 bytes | `ATTACHMENT_TOO_LARGE`; nenhum arquivo nem `.parcial` na pasta |
| 17 | Host não permitido | `source_address` com host fora da lista | `HOST_NOT_ALLOWED`; nenhuma requisição enviada |
| 18 | Histórico: caminho feliz | Pasta com o visual da aba "Visão GERAL" (CSV de detalhe, cabeçalho completo) com as linhas da tabela abaixo, o agregado `Categoria,Data de solicitação,Nr. TICKET (DISTINCT_COUNT)` com soma 4 na mesma aba, e um visual da aba "Visão ESTOQUE" sem `Data de encerramento` | `rows_read = 3`, `rows_ignored = 0`, `panel_total = 4`, `base_date = 2026-10-20`, aviso "o CSV pode ter vindo cortado" (3 < 4). Chamado 101: `origin = history`, `opened_on = 2024-07-15`, `closed_on = 2024-08-01`, `status_bucket = CLOSED`, `record_type = incident`, `reopen_count = 2`, `sla_status = "Dentro do SLA"`, `opened_at = null`. Chamado 103: `status_bucket = OPEN`, `closed_on = null`, `sla_status = "NI"` (vem de `Status SLA Calculado`), `attachments_state = null` |
| 19 | Histórico: linhas inválidas e coluna ausente | Linhas com `Nr. TICKET` vazio, com `Data de solicitação = "sem data"` e uma boa; sem a coluna `Descrição` | `rows_read = 1`, `rows_ignored = 2`; `description = null` sem erro |
| 20 | Histórico: nenhuma tabela serve | Só visuais sem `Data de encerramento` | `HISTORY_TABLE_NOT_FOUND` |
| 21 | Histórico: texto e pessoas por política | A linha 101 com `Usuário Solicitante = pessoa.ficticia@exemplo.com.br`, `Título = TITULO SIGILOSO FICTICIO`, `Descrição = "linha 1\r\n\r\n\r\n\r\nlinha 2"` | `full`: `people.requester = "pessoa.ficticia@exemplo.com.br"`, `title = "TITULO SIGILOSO FICTICIO"`, `description = "linha 1\n\nlinha 2"`. `redacted`: `people = null`, `title = "TITULO SIGILOSO FICTICIO"`. `none`: `title = null`, `description = null`, `people = null` |
| 22 | Histórico: número em formato de planilha | `Nr. TICKET = "101.0"` e `"abc"` | `ticket_id = "101"`; a linha `abc` ignorada |

Tabela do cenário 18 (colunas relevantes; as demais conforme o cabeçalho completo):

| Nr. TICKET | Data de solicitação | Status | Data de encerramento | Tipo de Registro de Serviço | Categoria / Subcategoria / 3º nível | Prazo de SLA | Status SLA Calculado | Qtd Reabertura |
|---|---|---|---|---|---|---|---|---|
| 101 | 2024-07-15 00:00:00 | ATENDIMENTO ENCERRADO | 2024-08-01 00:00:00 | Incidente | Erro na Jornada ou Dados / Dados Cadastrais / Cadastro | 2026-12-01 00:00:00 | Dentro do SLA | 2 |
| 103 | 2026-10-01 00:00:00 | ENCAMINHADO N2 ATENDIMENTO | (vazio) | Incidente | Incidentes / Motor de Qualidade de Dados / Erro | 2026-12-01 00:00:00 | NI | 0 |
| 105 | 2026-10-20 00:00:00 | EM ATENDIMENTO N2 | (vazio) | Incidente | Conformidade / Ferramenta de Validação em Produção / FVP Manual | 2026-12-01 00:00:00 | NI | 0 |

## Para validar

Conflitos entre o v1 e o app do Caetano, e lacunas. Cada item traz as opções e uma recomendação. Os itens 1 a 8 são conflitos; os demais são lacunas.

- [ ] **1. Texto completo e pessoas do chamado.** O v1 grava título, descrição, solução, solicitante, equipes e analista (#54, 23/11/2026), porque o Sentinela roda dentro do Dream Bank. O app do Caetano passa tudo por um redator de PII antes de gravar e nunca envia pessoa à IA. É a mesma pergunta aberta em `docs/spec.md` ("Para validar", 4º item).
  - **Opção A:** gravar sempre o texto completo, como o v1.
  - **Opção B:** redigir sempre, como o app do Caetano.
  - **Opção C:** o contrato oferece `text_policy` (`full`, `redacted`, `none`) e o núcleo configura por ambiente: `full` dentro do Dream Bank, onde o uso é liberado, e `redacted` nos demais.
  - **Recomendação:** C, com `redacted` como padrão. O contrato já está escrito assim; a decisão fica só com o valor configurado. O redator do contrato é o do colega (regras 1 a 7 de "Política de texto"); as regras de mascaramento de F2 e F3 são as do v1 e diferem (ver F2, item 3).
- [ ] **2. Escopo da listagem: tipos e grupos.** O v1 lista tudo o que o usuário enxerga (`type=all`), guarda todos os tipos e não filtra por grupo. O app do Caetano lista por `assigned_group=<id>` (ids tirados do login), com `archive=0,1`, e só importa `sr_type = 1` (os outros tipos são excluídos e contados).
  - **Opção A:** fixar o v1 (`type=all`, sem grupo).
  - **Opção B:** fixar o do Caetano (por grupo, só incidente).
  - **Opção C:** o contrato devolve todos os tipos (`record_type`) e aceita `assigned_group_ids` opcional; o núcleo filtra.
  - **Recomendação:** C, como escrito. O dado da fonte é completo (D3); incidente é uma decisão do núcleo. A homologação cobre as duas formas de listar.
- [ ] **3. `account_id` no login.** O v1 envia `account_id`, `user_name` e `password` e conferiu o fluxo na instalação real. O contrato do Caetano (`contracts/sysaid-production.md`, SX-01) documenta o login só com `user_name` e `password`, e a execução autorizada de 14/10/2026 devolveu HTTP 200 sem registrar o `account_id`.
  - **Opção A:** `account_id` obrigatório.
  - **Opção B:** `account_id` opcional.
  - **Recomendação:** A, que é o conferido. Se o tenant aceitar sem, relaxar depois.
- [ ] **4. Rota de download do anexo.** O v1 usa `GET /sr/{id}/attachment/{fileId}` (conferido em 17/11/2026). O Caetano usa `GET /getFile?table=service_req&id=<id>&getFile=<fileId>` (documentação OFB, seção 4.6), com o mesmo cookie.
  - **Opção A:** só a rota do v1.
  - **Opção B:** só a do Caetano.
  - **Opção C:** o contrato fixa a do v1; a homologação cobre as duas, e a implementação tenta a segunda se a primeira devolver 404 HTML.
  - **Recomendação:** A, porque só ela foi exercida em anexos reais. O Caetano ainda lista o download como lacuna (CHECK-001, item 13).
- [ ] **5. Filtro incremental por `update_time`.** Ver armadilha 1: o v1 conferiu que não funciona; o Caetano o adotou por inferência (ADR-0028), "UNVERIFIED". O contrato segue o v1.
  - **Opção A:** seguir o v1 (lista completa sempre).
  - **Opção B:** seguir o Caetano, com o filtro e sem fallback.
  - **Recomendação:** A. Se o Caetano provar o filtro numa execução autenticada, o contrato ganha o parâmetro `updated_since` por revisão.
- [ ] **6. Parada da paginação.** O v1 pára em página curta ou sem id novo; o Caetano só em página vazia, porque uma página curta pode ser limite silencioso da API (o tenant devolveu 500 ids sem `limit`, e não está provado que `limit` maior é respeitado).
  - **Recomendação:** o do Caetano (página vazia ou sem id novo), que é mais seguro e custa uma requisição a mais. Já escrito assim.
- [ ] **7. Quem é "aberto" e "encerrado".** O v1 trata como encerrado o chamado que tem data de encerramento ou cujo caption casa `encerrad|fechad|resolvid|cancelad|conclu`, e qualquer outro como aberto (inclusive status desconhecido). O Caetano usa a tabela oficial exata (ADR-0021), deixa o desconhecido como `UNKNOWN` (nem aberto nem encerrado) e não usa data de encerramento nem arquivamento.
  - **Opção A:** v1.
  - **Opção B:** Caetano, e o núcleo decide o resto.
  - **Recomendação:** B no contrato (campo `status_bucket`, mais `closed_on`/`closed_at` sem interpretação). O núcleo decide `aberto` e a política para `UNKNOWN`. Atenção: com a tabela, o caption `ENCERRADO` (que a massa de teste do v1 usa) vira `UNKNOWN` e o v1 o trataria como encerrado.
- [ ] **8. Captions de cancelamento.** O texto da ADR-0021 cita só `Cancelado Email Rules` como cancelamento; o código `TicketStatus.FromSysaidCaption` também aceita `CANCELADO` e `CANCELADO PELO REQUISITANTE`. O contrato segue o código.
  - **Recomendação:** manter o código e pedir ao Caetano que atualize a ADR.
- [ ] **9. Campos do detalhe completo não verificados pelo v1.** O v1 só confirmou `title`, as datas, categoria e anexos; os nomes de descrição, notas e solução "não foram conferidos" (#54). O Caetano os lê do detalhe sem projeção (`description`, `solution`, `notes`, `activities`, `CustomColumn*sr`), mas o formato e a completude de `activities` e das notas seguem como VERIFY.
  - **Recomendação:** manter `detail_level = full` fora do padrão até um cenário de homologação com resposta real anonimizada. Até lá, o texto do histórico vem do painel (`read_history`).
- [ ] **10. `archive=0,1`.** O Caetano usa `archive=0,1` e cita que a cobertura de chamados arquivados e do período é VERIFY; o v1 não usa. O contrato deixa `include_archived = false` por padrão.
  - **Recomendação:** conferir em produção se `archive=0,1` acrescenta chamados à listagem; se sim, mudar o padrão.
- [ ] **11. Sentinela `"0"`.** O Caetano preserva o bruto no chamado e remove a sentinela só antes da IA. O contrato anula nos campos tipados e preserva em `custom_fields`.
  - **Recomendação:** manter. O núcleo que precisar da impressão digital do bruto usa `custom_fields`.
- [ ] **12. Formato do item monitorado.** `CustomColumn150sr` traz o "item" em texto livre da regra de formulário; o contrato não garante que seja o código do Manual (`2.5`, `2.2 II`) nem o formato de `correction_date`. Sem amostra real não dá para casar com `reference/` (D12).
  - **Recomendação:** pedir ao colega 5 valores reais anonimizados para fechar o formato e acrescentar um cenário de conformidade.
- [ ] **13. Coluna de nome e versão da API.** A chave `CustomColumn<N>sr` não é conhecida; o app do Caetano identifica por `keyCaption`. O v1 só tem a coluna `Nome e Versão da API` do painel.
  - **Recomendação:** manter o reconhecimento por `keyCaption`; registrar a chave real na primeira leitura de produção.
- [ ] **14. Formato do manifesto do painel.** O contrato `read_history` recebe a lista de visuais (`visual_id`, `tab`, `name`, `path`, `exported_at`). O formato final é definido em `QS-obter-quicksight.md`, que ainda não existe.
  - **Recomendação:** o contrato de obter devolve exatamente essa lista; ajustar `visuals` aqui ao fechar `QS-obter`.
- [ ] **15. Cobertura da API.** A API devolve só os abertos e alguns recentes (v1); o Caetano ainda não provou se `GET /sr` cobre todo o grupo nem se o chamado que saiu do grupo continua visível (CHECK-001, itens 4 e 5). Isso muda o que a conferência de abertos API × painel pode concluir.
  - **Recomendação:** tratar o painel como fonte do histórico e a API como fonte do estado atual dos abertos, e manter o aviso de divergência no núcleo.
- [ ] **16. Volume real.** O v1 fala em "poucas centenas de chamados" na listagem; o Caetano encontrou 2000 ids em quatro páginas (parou no orçamento). Os limiares de vigilância acima são propostas.
  - **Recomendação:** ajustar os limiares depois das três primeiras coletas reais.

## Origem

**v1 (`sentinela-opf-v1`):**

- `docs/arquitetura.md`, seção "Service Desk": login com `account_id`, uma tentativa por sincronização, filtro por data que não funciona, lista inteira a cada sync, detalhe só do `update_time` alterado, anexo por `fileId`, `max_anexos`, host restrito.
- `docs/arquitetura.md`, seção "Histórico de chamados": tabela de detalhe da aba Visão Geral, colunas exigidas e preferidas, `total_do_painel`, texto livre e pessoas (#54), "o histórico só cresce".
- `sentinela/service_desk/coletor.py`:
  - docstring do módulo (rotas conferidas em 17/11/2026);
  - `CAMPOS_LISTA`, `CAMPOS_DETALHE`;
  - `ler_chamado`, `ler_anexos`, `legenda_para_iso` (fuso de Brasília), `_texto`;
  - `ClienteSysAid` (login, repetição, relogin único, paginação em `listar_chamados`, `baixar` em streaming, HTML como erro, `LIMITE_ANEXO`);
  - `nome_seguro`, `chamado_aberto` e `RE_STATUS_ENCERRADO`, `normalizar_categoria`, `na_categoria`;
  - `ParametrosServiceDesk` (`conta`, `tamanho_pagina`).
- `sentinela/service_desk/historico.py`: `EXIGIDAS`, `PREFERIDAS`, `TEXTOS`, `TEXTOS_LONGOS`, `ler_chamado`, `tabela_de_chamados`, `total_do_painel`, `numero_do_chamado`; `sentinela/quicksight/leitura.py`: `data_iso`, `achar_visual`, `iterar_linhas`.
- `tests/test_service_desk.py`: `SysAidFalso` (formas de resposta, cookie, 401, HTML de anexo), cenários de primeira carga, login recusado, sessão expirada, paginação, detalhe quebrado, limite de anexos; `tests/test_historico_chamados.py`: cabeçalho e linhas do painel, números e datas, texto longo.
- Issue #54 (`danmendesdev/sentinela-opf-v1`): texto completo e pessoas.

**App do Caetano (`openfinance-incident-intelligence`):**

- `adr/0021-official-status-mapping.md` e `packages/core/TicketStatus.cs` (`FromSysaidCaption`, versão 3).
- `adr/0028-incremental-discovery-by-update-time.md` (filtro `update_time`, UNVERIFIED).
- `adr/0009-legacy-service-record-type.md` (citado em `contracts/sysaid-production.md`: `sr_type`), `adr/0011` (limit/offset), `adr/0006` (repetição e prazos), `adr/0044-solicitacao-de-logs-fvp-a-estrutura.md` (rota de escrita, fora deste contrato).
- `contracts/sysaid-production.md`: operações SX-01 a SX-13, mapa de campos oficiais (`CustomColumn155sr`, `82sr`, `129sr`, `119sr`, `reopen_counter`, `attachments`), paginação, `fields` rejeitados.
- `packages/infrastructure/SysaidClients.cs`: `ReadOnlySysaidHandler` (rotas e query permitidas, `/getFile`), `SysaidNormalizer`; `packages/infrastructure/SysaidApiFields.cs`.
- `packages/core/TicketMonitoringContext.cs` (`CustomColumn150sr`), `packages/core/TicketTestContext.cs` (`CustomColumn210sr`), `packages/core/OfficialApiFields.cs` (sentinelas), `packages/core/Analysis.cs` (redator de PII).
- `docs/dominio/validacao-service-desk.md` (CHECK-001, lacunas da API).
