"""#5, #6, #7 e #8: coletores públicos com HTTP simulado e massa fictícia.

Nenhum teste daqui acessa a rede: o `Portal` responde como o Confluence do portal,
o diretório, o GitHub e o Mailchimp, e conta as requisições para provar o sync
incremental. Os dados (CNPJs, marcas, informes, páginas) são inventados.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import yaml
from pydantic import ValidationError

from sentinela import banco
from sentinela.banco import criar_banco
from sentinela.catalogo_referencias.coletor import (
    ColetorCatalogo,
    ColetorGuiaUx,
    _listagem_completa_em,
    chave_versao,
    escolher_versoes,
    extrair_link_yaml,
    extrair_versao,
)
from sentinela.coleta_metricas.exemplo import ColetorExemplo
from sentinela.coleta_metricas.orquestrador import sincronizar
from sentinela.coletores import COLETORES_REAIS, montar_coletores
from sentinela.config import ErroConfig, FonteConfig, carregar_config
from sentinela.diretorio.coletor import ColetorDiretorio, raiz_cnpj
from sentinela.http_publico import Acesso, Confluence, ErroFontePublica, exigir_host, html_para_texto
from sentinela.informes import coletor as modulo_informes
from sentinela.informes.coletor import (
    ERRO_PDF_SEM_OCR,
    ERRO_SEM_TEXTO_NEM_OCR,
    RE_VERSAO_MARCO,
    ColetorInformes,
    extrair_marcos,
    ler_tabela_informes,
    normalizar_url_informe,
    ocr_disponivel,
    texto_por_ocr,
)
from sentinela.iqd.coletor import ColetorIqd
from sentinela.pcm.coletor import ColetorPcm
from sentinela.service_desk.coletor import ColetorServiceDesk
from sentinela.service_desk.mqd_fvp import ColetorFvp, ColetorMqd

T0 = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
CONFLUENCE = "openfinancebrasil.atlassian.net"


# --- servidor falso ----------------------------------------------------------

class Portal:
    """Responde por host e caminho; o Confluence tem busca, páginas e anexos."""

    def __init__(self) -> None:
        self.rotas: dict[tuple[str, str], object] = {}
        self.buscas: dict[str, list[dict]] = {}
        self.paginas: dict[str, dict] = {}
        self.anexos: dict[str, list[dict]] = {}
        self.filhos: dict[str, list[dict]] = {}
        self.requisicoes: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requisicoes.append(request)
        host, caminho = request.url.host, request.url.path
        if host == CONFLUENCE:
            if caminho == "/wiki/rest/api/content/search":
                cql = request.url.params["cql"]
                desde = re.search(r'lastmodified >= "(\d{4}-\d{2}-\d{2})"', cql)
                for chave, resultados in self.buscas.items():
                    if chave in cql:
                        if desde:
                            resultados = [r for r in resultados if r["version"]["when"][:10] >= desde.group(1)]
                        return httpx.Response(200, json={"results": resultados, "_links": {}})
                return httpx.Response(200, json={"results": [], "_links": {}})
            if m := re.fullmatch(r"/wiki/rest/api/content/(\d+)/child/attachment", caminho):
                return httpx.Response(200, json={"results": self.anexos.get(m.group(1), []), "_links": {}})
            if m := re.fullmatch(r"/wiki/rest/api/content/(\d+)/child/page", caminho):
                return httpx.Response(200, json={"results": self.filhos.get(m.group(1), []), "_links": {}})
            if (m := re.fullmatch(r"/wiki/rest/api/content/(\d+)", caminho)) and m.group(1) in self.paginas:
                p = self.paginas[m.group(1)]
                return httpx.Response(200, json={
                    "id": m.group(1), "title": p["title"], "version": {"number": p.get("v", 1)},
                    "body": {"storage": {"value": p["body"]}},
                })
        rota = self.rotas.get((host, caminho))
        if rota is None:
            return httpx.Response(404)
        return rota(request)

    def cliente(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler), follow_redirects=True)

    def contar(self, host: str | None = None, prefixo: str = "") -> int:
        return sum(
            1 for r in self.requisicoes
            if (host is None or r.url.host == host) and r.url.path.startswith(prefixo)
        )


def responder(status: int = 200, conteudo: bytes | str = b"", **headers):
    def rota(_request):
        return httpx.Response(status, content=conteudo, headers=headers)
    return rota


def resultado(pagina_id: str, titulo: str, ancestrais: list[tuple[str, str]], versao: int = 1,
              quando: str = "2026-11-01T10:00:00.000Z") -> dict:
    return {
        "id": pagina_id, "title": titulo,
        "ancestors": [{"id": i, "title": t} for i, t in ancestrais],
        "version": {"number": versao, "when": quando},
        "_links": {"webui": f"/spaces/OF/pages/{pagina_id}"},
    }


def fonte(**parametros) -> FonteConfig:
    return FonteConfig(nome="Fonte de teste", parametros=parametros)


def metrica(conn, fonte_id: str):
    return conn.execute(
        "SELECT * FROM metrica_fonte WHERE fonte_id = ? AND exemplo = 0 ORDER BY id DESC LIMIT 1", (fonte_id,)
    ).fetchone()


# --- utilitários HTTP e de texto ---------------------------------------------

def test_exigir_host_recusa_http_e_hosts_desconhecidos():
    assert exigir_host("https://raw.githubusercontent.com/x.yaml", ["raw.githubusercontent.com"])
    with pytest.raises(ErroFontePublica):
        exigir_host("http://raw.githubusercontent.com/x.yaml", ["raw.githubusercontent.com"])
    with pytest.raises(ErroFontePublica):
        exigir_host("https://malicioso.exemplo/x.yaml", ["raw.githubusercontent.com"])


def test_html_para_texto_ignora_script_e_parametros_de_macro():
    texto = html_para_texto(
        "<p>Olá&nbsp;mundo</p><script>alert(1)</script>"
        '<ac:structured-macro><ac:parameter ac:name="x">lixo</ac:parameter></ac:structured-macro><li>Item</li>'
    )
    assert texto == "Olá mundo\nItem"


def test_confluence_segue_a_paginacao():
    def handler(request):
        if request.url.params.get("cursor") == "2":
            return httpx.Response(200, json={"results": [{"id": "2"}], "_links": {}})
        return httpx.Response(200, json={
            "results": [{"id": "1"}], "_links": {"next": "/rest/api/content/search?cql=x&cursor=2"}})

    acesso = Acesso(httpx.Client(transport=httpx.MockTransport(handler)), pausa=0)
    assert [r["id"] for r in Confluence(acesso).buscar("x")] == ["1", "2"]


def test_acesso_nao_repete_erro_4xx():
    chamadas = []

    def handler(request):
        chamadas.append(request)
        return httpx.Response(404)

    acesso = Acesso(httpx.Client(transport=httpx.MockTransport(handler)), pausa=0, espera=0)
    with pytest.raises(ErroFontePublica, match="HTTP 404"):
        acesso.obter("https://exemplo.teste/x")
    assert len(chamadas) == 1


def test_parametro_com_nome_de_segredo_e_recusado(tmp_path):
    arquivo = tmp_path / "fontes.yaml"
    arquivo.write_text("fontes:\n  diretorio:\n    nome: D\n    parametros:\n      api_token: x\n", encoding="utf-8")
    with pytest.raises(ErroConfig, match="parece um segredo"):
        carregar_config(arquivo)


def test_parametro_desconhecido_do_coletor_e_recusado():
    with pytest.raises(ValidationError):
        ColetorDiretorio("diretorio", fonte(cnpj_dream_bank="1"))


def test_registro_usa_coletores_reais_fora_dos_testes(config, monkeypatch):
    assert set(COLETORES_REAIS) == {"catalogo_openapi", "informes", "diretorio", "guia_ux", "service_desk", "mqd", "fvp",
                                    "quicksight", "pcm", "iqd", "portal_dados", "desconformidades",
                                    "planos_adequacao", "certificacoes", "historico_chamados",
                                    "catalogo_interno", "dynatrace", "servicenow", "archer", "cruzamento"}
    tipos = {c.fonte_id: type(c) for c in montar_coletores(config)}
    assert tipos["diretorio"] is ColetorExemplo
    # sem roteiro de exemplo, só rodam com o coletor real
    assert not {"pcm", "iqd", "portal_dados", "desconformidades", "planos_adequacao", "certificacoes",
                "historico_chamados"} & set(tipos)
    monkeypatch.delenv("SENTINELA_SOMENTE_EXEMPLO")
    tipos = {c.fonte_id: type(c) for c in montar_coletores(config)}
    assert tipos["diretorio"] is ColetorDiretorio
    assert tipos["catalogo_openapi"] is ColetorCatalogo
    assert tipos["informes"] is ColetorInformes
    assert tipos["guia_ux"] is ColetorGuiaUx
    assert tipos["service_desk"] is ColetorServiceDesk
    assert (tipos["mqd"], tipos["fvp"]) == (ColetorMqd, ColetorFvp)
    assert tipos["pcm"] is ColetorPcm
    assert tipos["iqd"] is ColetorIqd
    assert ColetorExemplo not in tipos.values()  # as fontes sem coletor real são pontos cegos


def test_registro_tira_do_service_desk_os_chamados_do_mqd_e_do_fvp(config, conn, monkeypatch):
    monkeypatch.delenv("SENTINELA_SOMENTE_EXEMPLO")

    def chamado(categoria: str, subcategoria: str) -> sqlite3.Row:
        return conn.execute("SELECT ? AS categoria, ? AS subcategoria, 'Terceiro nível' AS terceiro_nivel",
                            (categoria, subcategoria)).fetchone()

    def dono(configuracao, categoria: str, subcategoria: str) -> str | None:
        (service_desk,) = [c for c in montar_coletores(configuracao) if isinstance(c, ColetorServiceDesk)]
        return service_desk.dono(chamado(categoria, subcategoria))

    assert dono(config, "Conformidade", "Ferramenta de Validação em Produção") == "FVP"
    assert dono(config, "Incidentes", "Motor de Qualidade de Dados") == "MQD"
    assert dono(config, "Notificação", "Ferramenta de Validação em Produção") is None
    assert dono(config, "Incidentes", "Plataforma de Coleta de Métricas") == "PCM"  # #12
    assert dono(config, "Solicitação de Informações", "Plataforma de Coleta de Métricas") is None
    sem_fvp = config.model_copy(update={"fontes": {
        **config.fontes, "fvp": config.fontes["fvp"].model_copy(update={"ativa": False})}})
    assert dono(sem_fvp, "Conformidade", "Ferramenta de Validação em Produção") is None


# --- #7 diretório ------------------------------------------------------------

URL_DIRETORIO = ("data.directory.openbankingbrasil.org.br", "/participants")


def org(org_id: str, nome: str, cnpj: str, servidores: list[dict]) -> dict:
    return {
        "OrganisationId": org_id, "OrganisationName": nome, "LegalEntityName": nome, "RegistrationNumber": cnpj,
        "Status": "Active", "AuthorisationServers": servidores,
        "OrgDomainRoleClaims": [{"Role": "CONTA", "Status": "Active"}, {"Role": "PAGTO", "Status": "Inactive"}],
    }


def servidor(as_id: str, nome: str, recursos: list[dict]) -> dict:
    return {"AuthorisationServerId": as_id, "CustomerFriendlyName": nome, "Status": "Active",
            "OpenIDDiscoveryDocument": f"https://auth.{as_id}.teste/.well-known/openid-configuration",
            "ApiResources": recursos}


def recurso(rid: str, familia: str, versao: str, urls: list[str]) -> dict:
    return {"ApiResourceId": rid, "ApiFamilyType": familia, "ApiVersion": versao, "Status": "Active",
            "CertificationStatus": "Self-Certified", "CertificationStartDate": "01/08/2026",
            "CertificationExpirationDate": "01/08/2027",
            "ApiDiscoveryEndpoints": [{"ApiEndpoint": u} for u in urls]}


@pytest.fixture
def diretorio_falso():
    portal = Portal()
    estado = {
        "etag": '"v1"',
        "dados": [
            org("org-dream-bank", "DREAM BANK EXEMPLO S.A.", "11222333000181", [
                servidor("as-1", "Marca Um", [
                    recurso("r1", "accounts", "2.4.2", ["https://api.um.teste/open-banking/accounts/v2/accounts",
                                                         "https://api.um.teste/open-banking/accounts/v2/accounts/{accountId}"]),
                    recurso("r2", "loans", "2.6.0", ["https://api.um.teste/open-banking/loans/v2/contracts"]),
                ]),
                servidor("as-2", "Marca Dois", [recurso("r3", "consents", "3.3.1", [])]),
            ]),
            org("org-b", "BANCO FICTICIO S.A.", "99888777000100", [
                servidor("as-3", "Banco Ficticio", [recurso("r4", "payments-pix", "4.0.1",
                                                             ["https://api.b.teste/open-banking/payments/v4/pix/payments"])]),
            ]),
        ],
    }

    def rota(request):
        if request.headers.get("if-none-match") == estado["etag"]:
            return httpx.Response(304, headers={"etag": estado["etag"]})
        return httpx.Response(200, json=estado["dados"], headers={"etag": estado["etag"]})

    portal.rotas[URL_DIRETORIO] = rota
    portal.estado = estado
    return portal


def coletor_diretorio(portal, tmp_path) -> ColetorDiretorio:
    return ColetorDiretorio("diretorio", fonte(cnpjs_grupo_dream_bank=["11.222.333"]), cliente=portal.cliente(),
                            diretorio=tmp_path, pausa=0)


def test_raiz_cnpj():
    assert raiz_cnpj("11.222.333/0001-81") == "11222333"
    assert raiz_cnpj(None) == ""


def test_diretorio_cataloga_participantes_marcas_e_endpoints(conn, diretorio_falso, tmp_path):
    resultado_sync = sincronizar(conn, [coletor_diretorio(diretorio_falso, tmp_path)], agora=T0)[0]
    assert resultado_sync.status == "sucesso"
    assert resultado_sync.itens_novos == 2

    participantes = {p["id"]: p for p in conn.execute("SELECT * FROM participante")}
    assert participantes["org-dream-bank"]["eh_dream_bank"] == 1
    assert participantes["org-b"]["eh_dream_bank"] == 0
    assert json.loads(participantes["org-dream-bank"]["papeis"]) == ["CONTA"]

    marcas_dream_bank = [m["nome"] for m in conn.execute("SELECT nome FROM marca WHERE eh_dream_bank = 1 ORDER BY nome")]
    assert marcas_dream_bank == ["Marca Dois", "Marca Um"]
    endpoints = conn.execute(
        "SELECT familia_api, url, certificacao_inicio, certificacao_fim FROM marca_endpoint "
        "WHERE marca_id = 'as-1' ORDER BY url").fetchall()
    assert len(endpoints) == 3
    assert (endpoints[0]["certificacao_inicio"], endpoints[0]["certificacao_fim"]) == ("2026-08-01", "2027-08-01")
    sem_url = conn.execute("SELECT url FROM marca_endpoint WHERE marca_id = 'as-2'").fetchall()
    assert [r["url"] for r in sem_url] == [""]

    m = metrica(conn, "diretorio")
    assert (m["completude"], m["aderencia"], m["aderencia_tipo"]) == (1.0, 1.0, "fixa")
    detalhes = json.loads(m["detalhes"])
    assert detalhes["marcas_dream_bank"] == ["Marca Dois", "Marca Um"]
    assert detalhes["perfil_obrigatoriedade"] == "ausente"


def test_diretorio_sync_incremental(conn, diretorio_falso, tmp_path):
    coletor = coletor_diretorio(diretorio_falso, tmp_path)
    sincronizar(conn, [coletor], agora=T0)
    atualizado_dream_bank = conn.execute("SELECT atualizado_em FROM participante WHERE id = 'org-dream-bank'").fetchone()[0]

    segundo = sincronizar(conn, [coletor], agora=T0 + timedelta(hours=1))[0]
    assert diretorio_falso.requisicoes[-1].headers["if-none-match"] == '"v1"'
    assert (segundo.status, segundo.itens_novos, segundo.itens_alterados) == ("sucesso", 0, 0)

    diretorio_falso.estado["etag"] = '"v2"'
    banco_b = diretorio_falso.estado["dados"][1]
    banco_b["AuthorisationServers"][0]["ApiResources"].append(
        recurso("r5", "consents", "3.3.1", ["https://api.b.teste/open-banking/consents/v3/consents"]))
    terceiro = sincronizar(conn, [coletor], agora=T0 + timedelta(hours=2))[0]
    assert (terceiro.itens_novos, terceiro.itens_alterados) == (0, 1)
    assert conn.execute("SELECT atualizado_em FROM participante WHERE id = 'org-dream-bank'").fetchone()[0] == atualizado_dream_bank
    assert conn.execute("SELECT count(*) FROM marca_endpoint WHERE marca_id = 'as-3'").fetchone()[0] == 2

    diretorio_falso.estado["etag"] = '"v3"'
    diretorio_falso.estado["dados"].pop(1)
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=3))
    assert conn.execute("SELECT listado FROM participante WHERE id = 'org-b'").fetchone()[0] == 0
    assert conn.execute("SELECT listada FROM marca WHERE id = 'as-3'").fetchone()[0] == 0
    assert metrica(conn, "diretorio")["completude_denominador"] == 1


def test_diretorio_ignora_a_ordem_das_listas_e_migra_o_hash_antigo(conn, diretorio_falso, tmp_path):
    coletor = coletor_diretorio(diretorio_falso, tmp_path)
    sincronizar(conn, [coletor], agora=T0)

    diretorio_falso.estado["etag"] = '"v2"'
    dream_bank = diretorio_falso.estado["dados"][0]
    dream_bank["AuthorisationServers"].reverse()
    dream_bank["AuthorisationServers"][1]["ApiResources"].reverse()
    segundo = sincronizar(conn, [coletor], agora=T0 + timedelta(hours=1))[0]
    assert (segundo.status, segundo.itens_novos, segundo.itens_alterados) == ("sucesso", 0, 0)

    conn.execute("UPDATE participante SET hash = 'hash-sem-versao'")
    conn.commit()
    diretorio_falso.estado["etag"] = '"v3"'
    terceiro = sincronizar(conn, [coletor], agora=T0 + timedelta(hours=2))[0]
    assert terceiro.itens_alterados == 0
    assert {linha[0][:3] for linha in conn.execute("SELECT hash FROM participante")} == {"v2:"}


def test_diretorio_le_e_valida_o_perfil_de_obrigatoriedade(conn, diretorio_falso, tmp_path):
    perfil = tmp_path / "perfil_obrigatoriedade.yaml"
    perfil.write_text(yaml.safe_dump({"marcas": [
        {"marca": "marca um", "familias": {"accounts": "obrigatoria", "loans": "opcional"}},
        {"marca": "as-2", "familias": {"consents": "nao_se_aplica"}, "observacao": "Só consentimento"},
    ]}), encoding="utf-8")
    coletor = coletor_diretorio(diretorio_falso, tmp_path)
    assert sincronizar(conn, [coletor], agora=T0)[0].status == "sucesso"
    linhas = conn.execute(
        "SELECT marca_id, familia_api, obrigatoriedade FROM perfil_obrigatoriedade ORDER BY marca_id, familia_api"
    ).fetchall()
    assert [tuple(linha) for linha in linhas] == [
        ("as-1", "accounts", "obrigatoria"), ("as-1", "loans", "opcional"), ("as-2", "consents", "nao_se_aplica")]
    assert json.loads(metrica(conn, "diretorio")["detalhes"])["perfil_obrigatoriedade"] == {"marcas": 2}

    perfil.unlink()
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=1))
    assert conn.execute("SELECT count(*) FROM perfil_obrigatoriedade").fetchone()[0] == 0


@pytest.mark.parametrize(
    "conteudo, trecho",
    [
        ({"marcas": [{"marca": "Marca Inexistente", "familias": {"accounts": "obrigatoria"}}]}, "não está entre as marcas"),
        ({"marcas": [{"marca": "Banco Ficticio", "familias": {"accounts": "obrigatoria"}}]}, "não está entre as marcas"),
        ({"marcas": [{"marca": "Marca Um", "familias": {"contas": "obrigatoria"}}]}, "família 'contas'"),
        ({"marcas": [{"marca": "Marca Um", "familias": {"accounts": "talvez"}}]}, "inválido"),
        ({"marcas": [{"marca": "Marca Um", "familias": {}}, {"marca": "as-1", "familias": {}}]}, "mais de uma vez"),
        ({"perfis": []}, "inválido"),
    ],
)
def test_diretorio_recusa_perfil_invalido(conn, diretorio_falso, tmp_path, conteudo, trecho):
    (tmp_path / "perfil_obrigatoriedade.yaml").write_text(yaml.safe_dump(conteudo), encoding="utf-8")
    resultado_sync = sincronizar(conn, [coletor_diretorio(diretorio_falso, tmp_path)], agora=T0)[0]
    assert resultado_sync.status == "erro"
    assert "Perfil de obrigatoriedade inválido" in resultado_sync.erro
    assert trecho in resultado_sync.erro
    assert conn.execute("SELECT count(*) FROM participante").fetchone()[0] == 0


# --- #5 catálogo OpenAPI -----------------------------------------------------

RAIZ_ESPACO = ("1", "Open Finance Brasil")
RAIZ_SPEC = ("100", "Especificações de APIs")
DC = ("200", "Dados Cadastrais e Transacionais - DC")
SV = ("300", "Serviços - SV")
CONTAS = ("210", "[DC] API - Contas")
CONTAS_DOC = ("211", "Documentação Técnica - API Contas")
CONSENT = ("220", "[DC] API - Consentimento")
CONSENT_DOC = ("221", "Documentação Técnica - API Consentimento")
PAGTOS = ("310", "[SV] API - Pagamentos")
RAW = "https://raw.githubusercontent.com/OpenBanking-Brasil/all-services-repo/refs/heads/main"


def openapi(versao: str, caminho: str) -> bytes:
    return yaml.safe_dump({
        "openapi": "3.0.0", "info": {"title": "API fictícia", "version": versao},
        "servers": [{"url": f"https://api.banco.teste{caminho}"}], "paths": {},
    }).encode()


@pytest.fixture
def portal_catalogo():
    portal = Portal()
    base = [RAIZ_ESPACO, RAIZ_SPEC]
    portal.buscas["ancestor=100"] = [
        resultado("212", "Swagger- API Contas v2.5.1", base + [DC, CONTAS, CONTAS_DOC]),
        resultado("213", "Histórico de Especificações - [DC] Contas", base + [DC, CONTAS]),
        resultado("214", "Informações Técnicas - Contas - v2.4.0",
                  base + [DC, CONTAS, ("213", "Histórico de Especificações - [DC] Contas")]),
        resultado("222", "Swagger- API Consentimento v3.3.1", base + [DC, CONSENT, CONSENT_DOC]),
        resultado("223", "Swagger- API Consentimento v3.4.0-rc1", base + [DC, CONSENT, CONSENT_DOC]),
        resultado("312", "Informações Técnicas - [SV] Pagamentos - v5.0.0",
                  base + [SV, PAGTOS, ("311", "v5.0.0 - [SV] Pagamentos")]),
        resultado("314", "Informações Técnicas - [SV] Pagamentos - v4.0.1",
                  base + [SV, PAGTOS, ("313", "v4.0.1 - [SV] Pagamentos")]),
        resultado("315", "Changelog - [SV] Pagamentos - v5.0.0 - v4.0.1",
                  base + [SV, PAGTOS, ("311", "v5.0.0 - [SV] Pagamentos")]),
    ]
    portal.paginas.update({
        "212": {"title": "Swagger- API Contas v2.5.1", "body": f'<a href="{RAW}/api_accounts/2.5.1.yaml">yaml</a>'},
        "222": {"title": "Swagger- API Consentimento v3.3.1", "body": (
            '<ri:url ri:value="https://openbanking-brasil.github.io/openapi/swagger-apis/consents/?urls.primaryName=3.3.1"/>'
            '<a href="https://openbanking-brasil.github.io/openapi/swagger-apis/consents/3.3.1.yml">yml</a>')},
        "223": {"title": "Swagger- API Consentimento v3.4.0-rc1", "body": f'<a href="{RAW}/api_consents/3.4.0-rc.1.yaml">x</a>'},
        "312": {"title": "Informações Técnicas - [SV] Pagamentos - v5.0.0",
                "body": '<ac:link><ri:attachment ri:filename="Payments - 5.0.0.yaml"/></ac:link>'},
        "314": {"title": "Informações Técnicas - [SV] Pagamentos - v4.0.1", "body": f'<a href="{RAW}/api_payments/4.0.1.yaml">x</a>'},
    })
    portal.anexos["312"] = [
        {"title": "4.0.1.yaml", "_links": {"download": "/download/attachments/312/4.0.1.yaml?version=1"}},
        {"title": "Payments - 5.0.0.yaml",
         "_links": {"download": "/download/attachments/312/Payments%20-%205.0.0.yaml?version=1"}},
    ]
    portal.rotas[("raw.githubusercontent.com", "/OpenBanking-Brasil/all-services-repo/refs/heads/main/api_accounts/2.5.1.yaml")] = \
        responder(conteudo=openapi("2.5.1", "/open-banking/accounts/v2"))
    portal.rotas[("openbanking-brasil.github.io", "/openapi/swagger-apis/consents/3.3.1.yml")] = \
        responder(conteudo=openapi("3.3.1", "/open-banking/consents/v3"))
    portal.rotas[(CONFLUENCE, "/wiki/download/attachments/312/Payments - 5.0.0.yaml")] = \
        responder(conteudo=openapi("5.0.0", "/open-banking/payments/v5"))
    return portal


def coletor_catalogo(portal, tmp_path, **parametros) -> ColetorCatalogo:
    return ColetorCatalogo("catalogo_openapi", fonte(pagina_especificacoes="100", **parametros),
                           cliente=portal.cliente(), diretorio=tmp_path, pausa=0)


@pytest.mark.parametrize(
    "titulo, esperado",
    [
        ("Informações Técnicas - [DC] Empréstimos - v2.7.0", "2.7.0"),
        ("Swagger- API Consentimento v3.4.0-rc1", "3.4.0-rc1"),
        ("Swagger - v1.0.0-RC.1 - [PC] Portabilidade de Crédito - CF", "1.0.0-RC.1"),
        ("Informações Técnicas - [DC] Câmbio - 1.1.0", "1.1.0"),
        ("Documentação Técnica - API Contas", None),
    ],
)
def test_extrair_versao(titulo, esperado):
    assert extrair_versao(titulo) == esperado


def test_ordem_e_escolha_de_versoes():
    ordenadas = sorted(["2.6.0", "2.6.0-beta.1", "2.10.0", "2.7.0-rc.1", "2.7.0"], key=chave_versao)
    assert ordenadas == ["2.6.0-beta.1", "2.6.0", "2.7.0-rc.1", "2.7.0", "2.10.0"]
    assert chave_versao("3.4.0-rc1") == chave_versao("3.4.0-rc.1")
    assert escolher_versoes(["3.3.1", "3.4.0-rc1"]) == ("3.3.1", "3.4.0-rc1")
    assert escolher_versoes(["2.6.0-beta.1", "2.6.0", "2.7.0"]) == ("2.7.0", None)
    assert escolher_versoes(["1.0.0-RC.1"]) == ("1.0.0-RC.1", None)


def test_extrair_link_yaml_prefere_o_raw_da_versao():
    corpo = (f'<a href="{RAW}/api/2.2.0.yaml"/><a href="{RAW}/api/2.2.1.yaml"/>'
             '<a href="https://openbanking-brasil.github.io/x/?urls.primaryName=2.2.1"/>')
    assert extrair_link_yaml(corpo, "2.2.1") == ("url", f"{RAW}/api/2.2.1.yaml")
    assert extrair_link_yaml('<ri:attachment ri:filename="Pix 1.0.yaml"/>') == ("anexo", "Pix 1.0.yaml")
    assert extrair_link_yaml("<p>sem link</p>") is None


def test_catalogo_baixa_so_a_versao_mais_recente(conn, portal_catalogo, tmp_path):
    resultado_sync = sincronizar(conn, [coletor_catalogo(portal_catalogo, tmp_path)], agora=T0)[0]
    assert resultado_sync.status == "sucesso", resultado_sync.erro
    assert resultado_sync.itens_novos == 3

    apis = {a["nome"]: a for a in conn.execute("SELECT * FROM api_endpoint")}
    assert set(apis) == {"[DC] API - Contas", "[DC] API - Consentimento", "[SV] API - Pagamentos"}
    contas = apis["[DC] API - Contas"]
    assert (contas["versao"], contas["yaml_baixado"], contas["caminho"]) == ("2.5.1", 1, "/open-banking/accounts/v2")
    assert (tmp_path / contas["yaml_arquivo"]).read_bytes() == openapi("2.5.1", "/open-banking/accounts/v2")
    consent = apis["[DC] API - Consentimento"]
    assert (consent["versao"], consent["versao_candidata"], consent["yaml_versao"]) == ("3.3.1", "3.4.0-rc1", "3.3.1")
    pagtos = apis["[SV] API - Pagamentos"]
    assert (pagtos["versao"], pagtos["yaml_baixado"], pagtos["caminho"]) == ("5.0.0", 1, "/open-banking/payments/v5")
    familias = [f["nome"] for f in conn.execute("SELECT nome FROM api_familia ORDER BY nome")]
    assert familias == ["Dados Cadastrais e Transacionais - DC", "Serviços - SV"]

    caminhos = [r.url.path for r in portal_catalogo.requisicoes]
    assert not any("2.4.0" in c or "3.4.0" in c or "4.0.1" in c for c in caminhos)

    m = metrica(conn, "catalogo_openapi")
    assert (m["completude"], m["completude_numerador"], m["aderencia_tipo"]) == (1.0, 3, "fixa")
    assert json.loads(m["detalhes"])["versoes_candidatas"] == 1


def test_catalogo_sync_incremental_e_versao_nova(conn, portal_catalogo, tmp_path):
    coletor = coletor_catalogo(portal_catalogo, tmp_path)
    sincronizar(conn, [coletor], agora=T0)
    downloads = portal_catalogo.contar("raw.githubusercontent.com") + portal_catalogo.contar("openbanking-brasil.github.io")
    corpos = portal_catalogo.contar(CONFLUENCE, "/wiki/rest/api/content/2")

    segundo = sincronizar(conn, [coletor], agora=T0 + timedelta(hours=1))[0]
    assert (segundo.status, segundo.itens_novos, segundo.itens_alterados) == ("sucesso", 0, 0)
    assert portal_catalogo.contar("raw.githubusercontent.com") + portal_catalogo.contar(
        "openbanking-brasil.github.io") == downloads
    assert portal_catalogo.contar(CONFLUENCE, "/wiki/rest/api/content/2") == corpos
    assert portal_catalogo.contar(CONFLUENCE, "/wiki/download/") == 1

    nova = resultado("216", "Swagger- API Contas v2.6.0", [RAIZ_ESPACO, RAIZ_SPEC, DC, CONTAS, CONTAS_DOC])
    portal_catalogo.buscas["ancestor=100"].append(nova)
    portal_catalogo.paginas["216"] = {"title": "Swagger- API Contas v2.6.0",
                                      "body": f'<a href="{RAW}/api_accounts/2.6.0.yaml">yaml</a>'}
    terceiro = sincronizar(conn, [coletor], agora=T0 + timedelta(hours=2))[0]
    assert (terceiro.status, terceiro.itens_alterados) == ("sucesso", 1)
    contas = conn.execute("SELECT * FROM api_endpoint WHERE pagina_api_id = '210'").fetchone()
    assert (contas["versao"], contas["yaml_baixado"]) == ("2.6.0", 0)
    assert "HTTP 404" in contas["erro"]
    m = metrica(conn, "catalogo_openapi")
    assert (m["completude_numerador"], m["completude_denominador"]) == (2, 3)

    portal_catalogo.rotas[("raw.githubusercontent.com",
                           "/OpenBanking-Brasil/all-services-repo/refs/heads/main/api_accounts/2.6.0.yaml")] = \
        responder(conteudo=openapi("2.6.0", "/open-banking/accounts/v2"))
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=3))
    contas = conn.execute("SELECT * FROM api_endpoint WHERE pagina_api_id = '210'").fetchone()
    assert (contas["yaml_baixado"], contas["yaml_versao"], contas["erro"]) == (1, "2.6.0", None)
    assert sorted(p.name for p in (tmp_path / "catalogo" / "210").iterdir()) == ["2.6.0.yaml"]
    assert metrica(conn, "catalogo_openapi")["completude"] == 1.0


def test_catalogo_rebaixa_arquivo_apagado_e_marca_api_retirada(conn, portal_catalogo, tmp_path):
    coletor = coletor_catalogo(portal_catalogo, tmp_path)
    sincronizar(conn, [coletor], agora=T0)
    arquivo = conn.execute("SELECT yaml_arquivo FROM api_endpoint WHERE pagina_api_id = '210'").fetchone()[0]
    (tmp_path / arquivo).unlink()
    portal_catalogo.buscas["ancestor=100"] = [
        r for r in portal_catalogo.buscas["ancestor=100"] if r["id"] not in ("312", "314", "315")]
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=1))
    assert (tmp_path / arquivo).exists()
    # A listagem incremental não enxerga página apagada; a completa, uma vez por dia, enxerga.
    assert conn.execute("SELECT publicado FROM api_endpoint WHERE pagina_api_id = '310'").fetchone()[0] == 1
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=25))
    assert conn.execute("SELECT publicado FROM api_endpoint WHERE pagina_api_id = '310'").fetchone()[0] == 0
    assert not conn.execute("SELECT 1 FROM pagina_portal WHERE id IN ('312', '314', '315')").fetchall()
    m = metrica(conn, "catalogo_openapi")
    assert (m["completude_numerador"], m["completude_denominador"]) == (2, 2)


def buscas_feitas(portal: Portal) -> list[str]:
    return [r.url.params["cql"] for r in portal.requisicoes if r.url.path == "/wiki/rest/api/content/search"]


def test_catalogo_lista_so_o_que_mudou_e_refaz_a_listagem_completa_por_dia(conn, portal_catalogo, tmp_path):
    coletor = coletor_catalogo(portal_catalogo, tmp_path)
    sincronizar(conn, [coletor], agora=T0)
    assert buscas_feitas(portal_catalogo) == ["ancestor=100 and type=page"]
    assert conn.execute("SELECT count(*) FROM pagina_portal WHERE raiz_id = '100'").fetchone()[0] == 8
    cursor = conn.execute("SELECT cursor_novo FROM coleta WHERE fonte_id = 'catalogo_openapi'").fetchone()[0]
    assert json.loads(cursor) == {"listagem_completa_em": "2026-11-16T12:00:00Z"}

    # A página da API muda de nome. Só ela vem do portal; as páginas técnicas, que não mudaram, guardam o
    # nome antigo nos ancestrais, e o nome novo vem da própria página da API.
    portal_catalogo.buscas["ancestor=100"].append(
        resultado("210", "[DC] API - Contas PF", [RAIZ_ESPACO, RAIZ_SPEC, DC], quando="2026-11-16T13:00:00.000Z"))
    portal_catalogo.requisicoes.clear()
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=2))
    assert buscas_feitas(portal_catalogo) == ['ancestor=100 and type=page and lastmodified >= "2026-10-30"']
    assert conn.execute("SELECT nome FROM api_endpoint WHERE pagina_api_id = '210'").fetchone()[0] == \
        "[DC] API - Contas PF"

    portal_catalogo.requisicoes.clear()
    terceiro = sincronizar(conn, [coletor], agora=T0 + timedelta(hours=3))[0]
    assert (terceiro.status, terceiro.itens_novos, terceiro.itens_alterados) == ("sucesso", 0, 0)
    assert buscas_feitas(portal_catalogo) == ['ancestor=100 and type=page and lastmodified >= "2026-11-14"']
    vindas = conn.execute("SELECT id FROM pagina_portal WHERE vista_em = '2026-11-16T15:00:00Z'").fetchall()
    assert [linha[0] for linha in vindas] == ["210"]
    ultimo_cursor = conn.execute(
        "SELECT cursor_novo FROM coleta WHERE fonte_id = 'catalogo_openapi' ORDER BY id DESC").fetchone()[0]
    assert ultimo_cursor == cursor

    portal_catalogo.requisicoes.clear()
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=24))
    assert buscas_feitas(portal_catalogo) == ["ancestor=100 and type=page"]


@pytest.mark.parametrize("cursor, esperado", [
    (None, None),
    ("2026-11-01T10:00:00.000Z", None),        # cursor de antes da listagem incremental
    ('{"outra": 1}', None),
    ('{"listagem_completa_em": "2026-11-16T12:00:00Z"}', datetime(2026, 11, 16, 12, tzinfo=UTC)),
])
def test_cursor_do_catalogo_guarda_a_ultima_listagem_completa(cursor, esperado):
    assert _listagem_completa_em(cursor) == esperado


def test_catalogo_sem_apis_e_erro(conn, tmp_path):
    resultado_sync = sincronizar(conn, [coletor_catalogo(Portal(), tmp_path)], agora=T0)[0]
    assert resultado_sync.status == "erro"
    assert "Nenhuma API encontrada" in resultado_sync.erro


# --- #8 guia de UX -----------------------------------------------------------

GUIA = [RAIZ_ESPACO, ("50", "Diretrizes Técnicas e Operacionais"), ("600", "v.02.00.00 Guia de Experiência do Usuário")]
SOBRE = ("610", "v.02.00.00 Sobre o Guia")
ORIENT = ("612", "v.02.00.00 Orientações transversais")
PAGAM = ("620", "v.02.00.00 Pagamentos")
PIX = ("621", "v.02.00.00 Pix")


@pytest.fixture
def portal_guia():
    portal = Portal()
    portal.filhos["50"] = [
        {"id": "500", "title": "v.01.00.00 Guia de Experiência do Usuário"},
        {"id": "600", "title": "v.02.00.00 Guia de Experiência do Usuário"},
        {"id": "700", "title": "Guia de Experiência do Usuário - rascunho"},
        {"id": "710", "title": "Guia de Prevenção a Fraudes"},
        {"id": "720", "title": "v.00.09.00 Pagamentos"},
    ]
    paginas = [
        (SOBRE, GUIA), (("611", "v.02.00.00 Changelog"), GUIA + [SOBRE]), (ORIENT, GUIA + [SOBRE]),
        (("613", "v.02.00.00 Boas práticas para desktop"), GUIA + [SOBRE, ORIENT]),
        (PAGAM, GUIA), (PIX, GUIA + [PAGAM]), (("622", "v.02.00.00 Pix via JSR"), GUIA + [PAGAM, PIX]),
        (("630", "v.02.00.00 Anexos"), GUIA), (("640", "v.02.00.00 Ambiente Open Finance"), GUIA),
    ]
    portal.buscas["ancestor=600"] = [resultado(i, t, anc) for (i, t), anc in paginas]
    for (i, t), _ in paginas:
        portal.paginas[i] = {"title": t, "body": (
            f"<h1>{t}</h1><p>Requisito da página {i}.</p>"
            '<ac:structured-macro><ac:parameter ac:name="cor">azul</ac:parameter></ac:structured-macro>')}
    return portal


def coletor_guia(portal, **parametros) -> ColetorGuiaUx:
    return ColetorGuiaUx("guia_ux", fonte(pagina_guias="50", **parametros), cliente=portal.cliente(), pausa=0)


def test_guia_cataloga_jornadas_e_boas_praticas_da_versao_vigente(conn, portal_guia):
    resultado_sync = sincronizar(conn, [coletor_guia(portal_guia)], agora=T0)[0]
    assert resultado_sync.status == "sucesso", resultado_sync.erro
    linhas = {r["pagina_id"]: r for r in conn.execute("SELECT * FROM jornada_referencia")}
    assert set(linhas) == {"612", "613", "620", "621", "622", "640"}
    jsr = linhas["622"]
    assert (jsr["tipo"], jsr["secao"], jsr["nome"], jsr["caminho"]) == (
        "jornada", "Pagamentos", "Pix via JSR", "Pagamentos > Pix > Pix via JSR")
    assert jsr["versao_guia"] == "v.02.00.00"
    assert jsr["url"] == "https://openfinancebrasil.atlassian.net/wiki/spaces/OF/pages/622"
    assert "Requisito da página 622." in jsr["texto"] and "azul" not in jsr["texto"]
    assert linhas["613"]["tipo"] == "boa_pratica"
    assert linhas["640"]["tipo"] == "boa_pratica"

    m = metrica(conn, "guia_ux")
    assert (m["completude"], m["aderencia_tipo"]) == (1.0, "fixa")
    assert json.loads(m["detalhes"]) == {"versao_guia": "v.02.00.00", "jornadas": 3, "boas_praticas": 3}


def test_guia_sync_incremental_e_versao_nova(conn, portal_guia):
    coletor = coletor_guia(portal_guia)
    sincronizar(conn, [coletor], agora=T0)
    corpos = portal_guia.contar(CONFLUENCE, "/wiki/rest/api/content/6")

    assert sincronizar(conn, [coletor], agora=T0 + timedelta(hours=1))[0].itens_alterados == 0
    assert portal_guia.contar(CONFLUENCE, "/wiki/rest/api/content/6") == corpos

    pagina = next(r for r in portal_guia.buscas["ancestor=600"] if r["id"] == "622")
    pagina["version"]["number"] = 2
    portal_guia.paginas["622"]["body"] = "<p>Texto revisado.</p>"
    assert sincronizar(conn, [coletor], agora=T0 + timedelta(hours=2))[0].itens_alterados == 1
    assert portal_guia.contar(CONFLUENCE, "/wiki/rest/api/content/6") == corpos + 1
    assert conn.execute("SELECT texto FROM jornada_referencia WHERE pagina_id = '622'").fetchone()[0] == "Texto revisado."

    portal_guia.filhos["50"].append({"id": "800", "title": "v.03.00.00 Guia de Experiência do Usuário"})
    raiz_nova = GUIA[:2] + [("800", "v.03.00.00 Guia de Experiência do Usuário")]
    portal_guia.buscas["ancestor=800"] = [resultado("820", "v.03.00.00 Pagamentos", raiz_nova)]
    portal_guia.paginas["820"] = {"title": "v.03.00.00 Pagamentos", "body": "<p>Novo guia.</p>"}
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=3))
    vigentes = conn.execute("SELECT pagina_id, versao_guia FROM jornada_referencia WHERE vigente = 1").fetchall()
    assert [tuple(v) for v in vigentes] == [("820", "v.03.00.00")]
    assert metrica(conn, "guia_ux")["completude_denominador"] == 1


def test_guia_respeita_o_limite_de_paginas(conn, portal_guia):
    sincronizar(conn, [coletor_guia(portal_guia, max_paginas=2)], agora=T0)
    m = metrica(conn, "guia_ux")
    assert (m["completude_numerador"], m["completude_denominador"]) == (2, 6)


# --- #6 informes -------------------------------------------------------------

def pdf_minimo(texto: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({texto}) Tj ET".encode("latin-1")
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    saida = bytearray(b"%PDF-1.4\n")
    posicoes = []
    for numero, objeto in enumerate(objetos, 1):
        posicoes.append(len(saida))
        saida += b"%d 0 obj\n" % numero + objeto + b"\nendobj\n"
    inicio_xref = len(saida)
    saida += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    for posicao in posicoes:
        saida += b"%010d 00000 n \n" % posicao
    saida += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, inicio_xref)
    return bytes(saida)


TABELA_INFORMES = """
<table><tbody>
<tr><td><p><strong>Link</strong></p></td><td><p><strong>Descri&ccedil;&atilde;o</strong></p></td>
<td><p><strong>Data de Envio</strong></p></td></tr>
<tr><td><a href="https://mailchi.mp/abc/informe-3?e=deadbeef">link</a></td>
<td><ul><li><p>Nova vers&atilde;o da API de Consentimento</p></li><li><p>Janela de testes</p></li></ul></td>
<td><time datetime="2026-11-10" /></td></tr>
<tr><td><a href="http://eepurl.com/xyz">http://eepurl.com/xyz</a></td><td><p>Workshop de UX</p></td>
<td><time datetime="2026-11-01" /></td></tr>
<tr><td><a href="https://openbanking-brasil.github.io/areadesenvolvedor/documents/informes/Open_Banking_Informa_84.pdf">pdf</a></td>
<td><p>Certifica&ccedil;&atilde;o funcional</p></td><td><p>08/11/2021</p></td></tr>
<tr><td><p /></td><td><p /></td><td><p /></td></tr>
<tr><td><p>sem link</p></td><td><p>Informe perdido</p></td><td><time datetime="2020-01-01" /></td></tr>
<tr><td><a href="https://malicioso.exemplo/informe">x</a></td><td><p>Link estranho</p></td>
<td><time datetime="2026-10-01" /></td></tr>
</tbody></table>
"""

HTML_INFORME = """<html><head><title>Informe</title><style>.x{color:red}</style></head><body>
<select><option>English</option><option>Español</option></select>
<p>Veja este e-mail no seu navegador</p>
<p>Informe nº 990 | 10/11/2026</p>
<h2>Nova versão da API de Consentimento</h2>
<p>A versão v3.4.0 da API de Consentimento passa a ser obrigatória em produção a partir de 15/01/2027. A janela de testes da FVP abre em 20/11.</p>
<p>Agradecemos a participação de todos. Dúvidas: fulano@exemplo.com</p>
<p>Inscreva-se aqui para recebimento periódico do Open Finance | Informa</p>
<p>This email was sent to fulano@exemplo.com</p>
</body></html>"""


@pytest.fixture
def portal_informes():
    portal = Portal()
    portal.paginas["900"] = {"title": "Repositório de Informes", "v": 7, "body": TABELA_INFORMES}

    def mailchimp(request):
        portal.query_mailchimp = str(request.url.query)
        return httpx.Response(200, text=HTML_INFORME, headers={"content-type": "text/html; charset=utf-8"})

    portal.rotas[("mailchi.mp", "/abc/informe-3")] = mailchimp
    portal.rotas[("eepurl.com", "/xyz")] = responder(302, location="https://us5.campaign-archive.com/?u=1&id=2")
    portal.rotas[("us5.campaign-archive.com", "/")] = responder(
        conteudo="<p>Informe #985 | 01.11.2026</p><p>Lembrete do workshop de UX.</p>"
                 "<p>Não quer mais receber esses e-mails?</p>", **{"content-type": "text/html"})
    portal.rotas[("openbanking-brasil.github.io",
                  "/areadesenvolvedor/documents/informes/Open_Banking_Informa_84.pdf")] = responder(
        conteudo=pdf_minimo("Open Banking Informa 84. Prazo para certificacao: 30/11/2021 na versao 1.0.0."),
        **{"content-type": "application/pdf"})
    return portal


def coletor_informes(portal, **parametros) -> ColetorInformes:
    return ColetorInformes("informes", fonte(pagina_informes="900", **parametros), cliente=portal.cliente(), pausa=0)


def test_normalizar_url_informe_tira_rastreio():
    assert normalizar_url_informe("https://mailchi.mp/abc/x?e=123&utm_source=a") == "https://mailchi.mp/abc/x"
    assert normalizar_url_informe("http://eepurl.com/Ab") == "https://eepurl.com/Ab"
    assert (normalizar_url_informe("https://us5.campaign-archive.com/?u=1&amp;id=2&e=9")
            == "https://us5.campaign-archive.com/?u=1&id=2")


def test_ler_tabela_informes():
    linhas, sem_link = ler_tabela_informes(TABELA_INFORMES)
    assert sem_link == 1
    assert [l.data_envio for l in linhas] == ["2026-11-10", "2026-11-01", "2021-11-08", "2026-10-01"]
    assert linhas[0].assuntos == ["Nova versão da API de Consentimento", "Janela de testes"]
    assert linhas[0].url == "https://mailchi.mp/abc/informe-3"


def test_extrair_marcos():
    marcos = extrair_marcos(
        "Informe nº 990 | 10/11/2026\n"
        "A versão v3.4.0 da API de Consentimento passa a ser obrigatória em produção a partir de 15/01/2027. "
        "A janela de testes da FVP abre em 20/11. Agradecemos a participação de todos.\n"
        "O go-live da versão 2.0.0-rc.1 de Pagamentos ocorre em 3 de março de 2026.\n"
        "Encontro em 27.11.2023 sobre o tema.",
        "2026-11-10",
    )
    resumo = [(m.versao_exigida, m.prazo, m.familia_api, m.status) for m in marcos]
    assert resumo == [
        ("3.4.0", "2027-01-15", "consents", "extraido"),
        (None, "2026-11-20", None, "revisar"),
        ("2.0.0-rc.1", "2026-03-03", "payments-pix", "extraido"),
    ]
    assert RE_VERSAO_MARCO.findall("27.11.2023") == []


def test_extrair_marcos_infere_o_ano_seguinte():
    marcos = extrair_marcos("O prazo vai até 15/01 para a v1.2.0.", "2026-12-10")
    assert [(m.prazo, m.versao_exigida) for m in marcos] == [("2027-01-15", "1.2.0")]


def test_informes_cataloga_textos_e_marcos(conn, portal_informes):
    resultado_sync = sincronizar(conn, [coletor_informes(portal_informes)], agora=T0)[0]
    assert resultado_sync.status == "sucesso", resultado_sync.erro
    assert resultado_sync.itens_novos == 4
    assert "e=" not in portal_informes.query_mailchimp
    assert portal_informes.contar("malicioso.exemplo") == 0

    informes = {i["url"]: i for i in conn.execute("SELECT * FROM informe")}
    mailchimp = informes["https://mailchi.mp/abc/informe-3"]
    assert (mailchimp["numero"], mailchimp["formato"], mailchimp["baixado"]) == (990, "html", 1)
    assert mailchimp["texto"].startswith("Informe nº 990")
    assert "fulano@exemplo.com" not in mailchimp["texto"] and "[e-mail removido]" in mailchimp["texto"]
    assert "Inscreva-se" not in mailchimp["texto"] and "English" not in mailchimp["texto"]
    assert json.loads(mailchimp["assuntos"]) == ["Nova versão da API de Consentimento", "Janela de testes"]
    eepurl = informes["https://eepurl.com/xyz"]
    assert (eepurl["numero"], eepurl["baixado"]) == (985, 1)
    pdf = next(i for u, i in informes.items() if u.endswith(".pdf"))
    assert (pdf["formato"], pdf["numero"], pdf["data_envio"]) == ("pdf", 84, "2021-11-08")
    assert "30/11/2021" in pdf["texto"]
    estranho = informes["https://malicioso.exemplo/informe"]
    assert (estranho["baixado"], estranho["erro"]) == (0, "Host do informe não permitido")

    marcos = conn.execute(
        "SELECT i.numero, m.versao_exigida, m.prazo, m.familia_api, m.status FROM marco_regulatorio m "
        "JOIN informe i ON i.id = m.informe_id ORDER BY i.numero, m.id").fetchall()
    assert [tuple(m) for m in marcos] == [
        (84, "1.0.0", "2021-11-30", None, "extraido"),
        (990, "3.4.0", "2027-01-15", "consents", "extraido"),
        (990, None, "2026-11-20", None, "revisar"),
    ]

    m = metrica(conn, "informes")
    assert (m["completude_numerador"], m["completude_denominador"], m["aderencia_tipo"]) == (3, 4, "fixa")
    detalhes = json.loads(m["detalhes"])
    assert (detalhes["marcos"], detalhes["marcos_revisar"], detalhes["linhas_sem_link"]) == (3, 1, 1)


def test_informes_sync_incremental_e_limite(conn, portal_informes):
    coletor = coletor_informes(portal_informes, max_downloads=1)
    sincronizar(conn, [coletor], agora=T0)
    baixados = [r["url"] for r in conn.execute("SELECT url FROM informe WHERE baixado = 1")]
    assert baixados == ["https://mailchi.mp/abc/informe-3"]

    coletor = coletor_informes(portal_informes)
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=1))
    assert portal_informes.contar("mailchi.mp") == 1
    segundo = sincronizar(conn, [coletor], agora=T0 + timedelta(hours=2))[0]
    assert (segundo.itens_novos, segundo.itens_alterados) == (0, 0)
    assert portal_informes.contar("mailchi.mp") == 1
    assert portal_informes.contar("us5.campaign-archive.com") == 1
    assert conn.execute("SELECT tentativas FROM informe WHERE url LIKE '%malicioso%'").fetchone()[0] == 2
    cursor = conn.execute(
        "SELECT cursor_novo FROM coleta WHERE fonte_id = 'informes' ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert cursor == "7"


# --- #24: PDF sem texto, OCR e lacunas -------------------------------------------

URL_PDF_84 = "https://openbanking-brasil.github.io/areadesenvolvedor/documents/informes/Open_Banking_Informa_84.pdf"


@pytest.fixture
def pdf_sem_texto(portal_informes, monkeypatch):
    """O informe 84 vira um PDF sem texto extraível, como o informe #2 real (texto desenhado como vetor)."""
    portal_informes.rotas[("openbanking-brasil.github.io",
                           "/areadesenvolvedor/documents/informes/Open_Banking_Informa_84.pdf")] = responder(
        conteudo=pdf_minimo(""), **{"content-type": "application/pdf"})
    estado = {"ocr": None}
    monkeypatch.setattr(modulo_informes, "ocr_disponivel", lambda: estado["ocr"] is not None)
    monkeypatch.setattr(modulo_informes, "texto_por_ocr", lambda conteudo: estado["ocr"])
    return estado


