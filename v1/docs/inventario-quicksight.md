# Inventário dos dashboards do QuickSight (#15)

Este documento avalia os 33 dashboards que o QuickSight do Open Finance mostra ao Dream Bank, com base no que a coleta da #11 exportou em 17/11/2026. Ele não traz nenhum dado: só o nome do painel, as abas e o tipo de conteúdo. O nome dos dashboards pode ir ao Git (decisão de 17/11/2026); o conteúdo dos CSVs, nunca.

## Como ler as colunas

- **Recorte:**
  - *Dream Bank*: o QuickSight já filtra o painel para o conglomerado do participante.
  - *Ecossistema*: traz todas as instituições, com o Dream Bank entre elas.
  - *Agregado*: só totais do ecossistema, sem coluna de participante.
- **CSV:**
  - *sim*: todo visual com dado exporta.
  - *em parte*: entre parênteses, os visuais sem o menu de exportação ("sem menu" na tela Coletas) e os que ficam atrás de outro visual ("encobertos").
  - *não*: o painel não entrega dado.
- **Prioridade:**
  - *lido*: já tem fonte no Sentinela.
  - *alta*: virou issue.
  - *média* ou *baixa*: fica registrado aqui, sem issue.
  - *fora*: a ingestão está desligada na tela Coletas, com o motivo.

## Já lidos por uma fonte

