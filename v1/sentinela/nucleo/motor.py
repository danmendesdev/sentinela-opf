"""Motor do núcleo (#32): transforma detecções em incidentes e liga cada um ao problema da causa, ou à fila a triar.

Contrato com os coletores:
- O incidente é a ocorrência, identificada no escopo pela chave `origem|rota|tipo`. Cada chamada a
  `registrar_deteccoes` entrega o retrato completo e atual de um escopo (o recorte que a coleta enxergou por inteiro:
  um chamado, um anexo, um dia do painel). Incidente aberto do escopo que não está no retrato é resolvido. Escopos
  que a coleta não releu ficam intactos. Repetir a mesma coleta não duplica nada.
- Quando a coleta sabe a causa, o incidente vai para o problema automático da mesma chave, seguindo um juntar
  (`agrupado_em`). Quando não sabe (`Deteccao.triar`), ele nasce a triar: passa pelas regras de triagem da origem e,
  sem regra que case, espera uma pessoa.
- A decisão da pessoa vale mais que a automação: o motor nunca troca o problema de um incidente que já existe, a
  regra só pega o incidente que ninguém triou e a coleta não troca o nome nem o item dados à mão.
- O problema que recebe incidente reabre, mesmo fechado à mão (evento `reaberto`). Sem incidente aberto, o
  problema aberto fica resolvido (evento `resolvido`). A idade (`aberto_em`) conta da ocorrência na fonte.
- O prazo regulatório é de cada incidente (o prazo que a fonte dá para corrigir); o do problema é o menor entre os
  incidentes abertos.
- Exemplo e dado real nunca se misturam: a chave do problema é única por (chave, exemplo), e a regra de triagem só
  vale no mesmo `exemplo`.
- Os riscos ficam em `riscos.py`; o motor não os avalia, quem chama roda `avaliar_riscos` no fim.
- O núcleo não faz commit: quem chama controla a transação.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from sentinela.banco import para_iso

log = logging.getLogger(__name__)

SEPARADOR_CHAVE = "|"
FUSO_PRAZO = ZoneInfo("America/Sao_Paulo")  # data sem hora vale em Brasília


def montar_chave(origem: str, rota: str, tipo: str) -> str:
    if not origem or not tipo:
        raise ValueError("origem e tipo são obrigatórios na chave")
    for nome, valor in (("origem", origem), ("rota", rota), ("tipo", tipo)):
        if SEPARADOR_CHAVE in valor:
            raise ValueError(f"{nome} não pode conter '{SEPARADOR_CHAVE}': {valor!r}")
    return SEPARADOR_CHAVE.join((origem, rota, tipo))


@dataclass(frozen=True)
class Deteccao:
    origem: str
    rota: str
    tipo: str
    descricao: str = ""
    familia_api: str | None = None
    marca: str | None = None
    evidencia_tipo: str | None = None
    evidencia_id: str | None = None
    prazo_regulatorio: str | None = None  # prazo que a fonte dá para corrigir: data ou data e hora ISO
    titulo: str = ""  # nome do problema automático, pela causa (#34); vale para a chave toda
    nome: str = ""  # nome do incidente (no Service Desk, o título do chamado); vazio usa o título
    triar: bool = False  # a coleta não sabe a causa: o incidente nasce sem problema
    item: str | None = None  # item do Manual de Monitoramento do assunto
    referencia: str | None = None  # o objeto da fonte, pelo qual o risco liga o incidente
    ocorrido_em: str | None = None  # quando ocorreu na fonte: data ou data e hora ISO; vazio é a detecção

    @property
    def chave(self) -> str:
        return montar_chave(self.origem, self.rota, self.tipo)

    @property
    def nome_do_incidente(self) -> str:
        return self.nome or self.titulo or self.descricao or self.tipo


@dataclass
class ResultadoRegistro:
    novos: int = 0
    mantidos: int = 0
    resolvidos: int = 0
    a_triar: int = 0
    triados_por_regra: int = 0
    problemas_criados: int = 0
    problemas_reabertos: int = 0
    problemas_resolvidos: int = 0


def registrar_deteccoes(
    conn: sqlite3.Connection,
    escopo: str,
    deteccoes: Iterable[Deteccao],
    *,
    coleta_id: int | None = None,
    agora: datetime | str | None = None,
    exemplo: bool = False,
) -> ResultadoRegistro:
    if not escopo:
        raise ValueError("escopo é obrigatório")
    momento = para_iso(agora)
    ex = int(exemplo)
    resultado = ResultadoRegistro()

    unicas: dict[str, Deteccao] = {}
    for deteccao in deteccoes:
        unicas.setdefault(deteccao.chave, deteccao)

    abertos = {
        linha["chave"]: linha
        for linha in conn.execute(
            "SELECT id, chave, problema_id, ocorrido_em FROM incidente "
            "WHERE escopo = ? AND exemplo = ? AND resolvido_em IS NULL",
            (escopo, ex),
        )
    }
    afetados: set[int] = set()

    for chave, deteccao in unicas.items():
        prazo = normalizar_prazo(deteccao.prazo_regulatorio)
        aberto = abertos.get(chave)
        if aberto is not None:
            conn.execute(
                "UPDATE incidente SET ultima_deteccao_em = ?, ultima_coleta_id = coalesce(?, ultima_coleta_id), "
                "titulo = ?, descricao = ?, evidencia_tipo = coalesce(?, evidencia_tipo), "
                "evidencia_id = coalesce(?, evidencia_id), prazo_regulatorio = ?, referencia = ?, item = ? "
                "WHERE id = ?",
                (momento, coleta_id, deteccao.nome_do_incidente, deteccao.descricao, deteccao.evidencia_tipo,
                 deteccao.evidencia_id, prazo, deteccao.referencia, deteccao.item, aberto["id"]),
            )
            if aberto["problema_id"] is not None:
                _atualizar_problema_da_chave(conn, aberto["problema_id"], deteccao, momento)
                afetados.add(aberto["problema_id"])
            resultado.mantidos += 1
            continue

        ocorrido = normalizar_momento(deteccao.ocorrido_em) or momento
        problema_id, triado_por, regra_id = None, None, None
        if deteccao.triar:
            regra = regra_que_casa(conn, deteccao.origem, ex, deteccao.nome_do_incidente, deteccao.rota)
            if regra is not None:
                problema_id, triado_por, regra_id = destino_final(conn, regra["problema_id"]), "regra", regra["id"]
                resultado.triados_por_regra += 1
            else:
                resultado.a_triar += 1
        else:
            problema_id, triado_por = _problema_da_chave(conn, deteccao, ocorrido, momento, ex, resultado), "coleta"
        conn.execute(
            "INSERT INTO incidente (chave, escopo, origem, rota, tipo, titulo, descricao, familia_api, marca, "
            "evidencia_tipo, evidencia_id, referencia, item, problema_id, triado_por, regra_triagem_id, triado_em, "
            "ocorrido_em, prazo_regulatorio, detectado_em, ultima_deteccao_em, coleta_id, ultima_coleta_id, exemplo, "
            "criado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (chave, escopo, deteccao.origem, deteccao.rota, deteccao.tipo, deteccao.nome_do_incidente,
             deteccao.descricao, deteccao.familia_api, deteccao.marca, deteccao.evidencia_tipo, deteccao.evidencia_id,
             deteccao.referencia, deteccao.item, problema_id, triado_por, regra_id,
             momento if problema_id is not None else None, ocorrido, prazo, momento, momento, coleta_id, coleta_id,
             ex, momento),
        )
        resultado.novos += 1
        if problema_id is not None:
            if receber_incidente(conn, problema_id, ocorrido, momento):
                resultado.problemas_reabertos += 1
            afetados.add(problema_id)

    for chave, aberto in abertos.items():
        if chave in unicas:
            continue
        conn.execute("UPDATE incidente SET resolvido_em = ?, resolvido_por = 'coleta' WHERE id = ?",
                     (momento, aberto["id"]))
        resultado.resolvidos += 1
        if aberto["problema_id"] is not None:
            afetados.add(aberto["problema_id"])

    for problema_id in afetados:
        if recalcular_problema(conn, problema_id, momento) == "resolvido":
            resultado.problemas_resolvidos += 1
    return resultado


def _problema_da_chave(conn: sqlite3.Connection, deteccao: Deteccao, ocorrido: str, momento: str, ex: int,
                       resultado: ResultadoRegistro) -> int:
    """O problema automático da chave, seguindo um juntar. Nasce com o nome, o item e a idade do incidente."""
    linha = conn.execute("SELECT id FROM problema WHERE chave = ? AND exemplo = ?", (deteccao.chave, ex)).fetchone()
    if linha is not None:
        destino = destino_final(conn, linha["id"])
        if destino == linha["id"]:
            _atualizar_problema_da_chave(conn, destino, deteccao, momento)
        return destino
    cursor = conn.execute(
        "INSERT INTO problema (chave, origem, rota, tipo, titulo, descricao, item, familia_api, marca, status, "
        "aberto_em, criado_por, exemplo, criado_em, atualizado_em) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'aberto', ?, 'coleta', ?, ?, ?)",
        (deteccao.chave, deteccao.origem, deteccao.rota, deteccao.tipo, deteccao.titulo or deteccao.nome_do_incidente,
         deteccao.descricao, deteccao.item, deteccao.familia_api, deteccao.marca, ocorrido, ex, momento, momento),
    )
    resultado.problemas_criados += 1
    return cursor.lastrowid


def _atualizar_problema_da_chave(conn: sqlite3.Connection, problema_id: int, deteccao: Deteccao, momento: str) -> None:
    """O problema automático segue a coleta no nome (#34), no item e na última descrição, salvo o que uma pessoa
    decidiu. O problema da triagem ou o destino de um juntar (outra chave) não muda."""
    conn.execute(
        "UPDATE problema SET "
        "titulo = CASE WHEN titulo_manual = 0 AND ? <> '' THEN ? ELSE titulo END, "
        "item = CASE WHEN item_manual = 0 THEN ? ELSE item END, "
        "descricao = ?, familia_api = coalesce(?, familia_api), marca = coalesce(?, marca), atualizado_em = ? "
        "WHERE id = ? AND chave = ?",
        (deteccao.titulo, deteccao.titulo, deteccao.item, deteccao.descricao, deteccao.familia_api, deteccao.marca,
         momento, problema_id, deteccao.chave),
    )


def destino_final(conn: sqlite3.Connection, problema_id: int) -> int:
    """O problema que de fato recebe: segue a cadeia de `agrupado_em` (o juntar já achata, isto é defesa)."""
    vistos = {problema_id}
    while True:
        linha = conn.execute("SELECT agrupado_em FROM problema WHERE id = ?", (problema_id,)).fetchone()
        if linha is None or linha["agrupado_em"] is None or linha["agrupado_em"] in vistos:
            return problema_id
        problema_id = linha["agrupado_em"]
        vistos.add(problema_id)


def receber_incidente(conn: sqlite3.Connection, problema_id: int, ocorrido: str, momento: str) -> bool:
    """O problema recebe um incidente aberto. Reabre se estava resolvido ou fechado; devolve se reabriu."""
    linha = conn.execute("SELECT status, aberto_em FROM problema WHERE id = ?", (problema_id,)).fetchone()
    if linha["status"] == "aberto":
        if ocorrido < linha["aberto_em"]:
            conn.execute("UPDATE problema SET aberto_em = ? WHERE id = ?", (ocorrido, problema_id))
        return False
    conn.execute(
        "UPDATE problema SET status = 'aberto', aberto_em = ?, resolvido_em = NULL, reincidencias = reincidencias + 1, "
        "atualizado_em = ? WHERE id = ?",
        (ocorrido, momento, problema_id),
    )
    registrar_evento(conn, "problema", problema_id, "reaberto", momento, {"antes": linha["status"]})
    return True


def recalcular_problema(conn: sqlite3.Connection, problema_id: int, momento: str) -> str:
    """Prazo e situação do problema pelos incidentes abertos. Devolve o status depois."""
    linha = conn.execute(
        "SELECT p.status, p.prazo_regulatorio, "
        "(SELECT count(*) FROM incidente i WHERE i.problema_id = p.id AND i.resolvido_em IS NULL) AS abertos, "
        "(SELECT min(i.prazo_regulatorio) FROM incidente i WHERE i.problema_id = p.id AND i.resolvido_em IS NULL) "
        "AS prazo FROM problema p WHERE p.id = ?",
        (problema_id,),
    ).fetchone()
    if linha["abertos"] and linha["prazo"] != linha["prazo_regulatorio"]:
        conn.execute("UPDATE problema SET prazo_regulatorio = ? WHERE id = ?", (linha["prazo"], problema_id))
    if linha["abertos"] == 0 and linha["status"] == "aberto":
        conn.execute("UPDATE problema SET status = 'resolvido', resolvido_em = ?, atualizado_em = ? WHERE id = ?",
                     (momento, momento, problema_id))
        registrar_evento(conn, "problema", problema_id, "resolvido", momento)
        return "resolvido"
    return linha["status"]


def regra_que_casa(conn: sqlite3.Connection, origem: str, exemplo: int, titulo: str, rota: str) -> sqlite3.Row | None:
    """A primeira regra de triagem ativa da origem (na ordem de criação) que casa com o título e a rota."""
    for regra in conn.execute(
        "SELECT * FROM regra_triagem WHERE origem = ? AND exemplo = ? AND ativa = 1 ORDER BY id", (origem, exemplo)
    ):
        if casa_regra(regra["texto"], regra["categoria"], titulo, rota):
            return regra
    return None


def casa_regra(texto: str, categoria: str | None, titulo: str, rota: str) -> bool:
    """O título contém o texto e, com categoria, a rota é a categoria ou fica dentro dela; sem diferença de caixa."""
    if texto.strip().casefold() not in (titulo or "").casefold():
        return False
    if not categoria or not categoria.strip():
        return True
    alvo, rota = _normalizar_categoria(categoria), _normalizar_categoria(rota or "")
    return rota == alvo or rota.startswith(alvo + " / ")


def _normalizar_categoria(texto: str) -> str:
    return " / ".join(" ".join(parte.split()).casefold() for parte in texto.split("/") if parte.strip())


def registrar_evento(conn: sqlite3.Connection, alvo_tipo: str, alvo_id: int, tipo: str, momento: str,
                     dados: dict | None = None) -> None:
    conn.execute(
        "INSERT INTO evento (alvo_tipo, alvo_id, tipo, em, dados) VALUES (?, ?, ?, ?, ?)",
        (alvo_tipo, alvo_id, tipo, momento, json.dumps(dados, ensure_ascii=False) if dados else None),
    )


def normalizar_prazo(valor: str | None) -> str | None:
    """Prazo em ISO UTC. Só a data vence às 23:59:59 de Brasília. Valor inválido vira None, com aviso."""
    return _normalizar(valor, time(23, 59, 59), "Prazo regulatório")


def normalizar_momento(valor: str | None) -> str | None:
    """Ocorrência em ISO UTC. Só a data (ou só o mês, aaaa-mm) vale à 0h de Brasília. Inválido vira None."""
    if valor is not None and len(str(valor).strip()) == 7:
        valor = f"{str(valor).strip()}-01"
    return _normalizar(valor, time(0, 0), "Ocorrência")


def _normalizar(valor: str | None, hora: time, nome: str) -> str | None:
    if valor is None or not str(valor).strip():
        return None
    texto = str(valor).strip()
    try:
        if len(texto) == 10:
            momento = datetime.combine(date.fromisoformat(texto), hora, FUSO_PRAZO)
        else:
            momento = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        log.warning("%s inválido ignorado: %r", nome, valor)
        return None
    return para_iso(momento)


def contar_abertos(conn: sqlite3.Connection, origem: str, exemplo: bool) -> tuple[int, int]:
    """Problemas abertos e incidentes a triar de uma origem."""
    ex = int(exemplo)
    (problemas,) = conn.execute(
        "SELECT count(*) FROM problema WHERE origem = ? AND exemplo = ? AND status = 'aberto' AND agrupado_em IS NULL",
        (origem, ex)).fetchone()
    (a_triar,) = conn.execute(
        "SELECT count(*) FROM incidente WHERE origem = ? AND exemplo = ? AND resolvido_em IS NULL "
        "AND problema_id IS NULL", (origem, ex)).fetchone()
    return int(problemas), int(a_triar)
