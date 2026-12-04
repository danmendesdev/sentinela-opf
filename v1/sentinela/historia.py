"""A história fictícia dos prints do README (#68), e os prints.

Tudo aqui é inventado e relativo ao dia em que roda: o banco, as marcas, as squads, os componentes, os números e os
chamados. Nada vem de `data/` nem da config local. A história, em quatro fios:

1. **Contas em recuperação.** A versão 2.4.0 da API de Contas subiu há 40 dias e deixou a consulta de saldo lenta e
   com erros. Outubro fechou com o item 2.1 II (Disponibilidade) não conforme, o BACEN pediu um plano de adequação e
   o Dynatrace ainda tem um problema aberto na rota de saldos. A correção (2.4.1) subiu há 12 dias: novembro melhora,
   mas um dia ainda ficou abaixo da meta.
2. **Cartões atrás do marco.** A versão 2.3.0 de Cartões de Crédito era obrigatória há 6 dias e o Dream Bank segue na
   2.2.1; a mudança está agendada para daqui a 3 dias, e a certificação da 2.3.0 falhou.
3. **Empréstimos contra o relógio.** A 2.5.0 de Empréstimos vence em 14 dias e a mudança está agendada para daqui a 9.
   O MQD acusa o campo `contractedAmount` nulo desde o começo do mês, e o IQF de loans fechou outubro abaixo de 95%.
4. **O resto em ordem.** Consentimentos, Pix e a plataforma saudáveis, um incidente do Pix resolvido em duas horas, e a
   marca Dream Bank Empresas sem a família de financiamentos, que a marca de pessoa física oferece (um gap de cobertura).

`montar_historia` grava a história num diretório de dados vazio (o banco e os exports internos), com as fontes internas
lidas pelos coletores reais; `gerar_prints` sobe o Sentinela sobre ela e fotografa as telas com o Firefox headless.
"""

from __future__ import annotations

import csv
import json
import os
import socket
import sqlite3
import tempfile
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from sentinela.banco import criar_banco, para_iso
from sentinela.config import Config, carregar_config
from sentinela.nucleo.motor import Deteccao, registrar_deteccoes
from sentinela.nucleo.riscos import SinalRisco, avaliar_riscos, registrar_sinais

BRASILIA = ZoneInfo("America/Sao_Paulo")
DB, DBE = "Dream Bank", "Dream Bank Empresas"
AMBAS = (DB, DBE)
HOSTS = {DB: "https://api.dreambank.exemplo.invalid", DBE: "https://api.empresas.dreambank.exemplo.invalid"}
CONGLOMERADO = "DREAM BANK"
FONTES_INTERNAS = ("catalogo_interno", "dynatrace", "servicenow", "archer", "cruzamento")
BALANCES = "/open-banking/accounts/v2/accounts/{accountId}/balances"
LOANS = "/open-banking/loans/v2/contracts/{contractId}"
LARGURA, ALTURA = 1440, 1000


@dataclass(frozen=True)
class ApiHistoria:
    familia: str
    api: str                       # /open-banking/<api>/v<n>
    versao_portal: str             # a versão de referência no portal
    versao_producao: str           # a do Dream Bank em produção
    componente: str
    squad: str
    rotas: tuple[tuple[str, str], ...]     # (método, caminho depois da API)
    marcas: tuple[str, ...]
    campos: tuple[str, ...]        # as propriedades do schema de resposta no YAML do portal


APIS = (
    ApiHistoria("accounts", "/open-banking/accounts/v2", "2.4.2", "2.4.1", "svc-contas-saldos", "Squad Contas e Saldos",
                (("GET", "/accounts"), ("GET", "/accounts/{accountId}"), ("GET", "/accounts/{accountId}/balances"),
                 ("GET", "/accounts/{accountId}/transactions")), AMBAS,
                ("brandName", "companyCnpj", "type", "subtype", "compeCode", "branchCode", "number", "checkDigit",
                 "accountId", "availableAmount", "blockedAmount", "automaticallyInvestedAmount", "currency",
                 "updateDateTime", "transactionId", "creditDebitType", "transactionName", "transactionAmount")),
    ApiHistoria("credit-cards-accounts", "/open-banking/credit-cards-accounts/v2", "2.3.0", "2.2.1",
                "svc-cartoes-faturas", "Squad Cartões",
                (("GET", "/accounts"), ("GET", "/accounts/{creditCardAccountId}/bills"),
                 ("GET", "/accounts/{creditCardAccountId}/transactions")), (DB,),
                ("creditCardAccountId", "brandName", "companyCnpj", "name", "productType", "creditCardNetwork",
                 "billId", "dueDate", "billTotalAmount", "billMinimumAmount", "isInstalment", "transactionId",
                 "transactionName", "amount", "currency")),
    ApiHistoria("loans", "/open-banking/loans/v2", "2.5.0", "2.4.1", "svc-credito-contratos", "Squad Crédito",
                (("GET", "/contracts"), ("GET", "/contracts/{contractId}"), ("GET", "/contracts/{contractId}/payments")),
                AMBAS,
                ("contractId", "brandName", "companyCnpj", "productType", "productSubType", "ipocCode",
                 "contractNumber", "contractDate", "contractedAmount", "currency", "dueDate", "instalmentPeriodicity",
                 "firstInstalmentDueDate", "CET", "amortizationScheduled", "paidInstalments", "contractOutstandingBalance")),
    ApiHistoria("financings", "/open-banking/financings/v2", "2.3.0", "2.3.0", "svc-credito-financiamentos",
                "Squad Crédito", (("GET", "/contracts"), ("GET", "/contracts/{contractId}")), (DB,),
                ("contractId", "brandName", "productType", "contractDate", "contractAmount", "currency", "CET")),
    ApiHistoria("customers-personal", "/open-banking/customers/v2", "2.2.0", "2.2.0", "svc-cadastro-clientes",
                "Squad Cadastro", (("GET", "/personal/identifications"), ("GET", "/personal/qualifications")), (DB,),
                ("updateDateTime", "personalId", "brandName", "civilName", "socialName", "birthDate", "cpfNumber",
                 "companyCnpj", "occupationCode", "informedIncome")),
    ApiHistoria("customers-business", "/open-banking/customers/v2", "2.2.0", "2.2.0", "svc-cadastro-clientes",
                "Squad Cadastro", (("GET", "/business/identifications"),), (DBE,),
                ("businessId", "companyName", "tradeName", "incorporationDate", "cnpjNumber")),
    ApiHistoria("consents", "/open-banking/consents/v3", "3.2.0", "3.2.0", "svc-consentimentos", "Squad Consentimentos",
                (("POST", "/consents"), ("GET", "/consents/{consentId}"), ("DELETE", "/consents/{consentId}")), AMBAS,
                ("consentId", "creationDateTime", "status", "statusUpdateDateTime", "permissions", "expirationDateTime",
                 "rejection")),
    ApiHistoria("resources", "/open-banking/resources/v3", "3.0.0", "3.0.0", "svc-consentimentos",
                "Squad Consentimentos", (("GET", "/resources"),), AMBAS, ("resourceId", "type", "status")),
    ApiHistoria("payments-pix", "/open-banking/payments/v4", "4.0.0", "4.0.0", "svc-pix-iniciacao", "Squad Pix",
                (("POST", "/consents"), ("POST", "/pix/payments"), ("GET", "/pix/payments/{paymentId}")), AMBAS,
                ("paymentId", "endToEndId", "consentId", "creationDateTime", "status", "localInstrument", "amount",
                 "currency", "remittanceInformation", "cnpjInitiator", "proxy")),
    ApiHistoria("admin", "/open-banking/admin/v2", "2.1.0", "2.1.0", "svc-plataforma-metricas", "Squad Plataforma",
                (("GET", "/metrics"),), AMBAS, ("requestTime", "availability", "invocations", "averageResponse")),
)
BU_DA_SQUAD = {"Squad Contas e Saldos": "BU Varejo", "Squad Cartões": "BU Varejo", "Squad Crédito": "BU Crédito",
               "Squad Cadastro": "BU Canais", "Squad Consentimentos": "BU Canais", "Squad Pix": "BU Pagamentos",
               "Squad Plataforma": "BU Tecnologia"}
