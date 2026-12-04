"""Interface comum dos coletores, orquestrador da sincronização e execução em segundo plano.

`sincronizar` separa os coletores em grupos (atributo opcional `grupo` do coletor; sem
ele, o grupo é o próprio `fonte_id`). Grupos diferentes rodam em paralelo, cada um na
própria conexão SQLite; dentro do grupo, as fontes rodam em fila, na ordem recebida.
Para cada fonte:
1. lê o cursor da última coleta com sucesso da fonte e grava a coleta 'em_andamento';
2. `coletor.coletar(conn, cursor, agora)` grava as tabelas da própria fonte e devolve
   os retratos de detecções por escopo e, se tiver, os sinais de risco, que vão para o
   núcleo. Durante a coleta, o coletor pode chamar `informar_progresso(etapa, feito, total)`
   para a tela;
3. tudo da fonte é confirmado em uma transação; se algo falhar, nada da fonte é
   gravado, a coleta fica com status 'erro' e as outras fontes seguem.
Depois de todos os grupos, avalia os riscos do núcleo e grava `metrica_fonte`.

Com `origem` (a tela ou a linha de comando; o seed não tem), a sincronização é registrada na tabela
`sincronizacao` com o processo que a roda (#46): outra só começa quando ela termina ou o processo
dela morre, e a tela enxerga a de outro processo. Antes de começar, a coleta 'em_andamento' de um
processo que morreu passa a 'erro'; a coleta sem sincronização (anterior à #46) só depois de 2 horas.
"""

from __future__ import annotations

import contextvars
import copy
import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from sentinela.banco import agora as agora_utc
from sentinela.banco import de_iso, para_iso
from sentinela.nucleo import (
    Deteccao,
    SinalRisco,
    avaliar_riscos,
    contar_abertos,
    contar_riscos_abertos,
    registrar_deteccoes,
    registrar_sinais,
)

log = logging.getLogger(__name__)

TIPOS_ADERENCIA = ("fixa", "calculada", "contagem", "sem_dado")
TAMANHO_MAXIMO_ERRO = 500
LIMITE_ORFA = timedelta(hours=2)
MENSAGEM_ORFA = "Coleta interrompida: o processo terminou antes do fim"
MAX_GRUPOS_PARALELOS = 4
ETAPA_COLETA = "Coletando as fontes"
ETAPA_CONSOLIDACAO = "Avaliando os riscos e as métricas"
ORIGENS = ("tela", "linha_de_comando")
INTERVALO_PROGRESSO_S = 2.0  # o andamento vai para o banco no máximo a cada 2 s por fonte (#46)
FONTES_NA_DESCRICAO = 3       # acima disso, a mensagem de sincronização em andamento diz só quantas fontes

_aviso_progresso: contextvars.ContextVar[Callable[[dict], None] | None] = contextvars.ContextVar(
    "aviso_progresso", default=None
)


def informar_progresso(etapa: str, feito: int | None = None, total: int | None = None, *,
                       item: str | None = None, item_etapa: str | None = None) -> None:
    """Chamada pelo coletor durante `coletar` para mostrar a etapa na tela.

    Com `total`, a tela mostra uma barra determinada (`feito` de `total`); sem ele, uma
    barra indeterminada com a contagem `feito`. `item` é o id do item em andamento (a tela Coletas
    marca a linha dele) e `item_etapa`, onde ele está (ex.: a aba e o visual). Toda chamada substitui
    os quatro campos. Fora de uma sincronização, não faz nada.
    """
    aviso = _aviso_progresso.get()
    if aviso is not None:
        aviso({"etapa": etapa, "feito": feito, "total": total, "item": item, "item_etapa": item_etapa})


def grupo_do_coletor(coletor: Coletor) -> str:
    return getattr(coletor, "grupo", None) or coletor.fonte_id


def agrupar(coletores: Sequence[Coletor]) -> list[list[Coletor]]:
    """Grupos na ordem em que aparecem; dentro de cada grupo, a ordem recebida."""
    grupos: dict[str, list[Coletor]] = {}
    for coletor in coletores:
        grupos.setdefault(grupo_do_coletor(coletor), []).append(coletor)
    return list(grupos.values())


@dataclass
class ResultadoColeta:
    cursor: str | None = None
    itens_novos: int = 0
    itens_alterados: int = 0
    retratos: list[tuple[str, list[Deteccao]]] = field(default_factory=list)
    # O retrato completo dos sinais de risco da fonte (#32); None não mexe nos riscos dela.
    sinais: list[SinalRisco] | None = None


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
        return cls(
            aderencia_tipo=aderencia_tipo,
            completude=completude,
            completude_numerador=numerador,
            completude_denominador=denominador,
            **extras,
        )


