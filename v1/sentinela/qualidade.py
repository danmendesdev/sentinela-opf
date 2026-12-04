"""Qualidade do dado (#58): a tela `#/qualidade`, com a PCM, o MQD, o IQD e o IQF, pelo período e pelo domínio dos
filtros globais (#56). Não coleta nada: lê o que a PCM, os logs do MQD e do FVP e o IQD já gravaram.

- **PCM** (`pcm_reporte_diario`): o percentual dos reportes esperados que chegaram até as 8h do dia seguinte (D+1) e
  em até 7 dias (D+7), por rota e dia. O indicador é o D+1 do período, ponderado pelos reportes esperados.
- **Falhas por campo** (incidentes do `mqd` e do `fvp`): o log do MQD traz o campo (`Field`), o erro e as
  ocorrências da semana; o do FVP, a verificação e a mensagem, de onde sai o campo citado. A falha sem campo (status
  inesperado, execução interrompida, chamado sem log) não é de dado e fica de fora. A categoria sai do texto do erro:
  consistência (um campo exigido por outro, valores que não batem), nulo crítico (campo obrigatório ausente ou nulo)
  e payload inválido (padrão, tipo ou campo fora do contrato).
- **IQD e IQF** (`iqd_mensal`, `iqd_familia`): o mês publicado mais recente até o fim do período. Com domínio, o IQD
  é o IQF das famílias dele, ponderado pelas requisições. A qualidade mínima é a fração das requisições sem erro no
  Motor de Qualidade de Dados.

O domínio de cada rota e família sai do mapa de domínios (#55): a rota da PCM e do log, que vêm sem o
`/open-banking`, ganham o prefixo para casar. O indicador sem dado fica de fora da lista, e nunca zerado.
"""
from __future__ import annotations

import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter

from sentinela.banco import para_iso
from sentinela.config import Config, ConfigDominios
from sentinela.interno.base import api_da_rota, rota_canonica
from sentinela.manual.conformidade import NOME_SEM_DOMINIO, SEM_DOMINIO, LocalizadorApis, mes_menos
from sentinela.portal import FiltrosGlobais, filtros_globais

FONTES_CAMPO = ("mqd", "fvp")
CATEGORIAS = {"nulo_critico": "Nulo crítico", "payload_invalido": "Payload inválido", "consistencia": "Consistência"}
SITUACOES = {"conforme": "Conforme", "em_atencao": "Em atenção", "nao_conforme": "Não conforme"}
REGRA_SITUACAO = (
    "Não conforme: a PCM do período abaixo da meta (D+1 ou D+7) ou uma falha de campo do MQD aberta. "
    "Em atenção: algum dia da PCM abaixo da meta, uma falha de campo do FVP aberta ou uma falha resolvida no período. "
    "Conforme: nenhum dos dois.")

_RE_METODO = re.compile(r"^[A-Z]+ (?=/)")
_RE_PARAMETRO = re.compile(r"\{[^}]*\}")
_RE_OCORRENCIAS = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d+) ocorrências?\b")
_RE_OBRIGATORIO = re.compile(r"^([A-Za-z_]\w*) is required\b")
_RE_CAMPO_FVP = re.compile(r"\b[Ff]ield '?([A-Za-z_][\w.\[\]]*)'?")


@dataclass(frozen=True)
class Metas:
    d1: float = 95.0    # % dos reportes da PCM até as 8h do dia seguinte
    d7: float = 99.0    # % dos reportes da PCM em até 7 dias
    iqd: float = 95.0   # IQD e IQF mínimos (de 0 a 100)


def metas_da_config(config: Config) -> Metas:
    """As metas das fontes `pcm` (`meta_d1`, `meta_d7`) e `iqd` (`meta`); sem elas, as padrão."""
    pcm = config.fontes.get("pcm")
    iqd = config.fontes.get("iqd")
    parametros_pcm = pcm.parametros if pcm else {}
    parametros_iqd = iqd.parametros if iqd else {}
    padrao = Metas()
    return Metas(d1=float(parametros_pcm.get("meta_d1", padrao.d1)), d7=float(parametros_pcm.get("meta_d7", padrao.d7)),
                 iqd=float(parametros_iqd.get("meta", padrao.iqd)))


# --- as falhas de campo -------------------------------------------------------------------------------------------------

