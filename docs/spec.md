# Sentinela OPF: arquitetura por contrato

## Contexto

Hoje existem dois sistemas:

- **Sentinela OPF v1** (`danmendesdev/sentinela-opf-v1`, Python): é o monitor de aderência regulatória do Dream Bank ao Open Finance e cobre o Manual de Monitoramento inteiro. Nos chamados, só lista os do Service Desk e manda para uma fila a triar.
- **openfinance-incident-intelligence** (`caetanopsn/openfinance-incident-intelligence`, .NET 10): é o motor de chamados do Service Desk. Tem triagem por IA, classificação JEV, agrupamento em problemas e revisão humana.

Na companhia, os dois viram um repositório só. A stack padrão lá é .NET, com suporte também a Python. Em vez de escolher uma linguagem agora, o sistema é definido por **domínios, contratos e testes de conformidade**. Com isso bem definido, o código de qualquer parte pode ser refeito em qualquer linguagem: se é fácil de fazer, é fácil de refazer.

## Pontos-chave

1. **Catálogo fechado de fontes.** Nenhum coletor se registra sozinho. Primeiro definimos a fonte e o contrato dela, e só então a implementação é delegada.
2. **O coletor devolve o dado da fonte, tipado.** Quem traduz o dado em incidente, problema e risco é o núcleo.
3. **O contrato é do dado, não do sistema de origem.** O `Chamado`, por exemplo, vem da API do SysAid e do histórico do QuickSight.
4. **Todo coletor é verificável, em dois níveis:**
   - homologação contra uma fonte simulada num ambiente efêmero;
   - vigilância em produção, com quarentena da coleta reprovada.
5. **Evidências ficam fora do banco:** o log da FVP é guardado num repositório de evidências endereçado pelo hash, com implementação trocável.
6. **As saídas são conectores de saída** distintos, cada um com o seu contrato.

## Para validar

Os itens seguem a ordem da entrevista. Cada um traz o problema, as opções e a recomendação; a decisão é registrada aqui, com a data, e entra na tabela da seção 1.

- [x] **1. Linguagem do núcleo.** As implementações das fontes podem ser em qualquer linguagem, mas o núcleo é um só: traduz o dado em incidente, problema e risco, aplica as políticas, guarda o banco e expõe a API.
  - **A. .NET.** É a stack padrão da companhia e não pede exceção. A parte mais difícil de reescrever, a esteira do Caetano com revisão humana e estado por ticket, já está nela (34 mil linhas, metade de testes). A v1 #20 já previa portar o projeto para .NET.
  - **B. Python.** É onde está o núcleo do v1: o motor de detecções, os riscos e as telas. Usa o suporte secundário da companhia.
  - **Restrição do dono:** a máquina de desenvolvimento tem 7,6 GB de RAM e costuma estar perto do limite. O que pesa no .NET é o build: um `dotnet build` pode passar de 1 a 2 GB, e dá para conter com `-m:1`, sem compilador residente, `dotnet build-server shutdown` no fim e sem IDE. Uma API ASP.NET Core parada ocupa de 100 a 200 MB, como um FastAPI. O app do Caetano pesa por outros motivos: DuckDB (limite de 2 GB), ClamAV (limite de 4 GB) e Docker. Pela arquitetura por contrato, fontes, simuladores e conformidade podem rodar em Python localmente, e só o núcleo seria .NET. A linguagem roda em produção na companhia por anos, então a máquina de hoje pesa no dia a dia, mas não no destino.
  - **Medição (24/11/2026):** app do Caetano (commit `3c352b8`, SDK 10.0.201), sem Docker e sem ClamAV, com cada etapa num cgroup limitado a 2 GB e sem swap. Nenhuma etapa bateu o limite. "Pico" é a soma do RSS dos processos.

    | Etapa | Tempo | Pico de RAM |
    |---|---|---|
    | `dotnet restore` da API | 21 s | 326 MB |
    | Build da API, econômico (`-m:1`, `-nodeReuse:false`, `UseSharedCompilation=false`) | 37 s | 553 MB |
    | Build dos testes, padrão | 18 s | 936 MB, e mais 693 MB de compilador e nós do MSBuild que ficam residentes até `dotnet build-server shutdown` |
    | Suíte de testes (1.164 testes; 1 falha, `AT075_CodexCatalogAndMediaNeverReadOrContactOpenRouter`, não investigada) | 3 min 49 s | 1,4 GB |
    | API no ar, parada, banco vazio, fora do container | 90 s | 153 MB |
    | API no ar pelo `docker compose`, banco vazio | — | 95 MB (web: 10 MB) |

    Para comparar, o v1 em produção local teve pico de 150 MB desde que subiu. O teto da API em uso vem da configuração: DuckDB limitado a 256 MB e heap do .NET a 30% da memória (`DOTNET_GCHeapHardLimitPercent=1E`). No container de 2 GB do compose, isso dá cerca de 600 MB; fora do container, os 30% valem sobre a RAM inteira (2,3 GB nesta máquina), e é preciso fixar um limite absoluto (`DOTNET_GCHeapHardLimit`). Não há medição com volume real: o app não tem modo demonstração, e a massa sintética dos testes tem poucos chamados.

    **Leitura:** na máquina do dono, o .NET pesa no build e nos testes, não no app rodando. Com 4 GB livres tudo cabe; com 2 GB livres, a suíte e as sobras do build ficam no limite. Isso se contorna com build num processo só, sem compilador residente, `dotnet build-server shutdown` no fim e testes num cgroup limitado.
  - **Recomendação:** A. A medição não encontrou impedimento, desde que a esteira local use os cuidados da leitura acima.
  - **Decisão (24/11/2026): A, .NET 10.**
