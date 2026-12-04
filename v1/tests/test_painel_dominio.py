"""#63: o painel do domínio, pelo domínio, pela BU ou pela squad. A massa é fictícia: dois domínios (contas e crédito),
cada um com uma rota, uma squad e uma BU inventadas, as métricas do Dynatrace, as falhas de campo dos logs, o IQF, um
contrato do portal com um YAML mínimo e um plano de adequação. O filtro de um domínio nunca mostra o outro."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from sentinela.agenda import ParametrosAgenda
from sentinela.app import criar_app
from sentinela.config import carregar_dominios
from sentinela.nucleo.motor import Deteccao, registrar_deteccoes
from sentinela.painel_dominio import (
    _propriedades,
    chave_do_incidente,
    painel_dominio,
    situacao_da_rota,
)
from sentinela.portal import FiltrosGlobais
from sentinela.visao_incidentes import carregar_classificacao
from tests.test_qualidade import CONTAS, EMPRESTIMOS, PCM_EMPRESTIMOS, iqd, mapa_de_dominios

CONFIG_REPO = Path(__file__).resolve().parent.parent / "config" / "fontes.yaml"
T0 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
CONTRATO = """
openapi: 3.0.0
components:
  schemas:
    RespostaSaldo:
      type: object
      required: [data]
      properties:
        data:
          type: object
          properties:
            valorFicticio: {type: number}
            moedaFicticia: {type: string}
            dataFicticia:
              allOf:
                - type: object
                  properties:
                    diaFicticio: {type: string}
