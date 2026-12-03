# src/quicksight: exportador do QuickSight

Código funcional que obtém os dados dos dashboards do QuickSight do Open Finance: login, inventário, navegação por abas e visuais, exportação do CSV de cada visual, print das abas, retomada e safra corrente. Veio do Sentinela OPF v1 e roda sozinho, sem o resto do v1.

Serve para duas coisas: extrair os dados hoje e ser a referência de quem implementa a fonte QS no sistema novo, junto com `guides/03-quicksight-export.md` (o porquê de cada passo) e `contracts/QS-obter-quicksight.md` (o que a fonte entrega). Se o código e o contrato divergirem, vale o contrato; as divergências conhecidas estão no guia 03, seção 7.

## Requisitos

- Python 3.12 ou mais novo.
- Firefox instalado. O Selenium baixa o geckodriver sozinho na primeira vez.
- Acesso de rede a `quicksight.aws.amazon.com` e às páginas de login da AWS (`signin.aws`).
- Memória: o Firefox com painéis grandes passa de 1 GB. Não rode ao lado de build, Docker ou modelos.

## Instalação

```bash
cd src/quicksight
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[test]"
```

## Credenciais

Três chaves: `quicksight_conta` (nome da conta do QuickSight), `quicksight_usuario` (usuário IAM) e `quicksight` (senha). Elas são lidas na hora do login, nesta ordem:

1. **Cofre do sistema** (serviço `sentinela-opf`), o mesmo do v1: `python -m keyring set sentinela-opf quicksight_conta`, e assim por diante.
2. **Variáveis de ambiente**: `SENTINELA_QUICKSIGHT_CONTA`, `SENTINELA_QUICKSIGHT_USUARIO` e `SENTINELA_QUICKSIGHT`.

Para não deixar a senha no histórico do shell: `read -rs SENTINELA_QUICKSIGHT && export SENTINELA_QUICKSIGHT`. O valor nunca vai para log, arquivo ou mensagem de erro. O login é tentado **uma única vez** por execução: senha errada repetida trava o usuário IAM.

## Uso

```bash
python -m quicksight listar                         # login e inventário: id e nome de cada dashboard
python -m quicksight exportar -d "Nome do painel"   # exporta só este (nome exato, sem diferença de caixa, ou id)
python -m quicksight exportar                       # exporta os vencidos (validade de 7 dias), até 30 min
python -m quicksight exportar --forcar --minutos 120
python -m quicksight situacao                       # o que já foi exportado, sem abrir o navegador
```

`-v` liga o log em INFO. `--dados DIR` escolhe a pasta de saída (padrão: a variável `SENTINELA_DATA` ou `./data`). `--config` troca a configuração (padrão: `quicksight/config.yaml`).

Para validar no QuickSight real, comece com um dashboard pequeno: `listar`, depois `exportar -d "<nome>"`, e confira a pasta de saída.

## Saída

```
<dados>/
  quicksight.db                         # inventário, situação de cada visual e histórico das execuções (SQLite)
  quicksight/
    <dashboard>/
      <aba>/
        <aaaa-mm-dd>.png                # print da aba
        <visual>/<aaaa-mm-dd>.csv       # um CSV por visual com dados; outro dia, outro arquivo
      _safra_corrente/...               # só nos dashboards com safra configurada
    .parcial/                           # dashboard em andamento e o manifesto da retomada
```

Nomes de pasta mantêm acentos e espaços; aba sem nome vira "Aba única", e visual de nome repetido na mesma aba ganha um sufixo como ` [00000002]`. O dashboard só sai de `.parcial/` quando termina inteiro. O conteúdo é confidencial: a pasta de dados está no `.gitignore` e nunca vai ao Git.

## Arquivos

| Arquivo | O que faz | Guia 03 |
|---|---|---|
| `quicksight/navegador.py` | Único módulo que conhece o DOM do QuickSight. `NavegadorQuickSight`: `abrir`, `entrar` (login em três telas), `listar_dashboards`, `abrir_dashboard`, `voltar_ao_original`, `abas`, `ir_para_aba`, `blocos`, `ver_bloco`, `escolher_no_controle`, `exportar_csv` (gancho do Blob e plano B por download) | passos 1 a 12 |
| `quicksight/coletor.py` | `ColetorQuickSight`: fila dos dashboards, staging e promoção, retomada, nova tentativa por aba, safra corrente, inventário, metadados e métricas | passos 13 a 19 |
| `quicksight/leitura.py` | Acha o CSV de cada visual já exportado (`visuais_exportados`, `achar_visual`, `safra_do_dashboard`) | guia 04 |
| `quicksight/apoio.py` | O que vinha do núcleo do v1: datas, banco, configuração, credenciais e o `sincronizar` (cursor, isolamento da falha, progresso) | guia 01 |
| `quicksight/__main__.py` | A linha de comando | |
| `quicksight/schema.sql` | As tabelas `coleta`, `dashboard`, `dashboard_visual`, `dashboard_safra` e `dashboard_safra_visual` | passo 18 |
| `quicksight/config.yaml` | Validade, orçamento, retomada e safras | passos 16 e 18 |
| `tests/` | Testes com um navegador falso que imita o QuickSight, e um com o Firefox de verdade numa página local que imita o DOM | seção 5 |

`navegador.py`, `coletor.py` e `leitura.py` são os do v1; só os `import` mudaram.

## Testes

```bash
pytest -q                                          # navegador falso; não abre navegador nem acessa a rede
SENTINELA_TESTE_NAVEGADOR=1 pytest -q -m navegador # Firefox de verdade numa imitação local do QuickSight
```

Nenhum teste usa credencial real: o cofre é trocado por um falso e as variáveis `SENTINELA_QUICKSIGHT*` são apagadas.

## Ao portar para outra ferramenta

O ambiente novo usa o agent-browser. O que precisa se manter:

- perfil temporário por execução;
- senha digitada só em host de login da AWS, uma única tentativa de login, e a senha fora de argumento de linha de comando e de log;
- nunca clicar dentro de um visual, porque o clique filtra o painel;
- "Reset to original" ao abrir e ao terminar.

Os seletores (`data-automation-id`) foram conferidos em 17/11/2026 e podem mudar. O guia 03, seção 6, ensina a redescobri-los.
