# 06: Correlação dos chamados

Como o núcleo junta o que cada fonte leu: chamado, log da FVP, CSV do MQD, painéis, diretório e catálogo. Nenhum contrato descreve isto, porque as fontes devolvem só o dado (D3). O que está aqui é a regra do v1.

Pré-requisitos: `01-sync-orchestration.md` (escopo e retrato), `05-service-desk.md` (chamados, anexos, logs) e, para as seções 6 e 7, `04-dashboards.md`.

Nomes em inglês deste guia que não estão em nenhum contrato (`detection`, `origin_key` etc.) são sugestões até a spec do núcleo existir. Os nomes do v1 vão entre parênteses. Onde entra a triagem por IA e JEV é o item 3 de "Para validar" da spec; aqui só está a triagem por regra do v1.

## 1. Modelo mental

```
dado tipado da fonte ──► detecção ──► incidente ──► problema ──► risco
                         (por coleta) (ocorrência)  (causa)      (o que ameaça a aderência)
```

| Conceito | O que é | Identidade |
|---|---|---|
| detecção | o que uma coleta viu agora | a chave `origem\|rota\|tipo`, dentro do escopo |
| incidente | a ocorrência persistida | escopo + chave, entre os abertos |
| problema | a causa, que junta incidentes | a chave `origem\|rota\|tipo` |
| fila a triar | incidentes sem causa definida | incidente sem problema |

A ideia central: **o chamado não é a causa**. Dez chamados com o mesmo erro na mesma rota são dez incidentes e um problema. A chave precisa ser estável para o décimo primeiro cair no mesmo lugar.

## 2. Ordem de construção

| Marco | Entrega | Aceite |
|---|---|---|
| C1 | motor: detecção → incidente → problema | testes 1 a 8 da seção 10 |
| C2 | repartição dos chamados entre as fontes | 9 e 10 |
| C3 | MQD e FVP viram detecções | 11 a 14 |
| C4 | PCM e IQD com conferência painel × chamado | 15 a 17 |
| C5 | histórico | 18 |
| C6 | domínio e responsável | 19 e 20 |
| C7 | classes e indicadores | 21 |
| C8 | cruzamento interno × público | 22 |
| C9 | riscos | 23 |

## 3. C1: o motor

### Passo 1. A detecção

| Campo | Regra |
|---|---|
| `origin` (origem), `route` (rota), `type` (tipo) | formam a chave; nenhum pode conter `\|` |
| `title` (titulo) | a causa, **sem** número de chamado, data ou contagem; é o título do problema |
| `name` (nome) | o nome do incidente; pode ter número e data |
| `triage` (triar) | verdadeiro quando a fonte não sabe a causa |
| `manual_item` (item) | item do Manual |
| `reference` (referencia) | de onde veio: `chamado:<id>`, `pcm:<d1\|d7>/<dia>`, `iqd:<mês>` |
| `occurred_at` (ocorrido_em) | só data vira 0h de Brasília; `aaaa-mm` vira o dia 1 |
| `regulatory_deadline` (prazo_regulatorio) | só data vira 23:59:59 de Brasília; valor inválido é ignorado, com log |

### Passo 2. Registrar o retrato de um escopo

```python
def register(scope, detections):
    unique = {}
    for d in detections:
        unique.setdefault(d.key, d)            # a primeira detecção da chave vence
    open_by_key = {i.key: i for i in open_incidents(scope)}
    for key, d in unique.items():
        if key in open_by_key:
            refresh(open_by_key[key], d)       # nunca troca o problema dele
        else:
            create_incident(scope, d)          # Passo 3
    for key, incident in open_by_key.items():
        if key not in unique:
            resolve(incident)                  # sumiu do retrato
    recompute_touched_problems()
```

Regras, e por que existem:

1. **O retrato é completo para o escopo.** Incidente aberto que não veio é resolvido.
2. **Escopo não relido não é tocado.** Quem falhou ao ler um escopo **não entrega retrato**. Entregar retrato vazio por falha de leitura resolve tudo por engano; é o erro mais caro deste módulo.
3. **Retrato vazio de propósito** (chamado encerrado, sumido ou fora da categoria) resolve.
4. **Repetir não duplica.** O mesmo retrato duas vezes não cria nem resolve nada.
5. **Incidente resolvido não reabre.** Se a chave volta no mesmo escopo, nasce um incidente novo, e quem reabre é o **problema** (Passo 4). Só os abertos entram na comparação.
6. **O escopo define a granularidade.** Para ter um incidente por chamado, por dia ou por mês, com a mesma chave, o chamado, o dia ou o mês vai no **escopo**, não na chave. Assim a causa continua uma só.
7. **O motor nunca troca o problema de um incidente que já existe.** Se a pessoa moveu o incidente, a decisão dela vale.

