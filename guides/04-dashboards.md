# Guia 04: interpretar os dashboards do regulador

Como transformar os CSVs exportados do QuickSight em dado tipado, e o que o núcleo conclui de cada painel. Foi escrito para uma LLM que vai implementar do zero e não tem acesso ao v1.

**O que este guia é e o que ele não é**

- Para os painéis **com contrato** (F1, F4, F5, F6, F7, QS), o contrato é a norma. O guia ensina o método e as armadilhas e aponta a seção do contrato; não repete colunas nem schemas. Se os dois divergirem, vale o contrato, e a divergência conhecida está na seção 8.
- Para os cinco painéis **sem contrato** (Monitoramento Preventivo, [BSC] Resiliência de APIs, [BSC] Produtos, Área de gestão de desconformidades 2.0 e planos de adequação), o guia traz tudo o que se sabe. Esse texto é **insumo para o contrato, não decisão**: as fontes seguem sem contrato aprovado (item 8 do "Para validar" de `docs/spec.md` e o item de dashboards sem fonte do "Para validar" de `contracts/QS-obter-quicksight.md`). Não implemente essas fontes em produção antes da decisão.
- Toda a massa de exemplo é fictícia. Nomes de painéis, abas e colunas são os que os painéis usam. O banco é sempre o Dream Bank.
- Os snippets são **exemplos** (Python ou pseudocódigo), não código a copiar.

**Índice:** 1. O que você vai construir · 2. Método comum · 3. Painel a painel · 4. A prévia do mês · 5. Conferências cruzadas · 6. Ordem de implementação e testes · 7. Diagnóstico · 8. Divergências e lacunas · 9. Origem

---

## 1. O que você vai construir

### 1.1 As duas metades

```
QuickSight ──obter (QS)──▶ pasta de exportação ──interpretar (este guia)──▶ dado tipado ──▶ núcleo conclui
             só verificado      inventory.json          homologado com              incidente, sinal de risco,
             em produção        export.json + CSVs      arquivos fictícios          prévia, conferência, aderência
```

- **Obter** é o `QS`. Ele já entregou arquivos; nada aqui fala com a rede.
- **Interpretar** é a fonte: lê arquivos e devolve linhas tipadas. Não decide conformidade, não abre incidente, não conhece prazo interno (D3).
- **Concluir** é o núcleo: regra do Manual, incidentes, sinais, conferências.

Uma dica de separação: se a frase contém "meta", "atenção", "pode fechar", "diverge", "incidente" ou "risco", a regra é do núcleo. Se contém "coluna", "fração", "data", "cabeçalho", é da fonte.

### 1.2 Mapa painel → fonte → item → quem usa

| Painel (nome exato no QuickSight) | Fonte ou contrato | Item do Manual | O que o núcleo tira |
|---|---|---|---|
| Painéis da PCM (nomes em F4) | F4 `read_panel` | 2.4 | Incidente por indicador e dia; regra do 2.4 na prévia; referências `pcm:` |
| Motor de Qualidade de Dados (nome em F5) | F5 `read_quality` | 2.5 | IQD, posição, incidente por família do IQF, tickets do MQD, prévia do 2.5 |
| Painel Consolidador Métricas Regulatórias | F6 `read_verdict` | todos | Veredito oficial, situação atual, sinal de risco `veredito` |
| Painéis de certificação (nomes em F7) | F7 | 2.2 I | Execuções, marcos, agenda regulatória; marcos entram na prévia do 2.2 I |
| Painéis com histórico de chamados | F1 `read_history` ("Origem 2") | 2.3 e apoio | Chamados que a API não traz; tickets do MQD antigos |
| **Monitoramento Preventivo** | **sem contrato** | 2.3, 2.2 II, 2.6.1 | Prévia pelos chamados |
| **[BSC] Resiliência de APIs** | **sem contrato** | 2.1 I, II, III | Prévia do 2.1 e histórico mensal por API |
| **[BSC] Produtos** | **sem contrato** | 2.6.2 I, II, III | Prévia da taxa de conversão |
| **Área de gestão de desconformidades 2.0** | **sem contrato** | 2.2 I–IV, 2.3, 2.6.1 | Porquê de cada item e mês, incidentes em aberto, versões para a prévia do 2.2 |
| **Indicadores de Monitoramento Regulatório e Governança Operacional - Participantes** | **sem contrato** | qualquer item com plano | Planos de adequação, incidente de entrega atrasada, sinal de risco `plano`, degrau |
| (não é painel) diretório de participantes | F9 | 2.2 I, III, IV | Versões e modalidades publicadas, na prévia |

Os 14 itens que a prévia do v1 conhece: 2.1 I, 2.1 II, 2.1 III, 2.2 I, 2.2 II, 2.2 III, 2.2 IV, 2.3, 2.4, 2.5, 2.6.1, 2.6.2 I, 2.6.2 II, 2.6.2 III. A lista dos itens é referência versionada (D12), não vem de importação.

### 1.3 Vocabulário

| Termo | Significado |
|---|---|
| Veredito oficial | `C` ou `NC` por item e mês, do Painel Consolidador. Nunca é recalculado. |
| Situação atual | `C` ou `NC` de hoje por item, sem mês, do mesmo painel. |
| Prévia | Estimativa do núcleo para os meses ainda sem veredito: `C`, `NC`, `atencao` ou `sem`. |
| Desconformidade | O porquê da situação de um item num mês, pelo painel de desconformidades. |
| Plano de adequação | Cronograma de entregas que o regulador cobra depois da não conformidade, num chamado. |
| Safra | Versão publicada do dado de um painel. **Fechada** cobre o mês inteiro; **corrente** é a mais nova, que pode ser prévia de um mês em curso. |
| Retrato | Lista completa do que está em aberto num escopo. O que estava no retrato anterior e não está no novo é encerrado pelo núcleo. |

Na saída nova, use os enums dos contratos (`C`, `NC`) e, na prévia, sugestão: `compliant`, `non_compliant`, `attention`, `no_data`. O guia usa os do v1 por serem mais curtos.

---

## 2. Método comum

Faça estes passos uma vez, como uma biblioteca de leitura, e use-os em todos os painéis. Cada um diz **como**, **por quê**, **deu certo se** e **se falhar**.

### Passo 1. Achar o dashboard pelo nome

- **Como:** em `inventory.json`, o nome **exato** do dashboard com `visible = true`. Nome repetido: vale o exportado mais recentemente (sem data por último; depois, o id).
- **Por quê:** o id muda quando o regulador recria o painel; o nome muda pouco. O nome é parâmetro da fonte, com o valor padrão do painel conhecido.
- **Deu certo se:** há um dashboard com exportação.
- **Se falhar:** dois erros diferentes, porque pedem ações diferentes:
  - não está na lista: `o dashboard "<nome>" ainda não apareceu na lista do QuickSight`;
  - está, sem exportação: `o dashboard "<nome>" ainda não foi exportado pelo QuickSight`.

### Passo 2. Listar os visuais legíveis

- **Como:** em `export.json`, os visuais com `status = exported` e `file` existente no disco, em ordem de tela (`tab_order`, `order`). Leia sempre o caminho do campo `file`; nunca monte o nome do arquivo.
- **Por quê:** a ordem de tela é o último critério de desempate, e o nome do arquivo não é contrato. O status importa: um visual que hoje está `no_menu` pode ter um CSV velho no disco (ver seção 8, item 6).
- **Safra corrente:** os visuais dela vêm em `current_vintage` (seção "Safra corrente" do QS), separados dos da exportação normal. Alguns trazem `variant` (o valor do controle). Nunca misture as duas listas: as colunas são as mesmas e os números, não.

### Passo 3. Ler só o cabeçalho de cada CSV

- **Como:** abra em `utf-8-sig` (tira o BOM), leia a primeira linha com um leitor de CSV de verdade e normalize cada coluna com `strip` e `casefold`.
- **Por quê:** achar o visual pelas colunas exige os cabeçalhos de todos os visuais, mas há tabelas com mais de 90 mil linhas. Leia o resto em streaming, e só do visual escolhido.
- **Armadilha:** há cabeçalho com vírgula dentro (`"Dias Fora do SLA - 0,5%"`). `Split(',')` quebra.
- **Armadilha:** colunas sem nome e valores que sobram na linha (mais campos que cabeçalhos) são descartados. Coluna repetida: a última vence no leitor por dicionário.

### Passo 4. Achar o visual pelas colunas

Nunca pelo título nem pelo id: títulos vêm vazios, iguais ou com typo.

```python
# exemplo
def find_visual(visuals, required, preferred=(), without=()):
    candidates = []
    for screen_order, visual in enumerate(visuals):
        cols = visual.columns                       # strip + casefold, com acento
        def present(req):                           # tupla = qualquer uma serve
            return any(c in cols for c in req) if isinstance(req, tuple) else req in cols
        if not all(present(r) for r in required):
            continue
        if any(text in c for text in without for c in cols):   # "contém", não "é igual"
            continue
        score = sum(c in cols for c in preferred)
        candidates.append((-score, len(cols), screen_order, visual))
    return min(candidates, key=lambda t: t[:3])[3] if candidates else None
```

- **Regra:** todas as `required`; nenhuma coluna que **contenha** um texto de `without`; desempate por mais `preferred`, depois **menos colunas**, depois ordem de tela.
- **Por que menos colunas:** o visual mais enxuto que tem o que você precisa costuma ser o agregado certo, e não uma tabela de detalhe que por acaso contém as mesmas colunas.
- **Exceções, só em dois painéis:** em Monitoramento Preventivo vale o de **mais linhas**; em planos, o de **mais colunas conhecidas** e depois menos colunas (seções 3.6 e 3.10).
- **Grafia é dado:** `disponiblidade`, `congloemrado`, `dt_analisys_month` e `mês analise` (sem acento num visual) × `mês análise` (com acento noutro) são os nomes reais. Aceite a grafia errada e, quando houver, a certa, com a tupla de alternativas.
- **Deu certo se:** o visual tem linhas e o período esperado.
- **Se falhar:** erro do indicador com texto que diz o que faltava em linguagem de painel ("a aba não tem o visual do marco").

### Passo 5. Ler as linhas

- `strip` em todo valor. Valor que não é texto (campo extra) sai.
- **CSV sem cabeçalho:** o QuickSight às vezes exporta só os dados. O `QS` grava como veio. A primeira linha de dados vira "cabeçalho" e nenhuma coluna exigida casa, então o visual simplesmente não é achado. Onde o título do visual prova que a tabela devia existir (certificações, F7), o erro diz `o CSV veio sem cabeçalho`. **Nunca** adivinhe colunas por posição.
- **Deu certo se:** `rows_read = rows_out + rows_not_understood + rows_of_others`. Toda linha cai em exatamente um dos grupos.

### Passo 6. Normalizar

