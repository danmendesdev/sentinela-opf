"""Rotas de API das telas de riscos, problemas, incidentes e triagem e das ações manuais (#32).

- Toda ação exige `usuario` no corpo, em JSON; o `motivo` é obrigatório onde o núcleo pede. Os erros saem em
  português: 404 inexistente, 409 estado que não permite a ação, 422 dado inválido.
- `origens_exemplo` diz as fontes sem coleta real, das quais a tela mostra o dado de exemplo. `itens_manual` dá os
  itens do Manual de Monitoramento (código e nome, na ordem do manual): o núcleo não importa o domínio do manual.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Collection

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from sentinela.nucleo import acoes
from sentinela.nucleo.acoes import ErroAcao
from sentinela.nucleo.consultas import (
    LIMITE_PADRAO,
    STATUS,
    STATUS_PADRAO,
    ErroFiltro,
    FiltrosIncidentes,
    FiltrosProblemas,
    FiltrosRiscos,
    detalhar_problema,
    detalhar_risco,
    listar_incidentes,
    listar_problemas,
    listar_regras_triagem,
    listar_riscos,
    previa_regra,
)
from sentinela.nucleo.riscos import FORA_DO_MANUAL

STATUS_DO_ERRO = {"nao_encontrado": 404, "conflito": 409, "invalido": 422}


class _Corpo(BaseModel):
    # Campos de texto com padrão vazio: a falta deles cai na mensagem em português do núcleo.
    model_config = ConfigDict(extra="forbid")


class CorpoAcao(_Corpo):
    usuario: str = ""
    motivo: str = ""


class CorpoJuntar(CorpoAcao):
    destino_id: int | None = None


class CorpoRenomear(CorpoAcao):
    titulo: str = ""


class CorpoItem(CorpoAcao):
    item: str | None = None


class CorpoAceitar(CorpoAcao):
    ate: str = ""


class NovoProblema(_Corpo):
    titulo: str = ""
    item: str | None = None


class RegraNova(_Corpo):
    texto: str = ""
    categoria: str | None = None


class CorpoTriar(CorpoAcao):
    incidentes: list[int] = []
    problema_id: int | None = None
    novo: NovoProblema | None = None
    regra: RegraNova | None = None


class CorpoPrevia(_Corpo):
    origem: str = ""
    texto: str = ""
    categoria: str | None = None


def _valores(texto: str | None, padrao: tuple[str, ...], todos: tuple[str, ...]) -> tuple[str, ...]:
    """Lista separada por vírgula; vazio é o padrão e "todos" é a lista inteira."""
    if texto is None or not texto.strip():
        return padrao
    if texto.strip() == "todos":
        return todos
    return tuple(v.strip() for v in texto.split(",") if v.strip())


def _inteiro(texto: str | None, nome: str, padrao: int | None) -> int | None:
    if texto is None or not texto.strip():
        return padrao
    if not texto.strip().lstrip("#").isdigit():
        raise ErroFiltro(f"O {nome} precisa ser um número inteiro, veio {texto!r}.")
    return int(texto.strip().lstrip("#"))


def criar_router(
    abrir_conexao: Callable[[], sqlite3.Connection],
    origens_exemplo: Callable[[sqlite3.Connection], Collection[str]] = lambda conn: (),
    itens_manual: Callable[[sqlite3.Connection], list[dict]] = lambda conn: [],
    completar_problema: Callable[[sqlite3.Connection, dict], None] = lambda conn, detalhe: None,
) -> APIRouter:
    """`completar_problema` junta ao detalhe do problema o que vem de outro domínio (o histórico dos chamados, #30).
    O app injeta, para o núcleo não importar os domínios."""
    router = APIRouter(prefix="/api")

    def ler(consulta: Callable[[sqlite3.Connection], dict | list | None], nao_achou: str | None = None):
        conn = abrir_conexao()
        try:
            resposta = consulta(conn)
        except ErroFiltro as erro:
            raise HTTPException(status_code=422, detail=str(erro)) from None
        finally:
            conn.close()
        if resposta is None and nao_achou:
            raise HTTPException(status_code=404, detail=nao_achou)
        return resposta

    def executar(acao: Callable[[sqlite3.Connection], int | dict],
                 resposta: Callable[[sqlite3.Connection, dict], dict]) -> dict:
        conn = abrir_conexao()
        try:
            conn.execute("BEGIN IMMEDIATE")  # a trava de escrita vem antes de ler o estado
            try:
                retorno = acao(conn)
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
            retorno = retorno if isinstance(retorno, dict) else {"acao_id": retorno}
            return {"acao": acoes.obter_acao(conn, retorno["acao_id"]), **resposta(conn, retorno)}
        except ErroAcao as erro:
            raise HTTPException(status_code=STATUS_DO_ERRO[erro.tipo], detail=str(erro)) from None
        finally:
            conn.close()

    def conferir_item(conn: sqlite3.Connection, item: str | None) -> str | None:
        """O código do item tem de existir no manual, quando os itens foram lidos. Vazio é "Fora do manual"."""
        item = " ".join((item or "").split()) or None
        if item is None or item == FORA_DO_MANUAL:
            return None
        codigos = [i["codigo"] for i in itens_manual(conn)]
        if codigos and item not in codigos:
            raise ErroAcao(f"O item {item!r} não está no Manual de Monitoramento.", "invalido")
        return item

    # --- problemas ---------------------------------------------------------------------

    @router.get("/problemas")
    def lista_problemas(status: str | None = None, origem: str | None = None, item: str | None = None,
                        familia: str | None = None, marca: str | None = None, texto: str | None = None,
                        ordem: str | None = None, limite: str | None = None) -> dict:
        def consulta(conn: sqlite3.Connection) -> dict:
            filtros = FiltrosProblemas(
                status=_valores(status, STATUS_PADRAO, STATUS), origem=origem or None, item=item or None,
                familia=familia or None, marca=marca or None, texto=texto or None, ordem=ordem or "prazo",
                limite=_inteiro(limite, "limite", LIMITE_PADRAO))
            return listar_problemas(conn, filtros, origens_exemplo=origens_exemplo(conn), itens=itens_manual(conn))
        return ler(consulta)

    @router.get("/problemas/{problema_id}")
    def detalhe_problema(problema_id: int) -> dict:
        def consulta(conn: sqlite3.Connection) -> dict | None:
            detalhe = detalhar_problema(conn, problema_id, itens=itens_manual(conn))
            if detalhe is not None:
                completar_problema(conn, detalhe)
            return detalhe
        return ler(consulta, f"O problema #{problema_id} não existe.")

    def acao_problema(problema_id: int, funcao: Callable[[sqlite3.Connection], int]) -> dict:
        return executar(funcao, lambda conn, _: {"problema": _resumo_problema(conn, problema_id)})

    @router.post("/problemas/{problema_id}/juntar")
    def juntar(problema_id: int, corpo: CorpoJuntar) -> dict:
        return executar(
            lambda conn: acoes.juntar(conn, problema_id, corpo.destino_id, usuario=corpo.usuario, motivo=corpo.motivo),
            lambda conn, _: {"problema": _resumo_problema(conn, problema_id),
                             "destino": _resumo_problema(conn, corpo.destino_id)})

    @router.post("/problemas/{problema_id}/renomear")
    def renomear(problema_id: int, corpo: CorpoRenomear) -> dict:
        return acao_problema(problema_id, lambda conn: acoes.renomear(
            conn, problema_id, corpo.titulo, usuario=corpo.usuario, motivo=corpo.motivo))

    @router.post("/problemas/{problema_id}/definir-item")
    def definir_item(problema_id: int, corpo: CorpoItem) -> dict:
        return acao_problema(problema_id, lambda conn: acoes.definir_item(
            conn, problema_id, conferir_item(conn, corpo.item), usuario=corpo.usuario, motivo=corpo.motivo))

    @router.post("/problemas/{problema_id}/fechar")
    def fechar(problema_id: int, corpo: CorpoAcao) -> dict:
        return acao_problema(problema_id, lambda conn: acoes.fechar(
            conn, problema_id, usuario=corpo.usuario, motivo=corpo.motivo))

    @router.post("/problemas/{problema_id}/destravar")
    def destravar(problema_id: int, corpo: CorpoAcao) -> dict:
        return acao_problema(problema_id, lambda conn: acoes.destravar(
            conn, problema_id, usuario=corpo.usuario, motivo=corpo.motivo))

    @router.post("/problemas/{problema_id}/abrir-risco")
    def abrir_risco(problema_id: int, corpo: CorpoItem) -> dict:
        return executar(
            lambda conn: acoes.abrir_risco(conn, problema_id, item=conferir_item(conn, corpo.item),
                                           usuario=corpo.usuario, motivo=corpo.motivo),
            lambda conn, retorno: {"problema": _resumo_problema(conn, problema_id),
                                   "risco": _risco_da_acao(conn, retorno["acao_id"])})

    # --- incidentes --------------------------------------------------------------------

    @router.get("/incidentes")
    def lista_incidentes(situacao: str | None = None, status: str | None = None, origem: str | None = None,
                         prazo: str | None = None, texto: str | None = None, problema: str | None = None,
                         limite: str | None = None) -> dict:
        def consulta(conn: sqlite3.Connection) -> dict:
            filtros = FiltrosIncidentes(
                situacao=situacao or "todos", status=status or "aberto", origem=origem or None, prazo=prazo or None,
                texto=texto or None, problema=_inteiro(problema, "problema", None),
                limite=_inteiro(limite, "limite", LIMITE_PADRAO))
            return listar_incidentes(conn, filtros, origens_exemplo=origens_exemplo(conn))
        return ler(consulta)

    @router.post("/incidentes/triar")
    def triar(corpo: CorpoTriar) -> dict:
        def acao(conn: sqlite3.Connection) -> dict:
            novo = None
            if corpo.novo is not None:
                novo = {"titulo": corpo.novo.titulo, "item": conferir_item(conn, corpo.novo.item)}
            regra = corpo.regra.model_dump() if corpo.regra is not None else None
            return acoes.triar(conn, corpo.incidentes, problema_id=corpo.problema_id, novo=novo, regra=regra,
                               usuario=corpo.usuario, motivo=corpo.motivo)
        return executar(acao, lambda conn, retorno: {
            "problema": _resumo_problema(conn, retorno["problema_id"]), "regra_id": retorno["regra_id"],
            "pela_regra": retorno["pela_regra"]})

    @router.post("/incidentes/{incidente_id}/tirar-do-problema")
    def tirar_do_problema(incidente_id: int, corpo: CorpoAcao) -> dict:
        return executar(
            lambda conn: acoes.tirar_do_problema(conn, incidente_id, usuario=corpo.usuario, motivo=corpo.motivo),
            lambda conn, retorno: {"problema": _resumo_problema(
                conn, acoes.obter_acao(conn, retorno["acao_id"])["alvo_id"])})

    # --- riscos ------------------------------------------------------------------------

    @router.get("/riscos")
    def lista_riscos(status: str | None = None, item: str | None = None, condicao: str | None = None) -> dict:
        def consulta(conn: sqlite3.Connection) -> dict:
            filtros = FiltrosRiscos(status=_valores(status, STATUS_PADRAO, STATUS), item=item or None,
                                    condicao=condicao or None)
            return listar_riscos(conn, filtros, origens_exemplo=origens_exemplo(conn), itens=itens_manual(conn))
        return ler(consulta)

    @router.get("/riscos/{risco_id}")
    def detalhe_risco(risco_id: int) -> dict:
        return ler(lambda conn: detalhar_risco(conn, risco_id, itens=itens_manual(conn)),
                   f"O risco #{risco_id} não existe.")

    def acao_risco(risco_id: int, funcao: Callable[[sqlite3.Connection], int]) -> dict:
        return executar(funcao, lambda conn, _: {"risco": _resumo_risco(conn, risco_id)})

    @router.post("/riscos/{risco_id}/aceitar")
    def aceitar(risco_id: int, corpo: CorpoAceitar) -> dict:
        return acao_risco(risco_id, lambda conn: acoes.aceitar_risco(
            conn, risco_id, corpo.ate, usuario=corpo.usuario, motivo=corpo.motivo))

    @router.post("/riscos/{risco_id}/revogar-aceite")
    def revogar_aceite(risco_id: int, corpo: CorpoAcao) -> dict:
        return acao_risco(risco_id, lambda conn: acoes.revogar_aceite(
            conn, risco_id, usuario=corpo.usuario, motivo=corpo.motivo))

    @router.post("/riscos/{risco_id}/fechar")
    def fechar_risco(risco_id: int, corpo: CorpoAcao) -> dict:
        return acao_risco(risco_id, lambda conn: acoes.fechar_risco(
            conn, risco_id, usuario=corpo.usuario, motivo=corpo.motivo))

    # --- triagem -----------------------------------------------------------------------

    @router.get("/triagem/regras")
    def regras() -> dict:
        return ler(lambda conn: {"regras": listar_regras_triagem(conn, origens_exemplo=origens_exemplo(conn))})

    @router.post("/triagem/regras/previa")
    def previa(corpo: CorpoPrevia) -> dict:
        def consulta(conn: sqlite3.Connection) -> dict:
            if not corpo.origem.strip():
                raise ErroFiltro("Informe a fonte da regra.")
            exemplo = corpo.origem in set(origens_exemplo(conn))
            return previa_regra(conn, corpo.origem, corpo.texto, corpo.categoria, exemplo=exemplo)
        return ler(consulta)

    def mudar_regra(regra_id: int, corpo: CorpoAcao, funcao: Callable) -> dict:
        return executar(lambda conn: funcao(conn, regra_id, usuario=corpo.usuario, motivo=corpo.motivo),
                        lambda conn, _: {"regra": _resumo_regra(conn, regra_id)})

    @router.post("/triagem/regras/{regra_id}/ligar")
    def ligar_regra(regra_id: int, corpo: CorpoAcao) -> dict:
        return mudar_regra(regra_id, corpo, acoes.ligar_regra)

    @router.post("/triagem/regras/{regra_id}/desligar")
    def desligar_regra(regra_id: int, corpo: CorpoAcao) -> dict:
        return mudar_regra(regra_id, corpo, acoes.desligar_regra)

    return router


def _resumo_problema(conn: sqlite3.Connection, problema_id: int | None) -> dict | None:
    if problema_id is None:
        return None
    linha = conn.execute(
        "SELECT p.*, (SELECT count(*) FROM incidente i WHERE i.problema_id = p.id) AS total_incidentes, "
        "(SELECT count(*) FROM incidente i WHERE i.problema_id = p.id AND i.resolvido_em IS NULL) AS incidentes_abertos "
        "FROM problema p WHERE p.id = ?", (problema_id,)).fetchone()
    return dict(linha) if linha else None


def _resumo_risco(conn: sqlite3.Connection, risco_id: int) -> dict | None:
    linha = conn.execute("SELECT * FROM risco WHERE id = ?", (risco_id,)).fetchone()
    return dict(linha) if linha else None


def _risco_da_acao(conn: sqlite3.Connection, acao_id: int) -> dict | None:
    return _resumo_risco(conn, acoes.obter_acao(conn, acao_id)["alvo_id"])


def _resumo_regra(conn: sqlite3.Connection, regra_id: int) -> dict | None:
    linha = conn.execute("SELECT r.*, (SELECT count(*) FROM incidente i WHERE i.regra_triagem_id = r.id) AS pegos "
                         "FROM regra_triagem r WHERE r.id = ?", (regra_id,)).fetchone()
    return dict(linha) if linha else None