| Dashboard | O que mostra | Recorte | CSV | Fonte do Sentinela | Prioridade |
|---|---|---|---|---|---|
| Painel Consolidador Métricas Regulatórias | O veredito mensal (C ou NC) de cada item do Manual de Monitoramento e a situação de hoje | Dream Bank | sim | `portal_dados`, o veredito do manual (#31). É o "portal de dados" da pendência antiga, resolvida em 17/11/2026 | lido |
| Monitoramento Preventivo | Os chamados do monitoramento preventivo, com prazo, SLA e dobro do prazo | Dream Bank | em parte (1 sem menu) | `portal_dados`, a prévia do mês (#35) | lido |
| [BSC] Resiliência de APIs | As notas de resiliência por safra e por pilar: disponibilidade, tempo de resposta, sobrecarga e reporte, com o detalhe por API | Dream Bank, com as contagens do ecossistema | em parte (36 sem menu) | `portal_dados`, a prévia do 2.1 I, II e III (#36), pelas safras fechada e corrente (controle Referência) | lido |
| Área de gestão de desconformidades 2.0 | Uma aba por item do manual, com o porquê de cada mês | Dream Bank | em parte (6 sem menu) | `desconformidades` (#13) | lido |
| Monitoramento Operacional PCM | Os reportes da PCM em D+1 e D+7, os não enviados, os descartados e a qualidade | Dream Bank | em parte (7 sem menu, 10 encobertos) | `pcm` (#12) | lido |
| Motor de Qualidade de Dados | O IQD e o IQF por mês, o enquadramento do conglomerado e os tickets do MQD | Ecossistema (o IQD de todas as instituições) | em parte (17 sem menu, 6 encobertos) | `iqd` (#14) | lido |
| Indicadores de Monitoramento Regulatório e Governança Operacional - Participantes | As ocorrências reiteradas, o status do plano de adequação, o cronograma de entregas e o SLA dos chamados do monitoramento | Dream Bank | em parte (31 sem menu) | `planos_adequacao` (#43), pela tabela de ações do Acompanhamento de Cronograma (degrau da consequência de cada item) | lido |
| Painel Geral de Certificações | A execução das certificações e a publicação de cada API, com os marcos, uma aba por frente (Pagamentos V5.0.0, JSR, Pagamentos Automáticos, FAPI, CIBA, Investimentos, dados abertos, crédito, contas e cartão) | Ecossistema (só os totais vão ao banco) | em parte (2 sem menu, 1 encoberto, 3 tabelas sem cabeçalho no CSV) | `certificacoes` (#44), pelas tabelas de execução e publicação com a coluna Conglomerado | lido |
| [BSC] Produtos | O panorama e a comparação com o ecossistema por produto: taxa de conversão, efetivação de pagamento, resiliência e notas. A Visão Geral sai vazia, porque depende da instituição escolhida na tela | Ecossistema | em parte (40 sem menu) | `portal_dados`, a prévia do 2.6.2 I, II e III (#39), pela aba Taxa de Conversão na safra corrente (controle Referência) de cada item do controle Item Monitorado | lido |
| Controle de Tickets do Service Desk (SysAid) | A operação do Service Desk por grupo de atendimento (estoque, SLA, evolução e reexecução), com o histórico dos chamados encerrados que a API do Service Desk não devolve | Dream Bank (os abertos batem com a API do Service Desk) | em parte (58 sem menu, 14 encobertos) | `historico_chamados` (#30), pela tabela de detalhes da Visão Geral | lido |

## Avaliados na #15

| Dashboard | O que mostra | Recorte | CSV | Fonte do Sentinela | Prioridade |
|---|---|---|---|---|---|
| Taxa de conversão Planilha vs PCM | A taxa de conversão pelo server e pelo client, com o numerador e o denominador, o estoque de consentimentos e a qualidade dos dados, da segurança e dos pagamentos | Dream Bank | em parte (18 sem menu) | Nenhuma: é mensal e estava parado em 09/2026; a #39 usou a taxa semanal do [BSC] Produtos | baixa |
| Monitoramento da FVP - Instituições | Os testes da FVP por ciclo (restrito e aberto), a taxa de sucesso, os testes de longa duração não conformes, quem executa e as notas da instituição | Dream Bank, com a média da cadeira | em parte (1 sem menu) | Complemento do `fvp` (#10) e do 2.2 II, que a #13 já explica | média |
| Painel de Qualidade de Reporte PJ | A completude semanal dos reportes PJ por métrica e produto, com mapa de calor e detalhamento | Dream Bank | em parte (4 sem menu) | Complemento da `pcm` (2.4) | média |
| Monitoramento da Jornada do Cliente – Participantes | Os ciclos de UX: sucesso na jornada, efetivadas na primeira tentativa e conformidade por papel (receptora, detentora, PJ) | Dream Bank | em parte (14 sem menu, 3 encobertos) | Complemento do 2.6.1, que a #13 já explica por ciclo e jornada | baixa |
| NOTAS FVP e UX  Instituições | As notas de UX, FVP e IQD da instituição ao longo do tempo, com a média da cadeira | Ecossistema | sim | Repete o IQD (#14) e as notas do [BSC] Produtos | baixa |
| Monitoramento Sintético | A disponibilidade por grupo, família e endpoint dos monitores sintéticos e os chamados de observabilidade | Agregado | em parte (8 sem menu) | Nenhuma: sem coluna de participante | baixa |
| Painel Integrado - Jornanda Otimizada | O piloto da Jornada Otimizada (JSR e JO): sucesso por organização, pareamento das chamadas, FVP, chamados do go live, UX e certificação | Ecossistema | em parte (3 sem menu, 4 encobertos) | Nenhuma: acompanhamento de produto | baixa |
| Painel Integrado - Pagamentos Automáticos | O piloto do Pix Automático: pareamento, liquidação, qualidade das chamadas, funil, versões, FVP e chamados | Ecossistema | em parte (8 sem menu, 3 encobertos) | Nenhuma: acompanhamento de produto | baixa |
| Painel Integrado - Portabilidade | O piloto da portabilidade de crédito: publicação, certificação, FVP, qualidade das chamadas, chamados e os indicadores de solicitações | Ecossistema | em parte (3 sem menu) | Nenhuma: acompanhamento de produto | baixa |
| Painel de Pagamentos V5.0.0 | As chamadas, a criação e a liquidação de pagamentos na versão 5 | Agregado | em parte (1 sem menu) | Nenhuma: sem coluna de participante | baixa |
| Painel integrado - Recursos e Operações de Crédito | A execução das certificações de recursos e operações de crédito | Agregado | sim | Nenhuma; a #44 cobre as certificações | baixa |
| Acompanhamento de JO | A execução das certificações de consentimento e da Jornada Otimizada | Ecossistema | sim | Nenhuma; a #44 cobre as certificações | baixa |

## Desligados

| Dashboard | O que mostra | Recorte | CSV | Fonte do Sentinela | Prioridade |
|---|---|---|---|---|---|
| FVP - Painel | Nada: o painel foi descontinuado pelo Open Finance | — | não | `fvp` pelos logs do Service Desk (#10); o painel novo exige pedir acesso por formulário | fora |
| Execuções FVP Manual | Nada: descontinuado | — | não | Idem | fora |
| Execuções FVP Manual - Com longa duração | Nada: descontinuado | — | não | Idem | fora |
| [Historico] Área de gestão de desconformidades 2.0 | O histórico do painel de desconformidades | Dream Bank | em parte (4 sem menu, 1 encoberto) | Nenhuma: a #13 guarda os meses que já leu | fora |
| Painel Integrado - Pagamentos v4.0.0 | A versão antiga do painel de pagamentos | — | não exportado | Nenhuma: o Painel de Pagamentos V5.0.0 substitui | fora |
| Painel Integrado - Jornada sem Redirecionamento | O piloto da jornada sem redirecionamento | Ecossistema | não: o CSV não chega no prazo | Nenhuma: muito erro e pouca relevância por enquanto | fora |
| Painel Integrado - Novos Entrantes | Os novos entrantes do ecossistema | Ecossistema | não: o CSV não chega no prazo | Nenhuma: desnecessário | fora |
| Acompanhamento CNPJ Alpha | O acompanhamento de um projeto encerrado | — | sim | Nenhuma: projeto encerrado | fora |
| Acompanhamento Receptoras - PJ | O acompanhamento de um projeto encerrado | — | sim | Nenhuma: projeto encerrado | fora |
| Acompanhamento de PC - Consignado Federal | O acompanhamento de um projeto encerrado | — | sim | Nenhuma: projeto encerrado | fora |
| Detalhamento Drop - PJ | O acompanhamento de um projeto encerrado | — | sim | Nenhuma: projeto encerrado | fora |

## Próximos passos

- **Prioridade alta:**
  - a #43 (ocorrências reiteradas e planos de adequação), a #44 (certificações), a #30 (histórico de chamados), a #36 (safra corrente do [BSC] Resiliência de APIs) e a #39 (taxa de conversão do [BSC] Produtos) foram concluídas, e os painéis passaram para "Já lidos";
  - nenhuma outra pendente.
- **Média e baixa:** ficam aqui até um caso de uso pedir. Os painéis de produto (Painéis Integrados) só passam a valer se o Dream Bank entrar no piloto correspondente.
- **Dashboard novo:** um painel que aparecer na lista do QuickSight entra ligado na coleta e deve ganhar uma linha aqui.
