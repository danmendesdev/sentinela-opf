# Contrato interno: gateway da plataforma ↔ API do produto (Open Finance)

Versão 0.1, proposta. Os pontos marcados com **[validar]** precisam ser confirmados com o fornecedor e com o time que vai operar o gateway.

## Caminho da requisição
1. **Fornecedor de segurança (externo):** faz mTLS e FAPI, autentica a instituição e autoriza o consentimento. Só passam requisições autenticadas e autorizadas. O consentimento já nasce amarrado à conta de quem logou. Para dentro seguem só o `x-fapi-interaction-id` e o código do cliente; token, IP e data não chegam.
2. **API gateways de infraestrutura (APIM):** só repassam.
3. **Gateway da plataforma:** é da plataforma Open Finance. Monta o envelope, os links e o meta, põe os cabeçalhos do ecossistema, valida a paginação pela regra do Open, mede latência e disponibilidade, guarda as interações e valida o contrato de forma assíncrona.
4. **API do produto:** é do time de produto. Devolve só o conteúdo de `data`, pagina e responde os erros de negócio.

## Divisão de responsabilidades
| Assunto | Gateway | Produto |
|---|---|---|
| `data` (modelos do YAML, formatação de datas, valores e enums) | — | ✔ |
| Envelope: `links` e `meta` (`totalRecords`, `totalPages`, `requestDateTime` em UTC) | ✔ | — |
| URL pública por marca, nos links | ✔ | — |
| `x-v` (versão da API, por tabela de configuração de rota) | ✔ | — |
| `x-fapi-interaction-id`: devolve o recebido, ou gera um UUID se não vier | ✔ | recebe e usa no log, como recomendação |
| Validação de `page` e `page-size` pela regra do Open (máximo 1000; inválido é recusado sem chamar o produto) | ✔ | — |
| Paginação da consulta e limite operacional próprio menor que 1000 (opcional; sem configuração, vale 1000) | — | ✔ |
| Erros de negócio, com os códigos do YAML do endpoint | só acrescenta o `meta` | ✔ |
| Erros do próprio gateway (página inválida, produto fora do ar, timeout) | ✔ | — |
| Latência e disponibilidade por rota | ✔ | — |
| Guarda do interaction id e das respostas (ClickHouse, para auditoria; prazos configuráveis: por padrão, 15 dias para campos sensíveis e 5 anos para o resto) | ✔ | não é obrigado a persistir |
| Validação assíncrona de contrato (estilo MQD) | ✔ | — |

## Requisição gateway → produto
- O mesmo método, o caminho do recurso e a query string do Open (ex.: `GET /open-banking/accounts/v2/accounts/{accountId}/transactions?page=2&page-size=100&fromBookingDate=...`). O gateway já validou `page` e `page-size`. Se a requisição original não trouxe esses parâmetros, o gateway manda os valores padrão: `page=1` e `page-size=25`. **[validar]** Confirmar o padrão de cada endpoint no YAML.
- Cabeçalhos internos:
  - `x-fapi-interaction-id`: sempre presente.
  - `customerCode`: o código do cliente, que o fornecedor de segurança manda depois de autorizar o consentimento. O gateway repassa ao produto. O nome do cabeçalho é `customerCode` (decidido em 18/12).
  - O produto lê só estes três cabeçalhos: `x-fapi-interaction-id`, `customerCode` e `x-brand`. Não há cabeçalho de consentimento.
  - `x-brand`: slug da marca. É informativo para o produto; quem usa é o gateway, para montar a URL. **[validar]** Hoje a marca chega como slug e a URL é resolvida em configuração.

## Resposta de sucesso produto → gateway
- Status `200`.
- Corpo: **exatamente o valor de `data`** do YAML (objeto ou lista), sem envelope.
- Nos endpoints paginados, cabeçalhos internos em um de dois formatos, conforme o que o YAML pede no `meta` da rota:
  - **Rota com totais** (ex.: `GET /accounts`), três cabeçalhos inteiros:
    - `x-pagination-page-size`: o page-size **efetivamente usado**. Pode ser menor que o pedido, se o produto tiver limite operacional.
    - `x-pagination-total-records`
    - `x-pagination-total-pages`
  - **Rota sem totais** (`transactions` e `transactions-current`: no YAML o `meta` tem só `requestDateTime` e os links não têm `last`), dois cabeçalhos:
    - `x-pagination-page-size`: inteiro, o page-size efetivamente usado.
    - `x-pagination-has-next`: `true` ou `false`. Diz se existe página seguinte.
    - Nenhum `x-pagination-total-*`. A fonte do produto não precisa contar: pode buscar page-size + 1 itens para saber se há próxima.
