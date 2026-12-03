# src/quicksight: código de referência do v1

Cópia fiel do código que obtém os dados do QuickSight no Sentinela OPF v1: login, inventário dos dashboards, navegação por abas e visuais, exportação do CSV de cada visual, print das abas, retomada e safra corrente. Serve de **referência** para quem implementa a fonte QS no sistema novo, junto com `guides/03-quicksight-export.md` (como fazer) e `contracts/QS-obter-quicksight.md` (o que entregar). Se o código e o contrato divergirem, vale o contrato; as divergências conhecidas estão no guia 03, seção 7.

O código é Python 3.12 com Selenium e Firefox headless. Não roda sozinho nesta pasta: ele importa módulos do núcleo do v1 que não foram copiados (lista abaixo). Os nomes e comentários estão em português, como no v1.

## Arquivos

| Arquivo | O que faz | Guia 03 |
|---|---|---|
| `navegador.py` | Único módulo que conhece o DOM do QuickSight. `NavegadorQuickSight`: `abrir`, `entrar` (login em três telas), `listar_dashboards`, `abrir_dashboard`, `voltar_ao_original`, `abas`, `ir_para_aba`, `blocos`, `ver_bloco`, `escolher_no_controle`, `exportar_csv` (gancho do Blob e plano B por download) | passos 1 a 12 |
| `coletor.py` | `ColetorQuickSight`: escolhe os dashboards, exporta cada um em staging e promove, retomada, nova tentativa por aba, safra corrente, inventário, metadados e métricas | passos 13 a 19 |
| `leitura.py` | Acha o CSV de cada visual já exportado para os leitores de painel (`visuais_exportados`, `achar_visual`, `safra_do_dashboard`) | guia 04 |
| `fontes.quicksight.yaml` | Trecho de `config/fontes.yaml` do v1 com os parâmetros da fonte (validade, orçamento, retomada, safras) | passos 16 e 18 |
| `tests/test_quicksight.py` | Testes do v1, com um navegador falso que imita o QuickSight; mostram os casos de borda cobertos | seção 5 |

## Dependências que ficaram no v1

| Import | O que é |
|---|---|
| `sentinela.banco.para_iso`, `de_iso` | data e hora em texto ISO 8601 e de volta |
| `sentinela.coleta_metricas.orquestrador`: `ResultadoColeta`, `MetricasFonte`, `ErroItemColeta`, `informar_progresso` | resultado e métricas da coleta, erro de item e progresso (guia 01) |
| `sentinela.config.FonteConfig`, `diretorio_dados` | configuração da fonte e a pasta `data/` |
| `sentinela.credenciais.obter_credencial` | lê do cofre do sistema (serviço `sentinela-opf`) as chaves `quicksight_conta`, `quicksight_usuario` e `quicksight` (senha) |

Pacotes: `selenium>=4.20`, `pydantic>=2.7` e `keyring>=25`; Firefox e geckodriver no sistema.

## Ao portar

- A ferramenta de navegador pode mudar (o ambiente novo usa o agent-browser). O que precisa se manter: perfil temporário por coleta, senha só digitada em host de login da AWS, uma única tentativa de login, senha fora de argumento de linha de comando e de log, nunca clicar dentro de um visual e "Reset to original" ao abrir e ao terminar.
- Os seletores (`data-automation-id`) foram conferidos em 17/11/2026 e podem mudar; o guia 03, seção 6, ensina a redescobri-los.
- O conteúdo exportado dos painéis é confidencial: CSVs e prints nunca vão ao Git. Só o nome dos dashboards e das abas pode aparecer.
