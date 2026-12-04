"""Coletor do IQD (#14): o Índice de Qualidade de Dados pelo painel "Motor de Qualidade de Dados" do QuickSight.

Lê do que a #11 já exportou, sem rede, quatro visuais, achados pelas colunas:
1. `iqd`: o IQD mensal de cada instituição participante do ecossistema, com o enquadramento (aba IQD). As
   instituições do conglomerado configurado vão para `iqd_mensal`, com a posição no mês; as outras entram só nos
   agregados de `iqd_ecossistema`.
2. `iqf`: o detalhamento por família de APIs (aba IQD), com o IQF, os índices que o compõem (IR, IC e IA), as
   requisições e os tickets do mês.
3. `oficial`: o IQD e o status do conglomerado nos últimos meses (aba IQD Desconformidade 95%), conferidos com
   o `iqd`.
4. `tickets`: os tickets do MQD (aba Tickets MQD), conferidos com os chamados do Service Desk. Só entram número,
   status, datas, situação do SLA e categoria; nome, usuário, título, descrição e solução ficam de fora.

O painel traz as frações de 0 a 1; no banco, tudo fica de 0 a 100. Vale o enquadramento do painel: a meta só
decide quando ele vem vazio ou num texto desconhecido.

A família com o IQF abaixo da meta num mês vira incidente (`iqf_abaixo_meta`, a rota é a família), num escopo por
mês, com o item do manual, a referência `iqd:<aaaa-mm>` e a ocorrência no dia 1º do mês. O IQD do Dream Bank abaixo da meta
não é incidente: o `portal_dados` o usa como sinal de risco da prévia do 2.5 (#32). Roda no grupo do Service Desk, depois
dele, e lê o painel como está no banco: o último dashboard exportado e confirmado.

Ficam de fora a aba Qualidade do Participante (dados antigos, na escala anterior), a taxa de sucesso diária por
família (só existe nela) e as abas Qualidade de Dados e Operação (sem período, ou do ecossistema inteiro).
"""

from __future__ import annotations

import csv
import logging
import re
import sqlite3
import statistics
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.nucleo import Deteccao
from sentinela.quicksight.leitura import (
    ErroPainel,
    VisualCsv,
    achar_visual,
    dashboard_por_nome,
    data_iso,
    inteiro,
    ler_linhas,
    numero,
    pct,
    visuais_exportados,
)
from sentinela.service_desk.coletor import chamado_aberto, na_categoria, normalizar_categoria
from sentinela.service_desk.mqd_fvp import GRUPO, TAMANHO_DESCRICAO, _data_br, _milhar, limpar

log = logging.getLogger(__name__)

TIPO_IQF = "iqf_abaixo_meta"
LIMITE_FRACAO = 1.01        # o painel arredonda e passa um pouco de 1; acima disso, a escala mudou
EXEMPLOS_LISTADOS = 3


@dataclass(frozen=True)
class Indicador:
    codigo: str
    rotulo: str


INDICADORES = (
    Indicador("iqd", "IQD por instituição"),
    Indicador("iqf", "IQF por família de APIs"),
    Indicador("oficial", "enquadramento do conglomerado"),
    Indicador("tickets", "tickets do MQD"),
)

COLUNAS_IQD = ("conglomerado", "instituição participante", "enquadramento", "data do cálculo", "iqd")
COLUNAS_IQF = ("instituição participante", "famílias de apis", "enquadramento", "ticket_date")
COLUNAS_OFICIAL = ("conglomerado", "mês apuração", "iqd", "status")
COLUNAS_TICKETS = ("nr. ticket", "status", "data de solicitação")


# --- textos, meses e frações ----------------------------------------------------

def _plural(n: int, singular: str, plural: str) -> str:
    return f"{_milhar(n)} {singular if n == 1 else plural}"


def _normal(texto: str | None) -> str:
    return " ".join((texto or "").casefold().split())


def mes_iso(texto: str | None) -> str | None:
    """'2026-10-01 00:00:00' vira '2026-10'."""
    data = data_iso(texto)
    return data[:7] if data else None


def mes_br(mes: str) -> str:
    return f"{mes[5:7]}/{mes[:4]}"


def mes_menos(mes: str, meses: int) -> str:
    total = int(mes[:4]) * 12 + int(mes[5:7]) - 1 - meses
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def percentual(texto: str | None, coluna: str) -> float | None:
    """A fração do painel (0,9876) vira 98,76. Vazio vira None; fora de 0 a 1, o formato mudou."""
    valor = numero(texto)
    if valor is None:
        return None
    if not 0 <= valor <= LIMITE_FRACAO:
        raise ErroPainel(f'valor fora de 0 a 1 na coluna "{coluna}": o formato do painel mudou?')
    return round(valor * 100, 4)