- O gateway monta `links` e `meta` com esses valores e devolve o resto como recebeu. Nas rotas sem totais, o `meta` sai só com `requestDateTime` e o link `next` só existe quando `has-next` é `true`.
- Endpoint paginado sem os cabeçalhos do seu formato:
  - **Antes de produção, é bloqueio.** O teste de contrato do template reprova rota de transações sem `page-size` ou sem `has-next`, e as demais rotas de lista sem os três cabeçalhos.
  - **Em produção, o gateway é tolerante:** trata a resposta como página única e registra a violação, em vez de devolver um erro que pareceria ser do gateway.

## Resposta de erro de negócio produto → gateway
- Status HTTP do erro (ex.: `404`, `422`).
- Corpo: `{ "errors": [ { "code": "...", "title": "...", "detail": "..." } ] }`, com os códigos que o YAML define para aquele endpoint, **sem `meta`**.
- O gateway acrescenta `meta` (`requestDateTime`) e os cabeçalhos do ecossistema, e repassa.

## Decisões tiradas do motor de conformidade (plano `accounts_test-plan_v2-5-1`, decididas com o dono)
| Caso | Quem responde | Como |
|---|---|---|
| `page-size` acima de 1000 | **Gateway** | Responde **422**, sem chamar o produto, conforme o motor espera |
| Recurso não ofertado (ex.: `reserved-balances` quando a instituição não distribui aquele produto) | **Produto** | Só o produto sabe o que oferece. Ele responde **404** de negócio, e o gateway repassa com o `meta` |
| Período inválido em `transactions-current` (fora da janela de 7 dias) | **Os dois** | O gateway barra cedo, com **422**, por ser regra padrão do Open. O produto valida de novo, com **422**, como programação defensiva |

## Erros do gateway
- `page-size` acima de 1000: `422` (ver as decisões acima). Outros parâmetros de página inválidos (`page` < 1, `page-size` < 1, não numérico): status conforme o motor. Se o motor não testar, `400`. Sempre no formato `errors[]` + `meta`, sem chamar o produto. **[validar]** Os códigos exatos no padrão de erros do Open.
- Produto indisponível ou com erro inesperado (5xx, conexão recusada): `500`. Timeout do produto: `504`. **[validar]** Status e código exatos no padrão do Open.
- Corpo do produto fora do contrato (não é JSON válido): `500`. Endpoint paginado sem os cabeçalhos `x-pagination-*`: página única e violação registrada (ver acima). `x-pagination-has-next` ausente ou inválido numa rota de transações: resposta sem `next` e violação registrada.

## Versão (`x-v`)
- Tabela de configuração no gateway: família + rota → versão da spec (ex.: `accounts` → `2.4.2`). O produto não precisa saber. **[validar]** As versões reais em produção.

## Guarda das interações
- Para cada chamada, o gateway registra: interaction id, data e hora, marca, família, rota, método, status, latência do produto, latência total, page e page-size pedidos e efetivos, e o corpo da resposta.
- No ClickHouse, os campos sensíveis do corpo vão em colunas próprias, com prazo próprio. Os dois prazos são configuráveis; os padrões são 15 dias para os campos sensíveis e 5 anos para o resto. A guarda é do gateway: o produto não guarda. **[validar]** Com segurança e jurídico, quais campos são sensíveis e por quanto tempo.


## Decisão de 18/12

- O produto e o gateway não recebem consentimento: sem `x-consent-account-ids` e sem 404 de conta fora do consentimento. Isso é da camada de segurança.
- Guarda para auditoria, do gateway, com prazos configuráveis: padrão de 15 dias para campos sensíveis e 5 anos para o resto.
- Código do cliente: para dentro só seguem o `x-fapi-interaction-id` e o código do cliente (cabeçalho `customerCode`). O gateway repassa ao produto.
- Transações sem totais: `x-pagination-page-size` e `x-pagination-has-next`, sem `x-pagination-total-*`. As demais rotas paginadas seguem com os três cabeçalhos.
- Códigos de erro: 404 com `NAO_ENCONTRADO`; 422 com `PARAMETRO_INVALIDO`. Os `422` que o próprio gateway gera (page-size acima de 1000 e período fora da janela em `transactions-current`) usam o mesmo `PARAMETRO_INVALIDO`, e o `404` genérico do gateway (caminho fora de qualquer rota) usa `NAO_ENCONTRADO`.
- Cabeçalhos `x-pagination-*` ausentes: bloqueio antes de produção (teste de contrato do template); em produção o gateway é tolerante (página única e violação registrada).

## Pontos em aberto levantados pelo template do produto

- **`brandName` e `companyCnpj`:** o `data` de `GET /accounts` exige os dois, mas o gateway manda só o slug em `x-brand`. O template resolve por configuração (`OpenFinance:Brands`). Falta decidir quem é o dono desses dois campos.
- **Página além do fim:** o template responde `200` com lista vazia (e os totais reais, ou `has-next: false`). O motor não testa esse caso.
- **Códigos de erro:** o YAML define o formato de `errors[]`, não uma lista fechada de códigos. Decidido: 404 usa `NAO_ENCONTRADO` e o 422 de período usa `PARAMETRO_INVALIDO`. Os códigos do 500 e do 529 seguem a confirmar.
