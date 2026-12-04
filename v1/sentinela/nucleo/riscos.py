"""Riscos (#32): a exposição a uma desconformidade, um por item do Manual de Monitoramento e condição.

Condições:
- `veredito`, `previa` e `plano` (o plano de adequação em andamento, #43) vêm de sinais de um coletor
  (`SinalRisco`), que entrega o retrato completo dos sinais da fonte a cada coleta, como faz com as detecções. O sinal
  que some resolve o risco.
- `problema` é do núcleo: o risco do item abre quando algum problema aberto dele dispara um gatilho de
  `regra_risco` (antigo, grande, reincidente). O problema sem item vai para `fora_do_manual`.
- `manual` é aberto por uma pessoa, ligado a um problema, e só ela fecha.

Ligações (`risco_ligacao`): as da automação (`por = 'regra'`) são refeitas por `avaliar_riscos` e dizem o que causa
o risco agora; as de uma pessoa ficam. O veredito liga os problemas abertos do item; a prévia e o plano, os
incidentes abertos pela `referencia`; a condição de problema, os problemas que dispararam.

Aceite: o risco aceito até uma data sai dos números do topo e volta quando a data vence, quando a gravidade sobe
(atenção vira NC) ou quando o marco muda (um mês novo). O núcleo não faz commit.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sentinela.banco import de_iso, para_iso
from sentinela.nucleo.motor import registrar_evento

log = logging.getLogger(__name__)

FORA_DO_MANUAL = "fora_do_manual"
CONDICOES_DE_SINAL = ("veredito", "previa", "plano")
CONDICOES = (*CONDICOES_DE_SINAL, "problema", "manual")
GRAVIDADES = ("atencao", "nc")
TITULO_PROBLEMA = "Problemas antigos, grandes ou reincidentes"
TITULO_MANUAL = "Aberto à mão"

# Parâmetros aceitos por gatilho, com o padrão. `origens` e `tipos` (listas) restringem qualquer gatilho.
PARAMETROS_DOS_GATILHOS: dict[str, dict[str, int]] = {
    "antigo": {"dias": 30},
    "grande": {"incidentes_abertos": 10},
    "reincidente": {"reaberturas": 2, "janela_dias": 30},
}
FILTROS = ("origens", "tipos")


class ErroRegra(ValueError):
    pass


@dataclass(frozen=True)
class SinalRisco:
    item: str
    condicao: str  # veredito, previa ou plano
    titulo: str
    descricao: str = ""
    gravidade: str = "nc"  # atencao ou nc
    marco: str | None = None  # o mês do sinal (aaaa-mm); mudar de marco encerra o aceite
    referencias: tuple[str, ...] = ()  # as `referencia` dos incidentes que o risco liga

    def __post_init__(self) -> None:
        if not self.item or not self.titulo:
            raise ValueError("item e título são obrigatórios no sinal de risco")
        if self.condicao not in CONDICOES_DE_SINAL:
            raise ValueError(f"condição de sinal inválida: {self.condicao!r}")
        if self.gravidade not in GRAVIDADES:
            raise ValueError(f"gravidade inválida: {self.gravidade!r}")


@dataclass
class ResultadoRiscos:
    abertos: int = 0
    reabertos: int = 0
    resolvidos: int = 0
    aceites_encerrados: int = 0
    ligacoes: dict[int, int] = field(default_factory=dict)


# --- sinais dos coletores ---------------------------------------------------------

def registrar_sinais(
    conn: sqlite3.Connection,
    origem: str,
    sinais: Iterable[SinalRisco],
    *,
    agora: datetime | str | None = None,
    exemplo: bool = False,
) -> ResultadoRiscos:
    """O retrato completo dos sinais da fonte: abre ou atualiza o risco de cada sinal e resolve o que sumiu."""
    momento, ex = para_iso(agora), int(exemplo)
    resultado = ResultadoRiscos()
    piores: dict[tuple[str, str], SinalRisco] = {}
    for sinal in sinais:
        chave = (sinal.item, sinal.condicao)
        atual = piores.get(chave)
        if atual is None or GRAVIDADES.index(sinal.gravidade) > GRAVIDADES.index(atual.gravidade):
            piores[chave] = sinal
    for sinal in piores.values():
        abrir_ou_atualizar(conn, sinal.item, sinal.condicao, ex, momento, resultado, origem=origem, titulo=sinal.titulo,
                           descricao=sinal.descricao, gravidade=sinal.gravidade, marco=sinal.marco,
                           referencias=list(dict.fromkeys(sinal.referencias)))
    marcadores = ",".join("?" * len(CONDICOES_DE_SINAL))
    for linha in conn.execute(
        f"SELECT id, item, condicao FROM risco WHERE origem = ? AND exemplo = ? AND status = 'aberto' "
        f"AND condicao IN ({marcadores})", (origem, ex, *CONDICOES_DE_SINAL)
    ).fetchall():
        if (linha["item"], linha["condicao"]) not in piores:
            _resolver(conn, linha["id"], momento, resultado)
    return resultado


def abrir_ou_atualizar(conn: sqlite3.Connection, item: str, condicao: str, ex: int, momento: str,
                       resultado: ResultadoRiscos | None = None, *, origem: str | None, titulo: str, descricao: str,
                       gravidade: str, marco: str | None, referencias: list[str]) -> int:
    """Abre, reabre ou atualiza o risco (item, condição). O aceite acaba se o risco reabre, piora ou muda de marco."""
    resultado = resultado or ResultadoRiscos()
    linha = conn.execute("SELECT * FROM risco WHERE item = ? AND condicao = ? AND exemplo = ?",
                         (item, condicao, ex)).fetchone()
    refs = json.dumps(referencias, ensure_ascii=False)
    if linha is None:
        risco_id = conn.execute(
            "INSERT INTO risco (item, condicao, origem, titulo, descricao, gravidade, marco, referencias, status, "
            "aberto_em, exemplo, criado_em, atualizado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'aberto', ?, ?, ?, ?)",
            (item, condicao, origem, titulo, descricao, gravidade, marco, refs, momento, ex, momento, momento),
        ).lastrowid
        registrar_evento(conn, "risco", risco_id, "aberto", momento, {"gravidade": gravidade, "marco": marco})
        resultado.abertos += 1
        return risco_id

    risco_id = linha["id"]
    if linha["status"] != "aberto":
        conn.execute("UPDATE risco SET status = 'aberto', aberto_em = ?, resolvido_em = NULL, "
                     "reaberturas = reaberturas + 1 WHERE id = ?", (momento, risco_id))
        registrar_evento(conn, "risco", risco_id, "reaberto", momento,
                         {"antes": linha["status"], "gravidade": gravidade, "marco": marco})
        resultado.reabertos += 1
        if linha["aceito_ate"]:
            _encerrar_aceite(conn, linha, momento, "aceite_encerrado", "o risco reabriu", resultado)
    else:
        piorou = GRAVIDADES.index(gravidade) > GRAVIDADES.index(linha["gravidade"])
        if piorou:
            registrar_evento(conn, "risco", risco_id, "piorou", momento, {"antes": linha["gravidade"],
                                                                         "depois": gravidade, "marco": marco})
        novo_marco = marco is not None and linha["marco"] is not None and marco != linha["marco"]
        if linha["aceito_ate"] and (piorou or novo_marco):
            motivo = "a gravidade subiu" if piorou else f"o marco mudou de {linha['marco']} para {marco}"
            _encerrar_aceite(conn, linha, momento, "aceite_encerrado", motivo, resultado)
    conn.execute(
        "UPDATE risco SET origem = coalesce(?, origem), titulo = ?, descricao = ?, gravidade = ?, marco = ?, "
        "referencias = ?, atualizado_em = ? WHERE id = ?",
        (origem, titulo, descricao, gravidade, marco, refs, momento, risco_id),
    )
    return risco_id


def _resolver(conn: sqlite3.Connection, risco_id: int, momento: str, resultado: ResultadoRiscos) -> None:
    conn.execute("UPDATE risco SET status = 'resolvido', resolvido_em = ?, atualizado_em = ? WHERE id = ?",
                 (momento, momento, risco_id))
    registrar_evento(conn, "risco", risco_id, "resolvido", momento)
    resultado.resolvidos += 1


def _encerrar_aceite(conn: sqlite3.Connection, linha: sqlite3.Row, momento: str, tipo: str, motivo: str,
                     resultado: ResultadoRiscos) -> None:
    conn.execute("UPDATE risco SET aceito_ate = NULL, aceito_por = NULL, aceito_motivo = NULL, aceito_em = NULL, "
                 "atualizado_em = ? WHERE id = ?", (momento, linha["id"]))
    registrar_evento(conn, "risco", linha["id"], tipo, momento,
                     {"aceito_ate": linha["aceito_ate"], "aceito_por": linha["aceito_por"], "motivo": motivo})
    resultado.aceites_encerrados += 1


# --- avaliação do núcleo -------------------------------------------------------------

def validar_parametros(gatilho: str, parametros: object, regra: str = "") -> dict:
    """Confere os parâmetros de um gatilho e devolve com os padrões preenchidos. Erro vira ErroRegra."""
    nome = f"regra '{regra}'" if regra else f"gatilho '{gatilho}'"
    padroes = PARAMETROS_DOS_GATILHOS.get(gatilho)
    if padroes is None:
        raise ErroRegra(f"{nome}: gatilho desconhecido {gatilho!r}")
    if not isinstance(parametros, dict):
        raise ErroRegra(f"{nome}: os parâmetros precisam ser um objeto JSON")
    aceitos = [*padroes, *FILTROS]
    desconhecidos = sorted(set(parametros) - set(aceitos))
    if desconhecidos:
        raise ErroRegra(f"{nome}: parâmetro desconhecido {', '.join(desconhecidos)} (aceitos: {', '.join(aceitos)})")
    validos: dict = dict(padroes)
    for chave, valor in parametros.items():
        if chave in FILTROS:
            if not isinstance(valor, list) or not all(isinstance(v, str) and v for v in valor):
                raise ErroRegra(f"{nome}: '{chave}' precisa ser uma lista de textos")
        elif not isinstance(valor, int) or isinstance(valor, bool) or valor < 1:
            raise ErroRegra(f"{nome}: '{chave}' precisa ser inteiro >= 1, veio {valor!r}")
        validos[chave] = valor
    return validos


def _antigo(conn: sqlite3.Connection, problema: sqlite3.Row, parametros: dict, referencia: datetime) -> bool:
    return de_iso(problema["aberto_em"]) <= referencia - timedelta(days=parametros["dias"])


def _grande(conn: sqlite3.Connection, problema: sqlite3.Row, parametros: dict, referencia: datetime) -> bool:
    (abertos,) = conn.execute("SELECT count(*) FROM incidente WHERE problema_id = ? AND resolvido_em IS NULL",
                              (problema["id"],)).fetchone()
    return abertos >= parametros["incidentes_abertos"]


def _reincidente(conn: sqlite3.Connection, problema: sqlite3.Row, parametros: dict, referencia: datetime) -> bool:
    (reaberturas,) = conn.execute(
        "SELECT count(*) FROM evento WHERE alvo_tipo = 'problema' AND alvo_id = ? AND tipo = 'reaberto' AND em >= ?",
        (problema["id"], para_iso(referencia - timedelta(days=parametros["janela_dias"])))).fetchone()
    return reaberturas >= parametros["reaberturas"]


Avaliador = Callable[[sqlite3.Connection, sqlite3.Row, dict, datetime], bool]
AVALIADORES: dict[str, Avaliador] = {"antigo": _antigo, "grande": _grande, "reincidente": _reincidente}
TEXTO_DO_GATILHO = {
    "antigo": lambda p, n: f"{n} {'aberto' if n == 1 else 'abertos'} há {p['dias']} dias ou mais",
    "grande": lambda p, n: f"{n} com {p['incidentes_abertos']} ou mais incidentes abertos",
    "reincidente": lambda p, n: (f"{n} {'reaberto' if n == 1 else 'reabertos'} {p['reaberturas']} vezes ou mais "
                                 f"em {p['janela_dias']} dias"),
}


def avaliar_riscos(conn: sqlite3.Connection, *, agora: datetime | str | None = None,
                   exemplo: bool | None = None) -> ResultadoRiscos:
    """Encerra os aceites vencidos, avalia a condição `problema` e refaz as ligações da automação.

    `exemplo` restringe a avaliação aos riscos de exemplo ou aos reais; None avalia todos.
    """
    momento = para_iso(agora)
    referencia = de_iso(momento)
    exemplos = (0, 1) if exemplo is None else (int(exemplo),)
    filtro_ex = f"exemplo IN ({','.join('?' * len(exemplos))})"
    resultado = ResultadoRiscos()

    for linha in conn.execute(f"SELECT * FROM risco WHERE aceito_ate IS NOT NULL AND aceito_ate < ? AND {filtro_ex}",
                              (momento, *exemplos)).fetchall():
        _encerrar_aceite(conn, linha, momento, "aceite_vencido", "a data do aceite venceu", resultado)

    disparos = _disparos(conn, referencia, exemplos)
    for (item, ex), por_gatilho in disparos.items():
        partes = [TEXTO_DO_GATILHO[gatilho](parametros, len(ids)) for gatilho, (parametros, ids) in por_gatilho.items()]
        abrir_ou_atualizar(conn, item, "problema", ex, momento, resultado, origem=None, titulo=TITULO_PROBLEMA,
                           descricao="; ".join(partes), gravidade="atencao", marco=None, referencias=[])
    for linha in conn.execute(f"SELECT id, item, exemplo FROM risco WHERE condicao = 'problema' "
                              f"AND status = 'aberto' AND {filtro_ex}", exemplos).fetchall():
        if (linha["item"], linha["exemplo"]) not in disparos:
            _resolver(conn, linha["id"], momento, resultado)

    for risco in conn.execute(f"SELECT * FROM risco WHERE status = 'aberto' AND {filtro_ex}", exemplos).fetchall():
        alvos = _alvos(conn, risco, disparos)
        if alvos is not None:
            resultado.ligacoes[risco["id"]] = _religar(conn, risco["id"], alvos, momento)
    return resultado


def _disparos(conn: sqlite3.Connection, referencia: datetime,
              exemplos: tuple[int, ...]) -> dict[tuple[str, int], dict[str, tuple[dict, set[int]]]]:
    """(item, exemplo) → gatilho → (parâmetros, problemas que dispararam), entre os problemas abertos."""
    disparos: dict[tuple[str, int], dict[str, tuple[dict, set[int]]]] = {}
    for regra in conn.execute("SELECT * FROM regra_risco WHERE ativa = 1 ORDER BY id").fetchall():
        try:
            parametros = validar_parametros(regra["gatilho"], json.loads(regra["parametros"]), regra["nome"])
        except (ErroRegra, json.JSONDecodeError) as erro:
            log.error("Regra '%s' ignorada: %s", regra["nome"], erro)
            continue
        sql = [f"SELECT * FROM problema WHERE status = 'aberto' AND agrupado_em IS NULL "
               f"AND exemplo IN ({','.join('?' * len(exemplos))})"]
        args: list = list(exemplos)
        for coluna, chave in (("origem", "origens"), ("tipo", "tipos")):
            if parametros.get(chave):
                sql.append(f"AND {coluna} IN ({','.join('?' * len(parametros[chave]))})")
                args.extend(parametros[chave])
        for problema in conn.execute(" ".join(sql), args).fetchall():
            if AVALIADORES[regra["gatilho"]](conn, problema, parametros, referencia):
                por_gatilho = disparos.setdefault((problema["item"] or FORA_DO_MANUAL, problema["exemplo"]), {})
                por_gatilho.setdefault(regra["gatilho"], (parametros, set()))[1].add(problema["id"])
    return disparos


def _alvos(conn: sqlite3.Connection, risco: sqlite3.Row,
           disparos: dict[tuple[str, int], dict[str, tuple[dict, set[int]]]]) -> set[tuple[str, int]] | None:
    """O que a automação liga ao risco agora. None no risco manual, cujas ligações são de uma pessoa."""
    if risco["condicao"] == "veredito":
        filtro_item = "item IS NULL" if risco["item"] == FORA_DO_MANUAL else "item = ?"
        args = [] if risco["item"] == FORA_DO_MANUAL else [risco["item"]]
        return {("problema", linha[0]) for linha in conn.execute(
            f"SELECT id FROM problema WHERE {filtro_item} AND status = 'aberto' AND agrupado_em IS NULL "
            f"AND exemplo = ?", [*args, risco["exemplo"]])}
    if risco["condicao"] in ("previa", "plano"):
        referencias = json.loads(risco["referencias"] or "[]")
        if not referencias:
            return set()
        return {("incidente", linha[0]) for linha in conn.execute(
            "SELECT i.id FROM incidente i JOIN json_each(?) r ON r.value = i.referencia "
            "WHERE i.resolvido_em IS NULL AND i.exemplo = ?", (json.dumps(referencias), risco["exemplo"]))}
    if risco["condicao"] == "problema":
        por_gatilho = disparos.get((risco["item"], risco["exemplo"]), {})
        return {("problema", problema_id) for _, ids in por_gatilho.values() for problema_id in ids}
    return None


def _religar(conn: sqlite3.Connection, risco_id: int, alvos: set[tuple[str, int]], momento: str) -> int:
    """Troca as ligações da automação pelas de agora, sem mexer nas de uma pessoa nem na data das que ficam."""
    atuais = {(linha["alvo_tipo"], linha["alvo_id"]): linha["por"] for linha in conn.execute(
        "SELECT alvo_tipo, alvo_id, por FROM risco_ligacao WHERE risco_id = ?", (risco_id,))}
    conn.executemany("DELETE FROM risco_ligacao WHERE risco_id = ? AND alvo_tipo = ? AND alvo_id = ? AND por = 'regra'",
                     [(risco_id, *alvo) for alvo, por in atuais.items() if por == "regra" and alvo not in alvos])
    conn.executemany("INSERT INTO risco_ligacao (risco_id, alvo_tipo, alvo_id, por, ligado_em) "
                     "VALUES (?, ?, ?, 'regra', ?)",
                     [(risco_id, *alvo, momento) for alvo in alvos if alvo not in atuais])
    return len(alvos | {alvo for alvo, por in atuais.items() if por == "manual"})


def ligar_manual(conn: sqlite3.Connection, risco_id: int, alvo_tipo: str, alvo_id: int, momento: str) -> None:
    conn.execute("INSERT INTO risco_ligacao (risco_id, alvo_tipo, alvo_id, por, ligado_em) VALUES (?, ?, ?, 'manual', ?) "
                 "ON CONFLICT (risco_id, alvo_tipo, alvo_id) DO UPDATE SET por = 'manual'",
                 (risco_id, alvo_tipo, alvo_id, momento))


def contar_riscos_abertos(conn: sqlite3.Connection, *, exemplo: bool = False, origem: str | None = None,
                          agora: datetime | str | None = None) -> int:
    """Riscos abertos sem aceite em vigor. Com `origem`, só os que vêm da fonte ou ligam algo dela."""
    sql = ["SELECT count(*) FROM risco r WHERE r.status = 'aberto' AND r.exemplo = ? "
           "AND (r.aceito_ate IS NULL OR r.aceito_ate <= ?)"]
    args: list = [int(exemplo), para_iso(agora)]
    if origem is not None:
        sql.append("AND (r.origem = ? OR EXISTS (SELECT 1 FROM risco_ligacao l "
                   "LEFT JOIN problema p ON l.alvo_tipo = 'problema' AND p.id = l.alvo_id "
                   "LEFT JOIN incidente i ON l.alvo_tipo = 'incidente' AND i.id = l.alvo_id "
                   "WHERE l.risco_id = r.id AND coalesce(p.origem, i.origem) = ?))")
        args += [origem, origem]
    (total,) = conn.execute(" ".join(sql), args).fetchone()
    return int(total)
