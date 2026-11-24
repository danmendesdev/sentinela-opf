# F10: API do catálogo e guia de UX

Situação: ativa

Este arquivo cobre duas coisas que o catálogo de fontes (`docs/spec.md`, seção 5) junta numa linha: a **Parte A**, o catálogo de APIs (especificações OpenAPI), e a **Parte B**, o guia de UX. Elas vêm do mesmo portal, mas são dados distintos. "Para validar", item 1, recomenda separá-las em dois contratos; o arquivo foi escrito para a separação ser mecânica (cada parte é autossuficiente, e só a seção "Acesso ao portal" é comum).

## Resumo

- **Parte A, catálogo de APIs:** para cada API publicada no portal ("Especificações de APIs"), a **versão de referência** (a maior estável) e a **versão candidata** (a pré-release mais nova acima dela), a página técnica, o link do YAML e o próprio YAML baixado. O núcleo usa o catálogo para cruzar com o que o Dream Bank expõe (versão atrás do marco, item 2.2 I) e com o diretório (F9).
- **Parte B, guia de UX:** as páginas vigentes do "Guia de Experiência do Usuário", separadas em **jornadas** e **boas práticas**, com o texto de cada uma. O núcleo usa o texto como referência da avaliação de jornada (item 2.6.1 do Manual).

## Forma da fonte

### Acesso ao portal

Confluence Cloud com leitura anônima pela API REST: base `https://openfinancebrasil.atlassian.net/wiki`, endpoints, paginação por `_links.next`, limite de 200 por página de busca, User-Agent genérico, timeout de 60 s, pausa mínima de 0,3 s, até 3 tentativas para 429, 500, 502, 503, 504 e falha de transporte (espera de 2 s × tentativa), e outros 4xx sem repetir. Tudo isso está descrito em **F8, "Acesso ao portal"**, e vale aqui sem mudança.

Pontos que importam nesta fonte:

- **A busca `title~` é instável** (a mesma consulta alterna entre resultados e nenhum). Está **proibida** nas duas partes. O que vale: `ancestor=<id>`, leitura da página por id, listagem de filhos (`/content/{id}/child/page`).
- **O filtro `lastmodified` é estável** e bate com o `version.when` das páginas (conferido em 17/11/2026). Ele compara **datas** no fuso do servidor.
- O conteúdo de cada página vem em `body.storage.value` (HTML do Confluence com tags `ac:*` e `ri:*`). O texto limpo usa a mesma `html_para_texto` do F8 (ver "Limpeza do texto (HTML)", item 1).
- Um resultado de busca com `expand=ancestors,version` traz: `id`, `title`, `ancestors[]` (da raiz do espaço até o pai, cada um com `id` e `title`), `version.number`, `version.when` e `_links.webui` (caminho relativo a `/wiki`, ex.: `/spaces/OF/pages/622`).
- **Título da página:** remove `U+200B` (espaço de largura zero), colapsa espaços em sequência e apara as pontas.
- **URL da página** = `{base}{_links.webui}`; sem `webui`, `{base}/pages/viewpage.action?pageId={id}`.

### Hosts permitidos

| Uso | Hosts (https, host exato) |
|---|---|
| API REST e páginas do portal | `openfinancebrasil.atlassian.net` |
| Download do YAML (Parte A) | `raw.githubusercontent.com`, `openbanking-brasil.github.io`, `openfinancebrasil.atlassian.net` |

O link do YAML vem do **conteúdo** de uma página do portal e não é confiável. Qualquer outro host, ou http, falha com `host_not_allowed` **sem fazer requisição**. A conferência vale **para cada salto** de redirecionamento (ver "Para validar", item 5).

## Entrada

Parte A:

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Base do Confluence (padrão `https://openfinancebrasil.atlassian.net/wiki`). Na homologação, aponta para a fonte simulada |
| specs_root_page_id | string | não | Raiz "Especificações de APIs". Padrão `17367659` (v1: `pagina_especificacoes`) |

Parte B:

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Como acima |
| guides_page_id | string | não | Página cujos filhos são as versões do guia. Padrão `17378512` (v1: `pagina_guias`) |
| journey_prefixes | list<string> | não | Caminhos que classificam uma página como jornada. Padrão: `Compartilhamento de Dados`, `Pagamentos`, `Vinculação de Conta (JSR)`, `Portabilidade de Crédito` (v1: `prefixos_jornada`) |
| good_practice_prefixes | list<string> | não | Caminhos de boa prática. Padrão: `Sobre o Guia > Experiência do Usuário`, `Sobre o Guia > Orientações transversais`, `Ambiente Open Finance` (v1: `prefixos_boas_praticas`) |

Credenciais: nenhuma.

Os limites de trabalho por coleta (v1: `max_downloads = 60` YAMLs, `max_paginas = 150` páginas de guia, `horas_listagem_completa = 24`) são **do núcleo**, que decide quantas chamadas faz; ver "Semântica".

