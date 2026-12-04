"""#55: domínios e macrogrupos das famílias de API e o responsável de cada rota do Dream Bank (componente, squad, BU e
hierarquia). Toda a massa é fictícia: marcas Dream Bank, domínio .exemplo, componentes e squads inventados."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinela.app import criar_app
from sentinela.coletores import ligar_mapa
from sentinela.config import ConfigDominios, ErroConfig, FonteConfig, carregar_config, carregar_dominios
from sentinela.diretorio.coletor import ColetorDiretorio
from sentinela.dominios import (
    Responsaveis,
    componente_por_padrao,
    dominio_da_rota,
    mesma_rota,
    reconstruir_mapa,
    resumo_dominios,
    rotas_do_dominio,
    segmentos,
)
from sentinela.interno.base import MARCADOR_EXEMPLO, api_da_rota, rota_canonica
from sentinela.interno.fontes import ColetorCatalogoInterno

T0 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
MOMENTO = "2026-11-01T00:00:00Z"
URL = "https://api.dreambank.exemplo"
RAIZ = Path(__file__).resolve().parent.parent
CONFIG_REPO = RAIZ / "config" / "fontes.yaml"

ENDPOINTS = [
    ("m1", "accounts", "/open-banking/accounts/v2/accounts"),
    ("m1", "accounts", "/open-banking/accounts/v2/accounts/{accountId}/balances"),
    ("m1", "accounts", "/open-banking/accounts/v2/accounts/{accountId}/transactions"),
    ("m1", "loans", "/open-banking/loans/v2/contracts"),
    ("m1", "payments-pix", "/open-banking/payments/v4/pix/payments"),
    ("m1", "opendata-accounts_personal-accounts", "/open-banking/opendata-accounts/v1/personal-accounts"),
    ("m1", "familia-nova", "/open-banking/nova/v1/coisas"),
    ("m2", "accounts", "/digital/open-banking/accounts/v2/accounts"),    # marca com prefixo antes de /open-banking
    ("m2", "accounts", "/open-banking/accounts/v2/accounts/{accountId}/balances"),
]

COMPONENTES = """componente,rota,versao,marca,owner,bu,n1,n2,n3,n4,n5
ofb-accounts,/open-banking/accounts/v2/accounts,2.4.0,,Squad Contas,BU Banking,Presidência,Diretoria,Sup,Ger,Gestão Contas
ofb-accounts,/open-banking/accounts/v2/accounts/123/balances,2.4.0,,Squad Contas,BU Banking,Presidência,Diretoria,Sup,Ger,Gestão Contas
ofb-accounts-dg,/open-banking/accounts/v2/accounts,2.4.0,Dream Bank Digital,Squad Digital,BU Digital,Presidência,Diretoria,Sup,Ger,Gestão Digital
ofb-loans,/open-banking/loans/v2/outra,2.4.0,,Squad Crédito,BU Crédito,Presidência,Diretoria,Sup,Ger,Gestão Crédito
"""

RESPONSAVEIS = {
    "rotas": {"/open-banking/accounts/v2/accounts/*/transactions": "comp-extrato"},
    "familias": {"loans": "ofb-loans", "payments-*": "comp-pagamentos"},
}


def base_publica(conn) -> None:
    conn.execute("INSERT INTO participante (id, nome, hash, criado_em, atualizado_em, eh_dream_bank) "
                 "VALUES ('p1', 'Dream Bank S.A.', 'h', ?, ?, 1)", (MOMENTO, MOMENTO))
    for marca_id, nome in (("m1", "Dream Bank"), ("m2", "Dream Bank Digital")):
        conn.execute("INSERT INTO marca (id, participante_id, nome, atualizado_em, eh_dream_bank, listada) "
                     "VALUES (?, 'p1', ?, ?, 1, 1)", (marca_id, nome, MOMENTO))
    for i, (marca_id, familia, caminho) in enumerate(ENDPOINTS):
        conn.execute("INSERT INTO marca_endpoint (marca_id, api_resource_id, familia_api, versao, status, url) "
                     "VALUES (?, ?, ?, '2.4.0', 'Active', ?)", (marca_id, f"r{i}", familia, URL + caminho))
    conn.commit()


def fonte(**parametros) -> FonteConfig:
    return FonteConfig(nome="Fonte", descricao="Fictícia", tipo="interna", ordem=1, parametros=parametros)


def catalogo(dados: Path, exemplo: bool = False, responsaveis: dict | None = None) -> ColetorCatalogoInterno:
    pasta = dados / "interno" / "catalogo_interno"
    pasta.mkdir(parents=True, exist_ok=True)
    if exemplo:
        (pasta / MARCADOR_EXEMPLO).write_text("", encoding="utf-8")
    (pasta / "componentes_2026-11-23.csv").write_text(COMPONENTES, encoding="utf-8")
    return ColetorCatalogoInterno("catalogo_interno", fonte(responsaveis=responsaveis or RESPONSAVEIS),
                                  diretorio=dados)


def dominios() -> ConfigDominios:
    return carregar_dominios(RAIZ / "config" / "dominios.yaml")


def mapa(conn) -> dict[str, dict]:
    return {r["rota"]: dict(r) for r in conn.execute("SELECT * FROM rota_dominio")}


# --- unitário -------------------------------------------------------------------------------------------------------

def test_dominios_do_repositorio_primeiro_padrao_que_casa_e_sem_dominio():
    d = dominios()
    assert d.dominio_da_familia("payments-pix-recurring-payments-automatic") == "pagamentos"
    assert d.dominio_da_familia("opendata-investments_funds") == "investimentos"
    assert d.dominio_da_familia("Customers-Personal") == "cadastro"           # sem diferenciar maiúsculas
    assert d.dominio_da_familia("familia-nova") == "sem_dominio"
    assert d.dominio_da_familia(None) == "sem_dominio"
    assert d.macrogrupo_da_familia("opendata-loans_personal-loans") == "dados_publicos"
    assert d.macrogrupo_da_familia("consents") == "consentimentos"
    assert d.macrogrupo_da_familia("loans") == "dados_cliente"                # o "*" do último macrogrupo
    # o acesso: pública sem consentimento do cliente (dados abertos e APIs comuns); o resto é do cliente
    assert [d.acesso_da_familia(f) for f in ("opendata-loans_personal-loans", "OPENDATA-x", "discovery_status",
                                             "admin")] == ["publica"] * 4
    assert [d.acesso_da_familia(f) for f in ("accounts", "customers-personal", "payments-pix", "consents", None,
                                             "familia-nova")] == ["cliente"] * 6
    # nenhuma família conhecida do diretório fica sem domínio
    conhecidas = ["accounts", "admin", "bank-fixed-incomes", "consents", "credit-cards-accounts",
                  "credit-fixed-incomes", "customers-business", "customers-personal", "discovery_outages",
                  "discovery_status", "enrollments", "exchanges", "funds", "loans", "financings",
                  "invoice-financings", "unarranged-accounts-overdraft", "opendata-exchange_vet-values",
                  "opendata-pension_survival-coverages", "payments-consents", "payments-recurring-consents",
                  "resources", "treasure-titles", "variable-incomes"]
    assert [f for f in conhecidas if d.dominio_da_familia(f) == "sem_dominio"] == []
    # e nenhuma família conhecida de um domínio com produtos fica em "Outros"
    com_produtos = {x.id for x in d.dominios if x.produtos}
    assert [f for f in conhecidas if d.dominio_da_familia(f) in com_produtos and d.produto_da_familia(f) is None] == []


def test_produtos_no_padrao_do_open_finance_pelo_padrao_mais_especifico():
    d = dominios()
    assert {x.id: x.nome for x in d.dominios}["credito"] == "Operações de crédito"
    esperado = {
        "loans": "emprestimos", "opendata-loans_personal-loans": "emprestimos", "financings": "financiamentos",
        "invoice-financings": "direitos_creditorios", "unarranged-accounts-overdraft": "adiantamento_depositantes",
        "bank-fixed-incomes": "renda_fixa_bancaria", "opendata-investments_credit-fixed-incomes": "renda_fixa_credito",
        "funds": "fundos", "treasure-titles": "tesouro_direto", "variable-incomes": "renda_variavel",
        "customers-personal": "cadastro_pf", "customers-business": "cadastro_pj",
        "payments-consents": "pix", "payments-pix": "pix", "payments-pix-recurring-payments": "pagamentos_recorrentes",
        "payments-recurring-consents": "pagamentos_recorrentes", "enrollments": "sem_redirecionamento",
        # o padrão mais longo ganha, qualquer que seja a ordem: "insurance*" é dos seguros, mas a previdência é dela
        "insurance-auto": "seguros_danos_pessoas", "insurance-pension-plan": "previdencia",
        "insurance-capitalization-title": "capitalizacao", "opendata-pension_survival-coverages": "previdencia",
        "consents": "consentimentos_dados", "resources": "resources", "admin": "metricas_admin",
        "discovery_status": "discovery",
    }
    assert {f: d.produto_da_familia(f) for f in esperado} == esperado
    # domínio sem produtos, família só das próprias do domínio ("Outros") e família sem domínio
    assert [d.produto_da_familia(f) for f in ("accounts", "opendata-investments_novo", "payments-novo",
                                              "familia-nova", None)] == [None] * 5
    assert d.localizar("fundos")[0].id == "investimentos" and d.localizar("investimentos")[1] is None
    assert d.localizar("nada") is None


def test_config_de_dominios_recusa_produto_mal_formado():
    def validar(dominios, macrogrupos=()):
        return ConfigDominios.model_validate({"dominios": dominios, "macrogrupos": list(macrogrupos)})
    produto = {"id": "p", "nome": "P", "familias": ["x"]}
    assert validar([{"id": "a", "nome": "A", "produtos": [produto]}]).dominios[0].padroes() == ["x"]
    with pytest.raises(ValueError, match="não tem famílias nem produtos"):
        validar([{"id": "a", "nome": "A"}])
    with pytest.raises(ValueError, match="os produtos de 'a' não podem ter produtos"):
        validar([{"id": "a", "nome": "A", "produtos": [{**produto, "produtos": [{**produto, "id": "q"}]}]}])
    with pytest.raises(ValueError, match="o id 'a' aparece duas vezes"):
        validar([{"id": "a", "nome": "A", "produtos": [{**produto, "id": "a"}]}])
    with pytest.raises(ValueError, match="o id 'p' aparece duas vezes"):
        validar([{"id": "a", "nome": "A", "produtos": [produto]},
                 {"id": "b", "nome": "B", "produtos": [{**produto, "familias": ["y"]}]}])
    with pytest.raises(ValueError, match="o padrão 'x' aparece em 'p' e 'q'"):
        validar([{"id": "a", "nome": "A", "produtos": [produto, {**produto, "id": "q"}]}])
    with pytest.raises(ValueError, match="o macrogrupo 'm' não tem produtos"):
        validar([{"id": "a", "nome": "A", "familias": ["z"]}],
                [{"id": "m", "nome": "M", "produtos": [produto]}])


def test_config_de_dominios_recusa_padrao_repetido_id_invalido_e_arquivo_ausente(tmp_path):
    with pytest.raises(ValueError, match="o padrão 'LOANS' aparece em 'a' e 'b'"):
        ConfigDominios.model_validate({"dominios": [{"id": "a", "nome": "A", "familias": ["loans"]},
                                                    {"id": "b", "nome": "B", "familias": ["LOANS"]}]})
    for invalido in ("Contas", "sem_dominio", "a-b"):
        with pytest.raises(ValueError, match="id inválido"):
            ConfigDominios.model_validate({"dominios": [{"id": invalido, "nome": "X", "familias": ["x"]}]})
    with pytest.raises(ValueError):
        ConfigDominios.model_validate({"dominios": [{"id": "a", "nome": "A", "familias": []}]})
    with pytest.raises(ErroConfig, match="não encontrado"):
        carregar_dominios(tmp_path / "nada.yaml")
    ruim = tmp_path / "dominios.yaml"
    ruim.write_text("dominios:\n  - {id: a, nome: A, familias: [x], extra: 1}\n", encoding="utf-8")
    with pytest.raises(ErroConfig, match="dominios.yaml inválido"):
        carregar_dominios(ruim)


def test_rota_com_prefixo_parametro_e_padrao_mais_especifico():
    # #55: a API é reconhecida mesmo com o prefixo da marca antes de /open-banking (também corrige o cruzamento)
    assert api_da_rota("/digital/open-banking/accounts/v2/accounts") == "/open-banking/accounts/v2"
    assert rota_canonica("/digital/open-banking/accounts/v2/accounts") == "/open-banking/accounts/v2/accounts"
    assert rota_canonica("/fora/do/padrao") == "/fora/do/padrao"
    a = segmentos(URL + "/x/open-banking/accounts/v2/accounts/{accountId}/balances/")
    assert mesma_rota(a, segmentos("/open-banking/accounts/v2/accounts/123/balances"))
    assert not mesma_rota(a, segmentos("/open-banking/accounts/v2/accounts/123"))
    assert not mesma_rota(a, segmentos("/open-banking/accounts/v2/accounts/123/transactions"))
    rotas = {"/open-banking/accounts/*": "geral", "/open-banking/accounts/v2/accounts/*/balances": "saldo"}
    assert componente_por_padrao(rotas, "/open-banking/accounts/v2/accounts/{accountId}/balances", rota=True) == "saldo"
    assert componente_por_padrao(rotas, "/open-banking/accounts/v2/accounts", rota=True) == "geral"
    assert componente_por_padrao(rotas, "/open-banking/loans/v2/contracts", rota=True) is None
    familias = {"payments-*": "pagamentos", "payments-pix": "pix", "*": "todos"}
    assert componente_por_padrao(familias, "Payments-Pix", rota=False) == "pix"         # sem * vem antes
    assert componente_por_padrao(familias, "payments-consents", rota=False) == "pagamentos"
    assert componente_por_padrao(familias, "loans", rota=False) == "todos"
    with pytest.raises(ValueError):
        Responsaveis.model_validate({"familias": {}, "outra": {}})


# --- integrado ------------------------------------------------------------------------------------------------------

def test_mapa_uma_linha_por_rota_com_as_quatro_origens_e_a_hierarquia(conn, tmp_path):
    """O backoffice é unificado: a rota publicada pelas duas marcas (uma com prefixo) é uma linha só, com o
    componente do backoffice, que vem antes do componente restrito a uma marca."""
    base_publica(conn)
    coletor = catalogo(tmp_path)
    coletor.coletar(conn, None, T0)
    contagem = reconstruir_mapa(conn, dominios(), coletor.parametros.responsaveis, T0)
    assert contagem == {"rotas": 7, "rota": 1, "catalogo": 2, "familia": 2, "nenhum": 2}
    m = mapa(conn)
    saldo = m["/open-banking/accounts/v2/accounts/{accountId}/balances"]
    assert (saldo["origem"], saldo["componente"], saldo["squad"], saldo["bu"], saldo["n5"], saldo["dominio"],
            saldo["macrogrupo"], saldo["api"], saldo["exemplo"], json.loads(saldo["marcas"])) == (
        "catalogo", "ofb-accounts", "Squad Contas", "BU Banking", "Gestão Contas", "contas", "dados_cliente",
        "/open-banking/accounts/v2", 0, ["Dream Bank", "Dream Bank Digital"])
    contas = m["/open-banking/accounts/v2/accounts"]
    assert (contas["componente"], json.loads(contas["marcas"])) == ("ofb-accounts", ["Dream Bank",
                                                                                      "Dream Bank Digital"])
    assert json.loads(m["/open-banking/loans/v2/contracts"]["marcas"]) == ["Dream Bank"]
    extrato = m["/open-banking/accounts/v2/accounts/{accountId}/transactions"]
    assert (extrato["origem"], extrato["componente"], extrato["squad"]) == ("rota", "comp-extrato", None)
    credito = m["/open-banking/loans/v2/contracts"]
    assert (credito["origem"], credito["componente"], credito["squad"], credito["dominio"], credito["produto"]) == (
        "familia", "ofb-loans", "Squad Crédito", "credito", "emprestimos")
    pix = m["/open-banking/payments/v4/pix/payments"]
    assert (pix["origem"], pix["dominio"], pix["produto"]) == ("familia", "pagamentos", "pix")
    assert (saldo["produto"], m["/open-banking/nova/v1/coisas"]["produto"]) == (None, None)   # Contas não tem produtos
    publica = m["/open-banking/opendata-accounts/v1/personal-accounts"]
    assert (publica["origem"], publica["componente"], publica["dominio"], publica["macrogrupo"], publica["acesso"]) == (
        "nenhum", None, "contas", "dados_publicos", "publica")
    assert {linha["acesso"] for rota, linha in m.items() if "opendata" not in rota} == {"cliente"}
    assert m["/open-banking/nova/v1/coisas"]["dominio"] == "sem_dominio"
    # o domínio de uma rota vinda de outra fonte, pela rota exata ou pela API
    assert dominio_da_rota(conn, URL + "/open-banking/loans/v2/contracts/abc") == "credito"
    assert dominio_da_rota(conn, "/open-banking/accounts/v2/accounts") == "contas"
    assert dominio_da_rota(conn, "/fora/do/padrao") is None
    assert dominio_da_rota(conn, "/open-banking/inexistente/v1/x") is None
    # reconstruir de novo substitui, sem duplicar
    reconstruir_mapa(conn, dominios(), Responsaveis(), T0)
    assert conn.execute("SELECT count(*) FROM rota_dominio WHERE origem = 'familia'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM rota_dominio").fetchone()[0] == 7


def test_card_do_catalogo_e_do_diretorio_com_lacuna_aviso_e_familia_sem_dominio(conn, tmp_path):
    base_publica(conn)
    coletor = catalogo(tmp_path)
    coletor.coletar(conn, None, T0)
    reconstruir_mapa(conn, dominios(), coletor.parametros.responsaveis, T0)
    m = coletor.metricas(conn, T0)
    assert "2 rotas do diretório sem responsável: ligue o componente em parametros.responsaveis da config local" \
        in m.detalhes["lacunas"]
    assert ("Componente comp-extrato da config não está no catálogo interno" in m.detalhes["avisos"]
            and "Componente comp-pagamentos da config não está no catálogo interno" in m.detalhes["avisos"])
    # 4 linhas lidas de 4, vezes 5 rotas com responsável de 7
    assert (m.completude_numerador, m.completude_denominador) == (3, 4)
    diretorio = ColetorDiretorio("diretorio", FonteConfig(nome="Diretório"), diretorio=tmp_path)
    assert "1 família sem domínio em config/dominios.yaml: familia-nova" in \
        diretorio.metricas(conn, T0).detalhes["observacoes"]
    visao = coletor.visao_operacional(conn, T0)
    item = next(i for i in visao["itens"] if i["nome"] == "ofb-accounts-dg")
    ficha = {c["rotulo"]: c["valor"] for c in coletor.item_operacional(conn, item["id"], T0)["ficha"]}
    assert (ficha["BU"], ficha["N5"]) == ("BU Digital", "Gestão Digital")


def test_gancho_refaz_o_mapa_no_fim_da_coleta_e_marca_o_exemplo(conn, tmp_path):
    base_publica(conn)
    coletor = catalogo(tmp_path, exemplo=True)
    ligar_mapa([coletor], carregar_config(CONFIG_REPO))       # a config do repositório não tem responsáveis
    coletor.coletar(conn, None, T0)
    m = mapa(conn)
    saldo = m["/open-banking/accounts/v2/accounts/{accountId}/balances"]
    assert (saldo["origem"], saldo["squad"], saldo["exemplo"]) == ("catalogo", "Squad Contas", 1)
    assert m["/open-banking/loans/v2/contracts"]["origem"] == "nenhum"
    resumo = resumo_dominios(conn, dominios())
    contas = next(d for d in resumo["dominios"] if d["id"] == "contas")
    assert (contas["endpoints"], contas["com_responsavel"], contas["squads"], contas["exemplo"]) == (4, 2, 1, True)
    assert (contas["publicas"], contas["do_cliente"]) == (1, 3)
    assert (resumo["total"]["publicas"], resumo["total"]["do_cliente"]) == (1, 6)
    assert resumo["dominios"][-1]["id"] == "sem_dominio"
    assert {o["id"]: o["rotas"] for o in resumo["origens"]} == {"rota": 0, "catalogo": 2, "familia": 0, "nenhum": 5}
    assert rotas_do_dominio(conn, dominios(), "inexistente") is None
    credito = next(d for d in resumo["dominios"] if d["id"] == "credito")
    assert [(p["id"], p["endpoints"]) for p in credito["produtos"]] == [
        ("emprestimos", 1), ("financiamentos", 0), ("direitos_creditorios", 0), ("adiantamento_depositantes", 0)]
    assert contas["produtos"] == [] and resumo["dominios"][-1]["produtos"] == []
    # a rota do domínio que não casa com nenhum produto fica em "Outros", sem id
    com_outros = ConfigDominios.model_validate({"dominios": [{
        "id": "contas", "nome": "Contas", "familias": ["opendata-accounts_*"],
        "produtos": [{"id": "conta_corrente", "nome": "Conta corrente", "familias": ["accounts"]}]}],
        "acesso_publico": ["opendata-*"]})
    reconstruir_mapa(conn, com_outros, Responsaveis(), T0)
    contas = resumo_dominios(conn, com_outros)["dominios"][0]
    assert [(p["id"], p["nome"], p["endpoints"], p["publicas"]) for p in contas["produtos"]] == [
        ("conta_corrente", "Conta corrente", 3, 0), (None, "Outros", 1, 1)]
    rotas = rotas_do_dominio(conn, com_outros, "contas")
    assert rotas["com_produtos"] and {r["produto_nome"] for r in rotas["rotas"]} == {"Conta corrente", "Outros"}


def test_api_dos_dominios_e_o_mapa_refeito_na_subida(caminho_db, conn, tmp_path):
    base_publica(conn)
    coletor = catalogo(tmp_path)
    coletor.coletar(conn, None, T0)
    conn.commit()
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))    # a subida refaz o mapa
    corpo = cliente.get("/api/dominios").json()
    assert corpo["total"]["endpoints"] == 7
    assert corpo["total"]["com_responsavel"] == 2                     # sem config local, só pelo catálogo
    credito = next(d for d in corpo["dominios"] if d["id"] == "credito")
    assert credito["endpoints"] == 1 and "loans" in credito["padroes"]
    assert [m["id"] for m in corpo["macrogrupos"]] == ["dados_publicos", "consentimentos", "pagamentos",
                                                       "plataforma", "dados_cliente"]
    rotas = cliente.get("/api/dominios/contas/rotas").json()
    assert rotas["nome"] == "Contas"
    contas = next(r for r in rotas["rotas"] if r["rota"] == "/open-banking/accounts/v2/accounts")
    assert (contas["marcas"], contas["componente"], contas["origem_texto"]) == (
        ["Dream Bank", "Dream Bank Digital"], "ofb-accounts", "Pelo catálogo")
    assert len(rotas["rotas"]) == 4 and "atualizado_em" not in contas
    assert {r["rota"]: r["acesso_texto"] for r in rotas["rotas"] if r["acesso"] == "publica"} == {
        "/open-banking/opendata-accounts/v1/personal-accounts": "Pública"}
    assert contas["acesso_texto"] == "Do cliente"
    assert (contas["produto_nome"], rotas["com_produtos"]) == (None, False)          # Contas não tem produtos
    assert cliente.get("/api/dominios/sem_dominio/rotas").json()["rotas"][0]["familia_api"] == "familia-nova"
    # o domínio com produtos traz o produto de cada rota; o produto abre só as rotas dele
    credito = cliente.get("/api/dominios/credito/rotas").json()
    assert (credito["nome"], credito["com_produtos"], [r["produto_nome"] for r in credito["rotas"]]) == (
        "Operações de crédito", True, ["Empréstimos"])
    emprestimos = cliente.get("/api/dominios/emprestimos/rotas").json()
    assert (emprestimos["nome"], emprestimos["dominio"], emprestimos["produto"], emprestimos["com_produtos"],
            len(emprestimos["rotas"])) == ("Operações de crédito › Empréstimos", "credito", "emprestimos", False, 1)
    assert cliente.get("/api/dominios/financiamentos/rotas").json()["rotas"] == []
    resposta = cliente.get("/api/dominios/nada/rotas")
    assert (resposta.status_code, resposta.json()["detail"]) == (404, "Domínio inexistente: nada.")


def test_massa_de_exemplo_da_squad_coerente_com_o_dominio():
    """A massa fictícia do catálogo interno dá a squad pela rota: PF e PJ no cadastro, uma por produto de investimento."""
    from sentinela.interno.massa import BU_DA_SQUAD, REGRAS_SQUAD, hierarquia_ficticia, squad_da_rota
    assert squad_da_rota("/open-banking/customers/v2", "/personal/identifications") == (
        "Squad Cadastro PF", "ofb-customers-personal")
    assert squad_da_rota("/open-banking/customers/v2", "/business/qualifications")[0] == "Squad Cadastro PJ"
    assert squad_da_rota("/open-banking/funds/v1", "/investments/{investmentId}")[0] == "Squad Fundos"
    assert squad_da_rota("/open-banking/opendata-investments/v1", "/funds") == ("Squad Fundos", "ofb-opendata-funds")
    assert squad_da_rota("/open-banking/opendata-investments/v1", "/treasure-titles")[0] == "Squad Tesouro Direto"
    assert squad_da_rota("/open-banking/payments/v5", "/pix/payments")[0] == "Squad Pix"
    assert squad_da_rota("/open-banking/admin/v2", "/metrics") == ("Squad Plataforma", "ofb-admin")
    assert {r[2] for r in REGRAS_SQUAD} | {"Squad Plataforma"} == set(BU_DA_SQUAD)
    assert hierarquia_ficticia("Squad Fundos")["bu"] == "BU Investimentos"