def enquadramento(texto: str | None) -> bool | None:
    """'CONFORME' é True e 'NÃO CONFORME', False; outro texto fica para a meta decidir."""
    normal = _normal(texto)
    if normal == "conforme":
        return True
    if normal in ("não conforme", "nao conforme"):
        return False
    return None


def _situacao(linha: sqlite3.Row) -> str:
    valor = f"{pct(linha['iqd'])}, " if linha["iqd"] is not None else ""
    return valor + ("conforme" if linha["conforme"] else "não conforme")


def coluna_da_sigla(colunas: tuple[str, ...], sigla: str) -> str | None:
    """A coluna do índice pela sigla entre parênteses: "índice de  abrangência (ia)" é a do IA."""
    return next((c for c in colunas if _normal(c).replace(" (", "(").endswith(f"({sigla})")), None)


# --- leitura dos visuais --------------------------------------------------------

@dataclass(frozen=True)
class LinhaIqd:
    mes: str
    instituicao: str
    conglomerado: str
    iqd: float
    conforme: bool


@dataclass(frozen=True)
class LinhaIqf:
    mes: str
    instituicao: str
    familia: str
    iqf: float
    ir: float | None
    ic: float | None
    ia: float | None
    conforme: bool
    requisicoes: int | None
    requisicoes_com_erro: int | None
    tickets_abertos: int | None
    tickets_encerrados: int | None


@dataclass(frozen=True)
class LinhaOficial:
    mes: str
    conglomerado: str
    iqd: float | None
    conforme: bool
    status: str


@dataclass(frozen=True)
class LinhaTicket:
    numero: int
    status: str
    aberto: bool
    aberto_em: str | None
    encerrado_em: str | None
    prazo_em: str | None
    situacao_sla: str | None
    categoria: str | None
    terceiro_nivel: str | None


@dataclass
class LeituraVisual:
    visual: VisualCsv
    linhas: list = field(default_factory=list)
    nao_entendidas: int = 0

    def periodo(self, atributo: str) -> tuple[str | None, str | None]:
        valores = sorted(v for v in (getattr(linha, atributo) for linha in self.linhas) if v)
        return (valores[0], valores[-1]) if valores else (None, None)


def ler_iqd(visuais: list[VisualCsv], meta: float) -> LeituraVisual:
    """O IQD de cada instituição do ecossistema, por mês."""
    visual = achar_visual(visuais, COLUNAS_IQD)
    if visual is None:
        raise ErroPainel("o painel não tem o visual do IQD mensal por instituição participante")
    leitura, linhas = LeituraVisual(visual), {}
    for linha in ler_linhas(visual.arquivo):
        mes, instituicao = mes_iso(linha.get("data do cálculo")), linha.get("instituição participante")
        iqd = percentual(linha.get("iqd"), "iqd")
        if not mes or not instituicao or iqd is None:
            leitura.nao_entendidas += 1
            continue
        conforme = enquadramento(linha.get("enquadramento"))
        linhas[(mes, instituicao)] = LinhaIqd(mes, instituicao, linha.get("conglomerado") or instituicao, iqd,
                                              iqd >= meta if conforme is None else conforme)
    leitura.linhas = list(linhas.values())
    return leitura


def ler_iqf(visuais: list[VisualCsv], instituicoes: set[str], meta: float) -> LeituraVisual:
    """O IQF de cada família de APIs, por mês, das instituições pedidas (as do conglomerado)."""
    com_iqf = [v for v in visuais if coluna_da_sigla(v.colunas, "iqf")]
    visual = achar_visual(com_iqf, COLUNAS_IQF)
    if visual is None:
        raise ErroPainel("o painel não tem o visual do IQF por família de APIs e instituição participante")
    colunas = {sigla: coluna_da_sigla(visual.colunas, sigla) for sigla in ("iqf", "ir", "ic", "ia")}
    procuradas = {_normal(i) for i in instituicoes}
    leitura, linhas = LeituraVisual(visual), {}
    for linha in ler_linhas(visual.arquivo):
        if _normal(linha.get("instituição participante")) not in procuradas:
            continue
        mes, familia = mes_iso(linha.get("ticket_date")), linha.get("famílias de apis")
        indices = {sigla: percentual(linha.get(coluna), coluna) if coluna else None
                   for sigla, coluna in colunas.items()}
        if not mes or not familia or indices["iqf"] is None:
            leitura.nao_entendidas += 1
            continue
        conforme = enquadramento(linha.get("enquadramento"))
        instituicao = linha["instituição participante"]
        linhas[(mes, instituicao, familia)] = LinhaIqf(
            mes, instituicao, familia, indices["iqf"], indices["ir"], indices["ic"], indices["ia"],
            indices["iqf"] >= meta if conforme is None else conforme,
            inteiro(linha.get("quantidade de requisições")), inteiro(linha.get("quantidade de requisições com erro")),
            inteiro(linha.get("tickets abertos")), inteiro(linha.get("tickets encerrados")))
    leitura.linhas = list(linhas.values())
    return leitura


