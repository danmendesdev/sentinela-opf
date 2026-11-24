# F9: Participante do diretório

Situação: ativa

## Resumo

O diretório do Open Finance Brasil é o cadastro oficial das instituições participantes. Cada **organização** (participante) tem **marcas** (servidores de autorização, cada um com o nome comercial, o status, o `issuer` e a descoberta OpenID) e, em cada marca, os **recursos de API** com a versão, a certificação e os **endpoints** que a marca expõe.

O núcleo usa o dado para:

- saber, por marca e por família de API, o que cada instituição de fato expõe (cruzamento "endpoint ausente na marca", item 2.2 I do Manual);
- marcar o grupo **Dream Bank**: quais organizações e marcas são do banco, para os cruzamentos e para as telas;
- comparar o Dream Bank com os demais participantes.

A fonte tem **uma operação**, `list_participants`. A resposta do diretório é um JSON único, com todas as organizações, e a fonte suporta `ETag`.

## Forma da fonte

- **Endereço padrão:** `https://data.directory.openbankingbrasil.org.br/participants` (v1: `URL_PADRAO`). Acesso público, anônimo, sem credencial.
- **Host permitido:** somente `data.directory.openbankingbrasil.org.br`, em https. Qualquer outro host (inclusive o de `source_address` na produção) é recusado com `host_not_allowed` antes de qualquer requisição. A homologação aponta para a fonte simulada por configuração de teste (ver "Entrada").
- **Requisição:** `GET`, User-Agent genérico (`sentinela-opf/0.1 (monitoramento de aderencia)`), timeout de 60 s, segue redirecionamentos, até 3 tentativas para 429, 500, 502, 503, 504 e falha de transporte (espera de 2 s × tentativa), pausa mínima de 0,3 s. Outros 4xx falham na hora. O erro é `Falha ao acessar <url>: HTTP <status>`.
- **Cache condicional:** quando o núcleo tem dados e um `ETag` da coleta anterior, o pedido leva `If-None-Match: <etag>`. `304` significa que nada mudou: o corpo vem vazio.
- **Corpo (200):** um **array JSON** de organizações. Campos relevantes (nomes originais da fonte):

```json
[
  {
    "OrganisationId": "org-dream-bank",
    "OrganisationName": "DREAM BANK EXEMPLO S.A.",
    "LegalEntityName": "DREAM BANK EXEMPLO S.A.",
    "RegistrationNumber": "11222333000181",
    "Status": "Active",
    "OrgDomainRoleClaims": [
      {"Role": "CONTA", "Status": "Active"},
      {"Role": "PAGTO", "Status": "Inactive"}
    ],
    "AuthorisationServers": [
      {
        "AuthorisationServerId": "as-1",
        "CustomerFriendlyName": "Marca Um",
        "CustomerFriendlyDescription": "texto livre",
        "Status": "Active",
        "Issuer": "https://auth.as-1.teste",
        "OpenIDDiscoveryDocument": "https://auth.as-1.teste/.well-known/openid-configuration",
        "DeveloperPortalUri": "https://dev.as-1.teste",
        "ApiResources": [
          {
            "ApiResourceId": "r1",
            "ApiFamilyType": "accounts",
            "ApiVersion": "2.4.2",
            "Status": "Active",
            "CertificationStatus": "Self-Certified",
            "CertificationStartDate": "01/08/2026",
            "CertificationExpirationDate": "01/08/2027",
            "ApiCertificationUri": "https://cert.teste/r1",
            "ApiDiscoveryEndpoints": [
              {"ApiEndpoint": "https://api.um.teste/open-banking/accounts/v2/accounts"},
              {"ApiEndpoint": "https://api.um.teste/open-banking/accounts/v2/accounts/{accountId}"}
            ]
          }
        ]
      }
    ]
  }
]
```

Há outros campos no JSON real; eles entram só no `content_hash` (ver "Semântica").

- **Quirk de ordem:** a cada republicação o diretório devolve as listas (servidores, recursos, endpoints) em **outra ordem**. Sem tratamento, cerca de 1/4 dos participantes parecia "alterado" sem mudança real (medido em 17/11/2026: 23 de 105). O `content_hash` resolve.
- **Datas:** `CertificationStartDate` e `CertificationExpirationDate` vêm em `dd/mm/aaaa`, sem fuso (data do calendário de Brasília).

