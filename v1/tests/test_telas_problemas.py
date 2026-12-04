"""#32: telas de riscos, problemas, incidentes e triagem.

Consultas (SQLite temporário), API (TestClient) e o JS da tela, com massa fictícia.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from sentinela.app import criar_app
from sentinela.banco import para_iso
from sentinela.nucleo import Deteccao, SinalRisco, acoes, avaliar_riscos, registrar_deteccoes, registrar_sinais
from sentinela.nucleo.consultas import (
    ErroFiltro,
    FiltrosIncidentes,
    FiltrosProblemas,
    FiltrosRiscos,
    detalhar_problema,
    detalhar_risco,
    listar_incidentes,
    listar_problemas,
    listar_regras_triagem,
    listar_riscos,
    riscos_por_item,
)
from tests.conftest import CONFIG_REPO, RAIZ

T0 = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)
QUEM = {"usuario": "analista.ficticio", "motivo": "Motivo fictício de teste"}
WEB = RAIZ / "sentinela" / "web"
ITENS = [{"codigo": "2.2 II", "nome": "Item fictício FVP"}, {"codigo": "2.5", "nome": "Item fictício MQD"}]
EXEMPLO = ("iqd",)  # a fonte sem coleta real na massa


def dia(n: float) -> datetime:
    return T0 + timedelta(days=n)


def det(origem: str, rota: str, tipo: str, **extra) -> Deteccao:
    return Deteccao(origem=origem, rota=rota, tipo=tipo, descricao=f"Falha fictícia {tipo}",
                    titulo=f"Causa fictícia {tipo}", **extra)


def registrar(conn, escopo: str, deteccoes: list[Deteccao], momento: datetime, exemplo: bool = False) -> None:
    registrar_deteccoes(conn, escopo, deteccoes, agora=momento, exemplo=exemplo)


def chamado(conn, n: int, titulo: str, prazo: str | None = None, momento: datetime = T0) -> int:
    registrar(conn, f"service_desk:chamado/{n}", [Deteccao(
        origem="service_desk", rota="Categoria Fictícia / Sub", tipo="chamado", nome=titulo, triar=True,
        referencia=f"chamado:{n}", prazo_regulatorio=prazo)], momento)
    return conn.execute("SELECT id FROM incidente WHERE referencia = ?", (f"chamado:{n}",)).fetchone()[0]


def id_de(conn, deteccao: Deteccao, exemplo: int = 0) -> int:
    linha = conn.execute("SELECT id FROM problema WHERE chave = ? AND exemplo = ?", (deteccao.chave, exemplo))
    return linha.fetchone()[0]


def coleta_real(conn, *fontes: str) -> None:
    for fonte in fontes:
        conn.execute("INSERT INTO coleta (fonte_id, iniciada_em, status) VALUES (?, ?, 'sucesso')",
                     (fonte, para_iso(T0)))


VENCIDO = det("mqd", "/open-banking/accounts/v2/accounts", "campo_invalido", familia_api="accounts", marca="Marca A",
              prazo_regulatorio="2026-10-20", item="2.5")
PROBLEMA = det("mqd", "/open-banking/accounts/v2/accounts/{id}/balances", "campo_ausente", familia_api="accounts",
               marca="Marca B", item="2.5")
CONSENTIMENTO = det("fvp", "/open-banking/consents/v3/consents", "status_inesperado", familia_api="consents",
                    marca="Marca A", item="2.2 II", ocorrido_em="2026-09-01")
RESOLVIDO = det("fvp", "/open-banking/customers/v2/personal/identifications", "schema", item="2.2 II")
ORIGEM_JUNTADA = det("fvp", "/open-banking/payments/v4/pix/payments", "erro_500", familia_api="payments")
DESTINO = det("fvp", "/open-banking/payments/v4/pix/payments/{id}", "erro_500", familia_api="payments")
EXEMPLO_IQD = det("iqd", "/exemplo/indicador", "indisponibilidade", item="2.5")
EXEMPLO_MQD = det("mqd", "/exemplo/mqd", "falha_exemplo")


@pytest.fixture
def massa(conn):
    """Problemas de três fontes (um com o prazo vencido, um antigo, um resolvido, um juntado), chamados a triar,
    um problema da triagem com regra, riscos de sinal, do núcleo e manual, e dados de exemplo."""
    for n in (1, 2):
        registrar(conn, f"mqd:chamado/{n}", [VENCIDO], dia(0))
    registrar(conn, "mqd:chamado/3", [PROBLEMA], dia(1))
    registrar(conn, "mqd:chamado/4", [replace(PROBLEMA, marca="Marca C")], dia(1))
    registrar(conn, "fvp:chamado/1", [CONSENTIMENTO], dia(2))
    registrar(conn, "fvp:chamado/2", [RESOLVIDO], dia(1))
    registrar(conn, "fvp:chamado/2", [], dia(2))
    for n in (3, 4):
        registrar(conn, f"fvp:chamado/{n}", [ORIGEM_JUNTADA], dia(2))
        registrar(conn, f"fvp:chamado/{n + 2}", [DESTINO], dia(2))
    ids = {nome: id_de(conn, d) for nome, d in (
        ("vencido", VENCIDO), ("problema", PROBLEMA), ("consentimento", CONSENTIMENTO), ("resolvido", RESOLVIDO),
        ("origem", ORIGEM_JUNTADA), ("destino", DESTINO))}
    acoes.juntar(conn, ids["origem"], ids["destino"], **QUEM, agora=dia(3))

    ids["c1"] = chamado(conn, 1, "Timeout fictício na API A", prazo="2026-10-25")
    ids["c2"] = chamado(conn, 2, "Timeout fictício na API B")
    ids["c3"] = chamado(conn, 3, "Erro de schema fictício")
    ids["c4"] = chamado(conn, 4, "Erro de certificado fictício", prazo="2026-12-01")
    triagem = acoes.triar(conn, [ids["c4"]], novo={"titulo": "Certificados fictícios"}, **QUEM, agora=dia(4))
    ids["triagem"] = triagem["problema_id"]
    acoes.triar(conn, [ids["c3"]], problema_id=ids["triagem"], regra={"texto": "schema"}, **QUEM, agora=dia(4))

    for n in (1, 2):
        registrar(conn, f"iqd:exemplo/{n}", [EXEMPLO_IQD], dia(0), exemplo=True)
        registrar(conn, f"mqd:exemplo/{n}", [EXEMPLO_MQD], dia(0), exemplo=True)
    ids["exemplo_iqd"] = id_de(conn, EXEMPLO_IQD, exemplo=1)
    ids["exemplo_mqd"] = id_de(conn, EXEMPLO_MQD, exemplo=1)

    registrar_sinais(conn, "portal_dados", [
        SinalRisco(item="2.5", condicao="veredito", titulo="Não conforme no veredito de 10/2026", marco="2026-10"),
        SinalRisco(item="2.3", condicao="previa", titulo="Em atenção em 11/2026", gravidade="atencao",
                   marco="2026-11", referencias=("chamado:1", "chamado:2")),
    ], agora=dia(5))
    registrar_sinais(conn, "iqd", [SinalRisco(item="2.5", condicao="previa", titulo="IQD fictício abaixo da meta",
                                              marco="2026-11")], agora=dia(5), exemplo=True)
    registrar_sinais(conn, "mqd", [SinalRisco(item="2.2 II", condicao="previa", titulo="Exemplo escondido")],
                     agora=dia(5), exemplo=True)
    acoes.abrir_risco(conn, ids["triagem"], **QUEM, agora=dia(5))
    avaliar_riscos(conn, agora=dia(10))  # o consentimento (desde 01/09) é antigo: risco do 2.2 II
    ids["risco_veredito"] = conn.execute("SELECT id FROM risco WHERE condicao = 'veredito'").fetchone()[0]
    ids["risco_previa"] = conn.execute("SELECT id FROM risco WHERE item = '2.3'").fetchone()[0]
    ids["risco_problema"] = conn.execute("SELECT id FROM risco WHERE condicao = 'problema'").fetchone()[0]
    ids["risco_manual"] = conn.execute("SELECT id FROM risco WHERE condicao = 'manual'").fetchone()[0]
    acoes.aceitar_risco(conn, ids["risco_problema"], "2026-11-30", **QUEM, agora=dia(10))
    conn.commit()
    return ids


def problemas(conn, origens_exemplo=EXEMPLO, **filtros) -> list[int]:
    return [p["id"] for p in listar_problemas(conn, FiltrosProblemas(**filtros), origens_exemplo=origens_exemplo,
                                              itens=ITENS, agora=dia(10))["problemas"]]


# --- problemas ------------------------------------------------------------------------

def test_lista_padrao_traz_os_abertos_visiveis_pelo_prazo(conn, massa):
    # O prazo mais próximo primeiro; sem prazo, a ocorrência mais recente primeiro.
    assert problemas(conn) == [massa["vencido"], massa["triagem"], massa["destino"], massa["consentimento"],
                               massa["problema"], massa["exemplo_iqd"]]
    visiveis = set(problemas(conn))
    assert massa["exemplo_mqd"] not in visiveis  # mqd tem coleta real
    assert massa["origem"] not in visiveis and massa["resolvido"] not in visiveis
    assert massa["exemplo_iqd"] in visiveis


def test_filtros_se_combinam(conn, massa):
    assert set(problemas(conn, item="2.5")) == {massa["vencido"], massa["problema"], massa["exemplo_iqd"]}
    assert set(problemas(conn, item="fora_do_manual")) == {massa["destino"], massa["triagem"]}
    assert problemas(conn, origem="mqd", marca="Marca C") == [massa["problema"]]
    assert problemas(conn, familia="consents") == [massa["consentimento"]]
    assert problemas(conn, texto="schema fictício") == [massa["triagem"]]  # pelo nome de um incidente
    assert problemas(conn, texto=f"#{massa['problema']}") == [massa["problema"]]
    assert set(problemas(conn, status=("resolvido",), origem="fvp")) == {massa["resolvido"]}


def test_contagens_opcoes_ordens_e_limite(conn, massa):
    lista = listar_problemas(conn, FiltrosProblemas(), origens_exemplo=EXEMPLO, itens=ITENS, agora=dia(10))
    assert lista["total"] == 6
    assert lista["contagens"] == {"prazo_vencido": 1, "reincidentes": 0, "fora_do_manual": 2}
    assert [i["codigo"] for i in lista["opcoes"]["itens"]] == ["2.2 II", "2.5", "fora_do_manual"]
    assert lista["opcoes"]["itens"][-1]["nome"] == "Fora do manual"
    assert lista["opcoes"]["origens"] == ["fvp", "iqd", "mqd", "service_desk"]
    assert {"Marca A", "Marca B", "Marca C"} <= set(lista["opcoes"]["marcas"])
    primeiro = next(p for p in lista["problemas"] if p["id"] == massa["vencido"])
    assert (primeiro["item_nome"], primeiro["incidentes_abertos"], primeiro["riscos_abertos"]) == (
        "Item fictício MQD", 2, 1)
    assert problemas(conn, ordem="antigo")[0] == massa["consentimento"]
    assert problemas(conn, ordem="incidentes")[0] == massa["destino"]  # com os dois do problema juntado
    limitada = listar_problemas(conn, FiltrosProblemas(limite=2), origens_exemplo=EXEMPLO, agora=dia(10))
    assert (len(limitada["problemas"]), limitada["total"]) == (2, 6)


@pytest.mark.parametrize(("classe", "filtros", "mensagem"), [
    (FiltrosProblemas, {"status": ("pendente",)}, "Situação inválida: 'pendente'. Use aberto, resolvido, fechado."),
    (FiltrosProblemas, {"status": ()}, "Escolha ao menos um valor de situação."),
    (FiltrosProblemas, {"ordem": "gravidade"}, "Ordem inválida: 'gravidade'. Use prazo, recente, incidentes, antigo."),
    (FiltrosProblemas, {"limite": 0}, "O limite vai de 1 a 2000."),
    (FiltrosIncidentes, {"situacao": "nova"}, "Situação da triagem inválida: 'nova'. Use a_triar, triado, todos."),
    (FiltrosIncidentes, {"prazo": "hoje"}, "Prazo inválido: 'hoje'. Use vencido."),
    (FiltrosRiscos, {"condicao": "nivel"}, "Condição inválida: 'nivel'. Use veredito, previa, plano, problema, manual."),
])
def test_filtro_invalido_explica_o_que_aceita(classe, filtros, mensagem):
    with pytest.raises(ErroFiltro) as erro:
        classe(**filtros)
    assert str(erro.value) == mensagem


def test_lista_responde_rapido_com_milhares_de_incidentes(conn):
    """Filtros combináveis e rápidos com milhares de incidentes (5.000 em 1.000 problemas)."""
    for escopo in range(20):
        deteccoes = [det("fvp", f"/open-banking/api{(escopo * 250 + j) % 1000}/v1/recurso", "falha",
                         familia_api=f"familia{j % 12}", marca=f"Marca {escopo % 5}") for j in range(250)]
        registrar(conn, f"fvp:chamado/{escopo}", deteccoes, dia(0) + timedelta(minutes=escopo))
    conn.commit()
    assert conn.execute("SELECT count(*) FROM incidente").fetchone()[0] == 5000
    consultas = [
        FiltrosProblemas(),
        FiltrosProblemas(status=("aberto", "resolvido", "fechado"), limite=2000),
        FiltrosProblemas(marca="Marca 3", familia="familia7"),
        FiltrosProblemas(texto="api99", ordem="incidentes"),
        FiltrosProblemas(origem="fvp", ordem="recente", marca="Marca 4", item="fora_do_manual"),
    ]
    for filtros in consultas:
        inicio = time.perf_counter()
        lista = listar_problemas(conn, filtros)
        duracao = time.perf_counter() - inicio
        assert duracao < 1.0, (filtros, duracao)
        assert lista["total"] > 0, filtros
    inicio = time.perf_counter()
    assert listar_incidentes(conn, FiltrosIncidentes(texto="api9"))["total"] > 0
    assert time.perf_counter() - inicio < 1.0


def test_detalhe_do_problema(conn, massa):
    detalhe = detalhar_problema(conn, massa["triagem"], itens=ITENS)
    assert set(detalhe) == {"problema", "incidentes", "destino", "agrupados", "riscos", "regras", "acoes",
                            "linha_do_tempo"}
    assert (detalhe["problema"]["item_nome"], detalhe["problema"]["incidentes_abertos"]) == ("Fora do manual", 2)
    assert [i["id"] for i in detalhe["incidentes"]] == [massa["c4"], massa["c3"]]  # o prazo mais próximo primeiro
    assert [(r["condicao"], r["por"]) for r in detalhe["riscos"]] == [("manual", "manual")]
    assert [(r["texto"], r["pegos"]) for r in detalhe["regras"]] == [("schema", 0)]
    tipos = [e["tipo"] if e["tipo"] != "acao_manual" else e["acao"]["acao"] for e in detalhe["linha_do_tempo"]]
    assert tipos[0] == "incidente_detectado"  # o chamado chegou antes da triagem que criou o problema
    assert {"problema_criado", "triar"} <= set(tipos)

    juntado = detalhar_problema(conn, massa["destino"])
    assert [g["id"] for g in juntado["agrupados"]] == [massa["origem"]]
    assert detalhar_problema(conn, massa["origem"])["destino"]["id"] == massa["destino"]
    reaberto = detalhar_problema(conn, massa["resolvido"])
    assert [e["evento"] for e in reaberto["linha_do_tempo"] if e["tipo"] == "evento"] == ["resolvido"]
    assert detalhar_problema(conn, 999999) is None


# --- incidentes e triagem ---------------------------------------------------------------

def test_incidentes_a_triar_vencidos_e_por_problema(conn, massa):
    def ids(**filtros) -> list[int]:
        return [i["id"] for i in listar_incidentes(conn, FiltrosIncidentes(**filtros), origens_exemplo=EXEMPLO,
                                                   agora=dia(10))["incidentes"]]

    assert ids(situacao="a_triar") == [massa["c1"], massa["c2"]]  # o prazo mais próximo primeiro
    assert ids(situacao="a_triar", texto="API B") == [massa["c2"]]
    assert massa["c1"] in ids(prazo="vencido") and massa["c4"] not in ids(prazo="vencido")
    assert set(ids(problema=massa["triagem"])) == {massa["c3"], massa["c4"]}
    lista = listar_incidentes(conn, FiltrosIncidentes(origem="service_desk"), origens_exemplo=EXEMPLO, agora=dia(10))
    assert lista["total"] == 4
    assert next(i for i in lista["incidentes"] if i["id"] == massa["c4"])["problema_titulo"] == "Certificados fictícios"
    assert lista["contagens"]["a_triar"] == 2
    assert lista["contagens"]["prazo_vencido"] == 3  # o c1 e os dois do mqd com o prazo passado
    assert "iqd" in lista["opcoes"]["origens"] and len(ids(status="resolvido", origem="fvp")) == 1


def test_regras_de_triagem_com_o_problema(conn, massa):
    regras = listar_regras_triagem(conn, origens_exemplo=EXEMPLO)
    assert [(r["texto"], r["problema_titulo"], r["ativa"]) for r in regras] == [
        ("schema", "Certificados fictícios", 1)]


# --- riscos ----------------------------------------------------------------------------

def test_riscos_por_item_na_ordem_do_manual_com_o_exemplo_visivel(conn, massa):
    lista = listar_riscos(conn, origens_exemplo=EXEMPLO, itens=ITENS, agora=dia(10))
    assert [(r["item"], r["condicao"]) for r in lista["riscos"]] == [
        ("2.2 II", "problema"), ("2.5", "veredito"), ("2.5", "previa"), ("2.3", "previa"),
        ("fora_do_manual", "manual")]
    assert [g["item"] for g in lista["por_item"]] == ["2.2 II", "2.5", "2.3", "fora_do_manual"]
    assert lista["por_item"][0] == {"item": "2.2 II", "nome": "Item fictício FVP", "riscos": 1, "abertos": 0}
    assert lista["contagens"] == {"abertos": 4, "aceitos": 1}
    aceito = lista["riscos"][0]
    assert (aceito["aceito"], aceito["aceito_por"]) == (True, QUEM["usuario"])
    assert [p["id"] for p in aceito["ligados"]["problemas"]] == [massa["consentimento"]]
    previa = next(r for r in lista["riscos"] if r["item"] == "2.3")
    assert {i["id"] for i in previa["ligados"]["incidentes"]} == {massa["c1"], massa["c2"]}
    veredito = next(r for r in lista["riscos"] if r["condicao"] == "veredito")
    assert {p["id"] for p in veredito["ligados"]["problemas"]} == {massa["vencido"], massa["problema"]}

    assert [r["id"] for r in listar_riscos(conn, FiltrosRiscos(item="2.5", condicao="veredito"),
                                           origens_exemplo=EXEMPLO)["riscos"]] == [massa["risco_veredito"]]
    assert riscos_por_item(conn, origens_exemplo=EXEMPLO, agora=dia(10)) == {"2.5": 2, "2.3": 1, "fora_do_manual": 1}
    sem_exemplo = listar_riscos(conn, origens_exemplo=(), agora=dia(10))
    assert {r["item"] for r in sem_exemplo["riscos"]} == {"2.2 II", "2.5", "2.3", "fora_do_manual"}
    assert all(r["exemplo"] == 0 for r in sem_exemplo["riscos"])


def test_detalhe_do_risco_com_a_linha_do_tempo(conn, massa):
    detalhe = detalhar_risco(conn, massa["risco_problema"], itens=ITENS, agora=dia(10))
    assert set(detalhe) == {"risco", "ligados", "acoes", "linha_do_tempo"}
    assert detalhe["risco"]["descricao"] == "1 aberto há 30 dias ou mais"
    assert [e.get("evento") or e["acao"]["acao"] for e in detalhe["linha_do_tempo"]] == ["aberto", "aceitar_risco"]
    assert detalhar_risco(conn, 999999) is None


# --- API -------------------------------------------------------------------------------

@pytest.fixture
def api(caminho_db, conn, massa):
    coleta_real(conn, "mqd", "fvp", "service_desk", "portal_dados")
    conn.execute("INSERT INTO item_manual (codigo, nome, escopo, atualizado_em) VALUES "
                 "('2.5', 'Item fictício MQD', 'Qualidade de Dados', ?), "
                 "('2.2 II', 'Item fictício FVP', 'Qualidade de Dados', ?)", (para_iso(T0), para_iso(T0)))
    conn.commit()
    return TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO)), massa


def test_api_das_quatro_listas(api):
    cliente, massa = api
    corpo = cliente.get("/api/problemas").json()
    assert set(corpo) == {"problemas", "total", "contagens", "opcoes"}
    ids = {p["id"] for p in corpo["problemas"]}
    assert {massa["vencido"], massa["exemplo_iqd"]} <= ids and massa["exemplo_mqd"] not in ids
    assert [p["id"] for p in cliente.get("/api/problemas", params={"item": "2.5", "origem": "mqd", "ordem": "antigo"})
            .json()["problemas"]] == [massa["vencido"], massa["problema"]]
    todos = cliente.get("/api/problemas", params={"status": "todos", "origem": "fvp"}).json()
    assert massa["resolvido"] in {p["id"] for p in todos["problemas"]}

    incidentes = cliente.get("/api/incidentes", params={"situacao": "a_triar"}).json()
    assert [i["id"] for i in incidentes["incidentes"]] == [massa["c1"], massa["c2"]]
    assert set(incidentes["contagens"]) == {"abertos", "a_triar", "prazo_vencido"}

    riscos = cliente.get("/api/riscos").json()
    assert set(riscos) == {"riscos", "por_item", "contagens", "itens"}
    assert riscos["itens"] == [{"codigo": "2.2 II", "nome": "Item fictício FVP"},
                               {"codigo": "2.5", "nome": "Item fictício MQD"}]
    assert cliente.get(f"/api/riscos/{massa['risco_veredito']}").json()["risco"]["condicao"] == "veredito"
    assert [r["texto"] for r in cliente.get("/api/triagem/regras").json()["regras"]] == ["schema"]
    assert cliente.get(f"/api/problemas/{massa['triagem']}").json()["problema"]["titulo"] == "Certificados fictícios"


@pytest.mark.parametrize(("url", "params", "mensagem"), [
    ("/api/problemas", {"status": "aberto,pendente"}, "Situação inválida: 'pendente'. Use aberto, resolvido, fechado."),
    ("/api/problemas", {"ordem": "gravidade"}, "Ordem inválida: 'gravidade'. Use prazo, recente, incidentes, antigo."),
    ("/api/problemas", {"limite": "muitos"}, "O limite precisa ser um número inteiro, veio 'muitos'."),
    ("/api/problemas", {"limite": "5000"}, "O limite vai de 1 a 2000."),
    ("/api/incidentes", {"situacao": "nova"}, "Situação da triagem inválida: 'nova'. Use a_triar, triado, todos."),
    ("/api/incidentes", {"problema": "abc"}, "O problema precisa ser um número inteiro, veio 'abc'."),
    ("/api/riscos", {"condicao": "nivel"}, "Condição inválida: 'nivel'. Use veredito, previa, plano, problema, manual."),
])
def test_api_das_listas_recusa_filtro_invalido(api, url, params, mensagem):
    cliente, _ = api
    resposta = cliente.get(url, params=params)
    assert (resposta.status_code, resposta.json()["detail"]) == (422, mensagem)


def test_api_do_manual_traz_os_riscos_de_cada_item(api, conn):
    cliente, _ = api
    conn.execute("INSERT INTO veredito_mensal (item, mes, conglomerado, situacao, lido_em) "
                 "VALUES ('2.5', '2026-10', 'Conglomerado fictício', 'NC', ?)", (para_iso(T0),))
    conn.commit()
    itens = {i["codigo"]: i for i in cliente.get("/api/manual").json()["itens"]}
    assert itens["2.5"]["riscos"] >= 1


# --- tela --------------------------------------------------------------------------


def _nomes_globais(texto: str) -> set[str]:
    return set(re.findall(r"^(?:async\s+)?(?:function\s+|const\s+|let\s+|var\s+)([A-Za-z_$][\w$]*)", texto, re.M))


def scripts_da_pagina() -> list[str]:
    """Os scripts que o index.html carrega depois do tema, na ordem (todos dividem o escopo global)."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    return [s for s in re.findall(r'<script src="([\w.-]+\.js)\?v=', html) if s != "tema.js"]


