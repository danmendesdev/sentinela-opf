# Template da API do produto (Open Finance Brasil, .NET 10)

Ponto de partida para um time de produto expor os próprios dados no Open Finance. A família de exemplo é **Contas (accounts v2)**; o template é um só e serve para qualquer família.

> **Guia visual:** abra [`docs/guia.html`](docs/guia.html) no navegador. Ele mostra o caminho completo da requisição, quem faz o quê e a massa de cada cenário.

## 1. O que é (e o que não é)

É o código da **API do produto**: a última etapa do caminho de uma requisição do Open Finance. Você copia uma vez para dentro da API criada a partir do template base da instituição e, dali em diante, o código é do seu time. Não é pacote NuGet e não tem atualização automática.

| Quem | Faz |
|---|---|
| Fornecedor de segurança | mTLS, FAPI, autenticação, autorização e consentimento |
| API gateways de infraestrutura (APIM) | só repassam |
| Gateway da Plataforma Open Finance | envelope (`links`, `meta`), URL por marca, `x-v`, `x-fapi-interaction-id`, validação de `page`/`page-size`, métricas e guarda |
| Template base da instituição | esteira, Dockerfile e deploy |
| **Este template (o seu time)** | o conteúdo de `data`, a paginação da consulta e os erros de negócio |

O contrato entre o gateway e o produto está em [`docs/CONTRATO-GATEWAY.md`](docs/CONTRATO-GATEWAY.md).

## 2. Onde você mexe e onde não mexe

| Pasta | Quem mexe | O que tem |
|---|---|---|
| `Contrato/` | **ninguém** (pronta) | rotas e DTOs conforme o YAML, formatação, erros `errors[]` sem `meta`, limite operacional de página, cabeçalhos `x-pagination-*`, leitura dos cabeçalhos internos (`customerCode`, `x-brand`, `x-fapi-interaction-id`) e 404 de recurso não ofertado |
| `Produto/` | **o seu time** | `IAccountsDataSource`, o stub `AccountsDataSource` (só TODOs), `Domain/` e `Mapping/` |
| `Massa/` | o seu time, só os cenários | mecanismo de cenários, arquivo da família, fonte fake e rotas `/_massa` (nunca em Production) |

Em até cinco passos:

1. Copie `Contrato/`, `Produto/` e `Massa/` para a sua API e as linhas `[Open Finance]` do `Program.cs` e do `.csproj` (ver seção 5).
2. Implemente os métodos de `Produto/AccountsDataSource.cs` com a consulta ao seu sistema.
3. Ajuste `Produto/Domain` e `Produto/Mapping` aos nomes do seu sistema, se precisar.
4. Em `Massa/AccountsScenarios.cs`, diga como cada cenário monta a massa no seu ambiente de teste.
5. Configure marcas, recursos ofertados e limite operacional (abaixo) e rode os testes.

Regra que vale em todo lugar: **ausência nunca vira valor bom.** Campo obrigatório que o produto não informa fica `null` no domínio e vira erro; nunca zero nem valor inventado.

Configuração (`appsettings`):

```json
"OpenFinance": {
  "Brands":     { "dream-bank": { "Name": "Dream Bank", "CompanyCnpj": "11222333000181" } },
  "Resources":  { "overdraft-limits": { "Offered": false } },
  "Pagination": { "OperationalLimits": { "transactions": 800 } }
}
```

- `Brands`: o gateway manda só o slug em `x-brand`; `brandName` e `companyCnpj` de `GET /accounts` saem daqui. Marca desconhecida é erro.
- `Resources`: recurso que a sua instituição não oferta responde 404 de negócio. Sem configuração, é ofertado. Quem decide é o produto.
- `OperationalLimits`: limite de página por rota, de 25 a 1000. Sem configuração, 1000. Pedido acima do limite é atendido com o tamanho do limite, informado em `x-pagination-page-size`.

## 3. Como rodar local, com a massa dos cenários

```bash
cd src/OpenFinance.Product.Api
dotnet run                      # Development: Massa ligada, com a chave de appsettings.Development.json

# lista os cenários do arquivo da família e o estado da massa de cada um
curl -H "x-massa-key: chave-local-de-desenvolvimento" http://localhost:5000/_massa/cenarios

# monta a massa de um cenário para um cliente de teste (devolve os accountIds criados)
curl -X POST -H "x-massa-key: chave-local-de-desenvolvimento" -H "content-type: application/json" \
     -d '{"customerId":"cliente-1"}' \
     http://localhost:5000/_massa/cenarios/accounts_api_core_test-module_v2-5-1

# chama a API como o gateway chamaria
curl -i -H "customerCode: cliente-1" \
     -H "x-brand: dream-bank" -H "x-fapi-interaction-id: 11111111-1111-4111-8111-111111111111" \
     "http://localhost:5000/open-banking/accounts/v2/accounts"
```