| Tipo | Regra do v1 | Exemplos |
|---|---|---|
| Número | Tira `%` e espaços. Com `,` e `.`: tira `.` e troca `,` por `.`. Só `,`: vira `.`. Só `.`: já é decimal. Não finito ou inválido: nulo. | `"1.234,5"`→1234,5; `"0,98"`→0,98; `"98%"`→98; `"1.234"`→**1,234** |
| Inteiro | Número e arredondamento para o par. | `"2.5"`→2; `"3.5"`→4 |
| Data | `^aaaa-m-d` ou `^d/m/aaaa`; ignora o resto (hora). Data inexistente: nulo. | `"2026-10-01 00:00:00"`→`2026-10-01`; `"1/10/2026"`→`2026-10-01`; `"31/02/2026"`→nulo |
| Mês | Data cortada em `aaaa-mm`. | |
| Situação | Espaços juntos, sem caixa: `c`, `conforme`→C; `nc`, `não conforme`, `nao conforme`→NC; resto→nulo. | `"Não  conforme"`→NC; `"?"`→nulo |
| Texto para comparar | **Dois modos**, e eles não são intercambiáveis (abaixo). | |
| Percentual para exibir | 2 casas, sem zeros nem separador no fim, vírgula, `%`. | 97.85→`97,85%`; 95.0→`95%` |

**Os dois modos de texto:**
- `fold_keep_accents`: `casefold` e espaços juntos. Mantém acento. Usado em veredito, desconformidades e Monitoramento Preventivo.
- `fold_no_accents`: NFKD, tira combinantes, `casefold`, espaços juntos. Usado nas colunas dos planos. Também troca `3º` por `3o`.

Escolha um por campo e registre no contrato. Trocar o modo muda o que casa (a subcategoria do 2.2 II depende do acento).

**Escala de percentual: nunca deduza calado.** O mesmo tipo de número vem como fração (0,9876) num painel e em pontos (98,76) noutro. Cada campo tem escala declarada e conferida:

| Campo | Escala no CSV | Conferência do v1 |
|---|---|---|
| PCM | ver F4 | sem tolerância |
| IQD e IQF | fração | até 1,01 (F5) |
| `% fora` e `% mês` das desconformidades | fração | fora de 0–1: **erro da aba** `percentual fora de 0 a 1: "<valor>"` |
| Disponibilidade no histórico mensal | fração | acima de 1,5 divide por 100 |
| Disponibilidade na prévia do 2.1 II e taxas do 2.6.2 | fração | **nenhuma** (seção 8, item 12) |

**Porte para .NET:**

| Python | .NET | Armadilha |
|---|---|---|
| `float("0.98")` | `double.Parse(s, NumberStyles.Float, CultureInfo.InvariantCulture)` | Com cultura pt-BR o ponto vira milhar. Nunca use a cultura da máquina. Rejeite `NaN` e infinitos. |
| `round(x)` | `Math.Round(x, MidpointRounding.ToEven)` | O padrão do `Math.Round` já é para o par; explicite. `(int)x` trunca, `Convert.ToInt32(double)` arredonda para o par. |
| `round(x, 4)` | `Math.Round(x, 4, ...)` | Python arredonda o valor decimal exato do double; o .NET escala antes. Empates aparentes (`2.675`) podem divergir. Fixe testes com os casos da seção 6. |
| `f"{x:.2f}"` | `x.ToString("F2", InvariantCulture)` | Empate exato pode divergir (`0.125`). Teste; não dependa da última casa para decidir regra. |
| `casefold()` | `ToLowerInvariant()` | Iguais para português; diferem em `ß` e ligaduras. Nunca `ToLower()` (cultura). |
| NFKD sem combinantes | `Normalize(FormKD)` e filtrar `NonSpacingMark` | Verifique com `InvariantGlobalization` ligado, que muda o suporte de ICU. |
| `re` `\d` | `[0-9]` ou `RegexOptions.ECMAScript` | `\d` aceita dígitos de outros alfabetos. |
| `min/max/sorted` estáveis | `OrderBy/ThenBy` (estável) | `List.Sort` e `Array.Sort` **não** são estáveis. |
| `Counter.most_common(1)` | `GroupBy` e `OrderByDescending(Count)` | Empate: o primeiro que apareceu. `Dictionary` não garante ordem. |
| comparação de datas ISO em texto | `string.CompareOrdinal` ou `DateOnly` | `string.Compare` sem ordinal usa cultura. |
| `weekday() == 4` | `DayOfWeek.Friday` | No Python segunda = 0; no .NET domingo = 0. |
| `0.8` em `double` | `decimal` ou `double` | Escolha um e mantenha: `8/10 >= 0.8` tem que ser verdadeiro. `0.62 - 0.61 < 0.02` também é comparação de ponto flutuante. |
| `all(x.valid)` com 0 | `x is > 0` | Em Python, 0 e nulo são falsos: peso 0 derruba a ponderação (seção 4.6). |

### Passo 7. Filtrar o que é do Dream Bank

- **Como:** o nome do conglomerado ou da instituição é parâmetro (aceite uma **lista de grafias**). Compare com o modo de texto do campo. Coluna ausente: o painel já veio filtrado, todas as linhas valem.
- **Por quê:** o painel traz outros participantes, e o dado deles é confidencial. Conte e descarte; nunca guarde nem mostre nome de outra instituição.
- **Se nenhuma linha é do Dream Bank e o CSV tem linhas:** é **erro**, não "zero". Zero significaria conforme.
- **Sinal:** linhas de outros conglomerados viram aviso, porque pode ser o Dream Bank escrito de outro jeito.

### Passo 8. Chave e duplicatas

| Painel | Chave | Duplicata |
|---|---|---|
| Veredito mensal | (item, mês) | a última linha vale |
| Situação mensal das desconformidades | (item, mês) | qualquer NC no mês → NC |
| Tabela diária das desconformidades | (marca, endpoint, versão) por dia | conjunto; a última do dia vale |
| Planos | chamado | a primeira linha define; as seguintes só completam campo vazio |
| Entregas | nenhuma | cada linha é uma entrega (o painel **repete** as ações em cada item) |
| Resiliência por API | (casa, método, endpoint) | as duas abas se juntam numa linha |
| Conversão | (item, semana) | cada linha é uma semana |
| PCM, IQD, certificações, histórico | ver F4, F5, F7, F1 | |

### Passo 9. Retrato × histórico: o que a leitura substitui

| Dado | O que a leitura boa faz | O que preserva |
|---|---|---|
| Veredito mensal | Substitui os meses de `min` a `max` lidos | Meses anteriores ao mínimo (o painel deixa de mostrar meses velhos) |
| Situação atual | Zera a de todos os itens e regrava | Escopo e cadeira já conhecidos |
| Desconformidade mensal | Substitui `min`–`max` do item | Meses anteriores; apaga a outra grafia do item |
| Versões do último dia | Substitui tudo do item | nada |
| PCM | Substitui `data_inicio`–`data_fim` | Dias anteriores |
| IQD, IQF, oficial | Substitui meses `inicio`–`fim` | Anteriores |
| Planos e entregas | Substitui **tudo** | nada (um plano que saiu do painel sai daqui) |
| Resiliência mensal | Substitui o mês inteiro, com as APIs | Outros meses; a prévia **nunca** substitui a safra fechada |
| Prévia por item | Apaga e refaz toda a cada coleta | nada |
| Histórico de chamados | Só cresce (some do painel → `present = false`) | tudo |

**Por que substituir por intervalo:** o regulador corrige o passado, e a linha corrigida pode sumir. Substituir só as chaves lidas deixaria a linha errada viva.

### Passo 10. Erro por indicador, nunca global

- Cada indicador (ou aba) tem estado próprio: `read` ou `error`, texto, `exported_at`, período, linhas, não entendidas.
- O erro de um não impede os outros. Capture: visual ou painel não achado, arquivo ausente, codificação inválida, CSV inválido. Erro de programação não é capturado.
- No erro, **grave o erro e mantenha os dados e o período da última leitura boa**. Não entregue retrato: sem retrato, o núcleo deixa os incidentes como estão.
- **A diferença que mais importa:** retrato vazio = "li e não há nada aberto" (encerra os incidentes). Sem retrato = "não sei" (não mexe). Confundir os dois fecha incidente real.
- Completude = indicadores lidos sem erro ÷ total.

### Passo 11. Dado velho

- `exported_at` acompanha toda leitura e toda conclusão; com vários visuais, vale o **mais antigo**.
- Pela política do núcleo descrita no QS, o dashboard é reexportado quando a última exportação completa passou de 7 dias, e há aviso acima de 14. Dashboard com ingestão desligada: aviso enquanto estiver assim.
- A prévia usa `exported_at` (não a data da coleta) como "até onde vai o dado" (seção 4).
- Conferências só comparam o que **os dois lados** cobrem (seção 5).

### Passo 12. O que a fonte devolve

Sugestão de envelope por indicador, no molde de F5 e F6 (o envelope comum está em aberto: item 10 do "Para validar"):

```json
{"indicator": "ticket_sla", "status": "read", "error_code": null, "error_text": null,
 "dashboard_id": "d-ficticio", "visual_id": "v-ficticio", "tab": "Aba", "exported_at": "2026-11-17T09:00:00Z",
 "period_start": "2026-09", "period_end": "2026-11", "rows_read": 120, "rows_not_understood": 1,
 "rows_of_others": 0, "rows": []}
```

---

## 3. Painel a painel

### 3.1 PCM (F4)

Contrato: `contracts/F4-reportes-pcm.md`, todas as seções. Aqui, o método e o que é do núcleo.

1. Leia `d1` e `d7` como indicadores independentes; um com erro não afeta o outro.
2. Normalize rota e percentual como F4 manda (atenção ao `d7` em fração).
3. Mais de um reportador para o mesmo dia e rota: fica o **pior** percentual (núcleo).
4. **Incidente:** um por indicador e dia com rota abaixo da meta (95 no `d1`, 99 no `d7`), não um por rota. A descrição lista as rotas da pior para a melhor (empate pela rota), até 40.
5. Janela de acompanhamento de 7 dias: o escopo (indicador e dia) que sai da janela recebe retrato vazio e encerra.
6. Aderência em 30 dias. Completude = (chamados verificados + indicadores lidos) ÷ (chamados + 2).

**Armadilhas:** só `d1` lido não permite dizer que o `d7` está bem; o dia sem linha de uma rota não é 100%; a meta é por indicador, parâmetro compartilhado com o item 2.4 da prévia (não copie o número em dois lugares).

### 3.2 IQD e IQF (F5)

Contrato: `contracts/F5-iqd-iqf.md`.

