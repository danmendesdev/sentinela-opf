# F7: Certificações e publicações de API

Situação: ativa

## Resumo

O Open Finance Brasil exige que cada participante **certifique** cada versão de API por marcos (M.50, M.100, A1, A2...) e **publique** a versão em produção em um prazo (e dentro de um horário). O item 2.2 I do Manual de Monitoramento cobra os marcos intermediários da certificação e a publicação das versões de API.

Este contrato é o **"interpretar"** do painel **"Painel Geral de Certificações"** do QuickSight: lê os CSVs que o `QS-obter-quicksight.md` exportou e devolve, **por tabela do painel**, as certificações e publicações do Dream Bank, uma linha por certificação (e marco), mais os totais do ecossistema por certificação (conglomerados avaliados e conformes). O núcleo decide o que vira incidente, aviso e prévia (ver "Semântica", fim).

O painel tem **uma aba por frente** (ex.: `Certificação - API de Empréstimos`, `Certificação - CIBA`, `Publicação - Pagamentos Automáticos 9.9`). Cada aba tem um ou mais visuais de tabela, todos com a coluna `Conglomerado` e uma linha por conglomerado. Um visual traz um destes três tipos de coluna:

- **execução** (`execution`): pares `(marco)` e `(hoje)` por marco, com `Conforme`, `Não Conforme` ou `N/A`;
- **publicação** (`publication`): `Publicado`, `Aguardando publicação` ou `N/A`;
- **conformidade da publicação** (`publication_compliance`): `Conforme` ou `Não Conforme`, com o motivo (ex.: `Não Conforme - Antes das 19h`).

## Forma da fonte

Dashboard `Painel Geral de Certificações`, exportado pelo QS-obter (CSV por visual). Os nomes de coluna são comparados em minúsculas com os espaços das pontas apagados, **sem acento** nas comparações de texto (`normalizar`: sem acento, minúsculas, espaços juntos).

**Os visuais são achados pelas colunas, não pelo título.** Mas duas informações vêm da **aba** e do **título do visual** e entram na leitura: o nome da frente (da aba) e, quando a coluna não diz, o nome da API (do título). O contrato **recebe** aba e título nos metadados do visual (`export.json`, `tab` e `title` do `visual_entry`); sem eles, o nome da certificação cai no nome da frente.

### Que visual é uma tabela de certificação

Um visual é lido quando:

1. tem a coluna `conglomerado`;
2. **não** tem coluna de detalhe (`test_name`, `modulo`, `modulos`, comparadas sem acento); essas são as tabelas analíticas, que ficam de fora;
3. tem pelo menos uma coluna de execução, publicação ou conformidade (abaixo).

Tabela sem nenhuma certificação reconhecida: **não** é erro; é ignorada (ex.: o KPI `Quantidade de Conglomerados que passaram`, a tabela analítica, a data de ingestão).

**CSV sem cabeçalho:** visual cujo CSV veio sem primeira linha de cabeçalho **e** cujo título bate com `status|acompanhamento (de) execução|publicação` ou `publicação...`: leitura com erro `csv_without_header` (texto `o CSV veio sem cabeçalho`); a tabela fica com o erro e o núcleo mantém o que tinha.

### Colunas de execução

Reconhecidas pelo **sufixo** do nome original (depois de juntar os espaços):

| Sufixo | Papel |
|---|---|
| `(marco)` ou `(marco dd/mm/aaaa)` | `marco`: a situação **no dia do marco**; a data, quando vem entre parênteses, é a data do marco. |
| `(hoje)`, `(situação do marco hoje)` ou ` - hoje` | `hoje`: a situação **hoje**. |

O **marco** (`milestone`) sai do texto antes do sufixo: `M100`, `M.100`, `m 100`, `M.A`, `A1`, `A2`, `A3` (sem diferença de caixa); `M<n>` vira `M.<n>`; `A<n>` fica `A<n>`. O que resta, sem o prefixo `Status` (ou o erro de digitação `Statua`), é o **texto da certificação** (`Contas (personal) v1.1.0`); vazio quando a coluna é só `Status M100 (marco)`.

