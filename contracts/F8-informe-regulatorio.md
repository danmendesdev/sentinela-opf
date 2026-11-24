# F8: Informe regulatório

Situação: ativa

## Resumo

Os informes são os comunicados que o Open Finance Brasil envia aos participantes: nova versão de API, prazo, janela de testes, certificação, evento. O portal os lista num índice, a página **"Repositório de Informes"** do Confluence público (página `17367115`), e cada linha do índice leva ao texto do informe (e-mail arquivado no Mailchimp ou, nos informes antigos, um PDF).

O núcleo usa o dado para saber **quando cada versão de API passa a ser obrigatória** (marcos). O cruzamento "versão em produção × marco vencido" (item 2.2 I do Manual) vive no núcleo; esta fonte entrega só o informe e os marcos extraídos do texto.

A fonte tem duas operações:

1. `list_reports`: lê o índice e devolve uma linha por informe, sem baixar o texto.
2. `fetch_report`: baixa o texto de um informe (HTML ou PDF, com OCR quando o PDF não tem texto), limpa e extrai os marcos.

Quem decide **quais informes baixar e quando** é o núcleo, que guarda o estado (tentativas, erro, texto já lido). A regra da fila está em "Semântica".

## Forma da fonte

### Acesso ao portal (comum às fontes F8 e F10)

O portal é um Confluence Cloud com **leitura anônima** pela API REST. Não há login, token nem navegador.

- Base: `https://openfinancebrasil.atlassian.net/wiki`.
- Páginas: `GET {base}/rest/api/content/{page_id}?expand=body.storage,version`. A resposta traz `id`, `title`, `version.number` (inteiro, sobe a cada edição), `version.when` (datetime ISO 8601 em UTC, ex.: `2026-11-01T10:00:00.000Z`) e `body.storage.value` (HTML no "storage format" do Confluence, com tags `ac:*` e `ri:*`).
- Filhos: `GET {base}/rest/api/content/{page_id}/child/page?expand=version&limit=100`.
- Anexos: `GET {base}/rest/api/content/{page_id}/child/attachment?limit=100`; cada anexo tem `title` e `_links.download` (caminho relativo a `/wiki`, que começa por `/download/`).
- Busca: `GET {base}/rest/api/content/search?cql=<CQL>&limit=200&expand=ancestors,version`.
- **Paginação:** a resposta tem `results` e, havendo mais, `_links.next` (caminho relativo que começa por `/rest/`). A implementação segue `_links.next` até acabar. Os parâmetros só vão na primeira requisição; o `next` já os carrega. O máximo de `limit` do portal é 200.
- **Requisição:** User-Agent genérico (`sentinela-opf/0.1 (monitoramento de aderencia)`, sem dado de usuário), timeout de 60 s, segue redirecionamentos, pausa mínima de 0,3 s entre requisições.
- **Repetição:** até 3 tentativas para status 429, 500, 502, 503, 504 e falha de transporte, com espera de 2 s × número da tentativa entre elas. Qualquer outro status 4xx falha na hora, sem repetir. A falha vira o erro `Falha ao acessar <url>: HTTP <status>` (ou o nome da exceção de transporte).

### Busca por título é instável (`title~`)

A busca textual do portal (`cql=title ~ "..."`) é **instável**: a mesma consulta alterna entre alguns resultados e nenhum. **Nenhuma implementação pode depender dela.** As alternativas estáveis são `ancestor=<id>`, a leitura da página por id e a listagem de filhos (`child/page`). O F8 só lê a página por id.

### Listagem incremental por `lastmodified` (mecanismo do portal)

O filtro `lastmodified >= "aaaa-mm-dd"` da busca CQL é estável e bate com o `version.when` das páginas (conferido em 17/11/2026). O portal o compara em data, no fuso do servidor. O mecanismo, usado pelo F10, é:

1. **Listagem completa** (`ancestor=<raiz> and type=page`, ~2 mil páginas, ~25 s): no primeiro sync, quando o cursor não diz quando foi a última listagem completa e a cada 24 h. É a única que revela página apagada ou movida.
2. **Listagem incremental** nos demais syncs: `ancestor=<raiz> and type=page and lastmodified >= "<d>"`, onde `<d>` é a data (UTC) do maior `version.when` já conhecido menos **2 dias** (margem para o fuso e para a demora da indexação do portal).

**No F8 o filtro não é usado.** O índice de informes é uma única página, lida inteira a cada coleta (uma requisição), e a mudança é detectada pelo `version.number` dela (o cursor) e pela comparação das linhas. Ver "Para validar", item 1.

### Estrutura do índice de informes

O `body.storage.value` da página `17367115` contém uma tabela HTML, uma linha por informe:

| Coluna | Conteúdo |
|---|---|
| Link | `<a href="https://...">` ou `ri:value="https://..."`; o primeiro link com `http` vale |
| Descrição | `<ul><li>` com um assunto por item; sem lista, o texto da célula é o único assunto |
| Data de Envio | `<time datetime="aaaa-mm-dd" />` ou texto `dd/mm/aaaa` |

