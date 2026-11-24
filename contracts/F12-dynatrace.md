# F12: Métrica e problema do Dynatrace

Situação: ativa (granularidade diária). A coleta intraday está rascunhada em "Operação planejada" e só vira ativa depois da decisão em "Para validar", item 1.

## Resumo

Duas coleções do Dynatrace do Dream Bank:

- **Métricas diárias por rota e método:** requisições, erros, disponibilidade e latência p95 de cada rota em cada dia.
- **Problemas (*problems*):** os eventos de degradação que o Dynatrace abre e fecha, com título, severidade, início, fim, rota e serviço afetados.

O núcleo usa as métricas para a disponibilidade e a latência por rota (aviso quando o último dia fica abaixo da meta) e os problemas abertos para gerar incidente do item 2.1 do Manual. Pela D3, a implementação só devolve o dado tipado. A meta (o v1 usa 99,5%), a lista de status "aberto" e o item do Manual são do núcleo.

Pela D11, a fonte só é integrada dentro da companhia; fora dela existe o coletor simulado.

## Forma da fonte

### Fonte simulada (base da homologação)

Uma pasta (`source_address`) com dois tipos de arquivo CSV, no layout que o v1 lê hoje. Vale o arquivo mais recente de cada tipo, pelo nome. Codificação UTF-8 (com ou sem BOM), separador `,` ou `;` (o que aparecer mais no cabeçalho). Datas em `aaaa-mm-dd[Thh:mm[:ss]][fuso]` ou `dd/mm/aaaa[ hh:mm[:ss]]`; sem fuso valem como Brasília. Números em `99.5`, `99,5`, `1.234,5` ou com `%`.

`metricas_<aaaa-mm-dd>.csv`:

| Coluna | Campo do contrato | Obrigatória |
|---|---|---|
| `dia` | `day` | sim |
| `rota` | `route` | sim |
| `requisicoes` | `requests` | sim |
| `erros` | `errors` | não |
| `metodo` | `method` | não |
| `servico` | `service` | não |
| `disponibilidade` | `availability_pct` | não |
| `latencia_p95_ms` | `latency_p95_ms` | não |

`problemas_<aaaa-mm-dd>.csv`:

| Coluna | Campo do contrato | Obrigatória |
|---|---|---|
| `problema` | `problem_id` | sim |
| `titulo` | `title` | sim |
| `status` | `status` | sim |
| `severidade` | `severity` | não |
| `inicio` | `started_at` | não |
| `fim` | `ended_at` | não |
| `rota` | `route` | não |
| `servico` | `service` | não |

### Fonte real (inferida, a confirmar dentro da companhia)

A API pública do Dynatrace, com token de API no cabeçalho `Authorization: Api-Token <token>`:

- **Métricas:** `GET /api/v2/metrics/query` com `metricSelector`, `resolution=1d`, `from` e `to`, separando por rota e método. Resposta: `result[].data[]` com `dimensions` e `timestamps`/`values`. Os seletores prováveis são `builtin:service.requestCount.total`, `builtin:service.errors.total.count` e o percentil 95 de `builtin:service.response.time`, que vem em microssegundos. A separação por "rota e método" depende de como o Dynatrace do Dream Bank nomeia as requisições (*key requests* ou nome de requisição), e ainda não foi confirmada.
- **Problemas:** `GET /api/v2/problems` com `from`, `to` e `problemSelector`; resposta com `problems[]` (`problemId`, `displayId`, `title`, `severityLevel`, `status` `OPEN` ou `CLOSED`, `startTime` e `endTime` em milissegundos desde 1970, `-1` quando aberto, `affectedEntities`) e paginação por `nextPageKey`.

Nada disso foi visto na fonte real: está em "Para validar", item 2.

## Entrada

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Pasta (simulada) ou URL base do ambiente Dynatrace (real). Na homologação, aponta para a fonte simulada. |
| date_from | date | `collect_daily_metrics`: sim | Primeiro dia da coleta, inclusive (Brasília). |
| date_to | date | `collect_daily_metrics`: sim | Último dia da coleta, inclusive. Não pode ser depois do dia anterior ao de hoje em Brasília: o dia corrente é parcial e não é devolvido. |
| window_from | datetime | `collect_problems`: sim | Início da janela de problemas. |
| window_to | datetime | `collect_problems`: sim | Fim da janela. |
| entity_filter | list<string> | não | Serviços (valores de `service`) a coletar. Sem o parâmetro, todos. |

