"""Coletor do veredito do Manual de Monitoramento (#31), pelo painel "Painel Consolidador Métricas Regulatórias",
e da prévia do mês corrente (#35), pelo painel "Monitoramento Preventivo" e, nos itens 2.1 (#36), pelas safras do
painel "[BSC] Resiliência de APIs" e, nos itens 2.6.2 (#39), pela taxa de conversão semanal do "[BSC] Produtos".

Lê do que a #11 já exportou, sem rede, dois visuais da aba Visão Geral do Painel Consolidador, achados pelas colunas:
1. `veredito`: a situação (C ou NC) de cada item do manual por mês, do conglomerado configurado, com os itens
   avaliados, conformes e não conformes. O rótulo do item traz o código e o nome ("2.3 · Atendimento de Tickets").
   Vai para `veredito_mensal`, e o item, para `item_manual`.
2. `situacao`: a situação de hoje de cada item, com o escopo e a cadeira. Completa `item_manual` e é conferida com
   o último mês do veredito.

E, do painel Monitoramento Preventivo, `previa`: a tabela com um chamado por linha. Nenhum painel traz o veredito do
mês em andamento, então o Sentinela aplica a regra do Manual de Monitoramento (IN BCB 706) ao que já coleta e grava a
prévia em `previa_item`: o 2.3, o 2.2 II e o 2.6.1 pelos chamados, o 2.4 pelos reportes diários da PCM; os outros
itens ficam sem prévia, com o motivo. A mesma regra, aplicada aos meses que já têm o veredito, confere a prévia. A
prévia não gera incidente.

E, do painel [BSC] Resiliência de APIs, `resiliencia`: a safra fechada (a exportação de sempre) e a corrente (a que o
QuickSight exporta de novo com o valor mais novo do controle Referência). Por safra, o status que o painel calcula
por API ou instituição dá a prévia do 2.1 I (tempo de resposta), do 2.1 II (disponibilidade) e do 2.1 III (HTTP 529); a
safra fechada confere a regra com o veredito do mês dela.

E, do painel [BSC] Produtos, `conversao`: a safra corrente da aba Taxa de Conversão, que o QuickSight exporta de novo
para cada valor do controle Item Monitorado (#39). A taxa semanal de cada item, ponderada pelas solicitações válidas,
dá a taxa do mês, que vai contra a taxa de tolerância do painel: a prévia do 2.6.2 I, II e III. Os meses da safra com
todas as semanas conferem a regra com o veredito.

A fonte não gera incidente (#32): devolve sinais de risco (`SinalRisco`), um por item e condição, e o retrato dos
sinais resolve os riscos que sumiram. O `veredito` é o item não conforme no último mês oficial. A `previa` junta,
por item, as prévias não conformes ou em atenção dos meses depois do último veredito e, no 2.5, o IQD do Dream Bank abaixo
da meta num desses meses: vale a pior gravidade (no empate, o mês mais antigo; no empate entre a prévia e o IQD no
mesmo mês, o título da prévia), a descrição traz a conta de cada mês e as referências são a união (os chamados
abertos do recorte do item com o prazo vencido ou a vencer em até `dias_atencao` dias úteis, os dias do mês com rota
abaixo da meta na PCM e o mês do IQD). Sem o veredito ou a tabela de chamados lidos, não há retrato e os riscos ficam
como estavam. Roda no grupo do Service Desk, depois do IQD e da PCM, com quem confere os itens que as duas medem: o
2.5 com o IQD e o 2.4 com os reportes à PCM.

Ficam de fora os agregados da Visão Geral (percentual de instituições conformes, evolução e distribuição, que
repetem o veredito) e a aba Visão Instituição, que sai vazia: depende de um parâmetro escolhido na tela.
"""

from __future__ import annotations

import calendar
import csv
import json
import logging
import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.iqd.coletor import CATEGORIAS_TICKETS, ParametrosIqd, mes_br, mes_iso, mes_menos
from sentinela.manual.conformidade import gravar_mes_resiliencia, ler_mes_resiliencia
from sentinela.nucleo import SinalRisco
from sentinela.pcm.coletor import ParametrosPcm
from sentinela.quicksight.leitura import (
    ErroPainel,
    VisualCsv,
    achar_visual,
    dashboard_por_nome,
    data_iso,
    inteiro,
    iterar_linhas,
    ler_linhas,
    numero,
    pct,
    safra_do_dashboard,
    visuais_da_safra,
    visuais_exportados,
)
from sentinela.service_desk.coletor import chamado_aberto, na_categoria, normalizar_categoria
from sentinela.service_desk.mqd_fvp import GRUPO, TAMANHO_DESCRICAO, _milhar, limpar

log = logging.getLogger(__name__)

EXEMPLOS_LISTADOS = 3
MESES_TELA = 6              # meses da matriz da visão executiva
METAS_PCM = {"d1": ParametrosPcm.model_fields["meta_d1"].default,
             "d7": ParametrosPcm.model_fields["meta_d7"].default}   # o coletores.py troca pela meta da PCM


@dataclass(frozen=True)
class Indicador:
    codigo: str
    rotulo: str


INDICADORES = (
    Indicador("veredito", "veredito mensal por item"),
    Indicador("situacao", "situação atual de cada item"),
    Indicador("previa", "chamados da prévia do mês"),
    Indicador("resiliencia", "safras do [BSC] Resiliência de APIs"),
    Indicador("conversao", "taxa de conversão semanal do [BSC] Produtos"),
)

COLUNAS_MES = ("mês", "mes_ref", "mês de referência")
COLUNAS_SITUACAO_MENSAL = ("situação", "% conformidade")   # o painel chama a situação de "% Conformidade"
COLUNAS_SITUACAO_ATUAL = ("status_txt (custom)", "status_txt", "status", "situação")
COLUNAS_VEREDITO = ("conglomerado", COLUNAS_MES, "item_label", COLUNAS_SITUACAO_MENSAL)
COLUNAS_ATUAL = ("conglomerado", "escopo", "item", COLUNAS_SITUACAO_ATUAL)

ROMANOS = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10}
_ROTULO = re.compile(r"\s*(\d+(?:\.\d+)*(?:\s+[IVX]+(?!\w))?)\s*(?:[·•|:–—-]\s*)?(.*)", re.IGNORECASE)


# --- textos e códigos -----------------------------------------------------------

def _plural(n: int, singular: str, plural: str) -> str:
    return f"{_milhar(n)} {singular if n == 1 else plural}"


def _normal(texto: str | None) -> str:
    return " ".join((texto or "").casefold().split())


def codigo_item(texto: str | None) -> str | None:
    """'2.6.2  iii' vira '2.6.2 III'; texto sem código vira None."""
    achado = _ROTULO.fullmatch(texto or "")
    if achado is None or achado.group(2).strip():
        return None
    return _codigo(achado.group(1))


def _codigo(bruto: str) -> str:
    numeros, _, romano = " ".join(bruto.split()).partition(" ")
    return f"{numeros} {romano.upper()}" if romano else numeros


def rotulo_item(texto: str | None) -> tuple[str, str | None] | None:
    """'2.3 · Atendimento de Tickets' vira ('2.3', 'Atendimento de Tickets'); sem código, None."""
    achado = _ROTULO.fullmatch(texto or "")
    if achado is None:
        return None
    nome = " ".join(achado.group(2).split())
    return _codigo(achado.group(1)), nome or None


def ordem_item(codigo: str) -> tuple:
    """A ordem do manual: 2.1 I, 2.1 II, ..., 2.6.1, 2.6.2 I."""
    numeros, _, romano = codigo.partition(" ")
    return (tuple(int(p) if p.isdigit() else 0 for p in numeros.split(".")), ROMANOS.get(romano, 0), codigo)


def situacao(texto: str | None) -> str | None:
    """'C' ou 'conforme' é C; 'NC' ou 'não conforme' é NC; outro texto, None."""
    normal = _normal(texto)
    if normal in ("c", "conforme"):
        return "C"
    if normal in ("nc", "não conforme", "nao conforme"):
        return "NC"
    return None


def _texto_situacao(valor: str) -> str:
    return "conforme" if valor == "C" else "não conforme"


def _primeira(colunas: tuple[str, ...], opcoes: tuple[str, ...]) -> str:
    return next(c for c in opcoes if c in colunas)


# --- leitura dos visuais --------------------------------------------------------

@dataclass(frozen=True)
class LinhaVeredito:
    mes: str
    item: str
    nome: str | None
    conglomerado: str
    situacao: str
    avaliados: int | None
    conformes: int | None
    nao_conformes: int | None


@dataclass(frozen=True)
class LinhaSituacao:
    item: str
    escopo: str | None
    cadeira: str | None
    conglomerado: str
    situacao: str


@dataclass
class LeituraVisual:
    visual: VisualCsv
    linhas: list = field(default_factory=list)
    nao_entendidas: int = 0

    def periodo(self) -> tuple[str | None, str | None]:
        meses = sorted(linha.mes for linha in self.linhas if getattr(linha, "mes", None))
        return (meses[0], meses[-1]) if meses else (None, None)


def _do_conglomerado(linhas: list[dict[str, str]], conglomerado: str, onde: str) -> list[dict[str, str]]:
    alvo = _normal(conglomerado)
    escolhidas = [linha for linha in linhas if _normal(linha.get("conglomerado")) == alvo]
    if linhas and not escolhidas:
        raise ErroPainel(f'o conglomerado "{conglomerado}" não aparece {onde}')
    return escolhidas


def ler_veredito(visuais: list[VisualCsv], conglomerado: str) -> LeituraVisual:
    """A situação de cada item por mês. Sem a situação num texto conhecido, decidem os itens não conformes."""
    visual = achar_visual(visuais, COLUNAS_VEREDITO, preferidas=("itens avaliados", "itens não conformes"))
    if visual is None:
        raise ErroPainel("o painel não tem o visual do veredito mensal por item do manual")
    coluna_mes = _primeira(visual.colunas, COLUNAS_MES)
    coluna_situacao = _primeira(visual.colunas, COLUNAS_SITUACAO_MENSAL)
    leitura, linhas = LeituraVisual(visual), {}
    for linha in _do_conglomerado(ler_linhas(visual.arquivo), conglomerado, "no veredito mensal"):
        mes, rotulo = mes_iso(linha.get(coluna_mes)), rotulo_item(linha.get("item_label"))
        avaliados, nao_conformes = inteiro(linha.get("itens avaliados")), inteiro(linha.get("itens não conformes"))
        valor = situacao(linha.get(coluna_situacao))
        if valor is None and avaliados and nao_conformes is not None:
            valor = "NC" if nao_conformes else "C"
        if not mes or rotulo is None or valor is None:
            leitura.nao_entendidas += 1
            continue
        linhas[(rotulo[0], mes)] = LinhaVeredito(mes, rotulo[0], rotulo[1], linha["conglomerado"], valor, avaliados,
                                                 inteiro(linha.get("itens conformes")), nao_conformes)
    leitura.linhas = list(linhas.values())
    return leitura


def ler_situacao(visuais: list[VisualCsv], conglomerado: str) -> LeituraVisual:
    """A situação de hoje de cada item, com o escopo e a cadeira."""
    visual = achar_visual(visuais, COLUNAS_ATUAL, sem=("item_label",))
    if visual is None:
        raise ErroPainel("o painel não tem o visual da situação atual de cada item, com o escopo")
    coluna_situacao = _primeira(visual.colunas, COLUNAS_SITUACAO_ATUAL)
    leitura, linhas = LeituraVisual(visual), {}
    for linha in _do_conglomerado(ler_linhas(visual.arquivo), conglomerado, "na situação atual dos itens"):
        item, valor = codigo_item(linha.get("item")), situacao(linha.get(coluna_situacao))
        if item is None or valor is None:
            leitura.nao_entendidas += 1
            continue
        linhas[item] = LinhaSituacao(item, linha.get("escopo") or None, linha.get("cadeira") or None,
                                     linha["conglomerado"], valor)
    leitura.linhas = list(linhas.values())
    return leitura


# --- prévia do mês (#35) --------------------------------------------------------

ITEM_CHAMADOS, ITEM_FVP, ITEM_UX = "2.3", "2.2 II", "2.6.1"
SUBCATEGORIAS_FVP = ("ferramenta de validação em produção", "correções necessárias em apis")
COLUNAS_CHAMADOS = ("nr. ticket", "sla estimado", "atraso", "prazo de sla", "data de encerramento", "categoria",
                    "subcategoria")
COLUNA_RESTANTE = "tempo restante até prazo de sla (dias úteis)"
COLUNA_RESTANTE_DOBRO = "tempo restante até dobro prazo de sla (dias úteis)"
BASE_PCM = "reportes diários da PCM"
SEM_REGRA = "Ainda não há regra de prévia para este item"


@dataclass(frozen=True)
class Chamado:
    """Um chamado da tabela do painel, só com o que a regra usa: nada que identifique o chamado é guardado."""

    prazo: str                    # aaaa-mm-dd
    encerrado: str | None         # aaaa-mm-dd; None no aberto
    fora: bool                    # fora do SLA
    dobro: bool                   # acima do dobro do prazo
    restante: int | None          # dias úteis até o prazo, no dia da exportação
    restante_dobro: int | None    # dias úteis até o dobro do prazo
    categoria: str
    subcategoria: str

    @property
    def mes(self) -> str:
        return self.prazo[:7]

    def do_mes(self, mes: str) -> bool:
        """O chamado conta no mês do prazo e, depois do prazo, em cada mês em que seguiu aberto."""
        return self.mes == mes or (self.mes < mes and (self.encerrado is None or self.encerrado[:7] >= mes))


@dataclass(frozen=True)
class RegraChamados:
    item: str
    recorte: str | None                   # o nome do recorte dos chamados; None é todos
    filtro: Callable[[Chamado], bool]
    com_meta: bool        # 2.3: `meta_chamados` dentro do SLA e nenhum acima do dobro; os outros: nenhum fora do SLA


REGRAS_CHAMADOS = (
    RegraChamados(ITEM_CHAMADOS, None, lambda chamado: True, True),
    RegraChamados(ITEM_FVP, "FVP e correções de APIs", lambda chamado: chamado.categoria == "conformidade"
                  and chamado.subcategoria in SUBCATEGORIAS_FVP, False),
    RegraChamados(ITEM_UX, "Jornada UX", lambda chamado: chamado.subcategoria == "jornada ux", False),
)


@dataclass(frozen=True)
class Previa:
    item: str
    mes: str
    situacao: str                 # C, NC, atencao ou sem
    motivo: str
    base: str | None = None
    ate: str | None = None        # aaaa-mm-dd: até onde vai o dado
    chamados: int | None = None
    fora: int | None = None
    dobro: int | None = None
    vencendo: int | None = None


def _dia_br(data: str) -> str:
    return f"{data[8:10]}/{data[5:7]}"


def dias_uteis_ate(hoje: date, prazo: date) -> int:
    """Dias úteis (segunda a sexta, sem feriados) depois de hoje, até o prazo inclusive; 0 se o prazo não é futuro."""
    return sum(1 for n in range(1, (prazo - hoje).days + 1) if (hoje + timedelta(days=n)).weekday() < 5)


