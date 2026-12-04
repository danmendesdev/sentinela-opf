"""Cobertura e gaps por domínio (#61): a exigência pelo perfil, a prioridade, as famílias de uma certificação e a tela
com diretório, catálogo, cruzamento, desconformidades e certificações fictícios (marcas e participantes inventados,
famílias públicas do diretório)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinela.agenda import NomesDeDominio
from sentinela.app import criar_app
from sentinela.cobertura import (
    PerfilPadrao,
    carregar_perfil_padrao,
    chave_de_oferta,
    cobertura,
    familias_da_certificacao,
    ofertada,
    prioridade,
    status_dos_gaps,
)
from sentinela.config import carregar_dominios

CONFIG_REPO = Path(__file__).resolve().parent.parent / "config" / "fontes.yaml"
HOJE = date(2026, 11, 24)
MOMENTO = "2026-11-24T10:00:00Z"
UNIVERSO = {"accounts", "loans", "financings", "consents", "resources", "customers-personal", "admin",
            "channels_branches", "opendata-loans_personal-loans", "opendata-loans_business-loans",
            "opendata-creditcards_personal-credit-cards", "opendata-creditcards_business-credit-cards",
            "credit-cards-accounts", "opendata-pension_survival-coverages", "opendata-pension_risk-coverages"}


# --- unitário -----------------------------------------------------------------------------------------------------------

def test_prioridade_pelo_prazo_do_marco():
    assert prioridade(date(2026, 11, 23), HOJE) == "alta"
    assert prioridade(HOJE, HOJE) == "media"
    assert prioridade(date(2027, 2, 22), HOJE) == "media"      # 90 dias
    assert prioridade(date(2027, 2, 23), HOJE) == "baixa"      # 91 dias
    assert prioridade(None, HOJE) == "baixa"


def test_status_da_familia_pelos_gaps():
    assert status_dos_gaps([]) == "ok"
    assert status_dos_gaps([{"externo": True}, {"externo": True}]) == "dependencia_externa"
    assert status_dos_gaps([{"externo": True}, {"externo": False}]) == "desvio"


def test_perfil_padrao_versionado_e_oferta_por_produto_e_publico():
    perfil = carregar_perfil_padrao()
    assert perfil.classe("consents") == "obrigatoria" and perfil.classe("discovery_status") == "obrigatoria"
    assert perfil.classe("loans") == "se_ofertada"
    teste = PerfilPadrao(segmento="S", fonte="F", obrigatoria=["admin"], se_ofertada=["*"], nao_se_aplica=["adm*"])
    assert teste.classe("admin") == "nao_se_aplica"         # nao_se_aplica vale antes
    assert PerfilPadrao(segmento="S", fonte="F").classe("loans") == "opcional"
    with pytest.raises(ValueError, match="inexistente"):
        carregar_perfil_padrao("/nao/existe.yaml")
    dominios = carregar_dominios()
    assert chave_de_oferta(dominios, "opendata-loans_business-loans") == ("credito", "emprestimos", "business")
    assert chave_de_oferta(dominios, "loans") == ("credito", "emprestimos", None)
    assert chave_de_oferta(dominios, "channels_branches") is None
    ofertas = {("credito", "emprestimos", None), ("credito", "emprestimos", "personal")}
    assert ofertada(("credito", "emprestimos", None), ofertas)
    assert ofertada(("credito", "emprestimos", "personal"), ofertas)
    assert not ofertada(("credito", "emprestimos", "business"), ofertas)
    assert not ofertada(("credito", "financiamentos", None), ofertas)


def test_familias_da_certificacao_pelo_nome():
    dominios = carregar_dominios()
    nomes = NomesDeDominio(dominios)

    def achar(frente: str, nome: str):
        return familias_da_certificacao(nomes, dominios, UNIVERSO, frente, nome)

    assert achar("Todas as APIs Dados Abertos", "Empréstimos (Loans Personal) v1.1.0") == (
        "credito", ["opendata-loans_personal-loans"])
    assert achar("Todas as APIs Dados Abertos", "Cartões de Crédito (personal) v1.1.0") == (
        "cartoes", ["opendata-creditcards_personal-credit-cards"])
    assert achar("Todas as APIs Dados Abertos", "Previdência (Pension Survival Coverages) v2.1.0") == (
        "seguros", ["opendata-pension_survival-coverages"])
    assert achar("API de Empréstimos", "v2.7") == ("credito", ["loans"])
    assert achar("CIBA", "CIBA") == (None, [])


# --- integrado ----------------------------------------------------------------------------------------------------------

def endpoint(conn, marca: str, familia: str, api: str, versao: int = 2) -> None:
    conn.execute("INSERT INTO marca_endpoint (marca_id, api_resource_id, familia_api, url) VALUES (?, ?, ?, ?)",
                 (marca, f"r-{familia}", familia, f"https://api.exemplo.invalid/open-banking/{api}/v{versao}/x"))


def massa(conn, dados: Path) -> None:
    for pid, db in (("p1", 1), ("p2", 0)):
        conn.execute("INSERT INTO participante (id, nome, eh_dream_bank, hash, criado_em, atualizado_em) "
                     "VALUES (?, ?, ?, 'h', ?, ?)", (pid, f"Participante {pid}", db, MOMENTO, MOMENTO))
    conn.execute("INSERT INTO marca (id, participante_id, nome, eh_dream_bank, atualizado_em) "
                 "VALUES ('m1', 'p1', 'Marca Fictícia', 1, ?), ('m2', 'p2', 'Outro Banco Fictício', 0, ?)",
                 (MOMENTO, MOMENTO))
    apis = {"accounts": "accounts", "loans": "loans", "financings": "financings", "consents": "consents",
            "resources": "resources", "customers-personal": "customers", "admin": "admin",
            "channels_branches": "channels", "opendata-loans_personal-loans": "opendata-loans",
            "opendata-loans_business-loans": "opendata-loans-business"}
    for familia, api in apis.items():
        endpoint(conn, "m2", familia, api, 3 if familia == "consents" else 2)
    for familia in ("accounts", "loans", "consents", "customers-personal", "opendata-loans_personal-loans"):
        endpoint(conn, "m1", familia, apis[familia], 3 if familia == "consents" else 2)
    # o cruzamento real: a versão de contas atrás de um marco vencido e o contrato de empréstimos divergente
    conn.execute("INSERT INTO interno_leitura (fonte_id, arquivo, caminho, linhas, exemplo, lido_em) "
                 "VALUES ('cruzamento', 'resultado', 'interno', 3, 0, ?)", (MOMENTO,))
    for verificacao, chave, conforme, alvo, prazo, motivos in (
            ("versao_atras_do_marco", "m1|accounts", 0, "accounts", "2026-10-01", '["Marca Fictícia está na 2.1.0"]'),
            ("contrato_divergente", "m1|/open-banking/loans/v2", 0, "/open-banking/loans/v2", None,
             '["faltam 2 caminhos", "a versão difere"]'),
            ("endpoint_ausente_na_marca", "m1|/open-banking/consents/v3", 1, "/open-banking/consents/v3", None, "[]")):
        conn.execute("INSERT INTO cruzamento_resultado (verificacao, chave, conforme, marca, alvo, motivos, prazo, "
                     "calculado_em) VALUES (?, ?, ?, 'm1', ?, ?, ?, ?)",
                     (verificacao, chave, conforme, alvo, motivos, prazo, MOMENTO))
    # as desconformidades: só o último dia vale
    for dia, diretorio in (("2026-11-20", "NC"), ("2026-11-10", "NC")):
        conn.execute("INSERT INTO desconformidade_versao (item, marca, endpoint, versao, prevista, diretorio, producao, "
                     "dia, lido_em) VALUES ('2.2 I', ?, '/consents/v3/consents', ?, '2027-01-10', ?, 'C', ?, ?)",
                     ("Marca Fictícia", f"3.{dia[-2:]}.0", diretorio, dia, MOMENTO))
    # as certificações
    for frente, tipo, nome, marco, data, situacao in (
            ("Todas as APIs Dados Abertos", "publicacao", "Empréstimos (Loans Personal) v1.1.0", None, None, "pendente"),
            ("API de Empréstimos", "conformidade", "v2.7", None, None, "nao_conforme"),
            ("CIBA", "execucao", "CIBA", "M.1", "2026-12-01", "pendente"),
            ("Contas", "execucao", "Contas v2.5.0", "M.2", "2026-11-01", "conforme")):
        conn.execute("INSERT INTO certificacao (visual_id, aba, frente, tipo, certificacao, marco, marco_data, situacao, "
                     "linhas, linhas_pendentes, lido_em) VALUES ('v1', 'Aba', ?, ?, ?, ?, ?, ?, 1, 0, ?)",
                     (frente, tipo, nome, marco, data, situacao, MOMENTO))
    # o catálogo do portal: um YAML com 3 operações e um ilegível
    (dados / "catalogo").mkdir(parents=True)
    (dados / "catalogo" / "loans.yaml").write_text(
        "openapi: 3.0.0\npaths:\n  /contracts:\n    get: {}\n    post: {}\n  /contracts/{id}:\n    get: {}\n"
        "    parameters: []\n", encoding="utf-8")
    conn.execute("INSERT INTO api_familia (id, pagina_id, nome, atualizado_em) VALUES (1, 'pf', 'Fictícia', ?)",
                 (MOMENTO,))
    for i, (caminho, arquivo) in enumerate((("/open-banking/loans/v2", "catalogo/loans.yaml"),
                                            ("/open-banking/accounts/v2", "catalogo/falta.yaml")), start=1):
        conn.execute("INSERT INTO api_endpoint (familia_id, pagina_api_id, nome, caminho, versao, pagina_tecnica_id, "
                     "yaml_baixado, yaml_arquivo, yaml_sha256, criado_em, atualizado_em) "
                     "VALUES (1, ?, 'API', ?, '2.0.0', ?, 1, ?, ?, ?, ?)",
                     (f"a{i}", caminho, f"t{i}", arquivo, f"sha{i}", MOMENTO, MOMENTO))


def test_cobertura_com_perfil_cruzamento_desconformidades_e_certificacoes(conn, tmp_path):
    massa(conn, tmp_path)
    dados = cobertura(conn, carregar_dominios(), carregar_perfil_padrao(), None, HOJE, dados=tmp_path)
    ind = {i["id"]: i for i in dados["indicadores"]}
    assert ind["familias"]["valor"] == 10
    assert ind["familias"]["detalhes"] == ["7 do Dream Bank", "7 exigidas pelo perfil", "5 declaradas no diretório"]
    assert ind["operacoes"]["valor"] == 3 and ind["operacoes"]["detalhes"] == [
        "em 2 APIs do catálogo do portal", "1 YAML sem leitura"]
    assert (ind["ok"]["valor"], ind["ok"]["detalhes"]) == (1, ["14% das 7 do Dream Bank"])
    assert (ind["desvio"]["valor"], ind["desvio"]["faixa"]) == (5, "vermelho")
    assert ind["desvio"]["detalhes"] == ["1 com dependência externa"]

    assert {s["id"]: (s["familias"], s["pct"]) for s in dados["status_geral"]} == {
        "ok": (1, 14.3), "desvio": (5, 71.4), "dependencia_externa": (1, 14.3)}
    macros = {m["id"]: (m["exigidas"], m["declaradas"], m["pct"], m["faltando"]) for m in dados["macrogrupos"]}
    assert macros == {"dados_publicos": (1, 1, 100.0, []), "consentimentos": (2, 1, 50.0, ["resources"]),
                      "pagamentos": (0, 0, None, []), "plataforma": (1, 0, 0.0, ["admin"]),
                      "dados_cliente": (3, 3, 100.0, [])}

    gaps = [(g["verificacao"], g["familias"], g["dominio"], g["prioridade"]) for g in dados["gaps"]]
    assert gaps == [
        ("versao_atras_do_marco", ["accounts"], "contas", "alta"),
        ("certificacao_pendente", [], "sem_dominio", "media"),       # prazo mais perto primeiro
        ("versao_a_publicar", ["consents"], "consentimentos", "media"),
        ("contrato_divergente", ["loans"], "credito", "baixa"),
        ("certificacao_nao_conforme", ["loans"], "credito", "baixa"),
        ("exigida_nao_declarada", ["admin"], "plataforma", "baixa"),
        ("exigida_nao_declarada", ["resources"], "consentimentos", "baixa"),
        ("publicacao_pendente", ["opendata-loans_personal-loans"], "credito", "baixa"),
    ]
    contrato = dados["gaps"][3]
    assert contrato["descricao"] == "faltam 2 caminhos (e mais 1)" and contrato["marca"] == "Marca Fictícia"
    assert contrato["titulo"] == "/open-banking/loans/v2"
    descon = dados["gaps"][2]
    assert descon["descricao"] == "/consents/v3/consents 3.20.0: não conforme no diretório em 20/11/2026"
    assert descon["acao"] == "Publicar a versão no diretório e em produção" and descon["dias"] == 47
    assert dados["gaps"][-1]["externo"] is True and dados["gaps"][-1]["titulo"] == (
        "Todas as APIs Dados Abertos · Empréstimos (Loans Personal) v1.1.0")
    assert dados["gaps"][5]["descricao"] == (
        "admin é obrigatória pelo perfil padrão, e nenhuma marca do Dream Bank a declara no diretório")

    dominios = {d["id"]: (d["status"], d["ok"], d["total"], d["gaps"]) for d in dados["dominios"]}
    assert dominios == {"cadastro": ("ok", 1, 1, 0), "contas": ("desvio", 0, 1, 1), "credito": ("desvio", 0, 2, 3),
                        "consentimentos": ("desvio", 0, 2, 2), "plataforma": ("desvio", 0, 1, 1),
                        "sem_dominio": ("desvio", 0, 0, 1)}
    credito = next(d for d in dados["dominios"] if d["id"] == "credito")
    assert credito["acao"] == "Alinhar o contrato em produção à versão do catálogo do portal"
    familias = {f["familia"]: (f["exigencia"], f["status"]) for f in credito["familias"]}
    assert familias == {"loans": ("ofertada", "desvio"), "opendata-loans_personal-loans": ("ofertada",
                                                                                           "dependencia_externa")}
    celulas = {(c["prioridade"], c["dominio"]): c["gaps"] for c in dados["concentracao"]["celulas"]}
    assert celulas == {("alta", "contas"): 1, ("media", "consentimentos"): 1, ("media", "sem_dominio"): 1,
                       ("baixa", "credito"): 3, ("baixa", "consentimentos"): 1, ("baixa", "plataforma"): 1}
    assert dados["fontes"]["cruzamento"] == "real" and dados["fontes"]["desconformidades"] == "2026-11-20"


def test_perfil_da_marca_vale_antes_do_padrao_e_filtro_de_dominio(conn, tmp_path):
    massa(conn, tmp_path)
    conn.execute("INSERT INTO perfil_obrigatoriedade (marca_id, familia_api, obrigatoriedade, atualizado_em) VALUES "
                 "('m1', 'financings', 'obrigatoria', ?), ('m1', 'admin', 'nao_se_aplica', ?)", (MOMENTO, MOMENTO))
    dados = cobertura(conn, carregar_dominios(), carregar_perfil_padrao(), "credito", HOJE, dados=tmp_path)
    assert {d["id"] for d in dados["dominios"]} == {"credito"}
    assert all(g["dominio"] == "credito" for g in dados["gaps"])
    financings = next(g for g in dados["gaps"] if g["familias"] == ["financings"])
    assert financings["descricao"].startswith("financings é obrigatória pelo perfil da marca")
    assert {i["id"]: i["valor"] for i in dados["indicadores"]} == {"familias": 4, "operacoes": 3, "ok": 0, "desvio": 2}
    assert dados["fontes"]["perfil"]["marcas"] == 1
    todos = cobertura(conn, carregar_dominios(), carregar_perfil_padrao(), None, HOJE, dados=tmp_path)
    assert not any(g["familias"] == ["admin"] for g in todos["gaps"])


def test_cruzamento_de_exemplo_aparece_marcado_e_fora_da_conta(conn, tmp_path):
    massa(conn, tmp_path)
    conn.execute("UPDATE interno_leitura SET exemplo = 1 WHERE fonte_id = 'cruzamento'")
    sem = cobertura(conn, carregar_dominios(), carregar_perfil_padrao(), None, HOJE, dados=tmp_path)
    assert sem["fontes"]["cruzamento"] is None and not any(g["fonte"] == "cruzamento" for g in sem["gaps"])
    dados = cobertura(conn, carregar_dominios(), carregar_perfil_padrao(), None, HOJE, dados=tmp_path,
                      origens_exemplo={"cruzamento"})
    assert dados["fontes"]["cruzamento"] == "exemplo"
    assert all(g["exemplo"] for g in dados["gaps"] if g["fonte"] == "cruzamento")
    ind = {i["id"]: i for i in dados["indicadores"]}
    assert ind["ok"]["valor"] == 2   # contas só tem o gap de exemplo
    assert ind["desvio"]["detalhes"] == ["1 com dependência externa", "1 com gap só na massa de exemplo, fora da conta"]
    contas = next(d for d in dados["dominios"] if d["id"] == "contas")
    assert (contas["status"], contas["gaps"], contas["gaps_exemplo"], contas["acao"]) == ("ok", 0, 1, None)
    celula = next(c for c in dados["concentracao"]["celulas"] if c["dominio"] == "contas")
    assert (celula["gaps"], celula["exemplo"]) == (0, 1)


def test_api_da_cobertura(caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    resposta = cliente.get("/api/cobertura", params={"dominio": "credito"})
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["dominio"] == "credito"
    assert [i["id"] for i in corpo["indicadores"]] == ["familias", "operacoes", "ok", "desvio"]
    assert [s["id"] for s in corpo["status_geral"]] == ["ok", "desvio", "dependencia_externa"]
    assert corpo["fontes"]["perfil"]["segmento"].startswith("S1 e S2")
    resposta = cliente.get("/api/cobertura", params={"dominio": "nenhum"})
    assert (resposta.status_code, resposta.json()["detail"]) == (422, "Domínio inexistente: nenhum.")
