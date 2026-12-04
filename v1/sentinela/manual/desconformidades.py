"""O porquê de cada item do Manual de Monitoramento por mês (#13), pelo painel "Área de gestão de desconformidades
2.0" do QuickSight.

Lê do que a #11 já exportou, sem rede. Cada aba do painel é um item do manual: o prefixo dela dá o código ("2.2.I"
é o 2.2 I, "2.6.I" é o 2.6.1, escolhido entre as grafias pelo item que o veredito da #31 já conhece). Os visuais
são achados pelas colunas dentro da aba, porque o 2.2 I e o 2.2 IV têm visuais com as mesmas colunas:

- 2.2 I, publicação das versões iniciais: a situação do mês; Diretório, Ambiente Produtivo e Marco por organização;
  os agrupamentos do marco; e a tabela diária com uma versão de API (marca, endpoint e versão) por linha e dia.
- 2.2 II, implementação de APIs: a situação do mês e os chamados de FVP do mês, com os que ficaram fora do prazo.
- 2.2 III, modalidades de participação: a situação do mês e as verificações por marca e papel.
- 2.2 IV, retirada das versões antigas: a situação do mês; Diretório e Ambiente Produtivo por marca; a tabela diária.
- 2.3, atendimento de chamados: a situação do mês, os chamados, o percentual dentro do SLA e os acima do dobro.
- 2.6.1, jornada do cliente: a situação de cada ciclo e as jornadas (ciclo, marca, papel e segmento) com chamados
  fora do prazo.

A 2.5 fica com a fonte IQD, que lê o mesmo dado. As tabelas de chamados das abas nunca são lidas: os chamados vêm do
Service Desk, e a da 2.6.1 traz o título e o analista.

Por item e mês, a situação do painel e os motivos vão para `desconformidade_mensal`, conferidos com o veredito
oficial. Só o que está em aberto hoje vira incidente: a versão de API fora do prazo no último dia da tabela diária
(2.2 I e 2.2 IV) e a verificação de modalidade não conforme no último mês (2.2 III). O incidente leva o item, e o
risco do veredito liga o problema dele. Um retrato por aba; a aba que não deu para ler deixa os incidentes como estão.

As versões do último dia de cada tabela diária (2.2 I e 2.2 IV) vão para `desconformidade_versao`: a prévia do mês
corrente (#37, na fonte do veredito) as confere com o diretório de hoje.
"""

from __future__ import annotations

import csv
import json
import logging
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.iqd.coletor import mes_br, mes_iso, mes_menos
from sentinela.manual.coletor import ROMANOS, _normal, _plural, _texto_situacao, ordem_item, situacao
from sentinela.manual.planos_adequacao import consequencia_do_item
from sentinela.nucleo import Deteccao
from sentinela.quicksight.leitura import (
    ErroPainel,
    VisualCsv,
    achar_visual,
    dashboard_por_nome,
    data_iso,
    inteiro,
    iterar_linhas,
    numero,
    pct,
    visuais_exportados,
)
from sentinela.service_desk.mqd_fvp import GRUPO, TAMANHO_DESCRICAO, _milhar, limpar

log = logging.getLogger(__name__)

PAINEL = "Área de gestão de desconformidades 2.0"
COLUNAS_CONGLOMERADO = ("conglomerado", "nm_conglomerate", "congloemrado")   # "congloemrado": assim no painel
ABAS_DE_OUTRA_FONTE = {"2.5": "o IQD e o IQF ficam com a fonte IQD, que lê o mesmo dado pelo painel Motor de "
                              "Qualidade de Dados"}
EXEMPLOS_LISTADOS = 3
MOTIVOS_LISTADOS = 10       # motivos de um tipo por mês; o resto vira "e mais N"
NOMES_LISTADOS = 5          # nomes num motivo ("marcas A, B e C")
RE_ABA = re.compile(r"\s*(\d+(?:\.\d+)*)(?:\.([IVX]+))?\s*(?:[-–—:·]|$)", re.IGNORECASE)
RE_ABA_ROMANA = re.compile(r"(\d+(?:\.\d+)*)\.([IVX]+)")


# --- aba e item -----------------------------------------------------------------

def aba_do_painel(nome: str | None) -> str | None:
    """'2.2.I - Publicação de Versões Iniciais de APIs' vira '2.2.I'; '2.3 - Atendimento' vira '2.3'."""
    achado = RE_ABA.match(nome or "")
    if achado is None:
        return None
    numeros, romano = achado.groups()
    return f"{numeros}.{romano.upper()}" if romano else numeros


def itens_possiveis(aba: str) -> tuple[str, ...]:
    """'2.2.I' pode ser o 2.2 I ou o 2.2.1 (o painel escreve o 2.6.1 como '2.6.I'); '2.3' é o 2.3."""
    achado = RE_ABA_ROMANA.fullmatch(aba)
    if achado is None:
        return (aba,)
    numeros, romano = achado.groups()
    return (f"{numeros} {romano}", f"{numeros}.{ROMANOS[romano]}")


def item_da_aba(aba: str, conhecidos: Iterable[str]) -> str:
    """A grafia que o veredito conhece; sem nenhuma, a romana."""
    possiveis, conhecidos = itens_possiveis(aba), set(conhecidos)
    return next((item for item in possiveis if item in conhecidos), possiveis[0])


# --- o que a leitura de uma aba dá ----------------------------------------------

@dataclass(frozen=True)
class Motivo:
    dimensao: str
    situacao: str | None      # C, NC ou None (informação)
    texto: str

    def como_dict(self) -> dict:
        return {"dimensao": self.dimensao, "situacao": self.situacao, "texto": self.texto}


@dataclass
class MesDoItem:
    situacao: str | None = None
    motivos: list[Motivo] = field(default_factory=list)


