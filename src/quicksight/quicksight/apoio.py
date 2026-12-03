"""As peças do núcleo do v1 de que o coletor do QuickSight precisa, reduzidas ao necessário para rodar sozinho.

No v1, elas vinham de `sentinela.banco`, `sentinela.config`, `sentinela.credenciais` e
`sentinela.coleta_metricas.orquestrador`. O comportamento é o mesmo; o que não serve à exportação (riscos,
detecções, tela, sincronização entre processos) ficou de fora.
"""

from __future__ import annotations

import contextvars
import logging
import os
import sqlite3
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

log = logging.getLogger(__name__)

FORMATO_DATA = "%Y-%m-%dT%H:%M:%SZ"
DIRETORIO_DADOS_PADRAO = Path("data")
SERVICO_COFRE = "sentinela-opf"
PREFIXO_AMBIENTE = "SENTINELA_"
PALAVRAS_DE_SEGREDO = ("senha", "password", "token", "secret", "segredo", "apikey", "api_key")
TAMANHO_MAXIMO_ERRO = 500
SCHEMA = Path(__file__).with_name("schema.sql")


# --- Datas (sentinela.banco) ---

def agora() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def para_iso(momento: datetime | str | None) -> str:
    if momento is None:
        momento = agora()
    if isinstance(momento, str):
        return momento
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=UTC)
    return momento.astimezone(UTC).strftime(FORMATO_DATA)


def de_iso(texto: str) -> datetime:
    return datetime.strptime(texto, FORMATO_DATA).replace(tzinfo=UTC)


# --- Banco ---

def conectar(caminho: Path | str) -> sqlite3.Connection:
    """Abre o banco e cria as tabelas que faltarem (`schema.sql`)."""
    if str(caminho) != ":memory:":
        Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(caminho)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    conn.commit()
    return conn


# --- Configuração (sentinela.config) ---

class FonteConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nome: str
    descricao: str = ""
    tipo: Literal["publica", "interna"] = "interna"
    ordem: int = 0
    chave_credencial: str | None = None
    parametros: dict[str, Any] = Field(default_factory=dict)

    @field_validator("parametros")
    @classmethod
    def _validar_parametros(cls, parametros: dict[str, Any]) -> dict[str, Any]:
        for nome in parametros:
            if any(proibido in nome.lower() for proibido in PALAVRAS_DE_SEGREDO):
                raise ValueError(f"o parâmetro '{nome}' parece um segredo; use o cofre (chave_credencial)")
        return parametros


def diretorio_dados() -> Path:
    return Path(os.environ.get("SENTINELA_DATA", DIRETORIO_DADOS_PADRAO))


# --- Credenciais (sentinela.credenciais) ---

class CredencialAusente(RuntimeError):
    pass


def obter_credencial(chave: str) -> str:
    """Lê a credencial na hora do uso: primeiro do cofre do sistema (serviço `sentinela-opf`), depois da
    variável de ambiente `SENTINELA_<CHAVE>` (ex.: `SENTINELA_QUICKSIGHT_CONTA`). O valor nunca vai para
    log, arquivo ou mensagem de erro."""
    valor = None
    try:
        import keyring
        from keyring.errors import KeyringError
        try:
            valor = keyring.get_password(SERVICO_COFRE, chave)
        except KeyringError:
            valor = None
    except ImportError:
        valor = None
    if not valor:
        valor = os.environ.get(PREFIXO_AMBIENTE + chave.upper())
    if not valor:
        raise CredencialAusente(
            f"Credencial '{chave}' não encontrada: cadastre no cofre (serviço '{SERVICO_COFRE}') ou na variável "
            f"de ambiente {PREFIXO_AMBIENTE}{chave.upper()}."
        )
    return valor


# --- Coleta (sentinela.coleta_metricas.orquestrador) ---

@dataclass
class ResultadoColeta:
    cursor: str | None = None
    itens_novos: int = 0
    itens_alterados: int = 0
    retratos: list = field(default_factory=list)   # no v1, as detecções; o QuickSight não gera nenhuma
    sinais: list | None = None


@dataclass
class MetricasFonte:
    aderencia_tipo: str
    completude: float | None = None
    completude_numerador: int | None = None
    completude_denominador: int | None = None
    aderencia: float | None = None
    detalhes: dict | None = None

    @classmethod
    def por_razao(cls, numerador: int, denominador: int, aderencia_tipo: str, **extras) -> MetricasFonte:
        completude = numerador / denominador if denominador else None
        return cls(aderencia_tipo=aderencia_tipo, completude=completude, completude_numerador=numerador,
                   completude_denominador=denominador, **extras)


class ErroItemColeta(Exception):
    """Ação recusada sobre um item (um dashboard). `tipo`: nao_encontrado, conflito ou invalido."""

    def __init__(self, mensagem: str, tipo: str) -> None:
        super().__init__(mensagem)
        self.tipo = tipo