def ler_oficial(visuais: list[VisualCsv], conglomerado: str, meta: float) -> LeituraVisual:
    """O IQD e o status do conglomerado, por mês."""
    visual = achar_visual(visuais, COLUNAS_OFICIAL)
    if visual is None:
        raise ErroPainel("o painel não tem o visual com o IQD e o status do conglomerado por mês de apuração")
    leitura, linhas = LeituraVisual(visual), {}
    for linha in ler_linhas(visual.arquivo):
        if _normal(linha.get("conglomerado")) != _normal(conglomerado):
            continue
        mes, iqd = mes_iso(linha.get("mês apuração")), percentual(linha.get("iqd"), "iqd")
        conforme = enquadramento(linha.get("status"))
        if not mes or (conforme is None and iqd is None):
            leitura.nao_entendidas += 1
            continue
        linhas[mes] = LinhaOficial(mes, linha["conglomerado"], iqd, iqd >= meta if conforme is None else conforme,
                                   linha.get("status") or "")
    leitura.linhas = list(linhas.values())
    return leitura


def ler_tickets(visuais: list[VisualCsv]) -> LeituraVisual:
    """Os tickets do MQD. Só as colunas que não identificam pessoas nem trazem texto livre."""
    visual = achar_visual(visuais, COLUNAS_TICKETS,
                          preferidas=("status sla", "data de encerramento", "prazo de sla"))
    if visual is None:
        raise ErroPainel("o painel não tem a tabela de detalhes dos tickets do MQD")
    leitura, linhas = LeituraVisual(visual), {}
    for linha in ler_linhas(visual.arquivo):
        digitos = re.sub(r"\D", "", linha.get("nr. ticket") or "")
        if not digitos:
            leitura.nao_entendidas += 1
            continue
        status, encerrado_em = linha.get("status") or "", data_iso(linha.get("data de encerramento"))
        linhas[int(digitos)] = LinhaTicket(
            int(digitos), status, chamado_aberto(encerrado_em, status), data_iso(linha.get("data de solicitação")),
            encerrado_em, data_iso(linha.get("prazo de sla")), linha.get("status sla") or None,
            linha.get("categoria") or None, linha.get("categoria de terceiro nível") or None)
    leitura.linhas = list(linhas.values())
    return leitura


# --- coletor --------------------------------------------------------------------

# Os chamados do MQD no Service Desk; o veredito (#38) os conta na prévia do 2.5.
CATEGORIAS_TICKETS = ("Incidentes / Motor de Qualidade de Dados", "Notificação / Motor de Qualidade de Dados")


class ParametrosIqd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dashboard: str = Field("Motor de Qualidade de Dados", min_length=1)   # nome do painel no QuickSight
    item: str = Field("2.5", min_length=1)                # item do Manual de Monitoramento do assunto
    conglomerado: str = Field(min_length=1)               # como o painel escreve o conglomerado do Dream Bank
    meta: float = Field(95.0, gt=0, le=100)               # % mínimo do IQD e do IQF de cada família
    meses_acompanhamento: int = Field(3, ge=1, le=24)     # o mês abaixo da meta fica aberto por este tempo
    meses_aderencia: int = Field(3, ge=1, le=24)          # janela da aderência, contada do mês mais recente
    tolerancia_divergencia: float = Field(0.01, ge=0, le=100)   # pontos percentuais entre os dois visuais do IQD
    categorias_tickets: list[str] = Field(                # chamados do Service Desk conferidos com os tickets
        default_factory=lambda: list(CATEGORIAS_TICKETS), min_length=1)


