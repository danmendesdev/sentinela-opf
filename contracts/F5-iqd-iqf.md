# F5: IQD, IQF e tickets do MQD

Situação: ativa

## Resumo

O MQD (Motor de Qualidade de Dados) mede a qualidade dos dados que o Dream Bank envia. O Manual de Monitoramento (item 2.5) cobra duas metas:

- **IQD** (Índice de Qualidade de Dados): índice mensal por instituição participante, meta de 95%;
- **IQF** (Índice de Qualidade da Família): índice mensal por família de APIs, meta de 95%, composto por três índices: **IR** (resolução), **IC** (confiabilidade) e **IA** (abrangência).

Este contrato é o **"interpretar"** do painel **"Motor de Qualidade de Dados"** do QuickSight: lê os CSVs que o `QS-obter-quicksight.md` exportou e devolve **quatro leituras**, uma por visual:

1. `iqd`: o IQD mensal de **cada instituição do ecossistema** (aba IQD), com o enquadramento do painel;
2. `iqf`: o IQF por família de APIs e instituição, com IR, IC, IA, requisições e tickets do mês (aba IQD);
3. `official`: o IQD e o status do conglomerado nos últimos meses (aba IQD Desconformidade 95%), que o núcleo confere com o `iqd`;
4. `tickets`: os tickets do MQD (aba Tickets MQD), que o núcleo confere com os chamados do Service Desk.

A saída é **dado tipado** (D3). O núcleo calcula a posição da instituição no mês, a mediana e a contagem do ecossistema, o incidente "IQF abaixo da meta" por família, o sinal de risco do IQD e a prévia do 2.5.

## Forma da fonte

Dashboard `Motor de Qualidade de Dados`, exportado pelo QS-obter (CSV por visual). Os nomes de coluna são comparados **em minúsculas, com os espaços das pontas apagados**; abaixo vão em minúsculas, e o original aparece quando difere.

**O visual é achado pelas colunas, nunca pelo título nem pela aba.** O autor do painel muda título e aba sem aviso; as colunas mudam menos. A aba é devolvida só como informação.

### Visual `iqd`: IQD mensal por instituição

Colunas exigidas: as cinco abaixo. Há **outro** visual "IQD por Instituição participante" que soma os meses (colunas `legal_entity_name`, `IQD`); ele não tem as cinco e **não** pode ser lido como o mensal.

| Coluna do CSV (original) | Campo de saída | Obrigatória | Observação |
|---|---|---|---|
| `conglomerado` (`Conglomerado`) | `group` | sim (coluna) | Se a célula vem vazia, vale o nome da instituição. |
| `instituição participante` (`Instituição Participante`) | `institution` | sim | Chave da linha, junto com o mês. |
| `enquadramento` (`Enquadramento`) | `compliant` | sim (coluna) | `CONFORME` ou `NÃO CONFORME`; célula vazia ou outro texto: decide a meta. |
| `data do cálculo` (`Data do Cálculo`) | `month` | sim | Data do 1º dia do mês; vira `aaaa-mm`. |
| `iqd` (`IQD`) | `iqd` | sim | **Fração de 0 a 1** no painel; sai de 0 a 100. |

### Visual `iqf`: IQF por família de APIs

Candidatos: visuais que têm uma coluna terminada em `(iqf)` (depois de normalizar o espaço antes do parêntese). Entre eles, o que tem as colunas abaixo exigidas.

| Coluna do CSV (original) | Campo de saída | Obrigatória | Observação |
|---|---|---|---|
| `instituição participante` | `institution` | sim | Só entram as instituições pedidas na entrada. |
| `famílias de apis` (`Famílias de APIs`) | `api_family` | sim | |
| `enquadramento` | `compliant` | sim (coluna) | Como no `iqd`. |
| `ticket_date` | `month` | sim | O nome é do painel, e traz o mês. |
| coluna que termina em `(iqf)` (`Índice de Qualidade da Familia(IQF)`) | `iqf` | sim | Fração; sai de 0 a 100. |
| coluna que termina em `(ir)` (`Índice de Resolução (IR)`) | `ir` | não | Fração; nulo se a coluna não existe ou a célula vem vazia. |
| coluna que termina em `(ic)` (`Índice de Confiabilidade (IC)`) | `ic` | não | Idem. |
| coluna que termina em `(ia)` (`Índice de  Abrangência (IA)`, com **dois** espaços) | `ia` | não | Idem. |
| `quantidade de requisições` | `requests` | não | Inteiro. |
| `quantidade de requisições com erro` | `requests_with_error` | não | Inteiro. |
| `tickets abertos` | `tickets_opened` | não | Inteiro. |
| `tickets encerrados` | `tickets_closed` | não | Inteiro. |

