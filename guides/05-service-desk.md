# Guia 05: Service Desk, anexos e histórico de chamados

Guia didático para quem vai implementar do zero, sem acesso ao v1, a sincronização dos chamados do Service Desk (SysAid), a leitura dos anexos (log da FVP, CSVs do MQD, CSVs da PCM) e o histórico pelo painel do QuickSight. O núcleo é .NET 10 (D17); as fontes podem ser em qualquer linguagem. Os exemplos de código estão em Python ou pseudocódigo e valem como exemplo, não como cópia.

Os contratos normativos mandam. Este guia não repete schemas: aponta a seção e ensina o caminho.

| Contrato | O que cobre aqui |
|---|---|
| `contracts/F1-chamado.md` | `list_tickets`, `download_attachment`, `read_history`, o objeto `ticket` |
| `contracts/F2-resultado-fvp.md` | `read_fvp_log` |
| `contracts/F3-resultado-mqd.md` | `read_mqd_report` |
| `contracts/F4-reportes-pcm.md` | só `read_ticket_csv` (o painel da PCM não é deste guia) |
| `contracts/E1-repositorio-evidencias.md` | `put`, `get`, `expire` do log que chega por link |

Fica fora daqui: problemas, triagem, recorrência e conferências entre chamados. Isso é do `06-ticket-correlation.md`. Este guia termina na fronteira "chamado e anexo tipados, prontos para correlacionar".

---

## 1. O que você vai construir

Seis operações que devolvem dado tipado (D3: a fonte devolve o dado da fonte, não detecção nem problema) e um laço de sincronização no núcleo que as usa.

```
                       +------------------------------+
  SysAid (API REST) -->| 1. list_tickets              |--> ticket[] (api)
                       |    login, lista, detalhe     |
                       +--------------+---------------+
                                      | attachments[] (file_id, file_name, sent_at)
                                      v
                       +------------------------------+
                       | 2. fila + download_attachment|--> arquivo em disco, size, sha256
                       |    (estado por anexo)        |
                       +--------------+---------------+
                                      | arquivo baixado
        categoria do chamado escolhe o leitor (passo 12)
          +---------------+-----------------+------------------+
          v               v                 v                  v
   read_fvp_log   read_mqd_report    read_ticket_csv      (outras categorias:
   (zip/json/html) (3 CSVs)          (CSV da PCM)          sem leitor)
          |
          +--> log por link: E1.put(bytes) + E1.expire (passo 16)

  QuickSight (CSV exportado, contrato QS) --> read_history --> ticket[] (history)

  Tudo termina em "ticket + anexo tipados" --> guia 06 (correlação)
```

Ordem das etapas de uma sincronização:

1. Login (uma tentativa) e listagem completa paginada.
2. Detalhe só do que mudou (`update_version`).
3. Fila de anexos, com limite por sincronização, e download em streaming.
4. Leitura dos anexos baixados pelo leitor da categoria.
5. Histórico: lê o painel exportado e entrega `ticket` com `origin = history`.

Regra de ouro que atravessa o guia: **nenhuma credencial, token, link com segredo ou dado pessoal vai para log, mensagem de erro, exceção ou banco.** Teste isso (passo 22).

---

## 2. Passos

### Parte A. Sincronizar os chamados

#### Passo 1. Parâmetros, credencial e host permitido

**Como fazer**

- `source_address` é a URL base da API terminada em `/api/v1`. `account_id` é parâmetro (não é segredo). A credencial se chama `servicedesk` e tem dois segredos: `user_name` e `password` (F1, "Credenciais"). Leia a credencial do cofre na hora do login e descarte a variável logo depois.
- Antes de qualquer requisição, confira: esquema `https` e host exatamente igual a um item da lista de hosts permitidos da configuração. Fora disso: erro `HOST_NOT_ALLOWED` e **nenhuma** requisição enviada.
- Desligue redirecionamento automático. Cookie e `Authorization` nunca seguem para outro host.
- Envie `Accept: application/json` e um `User-Agent` genérico do projeto, sem dado pessoal.

**Por quê (armadilha)**

A credencial é a do Dream Bank no Service Desk. Um `source_address` errado (ou um redirecionamento) mandaria usuário e senha a outro servidor.

**Como saber que deu certo**

Teste: `source_address` com host fora da lista devolve `HOST_NOT_ALLOWED` e o servidor simulado registra zero requisições (F1, cenário 17).

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| `HOST_NOT_ALLOWED` em homologação | A lista de hosts da configuração não tem o host da fonte simulada | Acrescente o host simulado só na configuração de homologação |
| Resposta 3xx em qualquer rota | Redirecionamento (sessão perdida ou host trocado) | Trate como erro da requisição; não siga |

#### Passo 2. Login de tentativa única

**Como fazer**

1. `POST {source_address}/login`, `Content-Type: application/json`, corpo `{"account_id","user_name","password"}`.
2. Sucesso = HTTP 200 **e** cookie `JSESSIONID` presente na resposta. Guarde só esse valor.
3. Qualquer outro resultado: `LOGIN_REFUSED`, com a mensagem citando só o HTTP e o nome da credencial. Falha de rede: `LOGIN_NETWORK_ERROR`.
4. **Nunca repita** um login recusado, nem pela lógica de repetição de requisições.

**Por quê**

Falhas seguidas de login ativam o captcha da tela de login do SysAid. Com o captcha ativo, a API responde ao `POST /login` com HTTP 500 e `{"message":"Wrong captcha"}` (spec, seção 10, achado A6, visto em 24/11/2026). Se o cliente repetir, cada tentativa mantém o captcha, e a única saída é um login manual pelo site. O app do Caetano errou aqui: tratou o 500 como "serviço indisponível" e a pessoa tentava de novo.

**Como saber que deu certo**

- Cenário F1 nº 5: `/login` devolve 401; há exatamente **uma** chamada a `/login`, nenhuma outra rota, e a mensagem não contém usuário nem senha.
- `logins = 1` numa sincronização normal.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| HTTP 500 no login | Captcha ativo (A6) ou erro do servidor | Não repita. Pare a sincronização. Mensagem para o operador: "login recusado; se persistir, faça um login pelo site para resolver o captcha". Veja a lacuna 6.17 (o F1 ainda não tem o código `CAPTCHA_REQUIRED`) |
| HTTP 200 sem cookie | Resposta de envelope sem sessão | Trate como `LOGIN_REFUSED` |
| HTTP 401 | Usuário, senha ou `account_id` errados | Corrija no cofre. Não tente de novo antes de conferir: cada erro conta para o captcha |

**Nota .NET (`CookieContainer`)**

O cookie vem com `Secure; HttpOnly; Path=/`. Um `CookieContainer` só devolve cookie `Secure` por `https`. Em teste com servidor simulado em `http://`, o cookie some sem erro e todas as rotas viram 401. Soluções: o servidor simulado usa `https` com certificado de teste, ou (mais simples e mais seguro) o cliente guarda o valor de `JSESSIONID` lido do cabeçalho `Set-Cookie` e o envia no cabeçalho `Cookie` só ao host permitido. Com um único cookie, o manual é menos código do que configurar `HttpClientHandler`. Se usar `HttpClientHandler`, defina `UseCookies = false` para não misturar os dois.

#### Passo 3. Requisição com repetição e relogin único

**Como fazer** (F1, "Parâmetros comuns", armadilhas 2 e 11)

- Pausa mínima entre requisições: `request_interval_ms` (padrão 300).
- Prazo por tentativa, incluindo o corpo: `request_timeout_s` (padrão 120).
- Repetir só em: timeout, erro de rede, HTTP 429, 500, 502, 503, 504. Até `max_attempts` (padrão 3), esperando `2 s × número da tentativa`.
- `Retry-After` acima de 30 s: encerre com `SOURCE_UNAVAILABLE`, sem esperar.
- Outro 4xx: não repita; `SOURCE_UNAVAILABLE` com o HTTP na mensagem.
- HTTP 401 numa rota que não é o login, com sessão ativa: **um** novo login por execução (limpa o cookie, loga com a credencial que acabou de funcionar, repete a requisição **sem gastar** uma das tentativas). Um segundo 401: `SESSION_EXPIRED`.
- Contadores `requests` e `logins` entram no resultado.

Exemplo (Python, esqueleto do laço):

```python
def send(self, make_request):
    attempt = 0
    while attempt < self.max_attempts:
        attempt += 1
        self.wait_interval()                      # pausa mínima, com relógio monotônico
        try:
            resp = make_request()
        except (TimeoutError, NetworkError):
            last = "network"
        else:
            if resp.status == 401 and self.has_session:
                if self.relogged:
                    raise SessionExpired()
                self.relogged = True
                self.login()                       # uma vez só
                attempt -= 1                       # a repetição não gasta tentativa
                continue
            if resp.status < 300:
                return resp
            last = f"HTTP {resp.status}"
            if resp.status not in (429, 500, 502, 503, 504):
                break                              # 4xx não se repete
            if retry_after(resp) > 30:
                break
        if attempt < self.max_attempts:
            sleep(2 * attempt)
    raise SourceUnavailable(last)                  # sem corpo, sem URL com token
```

**Por quê**

A pausa existe para não sobrecarregar o servidor da companhia. O relogin único cobre a sessão que expira no meio de uma carga longa sem abrir a porta do captcha.

**Como saber que deu certo**

- Cenário F1 nº 6: a sessão expira depois da 2ª requisição; a coleta termina com `logins = 2`. Com outra invalidação logo em seguida: `SESSION_EXPIRED`.
- Cenário F1 nº 9: 503 na 1ª tentativa e 200 na 2ª; `requests` conta as duas.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Laço de logins | O relogin gasta ou reinicia a contagem | Garanta a flag "já relogou" por execução, não por requisição |
| Execução parada por minutos | Espera de `Retry-After` sem limite | Aplique o corte de 30 s |

**Nota .NET (`HttpClient`)**

Use `CancellationTokenSource.CancelAfter(request_timeout_s)` por tentativa, incluindo a leitura do corpo. `HttpClient.Timeout` não cobre o corpo quando você usa `ResponseHeadersRead` (passo 8). Crie o `HttpClient` uma vez por sincronização (ou use `IHttpClientFactory`) e compartilhe o estado de sessão dentro dela, não entre execuções.

#### Passo 4. Listagem completa e paginada

**Como fazer** (F1, `list_tickets`, passo 2)

1. `GET /sr/count?type=all` devolve `{"count": N}`. É conferência de volume, nunca condição de parada. Se a rota falhar, `reported_count = null` e a coleta continua.
2. Loop: `GET /sr?type=all&fields=<lista>&offset=<n>&limit=<page_size>`, com `fields = title,status,sr_type,problem_type,problem_sub_type,third_level_category,insert_time,update_time,due_date,close_time` (**só essa lista**).
3. Depois de cada página: `offset += len(página)` (o tamanho que veio, não o `limit` pedido).
4. Una por `ticket_id` (como string). Id repetido na mesma página ou entre páginas é desduplicado, sem erro.
5. Pare **só** quando a página vier vazia ou sem nenhum `ticket_id` novo.
6. Resposta que não é array: `LISTING_NOT_A_LIST`. Objeto sem `id` numérico: `TICKET_WITHOUT_ID`. Listagem inteira vazia: `EMPTY_LISTING`.
7. **Nunca envie `update_time` (filtro por data) na listagem.**

**Por quê**

- O filtro por `update_time` não funciona neste tenant (o v1 conferiu na instalação real em 17/11/2026; achado A1 da spec). O app do Caetano o adotou por inferência e pode estar perdendo chamados. A lista é de poucas centenas a poucos milhares de chamados, então ler tudo a cada coleta é barato.
- Página curta não prova o fim: a API pode limitar a página abaixo de `limit` sem avisar.
- Lista vazia é erro: conta sem acesso devolve `[]`. Tratar como "nenhum chamado" apagaria o estoque de abertos.
- `fields` aceita só chaves conhecidas: o tenant respondeu 400 a `fields=type,assigned_group` e a projeções amplas.

**Como saber que deu certo**