## Operações

### Parte A

#### A1. `list_pages`

Entrada: `source_address`, `specs_root_page_id`, `mode` (`full` ou `incremental`) e, no incremental, `since` (date).

- `full`: CQL `ancestor=<specs_root_page_id> and type=page`.
- `incremental`: CQL `ancestor=<specs_root_page_id> and type=page and lastmodified >= "<since>"` (`since` no formato `aaaa-mm-dd`, entre aspas duplas).
- Em ambas: `expand=ancestors,version`, `limit=200`, segue `_links.next`.

Saída: `pages: list<portal_page>`.

`portal_page` (v1: `PaginaPortal`, tabela `pagina_portal`):

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| id | string | sim | `id` da página |
| title | string | sim | Título limpo |
| ancestors | list<object> | sim | `{id, title}` da raiz do espaço até o pai (títulos limpos) |
| version | integer | sim | `version.number`; `0` se ausente |
| modified_at | datetime | não | `version.when` (UTC) |
| url | string | sim | URL da página (regra acima) |

#### A2. `derive_apis`

Função **pura** (sem rede). Entrada: `pages` (a lista **completa** conhecida, já unida pelo núcleo, ver "Semântica") e `specs_root_page_id`. Saída: `apis: list<api>`. Lança `no_apis_found` ("Nenhuma API encontrada em 'Especificações de APIs'; o portal mudou?") se a lista vier vazia.

Regras, nesta ordem, para cada página:

1. Mapa de títulos: `title_by_id[id] = title` para **todas** as páginas da entrada. Os títulos dos ancestrais de cada página são substituídos pelo de `title_by_id` quando o ancestral está na entrada (na listagem incremental, o título guardado de um ancestral que não mudou pode estar velho; o da própria página do ancestral, que volta ao mudar, vale).
2. **Fica abaixo da raiz:** `specs_root_page_id` aparece entre os `ancestors`. Se não, ignora. `below_root` = os ancestrais **depois** da raiz.
3. **É página técnica:** o título casa `Informa[çc][õo]es\s+T[ée]cnicas|Swagger` (busca em qualquer posição, sem diferenciar maiúsculas). Se não, ignora.
4. **Fora do histórico:** nenhum ancestral de `below_root` tem `histórico` no título (`casefold`). Se tem, ignora.
5. **Versão:** a primeira versão do título pela regex `(?<![\w.])v?\s?(\d+\.\d+\.\d+(?:-[0-9A-Za-z][0-9A-Za-z.]*)?)` (sem diferenciar maiúsculas), sem o `v` e sem ponto final. Sem versão, ignora.
6. **A API** é o **último** ancestral de `below_root` (contando de baixo para cima) cujo título **não** casa `^v?\.?\s?\d+\.\d+` (página de versão) e **não** começa com `documentação técnica` (`casefold`). Sem ancestral assim, ignora. A **família** é o **primeiro** ancestral de `below_root`.
7. Agrupa por API. Por API e versão, fica a página de **maior `id` numérico**.

Saída por API (`api`):

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| api_page_id | string | sim | `id` da página da API (estável entre versões). Chave (v1: `pagina_api_id`) |
| name | string | sim | Título da página da API (v1: `nome`) |
| family_page_id | string | sim | `id` da família (v1: `api_familia.pagina_id`) |
| family_name | string | sim | Título da família |
| family_url | string | sim | `{base}/pages/viewpage.action?pageId={family_page_id}` |
| versions | list<api_version> | sim | Todas as versões vistas, `{version, page_id, page_version, page_url}` |
| reference_version | string | sim | Ver abaixo |
| candidate_version | string | não | Ver abaixo |
| technical_page_id | string | sim | A página técnica da versão de referência (v1: `pagina_tecnica_id`) |
| technical_page_version | integer | sim | `version` dela |
| page_url | string | sim | URL da página técnica de referência (v1: `url_pagina`) |

**Escolha das versões** (`escolher_versoes`):

- `stable(v)` = `v` não contém `-`.
- **Ordem entre versões** (chave de ordenação): os três primeiros números do trecho antes do primeiro `-`, comparados como inteiros; em empate no núcleo, a **estável vale mais** que qualquer pré-release; entre pré-releases do mesmo núcleo, compara por pedaços do sufixo (separados em sequências de dígitos e de letras): número é menor que letra; número compara como inteiro; letra compara em minúsculas. Logo `3.4.0-rc1` e `3.4.0-rc.1` são iguais, `3.4.0-rc2 > 3.4.0-rc1`, `3.4.0-rc1 < 3.4.0`.
- `reference_version` = a **maior estável**; se não houver estável, a **maior** de todas.
- `candidate_version` = a maior **pré-release** que seja **maior** que a de referência; nula se não houver.

