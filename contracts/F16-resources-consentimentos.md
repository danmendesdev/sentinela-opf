# F16: Resources e consentimentos

Situação: planejada (pré-requisito: um export agregado dos resources e consentimentos dentro do Dream Bank, v1 #66)

Este contrato é só um esboço (D15). Nada aqui é definitivo, e nenhum campo foi confirmado. Não há conformidade nem vigilância definidas.

## Resumo

A foto dos resources expostos pela API `resources` do Dream Bank e dos consentimentos, **agregada por status e sem dado pessoal**. Serve à tela "Resources e consentimentos" do desenho:

- o ciclo de vida do resource (`AVAILABLE`, `UNAVAILABLE`, histórico elegível);
- a distribuição por status e a evolução no tempo, com o filtro por perfil (PF ou PJ);
- os desafios que a tela destaca (IDs estáveis, disponibilidade regulatória, revalidação).

Hoje não há fonte para o status dos resources do Dream Bank. Pela D11, é uma fonte interna, integrada dentro da companhia. Pela D15, entra no catálogo como planejada.

## Pré-requisito

Um export agregado dos resources e dos consentimentos, dentro do Dream Bank (v1 #66). Sem ele, o contrato não tem como ser verificado.

## Rascunho da saída

Rascunho a partir da issue #66. Os nomes são propostos e nenhum foi confirmado.

| Campo | Tipo | Descrição (rascunho) |
|---|---|---|
| snapshot_date | date | Dia da foto. |
| subject | enum | `resource` ou `consent`. |
| resource_type | string | Tipo do resource (a issue cita "por tipo"). Só quando `subject=resource`. Lista a definir. |
| status | string | Status. Para resource, a issue cita `AVAILABLE` e `UNAVAILABLE`. Para consentimento, a lista é a definir. |
| person_type | enum | `pf` ou `pj`, o perfil. |
| count | integer | Quantidade na combinação acima. |

A issue menciona o status "por tipo e por cliente, agregado". "Por cliente" não pode virar identificador de cliente: o esboço assume contagem, não lista de clientes.

## O que falta definir

- A lista dos tipos de resource e a dos status de consentimento. O padrão do Open Finance tem uma lista de status de consentimento; é preciso conferir qual vale e se o Dream Bank usa alguma extensão.
- O que é "histórico elegível" do resource: um status, uma janela de tempo ou outra coisa.
- Se a fonte entrega a foto do dia, ou também o histórico (a "evolução" que a tela mostra), e quem guarda a série.
- Se a agregação por "cliente" significa por perfil (PF ou PJ), por marca ou por outro corte.
- Como garantir que a agregação não identifica cliente (tamanho mínimo de grupo, por exemplo).
- Forma da fonte (API ou export), entrada, credencial, cursor, fuso e periodicidade.
- Os "desafios" da tela (IDs estáveis, revalidação): são dado desta fonte ou análise do núcleo?
- Regras de vigilância e cenários de conformidade, depois que o resto estiver definido.

## Para validar

- [ ] Quando o export existir, decidir foto do dia versus histórico. Enquanto isso, nada a decidir.

## Origem

- `sentinela-opf-v1` issue #66 (contexto, especificação em rascunho e pré-requisito).
- `sentinela-opf/docs/spec.md`: D11, D15 e a linha F16 do catálogo.