Cenário F1 nº 1: 3 chamados, `page_size = 2`: `listed_count = 3`, `reported_count = 3`, `pages_read = 3` (a terceira, vazia, encerra a leitura). Cenário nº 7: lista vazia devolve `EMPTY_LISTING`. Teste de contrato: nenhuma requisição à listagem contém `update_time` na query (cenário nº 3).

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| HTTP 400 na listagem | `fields` com chave desconhecida | Volte à lista do contrato; não "melhore" a projeção |
| `listed_count` menor que `reported_count` | Paginação parou cedo ou ordem instável | Confira a condição de parada; a ordem remota não é garantida, por isso a união por id |
| Chamados antigos "sumindo" | Chamado saiu do grupo ou da janela da API | Esperado: a API traz só abertos e alguns recentes. O histórico vem do painel (Parte E) |

#### Passo 5. Ler `info[]`, datas e fusos

**Como fazer** (F1, "Convenções de `info[]`" e "Datas")

- Transforme `sr.info[]` num mapa `key -> item`. Item sem `key` ou sem `value`, ou chave repetida: `SCHEMA_DUPLICATE_KEY` (resposta malformada, encerra a operação).
- Texto: use `valueCaption` quando preenchido e escalar; senão `value`; senão `null`. Nunca invente (`"Chamado 123"` é proibido; título ausente fica `null`).
- Status: `value` é o id numérico (`status_id`), `valueCaption` o nome (`status_caption`).
- Datas da API (`insert_time`, `update_time`, `due_date`, `close_time`): leia o `value`, epoch em milissegundos UTC. Rejeite booleano, não numérico e valor `<= 0` (vira `null`). **Não** leia a legenda `"19-08-2026 09:00"` desses campos.
- `update_version` = `update_time` em epoch ms **inteiro, sem conversão**. Compare inteiros, nunca strings ISO.
- `opened_on`, `closed_on`, `due_on` = o dia no fuso `America/Sao_Paulo` do instante UTC correspondente.
- Única exceção: `attachments[].fileDate` é texto `dd-MM-yyyy HH:mm` (ou `:ss`) em horário de Brasília; converta para UTC. Outro formato vira `null`.

Exemplo (Python):

```python
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
BRT = ZoneInfo("America/Sao_Paulo")

def ms_to_utc(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        return None
    return datetime.fromtimestamp(v / 1000, timezone.utc)

def caption_to_utc(text):
    if not isinstance(text, str):
        return None
    for fmt in ("%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M"):
        try:
            return datetime.strptime(text.strip(), fmt).replace(tzinfo=BRT).astimezone(timezone.utc)
        except ValueError:
            pass
    return None

def local_day(utc_dt):                      # opened_on, closed_on, due_on
    return utc_dt.astimezone(BRT).date()
```

**Por quê**

Um chamado aberto às 02:30 UTC de 10/11 foi aberto em 09/11 em Brasília (F1, cenário 2). O dia errado desloca prazo, contagem por dia e recorrência. O `update_time` em milissegundos compara sem perda de precisão; convertido para ISO de segundos, duas alterações no mesmo segundo ficam iguais e o detalhe deixa de ser relido.

**Como saber que deu certo**

- `insert_time = 1794277800000` dá `opened_at = 2026-11-10T02:30:00Z` e `opened_on = 2026-11-09`.
- `fileDate = "17-11-2026 09:30"` dá `sent_at = 2026-11-17T12:30:00Z`.
- Teste do v1: `1755524918620` vira `2025-08-18T13:48:38Z`; `"18-08-2025 10:48:38"` vira `2025-08-18T13:48:38Z`; `"data ruim"` vira `null`.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Dia deslocado em 1 | Usou UTC para o dia, ou o fuso do servidor | Converta para `America/Sao_Paulo` explicitamente |
| `sent_at` 3 h atrasado ou adiantado | Tratou `fileDate` como UTC | `fileDate` é Brasília; converta |
| Datas viram `null` em .NET | Cultura do processo (A4 da spec: `en-US` leu `08/11/2021` como 11 de agosto) | `CultureInfo.InvariantCulture` em todo parse |

**Nota .NET (fuso)**

`TimeZoneInfo.FindSystemTimeZoneById("America/Sao_Paulo")` funciona em Linux com `tzdata` instalado. Imagem mínima (Alpine) sem `tzdata` lança `TimeZoneNotFoundException`; instale o pacote ou habilite o ICU. O Brasil não tem horário de verão desde 2019 (UTC-3 fixo), mas use o fuso nomeado: o painel tem dados desde 07/2024 e o código não deve depender de uma constante. Parse de `fileDate`: `DateTime.TryParseExact(text, new[]{"dd-MM-yyyy HH:mm:ss","dd-MM-yyyy HH:mm"}, CultureInfo.InvariantCulture, DateTimeStyles.None, out var d)`, depois `TimeZoneInfo.ConvertTimeToUtc(d, brt)`. Epoch: `DateTimeOffset.FromUnixTimeMilliseconds`.

#### Passo 6. Tipo do registro e `status_bucket`

**Como fazer** (F1, "Mapeamento de status" e "Tipo do registro")

- `record_type`: `sr_type = 1` é `incident`; `10` é `service_request`; outro inteiro é `other`; ausente ou inválido é `unknown`. Se `sr_type` e `type` (quando ambos vierem) divergirem: `unknown`. Não infira o tipo por categoria nem por subcategoria.
- `status_bucket`: normalize a legenda do status (Unicode NFC; `–` e `—` viram `-`; espaços colapsados; maiúsculas) e compare **de forma exata** com a tabela oficial (F1 lista os 11 `OPEN`, os 5 `WAITING`, os 5 `CLOSED`). Qualquer outra coisa, inclusive vazio, é `UNKNOWN`. Sem substring, sem prefixo, sem inferir por id, por `close_time` ou por arquivamento.

Exemplo (Python):

```python
import re, unicodedata
def norm_status(s):
    s = unicodedata.normalize("NFC", s or "")
    s = s.replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", s).strip().upper()
BUCKET = {**{k: "OPEN" for k in OPEN_LIST}, **{k: "WAITING" for k in WAITING_LIST},
          **{k: "CLOSED" for k in CLOSED_LIST}}   # as listas vêm de F1, já normalizadas
def bucket(caption): return BUCKET.get(norm_status(caption), "UNKNOWN")
```

**Por quê**

A tabela é a ADR-0021 do app do Caetano (versão 3 de 16/11/2026). `ENCAMINHADO N1 ENCERRAMENTO` **não** é terminal (é `OPEN`). `ENCERRADO` sozinho não está na tabela e vira `UNKNOWN`. O v1 usava uma regex (`encerrad|fechad|resolvid|cancelad|conclu`) e tratava `ENCERRADO` como encerrado: o resultado muda para esse caption (lacuna 6.5).

**Como saber que deu certo**

Cenário F1 nº 11: `Em Análise N2` é `OPEN`; `ENCAMINHADO  N1  ENCERRAMENTO` (espaço duplo) é `OPEN`; `AGUARDANDO REQUISITANTE – ESSENCIAL` (travessão) é `WAITING`; `CANCELADO EMAIL RULES` é `CLOSED`; `ENCERRADO`, `Aguardando algo novo` e vazio são `UNKNOWN`.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Muitos `UNKNOWN` depois de uma mudança do SysAid | Caption novo | Não "adivinhe": o alerta de vigilância lista os captions novos para revisar o mapa (F1, "Vigilância") |
| Status certo vira `UNKNOWN` | Faltou NFC ou o travessão | Normalize antes de comparar |

**Nota .NET**

`string.Normalize(NormalizationForm.FormC)`, depois `Regex.Replace(s, @"\s+", " ")`, `Trim()` e `ToUpperInvariant()`. Dicionário com `StringComparer.Ordinal` (a normalização já foi feita).

#### Passo 7. Detalhe só do que mudou

**Como fazer** (F1, passo 3 e armadilhas 7, 20)

1. O núcleo passa `known_versions: map<ticket_id, update_version>` com os chamados cuja lista de anexos já foi lida com sucesso.
2. Para cada chamado da listagem, releia o detalhe quando o `ticket_id` não está no mapa ou a versão difere. Os demais saem com `attachments_state = "unchanged"` e `attachments = null`.
3. Detalhe: `GET /sr/{id}?fields=update_time,attachments` (padrão, `detail_level = attachments_only`) ou `GET /sr/{id}` sem `fields` (`full`).
4. Em cada anexo do campo `attachments`: `file_id = fileId` (anexo sem `fileId` é ignorado), `file_name = fileName` (vazio vira o próprio `file_id`), `sent_at = fileDate` convertido.
5. Falha do detalhe de **um** chamado (rede, HTTP de erro, ausência do campo `attachments` com `DETAIL_WITHOUT_ATTACHMENTS_FIELD`): o chamado sai com `attachments_state = "error"` e o erro resumido (até 300 caracteres). Os outros chamados seguem. `details_failed` conta.
6. O núcleo **só** põe no `known_versions` o chamado lido com sucesso. Quem falhou é relido na próxima coleta.

**Por quê**

Sem filtro por data na listagem, o incremental fica no detalhe. A versão é o `update_time`: toda mudança relevante (um anexo novo, por exemplo) o altera. Se o núcleo gravasse a versão de um chamado cujo detalhe falhou, ele ficaria "unchanged" para sempre sem lista de anexos.

**Como saber que deu certo**

- Cenário F1 nº 3: com `known_versions` de 900001 e 900003, só 900002 tem detalhe lido (`details_read = 1`).
- Cenário nº 4: 900001 com `update_time` 1 ms maior volta com `attachments_state = read`.
- Cenário nº 8: detalhe de 900002 com 500 em todas as tentativas: `attachments_state = error`, `details_failed = 1`, a operação não falha.
- Cenário nº 10: detalhe sem `attachments`: `error`.
- Segunda sincronização sem mudança: zero chamadas a `/sr/{id}` e zero downloads.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Detalhe relido toda vez | Versão guardada como string ISO ou truncada | Guarde o epoch ms inteiro (64 bits) |
| Anexo novo nunca aparece | Chamado entrou no `known_versions` apesar de erro | Só grave a versão após `attachments_state = read` |
| HTTP 400 no detalhe | `fields` com chave fora da lista | Use só `update_time,attachments` ou nenhum `fields` |

#### Passo 8. Fila de anexos e limite por sincronização (núcleo)

**Como fazer**

O contrato F1 só define o **download de um anexo**. A fila é do núcleo. Política do v1, que funcionou:

- Estado por anexo (ver "Passo 10"): `present`, `downloaded`, `attempts`, `error`, `path`, `size`, `sha256`, `sent_at`.
- Candidatos: anexos novos (vistos agora, ainda sem registro) e pendentes (`downloaded = false`) de chamados ainda listados; mais os já baixados cujo arquivo sumiu do disco.
- Exclua: chamado que não está mais na listagem; anexo cujo detalhe foi relido e não o contém mais (marcar `present = false`); anexo que já estourou as tentativas (no v1, 5).
- Ordem: **menos tentativas primeiro; dentro disso, o `sent_at` mais recente primeiro.**
- Corte: no máximo `max_anexos` por sincronização (no v1, 300). O que sobra espera a próxima.
- Chamado cujo detalhe falhou nesta coleta não perde os anexos que já tinha: só deixa de marcar ausências (não sabe a lista atual).

Exemplo (pseudocódigo):

```
candidates = []
for att in stored_attachments:
    reread = detail_succeeded(att.ticket_id)
    if att.ticket_id not in listed:                      continue
    if reread and att.file_id not in current[att.ticket_id]: continue   # saiu do chamado
    if not reread and not att.present:                    continue
    missing_file = att.downloaded and not exists(att.path)
    if (att.downloaded and not missing_file) or (not att.downloaded and att.attempts >= MAX_ATTEMPTS):
        continue
    candidates.append(att)
candidates += [new attachments seen now]
candidates.sort(key=sent_at desc); candidates.sort(key=attempts asc)   # estável: tentativas primeiro
queue = candidates[:max_per_sync]
```

**Por quê**

Os primeiros anexos de uma carga inicial podem ser centenas de MiB. Sem limite, uma sincronização pode durar horas e o servidor da companhia vê o robô como abusivo. Priorizar poucas tentativas evita que um anexo quebrado ocupe a fila; priorizar o mais recente entrega primeiro o que o operador quer ler.

**Como saber que deu certo**

