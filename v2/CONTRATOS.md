# Sentinela OPF: contratos da tela de saúde

Pergunta que a tela responde: **como está a saúde do Dream Bank no Open Finance hoje?**

Fluxo: dentro do Dream Bank, você exporta os CSVs, importa no web app (C#), o banco guarda e a API entrega um JSON único pra tela. O que está aqui saiu do que a V1 já lê (`sentinela-opf-v1`). Os nomes reais da instituição ficam na configuração, nunca no código.

| Fonte | De onde sai o CSV | O que alimenta na tela |
|---|---|---|
| Conformidade | QuickSight, Painel Consolidador Métricas Regulatórias, aba Visão Geral | Sinal do topo |
| Resiliência | QuickSight, [BSC] Resiliência de APIs | Disponibilidade e p95 **oficiais** (o que o BACEN vê) e a prévia do 2.1 |
| Dynatrace | Export de métricas por rota e dia | Disponibilidade e p95 **de agora** (o que está acontecendo dentro do Dream Bank) |
| IQD | QuickSight, Motor de Qualidade de Dados, aba IQD | Número do IQD e ranking |

**A ideia central: oficial × agora.** O BACEN mostra a foto oficial, que chega atrasada. O Dynatrace mostra o agora. A tela põe os dois lado a lado, por número e por domínio, e o valor está na diferença: quando o agora já está fora da meta e o oficial ainda não pegou, é um **aviso antecipado**, para corrigir antes de virar não conformidade.

## Regras comuns de leitura (todas as fontes)

- UTF-8, com ou sem BOM. Separador `,` ou `;`, detectado pela primeira linha.
- Nome de coluna comparado sem diferença de caixa e sem espaço nas pontas.
- Cada fonte tem um **mapa de colunas** na configuração: campo canônico → nome da coluna no export. Sem mapa, vale o nome canônico. Mudou o export, muda só o mapa.
- Número aceita `99.5`, `99,5`, `1.234,5` e `%` no fim.
- Data aceita `aaaa-mm-dd[ hh:mm[:ss]]` e `dd/mm/aaaa[ hh:mm[:ss]]`. Mês é gravado como `aaaa-mm`.
- Frações do QuickSight (0 a 1) viram percentual (0 a 100). Vale para IQD, IQF e disponibilidade. Valor entre 1 e 1,01 é sobra de arredondamento do export: é aceito e limitado a 100%. Valor acima de 1,01 ou negativo recusa o arquivo, porque o painel provavelmente mudou de escala (ex.: `95` em vez de `0,95`).
- Reimportar um período **substitui** as linhas daquele período. Períodos fora do arquivo ficam, para o histórico não sumir.
- Linha que não se entende é contada e rejeitada, sem derrubar a importação. A importação devolve lidas, gravadas e rejeitadas (com as 5 primeiras razões).
- **Ausência nunca vira valor bom.** Campo vazio que decide saúde (erros, situação, não conformidade, disponibilidade, p95) fica **desconhecido**, nunca 0, `C` ou 100%. Desconhecido fica fora das médias e não conta como conforme.
- Se mais de 10% das linhas forem rejeitadas, a importação é recusada inteira: nada é gravado, e a resposta diz por quê. Um arquivo meio lido daria números bons com pouca base.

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

`situacao` diferente de `C` ou `NC` (vazio, "N/A", "Sem avaliação") vira **sem avaliação**, nunca `C`. Item que aparece em 1b (situação atual) ou em meses anteriores, mas não no mês apurado, também conta como sem avaliação naquele mês.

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
| erros | inteiro | não | ausente = **desconhecido** (nulo), nunca 0 |
| disponibilidade | % | não | ausente: calcula `100 × (1 − erros ÷ requisicoes)` **só se `erros` vier**. Sem os dois, fica nula |
| latencia_p95_ms | número | não | |

Chave: `dia + rota + metodo`.

O "agora" usa o **último dia completo** do arquivo. Um dia cortado no meio (export feito durante o dia) tem pouco volume e pode parecer saudável sem ser.

**Erro ausente não é erro zero.** Se a linha não traz `erros` nem `disponibilidade`, a disponibilidade dela fica nula, e não 100%. A linha continua valendo para requisições e p95. A importação aceita a linha, mas devolve um aviso com quantas linhas ficaram sem disponibilidade (ex.: `"412 linhas sem erros nem disponibilidade"`).

Arquivo `problemas_*.csv` (`problema_dynatrace`), opcional nesta fase: `problema` (id), `titulo`, `status`, `severidade`, `inicio`, `fim`, `rota`, `servico`. Aberto quando o status é `open`, `aberto`, `active` ou `ativo`.

## 3. Resiliência ([BSC] Resiliência de APIs)

Três visuais, um por aba, exportados da safra corrente (o valor mais novo do controle Referência):

| Item | Aba | Colunas usadas |
|---|---|---|
| 2.1 I, tempo de resposta | Tempo de Resposta | `endpoint`, `apis não conformes`, `dias fora do sla - 100%`, `dias fora do sla - 120%`, e o p95 (campo canônico `p95_ms`) |
| 2.1 II, disponibilidade | Disponibilidade | `endpoint`, `apis não conformes`, `dias fora do sla - diária`, `dias fora do sla - longa`, `disponiblidade` (o painel escreve assim) ou `disponibilidade` |
| 2.1 III, sobrecarga | Sobrecarga | `sobrecarga`, `dias fora do sla - 0,5%`, `dias fora do sla - 5%`, `status` |

O p95 entra no campo canônico `p95_ms`, em milissegundos. A importação aceita qualquer uma destas colunas, sem diferença de caixa: `p95_ms`, `p95 (ms)`, `p95`, `tempo de resposta p95`, `percentil 95`, `tempo de resposta (p95)`. Se o export usar outro nome, basta incluir no mapa de colunas da fonte, sem mudar código. A unidade vem do nome da coluna ou do mapa de colunas (`p95_ms` = milissegundos, `p95_s` = segundos), nunca do tamanho do valor: um p95 de 20 ms não pode virar 20 s.

Também: `dados publicados em:` (data da publicação). Limiares, se o CSV não trouxer: disponibilidade diária 95% e longa 99,5%.

Grava em `resiliencia_api_mes`: `mes`, `item`, `endpoint`, `nao_conforme` (bool, `apis não conformes > 0`; vazio = desconhecido, não conforme `false`), `dias_fora`, `disponibilidade` (só no 2.1 II), `p95_ms` (só no 2.1 I), `publicado_em`.

## 4. IQD (Motor de Qualidade de Dados)

Visual "IQD por instituição", achado pelas colunas (`iqd_instituicao_mes`):

| Campo canônico | Coluna no export | Tipo | Obrigatório |
|---|---|---|---|
| conglomerado | `conglomerado` | texto | não (ausente = a instituição) |
| instituicao | `instituição participante` | texto | sim |
| mes | `data do cálculo` (ex.: `2026-10-01 00:00:00` vira `2026-10`) | mês | sim |
| iqd | `iqd` | fração 0 a 1, gravada em % | sim |
| conforme | `enquadramento` (`CONFORME` / `NÃO CONFORME`) | bool | não (ausente = `iqd ≥ 95`) |

Chave: `mes + instituicao`. Se a instituição configurada não aparece no arquivo, a importação é recusada: sem ela, não há IQD nem posição.

**Outras instituições não são gravadas.** A importação lê o arquivo inteiro só para calcular os números do ecossistema, na memória, e depois descarta as linhas das outras instituições. No banco ficam apenas:
- as linhas da instituição configurada (o conglomerado do Dream Bank), em `iqd_instituicao_mes`;
- um agregado por mês, em `iqd_ecossistema_mes`: `mes`, `instituicoes` (N), `posicao` (`1 + quantas instituições têm IQD maior`), `mediana` e `conformes` (quantas estão conformes).

Nenhum nome, IQD ou enquadramento de outra instituição fica salvo. Para recalcular a posição de um mês, é preciso reimportar o arquivo daquele mês.

## Formato único da tela: `GET /api/saude`

```json
{
  "coletadoEm": "2026-12-17T08:00:00-03:00",
  "conformidade": {
    "sinal": "verde | amarelo | vermelho | cinza",
    "mesApurado": "2026-11",
    "itensNaoConformes": [{ "item": "2.1 II", "nome": "Disponibilidade" }],
    "previa": { "mes": "2026-12", "itensEmRisco": ["2.1 II"] }
  },
  "metricas": {
    "disponibilidade": {
      "meta": 99.5,
      "oficial": { "valor": 99.71, "anterior": 99.41, "mes": "2026-12", "apisNaoConformes": 0 },
      "agora":   { "valor": 99.32, "anterior": 99.58, "dia": "2026-12-16" },
      "divergencia": "antecipada"
    },
    "latenciaP95": {
      "meta": null,
      "oficial": { "valor": 640, "anterior": 710, "mes": "2026-12", "apisNaoConformes": 1 },
      "agora":   { "valor": 690, "anterior": 655, "dia": "2026-12-16" },
      "divergencia": "nenhuma"
    },
    "iqd": {
      "meta": 95,
      "oficial": { "valor": 96.8, "anterior": 95.9, "mes": "2026-11" },
      "agora": null,
      "divergencia": null
    }
  },
  "ranking": { "criterio": "IQD", "mes": "2026-11", "posicao": 7, "total": 42, "mediana": 94.1 },
  "importacoes": [{ "fonte": "dynatrace", "ultimaEm": "2026-12-17T07:40:00-03:00", "periodo": "2026-12-16" }]
}
```

Regras:
- **Sinal:** avaliado nesta ordem, e vale o primeiro que bater:
  1. `cinza` se a Conformidade nunca foi importada (ver "Sem dados"). Nada abaixo é avaliado.
  2. `vermelho` se algum item está `NC` no último mês apurado.
  3. `amarelo` se está tudo `C`, mas a Resiliência tem API não conforme no mês corrente ou alguma métrica está com divergência `antecipada`.
  4. `amarelo` se não há `NC`, mas algum item está **sem avaliação** no mês apurado.
  5. `verde` só quando a Conformidade existe e todos os itens do último mês apurado estão `C`. Verde nunca é o valor padrão.
  
  O Dynatrace nunca muda o sinal sozinho: sem Conformidade, ele não tira o sinal do cinza.
- **Oficial:** sai da Resiliência, safra corrente. Disponibilidade é a média das APIs da aba Disponibilidade; p95 é a média do `p95_ms` das APIs da aba Tempo de Resposta. O painel não traz requisições, então a média é simples. API com valor vazio fica fora da média; se nenhuma tem valor, o `oficial` daquela métrica vem `null`. `apisNaoConformes` conta as APIs com `apis não conformes > 0`, e `apisSemAvaliacao` conta as desconhecidas. O `anterior` é a safra fechada.
- **Agora:** sai do último dia completo do Dynatrace, ponderado por requisições entre as rotas. Rota com disponibilidade nula fica fora da média; se nenhuma rota do dia tem disponibilidade, o `agora` da disponibilidade vem `null` (ver "Sem dados"), nunca 100%. p95 ponderado é aproximação, porque p95 não se soma; se o Dynatrace exportar o p95 do serviço inteiro, use esse. O `anterior` é o dia anterior.
- **Divergência:** `antecipada` quando o agora está fora da meta e o oficial está dentro (o aviso antecipado); `recuperando` quando o oficial está fora e o agora já voltou pra dentro; `nenhuma` quando os dois concordam. Sem meta, compara a variação: o agora piorando mais de 15% contra o oficial também é `antecipada`.
- **IQD:** só existe oficial, o do último mês importado. Não há fonte interna de qualidade de dado nesta fase, então `agora` e `divergencia` vêm nulos.
- **Importações:** a última de cada fonte. A tela avisa quando a importação passa da validade (Dynatrace 2 dias, QuickSight 35 dias).

## Sem dados

Regra de ouro: **falta de dado nunca aparece como verde.** Dado ausente parecendo saúde é o pior erro que a tela pode cometer.

Há dois casos, e a API diz qual é:

| Caso | Quando | O que a API devolve | O que a tela mostra |
|---|---|---|---|
| Nunca importado | A fonte nunca teve importação | O campo que depende dela vem `null`, e a importação vem com `ultimaEm: null` | Cinza, "Sem dados", e o pedido "Importe os dados de <fonte>" |
| Desatualizado | Teve importação, mas passou da validade | O último valor, com `desatualizado: true` e `dadosDe` (data da importação) | A última cor, com o aviso "Dados de <data>" |

Regras por parte da tela:
- **Sinal da conformidade:** `cinza` quando a fonte Conformidade nunca foi importada. Nesse caso vem `"semDados": "nunca_importado"` e `mesApurado`, `itensNaoConformes` e `previa` vêm `null`. Se a Conformidade existe, mas a Resiliência ou o Dynatrace não, o sinal segue a regra normal, só que sem a parte do amarelo que depende da fonte que falta.
- **Métricas:** `oficial` ou `agora` vêm `null` quando a fonte nunca foi importada. Com qualquer lado nulo, `divergencia` vem `null`, porque não há com o que comparar. Com os dois lados nulos, a métrica inteira vem com `"semDados": "nunca_importado"`.
- **Ranking:** vem `null` sem IQD importado.
- **Domínios:** um domínio sem nenhum dado vem com `sinal: "cinza"`. Um domínio com só um dos lados segue a regra das métricas. Se nenhuma fonte foi importada, a lista vem vazia.
- **Importações:** a lista traz sempre as quatro fontes, até as que nunca foram importadas (`ultimaEm: null`, `periodo: null`).
- **Desatualizado:** cada bloco (`conformidade`, cada métrica e `ranking`) pode trazer `desatualizado: true` e `dadosDe`. A API calcula a validade, e a tela só mostra o aviso.

Exemplo, primeiro uso, com só o Dynatrace importado:

```json
{
  "coletadoEm": "2026-12-17T10:00:00-03:00",
  "conformidade": { "sinal": "cinza", "semDados": "nunca_importado", "mesApurado": null, "itensNaoConformes": null, "previa": null },
  "metricas": {
    "disponibilidade": { "meta": 99.5, "oficial": null, "agora": { "valor": 99.81, "anterior": 99.74, "dia": "2026-12-16" }, "divergencia": null },
    "latenciaP95":     { "meta": null, "oficial": null, "agora": { "valor": 720, "anterior": 745, "dia": "2026-12-16" }, "divergencia": null },
    "iqd":             { "meta": 95, "oficial": null, "agora": null, "divergencia": null, "semDados": "nunca_importado" }
  },
  "ranking": null,
  "importacoes": [
    { "fonte": "dynatrace",    "ultimaEm": "2026-12-17T07:40:00-03:00", "periodo": "2026-12-16" },
    { "fonte": "resiliencia",  "ultimaEm": null, "periodo": null },
    { "fonte": "conformidade", "ultimaEm": null, "periodo": null },
    { "fonte": "iqd",          "ultimaEm": null, "periodo": null }
  ]
}
```

## Visão por domínio: `GET /api/saude/dominios`

Responde: o Dream Bank está não conforme, mas **quais domínios puxam isso pra baixo?**

**Como cada dado chega no domínio.** A rota dá a família de API (`/open-banking/<familia>/v<n>`), e a família dá o domínio e o produto. Rota que não casa com nenhum domínio vai para o grupo **Sem domínio**, que aparece na lista como qualquer outro. Nunca é descartada: uma rota falhando sem domínio não pode sumir da tela. O mapa é o `dominios.yaml` da V1, que vai como configuração. Ele já tem os domínios: cadastro, contas, cartão, crédito (empréstimos, financiamentos...), investimentos (renda fixa bancária, renda fixa crédito, fundos, Tesouro, renda variável), câmbio, seguros, pagamentos, consentimentos e plataforma.

| Número | Por domínio sai de | Observação |
|---|---|---|
| Disponibilidade e p95 oficiais | Resiliência, endpoint → família | A mesma conta do geral, agrupada por domínio |
| Disponibilidade e p95 de agora | Dynatrace, rota → família | A mesma conta do geral, agrupada por domínio |
| Qualidade | **IQF** por família, da aba IQD do Motor de Qualidade de Dados | O IQD é da instituição inteira; o índice por família é o IQF (meta 95%) |
| Conformidade | Resiliência por endpoint (2.1) e IQF abaixo da meta (2.5) | O BACEN dá a conformidade da instituição, não do domínio. Por domínio, a tela mostra **quais APIs do domínio estão causando** o não conforme |

Fonte extra: o visual de IQF (`iqf_familia_mes`), com as colunas `instituição participante`, `famílias de apis`, `enquadramento`, `ticket_date` (mês) e as de sigla `(IQF)`, `(IR)`, `(IC)` e `(IA)`, em fração de 0 a 1. Ele já vem no mesmo export do IQD. Aqui também só as linhas da instituição configurada são gravadas.

```json
{
  "dominios": [
    {
      "id": "investimentos", "nome": "Investimentos", "sinal": "vermelho",
      "metricas": {
        "disponibilidade": { "oficial": 99.6, "agora": 99.1, "divergencia": "antecipada" },
        "latenciaP95":     { "oficial": 840,  "agora": 910,  "divergencia": "nenhuma" },
        "iqf":             { "oficial": 93.4, "agora": null, "divergencia": null }
      },
      "naoConformidades": [{ "item": "2.1 II", "api": "variable-incomes", "produto": "Renda variável" }],
      "produtos": [
        { "id": "renda_variavel", "nome": "Renda variável", "sinal": "vermelho",
          "metricas": {
            "disponibilidade": { "oficial": 99.2, "agora": 98.7, "divergencia": "antecipada" },
            "latenciaP95":     { "oficial": 1100, "agora": 1200, "divergencia": "nenhuma" },
            "iqf":             { "oficial": 91.0, "agora": null, "divergencia": null } } }
      ]
    }
  ]
}
```

A divergência segue a mesma regra do geral, domínio a domínio. A ordem é do domínio que mais pesa pro que menos pesa: primeiro o vermelho, depois o amarelo (o aviso antecipado entra aqui), e por último a pior disponibilidade. Quando o mapa de donos existir, cada produto ganha o dono, e essa lista vira a pauta de correção de cada time.

## Importação: `POST /api/importacoes/{fonte}`

`fonte` é `conformidade`, `dynatrace`, `resiliencia` ou `iqd`. Corpo multipart com um ou mais CSVs. A importação acha o visual pelas colunas, não pelo nome do arquivo.

Resposta:

```json
{ "fonte": "iqd", "lidas": 1260, "gravadas": 1254, "rejeitadas": 6,
  "motivos": ["linha 14: iqd vazio"], "periodo": { "de": "2026-06", "ate": "2026-11" } }
```

## Pontos a confirmar com o export real

1. Se a Resiliência já vem filtrada pela instituição do Dream Bank ou traz o ecossistema inteiro.
2. O p95 oficial vem da aba Tempo de Resposta do [BSC] Resiliência de APIs, no campo `p95_ms` (seção 3). A V1 não lia esse valor, então a lista de nomes aceitos é uma aposta: se o primeiro export vier com outro nome, inclua no mapa de colunas.
3. Os nomes reais das colunas do export do Dynatrace (o contrato acima usa os canônicos).
4. Taxa de erro: o Dynatrace traz `requisicoes` e `erros`, então ela é calculável. Dá pra voltar a ser um dos números da tela, se fizer mais sentido que o IQD.
