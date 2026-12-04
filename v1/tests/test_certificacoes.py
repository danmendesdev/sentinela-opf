"""As certificações e as publicações de API do Dream Bank (#44), por certificação e marco, pelo "Painel Geral de
Certificações" do QuickSight. Massa fictícia: conglomerados, marcas, versões, contagens e datas inventados."""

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
from sentinela.certificacoes.coletor import (
    ColetorCertificacoes,
    api_do_titulo,
    frente_da_aba,
    ler_tabela,
    nome_da_publicacao,
    publicacao_do_titulo,
    rotulo,
    separar_coluna,
    situacao_da_conformidade,
    situacao_da_execucao,
    situacao_da_publicacao,
    tabela_de_certificacao,
    vencida,
)
from sentinela.quicksight.leitura import VisualCsv
from tests.conftest import CONFIG_REPO, RAIZ
from tests.test_mqd_fvp import abertos, metrica, rodar
from tests.test_pcm import painel
from tests.test_tela_coletas import conferir_formato_comum

PAINEL = "Painel Geral de Certificações"
PAINEL_ID = "00000000-0000-4000-8000-0000000000c4"
DREAM = "CONGLOMERADO FICTÍCIO DREAM"
OUTRO = "OUTRO CONGLOMERADO FICTÍCIO"
TERCEIRO = "TERCEIRO CONGLOMERADO FICTÍCIO"
ABA_EMP = "Certificação - API de Empréstimos"
ABA_CIBA = "Certificação - CIBA"
ABA_ABERTOS = "Certificação -Todas as APIs Dados Abertos"
ABA_PAG = "Publicação - Pagamentos Automáticos 9.9"
FRENTE_ABERTOS = "Todas as APIs Dados Abertos"

# --- massa: as tabelas do painel ------------------------------------------------

EXEC_EMP = ("STATUS DE EXECUÇÃO POR CERTIFICAÇÃOAPI de Empréstimos v9.1.0",
            "Conglomerado,Testes Necessários,Testes com Sucesso,Testes com Falha,Testes Nunca Executados,"
            "Status M100 (marco),Status M100 (hoje)\n"
            f"{DREAM},8,6,2,0,Não Conforme,Não Conforme\n"
            f"{OUTRO},8,8,0,0,Não Conforme,Conforme\n"
            f"{TERCEIRO},8,0,0,8,N/A,N/A\n")
EXEC_CIBA = ("ACOMPANHAMENTO DE EXECUÇÃO POR CERTIFICAÇÃO",
             "Conglomerado,Qtd Testes Necessarios,Qtd Testes Sucesso,Marco A1 (marco 23/09/2026),"
             "Marco A1 (situação do marco hoje),Marco A2 (marco 10/12/2026),Marco A2 (situação do marco hoje),"
             "Marco A3 (marco 01/03/2027),Marco A3 (situação do marco hoje)\n"
             f"{DREAM},20,18,Não Conforme,Conforme,Não Conforme,Não Conforme,Não Conforme,Não Conforme\n"
             f"{OUTRO},20,20,Conforme,Conforme,Conforme,Conforme,Não Conforme,Não Conforme\n")
PUB_EMP = ("STATUS DE PUBLICAÇÃO DA API v9.1",
           "Marca,Conglomerado,Publicação API v9.1.0,Data /Hora,Conformidade da Publicação\n"
           f"Marca Fictícia Um,{DREAM},Publicado,03/11/2026 18:00,Não Conforme - Antes das 19h\n"
           f"Marca Fictícia Dois,{DREAM},Publicado,04/11/2026 20:00,Conforme\n"
           f"Marca Fictícia Três,{OUTRO},Aguardando publicação,,N/A\n")
PUB_ABERTOS = ("Publicação API Contas v1.1.0",
               "Conglomerado,Contas (Accounts Personal) v1.1.0,Contas (Accounts Business) v1.1.0\n"
               f"{DREAM},Aguardando publicação,N/A\n"
               f"{DREAM},N/A,N/A\n"
               f"{OUTRO},Publicado,Publicado\n")
EXEC_ABERTOS = ("STATUS DE EXECUÇÃO POR CERTIFICAÇÃOAPI Contas v1.1.0",
                "Conglomerado,Contas (personal) v1.1.0 m100 (marco),Contas (personal)  v1.1.0 m100 (hoje),"
                "Contas (business) v1.1.0 m100 (marco),Contas (business) v1.1.0 m100 (hoje)\n"
                f"{DREAM},Conforme,Conforme,N/A,N/A\n"
                f"{OUTRO},Não Conforme,Não Conforme,Conforme,Conforme\n")
SEM_CABECALHO = ("STATUS DE EXECUÇÃO POR CERTIFICAÇÃO (Reexecução)Pix Fictício",
                 f"\n{OUTRO},5,5,Conforme,Conforme\n")
