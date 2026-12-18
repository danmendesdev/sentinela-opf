# Gateway da Plataforma Open Finance

Primeira versão do gateway da **Plataforma Open Finance** do Dream Bank (instituição fictícia, com as marcas de exemplo `dream-bank` e `dream-invest`), em .NET 10.

O gateway fica entre o fornecedor externo de segurança e as APIs dos times de produto. Ele recebe requisições já autenticadas e autorizadas, chama a API do produto certa e devolve ao ecossistema a resposta no padrão do Open Finance Brasil.

A regra principal é o contrato interno em [`docs/CONTRATO-GATEWAY.md`](docs/CONTRATO-GATEWAY.md). O template da API do produto segue o mesmo contrato.

## O que é e o que não é

| Camada | Dono | Faz |
|---|---|---|
| Fornecedor externo | Fornecedor | mTLS, FAPI, validação de consentimento. Só passa requisição autenticada e autorizada, com o interaction id e o código do cliente. |
| **Gateway (este repositório)** | Plataforma Open Finance | Roteia, valida paginação e período, monta o envelope (`links` e `meta`), põe `x-v` e `x-fapi-interaction-id`, traduz erros, mede, guarda as interações e valida o contrato de forma assíncrona. |
| API do produto | Time de produto | Devolve só o conteúdo de `data`, pagina e responde os erros de negócio. |

O gateway **não** faz segurança (token, consentimento, permissões), **não** recebe nem repassa consentimento, **não** monta nem altera o `data` e **não** decide o que o produto oferta.

## Caminho da requisição

```
ecossistema ──> fornecedor (mTLS, FAPI, consentimento) ──> GATEWAY ──> API do produto
                                 │ só chegam: x-fapi-interaction-id, código do cliente, marca

No gateway (GatewayEndpoint.HandleAsync):
 1. x-fapi-interaction-id   devolve o recebido ou gera um UUID
 2. tabela de rotas         método + caminho → família, versão (x-v), produto, timeout
                            └ nenhuma rota: 404 genérico do gateway
 3. marca                   cabeçalho x-brand → URL pública    └ ausente/desconhecida: 500
    código do cliente       cabeçalho customerCode             └ ausente: 500 (falha de infraestrutura)
 4. paginação (rota paginada) page e page-size pela regra do Open
                            └ malformado ou < 1: 400 │ page-size > 1000: 422   (sem chamar o produto)
 5. período (transactions-current) fromBookingDate/toBookingDate anteriores a D-6
                            └ 422                                               (sem chamar o produto)
 6. produto (YARP)          mesmo método e caminho, query com page e page-size, e só três cabeçalhos:
                            x-fapi-interaction-id, customerCode e x-brand
                            └ timeout: 504 │ conexão recusada ou 5xx: 500
 7. tradução                200 → envelope (data + links + meta)
                            4xx → errors[] do produto + meta
                            lista sem x-pagination-* → 200 como página única + violação registrada
                            corpo fora do contrato → 500 + violação registrada
 8. resposta                x-v, x-fapi-interaction-id, Content-Type
 9. métricas                latência e desfecho por rota e produto
10. fila em memória ──> processador em segundo plano ──> guarda (ClickHouse)
                                                     └─> validação de contrato por amostra (YAML)
```

Os passos 1 a 9 estão no caminho da resposta. O passo 10 só enfileira: a guarda e a validação rodam depois, em outra tarefa, e uma falha nelas nunca chega ao cliente.

**O que falta nunca passa em silêncio.** Marca desconhecida, código do cliente ausente ou corpo que não é JSON viram 500 registrado (log, métrica e guarda), nunca uma URL padrão.

**Dois formatos de paginação.** Rota com totais (`IncludeTotals: true`): `x-pagination-page-size`, `x-pagination-total-records` e `x-pagination-total-pages`. Rota sem totais (transações): `x-pagination-page-size` e `x-pagination-has-next`.

