# F2: Resultado de teste da FVP

Situação: ativa

## Resumo

A FVP (Ferramenta de Validação em Produção) executa o plano de testes de um módulo contra o Dream Bank e gera um log da execução. Quando a execução é reprovada, o Service Desk abre um chamado da categoria "Conformidade / Ferramenta de Validação em Produção" e entrega o log. Este contrato lê esse log e devolve a **lista tipada de testes**: módulo, teste, resultado, erro, rota e horário, mais o resumo da execução.

O núcleo usa o resultado para:

- saber se a execução passou, falhou ou foi interrompida;
- achar a rota e a verificação que reprovaram;
- ligar a falha ao produto, pelo mapa exato de módulo para produto;
- decidir se o chamado tem log (`has_log`) ou é um "chamado sem log".

Como o log chega, em duas formas (D8 a D10):

| Forma | Quando | Conteúdo |
|---|---|---|
| **Anexo do chamado** | até 18/10/2026 | `.zip` com o `test-log-*.json`, o `.html` equivalente, as assinaturas `.sig` e os prints |
| **Link** | desde 19/10/2026 (Informa nº 964, de 02/10/2026) | link para o log, **válido por 15 dias corridos** a partir da data da descrição ou da nota do chamado que o traz. Só a instituição notificada acessa, e só os logs do próprio Servidor de Autorização. Desde 06/10/2026 os logs seguem a LGPD (dados do testador aparecem parcialmente) |

Escopo e limites:

- **Entrada deste contrato:** o **conteúdo** do log, já obtido (arquivo no disco). Baixar o anexo é a segunda operação do F1; baixar o conteúdo de um link exige login interativo no diretório e não é tarefa desta implementação (ver "Para validar", item 4).
- **Link e evidência (D8 a D10):** o log que chega por link é guardado no repositório de evidências (`E1-repositorio-evidencias.md`), porque o link expira em 15 dias e o log serve de prova para contestar o Service Desk. O contrato devolve o SHA-256, a data e hora do download e o link de origem, que o núcleo grava junto da referência ao chamado.
- **O que não é deste contrato:** transformar falha em incidente ou problema, a falha sintética de "execução interrompida", o item do Manual (2.2 II) e o cálculo de aderência. Isso é do núcleo (D3). Escolher qual dos anexos do chamado é o log também é do núcleo (ver "Semântica").

## Forma da fonte

### Anexo `.zip`

O zip contém, entre outros membros:

- `test-log-<id>.json` (preferido);
- `test-log-<id>.html` (mesmo conteúdo, para leitura humana);
- `test-log-<id>.json.sig` (assinatura, ignorada);
- imagens de evidência `.png` (ignoradas).

Zip antigo pode ter só o `.html`. Zip só com prints, sem log, existe.

### `test-log-*.json`

```json
{
  "testInfo": {
    "testName": "fvp-accounts_api_core_test-module",
    "started": "2026-11-10T10:00:00.123456789Z",
    "status": "FINISHED",
    "result": "FAILED",
    "description": "Execução de pessoa.ficticia@exemplo.com.br",
    "owner": {"sub": "usuario-ficticio", "iss": "https://login.exemplo.test"},
    "config": {
      "server": {"discoveryUrl": "https://auth.dreambank.com.br/orgs/MarcaFicticia/.well-known/openid-configuration"},
      "resource": {"brazilCpf": "12345678909", "consentUrl": "https://api.dreambank.com.br/consents"}
    }
  },
  "results": [
    {"time": 1, "src": "fvp-accounts_api_core_test-module", "result": "INFO", "msg": "Teste iniciado"},
    {"time": 3, "src": "CallProtectedResource", "msg": "HTTP request",
     "request_uri": "https://api.dreambank.com.br/marca/open-banking/accounts/v2/accounts/3fa85f64-5717-4562-b3fc-2c963f66afa6/transactions?page=1",
     "request_method": "GET",
     "request_headers": {"authorization": "Bearer eyJ...ficticio"},
     "request_body": "{\"cpf\": \"12345678909\"}"},
    {"time": 5, "src": "GetAccountTransactionsOASValidatorV2n4", "result": "FAILURE",
     "msg": "Field 'codeISPB' is required when field 'partieCnpjCpf' is present", "obtained status": 200}
  ]
}
```

Regras da forma:

- `testInfo.testName` é o identificador do módulo de teste.
- `testInfo.started` é ISO 8601, com até 9 casas decimais e `Z`.
- `testInfo.status`: `FINISHED` ou `INTERRUPTED`, entre outros.
- `testInfo.result`: `PASSED`, `FAILED`, `WARNING`, `REVIEW` ou ausente (execução interrompida vem **sem** `result`).
- Cada entrada de `results` é de um destes dois tipos:
  - **requisição:** tem `request_uri` iniciado por `http://` ou `https://` e normalmente não tem `result`;
  - **linha de resultado:** tem `result`, `src` (o nome da verificação ou do teste) e `msg`.
- Valores de `result` observados nas linhas: `SUCCESS`, `INFO`, `FAILURE`, `INTERRUPTED`, `FINISHED`. Nenhum `WARNING`, `REVIEW` ou `SKIPPED` foi visto em log real, mas o contrato os aceita.
- `time` é um número usado para ordenar. **A unidade não está confirmada** (ver "Para validar", item 8).
- `request_headers`, `request_body`, `owner`, `config.resource` e as respostas trazem dado pessoal e token. **Nunca** vão para a saída (ver "Semântica", privacidade).

### `test-log-*.html`

O mesmo conteúdo em HTML, lido só nos zips antigos sem JSON. Estrutura que o leitor usa (classes CSS):

```html
<html><body>
<table><tr><th>Test Name</th><td>fvp-accounts_api_core_test-module</td></tr></table>
<span class="testStatus-finished">FINISHED</span>
<span class="testResult-failed">FAILED</span>
<div class="log-item">
  <div class="log-entry-title"><span class="result-failure">FAILURE</span></div>
  <div class="log-src">GetAccountTransactionsOASValidatorV2n4</div>
  <div class="log-msg"><b>Field 'codeISPB' is required ...</b></div>
  <table><tr><td class="more-key">obtained status</td><td><pre>200</pre></td></tr>
         <tr><td class="more-key">request_uri</td><td><pre>https://.../open-banking/accounts/v2/accounts/{uuid}/transactions</pre></td></tr></table>
</div>
</body></html>
```