SEM_DREAM = ("STATUS DE EXECUÇÃO POR CERTIFICAÇÃO",
             f"Conglomerado,Status M100 (marco),Status M100 (hoje)\n{OUTRO},Conforme,Conforme\n")
PAG_AUTO = ("ACOMPANHAMENTO PUBLICAÇÃO",
            "Org_Id,Conglomerado,Instituição,Publicação API Family Fictícia,Publicação\n"
            f"00000000-0000-4000-8000-00000000d001,{DREAM},Instituição Fictícia Dream,Publicado,Publicado\n"
            f"00000000-0000-4000-8000-00000000d002,{OUTRO},Outra Instituição Fictícia,Aguardando publicação,"
            "Publicado\n")
KPI = ("Quantidade de Conglomerados que passaram", "Quantidade\n50\n")
ANALITICO = ("Analítico", f"Conglomerado,test_name,Status\n{DREAM},teste-ficticio-1,Não Conforme\n")
INGESTAO = ("Data ingestão de dados", "dt_max_referencia\n2026-11-16 00:00:00\n")


def visuais(**trocas: tuple[str, str] | None) -> dict[str, tuple[str, str, str]]:
    """O painel fictício: id do visual → (aba, título, CSV). Uma troca muda ou tira (None) um visual."""
    base = {
        "exec_emp": (ABA_EMP, *EXEC_EMP), "pub_emp": (ABA_EMP, *PUB_EMP), "ingestao": (ABA_EMP, *INGESTAO),
        "exec_ciba": (ABA_CIBA, *EXEC_CIBA), "kpi": (ABA_CIBA, *KPI),
        "exec_abertos": (ABA_ABERTOS, *EXEC_ABERTOS), "pub_abertos": (ABA_ABERTOS, *PUB_ABERTOS),
        "sem_cabecalho": ("Certificação - Pagamentos V9.9", *SEM_CABECALHO),
        "sem_dream": ("Certificação - PC sem Consignação", *SEM_DREAM),
        "analitico": ("Certificação - FAPI", *ANALITICO),
        "pag_auto": (ABA_PAG, *PAG_AUTO),
    }
    for visual_id, troca in trocas.items():
        if troca is None:
            base.pop(visual_id)
        else:
            base[visual_id] = (base[visual_id][0], *troca)
    return base


def montar_painel(conn, dados: Path, tabelas: dict[str, tuple[str, str, str]]) -> None:
    """O dashboard exportado, com o título de cada visual (o `painel` da PCM só dá 'Visual <id>')."""
    painel(conn, dados, {visual_id: (aba, texto) for visual_id, (aba, _, texto) in tabelas.items()},
           nome=PAINEL, dashboard=PAINEL_ID)
    conn.executemany("UPDATE dashboard_visual SET nome = ? WHERE dashboard_id = ? AND id = ?",
                     [(titulo, PAINEL_ID, visual_id) for visual_id, (_, titulo, _) in tabelas.items()])
    conn.commit()


def visual_csv(tmp_path: Path, aba: str, titulo: str, texto: str, visual_id: str = "v") -> VisualCsv:
    arquivo = tmp_path / f"{visual_id}.csv"
    arquivo.write_text(texto, encoding="utf-8")
    primeira = texto.splitlines()[0] if texto else ""
    colunas = tuple(c.strip().casefold() for c in primeira.split(",")) if primeira else ()
    return VisualCsv(PAINEL_ID, visual_id, aba, titulo, arquivo, colunas, None)


CONGLOMERADOS = frozenset({"conglomerado ficticio dream"})


# --- unitários ------------------------------------------------------------------

def test_separar_coluna_acha_o_papel_o_marco_e_a_data_em_todas_as_grafias():
    assert separar_coluna("Status M100 (marco)") == ("marco", "", "M.100", None)
    assert separar_coluna("status m100(hoje)") == ("hoje", "", "M.100", None)
    assert separar_coluna("statua m.100 (marco)") == ("marco", "", "M.100", None)
    assert separar_coluna("Status M.A (hoje)") == ("hoje", "", "M.A", None)
    assert separar_coluna("Marco A1 (marco 23/09/2026)") == ("marco", "", "A1", "2026-09-23")
    assert separar_coluna("Marco A1 (situação do marco hoje)") == ("hoje", "", "A1", None)
    assert separar_coluna("M.100 FAPI (marco 30/10/2026)") == ("marco", "FAPI", "M.100", "2026-10-30")
    assert separar_coluna("Contas v2.5.0-beta.2 M.50 - hoje") == ("hoje", "Contas v2.5.0-beta.2", "M.50", None)
    assert separar_coluna("Cartões de Crédito (personal) v1.1.0  m100 (hoje)") == (
        "hoje", "Cartões de Crédito (personal) v1.1.0", "M.100", None)
    assert separar_coluna("API Renda Fixa Bancária v1.1.0  (marco)") == (
        "marco", "API Renda Fixa Bancária v1.1.0", None, None)
    assert separar_coluna("Publicação API v2.6.0") is None
    assert separar_coluna("Conglomerado") is None


