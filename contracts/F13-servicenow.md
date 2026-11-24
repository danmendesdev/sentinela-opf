# F13: Incidente e mudança do ServiceNow

Situação: ativa

## Resumo

Duas coleções do ServiceNow do Dream Bank:

- **Incidentes:** os incidentes de TI do banco, com estado, prioridade, grupo, item de configuração (CI) e categoria.
- **Mudanças (*change requests*):** o que foi implantado e quando, com o CI e, quando existir, a versão. É o que diz quando cada versão de uma API subiu.

O núcleo usa o incidente aberto como incidente a triar (no item do Manual configurado, ou fora do Manual se não houver) e cita a mudança que subiu uma versão ao explicar um desvio de versão (cruzamento com F11). Pela D3, a implementação só devolve o dado tipado; a lista de estados "encerrado" e o item do Manual são do núcleo.

Não confundir com o Service Desk da Estrutura (SysAid, F1), que é outro sistema, com outro dono.

Pela D11, esta fonte só é integrada dentro da companhia; fora dela existe o coletor simulado.

## Forma da fonte

### Fonte simulada (base da homologação)

Uma pasta (`source_address`) com dois tipos de arquivo CSV, no layout do v1. Vale o arquivo mais recente de cada tipo pelo nome. UTF-8 com ou sem BOM; separador `,` ou `;`; datas em `aaaa-mm-dd[Thh:mm[:ss]][fuso]` ou `dd/mm/aaaa[ hh:mm[:ss]]`, e sem fuso valem como Brasília. O v1 gera a massa no formato de um export brasileiro (`;` e `dd/mm/aaaa`).

`incidentes_<aaaa-mm-dd>.csv`:

| Coluna | Campo do contrato | Obrigatória |
|---|---|---|
| `numero` | `number` | sim |
| `titulo` | `title` | sim |
| `estado` | `state` | sim |
| `descricao` | `description` | não |
| `prioridade` | `priority` | não |
| `aberto_em` | `opened_at` | não |
| `resolvido_em` | `resolved_at` | não |
| `grupo` | `assignment_group` | não |
| `item_configuracao` | `configuration_item` | não |
| `categoria` | `category` | não |

`mudancas_<aaaa-mm-dd>.csv`:

| Coluna | Campo do contrato | Obrigatória |
|---|---|---|
| `numero` | `number` | sim |
| `estado` | `state` | sim |
| `titulo` | `title` | não |
| `item_configuracao` | `configuration_item` | não |
| `versao` | `version` | não |
| `implantado_em` | `deployed_at` | não |
| `planejado_em` | `planned_at` | não |

### Fonte real (inferida, a confirmar dentro da companhia)

A Table API do ServiceNow: `GET /api/now/table/incident` e `GET /api/now/table/change_request`, com `sysparm_query`, `sysparm_fields`, `sysparm_limit` e `sysparm_offset`, autenticação por OAuth ou usuário de integração. Resposta `{"result": [ ... ]}`. Os campos prováveis:

| Contrato | Incidente | Mudança |
|---|---|---|
| number | `number` | `number` |
| title | `short_description` | `short_description` |
| description | `description` | |
| state | `state` | `state` |
| priority | `priority` | |
| opened_at | `opened_at` | |
| resolved_at | `resolved_at` | |
| assignment_group | `assignment_group` | |
| configuration_item | `cmdb_ci` | `cmdb_ci` |
| category | `category` | |
| planned_at | | `start_date` |
| deployed_at | | `work_end` ou `end_date` ou `closed_at` (a confirmar) |
| version | | sem campo padrão (ver "Para validar", item 2) |
| updated_at | `sys_updated_on` | `sys_updated_on` |

Dois cuidados da Table API: com `sysparm_display_value=true` os campos de referência e de estado vêm como rótulo (por exemplo `Resolved`), e sem ele vêm como código; e os campos de data e hora vêm em UTC no formato `aaaa-mm-dd hh:mm:ss`. Nada disso foi visto na fonte real.

