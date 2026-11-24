# F6: Veredito do Manual de Monitoramento

Situação: ativa

## Resumo

O Manual de Monitoramento (IN BCB 706) divide o acompanhamento em itens (2.1 I, 2.1 II, 2.1 III, 2.2 I, 2.2 II, 2.3, 2.4, 2.5, 2.6.1, 2.6.2 I a III). O painel **"Painel Consolidador Métricas Regulatórias"** do QuickSight publica, por conglomerado e mês, o **veredito oficial** de cada item (C = conforme, NC = não conforme) e a **situação de hoje** de cada item.

Este contrato é o **"interpretar"** desse painel: lê os CSVs que o `QS-obter-quicksight.md` exportou e devolve duas leituras:

1. `monthly_verdict`: a situação de cada item por mês (aba Visão Geral), com os itens avaliados, conformes e não conformes;
2. `current_status`: a situação de hoje de cada item, com o escopo e a cadeira (aba Visão Geral), usada para completar o cadastro dos itens e conferir o último mês do veredito.

**A prévia do mês em andamento não é deste contrato.** Nenhum painel traz o veredito do mês corrente; o Sentinela aplica a regra do Manual ao que já coleta e grava uma prévia por item (2.3, 2.2 II e 2.6.1 pelos chamados; 2.4 pelos reportes da PCM; 2.5 pelo IQD; 2.1 pelas safras do painel de resiliência; 2.6.2 pela taxa de conversão; 2.2 I e 2.2 III pelo diretório e pelas certificações). Essa regra é **lógica do núcleo** (D3), não contrato de fonte: ela consome as leituras de F4, F5, F7 e os painéis citados em "Para validar", e **confere** o veredito deste contrato nos meses fechados. O contrato devolve só o que o painel afirma.

## Forma da fonte

Dashboard `Painel Consolidador Métricas Regulatórias`, exportado pelo QS-obter (CSV por visual). Aba de origem de ambos os visuais: `Visão Geral` (informativa). Os nomes de coluna são comparados em minúsculas, com os espaços das pontas apagados; abaixo vão em minúsculas, com o original quando difere.

**O visual é achado pelas colunas**, nunca pelo título nem pela aba.

### Visual `monthly_verdict`: veredito por item e mês

Colunas exigidas (uma tupla aceita qualquer uma das opções): `conglomerado`; **uma de** `mês`, `mes_ref`, `mês de referência`; `item_label`; **uma de** `situação`, `% conformidade`. Preferidas (desempate): `itens avaliados`, `itens não conformes`.

| Coluna do CSV (original) | Campo de saída | Obrigatória | Observação |
|---|---|---|---|
| `conglomerado` (`Conglomerado`) | `group` | sim | Só entram as linhas do conglomerado pedido. |
| `mês`, `mes_ref` ou `mês de referência` (`Mês`) | `month` | sim | A primeira que existir, nesta ordem. Data cortada em `aaaa-mm`. |
| `item_label` | `item`, `item_name` | sim | Texto `<código> · <nome>`, ex.: `2.3 · Atendimento de Tickets`. |
| `situação` ou `% conformidade` (`% Conformidade`) | `status` | sim (coluna) | A primeira que existir. O painel chama a situação de "% Conformidade". `C` ou `NC`. |
| `itens avaliados` (`Itens Avaliados`) | `items_evaluated` | não | Inteiro. |
| `itens conformes` (`Itens Conformes`) | `items_compliant` | não | Inteiro. |
| `itens não conformes` (`Itens Não Conformes`) | `items_non_compliant` | não | Inteiro. |

Outro visual da aba Visão Geral (`Escopo,Item,Métrica,mes_ref,% Instituições Conformes no Item`) mostra o percentual de instituições conformes por item; ele **não** tem `conglomerado` nem `item_label` e **não** é lido.

### Visual `current_status`: situação de hoje

Colunas exigidas: `conglomerado`, `escopo`, `item`, **uma de** `status_txt (custom)`, `status_txt`, `status`, `situação` (nesta ordem de preferência). **Nenhuma** coluna chamada `item_label` (é o que o separa do veredito mensal). Colunas preferidas não há.

