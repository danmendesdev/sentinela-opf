"""O histórico dos chamados do Dream Bank no Service Desk (#30), pela tabela de detalhe do painel "Controle de Tickets
do Service Desk (SysAid)" do QuickSight. Massa fictícia: números de chamado, categorias, datas e pessoas inventados."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from sentinela.app import criar_app
from sentinela.banco import criar_banco
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta
from sentinela.nucleo import Deteccao
from sentinela.nucleo.consultas import detalhar_problema
from sentinela.quicksight.leitura import VisualCsv
from sentinela.service_desk.historico import (
    TEXTOS,
    ColetorHistoricoChamados,
    completar_problema,
    ler_chamado,
    numero_do_chamado,
    tabela_de_chamados,
    total_do_painel,
)
from tests.conftest import CONFIG_REPO, RAIZ
from tests.test_mqd_fvp import T0, metrica, rodar
from tests.test_pcm import painel

PAINEL = "Controle de Tickets do Service Desk (SysAid)"
PAINEL_ID = "00000000-0000-4000-8000-0000000000e1"
GERAL = "Visão  GERAL"
ESTOQUE = "Visão ESTOQUE"
GT = "GT - Grupo Tecnico"
MQD = ("Incidentes", "Motor de Qualidade de Dados", "Erro")
FVP = ("Conformidade", "Ferramenta de Validação em Produção", "FVP Manual")
PCM = ("Notificação", "Plataforma de Coleta de Métricas", "Não Envio de Reporte")
JORNADA = ("Erro na Jornada ou Dados", "Dados Cadastrais", "Cadastro")
ROTA_MQD = "Incidentes / Motor de Qualidade de Dados / Erro"
# Campos de pessoa e de texto livre: gravados desde a #54.
TEXTOS_FICTICIOS = ("pessoa.ficticia@exemplo.com.br", "PESSOA FICTICIA SOLICITANTE", "TITULO SIGILOSO FICTICIO",
             "DESCRICAO SIGILOSA FICTICIA", "SOLUCAO SIGILOSA FICTICIA", "ANALISTA FICTICIO", "EQUIPE FICTICIA N2")

# --- massa: as tabelas do painel ------------------------------------------------

CABECALHO = ("SLA ESTIMADO,Status SLA Calculado,Nr. TICKET,Data de solicitação,Status,Usuário Solicitante,"
             "Nome (Requisitante),Equipe de atendimento,Título,Tipo de Registro de Serviço,Descrição,Categoria,"
             "Subcategoria,Categoria de terceiro nível,Prazo de SLA,Data de encerramento,Solução,Qtd Reabertura,"
             "Analista Responsável")


def linha_csv(numero: int | str, categoria: tuple[str, str, str], aberto: str, encerrado: str = "", *,
          status: str = "ATENDIMENTO ENCERRADO", tipo: str = "Incidente", sla: str = "Dentro do SLA",
          reaberturas: int = 0) -> str:
    return ",".join([
        f"ENCERRADO - {sla}" if encerrado else sla.upper(), sla, str(numero), f"{aberto} 00:00:00", status,
        TEXTOS_FICTICIOS[0], TEXTOS_FICTICIOS[1], TEXTOS_FICTICIOS[6], TEXTOS_FICTICIOS[2], tipo, TEXTOS_FICTICIOS[3], *categoria, "2026-12-01 00:00:00",
        f"{encerrado} 00:00:00" if encerrado else "", TEXTOS_FICTICIOS[4], str(reaberturas), TEXTOS_FICTICIOS[5]])


def chamados_do_painel() -> list[str]:
    """12 chamados: 7 abertos e 5 encerrados. A data mais recente (a base do painel) é 10/11/2026."""
    return [
        linha_csv(101, JORNADA, "2024-07-15", "2024-08-01", reaberturas=2),
        linha_csv(102, JORNADA, "2025-01-10", "2025-01-20", status="ENCERRADO PELO REQUISITANTE",
              tipo="Solicitação de Serviço", sla="Fora do SLA"),
        linha_csv(103, MQD, "2026-10-01", status="ENCAMINHADO N2 ATENDIMENTO", sla="NI"),
        linha_csv(104, MQD, "2026-09-01", "2026-09-15", reaberturas=1),
        linha_csv(105, FVP, "2026-10-20", status="EM ATENDIMENTO N2", sla="NI"),
        linha_csv(106, FVP, "2026-10-21", status="EM ANÁLISE N2", sla="NI"),
        linha_csv(107, FVP, "2026-10-22", status="AGUARDANDO IMPLEMENTAÇÃO N2", sla="NI"),
        linha_csv(108, PCM, "2026-10-25", "2026-11-05", tipo="Solicitação de Serviço"),
        linha_csv(111, PCM, "2026-11-10", status="ENCAMINHADO N2 ATENDIMENTO", sla="NI"),
        linha_csv(112, MQD, "2025-03-01", "2025-03-10", sla="Fora do SLA"),
        linha_csv(113, FVP, "2026-10-23", status="EM ATENDIMENTO N2", sla="NI"),
        linha_csv(114, MQD, "2026-10-28", status="EM ANÁLISE N2", sla="NI"),
    ]


def csv_detalhe(linhas: list[str]) -> str:
    return "\n".join([CABECALHO, *linhas]) + "\n"


def csv_por_categoria(total: int = 12) -> str:
    """Contagem distinta por categoria e mês, como o agregado da Visão Geral. Soma `total`."""
    return ("Categoria,Data de solicitação,Nr. TICKET (DISTINCT_COUNT)\n"
            "Conformidade,2026-10-01 00:00:00,4\nIncidentes,2026-09-01 00:00:00,4\n"
            f"Erro na Jornada ou Dados,2024-07-01 00:00:00,2\nNotificação,2026-10-01 00:00:00,{total - 10}\n")


def visuais(detalhe: str | None = None, *, total: int = 12) -> dict[str, tuple[str, str]]:
    return {
        "estoque-detalhe": (ESTOQUE, "SLA ESTIMADO,Nr. TICKET,Data de solicitação,Status,Título,"
                                     "Tipo de Registro de Serviço,Categoria\n"
                                     "NI,901,2026-10-01 00:00:00,EM ANÁLISE N2,TITULO SIGILOSO FICTICIO,Incidente,"
                                     "Incidentes\n"),
        "estoque-categoria": (ESTOQUE, "Categoria,Nr. TICKET (DISTINCT_COUNT)\nIncidentes,90\n"),
        "geral-categoria-mes": (GERAL, csv_por_categoria(total)),
        "geral-categoria-sla": (GERAL, "Categoria,Status SLA,Nr. TICKET (DISTINCT_COUNT)\nConformidade,NI,4\n"
                                      "Incidentes,NI,8\n"),
        "geral-detalhe": (GERAL, detalhe if detalhe is not None else csv_detalhe(chamados_do_painel())),
        "gt-detalhe": (GT, "Status SLA,Nr. TICKET,Status,Título,Data de solicitação,Data de encerramento,Categoria\n"
                           "NI,902,ATENDIMENTO ENCERRADO,TITULO SIGILOSO FICTICIO,2026-10-01 00:00:00,"
                           "2026-10-02 00:00:00,Incidentes\n"),
    }


def montar_painel(conn, dados: Path, mapa: dict[str, tuple[str, str]], **kwargs) -> None:
    painel(conn, dados, mapa, nome=PAINEL, dashboard=PAINEL_ID, **kwargs)


def chamado_api(conn, numero: int, categoria: tuple[str, str, str], *, aberto_em: str, alterado_em: str,
                status: str = "ENCAMINHADO N2 ATENDIMENTO", encerrado_em: str | None = None, visivel: int = 1,
                atualizado_em: str = "2026-11-17T11:00:00Z") -> None:
    """Um chamado como o coletor do Service Desk grava da API (`atualizado_em` é a última sync que o listou)."""
    conn.execute(
        "INSERT INTO chamado (id, titulo, status, tipo, categoria, subcategoria, terceiro_nivel, aberto_em, "
        "alterado_em, encerrado_em, visivel, anexos_lidos, criado_em, atualizado_em) "
        "VALUES (?, 'Chamado fictício', ?, 'Incidente', "
        "?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
        (numero, status, *categoria, aberto_em, alterado_em, encerrado_em, visivel, aberto_em, atualizado_em))


def chamados_da_api(conn) -> None:
    """A base do painel é 10/11/2026; a última sync do Service Desk, 17/11/2026."""
    chamado_api(conn, 103, MQD, aberto_em="2026-10-01T12:00:00Z", alterado_em="2026-10-02T12:00:00Z")
    chamado_api(conn, 104, MQD, aberto_em="2026-09-01T12:00:00Z", alterado_em="2026-09-15T12:00:00Z",
                status="ATENDIMENTO ENCERRADO", encerrado_em="2026-09-15T12:00:00Z", visivel=0,
                atualizado_em="2026-09-20T12:00:00Z")
    # encerrado na API antes da base: o painel devia saber
    chamado_api(conn, 105, FVP, aberto_em="2026-10-20T12:00:00Z", alterado_em="2026-11-01T15:00:00Z",
                status="ATENDIMENTO ENCERRADO", encerrado_em="2026-11-01T15:00:00Z")
    # encerrado na API depois da base: fica para a próxima exportação
    chamado_api(conn, 106, FVP, aberto_em="2026-10-21T12:00:00Z", alterado_em="2026-11-12T15:00:00Z",
                status="ATENDIMENTO ENCERRADO", encerrado_em="2026-11-12T15:00:00Z")
    # 107 e 114, abertos no painel, nunca vieram na API
    chamado_api(conn, 108, PCM, aberto_em="2026-10-25T12:00:00Z", alterado_em="2026-11-02T12:00:00Z",
                status="EM ATENDIMENTO N2")
    chamado_api(conn, 109, PCM, aberto_em="2026-11-01T12:00:00Z", alterado_em="2026-11-01T12:00:00Z")
    chamado_api(conn, 110, PCM, aberto_em="2026-11-11T12:00:00Z", alterado_em="2026-11-11T12:00:00Z")
    chamado_api(conn, 111, PCM, aberto_em="2026-11-10T12:00:00Z", alterado_em="2026-11-10T12:00:00Z")
    # saiu da listagem da API antes da base, ainda aberto no painel
    chamado_api(conn, 113, FVP, aberto_em="2026-10-23T12:00:00Z", alterado_em="2026-10-24T12:00:00Z",
                status="EM ATENDIMENTO N2", visivel=0, atualizado_em="2026-11-03T10:00:00Z")
    conn.commit()


# --- unitários: leitura do CSV ---------------------------------------------------

def _linha_minuscula(texto: str) -> dict[str, str]:
    return dict(zip([c.strip().casefold() for c in CABECALHO.split(",")], texto.split(","), strict=True))


def test_ler_chamado_pega_numero_datas_situacao_sla_reaberturas_e_o_texto_livre():
    encerrado = ler_chamado(_linha_minuscula(linha_csv(101, JORNADA, "2024-07-15", "2024-08-01", reaberturas=2)))
    assert encerrado is not None
    assert (encerrado.numero, encerrado.aberto_em, encerrado.encerrado_em, encerrado.prazo_em) == (
        101, "2024-07-15", "2024-08-01", "2026-12-01")
    assert (encerrado.aberto, encerrado.situacao, encerrado.sla, encerrado.reaberturas) == (
        False, "ATENDIMENTO ENCERRADO", "Dentro do SLA", 2)
    assert (encerrado.categoria, encerrado.subcategoria, encerrado.terceiro_nivel, encerrado.tipo) == (
        *JORNADA, "Incidente")
    usuario, nome, titulo, descricao, solucao, analista, equipe = TEXTOS_FICTICIOS
    # #54: o usuário solicitante vem antes do nome do requisitante; o que o CSV não tem fica nulo
    assert encerrado.textos == (titulo, descricao, solucao, usuario, None, equipe, None, analista, None, None, None)

    aberto = ler_chamado(_linha_minuscula(linha_csv(103, MQD, "2026-10-01", status="ENCAMINHADO N2 ATENDIMENTO")))
    assert aberto is not None and aberto.aberto and aberto.encerrado_em is None
    pelo_status = ler_chamado(_linha_minuscula(linha_csv(102, JORNADA, "2025-01-10",
                                                     status="ENCERRADO PELO REQUISITANTE")))
    assert pelo_status is not None and not pelo_status.aberto  # encerrado pelo status, mesmo sem a data

    assert ler_chamado(_linha_minuscula(linha_csv("", MQD, "2026-10-01"))) is None
    assert ler_chamado(_linha_minuscula(linha_csv(103, MQD, "sem data"))) is None
    sem_coluna_calculada = {"nr. ticket": "7", "data de solicitação": "01/10/2026", "status sla": "Fora do SLA",
                            "status": "EM ANÁLISE N2", "qtd reabertura": ""}
    chamado = ler_chamado(sem_coluna_calculada)
    assert chamado is not None and (chamado.aberto_em, chamado.sla, chamado.reaberturas) == ("2026-10-01",
                                                                                             "Fora do SLA", 0)


def test_numero_do_chamado():
    assert [numero_do_chamado(t) for t in ("101", " 102 ", "103.0", "", "N/A", "10-4", None)] == [
        101, 102, 103, None, None, None, None]


def _visual(id_: str, aba: str, colunas: str, arquivo: Path) -> VisualCsv:
    return VisualCsv(PAINEL_ID, id_, aba, f"Visual {id_}", arquivo,
                     tuple(c.strip().casefold() for c in colunas.split(",")), "2026-11-17T10:00:00Z")


def test_acha_a_tabela_da_visao_geral_e_soma_so_os_agregados_da_mesma_aba(tmp_path):
    lidos = []
    for id_, (aba, texto) in visuais().items():
        arquivo = tmp_path / f"{id_}.csv"
        arquivo.write_text(texto, encoding="utf-8")
        lidos.append(_visual(id_, aba, texto.splitlines()[0], arquivo))
    tabela = tabela_de_chamados(lidos)
    assert tabela is not None and tabela.id == "geral-detalhe"
    assert total_do_painel(lidos, tabela) == 12  # o agregado da aba Estoque (90) não entra
    assert total_do_painel([v for v in lidos if v.aba != GERAL] + [tabela], tabela) is None
    assert tabela_de_chamados([v for v in lidos if v.id != "geral-detalhe"]) is None


def test_parametros_sao_validados(config):
    fonte = config.fontes["historico_chamados"]
    assert ColetorHistoricoChamados("historico_chamados", fonte).parametros.dashboard == PAINEL
    for errado in ({"dashboard": ""}, {"senha": "x"}, {"conglomerados": ["DREAM BANK"]}):
        with pytest.raises(ValidationError):
            ColetorHistoricoChamados("historico_chamados", fonte.model_copy(update={
                "parametros": {**fonte.parametros, **errado}}))


# --- integrados: SQLite e API ---------------------------------------------------

@pytest.fixture
def dados(tmp_path):
    pasta = tmp_path / "dados"
    pasta.mkdir()
    return pasta


def coletor(config, dados) -> ColetorHistoricoChamados:
    return ColetorHistoricoChamados("historico_chamados", config.fontes["historico_chamados"], diretorio=dados)


def detalhes(conn) -> dict:
    return json.loads(metrica(conn, "historico_chamados")["detalhes"])


def test_coletor_grava_o_historico_com_o_texto_livre_e_confere_os_abertos_com_a_api(conn, config, dados):
    montar_painel(conn, dados, visuais())
    chamados_da_api(conn)
    resultado = rodar(conn, coletor(config, dados))
    assert (resultado.itens_novos, resultado.itens_alterados) == (12, 0)

    gravados = {linha["numero"]: dict(linha) for linha in conn.execute("SELECT * FROM chamado_historico")}
    assert set(gravados) == {101, 102, 103, 104, 105, 106, 107, 108, 111, 112, 113, 114}
    assert gravados[101] | {"lido_em": None} == {
        "numero": 101, "tipo": "Incidente", "categoria": "Erro na Jornada ou Dados", "subcategoria": "Dados Cadastrais",
        "terceiro_nivel": "Cadastro", "aberto_em": "2024-07-15", "encerrado_em": "2024-08-01",
        "prazo_em": "2026-12-01", "situacao": "ATENDIMENTO ENCERRADO", "aberto": 0, "sla": "Dentro do SLA",
        "reaberturas": 2, "presente": 1, "lido_em": None,
        "titulo": TEXTOS_FICTICIOS[2], "descricao": TEXTOS_FICTICIOS[3], "solucao": TEXTOS_FICTICIOS[4],
        "solicitante": TEXTOS_FICTICIOS[0], "grupo_requisitante": None, "equipe_atendimento": TEXTOS_FICTICIOS[6],
        "equipe_solucionadora": None, "analista": TEXTOS_FICTICIOS[5], "tipo_erro": None, "api": None,
        "produto": None}
    banco = "\n".join(conn.iterdump())
    assert TEXTOS_FICTICIOS[1] not in banco   # o nome do requisitante só entra sem o usuário solicitante
    estado = conn.execute("SELECT * FROM chamado_historico_painel").fetchone()
    assert (estado["visual_id"], estado["linhas"], estado["total_painel"], estado["base_em"], estado["erro"]) == (
        "geral-detalhe", 12, 12, "2026-11-10", None)
    assert not conn.execute("SELECT count(*) FROM incidente WHERE origem = 'historico_chamados'").fetchone()[0]

    linha = metrica(conn, "historico_chamados")
    assert (linha["completude_numerador"], linha["completude_denominador"]) == (12, 12)
    assert linha["aderencia_tipo"] == "contagem" and linha["aderencia"] is None
    d = detalhes(conn)
    assert d["lacunas"] == []
    assert d["avisos"] == [
        "Chamado #105: aberto no painel e encerrado na API em 01/11/2026",
        "Chamado #107: aberto no painel e ausente da API",
        "Chamado #108: aberto na API e encerrado no painel em 05/11/2026",
        "Chamado #109: aberto na API e ausente do painel",
        "Mais 2 chamados abertos não batem entre o painel e a API do Service Desk",
    ]
    assert d["observacoes"] == [
        "Abertos conferidos com a API do Service Desk: 2 batem nas duas origens, 6 divergem e 2 mudaram ou abriram "
        "depois da base do painel (ficam para a próxima exportação)",
        "12 chamados desde 07/2024: 7 abertos e 5 encerrados",
        "Chamados por categoria, com os encerrados: Conformidade 4 (4 abertos); Incidentes 4 (2 abertos); "
        "Erro na Jornada ou Dados 2; Notificação 2 (1 aberto)",
        "2 chamados reabertos no Service Desk (3 reaberturas)",
        "Base do painel: até 10/11/2026 (exportado em 17/11/2026)",
    ]
    assert d["por_categoria"]["Incidentes"] == {"abertos": 2, "encerrados": 2}
    assert (d["chamados"], d["abertos"], d["encerrados"], d["divergencias"], d["depois_da_base"]) == (12, 7, 5, 6, 2)


def test_historico_so_cresce_e_a_leitura_que_falha_mantem_o_que_ja_foi_lido(conn, config, dados):
    montar_painel(conn, dados, visuais())
    rodar(conn, coletor(config, dados))
    sem_o_101 = [texto for texto in chamados_do_painel() if not texto.split(",")[2] == "101"]
    sem_o_101[1] = linha_csv(103, MQD, "2026-10-01", "2026-11-09")  # o 103 foi encerrado
    montar_painel(conn, dados, visuais(csv_detalhe(sem_o_101), total=11))
    resultado = rodar(conn, coletor(config, dados))
    assert (resultado.itens_novos, resultado.itens_alterados) == (0, 2)
    presentes = dict(conn.execute("SELECT numero, presente FROM chamado_historico WHERE numero IN (101, 103)"))
    assert presentes == {101: 0, 103: 1}
    assert conn.execute("SELECT aberto, encerrado_em FROM chamado_historico WHERE numero = 103").fetchone()[:] == (
        0, "2026-11-09")
    d = detalhes(conn)
    assert d["guardados"] == 1 and d["chamados"] == 11
    assert "1 chamado guardado de leituras anteriores não aparece mais no painel" in d["observacoes"]
    assert "Abertos não conferidos com a API do Service Desk: sem coleta do Service Desk para conferir os abertos" \
        in d["observacoes"]

    conn.execute("DELETE FROM dashboard_visual WHERE dashboard_id = ?", (PAINEL_ID,))
    conn.execute("DELETE FROM dashboard WHERE id = ?", (PAINEL_ID,))
    conn.commit()
    rodar(conn, coletor(config, dados))
    assert conn.execute("SELECT count(*) FROM chamado_historico").fetchone()[0] == 12
    linha = metrica(conn, "historico_chamados")
    assert (linha["completude_numerador"], linha["completude_denominador"]) == (0, 1)
    assert detalhes(conn)["lacunas"] == [f'Painel "{PAINEL}": o dashboard "{PAINEL}" ainda não apareceu na lista do '
                                         "QuickSight"]


def test_csv_cortado_linhas_sem_numero_e_painel_sem_agregado_aparecem_no_card(conn, config, dados):
    montar_painel(conn, dados, visuais(csv_detalhe([*chamados_do_painel(), linha_csv("", MQD, "2026-10-01")]),
                                       total=20))
    rodar(conn, coletor(config, dados))
    linha_metrica = metrica(conn, "historico_chamados")
    assert (linha_metrica["completude_numerador"], linha_metrica["completude_denominador"]) == (12, 20)
    assert detalhes(conn)["lacunas"] == [
        "1 linha da tabela de detalhes sem número de chamado ou data de solicitação",
        "A tabela de detalhes trouxe 12 dos 20 chamados que o painel conta: o CSV pode ter vindo cortado"]

    so_a_tabela = {k: v for k, v in visuais().items() if k == "geral-detalhe"}
    montar_painel(conn, dados, so_a_tabela, ingestao=0)
    rodar(conn, coletor(config, dados))
    d = detalhes(conn)
    assert d["lacunas"] == []
    assert "O painel não trouxe a contagem de chamados por categoria para conferir a tabela de detalhes" \
        in d["observacoes"]
    assert d["avisos"] == [f'O painel "{PAINEL}" está com a ingestão desligada na tela Coletas do QuickSight: os '
                           "dados dele não se atualizam"]


def test_sync_do_service_desk_anterior_a_base_nao_confere_os_abertos(conn, config, dados):
    montar_painel(conn, dados, visuais())
    chamado_api(conn, 105, FVP, aberto_em="2026-10-20T12:00:00Z", alterado_em="2026-11-01T15:00:00Z",
                status="ATENDIMENTO ENCERRADO", encerrado_em="2026-11-01T15:00:00Z",
                atualizado_em="2026-11-10T09:00:00Z")
    conn.commit()
    rodar(conn, coletor(config, dados))
    d = detalhes(conn)
    assert d["avisos"] == []
    assert ("Abertos não conferidos com a API do Service Desk: a última coleta do Service Desk (10/11/2026) não é "
            "posterior à base do painel (10/11/2026); a conferência dos abertos fica para depois") in d["observacoes"]


class ColetorChamadosMqd:
    """Um MQD de mentira: um incidente por chamado, todos no mesmo problema automático."""

    exemplo = False

    def __init__(self, numeros: list[int]) -> None:
        self.fonte_id = "mqd"
        self.numeros = numeros

    def coletar(self, conn, cursor, agora) -> ResultadoColeta:
        return ResultadoColeta(retratos=[(f"mqd:chamado/{n}", [Deteccao(
            origem="mqd", rota="/consents/v3/consents", tipo="erro_de_dado", descricao="Falha fictícia",
            titulo="Erro fictício no consentimento", referencia=f"chamado:{n}", ocorrido_em="2026-10-01")])
            for n in self.numeros])

    def metricas(self, conn, agora) -> MetricasFonte:
        return MetricasFonte.por_razao(1, 1, "contagem")


def problema_mqd(conn) -> int:
    return conn.execute("SELECT id FROM problema WHERE origem = 'mqd' AND exemplo = 0").fetchone()[0]


def test_detalhe_do_problema_ganha_os_chamados_a_categoria_e_os_anteriores_sem_reabrir_nada(conn, config, dados):
    montar_painel(conn, dados, visuais())
    rodar(conn, coletor(config, dados))
    rodar(conn, ColetorChamadosMqd([103, 104]))
    problema_id = problema_mqd(conn)
    antes = dict(conn.execute("SELECT status, reincidencias FROM problema WHERE id = ?", (problema_id,)).fetchone())

    detalhe = detalhar_problema(conn, problema_id)
    completar_problema(conn, detalhe, T0)
    historico = detalhe["historico_chamados"]
    assert [(c["numero"], c["aberto"], c["encerrado_em"], c["reaberturas"], c["no_painel"])
            for c in historico["chamados"]] == [(103, True, None, 0, True), (104, False, "2026-09-15", 1, True)]
    assert {c["titulo"] for c in historico["chamados"]} == {TEXTOS_FICTICIOS[2]}   # #54
    assert (historico["inicio"], historico["reabertos"], historico["reaberturas"]) == ("2026-09-01", 1, 1)
    assert historico["categorias"] == [{
        "rota": ROTA_MQD, "total": 4, "abertos": 2, "encerrados": 2, "recentes": 3, "desde": "2025-03-01",
        "anteriores": 1, "ultimo_anterior_em": "2025-03-10"}]
    assert [(e["tipo"], e.get("dia")) for e in detalhe["linha_do_tempo"]] == [
        ("chamados_anteriores", "2025-03-10"), ("chamado_encerrado", "2026-09-15"), ("problema_criado", None),
        ("incidente_detectado", None), ("incidente_detectado", None)]
    assert detalhe["linha_do_tempo"][0] | {"em": None} == {
        "tipo": "chamados_anteriores", "em": None, "dia": "2025-03-10", "rota": ROTA_MQD, "anteriores": 1,
        "desde": "2025-03-01", "inicio": "2026-09-01"}
    # nada muda no banco: o problema não reabre nem reincide
    assert dict(conn.execute("SELECT status, reincidencias FROM problema WHERE id = ?",
                             (problema_id,)).fetchone()) == antes
    assert not conn.execute("SELECT count(*) FROM evento WHERE alvo_tipo = 'problema' AND alvo_id = ?",
                            (problema_id,)).fetchone()[0]


def test_chamado_ainda_fora_do_painel_vem_da_api_e_problema_sem_chamado_fica_como_esta(conn, config, dados):
    rodar(conn, ColetorChamadosMqd([109]))
    detalhe = detalhar_problema(conn, problema_mqd(conn))
    completar_problema(conn, detalhe, T0)
    assert "historico_chamados" not in detalhe  # sem histórico lido, nada a juntar

    montar_painel(conn, dados, visuais())
    rodar(conn, coletor(config, dados))
    chamado_api(conn, 109, PCM, aberto_em="2026-11-01T12:00:00Z", alterado_em="2026-11-01T12:00:00Z")
    conn.commit()
    detalhe = detalhar_problema(conn, problema_mqd(conn))
    completar_problema(conn, detalhe, T0)
    (chamado,) = detalhe["historico_chamados"]["chamados"]
    assert (chamado["numero"], chamado["no_painel"], chamado["aberto_em"], chamado["aberto"]) == (
        109, False, "2026-11-01", True)
    assert detalhe["historico_chamados"]["categorias"][0]["rota"] == " / ".join(PCM)
    assert [e["tipo"] for e in detalhe["linha_do_tempo"]].count("chamado_encerrado") == 0

    sem_chamado = conn.execute("SELECT id FROM problema WHERE exemplo = 1 LIMIT 1").fetchone()
    if sem_chamado is not None:
        detalhe = detalhar_problema(conn, sem_chamado[0])
        completar_problema(conn, detalhe, T0)
        assert "historico_chamados" not in detalhe


def test_api_mostra_o_card_e_o_historico_no_detalhe_do_problema(conn, config, dados, caminho_db):
    montar_painel(conn, dados, visuais())
    chamados_da_api(conn)
    rodar(conn, coletor(config, dados))
    rodar(conn, ColetorChamadosMqd([103, 104]))
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    card = next(f for f in cliente.get("/api/resumo").json()["fontes"] if f["id"] == "historico_chamados")
    assert card["nome"] == "Histórico de chamados" and card["tipo"] == "interna" and card["exemplo"] is False
    assert (card["completude_numerador"], card["completude_denominador"]) == (12, 12)
    assert card["avisos"][0] == "Chamado #105: aberto no painel e encerrado na API em 01/11/2026"
    resposta = cliente.get(f"/api/problemas/{problema_mqd(conn)}")
    assert resposta.status_code == 200, resposta.text
    corpo = resposta.json()
    assert [c["numero"] for c in corpo["historico_chamados"]["chamados"]] == [103, 104]
    assert [e["tipo"] for e in corpo["linha_do_tempo"]][:2] == ["chamados_anteriores", "chamado_encerrado"]
    assert cliente.get("/api/problemas/999999").status_code == 404


def test_banco_novo_ja_nasce_com_as_tabelas_do_historico(tmp_path: Path):
    conn = criar_banco(tmp_path / "novo.db")
    tabelas = {linha[0] for linha in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"chamado_historico", "chamado_historico_painel"} <= tabelas
    conn.close()


# --- funcional: o card sincroniza com o coletor real ----------------------------

@pytest.mark.funcional
def test_card_do_historico_sincroniza_o_coletor_real_e_o_problema_mostra_os_chamados(tmp_path):
    from tests.test_funcional import _porta_livre

    ambiente = {k: v for k, v in os.environ.items() if k != "SENTINELA_SOMENTE_EXEMPLO"}
    ambiente["SENTINELA_DATA"] = str(tmp_path)
    subprocess.run([sys.executable, "-m", "sentinela.cli", "seed"], cwd=RAIZ, env=ambiente,
                   check=True, capture_output=True)
    conn = criar_banco(tmp_path / "sentinela.db")
    montar_painel(conn, tmp_path, visuais())
    chamados_da_api(conn)
    rodar(conn, ColetorChamadosMqd([103, 104]), agora=datetime.now(UTC))
    problema_id = problema_mqd(conn)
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
        assert httpx.post(f"{base}/api/sync", params={"fonte": "historico_chamados"}).status_code == 202
        for _ in range(100):
            execucao = httpx.get(f"{base}/api/sync").json()["execucao"]
            if execucao["status"] == "concluida":
                break
            time.sleep(0.1)
        assert [(f["fonte_id"], f["status"]) for f in execucao["fontes"]] == [("historico_chamados", "sucesso")]
        card = next(f for f in httpx.get(f"{base}/api/resumo").json()["fontes"] if f["id"] == "historico_chamados")
        assert (card["ponto_cego"], card["exemplo"], card["sincronizavel"]) == (False, False, True)
        assert (card["completude_numerador"], card["completude_denominador"]) == (12, 12)
        assert card["avisos"][-1] == "Mais 2 chamados abertos não batem entre o painel e a API do Service Desk"
        detalhe = httpx.get(f"{base}/api/problemas/{problema_id}").json()
        assert detalhe["historico_chamados"]["categorias"][0]["rota"] == ROTA_MQD
        assert "chamados_anteriores" in [e["tipo"] for e in detalhe["linha_do_tempo"]]
    finally:
        processo.terminate()
        processo.wait(timeout=10)


def test_texto_longo_guarda_as_quebras_de_linha_e_a_coluna_alternativa_vale_sem_a_principal():
    """#54: descrição e solução guardam os parágrafos; o solicitante cai no nome do requisitante sem o usuário."""
    linha = {"nr. ticket": "7", "data de solicitação": "01/10/2026", "status": "EM ANÁLISE N2",
             "título": "  Erro   fictício  ", "descrição": "Primeira  linha\r\n\r\n\r\n\r\nSegunda linha  \r\n",
             "nome (requisitante)": "Pessoa Fictícia", "nome e versão da api": "Contas v2.4.0"}
    chamado = ler_chamado(linha)
    assert chamado is not None
    campos = dict(zip(TEXTOS, chamado.textos, strict=True))
    assert campos["titulo"] == "Erro fictício"
    assert campos["descricao"] == "Primeira linha\n\nSegunda linha"
    assert (campos["solicitante"], campos["api"], campos["solucao"]) == ("Pessoa Fictícia", "Contas v2.4.0", None)
