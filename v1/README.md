# Sentinela OPF

Monitor da aderência do Dream Bank à jornada regulatória do Open Finance Brasil. O Sentinela coleta as fontes, transforma as falhas em incidentes, problemas e riscos e mostra, por fonte, a completude (o quanto já enxergamos) e a aderência. A manchete é o Monitoramento BACEN: o veredito de cada item do Manual de Monitoramento por mês, com a prévia do mês ainda não apurado.

As fontes ficam agrupadas pela origem:

- **Públicas**, sem login: catálogo OpenAPI, informes regulatórios, diretório de participantes e guia de UX.
- **Service Desk**: os chamados do SysAid e os anexos, de onde saem o MQD e o FVP.
- **Dashboards do QuickSight**: o Firefox headless exporta o CSV de cada visual, e as fontes leem o painel delas: histórico de chamados, PCM, IQD, veredito do Manual, gestão de desconformidades, planos de adequação e certificações.

## Telas

As telas moram no menu lateral do portal, com os filtros globais (Período, Domínio, BU e Squad) no topo. O tema é automático (segue o sistema), claro ou escuro, pela escolha no pé do menu, guardada no navegador.

Os prints são de uma história fictícia, inventada para eles e refeita com `uv run sentinela prints` (#68); nenhum vem de dado coletado. É o mês da API de Contas do Dream Bank: a versão 2.4.0 deixou a consulta de saldo lenta e com erros, o mês anterior fechou com o item 2.1 II (Disponibilidade) não conforme, o BACEN pediu um plano de adequação e a correção, a 2.4.1, subiu há 12 dias. Em paralelo, a API de Cartões de Crédito está atrás do marco da 2.3.0, a de Empréstimos tem 14 dias para a 2.5.0 com um campo obrigatório nulo no MQD, e o resto segue em ordem. Cada tela conta um pedaço da mesma história.

**Visão executiva (#62):** os indicadores do time (famílias regulatórias, endpoints monitorados, squads e domínios, incidentes abertos, gaps de API e entregas em andamento), cada um com a variação contra o período anterior e o link para a tela de origem; a saúde geral da plataforma, com o resumo do Monitoramento BACEN e a completude de cada fonte, por grupo; e as prioridades do trimestre, os itens abertos de cada frente.

![Visão executiva](docs/imagens/visao-executiva.png)

**Conformidade (#57):** a disponibilidade e o tempo de resposta do mês contra a meta do BACEN, as desconformidades, a tendência, o score por domínio, o mapa família × mês e o Monitoramento BACEN (veredito por item e mês e a prévia hachurada do mês corrente). Na história, o mês anterior fica abaixo da meta de 99,5% e a prévia do mês corrente já se recupera.

![Conformidade](docs/imagens/conformidade.png)

**Qualidade do dado (#58):** a PCM (reportes no prazo), o IQD, a qualidade mínima e os campos com falha dos logs do MQD e do FVP (nulo crítico, payload inválido e consistência), as rotas monitoradas com a situação, a incidência por domínio e o IQF por família.

![Qualidade do dado](docs/imagens/qualidade.png)

**Incidentes (#59):** a aba Visão junta os incidentes do Sentinela, os chamados do Service Desk e o ServiceNow: abertos, aging, reincidência, causa raiz mapeada e MTTR contra o período anterior, as classes (falha na API, degradação e indisponibilidade), a evolução mensal e os principais abertos com o responsável. As abas Problemas, Incidentes e A triar trazem o detalhe do núcleo.

![Incidentes](docs/imagens/incidentes.png)

**Riscos e planos:** os riscos por item do manual, do veredito, da prévia, dos planos de adequação e dos problemas, com o aceite até uma data.

![Riscos e planos](docs/imagens/riscos.png)

**Agenda regulatória (#60):** os marcos dos informes como demandas, com o status pela versão em produção e pelas mudanças planejadas, a linha do tempo com as entregas dos planos de adequação, as certificações pendentes e os prazos dos riscos do Sentinela e do Archer, e os indicadores de entregas, bloqueios, planos de ação e prazo médio.

![Agenda regulatória](docs/imagens/agenda.png)

**Painel do domínio (#63):** o dia a dia de um domínio, de uma BU ou de uma squad: a disponibilidade e o p95 do Dynatrace, a completude pelo IQF, as rotas em risco, a cobertura do contrato e a agenda do domínio, com as abas Minhas rotas, Qualidade do dado, Demandas regulatórias, Incidentes e Planos de ação. No print, o domínio Contas, com a rota de saldos em risco.

![Painel do domínio Contas](docs/imagens/painel-dominio.png)

**Cobertura (#61):** as famílias de API do diretório exigidas pelo perfil de obrigatoriedade contra as declaradas pelo Dream Bank, a cobertura por macrogrupo, o status geral (OK, Desvio ou Dependência externa), os gaps por domínio com a ação esperada, a concentração por prioridade e a lista dos gaps. Abaixo, as rotas do Dream Bank por domínio e produto, com os responsáveis.

![Cobertura](docs/imagens/cobertura.png)

**Fontes, aba Visão operacional:** as fontes em linhas, agrupadas pela origem, com o semáforo, a completude, a aderência, os problemas e a última coleta. O clique abre o detalhe da fonte numa gaveta.

![Visão operacional](docs/imagens/visao-operacional.png)

**Fontes, aba Coletas:** o que cada coleta enxerga e o que falhou, item a item, com o histórico das sincronizações. No print, os dashboards do QuickSight.

![Tela Coletas](docs/imagens/coletas.png)

## Como rodar no Linux

Pré-requisitos: Python 3.12 ou superior e o [uv](https://docs.astral.sh/uv/). A coleta do QuickSight também precisa do Firefox.

```bash
uv sync
uv run sentinela seed        # cria data/sentinela.db com fontes, regras, pendências e dados de exemplo
uv run sentinela servir      # abre em http://127.0.0.1:8000
```

### Como serviço

O `deploy/sentinela-opf.service` é uma unit do systemd do usuário que chama o `start.sh`. A aplicação não tem login: escute só no loopback ou numa rede privada sua, nunca em `0.0.0.0`.

```bash
cp deploy/sentinela-opf.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now sentinela-opf
journalctl --user -u sentinela-opf -f      # logs
```

Depois de mudar o código, reinicie o serviço com `systemctl --user restart sentinela-opf`, se não houver sincronização em andamento (`GET /api/sync`).

Outros comandos:

| Comando | O que faz |
|---|---|
| `uv run sentinela init-db [--do-zero]` | Cria o banco e aplica as migrações, sem dados de exemplo. |
| `uv run sentinela seed --sem-exemplos` | Carrega só as fontes, as regras e as pendências. |
| `uv run sentinela limpar-exemplos` | Remove todo dado marcado como exemplo. |
| `uv run sentinela sync` | Sincroniza todas as fontes pela linha de comando; recusa com outra sincronização em andamento. |
| `uv run sentinela sync --fonte <id> [--forcar]` | Sincroniza uma fonte só; `--forcar` refaz o que ainda está na validade. |
| `uv run sentinela sync --fonte quicksight --dashboard <id>` | Exporta um dashboard só do QuickSight. |
| `uv run sentinela regras` | Lista as regras; `regras calibrar <nome>` muda os limites e reavalia. |
| `uv run sentinela prints [--saida <pasta>]` | Refaz os prints do README com a história fictícia, num banco temporário, no Firefox headless; não lê nem grava `data/`. |
| `uv run pytest` | Roda os testes unitários, integrados e funcionais, sem rede. |
| `SENTINELA_TESTE_REDE=1 uv run pytest -m rede` | Testa o contrato com as fontes públicas reais. |
| `SENTINELA_TESTE_NAVEGADOR=1 uv run pytest -m navegador` | Testa o Firefox headless numa imitação local do QuickSight. |

## Configuração

- As fontes e as URLs ficam em `config/fontes.yaml`. Esse arquivo não aceita segredos.
- No Git, a instituição monitorada é o Dream Bank, com valores fictícios. Os reais (o conglomerado como cada painel o escreve, as raízes de CNPJ do grupo) ficam em `data/config.local.yaml`, fora do Git: copie `config/config.local.example.yaml` para lá e preencha.
- As credenciais ficam no cofre do sistema (Secret Service), lidas na hora da coleta. Para cadastrar:
  ```bash
  uv run keyring set sentinela-opf service_desk
  ```
- Os dados coletados ficam em `data/`, que fica fora do Git. Para mudar o local, use `SENTINELA_DATA`. Para usar outra configuração, use `SENTINELA_CONFIG`.

## Dados de exemplo

O `seed` gera dados de exemplo para as fontes, marcados com `exemplo = 1`. Eles aparecem com o selo "Exemplo" e ficam fora dos totais. O motor nunca agrupa exemplo com dado real, e o cartão passa a mostrar só o dado real assim que a fonte tem uma coleta real. Com `SENTINELA_SOMENTE_EXEMPLO=1`, só os coletores de exemplo rodam (a suíte de testes usa assim).

## Fontes públicas com coletor real

| Fonte | De onde vem | O que fica no banco | Completude |
|---|---|---|---|
| Catálogo OpenAPI | Página "Especificações de APIs" do portal | Uma linha por API, com a versão de referência, a candidata e o YAML em `data/catalogo/` | APIs com YAML ÷ APIs publicadas |
| Informes | Página "Repositório de Informes" do portal | Texto de cada informe (e-mails mascarados) e os marcos de prazo e versão extraídos | Informes com texto ÷ informes listados |
| Diretório | API pública do diretório de participantes | Participantes, marcas e endpoints, com o grupo Dream Bank marcado pela raiz do CNPJ | Participantes listados |
| Guia de UX | Versão mais nova do "Guia de Experiência do Usuário" no portal | Jornadas e boas práticas com o texto de cada página | Páginas com texto ÷ páginas vigentes |

O guia de UX tem aderência fixa. O catálogo, os informes e o diretório têm aderência fixa até o cruzamento ler os dados internos reais do Dream Bank (abaixo). O perfil de obrigatoriedade por marca é dado interno: copie `config/perfil_obrigatoriedade.example.yaml` para `data/perfil_obrigatoriedade.yaml` e preencha.

## Fontes internas do Dream Bank

As fontes internas (#20) são lidas de exports em CSV em `data/interno/<fonte>/`, o mais recente pelo nome. O `parametros.colunas` de cada fonte em `config/fontes.yaml` mapeia os nomes das colunas do export real.

| Fonte | Arquivos | O que vira |
|---|---|---|
| Catálogo interno (CMDB, pelo ADX) | `componentes*.csv` | Os componentes por rota, versão, marca, ambiente e owner |
| Dynatrace | `metricas*.csv`, `problemas*.csv` | Problema aberto vira incidente do 2.1; rota abaixo da meta, aviso |
| ServiceNow | `incidentes*.csv`, `mudancas*.csv` | Incidente aberto vira incidente a triar; a mudança diz quando a versão subiu |
| Archer | `riscos*.csv` | Prazo vencido e item com risco aberto sem risco corporativo viram aviso |
| Cruzamento | (o banco) | Versão atrás do marco, API ausente na marca e contrato divergente, como incidentes do 2.2 |

Para ver tudo funcionando sem os exports reais, gere a massa de exemplo e sincronize:

```bash
uv run sentinela interno gerar
for f in catalogo_interno dynatrace servicenow archer cruzamento; do uv run sentinela sync --fonte $f; done
```

A massa fica marcada com o arquivo `_exemplo` em cada pasta e aparece como exemplo. O gerador nunca sobrescreve uma pasta com exports reais.

## Cobertura dos dashboards do QuickSight

O coletor do QuickSight (#11) exporta o CSV de todos os visuais dos dashboards ligados para `data/quicksight/`. Cada fonte lê o painel dela do que já foi exportado, sem abrir o navegador:

| Fonte | Dashboard | Abas cobertas | Também lê |
|---|---|---|---|
| PCM (#12) | Monitoramento Operacional PCM | Envio de Reportes (D+1, meta de 95%) e Envio de Reportes até 7 dias (D+7, meta de 99%) | Os CSVs dos chamados da PCM no Service Desk, conferidos com o painel |
| IQD (#14) | Motor de Qualidade de Dados | IQD (IQD mensal por instituição e IQF por família de APIs, meta de 95%), IQD Desconformidade 95% (enquadramento do conglomerado) e Tickets MQD | Os chamados do MQD no Service Desk, conferidos com os tickets do painel |
| Veredito do Manual de Monitoramento (#31) | Painel Consolidador Métricas Regulatórias | Visão Geral: o veredito mensal de cada item do manual (C ou NC) e a situação de hoje, com o escopo | O IQD (item 2.5) e os reportes da PCM (item 2.4), conferidos com o veredito |
| Gestão de desconformidades do Manual (#13) | Área de gestão de desconformidades 2.0 | 2.2.I (situação, Diretório, Ambiente Produtivo e Marco por organização, agrupamentos do marco e a tabela diária das versões), 2.2.II (situação e chamados de FVP), 2.2.III (situação e verificações das modalidades), 2.2.IV (situação, Diretório e Ambiente Produtivo por marca e a tabela diária), 2.3 (situação e resumo dos chamados) e 2.6.I (situação por ciclo e jornadas) | O veredito oficial do item, conferido mês a mês com o painel |
| Planos de adequação do Manual (#43) | Indicadores de Monitoramento Regulatório e Governança Operacional - Participantes | Acompanhamento de Cronograma: a tabela de ações dos planos de adequação (chamado, item, situação e data final de cada entrega, ocorrência reiterada e situação do plano), para o degrau da consequência de cada item | Os chamados de Monitoração e Gestão de Consequência no Service Desk, conferidos com o cronograma |
| Certificações e publicações de APIs (#44) | Painel Geral de Certificações | Todas as abas de certificação e publicação: por certificação e marco, a situação da execução no marco e hoje, os testes, a publicação de cada API e a conformidade da publicação, com os totais do ecossistema | — |
| Histórico de chamados (#30) | Controle de Tickets do Service Desk (SysAid) | Visão Geral: a tabela de detalhes, com um chamado por linha (número, tipo de registro, categoria, datas, status, SLA, reaberturas, título, descrição, solução, pessoas, equipes e API), e a contagem por categoria, para conferir o total | Os chamados da API do Service Desk, conferidos com o painel nos abertos |
| Prévia do mês do Manual de Monitoramento (#35, na mesma fonte) | Monitoramento Preventivo | A tabela com um chamado por linha (prazo, encerramento, dentro ou fora do SLA, dobro do prazo, categoria e subcategoria), para a prévia dos itens 2.3, 2.2 II e 2.6.1 | Os reportes da PCM, para a prévia do item 2.4 |
| Prévia dos itens 2.1 (#36, na mesma fonte) | [BSC] Resiliência de APIs | Tempo de Resposta, Disponibilidade e Sobrecarga: o status por API (dias acima de 100% e 120% do SLA, dias fora do limiar diário e do longo, disponibilidade do mês) e por instituição (dias com HTTP 529 acima de 0,5% e 5%), na safra fechada e na corrente, que o coletor do QuickSight exporta de novo com o valor mais novo do controle Referência | O veredito oficial do 2.1, conferido com a safra fechada |
| Prévia dos itens 2.2 I, III e IV (#37, na mesma fonte) | Área de gestão de desconformidades 2.0 e Painel Geral de Certificações, lidos pelas fontes deles | As versões de API do último dia das tabelas diárias do 2.2.I e do 2.2.IV e os marcos de execução das certificações | O diretório de participantes de hoje: as versões publicadas e as APIs obrigatórias de cada papel |
| Prévia do item 2.5 (#38, na mesma fonte) | Motor de Qualidade de Dados, lido pela fonte IQD | O IQD do mês fechado (o enquadramento do conglomerado ou o IQD da instituição) e a aba Tickets MQD | Os chamados do MQD no Service Desk e no histórico de chamados; sem o IQD do mês, só a conta dos tickets, sem prévia |
| Prévia dos itens 2.6.2 (#39, na mesma fonte) | [BSC] Produtos | Taxa de Conversão: a taxa semanal pela PCM, a tolerância, o diagnóstico e as solicitações válidas de cada semana, na safra corrente de cada item do controle Item Monitorado, que o coletor do QuickSight exporta um a um | O veredito oficial do 2.6.2, conferido nos meses completos da safra |

A PCM ainda não lê as abas Reportes Não Enviados, Reportes Descartados, Qualidade dos Reportes e Monitoramento de Tickets. O IQD não lê as abas Qualidade do Participante (dados antigos; é a única com a taxa de sucesso diária), Qualidade de Dados e Operação. O veredito não lê os agregados da Visão Geral, que repetem o veredito, nem a aba Visão Instituição, que sai vazia (depende de um parâmetro escolhido na tela). A prévia não lê os outros visuais do Monitoramento Preventivo, que são recortes ou agregados da tabela de chamados, nem os campos de texto e de pessoa dela. A gestão de desconformidades não lê a aba 2.5, que fica com o IQD, nem as tabelas de chamados das abas (os chamados vêm do Service Desk, e a da 2.6.I traz o título e o analista). Os planos de adequação não leem as abas Status por Analista e Equipe de Atendimento, os KPIs, a tabela de deletados nem as colunas de pessoa e de texto livre da tabela de ações (especialista, título e descrição da ação e equipe). O histórico de chamados não lê as abas Estoque, GT e Squad Sandbox, que são recortes da mesma base, os KPIs e os gráficos. As certificações não leem o detalhe teste a teste (Analítico e avaliação por módulo), os KPIs e gráficos sem a coluna Conglomerado, nem as três tabelas de execução que o QuickSight exporta sem cabeçalho; de outra instituição, guardam só os totais. Os outros dashboards estão avaliados em [docs/inventario-quicksight.md](docs/inventario-quicksight.md) (#15), com a prioridade de cada um.

## Desenvolvimento

O fluxo e as regras do projeto estão em [AGENTS.md](AGENTS.md), e o comportamento de cada parte do sistema, em [docs/arquitetura.md](docs/arquitetura.md).