- Cada `div.log-item` é uma entrada. O resultado é a primeira classe `result-<valor>` do `span` da entrada.
- `div.log-src` é o `src`; `div.log-msg` é o `msg`.
- Os pares da tabela "More" (`td.more-key` seguido de `pre`) têm as mesmas chaves do JSON (`request_uri`, `request_method`, `obtained status`).
- O nome do teste é o `td` que segue o `th` "Test Name". O status é a classe `testStatus-<valor>` e o resultado a `testResult-<valor>`, em maiúsculas.
- O HTML não traz `time`: vale a ordem do arquivo.
- Um arquivo HTML é log quando contém os textos `log-entry-title` e `log-src`.

### Link (desde 19/10/2026)

O link entrega o log na ferramenta de testes; quem quiser guardá-lo baixa lá. O formato do arquivo baixado **não foi observado** neste repositório; assume-se o mesmo `.zip`/`.json` (ver "Para validar", item 5).

## Entrada

### Operação `read_fvp_log`

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Caminho do arquivo do log: `.zip`, `.json`, `.html` ou `.htm`. Na homologação, aponta para o arquivo da fonte simulada. Outra extensão devolve `has_log = false` |
| origin | object | sim | De onde veio o conteúdo (tabela abaixo) |

`origin`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| kind | enum | sim | `ticket_attachment` ou `link` |
| ticket_id | string | sim | Chamado FVP ao qual o log pertence |
| attachment_file_id | string | quando `ticket_attachment` | `file_id` do anexo no F1 |
| source_url | string | quando `link` | Link de origem. **Trate como segredo**: pode conter a credencial de acesso (ver "Para validar", item 6) |
| downloaded_at | datetime | quando `link` | Data e hora em que o conteúdo foi baixado |
| link_issued_at | date | não | Data da descrição ou da nota do chamado que trouxe o link. Base dos 15 dias |

Credenciais: nenhuma. A operação só lê o arquivo.

## Saída

### Objeto `fvp_log_result`

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| has_log | boolean | sim | `true` se o arquivo trouxe pelo menos um log lido. `false` para zip só com prints, arquivo de outro tipo ou HTML sem as marcas de log |
| overall_result | enum | não | O pior `result` entre as execuções: do pior para o melhor, `FAILED`, `INTERRUPTED`, `UNKNOWN`, `REVIEW`, `WARNING`, `PASSED`. `null` se `has_log = false` |
| executions | list<fvp_execution> | sim | Uma por log lido (vazia se `has_log = false`) |
| tests | list<fvp_test> | sim | Todas as linhas de resultado de todas as execuções, na ordem do log |
| evidence | object | sim | Referência do conteúdo (tabela abaixo) |
| read_errors | list<string> | sim | Membros do zip que falharam enquanto outro log foi lido (por exemplo, JSON inválido com HTML válido) |

### `fvp_execution`

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| execution_index | integer | sim | Posição da execução, a partir de 0, na ordem dos membros do zip (JSON antes de HTML) |
| log_member | string | sim | Nome do membro do zip ou do arquivo lido |
| format | enum | sim | `fvp_json` ou `fvp_html` |
| module | string | não | `testInfo.testName` (ou o nome do HTML), com os mascaramentos da seção "Semântica" e no máximo 200 caracteres |
| product | string | não | Produto do módulo, pelo mapa exato (seção "Mapa de módulo para produto"). `null` se o módulo não está no mapa |
| started_at | datetime | não | `testInfo.started`, em UTC, truncado para segundos (`2026-11-10T10:00:00Z`). `null` se ausente ou inválido. O HTML não traz |
| status | string | não | `testInfo.status` em maiúsculas (`FINISHED`, `INTERRUPTED`...) |
| result | enum | sim | Resultado da execução (enum abaixo) |
| brand | string | não | Marca testada: o segmento do caminho da `discoveryUrl` imediatamente antes de `.well-known`, em minúsculas, até 40 caracteres. `null` se não houver |
| checks_total | integer | sim | Linhas com `result` em `SUCCESS`, `FAILURE`, `WARNING`, `REVIEW`, **inclusive** as linhas de resumo |
| checks_passed | integer | sim | Dessas, as `SUCCESS` |
| not_understood_count | integer | sim | Linhas que o leitor não entendeu |
| warnings | list<string> | sim | Os primeiros 20 avisos do que não foi entendido, sem dado pessoal |

### `fvp_test`: uma linha de resultado

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| execution_index | integer | sim | Execução a que a linha pertence |
| sequence | integer | sim | Posição da entrada, a partir de 0, entre **todas** as entradas do log (inclusive as de requisição) já ordenadas |
| module | string | não | Módulo da execução (repetido para o consumidor não precisar do join) |
| product | string | não | Produto do módulo (repetido) |
| test | string | sim | `src`: nome da verificação (`EnsureResourceResponseCodeWas200`) ou, nas linhas da própria execução, o nome do módulo. `"verificação desconhecida"` se vazio |
| result | enum | sim | Resultado da linha (enum abaixo) |
| raw_result | string | não | O `result` como veio, em maiúsculas, quando `result = UNRECOGNIZED` |
| is_check | boolean | sim | `true` se `result` está em `SUCCESS`, `FAILURE`, `WARNING`, `REVIEW` |
| is_summary | boolean | sim | `true` para as verificações que só repetem as anteriores. Hoje, só `CheckAmountOfFailures` |
| is_execution_level | boolean | sim | `true` se `test` é igual ao nome do módulo da execução (a linha fala da execução inteira, não de uma rota) |
| message | string | não | `msg` com os mascaramentos de pessoa e a URL trocada pela rota (ver "Semântica"), até 300 caracteres. `null` se vazio |
| error_signature | string | não | Assinatura estável do erro. Só em linhas `FAILURE`, `WARNING` e `REVIEW` que não são resumo (ver "Semântica") |
| route | string | não | Rota da última requisição HTTP antes da linha, normalizada (`GET /accounts/v2/accounts/{id}/transactions`). `null` se não houve requisição antes ou se `is_execution_level` |
| http_method | string | não | Método da mesma requisição, em maiúsculas |
| api_family | string | não | Primeiro segmento da rota depois de `open-banking` (`accounts`, `consents`...). `null` se `is_execution_level` ou sem requisição |
| obtained_status | string | não | Valor de `obtained status` da linha, quando existir |
| log_time | number | não | `time` como veio. Unidade não confirmada. `null` no HTML |
| executed_at | datetime | não | `started_at` da execução: o horário da execução a que a linha pertence. O log não traz horário por linha numa unidade confirmada |