Credenciais: `dynatrace_api_token` (nome proposto; token de API com os escopos de leitura de métricas e problemas). Ausente na fonte simulada. O nome real e o escopo do token são da companhia.

## Operações

### collect_daily_metrics

Devolve o envelope de coleta (campos `records`, `collected_at`, `source_version`, `rejected_count` e `rejected_samples`, como definido em F11) com `route_metric` em `records`, um por (`day`, `route`, `method`) dentro de `date_from` a `date_to`.

- É uma coleta por janela de dias, não retrato: devolve só os dias pedidos. A fonte simulada, que é um arquivo, devolve as linhas do arquivo cujo `day` cai na janela.
- Chave repetida (mesmo `day`, `route`, `method`): vale a última lida. Aviso em `rejected_samples`.
- Dia sem nenhuma linha dentro da janela não é erro. O núcleo decide se é suspeito (ver "Vigilância").

### collect_problems

Devolve o envelope com `problem` em `records`.

- Garantia: a lista contém **todo problema aberto em `window_to`**, qualquer que seja a data de início, e os problemas que tiveram atividade (abertos ou fechados) dentro da janela. Assim, um problema que existia no retrato anterior e agora não aparece como aberto é um problema que fechou, e o núcleo pode resolvê-lo.
- Na fonte simulada, o arquivo é o retrato completo: devolve todas as linhas e o filtro por janela não se aplica.

## Saída

### route_metric

| Campo | Nome no v1 | Tipo | Obrigatório | Descrição |
|---|---|---|---|---|
| day | `dia` | date | sim | Dia da medição, em Brasília. |
| route | `rota` | string | sim | Caminho da rota normalizado: sem host, com `/` no início, sem `/` no fim. |
| method | `metodo` | string | não | Verbo HTTP em maiúsculas. Vazio = a métrica não separa por método. |
| service | `servico` | string | não | Serviço do Dynatrace que atende a rota. Em F11, corresponde ao `component` (ver "Para validar", item 3 de F11). |
| requests | `requisicoes` | integer | sim | Total de requisições no dia. Maior ou igual a 0. |
| errors | `erros` | integer | não | Total de requisições com erro. Vazio quando a fonte não informa. |
| availability_pct | `disponibilidade` | decimal | não | Disponibilidade do dia, de 0 a 100. Ver "Disponibilidade derivada". |
| availability_derived | (novo) | boolean | sim | `true` se a implementação calculou `availability_pct` a partir de `errors` e `requests`. |
| latency_p95_ms | `latencia_p95_ms` | decimal | não | Latência p95 do dia, em milissegundos. |

A chave é (`day`, `route`, `method`), com `method` vazio igual a vazio.

**Disponibilidade derivada.** Se a fonte traz `availability_pct`, a implementação o devolve como veio (`availability_derived=false`). Se não traz, `requests` é maior que 0 e `errors` existe, a implementação calcula `100 × (1 − errors ÷ requests)`, arredondado a 4 casas, e marca `availability_derived=true`. O v1 faz isto com erros ausentes contados como 0; este contrato não faz: sem `errors`, `availability_pct` fica vazio. Com `requests=0`, fica vazio (a rota "sem tráfego").

### problem

| Campo | Nome no v1 | Tipo | Obrigatório | Descrição |
|---|---|---|---|---|
| problem_id | `problema` | string | sim | Identificador do problema no Dynatrace. Único na coleta. |
| title | `titulo` | string | sim | Título do problema. |
| status | `status` | string | sim | Status como a fonte informa (`OPEN`, `CLOSED`, `aberto`…). Sem tradução. O núcleo decide o que é "aberto". |
| severity | `severidade` | string | não | Severidade como a fonte informa. |
| started_at | `inicio` | datetime | não | Início, com fuso. |
| ended_at | `fim` | datetime | não | Fim, com fuso. Vazio enquanto aberto (o `-1` do Dynatrace vira vazio). |
| route | `rota` | string | não | Rota afetada, normalizada como em `route_metric`. |
| service | `servico` | string | não | Serviço afetado. |

A chave é `problem_id`.

Enums: nenhum no contrato. `status` e `severity` são texto livre de propósito; o v1 trata como abertos os status `open`, `aberto`, `active` e `ativo`, sem diferença de caixa, e essa lista é configuração do núcleo.

## Semântica e armadilhas conhecidas