@dataclass(frozen=True)
class EmAberto:
    """O que está fora do prazo hoje e vira incidente."""
    tipo: str
    rota: str
    titulo: str
    nome: str
    descricao: str
    referencia: str
    marca: str | None
    desde: str | None         # aaaa-mm-dd
    prazo: str | None         # aaaa-mm-dd
    visual: VisualCsv


@dataclass(frozen=True)
class VersaoDoDia:
    """Uma versão de API acompanhada no último dia da tabela diária, com a situação dela nesse dia."""
    marca: str
    endpoint: str
    versao: str
    prevista: str | None      # aaaa-mm-dd
    diretorio: str            # C ou NC
    producao: str
    dia: str                  # aaaa-mm-dd


@dataclass
class LeituraAba:
    meses: dict[str, MesDoItem] = field(default_factory=dict)
    visuais: list[VisualCsv] = field(default_factory=list)
    linhas: int = 0
    nao_entendidas: int = 0
    outros_conglomerados: int = 0
    em_aberto: list[EmAberto] = field(default_factory=list)
    versoes: list[VersaoDoDia] | None = None    # o último dia da tabela diária; None na aba sem ela

    def mes(self, mes: str) -> MesDoItem:
        return self.meses.setdefault(mes, MesDoItem())

    def periodo(self) -> tuple[str | None, str | None]:
        meses = sorted(self.meses)
        return (meses[0], meses[-1]) if meses else (None, None)


def _achar(visuais: list[VisualCsv], exigidas: tuple, descricao: str, **opcoes) -> VisualCsv:
    visual = achar_visual(visuais, exigidas, **opcoes)
    if visual is None:
        raise ErroPainel(f"a aba não tem o visual {descricao}")
    return visual


def _linhas(leitura: LeituraAba, visual: VisualCsv, conglomerados: frozenset[str]) -> Iterator[dict[str, str]]:
    """As linhas do visual do conglomerado do Dream Bank, uma por vez. O visual sem coluna de conglomerado já vem
    filtrado pelo painel. Sem nenhuma linha dos conglomerados configurados, o visual é erro."""
    leitura.visuais.append(visual)
    coluna = next((c for c in COLUNAS_CONGLOMERADO if c in visual.colunas), None)
    total = escolhidas = 0
    for linha in iterar_linhas(visual.arquivo):
        total += 1
        if coluna is None or _normal(linha.get(coluna)) in conglomerados:
            escolhidas += 1
            yield linha
    leitura.linhas += escolhidas
    leitura.outros_conglomerados += total - escolhidas
    if total and not escolhidas:
        raise ErroPainel(f'nenhum dos conglomerados configurados aparece no visual "{visual.nome}"')


def _lista(nomes: Iterable[str], limite: int = NOMES_LISTADOS) -> str:
    """'A, B e C'; acima do limite, 'A, B, C e mais 2'."""
    nomes = list(dict.fromkeys(nome for nome in nomes if nome))
    if len(nomes) > limite:
        return f"{', '.join(nomes[:limite])} e mais {_milhar(len(nomes) - limite)}"
    return f"{', '.join(nomes[:-1])} e {nomes[-1]}" if len(nomes) > 1 else "".join(nomes)


def _dia_br(data: str | None) -> str:
    return f"{data[8:10]}/{data[5:7]}/{data[:4]}" if data else "sem data"


def _fracao(texto: str | None) -> float | None:
    valor = numero(texto)
    if valor is not None and not 0 <= valor <= 1:
        raise ErroPainel(f'percentual fora de 0 a 1: "{texto}"')
    return valor


def _situacao_mensal(leitura: LeituraAba, visual: VisualCsv, conglomerados: frozenset[str], coluna_mes: str,
                     coluna_situacao: str) -> None:
    """A situação do conglomerado no mês. Mais de uma linha no mês (uma por conglomerado escrito de outro jeito ou
    por ciclo): basta uma não conforme."""
    for linha in _linhas(leitura, visual, conglomerados):
        mes, valor = mes_iso(linha.get(coluna_mes)), situacao(linha.get(coluna_situacao))
        if not mes or valor is None:
            leitura.nao_entendidas += 1
            continue
        atual = leitura.mes(mes)
        atual.situacao = "NC" if "NC" in (atual.situacao, valor) else valor


def _por_dimensao(leitura: LeituraAba, visual: VisualCsv, conglomerados: frozenset[str], *, coluna_mes: str,
                  coluna_quem: str, quem: tuple[str, str], dimensoes: dict[str, str]) -> None:
    """Uma linha por organização ou marca e mês, com a situação de cada dimensão: um motivo por dimensão e mês."""
    por_mes: dict[str, dict[str, list[tuple[str, str]]]] = defaultdict(lambda: defaultdict(list))
    for linha in _linhas(leitura, visual, conglomerados):
        mes = mes_iso(linha.get(coluna_mes))
        valores = {coluna: situacao(linha.get(coluna)) for coluna in dimensoes}
        if not mes or None in valores.values():
            leitura.nao_entendidas += 1
            continue
        for coluna, valor in valores.items():
            por_mes[mes][coluna].append((linha.get(coluna_quem) or "sem nome", valor))
    singular, plural = quem
    for mes, por_coluna in por_mes.items():
        for coluna, rotulo in dimensoes.items():
            valores = por_coluna.get(coluna, [])
            if not valores:
                continue
            nao_conformes = [nome for nome, valor in valores if valor == "NC"]
            if nao_conformes and len(valores) > 1:
                texto = (f"{rotulo}: não conforme em {_milhar(len(nao_conformes))} de "
                         f"{_plural(len(valores), singular, plural)} ({_lista(nao_conformes)})")
            elif nao_conformes:
                texto = f"{rotulo}: não conforme"
            else:
                texto = f"{rotulo}: conforme" + (f" nas {_plural(len(valores), singular, plural)}"
                                                 if len(valores) > 1 else "")
            leitura.mes(mes).motivos.append(Motivo(rotulo, "NC" if nao_conformes else "C", texto))


