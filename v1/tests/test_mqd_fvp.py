"""#10: leitura dos logs de MQD e FVP anexados aos chamados do Service Desk, com massa fictícia.

A massa imita o formato conferido nos anexos reais (os CSVs do MQD e o log JSON/HTML do motor
de conformidade do FVP), com marcas, hosts, ids e pessoas inventados.
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
import time
import zipfile
from collections import Counter
from datetime import UTC, datetime, timedelta
from html import escape
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from sentinela.banco import criar_banco, para_iso
from sentinela.coleta_metricas.orquestrador import sincronizar
from sentinela.config import FonteConfig
from sentinela.service_desk.mqd_fvp import (
    FORMATO_FVP_HTML,
    FORMATO_FVP_JSON,
    ColetorFvp,
    ColetorMqd,
    ErroLeitura,
    ler_fvp_html,
    ler_fvp_json,
    ler_log_fvp,
    ler_mqd,
    limpar,
    marca_da_url,
    rota_da_url,
)
from tests.conftest import RAIZ

T0 = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)
HOST = "api.banco-ficticio.com.br"
DESCOBERTA = "https://auth.banco-ficticio.com.br/orgs/MarcaFicticia/.well-known/openid-configuration"
TESTE = "fvp-accounts_api_core_test-module"
EMAIL = "pessoa.ficticia@exemplo.com.br"
CPF = "123.456.789-09"
CATEGORIA_MQD = ("Incidentes", "Motor de Qualidade de Dados")
CATEGORIA_FVP = ("Conformidade", "Ferramenta de Validação em Produção")


# --- massa ---------------------------------------------------------------------

def csv_endpoints(*linhas: tuple[str, str, str, int, int], sep: str = ",") -> bytes:
    cabecalho = sep.join(("ID", "FamilyType", "Endpoint", "Requests", "RequestsWithErrors", "TotalErrors"))
    corpo = [sep.join((i, familia, rota, str(req), str(com_erro), str(com_erro))) for i, familia, rota, req, com_erro in linhas]
    return ("\n".join([cabecalho, *corpo]) + "\n").encode()


def csv_detalhes(*linhas: tuple[str, str, str, int]) -> bytes:
    corpo = [f'{i},{campo},"{erro}",{total}' for i, campo, erro, total in linhas]
    return ("\n".join(["ID,Field,Error,TotalErrors", *corpo]) + "\n").encode()


ENDPOINTS = csv_endpoints(
    ("EP-0", "accounts", "/accounts/v2/accounts/{accountId}/transactions", 1000, 50),
    ("EP-1", "accounts", "/accounts/v2/accounts/{accountId}/balances", 2000, 0),
)
DETALHES = csv_detalhes(
    ("EP-0-1", "data.codeISPB", "Does not match pattern '^[0-9A-Z]{8}$'", 40),
    ("EP-0-2", "data.transactionAmount.currency", "Invalid type. Expected: string, given: null", 1),
)


def detalhes_com(n: int) -> bytes:
    """`n` falhas distintas no mesmo endpoint."""
    return csv_detalhes(*[(f"EP-0-{i}", f"data.campo{i}", "is required", 3) for i in range(n)])


def requisicao(tempo: int, caminho: str, metodo: str = "GET") -> dict:
    return {"time": tempo, "src": "CallProtectedResource", "msg": "HTTP request",
            "request_uri": f"https://{HOST}/marca/open-banking{caminho}", "request_method": metodo,
            "request_headers": {"authorization": "Bearer eyJhbGciOiJQUzI1NiJ9.ficticio"},
            "request_body": json.dumps({"cpf": "12345678909", "email": EMAIL})}


def verificacao(tempo: int, src: str, resultado: str = "SUCCESS", msg: str = "ok", **extras) -> dict:
    return {"time": tempo, "src": src, "result": resultado, "msg": msg, **extras}


def log_fvp(resultados: list[dict], *, resultado: str = "FAILED", status: str = "FINISHED",
            teste: str = TESTE, iniciado: str = "2026-11-10T10:00:00.123456789Z") -> dict:
    return {
        "testInfo": {
            "testName": teste, "started": iniciado, "status": status, "result": resultado,
            "description": f"Execução de {EMAIL}",
            "owner": {"sub": "usuario-ficticio", "iss": "https://login.exemplo.com.br"},
            "config": {"server": {"discoveryUrl": DESCOBERTA},
                       "resource": {"brazilCpf": "12345678909", "consentUrl": f"https://{HOST}/consents"}},
        },
        "results": resultados,
    }


CONTAS = "/accounts/v2/accounts/3fa85f64-5717-4562-b3fc-2c963f66afa6/transactions?page=1"
LOG_REPROVADO = log_fvp([
    verificacao(1, TESTE, "INFO", "Teste iniciado"),
    verificacao(2, "BuildRequestObject", "INFO", "PAR", request_uri="urn:ietf:params:oauth:request_uri:abcdef1234567"),
    requisicao(3, CONTAS),
    verificacao(4, "EnsureResourceResponseCodeWas200"),
    verificacao(5, "GetAccountTransactionsOASValidatorV2n4", "FAILURE",
                "Field 'codeISPB' is required when field 'partieCnpjCpf' is present", **{"obtained status": 200}),
    verificacao(6, "EnsureCpf", "FAILURE", f"Documento {CPF} de {EMAIL} não confere"),
    requisicao(7, "/consents/v3/consents/urn:bancoficticio:C1DD33123"),
    verificacao(8, "EnsureMatchingFAPIInteractionId", "WARNING", "Mismatch between interaction IDs"),
    verificacao(9, "CheckAmountOfFailures", "FAILURE", "2 falhas"),
    verificacao(10, "ResultadoNovo", "ESTRANHO", "?"),
    verificacao(11, TESTE, "FINISHED", "Teste encerrado"),
])
LOG_APROVADO = log_fvp([requisicao(1, CONTAS), verificacao(2, "EnsureResourceResponseCodeWas200")], resultado="PASSED")


def log_html(log: dict) -> str:
    """O HTML que o motor de conformidade exporta junto do JSON, com as mesmas entradas."""
    info = log["testInfo"]
    itens = []
    for entrada in log["results"]:
        classe = f' class="result-{entrada["result"].lower()}"' if "result" in entrada else ""
        mais = "".join(
            f'<tr><td class="more-key">{escape(chave)}</td><td><pre>{escape(str(valor))}</pre></td></tr>'
            for chave, valor in entrada.items() if chave not in ("time", "src", "result", "msg"))
        itens.append(
            f'<div class="log-item"><div class="log-entry-title"><span{classe}>{entrada.get("result", "")}</span>'
            f'</div><div class="log-src">{escape(entrada["src"])}</div>'
            f'<div class="log-msg"><b>{escape(entrada["msg"])}</b></div><table>{mais}</table></div>')
    return (
        "<html><body><table><tr><th>Test Name</th><td>" + info["testName"] + "</td></tr>"
        f"<tr><th>Configuração</th><td><pre>{escape(json.dumps(info['config']))}</pre></td></tr></table>"
        f'<span class="testStatus-{info["status"].lower()}">{info["status"]}</span>'
        f'<span class="testResult-{info["result"].lower()}">{info["result"]}</span>'
        + "".join(itens) + "</body></html>")


def zip_de(**membros: bytes | str | dict) -> bytes:
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w") as arquivo:
        for nome, conteudo in membros.items():
            if isinstance(conteudo, dict):
                conteudo = json.dumps(conteudo)
            arquivo.writestr(nome.replace("__", "."), conteudo)
    return saida.getvalue()


def zip_do_log(log: dict) -> bytes:
    return zip_de(**{"test-log-x__json": log, "test-log-x__html": log_html(log), "test-log-x__json__sig": b"assinatura",
                     "print__png": b"\x89PNG"})


# --- banco e coletores ---------------------------------------------------------

def chamado(conn, chamado_id: int, categoria: tuple[str, ...], *, status: str = "Em atendimento",
            encerrado_em: str | None = None, visivel: int = 1, prazo_em: str | None = None,
            anexos_lidos: int = 1, aberto_em: str | None = None) -> None:
    """Chamado gravado pelo coletor do Service Desk; por padrão, com a lista de anexos já lida."""
    categoria = (*categoria, None, None)[:3]
    conn.execute(
        "INSERT INTO chamado (id, titulo, status, categoria, subcategoria, terceiro_nivel, encerrado_em, "
        "visivel, prazo_em, anexos_lidos, aberto_em, criado_em, atualizado_em) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (id) DO UPDATE SET status = excluded.status, categoria = excluded.categoria, "
        "subcategoria = excluded.subcategoria, terceiro_nivel = excluded.terceiro_nivel, "
        "encerrado_em = excluded.encerrado_em, visivel = excluded.visivel, prazo_em = excluded.prazo_em, "
        "anexos_lidos = excluded.anexos_lidos",
        (chamado_id, f"Chamado fictício {chamado_id}", status, *categoria, encerrado_em, visivel, prazo_em,
         anexos_lidos, aberto_em or para_iso(T0 - timedelta(days=10)), para_iso(T0), para_iso(T0)))
    conn.commit()


def anexar(conn, dados: Path, chamado_id: int, nome: str, conteudo: bytes | None, *, dia: int = 1,
           file_id: str | None = None) -> str:
    """Anexo do chamado; sem conteúdo, fica como ainda não baixado."""
    file_id = file_id or f"{chamado_id}_{nome}_{dia}"
    caminho = f"service_desk/anexos/{chamado_id}/{file_id}__{nome}"
    if conteudo is not None:
        (dados / caminho).parent.mkdir(parents=True, exist_ok=True)
        (dados / caminho).write_bytes(conteudo)
    conn.execute(
        "INSERT INTO anexo (chamado_id, file_id, nome, enviado_em, caminho, baixado, criado_em, atualizado_em) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (chamado_id, file_id, nome, para_iso(T0.replace(day=dia)), caminho, int(conteudo is not None),
         para_iso(T0), para_iso(T0)))
    conn.commit()
    return file_id


def anexar_mqd(conn, dados, chamado_id, detalhes: bytes = DETALHES, *, dia: int = 1) -> str:
    anexar(conn, dados, chamado_id, "endpoints.csv", ENDPOINTS, dia=dia)
    anexar(conn, dados, chamado_id, "xFapiList.csv", b"x-fapi-interaction-id\nabc\n", dia=dia)
    return anexar(conn, dados, chamado_id, "endpointDetails.csv", detalhes, dia=dia)


def mqd(config, dados) -> ColetorMqd:
    return ColetorMqd("mqd", config.fontes["mqd"], diretorio=dados)


def fvp(config, dados) -> ColetorFvp:
    return ColetorFvp("fvp", config.fontes["fvp"], diretorio=dados)


@pytest.fixture
def dados(tmp_path):
    pasta = tmp_path / "dados"
    pasta.mkdir()
    return pasta


def rodar(conn, coletor, agora: datetime = T0):
    (resultado,) = sincronizar(conn, [coletor], agora=agora)
    assert resultado.status == "sucesso", resultado.erro
    return resultado


def abertos(conn, origem: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM incidente WHERE origem = ? AND exemplo = 0 AND resolvido_em IS NULL "
                        "ORDER BY id", (origem,)).fetchall()


def problemas_abertos(conn, origem: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM problema WHERE origem = ? AND exemplo = 0 AND status = 'aberto'",
                        (origem,)).fetchall()


def metrica(conn, origem: str) -> sqlite3.Row:
    return conn.execute("SELECT * FROM metrica_fonte WHERE fonte_id = ? AND exemplo = 0 ORDER BY id DESC LIMIT 1",
                        (origem,)).fetchone()


def lacunas(conn, origem: str) -> list[str]:
    return json.loads(metrica(conn, origem)["detalhes"])["lacunas"]


# --- unitários: texto, rota e marca --------------------------------------------

def test_limpar_mascara_dados_pessoais_e_identificadores():
    texto = limpar(f"De {EMAIL}: consentimento urn:banco:C1DD33123 do recurso 3fa85f64-5717-4562-b3fc-2c963f66afa6, "
                   f"CPF {CPF}, CNPJ 12.345.678/0001-90, conta 12345678 | fim", 300)
    assert "@" not in texto and CPF not in texto and "12345678" not in texto and "|" not in texto
    assert texto.count("<id>") == 2 and texto.count("<documento>") == 2 and "<n>" in texto
    assert limpar("a" * 50, 10) == "a" * 10
    assert limpar("GetAccountsBalancesOASValidatorV2n4: x", 100, sem_versao=True) == "GetAccountsBalancesOASValidator: x"
    assert limpar("GetVariableIncomeIdentificationV1n3OASValidator", 100, sem_versao=True) == \
        "GetVariableIncomeIdentificationOASValidator"


def test_rota_da_url_troca_ids_por_marcadores_e_acha_a_familia():
    assert rota_da_url(f"https://{HOST}/marca/open-banking{CONTAS}", "get") == \
        ("GET /accounts/v2/accounts/{id}/transactions", "accounts")
    assert rota_da_url(f"https://{HOST}/open-banking/consents/v3/consents/urn:banco:C1DD33123") == \
        ("/consents/v3/consents/{id}", "consents")
    assert rota_da_url(f"https://{HOST}/outra/api/12345/x") == ("/outra/api/{id}/x", None)
    assert marca_da_url(DESCOBERTA) == "marcaficticia"
    assert marca_da_url("https://auth.banco-ficticio.com.br/sem-descoberta") is None
    assert marca_da_url(None) is None


# --- unitários: MQD ------------------------------------------------------------

def test_ler_mqd_uma_falha_por_linha_com_a_rota_do_endpoint():
    leitura = ler_mqd(DETALHES, ENDPOINTS)
    assert (leitura.formato, leitura.teste, leitura.nao_entendidas) == ("mqd_csv", "accounts", 0)
    assert [(f.rota, f.tipo, f.familia_api) for f in leitura.falhas] == [
        ("/accounts/v2/accounts/{accountId}/transactions", "data.codeISPB: Does not match pattern '^[0-9A-Z]{8}$'",
         "accounts"),
        ("/accounts/v2/accounts/{accountId}/transactions",
         "data.transactionAmount.currency: Invalid type. Expected: string, given: null", "accounts"),
    ]
    assert leitura.falhas[0].descricao.endswith(": 40 ocorrências (50 de 1.000 requisições com erro, 5,0%)")
    assert leitura.falhas[0].titulo == ("Erro de qualidade de dados em /accounts/v2/accounts/{accountId}/transactions: "
                                        "data.codeISPB: Does not match pattern '^[0-9A-Z]{8}$'")
    assert "1 ocorrência (" in leitura.falhas[1].descricao


def test_ler_mqd_aceita_ponto_e_virgula_bom_e_colunas_em_outra_ordem():
    detalhes = ("﻿TotalErrors;Error;Extra;Field;ID\n"
                "40;Does not match pattern '^[0-9A-Z]{8}$';x;data.codeISPB;EP-0-1\n"
                "1;Invalid type. Expected: string, given: null;y;data.transactionAmount.currency;EP-0-2\n").encode()
    endpoints = csv_endpoints(("EP-0", "accounts", "/accounts/v2/accounts/{accountId}/transactions", 1000, 50),
                              sep=";")
    assert ler_mqd(detalhes, endpoints).falhas == ler_mqd(DETALHES, ENDPOINTS).falhas


def test_ler_mqd_registra_o_que_nao_entendeu_e_recusa_colunas_faltando():
    leitura = ler_mqd(csv_detalhes(("EP-9-1", "data.x", "is required", 1)) + b",,,\n", ENDPOINTS)
    assert leitura.falhas[0].rota == "(endpoint não identificado)"
    assert leitura.nao_entendidas == 2
    assert "o ID 'EP-9-1' não está no endpoints.csv" in leitura.avisos[0]
    assert "sem campo nem erro" in leitura.avisos[1]

    sem_pontos = ler_mqd(DETALHES, None)
    assert sem_pontos.nao_entendidas == 1 and len(sem_pontos.falhas) == 2

    with pytest.raises(ErroLeitura, match="sem a coluna Error"):
        ler_mqd(b"ID,Field\nEP-0-1,data.x\n", ENDPOINTS)


# --- unitários: FVP ------------------------------------------------------------

def test_ler_fvp_json_falhas_com_a_rota_da_requisicao_anterior():
    leitura = ler_fvp_json(LOG_REPROVADO)
    assert (leitura.formato, leitura.teste, leitura.marca, leitura.resultado) == \
        (FORMATO_FVP_JSON, TESTE, "marcaficticia", "FAILED")
    assert leitura.executado_em == "2026-11-10T10:00:00Z"
    assert [(f.rota, f.tipo, f.familia_api) for f in leitura.falhas] == [
        ("GET /accounts/v2/accounts/{id}/transactions",
         "GetAccountTransactionsOASValidator: Field 'codeISPB' is required when field 'partieCnpjCpf' is present",
         "accounts"),
        ("GET /accounts/v2/accounts/{id}/transactions",
         "EnsureCpf: Documento <documento> de [e-mail removido] não confere", "accounts"),
    ]
    assert "(status obtido: 200)" in leitura.falhas[0].descricao
    assert leitura.falhas[0].titulo == (
        "FVP reprova GET /accounts/v2/accounts/{id}/transactions: GetAccountTransactionsOASValidator: Field 'codeISPB' "
        "is required when field 'partieCnpjCpf' is present")
    assert "@" not in leitura.falhas[1].descricao and CPF not in leitura.falhas[1].descricao
    # SUCCESS, 2 FAILURE, WARNING e o CheckAmountOfFailures, que conta como verificação mas não como falha
    assert (leitura.verificacoes, leitura.aprovadas) == (5, 1)
    assert leitura.nao_entendidas == 1 and "ESTRANHO" in leitura.avisos[0]


def test_ler_fvp_json_ordena_pelo_tempo_e_tira_url_e_host_da_mensagem():
    log = log_fvp([
        verificacao(3, "CallProtectedResource", "FAILURE",
                    f"Call to protected resource https://{HOST}/open-banking/customers/v2/personal/identifications"
                    f"?page=1 failed - {HOST}: System error"),
        requisicao(1, "/customers/v2/personal/identifications"),
    ])
    (falha,) = ler_fvp_json(log).falhas
    assert falha.rota == "GET /customers/v2/personal/identifications"
    assert falha.tipo == ("CallProtectedResource: Call to protected resource /customers/v2/personal/identifications "
                          "failed - <host>: System error")


def test_execucao_interrompida_ou_sem_resultado_vira_falha_da_execucao():
    interrompida = ler_fvp_json(log_fvp([requisicao(1, CONTAS), verificacao(2, "EnsureX")],
                                        status="INTERRUPTED", resultado="UNKNOWN"))
    assert [(f.rota, f.tipo) for f in interrompida.falhas] == [(TESTE, "execucao_interrompida")]
    assert interrompida.falhas[0].titulo == f"Execuções do FVP interrompidas sem falha registrada no log: {TESTE}"
    assert interrompida.resultado == "INTERRUPTED"
    da_execucao = ler_fvp_json(log_fvp([requisicao(1, CONTAS), verificacao(2, TESTE, "FAILURE", "Timeout")]))
    assert [(f.rota, f.familia_api) for f in da_execucao.falhas] == [(TESTE, None)]
    aprovada = ler_fvp_json(LOG_APROVADO)
    assert (aprovada.resultado, aprovada.falhas, aprovada.verificacoes, aprovada.aprovadas) == ("PASSED", [], 1, 1)
    estranho = ler_fvp_json(log_fvp([], resultado="QUEBRADO"))
    assert estranho.resultado == "UNKNOWN" and estranho.nao_entendidas == 1
    assert [f.tipo for f in estranho.falhas] == ["execucao_sem_resultado"]


def test_ler_fvp_html_chega_ao_mesmo_resultado_do_json():
    pelo_json, pelo_html = ler_fvp_json(LOG_REPROVADO), ler_fvp_html(log_html(LOG_REPROVADO))
    assert pelo_html.formato == FORMATO_FVP_HTML
    campos = ("falhas", "teste", "marca", "resultado", "verificacoes", "aprovadas", "nao_entendidas")
    assert {c: getattr(pelo_html, c) for c in campos} == {c: getattr(pelo_json, c) for c in campos}
    with pytest.raises(ErroLeitura):
        ler_fvp_html("<html><div class='log-entry-title log-src'></div></html>")


def test_ler_log_fvp_de_zip_json_e_html(tmp_path):
    def arquivo(nome: str, conteudo: bytes) -> Path:
        caminho = tmp_path / nome
        caminho.write_bytes(conteudo)
        return caminho

    assert ler_log_fvp(arquivo("completo.zip", zip_do_log(LOG_REPROVADO))).formato == FORMATO_FVP_JSON
    so_html = ler_log_fvp(arquivo("antigo.zip", zip_de(**{"log__html": log_html(LOG_REPROVADO), "a__png": b"x"})))
    assert so_html.formato == FORMATO_FVP_HTML and so_html.resultado == "FAILED"
    json_quebrado = zip_de(**{"test-log__json": b"{quebrado", "test-log__html": log_html(LOG_REPROVADO)})
    assert ler_log_fvp(arquivo("quebrado.zip", json_quebrado)).formato == FORMATO_FVP_HTML
    assert ler_log_fvp(arquivo("prints.zip", zip_de(**{"tela__png": b"x", "outro__json": {"a": 1}}))) is None
    assert ler_log_fvp(arquivo("solto.json", json.dumps(LOG_APROVADO).encode())).resultado == "PASSED"
    assert ler_log_fvp(arquivo("log.html", log_html(LOG_APROVADO).encode())).formato == FORMATO_FVP_HTML
    assert ler_log_fvp(arquivo("evidencia.pdf", b"%PDF")) is None

    dois = ler_log_fvp(arquivo("dois.zip", zip_de(**{"a__json": LOG_APROVADO, "b__json": LOG_REPROVADO})))
    assert (dois.resultado, len(dois.falhas), dois.verificacoes) == ("FAILED", 2, 6)

    with pytest.raises(ErroLeitura, match="zip inválido"):
        ler_log_fvp(arquivo("corrompido.zip", b"PK\x03\x04 nada"))
    with pytest.raises(ErroLeitura, match="JSON inválido"):
        ler_log_fvp(arquivo("so_quebrado.zip", zip_de(**{"test-log__json": b"{quebrado"})))


def test_parametros_dos_coletores_sao_validados():
    padrao = ColetorFvp("fvp", FonteConfig(nome="FVP"))
    assert padrao.parametros.categorias == ["Conformidade / Ferramenta de Validação em Produção"]
    assert (padrao.item, ColetorMqd("mqd", FonteConfig(nome="MQD")).item) == ("2.2 II", "2.5")
    assert ColetorMqd("mqd", FonteConfig(nome="MQD", parametros={"item": "2.6.1"})).item == "2.6.1"
    with pytest.raises(ValidationError):
        ColetorMqd("mqd", FonteConfig(nome="MQD", parametros={"categorias": ["x"], "pasta": "y"}))
    with pytest.raises(ValidationError):
        ColetorMqd("mqd", FonteConfig(nome="MQD", parametros={"categorias": []}))


# --- integrados: coletor, núcleo e métricas no SQLite --------------------------

def test_anexo_do_mqd_gera_os_incidentes_esperados(conn, config, dados):
    chamado(conn, 101, CATEGORIA_MQD)
    file_id = anexar_mqd(conn, dados, 101)
    chamado(conn, 900, ("Incidentes", "Outra coisa"))
    anexar_mqd(conn, dados, 900)

    resultado = rodar(conn, mqd(config, dados))
    assert (resultado.itens_novos, resultado.deteccoes) == (1, 2)
    incidentes = abertos(conn, "mqd")
    assert {(i["escopo"], i["evidencia_tipo"], i["evidencia_id"], i["familia_api"]) for i in incidentes} == \
        {("mqd:chamado/101", "anexo", f"101/{file_id}", "accounts")}
    assert incidentes[0]["descricao"].endswith("· chamado #101, execução de 01/11/2026")
    assert (incidentes[0]["item"], incidentes[0]["referencia"]) == ("2.5", "chamado:101")
    assert incidentes[0]["ocorrido_em"] == para_iso(T0.replace(day=1))   # a data do log
    assert incidentes[0]["problema_id"] is not None and incidentes[0]["triado_por"] == "coleta"
    m = metrica(conn, "mqd")
    assert (m["completude_numerador"], m["completude_denominador"], m["aderencia_tipo"]) == (1, 1, "contagem")
    assert lacunas(conn, "mqd") == []


def test_resolver_uma_falha_derruba_o_total_de_10_para_9(conn, config, dados):
    chamado(conn, 101, CATEGORIA_MQD)
    anexar_mqd(conn, dados, 101, detalhes_com(10), dia=1)
    rodar(conn, mqd(config, dados))
    assert (len(abertos(conn, "mqd")), len(problemas_abertos(conn, "mqd"))) == (10, 10)

    anexar_mqd(conn, dados, 101, detalhes_com(9), dia=8)
    resultado = rodar(conn, mqd(config, dados), T0 + timedelta(days=7))
    assert resultado.itens_alterados == 1
    assert (len(abertos(conn, "mqd")), len(problemas_abertos(conn, "mqd"))) == (9, 9)
    resolvido = conn.execute("SELECT tipo FROM incidente WHERE origem = 'mqd' AND resolvido_em IS NOT NULL").fetchall()
    assert [r["tipo"] for r in resolvido] == ["data.campo9: is required"]


def test_mesma_falha_em_dois_chamados_cai_no_mesmo_problema(conn, config, dados):
    for chamado_id in (101, 102):
        chamado(conn, chamado_id, CATEGORIA_MQD)
        anexar_mqd(conn, dados, chamado_id)
    rodar(conn, mqd(config, dados))
    assert len(abertos(conn, "mqd")) == 4
    problemas = problemas_abertos(conn, "mqd")
    assert len(problemas) == 2 and {p["item"] for p in problemas} == {"2.5"}
    por_problema = Counter(i["problema_id"] for i in abertos(conn, "mqd"))
    assert sorted(por_problema.values()) == [2, 2]
    assert {i["referencia"] for i in abertos(conn, "mqd")} == {"chamado:101", "chamado:102"}
    assert metrica(conn, "mqd")["problemas_abertos"] == 2


def test_prazo_do_chamado_vira_prazo_regulatorio_do_incidente_e_o_menor_do_problema(conn, config, dados):
    """#17: o prazo do chamado é o prazo regulatório da falha; o do problema é o menor entre os incidentes."""
    chamado(conn, 101, CATEGORIA_MQD, prazo_em=para_iso(T0 - timedelta(days=3)))
    chamado(conn, 102, CATEGORIA_MQD, prazo_em=para_iso(T0 + timedelta(days=40)))
    for chamado_id in (101, 102):
        anexar_mqd(conn, dados, chamado_id)
    chamado(conn, 103, CATEGORIA_FVP, prazo_em=para_iso(T0 + timedelta(days=40)))
    anexar(conn, dados, 103, "evidencias.zip", zip_do_log(LOG_REPROVADO))
    sincronizar(conn, [mqd(config, dados), fvp(config, dados)], agora=T0)

    prazos = {(i["escopo"], i["prazo_regulatorio"]) for i in abertos(conn, "mqd")}
    assert prazos == {("mqd:chamado/101", para_iso(T0 - timedelta(days=3))),
                      ("mqd:chamado/102", para_iso(T0 + timedelta(days=40)))}   # sem escopo de prazo à parte
    assert {p["prazo_regulatorio"] for p in problemas_abertos(conn, "mqd")} == {para_iso(T0 - timedelta(days=3))}
    assert {p["prazo_regulatorio"] for p in problemas_abertos(conn, "fvp")} == {para_iso(T0 + timedelta(days=40))}
    assert {i["item"] for i in abertos(conn, "fvp")} == {"2.2 II"}

    chamado(conn, 101, CATEGORIA_MQD, status="Encerrado", prazo_em=para_iso(T0 - timedelta(days=3)))
    sincronizar(conn, [mqd(config, dados), fvp(config, dados)], agora=T0 + timedelta(days=20))
    assert {p["prazo_regulatorio"] for p in problemas_abertos(conn, "mqd")} == {para_iso(T0 + timedelta(days=40))}