**Lista sem os cabeçalhos `x-pagination-*` não vira 500.** Um 500 pareceria falha do gateway. A lista sai como página única: page-size efetivo e `totalRecords` iguais ao número de itens devolvidos, `totalPages` igual a 1. A violação fica registrada contra o produto e a rota: log estruturado (`Product`, `Route`, `Reason`), métrica `gateway.contract.violations` e o campo `ContractViolation` na guarda. Vale também para cabeçalho não numérico ou page-size maior que o pedido. Lista vazia mantém o page-size pedido no `self`. Nas rotas de transações, `has-next` ausente ou diferente de `true`/`false` nunca vira `next`: a resposta sai sem ele e a violação é registrada.

## Como rodar

```bash
dotnet build
dotnet test
dotnet run --project src/OpenFinance.Gateway        # usa appsettings.json
```

Exemplo de chamada (os cabeçalhos internos vêm do fornecedor):

```bash
curl -i http://localhost:5000/open-banking/accounts/v2/accounts?page-size=50 \
  -H 'x-brand: dream-bank' -H 'customerCode: cliente-123' \
  -H 'x-fapi-interaction-id: 5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11'
```

## Configuração (`appsettings.json`, seção `Gateway`)

### Marcas

```json
"BrandHeaderName": "x-brand",
"CustomerIdHeaderName": "customerCode",
"Brands": {
  "dream-bank":   { "PublicBaseUrl": "https://api.dreambank.example" },
  "dream-invest": { "PublicBaseUrl": "https://api.dreaminvest.example" }
}
```

O slug chega no cabeçalho `x-brand` **[validar]** e a URL pública base é usada nos `links`. O gateway manda o slug ao produto em `x-brand`.

`CustomerIdHeaderName` é o cabeçalho em que o fornecedor manda o código do cliente. O nome real é `customerCode`, que é o padrão. O produto sempre o recebe como `customerCode`.

### Rotas e versões

Cada item de `Routes`:

| Campo | Para quê |
|---|---|
| `Family` | Família da API (`accounts`). Aparece nas métricas e escolhe o YAML da validação. |
| `Version` | Valor de `x-v` daquela rota **[validar]**. |
| `Method` | Método HTTP. Padrão: `GET`. |
| `PathPattern` | Caminho público completo, com `{parametros}`. Terminado em `{**resto}`, é a **rota de repasse** da família. |
| `Paginated` | Valida `page` e `page-size` e lê os cabeçalhos `x-pagination-*` do produto. |
| `IncludeTotals` | Se o YAML pede `totalRecords` e `totalPages` no `meta` e o link `last`. Padrão: `true`. Em accounts, só as rotas de transações usam `false`: nelas o produto manda `x-pagination-page-size` e `x-pagination-has-next` em vez dos totais. |
| `BookingDateMaxPastDays` | Janela de `fromBookingDate`/`toBookingDate` no passado. `6` em `transactions-current`. Sem valor, não valida. |
| `ProductBaseAddress` | Endereço base da API do produto. |
| `Timeout` | Tempo máximo de espera pelo produto (`hh:mm:ss`). Depois dele, 504. |

A primeira rota que casa, na ordem da lista, vence. Por isso a rota de repasse fica por último na família.

**Rota de repasse (`{**resto}`).** Recurso de uma família configurada que não tem rota própria (ex.: `reserved-balances`) vai para o produto, que é quem sabe o que oferta. O gateway repassa o erro de negócio dele (o 404) com o `meta`. Se o produto responder 200 por essa rota, o gateway responde 500 e registra: sem rota própria ele não sabe se o recurso é paginado nem qual `meta` o YAML pede. A correção é acrescentar a rota.

Caminho que não casa com nenhuma rota recebe o 404 genérico do gateway, sem chamar ninguém.

A configuração é validada na subida. Rota sem família, sem versão ou com endereço inválido impede o gateway de subir.

## Como acrescentar um produto ou uma família

**Recurso novo em família que já existe** (ex.: `reserved-balances` em accounts):
1. Acrescente a rota em `Routes`, antes da rota de repasse, com `Paginated` e `IncludeTotals` conforme o YAML.
2. Acrescente o caso nos testes de contrato (`tests/.../Contract/AccountsContractTests.cs`).

