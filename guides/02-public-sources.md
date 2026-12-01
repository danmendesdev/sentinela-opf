# 02: Fontes públicas (F8, F9 e F10)

Passo a passo para implementar o sync do portal do Open Finance Brasil (informes, catálogo de APIs, guia de UX) e do diretório de participantes. Não há login, token nem navegador.

Este guia ensina **a construir**. Schemas, regex, textos de erro e cenários estão nos contratos e não são repetidos: [F8](../contracts/F8-informe-regulatorio.md), [F9](../contracts/F9-participante-diretorio.md) e [F10](../contracts/F10-catalogo-apis-guia-ux.md). Abra o contrato ao lado do passo. Se os dois divergirem, pare e avise.

## 1. Ordem de construção

| Marco | Entrega | Depende de | Aceite |
|---|---|---|---|
| P1 | acesso HTTP e lista de hosts | nada | seção 3 |
| P2 | cliente do Confluence | P1 | seção 4 |
| P3 | diretório (F9) | P1 | F9, cenários 1 a 10 |
| P4 | guia de UX (F10, parte B) | P2 | F10, B1 a B5 |
| P5 | catálogo (F10, parte A) | P2 | F10, A1 a A8 |
| P6 | informes (F8) | P2 | F8, 1 a 11 |
| P7 | orquestração e sonda na fonte real | P3 a P6 | seção 9 |

O diretório vem primeiro porque é uma requisição só e exercita o ciclo inteiro: cursor, 304, hash e "sumiu da lista". Os informes vêm por último porque têm mais heurística.

## 2. Olhe a fonte antes de codar

Leitura anônima, baixo volume. Use um User-Agent genérico, sem dado pessoal, e pausa entre chamadas.

```bash
UA='sentinela-opf/0.1 (monitoramento de aderencia)'
W=https://openfinancebrasil.atlassian.net/wiki/rest/api/content

# índice de informes
curl -sSL -A "$UA" "$W/17367115?expand=body.storage,version" -o index.json
# filhos da página de guias
curl -sSL -A "$UA" "$W/17378512/child/page?expand=version&limit=100" -o guides.json
# primeira página da árvore de especificações
curl -sSL -A "$UA" -G "$W/search" --data-urlencode 'cql=ancestor=17367659 and type=page' \
  --data-urlencode limit=200 --data-urlencode expand=ancestors,version -o specs.json
# diretório: duas vezes, a segunda com o ETag
curl -sSL -A "$UA" -D headers.txt https://data.directory.openbankingbrasil.org.br/participants -o participants.json
curl -sSL -A "$UA" -o /dev/null -w '%{http_code}\n' -H 'If-None-Match: "<etag de headers.txt>"' \
  https://data.directory.openbankingbrasil.org.br/participants
```

Medido na fonte real em 01/12/2026, com os coletores do v1 e banco vazio. Use como ordem de grandeza, não como asserção:

| Fonte | Volume | Tempo da primeira coleta |
|---|---|---|
| índice de informes | 1 página de 1,1 MB, versão 636; 992 informes, de 31/05/2021 a 27/11/2026, 2 sem data; `mailchi.mp` 718, `us5.campaign-archive.com` 128, `eepurl.com` 80, `openbanking-brasil.github.io` 72 (contagem de links, antes de tirar repetidos) | 5,5 s com 6 downloads |
| diretório | 4,5 MB; 105 organizações, 215 marcas, 9.378 linhas de endpoint, nenhuma sem URL; 304 em menos de 0,1 s | 0,9 s |
| catálogo | 2.131 páginas na árvore, 36 APIs | 40 s com 3 YAMLs |
| catálogo, incremental | 1 a 7 páginas alteradas | 3,6 s com 3 YAMLs |
| guia de UX | versão vigente `v.26.00.00`; 85 jornadas e 12 boas práticas | 3,9 s com 3 páginas |

**Se algo vier muito diferente** (zero APIs, menos informes que isso, nenhuma jornada), o portal mudou. Não ajuste a regex às cegas: olhe a página, e leve a mudança ao contrato antes.

## 3. P1: acesso HTTP

