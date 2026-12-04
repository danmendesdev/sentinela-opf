"""Visão executiva do time (#62): o trimestre, a tendência, o retrato diário e a comparação, a saúde do BACEN, as
prioridades por frente e os indicadores com a massa fictícia da cobertura (#61) e um mapa de domínios inventado."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from sentinela.agenda import FUSO, ParametrosAgenda
from sentinela.app import criar_app
from sentinela.cobertura import carregar_perfil_padrao
from sentinela.config import carregar_dominios
from sentinela.executiva import (
    comparar,
    executiva,
    fim_do_trimestre,
    gravar_retrato,
    prioridades,
    saude_bacen,
)
from sentinela.portal import FiltrosGlobais
from sentinela.visao_incidentes import carregar_classificacao
from tests.test_cobertura import massa

CONFIG_REPO = Path(__file__).resolve().parent.parent / "config" / "fontes.yaml"
AGORA = datetime(2026, 11, 24, 10, 0, tzinfo=FUSO)
HOJE = AGORA.date()


# --- unitário -----------------------------------------------------------------------------------------------------------

def test_fim_do_trimestre():
    assert fim_do_trimestre(date(2026, 2, 10)) == date(2026, 3, 31)
    assert fim_do_trimestre(date(2026, 4, 1)) == date(2026, 6, 30)
    assert fim_do_trimestre(date(2026, 9, 30)) == date(2026, 9, 30)
    assert fim_do_trimestre(HOJE) == date(2026, 12, 31)


def indicadores_sem_origem() -> list[dict]:
    return [{"id": "familias", "valor": 10, "exemplo": False}, {"id": "gaps", "valor": 3, "exemplo": False},
            {"id": "squads", "valor": 4, "exemplo": True},
            {"id": "incidentes", "valor": 7, "exemplo": False, "comparacao": "contra os 30 dias anteriores",
             "variacao": 2}]


def retrato(conn, dia: str, dominio: str, **valores) -> None:
    for indicador, (valor, exemplo) in valores.items():
        conn.execute("INSERT INTO retrato_executivo (dia, dominio, indicador, valor, exemplo, gravado_em) "
                     "VALUES (?, ?, ?, ?, ?, '2026-01-01T00:00:00Z')", (dia, dominio, indicador, valor, exemplo))


def test_comparacao_pelo_retrato_de_dias_atras(conn):
    lista = indicadores_sem_origem()
    comparar(conn, None, HOJE, 30, lista)
    assert {i["comparacao"] for i in lista[:3]} == {"Sem histórico: o retrato diário começa hoje"}
    assert lista[3]["variacao"] == 2   # a comparação da origem fica

    retrato(conn, "2026-10-20", "*", familias=(8, 0), gaps=(5, 0), squads=(4, 1))
    retrato(conn, "2026-10-26", "*", familias=(99, 0))    # depois do alvo (25/10): não vale
    retrato(conn, "2026-10-20", "credito", familias=(1, 0))
    lista = indicadores_sem_origem()
    comparar(conn, None, HOJE, 30, lista)
    familias, gaps, squads = lista[:3]
    assert (familias["anterior"], familias["variacao"], familias["comparacao"], familias["tendencia"]) == (
        8, 2, "contra 20/10/2026", "neutra")
    assert (gaps["variacao"], gaps["tendencia"]) == (-2, "melhor")
    assert (squads["variacao"], squads["tendencia"]) == (0, "igual")

    lista = indicadores_sem_origem()
    comparar(conn, None, HOJE, 90, lista)
    assert lista[0]["comparacao"] == "Sem retrato de 26/08/2026 ou antes; o histórico começa em 20/10/2026"

    conn.execute("DELETE FROM retrato_executivo WHERE indicador = 'squads'")
    retrato(conn, "2026-10-20", "*", squads=(4, 0))   # agora o retrato das squads é do dado real
    lista = indicadores_sem_origem()
    comparar(conn, None, HOJE, 30, lista)
    assert (lista[2]["variacao"], lista[2]["comparacao"]) == (
        None, "O retrato de 20/10/2026 era da massa de dado real; sem comparação")


def test_retrato_do_dia_a_ultima_consulta_vale(conn):
    dados = {"dominio": None, "hoje": "2026-11-24", "indicadores": [
        {"id": "familias", "valor": 10, "exemplo": False}, {"id": "gaps", "valor": None, "exemplo": False},
        {"id": "squads", "valor": 4, "exemplo": True, "dominios": 2}]}
    assert gravar_retrato(conn, dados, AGORA)
    dados["indicadores"][0]["valor"] = 11
    assert gravar_retrato(conn, dados, AGORA)
    linhas = {r["indicador"]: (r["valor"], r["exemplo"]) for r in conn.execute(
        "SELECT * FROM retrato_executivo WHERE dia = '2026-11-24' AND dominio = '*'")}
    assert linhas == {"familias": (11, 0), "squads": (4, 1), "dominios": (2, 0)}


BACEN = {
    "meses": ["2026-09", "2026-10"],
    "previa": {"meses": ["2026-11"], "em_andamento": "2026-11"},
    "itens": [
        {"codigo": "2.1 I", "nome": "Tempo", "escopo": "Resiliência", "situacao_atual": "NC", "meses": ["C", "NC"],
         "previa": [{"situacao": "NC"}]},
        {"codigo": "2.2 I", "nome": "Versões", "escopo": "Jornada", "situacao_atual": "NC", "meses": ["NC", "NC"],
         "previa": [{"situacao": "C"}]},
        {"codigo": "2.5", "nome": "IQD", "escopo": "Qualidade de Dados", "situacao_atual": "C", "meses": [None, "C"],
         "previa": [None]},
        {"codigo": "2.6.2", "nome": "Conversão", "escopo": "Taxa de Conversão", "situacao_atual": None,
         "meses": [None, None], "previa": [None]},
    ],
}


def test_saude_do_bacen_e_prioridades_por_frente():
    saude = saude_bacen(BACEN)
    assert {k: v for k, v in saude.items() if k != "itens"} == {
        "conformes": 1, "nao_conformes": 2, "sem_situacao": 1, "ultimo_mes": "2026-10", "ultimo_mes_conformes": 1,
        "ultimo_mes_avaliados": 3, "previa_mes": "2026-11", "previa_conformes": 1, "previa_nao_conformes": 1,
        "previa_avaliados": 2, "link": "#/conformidade"}
    assert saude["itens"][1] == {"codigo": "2.2 I", "nome": "Versões", "escopo": "Jornada", "situacao": "NC",
                                 "ultimo_mes": "NC", "previa": "C"}

    cob = {"gaps": [{"exemplo": False, "externo": False}, {"exemplo": False, "externo": True},
                    {"exemplo": True, "externo": False}]}
    qual = {"rotas": [{"situacao": "nao_conforme"}, {"situacao": "em_atencao"}, {"situacao": "em_atencao"},
                      {"situacao": "conforme"}]}
    inc = {"abertos_por_classe": {"indisponibilidade": 2, "falha_api": 9}}
    ag = {"linha_do_tempo": [
        {"tipo": "marco", "data": "2026-12-31", "exemplo": False},
        {"tipo": "marco", "data": "2027-01-01", "exemplo": False},     # depois do trimestre
        {"tipo": "certificacao", "data": None, "exemplo": False},
        {"tipo": "risco", "data": "2026-10-01", "exemplo": False},     # vencido
        {"tipo": "risco", "data": "2026-12-01", "exemplo": True}]}
    p = prioridades(FiltrosGlobais(), HOJE, saude, cob, qual, inc, ag)
    assert (p["trimestre"], p["fim"], p["sem_manual"]) == ("4º trimestre de 2026", "2026-12-31", False)
    frentes = {f["id"]: (f["total"], [(x["total"], x["texto"]) for x in f["partes"]]) for f in p["frentes"]}
    assert frentes == {
        "conformidade": (2, [(1, "item do Manual de Monitoramento não conforme hoje"),
                             (1, "gap de API do Dream Bank")]),
        "qualidade": (3, [(0, "itens do Manual de Monitoramento não conformes hoje"), (1, "rota não conforme"),
                          (2, "rotas em atenção")]),
        "resiliencia": (3, [(1, "item do Manual de Monitoramento não conforme hoje"),
                            (2, "incidentes abertos de indisponibilidade"),
                            (0, "incidentes abertos de degradação")]),
        "evolucao": (3, [(1, "demanda regulatória"), (0, "entregas de planos de adequação"),
                         (1, "certificação pendente"), (1, "risco com prazo")]),
    }
    com_dominio = prioridades(FiltrosGlobais(dominio="credito"), HOJE, saude, cob, qual, inc, ag)
    assert com_dominio["sem_manual"] and com_dominio["frentes"][0]["total"] == 1


# --- integrado ----------------------------------------------------------------------------------------------------------

def mapa(conn) -> None:
    for rota, familia, dominio, acesso, squad, exemplo in (
            ("/open-banking/accounts/v2/accounts", "accounts", "contas", "cliente", "Squad Contas", 0),
            ("/open-banking/loans/v2/contracts", "loans", "credito", "cliente", "Squad Crédito", 1),
            ("/open-banking/opendata-loans/v1/personal-loans", "opendata-loans_personal-loans", "credito", "publica",
             None, 0)):
        conn.execute(
            "INSERT INTO rota_dominio (rota, marcas, api, familia_api, dominio, macrogrupo, squad, origem, exemplo, "
            "acesso, atualizado_em) VALUES (?, '[]', NULL, ?, ?, 'dados_cliente', ?, 'catalogo', ?, ?, "
            "'2026-11-23T12:00:00Z')", (rota, familia, dominio, squad, exemplo, acesso))


def consultar(conn, tmp_path, periodo="30d", dominio=None) -> dict:
    return executiva(conn, carregar_dominios(), carregar_perfil_padrao(), carregar_classificacao(), None,
                     ParametrosAgenda(), FiltrosGlobais(periodo, dominio), AGORA, dados=tmp_path)


def test_indicadores_com_a_cobertura_o_mapa_e_o_retrato(conn, tmp_path):
    massa(conn, tmp_path)
    mapa(conn)
    dados = consultar(conn, tmp_path)
    ind = {i["id"]: i for i in dados["indicadores"]}
    assert list(ind) == ["familias", "endpoints", "squads", "incidentes", "gaps", "entregas"]
    assert {i: ind[i]["link"] for i in ind} == {
        "familias": "#/dominios", "endpoints": "#/dominios", "squads": "#/dominios", "incidentes": "#/incidentes",
        "gaps": "#/dominios", "entregas": "#/agenda"}
    assert (ind["familias"]["valor"], ind["endpoints"]["valor"]) == (10, 3)
    assert ind["endpoints"]["detalhes"] == ["1 públicas e 2 do cliente"]
    assert (ind["squads"]["valor"], ind["squads"]["exemplo"], ind["squads"]["dominios"]) == (1, False, 2)
    assert ind["squads"]["detalhes"] == ["em 2 domínios com rota do Dream Bank", "1 de exemplo, fora da conta"]
    assert (ind["gaps"]["valor"], ind["gaps"]["faixa"]) == (8, "vermelho")
    assert ind["gaps"]["detalhes"] == ["1 de prioridade alta e 2 de média", "1 com dependência externa"]
    assert (ind["incidentes"]["valor"], ind["incidentes"]["comparacao"]) == (0, "contra os 30 dias anteriores")
    assert ind["familias"]["comparacao"] == "Sem histórico: o retrato diário começa hoje"
    assert dados["bacen"]["itens"] == [] and dados["prioridades"]["frentes"][0]["partes"][0]["total"] == 0

    retrato(conn, "2026-10-25", "*", familias=(9, 0), gaps=(10, 0))
    ind = {i["id"]: i for i in consultar(conn, tmp_path)["indicadores"]}
    assert (ind["familias"]["variacao"], ind["gaps"]["variacao"], ind["gaps"]["tendencia"]) == (1, -2, "melhor")


def test_filtro_de_dominio_restringe_os_indicadores(conn, tmp_path):
    massa(conn, tmp_path)
    mapa(conn)
    dados = consultar(conn, tmp_path, dominio="credito")
    ind = {i["id"]: i for i in dados["indicadores"]}
    assert (ind["endpoints"]["valor"], ind["squads"]["valor"], ind["squads"]["exemplo"]) == (2, 1, True)
    assert ind["squads"]["detalhes"] == ["em 1 domínio com rota do Dream Bank"]
    assert ind["gaps"]["valor"] == 3 and dados["prioridades"]["sem_manual"] is True


def test_api_da_executiva(caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    resposta = cliente.get("/api/executiva", params={"periodo": "90d", "dominio": "contas"})
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert (corpo["periodo"], corpo["dominio"], corpo["retrato_gravado"]) == ("90d", "contas", True)
    assert [i["id"] for i in corpo["indicadores"]] == ["familias", "endpoints", "squads", "incidentes", "gaps",
                                                       "entregas"]
    assert [f["id"] for f in corpo["prioridades"]["frentes"]] == ["conformidade", "qualidade", "resiliencia",
                                                                  "evolucao"]
    resposta = cliente.get("/api/executiva", params={"dominio": "nenhum"})
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "Domínio inexistente: nenhum.")
    assert cliente.get("/api/executiva", params={"periodo": "1d"}).status_code == 422