# outras instituições do diretório, só para o universo das famílias do ecossistema
OUTRAS_INSTITUICOES = {
    "Banco Aurora": ("accounts", "credit-cards-accounts", "loans", "financings", "consents", "resources",
                     "payments-pix", "exchanges", "funds", "admin"),
    "Cooperativa Horizonte": ("accounts", "loans", "consents", "resources", "customers-personal", "admin"),
}
ITENS = (  # código, nome e escopo, como no Manual de Monitoramento
    ("2.1 I", "Tempo de Resposta das APIs", "Resiliência"), ("2.1 II", "Disponibilidade", "Resiliência"),
    ("2.1 III", "Volume de requisições 529", "Resiliência"),
    ("2.2 I", "Versões Iniciais de APIs", "Governança"),
    ("2.2 II", "Implementação de APIs e Artefatos Associados", "Governança"),
    ("2.2 III", "Modalidades de Participação", "Governança"),
    ("2.2 IV", "Retirada das Versões Antigas das APIs", "Governança"),
    ("2.3", "Atendimento de Tickets", "Governança"), ("2.4", "Reporte de Informações", "Resiliência"),
    ("2.5", "Qualidade dos Dados (IQD)", "Qualidade de Dados"), ("2.6.1", "Jornada do Cliente", "Jornada"),
    ("2.6.2 I", "Taxa de Conversão Compartilhamento de Dados", "Taxa de Conversão"),
    ("2.6.2 II", "Taxa de Conversão Iniciação de Pagamentos", "Taxa de Conversão"),
    ("2.6.2 III", "Taxa de Vínculo", "Taxa de Conversão"),
)
DASHBOARDS = (  # nome, pasta e (segundos da última exportação, visuais)
    ("[BSC] Resiliência de APIs", "BSC", 412, 18), ("[BSC] Produtos", "BSC", 284, 12),
    ("Painel Consolidador Métricas Regulatórias", "Monitoramento", 196, 9),
    ("Monitoramento Preventivo", "Monitoramento", 88, 4), ("Motor de Qualidade de Dados", "Qualidade", 241, 11),
    ("Monitoramento Operacional PCM", "PCM", 133, 6), ("Área de gestão de desconformidades 2.0", "Monitoramento", 175, 8),
    ("Indicadores de Monitoramento Regulatório e Governança Operacional - Participantes", "Monitoramento", 152, 7),
    ("Painel Geral de Certificações", "Certificação", 339, 14),
    ("Controle de Tickets do Service Desk (SysAid)", "Service Desk", 97, 5),
)


class Relogio:
    """As datas da história, relativas ao dia em que ela é montada (no fuso de Brasília)."""

    def __init__(self, agora: datetime) -> None:
        self.agora = agora.astimezone(UTC).replace(microsecond=0)
        self.hoje = self.agora.astimezone(BRASILIA).date()

    def dia(self, n: int) -> date:
        return self.hoje + timedelta(days=n)

    def iso(self, n: int, hora: int = 10, minuto: int = 0) -> str:
        """O dia `n` (0 é hoje) na hora de Brasília, em ISO UTC; nunca depois de uma hora atrás (de madrugada, a sync
        "de hoje às 6 h" ainda não aconteceu)."""
        momento = datetime.combine(self.dia(n), datetime.min.time(), BRASILIA).replace(hour=hora, minute=minuto)
        return para_iso(min(momento.astimezone(UTC), self.agora - timedelta(hours=1)))

    def momento(self, n: int, hora: int = 10) -> datetime:
        return datetime.fromisoformat(self.iso(n, hora).replace("Z", "+00:00"))

    def mes(self, n: int = 0) -> str:
        """O mês corrente menos `n`, em aaaa-mm."""
        ano, mes = self.hoje.year, self.hoje.month - n
        while mes < 1:
            ano, mes = ano - 1, mes + 12
        return f"{ano:04d}-{mes:02d}"

    def br(self, n: int, hora: int = 10) -> str:
        return datetime.combine(self.dia(n), datetime.min.time()).replace(hour=hora).strftime("%d/%m/%Y %H:%M")


def _rota(api: ApiHistoria, caminho: str) -> str:
    return api.api + caminho


def _api(familia: str) -> ApiHistoria:
    return next(a for a in APIS if a.familia == familia)


def _executar(conn: sqlite3.Connection, sql: str, linhas: Iterable[tuple]) -> None:
    conn.executemany(sql, list(linhas))


# --- as fontes públicas ------------------------------------------------------------------------------------------

def _publicas(conn: sqlite3.Connection, dados: Path, r: Relogio) -> None:
    momento = r.iso(0, 6)
    participantes = {"p-db": ("Dream Bank S.A.", 1), "p-aurora": ("Banco Aurora S.A.", 0),
                     "p-horizonte": ("Cooperativa Horizonte", 0)}
    _executar(conn, "INSERT INTO participante (id, nome, eh_dream_bank, listado, hash, criado_em, atualizado_em) "
                    "VALUES (?, ?, ?, 1, 'h', ?, ?)",
              [(pid, nome, db, momento, momento) for pid, (nome, db) in participantes.items()])
    marcas = {DB: ("m-db", "p-db", 1), DBE: ("m-dbe", "p-db", 1), "Banco Aurora": ("m-aurora", "p-aurora", 0),
              "Cooperativa Horizonte": ("m-horizonte", "p-horizonte", 0)}
    _executar(conn, "INSERT INTO marca (id, participante_id, nome, status, eh_dream_bank, listada, atualizado_em) "
                    "VALUES (?, ?, ?, 'Active', ?, 1, ?)",
              [(mid, pid, nome, db, momento) for nome, (mid, pid, db) in marcas.items()])
    endpoints = []
    for api in APIS:
        for marca in api.marcas:
            for _, caminho in api.rotas:
                endpoints.append((marcas[marca][0], f"r-{api.familia}", api.familia, api.versao_producao, "Active",
                                  f"{HOSTS[marca]}{_rota(api, caminho)}"))
    for nome, familias in OUTRAS_INSTITUICOES.items():
        for familia in familias:
            endpoints.append((marcas[nome][0], f"r-{familia}", familia, "2.0.0", "Active",
                              f"https://api.{nome.split()[-1].lower()}.exemplo.invalid/open-banking/{familia}/v2/x"))
    _executar(conn, "INSERT INTO marca_endpoint (marca_id, api_resource_id, familia_api, versao, status, url) "
                    "VALUES (?, ?, ?, ?, ?, ?)", dict.fromkeys(endpoints))   # GET e DELETE na mesma URL

    # o catálogo do portal: uma família por API, com o YAML de referência (caminhos e schema de resposta)
    pasta = dados / "catalogo"
    pasta.mkdir(parents=True, exist_ok=True)
    por_api: dict[str, list[ApiHistoria]] = {}
    for api in APIS:
        por_api.setdefault(api.api, []).append(api)
    for n, (caminho, apis) in enumerate(sorted(por_api.items()), start=1):
        nome = caminho.split("/")[2]
        openapi = {"openapi": "3.0.0", "info": {"title": f"API {nome}", "version": apis[0].versao_portal},
                   "paths": {c: {m.lower(): {"responses": {"200": {"description": "OK"}}}}
                             for a in apis for m, c in a.rotas},
                   "components": {"schemas": {"Resposta": {
                       "type": "object", "required": ["data"],
                       "properties": {"data": {"type": "object",
                                               "required": [c for a in apis for c in a.campos][:4],
                                               "properties": {c: {"type": "string"}
                                                              for a in apis for c in a.campos}}}}}}}
        arquivo = f"catalogo/{nome}.yaml"
        (dados / arquivo).write_text(yaml.safe_dump(openapi, sort_keys=False), encoding="utf-8")
        conn.execute("INSERT INTO api_familia (id, pagina_id, nome, atualizado_em) VALUES (?, ?, ?, ?)",
                     (n, f"pf{n}", f"API {nome}", momento))
        conn.execute(
            "INSERT INTO api_endpoint (familia_id, pagina_api_id, nome, caminho, versao, pagina_tecnica_id, "
            "yaml_baixado, yaml_versao, yaml_arquivo, yaml_sha256, publicado, criado_em, atualizado_em) "
            "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, 1, ?, ?)",
            (n, f"pa{n}", f"API {nome} - v{apis[0].versao_portal}", caminho, apis[0].versao_portal, f"pt{n}",
             apis[0].versao_portal, arquivo, f"sha-{nome}", momento, momento))

    # os informes e os marcos regulatórios
    informes = {418: -75, 431: -40, 437: -10}
    ids = {}
    for numero, dias in informes.items():
        ids[numero] = conn.execute(
            "INSERT INTO informe (url, numero, titulo, assuntos, data_envio, baixado, criado_em, atualizado_em) "
            "VALUES (?, ?, ?, '[]', ?, 1, ?, ?)",
            (f"https://openfinancebrasil.exemplo.invalid/informes/{numero}", numero,
             f"Informe nº {numero} (fictício)", r.dia(dias).isoformat(), momento, momento)).lastrowid
    marcos = (
        (418, "A versão 2.4.0 da API de Contas passa a ser obrigatória para todas as marcas", -20, "2.4.0", "accounts"),
        (418, "A versão 2.3.0 da API de Cartões de Crédito passa a ser obrigatória", -6, "2.3.0",
         "credit-cards-accounts"),
        (431, "A versão 2.5.0 da API de Empréstimos passa a ser obrigatória", 14, "2.5.0", "loans"),
        (431, "A versão 3.3.0 da API de Consentimentos passa a ser obrigatória", 75, "3.3.0", "consents"),
        (437, "Atualização dos dados das marcas no diretório de participantes", 5, None, None),
        (437, "Entrega da jornada sem redirecionamento para todas as marcas", 120, None, None),
    )
    _executar(conn, "INSERT INTO marco_regulatorio (informe_id, descricao, versao_exigida, prazo, familia_api, "
                    "status, trecho_original, criado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
              [(ids[numero], descricao, versao, r.dia(prazo).isoformat(), familia,
                "extraido" if versao else "revisar", descricao, momento)
               for numero, descricao, prazo, versao, familia in marcos])


