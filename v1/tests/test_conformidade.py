"""#57: a tela Conformidade: o histórico mensal do [BSC] Resiliência de APIs, os indicadores do mês, a tendência, o
score por domínio e o mapa família × mês. A massa é fictícia: instituição, casa, endpoints, números e meses inventados;
as colunas imitam as do painel conferidas em 23/11/2026."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinela.app import criar_app
from sentinela.config import carregar_dominios
from sentinela.manual.conformidade import (
    LocalizadorApis,
    MesResiliencia,
    conformidade,
    faixa_disponibilidade,
    faixa_tempo,
    gravar_mes_resiliencia,
    ler_mes_resiliencia,
    meses_do_periodo,
)
from sentinela.portal import FiltrosGlobais
from sentinela.quicksight.leitura import VisualCsv, cabecalho

RAIZ = Path(__file__).resolve().parent.parent
CONFIG_REPO = RAIZ / "config" / "fontes.yaml"
T0 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
PAINEL = "00000000-0000-4000-8000-0000000000ee"
CONTAS = "/open-banking/accounts/v2/accounts/{accountId}/balances"
EMPRESTIMOS = "/open-banking/loans/v2/contracts"
FORA_DO_MAPA = "/open-banking/inexistente/v1/recurso"


def _csv(cabecalho_csv: str, linhas: list[str]) -> str:
    return "\n".join([cabecalho_csv, *linhas]) + "\n"


def safra(disponibilidade: float = 0.9971, tempo: float = 0.82, *, apis_disp: list[tuple] | None = None,
          apis_tempo: list[tuple] | None = None, limiar_longo: str = "0.995") -> dict[str, tuple[str, str]]:
    """As tabelas de uma safra: as visões gerais (uma linha por instituição) e o detalhamento por API das abas
    Disponibilidade e Tempo de Resposta, mais o gráfico diário com os limiares."""
    apis_disp = apis_disp if apis_disp is not None else [
        ("GET", "/marca-ficticia" + CONTAS.replace("{accountId}", "abc"), 9000, 0.999, 0, 0),
        ("GET", EMPRESTIMOS, 1000, 0.98, 2, 1),
    ]
    apis_tempo = apis_tempo if apis_tempo is not None else [
        ("GET", "/marca-ficticia" + CONTAS.replace("{accountId}", "abc"), 9000, 0.7, 0, 0),
        ("GET", EMPRESTIMOS, 1000, 1.3, 4, 2),
    ]
    return {
        "disp_geral": ("Disponibilidade", _csv(
            "Instituição,Casa,Chamadas Válidas,Disponibilidade,APIs Não Conformes,Status",
            [f"Instituição Fictícia,Casa Fictícia,10000,{disponibilidade},1,Não Conforme"])),
        "disp_api": ("Disponibilidade", _csv(
            "Instituição,Casa,Método,Endpoint,Chamadas Válidas,Disponiblidade,Dias Fora do SLA - Diária,"
            "Dias Fora do SLA - Longa,APIs Não Conformes,Status Disp. Diária",
            [f"Instituição Fictícia,Casa Fictícia,{m},{e},{c},{d},{di},{lo},{int(di + lo > 0)},"
             f"{'Não Conforme' if di + lo else 'Conforme'}" for m, e, c, d, di, lo in apis_disp])),
        "disp_dias": ("Disponibilidade", _csv(
            "Safra,_metrica (Custom),_disponibilidade_longa_limiar_heavy (Custom),"
            "_disponibilidade_curta_limiar_heavy (Custom)",
            [f"2026-10-0{dia} 00:00:00,0.99,{limiar_longo},0.9500001" for dia in range(1, 4)])),
        "tr_geral": ("Tempo de Resposta", _csv(
            "_visaoInstituicao,Casa,Volume,Tempo de Resposta,APIs Não Conformes,Status",
            [f"Instituição Fictícia,Casa Fictícia,10000,{tempo},1,Não Conforme"])),
        "tr_api": ("Tempo de Resposta", _csv(
            "_visaoInstituicao,Casa,Metodo_HTTP,Endpoint,Volume,Tempo de Resposta,Dias Fora do SLA - 100%,"
            "Dias Fora do SLA - 120%,APIs Não Conformes,Status",
            [f"Instituição Fictícia,Casa Fictícia,{m},{e},{v},{t},{a},{b},{int(b > 0)},"
             f"{'Não Conforme' if b else 'Conforme'}" for m, e, v, t, a, b in apis_tempo])),
    }


def visuais(pasta: Path, mapa: dict[str, tuple[str, str]]) -> list[VisualCsv]:
    pasta.mkdir(parents=True, exist_ok=True)
    resultado = []
    for visual_id, (aba, texto) in mapa.items():
        arquivo = pasta / f"{visual_id}.csv"
        arquivo.write_text(texto, encoding="utf-8")
        resultado.append(VisualCsv(PAINEL, visual_id, aba, visual_id, arquivo, cabecalho(arquivo), None))
    return resultado


def ler(tmp_path: Path, mes: str, *, em_curso: bool = False, **kwargs) -> MesResiliencia:
    lido = ler_mes_resiliencia(visuais(tmp_path / mes, safra(**kwargs)), mes=mes,
                               ate=f"{mes}-16" if em_curso else f"{mes}-28", publicada_em=None, em_curso=em_curso)
    assert lido is not None
    return lido


def mapa_de_dominios(conn) -> None:
    conn.execute("DELETE FROM rota_dominio")
    for rota, api, familia, dominio in ((CONTAS, "/open-banking/accounts/v2", "accounts", "contas"),
                                        (EMPRESTIMOS, "/open-banking/loans/v2", "loans", "credito")):
        conn.execute(
            "INSERT INTO rota_dominio (rota, marcas, api, familia_api, dominio, macrogrupo, origem, exemplo, "
            "atualizado_em) VALUES (?, '[]', ?, ?, ?, 'dados_transacionais', 'familia', 0, '2026-11-23T12:00:00Z')",
            (rota, api, familia, dominio))


# --- unitário -----------------------------------------------------------------------------------------------------------

def test_faixas_pela_meta_e_meses_do_periodo():
    assert [faixa_disponibilidade(v, 0.995, 0.0025) for v in (None, 0.9949, 0.995, 0.9974, 0.9975, 1.0)] == [
        "sem", "vermelho", "amarelo", "amarelo", "verde", "verde"]
    assert [faixa_tempo(v) for v in (None, 0.9, 1.0, 1.1, 1.2, 1.21)] == [
        "sem", "verde", "verde", "amarelo", "amarelo", "vermelho"]
    assert meses_do_periodo(FiltrosGlobais("7d"), T0) == ["2026-11"]
    assert meses_do_periodo(FiltrosGlobais("90d"), T0) == ["2026-08", "2026-09", "2026-10", "2026-11"]
    assert meses_do_periodo(FiltrosGlobais("12m"), datetime(2026, 1, 10, tzinfo=UTC))[:2] == ["2025-01", "2025-02"]


def test_le_a_visao_geral_e_o_detalhe_por_api_de_uma_safra(tmp_path):
    mes = ler(tmp_path, "2026-10", limiar_longo="0.99")
    assert (mes.safra, mes.disponibilidade, mes.chamadas_validas, mes.apis_nc_disponibilidade) == (
        "fechada", 0.9971, 10000, 1)
    assert (mes.tempo_resposta, mes.volume, mes.apis_nc_tempo) == (0.82, 10000, 1)
    assert (mes.limiar_diario, mes.limiar_longo, mes.dashboard_id) == (0.95, 0.99, PAINEL)
    por_endpoint = {a.endpoint: a for a in mes.apis}
    assert len(mes.apis) == 2  # a mesma API nas duas abas vira uma linha
    emprestimos = por_endpoint[EMPRESTIMOS]
    assert (emprestimos.marca, emprestimos.metodo, emprestimos.chamadas_validas, emprestimos.disponibilidade) == (
        "Casa Fictícia", "GET", 1000, 0.98)
    assert (emprestimos.dias_fora_diaria, emprestimos.dias_fora_longa, emprestimos.nc_disponibilidade) == (2, 1, True)
    assert (emprestimos.volume, emprestimos.tempo_resposta, emprestimos.dias_fora_100, emprestimos.dias_fora_120,
            emprestimos.nc_tempo) == (1000, 1.3, 4, 2, True)
    assert ler(tmp_path, "2026-11", em_curso=True).safra == "previa"
    # Sem nenhuma das tabelas (outra aba do painel), não há mês para gravar.
    assert ler_mes_resiliencia(visuais(tmp_path / "vazio", {"x": ("Notas", _csv("Safra,Nota", ["2026-10-01,9"]))}),
                               mes="2026-10", ate="2026-10-31", publicada_em=None, em_curso=False) is None


# --- integrado ----------------------------------------------------------------------------------------------------------

def test_previa_nao_substitui_a_safra_fechada_e_a_fechada_substitui_a_previa(conn, tmp_path):
    previa = ler(tmp_path, "2026-10", em_curso=True, disponibilidade=0.99)
    assert gravar_mes_resiliencia(conn, previa, "2026-10-20T10:00:00Z")
    fechada = ler(tmp_path, "2026-10", disponibilidade=0.9971, apis_disp=[("GET", EMPRESTIMOS, 10, 0.9, 1, 1)],
                  apis_tempo=[])
    assert gravar_mes_resiliencia(conn, fechada, "2026-11-09T10:00:00Z")
    assert not gravar_mes_resiliencia(conn, previa, "2026-11-10T10:00:00Z")
    linha = conn.execute("SELECT * FROM resiliencia_mes").fetchone()
    assert (linha["mes"], linha["safra"], linha["disponibilidade"], linha["lido_em"]) == (
        "2026-10", "fechada", 0.9971, "2026-11-09T10:00:00Z")
    apis = conn.execute("SELECT endpoint, disponibilidade, nc_disponibilidade, nc_tempo FROM resiliencia_api_mes").fetchall()
    assert [tuple(a) for a in apis] == [(EMPRESTIMOS, 0.9, 1, 0)]  # as APIs da prévia saíram junto


def test_localizador_pela_rota_com_parametro_pela_api_e_sem_dominio(conn):
    mapa_de_dominios(conn)
    localizador = LocalizadorApis(conn)
    assert localizador.localizar("/marca-ficticia/open-banking/accounts/v2/accounts/xyz/balances") == (
        "contas", "accounts")
    assert localizador.localizar("/open-banking/loans/v2/contracts/{contractId}/warranties") == ("credito", "loans")
    assert localizador.localizar(FORA_DO_MAPA) == ("sem_dominio", None)


def test_conformidade_do_periodo_sem_e_com_o_dominio(conn, tmp_path):
    dominios = carregar_dominios()
    mapa_de_dominios(conn)
    apis_fora = [("GET", "/marca-ficticia" + CONTAS.replace("{accountId}", "abc"), 9000, 0.999, 0, 0),
                 ("GET", EMPRESTIMOS, 1000, 0.98, 2, 1), ("POST", FORA_DO_MAPA, 500, 0.9, 5, 5)]
    gravar_mes_resiliencia(conn, ler(tmp_path, "2026-09", disponibilidade=0.9952, tempo=0.9), "2026-10-09T10:00:00Z")
    gravar_mes_resiliencia(conn, ler(tmp_path, "2026-10", disponibilidade=0.9971, apis_disp=apis_fora),
                           "2026-11-09T10:00:00Z")
    gravar_mes_resiliencia(conn, ler(tmp_path, "2026-11", em_curso=True, disponibilidade=0.9930, tempo=1.05),
                           "2026-11-17T10:00:00Z")
    for item, mes, situacao in (("2.1 I", "2026-10", "NC"), ("2.4", "2026-10", "C"), ("2.1 I", "2026-11", "NC"),
                                ("2.4", "2026-11", "NC"), ("2.5", "2026-11", "C")):
        conn.execute("INSERT INTO desconformidade_mensal (item, mes, situacao, aba, lido_em) "
                     "VALUES (?, ?, ?, 'Aba fictícia', '2026-11-20T10:00:00Z')", (item, mes, situacao))

    corpo = conformidade(conn, dominios, FiltrosGlobais("90d"), T0)
    assert (corpo["meses"], corpo["competencia"], corpo["historico_desde"]) == (
        ["2026-08", "2026-09", "2026-10", "2026-11"], "2026-11", "2026-09")
    disp = corpo["indicadores"]["disponibilidade"]
    assert (disp["valor"], disp["safra"], disp["meta"], disp["faixa"], disp["mes_anterior"]) == (
        0.9930, "previa", 0.995, "vermelho", "2026-10")
    assert disp["variacao"] == pytest.approx(0.9930 - 0.9971)
    assert "visão geral do painel" in disp["dica"] and "2.1 II" in disp["dica"]
    tempo = corpo["indicadores"]["tempo_resposta"]
    assert (tempo["valor"], tempo["faixa"], tempo["meta"], tempo["apis_nc"]) == (1.05, "amarelo", 1.0, 1)
    assert tempo["variacao"] == pytest.approx(0.23)
    desc = corpo["indicadores"]["desconformidades"]
    assert (desc["valor"], desc["avaliados"], desc["anterior"], desc["variacao"], desc["itens"]) == (
        2, 3, 1, 1, ["2.1 I", "2.4"])
    # Agosto não tem histórico: fica None na tendência, nunca zero.
    assert [(t["mes"], t["disponibilidade"], t["safra"]) for t in corpo["tendencia"]] == [
        ("2026-08", None, None), ("2026-09", 0.9952, "fechada"), ("2026-10", 0.9971, "fechada"),
        ("2026-11", 0.9930, "previa")]
    assert [d["id"] for d in corpo["por_dominio"]] == ["contas", "credito"]
    contas = corpo["por_dominio"][0]
    assert (contas["disponibilidade"], contas["apis"], contas["faixa"], contas["faixa_tempo"]) == (
        0.999, 1, "verde", "verde")
    familias = {f["familia"]: f for f in corpo["mapa"]["familias"]}
    assert set(familias) == {"accounts", "loans", "/open-banking/inexistente/v1"}  # fora do mapa, pela API
    assert familias["/open-banking/inexistente/v1"]["dominio"] == "sem_dominio"
    assert [c["faixa"] for c in familias["loans"]["celulas"]] == ["sem", "vermelho", "vermelho", "vermelho"]
    assert [c["faixa"] for c in familias["accounts"]["celulas"]] == ["sem", "verde", "verde", "verde"]

    # Com o domínio, os números saem das APIs dele, ponderados; o mapa e o score ficam só com ele.
    credito = conformidade(conn, dominios, FiltrosGlobais("90d", dominio="credito"), T0)
    disp = credito["indicadores"]["disponibilidade"]
    assert (disp["valor"], disp["apis"], disp["apis_nc"], disp["faixa"]) == (0.98, 1, 1, "vermelho")
    assert "Operações de crédito" in disp["dica"] and "ponderada pelas chamadas válidas" in disp["dica"]
    assert [d["id"] for d in credito["por_dominio"]] == ["credito"]
    assert [f["familia"] for f in credito["mapa"]["familias"]] == ["loans"]
    assert credito["indicadores"]["desconformidades"]["valor"] == 2  # não tem quebra por domínio

    # Um período sem histórico: tudo fica sem valor.
    vazio = conformidade(conn, dominios, FiltrosGlobais("7d"), datetime(2027, 3, 1, tzinfo=UTC))
    assert (vazio["competencia"], vazio["indicadores"]["disponibilidade"]["valor"], vazio["por_dominio"]) == (
        None, None, [])
    assert vazio["indicadores"]["disponibilidade"]["faixa"] == "sem"


def test_api_da_conformidade_valida_os_filtros(caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    resposta = cliente.get("/api/conformidade", params={"periodo": "90d", "dominio": "credito"})
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert {"meses", "competencia", "indicadores", "tendencia", "por_dominio", "mapa", "meta"} <= set(corpo)
    assert set(corpo["indicadores"]) == {"disponibilidade", "tempo_resposta", "desconformidades"}
    assert corpo["meta"]["margem"] == 0.0025
    resposta = cliente.get("/api/conformidade", params={"periodo": "1a"})
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "Período inválido: 1a. Use 7d, 30d, 90d, 12m.")
    resposta = cliente.get("/api/conformidade", params={"dominio": "emprestimos"})
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "Domínio inexistente: emprestimos.")
