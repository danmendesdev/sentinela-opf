# S2: Issue no GitHub

Situação: ativa. **Todo o contrato é proposta**: não existe implementação anterior, nem no v1 nem no app do colega. O que vem de um fato está dito em "Origem".

## Resumo

O núcleo pede a criação de uma issue num repositório do GitHub a partir de:

- um **problema** detectado (o agrupamento de incidentes e detecções que o núcleo mostra na tela); ou
- um **item do roadmap** (a lista de adequações que o núcleo projeta a partir das publicações do regulador).

Pela D14, é um conector de saída distinto. O roadmap é mostrado na tela, e o envio **não é automático por padrão**: o normal é uma pessoa confirmar o envio de cada pedido. O conector só cria a issue e informa o resultado; o núcleo monta o título e o corpo, decide quando enviar, guarda o vínculo e acompanha o estado.

O conector tem duas operações: `create_issue` e `get_issue_status`. Não edita, comenta, fecha nem apaga issue.

## Forma do destino

API REST do GitHub (`https://api.github.com`, ou a do GitHub Enterprise Server da companhia, que muda o endereço-base para `https://<host>/api/v3`; ver "Para validar", item 1). Todas as chamadas levam `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28` e `Authorization: Bearer <token>`.

### Criar a issue

```
POST {source_address}/repos/{owner}/{repo}/issues
{"title": "...", "body": "...", "labels": ["...", "sentinela-opf"], "assignees": ["..."]}
```

Resposta 201 com `number`, `html_url`, `url`, `state` e `created_at`.

### Procurar issue já criada (reconciliação)

```
GET {source_address}/repos/{owner}/{repo}/issues?labels=sentinela-opf&state=all&sort=created&direction=desc&per_page=100&page=<n>
```

A listagem (diferente da busca) é consistente logo depois da criação. O conector percorre até 3 páginas e procura, no corpo de cada issue, a marca descrita em "Idempotência". A resposta do GitHub também lista pull requests, e o conector ignora os itens que têm a chave `pull_request`.

### Ler o estado

```
GET {source_address}/repos/{owner}/{repo}/issues/{number}
```

## Entrada

Configuração do conector:

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | URL base da API. Na homologação, aponta para o GitHub simulado. |
| allowed_repositories | list<string> | sim | Repositórios (`owner/name`) em que o conector pode criar issue. Pedido para outro é recusado. |

Credenciais: `github_token`: token de uma GitHub App instalada, ou token de acesso fino, com permissão de escrita em issues **só** nos repositórios da lista. Nome proposto.

## Operações

### create_issue

Pedido, `issue_request`:

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| idempotency_key | string | sim | Chave estável da origem, por exemplo `problem:<id>` ou `roadmap_item:<id>:<versão>`. De 1 a 100 caracteres, só letras, números, `:`, `_`, `-` e `.`. |
| origin | object | sim | De onde vem o pedido: `kind` (`problem` ou `roadmap_item`), `id` (string) e `url` (link para a tela do núcleo, opcional). |
| repository | string | sim | `owner/name`, tem de estar em `allowed_repositories`. |
| title | string | sim | De 1 a 256 caracteres, depois de aparado. |
| body | string | sim | Markdown, de 1 a 60000 caracteres (o GitHub aceita até 65536; o resto é reserva para a marca de idempotência). |
| labels | list<string> | não | Rótulos pedidos (até 10). O conector sempre acrescenta `sentinela-opf`, sem repetir. |
| assignees | list<string> | não | Logins do GitHub (até 10). Login inválido é ignorado pelo GitHub sem erro; o conector devolve o que ele registrou. |
| trigger | enum | sim | `user` (uma pessoa confirmou) ou `automatic` (o núcleo enviou por regra, só se a configuração permitir). |
| confirmed_by_user | boolean | com `trigger=user` | Deve ser `true`. |
| actor_id | string | com `trigger=user` | Quem confirmou. Só auditoria. |
| text_version | string | sim | Versão do texto padrão que o núcleo usou. Só auditoria. |

Resposta, `issue_result`:

| Campo | Tipo | Descrição |
|---|---|---|
| issue_number | integer | Número da issue no repositório. |
| issue_url | string | Endereço de navegação (`html_url`). |
| repository | string | O repositório, como pedido. |
| created | boolean | `true` se esta chamada criou a issue; `false` se a reconciliação encontrou uma issue com a mesma chave. |
| state | enum | `open` ou `closed`. |
| labels | list<string> | Rótulos registrados. |
| assignees | list<string> | Logins registrados. |
| created_at | datetime | Criação da issue, com fuso. |

#### Idempotência

- O conector acrescenta ao fim do corpo uma linha oculta: `<!-- sentinela-opf:key=<idempotency_key> -->`. Um corpo recebido que já contém a sequência `sentinela-opf:key=` é recusado (`invalid_request`).
- **Antes de criar**, o conector faz a reconciliação (listagem com o rótulo `sentinela-opf`, até 3 páginas de 100). Se achar uma issue com a mesma marca, devolve-a com `created=false` e não faz POST.
- Limite conhecido: uma issue mais antiga do que as 300 mais recentes com o rótulo não é encontrada, e a chave poderia gerar uma segunda issue. Proposta: a chave do núcleo inclui um identificador que muda quando o item muda de forma relevante, e o núcleo guarda o `issue_number` ao receber o resultado, para nunca pedir duas vezes a mesma origem.
- **Resultado desconhecido** (falha de rede, tempo esgotado, ou 5xx depois do POST): `unknown_outcome`. A issue pode existir. O núcleo pode repetir o mesmo pedido: a reconciliação a encontra, e a chamada devolve `created=false`. O conector em si não retenta.

#### Regras

- Prazo de 30 segundos por chamada.
- `trigger=user` com `confirmed_by_user` diferente de `true` é recusado. `trigger=automatic` só é aceito se o núcleo o declarar na configuração (`allow_automatic`, desligado por padrão, D14).
- O conector não lê o corpo para decidir nada nem o reescreve, só confere tamanho e a marca.

### get_issue_status

Entrada: `repository` (na lista permitida) e `issue_number` (integer).

Resposta, `issue_status`:

| Campo | Tipo | Descrição |
|---|---|---|
| issue_number | integer | O número pedido. |
| state | enum | `open` ou `closed`. |
| state_reason | enum | `completed`, `not_planned`, `reopened` ou vazio. |
| closed_at | datetime | Fechamento, com fuso. Vazio se aberta. |
| updated_at | datetime | Última atualização. |
| labels | list<string> | Rótulos atuais. |
| assignees | list<string> | Logins atuais. |

Só lê issues dos repositórios permitidos. Se o número for de um pull request (a API do GitHub os expõe como issue), é `not_found`.

## Saída

Erros, `error` com `code` (enum) e `message` (texto para o log, sem o corpo):

| code | Quando | Chamada ao GitHub |
|---|---|---|
| confirmation_required | `trigger=user` sem `confirmed_by_user=true`, ou `trigger=automatic` com `allow_automatic` desligado | não |
| invalid_request | Título ou corpo vazios ou acima do limite; `idempotency_key` fora do formato; marca de idempotência já no corpo; `origin.kind` fora da lista; mais de 10 rótulos ou responsáveis | não |
| repository_not_allowed | `repository` não está em `allowed_repositories` | não |
| unauthorized | O GitHub respondeu 401 (token inválido ou expirado) | sim |
| forbidden | 403 sem sinal de limite de taxa (sem permissão de escrever issue) | sim |
| rate_limited | 429, ou 403 com `x-ratelimit-remaining: 0` ou com `retry-after`. Traz `retry_after_seconds` quando o GitHub informa | sim |
| repository_not_found | 404 ao criar ou listar (o repositório não existe ou o token não o enxerga) | sim |
| issues_disabled | 410: o repositório tem issues desligadas | sim |
| validation_failed | 422 | sim |
| unavailable | 5xx na listagem ou na leitura (nenhuma escrita em risco) | sim |
| unknown_outcome | Falha de rede, tempo esgotado ou 5xx **no POST** | sim |
| not_found | Só em `get_issue_status`: a issue não existe ou é um pull request | sim |

## Semântica e armadilhas conhecidas

