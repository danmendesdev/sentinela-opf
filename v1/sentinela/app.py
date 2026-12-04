"""Aplicação FastAPI. Suba com `uv run sentinela servir`
ou `uv run uvicorn sentinela.app:criar_app --factory`."""

from __future__ import annotations

import subprocess
import time
from datetime import UTC, datetime
from html import escape
from importlib import resources
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from sentinela import __version__
from sentinela.agenda import criar_router as criar_router_agenda
from sentinela.agenda import parametros_da_config
from sentinela.banco import caminho_banco, conectar, criar_banco, para_iso
from sentinela.cobertura import carregar_perfil_padrao
from sentinela.cobertura import criar_router as criar_router_cobertura
from sentinela.coleta_metricas.api import criar_router
from sentinela.coleta_metricas.exemplo import ColetorExemplo
from sentinela.coleta_metricas.orquestrador import GerenciadorSync, forcavel, operacional
from sentinela.coleta_metricas.resumo import fontes_em_exemplo
from sentinela.coletores import montar_coletores
from sentinela.config import carregar_config, carregar_dominios, diretorio_dados
from sentinela.dominios import criar_router as criar_router_dominios
from sentinela.dominios import reconstruir_mapa, responsaveis_da_config
from sentinela.executiva import criar_router as criar_router_executiva
from sentinela.manual.coletor import ParametrosVeredito, historico_inicial_resiliencia, monitoramento_bacen, ordem_item
from sentinela.manual.conformidade import criar_router as criar_router_conformidade
from sentinela.manual.conformidade import margem_disponibilidade
from sentinela.manual.desconformidades import detalhe_do_item
from sentinela.nucleo.api import criar_router as criar_router_acoes
from sentinela.nucleo.consultas import problemas_por_item, riscos_por_item
from sentinela.painel_dominio import criar_router as criar_router_painel
from sentinela.painel_dominio import meta_disponibilidade_da_config
from sentinela.portal import criar_router as criar_router_portal
from sentinela.qualidade import criar_router as criar_router_qualidade
from sentinela.qualidade import metas_da_config
from sentinela.seed import semear_base
from sentinela.service_desk.historico import completar_problema
from sentinela.visao_incidentes import carregar_classificacao
from sentinela.visao_incidentes import criar_router as criar_router_visao_incidentes

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
PASTA_WEB = resources.files("sentinela") / "web"


def _git(raiz: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(raiz), *args], capture_output=True, text=True, timeout=5,
                          check=True).stdout.strip()


def identificar_versao(raiz: Path = RAIZ_PROJETO) -> dict:
    """Versão semântica do pacote mais o commit em uso, lido do Git na subida do serviço.

    Sem Git (ou fora de um repositório), a versão fica só com a parte semântica.
    """
    try:
        commit, data = _git(raiz, "log", "-1", "--format=%h%x09%cI").split("\t")
        commit_em = para_iso(datetime.fromisoformat(data))
        alterado = bool(_git(raiz, "status", "--porcelain", "--untracked-files=no"))
    except (OSError, subprocess.SubprocessError, ValueError):
        return {"versao": __version__, "commit": None, "commit_em": None, "alterado": False, "id": __version__}
    id_versao = f"{__version__}+{commit}" + (f".local{int(time.time())}" if alterado else "")
    return {"versao": __version__, "commit": commit, "commit_em": commit_em, "alterado": alterado, "id": id_versao}


def rotulo_versao(versao: dict) -> str:
    partes = [f"v{escape(versao['versao'])}"]
    titulo = f"Versão {versao['versao']}"
    if versao["commit"]:
        commit = versao["commit"] + ("+local" if versao["alterado"] else "")
        partes += [escape(commit), f'<time datetime="{escape(versao["commit_em"])}">{escape(versao["commit_em"])}</time>']
        titulo += f" · commit {versao['commit']}" + (" com alterações locais" if versao["alterado"] else "")
    return f'<span id="versao" class="versao" title="{escape(titulo)}">{" · ".join(partes)}</span>'


def renderizar_index(modelo: str, versao: dict) -> str:
    return modelo.replace("{{versao_id}}", escape(versao["id"])).replace("<!--versao-->", rotulo_versao(versao))


def itens_do_manual(conn) -> list[dict]:
    """Os itens do Manual de Monitoramento lidos do Painel Consolidador, na ordem do manual, para o núcleo (#32)."""
    linhas = conn.execute("SELECT codigo, nome FROM item_manual").fetchall()
    return [{"codigo": linha["codigo"], "nome": linha["nome"]}
            for linha in sorted(linhas, key=lambda linha: ordem_item(linha["codigo"]))]


def historico_da_conformidade(conn, configuracao) -> None:
    """#57: o banco de antes da tela Conformidade ganha o histórico das safras pelos CSVs já exportados; com a config
    do veredito inválida ou sem os CSVs, o histórico espera a próxima leitura do veredito."""
    fonte = configuracao.fontes.get("portal_dados")
    if fonte is None:
        return
    try:
        parametros = ParametrosVeredito.model_validate(dict(fonte.parametros))
    except ValidationError:
        return
    historico_inicial_resiliencia(conn, diretorio_dados(), parametros.dashboard_resiliencia,
                                  parametros.margem_disponibilidade, para_iso(datetime.now(UTC)))


