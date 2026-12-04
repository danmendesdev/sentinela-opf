"""O degrau da consequência de cada item do Manual de Monitoramento (#43), pela tabela de ações da aba
"Acompanhamento de Cronograma" do painel "Indicadores de Monitoramento Regulatório e Governança Operacional -
Participantes" do QuickSight, lida do que a #11 já exportou, sem rede. Fonte `planos_adequacao`.

Pelo Manual de Monitoramento (seções 3.2 a 3.4), a não conformidade pede o relatório de desconformidade; repetida,
vira reiteração e pede o plano de adequação; reiterada depois do fim do plano, vai ao Banco Central.

A tabela traz uma linha por ação (entrega) do plano e item monitorado: o painel repete as ações do chamado em cada
item e conta assim. Especialista, título e descrição da ação e equipe de atendimento nunca são lidos nem gravados.

- Degrau do item: `reiteracao` (plano em andamento com ocorrência reiterada marcada ou na categoria "Plano de
  Adequação Atrasado"), `plano` (plano em andamento), `relatorio` (sem plano em andamento e não conforme no último
  veredito oficial, #31) ou `nenhum`.
- Incidente: um por chamado e item com entrega atrasada de plano em andamento, no escopo do chamado.
- Risco: a condição `plano`, um por item com plano em andamento; NC com entrega atrasada ou reiteração.
"""

from __future__ import annotations

import csv
import logging
import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.manual.coletor import _normal, _plural, ordem_item
from sentinela.nucleo import Deteccao, SinalRisco
from sentinela.quicksight.leitura import (
    ErroPainel,
    VisualCsv,
    dashboard_por_nome,
    data_iso,
    iterar_linhas,
    normalizar,
    visuais_exportados,
)
from sentinela.service_desk.mqd_fvp import GRUPO, TAMANHO_DESCRICAO, _milhar, limpar

log = logging.getLogger(__name__)

PAINEL = "Indicadores de Monitoramento Regulatório e Governança Operacional - Participantes"
ABA = "Acompanhamento de Cronograma"
CATEGORIA_CHAMADOS = "Monitoração e Gestão de Consequência"
TIPO = "entrega_atrasada"
DEGRAUS = ("nenhum", "relatorio", "plano", "reiteracao")
EXEMPLOS_LISTADOS = 3

# O campo do Sentinela e a coluna do painel, sem acento, em minúsculas e com os espaços juntos.
COLUNAS = {
    "chamado": "nr. ticket",
    "situacao_chamado": "status",
    "sla": "sla estimado",
    "solicitado_em": "data de solicitacao",
    "prazo_sla": "prazo de sla",
    "encerrado_em": "data de encerramento",
    "item": "item monitorado",
    "situacao_entrega": "status da entrega",
    "inicio": "data inicio",
    "prazo": "data final",
    "instituicao": "instituicao",
    "ocorrencia_reiterada": "ocorrencia reiterada",
    "situacao_plano": "status do plano de adequacao",
    "chamado_base": "pa base (ticket vinculados)",
    "situacao_acao": "status da acao",
    "categoria": "categoria de 3o nivel",
    "deletado": "item deletado",
}
EXIGIDAS = ("chamado", "item", "situacao_acao", "prazo")
SEM = "data de atualizacao"       # a "TABELA DE DELETADO" tem as mesmas colunas e mais esta
RE_ITEM = re.compile(r"\s*(\d+(?:\.\d+)*)\.?\s*(?:([IVX]+)\.?(?=\s|$))?")
RE_ENCERRADO = re.compile(r"encerrad|cancelad|fechad|resolvid|finalizad")


# --- textos ----------------------------------------------------------------------

def codigo_do_item(texto: str | None) -> str | None:
    """'2.2. II. Versões implementadas...' vira '2.2 II'; '2.6.1 Jornada do Cliente', '2.6.1'; sem código, None."""
    achado = RE_ITEM.match(texto or "")
    if achado is None:
        return None
    numeros, romano = achado.groups()
    return f"{numeros} {romano}" if romano else numeros


