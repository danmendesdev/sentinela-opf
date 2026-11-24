# F15: Eventos das tags do app e das jornadas

Situação: planejada (pré-requisito: as tags de navegação implementadas no app e um export ou uma API dos eventos, v1 #65)

Este contrato é só um esboço (D15). Nada aqui é definitivo, e nenhum campo foi confirmado. Não há conformidade nem vigilância definidas.

## Resumo

Os eventos das tags de navegação do app do Dream Bank e dos backends de jornada (consentimento, CIBA, pagamento, status). Servem às telas "Jornadas regulatórias" e "Jornadas e funis" do desenho:

- as jornadas obrigatórias, em operação e em evolução;
- o funil de cada jornada, por macroetapa (descobrir, autorizar, confirmar, acompanhar), com a conversão e o canal (App, PF ou PJ);
- a aderência da jornada ao guia de UX.

As jornadas de referência vêm do guia de UX (F10), que já é coletado. Esta fonte traz só o que acontece de fato no app.

Pela D11, é uma fonte interna, integrada dentro da companhia. Pela D15, entra no catálogo como planejada.

## Pré-requisito

Decisão de 23/11/2026 (v1 #20 e #65): as tags de navegação ainda não existem no app, e a fonte fica para um segundo momento. Para ativar este contrato é preciso:

1. as tags implementadas no app;
2. um export ou uma API dos eventos dentro do Dream Bank.

## Rascunho da saída

Rascunho a partir da issue #65. Os nomes são propostos e nenhum foi confirmado.

| Campo | Tipo | Descrição (rascunho) |
|---|---|---|
| journey | string | A jornada (por exemplo, consentimento, CIBA, pagamento, status). Lista fechada a definir. |
| macro_stage | enum | Macroetapa do funil: `discover`, `authorize`, `confirm`, `follow_up`. Os quatro nomes vêm da issue (descobrir → autorizar → confirmar → acompanhar). |
| channel | string | Canal do evento (a issue cita App). Lista a definir. |
| person_type | enum | `pf` ou `pj`, o perfil do cliente na jornada. |
| occurred_at ou period | datetime ou intervalo | Instante do evento ou período do agregado. |
| count | integer | Quantidade de eventos, se a fonte for agregada. |

## O que falta definir

- Se a fonte entrega **evento a evento** ou **agregado por período**. A issue não decide. Recomendação a validar quando o pré-requisito existir: só agregado, para não carregar dado de cliente para o núcleo.
- Os nomes e as definições das tags, e a ligação de cada tag a uma etapa do funil e a uma jornada do guia de UX.
- Se há identificador de sessão, de cliente ou de consentimento nos eventos. Se houver, o contrato precisa dizer como o núcleo evita guardá-lo.
- A lista de jornadas e de canais.
- Se as jornadas "obrigatórias, em operação e em evolução" são dado desta fonte ou configuração do núcleo.
- Como a aderência ao guia de UX é calculada (a issue só diz que depende das tags).
- Forma da fonte (API ou export), entrada, credencial, cursor, fuso e a política de retenção dos eventos.
- Regras de vigilância e cenários de conformidade, depois que o resto estiver definido.

## Para validar

- [ ] Quando o app tiver as tags, decidir se a fonte é de eventos ou agregada (ver acima). Enquanto isso, nada a decidir.

## Origem

- `sentinela-opf-v1` issue #65 (contexto, especificação em rascunho e pré-requisito).
- `sentinela-opf-v1` issue #20 (as tags e as jornadas ficaram para depois).
- `sentinela-opf/docs/spec.md`: D11, D15 e a linha F15 do catálogo.
