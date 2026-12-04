"""Painel do domínio (#63): o dia a dia de um domínio, de uma BU ou de uma squad, numa tela só (`#/dominio`).

Não é uma fonte nem grava nada, e não tem conta própria de qualidade, incidentes ou agenda: chama as funções das telas
de origem (`qualidade`, `visao_incidentes`, `agenda`) e recorta o que elas devolvem pelo escopo. O que só o painel
mostra (a disponibilidade e o p95 por rota, a situação da rota, a cobertura do contrato e os planos de ação) sai das
mesmas tabelas que as fontes gravaram.

- **Escopo:** o domínio, a BU ou a squad dos filtros globais. As rotas são as do mapa `rota_dominio` (#55) que casam com
  os três. Com só o domínio, a rota que não está no mapa mas cuja API é do domínio (o `LocalizadorApis`) também entra,
  como nas outras telas. Com BU ou squad, só as rotas do mapa, e a qualidade e a agenda, que não conhecem squad, ficam
  com os domínios dessas rotas. Sem nenhum dos três, a resposta traz só a lista dos domínios para escolher.
- **Abas:** visão do domínio, minhas rotas, qualidade do dado, demandas regulatórias, incidentes e planos de ação.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml
from fastapi import APIRouter

from sentinela.agenda import FUSO, ParametrosAgenda, agenda, entregas_abertas, leitura_interna, riscos_em_tratamento
from sentinela.banco import para_iso
from sentinela.config import Config, ConfigDominios, diretorio_dados
from sentinela.interno.base import api_da_rota
from sentinela.interno.fontes import coberto
from sentinela.manual.conformidade import LocalizadorApis
from sentinela.portal import FiltrosGlobais, filtros_globais
from sentinela.qualidade import Metas, caminho_open_banking, chave_da_rota, qualidade
from sentinela.visao_incidentes import ConfigClassificacao, visao_incidentes

META_DISPONIBILIDADE = 99.5        # %, a da fonte `dynatrace` quando a config não diz outra
PROXIMOS_EVENTOS = 6               # da agenda, na visão do domínio
CAMPOS_DE_IMPACTO = 10
INCIDENTES_LISTADOS = 10
MOTIVOS_DO_CONTRATO = 6

SITUACOES_ROTA = {"em_risco": "Em risco", "em_atencao": "Em atenção", "ok": "OK", "sem_medicao": "Sem medição"}
REGRA_SITUACAO_ROTA = {
    "em_risco": "Disponibilidade do período abaixo da meta, problema do Dynatrace aberto ou qualidade do dado não "
                "conforme (PCM abaixo da meta ou falha de campo do MQD aberta).",
    "em_atencao": "Algum dia com a disponibilidade abaixo da meta, qualidade do dado em atenção ou outra ocorrência "
                  "aberta na rota.",
    "ok": "Medida no período (Dynatrace, PCM ou logs) sem nenhum dos sinais acima.",
    "sem_medicao": "Sem Dynatrace, PCM ou log no período e sem ocorrência aberta: não dá para dizer.",
}
CATEGORIA_AUSENTE = "nulo_critico"   # as outras categorias de falha de campo contam como divergência
SITUACOES_PLANO = {"atrasada": "Atrasada", "pendente": "Pendente", "vencido": "Prazo vencido",
                   "no_prazo": "No prazo", "aceito": "Aceito", "sem_prazo": "Sem prazo"}


def meta_disponibilidade_da_config(config: Config) -> float:
    fonte = config.fontes.get("dynatrace")
    return float((fonte.parametros if fonte else {}).get("meta_disponibilidade", META_DISPONIBILIDADE))


def _plural(n: int, um: str, varios: str) -> str:
    return f"{n} {um if n == 1 else varios}"


def _numero_br(valor: float) -> str:
    return f"{valor:g}".replace(".", ",")


# --- o escopo ---------------------------------------------------------------------------------------------------------

@dataclass
class Escopo:
    filtros: FiltrosGlobais
    nomes: dict[str, str]
    rotas: dict[str, sqlite3.Row] = field(default_factory=dict)   # chave da rota → linha do mapa
    dominios: set[str] = field(default_factory=set)
    familias: set[str] = field(default_factory=set)
    apis: set[str] = field(default_factory=set)
    exemplo: bool = False      # o mapa das rotas do escopo veio do catálogo interno de exemplo

    @property
    def por_responsavel(self) -> bool:
        return self.filtros.bu is not None or self.filtros.squad is not None

    def contem(self, chave: str | None, dominio: str | None) -> bool:
        """A rota (pela chave) está no escopo: no mapa ou, com só o domínio, com a API do domínio."""
        if chave is not None and chave in self.rotas:
            return True
        return not self.por_responsavel and dominio is not None and dominio in self.dominios

    def titulo(self) -> str:
        partes = []
        if self.filtros.dominio:
            partes.append(self.nomes.get(self.filtros.dominio, self.filtros.dominio))
        if self.filtros.bu:
            partes.append(f"BU {self.filtros.bu}")
        if self.filtros.squad:
            partes.append(f"squad {self.filtros.squad}")
        return " · ".join(partes)


def escopo(conn: sqlite3.Connection, dominios: ConfigDominios, filtros: FiltrosGlobais) -> Escopo:
    esc = Escopo(filtros, {d.id: d.nome for d in dominios.dominios})
    condicoes, valores = [], []
    for coluna in ("dominio", "bu", "squad"):
        if getattr(filtros, coluna) is not None:
            condicoes.append(f"{coluna} = ?")
            valores.append(getattr(filtros, coluna))
    for linha in conn.execute(f"SELECT * FROM rota_dominio WHERE {' AND '.join(condicoes)} ORDER BY rota", valores):
        esc.rotas[chave_da_rota(linha["rota"])] = linha
        esc.dominios.add(linha["dominio"])
        if linha["familia_api"]:
            esc.familias.add(linha["familia_api"])
        if linha["api"]:
            esc.apis.add(linha["api"])
        esc.exemplo = esc.exemplo or bool(linha["exemplo"])
    if filtros.dominio:
        esc.dominios = {filtros.dominio}
    return esc


def lista_dominios(conn: sqlite3.Connection, dominios: ConfigDominios) -> list[dict]:
    """Os domínios da config, na ordem dela, com as rotas e as squads do mapa, para a escolha sem filtro."""
    contas = {linha["dominio"]: linha for linha in conn.execute(
        "SELECT dominio, count(*) AS rotas, count(DISTINCT squad) AS squads, max(exemplo) AS exemplo "
        "FROM rota_dominio GROUP BY dominio")}
    return [{"id": d.id, "nome": d.nome, "rotas": contas[d.id]["rotas"] if d.id in contas else 0,
             "squads": contas[d.id]["squads"] if d.id in contas else 0,
             "exemplo": bool(contas[d.id]["exemplo"]) if d.id in contas else False} for d in dominios.dominios]


# --- Dynatrace por rota -----------------------------------------------------------------------------------------------

def dynatrace_por_rota(conn: sqlite3.Connection, de: date, ate: date, meta: float,
                       origens_exemplo: Collection[str]) -> tuple[dict[str, dict], bool | None]:
    """Por chave de rota, as métricas do Dynatrace dos dias de `de` a `ate`: a disponibilidade e o p95 ponderados pelas
    requisições e os dias abaixo da meta; e se é exemplo (None sem as métricas, ou só com a massa e a fonte já real)."""
    exemplo = leitura_interna(conn, "dynatrace", "metricas", origens_exemplo)
    if exemplo is None:
        return {}, None
    rotas: dict[str, dict] = {}
    for linha in conn.execute("SELECT * FROM dynatrace_metrica WHERE dia >= ? AND dia <= ? ORDER BY dia",
                              (de.isoformat(), ate.isoformat())):
        caminho = caminho_open_banking(linha["rota"])
        if caminho is None:
            continue
        r = rotas.setdefault(chave_da_rota(caminho), {
            "rota": caminho, "requisicoes": 0, "erros": 0, "peso_disp": 0.0, "soma_disp": 0.0, "peso_p95": 0,
            "soma_p95": 0.0, "dias": 0, "dias_abaixo": 0})
        requisicoes = linha["requisicoes"] or 0
        disponibilidade = linha["disponibilidade"]
        if disponibilidade is None and requisicoes:
            disponibilidade = 100 * (1 - (linha["erros"] or 0) / requisicoes)
        r["requisicoes"] += requisicoes
        r["erros"] += linha["erros"] or 0
        r["dias"] += 1
        if disponibilidade is not None and requisicoes:
            r["peso_disp"] += requisicoes
            r["soma_disp"] += disponibilidade * requisicoes
            r["dias_abaixo"] += disponibilidade < meta
        if linha["latencia_p95_ms"] is not None and requisicoes:
            r["peso_p95"] += requisicoes
            r["soma_p95"] += linha["latencia_p95_ms"] * requisicoes
    for r in rotas.values():
        r["disponibilidade"] = r["soma_disp"] / r["peso_disp"] if r["peso_disp"] else None
        r["p95_ms"] = r["soma_p95"] / r["peso_p95"] if r["peso_p95"] else None
    return rotas, exemplo


def _ponderada(linhas: Sequence[dict], soma: str, peso: str) -> float | None:
    total = sum(r[peso] for r in linhas)
    return sum(r[soma] for r in linhas) / total if total else None


# --- ocorrências abertas por rota -------------------------------------------------------------------------------------

def chave_do_incidente(rota: str) -> str | None:
    """A chave da rota de um incidente; o Dynatrace põe o id do problema depois de " · "."""
    caminho = caminho_open_banking(rota.split(" · ")[0])
    return chave_da_rota(caminho) if caminho else None


def ocorrencias_abertas(conn: sqlite3.Connection, localizador: LocalizadorApis, esc: Escopo,
                        origens_exemplo: Collection[str]) -> list[dict]:
    """Os incidentes abertos do escopo: pela rota ou, sem rota do Open Finance, pela família. A fonte em exemplo mostra o
    exemplo; a com coleta real, só o real."""
    saida = []
    for linha in conn.execute("SELECT id, origem, rota, tipo, titulo, item, familia_api, exemplo FROM incidente "
                              "WHERE resolvido_em IS NULL"):
        if linha["exemplo"] != (1 if linha["origem"] in origens_exemplo else 0):
            continue
        chave = chave_do_incidente(linha["rota"] or "")
        if chave is not None:
            dominio = localizador.localizar(caminho_open_banking(linha["rota"].split(" · ")[0]))[0]
            if not esc.contem(chave, dominio):
                continue
        elif not (linha["familia_api"] and linha["familia_api"] in esc.familias):
            continue
        saida.append({**dict(linha), "chave": chave})
    return saida


# --- a situação da rota -----------------------------------------------------------------------------------------------

def situacao_da_rota(*, disponibilidade: float | None, dias_abaixo: int, meta: float, problema_dynatrace: bool,
                     qualidade_situacao: str | None, outras_ocorrencias: int, medida: bool) -> tuple[str, list[str]]:
    """(situação, motivos) pela `REGRA_SITUACAO_ROTA`."""
    risco, atencao = [], []
    if disponibilidade is not None and disponibilidade < meta:
        risco.append(f"disponibilidade de {_numero_br(round(disponibilidade, 2))}% no período, abaixo da meta de "
                     f"{_numero_br(meta)}%")
    if problema_dynatrace:
        risco.append("problema do Dynatrace aberto")
    if qualidade_situacao == "nao_conforme":
        risco.append("qualidade do dado não conforme")
    if not risco and dias_abaixo:
        atencao.append(f"{_plural(dias_abaixo, 'dia', 'dias')} com a disponibilidade abaixo da meta")
    if qualidade_situacao == "em_atencao":
        atencao.append("qualidade do dado em atenção")
    if outras_ocorrencias:
        atencao.append(_plural(outras_ocorrencias, "ocorrência aberta", "ocorrências abertas"))
    if risco:
        return "em_risco", risco + atencao
    if atencao:
        return "em_atencao", atencao
    return ("ok", []) if medida else ("sem_medicao", [])


def minhas_rotas(esc: Escopo, localizador: LocalizadorApis, dyn: dict[str, dict], qual: dict,
                 ocorrencias: list[dict], meta: float) -> list[dict]:
    """As rotas do escopo: as do mapa, mais as medidas no período pelo Dynatrace ou pela qualidade."""
    qual_rotas = {chave_da_rota(r["rota"]): r for r in qual["rotas"]}
    por_rota: dict[str, list[dict]] = defaultdict(list)
    for o in ocorrencias:
        if o["chave"]:
            por_rota[o["chave"]].append(o)
    chaves = dict.fromkeys(esc.rotas)
    for chave, r in dyn.items():
        if esc.contem(chave, localizador.localizar(r["rota"])[0]):
            chaves.setdefault(chave)
    for chave, r in qual_rotas.items():
        if esc.contem(chave, r["dominio"]):
            chaves.setdefault(chave)
    linhas = []
    for chave in chaves:
        mapa, d, q = esc.rotas.get(chave), dyn.get(chave), qual_rotas.get(chave)
        rota = mapa["rota"] if mapa else (d or q)["rota"]
        caminho = caminho_open_banking(rota) or rota
        dominio = mapa["dominio"] if mapa else localizador.localizar(caminho)[0]
        abertas = por_rota.get(chave, [])
        dynatrace = sum(1 for o in abertas if o["origem"] == "dynatrace")
        situacao, motivos = situacao_da_rota(
            disponibilidade=d["disponibilidade"] if d else None, dias_abaixo=d["dias_abaixo"] if d else 0, meta=meta,
            problema_dynatrace=bool(dynatrace), qualidade_situacao=q["situacao"] if q else None,
            outras_ocorrencias=len(abertas) - dynatrace, medida=bool(d and d["requisicoes"]) or q is not None)
        linhas.append({
            "rota": caminho, "api": api_da_rota(caminho), "familia": (mapa["familia_api"] if mapa else None)
            or (q["familia"] if q else None), "dominio": dominio, "dominio_nome": esc.nomes.get(dominio, dominio),
            "squad": mapa["squad"] if mapa else None, "componente": mapa["componente"] if mapa else None,
            "no_mapa": mapa is not None,
            "disponibilidade": d["disponibilidade"] if d else None, "p95_ms": d["p95_ms"] if d else None,
            "requisicoes": d["requisicoes"] if d else None, "dias_abaixo": d["dias_abaixo"] if d else 0,
            "qualidade": q["situacao"] if q else None, "qualidade_nome": q["situacao_nome"] if q else None,
            "pcm_d1": q["pcm_d1"] if q else None, "falhas": q["falhas"] if q else 0,
            "ocorrencias": len(abertas), "ocorrencias_por_origem": dict(sorted(
                {o["origem"]: sum(1 for x in abertas if x["origem"] == o["origem"]) for o in abertas}.items())),
            "situacao": situacao, "situacao_nome": SITUACOES_ROTA[situacao], "motivos": motivos})
    ordem = list(SITUACOES_ROTA)
    linhas.sort(key=lambda r: (ordem.index(r["situacao"]), -(r["ocorrencias"]), r["rota"]))
    return linhas


# --- o contrato -------------------------------------------------------------------------------------------------------

_CAMPOS_DO_CONTRATO: dict[tuple[str, str | None], set[str] | None] = {}


def _propriedades(caminho: Path) -> set[str] | None:
    """Os nomes das propriedades dos schemas do YAML (`components.schemas`, em qualquer profundidade)."""
    try:
        carregador = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        openapi = yaml.load(caminho.read_text(encoding="utf-8"), Loader=carregador)  # noqa: S506 (carregador seguro)
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    if not isinstance(openapi, dict):
        return None
    nomes: set[str] = set()
    pilha = list(((openapi.get("components") or {}).get("schemas") or {}).values())
    while pilha:
        no = pilha.pop()
        if isinstance(no, dict):
            propriedades = no.get("properties")
            if isinstance(propriedades, dict):
                nomes.update(str(nome) for nome in propriedades)
            pilha.extend(no.values())
        elif isinstance(no, list):
            pilha.extend(no)
    return nomes


def campos_do_contrato(dados: Path, arquivo: str | None, sha: str | None) -> set[str] | None:
    """Os campos do YAML do portal, em memória pelo arquivo e pelo hash (o YAML só muda com a coleta)."""
    if not arquivo:
        return None
    chave = (arquivo, sha)
    if chave not in _CAMPOS_DO_CONTRATO:
        _CAMPOS_DO_CONTRATO[chave] = _propriedades(dados / arquivo)
    return _CAMPOS_DO_CONTRATO[chave]


def contratos(conn: sqlite3.Connection, esc: Escopo, campos: list[dict], dados: Path,
              origens_exemplo: Collection[str]) -> tuple[list[dict], bool | None]:
    """Por API do escopo (o contrato na versão de referência do portal): os campos OK, ausentes e divergentes pelas
    falhas de campo do período, e a situação do cruzamento de contrato. E se o cruzamento é exemplo (None sem ele)."""
    por_api: dict[str, list[dict]] = defaultdict(list)
    for c in campos:
        api = api_da_rota(caminho_open_banking(c["rota"]) or "")
        if api:
            por_api[api].append(c)
    apis = sorted(esc.apis | set(por_api))
    cruzamento_exemplo = leitura_interna(conn, "cruzamento", "resultado", origens_exemplo)
    cruzados: dict[str, list[sqlite3.Row]] = defaultdict(list)
    if cruzamento_exemplo is not None:
        for linha in conn.execute("SELECT * FROM cruzamento_resultado WHERE verificacao = 'contrato_divergente'"):
            cruzados[linha["alvo"]].append(linha)
    saida = []
    for api in apis:
        portal = conn.execute("SELECT nome, versao, yaml_arquivo, yaml_sha256 FROM api_endpoint "
                              "WHERE caminho = ? AND publicado = 1", (api,)).fetchone()
        universo = campos_do_contrato(dados, portal["yaml_arquivo"], portal["yaml_sha256"]) if portal else None
        falhas = por_api.get(api, [])
        nome_de = {c["campo"]: c["campo"].rsplit(".", 1)[-1] for c in falhas}
        ausentes = {nome_de[c["campo"]] for c in falhas if c["categoria"] == CATEGORIA_AUSENTE}
        divergentes = {nome_de[c["campo"]] for c in falhas if c["categoria"] != CATEGORIA_AUSENTE} - ausentes
        resultado = cruzados.get(api, [])
        motivos = [m for linha in resultado for m in json.loads(linha["motivos"] or "[]")]
        saida.append({
            "api": api, "nome": portal["nome"] if portal else None, "versao": portal["versao"] if portal else None,
            "campos": len(universo) if universo is not None else None,
            "ok": len(universo - ausentes - divergentes) if universo is not None else None,
            "ausentes": len(ausentes), "divergentes": len(divergentes),
            "ocorrencias": sum(c["ocorrencias"] for c in falhas),
            "cruzamento": None if not resultado else "conforme" if all(r["conforme"] for r in resultado)
            else "nao_conforme", "motivos": motivos[:MOTIVOS_DO_CONTRATO]})
    saida.sort(key=lambda c: (-(c["ausentes"] + c["divergentes"]), c["cruzamento"] != "nao_conforme", c["api"]))
    return saida, cruzamento_exemplo


# --- planos de ação ---------------------------------------------------------------------------------------------------

def planos_de_acao(conn: sqlite3.Connection, parametros: ParametrosAgenda, hoje: date, agora: datetime,
                   itens_do_escopo: set[str], origens_exemplo: Collection[str], itens: Sequence[dict]) -> list[dict]:
    """As ações em aberto dos itens do Manual em que o escopo tem ocorrência aberta: as entregas dos planos de
    adequação, os riscos do Sentinela e os do Archer (o item ligado cobre os subitens)."""
    def do_escopo(item: str | None) -> bool:
        return item is not None and any(coberto(i, {item}) or coberto(item, {i}) for i in itens_do_escopo)

    progresso = {linha["chamado"]: (linha["concluidas"], linha["total"]) for linha in conn.execute(
        "SELECT chamado, sum(situacao = 'concluida') AS concluidas, count(*) AS total FROM plano_adequacao_entrega "
        "WHERE situacao <> 'cancelada' GROUP BY chamado")}
    acoes = []
    entregas, _, _ = entregas_abertas(conn)
    por_plano: dict[tuple[str, str | None], list[dict]] = defaultdict(list)
    for e in entregas:
        if do_escopo(e["item"]):
            por_plano[(e["chamado"], e["item"])].append(e)
    # uma linha por plano e item: as entregas em aberto dele, o prazo mais perto e o progresso do plano inteiro
    for (chamado, item), abertas in por_plano.items():
        primeira = abertas[0]
        atrasadas = sum(1 for e in abertas if e["situacao"] == "atrasada")
        situacao = "atrasada" if atrasadas else "pendente"
        concluidas, total = progresso.get(chamado, (0, 0))
        detalhe = _plural(len(abertas), "entrega em aberto", "entregas em aberto")
        if atrasadas:
            detalhe += f", {atrasadas} {'atrasada' if atrasadas == 1 else 'atrasadas'}"
        acoes.append({
            "fonte": "plano", "fonte_nome": "Plano de adequação", "referencia": f"Chamado {chamado}",
            "acao": primeira["item_texto"] + (f" ({primeira['categoria']})" if primeira["categoria"] else "")
            + f": {detalhe}", "item": item, "responsavel": None,
            "prazo": min((e["prazo"] for e in abertas if e["prazo"]), default=None), "situacao": situacao,
            "situacao_nome": SITUACOES_PLANO[situacao],
            "progresso": round(100 * concluidas / total) if total else None,
            "progresso_texto": f"{concluidas} de {_plural(total, 'entrega concluída', 'entregas concluídas')}"
            if total else None, "link": f"#/manual/{item}" if item else None, "exemplo": False})
    riscos, _ = riscos_em_tratamento(conn, parametros, hoje, agora, origens_exemplo, itens)
    archer = {linha["id"]: set(json.loads(linha["itens"] or "[]"))
              for linha in conn.execute("SELECT id, itens FROM archer_risco")} if any(
        r["fonte"] == "archer" for r in riscos) else {}
    for r in riscos:
        if r["fonte"] == "archer":
            ligados = archer.get(r["id"], set())
            if not any(coberto(i, ligados) for i in itens_do_escopo):
                continue
        elif not do_escopo(r["item"]):
            continue
        acoes.append({
            "fonte": r["fonte"], "fonte_nome": f"Risco do {r['fonte_nome']}", "referencia": r["referencia"],
            "acao": r["titulo"], "item": r["item"], "responsavel": r["responsavel"], "prazo": r["prazo"],
            "situacao": r["situacao"], "situacao_nome": r["status"], "progresso": None, "progresso_texto": None,
            "link": r["link"], "exemplo": r["exemplo"]})
    ordem = ["atrasada", "vencido", "pendente", "no_prazo", "aceito", "sem_prazo"]
    acoes.sort(key=lambda a: (ordem.index(a["situacao"]) if a["situacao"] in ordem else 9, a["prazo"] or "9999",
                              a["referencia"]))
    return acoes


# --- a tela -----------------------------------------------------------------------------------------------------------

def _indicador(id_: str, rotulo: str, valor, formato: str, detalhes: list[str], dica: str, *, faixa: str = "sem",
               exemplo: bool = False) -> dict:
    return {"id": id_, "rotulo": rotulo, "valor": valor, "formato": formato, "faixa": faixa,
            "detalhes": [d for d in detalhes if d], "dica": dica, "exemplo": exemplo}


def _iqf(qual: dict, esc: Escopo) -> tuple[list[dict], str | None]:
    """As famílias do IQF do escopo no mês publicado mais recente: as do domínio ou, com BU ou squad, as das rotas."""
    familias = [f for g in qual["iqf"]["grupos"] for f in g["familias"]
                if (f["familia"] in esc.familias if esc.por_responsavel else g["dominio"] in esc.dominios)]
    return familias, qual["iqf"]["mes"]


def painel_dominio(conn: sqlite3.Connection, dominios: ConfigDominios, classificacao: ConfigClassificacao,
                   metas: Metas | None, parametros: ParametrosAgenda, filtros: FiltrosGlobais, agora: datetime, *,
                   dados: Path, origens_exemplo: Collection[str] = (), itens: Sequence[dict] = (),
                   meta_disponibilidade: float = META_DISPONIBILIDADE) -> dict:
    metas = metas or Metas()
    hoje = agora.astimezone(FUSO).date()
    base = {"periodo": filtros.periodo, "dominio": filtros.dominio, "bu": filtros.bu, "squad": filtros.squad,
            "hoje": hoje.isoformat()}
    if not (filtros.dominio or filtros.bu or filtros.squad):
        return {**base, "escopo": None, "dominios": lista_dominios(conn, dominios)}

    esc = escopo(conn, dominios, filtros)
    localizador = LocalizadorApis(conn)
    unico = filtros.dominio or (next(iter(esc.dominios)) if len(esc.dominios) == 1 else None)
    por_dominio = FiltrosGlobais(filtros.periodo, unico)
    qual = qualidade(conn, dominios, por_dominio, agora, metas=metas, origens_exemplo=origens_exemplo)
    inc = visao_incidentes(conn, dominios, classificacao, filtros, agora, origens_exemplo=origens_exemplo)
    ag = agenda(conn, dominios, parametros, por_dominio, agora, origens_exemplo=origens_exemplo, itens=itens)
    if esc.por_responsavel and not esc.dominios:
        qual = {**qual, "rotas": [], "campos": [], "iqf": {**qual["iqf"], "grupos": []}}
        ag = {**ag, "demandas": [], "linha_do_tempo": []}

    dyn, dyn_exemplo = dynatrace_por_rota(conn, hoje - timedelta(days=filtros.dias - 1), hoje, meta_disponibilidade,
                                          origens_exemplo)
    ocorrencias = ocorrencias_abertas(conn, localizador, esc, origens_exemplo)
    rotas = minhas_rotas(esc, localizador, dyn, qual, ocorrencias, meta_disponibilidade)
    campos = [c for c in qual["campos"] if esc.contem(chave_da_rota(c["rota"]), c["dominio"])]
    lista_contratos, cruzamento_exemplo = contratos(conn, esc, campos, dados, origens_exemplo)
    familias_iqf, mes_iqf = _iqf(qual, esc)
    demandas = [d for d in ag["demandas"] if d["dominio"] in esc.dominios]
    eventos = [e for e in ag["linha_do_tempo"] if e["dominio"] in esc.dominios
               and e["data"] and e["data"] >= hoje.isoformat()]
    itens_do_escopo = {o["item"] for o in ocorrencias if o["item"]}
    acoes = planos_de_acao(conn, parametros, hoje, agora, itens_do_escopo, origens_exemplo, itens)

    # indicadores da visão do domínio
    medidas = [dyn[chave_da_rota(r["rota"])] for r in rotas if chave_da_rota(r["rota"]) in dyn]
    disponibilidade = _ponderada(medidas, "soma_disp", "peso_disp")
    p95 = _ponderada(medidas, "soma_p95", "peso_p95")
    abaixo = sum(1 for r in rotas if r["disponibilidade"] is not None and r["disponibilidade"] < meta_disponibilidade)
    pior = max((r for r in rotas if r["p95_ms"] is not None), key=lambda r: r["p95_ms"], default=None)
    requisicoes_iqf = sum(f["requisicoes"] or 0 for f in familias_iqf)
    iqf = (sum(f["iqf"] * (f["requisicoes"] or 0) for f in familias_iqf) / requisicoes_iqf if requisicoes_iqf
           else sum(f["iqf"] for f in familias_iqf) / len(familias_iqf) if familias_iqf else None)
    contagem = {s: sum(1 for r in rotas if r["situacao"] == s) for s in SITUACOES_ROTA}
    campos_total = sum(c["campos"] or 0 for c in lista_contratos)
    ok = sum(c["ok"] or 0 for c in lista_contratos)
    ausentes = sum(c["ausentes"] for c in lista_contratos)
    divergentes = sum(c["divergentes"] for c in lista_contratos)
    periodo = f"nos últimos {filtros.dias} dias"
    indicadores = [
        _indicador("disponibilidade", "Disponibilidade", disponibilidade, "percentual", [
            f"Meta: {_numero_br(meta_disponibilidade)}%",
            _plural(abaixo, "rota abaixo da meta", "rotas abaixo da meta") if medidas else None,
            f"{_plural(len(medidas), 'rota medida', 'rotas medidas')} {periodo}" if medidas else
            "Sem métricas do Dynatrace no período"],
            "Dynatrace: a disponibilidade das rotas do escopo no período, ponderada pelas requisições.",
            faixa="sem" if disponibilidade is None else "verde" if disponibilidade >= meta_disponibilidade
            else "vermelho", exemplo=bool(dyn_exemplo) and bool(medidas)),
        _indicador("latencia", "Latência p95", p95, "ms", [
            f"Maior: {round(pior['p95_ms'])} ms em {pior['rota']}" if pior else None,
            "Média dos p95 diários, ponderada pelas requisições" if p95 is not None else
            "Sem métricas do Dynatrace no período"],
            "Dynatrace: o p95 diário de cada rota, na média ponderada pelas requisições. O Sentinela não tem meta de "
            "latência por rota.", exemplo=bool(dyn_exemplo) and bool(medidas)),
        _indicador("completude", "Completude (IQF)", iqf, "indice", [
            f"Meta: {_numero_br(metas.iqd)}", f"{_plural(len(familias_iqf), 'família', 'famílias')} em "
            f"{mes_iqf[5:]}/{mes_iqf[:4]}"
            if familias_iqf and mes_iqf else "Sem IQF publicado das famílias do escopo",
            _plural(n, "família abaixo da meta", "famílias abaixo da meta")
            if (n := sum(1 for f in familias_iqf if not f["conforme"])) else None],
            "Motor de Qualidade de Dados: o IQF das famílias do escopo no mês publicado mais recente, ponderado pelas "
            "requisições.", faixa="sem" if iqf is None else "verde" if iqf >= metas.iqd else "vermelho"),
        _indicador("rotas_em_risco", "Rotas em risco", contagem["em_risco"] if rotas else None, "contagem", [
            f"{contagem['em_atencao']} em atenção · {contagem['ok']} OK",
            _plural(contagem["sem_medicao"], "rota sem medição", "rotas sem medição") if contagem["sem_medicao"]
            else None, f"de {_plural(len(rotas), 'rota', 'rotas')}" if rotas else "Nenhuma rota no escopo"],
            "A situação de cada rota pela regra da aba Minhas rotas.",
            faixa="sem" if not rotas else "vermelho" if contagem["em_risco"] else "amarelo" if contagem["em_atencao"]
            else "verde", exemplo=bool(dyn_exemplo) and bool(medidas) or esc.exemplo and esc.por_responsavel),
    ]
    return {
        **base,
        "escopo": {"titulo": esc.titulo(), "dominios": [{"id": d, "nome": esc.nomes.get(d, d)}
                                                         for d in sorted(esc.dominios)],
                   "rotas_no_mapa": len(esc.rotas), "familias": sorted(esc.familias), "exemplo": esc.exemplo,
                   "por_responsavel": esc.por_responsavel},
        "inicio": para_iso(filtros.inicio(agora)), "fim": para_iso(agora),
        "meta_disponibilidade": meta_disponibilidade,
        "meta_disponibilidade_texto": f"{_numero_br(meta_disponibilidade)}%",
        "indicadores": indicadores,
        "contrato": {"campos": campos_total, "ok": ok, "ausentes": ausentes, "divergentes": divergentes,
                     "contratos": len(lista_contratos)},
        "proximos_eventos": eventos[:PROXIMOS_EVENTOS],
        "rotas": rotas,
        "regra_situacao": REGRA_SITUACAO_ROTA,
        "qualidade": {"contratos": lista_contratos, "campos": campos[:CAMPOS_DE_IMPACTO],
                      "campos_total": len(campos), "iqf": familias_iqf, "mes_iqf": mes_iqf,
                      "indicadores": [i for i in qual["indicadores"] if not esc.por_responsavel]},
        "demandas": demandas,
        "status_demanda": ag["status_demanda"],
        "incidentes": {"indicadores": inc["indicadores"], "principais": inc["principais"][:INCIDENTES_LISTADOS],
                       "total_abertos": inc["total_abertos"], "abertos_por_classe": inc["abertos_por_classe"],
                       "classes": inc["classes"]},
        "planos": acoes,
        "itens_do_escopo": sorted(itens_do_escopo),
        "fontes": {"dynatrace": None if dyn_exemplo is None else "exemplo" if dyn_exemplo else "real",
                   "cruzamento": None if cruzamento_exemplo is None else "exemplo" if cruzamento_exemplo else "real",
                   "mapa": "exemplo" if esc.exemplo else "real" if esc.rotas else None},
    }


def criar_router(abrir_conexao: Callable[[], sqlite3.Connection], dominios: ConfigDominios,
                 classificacao: ConfigClassificacao, metas: Metas | None, parametros: ParametrosAgenda, *,
                 meta_disponibilidade: float = META_DISPONIBILIDADE,
                 origens_exemplo: Callable[[sqlite3.Connection], Collection[str]] = lambda conn: (),
                 itens_manual: Callable[[sqlite3.Connection], Sequence[dict]] = lambda conn: (),
                 dados: Callable[[], Path] = diretorio_dados,
                 relogio: Callable[[], datetime] = lambda: datetime.now(FUSO)) -> APIRouter:
    router = APIRouter()

    @router.get("/api/painel-dominio")
    def consultar(periodo: str | None = None, dominio: str | None = None, bu: str | None = None,
                  squad: str | None = None) -> dict:
        """O painel do domínio (#63): o domínio, a BU ou a squad dos filtros; sem nenhum, a lista dos domínios."""
        filtros = filtros_globais(dominios, periodo, dominio, bu, squad)
        conn = abrir_conexao()
        try:
            return painel_dominio(conn, dominios, classificacao, metas, parametros, filtros, relogio(), dados=dados(),
                                  origens_exemplo=origens_exemplo(conn), itens=itens_manual(conn),
                                  meta_disponibilidade=meta_disponibilidade)
        finally:
            conn.close()

    return router