- **Dado que não sai.** O núcleo monta o corpo só com o necessário para quem recebe agir: a descrição do problema ou do item de roadmap, a prioridade, o prazo e o link para a tela do núcleo. Não saem: o texto livre de chamado (F1) ou de incidente (F13), o dono e a descrição de risco (F14), o conteúdo de evidência (E1) e qualquer dado de cliente. O conector não valida isso, é regra do núcleo.
- **O rótulo `sentinela-opf`** é criado pelo próprio GitHub se não existir (o token tem permissão de escrita). Se a organização restringir a criação de rótulos, o repositório precisa tê-lo de antemão.
- **Pull request também é issue na API.** Por isso a listagem filtra a chave `pull_request`.
- **Rate limit secundário** do GitHub para criação de conteúdo: o conector não retenta e devolve `rate_limited` com a espera pedida.
- **O estado da issue muda fora do sistema.** O núcleo chama `get_issue_status` quando quiser mostrar o andamento; não há webhook neste contrato.
- **Markdown sem execução:** o conector não renderiza nada, e o corpo é texto do núcleo.

## Vigilância em produção

- Schema: a resposta de criação traz `number` inteiro e `html_url`; o `repository` da resposta é o pedido.
- Invariantes:
  - nenhuma criação em repositório fora de `allowed_repositories`;
  - nenhuma criação com `trigger=automatic` quando `allow_automatic` está desligado;
  - toda issue criada tem o rótulo `sentinela-opf` e a marca de idempotência no corpo;
  - nunca duas issues com a mesma marca no mesmo repositório (conferência periódica por listagem).
- Volume (limites propostos): mais de 20 criações por hora ou por repositório é alerta; `unknown_outcome` em mais de 2 pedidos seguidos é alerta.

## Conformidade

O GitHub simulado guarda cada requisição (método, caminho, query, cabeçalhos e corpo), mantém as issues criadas e responde conforme o cenário. Os pedidos usam dados fictícios.

Pedido base: `idempotency_key=problem:PRB-0001`, `origin={kind: problem, id: PRB-0001, url: https://sentinela.dream-bank.example/problems/PRB-0001}`, `repository=dream-bank/open-finance-backlog`, `title="Disponibilidade da API de contas abaixo da meta"`, `body="Prioridade: alta\nPrazo: 2026-12-15\nDetalhe: https://sentinela.dream-bank.example/problems/PRB-0001"`, `labels=["regulatory"]`, `trigger=user`, `confirmed_by_user=true`, `actor_id=user-001`, `text_version=issue-problem-1`. `allowed_repositories=["dream-bank/open-finance-backlog"]`.

| # | Cenário | GitHub simulado | Saída esperada |
|---|---|---|---|
| 1 | Criação com sucesso | Sem issues; responde 201 com `number=42` | `issue_number=42`, `created=true`, `state=open`. O simulado recebeu: 1 listagem com `labels=sentinela-opf` e 1 `POST /repos/dream-bank/open-finance-backlog/issues`, com `labels` `["regulatory","sentinela-opf"]` e o corpo terminando na marca `<!-- sentinela-opf:key=problem:PRB-0001 -->` |
| 2 | Chamar de novo com a mesma chave | Estado do cenário 1 | `issue_number=42`, `created=false`; nenhum POST |
| 3 | Resultado desconhecido e reconciliação | O simulado cria a issue 43 e corta a conexão antes de responder. Primeira chamada; depois a mesma chamada | Primeira: `unknown_outcome`. Segunda: `issue_number=43`, `created=false`, nenhum segundo POST |
| 4 | Rótulo repetido | `labels=["sentinela-opf","regulatory"]` | O POST leva `["sentinela-opf","regulatory"]`, sem repetição |
| 5 | Repositório fora da lista | `repository=dream-bank/outro` | `repository_not_allowed`; 0 requisições |
| 6 | Sem confirmação | `trigger=user`, `confirmed_by_user=false` | `confirmation_required`; 0 requisições |
| 7 | Automático desligado | `trigger=automatic`, `allow_automatic=false` | `confirmation_required`; 0 requisições |
| 8 | Título fora do limite | `title` vazio e, noutro pedido, com 257 caracteres | `invalid_request` nos dois; 0 requisições |
| 9 | Corpo com a marca já dentro | `body` contendo `sentinela-opf:key=outra` | `invalid_request`; 0 requisições |
| 10 | Token inválido | Responde 401 | `unauthorized` |
| 11 | Sem permissão | Responde 403 sem cabeçalhos de limite | `forbidden` |
| 12 | Limite de taxa | Responde 403 com `x-ratelimit-remaining: 0` e `retry-after: 60` | `rate_limited`, `retry_after_seconds=60` |
| 13 | Repositório inexistente | Responde 404 na listagem | `repository_not_found`; nenhum POST |
| 14 | Issues desligadas | Responde 410 no POST | `issues_disabled` |
| 15 | Rótulo ou campo inválido | Responde 422 | `validation_failed` |
| 16 | Servidor falha no POST | Responde 502 no POST | `unknown_outcome` |
| 17 | Pull request na listagem | A listagem traz um item com `pull_request` e a marca da chave | O item é ignorado; o conector cria a issue (`created=true`) |
| 18 | Estado da issue | `GET .../issues/42` responde `state=closed`, `state_reason=completed`, `closed_at=2026-12-01T12:00:00Z` | `state=closed`, `state_reason=completed`, `closed_at=2026-12-01T09:00:00-03:00` |
| 19 | Número de pull request | `GET .../issues/7` traz `pull_request` | `not_found` |