def criar_app(banco: Path | str | None = None, config: Path | str | None = None) -> FastAPI:
    configuracao = carregar_config(config)
    caminho = Path(banco) if banco else caminho_banco()
    dominios = carregar_dominios()
    conn = criar_banco(caminho)
    try:
        semear_base(conn, configuracao)
        # #55: uma mudança em config/dominios.yaml ou nos responsáveis da config local vale ao reiniciar
        reconstruir_mapa(conn, dominios, responsaveis_da_config(configuracao), datetime.now(UTC))
        conn.commit()
        historico_da_conformidade(conn, configuracao)
    finally:
        conn.close()

    def abrir_conexao():
        return conectar(caminho)

    gerenciador = GerenciadorSync(abrir_conexao, lambda: montar_coletores(configuracao))

    versao = identificar_versao()
    app = FastAPI(title="Sentinela OPF", version=__version__)
    app.state.sync = gerenciador
    app.state.versao = versao

    @app.middleware("http")
    async def cabecalhos_de_versao_e_cache(request: Request, call_next):
        # no-cache: o navegador sempre revalida (304 quando nada mudou) e nunca junta
        # um HTML novo com um JS antigo do cache depois de um deploy.
        resposta = await call_next(request)
        resposta.headers["X-Sentinela-Versao"] = versao["id"]
        resposta.headers.setdefault("Cache-Control", "no-cache")
        return resposta

    @app.get("/saude")
    def saude() -> dict:
        return {"status": "ok", **versao}

    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def index() -> HTMLResponse:
        return HTMLResponse(renderizar_index((PASTA_WEB / "index.html").read_text(encoding="utf-8"), versao))

    # a fonte interna com a massa de exemplo (#20) tem o coletor real: só o simulado fica fora das seções
    reais = [coletor for coletor in montar_coletores(configuracao) if not isinstance(coletor, ColetorExemplo)]
    app.include_router(criar_router(abrir_conexao, gerenciador, sincronizaveis={c.fonte_id for c in reais},
                                    forcaveis={c.fonte_id for c in reais if forcavel(c)},
                                    operacionais={c.fonte_id: c for c in reais if operacional(c)}))
    app.include_router(criar_router_dominios(abrir_conexao, dominios))
    app.include_router(criar_router_portal(abrir_conexao, dominios))
    app.include_router(criar_router_conformidade(abrir_conexao, dominios, margem=margem_disponibilidade(configuracao)))
    app.include_router(criar_router_qualidade(abrir_conexao, dominios, metas=metas_da_config(configuracao),
                                              origens_exemplo=fontes_em_exemplo))
    app.include_router(criar_router_visao_incidentes(abrir_conexao, dominios, carregar_classificacao(),
                                                     origens_exemplo=fontes_em_exemplo))
    app.include_router(criar_router_agenda(abrir_conexao, dominios, parametros_da_config(configuracao),
                                           origens_exemplo=fontes_em_exemplo, itens_manual=itens_do_manual))
    perfil = carregar_perfil_padrao()
    classificacao = carregar_classificacao()
    app.include_router(criar_router_cobertura(abrir_conexao, dominios, perfil, origens_exemplo=fontes_em_exemplo))
    app.include_router(criar_router_executiva(abrir_conexao, dominios, perfil, classificacao,
                                              metas_da_config(configuracao), parametros_da_config(configuracao),
                                              origens_exemplo=fontes_em_exemplo, itens_manual=itens_do_manual))
    app.include_router(criar_router_painel(abrir_conexao, dominios, classificacao, metas_da_config(configuracao),
                                           parametros_da_config(configuracao),
                                           meta_disponibilidade=meta_disponibilidade_da_config(configuracao),
                                           origens_exemplo=fontes_em_exemplo, itens_manual=itens_do_manual))
    app.include_router(criar_router_acoes(abrir_conexao, origens_exemplo=fontes_em_exemplo,
                                          itens_manual=itens_do_manual, completar_problema=completar_problema))

    @app.get("/api/manual")
    def manual() -> dict:
        """O card Monitoramento BACEN da visão executiva: o veredito de cada item do Manual de Monitoramento nos
        últimos meses (#31) e, na mesma matriz, a prévia dos meses não apurados ainda (#35). Cada item traz os
        riscos abertos sem aceite (#32)."""
        conn = abrir_conexao()
        try:
            resposta = monitoramento_bacen(conn)
            riscos = riscos_por_item(conn, origens_exemplo=fontes_em_exemplo(conn))
            for item in resposta["itens"]:
                item["riscos"] = riscos.get(item["codigo"], 0)
            return resposta
        finally:
            conn.close()

    @app.get("/api/manual/{codigo}")
    def item_do_manual(codigo: str) -> dict:
        """Um item do Manual de Monitoramento (#13): por mês, o veredito oficial, a situação no painel de
        desconformidades com o porquê e a prévia; o degrau da consequência com os planos de adequação (#43); e os
        riscos e os problemas abertos do item."""
        conn = abrir_conexao()
        try:
            resposta = detalhe_do_item(conn, codigo)
            if resposta is None:
                raise HTTPException(status_code=404, detail=f"O item {codigo} do Manual de Monitoramento não existe.")
            origens = fontes_em_exemplo(conn)
            resposta["riscos"] = riscos_por_item(conn, origens_exemplo=origens).get(codigo, 0)
            resposta["problemas"] = problemas_por_item(conn, origens_exemplo=origens).get(codigo, 0)
            return resposta
        finally:
            conn.close()

    app.mount("/", StaticFiles(directory=str(PASTA_WEB), html=True), name="web")
    return app
