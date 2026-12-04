"""Conformidade mensal (#57): o histórico mensal do [BSC] Resiliência de APIs e a tela `#/conformidade`.

O painel só traz duas safras, a fechada (o último mês completo) e a corrente (a prévia do mês em andamento, #36).
O veredito (`manual/coletor.py`) chama `ler_mes_resiliencia` e `gravar_mes_resiliencia` para as duas a cada leitura,
e o Sentinela guarda o mês: é daí que sai a tendência. Por mês, a visão geral do Dream Bank (disponibilidade, tempo de
resposta e as APIs não conformes) e, por API, o detalhamento das abas Disponibilidade e Tempo de Resposta. A prévia
nunca substitui a safra fechada do mesmo mês.

A tela junta, para o período e o domínio dos filtros globais (#56):
- os indicadores do mês (a competência, o último mês com dado no período): a disponibilidade e o tempo de resposta,
  com a meta e a variação contra o mês anterior, e as desconformidades (os itens não conformes na gestão de
  desconformidades, que não tem quebra por domínio);
- a tendência mês a mês;
- o score por domínio e o mapa família × mês da disponibilidade, pela família de cada API no mapa de domínios (#55).

Sem domínio, os totais são os da visão geral do painel; com domínio, a média das APIs dele, ponderada pelas chamadas
válidas (disponibilidade) ou pelo volume (tempo de resposta). O mês sem dado fica `None` ("sem histórico"), nunca zero.
"""
from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fastapi import APIRouter

from sentinela.config import Config, ConfigDominios
from sentinela.dominios import mesma_rota, segmentos
from sentinela.interno.base import api_da_rota, rota_canonica
from sentinela.portal import FiltrosGlobais, filtros_globais
from sentinela.quicksight.leitura import VisualCsv, achar_visual, inteiro, iterar_linhas, numero

COLUNA_NC = "apis não conformes"
COLUNAS_INSTITUICAO = ("instituição", "_visaoinstituicao", "instituicao")
# A visão geral do Dream Bank em cada aba (uma linha por instituição; sem endpoint).
COLUNAS_GERAL_DISPONIBILIDADE = ("chamadas válidas", "disponibilidade", COLUNA_NC)
COLUNAS_GERAL_TEMPO = ("volume", "tempo de resposta", COLUNA_NC)
# O detalhamento por API de cada aba (o painel escreve "Disponiblidade").
COLUNAS_API_DISPONIBILIDADE = ("endpoint", COLUNA_NC, "dias fora do sla - diária", "dias fora do sla - longa",
                               ("disponiblidade", "disponibilidade"))
COLUNAS_API_TEMPO = ("endpoint", COLUNA_NC, "dias fora do sla - 100%", "dias fora do sla - 120%", "tempo de resposta")
COLUNAS_METODO = ("método", "metodo_http", "metodo")
LIMIARES_DIARIO = ("_disponibilidade_curta_limiar_heavy (custom)", "limiar disp. diária")
LIMIARES_LONGO = ("_disponibilidade_longa_limiar_heavy (custom)", "limiar disp. longa")
LIMIAR_DIARIO_PADRAO, LIMIAR_LONGO_PADRAO = 0.95, 0.995       # Manual de APIs
META_TEMPO, LIMITE_TEMPO = 1.0, 1.2                            # 100% do SLA; acima de 120% num dia é não conforme
MARGEM_PADRAO = 0.0025                                         # a mesma margem de atenção do 2.1 II (veredito)
SEM_DOMINIO = "sem_dominio"
NOME_SEM_DOMINIO = "Sem domínio"
PAINEL = "[BSC] Resiliência de APIs"
PAINEL_DESCONFORMIDADES = "Área de gestão de desconformidades 2.0"


# --- leitura de uma safra ---------------------------------------------------------------------------------------------

@dataclass
class ApiMes:
    marca: str
    metodo: str
    endpoint: str
    chamadas_validas: int | None = None
    disponibilidade: float | None = None
    dias_fora_diaria: int | None = None
    dias_fora_longa: int | None = None
    nc_disponibilidade: bool = False
    volume: int | None = None
    tempo_resposta: float | None = None
    dias_fora_100: int | None = None
    dias_fora_120: int | None = None
    nc_tempo: bool = False


