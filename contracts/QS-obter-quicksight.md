# QS: obter do QuickSight

Situação: ativa

## Resumo

O QuickSight do Open Finance Brasil guarda os painéis de monitoramento regulatório do Dream Bank. Este contrato é o **"obter" compartilhado**: uma única implementação exporta os painéis, e cada fonte que depende deles (F1 histórico de chamados, F4, F5, F6 e F7, além de fontes que o catálogo ainda não tem; ver "Para validar") tem o seu "interpretar".

A saída deste contrato é o **conjunto de arquivos exportados** (um CSV por visual) com os **metadados** que dizem de onde cada arquivo veio e em que situação ficou. Os "interpretar" leem só esse conjunto: não abrem navegador nem acessam a rede.

**Este contrato é verificado só em produção** (spec, seção 3 e 4.2): simular a interface do QuickSight é caro e não é feito. Não há fonte simulada do "obter". A homologação cobre os "interpretar", com conjuntos de exportação fictícios; a vigilância deste contrato confere o conjunto exportado a cada coleta (seção "Vigilância em produção").

Hoje o v1 entra pela tela, com o Firefox sem interface gráfica (headless) e o Selenium, porque o usuário IAM do Dream Bank não tem API do QuickSight. Qualquer implementação (outro navegador, outra linguagem, ou uma API futura) vale se produzir a mesma saída.

## Forma da fonte

### Autenticação (tela de login da AWS, em três passos)

1. Abrir `https://quicksight.aws.amazon.com/` (parâmetro `source_address`).
2. Digitar o **nome da conta** (campo `#account-name-input`, botão `#account-name-submit-button`).
3. Digitar o **usuário IAM** (`#username-input`, botão `#username-submit-button`).
4. Digitar a **senha** (`input[type=password]`) e Enter.
5. Esperar a URL cair na conta: `https://<região>.quicksight.aws.amazon.com/sn/account/<conta>/...`. A parte `https://<host>/sn/account/<conta>` é a **base da conta**; todas as URLs seguintes partem dela.

Regras de segurança, obrigatórias:

- A senha só é digitada se o host da página atual for `signin.aws` ou `signin.aws.amazon.com` (ou subdomínio), em `https`. Fora disso, o login é interrompido com erro (`login_blocked`).
- O host da base da conta deve terminar em `quicksight.aws.amazon.com`, em `https`.
- **Uma única tentativa de login por coleta.** Falha não é repetida, para não travar a conta. Prazos: 60 s por tela, 90 s para chegar à conta.
- Perfil de navegador temporário a cada coleta (sessão, cookies e cache não ficam em disco). O log do cliente de automação fica em nível de aviso (em nível de depuração ele registraria o texto digitado, inclusive a senha).

### Inventário de dashboards

- URL: `<base da conta>/start/dashboards`.
- Seletor dos itens: `a[href*='/dashboards/']`; o id do dashboard é o UUID depois de `/dashboards/` (regex `/dashboards/([0-9a-fA-F-]{36})`), em minúsculas; o nome é o atributo `title` do link ou, sem ele, o texto.
- A lista é virtualizada e paginada: rolar a grade (`.MuiDataGrid-window` ou `.MuiDataGrid-virtualScroller`, 80% da altura por passo) até 3 passos seguidos sem item novo; depois, o botão `button[aria-label='Go to next page']` (habilitado e sem `aria-disabled="true"`) até acabar (teto de 100 páginas).
- URL do dashboard: `<base da conta>/dashboards/<dashboard_id>`.
- Ordem de saída: por `name` sem diferença de caixa, depois `dashboard_id`.
- Lista vazia ou que não carrega em 90 s é erro (`inventory_empty`): o usuário perdeu o acesso ou a tela mudou. Em 17/11/2026 eram **33 dashboards visíveis**.

### Dashboard, abas e blocos

