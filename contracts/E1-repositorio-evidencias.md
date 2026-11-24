# E1: Repositório de evidências

Situação: ativa

## Resumo

Guarda o conteúdo bruto que serve de evidência, fora do banco. O caso de uso que existe hoje é o log da FVP que chega por link (D8): o link expira em 15 dias (Informa nº 964) e o log serve para contestar o Service Desk. O banco do núcleo guarda só a referência.

O contrato tem três operações: `put(conteúdo) → sha256`, `get(sha256) → conteúdo` e `expire(sha256, data)`. O endereço do conteúdo é o próprio SHA-256: o nome prova a integridade, e o mesmo conteúdo gravado duas vezes vira um só objeto.

Duas implementações cumprem o mesmo contrato (D10), e a mesma suíte de conformidade roda contra as duas:

- **`disk`:** uma pasta em disco, agora e em desenvolvimento e homologação.
- **`object_store`:** o armazenamento de objetos da companhia, com imutabilidade e expiração, depois.

Regras que vêm da spec:

- **A retenção é aplicada pelo núcleo (D9):** o log fica enquanto o chamado estiver aberto e por mais 12 meses depois do encerramento. O núcleo calcula a data e chama `expire`. O repositório não conhece chamado.
- **O banco guarda só a referência:** o chamado, o SHA-256, a data e hora do download, o link de origem e a data de expiração. O repositório não guarda nenhum desses metadados além da data de expiração.

## Forma do destino

### Implementação `disk`

Uma pasta raiz (`source_address`), com esta organização:

```
<root>/
  objects/<aa>/<sha256>             o conteúdo; <aa> são os 2 primeiros caracteres do hash
  expiry/<sha256>                   arquivo de texto com a data de expiração (aaaa-mm-dd), se houver
  tmp/                              gravações em andamento
```

- **Gravação atômica:** o conteúdo é escrito em `tmp/`, o hash é conferido, e o arquivo é movido com `rename` para `objects/<aa>/<sha256>`. Um objeto nunca aparece pela metade. Se o destino já existe, o arquivo temporário é descartado.
- **Imutabilidade:** o objeto é criado somente leitura (modo `0444`). Nenhuma operação do contrato altera um objeto existente.
- **Expiração:** `expire` grava a data em `expiry/<sha256>`, também de forma atômica. A leitura confere a data a cada `get`: o objeto vencido deixa de ser acessível mesmo se o arquivo ainda existir. A remoção física é uma varredura interna (ver "Semântica").
- **Relógio:** a implementação recebe o relógio por configuração, para a conformidade controlar o tempo.

### Implementação `object_store` (depois)

Um bucket do armazenamento de objetos da companhia. Chave do objeto = o SHA-256. Requisitos:

- imutabilidade do objeto (modo de retenção do armazenamento, ou política equivalente), para ninguém sobrescrever nem apagar antes do prazo;
- expiração por regra de ciclo de vida (*lifecycle*), com a data vinda de `expire`;
- criação condicional (só se não existir) no `put`, para o mesmo conteúdo não gerar duas versões.

O produto, a API e as credenciais são da companhia e ainda não são conhecidos (ver "Para validar", item 1).

## Entrada

Configuração da implementação, comum às duas:

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | `disk`: pasta raiz. `object_store`: endereço do bucket. Na homologação, aponta para uma pasta ou um bucket efêmero. |
| max_size_bytes | integer | sim | Tamanho máximo de um conteúdo. O valor é da configuração do núcleo (ver "Para validar", item 3). |
| clock | função | não | Fornece "agora" (`datetime` com fuso). Padrão: relógio do sistema. A conformidade injeta um relógio falso. |

Credenciais: `evidence_store` (só no `object_store`; nome proposto, nunca o valor). Ausente no `disk`.

## Operações

Todas as operações falham com um erro da tabela de erros (ver "Saída"). Nenhuma retenta sozinha.

### put

Entrada: `content` (bytes).

Saída (`put_result`):

| Campo | Tipo | Descrição |
|---|---|---|
| sha256 | string | SHA-256 do conteúdo, 64 caracteres hexadecimais em minúsculas. |
| size_bytes | integer | Tamanho do conteúdo. |
| already_existed | boolean | `true` se o conteúdo já estava guardado e acessível (gravação repetida). |
| expires_at | date | Data de expiração em vigor, ou vazia se não houver. |

Regras:

- Conteúdo vazio (0 bytes) é recusado com `empty_content`. O hash do conteúdo vazio nunca é gravado.
- Conteúdo acima de `max_size_bytes` é recusado com `content_too_large`.
- **Gravação repetida é idempotente:** o mesmo conteúdo devolve o mesmo `sha256`, com `already_existed=true`, sem criar segundo objeto, sem mudar o conteúdo e sem mudar a data de expiração.
- Gravação concorrente do mesmo conteúdo termina com um só objeto, e as duas chamadas têm sucesso.
- **Conteúdo vencido:** se o mesmo hash existe mas já expirou (a remoção física ainda não ocorreu), o objeto vencido é tratado como inexistente. O `put` o cria de novo, sem data de expiração, e devolve `already_existed=false`.

### get

Entrada: `sha256` (string).

Saída: `content` (bytes), exatamente os que foram gravados.

Regras:

- Hash fora do formato (não são 64 hexadecimais em minúsculas): `invalid_hash`.
- Hash que não existe: `not_found`.
- Objeto expirado: `content_expired`, mesmo que ainda exista fisicamente.
- Antes de devolver, a implementação confere que o SHA-256 do conteúdo lido é o `sha256` pedido; se não for, `integrity_failure`. Isso protege contra corrupção silenciosa.

### expire

Entrada: `sha256` (string), `expires_at` (date).

Saída: `expire_result` com `sha256` e `expires_at` (a data em vigor).

Regras:

- **Granularidade e fuso:** a data é em Brasília (`America/Sao_Paulo`). O objeto continua acessível durante todo o dia `expires_at` e deixa de ser acessível às 00:00 do dia seguinte.
- Hash fora do formato: `invalid_hash`. Hash que não existe: `not_found`. Objeto já expirado: `content_expired`.
- **Data no passado:** `expires_at` anterior ao dia corrente (em Brasília) é recusada com `expiry_in_past`. A data de hoje é aceita (o objeto expira à meia-noite).
- **A data só pode andar para a frente:** se já existe uma data, a nova não pode ser anterior a ela (`expiry_cannot_shorten`). Uma data igual à atual é aceita e não muda nada. Isso casa com a imutabilidade do armazenamento de objetos, e cobre o chamado reaberto (o núcleo estende a data).
- Chamar `expire` num conteúdo sem data a define pela primeira vez.
- O conteúdo sem data nunca expira.

## Saída

Erros de qualquer operação: objeto `error` com `code` (enum) e `message` (texto em português para o log, sem o conteúdo nem o hash completo).

| code | Quando | Operações |
|---|---|---|
| invalid_hash | `sha256` não tem 64 caracteres hexadecimais em minúsculas | get, expire |
| not_found | nenhum objeto com esse hash | get, expire |
| empty_content | conteúdo com 0 bytes | put |
| content_too_large | conteúdo maior que `max_size_bytes` | put |
| content_expired | o objeto passou da data de expiração | get, expire |
| expiry_in_past | `expires_at` anterior ao dia corrente | expire |
| expiry_cannot_shorten | `expires_at` anterior à data já em vigor | expire |
| integrity_failure | o conteúdo lido não bate com o hash | get |
| storage_unavailable | o armazenamento não respondeu ou recusou a escrita | todas |

`storage_unavailable` é o único erro que o chamador pode repetir. Os demais são determinísticos.

## Semântica e armadilhas conhecidas

- **O hash é do conteúdo, não do nome nem da origem.** Dois chamados com o mesmo log compartilham o objeto. Por isso a expiração é por objeto, e o núcleo, ao calcular a data, deve tomar a mais tardia entre todos os chamados que referenciam o hash. O repositório não sabe quem referencia (ver "Para validar", item 2).
- **Varredura de objetos vencidos.** O `disk` remove fisicamente os objetos vencidos numa varredura periódica (ao subir e uma vez por dia). O `object_store` usa a regra de ciclo de vida do armazenamento. A conformidade nunca depende de a varredura ter rodado: depende só do `get`.
- **O repositório não guarda metadados de negócio:** nem o chamado, nem a origem, nem o nome do arquivo, nem a data do download. Essas informações são do banco do núcleo.
- **Conteúdo é opaco.** O repositório não abre o zip nem o JSON, não faz redação de dado pessoal e não analisa. A análise e a redação são do núcleo, antes do `put` quando o dado precisar ser redigido.
- **Os logs da FVP seguem a LGPD** desde 06/10/2026 (dados do testador aparecem parcialmente). Ainda assim, o conteúdo guardado pode ter dado pessoal. O acesso ao repositório é restrito ao núcleo (ver "Para validar", item 4).
- **Sem listagem e sem exclusão.** Não existe operação para listar nem para apagar. O objeto some só por expiração.

