"""A massa de exemplo das fontes internas (#20): `sentinela interno gerar`.

Escreve em `data/interno/<fonte>/` exports fictícios e coerentes entre si, com o arquivo `_exemplo` em cada pasta
(a fonte grava com `exemplo = 1`). Com o diretório e o catálogo do portal no banco, o catálogo interno sai das marcas
do Dream Bank e das APIs que elas declaram, com as rotas dos YAMLs do portal; sem eles, de um conjunto fixo
fictício. Algumas divergências entram de propósito, para o cruzamento ter o que mostrar: uma versão atrás, uma API
declarada fora de produção, uma API em produção sem declaração, uma operação faltando e um campo obrigatório solto
no OpenAPI exposto.

Nunca sobrescreve uma pasta sem `_exemplo` que já tenha arquivos: ali estão os exports reais.
"""

from __future__ import annotations

import csv
import random
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from sentinela.interno.base import MARCADOR_EXEMPLO, PASTA_INTERNO, api_da_rota, rota_de, versao_tupla
from sentinela.interno.cruzamento import FONTES_INTERNAS

METODOS = ("get", "post", "put", "patch", "delete")
# #55: a squad fictícia de cada rota, coerente com o domínio: (API sem a versão, início do caminho depois dela, squad e
# sufixo do componente). Vale a primeira regra que casar; sem regra, a Squad Plataforma.
REGRAS_SQUAD = (
    ("customers", "/personal", "Squad Cadastro PF", "customers-personal"),
    ("customers", "/business", "Squad Cadastro PJ", "customers-business"),
    ("accounts", "", "Squad Contas", "accounts"),
    ("opendata-accounts", "", "Squad Contas", "opendata-accounts"),
    ("credit-cards-accounts", "", "Squad Cartões", "credit-cards-accounts"),
    ("opendata-creditcards", "", "Squad Cartões", "opendata-creditcards"),
    ("loans", "", "Squad Empréstimos", "loans"),
    ("opendata-loans", "", "Squad Empréstimos", "opendata-loans"),
    ("financings", "", "Squad Financiamentos", "financings"),
    ("opendata-financings", "", "Squad Financiamentos", "opendata-financings"),
    ("invoice-financings", "", "Squad Antecipação de Recebíveis", "invoice-financings"),
    ("opendata-invoicefinancings", "", "Squad Antecipação de Recebíveis", "opendata-invoicefinancings"),
    ("unarranged-accounts-overdraft", "", "Squad Cheque Especial", "unarranged-accounts-overdraft"),
    ("opendata-unarranged", "", "Squad Cheque Especial", "opendata-unarranged"),
    ("credit-portability", "", "Squad Portabilidade de Crédito", "credit-portability"),
    ("payroll-credit-portability", "", "Squad Portabilidade de Crédito", "payroll-credit-portability"),
    ("bank-fixed-incomes", "", "Squad RF Bancária", "bank-fixed-incomes"),
    ("credit-fixed-incomes", "", "Squad RF Crédito Privado", "credit-fixed-incomes"),
    ("funds", "", "Squad Fundos", "funds"),
    ("treasure-titles", "", "Squad Tesouro Direto", "treasure-titles"),
    ("variable-incomes", "", "Squad Renda Variável", "variable-incomes"),
    ("opendata-investments", "/bank-fixed-incomes", "Squad RF Bancária", "opendata-bank-fixed-incomes"),
    ("opendata-investments", "/credit-fixed-incomes", "Squad RF Crédito Privado", "opendata-credit-fixed-incomes"),
    ("opendata-investments", "/funds", "Squad Fundos", "opendata-funds"),
    ("opendata-investments", "/treasure-titles", "Squad Tesouro Direto", "opendata-treasure-titles"),
    ("opendata-investments", "/variable-incomes", "Squad Renda Variável", "opendata-variable-incomes"),
    ("exchanges", "", "Squad Câmbio", "exchanges"),
    ("opendata-exchange", "", "Squad Câmbio", "opendata-exchange"),
    ("opendata-insurance", "", "Squad Seguros", "opendata-insurance"),
    ("opendata-pension", "", "Squad Previdência", "opendata-pension"),
    ("opendata-capitalization", "", "Squad Capitalização", "opendata-capitalization"),
    ("payments", "", "Squad Pix", "payments"),
    ("automatic-payments", "", "Squad Pix Automático", "automatic-payments"),
    ("enrollments", "", "Squad Sem Redirecionamento", "enrollments"),
    ("consents", "", "Squad Consentimentos", "consents"),
    ("resources", "", "Squad Consentimentos", "resources"),
)
SQUAD_PADRAO = ("Squad Plataforma", None)
APIS_DE_PLATAFORMA = ("admin", "discovery")      # as famílias que o cruzamento ignora (`familias_ignoradas`)
# a BU de cada squad; a hierarquia sai dela, de N1 (topo) a N5 (gestor da squad)
BU_DA_SQUAD = {
    "Squad Cadastro PF": "BU Banking", "Squad Cadastro PJ": "BU Banking", "Squad Contas": "BU Banking",
    "Squad Cartões": "BU Cartões",
    "Squad Empréstimos": "BU Crédito", "Squad Financiamentos": "BU Crédito",
    "Squad Antecipação de Recebíveis": "BU Crédito", "Squad Cheque Especial": "BU Crédito",
    "Squad Portabilidade de Crédito": "BU Crédito",
    "Squad RF Bancária": "BU Investimentos", "Squad RF Crédito Privado": "BU Investimentos",
    "Squad Fundos": "BU Investimentos", "Squad Tesouro Direto": "BU Investimentos",
    "Squad Renda Variável": "BU Investimentos",
    "Squad Câmbio": "BU Câmbio",
    "Squad Seguros": "BU Seguros", "Squad Previdência": "BU Seguros", "Squad Capitalização": "BU Seguros",
    "Squad Pix": "BU Pagamentos", "Squad Pix Automático": "BU Pagamentos", "Squad Sem Redirecionamento": "BU Pagamentos",
    "Squad Consentimentos": "BU Plataforma", "Squad Plataforma": "BU Plataforma",
}


