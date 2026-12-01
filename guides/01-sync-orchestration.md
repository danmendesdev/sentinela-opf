# 01: Orquestração do sync

Como construir o laço que roda todas as fontes, guarda o cursor de cada uma, isola as falhas e não corrompe o domínio. Nenhum contrato de `contracts/` descreve isto, porque é regra do núcleo. O que está aqui é o comportamento do v1, que já funciona, e vale como ponto de partida.

## 1. O que este guia não decide

- **Como o núcleo chama a implementação** (processo com JSON ou HTTP) é o item 2 de "Para validar" da spec. Aqui ela é só uma função com entrada e saída tipadas.
- **O envelope comum** (`records` e rejeitados) é o item 10.
- **O banco.** O v1 usa SQLite. Onde a decisão depende disso, o guia separa a regra (vale sempre) do mecanismo (só do SQLite).

## 2. Modelo mental

```
sincronizar(fontes pedidas)
  ├─ trava: só uma sincronização por vez
  ├─ grupos em paralelo (até 4); dentro do grupo, em fila pela ordem
  │    └─ por fonte:
  │         1. registra a coleta em_andamento
  │         2. lê o cursor da última coleta com sucesso
  │         3. busca na fonte (rede), sem transação de escrita aberta
  │         4. vigilância: schema, invariantes e volume do contrato
  │         5. grava dado, detecções e cursor numa transação só
  │         6. falhou em qualquer ponto: desfaz só esta fonte e marca erro
  ├─ depois de todas: avalia riscos
  └─ por fim: grava as métricas de cada fonte
```

Vocabulário:

| Termo | Significado |
|---|---|
| coleta | uma execução de uma fonte; tem status, cursor, contagens, erro e duração |
| cursor | texto opaco, com formato definido pela fonte, que diz até onde ela já leu |
| escopo | a parte da fonte que um retrato cobre por inteiro (ver `06-ticket-correlation.md`) |
| retrato | a lista completa das detecções de um escopo numa coleta |
| grupo | fontes que dividem o mesmo servidor ou dependem uma da outra; nunca rodam juntas |

No v1, cada coletor grava o próprio dado dentro da transação da fonte. Na arquitetura nova a implementação **não acessa o banco** (spec, seção 2): ela devolve o dado, e o núcleo grava e traduz em detecções (D3). Ao portar, divida o `coletar` do v1 em três partes:

| Parte do `coletar` do v1 | Onde fica agora |
|---|---|
| requisições, parse e limpeza | implementação da fonte |
| filas (o que baixar agora), tentativas, "sumiu da lista", limites por sync | núcleo, com estado por fonte |
| gravação e detecções | núcleo |

Os contratos F8 e F10 já descrevem essa divisão ("regra do núcleo").

## 3. Passo a passo

### Passo 1. Definir o estado que o núcleo guarda

Para cada coleta: `source_id`, `status` (`running`, `success`, `error`), `started_at`, `finished_at`, `duration_ms`, `cursor`, `items_new`, `items_changed`, `error`. A spec ainda não fixou esses nomes; estes são os usados neste guia.

- **Cursor válido** é o da última coleta com `success`, não o da última coleta.
- **Duração** usa relógio monotônico. Com relógio de parede, um ajuste de hora gera duração negativa.
- **Erro** é truncado (500 caracteres no v1) e nunca traz credencial, corpo de resposta nem URL com token.

**Como saber que deu certo:** depois de um sucesso com cursor `A` e um erro, a coleta seguinte recebe `A`.

### Passo 2. Executar uma fonte isolada

```python
def run_source(source, now):
    run = start_run(source.id, now)                 # grava running e faz commit
    cursor = last_successful_cursor(source.id)
    try:
        result = source.collect(cursor, now)        # só rede e parse
        check_contract(source, result)              # vigilância; reprovou = quarentena
        with transaction():
            save_domain(source, result)
            register_detections(result.snapshots)   # guia 06
            finish_run(run, "success", result.cursor, result.counts)
    except Exception as error:                      # o limite de isolamento é aqui
        finish_run(run, "error", cursor=cursor, error=str(error)[:500])
```