# --- tabela diária das versões de API (2.2 I e 2.2 IV) --------------------------

@dataclass(frozen=True)
class Diaria:
    """Como ler e contar a tabela diária de uma aba."""
    coluna_data: str
    coluna_prazo: str
    acao: str                 # "publicação" ou "retirada"
    tipo: str                 # prefixo do tipo do incidente: "publicacao" ou "retirada"
    objeto: tuple[str, str]   # "versão inicial" / "versões iniciais"


ONDE = {"diretorio": ("status diretório", "Diretório", "no Diretório"),
        "producao": ("status ambiente produtivo", "Ambiente produtivo", "em produção")}
PUBLICACAO = Diaria("data de desconformidade", "publicação prevista", "publicação", "publicacao",
                    ("versão inicial de API", "versões iniciais de API"))
RETIRADA = Diaria("data da desconformidade", "retirada prevista", "retirada", "retirada",
                  ("versão antiga de API", "versões antigas de API"))


def _diaria(leitura: LeituraAba, visual: VisualCsv, conglomerados: frozenset[str], regra: Diaria, aba: str) -> None:
    """Por mês, quantas versões (marca, endpoint e versão) ficaram fora do prazo em algum dia, no Diretório e em
    produção. A versão fora do prazo no último dia da tabela fica em aberto, desde o início da sequência de dias. As
    versões do último dia ficam em `leitura.versoes`."""
    dias: set[str] = set()
    do_ultimo_dia: dict[tuple[str, str, str], VersaoDoDia] = {}
    mais_novo = ""
    acompanhadas: dict[str, set[tuple[str, str, str]]] = defaultdict(set)
    fora: dict[tuple[str, str], set[tuple[str, str, str]]] = defaultdict(set)
    dias_fora: dict[tuple[str, tuple[str, str, str]], set[str]] = defaultdict(set)
    prazos: dict[tuple[str, str, str], str | None] = {}
    for linha in _linhas(leitura, visual, conglomerados):
        dia = data_iso(linha.get(regra.coluna_data))
        chave = (linha.get("marca") or "", linha.get("endpoint") or "", linha.get("versão") or "")
        valores = {onde: situacao(linha.get(coluna)) for onde, (coluna, _, _) in ONDE.items()}
        if not dia or not chave[1] or None in valores.values():
            leitura.nao_entendidas += 1
            continue
        dias.add(dia)
        acompanhadas[dia[:7]].add(chave)
        if dia > mais_novo:
            mais_novo = dia
            do_ultimo_dia.clear()
        if dia == mais_novo:
            do_ultimo_dia[chave] = VersaoDoDia(*chave, prevista=data_iso(linha.get(regra.coluna_prazo)),
                                               diretorio=valores["diretorio"], producao=valores["producao"], dia=dia)
        for onde, valor in valores.items():
            if valor == "NC":
                fora[(onde, dia[:7])].add(chave)
                dias_fora[(onde, chave)].add(dia)
                prazos.setdefault(chave, data_iso(linha.get(regra.coluna_prazo)))
    leitura.versoes = sorted(do_ultimo_dia.values(), key=lambda versao: (versao.marca, versao.endpoint, versao.versao))
    singular, plural = regra.objeto
    for mes, chaves in acompanhadas.items():
        motivos = []
        for onde, (_, rotulo, local) in ONDE.items():
            if fora.get((onde, mes)):
                n = len(fora[(onde, mes)])
                motivos.append(Motivo(rotulo, "NC", f"{_plural(n, singular, plural)} fora do prazo de {regra.acao} "
                                                    f"{local} em algum dia do mês, de {_milhar(len(chaves))} "
                                                    "acompanhadas"))
        leitura.mes(mes).motivos.extend(motivos or [Motivo(
            "Tabela diária", "C", f"{_plural(len(chaves), singular, plural)} acompanhadas, nenhuma fora do prazo de "
                                  f"{regra.acao} no Diretório nem em produção")])
    if not dias:
        return
    ordenados = sorted(dias)
    ultimo = ordenados[-1]
    for (onde, chave), quando in sorted(dias_fora.items()):
        if ultimo not in quando:
            continue
        inicio = len(ordenados) - 1
        while inicio > 0 and ordenados[inicio - 1] in quando:
            inicio -= 1
        marca, endpoint, versao = chave
        _, rotulo, local = ONDE[onde]
        rota = limpar(endpoint, 120)
        leitura.em_aberto.append(EmAberto(
            tipo=f"{regra.tipo}_{onde}", rota=rota,
            titulo=limpar(f"{rota}: {singular} fora do prazo de {regra.acao} {local}", 200),
            nome=limpar(f"{rota} {versao} ({marca or 'sem marca'}): fora do prazo de {regra.acao} {local}", 200),
            descricao=limpar(f"Fora do prazo desde {_dia_br(ordenados[inicio])}, prazo previsto em "
                             f"{_dia_br(prazos.get(chave))} · aba {aba} do painel {PAINEL}", TAMANHO_DESCRICAO),
            referencia=limpar(f"{regra.tipo}_{onde}:{marca}|{endpoint}|{versao}", 300), marca=marca or None,
            desde=ordenados[inicio], prazo=prazos.get(chave), visual=visual))


# --- leitores das abas ------------------------------------------------------------

SITUACAO_PIVO = ("noncompliance_date", "conta_conformidade_conglomerado (custom)")