1. Leia na ordem `iqd`, `iqf`, `official`, `tickets`: as instituições do conglomerado saem do `iqd`, e `iqf` depende delas (sobre usar leitura anterior quando o `iqd` falha, seção 8, item 3).
2. Núcleo: posição = 1 + quantas instituições têm IQD **maior** (empate divide a posição); mediana com 4 casas.
3. Núcleo: incidente por família não conforme na janela de 3 meses; mesma família em duas instituições → pior IQF. Título: `IQF abaixo da meta de 95% na família <família>`.
4. Tickets: substitui os dias de solicitação cobertos e grava por número.

**Armadilha:** o IQD do mês sai depois de o mês fechar. Ausência do mês corrente não é falha nem zero.

### 3.3 Veredito (F6)

Contrato: `contracts/F6-veredito-manual.md`, "Normalização", "Semântica" e cenários V1–V10.

1. Duas leituras independentes: `monthly_verdict` e `current_status`.
2. Para achar a situação atual sem cair no visual mensal: exija conglomerado, escopo, item e o status, e **exclua** `item_label`.
3. Ordenação dos itens: tupla numérica e depois o romano. Ordem de texto põe `2.10` antes de `2.3`.
4. O nome do item é o do mês mais recente em que aparece.
5. Núcleo: sinal `veredito` por item NC no último mês oficial (seção 4.12).

**Armadilhas:** o agregado "% de instituições conformes" não é o veredito; `itens avaliados = 0` não decide; a aba "Visão Instituição" sai vazia porque depende de um parâmetro escolhido na tela.

### 3.4 Certificações (F7)

Contrato: `contracts/F7-certificacoes.md`.

1. Há várias tabelas; cada uma substitui só a própria leitura. Tabela que sumiu do painel apaga o que tinha e entrega retrato vazio; tabela com erro não entrega.
2. Rótulo repetido ganha ` (2)`. CSV sem cabeçalho só é erro quando o título casa com o de uma tabela conhecida; senão é visual alheio.
3. Gravidade: `nao_aplica < conforme < pendente < nao_conforme`. Falhas: `nao_conforme` e `pendente`. Aviso com 30 dias do marco.
4. Saída que a prévia do 2.2 I consome: execuções com `milestone_date`, situação hoje e situação **no marco** (são campos diferentes: conforme só depois do marco é não conforme no marco).

### 3.5 Histórico de chamados (F1, "Origem 2")

Contrato: `contracts/F1-chamado.md`, "Origem 2", regras 14–19 e cenários 18–22; política de texto (`full`, `redacted`, `none`) é decisão em aberto.

Método: visual pela lista de colunas do contrato; número `^\d+(?:\.0+)?$`; linha sem número ou sem data de solicitação é ignorada; nenhum chamado é erro; nada é apagado (o que some fica `present = false`). Use-o para os tickets do MQD (4.10) e para conferência, nunca para sobrepor o estado que a API do Service Desk traz.

### 3.6 Monitoramento Preventivo (sem contrato)

**Itens:** 2.3, 2.2 II e 2.6.1. **Para que serve:** é a tabela de chamados do regulador com o relógio do SLA como **ele** conta. A API do Service Desk não traz "fora do SLA" nem "dobro do prazo" na conta oficial.

#### Achar
- Dashboard: `Monitoramento Preventivo` (aba única).
- Colunas **exigidas** (casefold, com acento): `nr. ticket`, `sla estimado`, `atraso`, `prazo de sla`, `data de encerramento`, `categoria`, `subcategoria`.
- Opcionais: `tempo restante até prazo de sla (dias úteis)`, `tempo restante até dobro prazo de sla (dias úteis)`. Sem elas, não há "vencendo" (nulo não conta).
- Preferidas e exclusão: nenhuma.
- **Desempate: o visual com mais linhas.** Os outros são recortes (só abertos, só acima do dobro). Para contar linhas é preciso ler todos os candidatos.
- Nenhum: `o painel não tem a tabela de chamados com o prazo do SLA`.

Cabeçalho da massa de teste: `SLA ESTIMADO,Status SLA,Atraso,Mês Analise,Nr. TICKET,Status,Categoria,Subcategoria,Prazo de SLA,Data de encerramento,Tempo Restante até Prazo de SLA (Dias úteis),Tempo Restante até Dobro Prazo de SLA (Dias úteis)`.

#### Colunas e tipos

| Coluna | Campo sugerido | Regra |
|---|---|---|
| `sla estimado` | `closed`, `out_of_sla` | `DENTRO do SLA`, `FORA do SLA`, `ENCERRADO - Dentro do SLA`, `ENCERRADO - Fora do SLA`. Encerrado se **começa** com `encerrado`; fora se **contém** `fora`. |
| `atraso` | `over_double` | Verdadeiro se começa com `superior` (`Superior Dobro SLA`; o outro valor é `Inferior Dobro SLA`). |
| `prazo de sla` | `due_date` | Data, obrigatória. |
| `data de encerramento` | `closed_on` | Só vale quando `sla estimado` diz encerrado; nesse caso é obrigatória. Num não encerrado, é **ignorada** mesmo preenchida. |
| `tempo restante até prazo…` | `business_days_left` | Inteiro ou nulo; pode ser negativo. |
| `tempo restante até dobro…` | `business_days_left_to_double` | Inteiro ou nulo. |
| `categoria`, `subcategoria` | iguais | Comparar com `fold_keep_accents`. |

Linha não entendida: sem `sla estimado`, sem `prazo de sla`, ou encerrada sem data. Nenhum chamado entendido: o indicador falha.

O v1 não guarda o número do chamado nem texto: o incidente vem do Service Desk. O contrato pode querer o número para conferência, e isso fica a decidir.

#### O que o núcleo conclui
Só a prévia (4.3). **Não abre incidente**: o chamado já é um incidente da fonte do Service Desk.

#### Armadilhas
- Use `encerrado` pelo `sla estimado`, não pela coluna `Status` nem pela data preenchida.
- `out_of_sla` e `over_double` são o estado **na exportação**. Um chamado que vence em setembro e só estoura o dobro em outubro aparece como dobro nos dois meses em que foi contado. É o que o v1 faz.
- "Dias úteis" do painel é pronto; não recalcule com calendário próprio.

### 3.7 [BSC] Resiliência de APIs (sem contrato)

**Itens:** 2.1 I (tempo de resposta), 2.1 II (disponibilidade), 2.1 III (sobrecarga, HTTP 529). **Duas safras:** a da exportação normal e a corrente (controle `Referência`, abas Tempo de Resposta, Disponibilidade e Sobrecarga; até 3.000 linhas por visual).

#### Achar as tabelas

| Tabela | Colunas exigidas | Exclusão |
|---|---|---|
| Tempo de resposta por API (2.1 I) | `endpoint`, `apis não conformes`, `dias fora do sla - 100%`, `dias fora do sla - 120%` | |
| Disponibilidade por API (2.1 II) | `endpoint`, `apis não conformes`, `dias fora do sla - diária`, `dias fora do sla - longa`, e `disponiblidade` **ou** `disponibilidade` | |
| Sobrecarga por instituição (2.1 III) | `sobrecarga`, `dias fora do sla - 0,5%`, `dias fora do sla - 5%`, `status` | coluna que contenha `endpoint` |

Cabeçalhos da massa de teste:
- tempo: `_visaoInstituicao,Casa,Metodo_HTTP,Endpoint,Volume,Tempo de Resposta,Dias Fora do SLA - 100%,Dias Fora do SLA - 120%,APIs Não Conformes,Status`
- disponibilidade: `Instituição,Casa,Método,Endpoint,Chamadas Válidas,Disponiblidade,Dias Fora do SLA - Diária,Dias Fora do SLA - Longa,APIs Não Conformes,Status Disp. Diária`
- sobrecarga: `Instituição,Casa,Chamadas Válidas,Sobrecarga,"Dias Fora do SLA - 0,5%",Dias Fora do SLA - 5%,Status`

Uma tabela ausente deixa o item dela `sem` (`A safra do painel não tem a tabela deste item`). Nenhuma: a safra falha com `o painel não tem as tabelas de tempo de resposta, disponibilidade e sobrecarga por API`.

#### Descobrir o mês da safra
Nada no CSV das tabelas diz o mês. Descubra pelos **gráficos diários das mesmas abas** das tabelas achadas:
1. Nos visuais das abas, procure a coluna `safra`; só se ela não der nenhum dia, a coluna `dia`.
2. A linha conta se a data é válida e **alguma outra coluna, cujo nome não contenha `limiar`, tem número**. O gráfico traz todos os dias do mês, com o limiar preenchido e a medida vazia nos dias ainda não publicados; sem essa regra, toda prévia pareceria fechada.
3. `until = maior dia`; `month = until[:7]`; em curso se `until` < último dia do mês.
4. Nenhum dia: `as abas de tempo de resposta, disponibilidade e sobrecarga não têm os dias do mês`.

Uma aba de Notas (`Safra,Nota`) não deve contar: a coluna `nota` não é número.

#### Outros campos da safra
- **Publicada em:** coluna `dados publicados em:` (com dois-pontos), primeira data válida.
- **Limiares de disponibilidade:** o **maior** valor da coluna, arredondado a 4 casas (`0.9500001`→0,95), nos visuais da aba da tabela. Diário: `_disponibilidade_curta_limiar_heavy (custom)` ou `limiar disp. diária`, padrão 0,95. Longo: `_disponibilidade_longa_limiar_heavy (custom)` ou `limiar disp. longa`, padrão 0,995. O maior, porque o gráfico repete o limiar por dia e pode ter linha zerada.
- **Linha não conforme:** `apis não conformes` (inteiro) maior que zero **ou** a primeira coluna que começa com `status` diz NC.

#### Safra corrente
- Só entra se o mês dela é **posterior** ao da fechada. Sem fechada, o indicador inteiro falha (mesmo com corrente boa).
- Cinco motivos para um mês sem safra (textos em 4.4).
- Falha na corrente, ou erro na última tentativa registrada pelo QS: os itens do 2.1 entram em `keep` (os sinais de risco ficam como estavam).

#### Histórico mensal por API
A mesma exportação alimenta o histórico de resiliência (tela Conformidade no v1). Visuais:

| Visual | Exigidas | Exclusão |
|---|---|---|
| Geral disponibilidade | `chamadas válidas`, `disponibilidade`, `apis não conformes` | `endpoint`, `safra` |
| Geral tempo | `volume`, `tempo de resposta`, `apis não conformes` | `endpoint`, `safra`, `reporte` |
| API disponibilidade | a tabela do 2.1 II | `safra` |
| API tempo | a tabela do 2.1 I mais `tempo de resposta` | `safra` |

Regras:
1. Nenhuma das quatro: não grava nada.
2. Visão geral com mais de uma linha: a de maior `chamadas válidas` (ou `volume`).
3. Chave da API: (casa, MÉTODO em maiúsculas, endpoint). Método em `método`, `metodo_http` ou `metodo`. Sem endpoint: ignorada.
4. Disponibilidade maior que 1,5 é percentual: divide por 100.
5. Limiares: dos visuais da aba da tabela por API de disponibilidade; sem ela, de todos.
6. Grava o mês inteiro no lugar do que havia. A prévia não substitui a fechada; a fechada substitui a prévia, e as APIs da prévia saem junto.
7. Só grava a corrente se o mês é maior que o da fechada.
8. Carga inicial: com o histórico vazio, aproveite as exportações já existentes uma vez; a safra que não dá para ler é pulada.