Contrato: F8, "Acesso ao portal". Construa **um** módulo, usado por todas.

1. Cliente com timeout de 60 s, User-Agent genérico e redirecionamento **manual**.
2. Antes de cada requisição, inclusive de cada salto, `require_host(url, allowed)`: https e host na lista da fonte. Falhou: erro **sem requisição**.
3. Pausa mínima de 0,3 s entre requisições, por relógio monotônico.
4. Até 3 tentativas em 429, 5xx do contrato e falha de transporte, com espera de `2 s × tentativa`. Outro 4xx falha na hora.
5. 304 é resposta válida, não erro.
6. Limite de tamanho conferido **durante** a leitura, em streaming.

```python
def get(url, allowed, max_bytes, headers=None):
    for _ in range(6):                              # saltos
        require_host(url, allowed)
        response = send_with_retry(url, headers)    # sem seguir redirecionamento
        if response.status not in (301, 302, 303, 307, 308):
            return read_limited(response, max_bytes)
        url = urljoin(url, response.headers["location"])
    raise TooManyRedirects
```

**Por que cada salto:** o link do informe vem do conteúdo de uma página. Conferir só o destino final deixa a requisição sair para um host qualquer no meio do caminho.

**Recomendação além do v1:** acrescente um prazo total por requisição. O timeout do `httpx` vale por operação, não para a requisição inteira. Na sonda de 01/12/2026, uma segunda coleta do catálogo ficou parada por mais de 4 minutos e foi encerrada. Repetida em seguida, levou 3,6 s. A causa não foi apurada.

Em .NET: `SocketsHttpHandler { AllowAutoRedirect = false, AutomaticDecompression = All }`, `HttpCompletionOption.ResponseHeadersRead` para ler com limite, e `CancellationTokenSource` por requisição. Injete `TimeProvider` e a função de espera para os testes.

**Como saber que deu certo:** 429, 429, 200 = sucesso em 3 requisições e esperas de 2 s e 4 s em tempo simulado. 404 = 1 requisição. Redirecionar para host fora da lista = o host não recebe nada.

**Se falhar:** compare com o `curl` da seção 2, cabeçalho por cabeçalho (User-Agent e compressão primeiro).

## 4. P2: cliente do Confluence

Quatro operações: `page(id)`, `children(id)`, `attachments(id)`, `search(cql)`.

1. **Paginação:** siga `_links.next` até sumir. Ele é relativo a `/wiki` e **já traz os parâmetros** (cursor, `cql`, `limit`, `expand`); mandar de novo duplica. Conferido em 01/12/2026: a última página não tem `next`.
2. **Não use `title~`.** A busca textual alterna entre resultados e nenhum. Use `ancestor=`, id ou filhos.
3. **`lastmodified` é estável**, mas compara datas no fuso do servidor. Daí a margem de 2 dias.
4. **`html_to_text`:** siga F8, "Limpeza do texto (HTML)", item 1. Use um parser que tolere HTML quebrado e as tags `ac:*` e `ri:*`. Não use regex. Mantenha uma pilha de tags ignoradas: um `script` dentro de um bloco ignorado não pode reativar o texto ao fechar.

Armadilha do parser: tags vazias (`<br/>`, `<time .../>`, `<ri:attachment/>`) não fecham. Contá-las como abertas faz o resto da página sumir. Em .NET, AngleSharp e HtmlAgilityPack podem tratar `ac:parameter` de formas diferentes; cubra com o teste do F10, B3.

**Como saber que deu certo:** duas páginas simuladas com `next` são lidas em ordem, com os parâmetros só na primeira requisição. O texto da página com macro não contém o valor do `ac:parameter`.

## 5. P3: diretório (F9)

| Passo | O que fazer | Cuidado |
|---|---|---|
| 1 | GET com `If-None-Match`, **só se** já houver participantes gravados | com ETag e banco vazio, o 304 deixa o domínio vazio para sempre |
| 2 | 304: devolva `not_modified`, sem participantes | o núcleo ainda remarca o grupo, porque a lista de CNPJs pode ter mudado |
| 3 | 200: valide que é array JSON | HTML com status 200 é `source_format_changed` |
| 4 | mapeie organização → marca → recurso → endpoint | ignore sem id; recurso sem URL gera uma linha com `url = ""` |
| 5 | calcule o `content_hash` canônico | ver abaixo |
| 6 | núcleo: grave só quem mudou; quem sumiu fica não listado | não apague participante nem marca |
| 7 | núcleo: marque o grupo pela raiz do CNPJ | nunca por nome |