### `evidence`

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| content_sha256 | string | sim | SHA-256, em hexadecimal minúsculo, de **todos os bytes do arquivo lido**, sem descompactar |
| size_bytes | integer | sim | Tamanho do arquivo |
| file_name | string | sim | Nome do arquivo (último segmento do caminho) |
| container | enum | sim | `zip`, `json`, `html` ou `other` |
| origin_kind | enum | sim | `ticket_attachment` ou `link`, copiado de `origin.kind` |
| ticket_id | string | sim | Copiado de `origin.ticket_id` |
| attachment_file_id | string | não | Copiado de `origin` |
| source_url | string | não | Copiado de `origin` quando `link`. É o "link de origem" que o núcleo grava |
| downloaded_at | datetime | não | Copiado de `origin` quando `link` |
| link_valid_until | date | não | `link_issued_at` + 15 dias corridos. `null` sem `link_issued_at` |
| must_store | boolean | sim | `true` se `origin_kind = link` (D8). O núcleo grava o conteúdo no repositório de evidências (`E1.put`) e confere que o SHA-256 devolvido é igual a `content_sha256` |

### Enums

`fvp_execution.result`:

| Valor | Significado |
|---|---|
| `PASSED` | execução aprovada |
| `FAILED` | execução reprovada |
| `WARNING` | aprovada com ressalva |
| `REVIEW` | exige revisão |
| `INTERRUPTED` | `testInfo.status = INTERRUPTED` e `result` ausente ou desconhecido |
| `UNKNOWN` | sem resultado, ou resultado desconhecido |

Regra: `result` válido em `PASSED`, `FAILED`, `WARNING`, `REVIEW` (maiúsculas) vale. Caso contrário: `INTERRUPTED` se `status = INTERRUPTED`, senão `UNKNOWN`. Um valor não vazio, diferente de `UNKNOWN`, que não esteja na lista conta como "não entendido", com o aviso `Resultado da execução desconhecido: '<valor>'`.

`fvp_test.result`:

| Valor | Significado |
|---|---|
| `SUCCESS` | verificação aprovada |
| `FAILURE` | verificação reprovada |
| `WARNING` | ressalva |
| `REVIEW` | exige revisão |
| `SKIPPED` | não executada |
| `INFO` | informativa, não é verificação |
| `INTERRUPTED` | marca de interrupção |
| `FINISHED` | marca de fim |
| `UNRECOGNIZED` | valor fora da lista; o valor original vai em `raw_result` e a linha conta como "não entendida" |

### Mapa de módulo para produto (ADR-0040 do app do Caetano)

Versão do mapa: `fvp-module-product-proposal-20261119`. Situação: **`PROPOSED_PENDING_OFFICIAL_VALIDATION`**, a validar contra a página FVP `2065305925` do portal. O produto é um rótulo do catálogo padrão de produtos.

Regra: comparação **exata** do módulo, depois de tirar espaços das pontas, **sem** diferenciar versão, prefixo, palavra-chave, semelhança de nome nem maiúsculas (maiúsculas diferentes não casam). Módulo fora da tabela: `product = null`.

| Módulo (`testInfo.testName`) | Produto |
|---|---|
| `automatic-payments_api_automatic-pix-scheduling_1-2_test-module_v2-2` | Pagamentos - Pix Automático |
| `automatic-payments_api_automatic-pix-scheduling` | Pagamentos - Pix Automático |
| `fvp_automatic-payments_api_automatic-pix-semanal-core_open_test-module_v2` | Pagamentos - Pix Automático |
| `fvp_automatic-payments_api_sweeping-accounts-core_test-module_v2` | Pagamentos - Transferência Inteligente |
| `fvp-optimised-journey_enrollments-balances_test-module-v1` | Pagamentos - JO |

**Sem produto, de propósito:**

- `fvp-optimised-journey_automatic-pix_test-module-v1`: teste negativo, a rejeição é esperada.
- `fvp-customer_data_unique_happy_path_test-module`: módulo multiproduto de dados do cliente.
- qualquer módulo não listado.

O produto do módulo **não prova defeito, etapas executadas, PF/PJ nem versão da API**. Se o relato do chamado localiza a falha numa operação de outro produto, essa prevalece. Quem decide é o núcleo.

### Erros

Formato: `{"error": {"code": "<CODE>", "message": "<texto sem dado do log>"}}`.

| code | Quando |
|---|---|
| FILE_NOT_FOUND | `source_address` não existe |
| ORIGIN_INVALID | `origin` incompleto: `link` sem `source_url` ou sem `downloaded_at`, `ticket_attachment` sem `attachment_file_id` |
| ZIP_INVALID | o arquivo `.zip` não é um zip válido |
| LOG_UNREADABLE | há membros `.json` mas **nenhum** log foi lido, e o primeiro erro foi JSON inválido |
| MEMBER_TOO_LARGE | membro do zip com mais de 200 MiB descompactado |
| HTML_WITHOUT_ENTRIES | HTML com as marcas de log mas sem nenhuma entrada |

## Semântica e armadilhas conhecidas

### Como escolher o log entre os anexos (do núcleo)