Campos: mês (`month`, `vintage` `closed`/`preview`, `until`, `published_on`, `availability`, `valid_calls`, `non_compliant_availability_apis`, `response_time`, `volume`, `non_compliant_response_apis`, `daily_threshold`, `long_threshold`) e por API (`brand`, `method`, `endpoint`, `valid_calls`, `availability`, `days_out_daily`, `days_out_long`, `nc_availability`, `volume`, `response_time`, `days_out_100`, `days_out_120`, `nc_response_time`).

Leitura das faixas (núcleo): disponibilidade verde ≥ longo + margem (0,9975), amarelo ≥ longo, senão vermelho; tempo ≤ 1,0 verde, ≤ 1,2 amarelo, acima vermelho. `tempo de resposta` é fração do SLA (1,0 = 100%). Médias por família: disponibilidade ponderada por chamadas válidas, tempo por volume; sem peso em nenhuma linha, média simples. Mês sem histórico é nulo, **nunca zero**. Família e domínio pela rota (parâmetro casa com qualquer valor), depois pela API; fora do mapa, `sem_dominio`.

### 3.8 [BSC] Produtos (sem contrato)

**Itens:** 2.6.2 I (Dados de Clientes), II (Pagamentos), III (Vínculo): taxa de conversão semanal.

#### A exportação normal não serve
Ela só tem o primeiro valor do controle `Item Monitorado`, da safra fechada. A leitura usa a **safra corrente**, com uma **variante por valor do controle**:

| `variant` | Item |
|---|---|
| `2.6.2 I - Dados de Clientes` | 2.6.2 I |
| `2.6.2 II - Pagamentos` | 2.6.2 II |
| `2.6.2 III - Vínculo` | 2.6.2 III |

O item vem do código no rótulo da variante, com a mesma regra do rótulo do F6. Aba `Taxa de Conversão`; visuais pedidos: `Taxa de Conversão`, `Total de Solicitações`, `_max_dt_execucao`.

#### Achar, dentro da variante

| Visual | Exigidas | Opcionais |
|---|---|---|
| Gráfico semanal da taxa | `semana`, `tx. conversão pcm (custom)`, `tx. tolerância (max)` | `top 3 (max)`, `tx. diagnóstico (max)` |
| Combo das solicitações (peso) | `semana`, `solicitacoes_validas (sum)` | |
| Publicação | `dados publicados em:` | |

- `semana` é a **sexta-feira** que encerra a semana. Todas as taxas são frações.
- Linha sem data: não entendida. Linha com data e sem taxa: fora, sem contar como erro (a semana ainda não saiu).
- O peso casa pela data da semana; sem combo, peso nulo.
- Sem o gráfico: `a safra não tem o gráfico semanal da taxa de conversão`. Sem nenhuma semana: `o gráfico semanal da taxa de conversão veio sem nenhuma semana`.

#### Erros
- Nenhuma variante: se a safra tem erro, `a safra corrente falhou na última exportação: <erro>`; senão, `a safra corrente, com cada item do controle Item Monitorado, ainda não foi exportada: sai na próxima exportação do dashboard pelo QuickSight`.
- Variante de um item ausente: `a safra corrente não tem este item no controle Item Monitorado`; o item fica em `keep`, e os outros seguem.
- Todas falharam: `nenhum item 2.6.2 deu para ler: <primeiro erro>`.
- A última exportação da safra falhou mas há CSVs de antes: leia-os, com aviso, e ponha os três itens em `keep`.

#### Aviso de atraso
A última semana lida menor que a última sexta até (dia da exportação − 7): o painel publica a semana uns 3 dias depois da sexta; uma semana de folga evita aviso falso.

Exemplo de função de data:

```python
# exemplo: sexta mais recente até o dia, inclusive (segunda = 0, sexta = 4)
def last_friday(day): return day - timedelta(days=(day.weekday() - 4) % 7)
# .NET: ((int)day.DayOfWeek - (int)DayOfWeek.Friday + 7) % 7 dias para trás
```

### 3.9 Área de gestão de desconformidades 2.0 (sem contrato)

**Itens:** 2.2 I, 2.2 II, 2.2 III, 2.2 IV, 2.3 e 2.6.1. Responde "por que o item está NC neste mês" e traz o que ainda está em aberto.

#### Aba → item
1. Código da aba pelo prefixo: `\s*(\d+(?:\.\d+)*)(?:\.([IVX]+))?\s*(?:[-–—:·]|$)`, sem diferenciar caixa. `"2.2.I - Publicação…"`→`2.2.I`; `"2.2.iv: Retirada"`→`2.2.IV`; `"2.3 - Atendimento"`→`2.3`.
2. Uma aba romana tem duas grafias possíveis: `2.2.I` → `2.2 I` ou `2.2.1`. Vale a que o cadastro de itens (do veredito) conhece; sem nenhuma, a romana. Assim `2.6.I` vira 2.6.1.
3. Ao gravar, apague a linha da **outra** grafia do item (ela pode ter sido gravada antes de o veredito conhecer o item).
4. Aba 2.5: não lida (o dado é do IQD), só observação. Aba nova com prefixo de código: aviso `A aba "<nome>" do painel não é lida pelo Sentinela`. Aba sem prefixo: ignorada.

#### Visuais, sempre dentro da aba
A busca por colunas é por aba porque o 2.2 I e o 2.2 IV têm visuais com as mesmas colunas.

**2.2.I, publicação das versões iniciais**

| Visual | Exigidas |
|---|---|
| Situação do mês | `noncompliance_date`, `conta_conformidade_conglomerado (custom)` |
| Por organização | `mês análise`, `organização`, `diretório`, `ambiente produtivo`, `marco` |
| Marco | `mês analise` (sem acento), `marco`, `agrupamento`, `status conglomerado` |
| Tabela diária | `marca`, `endpoint`, `versão`, `data de desconformidade`, `status diretório`, `status ambiente produtivo` (e `publicação prevista`, opcional) |

**2.2.II, FVP**

| Visual | Exigidas |
|---|---|
| Situação do mês | `dt_reference_month`, `custom_conformidade_conglomerado (custom)` |
| Chamados do mês | `mês analise`, `qtd tickets`, `qtde fora`, `% fora` (fração 0–1 ou vazio) |

**2.2.III, modalidades**

| Visual | Exigidas |
|---|---|
| Situação do mês | `mes_analise`, `custom_conformidade_conglomerado (custom)` |
| Verificações | `mês análise`, `marca`, `papel`, `resultado da verificação`, `status` |

**2.2.IV, retirada das versões antigas**

| Visual | Exigidas | Exclusão |
|---|---|---|
| Situação do mês | como o 2.2.I | |
| Por marca | `mês análise`, `marca`, `diretório`, `ambiente produtivo` | `endpoint` |
| Tabela diária | `marca`, `endpoint`, `versão`, `data da desconformidade` (**da**, não "de"), `status diretório`, `status ambiente produtivo` (e `retirada prevista`) | |

**2.3, atendimento**

| Visual | Exigidas | Preferidas |
|---|---|---|
| Situação do mês | `dt_reference_month`, `novo_desconformidade conglomerado (superior sla) (custom)` | colunas de conglomerado |
| Chamados | `mês de análise`, `qtd tickets`, `% mês`, `total acima do dobro` (`% mês` = fração **dentro** do SLA, obrigatória) | colunas de conglomerado |

**2.6.I, jornada do cliente**

| Visual | Exigidas | Exclusão |
|---|---|---|
| Situação por ciclo | `ciclo`, `dt_analisys_month`, `desconformidade conglomerado (custom)` | `marca` |
| Jornadas | `ciclo`, `marca`, `papel`, `segmento`, `dt_analisys_month`, `desconformidade`, `qtd tickets (fora)` | `título`, `analista` |

Visual ausente: erro da **aba** (`a aba não tem o visual do marco`, `… da tabela diária`, `… da situação do mês` etc.). As tabelas de chamados das abas **nunca** são lidas: os chamados vêm do Service Desk, e a do 2.6.1 tem título e analista (pessoa).

#### Conglomerado
- Coluna, a primeira destas que existir: `conglomerado`, `nm_conglomerate`, `congloemrado`. Sem coluna, o visual já vem filtrado.
- Várias grafias configuradas, comparadas com `fold_keep_accents`.
- Com linhas e nenhuma do Dream Bank: `nenhum dos conglomerados configurados aparece no visual "<nome>"`.

#### Situação e motivos
- **Situação do mês:** mais de uma linha (grafias ou ciclos): **qualquer NC → NC**.
- **Motivo** = `{dimension, status (C, NC ou nulo), text}`. Uma lista por item e mês. Exemplos (fictícios) que servem de teste:
  - por organização, uma linha por dimensão (Diretório, Ambiente produtivo, Marco): `Diretório: não conforme em 1 de 2 organizações (MARCA B)`; com uma só: `Diretório: não conforme`; conforme: `Diretório: conforme nas 2 organizações`;
  - marco: `Marco 1: 2 agrupamentos de APIs, todos conformes`;
  - FVP: `10 chamados de FVP no mês, 3 fora do prazo (30%)`, NC se fora > 0;
  - modalidade: `2 verificações de modalidade, 1 não conforme`, e um motivo por verificação NC sem repetição, até 10;
  - 2.3: `20 chamados no mês, 75% dentro do SLA e 2 acima do dobro do prazo`, com a situação do mês (nula se a situação não veio);
  - jornada: `2 jornadas avaliadas (ciclo, marca, papel e segmento), 1 não conforme` e `Ciclo 2 · MARCA A · Receptora PF: 2 chamados fora do prazo`.
- Limites: até 10 motivos de um tipo por mês (depois, `e mais N`); até 5 nomes numa lista.
- Linha sem mês ou com situação desconhecida: não entendida.
- A aba sem nenhum mês entendido falha: `a aba veio sem nenhum mês entendido`.

#### Tabela diária (2.2.I e 2.2.IV)
Uma linha por marca, endpoint, versão e dia, com a situação no Diretório e em produção.

1. Linha sem dia, sem endpoint ou com algum dos dois status desconhecido: não entendida (marca e versão podem faltar).
2. Por mês: conjunto de versões acompanhadas e, por local, conjunto das que ficaram NC em **algum** dia. Motivo NC por local; sem nenhuma, um motivo C "Tabela diária".
3. **Último dia** = maior dia da tabela. As versões desse dia, conformes ou não, são guardadas (alimentam a prévia do 2.2 I e IV).
4. **Em aberto:** a versão que está NC no último dia. `since` = início da sequência de dias consecutivos **presentes na tabela** (não dias corridos: se a tabela pula o domingo, sexta e segunda são consecutivas).