def informe_84(conn):
    return conn.execute("SELECT baixado, formato, lido_por_ocr, tentativas, erro FROM informe WHERE url = ?",
                        (URL_PDF_84,)).fetchone()


def test_informe_em_pdf_sem_texto_espera_o_ocr_e_depois_e_lido(conn, portal_informes, pdf_sem_texto):
    coletor = coletor_informes(portal_informes)
    sincronizar(conn, [coletor], agora=T0)
    assert tuple(informe_84(conn)) == (0, None, 0, 1, ERRO_PDF_SEM_OCR)
    lacunas = json.loads(metrica(conn, "informes")["detalhes"])["lacunas"]
    assert f"Certificação funcional (08/11/2021): {ERRO_PDF_SEM_OCR}" in lacunas

    conn.execute("UPDATE informe SET tentativas = 5 WHERE url = ?", (URL_PDF_84,))
    conn.commit()
    downloads = portal_informes.contar("openbanking-brasil.github.io")
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=1))
    assert portal_informes.contar("openbanking-brasil.github.io") == downloads  # limite atingido, sem OCR

    pdf_sem_texto["ocr"] = "Open Banking Informa 84. Prazo para certificacao: 30/11/2021 na versao 1.0.0."
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=2))
    assert tuple(informe_84(conn)) == (1, "pdf", 1, 6, None)
    assert conn.execute("SELECT count(*) FROM marco_regulatorio m JOIN informe i ON i.id = m.informe_id "
                        "WHERE i.url = ?", (URL_PDF_84,)).fetchone()[0] == 1
    lacunas = json.loads(metrica(conn, "informes")["detalhes"])["lacunas"]
    assert not any("Certificação funcional" in lacuna for lacuna in lacunas)


