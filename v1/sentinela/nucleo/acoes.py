"""Ações manuais (#32): a pessoa tria incidentes, cuida dos problemas e aceita ou abre riscos.

- Toda ação grava uma linha em `acao_manual` com usuário, motivo, data e o que mudou, e reavalia os riscos.
- O motivo é obrigatório no que muda a situação (juntar, fechar, destravar e as ações de risco). Em triar, tirar do
  problema, renomear e definir item ele é opcional: o nome e o item já dizem o porquê.
- A decisão da pessoa vale mais que a automação: o incidente triado à mão não é movido pela regra, e a coleta não
  troca o nome nem o item dados à mão (`titulo_manual`, `item_manual`). `destravar` devolve os dois à coleta.
- O problema fechado à mão reabre quando chega incidente novo.
- Triar e juntar só valem dentro da mesma fonte e do mesmo `exemplo`.
- Como o resto do núcleo, nada aqui faz commit.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta

from sentinela.banco import de_iso, para_iso
from sentinela.nucleo.motor import (
    FUSO_PRAZO,
    casa_regra,
    normalizar_prazo,
    recalcular_problema,
    receber_incidente,
)
from sentinela.nucleo.riscos import FORA_DO_MANUAL, TITULO_MANUAL, abrir_ou_atualizar, avaliar_riscos, ligar_manual

MAX_USUARIO = 80
MAX_MOTIVO = 2000
TITULO_MINIMO, TITULO_MAXIMO = 3, 200
MAX_ITEM = 40
MAX_CATEGORIA = 300
DIAS_MAXIMOS_ACEITE = 365


class ErroAcao(ValueError):
    """Ação recusada. `tipo`: 'nao_encontrado', 'conflito' (o estado não permite) ou 'invalido'."""

    def __init__(self, mensagem: str, tipo: str = "conflito") -> None:
        super().__init__(mensagem)
        self.tipo = tipo


# --- triagem ------------------------------------------------------------------------

def triar(conn: sqlite3.Connection, incidente_ids: list[int], *, problema_id: int | None = None,
          novo: dict | None = None, regra: dict | None = None, usuario: str, motivo: str = "",
          agora: datetime | str | None = None) -> dict:
    """Move incidentes abertos para um problema existente ou novo e, com `regra`, cria a regra de triagem.

    Devolve `acao_id`, `problema_id`, `regra_id` e `pela_regra` (quantos a regra nova triou na fila).
    """
    usuario, motivo = _usuario(usuario), _motivo(motivo, obrigatorio=False)
    momento = para_iso(agora)
    ids = list(dict.fromkeys(int(i) for i in incidente_ids or []))
    if not ids:
        raise ErroAcao("Escolha ao menos um incidente.", "invalido")
    if (problema_id is None) == (novo is None):
        raise ErroAcao("Informe o problema de destino ou o nome do problema novo.", "invalido")
    linhas = {linha["id"]: linha for linha in conn.execute(
        f"SELECT * FROM incidente WHERE id IN ({','.join('?' * len(ids))})", ids)}
    for incidente_id in ids:
        if incidente_id not in linhas:
            raise ErroAcao(f"O incidente #{incidente_id} não existe.", "nao_encontrado")
        if linhas[incidente_id]["resolvido_em"] is not None:
            raise ErroAcao(f"O incidente #{incidente_id} já foi resolvido; só um incidente aberto é triado.")
    origens = sorted({linha["origem"] for linha in linhas.values()})
    if len(origens) > 1:
        raise ErroAcao(f"Só incidentes da mesma fonte entram no mesmo problema; vieram de {', '.join(origens)}.",
                       "invalido")
    if len({linha["exemplo"] for linha in linhas.values()}) > 1:
        raise ErroAcao("Dado de exemplo e dado real não se juntam.", "invalido")
    origem, ex = origens[0], next(iter(linhas.values()))["exemplo"]
    ocorridos = sorted(linha["ocorrido_em"] for linha in linhas.values())
    regra_valida = _regra(regra) if regra is not None else None

    if problema_id is not None:
        destino = _problema(conn, problema_id)
        if destino["origem"] != origem:
            raise ErroAcao(f"O problema #{problema_id} é de {destino['origem']} e os incidentes são de {origem}: "
                           "a triagem é sempre na mesma fonte.", "invalido")
        if destino["exemplo"] != ex:
            raise ErroAcao("Dado de exemplo e dado real não se juntam.", "invalido")
    else:
        titulo, item = _titulo(novo.get("titulo")), _item(novo.get("item"))
        problema_id = conn.execute(
            "INSERT INTO problema (chave, origem, titulo, titulo_manual, item, item_manual, status, aberto_em, "
            "criado_por, exemplo, criado_em, atualizado_em) VALUES (NULL, ?, ?, 1, ?, 1, 'aberto', ?, 'triagem', ?, ?, ?)",
            (origem, titulo, item, ocorridos[0], ex, momento, momento),
        ).lastrowid

    anteriores = {incidente_id: linhas[incidente_id]["problema_id"] for incidente_id in ids}
    conn.execute(
        f"UPDATE incidente SET problema_id = ?, triado_por = 'manual', regra_triagem_id = NULL, triado_em = ? "
        f"WHERE id IN ({','.join('?' * len(ids))})", (problema_id, momento, *ids))
    receber_incidente(conn, problema_id, ocorridos[0], momento)
    for anterior in {p for p in anteriores.values() if p is not None and p != problema_id}:
        _recalcular_saida(conn, anterior, momento)
    recalcular_problema(conn, problema_id, momento)

    regra_id, pela_regra = None, 0
    if regra_valida is not None:
        regra_id, pela_regra = _criar_regra(conn, origem, ex, problema_id, *regra_valida, usuario, momento)
    acao_id = _registrar(conn, "problema", problema_id, "triar", usuario, motivo, momento, {
        "incidentes": ids, "de": {str(i): p for i, p in anteriores.items()}, "novo": novo is not None,
        "regra_id": regra_id, "pela_regra": pela_regra})
    avaliar_riscos(conn, agora=momento)
    return {"acao_id": acao_id, "problema_id": problema_id, "regra_id": regra_id, "pela_regra": pela_regra}


def tirar_do_problema(conn: sqlite3.Connection, incidente_id: int, *, usuario: str, motivo: str = "",
                      agora: datetime | str | None = None) -> int:
    """O incidente volta para a fila a triar, marcado como decisão manual: a regra de triagem não o pega."""
    usuario, motivo = _usuario(usuario), _motivo(motivo, obrigatorio=False)
    momento = para_iso(agora)
    incidente = conn.execute("SELECT * FROM incidente WHERE id = ?", (incidente_id,)).fetchone()
    if incidente is None:
        raise ErroAcao(f"O incidente #{incidente_id} não existe.", "nao_encontrado")
    if incidente["resolvido_em"] is not None:
        raise ErroAcao(f"O incidente #{incidente_id} já foi resolvido.")
    if incidente["problema_id"] is None:
        raise ErroAcao(f"O incidente #{incidente_id} já está a triar.")
    conn.execute("UPDATE incidente SET problema_id = NULL, triado_por = 'manual', regra_triagem_id = NULL, "
                 "triado_em = ? WHERE id = ?", (momento, incidente_id))
    _recalcular_saida(conn, incidente["problema_id"], momento)
    acao_id = _registrar(conn, "problema", incidente["problema_id"], "tirar_do_problema", usuario, motivo, momento,
                         {"incidente_id": incidente_id, "titulo": incidente["titulo"]})
    avaliar_riscos(conn, agora=momento)
    return acao_id


def ligar_regra(conn: sqlite3.Connection, regra_id: int, *, usuario: str, motivo: str = "",
                agora: datetime | str | None = None) -> int:
    """Liga a regra de triagem, que roda logo na fila a triar."""
    return _mudar_regra(conn, regra_id, True, usuario, motivo, agora)


def desligar_regra(conn: sqlite3.Connection, regra_id: int, *, usuario: str, motivo: str = "",
                   agora: datetime | str | None = None) -> int:
    """Desliga a regra; o que ela já triou fica no problema."""
    return _mudar_regra(conn, regra_id, False, usuario, motivo, agora)


def _mudar_regra(conn: sqlite3.Connection, regra_id: int, ativa: bool, usuario: str, motivo: str,
                 agora: datetime | str | None) -> int:
    usuario, motivo = _usuario(usuario), _motivo(motivo, obrigatorio=False)
    momento = para_iso(agora)
    regra = conn.execute("SELECT * FROM regra_triagem WHERE id = ?", (regra_id,)).fetchone()
    if regra is None:
        raise ErroAcao(f"A regra de triagem #{regra_id} não existe.", "nao_encontrado")
    if bool(regra["ativa"]) == ativa:
        raise ErroAcao(f"A regra de triagem #{regra_id} já está {'ligada' if ativa else 'desligada'}.")
    conn.execute("UPDATE regra_triagem SET ativa = ?, atualizada_em = ? WHERE id = ?", (int(ativa), momento, regra_id))
    pela_regra = aplicar_regra(conn, regra_id, momento) if ativa else 0
    acao_id = _registrar(conn, "regra_triagem", regra_id, "ligar_regra" if ativa else "desligar_regra", usuario,
                         motivo, momento, {"pela_regra": pela_regra})
    avaliar_riscos(conn, agora=momento)
    return acao_id


def _regra(regra: dict) -> tuple[str, str | None]:
    """O texto e a categoria da regra de triagem, conferidos antes de gravar qualquer coisa."""
    texto = " ".join(str(regra.get("texto") or "").split())
    if not TITULO_MINIMO <= len(texto) <= TITULO_MAXIMO:
        raise ErroAcao(f"O texto da regra precisa ter de {TITULO_MINIMO} a {TITULO_MAXIMO} caracteres.", "invalido")
    categoria = " ".join(str(regra.get("categoria") or "").split()) or None
    if categoria and len(categoria) > MAX_CATEGORIA:
        raise ErroAcao(f"A categoria da regra pode ter até {MAX_CATEGORIA} caracteres.", "invalido")
    return texto, categoria


def _criar_regra(conn: sqlite3.Connection, origem: str, ex: int, problema_id: int, texto: str, categoria: str | None,
                 usuario: str, momento: str) -> tuple[int, int]:
    regra_id = conn.execute(
        "INSERT INTO regra_triagem (origem, texto, categoria, problema_id, usuario, criada_em, atualizada_em, exemplo) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (origem, texto, categoria, problema_id, usuario, momento, momento, ex),
    ).lastrowid
    return regra_id, aplicar_regra(conn, regra_id, momento)


def aplicar_regra(conn: sqlite3.Connection, regra_id: int, momento: str) -> int:
    """Roda a regra na fila a triar da origem (só o incidente que ninguém triou). Devolve quantos ela triou."""
    regra = conn.execute("SELECT * FROM regra_triagem WHERE id = ?", (regra_id,)).fetchone()
    destino = _destino(conn, regra["problema_id"])
    triados = [linha for linha in conn.execute(
        "SELECT id, titulo, rota, ocorrido_em FROM incidente WHERE origem = ? AND exemplo = ? AND resolvido_em IS NULL "
        "AND problema_id IS NULL AND triado_por IS NULL", (regra["origem"], regra["exemplo"]))
        if casa_regra(regra["texto"], regra["categoria"], linha["titulo"], linha["rota"])]
    for linha in triados:
        conn.execute("UPDATE incidente SET problema_id = ?, triado_por = 'regra', regra_triagem_id = ?, triado_em = ? "
                     "WHERE id = ?", (destino, regra_id, momento, linha["id"]))
        receber_incidente(conn, destino, linha["ocorrido_em"], momento)
    if triados:
        recalcular_problema(conn, destino, momento)
    return len(triados)


# --- problemas ----------------------------------------------------------------------

def juntar(conn: sqlite3.Connection, problema_id: int, destino_id: int | None, *, usuario: str, motivo: str = "",
           agora: datetime | str | None = None) -> int:
    """Junta o problema `problema_id` (a origem) no `destino_id`, da mesma fonte. Devolve o id da ação na origem.

    Os incidentes, as regras de triagem e as ligações manuais de risco da origem passam para o destino; a origem
    fica fechada, apontando para o destino, e a detecção nova da chave dela entra no destino.
    """
    usuario, motivo = _usuario(usuario), _motivo(motivo)
    momento = para_iso(agora)
    origem = _problema(conn, problema_id)
    if destino_id is None:
        raise ErroAcao("Informe o problema de destino.", "invalido")
    if destino_id == problema_id:
        raise ErroAcao("Um problema não pode ser juntado nele mesmo.", "invalido")
    destino = conn.execute("SELECT * FROM problema WHERE id = ?", (destino_id,)).fetchone()
    if destino is None:
        raise ErroAcao(f"O problema de destino #{destino_id} não existe.", "invalido")
    if destino["agrupado_em"] is not None:
        raise ErroAcao(f"O problema de destino #{destino_id} foi juntado no #{destino['agrupado_em']}; "
                       f"junte no #{destino['agrupado_em']}.", "invalido")
    if destino["exemplo"] != origem["exemplo"]:
        raise ErroAcao("Dado de exemplo e dado real não se juntam.", "invalido")
    if destino["origem"] != origem["origem"]:
        raise ErroAcao(f"Só problemas da mesma fonte se juntam: o #{problema_id} é de {origem['origem']} "
                       f"e o #{destino_id} é de {destino['origem']}.", "invalido")

    movidos = [linha[0] for linha in conn.execute(
        "SELECT id FROM incidente WHERE problema_id = ? ORDER BY id", (problema_id,))]
    (ocorrido,) = conn.execute("SELECT min(ocorrido_em) FROM incidente WHERE problema_id = ? AND resolvido_em IS NULL",
                               (problema_id,)).fetchone()
    conn.execute("UPDATE incidente SET problema_id = ? WHERE problema_id = ?", (destino_id, problema_id))
    conn.execute("UPDATE problema SET agrupado_em = ? WHERE agrupado_em = ?", (destino_id, problema_id))
    conn.execute("UPDATE regra_triagem SET problema_id = ? WHERE problema_id = ?", (destino_id, problema_id))
    conn.execute("UPDATE OR IGNORE risco_ligacao SET alvo_id = ? WHERE alvo_tipo = 'problema' AND alvo_id = ? "
                 "AND por = 'manual'", (destino_id, problema_id))
    conn.execute("DELETE FROM risco_ligacao WHERE alvo_tipo = 'problema' AND alvo_id = ?", (problema_id,))
    conn.execute(
        "UPDATE problema SET status = 'fechado', resolvido_em = coalesce(resolvido_em, ?), agrupado_em = ?, "
        "atualizado_em = ? WHERE id = ?", (momento, destino_id, momento, problema_id))
    conn.execute("UPDATE problema SET reincidencias = reincidencias + ?, atualizado_em = ? WHERE id = ?",
                 (origem["reincidencias"], momento, destino_id))
    if ocorrido is not None:
        receber_incidente(conn, destino_id, ocorrido, momento)
    recalcular_problema(conn, destino_id, momento)

    acao_id = _registrar(conn, "problema", problema_id, "juntar", usuario, motivo, momento,
                         {"papel": "origem", "destino_id": destino_id, "incidentes_movidos": movidos})
    _registrar(conn, "problema", destino_id, "juntar", usuario, motivo, momento,
               {"papel": "destino", "origem_id": problema_id, "titulo_origem": origem["titulo"],
                "incidentes_movidos": movidos})
    avaliar_riscos(conn, agora=momento)
    return acao_id


def renomear(conn: sqlite3.Connection, problema_id: int, titulo: str, *, usuario: str, motivo: str = "",
             agora: datetime | str | None = None) -> int:
    """Dá o nome da causa ao problema; a coleta não o troca mais."""
    usuario, motivo, titulo = _usuario(usuario), _motivo(motivo, obrigatorio=False), _titulo(titulo)
    momento = para_iso(agora)
    antes = _problema(conn, problema_id)
    conn.execute("UPDATE problema SET titulo = ?, titulo_manual = 1, atualizado_em = ? WHERE id = ?",
                 (titulo, momento, problema_id))
    acao_id = _registrar(conn, "problema", problema_id, "renomear", usuario, motivo, momento,
                         {"antes": antes["titulo"], "depois": titulo})
    avaliar_riscos(conn, agora=momento)
    return acao_id


def definir_item(conn: sqlite3.Connection, problema_id: int, item: str | None, *, usuario: str, motivo: str = "",
                 agora: datetime | str | None = None) -> int:
    """Liga o problema a um item do Manual de Monitoramento (None é "Fora do manual"); a coleta não o troca mais."""
    usuario, motivo, item = _usuario(usuario), _motivo(motivo, obrigatorio=False), _item(item)
    momento = para_iso(agora)
    antes = _problema(conn, problema_id)
    conn.execute("UPDATE problema SET item = ?, item_manual = 1, atualizado_em = ? WHERE id = ?",
                 (item, momento, problema_id))
    acao_id = _registrar(conn, "problema", problema_id, "definir_item", usuario, motivo, momento,
                         {"antes": antes["item"], "depois": item})
    avaliar_riscos(conn, agora=momento)
    return acao_id


def fechar(conn: sqlite3.Connection, problema_id: int, *, usuario: str, motivo: str = "",
           agora: datetime | str | None = None) -> int:
    """Fecha o problema: sai das contagens e reabre se chegar incidente novo da mesma causa."""
    usuario, motivo = _usuario(usuario), _motivo(motivo)
    momento = para_iso(agora)
    antes = _problema(conn, problema_id)
    if antes["status"] == "fechado":
        raise ErroAcao(f"O problema #{problema_id} já está fechado.")
    conn.execute("UPDATE problema SET status = 'fechado', resolvido_em = ?, atualizado_em = ? WHERE id = ?",
                 (momento, momento, problema_id))
    acao_id = _registrar(conn, "problema", problema_id, "fechar", usuario, motivo, momento,
                         {"antes": antes["status"]})
    avaliar_riscos(conn, agora=momento)
    return acao_id


def destravar(conn: sqlite3.Connection, problema_id: int, *, usuario: str, motivo: str = "",
              agora: datetime | str | None = None) -> int:
    """Devolve o nome e o item do problema à coleta. O item volta na hora; o nome, na próxima detecção."""
    usuario, motivo = _usuario(usuario), _motivo(motivo)
    momento = para_iso(agora)
    antes = _problema(conn, problema_id)
    if antes["criado_por"] == "triagem":
        raise ErroAcao(f"O problema #{problema_id} nasceu da triagem: o nome e o item são de quem triou.")
    if not antes["titulo_manual"] and not antes["item_manual"]:
        raise ErroAcao(f"O problema #{problema_id} não tem nome nem item dados à mão: a coleta já cuida dele.")
    recente = conn.execute("SELECT item FROM incidente WHERE problema_id = ? AND chave = ? "
                           "ORDER BY ultima_deteccao_em DESC, id DESC LIMIT 1", (problema_id, antes["chave"])).fetchone()
    conn.execute(
        "UPDATE problema SET titulo_manual = 0, item_manual = 0, item = CASE WHEN ? THEN ? ELSE item END, "
        "atualizado_em = ? WHERE id = ?",
        (recente is not None, recente["item"] if recente else None, momento, problema_id))
    acao_id = _registrar(conn, "problema", problema_id, "destravar", usuario, motivo, momento,
                         {"titulo_manual": bool(antes["titulo_manual"]), "item_manual": bool(antes["item_manual"])})
    avaliar_riscos(conn, agora=momento)
    return acao_id


# --- riscos ----------------------------------------------------------------------------

def abrir_risco(conn: sqlite3.Connection, problema_id: int, *, item: str | None = None, usuario: str, motivo: str = "",
                agora: datetime | str | None = None) -> int:
    """Abre (ou reabre) o risco manual do item e liga o problema. Devolve o id da ação, gravada no risco."""
    usuario, motivo = _usuario(usuario), _motivo(motivo)
    momento = para_iso(agora)
    problema = _problema(conn, problema_id)
    item = _item(item) or problema["item"] or FORA_DO_MANUAL
    risco_id = abrir_ou_atualizar(conn, item, "manual", problema["exemplo"], momento, origem=None,
                                  titulo=TITULO_MANUAL, descricao=motivo, gravidade="nc", marco=None, referencias=[])
    ligar_manual(conn, risco_id, "problema", problema_id, momento)
    acao_id = _registrar(conn, "risco", risco_id, "abrir_risco", usuario, motivo, momento,
                         {"problema_id": problema_id, "item": item})
    avaliar_riscos(conn, agora=momento)
    return acao_id


def aceitar_risco(conn: sqlite3.Connection, risco_id: int, ate: str | None, *, usuario: str, motivo: str = "",
                  agora: datetime | str | None = None) -> int:
    """Aceita o risco até uma data: ele sai dos números do topo e volta quando a data vence ou a condição piora."""
    usuario, motivo = _usuario(usuario), _motivo(motivo)
    momento = para_iso(agora)
    risco = _risco(conn, risco_id)
    if risco["status"] != "aberto":
        raise ErroAcao(f"O risco #{risco_id} está {risco['status']}; só um risco aberto é aceito.")
    try:
        data = date.fromisoformat(str(ate or "").strip())
    except ValueError:
        raise ErroAcao("Informe até quando o risco está aceito, como aaaa-mm-dd.", "invalido") from None
    hoje = de_iso(momento).astimezone(FUSO_PRAZO).date()
    if not hoje < data <= hoje + timedelta(days=DIAS_MAXIMOS_ACEITE):
        raise ErroAcao(f"O aceite vai de amanhã até {DIAS_MAXIMOS_ACEITE} dias.", "invalido")
    conn.execute("UPDATE risco SET aceito_ate = ?, aceito_por = ?, aceito_motivo = ?, aceito_em = ?, atualizado_em = ? "
                 "WHERE id = ?", (normalizar_prazo(data.isoformat()), usuario, motivo, momento, momento, risco_id))
    acao_id = _registrar(conn, "risco", risco_id, "aceitar_risco", usuario, motivo, momento,
                         {"ate": data.isoformat(), "antes": risco["aceito_ate"]})
    avaliar_riscos(conn, agora=momento)
    return acao_id


def revogar_aceite(conn: sqlite3.Connection, risco_id: int, *, usuario: str, motivo: str = "",
                   agora: datetime | str | None = None) -> int:
    usuario, motivo = _usuario(usuario), _motivo(motivo)
    momento = para_iso(agora)
    risco = _risco(conn, risco_id)
    if not risco["aceito_ate"]:
        raise ErroAcao(f"O risco #{risco_id} não está aceito.")
    conn.execute("UPDATE risco SET aceito_ate = NULL, aceito_por = NULL, aceito_motivo = NULL, aceito_em = NULL, "
                 "atualizado_em = ? WHERE id = ?", (momento, risco_id))
    acao_id = _registrar(conn, "risco", risco_id, "revogar_aceite", usuario, motivo, momento,
                         {"aceito_ate": risco["aceito_ate"], "aceito_por": risco["aceito_por"]})
    avaliar_riscos(conn, agora=momento)
    return acao_id


def fechar_risco(conn: sqlite3.Connection, risco_id: int, *, usuario: str, motivo: str = "",
                 agora: datetime | str | None = None) -> int:
    """Fecha o risco aberto à mão. Os outros se resolvem com a condição que os abriu."""
    usuario, motivo = _usuario(usuario), _motivo(motivo)
    momento = para_iso(agora)
    risco = _risco(conn, risco_id)
    if risco["condicao"] != "manual":
        raise ErroAcao("Só o risco aberto à mão pode ser fechado; aceite o risco até uma data.")
    if risco["status"] == "fechado":
        raise ErroAcao(f"O risco #{risco_id} já está fechado.")
    conn.execute("UPDATE risco SET status = 'fechado', resolvido_em = ?, aceito_ate = NULL, aceito_por = NULL, "
                 "aceito_motivo = NULL, aceito_em = NULL, atualizado_em = ? WHERE id = ?",
                 (momento, momento, risco_id))
    acao_id = _registrar(conn, "risco", risco_id, "fechar_risco", usuario, motivo, momento, {"antes": risco["status"]})
    avaliar_riscos(conn, agora=momento)
    return acao_id


# --- histórico ----------------------------------------------------------------------------

def listar_acoes(conn: sqlite3.Connection, alvo_tipo: str, alvo_id: int) -> list[dict]:
    """Ações manuais de um alvo, da mais antiga para a mais nova."""
    return [_acao(linha) for linha in conn.execute(
        "SELECT * FROM acao_manual WHERE alvo_tipo = ? AND alvo_id = ? ORDER BY criada_em, id", (alvo_tipo, alvo_id))]


def obter_acao(conn: sqlite3.Connection, acao_id: int) -> dict:
    return _acao(conn.execute("SELECT * FROM acao_manual WHERE id = ?", (acao_id,)).fetchone())


def _acao(linha: sqlite3.Row) -> dict:
    acao = dict(linha)
    acao["dados"] = json.loads(acao["dados"]) if acao["dados"] else None
    return acao


# --- apoio ------------------------------------------------------------------------------

def _usuario(usuario: str | None) -> str:
    usuario = (usuario or "").strip()
    if not usuario:
        raise ErroAcao("Informe quem está fazendo a ação.", "invalido")
    if len(usuario) > MAX_USUARIO:
        raise ErroAcao(f"O usuário pode ter até {MAX_USUARIO} caracteres.", "invalido")
    return usuario


def _motivo(motivo: str | None, *, obrigatorio: bool = True) -> str:
    motivo = (motivo or "").strip()
    if obrigatorio and not motivo:
        raise ErroAcao("O motivo é obrigatório.", "invalido")
    if len(motivo) > MAX_MOTIVO:
        raise ErroAcao(f"O motivo pode ter até {MAX_MOTIVO} caracteres.", "invalido")
    return motivo


def _titulo(titulo: str | None) -> str:
    titulo = " ".join(str(titulo or "").split())
    if not TITULO_MINIMO <= len(titulo) <= TITULO_MAXIMO:
        raise ErroAcao(f"O nome do problema precisa ter de {TITULO_MINIMO} a {TITULO_MAXIMO} caracteres.", "invalido")
    return titulo


def _item(item: str | None) -> str | None:
    item = " ".join(str(item or "").split())
    if not item or item == FORA_DO_MANUAL:
        return None
    if len(item) > MAX_ITEM:
        raise ErroAcao(f"O código do item pode ter até {MAX_ITEM} caracteres.", "invalido")
    return item


def _problema(conn: sqlite3.Connection, problema_id: int) -> sqlite3.Row:
    """O problema alvo da ação. O juntado em outro só existe como ponteiro e não aceita ações."""
    linha = conn.execute("SELECT * FROM problema WHERE id = ?", (problema_id,)).fetchone()
    if linha is None:
        raise ErroAcao(f"O problema #{problema_id} não existe.", "nao_encontrado")
    if linha["agrupado_em"] is not None:
        raise ErroAcao(f"O problema #{problema_id} foi juntado no #{linha['agrupado_em']}; "
                       f"as ações agora são no #{linha['agrupado_em']}.")
    return linha


def _destino(conn: sqlite3.Connection, problema_id: int) -> int:
    linha = conn.execute("SELECT agrupado_em FROM problema WHERE id = ?", (problema_id,)).fetchone()
    return linha["agrupado_em"] if linha and linha["agrupado_em"] is not None else problema_id


def _risco(conn: sqlite3.Connection, risco_id: int) -> sqlite3.Row:
    linha = conn.execute("SELECT * FROM risco WHERE id = ?", (risco_id,)).fetchone()
    if linha is None:
        raise ErroAcao(f"O risco #{risco_id} não existe.", "nao_encontrado")
    return linha


def _recalcular_saida(conn: sqlite3.Connection, problema_id: int, momento: str) -> None:
    """Depois que incidentes saem: a idade vale o mais antigo que ficou aberto, e sem nenhum o problema se resolve."""
    (ocorrido,) = conn.execute("SELECT min(ocorrido_em) FROM incidente WHERE problema_id = ? AND resolvido_em IS NULL",
                               (problema_id,)).fetchone()
    if ocorrido is not None:
        conn.execute("UPDATE problema SET aberto_em = ? WHERE id = ? AND status = 'aberto'", (ocorrido, problema_id))
    recalcular_problema(conn, problema_id, momento)


def _registrar(conn: sqlite3.Connection, alvo_tipo: str, alvo_id: int, acao: str, usuario: str, motivo: str,
               momento: str, dados: dict | None = None) -> int:
    return conn.execute(
        "INSERT INTO acao_manual (alvo_tipo, alvo_id, acao, usuario, motivo, dados, criada_em) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (alvo_tipo, alvo_id, acao, usuario, motivo, json.dumps(dados, ensure_ascii=False) if dados else None, momento),
    ).lastrowid