| Coluna do CSV (original) | Campo de saída | Obrigatória | Observação |
|---|---|---|---|
| `conglomerado` | `group` | sim | |
| `item` | `item` | sim | Só o código, ex.: `2.6.2 III`; texto com nome junto não é entendido. |
| `escopo` | `scope` | sim (coluna) | Ex.: `Resiliência`, `Governança`, `Qualidade de Dados`, `Jornada`; vazio: nulo. |
| `cadeira` (`Cadeira`) | `owner_seat` | não | Área responsável do Dream Bank pelo item (ex.: `Cadeira Fictícia`); vazio ou coluna ausente: nulo. |
| `status_txt (custom)` (`status_txt (CUSTOM)`) | `status` | sim (coluna) | `C` ou `NC`. |

Outras abas do painel (evolução, monitorados por instituição) não são lidas.

## Entrada

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Pasta de exportação (`export_root`) do QS-obter. |
| dashboard_name | string | não | Padrão `Painel Consolidador Métricas Regulatórias`. Comparação **exata** com `name`, entre os `visible = true`. |
| group | string | sim | Como o painel escreve o conglomerado do Dream Bank. Comparação sem diferença de caixa, acento ou espaço duplicado. |

Credenciais: nenhuma.

## Operações

### `read_verdict`

Entrada: `source_address`, `dashboard_name`, `group`. Saída: `verdict_reading` (duas leituras, nesta ordem). Passos:

1. Achar o dashboard (mesma regra do F4/F5). Nenhum: `dashboard_not_found` nas duas leituras. Sem visual `exported`: `dashboard_not_exported`.
2. **`monthly_verdict`**: achar o visual; ler só as linhas do `group` (ver "Normalização"); a última linha de cada `(item, month)` vence. Linhas existem no CSV, mas **nenhuma** é do `group`: erro `group_not_found` (`o conglomerado "<group>" não aparece no veredito mensal`). CSV vazio (sem nenhuma linha): lido sem linhas.
3. **`current_status`**: idem, só que a chave é `item`. Erro `group_not_found`: `o conglomerado "<group>" não aparece na situação atual dos itens`.

As duas leituras são independentes. O contrato não confere uma com a outra; o núcleo confere a `current_status` contra o último mês da `monthly_verdict` e avisa a divergência.

## Normalização

- **Mês:** data cortada em `aaaa-mm` (`"2026-10-01 00:00:00"` vira `2026-10`).
- **Rótulo do item (`item_label`):** `<código>[ <romano>] [separador] <nome>`. Aceita separador `·`, `•`, `|`, `:`, `–`, `—` ou `-`, com ou sem espaços. O **código** é um ou mais números separados por ponto, opcionalmente seguido de um numeral romano (`I` a `X`) separado por espaço. `"2.6.2  iii · Conversão"` vira código `2.6.2 III`, nome `Conversão`; `"2.3"` sozinho: código `2.3`, nome nulo. Texto sem código (`"sem código"`): linha não entendida. O nome tem os espaços juntos.
- **Código do item na tabela de situação:** o texto inteiro precisa ser só o código (`2.6.2 III`); `2.3 · Atendimento` na coluna `item` é linha não entendida (o nome vem do veredito mensal).
- **Ordem dos itens do manual** (`item_order`, devolvida em cada linha, para ordenação estável): a tupla dos números do código, depois o romano (I=1, II=2, ..., X=10; sem romano 0). `2.1 I < 2.1 II < 2.2 I < 2.3 < 2.6.1 < 2.6.2 I < 2.10`. **Armadilha:** `2.10` vem depois de `2.6.2` (comparação numérica, não de texto).
- **Situação:** compara sem diferença de caixa e com os espaços juntos. `C` ou `conforme`: `C`. `NC`, `não conforme` ou `nao conforme`: `NC`. Qualquer outro texto (`?`, vazio): nulo.
- **Situação ausente no veredito mensal:** se a situação não vem num texto conhecido, mas `itens avaliados` é maior que zero e `itens não conformes` existe, vale `NC` quando `itens não conformes > 0` e `C` quando é 0. Sem as contagens, a linha não é entendida. **Armadilha:** `itens avaliados = 0` não decide (mês sem avaliação).
- **Inteiros:** como no F5 (`inteiro`, arredondando para o par).
- **Conglomerado:** o valor devolvido (`group`) é o **do CSV**, sem normalizar.
- **Linhas não entendidas** (`rows_not_understood`): sem mês válido, sem código de item, ou sem situação decidível.