O núcleo percorre os anexos do chamado FVP, do mais recente para o mais antigo, e chama `read_fvp_log` para os que têm extensão `.zip`, `.json`, `.html` ou `.htm`. O primeiro com `has_log = true` é o log do chamado. Anexo ainda não baixado interrompe a busca ("aguardando"); erro de leitura fica registrado no chamado e não derruba os outros. Chamado cuja lista de anexos foi lida e não tem log é "chamado sem log". Para um chamado entregue por link, o "anexo" é o arquivo baixado e enviado ao app.

O núcleo escolhe os chamados FVP pela categoria "Conformidade / Ferramenta de Validação em Produção" (prefixo de segmento, sem diferenciar maiúsculas). O anexo da FVP é sempre de uma execução reprovada: o chamado nasce de um NOK.

### Regras de leitura

1. **Ordem.** Se **todas** as entradas têm `time` numérico, ordenam-se por `time` crescente (ordenação estável). Senão, vale a ordem do arquivo. `sequence` é a posição depois disso.
2. **Rota.** Cada entrada com `request_uri` iniciado por `http://` ou `https://` atualiza "a última requisição": método (de `request_method`, se for texto) e URL. `request_uri` que não é URL (`urn:...`) não atualiza. A atualização acontece **antes** de avaliar o `result` da mesma entrada. Entrada sem `result` (`null` ou ausente) não gera `fvp_test`.
3. **Normalização da rota** (`GET /accounts/v2/accounts/{id}/transactions`):
   1. se a URL tem `://`, usa só o caminho (sem host e sem query);
   2. se o caminho contém `/open-banking/`, descarta tudo até ele, inclusive o prefixo da marca;
   3. cada segmento (decodificado de `%xx`) vira `{id}` se for só dígitos, ou começar por `urn:` (sem diferenciar maiúsculas), ou contiver um UUID, ou tiver 12 ou mais caracteres com pelo menos um dígito;
   4. a rota é `"/" + segmentos juntos por "/"`, com o método em maiúsculas e um espaço na frente, quando existir;
   5. o texto final passa pelo mascaramento de "Assinatura" abaixo, com `sem_versao = false` e limite de 200 caracteres.
   
   A família é o primeiro segmento depois de `open-banking`, se o caminho tinha `/open-banking/` e o segmento não é `{id}`; senão `null`.
4. **Linha da execução.** Se `test` é igual ao `module` da execução, `is_execution_level = true`, `route = null` e `api_family = null`.
5. **Resumo.** Hoje só `CheckAmountOfFailures` é `is_summary = true`: ele conta como verificação (`checks_total`), mas só repete as falhas anteriores.
6. **Resultado não reconhecido.** Linha com `result` fora da lista de linhas (`SUCCESS`, `FAILURE`, `WARNING`, `INFO`, `REVIEW`, `SKIPPED`, `INTERRUPTED`, `FINISHED`): `result = UNRECOGNIZED`, `raw_result` em maiúsculas, `not_understood_count + 1`, aviso `Resultado desconhecido '<valor>' em <test>`.
7. **Entrada que não é objeto** (por exemplo, número solto em `results`): não gera linha, soma em `not_understood_count`, aviso `Entrada <posição> do log não é um objeto`.
8. **Falha sem nome e sem mensagem:** gera a linha normalmente, soma em `not_understood_count`, aviso `Falha sem verificação nem mensagem (entrada <posição>)`.
9. **Zip.**
   - Lê, na ordem dos membros, todo `.json` (sem diferenciar maiúsculas na extensão) que é log (objeto com `results` lista e `testInfo` objeto). `.json` que não é log (outro objeto) é ignorado em silêncio.
   - Só se nenhum JSON deu log, lê os `.html`/`.htm` que têm as marcas de log.
   - JSON inválido: o erro vai para `read_errors`. Se nenhum log foi lido, o primeiro erro vira `LOG_UNREADABLE`.
   - Nenhum log e nenhum erro: `has_log = false`.
   - Membros `.json.sig` terminam em `.sig`, não em `.json`, e não são lidos.
   - Diretórios do zip são ignorados. Nada do zip é extraído para o disco.
10. **Vários logs no mesmo arquivo** viram várias execuções; `overall_result` é o pior.
11. **Decodificação.** UTF-8 (com ou sem BOM); se falhar, Latin-1.

### Privacidade e mascaramento (o log tem dado pessoal)

Nunca vão para a saída: `request_headers`, `request_body`, respostas, tokens, `testInfo.owner`, `testInfo.description`, `testInfo.config.resource` e o `testInfo.config.server` inteiro (da `discoveryUrl` só sai a marca). A saída carrega apenas `message`, `error_signature`, `route` e `module`.

Mascaramento de pessoa, aplicado em `message`, `module`, `warnings` e na rota:

| Regra | Padrão (regex, sem diferenciar maiúsculas) | Troca por |
|---|---|---|
| E-mail | `[\w.+-]+@[\w-]+(?:\.[\w-]+)+` | `[e-mail removido]` |
| CPF e CNPJ com pontuação | `\b\d{3}\.\d{3}\.\d{3}-\d{2}\b` e `\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b` | `<documento>` |
| CPF e CNPJ sem pontuação | `\b\d{11}\b` e `\b\d{14}\b` | `<documento>` |
| JWT | `\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b` | `[token removido]` |

Depois: espaços colapsados, `|` trocado por `/` e truncamento (300 em `message`, 200 em `module` e `route`, 300 em `warnings`).

**Mensagem.** `message` = `msg`, primeiro com e-mail mascarado, depois cada URL `https?://[^\s'"<>]+` trocada pela rota dela (sem método e sem o mascaramento de dígitos), depois cada host `\b(?:[a-z0-9-]+\.)+(?:com|org|net|gov|io)(?:\.br)?\b` trocado por `<host>`, e por fim as regras da tabela. Assim, a mesma falha em marcas diferentes fica com a mesma mensagem.

### Assinatura do erro (`error_signature`)

Para linhas `FAILURE`, `WARNING` e `REVIEW` que não são resumo:

1. `texto = "<test>: <message>"`, usando `"verificação desconhecida"` se o `test` é vazio e `"sem mensagem"` se a mensagem é vazia.
2. Aplicar, **nesta ordem**, sobre `texto`:
   1. e-mail → `[e-mail removido]`;
   2. URN `\burn:[^\s'"/,;)\]}]+` → `<id>`;
   3. UUID `[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}` → `<id>`;
   4. CPF e CNPJ (com ou sem pontuação, como na tabela) → `<documento>`;
   5. trecho de caminho `(?<=/)(?=[\w-]*\d)[\w-]{12,}` → `<id>`;
   6. sequência de 6 ou mais dígitos `\d{6,}` → `<n>`;
   7. versão do validador `V\d+(?:n\d+)*(?=OASValidator)|(?<=OASValidator)V\d+(?:n\d+)*` → removida (`GetXOASValidatorV2n4` vira `GetXOASValidator`);
   8. espaços colapsados, `|` → `/`, até 200 caracteres.

A assinatura é a mesma para a mesma falha em execuções, marcas e versões de suíte diferentes: serve de chave estável para o núcleo agrupar. O contrato **não** define o que é um "problema".

### Armadilhas

1. **O log lista tudo o que foi verificado**, não só as falhas. Uma execução `FAILED` tem linhas `SUCCESS`. A aderência por verificação passaria de 99% mesmo com falha, por isso o núcleo mede por execução, e o contrato devolve `result` por execução.
2. **Execução reprovada pode não ter linha `FAILURE`.** Interrompida, vem **sem** `testInfo.result` (`result = INTERRUPTED`). O contrato devolve o que há, sem fabricar falha; a falha "da execução" é do núcleo.
3. **A linha `FAILURE` da própria execução** (`src` igual ao nome do módulo) não tem rota: `is_execution_level = true`.
4. **A rota é a da última requisição, não a da falha.** O log não amarra a verificação à rota; a última requisição anterior é a melhor aproximação conferida.
5. **`time` não é horário.** Nos logs observados serve só de ordem. O horário da execução é `testInfo.started`.
6. **JSON quebrado com HTML válido** lê pelo HTML. Só quando nada foi lido o erro de JSON aparece.
7. **O mesmo log em `.json` e `.html`** não gera duas execuções: o HTML só é lido quando nenhum JSON deu log.
8. **Links no corpo do chamado vêm redigidos** (`[URL REDACTED]`) no app do Caetano. Este contrato não lê link; recebe o arquivo já baixado.
9. **Link expirado.** Se `downloaded_at` for posterior a `link_valid_until`, o contrato **não falha** (o arquivo está em mãos), mas inclui em `warnings` da primeira execução (ou em `read_errors`, se não houver execução) o aviso `Download depois da validade do link (<link_valid_until>)`.
10. **Retenção.** O contrato não aplica retenção. O núcleo grava no E1 e aplica D9: enquanto o chamado estiver aberto e por 12 meses depois do encerramento, com `E1.expire(sha256, data)`.
11. **Produto do módulo é proposta.** Ver a nota do mapa.

## Vigilância em produção

**Schema:** a saída confere com os tipos e enums acima. `has_log = true` exige `executions` com pelo menos um item; `has_log = false` exige `executions` e `tests` vazias e `overall_result = null`.

**Invariantes:**

- `checks_passed ≤ checks_total` em toda execução.
- `checks_total` é igual à quantidade de linhas `is_check` da execução.
- `not_understood_count == 0`: nos logs reais conferidos em 18/11/2026, o leitor entendeu todas as linhas. Valor maior que zero **alerta** (formato novo), mas **não** reprova a coleta.
- `module` presente em toda execução (log sem `testName` alerta).
- `result` de execução `FAILED` com zero linhas `FAILURE` é válido (vira falha da execução no núcleo); não reprova.
- `evidence.content_sha256` com 64 caracteres hexadecimais; `source_url` e `downloaded_at` presentes quando `origin_kind = link`.
- `must_store = true` implica que o núcleo gravou no E1 (o núcleo confere o SHA-256 devolvido pelo `put`).

**Volume:**

- Todo chamado FVP aberto deveria ter log lido (`has_log = true`) ou ser marcado "sem log". Mais de 20% dos chamados FVP abertos sem log, depois de 19/10/2026, é esperado e vem do link; o alerta é por **aumento** em relação à coleta anterior.
- Linhas por log: o log real traz da ordem de dezenas a centenas de verificações; zero linhas com `has_log = true` é suspeito. (Faixa não medida, ver "Para validar", item 9.)
- Tamanho do arquivo: acima de 500 MiB, o F1 já recusa o download.

## Conformidade

Fonte simulada: arquivos em pasta, gerados pela homologação. Marca fictícia `MarcaFicticia`, host `api.dreambank.com.br`, módulo `fvp-accounts_api_core_test-module`. Todo texto e dado pessoal é fictício: e-mail `pessoa.ficticia@exemplo.com.br`, CPF `123.456.789-09`.

Massa-base `LOG_REPROVADO` (`testInfo`: `testName = fvp-accounts_api_core_test-module`, `started = 2026-11-10T10:00:00.123456789Z`, `status = FINISHED`, `result = FAILED`, `discoveryUrl = https://auth.dreambank.com.br/orgs/MarcaFicticia/.well-known/openid-configuration`):