A linha de cabeçalho é a que tem célula com texto `link` (sem diferenciar maiúsculas) e célula que começa com `descri`; ela também define a ordem das colunas (padrão: link, descrição, data = colunas 0, 1, 2; a coluna de data é a que começa com `data`). Linhas com menos de 3 células são ignoradas.

Os links levam a:

- `mailchi.mp/...`, `eepurl.com/...` (redireciona para `<servidor>.campaign-archive.com/?u=..&id=..`): e-mail arquivado, HTML;
- `openbanking-brasil.github.io/.../Open_Banking_Informa_<n>.pdf`: informes antigos, PDF;
- links do próprio Confluence.

O link do Mailchimp traz `e=<código>` e `utm_*` de rastreio. **O `e=` identifica quem recebeu o e-mail** e não pode ser guardado.

### Hosts permitidos para baixar o informe

O link vem do conteúdo do portal, que não é confiável. Só se baixa de **https** e de host igual a um dos sufixos abaixo ou subdomínio dele (`host == s` ou `host` termina em `.s`):

```
eepurl.com
mailchi.mp
campaign-archive.com
list-manage.com
openbanking-brasil.github.io
openfinancebrasil.atlassian.net
```

Qualquer outro host, ou http, falha com `host_not_allowed` **sem fazer requisição**.

## Entrada

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Base do Confluence (padrão `https://openfinancebrasil.atlassian.net/wiki`). Na homologação, aponta para a fonte simulada. A lista de hosts permitidos de informe continua valendo; a homologação a estende com o host simulado por configuração de teste, não por parâmetro do contrato |
| reports_page_id | string | não | Página do índice. Padrão `17367115` (v1: `pagina_informes`) |

Credenciais: nenhuma. A leitura é anônima.

## Operações

### `list_reports`

Entrada: `source_address`, `reports_page_id`.

Saída:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| page_version | integer | sim | `version.number` da página do índice. É o cursor desta fonte (v1: `cursor`, gravado como texto) |
| rows_without_link | integer | sim | Linhas com assunto mas sem link (v1: `linhas_sem_link`); não viram item |
| items | list<report_row> | sim | Uma por informe, na ordem do índice |

`report_row`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| url | string | sim | Link normalizado (ver abaixo). É a chave do informe |
| subjects | list<string> | sim | Assuntos da linha, texto simples, sem tags. Sem assunto legível: `["(sem descrição)"]` |
| title | string | sim | O primeiro de `subjects` |
| sent_on | date | não | Data de envio da linha; nula quando a célula não tem data válida (v1: `data_envio`) |

Regras:

- **Normalização da URL** (v1: `normalizar_url_informe`): desfaz entidades HTML (`&amp;`), troca `http` por `https`, host em minúsculas, remove o fragmento e remove os parâmetros `e` e `utm_*` (qualquer caixa no `utm_`). Mantém os demais parâmetros, na ordem em que vieram. `https://us5.campaign-archive.com/?u=1&amp;id=2&e=9` vira `https://us5.campaign-archive.com/?u=1&id=2`.
- **Duplicatas:** linhas com a mesma URL normalizada contam uma vez (a primeira).
- **Linha sem link:** se tiver assunto, soma em `rows_without_link`; se estiver vazia, é ignorada.
- **Data:** primeiro `time datetime="aaaa-mm-dd"` da célula; senão `dd/mm/aaaa` no texto (dia/mês, nunca mês/dia). Data impossível (`31/02/2021`) vira nula. Data sem fuso: é a data do calendário de Brasília.
- **Host fora da lista não é filtrado aqui.** A linha entra em `items`; o erro `host_not_allowed` só aparece em `fetch_report`. Assim o núcleo vê o informe e a lacuna.
- **Tabela vazia** (nenhum item) é erro `source_format_changed` ("A tabela do repositório de informes veio vazia; o portal mudou?"). Nunca devolve lista vazia como sucesso.

### `fetch_report`

Entrada:

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Como acima |
| url | string | sim | `report_row.url` |
| sent_on | date | não | Data de envio da linha. É a referência para inferir o ano das datas sem ano. Sem ela, vale a **data de execução** (Brasília); por isso os testes de conformidade sempre passam `sent_on` |
| allow_ocr | boolean | não | Padrão `true`. Com `false`, PDF sem texto falha com `pdf_without_text_no_ocr` sem tentar OCR |

Saída (sucesso):

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| format | enum | sim | `html` ou `pdf` |
| number | integer | não | Número do informe, de 1 a 5 dígitos (v1: `numero`) |
| text | string | sim | Texto limpo, nunca vazio, no máximo 200 000 caracteres (v1: `texto`) |
| text_sha256 | string | sim | SHA-256 hexadecimal do `text` em UTF-8 |
| read_by_ocr | boolean | sim | `true` quando o PDF não tinha texto extraível e o texto veio do OCR (v1: `lido_por_ocr`) |
| milestones | list<milestone> | sim | Pode ser vazia |