Uma certificação de execução existe quando há a coluna `hoje`; a coluna `marco` é opcional (se faltar, `milestone_status` fica nulo).

Exemplos de cabeçalho (fictícios): `Status M100 (marco)` + `Status M100 (hoje)`; `Marco A1 (marco 23/09/2026)` + `Marco A1 (situação do marco hoje)`; `Contas (personal) v1.1.0 m100 (marco)` + `Contas (personal)  v1.1.0 m100 (hoje)` (note o espaço duplo).

Colunas de testes (opcionais; só na execução; valores somados nas linhas do Dream Bank):

| Coluna (reconhecida por trecho do nome sem acento) | Campo |
|---|---|
| contém `teste` e `necessari` | `tests_required` |
| contém `teste` e `sucesso` | `tests_success` |
| contém `teste` e `falha` | `tests_failure` |
| contém `teste` e `nunca` | `tests_never_run` |

### Colunas de publicação e de conformidade

Entre as colunas que **não** são de execução, que **não** estão em `IDENTIDADE` (`conglomerado`, `marca`, `org_id`, `orgid`, `instituicao`, `cong_parent_name`, `authorisation server code`), **não** têm data (`data`, `hora`, `dt` como palavra, ou prefixo `dt_`), **não** contêm `teste` e **não** começam por `qtd`:

- contém `conformidade` no nome: coluna de **conformidade da publicação**;
- senão, é de **publicação** quando o nome contém `publica`, **ou** o título do visual contém `publica`, **ou** todos os valores não vazios da coluna estão em `{publicado, aguardando publicacao, nao publicado, n/a}` (e há pelo menos um que não é `n/a`).

O nome da publicação (`certification`): o nome original da coluna sem o prefixo `Publicação [de|da|do] [API]` (`Publicação API v2.6.0` vira `v2.6.0`; `Publicação de Contas v2.5.1`, `Contas v2.5.1`; só `Publicação`, vazio). Com **uma** só coluna de publicação e um título do tipo `STATUS DE PUBLICAÇÃO DA API <nome>`, o nome do título vale quando contém o nome da coluna. Vazio: o nome da frente. A coluna de conformidade herda o nome da publicação quando é uma só; senão, o nome da frente.

### Valores (`status` do painel para o campo `status`)

Comparados com `normalizar`.

| Tipo | Texto do painel | `status` |
|---|---|---|
| execução | vazio ou `n/a` | `not_applicable` |
| execução | `conforme` | `compliant` |
| execução | começa por `nao conforme` | `non_compliant` |
| publicação | vazio ou `n/a` | `not_applicable` |
| publicação | `publicado` | `compliant` |
| publicação | começa por `aguardando` ou `nao publicado` | `pending` |
| conformidade | vazio ou `n/a` | `not_applicable` |
| conformidade | começa por `conforme` | `compliant` |
| conformidade | começa por `nao conforme` | `non_compliant` |

Valor fora da tabela (`Em análise`, por exemplo): a **linha** não é entendida (`rows_not_understood`), não a tabela.

## Entrada

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Pasta de exportação (`export_root`) do QS-obter. |
| dashboard_name | string | não | Padrão `Painel Geral de Certificações`. Comparação **exata** com `name`, entre os `visible = true`. |
| groups | list&lt;string&gt; | sim | Os nomes do Dream Bank no painel (um ou mais conglomerados; `min 1`). Comparação com `normalizar`. |

Credenciais: nenhuma.

## Operações

### `read_certifications`

Entrada: `source_address`, `dashboard_name`, `groups`. Saída: `certification_reading`. Passos:

1. Achar o dashboard (regra do F4). Nenhum: `dashboard_not_found`. Sem visual exportado: `dashboard_not_exported`. Dashboard exportado sem nenhuma tabela de certificação reconhecida **não** é erro: `status = read` com `tables` vazia (alerta de vigilância).
2. Para **cada visual** exportado, na ordem da tela, ler a tabela (abaixo). Erro de arquivo de um visual (`file_unreadable`) fica **na tabela**, sem impedir as outras.
3. Distinguir rótulos repetidos (abaixo).
4. Ler as referências por aba: o visual com a coluna `dt_max_referencia` (o painel chama `Data ingestão de dados`); a `dt_max_referencia` da **primeira linha** vira a referência da aba (várias na mesma aba: a mais recente).

#### Ler a tabela

1. Reconhecer as colunas (seção anterior). Nenhuma: a tabela é ignorada.
2. Para cada coluna reconhecida:
   1. Para **todas** as linhas (qualquer conglomerado com nome não vazio) com valor entendido, guardar a **pior** situação por conglomerado (`non_compliant` 3, `pending` 2, `compliant` 1, `not_applicable` 0); isso dá os totais do ecossistema: `ecosystem_evaluated` = conglomerados com situação diferente de `not_applicable`; `ecosystem_compliant` = os `compliant`.
   2. Entre as linhas do Dream Bank (`conglomerado` em `groups`): valor não entendido soma em `rows_not_understood`; entre as entendidas, a **pior** situação vira `status`; `panel_text` = o texto original do painel na linha da pior (ex.: `Não Conforme - Antes das 19h`, como veio).
   3. Sem nenhuma linha entendida do Dream Bank: a certificação **não** sai.
   4. `milestone_status` (execução com coluna `marco`): a pior situação da coluna `marco` nas linhas do Dream Bank com valor entendido.
   5. Testes (execução): a soma da coluna em **todas** as linhas do Dream Bank entendidas (nulo se não há coluna ou valor).
   6. `rows` = nº de linhas entendidas do Dream Bank; `rows_pending` = as que são `non_compliant` ou `pending`.

#### Rótulos repetidos

O núcleo guarda uma detecção por chave. Dois resultados do mesmo `kind` com o mesmo `label` (normalizado) ganham sufixo ` (2)`, ` (3)`... **na ordem em que aparecem** (`certification` leva o sufixo).

## Normalização

- **Data:** `data_iso` (do F4): `dd/mm/aaaa` ou `aaaa-mm-dd`. A data do marco sai do texto entre parênteses (`marco 23/09/2026`). Data inválida: nula.
- **Frente (`front`):** a aba sem o prefixo `Certificação -` ou `Publicação -` (com ou sem espaços ao redor do hífen); sem prefixo, a aba toda. `Certificação - API de Empréstimos` vira `API de Empréstimos`; `Publicação - Pagamentos Automáticos 9.9`, `Pagamentos Automáticos 9.9`.
- **Nome da API pelo título:** título `STATUS DE EXECUÇÃO POR CERTIFICAÇÃOAPI de Empréstimos v9.1.0` (o título do painel **cola** `CERTIFICAÇÃO` e `API`) ou `ACOMPANHAMENTO DE EXECUÇÃO POR CERTIFICAÇÃO...`: o resto, **se** começa por `API` (sem diferença de caixa), é o nome da API; senão, nulo.
- **Nome da certificação de execução:** o texto da coluna quando ele existe e **não** está contido no nome da frente; senão, o nome pelo título; senão, a frente.
- **Rótulo (`label`) da certificação:** nome_base + ` · ` + marco (`M.100`). `nome_base` = `front` quando o nome da certificação está vazio, é igual à frente ou é só uma versão (`v1.1.0`) que já consta na frente; o nome da certificação quando um contém o outro; `front + " " + nome` quando é só uma versão (`v2.7`) que não consta na frente; senão `front · nome`. Ex.: `API de Empréstimos v9.1.0 · M.100`; `Contas e Cartão de Crédito · Contas v2.5.0 · M.50`; `Dados Cadastrais`.
- **Linha do Dream Bank:** `conglomerado` normalizado dentro de `groups` normalizados.
- **Pior situação:** ordem `non_compliant` > `pending` > `compliant` > `not_applicable`.