| índice | time | entrada |
|---|---|---|
| 0 | 1 | `src = <módulo>`, `result = INFO`, `msg = Teste iniciado` |
| 1 | 2 | `src = BuildRequestObject`, `result = INFO`, `msg = PAR`, `request_uri = urn:ietf:params:oauth:request_uri:abcdef1234567` |
| 2 | 3 | requisição `GET https://api.dreambank.com.br/marca/open-banking/accounts/v2/accounts/3fa85f64-5717-4562-b3fc-2c963f66afa6/transactions?page=1` (sem `result`) |
| 3 | 4 | `EnsureResourceResponseCodeWas200`, `SUCCESS`, `ok` |
| 4 | 5 | `GetAccountTransactionsOASValidatorV2n4`, `FAILURE`, `Field 'codeISPB' is required when field 'partieCnpjCpf' is present`, `obtained status = 200` |
| 5 | 6 | `EnsureCpf`, `FAILURE`, `Documento 123.456.789-09 de pessoa.ficticia@exemplo.com.br não confere` |
| 6 | 7 | requisição `GET https://api.dreambank.com.br/marca/open-banking/consents/v3/consents/urn:dreambank:C1DD33123` |
| 7 | 8 | `EnsureMatchingFAPIInteractionId`, `WARNING`, `Mismatch between interaction IDs` |
| 8 | 9 | `CheckAmountOfFailures`, `FAILURE`, `2 falhas` |
| 9 | 10 | `ResultadoNovo`, `ESTRANHO`, `?` |
| 10 | 11 | `src = <módulo>`, `result = FINISHED`, `msg = Teste encerrado` |

| # | Cenário | Fonte simulada | Saída esperada |
|---|---|---|---|
| 1 | Caminho feliz: zip com JSON, HTML, `.sig` e print, anexo do chamado | `evidencia.zip` com `test-log-x.json` (`LOG_REPROVADO`), `test-log-x.html` (mesmas entradas), `test-log-x.json.sig` e `print.png`; `origin = {kind: ticket_attachment, ticket_id: "900001", attachment_file_id: "9000010000_-1"}` | `has_log = true`, `overall_result = FAILED`, uma execução `fvp_json` (o HTML é ignorado): `module = fvp-accounts_api_core_test-module`, `product = null`, `started_at = 2026-11-10T10:00:00Z`, `status = FINISHED`, `result = FAILED`, `brand = marcaficticia`, `checks_total = 5`, `checks_passed = 1`, `not_understood_count = 1`, `warnings = ["Resultado desconhecido 'ESTRANHO' em ResultadoNovo"]`. `tests` com 9 linhas, `sequence` 0, 1, 3, 4, 5, 7, 8, 9, 10; linha 3: `SUCCESS`, `route = GET /accounts/v2/accounts/{id}/transactions`, `api_family = accounts`; linha 4: `FAILURE`, mesma rota, `obtained_status = "200"`, `error_signature = "GetAccountTransactionsOASValidator: Field 'codeISPB' is required when field 'partieCnpjCpf' is present"`; linha 5: `message = "Documento <documento> de [e-mail removido] não confere"`; linha 7: `WARNING`, `route = GET /consents/v3/consents/{id}`, `api_family = consents`; linha 8: `is_summary = true`, `is_check = true`, `error_signature = null`; linha 9: `result = UNRECOGNIZED`, `raw_result = ESTRANHO`; linhas 0 e 10: `is_execution_level = true`, `route = null`; linha 1: `route = null` (o `urn:` não é requisição). `evidence.must_store = false`, `content_sha256` igual ao SHA-256 do zip |
| 2 | Execução aprovada | JSON solto com `result = PASSED`, uma requisição `GET .../accounts/v2/accounts/<uuid>/transactions` e `EnsureResourceResponseCodeWas200 SUCCESS` | `has_log = true`, `overall_result = PASSED`, `checks_total = 1`, `checks_passed = 1`, `tests` com uma linha `SUCCESS`, `container = json` |
| 3 | Execução interrompida | JSON com `status = INTERRUPTED`, `result = "UNKNOWN"`, uma requisição e `EnsureX` `SUCCESS` | `result = INTERRUPTED`, `overall_result = INTERRUPTED`, `not_understood_count = 0` (o valor `UNKNOWN` é aceito em silêncio) |
| 4 | Resultado da execução desconhecido e log vazio | JSON com `result = "QUEBRADO"`, `results = []` | `result = UNKNOWN`, `not_understood_count = 1`, `warnings = ["Resultado da execução desconhecido: 'QUEBRADO'"]`, `tests` vazio |
| 5 | Log antigo só com HTML | zip com `log.html` (mesmas entradas de `LOG_REPROVADO`, sem `time`) e `a.png` | `format = fvp_html`; `module`, `brand`, `result`, `checks_total`, `checks_passed`, `not_understood_count` e `tests` (campos de linha, exceto `log_time = null`) iguais aos do cenário 1; `started_at = null` |
| 6 | Zip só com prints | zip com `tela.png` e `outro.json` (`{"a": 1}`) | `has_log = false`, `executions = []`, `tests = []`, `overall_result = null`, sem erro |
| 7 | JSON inválido e HTML válido no mesmo zip | `test-log.json` com `{quebrado` e `test-log.html` válido | `has_log = true`, `format = fvp_html`, `read_errors` com uma mensagem que cita `test-log.json` e `JSON inválido` |
| 8 | JSON inválido sem outro log | zip só com `test-log.json` = `{quebrado` | erro `LOG_UNREADABLE` |
| 9 | Zip corrompido | arquivo `.zip` com os bytes `PK\x03\x04 nada` | erro `ZIP_INVALID` |
| 10 | Dois logs no mesmo zip | `a.json` = aprovado (cenário 2) e `b.json` = `LOG_REPROVADO` | `executions` com 2 itens (`execution_index` 0 e 1), `overall_result = FAILED`; as 10 linhas em `tests`, 1 com `execution_index = 0` e 9 com `execution_index = 1` |
| 11 | Entradas fora de ordem | entradas com `time` 3 (`CallProtectedResource`, `FAILURE`, `msg = "Call to protected resource https://api.dreambank.com.br/open-banking/customers/v2/personal/identifications?page=1 failed - api.dreambank.com.br: System error"`) e `time` 1 (requisição `GET .../customers/v2/personal/identifications`) | `sequence` da falha = 1; `route = GET /customers/v2/personal/identifications`; `message = "Call to protected resource /customers/v2/personal/identifications failed - <host>: System error"`; `error_signature = "CallProtectedResource: Call to protected resource /customers/v2/personal/identifications failed - <host>: System error"` |
| 12 | Dado pessoal não vaza | `LOG_REPROVADO` com `request_headers.authorization = "Bearer eyJhbGciOiJQUzI1NiJ9.eyJzdWIiOiIxIn0.ficticio"`, `request_body` com CPF `12345678909`, `owner.sub = usuario-ficticio` | A saída serializada não contém `Bearer`, `eyJ`, `12345678909`, `123.456.789-09`, `pessoa.ficticia`, `usuario-ficticio` nem `consentUrl` |
| 13 | Log por link, dentro da validade | `source_address = log.zip` (cenário 1), `origin = {kind: link, ticket_id: "900001", source_url: "https://logs.exemplo.test/l/ABC123", downloaded_at: "2026-11-20T14:05:00Z", link_issued_at: "2026-11-12"}` | `evidence.origin_kind = link`, `must_store = true`, `source_url` e `downloaded_at` copiados, `link_valid_until = 2026-11-27`, sem aviso de validade |
| 14 | Log por link baixado depois da validade | Como o 13 com `downloaded_at = 2026-11-28T09:00:00Z` | A leitura **não falha**; `executions[0].warnings` inclui `Download depois da validade do link (2026-11-27)` |
| 15 | Link sem os dados do download | `origin = {kind: link, ticket_id: "900001"}` | erro `ORIGIN_INVALID` |
| 16 | Módulo mapeado | JSON com `testName = fvp_automatic-payments_api_sweeping-accounts-core_test-module_v2` | `product = "Pagamentos - Transferência Inteligente"` na execução e em cada linha |
| 17 | Módulo do teste negativo e módulo semelhante | JSON com `testName = fvp-optimised-journey_automatic-pix_test-module-v1`; outro com `automatic-payments_api_automatic-pix-scheduling_1-2_test-module_v2-3` e outro com `AUTOMATIC-PAYMENTS_API_AUTOMATIC-PIX-SCHEDULING` | `product = null` nos três (o negativo é proposital; o `v2-3` e a caixa alta não casam) |
| 18 | Extensão desconhecida | arquivo `evidencia.pdf` | `has_log = false`, `container = other`, sem erro |
| 19 | Execução com FAILURE da própria execução | JSON com uma requisição e `src = <módulo>`, `FAILURE`, `Timeout` | linha com `is_execution_level = true`, `route = null`, `api_family = null`, `result = FAILURE`, `error_signature = "fvp-accounts_api_core_test-module: Timeout"` |

