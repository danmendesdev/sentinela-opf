"""Visão executiva do time (#62): o panorama num olhar, sem coleta nem conta própria.

Os números vêm das funções das telas de origem (a cobertura, #61; o mapa de domínios, #55; a Visão de Incidentes, #59;
a Agenda, #60; a Qualidade do dado, #58; e o Monitoramento BACEN, #31 e #35), chamadas com os filtros globais. A
executiva só escolhe, junta e compara:

- os indicadores, cada um com a variação contra o período anterior. Os incidentes abertos trazem a comparação da
  origem; os outros não têm histórico na origem e comparam com o retrato diário (`retrato_executivo`), gravado a cada
  consulta: a última do dia vale, por domínio;
- a saúde do BACEN, pelo Monitoramento BACEN (a situação de hoje de cada item, o último mês apurado e a prévia);
- as prioridades do trimestre: os itens abertos por frente, com o clique para a tela.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Collection, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter

from sentinela.agenda import FUSO, ParametrosAgenda, agenda
from sentinela.banco import para_iso
from sentinela.cobertura import PerfilPadrao, cobertura
from sentinela.config import SEM_DOMINIO, ConfigDominios, diretorio_dados
from sentinela.dominios import resumo_dominios
from sentinela.manual.coletor import monitoramento_bacen
from sentinela.portal import FiltrosGlobais, filtros_globais
from sentinela.qualidade import Metas, qualidade
from sentinela.visao_incidentes import ConfigClassificacao, visao_incidentes

TODOS = "*"   # o domínio do retrato sem o filtro

# id: (rótulo, link, sentido melhor da variação: "menor", "maior" ou None quando a variação é neutra)
INDICADORES = {
    "familias": ("Famílias regulatórias", "#/dominios", None),
    "endpoints": ("Endpoints monitorados", "#/dominios", None),
    "squads": ("Squads e domínios", "#/dominios", None),
    "incidentes": ("Incidentes abertos", "#/incidentes", "menor"),
    "gaps": ("Gaps de API", "#/dominios", "menor"),
    "entregas": ("Entregas em andamento", "#/agenda", None),
}
# os escopos do Manual de Monitoramento que têm frente própria; os outros ficam na Conformidade
ESCOPO_FRENTE = {"Resiliência": "resiliencia", "Qualidade de Dados": "qualidade"}
FRENTES = {
    "conformidade": ("Conformidade", "#/conformidade"),
    "qualidade": ("Qualidade do dado", "#/qualidade"),
    "resiliencia": ("Resiliência", "#/incidentes"),
    "evolucao": ("Evolução e roadmap", "#/agenda"),
}
CLASSES_RESILIENCIA = {"indisponibilidade": ("incidente aberto de indisponibilidade",
                                             "incidentes abertos de indisponibilidade"),
                       "degradacao": ("incidente aberto de degradação", "incidentes abertos de degradação")}
EVENTOS_EVOLUCAO = {"marco": ("demanda regulatória", "demandas regulatórias"),
                    "entrega": ("entrega de plano de adequação", "entregas de planos de adequação"),
                    "certificacao": ("certificação pendente", "certificações pendentes"),
                    "risco": ("risco com prazo", "riscos com prazo")}


def _plural(n: int, um: str, varios: str) -> str:
    return f"{n} {um if n == 1 else varios}"


def _dia_br(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def fim_do_trimestre(hoje: date) -> date:
    trimestre = (hoje.month - 1) // 3 + 1
    if trimestre == 4:
        return date(hoje.year, 12, 31)
    return date(hoje.year, 3 * trimestre + 1, 1) - timedelta(days=1)


def _tendencia(variacao: float | None, sentido: str | None) -> str | None:
    if variacao is None:
        return None
    if variacao == 0:
        return "igual"
    if sentido is None:
        return "neutra"
    return "melhor" if (variacao < 0) == (sentido == "menor") else "pior"


# --- retrato diário -------------------------------------------------------------------------------------------------

def retrato_ate(conn: sqlite3.Connection, dominio: str, ate: date) -> tuple[date, dict[str, tuple[float, bool]]] | None:
    """O retrato mais recente do domínio até o dia `ate`, inclusive: (dia, {indicador: (valor, exemplo)})."""
    linha = conn.execute("SELECT max(dia) FROM retrato_executivo WHERE dominio = ? AND dia <= ?",
                         (dominio, ate.isoformat())).fetchone()
    if not linha or linha[0] is None:
        return None
    valores = {r["indicador"]: (r["valor"], bool(r["exemplo"])) for r in conn.execute(
        "SELECT indicador, valor, exemplo FROM retrato_executivo WHERE dominio = ? AND dia = ?", (dominio, linha[0]))}
    return date.fromisoformat(linha[0]), valores


def inicio_do_historico(conn: sqlite3.Connection, dominio: str) -> date | None:
    linha = conn.execute("SELECT min(dia) FROM retrato_executivo WHERE dominio = ?", (dominio,)).fetchone()
    return date.fromisoformat(linha[0]) if linha and linha[0] else None


def gravar_retrato(conn: sqlite3.Connection, dados: dict, momento: datetime) -> bool:
    """Grava o retrato do dia da consulta, por domínio; a última consulta do dia vale. Com o banco travado por outra
    escrita (uma sync), desiste em 2 s e devolve False: a tela não espera pelo retrato."""
    dominio = dados["dominio"] or TODOS
    linhas = [(dados["hoje"], dominio, i["id"], i["valor"], int(i["exemplo"]), para_iso(momento))
              for i in dados["indicadores"] if i["valor"] is not None]
    squads = next(i for i in dados["indicadores"] if i["id"] == "squads")
    linhas.append((dados["hoje"], dominio, "dominios", squads["dominios"], 0, para_iso(momento)))
    try:
        conn.execute("PRAGMA busy_timeout = 2000")
        conn.executemany("INSERT OR REPLACE INTO retrato_executivo (dia, dominio, indicador, valor, exemplo, "
                         "gravado_em) VALUES (?, ?, ?, ?, ?, ?)", linhas)
        conn.commit()
        return True
    except sqlite3.OperationalError:
        conn.rollback()
        return False


def comparar(conn: sqlite3.Connection, dominio: str | None, hoje: date, dias: int,
             indicadores: list[dict]) -> None:
    """Preenche `anterior`, `variacao`, `comparacao` e `tendencia` dos indicadores sem comparação da origem, pelo
    retrato de `dias` atrás (ou o mais recente antes disso). Exemplo e real nunca se comparam."""
    alvo = hoje - timedelta(days=dias)
    retrato = retrato_ate(conn, dominio or TODOS, alvo)
    inicio = inicio_do_historico(conn, dominio or TODOS)
    for ind in indicadores:
        if "comparacao" in ind:
            continue
        ind.update(anterior=None, variacao=None, tendencia=None)
        if retrato is None:
            ind["comparacao"] = (f"Sem retrato de {_dia_br(alvo)} ou antes; o histórico começa em {_dia_br(inicio)}"
                                 if inicio else "Sem histórico: o retrato diário começa hoje")
            continue
        dia, valores = retrato
        if ind["id"] not in valores or ind["valor"] is None:
            ind["comparacao"] = f"Sem o indicador no retrato de {_dia_br(dia)}"
            continue
        anterior, exemplo = valores[ind["id"]]
        if exemplo != ind["exemplo"]:
            ind["comparacao"] = (f"O retrato de {_dia_br(dia)} era da massa de "
                                 f"{'exemplo' if exemplo else 'dado real'}; sem comparação")
            continue
        anterior = int(anterior) if float(anterior).is_integer() else anterior
        variacao = ind["valor"] - anterior
        ind.update(anterior=anterior, variacao=variacao, comparacao=f"contra {_dia_br(dia)}",
                   tendencia=_tendencia(variacao, INDICADORES[ind["id"]][2]))


# --- indicadores ----------------------------------------------------------------------------------------------------

def _indicador(id_: str, valor: int | None, detalhes: list[str], dica: str, *, faixa: str = "sem",
               exemplo: bool = False, **extras) -> dict:
    rotulo, link, _ = INDICADORES[id_]
    return {"id": id_, "rotulo": rotulo, "valor": valor, "formato": "contagem", "faixa": faixa, "exemplo": exemplo,
            "detalhes": detalhes, "dica": dica, "link": link, **extras}


def _squads(conn: sqlite3.Connection, dominio: str | None) -> tuple[int, int]:
    """(squads reais, squads só da massa de exemplo) das rotas do Dream Bank no mapa de domínios."""
    filtro, parametros = ("AND dominio = ?", (dominio,)) if dominio else ("", ())
    linhas = conn.execute(f"SELECT squad, min(exemplo) AS exemplo FROM rota_dominio WHERE squad IS NOT NULL {filtro} "
                          "GROUP BY squad", parametros).fetchall()
    reais = sum(1 for linha in linhas if not linha["exemplo"])
    return reais, len(linhas) - reais


def indicadores(conn: sqlite3.Connection, filtros: FiltrosGlobais, cob: dict, dominios_resumo: dict, inc: dict,
                ag: dict) -> list[dict]:
    saida = []
    familias = next(i for i in cob["indicadores"] if i["id"] == "familias")
    saida.append(_indicador("familias", familias["valor"], familias["detalhes"], familias["dica"]))

    if filtros.dominio:
        resumo = next((d for d in dominios_resumo["dominios"] if d["id"] == filtros.dominio), None) or {"endpoints": 0}
        com_rota = 1 if resumo["endpoints"] else 0
    else:
        resumo = dominios_resumo["total"]
        com_rota = sum(1 for d in dominios_resumo["dominios"] if d["id"] != SEM_DOMINIO and d["endpoints"])
    detalhes = [f"{resumo.get('publicas', 0)} públicas e {resumo.get('do_cliente', 0)} do cliente"]
    saida.append(_indicador(
        "endpoints", resumo["endpoints"], detalhes,
        "As rotas que as marcas do Dream Bank declaram no diretório, uma vez cada, no mapa de domínios (#55)."))

    reais, de_exemplo = _squads(conn, filtros.dominio)
    so_exemplo = not reais and de_exemplo > 0
    detalhes = [f"em {_plural(com_rota, 'domínio', 'domínios')} com rota do Dream Bank"]
    if de_exemplo and not so_exemplo:
        detalhes.append(f"{de_exemplo} de exemplo, fora da conta")
    saida.append(_indicador(
        "squads", de_exemplo if so_exemplo else reais, detalhes,
        "As squads responsáveis pelas rotas do Dream Bank, pelo catálogo interno (#55), e os domínios com alguma "
        "rota. Enquanto o catálogo interno só tem a massa de exemplo, as squads são as dela.",
        exemplo=so_exemplo, dominios=com_rota))

    abertos = next(i for i in inc["indicadores"] if i["id"] == "abertos")
    saida.append(_indicador(
        "incidentes", abertos["valor"], abertos["detalhes"], abertos["dica"], faixa=abertos["faixa"],
        anterior=abertos["anterior"], variacao=abertos["variacao"], comparacao=abertos["comparacao"],
        tendencia=_tendencia(abertos["variacao"], "menor")))

    reais = [g for g in cob["gaps"] if not g["exemplo"]]
    externos = sum(1 for g in reais if g["externo"])
    altas = sum(1 for g in reais if g["prioridade"] == "alta")
    medias = sum(1 for g in reais if g["prioridade"] == "media")
    detalhes = [f"{altas} de prioridade alta e {medias} de média" if altas or medias
                else "Nenhum de prioridade alta ou média"]
    if externos:
        detalhes.append(f"{externos} com dependência externa")
    if exemplo := len(cob["gaps"]) - len(reais):
        detalhes.append(f"{exemplo} de exemplo, fora da conta")
    saida.append(_indicador(
        "gaps", len(reais), detalhes,
        "Os gaps das famílias de API do Dream Bank na tela Cobertura (#61): pelo perfil de obrigatoriedade, pelo "
        "cruzamento, pelas desconformidades e pelas certificações.",
        faixa="vermelho" if altas else "amarelo" if reais else "verde"))

    entregas = next(i for i in ag["indicadores"] if i["id"] == "entregas")
    saida.append(_indicador("entregas", entregas["valor"], entregas["detalhes"], entregas["dica"],
                            exemplo=entregas["exemplo"]))
    return saida


# --- saúde do BACEN e prioridades -----------------------------------------------------------------------------------

def saude_bacen(bacen: dict) -> dict:
    """O resumo do Monitoramento BACEN: a situação de hoje de cada item, o último mês apurado e a prévia do mês."""
    meses = bacen["meses"]
    previa = bacen.get("previa") or {}
    em_andamento = previa.get("em_andamento")
    indice = (previa.get("meses") or []).index(em_andamento) if em_andamento in (previa.get("meses") or []) else None
    itens = []
    for item in bacen["itens"]:
        celula = item["previa"][indice] if indice is not None else None
        itens.append({"codigo": item["codigo"], "nome": item["nome"], "escopo": item["escopo"],
                      "situacao": item["situacao_atual"], "ultimo_mes": item["meses"][-1] if meses else None,
                      "previa": celula["situacao"] if celula else None})
    ultimo = [i["ultimo_mes"] for i in itens if i["ultimo_mes"] in ("C", "NC")]
    previas = [i["previa"] for i in itens if i["previa"]]
    return {
        "itens": itens,
        "conformes": sum(1 for i in itens if i["situacao"] == "C"),
        "nao_conformes": sum(1 for i in itens if i["situacao"] == "NC"),
        "sem_situacao": sum(1 for i in itens if i["situacao"] not in ("C", "NC")),
        "ultimo_mes": meses[-1] if meses else None,
        "ultimo_mes_conformes": ultimo.count("C"),
        "ultimo_mes_avaliados": len(ultimo),
        "previa_mes": em_andamento,
        "previa_conformes": previas.count("C"),
        "previa_nao_conformes": previas.count("NC"),
        "previa_avaliados": len(previas),
        "link": "#/conformidade",
    }


def _parte(n: int, um: str, varios: str, link: str) -> dict:
    return {"total": n, "texto": varios if n != 1 else um, "link": link}


def prioridades(filtros: FiltrosGlobais, hoje: date, saude: dict, cob: dict, qual: dict, inc: dict,
                ag_trimestre: dict) -> dict:
    """Os itens abertos de cada frente. Os itens do Manual não têm domínio: com o filtro, ficam de fora."""
    fim = fim_do_trimestre(hoje)
    partes: dict[str, list[dict]] = {f: [] for f in FRENTES}
    if not filtros.dominio:
        nc = {f: 0 for f in ("conformidade", "qualidade", "resiliencia")}
        for item in saude["itens"]:
            if item["situacao"] == "NC":
                nc[ESCOPO_FRENTE.get(item["escopo"], "conformidade")] += 1
        for frente, n in nc.items():
            partes[frente].append(_parte(n, "item do Manual de Monitoramento não conforme hoje",
                                         "itens do Manual de Monitoramento não conformes hoje", "#/conformidade"))
    gaps = sum(1 for g in cob["gaps"] if not g["exemplo"] and not g["externo"])
    partes["conformidade"].append(_parte(gaps, "gap de API do Dream Bank", "gaps de API do Dream Bank", "#/dominios"))

    rotas = qual["rotas"]
    partes["qualidade"].append(_parte(sum(1 for r in rotas if r["situacao"] == "nao_conforme"),
                                      "rota não conforme", "rotas não conformes", "#/qualidade"))
    partes["qualidade"].append(_parte(sum(1 for r in rotas if r["situacao"] == "em_atencao"),
                                      "rota em atenção", "rotas em atenção", "#/qualidade"))

    por_classe = inc.get("abertos_por_classe", {})
    for classe, (um, varios) in CLASSES_RESILIENCIA.items():
        partes["resiliencia"].append(_parte(por_classe.get(classe, 0), um, varios, "#/incidentes"))

    eventos = [e for e in ag_trimestre["linha_do_tempo"]
               if not e["exemplo"] and (e["data"] is None or date.fromisoformat(e["data"]) <= fim)]
    for tipo, (um, varios) in EVENTOS_EVOLUCAO.items():
        partes["evolucao"].append(_parte(sum(1 for e in eventos if e["tipo"] == tipo), um, varios, "#/agenda"))

    trimestre = (hoje.month - 1) // 3 + 1
    return {
        "trimestre": f"{trimestre}º trimestre de {hoje.year}",
        "fim": fim.isoformat(),
        "sem_manual": bool(filtros.dominio),
        "frentes": [{"id": f, "nome": nome, "link": link, "total": sum(p["total"] for p in partes[f]),
                     "partes": partes[f]} for f, (nome, link) in FRENTES.items()],
    }


def executiva(conn: sqlite3.Connection, dominios: ConfigDominios, perfil: PerfilPadrao,
              classificacao: ConfigClassificacao, metas: Metas | None, parametros: ParametrosAgenda,
              filtros: FiltrosGlobais, agora: datetime, *, dados: Path, origens_exemplo: Collection[str] = (),
              itens: Sequence[dict] = ()) -> dict:
    hoje = agora.astimezone(FUSO).date()
    filtros = FiltrosGlobais(filtros.periodo, filtros.dominio)
    cob = cobertura(conn, dominios, perfil, filtros.dominio, hoje, dados=dados, origens_exemplo=origens_exemplo)
    inc = visao_incidentes(conn, dominios, classificacao, filtros, agora, origens_exemplo=origens_exemplo)
    # o horizonte de 12 meses cobre o trimestre inteiro, qualquer que seja o período escolhido
    ag = agenda(conn, dominios, parametros, FiltrosGlobais("12m", filtros.dominio), agora,
                origens_exemplo=origens_exemplo, itens=itens)
    qual = qualidade(conn, dominios, filtros, agora, metas=metas, origens_exemplo=origens_exemplo)
    saude = saude_bacen(monitoramento_bacen(conn, agora))

    lista = indicadores(conn, filtros, cob, resumo_dominios(conn, dominios), inc, ag)
    comparar(conn, filtros.dominio, hoje, filtros.dias, lista)
    return {
        "periodo": filtros.periodo,
        "dominio": filtros.dominio,
        "hoje": hoje.isoformat(),
        "indicadores": lista,
        "bacen": saude,
        "prioridades": prioridades(filtros, hoje, saude, cob, qual, inc, ag),
    }


def criar_router(abrir_conexao: Callable[[], sqlite3.Connection], dominios: ConfigDominios, perfil: PerfilPadrao,
                 classificacao: ConfigClassificacao, metas: Metas | None, parametros: ParametrosAgenda, *,
                 origens_exemplo: Callable[[sqlite3.Connection], Collection[str]] = lambda conn: (),
                 itens_manual: Callable[[sqlite3.Connection], Sequence[dict]] = lambda conn: (),
                 dados: Callable[[], Path] = diretorio_dados,
                 relogio: Callable[[], datetime] = lambda: datetime.now(FUSO)) -> APIRouter:
    router = APIRouter()

    @router.get("/api/executiva")
    def consultar(periodo: str | None = None, dominio: str | None = None) -> dict:
        """A visão executiva do time (#62): respeita o período (a distância da comparação) e o domínio."""
        filtros = filtros_globais(dominios, periodo, dominio)
        agora = relogio()
        conn = abrir_conexao()
        try:
            resposta = executiva(conn, dominios, perfil, classificacao, metas, parametros, filtros, agora,
                                 dados=dados(), origens_exemplo=origens_exemplo(conn), itens=itens_manual(conn))
            resposta["retrato_gravado"] = gravar_retrato(conn, resposta, agora)
            return resposta
        finally:
            conn.close()

    return router