def ler_publicacao(visuais: list[VisualCsv], conglomerados: frozenset[str]) -> LeituraAba:
    """2.2 I: a situação do mês; Diretório, Ambiente Produtivo e Marco por organização; os agrupamentos do marco; a
    tabela diária."""
    leitura = LeituraAba()
    _situacao_mensal(leitura, _achar(visuais, SITUACAO_PIVO, "da situação do mês"), conglomerados,
                     "noncompliance_date", "conta_conformidade_conglomerado (custom)")
    visual = _achar(visuais, ("mês análise", "organização", "diretório", "ambiente produtivo", "marco"),
                    "da situação por organização")
    _por_dimensao(leitura, visual, conglomerados, coluna_mes="mês análise", coluna_quem="organização",
                  quem=("organização", "organizações"),
                  dimensoes={"diretório": "Diretório", "ambiente produtivo": "Ambiente produtivo", "marco": "Marco"})
    _marco(leitura, _achar(visuais, ("mês analise", "marco", "agrupamento", "status conglomerado"), "do marco"),
           conglomerados)
    _diaria(leitura, _achar(visuais, ("marca", "endpoint", "versão", PUBLICACAO.coluna_data, "status diretório",
                                      "status ambiente produtivo"), "da tabela diária"),
            conglomerados, PUBLICACAO, "2.2.I")
    return leitura


def _marco(leitura: LeituraAba, visual: VisualCsv, conglomerados: frozenset[str]) -> None:
    """Os agrupamentos de APIs de cada marco no mês, pela situação do conglomerado."""
    por_marco: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for linha in _linhas(leitura, visual, conglomerados):
        mes, valor = mes_iso(linha.get("mês analise")), situacao(linha.get("status conglomerado"))
        if not mes or valor is None:
            leitura.nao_entendidas += 1
            continue
        por_marco[(mes, linha.get("marco") or "Marco")].append((linha.get("agrupamento") or "sem nome", valor))
    for (mes, marco), valores in sorted(por_marco.items()):
        nao_conformes = [nome for nome, valor in valores if valor == "NC"]
        if nao_conformes:
            texto = (f"{marco}: {_milhar(len(nao_conformes))} de {_plural(len(valores), 'agrupamento', 'agrupamentos')}"
                     f" de APIs não conformes ({_lista(nao_conformes)})")
        else:
            texto = f"{marco}: {_plural(len(valores), 'agrupamento', 'agrupamentos')} de APIs, todos conformes"
        leitura.mes(mes).motivos.append(Motivo("Marco", "NC" if nao_conformes else "C", texto))


def ler_fvp(visuais: list[VisualCsv], conglomerados: frozenset[str]) -> LeituraAba:
    """2.2 II: a situação do mês e os chamados de FVP do mês, com os fora do prazo."""
    leitura = LeituraAba()
    _situacao_mensal(leitura, _achar(visuais, ("dt_reference_month", "custom_conformidade_conglomerado (custom)"),
                                     "da situação do mês"),
                     conglomerados, "dt_reference_month", "custom_conformidade_conglomerado (custom)")
    visual = _achar(visuais, ("mês analise", "qtd tickets", "qtde fora", "% fora"), "dos chamados do mês")
    for linha in _linhas(leitura, visual, conglomerados):
        mes, total, fora = mes_iso(linha.get("mês analise")), inteiro(linha.get("qtd tickets")), \
            inteiro(linha.get("qtde fora"))
        fracao = _fracao(linha.get("% fora"))
        if not mes or total is None or fora is None:
            leitura.nao_entendidas += 1
            continue
        parte = f" ({pct(fracao * 100)})" if fracao is not None else ""
        leitura.mes(mes).motivos.append(Motivo(
            "Chamados de FVP", "NC" if fora else "C",
            f"{_plural(total, 'chamado de FVP', 'chamados de FVP')} no mês, {_milhar(fora)} fora do prazo{parte}"))
    return leitura


def ler_modalidades(visuais: list[VisualCsv], conglomerados: frozenset[str]) -> LeituraAba:
    """2.2 III: a situação do mês e as verificações de cada marca e papel. A verificação não conforme do último mês
    fica em aberto."""
    leitura = LeituraAba()
    _situacao_mensal(leitura, _achar(visuais, ("mes_analise", "custom_conformidade_conglomerado (custom)"),
                                     "da situação do mês"),
                     conglomerados, "mes_analise", "custom_conformidade_conglomerado (custom)")
    visual = _achar(visuais, ("mês análise", "marca", "papel", "resultado da verificação", "status"),
                    "das verificações por marca e papel")
    contagem: dict[str, Counter] = defaultdict(Counter)
    nao_conformes: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for linha in _linhas(leitura, visual, conglomerados):
        mes, valor = mes_iso(linha.get("mês análise")), situacao(linha.get("status"))
        if not mes or valor is None:
            leitura.nao_entendidas += 1
            continue
        contagem[mes][valor] += 1
        if valor == "NC":
            nao_conformes[mes].append((linha.get("marca") or "sem marca", linha.get("papel") or "",
                                       linha.get("resultado da verificação") or "sem resultado"))
    for mes, conta in contagem.items():
        total, nc = sum(conta.values()), conta["NC"]
        resumo = (f"{_plural(total, 'verificação', 'verificações')} de modalidade, "
                  + (f"{_milhar(nc)} não {'conforme' if nc == 1 else 'conformes'}" if nc else "todas conformes"))
        motivos = [Motivo("Verificações", "NC" if nc else "C", resumo)]
        unicos = list(dict.fromkeys(nao_conformes[mes]))
        motivos += [Motivo("Modalidade", "NC", limpar(f"{marca}{f' · {papel}' if papel else ''}: {resultado}", 300))
                    for marca, papel, resultado in unicos[:MOTIVOS_LISTADOS]]
        if len(unicos) > MOTIVOS_LISTADOS:
            motivos.append(Motivo("Modalidade", "NC", f"e mais {_milhar(len(unicos) - MOTIVOS_LISTADOS)}"))
        leitura.mes(mes).motivos.extend(motivos)
    if contagem:
        ultimo = max(contagem)
        for marca, papel, resultado in dict.fromkeys(nao_conformes[ultimo]):
            rota = limpar(resultado, 120)
            leitura.em_aberto.append(EmAberto(
                tipo="modalidade", rota=rota, titulo=limpar(f"Modalidade de participação: {rota}", 200),
                nome=limpar(f"{marca}{f' · {papel}' if papel else ''}: {resultado}", 200),
                descricao=limpar(f"Verificação não conforme em {mes_br(ultimo)} · aba 2.2.III do painel {PAINEL}",
                                 TAMANHO_DESCRICAO),
                referencia=limpar(f"modalidade:{marca}|{papel}|{resultado}", 300), marca=marca, desde=f"{ultimo}-01",
                prazo=None, visual=visual))
    return leitura