# --- as fontes internas, como exports em CSV ---------------------------------------------------------------------

def _csv(pasta: Path, nome: str, linhas: list[dict], separador: str = ",") -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    with (pasta / nome).open("w", encoding="utf-8", newline="") as f:
        escritor = csv.DictWriter(f, fieldnames=list(linhas[0]), delimiter=separador)
        escritor.writeheader()
        escritor.writerows(linhas)


def _disponibilidade_balances(dias: int) -> float:
    """A rota de saldos: ruim desde a 2.4.0 (dia -40) até a 2.4.1 (dia -12), com um tropeço no dia -2."""
    if -40 <= dias < -12:
        return 0.988 + (dias % 5) * 0.0011
    return 0.9931 if dias == -2 else 0.9986


def _internas(dados: Path, r: Relogio) -> None:
    raiz = dados / "interno"
    carimbo = r.hoje.isoformat()
    componentes = []
    for api in APIS:
        bu = BU_DA_SQUAD[api.squad]
        for metodo, caminho in api.rotas:
            componentes.append({
                "componente": api.componente, "rota": _rota(api, caminho), "metodo": metodo,
                "versao": api.versao_producao, "marca": "", "ambiente": "producao", "owner": api.squad,
                "sistema": f"sis-{api.componente.removeprefix('svc-')}",
                "openapi": f"openapi/{api.familia}.yaml" if api.familia in ("loans", "accounts") else "",
                "atualizado_em": r.dia(-12 if api.familia == "accounts" else -30).isoformat(),
                "bu": bu, "n1": "Presidência", "n2": "Diretoria de Tecnologia", "n3": f"Superintendência {bu[3:]}",
                "n4": f"Gerência {bu[3:]}", "n5": f"Gestão {api.squad.removeprefix('Squad ')}"})
    _csv(raiz / "catalogo_interno", f"componentes_{carimbo}.csv", componentes)
    # o OpenAPI que o Dream Bank expõe: o de empréstimos não exige o contractedAmount (o contrato divergente)
    pasta_openapi = raiz / "catalogo_interno" / "openapi"
    pasta_openapi.mkdir(parents=True, exist_ok=True)
    for familia in ("loans", "accounts"):
        openapi = yaml.safe_load((dados / "catalogo" / f"{_api(familia).api.split('/')[2]}.yaml").read_text())
        dados_resp = openapi["components"]["schemas"]["Resposta"]["properties"]["data"]
        if familia == "loans":
            dados_resp["required"] = [c for c in dados_resp["required"] if c != "productType"]
        (pasta_openapi / f"{familia}.yaml").write_text(yaml.safe_dump(openapi, sort_keys=False), encoding="utf-8")

    metricas = []
    volumes = {"accounts": 42000, "credit-cards-accounts": 18000, "loans": 9000, "financings": 3000,
               "customers-personal": 12000, "customers-business": 2500, "consents": 26000, "resources": 21000,
               "payments-pix": 15000, "admin": 1500}
    for dias in range(-34, 1):
        for i, api in enumerate(APIS):
            for j, (metodo, caminho) in enumerate(api.rotas):
                rota = _rota(api, caminho)
                requisicoes = int(volumes[api.familia] * (0.85 + ((dias * 7 + i * 3 + j) % 10) / 33))
                disponibilidade = 0.9993 + ((dias + i + j) % 4) * 0.0001
                p95 = 220 + ((i * 37 + j * 53 + dias) % 9) * 40
                if rota == BALANCES:
                    disponibilidade = _disponibilidade_balances(dias)
                    p95 = 1450 + (dias % 4) * 80 if -40 <= dias < -12 else (980 if dias == -2 else 610)
                elif api.familia == "payments-pix" and dias == -18:
                    disponibilidade = 0.9905
                metricas.append({"dia": r.dia(dias).isoformat(), "rota": rota, "metodo": metodo,
                                 "servico": api.componente, "requisicoes": requisicoes,
                                 "erros": int(round(requisicoes * (1 - disponibilidade))), "latencia_p95_ms": p95})
    _csv(raiz / "dynatrace", f"metricas_{carimbo}.csv", metricas)
    _csv(raiz / "dynatrace", f"problemas_{carimbo}.csv", [
        {"problema": "P-24117", "titulo": "Lentidão na resposta", "severidade": "PERFORMANCE", "status": "OPEN",
         "inicio": r.iso(-3, 9)[:19], "fim": "", "rota": BALANCES, "servico": "svc-contas-saldos"},
        {"problema": "P-23871", "titulo": "Aumento da taxa de erros", "severidade": "ERROR", "status": "CLOSED",
         "inicio": r.iso(-31, 14)[:19], "fim": r.iso(-29, 18)[:19], "rota": BALANCES, "servico": "svc-contas-saldos"},
        {"problema": "P-23940", "titulo": "Indisponibilidade do serviço", "severidade": "AVAILABILITY",
         "status": "CLOSED", "inicio": r.iso(-18, 15)[:19], "fim": r.iso(-18, 17)[:19],
         "rota": "/open-banking/payments/v4/pix/payments", "servico": "svc-pix-iniciacao"}])

    incidentes = [
        ("INC0048211", "Lentidão na consulta de saldo do Open Finance", -3, None, "sis-contas-saldos", "2 - Alta"),
        ("INC0047390", "Timeout na API de saldos após a implantação da 2.4.0", -38, -33, "sis-contas-saldos",
         "1 - Crítica"),
        ("INC0047702", "Erro 500 na iniciação de pagamento Pix", -18, -18, "sis-pix-iniciacao", "1 - Crítica"),
        ("INC0047955", "Falha intermitente na consulta de faturas", -10, -9, "sis-cartoes-faturas", "3 - Média"),
        ("INC0048260", "Fila de revogação de consentimentos acumulada", -1, None, "sis-consentimentos", "3 - Média"),
    ]
    _csv(raiz / "servicenow", f"incidentes_{carimbo}.csv", [
        {"numero": numero, "titulo": titulo, "descricao": "Incidente fictício da história dos prints.",
         "estado": "Em andamento" if fim is None else "Resolvido", "prioridade": prioridade,
         "aberto_em": r.br(inicio, 9), "resolvido_em": "" if fim is None else r.br(fim, 11 if fim == inicio else 16),
         "grupo": "Sustentação Open Finance", "item_configuracao": ci, "categoria": "Open Finance"}
        for numero, titulo, inicio, fim, ci, prioridade in incidentes], ";")
    mudancas = [
        ("CHG0031520", "Implantação da 2.4.0 da API de Contas", "Encerrada", "sis-contas-saldos", "2.4.0", -40, None),
        ("CHG0032114", "Implantação da 2.4.1 da API de Contas (correção da lentidão)", "Encerrada",
         "sis-contas-saldos", "2.4.1", -12, None),
        ("CHG0032301", "Implantação da 2.3.0 da API de Cartões de Crédito", "Agendada", "sis-cartoes-faturas",
         "2.3.0", None, 3),
        ("CHG0032355", "Implantação da 2.5.0 da API de Empréstimos", "Agendada", "sis-credito-contratos", "2.5.0",
         None, 9),
        ("CHG0029870", "Implantação da 3.2.0 da API de Consentimentos", "Encerrada", "sis-consentimentos", "3.2.0",
         -95, None),
    ]
    _csv(raiz / "servicenow", f"mudancas_{carimbo}.csv", [
        {"numero": numero, "titulo": titulo, "estado": estado, "item_configuracao": ci, "versao": versao,
         "implantado_em": "" if feito is None else r.br(feito, 22),
         "planejado_em": (r.dia(feito) if feito is not None else r.dia(plano)).strftime("%d/%m/%Y")}
        for numero, titulo, estado, ci, versao, feito, plano in mudancas], ";")
    _csv(raiz / "archer", f"riscos_{carimbo}.csv", [
        {"id": "RSK-1101", "titulo": "Indisponibilidade das APIs transacionais do Open Finance",
         "descricao": "A disponibilidade abaixo do exigido gera desconformidade no item 2.1.",
         "owner": "Gerência de Sustentação", "prazo": r.dia(-5).isoformat(), "status": "Aberto", "itens": "2.1"},
        {"id": "RSK-1102", "titulo": "Versão de API atrás do cronograma regulatório",
         "descricao": "A versão em produção atrás do marco gera desconformidade no item 2.2 I.",
         "owner": "Gerência de Arquitetura", "prazo": r.dia(30).isoformat(), "status": "Aberto", "itens": "2.2 I"},
        {"id": "RSK-1103", "titulo": "Qualidade dos dados reportados ao Motor de Qualidade",
         "descricao": "Campos obrigatórios nulos derrubam o IQF e o item 2.5.", "owner": "Gerência de Dados",
         "prazo": r.dia(60).isoformat(), "status": "Aberto", "itens": "2.5"},
        {"id": "RSK-1104", "titulo": "Dependência de fornecedor no envio de métricas à PCM",
         "descricao": "O atraso do fornecedor no envio derruba o reporte D+1.", "owner": "Gerência de Plataforma",
         "prazo": r.dia(20).isoformat(), "status": "Mitigado", "itens": "2.4"}])