def test_nomes_da_frente_da_api_e_da_publicacao():
    assert frente_da_aba("Certificação - API de Empréstimos") == "API de Empréstimos"
    assert frente_da_aba("Certificação -Todas as APIs Dados Abertos") == FRENTE_ABERTOS
    assert frente_da_aba("Publicação - Pagamentos Automáticos 9.9") == "Pagamentos Automáticos 9.9"
    assert api_do_titulo("STATUS DE EXECUÇÃO POR CERTIFICAÇÃOAPI de Empréstimos v9.1.0") == "API de Empréstimos v9.1.0"
    assert api_do_titulo("ACOMPANHAMENTO DE EXECUÇÃO POR CERTIFICAÇÃOAvaliação dos módulos") is None
    assert api_do_titulo("STATUS DE EXECUÇÃO POR CERTIFICAÇÃO") is None
    assert publicacao_do_titulo("STATUS DE PUBLICAÇÃO DA API Dados Cadastrais") == "Dados Cadastrais"
    assert publicacao_do_titulo("Publicação API Câmbio v1.1.0") == "Câmbio v1.1.0"
    assert publicacao_do_titulo("STATUS DE PUBLICAÇÃO DA API") == ""
    assert publicacao_do_titulo("ACOMPANHAMENTO PUBLICAÇÃO") == ""
    assert nome_da_publicacao("Publicação API v2.6.0") == "v2.6.0"
    assert nome_da_publicacao("Publicação de Contas v2.5.1 (nova versão)") == "Contas v2.5.1 (nova versão)"
    assert nome_da_publicacao("Publicação API - Câmbio") == "Câmbio"
    assert nome_da_publicacao("Publicação") == ""


def test_rotulo_junta_a_frente_a_certificacao_e_o_marco_sem_repetir():
    assert rotulo("API de Empréstimos", "API de Empréstimos v9.1.0", "M.100") == "API de Empréstimos v9.1.0 · M.100"
    assert rotulo("API de Empréstimos", "v9.1.0") == "API de Empréstimos v9.1.0"
    assert rotulo("CIBA", "CIBA", "A1") == "CIBA · A1"
    assert rotulo("Pagamentos V9.9.0", "V9") == "Pagamentos V9.9.0"
    assert rotulo("Dados Cadastrais e Câmbio", "Dados Cadastrais") == "Dados Cadastrais"
    assert rotulo("Pagamentos Automáticos 9.9", "") == "Pagamentos Automáticos 9.9"
    assert rotulo(FRENTE_ABERTOS, "Contas (personal) v1.1.0", "M.100") == (
        f"{FRENTE_ABERTOS} · Contas (personal) v1.1.0 · M.100")


def test_situacoes_de_execucao_publicacao_e_conformidade():
    assert [situacao_da_execucao(v) for v in ("Conforme", "Não Conforme", "N/A", "", "Em análise")] == [
        "conforme", "nao_conforme", "nao_aplica", "nao_aplica", None]
    assert [situacao_da_publicacao(v) for v in ("Publicado", "Aguardando publicação", "Não publicado", "N/A",
                                                "Talvez")] == ["conforme", "pendente", "pendente", "nao_aplica", None]
    assert [situacao_da_conformidade(v) for v in ("Conforme", "Não Conforme - Antes das 19h", "N/A", "Ok")] == [
        "conforme", "nao_conforme", "nao_aplica", None]


def test_vencida_pela_situacao_tipo_e_data_do_marco():
    base = {"tipo": "execucao", "situacao": "nao_conforme", "marco_data": None}
    assert vencida(base, "2026-11-17")
    assert vencida({**base, "marco_data": "2026-11-17"}, "2026-11-17")
    assert not vencida({**base, "marco_data": "2026-11-18"}, "2026-11-17")
    assert not vencida({**base, "situacao": "conforme"}, "2026-11-17")
    assert vencida({"tipo": "publicacao", "situacao": "pendente", "marco_data": "2027-01-01"}, "2026-11-17")