def test_scripts_da_tela_nao_repetem_nomes_e_ligam_as_funcoes():
    """Os scripts da página dividem o escopo global: um nome repetido derruba a página."""
    assert scripts_da_pagina() == ["app.js", "problemas.js", "coletas.js", "dominios.js", "portal.js",
                                   "conformidade.js", "qualidade.js", "incidentes.js", "agenda.js", "executiva.js",
                                   "painel.js"]
    todos = [_nomes_globais((WEB / script).read_text(encoding="utf-8")) for script in scripts_da_pagina()]
    for i, um in enumerate(todos):
        for outro in todos[i + 1:]:
            assert um & outro == set()
    app_js = (WEB / "app.js").read_text(encoding="utf-8")
    problemas_js = (WEB / "problemas.js").read_text(encoding="utf-8")
    coletas_js = (WEB / "coletas.js").read_text(encoding="utf-8")
    nomes = todos
    usadas = {"abrirAba", "carregarAba", "renderizarAba", "abrirDetalhe", "carregarDetalhe", "abrirDetalheRisco",
              "carregarDetalheRisco", "guardarRolagemLista", "ligarEventosProblemas", "dias"}
    assert usadas <= _nomes_globais(problemas_js)
    assert all(re.search(rf"\b{nome}\b", app_js) for nome in usadas)
    usadas_coletas = {"abrirColetas", "abrirItemColeta", "acompanharSyncColetas", "renderizarColetas",
                      "renderizarItemColeta"}
    assert usadas_coletas <= _nomes_globais(coletas_js)
    assert all(re.search(rf"\b{nome}\b", app_js) for nome in usadas_coletas)
    # coletas.js reaproveita funções dos outros dois (o formulário de ação e o botão de forçar).
    assert {"lerUsuario", "gravarUsuario", "campoForm", "mostrarErroForm"} <= nomes[1]
    assert {"botaoForcarFonte", "botaoSyncFonte"} <= nomes[0]
    # #55: a tela Domínios é aberta e ligada pelo app.js e usa os indicadores da tela Coletas
    assert {"abrirDominios", "ligarGavetaDominio"} <= nomes[3]
    assert all(re.search(rf"\b{nome}\b", app_js) for nome in ("abrirDominios", "ligarGavetaDominio"))
    assert "indicadoresColeta" in nomes[2]
    # #56: o menu e os filtros globais; app.js redireciona as rotas antigas e mostra os filtros de cada tela
    assert {"ligarPortal", "rotaRedirecionada", "mostrarFiltrosGlobais", "comFiltrosGlobais"} <= nomes[4]
    assert all(re.search(rf"\b{nome}\b", app_js) for nome in ("ligarPortal", "rotaRedirecionada", "mostrarFiltrosGlobais"))
    assert "comFiltrosGlobais" in problemas_js and "CAMINHO_ABA" in nomes[0]
    # #57: a tela Conformidade é aberta pelo app.js e desenha o card Monitoramento BACEN (e-manual) do app.js
    assert "abrirConformidade" in todos[5] and re.search(r"\babrirConformidade\b", app_js)
    assert "abrirQualidade" in todos[6] and re.search(r"\babrirQualidade\b", app_js)
    assert "abrirVisaoIncidentes" in todos[7] and re.search(r"\babrirVisaoIncidentes\b", app_js)
    assert "abrirAgenda" in todos[8] and re.search(r"\babrirAgenda\b", app_js)
    assert "abrirExecutiva" in todos[9] and re.search(r"\babrirExecutiva\b", app_js)   # #62
    assert "abrirPainelDominio" in todos[10] and re.search(r"\babrirPainelDominio\b", app_js)   # #63