`milestone` (v1: `MarcoExtraido`):

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| description | string | sim | A frase, até 300 caracteres (v1: `descricao`) |
| required_version | string | não | Versão semântica citada, sem o `v` (v1: `versao_exigida`) |
| deadline | date | não | Primeira data da frase (v1: `prazo`) |
| api_family | enum | não | Família de API (valores abaixo); nula se nenhuma casar (v1: `familia_api`) |
| status | enum | sim | `extracted` (tem versão **e** data) ou `to_review` (falta uma das duas). v1: `extraido` e `revisar` |
| original_excerpt | string | sim | A frase, até 1000 caracteres (v1: `trecho_original`) |

Saída (falha): `error_code` (enum abaixo) e `error_message` (texto, até 300 caracteres). A falha de um informe **não** derruba as demais chamadas.

| error_code | Quando | Mensagem do v1 |
|---|---|---|
| host_not_allowed | host ou esquema fora da lista | `Host do informe não permitido` |
| redirect_host_not_allowed | algum redirecionamento caiu fora da lista | `O link do informe redirecionou para um host não permitido` |
| file_too_large | corpo maior que 15 MiB (15 × 1024 × 1024 bytes) | `Informe maior que o limite` |
| http_error | status 4xx/5xx esgotadas as tentativas, ou falha de transporte | `Falha ao acessar <url>: HTTP <status>` |
| pdf_unreadable | PDF corrompido | `PDF ilegível: <tipo do erro>` |
| pdf_without_text_no_ocr | PDF sem texto e sem OCR disponível | `PDF sem texto extraível (texto em imagem); instale o tesseract para ler por OCR` |
| ocr_failed | `pdftoppm` ou `tesseract` falhou ou estourou o tempo | `Falha no OCR do PDF: <tipo do erro>` |
| no_text_after_ocr | PDF sem texto, OCR rodou e não achou texto | `Informe sem texto legível, nem por OCR` |
| no_text | HTML (ou PDF) sem texto depois da limpeza | `Informe sem texto legível` |

## Saída

A saída do contrato é a união das duas operações, que o núcleo junta pela `url`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| url | string | sim | Chave |
| title | string | sim | Primeiro assunto |
| subjects | list<string> | sim | Todos os assuntos |
| sent_on | date | não | Data de envio |
| number | integer | não | Do texto ou da URL |
| format | enum | não | `html` ou `pdf`; nulo enquanto não houver texto |
| text, text_sha256, read_by_ocr, milestones | | não | Só depois de um `fetch_report` com sucesso |
| error_code, error_message | | não | Só depois de um `fetch_report` com falha |

Enums:

- `format`: `html` (e-mail do Mailchimp ou qualquer resposta que não seja PDF) e `pdf`.
- `milestone.status`: `extracted` e `to_review`.
- `milestone.api_family`: `payments-pix-recurring-payments-automatic`, `payments-pix-recurring-payments`, `enrollments`, `consents`, `credit-portability`, `credit-cards-accounts`, `unarranged-accounts-overdraft`, `invoice-financings`, `financings`, `loans`, `bank-fixed-incomes`, `credit-fixed-incomes`, `variable-incomes`, `treasure-titles`, `funds`, `exchanges`, `customers`, `accounts`, `resources`, `webhook`, `payments-pix`. São os `ApiFamilyType` do diretório (F9) e os nomes de família do catálogo (F10).

## Semântica e armadilhas conhecidas

### Fila de download (regra do núcleo)

O núcleo guarda por informe: `downloaded` (já tem texto), `attempts` e o último `error_code`. A cada coleta:

1. Chama `list_reports`. Informe novo entra; informe que sumiu do índice fica "não listado" (nunca é apagado); assuntos ou data diferentes contam como alterado.
2. Fila = informes **sem texto** e com `attempts < 5`, **mais** os que falharam com `pdf_without_text_no_ocr` quando o OCR passou a estar disponível (esses voltam à fila mesmo acima de 5 tentativas).
3. Ordem: menos tentativas primeiro; dentro disso, `sent_on` mais recente primeiro (sem data por último).
4. Baixa no máximo `max_downloads` (padrão 200, parâmetro do núcleo) por coleta, uma requisição por vez.
5. Sucesso grava texto, hash, número, formato, `read_by_ocr` e **substitui** os marcos do informe. Falha incrementa `attempts` e guarda o erro. Todo download (com sucesso ou falha) conta uma tentativa.

Informe com texto já lido não é baixado de novo, mesmo que o Mailchimp mude depois: o arquivo é tratado como imutável.

### Limpeza do texto (HTML)