### Passo 3. Escolher o problema do incidente novo

- **Sem `triage`:** o problema da chave. Se ele foi juntado a outro (`merged_into`, v1 `agrupado_em`), o destino. Se não existe, cria.
- **Com `triage`:** testa as regras ativas da origem, na ordem de criação. A regra casa por título (contém o texto, com `casefold`) e, se tiver categoria, também pela **rota** da detecção, que nos chamados é a categoria (igual, ou prefixo seguido de ` / `, com espaços e caixa normalizados). A primeira que casar define o problema. Nenhuma: fica na fila a triar.
- O problema da chave acompanha a coleta no título, no item e na última descrição. O problema que veio da triagem ou de um juntar (outra chave) não muda.
- **Decisão manual prevalece:** título ou item editado à mão não é sobrescrito; incidente triado à mão não é pego por regra criada depois.

`casefold` não é `lower`. Em .NET, compare com `StringComparison.OrdinalIgnoreCase` sobre texto normalizado em NFC, e cubra a diferença com testes em português.

### Passo 4. Ciclo de vida do problema

- Recebe incidente estando resolvido, **mesmo fechado à mão**: reabre, soma 1 em `recurrences` (`reincidencias`) e grava o evento `reopened`.
- Sem incidente aberto: resolvido.
- `opened_at` = a menor ocorrência; prazo = o menor entre os incidentes abertos.
- Juntar A em B **achata** a cadeia: quem apontava para A passa a apontar para B. Sem isso, seguir a cadeia entra em laço ou para no meio.

## 4. C2: repartir os chamados

Cada chamado conta numa fonte só. O Service Desk baixa todos, mas **cede** os que outra fonte interpreta melhor:

| Categoria (prefixo de segmento, sem diferenciar maiúsculas) | Dona |
|---|---|
| `Incidentes / Motor de Qualidade de Dados` | MQD |
| `Conformidade / Ferramenta de Validação em Produção` | FVP |
| `Incidentes / Plataforma de Coleta de Métricas` e `Notificação / Plataforma de Coleta de Métricas` | PCM |

- **Prefixo de segmento:** `A / B` casa `A / B` e `A / B / C`, mas não `A / Bx`.
- **Só cede para fonte ativa.** Com o MQD desligado, o chamado volta para a fila do Service Desk em vez de sumir.
- Chamado **não cedido, aberto e visível**: uma detecção com `triage`, escopo `service_desk:chamado/<id>` e rota = categoria.

## 5. C3: MQD e FVP

Escopo por chamado: `mqd:chamado/<id>` ou `fvp:chamado/<id>`. O retrato vem do **log mais recente** do chamado.

| Estado do chamado | Retrato |
|---|---|
| aberto, com log lido | as falhas do log |
| aberto, anexos lidos, nenhum é log | uma detecção `chamado_sem_log`, com `triage` |
| aberto, anexo na fila ou com erro | **nenhum** |
| encerrado, sumido da listagem ou fora da categoria | vazio |

**Chave estável, o ponto que decide se a correlação funciona:**

- ids na rota viram `{id}`;
- a versão do validador sai do `type`;
- URL, host, timestamp e identificadores saem da mensagem.

| Fonte | Título do problema | Item |
|---|---|---|
| MQD | `Erro de qualidade de dados em <rota>: <campo e erro>` | 2.5 |
| FVP | `FVP reprova <rota>: <verificação>` | 2.2 II |

Os contratos já entregam `error_signature` (F3) e a assinatura de falha (F2). Derive a chave delas, e confira com o teste 12 que a mesma falha em outra marca, execução ou versão de suíte cai no mesmo problema.

**Anti-pitch:** se a chave for específica demais, nasce um problema por chamado. Se for genérica demais, causas distintas se misturam e reabrem juntas. Meça: muitos problemas com um incidente só apontam chave específica; um problema com rotas sem relação aponta chave genérica.

## 6. C4: painel × chamado

### PCM (item 2.4)

- Painel e chamado de SLA caem **na mesma chave**: `pcm||reporte_abaixo_meta_<d1|d7>`. O chamado confirma a causa do painel em vez de abrir outra.
- Painel: um escopo por indicador e dia, com janela de 7 dias contada do dia mais recente do painel. Os dias que saem da janela recebem retrato vazio. Chamado: um incidente por indicador.
- Metas: 95% (D+1) e 99% (D+7).
- Conferência linha a linha entre painel e CSV do chamado, tolerância de 0,5 ponto percentual. Divergência é aviso, não incidente.
- Indicador que não foi lido não entrega retrato; o outro segue.