```python
# exemplo: desde quando a versão está fora, dado o que a tabela contém
days = sorted(all_days_in_table)           # dias de qualquer versão
i = len(days) - 1
while i > 0 and days[i - 1] in days_out_of_this_version:
    i -= 1
since = days[i]
```

5. O prazo do incidente é o `publicação prevista` (ou `retirada prevista`) da primeira linha NC da versão.
6. Leia em streaming: passa de 90 mil linhas.

#### Incidentes em aberto
| Tipo | Quando | Referência | Rota | Desde | Prazo |
|---|---|---|---|---|---|
| `publicacao_diretorio`, `publicacao_producao` | 2.2.I, NC no último dia | `<tipo>:<marca>\|<endpoint>\|<versao>` | endpoint | início da sequência | previsto |
| `retirada_diretorio`, `retirada_producao` | 2.2.IV, NC no último dia | idem | endpoint | idem | previsto |
| `modalidade` | 2.2.III, verificação NC do **último mês** | `modalidade:<marca>\|<papel>\|<resultado>` | resultado | dia 1 do mês | nenhum |

Títulos: `<endpoint>: versão inicial de API fora do prazo de publicação no Diretório` (ou `em produção`; `versão antiga de API fora do prazo de retirada …`) e `Modalidade de participação: <resultado>`. Nome: `<endpoint> 2.0.0 (MARCA B): fora do prazo de publicação no Diretório`. Todo incidente leva o item. Os de 2.2.II, 2.3 e 2.6.I não existem aqui: o que está aberto ali são chamados.

Retrato por aba (`desconformidades:quicksight/<aba>`). Aba com erro não entrega retrato; aba lida sem nada em aberto entrega vazio.

Qualidade: completude = abas lidas ÷ 6; aderência = itens e meses conformes ÷ avaliados nos últimos meses (parâmetro).

#### Massa de teste
Dias 29/09 a 02/10/2026. MARCA B fora do Diretório em 01/10 e 02/10 e fora de produção em 02/10: dois incidentes, desde 01/10 e desde 02/10. MARCA A fora em 30/09 e conforme no último dia: só motivo do mês, sem incidente. Mais: conglomerado escrito de duas formas; aba 2.2.I sem o marco (erro só dela); aba 2.5 presente; aba nova `2.7 - Nova`.

### 3.10 Planos de adequação (sem contrato)

Painel `Indicadores de Monitoramento Regulatório e Governança Operacional - Participantes`, aba `Acompanhamento de Cronograma`. **Itens:** qualquer um com plano.

#### Achar
A busca é em **todos** os visuais do dashboard, não só na aba (o nome da aba entra no texto do erro). Colunas comparadas com `fold_no_accents`; a instituição, com `fold_keep_accents`. **Exigidas:** `nr. ticket`, `item monitorado`, `status da acao`, `data final`. **Exclusão:** a tabela que tenha **exatamente** a coluna `data de atualizacao` (é a "TABELA DE DELETADO", com as mesmas colunas mais essa). Desempate: mais colunas do mapa, depois menos colunas no total, depois ordem de tela. Sem tabela: `a aba "Acompanhamento de Cronograma" não tem a tabela de ações (nr. ticket, item monitorado, status da ação e data final)`.

| Campo sugerido | Coluna (normalizada) | Observação |
|---|---|---|
| `ticket` | `nr. ticket` | Tira `.0` final, pontos e espaços: `900.001`, `900001.0`→`900001`; não dígito → não entendida |
| `ticket_status` | `status` | |
| `sla` | `sla estimado` | texto |
| `requested_on` | `data de solicitacao` | data |
| `sla_due` | `prazo de sla` | data |
| `closed_on` | `data de encerramento` | data |
| `item_text`, `item` | `item monitorado` | Código: `\s*(\d+(?:\.\d+)*)\.?\s*(?:([IVX]+)\.?(?=\s\|$))?`; `2.2. II. Versões…`→`2.2 II`; `2.6.1 Jornada`→`2.6.1`; `Planilha Autorreportada`→ sem código |
| `delivery_status` | `status da entrega` | |
| `starts_on`, `due_on` | `data inicio`, `data final` | data |
| `institution` | `instituicao` | filtro |
| `repeated_occurrence` | `ocorrencia reiterada` | preenchido = reiterado |
| `plan_status` | `status do plano de adequacao` | |
| `base_ticket` | `pa base (ticket vinculados)` | mesma regra do ticket |
| `action_status` | `status da acao` | manda na situação |
| `category` | `categoria de 3o nivel` | normalização troca `3º` por `3o` |
| `deleted` | `item deletado` | preenchido = fora |

**Nunca lidos:** especialista, título e descrição da ação, equipe. Só as colunas do mapa saem da linha.

#### Linha a linha
1. `deleted` preenchido → fora (contada). 2. `institution` preenchida e diferente das configuradas → fora (contada); vazia passa. 3. Sem ticket ou sem item → não entendida. 4. Todas não entendidas → erro `nenhuma linha da tabela de ações foi entendida`. Tabela **vazia não é erro** (não há plano).
5. Cada linha é uma entrega. O painel repete as ações do chamado em cada item do plano; não deduplique.

#### Situação da entrega
`main = action_status ou, se vazio, delivery_status` (normalizados). Primeira regra que casar:

| Regra | Situação |
|---|---|
| `main` começa com `conclu` | `concluida` |
| `main` contém `cancel` | `cancelada` |
| `atrasad` em `action_status` **ou** em `delivery_status`, ou `due_on` < hoje | `atrasada` (`with_statement` se `action_status` contém `declara`) |
| senão | `pendente` (prazo igual a hoje é pendente) |

`Hoje` no v1 é a data UTC da coleta (seção 8, item 11).

#### Plano
Um por chamado. **Em andamento:** sem data de encerramento **e** status que não casa `encerrad|cancelad|fechad|resolvid|finalizad` (sem acento). **Reiterado:** `repeated_occurrence` preenchido ou `atrasad` na categoria.

#### Degrau do item
| Degrau | Quando (a primeira que valer) |
|---|---|
| `reiteracao` | algum plano em andamento é reiterado |
| `plano` | há plano em andamento |
| `relatorio` | o último veredito oficial do item é NC |
| `nenhum` | senão |

#### Incidentes e riscos
- **Incidente `entrega_atrasada`** por chamado e item. Escopo do retrato: `planos_adequacao:chamado/<n>`; referência `plano:<chamado>|<rota>`. Chamado que sai do painel ou encerra recebe retrato vazio. Item sem código usa o texto como rota, sem risco e com `item` nulo. Prazo e data de ocorrência = a data final atrasada **mais antiga**; o prazo vira fim do dia em Brasília (23:59:59 = `2026-09-01T02:59:59Z` para 31/08/2026). Nome do incidente: `Chamado 900001 · 2.3: 2 entregas atrasadas`; título do problema: `2.3: entrega do plano de adequação atrasada`. A descrição traz as contas (`2 de 3 entregas atrasadas (1 com declaração)`), a data da mais antiga, a categoria e a solicitação. Todo chamado em andamento entrega retrato, mesmo sem atraso.
- **Sinal `plano`** por item com código: gravidade `nc` se há entrega atrasada ou reiteração, senão `atencao`. Títulos, o primeiro que valer: `Ocorrência reiterada no plano de adequação`, `Plano de adequação com entrega atrasada`, `Plano de adequação em andamento`. Marco = mês da solicitação mais recente (um plano novo encerra o aceite do risco). Referências: os `plano:<chamado>|<item>` com atraso. A descrição tem uma linha por chamado.
- Leitura com erro: nada muda (planos, incidentes e riscos).
- Aderência: entregas sem atraso ÷ total, só dos planos em andamento.

#### Massa de teste
900001 (2.3 com 2 atrasadas e `Planilha Autorreportada`), 900002 reiterado e em dia, 900003 encerrado com declaração, 900004 (2.2 II atrasada com declaração), mais uma linha deletada, uma de outra instituição e uma sem chamado. Esperado: 15 linhas, 1 deletada, 1 de outra instituição, 1 não entendida, 12 entregas.

---

## 4. A prévia do mês

### 4.1 Como as peças se ligam

| Peça | Responde | Manda quando |
|---|---|---|
| Veredito oficial (F6) | O que foi decidido para o mês | Sempre que existe para (item, mês) |
| Painel de desconformidades | Por quê, por item e mês | Explica o veredito; antecipa o 2.2 I, III e IV nos meses que já publicou |
| Prévia | O que provavelmente será decidido | Só nos meses **depois** do último veredito |
| Situação atual (F6) | O que está NC hoje | Conferência; nunca vira prévia |
| Plano de adequação | O que já se cobra por causa do passado | Independe do mês; define o degrau |

A prévia **nunca** altera o veredito nem abre incidente. Ela gera um sinal de risco por item. Nos meses que já têm veredito, calcule a regra também (para chamados, 2.1 fechada e 2.6.2 completo) só para **conferir a regra** (5.4).

### 4.2 Meses da prévia

```python
# exemplo
def preview_months(current, last_official):      # "aaaa-mm"
    previous = month_minus(current, 1)
    return [previous, current] if last_official is not None and last_official < previous else [current]
```
Casos: (`2026-11`, `2026-10`)→[11]; (`2026-12`, `2026-10`)→[11, 12]; (`2026-12`, `2026-08`)→[11, 12] (no máximo o anterior e o atual); (`2026-01`, nulo)→[01]. O mês atual é o UTC da coleta no v1; a leitura do F6 é diferente (seção 8, item 5).

### 4.3 Chamados: 2.3, 2.2 II e 2.6.1

Dado: Monitoramento Preventivo (3.6).

**Recorte de cada item** (texto com `fold_keep_accents`):

| Item | Recorte | Regra |
|---|---|---|
| 2.3 | todos os chamados | com meta |
| 2.2 II | `categoria = "conformidade"` e `subcategoria` em {`ferramenta de validação em produção`, `correções necessárias em apis`} | sem meta |
| 2.6.1 | `subcategoria = "jornada ux"` | sem meta |

**Em que meses o chamado conta:** no mês do prazo e em cada mês seguinte em que continuou aberto.

```python
# exemplo
def counts_in(ticket, month):
    due = ticket.due_date[:7]
    if due == month: return True
    return due < month and (ticket.closed_on is None or ticket.closed_on[:7] >= month)
```
Um chamado com prazo em setembro encerrado em 05/10 conta em setembro **e** outubro. Um com prazo em 20/10 encerrado em 25/10 conta só em outubro. O prazo mais adiante no mesmo mês (28/11, com o dado até 17/11) já conta; o de um mês posterior, não.