def test_ler_tabela_de_execucao_pega_o_pior_do_dream_bank_os_testes_e_so_os_totais_do_ecossistema(tmp_path):
    texto = EXEC_EMP[1] + f"{DREAM},8,8,0,0,Conforme,Conforme\n{DREAM},8,7,1,0,Conforme,Em análise\n"
    leitura = ler_tabela(visual_csv(tmp_path, ABA_EMP, EXEC_EMP[0], texto), CONGLOMERADOS)
    assert (leitura.erro, leitura.linhas, leitura.linhas_dream_bank, leitura.nao_entendidas) == (None, 5, 3, 1)
    (c,) = leitura.certificacoes
    assert (c.tipo, c.rotulo, c.situacao, c.situacao_marco, c.situacao_painel) == (
        "execucao", "API de Empréstimos v9.1.0 · M.100", "nao_conforme", "nao_conforme", "Não Conforme")
    assert (c.testes_necessarios, c.testes_sucesso, c.testes_falha, c.testes_nunca) == (16, 14, 2, 0)
    assert (c.linhas, c.linhas_pendentes, c.ecossistema_avaliados, c.ecossistema_conformes) == (2, 1, 2, 1)
    assert "OUTRO" not in json.dumps(c.__dict__, ensure_ascii=False)


def test_ler_tabela_de_publicacao_separa_a_conformidade_e_ignora_marca_e_data(tmp_path):
    leitura = ler_tabela(visual_csv(tmp_path, ABA_EMP, *PUB_EMP), CONGLOMERADOS)
    assert [(c.tipo, c.rotulo, c.situacao, c.linhas, c.linhas_pendentes) for c in leitura.certificacoes] == [
        ("publicacao", "API de Empréstimos v9.1.0", "conforme", 2, 0),
        ("conformidade", "API de Empréstimos v9.1.0", "nao_conforme", 2, 1)]
    assert leitura.certificacoes[1].situacao_painel == "Não Conforme - Antes das 19h"
    abertos_ = ler_tabela(visual_csv(tmp_path, ABA_ABERTOS, *PUB_ABERTOS), CONGLOMERADOS)
    assert [(c.certificacao, c.situacao, c.linhas, c.linhas_pendentes) for c in abertos_.certificacoes] == [
        ("Contas (Accounts Personal) v1.1.0", "pendente", 2, 1),
        ("Contas (Accounts Business) v1.1.0", "nao_aplica", 2, 0)]
    pagamentos = ler_tabela(visual_csv(tmp_path, ABA_PAG, *PAG_AUTO), CONGLOMERADOS)
    assert [c.rotulo for c in pagamentos.certificacoes] == ["Pagamentos Automáticos 9.9 · Family Fictícia",
                                                           "Pagamentos Automáticos 9.9"]


def test_tabelas_que_ficam_de_fora_e_a_sem_cabecalho(tmp_path):
    for aba, titulo, texto in ((ABA_CIBA, *KPI), ("Certificação - FAPI", *ANALITICO), (ABA_EMP, *INGESTAO)):
        leitura = ler_tabela(visual_csv(tmp_path, aba, titulo, texto), CONGLOMERADOS)
        assert (leitura.certificacoes, leitura.linhas, leitura.erro) == ([], 0, None)
    sem = visual_csv(tmp_path, "Certificação - Pagamentos V9.9", *SEM_CABECALHO)
    assert sem.colunas == () and tabela_de_certificacao(sem)
    assert ler_tabela(sem, CONGLOMERADOS).erro == "o CSV veio sem cabeçalho"
    assert not tabela_de_certificacao(visual_csv(tmp_path, ABA_CIBA, "Gráfico qualquer", "\n1\n"))


def test_parametros_sao_validados(config):
    fonte = config.fontes["certificacoes"]
    assert ColetorCertificacoes("certificacoes", fonte).parametros.dias_aviso == 30
    for errado in ({"conglomerados": []}, {"conglomerados": [""]}, {"senha": "x"}, {"dias_aviso": 0},
                   {"dashboard": ""}):
        with pytest.raises(ValidationError):
            ColetorCertificacoes("certificacoes", fonte.model_copy(update={
                "parametros": {**fonte.parametros, **errado}}))


# --- integrados: SQLite e API ---------------------------------------------------

@pytest.fixture
def dados(tmp_path):
    pasta = tmp_path / "dados"
    pasta.mkdir()
    return pasta


def coletor(config, dados) -> ColetorCertificacoes:
    fonte = config.fontes["certificacoes"]
    fonte = fonte.model_copy(update={"parametros": {**fonte.parametros, "conglomerados": [DREAM]}})
    return ColetorCertificacoes("certificacoes", fonte, diretorio=dados)


def detalhes(conn) -> dict:
    return json.loads(metrica(conn, "certificacoes")["detalhes"])