### IQD (item 2.5)

- IQF por família e mês abaixo de 95%, nos últimos 3 meses: `iqf_abaixo_meta`, rota = família, um escopo por mês. Vale a pior instituição.
- Tickets do painel × chamados do Service Desk. O painel é atualizado com atraso; **vale o Service Desk**:

| No painel | No Service Desk | Resultado |
|---|---|---|
| aberto | encerrado | observação (atraso do painel) |
| encerrado | aberto | aviso |
| presente | ausente | observação |
| ausente | aberto, das categorias `Incidentes` ou `Notificação` do MQD, dentro do período do painel | aviso |

Nada desta conferência vira incidente. As demais conferências entre painéis e chamados estão em `04-dashboards.md`, seção 5.

## 7. C5: histórico

A API do SysAid só devolve os chamados abertos e alguns recentes. O histórico (desde 07/2024) vem do painel.

- **Só cresce.** Chamado que some do painel fica com `present = false`; não é apagado.
- **Nada do histórico vira incidente nem reabre problema.** Ele é contexto.
- Conferência dos abertos painel × API: exclua o que mudou na API a partir da data-base do painel, senão todo chamado de hoje parece divergência.
- O detalhe de um problema junta os chamados pela referência `chamado:<n>` e mostra, por categoria: encerrados, abertos, últimos 90 dias e anteriores. **Mesma categoria é contexto, não reincidência.**

## 8. C6: domínio e responsável

A quem pertence o chamado, na ordem; para no primeiro que resolver:

1. API citada por caminho (`/open-banking/<api>/`) ou família citada, procurando na coluna da API, depois no título, depois na descrição.
2. Sem citação: o nome da API sem a versão (corta em `\s+-\s+v?\s*\d`). O responsável é o que aparece com mais frequência nos outros chamados de mesmo nome.
3. Nenhum: **sem domínio**. Não chute.

De um incidente: pela rota, senão API, senão família. A rota casa por segmentos, e `{param}` no mapa casa qualquer valor; a rota canônica descarta o que vem antes de `/open-banking`. De um incidente do ServiceNow: item de configuração = componente.

O mapa rota → componente → squad e BU é mantido à mão neste repositório (D13). Reconstrua o mapa depois de cada sync do diretório e de cada mudança no arquivo.

## 9. C7 a C9: visão, cruzamento e riscos

### Universo da visão

Incidentes do núcleo (menos o espelho do chamado e o ServiceNow) + chamados do histórico (presentes, categoria diferente de Cancelado) + ServiceNow. O espelho do chamado conta **só** na reincidência e na causa mapeada, para o mesmo chamado não contar duas vezes.

| Indicador | Cálculo |
|---|---|
| MTTR | média de dias entre abertura e encerramento dos encerrados no período (chamados e ServiceNow) |
| reincidência | % de problemas com mais de um incidente aberto no período |
| causa mapeada | % de incidentes ativos com problema |

### Classes (a primeira regra que casar)

1. categoria `* / * / Indisponibilidade*` → `outage` (v1 `indisponibilidade`);
2. categoria `* / * / Lentidão*` → `degradation` (`degradacao`);
3. palavras do título: `indisponib`, `indisponív`, `indisponiv`, `fora do ar`, `unavailab`, `availability` → `outage`; `lentid`, `degrada`, `latência`, `latencia`, `tempo de resposta`, `response time`, `slowdown` → `degradation`;
4. categorias `Incidentes / APIs / *`, `Erro na Jornada ou Dados / *`, `Incidentes / Motor de Qualidade de Dados / *`, `Incidentes / Plataforma de Coleta de Métricas / Erros de Desconformidade*`, `Conformidade / Correções Necessárias em APIs / *` → `api_failure` (`falha_api`);
5. origens `mqd`, `fvp`, `cruzamento` com tipo `contrato_divergente`, `dynatrace` e `servicenow` → `api_failure`;
6. `other` (`outras`).

A ordem importa: o título só é olhado depois das categorias específicas. Guarde as regras em arquivo de referência, não em código. Numa regra com mais de um campo, todos precisam casar (padrão fnmatch, sem diferenciar maiúsculas).

### Cruzamento interno × público

