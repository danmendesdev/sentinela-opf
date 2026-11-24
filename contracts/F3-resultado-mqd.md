# F3: Resultado do MQD

Situação: ativa

## Resumo

O MQD (Motor de Qualidade de Dados) mede a qualidade dos dados que as APIs do Dream Bank devolvem. Uma vez por semana, o relatório vira **um chamado por família de API** no Service Desk, com CSVs anexados. Este contrato lê esses CSVs e devolve as **linhas tipadas**: endpoint, campo, erro, quantidade de ocorrências e os totais do endpoint.

O núcleo usa o resultado para:

- saber quais campos de quais rotas estão fora do padrão e quantas vezes;
- agrupar o mesmo erro entre semanas pela assinatura (`error_signature`);
- alimentar a conferência do item 2.5 do Manual (item manual do MQD).

Escopo e limites:

- **Entrada:** os arquivos já baixados (a lista de anexos e o download são do F1, D6). O contrato não acessa rede.
- **D7:** o MQD guarda o resultado tipado, não o arquivo. Os CSVs ficam no Service Desk; o banco guarda só a referência.
- **Aderência do MQD:** é só contagem de chamados no núcleo. O contrato não calcula percentual de aderência.
- **Fora do contrato:** escolher qual chamado é do MQD (o núcleo usa a categoria "Incidentes / Motor de Qualidade de Dados", prefixo de segmento, sem diferenciar maiúsculas), decidir o que é incidente ou problema, e escolher o chamado da semana.

## Forma da fonte

Três CSVs **separados** (não vêm num zip) anexados ao chamado:

| Arquivo | Conteúdo | Uso |
|---|---|---|
| `endpointDetails.csv` | uma linha por campo com erro | **obrigatório** |
| `endpoints.csv` | uma linha por endpoint **que teve erro** | opcional, completa a rota e os totais |
| `xFapiList.csv` | lista de interações | ignorado |

### `endpoints.csv`

```
ID,FamilyType,Endpoint,Requests,RequestsWithErrors,TotalErrors
EP-0,accounts,/accounts/v2/accounts/{accountId}/transactions,1000,50,41
EP-1,balances,/accounts/v2/accounts/{accountId}/balances,2000,0,0
```

### `endpointDetails.csv`

```
ID,Field,Error,TotalErrors
EP-0-1,data.codeISPB,"Does not match pattern '^[0-9A-Z]{8}$'",40
EP-0-2,data.transactionAmount.currency,"Invalid type. Expected: string, given: null",1
```

- O `ID` do detalhe tem o formato `<ID do endpoint>-<n>`. O endpoint dono é o `ID` sem o último `-<n>` (corte em `rsplit("-", 1)`), comparado por igualdade exata com o `ID` de `endpoints.csv`.
- Delimitador: `,` ou `;`. É `;` se o cabeçalho tem mais `;` do que `,`.
- Codificação: UTF-8 (com ou sem BOM); se falhar, Latin-1.
- Colunas: nomes sem diferenciar maiúsculas, em qualquer ordem, com espaços das pontas ignorados.
- Números podem vir com separador de milhar (`1.000`, `1,000`): remove-se `.` e `,` e converte-se para inteiro (por isso `1.000` vale 1000, e não decimal).

## Entrada

### Operação `read_mqd_report`

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Pasta onde estão os CSVs baixados. Na homologação, aponta para a fonte simulada |
| attachments | list<object> | sim | Anexos do chamado, vindos do F1 |

`attachments[]`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| file_name | string | sim | Nome do anexo no Service Desk |
| path | string | sim | Caminho do arquivo baixado, relativo a `source_address` |
| sent_at | datetime | não | `attachments[].sent_at` do F1 |

Credenciais: nenhuma.

**Escolha do arquivo.** Dentro de `attachments`:

- o **detalhe** é o anexo mais recente (maior `sent_at`; empate: o último da lista) cujo nome, sem diferenciar maiúsculas, começa por `endpointdetails` e termina em `.csv`;
- o de **endpoints** é o mais recente que começa por `endpoints` e termina em `.csv`;
- os demais, inclusive `xFapiList.csv`, são ignorados.