def test_coletor_grava_as_certificacoes_abre_os_incidentes_e_resolve_quando_regulariza(conn, config, dados):
    montar_painel(conn, dados, visuais())
    rodar(conn, coletor(config, dados))

    tipos = {(linha["tipo"], linha["situacao"]): linha["n"] for linha in conn.execute(
        "SELECT tipo, situacao, count(*) AS n FROM certificacao GROUP BY tipo, situacao")}
    assert tipos == {("execucao", "nao_conforme"): 3, ("execucao", "conforme"): 2, ("execucao", "nao_aplica"): 1,
                     ("publicacao", "conforme"): 3, ("publicacao", "pendente"): 1, ("publicacao", "nao_aplica"): 1,
                     ("conformidade", "nao_conforme"): 1}
    incidentes = {(i["tipo"], i["rota"]): i for i in abertos(conn, "certificacoes")}
    assert set(incidentes) == {
        ("certificacao_nao_conforme", "API de Empréstimos v9.1.0 · M.100"),
        ("publicacao_pendente", f"{FRENTE_ABERTOS} · Contas (Accounts Personal) v1.1.0"),
        ("publicacao_nao_conforme", "API de Empréstimos v9.1.0"),
    }
    execucao = incidentes[("certificacao_nao_conforme", "API de Empréstimos v9.1.0 · M.100")]
    assert execucao["item"] == "2.2 I" and execucao["evidencia_tipo"] == "quicksight"   # #37: os marcos
    assert execucao["titulo"] == "API de Empréstimos v9.1.0 · M.100: 6 de 8 testes com sucesso"
    assert execucao["descricao"] == (
        "Hoje: Não Conforme · no marco: não conforme · 6 de 8 testes com sucesso (2 com falha) · no ecossistema, "
        "1 de 2 conglomerados conformes hoje · aba Certificação - API de Empréstimos do Painel Geral de Certificações")
    pendente = incidentes[("publicacao_pendente", f"{FRENTE_ABERTOS} · Contas (Accounts Personal) v1.1.0")]
    assert pendente["item"] == "2.2 I"
    assert pendente["titulo"].endswith(": Aguardando publicação em 1 de 2 linhas")
    assert incidentes[("publicacao_nao_conforme", "API de Empréstimos v9.1.0")]["item"] == "2.2 I"

    linha = metrica(conn, "certificacoes")
    assert (linha["completude_numerador"], linha["completude_denominador"]) == (7, 8)
    assert linha["aderencia_tipo"] == "calculada" and linha["aderencia"] == pytest.approx(0.5)
    d = detalhes(conn)
    assert d["lacunas"] == ["Certificação - Pagamentos V9.9 · STATUS DE EXECUÇÃO POR CERTIFICAÇÃO (Reexecução)Pix "
                            "Fictício: o CSV veio sem cabeçalho"]
    assert d["avisos"] == ["CIBA · A2: o marco vence em 10/12/2026 (23 dias) e o Dream Bank ainda não está conforme"]
    assert d["observacoes"] == [
        "CIBA · A3: o marco vence em 01/03/2027 (104 dias) e o Dream Bank ainda não está conforme",
        "6 certificações, 5 publicações e 1 conformidade de publicação do Dream Bank: 5 conformes, 5 não conformes "
        "ou pendentes (3 com o marco vencido) e 2 sem aplicação",
        "Conformes só depois do marco: CIBA · A1",
        "O Dream Bank não aparece em 1 tabela: Certificação - PC sem Consignação · STATUS DE EXECUÇÃO POR "
        "CERTIFICAÇÃO",
        "Base do painel (data de ingestão das abas): 16/11/2026",
    ]
    assert (d["vencidas"], d["a_vencer"]) == (3, 2)
    # Do ecossistema, só os totais: nenhum outro conglomerado, marca ou instituição no banco.
    for tabela in ("certificacao", "certificacao_tabela", "certificacao_painel", "incidente", "problema"):
        texto = json.dumps([dict(r) for r in conn.execute(f"SELECT * FROM {tabela}")], ensure_ascii=False)
        assert not any(nome in texto for nome in (OUTRO, TERCEIRO, "Marca Fictícia", "Instituição Fictícia",
                                                   "00000000d00"))

    # O Dream Bank regulariza a execução, e a tabela de publicação dos dados abertos sai do painel.
    regularizado = EXEC_EMP[1].replace(f"{DREAM},8,6,2,0,Não Conforme,Não Conforme",
                                       f"{DREAM},8,8,0,0,Não Conforme,Conforme")
    montar_painel(conn, dados, visuais(exec_emp=(EXEC_EMP[0], regularizado), pub_abertos=None))
    rodar(conn, coletor(config, dados))
    assert {(i["tipo"], i["rota"]) for i in abertos(conn, "certificacoes")} == {
        ("publicacao_nao_conforme", "API de Empréstimos v9.1.0")}
    assert conn.execute("SELECT count(*) FROM certificacao_tabela WHERE visual_id = 'pub_abertos'").fetchone()[0] == 0
    assert "API de Empréstimos v9.1.0 · M.100" in detalhes(conn)["observacoes"][2]