def situacao_da_entrega(situacao_acao: str | None, situacao_entrega: str | None, prazo: str | None,
                        hoje: str) -> tuple[str, bool]:
    """(situação, com declaração). A situação da ação manda; a da entrega vale quando a da ação falta. Sem conclusão
    e com a data final antes de hoje, a entrega está atrasada mesmo que o painel ainda não diga."""
    acao, entrega = normalizar(situacao_acao), normalizar(situacao_entrega)
    principal = acao or entrega
    declaracao = "declara" in acao
    if principal.startswith("conclu"):
        return "concluida", False
    if "cancel" in principal:
        return "cancelada", False
    if "atrasad" in acao or "atrasad" in entrega or (prazo is not None and prazo < hoje):
        return "atrasada", declaracao
    return "pendente", False


def em_andamento(situacao_chamado: str | None, encerrado_em: str | None) -> bool:
    return not encerrado_em and not RE_ENCERRADO.search(normalizar(situacao_chamado))


def reiterado(categoria: str | None, ocorrencia_reiterada: str | None) -> bool:
    return bool(ocorrencia_reiterada) or "atrasad" in normalizar(categoria)


def _dia(data: str | None) -> str:
    return f"{data[8:10]}/{data[5:7]}/{data[:4]}" if data else "sem data"


def _chamado(texto: str | None) -> str | None:
    """'900.001', '900001' ou '900001.0' viram '900001'."""
    texto = (texto or "").strip()
    texto = texto[:-2] if texto.endswith(".0") else texto
    digitos = re.sub(r"[.\s]", "", texto)
    return digitos if digitos.isdigit() else None


# --- leitura da tabela de ações ---------------------------------------------------

@dataclass
class Plano:
    chamado: str
    categoria: str | None = None
    ocorrencia_reiterada: str | None = None
    situacao_chamado: str | None = None
    situacao_plano: str | None = None
    sla: str | None = None
    solicitado_em: str | None = None
    prazo_sla: str | None = None
    encerrado_em: str | None = None
    chamado_base: str | None = None

    def completar(self, campos: dict[str, str | None]) -> None:
        """A primeira linha do chamado define o plano; as seguintes só preenchem o que faltou."""
        for nome in ("categoria", "ocorrencia_reiterada", "situacao_chamado", "situacao_plano", "sla",
                     "solicitado_em", "prazo_sla", "encerrado_em", "chamado_base"):
            if getattr(self, nome) is None and campos.get(nome):
                setattr(self, nome, campos[nome])

    @property
    def em_andamento(self) -> bool:
        return em_andamento(self.situacao_chamado, self.encerrado_em)


@dataclass(frozen=True)
class Entrega:
    chamado: str
    item: str | None
    item_texto: str
    situacao: str
    situacao_painel: str | None
    declaracao: bool
    inicio: str | None
    prazo: str | None


@dataclass
class LeituraCronograma:
    visual: VisualCsv
    planos: dict[str, Plano] = field(default_factory=dict)
    entregas: list[Entrega] = field(default_factory=list)
    linhas: int = 0
    nao_entendidas: int = 0
    outras_instituicoes: int = 0
    deletadas: int = 0


def achar_tabela(visuais: list[VisualCsv]) -> tuple[VisualCsv, dict[str, str]] | None:
    """A tabela de ações e o mapa campo → coluna do CSV. Entre várias, a que tem mais colunas conhecidas."""
    candidatos = []
    for visual in visuais:
        por_nome = {normalizar(coluna): coluna for coluna in visual.colunas}
        if SEM in por_nome or not all(COLUNAS[campo] in por_nome for campo in EXIGIDAS):
            continue
        mapa = {campo: por_nome[nome] for campo, nome in COLUNAS.items() if nome in por_nome}
        candidatos.append((visual, mapa))
    return min(candidatos, key=lambda par: (-len(par[1]), len(par[0].colunas)), default=None)