## Saída

`certification_reading`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| status | enum | sim | `read` ou `error` (erro do dashboard). |
| error_code | enum | não | `dashboard_not_found`, `dashboard_not_exported`, `file_unreadable`. |
| error_text | string | não | Em português (abaixo). |
| dashboard_id | string | não | |
| tables | list&lt;certification_table&gt; | sim | Vazia com erro. |
| references | map&lt;string, date&gt; | sim | Aba para `reference_date`. |

`certification_table` (um visual lido):

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| visual_id, tab, title | string | sim | Do visual. |
| exported_at | datetime | não | |
| status | enum | sim | `read` ou `error`. |
| error_code | enum | não | `csv_without_header` ou `file_unreadable`. |
| error_text | string | não | `o CSV veio sem cabeçalho`; ou o texto da exceção limpo (`clean`, 300). |
| rows_in_table | integer | sim | Linhas do CSV. |
| rows_group | integer | sim | Linhas do Dream Bank. |
| rows_not_understood | integer | sim | |
| certifications | list&lt;certification&gt; | sim | |

`certification`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| kind | enum | sim | `execution`, `publication`, `publication_compliance`. |
| front | string | sim | |
| certification | string | sim | Nome (com o sufixo `(n)` quando repetido). |
| milestone | string | não | `M.100`, `A1`; só na execução. |
| milestone_date | date | não | Só na execução, quando o painel traz. |
| status | enum | sim | `compliant`, `non_compliant`, `pending`, `not_applicable`. |
| milestone_status | enum | não | Só na execução com coluna `marco`. |
| panel_text | string | não | Texto original da pior linha. |
| tests_required, tests_success, tests_failure, tests_never_run | integer | não | Só na execução. |
| rows | integer | sim | |
| rows_pending | integer | sim | |
| ecosystem_evaluated | integer | sim | |
| ecosystem_compliant | integer | sim | |
| label | string | sim | Ver "Normalização". |

Textos de `error_text`: `o dashboard "<dashboard_name>" ainda não apareceu na lista do QuickSight`; `o dashboard "<dashboard_name>" ainda não foi exportado pelo QuickSight`.

Quando **nenhuma** aba traz o conglomerado do Dream Bank, a saída é `read` com tabelas vazias; é alerta de vigilância, não erro.

## Semântica e armadilhas conhecidas

- **Do ecossistema ficam só os totais por certificação, nunca o nome de outra instituição.** O contrato lê todas as linhas para contar `ecosystem_evaluated` e `ecosystem_compliant`, e **nunca** devolve o nome de outro conglomerado. **Armadilha:** uma tabela com a coluna `Instituição` ou `Marca` traz nomes; elas não saem.
- **Linha do mesmo conglomerado repetida** (ex.: uma por marca): vale a **pior** situação (`non_compliant` > `pending` > `compliant`). Uma linha `N/A` ao lado de uma `Conforme` fica `compliant`.
- **A coluna `(marco)` vem sempre preenchida.** Todo marco listado já passou: a situação no marco (`milestone_status`) é o que aconteceu naquele dia; a de `hoje` é a atual. Um marco com `milestone_date` no futuro tem `milestone_status` preenchido (a situação do momento).
- **Tabelas que não são de certificação ficam de fora** sem erro (KPI, analítico, ingestão); só a ingestão é lida para `references`.
- **Tabela de teste de uma frente sem o Dream Bank** (`sem_dream`): lida, sem certificações, `rows_group = 0`; não é erro.
- **Colunas com texto da API entre parênteses** (`Contas (personal) v1.1.0`): o parêntese faz parte do nome; o sufixo `(marco)` ou `(hoje)` é o último.
- **O painel pode ter 50 conglomerados ou mais por tabela;** o volume é o da tabela inteira, não só do Dream Bank.
- **O que é do núcleo, não do contrato** (v1):
  - Qual certificação **vira incidente** (`vencida`): execução `non_compliant` ou `pending` hoje, **sem** `milestone_date` ou com `milestone_date` até hoje; com `milestone_date` no futuro, só aviso (`dias_aviso` = 30); publicação `pending`; conformidade `non_compliant`. Item `2.2 I`.
  - Tipos de incidente: `certificacao_nao_conforme`, `publicacao_pendente`, `publicacao_nao_conforme`.
  - A prévia do 2.2 I (F6).
  - Cada tabela substitui a leitura anterior dela; a tabela com erro mantém as certificações e os incidentes de antes.