def _sincronizar_internas(conn: sqlite3.Connection, config: Config, r: Relogio) -> None:
    """Os coletores reais das fontes internas e o cruzamento, sem rede: leem os CSVs e reconstroem o mapa."""
    from sentinela.coleta_metricas.orquestrador import sincronizar
    from sentinela.coletores import COLETORES_REAIS, ligar_mapa, ligar_pastas_internas

    coletores = [COLETORES_REAIS[f](f, config.fontes[f]) for f in FONTES_INTERNAS]
    ligar_pastas_internas(coletores)
    ligar_mapa(coletores, config)
    sincronizar(conn, coletores, agora=r.momento(0, 6), origem=None)


# --- o que vem do QuickSight -------------------------------------------------------------------------------------

def _quicksight(conn: sqlite3.Connection, r: Relogio) -> None:
    momento = r.iso(0, 6)
    for n, (nome, pasta, segundos, visuais) in enumerate(DASHBOARDS, start=1):
        conn.execute(
            "INSERT INTO dashboard (id, nome, url, pasta, visivel, visto_em, exportado_em, tentado_em, ingestao_ativa, "
            "duracao_s) VALUES (?, ?, ?, ?, 1, ?, ?, ?, 1, ?)",
            (f"d{n:02d}", nome, f"https://quicksight.exemplo.invalid/dashboards/d{n:02d}", pasta, momento,
             r.iso(0, 6, 5 + n), r.iso(0, 6, 5 + n), segundos))
        for v in range(1, visuais + 1):
            conn.execute(
                "INSERT INTO dashboard_visual (dashboard_id, id, aba, aba_ordem, ordem, tipo, nome, situacao, arquivo, "
                "linhas, bytes, exportado_em, presente, tentado_em, duracao_s) "
                "VALUES (?, ?, ?, 1, ?, 'tabela', ?, 'exportado', ?, ?, ?, ?, 1, ?, ?)",
                (f"d{n:02d}", f"v{v:02d}", "Visão geral", v, f"Visual {v}", f"d{n:02d}/v{v:02d}.csv",
                 120 + v * 37, 9000 + v * 1500, r.iso(0, 6, 5 + n), r.iso(0, 6, 5 + n),
                 round(segundos / visuais, 1)))

    _executar(conn, "INSERT INTO item_manual (codigo, nome, escopo, cadeira, situacao_atual, atualizado_em) "
                    "VALUES (?, ?, ?, 'Cadeira 1.1', ?, ?)",
              [(codigo, nome, escopo, "NC" if codigo in ("2.1 II", "2.2 I") else "C", momento)
               for codigo, nome, escopo in ITENS])
    # o veredito oficial dos últimos seis meses: a disponibilidade de outubro, o IQD de três meses atrás, os tickets
    # de cinco meses atrás e o reporte à PCM de dois meses atrás
    nao_conformes = {("2.1 II", 1), ("2.5", 3), ("2.3", 5), ("2.4", 2)}
    vereditos = []
    for n in range(6, 0, -1):
        for codigo, _, escopo in ITENS:
            if codigo.startswith("2.6.2") and n > 4:
                continue
            situacao = "NC" if (codigo, n) in nao_conformes else "C"
            vereditos.append((codigo, r.mes(n), CONGLOMERADO, situacao, momento))
    _executar(conn, "INSERT INTO veredito_mensal (item, mes, conglomerado, situacao, avaliados, conformes, "
                    "nao_conformes, lido_em) VALUES (?, ?, ?, ?, 1, 1, 0, ?)", vereditos)
    previas = {"2.1 I": ("C", "O tempo de resposta de todas as APIs dentro do SLA na safra corrente."),
               "2.1 II": ("C", "Nenhuma API fora do limiar na safra corrente; a de saldos ficou um dia abaixo da "
                               "meta interna."),
               "2.1 III": ("C", "Sem dia acima de 0,5% de respostas 529."),
               "2.2 I": ("NC", "A versão 2.3.0 de Cartões de Crédito, exigida desde o marco, não está no diretório."),
               "2.3": ("C", "Todos os chamados do mês dentro do SLA."),
               "2.4": ("C", "Os reportes à PCM no prazo em 98,7% dos dias."),
               "2.5": ("NC", "3 tickets do MQD abertos de loans fora do prazo (campo contractedAmount nulo)."),
               "2.6.2 I": ("C", "Taxa de conversão de 78% nas semanas do mês.")}
    _executar(conn, "INSERT INTO previa_item (item, mes, situacao, motivo, calculado_em) VALUES (?, ?, ?, ?, ?)",
              [(item, r.mes(0), situacao, motivo, momento) for item, (situacao, motivo) in previas.items()])
    _executar(conn, "INSERT INTO desconformidade_mensal (item, mes, situacao, motivos, aba, lido_em) "
                    "VALUES (?, ?, ?, ?, 'Desconformidades', ?)", [
        ("2.1 II", r.mes(1), "NC", json.dumps([
            f"GET {BALANCES}: 9 dias abaixo do limiar diário de 95% e média de 99,12% contra 99,5%"],
            ensure_ascii=False), momento),
        ("2.5", r.mes(3), "NC", json.dumps(["IQD do conglomerado de 94,6%, abaixo de 95%"], ensure_ascii=False),
         momento),
        ("2.3", r.mes(5), "NC", json.dumps(["4 de 15 chamados atendidos fora do SLA"], ensure_ascii=False), momento),
        ("2.4", r.mes(2), "NC", json.dumps(["Reporte D+1 abaixo de 95% em 6 dias"], ensure_ascii=False), momento)])
    _executar(conn, "INSERT INTO desconformidade_versao (item, marca, endpoint, versao, prevista, diretorio, producao, "
                    "dia, lido_em) VALUES ('2.2 I', ?, ?, '2.3.0', ?, 'NC', 'NC', ?, ?)",
              [(DB, "/credit-cards-accounts/v2/accounts", r.dia(-6).isoformat(), r.dia(-1).isoformat(), momento)])

    # a resiliência de APIs: a safra fechada dos últimos cinco meses e a corrente
    disponibilidades = {5: 0.9978, 4: 0.9981, 3: 0.9975, 2: 0.9969, 1: 0.9941, 0: 0.9968}
    tempos = {5: 0.71, 4: 0.69, 3: 0.74, 2: 0.78, 1: 1.08, 0: 0.83}
    for n, disponibilidade in disponibilidades.items():
        mes = r.mes(n)
        apis = []
        for api in APIS:
            for metodo, caminho in api.rotas:
                rota = _rota(api, caminho)
                ruim = rota == BALANCES and n == 1
                apis.append((mes, DB, metodo, rota, 900000, 0.9912 if ruim else 0.9991 - (n % 2) * 0.0003,
                             9 if ruim else 0, 1 if ruim else 0, int(ruim), 900000,
                             1.31 if ruim else tempos[n] - 0.05, 12 if ruim else 0, 4 if ruim else 0, int(ruim)))
        conn.execute(
            "INSERT INTO resiliencia_mes (mes, safra, ate, publicada_em, disponibilidade, chamadas_validas, "
            "apis_nc_disponibilidade, tempo_resposta, volume, apis_nc_tempo, limiar_diario, limiar_longo, "
            "dashboard_id, lido_em) VALUES (?, ?, ?, ?, ?, 21000000, ?, ?, 21500000, ?, 0.95, 0.995, 'd01', ?)",
            (mes, "previa" if n == 0 else "fechada", r.dia(-1).isoformat() if n == 0 else f"{mes}-28",
             None if n == 0 else f"{r.mes(n - 1)}-05", disponibilidade, int(n == 1), tempos[n], int(n == 1),
             momento))
        _executar(conn, "INSERT INTO resiliencia_api_mes (mes, marca, metodo, endpoint, chamadas_validas, "
                        "disponibilidade, dias_fora_diaria, dias_fora_longa, nc_disponibilidade, volume, "
                        "tempo_resposta, dias_fora_100, dias_fora_120, nc_tempo) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", apis)

    # o IQD: o do conglomerado e o IQF por família; loans cai em outubro
    iqds = {6: 97.8, 5: 98.1, 4: 97.5, 3: 94.6, 2: 96.9, 1: 96.2}
    iqfs = {"accounts": 98.9, "credit-cards-accounts": 99.2, "loans": 97.9, "financings": 98.4,
            "customers-personal": 97.1, "customers-business": 96.8, "consents": 99.7, "resources": 99.6,
            "payments-pix": 99.5}
    for n, valor in iqds.items():
        mes = r.mes(n)
        conn.execute("INSERT INTO iqd_mensal (mes, instituicao, conglomerado, iqd, conforme, posicao, instituicoes, "
                     "lido_em) VALUES (?, 'Dream Bank S.A.', 'DREAM BANK S.A.', ?, ?, 7, 42, ?)",
                     (mes, valor, int(valor >= 95), momento))
        conn.execute("INSERT INTO iqd_oficial (mes, conglomerado, iqd, conforme, status, lido_em) "
                     "VALUES (?, 'DREAM BANK S.A.', ?, ?, ?, ?)",
                     (mes, valor, int(valor >= 95), "Conforme" if valor >= 95 else "Não conforme", momento))
        for familia, iqf in iqfs.items():
            if n == 1 and familia == "loans":
                iqf = 93.8
            elif n == 3:
                iqf -= 3.1
            requisicoes = 300000
            _executar(conn, "INSERT INTO iqd_familia (mes, instituicao, familia, iqf, ir, ic, ia, conforme, "
                            "requisicoes, requisicoes_com_erro, tickets_abertos, tickets_encerrados, lido_em) "
                            "VALUES (?, 'Dream Bank S.A.', ?, ?, 100, ?, 100, ?, ?, ?, ?, ?, ?)",
                      [(mes, familia, iqf, iqf, int(iqf >= 95), requisicoes, int(requisicoes * (100 - iqf) / 100),
                        3 if (n == 1 and familia == "loans") else 0, 1, momento)])
    conn.execute("INSERT INTO iqd_ecossistema (mes, instituicoes, conformes, mediana, lido_em) "
                 "VALUES (?, 42, 37, 97.3, ?)", (r.mes(1), momento))
    _executar(conn, "INSERT INTO iqd_ticket (numero, status, aberto, aberto_em, prazo_em, situacao_sla, categoria, "
                    "terceiro_nivel, lido_em) VALUES (?, 'Em atendimento', 1, ?, ?, 'Fora do prazo', "
                    "'Incidentes / Motor de Qualidade de Dados', 'loans', ?)",
              [(str(880100 + n), r.iso(-20 + n * 3), r.iso(-10 + n * 3), momento) for n in range(3)])

    # a PCM: os reportes D+1 e D+7 por rota; os de cartões atrasam três dias da semana passada
    linhas = []
    for dias in range(-34, 0):
        for api in APIS:
            for metodo, caminho in api.rotas:
                rota = f"{metodo} {_rota(api, caminho).removeprefix('/open-banking')}"
                atraso = api.familia == "credit-cards-accounts" and dias in (-9, -8, -7)
                for indicador, no_prazo in (("d1", 81 if atraso else 100), ("d7", 100)):
                    linhas.append((indicador, r.dia(dias).isoformat(), rota, api.familia, "métricas", 100, no_prazo,
                                   100 - no_prazo, float(no_prazo), "d06", "v01", momento))
    _executar(conn, "INSERT INTO pcm_reporte_diario (indicador, data, rota, familia_api, tipo_dado, esperados, "
                    "no_prazo, faltantes, percentual, dashboard_id, visual_id, lido_em) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", linhas)

    # os planos de adequação: o do 2.1 II em andamento e o do 2.5, encerrado
    conn.execute("INSERT INTO plano_adequacao_leitura (id, dashboard_id, linhas, lido_em) VALUES (1, 'd08', 6, ?)",
                 (momento,))
    _executar(conn, "INSERT INTO plano_adequacao (chamado, categoria, situacao_chamado, situacao_plano, solicitado_em, "
                    "prazo_sla, encerrado_em, em_andamento, lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
        ("72814", "Apresentação do Plano de Adequação", "Em atendimento", "Em execução", r.dia(-35).isoformat(),
         r.dia(25).isoformat(), None, 1, momento),
        ("69102", "Apresentação do Plano de Adequação", "Encerrado", "Concluído", r.dia(-110).isoformat(),
         r.dia(-50).isoformat(), r.dia(-48).isoformat(), 0, momento)])
    entregas = (  # chamado, item, situação, a do painel, início e prazo (em dias)
        ("72814", "2.1 II", "concluida", "Concluído", -33, -21),
        ("72814", "2.1 II", "atrasada", "Atrasado", -25, -10),
        ("72814", "2.1 II", "pendente", "No prazo", -5, 12),
        ("72814", "2.1 II", "pendente", "No prazo", 1, 20),
        ("69102", "2.5", "concluida", "Concluído", -100, -60),
        ("69102", "2.5", "concluida", "Concluído", -90, -55))
    textos = {"2.1 II": "2.1 II. Disponibilidade", "2.5": "2.5. Qualidade dos Dados (IQD)"}
    _executar(conn, "INSERT INTO plano_adequacao_entrega (chamado, item, item_texto, situacao, situacao_painel, "
                    "declaracao, inicio, prazo) VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
              [(chamado, item, textos[item], situacao, painel, r.dia(inicio).isoformat(), r.dia(prazo).isoformat())
               for chamado, item, situacao, painel, inicio, prazo in entregas])

    # as certificações
    conn.execute("INSERT INTO certificacao_painel (id, dashboard_id, lido_em) VALUES (1, 'd09', ?)", (momento,))
    _executar(conn, "INSERT INTO certificacao (visual_id, aba, frente, tipo, certificacao, marco, marco_data, situacao, "
                    "testes_necessarios, testes_sucesso, testes_falha, linhas, linhas_pendentes, "
                    "ecossistema_avaliados, ecossistema_conformes, lido_em) "
                    "VALUES ('v01', 'Certificações', ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 42, ?, ?)", [
        ("API de Contas", "execucao", "Contas v2.4.0", "M.2", r.dia(-20).isoformat(), "conforme", 24, 24, 0, 0, 39,
         momento),
        ("API de Cartões de Crédito", "execucao", "Cartões de Crédito v2.3.0", "M.2", r.dia(-6).isoformat(),
         "nao_conforme", 18, 16, 2, 1, 31, momento),
        ("API de Empréstimos", "execucao", "Empréstimos v2.5.0", "M.3", r.dia(14).isoformat(), "pendente", 21, 0, 0,
         1, 12, momento),
        ("API de Consentimentos", "execucao", "Consentimentos v3.2.0", "M.1", r.dia(-95).isoformat(), "conforme",
         30, 30, 0, 0, 41, momento),
        ("Pagamentos Pix", "publicacao", "Pix v4.0.0", None, None, "conforme", None, None, None, 0, 40, momento)])