def _dias_uteis(dias: int) -> str:
    return _plural(dias, "dia útil", "dias úteis")


def ler_chamados(visuais: list[VisualCsv]) -> LeituraVisual:
    """A tabela com um chamado por linha. Entre as que têm as colunas, vale a de mais linhas: as outras são
    recortes dela (os abertos, os acima do dobro)."""
    candidatos = [visual for visual in visuais if all(coluna in visual.colunas for coluna in COLUNAS_CHAMADOS)]
    if not candidatos:
        raise ErroPainel("o painel não tem a tabela de chamados com o prazo do SLA")
    visual, linhas = max(((visual, ler_linhas(visual.arquivo)) for visual in candidatos), key=lambda par: len(par[1]))
    leitura = LeituraVisual(visual)
    for linha in linhas:
        sla, prazo = _normal(linha.get("sla estimado")), data_iso(linha.get("prazo de sla"))
        encerrado = data_iso(linha.get("data de encerramento")) if sla.startswith("encerrado") else None
        if not sla or prazo is None or (sla.startswith("encerrado") and encerrado is None):
            leitura.nao_entendidas += 1
            continue
        leitura.linhas.append(Chamado(
            prazo=prazo, encerrado=encerrado, fora="fora" in sla,
            dobro=_normal(linha.get("atraso")).startswith("superior"),
            restante=inteiro(linha.get(COLUNA_RESTANTE)), restante_dobro=inteiro(linha.get(COLUNA_RESTANTE_DOBRO)),
            categoria=_normal(linha.get("categoria")), subcategoria=_normal(linha.get("subcategoria"))))
    return leitura


def regra_chamados(regra: RegraChamados, mes: str, chamados: list[Chamado], *, meta: float, dias_atencao: int,
                   em_curso: bool, base: str | None = None, ate: str | None = None) -> Previa:
    """A regra do item num mês. Só o mês `em_curso` (que o dado ainda não fechou) fica em atenção: conforme até
    agora, mas com aberto que pode virar o item."""
    do_mes = [chamado for chamado in chamados if regra.filtro(chamado) and chamado.do_mes(mes)]
    recorte = f" de {regra.recorte}" if regra.recorte else ""
    if not do_mes:
        return Previa(regra.item, mes, "sem", f"Nenhum chamado{recorte} no mês" + (" até agora" if em_curso else ""),
                      base, ate, 0, 0, 0, 0)
    total, fora, dobro = len(do_mes), sum(c.fora for c in do_mes), sum(c.dobro for c in do_mes)
    abertos = [chamado for chamado in do_mes if chamado.encerrado is None] if em_curso else []
    vencendo = sum(not c.fora and c.restante is not None and c.restante <= dias_atencao for c in abertos)
    contagens = {"base": base, "ate": ate, "chamados": total, "fora": fora, "dobro": dobro, "vencendo": vencendo}
    if not regra.com_meta:
        if fora:
            return Previa(regra.item, mes, "NC", f"{_milhar(fora)} de {_plural(total, 'chamado', 'chamados')}{recorte} "
                          "fora do SLA", **contagens)
        texto = f"{_plural(total, 'chamado', 'chamados')}{recorte}, nenhum fora do SLA"
        if vencendo:
            texto += (f"; {_plural(vencendo, 'aberto vence', 'abertos vencem')} em até "
                      f"{_dias_uteis(dias_atencao)}")
        return Previa(regra.item, mes, "atencao" if vencendo else "C", texto, **contagens)
    dentro = total - fora
    na_meta = dentro / total >= meta
    texto = (f"{_milhar(dentro)} de {_plural(total, 'chamado', 'chamados')} dentro do SLA "
             f"({pct(100 * dentro / total)}), "
             f"{'na meta' if na_meta else 'abaixo da meta'} de {pct(100 * meta)}; "
             + (f"{_plural(dobro, 'passou', 'passaram')} do dobro do prazo" if dobro else
                "nenhum passou do dobro do prazo"))
    if not na_meta or dobro:
        return Previa(regra.item, mes, "NC", texto, **contagens)
    riscos = []
    if vencendo and (dentro - vencendo) / total < meta:
        riscos.append(f"{_plural(vencendo, 'aberto vence', 'abertos vencem')} em até {_dias_uteis(dias_atencao)} e "
                      f"{'pode' if vencendo == 1 else 'podem'} deixar o item abaixo da meta")
    perto = sum(c.fora and not c.dobro and c.restante_dobro is not None and c.restante_dobro <= dias_atencao
                for c in abertos)
    if perto:
        riscos.append(f"{_plural(perto, 'aberto fora do SLA chega', 'abertos fora do SLA chegam')} ao dobro do prazo "
                      f"em até {_dias_uteis(dias_atencao)}")
    return Previa(regra.item, mes, "atencao" if riscos else "C", "; ".join([texto, *riscos]), **contagens)


def _prazo_pcm(indicador: str) -> str:
    return f"D+{indicador[1:]}" if indicador[:1] == "d" else indicador


def regra_pcm(item: str, mes: str, reportes: list[sqlite3.Row], metas: dict[str, float]) -> Previa:
    """O item dos reportes pela PCM, como na conferência da #31: um dia e rota abaixo da meta, em qualquer prazo, é
    não conforme."""
    ultimos: dict[str, str] = {}
    abaixo = 0
    for reporte in reportes:
        if reporte["data"][:7] != mes:
            continue
        ultimos[reporte["indicador"]] = max(ultimos.get(reporte["indicador"], ""), reporte["data"])
        meta = metas.get(reporte["indicador"])
        if meta is not None and reporte["percentual"] is not None and reporte["percentual"] < meta:
            abaixo += 1
    if not ultimos:
        return Previa(item, mes, "sem", "A PCM ainda não tem reporte do mês", BASE_PCM)
    metas_texto = ", ".join(f"{_prazo_pcm(indicador)} {pct(meta)}" for indicador, meta in sorted(metas.items()))
    cobertura = ", ".join(f"{_prazo_pcm(indicador)} até {_dia_br(data)}" for indicador, data in sorted(ultimos.items()))
    if abaixo:
        texto = f"{_plural(abaixo, 'dia e rota', 'dias e rotas')} abaixo da meta ({metas_texto})"
    else:
        texto = f"Nenhum dia e rota abaixo da meta ({metas_texto})"
    return Previa(item, mes, "NC" if abaixo else "C", f"{texto}; reportes: {cobertura}", BASE_PCM,
                  max(ultimos.values()))


def meses_da_previa(atual: str, ultimo_oficial: str | None) -> list[str]:
    """O mês corrente e, enquanto o veredito oficial dele não sai, o anterior."""
    anterior = mes_menos(atual, 1)
    return [anterior, atual] if ultimo_oficial is not None and ultimo_oficial < anterior else [atual]


# --- prévia dos itens 2.1 pelo [BSC] Resiliência de APIs (#36) -------------------

ITEM_TEMPO, ITEM_DISPONIBILIDADE, ITEM_SOBRECARGA = "2.1 I", "2.1 II", "2.1 III"
ITENS_RESILIENCIA = (ITEM_TEMPO, ITEM_DISPONIBILIDADE, ITEM_SOBRECARGA)
COLUNA_NC = "apis não conformes"
COLUNAS_INSTITUICAO = ("instituição", "_visaoinstituicao", "instituicao")
COLUNAS_TEMPO = ("endpoint", COLUNA_NC, "dias fora do sla - 100%", "dias fora do sla - 120%")
COLUNAS_DISPONIBILIDADE = ("endpoint", COLUNA_NC, "dias fora do sla - diária", "dias fora do sla - longa",
                           ("disponiblidade", "disponibilidade"))     # o painel escreve "Disponiblidade"
COLUNAS_SOBRECARGA = ("sobrecarga", "dias fora do sla - 0,5%", "dias fora do sla - 5%", "status")
COLUNA_PUBLICACAO = "dados publicados em:"
# Os limiares de disponibilidade, se o CSV não trouxer: diário de 95% e longo de 99,5% (Manual de APIs).
LIMIAR_DIARIO = (("_disponibilidade_curta_limiar_heavy (custom)", "limiar disp. diária"), 0.95)
LIMIAR_LONGO = (("_disponibilidade_longa_limiar_heavy (custom)", "limiar disp. longa"), 0.995)


@dataclass(frozen=True)
class SafraResiliencia:
    """Uma safra do painel lida: o mês, até onde vai o dado e a prévia de cada item 2.1."""
    visual: VisualCsv             # a tabela por API do tempo de resposta (ou a primeira achada)
    mes: str
    ate: str                      # aaaa-mm-dd: o último dia com dado
    publicada_em: str | None      # aaaa-mm-dd: "Dados Publicados em"
    previas: tuple[Previa, ...]


def _contar(linhas: list[dict[str, str]], coluna: str) -> int:
    return sum(1 for linha in linhas if (inteiro(linha.get(coluna)) or 0) > 0)


def _instituicoes(linhas: list[dict[str, str]]) -> int | None:
    """Quantas instituições a tabela traz (o nome não sai daqui)."""
    coluna = next((c for c in COLUNAS_INSTITUICAO if linhas and c in linhas[0]), None)
    return len({linha[coluna] for linha in linhas}) if coluna else None


def _em_instituicoes(nc: list[dict[str, str]]) -> str:
    instituicoes = _instituicoes(nc)
    return f" em {_plural(instituicoes, 'instituição', 'instituições')}" if instituicoes and instituicoes > 1 else ""


def _nao_conforme(linha: dict[str, str]) -> bool:
    status = next((valor for coluna, valor in linha.items() if coluna.startswith("status")), None)
    return (inteiro(linha.get(COLUNA_NC)) or 0) > 0 or situacao(status) == "NC"


def regra_tempo(linhas: list[dict[str, str]], mes: str, *, em_curso: bool, base: str | None = None,
                ate: str | None = None) -> Previa:
    """2.1 I: a API com um dia acima de 120% do SLA de tempo de resposta fica não conforme no painel; acima de 100%,
    ainda conforme. No mês em curso, a API que já passou de 100% num dia pede atenção."""
    if not linhas:
        return Previa(ITEM_TEMPO, mes, "sem", "Nenhuma API com chamadas no mês", base, ate)
    nc = [linha for linha in linhas if _nao_conforme(linha)]
    if nc:
        return Previa(ITEM_TEMPO, mes, "NC", f"{_milhar(len(nc))} de {_plural(len(linhas), 'API', 'APIs')} com algum "
                      f"dia acima de 120% do SLA de tempo de resposta{_em_instituicoes(nc)}", base, ate)
    acima = _contar(linhas, "dias fora do sla - 100%")
    texto = f"{_plural(len(linhas), 'API', 'APIs')}, nenhuma com dia acima de {'120' if acima else '100'}% do SLA de " \
            "tempo de resposta"
    if acima:
        texto += f"; {_plural(acima, 'passou', 'passaram')} de 100% em algum dia"
    return Previa(ITEM_TEMPO, mes, "atencao" if acima and em_curso else "C", texto, base, ate)


def regra_disponibilidade(linhas: list[dict[str, str]], mes: str, *, em_curso: bool, diario: float, longo: float,
                          margem: float, base: str | None = None, ate: str | None = None) -> Previa:
    """2.1 II: a API com um dia fora do limiar diário ou do longo fica não conforme no painel. No mês em curso, a API
    com a disponibilidade do mês até o limiar longo mais a `margem` pede atenção."""
    if not linhas:
        return Previa(ITEM_DISPONIBILIDADE, mes, "sem", "Nenhuma API com chamadas no mês", base, ate)
    limiares = f"diário de {pct(100 * diario)} e longo de {pct(100 * longo)}"
    nc = [linha for linha in linhas if _nao_conforme(linha)]
    if nc:
        return Previa(ITEM_DISPONIBILIDADE, mes, "NC", f"{_milhar(len(nc))} de {_plural(len(linhas), 'API', 'APIs')} "
                      f"com algum dia fora do limiar de disponibilidade ({limiares}){_em_instituicoes(nc)}", base, ate)
    perto = sum(1 for linha in linhas if (valor := numero(linha.get("disponiblidade") or linha.get("disponibilidade")))
                is not None and valor < longo + margem)
    texto = f"{_plural(len(linhas), 'API', 'APIs')}, nenhuma com dia fora do limiar de disponibilidade ({limiares})"
    if perto:
        texto += f"; {_milhar(perto)} com a disponibilidade do mês abaixo de {pct(100 * (longo + margem))}"
    return Previa(ITEM_DISPONIBILIDADE, mes, "atencao" if perto and em_curso else "C", texto, base, ate)


def regra_sobrecarga(linhas: list[dict[str, str]], mes: str, *, em_curso: bool, base: str | None = None,
                     ate: str | None = None) -> Previa:
    """2.1 III: o status de sobrecarga (HTTP 529) de cada instituição, que o painel calcula pelos dias acima de 0,5%
    e de 5% das chamadas. No mês em curso, um dia acima de 0,5% pede atenção."""
    if not linhas:
        return Previa(ITEM_SOBRECARGA, mes, "sem", "Nenhuma instituição com chamadas no mês", base, ate)
    leve, pesado = (sum(inteiro(linha.get(f"dias fora do sla - {limite}")) or 0 for linha in linhas)
                    for limite in ("0,5%", "5%"))
    nc = [linha for linha in linhas if situacao(linha.get("status")) == "NC"]
    if nc:
        onde = f" em {_milhar(len(nc))} de {_plural(len(linhas), 'instituição', 'instituições')}" if len(linhas) > 1 \
            else ""
        return Previa(ITEM_SOBRECARGA, mes, "NC", f"Não conforme na sobrecarga (HTTP 529){onde}; dias acima de 0,5% "
                      f"das chamadas: {_milhar(leve)}; acima de 5%: {_milhar(pesado)}", base, ate)
    if leve:
        texto = (f"Conforme na sobrecarga (HTTP 529), mas {_plural(leve, 'dia passou', 'dias passaram')} de 0,5% das "
                 "chamadas")
        return Previa(ITEM_SOBRECARGA, mes, "atencao" if em_curso else "C", texto, base, ate)
    return Previa(ITEM_SOBRECARGA, mes, "C", "Nenhum dia com a sobrecarga (HTTP 529) acima de 0,5% das chamadas",
                  base, ate)


def _limiar(visuais: list[VisualCsv], padrao: tuple[tuple[str, ...], float]) -> float:
    """O limiar que o CSV da aba traz (o maior valor da coluna), arredondado; sem a coluna, o padrão."""
    colunas, valor = padrao
    for visual in visuais:
        coluna = next((c for c in colunas if c in visual.colunas), None)
        if coluna is not None:
            valores = [v for linha in iterar_linhas(visual.arquivo) if (v := numero(linha.get(coluna))) is not None]
            if valores:
                return round(max(valores), 4)
    return valor


