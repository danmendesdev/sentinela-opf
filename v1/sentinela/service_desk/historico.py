"""O histórico dos chamados do Dream Bank no Service Desk (#30), pela tabela de detalhe da aba Visão Geral do dashboard
"Controle de Tickets do Service Desk (SysAid)" do QuickSight, lido do que a #11 já exportou, sem rede. Fonte
`historico_chamados`.

A API do Service Desk só devolve os chamados abertos e alguns recentes; o painel tem todos desde 07/2024. Do painel
ficam o número, o tipo de registro, a categoria, as datas, a situação, o SLA e as reaberturas de cada chamado e, desde
a #54, o título, a descrição, a solução, as pessoas e equipes, o tipo de erro, a API e o produto: o Sentinela roda
dentro do Dream Bank, onde o uso dessas informações é liberado. O histórico só cresce: o chamado que some do painel
continua guardado, com `presente = 0`.

Nada aqui vira incidente nem reabre problema. O histórico serve a três coisas:
- a contagem de chamados por categoria, com os encerrados antigos, no card;
- a conferência dos abertos com a API do Service Desk (divergência vira aviso no card);
- o detalhe dos problemas que vêm de chamados (Service Desk, MQD, FVP e PCM), por `completar_problema`, que o app
  injeta no router do núcleo: os encerramentos dos chamados do problema e os chamados anteriores da mesma categoria
  entram na linha do tempo.
"""

from __future__ import annotations

import csv
import logging
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.coleta_metricas.resumo import LACUNAS_NO_CARTAO
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.manual.coletor import _plural
from sentinela.quicksight.leitura import (
    ErroPainel,
    VisualCsv,
    achar_visual,
    dashboard_por_nome,
    data_iso,
    inteiro,
    iterar_linhas,
    visuais_exportados,
)
from sentinela.service_desk.coletor import chamado_aberto, rota_da_categoria
from sentinela.service_desk.mqd_fvp import GRUPO, TAMANHO_DESCRICAO, _milhar, limpar

log = logging.getLogger(__name__)

PAINEL = "Controle de Tickets do Service Desk (SysAid)"
NUMERO = "nr. ticket"
ABERTURA = "data de solicitação"
ENCERRAMENTO = "data de encerramento"
CATEGORIA = "categoria"
CONTAGEM = "nr. ticket (distinct_count)"
EXIGIDAS = (NUMERO, ABERTURA, ENCERRAMENTO, "status", CATEGORIA, "tipo de registro de serviço")
PREFERIDAS = ("subcategoria", "categoria de terceiro nível", "prazo de sla", "status sla calculado", "qtd reabertura",
              "título", "descrição")
# #54: o texto livre, as pessoas e as equipes de cada chamado, na ordem das colunas de `chamado_historico`. Uma tupla
# aceita a primeira coluna que vier preenchida; a coluna ausente fica nula. Descrição e solução guardam as quebras de
# linha.
TEXTOS: dict[str, tuple[str, ...]] = {
    "titulo": ("título",),
    "descricao": ("descrição",),
    "solucao": ("solução",),
    "solicitante": ("usuário solicitante", "nome (requisitante)"),
    "grupo_requisitante": ("grupo requisitante",),
    "equipe_atendimento": ("equipe de atendimento",),
    "equipe_solucionadora": ("equipe solucionadora",),
    "analista": ("analista responsável",),
    "tipo_erro": ("tipo de erro",),
    "api": ("nome e versão da api",),
    "produto": ("produto/funcionalidade",),
}
TEXTOS_LONGOS = {"descricao", "solucao"}
COLUNAS_SLA = ("status sla calculado", "status sla")
DIAS_RECENTES = 90
# O dia do painel é o de Brasília (UTC-3, sem horário de verão): começa às 03:00 UTC. É o instante que ordena os
# eventos de dia só na linha do tempo; a tela mostra o dia.
INICIO_DO_DIA = "T03:00:00Z"
RE_NUMERO = re.compile(r"^\d+(?:\.0+)?$")


# --- leitura do CSV ---------------------------------------------------------------