# --- os chamados, os logs e o núcleo -----------------------------------------------------------------------------

CHAMADOS = (  # número, categoria, título, aberto (dia), encerrado (dia), API, reaberturas
    (910201, "Incidentes / APIs / Lentidão ou degradação", "Lentidão na consulta de saldos (accounts)", -38, -31,
     "/open-banking/accounts/v2", 0),
    (910233, "Incidentes / APIs / Indisponibilidade", "Saldos indisponíveis para a marca Dream Bank (accounts)", -34,
     -33, "/open-banking/accounts/v2", 1),
    (910260, "Incidentes / APIs / Lentidão ou degradação", "Tempo de resposta acima do SLA em accounts", -27, -24,
     "/open-banking/accounts/v2", 1),
    (910299, "Incidentes / APIs / Indisponibilidade", "Erro 500 na iniciação de pagamento Pix (payments)", -18, -18,
     "/open-banking/payments/v4", 0),
    (910318, "Erro na Jornada ou Dados / Consumindo os Dados / Consumir APIs",
     "Fatura de cartão sem o valor mínimo (credit-cards-accounts)", -10, -6,
     "/open-banking/credit-cards-accounts/v2", 0),
    (910344, "Incidentes / APIs / Lentidão ou degradação", "Saldos lentos de novo para a marca Dream Bank (accounts)",
     -3, None, "/open-banking/accounts/v2", 0),
    (910352, "Erro na Jornada ou Dados / Consumindo os Dados / Consumir APIs",
     "Contrato de empréstimo sem o valor contratado (loans)", -2, None, "/open-banking/loans/v2", 0),
    (910359, "Notificação / Plataforma de Coleta de Métricas / Não envio", "Atraso no envio das métricas à PCM", -9,
     -7, None, 0),
    (905870, "Incidentes / APIs / Indisponibilidade", "Indisponibilidade em consents durante a janela", -70, -69,
     "/open-banking/consents/v3", 0),
    (906012, "Erro na Jornada ou Dados / Jornada do Usuário / Jornada do Usuário",
     "Redirecionamento falha no app da marca Dream Bank", -62, -55, None, 0),
    (907455, "Incidentes / APIs / Lentidão ou degradação", "Lentidão em loans no fechamento do mês", -55, -52,
     "/open-banking/loans/v2", 0),
)