def test_leitura_que_falha_guarda_o_erro_e_nao_mexe_nas_certificacoes_nem_nos_incidentes(conn, config, dados):
    rodar(conn, coletor(config, dados))
    assert detalhes(conn)["lacunas"] == [f'Painel "{PAINEL}": o dashboard "{PAINEL}" ainda não apareceu na lista do '
                                         "QuickSight"]
    assert metrica(conn, "certificacoes")["completude"] == 0

    montar_painel(conn, dados, visuais())
    rodar(conn, coletor(config, dados))
    antes = conn.execute("SELECT count(*) FROM certificacao").fetchone()[0]
    for arquivo in (dados / "quicksight").rglob("*.csv"):
        arquivo.unlink()                                  # o painel aparece, mas sem nenhum CSV exportado
    rodar(conn, coletor(config, dados))
    assert detalhes(conn)["lacunas"][0] == (f'Painel "{PAINEL}": o dashboard "{PAINEL}" ainda não foi exportado pelo '
                                            "QuickSight")
    assert metrica(conn, "certificacoes")["completude"] == 0
    assert conn.execute("SELECT count(*) FROM certificacao").fetchone()[0] == antes == 12
    assert len(abertos(conn, "certificacoes")) == 3


def test_tabela_sem_cabecalho_mantem_a_leitura_e_os_incidentes_de_antes(conn, config, dados):
    montar_painel(conn, dados, visuais())
    rodar(conn, coletor(config, dados))
    montar_painel(conn, dados, visuais(exec_emp=(EXEC_EMP[0], "\n" + EXEC_EMP[1].split("\n", 1)[1])))
    rodar(conn, coletor(config, dados))
    assert ("certificacao_nao_conforme", "API de Empréstimos v9.1.0 · M.100") in {
        (i["tipo"], i["rota"]) for i in abertos(conn, "certificacoes")}
    assert conn.execute("SELECT count(*) FROM certificacao WHERE visual_id = 'exec_emp'").fetchone()[0] == 1
    assert len(detalhes(conn)["lacunas"]) == 2
    assert metrica(conn, "certificacoes")["completude_numerador"] == 6


def test_api_mostra_o_card_das_certificacoes(conn, config, dados, caminho_db):
    montar_painel(conn, dados, visuais())
    rodar(conn, coletor(config, dados))
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    card = next(f for f in cliente.get("/api/resumo").json()["fontes"] if f["id"] == "certificacoes")
    assert card["nome"] == "Certificações e publicações de APIs" and card["exemplo"] is False
    assert (card["completude_numerador"], card["completude_denominador"]) == (7, 8)
    assert card["problemas_abertos"] == 3
    assert card["avisos"][0].startswith("CIBA · A2: o marco vence em 10/12/2026")
    resposta = cliente.get("/api/incidentes", params={"origem": "certificacoes", "limite": 50})
    assert resposta.status_code == 200, resposta.text
    assert {i["item"] for i in resposta.json()["incidentes"]} == {"2.2 I"}


def _indicadores(visao: dict) -> dict:
    return {i["rotulo"]: (i["valor"], i["nota"], i["alerta"]) for i in visao["indicadores"]}