A porta é a que o `dotnet run` mostrar. O nome do cenário é o identificador exato do módulo no motor de conformidade. As datas da massa são relativas ao dia da rodada.

Três travas da Massa: (1) em Production nada é registrado nem mapeado; (2) toda rota exige `x-massa-key` com a chave de configuração; (3) um teste garante 404 em Production.

## 4. O que o gateway da plataforma já faz por você

Não reimplemente: **envelope** (`data` + `links` + `meta`), **URL pública por marca**, **`x-v`**, devolução do **`x-fapi-interaction-id`**, validação de **`page` e `page-size`** (acima de 1000 ele responde 422 sem chamar o produto), **métricas** de latência e disponibilidade, **guarda** das interações para auditoria e **validação assíncrona de contrato**.

O que o produto devolve ao gateway:

- Sucesso: `200` e **só o valor de `data`** (objeto ou lista). Nos endpoints paginados, cabeçalhos internos definidos no contrato com o gateway, em dois formatos:
  - **transações** (`transactions` e `transactions-current`, que no YAML não têm total): `x-pagination-page-size` (o tamanho usado de fato) e `x-pagination-has-next` (`true` ou `false`). A sua fonte não precisa contar os registros: busque um item a mais que o tamanho da página para saber se há próxima.
  - **demais listas** (ex.: `GET /accounts`): `x-pagination-page-size`, `x-pagination-total-records` e `x-pagination-total-pages`.

  É com eles que o gateway monta `links` e `meta`.
- Erro de negócio: o status do erro e `{ "errors": [ { "code", "title", "detail" } ] }`, sem `meta`. O 404 usa o código `NAO_ENCONTRADO`; o 422 de período, `PARAMETRO_INVALIDO`.
- Período inválido em transações: 422, validado também aqui por defesa, mesmo que o gateway barre antes.

O que chega do gateway: `customerCode` (o código do cliente), `x-brand` e `x-fapi-interaction-id` (para o seu log). **O produto não recebe consentimento, token, IP nem data:** a camada de segurança já autenticou a instituição e autorizou o consentimento antes. Conta que o seu sistema não conhece para aquele cliente responde 404 de negócio.

Rota de lista sem os cabeçalhos do seu formato é **bloqueio antes de produção**: o teste de contrato reprova a rota de transações sem `page-size` ou sem `has-next`, e as demais sem os três. Em produção o gateway é tolerante (trata como página única e registra a violação), mas não conte com isso.

## 5. Encaixe no template base

- `Program.cs` e `.csproj` deste repositório são **exemplos de encaixe**. Copie só as linhas marcadas com `[Open Finance]`:
  - `Program.cs`: `AddOpenFinanceAccounts(configuration)`, `AddProduto()`, `AddMassaDeDados(environment, configuration)`, `MapOpenFinanceAccounts()` e `MapMassaDeDados()`.
  - `.csproj`: o `EmbeddedResource` de `Massa/Catalogs/*.json` e o `InternalsVisibleTo` do projeto de testes.
- O tratamento de erros e o JSON da família ficam no grupo de rotas dela; não interferem no que o template base já configura.
- Para o log sair com o `x-fapi-interaction-id`, o provedor de log do template base precisa incluir escopos (`IncludeScopes`).

Pacotes NuGet exigidos:

| Projeto | Pacote | Versão | Para quê |
|---|---|---|---|
| API | nenhum além do ASP.NET Core (`Microsoft.NET.Sdk.Web`) | .NET 10 | a camada não traz dependência |
| Testes | `Microsoft.NET.Test.Sdk` | 18.13.0 | execução dos testes |
| Testes | `xunit`, `xunit.runner.visualstudio` | 2.9.3, 3.1.5 | framework de testes |
| Testes | `Microsoft.AspNetCore.Mvc.Testing` | 10.0.16 | API em memória (`WebApplicationFactory`) |
| Testes | `JsonSchema.Net` (json-everything) | 9.7.3 | validação do `data` contra o schema do YAML |
| Testes | `YamlDotNet` | 18.1.1 | leitura do YAML oficial |
| Testes | `Microsoft.Extensions.Diagnostics.Testing`, `Microsoft.Extensions.TimeProvider.Testing` | 10.11.1 | log e relógio falsos |
| Testes | `coverlet.collector` | 6.0.4 | cobertura |
| Ferramenta local | `dotnet-stryker` (`dotnet-tools.json`) | 5.2.0 | mutação |