def categoria_da_falha(erro: str) -> str | None:
    """A categoria do problema pelo texto do erro; None quando o erro não é de dado."""
    texto = erro.casefold()
    if "required when" in texto or "mismatch" in texto or "inconsisten" in texto:
        return "consistencia"
    if "is required" in texto or "given: null" in texto or "must not be null" in texto or "missing" in texto:
        return "nulo_critico"
    if any(trecho in texto for trecho in ("does not match", "doesn't match", "invalid", "not defined on the swagger",
                                          "enum", "format", "length")):
        return "payload_invalido"
    return None


def campo_e_erro(origem: str, tipo: str) -> tuple[str | None, str]:
    """O campo e o texto do erro de um incidente do MQD (`Field: Error`) ou do FVP (`verificação: mensagem`).

    No MQD, o `Field` é o caminho do objeto e o erro "X is required" nomeia o campo dentro dele. No FVP, o campo é o
    citado na mensagem ("Field 'x'", "The field x"); a mensagem sem campo devolve None."""
    antes, separador, depois = tipo.partition(": ")
    if origem == "mqd":
        campo, erro = (antes.strip(), depois.strip()) if separador else ("", tipo.strip())
        obrigatorio = _RE_OBRIGATORIO.match(erro)
        if obrigatorio:
            nome = obrigatorio.group(1)
            campo = campo if campo.split(".")[-1] == nome else ".".join(p for p in (campo, nome) if p)
        return campo or None, erro
    mensagem = depois.strip() if separador else tipo.strip()
    achado = _RE_CAMPO_FVP.search(mensagem)
    return (achado.group(1) if achado else None), mensagem


def ocorrencias(origem: str, descricao: str | None) -> int:
    """As ocorrências da falha: no MQD, as do relatório da semana ("1.234 ocorrências" na descrição que o próprio
    leitor do log escreve); no FVP, uma por incidente."""
    if origem == "mqd":
        achado = _RE_OCORRENCIAS.search(descricao or "")
        if achado:
            return int(achado.group(1).replace(".", ""))
    return 1


def caminho_open_banking(rota: str | None) -> str | None:
    """`GET /accounts/v2/accounts/{id}` vira `/open-banking/accounts/v2/accounts/{id}`; None se não é rota do Open
    Finance (o nome do teste do FVP, o endpoint não identificado)."""
    caminho = _RE_METODO.sub("", (rota or "").strip())
    if not caminho.startswith("/"):
        return None
    if api_da_rota(caminho) is None:
        caminho = "/open-banking" + caminho
    return rota_canonica(caminho) if api_da_rota(caminho) else None


def chave_da_rota(rota: str) -> str:
    """A chave que junta a mesma rota vinda da PCM (com o método) e do log (sem ele): o caminho, com os parâmetros
    sem nome."""
    caminho = caminho_open_banking(rota)
    return _RE_PARAMETRO.sub("{}", caminho) if caminho else rota.strip()


# --- a situação da rota --------------------------------------------------------------------------------------------------

def _pct(valor: float, casas: int = 1) -> str:
    return f"{valor:.{casas}f}%".replace(".", ",")


def situacao_rota(*, pcm_d1: float | None, pcm_d7: float | None, dias_abaixo: int, falhas_mqd_abertas: int,
                  falhas_fvp_abertas: int, falhas_resolvidas: int, metas: Metas) -> tuple[str, list[str]]:
    """A situação da rota no período e os motivos (vazio quando conforme). A regra está em `REGRA_SITUACAO`."""
    graves, atencao = [], []
    if pcm_d1 is not None and pcm_d1 < metas.d1:
        graves.append(f"PCM D+1 de {_pct(pcm_d1)}, abaixo da meta de {_pct(metas.d1, 0)}")
    if pcm_d7 is not None and pcm_d7 < metas.d7:
        graves.append(f"PCM D+7 de {_pct(pcm_d7)}, abaixo da meta de {_pct(metas.d7, 0)}")
    if falhas_mqd_abertas:
        graves.append(f"{falhas_mqd_abertas} {'falha' if falhas_mqd_abertas == 1 else 'falhas'} de campo do MQD "
                      f"{'aberta' if falhas_mqd_abertas == 1 else 'abertas'}")
    if graves:
        return "nao_conforme", graves
    if dias_abaixo:
        atencao.append(f"{dias_abaixo} {'dia' if dias_abaixo == 1 else 'dias'} da PCM abaixo da meta")
    if falhas_fvp_abertas:
        atencao.append(f"{falhas_fvp_abertas} {'falha' if falhas_fvp_abertas == 1 else 'falhas'} de campo do FVP "
                       f"{'aberta' if falhas_fvp_abertas == 1 else 'abertas'}")
    if falhas_resolvidas:
        atencao.append(f"{falhas_resolvidas} {'falha resolvida' if falhas_resolvidas == 1 else 'falhas resolvidas'} "
                       "no período")
    return ("em_atencao", atencao) if atencao else ("conforme", [])