def test_chamado_encerrado_sumido_ou_fora_da_categoria_resolve_os_incidentes(conn, config, dados):
    vencido = para_iso(T0 - timedelta(days=1))
    for chamado_id in (101, 102, 103):
        chamado(conn, chamado_id, CATEGORIA_FVP, prazo_em=vencido)
        anexar(conn, dados, chamado_id, "evidencias.zip", zip_do_log(LOG_REPROVADO))
    rodar(conn, fvp(config, dados))
    assert len(abertos(conn, "fvp")) == 6  # duas falhas de cada chamado

    chamado(conn, 101, CATEGORIA_FVP, status="Encerrado", prazo_em=vencido)
    chamado(conn, 102, CATEGORIA_FVP, visivel=0, prazo_em=vencido)
    chamado(conn, 103, ("Incidentes", "Outra coisa"), prazo_em=vencido)
    rodar(conn, fvp(config, dados), T0 + timedelta(days=1))
    assert abertos(conn, "fvp") == []
    assert [r["chamado_id"] for r in conn.execute("SELECT chamado_id FROM leitura_log WHERE fonte_id = 'fvp'")] == [101]


def test_log_aguardando_ou_com_erro_deixa_o_escopo_intacto(conn, config, dados):
    chamado(conn, 101, CATEGORIA_FVP)
    anexar(conn, dados, 101, "evidencias.zip", zip_do_log(LOG_REPROVADO), dia=1)
    rodar(conn, fvp(config, dados))
    antes = [i["id"] for i in abertos(conn, "fvp")]
    assert len(antes) == 2

    anexar(conn, dados, 101, "nova.zip", b"PK\x03\x04 quebrado", dia=2)
    rodar(conn, fvp(config, dados), T0 + timedelta(days=1))
    assert [i["id"] for i in abertos(conn, "fvp")] == antes
    (erro,) = lacunas(conn, "fvp")
    assert erro.startswith("Chamado #101, nova.zip: zip inválido")
    assert metrica(conn, "fvp")["completude_numerador"] == 0

    anexar(conn, dados, 101, "mais_nova.zip", None, dia=3)
    rodar(conn, fvp(config, dados), T0 + timedelta(days=2))
    assert [i["id"] for i in abertos(conn, "fvp")] == antes
    assert lacunas(conn, "fvp") == ["1 log aguardando o download no Service Desk"]

    # O erro do download feito pelo Service Desk aparece no card do FVP, que é o dono do chamado.
    conn.execute("UPDATE anexo SET tentativas = 2, erro = 'HTTP 404 no download' WHERE nome = 'mais_nova.zip'")
    conn.commit()
    rodar(conn, fvp(config, dados), T0 + timedelta(days=2, hours=1))
    assert lacunas(conn, "fvp") == ["Chamado #101, mais_nova.zip: HTTP 404 no download",
                                    "1 log aguardando o download no Service Desk"]

    caminho = dados / "service_desk/anexos/101/101_mais_nova.zip_3__mais_nova.zip"
    caminho.write_bytes(zip_do_log(LOG_APROVADO))
    conn.execute("UPDATE anexo SET baixado = 1 WHERE nome = 'mais_nova.zip'")
    conn.commit()
    rodar(conn, fvp(config, dados), T0 + timedelta(days=3))
    assert abertos(conn, "fvp") == [] and lacunas(conn, "fvp") == []