def test_ids_usados_pelos_scripts_existem_no_html():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    ids_html = set(re.findall(r'\bid="([\w-]+)"', html))
    for script in scripts_da_pagina():
        usados = set(re.findall(r'\$\("([\w-]+)"\)', (WEB / script).read_text(encoding="utf-8")))
        assert usados and usados <= ids_html, (script, usados - ids_html)


@pytest.mark.skipif(shutil.which("node") is None, reason="node não instalado")
def test_scripts_da_tela_sao_javascript_valido(tmp_path):
    juntos = tmp_path / "juntos.js"
    scripts = [WEB / script for script in scripts_da_pagina()]
    juntos.write_text("\n".join(s.read_text(encoding="utf-8") for s in scripts), encoding="utf-8")
    for arquivo in (*scripts, juntos):
        resultado = subprocess.run(["node", "--check", str(arquivo)], capture_output=True, text=True)
        assert resultado.returncode == 0, resultado.stderr


def test_pagina_traz_as_telas_de_problemas(caminho_db):
    app = criar_app(banco=caminho_db, config=CONFIG_REPO)
    cliente = TestClient(app)
    versao = app.state.versao["id"]
    pagina = cliente.get("/").text
    assert f'problemas.js?v={versao}"' in pagina
    assert (pagina.index(f"app.js?v={versao}") < pagina.index(f"problemas.js?v={versao}")
            < pagina.index(f"coletas.js?v={versao}") < pagina.index(f"dominios.js?v={versao}")
            < pagina.index(f"portal.js?v={versao}") < pagina.index(f"conformidade.js?v={versao}")
            < pagina.index(f"qualidade.js?v={versao}") < pagina.index(f"incidentes.js?v={versao}") < pagina.index(f"agenda.js?v={versao}"))
    # #56: o menu do portal, na ordem da issue, com os itens das telas que existem
    menu = [('#/', "executiva", "Visão executiva"), ("#/conformidade", "conformidade", "Conformidade"),
            ("#/qualidade", "qualidade", "Qualidade do dado"), ("#/incidentes", "incidentes", "Incidentes"),
            ("#/riscos", "riscos", "Riscos e planos"), ("#/agenda", "agenda", "Agenda regulatória"),
            ("#/dominio", "painel", "Painel do domínio"),
            ("#/dominios", "dominios", "Cobertura"),
            ("#/fontes", "fontes", "Fontes")]
    posicoes = [pagina.index(f'href="{href}" data-menu="{chave}"') for href, chave, _ in menu]
    assert posicoes == sorted(posicoes) and pagina.count("data-menu=") == len(menu)
    assert all(nome in pagina for _, _, nome in menu) and "Riscos e problemas" not in pagina
    assert 'id="menu-alternar"' in pagina and 'aria-controls="menu-navegacao"' in pagina
    assert all(f'id="fg-{f}"' in pagina and f'id="fg-{f}-campo"' in pagina for f in ("periodo", "dominio", "bu", "squad"))
    assert all(f'id="{tela}"' in pagina for tela in ("tela-executiva", "tela-operacional", "tela-problemas",
                                                      "tela-detalhe", "tela-risco", "tela-coletas", "tela-item-coleta"))
    # As abas do item Incidentes, cada uma com o número e o painel; Riscos fica no menu, com o número dele.
    abas = (("problemas", "problemas"), ("lista", "incidentes"), ("triar", "triar"))
    assert all(f'href="#/incidentes/{caminho}" data-aba="{aba}"' in pagina and f'id="n-{aba}"' in pagina
               and f'id="aba-{aba}"' in pagina for caminho, aba in abas)
    assert 'id="n-riscos"' in pagina and 'id="aba-riscos"' in pagina and 'data-aba="riscos"' not in pagina
    assert "nivel" not in pagina
    # #59: a aba Visão é a padrão do item Incidentes, numa tela própria com as mesmas abas
    assert pagina.count('<a class="aba" href="#/incidentes">Visão</a>') == 1
    assert 'id="tela-incidentes"' in pagina and 'id="iv-conteudo"' in pagina
    # As abas de Fontes: a visão operacional e Coletas.
    assert pagina.count('<a class="aba" href="#/fontes/coletas">Coletas</a>') == 1
    assert pagina.count('<a class="aba ativa" href="#/fontes/coletas" aria-current="page">Coletas</a>') == 1
    script = cliente.get("/problemas.js", params={"v": versao})
    assert (script.status_code, script.headers["cache-control"]) == (200, "no-cache")