## Saída

### Objeto `mqd_report`

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| has_report | boolean | sim | `true` se há arquivo de detalhe. Sem ele: `false` e as listas vazias |
| report_sent_at | datetime | não | `sent_at` do anexo de detalhe |
| api_families | list<string> | sim | Valores distintos de `family_type`, em ordem alfabética (de `endpoints.csv`) |
| endpoints | list<mqd_endpoint> | sim | Todas as linhas de `endpoints.csv` |
| rows | list<mqd_row> | sim | Uma por linha válida de `endpointDetails.csv`, na ordem do arquivo |
| not_understood_count | integer | sim | Quantidade de avisos (todos, mesmo os que passam de 20) |
| warnings | list<string> | sim | Os primeiros 20 avisos, sem dado pessoal |
| details_file_name | string | não | Nome do anexo de detalhe usado |
| endpoints_file_name | string | não | Nome do anexo de endpoints usado |

### `mqd_endpoint`

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| id | string | sim | Coluna `ID` |
| family_type | string | não | Coluna `FamilyType` |
| endpoint | string | não | Coluna `Endpoint`, normalizada como a rota (abaixo) |
| requests | integer | não | Coluna `Requests` |
| requests_with_errors | integer | não | Coluna `RequestsWithErrors` |
| total_errors | integer | não | Coluna `TotalErrors` |

### `mqd_row`

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| line_number | integer | sim | Linha do arquivo (cabeçalho = 1) |
| detail_id | string | sim | Coluna `ID` |
| endpoint_id | string | sim | `detail_id` sem o último `-<n>` |
| api_family | string | não | `family_type` do endpoint; `null` se não achou |
| route | string | sim | Rota normalizada do endpoint; `"(endpoint não identificado)"` se `endpoint_id` não está em `endpoints.csv` |
| field | string | não | Coluna `Field`, mascarada (abaixo) |
| error | string | não | Coluna `Error`, mascarada |
| error_text | string | sim | `"<field>: <error>"`; só um deles se o outro é vazio. Até 300 caracteres |
| error_signature | string | sim | Assinatura estável (abaixo) |
| total_errors | integer | sim | Coluna `TotalErrors`; `1` se a coluna não existe ou está vazia |
| endpoint_requests | integer | não | `requests` do endpoint |
| endpoint_requests_with_errors | integer | não | `requests_with_errors` do endpoint |
| endpoint_total_errors | integer | não | `total_errors` do endpoint |

### Erros

Formato: `{"error": {"code": "<CODE>", "message": "<texto sem dado do arquivo>"}}`.

| code | Quando |
|---|---|
| FILE_NOT_FOUND | o `path` de um anexo escolhido não existe |
| DETAILS_MISSING_COLUMN | falta `ID`, `Field` ou `Error` em `endpointDetails.csv`. Mensagem: `endpointDetails.csv sem a coluna <nome>` |
| CSV_UNREADABLE | o arquivo de detalhe não decodifica ou não tem cabeçalho |

## Semântica e armadilhas conhecidas

1. **O arquivo de detalhe é a condição de existência.** Sem ele, `has_report = false` (sem erro): o chamado ainda não tem relatório.
2. **`endpoints.csv` só lista endpoints com erro.** Endpoint sem erro não aparece; por isso `endpoints` não é o inventário de rotas.
3. **Avisos** (cada um soma em `not_understood_count`; só os 20 primeiros ficam em `warnings`):
   - `endpoints.csv ausente`;
   - `endpoints.csv sem as colunas ID e Endpoint` (o arquivo é ignorado);
   - `Linha <n> sem campo e sem erro, ignorada` (a linha não gera `mqd_row`);
   - `Linha <n>: ID <id> não consta em endpoints.csv`.
