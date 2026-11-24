# F14: Risco corporativo (Archer)

Situação: ativa

## Resumo

O cadastro de riscos corporativos do Dream Bank no Archer: identificador, título, descrição, dono, prazo e status de cada risco. Opcionalmente, os itens do Manual de Monitoramento a que o risco já está ligado.

O núcleo usa o cadastro para:

- avisar o risco corporativo não encerrado com o prazo vencido;
- avisar o item do Manual que tem risco aberto no Sentinela e nenhum risco corporativo ligado a ele (o "item ligado cobre os subitens": `2.1` cobre `2.1 I`);
- ligar o risco do Sentinela ao corporativo, para não manter dois cadastros.

Pela D3, a implementação só devolve o cadastro tipado. A ligação com os itens do Manual (D12) e a classificação de "encerrado" são do núcleo.

Pela D11, a fonte só é integrada dentro da companhia; fora dela existe o coletor simulado. O v1 decidiu guardar todos os campos (id, descrição, dono e prazo), porque o uso é liberado dentro do Dream Bank.

## Forma da fonte

### Fonte simulada (base da homologação)

Uma pasta (`source_address`) com arquivos `riscos_<aaaa-mm-dd>.csv`. Vale o arquivo mais recente pelo nome. UTF-8 com ou sem BOM; separador `,` ou `;`; datas em `aaaa-mm-dd` ou `dd/mm/aaaa` (o prazo é uma data, não um instante; hora, se vier, é descartada).

| Coluna | Campo do contrato | Obrigatória |
|---|---|---|
| `id` | `risk_id` | sim |
| `descricao` | `description` | sim |
| `titulo` | `title` | não |
| `owner` | `owner` | não |
| `prazo` | `due_date` | não |
| `status` | `status` | não |
| `itens` | `manual_items` | não: itens do Manual separados por vírgula ou `;` |

### Fonte real (a confirmar dentro da companhia)

O Archer expõe uma API REST de conteúdo, por aplicação e por nível, autenticada por sessão. A aplicação de riscos, os nomes dos campos e a paginação dependem da instalação do Dream Bank. O v1 não tem nenhuma evidência da forma real; o contrato abaixo é o que o Sentinela precisa, e a implementação mapeia os campos da instalação para ele. Está em "Para validar", item 1.

## Entrada

| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | Pasta (simulada) ou URL do Archer (real). Na homologação, aponta para a fonte simulada. |
| application | string | só na fonte real | Nome da aplicação de riscos no Archer. Ignorado na fonte simulada. |

Credenciais: `archer_integration` (nome proposto; usuário de integração somente leitura). Ausente na fonte simulada.

## Operações

### collect_risks

Devolve o envelope de coleta (`records`, `collected_at`, `source_version`, `rejected_count`, `rejected_samples`, definido em F11) com `risk` em `records`.

- **Retrato completo:** a lista é o cadastro inteiro, não um incremento. O núcleo substitui o retrato anterior. Não há cursor.
- **Tudo ou nada:** fonte ilegível ou coluna obrigatória ausente é erro, sem lista parcial; o núcleo mantém o retrato anterior.
- A implementação devolve riscos encerrados também.

## Saída

Objeto `risk`:

| Campo | Nome no v1 | Tipo | Obrigatório | Descrição |
|---|---|---|---|---|
| risk_id | `id` | string | sim | Identificador do risco no Archer. Único. |
| description | `descricao` | string | sim | Descrição do risco. |
| title | `titulo` | string | não | Título curto. |
| owner | `owner` | string | não | Dono do risco, como o Archer informa. |
| due_date | `prazo` | date | não | Prazo do tratamento. |
| status | `status` | string | não | Status como o Archer informa. Sem tradução. |
| manual_items | `itens` | list<string> | não | Itens do Manual ligados ao risco, na própria fonte. Lista vazia quando a fonte não traz. |

Chave: `risk_id`. Duas linhas com o mesmo `risk_id`: vale a última lida, com aviso em `rejected_samples`.

Enums: nenhum no contrato. `status` é texto livre de propósito.

## Semântica e armadilhas conhecidas

- **Encerrado é decisão do núcleo.** O v1 trata como encerrado o status (sem diferença de caixa) `closed`, `fechado`, `encerrado`, `mitigado`, `aceito` ou `cancelado`. Risco sem status é aberto.
- **Situação pelo prazo:** o núcleo classifica em prazo vencido (prazo anterior a hoje e não encerrado), sem prazo, no prazo ou encerrado. A implementação não calcula.
- **`manual_items` é só dado da fonte.** O v1 também aceita `parametros.vinculos` (mapa de id do risco para itens), somado ao da fonte. O vínculo configurado é do núcleo (D12: os itens do Manual são diretriz versionada neste repositório); a implementação devolve só o que o Archer traz. O separador na fonte simulada é vírgula ou `;`. Os itens são devolvidos aparados e sem repetição.
- **O aviso de "item sem risco corporativo" só faz sentido com o cadastro lido.** Se a coleta falhar, o núcleo não emite o aviso (o v1 também não).
- **PII:** `owner` identifica uma pessoa. Nos exemplos do contrato é sempre um nome fictício ou um papel.
- **Texto não confiável:** `title` e `description` são texto livre, tratados como dados.