**Até onde vai o dado:** `exported` = dia da exportação (ou da coleta, se o QS não trouxer).
- `exported` < dia 1 do mês → `sem`: `A tabela de chamados foi exportada em dd/mm/aaaa, antes do mês`.
- `em_curso` = `exported` ≤ último dia do mês; `until` = o menor entre `exported` e o último dia.
- Só no mês em curso os **abertos** entram nas contas de atenção.

**Números:** `total`, `fora`, `dobro` no recorte; `dentro = total − fora`; `abertos` = sem encerramento (só em curso); `vencendo` = abertos **não fora** com `business_days_left` não nulo e ≤ 3 (inclui negativo).

| Regra | `NC` | `atencao` | `C` | `sem` |
|---|---|---|---|---|
| Sem meta (2.2 II, 2.6.1) | `fora > 0` | `vencendo > 0` | senão | total = 0 |
| Com meta (2.3, meta 0,8) | `dentro/total < 0,8` **ou** `dobro > 0` | em curso e (`vencendo > 0` e `(dentro − vencendo)/total < 0,8`, **ou** há aberto fora, não dobro, com `business_days_left_to_double` ≤ 3) | senão | total = 0 |

`dias_atencao` = 3 dias úteis, `meta_chamados` = 0,8: parâmetros. `sem` com texto `Nenhum chamado no mês até agora` (em curso) ou `Nenhum chamado de Jornada UX no mês`.

**Casos (todos fictícios):**

| Entrada | Saída |
|---|---|
| set: 3 chamados, 1 dentro, 1 sem recorte fora e em dobro (encerrado 30/09), 1 FVP fora sem dobro (encerrado 05/10) | 2.3 NC; 2.2 II NC; 2.6.1 sem chamados |
| out: 10 chamados: 8 dentro, o FVP de set e um UX fora (encerrado 25/10), nenhum em dobro | 2.3 **C** (80%, na meta); 2.2 II NC (o mesmo FVP reprova dois meses); 2.6.1 NC |
| nov até 17/11: 11 chamados, 10 dentro, 3 abertos vencendo, 1 FVP longe | 2.3 `atencao` (90,91% dentro; 7/11 se vencerem); 2.6.1 `atencao`; 2.2 II C |
| 8 dentro + 2 fora, sem dobro | 80% → C |
| 7 de 10 dentro | NC |
| 80% com 1 em dobro | NC |
| 9 de 10 dentro, 2 vencendo | `atencao` (7/10 se vencerem) |
| 8 dentro + 1 vencendo (9 no total) | C (8/9) |
| 1 aberto fora, `business_days_left_to_double` = 2 | `atencao` |

### 4.4 2.1 I, II e III: resiliência

Dado: 3.7. Safra fechada e, se de mês posterior, a corrente. `em_curso` = a safra não chega ao último dia do mês.

| Item | `NC` | `atencao` (só em curso) | `C` |
|---|---|---|---|
| 2.1 I | alguma API não conforme | alguma API com `dias fora do sla - 100%` > 0 | senão (inclui 100% num mês fechado) |
| 2.1 II | alguma API não conforme | alguma API com disponibilidade do mês < longo + 0,0025 (0,995 → 0,9975) | senão |
| 2.1 III | alguma instituição com `status` NC | soma dos `dias fora do sla - 0,5%` > 0 | senão |

`sem` quando a tabela é vazia (`Nenhuma API com chamadas no mês`, `Nenhuma instituição com chamadas no mês`) ou falta. Margem `margem_disponibilidade` = 0,0025 é parâmetro. O 2.1 I não usa a média do tempo: usa dias. Textos dizem `em algum dia`: um dia acima de 120% basta para o painel marcar NC, e o painel já soma isso na coluna.

**Os cinco motivos de um mês que nenhuma safra cobre** (primeiro que valer):
1. `A safra corrente do painel "<nome>" não deu para ler: <erro>`
2. `A safra corrente do painel "<nome>" falhou na última exportação: <erro>`
3. `A safra corrente do painel "<nome>" ainda não foi exportada: sai na próxima exportação do dashboard pelo QuickSight`
4. `A safra corrente exportada do painel "<nome>" é de 10/2026; a de 11/2026 sai numa próxima exportação do dashboard`
5. `O painel "<nome>" ainda não publicou a prévia de 11/2026`

Painel inteiro não lido: `O painel "<nome>" não foi lido: <erro>` para os três itens. Base para exibir: `painel "<nome>", prévia publicada em 18/11` ou `painel "<nome>", safra fechada publicada em 05/11`.

### 4.5 2.4: PCM

Dados: reportes diários do mês (3.1).
- Um dia e rota com percentual abaixo da meta (95 no `d1`, 99 no `d7`), em qualquer prazo → **NC**. Não há tolerância.
- Reporte existe e nenhum abaixo → **C**, até o maior dia. **Nunca** `atencao`.
- Nenhum reporte no mês → `sem` (`A PCM ainda não tem reporte do mês`).
- Ausência de reporte num dia não é falha. Reporte sem percentual não conta como falha.

### 4.6 2.6.2 I, II e III: taxa de conversão

Dado: 3.8, um item por vez. Frações.

1. Semanas do mês = as que têm a sexta no mês. Sem nenhuma: `sem`, com `O painel "<nome>" ainda não tem semana de 12/2026: as semanas do item vão até a de 13/11/2026`. (`Nenhuma semana do mês no painel` é o texto da regra isolada.)
2. **Taxa do mês:** média ponderada pelas solicitações válidas **só se todas** as semanas têm peso diferente de nulo e de zero; senão, média simples, e o texto diz "média simples, sem as solicitações válidas".
3. **Tolerância:** último valor não nulo do mês. Sem ele: `0,8 × top3 − 0,03` (último top3 não nulo). Sem os dois: `sem` (`O painel não trouxe a taxa de tolerância do mês`).
4. **Diagnóstico:** do painel; sem coluna: `0,6 × (tolerância + 0,03)`, equivalente a 0,48 × top3.
5. `taxa < tolerância` → **NC**. Abaixo do diagnóstico, o texto cita a avaliação do item 3.2.3.
6. Em curso = menos semanas que sextas no mês.
7. Em curso e (`taxa − tolerância < 0,02` **ou** alguma semana abaixo da tolerância) → `atencao`. Senão **C**. Num mês completo, uma semana abaixo não muda nada.

| Entrada (top3 0,8 → tolerância 0,61, diagnóstico 0,384) | Saída |
|---|---|
| nov: 0,56 (peso 100) e 0,65 (peso 300), 2 de 4 sextas | 62,75% → `atencao` (a 1,75 p.p.) |
| as mesmas, sem peso | 60,5% → **NC** |
| set completo: 0,70, 0,55, 0,70, 0,70 | 66,25% → **C** (4 sextas, uma semana abaixo) |
| nov: 0,30 e 0,35 | 32,5% → NC, abaixo do diagnóstico |
| 0,62 com margem 0,02 | `atencao`; com 0,005, C |

Sextas: 2026-09 tem 4, 2026-10 tem 5, 2026-11 tem 4, 2027-02 tem 4. As frações 0,8, 0,03 e 0,6 vêm do Manual v2.0 (IN BCB 575); a margem de 0,02 é parâmetro do núcleo. As regras da v3.0 (IN BCB 706, de 29/01/2026) não foram confirmadas no v1.

### 4.7 2.2 I, III e IV: o diretório

Dados: diretório (última coleta **com sucesso** do F9, marcas do Dream Bank listadas, com papéis, famílias e endpoints→versões), versões do último dia da tabela diária (3.9) e certificações (F7).

**Preparar o diretório:**
- `dia` = o dia da coleta.
- Caminho do endpoint: o que vem depois de `/open-banking/`, com `/` na frente e sem `/` no fim. Sem esse trecho: o caminho da URL sem o host. Nulo → texto vazio. Algumas marcas têm um prefixo antes de `/open-banking/`.
- Marca por `fold_keep_accents`; papéis unidos sem repetição.

**Escolha da fonte por (item, mês), nesta ordem:**
1. O painel de desconformidades já publicou a situação do mês → vale ela, com `Painel de desconformidades de 11/2026: <motivos NC>` (ou `conforme em <dimensões>`), até o último dia do mês.
2. Sem diretório coletado → `sem`, `O diretório de participantes ainda não foi coletado`, e o item entra em `keep`.
3. Coleta do diretório anterior ao dia 1 → `sem`, `O diretório foi coletado em dd/mm/aaaa, antes do mês`.
4. 2.2 I ou IV sem a tabela diária → `sem`, `A fonte de desconformidades ainda não leu a tabela diária do item`, em `keep`.
5. Regra do item, com `until` = o menor entre o dia do diretório e o último dia do mês.

**2.2 I, publicação.** Para cada versão do último dia do painel:
- A versão exata, ou uma versão **numericamente maior** no mesmo endpoint, está no diretório → OK (conta "numa versão mais nova").
- Senão, fora → **NC**.
- Versão numérica = números antes do primeiro `-`: `2.1.0-beta.1` → (2,1,0). Tuplas comparadas número a número: 10.0.0 > 9.1.0, e `[2,1] < [2,1,0]` (prefixo menor). No .NET compare listas elemento a elemento; `string` não serve.
- Certificação com marco do mês **até hoje** com situação no marco `nao_conforme` → **NC**.
- Atenções: versão NC no Diretório no último dia do painel que já está nele ("os dias até a correção contam no mês"); NC em produção; certificação não conforme **hoje** com marco depois de hoje e no mês.
- NC se há fora ou reprovada; senão `atencao` se há atenção; senão C.

**2.2 III, modalidades.** Por marca com papel conhecido, as APIs obrigatórias por papel. Cada grupo pede **uma** família:

| Papel | Grupos |
|---|---|
| `DADOS` | `consents` · `resources` · (`customers-business` ou `customers-personal`) |
| `CONTA` | `payments-consents` · `payments-pix` · `payments-pix-recurring-payments` · `payments-recurring-consents` · `enrollments` |

Falta → **NC**. Nenhuma marca com papel da lista → `sem`. Último mês do painel NC (qualquer mês) → `atencao`. Flags e `ParentOrganisationReference` o núcleo não confere: o motivo diz que ficam para o painel.

**2.2 IV, retirada.** Versão **exata** do último dia que ainda está no diretório → **NC**. Atenções: versão que o painel viu NC no Diretório e já saiu; NC em produção.

Motivos listam até 3 exemplos (`e mais 2`) e terminam pelo limite da regra: "A produção e as versões com prazo em mm/aaaa ficam para o painel do mês".

### 4.8 2.5: IQD

