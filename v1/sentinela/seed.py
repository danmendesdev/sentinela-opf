"""Carga inicial: fontes (de `config/fontes.yaml`), regras, pendências e dados de exemplo.

`semear_base` é idempotente e preserva calibração: regra existente não é sobrescrita.
`semear_exemplos` apaga todo dado com exemplo = 1 e o recria rodando o próprio
orquestrador com os coletores de exemplo em datas passadas, então os exemplos têm
histórico, resoluções, reincidências e riscos coerentes com o motor.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from sentinela.banco import agora, de_iso, para_iso
from sentinela.coleta_metricas.orquestrador import sincronizar
from sentinela.coletores import montar_coletores
from sentinela.config import Config

REGRAS = [
    {
        "nome": "risco_problema_antigo",
        "descricao": "Valor provisório: problema aberto há 30 dias ou mais, contados da ocorrência na fonte.",
        "gatilho": "antigo",
        "parametros": {"dias": 30},
    },
    {
        "nome": "risco_problema_grande",
        "descricao": "Valor provisório: problema com 10 ou mais incidentes abertos.",
        "gatilho": "grande",
        "parametros": {"incidentes_abertos": 10},
    },
    {
        "nome": "risco_problema_reincidente",
        "descricao": "Valor provisório: problema reaberto 2 vezes ou mais em 30 dias.",
        "gatilho": "reincidente",
        "parametros": {"reaberturas": 2, "janela_dias": 30},
    },
]

# Pendências de descoberta, com codigo, fonte_id, issue, titulo e descricao. A última, o formato do anexo de MQD e FVP
# (#10), foi resolvida em 18/11/2026 pela migração 0027.
PENDENCIAS: list[dict] = []

DIAS_RODADAS_EXEMPLO = (25, 20, 15, 10, 5, 1)


def semear_base(conn: sqlite3.Connection, config: Config) -> None:
    momento = para_iso(agora())
    for fonte_id, fonte in config.fontes.items():
        conn.execute(
            "INSERT INTO fonte (id, nome, descricao, tipo, origem_conhecida, ativa, ordem, depende_de) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET nome = excluded.nome, descricao = excluded.descricao, "
            "tipo = excluded.tipo, origem_conhecida = excluded.origem_conhecida, "
            "ativa = excluded.ativa, ordem = excluded.ordem, depende_de = excluded.depende_de",
            (fonte_id, fonte.nome, fonte.descricao, fonte.tipo, int(fonte.origem_conhecida),
             int(fonte.ativa), fonte.ordem, json.dumps(fonte.depende_de)),
        )
    ids = list(config.fontes)
    conn.execute(f"UPDATE fonte SET ativa = 0 WHERE id NOT IN ({','.join('?' * len(ids))})", ids)

    for regra in REGRAS:
        conn.execute(
            "INSERT INTO regra_risco (nome, descricao, gatilho, parametros, atualizada_em) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (nome) DO NOTHING",
            (regra["nome"], regra["descricao"], regra["gatilho"], json.dumps(regra["parametros"]), momento),
        )

    for pendencia in PENDENCIAS:
        if pendencia["fonte_id"] and pendencia["fonte_id"] not in config.fontes:
            continue
        conn.execute(
            "INSERT INTO pendencia (codigo, fonte_id, titulo, descricao, issue, criada_em) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (codigo) DO NOTHING",
            (pendencia["codigo"], pendencia["fonte_id"], pendencia["titulo"],
             pendencia["descricao"], pendencia["issue"], momento),
        )
    conn.commit()


def limpar_exemplos(conn: sqlite3.Connection) -> None:
    for alvo, tabela in (("problema", "problema"), ("incidente", "incidente"), ("risco", "risco"),
                         ("regra_triagem", "regra_triagem")):
        conn.execute(f"DELETE FROM acao_manual WHERE alvo_tipo = ? AND alvo_id IN (SELECT id FROM {tabela} "
                     "WHERE exemplo = 1)", (alvo,))
    for alvo in ("problema", "risco"):
        conn.execute(f"DELETE FROM evento WHERE alvo_tipo = ? AND alvo_id IN (SELECT id FROM {alvo} WHERE exemplo = 1)",
                     (alvo,))
    conn.execute("DELETE FROM risco_ligacao WHERE risco_id IN (SELECT id FROM risco WHERE exemplo = 1)")
    conn.execute("DELETE FROM risco WHERE exemplo = 1")
    conn.execute("DELETE FROM incidente WHERE exemplo = 1")
    conn.execute("DELETE FROM regra_triagem WHERE exemplo = 1")
    conn.execute("UPDATE problema SET agrupado_em = NULL WHERE exemplo = 1")
    conn.execute("DELETE FROM problema WHERE exemplo = 1")
    conn.execute("DELETE FROM metrica_fonte WHERE exemplo = 1")
    conn.execute("DELETE FROM coleta WHERE exemplo = 1")
    conn.commit()


def semear_exemplos(conn: sqlite3.Connection, config: Config, referencia: datetime | None = None) -> int:
    """Recria os dados de exemplo. Devolve quantas rodadas de coleta simulou."""
    limpar_exemplos(conn)
    referencia = de_iso(para_iso(referencia))
    coletores = montar_coletores(config, somente_exemplo=True)
    for dias in DIAS_RODADAS_EXEMPLO:
        sincronizar(conn, coletores, agora=referencia - timedelta(days=dias), origem=None)
    return len(DIAS_RODADAS_EXEMPLO)
