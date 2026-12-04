"""O degrau da consequência de cada item do Manual de Monitoramento (#43), pela tabela de ações do cronograma dos
planos de adequação no painel "Indicadores de Monitoramento Regulatório e Governança Operacional - Participantes" do
QuickSight. Massa fictícia: instituição, chamados, pessoas, títulos, descrições e datas inventados."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from sentinela import banco
from sentinela.app import criar_app
from sentinela.banco import criar_banco, migrar
from sentinela.manual.planos_adequacao import (
    ColetorPlanosAdequacao,
    codigo_do_item,
    em_andamento,
    ler_cronograma,
    normalizar,
    reiterado,
    situacao_da_entrega,
)
from sentinela.quicksight.leitura import ErroPainel
from tests.conftest import CONFIG_REPO
from tests.test_iqd import visual
from tests.test_mqd_fvp import abertos, metrica, rodar
from tests.test_pcm import painel

PAINEL = "Indicadores de Monitoramento Regulatório e Governança Operacional - Participantes"
PAINEL_ID = "00000000-0000-4000-8000-0000000000ee"
ABA = "Acompanhamento de Cronograma"
INSTITUICAO = "INSTITUIÇÃO FICTÍCIA S.A."
OUTRA = "OUTRA INSTITUIÇÃO FICTÍCIA"
INSTITUICOES = frozenset({INSTITUICAO.casefold()})
# Os campos de pessoa e texto livre do painel: nunca podem ir ao banco.
PESSOA, TITULO, DESCRICAO, EQUIPE = ("Pessoa Fictícia da Silva", "Título fictício da ação",
                                     "Descrição fictícia da ação", "Equipe Fictícia de Atendimento")
APRESENTACAO, ATRASADO = "Apresentação do Plano de Adequação", "Plano de Adequação Atrasado"
CATEGORIA_SD = "Monitoração e Gestão de Consequência"
ITEM_23 = "2.3. Metas de prazo máximo para atendimento de tickets"
ITEM_22II = "2.2. II. Versões implementadas de APIs e artefatos associados"
ITEM_262II = "2.6.2. II. Taxa de Conversão da Inic. de Transação de Pagamentos"
ITEM_261 = "2.6.1 Jornada do Cliente"
PLANILHA = "Planilha Autorreportada"
CABECALHO = ("Sla Estimado,Nr. Ticket,Status,Data De Solicitação,Prazo De Sla,Data De Encerramento,Item Monitorado,"
             "Status Da Entrega,Status Da Prioridade,Data Inicio,Data Final,Instituição,Ocorrencia Reiterada,"
             "Status Do Plano De Adequação,Pa Base  (Ticket Vinculados),Especialista Monitoramento,Titulo Da Ação,"
             "Descrição Da Ação,Status Da Ação,Equipe De Atendimento,Categoria De 3º Nivel,Item Deletado")
DELETADOS = ("Sla Estimado,Nr. Ticket,Status,Data De Solicitação,Item Monitorado,Instituição,Status Da Ação,"
             "Data Final,Data De Atualização,Item Deletado")
KPI = "Entregas Atrasadas (Custom)\n7\n"


def _dt(dia: str) -> str:
    return f"{dia} 00:00:00" if dia else ""


def acao(chamado: str, item: str, situacao_acao: str, prazo: str, *, situacao: str = "AGUARDANDO IMPLEMENTAÇÃO N2",
         solicitado: str = "2026-03-16", encerrado: str = "", categoria: str = APRESENTACAO, reiterada: str = "",
         instituicao: str = INSTITUICAO, deletado: str = "", base: str = "") -> str:
    entrega = ("Concluída" if situacao_acao.startswith("Conclu")
               else "Atrasada" if situacao_acao.startswith("Atrasad") else "No Prazo")
    return ",".join(["ENCERRADO - Dentro do SLA" if encerrado else "DENTRO do SLA", chamado, situacao,
                     _dt(solicitado), _dt("2026-11-25"), _dt(encerrado), item, entrega, entrega, "", _dt(prazo),
                     instituicao, reiterada, "Aprovado", base, PESSOA, TITULO, DESCRICAO, situacao_acao, EQUIPE,
                     categoria, _dt(deletado)])


def tabela(encerrar_900001: bool = False) -> str:
    """Quatro planos do Dream Bank fictício e as linhas que ficam de fora (deletada, outra instituição, sem chamado).

    - 900001: em andamento, 2.3 com duas atrasadas (uma o painel ainda diz pendente) e a Planilha Autorreportada;
    - 900002: plano atrasado com ocorrência reiterada, entregas em dia;
    - 900003: encerrado, com atrasadas com declaração;
    - 900004: em andamento, 2.2 II com uma atrasada com declaração.
    """
    fim = {"encerrado": "2026-11-10", "situacao": "ATENDIMENTO ENCERRADO"} if encerrar_900001 else {}
    linhas = [
        acao("900001", ITEM_23, "Concluído", "2026-04-30", base="900100", **fim),
        acao("900001", ITEM_23, "Atrasado", "2026-08-31", base="900100", **fim),
        acao("900001", ITEM_23, "Pendente", "2026-10-31", base="900100", **fim),
        acao("900001", ITEM_23, "No Prazo", "2026-12-31", base="900100", **fim),
        acao("900001", PLANILHA, "Concluído", "2026-04-30", base="900100", **fim),
        acao("900001", PLANILHA, "Atrasado", "2026-08-31", base="900100", **fim),
        acao("900002", ITEM_262II, "Concluído", "2026-07-31", situacao="ENCAMINHADO N2 ATENDIMENTO",
             solicitado="2026-06-17", categoria=ATRASADO, reiterada="Primeira"),
        acao("900002", ITEM_262II, "No Prazo", "2026-12-15", situacao="ENCAMINHADO N2 ATENDIMENTO",
             solicitado="2026-06-17", categoria=ATRASADO, reiterada="Primeira"),
        acao("900003", ITEM_261, "Atrasado com Declaração", "2026-08-12", situacao="ATENDIMENTO ENCERRADO",
             solicitado="2026-08-17", encerrado="2026-10-05"),
        acao("900003", ITEM_261, "Atrasado com Declaração", "2026-08-12", situacao="ATENDIMENTO ENCERRADO",
             solicitado="2026-08-17", encerrado="2026-10-05"),
        acao("900004", ITEM_22II, "Atrasado com Declaração", "2026-09-30", solicitado="2026-01-30"),
        acao("900004", ITEM_22II, "No Prazo", "2026-12-31", solicitado="2026-01-30"),
        acao("900004", ITEM_22II, "Concluído", "2026-02-28", solicitado="2026-01-30", deletado="2026-03-16"),
        acao("900009", ITEM_23, "Atrasado", "2026-08-31", instituicao=OUTRA),
        acao("", ITEM_23, "Atrasado", "2026-08-31"),
    ]
    return "\n".join([CABECALHO, *linhas]) + "\n"


def tabela_de_deletados() -> str:
    return "\n".join([DELETADOS, f"DENTRO do SLA,900005,AGUARDANDO IMPLEMENTAÇÃO N2,{_dt('2026-03-16')},"
                                 f"{ITEM_23},{INSTITUICAO},Atrasado,{_dt('2026-08-31')},{_dt('2026-11-17')},"
                                 f"{_dt('2026-03-16')}"]) + "\n"


def visuais_do_painel(acoes: str | None = None) -> dict[str, tuple[str, str]]:
    visuais = {"kpi-atrasadas": (ABA, KPI), "tabela-deletados": (ABA, tabela_de_deletados())}
    if acoes is not None:
        visuais["tabela-acoes"] = (ABA, acoes)
    return visuais


# --- unitários ------------------------------------------------------------------

def test_codigo_do_item_pelo_texto_do_painel():
    assert codigo_do_item(ITEM_22II) == "2.2 II"
    assert codigo_do_item("2.1. I. Tempo de resposta das APIs") == "2.1 I"
    assert codigo_do_item(ITEM_261) == "2.6.1" and codigo_do_item("2.6.1. Jornada do Cliente") == "2.6.1"
    assert codigo_do_item(ITEM_262II) == "2.6.2 II"
    assert codigo_do_item("2.2. IV. Retirada das versões antigas das APIs") == "2.2 IV"
    assert codigo_do_item("2.4. Indicadores fictícios") == "2.4"   # palavra que começa com I não é romano
    assert codigo_do_item(PLANILHA) is None and codigo_do_item("") is None and codigo_do_item(None) is None
    assert normalizar("Categoria De 3º  Nível") == "categoria de 3o nivel"


def test_situacao_da_entrega_plano_em_andamento_e_reiteracao():
    hoje = "2026-11-17"
    assert situacao_da_entrega("Concluído", "Concluída", "2026-04-30", hoje) == ("concluida", False)
    assert situacao_da_entrega("", "Concluída", "2026-04-30", hoje) == ("concluida", False)
    assert situacao_da_entrega("Cancelado", "", "2026-04-30", hoje) == ("cancelada", False)
    assert situacao_da_entrega("Atrasado com Declaração", "Atrasada", "2026-08-12", hoje) == ("atrasada", True)
    assert situacao_da_entrega("Atrasado", "Atrasada", "2026-12-31", hoje) == ("atrasada", False)
    # sem conclusão e com a data final vencida, atrasa mesmo que o painel ainda diga pendente
    assert situacao_da_entrega("Pendente", "No Prazo", "2026-10-31", hoje) == ("atrasada", False)
    assert situacao_da_entrega("No Prazo", "No Prazo", "2026-12-31", hoje) == ("pendente", False)
    assert situacao_da_entrega("Vence hoje", "", hoje, hoje) == ("pendente", False)
    assert em_andamento("AGUARDANDO IMPLEMENTAÇÃO N2", None) is True
    assert em_andamento("ATENDIMENTO ENCERRADO", None) is False and em_andamento("Cancelado", None) is False
    assert em_andamento("ENCAMINHADO N2 ATENDIMENTO", "2026-10-05") is False
    assert reiterado(ATRASADO, None) and reiterado(APRESENTACAO, "Primeira") and not reiterado(APRESENTACAO, "")


def test_ler_cronograma_acha_a_tabela_e_deixa_de_fora_o_que_nao_e_do_dream_bank(tmp_path):
    visuais = [visual(tmp_path, "kpi", ABA, KPI), visual(tmp_path, "deletados", ABA, tabela_de_deletados()),
               visual(tmp_path, "acoes", ABA, tabela())]
    leitura = ler_cronograma(visuais, INSTITUICOES, "2026-11-17")
    assert leitura.visual.id == "acoes"   # a tabela de deletados tem as colunas, mas é de deletados
    assert (leitura.linhas, leitura.deletadas, leitura.outras_instituicoes, leitura.nao_entendidas) == (15, 1, 1, 1)
    assert sorted(leitura.planos) == ["900001", "900002", "900003", "900004"]
    plano = leitura.planos["900001"]
    assert (plano.categoria, plano.situacao_plano, plano.solicitado_em, plano.prazo_sla, plano.chamado_base,
            plano.em_andamento) == (APRESENTACAO, "Aprovado", "2026-03-16", "2026-11-25", "900100", True)
    assert leitura.planos["900002"].ocorrencia_reiterada == "Primeira"
    assert leitura.planos["900003"].encerrado_em == "2026-10-05" and not leitura.planos["900003"].em_andamento
    entregas = [(e.chamado, e.item, e.situacao, e.declaracao, e.prazo) for e in leitura.entregas]
    assert len(entregas) == 12
    assert ("900001", "2.3", "atrasada", False, "2026-10-31") in entregas
    assert ("900001", None, "atrasada", False, "2026-08-31") in entregas
    assert ("900004", "2.2 II", "atrasada", True, "2026-09-30") in entregas
    assert {e.item_texto for e in leitura.entregas if e.item is None} == {PLANILHA}
    # Nenhum campo de pessoa ou de texto livre sai da linha.
    texto = repr(leitura.planos) + repr(leitura.entregas)
    assert not any(valor in texto for valor in (PESSOA, TITULO, DESCRICAO, EQUIPE))


def test_sem_a_tabela_de_acoes_ou_sem_linha_entendida_e_erro(tmp_path):
    with pytest.raises(ErroPainel, match="não tem a tabela de ações"):
        ler_cronograma([visual(tmp_path, "deletados", ABA, tabela_de_deletados())], INSTITUICOES, "2026-11-17")
    so_ruins = "\n".join([CABECALHO, acao("", ITEM_23, "Atrasado", "2026-08-31")]) + "\n"
    with pytest.raises(ErroPainel, match="nenhuma linha"):
        ler_cronograma([visual(tmp_path, "acoes", ABA, so_ruins)], INSTITUICOES, "2026-11-17")
    vazia = ler_cronograma([visual(tmp_path, "vazia", ABA, CABECALHO + "\n")], INSTITUICOES, "2026-11-17")
    assert (vazia.linhas, vazia.planos, vazia.entregas) == (0, {}, [])   # sem plano nenhum não é erro


def test_parametros_sao_validados(config):
    fonte = config.fontes["planos_adequacao"]
    for errado in ({"instituicoes": []}, {"instituicoes": [""]}, {"senha": "x"}, {"categoria_chamados": ""}):
        with pytest.raises(ValidationError):
            ColetorPlanosAdequacao("planos_adequacao", fonte.model_copy(update={
                "parametros": {**fonte.parametros, **errado}}))


# --- integrados: SQLite e API ---------------------------------------------------

@pytest.fixture
def dados(tmp_path):
    pasta = tmp_path / "dados"
    pasta.mkdir()
    return pasta


def coletor(config, dados) -> ColetorPlanosAdequacao:
    fonte = config.fontes["planos_adequacao"]
    fonte = fonte.model_copy(update={"parametros": {**fonte.parametros, "instituicoes": [INSTITUICAO]}})
    return ColetorPlanosAdequacao("planos_adequacao", fonte, diretorio=dados)


def veredito(conn, vereditos: dict[str, str]) -> None:
    """Os itens e o último veredito oficial (#31), como a fonte portal_dados grava. O 2.2 II fica sem item."""
    for item, situacao in vereditos.items():
        conn.execute("INSERT INTO item_manual (codigo, nome, escopo, situacao_atual, atualizado_em) "
                     "VALUES (?, ?, 'Governança', ?, '2026-11-17T10:00:00Z')",
                     (item, f"Nome fictício {item}", situacao))
        conn.execute("INSERT INTO veredito_mensal (item, mes, conglomerado, situacao, lido_em) "
                     "VALUES (?, '2026-10', 'CONGLOMERADO FICTÍCIO', ?, '2026-11-17T10:00:00Z')", (item, situacao))
    conn.commit()


def chamados_do_service_desk(conn) -> None:
    """900001 e 900002 no Service Desk (o 900004 não), e dois chamados de reiteração fora do cronograma."""
    for chamado, nivel, encerrado in ((900001, APRESENTACAO, None), (900002, ATRASADO, None),
                                      (900010, "Análise de Ocorrência Reiterada", None),
                                      (900011, "Análise de Ocorrência Reiterada", "2026-10-01T12:00:00Z")):
        conn.execute("INSERT INTO chamado (id, titulo, categoria, subcategoria, terceiro_nivel, encerrado_em, "
                     "criado_em, atualizado_em) VALUES (?, 'Chamado fictício', ?, 'Desconformidades', ?, ?, 'x', 'x')",
                     (chamado, CATEGORIA_SD, nivel, encerrado))
    conn.commit()


def riscos_do_plano(conn) -> dict[str, sqlite3.Row]:
    return {linha["item"]: linha for linha in conn.execute(
        "SELECT * FROM risco WHERE condicao = 'plano' AND exemplo = 0 AND status = 'aberto'")}


def detalhes(conn) -> dict:
    return json.loads(metrica(conn, "planos_adequacao")["detalhes"])


def test_coletor_grava_os_planos_abre_incidentes_e_riscos_e_resolve_quando_o_plano_encerra(conn, config, dados):
    chamados_do_service_desk(conn)
    painel(conn, dados, visuais_do_painel(tabela()), nome=PAINEL, dashboard=PAINEL_ID)
    rodar(conn, coletor(config, dados))

    assert conn.execute("SELECT count(*) FROM plano_adequacao").fetchone()[0] == 4
    assert conn.execute("SELECT count(*) FROM plano_adequacao_entrega").fetchone()[0] == 12
    estado = conn.execute("SELECT * FROM plano_adequacao_leitura").fetchone()
    assert (estado["visual_id"], estado["aba"], estado["linhas"], estado["erro"]) == ("tabela-acoes", ABA, 15, None)
    # Os campos de pessoa e de texto livre do painel não chegam ao banco.
    banco_texto = "\n".join(conn.iterdump())
    assert not any(valor in banco_texto for valor in (PESSOA, TITULO, DESCRICAO, EQUIPE))

    incidentes = {(i["escopo"], i["rota"]): i for i in abertos(conn, "planos_adequacao")}
    assert set(incidentes) == {("planos_adequacao:chamado/900001", "2.3"),
                               ("planos_adequacao:chamado/900001", PLANILHA),
                               ("planos_adequacao:chamado/900004", "2.2 II")}
    do_23 = incidentes[("planos_adequacao:chamado/900001", "2.3")]
    assert (do_23["item"], do_23["tipo"], do_23["titulo"], do_23["referencia"]) == (
        "2.3", "entrega_atrasada", "Chamado 900001 · 2.3: 2 entregas atrasadas", "plano:900001|2.3")
    assert (do_23["prazo_regulatorio"], do_23["ocorrido_em"]) == ("2026-09-01T02:59:59Z", "2026-08-31T03:00:00Z")
    assert do_23["descricao"].startswith("2 de 4 entregas atrasadas; a mais antiga venceu em 31/08/2026")
    assert incidentes[("planos_adequacao:chamado/900001", PLANILHA)]["item"] is None
    assert "(1 com declaração)" in incidentes[("planos_adequacao:chamado/900004", "2.2 II")]["descricao"]
    problema = conn.execute("SELECT * FROM problema WHERE id = ?", (do_23["problema_id"],)).fetchone()
    assert (problema["titulo"], problema["item"]) == ("2.3: entrega do plano de adequação atrasada", "2.3")

    riscos = riscos_do_plano(conn)
    assert set(riscos) == {"2.3", "2.2 II", "2.6.2 II"}   # nem o plano encerrado (2.6.1) nem a planilha
    assert [(riscos[i]["gravidade"], riscos[i]["marco"], riscos[i]["titulo"], json.loads(riscos[i]["referencias"]))
            for i in ("2.3", "2.2 II", "2.6.2 II")] == [
        ("nc", "2026-03", "Plano de adequação com entrega atrasada", ["plano:900001|2.3"]),
        ("nc", "2026-01", "Plano de adequação com entrega atrasada", ["plano:900004|2.2 II"]),
        ("nc", "2026-06", "Ocorrência reiterada no plano de adequação", []),
    ]
    assert riscos["2.6.2 II"]["descricao"].startswith(
        f"Chamado 900002 ({ATRASADO}, ocorrência reiterada: Primeira), solicitado em 17/06/2026: 2 entregas")
    ligados = conn.execute("SELECT alvo_tipo, alvo_id FROM risco_ligacao WHERE risco_id = ?",
                           (riscos["2.3"]["id"],)).fetchall()
    assert [tuple(linha) for linha in ligados] == [("incidente", do_23["id"])]

    linha = metrica(conn, "planos_adequacao")
    assert (linha["completude"], linha["aderencia"], linha["aderencia_tipo"]) == (1.0, 0.6, "calculada")
    corpo = detalhes(conn)
    assert corpo["lacunas"] == [f'Tabela de ações da aba "{ABA}": 1 linha não entendida']
    assert corpo["avisos"][0].startswith(f'Tabela de ações da aba "{ABA}": 1 linha de outra instituição de fora')
    assert corpo["avisos"][1] == "1 plano em andamento sem o chamado no Service Desk: 900004"
    assert corpo["observacoes"] == [
        f'Tabela de ações da aba "{ABA}": 1 linha de item deletado de fora',
        "3 planos de adequação em andamento (itens 2.2 II, 2.3, 2.6.2 II) e 1 encerrado",
        "Entregas dos planos em andamento: 6 de 10 sem atraso",
        f"Chamados de {CATEGORIA_SD} abertos no Service Desk que não estão no cronograma: "
        "1 Análise de Ocorrência Reiterada",
    ]

    # O 900001 encerra: os incidentes dele são resolvidos e o risco do 2.3 também; o resto fica.
    painel(conn, dados, visuais_do_painel(tabela(encerrar_900001=True)), nome=PAINEL, dashboard=PAINEL_ID)
    rodar(conn, coletor(config, dados))
    assert {(i["escopo"], i["rota"]) for i in abertos(conn, "planos_adequacao")} == {
        ("planos_adequacao:chamado/900004", "2.2 II")}
    assert set(riscos_do_plano(conn)) == {"2.2 II", "2.6.2 II"}


def test_leitura_que_falha_guarda_o_erro_e_nao_mexe_nos_planos_nem_nos_incidentes(conn, config, dados):
    rodar(conn, coletor(config, dados))
    assert detalhes(conn)["lacunas"] == [f'Tabela de ações da aba "{ABA}": o dashboard "{PAINEL}" ainda não apareceu '
                                         "na lista do QuickSight"]
    assert metrica(conn, "planos_adequacao")["completude"] == 0

    painel(conn, dados, visuais_do_painel(tabela()), nome=PAINEL, dashboard=PAINEL_ID)
    rodar(conn, coletor(config, dados))
    antes = len(abertos(conn, "planos_adequacao"))
    painel(conn, dados, visuais_do_painel(), nome=PAINEL, dashboard=PAINEL_ID)   # a tabela de ações sumiu
    rodar(conn, coletor(config, dados))
    assert detalhes(conn)["lacunas"][0].endswith("não tem a tabela de ações (nr. ticket, item monitorado, status da "
                                                 "ação e data final)")
    assert metrica(conn, "planos_adequacao")["completude"] == 0
    assert conn.execute("SELECT count(*) FROM plano_adequacao").fetchone()[0] == 4
    assert len(abertos(conn, "planos_adequacao")) == antes == 3
    assert set(riscos_do_plano(conn)) == {"2.3", "2.2 II", "2.6.2 II"}


def test_api_do_item_mostra_o_degrau_e_os_planos(conn, config, dados, caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    veredito(conn, {"2.2 I": "C", "2.3": "NC", "2.6.1": "NC", "2.6.2 II": "NC"})
    antes = cliente.get("/api/manual/2.3").json()["consequencia"]
    assert (antes["degrau"], antes["planos"], antes["leitura"]) == ("relatorio", [], None)
    assert cliente.get("/api/manual/2.2%20II").status_code == 404   # sem item, sem painel e sem plano

    painel(conn, dados, visuais_do_painel(tabela()), nome=PAINEL, dashboard=PAINEL_ID)
    rodar(conn, coletor(config, dados))
    do_23 = cliente.get("/api/manual/2.3").json()["consequencia"]
    assert do_23["degrau"] == "plano" and do_23["veredito"] == {"mes": "2026-10", "situacao": "NC"}
    (plano,) = do_23["planos"]
    assert {chave: plano[chave] for chave in ("chamado", "categoria", "em_andamento", "solicitado_em", "chamado_base",
                                              "atrasada_desde", "proximo_prazo", "no_service_desk")} == {
        "chamado": "900001", "categoria": APRESENTACAO, "em_andamento": True, "solicitado_em": "2026-03-16",
        "chamado_base": "900100", "atrasada_desde": "2026-08-31", "proximo_prazo": "2026-12-31",
        "no_service_desk": False}
    assert plano["entregas"] == {"total": 4, "concluidas": 1, "pendentes": 1, "atrasadas": 2, "canceladas": 0,
                                 "com_declaracao": 0}
    assert [(p["prazo"], p["concluidas"], p["atrasadas"], p["pendentes"]) for p in plano["prazos"]] == [
        ("2026-04-30", 1, 0, 0), ("2026-08-31", 0, 1, 0), ("2026-10-31", 0, 1, 0), ("2026-12-31", 0, 0, 1)]
    assert do_23["leitura"]["aba"] == ABA and do_23["leitura"]["dashboard"] == PAINEL
    assert do_23["leitura"]["erro"] is None

    reiterado_ = cliente.get("/api/manual/2.6.2%20II").json()["consequencia"]
    assert reiterado_["degrau"] == "reiteracao" and reiterado_["planos"][0]["ocorrencia_reiterada"] == "Primeira"
    encerrado = cliente.get("/api/manual/2.6.1").json()["consequencia"]
    assert encerrado["degrau"] == "relatorio"   # o plano encerrado fica como histórico
    assert (encerrado["planos"][0]["em_andamento"], encerrado["planos"][0]["encerrado_em"],
            encerrado["planos"][0]["entregas"]["com_declaracao"]) == (False, "2026-10-05", 2)
    assert cliente.get("/api/manual/2.2%20I").json()["consequencia"]["degrau"] == "nenhum"
    # O item que só o cronograma conhece existe, sem nome.
    so_plano = cliente.get("/api/manual/2.2%20II").json()
    assert (so_plano["nome"], so_plano["consequencia"]["degrau"]) == (None, "plano")
    # A condição nova filtra a lista de riscos.
    riscos = cliente.get("/api/riscos", params={"condicao": "plano"}).json()
    assert {r["item"] for r in riscos["riscos"]} == {"2.3", "2.2 II", "2.6.2 II"}


def test_migracao_0029_refaz_o_risco_com_a_condicao_plano_e_mantem_os_riscos(caminho_db, monkeypatch):
    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0029"])
    conn = criar_banco(caminho_db, do_zero=True)
    risco_id = conn.execute(
        "INSERT INTO risco (item, condicao, origem, titulo, gravidade, aberto_em, criado_em, atualizado_em, "
        "aceito_ate, aceito_por) VALUES ('2.3', 'veredito', 'portal_dados', 'Risco fictício', 'nc', 'x', 'x', 'x', "
        "'2026-12-01T00:00:00Z', 'Pessoa fictícia')").lastrowid
    conn.execute("INSERT INTO risco_ligacao (risco_id, alvo_tipo, alvo_id, por, ligado_em) "
                 "VALUES (?, 'problema', 1, 'manual', 'x')", (risco_id,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO risco (item, condicao, titulo, aberto_em, criado_em, atualizado_em) "
                     "VALUES ('2.3', 'plano', 'x', 'x', 'x', 'x')")
    conn.commit()

    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0030"])
    assert migrar(conn) == ["0029_planos_adequacao"]
    risco = conn.execute("SELECT * FROM risco WHERE id = ?", (risco_id,)).fetchone()
    assert (risco["titulo"], risco["aceito_ate"], risco["aceito_por"]) == (
        "Risco fictício", "2026-12-01T00:00:00Z", "Pessoa fictícia")
    assert conn.execute("SELECT count(*) FROM risco_ligacao WHERE risco_id = ?", (risco_id,)).fetchone()[0] == 1
    conn.execute("INSERT INTO risco (item, condicao, titulo, aberto_em, criado_em, atualizado_em) "
                 "VALUES ('2.3', 'plano', 'x', 'x', 'x', 'x')")
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    tabelas = {linha[0] for linha in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"plano_adequacao", "plano_adequacao_entrega", "plano_adequacao_leitura"} <= tabelas
    conn.close()


def test_banco_novo_ja_nasce_com_as_tabelas_dos_planos(tmp_path: Path):
    conn = criar_banco(tmp_path / "novo.db")
    tabelas = {linha[0] for linha in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"plano_adequacao", "plano_adequacao_entrega", "plano_adequacao_leitura"} <= tabelas
    conn.close()