### A3. `resolve_spec_link`

Entrada: `source_address`, `page_id` (a página técnica), `version` (a de referência), `title` (para a mensagem de erro).

1. Lê `GET /content/{page_id}?expand=body.storage,version` e tira o `body.storage.value`.
2. Procura o link do YAML em três formas, **nesta ordem de prioridade** (a primeira forma que achar algo vale):
   1. `https://raw\.githubusercontent\.com/[^"'\s<>]+?\.ya?ml` (sem diferenciar maiúsculas);
   2. `https://openbanking-brasil\.github\.io/[^"'\s<>?]+?\.ya?ml` (o `?` fica de fora: o link da tela do Swagger com `?urls.primaryName=` não é YAML);
   3. anexo: `ri:filename="([^"]+?\.ya?ml)"`.
3. Dentro da forma, sem repetidos e na ordem do texto, prefere o link (ou nome) que contenha `version` (sem diferenciar maiúsculas); senão, o primeiro.
4. Forma 1 ou 2: o link é o `spec_url`. Forma 3: lista `GET /content/{page_id}/child/attachment`, acha o anexo com `title` igual ao nome do arquivo e `_links.download`, e o `spec_url` é `{base}{_links.download}` (por exemplo `/download/attachments/312/Payments%20-%205.0.0.yaml?version=1`).
5. O `spec_url` passa pela lista de hosts permitidos.

Saída: `spec_url`. Erros: `spec_link_not_found` (`A página '<title>' não traz o link do YAML`), `attachment_not_found` (`Anexo '<nome>' não encontrado na página '<title>'`), `host_not_allowed`.

### A4. `download_spec`

Entrada: `source_address` (a base, para conferir), `spec_url`, `version`.

1. Confere o host; GET; no máximo **20 MiB** (`file_too_large`: `YAML maior que 20 MB`).
2. Lê o conteúdo como YAML (carregador seguro, sem construir objetos arbitrários). Tem de ser um mapa com a chave `openapi` **ou** `swagger`; senão, `not_openapi` (`O arquivo baixado não é uma especificação OpenAPI`). YAML malformado é `invalid_yaml`.
3. Saída:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| spec_version | string | sim | `info.version` do YAML, como texto; se ausente, o `version` da entrada (v1: `yaml_versao`) |
| base_path | string | não | O caminho de `servers[0].url` sem a barra final; se não houver `servers`, o `basePath` (Swagger 2), sem a barra final; vazio vira nulo (v1: `caminho`) |
| sha256 | string | sim | SHA-256 hexadecimal dos bytes baixados |
| size_bytes | integer | sim | Tamanho |
| content | bytes | sim | O arquivo, tal como veio |

### Parte B

#### B1. `find_current_guide`

Entrada: `source_address`, `guides_page_id`.

1. Lista os filhos de `guides_page_id` (`/content/{id}/child/page?expand=version&limit=100`, segue `_links.next`).
2. Mantém só os de título que casa **inteiro** `^v\.(\d+)\.(\d+)\.(\d+)\s+Guia de Experi[êe]ncia do Usu[áa]rio$` (sem diferenciar maiúsculas).
3. Escolhe o de **maior** versão, comparando os três números como inteiros.

Saída: `root_page_id`, `root_title` e `guide_version` (o primeiro "token" do título, por exemplo `v.02.00.00`). Sem nenhum: `guide_not_found` (`Guia de UX não encontrado no portal`).

#### B2. `list_guide_pages`

Entrada: `source_address`, `root_page_id`, `journey_prefixes`, `good_practice_prefixes`.

1. Lista a subárvore: CQL `ancestor=<root_page_id> and type=page`, `expand=ancestors,version`, `limit=200`. **Sempre completa** (o guia é pequeno; não há incremental).
2. Para cada página com `root_page_id` entre os ancestrais: `trail` = os títulos dos ancestrais **depois** da raiz + o título da página, cada um sem o prefixo `^v\.\d+\.\d+\.\d+\s+`, aparado. `path` = `trail` unido por ` > `.
3. **Classificação** (a primeira que valer): é `journey` se `path` é igual a algum prefixo de jornada **ou** começa por `<prefixo> > `; senão, `good_practice` com os prefixos de boa prática, na mesma regra. Qualquer outra página (changelog, anexos, PDFs) fica **fora**.
4. Sem nenhuma página classificada: `no_guide_pages` (`Nenhuma jornada ou boa prática encontrada em '<root_title>'`).

Saída: `pages: list<guide_page>`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| page_id | string | sim | `id` (v1: `pagina_id`) |
| guide_version | string | sim | Do `B1` (v1: `versao_guia`) |
| kind | enum | sim | `journey` ou `good_practice` (v1: `tipo`, `jornada` e `boa_pratica`) |
| section | string | sim | `trail[0]` (v1: `secao`) |
| path | string | sim | `trail` unido por ` > ` (v1: `caminho`) |
| name | string | sim | `trail[-1]` (v1: `nome`) |
| url | string | sim | URL da página |
| page_version | integer | sim | `version.number` (v1: `pagina_versao`) |
| modified_at | datetime | não | `version.when` (v1: `atualizada_no_portal_em`) |