## Vigilância em produção

- Schema: toda resposta de `put` traz `sha256` com 64 hexadecimais em minúsculas.
- Invariantes:
  - verificação por amostragem: o núcleo lê uma amostra de objetos por dia e confere o hash (`integrity_failure` é alerta imediato);
  - nenhum objeto sem data de expiração com mais de 24 meses (é sinal de que o núcleo esqueceu de chamar `expire`; limite proposto);
  - nenhum objeto vencido continua acessível.
- Volume: o núcleo registra o número de `put`, de `already_existed` e o total de bytes por dia. Zero `put` num dia com chamado FVP aberto e com log por link é suspeito (limite proposto).

## Conformidade

A suíte roda contra `disk` e `object_store`, com a mesma lista de cenários. Relógio falso inicial: `2026-11-24T10:00:00-03:00`. `max_size_bytes` = 1048576 nos cenários.

Conteúdos de teste (texto UTF-8, sem quebra de linha no fim):

| Nome | Conteúdo | SHA-256 |
|---|---|---|
| `abc` | `abc` | `ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad` |
| `hello` | `hello` | `2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824` |
| `log` | `{"module":"payments","result":"PASSED"}` | `f8cf50f749864b219d3e0ce242b426bc037a4dcaac651037775f7e9e864e0e09` |

| # | Cenário | Passos | Resultado esperado |
|---|---|---|---|
| 1 | Gravar e ler | `put(abc)`; `get(<hash de abc>)` | `put` devolve `sha256=ba7816bf...15ad`, `size_bytes=3`, `already_existed=false`, `expires_at` vazia; `get` devolve os 3 bytes `abc` |
| 2 | Gravação repetida | `put(abc)` duas vezes | As duas devolvem o mesmo `sha256`; a segunda com `already_existed=true`; o repositório tem 1 objeto |
| 3 | Conteúdo vazio | `put` com 0 bytes | Erro `empty_content`; nada é gravado |
| 4 | Conteúdo grande demais | `put` com 1048577 bytes | Erro `content_too_large`; nada é gravado |
| 5 | Hash inexistente | `get(<hash de hello>)` sem ter gravado `hello` | Erro `not_found` |
| 6 | Hash malformado | `get("ABC")`, `get("ba7816bf")` e `get` do hash de `abc` em maiúsculas | Erro `invalid_hash` nas três |
| 7 | Gravação concorrente | 10 `put(log)` simultâneos | Todos têm sucesso e devolvem o mesmo hash; o repositório tem 1 objeto; exatamente um tem `already_existed=false` |
| 8 | Expirar no futuro | `put(abc)`; `expire(<hash>, 2026-11-30)`; `get` com relógio em `2026-11-30T23:59:59-03:00` | `expire` devolve `expires_at=2026-11-30`; `get` devolve `abc` (ainda no dia da expiração) |
| 9 | Depois da expiração | Mesmo estado do cenário 8; avançar o relógio para `2026-12-01T00:00:00-03:00`; `get` | Erro `content_expired` |
| 10 | Expirar no passado | `put(abc)`; `expire(<hash>, 2026-11-23)` | Erro `expiry_in_past`; o conteúdo continua sem data e acessível |
| 11 | Expirar hoje | `put(abc)`; `expire(<hash>, 2026-11-24)` | `expires_at=2026-11-24`; `get` hoje devolve `abc`; com relógio em `2026-11-25T00:00:00-03:00`, `content_expired` |
| 12 | Expirar hash inexistente | `expire(<hash de hello>, 2026-12-31)` sem ter gravado `hello` | Erro `not_found` |
| 13 | Estender a data | `put(abc)`; `expire(<hash>, 2026-12-31)`; `expire(<hash>, 2027-06-30)` | A segunda devolve `expires_at=2027-06-30` |
| 14 | Encurtar a data | Estado do cenário 13; `expire(<hash>, 2026-12-01)` | Erro `expiry_cannot_shorten`; a data em vigor continua `2027-06-30` |
| 15 | Mesma data de novo | `expire(<hash>, 2027-06-30)` duas vezes | As duas têm sucesso, sem mudança |
| 16 | Expirar objeto já expirado | Estado do cenário 9; `expire(<hash>, 2027-01-31)` | Erro `content_expired` |
| 17 | Gravação repetida preserva a data | `put(abc)`; `expire(<hash>, 2026-12-31)`; `put(abc)` | O segundo `put` devolve `already_existed=true` e `expires_at=2026-12-31` |
| 18 | Regravar depois de vencido | Estado do cenário 9 (o objeto ainda existe fisicamente); `put(abc)` | `already_existed=false`, `expires_at` vazia; `get` devolve `abc` |
| 19 | Conteúdo sem data não expira | `put(hello)`; avançar o relógio 10 anos; `get` | Devolve `hello` |
| 20 | Corrupção detectada (só `disk`) | `put(abc)`; alterar o arquivo em `objects/` para outros bytes; `get` | Erro `integrity_failure`. Não se aplica ao `object_store`, que é imutável |
| 21 | Imutabilidade (só `disk`) | `put(abc)`; tentar abrir o arquivo do objeto para escrita | A abertura falha (modo somente leitura) |
| 22 | Armazenamento indisponível | `disk`: raiz sem permissão de escrita; `object_store`: bucket inalcançável; `put(abc)` | Erro `storage_unavailable`; nada fica pela metade (sem arquivo em `tmp/` nem em `objects/`) |