def test_completude_e_aderencia_do_fvp(conn, config, dados):
    chamado(conn, 101, CATEGORIA_FVP)
    anexar(conn, dados, 101, "aprovado.zip", zip_do_log(LOG_APROVADO))
    chamado(conn, 102, (*CATEGORIA_FVP, "Contas"))
    anexar(conn, dados, 102, "reprovado.zip", zip_do_log(LOG_REPROVADO))
    chamado(conn, 103, CATEGORIA_FVP)
    anexar(conn, dados, 103, "tela.png", b"\x89PNG")
    chamado(conn, 104, CATEGORIA_FVP, encerrado_em=para_iso(T0))
    anexar(conn, dados, 104, "antigo.zip", zip_do_log(LOG_APROVADO))
    chamado(conn, 105, CATEGORIA_MQD)
    anexar(conn, dados, 105, "evidencias.zip", zip_do_log(LOG_REPROVADO))
    chamado(conn, 106, CATEGORIA_FVP)                   # lido pelo Service Desk, sem nenhum anexo
    chamado(conn, 107, CATEGORIA_FVP, anexos_lidos=0)   # o Service Desk ainda não leu os anexos

    rodar(conn, fvp(config, dados))
    m = metrica(conn, "fvp")
    # 103 e 106 não têm log, mas foram verificados: contam na completude e ficam nos avisos.
    assert (m["completude_numerador"], m["completude_denominador"]) == (5, 6)
    assert (m["aderencia_tipo"], m["aderencia"]) == ("calculada", 0.5)  # 101 aprovado e 102 reprovado; 104 encerrado
    detalhes = json.loads(m["detalhes"])
    assert detalhes["resultados"] == {"PASSED": 1, "FAILED": 1}
    assert (detalhes["verificacoes"], detalhes["verificacoes_aprovadas"]) == (6, 2)
    assert (detalhes["verificados"], detalhes["sem_log"], detalhes["anexos_nao_lidos"]) == (5, 2, 1)
    assert detalhes["lacunas"] == ["1 chamado com os anexos ainda não lidos no Service Desk",
                                   "1 linha não entendida nos logs"]
    assert detalhes["avisos"] == ["2 chamados abertos sem o log do teste anexado"]
    assert "observacoes" not in detalhes