## Entrada

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Pasta (simulada) ou URL da instância do ServiceNow (real). Na homologação, aponta para a fonte simulada. |
| updated_since | datetime | não | Devolve só os registros atualizados a partir deste instante (`sys_updated_on` na fonte real). Sem o parâmetro, devolve a carga completa dentro de `max_age_days`. Proposta. |
| max_age_days | integer | não | Na carga completa, idade máxima do registro pelo `updated_at` (ou `opened_at` se não houver). Padrão proposto: 90. |
| configuration_items | list<string> | não | Se informado, só registros cujo `configuration_item` (sem diferença de caixa) esteja na lista. O núcleo passa os componentes de F11. O v1 prevê que, com a leitura direta da API, a busca seja feita pelo componente. |

Credenciais: `servicenow_integration` (nome proposto; usuário ou cliente OAuth de integração, somente leitura). Ausente na fonte simulada.

## Operações

### collect_incidents

Devolve o envelope de coleta (`records`, `collected_at`, `source_version`, `rejected_count`, `rejected_samples`, definido em F11) com `incident` em `records`.

- **Modo incremental** (`updated_since` informado): devolve incidentes criados ou alterados desde o instante. O núcleo atualiza pelo `number` e vê um incidente fechar pela mudança do `state` e do `resolved_at`.
- **Modo carga completa** (sem `updated_since`): devolve todos os incidentes dentro de `max_age_days`. Na fonte simulada, o arquivo é sempre o retrato inteiro, e `updated_since` é ignorado (o v1 substitui a tabela a cada leitura).
- A implementação não filtra por estado: devolve abertos e encerrados.

### collect_changes

Devolve o envelope com `change` em `records`, com as mesmas regras de modo e de filtro de `collect_incidents`.

## Saída

### incident

| Campo | Nome no v1 | Tipo | Obrigatório | Descrição |
|---|---|---|---|---|
| number | `numero` | string | sim | Número do incidente (por exemplo, `INC0010001`). Não assumir formato. Único. |
| title | `titulo` | string | sim | Descrição curta. |
| state | `estado` | string | sim | Estado como a fonte mostra (rótulo, no idioma da fonte). Sem tradução. |
| description | `descricao` | string | não | Texto livre. Pode conter dado pessoal (ver "Para validar", item 4). |
| priority | `prioridade` | string | não | Prioridade como a fonte informa. |
| opened_at | `aberto_em` | datetime | não | Abertura, com fuso. |
| resolved_at | `resolvido_em` | datetime | não | Resolução, com fuso. Vazio enquanto aberto. |
| assignment_group | `grupo` | string | não | Grupo de atendimento. |
| configuration_item | `item_configuracao` | string | não | Item de configuração (CI) afetado. É a chave de ligação com o componente de F11. |
| category | `categoria` | string | não | Categoria. |
| updated_at | (novo) | datetime | não | Última atualização na fonte. Proposta: serve de cursor. Vazio na fonte simulada, se o arquivo não trouxer. |

Chave: `number`.

### change

| Campo | Nome no v1 | Tipo | Obrigatório | Descrição |
|---|---|---|---|---|
| number | `numero` | string | sim | Número da mudança (por exemplo, `CHG0020001`). Único. |
| state | `estado` | string | sim | Estado como a fonte mostra. |
| title | `titulo` | string | não | Descrição curta. |
| configuration_item | `item_configuracao` | string | não | CI ou sistema afetado. |
| version | `versao` | string | não | Versão que a mudança implantou, sem o `v` do início. |
| deployed_at | `implantado_em` | datetime | não | Quando a mudança foi implantada. Vazio se ainda não foi. |
| planned_at | `planejado_em` | datetime | não | Quando foi planejada. |
| updated_at | (novo) | datetime | não | Como em `incident`. |

Chave: `number`.

Enums: nenhum no contrato. `state`, `priority` e `category` são texto livre de propósito.

## Semântica e armadilhas conhecidas