def test_informe_sem_texto_nem_por_ocr_respeita_o_limite(conn, portal_informes, pdf_sem_texto):
    pdf_sem_texto["ocr"] = ""
    coletor = coletor_informes(portal_informes)
    sincronizar(conn, [coletor], agora=T0)
    assert tuple(informe_84(conn)) == (0, None, 0, 1, ERRO_SEM_TEXTO_NEM_OCR)
    conn.execute("UPDATE informe SET tentativas = 5 WHERE url = ?", (URL_PDF_84,))
    conn.commit()
    downloads = portal_informes.contar("openbanking-brasil.github.io")
    sincronizar(conn, [coletor], agora=T0 + timedelta(hours=1))
    assert portal_informes.contar("openbanking-brasil.github.io") == downloads


def test_lacunas_contam_os_informes_aguardando_e_os_com_erro(conn, portal_informes):
    sincronizar(conn, [coletor_informes(portal_informes, max_downloads=1)], agora=T0)
    lacunas = json.loads(metrica(conn, "informes")["detalhes"])["lacunas"]
    assert lacunas == ["3 informes aguardando download (até 1 por sincronização)"]

    sincronizar(conn, [coletor_informes(portal_informes)], agora=T0 + timedelta(hours=1))
    lacunas = json.loads(metrica(conn, "informes")["detalhes"])["lacunas"]
    assert lacunas == ["Link estranho (01/10/2026): Host do informe não permitido"]