## Para validar

Conflitos entre o v1 e o app do Caetano, e lacunas. Cada item com as opções e uma recomendação.

- [ ] **1. Quem guarda o log por link, e quem chama o repositório de evidências.** D8 a D10 decidem guardar o log que chega por link, mas não dizem quem chama `E1.put`. A implementação da fonte não deve acessar o banco, e o E1 é um contrato à parte.
  - **Opção A:** a implementação grava no E1 e devolve o hash.
  - **Opção B:** a implementação só devolve `content_sha256` e `must_store`, e o núcleo grava (`E1.put`) e confere o hash.
  - **Recomendação:** B, como escrito. Mantém a fonte sem efeito colateral e a homologação sem o E1.
- [ ] **2. Dois leitores de log, com objetivos diferentes.** O v1 lê o `test-log-*.json` da FVP (JSON primeiro, HTML nos zips antigos) e devolve falhas por linha. O app do Caetano não tem leitor de `test-log`: analisa HTML genérico de relatório de testes (CONTRATO-EVIDENCE-001, parsing de HTML "P0") e JSON como P1, sem os formatos próprios da FVP.
  - **Opção A:** F2 substitui, para a FVP, a análise genérica do Caetano.
  - **Opção B:** F2 convive com a análise genérica: ela fica como enriquecedor do núcleo para qualquer HTML que F2 recuse (`has_log = false`).
  - **Recomendação:** B. F2 é determinístico e conferido em anexos reais; o genérico fica como camada de IA/achados sobre o que F2 não entende.
- [ ] **3. Regras de mascaramento do erro.** O v1 mascara e-mail (`[e-mail removido]`), CPF e CNPJ **com pontuação** (`<documento>`), URN, UUID, números longos e URL na assinatura. O Caetano redige e-mail, CPF com ou sem pontuação, URL inteira, querystring e JWT (`[EMAIL REDACTED]`, `[CPF REDACTED]`, `[URL REDACTED]`...), mas não o número longo nem o UUID. O contrato usa a **união**, com os marcadores do v1, e troca URL por **rota** (não por `[URL REDACTED]`), porque a rota é o dado de interesse.
  - **Opção A:** manter a união como escrito.
  - **Opção B:** usar só o redator do Caetano.
  - **Opção C:** usar só o do v1.
  - **Recomendação:** A. Muda para quem hoje depende do formato do v1 (CPF sem pontuação passa a ser `<documento>`, antes `<n>`).
- [ ] **4. Como obter o conteúdo do link.** O link exige login no diretório (TOTP, perfis `PFVPC`/Certification Manager, aceite de termos a cada login), e a ferramenta não documenta API nem token (ADR-0044 e ADR-0042 do Caetano). O Caetano resolveu com **upload manual**: o usuário baixa pelo link e envia o arquivo ao app. O v1 não trata link: depois de 19/10/2026, o chamado FVP novo não terá log para ler e aparecerá como "chamado sem log".
  - **Opção A:** F2 só lê o arquivo; o "obter" por link é fluxo manual do operador (como o Caetano).
  - **Opção B:** um contrato de "obter" por link, com a credencial do diretório (depende de aval de segurança e de TOTP).
  - **Recomendação:** A agora. B só se a Estrutura liberar acesso por token. Registrar o impacto no v1: o "chamado sem log" cresce depois de 19/10.
- [ ] **5. Formato do arquivo baixado pelo link.** Nenhum dos dois repositórios traz amostra de log baixado por link. Se vier em outro formato (por exemplo, só HTML, só PDF ou um JSON diferente), F2 devolve `has_log = false`.
  - **Recomendação:** obter 1 arquivo real anonimizado e acrescentar o cenário; até lá, o contrato assume o mesmo `.zip`/`.json`.