- Abrir `<url do dashboard>` e esperar `[data-automation-id=grid-block]` por até 90 s. Fechar avisos (Esc e botões de dispensar).
- **Voltar ao original:** `[data-automation-id=analysis_navbar_reset]` ("Reset to original"), quando habilitado. O QuickSight guarda a aba aberta e os filtros por usuário e marca o painel "Modified" a cada troca de aba. Por isso a coleta clica em "Reset to original" **ao abrir e ao terminar** cada dashboard: os CSVs saem com os filtros publicados, e um filtro que alguém deixou aplicado se perde.
- **Abas:** `[role=tab].sheet-tab`, na ordem da barra, nome no `textContent`. Dashboard sem barra de abas tem uma aba só, de nome `Aba única` (`single_tab`).
- **Blocos:** `[data-automation-id=grid-block]`, ordenados de cima para baixo e da esquerda para a direita. Um bloco é visual, controle de filtro ou espaço. O **controle de filtro não entra no inventário**.
- O QuickSight só desenha o bloco perto da tela e **apaga o visual que sai dela**. Por isso não há inventário da aba inteira de uma vez: cada bloco é trazido para a tela, espera-se o desenho (até 20 s) e o CSV é pedido ali mesmo.
- Tipo e título do visual vêm do contexto do bloco: `"<TIPO> - <Título>"` (ou só `"<TIPO>"` sem título; regex `^([A-Z0-9_]+)(?: - (.*))?$`). A descrição automática vem do rótulo `"<Tipo legível>, <descrição>"` (texto depois da primeira vírgula).
- Tipos sem dados (`TEXT_BOX`, `IMAGE`, `CUSTOM_CONTENT`, `NARRATION`) e o bloco que não desenhou (tipo `UNKNOWN`) não geram CSV.

### Exportação do CSV de um visual

1. Esperar o visual desenhar, terminar de carregar (o indicador `[data-automation-id=vega-loading-indicator]` some do bloco; até 30 s, depois exporta assim mesmo e registra em log) e parar de se mexer (duas leituras iguais da posição e do tamanho a cada 0,1 s, teto de 0,3 s).
2. **Nunca clicar dentro do visual** (o clique filtra o painel). Só passar o mouse sobre o bloco para o menu aparecer.
3. Abrir o botão `[data-automation-id=analysis_visual_dropdown_menu_button]` (espera de 3 s; 1 s para o visual cuja última situação conhecida foi `no_menu`) e clicar em `[data-automation-id=dashboard_visual_dropdown_export]` ("Export to CSV").
4. O QuickSight monta o arquivo num `Blob` e o baixa por um link com `download`. A implementação captura o blob nesse clique (o texto vai direto para a memória) ou, se vier um download comum, lê o arquivo novo da pasta de downloads e o apaga de lá.
5. Prazo do CSV: 180 s (`csv_wait_s`). Passado o prazo, o visual fica `timed_out`.
6. **CSV sem cabeçalho:** se a primeira linha vier em branco (só vírgulas, aspas ou espaços) e houver linhas de dado depois, a tabela foi exportada antes de terminar de carregar. Esperar a carga de novo e pedir o CSV outra vez, **uma vez só**. A tabela vazia (só a linha em branco, sem dados depois) não é pedida de novo. O que ainda vier sem cabeçalho é gravado como veio, e quem lê trata (F7 trata como lacuna).

## Entrada

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | URL inicial do QuickSight (`https://quicksight.aws.amazon.com/`). Na homologação dos "interpretar" não se aplica: eles recebem um `export_root` pronto. |
| export_root | string | sim | Pasta onde o conjunto é gravado. Tem de estar fora do controle de versão e com acesso restrito (ver "Material confidencial"). |
| dashboard_ids | list&lt;string&gt; | não | Restringe a exportação a estes dashboards. Vazio: todos os que o chamador pedir (a fila e a validade são do núcleo, ver "Semântica"). |
| force | boolean | não | Ignora a retomada (apaga o estado parcial) e refaz o dashboard do zero. Padrão `false`. |
| csv_wait_s | decimal | não | Prazo do CSV de um visual. Padrão `180`. |
| block_wait_s | decimal | não | Prazo do desenho de um bloco. Padrão `20`. |
| page_wait_s | decimal | não | Prazo de abertura de página (dashboard, lista). Padrão `90`. |
| load_wait_s | decimal | não | Prazo do indicador de carga sumir. Padrão `30`. |
| resume_hours | integer | não | Validade do estado parcial de um dashboard que falhou (a retomada). Padrão `24`; `0` desliga. |
| vintage_passes | list&lt;vintage_pass&gt; | não | Dashboards que escolhem a "safra" num controle e precisam de uma segunda passada (ver "Safra corrente"). Padrão: vazio. |
| browser_download_dir | string | não | Pasta de downloads do navegador, para o caso de o blob não ser capturado. Deve ficar dentro de `export_root`. |

