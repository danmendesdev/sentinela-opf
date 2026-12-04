"""Domínios e responsáveis das rotas (#55).

Dois eixos independentes para cada rota do Dream Bank no diretório:

- o **domínio** de produto (Contas, Operações de crédito...), com o **produto** dentro dele no padrão do Open Finance
  (Investimentos > Fundos de investimento; NULL sem produto que case, "Outros" na tela), o **macrogrupo** regulatório
  (dados públicos, dados do cliente...) e o **acesso** (pública, sem consentimento do cliente, ou do cliente), pela
  família de API, com os padrões de `config/dominios.yaml` (versionado: só nomes públicos de família);
- o **responsável**: o componente que atende a rota e, pelo catálogo interno (CMDB alimentado pelo ADX), a squad (o
  `owner` do componente), a BU e a hierarquia de N1 (topo) a N5 (gestor da squad). O componente vem, nesta ordem, de
  `responsaveis.rotas` da config local, do próprio catálogo interno (a rota do componente em produção bate com a do
  endpoint) e de `responsaveis.familias` da config local. Os nomes de componente são dado interno: ficam só na config
  local (`fontes.catalogo_interno.parametros.responsaveis`) e no banco.

O backoffice do Dream Bank é unificado: o mesmo componente atende todas as marcas. Por isso o mapa tem uma linha por
rota canônica (a partir de `/open-banking`), com as marcas que a publicam, e não uma por marca. O componente é a
chave que liga a rota às outras fontes internas (o `servico` do Dynatrace, o `item_configuracao` do ServiceNow).

O mapa fica materializado em `rota_dominio`, reconstruído inteiro no fim da coleta do diretório e do catálogo interno
(ligados por `coletores.ligar_mapa`), na subida do serviço, no `seed` e por `sentinela dominios`. O módulo lê as
tabelas por SQL e não importa nenhum domínio; dos coletores internos, só os utilitários de rota de `interno.base`.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from fnmatch import fnmatchcase

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.config import ACESSO_CLIENTE, ACESSO_PUBLICO, SEM_DOMINIO, Config, ConfigDominios
from sentinela.interno.base import api_da_rota, rota_canonica, rota_de

FONTE_CATALOGO = "catalogo_interno"
HIERARQUIA = ("bu", "n1", "n2", "n3", "n4", "n5")
ACESSOS = {ACESSO_PUBLICO: "Pública", ACESSO_CLIENTE: "Do cliente"}
ORIGENS = {"rota": "Pela rota", "catalogo": "Pelo catálogo", "familia": "Pela família", "nenhum": "Sem responsável"}
COLUNAS_MAPA = ("rota", "marcas", "api", "familia_api", "dominio", "produto", "macrogrupo", "acesso", "componente",
                "squad", *HIERARQUIA, "origem", "exemplo", "atualizado_em")


class Responsaveis(BaseModel):
    """`parametros.responsaveis` do catálogo interno, na config local: o componente de cada família (padrão fnmatch)
    e, como exceção dentro da família, de cada rota (sem host; aceita `*`)."""
    model_config = ConfigDict(extra="forbid")

    familias: dict[str, str] = Field(default_factory=dict)
    rotas: dict[str, str] = Field(default_factory=dict)

    def componentes(self) -> set[str]:
        return set(self.familias.values()) | set(self.rotas.values())


def responsaveis_da_config(config: Config) -> Responsaveis:
    fonte = config.fontes.get(FONTE_CATALOGO)
    return Responsaveis.model_validate((fonte.parametros.get("responsaveis") if fonte else None) or {})


# --- casamento de rotas e padrões -----------------------------------------------------------------------------------

def segmentos(rota: str) -> tuple[str | None, ...]:
    """Os segmentos da rota canônica; o parâmetro (`{accountId}`) vira None e casa com qualquer valor."""
    return tuple(None if (p.startswith("{") and p.endswith("}")) else p
                 for p in rota_canonica(rota_de(rota)).strip("/").split("/"))


def mesma_rota(a: tuple[str | None, ...], b: tuple[str | None, ...]) -> bool:
    return len(a) == len(b) and all(x is None or y is None or x == y for x, y in zip(a, b, strict=True))


def _especificidade(padrao: str) -> tuple[int, int]:
    """Sem `*` vem antes; entre os com `*`, o de mais caracteres fora dele."""
    return (0 if "*" in padrao else 1, len(padrao.replace("*", "")))


def componente_por_padrao(padroes: dict[str, str], valor: str, *, rota: bool) -> str | None:
    """O componente do padrão mais específico que casa com a rota canônica ou com a família."""
    casados = []
    for padrao, componente in padroes.items():
        alvo, chave = (rota_canonica(rota_de(padrao)), valor) if rota else (padrao.lower(), valor.lower())
        if fnmatchcase(chave, alvo):
            casados.append((_especificidade(alvo), padrao, componente))
    return max(casados)[2] if casados else None


def _mais_comum(valores: list[str | None]) -> str | None:
    contagem = Counter(v for v in valores if v)
    return min(contagem, key=lambda v: (-contagem[v], v)) if contagem else None


# --- mapa -----------------------------------------------------------------------------------------------------------

def _catalogo(conn: sqlite3.Connection) -> tuple[dict[str, list[tuple]], dict[str, dict], bool]:
    """(componentes em produção por API, ficha de cada componente, catálogo de exemplo)."""
    por_api: dict[str, list[tuple]] = {}
    linhas_por_componente: dict[str, list[sqlite3.Row]] = {}
    for c in conn.execute("SELECT * FROM interno_componente"):
        linhas_por_componente.setdefault(c["componente"], []).append(c)
        if c["producao"] and (api := api_da_rota(c["rota"])):
            por_api.setdefault(api, []).append((segmentos(c["rota"]), bool(c["marca"]), c["componente"]))
    fichas = {nome: {"squad": _mais_comum([linha["owner"] for linha in linhas]),
                     **{campo: _mais_comum([linha[campo] for linha in linhas]) for campo in HIERARQUIA}}
              for nome, linhas in linhas_por_componente.items()}
    leitura = conn.execute("SELECT exemplo FROM interno_leitura WHERE fonte_id = ? AND arquivo = 'componentes'",
                           (FONTE_CATALOGO,)).fetchone()
    return por_api, fichas, bool(leitura and leitura["exemplo"])


def _pelo_catalogo(por_api: dict[str, list[tuple]], api: str | None, alvo: tuple) -> str | None:
    """O componente em produção da mesma rota: primeiro os do backoffice (sem marca), depois os de uma marca só. Com
    mais de um (um componente por método), fica o de mais linhas, e no empate o primeiro em ordem alfabética."""
    candidatos = [(restrito, nome) for segs, restrito, nome in por_api.get(api or "", []) if mesma_rota(segs, alvo)]
    for restrito in (False, True):
        if escolhido := _mais_comum([nome for r, nome in candidatos if r == restrito]):
            return escolhido
    return None


def reconstruir_mapa(conn: sqlite3.Connection, dominios: ConfigDominios, responsaveis: Responsaveis,
                     agora: datetime) -> dict[str, int]:
    """Substitui `rota_dominio` inteira e devolve as contagens (rotas e uma por origem). Não faz commit."""
    por_api, fichas, catalogo_exemplo = _catalogo(conn)
    momento = para_iso(agora)
    marcas: dict[str, set[str]] = {}
    familias: dict[str, list[str | None]] = {}
    for e in conn.execute(
            "SELECT m.nome, e.url, e.familia_api FROM marca_endpoint e JOIN marca m ON m.id = e.marca_id "
            "WHERE m.eh_dream_bank = 1 AND m.listada = 1 AND e.url <> '' ORDER BY m.nome, e.url"):
        rota = rota_canonica(rota_de(e["url"]))
        marcas.setdefault(rota, set()).add(e["nome"])
        familias.setdefault(rota, []).append(e["familia_api"])
    linhas: list[tuple] = []
    for rota in sorted(marcas):
        familia = _mais_comum(familias[rota])
        componente, origem = componente_por_padrao(responsaveis.rotas, rota, rota=True), "rota"
        if componente is None:
            componente, origem = _pelo_catalogo(por_api, api_da_rota(rota), segmentos(rota)), "catalogo"
        if componente is None and familia:
            componente, origem = componente_por_padrao(responsaveis.familias, familia, rota=False), "familia"
        if componente is None:
            origem = "nenhum"
        ficha = fichas.get(componente or "", {})
        linhas.append((
            rota, json.dumps(sorted(marcas[rota]), ensure_ascii=False), api_da_rota(rota), familia,
            dominios.dominio_da_familia(familia), dominios.produto_da_familia(familia),
            dominios.macrogrupo_da_familia(familia),
            dominios.acesso_da_familia(familia), componente,
            ficha.get("squad"), *(ficha.get(campo) for campo in HIERARQUIA), origem,
            int(bool(ficha) and catalogo_exemplo), momento))
    conn.execute("DELETE FROM rota_dominio")
    conn.executemany(f"INSERT INTO rota_dominio ({', '.join(COLUNAS_MAPA)}) "
                     f"VALUES ({', '.join('?' * len(COLUNAS_MAPA))})", linhas)
    contagem = Counter(linha[COLUNAS_MAPA.index("origem")] for linha in linhas)
    return {"rotas": len(linhas), **{origem: contagem.get(origem, 0) for origem in ORIGENS}}


def ligador(dominios: ConfigDominios, responsaveis: Responsaveis) -> Callable[[sqlite3.Connection, datetime], None]:
    """O gancho que o diretório e o catálogo interno chamam no fim da coleta."""
    def reconstruir(conn: sqlite3.Connection, agora: datetime) -> None:
        reconstruir_mapa(conn, dominios, responsaveis, agora)
    return reconstruir


# --- consultas para as outras partes --------------------------------------------------------------------------------

def rotas_sem_responsavel(conn: sqlite3.Connection) -> tuple[int, int]:
    """(rotas sem responsável, rotas no mapa)."""
    linha = conn.execute("SELECT count(*) AS total, sum(origem = 'nenhum') AS sem FROM rota_dominio").fetchone()
    return linha["sem"] or 0, linha["total"]


def familias_sem_dominio(conn: sqlite3.Connection) -> list[str]:
    return [linha[0] for linha in conn.execute(
        "SELECT DISTINCT familia_api FROM rota_dominio WHERE dominio = ? AND familia_api IS NOT NULL "
        "ORDER BY familia_api", (SEM_DOMINIO,))]


def componentes_fora_do_catalogo(conn: sqlite3.Connection, responsaveis: Responsaveis) -> list[str]:
    """Os componentes citados na config local que o catálogo interno não tem."""
    conhecidos = {linha[0] for linha in conn.execute("SELECT DISTINCT componente FROM interno_componente")}
    return sorted(responsaveis.componentes() - conhecidos)


def dominio_da_rota(conn: sqlite3.Connection, rota: str) -> str | None:
    """O domínio de uma rota vinda de outra fonte (PCM, MQD, Dynatrace, incidentes): pela rota exata no mapa e,
    sem ela, pela API; None quando a rota não é do Open Finance ou a API não está no mapa."""
    canonica = rota_canonica(rota_de(rota))
    if linha := conn.execute("SELECT dominio FROM rota_dominio WHERE rota = ?", (canonica,)).fetchone():
        return linha["dominio"]
    api = api_da_rota(canonica)
    if api is None:
        return None
    return _mais_comum([linha["dominio"] for linha in conn.execute(
        "SELECT dominio FROM rota_dominio WHERE api = ?", (api,))])


# --- API e tela -----------------------------------------------------------------------------------------------------

def _resumo(linhas: list[sqlite3.Row], padroes: list[str] | None) -> dict:
    return {
        "padroes": padroes or [],
        "familias": sorted({linha["familia_api"] for linha in linhas if linha["familia_api"]}),
        "endpoints": len(linhas),
        "publicas": sum(1 for linha in linhas if linha["acesso"] == ACESSO_PUBLICO),
        "do_cliente": sum(1 for linha in linhas if linha["acesso"] == ACESSO_CLIENTE),
        "com_responsavel": sum(1 for linha in linhas if linha["origem"] != "nenhum"),
        "com_squad": sum(1 for linha in linhas if linha["squad"]),
        "squads": len({linha["squad"] for linha in linhas if linha["squad"]}),
        "exemplo": any(linha["exemplo"] for linha in linhas),
    }


def resumo_dominios(conn: sqlite3.Connection, dominios: ConfigDominios) -> dict:
    linhas = conn.execute("SELECT * FROM rota_dominio").fetchall()

    def produtos(dominio) -> list[dict]:
        """Os produtos do domínio, na ordem da config, e "Outros" com as rotas do domínio sem produto que case."""
        if not dominio.produtos:
            return []
        do_dominio = [x for x in linhas if x["dominio"] == dominio.id]
        saida = [{"id": p.id, "nome": p.nome, **_resumo([x for x in do_dominio if x["produto"] == p.id], p.familias)}
                 for p in dominio.produtos]
        if outros := [x for x in do_dominio if x["produto"] is None]:
            saida.append({"id": None, "nome": "Outros", **_resumo(outros, dominio.familias)})
        return saida

    def agrupar(agrupamentos, campo: str) -> list[dict]:
        saida = [{"id": a.id, "nome": a.nome, **_resumo([x for x in linhas if x[campo] == a.id], a.padroes()),
                  **({"produtos": produtos(a)} if campo == "dominio" else {})}
                 for a in agrupamentos]
        sem = [x for x in linhas if x[campo] == SEM_DOMINIO]
        if sem:
            saida.append({"id": SEM_DOMINIO, "nome": "Sem domínio" if campo == "dominio" else "Sem macrogrupo",
                          **_resumo(sem, None), **({"produtos": []} if campo == "dominio" else {})})
        return saida

    origens = Counter(linha["origem"] for linha in linhas)
    return {
        "dominios": agrupar(dominios.dominios, "dominio"),
        "macrogrupos": agrupar(dominios.macrogrupos, "macrogrupo"),
        "origens": [{"id": o, "texto": texto, "rotas": origens.get(o, 0)} for o, texto in ORIGENS.items()],
        "total": _resumo(linhas, None),
        "atualizado_em": max((linha["atualizado_em"] for linha in linhas), default=None),
    }


def rotas_do_dominio(conn: sqlite3.Connection, dominios: ConfigDominios, agrupamento_id: str) -> dict | None:
    """As rotas de um domínio ou de um produto (os ids não se repetem), com o nome do produto de cada uma; None para id
    inexistente."""
    if agrupamento_id == SEM_DOMINIO:
        dominio, produto, nome = None, None, "Sem domínio"
    elif local := dominios.localizar(agrupamento_id):
        dominio, produto = local
        nome = f"{dominio.nome} › {produto.nome}" if produto else dominio.nome
    else:
        return None
    produtos = {p.id: p.nome for p in dominio.produtos} if dominio else {}
    filtro, valores = ("produto = ?", (produto.id,)) if produto else ("dominio = ?", (agrupamento_id,))
    rotas = [{**dict(linha), "marcas": json.loads(linha["marcas"]), "origem_texto": ORIGENS[linha["origem"]],
              "acesso_texto": ACESSOS[linha["acesso"]],
              "produto_nome": produtos.get(linha["produto"], "Outros") if produtos else None}
             for linha in conn.execute(f"SELECT * FROM rota_dominio WHERE {filtro} ORDER BY familia_api, rota", valores)]
    for rota in rotas:
        rota.pop("atualizado_em", None)
    return {"id": agrupamento_id, "nome": nome, "dominio": dominio.id if dominio else SEM_DOMINIO,
            "produto": produto.id if produto else None, "com_produtos": bool(produtos) and not produto, "rotas": rotas}


def criar_router(abrir_conexao: Callable[[], sqlite3.Connection], dominios: ConfigDominios) -> APIRouter:
    router = APIRouter()

    @router.get("/api/dominios")
    def listar() -> dict:
        """Os domínios e os macrogrupos com os endpoints do Dream Bank e quantos têm responsável (#55)."""
        conn = abrir_conexao()
        try:
            return resumo_dominios(conn, dominios)
        finally:
            conn.close()

    @router.get("/api/dominios/{dominio_id}/rotas")
    def rotas(dominio_id: str) -> dict:
        """As rotas do domínio ou do produto, com as marcas que as publicam, a família, o produto e o responsável, com
        a origem dele (#55)."""
        conn = abrir_conexao()
        try:
            resposta = rotas_do_dominio(conn, dominios, dominio_id)
        finally:
            conn.close()
        if resposta is None:
            raise HTTPException(status_code=404, detail=f"Domínio inexistente: {dominio_id}.")
        return resposta

    return router