def _chamados(conn: sqlite3.Connection, r: Relogio) -> None:
    momento = r.iso(0, 6)
    for numero, categoria, titulo, aberto, fechado, api, reaberturas in CHAMADOS:
        cat, sub, terceiro = categoria.split(" / ")
        conn.execute(
            "INSERT INTO chamado_historico (numero, tipo, categoria, subcategoria, terceiro_nivel, aberto_em, "
            "encerrado_em, situacao, aberto, reaberturas, titulo, descricao, api, equipe_atendimento, presente, "
            "lido_em) VALUES (?, 'Incidente', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Sustentação Open Finance', 1, ?)",
            (numero, cat, sub, terceiro, r.dia(aberto).isoformat(), None if fechado is None else r.dia(fechado).isoformat(),
             "Em atendimento" if fechado is None else "Encerrado", int(fechado is None), reaberturas, titulo,
             "Chamado fictício da história dos prints.", api, momento))
        if fechado is None:
            conn.execute(
                "INSERT INTO chamado (id, titulo, status, tipo, categoria, subcategoria, terceiro_nivel, aberto_em, "
                "alterado_em, prazo_em, visivel, anexos_lidos, criado_em, atualizado_em) "
                "VALUES (?, ?, 'Em atendimento', 'Incidente', ?, ?, ?, ?, ?, ?, 1, 1, ?, ?)",
                (numero, titulo, cat, sub, terceiro, r.iso(aberto, 9), r.iso(0, 5), r.iso(aberto + 5, 18), momento,
                 momento))
            registrar_deteccoes(conn, f"chamado:{numero}", [Deteccao(
                origem="service_desk", rota=categoria, tipo="chamado", nome=titulo, triar=True, item="2.3",
                referencia=f"chamado:{numero}", ocorrido_em=r.iso(aberto, 9))], agora=r.momento(aberto, 9))

    # os logs do MQD (loans sem o contractedAmount) e do FVP (cartões na 2.3.0)
    logs = (("mqd", 920410, "Incidentes / Motor de Qualidade de Dados / Relatório", "Relatório do MQD: loans", -12,
             "mqd_csv", "loans", None),
            ("mqd", 920455, "Incidentes / Motor de Qualidade de Dados / Relatório", "Relatório do MQD: accounts", -6,
             "mqd_csv", "accounts", None),
            ("fvp", 920470, "Conformidade / Ferramenta de Validação em Produção / Execução",
             "Execução do FVP: cartões de crédito", -5, "fvp_json", "credit-cards-accounts", "FAILED"))
    for fonte, numero, categoria, titulo, dia, formato, teste, resultado in logs:
        cat, sub, terceiro = categoria.split(" / ")
        conn.execute(
            "INSERT INTO chamado (id, titulo, status, tipo, categoria, subcategoria, terceiro_nivel, aberto_em, "
            "alterado_em, visivel, anexos_lidos, criado_em, atualizado_em) "
            "VALUES (?, ?, 'Em atendimento', 'Incidente', ?, ?, ?, ?, ?, 1, 1, ?, ?)",
            (numero, titulo, cat, sub, terceiro, r.iso(dia, 8), r.iso(dia, 8), momento, momento))
        conn.execute(
            "INSERT INTO leitura_log (fonte_id, chamado_id, estado, formato, executado_em, teste, marca, resultado, "
            "verificacoes, aprovadas, falhas, lido_em) VALUES (?, ?, 'lido', ?, ?, ?, 'dreambank', ?, ?, ?, ?, ?)",
            (fonte, numero, formato, r.iso(dia, 8), teste, resultado, 40 if fonte == "fvp" else None,
             38 if fonte == "fvp" else None, 2 if teste != "accounts" else 1, momento))
    falhas = (
        ("mqd", 920410, "/loans/v2/contracts/{contractId}", "data.contractedAmount: contractedAmount is required",
         -12, "2.5", "loans"),
        ("mqd", 920410, "/loans/v2/contracts/{contractId}", "data.currency: currency does not match the enum", -12,
         "2.5", "loans"),
        ("mqd", 920455, "/accounts/v2/accounts/{accountId}/balances",
         "data.blockedAmount: blockedAmount does not match the pattern", -6, "2.5", "accounts"),
        ("fvp", 920470, "/credit-cards-accounts/v2/accounts/{creditCardAccountId}/bills",
         "VerificarFatura: Field 'billMinimumAmount' is required when field 'isInstalment' is present", -5, "2.2 II",
         "credit-cards-accounts"),
        ("fvp", 920470, "/credit-cards-accounts/v2/accounts",
         "VerificarVersao: a versão 2.3.0 é exigida e o servidor responde a 2.2.1", -5, "2.2 II",
         "credit-cards-accounts"),
    )
    por_escopo: dict[str, list[Deteccao]] = {}
    for fonte, numero, rota, tipo, dia, item, familia in falhas:
        por_escopo.setdefault(f"{fonte}:chamado/{numero}", []).append(Deteccao(
            origem=fonte, rota=rota, tipo=tipo, item=item, familia_api=familia, referencia=f"chamado:{numero}",
            ocorrido_em=r.iso(dia, 8)))
    for escopo, deteccoes in por_escopo.items():
        registrar_deteccoes(conn, escopo, deteccoes, agora=r.momento(-5, 8))

    # a PCM: os três dias de cartões abaixo da meta, já resolvidos; o veredito e as desconformidades
    registrar_deteccoes(conn, "pcm:d1", [Deteccao(
        origem="pcm", rota="GET /credit-cards-accounts/v2/accounts/{creditCardAccountId}/bills",
        tipo="reporte_abaixo_meta_d1", titulo="Reporte D+1 à PCM abaixo da meta", item="2.4",
        ocorrido_em=r.iso(-9, 8))], agora=r.momento(-9, 8))
    registrar_deteccoes(conn, "pcm:d1", [], agora=r.momento(-6, 8))
    registrar_deteccoes(conn, "desconformidades:versoes", [Deteccao(
        origem="desconformidades", rota="/credit-cards-accounts/v2/accounts", tipo="versao_fora_do_prazo",
        titulo="Versão de API fora do prazo no diretório", item="2.2 I", familia_api="credit-cards-accounts",
        prazo_regulatorio=r.dia(-6).isoformat(), ocorrido_em=r.iso(-5, 7))], agora=r.momento(-1, 7))
    registrar_deteccoes(conn, "planos_adequacao:72814", [Deteccao(
        origem="planos_adequacao", rota="72814", tipo="entrega_atrasada", item="2.1 II",
        titulo="Entrega do plano de adequação atrasada", nome="Cache de saldos com invalidação por evento",
        prazo_regulatorio=r.dia(-10).isoformat(), referencia="plano:72814", ocorrido_em=r.iso(-9, 7))],
        agora=r.momento(-1, 7))
    # um incidente do Pix que abriu e fechou no mesmo dia
    registrar_deteccoes(conn, "historia:pix", [Deteccao(
        origem="dynatrace", rota="POST /payments/v4/pix/payments · P-23940", tipo="problema_dynatrace",
        titulo="Indisponibilidade do serviço", item="2.1 II", familia_api="payments-pix",
        ocorrido_em=r.iso(-18, 15))], agora=r.momento(-18, 15))
    registrar_deteccoes(conn, "historia:pix", [], agora=r.momento(-18, 17))

    # os riscos pelos sinais das fontes, como os coletores os mandam
    registrar_sinais(conn, "portal_dados", [
        SinalRisco(item="2.1 II", condicao="veredito", titulo="Disponibilidade não conforme no veredito de "
                   f"{r.mes(1)[5:]}/{r.mes(1)[:4]}", descricao="A rota de saldos ficou 9 dias abaixo do limiar.",
                   gravidade="nc", marco=r.mes(1)),
        SinalRisco(item="2.2 I", condicao="previa", titulo="Versão 2.3.0 de Cartões de Crédito fora do diretório",
                   gravidade="nc", marco=r.mes(0)),
        SinalRisco(item="2.5", condicao="previa", titulo="Tickets do MQD de loans fora do prazo", gravidade="atencao",
                   marco=r.mes(0), referencias=("chamado:920410",))], agora=r.momento(-1, 7))
    registrar_sinais(conn, "planos_adequacao", [
        SinalRisco(item="2.1 II", condicao="plano", titulo="Plano de adequação em andamento com entrega atrasada",
                   gravidade="nc", marco=r.mes(0), referencias=("plano:72814",))], agora=r.momento(-1, 7))
    avaliar_riscos(conn, agora=r.agora)