`vintage_pass`: `dashboard` (nome), `control` (nome do controle, ex.: `Referência`), `tabs` (list&lt;string&gt;), `max_rows` (integer, padrão 3000), `visual_prefixes` (list&lt;string&gt;, vazio = todos) e `variants` (objeto opcional com `control` e `values`).

Credenciais: `quicksight`. No cofre do v1 são três chaves: `quicksight_conta` (nome da conta), `quicksight_usuario` (usuário IAM) e `quicksight` (senha). A implementação nova guarda o mesmo conjunto de três valores; o contrato só exige o nome `quicksight`.

## Operações

### 1. `list_dashboards`

Entrada: `source_address` e a credencial. Saída: `list<dashboard_listing>` (campos em "Saída").

### 2. `export_dashboard`

Entrada: `dashboard_id` e `export_root` (mais as opções acima). Saída: `dashboard_export` (um por dashboard) e os arquivos CSV e PNG gravados.

Passos, em ordem:

1. Abrir o dashboard, voltar ao original, listar as abas e (se o painel permitir) os datasets (botão `[data-automation-id=dashboard_navbar_datatsetModal_button]`, cartões `[data-automation-id=dashboard-dataset-card]`; falha aqui não derruba o dashboard).
2. Para cada aba, na ordem da barra: abrir a aba, esperar os blocos firmarem (o número de blocos igual por 2 s, teto de 30 s), listar os blocos, e para cada bloco na ordem: trazê-lo para a tela, classificá-lo e, se tem dados, exportar o CSV. Tirar o print da aba (PNG) depois de os blocos da tela desenharem (até 15 s); os blocos de baixo podem sair em branco.
3. Voltar ao original e gravar.
4. Se houver `vintage_passes` para o dashboard: segunda passada (ver "Safra corrente").

**Atomicidade (sem dado parcial):** cada dashboard é exportado primeiro para uma pasta de preparo (`<export_root>/.staging/<dashboard_id>/`) e só vira definitivo quando termina. Um dashboard que falha em qualquer visual (exceto `timed_out`, que não conta como falha) **não entrega arquivo nenhum**, e o erro fica no `dashboard_export` com a aba e o visual. Uma queda do processo perde só o dashboard em andamento.

**Retomada:** o estado parcial do dashboard (o que custou um pedido ao QuickSight: `exported`, `no_menu`, `no_csv`, `covered` e `timed_out`, com arquivo, `exported_at` e `attempted_at`) é regravado a cada visual pedido. Na tentativa seguinte, dentro de `resume_hours` da primeira, a implementação percorre as abas e os blocos como sempre, mas reaproveita o que está no estado sem trazer o bloco para a tela nem pedir o CSV. O visual `timed_out` do ciclo não é pedido de novo; o CSV que sumiu do disco é. O estado é apagado quando o dashboard completa, quando `force` é verdadeiro, quando vence, quando o dashboard sai da lista ou quando não dá para ler.

**Visual sem CSV no prazo:** a tabela enorme não gera o CSV em 180 s. O visual vira `timed_out`, e a implementação **recarrega o dashboard e volta à aba antes do visual seguinte**: a geração atrasada continua na página, segura memória e o CSV dela chegaria no lugar do visual seguinte.

**Aba parada:** com 3 visuais seguidos da mesma aba sem CSV no prazo (`timed_out`, contando o reaproveitado da retomada), a aba para. Os blocos seguintes dela vêm para a tela (tipo e nome), mas sem pedido: o visual com dados fica `tab_stalled`. Qualquer outra resposta (pedida ou reaproveitada) zera a sequência; o visual pulado não conta nem zera. O dashboard só falha com **6 pedidos seguidos** sem CSV no prazo (duas abas paradas em sequência; o reaproveitado não conta aqui): aí é o QuickSight que não está exportando.

**Visuais lentos conhecidos:** o `timed_out` e o `tab_stalled` da última exportação completa são re-tentados na exportação nova: em cada aba que tem algum, o tentado há mais tempo (`attempted_at`; sem data primeiro, depois a ordem na aba) é pedido logo que a aba abre. Se entregar, a aba voltou e os outros conhecidos dela são pedidos também; se não, são pulados sem pedir o CSV.