1. **Publicado do mês** = `official` do conglomerado; sem ele, o IQD da **única** instituição do `iqd` no mês (duas ou mais: não decide). O oficial vence. C ou NC pelo enquadramento, não recalcule contra 95%.
2. Sem IQD do mês → `sem`: `O IQD de 11/2026 sai depois que o mês fecha. <conta dos tickets>; o último IQD publicado, de 10/2026, foi <x>%.`, e os até 3 meses conformes que tiveram tickets, para mostrar que **tickets não antecipam o veredito**.
3. **Tickets do MQD:** união por número de três fontes: aba do painel, histórico presente e Service Desk visível, nas categorias do MQD. O estado (aberto ou não) e o tipo vêm da **última** fonte (Service Desk vence); a data de abertura, da **primeira** (painel). Sem data: fora. Categoria que começa com `notifica` = notificação; senão, incidente.
4. Textos por caso: `N tickets do MQD abertos no mês (X incidentes e Y notificações)`, `Nenhum ticket do MQD aberto no mês`, `N tickets de antes do mês seguem em aberto`. Sem a aba de tickets lida, o texto avisa.

Não há `atencao` no 2.5 pela prévia.

### 4.9 Item sem regra
Item do cadastro fora da lista: `sem`, `Ainda não há regra de prévia para este item`. Não invente regra; o texto é o comportamento.

### 4.10 Ordem dentro da coleta
A prévia depende do que outras fontes gravaram. No v1, a fonte do veredito roda **antes** de desconformidades, planos e certificações; por isso, usa o gravado na coleta anterior dessas três. No novo, faça a prévia depois de todas ou registre a defasagem (seção 8, item 13).

### 4.11 O que se grava
Por (item, mês): situação, motivo em texto, base, `until`, contagens (chamados, fora, dobro, vencendo) e a hora. A cada coleta: apaga e refaz. Se o painel falhou, os itens dele ficam `sem` com o erro no motivo, e **não** apagam os riscos (4.12).

### 4.12 Sinais de risco

| Sinal | Quando | Gravidade | Título | Marco |
|---|---|---|---|---|
| `veredito` | item NC no último mês oficial | `nc` | `Não conforme no veredito de mm/aaaa` | o mês |
| `previa` | item com `NC` ou `atencao` em mês posterior ao último oficial | pior componente | `Pode fechar não conforme em mm/aaaa`, `Em atenção em mm/aaaa`, `IQD abaixo da meta em mm/aaaa` | o mês do pior componente |

- Um sinal `previa` **por item**, juntando os meses. Pior gravidade primeiro; empate: mês mais antigo; novo empate: a prévia antes do IQD. A descrição tem uma linha por mês (`11/2026: <motivo>`).
- `iqd_mensal` não conforme em mês > último oficial entra no 2.5 como componente, **exceto** quando a prévia do mês já veio do IQD (fica só a referência `iqd:<mes>`).
- Referências do incidente, sem repetição: `chamado:<id>` (abertos, visíveis, do recorte, com prazo vencido ou a vencer em até 3 dias úteis: segunda a sexta, **sem feriados**; sexta→segunda = 1, sexta→sábado = 0, +7 dias = 5), `pcm:<d1|d7>/<dia>` (dias do mês abaixo da meta) e `iqd:<mes>`.
- **Veredito não lido nesta coleta:** os sinais não são devolvidos (nulo, diferente de lista vazia), e os riscos ficam como estão.
- **Itens em `keep`** (Preventivo, safras, conversão, diretório ou tabela diária sem ler): os riscos de prévia abertos deles são devolvidos iguais. Um erro passageiro não resolve risco.
- `veredito` e `previa` não trazem incidente.

---

## 5. Conferências cruzadas

Regra: **comparar só o que os dois lados cobrem**, e classificar o resultado em **aviso** (pede ação), **observação** (explica) ou **sem comparação**.

### 5.1 PCM × chamado da PCM
Compara o que o chamado alega (dia e rota) com o painel, **só se o dia e a rota estão cobertos**. Tolerância 0,5 p.p. (mais 1e-9 de folga de ponto flutuante). Dia coberto sem a rota: divergência ("sem a linha no painel"); dia fora: sem comparação. A leitura dos CSVs de chamado é decisão em aberto (item 9).

### 5.2 IQD oficial × IQD
`official` × `iqd` só quando o mês tem **uma** instituição do conglomerado; tolerância 0,01. Mais de uma: sem comparação.

### 5.3 Tickets do MQD × Service Desk
| Painel | Service Desk | Resultado |
|---|---|---|
| aberto | encerrado | observação: atraso do painel |
| encerrado | aberto | **aviso** |
| ausente, no período coberto | aberto | **aviso** |
| ausente, fora do período | aberto | observação |

### 5.4 Prévia × veredito dos meses fechados
Compara a regra com o oficial. **`atencao` conta como conforme**; `sem` não compara; meses sem todas as semanas (2.6.2) não conferem. Divergência: aviso `1 mês fechado diverge da regra da prévia: a prévia desses itens pode errar` e até 3 exemplos: `Item 2.6.1 em 10/2026: não conforme pela regra da prévia e conforme no veredito`. Se a regra divergir sempre para o mesmo lado, o painel ou o Manual mudou: pare e pergunte.

### 5.5 Situação atual × último veredito
Itens cuja situação atual difere da do último veredito **do próprio item**: aviso (`N itens têm a situação atual diferente do último mês do veredito`) com até 3 exemplos. Item sem veredito não compara. Nunca corrija um lado pelo outro.

### 5.6 2.5 × IQD e 2.4 × PCM
- 2.5: veredito do mês contra o enquadramento. Só compara mês com um IQD decidido.
- 2.4: mês com falha = NC; mês **completo** e sem falha = C; parcial sem falha = sem comparação.

### 5.7 Desconformidades × veredito
Situação do painel por (item, mês) contra o oficial. Divergência: `N meses do painel divergem do veredito oficial (item e mês)` com até 3 exemplos.

### 5.8 Planos × Service Desk
- Plano em andamento sem chamado no Service Desk: **aviso**.
- Chamado aberto da categoria `Monitoração e Gestão de Consequência` fora do cronograma: observação, agrupada por categoria de terceiro nível.

### 5.9 Histórico × API do Service Desk
Só confere se a última coleta da API é **posterior** à base do painel. Chamado mudado na API a partir da base não conta. A base do painel é a maior data que ele traz.

### 5.10 Ingestão e atraso
Dashboard com ingestão desligada e conversão com semana atrasada: avisos, sem mudar resultado.

---

## 6. Ordem de implementação e testes

### 6.1 Marcos

| Marco | O que | Critério de aceite |
|---|---|---|
| M1 | Biblioteca de leitura (passos 1–7, 10, 12) | Testes de normalização e `find_visual` abaixo passam nas duas linguagens, com os mesmos valores |
| M2 | F6 e F4 | Cenários V1–V10 e P1–P6 |
| M3 | F5, F7 e F1 histórico | Q1–Q10 e os de F7; F1 18–22 |
| M4 | Núcleo: retratos, incidentes e aderência (3.1 a 3.5) | Erro não fecha incidente; leitura boa e vazia fecha |
| M5 | Monitoramento Preventivo (só após contrato) | Casos da 4.3 |
| M6 | Resiliência, safras e histórico mensal (só após contrato) | Casos 6.4 |
| M7 | Produtos, 2.6.2 (só após contrato) | Casos da 4.6 |
| M8 | Desconformidades (só após contrato) | Massa da 3.9 |
| M9 | Planos (só após contrato) | Massa da 3.10 |
| M10 | Prévia e sinais | Casos 6.5; refazer duas vezes dá o mesmo resultado |
| M11 | Conferências | Cada linha da seção 5 com um positivo, um negativo e um "sem comparação" |

M5 a M9 não começam antes da decisão do item 8. M1 a M4 não dependem de nada em aberto além do envelope (item 10) e da forma de comunicação (item 2).

### 6.2 Testes de normalização

| Entrada | Esperado |
|---|---|
| número `"1.234,5"`, `"0,98"`, `"98%"`, `" "`, `"nan"`, `"1.234"` | 1234,5 · 0,98 · 98 · nulo · nulo · **1,234** (divergência 9) |
| inteiro `"2.5"`, `"3.5"`, `"abc"` | 2 · 4 · nulo |
| data `"2026-10-01 00:00:00"`, `"1/10/2026 08:00"`, `"31/02/2026"`, `"10/13/2026"` | `2026-10-01` · `2026-10-01` · nulo · nulo |
| `find_visual` com tupla, com `without` por "contém", empate por colunas, por tela | um teste por regra |
| cabeçalho com BOM, vírgula entre aspas e espaço nas pontas | colunas limpas |
| arquivo com linha curta e linha longa | sem exceção; contagem fecha (passo 5) |

### 6.3 Testes de falha
Para **cada** indicador: painel ausente, sem exportação, sem o visual, CSV em latin-1, CSV sem cabeçalho, CSV vazio, conglomerado ausente, arquivo apagado do disco. Em todos: erro registrado com texto, dados anteriores preservados, nenhum retrato novo, os outros indicadores lidos.

### 6.4 Testes de safra
1. Só a fechada; corrente ausente (motivo 3).
2. Corrente de mês posterior: dois meses na prévia, o novo em curso.
3. Corrente do mesmo mês da fechada: ignorada (motivo 4).
4. Corrente que não lê: motivo 1 e `keep`; erro na última exportação: motivo 2 e `keep`.
5. Gráfico com todos os dias do mês, medida até 18/11 e limiar cheio: `until` = 18/11.
6. Limiar `0.9500001` → 0,95; sem coluna → 0,95 e 0,995.
7. Tabela de sobrecarga ausente → só o 2.1 III `sem`.
8. Histórico: gravar prévia; gravar fechada do mesmo mês por cima; gravar prévia de novo não altera.

### 6.5 Testes da prévia e dos sinais
1. Veredito com erro: prévia gravada, sinais nulos, riscos intactos.
2. Item NC em 11/2026 e `atencao` em 12/2026: um sinal `nc`, marco 11/2026, duas linhas na descrição.
3. Monitoramento Preventivo com erro: três itens `sem`, riscos de prévia deles mantidos.
4. `iqd_mensal` NC no mês cuja prévia já vem do IQD: só a referência, sem componente duplicado.
5. Painel de desconformidades publicou novembro e o veredito não: 2.2 I, III e IV copiam o painel.
6. Diretório coletado em 30/11 para o mês 12: `sem` "antes do mês".
7. Duas coletas seguidas sem mudança: mesmos sinais, sem chamado duplicado nas referências.
8. Prazo na sexta, hoje sexta anterior: 5 dias úteis; hoje quinta: 1.

### 6.6 Testes das regras do 2.2 pelo diretório