#### B3. `read_guide_page`

Entrada: `source_address`, `page_id`. Lê `GET /content/{page_id}?expand=body.storage,version` e devolve `text` = `html_para_texto(body.storage.value)` truncado em **200 000 caracteres**, e `page_version` (`version.number` do momento da leitura). O texto **não** é limpo de e-mail (o guia é público e institucional); ver "Para validar", item 8.

## Saída

A saída do contrato, depois da orquestração do núcleo, é:

**Parte A, `catalog_api`** (v1: `api_endpoint` + `api_familia`): os campos de `api` (A2), mais, quando o YAML for baixado: `spec_url` (A3), `spec_version`, `base_path`, `sha256`, `size_bytes`, `downloaded_at` (do núcleo) e o conteúdo, que o núcleo guarda como decidir (ver "Para validar", item 3). O estado `published` (a API ainda existe no portal) e o `error` da última tentativa são do núcleo.

**Parte B, `guide_page`:** os campos de B2 mais `text` e `text_version` (a `page_version` em que o texto foi lido). A página está **vigente** (`current`) quando veio na última B2 da versão vigente do guia; as páginas de versões anteriores ficam não vigentes.

Enums: `guide_page.kind` = `journey` (página de um fluxo de produto: Compartilhamento de Dados, Pagamentos, Vinculação de Conta, Portabilidade de Crédito) e `good_practice` (orientação transversal: experiência do usuário, orientações transversais, ambiente Open Finance).

## Semântica e armadilhas conhecidas

### Orquestração da Parte A (regra do núcleo)

O núcleo guarda a **cópia das páginas** (`pagina_portal`: id, título, ancestrais, versão, `modified_at`, URL e quando foi vista), o estado de cada API e o **cursor** da fonte. A cada coleta:

1. **Modo da listagem.** O núcleo escolhe `full` quando **qualquer** destas for verdadeira: a cópia está vazia; nenhuma página da cópia tem `modified_at`; o cursor não é o JSON esperado (ver abaixo); passaram **24 h ou mais** desde `last_full_listing_at`. Senão, `incremental`, com `since` = (maior `modified_at` da cópia − **2 dias**), a data em UTC. A margem cobre o fuso do filtro do portal e a demora de indexação.
2. **Cursor:** JSON `{"last_full_listing_at": "<datetime UTC com Z>"}` (v1: `listagem_completa_em`), gravado **só** depois de uma listagem completa. Cursor em outro formato (por exemplo, o texto de data antigo do v1) vale como "sem cursor" e pede listagem completa.
3. **União:** na `full`, as páginas conhecidas são **exatamente** as listadas; páginas da cópia que não vieram são **apagadas** da cópia (página apagada ou movida só é notada aqui). Na `incremental`, as páginas conhecidas são a cópia **atualizada** pelas páginas que vieram.
4. `derive_apis` roda sobre as páginas conhecidas (A2).
5. **Por API**, o núcleo decide o que fazer com o YAML:
   - Se `reference_version` mudou, **ou** a página técnica de referência mudou (id ou `version`), o YAML passa a "não baixado" e o link é resolvido de novo (A3). Sem `spec_url` guardado, resolve também.
   - Se o YAML está "baixado" mas o arquivo guardado sumiu, volta a "não baixado".
   - Baixa (A4) as APIs "não baixadas" com `spec_url`, até `max_downloads` (padrão 60) por coleta. Falha em A3 ou A4 grava o erro (truncado em 300 caracteres) na API e **não** derruba a coleta; a completude cai até uma coleta baixar.
   - Só a versão de referência é baixada; o arquivo da versão anterior é descartado depois do novo.
6. **API publicada:** as APIs derivadas ficam `published`; as conhecidas que **não** vieram na derivação viram `published = false` (só detectável depois de uma `full`).
7. **Completude da fonte:** YAMLs baixados ÷ APIs publicadas.

### Orquestração da Parte B (regra do núcleo)

1. B1 → B2. As páginas de B2 são as **vigentes**; as que estavam vigentes e não vieram deixam de ser (a versão nova do guia as tira).
2. Lê o texto (B3) das páginas sem texto ou com `text_version` diferente de `page_version`, até `max_pages` (padrão 150) por coleta; o resto fica "texto pendente" até uma coleta futura.
3. Cursor da fonte: o `guide_version`.
4. **Completude:** páginas com texto da versão atual ÷ páginas vigentes.

### Armadilhas