class Coletor(Protocol):
    """Opcionais: o atributo `grupo` (str), e fontes do mesmo grupo nunca rodam ao mesmo tempo; e o atributo
    `forcar` (bool), que o coletor tem quando a coleta pode ser forçada (refazer o que ainda está na validade).
    """

    fonte_id: str
    exemplo: bool

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta: ...

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte: ...


@dataclass
class ResultadoFonte:
    fonte_id: str
    coleta_id: int
    status: str
    itens_novos: int = 0
    itens_alterados: int = 0
    deteccoes: int = 0
    erro: str | None = None
    iniciada_em: str | None = None
    finalizada_em: str | None = None
    duracao_s: float | None = None


Progresso = Callable[[str, dict], None]


def ultimo_cursor(conn: sqlite3.Connection, fonte_id: str, exemplo: bool) -> str | None:
    linha = conn.execute(
        "SELECT cursor_novo FROM coleta WHERE fonte_id = ? AND exemplo = ? AND status = 'sucesso' "
        "ORDER BY id DESC LIMIT 1",
        (fonte_id, int(exemplo)),
    ).fetchone()
    return linha["cursor_novo"] if linha else None


def _mensagem_erro(erro: BaseException) -> str:
    texto = f"{type(erro).__name__}: {erro}"
    return texto[:TAMANHO_MAXIMO_ERRO]


def sincronizar(
    conn: sqlite3.Connection,
    coletores: Sequence[Coletor],
    *,
    agora: datetime | str | None = None,
    ao_progresso: Progresso | None = None,
    abrir_conexao: Callable[[], sqlite3.Connection] | None = None,
    max_paralelo: int = MAX_GRUPOS_PARALELOS,
    origem: str | None = "linha_de_comando",
) -> list[ResultadoFonte]:
    """Sem `abrir_conexao`, os grupos rodam em sequência na própria `conn` (seed e testes).

    Com `origem`, registra a sincronização e levanta SincronizacaoEmAndamento se outro processo vivo estiver
    sincronizando; sem ela (o seed), só encerra as coletas órfãs.
    """
    if origem is not None and origem not in ORIGENS:
        raise ValueError(f"origem inválida: {origem!r}")
    momento = de_iso(para_iso(agora))
    if origem is None:
        _encerrar_orfas(conn, momento)
        conn.commit()
        return _sincronizar(conn, coletores, momento, ao_progresso, abrir_conexao, max_paralelo, None)
    sincronizacao_id = _registrar_sincronizacao(conn, coletores, origem, momento)
    erro = None
    try:
        return _sincronizar(conn, coletores, momento, ao_progresso, abrir_conexao, max_paralelo, sincronizacao_id)
    except BaseException as excecao:
        erro = _mensagem_erro(excecao)
        raise
    finally:
        _finalizar_sincronizacao(conn, sincronizacao_id, erro, abrir_conexao)


def _sincronizar(
    conn: sqlite3.Connection,
    coletores: Sequence[Coletor],
    momento: datetime,
    ao_progresso: Progresso | None,
    abrir_conexao: Callable[[], sqlite3.Connection] | None,
    max_paralelo: int,
    sincronizacao_id: int | None,
) -> list[ResultadoFonte]:
    inicio_real = datetime.now(UTC)

    def avisar(fonte_id: str, **dados) -> None:
        if ao_progresso:
            ao_progresso(fonte_id, dados)

    def rodar_grupo(grupo: list[Coletor]) -> list[ResultadoFonte]:
        conexao = abrir_conexao() if abrir_conexao else conn
        try:
            return [_coletar_fonte(conexao, coletor, momento, inicio_real, avisar, sincronizacao_id, abrir_conexao)
                    for coletor in grupo]
        finally:
            if conexao is not conn:
                conexao.close()

    grupos = agrupar(coletores)
    if abrir_conexao is not None and len(grupos) > 1:
        with ThreadPoolExecutor(max_workers=min(max_paralelo, len(grupos)), thread_name_prefix="sync") as pool:
            por_grupo = list(pool.map(rodar_grupo, grupos))
    else:
        por_grupo = [rodar_grupo(grupo) for grupo in grupos]
    por_coletor = {
        id(coletor): resultado
        for grupo, lista in zip(grupos, por_grupo, strict=True)
        for coletor, resultado in zip(grupo, lista, strict=True)
    }
    resultados = [por_coletor[id(coletor)] for coletor in coletores]

    avaliar_riscos(conn, agora=momento)
    conn.commit()

    for coletor, resultado in zip(coletores, resultados, strict=True):
        if not _gravar_metricas(conn, coletor, resultado, momento):
            avisar(coletor.fonte_id, **_dados_progresso(resultado))
    return resultados