**O hash é o ponto difícil.** A cada republicação, o diretório embaralha as listas. Com hash simples, 23 de 105 participantes pareciam alterados sem mudança (17/11/2026). Ordene **todas** as listas, recursivamente, antes de serializar:

```python
def canonical(value):
    if isinstance(value, dict):
        return {k: canonical(v) for k, v in value.items()}
    if isinstance(value, list):
        items = [canonical(v) for v in value]
        return sorted(items, key=lambda i: json.dumps(i, sort_keys=True, ensure_ascii=False))
    return value

digest = hashlib.sha256(json.dumps(canonical(org), sort_keys=True, ensure_ascii=False).encode()).hexdigest()
content_hash = f"v2:{digest}"
```

Em .NET, `System.Text.Json` não reproduz isso por padrão. Cuide de: separadores `", "` e `": "`, sem escape de não ASCII, chaves e itens ordenados por ponto de código (não pela cultura, e atenção: `StringComparer.Ordinal` compara UTF-16, diferente de ponto de código fora do BMP), números como vieram. Só é preciso reproduzir o `v2` se o histórico do v1 for migrado (F9, "Para validar", item 2). Em qualquer caso, mantenha o prefixo de versão: hash de prefixo antigo é regravado **sem** contar como alteração.

**Campos que existem e o v1 não lê:** em 01/12/2026, `Flags` (objeto) vinha preenchido nas 105 organizações e `ParentOrganisationReference` em 22. São candidatos a fonte das verificações do 2.2 III (`04-dashboards.md`, seção 4.7). O significado dos valores não foi analisado, e o F9 ainda não os prevê.

**Como saber que deu certo:** duas coletas seguidas na fonte real. A segunda dá 304. Apague o ETag e rode de novo: 200 com **0 alterados**, mesmo que a ordem das listas mude.

## 6. P4: guia de UX (F10, parte B)

1. Liste os filhos de `17378512` e escolha a raiz vigente: título **inteiro** no padrão e a maior versão, comparada por número. Entre os filhos há páginas soltas como `v.24.00.00 Pagamentos`, que não são raiz.
2. Liste a subárvore da raiz (sempre completa).
3. Monte `trail` tirando o prefixo de versão de cada título, e classifique por prefixo do caminho.
4. Leia o texto só das páginas sem texto ou com versão diferente, até 150 por coleta.
5. Marque como não vigentes as que saíram. Cursor: a versão do guia.

Armadilhas: comparar `v.9` e `v.10` como texto; casar o prefixo sem o separador ` > ` (`Pagamentos` casaria `Pagamentos Antigos`); gravar `text_version` da listagem em vez da versão lida, se a página mudou entre as duas (o contrato B3 devolve a da leitura).

**Como saber que deu certo:** com limite de 3 páginas, a primeira coleta lê 3 e a completude é 3 ÷ vigentes; as seguintes completam o resto; com tudo lido, 0 leituras.

## 7. P5: catálogo de APIs (F10, parte A)

Separe bem a rede da derivação: `derive_apis` é **pura**, e é nela que estão as regras difíceis. Construa e teste primeiro, com as 17 páginas da massa do F10, sem rede.