## Para validar

1. **O armazenamento de objetos da companhia.** Qual produto e API? Suporta modo de retenção (imutabilidade) e regra de ciclo de vida por data de expiração? A semântica "a data só anda para a frente" (cenário 14) assume que sim. Recomendação: confirmar com a plataforma; se o produto só aceitar expiração por idade (dias desde a criação) e não por data absoluta, a implementação converte a data em dias e o contrato continua o mesmo.
2. **Mesmo conteúdo, vários chamados.** O endereçamento pelo hash junta os chamados que referenciam o mesmo log. A expiração é por objeto. Opções:
   - A: o núcleo toma a data mais tardia e chama `expire` só quando ela aumenta (como o contrato já permite);
   - B: o repositório conta referências (e deixa de ser um repositório sem metadados).
   - Recomendação: A. Mantém o repositório simples e já funciona com a regra de que a data só avança.
3. **Tamanho máximo.** O app do colega limita o anexo por uma constante de recursos (`AttachmentResourceLimits.MaximumBytes`), mas o valor não foi lido aqui. Recomendação: o núcleo define `max_size_bytes` e o mesmo valor vale para o upload manual de log (ADR-0044, revisão 2).
4. **Controle de acesso e dado pessoal.** O conteúdo é opaco e pode ter dado pessoal parcial do testador. Opções: acesso só pelo núcleo (a recomendação), ou cifrar em repouso na implementação. Recomendação: acesso só pelo núcleo agora, e cifra em repouso decidida junto à plataforma de armazenamento de objetos.
5. **Reabertura do chamado.** O D9 diz "aberto e mais 12 meses depois do encerramento". Enquanto o chamado está aberto, o núcleo não chama `expire`; quando fecha, chama com a data do fechamento mais 12 meses. Se reabrir depois, o núcleo estende a data (permitido). Mas um chamado que fecha e reabre depois do vencimento perdeu o log: o contrato devolve `content_expired`, e o núcleo precisa saber tratar. Recomendação: o núcleo grava a data de expiração na referência e, ao reabrir um chamado cujo objeto já venceu, registra "evidência expirada" em vez de falhar.
6. **Forma de comunicação.** A pendência da spec sobre processo com stdin/stdout ou HTTP vale aqui também. O contrato é independente dela. Recomendação: a mesma decisão das fontes; conteúdo grande vai por fluxo (*stream*), não em memória.

## Origem

- `sentinela-opf/docs/spec.md`: D8 (o log da FVP é guardado), D9 (retenção), D10 (contrato e implementações), seção 6 (Evidências).
- `openfinance-incident-intelligence/adr/0044-solicitacao-de-logs-fvp-a-estrutura.md`, revisão 2: Informa nº 964 (link vale 15 dias; logs seguem a LGPD), upload manual do log, o binário nunca vai para o banco.
- `openfinance-incident-intelligence/apps/api/StructureRequests.cs`, método `Upload`: SHA-256 em minúsculas como identificador do arquivo local, recusa de arquivo vazio ou grande demais, idempotência pelo hash. O app do colega hoje guarda a análise e o hash, não o binário.
- Os valores SHA-256 dos conteúdos de teste foram calculados com `sha256sum`.
- O modelo de pasta em disco, os códigos de erro e a regra de expiração só para a frente são propostas deste contrato.