## Entrada

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | URL da lista de participantes. Padrão `https://data.directory.openbankingbrasil.org.br/participants`. Na homologação, aponta para a fonte simulada |
| etag | string | não | O cursor da coleta anterior (`ETag` da resposta). O núcleo só o envia **se já tem participantes gravados**; sem dados, a fonte baixa a lista inteira |
| group_cnpj_roots | list<string> | não | CNPJs (com ou sem máscara) ou raízes de CNPJ do grupo Dream Bank. A fonte reduz cada um à **raiz** (ver abaixo). Lista vazia ou ausente: nada é marcado (v1: `parametros.cnpjs_grupo_dream_bank`, vem da config local, que nunca vai para o repositório) |

Credenciais: nenhuma.

## Operações

### `list_participants`

Entrada: a da tabela acima.

Saída:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| not_modified | boolean | sim | `true` quando o diretório respondeu `304`. Então `participants` vem vazia e o núcleo mantém o que tem |
| etag | string | não | O `ETag` da resposta 200; se a resposta não trouxer o cabeçalho, devolve o `etag` recebido na entrada. Na 304, o `ETag` do cabeçalho, ou o da entrada |
| participants | list<participant> | sim | A lista **completa** do diretório na 200 |

`participant` (v1: tabela `participante`):

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| id | string | sim | `OrganisationId` |
| name | string | sim | `OrganisationName`; se vazio, `LegalEntityName`; se vazio, o `id` |
| legal_name | string | não | `LegalEntityName` (v1: `razao_social`) |
| cnpj | string | não | `RegistrationNumber` como veio (v1: `cnpj`) |
| cnpj_root | string | não | Os 8 primeiros dígitos de `cnpj` depois de tirar tudo que não é dígito; nulo se `cnpj` não tem dígitos |
| status | string | não | `Status` da organização como veio. Valores vistos: `Active`, `Pending`, `Inactive` (a comparação do núcleo ignora maiúsculas). Valor novo é aceito |
| roles | list<string> | sim | Os `Role` distintos de `OrgDomainRoleClaims` cujo `Status` é `Active` (claim sem `Status` vale como `Active`), ordenados alfabeticamente (v1: `papeis`) |
| is_dream_bank | boolean | sim | Ver "Marca do Dream Bank" |
| content_hash | string | sim | `v2:<sha256>` do objeto cru da organização (ver "Semântica") |
| brands | list<brand> | sim | Uma por `AuthorisationServers[]` com `AuthorisationServerId` |

`brand` (v1: tabela `marca`; é o servidor de autorização):

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| id | string | sim | `AuthorisationServerId` |
| name | string | sim | `CustomerFriendlyName`; se vazio, o `id` |
| description | string | não | `CustomerFriendlyDescription` |
| status | string | não | `Status` do servidor, como veio |
| issuer | string | não | `Issuer` |
| discovery_url | string | não | `OpenIDDiscoveryDocument` |
| developer_portal_url | string | não | `DeveloperPortalUri` |
| is_dream_bank | boolean | sim | Herda o da organização |
| endpoints | list<endpoint> | sim | Pode ser vazia |

`endpoint` (v1: tabela `marca_endpoint`; uma linha por recurso × URL):

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| api_resource_id | string | sim | `ApiResourceId`; vazio vira `""` |
| api_family | string | sim | `ApiFamilyType`; vazio vira `""`. É a família (`accounts`, `loans`, `consents`, `payments-pix`...), a mesma do `api_family` do F8 e do nome de família do F10 |
| version | string | não | `ApiVersion` |
| status | string | não | `Status` do recurso |
| certification_status | string | não | `CertificationStatus` |
| certification_start | date | não | `CertificationStartDate` convertida de `dd/mm/aaaa`; formato desconhecido vira nulo |
| certification_end | date | não | idem para `CertificationExpirationDate` |
| certification_url | string | não | `ApiCertificationUri` |
| url | string | sim | Um `ApiEndpoint`. Recurso sem nenhum endpoint gera **uma** linha com `url = ""` |

## Saída

É a saída de `list_participants` acima. Regras de montagem do `endpoints` de uma marca:

1. Para cada `ApiResources[]`, junta os `ApiEndpoint` não vazios de `ApiDiscoveryEndpoints[]`, **sem repetir** e em ordem alfabética.
2. Cada URL vira uma linha; sem URL, uma linha com `url = ""`.
3. Linhas repetidas por (`api_resource_id`, `url`) na mesma marca contam uma vez (a primeira).

Enums: `status` não é enum fechado (ver acima). `not_modified` e `is_dream_bank` são booleanos.

## Semântica e armadilhas conhecidas

### Marca do Dream Bank

É o que o v1 usa para marcar o grupo:

- A fonte **não usa nome nem razão social**. Usa a **raiz do CNPJ**: os 8 primeiros dígitos, depois de remover tudo que não é dígito (`11.222.333/0001-81` e `11222333000181` dão `11222333`).
- `is_dream_bank` da organização é verdadeiro quando a `cnpj_root` dela está no conjunto de raízes obtidas de `group_cnpj_roots` (entradas sem dígitos são ignoradas).
- A **marca herda** o valor da organização. Uma organização do grupo marca todas as marcas dela.
- Outras organizações do grupo, com outra raiz (outra pessoa jurídica), só entram se a raiz delas estiver na lista.
- Organização sem `RegistrationNumber` nunca é do Dream Bank.

Com `304`, a fonte não devolve participantes; **o núcleo remarca por conta própria** a partir do `cnpj_root` que já guarda, pois a lista `group_cnpj_roots` pode ter mudado entre as coletas. (O v1 faz isso no fim de toda coleta, com ou sem 304.)

### Dado interno que não é desta fonte

O **perfil de obrigatoriedade** (por marca e família: `obrigatoria`, `opcional`, `nao_se_aplica`) é dado interno do Dream Bank, vindo de um arquivo local, validado contra as marcas do grupo e as famílias do diretório. É dado de referência do núcleo, não do diretório, e fica **fora deste contrato**.

### `content_hash`

Serve ao núcleo para decidir se uma organização mudou. É a **versão `v2`**:

1. Pega o objeto JSON **cru** da organização (todos os campos, não só os mapeados).
2. Canonicaliza recursivamente: cada **lista** é ordenada pela serialização JSON do item (`json.dumps(item, sort_keys=True, ensure_ascii=False)`, comparação de texto por ponto de código) depois de canonicalizar os itens; os objetos mantêm as chaves.
3. Serializa o resultado com chaves ordenadas (`sort_keys=true`), sem escapar caracteres não ASCII, **separadores padrão do Python** (`", "` e `": "`).
4. `sha256` em hexadecimal do texto em UTF-8, com o prefixo `v2:`.

O núcleo regrava só a organização cujo hash mudou. Hash com outro prefixo (ex.: `v1:`) é regravado sem contar como alteração.

### Outras regras

- **Organização sem `OrganisationId` e servidor sem `AuthorisationServerId`** são ignorados em silêncio.
- **Organização que sumiu** da lista deixa de estar "listada": o núcleo marca (não apaga) e marca as marcas dela como não listadas. **Marca que sumiu** de uma organização que continua listada: o núcleo a marca como não listada e apaga os endpoints dela. A fonte só entrega a lista; quem compara é o núcleo.
- **Resposta que não é JSON** é erro `source_format_changed` ("O diretório não devolveu JSON"). **JSON que não é array** é `source_format_changed` ("O diretório devolveu um formato inesperado (esperava uma lista)").
- O diretório não tem paginação.
- `ETag` pode vir fraco (`W/"..."`); a fonte devolve o texto exato e o repassa no `If-None-Match`.

## Vigilância em produção

- **Schema:** corpo é array; cada item tem `OrganisationId`; `AuthorisationServers` é lista ou ausente; `ApiResources` é lista ou ausente; `RegistrationNumber` tem 14 dígitos quando existe; datas de certificação em `dd/mm/aaaa` ou ausentes.
- **Invariantes:** `id` único na resposta; `brand.id` único na resposta; todo `participant.status` não vazio; `roles` ordenado e sem repetição; `cnpj_root` com 8 dígitos; `api_family` não vazio em quase todas as linhas de `endpoints` (limite sugerido: 95%, a calibrar); `is_dream_bank` igual em todas as marcas da organização; `content_hash` com prefixo `v2:` e 64 hexadecimais.
- **Volume:** na medição de 17/11/2026 eram 105 participantes. Queda de mais de 10% no número de participantes entre coletas é suspeita; zero é erro. Com `group_cnpj_roots` preenchida, **zero** participantes do Dream Bank é alerta (config errada ou grupo deslistado).
- **Frequência de mudança:** com `304`, a coleta custa uma requisição. Se o hash de mais de 10% dos participantes muda de uma coleta para a outra sem mudança de lista, suspeitar de quebra da canonicalização.

