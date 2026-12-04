"""Conexão SQLite, migrações e datas.

Datas são gravadas como texto ISO 8601 em UTC (`2026-11-16T12:00:00Z`), que o
SQLite entende em `julianday()` e que ordena corretamente como texto.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from sentinela.config import diretorio_dados

FORMATO_DATA = "%Y-%m-%dT%H:%M:%SZ"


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


def caminho_banco() -> Path:
    return diretorio_dados() / "sentinela.db"


def conectar(caminho: Path | str | None = None) -> sqlite3.Connection:
    caminho = Path(caminho) if caminho else caminho_banco()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(caminho, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _arquivos_migracao() -> list[tuple[str, str]]:
    pasta = resources.files("sentinela") / "migracoes"
    arquivos = sorted(
        (item.name, item.read_text(encoding="utf-8"))
        for item in pasta.iterdir()
        if item.name.endswith(".sql")
    )
    return [(nome.removesuffix(".sql"), sql) for nome, sql in arquivos]


def migrar(conn: sqlite3.Connection) -> list[str]:
    """Aplica as migrações pendentes, cada uma em uma transação. Devolve as aplicadas.

    Como no roteiro do SQLite para refazer uma tabela, as chaves estrangeiras ficam desligadas durante a migração
    (assim uma tabela referenciada pode ser refeita) e são conferidas antes do commit (#41).
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS migracao (versao TEXT PRIMARY KEY, aplicada_em TEXT NOT NULL)"
    )
    conn.commit()
    aplicadas = {linha["versao"] for linha in conn.execute("SELECT versao FROM migracao")}
    novas = []
    chaves_ligadas = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        for versao, sql in _arquivos_migracao():
            if versao in aplicadas:
                continue
            versao_sql = versao.replace("'", "''")
            try:
                conn.executescript(
                    f"BEGIN;\n{sql}\nINSERT INTO migracao (versao, aplicada_em) "
                    f"VALUES ('{versao_sql}', '{para_iso(None)}');"
                )
                violacoes = conn.execute("PRAGMA foreign_key_check").fetchall()
                if violacoes:
                    raise sqlite3.IntegrityError(
                        f"A migração {versao} deixou {len(violacoes)} chave(s) estrangeira(s) sem par, "
                        f"a primeira na tabela {violacoes[0][0]}")
                conn.commit()
            except sqlite3.Error:
                if conn.in_transaction:
                    conn.rollback()
                raise
            novas.append(versao)
    finally:
        conn.execute(f"PRAGMA foreign_keys = {'ON' if chaves_ligadas else 'OFF'}")
    return novas


def criar_banco(caminho: Path | str | None = None, do_zero: bool = False) -> sqlite3.Connection:
    caminho = Path(caminho) if caminho else caminho_banco()
    if do_zero:
        for sufixo in ("", "-wal", "-shm"):
            Path(f"{caminho}{sufixo}").unlink(missing_ok=True)
    conn = conectar(caminho)
    migrar(conn)
    return conn