Teste do v1: `max_anexos = 1` com 3 anexos: a completude fica 1/3, a lacuna diz "2 anexos aguardando download (até 1 por sincronização)", e depois de 3 sincronizações todos estão baixados. Apagar um arquivo do disco gera exatamente um download na sincronização seguinte.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Anexo quebrado trava a fila | Ordem só por data | Ordene por tentativas primeiro |
| Download repetido sem fim | Arquivo no disco sumiu e o estado diz `downloaded` | Confira `exists(path)` na montagem da fila |

#### Passo 9. Download em streaming

**Como fazer** (F1, `download_attachment`, armadilha 10)

1. `GET {base}/sr/{ticket_id}/attachment/{file_id codificado}`. Codifique o `file_id` como componente de URL inteiro (barra incluída).
2. Abra a resposta **sem ler o corpo** (streaming). Se o `Content-Type` começar por `text/html` (sem diferenciar caixa), é `ATTACHMENT_HTML_RESPONSE`, **mesmo com HTTP 200**. Anexo inexistente ou sem direito responde HTML.
3. Grave em `<destino>.parcial`, no mesmo diretório. A cada bloco: some o tamanho, atualize o SHA-256 e escreva. Se o total passar de `max_bytes` (padrão 524288000, 500 MiB): `ATTACHMENT_TOO_LARGE`.
4. Ao fim, renomeie `.parcial` para o nome final. Em **qualquer** falha, apague o `.parcial`.
5. Devolva `path`, `size_bytes`, `sha256` (hex minúsculo) e `content_type`.
6. Caminho final: `<destination_dir>/<ticket_id>/<file_id seguro>__<file_name seguro>`.
7. Nome seguro: troque cada sequência fora de `[A-Za-z0-9_.-]` por `_`, tire `.` e `_` das pontas, use os últimos 120 caracteres, e caia para `anexo` se ficar vazio.

Exemplo (Python):

```python
def safe_name(name):
    s = re.sub(r"[^A-Za-z0-9_.\-]+", "_", name).strip("._")
    return (s or "anexo")[-120:]

def download(resp, dest, max_bytes):
    if resp.headers.get("content-type", "").lower().startswith("text/html"):
        raise AttachmentHtml()
    tmp = dest.with_name(dest.name + ".parcial")
    h, total = hashlib.sha256(), 0
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "wb") as f:
            for chunk in resp.iter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise AttachmentTooLarge()
                h.update(chunk); f.write(chunk)
        os.replace(tmp, dest)
        return total, h.hexdigest()
    finally:
        tmp.unlink(missing_ok=True)   # depois do replace, o .parcial já não existe
```

**Por quê**

- O HTML disfarçado é a armadilha mais cara: sem a checagem, uma página de erro é gravada como `.zip`, a leitura falha de um jeito confuso e o anexo parece "baixado".
- O nome seguro bloqueia caminho relativo (`../../etc/passwd`) e caracteres de controle vindos do nome do anexo.
- Parcial + rename garante que ninguém lê um arquivo pela metade. O SHA-256 sai do mesmo fluxo, sem reler o disco.

**Como saber que deu certo**

- Cenário F1 nº 14: 41 bytes; `path` termina em `900001/9000010000_-1__NOK_-_Instituicao_Ficticia_-_PF.zip`; o hash bate; nenhum `.parcial` sobra.
- Cenário nº 15: HTML com 200: erro, nada gravado. Nº 16: `max_bytes = 10` e anexo de 41: `ATTACHMENT_TOO_LARGE`, nada sobra.
- Vetores de `nome seguro` (testes do v1): `"NOK_-_Banco_S.A._%28Ficticio%29 - iOS.zip"` dá `NOK_-_Banco_S.A.__28Ficticio_29_-_iOS.zip`; `"../../etc/passwd"` dá `etc_passwd`; `"///"` dá `anexo`.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Arquivo baixado é uma página HTML | Cabeçalho `Content-Type` ignorado | Cheque antes de gravar |
| `.parcial` acumulando | Falha sem limpeza | `finally` que apaga |
| 404 HTML num anexo que a listagem mostra | Anexo removido ou sem direito | Conte a tentativa e registre o erro (passo 10); não repita na mesma sincronização |
| Memória estourando | Corpo lido por inteiro | Leia o fluxo em blocos |

**Nota .NET (download)**

Chame `SendAsync(request, HttpCompletionOption.ResponseHeadersRead, ct)`. Sem isso o `HttpClient` baixa o corpo inteiro em memória (500 MiB) antes de devolver. Leia com `ReadAsStreamAsync` e `IncrementalHash.CreateHash(HashAlgorithmName.SHA256)`; hex minúsculo com `Convert.ToHexStringLower` (.NET 9 em diante). `File.Move(tmp, dest, overwrite: true)` no mesmo volume é atômico. O tipo de conteúdo está em `response.Content.Headers.ContentType?.MediaType`.

**Nota .NET (corpo JSON sem charset)**

Algumas respostas JSON do SysAid podem vir sem `charset` no `Content-Type`, ou com valor estranho. `ReadAsStringAsync` pode lançar `InvalidOperationException` para charset inválido. Leia sempre bytes (`ReadAsStreamAsync` ou `ReadAsByteArrayAsync`) e passe a `JsonDocument.Parse`, que assume UTF-8.

#### Passo 10. Estado por anexo e por chamado

**Como fazer**

O núcleo guarda, no mínimo, o que o v1 guardava (migração 0008):

| Entidade | Campos |
|---|---|
| chamado | `id`, `title`, `status_caption`, `status_id`, `record_type`, `category`, `subcategory`, `third_level`, `opened_at`, `updated_at`, `update_version` (inteiro), `due_at`, `closed_at`, `visible`, `attachments_read` (0/1), `error`, `created_at`, `updated_at` |
| anexo | `ticket_id`, `file_id` (único com o ticket), `name`, `sent_at`, `path` (relativo), `size`, `sha256`, `downloaded`, `downloaded_at`, `attempts`, `error`, `present` |

Transições:

- Download ok: `downloaded = true`, grava `path/size/sha256`, `attempts += 1`, `error = null`.
- Download com falha: `attempts += 1`, `error = <texto resumido, até 300 caracteres>`.
- Chamado relido e anexo ausente da lista nova: `present = false`.
- Estado de leitura do chamado para a tela: `lido` (lista e todos os anexos baixados), `aguardando` (lista não lida ou anexo pendente) e `erro` (lista com erro, ou anexo que estourou as tentativas).

**Por quê**

`attempts` com teto impede martelar um anexo morto. `present` preserva o histórico de um anexo que o Service Desk removeu. `attachments_read` distingue "chamado sem anexo" (lista lida, vazia) de "ainda não sei" (lista não lida): essa diferença define a pendência "chamado sem log" (passo 17).

**Como saber que deu certo**

Teste do v1: anexo com 404 permanente; depois de `5 + 1` sincronizações, `attempts = 5`, o `error` guarda `HTTP 404`, a lacuna lista o anexo, e a completude mostra 2 de 3.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Chamado "sem anexo" que na verdade não foi lido | `attachments_read` ausente | Nunca deduza "sem anexo" de lista vazia sem `attachments_state = read` |

#### Passo 11. Chamado encerrado, sumido e repetido

**Como fazer**

- **Encerrado:** continua na listagem (a API traz abertos e alguns recentes). O `status_bucket = CLOSED` e o `closed_at` chegam sem interpretação; quem decide o que fazer é o núcleo (guia 06). Continue baixando anexos pendentes dele: o log pode ser pedido ainda no encerramento.
- **Sumido da listagem:** marque `visible = false`; não apague o chamado nem os anexos. Anexos pendentes dele saem da fila.
- **Reabertura:** o `update_version` muda e o detalhe é relido; `reopen_count` só vem com `detail_level = full` na API (no painel vem sempre).
- **Mesmo `ticket_id` duas vezes na listagem:** desduplicado.

**Por quê**

O contrato promete só "o que o usuário enxerga" e "abertos e alguns recentes" (F1, armadilha 12). Sumir da lista não é o mesmo que ter sido encerrado: pode ter saído do grupo. Por isso a conferência com o painel existe (passo 26).

**Como saber que deu certo**

Teste: remova um chamado da fonte simulada; ele fica `visible = false`, os anexos continuam em disco e nenhuma exceção ocorre.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Queda de mais de 20% entre duas coletas | Perda de acesso, janela mudou ou grupo mudou | Alerta de vigilância (F1); investigue antes de aceitar |

### Parte B. Escolher o leitor e ler os anexos

#### Passo 12. Categorias: qual leitor lê qual chamado

**Como fazer** (F1 armadilha 9; F2, F3, F4)

- Monte o caminho `categoria / subcategoria [/ terceiro nível]` com os três campos, ignorando os vazios.
- Normalize: separe por `/`, colapse espaços de cada parte, ignore maiúsculas, junte com ` / `.
- Casa quando o caminho é igual ao prefixo ou começa por `prefixo + " / "` (prefixo por **segmento**, não por texto).

| Leitor | Prefixos de categoria (comparados como acima) |
|---|---|
| FVP (`read_fvp_log`) | `Conformidade / Ferramenta de Validação em Produção` |
| MQD (`read_mqd_report`) | `Incidentes / Motor de Qualidade de Dados` |
| PCM (`read_ticket_csv`) | `Incidentes / Plataforma de Coleta de Métricas` e `Notificação / Plataforma de Coleta de Métricas` |

`Solicitação de Informações` da PCM **não** é lida: é pergunta, não não conformidade (F4).

Exemplo (Python):

```python
def norm_cat(text):
    return " / ".join(" ".join(p.split()).casefold() for p in text.split("/") if p.strip())

def in_category(t, prefixes):
    path = norm_cat(" / ".join(p for p in (t.category, t.subcategory, t.third_level) if p))
    return any(path == x or path.startswith(x + " / ") for x in prefixes)
```

**Por quê**

A categoria é o único sinal confiável do assunto; o tipo (`incident`) não separa FVP de MQD. Prefixo por segmento evita que `Incidentes / Motor` case com `Incidentes / Motor de Qualidade de Dados 2`.

**Como saber que deu certo**

Teste: chamado com `Conformidade / Ferramenta de Validação em Produção / FVP Manual` casa com FVP; `conformidade/ferramenta de validação em produção` (sem espaços e em minúsculas) também; `Conformidade / Ferramenta` (prefixo parcial do segundo segmento) não.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Chamado MQD lido como FVP | Comparação por substring | Compare por segmento |
| Chamado de categoria nova sem leitor | Mapa de categorias fechado | Mude o contrato (fontes são um catálogo fechado, D2); não improvise |

Quem decide o que fazer com o chamado (incidente, problema, triagem) é do guia 06.

#### Passo 13. Escolher o log da FVP entre os anexos

**Como fazer** (F2, "Como escolher o log entre os anexos")

1. Ordene os anexos do chamado do mais recente (`sent_at`) para o mais antigo (empate: o de maior posição).
2. Considere só nomes com extensão `.zip`, `.json`, `.html` ou `.htm` (sem diferenciar caixa).
3. Para cada um, em ordem:
   - não baixado: pare e devolva "aguardando" (não pule para um anexo mais antigo);
   - baixado: chame `read_fvp_log`. Se `has_log = true`, esse é o log do chamado e a busca termina;
   - `has_log = false`: continue com o próximo mais antigo;
   - erro de leitura: registre o erro no chamado.
4. Nenhum anexo deu log, a lista de anexos foi lida e todos os candidatos foram lidos: "chamado sem log" (passo 17).

**Por quê**

O chamado nasce de um NOK: o anexo da FVP é sempre de uma execução reprovada. Reenvios e retestes geram vários zips; o mais recente com log é o estado atual. Pular um anexo ainda não baixado e ler o anterior entregaria um log velho como se fosse o atual.

**Como saber que deu certo**

Teste: chamado com dois zips (um antigo com log, um novo só com prints): o resultado é o log do antigo. Chamado com o zip novo ainda não baixado: "aguardando", sem leitura.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Log velho aparece como atual | Pulou anexo "aguardando" | Pare na primeira pendência |
| Zip só de prints derruba a leitura | Erro em vez de `has_log = false` | `has_log = false` é resultado normal |

#### Passo 14. Ler o zip, o JSON e o HTML da FVP

A forma do log e a saída (`fvp_log_result`, `fvp_execution`, `fvp_test`) estão em F2; não vou repeti-las. Siga F2, "Regras de leitura" (1 a 11) como lista de verificação. O que cada passo ensina:

**Como fazer**

1. **Abrir o arquivo.** `.zip`: abra como zip, **sem extrair nada para o disco**. `.json` ou `.html`: leia os bytes.
2. **Proteções do zip.**
   - Ignore diretórios. Nunca use o nome do membro como caminho de gravação (nada é gravado).
   - Limite por membro: 200 MiB **descompactados**. Não confie no tamanho declarado no cabeçalho: leia com um contador de bytes que aborta ao passar do limite (`MEMBER_TOO_LARGE`).
   - Recomendado (não está no contrato, ver lacuna 6.15): limite no número de membros e no total descompactado.
   - Zip inválido: `ZIP_INVALID`.
3. **Escolher os membros.** Leia todo `.json` (extensão sem diferenciar caixa) que seja log (objeto com `results` lista **e** `testInfo` objeto). `.json` de outro formato é ignorado em silêncio. `.json.sig` termina em `.sig` e nem entra. Só se **nenhum** JSON deu log, leia os `.html`/`.htm` que contenham os textos `log-entry-title` e `log-src`.
4. **Decodificar.** UTF-8 (com ou sem BOM); se falhar, Latin-1.
5. **JSON inválido.** O erro vai para `read_errors`; só vira `LOG_UNREADABLE` se nada foi lido. JSON quebrado com HTML válido lê pelo HTML.
6. **Ordenar.** Se **todas** as entradas têm `time` numérico, ordene por `time` (estável). Senão, mantenha a ordem do arquivo. `sequence` é a posição depois disso, entre **todas** as entradas, inclusive as de requisição. `time` é só ordem: a unidade não está confirmada (F2, item 8 de "Para validar").
7. **Rota.** Percorra as entradas: `request_uri` começando por `http://` ou `https://` atualiza "a última requisição" (método e URL), **antes** de olhar o `result` da mesma entrada. `urn:...` não atualiza. Entrada sem `result` não gera linha.
8. **Linhas.** Para cada entrada com `result`: maiúsculas; fora da lista (`SUCCESS`, `FAILURE`, `WARNING`, `INFO`, `REVIEW`, `SKIPPED`, `INTERRUPTED`, `FINISHED`) vira `UNRECOGNIZED` com `raw_result`, soma em `not_understood_count` e gera o aviso do F2. Entrada que não é objeto: aviso, sem linha.
9. **Resultado da execução.** `testInfo.result` em `PASSED`, `FAILED`, `WARNING`, `REVIEW` vale. Senão: `INTERRUPTED` se `testInfo.status = INTERRUPTED`; senão `UNKNOWN`. Valor não vazio, diferente de `UNKNOWN`: aviso `Resultado da execução desconhecido: '<valor>'`.
10. **Contagens.** `checks_total` = linhas em `SUCCESS/FAILURE/WARNING/REVIEW` (inclusive o resumo `CheckAmountOfFailures`); `checks_passed` = as `SUCCESS`.
11. **Vários logs.** Cada JSON-log é uma execução; `overall_result` é o pior na ordem `FAILED, INTERRUPTED, UNKNOWN, REVIEW, WARNING, PASSED`.
12. **HTML (zip antigo).** Cada `div.log-item` é uma entrada; `span` com a primeira classe `result-<valor>` dá o resultado; `div.log-src` é o `src`; `div.log-msg` é o `msg`; pares `td.more-key` + `pre` são as chaves extras (`request_uri`, `request_method`, `obtained status`). O nome do teste é o `td` depois do `th` "Test Name". `testStatus-<v>` e `testResult-<v>` dão o status e o resultado. O HTML não traz `time` nem `started_at`. Use um parser de HTML de verdade, não regex.

**Por quê**

- O log lista **tudo o que foi verificado**, não só as falhas: uma execução `FAILED` tem linhas `SUCCESS`. Medir aderência por linha dá mais de 99% mesmo com falha. Por isso o contrato devolve o resultado **por execução** e o núcleo mede por execução (F2, armadilha 1).
- Execução interrompida vem **sem** `testInfo.result`; sem a regra do passo 9 ela sumiria como "sem resultado".
- A rota é a da última requisição, não a da falha: o log não amarra a verificação à rota, é uma aproximação conferida.
- Zip com `.json` e `.html` do mesmo log não pode virar duas execuções: o HTML só entra quando nenhum JSON deu log.

**Como saber que deu certo**

Use a massa `LOG_REPROVADO` do F2 e os cenários 1 a 12, 16 a 19. Os números que não podem errar: `checks_total = 5`, `checks_passed = 1`, `not_understood_count = 1`, `tests` com 9 linhas e `sequence` 0, 1, 3, 4, 5, 7, 8, 9, 10; o HTML do cenário 5 dá o mesmo resultado do JSON, com `started_at = null`.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Rota errada na falha | Atualizou a rota depois do `result`, ou usou `urn:` | Ordem do passo 7 |
| `LOG_UNREADABLE` com HTML válido no zip | Ordem errada: HTML só depois de nenhum JSON dar log, mas o erro do JSON só aparece se nada foi lido | Siga o passo 5 |
| Contagens diferentes do esperado | Contou `INFO`/`FINISHED` como verificação | Só as quatro de verificação |
| `not_understood_count > 0` em produção | Formato novo | Alerta, não reprova a coleta (F2, "Vigilância") |

**Nota .NET (`ZipArchive`)**

`using var zip = new ZipArchive(stream, ZipArchiveMode.Read)`. `InvalidDataException` vira `ZIP_INVALID`. `entry.Length` é o tamanho declarado: use-o só como pré-filtro e conte os bytes ao ler do `entry.Open()`. `entry.FullName` termina em `/` nos diretórios. O encoding do nome do membro só importa para a extensão, e a extensão é ASCII. Leia em `MemoryStream` limitado, não em `byte[]` do tamanho declarado.

**Nota .NET (encoding)**

`new UTF8Encoding(false, throwOnInvalidBytes: true).GetString(bytes)`; no `catch (DecoderFallbackException)`, `Encoding.Latin1.GetString(bytes)`. O .NET **não remove o BOM** em `GetString`: se `bytes` começam por `EF BB BF`, pule os 3 bytes antes (o Python `utf-8-sig` faz isso sozinho). Esquecer isso deixa `﻿` colado no nome da primeira coluna do CSV e o `ID` do MQD "some".

#### Passo 15. Rota, mascaramento e assinatura do erro

As regras exatas (tabela de mascaramento, os 8 passos da assinatura, a normalização da rota) estão em F2, "Semântica e armadilhas conhecidas" (regras de leitura 3, "Privacidade e mascaramento", "Assinatura do erro"). F3 e F4 reusam as mesmas funções. **Implemente uma vez só e use nos três leitores.**

**Como fazer**

Monte três funções puras e teste cada uma sozinha:

1. `route_from_url(url, method?) -> (route, api_family)`: caminho sem host nem query; se tem `/open-banking/`, descarte até ele; cada segmento (decodificado de `%xx`) vira `{id}` se for só dígitos, ou começar por `urn:`, ou contiver UUID, ou tiver 12 ou mais caracteres com pelo menos um dígito; método em maiúsculas na frente; passa pelo `clean` de 200 caracteres.
2. `clean(text, limit, strip_validator_version=False)`: na ordem, e-mail; URN; UUID; CPF/CNPJ com pontuação; segmento de caminho longo com dígito; 6 ou mais dígitos; versão do validador (opcional); colapsar espaços; `|` vira `/`; truncar.
3. `signature(test, message)`: `"<test>: <message>"` (com `"verificação desconhecida"` e `"sem mensagem"` nos vazios) passando pelos 8 passos do F2.

Exemplo (Python, os padrões exatos do v1; o contrato F2 acrescenta o CPF/CNPJ sem pontuação e o JWT na mensagem):

```python
RE_URN   = re.compile(r"\burn:[^\s'\"/,;)\]}]+", re.I)
RE_UUID  = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
RE_DOC   = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b|\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b")
RE_TOKEN = re.compile(r"(?<=/)(?=[\w-]*\d)[\w-]{12,}")
RE_DIGITS= re.compile(r"\d{6,}")
RE_VER   = re.compile(r"V\d+(?:n\d+)*(?=OASValidator)|(?<=OASValidator)V\d+(?:n\d+)*")
RE_URL   = re.compile(r"https?://[^\s'\"<>]+")
RE_HOST  = re.compile(r"\b(?:[a-z0-9-]+\.)+(?:com|org|net|gov|io)(?:\.br)?\b", re.I)
RE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")      # troca: [e-mail removido]
```

**Por quê**

- A mesma falha em marcas, módulos e versões de suíte diferentes precisa gerar a **mesma** assinatura: é a chave que o núcleo usa para agrupar (`GetAccountsBalancesOASValidatorV2n4` e `...V2n5` viram `...OASValidator`).
- A **ordem** importa: o e-mail é mascarado antes do host (senão `[A-Za-z0-9-]+\.com` come o domínio do e-mail), a URL vira rota antes dos dígitos, e UUID/URN antes de `\d{6,}`.
- O log tem dado pessoal. `request_headers`, `request_body`, respostas, tokens, `testInfo.owner`, `testInfo.description`, `testInfo.config.resource` e o `server` inteiro (da `discoveryUrl` só sai a **marca**: o segmento antes de `.well-known`, em minúsculas, até 40 caracteres) **nunca** vão para a saída.

**Como saber que deu certo**

- F2 cenário 1: linha 4 com `error_signature = "GetAccountTransactionsOASValidator: Field 'codeISPB' is required when field 'partieCnpjCpf' is present"`; linha 5 com `message = "Documento <documento> de [e-mail removido] não confere"`.
- F2 cenário 11: `message = "Call to protected resource /customers/v2/personal/identifications failed - <host>: System error"` (URL virou rota, host virou `<host>`).
- F2 cenário 12: a saída serializada **não contém** `Bearer`, `eyJ`, `12345678909`, `123.456.789-09`, `pessoa.ficticia`, `usuario-ficticio` nem `consentUrl`. Este teste serializa a saída inteira e procura as strings.
- Teste do v1: `/accounts/v2/accounts/<uuid>?x=1` com `GET` vira `GET /accounts/v2/accounts/{id}`; família `accounts`.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Assinaturas diferentes para a mesma falha | Ordem dos passos trocada, ou versão do validador mantida | Siga a ordem do F2 |
| `{id}` em segmento que não é id (`transactions`) | Regra de 12 caracteres sem exigir dígito | Exija ao menos um dígito |
| CPF sem pontuação passa | Regra só com pontuação | O contrato F2 manda `\b\d{11}\b` e `\b\d{14}\b` também |
| `message` ainda tem URL | Substituição de URL depois do host | URL antes de host |

**Nota .NET (regex)**

`System.Text.RegularExpressions` aceita os padrões acima (inclusive lookbehind). `\d`, `\w` e `\b` do .NET e do Python 3 em `str` são Unicode por padrão; mantenha `RegexOptions.None` nos dois lados para dar o mesmo resultado. Use `RegexOptions.IgnoreCase` onde o Python usa `re.I`. Para o corte de espaços do Python (`" ".join(s.split())`), use `Regex.Replace(s.Trim(), @"\s+", " ")`. Defina `matchTimeout` nos regex que correm sobre texto vindo de fora, para evitar custo explosivo em entrada hostil.

#### Passo 16. Log por link (desde 19/10/2026): expira e vai para o E1

**Como fazer** (F2, "Link" e armadilhas 9 e 10; E1)