1. **Derivação** (A2). Faça na ordem do contrato. Os erros mais comuns: tomar a página de versão como API; contar páginas do histórico; usar o título velho de um ancestral (troque pelo da própria página do ancestral, quando ela está na cópia).
2. **Ordem de versões:** não use comparador semver pronto sem testar `rc1` = `rc.1` e `rc2 < rc10`.
3. **Listagem** (A1). Completa em quatro casos: cópia vazia, cópia sem datas, cursor inválido ou 24 h desde a última completa. Senão, incremental com `since` = maior `modified_at` **da cópia** menos 2 dias. Não use o relógio local: se o sync ficar parado um mês, "agora − 2 dias" perde tudo.
4. **União:** a completa substitui a cópia (é a única que nota página apagada ou movida). A incremental só atualiza. O cursor só muda na completa.
5. **Link do YAML** (A3): três formas, na ordem. O link da tela do Swagger com `?urls.primaryName=` **não** é YAML.
6. **Download** (A4): confira o host, limite de 20 MiB, carregador **seguro** de YAML, e mapa com `openapi` ou `swagger`. Até 60 por coleta.
7. **Só rebaixe** se mudou a versão de referência ou a página técnica, ou se o arquivo sumiu.

```python
def listing_mode(copy, cursor, now):
    last_full = parse_cursor(cursor)                # None se o formato for outro
    if not copy or last_full is None or now - last_full >= timedelta(hours=24):
        return "full", None
    newest = max((p.modified_at for p in copy if p.modified_at), default=None)
    if newest is None:
        return "full", None
    return "incremental", (newest - timedelta(days=2)).date()
```

YAML em .NET: com YamlDotNet, desserialize para mapa e limite a expansão de âncoras. `info.version` sem aspas pode vir como número; use o texto original.

**Como saber que deu certo:** A1 a A8. Na fonte real, a primeira coleta é completa; a segunda emite CQL com `lastmodified` e traz poucas páginas; o número de APIs é igual nas duas.

**Se falhar:** "Nenhuma API encontrada" significa que os títulos mudaram ou a raiz mudou de id. Muitos YAMLs pendentes: leia o erro por item (link, host, 404, formato).

## 8. P6: informes (F8)

### 8.1 Índice

1. Leia a página `17367115` a cada coleta (uma requisição).
2. Localize as colunas pelo cabeçalho.
3. Para cada linha: link (`href` ou `ri:value`), assuntos, data. Normalize a URL e tire repetidas.
4. Nenhuma linha: erro. Nunca sucesso vazio.

**Privacidade:** quase todo link do Mailchimp traz `e=`, que identifica quem recebeu o e-mail (1.380 ocorrências de `e=` no HTML do índice em 01/12/2026). Remova `e` e `utm_*` **antes** de gravar, logar ou requisitar. Teste que a requisição sai sem `e=`.

**Data:** `<time datetime>` primeiro; senão `dd/mm/aaaa` com formato explícito. Não deixe a cultura da máquina decidir (achado A4 da spec).

### 8.2 Fila e download

A fila é do núcleo (F8, "Fila de download"). O essencial: só o que não tem texto; até 5 tentativas; menos tentativas primeiro e, no empate, mais novos primeiro; até 200 por coleta. A carga inicial leva cerca de 5 coletas para os 992 informes.

Hosts por sufixo: `host == s` ou termina em `.` + `s`. Só `endswith(s)` aceitaria `malmailchi.mp`.

### 8.3 Texto

1. É PDF pelo `Content-Type` ou pela extensão.
2. HTML: `html_to_text`, começo no cabeçalho do informe, corte no rodapé, mascarar e-mails, limite de 200 mil caracteres.
3. PDF: até 30 páginas. Sem texto, OCR com `pdftoppm` e `tesseract`, por argumentos em lista (nunca string de shell), pasta temporária e 120 s por comando.
4. **OCR ausente não é falha definitiva:** o item volta sozinho à fila quando o OCR aparecer, mesmo acima de 5 tentativas. Em container, instale `poppler-utils`, `tesseract-ocr` e o idioma `por`.

### 8.4 Marcos

Siga F8, "Marcos e datas", na ordem. Construa uma função por etapa (frases, datas, versão, família), cada uma com teste próprio, e só então junte.

- Ano omitido: use a data de envio. Se cair mais de 60 dias antes dela, é o ano seguinte.
- `27.11.2023` não é versão; `3.4.0-rc1` é.
- A lista de famílias tem ordem. `pix automático` antes de `pix`.
- Regravar o texto apaga e refaz os marcos, na mesma transação.
- Em .NET, use `RegexOptions.CultureInvariant` com `IgnoreCase`, e um timeout de regex. Confira `\b` e `\w` com acentos pelos cenários 7 e 8. O `\d` do .NET aceita dígitos não ASCII: use `[0-9]` ou `RegexOptions.ECMAScript` com cuidado, pois este muda o `\w`.