## Vigilância em produção

- **Schema:** `certification_reading` e cada `certification` válidos; `status` e `kind` nos enums; `rows >= 1`; `rows_pending <= rows`; `ecosystem_compliant <= ecosystem_evaluated`.
- **Invariantes:**
  - Nenhum nome de outro conglomerado em campo algum (confere contra uma lista de nomes vistos no ecossistema, na homologação, com massa fictícia).
  - `label` único por `(kind)` na leitura (os repetidos têm sufixo).
  - `milestone` só em `execution`; `tests_*` só em `execution`.
  - `milestone_status` é nulo ou um enum; `milestone_date` válida quando existe.
  - `references` não está no futuro.
- **Volume:**
  - O número de tabelas com certificações só pode **cair** se o painel perdeu abas; queda de 30% entre leituras é alerta.
  - `rows_not_understood > 0` em mais de 5% das linhas do Dream Bank é suspeito (valor novo no painel).
  - **Zero certificações do Dream Bank com o painel exportado** é alerta (nome do conglomerado mudou ou todas as tabelas viraram `csv_without_header`).
  - `csv_without_header` por 2 coletas seguidas é alerta.

## Conformidade

Fonte simulada: pasta de exportação fictícia com `inventory.json`, `export.json` (com `tab` e `title` por visual) e os CSVs. Dream Bank = `CONGLOMERADO FICTÍCIO DREAM`; `OUTRO CONGLOMERADO FICTÍCIO` e `TERCEIRO CONGLOMERADO FICTÍCIO`. `groups = ["CONGLOMERADO FICTÍCIO DREAM"]`.