1. `html_para_texto`: ignora o conteúdo de `script`, `style`, `head`, `title`, `noscript`, `ac:parameter`, `select` e `option`; cada tag de bloco (`p div br li ul ol tr table h1..h6 section article blockquote pre hr td th`) abre e fecha uma quebra de linha; desfaz entidades; troca `U+00A0` por espaço e remove `U+200B`; colapsa espaços por linha; descarta linhas vazias. (O `select` com idiomas do Mailchimp some aqui.)
2. `limpar_texto_informe`: se alguma linha casar com `^.*\bInforma?e?\s*(?:n\s*[º°o]\.?|#)\s*\d+.*$` (sem diferenciar maiúsculas, `^` por linha), o texto **começa nessa linha** (a primeira que casar); senão, começa depois de `veja este e-mail no seu navegador`, se existir.
3. Corta no **primeiro** marcador de rodapé (comparação sem diferenciar maiúsculas): `inscreva-se aqui para recebimento`, `não quer mais receber`, `nao quer mais receber`, `this email was sent to`, `why did i get this`, `unsubscribe from this list`, `você pode atualizar as suas preferências`, `material de propriedade do open finance`.
4. Mascara e-mails com a regex `[\w.+-]+@[\w-]+(?:\.[\w-]+)+`, trocando por `[e-mail removido]`.
5. Colapsa espaços e tabs por linha, descarta linhas vazias e trunca em 200 000 caracteres.

### PDF

- É PDF quando o `Content-Type` contém `pdf` ou a URL termina em `.pdf`.
- Extração de texto das **30 primeiras páginas**, na ordem, unidas por quebra de linha, e depois a mesma limpeza (itens 2 a 5 acima).
- **Texto vazio** depois da limpeza dispara o OCR (se `allow_ocr` e se as duas ferramentas existirem): `pdftoppm -r 300 -l 30 -png <pdf> <prefixo>` e, em cada imagem em ordem de nome, `tesseract <imagem> - -l por` (idioma `eng` se o pacote `por` faltar). Tempo máximo de 120 s por comando. O resultado passa pela mesma limpeza e vem com `read_by_ocr = true`.
- Sem as ferramentas: `pdf_without_text_no_ocr`. Com as ferramentas e texto ainda vazio: `no_text_after_ocr`.
- Existem informes cujo texto foi desenhado como vetor ou imagem (extração devolve vazio); é por isso que o OCR existe.

### Número do informe

Procurado nos **2 000 primeiros caracteres** do texto limpo com `\bInforma?e?\s*(?:n\s*[º°o]\.?|#)\s*(\d{1,5})` (sem diferenciar maiúsculas); sem achar, na URL com `Informa_(\d{1,5})\.pdf`. Sem nenhum dos dois, nulo (o informe é válido sem número).

### Marcos e datas

A extração é determinística (sem IA). Entrada: o texto limpo e a data de referência (`sent_on`, ou a data de execução).

1. **Frases:** cada linha do texto é separada por `(?<=[.;!?])\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ0-9"“(])`. Linhas que casam o cabeçalho do informe (a regex do item 2 da limpeza, com `match`) são ignoradas.
2. **Datas** (todas as formas, ordenadas pela posição na frase):
   - `dd/mm/aaaa`, `dd/mm/aa` e `dd/mm` com `(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\d/])`. Ano de dois dígitos soma 2000.
   - `dd.mm.aaaa` com `(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4})(?![\d.])` (só com ano de quatro dígitos).
   - Por extenso, `(\d{1,2})º?\s+de\s+(janeiro|fevereiro|março|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)(?:\s+de\s+(\d{4}))?`, sem diferenciar maiúsculas.
   - Data impossível é descartada em silêncio.
   - **Ano omitido:** usa o ano da referência; se o resultado ficar **antes de (referência − 60 dias)**, usa o ano seguinte. Com referência 10/12/2026, `15/01` vira `2027-01-15`; com referência 10/11/2026, `20/11` vira `2026-11-20`. Se a data não existir no ano escolhido (29/02), é descartada.
3. **Versão:** `(?<![\w.])v?(\d{1,2}\.\d{1,2}\.\d{1,3}(?:-(?:rc|beta|alpha)[.\-]?\d*(?:\.\d+)*)?)(?![\d])` (sem diferenciar maiúsculas); devolve o grupo, sem o `v`. `27.11.2023` **não** é versão.
4. **Palavra de prazo:** `\b(prazo|até|a partir d[eoa]s?|obrigat[óo]ri|vig[êe]ncia|em vigor|go[\s-]?live|data[\s-]limite|previst[oa]s? para|dispon[íi]ve(?:l|is)|produç[ãa]o|sandbox|janela|marco|cronograma|postergaç[ãa]o)` (sem diferenciar maiúsculas).
5. **Uma frase vira marco** se `(tem data E (tem palavra de prazo OU tem versão)) OU (tem versão E tem palavra de prazo)`.
6. **Duplicata:** frases iguais depois de `casefold` e troca de `\W+` por um espaço contam uma vez.
7. **Campos:** `required_version` = primeira versão da frase; `deadline` = primeira data (pela posição); `status` = `extracted` se houver versão e data, senão `to_review`.
8. **Família:** a **primeira** regra da lista abaixo (sem diferenciar maiúsculas) que casar na frase; nenhuma casando, nulo. A ordem importa.

