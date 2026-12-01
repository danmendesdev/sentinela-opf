# Contratos

Cada fonte do catálogo (`docs/spec.md`, seção 5), o repositório de evidências e cada conector de saída têm um arquivo aqui. Este diretório é a fonte da verdade para qualquer implementação, em qualquer linguagem.

## Arquivos

| Arquivo | Contrato |
|---|---|
| `F1-chamado.md` a `F16-*.md` | fontes do catálogo |
| `QS-obter-quicksight.md` | o "obter" compartilhado dos painéis do QuickSight |
| `E1-repositorio-evidencias.md` | repositório de evidências |
| `S1-*.md` a `S3-*.md` | conectores de saída |

Os contratos dizem **o quê**. O passo a passo de **como** construir está em [`guides/`](../guides/README.md).

## Convenções

- **Texto:** em português do Brasil.
- **Nomes de campos, operações e enums:** em inglês, em `snake_case`, para serem usados como estão em qualquer linguagem.
- **Tipos:** `string`, `integer`, `decimal`, `boolean`, `date` (aaaa-mm-dd), `datetime` (ISO 8601 com fuso), `enum`, `list<T>` e `object`.
- **Datas sem fuso explícito na fonte:** são de Brasília (`America/Sao_Paulo`), e o contrato diz isso.
- **Exemplos e cenários:** só dado fictício. Nada de nome de pessoa real, nem de dado copiado de `data/` do v1, nem de qualquer menção à empresa real (o banco fictício é o **Dream Bank**).

## Modelo de um contrato de fonte

```markdown
# F<n>: <Dado>

Situação: ativa | planejada (pré-requisito: …)

## Resumo
O que é o dado, para que o núcleo o usa e de onde vem.

## Forma da fonte
Como a fonte real se apresenta: endpoints e respostas, layout do arquivo, autenticação.
É a base da fonte simulada da homologação.

## Entrada
| Parâmetro | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| source_address | string | sim | URL, pasta ou arquivo da fonte; na homologação, aponta para a fonte simulada |

Credenciais: só o nome (ex.: `servicedesk`), nunca o valor.

## Operações
Quando há mais de uma (ex.: listar e baixar anexo), uma subseção por operação com a entrada e a saída.

## Saída
| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|

Enums: os valores possíveis e o que cada um significa.

## Semântica e armadilhas conhecidas
Garantias do contrato e o que já se aprendeu sobre a fonte (ex.: filtros que não funcionam, mudanças de formato).

## Vigilância em produção
- Schema: …
- Invariantes: …
- Volume: …

## Conformidade
| Cenário | Fonte simulada | Saída esperada |
|---|---|---|

## Para validar
Conflitos entre o v1 e o app do Caetano, ou lacunas. Cada item com as opções e uma recomendação.

## Origem
De onde veio cada fato: `sentinela-opf-v1/<arquivo>` (seção) ou `openfinance-incident-intelligence/<arquivo>`.
```

Conectores de saída e o repositório de evidências seguem o mesmo modelo. "Forma da fonte" vira "Forma do destino", e a saída é a resposta do destino.