**Memória:** depois de cada falha, a implementação confere se o navegador ainda responde. Se não responde (em 17/11/2026 o `earlyoom` encerrou o Firefox por falta de memória), o dashboard em andamento fica com o erro `browser_closed` ("o Firefox fechou no meio da exportação"), os seguintes não são tentados e o que já foi exportado fica. Três dashboards seguidos com falha e nenhum exportado encerram a coleta com erro, mas o inventário e o erro de cada um ficam.

### Safra corrente

Alguns dashboards (no v1: `[BSC] Resiliência de APIs` e `[BSC] Produtos`) abrem na safra fechada e escolhem a safra num controle de barra recolhida. Para eles, depois da exportação de sempre (que não muda), a implementação vai à primeira aba configurada, escolhe o **valor mais novo** do controle e exporta de novo, nas abas configuradas, só os visuais que a primeira passada exportou com até `max_rows` linhas.

- Escolha do valor: abrir a barra de controles, rolar a lista virtual até não aparecer valor novo, ficar com o maior que começa por dígito (data `aaaa-mm-dd`); se não está na tela, usar a caixa de busca. Se o controle ou a opção sumir no meio (o painel se remonta depois da troca anterior), recomeçar a escolha, até 3 vezes.
- Se o valor mais novo é igual ao publicado e não há `variants`, não há segunda passada: `current_vintage.visuals` fica vazio.
- Com `variants` (segundo controle, ex.: `Item Monitorado`), cada valor é escolhido e exportado um a um, com a segunda passada mesmo quando o valor mais novo é o publicado. Um valor que não está na lista do controle derruba a safra inteira, com o valor no erro.
- O CSV que não chega no prazo recarrega o dashboard, escolhe o valor de novo e deixa o visual `timed_out`.
- Qualquer outra falha da safra não derruba o dashboard: fica em `current_vintage.error`, e os visuais e CSVs da tentativa anterior ficam.
- Os arquivos vão para `<dashboard_id>/_safra_corrente/[<variante>/]<aba>/<visual>/<aaaa-mm-dd>.csv`.

## Saída

### `dashboard_listing`

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| dashboard_id | string | sim | UUID em minúsculas. |
| name | string | sim | Nome como o QuickSight mostra. É a chave que os "interpretar" usam. Nomes podem mudar: a comparação é exata (ver "Semântica"). |
| url | string | sim | `<base da conta>/dashboards/<dashboard_id>`. |

### `inventory.json` (na raiz do `export_root`)

Objeto com `generated_at` (datetime) e `dashboards: list<inventory_entry>`.

`inventory_entry`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| dashboard_id | string | sim | |
| name | string | sim | |
| url | string | sim | |
| visible | boolean | sim | `false` quando o dashboard saiu da lista do QuickSight. Os "interpretar" só consideram `true`. |
| first_seen_at | datetime | sim | |
| last_seen_at | datetime | sim | |
| last_export_at | datetime | não | Última exportação **completa** com sucesso. |
| last_attempt_at | datetime | não | Última tentativa, com ou sem sucesso. |
| last_error | string | não | Erro da última tentativa (`tab`, `visual` e causa, em texto). Nulo quando a última tentativa teve sucesso. |
| export_file | string | não | Caminho relativo de `export.json` deste dashboard. |

### `<dashboard_id>/export.json` (`dashboard_export`)

Gravado só quando o dashboard completa; o conteúdo anterior é substituído de uma vez (grava em arquivo temporário e renomeia).

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| dashboard_id | string | sim | |
| name | string | sim | Nome no momento da exportação. |
| exported_at | datetime | sim | Fim da exportação (ISO 8601 com fuso). |
| datasets | list&lt;string&gt; | não | Nomes dos datasets do painel "View Data"; nulo quando não abriu. |
| duration_s | decimal | sim | |
| phase_times | map&lt;string, decimal&gt; | não | Segundos por fase do dashboard: `opening`, `tabs`, `visuals`, `vintage`, `closing`, `other`. Só números e nomes de fase. |
| tabs | list&lt;tab_entry&gt; | sim | Na ordem da barra. |
| visuals | list&lt;visual_entry&gt; | sim | Na ordem da tela (aba, depois posição no bloco). |
| current_vintage | vintage_entry | não | Só para os dashboards com `vintage_pass`. |