def test_texto_por_ocr_sem_as_ferramentas(monkeypatch):
    monkeypatch.setattr(modulo_informes.shutil, "which", lambda nome: None)
    assert ocr_disponivel() is False
    assert texto_por_ocr(pdf_minimo("qualquer")) is None


@pytest.mark.skipif(not ocr_disponivel(), reason="tesseract ou pdftoppm não instalados")
def test_texto_por_ocr_le_o_pdf_renderizado():
    assert "Prazo" in texto_por_ocr(pdf_minimo("Prazo para certificacao em 30/11/2021"))


def test_migracao_troca_o_erro_antigo_dos_pdfs(tmp_path, monkeypatch):
    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0007"])
    conn = criar_banco(tmp_path / "s.db")
    conn.executemany(
        "INSERT INTO informe (url, titulo, assuntos, listado, baixado, tentativas, erro, criado_em, atualizado_em) "
        "VALUES (?, 't', '[]', 1, 0, 5, 'Informe sem texto legível', 'x', 'x')",
        [("https://exemplo.teste/a.PDF",), ("https://exemplo.teste/b",)])
    conn.commit()
    conn.close()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: todas)
    conn = criar_banco(tmp_path / "s.db")
    erros = dict(conn.execute("SELECT url, erro FROM informe").fetchall())
    assert conn.execute("SELECT sum(lido_por_ocr) FROM informe").fetchone()[0] == 0
    assert erros == {"https://exemplo.teste/a.PDF": ERRO_PDF_SEM_OCR, "https://exemplo.teste/b": "Informe sem texto legível"}