def test_chamado_sem_log_vira_incidente_a_triar_e_sai_quando_o_log_chega(conn, config, dados):
    chamado(conn, 101, CATEGORIA_FVP, prazo_em=para_iso(T0 - timedelta(days=3)), aberto_em=para_iso(T0 - timedelta(days=9)))
    chamado(conn, 102, CATEGORIA_FVP, prazo_em=para_iso(T0 + timedelta(days=40)))
    chamado(conn, 103, CATEGORIA_FVP, anexos_lidos=0)          # não dá para saber se tem log
    chamado(conn, 104, CATEGORIA_FVP, status="Encerrado")      # encerrado sem log não é incidente
    chamado(conn, 105, CATEGORIA_MQD)
    anexar(conn, dados, 105, "endpoints.csv", ENDPOINTS)       # o MQD sem o endpointDetails.csv
    sincronizar(conn, [mqd(config, dados), fvp(config, dados)], agora=T0)

    sem_log = [i for i in abertos(conn, "fvp") if i["tipo"] == "chamado_sem_log"]
    assert [(i["escopo"], i["rota"], i["evidencia_id"]) for i in sem_log] == [
        ("fvp:chamado/101", "Conformidade / Ferramenta de Validação em Produção", "101"),
        ("fvp:chamado/102", "Conformidade / Ferramenta de Validação em Produção", "102")]
    assert sem_log[0]["descricao"] == "Chamado #101 sem o log do teste anexado: Chamado fictício 101"
    assert sem_log[0]["titulo"] == "Chamado fictício 101"      # o nome do incidente é o título do chamado
    # Cada um espera triagem: sem problema, com o item, a referência e a abertura do chamado.
    assert [(i["problema_id"], i["triado_por"], i["item"], i["referencia"]) for i in sem_log] == [
        (None, None, "2.2 II", "chamado:101"), (None, None, "2.2 II", "chamado:102")]
    assert sem_log[0]["ocorrido_em"] == para_iso(T0 - timedelta(days=9))
    assert sem_log[0]["prazo_regulatorio"] == para_iso(T0 - timedelta(days=3))
    assert problemas_abertos(conn, "fvp") == []
    assert (metrica(conn, "fvp")["problemas_abertos"], metrica(conn, "fvp")["a_triar"]) == (0, 2)
    assert json.loads(metrica(conn, "fvp")["detalhes"])["avisos"] == ["2 chamados abertos sem o log do teste anexado"]
    (do_mqd,) = abertos(conn, "mqd")
    assert (do_mqd["escopo"], do_mqd["tipo"], do_mqd["item"]) == ("mqd:chamado/105", "chamado_sem_log", "2.5")
    assert do_mqd["descricao"].startswith("Chamado #105 sem o endpointDetails.csv anexado")
    assert json.loads(metrica(conn, "mqd")["detalhes"])["avisos"] == [
        "1 chamado aberto sem o endpointDetails.csv anexado"]

    anexar(conn, dados, 101, "evidencias.zip", zip_do_log(LOG_APROVADO))
    chamado(conn, 103, CATEGORIA_FVP)                          # o Service Desk leu: não tem log
    rodar(conn, fvp(config, dados), T0 + timedelta(days=1))
    assert [i["escopo"] for i in abertos(conn, "fvp") if i["tipo"] == "chamado_sem_log"] == [
        "fvp:chamado/102", "fvp:chamado/103"]
    assert conn.execute("SELECT resolvido_em IS NOT NULL FROM incidente WHERE escopo = 'fvp:chamado/101'"
                        ).fetchone()[0] == 1