def ler_retirada(visuais: list[VisualCsv], conglomerados: frozenset[str]) -> LeituraAba:
    """2.2 IV: a situação do mês, Diretório e Ambiente Produtivo por marca e a tabela diária."""
    leitura = LeituraAba()
    _situacao_mensal(leitura, _achar(visuais, SITUACAO_PIVO, "da situação do mês"), conglomerados,
                     "noncompliance_date", "conta_conformidade_conglomerado (custom)")
    visual = _achar(visuais, ("mês análise", "marca", "diretório", "ambiente produtivo"), "da situação por marca",
                    sem=("endpoint",))
    _por_dimensao(leitura, visual, conglomerados, coluna_mes="mês análise", coluna_quem="marca",
                  quem=("marca", "marcas"),
                  dimensoes={"diretório": "Diretório", "ambiente produtivo": "Ambiente produtivo"})
    _diaria(leitura, _achar(visuais, ("marca", "endpoint", "versão", RETIRADA.coluna_data, "status diretório",
                                      "status ambiente produtivo"), "da tabela diária"),
            conglomerados, RETIRADA, "2.2.IV")
    return leitura


def ler_atendimento(visuais: list[VisualCsv], conglomerados: frozenset[str]) -> LeituraAba:
    """2.3: a situação do mês e os chamados, o percentual dentro do SLA e os acima do dobro do prazo."""
    leitura = LeituraAba()
    coluna = "novo_desconformidade conglomerado (superior sla) (custom)"
    _situacao_mensal(leitura, _achar(visuais, ("dt_reference_month", coluna), "da situação do mês",
                                     preferidas=COLUNAS_CONGLOMERADO),
                     conglomerados, "dt_reference_month", coluna)
    visual = _achar(visuais, ("mês de análise", "qtd tickets", "% mês", "total acima do dobro"),
                    "dos chamados do mês", preferidas=COLUNAS_CONGLOMERADO)
    for linha in _linhas(leitura, visual, conglomerados):
        mes, total, dobro = mes_iso(linha.get("mês de análise")), inteiro(linha.get("qtd tickets")), \
            inteiro(linha.get("total acima do dobro"))
        dentro = _fracao(linha.get("% mês"))
        if not mes or total is None or dobro is None or dentro is None:
            leitura.nao_entendidas += 1
            continue
        leitura.mes(mes).motivos.append(Motivo(
            "Chamados", leitura.mes(mes).situacao,
            f"{_plural(total, 'chamado', 'chamados')} no mês, {pct(dentro * 100)} dentro do SLA e "
            f"{_milhar(dobro)} acima do dobro do prazo"))
    return leitura


def ler_jornada(visuais: list[VisualCsv], conglomerados: frozenset[str]) -> LeituraAba:
    """2.6.1: a situação de cada ciclo no mês e as jornadas com chamados fora do prazo. A tabela de chamados, com o
    título e o analista, não é lida."""
    leitura = LeituraAba()
    coluna = "desconformidade conglomerado (custom)"
    visual = _achar(visuais, ("ciclo", "dt_analisys_month", coluna), "da situação por ciclo", sem=("marca",))
    ciclos: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for linha in _linhas(leitura, visual, conglomerados):
        mes, valor = mes_iso(linha.get("dt_analisys_month")), situacao(linha.get(coluna))
        if not mes or valor is None:
            leitura.nao_entendidas += 1
            continue
        ciclos[mes].append((linha.get("ciclo") or "sem ciclo", valor))
    for mes, valores in ciclos.items():
        atual = leitura.mes(mes)
        atual.situacao = "NC" if any(valor == "NC" for _, valor in valores) else "C"
        atual.motivos += [Motivo("Ciclo", valor, f"{ciclo}: {_texto_situacao(valor)}")
                          for ciclo, valor in sorted(dict.fromkeys(valores))]
    visual = _achar(visuais, ("ciclo", "marca", "papel", "segmento", "dt_analisys_month", "desconformidade",
                              "qtd tickets (fora)"), "das jornadas por marca, papel e segmento",
                    sem=("título", "analista"))
    jornadas: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
    for linha in _linhas(leitura, visual, conglomerados):
        mes, valor, fora = mes_iso(linha.get("dt_analisys_month")), situacao(linha.get("desconformidade")), \
            inteiro(linha.get("qtd tickets (fora)"))
        if not mes or valor is None:
            leitura.nao_entendidas += 1
            continue
        descricao = " · ".join(filter(None, (linha.get("ciclo"), linha.get("marca"),
                                             " ".join(filter(None, (linha.get("papel"), linha.get("segmento")))))))
        jornadas[mes].append((descricao, valor, fora or 0))
    for mes, valores in jornadas.items():
        nao_conformes = [(descricao, fora) for descricao, valor, fora in valores if valor == "NC"]
        resumo = (f"{_plural(len(valores), 'jornada avaliada', 'jornadas avaliadas')} (ciclo, marca, papel e "
                  "segmento), " + (f"{_milhar(len(nao_conformes))} não "
                                   f"{'conforme' if len(nao_conformes) == 1 else 'conformes'}"
                                   if nao_conformes else "todas conformes"))
        motivos = [Motivo("Jornadas", "NC" if nao_conformes else "C", resumo)]
        motivos += [Motivo("Jornada", "NC",
                           f"{descricao}: {_plural(fora, 'chamado fora do prazo', 'chamados fora do prazo')}")
                    for descricao, fora in nao_conformes[:MOTIVOS_LISTADOS]]
        if len(nao_conformes) > MOTIVOS_LISTADOS:
            motivos.append(Motivo("Jornada", "NC", f"e mais {_milhar(len(nao_conformes) - MOTIVOS_LISTADOS)}"))
        leitura.mes(mes).motivos.extend(motivos)
    return leitura