- **Rede antes de gravar.** Se a transação de escrita abrir antes da rede, uma fonte lenta segura as outras.
- **Commit único.** O cursor vai na mesma transação do dado. Cursor gravado antes faz perder itens se o processo morrer no meio. Gravado depois, só repete trabalho, o que é seguro se a gravação for idempotente.
- **Falha de item não é falha de fonte.** Um informe que não baixa, um YAML com 404 ou um chamado com detalhe quebrado viram erro no item, e a coleta segue. Falha estrutural (índice vazio, formato inesperado) é falha de fonte.
- **Lista vazia inesperada é erro.** Índice de informes sem linhas, catálogo sem API, guia sem jornada e listagem de chamados vazia derrubam a coleta. Sem essa regra, uma mudança de layout apaga o domínio em silêncio.

**Como saber que deu certo:** com três fontes em que a segunda lança exceção, a primeira e a terceira terminam com sucesso, a segunda fica em erro, o dado anterior dela continua intacto e o cursor não andou.

### Passo 3. Agrupar e paralelizar

| Grupo | Fontes, na ordem | Por quê |
|---|---|---|
| `portal_confluence` | catálogo de APIs, guia de UX | mesmo servidor; a soma das pausas mantém o ritmo educado |
| `service_desk` | chamados; histórico; MQD; FVP; PCM; IQD; portal de dados; desconformidades; planos; certificações | umas leem o que a anterior gravou (categoria, anexos, chamados abertos) |
| `interno` | CMDB, Dynatrace, ServiceNow, Archer | o catálogo interno vem antes das demais |
| nenhum (cada uma sozinha) | informes, diretório, exportação do QuickSight | servidores distintos e independentes |

Ordem no v1 (`config/fontes.yaml`): catálogo 10, informes 20, diretório 30, guia 40, chamados 50, histórico 55, MQD 60, FVP 70, QuickSight 75, PCM 80, IQD 90, portal de dados 100, desconformidades 105, planos 108, certificações 110, internas 120 a 160.

- Até 4 grupos ao mesmo tempo. Cada grupo tem a própria conexão com o banco.
- **Fonte sem grupo declarado é um grupo de um elemento.**
- Os informes leem o mesmo Confluence, mas numa única requisição; o resto vai para o Mailchimp. Por isso ficam fora do grupo.
- **Os leitores de painel não esperam a exportação em curso.** Eles leem o último dashboard confirmado em disco (`03-quicksight-export.md`). A exportação pode levar horas e não pode atrasar chamados e informes.

**Como saber que deu certo:** um teste com dois grupos usa uma barreira de threads que só libera se os dois estiverem dentro de `collect` ao mesmo tempo. Outro registra início e fim das fontes de um mesmo grupo e confere que não se sobrepõem.

### Passo 4. Travar entre processos

O sync pode ser disparado pela tela, pela agenda e pela linha de comando.

1. Numa transação exclusiva, leia a sincronização em andamento.
2. Se houver, confira se o processo dono está vivo, pelo **pid e pelo horário de início do processo**. Só o pid não basta, porque o sistema o reaproveita.
3. Dono vivo: recuse, com mensagem que diga as fontes e a hora local do início.
4. Dono morto: marque as coletas órfãs como erro ("Coleta interrompida: o processo terminou antes do fim") e siga. Órfã sem registro de dono vira erro depois de 2 horas.
5. Registre a nova sincronização na mesma transação.

Com mais de uma máquina, troque pid por um arrendamento (lease) com expiração renovada no banco. O v1 não tem esse caso.