def ler_cronograma(visuais: list[VisualCsv], instituicoes: frozenset[str], hoje: str) -> LeituraCronograma:
    """Os planos (um por chamado) e as entregas por item. Só as colunas do mapa saem da linha."""
    achado = achar_tabela(visuais)
    if achado is None:
        raise ErroPainel(f'a aba "{ABA}" não tem a tabela de ações (nr. ticket, item monitorado, status da ação e '
                         "data final)")
    visual, mapa = achado
    leitura = LeituraCronograma(visual)
    for linha in iterar_linhas(visual.arquivo):
        leitura.linhas += 1
        campos = {campo: (linha.get(coluna) or "").strip() or None for campo, coluna in mapa.items()}
        if campos.get("deletado"):
            leitura.deletadas += 1
            continue
        if campos.get("instituicao") and _normal(campos["instituicao"]) not in instituicoes:
            leitura.outras_instituicoes += 1
            continue
        chamado, item_texto = _chamado(campos["chamado"]), " ".join((campos["item"] or "").split())
        if chamado is None or not item_texto:
            leitura.nao_entendidas += 1
            continue
        for data in ("solicitado_em", "prazo_sla", "encerrado_em", "inicio", "prazo"):
            campos[data] = data_iso(campos.get(data))
        campos["chamado_base"] = _chamado(campos.get("chamado_base"))
        leitura.planos.setdefault(chamado, Plano(chamado)).completar(campos)
        situacao, declaracao = situacao_da_entrega(campos["situacao_acao"], campos.get("situacao_entrega"),
                                                   campos["prazo"], hoje)
        leitura.entregas.append(Entrega(chamado=chamado, item=codigo_do_item(item_texto),
                                        item_texto=limpar(item_texto, 200), situacao=situacao,
                                        situacao_painel=campos["situacao_acao"] or campos.get("situacao_entrega"),
                                        declaracao=declaracao, inicio=campos.get("inicio"), prazo=campos["prazo"]))
    if leitura.linhas and leitura.nao_entendidas == leitura.linhas:
        raise ErroPainel("nenhuma linha da tabela de ações foi entendida")
    return leitura


# --- o degrau do item -------------------------------------------------------------

def _contagem(entregas: list[sqlite3.Row]) -> dict:
    situacoes = Counter(entrega["situacao"] for entrega in entregas)
    return {"total": len(entregas), "concluidas": situacoes["concluida"], "pendentes": situacoes["pendente"],
            "atrasadas": situacoes["atrasada"], "canceladas": situacoes["cancelada"],
            "com_declaracao": sum(entrega["declaracao"] for entrega in entregas)}


def _prazos(entregas: list[sqlite3.Row]) -> list[dict]:
    por_prazo: dict[str | None, Counter] = defaultdict(Counter)
    for entrega in entregas:
        por_prazo[entrega["prazo"]][entrega["situacao"]] += 1
    return [{"prazo": prazo, "concluidas": n["concluida"], "pendentes": n["pendente"], "atrasadas": n["atrasada"],
             "canceladas": n["cancelada"]}
            for prazo, n in sorted(por_prazo.items(), key=lambda par: (par[0] is None, par[0] or ""))]