1. Desde 19/10/2026 (Informa nº 964, de 02/10/2026) o log não vem mais como anexo: vem um **link**, válido por **15 dias corridos** a partir da data da descrição ou da nota do chamado que o traz. Só a instituição notificada acessa.
2. Baixar o conteúdo do link exige login interativo no diretório (TOTP, aceite de termos): **não é tarefa desta implementação** (F2, item 4 de "Para validar"). O fluxo é manual: o operador baixa pelo link e entrega o arquivo ao sistema.
3. Ao receber o arquivo, chame `read_fvp_log` com `origin = {kind: link, ticket_id, source_url, downloaded_at, link_issued_at}`. `source_url` e `downloaded_at` são obrigatórios; sem eles, `ORIGIN_INVALID`.
4. A saída traz `evidence.content_sha256` (hash de **todos os bytes do arquivo, sem descompactar**), `must_store = true` e `link_valid_until = link_issued_at + 15 dias`.
5. O **núcleo** então chama `E1.put(bytes)` e confere que o `sha256` devolvido é igual a `content_sha256`. Guarda no banco só a referência: chamado, hash, data e hora do download, link de origem e data de expiração.
6. Se `downloaded_at` é posterior a `link_valid_until`, a leitura **não falha**: ela acrescenta o aviso `Download depois da validade do link (<data>)` aos `warnings` da primeira execução.
7. Retenção (D9): o log fica enquanto o chamado está aberto e por 12 meses depois do encerramento. O núcleo só chama `E1.expire(sha256, data)` quando o chamado fecha, com a data do fechamento mais 12 meses, no fuso de Brasília. Como o hash é do **conteúdo**, dois chamados com o mesmo log compartilham o objeto: use a data **mais tardia** entre todos os chamados que o referenciam. A data só anda para a frente (`expiry_cannot_shorten`). Chamado reaberto: estenda a data; se o objeto já venceu (`content_expired`), registre "evidência expirada", não falhe.

**Por quê**

O link expira em 15 dias e o log serve de prova para contestar o Service Desk (D8). Depois do vencimento nem o Service Desk tem o arquivo. O `source_url` pode conter a credencial do acesso: **trate como segredo** (nunca em log nem em tela). O E1 é só conteúdo opaco; ele não sabe de chamado.

**Como saber que deu certo**

F2 cenários 13 a 15; E1 cenários 1, 2, 8, 9, 13 e 14. Teste de integração: `read_fvp_log` com `kind = link` devolve `must_store = true`; `E1.put` do mesmo arquivo devolve o mesmo hash; segundo `put` devolve `already_existed = true`.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Hash do `put` diferente de `content_sha256` | Gravou conteúdo diferente do lido (descompactou, normalizou) | Grave os bytes originais |
| `content_expired` no `get` de um chamado reaberto | Objeto venceu antes da reabertura | Registrar "evidência expirada" |
| Chamados FVP novos sem log depois de 19/10/2026 | Esperado: o log vem por link | Pendência "chamado sem log" cresce; alerta por aumento, não por nível |

#### Passo 17. "Chamado sem log" como pendência

**Como fazer**

Para um chamado de categoria FVP (e, de forma análoga, MQD e PCM), classifique a leitura em uma de quatro situações, nesta ordem:

| Situação | Condição |
|---|---|
| `aguardando` | A lista de anexos não foi lida (`attachments_state = error` ou ainda não lida), ou há candidato não baixado |
| `erro` | A lista foi lida e a leitura do anexo falhou (ou o download estourou as tentativas) |
| `lido` | Algum anexo deu `has_log = true` (FVP), há `endpointDetails.csv` (MQD) ou CSV legível (PCM) |
| `sem_log` | A lista foi lida, todos os candidatos foram baixados e lidos, e nenhum trouxe log |

`sem_log` não é erro: é um fato do chamado ("chamado sem log"). A decisão de abrir incidente a triar é do núcleo (guia 06).

**Por quê**

Depois de 19/10/2026 é **esperado** ter chamado FVP sem anexo-log (o log vem por link, e o upload é manual). Misturar `aguardando` com `sem_log` faria o painel acusar "sem log" antes de o download terminar; misturar `sem_log` com `erro` esconderia o problema real do anexo quebrado.

**Como saber que deu certo**

Teste do v1: chamado aberto com lista lida e sem anexo de log: `sem_log`. Chega o zip com log: sai de `sem_log` e passa a `lido`. Anexo ainda por baixar: `aguardando`, **sem** `sem_log`.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Todo chamado novo aparece como sem log por alguns minutos | Detalhe lido, anexo ainda na fila | `aguardando` |

#### Passo 18. Ler os CSVs do MQD

Forma e saída: F3. Aqui o caminho.

**Como fazer** (F3, `read_mqd_report`)

1. **Escolher os arquivos.** Entre os anexos do chamado: o **detalhe** é o mais recente (maior `sent_at`; empate: o último da lista) cujo nome, sem diferenciar caixa, começa por `endpointdetails` e termina em `.csv`; o de **endpoints** é o mais recente que começa por `endpoints` e termina em `.csv`. `xFapiList.csv` e o resto são ignorados.
2. Sem arquivo de detalhe: `has_report = false`, listas vazias, **sem erro**. O chamado ainda não tem relatório.
3. **Decodificar.** UTF-8 com ou sem BOM; senão Latin-1.
4. **Delimitador.** `;` se o cabeçalho tem mais `;` do que `,`; senão `,`.
5. **Colunas.** Nomes em minúsculas, sem espaços nas pontas, em qualquer ordem. Falta de `ID`, `Field` ou `Error` no detalhe: `DETAILS_MISSING_COLUMN` com a mensagem `endpointDetails.csv sem a coluna <nome>`.
6. **Juntar.** O endpoint dono de uma linha do detalhe é o `ID` sem o último `-<n>` (`EP-0-1` é do `EP-0`; corte no último hífen), comparado por **igualdade exata** com o `ID` de `endpoints.csv`.
7. **Números.** Remova `.` e `,` e converta para inteiro (`1.000` e `1,000` valem 1000). `TotalErrors` ausente ou vazio no detalhe vale `1`.
8. **Rota.** A do `endpoints.csv`, normalizada como a da FVP (passo 15). Endpoint não encontrado: `"(endpoint não identificado)"`.
9. **Campo, erro e assinatura.** Mascare `field` e `error` com o mascaramento de pessoa do passo 15; `error_text = "<field>: <error>"` (só um deles se o outro é vazio, até 300 caracteres); `error_signature` pelos 8 passos do F2 **sem** o passo 7 (versão do validador não se aplica).
10. **Avisos** (todos contam em `not_understood_count`; só os 20 primeiros vão em `warnings`): `endpoints.csv ausente`; `endpoints.csv sem as colunas ID e Endpoint`; `Linha <n> sem campo e sem erro, ignorada`; `Linha <n>: ID <id> não consta em endpoints.csv`. Linha 1 é o cabeçalho.

Exemplo (Python, cabeçalho e delimitador):

```python
def decode(b):
    try:    return b.decode("utf-8-sig")
    except UnicodeDecodeError: return b.decode("latin-1")

def read_csv(content):
    text = decode(content)
    head = text.split("\n", 1)[0]
    delim = ";" if head.count(";") > head.count(",") else ","
    rows = csv.DictReader(io.StringIO(text), delimiter=delim)
    cols = {(c or "").strip().casefold() for c in rows.fieldnames or ()}
    data = [{(k or "").strip().casefold(): v.strip() for k, v in r.items()
             if k is not None and isinstance(v, str)} for r in rows]
    return data, cols
```

**Por quê**

- O MQD abre **um chamado por família de API por semana**, com três CSVs separados (não vêm num zip).
- `endpoints.csv` lista **só endpoints com erro**: não é inventário de rotas e não permite calcular taxa por rota (F3, item 5).
- Com `1.000` o parser "inglês" lê 1,0. Aqui o ponto é milhar.
- O novo anexo de detalhe substitui o anterior no mesmo chamado; por isso o núcleo precisa guardar cada semana (D7, F3 item 7) antes de ler a seguinte.

**Como saber que deu certo**

F3, cenários 1 a 13. Os decisivos: nº 2 (a massa com `;`, BOM, colunas fora de ordem e cabeçalho em minúsculas dá saída idêntica à do nº 1); nº 9 (dois `endpointDetails.csv`: vale o mais recente); nº 12 (a rota `https://.../open-banking/accounts/v2/accounts/<uuid>/transactions?page=1` vira `/accounts/v2/accounts/{id}/transactions`); nº 10 (e-mail e CPF mascarados na saída).

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Todas as linhas com "(endpoint não identificado)" | BOM não removido no `ID`, ou corte do hífen errado | Remova o BOM (nota do passo 14); `rsplit("-", 1)[0]` |
| Total de erros dez vezes maior | Ponto lido como decimal | Remova `.` e `,` antes de converter |
| `DETAILS_MISSING_COLUMN` num arquivo bom | Cabeçalho com aspas, BOM ou espaços | Normalize os nomes das colunas |

**Nota .NET (CSV)**

Use um leitor de CSV que trate campos entre aspas com vírgula e quebra de linha (por exemplo, `CsvHelper`) em vez de `Split(',')`. Configure o delimitador pela regra do cabeçalho acima e tolere cabeçalho duplicado (a última coluna vence). Cuidado com `int.Parse` e a cultura: use `CultureInfo.InvariantCulture` e remova `.` e `,` antes.

#### Passo 19. Ler os CSVs da PCM de chamado

Forma e saída: F4, operação 2 (`read_ticket_csv`); o painel da PCM não é deste guia.

**Como fazer**

1. Entrada: os bytes do CSV e o título do chamado. Só chamados das categorias da PCM do passo 12.
2. Decodifique e detecte o delimitador como no passo 18; colunas em minúsculas, sem espaços; valores sem espaços nas pontas.
3. **Detecte o formato pelas colunas, nesta ordem; o primeiro que casar vale** (tabela do F4): `sla_d1` (`perc_sla`), `sla_d7` (`percentual_sla_endpoint_metodo`, e não `perc_sla`), `pairing_counts`, `payment_criticals` (coluna que começa por `critica_`), `data_quality` (`endpoint` e `message`), `inconsistent_report` (`endpoint_reportada`), `discarded_reports` (`data_descartado`), `pairing_evidence_request` (`status de pareamento`), `empty_fields` (`endpoint` e coluna que termina em `_status`).
4. Nenhum casou: `unknown_format`, com o texto exato do F4 (colunas ordenadas, sem vazias; `nenhuma` se não há). Coluna obrigatória faltando: `missing_column`.
5. **SLA do título manda sobre a coluna.** Regex (sem diferenciar caixa) `SLA\s*(\d+(?:[.,]\d+)?)\s*%\s*\(\s*D\s*\+\s*(\d+)\s*\)`: o grupo 2 vale `1` ou `7` (outro D+n é ignorado e vale a coluna); o grupo 1 é a meta. Sem meta no título, vale `targets` (padrão d1 = 95, d7 = 99).
6. Percentual de SLA fica **como veio** (`98.5` é 98,5%), com o **menor** valor por `(indicador, rota, data)`.
7. Rota pelo passo 15, com `endpoint` e `httpmethod` (`método` no formato de evidência). Colunas de participante (`org_*`, `nome_*`, `orgid`, `organisationname`, `fapi_ids`, `evidencias_*`, `x-fapi-interaction-id`, `paymentid`) **nunca** entram na saída: leia só as colunas listadas por formato.
8. Cada linha vira um `finding` do tipo do formato, ou conta em `rows_not_understood` com um aviso `Linha <n>: ...` (cabeçalho = linha 1; até 20 avisos).

**Por quê**

A PCM recebe reportes de chamadas de API; os CSVs de chamado trazem SLA, pareamento, críticas e qualidade por rota. O formato só se reconhece pelas colunas, e a ordem das regras resolve o conflito (CSV com `perc_sla` e `percentual_sla_endpoint_metodo` vale `perc_sla`).

**Como saber que deu certo**

F4, cenários da operação 2 (conformidade) e o teste do v1: título `... – SLA 99% (D+7) – 03/11/2026` dá `indicator = d7` e meta 99; CSV com formato inventado dá `unknown_format` listando as colunas; nenhum texto de saída contém os valores fictícios de participante da massa.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| CSV de SLA lido como `data_quality` | Ordem de detecção trocada | Siga a ordem da tabela |
| Percentual fora da escala | Aplicou escala do painel (fração) ao CSV de chamado | No CSV de chamado o percentual vem "como veio" |
| Vazou nome de instituição | Copiou a linha inteira | Lista fechada de colunas lidas |

### Parte C. Texto e pessoas

#### Passo 20. `text_policy`: o que fazer com texto livre e pessoas

**Como fazer** (F1, "Política de texto")

Todo `ticket` carrega a política em uso: `full`, `redacted` (padrão) ou `none`. A política vale para `title`, `description`, `solution`, `notes[*]`, `monitored_items[*].justification`, `custom_fields`, `people` e `api_fields[*].value`.