# --- a tela --------------------------------------------------------------------------------------------------------------

def _variacao(atual: float | int | None, anterior: float | int | None) -> float | int | None:
    return None if atual is None or anterior is None else atual - anterior


def _faixa(valor: float | int | None, meta: float, sentido: str) -> str:
    if valor is None:
        return "sem"
    if sentido == "minimo":
        return "vermelho" if valor < meta else "verde"
    return "vermelho" if valor > meta else "verde"


class _Contexto:
    """O que as partes da tela dividem: o domínio de cada rota e família, os nomes e a ordem dos domínios."""

    def __init__(self, conn: sqlite3.Connection, dominios: ConfigDominios, filtros: FiltrosGlobais) -> None:
        self.filtros = filtros
        self.localizador = LocalizadorApis(conn)
        self.nomes = {d.id: d.nome for d in dominios.dominios} | {SEM_DOMINIO: NOME_SEM_DOMINIO}
        self.ordem = {d.id: i for i, d in enumerate(dominios.dominios)} | {SEM_DOMINIO: len(dominios.dominios)}
        por_familia: dict[str, list[str]] = {}
        for linha in conn.execute("SELECT familia_api, dominio FROM rota_dominio WHERE familia_api IS NOT NULL"):
            por_familia.setdefault(linha["familia_api"], []).append(linha["dominio"])
        self.dominio_familia = {f: Counter(ds).most_common(1)[0][0] for f, ds in por_familia.items()}

    def da_rota(self, rota: str) -> tuple[str, str | None]:
        caminho = caminho_open_banking(rota)
        return self.localizador.localizar(caminho) if caminho else (SEM_DOMINIO, None)

    def da_familia(self, familia: str) -> str:
        return self.dominio_familia.get(familia, SEM_DOMINIO)

    def no_filtro(self, dominio: str) -> bool:
        return self.filtros.dominio is None or dominio == self.filtros.dominio

    def nome(self, dominio: str) -> str:
        return self.nomes.get(dominio, dominio)


def _pcm(conn: sqlite3.Connection, ctx: _Contexto, de: str, ate: str, metas: Metas) -> dict[str, dict]:
    """Por rota (pela chave), a PCM dos dias de `de` a `ate` (inclusive): D+1 e D+7 ponderados pelos reportes
    esperados e os dias abaixo da meta."""
    rotas: dict[str, dict] = {}
    meta = {"d1": metas.d1, "d7": metas.d7}
    for linha in conn.execute(
            "SELECT indicador, data, rota, familia_api, esperados, no_prazo, percentual FROM pcm_reporte_diario "
            "WHERE data >= ? AND data <= ? ORDER BY data", (de, ate)):
        dominio, familia = ctx.da_rota(linha["rota"])
        if not ctx.no_filtro(dominio):
            continue
        rota = rotas.setdefault(chave_da_rota(linha["rota"]), {
            "rota": linha["rota"], "familia": familia or linha["familia_api"], "dominio": dominio,
            "d1": {"esperados": 0, "no_prazo": 0, "percentuais": [], "dias_abaixo": 0},
            "d7": {"esperados": 0, "no_prazo": 0, "percentuais": [], "dias_abaixo": 0}})
        conta = rota[linha["indicador"]]
        if linha["esperados"] and linha["no_prazo"] is not None:
            conta["esperados"] += linha["esperados"]
            conta["no_prazo"] += linha["no_prazo"]
        conta["percentuais"].append(linha["percentual"])
        conta["dias_abaixo"] += linha["percentual"] < meta[linha["indicador"]]
    return rotas


