"""Resumo por fonte para as visões executiva e operacional.

Por fonte, usa o dado real se houver qualquer coleta ou métrica real; senão, o de
exemplo, sinalizado com `exemplo: true`. Assim exemplo e dado real nunca se
misturam no mesmo cartão. Fonte com origem a descobrir é ponto cego: completude
0% e aderência não medida. O placar da visão executiva (#40) conta as fontes pela completude.
"""

from __future__ import annotations

import json
import sqlite3
import statistics
from collections.abc import Collection

from sentinela.banco import agora, para_iso
from sentinela.nucleo import contar_abertos, contar_riscos_abertos

LIMITE_VERDE = 0.95
LIMITE_AMARELO = 0.80
PONTOS_HISTORICO = 30
LACUNAS_NO_CARTAO = 5
AMOSTRAS_DURACAO = 10   # coletas com sucesso que entram na duração típica da fonte (#26)
MOTIVO_EXEMPLO = "Dados de exemplo: a fonte ainda não tem coleta real."


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def classificar_semaforo(ponto_cego: bool, metrica: dict | None) -> tuple[str, str]:
    """Devolve (semaforo, motivo). Aderência fixa não aparece na tela: o semáforo segue os problemas abertos.

    Os riscos são os abertos, sem aceite, que vêm da fonte ou ligam algo dela (#32). O incidente a triar não pinta
    o semáforo: é a fila de trabalho, não uma causa conhecida.
    """
    if ponto_cego:
        return "cinza", "Ponto cego: origem a descobrir"
    if metrica is None:
        return "cinza", "Sem métricas ainda"
    riscos = metrica["riscos_abertos"]
    problemas = metrica["problemas_abertos"]
    if riscos > 0:
        return "vermelho", _plural(riscos, "risco aberto", "riscos abertos")
    tipo = metrica["aderencia_tipo"]
    aderencia = metrica["aderencia"]
    if tipo == "calculada" and aderencia is not None:
        texto = f"Aderência de {aderencia:.0%}".replace(".", ",")
        if aderencia >= LIMITE_VERDE:
            return "verde", texto
        if aderencia >= LIMITE_AMARELO:
            return "amarelo", f"{texto} (meta {LIMITE_VERDE:.0%})"
        return "vermelho", f"{texto} (meta {LIMITE_VERDE:.0%})"
    if problemas > 0:
        return "amarelo", _plural(problemas, "problema aberto", "problemas abertos")
    if tipo in ("contagem", "fixa"):
        return "verde", "Nenhum problema aberto"
    return "cinza", "Sem medição de aderência"


def placar_completude(fontes: list[dict]) -> dict:
    """#40: o placar da visão executiva pela completude, o quanto o Sentinela enxerga de cada fonte. O ponto cego
    entra na conta com 0%; a fonte com dado de exemplo ou sem métrica fica de fora (`sem_medicao`).

    #42: `media` é a média simples da completude das fontes medidas (None sem nenhuma). Cada fonte pesa igual, porque
    as unidades da completude (endpoints, informes, chamados, visuais) não se somam.
    """
    contagem: dict = {"completas": 0, "parciais": 0, "pontos_cegos": 0, "sem_medicao": 0}
    valores: list[float] = []
    for fonte in fontes:
        if fonte["ponto_cego"]:
            contagem["pontos_cegos"] += 1
            valores.append(0.0)
        elif fonte["exemplo"] or fonte["completude"] is None:
            contagem["sem_medicao"] += 1
        else:
            contagem["completas" if fonte["completude"] >= 1 else "parciais"] += 1
            valores.append(max(0.0, min(1.0, fonte["completude"])))
    contagem["media"] = round(sum(valores) / len(valores), 4) if valores else None
    return contagem