- **O estado de encerramento é do núcleo.** O v1 trata como encerrado o estado (sem diferença de caixa) `resolved`, `closed`, `canceled`, `cancelled`, `resolvido`, `fechado`, `encerrado` ou `cancelado`, ou qualquer incidente com `resolved_at` preenchido. A implementação não classifica.
- **Fuso:** datas sem fuso na fonte simulada valem Brasília. Na fonte real, a Table API devolve UTC: a implementação converte e devolve sempre `datetime` com fuso (ver "Para validar", item 3).
- **Número não é numérico.** Preservar como texto.
- **CI vazio:** incidente sem `configuration_item` não se liga a um componente. É válido, e o núcleo o deixa sem domínio.
- **A mudança diz quando a versão subiu.** O núcleo a cita pela `version` e pelo `configuration_item`. Mudança sem `version` não serve a esse cruzamento, mas é válida.
- **Reabertura:** um incidente que volta a abrir muda o `state` e limpa o `resolved_at`. No modo incremental isso chega como atualização.
- **Texto não confiável:** `title` e `description` são texto livre de usuários. O núcleo os trata como dados, nunca como instrução.

## Vigilância em produção

- Schema: `number`, `title` e `state` presentes em incidente; `number` e `state` em mudança; datas válidas; `resolved_at` não anterior a `opened_at`.
- Invariantes:
  - `number` único na coleta;
  - com `updated_since`, nenhum registro com `updated_at` anterior ao parâmetro;
  - `deployed_at` e `planned_at`, quando ambos existem, estão na mesma data ou em datas próximas (diferença acima de 30 dias é aviso).
- Volume (limites propostos, a calibrar):
  - carga completa sem nenhum incidente num dia útil é suspeito;
  - queda acima de 50% no total de incidentes da carga completa, contra a coleta anterior aceita;
  - `rejected_count` ÷ total abaixo de 5%.

## Conformidade

Nos cenários, o cabeçalho do CSV segue a ordem das colunas das tabelas de "Forma da fonte", e as linhas mostradas são só os valores. Dados fictícios.

| # | Cenário | Fonte simulada | Saída esperada |
|---|---|---|---|
| 1 | Incidente aberto | `incidentes_2026-11-23.csv`: `INC0010001;Lentidão na API de contas;Em andamento;;2;23/11/2026 09:15;;Plataforma Contas;dream-accounts-api;Disponibilidade` | 1 `incident`: `state=Em andamento`, `opened_at=2026-11-23T09:15:00-03:00`, `resolved_at` vazio, `configuration_item=dream-accounts-api` |
| 2 | Incidente resolvido | Linha com `estado=Resolvido`, `aberto_em=22/11/2026 08:00`, `resolvido_em=22/11/2026 10:30` | `resolved_at=2026-11-22T10:30:00-03:00`; `state` devolvido como veio (`Resolvido`) |
| 3 | Campos opcionais vazios | Linha só com `numero,titulo,estado` | Registro válido; todos os opcionais vazios |
| 4 | Mudança com versão | `mudancas_2026-11-23.csv`: `CHG0020001;Implantado;Subir contas v2.1.0;dream-accounts-api;v2.1.0;22/11/2026 22:00;20/11/2026 18:00` | 1 `change`: `version=2.1.0`, `deployed_at=2026-11-22T22:00:00-03:00`, `planned_at=2026-11-20T18:00:00-03:00` |
| 5 | Mudança sem implantação | Linha com `implantado_em` vazio e `estado=Agendado` | `deployed_at` vazio; registro válido |
| 6 | Filtro por CI | `configuration_items=["dream-accounts-api"]`; três incidentes com CI `dream-accounts-api`, `Dream-Accounts-API` e `dream-cards-api` | 2 registros (a comparação ignora a caixa) |
| 7 | Número repetido | Duas linhas com `INC0010001`, a segunda com estado `Resolvido` | 1 registro, o da segunda linha; aviso em `rejected_samples` |
| 8 | Data inválida | Linha com `aberto_em=31/02/2026` | Linha rejeitada: `rejected_count=1`, motivo `linha 2, opened_at: data inválida`; as outras entram |
| 9 | Coluna obrigatória ausente | `incidentes_*.csv` sem a coluna `estado` | Erro `source_schema_mismatch`, sem registros |
| 10 | Arquivo de mudanças ausente | Pasta só com `incidentes_*.csv`; `collect_changes` | Erro `source_not_found` em `collect_changes`; `collect_incidents` não é afetada |
| 11 | Número não é número | `numero=CHG-007/2026` | Registro com `number=CHG-007/2026`, texto preservado |

