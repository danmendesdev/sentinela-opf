"""A história fictícia dos prints do README (#68): monta sem rede e sem dado real, e as telas contam a mesma história."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinela.app import criar_app
from sentinela.cli import main
from sentinela.historia import BALANCES, PRINTS, gerar_prints, montar_historia

RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def historia(tmp_path_factory):
    dados = tmp_path_factory.mktemp("historia")
    banco = montar_historia(dados, datetime.now(UTC))
    return dados, banco


@pytest.fixture(scope="module")
def cliente(historia):
    dados, banco = historia
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SENTINELA_DATA", str(dados))
        yield TestClient(criar_app(banco=banco, config=RAIZ / "config" / "fontes.yaml"))


def _indicadores(resposta: dict) -> dict:
    return {i["id"]: i for i in resposta["indicadores"]}


def test_historia_so_tem_dado_real_e_nenhum_de_exemplo(historia):
    dados, banco = historia
    conn = sqlite3.connect(banco)
    try:
        tabelas = [linha[0] for linha in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        for tabela in tabelas:
            colunas = {linha[1] for linha in conn.execute(f"PRAGMA table_info({tabela})")}
            if "exemplo" in colunas:
                (exemplos,) = conn.execute(f"SELECT count(*) FROM {tabela} WHERE exemplo = 1").fetchone()
                assert exemplos == 0, tabela
        sem_metrica = conn.execute(
            "SELECT id FROM fonte f WHERE ativa = 1 AND origem_conhecida = 1 "
            "AND NOT EXISTS (SELECT 1 FROM metrica_fonte m WHERE m.fonte_id = f.id)").fetchall()
        assert sem_metrica == []
        # a QuickSight de ontem falhou e entra no histórico das syncs
        (falhas,) = conn.execute("SELECT count(*) FROM coleta WHERE fonte_id = 'quicksight' AND status = 'erro'"
                                 ).fetchone()
        assert falhas == 1
    finally:
        conn.close()
    assert not list((dados / "interno").rglob("_exemplo"))


def test_telas_contam_a_mesma_historia(cliente):
    filtros = cliente.get("/api/portal/filtros").json()
    assert filtros["exemplo"] is False
    assert "Squad Contas e Saldos" in {s["nome"] for s in filtros["squads"]}

    executiva = cliente.get("/api/executiva?periodo=30d").json()
    assert not any(i["exemplo"] for i in executiva["indicadores"])
    assert _indicadores(executiva)["gaps"]["valor"] >= 3

    # a disponibilidade de outubro abaixo da meta, por causa da rota de saldos
    conformidade = cliente.get("/api/conformidade?periodo=90d").json()
    assert any(0.9941 in mes.values() for mes in conformidade["tendencia"])

    painel = cliente.get("/api/painel-dominio?periodo=30d&dominio=contas").json()
    assert _indicadores(painel)["rotas_em_risco"]["valor"] == 1
    assert any(BALANCES in json.dumps(rota) for rota in painel["rotas"])

    qualidade = _indicadores(cliente.get("/api/qualidade?periodo=30d").json())
    assert qualidade["nulo_critico"]["valor"] == 1     # o contractedAmount de loans
    assert qualidade["iqd"]["valor"] == 96.2

    agenda = cliente.get("/api/agenda?periodo=90d").json()
    assert _indicadores(agenda)["bloqueios"]["valor"] >= 1
    assert any("Cartões de Crédito" in json.dumps(evento, ensure_ascii=False) for evento in agenda["linha_do_tempo"])

    cobertura = _indicadores(cliente.get("/api/cobertura").json())
    assert cobertura["desvio"]["valor"] == 3          # contas, cartões e crédito

    riscos = cliente.get("/api/riscos").json()
    assert riscos["contagens"]["abertos"] == 4


def test_prints_cobrem_as_telas_do_menu_e_o_comando_existe(capsys):
    arquivos = {arquivo for arquivo, _ in PRINTS}
    assert {"visao-executiva.png", "visao-operacional.png", "coletas.png", "riscos.png", "cobertura.png",
            "incidentes.png"} <= arquivos
    with pytest.raises(SystemExit) as saida:
        main(["prints", "--help"])
    assert saida.value.code == 0
    assert "--saida" in capsys.readouterr().out


def test_hidden_vale_mais_que_a_classe():
    """O selo Exemplo dos filtros globais tem `hidden`, mas o display do `.selo` o mostrava sempre."""
    css = (RAIZ / "sentinela" / "web" / "estilo.css").read_text(encoding="utf-8")
    assert "[hidden] { display: none !important; }" in css


@pytest.mark.navegador
@pytest.mark.skipif(os.environ.get("SENTINELA_TESTE_NAVEGADOR") != "1", reason="defina SENTINELA_TESTE_NAVEGADOR=1")
def test_firefox_fotografa_cada_tela_da_historia(tmp_path):
    gravados = gerar_prints(tmp_path, espera_s=1.5)
    assert [p.name for p in gravados] == [arquivo for arquivo, _ in PRINTS]
    for png in gravados:
        assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and png.stat().st_size > 20_000, png.name
