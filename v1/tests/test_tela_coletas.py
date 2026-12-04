"""#25: a tela Coletas para todas as fontes com coletor real, o histórico das sincronizações e o dashboard do
QuickSight exportado agora, sozinho. Massa fictícia; nada acessa a rede."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import tests.test_coletores_publicos as publicos
import tests.test_service_desk as teste_service_desk
from sentinela.banco import conectar, para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.api import MENSAGEM_SYNC_EXTERNA, criar_router
from sentinela.coleta_metricas.orquestrador import (
    LIMITE_ORFA,
    MENSAGEM_ORFA,
    FonteNaoForcavel,
    GerenciadorSync,
    _inicio_do_processo,
    forcavel_por_item,
    operacional,
    sincronizar,
)
from sentinela.coletores import COLETORES_REAIS, montar_coletores
from tests.test_mqd_fvp import CATEGORIA_MQD, anexar_mqd, chamado, mqd, rodar
from tests.test_quicksight import QuickSightFalso, coletor, dash_pagamentos, dash_unico, uuid
from tests.test_sync_externa import _abrir_sincronizacao
from tests.test_tela_executiva import ColetorTeste

T0 = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)

# As fixtures dos coletores de outros testes, com a massa fictícia de cada fonte.
sysaid = teste_service_desk.sysaid
credenciais = teste_service_desk.credenciais
portal_catalogo = publicos.portal_catalogo
portal_guia = publicos.portal_guia
portal_informes = publicos.portal_informes
diretorio_falso = publicos.diretorio_falso

CHAVES_DA_VISAO = {"rotulo_item", "detalhe", "indicadores", "situacoes", "colunas", "totais", "itens", "tabelas",
                   "observacao"}
CLASSES = {"ok", "atencao", "erro", "neutro"}


def conferir_formato_comum(visao: dict) -> None:
    """O contrato de `secoes.visao`, que a tela desenha sem conhecer a fonte."""
    json.dumps(visao)
    assert set(visao) == CHAVES_DA_VISAO
    assert all(s["classe"] in CLASSES and s["texto"] for s in visao["situacoes"].values())
    assert all(c["tipo"] in secoes.TIPOS_COLUNA for c in visao["colunas"])
    assert visao["totais"]["itens"] == len(visao["itens"]) == sum(visao["totais"]["por_situacao"].values())
    for item in visao["itens"]:
        assert {"id", "nome", "situacao", "erro"} <= set(item)
        assert item["situacao"] in visao["situacoes"]
        assert {c["campo"] for c in visao["colunas"]} <= set(item)
    for tabela in visao["tabelas"]:
        situacoes = tabela["situacoes"] or visao["situacoes"]
        for linha in tabela["linhas"]:
            assert {c["campo"] for c in tabela["colunas"]} <= set(linha)
            assert "situacao" not in linha or linha["situacao"] in situacoes
    assert all(set(i) == {"rotulo", "valor", "nota", "alerta"} for i in visao["indicadores"])


def indicadores(visao: dict) -> dict:
    return {i["rotulo"]: i["valor"] for i in visao["indicadores"]}


def coleta(conn, fonte_id: str, iniciada_em: datetime, status: str = "sucesso", *, exemplo: int = 0,
           erro: str | None = None, sincronizacao_id: int | None = None, duracao_s: float | None = 12.5) -> int:
    finalizada = None if status == "em_andamento" else para_iso(iniciada_em + timedelta(seconds=duracao_s or 0))
    coleta_id = conn.execute(
        "INSERT INTO coleta (fonte_id, iniciada_em, finalizada_em, status, itens_novos, itens_alterados, deteccoes, "
        "erro, exemplo, duracao_s, sincronizacao_id) VALUES (?, ?, ?, ?, 2, 1, 3, ?, ?, ?, ?)",
        (fonte_id, para_iso(iniciada_em), finalizada, status, erro, exemplo,
         None if status == "em_andamento" else duracao_s, sincronizacao_id)).lastrowid
    conn.commit()
    return coleta_id


def sincronizacao(conn, *, origem: str = "linha_de_comando", pid: int | None = None, forcada: int = 0,
                  finalizada: bool = True) -> int:
    pid = pid or os.getpid()
    sincronizacao_id = conn.execute(
        "INSERT INTO sincronizacao (origem, pid, processo_iniciado, forcada, fontes, iniciada_em, finalizada_em) "
        "VALUES (?, ?, ?, ?, '[]', ?, ?)",
        (origem, pid, _inicio_do_processo(pid), forcada, para_iso(T0), para_iso(T0) if finalizada else None),
    ).lastrowid
    conn.commit()
    return sincronizacao_id


# --- unitário: o formato comum ---------------------------------------------------------------------------------

def test_visao_ordena_pelas_situacoes_e_conta_os_totais():
    situacoes = {"erro": {"texto": "Com erro", "classe": "erro"}, "lido": {"texto": "Lido", "classe": "ok"},
                 "vazio": {"texto": "Vazio", "classe": "neutro"}}
    itens = [{"id": "a", "nome": "A", "situacao": "lido", "erro": None, "n": 1},
             {"id": "b", "nome": "B", "situacao": "erro", "erro": "Falhou", "n": 2},
             {"id": "c", "nome": "C", "situacao": "lido", "erro": None, "n": 3}]
    visao = secoes.visao(rotulo_item="Item", situacoes=situacoes, colunas=[secoes.coluna("n", "N", "numero")],
                         itens=itens, indicadores=[secoes.indicador("Itens", 3), secoes.indicador("Sem dado", None)])
    conferir_formato_comum(visao)
    assert [i["id"] for i in visao["itens"]] == ["b", "a", "c"]
    assert visao["totais"] == {"itens": 3, "por_situacao": {"erro": 1, "lido": 2, "vazio": 0}}
    assert indicadores(visao) == {"Itens": 3, "Sem dado": "—"}
    detalhe = secoes.item_da_visao(visao, "c")
    assert (detalhe["item"]["n"], detalhe["ficha"], detalhe["tabelas"]) == (3, [], [])
    assert secoes.item_da_visao(visao, "z") is None
    with pytest.raises(ValueError, match="Tipo de coluna desconhecido"):
        secoes.coluna("x", "X", "moeda")


def test_o_periodo_fica_curto():
    assert secoes.periodo("2026-09", "2026-10") == "09/2026 a 10/2026"
    assert secoes.periodo("2026-11-03", "2026-11-03") == "03/11/2026"
    assert secoes.periodo(None, None) is None


# --- integrado: o histórico das sincronizações -------------------------------------------------------------------

def test_historico_mostra_as_de_exemplo_so_ate_a_primeira_real(conn):
    assert secoes.historico_da_fonte(conn, "informes", T0) == {"exemplo": False, "coletas": []}
    coleta(conn, "informes", T0 - timedelta(days=2), exemplo=1)
    exemplo = secoes.historico_da_fonte(conn, "informes", T0)
    assert exemplo["exemplo"] is True and len(exemplo["coletas"]) == 1

    real = coleta(conn, "informes", T0 - timedelta(days=1), "erro", erro="Portal fora do ar")
    historico = secoes.historico_da_fonte(conn, "informes", T0)
    assert historico["exemplo"] is False
    assert historico["coletas"] == [{
        "id": real, "iniciada_em": para_iso(T0 - timedelta(days=1)),
        "finalizada_em": para_iso(T0 - timedelta(days=1) + timedelta(seconds=12.5)), "status": "erro",
        "duracao_s": 12.5, "itens_novos": 2, "itens_alterados": 1, "deteccoes": 3, "erro": "Portal fora do ar",
        "origem": None, "forcada": None, "item_forcado": None, "item_forcado_nome": None}]


def test_historico_traz_as_ultimas_vinte_com_a_origem_e_a_forcada(conn):
    pela_tela = sincronizacao(conn, origem="tela", forcada=1)
    for n in range(25):
        coleta(conn, "quicksight", T0 - timedelta(hours=25 - n), sincronizacao_id=pela_tela if n == 24 else None)
    historico = secoes.historico_da_fonte(conn, "quicksight", T0)["coletas"]
    assert len(historico) == secoes.LIMITE_HISTORICO == 20
    assert historico[0]["iniciada_em"] == para_iso(T0 - timedelta(hours=1))   # da mais nova para a mais antiga
    assert (historico[0]["origem"], historico[0]["forcada"]) == ("tela", True)
    assert (historico[1]["origem"], historico[1]["forcada"]) == (None, None)
    assert secoes.historico_da_fonte(conn, "diretorio", T0)["coletas"] == []   # cada fonte com as suas


def test_historico_mostra_a_coleta_orfa_como_erro(conn):
    terminada = sincronizacao(conn, finalizada=True)
    viva = sincronizacao(conn, finalizada=False)               # o processo dos testes, vivo
    morto = subprocess.Popen([sys.executable, "-c", "pass"])
    morto.wait(timeout=10)
    do_morto = sincronizacao(conn, pid=morto.pid, finalizada=False)
    coleta(conn, "informes", T0 - LIMITE_ORFA - timedelta(minutes=1), "em_andamento")   # sem sincronização, antiga
    coleta(conn, "informes", T0 - timedelta(minutes=5), "em_andamento")                # sem sincronização, recente
    coleta(conn, "informes", T0 - timedelta(minutes=4), "em_andamento", sincronizacao_id=terminada)
    coleta(conn, "informes", T0 - timedelta(minutes=3), "em_andamento", sincronizacao_id=do_morto)
    coleta(conn, "informes", T0 - timedelta(minutes=2), "em_andamento", sincronizacao_id=viva)
    historico = secoes.historico_da_fonte(conn, "informes", T0)["coletas"]
    assert [(c["status"], c["erro"]) for c in historico] == [
        ("em_andamento", None), ("erro", MENSAGEM_ORFA), ("erro", MENSAGEM_ORFA), ("em_andamento", None),
        ("erro", MENSAGEM_ORFA)]


# --- integrado: uma seção por fonte com coletor real ------------------------------------------------------------

def test_toda_fonte_com_coletor_real_tem_a_secao_no_formato_comum(conn, config, tmp_path, monkeypatch):
    monkeypatch.delenv("SENTINELA_SOMENTE_EXEMPLO")
    monkeypatch.setenv("SENTINELA_DATA", str(tmp_path))
    coletores = {c.fonte_id: c for c in montar_coletores(config)}
    assert set(coletores) == set(COLETORES_REAIS)
    assert all(operacional(c) for c in coletores.values())     # as certificações desde a #48
    assert {f for f, c in coletores.items() if forcavel_por_item(c)} == {"quicksight"}
    for fonte_id, c in coletores.items():
        if fonte_id == "quicksight":
            continue
        visao = c.visao_operacional(conn, T0)
        conferir_formato_comum(visao)
        for item in visao["itens"]:
            detalhe = c.item_operacional(conn, str(item["id"]), T0)
            assert detalhe["item"] == item, fonte_id
            json.dumps(detalhe)

    app = FastAPI()
    gerenciador = GerenciadorSync(lambda: conectar(tmp_path / "sentinela.db"), lambda: list(coletores.values()))
    app.include_router(criar_router(lambda: conectar(tmp_path / "sentinela.db"), gerenciador,
                                    sincronizaveis=set(coletores), forcaveis={"quicksight"},
                                    operacionais={f: c for f, c in coletores.items() if operacional(c)}))
    cliente = TestClient(app)
    assert {f["id"] for f in cliente.get("/api/coletas").json()["fontes"]} == set(COLETORES_REAIS)
    resumo = {f["id"]: f for f in cliente.get("/api/resumo").json()["fontes"]}
    assert all(resumo[f]["operacional"] for f in COLETORES_REAIS)
    for fonte_id in COLETORES_REAIS:
        secao = cliente.get(f"/api/coletas/{fonte_id}").json()
        assert secao["fonte"]["id"] == fonte_id and "coletas" in secao["historico"]
    assert cliente.get("/api/coletas/certificacoes").json()["itens"] == []
    assert cliente.get("/api/coletas/certificacoes/x").status_code == 404


def test_secoes_que_leem_o_quicksight_mostram_cada_leitura_com_o_dashboard(conn, config, monkeypatch):
    monkeypatch.delenv("SENTINELA_SOMENTE_EXEMPLO")
    conn.execute("INSERT INTO dashboard (id, nome, url, pasta, visivel, visto_em) VALUES (?, 'Painel Fictício', "
                 "'https://exemplo.invalid/d', 'quicksight/Painel Fictício', 1, ?)", (uuid(7), para_iso(T0)))
    conn.execute("INSERT INTO iqd_leitura_painel (indicador, dashboard_id, aba, linhas, nao_entendidas, inicio, fim, "
                 "exportado_em, lido_em) VALUES ('iqd', ?, 'Aba Fictícia', 40, 2, '2026-09', '2026-10', ?, ?)",
                 (uuid(7), para_iso(T0), para_iso(T0)))
    conn.execute("INSERT INTO iqd_leitura_painel (indicador, erro, lido_em) VALUES ('iqf', 'CSV sem a coluna Mês', ?)",
                 (para_iso(T0),))
    conn.execute("INSERT INTO pcm_leitura_painel (indicador, dashboard_id, linhas, data_inicio, data_fim, lido_em) "
                 "VALUES ('d1', ?, 10, '2026-11-01', '2026-11-16', ?)", (uuid(7), para_iso(T0)))
    conn.commit()
    coletores = {c.fonte_id: c for c in montar_coletores(config)}

    iqd = coletores["iqd"].visao_operacional(conn, T0)
    conferir_formato_comum(iqd)
    por_id = {i["id"]: i for i in iqd["itens"]}
    assert (por_id["iqd"]["situacao"], por_id["iqd"]["periodo"], por_id["iqd"]["dashboard"]) == (
        "ressalva", "09/2026 a 10/2026", {"texto": "Painel Fictício", "href": f"#/fontes/coletas/quicksight/{uuid(7)}"})
    assert (por_id["iqf"]["situacao"], por_id["iqf"]["erro"]) == ("erro", "CSV sem a coluna Mês")
    assert [i["id"] for i in iqd["itens"]][0] == "iqf"     # o erro vem primeiro
    assert indicadores(iqd)["Lidos"] == "1 de 4" and indicadores(iqd)["Não entendidas"] == 2

    (painel,) = coletores["pcm"].visao_operacional(conn, T0)["tabelas"]
    assert (painel["titulo"], painel["rotulo_item"]) == ("Painel do QuickSight", "Painel")
    assert [(l["id"], l["situacao"], l["periodo"]) for l in painel["linhas"]] == [
        ("d1", "lido", "01/11/2026 a 16/11/2026"), ("d7", "aguardando", None)]


def test_secao_do_service_desk_lista_os_chamados_com_o_titulo(conn, sysaid, credenciais, tmp_path):
    c = teste_service_desk.coletor(sysaid, tmp_path)
    assert sincronizar(conn, [c], agora=T0)[0].status == "sucesso"
    visao = c.visao_operacional(conn, T0)
    conferir_formato_comum(visao)
    assert visao["detalhe"] is True
    assert {i["nome"] for i in visao["itens"]} == {"Chamado #104397", "Chamado #104408", "Chamado #112289"}
    assert {i["situacao"] for i in visao["itens"]} == {"lido"}
    numeros = indicadores(visao)
    assert (numeros["Chamados visíveis"], numeros["Abertos"], numeros["Fora do prazo"]) == (3, 2, 1)
    detalhe = c.item_operacional(conn, "104397", T0)
    (anexos,) = detalhe["tabelas"]
    assert all(l["arquivo"].startswith("NOK_-_Instituicao_Ficticia_-_PF_-_") for l in anexos["linhas"])  # #54
    assert len(anexos["linhas"]) == 2
    assert c.item_operacional(conn, "999", T0) is None
    titulos = {i["id"]: i["titulo"] for i in visao["itens"]}
    assert titulos["104397"] == "FVP Manual Restrita – Falha na execução da ferramenta"
    assert "titulo" in [col["campo"] for col in visao["colunas"]]
    assert visao["observacao"] is None


def test_secao_do_mqd_mostra_a_leitura_do_log_de_cada_chamado(conn, config, tmp_path):
    dados = tmp_path / "dados"
    dados.mkdir()
    chamado(conn, 2001, CATEGORIA_MQD)
    anexar_mqd(conn, dados, 2001)
    chamado(conn, 2002, CATEGORIA_MQD, anexos_lidos=0)
    coletor_mqd = mqd(config, dados)
    rodar(conn, coletor_mqd)
    visao = coletor_mqd.visao_operacional(conn, T0)
    conferir_formato_comum(visao)
    assert {i["id"]: i["situacao"] for i in visao["itens"]} == {"2001": "lido", "2002": "nao_lido"}
    detalhe = coletor_mqd.item_operacional(conn, "2001", T0)
    (anexos,) = detalhe["tabelas"]
    assert sorted(l["arquivo"] for l in anexos["linhas"]) == ["endpointDetails.csv", "endpoints.csv",
                                                              "xFapiList.csv"]   # #54: o nome inteiro
    assert [l["log"] for l in anexos["linhas"] if l["log"]] == ["Sim"]
    assert {i["id"]: i["titulo"] for i in visao["itens"]}["2001"].startswith("Chamado fictício")


def test_secoes_das_fontes_publicas(conn, portal_catalogo, portal_guia, portal_informes, diretorio_falso, tmp_path):
    catalogo = publicos.coletor_catalogo(portal_catalogo, tmp_path)
    guia = publicos.coletor_guia(portal_guia)
    informes = publicos.coletor_informes(portal_informes)
    diretorio = publicos.coletor_diretorio(diretorio_falso, tmp_path)
    for c in (catalogo, guia, informes, diretorio):
        assert sincronizar(conn, [c], agora=T0)[0].status == "sucesso"

    apis = catalogo.visao_operacional(conn, T0)
    conferir_formato_comum(apis)
    assert {i["nome"] for i in apis["itens"]} == {"[DC] API - Contas", "[DC] API - Consentimento",
                                                  "[SV] API - Pagamentos"}
    assert all(i["link"] for i in apis["itens"])

    paginas = guia.visao_operacional(conn, T0)
    conferir_formato_comum(paginas)
    assert len(paginas["itens"]) == 6 and {i["situacao"] for i in paginas["itens"]} == {"lido"}

    lista = informes.visao_operacional(conn, T0)
    conferir_formato_comum(lista)
    assert len(lista["itens"]) == 4
    (estranho,) = [i for i in lista["itens"] if i["situacao"] == "erro"]
    assert estranho["erro"] == "Host do informe não permitido"
    assert lista["itens"][0]["situacao"] == "erro"           # o que pede atenção vem primeiro

    participantes = diretorio.visao_operacional(conn, T0)
    conferir_formato_comum(participantes)
    assert {i["id"]: i["dream_bank"] for i in participantes["itens"]} == {"org-dream-bank": "Sim", "org-b": None}
    (marcas,) = participantes["tabelas"]
    assert [l["nome"] for l in marcas["linhas"]] == ["Marca Dois", "Marca Um"]
    assert diretorio.item_operacional(conn, "org-b", T0)["item"]["razao_social"] == "BANCO FICTICIO S.A."


# --- integrado: exportar agora um dashboard do QuickSight ------------------------------------------------------

class SemItem:
    """Coletor com a visão operacional que força a fonte inteira, mas não um item só."""
    fonte_id = "informes"
    forcar = False

    def coletar(self, conn, cursor, agora):
        raise AssertionError("não deveria sincronizar")

    def metricas(self, conn, agora):
        raise AssertionError("não deveria sincronizar")

    def visao_operacional(self, conn, agora):
        return {"itens": []}

    def item_operacional(self, conn, item_id, agora):
        return None


@pytest.fixture
def qs() -> QuickSightFalso:
    return QuickSightFalso({uuid(1): dash_pagamentos(), uuid(2): dash_unico()})


@pytest.fixture
def exportado(conn, qs, tmp_path):
    """Os dois dashboards exportados há uma hora, na validade: só forçando eles são exportados de novo."""
    antes = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    assert sincronizar(conn, [coletor(qs, tmp_path)], agora=antes)[0].status == "sucesso"
    qs.abertos.clear()
    return coletor(qs, tmp_path)


def _cliente(caminho_db, coletor_qs, fabrica=None) -> tuple[TestClient, GerenciadorSync]:
    gerenciador = GerenciadorSync(lambda: conectar(caminho_db), fabrica or (lambda: [coletor_qs]))
    app = FastAPI()
    app.include_router(criar_router(lambda: conectar(caminho_db), gerenciador,
                                    sincronizaveis=("quicksight", "informes"), forcaveis=("quicksight",),
                                    operacionais={"quicksight": coletor_qs, "informes": SemItem()}))
    return TestClient(app), gerenciador


def test_gerenciador_forca_so_o_dashboard_pedido(conn, caminho_db, qs, exportado):
    gerenciador = GerenciadorSync(lambda: conectar(caminho_db), lambda: [exportado])
    execucao = gerenciador.iniciar(em_segundo_plano=False, fonte_id="quicksight", item_id=uuid(2))
    assert (execucao["forcada"], execucao["item_forcado"], execucao["fonte_id"]) == (True, uuid(2), "quicksight")
    assert gerenciador.estado()["status"] == "concluida"
    assert qs.abertos == [uuid(2)]
    assert exportado.forcar_itens == frozenset({uuid(2)})
    sem_item = GerenciadorSync(lambda: conectar(caminho_db), lambda: [ColetorTeste("informes")])
    with pytest.raises(FonteNaoForcavel):
        sem_item.iniciar(em_segundo_plano=False, fonte_id="informes", item_id="x")


def test_rota_de_forcar_exporta_so_o_dashboard_e_a_linha_mostra_no_historico(conn, caminho_db, qs, exportado,
                                                                             tmp_path):
    cliente, gerenciador = _cliente(caminho_db, exportado)
    resposta = cliente.post(f"/api/coletas/quicksight/{uuid(2)}/forcar", json={})
    assert resposta.status_code == 202
    execucao = resposta.json()["execucao"]
    assert (execucao["status"], execucao["item_forcado"], execucao["forcada"]) == ("em_andamento", uuid(2), True)
    assert execucao["item_forcado_nome"] == "Monitoramento Fictício"
    gerenciador.aguardar(timeout=30)
    assert qs.abertos == [uuid(2)]
    assert cliente.get("/api/sync").json()["execucao"]["status"] == "concluida"
    (ultima, *_) = cliente.get("/api/coletas/quicksight").json()["historico"]["coletas"]
    assert (ultima["status"], ultima["origem"], ultima["forcada"]) == ("sucesso", "tela", True)
    assert (ultima["item_forcado"], ultima["item_forcado_nome"]) == (uuid(2), "Monitoramento Fictício")   # #49

    # A fonte inteira forçada continua só "forçada", sem item (em produção, cada sincronização monta coletores novos).
    inteira = coletor(qs, tmp_path)
    inteira.forcar = True
    sincronizar(conn, [inteira], origem="tela")
    (ultima, *_) = cliente.get("/api/coletas/quicksight").json()["historico"]["coletas"]
    assert (ultima["forcada"], ultima["item_forcado"], ultima["item_forcado_nome"]) == (True, None, None)


def test_rota_de_forcar_recusa_o_que_nao_da_para_exportar(conn, caminho_db, qs, exportado):
    cliente, _ = _cliente(caminho_db, exportado)
    quem = {"usuario": "Pessoa Fictícia", "motivo": "Painel em revisão"}
    assert cliente.post(f"/api/coletas/quicksight/{uuid(1)}/ingestao", json={"ativa": False, **quem}).status_code == 200
    conn.execute("UPDATE dashboard SET visivel = 0 WHERE id = ?", (uuid(2),))
    conn.commit()
    erros = [
        ("quicksight", uuid(9), 404, f"O dashboard '{uuid(9)}' não existe."),
        ("mqd", uuid(2), 404, "A fonte 'mqd' não tem a visão operacional."),
        ("informes", "x", 404, "A fonte 'informes' não permite forçar a coleta de um item só."),
        ("quicksight", uuid(1), 422,
         "A ingestão de 'Painel Fictício: Pagamentos/PIX' está desligada: religue-a antes de exportar."),
        ("quicksight", uuid(2), 422,
         "O dashboard 'Monitoramento Fictício' não aparece mais na lista do QuickSight: não dá para exportá-lo."),
    ]
    for fonte_id, item_id, codigo, mensagem in erros:
        resposta = cliente.post(f"/api/coletas/{fonte_id}/{item_id}/forcar", json={})
        assert (resposta.status_code, resposta.json()["detail"]) == (codigo, mensagem), (fonte_id, item_id)
    # Só JSON e sem campos: barra o formulário de outro site.
    url = f"/api/coletas/quicksight/{uuid(1)}/forcar"
    assert cliente.post(url, json={"extra": 1}).status_code == 422
    assert cliente.post(url, content="{}", headers={"Content-Type": "text/plain"}).status_code == 422
    assert qs.abertos == []                                  # nenhuma recusa chegou a sincronizar


def test_rota_de_forcar_recusa_com_outra_sincronizacao_em_andamento(conn, caminho_db, qs, exportado):
    lento = ColetorTeste("informes", demora=1.0)
    cliente, gerenciador = _cliente(caminho_db, exportado, fabrica=lambda: [lento, exportado])
    assert gerenciador.iniciar(fonte_id="informes") is not None
    resposta = cliente.post(f"/api/coletas/quicksight/{uuid(2)}/forcar", json={})
    assert (resposta.status_code, resposta.json()["detail"]) == (409, "Já existe uma sincronização em andamento.")
    gerenciador.aguardar(timeout=30)

    outro = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        _abrir_sincronizacao(conn, outro.pid, ["iqd"])
        resposta = cliente.post(f"/api/coletas/quicksight/{uuid(2)}/forcar", json={})
        assert (resposta.status_code, resposta.json()["detail"]) == (409, MENSAGEM_SYNC_EXTERNA)
    finally:
        outro.kill()
        outro.wait(timeout=10)
    assert qs.abertos == []


# --- integrado: a linha de comando ----------------------------------------------------------------------------

def test_cli_exporta_so_o_dashboard_pedido(conn, qs, exportado, tmp_path, monkeypatch, capsys):
    from sentinela import coletores as registro
    from sentinela.cli import main

    monkeypatch.setenv("SENTINELA_DATA", str(tmp_path))
    monkeypatch.setattr(registro, "montar_coletores", lambda config: [exportado])

    assert main(["sync", "--dashboard", uuid(2)]) == 2
    assert "--dashboard precisa de --fonte quicksight" in capsys.readouterr().err
    assert main(["sync", "--fonte", "mqd", "--dashboard", uuid(2)]) == 2
    assert "--dashboard precisa de --fonte quicksight" in capsys.readouterr().err
    assert main(["sync", "--fonte", "quicksight", "--dashboard", uuid(9)]) == 2
    assert f"Erro: O dashboard '{uuid(9)}' não existe." in capsys.readouterr().err
    assert qs.abertos == []

    assert main(["sync", "--fonte", "quicksight", "--dashboard", uuid(2)]) == 0
    assert qs.abertos == [uuid(2)]
    (ultima, *_) = secoes.historico_da_fonte(conn, "quicksight", datetime.now(UTC))["coletas"]
    assert (ultima["status"], ultima["origem"], ultima["forcada"]) == ("sucesso", "linha_de_comando", True)
    assert (ultima["item_forcado"], ultima["item_forcado_nome"]) == (uuid(2), "Monitoramento Fictício")   # #49

    monkeypatch.setattr(registro, "montar_coletores", lambda config: [SemItem()])
    monkeypatch.setattr(SemItem, "fonte_id", "quicksight")
    assert main(["sync", "--fonte", "quicksight", "--dashboard", uuid(2)]) == 2
    assert "não exporta um dashboard só" in capsys.readouterr().err