Outro visual da aba "IQD Desconformidade 95%" tem o IQF **por conglomerado** (colunas `conglomerado participante`, `famílias de apis`, `ticket_date`, índice); falta `instituição participante` e `enquadramento`, então não casa e **não é lido**.

### Visual `official`: IQD e status do conglomerado

| Coluna do CSV (original) | Campo de saída | Obrigatória | Observação |
|---|---|---|---|
| `conglomerado` | `group` | sim | Só entra a linha do conglomerado pedido. |
| `mês apuração` (`Mês Apuração`) | `month` | sim | |
| `iqd` | `iqd` | sim (coluna) | Fração; célula vazia: nulo. |
| `status` (`Status`) | `compliant` | sim (coluna) | `CONFORME` ou `NÃO CONFORME`. |

### Visual `tickets`: detalhes dos tickets do MQD

Colunas exigidas: `nr. ticket`, `status`, `data de solicitação`. Preferidas (desempate): `status sla`, `data de encerramento`, `prazo de sla`.

| Coluna do CSV (original) | Campo de saída | Obrigatória | Observação |
|---|---|---|---|
| `nr. ticket` (`Nr. Ticket`) | `ticket_number` | sim | Só os dígitos; sem dígito, a linha não é entendida. |
| `status` | `status` | sim (coluna) | Texto do Service Desk (ex.: `ATENDIMENTO ENCERRADO`). |
| `data de solicitação` | `opened_on` | sim (coluna) | |
| `data de encerramento` | `closed_on` | não | Vazio: nulo. |
| `prazo de sla` | `sla_due_on` | não | |
| `status sla` | `sla_status` | não | `Dentro do SLA`, `Fora do SLA`. |
| `categoria` | `category` | não | |
| `categoria de terceiro nível` | `third_level_category` | não | |

**Ficam de fora, sempre:** `nome (requisitante)`, `usuário solicitante`, `título`, `descrição`, `solução`, `subcategoria` e qualquer coluna de pessoa ou texto livre. O contrato lê só as colunas da tabela; o teste de conformidade confere que nenhum valor delas aparece na saída.

**Abas não lidas:** Qualidade do Participante (dados antigos, escala anterior), taxa de sucesso diária por família (só existe nela) e as abas Qualidade de Dados e Operação (sem período, ou do ecossistema inteiro).

## Entrada

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Pasta de exportação (`export_root`) do QS-obter. Na homologação, uma pasta fictícia. |
| dashboard_name | string | não | Padrão `Motor de Qualidade de Dados`. Comparação **exata** com o `name` do `inventory.json`, entre os `visible = true`. |
| group | string | sim | Como o painel escreve o conglomerado do Dream Bank (ex.: `CONGLOMERADO FICTÍCIO S.A.`). Comparação sem diferença de caixa, acento ou espaço duplicado. |
| target | decimal | não | Meta em %, de 0 (exclusive) a 100. Padrão 95. Só decide o `compliant` quando o painel vem sem enquadramento. |

Credenciais: nenhuma.

## Operações

### `read_quality`

Entrada: `source_address`, `dashboard_name`, `group`, `target`. Saída: `quality_reading`. Passos:

1. Achar o dashboard (mesma regra do F4: `visible = true`, `name` exato, o de `last_export_at` mais recente). Nenhum: erro `dashboard_not_found` **nos quatro indicadores**. Sem visual `exported` com arquivo: `dashboard_not_exported`.
2. Ler os quatro indicadores **nesta ordem**, cada um independente do erro dos outros, **exceto** `iqf`, que depende do `iqd` (as instituições do conglomerado saem dele):
   1. `iqd`: achar o visual; ler as linhas (ver "Normalização"); a última linha de cada `(month, institution)` vence. Nenhuma linha do conglomerado pedido: erro `group_not_found` (texto `o conglomerado "<group>" não aparece no IQD por instituição`).
   2. `iqf`: `institutions` = as instituições do `group` no `iqd` (distintas). Vazio: erro `institutions_unknown`. Achar o visual; só entram as linhas de `institutions`; a última linha de cada `(month, institution, api_family)` vence. Sem linhas **e** sem linha não entendida: erro `group_not_found_in_families`.
   3. `official`: só as linhas do `group`; a última de cada `month` vence.
   4. `tickets`: todas as linhas; a última de cada `ticket_number` vence.

