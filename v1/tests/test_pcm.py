"""#12: PCM pelo painel do QuickSight e pelos chamados do Service Desk, com massa fictícia.

A massa imita as colunas conferidas em 17/11/2026 no painel "Monitoramento Operacional PCM" e nos CSVs
anexados aos chamados da PCM. Participantes, ids, rotas e percentuais são inventados.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from sentinela.banco import criar_banco
from sentinela.config import FonteConfig
from sentinela.pcm.coletor import (
    PAINEL,
    ColetorPcm,
    data_iso,
    ler_csv_pcm,
    ler_painel,
    numero,
    sla_do_titulo,
)
from sentinela.quicksight.leitura import ErroPainel, VisualCsv, achar_visual, visuais_exportados
from sentinela.service_desk.mqd_fvp import ErroLeitura
from tests.conftest import RAIZ
from tests.test_mqd_fvp import T0, abertos, anexar, chamado, metrica, problemas_abertos, rodar

DASHBOARD = "00000000-0000-4000-8000-0000000000aa"
NOME_PAINEL = "Monitoramento Operacional PCM"
NOTIFICACAO = ("Notificação", "Plataforma de Coleta de Métricas", "Não envio de reporte")
INCIDENTE = ("Incidentes", "Plataforma de Coleta de Métricas", "Erros de desconformidade")
PAGAMENTO = "/open-banking/payments/v4/pix/payments/{paymentId}"
CONSENTIMENTO = "/open-banking/automatic-payments/v2/recurring-consents/{recurringConsentId}"
ROTA_PAGAMENTO = "GET /payments/v4/pix/payments/{paymentId}"
ROTA_CONSENTIMENTO = "POST /automatic-payments/v2/recurring-consents/{recurringConsentId}"
D1 = PAINEL[0]
D7 = PAINEL[1]


@pytest.fixture
def dados(tmp_path):
    pasta = tmp_path / "dados"
    pasta.mkdir()
    return pasta


# --- massa: painel do QuickSight -------------------------------------------------

def csv_d1(*linhas: tuple[str, str, str, int, int], com_origem: bool = False) -> str:
    """(dia, endpoint, método, esperados, no prazo); o percentual sai de 0 a 100, como no painel."""
    cabecalho = ["Conglomerado", "Reportador", "Data Envio", "endpoint", "httpmethod", "Total Reportes Esperados",
                 "Qtd de Reportes até 8h", "Total Faltantes", "% até 8hs (AVG)" if com_origem else "% até 8hs",
                 "% faltante"]
    corpo = []
    for dia, endpoint, metodo, esperados, no_prazo in linhas:
        pct = round(100 * no_prazo / esperados, 2)
        corpo.append(["Conglomerado Fictício", "Banco Fictício", f"{dia} 00:00:00", endpoint, metodo, str(esperados),
                      str(no_prazo), str(esperados - no_prazo), str(pct), str(round(100 - pct, 2))])
    if com_origem:
        cabecalho.insert(0, "origem")
        corpo = [["Dados de teste", *linha] for linha in corpo]
    return "\n".join(",".join(f'"{c}"' for c in linha) for linha in [cabecalho, *corpo]) + "\n"


def csv_d7(*linhas: tuple[str, str, str, int, int]) -> str:
    """(dia, endpoint, método, no prazo, faltantes); o % SLA sai como fração, como no painel."""
    cabecalho = "Conglomerado,participante,Data Envio,endpoint,httpmethod,% SLA,Qtd Faltantes,Qtd enviada até 7dias"
    corpo = [f"Conglomerado Fictício,Banco Fictício,{dia} 00:00:00,{endpoint},{metodo},"
             f"{no_prazo / (no_prazo + faltantes):.4f},{faltantes},{no_prazo}"
             for dia, endpoint, metodo, no_prazo, faltantes in linhas]
    return "\n".join([cabecalho, *corpo]) + "\n"


def csv_xfapi(dia: str, endpoint: str) -> str:
    """A evidência por x-fapi, que repete as linhas e não pode ser lida como o percentual do dia."""
    return f"Data Envio,endpoint,httpmethod,xfapi faltante,% até 8hs\n{dia} 00:00:00,{endpoint},GET,abc,0\n"


def painel(conn, dados: Path, visuais: dict[str, tuple[str, str]], *, nome: str = NOME_PAINEL,
           ingestao: int = 1, dashboard: str = DASHBOARD) -> None:
    """O dashboard já exportado pelo QuickSight: `visuais` vai do id do visual para (aba, CSV)."""
    pasta = "quicksight/painel" if dashboard == DASHBOARD else f"quicksight/{dashboard}"
    conn.execute(
        "INSERT INTO dashboard (id, nome, url, pasta, visivel, visto_em, exportado_em, ingestao_ativa) "
        "VALUES (?, ?, 'https://exemplo.invalid/d', ?, 1, ?, ?, ?) "
        "ON CONFLICT (id) DO UPDATE SET nome = excluded.nome, ingestao_ativa = excluded.ingestao_ativa",
        (dashboard, nome, pasta, "2026-11-17T10:00:00Z", "2026-11-17T10:00:00Z", ingestao))
    conn.execute("DELETE FROM dashboard_visual WHERE dashboard_id = ?", (dashboard,))
    for ordem, (visual_id, (aba, texto)) in enumerate(visuais.items()):
        arquivo = f"{pasta}/{aba}/{visual_id}/2026-11-17.csv"
        (dados / arquivo).parent.mkdir(parents=True, exist_ok=True)
        (dados / arquivo).write_text(texto, encoding="utf-8")
        conn.execute(
            "INSERT INTO dashboard_visual (dashboard_id, id, aba, aba_ordem, ordem, tipo, nome, situacao, arquivo, "
            "linhas, exportado_em) VALUES (?, ?, ?, 0, ?, 'TABLE', ?, 'exportado', ?, 1, '2026-11-17T10:00:00Z')",
            (dashboard, visual_id, aba, ordem, f"Visual {visual_id}", arquivo))
    conn.commit()


def dias(inicio: str, n: int) -> list[str]:
    return [(date.fromisoformat(inicio) + timedelta(days=i)).isoformat() for i in range(n)]


# --- massa: CSVs dos chamados ----------------------------------------------------

def csv_sla_d7(*linhas: tuple[str, str, str, float]) -> bytes:
    """(dia dd/mm/aaaa, endpoint, método, %): uma linha por participante reportado, com o % da rota."""
    cabecalho = ("data_referencia,endpoint,httpmethod,org_reportada,nome_reportado,percentual_sla_endpoint_metodo,"
                 "total_paired,total_unpaired,evidencias_de_xfapi")
    corpo = []
    for dia, endpoint, metodo, pct in linhas:
        for org in ("org-ficticia-1", "org-ficticia-2"):
            corpo.append(f"{dia},{endpoint},{metodo},{org},Banco Fictício,{pct},10,1,abc-123")
    return ("\n".join([cabecalho, *corpo]) + "\n").encode()


def csv_sla_d1(*linhas: tuple[str, str, str, float]) -> bytes:
    cabecalho = "data_referencia,endpoint,httpmethod,org_faltante,nome_faltante,perc_sla,evidencias_de_xfapi"
    corpo = [f"{dia},{endpoint},{metodo},org-ficticia-1,Banco Fictício,{pct},abc-123"
             for dia, endpoint, metodo, pct in linhas]
    return ("\n".join([cabecalho, *corpo]) + "\n").encode()


QUALIDADE = (
    "api_family,api_version,endpoint,httpmethod,statuscode,message,orgid,organisationname,fapi_ids\n"
    f"payments,v4,{PAGAMENTO},GET,200,Campo fictício obrigatório ausente.,org-1,Banco Fictício,abc\n"
    f"payments,v4,{PAGAMENTO},GET,201,Campo fictício obrigatório ausente.,org-1,Banco Fictício,def\n"
    f"payments,v4,{PAGAMENTO},GET,200,Outro campo fictício inválido.,org-1,Banco Fictício,ghi\n"
).encode()
CRITICAS = (
    "paymentype_informado_pagamento,critica_ausencia_paymentid,critica_ausencia_motivo,nome_client,"
    "evidencia_paymentid_pagamentos\n"
    "AUTOMATIC,Estado do pagamento fictício não encontrado,,Banco Fictício,urn:ficticio:1\n"
    "AUTOMATIC,Estado do pagamento fictício não encontrado,,Banco Fictício,urn:ficticio:2\n"
    "IMMEDIATE,,Motivo fictício ausente,Banco Fictício,urn:ficticio:3\n"
).encode()
PAREAMENTO = (
    "data_referencia,endpoint,httpmethod,contagem_unpaired_referencia,contagem_chamadas_referencia,"
    "perc_unpaired_referencia,org_faltante\n"
    f"2026-11-03,{CONSENTIMENTO},POST,12,400,3.0,org-ficticia-1\n"
    f"2026-11-04,{CONSENTIMENTO},POST,1,1,100,org-ficticia-1\n"
).encode()
INCONSISTENCIA = (
    "endpoint_reportada,httpmethod_reportada,endpoint_reportadora,httpmethod_reportadora,reportid\n"
    f"{PAGAMENTO},GET,{PAGAMENTO},GET,r1\n,,,,r2\n"
).encode()
CAMPOS_VAZIOS = (
    "endpoint,httpmethod,statuscode,paymenttype_status,consentid_status,rp_status\n"
    f"{PAGAMENTO},GET,200,Nulo,urn:ficticio:abc,Vazio/Nulo\n"
    f"{PAGAMENTO},GET,200,Nulo,urn:ficticio:def,ok\n"
).encode()


def pcm(config, dados, **parametros) -> ColetorPcm:
    fonte = config.fontes["pcm"]
    if parametros:
        fonte = fonte.model_copy(update={"parametros": {**fonte.parametros, **parametros}})
    return ColetorPcm("pcm", fonte, diretorio=dados)


def notificacao(conn, dados, chamado_id: int, titulo: str, conteudo: bytes | None, *,
                categoria: tuple[str, ...] = NOTIFICACAO, com_anexo: bool = True, **campos) -> None:
    """Chamado da PCM com o CSV anexado; sem conteúdo, o CSV ainda não foi baixado."""
    chamado(conn, chamado_id, categoria, **campos)
    conn.execute("UPDATE chamado SET titulo = ? WHERE id = ?", (titulo, chamado_id))
    conn.commit()
    if com_anexo:
        anexar(conn, dados, chamado_id, "relatorio.csv", conteudo)


def detalhes(conn) -> dict:
    return json.loads(metrica(conn, "pcm")["detalhes"])


def abertos_por_escopo(conn) -> dict[str, list[tuple[str, str]]]:
    escopos: dict[str, list[tuple[str, str]]] = {}
    for incidente in abertos(conn, "pcm"):
        escopos.setdefault(incidente["escopo"], []).append((incidente["rota"], incidente["tipo"]))
    return escopos


# --- unitários ------------------------------------------------------------------

def test_sla_do_titulo_numero_e_data():
    assert sla_do_titulo("Notificação – Banco Fictício – SLA 99% (D+7) – 03/11/2026") == ("d7", 99.0)
    assert sla_do_titulo("sla 95,5 % ( d + 1 )") == ("d1", 95.5)
    assert sla_do_titulo("SLA 90% (D+3)") is None
    assert sla_do_titulo("Chamado sem SLA") is None and sla_do_titulo(None) is None
    assert (numero("88,08"), numero("1.234,5"), numero("97,85%"), numero("0.9785")) == (88.08, 1234.5, 97.85, 0.9785)
    assert numero("") is None and numero("abc") is None and numero("nan") is None and numero("inf") is None
    assert data_iso("2026-11-15 00:00:00") == data_iso("15/11/2026") == data_iso("2026-11-15") == "2026-11-15"
    assert data_iso("31/02/2026") is None and data_iso("ontem") is None and data_iso(None) is None


def test_ler_csv_de_sla_d7_pelo_titulo_uma_falha_por_rota_sem_participante():
    leitura = ler_csv_pcm(csv_sla_d7(
        ("04/11/2026", PAGAMENTO, "GET", 98.5),
        ("03/11/2026", PAGAMENTO, "GET", 97.85),
        ("03/11/2026", CONSENTIMENTO, "POST", 50),
    ), "Notificação – SLA 99% (D+7) – 05/11/2026")
    assert (leitura.formato, leitura.teste, leitura.nao_entendidas) == ("pcm_csv", "SLA D+7", 0)
    # #32: um incidente por indicador e chamado, com as rotas na descrição, da pior para a melhor
    (falha,) = leitura.falhas
    assert (falha.rota, falha.tipo, falha.titulo) == ("", "reporte_abaixo_meta_d7", "Reportes D+7 abaixo da meta")
    assert falha.nome == "2 rotas abaixo da meta D+7 (03/11/2026 a 04/11/2026)"
    assert falha.descricao == (
        "Abaixo da meta de 99% dos reportes em até 7 dias, em 03/11/2026 a 04/11/2026: "
        f"{ROTA_CONSENTIMENTO} (50%); {ROTA_PAGAMENTO} (97,85%, 2 dias)")
    assert sorted((p.indicador, p.data, p.rota, p.percentual) for p in leitura.percentuais) == [
        ("d7", "2026-11-03", ROTA_PAGAMENTO, 97.85),
        ("d7", "2026-11-03", ROTA_CONSENTIMENTO, 50.0),
        ("d7", "2026-11-04", ROTA_PAGAMENTO, 98.5),
    ]
    tudo = " ".join(f.descricao + f.rota + f.tipo + f.nome for f in leitura.falhas)
    assert "Banco Fictício" not in tudo and "org-ficticia" not in tudo and "abc-123" not in tudo


def test_ler_csv_de_sla_sem_titulo_usa_o_formato_e_resume_os_dias_da_rota():
    linhas = [(f"{dia:02d}/11/2026", PAGAMENTO, "GET", 90 + dia / 10) for dia in range(1, 8)]
    leitura = ler_csv_pcm(csv_sla_d1(*linhas, ("", PAGAMENTO, "GET", 80)), "Notificação sem o SLA no título")
    assert leitura.teste == "SLA D+1"
    (falha,) = leitura.falhas
    assert falha.tipo == "reporte_abaixo_meta_d1"
    assert falha.descricao == ("Abaixo da meta de 95% dos reportes até as 8h do dia seguinte, em 01/11/2026 a "
                               f"07/11/2026: {ROTA_PAGAMENTO} (90,1%, 7 dias)")
    assert falha.nome == "1 rota abaixo da meta D+1 (01/11/2026 a 07/11/2026)"
    assert leitura.nao_entendidas == 1 and len(leitura.percentuais) == 7
    # a meta configurada vale quando o título não traz o SLA
    assert "Abaixo da meta de 97%" in ler_csv_pcm(csv_sla_d1(*linhas[:1]), "", {"d1": 97}).falhas[0].descricao


def test_ler_csv_dos_outros_formatos_dos_chamados():
    qualidade = ler_csv_pcm(QUALIDADE)
    assert qualidade.teste == "qualidade de dados"
    assert sorted((f.rota, f.tipo, f.descricao) for f in qualidade.falhas) == [
        (ROTA_PAGAMENTO, "Campo fictício obrigatório ausente.",
         f"Campo fictício obrigatório ausente. em {ROTA_PAGAMENTO}: 2 reportes (status 200, 201)"),
        (ROTA_PAGAMENTO, "Outro campo fictício inválido.",
         f"Outro campo fictício inválido. em {ROTA_PAGAMENTO}: 1 reporte (status 200)"),
    ]

    criticas = ler_csv_pcm(CRITICAS)
    assert criticas.teste == "pagamentos x estados"
    assert sorted((f.rota, f.tipo) for f in criticas.falhas) == [
        ("pagamento AUTOMATIC", "Estado do pagamento fictício não encontrado"),
        ("pagamento IMMEDIATE", "Motivo fictício ausente"),
    ]
    assert "urn:ficticio" not in " ".join(f.descricao for f in criticas.falhas)
    assert sorted(f.titulo for f in qualidade.falhas + criticas.falhas) == [
        "Crítica da PCM nos reportes de pagamento AUTOMATIC: Estado do pagamento fictício não encontrado",
        "Crítica da PCM nos reportes de pagamento IMMEDIATE: Motivo fictício ausente",
        f"Reportes da PCM com erro de qualidade em {ROTA_PAGAMENTO}: Campo fictício obrigatório ausente.",
        f"Reportes da PCM com erro de qualidade em {ROTA_PAGAMENTO}: Outro campo fictício inválido.",
    ]

    (pareamento,) = ler_csv_pcm(PAREAMENTO).falhas
    assert (pareamento.rota, pareamento.tipo) == (ROTA_CONSENTIMENTO, "reportes_nao_pareados")
    assert pareamento.descricao == ("Reportes sem o par da outra ponta: 03/11/2026: 12 de 400 chamadas sem par; "
                                    "04/11/2026: 1 de 1 chamada sem par")
    assert pareamento.titulo == f"Reportes sem o par da outra ponta em {ROTA_CONSENTIMENTO}"

    inconsistente = ler_csv_pcm(INCONSISTENCIA)
    assert [(f.rota, f.tipo) for f in inconsistente.falhas] == [(ROTA_PAGAMENTO, "reporte_inconsistente")]
    assert [f.titulo for f in inconsistente.falhas] == [
        f"Reportes divergentes entre quem reportou e quem foi reportado em {ROTA_PAGAMENTO}"]
    assert inconsistente.nao_entendidas == 1

    vazios = ler_csv_pcm(CAMPOS_VAZIOS)
    assert sorted((f.tipo, f.descricao) for f in vazios.falhas) == [
        ("Campo paymenttype: nulo", f"Campo paymenttype: nulo em {ROTA_PAGAMENTO}: 2 reportes"),
        ("Campo rp: vazio/nulo", f"Campo rp: vazio/nulo em {ROTA_PAGAMENTO}: 1 reporte"),
    ]
    assert sorted(f.titulo for f in vazios.falhas) == [
        f"Reportes da PCM com campo vazio em {ROTA_PAGAMENTO}: Campo paymenttype: nulo",
        f"Reportes da PCM com campo vazio em {ROTA_PAGAMENTO}: Campo rp: vazio/nulo",
    ]


DESCARTADOS = (
    "role,orgid,nome,parent_orgid,data_referencia,data_descartado,status,serverorgid,clientorgid,httpmethod,"
    "statuscode,endpoint,api_family,api_version,error1,error2,error3,error4,error5,error6,"
    "evidencias_de_fapi_discarded,evidencias_de_reportid_discarded\n"
    f"SERVER,org-1,Banco Fictício,,2026-11-18,2026-11-19,DISCARDED,org-1,cliente-x,POST,201,{CONSENTIMENTO},"
    "consents,v3,invalid format: clientOrgId: Invalid uuid, invalid value: Client organization ID not in directory,"
    ",,,,fapi-1,rep-1\n"
    f"SERVER,org-1,Banco Fictício,,2026-11-19,2026-11-20,DISCARDED,org-1,cliente-y,POST,201,{CONSENTIMENTO},"
    "consents,v3,invalid format: clientOrgId: Invalid uuid,,,,,,fapi-2,rep-2\n"
    f"SERVER,org-1,Banco Fictício,,2026-11-19,2026-11-20,DISCARDED,org-1,cliente-z,POST,201,{CONSENTIMENTO},"
    "consents,v3,,,,,,,fapi-3,rep-3\n"
).encode()
EVIDENCIA_PAREAMENTO = (
    "x-fapi-interaction-id,\"Horário da chamada (BRT, evidência PCM)\",Método,Endpoint,Status de pareamento,"
    "Statuscode na evidência PCM,URL completa chamada,IP de destino resolvido,Versão TLS negociada\n"
    "fapi-1,06/10/2026 10:15,post,/open-banking/consents/v3/consents/{consentId},UNPAIRED,201,,,\n"
    "fapi-2,26/10/2026 08:01,post,/open-banking/consents/v3/consents/{consentId},UNPAIRED,201,,,\n"
    ",,,,,,,,\n"
).encode()


def test_csvs_novos_da_pcm_descartados_e_evidencia_de_pareamento():
    descartados = ler_csv_pcm(DESCARTADOS)
    assert descartados.teste == "reportes descartados" and descartados.nao_entendidas == 1
    assert sorted((f.rota, f.tipo, f.familia_api, f.descricao) for f in descartados.falhas) == [
        (ROTA_CONSENTIMENTO, "invalid format: clientOrgId: Invalid uuid", "automatic-payments",
         f"invalid format: clientOrgId: Invalid uuid em {ROTA_CONSENTIMENTO}: 2 reportes descartados "
         "(18/11/2026 a 19/11/2026)"),
        (ROTA_CONSENTIMENTO, "invalid value: Client organization ID not in directory", "automatic-payments",
         f"invalid value: Client organization ID not in directory em {ROTA_CONSENTIMENTO}: 1 reporte descartado "
         "(18/11/2026)"),
    ]
    assert descartados.falhas[0].titulo == (
        f"Reportes descartados pela PCM em {ROTA_CONSENTIMENTO}: invalid format: clientOrgId: Invalid uuid")

    evidencia = ler_csv_pcm(EVIDENCIA_PAREAMENTO)
    assert evidencia.teste == "evidência de pareamento" and evidencia.nao_entendidas == 1
    (falha,) = evidencia.falhas
    assert "POST /consents/v3/consents/" in falha.rota and falha.familia_api == "consents"
    assert falha.tipo == "reportes_nao_pareados"
    assert falha.titulo == f"Reportes sem o par da outra ponta em {falha.rota}"
    assert falha.descricao == ("Reportes sem o par da outra ponta: 2 chamadas, de 06/10/2026 a 26/10/2026, "
                               "com evidência pedida ao Dream Bank")
    # Os formatos antigos continuam reconhecidos; o pareamento por contagem cai na mesma chave.
    assert ler_csv_pcm(PAREAMENTO).falhas[0].tipo == falha.tipo


def test_csv_de_formato_desconhecido_e_recusado_com_as_colunas():
    with pytest.raises(ErroLeitura, match=r"^CSV da PCM em formato desconhecido \(colunas: coluna_a, coluna_b\)$"):
        ler_csv_pcm(b"coluna_b;coluna_a\n1;2\n")
    with pytest.raises(ErroLeitura, match="sem a coluna data_referencia"):
        ler_csv_pcm(b"endpoint,httpmethod,perc_sla\n/x,GET,90\n")


def visual(tmp_path: Path, visual_id: str, aba: str, texto: str) -> VisualCsv:
    caminho = tmp_path / f"{visual_id}.csv"
    caminho.write_text(texto, encoding="utf-8")
    colunas = tuple(c.strip('"').casefold() for c in texto.split("\n", 1)[0].split(","))
    return VisualCsv(DASHBOARD, visual_id, aba, visual_id, caminho, colunas, "2026-11-17T10:00:00Z")


def test_ler_painel_escolhe_o_visual_converte_a_escala_e_fica_com_o_pior(tmp_path):
    visuais = [
        visual(tmp_path, "xfapi", D1.aba, csv_xfapi("2026-11-05", PAGAMENTO)),
        visual(tmp_path, "origem", D1.aba, csv_d1(("2026-11-05", PAGAMENTO, "GET", 200, 180), com_origem=True)),
        visual(tmp_path, "d1", D1.aba, csv_d1(("2026-11-05", PAGAMENTO, "GET", 200, 180),
                                              ("2026-11-05", PAGAMENTO, "GET", 100, 99),
                                              ("2026-11-06", PAGAMENTO, "GET", 100, 100))
               + '"Conglomerado Fictício","Banco Fictício","2026-11-07 00:00:00","/x","GET","1","","","",""\n'),
        visual(tmp_path, "d7", D7.aba, csv_d7(("2026-11-05", CONSENTIMENTO, "POST", 9785, 215))),
    ]
    d1 = ler_painel(visuais, D1)
    assert (d1.visual.id, d1.nao_entendidas) == ("d1", 1)
    linha = d1.linhas[("2026-11-05", ROTA_PAGAMENTO)]
    assert (linha.percentual, linha.esperados, linha.no_prazo, linha.faltantes, linha.tipo_dado) == \
        (90.0, 200, 180, 20, "Dados de teste")
    assert d1.linhas[("2026-11-06", ROTA_PAGAMENTO)].tipo_dado is None

    d7 = ler_painel(visuais, D7)
    linha = d7.linhas[("2026-11-05", ROTA_CONSENTIMENTO)]
    assert (linha.percentual, linha.esperados, linha.no_prazo, linha.faltantes) == (97.85, 10000, 9785, 215)

    with pytest.raises(ErroPainel, match="não tem o visual"):
        ler_painel(visuais[:1], D1)
    fora = visual(tmp_path, "fora", D7.aba, csv_d7(("2026-11-05", PAGAMENTO, "GET", 1, 0)).replace("1.0000", "1.5"))
    with pytest.raises(ErroPainel, match="fora de 0 a 100"):
        ler_painel([fora], D7)


def test_achar_visual_exige_colunas_evita_as_proibidas_e_prefere_as_preferidas(tmp_path):
    a = visual(tmp_path, "a", "Aba", "x,y\n")
    b = visual(tmp_path, "b", "Aba", "x,y,z,w\n")
    c = visual(tmp_path, "c", "Aba", "x,y,xfapi\n")
    assert achar_visual([b, a], ["x", "y"]) is a                     # menos colunas
    assert achar_visual([a, b], ["x", "y"], preferidas=("z",)) is b  # mais preferidas
    assert achar_visual([c], ["x", "y"], sem=("xfapi",)) is None
    assert achar_visual([a, b], ["x", ("q", "w")]) is b              # a tupla aceita qualquer uma
    assert achar_visual([], ["x"]) is None


def test_parametros_da_pcm_sao_validados(config, dados):
    with pytest.raises(ValidationError):
        pcm(config, dados, meta_d1=120)
    with pytest.raises(ValidationError):
        pcm(config, dados, painel="outro")
    assert pcm(config, dados).parametros.dashboard == NOME_PAINEL
    assert pcm(config, dados).item == "2.4" and pcm(config, dados, item="2.6.1").item == "2.6.1"
    padrao = ColetorPcm("pcm", FonteConfig(nome="PCM"), diretorio=dados)
    assert padrao.categorias_de_chamado == ["Incidentes / Plataforma de Coleta de Métricas",
                                            "Notificação / Plataforma de Coleta de Métricas"]


# --- integrados -----------------------------------------------------------------

def test_painel_abre_um_incidente_por_dia_abaixo_da_meta_e_resolve_o_que_sai_da_janela(conn, config, dados):
    dez_dias = dias("2026-11-01", 10)
    painel(conn, dados, {
        "d1": (D1.aba, csv_d1(*[(dia, PAGAMENTO, "GET", 100, 90) for dia in dez_dias],
                              *[(dia, CONSENTIMENTO, "POST", 100, 100) for dia in dez_dias])),
        "d7": (D7.aba, csv_d7(*[(dia, PAGAMENTO, "GET", 90, 10) for dia in dez_dias[:3]])),
    })
    rodar(conn, pcm(config, dados))
    escopos = abertos_por_escopo(conn)
    # D+1: só os 7 dias mais recentes ficam abertos; a rota dentro da meta não abre nada. Um incidente por dia.
    assert sorted(e for e in escopos if "/d1/" in e) == [f"pcm:quicksight/d1/{dia}" for dia in dez_dias[3:]]
    assert set(escopos["pcm:quicksight/d1/2026-11-10"]) == {("", "reporte_abaixo_meta_d1")}
    # D+7: a janela conta do dia mais recente do próprio indicador.
    assert sorted(e for e in escopos if "/d7/" in e) == [f"pcm:quicksight/d7/{dia}" for dia in dez_dias[:3]]
    (incidente,) = [i for i in abertos(conn, "pcm") if i["escopo"] == "pcm:quicksight/d1/2026-11-10"]
    assert incidente["titulo"] == "10/11/2026: 1 rota abaixo da meta D+1"
    assert incidente["descricao"] == ("Em 10/11/2026, reportes até as 8h do dia seguinte abaixo da meta de 95% no "
                                      f"painel do QuickSight: {ROTA_PAGAMENTO} (90%)")
    assert (incidente["evidencia_tipo"], incidente["evidencia_id"]) == ("quicksight", f"{DASHBOARD}/d1")
    assert (incidente["item"], incidente["referencia"], incidente["ocorrido_em"]) == (
        "2.4", "pcm:d1/2026-11-10", "2026-11-10T03:00:00Z")
    # O problema é um por prazo, com o título do prazo, e junta os 7 dias do D+1; o D+7 é outro.
    problemas = {p["tipo"]: p for p in problemas_abertos(conn, "pcm")}
    assert set(problemas) == {"reporte_abaixo_meta_d1", "reporte_abaixo_meta_d7"}
    assert problemas["reporte_abaixo_meta_d1"]["titulo"] == "Reportes D+1 abaixo da meta"
    assert problemas["reporte_abaixo_meta_d7"]["titulo"] == "Reportes D+7 abaixo da meta"
    assert problemas["reporte_abaixo_meta_d1"]["chave"] == "pcm||reporte_abaixo_meta_d1"
    assert problemas["reporte_abaixo_meta_d1"]["aberto_em"] == "2026-11-04T03:00:00Z"   # o dia mais antigo aberto (data em Brasília)

    # O painel avança: os dias que saem da janela são resolvidos, e o histórico fica no banco.
    painel(conn, dados, {"d1": (D1.aba, csv_d1(*[(dia, PAGAMENTO, "GET", 100, 100) for dia in dias("2026-11-09", 5)])),
                         "d7": (D7.aba, csv_d7(*[(dia, PAGAMENTO, "GET", 90, 10) for dia in dez_dias[:3]]))})
    rodar(conn, pcm(config, dados), agora=T0 + timedelta(days=1))
    # A janela vai de 07 a 13/11: 07 e 08 seguem abaixo da meta pela leitura anterior; 09 e 10 voltaram à meta.
    assert sorted(e for e in abertos_por_escopo(conn) if "/d1/" in e) == [
        "pcm:quicksight/d1/2026-11-07", "pcm:quicksight/d1/2026-11-08"]
    (dias_gravados,) = conn.execute("SELECT count(DISTINCT data) FROM pcm_reporte_diario WHERE indicador = 'd1'").fetchone()
    assert dias_gravados == 13
    assert conn.execute("SELECT percentual FROM pcm_reporte_diario WHERE indicador = 'd1' AND data = '2026-11-09' "
                        "AND rota = ?", (ROTA_PAGAMENTO,)).fetchone()[0] == 100.0
    assert conn.execute("SELECT percentual FROM pcm_reporte_diario WHERE indicador = 'd1' AND data = '2026-11-08' "
                        "AND rota = ?", (ROTA_PAGAMENTO,)).fetchone()[0] == 90.0


def test_dia_com_varias_rotas_abaixo_da_meta_e_um_incidente_com_as_rotas_da_pior_para_a_melhor(conn, config, dados):
    painel(conn, dados, {"d1": (D1.aba, csv_d1(("2026-11-05", PAGAMENTO, "GET", 100, 94),
                                               ("2026-11-05", CONSENTIMENTO, "POST", 100, 60)))})
    rodar(conn, pcm(config, dados))
    (incidente,) = abertos(conn, "pcm")
    assert incidente["titulo"] == "05/11/2026: 2 rotas abaixo da meta D+1"
    assert incidente["rota"] == ""
    assert incidente["descricao"].endswith(f"{ROTA_CONSENTIMENTO} (60%); {ROTA_PAGAMENTO} (94%)")


def test_chamado_e_painel_caem_no_mesmo_problema_com_o_prazo_do_chamado(conn, config, dados):
    painel(conn, dados, {"d1": (D1.aba, csv_d1(("2026-11-05", PAGAMENTO, "GET", 100, 90),
                                               ("2026-11-05", CONSENTIMENTO, "POST", 100, 100)))})
    notificacao(conn, dados, 501, "Notificação – SLA 95% (D+1) – 06/11/2026",
                csv_sla_d1(("05/11/2026", PAGAMENTO, "GET", 90)), prazo_em="2026-12-31T02:59:59Z")
    rodar(conn, pcm(config, dados))

    escopos = abertos_por_escopo(conn)
    assert escopos["pcm:chamado/501"] == [("", "reporte_abaixo_meta_d1")]
    assert escopos["pcm:quicksight/d1/2026-11-05"] == [("", "reporte_abaixo_meta_d1")]
    (grupo,) = problemas_abertos(conn, "pcm")
    assert (grupo["chave"], grupo["prazo_regulatorio"]) == ("pcm||reporte_abaixo_meta_d1", "2026-12-31T02:59:59Z")
    assert grupo["titulo"] == "Reportes D+1 abaixo da meta"   # o chamado e o painel dão o mesmo título
    assert conn.execute("SELECT count(*) FROM incidente WHERE problema_id = ?", (grupo["id"],)).fetchone()[0] == 2
    (do_chamado,) = [i for i in abertos(conn, "pcm") if i["escopo"] == "pcm:chamado/501"]
    assert do_chamado["titulo"] == "Chamado #501: 1 rota abaixo da meta D+1 (05/11/2026)"
    assert do_chamado["descricao"].endswith(" · chamado #501, CSV de 01/11/2026")
    assert (do_chamado["item"], do_chamado["referencia"]) == ("2.4", "chamado:501")

    info = detalhes(conn)
    assert (info["conferidas"], info["divergentes"], info["sem_comparacao"]) == (1, 0, 0)
    assert "1 linha dos chamados confere com o painel do QuickSight" in info["observacoes"]
    assert not any("diverge" in aviso for aviso in info.get("avisos", []))
    assert conn.execute("SELECT teste, formato FROM leitura_log WHERE fonte_id = 'pcm'").fetchone()[:] == \
        ("SLA D+1", "pcm_csv")


def test_chamado_que_diverge_do_painel_vira_aviso_e_o_que_ele_nao_cobre_vira_observacao(conn, config, dados):
    painel(conn, dados, {"d7": (D7.aba, csv_d7(("2026-11-03", PAGAMENTO, "GET", 93, 7),
                                               ("2026-11-04", PAGAMENTO, "GET", 984, 16),
                                               ("2026-11-04", CONSENTIMENTO, "POST", 99, 1)))})
    notificacao(conn, dados, 601, "Notificação – SLA 99% (D+7) – 10/11/2026", csv_sla_d7(
        ("03/11/2026", PAGAMENTO, "GET", 90),            # 90% no chamado e 93% no painel
        ("04/11/2026", PAGAMENTO, "GET", 98),            # dentro da tolerância (98,4% no painel)
        ("03/11/2026", CONSENTIMENTO, "POST", 97),       # o dia e a rota estão no painel, a linha não
        ("01/10/2026", PAGAMENTO, "GET", 50),            # o painel não cobre o dia
        ("03/11/2026", "/open-banking/customers/v2/personal/identifications", "GET", 10),   # nem a rota
    ))
    rodar(conn, pcm(config, dados))

    info = detalhes(conn)
    assert (info["conferidas"], info["divergentes"], info["sem_comparacao"]) == (1, 2, 2)
    assert info["avisos"][:3] == [
        "2 linhas dos chamados divergem do painel do QuickSight",
        f"Chamado #601, {ROTA_PAGAMENTO} em 03/11/2026 (D+7): 90% no chamado e 93% no painel",
        f"Chamado #601, {ROTA_CONSENTIMENTO} em 03/11/2026 (D+7): 97% no chamado, sem a linha no painel",
    ]
    assert "2 linhas dos chamados ficam sem comparação: o dia ou a rota não estão no painel" in info["observacoes"]

    # Tolerância maior: a diferença de 3 pontos deixa de ser divergência.
    rodar(conn, pcm(config, dados, tolerancia_divergencia=3), agora=T0 + timedelta(hours=1))
    assert (detalhes(conn)["conferidas"], detalhes(conn)["divergentes"]) == (2, 1)


def test_painel_que_nao_da_para_ler_fica_nas_lacunas_e_mantem_os_incidentes(conn, config, dados):
    rodar(conn, pcm(config, dados))
    info = detalhes(conn)
    assert info["lacunas"][:2] == [
        f'Painel do QuickSight, aba Envio de Reportes: o dashboard "{NOME_PAINEL}" ainda não apareceu na lista '
        "do QuickSight",
        f'Painel do QuickSight, aba Envio de Reportes até 7 dias: o dashboard "{NOME_PAINEL}" ainda não apareceu na '
        "lista do QuickSight",
    ]
    assert "Nenhum chamado desta categoria no Service Desk ainda" in info["lacunas"]
    assert (metrica(conn, "pcm")["completude_numerador"], metrica(conn, "pcm")["completude_denominador"]) == (0, 2)

    painel(conn, dados, {"d1": (D1.aba, csv_d1(("2026-11-05", PAGAMENTO, "GET", 100, 90)))})
    rodar(conn, pcm(config, dados))
    assert list(abertos_por_escopo(conn)) == ["pcm:quicksight/d1/2026-11-05"]
    assert detalhes(conn)["lacunas"][0] == ("Painel do QuickSight, aba Envio de Reportes até 7 dias: o painel não tem "
                                            "o visual com o percentual por dia, endpoint e método")

    # O CSV some do disco: o indicador fica com o erro, e o incidente do dia continua aberto.
    for arquivo in (dados / "quicksight").rglob("*.csv"):
        arquivo.unlink()
    rodar(conn, pcm(config, dados), agora=T0 + timedelta(hours=1))
    assert list(abertos_por_escopo(conn)) == ["pcm:quicksight/d1/2026-11-05"]
    assert detalhes(conn)["lacunas"][0].endswith("ainda não foi exportado pelo QuickSight")
    erro = conn.execute("SELECT erro FROM pcm_leitura_painel WHERE indicador = 'd1'").fetchone()[0]
    assert "ainda não foi exportado" in erro


def test_completude_e_aderencia_da_pcm(conn, config, dados):
    painel(conn, dados, {
        "d1": (D1.aba, csv_d1(("2026-11-05", PAGAMENTO, "GET", 100, 90), ("2026-11-05", CONSENTIMENTO, "POST", 100, 99),
                              ("2026-09-01", PAGAMENTO, "GET", 100, 0))),     # fora dos 30 dias da aderência
        "d7": (D7.aba, csv_d7(("2026-11-02", PAGAMENTO, "GET", 90, 10), ("2026-11-02", CONSENTIMENTO, "POST", 90, 10))),
    })
    notificacao(conn, dados, 701, "Notificação – SLA 95% (D+1)", csv_sla_d1(("05/11/2026", PAGAMENTO, "GET", 90)))
    notificacao(conn, dados, 702, "Incidente sem o CSV ainda", None, categoria=INCIDENTE)      # aguardando o download
    notificacao(conn, dados, 703, "Incidente sem anexo", None, categoria=INCIDENTE, com_anexo=False)
    rodar(conn, pcm(config, dados))

    linha = metrica(conn, "pcm")
    # Verificados: o 701 (lido) e o 703 (sem log), mais os dois indicadores do painel; o 702 aguarda o download.
    assert (linha["completude_numerador"], linha["completude_denominador"]) == (4, 5)
    assert (linha["aderencia_tipo"], linha["aderencia"]) == ("calculada", 1 / 4)
    info = detalhes(conn)
    assert info["painel_d1"] == {"de": "2026-11-05", "ate": "2026-11-05", "medidos": 2, "na_meta": 1, "meta": 95.0}
    painel_d1 = "Painel D+1: 1 de 2 medições (dia e rota) na meta de 95%, de 05/11/2026 a 05/11/2026"
    assert painel_d1 in info["observacoes"]
    assert "1 log aguardando o download no Service Desk" in info["lacunas"]
    assert "1 chamado aberto sem o CSV da PCM anexado" in info["avisos"]
    assert ("pcm:chamado/703", [("Incidentes / Plataforma de Coleta de Métricas / Erros de desconformidade",
                                 "chamado_sem_log")]) in abertos_por_escopo(conn).items()


def test_ingestao_desligada_do_painel_vira_aviso_e_categoria_fora_da_pcm_nao_entra(conn, config, dados):
    painel(conn, dados, {"d1": (D1.aba, csv_d1(("2026-11-05", PAGAMENTO, "GET", 100, 100)))}, ingestao=0)
    notificacao(conn, dados, 801, "Pergunta", csv_sla_d1(("05/11/2026", PAGAMENTO, "GET", 90)),
                categoria=("Solicitação de Informações", "Plataforma de Coleta de Métricas"))
    rodar(conn, pcm(config, dados))
    info = detalhes(conn)
    assert info["avisos"] == ["O painel está com a ingestão desligada na tela Coletas do QuickSight: os dados dele "
                              "não se atualizam"]
    assert info["chamados"] == 0
    assert not abertos(conn, "pcm")


def test_chamado_que_perde_a_categoria_perde_os_percentuais(conn, config, dados):
    notificacao(conn, dados, 901, "SLA 95% (D+1)", csv_sla_d1(("05/11/2026", PAGAMENTO, "GET", 90)))
    rodar(conn, pcm(config, dados))
    assert conn.execute("SELECT count(*) FROM pcm_reporte_chamado WHERE chamado_id = 901").fetchone()[0] == 1
    chamado(conn, 901, ("Solicitação de Informações", "Plataforma de Coleta de Métricas"))
    rodar(conn, pcm(config, dados), agora=T0 + timedelta(hours=1))
    assert conn.execute("SELECT count(*) FROM pcm_reporte_chamado").fetchone()[0] == 0
    assert not abertos(conn, "pcm")


def test_migracao_0020_mantem_a_leitura_dos_logs_e_resolve_a_pendencia(tmp_path, monkeypatch):
    from sentinela import banco

    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0020"])
    conexao = banco.criar_banco(tmp_path / "antes.db")
    conexao.execute("INSERT INTO fonte (id, nome) VALUES ('mqd', 'MQD'), ('pcm', 'PCM')")
    conexao.execute("INSERT INTO pendencia (codigo, fonte_id, titulo, criada_em) VALUES "
                    "('pcm_origem', 'pcm', 'Origem da PCM', 'x'), ('iqd_origem', NULL, 'Origem do IQD', 'x')")
    conexao.commit()
    chamado(conexao, 1, ("Incidentes", "Motor de Qualidade de Dados"))
    chamado(conexao, 2, ("Incidentes", "Motor de Qualidade de Dados"))
    conexao.execute("INSERT INTO leitura_log (fonte_id, chamado_id, estado, formato, teste, falhas, lido_em) "
                    "VALUES ('mqd', 1, 'lido', 'mqd_csv', 'accounts', 2, 'x')")
    conexao.commit()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0021"])
    assert banco.migrar(conexao)[0] == "0020_pcm"
    assert conexao.execute("SELECT fonte_id, chamado_id, estado, formato, teste, falhas FROM leitura_log").fetchone()[:] \
        == ("mqd", 1, "lido", "mqd_csv", "accounts", 2)
    assert dict(conexao.execute("SELECT codigo, status FROM pendencia").fetchall()) == \
        {"pcm_origem": "resolvida", "iqd_origem": "aberta"}
    conexao.execute("INSERT INTO leitura_log (fonte_id, chamado_id, estado, formato, lido_em) "
                    "VALUES ('pcm', 1, 'lido', 'pcm_csv', 'x')")
    with pytest.raises(sqlite3.IntegrityError):
        conexao.execute("INSERT INTO leitura_log (fonte_id, chamado_id, estado, formato, lido_em) "
                        "VALUES ('mqd', 2, 'lido', 'inventado', 'x')")
    conexao.close()


def test_visuais_exportados_ignora_o_csv_que_sumiu_e_o_visual_fora_do_dashboard(conn, dados):
    painel(conn, dados, {"a": ("Aba", "x,y\n1,2\n"), "b": ("Aba", "x\n1\n"), "c": ("Aba", "z\n3\n")})
    conn.execute("UPDATE dashboard_visual SET presente = 0 WHERE id = 'b'")
    next((dados / "quicksight").rglob("c/*.csv")).unlink()
    assert [(v.id, v.colunas) for v in visuais_exportados(conn, dados, DASHBOARD)] == [("a", ("x", "y"))]


# --- funcional: o card da PCM sincroniza com o coletor real ---------------------

@pytest.mark.funcional
def test_card_da_pcm_sincroniza_o_coletor_real(tmp_path):
    from tests.test_funcional import _porta_livre

    ambiente = {k: v for k, v in os.environ.items() if k != "SENTINELA_SOMENTE_EXEMPLO"}
    ambiente["SENTINELA_DATA"] = str(tmp_path)
    subprocess.run([sys.executable, "-m", "sentinela.cli", "seed"], cwd=RAIZ, env=ambiente,
                   check=True, capture_output=True)
    conn = criar_banco(tmp_path / "sentinela.db")
    painel(conn, tmp_path, {"d1": (D1.aba, csv_d1(("2026-11-05", PAGAMENTO, "GET", 100, 90))),
                            "d7": (D7.aba, csv_d7(("2026-11-02", PAGAMENTO, "GET", 90, 10)))})
    notificacao(conn, tmp_path, 1001, "Notificação – SLA 95% (D+1)",
                csv_sla_d1(("05/11/2026", PAGAMENTO, "GET", 80)),
                prazo_em="2026-12-31T02:59:59Z")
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
        assert httpx.post(f"{base}/api/sync", params={"fonte": "pcm"}).status_code == 202
        for _ in range(100):
            execucao = httpx.get(f"{base}/api/sync").json()["execucao"]
            if execucao["status"] == "concluida":
                break
            time.sleep(0.1)
        assert [(f["fonte_id"], f["status"]) for f in execucao["fontes"]] == [("pcm", "sucesso")]

        card = next(f for f in httpx.get(f"{base}/api/resumo").json()["fontes"] if f["id"] == "pcm")
        assert (card["ponto_cego"], card["exemplo"], card["sincronizavel"]) == (False, False, True)
        assert (card["completude_numerador"], card["completude_denominador"]) == (3, 3)
        assert card["aderencia_tipo"] == "calculada" and card["aderencia"] == 0.0
        # O dia do painel e o chamado do D+1 caem num problema e o D+7 do painel, noutro; a divergência vai no aviso.
        assert card["problemas_abertos"] == 2
        assert card["avisos"][:2] == [
            "1 linha dos chamados diverge do painel do QuickSight",
            f"Chamado #1001, {ROTA_PAGAMENTO} em 05/11/2026 (D+1): 80% no chamado e 90% no painel",
        ]
        pendencias = httpx.get(f"{base}/api/resumo").json()["pendencias"]
        assert "pcm" not in {p["fonte_id"] for p in pendencias}
    finally:
        processo.terminate()
        processo.wait(timeout=10)