@dataclass(frozen=True)
class ChamadoHistorico:
    numero: int
    tipo: str | None
    categoria: str | None
    subcategoria: str | None
    terceiro_nivel: str | None
    aberto_em: str
    encerrado_em: str | None
    prazo_em: str | None
    situacao: str | None
    aberto: bool
    sla: str | None
    reaberturas: int
    textos: tuple[str | None, ...] = (None,) * len(TEXTOS)   # na ordem de TEXTOS

    def valores(self) -> tuple:
        """Na ordem das colunas de `chamado_historico`, de `tipo` a `reaberturas` e, depois, as de TEXTOS."""
        return (self.tipo, self.categoria, self.subcategoria, self.terceiro_nivel, self.aberto_em,
                self.encerrado_em, self.prazo_em, self.situacao, int(self.aberto), self.sla, self.reaberturas,
                *self.textos)


@dataclass
class LeituraHistorico:
    visual: VisualCsv
    chamados: dict[int, ChamadoHistorico] = field(default_factory=dict)
    ignoradas: int = 0
    total_painel: int | None = None

    @property
    def base_em(self) -> str | None:
        """A data mais recente da tabela: até onde o painel enxerga."""
        datas = [d for c in self.chamados.values() for d in (c.aberto_em, c.encerrado_em) if d]
        return max(datas, default=None)


def _texto(valor: str | None) -> str | None:
    return " ".join((valor or "").split()) or None