- Páginas técnicas sem versão no título são ignoradas em silêncio. Se o portal mudar o padrão dos títulos, o número de APIs cai; a vigilância captura isso.
- `Informações Técnicas - ... - vX` e `Swagger - ... vX` valem como páginas técnicas; as de "Histórico de Especificações" não.
- Uma página de versão dentro da API (por exemplo, `v5.0.0 - [SV] Pagamentos`) **não** é a API; o nome da API é a página acima dela.
- O **Changelog** de uma API tem título sem `Informações Técnicas` nem `Swagger`: não conta.
- O link do YAML pode ser o raw do GitHub, o `github.io` ou um anexo da página. O `?urls.primaryName=` do Swagger UI **não** é um YAML.
- O YAML pode ser Swagger 2 (`swagger`) ou OpenAPI 3 (`openapi`).
- A família é a pasta logo abaixo da raiz (Dados Cadastrais e Transacionais, Dados Abertos, Serviços, Portabilidade de Crédito, Relatórios e Métricas, Webhook): fica como está no título (por exemplo, `Serviços - SV`).
- Guia: a raiz de uma versão antiga e rascunhos (`Guia de Experiência do Usuário - rascunho`) não casam a regex e não são considerados; páginas `v.00.09.00 Pagamentos` ao lado do guia também não.

## Vigilância em produção

- **Schema:** toda `portal_page` tem `id`, `title`, `ancestors`, `version >= 0`; `modified_at` quando `version > 0`. A Parte A devolve YAML cujo mapa tem `openapi` ou `swagger`. A Parte B devolve `kind` no enum.
- **Invariantes (A):** `reference_version` é estável quando existe qualquer estável; `candidate_version` > `reference_version` ou nula; `spec_url` em host permitido; `sha256` de 64 hexadecimais; toda API tem família; nenhum `api_page_id` repetido.
- **Invariantes (B):** `section` = primeiro item de `path`; todo `path` começa por um prefixo configurado; todas as páginas vigentes têm o mesmo `guide_version`.
- **Volume (A):** a listagem completa traz da ordem de **2 mil páginas** e leva ~25 s. O número de APIs publicadas não deve cair em relação à coleta anterior (queda é suspeita; zero é erro). Uma `incremental` que devolva mais de 20% da cópia é suspeita (sugere `since` errado). Volume de APIs e de páginas do guia: **não medido** neste contrato (ver "Para validar", item 9).
- **Volume (B):** ao menos 1 jornada e 1 boa prática; queda em relação à coleta anterior (mesmo `guide_version`) é suspeita.
- **Quarentena:** coleta que perde invariante não entra no domínio.

## Conformidade

Massa de teste (fictícia, a árvore do portal simulado). Raiz de especificações `100`; ancestrais comuns `[(1,"Open Finance Brasil")]`.

| id | título | ancestrais (depois do espaço) |
|---|---|---|
| 200 | Dados Cadastrais e Transacionais - DC | `[100]` |
| 210 | [DC] API - Contas | `[100, 200]` |
| 211 | Documentação Técnica - API Contas | `[100, 200, 210]` |
| 212 | Swagger- API Contas v2.5.1 | `[100, 200, 210, 211]` |
| 213 | Histórico de Especificações - [DC] Contas | `[100, 200, 210]` |
| 214 | Informações Técnicas - Contas - v2.4.0 | `[100, 200, 210, 213]` |
| 220 | [DC] API - Consentimento | `[100, 200]` |
| 221 | Documentação Técnica - API Consentimento | `[100, 200, 220]` |
| 222 | Swagger- API Consentimento v3.3.1 | `[100, 200, 220, 221]` |
| 223 | Swagger- API Consentimento v3.4.0-rc1 | `[100, 200, 220, 221]` |
| 300 | Serviços - SV | `[100]` |
| 310 | [SV] API - Pagamentos | `[100, 300]` |
| 311 | v5.0.0 - [SV] Pagamentos | `[100, 300, 310]` |
| 312 | Informações Técnicas - [SV] Pagamentos - v5.0.0 | `[100, 300, 310, 311]` |
| 313 | v4.0.1 - [SV] Pagamentos | `[100, 300, 310]` |
| 314 | Informações Técnicas - [SV] Pagamentos - v4.0.1 | `[100, 300, 310, 313]` |
| 315 | Changelog - [SV] Pagamentos - v5.0.0 - v4.0.1 | `[100, 300, 310, 311]` |