4. **Normalização da rota** (`endpoint`, `route`): como em F2: sem host e sem query; se tem `/open-banking/`, descarta até ele; segmento vira `{id}` pelas mesmas regras (só dígitos, `urn:`, UUID, 12 ou mais caracteres com dígito). Segmentos que já são `{accountId}` ficam como estão. Sem método HTTP. Até 200 caracteres.
5. **Mascaramento e assinatura:** `field`, `error` e `error_text` usam o mascaramento de pessoa do F2 ("Privacidade e mascaramento"): e-mail, CPF e CNPJ, JWT. `error_signature` é igual à do F2 (mesmos 8 passos, até 200 caracteres), aplicada sobre `"<field>: <error>"`, **sem** o passo 7 (versão do validador não se aplica ao MQD). O valor de campo dentro da mensagem (ex.: `'^[0-9A-Z]{8}$'`) é regra do esquema, não dado pessoal, e fica.
6. **O `TotalErrors` do detalhe** é por (endpoint, campo, erro). O do endpoint soma os de todos os campos. O contrato **não** confere a soma: a diferença é possível e só alerta na vigilância.
7. **Detalhe de outro endpoint com o mesmo erro** gera linhas diferentes (uma por `detail_id`); o agrupamento é do núcleo, por `error_signature` e `route`.
8. **Relatório semanal:** a data do relatório é a data de envio do anexo de detalhe. Quando o mesmo chamado recebe um novo anexo, o novo substitui o anterior (o mais recente vale).
9. **Delimitador e codificação** variam entre exportações. A saída é a mesma para os formatos equivalentes.
10. **O formato não é coberto pelo app do Caetano.** A análise genérica dele não tem leitor de MQD; este contrato vem só do v1 (conferido com anexos reais).

## Vigilância em produção

**Schema:** tipos e enums da saída. Coluna obrigatória ausente (`DETAILS_MISSING_COLUMN`) reprova a coleta.

**Invariantes:**

- `has_report = true` implica `details_file_name` presente.
- `endpoint_id` presente em toda linha; `total_errors ≥ 1` em toda linha.
- `endpoint_total_errors` (quando existe) é maior ou igual à soma de `total_errors` das linhas do endpoint: se for menor, **alerta**.
- `not_understood_count` maior que zero **alerta** (formato novo ou arquivo incompleto), sem reprovar.
- `rows` vazia com `has_report = true` é válido (relatório sem erros) e **alerta** se ocorrer em duas semanas seguidas com `endpoints` não vazio.

**Volume** (limiares iniciais):

- Semana útil sem nenhum chamado MQD (feita pelo núcleo a partir do F1) é suspeita.
- `rows` de uma família: ordem de dezenas a poucas centenas; mais de 5 vezes a semana anterior, ou queda a zero, **alerta**.
- Mais de 30% das linhas com `ID` fora de `endpoints.csv` **alerta**.

## Conformidade

Fonte simulada: pasta com os CSVs, um chamado MQD fictício de número 900002 (F1). Todo dado é fictício.

Massa-base (UTF-8, delimitador `,`):

`endpoints.csv`

```
ID,FamilyType,Endpoint,Requests,RequestsWithErrors,TotalErrors
EP-0,accounts,/accounts/v2/accounts/{accountId}/transactions,1000,50,41
EP-1,balances,/accounts/v2/accounts/{accountId}/balances,2000,0,0
```

`endpointDetails.csv`

```
ID,Field,Error,TotalErrors
EP-0-1,data.codeISPB,"Does not match pattern '^[0-9A-Z]{8}$'",40
EP-0-2,data.transactionAmount.currency,"Invalid type. Expected: string, given: null",1
```

`xFapiList.csv`: qualquer conteúdo.

Anexos: `endpointDetails.csv` e `endpoints.csv` com `sent_at = 2026-11-23T14:00:00Z`; `xFapiList.csv` com o mesmo `sent_at`.