_aviso_progresso: contextvars.ContextVar[Callable[[dict], None] | None] = contextvars.ContextVar(
    "aviso_progresso", default=None
)


def informar_progresso(etapa: str, feito: int | None = None, total: int | None = None, *,
                       item: str | None = None, item_etapa: str | None = None) -> None:
    """Chamada pelo coletor durante `coletar`. Fora de `sincronizar` com `ao_progresso`, não faz nada."""
    aviso = _aviso_progresso.get()
    if aviso is not None:
        aviso({"etapa": etapa, "feito": feito, "total": total, "item": item, "item_etapa": item_etapa})


class Coletor(Protocol):
    fonte_id: str
    exemplo: bool

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta: ...


@dataclass
class ResultadoFonte:
    fonte_id: str
    coleta_id: int
    status: str                 # sucesso ou erro
    itens_novos: int = 0
    itens_alterados: int = 0
    erro: str | None = None
    duracao_s: float | None = None


def ultimo_cursor(conn: sqlite3.Connection, fonte_id: str) -> str | None:
    """O cursor válido é o da última coleta com sucesso, não o da última coleta."""
    linha = conn.execute(
        "SELECT cursor_novo FROM coleta WHERE fonte_id = ? AND status = 'sucesso' ORDER BY id DESC LIMIT 1",
        (fonte_id,),
    ).fetchone()
    return linha["cursor_novo"] if linha else None


def _mensagem_erro(erro: BaseException) -> str:
    return f"{type(erro).__name__}: {erro}"[:TAMANHO_MAXIMO_ERRO]


def sincronizar(conn: sqlite3.Connection, coletores: Sequence[Coletor], *, agora: datetime | str | None = None,
                ao_progresso: Callable[[str, dict], None] | None = None) -> list[ResultadoFonte]:
    """Roda cada coletor em sequência, isolando a falha de cada um: registra a coleta, passa o último cursor
    com sucesso, grava o cursor novo no fim e, se o coletor levantar exceção, desfaz o que não foi confirmado e
    marca a coleta com erro."""
    momento = de_iso(para_iso(agora))
    resultados = []
    for coletor in coletores:
        fonte_id = coletor.fonte_id
        cursor_anterior = ultimo_cursor(conn, fonte_id)
        relogio = time.monotonic()
        coleta_id = conn.execute(
            "INSERT INTO coleta (fonte_id, iniciada_em, status, cursor_anterior) VALUES (?, ?, 'em_andamento', ?)",
            (fonte_id, para_iso(momento), cursor_anterior),
        ).lastrowid
        conn.commit()

        def ao_informar(dados: dict, fonte_id: str = fonte_id) -> None:
            if ao_progresso:
                ao_progresso(fonte_id, dados)

        token = _aviso_progresso.set(ao_informar)
        try:
            retorno = coletor.coletar(conn, cursor_anterior, momento)
            cursor_novo = retorno.cursor if retorno.cursor is not None else cursor_anterior
            duracao_s = round(time.monotonic() - relogio, 3)
            conn.execute(
                "UPDATE coleta SET status = 'sucesso', finalizada_em = ?, duracao_s = ?, cursor_novo = ?, "
                "itens_novos = ?, itens_alterados = ? WHERE id = ?",
                (para_iso(agora_real(momento, relogio)), duracao_s, cursor_novo, retorno.itens_novos,
                 retorno.itens_alterados, coleta_id),
            )
            conn.commit()
            resultado = ResultadoFonte(fonte_id, coleta_id, "sucesso", retorno.itens_novos,
                                       retorno.itens_alterados, duracao_s=duracao_s)
        except Exception as erro:
            conn.rollback()
            mensagem = _mensagem_erro(erro)
            log.warning("Coleta da fonte %s falhou: %s", fonte_id, mensagem)
            duracao_s = round(time.monotonic() - relogio, 3)
            conn.execute(
                "UPDATE coleta SET status = 'erro', finalizada_em = ?, duracao_s = ?, erro = ? WHERE id = ?",
                (para_iso(agora_real(momento, relogio)), duracao_s, mensagem, coleta_id),
            )
            conn.commit()
            resultado = ResultadoFonte(fonte_id, coleta_id, "erro", erro=mensagem, duracao_s=duracao_s)
        finally:
            _aviso_progresso.reset(token)
        if ao_progresso:
            ao_progresso(fonte_id, {"status": resultado.status, "etapa": None, "item": None, "item_etapa": None,
                                    "itens_novos": resultado.itens_novos, "itens_alterados": resultado.itens_alterados,
                                    "erro": resultado.erro, "duracao_s": resultado.duracao_s})
        resultados.append(resultado)
    return resultados


def agora_real(momento: datetime, relogio: float) -> datetime:
    """O momento da sincronização mais o tempo decorrido (relógio monotônico)."""
    return momento + timedelta(seconds=time.monotonic() - relogio)
