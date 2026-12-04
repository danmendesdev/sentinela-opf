"""#59: a aba Visão de Incidentes: a classificação, o domínio do chamado pelo texto, o MTTR, a reincidência e a causa
mapeada, com os incidentes do núcleo, os chamados do histórico e o ServiceNow. A massa é fictícia: chamados, títulos,
nomes de API, componentes e squads inventados, no formato que o núcleo, o histórico e o ServiceNow gravam."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from sentinela.app import criar_app
from sentinela.config import carregar_dominios
from sentinela.manual.conformidade import SEM_DOMINIO
from sentinela.nucleo.motor import Deteccao, registrar_deteccoes
from sentinela.portal import FiltrosGlobais
from sentinela.visao_incidentes import (
    OUTRAS,
    SEM_RESPONSAVEL,
    ConfigClassificacao,
    Item,
    Responsaveis,
    carregar_classificacao,
    causa_mapeada,
    mttr,
    nome_da_api,
    reincidencia,
    visao_incidentes,
)

CONFIG_REPO = Path(__file__).resolve().parent.parent / "config" / "fontes.yaml"
T0 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
CONTAS = "/open-banking/accounts/v2/accounts/{accountId}/balances"
EMPRESTIMOS = "/open-banking/loans/v2/contracts"


def mapa(conn) -> None:
    conn.execute("DELETE FROM rota_dominio")
    for rota, api, familia, dominio, componente, squad in (
            (CONTAS, "/open-banking/accounts/v2", "accounts", "contas", "comp-contas", "Squad Contas"),
            (EMPRESTIMOS, "/open-banking/loans/v2", "loans", "credito", "comp-credito", "Squad Crédito")):
        conn.execute(
            "INSERT INTO rota_dominio (rota, marcas, api, familia_api, dominio, macrogrupo, componente, squad, bu, "
            "origem, exemplo, atualizado_em) VALUES (?, '[]', ?, ?, ?, 'dados_transacionais', ?, ?, 'BU Fictícia', "
            "'catalogo', 0, '2026-11-23T12:00:00Z')", (rota, api, familia, dominio, componente, squad))


def detectar(conn, escopo: str, ocorrido: datetime, **campos) -> None:
    registrar_deteccoes(conn, escopo, [Deteccao(**campos, ocorrido_em=ocorrido.strftime("%Y-%m-%dT%H:%M:%SZ"))],
                        agora=ocorrido)


def chamado(conn, numero: int, categoria: str, aberto_em: str, *, encerrado_em: str | None = None,
            titulo: str = "Chamado fictício", api: str | None = None, descricao: str | None = None,
            reaberturas: int = 0) -> None:
    cat, sub, terceiro = categoria.split(" / ")
    conn.execute(
        "INSERT INTO chamado_historico (numero, tipo, categoria, subcategoria, terceiro_nivel, aberto_em, encerrado_em, "
        "situacao, aberto, reaberturas, titulo, descricao, api, presente, lido_em) VALUES (?, 'Incidente', ?, ?, ?, ?, "
        "?, ?, ?, ?, ?, ?, ?, 1, '2026-11-23T10:00:00Z')",
        (numero, cat, sub, terceiro, aberto_em, encerrado_em, "Encerrado" if encerrado_em else "Em atendimento",
         0 if encerrado_em else 1, reaberturas, titulo, descricao, api))


def servicenow(conn, numero: str, titulo: str, aberto_em: str, componente: str, *, resolvido_em: str | None = None,
               exemplo: int = 0) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO interno_leitura (fonte_id, arquivo, caminho, linhas, exemplo, lido_em) "
        "VALUES ('servicenow', 'incidentes', 'interno/servicenow/incidentes.csv', 1, ?, '2026-11-23T10:00:00Z')",
        (exemplo,))
    conn.execute(
        "INSERT INTO servicenow_incidente (numero, titulo, estado, aberto, aberto_em, resolvido_em, item_configuracao, "
        "categoria) VALUES (?, ?, ?, ?, ?, ?, ?, 'Open Finance')",
        (numero, titulo, "Resolvido" if resolvido_em else "Em andamento", 0 if resolvido_em else 1, aberto_em,
         resolvido_em, componente))


def item(aberto: datetime, fechado: datetime | None = None, *, problema: int | None = None, fonte: str = "chamado",
         reaberturas: int = 0) -> Item:
    return Item(fonte=fonte, ticket="1", titulo="t", causa="c", aberto_em=aberto, fechado_em=fechado, status="s",
                classe=OUTRAS, resp=SEM_RESPONSAVEL, problema=problema, reaberturas=reaberturas)


# --- unitário -----------------------------------------------------------------------------------------------------------

def test_classificacao_pela_categoria_pelo_tipo_e_pelo_titulo():
    classes = carregar_classificacao()
    assert [c.id for c in classes.classes] == ["falha_api", "degradacao", "indisponibilidade"]
    casos = [
        (("service_desk", None, "Incidentes / APIs / Indisponibilidade", "Fora"), "indisponibilidade"),
        (("service_desk", None, "Incidentes / APIs / Lentidão ou degradação", "x"), "degradacao"),
        (("service_desk", None, "Erro na Jornada ou Dados / Consumindo os Dados / Consumir APIs", "x"), "falha_api"),
        (("service_desk", None, "Notificação / Plataforma de Coleta de Métricas / Não envio", "x"), OUTRAS),
        (("service_desk", None, "Notificação / Motor / Aviso", "API indisponível desde ontem"), "indisponibilidade"),
        (("mqd", "balance: is required", None, "balance: is required"), "falha_api"),
        (("pcm", "reporte_abaixo_meta_d1", None, "Reporte abaixo da meta"), OUTRAS),
        (("cruzamento", "contrato_divergente", None, "x"), "falha_api"),
        (("cruzamento", "versao_atras_do_marco", None, "x"), OUTRAS),
        (("dynatrace", "problema_dynatrace", None, "Response time degradation"), "degradacao"),
        (("dynatrace", "problema_dynatrace", None, "Failure rate increase"), "falha_api"),
        (("servicenow", None, None, "Lentidão no extrato"), "degradacao"),
        (("servicenow", None, None, "Erro 500"), "falha_api"),
    ]
    assert [classes.classificar(*args) for args, _ in casos] == [esperado for _, esperado in casos]


@pytest.mark.parametrize(("config", "erro"), [
    ({"classes": [{"id": "a", "nome": "A"}], "regras": [{"classe": "b", "origem": "x"}]}, "classe inexistente: b"),
    ({"classes": [{"id": "outras", "nome": "O"}]}, "não pode ser declarada"),
    ({"classes": [{"id": "a", "nome": "A"}], "regras": [{"classe": "a"}]}, "sem origem, tipo, categoria nem texto"),
    ({"classes": [{"id": "a", "nome": "A"}], "regras": [{"classe": "a", "origem": "x", "segredo": "y"}]}, "segredo"),
    ({"classes": [{"id": "a", "nome": "A"}, {"id": "a", "nome": "B"}]}, "classe repetida"),
])
def test_classificacao_recusa_config_incoerente(config, erro):
    with pytest.raises(ValidationError, match=erro):
        ConfigClassificacao.model_validate(config)


def test_dominio_do_chamado_pelo_texto(conn):
    mapa(conn)
    resp = Responsaveis(conn)
    # a API citada pelo caminho, na coluna da API, no título ou na descrição
    assert resp.do_chamado("/open-banking/loans/v2/contracts", None, None).dominio == "credito"
    assert resp.do_chamado(None, "Erro em /open-banking/accounts/v2/accounts", None).squad == "Squad Contas"
    assert resp.do_chamado(None, "Sem citação", "Ver https://x/open-banking/loans/v2/contracts").dominio == "credito"
    # a família pelo nome, como palavra inteira; o caminho de uma API fora do mapa não decide
    assert resp.do_chamado(None, "Saldo divergente na família ACCOUNTS", None).dominio == "contas"
    assert resp.do_chamado(None, "/open-banking/inexistente/v1 e loans", None).dominio == "credito"
    assert resp.do_chamado(None, "accountsx e myloans", None) is SEM_RESPONSAVEL
    assert resp.do_chamado(None, None, None).dominio == SEM_DOMINIO
    # o nome da API do chamado, sem a versão, aprende a família citada junto com ele
    assert nome_da_api("Contas Fictícias - v2 - Saldos") == "contas fictícias"
    assert nome_da_api("Contas Fictícias - 2.0") == "contas fictícias" and nome_da_api("  ") is None
    resp.aprender_nomes_de_api([("Contas Fictícias - v2 - Saldos", "Erro na accounts", None),
                                ("Contas Fictícias - v1", "Erro na accounts", None),
                                ("Contas Fictícias - v2", "Erro em loans", None),
                                ("Outra API - v1", "sem citação", None)])
    assert resp.do_chamado("Contas Fictícias - v3", "Sem citação", None).dominio == "contas"
    assert resp.do_chamado("Outra API - v1", "Sem citação", None) is SEM_RESPONSAVEL
    # o incidente pela rota (com ou sem o método) e, sem ela, pela família; o ServiceNow pelo componente
    assert resp.da_rota("GET /accounts/v2/accounts/{accountId}/balances").squad == "Squad Contas"
    assert resp.da_rota("teste do FVP", "loans").dominio == "credito"
    assert resp.do_componente(" COMP-credito ").dominio == "credito"
    assert resp.do_componente("comp-desconhecido") is SEM_RESPONSAVEL


def test_mttr_reincidencia_e_causa_mapeada():
    de, ate = T0 - timedelta(days=30), T0
    dia = timedelta(days=1)
    itens = [item(T0 - 10 * dia, T0 - 4 * dia), item(T0 - 5 * dia, T0 - 4 * dia + timedelta(hours=12)),
             item(T0 - 40 * dia, T0 - 35 * dia), item(T0 - 2 * dia)]
    assert mttr(itens, de, ate) == (3.8, 2)  # (6 + 1,5) / 2, arredondado
    assert mttr(itens, de - 30 * dia, de) == (5.0, 1)
    assert mttr([], de, ate) == (None, 0)
    nucleo = [item(T0 - 3 * dia, problema=1), item(T0 - 2 * dia, problema=1), item(T0 - dia, problema=2),
              item(T0 - 50 * dia, problema=2), item(T0 - dia), item(T0 - 50 * dia, T0 - 45 * dia, problema=3)]
    # o problema 2 tem um incidente só no período: o de 50 dias atrás não conta
    assert reincidencia(nucleo, de, ate) == (50.0, 1, 2)
    assert reincidencia(nucleo, de - 30 * dia, de) == (0.0, 0, 2)
    assert reincidencia([item(T0 - dia)], de, ate) == (None, 0, 0)
    # ativos no período: os quatro abertos e o de 50 dias atrás, que segue aberto; o resolvido antes não
    assert causa_mapeada(nucleo, de, ate) == (80.0, 1, 5)


# --- integrado ----------------------------------------------------------------------------------------------------------

@pytest.fixture
def massa(conn):
    mapa(conn)
    dia = timedelta(days=1)
    mqd = {"origem": "mqd", "rota": "/accounts/v2/accounts/{accountId}/balances", "tipo": "balance: is required"}
    detectar(conn, "log:1", T0 - 5 * dia, **mqd)
    detectar(conn, "log:2", T0 - 3 * dia, **mqd)
    detectar(conn, "dyn:1", T0 - 2 * dia, origem="dynatrace", rota="GET /loans/v2/contracts",
             tipo="problema_dynatrace", titulo="Lentidão nos contratos")
    detectar(conn, "pcm:1", T0 - 10 * dia, origem="pcm", rota="", tipo="reporte_abaixo_meta_d1", triar=True)
    detectar(conn, "fvp:1", T0 - 40 * dia, origem="fvp", rota="teste fictício", tipo="falha", familia_api="accounts")
    registrar_deteccoes(conn, "fvp:1", [], agora=T0 - 35 * dia)
    detectar(conn, "chamado:900001", datetime(2026, 11, 20, tzinfo=UTC), origem="service_desk",
             rota="Incidentes / APIs / Indisponibilidade", tipo="chamado", triar=True, referencia="chamado:900001")
    chamado(conn, 900001, "Incidentes / APIs / Indisponibilidade", "2026-11-20",
            titulo="Fora em /open-banking/loans/v2/contracts")
    chamado(conn, 900002, "Erro na Jornada ou Dados / Consumindo os Dados / Consumir APIs", "2026-11-01",
            encerrado_em="2026-11-11", titulo="Saldo divergente na família accounts",
            api="Contas Fictícias - v2 - Saldos", reaberturas=1)
    chamado(conn, 900003, "Notificação / Plataforma de Coleta de Métricas / Não envio", "2026-11-10",
            encerrado_em="2026-11-14", titulo="Sem citação", api="Contas Fictícias - v2 - Saldos")
    chamado(conn, 900004, "Erro na Jornada ou Dados / Jornada do Usuário / Jornada do Usuário", "2026-10-01",
            encerrado_em="2026-10-05")
    chamado(conn, 900005, "Cancelado / Cancelado / Cancelado", "2026-11-15", titulo="Fora do ar em loans")
    chamado(conn, 900006, "Erro na Jornada ou Dados / Jornada do Usuário / Jornada do Usuário", "2026-11-05",
            titulo="Sem domínio")
    servicenow(conn, "INC-F-1", "Lentidão no extrato", "2026-11-20T10:00:00Z", "comp-contas")
    servicenow(conn, "INC-F-2", "Erro 500", "2026-11-21T00:00:00Z", "comp-desconhecido",
               resolvido_em="2026-11-21T12:00:00Z")
    conn.commit()
    return conn


def visao(conn, **filtros) -> dict:
    return visao_incidentes(conn, carregar_dominios(), carregar_classificacao(), FiltrosGlobais(**filtros), T0)


def indicadores(dados: dict) -> dict:
    return {i["id"]: i for i in dados["indicadores"]}


def test_visao_com_incidentes_chamados_e_servicenow(massa):
    dados = visao(massa)
    ind = indicadores(dados)
    # abertos: 4 do Sentinela (o espelho do chamado não conta), 2 chamados e 1 do ServiceNow; nenhum no fim do anterior
    assert (ind["abertos"]["valor"], ind["abertos"]["anterior"], ind["abertos"]["faixa"]) == (7, 0, "amarelo")
    assert ind["abertos"]["detalhes"] == ["4 do Sentinela, 2 chamados, 1 do ServiceNow"]
    assert ind["aging"]["valor"] == round((5 + 3 + 2 + 10 + 18.5 + 3.5 + 3 + 1/12) / 7, 1)
    # reincidência: o problema do MQD teve 2 incidentes no período, o do Dynatrace 1; antes, o do FVP teve 1
    assert (ind["reincidencia"]["valor"], ind["reincidencia"]["anterior"]) == (50.0, 0.0)
    assert ind["reincidencia"]["detalhes"] == ["1 de 2 problemas com mais de um incidente",
                                               "1 de 4 chamados abertos no período reaberto"]
    # causa: os 5 ativos no período (com o espelho), 2 a triar; antes, só o do FVP, com causa
    assert (ind["causa"]["valor"], ind["causa"]["anterior"], ind["causa"]["faixa"]) == (60.0, 100.0, "amarelo")
    # MTTR: 10 e 4 dias dos chamados e meio dia do ServiceNow; antes, 4 dias
    assert (ind["mttr"]["valor"], ind["mttr"]["anterior"], ind["mttr"]["faixa"]) == (4.8, 4.0, "amarelo")
    assert ind["mttr"]["detalhes"] == ["Service Desk: 7,0 dias em 2 encerrados",
                                       "ServiceNow: 0,5 dias em 1 encerrado"]
    assert {i["id"]: i["total"] for i in dados["funil"]} == {
        "todas": 10, "falha_api": 5, "degradacao": 2, "indisponibilidade": 1, "outras": 2}
    assert dados["funil"][1]["pct"] == 50.0
    serie = {s["id"]: dict(zip(dados["evolucao"]["meses"], s["valores"], strict=True))
             for s in dados["evolucao"]["series"]}
    assert dados["evolucao"]["meses"][0] == "2025-12" and dados["evolucao"]["meses"][-1] == "2026-11"
    assert {c: (v["2026-10"], v["2026-11"]) for c, v in serie.items()} == {
        "falha_api": (2, 5), "degradacao": (0, 2), "indisponibilidade": (0, 1), "outras": (0, 2)}
    principais = dados["principais"]
    assert principais[0]["ticket"] == "900006" and len(principais) == 7
    assert principais[0]["dominio"] == SEM_DOMINIO and principais[0]["aging"] == 18
    pcm = principais[1]
    assert (pcm["fonte"], pcm["status"], pcm["link"], pcm["causa"]) == (
        "sentinela", "A triar", "#/incidentes/triar", "Sem causa: a triar")
    mqd = next(p for p in principais if p["classe"] == "falha_api" and p["fonte"] == "sentinela")
    assert mqd["squad"] == "Squad Contas" and mqd["link"].startswith("#/incidentes/problemas/")
    assert dados["fora_do_filtro"] == {"sem_dominio": 0, "sem_responsavel": 0}
    assert dados["fontes"]["chamados"] == 5 and not dados["fontes"]["servicenow_exemplo"]


def test_visao_pelo_dominio_e_pela_squad(massa):
    contas = visao(massa, dominio="contas")
    # A e B do MQD e o ServiceNow da squad de contas; o FVP foi resolvido antes do período
    assert indicadores(contas)["abertos"]["valor"] == 3
    assert contas["funil"][0]["total"] == 5  # A, B, 900002, 900003 (pelo nome da API) e INC-F-1
    assert contas["fora_do_filtro"] == {"sem_dominio": 3, "sem_responsavel": 0}  # pcm, 900006 e INC-F-2
    credito = visao(massa, squad="Squad Crédito")
    assert [(p["fonte"], p["squad"]) for p in credito["principais"]] == [
        ("chamado", "Squad Crédito"), ("sentinela", "Squad Crédito")]
    assert indicadores(credito)["abertos"]["valor"] == 2
    assert credito["fora_do_filtro"] == {"sem_dominio": 0, "sem_responsavel": 3}
    assert visao(massa, bu="Outra BU")["funil"][0]["total"] == 0


def test_servicenow_de_exemplo_so_aparece_enquanto_a_fonte_nao_tem_o_real(conn):
    mapa(conn)
    servicenow(conn, "INC-EX-1", "Exemplo", "2026-11-20T10:00:00Z", "comp-contas", exemplo=1)
    classes, dominios = carregar_classificacao(), carregar_dominios()
    sem = visao_incidentes(conn, dominios, classes, FiltrosGlobais(), T0)
    com = visao_incidentes(conn, dominios, classes, FiltrosGlobais(), T0, origens_exemplo={"servicenow"})
    assert (indicadores(sem)["abertos"]["valor"], sem["fontes"]["servicenow"]) == (0, 0)
    # exemplo nunca soma com real: fora da conta, só marcado nos principais
    assert (indicadores(com)["abertos"]["valor"], com["fontes"]["servicenow_exemplo"]) == (0, True)
    assert com["principais"][0]["exemplo"] is True
    assert indicadores(com)["abertos"]["detalhes"] == ["0 do Sentinela, 0 chamados", "1 de exemplo, fora da conta"]
    assert com["funil"][0]["total"] == 0 and com["abertos_por_classe"] == {}


def test_api_da_visao_valida_os_filtros(caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    resposta = cliente.get("/api/incidentes/visao", params={"periodo": "90d", "dominio": "credito", "bu": "X"})
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert (corpo["dominio"], corpo["bu"], corpo["squad"]) == ("credito", "X", None)
    assert [c["id"] for c in corpo["classes"]] == ["falha_api", "degradacao", "indisponibilidade", "outras"]
    assert len(corpo["evolucao"]["meses"]) == 12
    resposta = cliente.get("/api/incidentes/visao", params={"dominio": "x"})
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "Domínio inexistente: x.")