```
pix autom[áa]tico|pagamentos? autom[áa]tico|automatic[- ]payments         payments-pix-recurring-payments-automatic
pix agendado|agendamento recorrente|transfer[êe]ncias inteligentes|recurring  payments-pix-recurring-payments
v[íi]nculo de dispositivo|\bjsr\b|sem redirecionamento|enrollments        enrollments
consentimentos?\b|\bconsents\b                                            consents
portabilidade de cr[ée]dito|credit[- ]portability                         credit-portability
cart[ãa]o de cr[ée]dito|credit[- ]cards?                                  credit-cards-accounts
adiantamento a depositantes|unarranged                                    unarranged-accounts-overdraft
direitos credit[óo]rios|invoice[- ]financings                             invoice-financings
\bfinanciamentos?\b|\bfinancings\b                                        financings
\bempr[ée]stimos?\b|\bloans\b                                             loans
renda fixa banc[áa]ria|bank[- ]fixed                                      bank-fixed-incomes
renda fixa cr[ée]dito|credit[- ]fixed                                     credit-fixed-incomes
renda vari[áa]vel|variable[- ]incomes                                     variable-incomes
tesouro direto|treasure[- ]titles                                         treasure-titles
fundos de investimento|\bfunds\b                                          funds
\bc[âa]mbio\b|\bexchanges?\b                                              exchanges
dados cadastrais|\bcustomers\b                                            customers
\bcontas\b|\baccounts\b                                                   accounts
api (?:de )?recursos|\bresources\b                                        resources
\bwebhook                                                                 webhook
\bpix\b|inicia[çc][ãa]o de pagamento|\bpagamentos?\b|\bpayments\b         payments-pix
```

9. **Teto:** no máximo 20 marcos por informe, na ordem do texto.

O marco é **ruidoso por natureza** (heurística por frase). Por isso `to_review` existe, o trecho original acompanha o marco e o texto inteiro fica com o informe. O núcleo não trata `extracted` como verdade jurídica.

### Outras armadilhas

- O Mailchimp pode devolver a página "depende de JavaScript" ou vazia: cai em `no_text`.
- O mesmo informe pode aparecer com URLs diferentes (`eepurl.com` e `campaign-archive.com`); a chave é a URL do índice, sem unificação.
- O índice pode ter linhas antigas apontando para PDF no `github.io` e linhas de hosts estranhos; ambos entram em `items`.
- A tabela é relida inteira a cada coleta; não há paginação.

## Vigilância em produção

- **Schema:** `list_reports` devolve `page_version` inteiro e `items` não vazio; cada `url` é https de host na lista (host fora dela é permitido no item, mas acima de 5% dos itens é alerta); `sent_on` é data válida ou nula; `title` não vazio; `number` entre 1 e 99 999.
- **Invariantes:** `text_sha256` confere com `text`; `format = pdf` e `read_by_ocr = true` só juntos com PDF; `deadline` é data válida; `required_version` casa a regex de versão; `api_family` está no enum; `status = extracted` implica versão e prazo; no máximo 20 marcos por informe; o texto não contém e-mail (`@` com domínio) nem o parâmetro `e=` em nenhuma URL.
- **Volume:** a lista só cresce; queda do número de itens em relação à coleta anterior é suspeita (limite sugerido: qualquer queda acima de 2%; calibrar com dados reais). `page_version` nunca diminui. Informe novo costuma aparecer a cada poucos dias; zero novos por mais de 60 dias é suspeito. O volume total de informes ainda não foi medido neste contrato (ver "Para validar", item 6).
- **Quarentena:** coleta de `list_reports` que falhe nos invariantes não atualiza o domínio. Falha isolada de `fetch_report` não é quarentena: é tentativa registrada.

## Conformidade

Datas fictícias; o banco é o Dream Bank. A fonte simulada responde por host e caminho, como a do v1: o Confluence simulado serve a página do índice e `rest/api/content/{id}`; os demais hosts servem o conteúdo de cada cenário.

Índice simulado `INDICE_A` (página `900`, versão 7):

```
cabeçalho: Link | Descrição | Data de Envio
1. https://mailchi.mp/abc/informe-3?e=deadbeef | <li>Nova versão da API de Consentimento</li><li>Janela de testes</li> | <time datetime="2026-11-10"/>
2. http://eepurl.com/xyz | Workshop de UX | <time datetime="2026-11-01"/>
3. https://openbanking-brasil.github.io/areadesenvolvedor/documents/informes/Open_Banking_Informa_84.pdf | Certificação funcional | 08/11/2021
4. (linha vazia)
5. (sem link) | Informe perdido | 2020-01-01
6. https://malicioso.exemplo/informe | Link estranho | 2026-10-01
```