def _dados_progresso(resultado: ResultadoFonte) -> dict:
    return {
        "status": resultado.status,
        "etapa": None,
        "item": None,
        "item_etapa": None,
        "itens_novos": resultado.itens_novos,
        "itens_alterados": resultado.itens_alterados,
        "deteccoes": resultado.deteccoes,
        "erro": resultado.erro,
        "finalizada_em": resultado.finalizada_em,
        "duracao_s": resultado.duracao_s,
    }


def _coletar_fonte(
    conn: sqlite3.Connection,
    coletor: Coletor,
    momento: datetime,
    inicio_real: datetime,
    avisar: Callable[..., None],
    sincronizacao_id: int | None = None,
    abrir_conexao: Callable[[], sqlite3.Connection] | None = None,
) -> ResultadoFonte:
    """`iniciada_em` é o início real da fonte (o momento da sincronização mais o tempo decorrido). Na
    sincronização registrada e com `abrir_conexao`, o andamento também vai para a linha da coleta."""
    fonte_id = coletor.fonte_id
    cursor_anterior = ultimo_cursor(conn, fonte_id, coletor.exemplo)
    iniciada_em = _decorrido(momento, inicio_real)
    relogio = time.monotonic()
    coleta_id = conn.execute(
        "INSERT INTO coleta (fonte_id, iniciada_em, status, cursor_anterior, exemplo, sincronizacao_id) "
        "VALUES (?, ?, 'em_andamento', ?, ?, ?)",
        (fonte_id, iniciada_em, cursor_anterior, int(coletor.exemplo), sincronizacao_id),
    ).lastrowid
    conn.commit()
    avisar(fonte_id, status="em_andamento", iniciada_em=iniciada_em, etapa=None, feito=None, total=None, item=None,
           item_etapa=None)

    gravador = (_GravadorProgresso(abrir_conexao, coleta_id)
                if sincronizacao_id is not None and abrir_conexao is not None else None)

    def ao_informar(dados: dict) -> None:
        avisar(fonte_id, **dados)
        if gravador is not None:
            gravador(dados)

    token = _aviso_progresso.set(ao_informar)
    try:
        retorno = coletor.coletar(conn, cursor_anterior, momento)
        deteccoes = 0
        for escopo, lista in retorno.retratos:
            registrar_deteccoes(
                conn, escopo, lista, coleta_id=coleta_id, agora=momento, exemplo=coletor.exemplo
            )
            deteccoes += len(lista)
        if retorno.sinais is not None:
            registrar_sinais(conn, fonte_id, retorno.sinais, agora=momento, exemplo=coletor.exemplo)
        cursor_novo = retorno.cursor if retorno.cursor is not None else cursor_anterior
        finalizada_em = _decorrido(momento, inicio_real)
        duracao_s = _duracao(relogio)
        conn.execute(
            "UPDATE coleta SET status = 'sucesso', finalizada_em = ?, duracao_s = ?, cursor_novo = ?, "
            "itens_novos = ?, itens_alterados = ?, deteccoes = ? WHERE id = ?",
            (finalizada_em, duracao_s, cursor_novo, retorno.itens_novos, retorno.itens_alterados, deteccoes,
             coleta_id),
        )
        conn.commit()
        resultado = ResultadoFonte(
            fonte_id, coleta_id, "sucesso", retorno.itens_novos, retorno.itens_alterados, deteccoes,
        )
    except Exception as erro:
        conn.rollback()
        mensagem = _mensagem_erro(erro)
        log.warning("Coleta da fonte %s falhou: %s", fonte_id, mensagem)
        finalizada_em = _decorrido(momento, inicio_real)
        duracao_s = _duracao(relogio)
        conn.execute(
            "UPDATE coleta SET status = 'erro', finalizada_em = ?, duracao_s = ?, erro = ? WHERE id = ?",
            (finalizada_em, duracao_s, mensagem, coleta_id),
        )
        conn.commit()
        resultado = ResultadoFonte(fonte_id, coleta_id, "erro", erro=mensagem)
    finally:
        _aviso_progresso.reset(token)
        if gravador is not None:
            gravador.fechar()

    resultado.iniciada_em = iniciada_em
    resultado.finalizada_em = finalizada_em
    resultado.duracao_s = duracao_s
    avisar(fonte_id, **_dados_progresso(resultado))
    return resultado