## Saída

`verdict_reading`: lista de duas `verdict_indicator_reading`, `monthly_verdict` e `current_status`.

`verdict_indicator_reading`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| indicator | enum | sim | `monthly_verdict` ou `current_status`. |
| status | enum | sim | `read` ou `error`. |
| error_code | enum | não | `dashboard_not_found`, `dashboard_not_exported`, `visual_not_found`, `group_not_found`, `file_unreadable`. |
| error_text | string | não | Em português (abaixo). |
| dashboard_id, visual_id, tab, exported_at | | não | Do visual lido. |
| period_start, period_end | string | não | `aaaa-mm`, só em `monthly_verdict`. |
| rows_not_understood | integer | sim | |
| rows | list | sim | `monthly_verdict_row` ou `current_status_row`. Vazia com erro. |

`monthly_verdict_row` (uma por `(item, month)`):

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| month | string | sim | `aaaa-mm`. |
| item | string | sim | Código normalizado (`2.6.2 III`). |
| item_name | string | não | Nome do rótulo; nulo se não vem. |
| item_order | list&lt;integer&gt; | sim | Chave de ordenação (acima). |
| group | string | sim | |
| status | enum | sim | `C` ou `NC`. |
| items_evaluated | integer | não | |
| items_compliant | integer | não | |
| items_non_compliant | integer | não | |

`current_status_row` (uma por `item`): `item`, `item_order`, `scope`, `owner_seat`, `group`, `status` (`C` ou `NC`).

Textos de `error_text`:

- `dashboard_not_found`: `o dashboard "<dashboard_name>" ainda não apareceu na lista do QuickSight`
- `dashboard_not_exported`: `o dashboard "<dashboard_name>" ainda não foi exportado pelo QuickSight`
- `visual_not_found`: `o painel não tem o visual do veredito mensal por item do manual` (mensal); `o painel não tem o visual da situação atual de cada item, com o escopo` (atual)
- `group_not_found`: ver Operações
- `file_unreadable`: texto da exceção limpo (`clean(texto, 300)`).

## Semântica e armadilhas conhecidas

- **O veredito é oficial e não é recalculado.** O contrato devolve `C` ou `NC` como o painel afirma; só quando a situação vem em texto desconhecido ou vazio entram as contagens, e isso fica marcado: o campo `status` vem do painel, e a vigilância registra quantas linhas vieram da contagem (v1: `itens avaliados` e `itens não conformes`).
- **Mês sem avaliação:** a linha existe com `itens avaliados = 0`, situação vazia ou `?`: **não** sai (linha não entendida), para o núcleo não ler um "C" onde não houve avaliação.
- **Mais de um conglomerado no CSV.** O painel traz todos; só o `group` sai.
- **O mês corrente não vem do painel.** O último `month` do veredito costuma ser o mês anterior ou o corrente, conforme a publicação; o contrato não decide o que é "fechado" (o núcleo usa a data de publicação do painel de resiliência e o calendário).
- **Item sem rótulo ou com texto composto na tabela de situação** fica de fora com o aviso (linha não entendida). O contrato **não** inventa o código a partir do nome.
- **Itens podem sumir.** Um item que estava no último mês e não está mais no atual não é erro; o núcleo decide (v1: continua no cadastro com o último valor).
- **O que é do núcleo, não do contrato** (v1):
  - A **prévia mensal** por item (`previa_item`), com a regra do Manual aplicada aos chamados (2.3: fração dos chamados do mês dentro do SLA, meta 80%, atenção até 3 dias úteis do prazo), à PCM (2.4, pelo `d1` e `d7` de F4), ao IQD (2.5, de F5), às safras de resiliência (2.1), à taxa de conversão semanal (2.6.2) e ao diretório e às certificações (2.2). **Não gera incidente.**
  - A conferência da regra com o veredito dos meses fechados (divergência vira aviso).
  - A aderência por item: meses `C` ÷ meses avaliados, nos últimos `meses_aderencia` (3).
  - A matriz da visão executiva (6 meses).

## Vigilância em produção

