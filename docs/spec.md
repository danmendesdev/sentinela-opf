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

- [ ] Linguagem do núcleo.
- [ ] Forma de comunicação entre o núcleo e as implementações (processo com stdin/stdout ou HTTP).
- [ ] Onde ficam a esteira do Caetano (triagem, JEV, agrupamento) e a revisão humana: enriquecedores orquestrados pelo núcleo ou outro desenho.
- [ ] O contrato `Chamado` grava o texto completo e as pessoas, como o v1 faz desde a #54, ou redige a PII antes de gravar, como faz o app do Caetano?
- [ ] IA externa (OpenRouter, Codex, JEV) com dado real do Dream Bank: aval de compliance.
- [ ] Granularidade do Dynatrace: só o diário, ou também o intraday (v1 #64). Recomendação do `F12`: os dois no mesmo contrato, com o intraday como operação planejada.
- [ ] Separar o guia de UX do catálogo de APIs numa fonte própria (F17). Ver o `F10`.
- [ ] Prévia do mês do veredito: ela depende de painéis que não estão no catálogo (Monitoramento Preventivo, [BSC] Resiliência de APIs, [BSC] Produtos, desconformidades e planos). Entram como fontes novas? Ver o `F6`.
- [ ] Reportes da PCM: os CSVs de chamado ficam como segunda operação do `F4` ou viram fonte própria?
- [ ] Envelope comum de coleta (`records` e rejeitados): o `F11` definiu um, e os contratos de F12 a F14 o reutilizam. Ele passa a valer para todas as fontes, pelo `contracts/README.md`?

Cada contrato em `contracts/` tem a própria seção "Para validar", com cerca de 140 itens no total. A maioria depende de dado real ou da integração dentro da companhia. Esses itens são resolvidos quando o contrato vira PBI, e não precisam ser fechados aqui.

---

## 1. Decisões tomadas

Todas registradas em 24/11/2026.

| # | Decisão |
|---|---|
| D1 | Repositório único. O v1 foi renomeado para `sentinela-opf-v1`, e este repositório começa pela spec. O código dos dois projetos entra contrato por contrato. |
| D2 | Catálogo fechado de fontes. Uma fonte nova exige mudar o catálogo neste repositório. |
| D3 | A implementação de uma fonte devolve o dado da fonte, tipado. Não devolve detecção nem problema. |
| D4 | Todo coletor é verificável: o núcleo tem uma suíte de conformidade por fonte, com cenários de dado fictício e saída esperada. |
| D5 | A verificação tem dois níveis: homologação e vigilância em produção (seção 4). |
| D6 | O anexo é atributo do `Chamado`. Baixar o conteúdo é uma segunda operação do mesmo contrato. |
| D7 | FVP e MQD guardam o resultado tipado, não o arquivo. Para os anexos que ficam no Service Desk, guardamos só a referência. |
| D8 | Exceção ao D7: o log da FVP que chega por link é guardado, porque o link expira em 15 dias (Informa nº 964) e o log serve de evidência para contestar o Service Desk. |
| D9 | Retenção do log da FVP: enquanto o chamado estiver aberto e por mais 12 meses depois do encerramento. |
| D10 | Contrato "repositório de evidências". Por enquanto a implementação é uma pasta em disco, que também serve ao desenvolvimento e à homologação. Depois passa a ser o armazenamento de objetos da companhia, sem mudar o sistema. |
| D11 | As fontes internas (CMDB, Dynatrace, ServiceNow, Archer) são integradas dentro da companhia. Fora dela, existe só o coletor simulado de cada uma. |
| D12 | Os itens do Manual de Monitoramento (2.1, 2.2…) são diretriz do regulador, versionada neste repositório. Não são fonte e não podem ser importados. |
| D13 | O mapa de domínios (rota → componente → squad e BU) é mantido à mão neste repositório. A integração com o CMDB espera ele ser validado e só acontece se for preciso. |
| D14 | Saídas são conectores de saída distintos (issue no GitHub, Azure DevOps, cobrança à Estrutura no SysAid). O roadmap é mostrado na tela, sem envio automático por padrão. |
| D15 | As fontes da v1 #65 (tags do app e jornadas) e #66 (resources e consentimentos) entram no catálogo como planejadas. O Backoffice fica fora até virar trabalho. |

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
- Análise dos dois repositórios: https://claude.ai/artifact/VaZie7iztbTgPMf1WKv2Zb. É de 23/11/2026, e a recomendação de manter dois apps separados foi substituída pelo D1.
- v1: `docs/arquitetura.md` e as issues #20, #54, #64 a #67.
- App do Caetano: `contracts/`, ADRs 0021, 0028, 0036, 0040, 0044 e 0045, `docs/estado-atual.md`.