## 6. Trocar ou acrescentar uma família

1. **Arquivo de cenários:** peça à plataforma o arquivo da família e ponha em `Massa/Catalogs/<familia>.json`. Ele é embutido sozinho. Formato: `family` e `scenarios[]`, cada um com `module`, `description`, `expected`, `category` e `needsData`.
2. **Contrato:** copie `Contrato/Accounts/` com o nome da família; troque os DTOs e as rotas pelos do YAML dela (`contracts/<familia>.yaml`) e crie as extensões `AddOpenFinance<Familia>` e `MapOpenFinance<Familia>`. Erros, paginação e cabeçalhos são comuns e não mudam.
3. **Produto:** crie a interface da fonte de dados, o stub com TODOs, o domínio e o `Mapping/`.
4. **Massa:** crie um `IScenarioFamily` (como `AccountsScenarios`) e registre-o em `MassaExtensions.AddMassaDeDados`, junto com a fonte fake da família.
5. Rode o teste de pendências: ele lista os cenários do arquivo que ainda não têm massa.

```bash
dotnet test --filter "FullyQualifiedName~PendenciesTests" --logger "console;verbosity=detailed"
```

O teste falha quando um cenário do arquivo pede massa e não está nem implementado (`registry.Implement`) nem declarado pendente com o motivo (`registry.Pending`), e quando há um nome registrado que não existe no arquivo.

**Atualizar o guia:** a lista de cenários do `docs/guia.html` é montada a partir de dois blocos de dados no fim do arquivo. Quando o arquivo da família ou as pendências mudarem, copie o conteúdo de `Massa/Catalogs/accounts.json` para o bloco `dados-cenarios` e as pendências para o bloco `dados-pendencias`. Um teste acusa quando o guia fica desatualizado.

## 7. Resultados reais

Medidos em 18/12/2026, em uma máquina de 2 núcleos, com .NET SDK 10.0.405.

| Item | Resultado |
|---|---|
| `dotnet build` | sucesso, 0 avisos, 0 erros (avisos tratados como erro na API) |
| `dotnet test` | **286 testes, todos passando** |
| Cobertura de linhas (coverlet) | `Contrato/` 99,6% · `Produto/Mapping` 100% · `Massa/` 100% |
| Mutação (Stryker.NET) | **95,07%** no total (617 mutantes mortos, 31 sobreviventes, 1 sem cobertura), em cerca de 11 minutos. Por pasta: `Contrato/` 91,1% · `Produto/Mapping` 100% · `Massa/` 95,4% |

Cobertura e mutação medem `Contrato/`, `Produto/Mapping` e `Massa/`. O stub `Produto/AccountsDataSource.cs` e o `Program.cs` de exemplo ficam de fora.

```bash
dotnet build
dotnet test
dotnet test --settings coverlet.runsettings --collect:"XPlat Code Coverage"
dotnet tool restore && cd tests/OpenFinance.Product.Tests && dotnet stryker
```

Cenários do motor (arquivo gerado do commit `ec3c302`, plano vigente `accounts_test-plan_v2-5-1`): 22 no arquivo, 17 com massa pronta e 5 declarados pendentes.

## 8. O que falta

- **Versão do YAML:** o `contracts/accounts.yaml` é o 2.4.2 e o plano vigente do motor é o 2.5.1. Saldos reservados (`reserved-balances`, `hasReservedBalance`) e CNPJ alfanumérico dependem de subir o YAML; são 4 dos 5 cenários pendentes. O quinto (`multiple-consents`) depende da camada de segurança.
- **Códigos de erro:** o YAML define o formato do erro, não uma lista de códigos. O 404 (`NAO_ENCONTRADO`) e o 422 de período (`PARAMETRO_INVALIDO`) estão decididos; `INTERNAL_SERVER_ERROR` (500) e `SITE_IS_OVERLOADED` (529) seguem "a confirmar" em `Contrato/Errors/ErrorCodes.cs`.
- **Pontos do contrato a validar com a plataforma:** de onde vêm `brandName` e `companyCnpj` (hoje, da configuração `Brands`); e a página além do fim (hoje, lista vazia).
- **Testes exigidos pela instituição que dependem do ambiente:** funcionais contra o gateway real e de carga. Não fazem parte deste template.
- **Rodada do motor de conformidade** contra a API com a massa dos cenários: ainda não foi feita.