| # | Cenário | Fonte simulada | Saída esperada |
|---|---|---|---|
| 1 | Listagem do índice, normalização e contagem | `INDICE_A` | `page_version = 7`; `rows_without_link = 1`; 4 itens, nesta ordem: `https://mailchi.mp/abc/informe-3` (assuntos `["Nova versão da API de Consentimento","Janela de testes"]`, `sent_on 2026-11-10`), `https://eepurl.com/xyz` (https; `2026-11-01`), o PDF (`sent_on 2021-11-08`, lido como dia/mês) e `https://malicioso.exemplo/informe`. A linha vazia não conta em `rows_without_link`. Nenhuma URL contém `e=` |
| 2 | Informe HTML do Mailchimp: limpeza, número, e-mail, rodapé | `fetch_report` de `https://mailchi.mp/abc/informe-3`, `sent_on 2026-11-10`; corpo `<html><head><title>Informe</title><style>.x{color:red}</style></head><body><select><option>English</option><option>Español</option></select><p>Veja este e-mail no seu navegador</p><p>Informe nº 990 \| 10/11/2026</p><h2>Nova versão da API de Consentimento</h2><p>A versão v3.4.0 da API de Consentimento passa a ser obrigatória em produção a partir de 15/01/2027. A janela de testes da FVP abre em 20/11.</p><p>Agradecemos a participação de todos. Dúvidas: fulano@exemplo.com</p><p>Inscreva-se aqui para recebimento periódico do Open Finance \| Informa</p><p>This email was sent to fulano@exemplo.com</p></body></html>`; o servidor registra a query recebida | `format = html`; `number = 990`; `text` começa com `Informe nº 990`; contém `[e-mail removido]` e não contém `fulano@exemplo.com`, `Inscreva-se` nem `English`; a requisição ao Mailchimp **não** levou `e=`; marcos: (`3.4.0`, `2027-01-15`, `consents`, `extracted`) e (nulo, `2026-11-20`, nulo, `to_review`); `read_by_ocr = false`; `text_sha256` confere |
| 3 | PDF com texto e número pela URL | `fetch_report` do PDF `Open_Banking_Informa_84.pdf`, `Content-Type: application/pdf`, texto `Open Banking Informa 84. Prazo para certificacao: 30/11/2021 na versao 1.0.0.`, `sent_on 2021-11-08` | `format = pdf`; `number = 84` (o texto traz `Informa 84`, sem `nº` nem `#`, e não casa; o número vem da URL `Informa_84.pdf`); `read_by_ocr = false`; 1 marco: (`1.0.0`, `2021-11-30`, nulo, `extracted`) |
| 4 | PDF sem texto: sem OCR, depois com OCR | PDF válido sem texto extraível. Caso A: ferramentas de OCR ausentes. Caso B: OCR devolve `Open Banking Informa 84. Prazo para certificacao: 30/11/2021 na versao 1.0.0.`. Caso C: OCR devolve vazio | A: `error_code = pdf_without_text_no_ocr`, `error_message = PDF sem texto extraível (texto em imagem); instale o tesseract para ler por OCR`. B: sucesso, `format = pdf`, `read_by_ocr = true`, 1 marco como no cenário 3. C: `no_text_after_ocr`. Com `allow_ocr = false`, o caso B também dá A |
| 5 | Host fora da lista e redirecionamento fora da lista | URL `https://malicioso.exemplo/informe`; e `https://eepurl.com/abc` que responde `302` para `https://malicioso.exemplo/x` | `host_not_allowed` **sem nenhuma requisição** ao host; no segundo, `redirect_host_not_allowed`, e o host `malicioso.exemplo` não recebe requisição |
| 6 | Redirecionamento permitido e número por `#` | `http://eepurl.com/xyz` responde `302` para `https://us5.campaign-archive.com/?u=1&id=2`, que serve `<p>Informe #985 \| 01.11.2026</p><p>Lembrete do workshop de UX.</p><p>Não quer mais receber esses e-mails?</p>` | sucesso, `format = html`, `number = 985`, `text = "Informe #985 \| 01.11.2026\nLembrete do workshop de UX."`, nenhum marco (a data `01.11.2026` está no cabeçalho, que é ignorado) |
| 7 | Ano omitido e referência | `fetch_report` com texto `O prazo vai até 15/01 para a v1.2.0.` e `sent_on 2026-12-10`; repetido com `sent_on 2026-11-10` e texto `A janela de testes abre em 20/11 na v2.0.0-rc.1.` | primeiro: um marco (`1.2.0`, `2027-01-15`, `extracted`); segundo: (`2.0.0-rc.1`, `2026-11-20`, `extracted`) |
| 8 | Data por extenso, data sem prazo e família | `Informe nº 990 \| 10/11/2026` na primeira linha; segunda linha `O go-live da versão 2.0.0-rc.1 de Pagamentos ocorre em 3 de março de 2026.`; terceira `Encontro em 27.11.2023 sobre o tema.`; `sent_on 2026-11-10` | um único marco: (`2.0.0-rc.1`, `2026-03-03`, `payments-pix`, `extracted`). A primeira linha é cabeçalho e é ignorada; a terceira tem data, mas nenhuma palavra de prazo nem versão (`27.11.2023` não é versão), então não gera marco |
| 9 | Repetição por 429 e erro 404 | PDF que responde `429`, `429`, `200`; outro informe que responde `404` | o primeiro tem sucesso na 3ª requisição (esperas de 2 s e 4 s, em tempo simulado); o segundo `http_error` com `Falha ao acessar <url>: HTTP 404`, **uma** requisição |
| 10 | Índice vazio e limite de tamanho | Página `900` com tabela só de cabeçalho; e um informe com corpo de 15 MiB + 1 byte | `list_reports` falha com `source_format_changed`; `fetch_report` dá `file_too_large` |
| 11 | Limite de frases e de marcos | Texto com 25 frases distintas, cada uma com `v1.0.N` e `até 10/12/2026` | exatamente 20 marcos, os 20 primeiros do texto |