`tab_entry`: `name` (string), `order` (integer, a partir de 0), `screenshot_file` (string, caminho relativo do PNG; nulo se não saiu).

`visual_entry`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| visual_id | string | sim | Id do bloco, `"<dashboard>_<visual>"`. Estável entre exportações do mesmo visual. |
| tab | string | sim | Nome da aba (`Aba única` sem barra). |
| tab_order | integer | sim | |
| order | integer | sim | Posição do bloco na aba (cima para baixo, esquerda para direita). |
| type | string | sim | Tipo do QuickSight (`TABLE`, `PIVOT_TABLE`, `LINE_CHART`, ..., `UNKNOWN`). |
| name | string | sim | Título do autor ou, sem título, a descrição automática do QuickSight. Nome repetido na mesma aba ganha o começo do id (` [abcd1234]`). O bloco que não desenhou: `Visual sem desenho [abcd1234]`. |
| status | enum | sim | Ver abaixo. |
| file | string | não | Caminho do CSV relativo ao `export_root`. Obrigatório quando `status = exported`. |
| rows | integer | não | Linhas de dado do CSV (sem o cabeçalho). |
| exported_at | datetime | não | Quando o CSV foi obtido. O CSV reaproveitado da retomada mantém o momento original. |
| attempted_at | datetime | não | Última tentativa de pedir o CSV. |
| duration_s | decimal | não | |
| phase_times | map&lt;string, decimal&gt; | não | `block`, `drawing`, `menu`, `csv`, `reading`, `writing`, `reload`. |

`status` (enum; o valor em português é o do v1):

| Valor | v1 | Significado |
|---|---|---|
| exported | exportado | CSV obtido e gravado em `file`. |
| no_menu | sem_menu | O autor desligou o menu do visual: não há como exportar. |
| no_csv | sem_csv | O menu abriu, mas não tem "Export to CSV". |
| covered | encoberto | O visual está atrás de outro no mesmo lugar (um controle da aba escolhe qual aparece). |
| not_applicable | nao_se_aplica | Caixa de texto, imagem, conteúdo customizado ou narrativa. |
| not_drawn | sem_desenho | O bloco não desenhou na tela a tempo; `type = UNKNOWN`. |
| timed_out | tempo_esgotado | O CSV não chegou em `csv_wait_s`. |
| tab_stalled | aba_sem_exportacao | A aba parou (3 `timed_out` seguidos); o visual com dados foi pulado sem pedido. |

`vintage_entry`: `control` (string), `published_value` (string), `newest_value` (string), `last_success_at` (datetime), `last_attempt_at` (datetime), `error` (string, nulo se ok), `visuals` (list&lt;visual_entry&gt; com o campo extra `variant`, string, `""` quando não há variantes).

### Arquivos

```
<export_root>/
  inventory.json
  <dashboard_id>/
    export.json
    <aba>/<visual>/<aaaa-mm-dd>.csv        # data de Brasília; o mesmo dia substitui o arquivo
    <aba>/<aaaa-mm-dd>.png                 # print da aba
    _safra_corrente/[<variante>/]<aba>/<visual>/<aaaa-mm-dd>.csv
  .staging/<dashboard_id>/                 # dashboard em andamento e estado da retomada
```

Os nomes de pasta de aba e de visual não carregam caracteres proibidos em nome de arquivo. **Quem lê usa sempre o campo `file`**, nunca monta o caminho. O CSV é UTF-8 (com ou sem BOM), separador vírgula, aspas duplas, como o QuickSight entrega; a implementação não reescreve o conteúdo.

## Semântica e armadilhas conhecidas