| # | Cenário | Fonte simulada | Saída esperada |
|---|---|---|---|
| 1 | Caminho feliz | Massa-base | `has_report = true`, `report_sent_at = 2026-11-23T14:00:00Z`, `api_families = ["accounts", "balances"]`, `endpoints` com 2 itens (EP-0: `requests = 1000`, `requests_with_errors = 50`, `total_errors = 41`), `rows` com 2 itens, `not_understood_count = 0`. Linha 1: `line_number = 2`, `detail_id = EP-0-1`, `endpoint_id = EP-0`, `api_family = accounts`, `route = /accounts/v2/accounts/{accountId}/transactions`, `field = data.codeISPB`, `error_text = "data.codeISPB: Does not match pattern '^[0-9A-Z]{8}$'"`, `total_errors = 40`, `endpoint_requests = 1000`, `endpoint_requests_with_errors = 50`, `endpoint_total_errors = 41`. Linha 2: `total_errors = 1`, `error_signature = "data.transactionAmount.currency: Invalid type. Expected: string, given: null"` |
| 2 | Formato equivalente | A massa-base com `;`, BOM no início, colunas fora de ordem (`Error;ID;TotalErrors;Field`) e cabeçalho em minúsculas | Saída igual à do cenário 1, byte a byte na serialização |
| 3 | Detalhe de endpoint ausente do `endpoints.csv` | `endpointDetails.csv` com a linha `EP-7-1,data.x,Required,3` | Linha com `route = "(endpoint não identificado)"`, `api_family = null`, `endpoint_requests = null`; `not_understood_count = 1`, `warnings = ["Linha 4: ID EP-7-1 não consta em endpoints.csv"]` |
| 4 | Sem `endpoints.csv` | Anexos só com `endpointDetails.csv` | `has_report = true`, `endpoints = []`, `api_families = []`, todas as linhas com `route = "(endpoint não identificado)"`; `warnings` contém `endpoints.csv ausente` |
| 5 | Sem arquivo de detalhe | Anexos só com `endpoints.csv` e `xFapiList.csv` | `has_report = false`, `rows = []`, `endpoints = []`, sem erro |
| 6 | Coluna obrigatória ausente | `endpointDetails.csv` com cabeçalho `ID,Field,TotalErrors` | erro `DETAILS_MISSING_COLUMN`, mensagem `endpointDetails.csv sem a coluna Error` |
| 7 | Linha sem campo e sem erro | Uma linha `EP-0-3,,,5` | A linha não vira `mqd_row`; `not_understood_count = 1`; `warnings` cita a linha |
| 8 | Número com milhar | `endpoints.csv` com `Requests = "1.000"` e `"2,500"` | `requests = 1000` e `2500` |
| 9 | Escolha do anexo mais recente | Dois `endpointDetails.csv` (`sent_at` 2026-11-16 e 2026-11-23) com conteúdos diferentes | Usa o de 23/11; `report_sent_at = 2026-11-23T...`; `details_file_name` igual ao dele |
| 10 | Dado pessoal não vaza | Linha `EP-0-4,data.email,"Valor pessoa.ficticia@exemplo.com.br e 12345678909 inválidos",2` | `error = "Valor [e-mail removido] e <documento> inválidos"`; a saída serializada não contém `pessoa.ficticia` nem `12345678909` |
| 11 | Relatório sem erros | `endpointDetails.csv` só com o cabeçalho | `has_report = true`, `rows = []`, `not_understood_count = 0` |
| 12 | Rota normalizada | `Endpoint = https://api.dreambank.com.br/marca/open-banking/accounts/v2/accounts/3fa85f64-5717-4562-b3fc-2c963f66afa6/transactions?page=1` | `route = /accounts/v2/accounts/{id}/transactions` |
| 13 | Coluna `TotalErrors` ausente no detalhe | Cabeçalho `ID,Field,Error` | `total_errors = 1` em todas as linhas |

## Para validar

- [ ] **1. Quem é o dono do formato.** O formato dos CSVs do MQD vem só do v1, conferido com anexos reais. O app do Caetano não tem leitor de MQD e trata CSV como anexo genérico (P1, JSON/XML, sem CSV do MQD).
  - **Recomendação:** F3 é o leitor do MQD; o Caetano consome a saída. Pedir ao dono do MQD o schema oficial dos três CSVs para fechar o contrato.