def _encerrar_orfas(conn: sqlite3.Connection, momento: datetime) -> None:
    """A sincronização aberta de um processo que morreu (ou deste processo, que só roda uma por vez) fecha com
    erro, e as coletas 'em_andamento' dela viram 'erro'. A coleta sem sincronização (anterior à #46) vira 'erro'
    depois de LIMITE_ORFA, para não encerrar a de um processo com o código antigo. Não faz commit.
    """
    mortas = [
        linha["id"] for linha in conn.execute(
            "SELECT id, pid, processo_iniciado FROM sincronizacao WHERE finalizada_em IS NULL")
        if linha["pid"] == os.getpid() or not processo_vivo(linha["pid"], linha["processo_iniciado"])
    ]
    if mortas:
        marcas = ",".join("?" * len(mortas))
        conn.execute(f"UPDATE sincronizacao SET finalizada_em = ?, erro = ? WHERE id IN ({marcas})",
                     (para_iso(agora_utc()), MENSAGEM_ORFA, *mortas))
    conn.execute(
        "UPDATE coleta SET status = 'erro', finalizada_em = ?, erro = ? WHERE status = 'em_andamento' AND "
        "sincronizacao_id IN (SELECT id FROM sincronizacao WHERE finalizada_em IS NOT NULL)",
        (para_iso(momento), MENSAGEM_ORFA),
    )
    conn.execute(
        "UPDATE coleta SET status = 'erro', finalizada_em = ?, erro = ? "
        "WHERE status = 'em_andamento' AND sincronizacao_id IS NULL AND iniciada_em < ?",
        (para_iso(momento), MENSAGEM_ORFA, para_iso(momento - LIMITE_ORFA)),
    )


# --- quem está sincronizando (#46)

def _inicio_do_processo(pid: int) -> str | None:
    """O início do processo em ticks desde o boot (campo 22 do /proc/<pid>/stat); None fora do Linux ou sem ele."""
    try:
        texto = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    campos = texto.rpartition(")")[2].split()
    return campos[19] if len(campos) > 19 else None


def processo_vivo(pid: int, iniciado: str | None) -> bool:
    """Com o início gravado, o processo só está vivo se o pid ainda for dele (o pid pode ter sido reaproveitado)."""
    if iniciado is not None:
        return _inicio_do_processo(pid) == iniciado
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class SincronizacaoEmAndamento(RuntimeError):
    """Outro processo vivo está sincronizando (a linha de comando, um script ou o serviço)."""

    def __init__(self, descricao: str, iniciada_em: str) -> None:
        self.descricao = descricao
        self.desde = de_iso(iniciada_em).astimezone().strftime("%H:%M")
        super().__init__(f"Já há uma sincronização em andamento ({descricao}, desde {self.desde}). Espere terminar.")