# --- a coleta de cada fonte e o histórico das syncs --------------------------------------------------------------

def _metricas_das_fontes(conn: sqlite3.Connection, config: Config, r: Relogio) -> None:
    """Cada fonte com coletor ganha a coleta de hoje (a das internas já veio do coletor real) e as métricas que o
    próprio coletor calcula sobre a história; as syncs dos últimos dias entram no histórico, com a do QuickSight de
    ontem interrompida."""
    from sentinela.coleta_metricas.orquestrador import TIPOS_ADERENCIA, MetricasFonte
    from sentinela.coletores import COLETORES_REAIS, ligar_conferencias
    from sentinela.nucleo.motor import contar_abertos
    from sentinela.nucleo.riscos import contar_riscos_abertos

    ativas = [f for f, fonte in sorted(config.fontes.items(), key=lambda i: (i[1].ordem, i[0]))
              if fonte.ativa and fonte.origem_conhecida and f in COLETORES_REAIS]
    coletores = {f: COLETORES_REAIS[f](f, config.fontes[f]) for f in ativas if f not in FONTES_INTERNAS}
    ligar_conferencias(list(coletores.values()))
    duracoes = {"catalogo_openapi": 48, "informes": 31, "diretorio": 12, "guia_ux": 22, "service_desk": 74,
                "historico_chamados": 3, "mqd": 2, "fvp": 2, "quicksight": 1840, "pcm": 4, "iqd": 3,
                "portal_dados": 6, "desconformidades": 3, "planos_adequacao": 2, "certificacoes": 3}
    calculadas: dict[str, MetricasFonte] = {}
    for fonte_id, coletor in coletores.items():
        try:
            metricas = coletor.metricas(conn, r.agora)
            if metricas.aderencia_tipo not in TIPOS_ADERENCIA:
                raise ValueError(metricas.aderencia_tipo)
        except Exception:   # o coletor que depende de arquivo fora da história fica com a métrica neutra
            metricas = MetricasFonte(aderencia_tipo="sem_dado", completude=1.0, completude_numerador=1,
                                     completude_denominador=1)
        calculadas[fonte_id] = metricas
    for dias in range(-4, 1):
        inicio = r.iso(dias, 6)
        fontes = [f for f in ativas if f not in FONTES_INTERNAS or dias < 0]
        erro_qs = dias == -1
        sync = conn.execute(
            "INSERT INTO sincronizacao (origem, pid, fontes, iniciada_em, finalizada_em, erro) "
            "VALUES ('linha_de_comando', 1, ?, ?, ?, ?)",
            (json.dumps([{"fonte_id": f, "grupo": f} for f in ativas]), inicio, r.iso(dias, 6, 41), None)).lastrowid
        for fonte_id in fontes:
            falhou = erro_qs and fonte_id == "quicksight"
            duracao = duracoes.get(fonte_id, 5) * (1.2 if falhou else 1)
            coleta = conn.execute(
                "INSERT INTO coleta (fonte_id, iniciada_em, finalizada_em, status, itens_novos, itens_alterados, "
                "deteccoes, erro, exemplo, duracao_s, sincronizacao_id) VALUES (?, ?, ?, ?, ?, ?, 0, ?, 0, ?, ?)",
                (fonte_id, inicio, r.iso(dias, 6, 40), "erro" if falhou else "sucesso", 2 if dias == 0 else 0,
                 1, "Painel Geral de Certificações: o dashboard não carregou em 90 s" if falhou else None, duracao,
                 sync)).lastrowid
            if fonte_id in FONTES_INTERNAS:
                continue
            metricas = calculadas[fonte_id]
            completude = metricas.completude
            if fonte_id == "quicksight" and dias == -1 and completude is not None:
                completude = completude * 0.9
            problemas, a_triar = contar_abertos(conn, fonte_id, False)
            conn.execute(
                "INSERT INTO metrica_fonte (fonte_id, coleta_id, calculada_em, completude, completude_numerador, "
                "completude_denominador, aderencia, aderencia_tipo, problemas_abertos, riscos_abertos, a_triar, "
                "detalhes, exemplo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, json(?), 0)",
                (fonte_id, coleta, r.iso(dias, 6, 40), completude, metricas.completude_numerador,
                 metricas.completude_denominador, metricas.aderencia, metricas.aderencia_tipo, problemas,
                 contar_riscos_abertos(conn, exemplo=False, origem=fonte_id), a_triar,
                 json.dumps(metricas.detalhes or {}, ensure_ascii=False)))
    # as coletas das internas que o coletor real gravou entram na sync de hoje
    (hoje,) = conn.execute("SELECT max(id) FROM sincronizacao").fetchone()
    conn.execute("UPDATE coleta SET sincronizacao_id = ? WHERE sincronizacao_id IS NULL", (hoje,))