## Para validar

1. **O `lastmodified` não é usado pelos informes.**
   - Conflito: o pedido e o texto do v1 (`docs/arquitetura.md`) falam da listagem incremental por `lastmodified` para "fontes públicas", mas no código só o catálogo (F10) a usa. Os informes vêm de **uma página** (índice), lida inteira a cada coleta, com cursor `version.number`.
   - Opções: (a) manter assim, o `lastmodified` fica documentado só no F10 (e aqui como mecanismo comum); (b) trocar o índice por uma listagem de páginas filhas se o portal passar a publicar cada informe como página.
   - Recomendação: (a). O portal publica os informes numa página só; a leitura custa uma requisição.
2. **Tratamento de redirecionamento.** O v1 confere o host só da URL final (`resposta.url`); o app do colega confere **cada salto** (até 6). Este contrato adota a regra do colega (cada salto), que é mais segura e igual na prática. Opções: manter a do colega ou voltar à do v1. Recomendação: a do colega.
3. **O `e=` dos links.** O v1 remove `e=` e `utm_*`; o app do colega guarda a URL com a query (o `e=` identifica o destinatário do e-mail). Este contrato adota a remoção. Se o app do colega continuar a guardar a URL crua, o dado pessoal fica nele. Recomendação: remoção na fonte, sem exceção.
4. **Formato `dd/mm/aaaa` da data de envio.** O v1 lê dia/mês. O app do colega, quando não há `<time>`, lê com a cultura `en-US` (mês/dia): `08/11/2021` vira 11 de agosto, e `13/11/2021` não lê. Confirmar com o índice real qual formato a tabela usa quando não há `<time>`. Recomendação: dia/mês, e a conformidade do cenário 1 fixa isso.
5. **Onde mora a extração de marcos.** O v1 extrai por heurística (esta especificação); o colega extrai por IA, exigindo data literal **com ano dentro da citação**, e nunca infere ano. A heurística do v1 **infere** o ano (cenário 7). Opções: (a) manter a heurística na fonte e a IA do colega como enriquecimento; (b) tirar a inferência de ano e passar a ser igual ao colega. Recomendação: (a), mas com `status = to_review` obrigatório quando o ano foi inferido (hoje o v1 marca `extracted` se houver versão e data, mesmo com ano inferido). Pendente de decisão porque muda o enum.
6. **Volume real.** O contrato não traz o número de informes do portal nem o orçamento de downloads por coleta (v1: 200). Medir na primeira homologação contra a fonte real e fixar os limites da vigilância.
7. **Estado na fonte ou no núcleo.** Este contrato põe a fila (tentativas, retorno por OCR, limite por coleta) no núcleo e deixa a fonte sem estado. No v1, a fila está dentro do coletor. Recomendação: núcleo, porque a fonte não acessa o banco (D3).
8. **Limites de tamanho divergentes.** v1: arquivo de 15 MiB, texto de 200 000 caracteres, 30 páginas de PDF, nunca rejeita por páginas. Colega: 2 MB, 64 000 caracteres (marca cobertura parcial), recusa PDF com mais de 100 páginas. O contrato fica com os do v1. Os do colega são limites do uso por IA, não da coleta.

## Divergências com o app do colega

O colega coleta e classifica informes em `apps/api/RegulatoryDiscovery.cs` (`DiscoverRegulatory`, `ParseInformeIndex`) e `apps/api/RegulatoryPlanning.cs` (`FetchRegulatorySource`). A fonte é a **mesma página** (`17367115`). Comparação da **coleta**:

| Ponto | v1 (este contrato) | App do colega |
|---|---|---|
| Leitura do índice | `GET /content/17367115?expand=body.storage,version` | igual |
| Unidade | um informe por linha, com lista de assuntos | um **tema por assunto** (cada `li`, ou a célula toda); chave = impressão digital de `url:local-id` (ou posição) |
| Chave | URL normalizada | impressão digital (`Fingerprint.Of(url + ":" + identidade)`) |
| Normalização da URL | remove `e=` e `utm_*`, https, host minúsculo | só força https e porta padrão; **mantém a query** (inclui `e=`) |
| Hosts do índice | sufixos (`eepurl.com`, `mailchi.mp`, `campaign-archive.com`, `list-manage.com`, `openbanking-brasil.github.io`, `openfinancebrasil.atlassian.net`), com subdomínio | hosts exatos: `openfinancebrasil.atlassian.net`, `eepurl.com`, `mailchi.mp`, `us5.campaign-archive.com`. O PDF antigo do `github.io` e outro servidor do Mailchimp **não entram** |
| Link fora da lista | a linha entra e o erro `host_not_allowed` aparece | a linha é **descartada em silêncio** |
| Data | `<time datetime>` ou `dd/mm/aaaa` | `<time datetime>` ou `en-US` (mês/dia), ver "Para validar" 4 |
| Texto do informe | baixa o texto de todos (HTML e PDF) na coleta | **não baixa na descoberta**: só o resumo do índice; o texto é lido na análise, junto com até 8 links de primeiro nível |
| Primeira carga | sem corte; ordem do mais novo ao mais antigo, até 200 downloads por coleta, até 5 tentativas | corte nos **100 temas mais recentes**; o resto do histórico fica excluído (ADR-0045 item 5) |
| Detecção de mudança | `version.number` da página (cursor) e comparação de assuntos e data | impressão digital do texto + data por tema (`SourceVersion`); relê a página a cada execução |
| Redirecionamento | só o host final | cada salto, até 6 |
| Tamanho e PDF | 15 MiB; 200 000 caracteres; 30 páginas; pypdf; **OCR** (`pdftoppm` + `tesseract`) | 2 MB; 64 000 caracteres (cobertura parcial); recusa mais de 100 páginas; PdfPig; **sem OCR**; texto abaixo de 80 caracteres é erro |
| PII | mascara só e-mail | `IPiiRedactor` genérico (mais amplo; é o que o colega usa no texto e no resumo) |
| Marcos e datas | heurística por frase; ano **inferido** quando falta | IA com validação: data só vale se literal, **com ano**, na citação; nunca infere |
| Famílias de API nos marcos | 21 famílias por regex | sem equivalente |
| Leitura de página do Confluence | por id | por busca CQL `id=<n>` |

O que **não** é coleta e fica **fora do contrato** (enriquecimento, não fonte): a **classificação** do tema (tipo de informe e necessidade de adequação `REQUIRED | NONE | TO_REVIEW`, feita pelo JEV, `RegulatoryClassification.cs`), a **análise e o planejamento** por IA (obrigações, etapas e prazos, `RegulatoryPlanning.cs`) e o roadmap. Eles consomem o texto e os marcos desta fonte, mas não o definem.

## Origem

- `sentinela-opf-v1/sentinela/informes/coletor.py`: índice (`ler_tabela_informes`, `normalizar_url_informe`, `host_permitido`, `SUFIXOS_PERMITIDOS`), texto (`limpar_texto_informe`, `texto_de_pdf`, `texto_por_ocr`, `numero_do_informe`), marcos (`extrair_marcos`, `FAMILIAS_MARCO`, `RE_*`), fila (`ColetorInformes.coletar`, `TENTATIVAS_MAXIMAS`, `max_downloads`), limites (`LIMITE_ARQUIVO`, `LIMITE_TEXTO`, `PAGINAS_PDF`, `DPI_OCR`, `TIMEOUT_OCR_S`), mensagens de erro.
- `sentinela-opf-v1/sentinela/http_publico.py`: `Acesso` (User-Agent, repetição, pausa), `Confluence` (endpoints e paginação), `html_para_texto`, `mascarar_emails`, `exigir_host`.
- `sentinela-opf-v1/docs/arquitetura.md`, seção "Fontes públicas" (instabilidade de `title~`, `lastmodified`, OCR e `lido_por_ocr`).
- `sentinela-opf-v1/tests/test_coletores_publicos.py`: fixtures `TABELA_INFORMES`, `HTML_INFORME`, `pdf_minimo`, e os testes `test_ler_tabela_informes`, `test_extrair_marcos`, `test_extrair_marcos_infere_o_ano_seguinte`, `test_informes_cataloga_textos_e_marcos`, `test_informe_em_pdf_sem_texto_espera_o_ocr_e_depois_e_lido`.
- `openfinance-incident-intelligence/apps/api/RegulatoryDiscovery.cs` (`DiscoverRegulatory`, `ParseInformeIndex`), `apps/api/RegulatoryPlanning.cs` (`FetchRegulatorySource`), `packages/core/RegulatoryRules.cs` (`IndexHosts`, `PublicHosts`, `Dates`), `docs/dominio/regulatorio.md` e `adr/0045-regras-do-regulatorio-para-uso-real.md` (item 5, primeira carga).