def sincronizacao_ativa(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """A sincronização aberta de outro processo vivo, ou None. As deste processo não contam: ele só roda uma por
    vez, e a que ficou aberta nele é resto de uma falha."""
    for linha in conn.execute("SELECT * FROM sincronizacao WHERE finalizada_em IS NULL ORDER BY id"):
        if linha["pid"] != os.getpid() and processo_vivo(linha["pid"], linha["processo_iniciado"]):
            return linha
    return None


def _em_andamento(conn: sqlite3.Connection, ativa: sqlite3.Row) -> SincronizacaoEmAndamento:
    ids = [f["fonte_id"] for f in json.loads(ativa["fontes"])]
    if len(ids) > FONTES_NA_DESCRICAO:
        descricao = f"{len(ids)} fontes"
    else:
        nomes = _nomes_fontes(conn, ids)
        descricao = ", ".join(nomes.get(i, i) for i in ids) or "nenhuma fonte"
    return SincronizacaoEmAndamento(descricao, ativa["iniciada_em"])


def item_forcado(coletores: Sequence[Coletor]) -> str | None:
    """O item que a sincronização forçou sozinho (#49): uma fonte só, forçada, com um item em `forcar_itens`."""
    if len(coletores) != 1 or not getattr(coletores[0], "forcar", False):
        return None
    itens = getattr(coletores[0], "forcar_itens", None)
    return next(iter(itens)) if itens and len(itens) == 1 else None


def nome_do_item_forcado(conn: sqlite3.Connection, coletor: Coletor, item_id: str) -> str | None:
    """O nome do item pelo coletor (`nome_do_item`, opcional); sem nome, o histórico mostra o id."""
    nomear = getattr(coletor, "nome_do_item", None)
    return nomear(conn, item_id) if nomear is not None else None


def _registrar_sincronizacao(conn: sqlite3.Connection, coletores: Sequence[Coletor], origem: str,
                             momento: datetime) -> int:
    """Confere e grava numa transação só (BEGIN IMMEDIATE), para dois processos não começarem juntos."""
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        ativa = sincronizacao_ativa(conn)
        if ativa is not None:
            raise _em_andamento(conn, ativa)
        _encerrar_orfas(conn, momento)
        fontes = [{"fonte_id": c.fonte_id, "grupo": grupo_do_coletor(c)} for c in coletores]
        item_id = item_forcado(coletores)
        sincronizacao_id = conn.execute(
            "INSERT INTO sincronizacao (origem, pid, processo_iniciado, fonte_id, forcada, fontes, iniciada_em, "
            "item_forcado, item_forcado_nome) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (origem, os.getpid(), _inicio_do_processo(os.getpid()),
             coletores[0].fonte_id if len(coletores) == 1 else None,
             int(any(getattr(c, "forcar", False) for c in coletores)), _json(fontes), para_iso(agora_utc()),
             item_id, nome_do_item_forcado(conn, coletores[0], item_id) if item_id else None),
        ).lastrowid
        conn.commit()
        return sincronizacao_id
    except BaseException:
        conn.rollback()
        raise


def _finalizar_sincronizacao(conn: sqlite3.Connection, sincronizacao_id: int, erro: str | None,
                             abrir_conexao: Callable[[], sqlite3.Connection] | None) -> None:
    """Fecha a sincronização. Se a conexão dela falhar, tenta numa nova: aberta, ela travaria as próximas."""
    for tentativa in range(2):
        alvo = conn if tentativa == 0 else (abrir_conexao() if abrir_conexao else None)
        if alvo is None:
            break
        try:
            alvo.rollback()
            alvo.execute("UPDATE sincronizacao SET finalizada_em = ?, erro = ? WHERE id = ?",
                         (para_iso(agora_utc()), erro, sincronizacao_id))
            alvo.commit()
            return
        except sqlite3.Error as falha:
            log.warning("Não foi possível fechar a sincronização %s: %s", sincronizacao_id, falha)
        finally:
            if alvo is not conn:
                alvo.close()