def _retratos(conn: sqlite3.Connection, r: Relogio) -> None:
    """O retrato da visão executiva de 30 dias atrás, para a variação: menos incidentes e mais gaps."""
    valores = {"familias": 13, "endpoints": 22, "squads": 6, "incidentes": 3, "gaps": 4, "entregas": 2}
    _executar(conn, "INSERT INTO retrato_executivo (dia, dominio, indicador, valor, exemplo, gravado_em) "
                    "VALUES (?, '*', ?, ?, 0, ?)",
              [(r.dia(-31).isoformat(), indicador, valor, r.iso(-31, 18)) for indicador, valor in valores.items()])


def montar_historia(dados: Path, agora: datetime | None = None, config: Config | None = None) -> Path:
    """Grava a história em `dados` (vazio) e devolve o caminho do banco. Não lê nem escreve fora de `dados`."""
    from sentinela.seed import semear_base

    r = Relogio(agora or datetime.now(UTC))
    config = config or carregar_config(caminho_local=os.devnull)
    dados.mkdir(parents=True, exist_ok=True)
    caminho = dados / "sentinela.db"
    anterior = os.environ.get("SENTINELA_DATA")
    os.environ["SENTINELA_DATA"] = str(dados)   # os coletores leem e gravam no diretório de dados da história
    conn = criar_banco(caminho)
    try:
        semear_base(conn, config)
        _publicas(conn, dados, r)
        _internas(dados, r)
        conn.commit()
        _sincronizar_internas(conn, config, r)
        _quicksight(conn, r)
        _chamados(conn, r)
        _retratos(conn, r)
        conn.commit()
        _metricas_das_fontes(conn, config, r)
        conn.commit()
    finally:
        conn.close()
        if anterior is None:
            os.environ.pop("SENTINELA_DATA", None)
        else:
            os.environ["SENTINELA_DATA"] = anterior
    return caminho


# --- os prints ---------------------------------------------------------------------------------------------------

PRINTS = (  # o arquivo em docs/imagens/ e a rota da tela
    ("visao-executiva.png", "#/?periodo=30d"),
    ("conformidade.png", "#/conformidade?periodo=90d"),
    ("qualidade.png", "#/qualidade?periodo=30d"),
    ("incidentes.png", "#/incidentes?periodo=30d"),
    ("riscos.png", "#/riscos"),
    ("agenda.png", "#/agenda?periodo=90d"),
    ("painel-dominio.png", "#/dominio?periodo=30d&dominio=contas"),
    ("cobertura.png", "#/dominios"),
    ("visao-operacional.png", "#/fontes"),
    ("coletas.png", "#/fontes/coletas/quicksight"),
)


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def gerar_prints(saida: Path, *, agora: datetime | None = None, espera_s: float = 2.5) -> list[Path]:
    """Monta a história num diretório temporário, sobe o Sentinela nele (só no loopback) e fotografa as telas no
    tema claro, na largura de um monitor comum. Devolve os arquivos gravados em `saida`."""
    import subprocess

    import httpx
    import uvicorn
    from selenium import webdriver
    from selenium.webdriver.firefox.options import Options
    from selenium.webdriver.firefox.service import Service

    saida.mkdir(parents=True, exist_ok=True)
    gravados: list[Path] = []
    anteriores = {chave: os.environ.get(chave) for chave in ("SENTINELA_DATA", "SENTINELA_CONFIG_LOCAL")}
    with tempfile.TemporaryDirectory(prefix="sentinela-historia-") as temporario:
        dados = Path(temporario)
        # o servidor lê só a história: o diretório de dados é o temporário e a config local, vazia
        os.environ["SENTINELA_DATA"] = str(dados)
        os.environ["SENTINELA_CONFIG_LOCAL"] = os.devnull
        banco = montar_historia(dados, agora)

        from sentinela.app import criar_app

        porta = _porta_livre()
        servidor = uvicorn.Server(uvicorn.Config(criar_app(banco=banco), host="127.0.0.1", port=porta,
                                                 log_level="warning"))
        fio = threading.Thread(target=servidor.run, daemon=True)
        fio.start()
        base = f"http://127.0.0.1:{porta}"
        for _ in range(100):
            try:
                if httpx.get(f"{base}/saude", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        opcoes = Options()
        opcoes.add_argument("-headless")
        opcoes.set_preference("ui.systemUsesDarkTheme", 0)
        navegador = webdriver.Firefox(options=opcoes, service=Service(log_output=subprocess.DEVNULL))
        try:
            navegador.set_window_size(LARGURA, ALTURA)
            navegador.get(f"{base}/")
            navegador.execute_script("try { localStorage.setItem('sentinela-tema', 'claro'); } catch (e) {}")
            for arquivo, rota in PRINTS:
                navegador.get(f"{base}/{rota}")
                navegador.refresh()
                time.sleep(espera_s)
                destino = saida / arquivo
                navegador.save_screenshot(str(destino))
                gravados.append(destino)
        finally:
            navegador.quit()
            servidor.should_exit = True
            fio.join(timeout=10)
            for chave, valor in anteriores.items():
                if valor is None:
                    os.environ.pop(chave, None)
                else:
                    os.environ[chave] = valor
    return gravados