## Para validar

Tudo o que o v1 sabe desta fonte foi inferido de exports em CSV. O v1 nunca viu a API.

1. **Forma real e escopo da coleta.** Confirmar: a API usada (Table API ou outra), o método de autenticação, e se a coleta pode filtrar por CI. Sem filtro, o banco inteiro de incidentes da companhia entra. Recomendação: o filtro `configuration_items` é obrigatório na fonte real (lista dos componentes de F11), para só trazer o que o Open Finance usa.
2. **Onde está a versão da mudança.** Não existe campo padrão de "versão implantada" em `change_request`. O v1 supõe uma coluna `versao`.
   - Opção A: campo personalizado do ServiceNow.
   - Opção B: a versão está no título (`short_description`) e a implementação a extrai por regra configurável.
   - Opção C: não existe, e o cruzamento de F11 usa só a data de implantação.
   - Recomendação: perguntar a quem mantém o ServiceNow. Se for B, a extração é do núcleo (heurística de texto), não da implementação, e `version` fica vazio na saída.
3. **Fuso das datas.** A Table API devolve UTC, e o export brasileiro do v1 é Brasília. Recomendação: a implementação converte sempre para `datetime` com fuso, e a conformidade inclui um cenário com a fonte em UTC quando a fonte real for conhecida.
4. **Texto livre e dado pessoal.** `description` pode ter nome ou documento de cliente. O v1 grava o texto como veio (a regra da #54 foi afrouxada, e a #20 diz que dentro do Dream Bank isso é liberado). A pendência da spec sobre o `Chamado` (gravar tudo ou redigir antes) vale aqui também.
   - Opção A: gravar como veio.
   - Opção B: o núcleo redige antes de gravar.
   - Opção C: o contrato deixa `description` de fora.
   - Recomendação: B, na mesma decisão do `Chamado`, para as duas fontes terem a mesma política. A implementação não redige.
5. **Incremental ou carga completa.** O v1 sempre lê o retrato inteiro de um arquivo. Na API, a carga completa de 90 dias pode ser pesada. Recomendação: a primeira coleta é completa, as seguintes usam `updated_since` com margem de 1 hora sobre o último `updated_at` recebido.
6. **Envelope de coleta.** Igual ao item 5 de F11.
7. **Confiança no registro do v1.** A issue #20 diz que o grau de confiança de cada contrato fica em `docs/arquitetura.md` do v1, mas essa seção não existe lá. Este contrato assume confiança baixa em tudo o que vem da "Fonte real".

## Origem

- `sentinela-opf-v1/sentinela/interno/fontes.py`: `IncidenteServiceNow`, `Mudanca`, `ParametrosServiceNow` (estados encerrados, item), `ColetorServiceNow.gravar` e `retratos` (incidente aberto vira incidente a triar).
- `sentinela-opf-v1/sentinela/interno/base.py`: leitura do CSV, datas e números.
- `sentinela-opf-v1/sentinela/interno/massa.py`: formato de export brasileiro da massa do ServiceNow (`;` e `dd/mm/aaaa`).
- `sentinela-opf-v1/docs/arquitetura.md`, seção "Fontes internas", item "ServiceNow", e seção "Domínios e responsáveis" (o `item_configuracao` como chave de ligação).
- `sentinela-opf-v1` issue #20.
- `sentinela-opf/docs/spec.md`: D3, D11 e a pendência sobre o `Chamado`.
- A forma real (Table API do ServiceNow) é inferência deste contrato, a partir da documentação pública da API; não há fonte nos repositórios.