## Conformidade

Massa de teste (dados fictícios; o grupo do Dream Bank tem a raiz `11222333`):

- `ORG_DB` (`org-dream-bank`, `DREAM BANK EXEMPLO S.A.`, `11222333000181`, `Active`, claims `CONTA` ativo e `PAGTO` inativo): marcas `as-1` "Marca Um" (recursos `r1` accounts 2.4.2 com 2 endpoints, `r2` loans 2.6.0 com 1 endpoint) e `as-2` "Marca Dois" (recurso `r3` consents 3.3.1 **sem** endpoint).
- `ORG_B` (`org-b`, `BANCO FICTICIO S.A.`, `99888777000100`): marca `as-3` "Banco Ficticio" com `r4` payments-pix 4.0.1 e 1 endpoint.
- ETag da fonte simulada: `"v1"`.

| # | Cenário | Fonte simulada | Saída esperada |
|---|---|---|---|
| 1 | Primeira coleta, com marcação do grupo | `GET` sem `If-None-Match`; 200 com `[ORG_DB, ORG_B]`, `ETag: "v1"`; entrada `group_cnpj_roots = ["11.222.333"]` | `not_modified = false`; `etag = "v1"`; 2 participantes; `org-dream-bank`: `is_dream_bank = true`, `cnpj_root = "11222333"`, `roles = ["CONTA"]` (o `PAGTO` está inativo), 2 marcas, ambas `is_dream_bank = true`, `as-1` com 3 endpoints e `as-2` com **1** endpoint de `url = ""`; `org-b`: `is_dream_bank = false`, `as-3` com 1 endpoint. As datas do `r1` saem `certification_start = 2026-08-01` e `certification_end = 2027-08-01` |
| 2 | Cache condicional | segunda chamada com `etag = "v1"`; a fonte responde `304` quando recebe `If-None-Match: "v1"` | `not_modified = true`; `participants = []`; `etag = "v1"`; a requisição levou o cabeçalho `If-None-Match: "v1"` |
| 3 | Mudança e ordem das listas | a fonte muda `ORG_DB` (um endpoint a mais em `r1`), troca o `ETag` para `"v2"` e **embaralha a ordem** dos servidores, recursos e endpoints de `ORG_B` | 200; o `content_hash` de `org-b` é **igual** ao do cenário 1 (a ordem não conta); o de `org-dream-bank` é **diferente**; ambos começam com `v2:` |
| 4 | Raiz do CNPJ e entrada suja | `group_cnpj_roots = ["11.222.333/0001-81", "abc", ""]`; depois `["99.888.777"]` | primeiro: só `org-dream-bank` marcada (`abc` e vazio ignorados); segundo: só `org-b` marcada. Lista vazia: nenhuma marcada |
| 5 | Papéis e claim sem status | organização com `OrgDomainRoleClaims = [{"Role":"PAGTO"},{"Role":"CONTA","Status":"Active"},{"Role":"CONTA","Status":"Active"},{"Role":"DADOS","Status":"Inactive"}]` | `roles = ["CONTA","PAGTO"]` |
| 6 | Entradas incompletas | um item sem `OrganisationId`; um servidor sem `AuthorisationServerId`; uma organização sem `OrganisationName`, mas com `LegalEntityName`; um servidor sem `CustomerFriendlyName`; `CertificationStartDate = "2026-08-01"` | o item sem `OrganisationId` e o servidor sem id somem; `name` da organização = `LegalEntityName`; `brand.name` = `AuthorisationServerId`; `certification_start = null` (formato desconhecido) |
| 7 | Endpoints repetidos | recurso com `ApiDiscoveryEndpoints` repetindo a mesma URL duas vezes e uma entrada com `ApiEndpoint` vazio | 1 linha para a URL (sem repetição); o vazio não gera linha |
| 8 | Falhas do diretório | (a) responde `503`, `503`, `200`; (b) responde `404`; (c) responde `200` com `text/html`; (d) responde `200` com objeto JSON `{}` | (a) sucesso na 3ª tentativa; (b) `http_error`, 1 requisição; (c) `source_format_changed` ("O diretório não devolveu JSON"); (d) `source_format_changed` ("O diretório devolveu um formato inesperado (esperava uma lista)") |
| 9 | Host não permitido | `source_address = https://exemplo.invalido/participants` (fora da homologação) | `host_not_allowed`, sem requisição |
| 10 | Status novo | uma organização com `Status = "Suspended"` | aceita; `status = "Suspended"`; nenhuma falha |

