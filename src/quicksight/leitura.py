"""Leitura dos CSVs que o coletor do QuickSight já exportou (#11), para as fontes que dependem dele (#12 a #15).

Não abre o navegador nem acessa a rede: lê as tabelas `dashboard` e `dashboard_visual` (e, da safra corrente,
`dashboard_safra` e `dashboard_safra_visual`) e os arquivos em `data/quicksight/`. O dashboard é achado pelo nome,
e o visual, pelas colunas do CSV: o título do visual o autor do painel muda sem aviso, as colunas mudam menos. As colunas ficam em minúsculas.
"""

from __future__ import annotations

import csv
import math
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path


class ErroPainel(ValueError):
    """O painel ainda não dá para ler: não foi visto, não foi exportado ou não tem o visual esperado."""


@dataclass(frozen=True)
class VisualCsv:
    dashboard_id: str
    id: str
    aba: str
    nome: str
    arquivo: Path                 # caminho absoluto do CSV mais recente
    colunas: tuple[str, ...]      # em minúsculas, na ordem do CSV
    exportado_em: str | None
    variante: str = ""            # na safra corrente, o valor do controle de variantes (#39)


def dashboard_por_nome(conn: sqlite3.Connection, nome: str) -> sqlite3.Row | None:
    """O dashboard visível com esse nome; com nome repetido, o exportado mais recentemente."""
    return conn.execute(
        "SELECT id, nome, exportado_em, ingestao_ativa FROM dashboard WHERE nome = ? AND visivel = 1 "
        "ORDER BY exportado_em IS NULL, exportado_em DESC, id LIMIT 1", (nome,)).fetchone()


RE_DATA_ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})")
RE_DATA_BR = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})")


# --- números e datas dos CSVs ----------------------------------------------------

def data_iso(texto: str | None) -> str | None:
    """'2026-11-15 00:00:00' ou '15/11/2026' viram '2026-11-15'."""
    texto = (texto or "").strip()
    if achado := RE_DATA_ISO.match(texto):
        ano, mes, dia = achado.groups()
    elif achado := RE_DATA_BR.match(texto):
        dia, mes, ano = achado.groups()
    else:
        return None
    try:
        return date(int(ano), int(mes), int(dia)).isoformat()
    except ValueError:
        return None


def numero(texto: str | None) -> float | None:
    """'88.08', '88,08', '1.234,5' ou '97,85%'."""
    texto = (texto or "").replace("%", "").strip()
    if "," in texto and "." in texto:
        texto = texto.replace(".", "").replace(",", ".")
    elif "," in texto:
        texto = texto.replace(",", ".")
    try:
        valor = float(texto)
    except ValueError:
        return None
    return valor if math.isfinite(valor) else None


def inteiro(texto: str | None) -> int | None:
    valor = numero(texto)
    return round(valor) if valor is not None else None


def pct(valor: float) -> str:
    """97.85 vira '97,85%'; 95.0 vira '95%'."""
    return f"{valor:.2f}".rstrip("0").rstrip(".").replace(".", ",") + "%"


def normalizar(texto: str | None) -> str:
    """Sem acento, em minúsculas e com os espaços juntos: 'Categoria de 3º  Nível' vira 'categoria de 3o nivel'."""
    decomposto = unicodedata.normalize("NFKD", texto or "")
    return " ".join("".join(c for c in decomposto if not unicodedata.combining(c)).casefold().split())


# --- arquivos e visuais --------------------------------------------------------

def cabecalho(caminho: Path) -> tuple[str, ...]:
    with caminho.open(encoding="utf-8-sig", newline="") as arquivo:
        primeira = next(csv.reader(arquivo), [])
    return tuple(coluna.strip().casefold() for coluna in primeira)


def ler_linhas(caminho: Path) -> list[dict[str, str]]:
    """As linhas do CSV, com as colunas em minúsculas e os valores sem espaços nas pontas."""
    return list(iterar_linhas(caminho))


def iterar_linhas(caminho: Path) -> Iterator[dict[str, str]]:
    """Como `ler_linhas`, uma linha por vez: as tabelas diárias passam de 90 mil linhas."""
    with caminho.open(encoding="utf-8-sig", newline="") as arquivo:
        for linha in csv.DictReader(arquivo):
            yield {(chave or "").strip().casefold(): valor.strip() for chave, valor in linha.items()
                   if chave is not None and isinstance(valor, str)}


def visuais_exportados(conn: sqlite3.Connection, pasta: Path, dashboard_id: str) -> list[VisualCsv]:
    """Os visuais do dashboard com o CSV no disco, na ordem da tela."""
    visuais = []
    for linha in conn.execute(
            "SELECT id, aba, nome, arquivo, exportado_em FROM dashboard_visual "
            "WHERE dashboard_id = ? AND presente = 1 AND arquivo IS NOT NULL ORDER BY aba_ordem, ordem",
            (dashboard_id,)):
        caminho = pasta / linha["arquivo"]
        if not caminho.is_file():
            continue
        visuais.append(VisualCsv(dashboard_id, linha["id"], linha["aba"], linha["nome"], caminho,
                                 cabecalho(caminho), linha["exportado_em"]))
    return visuais


def visuais_da_safra(conn: sqlite3.Connection, pasta: Path, dashboard_id: str, *,
                     variante: str | None = "") -> list[VisualCsv]:
    """Os visuais da safra corrente do dashboard (#36) com o CSV no disco, na ordem da tela. Sem variantes, só os da
    passada sem variante; com `variante=None`, os de todas, cada um com a sua (#39)."""
    visuais = []
    for linha in conn.execute(
            "SELECT variante, id, aba, nome, arquivo, exportado_em FROM dashboard_safra_visual "
            "WHERE dashboard_id = ? AND arquivo IS NOT NULL AND (? IS NULL OR variante = ?) "
            "ORDER BY variante, aba_ordem, ordem", (dashboard_id, variante, variante)):
        caminho = pasta / linha["arquivo"]
        if caminho.is_file():
            visuais.append(VisualCsv(dashboard_id, linha["id"], linha["aba"], linha["nome"], caminho,
                                     cabecalho(caminho), linha["exportado_em"], linha["variante"]))
    return visuais


def safra_do_dashboard(conn: sqlite3.Connection, dashboard_id: str) -> sqlite3.Row | None:
    """A última tentativa da safra corrente do dashboard (#36): o controle, o valor publicado, o mais novo e o erro."""
    return conn.execute("SELECT * FROM dashboard_safra WHERE dashboard_id = ?", (dashboard_id,)).fetchone()


def _tem(colunas: set[str], exigida: str | tuple[str, ...]) -> bool:
    return any(c in colunas for c in exigida) if isinstance(exigida, tuple) else exigida in colunas


def achar_visual(visuais: Iterable[VisualCsv], exigidas: Iterable[str | tuple[str, ...]], *,
                 preferidas: Iterable[str] = (), sem: Iterable[str] = ()) -> VisualCsv | None:
    """O visual que tem todas as colunas exigidas (uma tupla aceita qualquer uma delas) e nenhuma coluna que
    contenha um dos textos de `sem`. Entre vários, o que tem mais colunas preferidas e, depois, menos colunas."""
    exigidas, preferidas, sem = list(exigidas), set(preferidas), tuple(sem)
    candidatos = [
        visual for visual in visuais
        if all(_tem(set(visual.colunas), e) for e in exigidas)
        and not any(texto in coluna for coluna in visual.colunas for texto in sem)
    ]
    return min(candidatos, key=lambda v: (-len(preferidas & set(v.colunas)), len(v.colunas)), default=None)