- [ ] **2. Comunicação entre o núcleo e as implementações.**
  - **A. Processo com JSON no stdin/stdout.** Cada implementação é um executável qualquer, com um manifesto (nome, comando, credenciais de que precisa, o que devolve), que escreve a saída em JSON ou JSONL. É o padrão dos conectores do Singer e do Airbyte. Não precisa de servidor nem de porta, e o núcleo controla quando roda.
  - **B. HTTP.** Cada implementação é um serviço com endpoint. Serve melhor a quem já roda como serviço, mas cada fonte passa a ser um processo vivo a operar.
  - **Recomendação:** A. Com ela decidida, o envelope do item 10 entra no `contracts/README.md`.
- [ ] **3. Onde ficam a esteira do Caetano (triagem por IA, JEV, agrupamento) e a revisão humana.**
  - **A. Enriquecedores orquestrados pelo núcleo.** Um enriquecedor recebe um dado e devolve uma decisão com confiança (problema, origem, produto, item do Manual). A regra por texto do v1 e a triagem com IA e JEV do Caetano viram enriquecedores do mesmo tipo. O núcleo aplica a política de aceite (por exemplo, `jev-quality-1`: probabilidade de pelo menos 85% e 20 pontos de vantagem; abaixo disso, revisão humana) e é o dono da revisão humana e da fila a triar.
  - **B. A esteira inteira dentro do núcleo,** como no app do Caetano hoje.
  - **Anti-pitch da A:** a esteira não é só um coletor. Tem estado por ticket, travas de revisão e reprocessamento, e o núcleo precisa orquestrar essas etapas; é a parte que mais custa redesenhar.
  - **Recomendação:** A, com o núcleo orquestrando as etapas e guardando o estado.
- [ ] **4. Texto e pessoas do `Chamado`.** O v1 grava título, descrição, solução e pessoas desde a #54, porque roda dentro do Dream Bank. O app do Caetano redige a PII antes de gravar e nunca manda pessoa para a IA.
  - **A.** Sempre o texto completo. **B.** Sempre redigido. **C.** O contrato oferece `text_policy` (`full`, `redacted`, `none`), e o núcleo configura por ambiente.
  - **Recomendação:** C, com `redacted` como padrão e `full` só dentro do Dream Bank. O `F1` já está escrito assim (item 1 de "Para validar").