def tendencia_problemas(historico: list[dict]) -> str | None:
    """Compara os dois últimos pontos do trabalho aberto da fonte, problemas abertos mais incidentes a triar (#32):
    'melhorou', 'piorou' ou 'estavel'. O risco fica de fora: é do item do manual e tem o próprio número."""
    pontos = [h["problemas_abertos"] + (h.get("a_triar") or 0)
              for h in historico if isinstance(h.get("problemas_abertos"), int)]
    if len(pontos) < 2:
        return None
    anterior, atual = pontos[-2:]
    if atual < anterior:
        return "melhorou"
    if atual > anterior:
        return "piorou"
    return "estavel"


def _usa_exemplo(conn: sqlite3.Connection, fonte_id: str) -> bool:
    real = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM metrica_fonte WHERE fonte_id = ? AND exemplo = 0) "
        "OR EXISTS (SELECT 1 FROM coleta WHERE fonte_id = ? AND exemplo = 0)",
        (fonte_id, fonte_id),
    ).fetchone()[0]
    return not real


def fontes_em_exemplo(conn: sqlite3.Connection) -> set[str]:
    """Fontes ativas sem coleta nem métrica real: a lista de problemas mostra o dado de exemplo delas, como o card."""
    ativas = conn.execute("SELECT id FROM fonte WHERE ativa = 1").fetchall()
    return {linha["id"] for linha in ativas if _usa_exemplo(conn, linha["id"])}


def _textos(metrica: dict | None, chave: str) -> list[str]:
    """Lista de textos curtos dos detalhes da métrica.

    `lacunas` (o que falta para 100%), `avisos` (o que pede atenção, mas não pesa na completude) ou
    `observacoes` (informação neutra).
    """
    try:
        textos = json.loads((metrica or {}).get("detalhes") or "{}").get(chave) or []
    except (ValueError, AttributeError):
        return []
    return [str(item) for item in textos][:LACUNAS_NO_CARTAO] if isinstance(textos, list) else []