LEITORES: dict[str, Callable[[list[VisualCsv], frozenset[str]], LeituraAba]] = {
    "2.2.I": ler_publicacao,
    "2.2.II": ler_fvp,
    "2.2.III": ler_modalidades,
    "2.2.IV": ler_retirada,
    "2.3": ler_atendimento,
    "2.6.I": ler_jornada,
}


# --- o item na tela (#13) ---------------------------------------------------------

def detalhe_do_item(conn: sqlite3.Connection, codigo: str) -> dict | None:
    """O item do manual com, por mês (do mais recente), o veredito oficial, a situação no painel de
    desconformidades com os motivos e a prévia, e o degrau da consequência com os planos de adequação (#43). None
    para o item que nenhum dos lados conhece."""
    item = conn.execute("SELECT * FROM item_manual WHERE codigo = ?", (codigo,)).fetchone()
    painel = {linha["mes"]: linha for linha in conn.execute(
        "SELECT * FROM desconformidade_mensal WHERE item = ?", (codigo,))}
    consequencia = consequencia_do_item(conn, codigo)
    if item is None and not painel and not consequencia["planos"]:
        return None
    oficial = {linha["mes"]: linha["situacao"] for linha in conn.execute(
        "SELECT mes, situacao FROM veredito_mensal WHERE item = ?", (codigo,))}
    previa = {linha["mes"]: {"situacao": linha["situacao"], "motivo": linha["motivo"]} for linha in conn.execute(
        "SELECT mes, situacao, motivo FROM previa_item WHERE item = ?", (codigo,))}
    meses = sorted(set(painel) | set(oficial) | set(previa), reverse=True)
    leitura = conn.execute(
        "SELECT l.*, d.nome AS dashboard FROM desconformidade_leitura_painel l "
        "LEFT JOIN dashboard d ON d.id = l.dashboard_id WHERE l.item = ?", (codigo,)).fetchone()
    return {
        "codigo": codigo,
        "nome": item["nome"] if item else None,
        "escopo": item["escopo"] if item else None,
        "situacao_atual": item["situacao_atual"] if item else None,
        "meses": [{
            "mes": mes,
            "veredito": oficial.get(mes),
            "painel": painel[mes]["situacao"] if mes in painel else None,
            "motivos": json.loads(painel[mes]["motivos"]) if mes in painel else [],
            "previa": previa.get(mes),
        } for mes in meses],
        "painel": None if leitura is None else {
            "aba": leitura["nome_aba"] or leitura["aba"], "dashboard": leitura["dashboard"] or PAINEL,
            "exportado_em": leitura["exportado_em"], "lido_em": leitura["lido_em"], "erro": leitura["erro"]},
        "consequencia": consequencia,
    }


# --- coletor ----------------------------------------------------------------------

class ParametrosDesconformidades(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dashboard: str = Field(PAINEL, min_length=1)                       # nome no QuickSight
    conglomerados: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1)   # como o painel escreve
    meses_aderencia: int = Field(3, ge=1, le=24)                       # janela da aderência, do mês mais recente


