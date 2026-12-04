"""#56: o portal do time: a tabela das rotas antigas declarada em portal.js, os filtros globais e as opções deles.
A massa é fictícia: squads e BUs inventadas."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from sentinela.app import criar_app
from sentinela.config import carregar_dominios
from sentinela.portal import PERIODOS, FiltrosGlobais, filtros_globais, opcoes_filtros

RAIZ = Path(__file__).resolve().parent.parent
WEB = RAIZ / "sentinela" / "web"
CONFIG_REPO = RAIZ / "config" / "fontes.yaml"
T0 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)


def rotas_antigas() -> list[tuple[str, str]]:
    """A tabela ROTAS_ANTIGAS de portal.js, lida como JSON."""
    texto = (WEB / "portal.js").read_text(encoding="utf-8")
    bloco = re.search(r"^const ROTAS_ANTIGAS = (\[.*?^\]);", texto, re.M | re.S)
    assert bloco, "ROTAS_ANTIGAS não encontrada em portal.js"
    return [tuple(par) for par in json.loads(bloco.group(1))]


def redirecionar(caminho: str) -> str | None:
    """O mesmo que `rotaRedirecionada` de portal.js: a primeira expressão que casar, com o grupo ausente vazio."""
    for expressao, destino in rotas_antigas():
        casou = re.search(expressao, caminho)
        if casou:
            return re.sub(r"\$(\d)", lambda m: casou.group(int(m.group(1))) or "", destino)
    return None


@pytest.mark.parametrize(("antiga", "nova"), [
    ("/operacional", "/fontes"),
    ("/operacional/quicksight", "/fontes/quicksight"),
    ("/coletas", "/fontes/coletas"),
    ("/coletas/quicksight", "/fontes/coletas/quicksight"),
    ("/coletas/quicksight/painel-1?x=1", "/fontes/coletas/quicksight/painel-1?x=1"),
    ("/problemas", "/incidentes/problemas"),
    ("/problemas?status=todos&ordem=idade", "/incidentes/problemas?status=todos&ordem=idade"),
    ("/problemas?nivel=risco", "/incidentes/problemas?nivel=risco"),
    ("/problemas/12", "/incidentes/problemas/12"),
    ("/triar", "/incidentes/triar"),
    ("/triar?origem=service_desk", "/incidentes/triar?origem=service_desk"),
    ("/incidentes?status=todos&problema=3", "/incidentes/lista?status=todos&problema=3"),
    ("/incidentes?periodo=90d&texto=%2312", "/incidentes/lista?periodo=90d&texto=%2312"),
])
def test_rota_antiga_redireciona_para_a_nova(antiga, nova):
    assert redirecionar(antiga) == nova
    assert redirecionar(nova) is None  # a rota nova não redireciona de novo


@pytest.mark.parametrize("atual", [
    "/", "/incidentes", "/incidentes?periodo=90d&dominio=contas", "/incidentes?subtexto=1", "/incidentes/lista",
    "/riscos", "/riscos/3", "/dominios/credito", "/fontes", "/fontes/coletas", "/manual/2.1", "/operacionalx",
])
def test_rota_atual_nao_redireciona(atual):
    assert redirecionar(atual) is None


def test_filtros_globais_validam_periodo_e_dominio():
    dominios = carregar_dominios()
    assert filtros_globais(dominios) == FiltrosGlobais("30d", None, None, None)
    filtros = filtros_globais(dominios, " 90d ", "credito", " BU Fictícia ", "")
    assert filtros == FiltrosGlobais("90d", "credito", "BU Fictícia", None)
    assert filtros.dias == 90 and filtros.inicio(T0) == datetime(2026, 8, 25, 12, 0, tzinfo=UTC)
    assert filtros.anterior(T0) == (datetime(2026, 5, 27, 12, 0, tzinfo=UTC), datetime(2026, 8, 25, 12, 0, tzinfo=UTC))
    assert FiltrosGlobais("12m").dias == 365 and set(PERIODOS) == {"7d", "30d", "90d", "12m"}
    with pytest.raises(HTTPException) as erro:
        filtros_globais(dominios, periodo="1a")
    assert (erro.value.status_code, erro.value.detail) == (422, "Período inválido: 1a. Use 7d, 30d, 90d, 12m.")
    with pytest.raises(HTTPException) as erro:
        filtros_globais(dominios, dominio="emprestimos")  # um produto não é domínio
    assert (erro.value.status_code, erro.value.detail) == (422, "Domínio inexistente: emprestimos.")


def _rota(conn, rota: str, bu: str | None, squad: str | None, exemplo: int = 0) -> None:
    conn.execute(
        "INSERT INTO rota_dominio (rota, marcas, dominio, macrogrupo, bu, squad, origem, exemplo, atualizado_em) "
        "VALUES (?, '[]', 'contas', 'dados_cadastrais', ?, ?, 'catalogo', ?, '2026-11-23T12:00:00Z')",
        (rota, bu, squad, exemplo))


def test_opcoes_dos_filtros_pelo_mapa_de_domínios(conn):
    dominios = carregar_dominios()
    conn.execute("DELETE FROM rota_dominio")
    vazio = opcoes_filtros(conn, dominios)
    assert (vazio["bus"], vazio["squads"], vazio["exemplo"]) == ([], [], False)
    assert [p["id"] for p in vazio["periodos"]] == ["7d", "30d", "90d", "12m"] and vazio["periodo_padrao"] == "30d"
    assert [d["id"] for d in vazio["dominios"]] == [d.id for d in dominios.dominios]

    _rota(conn, "/open-banking/a", "BU Beta", "Squad Contas")
    _rota(conn, "/open-banking/b", "BU Alfa", "Squad Crédito", exemplo=1)
    _rota(conn, "/open-banking/c", "BU Alfa", "Squad Crédito")
    _rota(conn, "/open-banking/d", None, None)
    opcoes = opcoes_filtros(conn, dominios)
    assert opcoes["bus"] == ["BU Alfa", "BU Beta"]
    assert opcoes["squads"] == [{"nome": "Squad Contas", "bu": "BU Beta"}, {"nome": "Squad Crédito", "bu": "BU Alfa"}]
    assert opcoes["exemplo"] is True


def test_api_das_opcoes_dos_filtros(caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    resposta = cliente.get("/api/portal/filtros")
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert set(corpo) == {"periodos", "periodo_padrao", "dominios", "bus", "squads", "exemplo"}
    assert {"id": "credito", "nome": "Operações de crédito"} in corpo["dominios"]