# --- rede real (opcional) ----------------------------------------------------

@pytest.mark.rede
@pytest.mark.skipif(os.environ.get("SENTINELA_TESTE_REDE") != "1", reason="defina SENTINELA_TESTE_REDE=1")
def test_fontes_publicas_reais_respondem(conn, config, tmp_path):
    """Contrato com o portal real: cada coletor acha dados com orçamento mínimo de downloads."""
    parametros = {"catalogo_openapi": {"max_downloads": 2}, "informes": {"max_downloads": 2},
                  "guia_ux": {"max_paginas": 3}, "diretorio": {}}
    coletores = []
    for fonte_id, extra in parametros.items():
        fonte_real = config.fontes[fonte_id].model_copy(
            update={"parametros": {**config.fontes[fonte_id].parametros, **extra}})
        classe = COLETORES_REAIS[fonte_id]
        argumentos = {"diretorio": tmp_path} if classe in (ColetorCatalogo, ColetorDiretorio) else {}
        coletores.append(classe(fonte_id, fonte_real, **argumentos))
    resultados = {r.fonte_id: r for r in sincronizar(conn, coletores)}
    for fonte_id, r in resultados.items():
        assert r.status == "sucesso", f"{fonte_id}: {r.erro}"
        assert metrica(conn, fonte_id)["completude_denominador"] > 0, fonte_id
    assert conn.execute("SELECT count(*) FROM marca WHERE eh_dream_bank = 1").fetchone()[0] > 0