O contrato **não** apaga nem substitui nada: devolve as linhas e o período (`period_start`, `period_end`) que o CSV cobre. O núcleo decide o que fazer com os meses anteriores (v1: o CSV vale para os meses que cobre, e os anteriores ficam).

## Normalização

- **Número, inteiro, data:** as mesmas regras do F4 (`QS-obter` e `leitura.py` do v1): vírgula ou ponto decimal, `%` removido, data `aaaa-m-d` ou `d/m/aaaa`, hora ignorada.
- **Mês:** `mes_iso` = data válida, cortada em `aaaa-mm`. `"2026-10-01 00:00:00"` vira `2026-10`. Texto que não é data: nulo (linha não entendida).
- **Fração para percentual:** `iqd = arredondar(valor * 100, 4)`. O painel arredonda e às vezes passa um pouco de 1; **vale de 0 a 1,01**. Fora disso (`5.1`, `-0.2`), erro do indicador `value_out_of_range` com o texto `valor fora de 0 a 1 na coluna "<coluna>": o formato do painel mudou?`, **sem nenhuma linha** (o visual somado do IQD, `5.1`, é o caso real). Vazio: nulo, não erro. **Armadilha:** o `iqd` de `1.0099` sai 100.99 (acima de 100); o contrato não trunca, e a vigilância sinaliza.
- **Enquadramento (`compliant`):** compara sem acento e caixa e com os espaços juntos. `CONFORME`: verdadeiro. `NÃO CONFORME` ou `NAO CONFORME`: falso. Qualquer outra coisa, inclusive vazio: `iqd >= target` (ou `iqf >= target`). **Vale o enquadramento do painel**, mesmo que o número diga o contrário (95,0 `NÃO CONFORME` fica falso).
- **Instituição e conglomerado:** comparação por `casefold` com os espaços juntos; o valor devolvido é o **do CSV**, sem normalizar.
- **Ticket:** `opened` (`is_open`) = `closed_on` é nulo **e** o `status` **não** contém (sem diferença de caixa) `encerrad`, `fechad`, `resolvid`, `cancelad` nem `conclu`.
- **Colunas duplicadas:** vale a última. **CSV sem cabeçalho:** sem colunas, não casa.

## Saída

`quality_reading`: lista de quatro `quality_indicator_reading`, na ordem `iqd`, `iqf`, `official`, `tickets`.

`quality_indicator_reading`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| indicator | enum | sim | `iqd`, `iqf`, `official`, `tickets`. |
| status | enum | sim | `read` ou `error`. |
| error_code | enum | não | `dashboard_not_found`, `dashboard_not_exported`, `visual_not_found`, `value_out_of_range`, `group_not_found`, `institutions_unknown`, `group_not_found_in_families`, `file_unreadable`. |
| error_text | string | não | Em português (abaixo). |
| dashboard_id, visual_id, tab, exported_at | string, string, string, datetime | não | Do visual lido. |
| period_start, period_end | string | não | `aaaa-mm` (`iqd`, `iqf`, `official`); em `tickets`, o menor e o maior `opened_on` (`aaaa-mm-dd`). |
| rows_not_understood | integer | sim | |
| rows | list | sim | Vazia com erro. O tipo da linha depende do `indicator` (abaixo). |

`iqd_row`: `month` (`aaaa-mm`), `institution`, `group`, `iqd` (0 a 100), `compliant` (boolean). Uma linha por `(month, institution)`. Linha não entendida: sem mês válido, sem `institution` ou sem `iqd`.

`iqf_row`: `month`, `institution`, `api_family`, `iqf`, `ir`, `ic`, `ia` (0 a 100, nulos), `compliant`, `requests`, `requests_with_error`, `tickets_opened`, `tickets_closed` (inteiros, nulos). Uma por `(month, institution, api_family)`. Não entendida: sem mês, sem família ou sem `iqf`.