def consequencia_do_item(conn: sqlite3.Connection, codigo: str) -> dict:
    """O degrau do item, os planos de adequação dele (os em andamento primeiro) com as entregas do item e o estado
    da leitura do painel."""
    entregas: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for entrega in conn.execute("SELECT * FROM plano_adequacao_entrega WHERE item = ? ORDER BY prazo, id", (codigo,)):
        entregas[entrega["chamado"]].append(entrega)
    planos = sorted((conn.execute("SELECT * FROM plano_adequacao WHERE chamado = ?", (chamado,)).fetchone()
                     for chamado in entregas),
                    key=lambda plano: (plano["em_andamento"], plano["solicitado_em"] or "", plano["chamado"]),
                    reverse=True)
    no_service_desk = {chamado for chamado in entregas
                       if conn.execute("SELECT 1 FROM chamado WHERE id = ?", (int(chamado),)).fetchone()}
    ultimo = conn.execute("SELECT mes, situacao FROM veredito_mensal WHERE item = ? ORDER BY mes DESC LIMIT 1",
                          (codigo,)).fetchone()
    ativos = [plano for plano in planos if plano["em_andamento"]]
    if any(reiterado(plano["categoria"], plano["ocorrencia_reiterada"]) for plano in ativos):
        degrau = "reiteracao"
    elif ativos:
        degrau = "plano"
    elif ultimo is not None and ultimo["situacao"] == "NC":
        degrau = "relatorio"
    else:
        degrau = "nenhum"
    leitura = conn.execute(
        "SELECT l.*, d.nome AS dashboard FROM plano_adequacao_leitura l "
        "LEFT JOIN dashboard d ON d.id = l.dashboard_id WHERE l.id = 1").fetchone()
    resposta_planos = []
    for plano in planos:
        do_item = entregas[plano["chamado"]]
        atrasadas = [entrega["prazo"] for entrega in do_item if entrega["situacao"] == "atrasada" and entrega["prazo"]]
        pendentes = [entrega["prazo"] for entrega in do_item if entrega["situacao"] == "pendente" and entrega["prazo"]]
        resposta_planos.append({
            "chamado": plano["chamado"], "categoria": plano["categoria"],
            "ocorrencia_reiterada": plano["ocorrencia_reiterada"], "reiterado": reiterado(
                plano["categoria"], plano["ocorrencia_reiterada"]),
            "situacao_chamado": plano["situacao_chamado"], "situacao_plano": plano["situacao_plano"],
            "sla": plano["sla"], "solicitado_em": plano["solicitado_em"], "prazo_sla": plano["prazo_sla"],
            "encerrado_em": plano["encerrado_em"], "chamado_base": plano["chamado_base"],
            "em_andamento": bool(plano["em_andamento"]), "no_service_desk": plano["chamado"] in no_service_desk,
            "entregas": _contagem(do_item), "atrasada_desde": min(atrasadas, default=None),
            "proximo_prazo": min(pendentes, default=None), "prazos": _prazos(do_item),
        })
    return {
        "degrau": degrau,
        "veredito": None if ultimo is None else {"mes": ultimo["mes"], "situacao": ultimo["situacao"]},
        "planos": resposta_planos,
        "leitura": None if leitura is None else {
            "dashboard": leitura["dashboard"] or PAINEL, "aba": leitura["aba"] or ABA,
            "exportado_em": leitura["exportado_em"], "lido_em": leitura["lido_em"], "erro": leitura["erro"]},
    }


# --- coletor ----------------------------------------------------------------------

class ParametrosPlanos(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dashboard: str = Field(PAINEL, min_length=1)                       # nome no QuickSight
    instituicoes: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1)   # como o painel escreve
    categoria_chamados: str = Field(CATEGORIA_CHAMADOS, min_length=1)  # categoria dos chamados no Service Desk


