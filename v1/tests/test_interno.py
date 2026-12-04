"""#20: as fontes internas do Dream Bank (catálogo interno, Dynatrace, ServiceNow e Archer), o cruzamento com as
fontes públicas e a massa de exemplo. Toda a massa é fictícia: marcas Dream Bank, domínio .exemplo."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from sentinela.coleta_metricas.orquestrador import sincronizar
from sentinela.coletores import ligar_pastas_internas
from sentinela.config import FonteConfig
from sentinela.diretorio.coletor import ColetorDiretorio
from sentinela.informes.coletor import ColetorInformes
from sentinela.interno.base import (
    MARCADOR_EXEMPLO,
    Contrato,
    DiaOpcional,
    ErroArquivo,
    InstanteOpcional,
    Inteiro,
    NumeroOpcional,
    Texto,
    TextoOpcional,
    api_da_rota,
    ler_csv,
    rota_de,
    versao_tupla,
)
from sentinela.interno.cruzamento import ColetorCruzamento, aderencia_publica
from sentinela.interno.fontes import (
    ColetorArcher,
    ColetorCatalogoInterno,
    ColetorDynatrace,
    ColetorServiceNow,
    coberto,
)
from sentinela.interno.massa import PastaReal, gerar
from sentinela.nucleo.motor import normalizar_prazo

T0 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
MOMENTO = "2026-11-01T00:00:00Z"
URL = "https://api.dreambank.exemplo"


def fonte(**parametros) -> FonteConfig:
    return FonteConfig(nome="Fonte", descricao="Fictícia", tipo="interna", ordem=1, parametros=parametros)


def escrever(pasta: Path, nome: str, texto: str, exemplo: bool = False) -> Path:
    pasta.mkdir(parents=True, exist_ok=True)
    if exemplo:
        (pasta / MARCADOR_EXEMPLO).write_text("", encoding="utf-8")
    caminho = pasta / nome
    caminho.write_text(texto, encoding="utf-8")
    return caminho


# --- base pública fictícia ------------------------------------------------------------------------------------------

YAML_CONTAS = {
    "openapi": "3.0.0", "info": {"version": "2.4.0"},
    "paths": {"/accounts": {"get": {}}, "/accounts/{accountId}": {"get": {}},
              "/accounts/{accountId}/balances": {"get": {}}},
    "components": {"schemas": {"Conta": {"type": "object", "required": ["brandName", "companyCnpj", "type"]}}},
}


def base_publica(conn, dados: Path, *, marcos=(), perfil=()) -> None:
    """Duas marcas do Dream Bank: a principal declara contas e cartões, a digital só contas."""
    conn.execute("INSERT INTO participante (id, nome, hash, criado_em, atualizado_em, eh_dream_bank) "
                 "VALUES ('p1', 'Dream Bank S.A.', 'h', ?, ?, 1)", (MOMENTO, MOMENTO))
    for marca_id, nome in (("m1", "Dream Bank"), ("m2", "Dream Bank Digital")):
        conn.execute("INSERT INTO marca (id, participante_id, nome, atualizado_em, eh_dream_bank, listada) "
                     "VALUES (?, 'p1', ?, ?, 1, 1)", (marca_id, nome, MOMENTO))
    endpoints = [("m1", "accounts", "/open-banking/accounts/v2/accounts"),
                 ("m1", "credit-cards-accounts", "/open-banking/credit-cards-accounts/v2/accounts"),
                 ("m2", "accounts", "/open-banking/accounts/v2/accounts")]
    for marca_id, familia, caminho in endpoints:
        conn.execute("INSERT INTO marca_endpoint (marca_id, api_resource_id, familia_api, versao, status, url) "
                     "VALUES (?, ?, ?, '2.4.0', 'Active', ?)", (marca_id, f"r-{familia}", familia, URL + caminho))
    conn.execute("INSERT INTO api_familia (id, pagina_id, nome, atualizado_em) VALUES (1, 'f1', 'Dados', ?)",
                 (MOMENTO,))
    (dados / "catalogo" / "1").mkdir(parents=True, exist_ok=True)
    (dados / "catalogo" / "1" / "2.4.0.yaml").write_text(yaml.safe_dump(YAML_CONTAS), encoding="utf-8")
    conn.execute("INSERT INTO api_endpoint (familia_id, pagina_api_id, nome, caminho, versao, pagina_tecnica_id, "
                 "yaml_baixado, yaml_arquivo, criado_em, atualizado_em) VALUES (1, '1', 'Contas', "
                 "'/open-banking/accounts/v2', '2.4.0', 't1', 1, 'catalogo/1/2.4.0.yaml', ?, ?)", (MOMENTO, MOMENTO))
    conn.execute("INSERT INTO informe (id, url, titulo, assuntos, criado_em, atualizado_em) "
                 "VALUES (1, 'https://informes.exemplo/1', 'Informe fictício', '[]', ?, ?)", (MOMENTO, MOMENTO))
    for descricao, versao, prazo, familia in marcos:
        conn.execute("INSERT INTO marco_regulatorio (informe_id, descricao, versao_exigida, prazo, familia_api, status, "
                     "trecho_original, criado_em) VALUES (1, ?, ?, ?, ?, 'extraido', ?, ?)",
                     (descricao, versao, prazo, familia, descricao, MOMENTO))
    for marca_id, familia in perfil:
        conn.execute("INSERT INTO perfil_obrigatoriedade (marca_id, familia_api, obrigatoriedade, atualizado_em) "
                     "VALUES (?, ?, 'obrigatoria', ?)", (marca_id, familia, MOMENTO))
    conn.commit()


COMPONENTES = """﻿Componente;Rota;Método;Versão;Marca;Ambiente;Owner;OpenAPI
ofb-accounts;{u}/open-banking/accounts/v2/accounts;GET;2.4.0;Dream Bank;Produção;Squad Contas;
ofb-accounts;/open-banking/accounts/v2/accounts/{{accountId}};GET;2.4.0;Dream Bank;Produção;Squad Contas;
ofb-accounts;/open-banking/accounts/v2/accounts/{{accountId}}/balances;GET;2.4.0;Dream Bank;Produção;Squad Contas;
ofb-cards;/open-banking/credit-cards-accounts/v2/accounts;GET;2.2.0;Dream Bank;homologacao;Squad Cartões;
ofb-accounts-dg;/open-banking/accounts/v2/accounts;GET;v2.3.0;DB Digital;Produção;Squad Contas;openapi/contas.yaml
ofb-loans;/open-banking/loans/v2/contracts;GET;2.7.0;Dream Bank Digital;Produção;Squad Crédito;
;/open-banking/accounts/v2/x;GET;2.4.0;Dream Bank;Produção;;
""".format(u=URL)
COLUNAS_COMPONENTES = {"versao": "Versão", "metodo": "Método", "openapi": "OpenAPI"}


def catalogo(conn, dados: Path, exemplo: bool = False, texto: str = COMPONENTES) -> ColetorCatalogoInterno:
    pasta = dados / "interno" / "catalogo_interno"
    escrever(pasta, "componentes_2026-11-22.csv", "componente,rota,versao,marca\nvelho,/x,1.0.0,Dream Bank\n",
             exemplo)
    escrever(pasta, "componentes_2026-11-23.csv", texto)
    exposto = {**YAML_CONTAS, "components": {"schemas": {"Conta": {"required": ["brandName"]}}}}
    escrever(pasta / "openapi", "contas.yaml", yaml.safe_dump(exposto))
    coletor = ColetorCatalogoInterno("catalogo_interno", fonte(colunas=COLUNAS_COMPONENTES,
                                                               marcas={"DB Digital": "Dream Bank Digital"}),
                                     diretorio=dados)
    return coletor


# --- unitário -------------------------------------------------------------------------------------------------------

class Linha(Contrato):
    nome: Texto
    total: Inteiro
    dia: DiaOpcional = None
    quando: InstanteOpcional = None
    taxa: NumeroOpcional = None
    nota: TextoOpcional = None


def test_csv_com_bom_ponto_e_virgula_colunas_mapeadas_e_linhas_invalidas(tmp_path):
    caminho = escrever(tmp_path, "x.csv", "﻿NOME;Quantidade;Dia;Quando;Taxa;Nota\n"
                                          "a;1.234;23/11/2026;23/11/2026 08:30;99,5%;\n"
                                          ";2;;;;\n"
                                          "b;dois;;;;\n"
                                          ";;;;;\n"
                                          "c;3;2026-11-23;2026-11-23T08:30:00Z;1.234,5;ok\n")
    leitura = ler_csv(caminho, Linha, {"total": "quantidade"})
    assert [(r.nome, r.total, r.dia, r.quando, r.taxa, r.nota) for r in leitura.registros] == [
        ("a", 1234, "2026-11-23", "2026-11-23T08:30:00", 99.5, None),
        ("c", 3, "2026-11-23", "2026-11-23T08:30:00Z", 1234.5, "ok")]
    assert leitura.nao_entendidas == 2     # a linha toda vazia é ignorada
    assert leitura.erros == ["linha 3, nome: vazio", "linha 4, total: número inválido"]


def test_coluna_obrigatoria_ausente_recusa_o_arquivo(tmp_path):
    caminho = escrever(tmp_path, "x.csv", "nome,dia\na,2026-11-23\n")
    with pytest.raises(ErroArquivo, match="sem a coluna Qtd"):
        ler_csv(caminho, Linha, {"total": "Qtd"})
    assert ler_csv(escrever(tmp_path, "z.csv", "nome,total,dia\na,1,31/02/2026\n"), Linha).nao_entendidas == 1


def test_rota_api_versao_e_item_coberto():
    assert rota_de(f"{URL}/open-banking/accounts/v2/accounts/") == "/open-banking/accounts/v2/accounts"
    assert api_da_rota("/open-banking/accounts/v2/accounts/{id}") == "/open-banking/accounts/v2"
    assert api_da_rota("/open-banking/accounts/v2") == "/open-banking/accounts/v2"
    assert api_da_rota("/interno/saude") is None
    assert versao_tupla("v2.4") == (2, 4, 0) and versao_tupla("3.4.0-rc.1") == (3, 4, 0)
    assert versao_tupla("x") is None
    assert coberto("2.1 I", {"2.1"}) and coberto("2.1", {"2.1"})
    assert not coberto("2.10", {"2.1"}) and not coberto("2.2 I", {"2.1"})


# --- integrado: as fontes -------------------------------------------------------------------------------------------

def test_catalogo_interno_liga_marca_e_familia_e_le_o_arquivo_mais_recente(conn, tmp_path):
    base_publica(conn, tmp_path)
    coletor = catalogo(conn, tmp_path)
    assert coletor.exemplo is False
    sincronizar(conn, [coletor], agora=T0)
    linhas = {(c["componente"], c["marca"]): c for c in conn.execute("SELECT * FROM interno_componente")}
    assert ("velho", "Dream Bank") not in linhas
    contas = linhas[("ofb-accounts-dg", "DB Digital")]
    assert (contas["marca_id"], contas["familia_api"], contas["versao"], contas["api"]) == (
        "m2", "accounts", "2.3.0", "/open-banking/accounts/v2")
    assert "/open-banking/accounts/v2/accounts" in {r[0] for r in conn.execute(
        "SELECT rota FROM interno_componente WHERE componente = 'ofb-accounts'")}     # a URL vira caminho
    assert linhas[("ofb-cards", "Dream Bank")]["producao"] == 0
    assert linhas[("ofb-loans", "Dream Bank Digital")]["familia_api"] is None   # API sem par no diretório
    m = coletor.metricas(conn, T0)
    assert (m.completude_numerador, m.completude_denominador) == (6, 7)
    assert m.detalhes["lacunas"] == ["Componentes: 1 linha não entendida (linha 8, componente: vazio)"]
    assert m.detalhes["avisos"] == ["/open-banking/loans/v2: API sem par nos endpoints do diretório"]
    visao = coletor.visao_operacional(conn, T0)
    assert visao["totais"]["por_situacao"] == {"sem_marca": 0, "sem_familia": 1, "producao": 4, "fora": 1}
    leitura = visao["tabelas"][0]["linhas"][0]
    assert (leitura["situacao"], leitura["caminho"]) == ("ressalva",
                                                         "interno/catalogo_interno/componentes_2026-11-23.csv")


def test_arquivo_que_some_ou_quebra_guarda_o_erro_e_mantem_o_retrato(conn, tmp_path):
    coletor = catalogo(conn, tmp_path)
    sincronizar(conn, [coletor], agora=T0)
    assert conn.execute("SELECT count(*) FROM interno_componente").fetchone()[0] == 6
    escrever(tmp_path / "interno" / "catalogo_interno", "componentes_2026-11-24.csv", "rota,versao\n/x,1\n")
    sincronizar(conn, [coletor], agora=T0)
    assert conn.execute("SELECT count(*) FROM interno_componente").fetchone()[0] == 6
    m = coletor.metricas(conn, T0)
    assert m.detalhes["lacunas"][0].startswith("Componentes: componentes_2026-11-24.csv: sem a coluna componente")
    assert m.detalhes["lacunas"][0].endswith("(fica o retrato anterior)")
    vazio = ColetorDynatrace("dynatrace", fonte(), diretorio=tmp_path)
    sincronizar(conn, [vazio], agora=T0)
    m = vazio.metricas(conn, T0)
    assert (m.completude_numerador, m.completude_denominador) == (0, 2)
    assert m.detalhes["lacunas"][0] == "Métricas por rota: nenhum arquivo metricas*.csv em interno/dynatrace"


def test_dynatrace_problema_aberto_vira_incidente_e_rota_abaixo_da_meta_vira_aviso(conn, tmp_path):
    pasta = tmp_path / "interno" / "dynatrace"
    escrever(pasta, "metricas.csv", "dia,rota,metodo,requisicoes,erros,disponibilidade\n"
                                    "2026-11-22,/open-banking/accounts/v2/accounts,GET,1000,50,\n"
                                    "2026-11-23,/open-banking/accounts/v2/accounts,GET,1000,30,\n"
                                    "2026-11-23,/open-banking/accounts/v2/accounts/{id},GET,0,0,\n"
                                    "2026-11-23,/open-banking/consents/v3/consents,POST,500,0,99.9\n")
    escrever(pasta, "problemas.csv", "problema,titulo,status,severidade,inicio,fim,rota\n"
                                     "P-1,Aumento de erros,OPEN,ERROR,2026-11-22T10:00:00Z,,"
                                     "/open-banking/accounts/v2/accounts\n"
                                     "P-2,Lentidão,CLOSED,PERFORMANCE,2026-11-20T10:00:00Z,2026-11-20T11:00:00Z,\n")
    coletor = ColetorDynatrace("dynatrace", fonte(meta_disponibilidade=99.5), diretorio=tmp_path)
    sincronizar(conn, [coletor], agora=T0)
    assert conn.execute("SELECT disponibilidade FROM dynatrace_metrica WHERE dia = '2026-11-23' AND rota LIKE "
                        "'%/accounts'").fetchone()[0] == 97.0
    incidentes = conn.execute("SELECT * FROM incidente WHERE origem = 'dynatrace'").fetchall()
    assert len(incidentes) == 1
    assert (incidentes[0]["item"], incidentes[0]["exemplo"]) == ("2.1", 0)
    assert "P-1" in incidentes[0]["chave"] and "severidade ERROR" in incidentes[0]["descricao"]
    m = coletor.metricas(conn, T0)
    assert m.detalhes["avisos"] == ["/open-banking/accounts/v2/accounts: 97.00% de disponibilidade em 23/11/2026 "
                                    "(meta 99.5%)"]
    assert m.detalhes["lacunas"] == []
    visao = coletor.visao_operacional(conn, T0)
    assert visao["totais"]["por_situacao"] == {"abaixo": 1, "sem_trafego": 1, "ok": 1}
    # o problema encerrado no export seguinte resolve o incidente
    escrever(pasta, "problemas.csv", "problema,titulo,status\nP-1,Aumento de erros,CLOSED\n")
    sincronizar(conn, [coletor], agora=T0)
    assert conn.execute("SELECT resolvido_em FROM incidente WHERE origem = 'dynatrace'").fetchone()[0] is not None


def test_servicenow_incidente_aberto_vira_incidente_a_triar(conn, tmp_path):
    pasta = tmp_path / "interno" / "servicenow"
    escrever(pasta, "incidentes.csv", "Number;Short description;State;Priority;Opened;Resolved;Configuration item\n"
                                      "INC1;Falha no extrato;In Progress;2 - Alta;22/11/2026 08:00;;sis-contas\n"
                                      "INC2;Lentidão;Resolved;3 - Média;20/11/2026 08:00;20/11/2026 10:00;sis-contas\n"
                                      "INC3;Erro antigo;Novo;3 - Média;19/11/2026 08:00;19/11/2026 09:00;sis-contas\n")
    escrever(pasta, "mudancas.csv", "numero;estado;item_configuracao;versao;implantado_em\n"
                                    "CHG1;Encerrada;sis-contas;v2.4.0;01/11/2026 22:00\n")
    colunas = {"numero": "Number", "titulo": "Short description", "estado": "State", "prioridade": "Priority",
               "aberto_em": "Opened", "resolvido_em": "Resolved", "item_configuracao": "Configuration item"}
    coletor = ColetorServiceNow("servicenow", fonte(colunas=colunas, item="2.1"), diretorio=tmp_path)
    sincronizar(conn, [coletor], agora=T0)
    abertos = conn.execute("SELECT numero FROM servicenow_incidente WHERE aberto = 1").fetchall()
    assert [a[0] for a in abertos] == ["INC1"]       # o INC3 tem a data de resolução
    incidente = conn.execute("SELECT * FROM incidente WHERE origem = 'servicenow'").fetchone()
    assert incidente["item"] == "2.1" and "INC1" in incidente["chave"]
    assert conn.execute("SELECT count(*) FROM incidente WHERE problema_id IS NULL AND origem = 'servicenow'"
                        ).fetchone()[0] == 1          # a triar
    assert conn.execute("SELECT versao FROM servicenow_mudanca").fetchone()[0] == "2.4.0"
    detalhe = coletor.item_operacional(conn, "INC1", T0)
    assert detalhe["item"]["titulo"] == "Falha no extrato"


def test_archer_prazo_vencido_e_item_com_risco_aberto_sem_risco_corporativo(conn, tmp_path):
    escrever(tmp_path / "interno" / "archer", "riscos.csv",
             "id,titulo,descricao,owner,prazo,status,itens\n"
             "RSK-1,Disponibilidade,Risco fictício,Gerência A,2026-11-01,Aberto,2.1\n"
             "RSK-2,Versões,Risco fictício,Gerência B,2026-12-31,Aberto,\n"
             "RSK-3,Dados,Risco fictício,Gerência C,2026-01-01,Mitigado,2.5\n")
    for item, condicao in (("2.1 I", "veredito"), ("2.2 I", "previa"), ("2.5", "plano"), ("fora_do_manual", "problema")):
        conn.execute("INSERT INTO risco (item, condicao, titulo, aberto_em, criado_em, atualizado_em) "
                     "VALUES (?, ?, 'Risco', ?, ?, ?)", (item, condicao, MOMENTO, MOMENTO, MOMENTO))
    coletor = ColetorArcher("archer", fonte(vinculos={"rsk-2": ["2.6.2"]}), diretorio=tmp_path)
    sincronizar(conn, [coletor], agora=T0)
    assert json.loads(conn.execute("SELECT itens FROM archer_risco WHERE id = 'RSK-2'").fetchone()[0]) == ["2.6.2"]
    m = coletor.metricas(conn, T0)
    assert m.detalhes["avisos"] == [
        "Risco RSK-1 (Gerência A): prazo vencido em 01/11/2026",
        "Item 2.2 I: risco aberto no Sentinela sem risco corporativo no Archer",
        "Item 2.5: risco aberto no Sentinela sem risco corporativo no Archer"]   # o RSK-3 está mitigado
    situacoes = {i["id"]: i["situacao"] for i in coletor.visao_operacional(conn, T0)["itens"]}
    assert situacoes == {"RSK-1": "vencido", "RSK-2": "no_prazo", "RSK-3": "encerrado"}


# --- integrado: o cruzamento ----------------------------------------------------------------------------------------

def cruzar(conn, dados: Path, exemplo: bool = False, texto: str = COMPONENTES, **kwargs):
    base_publica(conn, dados, **kwargs)
    internas = [catalogo(conn, dados, exemplo, texto)]
    cruzamento = ColetorCruzamento("cruzamento", fonte(), diretorio=dados)
    ligar_pastas_internas([*internas, cruzamento])
    sincronizar(conn, [*internas, cruzamento], agora=T0)
    return cruzamento, {(r["verificacao"], r["chave"]): json.loads(r["motivos"])
                        for r in conn.execute("SELECT * FROM cruzamento_resultado")}


def test_cruzamento_versao_atras_do_marco_so_com_a_mesma_major(conn, tmp_path):
    marcos = [
        ("Publicada a API Contas v2.4.0.", "2.4.0", "2026-09-01", "accounts"),
        ("A partir de 01/10/2026, a versão 2.3.0 deixará de ser aceita.", "2.3.0", "2026-10-01", "accounts"),
        ("Publicada a API Contas v3.0.0.", "3.0.0", "2026-10-15", "accounts"),           # outra major
        ("Release candidate v2.9.0-rc.1.", "2.9.0-rc.1", "2026-10-20", "accounts"),      # candidata
        ("Publicada a v2.9.0.", "2.9.0", "2026-12-20", "accounts"),                       # ainda não venceu
    ]
    _, resultados = cruzar(conn, tmp_path, marcos=marcos)
    assert resultados[("versao_atras_do_marco", "m1|accounts")] == []
    assert resultados[("versao_atras_do_marco", "m2|accounts")] == [
        "Dream Bank Digital tem a accounts em 2.3.0 em produção, e o marco de 01/09/2026 exige a 2.4.0",
        "Dream Bank Digital tem a accounts em 2.3.0 em produção, e a 2.3.0 deixou de valer em 01/10/2026"]
    incidente = conn.execute("SELECT * FROM incidente WHERE origem = 'cruzamento' AND chave LIKE "
                             "'%versao_atras_do_marco'").fetchone()
    assert (incidente["item"], incidente["prazo_regulatorio"]) == ("2.2 I", normalizar_prazo("2026-09-01"))
    assert "Dream Bank Digital · accounts" in incidente["chave"]


def test_cruzamento_api_declarada_fora_de_producao_e_em_producao_sem_declaracao(conn, tmp_path):
    _, resultados = cruzar(conn, tmp_path, perfil=[("m2", "credit-cards-accounts")])
    assert resultados[("endpoint_ausente_na_marca", "m1|/open-banking/accounts/v2")] == []
    assert resultados[("endpoint_ausente_na_marca", "m1|/open-banking/credit-cards-accounts/v2")] == [
        "Dream Bank declara /open-banking/credit-cards-accounts/v2 no diretório, e o catálogo interno não tem a API "
        "em produção"]
    assert resultados[("endpoint_ausente_na_marca", "m2|/open-banking/loans/v2")] == [
        "Dream Bank Digital tem /open-banking/loans/v2 em produção, e o diretório não a declara"]
    assert resultados[("endpoint_ausente_na_marca", "m2|credit-cards-accounts")] == [
        "Dream Bank Digital tem a família credit-cards-accounts obrigatória pelo perfil, e o diretório não declara "
        "nenhuma API dela"]


def test_cruzamento_contrato_divergente_pela_versao_rotas_e_openapi_exposto(conn, tmp_path):
    texto = COMPONENTES.replace(
        "/open-banking/accounts/v2/accounts/{accountId}/balances;GET;2.4.0;Dream Bank;", "/x;GET;2.4.0;Dream Bank;")
    pasta = tmp_path / "interno" / "catalogo_interno"
    escrever(pasta, "componentes_2026-11-23.csv", texto)
    _, resultados = cruzar(conn, tmp_path)
    assert resultados[("contrato_divergente", "m2|/open-banking/accounts/v2")] == [
        "Dream Bank Digital tem /open-banking/accounts/v2 em 2.3.0, e o portal publica a 2.4.0",
        "Dream Bank Digital: Conta de /open-banking/accounts/v2 não exige companyCnpj, type, que o portal exige"]
    # a fixture regrava o arquivo com as três rotas: a marca principal fica conforme
    assert resultados[("contrato_divergente", "m1|/open-banking/accounts/v2")] == []
    escrever(pasta, "componentes_2026-11-23.csv", texto)
    sincronizar(conn, [ColetorCatalogoInterno("catalogo_interno", fonte(colunas=COLUNAS_COMPONENTES,
                                                                        marcas={"DB Digital": "Dream Bank Digital"}),
                                              diretorio=tmp_path),
                       ColetorCruzamento("cruzamento", fonte(), diretorio=tmp_path)], agora=T0)
    motivos = json.loads(conn.execute("SELECT motivos FROM cruzamento_resultado WHERE chave = "
                                      "'m1|/open-banking/accounts/v2' AND verificacao = 'contrato_divergente'"
                                      ).fetchone()[0])
    assert motivos == ["Dream Bank: 1 operação do portal sem par nas rotas do catálogo interno de "
                       "/open-banking/accounts/v2 (GET /accounts/{}/balances)"]


BACKOFFICE = """componente,rota,versao,marca,metodo
ofb-accounts,/open-banking/accounts/v2/accounts,2.3.0,,GET
ofb-accounts,/open-banking/accounts/v2/accounts/{accountId},2.3.0,,GET
ofb-accounts,/open-banking/accounts/v2/accounts/{accountId}/balances,2.3.0,,GET
ofb-loans,/open-banking/loans/v2/contracts,2.7.0,,GET
"""


def test_cruzamento_com_o_backoffice_unificado_verifica_cada_api_uma_vez(conn, tmp_path):
    """#55: sem marca, o componente atende todas as marcas: a versão e o contrato são verificados uma vez, pelo
    backoffice; a API declarada por qualquer marca e em produção no backoffice fica conforme; a do backoffice que
    nenhuma marca declara é divergente."""
    marcos = [("Publicada a API Contas v2.4.0.", "2.4.0", "2026-09-01", "accounts")]
    _, resultados = cruzar(conn, tmp_path, texto=BACKOFFICE, marcos=marcos)
    assert resultados[("versao_atras_do_marco", "accounts")] == [
        "O backoffice unificado tem a accounts em 2.3.0 em produção, e o marco de 01/09/2026 exige a 2.4.0"]
    assert not any(k[1].startswith(("m1|accounts", "m2|accounts")) for k in resultados)
    assert resultados[("endpoint_ausente_na_marca", "m1|/open-banking/accounts/v2")] == []
    assert resultados[("endpoint_ausente_na_marca", "m2|/open-banking/accounts/v2")] == []
    assert resultados[("endpoint_ausente_na_marca", "m1|/open-banking/credit-cards-accounts/v2")] == [
        "Dream Bank declara /open-banking/credit-cards-accounts/v2 no diretório, e o catálogo interno não tem a API "
        "em produção"]
    assert resultados[("endpoint_ausente_na_marca", "/open-banking/accounts/v2")] == []
    assert resultados[("endpoint_ausente_na_marca", "/open-banking/loans/v2")] == [
        "O backoffice unificado tem /open-banking/loans/v2 em produção, e nenhuma marca a declara no diretório"]
    assert resultados[("contrato_divergente", "/open-banking/accounts/v2")] == [
        "O backoffice unificado tem /open-banking/accounts/v2 em 2.3.0, e o portal publica a 2.4.0"]
    incidente = conn.execute("SELECT * FROM incidente WHERE origem = 'cruzamento' AND chave LIKE "
                             "'%versao_atras_do_marco'").fetchone()
    assert "Todas as marcas · accounts" in incidente["chave"]
    coletor = ColetorCatalogoInterno("catalogo_interno", fonte(), diretorio=tmp_path)
    assert "Backoffice unificado: os componentes atendem todas as marcas" in \
        coletor.metricas(conn, T0).detalhes["observacoes"]
    assert {i["marca"] for i in coletor.visao_operacional(conn, T0)["itens"]} == {"Todas as marcas"}


def test_aderencia_das_fontes_publicas_so_vira_calculada_com_os_dados_reais(conn, tmp_path):
    cruzamento, resultados = cruzar(conn, tmp_path, exemplo=True)
    assert cruzamento.exemplo is True
    assert aderencia_publica(conn, "diretorio") == ("fixa", 1.0)
    m = ColetorDiretorio("diretorio", FonteConfig(nome="Diretório", descricao="x", ordem=1)).metricas(conn, T0)
    assert (m.aderencia_tipo, m.aderencia) == ("fixa", 1.0)
    assert m.detalhes["observacoes"][-1].startswith("Aderência fixa: a calculada vem do cruzamento")
    incidente = conn.execute("SELECT exemplo FROM incidente WHERE origem = 'cruzamento' LIMIT 1").fetchone()
    assert incidente["exemplo"] == 1
    m = cruzamento.metricas(conn, T0)
    assert m.aderencia_tipo == "calculada" and m.detalhes["observacoes"][-1].startswith("Cruzamento sobre a massa")

    (tmp_path / "interno" / "catalogo_interno" / MARCADOR_EXEMPLO).unlink()
    sincronizar(conn, [catalogo(conn, tmp_path), cruzamento], agora=T0)
    conformes = sum(not v for k, v in resultados.items() if k[0] == "endpoint_ausente_na_marca")
    total = sum(1 for k in resultados if k[0] == "endpoint_ausente_na_marca")
    assert aderencia_publica(conn, "diretorio") == ("calculada", conformes / total)
    m = ColetorDiretorio("diretorio", FonteConfig(nome="Diretório", descricao="x", ordem=1)).metricas(conn, T0)
    assert m.aderencia_tipo == "calculada"
    assert m.detalhes["observacoes"][-1] == (f"Aderência pelo cruzamento com os dados internos (api ausente na "
                                             f"marca): {conformes} de {total} conformes")
    m = ColetorInformes("informes", FonteConfig(nome="Informes", descricao="x", ordem=1)).metricas(conn, T0)
    assert m.aderencia_tipo == "calculada"    # sem marco nenhum, as versões ficam conformes


# --- integrado: a massa de exemplo -----------------------------------------------------------------------------------

def test_massa_sem_base_publica_usa_o_conjunto_fixo_e_marca_o_exemplo(conn, tmp_path):
    contagem = gerar(conn, tmp_path, T0)
    assert set(contagem) == {"catalogo_interno/componentes", "dynatrace/metricas", "dynatrace/problemas",
                             "servicenow/incidentes", "servicenow/mudancas", "archer/riscos"}
    for fonte_id in ("catalogo_interno", "dynatrace", "servicenow", "archer"):
        assert (tmp_path / "interno" / fonte_id / MARCADOR_EXEMPLO).exists()
    coletores = [ColetorCatalogoInterno("catalogo_interno", fonte(), diretorio=tmp_path),
                 ColetorDynatrace("dynatrace", fonte(), diretorio=tmp_path),
                 ColetorServiceNow("servicenow", fonte(), diretorio=tmp_path),
                 ColetorArcher("archer", fonte(), diretorio=tmp_path)]
    sincronizar(conn, coletores, agora=T0)
    for c in coletores:
        m = c.metricas(conn, T0)
        assert m.detalhes["lacunas"] == [], c.fonte_id
        assert m.completude == 1.0
    assert conn.execute("SELECT count(*) FROM incidente WHERE exemplo = 0").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM incidente WHERE exemplo = 1 AND origem = 'servicenow'"
                        ).fetchone()[0] == 2
    # #55: o backoffice é unificado, e a massa sai sem marca nos componentes
    assert conn.execute("SELECT count(*) FROM interno_componente WHERE marca IS NOT NULL").fetchone()[0] == 0


def test_massa_com_a_base_publica_gera_divergencias_e_nao_sobrescreve_exports_reais(conn, tmp_path):
    base_publica(conn, tmp_path)
    gerar(conn, tmp_path, T0)
    gerar(conn, tmp_path, T0)       # de novo: a pasta é de exemplo
    assert len(list((tmp_path / "interno" / "catalogo_interno").glob("*.csv"))) == 1
    coletores = [ColetorCatalogoInterno("catalogo_interno", fonte(), diretorio=tmp_path),
                 ColetorServiceNow("servicenow", fonte(), diretorio=tmp_path),
                 ColetorCruzamento("cruzamento", fonte(), diretorio=tmp_path)]
    sincronizar(conn, coletores, agora=T0)
    divergentes = {r[0] for r in conn.execute("SELECT verificacao FROM cruzamento_resultado WHERE conforme = 0")}
    assert divergentes == {"endpoint_ausente_na_marca", "contrato_divergente"}
    assert (tmp_path / "interno" / "catalogo_interno" / "openapi").is_dir()

    real = tmp_path / "interno" / "archer"
    (real / MARCADOR_EXEMPLO).unlink()
    with pytest.raises(PastaReal, match="exports reais"):
        gerar(conn, tmp_path, T0)
    assert (real / "riscos_2026-11-23.csv").exists()
