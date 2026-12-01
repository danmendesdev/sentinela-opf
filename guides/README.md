# Guias de construção

Ensinam uma LLM a construir, na infra do Dream Bank, o que já funciona no v1: ler as fontes públicas, os dashboards e o Service Desk, e correlacionar os chamados.

| Pergunta | Onde está a resposta |
|---|---|
| **O quê** (schema, enum, erro, cenário, vigilância) | `contracts/`, a fonte da verdade |
| **Por quê** (decisões e itens em aberto) | `docs/spec.md` |
| **Como** (passos, ordem, snippets, aceite, diagnóstico) | esta pasta |

Os guias não repetem os contratos. Se um guia e um contrato divergirem, **o contrato prevalece: pare e avise**. Um snippet é exemplo do caminho, não código para copiar; nenhum deles foi executado como está aqui.

## Guias

| Guia | Ensina | Contratos |
|---|---|---|
| `01-sync-orchestration.md` | laço do sync: cursor, isolamento, grupos, trava, progresso | nenhum (regra do núcleo) |
| `02-public-sources.md` | informes, diretório, catálogo de APIs e guia de UX | F8, F9, F10 |
| `03-quicksight-export.md` | exportar os CSVs dos dashboards com navegador sem tela | QS |
| `04-dashboards.md` | interpretar os CSVs de cada painel | F1 (histórico), F4, F5, F6, F7 e os painéis sem contrato |
| `05-service-desk.md` | chamados, anexos, logs da FVP, CSVs do MQD e da PCM, histórico | F1, F2, F3, F4, E1 |
| `06-ticket-correlation.md` | da detecção ao problema: repartição, chave, conferências, domínio, indicadores | nenhum (regra do núcleo) |

Não cobertos, porque o v1 só tem um jeito provisório de lê-los: as fontes internas (F11 a F16) e as saídas (S1 a S3).

## Ordem de construção

```
01 orquestração ──┬─► 02 fontes públicas ────────────────┐
                  ├─► 05 Service Desk (partes A a C) ────┼─► 06 correlação
                  └─► 03 exportação ─► 04 dashboards ────┘
                                   └─► 05, parte D (histórico)
```

1. `01`, com uma fonte falsa.
2. `02`: não pede credencial, e valida o ciclo inteiro na fonte real.
3. `05` A a C e `03`, em paralelo.
4. `04` e `05` D, com CSVs fictícios; depois com exportação real.
5. `06`, marco a marco, conforme as fontes ficam prontas. C1 e C2 só dependem do `05`.

## Como usar

1. Leia `AGENTS.md` e `docs/spec.md`. **Nenhum código entra antes de a spec ser aprovada, e cada contrato vira um PBI.**
2. Para o PBI, abra o contrato inteiro e só o guia dele. Se precisar de mais, siga os links.
3. Construa na ordem dos marcos. Não avance com o aceite do marco falhando.
4. Escreva antes a fonte simulada e os cenários da seção "Conformidade" do contrato.
5. Se a fonte real não bater com o guia, use a seção "Diagnóstico". Mudança da fonte vai ao contrato, com cenário novo, antes do código.
6. Aprendeu algo da fonte? Atualize o contrato (o fato) e o guia (o passo) no mesmo conjunto de mudanças.

Quem implementa **não precisa** do código do v1. A seção "Origem" de cada guia é para conferência por quem tem acesso a ele.

## Regras que valem em todos

- **Dado real nunca sai do ambiente do banco:** CSV de painel, texto de chamado, log e anexo não vão para Git, issue, log ou conversa. Dos painéis, só o nome do dashboard e da aba.
- **Testes só com dado fictício.** O banco é o Dream Bank.
- **Credencial** vem do cofre, pelo nome; nunca em argumento de linha de comando, log ou erro. Login do QuickSight e do Service Desk: **uma tentativa**, para não bloquear a conta.
- **Endereço** do Service Desk e identificador da conta são configuração (`source_address`, `account_id`), nunca texto no código.
- **Só host da lista**, https, conferido antes da requisição e em cada redirecionamento.
- **Nada some em silêncio:** saiu da origem, marca; não apaga. Lista vazia inesperada é erro.
- **Quem não leu não entrega retrato** (`01` e `06`).
- **Idioma:** texto em português; código, campos e enums em inglês, `snake_case`.

## Depende de decisão

| Item de "Para validar" da spec | Efeito nos guias |
|---|---|
| 2, comunicação núcleo × implementação | os guias tratam a fonte como função; falta o transporte |
| 3, esteira e revisão humana | `06` só descreve a triagem por regra |
| 4, texto e pessoas do chamado | `05`, parte C, usa `text_policy` |
| 7, guia de UX separado (F17) | `02`, seção 6, já é independente |
| 8, fontes da prévia do veredito | painéis sem contrato do `04` |
| 9, CSVs de chamado da PCM | `05`, passo 19 |
| 10, envelope comum | nenhum guia o presume |

Cada guia lista as próprias divergências entre o v1 e os contratos. Elas se resolvem quando o contrato vira PBI.

## Glossário

| Sigla | Significado |
|---|---|
| CQL | Confluence Query Language, a busca do portal |
| ETag | identificador da versão de uma resposta HTTP |
| FVP | Ferramenta de Validação em Produção |
| IQD / IQF | índice mensal de qualidade de dados (por instituição / por família de APIs) |
| MQD | Motor de Qualidade de Dados |
| OCR | reconhecimento de texto em imagem |
| PCM | Plataforma de Coleta de Métricas |
| SysAid | sistema do Service Desk da Estrutura |