Todas com `version.number = 1` e `version.when = 2026-11-01T10:00:00.000Z`. Corpos: 212 tem `<a href="https://raw.githubusercontent.com/exemplo-org/specs/refs/heads/main/api_accounts/2.5.1.yaml">`; 222 tem `<ri:url ri:value="https://openbanking-brasil.github.io/openapi/swagger-apis/consents/?urls.primaryName=3.3.1"/><a href="https://openbanking-brasil.github.io/openapi/swagger-apis/consents/3.3.1.yml">`; 312 tem `<ac:link><ri:attachment ri:filename="Payments - 5.0.0.yaml"/></ac:link>` e os anexos `4.0.1.yaml` e `Payments - 5.0.0.yaml` (este com `_links.download = /download/attachments/312/Payments%20-%205.0.0.yaml?version=1`). YAMLs fictícios: `openapi: 3.0.0`, `info.version` = a versão, `servers[0].url = https://api.dreambank.teste/open-banking/<familia>/v<N>`.

| # | Cenário | Fonte simulada | Saída esperada |
|---|---|---|---|
| A1 | Derivação das APIs e das versões | `derive_apis` sobre as 17 páginas | 3 APIs. `210` "[DC] API - Contas" (família `200`): `reference_version = 2.5.1`, `candidate_version = null`, técnica `212`; só a 212 vira versão (213 é o histórico, 214 está no histórico). `220` "[DC] API - Consentimento": `reference_version = 3.3.1`, `candidate_version = 3.4.0-rc1`, técnica `222`. `310` "[SV] API - Pagamentos" (família `300`): versões `5.0.0` (página 312) e `4.0.1` (314), `reference_version = 5.0.0`; a 311/313 não são a API e a 315 (Changelog) não conta |
| A2 | Ordem entre versões | `escolher_versoes` de `["3.4.0-rc1","3.4.0-rc.1","3.3.1","3.4.0-rc2","3.4.0"]`; de `["1.0.0-beta1","1.0.0-rc1"]`; de `["2.0.0-rc.1","1.9.0"]` | `(3.4.0, null)`: a estável `3.4.0` fica acima de todos os rc; `(1.0.0-rc1, null)`: sem estável, a maior de todas, sem candidata; `(1.9.0, 2.0.0-rc.1)` |
| A3 | Link do YAML, nas três formas | `resolve_spec_link` das páginas 212, 222 e 312 | 212: o raw do GitHub; 222: `https://openbanking-brasil.github.io/openapi/swagger-apis/consents/3.3.1.yml` (o link com `?urls.primaryName=` não conta); 312: `https://openfinancebrasil.atlassian.net/wiki/download/attachments/312/Payments%20-%205.0.0.yaml?version=1`. Uma página sem link: `spec_link_not_found`. Link para `https://exemplo.invalido/x.yaml`: `host_not_allowed` sem requisição |
| A4 | Download do YAML | `download_spec` do raw da 212 (`openapi: 3.0.0`, `info.version: 2.5.1`, `servers[0].url = https://api.dreambank.teste/open-banking/accounts/v2`); depois um YAML `swagger: "2.0"` com `basePath: /open-banking/loans/v2/`; depois `foo: bar` | `spec_version = 2.5.1`, `base_path = /open-banking/accounts/v2`, `sha256` confere com os bytes; o Swagger 2 dá `base_path = /open-banking/loans/v2` (sem a barra final); `foo: bar` dá `not_openapi`; arquivo de 20 MiB + 1 byte dá `file_too_large` |
| A5 | Listagem incremental e completa | cópia com as 17 páginas e `modified_at` máximo `2026-11-01T10:00:00Z`; cursor `{"last_full_listing_at":"2026-11-16T12:00:00Z"}`; agora `2026-11-16T14:00:00Z`. Uma página `210` renomeada para "[DC] API - Contas PF", com `modified_at 2026-11-16T13:00:00Z` | a CQL é `ancestor=100 and type=page and lastmodified >= "2026-10-30"`; só a 210 vem; `derive_apis` sobre a cópia atualizada devolve a API `210` com nome "[DC] API - Contas PF" (o título dos ancestrais vem da página que voltou). Na coleta seguinte (agora `15:00`), a CQL usa `since = 2026-11-14`. Com agora `2026-11-17T12:00:00Z` (24 h depois), a CQL é `ancestor=100 and type=page` (completa) |
| A6 | Cursor inválido e cópia vazia | cursor `2026-11-01T10:00:00.000Z` (formato antigo), ou `{"outra":1}`, ou ausente; ou cópia sem páginas | listagem **completa** em todos |
| A7 | Falhas do portal | a busca responde `503`, `503`, `200`; outra coleta responde `404` na página técnica; outra devolve a lista de páginas vazia | sucesso na 3ª tentativa; erro `http_error` (`Falha ao acessar <url>: HTTP 404`) sem repetir; `derive_apis` falha com `no_apis_found` |
| A8 | Versão nova de uma API | a `210` ganha a página `216` "Swagger- API Contas v2.6.0" (raw `.../api_accounts/2.6.0.yaml`, respondendo 404 na primeira vez e 200 depois) | `reference_version` da API 210 passa a `2.6.0`; o núcleo marca o YAML como não baixado, resolve o link, tenta e grava `error = Falha ao acessar <url>: HTTP 404`; na coleta seguinte baixa, `spec_version = 2.6.0` e o arquivo `2.5.1` é descartado |
| B1 | Versão vigente do guia | filhos de `50`: `500 "v.01.00.00 Guia de Experiência do Usuário"`, `600 "v.02.00.00 Guia de Experiência do Usuário"`, `700 "Guia de Experiência do Usuário - rascunho"`, `710 "Guia de Prevenção a Fraudes"`, `720 "v.00.09.00 Pagamentos"` | `root_page_id = 600`, `guide_version = v.02.00.00`. Com um filho `800 "v.03.00.00 Guia de Experiência do Usuário"`, passa a `800`. Sem nenhum que case: `guide_not_found` |
| B2 | Classificação de páginas | subárvore da `600`: `610 "v.02.00.00 Sobre o Guia"`, `611 "v.02.00.00 Changelog"` (filha de 610), `612 "v.02.00.00 Orientações transversais"` (filha de 610), `613 "v.02.00.00 Boas práticas para desktop"` (filha de 612), `620 "v.02.00.00 Pagamentos"`, `621 "v.02.00.00 Pix"` (filha de 620), `622 "v.02.00.00 Pix via JSR"` (filha de 621), `630 "v.02.00.00 Anexos"`, `640 "v.02.00.00 Ambiente Open Finance"` | seis páginas: `612` (`good_practice`, seção `Sobre o Guia`, caminho `Sobre o Guia > Orientações transversais`), `613` (`good_practice`), `620`, `621` e `622` (`journey`, seção `Pagamentos`; a 622 tem `path = Pagamentos > Pix > Pix via JSR` e `name = Pix via JSR`), `640` (`good_practice`, `Ambiente Open Finance`). Fora: 610, 611, 630. `guide_version = v.02.00.00` em todas |
| B3 | Texto da página | `read_guide_page` da 622 com corpo `<h1>v.02.00.00 Pix via JSR</h1><p>Requisito da página 622.</p><ac:structured-macro><ac:parameter ac:name="cor">azul</ac:parameter></ac:structured-macro>` | `text` contém `Requisito da página 622.` e **não** contém `azul`; `page_version` = a `version.number` da página |
| B4 | Versão nova do guia | depois do B2, aparece o filho `800 "v.03.00.00 ..."` com a subárvore `820 "v.03.00.00 Pagamentos"` | B1 devolve `800`; B2 devolve só a 820 (`path = Pagamentos`, `journey`); o núcleo marca as seis páginas antigas como não vigentes |
| B5 | Guia sem páginas úteis | subárvore só com `610`, `611` e `630` | `no_guide_pages` |