def test_visao_da_tela_coletas_conta_pelo_criterio_dos_incidentes(conn, config):
    """#48, unitário: as linhas das tabelas direto no banco. A certificação conta pelo dia em que foi lida, como o
    retrato que abriu o incidente; o marco que vence depois da leitura só conta na próxima."""
    lido = "2026-11-17T12:00:00Z"
    agora = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)
    conn.execute("INSERT INTO certificacao_painel (id, dashboard_id, erro, lido_em) VALUES (1, NULL, NULL, ?)",
                 (lido,))
    conn.executemany(
        "INSERT INTO certificacao_tabela (visual_id, aba, tabela, linhas, linhas_dream_bank, certificacoes, "
        "nao_entendidas, erro, referencia_em, exportado_em, lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [("t1", ABA_EMP, "Tabela fictícia um", 3, 1, 3, 0, None, "2026-11-16", lido, lido),
         ("t2", ABA_CIBA, "Tabela fictícia dois", 0, 0, 1, 0, "o CSV veio sem cabeçalho", None, lido, lido),
         ("t3", ABA_PAG, "Tabela fictícia três", 2, 1, 1, 1, None, None, lido, lido)])
    conn.executemany(
        "INSERT INTO certificacao (visual_id, aba, frente, tipo, certificacao, marco, marco_data, situacao, "
        "situacao_marco, situacao_painel, testes_necessarios, testes_sucesso, testes_falha, testes_nunca, linhas, "
        "linhas_pendentes, ecossistema_avaliados, ecossistema_conformes, lido_em) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [("t1", ABA_EMP, "API Fictícia", "execucao", "v9.0", "M.100", None, "nao_conforme", "nao_conforme",
          "Não Conforme", 8, 6, 2, 0, 1, 1, 4, 3, lido),
         ("t1", ABA_EMP, "API Fictícia", "execucao", "v9.0", "A2", "2026-11-18", "nao_conforme", "nao_conforme",
          "Não Conforme", None, None, None, None, 1, 1, 4, 1, lido),     # vence depois da leitura
         ("t1", ABA_EMP, "API Fictícia", "conformidade", "v9.0", None, None, "conforme", None, "Conforme", None,
          None, None, None, 1, 0, 4, 4, lido),
         ("t2", ABA_CIBA, "CIBA", "execucao", "CIBA", "A1", "2026-10-01", "nao_conforme", "nao_conforme",
          "Não Conforme", None, None, None, None, 1, 1, 2, 1, "2026-11-10T12:00:00Z"),   # da leitura anterior
         ("t3", ABA_PAG, "Pagamentos Fictícios", "publicacao", "Family", None, None, "pendente", None,
          "Aguardando publicação", None, None, None, None, 2, 1, 5, 2, lido)])
    conn.commit()
    c = ColetorCertificacoes("certificacoes", config.fontes["certificacoes"])
    visao = c.visao_operacional(conn, agora)
    conferir_formato_comum(visao)
    assert visao["detalhe"] is True and visao["rotulo_item"] == "Tabela"
    assert [(i["id"], i["situacao"]) for i in visao["itens"]] == [("t2", "erro"), ("t3", "ressalva"), ("t1", "lido")]
    por_id = {i["id"]: i for i in visao["itens"]}
    assert por_id["t2"]["erro"] == "o CSV veio sem cabeçalho"
    assert (por_id["t1"]["linhas_dream_bank"], por_id["t1"]["certificacoes"], por_id["t1"]["pendentes"],
            por_id["t1"]["periodo"]) == (1, 3, 1, "16/11/2026")
    indicadores = _indicadores(visao)
    assert indicadores["Certificações do Dream Bank"] == (5, "1 de 5 conformes hoje", False)
    assert indicadores["Execuções não conformes"] == (2, "depois do marco; mais 1 com o marco a vencer", True)
    assert indicadores["Publicações pendentes ou fora da regra"] == (1, None, True)
    assert indicadores["Lidos"][0] == "2 de 3"
    (painel_lido,) = visao["tabelas"]
    assert [(linha["id"], linha["situacao"]) for linha in painel_lido["linhas"]] == [("painel", "lido")]
    assert visao["observacao"] is None

    detalhe = c.item_operacional(conn, "t1", agora)
    assert detalhe["ficha"] == [{"rotulo": "Base da aba até", "valor": "2026-11-16", "tipo": "data"}]
    (certificacoes,) = detalhe["tabelas"]
    assert [(linha["nome"], linha["tipo"], linha["situacao_marco"], linha["situacao"], linha["incidente"],
             linha["ecossistema"]) for linha in certificacoes["linhas"]] == [
        ("API Fictícia v9.0 · M.100", "Execução", "nao_conforme", "nao_conforme", "Sim", "3 de 4"),
        ("API Fictícia v9.0 · A2", "Execução", "nao_conforme", "nao_conforme", None, "1 de 4"),
        ("API Fictícia v9.0", "Conformidade da publicação", None, "conforme", None, "4 de 4")]
    primeira = certificacoes["linhas"][0]
    assert (primeira["testes_necessarios"], primeira["testes_sucesso"], primeira["testes_falha"],
            primeira["testes_nunca"], primeira["linhas"]) == (8, 6, 2, 0, "1 de 1 pendentes")
    assert c.item_operacional(conn, "painel", agora) is None

    conn.execute("UPDATE certificacao_painel SET erro = 'o dashboard ainda não foi exportado'")
    visao = c.visao_operacional(conn, agora)
    assert visao["tabelas"][0]["linhas"][0]["situacao"] == "erro"
    assert visao["observacao"] == ("A última leitura do painel falhou (o dashboard ainda não foi exportado): as "
                                   "tabelas mostram a leitura anterior.")