def _dias_com_dado(visuais: list[VisualCsv]) -> list[str]:
    """Os dias com dado nas abas: a coluna safra dos gráficos diários e, sem ela, a coluna dia. A linha conta se
    alguma coluna que não é limiar tem número."""
    for coluna in ("safra", "dia"):
        dias: set[str] = set()
        for visual in visuais:
            if coluna not in visual.colunas:
                continue
            medidas = [c for c in visual.colunas if c != coluna and "limiar" not in c]
            for linha in iterar_linhas(visual.arquivo):
                dia = data_iso(linha.get(coluna))
                if dia and any(numero(linha.get(c)) is not None for c in medidas):
                    dias.add(dia)
        if dias:
            return sorted(dias)
    return []


def _publicada_em(visuais: list[VisualCsv]) -> str | None:
    """A data de "Dados Publicados em", do primeiro visual que a traz."""
    publicacao = next((visual for visual in visuais if COLUNA_PUBLICACAO in visual.colunas), None)
    if publicacao is None:
        return None
    return next((d for linha in iterar_linhas(publicacao.arquivo) if (d := data_iso(linha.get(COLUNA_PUBLICACAO)))),
                None)


def _em_curso(safra: SafraResiliencia) -> bool:
    """A safra cujo dado não chega ao último dia do mês é a prévia."""
    ano, mes = int(safra.mes[:4]), int(safra.mes[5:7])
    return safra.ate < f"{safra.mes}-{calendar.monthrange(ano, mes)[1]:02d}"


def guardar_safras(conn: sqlite3.Connection, safras: list[tuple[SafraResiliencia | None, list[VisualCsv]]],
                   momento: str) -> list[str]:
    """#57: guarda o mês de cada safra lida (a fechada e, se for de um mês depois dela, a corrente) no histórico da
    tela Conformidade. Devolve os meses gravados."""
    fechada = safras[0][0]
    gravados = []
    for safra, visuais in safras:
        if safra is None or (fechada is not None and safra is not fechada and safra.mes <= fechada.mes):
            continue
        mes = ler_mes_resiliencia(visuais, mes=safra.mes, ate=safra.ate, publicada_em=safra.publicada_em,
                                  em_curso=_em_curso(safra))
        if mes is not None and gravar_mes_resiliencia(conn, mes, momento):
            gravados.append(mes.mes)
    return gravados


def historico_inicial_resiliencia(conn: sqlite3.Connection, pasta: Path, nome: str, margem: float,
                                  momento: str) -> list[str]:
    """#57: com o histórico vazio (o banco de antes da tela Conformidade), guarda as safras dos CSVs já exportados,
    sem rede e sem esperar a próxima leitura do veredito. Uma safra que não dá para ler fica para o veredito."""
    if conn.execute("SELECT 1 FROM resiliencia_mes LIMIT 1").fetchone() is not None:
        return []
    painel = dashboard_por_nome(conn, nome)
    if painel is None:
        return []
    lidas: list[tuple[SafraResiliencia | None, list[VisualCsv]]] = []
    for visuais in (visuais_exportados(conn, pasta, painel["id"]), visuais_da_safra(conn, pasta, painel["id"])):
        try:
            lidas.append((ler_resiliencia(visuais, nome, margem=margem) if visuais else None, visuais))
        except (ErroPainel, OSError, UnicodeDecodeError, csv.Error):
            lidas.append((None, visuais))
    if lidas[0][0] is None:
        return []
    gravados = guardar_safras(conn, lidas, momento)
    conn.commit()
    return gravados


def ler_resiliencia(visuais: list[VisualCsv], nome: str, *, margem: float) -> SafraResiliencia:
    """Uma safra do painel `nome`: as tabelas por API do tempo de resposta e da disponibilidade e a visão geral da
    sobrecarga, achadas pelas colunas, e os dias das abas delas. A base diz "prévia" enquanto o dado não chega ao fim
    do mês. A aba sem a tabela deixa o item sem prévia, com o porquê; sem nenhuma tabela ou sem nenhum dia, a safra
    não dá para ler."""
    tabelas = {ITEM_TEMPO: achar_visual(visuais, COLUNAS_TEMPO),
               ITEM_DISPONIBILIDADE: achar_visual(visuais, COLUNAS_DISPONIBILIDADE),
               ITEM_SOBRECARGA: achar_visual(visuais, COLUNAS_SOBRECARGA, sem=("endpoint",))}
    achadas = [visual for visual in tabelas.values() if visual is not None]
    if not achadas:
        raise ErroPainel("o painel não tem as tabelas de tempo de resposta, disponibilidade e sobrecarga por API")
    abas = {visual.aba for visual in achadas}
    da_aba = [visual for visual in visuais if visual.aba in abas]
    dias = _dias_com_dado(da_aba)
    if not dias:
        raise ErroPainel("as abas de tempo de resposta, disponibilidade e sobrecarga não têm os dias do mês")
    ate = dias[-1]
    mes = ate[:7]
    em_curso = ate < f"{mes}-{calendar.monthrange(int(mes[:4]), int(mes[5:7]))[1]:02d}"
    publicada_em = _publicada_em(da_aba)
    base = f'painel "{nome}", {"prévia" if em_curso else "safra fechada"}'
    if publicada_em:
        base += f" publicada em {_dia_br(publicada_em)}"
    previas = []
    for item, visual in tabelas.items():
        if visual is None:
            previas.append(Previa(item, mes, "sem", "A safra do painel não tem a tabela deste item", base, ate))
            continue
        linhas = ler_linhas(visual.arquivo)
        if item == ITEM_TEMPO:
            previas.append(regra_tempo(linhas, mes, em_curso=em_curso, base=base, ate=ate))
        elif item == ITEM_DISPONIBILIDADE:
            da_tabela = [v for v in da_aba if v.aba == visual.aba]
            previas.append(regra_disponibilidade(
                linhas, mes, em_curso=em_curso, diario=_limiar(da_tabela, LIMIAR_DIARIO),
                longo=_limiar(da_tabela, LIMIAR_LONGO), margem=margem, base=base, ate=ate))
        else:
            previas.append(regra_sobrecarga(linhas, mes, em_curso=em_curso, base=base, ate=ate))
    return SafraResiliencia(tabelas[ITEM_TEMPO] or achadas[0], mes, ate, publicada_em, tuple(previas))


# --- prévia dos itens 2.6.2 pela taxa de conversão do [BSC] Produtos (#39) --------
ITENS_CONVERSAO = ("2.6.2 I", "2.6.2 II", "2.6.2 III")
COLUNA_SEMANA = "semana"
COLUNA_TAXA = "tx. conversão pcm (custom)"
COLUNA_TOP3, COLUNA_TOLERANCIA, COLUNA_DIAGNOSTICO = "top 3 (max)", "tx. tolerância (max)", "tx. diagnóstico (max)"
COLUNA_VALIDAS = "solicitacoes_validas (sum)"
# O mínimo do manual é 80% da média dos 3 maiores (TOP 3), com 3 p.p. de tolerância; abaixo de 60% do mínimo (a taxa de
# diagnóstico), o item 3.2.3 pede a avaliação. O painel traz os três por semana; estes valem se faltar a coluna.
FRACAO_MINIMO, TOLERANCIA_PP, FRACAO_DIAGNOSTICO = 0.8, 0.03, 0.6
# O painel publica a semana uns 3 dias depois da sexta: na exportação, a semana que acabou há mais disso já devia estar.
DIAS_PUBLICACAO_SEMANA = 7


@dataclass(frozen=True)
class SemanaConversao:
    semana: str                   # aaaa-mm-dd: a sexta da semana
    taxa: float                   # fração, como as outras
    tolerancia: float | None
    diagnostico: float | None
    top3: float | None
    validas: float | None         # as solicitações válidas da semana: o peso dela na taxa do mês


@dataclass(frozen=True)
class ConversaoItem:
    """As semanas de um item 2.6.2 na safra do painel."""
    visual: VisualCsv             # o gráfico semanal da taxa
    semanas: tuple[SemanaConversao, ...]
    publicada_em: str | None      # aaaa-mm-dd: "Dados Publicados Em"
    nao_entendidas: int = 0


def sextas_do_mes(mes: str) -> int:
    ano, numero_mes = int(mes[:4]), int(mes[5:7])
    return sum(1 for dia in range(1, calendar.monthrange(ano, numero_mes)[1] + 1)
               if date(ano, numero_mes, dia).weekday() == 4)


def ultima_sexta(dia: date) -> date:
    """A sexta-feira mais recente até o dia, inclusive."""
    return dia - timedelta(days=(dia.weekday() - 4) % 7)


def _data_br(data: str) -> str:
    return f"{_dia_br(data)}/{data[:4]}"


def _pp(fracao: float) -> str:
    return pct(100 * fracao).removesuffix("%") + " p.p."


def regra_conversao(item: str, mes: str, semanas: list[SemanaConversao], *, margem: float,
                    base: str | None = None) -> Previa:
    """2.6.2: a taxa do mês é a média das taxas das semanas cuja sexta cai no mês, ponderada pelas solicitações
    válidas (sem o peso de alguma, a média simples). Conforme se não ficar abaixo da taxa de tolerância do mês, que o
    painel traz (80% do TOP 3 menos 3 p.p.); uma semana abaixo não faz o mês não conforme. No mês em curso (menos
    semanas que sextas), a taxa a menos de `margem` acima da tolerância ou uma semana abaixo dela pedem atenção."""
    do_mes = sorted((semana for semana in semanas if semana.semana[:7] == mes), key=lambda semana: semana.semana)
    if not do_mes:
        return Previa(item, mes, "sem", "Nenhuma semana do mês no painel", base)
    ate = do_mes[-1].semana

    def ultimo(campo: str) -> float | None:
        return next((valor for semana in reversed(do_mes) if (valor := getattr(semana, campo)) is not None), None)

    top3, tolerancia, diagnostico = ultimo("top3"), ultimo("tolerancia"), ultimo("diagnostico")
    if tolerancia is None and top3 is not None:
        tolerancia = FRACAO_MINIMO * top3 - TOLERANCIA_PP
    if tolerancia is None:
        return Previa(item, mes, "sem", "O painel não trouxe a taxa de tolerância do mês", base, ate)
    if diagnostico is None:
        diagnostico = FRACAO_DIAGNOSTICO * (tolerancia + TOLERANCIA_PP)
    ponderada = all(semana.validas for semana in do_mes)
    if ponderada:
        taxa = sum(semana.taxa * semana.validas for semana in do_mes) / sum(semana.validas for semana in do_mes)
    else:
        taxa = sum(semana.taxa for semana in do_mes) / len(do_mes)
    sextas = sextas_do_mes(mes)
    em_curso = len(do_mes) < sextas
    contadas = (f"{_milhar(len(do_mes))} de {_plural(sextas, 'semana', 'semanas')}" if em_curso
                else _plural(len(do_mes), "semana", "semanas"))
    media = "ponderada pelas solicitações válidas" if ponderada else "média simples, sem as solicitações válidas"
    texto = f"Taxa de conversão de {pct(100 * taxa)} em {contadas} do mês ({media})"
    if taxa < tolerancia:
        texto += f", abaixo da tolerância de {pct(100 * tolerancia)}"
        if taxa < diagnostico:
            texto += (f" e da taxa de diagnóstico de {pct(100 * diagnostico)} (60% do mínimo), que pede a avaliação do "
                      "item 3.2.3")
        return Previa(item, mes, "NC", texto, base, ate)
    texto += f", acima da tolerância de {pct(100 * tolerancia)}"
    abaixo = sum(1 for semana in do_mes if semana.taxa < tolerancia)
    perto = taxa - tolerancia < margem
    if perto:
        texto += f" por menos de {_pp(margem)}"
    if abaixo:
        texto += f"; {_plural(abaixo, 'semana ficou', 'semanas ficaram')} abaixo dela"
    return Previa(item, mes, "atencao" if em_curso and (perto or abaixo) else "C", texto, base, ate)


def ler_conversao(visuais: list[VisualCsv]) -> ConversaoItem:
    """As semanas de um item no painel, achadas pelas colunas: o gráfico semanal da taxa e, pelo combo das
    solicitações, o peso de cada semana. A semana ainda sem a taxa fica de fora; sem o gráfico ou sem nenhuma semana
    com a taxa, não dá para ler."""
    grafico = achar_visual(visuais, (COLUNA_SEMANA, COLUNA_TAXA, COLUNA_TOLERANCIA))
    if grafico is None:
        raise ErroPainel("a safra não tem o gráfico semanal da taxa de conversão")
    pesos: dict[str, float] = {}
    combo = achar_visual(visuais, (COLUNA_SEMANA, COLUNA_VALIDAS))
    if combo is not None:
        for linha in iterar_linhas(combo.arquivo):
            semana, validas = data_iso(linha.get(COLUNA_SEMANA)), numero(linha.get(COLUNA_VALIDAS))
            if semana and validas is not None:
                pesos[semana] = validas
    semanas, nao_entendidas = [], 0
    for linha in iterar_linhas(grafico.arquivo):
        semana, taxa = data_iso(linha.get(COLUNA_SEMANA)), numero(linha.get(COLUNA_TAXA))
        if semana is None:
            nao_entendidas += 1
        elif taxa is not None:
            semanas.append(SemanaConversao(semana, taxa, numero(linha.get(COLUNA_TOLERANCIA)),
                                           numero(linha.get(COLUNA_DIAGNOSTICO)), numero(linha.get(COLUNA_TOP3)),
                                           pesos.get(semana)))
    if not semanas:
        raise ErroPainel("o gráfico semanal da taxa de conversão veio sem nenhuma semana")
    return ConversaoItem(grafico, tuple(sorted(semanas, key=lambda semana: semana.semana)), _publicada_em(visuais),
                         nao_entendidas)


@dataclass
class LeituraSafra(LeituraVisual):
    """As prévias lidas das safras de um painel (`linhas`) e, por item, a dos meses que nenhuma cobre (`sem`, com
    `{mes}` no motivo). `incompletos` são os meses que não conferem a regra (sem todas as semanas), e `manter`, os
    itens cuja safra corrente falhou: os riscos de prévia deles ficam como estavam."""
    sem: dict[str, Previa] = field(default_factory=dict)
    incompletos: set[tuple[str, str]] = field(default_factory=set)
    manter: set[str] = field(default_factory=set)


# --- prévia dos itens 2.2 I, III e IV pelo diretório (#37) -----------------------

ITEM_VERSOES, ITEM_MODALIDADES, ITEM_RETIRADA = "2.2 I", "2.2 III", "2.2 IV"
ITENS_DIRETORIO = (ITEM_VERSOES, ITEM_MODALIDADES, ITEM_RETIRADA)
FONTE_DIRETORIO = "diretorio"
SEM_DIRETORIO = "O diretório de participantes ainda não foi coletado"
SEM_TABELA_DIARIA = "A fonte de desconformidades ainda não leu a tabela diária do item"
# Por papel da organização, as APIs que cada marca precisa ter no diretório: um grupo pede uma das famílias dele.
APIS_OBRIGATORIAS = {
    "DADOS": (("consents",), ("resources",), ("customers-business", "customers-personal")),
    "CONTA": (("payments-consents",), ("payments-pix",), ("payments-pix-recurring-payments",),
              ("payments-recurring-consents",), ("enrollments",)),
}


