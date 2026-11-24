# F11: Componente (CMDB)

Situação: ativa

## Resumo

O catálogo interno de componentes de software do Dream Bank: um componente por rota (e método, e marca quando a rota é restrita a uma marca), com a versão em produção, o ambiente, o sistema, a squad dona e o OpenAPI que o componente expõe. É alimentado pelo ADX.

O núcleo usa este dado para:

- saber qual versão de cada API está em produção (cruzamento com os marcos dos informes, com o diretório e com o catálogo do portal);
- ligar uma rota ao componente que a atende, e o componente às outras fontes internas (o `service` do Dynatrace em F12 e o `configuration_item` do ServiceNow em F13);
- comparar o OpenAPI exposto com o YAML de referência do portal.

Pela D11, esta fonte só é integrada dentro da companhia. Fora dela existe apenas o coletor simulado, que lê arquivos no layout descrito em "Forma da fonte". Pela D3, a implementação devolve o registro tipado; quem decide "em produção", "sem par no diretório" ou "sem responsável" é o núcleo.

Relação com a D13: o mapa de domínios (rota → componente → squad e BU) é mantido à mão neste repositório. Enquanto a D13 valer, o núcleo usa de F11 a existência do componente, a versão e o OpenAPI; os campos de squad, BU e hierarquia ficam opcionais e não são fonte da verdade (ver "Para validar", item 1).

## Forma da fonte

### Fonte simulada (base da homologação)

Uma pasta (`source_address`) com arquivos CSV. É o formato que o v1 lê hoje, e foi deduzido do resultado de uma consulta ao ADX, nunca visto na fonte real.

- Nome do arquivo: `componentes_<aaaa-mm-dd>.csv`. Vale o arquivo mais recente pelo nome. Arquivo ausente ou ilegível é erro da coleta (ver "Operações").
- Codificação UTF-8, com ou sem BOM. Separador `,` ou `;`: vale o que aparecer mais vezes na linha de cabeçalho.
- Cabeçalho obrigatório, sem diferença de caixa. Colunas do layout simulado (nomes do v1):

| Coluna do arquivo | Campo do contrato | Obrigatória |
|---|---|---|
| `componente` | `component` | sim |
| `rota` | `route` | sim |
| `versao` | `version` | sim |
| `marca` | `brand` | não |
| `metodo` | `method` | não |
| `ambiente` | `environment` | não |
| `owner` | `squad` | não |
| `sistema` | `system` | não |
| `openapi` | `openapi_ref` | não |
| `atualizado_em` | `updated_at` | não |
| `bu` | `business_unit` | não |
| `n1` a `n5` | `hierarchy_n1` a `hierarchy_n5` | não |

- Datas em `aaaa-mm-dd[Thh:mm[:ss]][fuso]` ou `dd/mm/aaaa[ hh:mm[:ss]]`. Sem fuso, valem como Brasília (`America/Sao_Paulo`).
- Célula vazia (ou só com espaços) é "sem valor".
- Linha toda vazia é ignorada.
- O arquivo OpenAPI referenciado por `openapi` fica na mesma pasta, em caminho relativo.

### Fonte real (inferida, a confirmar dentro da companhia)

Uma consulta ao ADX sobre a tabela do CMDB, na API REST do Azure Data Explorer (`POST {cluster}/v2/rest/query`, corpo com `db` e `csl`, autenticação por token do Microsoft Entra). A consulta devolve as colunas acima, possivelmente com outros nomes. O mapeamento de colunas é configuração da implementação, não do contrato. O OpenAPI exposto pode estar numa URL (por componente) em vez de num arquivo. Nada disso foi visto: está em "Para validar".

## Entrada

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Pasta (simulada) ou endereço do cluster ADX (real). Na homologação, aponta para a fonte simulada. |
| database | string | só na fonte real | Banco do ADX. Ignorado na fonte simulada. |
| environment_filter | list<string> | não | Se informado, só devolve componentes cujo `environment` (sem diferença de caixa) esteja na lista. Sem o parâmetro, devolve todos. |