@dataclass
class MesResiliencia:
    mes: str
    safra: str                       # "fechada" ou "previa"
    ate: str
    publicada_em: str | None
    dashboard_id: str | None
    disponibilidade: float | None = None
    chamadas_validas: int | None = None
    apis_nc_disponibilidade: int | None = None
    tempo_resposta: float | None = None
    volume: int | None = None
    apis_nc_tempo: int | None = None
    limiar_diario: float = LIMIAR_DIARIO_PADRAO
    limiar_longo: float = LIMIAR_LONGO_PADRAO
    apis: list[ApiMes] = field(default_factory=list)


def _fracao(texto: str | None) -> float | None:
    """A fração do painel (0,9987); um percentual (99,87) vira fração."""
    valor = numero(texto)
    if valor is None:
        return None
    return valor / 100 if valor > 1.5 else valor


def _nao_conforme(linha: dict[str, str]) -> bool:
    if (inteiro(linha.get(COLUNA_NC)) or 0) > 0:
        return True
    status = next((v for c, v in linha.items() if c.startswith("status")), None)
    return " ".join((status or "").lower().split()) in ("nc", "não conforme", "nao conforme")


def _limiar(visuais: Iterable[VisualCsv], colunas: tuple[str, ...], padrao: float) -> float:
    """O limiar que o CSV traz (o maior valor da coluna), arredondado; sem a coluna, o padrão."""
    for visual in visuais:
        coluna = next((c for c in colunas if c in visual.colunas), None)
        if coluna is not None:
            valores = [v for linha in iterar_linhas(visual.arquivo) if (v := numero(linha.get(coluna))) is not None]
            if valores:
                return round(max(valores), 4)
    return padrao


def _primeira(visual: VisualCsv | None) -> dict[str, str] | None:
    """A linha da visão geral (o painel traz só o Dream Bank; com mais de uma instituição, a de maior volume)."""
    if visual is None:
        return None
    linhas = list(iterar_linhas(visual.arquivo))
    peso = "chamadas válidas" if "chamadas válidas" in visual.colunas else "volume"
    return max(linhas, key=lambda linha: numero(linha.get(peso)) or 0, default=None)


def _chave(linha: dict[str, str]) -> tuple[str, str, str]:
    metodo = next((linha[c] for c in COLUNAS_METODO if c in linha), "") or ""
    return ((linha.get("casa") or "").strip(), metodo.strip().upper(), (linha.get("endpoint") or "").strip())


def ler_mes_resiliencia(visuais: list[VisualCsv], *, mes: str, ate: str, publicada_em: str | None,
                        em_curso: bool) -> MesResiliencia | None:
    """O mês de uma safra (as tabelas achadas pelas colunas); None quando a safra não tem nenhuma das quatro tabelas."""
    geral_disp = achar_visual(visuais, COLUNAS_GERAL_DISPONIBILIDADE, sem=("endpoint", "safra"))
    geral_tempo = achar_visual(visuais, COLUNAS_GERAL_TEMPO, sem=("endpoint", "safra", "reporte"))
    api_disp = achar_visual(visuais, COLUNAS_API_DISPONIBILIDADE, sem=("safra",))
    api_tempo = achar_visual(visuais, COLUNAS_API_TEMPO, sem=("safra",))
    if not any((geral_disp, geral_tempo, api_disp, api_tempo)):
        return None
    dashboard_id = next(v.dashboard_id for v in (geral_disp, geral_tempo, api_disp, api_tempo) if v is not None)
    aba_disp = [v for v in visuais if api_disp is not None and v.aba == api_disp.aba] or visuais
    resultado = MesResiliencia(mes, "previa" if em_curso else "fechada", ate, publicada_em, dashboard_id,
                               limiar_diario=_limiar(aba_disp, LIMIARES_DIARIO, LIMIAR_DIARIO_PADRAO),
                               limiar_longo=_limiar(aba_disp, LIMIARES_LONGO, LIMIAR_LONGO_PADRAO))
    if (linha := _primeira(geral_disp)) is not None:
        resultado.disponibilidade = _fracao(linha.get("disponibilidade"))
        resultado.chamadas_validas = inteiro(linha.get("chamadas válidas"))
        resultado.apis_nc_disponibilidade = inteiro(linha.get(COLUNA_NC))
    if (linha := _primeira(geral_tempo)) is not None:
        resultado.tempo_resposta = numero(linha.get("tempo de resposta"))
        resultado.volume = inteiro(linha.get("volume"))
        resultado.apis_nc_tempo = inteiro(linha.get(COLUNA_NC))
    apis: dict[tuple[str, str, str], ApiMes] = {}
    if api_disp is not None:
        for linha in iterar_linhas(api_disp.arquivo):
            chave = _chave(linha)
            if not chave[2]:
                continue
            api = apis.setdefault(chave, ApiMes(*chave))
            api.chamadas_validas = inteiro(linha.get("chamadas válidas"))
            api.disponibilidade = _fracao(linha.get("disponiblidade") or linha.get("disponibilidade"))
            api.dias_fora_diaria = inteiro(linha.get("dias fora do sla - diária"))
            api.dias_fora_longa = inteiro(linha.get("dias fora do sla - longa"))
            api.nc_disponibilidade = _nao_conforme(linha)
    if api_tempo is not None:
        for linha in iterar_linhas(api_tempo.arquivo):
            chave = _chave(linha)
            if not chave[2]:
                continue
            api = apis.setdefault(chave, ApiMes(*chave))
            api.volume = inteiro(linha.get("volume"))
            api.tempo_resposta = numero(linha.get("tempo de resposta"))
            api.dias_fora_100 = inteiro(linha.get("dias fora do sla - 100%"))
            api.dias_fora_120 = inteiro(linha.get("dias fora do sla - 120%"))
            api.nc_tempo = _nao_conforme(linha)
    resultado.apis = list(apis.values())
    return resultado