# --- #22: grupos e etapas informadas à tela -------------------------------------


def etapas_informadas(conn, coletor) -> list[tuple[str, int | None, int | None]]:
    eventos = []

    def anotar(fonte_id, dados):
        if dados.get("etapa"):
            eventos.append((dados["etapa"], dados.get("feito"), dados.get("total")))

    resultado = sincronizar(conn, [coletor], agora=T0, ao_progresso=anotar)[0]
    assert resultado.status == "sucesso", resultado.erro
    return eventos


def nomes_das_etapas(eventos) -> list[str]:
    return list(dict.fromkeys(etapa for etapa, *_ in eventos))


def test_catalogo_e_guia_dividem_o_grupo_do_portal(conn, portal_catalogo, tmp_path):
    coletor = coletor_catalogo(portal_catalogo, tmp_path)
    assert coletor.grupo == ColetorGuiaUx.grupo == "portal_confluence"
    assert not hasattr(ColetorInformes, "grupo") and not hasattr(ColetorDiretorio, "grupo")

    eventos = etapas_informadas(conn, coletor)
    assert nomes_das_etapas(eventos) == ["Listando páginas do portal", "Conferindo as APIs", "Gravando no banco"]
    apis = conn.execute("SELECT count(*) FROM api_endpoint").fetchone()[0]
    assert [(f, t) for e, f, t in eventos if e == "Conferindo as APIs"] == [(i, apis) for i in range(apis)]


