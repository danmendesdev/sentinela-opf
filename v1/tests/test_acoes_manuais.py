"""#32: ações manuais com histórico (triar, tirar do problema, juntar, renomear, definir item, fechar, destravar,
abrir, aceitar, revogar e fechar risco, ligar e desligar regra). Núcleo (SQLite temporário) e API (TestClient), com
massa fictícia."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from sentinela.app import criar_app
from sentinela.banco import conectar
from sentinela.nucleo import (
    Deteccao,
    ErroAcao,
    SinalRisco,
    acoes,
    contar_abertos,
    registrar_deteccoes,
    registrar_sinais,
)
from tests.conftest import CONFIG_REPO

T0 = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)
QUEM = {"usuario": "analista.ficticio", "motivo": "Motivo fictício de teste"}
SO_USUARIO = {"usuario": "analista.ficticio"}


def dia(n: float) -> datetime:
    return T0 + timedelta(days=n)


def d(i: int, origem: str = "mqd", **extra) -> Deteccao:
    return Deteccao(origem=origem, rota=f"/open-banking/api{i}/v2/recurso", tipo="falha", descricao=f"falha {i}",
                    titulo=f"Falha fictícia {i}", **extra)


def chamado(conn, n: int, titulo: str, momento: datetime = T0, origem: str = "service_desk",
            exemplo: bool = False) -> int:
    registrar_deteccoes(conn, f"{origem}:chamado/{n}", [Deteccao(
        origem=origem, rota="Categoria Fictícia", tipo="chamado", nome=titulo, triar=True, referencia=f"chamado:{n}",
        ocorrido_em=f"2026-10-{n:02d}")], agora=momento, exemplo=exemplo)
    return conn.execute("SELECT id FROM incidente WHERE escopo = ? AND exemplo = ?",
                        (f"{origem}:chamado/{n}", int(exemplo))).fetchone()[0]


def em_problema(conn, deteccao: Deteccao, momento: datetime = T0, escopo: str | None = None) -> int:
    registrar_deteccoes(conn, escopo or f"{deteccao.origem}:{deteccao.rota}", [deteccao], agora=momento)
    return conn.execute("SELECT id FROM problema WHERE chave = ?", (deteccao.chave,)).fetchone()[0]


def problema(conn, problema_id: int):
    return conn.execute("SELECT * FROM problema WHERE id = ?", (problema_id,)).fetchone()


def total_acoes(conn) -> int:
    return conn.execute("SELECT count(*) FROM acao_manual").fetchone()[0]


def ultima_acao(conn):
    acao = conn.execute("SELECT * FROM acao_manual ORDER BY id DESC LIMIT 1").fetchone()
    return dict(acao, dados=json.loads(acao["dados"]) if acao["dados"] else None)


def recusa(conn, funcao, *args, mensagem: str, tipo: str, **kwargs) -> None:
    antes = total_acoes(conn)
    with pytest.raises(ErroAcao, match=mensagem) as erro:
        funcao(conn, *args, **kwargs)
    assert erro.value.tipo == tipo
    assert total_acoes(conn) == antes


# --- triagem ---------------------------------------------------------------------------

def test_triar_num_problema_novo_grava_quem_e_o_que_mudou(conn):
    a, b = chamado(conn, 1, "Erro fictício A"), chamado(conn, 3, "Erro fictício B")
    retorno = acoes.triar(conn, [a, b], novo={"titulo": "  Erros   fictícios  ", "item": "2.3"}, **SO_USUARIO,
                          agora=dia(1))
    novo = problema(conn, retorno["problema_id"])
    assert (novo["titulo"], novo["item"], novo["criado_por"], novo["titulo_manual"], novo["item_manual"]) == (
        "Erros fictícios", "2.3", "triagem", 1, 1)
    assert (novo["chave"], novo["origem"], novo["aberto_em"]) == (None, "service_desk", "2026-10-01T03:00:00Z")
    assert contar_abertos(conn, "service_desk", False) == (1, 0)
    acao = ultima_acao(conn)
    assert (acao["acao"], acao["alvo_tipo"], acao["alvo_id"], acao["motivo"]) == (
        "triar", "problema", novo["id"], "")
    assert acao["dados"]["incidentes"] == [a, b] and acao["dados"]["novo"] is True


def test_triar_num_problema_existente_tira_do_anterior_e_recalcula(conn):
    a, b = chamado(conn, 1, "Erro fictício A"), chamado(conn, 2, "Erro fictício B")
    primeiro = acoes.triar(conn, [a, b], novo={"titulo": "Primeiro"}, **SO_USUARIO, agora=dia(1))["problema_id"]
    segundo = acoes.triar(conn, [chamado(conn, 3, "Erro fictício C")], novo={"titulo": "Segundo"}, **SO_USUARIO,
                          agora=dia(1))["problema_id"]
    acoes.triar(conn, [a, b], problema_id=segundo, **SO_USUARIO, agora=dia(2))
    assert problema(conn, primeiro)["status"] == "resolvido"
    assert conn.execute("SELECT count(*) FROM incidente WHERE problema_id = ?", (segundo,)).fetchone()[0] == 3
    assert problema(conn, segundo)["aberto_em"] == "2026-10-01T03:00:00Z"
    assert ultima_acao(conn)["dados"]["de"] == {str(a): primeiro, str(b): primeiro}


def test_triar_recusa_o_que_nao_pode_sem_gravar_nada(conn):
    a = chamado(conn, 1, "Erro fictício A")
    resolvido = chamado(conn, 2, "Erro fictício resolvido")
    registrar_deteccoes(conn, "service_desk:chamado/2", [], agora=dia(1))
    outra_fonte = chamado(conn, 3, "Erro fictício do MQD", origem="mqd")
    de_exemplo = chamado(conn, 4, "Erro fictício de exemplo", exemplo=True)
    do_mqd = em_problema(conn, d(1))
    casos = [
        (([],), {"novo": {"titulo": "Nome"}}, "Escolha ao menos um incidente.", "invalido"),
        (([a],), {}, "Informe o problema de destino ou o nome do problema novo.", "invalido"),
        (([a],), {"novo": {"titulo": "Nome"}, "problema_id": do_mqd}, "Informe o problema de destino", "invalido"),
        (([9999],), {"novo": {"titulo": "Nome"}}, "O incidente #9999 não existe.", "nao_encontrado"),
        (([resolvido],), {"novo": {"titulo": "Nome"}}, "já foi resolvido", "conflito"),
        (([a, outra_fonte],), {"novo": {"titulo": "Nome"}}, "Só incidentes da mesma fonte", "invalido"),
        (([a, de_exemplo],), {"novo": {"titulo": "Nome"}}, "Dado de exemplo e dado real não se juntam.", "invalido"),
        (([a],), {"problema_id": do_mqd}, "a triagem é sempre na mesma fonte", "invalido"),
        (([a],), {"problema_id": 9999}, "O problema #9999 não existe.", "nao_encontrado"),
        (([a],), {"novo": {"titulo": "ab"}}, "de 3 a 200 caracteres", "invalido"),
        (([a],), {"novo": {"titulo": "x" * 201}}, "de 3 a 200 caracteres", "invalido"),
        (([a],), {"novo": {"titulo": "Nome"}, "regra": {"texto": "ab"}}, "O texto da regra", "invalido"),
    ]
    for args, extra, mensagem, tipo in casos:
        recusa(conn, acoes.triar, *args, **extra, **SO_USUARIO, mensagem=mensagem, tipo=tipo)
    recusa(conn, acoes.triar, [a], novo={"titulo": "Nome"}, usuario=" ", mensagem="Informe quem", tipo="invalido")
    assert conn.execute("SELECT count(*) FROM problema WHERE criado_por = 'triagem'").fetchone()[0] == 0


def test_triar_em_problema_juntado_e_recusado(conn):
    origem, destino = em_problema(conn, d(1, origem="service_desk")), em_problema(conn, d(2, origem="service_desk"))
    acoes.juntar(conn, origem, destino, **QUEM, agora=dia(1))
    recusa(conn, acoes.triar, [chamado(conn, 1, "Erro fictício")], problema_id=origem, **SO_USUARIO,
           mensagem=f"foi juntado no #{destino}", tipo="conflito")


def test_tirar_do_problema_volta_para_a_fila_e_resolve_o_problema_vazio(conn):
    a = chamado(conn, 1, "Erro fictício A")
    destino = acoes.triar(conn, [a], novo={"titulo": "Erros fictícios"}, **SO_USUARIO, agora=dia(1))["problema_id"]
    acoes.tirar_do_problema(conn, a, **SO_USUARIO, agora=dia(2))
    linha = conn.execute("SELECT * FROM incidente WHERE id = ?", (a,)).fetchone()
    assert (linha["problema_id"], linha["triado_por"]) == (None, "manual")
    assert problema(conn, destino)["status"] == "resolvido"
    assert ultima_acao(conn)["acao"] == "tirar_do_problema"
    recusa(conn, acoes.tirar_do_problema, a, **SO_USUARIO, mensagem="já está a triar", tipo="conflito")
    recusa(conn, acoes.tirar_do_problema, 9999, **SO_USUARIO, mensagem="não existe", tipo="nao_encontrado")


def test_regra_ligada_de_novo_roda_na_fila(conn):
    a = chamado(conn, 1, "Timeout fictício A")
    retorno = acoes.triar(conn, [a], novo={"titulo": "Timeouts"}, regra={"texto": "timeout"}, **SO_USUARIO,
                          agora=dia(1))
    acoes.desligar_regra(conn, retorno["regra_id"], **SO_USUARIO, agora=dia(2))
    b = chamado(conn, 2, "Timeout fictício B", dia(3))
    recusa(conn, acoes.desligar_regra, retorno["regra_id"], **SO_USUARIO, mensagem="já está desligada", tipo="conflito")
    acoes.ligar_regra(conn, retorno["regra_id"], **SO_USUARIO, agora=dia(4))
    assert conn.execute("SELECT triado_por FROM incidente WHERE id = ?", (b,)).fetchone()[0] == "regra"
    assert ultima_acao(conn)["dados"] == {"pela_regra": 1}
    recusa(conn, acoes.ligar_regra, 9999, **SO_USUARIO, mensagem="não existe", tipo="nao_encontrado")


# --- problemas ------------------------------------------------------------------------------

def test_juntar_move_tudo_e_a_chave_da_origem_passa_a_entrar_no_destino(conn):
    origem, destino = em_problema(conn, d(1)), em_problema(conn, d(2))
    acoes.juntar(conn, origem, destino, **QUEM, agora=dia(1))
    assert (problema(conn, origem)["status"], problema(conn, origem)["agrupado_em"]) == ("fechado", destino)
    assert conn.execute("SELECT count(*) FROM incidente WHERE problema_id = ?", (destino,)).fetchone()[0] == 2
    registrar_deteccoes(conn, "mqd:outro", [d(1)], agora=dia(2))
    assert conn.execute("SELECT count(*) FROM incidente WHERE problema_id = ?", (destino,)).fetchone()[0] == 3
    assert contar_abertos(conn, "mqd", False) == (1, 0)
    assert [a["acao"] for a in acoes.listar_acoes(conn, "problema", destino)] == ["juntar"]


def test_juntar_recusa_destino_invalido(conn):
    a, b = em_problema(conn, d(1)), em_problema(conn, d(2))
    de_outra_fonte = em_problema(conn, d(3, origem="fvp"))
    for destino, mensagem, tipo in (
        (None, "Informe o problema de destino.", "invalido"),
        (a, "não pode ser juntado nele mesmo", "invalido"),
        (9999, "O problema de destino #9999 não existe.", "invalido"),
        (de_outra_fonte, "Só problemas da mesma fonte se juntam", "invalido"),
    ):
        recusa(conn, acoes.juntar, a, destino, **QUEM, mensagem=mensagem, tipo=tipo)
    recusa(conn, acoes.juntar, a, b, **SO_USUARIO, mensagem="O motivo é obrigatório.", tipo="invalido")
    recusa(conn, acoes.juntar, 9999, b, **QUEM, mensagem="O problema #9999 não existe.", tipo="nao_encontrado")


def test_renomear_e_definir_item(conn):
    alvo = em_problema(conn, d(1, item="2.5"))
    acoes.renomear(conn, alvo, "Nome fictício da causa", **SO_USUARIO, agora=dia(1))
    acoes.definir_item(conn, alvo, "fora_do_manual", **SO_USUARIO, agora=dia(1))
    linha = problema(conn, alvo)
    assert (linha["titulo"], linha["titulo_manual"], linha["item"], linha["item_manual"]) == (
        "Nome fictício da causa", 1, None, 1)
    assert ultima_acao(conn)["dados"] == {"antes": "2.5", "depois": None}
    recusa(conn, acoes.renomear, alvo, "ab", **SO_USUARIO, mensagem="de 3 a 200", tipo="invalido")


def test_fechar_e_destravar(conn):
    alvo = em_problema(conn, d(1, item="2.5"))
    recusa(conn, acoes.destravar, alvo, **QUEM, mensagem="não tem nome nem item dados à mão", tipo="conflito")
    acoes.definir_item(conn, alvo, "2.4", **SO_USUARIO, agora=dia(1))
    acoes.destravar(conn, alvo, **QUEM, agora=dia(2))
    linha = problema(conn, alvo)
    assert (linha["item"], linha["item_manual"], linha["titulo_manual"]) == ("2.5", 0, 0)  # o item volta na hora

    acoes.fechar(conn, alvo, **QUEM, agora=dia(3))
    assert problema(conn, alvo)["status"] == "fechado"
    assert contar_abertos(conn, "mqd", False) == (0, 0)
    recusa(conn, acoes.fechar, alvo, **QUEM, mensagem="já está fechado", tipo="conflito")
    recusa(conn, acoes.fechar, alvo, **SO_USUARIO, mensagem="O motivo é obrigatório.", tipo="invalido")

    da_triagem = acoes.triar(conn, [chamado(conn, 1, "Erro fictício")], novo={"titulo": "Da triagem"}, **SO_USUARIO,
                             agora=dia(1))["problema_id"]
    recusa(conn, acoes.destravar, da_triagem, **QUEM, mensagem="nasceu da triagem", tipo="conflito")


# --- riscos ----------------------------------------------------------------------------------

def risco(conn, item: str, condicao: str):
    return conn.execute("SELECT * FROM risco WHERE item = ? AND condicao = ?", (item, condicao)).fetchone()


def test_abrir_risco_liga_o_problema_e_so_o_manual_fecha(conn):
    alvo = em_problema(conn, d(1, item="2.5"))
    sem_item = em_problema(conn, d(2))
    acoes.abrir_risco(conn, alvo, **QUEM, agora=dia(1))
    acoes.abrir_risco(conn, sem_item, **QUEM, agora=dia(1))
    manual = risco(conn, "2.5", "manual")
    assert (manual["titulo"], manual["descricao"], manual["status"]) == ("Aberto à mão", QUEM["motivo"], "aberto")
    assert [tuple(linha) for linha in conn.execute("SELECT alvo_tipo, alvo_id, por FROM risco_ligacao "
                                                   "WHERE risco_id = ?", (manual["id"],))] == [("problema", alvo, "manual")]
    assert risco(conn, "fora_do_manual", "manual") is not None

    acoes.fechar_risco(conn, manual["id"], **QUEM, agora=dia(2))
    assert risco(conn, "2.5", "manual")["status"] == "fechado"
    recusa(conn, acoes.fechar_risco, manual["id"], **QUEM, mensagem="já está fechado", tipo="conflito")
    acoes.abrir_risco(conn, alvo, **QUEM, agora=dia(3))
    assert (risco(conn, "2.5", "manual")["status"], risco(conn, "2.5", "manual")["reaberturas"]) == ("aberto", 1)

    registrar_sinais(conn, "portal_dados", [SinalRisco(item="2.5", condicao="veredito", titulo="Fictício")],
                     agora=dia(3))
    recusa(conn, acoes.fechar_risco, risco(conn, "2.5", "veredito")["id"], **QUEM,
           mensagem="Só o risco aberto à mão pode ser fechado; aceite o risco até uma data", tipo="conflito")
    recusa(conn, acoes.abrir_risco, alvo, **SO_USUARIO, mensagem="O motivo é obrigatório.", tipo="invalido")


def test_aceitar_e_revogar(conn):
    registrar_sinais(conn, "portal_dados", [SinalRisco(item="2.5", condicao="veredito", titulo="Fictício")],
                     agora=dia(0))
    alvo = risco(conn, "2.5", "veredito")["id"]
    for ate, mensagem in (("", "como aaaa-mm-dd"), ("01/12/2026", "como aaaa-mm-dd"), ("2026-11-01", "de amanhã"),
                          ("2027-11-02", "até 365 dias")):
        recusa(conn, acoes.aceitar_risco, alvo, ate, **QUEM, agora=dia(0), mensagem=mensagem, tipo="invalido")
    recusa(conn, acoes.revogar_aceite, alvo, **QUEM, mensagem="não está aceito", tipo="conflito")
    acoes.aceitar_risco(conn, alvo, "2026-11-02", **QUEM, agora=dia(0))
    linha = risco(conn, "2.5", "veredito")
    assert (linha["aceito_por"], linha["aceito_motivo"]) == (QUEM["usuario"], QUEM["motivo"])
    acoes.revogar_aceite(conn, alvo, **QUEM, agora=dia(0))
    assert risco(conn, "2.5", "veredito")["aceito_ate"] is None
    assert [a["acao"] for a in acoes.listar_acoes(conn, "risco", alvo)] == ["aceitar_risco", "revogar_aceite"]

    registrar_sinais(conn, "portal_dados", [], agora=dia(1))
    recusa(conn, acoes.aceitar_risco, alvo, "2026-11-20", **QUEM, agora=dia(1), mensagem="só um risco aberto",
           tipo="conflito")
    recusa(conn, acoes.aceitar_risco, 9999, "2026-11-20", **QUEM, mensagem="não existe", tipo="nao_encontrado")


# --- API --------------------------------------------------------------------------------------

@pytest.fixture
def api(caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    conn = conectar(caminho_db)
    ids = {"p1": em_problema(conn, d(1, item="2.5")), "p2": em_problema(conn, d(2)),
           "c1": chamado(conn, 1, "Timeout fictício A"), "c2": chamado(conn, 2, "Timeout fictício B")}
    conn.execute("INSERT INTO coleta (fonte_id, iniciada_em, status) VALUES ('service_desk', ?, 'sucesso')",
                 ("2026-11-01T00:00:00Z",))  # com coleta real, a tela mostra o dado real da fonte
    conn.execute("INSERT INTO item_manual (codigo, nome, escopo, atualizado_em) VALUES "
                 "('2.5', 'Item fictício', 'Qualidade de Dados', '2026-11-01T00:00:00Z')")
    conn.commit()
    conn.close()
    return cliente, ids


def test_api_das_acoes_de_problema_e_de_risco(api):
    cliente, ids = api
    p1 = ids["p1"]
    for rota, extra, campo, valor in (
        ("renomear", {"titulo": "Nome fictício"}, "titulo", "Nome fictício"),
        ("definir-item", {"item": ""}, "item", None),
        ("definir-item", {"item": "2.5"}, "item", "2.5"),
        ("destravar", {}, "item_manual", 0),
        ("fechar", {}, "status", "fechado"),
    ):
        resposta = cliente.post(f"/api/problemas/{p1}/{rota}", json={**QUEM, **extra})
        assert resposta.status_code == 200, resposta.text
        assert resposta.json()["problema"][campo] == valor
        assert resposta.json()["acao"]["usuario"] == QUEM["usuario"]

    juntado = cliente.post(f"/api/problemas/{p1}/juntar", json={**QUEM, "destino_id": ids["p2"]}).json()
    assert (juntado["problema"]["agrupado_em"], juntado["destino"]["total_incidentes"]) == (ids["p2"], 2)

    aberto = cliente.post(f"/api/problemas/{ids['p2']}/abrir-risco", json={**QUEM, "item": "2.5"}).json()
    risco_id = aberto["risco"]["id"]
    assert (aberto["risco"]["condicao"], aberto["risco"]["item"]) == ("manual", "2.5")
    aceito = cliente.post(f"/api/riscos/{risco_id}/aceitar", json={**QUEM, "ate": "2099-01-01"})
    assert (aceito.status_code, aceito.json()["detail"]) == (422, "O aceite vai de amanhã até 365 dias.")
    amanha = (datetime.now(UTC) + timedelta(days=5)).date().isoformat()
    assert cliente.post(f"/api/riscos/{risco_id}/aceitar", json={**QUEM, "ate": amanha}).json()["risco"]["aceito_ate"]
    assert cliente.post(f"/api/riscos/{risco_id}/revogar-aceite", json=QUEM).json()["risco"]["aceito_ate"] is None
    assert cliente.post(f"/api/riscos/{risco_id}/fechar", json=QUEM).json()["risco"]["status"] == "fechado"
    assert [a["acao"] for a in cliente.get(f"/api/riscos/{risco_id}").json()["acoes"]] == [
        "abrir_risco", "aceitar_risco", "revogar_aceite", "fechar_risco"]


def test_api_da_triagem_com_regra_e_previa(api):
    cliente, ids = api
    previa = cliente.post("/api/triagem/regras/previa", json={"origem": "service_desk", "texto": "timeout"}).json()
    assert previa == {"total": 2, "amostras": ["Timeout fictício A", "Timeout fictício B"]}

    resposta = cliente.post("/api/incidentes/triar", json={
        **SO_USUARIO, "incidentes": [ids["c1"]], "novo": {"titulo": "Timeouts fictícios", "item": "2.5"},
        "regra": {"texto": "timeout"}})
    assert resposta.status_code == 200, resposta.text
    corpo = resposta.json()
    assert (corpo["pela_regra"], corpo["problema"]["incidentes_abertos"], corpo["acao"]["acao"]) == (1, 2, "triar")
    regras = cliente.get("/api/triagem/regras").json()["regras"]
    assert [(r["texto"], r["pegos"], r["problema_titulo"]) for r in regras] == [
        ("timeout", 1, "Timeouts fictícios")]

    desligada = cliente.post(f"/api/triagem/regras/{corpo['regra_id']}/desligar", json=SO_USUARIO).json()
    assert desligada["regra"]["ativa"] == 0
    tirado = cliente.post(f"/api/incidentes/{ids['c2']}/tirar-do-problema", json=SO_USUARIO).json()
    assert tirado["problema"]["incidentes_abertos"] == 1


def test_api_recusa_com_mensagens_claras(api, caminho_db):
    cliente, ids = api
    p1 = ids["p1"]
    casos = [
        ("post", "/api/problemas/9999/fechar", QUEM, 404, "O problema #9999 não existe."),
        ("get", "/api/problemas/9999", None, 404, "O problema #9999 não existe."),
        ("get", "/api/riscos/9999", None, 404, "O risco #9999 não existe."),
        ("post", f"/api/problemas/{p1}/fechar", SO_USUARIO, 422, "O motivo é obrigatório."),
        ("post", f"/api/problemas/{p1}/destravar", QUEM, 409,
         f"O problema #{p1} não tem nome nem item dados à mão: a coleta já cuida dele."),
        ("post", f"/api/problemas/{p1}/definir-item", {**QUEM, "item": "9.9"}, 422,
         "O item '9.9' não está no Manual de Monitoramento."),
        ("post", f"/api/problemas/{p1}/juntar", {**QUEM, "destino_id": p1}, 422,
         "Um problema não pode ser juntado nele mesmo."),
        ("post", "/api/incidentes/triar", {**SO_USUARIO, "incidentes": [ids["c1"]], "novo": {"titulo": "x",
                                                                                              "item": "9.9"}},
         422, "O item '9.9' não está no Manual de Monitoramento."),
        ("post", "/api/triagem/regras/previa", {"origem": "service_desk", "texto": "ab"}, 422,
         "O texto da regra precisa ter ao menos 3 caracteres."),
        ("post", "/api/triagem/regras/previa", {"texto": "timeout"}, 422, "Informe a fonte da regra."),
    ]
    for metodo, url, corpo, codigo, detalhe in casos:
        resposta = getattr(cliente, metodo)(url, **({"json": corpo} if corpo is not None else {}))
        assert (resposta.status_code, resposta.json()["detail"]) == (codigo, detalhe), url

    # Campo desconhecido e corpo que não é JSON (um formulário de outro site, por exemplo) são recusados.
    assert cliente.post(f"/api/problemas/{p1}/fechar", json={**QUEM, "forcar": True}).status_code == 422
    texto = cliente.post(f"/api/problemas/{p1}/fechar", content=json.dumps(QUEM),
                         headers={"Content-Type": "text/plain"})
    assert texto.status_code == 422
    conn = conectar(caminho_db)
    try:
        assert total_acoes(conn) == 0
    finally:
        conn.close()
