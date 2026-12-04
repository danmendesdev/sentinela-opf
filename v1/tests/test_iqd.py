"""#14: IQD pelo painel "Motor de Qualidade de Dados" do QuickSight, com massa fictícia.

A massa imita as colunas conferidas em 17/11/2026 no painel. Conglomerado, instituições, famílias, índices,
tickets e pessoas são inventados.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from sentinela.banco import criar_banco
from sentinela.iqd.coletor import (
    ColetorIqd,
    coluna_da_sigla,
    enquadramento,
    ler_iqd,
    ler_tickets,
    mes_iso,
    mes_menos,
    percentual,
)
from sentinela.quicksight.leitura import ErroPainel, VisualCsv
from tests.conftest import RAIZ
from tests.test_mqd_fvp import T0, abertos, chamado, metrica, problemas_abertos, rodar
from tests.test_pcm import DASHBOARD, painel

NOME = "Motor de Qualidade de Dados"
CONGLOMERADO = "CONGLOMERADO FICTÍCIO S.A."
OUTRAS = ("Instituição Fictícia A", "Instituição Fictícia B", "Instituição Fictícia C", "Instituição Fictícia D")
MESES = ("2026-06", "2026-07", "2026-08", "2026-09", "2026-10")
PESSOA = "Pessoa Fictícia da Silva"
SIGILO = "texto livre fictício"
MQD = ("Incidentes", "Motor de Qualidade de Dados")


@pytest.fixture
def dados(tmp_path):
    pasta = tmp_path / "dados"
    pasta.mkdir()
    return pasta


# --- massa: os visuais do painel ------------------------------------------------

def _csv(cabecalho: str, corpo: list[str]) -> str:
    return "\n".join([cabecalho, *corpo]) + "\n"


def _enq(valor: float) -> str:
    return "CONFORME" if valor >= 0.95 else "NÃO CONFORME"


def csv_iqd(grupo: dict[str, float], outras: dict[str, tuple[float, ...]] | None = None) -> str:
    """O IQD do conglomerado por mês (fração) e o das outras instituições, na ordem de `OUTRAS`."""
    outras = outras if outras is not None else {mes: (0.99, 0.98, 0.90, 0.97) for mes in grupo}
    corpo = [f"{CONGLOMERADO},{CONGLOMERADO},{_enq(v)},{mes}-01 00:00:00,{v}" for mes, v in grupo.items()]
    for mes, valores in outras.items():
        corpo += [f"{nome},{nome},{_enq(v)},{mes}-01 00:00:00,{v}" for nome, v in zip(OUTRAS, valores)]
    return _csv("Conglomerado,Instituição Participante,Enquadramento,Data do Cálculo,IQD", corpo)


def csv_iqd_somado() -> str:
    """O outro visual "IQD por Instituição participante", que soma os meses e não pode ser lido como o mensal."""
    return _csv("legal_entity_name,IQD", [f"{CONGLOMERADO},5.1"])


def csv_iqf(*linhas: tuple[str, str, float]) -> str:
    """(mês, família, IQF em fração); os índices e as requisições são fixos."""
    cabecalho = ("Instituição Participante,Famílias de APIs,Enquadramento,ticket_date,Quantidade de Requisições,"
                 "Quantidade de Requisições com Erro,Tickets Abertos,Tickets Encerrados,Índice de Resolução (IR),"
                 "Índice de Confiabilidade (IC),Índice de  Abrangência (IA),Índice de Qualidade da Familia(IQF)")
    corpo = [f"{CONGLOMERADO},{familia},{_enq(iqf)},{mes}-01 00:00:00,1000,10,1,1,0.5,1,0.6,{iqf}"
             for mes, familia, iqf in linhas]
    corpo.append(f"{OUTRAS[0]},accounts,NÃO CONFORME,2026-10-01 00:00:00,1000,500,0,0,,0.5,0.1,0.3")
    return _csv(cabecalho, corpo)


def csv_iqf_por_conglomerado() -> str:
    """O visual da aba IQD Desconformidade 95% com o IQF, sem a instituição nem o enquadramento."""
    return _csv("Conglomerado Participante,Famílias de APIs,ticket_date,Índice de Qualidade da Familia(IQF)",
                [f"{CONGLOMERADO},accounts,2026-10-01 00:00:00,0.1"])


def csv_oficial(*linhas: tuple[str, float, str]) -> str:
    return _csv("Conglomerado,Mês Apuração,IQD,Status",
                [f"{CONGLOMERADO},{mes}-01 00:00:00,{iqd},{status}" for mes, iqd, status in linhas])


def csv_tickets(*linhas: tuple[int, str, str, str]) -> str:
    """(número, status, solicitação, encerramento); com as colunas de pessoa e de texto livre, que não entram."""
    cabecalho = ("SLA Estimado,Status SLA,Nr. Ticket,Data de Solicitação,Status,Nome (Requisitante),"
                 "Usuário Solicitante,Título,Descrição,Categoria,Subcategoria,Categoria de Terceiro Nível,"
                 "Prazo de SLA,Data de Encerramento,Solução")
    corpo = [f"DENTRO do SLA,{'Fora do SLA' if n % 2 else 'Dentro do SLA'},{n},{aberto} 00:00:00,{status},{PESSOA},"
             f"pessoa.ficticia,Título {SIGILO},Descrição {SIGILO},Incidentes,Motor de Qualidade de Dados,"
             f"Erro fictício,2026-12-31 00:00:00,{f'{encerrado} 00:00:00' if encerrado else ''},Solução {SIGILO}"
             for n, status, aberto, encerrado in linhas]
    return _csv(cabecalho, corpo)


GRUPO = {"2026-06": 0.90, "2026-07": 0.99, "2026-08": 0.93, "2026-09": 0.99, "2026-10": 0.97}
FAMILIAS = [(mes, familia, 0.80 if (mes, familia) == ("2026-08", "accounts") else
             0.70 if (mes, familia) == ("2026-06", "loans") else 0.99)
            for mes in MESES for familia in ("accounts", "loans")]
OFICIAL = (("2026-08", 0.93, "NÃO CONFORME"), ("2026-09", 0.99, "CONFORME"), ("2026-10", 0.97, "CONFORME"))
TICKETS = ((1001, "ATENDIMENTO ENCERRADO", "2026-09-01", "2026-09-10"),)


def visuais(*, iqd: str | None = None, iqf: str | None = None, oficial: str | None = None,
            tickets: str | None = None) -> dict[str, tuple[str, str]]:
    """O painel completo, com os visuais que não podem ser escolhidos; cada argumento troca o CSV de um visual."""
    return {
        "iqd": ("IQD", iqd if iqd is not None else csv_iqd(GRUPO)),
        "iqd-somado": ("IQD", csv_iqd_somado()),
        "iqf": ("IQD", iqf if iqf is not None else csv_iqf(*FAMILIAS)),
        "iqf-conglomerado": ("IQD Desconformidade 95%", csv_iqf_por_conglomerado()),
        "oficial": ("IQD Desconformidade 95%", oficial if oficial is not None else csv_oficial(*OFICIAL)),
        "tickets": ("Tickets MQD", tickets if tickets is not None else csv_tickets(*TICKETS)),
    }


def iqd(config, dados, **parametros) -> ColetorIqd:
    fonte = config.fontes["iqd"]
    fonte = fonte.model_copy(update={"parametros": {**fonte.parametros, "conglomerado": CONGLOMERADO, **parametros}})
    return ColetorIqd("iqd", fonte, diretorio=dados)


def detalhes(conn) -> dict:
    return json.loads(metrica(conn, "iqd")["detalhes"])


def abertos_por_escopo(conn) -> dict[str, list[tuple[str, str]]]:
    escopos: dict[str, list[tuple[str, str]]] = {}
    for incidente in abertos(conn, "iqd"):
        escopos.setdefault(incidente["escopo"], []).append((incidente["rota"], incidente["tipo"]))
    return escopos


def visual(tmp_path: Path, visual_id: str, aba: str, texto: str) -> VisualCsv:
    arquivo = tmp_path / f"{visual_id}.csv"
    arquivo.write_text(texto, encoding="utf-8")
    colunas = tuple(c.strip().casefold() for c in texto.splitlines()[0].split(","))
    return VisualCsv(DASHBOARD, visual_id, aba, visual_id, arquivo, colunas, None)


# --- unitários ------------------------------------------------------------------

def test_meses_fracoes_e_enquadramento():
    assert mes_iso("2026-10-01 00:00:00") == "2026-10" and mes_iso("01/10/2026") == "2026-10"
    assert mes_menos("2026-02", 2) == "2025-12" and mes_menos("2026-10", 0) == "2026-10"
    assert percentual("0.9876", "iqd") == 98.76 and percentual("1.0004", "iqd") == 100.04
    assert percentual("", "iqd") is None
    with pytest.raises(ErroPainel, match='fora de 0 a 1 na coluna "iqd"'):
        percentual("98.76", "iqd")
    assert (enquadramento("CONFORME"), enquadramento("Não  conforme"), enquadramento("?")) == (True, False, None)
    colunas = ("índice de resolução (ir)", "índice de  abrangência (ia)", "índice de qualidade da familia(iqf)")
    assert [coluna_da_sigla(colunas, s) for s in ("ir", "ia", "iqf", "ic")] == [*colunas, None]


def test_ler_iqd_escolhe_o_visual_mensal_e_usa_a_meta_sem_enquadramento(tmp_path):
    mensal = csv_iqd({"2026-10": 0.97}, {"2026-10": (0.99, 0.98, 0.90, 0.97)})
    mensal = mensal.replace(f"{OUTRAS[3]},{OUTRAS[3]},CONFORME", f"{OUTRAS[3]},{OUTRAS[3]},")
    leitura = ler_iqd([visual(tmp_path, "somado", "IQD", csv_iqd_somado()),
                       visual(tmp_path, "mensal", "IQD", mensal + "Conglomerado X,Instituição X,CONFORME,,0.9\n")],
                      95.0)
    assert leitura.visual.id == "mensal" and leitura.nao_entendidas == 1
    por_instituicao = {linha.instituicao: (linha.iqd, linha.conforme) for linha in leitura.linhas}
    assert por_instituicao[CONGLOMERADO] == (97.0, True)
    assert por_instituicao[OUTRAS[3]] == (97.0, True)      # sem o enquadramento, decide a meta
    assert por_instituicao[OUTRAS[2]] == (90.0, False)
    with pytest.raises(ErroPainel, match="não tem o visual do IQD mensal"):
        ler_iqd([visual(tmp_path, "somado", "IQD", csv_iqd_somado())], 95.0)


def test_ler_tickets_guarda_so_o_que_nao_identifica_pessoas(tmp_path):
    texto = csv_tickets((257001, "ENCAMINHADO N2 ATENDIMENTO", "2026-11-01", ""),
                        (257002, "ATENDIMENTO ENCERRADO", "2026-10-01", "2026-10-05")) + ",,sem número,,,,,,,,,,,,\n"
    leitura = ler_tickets([visual(tmp_path, "tickets", "Tickets MQD", texto)])
    assert leitura.nao_entendidas == 1
    aberto, encerrado = sorted(leitura.linhas, key=lambda t: t.numero)
    assert (aberto.numero, aberto.aberto, aberto.aberto_em, aberto.encerrado_em, aberto.situacao_sla) == (
        257001, True, "2026-11-01", None, "Fora do SLA")
    assert (encerrado.aberto, encerrado.encerrado_em, encerrado.prazo_em) == (False, "2026-10-05", "2026-12-31")
    assert PESSOA not in repr(leitura.linhas) and SIGILO not in repr(leitura.linhas)


def test_parametros_do_iqd_sao_validados(config, dados):
    fonte = config.fontes["iqd"]
    for errado in ({"conglomerado": ""}, {"meta": 0}, {"meses_acompanhamento": 0}, {"item": ""}, {"inventado": 1}):
        with pytest.raises(ValidationError):
            ColetorIqd("iqd", fonte.model_copy(update={"parametros": {**fonte.parametros, **errado}}))
    assert iqd(config, dados).parametros.item == "2.5"
    sem_conglomerado = {k: v for k, v in fonte.parametros.items() if k != "conglomerado"}
    with pytest.raises(ValidationError):
        ColetorIqd("iqd", fonte.model_copy(update={"parametros": sem_conglomerado}))


# --- integrados -----------------------------------------------------------------

def test_familia_abaixo_da_meta_abre_incidente_e_a_janela_fecha_os_antigos(conn, config, dados):
    painel(conn, dados, visuais(), nome=NOME)
    rodar(conn, iqd(config, dados))

    # Janela de 3 meses, de 08 a 10/2026: junho fica de fora, e os meses conformes não abrem nada.
    # #32: o IQD do conglomerado abaixo da meta não é incidente; quem o usa é o sinal de risco do 2.5.
    assert abertos_por_escopo(conn) == {"iqd:quicksight/iqf/2026-08": [("accounts", "iqf_abaixo_meta")]}
    (do_iqf,) = abertos(conn, "iqd")
    assert (do_iqf["item"], do_iqf["referencia"], do_iqf["ocorrido_em"]) == ("2.5", "iqd:2026-08", "2026-08-01T03:00:00Z")
    assert do_iqf["descricao"] == ("Em 08/2026, IQF de 80% na família accounts (meta 95%): IR 50%, IC 100%, IA 60%; "
                                   "10 de 1.000 requisições com erro · painel do QuickSight")
    assert (do_iqf["familia_api"], do_iqf["evidencia_id"]) == ("accounts", f"{DASHBOARD}/iqf")
    assert dict(conn.execute("SELECT tipo, titulo FROM problema WHERE origem = 'iqd' AND exemplo = 0").fetchall()) == {
        "iqf_abaixo_meta": "IQF abaixo da meta de 95% na família accounts"}  # #34

    # Do ecossistema, só os agregados; da instituição de fora do conglomerado, nada no IQF.
    assert [r[0] for r in conn.execute("SELECT DISTINCT instituicao FROM iqd_mensal")] == [CONGLOMERADO]
    assert conn.execute("SELECT instituicoes, conformes, mediana FROM iqd_ecossistema WHERE mes = '2026-08'"
                        ).fetchone()[:] == (5, 3, 97.0)
    assert conn.execute("SELECT count(*), count(DISTINCT instituicao) FROM iqd_familia").fetchone()[:] == (10, 1)

    # O painel avança um mês, com tudo conforme: agosto sai da janela e é resolvido; o histórico fica.
    novo = {**GRUPO, "2026-11": 0.99}
    painel(conn, dados, visuais(iqd=csv_iqd(novo), iqf=csv_iqf(*FAMILIAS, ("2026-11", "accounts", 0.99))), nome=NOME)
    rodar(conn, iqd(config, dados), agora=T0 + timedelta(days=30))
    assert abertos_por_escopo(conn) == {}
    assert conn.execute("SELECT count(*) FROM iqd_mensal").fetchone()[0] == 6
    assert not problemas_abertos(conn, "iqd")


def test_iqd_abaixo_da_meta_em_varios_meses_nao_gera_incidente(conn, config, dados):
    grupo = {**GRUPO, "2026-09": 0.92}
    painel(conn, dados, visuais(iqd=csv_iqd(grupo)), nome=NOME)
    rodar(conn, iqd(config, dados))
    assert [i["tipo"] for i in abertos(conn, "iqd")] == ["iqf_abaixo_meta"]
    assert conn.execute("SELECT count(*) FROM iqd_mensal WHERE conforme = 0").fetchone()[0] >= 2   # o dado segue lido


def test_completude_aderencia_e_observacoes_do_iqd(conn, config, dados):
    painel(conn, dados, visuais(), nome=NOME)
    rodar(conn, iqd(config, dados))
    linha = metrica(conn, "iqd")
    assert (linha["completude_numerador"], linha["completude_denominador"]) == (4, 4)
    # Famílias e meses de 08 a 10/2026: 6 avaliações, e a accounts de agosto não conforme.
    assert (linha["aderencia_tipo"], linha["aderencia"]) == ("calculada", 5 / 6)
    info = detalhes(conn)
    assert info["lacunas"] == [] and info["avisos"] == []
    assert info["iqf"] == {"de": "2026-08", "ate": "2026-10", "avaliadas": 6, "conformes": 5, "meta": 95.0}
    assert info["observacoes"][:4] == [
        "IQD de 10/2026: 97%, conforme; 3º de 5 instituições (mediana do ecossistema 97%, 4 conformes)",
        "IQD de 09/2026: 99%, conforme; 1º de 5 instituições (mediana do ecossistema 98%, 4 conformes)",
        "IQD de 08/2026: 93%, não conforme; 4º de 5 instituições (mediana do ecossistema 97%, 3 conformes)",
        "IQF: 5 de 6 avaliações (família e mês) conformes, de 08/2026 a 10/2026",
    ]
    assert ("Enquadramento do conglomerado: 08/2026 não conforme (93%), 09/2026 conforme (99%), "
            "10/2026 conforme (97%)") in info["observacoes"]
    assert "3 meses do enquadramento do conglomerado conferem com o IQD por instituição" in info["observacoes"]
    assert [m["mes"] for m in info["iqd_meses"]] == ["2026-10", "2026-09", "2026-08"]


def test_enquadramento_do_conglomerado_que_diverge_vira_aviso(conn, config, dados):
    oficial = csv_oficial(("2026-08", 0.96, "CONFORME"), ("2026-09", 0.99, "CONFORME"), ("2026-05", 0.99, "CONFORME"))
    painel(conn, dados, visuais(oficial=oficial), nome=NOME)
    rodar(conn, iqd(config, dados))
    info = detalhes(conn)
    assert info["avisos"] == [
        "1 mês do enquadramento do conglomerado diverge do IQD por instituição",
        "IQD de 08/2026: 96%, conforme no enquadramento do conglomerado e 93%, não conforme no IQD por instituição",
    ]
    assert (info["oficial_conferidos"], info["oficial_divergentes"], info["oficial_sem_comparacao"]) == (1, 1, 1)


def test_tickets_do_painel_conferidos_com_o_service_desk_sem_dado_pessoal(conn, config, dados):
    tickets = csv_tickets(
        (1001, "ATENDIMENTO ENCERRADO", "2026-09-01", "2026-09-10"),     # encerrado nos dois
        (1002, "ENCAMINHADO N2 ATENDIMENTO", "2026-09-02", ""),          # o painel ainda não viu o encerramento
        (1003, "ATENDIMENTO ENCERRADO", "2026-09-03", "2026-09-12"),     # encerrado no painel, aberto no SD
        (1004, "ATENDIMENTO ENCERRADO", "2026-09-04", "2026-09-05"),     # o SD não devolve mais
    )
    painel(conn, dados, visuais(tickets=tickets), nome=NOME)
    chamado(conn, 1001, MQD, status="Encerrado", encerrado_em="2026-09-10T12:00:00Z")
    chamado(conn, 1002, MQD, status="Encerrado", encerrado_em="2026-09-20T12:00:00Z")
    chamado(conn, 1003, MQD, status="Em atendimento")
    chamado(conn, 1005, MQD, status="Em atendimento")                    # aberto, no período do painel
    chamado(conn, 1006, ("Notificação", "Motor de Qualidade de Dados"), status="Em atendimento")   # anterior
    chamado(conn, 1007, ("Conformidade", "Ferramenta de Validação em Produção"), status="Em atendimento")
    for numero, aberto_em in ((1005, "2026-10-01T10:00:00Z"), (1006, "2026-08-01T10:00:00Z"),
                              (1007, "2026-10-01T10:00:00Z")):
        conn.execute("UPDATE chamado SET aberto_em = ? WHERE id = ?", (aberto_em, numero))
    conn.commit()
    rodar(conn, iqd(config, dados))

    info = detalhes(conn)
    assert info["tickets"] == {"painel": 4, "abertos": 1, "de": "2026-09-01", "ate": "2026-09-04",
                               "sla": {"Fora do SLA": 2, "Dentro do SLA": 2}, "conferem": 1, "atrasados_no_painel": 1,
                               "divergentes": 1, "fora_do_service_desk": 1, "faltam_no_painel": 1}
    assert info["avisos"] == [
        "1 ticket encerrado no painel segue aberto no Service Desk",
        "Ticket #1003: ATENDIMENTO ENCERRADO no painel e Em atendimento no Service Desk",
        "1 chamado aberto do MQD no Service Desk não aparece no painel: #1005",
    ]
    for texto in (
        "Tickets do MQD no painel: 4 de 01/09/2026 a 04/09/2026, 1 aberto; SLA: Dentro do SLA 2, Fora do SLA 2",
        "1 ticket confere com o Service Desk",
        "1 ticket aberto no painel já está encerrado no Service Desk: o painel atualiza depois, e vale o Service Desk",
        "1 ticket do painel não está entre os chamados lidos do Service Desk, que não devolve os encerrados",
        "1 chamado aberto do MQD no Service Desk é anterior ao período do painel",
    ):
        assert texto in info["observacoes"]
    # Nome, usuário, título, descrição e solução do ticket não chegam ao banco.
    banco = "\n".join(conn.iterdump())
    assert PESSOA not in banco and "pessoa.ficticia" not in banco and SIGILO not in banco
    assert conn.execute("SELECT numero, status, aberto, encerrado_em FROM iqd_ticket WHERE numero = 1002"
                        ).fetchone()[:] == (1002, "ENCAMINHADO N2 ATENDIMENTO", 1, None)


def test_painel_que_nao_da_para_ler_fica_nas_lacunas_e_mantem_os_incidentes(conn, config, dados):
    rodar(conn, iqd(config, dados))
    info = detalhes(conn)
    assert info["lacunas"][0] == (f'Painel do QuickSight, IQD por instituição: o dashboard "{NOME}" ainda não '
                                  "apareceu na lista do QuickSight")
    assert len(info["lacunas"]) == 4
    assert (metrica(conn, "iqd")["completude_numerador"], metrica(conn, "iqd")["aderencia_tipo"]) == (0, "contagem")

    # O conglomerado não aparece no IQD: sem ele, o IQF também não sabe quais instituições ler.
    painel(conn, dados, visuais(iqd=csv_iqd({}, {"2026-10": (0.99, 0.98, 0.90, 0.97)})), nome=NOME)
    rodar(conn, iqd(config, dados), agora=T0 + timedelta(hours=1))
    assert detalhes(conn)["lacunas"] == [
        f'Painel do QuickSight, IQD por instituição: o conglomerado "{CONGLOMERADO}" não aparece no IQD por '
        "instituição",
        "Painel do QuickSight, IQF por família de APIs: sem o IQD por instituição lido, não dá para saber as "
        "instituições do conglomerado",
    ]
    assert not abertos(conn, "iqd")

    painel(conn, dados, visuais(), nome=NOME, ingestao=0)
    rodar(conn, iqd(config, dados), agora=T0 + timedelta(hours=2))
    assert len(abertos(conn, "iqd")) == 1
    assert detalhes(conn)["avisos"] == ["O painel está com a ingestão desligada na tela Coletas do QuickSight: "
                                        "os dados dele não se atualizam"]

    # Os CSVs somem do disco: cada indicador fica com o erro, e os incidentes ficam como estavam.
    for arquivo in (dados / "quicksight").rglob("*.csv"):
        arquivo.unlink()
    rodar(conn, iqd(config, dados), agora=T0 + timedelta(hours=3))
    assert len(abertos(conn, "iqd")) == 1
    info = detalhes(conn)
    assert len(info["lacunas"]) == 4 and all(t.endswith("ainda não foi exportado pelo QuickSight")
                                             for t in info["lacunas"])
    assert "observacoes" in info and not any(t.startswith("IQD de") for t in info["observacoes"])


def test_migracao_0021_cria_as_tabelas_e_resolve_a_pendencia(tmp_path, monkeypatch):
    from sentinela import banco

    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0021"])
    conexao = banco.criar_banco(tmp_path / "antes.db")
    conexao.execute("INSERT INTO fonte (id, nome) VALUES ('iqd', 'IQD')")
    conexao.execute("INSERT INTO pendencia (codigo, fonte_id, titulo, criada_em) VALUES "
                    "('iqd_origem', 'iqd', 'Origem do IQD', 'x'), ('portal_dados_origem', NULL, 'Portal', 'x')")
    conexao.commit()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0022"])
    assert banco.migrar(conexao) == ["0021_iqd"]
    assert dict(conexao.execute("SELECT codigo, status FROM pendencia").fetchall()) == \
        {"iqd_origem": "resolvida", "portal_dados_origem": "aberta"}
    colunas = {linha[1] for linha in conexao.execute("PRAGMA table_info(iqd_ticket)")}
    assert not colunas & {"titulo", "descricao", "solucao", "requisitante", "usuario"}
    conexao.close()


# --- funcional: o card do IQD sincroniza o coletor real -------------------------

@pytest.mark.funcional
def test_card_do_iqd_sincroniza_o_coletor_real(tmp_path):
    from tests.test_funcional import _porta_livre

    ambiente = {k: v for k, v in os.environ.items() if k != "SENTINELA_SOMENTE_EXEMPLO"}
    ambiente["SENTINELA_DATA"] = str(tmp_path)
    configuracao, trocas = re.subn(r"conglomerado: DREAM BANK S\.A\. *", f"conglomerado: {CONGLOMERADO}   ",
                                   (RAIZ / "config" / "fontes.yaml").read_text(encoding="utf-8"))
    assert trocas == 1
    (tmp_path / "fontes.yaml").write_text(configuracao, encoding="utf-8")
    ambiente["SENTINELA_CONFIG"] = str(tmp_path / "fontes.yaml")
    subprocess.run([sys.executable, "-m", "sentinela.cli", "seed"], cwd=RAIZ, env=ambiente,
                   check=True, capture_output=True)
    conn = criar_banco(tmp_path / "sentinela.db")
    painel(conn, tmp_path, visuais(), nome=NOME)
    conn.close()

    porta = _porta_livre()
    processo = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "sentinela.app:criar_app", "--factory", "--port", str(porta)],
        cwd=RAIZ, env=ambiente, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{porta}"
    try:
        for _ in range(100):
            try:
                if httpx.get(f"{base}/saude").status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.1)
        assert httpx.post(f"{base}/api/sync", params={"fonte": "iqd"}).status_code == 202
        for _ in range(100):
            execucao = httpx.get(f"{base}/api/sync").json()["execucao"]
            if execucao["status"] == "concluida":
                break
            time.sleep(0.1)
        assert [(f["fonte_id"], f["status"]) for f in execucao["fontes"]] == [("iqd", "sucesso")]

        card = next(f for f in httpx.get(f"{base}/api/resumo").json()["fontes"] if f["id"] == "iqd")
        assert (card["ponto_cego"], card["exemplo"], card["sincronizavel"]) == (False, False, True)
        assert (card["completude_numerador"], card["completude_denominador"]) == (4, 4)
        assert (card["aderencia_tipo"], round(card["aderencia"], 4)) == ("calculada", round(5 / 6, 4))
    finally:
        processo.terminate()
        processo.wait(timeout=10)