`official_row`: `month`, `group`, `iqd` (nulo se a célula vem vazia), `compliant`, `status` (o texto do painel, ou vazio). Uma por `month`. Não entendida: sem mês, ou sem `iqd` **e** sem enquadramento reconhecido.

`ticket_row`: `ticket_number` (inteiro), `status`, `is_open`, `opened_on`, `closed_on`, `sla_due_on` (datas, nulos), `sla_status`, `category`, `third_level_category` (nulos quando vazios). Uma por `ticket_number`. Não entendida: sem dígito em `nr. ticket`.

Textos de `error_text`:

- `dashboard_not_found`: `o dashboard "<dashboard_name>" ainda não apareceu na lista do QuickSight`
- `dashboard_not_exported`: `o dashboard "<dashboard_name>" ainda não foi exportado pelo QuickSight`
- `visual_not_found`, por indicador: `o painel não tem o visual do IQD mensal por instituição participante`; `o painel não tem o visual do IQF por família de APIs e instituição participante`; `o painel não tem o visual com o IQD e o status do conglomerado por mês de apuração`; `o painel não tem a tabela de detalhes dos tickets do MQD`
- `group_not_found`: `o conglomerado "<group>" não aparece no IQD por instituição`
- `institutions_unknown`: `sem o IQD por instituição lido, não dá para saber as instituições do conglomerado`
- `group_not_found_in_families`: `nenhuma instituição do conglomerado "<group>" aparece no detalhamento por família`
- `file_unreadable`: o texto da exceção, limpo (`clean(texto, 300)`, como no F4).

## Semântica e armadilhas conhecidas

- **Os quatro indicadores são independentes, menos o `iqf` (precisa do `iqd`).** Um indicador com erro não entrega retrato: os incidentes dele ficam como estavam (decisão do núcleo; o contrato só devolve o erro).
- **O `iqd` traz o ecossistema inteiro.** As linhas de outras instituições servem ao núcleo para a posição, a mediana e a contagem do mês; elas **não** são dado do Dream Bank. O contrato as devolve porque o núcleo precisa, mas o nome de instituição de outro conglomerado **não pode** ir para Git, relatório nem log (ver "Para validar").
- **O painel traz frações de 0 a 1; a saída é de 0 a 100.** Os índices do `iqf` e o `iqd` do `official` seguem a mesma regra.
- **Vale o enquadramento do painel**, não a conta do contrato. A meta só decide quando ele vem vazio ou desconhecido.
- **`official` e `iqd` falam do mesmo número por dois caminhos.** O núcleo os confere (tolerância de 0,01 ponto percentual no v1) e avisa a divergência. O contrato não confere.
- **`tickets` não é o Service Desk.** O núcleo confere o status do painel contra o chamado (v1: aviso, não incidente). Linhas só de pessoa ou texto livre nunca saem.
- **A meta é a mesma para IQD e IQF** (95%). Se o regulador separar, o parâmetro vira dois.
- **O que é do núcleo, não do contrato** (comportamento do v1, para quem reimplementa):
  - `iqd`: a posição do Dream Bank no mês (`1 + nº de instituições com IQD maior`), o total de instituições, os conformes e a mediana (4 casas). O IQD abaixo da meta **não** abre incidente; é sinal de risco da prévia do 2.5.
  - `iqf`: família com `iqf < target` (ou `compliant = false`) num mês vira incidente `iqf_abaixo_meta`, rota = família, escopo por mês, item `2.5`, referência `iqd:<aaaa-mm>`, ocorrência no dia 1º do mês, aberto por `meses_acompanhamento` (3) meses.
  - Aderência = meses do `iqd` do conglomerado conformes ÷ meses, na janela de `meses_aderencia` (3) a partir do mais recente.

## Vigilância em produção

- **Schema:**
  - Cada linha válida contra o `*_row` do indicador; `iqd`, `iqf`, `ir`, `ic`, `ia` em `[0, 100]`; `month` no formato `aaaa-mm`; `compliant` boolean.
  - Nenhum campo de `ticket_row` contém dado de pessoa (e-mail, nome de pessoa, texto livre); só as colunas da tabela acima.