## Para validar

1. **GitHub.com ou GitHub Enterprise Server?** O endereço-base, a autenticação (GitHub App ou token de acesso fino) e o limite de taxa mudam. Recomendação: o contrato já é neutro (só `source_address`); a decisão vira configuração.
2. **Quais repositórios e que dado pode sair.** Os problemas e o roadmap do Open Finance são dado interno do Dream Bank. Opções:
   - A: só repositórios privados da organização do banco, em lista fechada;
   - B: qualquer repositório que o token alcance.
   - Recomendação: A, com `allowed_repositories` obrigatório (já é). Quem aprova a lista é o responsável pela segurança.
3. **Roadmap: item único ou iniciativa?** O roadmap do núcleo (herdado do app do colega: tema, etapa, marco, ação) tem níveis. Cada issue deveria ser a ação, o marco ou o tema? Recomendação: uma issue por ação (a unidade que alguém executa) e o tema vai no corpo. A decisão é do núcleo, e o contrato não muda.
4. **Vínculo com a hierarquia de issues.** O processo de trabalho usa sub-issue nativo do GitHub (issue filha de uma issue pai). O contrato não cria vínculo. Recomendação: fora do escopo agora; se for preciso, um campo opcional `parent_issue_number` e uma segunda chamada à API de sub-issues.
5. **Limite de busca na reconciliação.** 300 issues recentes com o rótulo é arbitrário. Recomendação: valor da configuração; revisar quando o volume real aparecer.
6. **Automático.** D14 diz "sem envio automático por padrão". Este contrato prevê `trigger=automatic` desligado. Recomendação: manter; ligar só por decisão registrada.
7. **Quem é o `actor_id` no GitHub.** O token é da App ou do usuário? O autor da issue no GitHub será a App, e a pessoa que confirmou só aparece no registro do núcleo. Recomendação: citar `actor_id` na própria issue só se a política da companhia permitir identificar a pessoa.

## Origem

- `sentinela-opf/docs/spec.md`: D14 (conectores distintos, roadmap sem envio automático por padrão), seção 7 ("Issue no GitHub", a especificar).
- Nada existe no v1 nem no app do colega para este conector. Tudo o que está neste contrato é proposta.
- Modelo seguido para chave de correlação e reconciliação antes de criar: `openfinance-incident-intelligence/apps/api/WorkspaceConnectors.cs`, método `SyncAzure` (consulta pela etiqueta de correlação antes de criar), adaptado ao GitHub.
- Modelo seguido para a confirmação por pessoa: `openfinance-incident-intelligence/apps/api/StructureRequests.cs`, método `FollowUp`, e a ADR-0044.
- API do GitHub: documentação pública da API REST (criação e listagem de issues, versão `2022-11-28`).