@dataclass(frozen=True)
class VersaoPainel:
    """Uma versão de API que o painel de desconformidades acompanhou no último dia da tabela diária."""
    marca: str
    endpoint: str
    versao: str
    diretorio: str            # C ou NC nesse dia
    producao: str


@dataclass(frozen=True)
class MarcoCertificacao:
    """Um marco de certificação do Dream Bank, pelo Painel Geral de Certificações (#44)."""
    rotulo: str
    data: str                 # aaaa-mm-dd
    situacao: str             # hoje: conforme, nao_conforme ou nao_aplica
    situacao_marco: str | None


@dataclass
class MarcaDiretorio:
    nome: str
    papeis: tuple[str, ...]                                        # os papéis da organização
    familias: set[str] = field(default_factory=set)
    endpoints: dict[str, set[str]] = field(default_factory=dict)  # caminho -> versões


@dataclass
class Diretorio:
    """As marcas do Dream Bank no diretório de participantes, na última coleta (#7)."""
    dia: str                                                       # aaaa-mm-dd
    marcas: dict[str, MarcaDiretorio]                              # nome normalizado -> marca


def caminho_do_endpoint(url: str | None) -> str:
    """O endpoint como o painel escreve: o caminho depois de "/open-banking" (algumas marcas têm um prefixo antes
    dele) ou, sem ele, o caminho da URL."""
    texto = (url or "").strip()
    if "/open-banking/" in texto:
        return "/" + texto.split("/open-banking/", 1)[1].rstrip("/")
    return re.sub(r"^[a-z]+://[^/]+", "", texto, flags=re.IGNORECASE).rstrip("/")


def _versao_numerica(versao: str) -> tuple[int, ...]:
    return tuple(int(numero) for numero in re.findall(r"\d+", versao.split("-")[0]))


def _ultimo_dia(mes: str) -> str:
    return f"{mes}-{calendar.monthrange(int(mes[:4]), int(mes[5:7]))[1]:02d}"


def _exemplos(textos: list[str]) -> str:
    resto = len(textos) - EXEMPLOS_LISTADOS
    return "; ".join(textos[:EXEMPLOS_LISTADOS]) + (f" e mais {_milhar(resto)}" if resto > 0 else "")


def _versao_texto(versao: VersaoPainel) -> str:
    return f"{versao.endpoint} {versao.versao} da marca {versao.marca}"


def _montar(partes: list[str], atencao: list[str], limite: str, nc: bool) -> tuple[str, str]:
    """A situação e o motivo: as partes (a primeira é a conta do diretório), o que pede atenção e o limite da regra."""
    texto = "; ".join(partes)
    if atencao:
        texto += "; atenção: " + "; ".join(atencao)
    return ("NC" if nc else "atencao" if atencao else "C"), f"{texto}. {limite}"


def _ate(diretorio: Diretorio, mes: str) -> str:
    return min(diretorio.dia, _ultimo_dia(mes))


def regra_versoes(mes: str, versoes: list[VersaoPainel], diretorio: Diretorio, marcos: list[MarcoCertificacao], *,
                  dia_painel: str, hoje: str, base: str) -> Previa:
    """2.2 I: cada versão exigida no último dia do painel precisa estar no diretório de hoje, nela ou numa mais nova
    do mesmo endpoint (o caminho traz a major), e nenhuma certificação pode ficar não conforme num marco do mês que
    já passou. A versão que o painel viu fora do Diretório ou de produção nesse dia e a certificação não conforme
    com o marco mais adiante no mês pedem atenção."""
    fora: list[VersaoPainel] = []
    mais_nova = 0
    for versao in versoes:
        marca = diretorio.marcas.get(_normal(versao.marca))
        publicadas = marca.endpoints.get(versao.endpoint, set()) if marca else set()
        if versao.versao in publicadas:
            continue
        if any(_versao_numerica(outra) > _versao_numerica(versao.versao) for outra in publicadas):
            mais_nova += 1
            continue
        fora.append(versao)
    exigidas = _plural(len(versoes), "versão exigida", "versões exigidas")
    conta = f"Diretório de {_dia_br(diretorio.dia)}: "
    if fora:
        exemplos = _exemplos([_versao_texto(versao) for versao in fora])
        conta += f"{_milhar(len(fora))} de {exigidas} até {_dia_br(dia_painel)} fora dele ({exemplos})"
    else:
        conta += f"{exigidas} até {_dia_br(dia_painel)}, nenhuma fora dele"
        if mais_nova:
            conta += f" ({_milhar(mais_nova)} numa versão mais nova)"
    partes, atencao = [conta], []
    do_mes = [marco for marco in marcos if marco.data[:7] == mes]
    vencidos = [marco for marco in do_mes if marco.data <= hoje]
    reprovados = [marco for marco in vencidos if marco.situacao_marco == "nao_conforme"]
    if reprovados:
        partes.append("marco de certificação não conforme: " + _exemplos(
            [f"{marco.rotulo} em {_dia_br(marco.data)}" for marco in reprovados]))
    elif vencidos:
        partes.append(f"{_plural(len(vencidos), 'marco de certificação', 'marcos de certificação')} no mês, sem "
                      "nenhum não conforme")
    voltaram = [versao for versao in versoes if versao.diretorio == "NC" and versao not in fora]
    if voltaram:
        atencao.append(f"{_plural(len(voltaram), 'versão estava', 'versões estavam')} fora do Diretório em "
                       f"{_dia_br(dia_painel)} e já {'está' if len(voltaram) == 1 else 'estão'} nele: os dias até "
                       "a correção contam no mês")
    sem_producao = [versao for versao in versoes if versao.producao == "NC"]
    if sem_producao:
        atencao.append(f"{_plural(len(sem_producao), 'versão estava', 'versões estavam')} fora de produção em "
                       f"{_dia_br(dia_painel)}, e o Sentinela não confere a produção")
    atencao.extend(f"{marco.rotulo} não conforme hoje, com o marco em {_dia_br(marco.data)}" for marco in do_mes
                   if marco.data > hoje and marco.situacao == "nao_conforme")
    situacao_, motivo = _montar(partes, atencao, f"A produção e as versões com prazo em {mes_br(mes)} ficam para o "
                                "painel do mês", bool(fora or reprovados))
    return Previa(ITEM_VERSOES, mes, situacao_, motivo, base, _ate(diretorio, mes))


def regra_retirada(mes: str, versoes: list[VersaoPainel], diretorio: Diretorio, *, dia_painel: str,
                   base: str) -> Previa:
    """2.2 IV: nenhuma versão que devia ter saído até o último dia do painel pode estar no diretório de hoje. A que o
    painel viu no Diretório ou em produção nesse dia pede atenção."""
    ainda = []
    for versao in versoes:
        marca = diretorio.marcas.get(_normal(versao.marca))
        if marca and versao.versao in marca.endpoints.get(versao.endpoint, set()):
            ainda.append(versao)
    a_retirar = _plural(len(versoes), "versão a retirar", "versões a retirar")
    conta = f"Diretório de {_dia_br(diretorio.dia)}: "
    if ainda:
        conta += (f"{_milhar(len(ainda))} de {a_retirar} até {_dia_br(dia_painel)} ainda nele "
                  f"({_exemplos([_versao_texto(versao) for versao in ainda])})")
    else:
        conta += f"{a_retirar} até {_dia_br(dia_painel)}, nenhuma nele"
    atencao = []
    sairam = [versao for versao in versoes if versao.diretorio == "NC" and versao not in ainda]
    if sairam:
        atencao.append(f"{_plural(len(sairam), 'versão seguia', 'versões seguiam')} no Diretório em "
                       f"{_dia_br(dia_painel)} e já {'saiu' if len(sairam) == 1 else 'saíram'}: os dias até a saída "
                       "contam no mês")
    em_producao = [versao for versao in versoes if versao.producao == "NC"]
    if em_producao:
        atencao.append(f"{_plural(len(em_producao), 'versão seguia', 'versões seguiam')} em produção em "
                       f"{_dia_br(dia_painel)}, e o Sentinela não confere a produção")
    situacao_, motivo = _montar([conta], atencao, f"A produção e as retiradas com prazo em {mes_br(mes)} ficam para "
                                "o painel do mês", bool(ainda))
    return Previa(ITEM_RETIRADA, mes, situacao_, motivo, base, _ate(diretorio, mes))


def regra_modalidades(mes: str, diretorio: Diretorio, ultimo_painel: tuple[str, str] | None, *,
                      base: str) -> Previa:
    """2.2 III: cada marca do Dream Bank precisa ter no diretório as APIs obrigatórias de cada papel da organização
    (`APIS_OBRIGATORIAS`), como nas verificações do painel. O último mês do painel não conforme pede atenção: as outras
    verificações dele o Sentinela não confere."""
    avaliadas = [marca for _, marca in sorted(diretorio.marcas.items())
                 if any(papel in APIS_OBRIGATORIAS for papel in marca.papeis)]
    if not avaliadas:
        return Previa(ITEM_MODALIDADES, mes, "sem", "Nenhuma marca do Dream Bank no diretório tem papel com APIs "
                      "obrigatórias", base, _ate(diretorio, mes))
    faltas: list[str] = []
    for marca in avaliadas:
        for papel in marca.papeis:
            faltando = [" ou ".join(grupo) for grupo in APIS_OBRIGATORIAS.get(papel, ())
                        if not set(grupo) & marca.familias]
            if faltando:
                faltas.append(f"{marca.nome} no papel {papel}, sem {', '.join(faltando)}")
    papeis = sorted({papel for marca in avaliadas for papel in marca.papeis if papel in APIS_OBRIGATORIAS})
    marcas = _plural(len(avaliadas), "marca", "marcas")
    conta = f"Diretório de {_dia_br(diretorio.dia)}: "
    if faltas:
        conta += f"{_plural(len(faltas), 'falta', 'faltas')} de APIs obrigatórias em {marcas} ({_exemplos(faltas)})"
    else:
        conta += (f"{marcas}, {'com' if len(avaliadas) == 1 else 'todas com'} as APIs obrigatórias "
                  f"{'do papel' if len(papeis) == 1 else 'dos papéis'} {' e '.join(papeis)}")
    atencao = []
    if ultimo_painel is not None and ultimo_painel[1] == "NC":
        atencao.append(f"o painel de {mes_br(ultimo_painel[0])} teve verificação não conforme, e as outras "
                       "verificações o Sentinela não confere")
    limite = "As outras verificações do painel (flags e ParentOrganisationReference) ficam para o painel do mês"
    situacao_, motivo = _montar([conta], atencao, limite, bool(faltas))
    return Previa(ITEM_MODALIDADES, mes, situacao_, motivo, base, _ate(diretorio, mes))


def previa_do_painel(item: str, mes: str, situacao_: str, motivos: list[dict], *, base: str) -> Previa:
    """O mês que o painel de desconformidades já publicou e o veredito ainda não: vale a situação do painel."""
    if situacao_ == "NC":
        texto = "; ".join(f"{motivo['dimensao']}: {motivo['texto']}" for motivo in motivos
                          if motivo.get("situacao") == "NC")
    else:
        texto = "conforme em " + ", ".join(dict.fromkeys(motivo["dimensao"] for motivo in motivos)) if motivos else ""
    motivo = f"Painel de desconformidades de {mes_br(mes)}" + (f": {texto}" if texto else "")
    return Previa(item, mes, situacao_, limpar(motivo, TAMANHO_DESCRICAO), base, _ultimo_dia(mes))


def ler_diretorio(conn: sqlite3.Connection) -> Diretorio | None:
    """As marcas listadas do Dream Bank na última coleta real do diretório, com as famílias e os endpoints; None sem
    coleta."""
    (dia,) = conn.execute("SELECT max(finalizada_em) FROM coleta WHERE fonte_id = ? AND status = 'sucesso' "
                          "AND exemplo = 0", (FONTE_DIRETORIO,)).fetchone()
    if not dia:
        return None
    marcas: dict[str, MarcaDiretorio] = {}
    for linha in conn.execute(
            "SELECT m.nome, p.papeis, e.url, e.versao, e.familia_api FROM marca m "
            "JOIN participante p ON p.id = m.participante_id LEFT JOIN marca_endpoint e ON e.marca_id = m.id "
            "WHERE m.eh_dream_bank = 1 AND m.listada = 1 ORDER BY m.id"):
        try:
            papeis = tuple(json.loads(linha["papeis"] or "[]"))
        except ValueError:
            papeis = ()
        marca = marcas.setdefault(_normal(linha["nome"]), MarcaDiretorio(linha["nome"], papeis))
        marca.papeis = tuple(dict.fromkeys((*marca.papeis, *papeis)))
        if linha["familia_api"]:
            marca.familias.add(linha["familia_api"])
        if linha["url"] and linha["versao"]:
            marca.endpoints.setdefault(caminho_do_endpoint(linha["url"]), set()).add(linha["versao"])
    return Diretorio(dia[:10], marcas)


# --- prévia do item 2.5 pelo IQD publicado e pelos tickets do MQD (#38) -------------

MESES_CONFORMES_LISTADOS = 3     # os meses fechados conformes com tickets que o motivo lista
PAINEL_IQD = ParametrosIqd.model_fields["dashboard"].default    # o nome do painel antes da primeira leitura do IQD


@dataclass(frozen=True)
class TicketMqd:
    """Um ticket do MQD do Dream Bank, pela aba Tickets MQD do painel, pelo Service Desk ou pelo histórico (#30)."""
    numero: int
    aberto_em: str            # aaaa-mm-dd
    notificacao: bool         # Notificação do MQD; senão, incidente
    aberto: bool              # em aberto hoje


@dataclass(frozen=True)
class IqdDoMes:
    iqd: float | None
    conforme: bool
    conglomerado: bool        # o enquadramento do conglomerado; senão, o IQD da única instituição dele


def _lista(partes: list[str]) -> str:
    return partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + " e " + partes[-1]


def _texto_tickets(mes: str, tickets: list[TicketMqd]) -> str:
    """Os tickets abertos no mês, por tipo, os que seguem em aberto e os de antes do mês ainda em aberto."""
    do_mes = [ticket for ticket in tickets if ticket.aberto_em[:7] == mes]
    if do_mes:
        notificacoes = sum(ticket.notificacao for ticket in do_mes)
        tipos = [texto for n, texto in ((len(do_mes) - notificacoes, _plural(len(do_mes) - notificacoes, "incidente",
                                                                              "incidentes")),
                                        (notificacoes, _plural(notificacoes, "notificação", "notificações"))) if n]
        texto = f"{_plural(len(do_mes), 'ticket do MQD aberto', 'tickets do MQD abertos')} no mês ({_lista(tipos)})"
        abertos = sum(ticket.aberto for ticket in do_mes)
        if abertos == len(do_mes):
            texto += ", ainda em aberto" if abertos == 1 else ", todos ainda em aberto"
        elif abertos:
            texto += f", {_milhar(abertos)} deles ainda em aberto"
    else:
        texto = "Nenhum ticket do MQD aberto no mês"
    anteriores = sum(ticket.aberto for ticket in tickets if ticket.aberto_em[:7] < mes)
    if anteriores:
        texto += (f"; {_plural(anteriores, 'ticket de antes do mês segue', 'tickets de antes do mês seguem')} em "
                  "aberto")
    return texto