- **Dia fechado:** o contrato só devolve dias completos. O dia corrente em Brasília nunca entra.
- **Fuso do dia:** o "dia" é o dia em Brasília. O Dynatrace agrega por padrão em UTC; a implementação alinha a janela a `America/Sao_Paulo` ou documenta o desvio (ver "Para validar", item 4).
- **Meta de disponibilidade e "sem tráfego"** são regras do núcleo, não da fonte. O v1 usa 99,5% e olha o último dia da tabela.
- **O problema não traz rota nem serviço na API real** do jeito que o v1 imagina: o Dynatrace lista entidades afetadas. Como a implementação escolhe a `route` e o `service` do problema é detalhe a confirmar (item 2).
- **Volume:** um problema aberto há dias aparece em toda coleta. O núcleo deduplica por `problem_id`.
- **PII:** os campos são técnicos. O título de um problema pode conter, por descuido, um identificador de cliente; o núcleo trata como texto não confiável.

## Operação planejada: coleta intraday (v1 #64)

Rascunho; não é parte da conformidade enquanto o "Para validar", item 1, estiver aberto.

`collect_intraday_metrics`: mesma fonte, mesma credencial e a mesma chave de rota. Janela curta, agregada em buckets de 5 minutos, para as últimas 24 horas.

| Campo | Tipo | Descrição |
|---|---|---|
| bucket_start | datetime | Início do bucket de 5 minutos, com fuso. |
| route, method, service | como em `route_metric` | |
| requests, errors | integer | no bucket |
| availability_pct | decimal | no bucket |
| latency_p95_ms | decimal | no bucket |