def _percentual_pcm(contas: list[dict]) -> float | None:
    """O percentual ponderado pelos reportes esperados; sem eles, a média dos percentuais do painel."""
    esperados = sum(c["esperados"] for c in contas)
    if esperados:
        return 100 * sum(c["no_prazo"] for c in contas) / esperados
    percentuais = [p for c in contas for p in c["percentuais"]]
    return sum(percentuais) / len(percentuais) if percentuais else None


def _falhas(conn: sqlite3.Connection, ctx: _Contexto, de: str, ate: str,
            origens_exemplo: Collection[str]) -> dict[tuple[str, str, str], dict]:
    """As falhas de campo ativas entre `de` e `ate` (ISO): ocorridas antes do fim e não resolvidas antes do começo,
    juntadas por rota, campo e categoria. A fonte em exemplo mostra o exemplo; a com coleta real, só o real."""
    falhas: dict[tuple[str, str, str], dict] = {}
    for linha in conn.execute(
            "SELECT origem, rota, tipo, descricao, familia_api, exemplo, resolvido_em, ultima_deteccao_em, "
            "COALESCE(ocorrido_em, detectado_em) AS desde FROM incidente "
            f"WHERE origem IN ({','.join('?' * len(FONTES_CAMPO))}) AND COALESCE(ocorrido_em, detectado_em) < ? "
            "AND (resolvido_em IS NULL OR resolvido_em >= ?)", (*FONTES_CAMPO, ate, de)):
        if linha["exemplo"] != (1 if linha["origem"] in origens_exemplo else 0):
            continue
        campo, erro = campo_e_erro(linha["origem"], linha["tipo"] or "")
        categoria = categoria_da_falha(erro)
        if campo is None or categoria is None:
            continue
        dominio, familia = ctx.da_rota(linha["rota"])
        if not ctx.no_filtro(dominio):
            continue
        chave = (chave_da_rota(linha["rota"]), campo, categoria)
        falha = falhas.setdefault(chave, {
            "rota": linha["rota"], "chave_rota": chave[0], "campo": campo, "categoria": categoria,
            "categoria_nome": CATEGORIAS[categoria], "erro": erro, "familia": familia or linha["familia_api"],
            "dominio": dominio, "dominio_nome": ctx.nome(dominio), "ocorrencias": 0, "incidentes": 0, "abertos": 0,
            "origens": set(), "origens_abertas": set(), "ultima_deteccao_em": None})
        falha["ocorrencias"] += ocorrencias(linha["origem"], linha["descricao"])
        falha["incidentes"] += 1
        falha["origens"].add(linha["origem"])
        if linha["resolvido_em"] is None:
            falha["abertos"] += 1
            falha["origens_abertas"].add(linha["origem"])
        falha["ultima_deteccao_em"] = max(filter(None, (falha["ultima_deteccao_em"], linha["ultima_deteccao_em"])),
                                          default=None)
    return falhas


def _tem_logs(conn: sqlite3.Connection, origens_exemplo: Collection[str]) -> bool:
    """Há o que contar nas falhas de campo: um log lido do MQD ou do FVP, ou um incidente visível deles."""
    marcas = ",".join("?" * len(FONTES_CAMPO))
    if conn.execute(f"SELECT 1 FROM leitura_log WHERE fonte_id IN ({marcas}) AND estado = 'lido' LIMIT 1",
                    FONTES_CAMPO).fetchone():
        return True
    return any(conn.execute("SELECT 1 FROM incidente WHERE origem = ? AND exemplo = ? LIMIT 1",
                            (origem, 1 if origem in origens_exemplo else 0)).fetchone() for origem in FONTES_CAMPO)