## Para validar

1. **Quem marca o Dream Bank.** Hoje (v1) o coletor recebe a lista de CNPJs e marca. A marcação é uma regra de negócio ligada à configuração local, e a fonte não deveria precisar dela (D3). Opções: (a) manter na fonte, via `group_cnpj_roots`; (b) a fonte devolve só `cnpj_root` e o núcleo marca. Recomendação: (b) como regra final, e manter (a) como conveniência neste contrato até o núcleo existir. O 304 já obriga o núcleo a remarcar, o que reforça (b).
2. **Prefixo de versão do hash.** O hash `v2` depende do formato exato de serialização do Python. Outra linguagem só o reproduz se seguir o texto do contrato (separadores e ordem de chaves). Opção: trocar por um hash definido sobre a canonicalização RFC 8785 (JCS). Recomendação: manter `v2` (compatibilidade com o histórico do v1) e fixar o cenário 3 como teste.
3. **`Status` fora de `Active/Pending/Inactive`.** O diretório pode devolver outros. O contrato aceita qualquer texto; o núcleo trata o desconhecido como neutro (v1: `SITUACOES_PARTICIPANTE`). Confirmar a lista oficial de valores.
4. **Redirecionamento.** Mesmo ponto do F8: a regra do colega (conferir cada salto) é a adotada aqui. Recomendação: manter.
5. **Dado de marca fora do contrato.** O JSON real pode ter outros campos além dos listados em "Forma da fonte" (não conferidos aqui, porque o contrato foi escrito a partir do código e dos testes do v1, sem acesso à fonte real); eles não são lidos. Eles entram no hash e portanto geram "alteração". Confirmar se alguma alteração desses campos deve ser ignorada. Recomendação: não ignorar; hoje o v1 também não ignora.
6. **O app do colega não tem coleta de diretório** (conferido por busca no repositório). Não há divergência a registrar; o contrato é só do v1.

## Origem

- `sentinela-opf-v1/sentinela/diretorio/coletor.py`: `URL_PADRAO`, `HOSTS`, `ColetorDiretorio.coletar` (ETag, 304), `_gravar_participante`, `_endpoints_da_marca`, `_papeis`, `_data_br_para_iso`, `raiz_cnpj`, `_marcar_dream_bank`, `_canonico` e `_hash` (`VERSAO_HASH = "v2"`), `ParametrosDiretorio.cnpjs_grupo_dream_bank`, `carregar_perfil` (fora do contrato).
- `sentinela-opf-v1/sentinela/http_publico.py`: `Acesso` (User-Agent, repetição, pausa), `exigir_host`.
- `sentinela-opf-v1/sentinela/migracoes/0003_diretorio.sql`: colunas e a unicidade (`marca_id`, `api_resource_id`, `url`).
- `sentinela-opf-v1/docs/arquitetura.md`, seção "Fontes públicas" (a tela Coletas, o Dream Bank marcado).
- `sentinela-opf-v1/tests/test_coletores_publicos.py`: `org`, `servidor`, `recurso`, `diretorio_falso`, `test_raiz_cnpj`, `test_diretorio_cataloga_participantes_marcas_e_endpoints`, `test_diretorio_sync_incremental`, `test_diretorio_ignora_a_ordem_das_listas_e_migra_o_hash_antigo`.
- `openfinance-incident-intelligence`: nenhuma referência a coleta de diretório (busca por `participants` e `directory.openbankingbrasil`).