## Para validar

1. **Dois contratos ou um?** Os dados são claramente distintos.
   - Catálogo de APIs: especificações técnicas (YAML versionado), com família, versão de referência e candidata, e um arquivo baixado; cruza com o catálogo interno e o diretório (F9); orquestração com cópia de páginas, listagem incremental e fila de download.
   - Guia de UX: texto de páginas, jornadas e boas práticas; cruza com a avaliação de UX; listagem sempre completa, sem arquivo.
   - Só compartilham o portal Confluence (e o "Acesso ao portal", que já vive no F8).
   - Opções: (a) um contrato, como está no catálogo (`docs/spec.md`, seção 5, F10); (b) dois: manter F10 para o catálogo de APIs e criar um novo para o guia de UX (por exemplo, F17). A separação mexe no catálogo de fontes (D2) e na numeração.
   - **Recomendação: (b).** Hoje o v1 já os trata como dois coletores com parâmetros, saídas, vigilância e conformidade independentes. O custo é uma linha a mais no catálogo.
2. **Onde mora o estado da Parte A.** A listagem incremental exige a cópia das páginas, e a decisão de baixar YAML exige o estado de cada API; o v1 guarda tudo no mesmo banco do coletor. Este contrato põe o estado no núcleo e deixa a fonte sem estado (A1 a A4 recebem tudo o que precisam), por causa da fronteira "a fonte não acessa o banco" (spec seção 2). Opção: a fonte receber a cópia inteira a cada chamada (≈2 mil páginas). Recomendação: manter como está; a cópia só viaja em `derive_apis`.
3. **Guardar o YAML.** O v1 grava em `data/catalogo/<api>/<versão>.yaml` e apaga o da versão anterior. Opções: (a) pasta em disco, como o v1; (b) o repositório de evidências (E1), endereçado por hash; (c) só o `sha256`, sem guardar o arquivo. Recomendação: (b), com retenção só da versão de referência; é o mesmo `put(conteúdo) → sha256` do E1, e o YAML não é evidência de contestação como o log da FVP (D8), então vale expirar. Decisão do dono do E1.
4. **Aderência "fixa" não é desta fonte.** O v1 reporta aderência fixa de 100% até o cruzamento ler dados internos reais. O contrato de fonte entrega o dado; a aderência é do núcleo. Nada a fazer aqui, só o registro.
5. **Redirecionamento do download do YAML.** O v1 confere só a URL inicial (o `httpx` segue os redirecionamentos sem conferir cada salto); o app do colega, ao ler fontes públicas, confere cada salto. Este contrato exige conferir cada salto. Recomendação: manter.
6. **Prefixos do guia na configuração.** Os prefixos de jornada e de boa prática são parâmetros do v1 com valores padrão. Se o guia mudar a árvore (nova seção de produto), um prefixo que falte descarta páginas em silêncio. Recomendação: manter como parâmetro e acrescentar à vigilância o alerta "página vigente fora dos prefixos configurados", o que o v1 não faz.
7. **Fuso do `lastmodified`.** O filtro compara datas no fuso do servidor; o contrato usa a margem de 2 dias do v1 (e a data em UTC). Recomendação: manter; a margem custa poucas páginas a mais.
8. **E-mail no texto do guia.** O F8 mascara e-mails; a Parte B não, porque o guia é institucional e público. Se o texto trouxer e-mail de contato de pessoa física, ficaria gravado. Recomendação: mascarar também (`[e-mail removido]`), é barato e coerente com o F8. Decisão de segurança.
9. **Volumes não medidos.** O contrato traz só o que o v1 documenta (≈2 mil páginas na listagem completa, ~25 s). O número de APIs, o de páginas do guia e o limite de `max_downloads`/`max_pages` a usar na produção devem ser medidos na primeira homologação contra o portal real.
10. **Coleta repetida de zero páginas.** Dado que `title~` é instável, convém saber se `ancestor=` pode, por sua vez, devolver zero por instabilidade passageira. O v1 trata zero como erro (`no_apis_found`). Opções: (a) erro direto; (b) repetir a listagem uma vez antes do erro. Recomendação: (b), barata e não mexe nas garantias.