class ColetorDesconformidades:
    """O porquê de cada item do Manual de Monitoramento por mês, pelo painel de desconformidades do QuickSight."""

    exemplo = False
    grupo = GRUPO

    def __init__(self, fonte_id: str, fonte: FonteConfig, *, diretorio: Path | None = None) -> None:
        self.fonte_id = fonte_id
        self.parametros = ParametrosDesconformidades.model_validate(dict(fonte.parametros))
        self.diretorio = diretorio

    def _pasta(self) -> Path:
        return self.diretorio or diretorio_dados()

    def _escopo(self, aba: str) -> str:
        return f"{self.fonte_id}:quicksight/{aba}"

    # --- coleta

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        """Grava cada aba e devolve o retrato do que está em aberto nela. A aba que não deu para ler fica com o erro,
        os meses e os incidentes dela ficam como estavam."""
        informar_progresso("Lendo o painel de desconformidades do QuickSight")
        momento = para_iso(agora)
        resultado = ResultadoColeta()
        dashboard = dashboard_por_nome(conn, self.parametros.dashboard)
        visuais = visuais_exportados(conn, self._pasta(), dashboard["id"]) if dashboard else []
        por_aba: dict[str, list[VisualCsv]] = defaultdict(list)
        for visual in visuais:
            if aba := aba_do_painel(visual.aba):
                por_aba[aba].append(visual)
        conhecidos = {linha[0] for linha in conn.execute("SELECT codigo FROM item_manual")}
        conglomerados = frozenset(_normal(nome) for nome in self.parametros.conglomerados)
        for aba, ler in LEITORES.items():
            item = item_da_aba(aba, conhecidos)
            nome_aba = por_aba[aba][0].aba if por_aba.get(aba) else None
            try:
                if dashboard is None:
                    raise ErroPainel(f'o dashboard "{self.parametros.dashboard}" ainda não apareceu na lista do '
                                     "QuickSight")
                if not visuais:
                    raise ErroPainel(f'o dashboard "{self.parametros.dashboard}" ainda não foi exportado pelo '
                                     "QuickSight")
                if not por_aba.get(aba):
                    raise ErroPainel("o painel não tem a aba")
                leitura = ler(por_aba[aba], conglomerados)
                if not leitura.meses:
                    raise ErroPainel("a aba veio sem nenhum mês entendido")
            except (ErroPainel, OSError, UnicodeDecodeError, csv.Error) as erro:
                texto = limpar(str(erro) or type(erro).__name__, TAMANHO_DESCRICAO)
                log.warning("Painel de desconformidades (aba %s) não foi lido: %s", aba, texto)
                conn.execute(
                    "INSERT INTO desconformidade_leitura_painel (aba, item, nome_aba, erro, lido_em) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT (aba) DO UPDATE SET item = excluded.item, "
                    "nome_aba = coalesce(excluded.nome_aba, nome_aba), erro = excluded.erro, lido_em = excluded.lido_em",
                    (aba, item, nome_aba, texto, momento))
                continue
            self._gravar(conn, aba, item, leitura, dashboard["id"], momento)
            inicio, fim = leitura.periodo()
            exportados = [visual.exportado_em for visual in leitura.visuais if visual.exportado_em]
            conn.execute(
                "INSERT OR REPLACE INTO desconformidade_leitura_painel (aba, item, nome_aba, dashboard_id, visuais, "
                "linhas, nao_entendidas, outros_conglomerados, inicio, fim, exportado_em, erro, lido_em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                (aba, item, nome_aba, dashboard["id"], len(leitura.visuais), leitura.linhas, leitura.nao_entendidas,
                 leitura.outros_conglomerados, inicio, fim, min(exportados, default=None), momento))
            if leitura.nao_entendidas:
                log.warning("Painel de desconformidades (aba %s): %d linhas não entendidas", aba,
                            leitura.nao_entendidas)
            resultado.retratos.append((self._escopo(aba), [self._deteccao(item, aberto)
                                                           for aberto in leitura.em_aberto]))
        return resultado

    def _gravar(self, conn: sqlite3.Connection, aba: str, item: str, leitura: LeituraAba, dashboard_id: str,
                momento: str) -> None:
        """Os meses lidos substituem os mesmos meses do item; os anteriores ficam, para o histórico não sumir quando
        saem do painel. A outra grafia do item (gravada antes de o veredito conhecer o item) sai."""
        outras = [possivel for possivel in itens_possiveis(aba) if possivel != item]
        if outras:
            conn.execute(f"DELETE FROM desconformidade_mensal WHERE item IN ({','.join('?' * len(outras))})", outras)
        inicio, fim = leitura.periodo()
        conn.execute("DELETE FROM desconformidade_mensal WHERE item = ? AND mes BETWEEN ? AND ?", (item, inicio, fim))
        conn.executemany(
            "INSERT INTO desconformidade_mensal (item, mes, situacao, motivos, aba, dashboard_id, lido_em) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(item, mes, dados.situacao, json.dumps([m.como_dict() for m in dados.motivos], ensure_ascii=False), aba,
              dashboard_id, momento) for mes, dados in sorted(leitura.meses.items())])
        if leitura.versoes is not None:
            conn.execute(f"DELETE FROM desconformidade_versao WHERE item IN ({','.join('?' * (len(outras) + 1))})",
                         [item, *outras])
            conn.executemany(
                "INSERT INTO desconformidade_versao (item, marca, endpoint, versao, prevista, diretorio, producao, "
                "dia, dashboard_id, lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(item, v.marca, v.endpoint, v.versao, v.prevista, v.diretorio, v.producao, v.dia, dashboard_id,
                  momento) for v in leitura.versoes])

    def _deteccao(self, item: str, aberto: EmAberto) -> Deteccao:
        return Deteccao(origem=self.fonte_id, rota=aberto.rota, tipo=aberto.tipo, titulo=aberto.titulo,
                        nome=aberto.nome, descricao=aberto.descricao, marca=aberto.marca, evidencia_tipo="quicksight",
                        evidencia_id=f"{aberto.visual.dashboard_id}/{aberto.visual.id}",
                        prazo_regulatorio=aberto.prazo, item=item, referencia=aberto.referencia,
                        ocorrido_em=aberto.desde)

    # --- métricas

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        """Completude = abas lidas ÷ 6. Aderência = itens e meses conformes ÷ avaliados no painel, nos últimos
        `meses_aderencia` meses. Só entra na completude a aba lida sem erro na última coleta."""
        estados = {linha["aba"]: linha for linha in conn.execute("SELECT * FROM desconformidade_leitura_painel")}
        lidas = [aba for aba in LEITORES if aba in estados and estados[aba]["erro"] is None]
        lacunas: list[str] = []
        avisos: list[str] = []
        observacoes: list[str] = []
        detalhes: dict = {}
        for aba in LEITORES:
            estado, onde = estados.get(aba), f"Aba {aba} do painel"
            if estado is None:
                lacunas.append(f"{onde}: ainda não lida")
            elif estado["erro"]:
                lacunas.append(f"{onde}: {estado['erro']}")
            else:
                if estado["nao_entendidas"]:
                    linhas = _plural(estado["nao_entendidas"], "linha não entendida", "linhas não entendidas")
                    lacunas.append(f"{onde}: {linhas}")
                if estado["outros_conglomerados"]:
                    linhas = _plural(estado["outros_conglomerados"], "linha de outro conglomerado",
                                     "linhas de outro conglomerado")
                    avisos.append(f"{onde}: {linhas} de fora; se for o Dream Bank escrito de outro jeito, inclua o "
                                  "nome em parametros.conglomerados")
        dashboard = dashboard_por_nome(conn, self.parametros.dashboard)
        if dashboard is not None:
            if not dashboard["ingestao_ativa"]:
                avisos.append(f'O painel "{self.parametros.dashboard}" está com a ingestão desligada na tela Coletas '
                              "do QuickSight: os dados dele não se atualizam")
            self._abas_de_fora(conn, dashboard["id"], avisos, observacoes)
        aderencia_tipo, aderencia = "contagem", None
        if lidas:
            aderencia_tipo, aderencia = self._aderencia(conn, detalhes, observacoes)
            self._conferir_veredito(conn, detalhes, avisos, observacoes)
        detalhes.update(lacunas=lacunas, avisos=avisos, observacoes=observacoes, abas_lidas=len(lidas))
        return MetricasFonte.por_razao(len(lidas), len(LEITORES), aderencia_tipo, aderencia=aderencia,
                                       detalhes=detalhes)

    def _abas_de_fora(self, conn: sqlite3.Connection, dashboard_id: str, avisos: list[str],
                      observacoes: list[str]) -> None:
        nomes = [linha[0] for linha in conn.execute(
            "SELECT aba, min(aba_ordem) AS ordem FROM dashboard_visual WHERE dashboard_id = ? AND presente = 1 "
            "GROUP BY aba ORDER BY ordem, aba", (dashboard_id,))]
        for nome in nomes:
            aba = aba_do_painel(nome)
            if aba in ABAS_DE_OUTRA_FONTE:
                observacoes.append(f"Aba {aba} não lida aqui: {ABAS_DE_OUTRA_FONTE[aba]}")
            elif aba is not None and aba not in LEITORES:
                avisos.append(f'A aba "{nome}" do painel não é lida pelo Sentinela')

    def _aderencia(self, conn: sqlite3.Connection, detalhes: dict, observacoes: list[str]) -> tuple[str, float | None]:
        (fim,) = conn.execute("SELECT max(mes) FROM desconformidade_mensal WHERE situacao IS NOT NULL").fetchone()
        if not fim:
            return "contagem", None
        inicio = mes_menos(fim, self.parametros.meses_aderencia - 1)
        linhas = conn.execute("SELECT item, mes, situacao FROM desconformidade_mensal "
                              "WHERE situacao IS NOT NULL AND mes BETWEEN ? AND ?", (inicio, fim)).fetchall()
        avaliados, conformes = len(linhas), sum(linha["situacao"] == "C" for linha in linhas)
        ultimo = sorted((linha for linha in linhas if linha["mes"] == fim), key=lambda linha: ordem_item(linha["item"]))
        nao_conformes = [linha["item"] for linha in ultimo if linha["situacao"] == "NC"]
        detalhes["painel"] = {"de": inicio, "ate": fim, "avaliados": avaliados, "conformes": conformes,
                              "nao_conformes_no_mes": nao_conformes}
        texto = (f"Painel de {mes_br(fim)}: {_milhar(len(ultimo) - len(nao_conformes))} de "
                 f"{_plural(len(ultimo), 'item conforme', 'itens conformes')}")
        observacoes.append(texto + (f"; não conformes: {', '.join(nao_conformes)}" if nao_conformes else ""))
        return "calculada", conformes / avaliados

    def _conferir_veredito(self, conn: sqlite3.Connection, detalhes: dict, avisos: list[str],
                           observacoes: list[str]) -> None:
        """A situação do mês no painel contra o veredito oficial (#31) do mesmo item e mês."""
        linhas = conn.execute(
            "SELECT d.item, d.mes, d.situacao, v.situacao AS oficial FROM desconformidade_mensal d "
            "JOIN veredito_mensal v ON v.item = d.item AND v.mes = d.mes WHERE d.situacao IS NOT NULL "
            "ORDER BY d.mes DESC").fetchall()
        divergentes = [linha for linha in linhas if linha["situacao"] != linha["oficial"]]
        detalhes["conferencia_veredito"] = {"conferidos": len(linhas), "divergentes": len(divergentes)}
        if divergentes:
            avisos.append(_plural(len(divergentes), "mês do painel diverge", "meses do painel divergem")
                          + " do veredito oficial (item e mês)")
            avisos.extend(f"Item {linha['item']} em {mes_br(linha['mes'])}: {_texto_situacao(linha['situacao'])} no "
                          f"painel e {_texto_situacao(linha['oficial'])} no veredito"
                          for linha in divergentes[:EXEMPLOS_LISTADOS])
        elif linhas:
            observacoes.append(f"Conferido com o veredito oficial: {_plural(len(linhas), 'mês bate', 'meses batem')} "
                               "(item e mês)")

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """A leitura de cada aba do painel, com o erro de quem não deu para ler."""
        lidas = {linha["aba"]: linha for linha in conn.execute("SELECT * FROM desconformidade_leitura_painel")}
        itens = []
        for aba in LEITORES:
            linha = lidas.get(aba)
            itens.append(secoes.leitura_do_painel(
                conn, aba, f"Aba {aba}", linha, aba=linha["nome_aba"] if linha else None,
                item_manual=linha["item"] if linha else None,
                outros_conglomerados=linha["outros_conglomerados"] if linha else None))
        colunas = [*secoes.COLUNAS_LEITURA[:2],
                   secoes.coluna("item_manual", "Item do manual"),
                   *secoes.COLUNAS_LEITURA[2:],
                   secoes.coluna("outros_conglomerados", "Outros conglomerados", "numero",
                                 "Linhas de outro conglomerado, deixadas de fora")]
        return secoes.visao_de_leituras(itens, rotulo_item="Aba", colunas=colunas)

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        return secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)