def squad_da_rota(api_id: str, caminho: str) -> tuple[str, str]:
    """A squad e o componente fictícios da operação `caminho` (relativo) da API `api_id` (/open-banking/<api>/v<n>)."""
    nome = api_id.split("/")[2]
    for api, inicio, squad, sufixo in REGRAS_SQUAD:
        if api == nome and (not inicio or caminho == inicio or caminho.startswith(inicio + "/")):
            return squad, f"ofb-{sufixo}"
    return SQUAD_PADRAO[0], f"ofb-{_slug(nome)}"


def hierarquia_ficticia(squad: str) -> dict[str, str]:
    bu = BU_DA_SQUAD[squad]
    return {"bu": bu, "n1": "Presidência", "n2": "Diretoria de Tecnologia", "n3": f"Superintendência {bu[3:]}",
            "n4": f"Gerência {bu[3:]}", "n5": f"Gestão {squad.removeprefix('Squad ')}"}


FIXO_MARCAS = ("Dream Bank", "Dream Bank Digital")
FIXO_APIS = {
    "/open-banking/accounts/v2": ("2.4.2", ("GET /accounts", "GET /accounts/{accountId}",
                                            "GET /accounts/{accountId}/balances",
                                            "GET /accounts/{accountId}/transactions")),
    "/open-banking/credit-cards-accounts/v2": ("2.3.1", ("GET /accounts", "GET /accounts/{creditCardAccountId}",
                                                         "GET /accounts/{creditCardAccountId}/bills")),
    "/open-banking/consents/v3": ("3.2.0", ("POST /consents", "GET /consents/{consentId}",
                                            "DELETE /consents/{consentId}")),
    "/open-banking/payments/v4": ("4.0.0", ("POST /consents", "GET /consents/{consentId}", "POST /pix/payments",
                                            "GET /pix/payments/{paymentId}")),
}


class PastaReal(RuntimeError):
    """A pasta tem exports reais (sem `_exemplo`): a massa não a sobrescreve."""


@dataclass
class Api:
    caminho: str
    versao: str
    operacoes: list[tuple[str, str]]          # (MÉTODO, /caminho relativo)
    yaml_portal: Path | None = None


@dataclass
class Massa:
    marcas: dict[str, list[str]] = field(default_factory=dict)    # marca -> APIs declaradas
    apis: dict[str, Api] = field(default_factory=dict)
    do_banco: bool = False
    nao_declarada: str | None = None      # uma API do portal que nenhuma marca declara (em produção de propósito)


# --- o que já se sabe das fontes públicas --------------------------------------------------------------------------