def test_falha_do_log_traz_item_referencia_e_ocorrencia_e_o_log_aguardando_nao_cria_incidente(conn, config, dados):
    chamado(conn, 101, CATEGORIA_FVP, prazo_em=para_iso(T0 + timedelta(days=5)))
    anexar(conn, dados, 101, "evidencias.zip", None)            # o log ainda não foi baixado
    rodar(conn, fvp(config, dados))
    assert abertos(conn, "fvp") == []                           # nem o do prazo: ele não existe mais

    anexar(conn, dados, 101, "evidencias.zip", zip_do_log(LOG_REPROVADO), dia=3, file_id="novo")
    conn.execute("DELETE FROM anexo WHERE chamado_id = 101 AND file_id != 'novo'")
    conn.commit()
    rodar(conn, fvp(config, dados), T0 + timedelta(days=6))
    incidentes = abertos(conn, "fvp")
    assert incidentes and {(i["escopo"], i["item"], i["referencia"]) for i in incidentes} == {
        ("fvp:chamado/101", "2.2 II", "chamado:101")}
    assert {i["prazo_regulatorio"] for i in incidentes} == {para_iso(T0 + timedelta(days=5))}
    assert {i["ocorrido_em"] for i in incidentes} == {i["ocorrido_em"] for i in incidentes[:1]}
    assert all(i["problema_id"] is not None for i in incidentes)

    chamado(conn, 101, CATEGORIA_FVP, status="Encerrado", prazo_em=para_iso(T0 + timedelta(days=5)))
    rodar(conn, fvp(config, dados), T0 + timedelta(days=7))
    assert abertos(conn, "fvp") == []