- **Invariantes:**
  - Uma linha por chave de cada indicador.
  - `month` não está no futuro; o `month` mais recente de `iqd` não anda mais de 1 mês para trás entre leituras.
  - O conglomerado pedido tem **pelo menos uma linha por mês** no período lido de `iqd` (um mês sem o conglomerado é suspeito).
  - O `iqf` não traz instituição fora de `institutions`.
  - Quando `iqd` e `official` cobrem o mesmo mês, `|iqd.iqd - official.iqd| <= 0,01` (a divergência é aviso do núcleo, não do contrato; a vigilância apenas registra a taxa).
  - Em `ticket_row`, `is_open` é falso quando `closed_on` não é nulo.
- **Volume:**
  - `iqd` com linhas para menos de metade das instituições do mês anterior é suspeito.
  - `rows_not_understood / rows` acima de 5% em qualquer indicador é suspeito.
  - `value_out_of_range` ou `visual_not_found` por 2 coletas seguidas é alerta (o autor mudou o visual).
  - `iqf` sem nenhuma família não conforme por 12 meses é suspeito (a coluna de enquadramento pode ter virado outra).

## Conformidade

Fonte simulada: pasta de exportação fictícia com `inventory.json`, `export.json` e os CSVs. Dream Bank = `CONGLOMERADO FICTÍCIO S.A.` (também a instituição). Outras: `Instituição Fictícia A`, `B`, `C`, `D`. Pessoa fictícia nos tickets: `Pessoa Fictícia da Silva`; texto livre: `texto livre fictício`.

| Cenário | Fonte simulada | Saída esperada |
|---|---|---|
| **Q1.** `iqd` escolhe o visual mensal e converte a fração | Visual somado (`legal_entity_name,IQD` com `5.1`) e visual mensal com `CONGLOMERADO FICTÍCIO S.A.,CONGLOMERADO FICTÍCIO S.A.,CONFORME,2026-10-01 00:00:00,0.97`, mais A a D com `0.99, 0.98, 0.90, 0.97` | `visual_id` do mensal; 5 linhas; Dream Bank `iqd = 97.0`, `compliant = true`; `Instituição Fictícia C`: `90.0`, `compliant = false`; `period 2026-10 a 2026-10` |
| **Q2.** Sem enquadramento, a meta decide | Linha da instituição D com `Enquadramento` vazio e `0.97`; linha extra `Conglomerado X,Instituição X,CONFORME,,0.9` | D: `compliant = true` (97 ≥ 95); a linha extra (sem data) conta em `rows_not_understood = 1` |
| **Q3.** Só o visual somado | Só o visual somado | `iqd.status = error`, `visual_not_found`, texto exato; `iqf`: `institutions_unknown`; `official` e `tickets` lidos |
| **Q4.** Valor fora da faixa | `iqd` mensal com uma linha `7.5` (formato mudou) | `iqd.error_code = value_out_of_range`, texto `valor fora de 0 a 1 na coluna "iqd": o formato do painel mudou?`, `rows = []` |
| **Q5.** `iqf` só do conglomerado e com o índice faltando | CSV de IQF com Dream Bank (família `accounts`, `iqf 0.91`, IR `0.5`, IC vazio, IA `0.6`, 1000 requisições, 10 com erro, 1 aberto, 1 encerrado) e uma linha de `Instituição Fictícia A` (`0.3`) | 1 linha: `iqf = 91.0`, `ir = 50.0`, `ic = null`, `ia = 60.0`, `compliant = false` (`NÃO CONFORME` no CSV), `requests = 1000`; a linha da instituição A fica de fora |
| **Q6.** Coluna do IA com dois espaços | Cabeçalho `Índice de  Abrangência (IA)` | `ia` lido (a sigla entre parênteses acha a coluna) |
| **Q7.** `official` por mês | `official` com Dream Bank `2026-08, 0.96, CONFORME`, `2026-09, 0.99, CONFORME`, `2026-05, 0.99, CONFORME` e uma linha de outro conglomerado | 3 linhas do Dream Bank; a de outro conglomerado ignorada; `period 2026-05 a 2026-09` |
| **Q8.** `tickets` sem pessoa nem texto livre | Visual de 15 colunas (com `Nome (Requisitante)`, `Título`, `Descrição`, `Solução`) e 3 linhas: `257001, ENCAMINHADO N2 ATENDIMENTO, 2026-11-01, ""`; `257002, ATENDIMENTO ENCERRADO, 2026-10-01, 2026-10-05`; uma sem número | `rows_not_understood = 1`; 257001 `is_open = true`, `closed_on = null`; 257002 `is_open = false`, `closed_on = 2026-10-05`; nenhum campo contém `Pessoa Fictícia da Silva` nem `texto livre fictício` |
| **Q9.** `iqf` sem o `iqd` | `iqd` com erro | `iqf.error_code = institutions_unknown`; `official` e `tickets` lidos |
| **Q10.** Dashboard ausente | Inventário sem o painel | Os quatro `dashboard_not_found`, `rows = []` |