**Família nova** (ex.: `credit-cards-accounts`):
1. Copie o YAML oficial para `contracts/` (de https://github.com/OpenBanking-Brasil/openapi).
2. Acrescente as rotas da família em `Routes`, com o `ProductBaseAddress` do produto dono, e a rota de repasse no fim.
3. Aponte o YAML em `ContractValidation:Specs` (`"credit-cards-accounts": "contracts/credit-cards-accounts.yaml"`).
4. Liste os campos sensíveis em `Storage:SensitiveFields` **[validar com segurança e jurídico]**.
5. Crie os testes de contrato da família, no modelo dos de accounts.

Nenhum código do gateway muda nos dois casos, a menos que a família tenha uma regra de envelope que as opções de rota não cobrem.

**Versão nova de uma família:** mude `Version` nas rotas e troque o YAML. Duas versões no ar ao mesmo tempo são duas listas de rotas, com caminhos diferentes (`/v2/`, `/v3/`).

## Guarda das interações

Para cada chamada o gateway guarda: interaction id, data e hora, marca, família, rota (o padrão, não o caminho real), método, status, desfecho, latência do produto, latência total, page e page-size pedidos e efetivos, o corpo da resposta, o motivo técnico dos erros do gateway e a violação de contrato do produto, quando houve.

- `IInteractionStore` é a interface. A escrita é assíncrona e fora do caminho da resposta: o endpoint só põe o registro numa fila em memória (`Channel` com limite) e o `InteractionProcessor` grava depois.
- Fila cheia descarta a interação nova, conta em `gateway.interactions.dropped` e registra no log. Não bloqueia a resposta.
- Falha da guarda conta em `gateway.interactions.store_failures` e registra no log. Não chega ao cliente.
- `Storage:Provider`: `None` (padrão; só avisa no log), `Memory` (testes e desenvolvimento) ou `ClickHouse`.

**Campos sensíveis.** O processador gera uma segunda cópia do corpo com o valor dos campos de `Storage:SensitiveFields` trocado por `"***"`. O corpo completo vai numa coluna com TTL de 15 dias; a cópia mascarada e o resto da linha ficam na guarda para auditoria por 5 anos (1825 dias). Os dois prazos são configuráveis (`Storage:ClickHouse:SensitiveRetentionDays` e `AuditRetentionDays`). Família sem lista não tem cópia do corpo na guarda de auditoria. **[validar com segurança e jurídico]**

### ClickHouse

- Vem desligado. Para ligar: `Storage:Provider=ClickHouse` e `Storage:ClickHouse:ConnectionString`.
- Tabelas em [`docs/clickhouse.sql`](docs/clickhouse.sql), que é a saída do gerador (`ClickHouseSchema`) com os padrões: 15 dias e 1825 dias. Um teste garante que o arquivo e o gerador não divergem.
- Para gerar o DDL com os nomes de tabela e os prazos do ambiente: `dotnet run --project src/OpenFinance.Gateway -- --print-clickhouse-ddl`.
- O gateway não executa DDL. Mudar o prazo na configuração não altera uma tabela que já existe: é preciso rodar o `ALTER TABLE ... MODIFY TTL` indicado no arquivo.
- Cliente: `ClickHouse.Driver` (o cliente oficial), em `ClickHouseInteractionStore`.
- **Não foi testado contra um servidor.** Este ambiente não tem ClickHouse nem acesso para baixá-lo. A classe compila contra o cliente real, fica isolada atrás da interface e está fora da cobertura e da mutação. O DDL também não foi executado. Os dois precisam de uma rodada em homologação antes de ligar.
- O gateway grava uma linha por requisição. Ligue `async_insert` no usuário do gateway (comando no fim do DDL).

## Validação assíncrona de contrato (estilo MQD)

- O `InteractionProcessor` valida uma amostra das respostas (`ContractValidation:SampleRate`, de 0 a 1) contra o YAML oficial da família.
- Valida o **envelope completo**: `data`, `links` e `meta`, e também os corpos de erro.
- Nas respostas 200 a validação é estrita: campo a mais ou com nome errado é divergência.
- O resultado vai para o log (aviso, com os problemas), para a métrica `gateway.contract.validations` (etiqueta `result`: `valid`, `divergent` ou `skipped`) e para a guarda (`SaveContractValidationAsync`).
- Roda depois da resposta, em outra tarefa. Nunca bloqueia nem altera o que o cliente recebe.
- Bibliotecas: `YamlDotNet` lê o YAML e `JsonSchema.Net` valida.

## Métricas (OpenTelemetry)

Medidor `OpenFinance.Gateway`, exportado por OTLP (variáveis `OTEL_EXPORTER_OTLP_*`).

| Métrica | Tipo | Etiquetas |
|---|---|---|
| `gateway.request.duration` | histograma (ms) | `family`, `route`, `brand`, `status`, `outcome` |
| `gateway.product.duration` | histograma (ms) | `family`, `route`, `product`, `outcome` |
| `gateway.product.calls` | contador | `family`, `route`, `product`, `outcome` |
| `gateway.interactions.dropped` | contador | — |
| `gateway.interactions.store_failures` | contador | `operation` |
| `gateway.contract.violations` | contador | `product`, `route`, `reason` |
| `gateway.contract.validations` | contador | `family`, `route`, `result` |

Disponibilidade do produto por rota: em `gateway.product.calls`, a fração de `outcome` em `success` ou `business_error`. Os demais desfechos de produto são `product_unavailable`, `product_timeout` e `product_contract_violation`.

`gateway.contract.violations` conta o que o produto mandou fora do contrato interno, na hora da resposta. Motivos: `pagination_headers_missing`, `pagination_headers_invalid`, `body_not_json`, `error_without_errors`, `unexpected_status` e `route_missing`. É diferente de `gateway.contract.validations`, que é a validação do envelope contra o YAML, por amostra e depois da resposta.

## Erros

Todos no formato `errors[]` + `meta`. Códigos e status **[validar]** no padrão de erros do Open.

| Situação | Status | `code` | Chama o produto? |
|---|---|---|---|
| `page` ou `page-size` malformado ou menor que 1 | 400 | `PARAMETRO_PAGINACAO_INVALIDO` | não |
| `page-size` acima de 1000 | 422 | `PARAMETRO_INVALIDO` | não |
| Período anterior a D-6 em `transactions-current` | 422 | `PARAMETRO_INVALIDO` | não |
| Caminho fora de qualquer rota | 404 | `NAO_ENCONTRADO` | não |
| Marca ausente ou desconhecida | 500 | `MARCA_NAO_IDENTIFICADA` | não |
| Código do cliente ausente | 500 | `CLIENTE_NAO_IDENTIFICADO` | não |
| Produto com 5xx ou conexão recusada | 500 | `PRODUTO_INDISPONIVEL` | sim |
| Produto não respondeu a tempo | 504 | `PRODUTO_TEMPO_ESGOTADO` | sim |
| Corpo do produto fora do contrato (não é JSON, 4xx sem `errors[]`, status não previsto) | 500 | `RESPOSTA_FORA_DO_CONTRATO` | sim |
| Lista sem `x-pagination-*` ou com valor inválido | 200 (página única) | — | sim |
| Transações sem `x-pagination-has-next` ou com valor inválido | 200 (sem `next`) | — | sim |
| Falha inesperada do gateway | 500 | `ERRO_INTERNO` | — |
| Erro de negócio do produto (4xx) | o do produto | o do produto | sim |

O detalhe que vai ao cliente é genérico. O motivo técnico fica no log e na guarda (`Problem`).

## Por que YARP

O gateway usa o **YARP** (`Yarp.ReverseProxy`), pelo `IHttpForwarder`, e não o roteamento por configuração dele.

- O YARP cuida do que é difícil de acertar à mão: reaproveitamento de conexões, timeout, classificação das falhas (`ForwarderError`), cópia dos cabeçalhos de resposta sem os de conexão e propagação de rastro.
- A transformação do corpo cabe no ponto de extensão que ele oferece: um `HttpTransformer` lê a resposta do produto e devolve `false`, e quem escreve a resposta é o gateway. É o caminho documentado do YARP para trocar o corpo.
- A tabela de rotas é do gateway porque cada rota carrega dados do Open (`x-v`, paginada, totais, janela de datas) que a configuração de rotas do YARP não tem.

O custo: o corpo do produto é lido inteiro em memória, sem streaming. O envelope exige isso.

## Pacotes NuGet

| Pacote | Versão | Uso |
|---|---|---|
| `Yarp.ReverseProxy` | 2.3.0 | Encaminhamento até a API do produto |
| `OpenTelemetry.Extensions.Hosting` | 1.22.0 | Métricas e rastros |
| `OpenTelemetry.Exporter.OpenTelemetryProtocol` | 1.22.0 | Exportador OTLP |
| `OpenTelemetry.Instrumentation.AspNetCore` | 1.22.0 | Instrumentação das requisições recebidas |
| `OpenTelemetry.Instrumentation.Http` | 1.22.0 | Instrumentação das chamadas ao produto |
| `JsonSchema.Net` | 9.7.3 | Validação de JSON Schema (validação assíncrona) |
| `YamlDotNet` | 18.1.1 | Leitura do YAML oficial |
| `ClickHouse.Driver` | 1.7.0 | Guarda no ClickHouse |
| `xunit` / `xunit.runner.visualstudio` | 2.9.3 / 3.1.5 | Testes |
| `Microsoft.NET.Test.Sdk` | 18.13.0 | Testes |
| `Microsoft.AspNetCore.Mvc.Testing` | 10.0.16 | Gateway e produto falso em memória |
| `Microsoft.Extensions.Diagnostics.Testing` | 10.11.1 | Coleta de métricas e logs nos testes |
| `Microsoft.Extensions.TimeProvider.Testing` | 10.11.1 | Relógio fixo nos testes |
| `coverlet.collector` | 6.0.4 | Cobertura |
| `dotnet-stryker` (ferramenta local) | 5.2.0 | Mutação |

## Testes e qualidade

Um projeto de testes, `tests/OpenFinance.Gateway.Tests`:

- `Unit/`: links (primeira, do meio, última, única, page-size efetivo), meta, validação de paginação e de período, marca, tabela de `x-v`, interaction id, tradução de erros, mascaramento, fila, processador e validador.
- `Integration/`: o gateway inteiro em memória com um **produto falso** (`Support/FakeProduct.cs`, um servidor de teste que responde no formato do contrato).
- `Contract/`: as respostas do gateway para accounts validadas contra `contracts/accounts.yaml`.

```bash
dotnet test --settings coverlet.runsettings --collect:"XPlat Code Coverage"
dotnet tool restore && (cd src/OpenFinance.Gateway && dotnet stryker -f ../../stryker-config.json -O ../../StrykerOutput)
```

### Resultados reais (máquina de 2 núcleos, 18/12/2026)

| Medida | Resultado | Exigência |
|---|---|---|
| `dotnet build` | 0 avisos, 0 erros (avisos tratados como erro) | — |
| `dotnet test` | **329 testes, 329 aprovados**, cerca de 7 s | — |
| Cobertura de linhas (coverlet) | **98,3%** (810 de 824) | ≥ 80% |
| Cobertura de ramos (coverlet) | **93,2%** (330 de 354) | — |
| Mutação (Stryker.NET 5.2.0) | **88,77%** (503 mortos, 3 por tempo, 54 sobreviventes, 10 sem cobertura) | ≥ 80% |

- A rodada do Stryker é do código final e levou **31 min 23 s**, acima dos cerca de 15 minutos previstos. A máquina tem 2 núcleos e havia outro build e outro Stryker rodando ao mesmo tempo.
- Fora da cobertura e da mutação: `Storage/ClickHouseInteractionStore.cs` (precisa de um servidor ClickHouse). Fora da mutação: `Program.cs` (só registro de serviços) e as chamadas de log.
- Onde estão os sobreviventes: `ContractValidation/OpenApiSpec.cs` (27, quase todos na conversão do YAML), `Product/ProductClient.cs` (13, configuração do cliente HTTP real e falha de leitura do corpo), `Observability/GatewayMetrics.cs` (9, textos de unidade e descrição das métricas) e valores padrão de configuração.
- O relatório fica em `StrykerOutput/reports/mutation-report.html` depois de rodar.

## Como encaixar no template base da instituição

Este repositório entrega só o código. Dockerfile, k8s e esteira vêm do template .NET 10 base.

1. Crie o serviço a partir do template base.
2. Copie `src/OpenFinance.Gateway` (troque o projeto web do template por ele, ou copie as pastas e o `Program.cs` para dentro do projeto do template) e `tests/OpenFinance.Gateway.Tests`.
3. Copie `contracts/`. O `.csproj` já leva os YAMLs para a saída do build; confirme que a imagem do template os inclui.
4. Leve `stryker-config.json`, `coverlet.runsettings` e `.config/dotnet-tools.json` para a raiz, para a esteira medir cobertura e mutação.
5. Configure por ambiente: `Gateway:Brands`, `Gateway:Routes:*:ProductBaseAddress`, `Gateway:Storage` e as variáveis `OTEL_EXPORTER_OTLP_*`.
6. `GET /health` serve para as sondas do k8s.

## Divergências entre o contrato, o YAML e o motor

Pontos em que o contrato interno estava incompleto ou diferente do YAML oficial (accounts 2.4.2) ou do motor de conformidade. Nada foi mudado em silêncio: cada decisão está aqui e no código.

1. **Transações não têm totais.** No YAML, as respostas de `transactions` e `transactions-current` têm `meta` só com `requestDateTime` e `links` sem `last`. Decisão do dono: nessas rotas (`IncludeTotals: false`) o produto manda `x-pagination-page-size` e `x-pagination-has-next` (`true` ou `false`), sem contar registros. O gateway monta `next` só com `has-next=true`. Sem `has-next` válido, a resposta sai sem `next` e a violação é registrada. As demais rotas paginadas seguem com os três cabeçalhos e os totais.
2. **`meta` de erro com totais.** O contrato diz que o gateway acrescenta `meta` (`requestDateTime`) aos erros. No YAML, os erros das rotas que não são de transações usam o schema `Meta`, que exige `totalRecords` e `totalPages`. Decisão: nessas rotas o `meta` de erro leva `totalRecords: 1` e `totalPages: 1`, como no exemplo oficial. **[validar]**
3. **`meta` de recurso único.** O YAML exige totais também em `balances`, `overdraft-limits` e na identificação da conta. Decisão: 1 e 1.
4. **Interaction id inválido.** O contrato diz "devolve o recebido, ou gera um UUID se não vier". O YAML diz que, sem o cabeçalho ou com valor inválido, a transmissora gera um e responde 400. Decisão: seguir o contrato (o valor recebido é devolvido como veio, mesmo sem ser UUID), supondo que o fornecedor faz essa regra do FAPI. **[validar]**
5. **Marca ausente ou desconhecida.** O contrato não diz o que fazer. Decisão: 500 sem chamar o produto, porque não há URL para os links.
6. **Erro 4xx do produto sem `errors[]`, status 2xx diferente de 200 e 3xx.** O contrato não cobre. Decisão: fora do contrato, 500.
7. **`x-pagination-page-size` maior que o pedido.** O contrato só fala em "pode ser menor". Decisão: conta como cabeçalho inválido, com o mesmo tratamento de página única e violação registrada.
8. **Cabeçalhos repassados.** Decisão do dono: o produto recebe só `x-fapi-interaction-id`, `customerCode` e `x-brand`. Nenhum outro cabeçalho da requisição é repassado (nem `Authorization`, que nem chega ao gateway). Os cabeçalhos de **resposta** do produto seguem para o cliente, menos os `x-pagination-*`. **[validar]** se algum cabeçalho de resposta do produto deveria ser barrado.
9. **Versão do YAML.** O YAML em `contracts/` é o 2.4.2, e o plano vigente do motor é o `accounts_test-plan_v2-5-1`, que espera `x-v` 2.5.1 e tem `reserved-balances`. **[validar]** qual versão vai para produção.
10. **Lista sem cabeçalhos de paginação.** O contrato original dizia 500. Decisão do dono, já no contrato: em produção o gateway é tolerante (200 como página única, com violação registrada); antes de produção, o teste de contrato do template do produto reprova a rota.
11. **Página única em página maior que 1.** Se o cliente pediu `page=2` e o produto não mandou os cabeçalhos, o `meta` diz `totalPages: 1` e os links trazem `first` e `prev`. O gateway não tem como saber o total real.
12. **Janela de `transactions-current`.** O YAML 2.4.2 fala em "período máximo de 7 dias (D-6)"; o motor 2.5.1 consulta D+50 a D+150 e espera 200. Decisão: o gateway barra só data **anterior a D-6**. Data futura, data malformada e intervalo invertido seguem para o produto.

## Conferência com o template do produto

`docs/CONTRATO-GATEWAY.md` é cópia do contrato que o template do produto usa. Escolhas do template conferidas contra o gateway:

| Escolha do template | Gateway | Situação |
|---|---|---|
| `brandName` e `companyCnpj` vêm de `OpenFinance:Brands`, por slug | Manda o slug em `x-brand`, em minúsculas | Compatível. Os slugs precisam ser os mesmos nas duas configurações: slug que o produto não conhece vira 500 do produto e `PRODUTO_INDISPONIVEL` no gateway. |
| Código do cliente ausente é erro | Recusa antes, com `CLIENTE_NAO_IDENTIFICADO`, sem chamar o produto | Compatível. O cabeçalho é `customerCode` nos dois lados. |
| Página além do fim: 200, lista vazia, totais reais | Monta `meta` com os totais reais e os links `first` e `prev` | Compatível. O `prev` é `page - 1`, que também pode estar além do fim. |
| Limite operacional entre 25 e 1000 | Aceita page-size efetivo de 1 até o pedido | Compatível: o limite é um teto, e o efetivo nunca passa do pedido. |

## Pontos [validar]

- Nome e origem do cabeçalho da marca (`x-brand`).
- Se o caminho público é igual ao caminho interno (os links usam `PublicBaseUrl` + o caminho recebido).
- As versões de `x-v` em produção.
- Os códigos e os status dos erros do gateway no padrão de erros do Open.
- Os padrões `page=1` e `page-size=25` de cada endpoint.
- O timeout de cada rota (padrão de 5 segundos) frente ao SLA do Open.
- "Hoje" na janela de datas é a data de Brasília (UTC-3).
- Campos sensíveis, os prazos (15 dias e 5 anos, configuráveis) e quem lê o corpo completo **[validar com segurança e jurídico]**.
- A taxa da amostra da validação assíncrona (padrão de 10%).
- Os itens 2, 4, 8 e 9 da lista de divergências.

## Limites desta versão

- Só há configuração e YAML de **accounts**.
- Só `GET` foi exercitado. O corpo de requisição é repassado pelo YARP, mas o `Content-Type` dele não (só os três cabeçalhos internos seguem), e não há teste com `POST`. Família com `POST` precisa desse ajuste.
- Não há limite de tamanho para o corpo do produto.
- O tempo de espera é por inatividade: o produto tem `Timeout` para mandar os cabeçalhos e mais `Timeout` para mandar o corpo.
- Cliente que desiste da requisição fica registrado com status 499 e desfecho `client_aborted`. Esse caminho só tem teste de unidade.
- Método errado em caminho conhecido responde 404, não 405.
