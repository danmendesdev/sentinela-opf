"""#46: a sincronização de outro processo (a linha de comando ou um script) aparece na tela e trava a próxima."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from sentinela import banco
from sentinela.app import criar_app
from sentinela.banco import agora as agora_utc
from sentinela.banco import para_iso
from sentinela.coleta_metricas import orquestrador
from sentinela.coleta_metricas.api import MENSAGEM_SYNC_EXTERNA
from sentinela.coleta_metricas.orquestrador import (
    MENSAGEM_ORFA,
    SincronizacaoEmAndamento,
    informar_progresso,
    processo_vivo,
    sincronizar,
)
from sentinela.seed import semear_exemplos
from tests.conftest import CONFIG_REPO
from tests.test_tela_executiva import T0, ColetorTeste


@pytest.fixture
def outro_processo():
    """Um processo vivo que não é o dos testes, no papel da linha de comando que está sincronizando."""
    processo = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    yield processo
    processo.kill()
    processo.wait(timeout=10)


def _abrir_sincronizacao(conn, pid: int, fontes: list[str], *, origem: str = "linha_de_comando",
                        item: tuple[str, str] | None = None) -> int:
    sincronizacao_id = conn.execute(
        "INSERT INTO sincronizacao (origem, pid, processo_iniciado, fontes, iniciada_em, item_forcado, "
        "item_forcado_nome) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (origem, pid, orquestrador._inicio_do_processo(pid),
         json.dumps([{"fonte_id": f, "grupo": f} for f in fontes]), para_iso(agora_utc()), *(item or (None, None))),
    ).lastrowid
    conn.commit()
    return sincronizacao_id


def _coleta_em_andamento(conn, sincronizacao_id: int, fonte_id: str, **progresso) -> None:
    conn.execute(
        "INSERT INTO coleta (fonte_id, iniciada_em, status, exemplo, sincronizacao_id, etapa, feito, total, item) "
        "VALUES (?, ?, 'em_andamento', 0, ?, ?, ?, ?, ?)",
        (fonte_id, para_iso(agora_utc()), sincronizacao_id, progresso.get("etapa"), progresso.get("feito"),
         progresso.get("total"), progresso.get("item")))
    conn.commit()


# --- unitário


def test_processo_vivo_pelo_pid_e_pelo_inicio():
    meu = os.getpid()
    inicio = orquestrador._inicio_do_processo(meu)
    assert inicio is not None and inicio.isdigit()
    assert processo_vivo(meu, inicio) and processo_vivo(meu, None)
    assert not processo_vivo(meu, str(int(inicio) + 1))   # o pid foi reaproveitado por outro processo
    terminado = subprocess.Popen([sys.executable, "-c", "pass"])
    terminado.wait(timeout=10)
    assert not processo_vivo(terminado.pid, None)
    assert orquestrador._inicio_do_processo(terminado.pid) is None


def test_mensagem_da_sincronizacao_em_andamento_diz_as_fontes_e_a_hora_local():
    erro = SincronizacaoEmAndamento("QuickSight", "2026-11-19T13:22:00Z")
    assert erro.desde == datetime(2026, 11, 19, 13, 22, tzinfo=UTC).astimezone().strftime("%H:%M")
    assert str(erro) == f"Já há uma sincronização em andamento (QuickSight, desde {erro.desde}). Espere terminar."


# --- integrado


def test_sincronizar_registra_a_sincronizacao_e_liga_as_coletas(conn):
    sincronizar(conn, [ColetorTeste("informes"), ColetorTeste("guia_ux", falhar=True)], agora=T0)
    linha = conn.execute("SELECT * FROM sincronizacao").fetchone()
    assert (linha["origem"], linha["pid"], linha["fonte_id"], linha["forcada"]) == (
        "linha_de_comando", os.getpid(), None, 0)
    assert linha["finalizada_em"] is not None and linha["erro"] is None
    assert json.loads(linha["fontes"]) == [{"fonte_id": "informes", "grupo": "informes"},
                                           {"fonte_id": "guia_ux", "grupo": "guia_ux"}]
    ligadas = dict(conn.execute("SELECT fonte_id, sincronizacao_id FROM coleta"))
    assert ligadas == {"informes": linha["id"], "guia_ux": linha["id"]}


def test_item_forcado_so_com_uma_fonte_forcada_e_um_item():
    def com(forcar=False, itens=None, fonte="quicksight"):
        coletor = ColetorTeste(fonte)
        coletor.forcar, coletor.forcar_itens = forcar, itens
        return coletor

    assert orquestrador.item_forcado([com(True, frozenset({"d1"}))]) == "d1"
    assert orquestrador.item_forcado([com(False, frozenset({"d1"}))]) is None          # sem forçar
    assert orquestrador.item_forcado([com(True, None)]) is None                         # a fonte inteira
    assert orquestrador.item_forcado([com(True, frozenset({"d1", "d2"}))]) is None      # mais de um item
    assert orquestrador.item_forcado([com(True, frozenset({"d1"})), com(fonte="informes")]) is None
    assert orquestrador.item_forcado([ColetorTeste("informes")]) is None                 # coletor sem a opção


def test_o_seed_nao_registra_a_sincronizacao(conn, config):
    """Os dados de exemplo não são uma sincronização: a tela não mostra o seed como uma de fora."""
    assert semear_exemplos(conn, config, referencia=T0) > 0
    assert conn.execute("SELECT count(*) FROM sincronizacao").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM coleta WHERE sincronizacao_id IS NOT NULL").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM coleta").fetchone()[0] > 0


def test_sincronizacao_com_erro_geral_fecha_com_o_erro(conn, monkeypatch):
    def quebrar(*args, **kwargs):
        raise RuntimeError("avaliação fictícia quebrou")

    monkeypatch.setattr(orquestrador, "avaliar_riscos", quebrar)
    with pytest.raises(RuntimeError):
        sincronizar(conn, [ColetorTeste("informes")], agora=T0)
    linha = conn.execute("SELECT finalizada_em, erro FROM sincronizacao").fetchone()
    assert linha["finalizada_em"] is not None
    assert linha["erro"] == "RuntimeError: avaliação fictícia quebrou"


def test_sincronizar_recusa_com_outro_processo_vivo_e_segue_depois_que_ele_morre(conn, outro_processo):
    aberta = _abrir_sincronizacao(conn, outro_processo.pid, ["service_desk", "mqd"])
    _coleta_em_andamento(conn, aberta, "service_desk")
    coletor = ColetorTeste("informes")
    with pytest.raises(SincronizacaoEmAndamento) as recusa:
        sincronizar(conn, [coletor], agora=T0)
    assert recusa.value.descricao == "Service Desk, MQD"
    assert coletor.cursores == []
    assert conn.execute("SELECT count(*) FROM sincronizacao").fetchone()[0] == 1
    # a coleta do outro processo, viva, não é órfã
    assert conn.execute("SELECT status FROM coleta WHERE fonte_id = 'service_desk'").fetchone()[0] == "em_andamento"

    outro_processo.kill()
    outro_processo.wait(timeout=10)
    sincronizar(conn, [coletor], agora=T0)
    assert coletor.cursores == [None]
    morta = conn.execute("SELECT finalizada_em, erro FROM sincronizacao WHERE id = ?", (aberta,)).fetchone()
    assert morta["finalizada_em"] is not None and morta["erro"] == MENSAGEM_ORFA
    orfa = conn.execute("SELECT status, erro FROM coleta WHERE fonte_id = 'service_desk'").fetchone()
    assert (orfa["status"], orfa["erro"]) == ("erro", MENSAGEM_ORFA)


def test_sincronizacao_deste_processo_que_ficou_aberta_nao_trava(conn):
    """O processo só roda uma por vez: a que ficou aberta nele é resto de uma falha."""
    aberta = _abrir_sincronizacao(conn, os.getpid(), ["informes"])
    sincronizar(conn, [ColetorTeste("informes")], agora=T0)
    assert conn.execute("SELECT erro FROM sincronizacao WHERE id = ?", (aberta,)).fetchone()[0] == MENSAGEM_ORFA


def test_muitas_fontes_na_mensagem_viram_a_contagem(conn, outro_processo):
    _abrir_sincronizacao(conn, outro_processo.pid, ["informes", "guia_ux", "mqd", "fvp"])
    with pytest.raises(SincronizacaoEmAndamento) as recusa:
        sincronizar(conn, [ColetorTeste("diretorio")], agora=T0)
    assert recusa.value.descricao == "4 fontes"


def test_andamento_vai_para_o_banco_a_cada_2_s_e_pula_com_o_banco_ocupado(caminho_db, conn, monkeypatch):
    lidos: list[tuple] = []

    def ler() -> tuple:
        leitor = banco.conectar(caminho_db)
        try:
            return tuple(leitor.execute("SELECT etapa, feito, total, item, item_etapa FROM coleta "
                                        "WHERE status = 'em_andamento'").fetchone())
        finally:
            leitor.close()

    class Informante(ColetorTeste):
        def coletar(self, conn_coleta, cursor, agora):
            informar_progresso("Lendo os informes fictícios", 1, 3, item="informe-1", item_etapa="página 1")
            lidos.append(ler())
            informar_progresso("Segunda chamada, dentro dos 2 s", 2, 3)
            lidos.append(ler())
            monkeypatch.setattr(orquestrador, "INTERVALO_PROGRESSO_S", 0)
            ocupado = banco.conectar(caminho_db)
            ocupado.execute("BEGIN IMMEDIATE")
            relogio = time.monotonic()
            informar_progresso("Com o banco ocupado", 3, 3)
            lidos.append(round(time.monotonic() - relogio, 1))
            ocupado.rollback()
            ocupado.close()
            lidos.append(ler())
            informar_progresso("Banco livre de novo", 3, 3)
            lidos.append(ler())
            return super().coletar(conn_coleta, cursor, agora)

    sincronizar(conn, [Informante("informes")], agora=T0, abrir_conexao=lambda: banco.conectar(caminho_db))
    assert lidos == [
        ("Lendo os informes fictícios", 1, 3, "informe-1", "página 1"),
        ("Lendo os informes fictícios", 1, 3, "informe-1", "página 1"),
        0.0,
        ("Lendo os informes fictícios", 1, 3, "informe-1", "página 1"),
        ("Banco livre de novo", 3, 3, None, None),
    ]
    assert conn.execute("SELECT progresso_em FROM coleta").fetchone()[0] is not None


def test_api_mostra_a_sincronizacao_de_fora_e_recusa_outra(caminho_db, outro_processo):
    app = criar_app(banco=caminho_db, config=CONFIG_REPO)
    cliente = TestClient(app)
    conn = banco.conectar(caminho_db)
    try:
        aberta = _abrir_sincronizacao(conn, outro_processo.pid, ["quicksight", "pcm"],
                                      item=("00000001-0000-4000-8000-000000000000", "Painel Fictício"))
        _coleta_em_andamento(conn, aberta, "quicksight", etapa="Exportando o Painel Fictício", feito=3, total=22,
                             item="00000001-0000-4000-8000-000000000000")
    finally:
        conn.close()

    execucao = cliente.get("/api/sync").json()["execucao"]
    assert (execucao["origem"], execucao["status"], execucao["id"]) == ("externa", "em_andamento", f"externa-{aberta}")
    assert (execucao["item_forcado"], execucao["item_forcado_nome"]) == (
        "00000001-0000-4000-8000-000000000000", "Painel Fictício")   # #49
    assert [(f["fonte_id"], f["status"]) for f in execucao["fontes"]] == [
        ("quicksight", "em_andamento"), ("pcm", "pendente")]
    quicksight = execucao["fontes"][0]
    assert (quicksight["nome"], quicksight["etapa"], quicksight["feito"], quicksight["total"], quicksight["item"]) == (
        "Dashboards do QuickSight", "Exportando o Painel Fictício", 3, 22, "00000001-0000-4000-8000-000000000000")
    assert (execucao["total_fontes"], execucao["fontes_concluidas"], execucao["etapa"]) == (
        2, 0, orquestrador.ETAPA_COLETA)

    for url in ("/api/sync", "/api/sync?fonte=informes"):
        recusa = cliente.post(url)
        assert recusa.status_code == 409
        assert recusa.json()["detail"] == MENSAGEM_SYNC_EXTERNA

    outro_processo.kill()
    outro_processo.wait(timeout=10)
    resposta = cliente.get("/api/sync")
    assert "em_andamento" not in resposta.text   # a conferência de reinício seguro procura esse texto
    morta = resposta.json()["execucao"]
    assert (morta["origem"], morta["status"], morta["erro"]) == ("externa", "concluida", MENSAGEM_ORFA)
    assert [(f["status"], f["erro"]) for f in morta["fontes"]] == [("erro", MENSAGEM_ORFA), ("pendente", None)]

    assert cliente.post("/api/sync").status_code == 202
    app.state.sync.aguardar(timeout=30)
    propria = cliente.get("/api/sync").json()["execucao"]
    assert (propria["origem"], propria["status"]) == ("tela", "concluida")   # a mais recente das duas
    registrada = banco.conectar(caminho_db)
    try:
        origens = [r[0] for r in registrada.execute("SELECT origem FROM sincronizacao ORDER BY id")]
    finally:
        registrada.close()
    assert origens == ["linha_de_comando", "tela"]


def test_tela_recusa_quando_a_de_fora_comeca_entre_a_conferencia_e_o_registro(caminho_db, outro_processo,
                                                                              monkeypatch):
    """O registro confere de novo, na mesma transação: a execução da tela fecha com a mensagem."""
    app = criar_app(banco=caminho_db, config=CONFIG_REPO)
    gerenciador = app.state.sync
    original = orquestrador.sincronizacao_ativa
    chamadas = {"n": 0}

    def de_fora_logo_depois_da_conferencia(conn):
        """A conferência do `iniciar` não vê nada, e a de fora começa logo em seguida, antes do registro."""
        chamadas["n"] += 1
        if chamadas["n"] > 1:
            return original(conn)
        outra = banco.conectar(caminho_db)
        try:
            _abrir_sincronizacao(outra, outro_processo.pid, ["informes"])
        finally:
            outra.close()
        return None

    monkeypatch.setattr(orquestrador, "sincronizacao_ativa", de_fora_logo_depois_da_conferencia)
    assert gerenciador.iniciar(em_segundo_plano=False) is not None
    monkeypatch.setattr(orquestrador, "sincronizacao_ativa", original)
    execucao = gerenciador.estado()
    assert execucao["status"] == "em_andamento" and execucao["origem"] == "externa"
    with gerenciador._trava:
        propria = dict(gerenciador._execucao)
    assert propria["status"] == "concluida"
    assert propria["erro"].startswith("Já há uma sincronização em andamento (Informes regulatórios, desde ")