def _resumo_fonte(conn: sqlite3.Connection, fonte: sqlite3.Row, sincronizaveis: Collection[str] = (),
                  forcaveis: Collection[str] = (), operacionais: Collection[str] = ()) -> dict:
    fonte_id = fonte["id"]
    ponto_cego = not fonte["origem_conhecida"]
    exemplo = _usa_exemplo(conn, fonte_id)
    ex = int(exemplo)

    linha = conn.execute(
        "SELECT * FROM metrica_fonte WHERE fonte_id = ? AND exemplo = ? ORDER BY calculada_em DESC, id DESC LIMIT 1",
        (fonte_id, ex),
    ).fetchone()
    coleta = conn.execute(
        "SELECT id, status, iniciada_em, finalizada_em, duracao_s, erro FROM coleta "
        "WHERE fonte_id = ? AND exemplo = ? ORDER BY id DESC LIMIT 1",
        (fonte_id, ex),
    ).fetchone()
    duracoes = [linha[0] for linha in conn.execute(
        "SELECT duracao_s FROM coleta WHERE fonte_id = ? AND exemplo = ? AND status = 'sucesso' "
        "AND duracao_s IS NOT NULL ORDER BY id DESC LIMIT ?",
        (fonte_id, ex, AMOSTRAS_DURACAO),
    )]
    historico = conn.execute(
        "SELECT calculada_em, completude, aderencia, problemas_abertos, riscos_abertos, a_triar FROM ("
        "  SELECT * FROM metrica_fonte WHERE fonte_id = ? AND exemplo = ? "
        "  ORDER BY calculada_em DESC, id DESC LIMIT ?"
        ") ORDER BY calculada_em, id",
        (fonte_id, ex, PONTOS_HISTORICO),
    ).fetchall()

    problemas, a_triar = contar_abertos(conn, fonte_id, exemplo)
    riscos = contar_riscos_abertos(conn, exemplo=exemplo, origem=fonte_id)
    metrica = None
    if linha is not None:
        metrica = dict(linha)
        metrica["problemas_abertos"] = problemas
        metrica["riscos_abertos"] = riscos
        metrica["a_triar"] = a_triar

    com_exemplo = exemplo and (linha is not None or coleta is not None)
    semaforo, motivo = ("cinza", MOTIVO_EXEMPLO) if com_exemplo else classificar_semaforo(ponto_cego, metrica)
    base = {
        "id": fonte_id,
        "nome": fonte["nome"],
        "descricao": fonte["descricao"],
        "tipo": fonte["tipo"],
        "ordem": fonte["ordem"],
        "depende_de": json.loads(fonte["depende_de"] or "[]"),
        "ponto_cego": ponto_cego,
        "exemplo": com_exemplo,
        "sincronizavel": fonte_id in sincronizaveis and not ponto_cego,
        "forcavel": fonte_id in sincronizaveis and fonte_id in forcaveis and not ponto_cego,
        "operacional": fonte_id in operacionais and not ponto_cego,   # tem a seção na tela Coletas
        "lacunas": [] if ponto_cego else _textos(metrica, "lacunas"),
        "avisos": [] if ponto_cego else _textos(metrica, "avisos"),
        "observacoes": [] if ponto_cego else _textos(metrica, "observacoes"),
        "semaforo": semaforo,
        "semaforo_motivo": motivo,
        "problemas_abertos": problemas,
        "riscos_abertos": riscos,
        "a_triar": a_triar,
        "ultima_coleta": dict(coleta) if coleta else None,
        "duracao": {
            "mediana_s": round(statistics.median(duracoes), 1) if duracoes else None,
            "maxima_s": max(duracoes) if duracoes else None,
            "amostras": len(duracoes),
        },
        "historico": [dict(h) for h in historico],
        "tendencia": tendencia_problemas([dict(h) for h in historico]),
    }
    if ponto_cego:
        base.update(
            completude=0.0, completude_numerador=None, completude_denominador=None,
            aderencia=None, aderencia_tipo="sem_dado", calculada_em=None,
        )
    elif metrica is None:
        base.update(
            completude=None, completude_numerador=None, completude_denominador=None,
            aderencia=None, aderencia_tipo="sem_dado", calculada_em=None,
        )
    else:
        base.update(
            completude=metrica["completude"],
            completude_numerador=metrica["completude_numerador"],
            completude_denominador=metrica["completude_denominador"],
            aderencia=metrica["aderencia"],
            aderencia_tipo=metrica["aderencia_tipo"],
            calculada_em=metrica["calculada_em"],
        )
    return base


def montar_resumo(conn: sqlite3.Connection, sincronizaveis: Collection[str] = (),
                  forcaveis: Collection[str] = (), operacionais: Collection[str] = ()) -> dict:
    """`sincronizaveis`: fontes com coletor real. Os totais de problemas, riscos e incidentes a triar não somam dado
    de exemplo. O total de riscos conta cada risco uma vez, mesmo que ele ligue várias fontes."""
    fontes = [
        _resumo_fonte(conn, fonte, sincronizaveis, forcaveis, operacionais)
        for fonte in conn.execute("SELECT * FROM fonte WHERE ativa = 1 ORDER BY ordem, id")
    ]
    pendencias = conn.execute(
        "SELECT codigo, fonte_id, titulo, descricao, issue FROM pendencia "
        "WHERE status = 'aberta' ORDER BY id"
    ).fetchall()
    return {
        "gerado_em": para_iso(agora()),
        "totais": {
            "fontes": len(fontes),
            "pontos_cegos": sum(f["ponto_cego"] for f in fontes),
            "problemas_abertos": sum(f["problemas_abertos"] for f in fontes if not f["exemplo"]),
            "riscos_abertos": contar_riscos_abertos(conn, exemplo=False),
            "a_triar": sum(f["a_triar"] for f in fontes if not f["exemplo"]),
            "fontes_exemplo": sum(f["exemplo"] for f in fontes),
            "fontes_com_erro": sum(
                1 for f in fontes if f["ultima_coleta"] and f["ultima_coleta"]["status"] == "erro"
            ),
            "por_completude": placar_completude(fontes),
        },
        "fontes": fontes,
        "pendencias": [dict(p) for p in pendencias],
    }