- **Schema:** cada linha válida contra o `*_row`; `status` em `{C, NC}`; `item` no formato `<n>(.<n>)*( <romano>)?`; `month` `aaaa-mm`.
- **Invariantes:**
  - Uma linha por `(item, month)` e por `item`.
  - `items_compliant + items_non_compliant = items_evaluated` quando os três existem.
  - `status = NC` implica `items_non_compliant > 0` quando as contagens existem; `status = C` implica `items_non_compliant = 0`.
  - O conjunto de itens do último mês é **o mesmo** do mês anterior, a menos de itens novos do Manual (alerta, não reprova).
  - `month` não está no futuro; o mais recente não anda mais de 1 mês para trás entre leituras.
  - Todo item de `current_status` aparece no último mês de `monthly_verdict` ou é novo.
- **Volume:**
  - O número de itens por mês é de 12 a 14 (v1: 2.1 I a III, 2.2 I a II, 2.3, 2.4, 2.5, 2.6.1, 2.6.2 I a III); menos de 8 é suspeito.
  - `rows_not_understood / rows` acima de 5% é suspeito.
  - `group_not_found` por 2 coletas seguidas é alerta (o painel pode ter renomeado o conglomerado).

## Conformidade

Fonte simulada: pasta de exportação fictícia. Conglomerado: `CONGLOMERADO FICTÍCIO`; outro: `OUTRO CONGLOMERADO FICTÍCIO`; cadeira: `Cadeira Fictícia`.

| Cenário | Fonte simulada | Saída esperada |
|---|---|---|
| **V1.** Mês e item em colunas alternativas | Visual com `Conglomerado,Mes_Ref,item_label,Itens Avaliados,Itens Conformes,Itens Não Conformes,% Conformidade` | Lido (`mes_ref` e `% conformidade` acham as colunas); `period` de `aaaa-mm` |
| **V2.** Filtra o conglomerado e lê só o dele | CSV com 4 itens × 4 meses do Dream Bank e uma linha de `OUTRO CONGLOMERADO FICTÍCIO` no último mês | Só as linhas do Dream Bank; `group = "CONGLOMERADO FICTÍCIO"`; busca com `group = "conglomerado fictício"` (minúsculas) acha as mesmas linhas |
| **V3.** Situação por contagem e linhas não entendidas | Linhas do item 2.4 do Dream Bank: `2026-10` NC; `2026-09` com situação vazia e `1,1,0`; `2026-08` com `?` e `1,0,1`; `2026-07` com rótulo `sem código`; mês vazio; `2026-06` com `?` sem contagens | `rows` com `(2026-10, NC)`, `(2026-09, C)`, `(2026-08, NC)`; `rows_not_understood = 3`; `period 2026-08 a 2026-10` |
| **V4.** Conglomerado ausente | `group = "OUTRO"` num CSV que tem linhas, mas nenhuma dele | `monthly_verdict.error_code = group_not_found`, texto `o conglomerado "OUTRO" não aparece no veredito mensal` |
| **V5.** Visual do percentual não é o veredito | Painel só com o visual `Escopo,Item,Métrica,mes_ref,% Instituições Conformes no Item` | `visual_not_found` com o texto exato; `current_status` também falha |
| **V6.** `current_status` não confunde o agregado | Visual `Cadeira,Conglomerado,escopo,item,status_txt (CUSTOM)` com os itens do Dream Bank e uma linha `...,Governança,sem código,C` | Uma linha por item com `scope` e `owner_seat`; a linha `sem código` conta em `rows_not_understood = 1` |
| **V7.** Ordem do manual | Itens `2.10`, `2.6.2 III`, `2.1 II`, `2.1 I`, `2.3` | Ordenando por `item_order`: `2.1 I`, `2.1 II`, `2.3`, `2.6.2 III`, `2.10` |
| **V8.** Normalização do rótulo | `item_label` = `2.6.2  iii · Conversão`, `2.3`, `2.5 - Qualidade`, `  2.4 :  Reporte ` | Itens `2.6.2 III` (nome `Conversão`), `2.3` (nome nulo), `2.5`, `2.4` |
| **V9.** Situação com variações | `status` = `C`, `nc`, `Conforme`, `Não  conforme`, `nao conforme`, `?`, vazio | `C, NC, C, NC, NC`, e 2 linhas não entendidas |
| **V10.** Dashboard ausente | Inventário sem o painel | `dashboard_not_found` nas duas leituras |

