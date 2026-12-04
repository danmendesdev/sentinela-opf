"""Agenda e roadmap regulatório (#60): a regra do status das demandas, a verificação da versão, o domínio pelo nome e a
tela com marcos, planos, certificações, mudanças e riscos fictícios (famílias públicas do diretório, componentes,
chamados e riscos inventados)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from sentinela.agenda import (
    TODOS,
    NomesDeDominio,
    ParametrosAgenda,
    Producao,
    agenda,
    dia,
    status_demanda,
    verificar_marco,
)
from sentinela.app import criar_app
from sentinela.config import carregar_dominios
from sentinela.nucleo.motor import Deteccao, registrar_deteccoes
from sentinela.portal import FiltrosGlobais

CONFIG_REPO = Path(__file__).resolve().parent.parent / "config" / "fontes.yaml"
T0 = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
HOJE = date(2026, 11, 24)
MOMENTO = "2026-11-24T10:00:00Z"


# --- unitário -----------------------------------------------------------------------------------------------------------

def test_regra_do_status_da_demanda():
    assert status_demanda(date(2026, 11, 1), HOJE, True, False) == "concluida"
    assert status_demanda(date(2027, 1, 1), HOJE, True, True) == "concluida"
    assert status_demanda(date(2026, 11, 23), HOJE, False, True) == "atrasada"       # o prazo passou, mesmo com mudança
    assert status_demanda(date(2026, 11, 23), HOJE, None, False) == "sem_verificacao"
    assert status_demanda(date(2026, 12, 1), HOJE, False, True) == "em_andamento"
    assert status_demanda(date(2026, 12, 1), HOJE, None, True) == "em_andamento"
    assert status_demanda(date(2026, 12, 8), HOJE, False, False) == "em_risco"       # 14 dias
    assert status_demanda(HOJE, HOJE, None, False) == "em_risco"                      # vence hoje: ainda não passou
    assert status_demanda(date(2026, 12, 9), HOJE, False, False) == "no_prazo"       # 15 dias
    assert status_demanda(date(2027, 3, 1), HOJE, None, False) == "no_prazo"


def test_verificacao_da_versao_em_producao_como_o_cruzamento():
    prod = Producao(exemplo=False, versoes={"accounts": {"m1": [(2, 3, 0), (1, 9, 0)], "": [(2, 4, 1)]}},
                    componentes={"accounts": {"comp-contas"}})
    assert verificar_marco("accounts", "2.3.0", "Versão 2.3.0 obrigatória", prod) == (
        True, "a accounts está na 2.3.0 ou acima em produção")
    concluida, motivo = verificar_marco("accounts", "2.4.0", "Versão 2.4.0 obrigatória", prod)
    assert concluida is False and motivo == "a accounts está na 2.3.0 em produção, e a 2.4.0 é exigida"
    # o marco que proíbe a versão fica concluído só com todas acima dela
    assert verificar_marco("accounts", "2.3.0", "a versão 2.3.0 deixará de ser aceita", prod)[0] is False
    assert verificar_marco("accounts", "2.2.0", "a versão 2.2.0 deixará de ser aceita", prod)[0] is True
    # só a mesma major conta; a 1.x da marca não puxa o marco da 2.x para trás
    assert verificar_marco("accounts", "1.9.0", "Versão 1.9.0", prod)[0] is True
    assert verificar_marco("accounts", "3.0.0", "Versão 3.0.0", prod) == (None, "nenhuma versão 3.x da accounts em produção")
    assert verificar_marco("loans", "2.0.0", "x", prod) == (None, "nenhum componente da loans em produção no catálogo interno")
    assert verificar_marco(None, None, "x", prod)[0] is None
    assert verificar_marco("accounts", "2.4.0-rc.1", "x", prod)[0] is None
    assert verificar_marco("accounts", "2.4.0", "x", Producao())[0] is None


def test_dominio_pelo_nome_e_dia_em_brasilia():
    nomes = NomesDeDominio(carregar_dominios())
    assert nomes.dominio("API de Empréstimos v2.6.0") == "credito"
    assert nomes.dominio("Contas (personal) v1.1.0", "Todas as APIs Dados Abertos") == "contas"
    assert nomes.dominio("Cartão de Crédito v1.0.0") == "cartoes"
    assert nomes.dominio("Publicação de Seguros") == "seguros"
    assert nomes.dominio("CIBA", "CIBA") == TODOS
    assert dia("2026-11-25T02:59:59Z") == date(2026, 11, 24)     # o fim do dia em Brasília
    assert dia("2026-11-24") == date(2026, 11, 24)
    assert dia("ontem") is None and dia(None) is None


# --- integrado ----------------------------------------------------------------------------------------------------------

def informe(conn, numero: int, data: str) -> int:
    return conn.execute(
        "INSERT INTO informe (url, numero, titulo, assuntos, data_envio, criado_em, atualizado_em) "
        "VALUES (?, ?, 'Informe fictício', '[]', ?, ?, ?)",
        (f"https://exemplo.invalid/informe/{numero}", numero, data, MOMENTO, MOMENTO)).lastrowid


def marco(conn, informe_id: int, descricao: str, prazo: str, *, versao: str | None = None, familia: str | None = None,
          status: str | None = None) -> None:
    conn.execute(
        "INSERT INTO marco_regulatorio (informe_id, descricao, versao_exigida, prazo, familia_api, status, "
        "trecho_original, criado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (informe_id, descricao, versao, prazo, familia, status or ("extraido" if versao else "revisar"), descricao,
         MOMENTO))


def massa(conn) -> None:
    conn.execute("DELETE FROM rota_dominio")
    for rota, api, familia, dominio, componente in (
            ("/open-banking/accounts/v2/accounts", "/open-banking/accounts/v2", "accounts", "contas", "comp-contas"),
            ("/open-banking/loans/v2/contracts", "/open-banking/loans/v2", "loans", "credito", "comp-credito")):
        conn.execute(
            "INSERT INTO rota_dominio (rota, marcas, api, familia_api, dominio, macrogrupo, componente, squad, bu, "
            "origem, exemplo, atualizado_em) VALUES (?, '[]', ?, ?, ?, 'dados_transacionais', ?, 'Squad Fictícia', "
            "'BU Fictícia', 'catalogo', 0, ?)", (rota, api, familia, dominio, componente, MOMENTO))
    # o catálogo interno: a accounts na 2.3.0 e a loans na 2.0.0, de uma marca fictícia
    for fonte, arquivo in (("catalogo_interno", "componentes"), ("servicenow", "mudancas"), ("archer", "riscos")):
        conn.execute("INSERT INTO interno_leitura (fonte_id, arquivo, caminho, linhas, exemplo, lido_em) "
                     "VALUES (?, ?, 'interno/x.csv', 1, 0, ?)", (fonte, arquivo, MOMENTO))
    for componente, rota, versao, familia in (
            ("comp-contas", "/open-banking/accounts/v2/accounts", "2.3.0", "accounts"),
            ("comp-credito", "/open-banking/loans/v2/contracts", "2.0.0", "loans")):
        conn.execute("INSERT INTO interno_componente (componente, rota, versao, marca, marca_id, familia_api, producao) "
                     "VALUES (?, ?, ?, 'Marca Fictícia', 'm1', ?, 1)", (componente, rota, versao, familia))
    conn.execute("INSERT INTO servicenow_mudanca (numero, titulo, estado, item_configuracao, versao, planejado_em) "
                 "VALUES ('CHG1', 'Subir a 2.4.0', 'Agendada', 'comp-contas', '2.4.0', '2026-11-28')")
    conn.execute("INSERT INTO servicenow_mudanca (numero, titulo, estado, item_configuracao, versao, implantado_em) "
                 "VALUES ('CHG2', 'Antiga', 'Encerrada', 'comp-credito', '2.0.0', '2026-01-10')")
    # os marcos
    i1, i2, i3 = informe(conn, 101, "2026-05-01"), informe(conn, 102, "2026-09-01"), informe(conn, 103, "2026-10-01")
    marco(conn, i2, "A versão 2.4.0 da API de contas passa a ser obrigatória", "2026-12-01", versao="2.4.0",
          familia="accounts")
    marco(conn, i2, "Versão 2.1.0 de empréstimos obrigatória", "2026-11-10", versao="2.1.0", familia="loans")
    marco(conn, i3, "Versão 2.1.0 de empréstimos obrigatória (lembrete)", "2026-11-10", versao="2.1.0", familia="loans")
    marco(conn, i3, "Versão 2.1.0 de empréstimos: prazo final para todas as marcas", "2027-01-15", versao="2.1.0",
          familia="loans")
    marco(conn, i1, "Versão 2.2.0 de contas obrigatória", "2026-06-01", versao="2.2.0", familia="accounts")
    marco(conn, i3, "Entrega da nova jornada sem redirecionamento", "2027-02-01")
    marco(conn, i3, "Atualização do diretório de participantes", "2026-11-20")
    marco(conn, i3, "Marco descartado na revisão", "2026-12-02", status="descartado")
    # os planos de adequação: um em andamento, com uma entrega atrasada e uma pendente, e um encerrado
    conn.execute("INSERT INTO plano_adequacao_leitura (id, linhas, lido_em) VALUES (1, 4, ?)", (MOMENTO,))
    for chamado, andamento in (("1001", 1), ("1002", 0)):
        conn.execute("INSERT INTO plano_adequacao (chamado, categoria, solicitado_em, em_andamento, lido_em) "
                     "VALUES (?, 'Apresentação do Plano de Adequação', '2026-08-01', ?, ?)", (chamado, andamento, MOMENTO))
    for chamado, situacao, prazo in (("1001", "atrasada", "2026-11-01"), ("1001", "pendente", "2026-12-04"),
                                     ("1001", "concluida", "2026-10-01"), ("1002", "pendente", "2026-12-05")):
        conn.execute("INSERT INTO plano_adequacao_entrega (chamado, item, item_texto, situacao, prazo) "
                     "VALUES (?, '2.3', '2.3 Atendimento de tickets', ?, ?)", (chamado, situacao, prazo))
    # as certificações: uma execução não conforme com data, uma publicação pendente sem data e uma conforme
    for frente, nome, tipo, marco_, data, situacao in (
            ("API de Empréstimos", "API de Empréstimos v2.6.0", "execucao", "M.100", "2026-12-10", "nao_conforme"),
            ("CIBA", "CIBA", "publicacao", None, None, "pendente"),
            ("Contas e Cartão de Crédito", "Contas v2.5.0", "execucao", "M.50", "2026-11-30", "conforme")):
        conn.execute("INSERT INTO certificacao (visual_id, aba, frente, tipo, certificacao, marco, marco_data, situacao, "
                     "linhas, linhas_pendentes, lido_em) VALUES ('v1', 'Aba', ?, ?, ?, ?, ?, ?, 1, 0, ?)",
                     (frente, tipo, nome, marco_, data, situacao, MOMENTO))
    # os riscos: um do Sentinela com o incidente ligado vencido, um aceito, e dois do Archer (um encerrado)
    registrar_deteccoes(conn, "teste:1", [Deteccao(origem="pcm", rota="2.3", tipo="entrega_atrasada", titulo="Atraso",
                                                   item="2.3", prazo_regulatorio="2026-11-20", referencia="x")],
                        agora=datetime(2026, 11, 2, tzinfo=UTC))
    incidente = conn.execute("SELECT id FROM incidente WHERE origem = 'pcm' AND rota = '2.3'").fetchone()[0]
    for item, aceito in (("2.3", None), ("2.6.2", "2027-01-01T00:00:00Z")):
        risco = conn.execute(
            "INSERT INTO risco (item, condicao, titulo, aberto_em, aceito_ate, aceito_por, criado_em, atualizado_em) "
            "VALUES (?, 'manual', 'Risco fictício', ?, ?, ?, ?, ?)",
            (item, MOMENTO, aceito, "Pessoa Fictícia" if aceito else None, MOMENTO, MOMENTO)).lastrowid
        if item == "2.3":
            conn.execute("INSERT INTO risco_ligacao (risco_id, alvo_tipo, alvo_id, por, ligado_em) "
                         "VALUES (?, 'incidente', ?, 'manual', ?)", (risco, incidente, MOMENTO))
    for id_, status, prazo in (("RSK-1", "Aberto", "2026-11-01"), ("RSK-2", "Mitigado", "2026-10-01")):
        conn.execute("INSERT INTO archer_risco (id, titulo, descricao, owner, prazo, status, itens) "
                     "VALUES (?, 'Risco corporativo', 'd', 'Área Fictícia', ?, ?, '[\"2.3\"]')", (id_, prazo, status))


def test_agenda_com_marcos_planos_certificacoes_e_riscos(conn):
    massa(conn)
    dados = agenda(conn, carregar_dominios(), ParametrosAgenda(), FiltrosGlobais("30d"), T0)
    assert (dados["hoje"], dados["inicio"], dados["fim"]) == ("2026-11-24", "2026-10-25", "2026-12-24")
    ind = {i["id"]: i for i in dados["indicadores"]}
    assert ind["entregas"]["valor"] == 2 and ind["entregas"]["detalhes"] == [
        "1 plano de adequação em andamento", "1 mudança planejada"]
    assert ind["bloqueios"]["valor"] == 4 and ind["bloqueios"]["faixa"] == "vermelho"
    assert ind["bloqueios"]["detalhes"] == ["1 entrega de plano atrasada", "1 demanda atrasada", "2 riscos vencidos"]
    assert ind["acoes"]["valor"] == 2 and ind["acoes"]["detalhes"] == ["1 pendente e 1 atrasada, em 1 plano"]
    assert ind["prazo_medio"]["valor"] == 10.0 and ind["prazo_medio"]["faixa"] == "amarelo"

    demandas = {(d["familia"], d["versao"], d["prazo"]): d for d in dados["demandas"]}
    assert set(demandas) == {("loans", "2.1.0", "2026-11-10"), (None, None, "2026-11-20"),
                             ("accounts", "2.4.0", "2026-12-01")}
    contas = demandas[("accounts", "2.4.0", "2026-12-01")]
    assert (contas["status"], contas["dias"], contas["dominio"]) == ("em_andamento", 7, "contas")
    assert contas["motivo"] == "mudança CHG1 (Agendada para 28/11/2026)" and contas["informe"]["numero"] == 102
    emprestimos = demandas[("loans", "2.1.0", "2026-11-10")]
    assert (emprestimos["status"], emprestimos["dominio"], emprestimos["exemplo"]) == ("atrasada", "credito", False)
    assert emprestimos["exigencia"] == "Versão 2.1.0 de empréstimos obrigatória (lembrete)"   # o informe mais novo
    assert emprestimos["alteracoes"] == ["citada em 2 trechos dos informes nº 102, nº 103"]
    sem_versao = demandas[(None, None, "2026-11-20")]
    assert (sem_versao["status"], sem_versao["dominio"], sem_versao["revisar"]) == ("sem_verificacao", TODOS, True)

    eventos = [(e["tipo"], e["data"], e["situacao"]) for e in dados["linha_do_tempo"]]
    assert eventos == [
        ("entrega", "2026-11-01", "atrasada"),
        ("risco", "2026-11-01", "vencido"),
        ("marco", "2026-11-10", "atrasada"),
        ("risco", "2026-11-20", "vencido"),
        ("marco", "2026-12-01", "em_andamento"),
        ("entrega", "2026-12-04", "pendente"),
        ("certificacao", "2026-12-10", "nao_conforme"),
        ("certificacao", None, "pendente"),
    ]
    certificacao = dados["linha_do_tempo"][6]
    assert certificacao["titulo"] == "API de Empréstimos v2.6.0 · M.100: execução não conforme"
    assert certificacao["dominio"] == "credito" and certificacao["dias"] == 16

    riscos = [(r["fonte"], r["referencia"], r["situacao"], r["prazo"], r["responsavel"]) for r in dados["riscos"]]
    sentinela = next(r for r in dados["riscos"] if r["fonte"] == "sentinela" and r["situacao"] == "vencido")
    assert riscos == [
        ("archer", "RSK-1", "vencido", "2026-11-01", "Área Fictícia"),
        ("sentinela", sentinela["referencia"], "vencido", "2026-11-20", None),
        ("sentinela", riscos[2][1], "aceito", None, "Pessoa Fictícia"),
    ]
    assert dados["riscos"][2]["status"] == "Aceito até 31/12/2026"
    assert dados["fontes"] == {"informes": 3, "producao": "real", "mudancas": "real", "archer": "real", "planos": True}


def test_agenda_pelo_dominio_e_horizonte_maior(conn):
    massa(conn)
    dados = agenda(conn, carregar_dominios(), ParametrosAgenda(), FiltrosGlobais("90d", "contas"), T0)
    demandas = {(d["familia"], d["versao"], d["prazo"]): d["status"] for d in dados["demandas"]}
    # empréstimos fica de fora; o marco sem família é de todos os domínios; a 2.2.0, vencida antes do horizonte, já
    # foi cumprida e não aparece
    assert demandas == {(None, None, "2026-11-20"): "sem_verificacao", ("accounts", "2.4.0", "2026-12-01"): "em_andamento",
                        (None, None, "2027-02-01"): "no_prazo"}
    assert [e["tipo"] for e in dados["linha_do_tempo"] if e["tipo"] == "certificacao"] == ["certificacao"]  # só o CIBA
    assert {i["id"]: i["valor"] for i in dados["indicadores"]}["bloqueios"] == 3
    # com o horizonte maior, a outra data da mesma versão de empréstimos aparece como alteração
    dados = agenda(conn, carregar_dominios(), ParametrosAgenda(), FiltrosGlobais("90d"), T0)
    loans = next(d for d in dados["demandas"] if d["prazo"] == "2026-11-10")
    assert loans["alteracoes"] == ["citada em 2 trechos dos informes nº 102, nº 103",
                                   "a mesma versão tem outro prazo: 15/01/2027"]
    depois = next(d for d in dados["demandas"] if d["prazo"] == "2027-01-15")
    assert (depois["status"], depois["alteracoes"]) == ("no_prazo", ["a mesma versão tem outro prazo: 10/11/2026"])


def test_agenda_com_a_massa_de_exemplo_nao_soma_com_o_real(conn):
    massa(conn)
    conn.execute("UPDATE interno_leitura SET exemplo = 1")
    # a fonte com coleta real não mostra a massa; em exemplo, mostra marcado
    dados = agenda(conn, carregar_dominios(), ParametrosAgenda(), FiltrosGlobais("30d"), T0)
    assert dados["fontes"]["producao"] is None and dados["fontes"]["archer"] is None
    assert {(r["fonte"]) for r in dados["riscos"]} == {"sentinela"}
    dados = agenda(conn, carregar_dominios(), ParametrosAgenda(), FiltrosGlobais("30d"), T0,
                   origens_exemplo={"catalogo_interno", "servicenow", "archer"})
    ind = {i["id"]: i for i in dados["indicadores"]}
    assert ind["bloqueios"]["valor"] == 2   # a entrega do plano e o risco do Sentinela; o resto é exemplo
    assert ind["bloqueios"]["detalhes"][-1] == "2 de exemplo, fora da conta"
    assert ind["entregas"]["valor"] == 1 and ind["entregas"]["detalhes"][-1] == "1 mudança planejada de exemplo, fora da conta"
    assert next(d for d in dados["demandas"] if d["familia"] == "loans")["exemplo"] is True


def test_api_da_agenda_valida_os_filtros(caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    resposta = cliente.get("/api/agenda", params={"periodo": "12m", "dominio": "credito"})
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert (corpo["periodo"], corpo["dominio"]) == ("12m", "credito")
    assert [i["id"] for i in corpo["indicadores"]] == ["entregas", "bloqueios", "acoes", "prazo_medio"]
    assert [s["id"] for s in corpo["status_demanda"]] == ["atrasada", "em_risco", "em_andamento", "no_prazo",
                                                          "concluida", "sem_verificacao"]
    resposta = cliente.get("/api/agenda", params={"periodo": "1a"})
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "Período inválido: 1a. Use 7d, 30d, 90d, 12m.")