| Tipo | Regra | Item |
|---|---|---|
| `versao_atras_do_marco` | versão em produção abaixo da exigida por marco vencido. Só marcos da **mesma major**, sem `-rc`; marco que proíbe uma versão é diferente de marco que exige | 2.2 I |
| `endpoint_ausente_na_marca` | endpoint obrigatório que a marca não publica no diretório | 2.2 I |
| `contrato_divergente` | resposta interna diverge do YAML da versão de referência | 2.2 II |

O marco vem de heurística sobre texto (F8). Só `extracted` entra no cruzamento; `to_review` espera uma pessoa.

### Riscos

- Sinais de fonte: `veredito`, `previa`, `plano`.
- Gatilhos sobre problemas: `antigo` (30 dias), `grande` (10 incidentes abertos), `reincidente` (2 reaberturas em 30 dias). Os limites são configuração.
- `manual`.
- Aceite de até 365 dias; encerra antes se o risco piorar, o marco mudar ou o problema reabrir.
- Avaliado só depois de todas as fontes da sincronização.

## 10. Testes

Massa fictícia, sem rede.

| # | Cenário | Esperado |
|---|---|---|
| 1 | retrato com 2 detecções, repetido | 2 incidentes; segunda vez sem mudanças |
| 2 | segundo retrato com 1 das 2; terceiro com as 2 de novo | a outra é resolvida; depois nasce um incidente novo e o problema reabre |
| 3 | escopo A lido, B falhou | incidentes de B intactos |
| 4 | mesma chave em dois escopos; e duas vezes no mesmo escopo | 2 incidentes e 1 problema; 1 incidente |
| 5 | pessoa move o incidente; nova coleta | continua onde a pessoa pôs |
| 6 | problema fechado à mão recebe incidente | reabre, `recurrences` = 1 |
| 7 | junta A em B e B em C; detecção da chave de A | cai em C |
| 8 | `triage` com duas regras que casam | vale a mais antiga |
| 9 | chamado MQD, com o MQD ativo e depois desligado | na fonte MQD; depois na fila do Service Desk |
| 10 | categoria `A / Bx` com regra `A / B` | não casa |
| 11 | chamado FVP com anexo em erro | nenhum retrato; incidente anterior fica |
| 12 | mesma falha, outra marca e outra versão da suíte | mesmo problema |
| 13 | chamado encerrado | incidente resolvido |
| 14 | anexos lidos, nenhum log | `chamado_sem_log` na fila |
| 15 | PCM no painel e em chamado de SLA | mesmo problema |
| 16 | `d1` ilegível, `d7` lido | `d1` intacto, `d7` atualizado |
| 17 | ticket IQD aberto no painel e encerrado no Service Desk | observação, nenhum incidente |
| 18 | chamado some do histórico | `present = false`, nada reaberto |
| 19 | título cita `/open-banking/accounts/` | domínio de contas |
| 20 | sem citação, e o nome da API tem 3 chamados de um responsável e 1 de outro | o mais frequente |
| 21 | título com "lentidão", categoria `* / * / Indisponibilidade*` | `outage` |
| 22 | marco 3.4.0 vencido; produção 3.3.1 e produção 2.9.0 | a primeira gera detecção; a segunda não (outra major) |
| 23 | problema com 10 incidentes abertos | risco por `grande` |

## 11. Diagnóstico

| Sintoma | Causa provável |
|---|---|
| incidentes resolvidos em massa após uma falha | retrato vazio entregue por quem não leu |
| um problema por chamado | id, versão, URL ou data na chave ou no título |
| problema gigante com rotas sem relação | tipo genérico; a mensagem foi limpa demais |
| chamado conta duas vezes | espelho somado ao histórico |
| chamado sumiu das telas | cedido a fonte inativa |
| PCM com dois problemas para a mesma meta | chaves diferentes no painel e no chamado |
| reabertura a cada sync | o retrato alterna: leitura parcial aceita como completa |
| muitos "sem domínio" | mapa desatualizado, ou prefixo antes de `/open-banking` não removido |

## 12. Origem

`sentinela-opf-v1`: `sentinela/nucleo/motor.py`, `sentinela/coletores.py`, `sentinela/service_desk/mqd_fvp.py`, `sentinela/pcm/coletor.py`, `sentinela/iqd/coletor.py`, `sentinela/visao_incidentes.py`, `config/classificacao_incidentes.yaml`, `config/dominios.yaml`, `docs/arquitetura.md`, `tests/test_nucleo.py`, `tests/test_mqd_fvp.py`, `tests/test_pcm.py`, `tests/test_iqd.py`, `tests/test_historico_chamados.py`, `tests/test_dominios.py` e `tests/test_visao_incidentes.py`.