- **Quem escolhe o que exportar é o núcleo.** O contrato exporta os dashboards pedidos. A fila do v1 é política do núcleo: entra o dashboard ligado cuja última exportação completa passou de `dias_entre_exportacoes` (7) ou cuja última tentativa falhou; primeiro os nunca exportados, depois os mais antigos e, por último, os que falharam (para o que sempre falha não segurar os outros); nenhum dashboard novo começa depois de `minutos_por_sync` (30). Sem nada vencido e com a lista vista dentro da validade, nem se abre o navegador. A ingestão de cada dashboard é ligada ou desligada pelo operador na tela do núcleo (estado de operação, não deste contrato).
- **Sem API para o usuário IAM:** toda a coleta passa pela tela. O DOM (os `data-automation-id` acima) foi conferido em 17/11/2026 e pode mudar sem aviso; é a maior fonte de quebra do contrato.
- **Título do visual muda sem aviso;** as colunas mudam menos. Por isso os "interpretar" acham o visual pelas colunas do CSV, e `name` é só informativo.
- **O nome do visual não é único** na aba; o `visual_id` é.
- **Estado do painel:** o QuickSight guarda a aba aberta e os filtros por usuário. O "Reset to original" ao abrir e ao fechar é obrigatório; um filtro deixado por uma pessoa no painel se perde.
- **Tabela ainda carregando:** em 19/11/2026, 5 CSVs saíram sem cabeçalho (primeira linha em branco) e às vezes com larguras desiguais. A espera pela carga e o segundo pedido resolvem quase todos; o resto vira lacuna no "interpretar".
- **Visuais sem menu e encobertos** são normais e numerosos (no inventário de 17/11/2026: `Monitoramento Operacional PCM` com 7 sem menu e 10 encobertos; `Motor de Qualidade de Dados`, 17 e 6; `[BSC] Resiliência de APIs`, 36 sem menu; `[BSC] Produtos`, 40 sem menu). Não são erro; o "interpretar" que depender de um visual nessa situação devolve erro de leitura próprio.
- **Memória:** o Firefox com painéis grandes esgota a RAM da máquina. Em 17/11/2026 o `earlyoom` o encerrou. O processo registra memória e swap livres no log a cada falha.
- **Duração:** a primeira carga dos 33 dashboards leva várias coletas (orçamento de 30 min cada).
- **O mesmo dia substitui o arquivo.** Duas exportações no mesmo dia (data de Brasília) do mesmo visual deixam um só CSV; `exported_at` diz a hora.
- **Gravação por dashboard:** o `export.json` novo só aparece quando todos os CSVs do dashboard já estão no lugar.

### Material confidencial

Todos os dashboards trazem o aviso **"Material confidencial e de propriedade do Open Finance Brasil"**. Consequências obrigatórias:

- Nada que sai deles (CSV, PNG, `export.json`) vai para o Git, para issue, para PR, para log nem para a conversa com IA externa. Tudo fica em `export_root`, com acesso restrito ao usuário do serviço.
- **Só o nome dos dashboards e das abas pode ir ao Git** (decisão de 17/11/2026). O conteúdo dos CSVs, nunca.
- Logs registram só números, nomes de fase e ids; nunca o texto de um visual.
- Exemplos, cenários e massa de teste deste repositório usam só dado fictício.
- O PNG da aba também é material confidencial.

## Vigilância em produção

Como não há homologação do "obter", a vigilância é a verificação principal. O núcleo roda a cada exportação e, se reprovar, põe o `dashboard_export` em **quarentena** (os "interpretar" continuam lendo o último conjunto aprovado) e gera alerta.

- **Schema:**
  - `inventory.json` e `export.json` válidos contra os campos acima; `status` dentro do enum; `file` presente e existente quando `status = exported`; `file` dentro de `export_root`.
  - Todo CSV `exported` abre como CSV; o cabeçalho (primeira linha) tem pelo menos uma coluna não vazia. Contar os sem cabeçalho (`header_missing`); não reprova sozinho, mas entra na métrica.
- **Invariantes:**
  - `list_dashboards` devolve pelo menos 1 dashboard e `dashboard_id` único; um dashboard visível ontem e ausente hoje é aviso (`visible = false`), nunca apagado.
  - Um dashboard completo tem pelo menos 1 visual com `status = exported` ou só visuais `not_applicable`; zero exportados num dashboard com visuais de dados reprova.
  - `exported_at` do dashboard não anda para trás; `exported_at` de visual ≥ início da coleta, exceto o reaproveitado da retomada.
  - Nenhum `visual_id` repetido no mesmo dashboard (e variante).
  - O dashboard nomeado por um "interpretar" existe, é visível e foi exportado (os "interpretar" reportam "o dashboard ... ainda não apareceu na lista" ou "ainda não foi exportado" quando não).