**Como saber que deu certo:** cenários 1 a 11. Na fonte real, com limite de 6 downloads, espere texto em todos, números em sequência (994 a 989 em 01/12/2026) e nenhum `@` com domínio no texto gravado.

## 9. P7: juntar e provar

1. Ligue as quatro fontes ao laço de `01-sync-orchestration.md`. Catálogo e guia dividem o grupo `portal_confluence`.
2. Cursores: informes = versão da página; diretório = ETag; catálogo = JSON com a última listagem completa; guia = versão do guia.
3. Nenhuma destas fontes gera detecção sozinha. Elas alimentam o cruzamento (`06-ticket-correlation.md`, seção 9).
4. Depois do diretório, o núcleo reconstrói o mapa rota → domínio.

Faça a **sonda de rede** um teste opcional, desligado por padrão, com orçamento mínimo (2 YAMLs, 2 informes, 3 páginas), e afirme só o que é estável: sucesso, denominador maior que zero, segunda coleta incremental. No v1, é `test_fontes_publicas_reais_respondem`, ligado por `SENTINELA_TESTE_REDE=1`.

### Checklist

- [ ] nenhuma requisição a host fora da lista, inclusive em redirecionamento
- [ ] nenhum `e=`, `utm_*` ou e-mail gravado ou em log
- [ ] nenhum uso de `title~`
- [ ] segunda coleta: diretório 304, catálogo incremental, 0 downloads repetidos
- [ ] falha de um item não derruba a fonte; lista vazia derruba
- [ ] nada apagado quando some da origem, só marcado
- [ ] todos os cenários de F8, F9 e F10 passando com fonte simulada

## 10. Diagnóstico

| Sintoma | Causa | Ação |
|---|---|---|
| resultado da busca some e volta | `title~` | `ancestor=` ou filhos |
| API que existe não aparece | título sem versão, ou dentro do histórico | F10, A2, regras 3 a 5 |
| API renomeada com o nome velho | título de ancestral desatualizado | regra 1 do A2 |
| página apagada continua | só a completa nota | esperar até 24 h |
| muitos participantes alterados | hash sem canonicalização | seção 5 |
| diretório vazio após recriar o banco | ETag enviado sem dados | passo 1 da seção 5 |
| informe `no_text` | página que depende de JavaScript | erro do item; conferir no navegador |
| PDFs antigos sem texto | texto vetorial | instalar o OCR |
| datas trocadas (dia e mês) | cultura da máquina | formato explícito |
| coleta parada | sem prazo total por requisição | seção 3 |

## 11. Divergências entre o v1 e os contratos

Não escolha um lado em silêncio. As que já estão em "Para validar" seguem a decisão de lá.

| # | v1 | Contrato |
|---|---|---|
| 1 | segue redirecionamentos e confere o host só da URL final do informe | F8 e F10: confere cada salto |
| 2 | o YAML e o anexo não têm o host conferido depois do redirecionamento | F10: cada salto |
| 3 | lê o corpo inteiro e depois compara o tamanho | F8 e F10 só dizem o limite; este guia recomenda streaming |
| 4 | guia de UX grava em `texto_versao` a versão da **listagem** | F10, B3: a versão do momento da leitura |
| 5 | nomes em português (`extraido`, `jornada`) | enums em inglês |
| 6 | o coletor grava no banco e tem a fila | fonte sem estado, fila no núcleo |

A massa do F10 (B1) usa números de versão fictícios; a vigente na fonte real é maior, e isso não é divergência.

## 12. Origem

`sentinela-opf-v1`: `sentinela/http_publico.py`, `sentinela/informes/coletor.py`, `sentinela/diretorio/coletor.py`, `sentinela/catalogo_referencias/coletor.py`, `config/fontes.yaml` e `tests/test_coletores_publicos.py`. Medições da seção 2: sonda de 01/12/2026 com os coletores do v1, banco temporário, sem configuração local.