| Valor | Efeito |
|---|---|
| `full` | Texto como veio (com quebras de linha); `people` e `notes[].author` preenchidos |
| `redacted` | Texto passa pelo redator; `people` e `author` são `null` |
| `none` | `title`, `description`, `solution`, `notes`, `justification` e `custom_fields` vazios; `people` e `author` `null` |

O redator `redacted` aplica, na ordem (F1):

1. `authorization|cookie|set-cookie` seguido de `:` ou `=` e o resto da linha: `[SECRET REDACTED]`.
2. `password|senha|JSESSIONID|access_token|refresh_token|client_secret|token|consent_id|account_id|cpf|conta|agencia|agência|pix` seguido de `:` ou `=` e o valor: `[REDACTED]`.
3. CPF com ou sem pontuação: `[CPF REDACTED]`.
4. E-mail: `[EMAIL REDACTED]`.
5. URL `http(s)://...`: `[URL REDACTED]`.
6. Querystring `?...` solta: `?[REDACTED]`.
7. JWT (`eyJ...` com dois pontos): `[TOKEN REDACTED]`.

**Por quê**

A decisão sobre guardar o texto completo está aberta (spec, "Para validar", 4º item; F1, item 1). O v1 grava o texto completo (#54, porque roda dentro do Dream Bank); o app do Caetano sempre redige. O contrato oferece a política e escolhe `redacted` como padrão. **Não decida isto no código**: leia a política da configuração por ambiente.

**Como saber que deu certo**

F1, cenário 13: com `description = "Contato pessoa.ficticia@exemplo.com.br, CPF 123.456.789-09, ver https://x.exemplo.test/y?t=1"`, `redacted` dá `"Contato [EMAIL REDACTED], CPF [CPF REDACTED], ver [URL REDACTED]"` e `notes[0].author = null`; `none` dá `description = null`, `notes = []`; `full` devolve tudo. Cenário 21 (histórico): `full` traz `people.requester`; `redacted` e `none` trazem `people = null`.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Título aparece mascarado ou nulo "sem motivo" | Política padrão (`redacted`/`none`) | Configure `full` no ambiente onde o uso é liberado |
| Segredo no texto passa | Regra 1 ou 2 só no começo da linha | Aplique cada regra em todo o texto |
| Quebras de linha somem | Colapsou espaços em `description` e `solution` | Nesses dois campos preserve `\n` (passo 24) |

Os padrões exatos (regex) do redator **não estão escritos** no contrato, só a descrição (lacuna 6.18). Implemente a partir da descrição e teste com os cenários.

#### Passo 21. Sentinelas e colunas personalizadas (só `detail_level = full`)

**Como fazer** (F1, "Valor ausente" e "Colunas personalizadas")

- Depois de `trim`, `""`, `"0"`, `"UNKNOWN"`, `"N/A"` e `"NULL"` (sem diferenciar caixa) são **ausência** nos campos tipados (`api_fields`, `fvp_test_module`, `requesting_institution`, `claim_validity`, `error_type`, `monitored_items`, `product_feature`). Em `custom_fields` o texto bruto é preservado.
- `CustomColumn150sr` (itens monitorados): linhas separadas por `\n`, cada uma `item---data---justificativa`. Ignore linhas vazias; no máximo 10; texto bruto até 4000 caracteres (senão `null`); linha com `item` ausente, com mais de 300 caracteres ou com caracteres de controle é ignorada; coluna com mais de 600 caracteres vira `null`.
- `api_fields`: reconheça pelo `keyCaption`, sem acento, sem maiúsculas, sem `:` e `*`, com espaços colapsados, contra a lista do F1.

**Por quê / aviso**

O v1 **nunca verificou** esses campos no tenant (F1, item 9). Os nomes vêm do app do Caetano. Mantenha `detail_level = attachments_only` como padrão e só ative `full` com uma resposta real anonimizada na homologação. Até lá, o texto do chamado vem do histórico (Parte E).

**Como saber que deu certo**

F1, cenário 12 (`monitored_items` com duas linhas, `api_fields` sem o `"0"`, `custom_fields` com o bruto).

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| `"0"` aparece como nome de API | Sentinela não tratada | Aplique a regra |
| `monitored_items` nulo com dado | Linha com `---` faltando ou item vazio | Siga as regras de descarte; é por design |

#### Passo 22. Nenhum segredo e nenhum dado pessoal em lugar nenhum

**Como fazer**

Escreva **um teste de vazamento** por camada:

- Login recusado: serialize a mensagem de erro, o log capturado e todas as tabelas do banco e procure o usuário e a senha fictícios (F1, cenário 5; teste do v1).
- Leitor de log: serialize a saída inteira e procure CPF, e-mail, `Bearer`, `eyJ`, `owner` e `consentUrl` fictícios (F2, cenário 12).
- Erro com corpo: nunca inclua o corpo da resposta, a URL com token ou o `source_url` do link nas mensagens.

**Por quê**

O v1 só grava rota, verificação e mensagem mascaradas; requisições, respostas, tokens e dados do cliente de teste ficam só no arquivo. Esse limite se perde com facilidade num `ToString()` de exceção.

**Como saber que deu certo**

Os três testes passam com o log em nível `Debug`.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Senha em log de depuração | Registro do corpo de `/login` | Nunca registre o corpo nem os cabeçalhos |

### Parte D. Histórico pelo painel

#### Passo 23. Achar a tabela certa entre os visuais

**Como fazer** (F1, `read_history`, armadilha 15)

1. Entrada: a lista `visuals` (`visual_id`, `tab`, `name`, `path`, `exported_at`), produzida pelo contrato `QS-obter-quicksight.md` (o "obter" é de lá; aqui só se interpreta o CSV já exportado). Não há rede.
2. Para cada visual, leia só o cabeçalho (minúsculas, sem espaços nas pontas; coluna repetida: vale a última).
3. **Colunas exigidas** (todas): `nr. ticket`, `data de solicitação`, `data de encerramento`, `status`, `categoria`, `tipo de registro de serviço`.
4. Entre os que as têm, escolha o com **mais colunas preferidas** (`subcategoria`, `categoria de terceiro nível`, `prazo de sla`, `status sla calculado`, `qtd reabertura`, `título`, `descrição`); no empate, o de **menos colunas**.
5. Nenhum serve: `HISTORY_TABLE_NOT_FOUND`. Arquivo ilegível: `HISTORY_FILE_UNREADABLE`.

**Por quê**

O painel tem várias abas com tabelas parecidas e **incompletas**: a do Estoque não tem a data de encerramento; as de GT e Squad Sandbox não têm o tipo de registro. Só a tabela de detalhe da aba "Visão GERAL" ("Tabela de Detalhes Tickets") tem tudo. A ordem das colunas varia entre exportações.

**Como saber que deu certo**

F1, cenários 18 e 20: com o visual da Visão GERAL e o da Visão ESTOQUE, o escolhido é o da Visão GERAL; só com visuais sem `data de encerramento`: `HISTORY_TABLE_NOT_FOUND`. Teste do v1: a tabela certa é achada mesmo com as colunas em outra ordem e com agregados na mesma pasta.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Tabela escolhida sem encerramento | Exigiu menos colunas | Exija as seis |
| `HISTORY_TABLE_NOT_FOUND` de repente | O painel mudou os nomes das colunas | Compare os cabeçalhos; o contrato muda por revisão |

#### Passo 24. Ler as linhas e as colunas

**Como fazer** (F1, `ticket` origem `history`, armadilhas 17 a 19)

Para cada linha da tabela escolhida (UTF-8 com ou sem BOM; cabeçalho na primeira linha):

- `ticket_id`: texto que casa `^\d+(\.0+)?$` (aceita `"101"` e `"101.0"`, de planilha); senão a linha é ignorada (`rows_ignored`).
- `opened_on`: `Data de solicitação`, que aceita `aaaa-mm-dd`, `aaaa-mm-dd hh:mm:ss` e `dd/mm/aaaa` (o texto começa por `aaaa-m-d` ou `d/m/aaaa`; o resto é ignorado; data inexistente é `null`). Sem data válida: a linha é ignorada.
- `closed_on`, `due_on` (`Prazo de SLA`): mesmo parse; inválido vira `null`. A data é o dia de Brasília, **sem conversão de fuso**; os campos `*_at` ficam `null`.
- `status_caption` e `status_bucket`: como no passo 6.
- `record_type`: `Incidente` é `incident`; `Solicitação de Serviço` é `service_request`; outro texto não vazio é `other`; coluna ausente ou vazia é `unknown` (comparação sem diferenciar maiúsculas e acentos).
- `category`, `subcategory`, `third_level_category` (vazio vira `null`).
- `sla_status`: `Status SLA Calculado`; se vazia, `Status SLA`.
- `reopen_count`: inteiro, nunca negativo; ausente ou vazio vale `0`.
- Textos: em `description` e `solution`, `\r\n` e `\r` viram `\n`, espaços colapsados em cada linha, no máximo uma linha vazia seguida; nos demais campos, todo espaço é colapsado. Coluna ausente é `null`, nunca erro.
- Pessoas (`people`): só com `text_policy = full` (passo 20): `requester` (`Usuário Solicitante`, ou `Nome (Requisitante)` se vazio), `requester_group`, `service_team`, `solving_team`, `analyst`.
- Mesmo número repetido: vale a última linha do arquivo.

Exemplo (Python, texto longo e número):

```python
def long_text(v):
    lines = [" ".join(l.split()) for l in (v or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return out or None
RE_NUM = re.compile(r"^\d+(?:\.0+)?$")
def ticket_number(t):
    t = (t or "").strip()
    return int(float(t)) if RE_NUM.match(t) else None   # prefira parse inteiro a float
```

**Por quê**

O painel não tem fuso, só dia, e é o dia de Brasília. O número vem de uma planilha e às vezes termina em `.0`. O texto de `description` perde o sentido sem as quebras de linha.

**Como saber que deu certo**

F1, cenários 18, 19, 21, 22: `Nr. TICKET = "101.0"` vira `"101"`; `"abc"` é ignorada; `Descrição = "linha 1\r\n\r\n\r\n\r\nlinha 2"` vira `"linha 1\n\nlinha 2"`; `Status SLA Calculado = "NI"` vira `sla_status = "NI"`; chamado 101 tem `opened_on = 2024-07-15`, `closed_on = 2024-08-01`, `reopen_count = 2`, `opened_at = null`.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Número com `.0` vira dois chamados | Não normalizou | Regex do número, converta para inteiro |
| Data com hora some | Parse só `aaaa-mm-dd` exato | Case no começo do texto |
| `﻿` no nome da 1ª coluna | BOM | Passo 14, nota de encoding |

**Nota .NET**

Para o parse de número prefira `long.Parse` depois de cortar `.0`; evitar `double` mantém o inteiro exato. Datas: casos `aaaa-m-d` e `d/m/aaaa` com `Regex` e `new DateOnly(y, m, d)` (lança em data inexistente; capture e devolva `null`).

#### Passo 25. O total do painel, a base e o aviso de CSV cortado

**Como fazer**

- `panel_total`: entre os visuais da **mesma aba** da tabela escolhida que têm as colunas `categoria` e `nr. ticket (distinct_count)`, some a contagem de cada um e fique com a **maior** soma. O agregado do Estoque (outra aba) conta só abertos e **não entra**. Sem agregado: `null`.
- `base_date`: a maior data (solicitação ou encerramento) da tabela. É até onde o painel enxerga.
- `exported_at`: o do visual escolhido.
- `warnings`: se `rows_read < panel_total` (o v1 considera linhas lidas mais ignoradas), `o CSV pode ter vindo cortado`; coluna preferida ausente também gera aviso. A leitura continua.

**Por quê**

O painel exporta a tabela com limite de linhas; um CSV cortado parece válido, mas falta chamado. O total do painel é a única conferência independente disponível.

**Como saber que deu certo**

Cenário F1 nº 18: `rows_read = 3`, `panel_total = 4`, `base_date = 2026-10-20`, aviso de CSV cortado.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| `panel_total` menor que as linhas | Somou o agregado de outra aba | Só a mesma aba |
| Aviso de corte sempre ligado | O total do painel conta chamados que a tabela não exporta | Compare `rows_read + rows_ignored`; registre e investigue |

#### Passo 26. O histórico só cresce, e a divergência com a API

**Como fazer**

- **Só cresce:** o núcleo grava cada chamado lido do painel (chave `ticket_id`). O chamado que **some** do painel numa leitura seguinte **não é apagado**: fica com `present = false`. A leitura que falha (painel não exportado, tabela não encontrada, CSV sem linhas) guarda o erro e **mantém** o histórico. Queda de `rows_read` em relação à leitura anterior gera alerta (F1, "Vigilância").
- **Divergência com a API** (os abertos do painel contra os abertos da API; a conferência completa é do guia 06, aqui só o ingrediente): o v1 comparava, para cada chamado aberto num dos lados:
  - sem coleta da API, ou com a última coleta (data) **não posterior** à `base_date` do painel: não conferir (o painel ainda pode não ter visto a mudança);
  - aberto num lado e fechado/ausente no outro: divergência, **exceto** se a API mostra o chamado alterado em data igual ou posterior à `base_date` (mudou depois do que o painel enxerga) ou se ele saiu da listagem e a saída é posterior;
  - textos de divergência do v1: "aberto no painel e ausente da API", "aberto no painel e fora da listagem da API", "aberto no painel e encerrado na API em dd/mm/aaaa", "aberto na API e ausente do painel", "aberto na API e encerrado no painel em dd/mm/aaaa".

**Por quê**

A API só devolve os abertos e alguns recentes; o painel tem tudo desde 07/2024 (início do painel). Os dois mostram o mesmo mundo em momentos diferentes, então comparar sem a regra da `base_date` gera falsos alertas.

**Como saber que deu certo**

Teste do v1: ler o painel duas vezes, na segunda com um chamado a menos: o chamado fica com `present = false`; uma leitura com erro não apaga nada. Conferência: com a última coleta da API anterior à base do painel, nada é conferido e a observação diz por quê.

**Se falhar**

| Sintoma | Causa | Ação |
|---|---|---|
| Muitas divergências logo depois de uma coleta | Comparou sem a regra da base | Aplique a janela |
| Histórico sumiu depois de um erro de export | Apagou ao falhar | Falha mantém o que já estava |

---

## 3. Notas de porte para .NET (resumo)

| Tema | Armadilha | O que fazer |
|---|---|---|
| Cookie | `CookieContainer` só devolve `Secure` por https; em teste http o cookie some | Cookie manual (`JSESSIONID`) só para o host permitido; `UseCookies = false` |
| Redirecionamento | Segue por padrão e pode levar o cookie | `AllowAutoRedirect = false` |
| Corpo grande | `HttpClient` bufferiza | `ResponseHeadersRead` + `ReadAsStreamAsync` |
| Prazo | `HttpClient.Timeout` não cobre o corpo em streaming | `CancellationTokenSource.CancelAfter` por tentativa |
| `Content-Type` sem charset | `ReadAsStringAsync` pode lançar com charset inválido | Leia bytes; decodifique você mesmo |
| Fuso | `America/Sao_Paulo` precisa de `tzdata` em imagem mínima | Instale `tzdata` ou ICU; teste na imagem final |
| Cultura | A cultura do processo muda parse de data e número | `CultureInfo.InvariantCulture` sempre |
| BOM | `GetString` não remove | Pule `EF BB BF` |
| Latin-1 | Não é o padrão | `Encoding.Latin1` no fallback |
| Zip | Tamanho declarado pode mentir | Conte os bytes lidos |
| Regex | Entrada hostil | `matchTimeout`; mesmo `RegexOptions` do Python |
| `\d` e `\w` | Unicode nos dois | Não mude para `[0-9]` sem mudar o teste |
| Normalização | NFC não é padrão | `string.Normalize(NormalizationForm.FormC)` |
| `file_id` na URL | `/` ou `%` no `fileId` | `Uri.EscapeDataString`; teste uma id com caractere reservado |
| SHA-256 | Texto hex em maiúsculas | `Convert.ToHexStringLower` (hex minúsculo, como o contrato) |
| Rename atômico | Volume diferente quebra a atomicidade | `.parcial` no mesmo diretório; `File.Move(..., overwrite: true)` |
| Coleções | Ordenação por `List.Sort` não é estável | Use `OrderBy` (estável) na fila de anexos |

---

## 4. Plano de implementação

### 4.1 Marcos, com critério de aceite

| Marco | Entrega | Aceite |
|---|---|---|
| M1 | Cliente HTTP: host permitido, login único, repetição, relogin único, pausa | F1 cenários 5, 6, 9, 17; teste de vazamento do passo 22 |
| M2 | `list_tickets`: listagem paginada, `info[]`, datas, `status_bucket`, `record_type`, detalhe incremental, erros por chamado | F1 cenários 1 a 4, 7, 8, 10, 11 |
| M3 | `download_attachment` e fila no núcleo, com estado por anexo, limite por sync e tentativas | F1 cenários 14 a 16; testes de fila (passos 8 a 10) |
| M4 | Funções de rota, `clean`, assinatura e mascaramento (passo 15) | Vetores do passo 15; F2 cenário 12 |
| M5 | `read_fvp_log` (zip, JSON, HTML) e a escolha do log (passo 13) | F2 cenários 1 a 12, 16 a 19 |
| M6 | `read_mqd_report` e `read_ticket_csv` | F3 cenários 1 a 13; F4, conformidade da operação 2 |
| M7 | Log por link: `origin`, `must_store`, E1 `put` e `expire`, "chamado sem log" | F2 cenários 13 a 15; E1 cenários 1, 2, 8, 9, 13, 14 |
| M8 | `read_history`: tabela, linhas, `panel_total`, só cresce, divergência com a API | F1 cenários 18 a 22 |
| M9 | `text_policy` nos três valores em todo ponto de texto | F1 cenários 13 e 21 |

Cada marco termina com testes nas três camadas: unitários (funções puras), integrados (fonte simulada) e funcional com infra real quando aplicável (só após aprovação do dono, com credencial do cofre, uma tentativa de login).

### 4.2 Como simular o SysAid nos testes

Escreva um servidor falso **em processo** (um `HttpMessageHandler` injetado no `HttpClient`), com estado e contadores. Ele precisa responder:

- `POST /api/v1/login`: confere o JSON (`account_id`, `user_name`, `password`); com sucesso devolve 200 com `Set-Cookie: JSESSIONID=<sessão>; Path=/; Secure; HttpOnly` e um envelope; senão 401 `{"status":401,"message":"Usuário ou senha inválidos"}`. Conta os logins.
- Todas as outras rotas exigem a sessão; sem ela, 401 `{"status":401,"message":"Non authenticated user"}`. Tenha um botão "expirar depois de N requisições" (cenário de sessão expirada).
- `GET /sr/count`, `GET /sr?type&fields&offset&limit` (ordem por id, devolve só as chaves pedidas em `fields`), `GET /sr/{id}` (com e sem `fields`), `GET /sr/{id}/attachment/{fileId}`.
- Botões de falha: 503 na 1ª tentativa; 500 sempre numa rota; anexo que responde 404 HTML; anexo que responde 200 `text/html`; detalhe sem o campo `attachments`; listagem vazia; resposta sem charset.
- Registro de todas as requisições (método, caminho, query) para afirmar "nenhuma listagem contém `update_time`" e "zero downloads na 2ª sincronização".

Use dados fictícios: host `servicedesk.exemplo.test`, base `/api/v1`, conta `conta-ficticia`, credencial `usuario.ficticio` / `Senha-Ficticia-#123`, relógio de referência `2026-11-17T12:00:00Z`, os chamados 900001 a 900003 do F1. **Não use host, conta nem credencial reais**, nem em arquivo de teste.

Para os leitores de arquivo, gere os arquivos na hora do teste (zip em memória com `ZipArchive`, CSV em string). Nunca versione anexo real.

### 4.3 Cenários fictícios essenciais

Os cenários numerados dos contratos são o conjunto normativo (F1: 22; F2: 19; F3: 13; E1: 22; F4: os da operação 2). Além deles, estes cobrem lacunas de porte:

| # | Cenário | Esperado |
|---|---|---|
| X1 | `fileId` com `/` e `%` no nome | URL do download com o id codificado; arquivo salvo com nome seguro |
| X2 | Zip com membro cujo tamanho declarado é pequeno e o real passa de 200 MiB | `MEMBER_TOO_LARGE`; memória estável |
| X3 | CSV do MQD com BOM, `;`, colunas fora de ordem, `1.000` e `2,500` | Saída idêntica à do cenário 1 do F3 |
| X4 | Servidor responde 200 sem cookie no login | `LOGIN_REFUSED` |
| X5 | Resposta JSON sem `charset` com acento no título | Título lido sem corrupção |
| X6 | Chamado aberto às 02:30 UTC | `opened_on` no dia anterior |
| X7 | Chamado com anexo ainda não baixado e outro mais antigo com log | "Aguardando"; o antigo **não** é lido |
| X8 | Painel com a mesma aba e duas tabelas, só uma com `data de encerramento` | Escolhe a completa |
| X9 | Histórico lido duas vezes, a segunda sem um chamado | O chamado fica `present = false`; leitura com erro não apaga |
| X10 | Log por link baixado depois da validade | Aviso, não erro |
| X11 | Cabeçalho de login 500 com `Wrong captcha` | Parada imediata, mensagem própria, zero repetições |

### 4.4 Checklist final

- [ ] Login com tentativa única; um relogin por execução; `SESSION_EXPIRED` no segundo 401.
- [ ] Host permitido, sem redirecionamento, cookie só para o host.
- [ ] Listagem completa; para só em página vazia ou sem id novo; nunca envia `update_time`.
- [ ] `info[]` com chave duplicada vira `SCHEMA_DUPLICATE_KEY`; título ausente é `null`.
- [ ] Datas: epoch ms em UTC, `fileDate` de Brasília, `*_on` em `America/Sao_Paulo`, cultura invariante.
- [ ] `status_bucket` pela tabela exata; `record_type` por `sr_type`.
- [ ] Detalhe só do que mudou; erro do detalhe não derruba os outros; versão só guardada após leitura ok.
- [ ] Fila: menos tentativas primeiro, mais recente primeiro, limite por sync, teto de tentativas.
- [ ] Download em streaming; HTML é erro; limite de bytes; `.parcial` + rename; SHA-256.
- [ ] Nome seguro com os vetores do passo 9.
- [ ] Categoria por prefixo de segmento; um leitor por categoria.
- [ ] Log da FVP: mais recente com log; pendente interrompe; zip sem extrair; limite por membro.
- [ ] JSON antes de HTML; rota da última requisição antes do `result`; ordem por `time` só se todas as entradas têm.
- [ ] Mascaramento e assinatura iguais nos três leitores; teste de vazamento na saída serializada.
- [ ] Log por link: `must_store`, `E1.put`, hash conferido, `expire` pela data mais tardia.
- [ ] "Chamado sem log" distinto de "aguardando" e "erro".
- [ ] MQD: detalhe obrigatório, `endpoints.csv` opcional, milhar, delimitador, BOM.
- [ ] PCM: formato pelas colunas, SLA do título, sem participante.
- [ ] `text_policy` em todo texto e pessoa; padrão `redacted`.
- [ ] Histórico: tabela completa, `panel_total` da mesma aba, aviso de corte, só cresce.
- [ ] Nenhum segredo, token, link ou dado pessoal em log, mensagem, exceção ou banco.

---

## 5. Diagnóstico: sintoma, causa, ação

| Sintoma | Causa provável | Ação |
|---|---|---|
| Todas as rotas depois do login dão 401 | Cookie `Secure` descartado em teste http; ou o cookie não foi enviado | Passo 2, nota .NET; envie o cookie manualmente |
| 500 com `Wrong captcha` no login | Captcha ativo por falhas anteriores | Não repita; login manual pelo site; revise credenciais |
| `EMPTY_LISTING` | Credencial sem acesso, grupo mudou ou rota errada | Confirme o usuário no site; não trate como "zero chamados" |
| Menos chamados que `reported_count` | Parou na página curta; ordem instável | Passo 4: só página vazia ou sem id novo |
| `details_failed` alto | `fields` inválido; 5xx no detalhe | Lista de campos do contrato; veja os HTTP |
| Anexo "baixado" que não abre | Era HTML disfarçado | Passo 9: checar `Content-Type` antes de gravar |
| `.parcial` na pasta | Falha sem limpeza | `finally` que apaga |
| Download não termina | Sem limite e sem prazo do corpo | `max_bytes` e cancelamento por tentativa |
| `has_log = false` em zip com log | JSON de outro formato, ou membro com extensão inesperada | Confira `testInfo` e `results` do JSON; HTML sem as marcas |
| `LOG_UNREADABLE` | Só JSON inválido no zip | Veja `read_errors`; peça novo anexo |
| Assinatura diferente para a mesma falha | Passos fora de ordem ou versão do validador mantida | Passo 15 |
| Vazou e-mail ou CPF | Mascaramento depois do truncamento, ou campo esquecido | Mascare antes; teste de vazamento |
| MQD: todas as rotas "(endpoint não identificado)" | BOM no `ID`; hífen errado | BOM; `rsplit("-", 1)` |
| MQD: totais gigantes | `.` lido como decimal | Remova `.` e `,` |
| PCM: `unknown_format` | Formato novo | Colunas no erro; o contrato muda por revisão |
| Histórico: `HISTORY_TABLE_NOT_FOUND` | Painel mudou colunas, ou só visuais incompletos | Compare cabeçalhos |
| Histórico: aviso de CSV cortado | Export limitado | Reexportar; comparar com `panel_total` |
| Histórico: divergência em massa | Comparou sem `base_date` | Passo 26 |
| FVP sem log depois de 19/10/2026 | Log vem por link | Esperado; fluxo manual e E1 |
| `content_expired` no E1 | Objeto venceu | "Evidência expirada" no chamado reaberto |
| Datas deslocadas | Fuso errado | Passo 5 |
| Título/descrição nulos | `text_policy` não é `full` | Configuração por ambiente |

---

## 6. Divergências e lacunas (código do v1 × contratos)

Lista de fatos, sem escolher lado. Quando o contrato já registra a decisão, a nota diz onde. Arquivo e função são do v1.

1. **Parada da paginação.** `service_desk/coletor.py`, `ClienteSysAid.listar_chamados`: para quando `len(pagina) < tamanho_pagina` ou sem id novo. F1 (armadilha 5 e item 6 de "Para validar") manda parar só em página vazia ou sem id novo.
2. **`/sr/count` com falha.** Mesma função: a chamada a `/sr/count` não é protegida, e a falha encerra a coleta. F1 diz `reported_count = null` e seguir.
3. **Segundo 401.** `_com_repeticao`: depois do relogin, um novo 401 cai na regra de "4xx não se repete" e sai como `Falha ao acessar ... HTTP 401`. F1 pede `SESSION_EXPIRED`.
4. **`Retry-After`.** Não há tratamento em `_com_repeticao`. F1 (armadilha 11) manda encerrar com `SOURCE_UNAVAILABLE` quando passar de 30 s.
5. **Aberto e encerrado.** `coletor.py`, `chamado_aberto` e `RE_STATUS_ENCERRADO`: regex sobre o status mais `close_time`. F1 usa a tabela exata e `UNKNOWN` (item 7). O caption `ENCERRADO` é encerrado no v1 e `UNKNOWN` no contrato (a massa de teste do v1 usa `ENCERRADO`).
6. **Título inventado.** `coletor.py`, `ler_chamado`: `titulo = ... or f"Chamado {id}"`. F1 diz que o contrato não fabrica dado: título ausente é `null`.
7. **Redirecionamento e host.** O v1 só valida o host na construção (`exigir_host`); resposta 3xx passa como `< 400` e falha adiante ao ler JSON. F1 trata redirecionamento para outro host como erro e proíbe seguir cookie.
8. **Prazo por tentativa.** O cliente usa `timeout=120` do `httpx` (por fase). F1 define `request_timeout_s` como prazo por tentativa **incluindo o corpo**.
9. **Fila, tentativas e limite de anexos.** `coletor.py`, `ParametrosServiceDesk.max_anexos = 300`, `TENTATIVAS_MAXIMAS = 5` e `_fila_de_downloads` não existem em nenhum contrato (F1 só define o download de um anexo). Registrado aqui como política do núcleo: é lacuna a decidir.
10. **Campos do detalhe completo.** O v1 só implementa a listagem e o detalhe `update_time,attachments`. Não existem no v1: `known_versions`, `detail_level = full`, `assigned_group_ids`, `include_archived`, `monitored_items`, `api_fields`, `custom_fields`, `people` no CSV por política. Vêm do app do Caetano e **não têm teste nem resposta real** (F1, item 9).
11. **Texto no histórico.** `historico.py`, `ler_chamado` e `TEXTOS`: grava título, descrição, solução e pessoas sempre (#54, migração 0038). F1 tem `text_policy` com padrão `redacted`. O v1 equivale a `full`.
12. **Invariantes do histórico.** O v1 não confere `opened_on <= closed_on` nem o aviso para `opened_on` anterior a 2024-07-01 (F1, "Vigilância").
13. **Decodificação do histórico.** `quicksight/leitura.py`, `iterar_linhas`: só `utf-8-sig`. F1 diz UTF-8 com ou sem BOM (consistente). MQD e PCM têm fallback Latin-1 em `mqd_fvp.py`, `_decodificar`.
14. **MQD: rota.** `mqd_fvp.py`, `ler_mqd`: a rota é `limpar(endpoint)`, sem tirar host, query nem `/open-banking/`, e sem trocar ids por `{id}`. F3 (semântica 4, cenário 12) manda a normalização como a da FVP. Também: `tipo` usa `sem_versao=True` (F3 manda **sem** o passo 7); `TotalErrors` ausente fica `None` (F3 manda `1`); a busca do endpoint cai para o `ID` completo se o corte falhar (F3 manda só o corte); os textos de aviso diferem (`endpointDetails.csv, linha 3: sem campo nem erro` contra `Linha <n> sem campo e sem erro, ignorada`); o v1 devolve `Falha`, não `mqd_row` com `line_number`.
15. **Zip.** `_conteudo` confere só `membro.file_size` do cabeçalho. F2 fala em "200 MiB descompactado" (`MEMBER_TOO_LARGE`); nenhum dos dois define limite de número de membros nem de total.
16. **FVP: o que o v1 emite.** `_processar_entradas` gera falha só para `FAILURE` (não para `WARNING` e `REVIEW`) e não devolve todas as linhas como `fvp_test`. Em linha da própria execução, a rota é o nome do módulo; F2 manda `route = null` e `is_execution_level = true`. `_juntar` mescla vários logs numa leitura; F2 mantém uma `fvp_execution` por log. `_concluir_execucao` fabrica uma falha para execução reprovada ou interrompida sem `FAILURE`; F2 (armadilha 2) diz que isso é do núcleo. `ColetorFvp._ler` para no primeiro erro de leitura; F2 diz que o erro fica registrado e não derruba os outros anexos.
17. **Captcha.** Spec, seção 10, A6: o F1 precisa de `CAPTCHA_REQUIRED`; a tabela de erros do F1 ainda não o tem. No v1 o 500 do captcha sai como `Login ... recusado (HTTP 500)`.
18. **Máscara.** `mqd_fvp.py`, `limpar`, não aplica CPF/CNPJ sem pontuação nem JWT (usa `<n>` para 6 ou mais dígitos). F2 faz a união das regras (F2, item 3 de "Para validar"). Também: `_sem_url_nem_host` chama `rota_da_url`, que aplica `limpar` (inclusive `<n>`); F2 diz que a rota dentro da mensagem vai "sem o mascaramento de dígitos". Os dois textos não dizem a mesma coisa.
19. **Redator do F1.** O contrato lista as sete regras do `redacted` só em palavras; os regex exatos não estão no repositório. O v1 não tem esse redator (usa só `mascarar_emails` e `limpar`).
20. **PCM.** `pcm/coletor.py`, `ColetorPcm._ler`: lê todos os `.csv` do chamado e junta; F4 `read_ticket_csv` recebe um conteúdo. As funções `_ler_*` agregam por rota em uma `Falha` com texto de descrição; F4 devolve um `finding` por linha ou por grupo conforme "Granularidade". `ler_csv_pcm` aceita CSV sem `data_referencia` em alguns formatos como no contrato, mas o texto de erro difere em `missing_column` para `Sem a coluna` (F4 dá os textos exatos).
21. **Origem nos contratos.** F3 cita `ler_relatorio_mqd`, que não existe no v1; as funções são `ler_mqd` e `ColetorMqd._ler`.
22. **Link da FVP.** O v1 não trata link nem E1 (F2, item 4): depois de 19/10/2026 o chamado FVP novo aparece como "sem log".

---

## 7. Origem

**Contratos:** `contracts/F1-chamado.md`, `F2-resultado-fvp.md`, `F3-resultado-mqd.md`, `F4-reportes-pcm.md` (operação `read_ticket_csv`), `E1-repositorio-evidencias.md`; `docs/spec.md` (D2, D3, D6 a D10, D17; seção 10, achados A1, A2 e A6).

**v1 (`sentinela-opf-v1`):**

- `sentinela/service_desk/coletor.py`: `CAMPOS_LISTA`, `CAMPOS_DETALHE`, `STATUS_REPETIR`, `TENTATIVAS_MAXIMAS`, `LIMITE_ANEXO`, `RE_STATUS_ENCERRADO`; `ParametrosServiceDesk` (`conta`, `max_anexos`, `tamanho_pagina`); `ms_para_iso`, `legenda_para_iso`, `_campos`, `_texto`, `ler_chamado`, `ler_anexos`, `chamado_aberto`; `normalizar_categoria`, `na_categoria`; `nome_seguro`; `ClienteSysAid` (`entrar`, `_com_repeticao`, `json`, `listar_chamados`, `baixar`); `ColetorServiceDesk.coletar`, `_fila_de_downloads`, `_gravar`, `ceder_categorias`.
- `sentinela/service_desk/mqd_fvp.py`: constantes de resultado e limites; `limpar`, `_parece_id`, `rota_da_url`, `marca_da_url`, `_sem_url_nem_host`, `_iso_flexivel`, `_numero`; `_decodificar`, `_linhas_csv`, `ler_mqd`; `_processar_entradas`, `_concluir_execucao`, `ler_fvp_json`, `_LeitorLogHtml`, `ler_fvp_html`, `_ler_json`, `_conteudo`, `_ler_zip`, `_juntar`, `ler_log_fvp`; `_ColetorLogs`, `ColetorMqd._ler`, `ColetorFvp._ler`.
- `sentinela/service_desk/historico.py`: `EXIGIDAS`, `PREFERIDAS`, `TEXTOS`, `TEXTOS_LONGOS`, `ler_chamado`, `numero_do_chamado`, `tabela_de_chamados`, `ler_tabela`, `total_do_painel`, `conferir_abertos`, `ColetorHistoricoChamados`; `sentinela/quicksight/leitura.py`: `data_iso`, `achar_visual`, `iterar_linhas`.
- `sentinela/pcm/coletor.py` (chamados): `sla_do_titulo`, `_ler_sla`, `_ler_pareamento`, `_ler_criticas`, `_ler_qualidade`, `_ler_inconsistencia`, `_ler_descartados`, `_ler_evidencia_pareamento`, `_ler_campos_vazios`, `ler_csv_pcm`, `juntar`, `ColetorPcm._ler`.
- `sentinela/credenciais.py` (cofre do sistema; chaves `<chave>_usuario` e `<chave>`) e `sentinela/http_publico.py` (`exigir_host`, `mascarar_emails`).
- `docs/arquitetura.md`, seções "Service Desk", "MQD e FVP" e "Histórico de chamados"; `config/fontes.yaml` (fontes `service_desk`, `historico_chamados`, `mqd`, `fvp`, `pcm`).
- Migrações `0008_service_desk`, `0009_logs_mqd_fvp`, `0010_prazo_do_incidente`, `0027_pendencia_anexo_mqd_fvp`, `0031_historico_chamados`, `0038_chamado_texto_completo`.
- Testes: `tests/test_service_desk.py` (`SysAidFalso`, cenários de carga, login, sessão, paginação, limite e tentativas de anexo), `tests/test_mqd_fvp.py`, `tests/test_pcm.py` (CSVs de chamado), `tests/test_historico_chamados.py`.

**Próximo guia:** `06-ticket-correlation.md` (problemas, triagem, recorrência e conferências sobre os `ticket` e anexos tipados que este guia entrega).