def gravar_mes_resiliencia(conn: sqlite3.Connection, mes: MesResiliencia, momento: str) -> bool:
    """Grava o mês e as APIs dele, no lugar do que havia; a prévia não substitui a safra fechada. True se gravou."""
    atual = conn.execute("SELECT safra FROM resiliencia_mes WHERE mes = ?", (mes.mes,)).fetchone()
    if atual is not None and atual[0] == "fechada" and mes.safra == "previa":
        return False
    conn.execute("DELETE FROM resiliencia_api_mes WHERE mes = ?", (mes.mes,))
    conn.execute("DELETE FROM resiliencia_mes WHERE mes = ?", (mes.mes,))
    conn.execute(
        "INSERT INTO resiliencia_mes (mes, safra, ate, publicada_em, disponibilidade, chamadas_validas, "
        "apis_nc_disponibilidade, tempo_resposta, volume, apis_nc_tempo, limiar_diario, limiar_longo, dashboard_id, "
        "lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (mes.mes, mes.safra, mes.ate, mes.publicada_em, mes.disponibilidade, mes.chamadas_validas,
         mes.apis_nc_disponibilidade, mes.tempo_resposta, mes.volume, mes.apis_nc_tempo, mes.limiar_diario,
         mes.limiar_longo, mes.dashboard_id, momento))
    conn.executemany(
        "INSERT INTO resiliencia_api_mes (mes, marca, metodo, endpoint, chamadas_validas, disponibilidade, "
        "dias_fora_diaria, dias_fora_longa, nc_disponibilidade, volume, tempo_resposta, dias_fora_100, dias_fora_120, "
        "nc_tempo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(mes.mes, a.marca, a.metodo, a.endpoint, a.chamadas_validas, a.disponibilidade, a.dias_fora_diaria,
          a.dias_fora_longa, int(a.nc_disponibilidade), a.volume, a.tempo_resposta, a.dias_fora_100, a.dias_fora_120,
          int(a.nc_tempo)) for a in mes.apis])
    return True


def margem_disponibilidade(config: Config, fonte_id: str = "portal_dados") -> float:
    """A margem de atenção do 2.1 II na config do veredito (`margem_disponibilidade`); sem ela, a padrão."""
    fonte = config.fontes.get(fonte_id)
    valor = fonte.parametros.get("margem_disponibilidade") if fonte else None
    return float(valor) if valor is not None else MARGEM_PADRAO


# --- a tela -----------------------------------------------------------------------------------------------------------

def mes_menos(mes: str, meses: int = 1) -> str:
    total = int(mes[:4]) * 12 + int(mes[5:7]) - 1 - meses
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def meses_do_periodo(filtros: FiltrosGlobais, agora: datetime) -> list[str]:
    """Os meses que o período toca, do mais antigo ao atual."""
    primeiro, ultimo = filtros.inicio(agora).strftime("%Y-%m"), agora.strftime("%Y-%m")
    meses = [ultimo]
    while meses[-1] > primeiro:
        meses.append(mes_menos(meses[-1]))
    return meses[::-1]


