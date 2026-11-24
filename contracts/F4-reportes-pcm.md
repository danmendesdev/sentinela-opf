# F4: Reportes da PCM (d1 e d7)

Situação: ativa

## Resumo

A PCM (Plataforma de Coleta de Métricas) recebe os reportes de chamadas de API que o Dream Bank envia. O Manual de Monitoramento (item 2.4) cobra dois prazos de envio:

- **d1:** percentual de reportes recebidos **até as 8h do dia seguinte** (meta de 95%);
- **d7:** percentual de reportes recebidos **em até 7 dias** (meta de 99%).

Este contrato é o **"interpretar"** do painel **"Monitoramento Operacional PCM"** do QuickSight: lê os CSVs que o `QS-obter-quicksight.md` exportou e devolve o percentual **por dia e rota** de cada indicador. O núcleo usa o dado para abrir o incidente "Reportes D+1 abaixo da meta" (e D+7), conferir o item 2.4 do veredito (F6) e calcular a aderência da fonte.

O contrato tem **duas operações**, porque o v1 lê a PCM por duas origens que devem convergir:

1. `read_panel`: o painel do QuickSight (CSV de visual).
2. `read_ticket_csv`: o CSV que o Open Finance anexa a um chamado da PCM no Service Desk (SLA, pareamento, críticas, qualidade, inconsistência, campos vazios e, desde 23/11/2026, **reportes descartados** e **pedido de evidência do pareamento**, v1 #51). A entrada é o conteúdo do anexo, já baixado pelo F1; não há QuickSight nessa operação.

O contrato devolve **dado tipado**, não incidente (D3). A tradução em incidente, título e problema é do núcleo (seção "Semântica", fim).

## Forma da fonte

### Operação 1: painel `Monitoramento Operacional PCM`

Dashboard exportado pelo QS-obter, filtrado pelo QuickSight no conglomerado do Dream Bank (o contrato não filtra por conglomerado). Abas lidas:

| Indicador | Aba (informativa) | Meta padrão |
|---|---|---|
| `d1` | `Envio de Reportes` | 95 |
| `d7` | `Envio de Reportes até 7 dias` | 99 |

**A aba não é critério de busca:** o visual é achado só pelas colunas (próxima subseção); a aba do visual achado é devolvida como informação. Abas **não lidas**: `Reportes Não Enviados`, `Reportes Descartados`, `Qualidade dos Reportes` e `Monitoramento de Tickets` (esta atrasa a situação dos chamados; vale a do Service Desk, v1 #30). Os reportes descartados e a qualidade entram só pelo CSV de chamado (operação 2).

Visuais do painel que importam (CSV por visual; nomes de coluna **em minúsculas** depois de aparar espaços; é assim que o contrato compara, e o original aparece entre parênteses quando difere):

**Visual d1** (tabela por dia, endpoint e método):

| Coluna do CSV (original) | Campo de saída | Obrigatória | Observação |
|---|---|---|---|
| `data envio` (`Data Envio`) | `date` | sim (chave) | `aaaa-mm-dd hh:mm:ss`. |
| `endpoint` | `route` | sim (chave) | URL ou caminho do endpoint. |
| `httpmethod` | `route` | sim (chave) | Método HTTP. |
| `% até 8hs` ou `% até 8hs (avg)` | `percentage` | sim (uma das duas) | **Já de 0 a 100.** `% até 8hs` é a preferida. |
| `total reportes esperados` | `expected` | não | |
| `qtd de reportes até 8h` | `on_time` | não | |
| `total faltantes` | `missing` | não | |
| `conglomerado`, `reportador`, `% faltante` | | | Ignoradas. |

**Visual d7** (idem):

| Coluna do CSV (original) | Campo de saída | Obrigatória | Observação |
|---|---|---|---|
| `data envio` | `date` | sim (chave) | |
| `endpoint`, `httpmethod` | `route` | sim (chave) | |
| `% sla` ou `% sla calculado (avg)` | `percentage` | sim (uma das duas) | **Vem em fração (0 a 1); multiplicar por 100.** `% sla` é a preferida. |
| `qtd enviada até 7dias` (`Qtd enviada até 7dias`) | `on_time` | não | |
| `qtd faltantes` (`Qtd Faltantes`) | `missing` | não | Sem a coluna de esperados, `expected = on_time + missing`. |
| `conglomerado`, `participante` | | | Ignoradas. |

**Visual de origem (opcional, só para o d1 e o d7 que o trazem):** mesmo visual, com a coluna `origem` (`Origem`), que diz o tipo de dado ("Dados de teste", por exemplo). Vai para `data_type`.

**Visual de evidência por x-fapi (excluído):** tabela com a coluna `xfapi faltante` (ou qualquer coluna cujo nome contenha `xfapi`) e as mesmas colunas de chave. **Repete as linhas** e não pode ser lida como o percentual do dia.

### Operação 2: CSV de chamado da PCM

O Open Finance anexa o CSV a chamados das categorias `Incidentes / Plataforma de Coleta de Métricas` e `Notificação / Plataforma de Coleta de Métricas` (e, quando pede informação, `Solicitação de Informações`, que **não** é lida). O conteúdo chega em bytes, com o título do chamado. Codificação UTF-8 (com BOM aceito) ou, se falhar, Latin-1. Separador `,` ou `;`: vale `;` quando a primeira linha tem mais `;` que `,`. Colunas comparadas em minúsculas, sem espaços nas pontas; valores sem espaços nas pontas.

O formato é reconhecido **pelas colunas, nesta ordem** (o primeiro que casar vale):

| # | Formato (`format`) | Condição nas colunas | Colunas lidas |
|---|---|---|---|
| 1 | `sla_d1` | tem `perc_sla` | `endpoint`, `httpmethod`, `data_referencia`, `perc_sla` |
| 1 | `sla_d7` | tem `percentual_sla_endpoint_metodo` (e não `perc_sla`) | `endpoint`, `httpmethod`, `data_referencia`, `percentual_sla_endpoint_metodo` |
| 2 | `pairing_counts` | tem `perc_unpaired_referencia` ou `contagem_unpaired_referencia` | `endpoint`, `httpmethod`, `data_referencia`, `contagem_unpaired_referencia`, `contagem_chamadas_referencia` |
| 3 | `payment_criticals` | alguma coluna começa por `critica_` | `paymentype_informado_pagamento` (ou `paymenttype_informado_status`), todas as `critica_*` |
| 4 | `data_quality` | tem `endpoint` e `message` | `endpoint`, `httpmethod`, `message`, `statuscode`, `api_family` |
| 5 | `inconsistent_report` | tem `endpoint_reportada` | `endpoint_reportada` (ou `endpoint_reportadora`), `httpmethod_reportada` (ou `httpmethod_reportadora`) |
| 6 | `discarded_reports` | tem `data_descartado` | `endpoint`, `httpmethod`, `data_referencia`, `api_family`, `error1` a `errorN` |
| 7 | `pairing_evidence_request` | tem `status de pareamento` | `endpoint`, `método`, `horário da chamada (brt, evidência pcm)` |
| 8 | `empty_fields` | tem `endpoint` e alguma coluna termina em `_status` | `endpoint`, `httpmethod`, todas as `*_status` |

Nenhum formato casou: erro `unknown_format` (ver "Saída"). Os formatos 6 e 7 são os de 23/11/2026 (v1 #51); os demais foram conferidos em 17/11/2026. As colunas que identificam participante (`org_*`, `nome_*`, `orgid`, `organisationname`, `nome_client`, `fapi_ids`, `evidencias_*`, `x-fapi-interaction-id`, `paymentid` e afins) **nunca** entram na saída.

Exemplo de cabeçalho do formato 6 (fictício, uma linha por reporte descartado): `role,orgid,nome,parent_orgid,data_referencia,data_descartado,status,serverorgid,clientorgid,httpmethod,statuscode,endpoint,api_family,api_version,error1,error2,error3,error4,error5,error6,evidencias_de_fapi_discarded,evidencias_de_reportid_discarded`.

Exemplo de cabeçalho do formato 7 (fictício, uma linha por chamada sem o reporte da outra ponta; as colunas da evidência vêm em branco para o Dream Bank preencher): `x-fapi-interaction-id,"Horário da chamada (BRT, evidência PCM)",Método,Endpoint,Status de pareamento,Statuscode na evidência PCM,URL completa chamada,IP de destino resolvido,Versão TLS negociada`.

## Entrada

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Pasta de exportação (`export_root`) do QS-obter com `inventory.json`. Na homologação, uma pasta fictícia. Só a operação 1 usa. |
| dashboard_name | string | não | Nome do painel. Padrão `Monitoramento Operacional PCM`. Comparação **exata** (diferencia caixa e acento) com `name` do `inventory.json`, entre os dashboards `visible = true`. |
| targets | map&lt;string, decimal&gt; | não | `d1` (padrão 95) e `d7` (padrão 99); só a operação 2 usa, quando o título do chamado não traz o SLA. Cada meta entre 0 (exclusive) e 100. |
| ticket_content | bytes | sim (op. 2) | O CSV anexado. |
| ticket_title | string | não (op. 2) | Título do chamado. O SLA vem dele. |

Credenciais: nenhuma (o QS-obter tem a sua).

## Operações

### 1. `read_panel`

Entrada: `source_address`, `dashboard_name`. Saída: `pcm_panel_reading` (seção "Saída"). Passos:

1. **Achar o dashboard.** Em `inventory.json`, entre os `visible = true` com `name` igual a `dashboard_name`, ficar com o de `last_export_at` mais recente (nulos por último; desempate por `dashboard_id`). Nenhum: erro `dashboard_not_found` nos **dois** indicadores.
2. **Listar os visuais** de `export.json` com `status = exported` e arquivo existente, na ordem da tela (`tab_order`, `order`). Nenhum: erro `dashboard_not_exported` nos dois indicadores.
3. Para **cada** indicador (`d1`, `d7`), independentemente:
   1. Achar o visual: candidatos = visuais que têm `data envio`, `endpoint`, `httpmethod` **e** uma das colunas de percentual do indicador, **e nenhuma coluna cujo nome contenha `xfapi`**. Entre vários, vale o que tem **mais** colunas preferidas (`qtd de reportes até 8h`, `total faltantes`, `total reportes esperados` no d1; `qtd enviada até 7dias`, `qtd faltantes` no d7) e, no empate, o de **menos colunas**; persistindo o empate, o primeiro na ordem da tela. Nenhum candidato: erro `visual_not_found` só neste indicador.
   2. Montar o mapa de `data_type`: entre os visuais com `data envio`, `endpoint`, `httpmethod`, `origem`, uma coluna de percentual do indicador, sem `xfapi`, vale o de menos colunas; cada linha com data válida, `endpoint` e `origem` não vazios põe `origem` em `(date, route)`; a última linha vence.
   3. Ler cada linha do visual achado (ver "Normalização"); converter e validar; dedupe por `(date, route)` ficando com o **menor** `percentage` (empate: a primeira). Percentual fora de 0 a 100 em **qualquer** linha: erro `percentage_out_of_range` no indicador, sem nenhuma linha dele.

Um indicador com erro não impede o outro.

### 2. `read_ticket_csv`

Entrada: `ticket_content`, `ticket_title`, `targets`. Saída: `pcm_ticket_reading`. Passos: decodificar, detectar o formato (tabela acima), ler as linhas conforme "Normalização" e "Saída". Erro de formato desconhecido ou de coluna faltando: `read_error` (`unknown_format` ou `missing_column`), sem linhas.

## Normalização

Comum às duas operações (idêntica ao `leitura.py` do v1):

- **Número (`number`):** remover `%` e espaços; se há `,` e `.`, remover todos os `.` e trocar `,` por `.`; se há só `,`, trocar por `.`; converter para decimal. Vazio, texto ou `NaN`/infinito: nulo. `"88.08"`, `"88,08"`, `"1.234,5"` (1234.5) e `"97,85%"` (97.85) são lidos. **Armadilha:** `"1.234"` (só ponto) é lido como 1,234, não 1234; o QuickSight entrega pontos decimais, então milhar só aparece com vírgula decimal. `"1,234.5"` (formato inglês com os dois) é lido errado (1.2345) e não é tratado.
- **Inteiro (`integer`):** `number` arredondado para o inteiro mais próximo; empate vai para o par (`2,5` vira 2). Nulo quando `number` é nulo.
- **Data (`date`):** o texto começa por `aaaa-m-d` (um ou dois dígitos) ou por `d/m/aaaa`; o resto (hora) é ignorado; data de calendário inválida: nulo. A data é a de Brasília como o painel a mostra, sem conversão de fuso. `"2026-11-05 00:00:00"` e `"05/11/2026"` viram `2026-11-05`.
- **Rota (`route`):** a partir de `endpoint` e do método.
  1. Caminho = o `path` da URL, se o texto tem `://`; senão, o texto até o primeiro `?`.
  2. Se o caminho contém `/open-banking/`, ficar com o que vem depois da primeira ocorrência e marcar `open_banking`.
  3. Dividir por `/`, descartar segmentos vazios; trocar por `{id}` o segmento que "parece id": (depois de decodificar `%xx`) só dígitos, ou começa por `urn:` (sem diferença de caixa), ou contém um UUID, ou tem **12 caracteres ou mais e ao menos um dígito**. Segmentos como `{paymentId}` (sem dígito, menos de 12 caracteres) ficam como estão.
  4. `api_family` = o primeiro segmento, se `open_banking` e ele não for `{id}`; senão nulo.
  5. `route` = `/` + segmentos unidos por `/`; com método não vazio, `"<MÉTODO EM MAIÚSCULAS> <route>"` (ex.: `GET /payments/v4/pix/payments/{paymentId}`).
  6. Aplicar `clean(texto, 200)`.
- **`clean(texto, limite)`** (texto seguro, estável para chave): nesta ordem, mascarar e-mails; trocar `urn:...` por `<id>`; UUID por `<id>`; CPF/CNPJ formatados por `<documento>`; em segmentos de caminho (depois de `/`), tokens de 12 ou mais caracteres `[\w-]` que contêm dígito por `<id>`; sequências de 6 ou mais dígitos por `<n>`; juntar os espaços; trocar `|` por `/`; cortar em `limite` caracteres.
- **Percentual do painel:** no d1, o valor já é de 0 a 100 (escala 1). No d7, vem em fração (escala 100). `percentage = arredondar(valor * escala, 4)`. Fora de `[0, 100]` depois de escalar: erro do indicador (o formato mudou). **Armadilha:** não há tolerância; um `1.00004` vira 100.004 e reprova (o IQD, F5, tolera até 1,01).
- **Colunas duplicadas** (mesmo nome depois de minúsculas): vale a última.
- **CSV sem cabeçalho** (primeira linha em branco): sem colunas, o visual não casa com nada.

## Saída

### `pcm_panel_reading` (operação 1)

Lista de dois `pcm_indicator_reading`, `d1` e `d7`, nesta ordem.

`pcm_indicator_reading`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| indicator | enum | sim | `d1` ou `d7`. |
| status | enum | sim | `read` ou `error`. |
| error_code | enum | não | `dashboard_not_found`, `dashboard_not_exported`, `visual_not_found`, `percentage_out_of_range`, `file_unreadable`. Só com `status = error`. |
| error_text | string | não | Texto em português (abaixo). |
| dashboard_id | string | não | Só com `read`. |
| visual_id | string | não | O visual lido. |
| tab | string | não | Aba do visual lido. |
| exported_at | datetime | não | Do visual lido. |
| period_start | date | não | Menor `date` das linhas; nulo sem linhas. |
| period_end | date | não | Maior `date`. |
| rows_not_understood | integer | sim | Linhas sem data válida, sem `endpoint` ou sem percentual numérico. |
| rows | list&lt;pcm_daily_report&gt; | sim | Vazia com erro. |

`pcm_daily_report`: **uma linha por `(indicator, date, route)`**.

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| indicator | enum | sim | `d1` ou `d7`. |
| date | date | sim | Dia do envio (Brasília). |
| route | string | sim | Ver "Normalização". Sem participante. |
| api_family | string | não | |
| data_type | string | não | Coluna `origem`; nulo sem o visual de origem. |
| expected | integer | não | Do CSV (d1) ou `on_time + missing`; nulo se faltar algum. |
| on_time | integer | não | |
| missing | integer | não | |
| percentage | decimal | sim | De 0 a 100, 4 casas. |

Textos de `error_text`, exatos:

- `dashboard_not_found`: `o dashboard "<dashboard_name>" ainda não apareceu na lista do QuickSight`
- `dashboard_not_exported`: `o dashboard "<dashboard_name>" ainda não foi exportado pelo QuickSight`
- `visual_not_found`: `o painel não tem o visual com o percentual por dia, endpoint e método`
- `percentage_out_of_range`: `percentual fora de 0 a 100 na coluna "<coluna>": o formato do painel mudou?`
- `file_unreadable`: o texto da exceção de leitura (arquivo ilegível ou CSV inválido), limpo por `clean(texto, 300)`.

Enum `indicator`: `d1` = reportes até as 8h do dia seguinte (SLA D+1); `d7` = reportes em até 7 dias (SLA D+7).

### `pcm_ticket_reading` (operação 2)

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| format | enum | sim | Um dos 9 formatos da tabela da operação 2: `sla_d1`, `sla_d7`, `pairing_counts`, `payment_criticals`, `data_quality`, `inconsistent_report`, `discarded_reports`, `pairing_evidence_request`, `empty_fields`. |
| target_percentage | decimal | não | Só nos `sla_*`: a meta do título do chamado ou, sem ela, de `targets`. |
| findings | list&lt;pcm_ticket_finding&gt; | sim | |
| rows_not_understood | integer | sim | |
| warnings | list&lt;string&gt; | sim | Até 20 avisos, cada um `clean(texto, 300)` (ex.: `Linha 3: sem endpoint ou sem o motivo do descarte`; a linha conta a partir de 2, a do cabeçalho é a 1). |
| error_code | enum | não | `unknown_format` ou `missing_column`; com erro, `findings` fica vazia. |
| error_text | string | não | `CSV da PCM em formato desconhecido (colunas: a, b, c)` (colunas ordenadas, sem vazias; `nenhuma` se não há) ou `CSV de <SLA\|pareamento\|reportes descartados\|evidência de pareamento> sem a coluna <x, y>`. |

`pcm_ticket_finding`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| kind | enum | sim | `sla_percentage`, `unpaired_counts`, `payment_critical`, `data_quality`, `inconsistent_report`, `discarded_report`, `evidence_request`, `empty_field`. |
| route | string | sim | Rota (ver "Normalização"). Em `payment_critical`, `pagamento <tipo>` (ex.: `pagamento AUTOMATIC`), com `clean(..., 200)`. |
| api_family | string | não | Da rota ou, quando a rota não traz, da coluna `api_family`. |
| date | date | não | Ver tabela. |
| indicator | enum | não | `d1` ou `d7`; só em `sla_percentage`. |
| percentage | decimal | não | Só em `sla_percentage`, **como veio** (sem escala): `98.5` é 98,5%. |
| unpaired_calls | integer | não | Só em `unpaired_counts`. |
| total_calls | integer | não | Só em `unpaired_counts`. |
| status_code | string | não | Só em `data_quality`. |
| detail | string | não | O tipo da causa (ver tabela), com `clean(..., 200)`. |

Granularidade e campos por `kind`:

| kind | Uma por | `date` | `detail` | Linha não entendida quando |
|---|---|---|---|---|
| `sla_percentage` | `(indicator, route, date)`; vale o **menor** percentual | `data_referencia` | nulo | sem `endpoint`, sem data válida ou sem percentual |
| `unpaired_counts` | linha do CSV | `data_referencia` (nulo se inválida) | nulo | sem `endpoint`, `contagem_unpaired_referencia` não numérica ou `contagem_chamadas_referencia` nula/zero |
| `payment_critical` | linha e coluna `critica_*` não vazia | nulo | texto da crítica | (nunca; linha sem crítica é ignorada) |
| `data_quality` | linha | nulo | `message` | sem `endpoint` ou sem `message` |
| `inconsistent_report` | linha | nulo | nulo | sem `endpoint_reportada`/`endpoint_reportadora` |
| `discarded_report` | linha e motivo distinto (um reporte com 2 motivos diferentes vira 2) | `data_referencia` | o motivo (`error1` a `errorN`, ordem numérica; motivos repetidos na mesma linha contam uma vez) | sem `endpoint` ou sem nenhum motivo |
| `evidence_request` | linha | dia do `horário da chamada (brt, evidência pcm)` (primeiro bloco antes do espaço) | nulo | sem `endpoint` |
| `empty_field` | linha e coluna `*_status` cujo valor começa por `vazio` ou `nulo` (sem diferença de caixa) | nulo | `Campo <coluna sem _status>: <valor em minúsculas>` | sem `endpoint` |

No `evidence_request` a rota usa a coluna `método`, e `route` leva o método em maiúsculas (`post` vira `POST`).

Os formatos `payment_criticals` e `empty_fields` não identificam rota por URL quando faltam colunas: `payment_criticals` usa o tipo de pagamento; ver a tabela.

## Semântica e armadilhas conhecidas

- **Dois indicadores, uma tabela cada.** `d1` e `d7` nunca se misturam: um erro em um não bloqueia o outro. Um indicador não lido **não entrega retrato** ao núcleo: os incidentes dele ficam como estavam.
- **Mais de um reportador no mesmo dia e rota:** vale o pior (menor percentual). O contrato faz esse dedupe; o núcleo não vê as linhas duplicadas.
- **O painel já vem filtrado no conglomerado do Dream Bank** pelo QuickSight; o contrato não confere o conglomerado.
- **O período do CSV vale como retrato:** o núcleo substitui no banco os dias que o CSV cobre (`period_start` a `period_end`) e mantém os anteriores. O contrato só devolve o que o CSV traz.
- **Visual encoberto ou sem menu:** o painel tem visuais `no_menu` e `covered` (v1: 7 e 10 em 17/11/2026). Se o visual de percentual caiu num deles, o resultado é `visual_not_found`, não dado parcial.
- **Evidência por x-fapi** (coluna `xfapi*`) é um visual à parte que repete as linhas do d1; excluí-lo é obrigatório.
- **CSV de chamado com `perc_sla` e `percentual_sla_endpoint_metodo` ao mesmo tempo:** vale `perc_sla` (d1).
- **O SLA do título manda sobre a coluna.** Título `... – SLA 99% (D+7) – 03/11/2026` (regex `SLA\s*(\d+(?:[.,]\d+)?)\s*%\s*\(\s*D\s*\+\s*(\d+)\s*\)`, sem diferença de caixa) dá `indicator = d7` e meta 99. Só D+1 e D+7 existem; outro D+n é ignorado e vale a coluna.
- **`unpaired_counts` com zero sem par** é emitido (o v1 também o emitia e abria incidente "0 de 400"); ver "Para validar".
- **Sem dado pessoal:** a saída nunca traz nome de participante, org id, x-fapi, payment id ou evidência. `clean` e a lista de colunas lidas garantem isso; um teste de conformidade confere que nenhum texto de saída contém os valores fictícios de participante da massa.
- **O que é do núcleo, não do contrato** (para quem reimplementa o núcleo, comportamento do v1):
  - Incidente do painel: um por indicador e dia (`pcm:quicksight/<d1|d7>/<aaaa-mm-dd>`, tipo `reporte_abaixo_meta_d1|d7`, item `2.4`), nome `dd/mm/aaaa: N rotas abaixo da meta D+x`, com as rotas na descrição da pior para a melhor (até 40). Fica aberto por `dias_acompanhamento` (7) dias contados do dia mais recente do indicador.
  - Incidente do chamado: um por indicador e chamado, `Chamado #<id>: N rotas abaixo da meta D+x (período)`, com a rota vazia.
  - Painel e chamado do mesmo indicador compartilham a chave `pcm||reporte_abaixo_meta_<d1|d7>` e caem no mesmo problema "Reportes D+1 abaixo da meta" / "Reportes D+7 abaixo da meta".
  - Os outros kinds viram: `Reportes sem o par da outra ponta em <rota>` (tipo `reportes_nao_pareados`, **o mesmo** para `unpaired_counts` e `evidence_request`, para não abrir um problema separado do mesmo fato; decidido em 23/11/2026), `Crítica da PCM nos reportes de <rota>: <detalhe>`, `Reportes da PCM com erro de qualidade em <rota>: <detalhe>`, `Reportes divergentes entre quem reportou e quem foi reportado em <rota>`, `Reportes descartados pela PCM em <rota>: <motivo>` (o motivo é o tipo: motivos diferentes viram problemas diferentes) e `Reportes da PCM com campo vazio em <rota>: <detalhe>`.
  - Conferência: cada linha SLA do chamado contra o painel, no mesmo indicador, dia e rota; diferença acima de 0,5 ponto percentual ou linha que falta no painel (dia e rota cobertos por ele) vira aviso.
  - Aderência = medições (dia e rota) do painel dentro da meta ÷ medições, nos últimos 30 dias de cada indicador.

## Vigilância em produção

O núcleo confere a cada leitura:

- **Schema:**
  - `pcm_indicator_reading` e `pcm_ticket_reading` válidos; `percentage` em `[0, 100]`; `route` não vazia; `date` válida; `indicator` no enum.
  - Nenhum campo de saída contém e-mail, UUID, CPF/CNPJ nem `urn:` (a limpeza falhou se contiver).
- **Invariantes:**
  - `percentage = on_time / expected * 100` (tolerância de 0,5 ponto) quando os três existem, no d1; no d7, `on_time / (on_time + missing)`.
  - `on_time + missing = expected` quando os três existem.
  - Uma só linha por `(indicator, date, route)`.
  - `period_end` não está no futuro; `period_end` não anda mais de 7 dias para trás entre leituras seguidas do painel.
  - Em `read_ticket_csv`, `findings` não vazia ou `rows_not_understood > 0` ou erro; todo `sla_percentage` tem `indicator` e `percentage`.
- **Volume:**
  - O painel de um dia útil traz linhas nos dois indicadores; **zero linhas em um indicador lido sem erro é suspeito**.
  - A razão `rows_not_understood / rows` acima de 5% é suspeita (o formato mudou).
  - Erro `visual_not_found` por 2 coletas seguidas é alerta: o autor do painel mudou as colunas ou o visual está sem menu.
  - Um CSV de chamado com formato `unknown_format` é alerta e entra como cenário novo (só as colunas, sem dado) na conformidade.

## Conformidade

Fonte simulada: uma pasta de exportação fictícia (`inventory.json`, `export.json`, CSVs) para a operação 1; bytes de CSV para a operação 2. Rotas fictícias: `PAG = /open-banking/payments/v4/pix/payments/{paymentId}` (`GET /payments/v4/pix/payments/{paymentId}`) e `CON = /open-banking/automatic-payments/v2/recurring-consents/{recurringConsentId}` (`POST /automatic-payments/v2/recurring-consents/{recurringConsentId}`, família `automatic-payments`). Participantes fictícios: `Banco Fictício`, `org-ficticia-1`.

| Cenário | Fonte simulada | Saída esperada |
|---|---|---|
| **P1.** d1 escolhe o visual certo e fica com o pior do dia | Visuais: `xfapi` (colunas `Data Envio,endpoint,httpmethod,xfapi faltante,% até 8hs`), `origem` (com `Origem` e `% até 8hs (AVG)`), `d1` com linhas `2026-11-05,PAG,GET,esperados 200,no prazo 180` e `2026-11-05,PAG,GET,100,99` e `2026-11-06,PAG,GET,100,100`, e uma linha `2026-11-07,/x,GET,1,"","","",""` | `d1.status = read`, `visual_id = d1`; `rows_not_understood = 1`; duas linhas: `(2026-11-05, GET /payments/v4/pix/payments/{paymentId}, percentage 90.0, expected 200, on_time 180, missing 20, data_type "Dados de teste")` e `(2026-11-06, ..., 100.0, data_type nulo)`; `period 2026-11-05 a 2026-11-06` |
| **P2.** d7 em fração, esperados somados | Visual d7: `Conglomerado,participante,Data Envio,endpoint,httpmethod,% SLA,Qtd Faltantes,Qtd enviada até 7dias` com `...,2026-11-05 00:00:00,CON,POST,0.9785,215,9785` | `d7`: `percentage 97.85`, `on_time 9785`, `missing 215`, `expected 10000`, rota `POST /automatic-payments/v2/recurring-consents/{recurringConsentId}`, `api_family = automatic-payments` |
| **P3.** Percentual fora da faixa reprova só o indicador | Visual d7 com `% SLA = 1.5`; visual d1 normal | `d7.status = error`, `error_code = percentage_out_of_range`, texto `percentual fora de 0 a 100 na coluna "% sla": o formato do painel mudou?`, `rows = []`; `d1.status = read` |
| **P4.** Painel sem o visual | `export.json` só com o visual `xfapi` e um KPI sem as colunas-chave | os dois indicadores `error`, `visual_not_found`, texto `o painel não tem o visual com o percentual por dia, endpoint e método` |
| **P5.** Painel ausente e não exportado | `dashboard_name` que não está no inventário; depois, um que está sem visual `exported` | `dashboard_not_found` com `o dashboard "Monitoramento Operacional PCM" ainda não apareceu na lista do QuickSight`; depois `dashboard_not_exported` |
| **P6.** Colunas alternativas (`avg`, `% sla calculado (avg)`) | Visual d1 só com `% até 8hs (AVG)` e visual d7 só com `% SLA calculado (AVG)` | Os dois lidos; a coluna usada é a que existe; a escala do d7 continua 100 |
| **T1.** SLA D+7 pelo título, dedupe por participante | CSV `data_referencia,endpoint,httpmethod,org_reportada,nome_reportado,percentual_sla_endpoint_metodo,total_paired,total_unpaired,evidencias_de_xfapi` com `03/11/2026,PAG,GET,org-ficticia-1,Banco Fictício,97.85,10,1,abc-123` e `...org-ficticia-2...`, `04/11/2026,PAG,GET,98.5`, `03/11/2026,CON,POST,50`; título `Notificação – SLA 99% (D+7) – 05/11/2026` | `format = sla_d7`, `target_percentage = 99`; 3 findings `sla_percentage` (`d7`, 2026-11-03 PAG 97.85; 2026-11-04 PAG 98.5; 2026-11-03 CON 50.0); nenhum texto contém `Banco Fictício`, `org-ficticia` nem `abc-123` |
| **T2.** SLA D+1 sem título | `data_referencia,endpoint,httpmethod,org_faltante,nome_faltante,perc_sla,evidencias_de_xfapi` com 7 dias e uma linha com data vazia; `ticket_title = "Notificação sem o SLA no título"`; `targets = {d1: 97}` | `format = sla_d1`, `indicator = d1`, `target_percentage = 97`; 7 findings; `rows_not_understood = 1`; aviso `Linha 9: sem endpoint, data ou percentual` |
| **T3.** Reportes descartados | Cabeçalho do formato 6; linha 1: `2026-11-18`, `CON`, `POST`, `error1 = invalid format: clientOrgId: Invalid uuid`, `error2 = invalid value: Client organization ID not in directory`; linha 2: `2026-11-19`, mesma rota, só `error1` igual ao da linha 1; linha 3 sem nenhum `error*` | `format = discarded_reports`; 3 findings `discarded_report` (2026-11-18 com o motivo 1; 2026-11-18 com o motivo 2; 2026-11-19 com o motivo 1); `rows_not_understood = 1`; `api_family = automatic-payments` |
| **T4.** Pedido de evidência do pareamento | Cabeçalho do formato 7; `fapi-1,06/10/2026 10:15,post,/open-banking/consents/v3/consents/{consentId},UNPAIRED,201,,,`; `fapi-2,26/10/2026 08:01,post,<igual>,UNPAIRED,201,,,`; e uma linha `,,,,,,,,` | `format = pairing_evidence_request`; 2 findings `evidence_request` (`POST /consents/v3/consents/{consentId}`, `api_family = consents`, datas 2026-10-06 e 2026-10-26); `rows_not_understood = 1` |
| **T5.** Pareamento por contagem | `data_referencia,endpoint,httpmethod,contagem_unpaired_referencia,contagem_chamadas_referencia,perc_unpaired_referencia,org_faltante` com `2026-11-03,CON,POST,12,400,3.0,org-ficticia-1` e `2026-11-04,CON,POST,1,1,100,org-ficticia-1` | `format = pairing_counts`; 2 findings `unpaired_counts` (12 de 400; 1 de 1); a mesma chave de núcleo do `pairing_evidence_request` |
| **T6.** Formato desconhecido | CSV com as colunas `a,b,c` | `error_code = unknown_format`, `error_text = CSV da PCM em formato desconhecido (colunas: a, b, c)`, `findings = []` |
| **T7.** Coluna obrigatória faltando | Formato 6 sem `httpmethod` | `error_code = missing_column`, `CSV de reportes descartados sem a coluna httpmethod` |
| **T8.** Separador `;` e Latin-1 | Formato 4 (qualidade) com `;`, bytes em Latin-1 e `message = "Campo fictício obrigatório ausente."` | Lido normalmente; 1 finding `data_quality`; `status_code` preenchido |
| **T9.** Campos vazios | `endpoint,httpmethod,statuscode,paymenttype_status,consentid_status,rp_status` com `PAG,GET,200,Nulo,urn:ficticio:abc,Vazio/Nulo` e `PAG,GET,200,Nulo,urn:ficticio:def,ok` | 3 findings `empty_field`: `Campo paymenttype: nulo` (2) e `Campo rp: vazio/nulo` (1); nenhum texto contém `urn:ficticio` |

## Para validar

- [ ] **O painel e o chamado são uma fonte só?** O catálogo (spec, seção 5) põe F4 só no QuickSight; os CSVs de chamado da PCM (SLA, pareamento, críticas, qualidade, inconsistência, descartados, evidência, campos vazios) chegam por anexo do Service Desk, como o F3 (MQD). Opções: (a) F4 tem as duas operações (esta proposta); (b) o painel fica em F4 e os CSVs de chamado viram uma fonte nova (ex.: F3b, junto com o MQD, que já lê anexo de chamado); (c) o F3 absorve os CSVs da PCM. **Recomendação: (a)**: o v1 trata como um coletor só, o núcleo confere os dois entre si (`pcm_reporte_chamado` contra `pcm_reporte_diario`), e separar duplica `rota` e `clean`. O download do anexo continua sendo operação do F1.
- [ ] **Saída tipada, não incidente (D3).** O `Falha` do v1 já traz `titulo`, `nome` e `descricao` prontos (texto de incidente) e agrega por rota; aqui a saída é um registro por linha (SLA: por dia e rota), e títulos e agrupamento passam para o núcleo. Opções: (a) tipado por linha (esta proposta); (b) manter o `Falha` do v1. **Recomendação: (a)**, porque é o que o D3 pede e deixa a regra dos títulos (#34) num lugar só. Custo: o núcleo reimplementa a agregação (descrita em "Semântica").
- [ ] **`unpaired_counts` com zero sem par.** O v1 abre incidente também para `contagem_unpaired_referencia = 0` ("0 de 400 chamadas sem par"). Opções: (a) emitir e o núcleo ignora zero; (b) o contrato não emite zero. **Recomendação: (a)**, o contrato fica fiel à fonte e o núcleo decide.
- [ ] **Tolerância do percentual.** O PCM reprova qualquer percentual fora de `[0, 100]`; o IQD tolera até 1,01 na fração. Um `% SLA = 1.00004` reprovaria o d7. Opções: (a) manter; (b) tolerar até 100,5 e truncar. **Recomendação: (b)** se a vigilância mostrar o caso; começar em (a) para não esconder mudança de escala.
- [ ] **Divergência com o app do Caetano.** O `openfinance-incident-intelligence` trata PCM e MQD como "recortes distintos do item 2.4" (`docs/dominio/indicadores.md`) e classifica a PCM como categoria de chamado (`docs/dominio/atendimento-n2.md`: "Data out, Data in, Cash out, Cash in, PCM, MQD, Desconformidades, Resources e Informativos"); só importa indicadores por CSV ou JSON, sem esquema documentado para d1 e d7, e não lê o painel. No v1, o item 2.4 é a PCM; o MQD é o item 2.2 II/2.5 (FVP e IQD), conforme o veredito. Não há campo a reconciliar; há uma **divergência de nome de item** a conferir com o regulador (IN BCB 706). **Recomendação:** manter a numeração do Manual (D12) como fonte e registrar a do app do Caetano como mapa de tradução no núcleo.
- [ ] **Abas não lidas** (`Reportes Não Enviados`, `Reportes Descartados`, `Qualidade dos Reportes`, `Monitoramento de Tickets`). Hoje o dado entra por CSV de chamado. Se o regulador deixar de anexar o CSV, o painel passa a ser a única origem. **Recomendação:** abrir uma fonte nova (numeração a definir) quando isso acontecer, não antes.
- [ ] **Metas fixas.** 95% (d1) e 99% (d7) vêm de `parametros` do v1 (`meta_d1`, `meta_d7`) e do título do chamado. **Recomendação:** o contrato só usa a meta para o `target_percentage` do chamado; o núcleo decide o enquadramento do painel.

## Origem

- `sentinela-opf-v1/docs/arquitetura.md` (seção PCM: "Painel", "Tabelas", "Incidente do painel", "Chamados", "Mesma chave", "Títulos", "Conferência", "Abas cobertas"; seção QuickSight: "Situação do visual").
- `sentinela-opf-v1/sentinela/pcm/coletor.py`: `PAINEL`, `COLUNAS_CHAVE`, `ler_painel`, `ler_csv_pcm`, `_ler_sla`, `_ler_pareamento`, `_ler_criticas`, `_ler_qualidade`, `_ler_inconsistencia`, `_ler_descartados`, `_ler_evidencia_pareamento`, `_ler_campos_vazios`, `sla_do_titulo`, `COLUNA_HORARIO_EVIDENCIA`, `RE_COLUNA_ERRO`, `RE_SLA_TITULO`, `RE_CAMPO_VAZIO`.
- `sentinela-opf-v1/sentinela/quicksight/leitura.py`: `numero`, `inteiro`, `data_iso`, `achar_visual`, `dashboard_por_nome`, `visuais_exportados`.
- `sentinela-opf-v1/sentinela/service_desk/mqd_fvp.py`: `rota_da_url`, `_parece_id`, `limpar`, `_linhas_csv`, `_decodificar`, `TAMANHO_TIPO` (200), `TAMANHO_DESCRICAO` (300), `AVISOS_GUARDADOS` (20).
- `sentinela-opf-v1/tests/test_pcm.py`: massa e casos de borda (`csv_d1`, `csv_d7`, `csv_xfapi`, `csv_sla_d7`, `csv_sla_d1`, `QUALIDADE`, `CRITICAS`, `PAREAMENTO`, `INCONSISTENCIA`, `CAMPOS_VAZIOS`, `DESCARTADOS`, `EVIDENCIA_PAREAMENTO`).
- v1 #51 (`danmendesdev/sentinela-opf-v1`, "PCM: ler os CSVs de reportes descartados e de pedido de evidência do pareamento", decisões de 23/11/2026).
- `sentinela-opf-v1/docs/inventario-quicksight.md`: visuais sem menu e encobertos do painel.
- `openfinance-incident-intelligence/docs/dominio/indicadores.md`, `docs/dominio/atendimento-n2.md`, `docs/estado-atual.md`: o que o app do Caetano diz de PCM, MQD e QuickSight.
- `sentinela-opf/docs/spec.md`: D3, D4, D5, D12, seções 3 a 5.