Entradas adicionais: `window_from` e `window_to` (no máximo 24 horas) e `resolution_minutes` (fixo em 5 no rascunho). O núcleo guarda só o agregado de 5 minutos das últimas 24 horas, sem a série inteira (v1 #64). Pré-requisitos da issue: acesso à API do Dynatrace dentro do Dream Bank e a decisão de compliance sobre o token.

## Vigilância em produção

- Schema: `day`, `route`, `requests` presentes; `requests` e `errors` inteiros não negativos; `errors` não maior que `requests`; `availability_pct` entre 0 e 100; `problem_id`, `title` e `status` presentes.
- Invariantes:
  - a chave não repete (duplicata é aviso);
  - nenhum `day` fora da janela pedida nem igual ao dia corrente;
  - `ended_at` não anterior a `started_at`.
- Volume (limites propostos, a calibrar):
  - dia útil sem nenhuma linha dentro da janela é suspeito;
  - o número de rotas do dia deve ficar entre 70% e 130% da mediana dos 7 dias anteriores;
  - `rejected_count` ÷ total abaixo de 5%.

## Conformidade

Nos cenários, o cabeçalho do CSV segue a ordem das colunas das tabelas de "Forma da fonte", e as linhas mostradas são só os valores. Dados fictícios.

| # | Cenário | Fonte simulada | Saída esperada |
|---|---|---|---|
| 1 | Métrica completa | `metricas_2026-11-23.csv`: `2026-11-22,/open-banking/accounts/v2/accounts,GET,dream-accounts-api,10000,12,99.88,180` | 1 `route_metric`: `day=2026-11-22`, `method=GET`, `requests=10000`, `errors=12`, `availability_pct=99.88`, `availability_derived=false`, `latency_p95_ms=180` |
| 2 | Disponibilidade derivada | Mesma linha sem `disponibilidade`: 10000 requisições, 50 erros | `availability_pct=99.5`, `availability_derived=true` |
| 3 | Sem erros, sem disponibilidade | Linha só com `dia,rota,requisicoes` (`10000`) | `errors` e `availability_pct` vazios, `availability_derived=false` |
| 4 | Sem tráfego | `requisicoes=0`, `erros=0`, sem disponibilidade | `availability_pct` vazio; o registro é devolvido (a rota existe, sem tráfego) |
| 5 | Formato brasileiro | Separador `;`, `dia=22/11/2026`, `disponibilidade=99,5%`, `latencia_p95_ms=1.234,5` | `day=2026-11-22`, `availability_pct=99.5`, `latency_p95_ms=1234.5` |
| 6 | Janela de dias | Linhas dos dias 20, 21 e 22; `date_from=2026-11-21`, `date_to=2026-11-22` | 2 registros (dias 21 e 22) |
| 7 | Dia corrente nunca entra | `date_to` igual ao dia de hoje em Brasília | Erro `invalid_window`, sem registros |
| 8 | Chave repetida | Duas linhas com o mesmo (`day`, `route`, `method`) e `requisicoes` 100 e 120 | 1 registro com `requests=120`; aviso em `rejected_samples` |
| 9 | Problema aberto | `problemas_2026-11-23.csv`: `P-1001,Falha em contas,OPEN,PERFORMANCE,23/11/2026 08:00,,/open-banking/accounts/v2/accounts,dream-accounts-api` | 1 `problem`: `status=OPEN`, `started_at=2026-11-23T08:00:00-03:00`, `ended_at` vazio |
| 10 | Problema fechado | Linha com `status=CLOSED`, `inicio` 08:00 e `fim` 09:30 do mesmo dia | `ended_at=...T09:30:00-03:00`; `status` devolvido como veio |
| 11 | Linha inválida | Linha de métrica com `requisicoes=abc` | Linha rejeitada: `rejected_count=1`, motivo `linha 2, requests: número inválido`; as outras entram |
| 12 | Coluna obrigatória ausente | `metricas_*.csv` sem a coluna `requisicoes` | Erro `source_schema_mismatch`, sem registros |

## Para validar

1. **Granularidade: só o diário, ou também o intraday (v1 #64)?** Esta é a pendência da spec (seção "Para validar", último item).
   - Opção A: só o diário agora. O intraday vira contrato novo quando a #64 sair.
   - Opção B: as duas granularidades neste contrato, como operações distintas (`collect_daily_metrics` ativa, `collect_intraday_metrics` planejada), com o rascunho acima.
   - Opção C: contrato separado (`F12b`) para o intraday.
   - Recomendação: B. A fonte, a credencial, a chave de rota e a ligação com o componente são as mesmas, então um contrato só evita divergência. A operação intraday fica planejada e fora da conformidade até a #64 ter os dois pré-requisitos (acesso à API e decisão de compliance sobre o token). A diária é a única que exige implementação agora.
2. **Forma real da fonte.** Os seletores, a separação por rota e método, e como um problema vira `route` e `service` foram inferidos. O v1 só leu CSV. Recomendação: antes de implementar, uma amostra da resposta real (sem dados de cliente) para virar cenário de homologação.
3. **Disponibilidade derivada.** O v1 conta erro ausente como 0; este contrato deixa a disponibilidade vazia. Recomendação: manter o contrato, porque erro ausente não é erro zero e a diferença muda o aviso de "abaixo da meta".
4. **Fuso do dia.** Se o Dynatrace da companhia entrega agregação diária em UTC, o "dia" de Brasília precisa de janela deslocada ou de agregação por hora somada. Recomendação: a implementação agrega em Brasília e a conformidade inclui um cenário com a fonte em UTC quando a fonte real for conhecida.
5. **Retrato versus janela dos problemas.** O v1 recebe um arquivo completo, e "o que fechou" é o que sumiu. A garantia de `collect_problems` ("todo problema aberto em `window_to`") reproduz isso na API, mas precisa de confirmação de que a API a sustenta. Recomendação: manter a garantia; se a API não a sustentar, o núcleo passa a ler `status` fechado em vez de ausência.
6. **Credencial e escopo do token.** Nome e escopo do token a definir com a companhia (a mesma pendência de compliance da #64).

## Origem

- `sentinela-opf-v1/sentinela/interno/fontes.py`: `MetricaRota` e `ProblemaDynatrace` (campos), `ParametrosDynatrace` (item 2.1, meta de 99,5%, status abertos), `ColetorDynatrace.gravar` (disponibilidade derivada, chave `dia`+`rota`+`metodo`, rota normalizada, último dia), `retratos` (problema aberto vira incidente).
- `sentinela-opf-v1/sentinela/interno/base.py`: leitura do CSV, datas e números.
- `sentinela-opf-v1/docs/arquitetura.md`, seção "Fontes internas", item "Dynatrace".
- `sentinela-opf-v1` issues #20 (contrato do Dynatrace) e #64 (coleta intraday por API, buckets de 5 minutos, últimas 24 horas).
- `sentinela-opf/docs/spec.md`: D3, D11 e o item de granularidade em "Para validar".
- A forma real (API v2 do Dynatrace) é inferência deste contrato, a partir da documentação pública da API; não há fonte nos repositórios.