- **Volume:**
  - Inventário na ordem de 33 dashboards (17/11/2026); queda maior que 10% numa coleta é suspeita.
  - Por dashboard, o total de visuais e a razão `exported` ÷ visuais com dados não deve cair mais de 20% contra a exportação anterior aprovada.
  - Avisos (não reprovam): visuais `not_drawn`; `timed_out`; `tab_stalled` (o card avisa os da aba parada); exportação do dashboard com mais de 14 dias; safra corrente que falhou na última tentativa.
  - `rows` de um visual que cai a zero depois de ter dados é aviso.
- **Quarentena e aprendizado:** os casos reais que reprovarem, anonimizados (só estrutura, sem dado do painel), viram cenários novos de vigilância.

## Conformidade

A conformidade deste contrato não roda contra o QuickSight. Os cenários abaixo são **conjuntos de exportação fictícios** (um `inventory.json`, `export.json` e CSVs) contra os quais o validador de vigilância do núcleo deve decidir `approved` ou `quarantined`. Todos usam dado fictício do Dream Bank.

| Cenário | Fonte simulada | Saída esperada |
|---|---|---|
| Exportação completa e saudável | 1 dashboard `Painel Fictício A` com 2 abas, 4 visuais `exported`, 1 `not_applicable` (caixa de texto), todos os arquivos existentes | `approved`; `header_missing = 0` |
| CSV sem cabeçalho | Igual ao anterior, mas um CSV `exported` começa com linha em branco e tem 3 linhas de dado depois | `approved` com aviso `header_missing = 1` (o "interpretar" é quem trata) |
| `file` aponta para arquivo inexistente | Visual `exported` com `file` que não está em disco | `quarantined`, motivo `file_missing` |
| Dashboard sem nenhum CSV | `Painel Fictício B` com 6 visuais de tipo `TABLE` todos `no_menu` | `quarantined`, motivo `no_exported_visual` |
| Aba parada | Aba com 3 visuais `timed_out` e 2 `tab_stalled`; as outras abas completas | `approved` com aviso `tab_stalled = 2`, `timed_out = 3` |
| Inventário encolheu | `inventory.json` com 28 dos 33 dashboards do anterior aprovado; os 5 faltantes têm `visible = false` | `approved` com aviso `inventory_shrunk` (queda de 15%); o contrato exige só que o validador sinalize, e o limiar de reprovação é do núcleo (ver "Para validar") |
| Dashboard desaparecido pelo nome | O "interpretar" pede `Painel Fictício A`, que não está no inventário visível | O "interpretar" devolve erro de leitura `dashboard_not_found`, sem tocar no último conjunto aprovado |
| Status fora do enum | `status = "exportado"` (valor em português) | `quarantined`, motivo `invalid_status` |

## Para validar