## Para validar

- [ ] **Nome de instituição de outro conglomerado na saída.** O `iqd` traz as linhas do ecossistema (nomes de outras instituições) para o núcleo calcular posição, mediana e contagem. No v1, essas linhas **não são gravadas**; só os agregados. Opções: (a) o contrato devolve só o grupo pedido e os agregados do mês (`rank`, `institutions`, `compliant_count`, `median`), e o cálculo passa para o contrato; (b) devolve todas as linhas e o núcleo descarta o nome (esta proposta). **Recomendação: (a)**, porque tira o dado de outras instituições da fronteira e o teste é mais simples; custo: a regra da posição e da mediana passa a viver no contrato, contra o D3. Alternativa de meio-termo: devolver as linhas **sem** o nome da instituição de outros conglomerados.
- [ ] **Divergência de nome de item com o app do Caetano.** O `openfinance-incident-intelligence` trata o MQD como categoria de chamado e como "recorte distinto do item 2.4" (`docs/dominio/indicadores.md`); só importa indicadores por CSV ou JSON, sem esquema, e não lê o painel. No v1, o IQD e o IQF são o item 2.5 (e o 2.2 II cobre a FVP). **Recomendação:** manter a numeração do Manual (D12) e registrar a do app como mapa de tradução.
- [ ] **Tolerância 1,01.** O painel arredonda e passa um pouco de 1. Opções: (a) manter 1,01 e deixar o `iqd` sair até 101 (esta proposta); (b) truncar em 100. **Recomendação: (b)**, para o invariante `[0, 100]` valer sem exceção; custo: esconde uma mudança de escala pequena.
- [ ] **Meta única.** IQD e IQF usam 95%. Hoje o Manual traz um só número. **Recomendação:** um parâmetro `target`; se o regulador diferenciar, abrir `target_iqd` e `target_iqf`.
- [ ] **Chamados do MQD.** O `tickets` do painel é conferido com os chamados do Service Desk (F1/F3). A conferência é do núcleo; o contrato só devolve a tabela. Opções: (a) manter (esta proposta); (b) tirar o `tickets` do F5 e conferir só pelo Service Desk. **Recomendação: (a)**, porque o painel é o único lugar com a situação do SLA do MQD.
- [ ] **Aba Qualidade do Participante (escala anterior).** Fica de fora; se o regulador voltar à escala anterior, vira um contrato novo, não parâmetro.

## Origem

- `sentinela-opf-v1/docs/arquitetura.md` (seção IQD: visuais, escala, "enquadramento", incidente do IQF, risco do 2.5).
- `sentinela-opf-v1/sentinela/iqd/coletor.py`: `COLUNAS_IQD`, `COLUNAS_IQF`, `COLUNAS_OFICIAL`, `COLUNAS_TICKETS`, `ler_iqd`, `ler_iqf`, `ler_oficial`, `ler_tickets`, `percentual` (`LIMITE_FRACAO = 1.01`), `enquadramento`, `coluna_da_sigla`, `mes_iso`, `ParametrosIqd`, `ColetorIqd` (`_ler_iqd`, `_ler_iqf`, `_instituicoes`).
- `sentinela-opf-v1/sentinela/quicksight/leitura.py`: `numero`, `inteiro`, `data_iso`, `normalizar`, `achar_visual`, `ler_linhas`.
- `sentinela-opf-v1/sentinela/service_desk/coletor.py`: `chamado_aberto`, `RE_STATUS_ENCERRADO`.
- `sentinela-opf-v1/tests/test_iqd.py`: massa fictícia (`csv_iqd`, `csv_iqd_somado`, `csv_iqf`, `csv_iqf_por_conglomerado`, `csv_oficial`, `csv_tickets`) e casos de borda.
- `openfinance-incident-intelligence/docs/dominio/indicadores.md`.
- `sentinela-opf/docs/spec.md`: D3, D12, seções 3 a 5.