def _iqd(conn: sqlite3.Connection, ctx: _Contexto, ate_mes: str, metas: Metas) -> dict:
    """O IQD, a qualidade mínima e o IQF por família do mês publicado mais recente até `ate_mes`, e do anterior."""
    meses = [linha["mes"] for linha in conn.execute(
        "SELECT DISTINCT mes FROM iqd_familia WHERE mes <= ? UNION SELECT DISTINCT mes FROM iqd_mensal WHERE mes <= ? "
        "ORDER BY mes DESC", (ate_mes, ate_mes))]
    if not meses:
        return {"mes": None}

    def familias(mes: str) -> list[sqlite3.Row]:
        return [linha for linha in conn.execute("SELECT * FROM iqd_familia WHERE mes = ? ORDER BY familia", (mes,))
                if ctx.no_filtro(ctx.da_familia(linha["familia"]))]

    def numeros(mes: str) -> dict:
        linhas = familias(mes)
        requisicoes = sum(linha["requisicoes"] or 0 for linha in linhas)
        com_erro = sum(linha["requisicoes_com_erro"] or 0 for linha in linhas)
        if ctx.filtros.dominio is None:
            oficial = conn.execute("SELECT avg(iqd) FROM iqd_mensal WHERE mes = ?", (mes,)).fetchone()[0]
        elif requisicoes:
            oficial = sum(linha["iqf"] * (linha["requisicoes"] or 0) for linha in linhas) / requisicoes
        else:
            oficial = sum(linha["iqf"] for linha in linhas) / len(linhas) if linhas else None
        return {"iqd": oficial, "qualidade_minima": 100 * (1 - com_erro / requisicoes) if requisicoes else None,
                "requisicoes": requisicoes or None, "requisicoes_com_erro": com_erro if requisicoes else None,
                "familias": linhas}

    mes = meses[0]
    atual, anterior = numeros(mes), numeros(mes_menos(mes))
    antes = {linha["familia"]: linha["iqf"] for linha in anterior["familias"]}
    grupos: dict[str, list[dict]] = {}
    for linha in atual["familias"]:
        dominio = ctx.da_familia(linha["familia"])
        grupos.setdefault(dominio, []).append({
            "familia": linha["familia"], "iqf": linha["iqf"], "anterior": antes.get(linha["familia"]),
            "variacao": _variacao(linha["iqf"], antes.get(linha["familia"])), "conforme": bool(linha["conforme"]),
            "ir": linha["ir"], "ic": linha["ic"], "ia": linha["ia"], "requisicoes": linha["requisicoes"],
            "requisicoes_com_erro": linha["requisicoes_com_erro"], "tickets_abertos": linha["tickets_abertos"],
            "faixa": "verde" if linha["conforme"] else "vermelho"})
    return {"mes": mes, "mes_anterior": mes_menos(mes), "atual": atual, "anterior": anterior,
            "grupos": [{"dominio": d, "nome": ctx.nome(d), "familias": fs}
                       for d, fs in sorted(grupos.items(), key=lambda par: ctx.ordem.get(par[0], 999))]}