- [ ] **Onde fica o estado da exportação.** O v1 guarda inventário, visuais e safras em tabelas do SQLite (`dashboard`, `dashboard_visual`, `dashboard_safra`, `dashboard_safra_visual`); este contrato definiu arquivos (`inventory.json`, `export.json`) para a saída ser independente de linguagem e de banco. Opções: (a) arquivos JSON no `export_root`, escritos pelo "obter" (proposta deste contrato); (b) o "obter" devolve o objeto pela API e o núcleo grava. **Recomendação: (a)**, porque os "interpretar" ficam testáveis só com uma pasta fictícia (homologação) e o núcleo ainda pode indexar o JSON no banco.
- [ ] **Estrutura de pastas.** O v1 grava `<dashboard>/<aba>/<visual>/<aaaa-mm-dd>.csv` e a documentação dele não diz se `<dashboard>` é o nome ou o id; o contrato manda sempre ler o campo `file`. Opções: (a) pasta por `dashboard_id`, que não muda quando renomeiam o painel; (b) pasta por nome. **Recomendação: (a)**; migrar o histórico do v1 exige um mapa de pastas (não lido por esta especificação: `data/` do v1 é confidencial).
- [ ] **Divergência com o app do Caetano.** O `openfinance-incident-intelligence` tem um conector `quicksight` que chama a **API REST do QuickSight** (`GET /accounts/{id}/dashboards`, assinatura AWS SigV4 com chave de acesso e região; `apps/api/WorkspaceConnectors.cs`) e só valida metadados; a documentação dele diz "exportação automática QuickSight fora da capacidade validada" e "importação CSV/JSON é o caminho validado" (`docs/dominio/indicadores.md`). O v1 afirma que o usuário IAM do Dream Bank **não tem API**, e por isso entra pela tela. Opções: (a) manter só a tela; (b) usar a API quando a companhia der uma identidade com permissão de exportação (o contrato de saída não muda). **Recomendação: (a) agora, com a saída deste contrato independente do meio; revisar (b) quando houver identidade com RLS e licença.** O app do Caetano não documenta nenhum esquema de CSV de PCM, IQD, IQF, veredito ou certificações: não há o que reconciliar nas colunas, só nas catalogações (ver F4 a F7).
- [ ] **Credencial do cofre.** O v1 usa três chaves (`quicksight_conta`, `quicksight_usuario`, `quicksight`); o app do Caetano guarda a credencial do QuickSight cifrada por ator no cofre local (ADR-0032 e ADR-0036), com a chave de acesso AWS e a região. Decidir o formato único do cofre da companhia. **Recomendação:** o contrato exige só o nome `quicksight` e que o valor traga conta, usuário e senha; o formato interno é do cofre.
- [ ] **Dashboards sem fonte no catálogo.** O v1 lê, além dos citados, `Monitoramento Preventivo`, `[BSC] Resiliência de APIs`, `[BSC] Produtos` (prévia do veredito), `Área de gestão de desconformidades 2.0`, `Indicadores de Monitoramento Regulatório e Governança Operacional - Participantes` (planos de adequação) e `Controle de Tickets do Service Desk (SysAid)` (F1). Só o último tem fonte no catálogo (F1). Pela D2, uma fonte nova exige mudar o catálogo. **Recomendação:** abrir fontes F17 em diante para os cinco primeiros; até lá, a prévia do veredito (F6) fica sem esses dados.
- [ ] **Limiar de queda do inventário e de visuais.** Os 10% e 20% da vigilância são propostas (o v1 só avisa, não reprova). **Recomendação:** começar como aviso e promover a reprovação depois de 2 semanas de dado real.

## Origem

- `sentinela-opf-v1/docs/arquitetura.md` (QuickSight: "O que coleta", "Situação do visual", "Visual sem CSV no prazo", "Aba parada", "Visuais sem tempo conhecidos", "Esperas do pedido", "Tabela ainda carregando", "Estado do dashboard", "Safra corrente", "Variantes e visuais da safra", "Sem dado parcial", "Retomada", "Fila e orçamento"; e o material confidencial).
- `sentinela-opf-v1/sentinela/quicksight/navegador.py`: login (`entrar`), seletores, `listar_dashboards`, `abrir_dashboard`, `voltar_ao_original`, `abas`, `ir_para_aba`, `blocos`, `ver_bloco`, `exportar_csv`, `_pedir_csv`, `csv_sem_cabecalho`, `host_permitido`, `ler_visual`, `datasets`, `print_png`, e os prazos padrão (`espera_menu` 3, `espera_csv` 180, `espera_pagina` 90, `espera_bloco` 20, `espera_carga` 30).
- `sentinela-opf-v1/sentinela/quicksight/coletor.py`: constantes `SEM_TEMPO_SEGUIDOS_ABA = 3`, `SEM_TEMPO_SEGUIDOS_MAXIMO = 6`, `ESPERA_MENU_CURTA_S = 1`, `espera_csv_s = 180`, pasta de preparo por dashboard.
- `sentinela-opf-v1/sentinela/quicksight/leitura.py`: o que o "interpretar" espera encontrar (`dashboard_por_nome`, `visuais_exportados`, `visuais_da_safra`).
- `sentinela-opf-v1/config/fontes.yaml` (fonte `quicksight`: parâmetros e chave de credencial).
- `sentinela-opf-v1/docs/inventario-quicksight.md`: contagens de 17/11/2026 (33 dashboards, visuais sem menu e encobertos).
- `openfinance-incident-intelligence/apps/api/WorkspaceConnectors.cs`, `docs/dominio/indicadores.md`, `docs/estado-atual.md`, `GOVERNANCE.md` (item 11) e `policies/security.md`: a divergência do conector.
- `sentinela-opf/docs/spec.md`: D2, D3, D5, seções 3 e 4.