class LocalizadorApis:
    """O domínio e a família de um endpoint do painel, pelo mapa de domínios: a rota (com o parâmetro casando com
    qualquer valor) e, sem ela, a API (/open-banking/<api>/v<n>), pelo domínio e pela família mais comuns."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.rotas: list[tuple[tuple[str | None, ...], str, str | None]] = []
        por_api: dict[str, list[tuple[str, str | None]]] = {}
        for linha in conn.execute("SELECT rota, api, dominio, familia_api FROM rota_dominio"):
            self.rotas.append((segmentos(linha["rota"]), linha["dominio"], linha["familia_api"]))
            if linha["api"]:
                por_api.setdefault(linha["api"], []).append((linha["dominio"], linha["familia_api"]))
        self.por_api = {api: Counter(pares).most_common(1)[0][0] for api, pares in por_api.items()}
        self._cache: dict[str, tuple[str, str | None]] = {}

    def localizar(self, endpoint: str) -> tuple[str, str | None]:
        if endpoint not in self._cache:
            alvo = segmentos(endpoint)
            achado = next(((d, f) for segs, d, f in self.rotas if mesma_rota(segs, alvo)), None)
            if achado is None:
                achado = self.por_api.get(api_da_rota(rota_canonica(endpoint)) or "", (SEM_DOMINIO, None))
            self._cache[endpoint] = achado
        return self._cache[endpoint]


def _media(linhas: list[sqlite3.Row], campo: str, peso: str) -> float | None:
    """A média de `campo` ponderada por `peso`; sem peso em nenhuma linha, a média simples; sem valor, None."""
    pares = [(linha[campo], linha[peso]) for linha in linhas if linha[campo] is not None]
    if not pares:
        return None
    total = sum(p or 0 for _, p in pares)
    if total > 0:
        return sum(v * (p or 0) for v, p in pares) / total
    return sum(v for v, _ in pares) / len(pares)


def _agregado(apis: list[sqlite3.Row]) -> dict:
    return {
        "disponibilidade": _media(apis, "disponibilidade", "chamadas_validas"),
        "chamadas_validas": sum(a["chamadas_validas"] or 0 for a in apis) if apis else None,
        "tempo_resposta": _media(apis, "tempo_resposta", "volume"),
        "volume": sum(a["volume"] or 0 for a in apis) if apis else None,
        "apis": len(apis),
        "apis_nc_disponibilidade": sum(a["nc_disponibilidade"] for a in apis),
        "apis_nc_tempo": sum(a["nc_tempo"] for a in apis),
    }


def faixa_disponibilidade(valor: float | None, longo: float, margem: float) -> str:
    """A cor pela meta: verde acima da meta mais a margem, amarelo entre a meta e ela, vermelho abaixo da meta."""
    if valor is None:
        return "sem"
    if valor < longo:
        return "vermelho"
    return "amarelo" if valor < longo + margem else "verde"


def faixa_tempo(valor: float | None) -> str:
    if valor is None:
        return "sem"
    if valor > LIMITE_TEMPO:
        return "vermelho"
    return "amarelo" if valor > META_TEMPO else "verde"


def _variacao(atual: float | int | None, anterior: float | int | None) -> float | int | None:
    return None if atual is None or anterior is None else atual - anterior


def _desconformidades(conn: sqlite3.Connection, meses: list[str]) -> dict:
    """Os itens do manual não conformes na gestão de desconformidades: no último mês do período com o painel e no
    mês anterior a ele."""
    por_mes: dict[str, dict[str, int]] = {}
    for linha in conn.execute(
            "SELECT mes, count(*) AS avaliados, sum(situacao = 'NC') AS nc FROM desconformidade_mensal "
            "WHERE situacao IS NOT NULL GROUP BY mes"):
        por_mes[linha["mes"]] = {"avaliados": linha["avaliados"], "nc": linha["nc"] or 0}
    mes = next((m for m in reversed(meses) if m in por_mes), None)
    dica = (f'Gestão de desconformidades (painel "{PAINEL_DESCONFORMIDADES}"): os itens do Manual de Monitoramento '
            "não conformes no mês, entre os que o painel avalia. Não tem quebra por domínio.")
    if mes is None:
        return {"valor": None, "mes": None, "avaliados": None, "anterior": None, "mes_anterior": None,
                "variacao": None, "itens": [], "dica": dica}
    anterior_mes = mes_menos(mes)
    anterior = por_mes.get(anterior_mes)
    itens = [linha[0] for linha in conn.execute(
        "SELECT item FROM desconformidade_mensal WHERE mes = ? AND situacao = 'NC' ORDER BY item", (mes,))]
    return {"valor": por_mes[mes]["nc"], "mes": mes, "avaliados": por_mes[mes]["avaliados"],
            "anterior": anterior["nc"] if anterior else None, "mes_anterior": anterior_mes,
            "variacao": _variacao(por_mes[mes]["nc"], anterior["nc"] if anterior else None), "itens": itens,
            "dica": dica}


def conformidade(conn: sqlite3.Connection, dominios: ConfigDominios, filtros: FiltrosGlobais, agora: datetime, *,
                 margem: float = MARGEM_PADRAO) -> dict:
    """O que a tela Conformidade mostra, para o período e o domínio dos filtros globais."""
    meses = meses_do_periodo(filtros, agora)
    gerais = {linha["mes"]: linha for linha in conn.execute("SELECT * FROM resiliencia_mes ORDER BY mes")}
    localizador = LocalizadorApis(conn)
    nomes = {d.id: d.nome for d in dominios.dominios} | {SEM_DOMINIO: NOME_SEM_DOMINIO}
    ordem = {d.id: i for i, d in enumerate(dominios.dominios)} | {SEM_DOMINIO: len(dominios.dominios)}
    por_mes: dict[str, list[tuple[sqlite3.Row, str, str | None]]] = {}
    for linha in conn.execute("SELECT * FROM resiliencia_api_mes ORDER BY mes, endpoint, metodo"):
        dominio, familia = localizador.localizar(linha["endpoint"])
        por_mes.setdefault(linha["mes"], []).append((linha, dominio, familia))

    def apis_do_mes(mes: str, dominio: str | None = filtros.dominio) -> list[sqlite3.Row]:
        return [linha for linha, d, _ in por_mes.get(mes, []) if dominio is None or d == dominio]

    def do_mes(mes: str) -> dict | None:
        """Os números do mês: os da visão geral sem domínio; os das APIs do domínio com ele."""
        geral = gerais.get(mes)
        if geral is None:
            return None
        if filtros.dominio is None:
            numeros = {campo: geral[campo] for campo in ("disponibilidade", "chamadas_validas", "tempo_resposta",
                                                         "volume", "apis_nc_disponibilidade", "apis_nc_tempo")}
            numeros["apis"] = len(apis_do_mes(mes))
        else:
            apis = apis_do_mes(mes)
            if not apis:
                return None
            numeros = _agregado(apis)
        return {"mes": mes, "safra": geral["safra"], "ate": geral["ate"], "publicada_em": geral["publicada_em"],
                "limiar_longo": geral["limiar_longo"], "limiar_diario": geral["limiar_diario"], **numeros}

    tendencia = []
    for mes in meses:
        numeros = do_mes(mes)
        tendencia.append(numeros or {"mes": mes, "safra": None, "disponibilidade": None, "tempo_resposta": None})
    competencia = next((t for t in reversed(tendencia) if t.get("safra")), None)
    anterior = do_mes(mes_menos(competencia["mes"])) if competencia else None
    longo = competencia["limiar_longo"] if competencia else LIMIAR_LONGO_PADRAO
    diario = competencia["limiar_diario"] if competencia else LIMIAR_DIARIO_PADRAO
    escopo = "do Dream Bank (visão geral do painel)" if filtros.dominio is None else \
        f"das APIs do domínio {nomes.get(filtros.dominio, filtros.dominio)}"
    conta_disp = "a disponibilidade " + (
        escopo if filtros.dominio is None else f"{escopo}, ponderada pelas chamadas válidas de cada API")
    conta_tempo = "o tempo de resposta pelo SLA " + (
        escopo if filtros.dominio is None else f"{escopo}, ponderado pelo volume de cada API")

    def indicador(campo: str, nc: str, meta: float, dica: str) -> dict:
        valor = competencia.get(campo) if competencia else None
        antes = anterior.get(campo) if anterior else None
        return {"valor": valor, "mes": competencia["mes"] if competencia else None,
                "safra": competencia["safra"] if competencia else None,
                "ate": competencia["ate"] if competencia else None,
                "anterior": antes, "mes_anterior": mes_menos(competencia["mes"]) if competencia else None,
                "variacao": _variacao(valor, antes), "meta": meta,
                "apis_nc": competencia.get(nc) if competencia else None,
                "apis": competencia.get("apis") if competencia else None, "dica": dica}

    indicadores = {
        "disponibilidade": indicador(
            "disponibilidade", "apis_nc_disponibilidade", longo,
            f'Painel "{PAINEL}", safra fechada ou prévia do mês: {conta_disp}. Meta: {longo:.1%} de disponibilidade '
            f"de longo prazo (e {diario:.0%} por dia); a API com um dia abaixo de qualquer um dos dois fica não "
            "conforme no item 2.1 II."),
        "tempo_resposta": indicador(
            "tempo_resposta", "apis_nc_tempo", META_TEMPO,
            f'Painel "{PAINEL}", safra fechada ou prévia do mês: {conta_tempo}. Meta: até 100% do SLA de cada API; a '
            "API com um dia acima de 120% do SLA fica não conforme no item 2.1 I."),
        "desconformidades": _desconformidades(conn, meses),
    }
    indicadores["disponibilidade"]["faixa"] = faixa_disponibilidade(indicadores["disponibilidade"]["valor"], longo,
                                                                    margem)
    indicadores["tempo_resposta"]["faixa"] = faixa_tempo(indicadores["tempo_resposta"]["valor"])

    por_dominio = []
    if competencia:
        agrupado: dict[str, list[sqlite3.Row]] = {}
        for linha, dominio, _ in por_mes.get(competencia["mes"], []):
            if filtros.dominio is None or dominio == filtros.dominio:
                agrupado.setdefault(dominio, []).append(linha)
        for dominio, apis in sorted(agrupado.items(), key=lambda par: ordem.get(par[0], 999)):
            numeros = _agregado(apis)
            por_dominio.append({"id": dominio, "nome": nomes.get(dominio, dominio), **numeros,
                                "faixa": faixa_disponibilidade(numeros["disponibilidade"], longo, margem),
                                "faixa_tempo": faixa_tempo(numeros["tempo_resposta"])})

    familias: dict[tuple[str, str], dict[str, list[sqlite3.Row]]] = {}
    for mes in meses:
        for linha, dominio, familia in por_mes.get(mes, []):
            if filtros.dominio is not None and dominio != filtros.dominio:
                continue
            rotulo = familia or api_da_rota(rota_canonica(linha["endpoint"])) or linha["endpoint"]
            familias.setdefault((dominio, rotulo), {}).setdefault(mes, []).append(linha)
    mapa = []
    for (dominio, familia), por_familia in sorted(familias.items(),
                                                  key=lambda par: (ordem.get(par[0][0], 999), par[0][1])):
        celulas = []
        for mes in meses:
            apis = por_familia.get(mes)
            if not apis:
                celulas.append({"mes": mes, "disponibilidade": None, "faixa": "sem"})
                continue
            valor = _media(apis, "disponibilidade", "chamadas_validas")
            limiar = gerais[mes]["limiar_longo"] if mes in gerais else longo
            celulas.append({"mes": mes, "disponibilidade": valor, "apis": len(apis),
                            "apis_nc": sum(a["nc_disponibilidade"] for a in apis),
                            "chamadas_validas": sum(a["chamadas_validas"] or 0 for a in apis),
                            "faixa": faixa_disponibilidade(valor, limiar, margem)})
        mapa.append({"familia": familia, "dominio": dominio, "dominio_nome": nomes.get(dominio, dominio),
                     "celulas": celulas})

    return {
        "meses": meses,
        "periodo": filtros.periodo,
        "dominio": filtros.dominio,
        "competencia": competencia["mes"] if competencia else None,
        "meta": {"disponibilidade": longo, "disponibilidade_diaria": diario, "margem": margem,
                 "tempo_resposta": META_TEMPO, "tempo_limite": LIMITE_TEMPO},
        "indicadores": indicadores,
        "tendencia": tendencia,
        "por_dominio": por_dominio,
        "mapa": {"meses": meses, "familias": mapa},
        "historico_desde": min(gerais) if gerais else None,
        "lido_em": max((g["lido_em"] for g in gerais.values()), default=None),
    }


def criar_router(abrir_conexao: Callable[[], sqlite3.Connection], dominios: ConfigDominios, *,
                 margem: float = MARGEM_PADRAO, relogio: Callable[[], datetime] | None = None) -> APIRouter:
    router = APIRouter()

    @router.get("/api/conformidade")
    def tela(periodo: str | None = None, dominio: str | None = None) -> dict:
        """A tela Conformidade (#57): respeita o período e o domínio dos filtros globais."""
        filtros = filtros_globais(dominios, periodo, dominio)
        agora = relogio() if relogio else datetime.now(UTC)
        conn = abrir_conexao()
        try:
            return conformidade(conn, dominios, filtros, agora, margem=margem)
        finally:
            conn.close()

    return router