def qualidade(conn: sqlite3.Connection, dominios: ConfigDominios, filtros: FiltrosGlobais, agora: datetime, *,
              metas: Metas | None = None, origens_exemplo: Collection[str] = ()) -> dict:
    """O que a tela Qualidade do dado mostra, para o período e o domínio dos filtros globais."""
    metas = metas or Metas()
    ctx = _Contexto(conn, dominios, filtros)
    inicio = filtros.inicio(agora)
    anterior_de, anterior_ate = filtros.anterior(agora)
    dia = timedelta(days=1)
    comparacao = f"contra os {filtros.dias} dias anteriores"
    escopo = "do Dream Bank" if filtros.dominio is None else f"do domínio {ctx.nome(filtros.dominio)}"
    indicadores: list[dict] = []

    # PCM
    pcm = _pcm(conn, ctx, inicio.date().isoformat(), agora.date().isoformat(), metas)
    pcm_antes = _pcm(conn, ctx, anterior_de.date().isoformat(), (anterior_ate - dia).date().isoformat(), metas)
    if pcm:
        valor = _percentual_pcm([r["d1"] for r in pcm.values()])
        antes = _percentual_pcm([r["d1"] for r in pcm_antes.values()]) if pcm_antes else None
        d7 = _percentual_pcm([r["d7"] for r in pcm.values()])
        abaixo = sum(1 for r in pcm.values() if (v := _percentual_pcm([r["d1"]])) is not None and v < metas.d1)
        detalhes = [f"{len(pcm)} {'rota monitorada' if len(pcm) == 1 else 'rotas monitoradas'}, "
                    f"{abaixo} abaixo da meta"]
        if d7 is not None:
            detalhes.append(f"D+7: {_pct(d7)} (meta {_pct(metas.d7, 0)})")
        indicadores.append({
            "id": "pcm", "rotulo": "PCM: reportes no prazo", "valor": valor, "formato": "percentual",
            "meta": metas.d1, "sentido": "minimo", "anterior": antes, "variacao": _variacao(valor, antes),
            "comparacao": comparacao, "faixa": _faixa(valor, metas.d1, "minimo"), "detalhes": detalhes,
            "dica": (f"Plataforma de Coleta de Métricas, {escopo}: os reportes esperados que chegaram até as 8h do dia "
                     f"seguinte (D+1), no período, ponderados pelos reportes esperados de cada rota e dia. Meta: "
                     f"{_pct(metas.d1, 0)} em D+1 e {_pct(metas.d7, 0)} em D+7.")})

    # IQD e qualidade mínima
    iqd = _iqd(conn, ctx, agora.strftime("%Y-%m"), metas)
    if iqd["mes"] and iqd["atual"]["iqd"] is not None:
        valor, antes = iqd["atual"]["iqd"], iqd["anterior"]["iqd"]
        conta = ("o IQD publicado do conglomerado" if filtros.dominio is None
                 else f"o IQF das famílias do domínio {ctx.nome(filtros.dominio)}, ponderado pelas requisições")
        indicadores.append({
            "id": "iqd", "rotulo": "IQD do mês", "valor": valor, "formato": "indice", "meta": metas.iqd,
            "sentido": "minimo", "anterior": antes, "variacao": _variacao(valor, antes), "mes": iqd["mes"],
            "mes_anterior": iqd["mes_anterior"], "faixa": _faixa(valor, metas.iqd, "minimo"), "detalhes": [],
            "dica": (f"Motor de Qualidade de Dados, o mês publicado mais recente até o fim do período: {conta}. "
                     f"Meta: {_pct(metas.iqd, 0)}.")})
    if iqd["mes"] and iqd["atual"]["qualidade_minima"] is not None:
        valor, antes = iqd["atual"]["qualidade_minima"], iqd["anterior"]["qualidade_minima"]
        detalhes = [f"{iqd['atual']['requisicoes_com_erro']:,} de {iqd['atual']['requisicoes']:,} requisições "
                    "com erro".replace(",", ".")]
        if filtros.dominio is None:
            tickets = conn.execute("SELECT count(*) FROM iqd_ticket WHERE aberto = 1").fetchone()[0]
            detalhes.append(f"{tickets} {'ticket aberto' if tickets == 1 else 'tickets abertos'} do MQD")
        indicadores.append({
            "id": "qualidade_minima", "rotulo": "MQD: qualidade mínima", "valor": valor, "formato": "percentual",
            "meta": metas.iqd, "sentido": "minimo", "anterior": antes, "variacao": _variacao(valor, antes),
            "mes": iqd["mes"], "mes_anterior": iqd["mes_anterior"], "faixa": _faixa(valor, metas.iqd, "minimo"),
            "detalhes": detalhes,
            "dica": (f"Motor de Qualidade de Dados, {escopo}: as requisições sem erro de qualidade no mês, somadas "
                     f"as famílias. Meta: a mesma do IQD, {_pct(metas.iqd, 0)}.")})

    # falhas de campo
    falhas = _falhas(conn, ctx, para_iso(inicio), para_iso(agora), origens_exemplo)
    falhas_antes = _falhas(conn, ctx, para_iso(anterior_de), para_iso(anterior_ate), origens_exemplo)
    if _tem_logs(conn, origens_exemplo):
        for categoria, nome in CATEGORIAS.items():
            valor = sum(1 for f in falhas.values() if f["categoria"] == categoria)
            antes = sum(1 for f in falhas_antes.values() if f["categoria"] == categoria)
            abertas = sum(1 for f in falhas.values() if f["categoria"] == categoria and f["abertos"])
            indicadores.append({
                "id": categoria, "rotulo": f"MQD: {nome.lower()}", "valor": valor, "formato": "contagem", "meta": 0,
                "sentido": "maximo", "anterior": antes, "variacao": valor - antes, "comparacao": comparacao,
                "faixa": _faixa(valor, 0, "maximo"),
                "detalhes": [f"{abertas} {'aberta' if abertas == 1 else 'abertas'} hoje"],
                "dica": (f"Logs do MQD e do FVP, {escopo}: os campos com falha de {nome.lower()} ativa no período (uma "
                         "por rota e campo). Meta: nenhuma.")})

    # rotas monitoradas
    rotas: dict[str, dict] = {}
    for chave, r in pcm.items():
        rotas[chave] = {"rota": r["rota"], "familia": r["familia"], "dominio": r["dominio"],
                        "pcm_d1": _percentual_pcm([r["d1"]]), "pcm_d7": _percentual_pcm([r["d7"]]),
                        "dias_abaixo": r["d1"]["dias_abaixo"] + r["d7"]["dias_abaixo"]}
    for f in falhas.values():
        rotas.setdefault(f["chave_rota"], {"rota": f["rota"], "familia": f["familia"], "dominio": f["dominio"],
                                           "pcm_d1": None, "pcm_d7": None, "dias_abaixo": 0})
    linhas_rotas = []
    for chave, r in rotas.items():
        da_rota = [f for f in falhas.values() if f["chave_rota"] == chave]
        mqd = sum(1 for f in da_rota if "mqd" in f["origens_abertas"])
        fvp = sum(1 for f in da_rota if "fvp" in f["origens_abertas"])
        resolvidas = sum(1 for f in da_rota if not f["abertos"])
        situacao, motivos = situacao_rota(pcm_d1=r["pcm_d1"], pcm_d7=r["pcm_d7"], dias_abaixo=r["dias_abaixo"],
                                          falhas_mqd_abertas=mqd, falhas_fvp_abertas=fvp,
                                          falhas_resolvidas=resolvidas, metas=metas)
        linhas_rotas.append({**r, "dominio_nome": ctx.nome(r["dominio"]), "falhas": len(da_rota),
                             "falhas_mqd": mqd, "falhas_fvp": fvp, "situacao": situacao,
                             "situacao_nome": SITUACOES[situacao], "motivos": motivos})
    gravidade = {"nao_conforme": 0, "em_atencao": 1, "conforme": 2}
    linhas_rotas.sort(key=lambda r: (gravidade[r["situacao"]], ctx.ordem.get(r["dominio"], 999), r["rota"]))

    # campos com falha e incidência por domínio
    campos = sorted(({**{k: v for k, v in f.items() if k not in ("origens", "origens_abertas", "chave_rota")},
                      "origens": sorted(f["origens"])} for f in falhas.values()),
                    key=lambda f: (-f["abertos"], -f["ocorrencias"], f["rota"], f["campo"]))
    incidencia: dict[str, dict] = {}
    for f in falhas.values():
        linha = incidencia.setdefault(f["dominio"], {"dominio": f["dominio"], "nome": ctx.nome(f["dominio"]),
                                                     "total": 0, **{c: 0 for c in CATEGORIAS}})
        linha["total"] += 1
        linha[f["categoria"]] += 1

    return {
        "periodo": filtros.periodo,
        "dominio": filtros.dominio,
        "inicio": para_iso(inicio),
        "fim": para_iso(agora),
        "metas": {"d1": metas.d1, "d7": metas.d7, "iqd": metas.iqd},
        "indicadores": indicadores,
        "regra_situacao": REGRA_SITUACAO,
        "rotas": linhas_rotas,
        "campos": campos,
        "categorias": CATEGORIAS,
        "incidencia": sorted(incidencia.values(), key=lambda x: (-x["total"], ctx.ordem.get(x["dominio"], 999))),
        "iqf": {"mes": iqd["mes"], "mes_anterior": iqd.get("mes_anterior"), "grupos": iqd.get("grupos", [])},
        "pcm_ate": conn.execute("SELECT max(data) FROM pcm_reporte_diario").fetchone()[0],
    }


def criar_router(abrir_conexao: Callable[[], sqlite3.Connection], dominios: ConfigDominios, *, metas: Metas,
                 origens_exemplo: Callable[[sqlite3.Connection], Collection[str]],
                 relogio: Callable[[], datetime] | None = None) -> APIRouter:
    router = APIRouter()

    @router.get("/api/qualidade")
    def tela(periodo: str | None = None, dominio: str | None = None) -> dict:
        """A tela Qualidade do dado (#58): respeita o período e o domínio dos filtros globais."""
        filtros = filtros_globais(dominios, periodo, dominio)
        agora = relogio() if relogio else datetime.now(UTC)
        conn = abrir_conexao()
        try:
            return qualidade(conn, dominios, filtros, agora, metas=metas, origens_exemplo=origens_exemplo(conn))
        finally:
            conn.close()

    return router