def test_fvp_sem_chamado_aberto_lido_fica_em_contagem(conn, config, dados):
    rodar(conn, fvp(config, dados))
    m = metrica(conn, "fvp")
    assert (m["completude_numerador"], m["completude_denominador"], m["aderencia_tipo"]) == (0, 0, "contagem")
    assert lacunas(conn, "fvp") == ["Nenhum chamado desta categoria no Service Desk ainda"]


def test_nenhum_dado_pessoal_do_log_chega_ao_banco(conn, config, dados):
    chamado(conn, 101, CATEGORIA_FVP)
    anexar(conn, dados, 101, "evidencias.zip", zip_do_log(LOG_REPROVADO))
    chamado(conn, 102, CATEGORIA_FVP)
    anexar(conn, dados, 102, "antigo.zip", zip_de(**{"log__html": log_html(LOG_REPROVADO)}))
    rodar(conn, fvp(config, dados))

    textos = []
    for tabela in ("incidente", "problema", "leitura_log", "metrica_fonte", "coleta"):
        textos += [" ".join(str(v) for v in linha) for linha in conn.execute(f"SELECT * FROM {tabela}")]
    tudo = "\n".join(textos)
    for proibido in ("@", CPF, "12345678909", "eyJ", "usuario-ficticio", HOST, "3fa85f64", "C1DD33123"):
        assert proibido not in tudo, proibido