"""


# --- unitário -----------------------------------------------------------------------------------------------------------

def test_situacao_da_rota_pela_disponibilidade_qualidade_e_ocorrencias():
    base = dict(disponibilidade=99.9, dias_abaixo=0, meta=99.5, problema_dynatrace=False, qualidade_situacao=None,
                outras_ocorrencias=0, medida=True)
    assert situacao_da_rota(**base) == ("ok", [])
    assert situacao_da_rota(**{**base, "medida": False, "disponibilidade": None}) == ("sem_medicao", [])
    situacao, motivos = situacao_da_rota(**{**base, "disponibilidade": 99.1, "outras_ocorrencias": 2})
    assert situacao == "em_risco"
    assert motivos == ["disponibilidade de 99,1% no período, abaixo da meta de 99,5%", "2 ocorrências abertas"]
    assert situacao_da_rota(**{**base, "problema_dynatrace": True})[0] == "em_risco"
    assert situacao_da_rota(**{**base, "qualidade_situacao": "nao_conforme"})[0] == "em_risco"
    assert situacao_da_rota(**{**base, "dias_abaixo": 1}) == (
        "em_atencao", ["1 dia com a disponibilidade abaixo da meta"])
    assert situacao_da_rota(**{**base, "qualidade_situacao": "em_atencao"})[0] == "em_atencao"
    assert situacao_da_rota(**{**base, "medida": False, "disponibilidade": None, "outras_ocorrencias": 1})[0] == (
        "em_atencao")


def test_chave_do_incidente_e_campos_do_contrato(tmp_path):
    assert chave_do_incidente(f"{CONTAS} · P-123") == "/open-banking/accounts/v2/accounts/{}/balances"
    assert chave_do_incidente("GET /loans/v2/contracts") == "/open-banking/loans/v2/contracts"
    assert chave_do_incidente("Chamado fictício") is None
    arquivo = tmp_path / "contrato.yaml"
    arquivo.write_text(CONTRATO, encoding="utf-8")
    assert _propriedades(arquivo) == {"data", "valorFicticio", "moedaFicticia", "dataFicticia", "diaFicticio"}
    assert _propriedades(tmp_path / "ausente.yaml") is None


# --- integrado ----------------------------------------------------------------------------------------------------------

def deteccao(conn, escopo: str, origem: str, rota: str, tipo: str, dias: int, *, item: str | None = None,
             familia: str | None = None) -> None:
    momento = T0 - timedelta(days=dias)
    registrar_deteccoes(conn, escopo, [Deteccao(origem=origem, rota=rota, tipo=tipo, item=item, familia_api=familia,
                                                ocorrido_em=momento.strftime("%Y-%m-%dT%H:%M:%SZ"))], agora=momento)


def massa(conn, dados: Path) -> None:
    mapa_de_dominios(conn)
    conn.execute("UPDATE rota_dominio SET squad = 'Squad Contas Fictícia', bu = 'BU Varejo Fictícia', "
                 "componente = 'comp-contas' WHERE dominio = 'contas'")
    conn.execute("UPDATE rota_dominio SET squad = 'Squad Crédito Fictícia', bu = 'BU Crédito Fictícia', "
                 "componente = 'comp-credito' WHERE dominio = 'credito'")
    # Dynatrace: contas abaixo da meta no período; crédito acima
    conn.execute("INSERT INTO interno_leitura (fonte_id, arquivo, linhas, exemplo, lido_em) "
                 "VALUES ('dynatrace', 'metricas', 4, 0, '2026-11-23T10:00:00Z')")
    for dias in (1, 2):
        dia = (T0 - timedelta(days=dias)).date().isoformat()
        conn.execute("INSERT INTO dynatrace_metrica (dia, rota, metodo, requisicoes, erros, disponibilidade, "
                     "latencia_p95_ms) VALUES (?, ?, 'GET', 1000, 20, 98.0, 800)", (dia, CONTAS))
        conn.execute("INSERT INTO dynatrace_metrica (dia, rota, metodo, requisicoes, erros, disponibilidade, "
                     "latencia_p95_ms) VALUES (?, ?, 'GET', 3000, 0, NULL, 400)", (dia, EMPRESTIMOS))
    # logs: uma falha de nulo crítico e uma de payload inválido em contas; uma de consistência em crédito
    deteccao(conn, "mqd:chamado/1", "mqd", "/accounts/v2/accounts/{accountId}/balances",
             "data.valorFicticio: valorFicticio is required", 3, item="2.5", familia="accounts")
    deteccao(conn, "mqd:chamado/2", "mqd", "/accounts/v2/accounts/{accountId}/balances",
             "data.moedaFicticia: moedaFicticia does not match the enum", 3, item="2.5", familia="accounts")
    deteccao(conn, "fvp:chamado/3", "fvp", PCM_EMPRESTIMOS,
             "VerificacaoFicticia: Field 'codigoFicticio' is required when field 'outro' is present", 2,
             item="2.2 II", familia="loans")
    # IQF de outubro das duas famílias
    iqd(conn, "2026-10", 97.0, [("accounts", 99.0, 3000, 30), ("loans", 90.0, 1000, 100)])
    # o contrato do portal de contas, com o YAML em data/
    (dados / "catalogo").mkdir(parents=True)
    (dados / "catalogo" / "contas.yaml").write_text(CONTRATO, encoding="utf-8")
    conn.execute("INSERT INTO api_familia (id, pagina_id, nome, atualizado_em) VALUES (1, 'p1', 'Contas', 'x')")
    conn.execute("INSERT INTO api_endpoint (familia_id, pagina_api_id, nome, caminho, versao, pagina_tecnica_id, "
                 "yaml_baixado, yaml_arquivo, yaml_sha256, criado_em, atualizado_em) VALUES (1, 'a1', "
                 "'API Contas Fictícia', '/open-banking/accounts/v2', '2.4.0', 't1', 1, 'catalogo/contas.yaml', "
                 "'sha-ficticio', 'x', 'x')")
    # o plano de adequação do 2.5 (contas tem ocorrência aberta nele) e um do 2.4 (ninguém tem)
    conn.execute("INSERT INTO plano_adequacao_leitura (id, linhas, lido_em) VALUES (1, 4, '2026-11-23T10:00:00Z')")
    for chamado in ("900001", "900002"):
        conn.execute("INSERT INTO plano_adequacao (chamado, categoria, solicitado_em, em_andamento, lido_em) "
                     "VALUES (?, 'Plano Fictício', '2026-06-01', 1, '2026-11-23T10:00:00Z')", (chamado,))
    for chamado, item, situacao, prazo in (("900001", "2.5", "atrasada", "2026-10-31"),
                                           ("900001", "2.5", "pendente", "2026-12-15"),
                                           ("900001", "2.5", "concluida", "2026-09-30"),
                                           ("900002", "2.4", "atrasada", "2026-10-15")):
        conn.execute("INSERT INTO plano_adequacao_entrega (chamado, item, item_texto, situacao, prazo) "
                     "VALUES (?, ?, ?, ?, ?)", (chamado, item, f"{item}. Item fictício", situacao, prazo))


def painel(conn, dados: Path, **filtros) -> dict:
    return painel_dominio(conn, carregar_dominios(), carregar_classificacao(), None, ParametrosAgenda(),
                          FiltrosGlobais(**filtros), T0, dados=dados)


def test_painel_do_dominio_nao_vaza_o_outro(conn, tmp_path):
    massa(conn, tmp_path)
    contas = painel(conn, tmp_path, dominio="contas")
    assert contas["escopo"]["titulo"] == next(d.nome for d in carregar_dominios().dominios if d.id == "contas")
    assert [r["rota"] for r in contas["rotas"]] == [CONTAS]
    rota = contas["rotas"][0]
    assert (rota["situacao"], rota["squad"], round(rota["disponibilidade"], 1), rota["p95_ms"]) == (
        "em_risco", "Squad Contas Fictícia", 98.0, 800)
    assert rota["ocorrencias"] == 2
    indicadores = {i["id"]: i for i in contas["indicadores"]}
    assert (indicadores["disponibilidade"]["valor"], indicadores["disponibilidade"]["faixa"]) == (98.0, "vermelho")
    assert indicadores["rotas_em_risco"]["valor"] == 1
    assert (indicadores["completude"]["valor"], indicadores["completude"]["faixa"]) == (99.0, "verde")
    # o contrato: 5 campos no YAML, 1 ausente (nulo crítico) e 1 divergente (payload inválido)
    assert contas["contrato"] == {"campos": 5, "ok": 3, "ausentes": 1, "divergentes": 1, "contratos": 1}
    assert [c["api"] for c in contas["qualidade"]["contratos"]] == ["/open-banking/accounts/v2"]
    assert {c["campo"] for c in contas["qualidade"]["campos"]} == {"data.valorFicticio", "data.moedaFicticia"}
    assert [f["familia"] for f in contas["qualidade"]["iqf"]] == ["accounts"]
    # planos: só o plano do 2.5, numa linha, com as duas entregas em aberto e o progresso do plano
    assert contas["itens_do_escopo"] == ["2.5"]
    assert [(a["referencia"], a["situacao"], a["prazo"], a["progresso"]) for a in contas["planos"]] == [
        ("Chamado 900001", "atrasada", "2026-10-31", 33)]
    assert contas["planos"][0]["acao"].endswith("2 entregas em aberto, 1 atrasada")
    assert {p["dominio"] for p in contas["incidentes"]["principais"]} <= {"contas"}

    credito = painel(conn, tmp_path, dominio="credito")
    assert [r["rota"] for r in credito["rotas"]] == [EMPRESTIMOS]
    assert credito["rotas"][0]["situacao"] == "em_atencao"     # só a falha do FVP aberta
    assert round(credito["rotas"][0]["disponibilidade"], 2) == 100.0   # sem a coluna, pelos erros
    assert {c["campo"] for c in credito["qualidade"]["campos"]} == {"codigoFicticio"}
    assert [f["familia"] for f in credito["qualidade"]["iqf"]] == ["loans"]
    assert credito["planos"] == [] and credito["itens_do_escopo"] == ["2.2 II"]
    assert credito["qualidade"]["contratos"][0]["campos"] is None   # sem o contrato do portal
    assert {p["dominio"] for p in credito["incidentes"]["principais"]} <= {"credito"}


def test_painel_pela_squad_e_pela_bu_e_sem_escopo(conn, tmp_path):
    massa(conn, tmp_path)
    squad = painel(conn, tmp_path, squad="Squad Crédito Fictícia")
    assert squad["escopo"]["por_responsavel"] is True
    assert squad["escopo"]["dominios"] == [{"id": "credito", "nome": squad["escopo"]["dominios"][0]["nome"]}]
    assert [r["rota"] for r in squad["rotas"]] == [EMPRESTIMOS]
    assert squad["qualidade"]["indicadores"] == []   # os da tela Qualidade são do domínio, não da squad
    bu = painel(conn, tmp_path, bu="BU Varejo Fictícia")
    assert [r["rota"] for r in bu["rotas"]] == [CONTAS]
    nenhuma = painel(conn, tmp_path, squad="Squad Inexistente")
    assert (nenhuma["rotas"], nenhuma["planos"], nenhuma["qualidade"]["campos"]) == ([], [], [])
    assert nenhuma["indicadores"][0]["valor"] is None
    sem = painel(conn, tmp_path)
    assert sem["escopo"] is None
    por_id = {d["id"]: d for d in sem["dominios"]}
    assert (por_id["contas"]["rotas"], por_id["contas"]["squads"], por_id["credito"]["rotas"]) == (1, 1, 1)


def test_dynatrace_de_exemplo_marcado_e_fonte_real_esconde_a_massa(conn, tmp_path):
    massa(conn, tmp_path)
    conn.execute("UPDATE interno_leitura SET exemplo = 1 WHERE fonte_id = 'dynatrace'")
    marcado = painel_dominio(conn, carregar_dominios(), carregar_classificacao(), None, ParametrosAgenda(),
                             FiltrosGlobais(dominio="contas"), T0, dados=tmp_path, origens_exemplo={"dynatrace"})
    assert marcado["fontes"]["dynatrace"] == "exemplo"
    assert {i["id"]: i["exemplo"] for i in marcado["indicadores"]}["disponibilidade"] is True
    # a fonte já com coleta real (fora de origens_exemplo): a massa não aparece
    real = painel(conn, tmp_path, dominio="contas")
    assert real["fontes"]["dynatrace"] is None
    assert real["rotas"][0]["disponibilidade"] is None


def test_api_do_painel_do_dominio(caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    resposta = cliente.get("/api/painel-dominio", params={"periodo": "7d", "dominio": "credito"})
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert {"escopo", "indicadores", "contrato", "rotas", "qualidade", "demandas", "incidentes", "planos",
            "regra_situacao"} <= set(corpo)
    assert [i["id"] for i in corpo["indicadores"]] == ["disponibilidade", "latencia", "completude", "rotas_em_risco"]
    assert cliente.get("/api/painel-dominio").json()["escopo"] is None
    resposta = cliente.get("/api/painel-dominio", params={"dominio": "inexistente"})
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "Domínio inexistente: inexistente.")