| Entrada | Saída |
|---|---|
| exige 2.0.0; o diretório tem 2.0.0 | 2.2 I C |
| exige 2.0.0; o diretório tem 2.1.0-beta.1 no mesmo endpoint | C ("1 numa versão mais nova") |
| exige 9.1.0; o diretório tem 10.0.0 | C (comparação numérica) |
| exige 2.0.0; o diretório tem 1.9.0 | NC |
| marca do painel ausente do diretório | 2.2 I NC; 2.2 IV C para ela |
| versão NC no Diretório no último dia, hoje publicada | `atencao` |
| versão publicada, mas NC em produção no último dia | `atencao` |
| marco do mês já passado, `nao_conforme` no marco | NC |
| marco do mês depois de hoje, `nao_conforme` hoje | `atencao` |
| 2.2 IV: 0.9.0 a retirar ainda no diretório | NC |
| 2.2 IV: 0.9.0 a retirar; o diretório tem 0.9.1 | C (versão exata) |
| `DADOS` com `consents`, `resources`, `customers-personal` | 2.2 III C |
| `DADOS` sem `resources` | NC, "sem resources" |
| tudo presente, último mês do painel NC | `atencao` |
| marca só com papel fora da lista | `sem` |
| URL `https://api.dreambank.example/prefixo/open-banking/consents/v3/consents/` | caminho `/consents/v3/consents` |

### 6.7 Checklist
- [ ] Nenhum nome de outro participante, pessoa, título ou descrição de ação saiu da leitura.
- [ ] Nenhuma conversão usa a cultura da máquina.
- [ ] Cada campo percentual tem escala declarada e conferida.
- [ ] Erro não apaga dado nem entrega retrato.
- [ ] Todo resultado carrega `exported_at` ou `until`.
- [ ] Contagem de linhas fecha em todo CSV.
- [ ] Metas e margens são parâmetros únicos (PCM, 0,8, 3 dias, 0,0025, 0,02).
- [ ] Refazer a coleta dá o mesmo resultado.
- [ ] Massa só fictícia; nenhum CSV real no Git.
- [ ] Contrato do painel aprovado antes de ir para produção.

---

## 7. Diagnóstico

| Sintoma | Causa provável | Ação |
|---|---|---|
| "ainda não apareceu na lista" | Nome do painel mudou ou perdeu visibilidade | Comparar com o inventário do QS; ajustar o parâmetro |
| "ainda não foi exportado" | QS não exportou ou sem acesso | Ver `last_export_at` e o estado no QS |
| "o painel não tem o visual…" num painel que funcionava | Coluna renomeada, CSV sem cabeçalho ou visual trocado de aba | Comparar as colunas do CSV com as exigidas; procurar typo novo; se for renomeação, é mudança de contrato |
| Visual errado escolhido, números absurdos | Um novo visual com menos colunas casou | Incluir preferida ou exclusão; nunca escolher pelo título |
| Percentuais 100 vezes maiores ou menores | O painel trocou fração por ponto | Conferir a escala; não corrigir em silêncio (achar o visual pelas colunas não pega isso) |
| `1.234` virou 1,234 | Milhar com ponto e sem vírgula | Divergência 9; tratar no contrato do campo |
| "nenhum dos conglomerados configurados aparece" | Nome mudou | Acrescentar a grafia ao parâmetro |
| Muitas linhas não entendidas | Formato de data ou situação nova | Ver os valores distintos da coluna; novo valor é decisão, não adaptação silenciosa |
| Mês corrente some da prévia do 2.1 | Corrente mais velha que a fechada ou só no mesmo mês | Motivos 1–5 (4.4) |
| A safra "fechada" termina dia 30 num mês de 31 | Linha do último dia só com limiar | Conferir a regra de `medida ≠ limiar` |
| 2.6.2 NC inesperado | Peso nulo ou zero numa semana derrubou para média simples | Ver o combo das solicitações |
| 2.2 I NC com a versão publicada | Caminho do endpoint diferente, marca com grafia diferente ou versão com sufixo | Comparar caminho e versão numérica; ver prefixo antes de `/open-banking/` |
| Incidente não fecha depois de corrigido | Aba com erro (sem retrato) ou ainda no último dia da tabela | Ver o estado da aba e o maior dia |
| Incidente fechou sem correção | Erro tratado como retrato vazio | Passo 10 |
| Planos com entregas dobradas | O painel repete por item | É esperado; agregue por item |
| Plano sumiu | Encerrou, foi deletado ou outra instituição | Ver contagens de deletadas e outras |
| Prévia diferente do veredito fechado | Regra do Manual mudou ou dado atrasado | 5.4; parar e perguntar |
| Prévia usa desconformidades de ontem | Ordem das coletas | 4.10 |
| Painel com dado velho mas "exportado hoje" | Ingestão do dashboard desligada | Aviso de ingestão; ver no QS |

---

## 8. Divergências e lacunas

Registradas sem escolher lado. Quem implementa deve perguntar antes de decidir.

1. **Incidente do IQF.** F5 ("núcleo"): IQF abaixo da meta **ou** `compliant = false`. Código: só o enquadramento (`sentinela/iqd/coletor.py`, `_retratos`).
2. **Aderência do IQD.** F5: meses do `iqd` conformes. Código: famílias × meses do IQF (`_aderencia`).
3. **Dependência do `iqd`.** F5 prevê `group_not_found` só em `iqd` e exige o `iqd` lido para o `iqf`. Código: `official` tem erro próprio `o conglomerado "X" não aparece no enquadramento do conglomerado` (`_ler_oficial`), e `iqf` usa as instituições gravadas em leitura anterior (`_instituicoes`).
4. **Itens do Manual.** F6 cita "2.2 I a II" e 12 a 14 itens por mês. Código e painel de desconformidades cobrem 2.2 III e IV também (`sentinela/manual/coletor.py`, `ITENS_DIRETORIO`).
5. **Mês em aberto.** F6 diz que o núcleo usa a publicação do painel de resiliência e o calendário. Código usa o último mês oficial e o mês UTC (`meses_da_previa`).
6. **Visual legível.** QS e F4 exigem `status = exported`. Código exige só `presente = 1` e arquivo no disco (`sentinela/quicksight/leitura.py`, `visuais_exportados`), e poderia ler um CSV antigo.
7. **Certificação vencida.** F7 inclui `pending` em execução; no código uma execução nunca é pendente (`sentinela/certificacoes/coletor.py`).
8. **Acento na comparação.** F5 e F6 falam em comparação "sem acento" e a normalização descrita só junta espaço e caixa; o código do veredito usa `_normal`, que mantém acento. Os planos usam `normalizar`, sem acento. O filtro do 2.2 II depende do acento.
9. **`"1.234"` vira 1,234** e `"1,234.5"` fica errado (`numero`). F4 já aponta.
10. **Exclusão por coluna.** `achar_visual` exclui por "contém" e planos por igualdade (`achar_tabela`).
11. **"Hoje" em UTC** no v1 (prazo de entrega, mês da prévia, dias úteis) × datas de Brasília nos contratos. Perto da meia-noite, um plano pode atrasar um dia.
12. **Escala.** A prévia do 2.1 II e do 2.6.2 não confere escala; o histórico mensal divide acima de 1,5; desconformidades é estrita em 0–1; IQD vai até 1,01. Um painel que troque fração por percentual passaria em silêncio na 2.1 II (nunca `atencao`) e na conversão.
13. **Ordem da coleta.** A prévia usa o gravado na coleta anterior para desconformidades e certificações (4.10). Há limiares e a regra "linha não conforme" duplicados em `manual/coletor.py` e `manual/conformidade.py`.
14. **Texto e pessoas no histórico.** O v1 mudou de "nunca guarda" (migração 0031) para "guarda" (#54, migração 0038); F1 deixou como política, em aberto.
15. **2.4 sem atenção.** A regra do v1 nunca deixa o 2.4 em `atencao`, mesmo com o `d7` perto da meta. Não há contrato sobre isso.
16. **2.1 III.** O código lê o `status`; as colunas de 0,5% e 5% só entram no texto e na atenção. Não há conferência cruzada entre elas e o status.
17. **`cadeira`** (F6) pode trazer pessoa: em aberto no "Para validar" do F6.

**O que não foi possível confirmar:** nenhum CSV real foi visto; as regras do 2.6.2 na v3.0 do Manual; se as verificações de flags e `ParentOrganisationReference` do 2.2 III terão fonte (os dois campos existem no diretório em 01/12/2026, ver `02-public-sources.md`, seção 5); se os nomes de colunas continuam iguais em todas as safras; se `data de atualizacao` segue só na tabela de deletados.

**Lacunas a fechar no contrato de cada painel sem fonte:** identificador do chamado na saída (Preventivo), calendário de feriados, colunas opcionais ausentes em safras antigas, tamanho máximo das tabelas, tratamento de mais de uma instituição no 2.1, e quem decide a lista de APIs obrigatórias por papel (4.7), que hoje é fixa no código.

---

## 9. Origem

Código do v1, por caminho relativo à raiz dele:

| Assunto | Arquivo e função |
|---|---|
| Leitura comum | `sentinela/quicksight/leitura.py`: `dashboard_por_nome`, `visuais_exportados`, `visuais_da_safra`, `achar_visual`, `numero`, `inteiro`, `pct`, `data_iso`, `normalizar` |
| Veredito e prévia | `sentinela/manual/coletor.py`: `ler_veredito`, `ler_situacao`, `ler_chamados`, `regra_chamados`, `regra_pcm`, `meses_da_previa`, `ler_resiliencia`, `regra_tempo`, `regra_disponibilidade`, `regra_sobrecarga`, `ler_conversao`, `regra_conversao`, `regra_versoes`, `regra_retirada`, `regra_modalidades`, `previa_do_painel`, `ler_diretorio`, `regra_iqd`, `ler_tickets_mqd`, `ColetorVeredito._gravar_previa`, `_sinais` |
| Histórico de resiliência | `sentinela/manual/conformidade.py`: `ler_mes_resiliencia`, `gravar_mes_resiliencia`, `faixa_disponibilidade`, `faixa_tempo`, `LocalizadorApis` |
| Desconformidades | `sentinela/manual/desconformidades.py`: `aba_do_painel`, `item_da_aba`, `_linhas`, `_situacao_mensal`, `_por_dimensao`, `_diaria`, `ler_publicacao`, `ler_fvp`, `ler_modalidades`, `ler_retirada`, `ler_atendimento`, `ler_jornada`, `_gravar` |
| Planos | `sentinela/manual/planos_adequacao.py`: `achar_tabela`, `ler_cronograma`, `situacao_da_entrega`, `em_andamento`, `reiterado`, `consequencia_do_item` |
| PCM, IQD, certificações, histórico | `sentinela/pcm/coletor.py`, `sentinela/iqd/coletor.py`, `sentinela/certificacoes/coletor.py`, `sentinela/service_desk/historico.py` |
| Testes | `test_veredito`, `test_desconformidades`, `test_planos_adequacao`, `test_conformidade` |
| Inventário e banco | `docs/inventario-quicksight.md`; migrações 0028 a 0038 |

Contratos que este guia usa: `contracts/QS-obter-quicksight.md`, `F1`, `F4`, `F5`, `F6`, `F7`, `F9`.