- [ ] **2. Mascaramento do erro.** Mesmo conflito do F2 (item 3): o v1 usa `[e-mail removido]` e `<documento>`; o Caetano usa `[EMAIL REDACTED]`, `[CPF REDACTED]`. Aqui vale a mesma decisão do F2, para as duas fontes não divergirem.
  - **Recomendação:** o do F2 (união, marcadores do v1).
- [ ] **3. Texto do erro e `text_policy`.** O F1 tem `text_policy` (`full`, `redacted`, `none`) para texto livre. No MQD, o `Error` é mensagem de esquema, quase sem dado pessoal, e o v1 sempre grava mascarado.
  - **Opção A:** F3 sempre mascara, sem parâmetro.
  - **Opção B:** F3 também aceita `text_policy`.
  - **Recomendação:** A. O risco é baixo, e um parâmetro a mais não tem uso conhecido.
- [ ] **4. Mais de uma família por chamado.** O v1 assume um chamado por família de API e deriva `api_families` do `FamilyType`. Se um chamado trouxer várias famílias, `api_families` já cobre, mas o v1 nunca testou.
  - **Recomendação:** manter; revisar na primeira ocorrência real.
- [ ] **5. `endpoints.csv` só lista endpoints com erro.** Para medir proporção de erro por rota (requisições com erro sobre o total) seria preciso o inventário completo; os CSVs não o trazem.
  - **Recomendação:** o núcleo não calcula taxa por rota; só total de erros por semana. Se o MQD passar a entregar o inventário, revisar o contrato.
- [ ] **6. Soma de erros do endpoint.** A soma dos `TotalErrors` das linhas pode diferir do `TotalErrors` do endpoint (o v1 não confere). O invariante da vigilância é só alerta.
  - **Recomendação:** conferir com dados reais e, se a diferença for sempre zero, tornar o invariante reprovante.
- [ ] **7. Relatório novo no mesmo chamado.** O contrato usa o anexo mais recente. Se a semana seguinte reabrir o mesmo chamado (em vez de abrir outro), o histórico da semana anterior sai do dado lido, embora os anexos continuem no Service Desk.
  - **Recomendação:** o núcleo guarda o resultado de cada semana (D7) antes de ler o seguinte; o `report_sent_at` identifica a semana.
- [ ] **8. Coluna de item do Manual.** O MQD é o item manual `2.5` do Manual. O CSV não traz o item; o núcleo associa pela categoria do chamado.
  - **Recomendação:** manter a associação no núcleo.

## Origem

**v1 (`sentinela-opf-v1`):**

- `docs/arquitetura.md`, seção "MQD e FVP": relatório semanal, um chamado por família de API, três CSVs separados, `endpoints.csv` só com endpoints com erro, `xFapiList.csv` ignorado, aderência por contagem, item manual `2.5`.
- `sentinela/service_desk/mqd_fvp.py`:
  - `ler_relatorio_mqd` (escolha do anexo mais recente por prefixo e extensão, `sent_at` como data do relatório);
  - leitura de CSV (delimitador pelo cabeçalho, BOM, Latin-1, colunas sem diferenciar maiúsculas);
  - `_numero` (remove `.` e `,`);
  - junção por `rsplit("-", 1)[0]`;
  - avisos (`endpoints.csv` ausente, sem colunas, linha sem campo e erro, ID fora do `endpoints.csv`, até 20 mantidos e todos contados);
  - `limpar`, `rota_da_url` (mascaramento, assinatura e rota, compartilhados com o F2).
- `tests/test_mqd_fvp.py`: massa `ENDPOINTS` e `DETALHES` (EP-0, EP-1, `data.codeISPB`, `data.transactionAmount.currency`), testes de leitura do relatório, de delimitador `;` com BOM e colunas fora de ordem, de coluna ausente, de relatório sem `endpoints.csv`.

**App do Caetano (`openfinance-incident-intelligence`):**

- `contracts/attachment-evidence-pipeline.md`: análise genérica de anexos (HTML e JSON/XML); não cobre CSV do MQD.
- `packages/core/Analysis.cs`: regras do redator de PII, comparadas no item 2.