def test_tela_coletas_lista_as_tabelas_e_os_indicadores_batem_com_os_incidentes(conn, config, dados, caminho_db,
                                                                                monkeypatch):
    """#48, integrado: o coletor de verdade lê o painel fictício, e a API da tela Coletas mostra as tabelas."""
    montar_painel(conn, dados, visuais())
    rodar(conn, coletor(config, dados))
    monkeypatch.delenv("SENTINELA_SOMENTE_EXEMPLO")
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    resposta = cliente.get("/api/coletas/certificacoes")
    assert resposta.status_code == 200, resposta.text
    visao = resposta.json()
    assert visao["detalhe"] is True
    tabelas = {linha[0] for linha in conn.execute("SELECT visual_id FROM certificacao_tabela")}
    assert {i["id"] for i in visao["itens"]} == tabelas and len(tabelas) == 8
    assert visao["itens"][0]["id"] == "sem_cabecalho" and visao["itens"][0]["erro"] == "o CSV veio sem cabeçalho"
    incidentes = [i["tipo"] for i in abertos(conn, "certificacoes")]
    indicadores = _indicadores(visao)
    assert indicadores["Execuções não conformes"][0] == incidentes.count("certificacao_nao_conforme") == 1
    assert indicadores["Publicações pendentes ou fora da regra"][0] == (
        incidentes.count("publicacao_pendente") + incidentes.count("publicacao_nao_conforme")) == 2
    assert indicadores["Certificações do Dream Bank"][0] == 12
    assert sum(i["pendentes"] for i in visao["itens"]) == len(incidentes)

    item = cliente.get("/api/coletas/certificacoes/exec_ciba")
    assert item.status_code == 200, item.text
    linhas = item.json()["tabelas"][0]["linhas"]
    assert [(linha["nome"], linha["situacao_marco"], linha["situacao"], linha["marco_data"]) for linha in linhas] == [
        ("CIBA · A1", "nao_conforme", "conforme", "2026-09-23"),
        ("CIBA · A2", "nao_conforme", "nao_conforme", "2026-12-10"),
        ("CIBA · A3", "nao_conforme", "nao_conforme", "2027-03-01")]
    emprestimos = cliente.get("/api/coletas/certificacoes/exec_emp").json()["tabelas"][0]["linhas"]
    assert [(linha["testes_sucesso"], linha["testes_necessarios"], linha["incidente"], linha["ecossistema"])
            for linha in emprestimos] == [(6, 8, "Sim", "1 de 2")]
    assert cliente.get("/api/coletas/certificacoes/inexistente").status_code == 404
    # Do ecossistema, só os totais: nenhum outro conglomerado, marca ou instituição na tela.
    texto = json.dumps([visao, *(cliente.get(f"/api/coletas/certificacoes/{t}").json() for t in tabelas)],
                       ensure_ascii=False)
    assert not any(nome in texto for nome in (OUTRO, TERCEIRO, "Marca Fictícia", "Instituição Fictícia",
                                               "00000000d00"))


def test_banco_novo_ja_nasce_com_as_tabelas_das_certificacoes(tmp_path: Path):
    conn = criar_banco(tmp_path / "novo.db")
    tabelas = {linha[0] for linha in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"certificacao", "certificacao_tabela", "certificacao_painel"} <= tabelas
    conn.close()


# --- funcional: o card sincroniza com o coletor real ----------------------------

@pytest.mark.funcional
def test_card_das_certificacoes_sincroniza_o_coletor_real(tmp_path):
    from tests.test_funcional import _porta_livre

    ambiente = {k: v for k, v in os.environ.items() if k != "SENTINELA_SOMENTE_EXEMPLO"}
    ambiente["SENTINELA_DATA"] = str(tmp_path)
    subprocess.run([sys.executable, "-m", "sentinela.cli", "seed"], cwd=RAIZ, env=ambiente,
                   check=True, capture_output=True)
    conn = criar_banco(tmp_path / "sentinela.db")
    # A config do repositório tem o conglomerado fictício DREAM BANK; os marcos a vencer ficam longe do relógio.
    def ajustar(texto: str) -> str:
        return texto.replace(DREAM, "DREAM BANK").replace("/2026)", "/2099)").replace("/2027)", "/2099)")

    montar_painel(conn, tmp_path, {visual_id: (aba, titulo, ajustar(texto))
                                   for visual_id, (aba, titulo, texto) in visuais().items()})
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
        assert httpx.post(f"{base}/api/sync", params={"fonte": "certificacoes"}).status_code == 202
        for _ in range(100):
            execucao = httpx.get(f"{base}/api/sync").json()["execucao"]
            if execucao["status"] == "concluida":
                break
            time.sleep(0.1)
        assert [(f["fonte_id"], f["status"]) for f in execucao["fontes"]] == [("certificacoes", "sucesso")]
        card = next(f for f in httpx.get(f"{base}/api/resumo").json()["fontes"] if f["id"] == "certificacoes")
        assert (card["ponto_cego"], card["exemplo"], card["sincronizavel"]) == (False, False, True)
        assert (card["completude_numerador"], card["completude_denominador"]) == (7, 8)
        assert card["aderencia_tipo"] == "calculada" and card["aderencia"] == pytest.approx(0.5)
        assert card["problemas_abertos"] == 3
        # #48: a seção da tela Coletas lista as tabelas lidas, e o detalhe de uma abre.
        secao = httpx.get(f"{base}/api/coletas/certificacoes").json()
        assert secao["detalhe"] is True and len(secao["itens"]) == 8
        detalhe = httpx.get(f"{base}/api/coletas/certificacoes/exec_emp")
        assert detalhe.status_code == 200 and detalhe.json()["tabelas"][0]["linhas"]
    finally:
        processo.terminate()
        processo.wait(timeout=10)