def regra_iqd(item: str, mes: str, iqd: IqdDoMes | None, tickets: list[TicketMqd], *,
              ultimo: tuple[str, float] | None = None, conformes: list[tuple[str, int]] | None = None,
              tickets_lidos: bool = True, hoje: str | None = None, base: str | None = None) -> Previa:
    """2.5 (#38): com o IQD do mês publicado, C ou NC pelo enquadramento do conglomerado ou, sem ele, pelo IQD da
    única instituição do conglomerado (a regra da conferência da #14). Sem o IQD, sem prévia: os tickets do MQD não
    antecipam o veredito (há tickets também nos meses conformes), então o motivo só traz a conta deles, o último IQD
    publicado e os meses fechados conformes que tiveram tickets (`conformes`, do mais antigo). Sem a aba de tickets
    do painel (`tickets_lidos`), contam só os chamados do Service Desk e do histórico, e o motivo avisa."""
    contagem = _texto_tickets(mes, tickets)
    if not tickets_lidos:
        contagem += " (a aba de tickets do painel do MQD ainda não foi lida)"
    if iqd is not None:
        valor = "" if iqd.iqd is None else f"{'IQD de ' if iqd.conglomerado else ''}{pct(iqd.iqd)}, "
        quem = "Enquadramento do conglomerado" if iqd.conglomerado else "IQD da instituição do conglomerado"
        motivo = (f"{quem} em {mes_br(mes)}: {valor}{'conforme' if iqd.conforme else 'não conforme'}; "
                  f"{contagem[0].lower()}{contagem[1:]}")
        ate = _ultimo_dia(mes) if hoje is None else min(_ultimo_dia(mes), hoje)
        return Previa(item, mes, "C" if iqd.conforme else "NC", motivo, base, ate)
    motivo = f"O IQD de {mes_br(mes)} sai depois que o mês fecha. {contagem}"
    if ultimo is not None:
        motivo += f"; o último IQD publicado, de {mes_br(ultimo[0])}, foi {pct(ultimo[1])}"
    motivo += "."
    if conformes:
        lista = _lista([f"{_milhar(n)} em {mes_br(fechado)}" for fechado, n in conformes])
        motivo += (f" Os tickets não antecipam o veredito: {lista}, "
                   f"{'mês conforme' if len(conformes) == 1 else 'meses conformes'}.")
    return Previa(item, mes, "sem", motivo)


def ler_tickets_mqd(conn: sqlite3.Connection, categorias: list[str]) -> list[TicketMqd]:
    """A união, pelo número, da aba Tickets MQD do painel, dos chamados visíveis do Service Desk nas `categorias`
    (normalizadas) e do histórico de chamados (#30). O estado de hoje vem do Service Desk quando ele traz o chamado,
    depois do histórico e por fim do painel, que atualiza por último."""
    tickets: dict[int, TicketMqd] = {}

    def juntar(numero: int, aberto_em: str | None, categoria: str | None, aberto: bool) -> None:
        if not aberto_em:
            return
        anterior = tickets.get(numero)
        tickets[numero] = TicketMqd(numero, (anterior.aberto_em if anterior else aberto_em[:10]),
                                    _normal(categoria).startswith("notifica"), aberto)

    for linha in conn.execute("SELECT numero, aberto, aberto_em, categoria FROM iqd_ticket"):
        juntar(linha["numero"], linha["aberto_em"], linha["categoria"], bool(linha["aberto"]))
    for linha in conn.execute("SELECT numero, aberto, aberto_em, categoria, subcategoria, terceiro_nivel "
                              "FROM chamado_historico WHERE presente = 1"):
        if na_categoria(linha, categorias):
            juntar(linha["numero"], linha["aberto_em"], linha["categoria"], bool(linha["aberto"]))
    for linha in conn.execute("SELECT id, status, aberto_em, encerrado_em, categoria, subcategoria, terceiro_nivel "
                              "FROM chamado WHERE visivel = 1"):
        if na_categoria(linha, categorias):
            juntar(linha["id"], linha["aberto_em"], linha["categoria"],
                   chamado_aberto(linha["encerrado_em"], linha["status"]))
    return sorted(tickets.values(), key=lambda ticket: ticket.numero)


# --- consulta da visão executiva ------------------------------------------------

def veredito_por_item(conn: sqlite3.Connection, meses: int = MESES_TELA) -> dict:
    """A matriz da visão executiva: cada item do manual, na ordem dele, com a situação nos últimos `meses` meses
    do veredito (None no mês sem avaliação) e a situação de hoje no painel."""
    (fim,) = conn.execute("SELECT max(mes) FROM veredito_mensal").fetchone()
    if not fim:
        return {"meses": [], "itens": [], "lido_em": None}
    colunas = [mes_menos(fim, n) for n in range(meses - 1, -1, -1)]
    vereditos = {(linha["item"], linha["mes"]): linha["situacao"] for linha in conn.execute(
        "SELECT item, mes, situacao FROM veredito_mensal WHERE mes >= ?", (colunas[0],))}
    itens = []
    for item in sorted(conn.execute("SELECT * FROM item_manual").fetchall(), key=lambda i: ordem_item(i["codigo"])):
        situacoes = [vereditos.get((item["codigo"], mes)) for mes in colunas]
        if not any(situacoes) and item["situacao_atual"] is None:
            continue
        itens.append({"codigo": item["codigo"], "nome": item["nome"], "escopo": item["escopo"],
                      "situacao_atual": item["situacao_atual"], "meses": situacoes,
                      "avaliados": sum(s is not None for s in situacoes),
                      "conformes": sum(s == "C" for s in situacoes)})
    (lido_em,) = conn.execute("SELECT max(lido_em) FROM veredito_mensal").fetchone()
    return {"meses": colunas, "itens": itens, "lido_em": lido_em}


def previa_por_item(conn: sqlite3.Connection, agora: datetime | None = None) -> dict:
    """O card Monitoramento BACEN: a prévia de cada item nos meses depois do último veredito oficial, na ordem do
    manual (None no mês sem cálculo). `em_andamento` é o mês corrente, se ele está entre os meses."""
    (ultimo,) = conn.execute("SELECT max(mes) FROM veredito_mensal").fetchone()
    linhas = conn.execute("SELECT * FROM previa_item WHERE mes > ?", (ultimo or "",)).fetchall()
    if not linhas:
        return {"meses": [], "em_andamento": None, "itens": [], "calculado_em": None}
    meses = sorted({linha["mes"] for linha in linhas})
    atual = (agora or datetime.now(UTC)).strftime("%Y-%m")
    nomes = {linha["codigo"]: linha for linha in conn.execute("SELECT codigo, nome, escopo FROM item_manual")}
    celulas: dict[str, dict[str, dict]] = {}
    for linha in linhas:
        celulas.setdefault(linha["item"], {})[linha["mes"]] = {
            "situacao": linha["situacao"], "motivo": linha["motivo"], "base": linha["base"], "ate": linha["ate"]}
    itens = [{"codigo": codigo, "nome": nomes[codigo]["nome"] if codigo in nomes else None,
              "escopo": nomes[codigo]["escopo"] if codigo in nomes else None,
              "meses": [celulas[codigo].get(mes) for mes in meses]}
             for codigo in sorted(celulas, key=ordem_item)]
    return {"meses": meses, "em_andamento": atual if atual in meses else None, "itens": itens,
            "calculado_em": max(linha["calculado_em"] for linha in linhas)}


def monitoramento_bacen(conn: sqlite3.Connection, agora: datetime | None = None) -> dict:
    """O card Monitoramento BACEN numa matriz só: o veredito oficial dos últimos meses (`meses`) e, depois dele, a
    prévia dos meses não apurados ainda (`previa.meses`). Cada item, na ordem do manual, traz as duas listas; o item
    que só um dos lados conhece leva None nas células do outro."""
    veredito = veredito_por_item(conn)
    previa = previa_por_item(conn, agora)
    sem_veredito = [None] * len(veredito["meses"])
    itens = {item["codigo"]: {**item, "previa": [None] * len(previa["meses"])} for item in veredito["itens"]}
    for item in previa["itens"]:
        base = itens.get(item["codigo"]) or {
            "codigo": item["codigo"], "nome": item["nome"], "escopo": item["escopo"], "situacao_atual": None,
            "meses": sem_veredito, "avaliados": 0, "conformes": 0}
        itens[item["codigo"]] = {**base, "previa": item["meses"]}
    return {"meses": veredito["meses"], "lido_em": veredito["lido_em"],
            "previa": {chave: previa[chave] for chave in ("meses", "em_andamento", "calculado_em")},
            "itens": sorted(itens.values(), key=lambda item: ordem_item(item["codigo"]))}


# --- coletor --------------------------------------------------------------------