def test_guia_informa_a_leitura_respeitando_o_limite(conn, portal_guia):
    eventos = etapas_informadas(conn, coletor_guia(portal_guia, max_paginas=2))
    assert nomes_das_etapas(eventos) == [
        "Localizando o guia vigente", "Listando páginas do guia", "Lendo páginas do guia", "Gravando no banco"]
    assert [(f, t) for e, f, t in eventos if e == "Lendo páginas do guia"] == [(0, 2), (1, 2)]


def test_informes_informam_cada_download(conn, portal_informes):
    eventos = etapas_informadas(conn, coletor_informes(portal_informes))
    assert nomes_das_etapas(eventos) == ["Lendo a tabela de informes", "Baixando informes", "Gravando no banco"]
    downloads = [(f, t) for e, f, t in eventos if e == "Baixando informes"]
    total = conn.execute("SELECT count(*) FROM informe WHERE baixado = 1 OR tentativas > 0").fetchone()[0]
    assert downloads == [(i, total) for i in range(total)]


def test_diretorio_informa_as_etapas(conn, diretorio_falso, tmp_path):
    eventos = etapas_informadas(conn, coletor_diretorio(diretorio_falso, tmp_path))
    assert nomes_das_etapas(eventos) == ["Baixando o diretório", "Gravando no banco"]