# --- funcional: o card do FVP sincroniza com o coletor real --------------------

@pytest.mark.funcional
def test_card_do_fvp_sincroniza_o_coletor_real(tmp_path):
    from tests.test_funcional import _porta_livre

    ambiente = {k: v for k, v in os.environ.items() if k != "SENTINELA_SOMENTE_EXEMPLO"}
    ambiente["SENTINELA_DATA"] = str(tmp_path)
    subprocess.run([sys.executable, "-m", "sentinela.cli", "seed"], cwd=RAIZ, env=ambiente,
                   check=True, capture_output=True)
    conn = criar_banco(tmp_path / "sentinela.db")
    for chamado_id in (101, 102):
        chamado(conn, chamado_id, CATEGORIA_FVP, prazo_em="2026-01-10T02:59:59Z")
        anexar(conn, tmp_path, chamado_id, "evidencias.zip", zip_do_log(LOG_REPROVADO))
    chamado(conn, 103, CATEGORIA_FVP)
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
        assert httpx.post(f"{base}/api/sync", params={"fonte": "fvp"}).status_code == 202
        for _ in range(100):
            execucao = httpx.get(f"{base}/api/sync").json()["execucao"]
            if execucao["status"] == "concluida":
                break
            time.sleep(0.1)
        assert [(f["fonte_id"], f["status"]) for f in execucao["fontes"]] == [("fvp", "sucesso")]

        def card() -> dict:
            return next(f for f in httpx.get(f"{base}/api/resumo").json()["fontes"] if f["id"] == "fvp")

        # #32: as duas falhas se repetem nos dois chamados e caem em 2 problemas; o 103, sem log, espera triagem.
        fvp_card = card()
        assert (fvp_card["exemplo"], fvp_card["sincronizavel"]) == (False, True)
        assert (fvp_card["problemas_abertos"], fvp_card["a_triar"]) == (2, 1)
        assert fvp_card["avisos"] == ["1 chamado aberto sem o log do teste anexado"]
        assert fvp_card["observacoes"] == []
        assert (fvp_card["completude_numerador"], fvp_card["completude_denominador"]) == (3, 3)
        incidentes = httpx.get(f"{base}/api/incidentes", params={"origem": "fvp"}).json()
        a_triar = [i for i in incidentes["incidentes"] if i["problema_id"] is None]
        assert [i["titulo"] for i in a_triar] == ["Chamado fictício 103"]
    finally:
        processo.terminate()
        processo.wait(timeout=10)