**Como saber que deu certo:** suba um subprocesso que registra a sincronização e dorme; a segunda tentativa é recusada. Mate o subprocesso; a terceira segue, e a coleta órfã aparece como erro.

### Passo 5. Informar o progresso

- A fonte informa `stage`, `done`, `total` e, quando houver, o item atual (ex.: "Lendo páginas do guia", 12 de 150).
- Grave no máximo a cada 2 s e **sem esperar trava**: se o banco estiver ocupado, pule. O progresso nunca pode atrasar a coleta.
- Fora de uma sincronização, a chamada não faz nada. Assim o coletor roda sozinho em teste.

### Passo 6. Forçar

`force` ignora o "nada mudou". No v1 só a exportação do QuickSight aceita, com a opção de um único dashboard, e só quando a fonte é pedida sozinha. Não generalize sem necessidade: forçar informes ou chamados rebaixa tudo sem ganho.

### Passo 7. Fechar a sincronização

1. Avalie os riscos só **depois** de todas as fontes. Um risco cruza dados de mais de uma, e avaliar no meio gera alarme falso.
2. Grave as métricas de cada fonte, inclusive das que falharam: completude (numerador, denominador), lacunas, avisos e observações. Falha ao calcular a métrica marca a coleta com erro, mas não desfaz o dado.
3. Exemplo e real nunca se misturam: um banco com dado de exemplo não recebe coleta real.

| Fonte | Numerador | Denominador |
|---|---|---|
| informes | informes com texto | informes listados |
| diretório | participantes lidos | participantes da lista |
| catálogo | YAMLs da versão de referência baixados | APIs publicadas |
| guia de UX | páginas com texto da versão atual | páginas vigentes |
| chamados | detalhes lidos | chamados listados |

### Passo 8. Ligar a vigilância e a quarentena

Novo em relação ao v1, vem da spec (seção 4.2): entre o retorno da fonte e a gravação, o núcleo confere a seção "Vigilância em produção" do contrato. Reprovada, a coleta não entra no domínio, o cursor não anda, e um alerta é gerado. O que é erro de item (um informe com HTTP 404) não é quarentena.

## 4. Testes que provam o comportamento

| # | Teste | Prova |
|---|---|---|
| 1 | fonte do meio falha | isolamento, cursor mantido, dado intacto |
| 2 | mesma coleta duas vezes | idempotência: 0 novos, 0 alterados, mesmo domínio |
| 3 | exceção depois da rede e antes do commit | nada gravado |
| 4 | dois grupos com barreira | paralelismo |
| 5 | duas fontes do mesmo grupo | fila na ordem |
| 6 | processo vivo, morto, e pid reaproveitado | trava |
| 7 | progresso com o banco travado | a coleta não espera |
| 8 | resultado que viola um invariante | quarentena, cursor não anda |
| 9 | fonte devolve lista vazia inesperada | erro, e nada sai do domínio |

Relógio, espera e transporte HTTP são injetados. Nenhum teste dorme de verdade nem acessa a rede.

## 5. Diagnóstico

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| tudo aparece "alterado" a cada sync | hash sensível à ordem, ou campo volátil no hash | ver o hash do diretório em `02-public-sources.md` |
| incidentes resolvidos em massa | um retrato parcial foi entregue como completo | quem não leu um escopo não entrega retrato dele |
| "banco travado" | transação de escrita aberta durante a rede | rede antes, commit único |
| cursor anda e itens somem | cursor gravado fora da transação do dado | gravar juntos |
| sincronização presa para sempre | trava sem conferir se o dono está vivo | Passo 4 |
| uma fonte lenta segura o resto | está no grupo errado | rever o Passo 3 |

## 6. Origem

`sentinela-opf-v1`: `sentinela/coleta_metricas/orquestrador.py`, `sentinela/coletores.py`, `config/fontes.yaml`, `docs/arquitetura.md` (coleta e sincronização), `tests/test_sync_paralelo.py` e `tests/test_sync_externa.py`.