Credenciais: `cmdb_adx` (token do Microsoft Entra). Ausente na fonte simulada. Nome proposto; o nome real é da companhia.

## Operações

### collect_components

Entrada: os parâmetros acima. Saída: o envelope de coleta com a lista de `component` (ver "Saída").

Garantias:

- **Retrato completo:** a lista é a foto atual do catálogo, não um incremento. O núcleo substitui o retrato anterior pelo novo. Por isso não há cursor.
- **Tudo ou nada:** se a fonte não pôde ser lida (arquivo ausente, coluna obrigatória ausente no cabeçalho, ADX indisponível), a operação falha com erro e não devolve lista parcial. O núcleo mantém o retrato anterior.
- Linha inválida (por exemplo, `versao` vazia) não derruba a coleta: vai para `rejected_samples` e conta em `rejected_count`.

### fetch_openapi

Entrada: `openapi_ref` (string, o mesmo valor devolvido em `collect_components`). Saída: o conteúdo do OpenAPI (bytes, YAML ou JSON) e `content_type`. Erros: `openapi_not_found`, `openapi_unreadable`.

Na fonte simulada, `openapi_ref` é o caminho relativo dentro da pasta, e o caminho que sai da pasta (`..`) é recusado. Esta operação é proposta: o v1 só guarda o caminho e lê o arquivo ao cruzar.

### Envelope de coleta (proposta, comum às fontes F11 a F14)

| Campo | Tipo | Descrição |
|---|---|---|
| records | list<object> | os registros do contrato |
| collected_at | datetime | quando a coleta terminou |
| source_version | string | identificação do que foi lido (nome do arquivo na fonte simulada) |
| rejected_count | integer | linhas que a implementação não conseguiu entender |
| rejected_samples | list<string> | até 5 motivos, no formato `linha 4, version: valor vazio` |

O v1 já faz isto (linhas "não entendidas" e os 5 primeiros motivos). O envelope em si ainda não está no `contracts/README.md` (ver "Para validar", item 5).

## Saída

Objeto `component`:

| Campo | Nome no v1 | Tipo | Obrigatório | Descrição |
|---|---|---|---|---|
| component | `componente` | string | sim | Nome do componente no CMDB. |
| route | `rota` | string | sim | Caminho da rota, normalizado: sem host, com `/` no início e sem `/` no fim. Aceita a URL inteira na fonte. Exemplo: `/open-banking/accounts/v2/accounts`. |
| version | `versao` | string | sim | Versão em produção, sem o `v` do início (`v2.1.0` vira `2.1.0`). |
| brand | `marca` | string | não | Nome da marca no CMDB. Vazio = o componente atende todas as marcas (backoffice unificado, v1 #55). Com valor, vale só para a marca. |
| method | `metodo` | string | não | Método HTTP em maiúsculas. Vazio = o componente cobre a rota inteira. |
| environment | `ambiente` | string | não | Ambiente como está no CMDB, sem tradução. Quem decide se é produção é o núcleo. |
| squad | `owner` | string | não | Squad dona do componente. |
| system | `sistema` | string | não | Sistema ao qual o componente pertence. |
| openapi_ref | `openapi` | string | não | Referência ao OpenAPI exposto (ver `fetch_openapi`). |
| updated_at | `atualizado_em` | datetime | não | Última atualização do registro no CMDB. |
| business_unit | `bu` | string | não | BU da squad. |
| hierarchy_n1 a hierarchy_n5 | `n1` a `n5` | string | não | Hierarquia, de N1 (topo) a N5 (gestor da squad). |

A chave do registro é (`component`, `route`, `method`, `brand`), com `method` e `brand` vazios iguais a vazios. Duas linhas com a mesma chave: vale a última lida, e a duplicata conta como aviso em `rejected_samples` sem entrar em `rejected_count`.

Enums: nenhum. `environment` é texto livre de propósito.

## Semântica e armadilhas conhecidas

- **Produção é decisão do núcleo.** O v1 trata o ambiente vazio como produção, e os valores `producao`, `produção`, `production`, `prd` e `prod` (sem diferença de caixa ou espaços) como produção. A lista é configuração do núcleo. A implementação não filtra por isso, a menos que `environment_filter` seja informado.
- **Marca vazia é "todas".** Não é dado faltando. O backoffice do Dream Bank é unificado: o normal é o componente sem marca.
- **A família da API não vem de F11.** Vem do diretório (F9): a API da rota (`/open-banking/<api>/v<n>`) é ligada à família pelos endpoints das marcas. O núcleo faz essa ligação.
- **A rota pode vir com prefixo** antes de `/open-banking`. A implementação não o tira: a rota canônica é derivação do núcleo.
- **A versão não é comparável como texto.** `2.10.0` é maior que `2.9.0`. Comparar é com o núcleo.
- **O componente é a chave de ligação entre fontes internas** (F12 `service`, F13 `configuration_item`). Os nomes precisam bater exatamente; se não batem na companhia, ver "Para validar", item 3.
- **PII:** squad e hierarquia (N1 a N5) podem ser nomes de pessoas. Nos exemplos do contrato são sempre fictícios.

## Vigilância em produção

- Schema: todo registro tem `component`, `route` e `version` não vazios; `route` começa com `/`; `method`, quando presente, é um verbo HTTP válido.
- Invariantes:
  - a chave (`component`, `route`, `method`, `brand`) não repete no retrato (duplicata é aviso);
  - `rejected_count` ÷ (registros + rejeitados) abaixo de 5%; acima disso a coleta vai para a quarentena (limite proposto);
  - pelo menos um registro em produção.
- Volume: o retrato não pode ter menos de 70% dos registros do retrato aceito anterior (queda abrupta indica consulta quebrada ou filtro errado). Limite proposto; o valor real vem da primeira semana de coletas na companhia.

## Conformidade

Todos os cenários usam dado fictício. As saídas esperadas listam só os campos relevantes; os demais ficam vazios.

| # | Cenário | Fonte simulada | Saída esperada |
|---|---|---|---|
| 1 | Linha mínima | `componentes_2026-11-23.csv` com `componente,rota,versao` e uma linha `dream-accounts-api,/open-banking/accounts/v2/accounts,v2.1.0` | 1 registro: `component=dream-accounts-api`, `route=/open-banking/accounts/v2/accounts`, `version=2.1.0`, `brand` e `method` vazios; `rejected_count=0` |
| 2 | Normalização da rota e do método | `rota` = `https://api.dream-bank.example/open-banking/accounts/v2/accounts/` e `metodo` = `get` | `route=/open-banking/accounts/v2/accounts`, `method=GET` |
| 3 | BOM, ponto e vírgula, data brasileira | Mesmo arquivo com BOM, cabeçalho `componente;rota;versao;atualizado_em` e `atualizado_em` = `23/11/2026 14:30` | 1 registro com `updated_at=2026-11-23T14:30:00-03:00` |
| 4 | Dois arquivos: vale o mais recente | `componentes_2026-11-22.csv` (versão `1.0.0`) e `componentes_2026-11-23.csv` (versão `1.1.0`) do mesmo componente | 1 registro com `version=1.1.0`; `source_version=componentes_2026-11-23.csv` |
| 5 | Linha inválida não derruba a coleta | Três linhas; a segunda com `versao` vazia | 2 registros; `rejected_count=1`; `rejected_samples=["linha 3, version: valor vazio"]` |
| 6 | Coluna obrigatória ausente | Cabeçalho `componente,rota` (sem `versao`) | Erro `source_schema_mismatch`, sem registros |
| 7 | Pasta sem arquivo | Pasta vazia | Erro `source_not_found`, sem registros |
| 8 | Marca vazia versus marca preenchida | Duas linhas do mesmo componente e rota, uma com `marca` vazia e outra com `marca=Dream Bank Digital` | 2 registros distintos (a chave inclui a marca) |
| 9 | Duplicata na chave | Duas linhas idênticas na chave, versões `1.0.0` e `1.0.1` | 1 registro com `version=1.0.1`; aviso em `rejected_samples`; `rejected_count=0` |
| 10 | Filtro de ambiente | `environment_filter=["producao"]`; linhas com `ambiente` = `Produção`, `homologacao` e vazio | Só a linha `Produção`; `environment` devolvido como veio (`Produção`) |
| 11 | OpenAPI relativo | `openapi=openapi/accounts-v2.yaml` existente na pasta | `openapi_ref=openapi/accounts-v2.yaml`; `fetch_openapi` devolve o conteúdo do arquivo |
| 12 | Caminho fora da pasta | `fetch_openapi` com `openapi_ref=../segredo.yaml` | Erro `openapi_not_found`, sem ler fora da pasta |

## Para validar

Tudo o que o v1 sabe desta fonte foi inferido: o v1 lê exports em CSV e nunca viu o ADX nem o CMDB reais. Conferir primeiro o que foi mais chutado.

1. **Conflito com a D13.** O mapa de domínios é mantido à mão, mas F11 traz squad, BU e hierarquia, que o v1 #55 usa para o mesmo fim.
   - Opção A: manter os campos em F11 como opcionais e o núcleo ignorá-los enquanto a D13 valer.
   - Opção B: tirá-los do contrato agora.
   - Opção C: usar F11 como fonte primária do responsável e o mapa à mão como exceção (como o v1 faz).
   - Recomendação: A. Não perde o dado já mapeado e não contraria a D13; a decisão de usar fica para quando o mapa à mão for validado.
2. **Forma real da fonte.** Confirmar na companhia: é consulta ao ADX (qual tabela e quais colunas) ou export do CMDB? O OpenAPI exposto vem como arquivo, URL ou não vem? Recomendação: manter `openapi_ref` opaco e `fetch_openapi` como segunda operação, para a implementação resolver como for.
3. **Nome do componente entre as fontes.** O v1 assume que `component` (F11) é igual ao `service` do Dynatrace e ao `configuration_item` do ServiceNow. Se na companhia forem identificadores diferentes (por exemplo, id do CI contra nome do serviço), falta uma tabela de equivalência. Recomendação: perguntar a quem mantém o CMDB antes de implementar F12 e F13; se divergirem, a equivalência vai para `reference/` (como o mapa de domínios).
4. **Produção versus ambiente vazio.** O v1 trata vazio como produção. Se o CMDB real tiver ambiente sempre preenchido, a regra some; se tiver ambientes com outros nomes, a lista do núcleo precisa deles. Recomendação: manter a regra do v1 e alertar quando aparecer valor de ambiente fora da lista conhecida.
5. **Envelope de coleta e operações.** O envelope (`records`, `rejected_*`) vale para F11 a F14, e o README ainda não define um comum a todas as fontes. Recomendação: mover o envelope para o `contracts/README.md` quando o item "forma de comunicação" da spec for decidido.
6. **Confiança no registro do v1.** A issue #20 diz que o grau de confiança de cada contrato fica em `docs/arquitetura.md` do v1, mas essa seção não existe lá. Este contrato assume confiança baixa em tudo o que vem da "Fonte real".

## Origem

- `sentinela-opf-v1/sentinela/interno/fontes.py`: `Componente` (campos e obrigatoriedade), `ParametrosCatalogoInterno` (ambientes de produção), `ColetorCatalogoInterno.gravar` (normalização de rota, método e versão).
- `sentinela-opf-v1/sentinela/interno/base.py`: `rota_de`, `api_da_rota`, leitura do CSV (BOM, separador, datas, arquivo mais recente, linhas não entendidas).
- `sentinela-opf-v1/docs/arquitetura.md`, seção "Fontes internas" (catálogo interno, backoffice unificado, o componente como chave) e seção "Domínios e responsáveis".
- `sentinela-opf-v1` issues #20 (decisões de 23/11/2026) e #55 (marca opcional, BU e hierarquia).
- `sentinela-opf/docs/spec.md`: D3, D11, D13.
- A forma real (ADX REST) é inferência deste contrato, sem fonte nos repositórios.