| Cenário | Fonte simulada | Saída esperada |
|---|---|---|
| **C1.** Execução pareada | Aba `Certificação - API de Empréstimos`, título `STATUS DE EXECUÇÃO POR CERTIFICAÇÃOAPI de Empréstimos v9.1.0`, `Conglomerado,Testes Necessários,Testes com Sucesso,Testes com Falha,Testes Nunca Executados,Status M100 (marco),Status M100 (hoje)`; Dream `8,6,2,0,Não Conforme,Não Conforme`, Outro `8,8,0,0,Não Conforme,Conforme`, Terceiro `8,0,0,8,N/A,N/A` | 1 `execution`: `label = API de Empréstimos v9.1.0 · M.100`, `status = non_compliant`, `milestone_status = non_compliant`, `tests_required = 8`, `tests_success = 6`, `tests_failure = 2`, `tests_never_run = 0`; `rows = 1`, `rows_pending = 1`; `ecosystem_evaluated = 2`, `ecosystem_compliant = 1` (o Terceiro é `N/A`) |
| **C2.** Marcos A1 a A3 com data | Aba `Certificação - CIBA`, colunas `Marco A1 (marco 23/09/2026)`, `Marco A1 (situação do marco hoje)`, idem A2 (`10/12/2026`) e A3 (`01/03/2027`); Dream `Não Conforme,Conforme,Não Conforme,Não Conforme,Não Conforme,Não Conforme` | 3 `execution`: A1 (`milestone_date = 2026-09-23`, `status = compliant`, `milestone_status = non_compliant`), A2 (`2026-12-10`, `non_compliant`), A3 (`2027-03-01`, `non_compliant`); os rótulos `CIBA · A1`, `CIBA · A2`, `CIBA · A3` |
| **C3.** Publicação com conformidade | Aba `Certificação - API de Empréstimos`, título `STATUS DE PUBLICAÇÃO DA API v9.1`, `Marca,Conglomerado,Publicação API v9.1.0,Data /Hora,Conformidade da Publicação`; Dream `Publicado` com `Não Conforme - Antes das 19h` (marca Um), Dream `Publicado` com `Conforme` (marca Dois), Outro `Aguardando publicação,,N/A` | 1 `publication` (`compliant`, `rows = 2`, `ecosystem_evaluated = 2`, `ecosystem_compliant = 1`) e 1 `publication_compliance` (`non_compliant`, `panel_text = "Não Conforme - Antes das 19h"`, `rows = 2`, `rows_pending = 1`); nenhum campo traz `Marca Fictícia Um` |
| **C4.** Publicação com duas colunas e linha repetida | Aba `Certificação -Todas as APIs Dados Abertos`, título `Publicação API Contas v1.1.0`; colunas `Contas (Accounts Personal) v1.1.0` e `... Business) v1.1.0`; Dream `Aguardando publicação,N/A`, Dream `N/A,N/A`, Outro `Publicado,Publicado` | 2 `publication`: `Personal` com `status = pending` (a pior das 2 linhas), `Business` com `status = not_applicable` (`N/A` conta como linha entendida) |
| **C5.** CSV sem cabeçalho | Aba `Certificação - Pagamentos V9.9`, título `STATUS DE EXECUÇÃO POR CERTIFICAÇÃO (Reexecução)Pix Fictício`, CSV começando por linha vazia | Tabela com `error_code = csv_without_header`, `error_text = o CSV veio sem cabeçalho`; as demais tabelas lidas |
| **C6.** Painel sem o Dream Bank | Tabela com colunas de execução e só `OUTRO CONGLOMERADO FICTÍCIO` | Tabela lida, `certifications = []`, `rows_group = 0`, sem erro |
| **C7.** Tabela analítica e KPI ficam de fora | `Conglomerado,test_name,Status`; `Quantidade\n50` | Ignorados, sem erro; nenhuma certificação |
| **C8.** Valor novo no painel | Execução com Dream `Em análise` | `rows_not_understood = 1`; a certificação não sai (sem linha entendida) |
| **C9.** Cabeçalho com grafias diferentes | `status m100(hoje)`, `statua m.100 (marco)`, `Contas (personal)  v1.1.0 m100 (hoje)` | Pares de marco `M.100` achados; `Contas (personal) v1.1.0` como texto da certificação |
| **C10.** Referência da base | Visual `dt_max_referencia` com `2026-11-16 00:00:00` na aba `Certificação - API de Empréstimos` | `references["Certificação - API de Empréstimos"] = 2026-11-16` |
| **C11.** Rótulos repetidos | Duas tabelas da mesma aba com a mesma certificação de execução `M.100` | O segundo rótulo ganha ` (2)` |
| **C12.** Dashboard ausente | Inventário sem o painel | `status = error`, `dashboard_not_found`, `tables = []` |

## Para validar