## Divergências com o app do colega

O app do colega **não coleta** o catálogo de APIs, nem o guia de UX. O que existe:

- `packages/core/Workspace.cs` guarda, por item do Manual, o **link** de uma página do guia (por exemplo, `Guide("1789263883")`), como referência estática na tela (dado de referência, D12). Não é coleta.
- `docs/design/marca-open-finance.md` cita a versão do guia consultada (`v.26.00.00`), à mão.
- `apps/api/RegulatoryPlanning.cs` lê **uma** página do portal por vez, quando um informe a referencia, por uma busca CQL `id=<n>` (não por `GET /content/{id}`) e só para a IA: é o F8, não esta fonte.

Não há divergência de dado a registrar; o contrato é do v1.

## Origem

- `sentinela-opf-v1/sentinela/catalogo_referencias/coletor.py`: `listar_paginas`, `PaginaPortal`, `ColetorCatalogo._listar` (full e incremental), `MARGEM_INCREMENTAL`, `_apis_publicadas`, `extrair_versao`, `chave_versao`, `escolher_versoes`, `extrair_link_yaml`, `_link_yaml`, `_baixar`, `caminho_base`, `HOSTS_YAML`, `LIMITE_YAML`, `ParametrosCatalogo`, cursor `listagem_completa_em` e `gravar_copia`; `ColetorGuiaUx._raiz_vigente`, `coletar`, `classificar_pagina_guia`, `sem_prefixo_guia`, `ParametrosGuiaUx`, `RE_RAIZ_GUIA`.
- `sentinela-opf-v1/sentinela/http_publico.py`: `Confluence`, `Acesso`, `exigir_host`, `html_para_texto`.
- `sentinela-opf-v1/docs/arquitetura.md`, seção "Fontes públicas" (instabilidade de `title~`, `lastmodified` conferido em 17/11/2026, listagem completa de ~25 s e ~2 mil páginas).
- `sentinela-opf-v1/tests/test_coletores_publicos.py`: `portal_catalogo`, `portal_guia`, `test_extrair_versao`, `test_ordem_e_escolha_de_versoes`, `test_extrair_link_yaml_prefere_o_raw_da_versao`, `test_catalogo_baixa_so_a_versao_mais_recente`, `test_catalogo_sync_incremental_e_versao_nova`, `test_catalogo_lista_so_o_que_mudou_e_refaz_a_listagem_completa_por_dia`, `test_cursor_do_catalogo_guarda_a_ultima_listagem_completa`, `test_guia_cataloga_jornadas_e_boas_praticas_da_versao_vigente`, `test_guia_sync_incremental_e_versao_nova`.
- `openfinance-incident-intelligence/packages/core/Workspace.cs` (`Guide(...)`), `docs/design/marca-open-finance.md`, `apps/api/RegulatoryPlanning.cs` (`FetchRegulatorySource`).