- [ ] **6. O link como segredo.** O link pode ser a credencial do acesso ao log (token na URL). O spec manda o banco guardar "o link de origem".
  - **Opção A:** gravar o link como está, com acesso restrito e fora de logs e telas.
  - **Opção B:** gravar o link sem a query e sem o fragmento.
  - **Recomendação:** B se o token estiver na query, A senão; depende de ver um link real. Em qualquer caso, nunca em log nem na interface.
- [ ] **7. Mapa de módulo para produto.** O mapa é **proposta pendente de validação** (ADR-0040, status `PROPOSED_PENDING_OFFICIAL_VALIDATION`). Dois pontos em aberto: (a) a validação contra a página FVP `2065305925`; (b) onde o mapa mora. D12 e D13 colocam dados de referência em `reference/`, e D3 diz que a fonte devolve o dado da fonte.
  - **Opção A:** manter o mapa no contrato (como aqui) e `product` na saída.
  - **Opção B:** mover o mapa para `reference/` e deixar F2 sem `product`; o núcleo resolve.
  - **Recomendação:** A agora (o usuário pediu o mapa exato no contrato, e a tabela tem 5 linhas) e B quando existir `reference/`. A fonte de verdade passa a ser a versão do mapa (`fvp-module-product-proposal-20261119`).
- [ ] **8. Unidade e significado de `time`.** Nos logs reais, `time` serve de ordem, mas a unidade (ms desde o início do teste? epoch?) não está documentada em nenhum dos repositórios. O contrato só devolve o `time` bruto e o `started_at` da execução como horário.
  - **Recomendação:** confirmar com um log real anonimizado; se for epoch em ms, acrescentar `occurred_at` por linha por revisão.
- [ ] **9. Volume e massa real.** O v1 conferiu os formatos com anexos reais (18/11/2026, `nao_entendidas = 0`), mas nenhum dos dois repositórios documenta a quantidade de linhas por log nem quantos chamados FVP por semana.
  - **Recomendação:** medir nas três primeiras coletas e fixar os limiares da vigilância.
- [ ] **10. Módulo no log e módulo no chamado.** O módulo vem do `testInfo.testName` no log (F2) e do campo `CustomColumn210sr` no chamado (F1, `fvp_test_module`). Pelos exemplos são do mesmo formato, mas **a igualdade não foi conferida** nos dados reais.
  - **Recomendação:** o núcleo compara os dois e alerta se divergirem; o mapa (item 7) vale para o do log, e o do chamado serve de contraprova.
- [ ] **11. Colisão de nomes de módulo na tabela.** Dois módulos do mapa (`automatic-payments_api_automatic-pix-scheduling_1-2_test-module_v2-2` e `automatic-payments_api_automatic-pix-scheduling`) apontam para o mesmo produto, e outros três módulos não têm produto. Se a FVP lançar módulo novo, `product = null` até alguém atualizar o mapa.
  - **Recomendação:** o mapa é fechado, como o catálogo de fontes (D2); módulo novo exige mudar este contrato.

## Origem

**v1 (`sentinela-opf-v1`):**

- `docs/arquitetura.md`, seção "MQD e FVP": formato conferido com anexos reais em 18/11/2026 (linhas `SUCCESS`, `INFO`, `FAILURE`, `INTERRUPTED`, `FINISHED`; `testInfo.result` ausente na execução interrompida; zip com prints), leitura do `test-log-*.json` primeiro e do HTML nos zips antigos, `CheckAmountOfFailures` como resumo, rota da última requisição HTTP, "só a execução reprovada vira chamado", chave estável (ids por `{id}`, versão do validador fora do tipo).
- `sentinela/service_desk/mqd_fvp.py`:
  - constantes `RESULTADOS_LINHA`, `RESULTADOS_VERIFICACAO`, `RESULTADOS_APROVADOS`, `RESULTADOS_EXECUCAO` (ordem do pior ao melhor), `VERIFICACOES_RESUMO`, `LIMITE_MEMBRO_ZIP`, `TAMANHO_TIPO`, `TAMANHO_DESCRICAO`;
  - `limpar`, `_parece_id`, `rota_da_url`, `marca_da_url`, `_sem_url_nem_host`, `_iso_flexivel`;
  - `_processar_entradas` (ordem por `time`, atualização da rota antes do resultado, contagem de verificações), `_concluir_execucao`, `ler_fvp_json`, `_LeitorLogHtml`, `ler_fvp_html`, `_ler_zip`, `_juntar`, `ler_log_fvp`.
- `tests/test_mqd_fvp.py`: massa `log_fvp`, `LOG_REPROVADO`, `LOG_APROVADO`, `log_html`, `zip_de`, e os testes de leitura (JSON, HTML, ordem por `time`, interrompida, zip com JSON quebrado, só prints, dois logs, zip corrompido).
- `sentinela/http_publico.py`: `EMAIL` e `EMAIL_MASCARADO`.

**App do Caetano (`openfinance-incident-intelligence`):**

- `adr/0040-fvp-modulo-produto-e-sem-falha-atual.md` e `packages/core/TicketTestContext.cs` (`ProductReference`, `ProductMappingVersion`, `FvpSourcePageId`, campo `CustomColumn210sr`): mapa exato de módulo para produto e os módulos deixados de fora.
- `adr/0044-solicitacao-de-logs-fvp-a-estrutura.md`, "Revisão 2 (2026-11-21)": Informa nº 964 (link, 15 dias, LGPD), upload manual, aviso de validade; `packages/core/LocalEvidence.cs` e `apps/api/StructureRequests.cs` (`Upload`: SHA-256, antivírus, limites, só a análise é mantida).
- `contracts/attachment-evidence-pipeline.md`: análise genérica de anexos e HTML.
- `packages/core/Analysis.cs`: regras do redator de PII.
- `docs/dominio/esteira-sustentacao.md` (§4.5): triagem FVP.
- `docs/dominio/classificacao-jev.md`: uso do módulo como evidência de produto.
