"""Portal do time (#56): os filtros globais das telas novas e as opções deles.

As telas do portal (conformidade, qualidade do dado, incidentes, agenda, cobertura, painel do domínio) recebem os mesmos
filtros, que a tela guarda na consulta do hash (`#/incidentes?periodo=90d&dominio=contas`):

- **período**: 7 dias, 30 dias (o padrão), 90 dias ou 12 meses;
- **domínio**: um de `config/dominios.yaml` (vazio = todos);
- **BU** e **squad**: os valores distintos do mapa `rota_dominio` (#55), que a tela esconde quando estão vazios.

`filtros_globais` valida a consulta de uma API de tela e devolve `FiltrosGlobais`, com o início do período; o valor
desconhecido é 422, com a mensagem em português. A API `/api/portal/filtros` dá as opções que a tela mostra.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException

from sentinela.config import ConfigDominios

PERIODOS = {"7d": ("7 dias", 7), "30d": ("30 dias", 30), "90d": ("90 dias", 90), "12m": ("12 meses", 365)}
PERIODO_PADRAO = "30d"


@dataclass(frozen=True)
class FiltrosGlobais:
    periodo: str = PERIODO_PADRAO
    dominio: str | None = None
    bu: str | None = None
    squad: str | None = None

    @property
    def dias(self) -> int:
        return PERIODOS[self.periodo][1]

    def inicio(self, agora: datetime) -> datetime:
        """O começo do período que termina em `agora`."""
        return agora - timedelta(days=self.dias)

    def anterior(self, agora: datetime) -> tuple[datetime, datetime]:
        """(início, fim) do período anterior de mesmo tamanho, para a variação dos indicadores."""
        fim = self.inicio(agora)
        return fim - timedelta(days=self.dias), fim


def filtros_globais(dominios: ConfigDominios, periodo: str | None = None, dominio: str | None = None,
                    bu: str | None = None, squad: str | None = None) -> FiltrosGlobais:
    """Os filtros da consulta de uma API de tela; 422 para período ou domínio desconhecido. BU e squad são texto livre
    (o valor sem rota no mapa só não acha nada)."""
    periodo = (periodo or "").strip() or PERIODO_PADRAO
    if periodo not in PERIODOS:
        raise HTTPException(status_code=422, detail=f"Período inválido: {periodo}. Use {', '.join(PERIODOS)}.")
    dominio = (dominio or "").strip() or None
    if dominio is not None and dominio not in {d.id for d in dominios.dominios}:
        raise HTTPException(status_code=422, detail=f"Domínio inexistente: {dominio}.")
    return FiltrosGlobais(periodo, dominio, (bu or "").strip() or None, (squad or "").strip() or None)


def opcoes_filtros(conn: sqlite3.Connection, dominios: ConfigDominios) -> dict:
    """As opções dos filtros globais: os períodos, os domínios da config, na ordem dela, e as BUs e as squads do mapa
    de domínios (a squad com a BU dela, para a tela restringir a lista à BU escolhida)."""
    squads = conn.execute(
        "SELECT squad, bu, max(exemplo) AS exemplo FROM rota_dominio WHERE squad IS NOT NULL "
        "GROUP BY squad, bu ORDER BY squad, bu").fetchall()
    bus = [linha[0] for linha in conn.execute(
        "SELECT DISTINCT bu FROM rota_dominio WHERE bu IS NOT NULL ORDER BY bu")]
    return {
        "periodos": [{"id": chave, "nome": nome} for chave, (nome, _) in PERIODOS.items()],
        "periodo_padrao": PERIODO_PADRAO,
        "dominios": [{"id": d.id, "nome": d.nome} for d in dominios.dominios],
        "bus": bus,
        "squads": [{"nome": linha["squad"], "bu": linha["bu"]} for linha in squads],
        "exemplo": any(linha["exemplo"] for linha in squads),
    }


def criar_router(abrir_conexao: Callable[[], sqlite3.Connection], dominios: ConfigDominios) -> APIRouter:
    router = APIRouter()

    @router.get("/api/portal/filtros")
    def filtros() -> dict:
        """As opções dos filtros globais do portal (#56)."""
        conn = abrir_conexao()
        try:
            return opcoes_filtros(conn, dominios)
        finally:
            conn.close()

    return router
