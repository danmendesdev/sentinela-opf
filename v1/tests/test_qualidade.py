"""#58: a tela Qualidade do dado: a PCM, as falhas de campo dos logs do MQD e do FVP, o IQD e o IQF, pelo período e
pelo domínio. A massa é fictícia: rotas, campos, mensagens, números e meses inventados, no formato que a PCM, o
leitor dos logs e o IQD gravam."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinela.app import criar_app
from sentinela.config import carregar_dominios
from sentinela.nucleo.motor import Deteccao, registrar_deteccoes
from sentinela.portal import FiltrosGlobais
from sentinela.qualidade import (
    Metas,
    caminho_open_banking,
    campo_e_erro,
    categoria_da_falha,
    chave_da_rota,
    ocorrencias,
    qualidade,
    situacao_rota,
)

RAIZ = Path(__file__).resolve().parent.parent
CONFIG_REPO = RAIZ / "config" / "fontes.yaml"
T0 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
CONTAS = "/open-banking/accounts/v2/accounts/{accountId}/balances"
EMPRESTIMOS = "/open-banking/loans/v2/contracts"
PCM_CONTAS = "GET /accounts/v2/accounts/{accountId}/balances"
PCM_EMPRESTIMOS = "GET /loans/v2/contracts"


def mapa_de_dominios(conn) -> None:
    conn.execute("DELETE FROM rota_dominio")
    for rota, api, familia, dominio in ((CONTAS, "/open-banking/accounts/v2", "accounts", "contas"),
                                        (EMPRESTIMOS, "/open-banking/loans/v2", "loans", "credito")):
        conn.execute(
            "INSERT INTO rota_dominio (rota, marcas, api, familia_api, dominio, macrogrupo, origem, exemplo, "
            "atualizado_em) VALUES (?, '[]', ?, ?, ?, 'dados_transacionais', 'familia', 0, '2026-11-23T12:00:00Z')",
            (rota, api, familia, dominio))


def pcm(conn, indicador: str, dia: str, rota: str, esperados: int, no_prazo: int) -> None:
    conn.execute(
        "INSERT INTO pcm_reporte_diario (indicador, data, rota, familia_api, tipo_dado, esperados, no_prazo, faltantes, "
        "percentual, dashboard_id, visual_id, lido_em) VALUES (?, ?, ?, NULL, 'fictício', ?, ?, ?, ?, 'painel', "
        "'visual', '2026-11-22T10:00:00Z')",
        (indicador, dia, rota, esperados, no_prazo, esperados - no_prazo, 100 * no_prazo / esperados))


def iqd(conn, mes: str, valor: float, familias: list[tuple]) -> None:
    conn.execute("INSERT INTO iqd_mensal (mes, instituicao, conglomerado, iqd, conforme, posicao, instituicoes, "
                 "lido_em) VALUES (?, 'Instituição Fictícia', 'Conglomerado Fictício', ?, ?, 1, 10, "
                 "'2026-11-20T10:00:00Z')", (mes, valor, int(valor >= 95)))
    for familia, iqf, requisicoes, com_erro in familias:
        conn.execute(
            "INSERT INTO iqd_familia (mes, instituicao, familia, iqf, ir, ic, ia, conforme, requisicoes, "
            "requisicoes_com_erro, tickets_abertos, tickets_encerrados, lido_em) VALUES (?, 'Instituição Fictícia', "
            "?, ?, 100, ?, 100, ?, ?, ?, 0, 1, '2026-11-20T10:00:00Z')",
            (mes, familia, iqf, iqf, int(iqf >= 95), requisicoes, com_erro))


def falha(origem: str, rota: str, tipo: str, *, descricao: str = "", ocorrido: datetime, escopo: str,
          exemplo: bool = False, conn) -> None:
    registrar_deteccoes(conn, escopo, [Deteccao(origem=origem, rota=rota, tipo=tipo, descricao=descricao,
                                                ocorrido_em=ocorrido.strftime("%Y-%m-%dT%H:%M:%SZ"))],
                        agora=ocorrido, exemplo=exemplo)


# --- unitário -----------------------------------------------------------------------------------------------------------

def test_situacao_da_rota_pela_pcm_e_pelas_falhas():
    metas = Metas(d1=95, d7=99)
    base = {"pcm_d1": 99.0, "pcm_d7": 100.0, "dias_abaixo": 0, "falhas_mqd_abertas": 0, "falhas_fvp_abertas": 0,
            "falhas_resolvidas": 0, "metas": metas}
    assert situacao_rota(**base) == ("conforme", [])
    assert situacao_rota(**base | {"pcm_d1": None, "pcm_d7": None}) == ("conforme", [])
    assert situacao_rota(**base | {"pcm_d1": 94.5}) == (
        "nao_conforme", ["PCM D+1 de 94,5%, abaixo da meta de 95%"])
    assert situacao_rota(**base | {"pcm_d7": 98.9, "falhas_mqd_abertas": 2})[1] == [
        "PCM D+7 de 98,9%, abaixo da meta de 99%", "2 falhas de campo do MQD abertas"]
    # O que é grave ganha do que pede atenção.
    assert situacao_rota(**base | {"falhas_mqd_abertas": 1, "falhas_fvp_abertas": 3})[0] == "nao_conforme"
    assert situacao_rota(**base | {"dias_abaixo": 1}) == ("em_atencao", ["1 dia da PCM abaixo da meta"])
    assert situacao_rota(**base | {"falhas_fvp_abertas": 1, "falhas_resolvidas": 2}) == (
        "em_atencao", ["1 falha de campo do FVP aberta", "2 falhas resolvidas no período"])


def test_campo_categoria_e_ocorrencias_dos_logs():
    # MQD: o Field é o caminho, e o "X is required" nomeia o campo dentro dele.
    assert campo_e_erro("mqd", "data.brand: campoFicticio is required") == (
        "data.brand.campoFicticio", "campoFicticio is required")
    assert campo_e_erro("mqd", "data.codigo: Does not match pattern '^[A-Z]{3}$'") == (
        "data.codigo", "Does not match pattern '^[A-Z]{3}$'")
    assert campo_e_erro("mqd", "campoFicticio is required") == ("campoFicticio", "campoFicticio is required")
    # FVP: o campo citado na mensagem; sem campo, a falha não é de dado.
    assert campo_e_erro("fvp", "VerificacaoFicticia: Field 'codigoFicticio' is required when field 'outro' is present")[0] \
        == "codigoFicticio"
    assert campo_e_erro("fvp", "VerificacaoFicticia: The field saldoFicticio is not defined on the swagger")[0] \
        == "saldoFicticio"
    assert campo_e_erro("fvp", "EnsureStatus: Failed to obtain expected status") == (
        None, "Failed to obtain expected status")
    assert categoria_da_falha("Field 'a' is required when field 'b' is present") == "consistencia"
    assert categoria_da_falha("Mismatch between interaction IDs") == "consistencia"
    assert categoria_da_falha("campo is required") == "nulo_critico"
    assert categoria_da_falha("Invalid type. Expected: string, given: null") == "nulo_critico"
    assert categoria_da_falha("Does not match pattern '^x$'") == "payload_invalido"
    assert categoria_da_falha("The field x is not defined on the swagger") == "payload_invalido"
    assert categoria_da_falha("Failed to obtain expected status") is None
    assert ocorrencias("mqd", "x em /r: 1.234 ocorrências (5 de 10 requisições com erro, 50%)") == 1234
    assert ocorrencias("mqd", "x em /r: 1 ocorrência") == 1
    assert ocorrencias("mqd", "sem contagem") == 1 and ocorrencias("fvp", "7 ocorrências") == 1
    # A rota da PCM e do log ganha o /open-banking; a do teste do FVP não é rota.
    assert caminho_open_banking(PCM_CONTAS) == CONTAS
    assert caminho_open_banking("/marca/open-banking/loans/v2/contracts") == EMPRESTIMOS
    assert caminho_open_banking("modulo-ficticio") is None
    assert caminho_open_banking("(endpoint não identificado)") is None
    assert chave_da_rota(PCM_CONTAS) == chave_da_rota("/accounts/v2/accounts/{id}/balances")


# --- integrado ----------------------------------------------------------------------------------------------------------

def test_qualidade_do_periodo_sem_e_com_o_dominio(conn):
    dominios = carregar_dominios()
    mapa_de_dominios(conn)
    # PCM: contas com um dia abaixo da meta no período (média ainda na meta); empréstimos abaixo da meta.
    for dias in range(1, 11):
        dia = (T0 - timedelta(days=dias)).date().isoformat()
        pcm(conn, "d1", dia, PCM_CONTAS, 100, 90 if dias == 3 else 100)
        pcm(conn, "d1", dia, PCM_EMPRESTIMOS, 100, 93)
        pcm(conn, "d7", dia, PCM_CONTAS, 100, 100)
    for dias in range(31, 36):  # o período anterior
        pcm(conn, "d1", (T0 - timedelta(days=dias)).date().isoformat(), PCM_CONTAS, 100, 98)
    # IQD: outubro é o mês publicado mais recente; setembro, o anterior.
    iqd(conn, "2026-09", 98.0, [("accounts", 99.0, 1000, 20), ("loans", 96.0, 1000, 50)])
    iqd(conn, "2026-10", 97.5, [("accounts", 99.5, 3000, 15), ("loans", 90.0, 1000, 100)])
    # Logs: uma falha do MQD aberta em contas, uma do FVP resolvida em empréstimos, uma do FVP sem campo (fica de
    # fora) e uma de exemplo (fica de fora: as duas fontes têm dado real).
    falha("mqd", "/accounts/v2/accounts/{accountId}/balances", "data.saldo: valorFicticio is required",
          descricao="... em /accounts: 1.500 ocorrências", ocorrido=T0 - timedelta(days=4), escopo="mqd:chamado/1",
          conn=conn)
    falha("fvp", PCM_EMPRESTIMOS, "VerificacaoFicticia: Field 'codigoFicticio' is required when field 'outro' is "
          "present", ocorrido=T0 - timedelta(days=6), escopo="fvp:chamado/2", conn=conn)
    registrar_deteccoes(conn, "fvp:chamado/2", [], agora=T0 - timedelta(days=2))  # resolvida
    falha("fvp", PCM_EMPRESTIMOS, "EnsureStatus: Failed to obtain expected status", ocorrido=T0 - timedelta(days=5),
          escopo="fvp:chamado/3", conn=conn)
    falha("mqd", "/loans/v2/contracts", "data.x: Does not match pattern", ocorrido=T0 - timedelta(days=5),
          escopo="mqd:chamado/9", exemplo=True, conn=conn)

    corpo = qualidade(conn, dominios, FiltrosGlobais("30d"), T0, metas=Metas())
    indicadores = {i["id"]: i for i in corpo["indicadores"]}
    assert list(indicadores) == ["pcm", "iqd", "qualidade_minima", "nulo_critico", "payload_invalido", "consistencia"]
    assert indicadores["pcm"]["valor"] == pytest.approx((990 + 930) / 2000 * 100)
    assert (indicadores["pcm"]["anterior"], indicadores["pcm"]["faixa"]) == (98.0, "verde")  # 96% na meta
    assert indicadores["pcm"]["detalhes"][0] == "2 rotas monitoradas, 1 abaixo da meta"
    assert (indicadores["iqd"]["valor"], indicadores["iqd"]["mes"], indicadores["iqd"]["variacao"]) == (
        97.5, "2026-10", -0.5)
    assert indicadores["qualidade_minima"]["valor"] == pytest.approx(100 * (1 - 115 / 4000))
    assert indicadores["qualidade_minima"]["anterior"] == pytest.approx(100 * (1 - 70 / 2000))
    assert [(indicadores[c]["valor"], indicadores[c]["faixa"]) for c in
            ("nulo_critico", "payload_invalido", "consistencia")] == [(1, "vermelho"), (0, "verde"), (1, "vermelho")]
    assert indicadores["consistencia"]["detalhes"] == ["0 abertas hoje"]

    rotas = {r["rota"]: r for r in corpo["rotas"]}
    assert set(rotas) == {PCM_CONTAS, PCM_EMPRESTIMOS}  # a falha do MQD caiu na rota da PCM, pela chave
    assert (rotas[PCM_CONTAS]["situacao"], rotas[PCM_CONTAS]["falhas_mqd"], rotas[PCM_CONTAS]["dominio"]) == (
        "nao_conforme", 1, "contas")
    assert rotas[PCM_CONTAS]["motivos"] == ["1 falha de campo do MQD aberta"]
    assert rotas[PCM_EMPRESTIMOS]["situacao"] == "nao_conforme"
    assert rotas[PCM_EMPRESTIMOS]["motivos"][0] == "PCM D+1 de 93,0%, abaixo da meta de 95%"

    campos = {c["campo"]: c for c in corpo["campos"]}
    assert set(campos) == {"data.saldo.valorFicticio", "codigoFicticio"}
    assert (campos["data.saldo.valorFicticio"]["ocorrencias"], campos["data.saldo.valorFicticio"]["categoria"],
            campos["data.saldo.valorFicticio"]["abertos"]) == (1500, "nulo_critico", 1)
    assert (campos["codigoFicticio"]["abertos"], campos["codigoFicticio"]["origens"]) == (0, ["fvp"])
    assert [(x["dominio"], x["total"]) for x in corpo["incidencia"]] == [("contas", 1), ("credito", 1)]
    grupos = {g["dominio"]: [f["familia"] for f in g["familias"]] for g in corpo["iqf"]["grupos"]}
    assert grupos == {"contas": ["accounts"], "credito": ["loans"]}
    loans = corpo["iqf"]["grupos"][1]["familias"][0]
    assert (loans["iqf"], loans["variacao"], loans["faixa"]) == (90.0, -6.0, "vermelho")

    # Com o domínio: só as rotas, as falhas e as famílias dele; o IQD vira o IQF dele, ponderado pelas requisições.
    credito = qualidade(conn, dominios, FiltrosGlobais("30d", dominio="credito"), T0, metas=Metas())
    indicadores = {i["id"]: i for i in credito["indicadores"]}
    assert indicadores["pcm"]["valor"] == pytest.approx(93.0) and indicadores["pcm"]["anterior"] is None
    assert indicadores["iqd"]["valor"] == 90.0 and "IQF das famílias do domínio" in indicadores["iqd"]["dica"]
    assert len(indicadores["qualidade_minima"]["detalhes"]) == 1  # os tickets do MQD não têm quebra por domínio
    assert [r["rota"] for r in credito["rotas"]] == [PCM_EMPRESTIMOS]
    assert [c["campo"] for c in credito["campos"]] == ["codigoFicticio"]

    # Sem dado: o indicador fica de fora, e não zerado.
    vazio = qualidade(conn, dominios, FiltrosGlobais("7d"), datetime(2026, 2, 1, tzinfo=UTC), metas=Metas())
    assert [i["id"] for i in vazio["indicadores"]] == ["nulo_critico", "payload_invalido", "consistencia"]
    assert (vazio["rotas"], vazio["iqf"]["grupos"]) == ([], [])


def test_sem_log_lido_as_falhas_de_campo_ficam_de_fora(conn):
    corpo = qualidade(conn, carregar_dominios(), FiltrosGlobais("30d"), T0, metas=Metas())
    assert corpo["indicadores"] == [] and corpo["campos"] == []


def test_api_da_qualidade_valida_os_filtros(caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    resposta = cliente.get("/api/qualidade", params={"periodo": "90d", "dominio": "credito"})
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["metas"] == {"d1": 95.0, "d7": 99.0, "iqd": 95.0}
    assert {"indicadores", "rotas", "campos", "incidencia", "iqf", "regra_situacao", "categorias"} <= set(corpo)
    resposta = cliente.get("/api/qualidade", params={"periodo": "1a"})
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "Período inválido: 1a. Use 7d, 30d, 90d, 12m.")
