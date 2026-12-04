"""Rotas de API da tela executiva (resumo por fonte e sincronização) e da tela Coletas."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Collection, Mapping
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from sentinela.coleta_metricas.orquestrador import (
    ErroItemColeta,
    FonteNaoForcavel,
    FonteSemColetor,
    GerenciadorSync,
    SincronizacaoEmAndamento,
    forcavel_por_item,
)
from sentinela.coleta_metricas.resumo import montar_resumo
from sentinela.coleta_metricas.secoes import historico_da_fonte
from sentinela.nucleo.acoes import MAX_MOTIVO, MAX_USUARIO

STATUS_DO_ERRO = {"nao_encontrado": 404, "conflito": 409, "invalido": 422}


class CorpoIngestao(BaseModel):
    # Só JSON, como nas ações dos problemas: barra formulário e text/plain de outro site.
    model_config = ConfigDict(extra="forbid")
    ativa: bool
    usuario: str = ""
    motivo: str = ""


class CorpoForcarItem(BaseModel):
    # Sem campos, mas só JSON (`{}`): barra o formulário de outro site, como a ingestão.
    model_config = ConfigDict(extra="forbid")


MENSAGEM_SYNC_EXTERNA = "Já há uma sincronização em andamento, iniciada fora da tela: espere terminar."


def _mensagem_sem_item(fonte_id: str) -> str:
    return f"A fonte '{fonte_id}' não permite forçar a coleta de um item só."


def _validar_textos(usuario: str, motivo: str) -> tuple[str, str]:
    usuario, motivo = usuario.strip(), motivo.strip()
    if not usuario:
        raise ErroItemColeta("Informe quem está fazendo a ação.", "invalido")
    if len(usuario) > MAX_USUARIO:
        raise ErroItemColeta(f"O usuário pode ter até {MAX_USUARIO} caracteres.", "invalido")
    if not motivo:
        raise ErroItemColeta("O motivo é obrigatório.", "invalido")
    if len(motivo) > MAX_MOTIVO:
        raise ErroItemColeta(f"O motivo pode ter até {MAX_MOTIVO} caracteres.", "invalido")
    return usuario, motivo


def criar_router(
    abrir_conexao: Callable[[], sqlite3.Connection],
    gerenciador: GerenciadorSync,
    sincronizaveis: Collection[str] = (),
    forcaveis: Collection[str] = (),
    operacionais: Mapping[str, Any] | None = None,
) -> APIRouter:
    """`sincronizaveis`: fontes com coletor real, que ganham o botão de sincronizar no card; `forcaveis`: as que
    também ganham o de forçar a coleta; `operacionais`: o coletor de cada fonte com a visão operacional. Toda fonte
    sincronizável ou com a visão operacional tem a seção na tela Coletas (#25); sem a visão, a seção mostra só o
    histórico das sincronizações."""
    router = APIRouter(prefix="/api")
    operacionais = dict(operacionais or {})
    secoes = set(sincronizaveis) | set(operacionais)

    @router.get("/resumo")
    def resumo() -> dict:
        conn = abrir_conexao()
        try:
            return montar_resumo(conn, sincronizaveis, forcaveis, secoes)
        finally:
            conn.close()

    def _coletor_operacional(fonte_id: str):
        coletor = operacionais.get(fonte_id)
        if coletor is None:
            raise HTTPException(status_code=404, detail=f"A fonte '{fonte_id}' não tem a visão operacional.")
        return coletor

    def _exigir_secao(fonte_id: str) -> None:
        if fonte_id not in secoes:
            raise HTTPException(status_code=404, detail=f"A fonte '{fonte_id}' não tem a visão operacional.")

    def _fonte(conn: sqlite3.Connection, fonte_id: str) -> dict:
        linha = conn.execute("SELECT nome FROM fonte WHERE id = ?", (fonte_id,)).fetchone()
        return {"id": fonte_id, "nome": linha["nome"] if linha else fonte_id}

    @router.get("/coletas")
    def coletas() -> dict:
        conn = abrir_conexao()
        try:
            ordem = {linha["id"]: i for i, linha in enumerate(conn.execute("SELECT id FROM fonte ORDER BY ordem, id"))}
            return {"fontes": [_fonte(conn, f) for f in sorted(secoes, key=lambda f: (ordem.get(f, len(ordem)), f))]}
        finally:
            conn.close()

    @router.get("/coletas/{fonte_id}")
    def visao_operacional(fonte_id: str) -> dict:
        """A seção da fonte: os itens (None na fonte sem a visão operacional) e as últimas sincronizações."""
        _exigir_secao(fonte_id)
        coletor = operacionais.get(fonte_id)
        conn = abrir_conexao()
        try:
            agora = datetime.now(UTC)
            visao = coletor.visao_operacional(conn, agora) if coletor is not None else {"itens": None}
            return {"fonte": _fonte(conn, fonte_id), **visao, "historico": historico_da_fonte(conn, fonte_id, agora)}
        finally:
            conn.close()

    @router.get("/coletas/{fonte_id}/{item_id}")
    def item_operacional(fonte_id: str, item_id: str) -> dict:
        coletor = _coletor_operacional(fonte_id)
        conn = abrir_conexao()
        try:
            item = coletor.item_operacional(conn, item_id, datetime.now(UTC))
            if item is None:
                raise HTTPException(status_code=404, detail=f"O item '{item_id}' não existe na coleta desta fonte.")
            return {"fonte": _fonte(conn, fonte_id), **item}
        finally:
            conn.close()

    @router.post("/coletas/{fonte_id}/{item_id}/ingestao")
    def alterar_ingestao(fonte_id: str, item_id: str, corpo: CorpoIngestao) -> dict:
        coletor = _coletor_operacional(fonte_id)
        if not callable(getattr(coletor, "alterar_ingestao", None)):
            raise HTTPException(status_code=404, detail=f"A fonte '{fonte_id}' não permite ligar ou desligar um item.")
        conn = abrir_conexao()
        try:
            usuario, motivo = _validar_textos(corpo.usuario, corpo.motivo)
            conn.execute("BEGIN IMMEDIATE")   # a trava de escrita vem antes de ler o estado do item
            try:
                item = coletor.alterar_ingestao(conn, item_id, corpo.ativa, usuario, motivo, datetime.now(UTC))
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
            return {"fonte": _fonte(conn, fonte_id), **item}
        except ErroItemColeta as erro:
            raise HTTPException(status_code=STATUS_DO_ERRO[erro.tipo], detail=str(erro)) from None
        finally:
            conn.close()

    @router.post("/coletas/{fonte_id}/{item_id}/forcar", status_code=202)
    def forcar_item(fonte_id: str, item_id: str, corpo: CorpoForcarItem) -> dict:
        """Sincroniza a fonte forçada e só com este item (#25): no QuickSight, exporta agora um dashboard."""
        coletor = _coletor_operacional(fonte_id)
        if fonte_id not in sincronizaveis or not forcavel_por_item(coletor):
            raise HTTPException(status_code=404, detail=_mensagem_sem_item(fonte_id))
        conn = abrir_conexao()
        try:
            coletor.conferir_item_forcavel(conn, item_id)
        except ErroItemColeta as erro:
            raise HTTPException(status_code=STATUS_DO_ERRO[erro.tipo], detail=str(erro)) from None
        finally:
            conn.close()
        try:
            execucao = gerenciador.iniciar(fonte_id=fonte_id, forcar=True, item_id=item_id)
        except (FonteSemColetor, FonteNaoForcavel):
            raise HTTPException(status_code=404, detail=_mensagem_sem_item(fonte_id)) from None
        except SincronizacaoEmAndamento:
            raise HTTPException(status_code=409, detail=MENSAGEM_SYNC_EXTERNA) from None
        if execucao is None:
            raise HTTPException(status_code=409, detail="Já existe uma sincronização em andamento.")
        return {"execucao": execucao}

    @router.post("/sync", status_code=202)
    def iniciar_sync(fonte: str | None = None, forcar: bool = False) -> dict:
        try:
            execucao = gerenciador.iniciar(fonte_id=fonte, forcar=forcar)
        except FonteSemColetor:
            raise HTTPException(status_code=404, detail=f"A fonte '{fonte}' não tem coletor para sincronizar.") from None
        except FonteNaoForcavel:
            detalhe = (f"A fonte '{fonte}' não tem a opção de forçar a coleta." if fonte
                       else "Forçar a coleta vale para uma fonte só: informe a fonte.")
            raise HTTPException(status_code=422, detail=detalhe) from None
        except SincronizacaoEmAndamento:
            raise HTTPException(status_code=409, detail=MENSAGEM_SYNC_EXTERNA) from None
        if execucao is None:
            raise HTTPException(status_code=409, detail="Já existe uma sincronização em andamento.")
        return {"execucao": execucao}

    @router.get("/sync")
    def estado_sync() -> dict:
        return {"execucao": gerenciador.estado()}

    return router