def _texto_longo(valor: str | None) -> str | None:
    """Sem espaços sobrando em cada linha e sem linhas vazias repetidas, mas com as quebras de linha."""
    linhas = [" ".join(linha.split()) for linha in (valor or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    texto = re.sub(r"\n{3,}", "\n\n", "\n".join(linhas)).strip()
    return texto or None


def _textos(linha: dict[str, str]) -> tuple[str | None, ...]:
    def valor(campo: str, colunas: tuple[str, ...]) -> str | None:
        limpar_texto = _texto_longo if campo in TEXTOS_LONGOS else _texto
        return next((v for coluna in colunas if (v := limpar_texto(linha.get(coluna)))), None)
    return tuple(valor(campo, colunas) for campo, colunas in TEXTOS.items())


def numero_do_chamado(texto: str | None) -> int | None:
    texto = (texto or "").strip()
    return int(float(texto)) if RE_NUMERO.match(texto) else None


def ler_chamado(linha: dict[str, str]) -> ChamadoHistorico | None:
    """Uma linha da tabela de detalhe (colunas em minúsculas). Sem número ou sem data de solicitação, None."""
    numero, aberto_em = numero_do_chamado(linha.get(NUMERO)), data_iso(linha.get(ABERTURA))
    if numero is None or aberto_em is None:
        return None
    encerrado_em, situacao = data_iso(linha.get(ENCERRAMENTO)), _texto(linha.get("status"))
    sla = next((_texto(linha.get(coluna)) for coluna in COLUNAS_SLA if _texto(linha.get(coluna))), None)
    return ChamadoHistorico(
        numero=numero, tipo=_texto(linha.get("tipo de registro de serviço")), categoria=_texto(linha.get(CATEGORIA)),
        subcategoria=_texto(linha.get("subcategoria")), terceiro_nivel=_texto(linha.get("categoria de terceiro nível")),
        aberto_em=aberto_em, encerrado_em=encerrado_em, prazo_em=data_iso(linha.get("prazo de sla")),
        situacao=situacao, aberto=chamado_aberto(encerrado_em, situacao), sla=sla,
        reaberturas=max(inteiro(linha.get("qtd reabertura")) or 0, 0), textos=_textos(linha))


def tabela_de_chamados(visuais: list[VisualCsv]) -> VisualCsv | None:
    """A tabela com uma linha por chamado: número, datas, status, categoria e tipo de registro. Entre as abas, a da
    Visão Geral é a única que tem a data de encerramento e o tipo de registro juntos."""
    return achar_visual(visuais, EXIGIDAS, preferidas=PREFERIDAS)


def ler_tabela(visual: VisualCsv) -> LeituraHistorico:
    leitura = LeituraHistorico(visual)
    for linha in iterar_linhas(visual.arquivo):
        chamado = ler_chamado(linha)
        if chamado is None:
            leitura.ignoradas += 1
        else:
            leitura.chamados[chamado.numero] = chamado
    return leitura


def total_do_painel(visuais: list[VisualCsv], tabela: VisualCsv) -> int | None:
    """Os chamados que o painel conta: a maior soma entre os agregados por categoria da mesma aba (contagem distinta
    de chamados por categoria e mês, por categoria e SLA...). None sem agregado."""
    somas = []
    for visual in visuais:
        if visual.id == tabela.id or visual.aba != tabela.aba or not {CATEGORIA, CONTAGEM} <= set(visual.colunas):
            continue
        somas.append(sum(inteiro(linha.get(CONTAGEM)) or 0 for linha in iterar_linhas(visual.arquivo)))
    return max(somas, default=None)


# --- conferência dos abertos com a API ---------------------------------------------

@dataclass
class Conferencia:
    batem: int = 0
    depois: int = 0                       # mudaram (ou abriram) na API a partir da base do painel
    divergencias: list[tuple[int, str]] = field(default_factory=list)
    sem_conferir: str | None = None       # por que a conferência não foi feita


def _dia(iso: str | None) -> str:
    d = (iso or "")[:10]
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if len(d) == 10 else "—"


def _mes(iso: str | None) -> str:
    d = (iso or "")[:7]
    return f"{d[5:7]}/{d[:4]}" if len(d) == 7 else "—"


def conferir_abertos(conn: sqlite3.Connection, base_em: str) -> Conferencia:
    """Os abertos do painel contra os da API do Service Desk (tabela `chamado`).

    Só entra o que a API não mostra alterado a partir da base do painel: o que mudou depois, o painel ainda não viu.
    O chamado que saiu da listagem da API mudou quando saiu. Sem coleta do Service Desk depois da base, nada é
    conferido."""
    api = {linha["id"]: linha for linha in conn.execute(
        "SELECT id, status, encerrado_em, alterado_em, visivel, atualizado_em FROM chamado")}
    if not api:
        return Conferencia(sem_conferir="sem coleta do Service Desk para conferir os abertos")
    ultima = max((linha["atualizado_em"] or "" for linha in api.values()), default="")
    if ultima[:10] <= base_em:
        return Conferencia(sem_conferir=f"a última coleta do Service Desk ({_dia(ultima)}) não é posterior à base do "
                                        f"painel ({_dia(base_em)}); a conferência dos abertos fica para depois")
    painel = {linha["numero"]: linha for linha in conn.execute(
        "SELECT numero, aberto, encerrado_em FROM chamado_historico WHERE presente = 1")}

    def aberto_na_api(linha: sqlite3.Row | None) -> bool:
        return linha is not None and bool(linha["visivel"]) and chamado_aberto(linha["encerrado_em"], linha["status"])

    def mudou_em(linha: sqlite3.Row) -> str:
        marcas = [linha["alterado_em"] or ""] + ([] if linha["visivel"] else [linha["atualizado_em"] or ""])
        return max(marcas)[:10]

    conferencia = Conferencia()
    numeros = ({n for n, linha in painel.items() if linha["aberto"]}
               | {n for n, linha in api.items() if aberto_na_api(linha)})
    for numero in sorted(numeros):
        h, a = painel.get(numero), api.get(numero)
        aberto_painel, aberto_api = bool(h and h["aberto"]), aberto_na_api(a)
        if aberto_painel == aberto_api:
            conferencia.batem += 1
            continue
        if a is not None and mudou_em(a) >= base_em:
            conferencia.depois += 1
            continue
        if aberto_painel:
            if a is None:
                texto = "aberto no painel e ausente da API"
            elif not a["visivel"]:
                texto = "aberto no painel e fora da listagem da API"
            else:
                texto = "aberto no painel e encerrado na API" + (f" em {_dia(a['encerrado_em'])}"
                                                                  if a["encerrado_em"] else "")
        elif h is None:
            texto = "aberto na API e ausente do painel"
        else:
            texto = "aberto na API e encerrado no painel" + (f" em {_dia(h['encerrado_em'])}"
                                                             if h["encerrado_em"] else "")
        conferencia.divergencias.append((numero, texto))
    return conferencia


# --- coletor ----------------------------------------------------------------------

class ParametrosHistorico(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dashboard: str = Field(PAINEL, min_length=1)   # nome no QuickSight


class ColetorHistoricoChamados:
    """O histórico dos chamados do Dream Bank no Service Desk, pelo painel de tickets do QuickSight."""

    exemplo = False
    grupo = GRUPO

    def __init__(self, fonte_id: str, fonte: FonteConfig, *, diretorio: Path | None = None) -> None:
        self.fonte_id = fonte_id
        self.parametros = ParametrosHistorico.model_validate(dict(fonte.parametros))
        self.diretorio = diretorio

    def _pasta(self) -> Path:
        return self.diretorio or diretorio_dados()

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        """Grava os chamados da tabela de detalhe. A leitura que falha guarda o erro e mantém o histórico."""
        informar_progresso("Lendo o histórico de chamados no QuickSight")
        momento = para_iso(agora)
        nome = self.parametros.dashboard
        dashboard = dashboard_por_nome(conn, nome)
        try:
            if dashboard is None:
                raise ErroPainel(f'o dashboard "{nome}" ainda não apareceu na lista do QuickSight')
            visuais = visuais_exportados(conn, self._pasta(), dashboard["id"])
            if not visuais:
                raise ErroPainel(f'o dashboard "{nome}" ainda não foi exportado pelo QuickSight')
            tabela = tabela_de_chamados(visuais)
            if tabela is None:
                raise ErroPainel("nenhuma tabela com o número, as datas, o status, a categoria e o tipo de registro "
                                 "dos chamados")
            leitura = ler_tabela(tabela)
            if not leitura.chamados:
                raise ErroPainel(f'a tabela "{limpar(tabela.nome, 80)}" da aba {tabela.aba} veio sem chamados')
            leitura.total_painel = total_do_painel(visuais, tabela)
        except (ErroPainel, OSError, UnicodeDecodeError, csv.Error) as erro:
            texto = limpar(str(erro) or type(erro).__name__, TAMANHO_DESCRICAO)
            log.warning("Histórico de chamados não foi lido: %s", texto)
            conn.execute("INSERT INTO chamado_historico_painel (id, erro, lido_em) VALUES (1, ?, ?) "
                         "ON CONFLICT (id) DO UPDATE SET erro = excluded.erro, lido_em = excluded.lido_em",
                         (texto, momento))
            return ResultadoColeta()
        novos, alterados = self._gravar(conn, leitura, dashboard["id"], momento)
        return ResultadoColeta(itens_novos=novos, itens_alterados=alterados)

    def _gravar(self, conn: sqlite3.Connection, leitura: LeituraHistorico, dashboard_id: str,
                momento: str) -> tuple[int, int]:
        existentes = {linha[0]: tuple(linha[1:]) for linha in conn.execute(
            "SELECT numero, tipo, categoria, subcategoria, terceiro_nivel, aberto_em, encerrado_em, prazo_em, "
            f"situacao, aberto, sla, reaberturas, {', '.join(TEXTOS)}, presente FROM chamado_historico")}
        novos = alterados = 0
        for chamado in leitura.chamados.values():
            antigo = existentes.get(chamado.numero)
            if antigo is None:
                novos += 1
            elif antigo != (*chamado.valores(), 1):
                alterados += 1
        textos = ", ".join(TEXTOS)
        conn.executemany(
            "INSERT INTO chamado_historico (numero, tipo, categoria, subcategoria, terceiro_nivel, aberto_em, "
            f"encerrado_em, prazo_em, situacao, aberto, sla, reaberturas, {textos}, presente, lido_em) "
            f"VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, {', '.join('?' * len(TEXTOS))}, 1, ?) "
            "ON CONFLICT (numero) DO UPDATE SET "
            "tipo = excluded.tipo, categoria = excluded.categoria, subcategoria = excluded.subcategoria, "
            "terceiro_nivel = excluded.terceiro_nivel, aberto_em = excluded.aberto_em, "
            "encerrado_em = excluded.encerrado_em, prazo_em = excluded.prazo_em, situacao = excluded.situacao, "
            "aberto = excluded.aberto, sla = excluded.sla, reaberturas = excluded.reaberturas, "
            + "".join(f"{campo} = excluded.{campo}, " for campo in TEXTOS)
            + "presente = 1, lido_em = excluded.lido_em",
            [(c.numero, *c.valores(), momento) for c in leitura.chamados.values()])
        sumidos = [numero for numero, antigo in existentes.items() if antigo[-1] and numero not in leitura.chamados]
        conn.executemany("UPDATE chamado_historico SET presente = 0, lido_em = ? WHERE numero = ?",
                         [(momento, numero) for numero in sumidos])
        conn.execute(
            "INSERT INTO chamado_historico_painel (id, dashboard_id, visual_id, erro, linhas, ignoradas, total_painel, "
            "base_em, exportado_em, lido_em) VALUES (1, ?, ?, NULL, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET "
            "dashboard_id = excluded.dashboard_id, visual_id = excluded.visual_id, erro = NULL, "
            "linhas = excluded.linhas, ignoradas = excluded.ignoradas, total_painel = excluded.total_painel, "
            "base_em = excluded.base_em, exportado_em = excluded.exportado_em, lido_em = excluded.lido_em",
            (dashboard_id, leitura.visual.id, len(leitura.chamados), leitura.ignoradas, leitura.total_painel,
             leitura.base_em, leitura.visual.exportado_em, momento))
        return novos, alterados + len(sumidos)

    # --- métricas

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        """Completude = chamados lidos na tabela de detalhe ÷ chamados que o painel conta (sem agregado, as linhas
        da tabela). Sem aderência: o histórico é contexto, não falha do Dream Bank."""
        nome = self.parametros.dashboard
        estado = conn.execute("SELECT * FROM chamado_historico_painel WHERE id = 1").fetchone()
        lido = estado is not None and estado["erro"] is None
        presentes = conn.execute("SELECT categoria, aberto, aberto_em, reaberturas FROM chamado_historico "
                                 "WHERE presente = 1").fetchall()
        (guardados,) = conn.execute("SELECT count(*) FROM chamado_historico WHERE presente = 0").fetchone()
        lacunas: list[str] = []
        avisos: list[str] = []
        observacoes: list[str] = []
        if estado is None:
            lacunas.append(f'Painel "{nome}": ainda não lido')
        elif estado["erro"]:
            lacunas.append(f'Painel "{nome}": {estado["erro"]}')
        numerador, denominador = 0, 1
        if lido:
            numerador = estado["linhas"]
            denominador = max(estado["total_painel"] or 0, estado["linhas"] + estado["ignoradas"], 1)
            if estado["ignoradas"]:
                lacunas.append(_plural(estado["ignoradas"], "linha", "linhas") + " da tabela de detalhes sem número "
                               "de chamado ou data de solicitação")
            if estado["total_painel"] is not None and estado["total_painel"] > estado["linhas"] + estado["ignoradas"]:
                lacunas.append(f"A tabela de detalhes trouxe {_milhar(estado['linhas'])} dos "
                               f"{_milhar(estado['total_painel'])} chamados que o painel conta: o CSV pode ter vindo "
                               "cortado")
            if estado["total_painel"] is None:
                observacoes.append("O painel não trouxe a contagem de chamados por categoria para conferir a tabela "
                                   "de detalhes")
        dashboard = dashboard_por_nome(conn, nome)
        if dashboard is not None and not dashboard["ingestao_ativa"]:
            avisos.append(f'O painel "{nome}" está com a ingestão desligada na tela Coletas do QuickSight: os dados '
                          "dele não se atualizam")
        conferencia = conferir_abertos(conn, estado["base_em"]) if lido and estado["base_em"] else None
        if conferencia is not None:
            self._avisar_divergencias(conferencia, avisos, observacoes)
        por_categoria = _por_categoria(presentes)
        if presentes:
            self._observar(estado, presentes, por_categoria, guardados, observacoes)
        detalhes = {
            "chamados": len(presentes),
            "abertos": sum(c["aberto"] for c in presentes),
            "encerrados": sum(not c["aberto"] for c in presentes),
            "guardados": guardados,
            "por_categoria": por_categoria,
            "base_em": estado["base_em"] if estado is not None else None,
            "divergencias": len(conferencia.divergencias) if conferencia else 0,
            "depois_da_base": conferencia.depois if conferencia else 0,
            "lacunas": lacunas, "avisos": avisos, "observacoes": observacoes,
        }
        return MetricasFonte.por_razao(numerador, denominador, "contagem", detalhes=detalhes)

    @staticmethod
    def _avisar_divergencias(conferencia: Conferencia, avisos: list[str], observacoes: list[str]) -> None:
        if conferencia.sem_conferir:
            observacoes.append(f"Abertos não conferidos com a API do Service Desk: {conferencia.sem_conferir}")
            return
        # o card mostra só os primeiros avisos: o "mais N" precisa caber entre eles
        espaco = max(LACUNAS_NO_CARTAO - len(avisos), 2)
        listados = len(conferencia.divergencias) if len(conferencia.divergencias) <= espaco else espaco - 1
        avisos += [f"Chamado #{numero}: {texto}" for numero, texto in conferencia.divergencias[:listados]]
        resto = len(conferencia.divergencias) - listados
        if resto > 0:
            avisos.append(f"Mais {_plural(resto, 'chamado aberto não bate', 'chamados abertos não batem')} entre o "
                          "painel e a API do Service Desk")
        texto = (f"Abertos conferidos com a API do Service Desk: "
                 f"{_plural(conferencia.batem, 'bate', 'batem')} nas duas origens")
        if conferencia.divergencias:
            texto += f", {_plural(len(conferencia.divergencias), 'diverge', 'divergem')}"
        if conferencia.depois:
            texto += (f" e {_plural(conferencia.depois, 'mudou ou abriu', 'mudaram ou abriram')} depois da base "
                      "do painel (ficam para a próxima exportação)")
        observacoes.append(texto)

    @staticmethod
    def _observar(estado: sqlite3.Row | None, presentes: list[sqlite3.Row], por_categoria: dict[str, dict],
                  guardados: int, observacoes: list[str]) -> None:
        abertos = sum(c["aberto"] for c in presentes)
        desde = min(c["aberto_em"] for c in presentes)
        observacoes.append(f"{_plural(len(presentes), 'chamado', 'chamados')} desde {_mes(desde)}: "
                           f"{_milhar(abertos)} {'aberto' if abertos == 1 else 'abertos'} e "
                           f"{_milhar(len(presentes) - abertos)} encerrados")
        def parte(categoria: str, n: dict) -> str:
            texto = f"{categoria} {_milhar(n['abertos'] + n['encerrados'])}"
            if n["abertos"]:
                texto += f" ({_milhar(n['abertos'])} {'aberto' if n['abertos'] == 1 else 'abertos'})"
            return texto
        partes = [parte(categoria, n) for categoria, n in por_categoria.items()]
        observacoes.append("Chamados por categoria, com os encerrados: " + "; ".join(partes))
        reabertos = [c["reaberturas"] for c in presentes if c["reaberturas"]]
        if reabertos:
            observacoes.append(f"{_plural(len(reabertos), 'chamado reaberto', 'chamados reabertos')} no Service Desk "
                               f"({_plural(sum(reabertos), 'reabertura', 'reaberturas')})")
        if guardados:
            observacoes.append(f"{_plural(guardados, 'chamado guardado', 'chamados guardados')} de leituras "
                               f"anteriores {'não aparece' if guardados == 1 else 'não aparecem'} mais no painel")
        if estado is not None and estado["base_em"]:
            exportado = f" (exportado em {_dia(estado['exportado_em'])})" if estado["exportado_em"] else ""
            observacoes.append(f"Base do painel: até {_dia(estado['base_em'])}{exportado}")

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """A leitura da tabela de detalhe do painel e os números do histórico. Os chamados não são listados aqui:
        o histórico aparece no detalhe do problema que vem de chamados."""
        estado = conn.execute("SELECT * FROM chamado_historico_painel WHERE id = 1").fetchone()
        item = secoes.leitura_do_painel(
            conn, "detalhe", "Tabela de detalhe dos chamados", estado,
            periodo=f"até {_dia(estado['base_em'])}" if estado is not None and estado["base_em"] else None,
            ignoradas=estado["ignoradas"] if estado is not None else None,
            total_painel=estado["total_painel"] if estado is not None else None)
        presentes, abertos, reabertos = conn.execute(
            "SELECT count(*), coalesce(sum(aberto), 0), coalesce(sum(reaberturas > 0), 0) FROM chamado_historico "
            "WHERE presente = 1").fetchone()
        (guardados,) = conn.execute("SELECT count(*) FROM chamado_historico WHERE presente = 0").fetchone()
        colunas = [c for c in secoes.COLUNAS_LEITURA if c["campo"] not in ("aba", "nao_entendidas")]
        colunas[3:3] = [
            secoes.coluna("ignoradas", "Ignoradas", "numero", "Sem número de chamado ou data de solicitação"),
            secoes.coluna("total_painel", "Total no painel", "numero", "Chamados que o painel conta nos agregados"),
        ]
        return secoes.visao_de_leituras(
            [item], rotulo_item="Leitura", colunas=colunas,
            indicadores=[
                secoes.indicador("Chamados no histórico", presentes,
                                 f"{_milhar(abertos)} abertos, {_milhar(presentes - abertos)} encerrados"),
                secoes.indicador("Reabertos", reabertos),
                secoes.indicador("Fora do painel", guardados, "guardados de leituras anteriores"),
            ])

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        return secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)


def _por_categoria(chamados: list[sqlite3.Row]) -> dict[str, dict]:
    """{categoria: {abertos, encerrados}}, da categoria com mais chamados para a com menos."""
    abertos = Counter(c["categoria"] or "sem categoria" for c in chamados if c["aberto"])
    encerrados = Counter(c["categoria"] or "sem categoria" for c in chamados if not c["aberto"])
    total = abertos + encerrados
    return {categoria: {"abertos": abertos[categoria], "encerrados": encerrados[categoria]}
            for categoria, _ in sorted(total.items(), key=lambda item: (-item[1], item[0]))}


# --- detalhe do problema ------------------------------------------------------------

def _instante(dia: str) -> str:
    return f"{dia}{INICIO_DO_DIA}"


def completar_problema(conn: sqlite3.Connection, detalhe: dict, agora: datetime | None = None) -> None:
    """Junta ao detalhe do problema (de `detalhar_problema`) o histórico dos chamados dele, quando ele tem incidentes
    com a referência `chamado:<n>` e o histórico já foi lido. Não muda nada no banco.

    - `historico_chamados`: os chamados do problema (do painel ou, se ainda não estão nele, da API), as reaberturas
      deles no Service Desk e, por categoria, a contagem com os encerrados antigos e os chamados encerrados antes do
      primeiro chamado do problema (os anteriores);
    - na linha do tempo: o encerramento de cada chamado do problema no Service Desk e um resumo dos anteriores de
      cada categoria. Os eventos de dia levam `dia` (aaaa-mm-dd) além do `em`, que só ordena.

    A categoria é contexto, não reincidência do mesmo problema: ela é larga (todos os problemas do FVP caem numa só).
    """
    problema = detalhe["problema"]
    if problema.get("exemplo"):
        return
    numeros = sorted({int(n) for (referencia,) in conn.execute(
        "SELECT DISTINCT referencia FROM incidente WHERE problema_id = ? AND referencia LIKE 'chamado:%'",
        (problema["id"],)) if (n := referencia.removeprefix("chamado:")).isdigit()})
    if not numeros:
        return
    historico = {linha["numero"]: linha for linha in conn.execute(
        "SELECT numero, categoria, subcategoria, terceiro_nivel, aberto_em, encerrado_em, situacao, aberto, "
        "reaberturas, titulo FROM chamado_historico")}
    if not historico:
        return
    marcas = ",".join("?" * len(numeros))
    api = {linha["id"]: linha for linha in conn.execute(
        f"SELECT id, titulo, categoria, subcategoria, terceiro_nivel, aberto_em, encerrado_em, status FROM chamado "
        f"WHERE id IN ({marcas})", numeros)}
    chamados = []
    for numero in numeros:
        if (h := historico.get(numero)) is not None:
            chamados.append({"numero": numero, "rota": rota_da_categoria(h), "aberto_em": h["aberto_em"],
                             "encerrado_em": h["encerrado_em"], "situacao": h["situacao"], "aberto": bool(h["aberto"]),
                             "reaberturas": h["reaberturas"], "titulo": h["titulo"] or (api[numero]["titulo"]
                                                                          if numero in api else None),
                             "no_painel": True})
        elif (a := api.get(numero)) is not None:
            chamados.append({"numero": numero, "rota": rota_da_categoria(a), "aberto_em": (a["aberto_em"] or "")[:10]
                             or None, "encerrado_em": (a["encerrado_em"] or "")[:10] or None, "situacao": a["status"],
                             "aberto": chamado_aberto(a["encerrado_em"], a["status"]), "reaberturas": 0,
                             "titulo": a["titulo"], "no_painel": False})
    if not chamados:
        return
    proprios = {c["numero"] for c in chamados}
    inicio = min([c["aberto_em"] for c in chamados if c["aberto_em"]] + [problema["criado_em"][:10]])
    recentes_desde = ((agora or datetime.now(UTC)).date() - timedelta(days=DIAS_RECENTES)).isoformat()
    categorias = []
    for rota in sorted({c["rota"] for c in chamados}):
        da_rota = [h for h in historico.values() if rota_da_categoria(h) == rota]
        anteriores = [h for h in da_rota if h["numero"] not in proprios and h["encerrado_em"]
                      and h["encerrado_em"] < inicio]
        categorias.append({
            "rota": rota, "total": len(da_rota), "abertos": sum(h["aberto"] for h in da_rota),
            "encerrados": sum(not h["aberto"] for h in da_rota),
            "recentes": sum(h["aberto_em"] >= recentes_desde for h in da_rota),
            "desde": min((h["aberto_em"] for h in da_rota), default=None),
            "anteriores": len(anteriores),
            "ultimo_anterior_em": max((h["encerrado_em"] for h in anteriores), default=None),
        })
    detalhe["historico_chamados"] = {
        "chamados": chamados, "categorias": categorias, "inicio": inicio, "dias_recentes": DIAS_RECENTES,
        "reabertos": sum(1 for c in chamados if c["reaberturas"]),
        "reaberturas": sum(c["reaberturas"] for c in chamados),
    }
    linha = detalhe["linha_do_tempo"]
    for c in chamados:
        if c["no_painel"] and c["encerrado_em"]:
            linha.append({"tipo": "chamado_encerrado", "em": _instante(c["encerrado_em"]), "dia": c["encerrado_em"],
                          "chamado": {k: c[k] for k in ("numero", "titulo", "rota", "aberto_em", "situacao",
                                                         "reaberturas")}})
    for categoria in categorias:
        if categoria["anteriores"]:
            linha.append({"tipo": "chamados_anteriores", "em": _instante(categoria["ultimo_anterior_em"]),
                          "dia": categoria["ultimo_anterior_em"], "rota": categoria["rota"],
                          "anteriores": categoria["anteriores"], "desde": categoria["desde"], "inicio": inicio})
    linha.sort(key=lambda evento: evento["em"])