class ParametrosVeredito(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dashboard: str = Field("Painel Consolidador Métricas Regulatórias", min_length=1)   # nome no QuickSight
    conglomerado: str = Field(min_length=1)               # como o painel escreve o conglomerado do Dream Bank
    meses_aderencia: int = Field(3, ge=1, le=24)          # janela da aderência, contada do mês mais recente
    item_iqd: str = Field("2.5", min_length=1)            # item conferido com o IQD (#14)
    item_pcm: str = Field("2.4", min_length=1)            # item conferido com os reportes à PCM (#12)
    dashboard_previa: str = Field("Monitoramento Preventivo", min_length=1)   # a tabela de chamados da prévia (#35)
    meta_chamados: float = Field(0.8, gt=0, le=1)         # 2.3: fração mínima dos chamados do mês dentro do SLA
    dias_atencao: int = Field(3, ge=0, le=30)             # o aberto que vence em até tantos dias úteis pede atenção
    dashboard_resiliencia: str = Field("[BSC] Resiliência de APIs", min_length=1)   # as safras do 2.1 (#36)
    margem_disponibilidade: float = Field(0.0025, ge=0, le=0.05)   # 2.1 II: atenção até o limiar longo + isto
    dashboard_conversao: str = Field("[BSC] Produtos", min_length=1)   # a taxa de conversão semanal do 2.6.2 (#39)
    margem_conversao: float = Field(0.02, ge=0, le=0.2)  # 2.6.2: no mês em curso, atenção até a tolerância + isto


class ColetorVeredito:
    """Veredito de cada item do Manual de Monitoramento por mês, pelo Painel Consolidador do QuickSight."""

    exemplo = False
    grupo = GRUPO

    def __init__(self, fonte_id: str, fonte: FonteConfig, *, diretorio: Path | None = None) -> None:
        self.fonte_id = fonte_id
        self.parametros = ParametrosVeredito.model_validate(dict(fonte.parametros))
        self.diretorio = diretorio
        self.metas_pcm: dict[str, float] = dict(METAS_PCM)
        # As categorias dos tickets do MQD; o coletores.py troca pelas da fonte IQD.
        self.categorias_mqd: list[str] = [normalizar_categoria(c) for c in CATEGORIAS_TICKETS]

    def _pasta(self) -> Path:
        return self.diretorio or diretorio_dados()

    def _dashboard(self, indicador: str) -> str:
        return {"previa": self.parametros.dashboard_previa, "resiliencia": self.parametros.dashboard_resiliencia,
                "conversao": self.parametros.dashboard_conversao}.get(indicador, self.parametros.dashboard)

    def _lidos(self, conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
        """Os indicadores lidos sem erro na última coleta."""
        return {linha["indicador"]: linha for linha in conn.execute("SELECT * FROM veredito_leitura_painel")
                if linha["erro"] is None}

    # --- coleta

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        """Grava cada indicador, refaz a prévia e devolve os sinais de risco. O painel que não deu para ler fica com o
        erro. Sem o veredito, `sinais` é None e os riscos ficam como estavam; sem a tabela de chamados, sem as safras
        do 2.1 ou sem a taxa de conversão do 2.6.2, os riscos de prévia dos itens delas ficam como estavam (um erro
        passageiro não os resolve)."""
        informar_progresso("Lendo os painéis do QuickSight")
        momento = para_iso(agora)
        paineis: dict[str, tuple[sqlite3.Row | None, list[VisualCsv]]] = {}
        leitores: dict[str, Callable[[sqlite3.Connection, list[VisualCsv], str], LeituraVisual]] = {
            "veredito": self._ler_veredito, "situacao": self._ler_situacao, "previa": self._ler_chamados,
            "resiliencia": self._ler_resiliencia, "conversao": self._ler_conversao}
        leituras: dict[str, LeituraVisual] = {}
        erros: dict[str, str] = {}
        resultado = ResultadoColeta()
        for indicador in INDICADORES:
            nome = self._dashboard(indicador.codigo)
            if nome not in paineis:
                dashboard = dashboard_por_nome(conn, nome)
                paineis[nome] = (dashboard,
                                 visuais_exportados(conn, self._pasta(), dashboard["id"]) if dashboard else [])
            dashboard, visuais = paineis[nome]
            try:
                if dashboard is None:
                    raise ErroPainel(f'o dashboard "{nome}" ainda não apareceu na lista do QuickSight')
                if not visuais:
                    raise ErroPainel(f'o dashboard "{nome}" ainda não foi exportado pelo QuickSight')
                leitura = leitores[indicador.codigo](conn, visuais, momento)
            except (ErroPainel, OSError, UnicodeDecodeError, csv.Error) as erro:
                texto = limpar(str(erro) or type(erro).__name__, TAMANHO_DESCRICAO)
                log.warning("Painel do veredito (%s) não foi lido: %s", indicador.rotulo, texto)
                erros[indicador.codigo] = texto
                conn.execute(
                    "INSERT INTO veredito_leitura_painel (indicador, erro, lido_em) VALUES (?, ?, ?) "
                    "ON CONFLICT (indicador) DO UPDATE SET erro = excluded.erro, lido_em = excluded.lido_em",
                    (indicador.codigo, texto, momento))
                continue
            leituras[indicador.codigo] = leitura
            inicio, fim = leitura.periodo()
            visual = leitura.visual
            conn.execute(
                "INSERT OR REPLACE INTO veredito_leitura_painel (indicador, dashboard_id, visual_id, aba, linhas, "
                "nao_entendidas, inicio, fim, exportado_em, erro, lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                (indicador.codigo, visual.dashboard_id, visual.id, visual.aba, len(leitura.linhas),
                 leitura.nao_entendidas, inicio, fim, visual.exportado_em, momento))
            if leitura.nao_entendidas:
                log.warning("Painel do veredito (%s): %d linhas não entendidas", indicador.rotulo,
                            leitura.nao_entendidas)
        manter = self._gravar_previa(conn, leituras, erros, agora, momento)
        for codigo, itens in (("resiliencia", ITENS_RESILIENCIA), ("conversao", ITENS_CONVERSAO)):
            leitura = leituras.get(codigo)
            if codigo in erros:
                manter.update(itens)
            elif isinstance(leitura, LeituraSafra):
                manter.update(leitura.manter)
        if "veredito" in self._lidos(conn):
            resultado.sinais = self._sinais(conn, agora, manter=manter)
        return resultado

    def _ler_veredito(self, conn: sqlite3.Connection, visuais: list[VisualCsv], momento: str) -> LeituraVisual:
        """O CSV vale para os meses que ele cobre; os anteriores ficam, para o histórico não sumir."""
        leitura = ler_veredito(visuais, self.parametros.conglomerado)
        if not leitura.linhas:
            raise ErroPainel("o veredito mensal veio sem nenhum item entendido")
        nomes: dict[str, str | None] = {}
        for linha in sorted(leitura.linhas, key=lambda linha: linha.mes):   # vale o nome do mês mais recente
            nomes[linha.item] = linha.nome or nomes.get(linha.item)
        conn.executemany(
            "INSERT INTO item_manual (codigo, nome, atualizado_em) VALUES (?, ?, ?) ON CONFLICT (codigo) DO UPDATE "
            "SET nome = coalesce(excluded.nome, item_manual.nome), atualizado_em = excluded.atualizado_em",
            [(item, nome, momento) for item, nome in nomes.items()])
        inicio, fim = leitura.periodo()
        conn.execute("DELETE FROM veredito_mensal WHERE mes BETWEEN ? AND ?", (inicio, fim))
        visual = leitura.visual
        conn.executemany(
            "INSERT INTO veredito_mensal (item, mes, conglomerado, situacao, avaliados, conformes, nao_conformes, "
            "dashboard_id, visual_id, lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(linha.item, linha.mes, linha.conglomerado, linha.situacao, linha.avaliados, linha.conformes,
              linha.nao_conformes, visual.dashboard_id, visual.id, momento) for linha in leitura.linhas])
        return leitura

    def _ler_situacao(self, conn: sqlite3.Connection, visuais: list[VisualCsv], momento: str) -> LeituraVisual:
        """O item que some da situação atual fica sem ela; o escopo e a cadeira dele ficam."""
        leitura = ler_situacao(visuais, self.parametros.conglomerado)
        if not leitura.linhas:
            raise ErroPainel("a situação atual veio sem nenhum item entendido")
        conn.execute("UPDATE item_manual SET situacao_atual = NULL")
        conn.executemany(
            "INSERT INTO item_manual (codigo, escopo, cadeira, situacao_atual, atualizado_em) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (codigo) DO UPDATE SET escopo = coalesce(excluded.escopo, item_manual.escopo), "
            "cadeira = coalesce(excluded.cadeira, item_manual.cadeira), situacao_atual = excluded.situacao_atual, "
            "atualizado_em = excluded.atualizado_em",
            [(linha.item, linha.escopo, linha.cadeira, linha.situacao, momento) for linha in leitura.linhas])
        return leitura

    def _ler_chamados(self, conn: sqlite3.Connection, visuais: list[VisualCsv], momento: str) -> LeituraVisual:
        leitura = ler_chamados(visuais)
        if not leitura.linhas:
            raise ErroPainel("a tabela de chamados veio sem nenhum chamado entendido")
        return leitura

    def _ler_resiliencia(self, conn: sqlite3.Connection, visuais: list[VisualCsv], momento: str) -> LeituraVisual:
        """A safra fechada, da exportação de sempre, e a corrente, que o QuickSight exporta de novo (#36); a corrente
        só entra se for de um mês depois da fechada. Sem a fechada, o indicador não é lido. Para os meses que nenhuma
        das duas cobre, o porquê; se a corrente falhou, os riscos de prévia do 2.1 ficam como estavam."""
        nome = self.parametros.dashboard_resiliencia
        margem = self.parametros.margem_disponibilidade
        fechada = ler_resiliencia(visuais, nome, margem=margem)
        leitura = LeituraSafra(fechada.visual, list(fechada.previas))
        dashboard_id = fechada.visual.dashboard_id
        safra = safra_do_dashboard(conn, dashboard_id)
        da_safra = visuais_da_safra(conn, self._pasta(), dashboard_id)
        corrente, falha = None, None
        if da_safra:
            try:
                corrente = ler_resiliencia(da_safra, nome, margem=margem)
            except (ErroPainel, OSError, UnicodeDecodeError, csv.Error) as erro:
                falha = str(erro) or type(erro).__name__
        if corrente is not None and corrente.mes > fechada.mes:
            leitura.linhas.extend(corrente.previas)
        guardar_safras(conn, [(fechada, visuais), (corrente, da_safra)], momento)
        if falha is not None or (safra is not None and safra["erro"]):
            leitura.manter = set(ITENS_RESILIENCIA)
        if falha is not None:
            motivo = f'A safra corrente do painel "{nome}" não deu para ler: {falha}'
        elif safra is not None and safra["erro"]:
            motivo = f'A safra corrente do painel "{nome}" falhou na última exportação: {safra["erro"]}'
        elif safra is None:
            motivo = (f'A safra corrente do painel "{nome}" ainda não foi exportada: sai na próxima exportação do '
                      "dashboard pelo QuickSight")
        elif corrente is not None:
            motivo = (f'A safra corrente exportada do painel "{nome}" é de {mes_br(corrente.mes)}; a de {{mes}} sai '
                      "numa próxima exportação do dashboard")
        else:
            motivo = f'O painel "{nome}" ainda não publicou a prévia de {{mes}}'
        leitura.sem = {item: Previa(item, "", "sem", limpar(motivo, TAMANHO_DESCRICAO)) for item in ITENS_RESILIENCIA}
        return leitura

    def _ler_conversao(self, conn: sqlite3.Connection, visuais: list[VisualCsv], momento: str) -> LeituraVisual:
        """A taxa semanal de cada item 2.6.2 na safra corrente do painel, que o QuickSight exporta para cada valor do
        controle Item Monitorado (#39); a exportação de sempre só tem o primeiro item, da safra fechada. Sem nenhum item
        na safra, o indicador não é lido. Os meses sem todas as semanas não conferem a regra; para os meses sem semana,
        o porquê, com até onde vão as semanas. Se a safra falhou, os riscos de prévia do 2.6.2 ficam como estavam."""
        nome = self.parametros.dashboard_conversao
        dashboard_id = visuais[0].dashboard_id
        safra = safra_do_dashboard(conn, dashboard_id)
        por_item: dict[str, list[VisualCsv]] = {}
        for visual in visuais_da_safra(conn, self._pasta(), dashboard_id, variante=None):
            rotulo = rotulo_item(visual.variante)
            if rotulo is not None:
                por_item.setdefault(rotulo[0], []).append(visual)
        if not por_item:
            if safra is not None and safra["erro"]:
                raise ErroPainel(f"a safra corrente falhou na última exportação: {safra['erro']}")
            raise ErroPainel("a safra corrente, com cada item do controle Item Monitorado, ainda não foi exportada: "
                             "sai na próxima exportação do dashboard pelo QuickSight")
        lidos: dict[str, ConversaoItem] = {}
        falhas: dict[str, str] = {}
        for item in ITENS_CONVERSAO:
            if item not in por_item:
                falhas[item] = "a safra corrente não tem este item no controle Item Monitorado"
                continue
            try:
                lidos[item] = ler_conversao(por_item[item])
            except (ErroPainel, OSError, UnicodeDecodeError, csv.Error) as erro:
                falhas[item] = str(erro) or type(erro).__name__
        if not lidos:
            raise ErroPainel(f"nenhum item 2.6.2 deu para ler: {next(iter(falhas.values()))}")
        leitura = LeituraSafra(next(iter(lidos.values())).visual,
                               nao_entendidas=sum(conversao.nao_entendidas for conversao in lidos.values()))
        margem = self.parametros.margem_conversao
        for item in ITENS_CONVERSAO:
            conversao = lidos.get(item)
            if conversao is None:
                leitura.manter.add(item)
                leitura.sem[item] = Previa(item, "", "sem", limpar(f'O painel "{nome}" não deu para ler: '
                                                                    f"{falhas[item]}", TAMANHO_DESCRICAO))
                continue
            ate = conversao.semanas[-1].semana
            base = f'painel "{nome}", semanas até {_dia_br(ate)}'
            if conversao.publicada_em:
                base += f", publicado em {_dia_br(conversao.publicada_em)}"
            for mes in sorted({semana.semana[:7] for semana in conversao.semanas}):
                leitura.linhas.append(regra_conversao(item, mes, list(conversao.semanas), margem=margem, base=base))
                if sum(1 for semana in conversao.semanas if semana.semana[:7] == mes) < sextas_do_mes(mes):
                    leitura.incompletos.add((item, mes))
            leitura.sem[item] = Previa(item, "", "sem", f'O painel "{nome}" ainda não tem semana de {{mes}}: as '
                                       f"semanas do item vão até a de {_data_br(ate)}", base, ate)
        if safra is not None and safra["erro"]:
            leitura.manter.update(ITENS_CONVERSAO)
        return leitura

    def _gravar_previa(self, conn: sqlite3.Connection, leituras: dict[str, LeituraVisual], erros: dict[str, str],
                       agora: datetime, momento: str) -> set[str]:
        """Refaz a prévia: os meses depois do último veredito oficial, para a tela, e, nos itens dos chamados, do 2.1
        e do 2.6.2, os meses que já têm o veredito, para conferir a regra. Sem o painel, os itens dele ficam sem prévia,
        com o erro. Devolve os itens cuja prévia ficou sem a base (sem a tabela de chamados, sem o diretório ou sem a
        tabela diária das desconformidades): os riscos de prévia deles ficam."""
        (ultimo,) = conn.execute("SELECT max(mes) FROM veredito_mensal").fetchone()
        meses = meses_da_previa(agora.strftime("%Y-%m"), ultimo)
        leitura, erro = leituras.get("previa"), erros.get("previa")
        previas: list[Previa] = []
        for regra in REGRAS_CHAMADOS:
            if leitura is None:
                motivo = f'O painel "{self.parametros.dashboard_previa}" não foi lido: {erro or "erro desconhecido"}'
                previas.extend(Previa(regra.item, mes, "sem", limpar(motivo, TAMANHO_DESCRICAO)) for mes in meses)
                continue
            oficiais = {linha["mes"] for linha in conn.execute("SELECT mes FROM veredito_mensal WHERE item = ?",
                                                                (regra.item,))}
            previas.extend(self._previa_chamados(regra, mes, leitura, momento) for mes in sorted(oficiais | set(meses)))
        reportes = conn.execute("SELECT indicador, data, percentual FROM pcm_reporte_diario WHERE data >= ?",
                                (meses[0],)).fetchall()
        previas.extend(regra_pcm(self.parametros.item_pcm, mes, reportes, self.metas_pcm) for mes in meses)
        for codigo, itens, nome in (("resiliencia", ITENS_RESILIENCIA, self.parametros.dashboard_resiliencia),
                                    ("conversao", ITENS_CONVERSAO, self.parametros.dashboard_conversao)):
            previas.extend(self._previas_safra(conn, leituras.get(codigo), erros.get(codigo), meses, itens, nome))
        do_diretorio, manter = self._previas_diretorio(conn, meses, agora)
        previas.extend(do_diretorio)
        previas.extend(self._previas_iqd(conn, meses, agora))
        com_regra = ({regra.item for regra in REGRAS_CHAMADOS} | {self.parametros.item_pcm} | set(ITENS_RESILIENCIA)
                     | set(ITENS_CONVERSAO) | set(ITENS_DIRETORIO) | {self.parametros.item_iqd})
        sem_regra = {linha["codigo"] for linha in conn.execute("SELECT codigo FROM item_manual")} - com_regra
        previas.extend(Previa(item, mes, "sem", SEM_REGRA)
                       for item in sorted(sem_regra, key=ordem_item) for mes in meses)
        conn.execute("DELETE FROM previa_item")
        conn.executemany(
            "INSERT INTO previa_item (item, mes, situacao, motivo, base, ate, chamados, fora, dobro, vencendo, "
            "calculado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(p.item, p.mes, p.situacao, p.motivo, p.base, p.ate, p.chamados, p.fora, p.dobro, p.vencendo, momento)
             for p in previas])
        if "previa" in erros:
            manter.update(regra.item for regra in REGRAS_CHAMADOS)
        return manter

    def _previas_iqd(self, conn: sqlite3.Connection, meses: list[str], agora: datetime) -> list[Previa]:
        """2.5 (#38): o IQD publicado do mês (`regra_iqd`) e, sem ele, a conta dos tickets do MQD."""
        item = self.parametros.item_iqd
        publicados: dict[str, IqdDoMes] = {}
        mensais: dict[str, list[sqlite3.Row]] = {}
        for linha in conn.execute("SELECT mes, iqd, conforme FROM iqd_mensal"):
            mensais.setdefault(linha["mes"], []).append(linha)
        for mes, linhas in mensais.items():
            if len(linhas) == 1:
                publicados[mes] = IqdDoMes(linhas[0]["iqd"], bool(linhas[0]["conforme"]), conglomerado=False)
        for linha in conn.execute("SELECT mes, iqd, conforme FROM iqd_oficial"):
            publicados[linha["mes"]] = IqdDoMes(linha["iqd"], bool(linha["conforme"]), conglomerado=True)
        com_valor = [mes for mes, iqd in publicados.items() if iqd.iqd is not None]
        ultimo = (max(com_valor), publicados[max(com_valor)].iqd) if com_valor else None
        tickets = ler_tickets_mqd(conn, self.categorias_mqd)
        por_mes = Counter(ticket.aberto_em[:7] for ticket in tickets)
        conformes = [(linha["mes"], por_mes[linha["mes"]]) for linha in conn.execute(
            "SELECT mes FROM veredito_mensal WHERE item = ? AND situacao = 'C' ORDER BY mes DESC", (item,))
            if por_mes[linha["mes"]]][:MESES_CONFORMES_LISTADOS][::-1]
        (painel,) = conn.execute(
            "SELECT d.nome FROM iqd_leitura_painel l JOIN dashboard d ON d.id = l.dashboard_id "
            "ORDER BY l.indicador = 'oficial' DESC LIMIT 1").fetchone() or (PAINEL_IQD,)
        lidos = conn.execute("SELECT 1 FROM iqd_leitura_painel WHERE indicador = 'tickets' AND erro IS NULL "
                             "AND linhas IS NOT NULL").fetchone() is not None
        return [regra_iqd(item, mes, publicados.get(mes), tickets, ultimo=ultimo, conformes=conformes,
                          tickets_lidos=lidos, hoje=agora.date().isoformat(), base=f'painel "{painel}"')
                for mes in meses]

    def _previas_diretorio(self, conn: sqlite3.Connection, meses: list[str],
                           agora: datetime) -> tuple[list[Previa], set[str]]:
        """2.2 I, III e IV (#37): o mês que o painel de desconformidades já publicou vale como o painel o escreve; os
        outros, pela regra sobre o diretório de hoje, as versões do último dia da tabela diária e os marcos das
        certificações. Sem o diretório ou sem a tabela diária, o item fica sem prévia e os riscos dele ficam."""
        from sentinela.certificacoes.coletor import rotulo  # aqui: as certificações importam este módulo

        nomes = {linha["id"]: linha["nome"] for linha in conn.execute("SELECT id, nome FROM dashboard")}
        marcadores = ", ".join("?" * len(ITENS_DIRETORIO))
        paineis = {(linha["item"], linha["mes"]): linha for linha in conn.execute(
            f"SELECT * FROM desconformidade_mensal WHERE situacao IS NOT NULL AND item IN ({marcadores})",
            ITENS_DIRETORIO)}
        versoes: dict[str, list[sqlite3.Row]] = {}
        for linha in conn.execute("SELECT * FROM desconformidade_versao ORDER BY item, marca, endpoint, versao"):
            versoes.setdefault(linha["item"], []).append(linha)
        marcos = [MarcoCertificacao(rotulo(linha["frente"], linha["certificacao"], linha["marco"]), linha["marco_data"],
                                    linha["situacao"], linha["situacao_marco"])
                  for linha in conn.execute("SELECT * FROM certificacao WHERE tipo = 'execucao' "
                                            "AND marco_data IS NOT NULL ORDER BY marco_data")]
        ultimo_painel = conn.execute(
            "SELECT mes, situacao FROM desconformidade_mensal WHERE item = ? AND situacao IS NOT NULL "
            "ORDER BY mes DESC LIMIT 1", (ITEM_MODALIDADES,)).fetchone()
        diretorio = ler_diretorio(conn)
        hoje = agora.date().isoformat()
        previas: list[Previa] = []
        manter: set[str] = set()
        for item in ITENS_DIRETORIO:
            for mes in meses:
                painel = paineis.get((item, mes))
                if painel is not None:
                    previas.append(previa_do_painel(
                        item, mes, painel["situacao"], json.loads(painel["motivos"] or "[]"),
                        base=f'painel "{nomes.get(painel["dashboard_id"], "de desconformidades")}"'))
                    continue
                if diretorio is None:
                    previas.append(Previa(item, mes, "sem", SEM_DIRETORIO))
                    manter.add(item)
                    continue
                if diretorio.dia < f"{mes}-01":
                    previas.append(Previa(item, mes, "sem", f"O diretório foi coletado em {_dia_br(diretorio.dia)}/"
                                          f"{diretorio.dia[:4]}, antes do mês"))
                    continue
                if item == ITEM_MODALIDADES:
                    previas.append(regra_modalidades(
                        mes, diretorio, tuple(ultimo_painel) if ultimo_painel else None,
                        base=f"diretório de participantes de {_dia_br(diretorio.dia)}"))
                    continue
                linhas = versoes.get(item)
                if not linhas:
                    previas.append(Previa(item, mes, "sem", SEM_TABELA_DIARIA))
                    manter.add(item)
                    continue
                dia = linhas[0]["dia"]
                painel_nome = nomes.get(linhas[0]["dashboard_id"], "de desconformidades")
                base = (f'diretório de participantes de {_dia_br(diretorio.dia)} e painel "{painel_nome}" até '
                        f"{_dia_br(dia)}")
                lidas = [VersaoPainel(linha["marca"], linha["endpoint"], linha["versao"], linha["diretorio"],
                                      linha["producao"]) for linha in linhas]
                if item == ITEM_VERSOES:
                    previas.append(regra_versoes(mes, lidas, diretorio, marcos, dia_painel=dia, hoje=hoje, base=base))
                else:
                    previas.append(regra_retirada(mes, lidas, diretorio, dia_painel=dia, base=base))
        return previas, manter

    @staticmethod
    def _previas_safra(conn: sqlite3.Connection, leitura: LeituraVisual | None, erro: str | None, meses: list[str],
                       itens: tuple[str, ...], nome: str) -> list[Previa]:
        """Os itens lidos das safras de um painel (o 2.1, o 2.6.2) nos meses da prévia e, para conferir a regra, nos
        meses completos das safras que já têm o veredito."""
        if not isinstance(leitura, LeituraSafra):
            motivo = limpar(f'O painel "{nome}" não foi lido: {erro or "erro desconhecido"}', TAMANHO_DESCRICAO)
            return [Previa(item, mes, "sem", motivo) for item in itens for mes in meses]
        por_chave = {(previa.item, previa.mes): previa for previa in leitura.linhas}
        oficiais = {(linha["item"], linha["mes"]) for linha in conn.execute(
            f"SELECT item, mes FROM veredito_mensal WHERE item IN ({', '.join('?' * len(itens))})", itens)}
        previas = []
        for mes in sorted(set(meses) | {mes for _, mes in por_chave}):
            for item in itens:
                previa = por_chave.get((item, mes))
                if mes in meses:
                    if previa is None:
                        modelo = leitura.sem.get(item) or Previa(item, "", "sem", SEM_REGRA)
                        previa = replace(modelo, mes=mes, motivo=modelo.motivo.replace("{mes}", mes_br(mes)))
                    previas.append(previa)
                elif previa is not None and (item, mes) in oficiais and (item, mes) not in leitura.incompletos:
                    previas.append(previa)
        return previas

    def _previa_chamados(self, regra: RegraChamados, mes: str, leitura: LeituraVisual, momento: str) -> Previa:
        """O dado vai até o dia da exportação: o mês que ela ainda não fechou está em curso, e o que começou depois
        dela fica sem prévia."""
        base = f'painel "{self.parametros.dashboard_previa}"'
        exportado = (leitura.visual.exportado_em or momento)[:10]
        ultimo_dia = f"{mes}-{calendar.monthrange(int(mes[:4]), int(mes[5:7]))[1]:02d}"
        if exportado < f"{mes}-01":
            return Previa(regra.item, mes, "sem", f"A tabela de chamados foi exportada em {_dia_br(exportado)}/"
                          f"{exportado[:4]}, antes do mês", base, exportado)
        return regra_chamados(regra, mes, leitura.linhas, meta=self.parametros.meta_chamados,
                              dias_atencao=self.parametros.dias_atencao, em_curso=exportado <= ultimo_dia, base=base,
                              ate=min(exportado, ultimo_dia))

    # --- sinais de risco

    def _sinais(self, conn: sqlite3.Connection, agora: datetime, *,
                manter: set[str] | frozenset[str] = frozenset()) -> list[SinalRisco]:
        """O retrato completo dos sinais (#32): o veredito não conforme do último mês oficial e, por item, a prévia.
        Os itens de `manter`, cuja prévia não deu para recalcular, ficam com os riscos de prévia como estão."""
        (ultimo,) = conn.execute("SELECT max(mes) FROM veredito_mensal").fetchone()
        if not ultimo:
            return []
        itens = {linha["codigo"]: linha for linha in conn.execute("SELECT * FROM item_manual")}
        sinais = []
        for linha in conn.execute("SELECT * FROM veredito_mensal WHERE mes = ? AND situacao = 'NC' ORDER BY item",
                                  (ultimo,)):
            sinais.append(self._sinal_veredito(linha, itens.get(linha["item"])))
        previas = self._sinais_previa(conn, ultimo, agora)
        if manter:
            previas = [p for p in previas if p.item not in manter]
            previas.extend(self._sinais_mantidos(conn, set(manter)))
        return sinais + previas

    def _sinais_mantidos(self, conn: sqlite3.Connection, itens: set[str]) -> list[SinalRisco]:
        """Os riscos de prévia abertos dos itens, como estão, para o sinal que não deu para recalcular."""
        return [SinalRisco(item=linha["item"], condicao="previa", titulo=linha["titulo"],
                           descricao=linha["descricao"] or "", gravidade=linha["gravidade"], marco=linha["marco"],
                           referencias=tuple(json.loads(linha["referencias"] or "[]")))
                for linha in conn.execute(
                    "SELECT * FROM risco WHERE origem = ? AND exemplo = 0 AND status = 'aberto' "
                    "AND condicao = 'previa'", (self.fonte_id,))
                if linha["item"] in itens]

    def _sinal_veredito(self, linha: sqlite3.Row, item: sqlite3.Row | None) -> SinalRisco:
        sobre = ", ".join(texto for texto in (item["nome"] if item else None, item["escopo"] if item else None)
                          if texto)
        descricao = (f"Em {mes_br(linha['mes'])}, o item {linha['item']}{f' ({sobre})' if sobre else ''} ficou não "
                     f"conforme no veredito do Painel Consolidador · painel do QuickSight")
        return SinalRisco(item=linha["item"], condicao="veredito", gravidade="nc", marco=linha["mes"],
                          titulo=f"Não conforme no veredito de {mes_br(linha['mes'])}",
                          descricao=limpar(descricao, TAMANHO_DESCRICAO))

    def _sinais_previa(self, conn: sqlite3.Connection, ultimo: str, agora: datetime) -> list[SinalRisco]:
        """Um sinal por item, juntando os meses depois do último veredito: a gravidade e o marco vêm do componente
        pior (no empate, o mês mais antigo; no empate entre a prévia e o IQD, a prévia), a descrição junta as contas
        de todos e as referências são a união, sem repetição."""
        componentes: dict[str, list[tuple[int, str, int, str, str, str]]] = {}   # item -> (grav, mes, ordem, ...)
        for linha in conn.execute("SELECT item, mes, situacao, motivo FROM previa_item WHERE mes > ? "
                                  "AND situacao IN ('NC', 'atencao') ORDER BY mes", (ultimo,)):
            titulo = (f"Pode fechar não conforme em {mes_br(linha['mes'])}" if linha["situacao"] == "NC"
                      else f"Em atenção em {mes_br(linha['mes'])}")
            componentes.setdefault(linha["item"], []).append(
                (-1 if linha["situacao"] == "NC" else 0, linha["mes"], 0, titulo, "nc" if linha["situacao"] == "NC"
                 else "atencao", f"{mes_br(linha['mes'])}: {linha['motivo']}"))
        item_iqd = self.parametros.item_iqd
        pelo_iqd = {linha["mes"] for linha in conn.execute(
            "SELECT mes FROM previa_item WHERE item = ? AND mes > ? AND situacao IN ('C', 'NC')", (item_iqd, ultimo))}
        meses_iqd: list[str] = []
        for linha in conn.execute("SELECT mes, min(iqd) AS iqd FROM iqd_mensal WHERE mes > ? AND conforme = 0 "
                                  "GROUP BY mes ORDER BY mes", (ultimo,)):
            meses_iqd.append(linha["mes"])
            if linha["mes"] in pelo_iqd:
                continue          # a prévia do mês já vem do IQD publicado (#38): fica só a referência
            componentes.setdefault(item_iqd, []).append(
                (-1, linha["mes"], 1, f"IQD abaixo da meta em {mes_br(linha['mes'])}", "nc",
                 f"{mes_br(linha['mes'])}: IQD do Dream Bank de {pct(linha['iqd'])}, abaixo da meta · painel do QuickSight"))
        sinais = []
        for item in sorted(componentes, key=ordem_item):
            partes = sorted(componentes[item])
            _, mes, _, titulo, gravidade, _ = partes[0]
            meses = {parte[1] for parte in partes}
            referencias = self._referencias_previa(conn, item, meses, agora)
            if item == item_iqd:
                referencias += [f"iqd:{mes_iqd}" for mes_iqd in meses_iqd]
            descricao = "\n".join(limpar(parte[5], TAMANHO_DESCRICAO)
                                  for parte in sorted(partes, key=lambda parte: (parte[1], parte[2])))
            sinais.append(SinalRisco(item=item, condicao="previa", titulo=titulo, descricao=descricao,
                                     gravidade=gravidade, marco=mes, referencias=tuple(dict.fromkeys(referencias))))
        return sinais

    def _referencias_previa(self, conn: sqlite3.Connection, item: str, meses: set[str], agora: datetime) -> list[str]:
        """Os incidentes que explicam a prévia: no item dos chamados, os abertos do recorte com o prazo vencido ou a
        vencer em até `dias_atencao` dias úteis; na PCM, os dias do mês com rota abaixo da meta."""
        referencias: list[str] = []
        regra = next((r for r in REGRAS_CHAMADOS if r.item == item), None)
        if regra is not None:
            momento, hoje = para_iso(agora), agora.date()
            for linha in conn.execute(
                    "SELECT id, status, prazo_em, encerrado_em, categoria, subcategoria FROM chamado "
                    "WHERE visivel = 1 AND prazo_em IS NOT NULL ORDER BY id"):
                if not chamado_aberto(linha["encerrado_em"], linha["status"]):
                    continue
                recorte = Chamado(prazo=linha["prazo_em"][:10], encerrado=None, fora=False, dobro=False, restante=None,
                                  restante_dobro=None, categoria=_normal(linha["categoria"]),
                                  subcategoria=_normal(linha["subcategoria"]))
                if not regra.filtro(recorte):
                    continue
                prazo = date.fromisoformat(linha["prazo_em"][:10])
                if linha["prazo_em"] < momento or dias_uteis_ate(hoje, prazo) <= self.parametros.dias_atencao:
                    referencias.append(f"chamado:{linha['id']}")
        if item == self.parametros.item_pcm:
            for linha in conn.execute("SELECT indicador, data, percentual FROM pcm_reporte_diario "
                                      "ORDER BY indicador, data"):
                meta = self.metas_pcm.get(linha["indicador"])
                if (linha["data"][:7] in meses and meta is not None and linha["percentual"] is not None
                        and linha["percentual"] < meta):
                    referencias.append(f"pcm:{linha['indicador']}/{linha['data']}")
        return list(dict.fromkeys(referencias))

    # --- métricas

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        """Completude = indicadores dos painéis lidos ÷ 5. Aderência = itens e meses conformes ÷ avaliados, nos
        últimos `meses_aderencia` meses do veredito. Só entra nas métricas o indicador lido sem erro na última
        coleta."""
        estados = {linha["indicador"]: linha for linha in conn.execute("SELECT * FROM veredito_leitura_painel")}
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
        for nome in dict.fromkeys(self._dashboard(indicador.codigo) for indicador in INDICADORES):
            dashboard = dashboard_por_nome(conn, nome)
            if dashboard is not None and not dashboard["ingestao_ativa"]:
                avisos.append(f'O painel "{nome}" está com a ingestão desligada na tela Coletas do QuickSight: '
                              "os dados dele não se atualizam")
        aderencia_tipo, aderencia = ("contagem", None)
        if "veredito" in lidos:
            aderencia_tipo, aderencia = self._aderencia(conn, detalhes, observacoes)
            self._conferir_iqd(conn, detalhes, avisos, observacoes)
            self._conferir_pcm(conn, detalhes, avisos, observacoes)
        if "situacao" in lidos:
            self._resumo_situacao(conn, "veredito" in lidos, detalhes, avisos, observacoes)
        if "resiliencia" in lidos:
            self._avisar_safra(conn, avisos, self.parametros.dashboard_resiliencia, "2.1")
        if "conversao" in lidos:
            self._avisar_safra(conn, avisos, self.parametros.dashboard_conversao, "2.6.2")
            self._avisar_atraso_conversao(conn, lidos["conversao"], avisos)
        self._resumo_previa(conn, detalhes, observacoes)
        if "veredito" in lidos:
            self._conferir_previa(conn, detalhes, avisos, observacoes)
        detalhes.update(lacunas=lacunas, avisos=avisos, observacoes=observacoes, indicadores_lidos=len(lidos))
        return MetricasFonte.por_razao(len(lidos), len(INDICADORES), aderencia_tipo, aderencia=aderencia,
                                       detalhes=detalhes)

    @staticmethod
    def _avisar_safra(conn: sqlite3.Connection, avisos: list[str], nome: str, itens: str) -> None:
        """A safra corrente do painel que falhou ou que ainda não foi exportada (#36, #39)."""
        dashboard = dashboard_por_nome(conn, nome)
        safra = safra_do_dashboard(conn, dashboard["id"]) if dashboard is not None else None
        if safra is None:
            avisos.append(f'A safra corrente do painel "{nome}" ainda não foi exportada: os itens {itens} ficam sem a '
                          "prévia do mês até a próxima exportação do dashboard")
        elif safra["erro"]:
            avisos.append(f'A safra corrente do painel "{nome}" falhou na exportação de '
                          f'{_dia_br(safra["tentado_em"][:10])}: {safra["erro"]}')

    def _avisar_atraso_conversao(self, conn: sqlite3.Connection, estado: sqlite3.Row, avisos: list[str]) -> None:
        """O painel da taxa de conversão atrasado (#39): na exportação, falta uma semana que acabou há mais de
        `DIAS_PUBLICACAO_SEMANA` dias."""
        (ate,) = conn.execute(f"SELECT max(ate) FROM previa_item WHERE item IN "
                              f"({', '.join('?' * len(ITENS_CONVERSAO))})", ITENS_CONVERSAO).fetchone()
        if not ate or not estado["exportado_em"]:
            return
        exportado = estado["exportado_em"][:10]
        esperada = ultima_sexta(date.fromisoformat(exportado) - timedelta(days=DIAS_PUBLICACAO_SEMANA)).isoformat()
        if ate < esperada:
            avisos.append(f'O painel "{self.parametros.dashboard_conversao}" está atrasado: na exportação de '
                          f"{_data_br(exportado)}, a taxa de conversão ia até a semana de {_data_br(ate)}, e a de "
                          f"{_data_br(esperada)} já devia ter saído")

    def _aderencia(self, conn: sqlite3.Connection, detalhes: dict,
                   observacoes: list[str]) -> tuple[str, float | None]:
        (fim,) = conn.execute("SELECT max(mes) FROM veredito_mensal").fetchone()
        if not fim:
            return "contagem", None
        inicio = mes_menos(fim, self.parametros.meses_aderencia - 1)
        linhas = conn.execute("SELECT item, mes, situacao FROM veredito_mensal WHERE mes BETWEEN ? AND ?",
                              (inicio, fim)).fetchall()
        avaliados, conformes = len(linhas), sum(linha["situacao"] == "C" for linha in linhas)
        ultimo = sorted((linha for linha in linhas if linha["mes"] == fim), key=lambda linha: ordem_item(linha["item"]))
        nao_conformes = [linha["item"] for linha in ultimo if linha["situacao"] == "NC"]
        detalhes["veredito"] = {"de": inicio, "ate": fim, "avaliados": avaliados, "conformes": conformes,
                                "itens_no_mes": len(ultimo), "nao_conformes_no_mes": nao_conformes}
        texto = (f"Veredito de {mes_br(fim)}: {_milhar(len(ultimo) - len(nao_conformes))} de "
                 f"{_plural(len(ultimo), 'item conforme', 'itens conformes')}")
        observacoes.append(texto + (f"; não conformes: {', '.join(nao_conformes)}" if nao_conformes else ""))
        sem_veredito = sorted((linha["codigo"] for linha in conn.execute(
            "SELECT codigo FROM item_manual WHERE codigo NOT IN (SELECT item FROM veredito_mensal WHERE mes = ?)",
            (fim,))), key=ordem_item)
        if sem_veredito:
            observacoes.append(f"Sem veredito em {mes_br(fim)}: {', '.join(sem_veredito)}")
        if inicio != fim:
            observacoes.append(f"Veredito: {_milhar(conformes)} de {_plural(avaliados, 'avaliação', 'avaliações')} "
                               f"(item e mês) conformes, de {mes_br(inicio)} a {mes_br(fim)}")
        return "calculada", conformes / avaliados

    def _resumo_situacao(self, conn: sqlite3.Connection, com_veredito: bool, detalhes: dict, avisos: list[str],
                         observacoes: list[str]) -> None:
        """A situação de hoje contra o último mês do veredito de cada item, que o painel mostra igual."""
        itens = sorted(conn.execute("SELECT * FROM item_manual WHERE situacao_atual IS NOT NULL").fetchall(),
                       key=lambda item: ordem_item(item["codigo"]))
        por_escopo: dict[str, list[str]] = {}
        for item in itens:
            por_escopo.setdefault(item["escopo"] or "sem escopo", []).append(item["situacao_atual"])
        detalhes["situacao"] = {escopo: {"itens": len(valores), "conformes": valores.count("C")}
                                for escopo, valores in sorted(por_escopo.items())}
        if por_escopo:
            observacoes.append("Situação atual, itens conformes por escopo: " + "; ".join(
                f"{escopo} {valores.count('C')} de {len(valores)}" for escopo, valores in sorted(por_escopo.items())))
        if not com_veredito:
            return
        ultimos = {linha["item"]: linha for linha in conn.execute(
            "SELECT v.item, v.mes, v.situacao FROM veredito_mensal v "
            "WHERE v.mes = (SELECT max(mes) FROM veredito_mensal WHERE item = v.item)")}
        divergentes = [f"Item {item['codigo']}: {_texto_situacao(item['situacao_atual'])} na situação atual e "
                       f"{_texto_situacao(ultimos[item['codigo']]['situacao'])} no veredito de "
                       f"{mes_br(ultimos[item['codigo']]['mes'])}"
                       for item in itens if item["codigo"] in ultimos
                       and item["situacao_atual"] != ultimos[item["codigo"]]["situacao"]]
        detalhes["situacao_divergentes"] = len(divergentes)
        if divergentes:
            avisos.append(_plural(len(divergentes), "item tem a situação atual diferente",
                                  "itens têm a situação atual diferente") + " do último mês do veredito")
            avisos.extend(divergentes[:EXEMPLOS_LISTADOS])

    def _vereditos_do_item(self, conn: sqlite3.Connection, item: str) -> list[sqlite3.Row]:
        return conn.execute("SELECT mes, situacao FROM veredito_mensal WHERE item = ? ORDER BY mes",
                            (item,)).fetchall()

    def _conferir_iqd(self, conn: sqlite3.Connection, detalhes: dict, avisos: list[str],
                      observacoes: list[str]) -> None:
        """O item do IQD contra o enquadramento do conglomerado no IQD (#14) ou, sem ele, contra o IQD da única
        instituição do conglomerado no mês."""
        item = self.parametros.item_iqd
        vereditos = self._vereditos_do_item(conn, item)
        if not vereditos:
            return
        oficiais = {linha["mes"]: bool(linha["conforme"]) for linha in conn.execute("SELECT mes, conforme "
                                                                                     "FROM iqd_oficial")}
        mensais: dict[str, list[bool]] = {}
        for linha in conn.execute("SELECT mes, conforme FROM iqd_mensal"):
            mensais.setdefault(linha["mes"], []).append(bool(linha["conforme"]))
        conferidos, divergentes, sem_comparacao = 0, [], 0
        for veredito in vereditos:
            mes = veredito["mes"]
            if mes in oficiais:
                conforme = oficiais[mes]
            elif len(mensais.get(mes, [])) == 1:
                (conforme,) = mensais[mes]
            else:
                sem_comparacao += 1
                continue
            if (veredito["situacao"] == "C") == conforme:
                conferidos += 1
            else:
                divergentes.append(f"Item {item} em {mes_br(mes)}: {_texto_situacao(veredito['situacao'])} no "
                                   f"veredito e {'conforme' if conforme else 'não conforme'} no IQD")
        detalhes["conferencia_iqd"] = {"item": item, "conferidos": conferidos, "divergentes": len(divergentes),
                                       "sem_comparacao": sem_comparacao}
        self._relatar_conferencia(item, "IQD", conferidos, divergentes, avisos, observacoes)

    def _conferir_pcm(self, conn: sqlite3.Connection, detalhes: dict, avisos: list[str],
                      observacoes: list[str]) -> None:
        """O item dos reportes contra o painel da PCM (#12). O mês com um dia e rota abaixo da meta, em qualquer
        prazo, é não conforme na PCM; sem nenhum, só é conforme se a PCM cobrir todos os dias do mês nos dois
        prazos. O mês que a PCM cobre em parte, sem falha, fica sem comparação."""
        item = self.parametros.item_pcm
        vereditos = self._vereditos_do_item(conn, item)
        if not vereditos:
            return
        dias: dict[tuple[str, str], set[str]] = {}
        abaixo: dict[str, int] = {}
        for linha in conn.execute("SELECT indicador, data, percentual FROM pcm_reporte_diario"):
            mes, meta = linha["data"][:7], self.metas_pcm.get(linha["indicador"])
            dias.setdefault((mes, linha["indicador"]), set()).add(linha["data"])
            if meta is not None and linha["percentual"] is not None and linha["percentual"] < meta:
                abaixo[mes] = abaixo.get(mes, 0) + 1
        conferidos, divergentes, sem_comparacao = 0, [], 0
        for veredito in vereditos:
            mes, nc = veredito["mes"], veredito["situacao"] == "NC"
            no_mes = calendar.monthrange(int(mes[:4]), int(mes[5:7]))[1]
            completo = all(len(dias.get((mes, indicador), ())) >= no_mes for indicador in self.metas_pcm)
            if abaixo.get(mes):
                if nc:
                    conferidos += 1
                else:
                    divergentes.append(f"Item {item} em {mes_br(mes)}: conforme no veredito, mas a PCM tem "
                                       f"{_plural(abaixo[mes], 'dia e rota', 'dias e rotas')} abaixo da meta")
            elif completo:
                if nc:
                    divergentes.append(f"Item {item} em {mes_br(mes)}: não conforme no veredito, mas a PCM não tem "
                                       "dia abaixo da meta no mês")
                else:
                    conferidos += 1
            else:
                sem_comparacao += 1
        detalhes["conferencia_pcm"] = {"item": item, "conferidos": conferidos, "divergentes": len(divergentes),
                                       "sem_comparacao": sem_comparacao}
        self._relatar_conferencia(item, "PCM", conferidos, divergentes, avisos, observacoes)

    def _resumo_previa(self, conn: sqlite3.Connection, detalhes: dict, observacoes: list[str]) -> None:
        """A prévia do mês mais recente, como a tela mostra."""
        (ultimo,) = conn.execute("SELECT max(mes) FROM veredito_mensal").fetchone()
        linhas = conn.execute("SELECT item, mes, situacao FROM previa_item WHERE mes > ?", (ultimo or "",)).fetchall()
        if not linhas:
            return
        mes = max(linha["mes"] for linha in linhas)
        por_situacao: dict[str, list[str]] = {situacao: [] for situacao in ("C", "NC", "atencao", "sem")}
        do_mes = [linha for linha in linhas if linha["mes"] == mes]
        for linha in sorted(do_mes, key=lambda linha: ordem_item(linha["item"])):
            por_situacao[linha["situacao"]].append(linha["item"])
        com_previa = sum(len(itens) for situacao, itens in por_situacao.items() if situacao != "sem")
        detalhes["previa"] = {"mes": mes, "com_previa": com_previa, "conformes": len(por_situacao["C"]),
                              "nao_conformes": por_situacao["NC"], "atencao": por_situacao["atencao"],
                              "sem_previa": len(por_situacao["sem"])}
        if not com_previa:
            observacoes.append(f"Prévia de {mes_br(mes)}: nenhum item com prévia")
            return
        texto = (f"Prévia de {mes_br(mes)}, que não é o veredito oficial: {_milhar(len(por_situacao['C']))} de "
                 f"{_plural(com_previa, 'item conforme', 'itens conformes')} até agora")
        if por_situacao["NC"]:
            texto += f"; não conformes: {', '.join(por_situacao['NC'])}"
        if por_situacao["atencao"]:
            texto += f"; em atenção: {', '.join(por_situacao['atencao'])}"
        observacoes.append(texto)

    def _conferir_previa(self, conn: sqlite3.Connection, detalhes: dict, avisos: list[str],
                         observacoes: list[str]) -> None:
        """A regra da prévia nos meses que já têm o veredito: o que diverge mostra onde a prévia pode errar."""
        linhas = conn.execute(
            "SELECT p.item, p.mes, p.situacao AS previa, v.situacao AS oficial FROM previa_item p "
            "JOIN veredito_mensal v ON v.item = p.item AND v.mes = p.mes WHERE p.situacao != 'sem' "
            "ORDER BY p.mes DESC, p.item").fetchall()
        if not linhas:
            return
        divergentes = [f"Item {linha['item']} em {mes_br(linha['mes'])}: "
                       f"{_texto_situacao('NC' if linha['previa'] == 'NC' else 'C')} pela regra da prévia e "
                       f"{_texto_situacao(linha['oficial'])} no veredito"
                       for linha in linhas if (linha["previa"] == "NC") != (linha["oficial"] == "NC")]
        conferidos = len(linhas) - len(divergentes)
        itens = sorted({linha["item"] for linha in linhas}, key=ordem_item)
        detalhes["conferencia_previa"] = {"itens": itens, "conferidos": conferidos, "divergentes": len(divergentes)}
        if divergentes:
            avisos.append(_plural(len(divergentes), "mês fechado diverge", "meses fechados divergem")
                          + " da regra da prévia: a prévia desses itens pode errar")
            avisos.extend(divergentes[:EXEMPLOS_LISTADOS])
        if conferidos:
            observacoes.append(f"A regra da prévia confere com o veredito em {_milhar(conferidos)} de "
                               f"{_plural(len(linhas), 'mês fechado', 'meses fechados')} ({', '.join(itens)})")

    @staticmethod
    def _relatar_conferencia(item: str, fonte: str, conferidos: int, divergentes: list[str], avisos: list[str],
                             observacoes: list[str]) -> None:
        if divergentes:
            meses = _plural(len(divergentes), f"mês do item {item} diverge", f"meses do item {item} divergem")
            avisos.append(f"{meses} da {fonte}" if fonte == "PCM" else f"{meses} do {fonte}")
            avisos.extend(divergentes[:EXEMPLOS_LISTADOS])
        if conferidos:
            meses = _plural(conferidos, f"mês do item {item} confere", f"meses do item {item} conferem")
            observacoes.append(f"{meses} com a {fonte}" if fonte == "PCM" else f"{meses} com o {fonte}")

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """A leitura de cada painel que a fonte usa, com o erro de quem não deu para ler."""
        lidos = {linha["indicador"]: linha for linha in conn.execute("SELECT * FROM veredito_leitura_painel")}
        itens = [secoes.leitura_do_painel(conn, i.codigo, i.rotulo[:1].upper() + i.rotulo[1:], lidos.get(i.codigo))
                 for i in INDICADORES]
        return secoes.visao_de_leituras(itens, rotulo_item="Leitura")

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        return secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)