def _operacoes(openapi: dict) -> list[tuple[str, str]]:
    resultado = []
    for caminho, operacoes in (openapi.get("paths") or {}).items():
        if isinstance(operacoes, dict):
            for metodo in operacoes:
                if str(metodo).lower() in METODOS:
                    resultado.append((str(metodo).upper(), "/" + str(caminho).strip("/")))
    return sorted(resultado, key=lambda o: (o[1], o[0]))


def _ler_yaml(caminho: Path) -> dict | None:
    try:
        dados = yaml.safe_load(caminho.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    return dados if isinstance(dados, dict) else None


def base_da_massa(conn: sqlite3.Connection | None, dados: Path) -> Massa:
    massa = Massa()
    if conn is not None:
        portal = {}
        for e in conn.execute("SELECT caminho, versao, yaml_arquivo FROM api_endpoint WHERE caminho IS NOT NULL "
                              "AND publicado = 1"):
            yaml_portal = dados / e["yaml_arquivo"] if e["yaml_arquivo"] else None
            openapi = _ler_yaml(yaml_portal) if yaml_portal else None
            if openapi is not None and (operacoes := _operacoes(openapi)):
                portal[e["caminho"]] = Api(e["caminho"], e["versao"], operacoes, yaml_portal)
        for linha in conn.execute("SELECT m.nome, me.url FROM marca m JOIN marca_endpoint me ON me.marca_id = m.id "
                                  "WHERE m.eh_dream_bank = 1 AND m.listada = 1 AND me.url <> '' ORDER BY m.nome"):
            api = api_da_rota(rota_de(linha["url"]))
            if api in portal:
                massa.marcas.setdefault(linha["nome"], [])
                if api not in massa.marcas[linha["nome"]]:
                    massa.marcas[linha["nome"]].append(api)
                massa.apis[api] = portal[api]
    if massa.marcas:
        massa.do_banco = True
        massa.nao_declarada = next((api for api in sorted(portal) if api not in massa.apis), None)
        if massa.nao_declarada:
            massa.apis[massa.nao_declarada] = portal[massa.nao_declarada]
        return massa
    for api, (versao, operacoes) in FIXO_APIS.items():
        massa.apis[api] = Api(api, versao, [tuple(o.split(" ", 1)) for o in operacoes])
    massa.marcas = {FIXO_MARCAS[0]: list(FIXO_APIS), FIXO_MARCAS[1]: list(FIXO_APIS)[:2]}
    return massa


# --- os exports ----------------------------------------------------------------------------------------------------

def _escrever(pasta: Path, nome: str, colunas: list[str], linhas: list[dict], separador: str = ",") -> Path:
    caminho = pasta / nome
    with caminho.open("w", encoding="utf-8", newline="") as f:
        escritor = csv.DictWriter(f, fieldnames=colunas, delimiter=separador)
        escritor.writeheader()
        escritor.writerows(linhas)
    return caminho


def _preparar(pasta: Path) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    for antigo in pasta.glob("*.csv"):
        antigo.unlink()
    (pasta / MARCADOR_EXEMPLO).write_text("Massa fictícia gerada por `sentinela interno gerar`.\n", encoding="utf-8")


def _anterior(versao: str) -> str:
    v = versao_tupla(versao) or (1, 0, 0)
    if v[2]:
        return f"{v[0]}.{v[1]}.{v[2] - 1}"
    if v[1]:
        return f"{v[0]}.{v[1] - 1}.0"
    return versao


def _slug(api: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", api.lower()).strip("-")


def gerar(conn: sqlite3.Connection | None, dados: Path, agora: datetime, semente: int = 20) -> dict[str, int]:
    """Escreve a massa e devolve quantas linhas cada arquivo recebeu."""
    pastas = {f: dados / PASTA_INTERNO / f for f in FONTES_INTERNAS}
    for pasta in pastas.values():
        if pasta.exists() and not (pasta / MARCADOR_EXEMPLO).exists() and any(pasta.iterdir()):
            raise PastaReal(f"{pasta} tem arquivos sem o marcador {MARCADOR_EXEMPLO}: são exports reais, a massa "
                            "de exemplo não os sobrescreve")
    for pasta in pastas.values():
        _preparar(pasta)
    sorteio = random.Random(semente)
    massa = base_da_massa(conn, dados)
    hoje = agora.date()
    carimbo = hoje.isoformat()
    contagem: dict[str, int] = {}

    # catálogo interno: o backoffice é unificado (#55), então o componente atende todas as marcas e sai sem marca. As
    # divergências de propósito: a primeira API uma versão atrás e com uma operação a menos, a última declarada fora
    # de produção (fora as de plataforma, que o cruzamento ignora) e, com a base pública, uma API do portal que nenhuma
    # marca declara em produção.
    declaradas = list(dict.fromkeys(api for apis in massa.marcas.values() for api in apis))
    fora_de_producao = next((api for api in reversed(declaradas[1:])
                             if api.split("/")[2] not in APIS_DE_PLATAFORMA), None)
    atrasada = declaradas[0]
    componentes: list[dict] = []
    expostos: dict[str, str] = {}
    pasta_catalogo = pastas["catalogo_interno"]
    for api_id in declaradas + ([massa.nao_declarada] if massa.nao_declarada else []):
        api = massa.apis[api_id]
        versao = _anterior(api.versao) if api_id == atrasada else api.versao
        ambiente = "homologacao" if api_id == fora_de_producao else "producao"
        operacoes = api.operacoes[:-1] if (api_id == atrasada and len(api.operacoes) > 1) else api.operacoes
        openapi = None
        if api.yaml_portal is not None and len(expostos) < 3:
            openapi = expostos[api_id] = f"openapi/{_slug(api_id)}.yaml"
        for metodo, caminho in operacoes:
            squad, componente = squad_da_rota(api_id, caminho)
            componentes.append({
                "componente": componente, "rota": api_id + caminho, "metodo": metodo, "versao": versao,
                "marca": "", "ambiente": ambiente, "owner": squad, "sistema": f"sis-{_slug(api_id.split('/')[2])}",
                "openapi": openapi or "",
                "atualizado_em": (hoje - timedelta(days=sorteio.randint(1, 60))).isoformat(),
                **hierarquia_ficticia(squad)})
    _escrever(pasta_catalogo, f"componentes_{carimbo}.csv", list(componentes[0]), componentes)
    contagem["catalogo_interno/componentes"] = len(componentes)
    (pasta_catalogo / "openapi").mkdir(exist_ok=True)
    for indice, (api_id, arquivo) in enumerate(expostos.items()):
        openapi = _ler_yaml(massa.apis[api_id].yaml_portal) or {}
        if indice == 0:
            _soltar_um_obrigatorio(openapi)
        (pasta_catalogo / arquivo).write_text(yaml.safe_dump(openapi, allow_unicode=True, sort_keys=False),
                                              encoding="utf-8")

    # Dynatrace: 7 dias por rota em produção, uma rota abaixo da meta no último dia
    em_producao = sorted({(c["rota"], c["metodo"], c["componente"]) for c in componentes
                          if c["ambiente"] == "producao"})
    ruim = em_producao[sorteio.randrange(len(em_producao))] if em_producao else None
    metricas = []
    for dias in range(6, -1, -1):
        dia = (hoje - timedelta(days=dias)).isoformat()
        for rota, metodo, componente in em_producao:
            requisicoes = sorteio.randint(800, 40000)
            taxa = 0.03 if (dias == 0 and (rota, metodo, componente) == ruim) else sorteio.uniform(0, 0.002)
            erros = int(requisicoes * taxa)
            metricas.append({"dia": dia, "rota": rota, "metodo": metodo, "servico": componente,
                             "requisicoes": requisicoes, "erros": erros,
                             "latencia_p95_ms": round(sorteio.uniform(120, 900), 1)})
    _escrever(pastas["dynatrace"], f"metricas_{carimbo}.csv",
              ["dia", "rota", "metodo", "servico", "requisicoes", "erros", "latencia_p95_ms"], metricas)
    contagem["dynatrace/metricas"] = len(metricas)
    problemas = []
    for n, (rota, _, componente) in enumerate(sorteio.sample(em_producao, min(3, len(em_producao))), start=1):
        inicio = agora - timedelta(days=n * 3, hours=sorteio.randint(0, 20))
        aberto = n == 1
        problemas.append({"problema": f"P-EX{n:04d}", "titulo": ["Aumento da taxa de erros", "Lentidão na resposta",
                                                                 "Indisponibilidade do serviço"][n % 3],
                          "severidade": ["ERROR", "PERFORMANCE", "AVAILABILITY"][n % 3],
                          "status": "OPEN" if aberto else "CLOSED",
                          "inicio": inicio.strftime("%Y-%m-%dT%H:%M:%S"),
                          "fim": "" if aberto else (inicio + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S"),
                          "rota": rota, "servico": componente})
    _escrever(pastas["dynatrace"], f"problemas_{carimbo}.csv",
              ["problema", "titulo", "severidade", "status", "inicio", "fim", "rota", "servico"], problemas)
    contagem["dynatrace/problemas"] = len(problemas)

    # ServiceNow: no formato de um export brasileiro (ponto e vírgula, dd/mm/aaaa)
    sistemas = sorted({c["sistema"] for c in componentes})
    incidentes = []
    for n in range(1, 7):
        aberto_em = agora - timedelta(days=n * 4, hours=sorteio.randint(0, 12))
        aberto = n <= 2
        sistema = sistemas[n % len(sistemas)]
        incidentes.append({
            "numero": f"INC90{n:05d}", "titulo": f"Falha intermitente em {sistema} (exemplo)",
            "descricao": "Incidente fictício da massa de exemplo.",
            "estado": "Em andamento" if aberto else "Resolvido", "prioridade": f"{(n % 4) + 1} - Média",
            "aberto_em": aberto_em.strftime("%d/%m/%Y %H:%M"),
            "resolvido_em": "" if aberto else (aberto_em + timedelta(hours=6)).strftime("%d/%m/%Y %H:%M"),
            "grupo": "Sustentação Open Finance", "item_configuracao": sistema, "categoria": "Open Finance"})
    _escrever(pastas["servicenow"], f"incidentes_{carimbo}.csv", list(incidentes[0]), incidentes, ";")
    contagem["servicenow/incidentes"] = len(incidentes)
    mudancas = []
    vistos = set()
    for c in componentes:
        if (c["sistema"], c["versao"]) in vistos or c["ambiente"] != "producao":
            continue
        vistos.add((c["sistema"], c["versao"]))
        implantado = agora - timedelta(days=sorteio.randint(5, 120))
        mudancas.append({"numero": f"CHG80{len(vistos):05d}", "titulo": f"Implantação da {c['versao']} em "
                         f"{c['sistema']}", "estado": "Encerrada", "item_configuracao": c["sistema"],
                         "versao": c["versao"], "implantado_em": implantado.strftime("%d/%m/%Y %H:%M"),
                         "planejado_em": implantado.strftime("%d/%m/%Y")})
    _escrever(pastas["servicenow"], f"mudancas_{carimbo}.csv", list(mudancas[0]), mudancas, ";")
    contagem["servicenow/mudancas"] = len(mudancas)

    # Archer: um vencido, um sem item, os demais no prazo
    riscos = [
        {"id": "RSK-EX01", "titulo": "Indisponibilidade das APIs de dados cadastrais e transacionais",
         "descricao": "Risco fictício: a disponibilidade abaixo do exigido gera desconformidade no item 2.1.",
         "owner": "Gerência de Sustentação", "prazo": (hoje - timedelta(days=15)).isoformat(), "status": "Aberto",
         "itens": "2.1"},
        {"id": "RSK-EX02", "titulo": "Versão de API atrás do cronograma regulatório",
         "descricao": "Risco fictício: a versão em produção atrás do marco gera desconformidade no item 2.2 I.",
         "owner": "Gerência de Arquitetura", "prazo": (hoje + timedelta(days=45)).isoformat(), "status": "Aberto",
         "itens": "2.2 I"},
        {"id": "RSK-EX03", "titulo": "Qualidade dos dados reportados ao motor de qualidade",
         "descricao": "Risco fictício: os erros de dados geram desconformidade no item 2.5.",
         "owner": "Gerência de Dados", "prazo": (hoje + timedelta(days=90)).isoformat(), "status": "Mitigado",
         "itens": "2.5"},
        {"id": "RSK-EX04", "titulo": "Dependência de fornecedor na autenticação",
         "descricao": "Risco fictício sem item do manual ligado.", "owner": "Gerência de Segurança",
         "prazo": "", "status": "Aberto", "itens": ""},
    ]
    _escrever(pastas["archer"], f"riscos_{carimbo}.csv", list(riscos[0]), riscos)
    contagem["archer/riscos"] = len(riscos)
    return contagem


def _soltar_um_obrigatorio(openapi: dict) -> None:
    """Tira um campo obrigatório do primeiro schema que tenha mais de um: o contrato divergente da massa."""
    for schema in ((openapi.get("components") or {}).get("schemas") or {}).values():
        if isinstance(schema, dict) and len(schema.get("required") or []) > 1:
            schema["required"] = schema["required"][1:]
            return