## Para validar

- [ ] **A prévia do mês não é fonte única.** O v1 lê quatro painéis a mais para a prévia: `Monitoramento Preventivo` (chamados do 2.3, 2.2 II e 2.6.1), `[BSC] Resiliência de APIs` (safras do 2.1), `[BSC] Produtos` (taxa de conversão semanal do 2.6.2) e, para o 2.2, o diretório e as certificações. **Nenhum está no catálogo do spec** (seção 5), e as **desconformidades por item** e os **planos** também não têm fonte. Opções: (a) abrir uma fonte por painel (Monitoramento Preventivo, Resiliência de APIs, Produtos; numeração a definir, pois F14 a F16 já estão ocupados) com o mesmo molde deste contrato; (b) um contrato F6b, "painéis de prévia", com as leituras agrupadas; (c) deixar a prévia fora e usar só o veredito oficial. **Recomendação: (a)**, uma fonte por painel, porque cada painel tem colunas e armadilhas próprias, e a regra que as junta é do núcleo. Esta lacuna **bloqueia** a prévia do mês em andamento no novo repositório; o veredito fechado funciona sem ela.
- [ ] **"Cadeira".** O v1 grava a cadeira do item como veio. O catálogo do spec não define o que ela é (área, pessoa, equipe). **Recomendação:** `owner_seat` como texto livre do painel, sem tratamento; a decisão de mapear para uma estrutura (área do Dream Bank) é do núcleo. Confirmar com o dono do painel que a coluna não traz nome de pessoa; se trouxer, o contrato a omite.
- [ ] **Mês sem avaliação (`itens avaliados = 0`).** Hoje vira linha não entendida. Opções: (a) assim (esta proposta); (b) devolver `status = null` com `items_evaluated = 0`, para o núcleo mostrar "sem avaliação". **Recomendação: (b)**, porque "não avaliado" é um dado do veredito, e linha não entendida é erro; custo: `status` deixa de ser obrigatório.
- [ ] **Item que some entre meses.** O v1 não trata. **Recomendação:** o contrato devolve só o que o CSV traz; o núcleo avisa quando um item que estava no último mês não aparece.
- [ ] **Divergência de numeração com o app do Caetano.** O `openfinance-incident-intelligence` usa categorias de chamado (PCM, MQD, Data out...) e importa indicadores por CSV ou JSON sem esquema, e não lê este painel. A numeração do Manual (D12) é a deste contrato. **Recomendação:** manter e registrar o mapa de tradução no núcleo.

## Origem

- `sentinela-opf-v1/docs/arquitetura.md` (seções "Veredito", "Prévia do mês", "Itens do manual").
- `sentinela-opf-v1/sentinela/manual/coletor.py`: `COLUNAS_MES`, `COLUNAS_SITUACAO_MENSAL`, `COLUNAS_SITUACAO_ATUAL`, `COLUNAS_VEREDITO`, `COLUNAS_ATUAL`, `ler_veredito`, `ler_situacao`, `rotulo_item`, `codigo_item`, `_codigo`, `ordem_item`, `situacao`, `_do_conglomerado`, `ParametrosVeredito`; para a prévia (referência, não contrato): `regra_chamados`, `regra_pcm`, `regra_iqd`, `regra_tempo`, `regra_disponibilidade`, `regra_sobrecarga`, `regra_conversao`, `regra_versoes`.
- `sentinela-opf-v1/sentinela/quicksight/leitura.py`: `achar_visual`, `ler_linhas`, `inteiro`.
- `sentinela-opf-v1/tests/test_veredito.py`: massa fictícia (`csv_veredito`, `csv_situacao`, `csv_percentual`) e `test_ler_veredito_filtra_o_conglomerado_e_usa_as_contagens_sem_a_situacao`, `test_ler_situacao_nao_confunde_o_agregado_por_item`.
- `openfinance-incident-intelligence/docs/dominio/indicadores.md`, `docs/dominio/atendimento-n2.md`.
- `sentinela-opf/docs/spec.md`: D3, D12, seção 5 (catálogo).