class _GravadorProgresso:
    """Grava o andamento da fonte na linha da coleta, para outro processo (a tela do serviço) mostrar. No máximo a
    cada INTERVALO_PROGRESSO_S, numa conexão própria que não espera a trava: com o banco ocupado, pula a gravação
    e tenta na próxima chamada, porque o andamento é só informativo e não pode segurar a coleta."""

    def __init__(self, abrir_conexao: Callable[[], sqlite3.Connection], coleta_id: int) -> None:
        self._abrir_conexao = abrir_conexao
        self._coleta_id = coleta_id
        self._conn: sqlite3.Connection | None = None
        self._ultimo: float | None = None

    def __call__(self, dados: dict) -> None:
        relogio = time.monotonic()
        if self._ultimo is not None and relogio - self._ultimo < INTERVALO_PROGRESSO_S:
            return
        try:
            if self._conn is None:
                self._conn = self._abrir_conexao()
                self._conn.execute("PRAGMA busy_timeout = 0")
            self._conn.execute(
                "UPDATE coleta SET etapa = ?, feito = ?, total = ?, item = ?, item_etapa = ?, progresso_em = ? "
                "WHERE id = ?",
                (dados.get("etapa"), dados.get("feito"), dados.get("total"), dados.get("item"),
                 dados.get("item_etapa"), para_iso(agora_utc()), self._coleta_id))
            self._conn.commit()
            self._ultimo = relogio
        except sqlite3.Error:
            if self._conn is not None:
                self._conn.rollback()

    def fechar(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


def _nomes_fontes(conn: sqlite3.Connection, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    linhas = conn.execute(f"SELECT id, nome FROM fonte WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
    return {linha["id"]: linha["nome"] for linha in linhas}


def execucao_externa(conn: sqlite3.Connection) -> dict | None:
    """A última sincronização de fora da tela (linha de comando ou script), no formato da execução da tela: em
    andamento enquanto o processo dela vive; senão, concluída (a do processo que morreu no meio, com o erro)."""
    linha = conn.execute("SELECT * FROM sincronizacao WHERE origem = 'linha_de_comando' "
                         "ORDER BY id DESC LIMIT 1").fetchone()
    if linha is None:
        return None
    viva = linha["finalizada_em"] is None and processo_vivo(linha["pid"], linha["processo_iniciado"])
    coletas = {c["fonte_id"]: c for c in conn.execute("SELECT * FROM coleta WHERE sincronizacao_id = ?",
                                                     (linha["id"],))}
    previstas = json.loads(linha["fontes"])
    nomes = _nomes_fontes(conn, [f["fonte_id"] for f in previstas])
    fontes = []
    for prevista in previstas:
        fonte_id = prevista["fonte_id"]
        coleta = coletas.get(fonte_id)
        status = coleta["status"] if coleta else "pendente"
        erro = coleta["erro"] if coleta else None
        if status == "em_andamento" and not viva:
            status, erro = "erro", MENSAGEM_ORFA
        andamento = status == "em_andamento"
        fontes.append({
            "fonte_id": fonte_id,
            "nome": nomes.get(fonte_id, fonte_id),
            "grupo": prevista["grupo"],
            "status": status,
            **{campo: coleta[campo] if andamento else None
               for campo in ("etapa", "feito", "total", "item", "item_etapa")},
            **{campo: coleta[campo] if coleta else 0 for campo in ("itens_novos", "itens_alterados", "deteccoes")},
            "erro": erro,
            **{campo: coleta[campo] if coleta else None for campo in ("iniciada_em", "finalizada_em", "duracao_s")},
        })
    erro = linha["erro"] or (None if viva or linha["finalizada_em"] else MENSAGEM_ORFA)
    return _com_totais({
        "id": f"externa-{linha['id']}",
        "origem": "externa",
        "status": "em_andamento" if viva else "concluida",
        "fonte_id": linha["fonte_id"],
        "forcada": bool(linha["forcada"]),
        "item_forcado": linha["item_forcado"],
        "item_forcado_nome": linha["item_forcado_nome"],
        "iniciada_em": linha["iniciada_em"],
        "finalizada_em": linha["finalizada_em"],
        "erro": erro,
        "fontes": fontes,
    })


def _duracao(relogio: float) -> float:
    """Segundos de trabalho desde `relogio` (time.monotonic, que não conta a máquina suspensa; #26)."""
    return round(time.monotonic() - relogio, 1)


def _decorrido(momento: datetime, inicio_real: datetime) -> str:
    return para_iso(momento + (datetime.now(UTC) - inicio_real))


def _gravar_metricas(
    conn: sqlite3.Connection, coletor: Coletor, resultado: ResultadoFonte, momento: datetime
) -> bool:
    """Grava a métrica da fonte. Se falhar, marca a coleta com erro e devolve False."""
    try:
        metricas = coletor.metricas(conn, momento)
        if metricas.aderencia_tipo not in TIPOS_ADERENCIA:
            raise ValueError(f"aderencia_tipo inválido: {metricas.aderencia_tipo!r}")
        problemas, a_triar = contar_abertos(conn, coletor.fonte_id, coletor.exemplo)
        riscos = contar_riscos_abertos(conn, exemplo=coletor.exemplo, origem=coletor.fonte_id, agora=momento)
        conn.execute(
            "INSERT INTO metrica_fonte (fonte_id, coleta_id, calculada_em, completude, "
            "completude_numerador, completude_denominador, aderencia, aderencia_tipo, "
            "problemas_abertos, riscos_abertos, a_triar, detalhes, exemplo) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, json(?), ?)",
            (coletor.fonte_id, resultado.coleta_id, para_iso(momento), metricas.completude,
             metricas.completude_numerador, metricas.completude_denominador, metricas.aderencia,
             metricas.aderencia_tipo, problemas, riscos, a_triar,
             None if metricas.detalhes is None else _json(metricas.detalhes), int(coletor.exemplo)),
        )
        conn.commit()
        return True
    except Exception as erro:
        conn.rollback()
        mensagem = _mensagem_erro(erro)
        log.warning("Métricas da fonte %s falharam: %s", coletor.fonte_id, mensagem)
        resultado.status = "erro"
        resultado.erro = f"{resultado.erro}; Métricas: {mensagem}" if resultado.erro else f"Métricas: {mensagem}"
        conn.execute(
            "UPDATE coleta SET status = 'erro', erro = ? WHERE id = ?",
            (resultado.erro[:TAMANHO_MAXIMO_ERRO], resultado.coleta_id),
        )
        conn.commit()
        return False


def _json(dados: dict) -> str:
    return json.dumps(dados, ensure_ascii=False)


class FonteSemColetor(LookupError):
    """Pedido de sincronização de uma fonte que não tem coletor (ponto cego, inativa ou inexistente)."""


class FonteNaoForcavel(ValueError):
    """Pedido para forçar a coleta de uma fonte cujo coletor não tem essa opção (ou sem dizer a fonte)."""


class ErroItemColeta(Exception):
    """Ação recusada sobre um item da tela Coletas. `tipo`: nao_encontrado, conflito ou invalido."""

    def __init__(self, mensagem: str, tipo: str) -> None:
        super().__init__(mensagem)
        self.tipo = tipo


def operacional(coletor: Coletor) -> bool:
    """O coletor que mostra os próprios itens na tela Coletas: `visao_operacional(conn, agora)` devolve a lista e
    `item_operacional(conn, item_id, agora)` o detalhe de um item (None se ele não existe); o formato comum está em
    `secoes.py`. O opcional `alterar_ingestao(conn, item_id, ativa, usuario, motivo, agora)` liga ou desliga a coleta
    de um item, e o par `forcar_itens` e `conferir_item_forcavel(conn, item_id)` permite forçar um item só (#25)."""
    return callable(getattr(coletor, "visao_operacional", None)) and callable(getattr(coletor, "item_operacional", None))


def forcavel(coletor: Coletor) -> bool:
    return hasattr(coletor, "forcar")


def forcavel_por_item(coletor: Coletor) -> bool:
    """O coletor que força um item só (#25): com `forcar_itens`, a coleta forçada se limita a esses itens, e
    `conferir_item_forcavel(conn, item_id)` levanta ErroItemColeta se o item não existe ou não pode ser coletado."""
    return (forcavel(coletor) and hasattr(coletor, "forcar_itens")
            and callable(getattr(coletor, "conferir_item_forcavel", None)))


class GerenciadorSync:
    """Roda uma sincronização por vez em segundo plano e expõe o andamento por fonte."""

    def __init__(
        self,
        abrir_conexao: Callable[[], sqlite3.Connection],
        fabrica_coletores: Callable[[], Sequence[Coletor]],
    ) -> None:
        self._abrir_conexao = abrir_conexao
        self._fabrica_coletores = fabrica_coletores
        self._trava = threading.Lock()
        self._execucao: dict | None = None
        self._thread: threading.Thread | None = None
        self._contador = 0

    def estado(self) -> dict | None:
        """A execução da tela em andamento; senão, a de fora em andamento (#46); senão, a que terminou por último."""
        with self._trava:
            propria = copy.deepcopy(self._execucao)
        if propria and propria["status"] == "em_andamento":
            return _com_totais(propria)
        try:
            conn = self._abrir_conexao()
            try:
                externa = execucao_externa(conn)
            finally:
                conn.close()
        except sqlite3.Error as erro:
            log.warning("Não foi possível ler a sincronização de fora da tela: %s", erro)
            externa = None
        if externa and externa["status"] == "em_andamento":
            return externa
        candidatas = [e for e in (propria, externa) if e]
        if not candidatas:
            return None
        return _com_totais(max(candidatas, key=lambda e: e.get("finalizada_em") or e.get("iniciada_em") or ""))

    def iniciar(self, em_segundo_plano: bool = True, fonte_id: str | None = None, forcar: bool = False,
                item_id: str | None = None) -> dict | None:
        """Começa uma sincronização de todas as fontes, ou só de `fonte_id`; com `item_id`, forçada e só desse item
        da fonte (#25). Quem chama confere o item antes (`conferir_item_forcavel`).

        Devolve None se já houver uma em andamento; levanta FonteSemColetor se `fonte_id` não tiver coletor e
        FonteNaoForcavel se `forcar` vier sem fonte ou para um coletor sem essa opção (ou `item_id` para um coletor
        que não força um item só) e SincronizacaoEmAndamento se outro processo (a linha de comando ou um script)
        estiver sincronizando.
        """
        forcar = forcar or item_id is not None
        with self._trava:
            if self._execucao and self._execucao["status"] == "em_andamento":
                return None
            conn = self._abrir_conexao()
            try:
                ativa = sincronizacao_ativa(conn)
                if ativa is not None:
                    raise _em_andamento(conn, ativa)
            finally:
                conn.close()
            coletores = list(self._fabrica_coletores())
            if fonte_id is not None:
                coletores = [c for c in coletores if c.fonte_id == fonte_id]
                if not coletores:
                    raise FonteSemColetor(fonte_id)
            if forcar:
                if fonte_id is None or not all(forcavel(c) for c in coletores):
                    raise FonteNaoForcavel(fonte_id)
                if item_id is not None and not all(forcavel_por_item(c) for c in coletores):
                    raise FonteNaoForcavel(fonte_id)
                for coletor in coletores:
                    coletor.forcar = True
                    if item_id is not None:
                        coletor.forcar_itens = frozenset({item_id})
            nomes = self._nomes_fontes([c.fonte_id for c in coletores])
            nome_item = self._nome_do_item(coletores[0], item_id) if item_id is not None else None
            self._contador += 1
            self._execucao = {
                "id": self._contador,
                "origem": "tela",
                "status": "em_andamento",
                "fonte_id": fonte_id,
                "forcada": forcar,
                "item_forcado": item_id,
                "item_forcado_nome": nome_item,
                "iniciada_em": para_iso(agora_utc()),
                "finalizada_em": None,
                "erro": None,
                "fontes": [
                    {
                        "fonte_id": c.fonte_id,
                        "nome": nomes.get(c.fonte_id, c.fonte_id),
                        "grupo": grupo_do_coletor(c),
                        "status": "pendente",
                        "etapa": None,
                        "feito": None,
                        "total": None,
                        "item": None,
                        "item_etapa": None,
                        "itens_novos": 0,
                        "itens_alterados": 0,
                        "deteccoes": 0,
                        "erro": None,
                        "iniciada_em": None,
                        "finalizada_em": None,
                        "duracao_s": None,
                    }
                    for c in coletores
                ],
            }
            estado = _com_totais(copy.deepcopy(self._execucao))
        if em_segundo_plano:
            self._thread = threading.Thread(target=self._rodar, args=(coletores,), daemon=True)
            self._thread.start()
        else:
            self._rodar(coletores)
        return estado

    def aguardar(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _nomes_fontes(self, ids: list[str]) -> dict[str, str]:
        conn = self._abrir_conexao()
        try:
            return _nomes_fontes(conn, ids)
        finally:
            conn.close()

    def _nome_do_item(self, coletor: Coletor, item_id: str) -> str | None:
        conn = self._abrir_conexao()
        try:
            return nome_do_item_forcado(conn, coletor, item_id)
        finally:
            conn.close()

    def _atualizar_fonte(self, fonte_id: str, dados: dict) -> None:
        with self._trava:
            for fonte in self._execucao["fontes"]:
                if fonte["fonte_id"] == fonte_id:
                    fonte.update(dados)

    def _rodar(self, coletores: list[Coletor]) -> None:
        erro_geral = None
        conn = None
        try:
            conn = self._abrir_conexao()
            sincronizar(conn, coletores, ao_progresso=self._atualizar_fonte, abrir_conexao=self._abrir_conexao,
                        origem="tela")
        except SincronizacaoEmAndamento as erro:
            erro_geral = str(erro)
        except Exception as erro:
            erro_geral = _mensagem_erro(erro)
            log.exception("Sincronização interrompida")
        finally:
            if conn is not None:
                conn.close()
            with self._trava:
                self._execucao["status"] = "concluida"
                self._execucao["finalizada_em"] = para_iso(agora_utc())
                self._execucao["erro"] = erro_geral


def _com_totais(execucao: dict | None) -> dict | None:
    """Acrescenta a etapa geral e as contagens, para a tela só exibir."""
    if execucao is None:
        return None
    fontes = execucao.get("fontes") or []
    concluidas = sum(1 for f in fontes if f.get("status") in ("sucesso", "erro"))
    etapa = None
    if execucao.get("status") == "em_andamento":
        etapa = ETAPA_CONSOLIDACAO if fontes and concluidas == len(fontes) else ETAPA_COLETA
    execucao.update(
        etapa=etapa,
        total_fontes=len(fontes),
        fontes_concluidas=concluidas,
        fontes_com_erro=sum(1 for f in fontes if f.get("status") == "erro"),
    )
    return execucao
