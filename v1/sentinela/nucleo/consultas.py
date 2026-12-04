"""Consultas das telas de riscos, problemas, incidentes e triagem (#32). Nada aqui grava.

- Visibilidade: a tela mostra o dado real da fonte ou, enquanto a fonte não tem coleta real, o de exemplo
  (`origens_exemplo`, informado por quem conhece as fontes), como os cards da visão executiva. O risco de exemplo
  aparece quando a fonte do sinal está sem coleta real ou, nas condições do núcleo, quando algum problema ligado a
  ele é de fonte sem coleta real. O problema juntado em outro não aparece na lista: os incidentes dele estão no
  destino.
- Os itens do Manual de Monitoramento (`itens`: código e nome, na ordem do manual) vêm de quem chama, porque o
  núcleo não importa o domínio do manual. O item que a lista não conhece vai depois deles; "Fora do manual", no fim.
- Os filtros se combinam. Família e marca valem para o problema quando ele ou algum incidente dele tem o valor.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

from sentinela.banco import para_iso
from sentinela.nucleo.acoes import listar_acoes
from sentinela.nucleo.motor import casa_regra
from sentinela.nucleo.riscos import CONDICOES, CONDICOES_DE_SINAL, FORA_DO_MANUAL

STATUS = ("aberto", "resolvido", "fechado")
STATUS_PADRAO = ("aberto",)
SITUACOES = ("a_triar", "triado", "todos")
STATUS_INCIDENTE = ("aberto", "resolvido", "todos")
LIMITE_PADRAO = 500
LIMITE_MAXIMO = 2000
LIMITE_INCIDENTES_DETALHE = 500
AMOSTRAS_PREVIA = 5
NOME_FORA_DO_MANUAL = "Fora do manual"

_SITUACAO = "CASE f.status WHEN 'aberto' THEN 0 WHEN 'resolvido' THEN 1 ELSE 2 END"
_PRAZO = "f.prazo_regulatorio IS NULL, f.prazo_regulatorio"
ORDENS = {
    "prazo": f"{_SITUACAO}, {_PRAZO}, ultima_ocorrencia DESC, f.id DESC",
    "recente": "ultima_ocorrencia IS NULL, ultima_ocorrencia DESC, f.id DESC",
    "incidentes": "incidentes_abertos DESC, total_incidentes DESC, f.id DESC",
    "antigo": f"{_SITUACAO}, f.aberto_em, f.id",
}


class ErroFiltro(ValueError):
    pass


def _conferir(valores: Sequence[str], aceitos: Sequence[str], nome: str) -> None:
    if not valores:
        raise ErroFiltro(f"Escolha ao menos um valor de {nome}.")
    for valor in valores:
        if valor not in aceitos:
            raise ErroFiltro(f"{nome.capitalize()} inválida: {valor!r}. Use {', '.join(aceitos)}.")


def _conferir_limite(limite: int) -> None:
    if not 1 <= limite <= LIMITE_MAXIMO:
        raise ErroFiltro(f"O limite vai de 1 a {LIMITE_MAXIMO}.")


@dataclass(frozen=True)
class FiltrosProblemas:
    status: tuple[str, ...] = STATUS_PADRAO
    origem: str | None = None
    item: str | None = None  # FORA_DO_MANUAL é o problema sem item
    familia: str | None = None
    marca: str | None = None
    texto: str | None = None  # parte do nome, da rota, do tipo, da descrição ou do nome de um incidente; ou o número
    ordem: str = "prazo"
    limite: int = LIMITE_PADRAO

    def __post_init__(self) -> None:
        _conferir(self.status, STATUS, "situação")
        if self.ordem not in ORDENS:
            raise ErroFiltro(f"Ordem inválida: {self.ordem!r}. Use {', '.join(ORDENS)}.")
        _conferir_limite(self.limite)


@dataclass(frozen=True)
class FiltrosIncidentes:
    situacao: str = "todos"
    status: str = "aberto"
    origem: str | None = None
    prazo: str | None = None  # "vencido"
    texto: str | None = None
    problema: int | None = None
    limite: int = LIMITE_PADRAO

    def __post_init__(self) -> None:
        _conferir((self.situacao,), SITUACOES, "situação da triagem")
        _conferir((self.status,), STATUS_INCIDENTE, "situação")
        if self.prazo not in (None, "vencido"):
            raise ErroFiltro(f"Prazo inválido: {self.prazo!r}. Use vencido.")
        _conferir_limite(self.limite)


@dataclass(frozen=True)
class FiltrosRiscos:
    status: tuple[str, ...] = STATUS_PADRAO
    item: str | None = None
    condicao: str | None = None

    def __post_init__(self) -> None:
        _conferir(self.status, STATUS, "situação")
        if self.condicao is not None and self.condicao not in CONDICOES:
            raise ErroFiltro(f"Condição inválida: {self.condicao!r}. Use {', '.join(CONDICOES)}.")


# --- apoio ---------------------------------------------------------------------------

def _visivel(alias: str, origens_exemplo: Collection[str]) -> tuple[str, list]:
    exemplo = sorted(set(origens_exemplo))
    if not exemplo:
        return f"{alias}.exemplo = 0", []
    return (f"{alias}.exemplo = CASE WHEN {alias}.origem IN ({','.join('?' * len(exemplo))}) THEN 1 ELSE 0 END",
            exemplo)


def _risco_visivel(origens_exemplo: Collection[str]) -> tuple[str, list]:
    exemplo = sorted(set(origens_exemplo))
    if not exemplo:
        return "r.exemplo = 0", []
    marcadores = ",".join("?" * len(exemplo))
    sinais = ", ".join(f"'{condicao}'" for condicao in CONDICOES_DE_SINAL)
    return (f"(r.exemplo = 0 OR (r.condicao IN ({sinais}) AND r.origem IN ({marcadores})) "
            f"OR (r.condicao IN ('problema', 'manual') AND EXISTS (SELECT 1 FROM risco_ligacao l "
            f"JOIN problema p ON l.alvo_tipo = 'problema' AND p.id = l.alvo_id "
            f"WHERE l.risco_id = r.id AND p.origem IN ({marcadores}))))", exemplo * 2)


def _escapar_like(texto: str) -> str:
    return texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _filtro_item(coluna: str, item: str) -> tuple[str, list]:
    return (f"{coluna} IS NULL", []) if item == FORA_DO_MANUAL else (f"{coluna} = ?", [item])


def _ordem_codigo(codigo: str) -> tuple:
    numeros, _, resto = codigo.partition(" ")
    return tuple(int(p) if p.isdigit() else 0 for p in numeros.split(".")), resto, codigo


def _nomes(itens: Sequence[dict]) -> dict[str, str | None]:
    return {item["codigo"]: item.get("nome") for item in itens}


def ordenar_itens(codigos: Collection[str | None], itens: Sequence[dict]) -> list[str]:
    """Os códigos na ordem do manual; o que a lista não conhece vem depois e "Fora do manual" fica no fim."""
    posicao = {item["codigo"]: n for n, item in enumerate(itens)}
    unicos = {codigo or FORA_DO_MANUAL for codigo in codigos}
    return sorted(unicos, key=lambda c: (c == FORA_DO_MANUAL, c not in posicao, posicao.get(c, 0), _ordem_codigo(c)))


def _nome_item(codigo: str | None, nomes: dict[str, str | None]) -> str | None:
    return NOME_FORA_DO_MANUAL if codigo in (None, FORA_DO_MANUAL) else nomes.get(codigo)


def _json(texto: str | None, padrao):
    try:
        return json.loads(texto) if texto else padrao
    except ValueError:
        return padrao


# --- problemas ------------------------------------------------------------------------

def _problemas_filtrados(filtros: FiltrosProblemas, origens_exemplo: Collection[str]) -> tuple[str, list]:
    visiveis, args = _visivel("p", origens_exemplo)
    sql = [f"SELECT p.* FROM problema p WHERE p.agrupado_em IS NULL AND {visiveis}",
           f"AND p.status IN ({','.join('?' * len(filtros.status))})"]
    args += list(filtros.status)
    if filtros.origem:
        sql.append("AND p.origem = ?")
        args.append(filtros.origem)
    if filtros.item:
        condicao, extra = _filtro_item("p.item", filtros.item)
        sql.append(f"AND {condicao}")
        args += extra
    for coluna, valor in (("familia_api", filtros.familia), ("marca", filtros.marca)):
        if valor:
            sql.append(f"AND (p.{coluna} = ? OR EXISTS (SELECT 1 FROM incidente i "
                       f"WHERE i.problema_id = p.id AND i.{coluna} = ?))")
            args += [valor, valor]
    texto = (filtros.texto or "").strip()
    if texto:
        padrao = f"%{_escapar_like(texto)}%"
        numero = re.fullmatch(r"#?(\d+)", texto)
        sql.append("AND (p.titulo LIKE ? ESCAPE '\\' OR p.rota LIKE ? ESCAPE '\\' OR p.tipo LIKE ? ESCAPE '\\' "
                   "OR p.descricao LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM incidente i WHERE i.problema_id = p.id "
                   "AND i.titulo LIKE ? ESCAPE '\\')" + (" OR p.id = ?)" if numero else ")"))
        args += [padrao] * 5 + ([int(numero.group(1))] if numero else [])
    return " ".join(sql), args


def listar_problemas(conn: sqlite3.Connection, filtros: FiltrosProblemas | None = None, *,
                     origens_exemplo: Collection[str] = (), itens: Sequence[dict] = (),
                     agora: datetime | str | None = None) -> dict:
    """Problemas que passam nos filtros (até `limite`), com o total, as contagens da lista e as opções dos filtros."""
    filtros = filtros or FiltrosProblemas()
    filtrados, args = _problemas_filtrados(filtros, origens_exemplo)
    linhas = conn.execute(
        f"WITH filtrados AS ({filtrados}), estatisticas AS ("
        "  SELECT i.problema_id, count(*) AS total_incidentes, sum(i.resolvido_em IS NULL) AS incidentes_abertos, "
        "  max(i.ultima_deteccao_em) AS ultima_ocorrencia, "
        "  json_group_array(DISTINCT i.marca) FILTER (WHERE i.marca IS NOT NULL) AS marcas_incidentes "
        "  FROM incidente i JOIN filtrados f ON f.id = i.problema_id GROUP BY i.problema_id"
        "), riscos AS ("
        "  SELECT l.alvo_id AS problema_id, count(*) AS riscos_abertos FROM risco_ligacao l "
        "  JOIN risco r ON r.id = l.risco_id WHERE l.alvo_tipo = 'problema' AND r.status = 'aberto' GROUP BY l.alvo_id"
        ") SELECT f.*, coalesce(e.total_incidentes, 0) AS total_incidentes, "
        "coalesce(e.incidentes_abertos, 0) AS incidentes_abertos, e.ultima_ocorrencia, e.marcas_incidentes, "
        "coalesce(r.riscos_abertos, 0) AS riscos_abertos "
        f"FROM filtrados f LEFT JOIN estatisticas e ON e.problema_id = f.id LEFT JOIN riscos r ON r.problema_id = f.id "
        f"ORDER BY {ORDENS[filtros.ordem]} LIMIT ?",
        [*args, filtros.limite],
    ).fetchall()
    contagem = conn.execute(
        f"WITH filtrados AS ({filtrados}) SELECT count(*) AS total, "
        "coalesce(sum(f.status = 'aberto' AND f.prazo_regulatorio IS NOT NULL AND f.prazo_regulatorio < ?), 0) "
        "AS prazo_vencido, coalesce(sum(f.reincidencias > 0), 0) AS reincidentes, "
        "coalesce(sum(f.item IS NULL), 0) AS fora_do_manual FROM filtrados f",
        [*args, para_iso(agora)],
    ).fetchone()
    nomes = _nomes(itens)
    return {
        "problemas": [_problema_da_lista(linha, nomes) for linha in linhas],
        "total": contagem["total"],
        "contagens": {chave: contagem[chave] for chave in ("prazo_vencido", "reincidentes", "fora_do_manual")},
        "opcoes": _opcoes_problemas(conn, origens_exemplo, itens),
    }


def _problema_da_lista(linha: sqlite3.Row, nomes: dict[str, str | None]) -> dict:
    problema = dict(linha)
    marcas = set(_json(problema.pop("marcas_incidentes"), []))
    if problema["marca"]:
        marcas.add(problema["marca"])
    problema["marcas"] = sorted(marcas)
    problema["item_nome"] = _nome_item(problema["item"], nomes)
    return problema


def _opcoes_problemas(conn: sqlite3.Connection, origens_exemplo: Collection[str], itens: Sequence[dict]) -> dict:
    """Valores dos filtros entre os problemas visíveis, sem os outros filtros."""
    visiveis, args = _visivel("p", origens_exemplo)
    base = f"FROM problema p WHERE p.agrupado_em IS NULL AND {visiveis}"

    def valores(coluna: str) -> list[str]:
        return [linha[0] for linha in conn.execute(
            f"SELECT valor FROM (SELECT p.{coluna} AS valor {base} "
            f"UNION SELECT i.{coluna} FROM incidente i JOIN problema p ON p.id = i.problema_id "
            f"WHERE p.agrupado_em IS NULL AND {visiveis}) WHERE valor IS NOT NULL AND valor <> '' ORDER BY valor",
            [*args, *args])]

    origens = [linha[0] for linha in conn.execute(f"SELECT DISTINCT p.origem {base} ORDER BY p.origem", args)]
    codigos = [linha[0] for linha in conn.execute(f"SELECT DISTINCT p.item {base}", args)]
    nomes = _nomes(itens)
    return {"origens": origens, "familias": valores("familia_api"), "marcas": valores("marca"),
            "itens": [{"codigo": c, "nome": _nome_item(c, nomes)} for c in ordenar_itens(codigos, itens)]}


def detalhar_problema(conn: sqlite3.Connection, problema_id: int, *, itens: Sequence[dict] = ()) -> dict | None:
    """O problema com os incidentes, os juntados nele, os riscos ligados, as regras de triagem, as ações e a linha
    do tempo."""
    linha = conn.execute("SELECT * FROM problema WHERE id = ?", (problema_id,)).fetchone()
    if linha is None:
        return None
    nomes = _nomes(itens)
    problema = dict(linha)
    problema["item_nome"] = _nome_item(problema["item"], nomes)
    contagem = conn.execute("SELECT count(*) AS total, coalesce(sum(resolvido_em IS NULL), 0) AS abertos "
                            "FROM incidente WHERE problema_id = ?", (problema_id,)).fetchone()
    problema["total_incidentes"], problema["incidentes_abertos"] = contagem["total"], contagem["abertos"]
    problema["marcas"] = sorted({m for (m,) in conn.execute(
        "SELECT marca FROM incidente WHERE problema_id = ? AND marca IS NOT NULL "
        "UNION SELECT marca FROM problema WHERE id = ? AND marca IS NOT NULL", (problema_id, problema_id))})
    incidentes = [dict(i) for i in conn.execute(
        "SELECT id, chave, escopo, origem, rota, tipo, titulo, descricao, familia_api, marca, evidencia_tipo, "
        "evidencia_id, referencia, item, triado_por, regra_triagem_id, triado_em, ocorrido_em, prazo_regulatorio, "
        "detectado_em, ultima_deteccao_em, resolvido_em, resolvido_por FROM incidente WHERE problema_id = ? "
        "ORDER BY resolvido_em IS NOT NULL, prazo_regulatorio IS NULL, prazo_regulatorio, ocorrido_em DESC, id DESC "
        "LIMIT ?", (problema_id, LIMITE_INCIDENTES_DETALHE))]
    destino = None
    if problema["agrupado_em"] is not None:
        achado = conn.execute("SELECT id, titulo, status, origem FROM problema WHERE id = ?",
                              (problema["agrupado_em"],)).fetchone()
        destino = dict(achado) if achado else None
    agrupados = [dict(g) for g in conn.execute(
        "SELECT id, titulo, rota, tipo, descricao FROM problema WHERE agrupado_em = ? ORDER BY id", (problema_id,))]
    riscos = [_risco_curto(r, nomes) for r in conn.execute(
        "SELECT r.*, l.por, l.ligado_em FROM risco r JOIN risco_ligacao l ON l.risco_id = r.id "
        "WHERE l.alvo_tipo = 'problema' AND l.alvo_id = ? ORDER BY r.status <> 'aberto', r.id", (problema_id,))]
    regras = [dict(r) for r in conn.execute(
        "SELECT r.id, r.texto, r.categoria, r.ativa, r.usuario, r.criada_em, "
        "(SELECT count(*) FROM incidente i WHERE i.regra_triagem_id = r.id) AS pegos "
        "FROM regra_triagem r WHERE r.problema_id = ? ORDER BY r.id", (problema_id,))]
    acoes = listar_acoes(conn, "problema", problema_id)
    return {
        "problema": problema,
        "incidentes": incidentes,
        "destino": destino,
        "agrupados": agrupados,
        "riscos": riscos,
        "regras": regras,
        "acoes": acoes,
        "linha_do_tempo": _linha_do_tempo_problema(conn, problema, incidentes, acoes),
    }


def _risco_curto(linha: sqlite3.Row, nomes: dict[str, str | None]) -> dict:
    risco = dict(linha)
    risco["referencias"] = _json(risco["referencias"], [])
    risco["item_nome"] = _nome_item(risco["item"], nomes)
    return risco


_ORDEM_EVENTO = {"problema_criado": 0, "incidente_detectado": 1, "evento": 2, "incidente_resolvido": 3,
                 "acao_manual": 4}


def _linha_do_tempo_problema(conn: sqlite3.Connection, problema: dict, incidentes: list[dict],
                             acoes: list[dict]) -> list[dict]:
    """A criação, a detecção e a resolução dos incidentes, os eventos da automação (reaberto, resolvido) e as ações,
    em ordem cronológica."""
    eventos: list[dict] = [{"tipo": "problema_criado", "em": problema["criado_em"], "por": problema["criado_por"]}]
    for incidente in incidentes:
        resumo = {"id": incidente["id"], "titulo": incidente["titulo"], "escopo": incidente["escopo"]}
        eventos.append({"tipo": "incidente_detectado", "em": incidente["detectado_em"],
                        "ocorrido_em": incidente["ocorrido_em"], "incidente": resumo})
        if incidente["resolvido_em"]:
            eventos.append({"tipo": "incidente_resolvido", "em": incidente["resolvido_em"],
                            "por": incidente["resolvido_por"], "incidente": resumo})
    eventos += _eventos(conn, "problema", problema["id"])
    eventos += [{"tipo": "acao_manual", "em": acao["criada_em"], "acao": acao} for acao in acoes]
    eventos.sort(key=lambda e: (e["em"], _ORDEM_EVENTO[e["tipo"]]))
    return eventos


def _eventos(conn: sqlite3.Connection, alvo_tipo: str, alvo_id: int) -> list[dict]:
    return [{"tipo": "evento", "em": linha["em"], "evento": linha["tipo"], "dados": _json(linha["dados"], None)}
            for linha in conn.execute("SELECT * FROM evento WHERE alvo_tipo = ? AND alvo_id = ? ORDER BY em, id",
                                      (alvo_tipo, alvo_id))]


# --- incidentes -----------------------------------------------------------------------

def listar_incidentes(conn: sqlite3.Connection, filtros: FiltrosIncidentes | None = None, *,
                      origens_exemplo: Collection[str] = (), agora: datetime | str | None = None) -> dict:
    """Incidentes que passam nos filtros, o prazo mais próximo primeiro. As contagens são dos abertos visíveis,
    sem os outros filtros, para os números das abas."""
    filtros = filtros or FiltrosIncidentes()
    momento = para_iso(agora)
    visiveis, args = _visivel("i", origens_exemplo)
    sql = [f"FROM incidente i LEFT JOIN problema p ON p.id = i.problema_id WHERE {visiveis}"]
    if filtros.status == "aberto":
        sql.append("AND i.resolvido_em IS NULL")
    elif filtros.status == "resolvido":
        sql.append("AND i.resolvido_em IS NOT NULL")
    if filtros.situacao == "a_triar":
        sql.append("AND i.problema_id IS NULL")
    elif filtros.situacao == "triado":
        sql.append("AND i.problema_id IS NOT NULL")
    if filtros.origem:
        sql.append("AND i.origem = ?")
        args.append(filtros.origem)
    if filtros.prazo == "vencido":
        sql.append("AND i.resolvido_em IS NULL AND i.prazo_regulatorio IS NOT NULL AND i.prazo_regulatorio < ?")
        args.append(momento)
    if filtros.problema is not None:
        sql.append("AND i.problema_id = ?")
        args.append(filtros.problema)
    texto = (filtros.texto or "").strip()
    if texto:
        padrao = f"%{_escapar_like(texto)}%"
        numero = re.fullmatch(r"#?(\d+)", texto)
        sql.append("AND (i.titulo LIKE ? ESCAPE '\\' OR i.rota LIKE ? ESCAPE '\\' OR i.descricao LIKE ? ESCAPE '\\' "
                   "OR i.referencia LIKE ? ESCAPE '\\'" + (" OR i.id = ?)" if numero else ")"))
        args += [padrao] * 4 + ([int(numero.group(1))] if numero else [])
    corpo = " ".join(sql)
    linhas = conn.execute(
        "SELECT i.id, i.origem, i.rota, i.tipo, i.titulo, i.descricao, i.referencia, i.item, i.problema_id, "
        "i.triado_por, i.regra_triagem_id, i.triado_em, i.ocorrido_em, i.prazo_regulatorio, i.detectado_em, "
        "i.ultima_deteccao_em, i.resolvido_em, i.evidencia_tipo, i.evidencia_id, i.marca, i.familia_api, i.exemplo, "
        f"p.titulo AS problema_titulo, p.status AS problema_status {corpo} "
        "ORDER BY i.resolvido_em IS NOT NULL, i.prazo_regulatorio IS NULL, i.prazo_regulatorio, i.ocorrido_em DESC, "
        "i.id DESC LIMIT ?", [*args, filtros.limite]).fetchall()
    (total,) = conn.execute(f"SELECT count(*) {corpo}", args).fetchone()
    visiveis, args_visiveis = _visivel("i", origens_exemplo)
    contagem = conn.execute(
        "SELECT count(*) AS abertos, coalesce(sum(i.problema_id IS NULL), 0) AS a_triar, "
        "coalesce(sum(i.prazo_regulatorio IS NOT NULL AND i.prazo_regulatorio < ?), 0) AS prazo_vencido "
        f"FROM incidente i WHERE i.resolvido_em IS NULL AND {visiveis}", [momento, *args_visiveis]).fetchone()
    origens = [linha[0] for linha in conn.execute(
        f"SELECT DISTINCT i.origem FROM incidente i WHERE {visiveis} ORDER BY i.origem", args_visiveis)]
    return {"incidentes": [dict(linha) for linha in linhas], "total": total, "contagens": dict(contagem),
            "opcoes": {"origens": origens}}


# --- riscos ----------------------------------------------------------------------------

def listar_riscos(conn: sqlite3.Connection, filtros: FiltrosRiscos | None = None, *,
                  origens_exemplo: Collection[str] = (), itens: Sequence[dict] = (),
                  agora: datetime | str | None = None) -> dict:
    """Riscos que passam nos filtros, na ordem do manual e da condição, com os ligados. `por_item` agrupa a lista;
    as contagens (abertos sem aceite e aceitos) são dos riscos abertos visíveis, sem os outros filtros."""
    filtros = filtros or FiltrosRiscos()
    momento = para_iso(agora)
    visiveis, args = _risco_visivel(origens_exemplo)
    sql = [f"SELECT r.* FROM risco r WHERE {visiveis}", f"AND r.status IN ({','.join('?' * len(filtros.status))})"]
    args += list(filtros.status)
    if filtros.item:
        sql.append("AND r.item = ?")
        args.append(filtros.item)
    if filtros.condicao:
        sql.append("AND r.condicao = ?")
        args.append(filtros.condicao)
    nomes = _nomes(itens)
    riscos = [_risco_da_lista(conn, linha, nomes, momento) for linha in conn.execute(" ".join(sql), args)]
    ordem = {codigo: n for n, codigo in enumerate(ordenar_itens([r["item"] for r in riscos], itens))}
    riscos.sort(key=lambda r: (ordem[r["item"]], CONDICOES.index(r["condicao"]), r["id"]))
    por_item: list[dict] = []
    for risco in riscos:
        if not por_item or por_item[-1]["item"] != risco["item"]:
            por_item.append({"item": risco["item"], "nome": risco["item_nome"], "riscos": 0, "abertos": 0})
        por_item[-1]["riscos"] += 1
        por_item[-1]["abertos"] += risco["status"] == "aberto" and not risco["aceito"]
    visiveis, args_visiveis = _risco_visivel(origens_exemplo)
    contagem = conn.execute(
        "SELECT coalesce(sum(r.aceito_ate IS NULL OR r.aceito_ate <= ?), 0) AS abertos, "
        "coalesce(sum(r.aceito_ate > ?), 0) AS aceitos "
        f"FROM risco r WHERE r.status = 'aberto' AND {visiveis}", [momento, momento, *args_visiveis]).fetchone()
    return {"riscos": riscos, "por_item": por_item, "contagens": dict(contagem),
            "itens": [{"codigo": item["codigo"], "nome": item.get("nome")} for item in itens]}


def _risco_da_lista(conn: sqlite3.Connection, linha: sqlite3.Row, nomes: dict[str, str | None], momento: str) -> dict:
    risco = _risco_curto(linha, nomes)
    risco["aceito"] = bool(risco["aceito_ate"]) and risco["aceito_ate"] > momento
    risco["ligados"] = _ligados(conn, risco["id"])
    return risco


def _ligados(conn: sqlite3.Connection, risco_id: int) -> dict:
    problemas = [dict(linha) for linha in conn.execute(
        "SELECT p.id, p.titulo, p.origem, p.status, p.item, p.prazo_regulatorio, l.por, l.ligado_em "
        "FROM risco_ligacao l JOIN problema p ON p.id = l.alvo_id WHERE l.risco_id = ? AND l.alvo_tipo = 'problema' "
        "ORDER BY p.status <> 'aberto', p.prazo_regulatorio IS NULL, p.prazo_regulatorio, p.id", (risco_id,))]
    incidentes = [dict(linha) for linha in conn.execute(
        "SELECT i.id, i.titulo, i.origem, i.referencia, i.problema_id, i.prazo_regulatorio, i.resolvido_em, l.por, "
        "l.ligado_em FROM risco_ligacao l JOIN incidente i ON i.id = l.alvo_id "
        "WHERE l.risco_id = ? AND l.alvo_tipo = 'incidente' "
        "ORDER BY i.resolvido_em IS NOT NULL, i.prazo_regulatorio IS NULL, i.prazo_regulatorio, i.id", (risco_id,))]
    return {"problemas": problemas, "incidentes": incidentes}


def detalhar_risco(conn: sqlite3.Connection, risco_id: int, *, itens: Sequence[dict] = (),
                   agora: datetime | str | None = None) -> dict | None:
    """O risco com os ligados, as ações e a linha do tempo (eventos da automação e ações, em ordem)."""
    linha = conn.execute("SELECT * FROM risco WHERE id = ?", (risco_id,)).fetchone()
    if linha is None:
        return None
    risco = _risco_da_lista(conn, linha, _nomes(itens), para_iso(agora))
    acoes = listar_acoes(conn, "risco", risco_id)
    linha_do_tempo = _eventos(conn, "risco", risco_id)
    linha_do_tempo += [{"tipo": "acao_manual", "em": acao["criada_em"], "acao": acao} for acao in acoes]
    linha_do_tempo.sort(key=lambda e: (e["em"], e["tipo"] == "acao_manual"))
    return {"risco": risco, "ligados": risco.pop("ligados"), "acoes": acoes, "linha_do_tempo": linha_do_tempo}


def riscos_por_item(conn: sqlite3.Connection, *, origens_exemplo: Collection[str] = (),
                    agora: datetime | str | None = None) -> dict[str, int]:
    """Riscos abertos sem aceite em vigor, por item, entre os visíveis (o card Monitoramento BACEN)."""
    visiveis, args = _risco_visivel(origens_exemplo)
    return {linha[0]: linha[1] for linha in conn.execute(
        "SELECT r.item, count(*) FROM risco r WHERE r.status = 'aberto' AND (r.aceito_ate IS NULL OR r.aceito_ate <= ?) "
        f"AND {visiveis} GROUP BY r.item", [para_iso(agora), *args])}


def problemas_por_item(conn: sqlite3.Connection, *, origens_exemplo: Collection[str] = ()) -> dict[str, int]:
    """Problemas abertos e visíveis por item, sem os juntados a outro (a tela de um item do manual, #13)."""
    visiveis, args = _visivel("p", origens_exemplo)
    return {linha[0]: linha[1] for linha in conn.execute(
        "SELECT p.item, count(*) FROM problema p WHERE p.status = 'aberto' AND p.agrupado_em IS NULL "
        f"AND p.item IS NOT NULL AND {visiveis} GROUP BY p.item", args)}


# --- triagem ---------------------------------------------------------------------------

def listar_regras_triagem(conn: sqlite3.Connection, *, origens_exemplo: Collection[str] = ()) -> list[dict]:
    """As regras de triagem visíveis, com o problema de destino e quantos incidentes cada uma pegou."""
    visiveis, args = _visivel("r", origens_exemplo)
    return [dict(linha) for linha in conn.execute(
        "SELECT r.*, p.titulo AS problema_titulo, p.status AS problema_status, "
        "(SELECT count(*) FROM incidente i WHERE i.regra_triagem_id = r.id) AS pegos "
        f"FROM regra_triagem r JOIN problema p ON p.id = r.problema_id WHERE {visiveis} "
        "ORDER BY r.ativa DESC, r.origem, r.id", args)]


def previa_regra(conn: sqlite3.Connection, origem: str, texto: str, categoria: str | None = None, *,
                 exemplo: bool = False) -> dict:
    """Quantos incidentes a triar a regra pegaria agora (só os que ninguém triou) e até 5 títulos de amostra."""
    texto = " ".join((texto or "").split())
    if len(texto) < 3:
        raise ErroFiltro("O texto da regra precisa ter ao menos 3 caracteres.")
    casados = [linha["titulo"] for linha in conn.execute(
        "SELECT titulo, rota FROM incidente WHERE origem = ? AND exemplo = ? AND resolvido_em IS NULL "
        "AND problema_id IS NULL AND triado_por IS NULL ORDER BY prazo_regulatorio IS NULL, prazo_regulatorio, id",
        (origem, int(exemplo))) if casa_regra(texto, categoria, linha["titulo"], linha["rota"])]
    return {"total": len(casados), "amostras": casados[:AMOSTRAS_PREVIA]}