- [ ] **Aba e título fora do "achado pelas colunas".** O princípio é achar o visual por colunas, mas a frente (da aba) e o nome da API (do título) só existem nos metadados. Opções: (a) o `visual_entry` do QS-obter carrega `tab` e `title` e este contrato os usa (esta proposta; o `export.json` já traz os dois); (b) o contrato lê só colunas e o nome da certificação vira o texto da coluna. **Recomendação: (a)**, porque várias tabelas não trazem o nome da API nas colunas; custo: uma mudança de título do autor muda o rótulo (e a chave do incidente no núcleo).
- [ ] **Rótulo como chave do incidente.** O núcleo (v1) usa o rótulo para a chave do incidente. Uma mudança do autor do painel no título, na aba ou no nome da coluna **cria um problema novo** e deixa o antigo órfão. Opções: (a) assim, e a vigilância alerta mudança de rótulo entre leituras; (b) o contrato devolve uma `key` estável (hash de `kind`, `front`, `milestone` e o texto da coluna). **Recomendação: (a)** no início, para não congelar uma identidade antes de ver o painel em produção.
- [ ] **Divergência com o app do Caetano.** O `openfinance-incident-intelligence` não lê o painel de certificações (só importa indicadores por CSV ou JSON, sem esquema), e `docs/dominio/` trata certificação como assunto de chamado, não de painel. **Nada a reconciliar no contrato;** a decisão de usar o painel como fonte da certificação segue o v1 (D12: a numeração do Manual, item 2.2 I).
- [ ] **Tabelas fora do escopo atual.** O painel ainda tem as tabelas analíticas (`test_name`, módulos), que dariam o **motivo** do teste que falhou. Ficam de fora (traz identificador de teste e pode trazer dado de outro participante). **Recomendação:** não ler agora; se o 2.2 I pedir o detalhe, abrir contrato novo.
- [ ] **O que a "Certificação - Pagamentos V5.0.0" e as frentes novas trazem.** O v1 leu o painel de 17/11/2026; frentes novas (outras APIs) entram sozinhas se seguirem o mesmo molde. **Recomendação:** a conformidade (C1 a C12) roda com um CSV por tipo de tabela; cada frente nova que quebrar vira cenário novo, sem mudar o contrato.
- [ ] **Marco no futuro e aviso.** O limite de 30 dias (`dias_aviso`) é do núcleo, mas o contrato devolve `milestone_date`; se o painel passar a não trazer a data, o aviso some. Opções: (a) aceitar; (b) vigilância alerta quando `milestone_date` for nula em mais de 50% das execuções. **Recomendação: (b)**.

## Origem

- `sentinela-opf-v1/docs/arquitetura.md` (seção Certificações: "Painel", "Tabelas lidas", "Incidente", "Rótulos").
- `sentinela-opf-v1/sentinela/certificacoes/coletor.py`: `PAINEL`, `IDENTIDADE`, `DETALHE`, `VALORES_PUBLICACAO`, `RE_SUFIXO`, `RE_MARCO`, `RE_STATUS`, `RE_TITULO_EXECUCAO`, `RE_TABELA`, `RE_FRENTE`, `RE_PUBLICACAO`, `RE_TITULO_PUBLICACAO`, `RE_SO_VERSAO`, `RE_DATA`, `RE_COLUNA_DE_DATA`, `frente_da_aba`, `api_do_titulo`, `separar_coluna`, `nome_da_publicacao`, `publicacao_do_titulo`, `rotulo`, `situacao_da_execucao`, `situacao_da_publicacao`, `situacao_da_conformidade`, `tabela_de_certificacao`, `colunas_da_tabela`, `_contagens`, `ler_tabela`, `distinguir_rotulos`, `referencias_por_aba`, `vencida`, `ParametrosCertificacoes`.
- `sentinela-opf-v1/sentinela/quicksight/leitura.py`: `normalizar`, `data_iso`, `inteiro`, `iterar_linhas`, `visuais_exportados`.
- `sentinela-opf-v1/tests/test_certificacoes.py`: massa fictícia (`EXEC_EMP`, `EXEC_CIBA`, `PUB_EMP`, `PUB_ABERTOS`, `EXEC_ABERTOS`, `SEM_CABECALHO`, `SEM_DREAM`, `PAG_AUTO`, `KPI`, `ANALITICO`, `INGESTAO`) e os testes de `separar_coluna`, `ler_tabela` e `vencida`.
- `openfinance-incident-intelligence/docs/dominio/` (o que o app do Caetano diz de certificação).
- `sentinela-opf/docs/spec.md`: D3, D12, seção 5.