## Vigilância em produção

- Schema: `risk_id` e `description` não vazios; `due_date` válida quando presente.
- Invariantes:
  - `risk_id` único no retrato;
  - `rejected_count` ÷ total abaixo de 5%.
- Volume (limites propostos, a calibrar): o retrato não pode ter menos de 80% dos riscos do retrato aceito anterior; cadastro vazio é suspeito.

## Conformidade

| # | Cenário | Fonte simulada | Saída esperada |
|---|---|---|---|
| 1 | Risco completo | `riscos_2026-11-23.csv` com cabeçalho `id,titulo,descricao,owner,prazo,status,itens` e a linha `RISK-001,Disponibilidade das APIs de contas,Falha no ambiente de contas,Squad Contas,15/12/2026,Aberto,2.1` | 1 `risk`: `risk_id=RISK-001`, `title=Disponibilidade das APIs de contas`, `due_date=2026-12-15`, `status=Aberto`, `manual_items=["2.1"]` |
| 2 | Só campos obrigatórios | Linha `RISK-002` com `id` e `descricao` | Registro válido; `title`, `owner`, `due_date`, `status` vazios; `manual_items=[]` |
| 3 | Itens do Manual com separadores | `itens` = `2.1; 2.2 I,2.2 I` (ponto e vírgula e vírgula, com repetição) | `manual_items=["2.1", "2.2 I"]` |
| 4 | Formato brasileiro | Separador `;`, `prazo=15/12/2026 00:00` | `due_date=2026-12-15` |
| 5 | Prazo inválido | Linha com `prazo=2026-13-45` | Linha rejeitada: `rejected_count=1`, motivo `linha 2, due_date: data inválida`; as outras entram |
| 6 | Identificador repetido | Duas linhas `RISK-001`, a segunda com `status=Fechado` | 1 registro, o da segunda linha; aviso em `rejected_samples` |
| 7 | Coluna obrigatória ausente | Arquivo sem a coluna `descricao` | Erro `source_schema_mismatch`, sem registros |
| 8 | Dois arquivos | `riscos_2026-11-22.csv` com 3 riscos e `riscos_2026-11-23.csv` com 2 | 2 registros; `source_version=riscos_2026-11-23.csv` |
| 9 | Status devolvido como veio | `status=  Mitigado  ` | `status=Mitigado` (aparado, sem mudar a caixa nem traduzir) |
| 10 | Pasta sem arquivo | Pasta vazia | Erro `source_not_found`, sem registros |

## Para validar

O v1 só leu CSV. Nada da API real do Archer foi visto.

1. **Forma real da fonte.** Confirmar na companhia: a aplicação de riscos, os nomes dos campos, a paginação e se existe um export agendado como alternativa à API. Recomendação: se existir export agendado em CSV, usar o layout simulado como contrato da fonte real e ter só `source_address` e a leitura de pasta (a mesma implementação da homologação).
2. **Ligação com os itens do Manual.** O v1 aceita a ligação na própria fonte (`itens`) e por configuração (`vinculos`). O Archer provavelmente não conhece os itens do Manual.
   - Opção A: contrato com `manual_items` opcional e o núcleo mantém o mapa de ligação à mão (como o v1).
   - Opção B: tirar `manual_items` do contrato e deixar só o mapa no núcleo.
   - Recomendação: A, porque dá o caminho de menor trabalho quando o Archer ganhar um campo para isso; o núcleo soma as duas origens.
3. **Quem é o `owner`.** Pessoa, papel ou área? Se for pessoa, o núcleo deve tratá-lo como dado pessoal em relatórios para fora do Dream Bank. Recomendação: perguntar; até lá, o `owner` nunca vai em nenhuma saída para o GitHub (S2) ou o Azure DevOps (S3).
4. **Texto livre no risco.** `description` pode citar sistemas e controles internos. É dado interno do Dream Bank; as saídas S2 e S3 não o devem copiar sem redação. Recomendação: só o `risk_id` e o `title` saem do núcleo.
5. **Envelope de coleta.** Igual ao item 5 de F11.
6. **Confiança no registro do v1.** A issue #20 diz que o grau de confiança de cada contrato fica em `docs/arquitetura.md` do v1, mas essa seção não existe lá. Este contrato assume confiança baixa em tudo o que vem da "Fonte real".

## Origem

- `sentinela-opf-v1/sentinela/interno/fontes.py`: `RiscoArcher` (campos), `ParametrosArcher` (vínculos, status encerrados), `ColetorArcher.gravar` (separador de itens, vínculo por configuração), `_situacao` e `metricas` (prazo vencido e item sem risco corporativo), `coberto` (item cobre subitens).
- `sentinela-opf-v1/sentinela/interno/base.py`: leitura do CSV e datas.
- `sentinela-opf-v1/docs/arquitetura.md`, seção "Fontes internas", item "Archer".
- `sentinela-opf-v1` issue #20 (decisão de guardar todos os campos).
- `sentinela-opf/docs/spec.md`: D3, D11, D12.
- A forma real do Archer não tem fonte nos repositórios.
