# Sentinela OPF: contratos da tela de saúde

Pergunta que a tela responde: **como está a saúde do Dream Bank no Open Finance hoje?**

Fluxo: dentro do Dream Bank, você exporta os CSVs, importa no web app (C#), o banco guarda e a API entrega um JSON único pra tela. O que está aqui saiu do que a V1 já lê (`sentinela-opf-v1`). Os nomes reais da instituição ficam na configuração, nunca no código.

| Fonte | De onde sai o CSV | O que alimenta na tela |
|---|---|---|
| Conformidade | QuickSight, Painel Consolidador Métricas Regulatórias, aba Visão Geral | Sinal do topo |
| Dynatrace | Export de métricas por rota e dia | Disponibilidade e p95 |
| Resiliência | QuickSight, [BSC] Resiliência de APIs | Prévia do 2.1 no mês corrente (reforça o sinal) |
| IQD | QuickSight, Motor de Qualidade de Dados, aba IQD | Número do IQD e ranking |

## Regras comuns de leitura (todas as fontes)

- UTF-8, com ou sem BOM. Separador `,` ou `;`, detectado pela primeira linha.
- Nome de coluna comparado sem diferença de caixa e sem espaço nas pontas.
- Cada fonte tem um **mapa de colunas** na configuração: campo canônico → nome da coluna no export. Sem mapa, vale o nome canônico. Mudou o export, muda só o mapa.
- Número aceita `99.5`, `99,5`, `1.234,5` e `%` no fim.
- Data aceita `aaaa-mm-dd[ hh:mm[:ss]]` e `dd/mm/aaaa[ hh:mm[:ss]]`. Mês é gravado como `aaaa-mm`.
- Frações do QuickSight (0 a 1) viram percentual (0 a 100). Valor fora de 0 a 1 rejeita o arquivo: o formato do painel mudou.
- Reimportar um período **substitui** as linhas daquele período. Períodos fora do arquivo ficam, para o histórico não sumir.
- Linha que não se entende é contada e rejeitada, sem derrubar a importação. A importação devolve lidas, gravadas e rejeitadas (com as 5 primeiras razões).

## 1. Conformidade

Origem: dois visuais da aba Visão Geral, achados pelas colunas.

**1a. Situação por item e mês** (`conformidade_item_mes`)

| Campo canônico | Colunas aceitas no export | Tipo | Obrigatório |
|---|---|---|---|
| conglomerado | `conglomerado` | texto | sim |
| mes | `mês`, `mes_ref`, `mês de referência` | mês | sim |
| item | `item_label` (ex.: `2.3 · Atendimento de Tickets`; o código é o que vem antes do `·`) | texto | sim |
| situacao | `situação`, `% conformidade` (o painel chama assim) | `C` ou `NC` | sim |

Chave: `mes + item`. Grava só as linhas do conglomerado configurado.

**1b. Situação atual por item** (`conformidade_item_atual`)

| Campo canônico | Colunas aceitas | Tipo | Obrigatório |
|---|---|---|---|
| conglomerado | `conglomerado` | texto | sim |
| escopo | `escopo` (ex.: Resiliência, Qualidade de Dados) | texto | sim |
| item | `item` | texto | sim |
| situacao | `status_txt (custom)`, `status_txt`, `status`, `situação` | texto | sim |

Chave: `item`. Substitui tudo a cada importação.

## 2. Dynatrace

Arquivo `metricas_*.csv` (`metrica_rota_dia`):

| Campo canônico | Tipo | Obrigatório | Observação |
|---|---|---|---|
| dia | data | sim | |
| rota | texto | sim | |
| metodo | texto | não | |
| servico | texto | não | |
| requisicoes | inteiro | sim | |
| erros | inteiro | não | ausente = 0 |
| disponibilidade | % | não | ausente = `100 × (1 − erros ÷ requisicoes)` |
| latencia_p95_ms | número | não | |

Chave: `dia + rota + metodo`.

Arquivo `problemas_*.csv` (`problema_dynatrace`), opcional nesta fase: `problema` (id), `titulo`, `status`, `severidade`, `inicio`, `fim`, `rota`, `servico`. Aberto quando o status é `open`, `aberto`, `active` ou `ativo`.

## 3. Resiliência ([BSC] Resiliência de APIs)

Três visuais, um por aba, exportados da safra corrente (o valor mais novo do controle Referência):

| Item | Aba | Colunas usadas |
|---|---|---|
| 2.1 I, tempo de resposta | Tempo de Resposta | `endpoint`, `apis não conformes`, `dias fora do sla - 100%`, `dias fora do sla - 120%` |
| 2.1 II, disponibilidade | Disponibilidade | `endpoint`, `apis não conformes`, `dias fora do sla - diária`, `dias fora do sla - longa`, `disponiblidade` (o painel escreve assim) ou `disponibilidade` |
| 2.1 III, sobrecarga | Sobrecarga | `sobrecarga`, `dias fora do sla - 0,5%`, `dias fora do sla - 5%`, `status` |

Também: `dados publicados em:` (data da publicação). Limiares, se o CSV não trouxer: disponibilidade diária 95% e longa 99,5%.

Grava em `resiliencia_api_mes`: `mes`, `item`, `endpoint`, `nao_conforme` (bool, `apis não conformes > 0`), `dias_fora`, `disponibilidade` (só no 2.1 II), `publicado_em`.

## 4. IQD (Motor de Qualidade de Dados)

Visual "IQD por instituição", achado pelas colunas (`iqd_instituicao_mes`):

| Campo canônico | Coluna no export | Tipo | Obrigatório |
|---|---|---|---|
| conglomerado | `conglomerado` | texto | não (ausente = a instituição) |
| instituicao | `instituição participante` | texto | sim |
| mes | `data do cálculo` (ex.: `2026-10-01 00:00:00` vira `2026-10`) | mês | sim |
| iqd | `iqd` | fração 0 a 1, gravada em % | sim |
| conforme | `enquadramento` (`CONFORME` / `NÃO CONFORME`) | bool | não (ausente = `iqd ≥ 95`) |

Chave: `mes + instituicao`. Grava **todas** as instituições do ecossistema: o ranking precisa delas.

Derivados por mês:
- **Posição** da instituição do Dream Bank: `1 + quantas instituições têm IQD maior`, de `N` instituições no mês.
- **Mediana** e **quantas conformes** no ecossistema.

## Formato único da tela: `GET /api/saude`

```json
{
  "coletadoEm": "2026-12-17T08:00:00-03:00",
  "conformidade": {
    "sinal": "verde | amarelo | vermelho",
    "mesApurado": "2026-11",
    "itensNaoConformes": [{ "item": "2.1 II", "nome": "Disponibilidade" }],
    "previa": { "mes": "2026-12", "itensEmRisco": ["2.1 II"] }
  },
  "metricas": {
    "disponibilidade": { "atual": 99.62, "anterior": 99.41, "meta": 99.5 },
    "latenciaP95":     { "atual": 640,   "anterior": 710,   "meta": null },
    "iqd":             { "atual": 96.8,  "anterior": 95.9,  "meta": 95 }
  },
  "ranking": { "criterio": "IQD", "mes": "2026-11", "posicao": 7, "total": 42, "mediana": 94.1 },
  "importacoes": [{ "fonte": "dynatrace", "ultimaEm": "2026-12-17T07:40:00-03:00", "periodo": "2026-12-16" }]
}
```

Regras:
- **Sinal:** vermelho se algum item está `NC` no último mês apurado. Amarelo se está tudo `C`, mas a Resiliência tem API não conforme no mês corrente ou a disponibilidade do Dynatrace está abaixo da meta. Verde no resto.
- **Disponibilidade:** do último dia do Dynatrace, ponderada por requisições entre as rotas. O `anterior` é o dia anterior.
- **p95:** média dos p95 das rotas ponderada por requisições. É uma aproximação: p95 não se soma. Se o Dynatrace exportar o p95 do serviço inteiro, use esse.
- **IQD:** o do último mês importado da instituição do Dream Bank. O `anterior` é o mês anterior.
- **Importações:** a última de cada fonte. A tela avisa quando a importação passa da validade (Dynatrace 2 dias, QuickSight 35 dias).

## Visão por domínio: `GET /api/saude/dominios`

Responde: o Dream Bank está não conforme, mas **quais domínios puxam isso pra baixo?**

**Como cada dado chega no domínio.** A rota dá a família de API (`/open-banking/<familia>/v<n>`), e a família dá o domínio e o produto. O mapa é o `dominios.yaml` da V1, que vai como configuração. Ele já tem os domínios: cadastro, contas, cartão, crédito (empréstimos, financiamentos...), investimentos (renda fixa bancária, renda fixa crédito, fundos, Tesouro, renda variável), câmbio, seguros, pagamentos, consentimentos e plataforma.

| Número | Por domínio sai de | Observação |
|---|---|---|
| Disponibilidade e p95 | Dynatrace, rota → família | Igual ao geral, só que agrupado |
| Qualidade | **IQF** por família, da aba IQD do Motor de Qualidade de Dados | O IQD é da instituição inteira; o índice por família é o IQF (meta 95%) |
| Conformidade | Resiliência por endpoint (2.1) e IQF abaixo da meta (2.5) | O BACEN dá a conformidade da instituição, não do domínio. Por domínio, a tela mostra **quais APIs do domínio estão causando** o não conforme |

Fonte extra: o visual de IQF (`iqf_familia_mes`), com as colunas `instituição participante`, `famílias de apis`, `enquadramento`, `ticket_date` (mês) e as de sigla `(IQF)`, `(IR)`, `(IC)` e `(IA)`, em fração de 0 a 1. Ele já vem no mesmo export do IQD.

```json
{
  "dominios": [
    {
      "id": "investimentos", "nome": "Investimentos", "sinal": "vermelho",
      "metricas": { "disponibilidade": 99.1, "latenciaP95": 910, "iqf": 93.4 },
      "naoConformidades": [{ "item": "2.1 II", "api": "variable-incomes", "produto": "Renda variável" }],
      "produtos": [
        { "id": "renda_variavel", "nome": "Renda variável", "sinal": "vermelho",
          "metricas": { "disponibilidade": 98.7, "latenciaP95": 1200, "iqf": 91.0 } }
      ]
    }
  ]
}
```

A ordem é do domínio que mais pesa pro que menos pesa: primeiro o vermelho, depois o amarelo, e por último a pior disponibilidade. Quando o mapa de donos existir, cada produto ganha o dono, e essa lista vira a pauta de correção de cada time.

## Importação: `POST /api/importacoes/{fonte}`

`fonte` é `conformidade`, `dynatrace`, `resiliencia` ou `iqd`. Corpo multipart com um ou mais CSVs. A importação acha o visual pelas colunas, não pelo nome do arquivo.

Resposta:

```json
{ "fonte": "iqd", "lidas": 1260, "gravadas": 1254, "rejeitadas": 6,
  "motivos": ["linha 14: iqd vazio"], "periodo": { "de": "2026-06", "ate": "2026-11" } }
```

## Pontos a confirmar com o export real

1. Se a Resiliência já vem filtrada pela instituição do Dream Bank ou traz o ecossistema inteiro.
2. O p95 aparece na aba Tempo de Resposta do [BSC] Resiliência de APIs. A V1 só lia os dias fora do SLA, não o valor. Falta o nome da coluna do p95 no export. Se ela vier por API, o p95 da tela e da visão por domínio sai daí, que é o número que o BACEN vê, e o Dynatrace fica como visão diária.
3. Os nomes reais das colunas do export do Dynatrace (o contrato acima usa os canônicos).
4. Taxa de erro: o Dynatrace traz `requisicoes` e `erros`, então ela é calculável. Dá pra voltar a ser um dos números da tela, se fizer mais sentido que o IQD.