class ColetorPlanosAdequacao:
    """Os planos de adequação e as entregas do cronograma, por item do Manual de Monitoramento."""

    exemplo = False
    grupo = GRUPO

    def __init__(self, fonte_id: str, fonte: FonteConfig, *, diretorio: Path | None = None) -> None:
        self.fonte_id = fonte_id
        self.parametros = ParametrosPlanos.model_validate(dict(fonte.parametros))
        self.diretorio = diretorio

    def _pasta(self) -> Path:
        return self.diretorio or diretorio_dados()

    def _escopo(self, chamado: str) -> str:
        return f"{self.fonte_id}:chamado/{chamado}"

    # --- coleta

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        """Grava os planos e as entregas lidos (a leitura substitui a anterior) e devolve um retrato por chamado e os
        sinais de risco. Sem dar para ler, fica o erro, e os planos, os incidentes e os riscos ficam como estavam."""
        informar_progresso("Lendo o cronograma dos planos de adequação no QuickSight")
        momento = para_iso(agora)
        dashboard = dashboard_por_nome(conn, self.parametros.dashboard)
        try:
            if dashboard is None:
                raise ErroPainel(f'o dashboard "{self.parametros.dashboard}" ainda não apareceu na lista do '
                                 "QuickSight")
            visuais = visuais_exportados(conn, self._pasta(), dashboard["id"])
            if not visuais:
                raise ErroPainel(f'o dashboard "{self.parametros.dashboard}" ainda não foi exportado pelo QuickSight')
            instituicoes = frozenset(_normal(nome) for nome in self.parametros.instituicoes)
            leitura = ler_cronograma(visuais, instituicoes, momento[:10])
        except (ErroPainel, OSError, UnicodeDecodeError, csv.Error) as erro:
            texto = limpar(str(erro) or type(erro).__name__, TAMANHO_DESCRICAO)
            log.warning("Cronograma dos planos de adequação não foi lido: %s", texto)
            conn.execute("INSERT INTO plano_adequacao_leitura (id, erro, lido_em) VALUES (1, ?, ?) "
                         "ON CONFLICT (id) DO UPDATE SET erro = excluded.erro, lido_em = excluded.lido_em",
                         (texto, momento))
            return ResultadoColeta()
        self._gravar(conn, leitura, dashboard["id"], momento)
        if leitura.nao_entendidas:
            log.warning("Cronograma dos planos de adequação: %d linhas não entendidas", leitura.nao_entendidas)
        return ResultadoColeta(itens_novos=len(leitura.planos), retratos=self._retratos(conn, leitura.visual),
                               sinais=self._sinais(conn))

    def _gravar(self, conn: sqlite3.Connection, leitura: LeituraCronograma, dashboard_id: str, momento: str) -> None:
        conn.execute("DELETE FROM plano_adequacao_entrega")
        conn.execute("DELETE FROM plano_adequacao")
        conn.executemany(
            "INSERT INTO plano_adequacao (chamado, categoria, ocorrencia_reiterada, situacao_chamado, situacao_plano, "
            "sla, solicitado_em, prazo_sla, encerrado_em, chamado_base, em_andamento, lido_em) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(p.chamado, p.categoria, p.ocorrencia_reiterada, p.situacao_chamado, p.situacao_plano, p.sla,
              p.solicitado_em, p.prazo_sla, p.encerrado_em, p.chamado_base, int(p.em_andamento), momento)
             for p in leitura.planos.values()])
        conn.executemany(
            "INSERT INTO plano_adequacao_entrega (chamado, item, item_texto, situacao, situacao_painel, declaracao, "
            "inicio, prazo) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(e.chamado, e.item, e.item_texto, e.situacao, e.situacao_painel, int(e.declaracao), e.inicio, e.prazo)
             for e in leitura.entregas])
        conn.execute(
            "INSERT OR REPLACE INTO plano_adequacao_leitura (id, dashboard_id, visual_id, aba, linhas, nao_entendidas, "
            "outras_instituicoes, deletadas, exportado_em, erro, lido_em) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
            (dashboard_id, leitura.visual.id, leitura.visual.aba, leitura.linhas, leitura.nao_entendidas,
             leitura.outras_instituicoes, leitura.deletadas, leitura.visual.exportado_em, momento))

    def _entregas_em_andamento(self, conn: sqlite3.Connection) -> list[sqlite3.Row]:
        return conn.execute(
            "SELECT e.*, p.categoria, p.ocorrencia_reiterada, p.solicitado_em FROM plano_adequacao_entrega e "
            "JOIN plano_adequacao p ON p.chamado = e.chamado WHERE p.em_andamento = 1 ORDER BY e.chamado, e.id"
        ).fetchall()

    def _retratos(self, conn: sqlite3.Connection, visual: VisualCsv) -> list[tuple[str, list[Deteccao]]]:
        """Um escopo por chamado em andamento, com um incidente por item com entrega atrasada. O chamado encerrado, ou
        que saiu do painel, entrega o retrato vazio, e os incidentes dele são resolvidos."""
        por_chamado: dict[str, dict[str, list[sqlite3.Row]]] = defaultdict(lambda: defaultdict(list))
        for entrega in self._entregas_em_andamento(conn):
            por_chamado[entrega["chamado"]][entrega["item"] or entrega["item_texto"]].append(entrega)
        retratos = [(self._escopo(chamado), [self._deteccao(chamado, entregas, visual)
                                             for entregas in por_item.values()
                                             if any(e["situacao"] == "atrasada" for e in entregas)])
                    for chamado, por_item in por_chamado.items()]
        vistos = {escopo for escopo, _ in retratos}
        abertos = conn.execute(
            "SELECT DISTINCT escopo FROM incidente WHERE origem = ? AND exemplo = 0 AND resolvido_em IS NULL "
            "AND escopo LIKE ?", (self.fonte_id, f"{self.fonte_id}:chamado/%")).fetchall()
        return retratos + [(linha["escopo"], []) for linha in abertos if linha["escopo"] not in vistos]

    def _deteccao(self, chamado: str, entregas: list[sqlite3.Row], visual: VisualCsv) -> Deteccao:
        primeira = entregas[0]
        item, rota = primeira["item"], primeira["item"] or limpar(primeira["item_texto"], 120)
        atrasadas = [e for e in entregas if e["situacao"] == "atrasada"]
        desde = min((e["prazo"] for e in atrasadas if e["prazo"]), default=None)
        declaracao = sum(e["declaracao"] for e in atrasadas)
        contas = f"{_milhar(len(atrasadas))} de {_plural(len(entregas), 'entrega', 'entregas')} atrasadas"
        if declaracao:
            contas += f" ({_milhar(declaracao)} com declaração)"
        categoria = limpar(primeira["categoria"] or "plano de adequação", 80)
        descricao = (f"{contas}; a mais antiga venceu em {_dia(desde)} · chamado {chamado} ({categoria}), solicitado "
                     f"em {_dia(primeira['solicitado_em'])} · tabela de ações do painel de indicadores de "
                     "monitoramento")
        return Deteccao(origem=self.fonte_id, rota=rota, tipo=TIPO,
                        titulo=f"{rota}: entrega do plano de adequação atrasada",
                        nome=f"Chamado {chamado} · {rota}: "
                             f"{_plural(len(atrasadas), 'entrega atrasada', 'entregas atrasadas')}",
                        descricao=descricao[:TAMANHO_DESCRICAO], evidencia_tipo="quicksight",
                        evidencia_id=f"{visual.dashboard_id}/{visual.id}", prazo_regulatorio=desde, item=item,
                        referencia=f"plano:{chamado}|{rota}", ocorrido_em=desde)

    def _sinais(self, conn: sqlite3.Connection) -> list[SinalRisco]:
        """Um sinal por item com plano em andamento: NC com entrega atrasada ou reiteração, atenção com as entregas em
        dia. O marco é o mês da solicitação mais recente entre os planos do item; um plano novo encerra o aceite."""
        por_item: dict[str, dict[str, list[sqlite3.Row]]] = defaultdict(lambda: defaultdict(list))
        for entrega in self._entregas_em_andamento(conn):
            if entrega["item"]:
                por_item[entrega["item"]][entrega["chamado"]].append(entrega)
        sinais = []
        for item in sorted(por_item, key=ordem_item):
            chamados = por_item[item]
            atrasada = any(e["situacao"] == "atrasada" for entregas in chamados.values() for e in entregas)
            reiteracao = any(reiterado(entregas[0]["categoria"], entregas[0]["ocorrencia_reiterada"])
                             for entregas in chamados.values())
            titulo = ("Ocorrência reiterada no plano de adequação" if reiteracao
                      else "Plano de adequação com entrega atrasada" if atrasada
                      else "Plano de adequação em andamento")
            solicitacoes = [entregas[0]["solicitado_em"] for entregas in chamados.values()
                            if entregas[0]["solicitado_em"]]
            sinais.append(SinalRisco(
                item=item, condicao="plano", titulo=titulo, gravidade="nc" if atrasada or reiteracao else "atencao",
                marco=max(solicitacoes)[:7] if solicitacoes else None,
                descricao="\n".join(self._resumo_do_plano(chamado, entregas) for chamado, entregas in chamados.items()),
                referencias=tuple(f"plano:{chamado}|{item}" for chamado, entregas in chamados.items()
                                  if any(e["situacao"] == "atrasada" for e in entregas))))
        return sinais

    def _resumo_do_plano(self, chamado: str, entregas: list[sqlite3.Row]) -> str:
        situacoes = Counter(e["situacao"] for e in entregas)
        partes = [f"{_milhar(situacoes[chave])} {nome}" for chave, nome in (
            ("concluida", "concluídas"), ("atrasada", "atrasadas"), ("pendente", "pendentes"),
            ("cancelada", "canceladas")) if situacoes[chave]]
        primeira = entregas[0]
        reiteracao = (f", ocorrência reiterada: {primeira['ocorrencia_reiterada']}"
                      if primeira["ocorrencia_reiterada"] else "")
        texto = (f"Chamado {chamado} ({primeira['categoria'] or 'plano de adequação'}{reiteracao}), solicitado em "
                 f"{_dia(primeira['solicitado_em'])}: {_plural(len(entregas), 'entrega', 'entregas')}, "
                 f"{', '.join(partes)}")
        return texto[:TAMANHO_DESCRICAO]

    # --- métricas

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        """Completude = a tabela de ações lida ÷ 1. Aderência = entregas não atrasadas ÷ entregas dos planos em
        andamento."""
        estado = conn.execute("SELECT * FROM plano_adequacao_leitura WHERE id = 1").fetchone()
        lido = estado is not None and estado["erro"] is None
        lacunas: list[str] = []
        avisos: list[str] = []
        observacoes: list[str] = []
        detalhes: dict = {}
        onde = f'Tabela de ações da aba "{ABA}"'
        if estado is None:
            lacunas.append(f"{onde}: ainda não lida")
        elif estado["erro"]:
            lacunas.append(f"{onde}: {estado['erro']}")
        else:
            if estado["nao_entendidas"]:
                lacunas.append(f"{onde}: "
                               + _plural(estado["nao_entendidas"], "linha não entendida", "linhas não entendidas"))
            if estado["outras_instituicoes"]:
                avisos.append(f"{onde}: "
                              + _plural(estado["outras_instituicoes"], "linha de outra instituição",
                                        "linhas de outra instituição")
                              + " de fora; se for o Dream Bank escrito de outro jeito, inclua o nome em "
                                "parametros.instituicoes")
            if estado["deletadas"]:
                observacoes.append(f"{onde}: " + _plural(estado["deletadas"], "linha de item deletado",
                                                         "linhas de item deletado") + " de fora")
        dashboard = dashboard_por_nome(conn, self.parametros.dashboard)
        if dashboard is not None and not dashboard["ingestao_ativa"]:
            avisos.append(f'O painel "{self.parametros.dashboard}" está com a ingestão desligada na tela Coletas do '
                          "QuickSight: os dados dele não se atualizam")
        aderencia_tipo, aderencia = "contagem", None
        if lido:
            aderencia_tipo, aderencia = self._aderencia(conn, detalhes, observacoes)
            self._conferir_service_desk(conn, detalhes, avisos, observacoes)
        detalhes.update(lacunas=lacunas, avisos=avisos, observacoes=observacoes)
        return MetricasFonte.por_razao(int(lido), 1, aderencia_tipo, aderencia=aderencia, detalhes=detalhes)

    def _aderencia(self, conn: sqlite3.Connection, detalhes: dict,
                   observacoes: list[str]) -> tuple[str, float | None]:
        planos = conn.execute("SELECT em_andamento, count(*) AS n FROM plano_adequacao GROUP BY em_andamento")
        contagem = {linha["em_andamento"]: linha["n"] for linha in planos}
        ativos, encerrados = contagem.get(1, 0), contagem.get(0, 0)
        entregas = self._entregas_em_andamento(conn)
        situacoes = Counter(e["situacao"] for e in entregas)
        itens = sorted({e["item"] for e in entregas if e["item"]}, key=ordem_item)
        detalhes["planos"] = {"em_andamento": ativos, "encerrados": encerrados, "itens": itens,
                              "entregas": len(entregas), "atrasadas": situacoes["atrasada"]}
        lista = f" (itens {', '.join(itens)})" if itens else ""
        observacoes.append(f"{_plural(ativos, 'plano de adequação em andamento', 'planos de adequação em andamento')}"
                           f"{lista} e {_plural(encerrados, 'encerrado', 'encerrados')}")
        if not entregas:
            return "contagem", None
        em_dia = len(entregas) - situacoes["atrasada"]
        observacoes.append(f"Entregas dos planos em andamento: {_milhar(em_dia)} de {_milhar(len(entregas))} sem "
                           "atraso")
        return "calculada", em_dia / len(entregas)

    def _conferir_service_desk(self, conn: sqlite3.Connection, detalhes: dict, avisos: list[str],
                               observacoes: list[str]) -> None:
        """O chamado de cada plano em andamento no Service Desk e os chamados da categoria de consequência abertos
        no Service Desk que não estão no cronograma, por terceiro nível."""
        planos = {linha["chamado"]: linha["em_andamento"] for linha in conn.execute(
            "SELECT chamado, em_andamento FROM plano_adequacao")}
        no_service_desk = {str(linha[0]) for linha in conn.execute("SELECT id FROM chamado")}
        sem_chamado = sorted(chamado for chamado, ativo in planos.items() if ativo and chamado not in no_service_desk)
        if sem_chamado:
            avisos.append(_plural(len(sem_chamado), "plano em andamento sem o chamado",
                                  "planos em andamento sem o chamado")
                          + f" no Service Desk: {', '.join(sem_chamado[:EXEMPLOS_LISTADOS])}"
                          + (f" e mais {_milhar(len(sem_chamado) - EXEMPLOS_LISTADOS)}"
                             if len(sem_chamado) > EXEMPLOS_LISTADOS else ""))
        fora = Counter(linha["terceiro_nivel"] or "sem terceiro nível" for linha in conn.execute(
            "SELECT id, terceiro_nivel FROM chamado WHERE categoria = ? AND encerrado_em IS NULL AND visivel = 1",
            (self.parametros.categoria_chamados,)) if str(linha["id"]) not in planos)
        detalhes["service_desk"] = {"planos_sem_chamado": len(sem_chamado), "fora_do_cronograma": sum(fora.values())}
        if fora:
            observacoes.append(
                f"Chamados de {self.parametros.categoria_chamados} abertos no Service Desk que não estão no "
                "cronograma: " + ", ".join(f"{_milhar(n)} {nivel}" for nivel, n in fora.most_common()))

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """A leitura da tabela de ações do cronograma, com o que ela trouxe: os planos e as entregas."""
        linha = conn.execute("SELECT * FROM plano_adequacao_leitura WHERE id = 1").fetchone()
        item = secoes.leitura_do_painel(
            conn, "cronograma", "Tabela de ações do cronograma", linha,
            outras_instituicoes=linha["outras_instituicoes"] if linha else None,
            deletadas=linha["deletadas"] if linha else None)
        planos, andamento = conn.execute(
            "SELECT count(*), coalesce(sum(em_andamento), 0) FROM plano_adequacao").fetchone()
        atrasadas = conn.execute(
            "SELECT count(*) FROM plano_adequacao_entrega WHERE situacao = 'atrasada'").fetchone()[0]
        colunas = [*secoes.COLUNAS_LEITURA,
                   secoes.coluna("outras_instituicoes", "Outras instituições", "numero",
                                 "Linhas de outra instituição, deixadas de fora"),
                   secoes.coluna("deletadas", "Itens deletados", "numero",
                                 "Linhas com item deletado, deixadas de fora")]
        return secoes.visao_de_leituras(
            [item], rotulo_item="Leitura", colunas=colunas,
            indicadores=[secoes.indicador("Planos", planos, f"{_milhar(andamento)} em andamento"),
                         secoes.indicador("Entregas atrasadas", atrasadas, None, atrasadas > 0)])

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        return secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)