- [ ] **5. IA externa com dado real do Dream Bank.** No app do Caetano, a IA não é local: o OpenRouter (padrão na triagem e no agrupamento) e o Codex (alternativa de desenvolvimento, com modelo da OpenAI) mandam o texto do chamado para fora, e o JEV é um serviço externo da TypeSafe (`POST https://api.typesafe.ai/v1/systemone`), sem opção local. Os gates `GATE-JEV` e `GATE-SECURITY` dele estão abertos, e a v1 #21 já manda conferir as regras de LLM do Dream Bank.
  - **A.** Liberar com o aval de compliance. **B.** Só IA aprovada pela companhia. **C.** Sem IA com dado real; só regras e revisão humana.
  - **Recomendação:** não é decisão técnica. Levar a compliance antes de produção; até lá, IA só com dado fictício, e a esteira precisa funcionar na opção C.
- [ ] **6. Granularidade do Dynatrace:** só o diário, ou também o intraday (v1 #64)?
  - **Recomendação do `F12`:** os dois no mesmo contrato, com o intraday como operação planejada, fora da conformidade até existirem o acesso à API e a decisão de compliance sobre o token.
- [ ] **7. Separar o guia de UX do catálogo de APIs numa fonte própria (F17).**
  - **A.** Um contrato só, como está no catálogo. **B.** Dois: o `F10` fica com o catálogo de APIs e o guia de UX vira F17.
  - **Recomendação do `F10`:** B. O v1 já os trata como dois coletores, com parâmetros, saídas, vigilância e conformidade independentes. O custo é uma linha a mais no catálogo.
- [ ] **8. Fontes da prévia do mês do veredito.** A prévia é regra do núcleo (D3), mas depende de painéis que não estão no catálogo: Monitoramento Preventivo, [BSC] Resiliência de APIs, [BSC] Produtos, desconformidades por item e planos.
  - **A.** Uma fonte por painel. **B.** Um contrato só, "painéis de prévia". **C.** Sem prévia, só o veredito oficial.
  - **Recomendação do `F6`:** A, porque cada painel tem colunas e armadilhas próprias, e a regra que os junta é do núcleo.
- [ ] **9. CSVs de chamado da PCM.** Chegam por anexo do Service Desk, como o MQD.
  - **A.** Segunda operação do `F4`. **B.** Fonte própria. **C.** O `F3` absorve.
  - **Recomendação do `F4`:** A. O v1 trata como um coletor só, e o núcleo confere o painel e os CSVs entre si.
- [ ] **10. Envelope comum de coleta** (`records` e rejeitados). O `F11` definiu um, e os contratos de F12 a F14 o reutilizam.
  - **Recomendação do `F11`:** levar o envelope para o `contracts/README.md`, valendo para todas as fontes, quando o item 2 for decidido.
- [x] **11. Interface: o que aproveitar de cada app.** A spec só define que a `ui/` consome a API do núcleo. Os dois apps têm públicos diferentes: o do Caetano apoia quem está na sustentação (fila, esteira por etapa, revisão humana, cockpits), e o v1 mostra a aderência ao Manual (veredito, indicadores, riscos, agenda regulatória), uma leitura mais de gestão. Em 24/11/2026 o dono usou o app do Caetano e gostou da organização e da apresentação, em especial destas telas (caminhos em `openfinance-incident-intelligence/apps/web/src/`):
  - roadmap regulatório: `pages/Regulatory.tsx` e `components/regulatory/ThemeDrawer.tsx` (pelo D14, mostrado na tela; envio só pelo `S3`, por pedido);
  - configuração: `pages/WorkspaceSettings.tsx` e `pages/SyncIntegrations.tsx`;
  - login: `components/LoginFlow.tsx` e `pages/login.css` (o login com a credencial da pessoa se relaciona com o item 1 de "Para validar" do `S1`: credencial da pessoa ou processo do núcleo);
  - base visual: `design-system/theme.tsx` (React, TypeScript, MUI).
  - **A.** O design system e o shell do app do Caetano (navegação, login, configuração, roadmap) são a base da `ui/`, e as telas do v1 são refeitas nesse padrão.
  - **B.** O v1 é a base, e as ideias do Caetano entram tela a tela.
  - **C.** Interface nova, aproveitando ideias dos dois.
  - **Recomendação:** A. O público principal no primeiro momento é a sustentação, e o app do Caetano já atende esse público. Fica a pergunta de se a visão regulatória precisa de telas próprias para um público executivo ou se é mais uma área para o mesmo público.
  - **Decisão (24/11/2026): C.** A interface é repensada do zero, para ser o melhor dos dois mundos. As telas citadas acima (roadmap, configuração, login) são referência de ideias, não base obrigatória. O desenho da interface vira uma spec própria. Direção validada em 24/11/2026: as telas de referência em `docs/screens/README.md`.

Cada contrato em `contracts/` tem a própria seção "Para validar", com cerca de 140 itens no total. A maioria depende de dado real ou da integração dentro da companhia. Esses itens são resolvidos quando o contrato vira PBI, e não precisam ser fechados aqui.

---

## 1. Decisões tomadas

Todas registradas em 24/11/2026.

| # | Decisão | Por quê |
|---|---|---|
| D1 | Repositório único. O v1 foi renomeado para `sentinela-opf-v1`, e este repositório começa pela spec. O código dos dois projetos entra contrato por contrato. | A companhia vai ter um código só. Renomear o v1 deixa o nome "Sentinela OPF" para o produto definitivo, que começa limpo pelos contratos; os dois projetos entram em pé de igualdade, e o v1 segue no ar como referência e fonte de massa de teste. |
| D2 | Catálogo fechado de fontes. Uma fonte nova exige mudar o catálogo neste repositório. | O núcleo não pode confiar em coletor que ninguém conhece. Cada fonte passa por uma decisão no repositório antes de existir; a parte agnóstica de linguagem fica na implementação, não no catálogo. |
| D3 | A implementação de uma fonte devolve o dado da fonte, tipado. Não devolve detecção nem problema. | Toda regra de negócio fica num lugar só, e a implementação fica simples de refazer em qualquer linguagem. Se ela devolvesse a detecção pronta, reescrever exigiria reescrever a regra junto. |
| D4 | Todo coletor é verificável: o núcleo tem uma suíte de conformidade por fonte, com cenários de dado fictício e saída esperada. | Fazer e refazer é sobretudo testar. A suíte diz se uma implementação nova, de qualquer linguagem, é confiável. O que fica caro de refazer é o conhecimento da fonte, que precisa estar no contrato e nos cenários, não só no código. |
| D5 | A verificação tem dois níveis: homologação e vigilância em produção (seção 4). | A homologação só prova o que já se sabe da fonte. Quando a FVP trocou o zip por link (Informa 964), o coletor continuaria passando nos cenários e quebraria com o dado real. A vigilância pega essa quebra, e o caso real reprovado vira cenário novo. |
| D6 | O anexo é atributo do `Chamado`. Baixar o conteúdo é uma segunda operação do mesmo contrato. | O anexo pertence ao chamado. O download é separado porque o arquivo é pesado, passa por antivírus e só é baixado quando um interpretador precisa dele. |
| D7 | FVP e MQD guardam o resultado tipado, não o arquivo. Para os anexos que ficam no Service Desk, guardamos só a referência. | O zip ou o link, por si só, não diz nada; o que importa é o resultado. O original fica no Service Desk, então não precisa ser replicado. |
| D8 | O log da FVP que chega por link é guardado. Exceção ao D7. | O link expira em 15 dias (Informa nº 964), e depois disso nem o Service Desk tem o log. Ele serve de evidência para contestar o Service Desk. |
| D9 | Retenção do log da FVP: enquanto o chamado estiver aberto e por mais 12 meses depois do encerramento. | Cobre a contestação e as reaberturas, e o arquivo sai sozinho depois. Se compliance definir um prazo de guarda de evidências do Dream Bank, ele prevalece. |
| D10 | Contrato "repositório de evidências". Por enquanto a implementação é uma pasta em disco, que também serve ao desenvolvimento e à homologação. Depois passa a ser o armazenamento de objetos da companhia, sem mudar o sistema. | O arquivo é evidência: não pode se perder, nem ser alterado, e tem de sair no prazo. A pasta em disco é mais simples agora; o contrato permite trocar pela implementação definitiva sem mudar o sistema. |
| D11 | As fontes internas (CMDB, Dynatrace, ServiceNow, Archer) são integradas dentro da companhia. Fora dela, existe só o coletor simulado de cada uma. | Dentro da companhia, essas fontes são integradas de verdade; o "export em CSV" era o jeito provisório do v1. Fora dela, o simulador permite desenvolver e homologar, e os CSVs atuais podem virar massa de teste. |
| D12 | Os itens do Manual de Monitoramento (2.1, 2.2…) são diretriz do regulador, versionada neste repositório. Não são fonte e não podem ser importados. | São diretriz do regulador, mudam só com uma versão nova do Manual e não são dado do Dream Bank. |
| D13 | O mapa de domínios (rota → componente → squad e BU) é mantido à mão neste repositório. A integração com o CMDB espera ele ser validado e só acontece se for preciso. | Cadastrar à mão é simples agora. A qualidade do CMDB do Dream Bank ainda não é conhecida. |
| D14 | Saídas são conectores de saída distintos (issue no GitHub, Azure DevOps, cobrança à Estrutura no SysAid). O roadmap é mostrado na tela, sem envio automático por padrão. | Cada destino tem regras e falhas próprias. Mostrar na tela e mandar só por pedido evita criar item ou cobrança sem uma pessoa decidir. |
| D15 | As fontes da v1 #65 (tags do app e jornadas) e #66 (resources e consentimentos) entram no catálogo como planejadas. O Backoffice fica fora até virar trabalho. | Como o catálogo é fechado, listar as duas deixa registrado que já estão aprovadas como fonte; o contrato espera o pré-requisito. O Backoffice ainda não tem definição. |
| D16 | A interface é nova, repensada para ser o melhor dos dois apps. As telas do app do Caetano de que o dono gostou (roadmap, configuração, login) e as visões regulatórias do v1 são referência, não base. | O app do Caetano apoia a sustentação, e o v1 mostra a aderência ao Manual; nenhum dos dois cobre o outro público. Tomar um como base levaria junto as limitações dele. |
| D17 | O núcleo é escrito em .NET 10. As implementações das fontes continuam podendo ser em qualquer linguagem. | É a stack padrão da companhia, e a esteira do app do Caetano, a parte mais difícil de reescrever, já está nela. A medição de 24/11/2026 (item 1 de "Para validar") mostrou que, na máquina de desenvolvimento, o custo fica no build e nos testes, e se contorna com os cuidados registrados lá. |

## 2. Peças do sistema

```
contracts/      fonte da verdade: schema de cada fonte, de cada saída e do repositório de evidências
conformance/    por contrato: cenários fictícios, a fonte simulada e a saída esperada
core/           núcleo: incidente, problema, risco, políticas, revisão humana, banco, API
sources/        implementações das fontes (qualquer linguagem que cumpra o contrato)
outputs/        conectores de saída
reference/      itens do Manual, mapa de domínios
ui/             consome só a API do núcleo
```

Essa estrutura de pastas é uma proposta e muda conforme os itens em aberto. As fronteiras, não:

- **Implementação de fonte:** recebe parâmetros, lê a fonte e devolve o dado tipado do contrato. Não acessa o banco e não conhece incidente, problema nem risco.
- **Núcleo:** é o único dono do domínio. Traduz o dado tipado em detecções, aplica as políticas, grava e expõe a API.
- **Conector de saída:** recebe do núcleo um pedido tipado (abrir issue, cobrar a Estrutura) e devolve o resultado.

## 3. O contrato de uma fonte

Os contratos ficam em `contracts/`, um arquivo por fonte, mais o "obter" do QuickSight (`QS`), o repositório de evidências (`E1`) e os conectores de saída (`S1` a `S3`). O modelo e as convenções estão em `contracts/README.md`. Os nomes de campos e enums são em inglês `snake_case`.

Cada fonte do catálogo tem um contrato com:

1. **Entrada:** os parâmetros da coleta, entre eles:
   - o **endereço da fonte**, obrigatório, para a homologação apontar para a fonte simulada;
   - o cursor incremental, quando houver;
   - o nome das credenciais necessárias (nunca o valor).
2. **Forma da fonte:** como a fonte real se apresenta (as respostas da API, o layout do CSV, o conteúdo do zip). É a base da fonte simulada.
3. **Saída:** o schema do dado tipado.
4. **Semântica:** o que cada campo significa e o que o contrato garante. Exemplo: "a lista de chamados é sempre completa; o filtro por `update_time` do SysAid não funciona".
5. **Regras de vigilância:** schema, invariantes e volume esperado (seção 4).
6. **Conformidade:** os cenários fictícios com a saída esperada.

Fontes sem API, como o QuickSight, que é lido por um navegador sem tela, se dividem em duas partes:

- **obter:** exportar o arquivo. É verificado só em produção, porque simular a interface é caro.
- **interpretar:** ler o arquivo e devolver o dado tipado. É homologado com arquivos fictícios.

## 4. Verificação

### 4.1 Homologação
- Roda antes de aceitar uma implementação e a cada mudança nela.
- O núcleo sobe a fonte simulada num ambiente efêmero, a partir da forma da fonte e dos cenários, e roda a implementação apontada para ela, com uma credencial fictícia.
- Depois compara a saída com a esperada. A implementação só é aceita se todos os cenários passarem.

### 4.2 Vigilância em produção
- Roda a cada coleta real, e o núcleo confere:
  - o schema;
  - os invariantes, por exemplo "chamado sempre tem id e status conhecido";
  - o volume, por exemplo "zero chamados num dia útil é suspeito".
- A coleta reprovada vai para a quarentena: não entra no domínio e gera um alerta.
- Os casos reais que reprovarem, anonimizados, viram cenários novos da homologação.

## 5. Catálogo de fontes

| # | Dado | De onde vem | Situação |
|---|---|---|---|
| F1 | **Chamado**, com a lista de anexos; o download do anexo é a segunda operação | API do SysAid (abertos e recentes); painel "Controle de Tickets do Service Desk (SysAid)" do QuickSight (histórico desde 07/2024) | ativa |
| F2 | **Resultado de teste da FVP** (módulo, teste, resultado, erro, rota, horário) | anexo zip com `test-log-*.json` ou link (Informa nº 964) do chamado FVP | ativa |
| F3 | **Resultado do MQD** | CSVs anexados ao chamado MQD | ativa |
| F4 | **Reportes da PCM** (d1, d7) | QuickSight, "Monitoramento Operacional PCM" | ativa |
| F5 | **IQD e IQF** | QuickSight, "Motor de Qualidade de Dados" | ativa |
| F6 | **Veredito do Manual** | QuickSight, "Painel Consolidador Métricas Regulatórias" | ativa |
| F7 | **Certificações e publicações** | QuickSight, "Painel Geral de Certificações" | ativa |
| F8 | **Informe regulatório** | Confluence do portal do Open Finance Brasil | ativa |
| F9 | **Participante do diretório** | diretório do Open Finance | ativa |
| F10 | **API do catálogo e guia de UX** | Confluence do portal | ativa |
| F11 | **Componente (CMDB)** | integração interna; fora da companhia, simulada | ativa |
| F12 | **Métrica e problema do Dynatrace** | integração interna; fora da companhia, simulada | ativa |
| F13 | **Incidente e mudança do ServiceNow** | integração interna; fora da companhia, simulada | ativa |
| F14 | **Risco corporativo (Archer)** | integração interna; fora da companhia, simulada | ativa |
| F15 | **Eventos das tags do app e das jornadas** | integração interna | planejada; exige as tags no app (v1 #65) |
| F16 | **Resources e consentimentos**, agregados por status | integração interna | planejada; exige um export agregado (v1 #66) |

No QuickSight, uma única implementação de "obter" exporta os painéis, e cada uma das fontes F1 (histórico), F4, F5, F6 e F7 tem o seu "interpretar".

**Fora do catálogo:**
- dados de referência: os itens do Manual (D12) e o mapa de domínios (D13);
- IA e JEV, que enriquecem o dado em vez de coletá-lo (item em aberto);
- Backoffice (D15).

## 6. Evidências

- **Contrato do repositório de evidências:**
  - `put(conteúdo) → sha256`;
  - `get(sha256) → conteúdo`;
  - `expire(sha256, data)`.
- **Endereçamento pelo hash:** o nome do arquivo prova a integridade, e o mesmo conteúdo gravado duas vezes vira um arquivo só.
- **O que o banco guarda:** só a referência, ou seja, o chamado, o SHA-256, a data e hora do download, o link de origem e a data de expiração.
- **Retenção:** é o núcleo que aplica (D9).
- **Implementações:**
  - pasta em disco, agora e em dev/homologação;
  - armazenamento de objetos da companhia, com imutabilidade e expiração, depois (D10).
- **Conformidade:** a mesma suíte roda contra as duas implementações.

## 7. Conectores de saída

| Saída | Situação |
|---|---|
| Cobrança à Estrutura no SysAid (`S1`; hoje, a ADR-0044 do app do Caetano) | contrato escrito |
| Issue no GitHub (`S2`) | contrato escrito, todo como proposta |
| Item no Azure DevOps (`S3`) | contrato escrito |

## 8. Fora do escopo desta spec
- Escrever o código. Cada contrato vira um PBI depois de aprovado.
- Migrar os dados do v1.
- A camada analítica (v1 #67).

## 9. Referências

Os contratos citam arquivos destes repositórios pelo caminho relativo à raiz de cada um:

- **v1:** `danmendesdev/sentinela-opf-v1`, clonado em `~/dev/xpinc/sentinela-opf-v1`. Ver `docs/arquitetura.md` e as issues #20, #54 e #64 a #67. Não ler `data/` nem `config.local.yaml`: têm dados reais.
- **App do Caetano:** `caetanopsn/openfinance-incident-intelligence`, clonado em `~/dev/xpinc/openfinance-incident-intelligence`. Ver `contracts/`, as ADRs 0021, 0028, 0036, 0040, 0044 e 0045 e o `docs/estado-atual.md`.
- **Análise dos dois repositórios** (23/11/2026): https://claude.ai/artifact/VaZie7iztbTgPMf1WKv2Zb. Só abre com o login do dono. Está desatualizada: recomenda manter dois apps separados, o que o D1 substituiu, e diz que a v1 #59 não existe, mas ela já foi feita. O que vale dela está nesta spec e nos contratos.

## 10. Achados no app do Caetano

Problemas do app do Caetano encontrados ao escrever os contratos e ao rodar o app. Não serão levados a ele (decisão do dono, 24/11/2026): servem de armadilhas que a reimplementação não pode repetir. Só o A6 foi visto rodando o app; os outros vêm da leitura do código e dos documentos.

| # | Achado | Efeito | Onde está |
|---|---|---|---|
| A1 | A listagem do SysAid usa o filtro incremental por `update_time` (ADR-0028, marcado como UNVERIFIED). O v1 conferiu na instalação real, em 17/11/2026, que o filtro não funciona. | Pode estar perdendo chamados. | `F1`, armadilha 1 e item 5 de "Para validar" |
| A2 | Na cobrança à Estrutura, um 5xx ou 408 depois do POST vira `REMOTE_UNAVAILABLE`, e a pessoa pode tentar de novo. | O chamado pode ter sido criado; a segunda tentativa duplica a cobrança. O `S1` propõe `unknown_outcome`. | `S1`, item 4 de "Para validar" |
| A3 | O roadmap é enviado ao Azure DevOps por agenda (`SyncAzure` a cada `VstsIntervalMinutes`), e cria work items para as ações que ainda não têm. | Contraria o D14. O `S3` usa `trigger=user` como padrão. | `S3`, divergência 1 |
| A4 | Sem a tag `<time>`, a data de envio do índice de informes é lida com a cultura `en-US`. | `08/11/2021` vira 11 de agosto, e `13/11/2021` não é lida. | `F8`, item 4 de "Para validar" |
| A5 | A URL do informe é guardada com a query, e o `e=` do Mailchimp identifica quem recebeu o e-mail. | Dado pessoal guardado. | `F8`, item 3 de "Para validar" |
| A6 | Com o captcha da tela de login ativo, o SysAid responde ao `POST /api/v1/login` com HTTP 500 e `{"message":"Wrong captcha"}`. O app trata qualquer status inesperado como `REMOTE_UNAVAILABLE` (HTTP 503) e descarta o corpo. | A pessoa vê "Service Desk indisponível", tenta de novo, e cada tentativa mantém o captcha. Visto em 24/11/2026; destravou com um login pelo site, resolvendo o captcha. O `F1` precisa de um erro próprio para isso (`CAPTCHA_REQUIRED`), sem nova tentativa automática. | este achado; `F1`, armadilhas |

Pendente de conferência com um chamado real: se o log da FVP chega por link em vez de zip (Informa 964). Se for o caso, os chamados FVP novos estão virando "chamado sem log" no v1.