class ColetorIqd:
    """IQD, IQF por família, enquadramento do conglomerado e tickets do MQD, pelo painel do QuickSight."""

    exemplo = False
    grupo = GRUPO

    def __init__(self, fonte_id: str, fonte: FonteConfig, *, diretorio: Path | None = None) -> None:
        self.fonte_id = fonte_id
        self.parametros = ParametrosIqd.model_validate(dict(fonte.parametros))
        self.categorias = [normalizar_categoria(c) for c in self.parametros.categorias_tickets]
        self.diretorio = diretorio

    def _pasta(self) -> Path:
        return self.diretorio or diretorio_dados()

    def _escopo(self, codigo: str, mes: str = "") -> str:
        return f"{self.fonte_id}:quicksight/{codigo}/{mes}"

    def _instituicoes(self, conn: sqlite3.Connection) -> set[str]:
        """As instituições do conglomerado, pelo último IQD lido."""
        alvo = _normal(self.parametros.conglomerado)
        return {linha["instituicao"] for linha in conn.execute("SELECT DISTINCT instituicao, conglomerado "
                                                               "FROM iqd_mensal")
                if _normal(linha["conglomerado"]) == alvo}

    def _lidos(self, conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
        """Os indicadores lidos sem erro na última coleta."""
        return {linha["indicador"]: linha for linha in conn.execute("SELECT * FROM iqd_leitura_painel")
                if linha["erro"] is None}

    # --- coleta

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        """Grava cada indicador e devolve os retratos dos meses do IQD e do IQF. O indicador que não deu para ler
        fica com o erro, e os incidentes dele ficam como estavam."""
        informar_progresso("Lendo o painel do QuickSight")
        momento, nome = para_iso(agora), self.parametros.dashboard
        dashboard = dashboard_por_nome(conn, nome)
        visuais = visuais_exportados(conn, self._pasta(), dashboard["id"]) if dashboard else []
        leitores: dict[str, Callable[[sqlite3.Connection, list[VisualCsv], str], LeituraVisual]] = {
            "iqd": self._ler_iqd, "iqf": self._ler_iqf, "oficial": self._ler_oficial, "tickets": self._ler_tickets}
        resultado = ResultadoColeta()
        for indicador in INDICADORES:
            try:
                if dashboard is None:
                    raise ErroPainel(f'o dashboard "{nome}" ainda não apareceu na lista do QuickSight')
                if not visuais:
                    raise ErroPainel(f'o dashboard "{nome}" ainda não foi exportado pelo QuickSight')
                leitura = leitores[indicador.codigo](conn, visuais, momento)
            except (ErroPainel, OSError, UnicodeDecodeError, csv.Error) as erro:
                texto = limpar(str(erro) or type(erro).__name__, TAMANHO_DESCRICAO)
                log.warning("Painel do IQD (%s) não foi lido: %s", indicador.rotulo, texto)
                conn.execute(
                    "INSERT INTO iqd_leitura_painel (indicador, erro, lido_em) VALUES (?, ?, ?) "
                    "ON CONFLICT (indicador) DO UPDATE SET erro = excluded.erro, lido_em = excluded.lido_em",
                    (indicador.codigo, texto, momento))
                continue
            inicio, fim = leitura.periodo("aberto_em" if indicador.codigo == "tickets" else "mes")
            visual = leitura.visual
            conn.execute(
                "INSERT OR REPLACE INTO iqd_leitura_painel (indicador, dashboard_id, visual_id, aba, linhas, "
                "nao_entendidas, inicio, fim, exportado_em, erro, lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                (indicador.codigo, visual.dashboard_id, visual.id, visual.aba, len(leitura.linhas),
                 leitura.nao_entendidas, inicio, fim, visual.exportado_em, momento))
            if leitura.nao_entendidas:
                log.warning("Painel do IQD (%s): %d linhas não entendidas", indicador.rotulo, leitura.nao_entendidas)
            if indicador.codigo == "iqf":
                resultado.retratos.extend(self._retratos(conn))
        return resultado

    def _ler_iqd(self, conn: sqlite3.Connection, visuais: list[VisualCsv], momento: str) -> LeituraVisual:
        """O CSV vale para os meses que ele cobre; os anteriores ficam, para o histórico não sumir."""
        leitura = ler_iqd(visuais, self.parametros.meta)
        alvo = _normal(self.parametros.conglomerado)
        grupo = [linha for linha in leitura.linhas if _normal(linha.conglomerado) == alvo]
        if not grupo:
            raise ErroPainel(f'o conglomerado "{self.parametros.conglomerado}" não aparece no IQD por instituição')
        por_mes: dict[str, list[LinhaIqd]] = {}
        for linha in leitura.linhas:
            por_mes.setdefault(linha.mes, []).append(linha)
        inicio, fim = leitura.periodo("mes")
        conn.execute("DELETE FROM iqd_mensal WHERE mes BETWEEN ? AND ?", (inicio, fim))
        conn.execute("DELETE FROM iqd_ecossistema WHERE mes BETWEEN ? AND ?", (inicio, fim))
        visual = leitura.visual
        conn.executemany(
            "INSERT INTO iqd_mensal (mes, instituicao, conglomerado, iqd, conforme, posicao, instituicoes, "
            "dashboard_id, visual_id, lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(linha.mes, linha.instituicao, linha.conglomerado, linha.iqd, int(linha.conforme),
              1 + sum(outra.iqd > linha.iqd for outra in por_mes[linha.mes]), len(por_mes[linha.mes]),
              visual.dashboard_id, visual.id, momento) for linha in grupo])
        conn.executemany(
            "INSERT INTO iqd_ecossistema (mes, instituicoes, conformes, mediana, lido_em) VALUES (?, ?, ?, ?, ?)",
            [(mes, len(linhas), sum(linha.conforme for linha in linhas),
              round(statistics.median(linha.iqd for linha in linhas), 4), momento)
             for mes, linhas in por_mes.items()])
        return leitura

    def _ler_iqf(self, conn: sqlite3.Connection, visuais: list[VisualCsv], momento: str) -> LeituraVisual:
        instituicoes = self._instituicoes(conn)
        if not instituicoes:
            raise ErroPainel("sem o IQD por instituição lido, não dá para saber as instituições do conglomerado")
        leitura = ler_iqf(visuais, instituicoes, self.parametros.meta)
        if not leitura.linhas and not leitura.nao_entendidas:
            raise ErroPainel(f'nenhuma instituição do conglomerado "{self.parametros.conglomerado}" aparece no '
                             "detalhamento por família")
        inicio, fim = leitura.periodo("mes")
        if inicio:
            conn.execute("DELETE FROM iqd_familia WHERE mes BETWEEN ? AND ?", (inicio, fim))
        visual = leitura.visual
        conn.executemany(
            "INSERT INTO iqd_familia (mes, instituicao, familia, iqf, ir, ic, ia, conforme, requisicoes, "
            "requisicoes_com_erro, tickets_abertos, tickets_encerrados, dashboard_id, visual_id, lido_em) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(linha.mes, linha.instituicao, linha.familia, linha.iqf, linha.ir, linha.ic, linha.ia,
              int(linha.conforme), linha.requisicoes, linha.requisicoes_com_erro, linha.tickets_abertos,
              linha.tickets_encerrados, visual.dashboard_id, visual.id, momento) for linha in leitura.linhas])
        return leitura

    def _ler_oficial(self, conn: sqlite3.Connection, visuais: list[VisualCsv], momento: str) -> LeituraVisual:
        leitura = ler_oficial(visuais, self.parametros.conglomerado, self.parametros.meta)
        if not leitura.linhas:
            raise ErroPainel(f'o conglomerado "{self.parametros.conglomerado}" não aparece no enquadramento do '
                             "conglomerado")
        inicio, fim = leitura.periodo("mes")
        conn.execute("DELETE FROM iqd_oficial WHERE mes BETWEEN ? AND ?", (inicio, fim))
        visual = leitura.visual
        conn.executemany(
            "INSERT INTO iqd_oficial (mes, conglomerado, iqd, conforme, status, dashboard_id, visual_id, lido_em) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(linha.mes, linha.conglomerado, linha.iqd, int(linha.conforme), linha.status, visual.dashboard_id,
              visual.id, momento) for linha in leitura.linhas])
        return leitura

    def _ler_tickets(self, conn: sqlite3.Connection, visuais: list[VisualCsv], momento: str) -> LeituraVisual:
        """O CSV vale para os dias de solicitação que ele cobre; os tickets mais antigos ficam."""
        leitura = ler_tickets(visuais)
        inicio, fim = leitura.periodo("aberto_em")
        if inicio:
            conn.execute("DELETE FROM iqd_ticket WHERE aberto_em BETWEEN ? AND ?", (inicio, fim))
        visual = leitura.visual
        conn.executemany(
            "INSERT OR REPLACE INTO iqd_ticket (numero, status, aberto, aberto_em, encerrado_em, prazo_em, "
            "situacao_sla, categoria, terceiro_nivel, dashboard_id, visual_id, lido_em) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(linha.numero, linha.status, int(linha.aberto), linha.aberto_em, linha.encerrado_em, linha.prazo_em,
              linha.situacao_sla, linha.categoria, linha.terceiro_nivel, visual.dashboard_id, visual.id, momento)
             for linha in leitura.linhas])
        return leitura

    # --- incidentes

    def _retratos(self, conn: sqlite3.Connection) -> list[tuple[str, list[Deteccao]]]:
        """Um escopo por mês do IQF. O mês fica aberto por `meses_acompanhamento`, contados do mês mais recente;
        o que sai da janela entrega o retrato vazio, e os incidentes dele são resolvidos."""
        codigo, tabela = "iqf", "iqd_familia"
        instituicoes = self._instituicoes(conn)
        retratos: dict[str, dict[tuple[str, str], tuple[float, Deteccao]]] = {}
        (fim,) = conn.execute(f"SELECT max(mes) FROM {tabela}").fetchone()
        if fim:
            inicio = mes_menos(fim, self.parametros.meses_acompanhamento - 1)
            for linha in conn.execute(f"SELECT * FROM {tabela} WHERE mes >= ? ORDER BY mes", (inicio,)):
                if linha["instituicao"] not in instituicoes:
                    continue
                deteccoes = retratos.setdefault(self._escopo(codigo, linha["mes"]), {})
                if linha["conforme"]:
                    continue
                valor, deteccao = linha["iqf"], self._deteccao_iqf(linha, com_instituicao=len(instituicoes) > 1)
                anterior = deteccoes.get((deteccao.rota, deteccao.tipo))
                if anterior is None or valor < anterior[0]:   # a mesma família em duas instituições: vale a pior
                    deteccoes[(deteccao.rota, deteccao.tipo)] = (valor, deteccao)
        abertos = conn.execute(
            "SELECT DISTINCT escopo FROM incidente WHERE origem = ? AND exemplo = 0 AND resolvido_em IS NULL "
            "AND escopo LIKE ?", (self.fonte_id, self._escopo(codigo) + "%")).fetchall()
        return ([(escopo, [d for _, d in deteccoes.values()]) for escopo, deteccoes in retratos.items()]
                + [(linha["escopo"], []) for linha in abertos if linha["escopo"] not in retratos])

    def _deteccao_iqf(self, linha: sqlite3.Row, *, com_instituicao: bool) -> Deteccao:
        indices = ", ".join(f"{sigla.upper()} {pct(linha[sigla])}" for sigla in ("ir", "ic", "ia")
                            if linha[sigla] is not None)
        descricao = (f"Em {mes_br(linha['mes'])}, IQF de {pct(linha['iqf'])} na família {linha['familia']} "
                     f"(meta {pct(self.parametros.meta)})")
        if indices:
            descricao += f": {indices}"
        if linha["requisicoes"]:
            descricao += (f"; {_milhar(linha['requisicoes_com_erro'] or 0)} de {_milhar(linha['requisicoes'])} "
                          "requisições com erro")
        if com_instituicao:
            descricao += f" · {linha['instituicao']}"
        rota = limpar(linha["familia"], 120)
        return Deteccao(origem=self.fonte_id, rota=rota, tipo=TIPO_IQF,
                        titulo=f"IQF abaixo da meta de {pct(self.parametros.meta)} na família {rota}",
                        descricao=limpar(f"{descricao} · painel do QuickSight", TAMANHO_DESCRICAO),
                        familia_api=limpar(linha["familia"], 120), evidencia_tipo="quicksight",
                        evidencia_id=f"{linha['dashboard_id']}/{linha['visual_id']}", item=self.parametros.item,
                        referencia=f"iqd:{linha['mes']}", ocorrido_em=f"{linha['mes']}-01")

    # --- métricas

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        """Completude = indicadores do painel lidos ÷ 4. Aderência = famílias e meses conformes ÷ avaliados, nos
        últimos `meses_aderencia` meses do IQF. Só entra nas métricas o indicador lido sem erro na última coleta."""
        estados = {linha["indicador"]: linha for linha in conn.execute("SELECT * FROM iqd_leitura_painel")}
        lidos = self._lidos(conn)
        lacunas: list[str] = []
        avisos: list[str] = []
        observacoes: list[str] = []
        detalhes: dict = {}
        for indicador in INDICADORES:
            estado, onde = estados.get(indicador.codigo), f"Painel do QuickSight, {indicador.rotulo}"
            if estado is None:
                lacunas.append(f"{onde}: ainda não lido")
            elif estado["erro"]:
                lacunas.append(f"{onde}: {estado['erro']}")
            elif estado["nao_entendidas"]:
                lacunas.append(f"{onde}: "
                               f"{_plural(estado['nao_entendidas'], 'linha não entendida', 'linhas não entendidas')}")
        dashboard = dashboard_por_nome(conn, self.parametros.dashboard)
        if dashboard is not None and not dashboard["ingestao_ativa"]:
            avisos.append("O painel está com a ingestão desligada na tela Coletas do QuickSight: "
                          "os dados dele não se atualizam")
        instituicoes = self._instituicoes(conn)
        if "iqd" in lidos:
            self._resumo_iqd(conn, instituicoes, detalhes, observacoes)
        aderencia_tipo, aderencia = ("contagem", None)
        if "iqf" in lidos:
            aderencia_tipo, aderencia = self._aderencia(conn, instituicoes, detalhes, observacoes)
        if "oficial" in lidos:
            self._conferir_oficial(conn, instituicoes, "iqd" in lidos, detalhes, avisos, observacoes)
        if "tickets" in lidos:
            self._conferir_tickets(conn, detalhes, avisos, observacoes)
        detalhes.update(lacunas=lacunas, avisos=avisos, observacoes=observacoes, indicadores_lidos=len(lidos))
        return MetricasFonte.por_razao(len(lidos), len(INDICADORES), aderencia_tipo, aderencia=aderencia,
                                       detalhes=detalhes)

    def _janela(self, conn: sqlite3.Connection, tabela: str) -> tuple[str, str] | None:
        (fim,) = conn.execute(f"SELECT max(mes) FROM {tabela}").fetchone()
        return (mes_menos(fim, self.parametros.meses_aderencia - 1), fim) if fim else None

    def _resumo_iqd(self, conn: sqlite3.Connection, instituicoes: set[str], detalhes: dict,
                    observacoes: list[str]) -> None:
        """O IQD de cada mês da janela, do mais recente ao mais antigo, com a posição no ecossistema."""
        janela = self._janela(conn, "iqd_mensal")
        if janela is None:
            return
        meses = []
        for linha in conn.execute(
                "SELECT m.*, e.conformes, e.mediana FROM iqd_mensal m LEFT JOIN iqd_ecossistema e ON e.mes = m.mes "
                "WHERE m.mes BETWEEN ? AND ? ORDER BY m.mes DESC, m.instituicao", janela):
            if linha["instituicao"] not in instituicoes:
                continue
            meses.append({"mes": linha["mes"], "instituicao": linha["instituicao"], "iqd": linha["iqd"],
                          "conforme": bool(linha["conforme"]), "posicao": linha["posicao"],
                          "instituicoes": linha["instituicoes"]})
            quem = f" ({linha['instituicao']})" if len(instituicoes) > 1 else ""
            texto = (f"IQD de {mes_br(linha['mes'])}{quem}: {pct(linha['iqd'])}, "
                     f"{'conforme' if linha['conforme'] else 'não conforme'}; {linha['posicao']}º de "
                     f"{linha['instituicoes']} instituições")
            if linha["mediana"] is not None:
                texto += (f" (mediana do ecossistema {pct(linha['mediana'])}, {_milhar(linha['conformes'])} "
                          f"{'conforme' if linha['conformes'] == 1 else 'conformes'})")
            observacoes.append(texto)
        detalhes["iqd_meses"] = meses

    def _aderencia(self, conn: sqlite3.Connection, instituicoes: set[str], detalhes: dict,
                   observacoes: list[str]) -> tuple[str, float | None]:
        janela = self._janela(conn, "iqd_familia")
        if janela is None:
            return "contagem", None
        linhas = [linha for linha in conn.execute("SELECT instituicao, conforme FROM iqd_familia "
                                                  "WHERE mes BETWEEN ? AND ?", janela)
                  if linha["instituicao"] in instituicoes]
        avaliadas, conformes = len(linhas), sum(linha["conforme"] for linha in linhas)
        detalhes["iqf"] = {"de": janela[0], "ate": janela[1], "avaliadas": avaliadas, "conformes": conformes,
                           "meta": self.parametros.meta}
        if not avaliadas:
            return "contagem", None
        observacoes.append(f"IQF: {_milhar(conformes)} de {_plural(avaliadas, 'avaliação', 'avaliações')} "
                           f"(família e mês) conformes, de {mes_br(janela[0])} a {mes_br(janela[1])}")
        return "calculada", conformes / avaliadas

    def _conferir_oficial(self, conn: sqlite3.Connection, instituicoes: set[str], com_iqd: bool, detalhes: dict,
                          avisos: list[str], observacoes: list[str]) -> None:
        """O enquadramento do conglomerado contra o IQD da instituição, no mesmo mês. Com mais de uma instituição
        no conglomerado, ou sem o IQD do mês, não há o que comparar."""
        alvo = _normal(self.parametros.conglomerado)
        oficiais = [linha for linha in conn.execute("SELECT * FROM iqd_oficial ORDER BY mes")
                    if _normal(linha["conglomerado"]) == alvo]
        if not oficiais:
            return
        observacoes.append("Enquadramento do conglomerado: " + ", ".join(
            f"{mes_br(linha['mes'])} {'conforme' if linha['conforme'] else 'não conforme'}"
            + (f" ({pct(linha['iqd'])})" if linha["iqd"] is not None else "") for linha in oficiais))
        por_mes: dict[str, list[sqlite3.Row]] = {}
        if com_iqd:
            for linha in conn.execute("SELECT * FROM iqd_mensal"):
                if linha["instituicao"] in instituicoes:
                    por_mes.setdefault(linha["mes"], []).append(linha)
        tolerancia = self.parametros.tolerancia_divergencia
        conferidos, divergentes, sem_comparacao = 0, [], 0
        for oficial in oficiais:
            mensais = por_mes.get(oficial["mes"], [])
            if len(mensais) != 1:
                sem_comparacao += 1
                continue
            (mensal,) = mensais
            mesmo_valor = oficial["iqd"] is None or abs(oficial["iqd"] - mensal["iqd"]) <= tolerancia + 1e-9
            if mesmo_valor and bool(oficial["conforme"]) == bool(mensal["conforme"]):
                conferidos += 1
                continue
            divergentes.append(f"IQD de {mes_br(oficial['mes'])}: {_situacao(oficial)} no enquadramento do "
                               f"conglomerado e {_situacao(mensal)} no IQD por instituição")
        detalhes.update(oficial_conferidos=conferidos, oficial_divergentes=len(divergentes),
                        oficial_sem_comparacao=sem_comparacao)
        if divergentes:
            meses = _plural(len(divergentes), "mês do enquadramento do conglomerado diverge",
                            "meses do enquadramento do conglomerado divergem")
            avisos.append(f"{meses} do IQD por instituição")
            avisos.extend(divergentes[:EXEMPLOS_LISTADOS])
        if conferidos:
            meses = _plural(conferidos, "mês do enquadramento do conglomerado confere",
                            "meses do enquadramento do conglomerado conferem")
            observacoes.append(f"{meses} com o IQD por instituição")

    def _conferir_tickets(self, conn: sqlite3.Connection, detalhes: dict, avisos: list[str],
                          observacoes: list[str]) -> None:
        """Os tickets do painel contra os chamados do Service Desk. O painel atualiza depois: o ticket aberto no
        painel e encerrado no Service Desk é atraso do painel, e vale o Service Desk. O contrário é divergência."""
        tickets = conn.execute("SELECT * FROM iqd_ticket ORDER BY numero DESC").fetchall()
        if not tickets:
            return
        chamados = {linha["id"]: linha for linha in conn.execute(
            "SELECT id, titulo, status, encerrado_em, aberto_em, categoria, subcategoria, terceiro_nivel "
            "FROM chamado WHERE visivel = 1")}
        datas = sorted(t["aberto_em"] for t in tickets if t["aberto_em"])
        sla = Counter(t["situacao_sla"] or "sem a situação" for t in tickets)
        abertos = sum(t["aberto"] for t in tickets)
        detalhes["tickets"] = {"painel": len(tickets), "abertos": abertos, "de": datas[0] if datas else None,
                               "ate": datas[-1] if datas else None, "sla": dict(sla)}
        periodo = f" de {_data_br(datas[0])} a {_data_br(datas[-1])}" if datas else ""
        observacoes.append(
            f"Tickets do MQD no painel: {_milhar(len(tickets))}{periodo}, {_plural(abertos, 'aberto', 'abertos')}; "
            "SLA: " + ", ".join(f"{situacao} {_milhar(n)}"
                                for situacao, n in sorted(sla.items(), key=lambda item: (-item[1], item[0]))))

        conferem, atrasados, divergentes, fora_do_service_desk = 0, 0, [], 0
        for ticket in tickets:
            chamado = chamados.get(ticket["numero"])
            if chamado is None:
                fora_do_service_desk += 1
                continue
            aberto_no_sd = chamado_aberto(chamado["encerrado_em"], chamado["status"])
            if bool(ticket["aberto"]) == aberto_no_sd:
                conferem += 1
            elif ticket["aberto"]:
                atrasados += 1
            else:
                divergentes.append(f"Ticket #{ticket['numero']}: {ticket['status'] or 'sem status'} no painel e "
                                   f"{chamado['status'] or 'sem status'} no Service Desk")
        no_painel = {t["numero"] for t in tickets}
        faltam = [c for c in chamados.values() if c["id"] not in no_painel and na_categoria(c, self.categorias)
                  and chamado_aberto(c["encerrado_em"], c["status"])]
        no_periodo = [c for c in faltam if datas and (c["aberto_em"] or "")[:10] >= datas[0]]
        detalhes["tickets"].update(conferem=conferem, atrasados_no_painel=atrasados, divergentes=len(divergentes),
                                   fora_do_service_desk=fora_do_service_desk, faltam_no_painel=len(no_periodo))
        if divergentes:
            texto = _plural(len(divergentes), "ticket encerrado no painel segue aberto",
                            "tickets encerrados no painel seguem abertos")
            avisos.append(f"{texto} no Service Desk")
            avisos.extend(divergentes[:EXEMPLOS_LISTADOS])
        if no_periodo:
            texto = _plural(len(no_periodo), "chamado aberto do MQD no Service Desk não aparece",
                            "chamados abertos do MQD no Service Desk não aparecem")
            avisos.append(f"{texto} no painel: " + ", ".join(f"#{c['id']}" for c in no_periodo[:EXEMPLOS_LISTADOS]))
        if conferem:
            observacoes.append(_plural(conferem, "ticket confere", "tickets conferem") + " com o Service Desk")
        if atrasados:
            texto = _plural(atrasados, "ticket aberto no painel já está encerrado",
                            "tickets abertos no painel já estão encerrados")
            observacoes.append(f"{texto} no Service Desk: o painel atualiza depois, e vale o Service Desk")
        if fora_do_service_desk:
            texto = _plural(fora_do_service_desk, "ticket do painel não está", "tickets do painel não estão")
            observacoes.append(f"{texto} entre os chamados lidos do Service Desk, que não devolve os encerrados")
        if len(faltam) > len(no_periodo):
            texto = _plural(len(faltam) - len(no_periodo), "chamado aberto do MQD no Service Desk é anterior",
                            "chamados abertos do MQD no Service Desk são anteriores")
            observacoes.append(f"{texto} ao período do painel")

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """A leitura de cada visual do painel Motor de Qualidade de Dados, com o erro de quem não deu para ler."""
        lidos = {linha["indicador"]: linha for linha in conn.execute("SELECT * FROM iqd_leitura_painel")}
        itens = [secoes.leitura_do_painel(conn, i.codigo, i.rotulo[:1].upper() + i.rotulo[1:], lidos.get(i.codigo))
                 for i in INDICADORES]
        return secoes.visao_de_leituras(itens, rotulo_item="Leitura")

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        return secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)
