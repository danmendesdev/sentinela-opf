"""O cruzamento das fontes internas com as públicas (#20): a fonte `cruzamento`, sem rede, no grupo `interno`,
depois do catálogo interno, do Dynatrace, do ServiceNow e do Archer.

Três verificações, cada uma com um retrato no `cruzamento_resultado` (conforme ou não, com os motivos):

O backoffice é unificado (#55): o componente sem marca atende todas as marcas e é verificado uma vez só, pelo
"backoffice unificado" (sem marca no resultado); o componente com marca vale só para ela.

- `versao_atras_do_marco` (item 2.2 I), por marca do Dream Bank (ou o backoffice) × família: a maior versão em produção no catálogo
  interno contra os marcos vencidos da família nos informes. Os marcos extraídos têm ruído (candidatas, versões de
  outra API da mesma família, convivência), então só contam os da mesma versão major da produção, sem `-rc`; o marco
  que diz que uma versão deixa de ser aceita (ou será removida, ou encerra a convivência) proíbe aquela versão e as
  anteriores. A mudança do ServiceNow que subiu a versão entra na descrição.
- `endpoint_ausente_na_marca` (item 2.2 I), por marca × API (`/open-banking/<api>/v<n>`): declarada no diretório
  sem estar em produção (nem para a marca nem no backoffice); em produção só para a marca sem estar declarada por
  ela; obrigatória pelo perfil da marca sem estar declarada; e, por API do backoffice, em produção sem nenhuma marca
  que a declare.
- `contrato_divergente` (item 2.2 II), por marca (ou o backoffice) × API: a versão em produção diferente da do catálogo do portal; os
  caminhos do YAML do portal que faltam no OpenAPI exposto (ou, sem ele, nas rotas dos componentes); e os campos
  obrigatórios pelo schema do portal que o OpenAPI exposto não exige.

Cada não conformidade vira incidente do item. A aderência do cruzamento é conformes ÷ verificados. Com os dados
internos reais (sem `_exemplo`), as fontes públicas passam a ter aderência calculada pelo cruzamento: os informes pela
primeira verificação, o diretório pela segunda e o catálogo OpenAPI pela terceira (`aderencia_cruzada`).
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.interno.base import (
    GRUPO,
    MARCADOR_EXEMPLO,
    PASTA_INTERNO,
    TODAS_AS_MARCAS,
    api_da_rota,
    rota_canonica,
    rota_de,
    versao_tupla,
)
from sentinela.interno.fontes import familias_por_api
from sentinela.nucleo import Deteccao

FONTE_CRUZAMENTO = "cruzamento"
FONTES_INTERNAS = ("catalogo_interno", "dynatrace", "servicenow", "archer")
VERIFICACOES = {
    "versao_atras_do_marco": {"rotulo": "Versão atrás do marco", "item": "2.2 I", "fonte_publica": "informes"},
    "endpoint_ausente_na_marca": {"rotulo": "API ausente na marca", "item": "2.2 I", "fonte_publica": "diretorio"},
    "contrato_divergente": {"rotulo": "Contrato divergente", "item": "2.2 II",
                            "fonte_publica": "catalogo_openapi"},
}
RE_PROIBE = re.compile(r"deixar[áa] de ser aceit|deixa de ser aceit|remo[çc][ãa]o|remover|convivência.{0,80}"
                       r"encerrad|encerrad.{0,80}convivência", re.IGNORECASE)
MOTIVOS_LISTADOS = 6
METODOS_HTTP = ("get", "post", "put", "patch", "delete")


class ParametrosCruzamento(BaseModel):
    model_config = ConfigDict(extra="forbid")

    familias_ignoradas: list[str] = Field(default_factory=lambda: ["discovery", "admin"])  # sem dado por marca


@dataclass
class Resultado:
    verificacao: str
    chave: str
    marca: str | None
    alvo: str
    motivos: list[str] = field(default_factory=list)
    prazo: str | None = None

    @property
    def conforme(self) -> bool:
        return not self.motivos


def _dia_br(iso: str | None) -> str:
    d = (iso or "")[:10]
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if len(d) == 10 else "—"


def _texto_versao(v: tuple[int, int, int]) -> str:
    return ".".join(str(p) for p in v)


# --- leitura das bases ---------------------------------------------------------------------------------------------

def componentes_em_producao(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Os de uma marca do diretório e os do backoffice (sem marca), estes só com alguma marca do Dream Bank no
    diretório para cruzar; o de marca sem par fica de fora."""
    return conn.execute("SELECT * FROM interno_componente WHERE producao = 1 AND (marca_id IS NOT NULL OR "
                        "(marca IS NULL AND EXISTS (SELECT 1 FROM marca WHERE eh_dream_bank = 1)))").fetchall()


def _chave(marca_id: str | None, alvo: str) -> str:
    return f"{marca_id}|{alvo}" if marca_id else alvo


def _sujeito(nomes: dict[str, str], marca_id: str | None) -> str:
    return nomes.get(marca_id, marca_id) if marca_id else "O backoffice unificado"


def _nome_marca(nomes: dict[str, str], marca_id: str | None) -> str:
    return nomes.get(marca_id, marca_id) if marca_id else TODAS_AS_MARCAS


def _nome_das_marcas(conn: sqlite3.Connection) -> dict[str, str]:
    return {linha["id"]: linha["nome"] for linha in conn.execute("SELECT id, nome FROM marca WHERE eh_dream_bank = 1")}


def _marcos_vencidos(conn: sqlite3.Connection, hoje: str) -> dict[str, list[sqlite3.Row]]:
    marcos: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for m in conn.execute(
            "SELECT * FROM marco_regulatorio WHERE status IN ('extraido', 'confirmado') AND familia_api IS NOT NULL "
            "AND versao_exigida IS NOT NULL AND prazo IS NOT NULL AND prazo <= ? ORDER BY prazo", (hoje,)):
        if "-" not in m["versao_exigida"] and versao_tupla(m["versao_exigida"]) is not None:
            marcos[m["familia_api"]].append(m)
    return marcos


def _mudanca_da_versao(conn: sqlite3.Connection, componentes: list[sqlite3.Row], versao: str) -> str | None:
    nomes = {c["componente"] for c in componentes} | {c["sistema"] for c in componentes if c["sistema"]}
    for m in conn.execute("SELECT * FROM servicenow_mudanca WHERE versao = ? ORDER BY implantado_em DESC", (versao,)):
        if m["item_configuracao"] in nomes:
            quando = f" em {_dia_br(m['implantado_em'])}" if m["implantado_em"] else ""
            return f"mudança {m['numero']} ({m['estado']}{quando})"
    return None


# --- verificações --------------------------------------------------------------------------------------------------

def verificar_versoes(conn: sqlite3.Connection, hoje: str, ignoradas: set[str]) -> list[Resultado]:
    por_marca_familia: dict[tuple[str, str], list[sqlite3.Row]] = defaultdict(list)
    for c in componentes_em_producao(conn):
        if c["familia_api"] and c["familia_api"] not in ignoradas and versao_tupla(c["versao"]):
            por_marca_familia[(c["marca_id"] or "", c["familia_api"])].append(c)
    marcos = _marcos_vencidos(conn, hoje)
    nomes = _nome_das_marcas(conn)
    resultados = []
    for (marca, familia), componentes in sorted(por_marca_familia.items()):
        marca_id = marca or None
        maior = max(versao_tupla(c["versao"]) for c in componentes)
        exigida: tuple[tuple[int, int, int], sqlite3.Row] | None = None
        proibida: tuple[tuple[int, int, int], sqlite3.Row] | None = None
        for m in marcos.get(familia, []):
            v = versao_tupla(m["versao_exigida"])
            if v[0] != maior[0]:
                continue
            if RE_PROIBE.search(m["descricao"]):
                if proibida is None or v >= proibida[0]:
                    proibida = (v, m)
            elif exigida is None or v >= exigida[0]:
                exigida = (v, m)
        resultado = Resultado("versao_atras_do_marco", _chave(marca_id, familia), marca_id, familia)
        mudanca = _mudanca_da_versao(conn, componentes, _texto_versao(maior))
        sufixo = f"; a {_texto_versao(maior)} subiu pela {mudanca}" if mudanca else ""
        if exigida is not None and maior < exigida[0]:
            resultado.motivos.append(f"{_sujeito(nomes, marca_id)} tem a {familia} em {_texto_versao(maior)} em "
                                     f"produção, e o marco de {_dia_br(exigida[1]['prazo'])} exige a "
                                     f"{_texto_versao(exigida[0])}{sufixo}")
            resultado.prazo = exigida[1]["prazo"]
        if proibida is not None and maior <= proibida[0]:
            resultado.motivos.append(f"{_sujeito(nomes, marca_id)} tem a {familia} em {_texto_versao(maior)} em "
                                     f"produção, e a {_texto_versao(proibida[0])} deixou de valer em "
                                     f"{_dia_br(proibida[1]['prazo'])}{sufixo}")
            resultado.prazo = resultado.prazo or proibida[1]["prazo"]
        resultados.append(resultado)
    return resultados


def verificar_apis(conn: sqlite3.Connection, ignoradas: set[str]) -> list[Resultado]:
    """Marca × API: o que o diretório declara contra o que está em produção (para a marca ou no backoffice), o perfil
    contra o diretório e, por API do backoffice, se alguma marca a declara."""
    familias = familias_por_api(conn)
    declaradas: dict[str, set[str]] = defaultdict(set)
    for e in conn.execute("SELECT me.marca_id, me.url FROM marca_endpoint me JOIN marca m ON m.id = me.marca_id "
                          "WHERE m.eh_dream_bank = 1 AND me.url <> ''"):
        if api := api_da_rota(rota_de(e["url"])):
            declaradas[e["marca_id"]].add(api)
    da_marca: dict[str, set[str]] = defaultdict(set)
    backoffice: set[str] = set()
    for c in componentes_em_producao(conn):
        if c["api"]:
            (da_marca[c["marca_id"]] if c["marca_id"] else backoffice).add(c["api"])
    obrigatorias: dict[str, set[str]] = defaultdict(set)
    for p in conn.execute("SELECT marca_id, familia_api FROM perfil_obrigatoriedade "
                          "WHERE obrigatoriedade = 'obrigatoria'"):
        obrigatorias[p["marca_id"]].add(p["familia_api"])
    nomes = _nome_das_marcas(conn)
    resultados = []
    for marca_id in sorted(set(da_marca) | set(obrigatorias) | (set(declaradas) if backoffice else set())):
        nome = nomes.get(marca_id, marca_id)
        em_producao = da_marca[marca_id] | backoffice
        for api in sorted(declaradas[marca_id] | da_marca[marca_id]):
            if familias.get(api) in ignoradas:
                continue
            r = Resultado("endpoint_ausente_na_marca", f"{marca_id}|{api}", marca_id, api)
            if api in declaradas[marca_id] and api not in em_producao:
                r.motivos.append(f"{nome} declara {api} no diretório, e o catálogo interno não tem a API em produção")
            if api in da_marca[marca_id] and api not in declaradas[marca_id]:
                r.motivos.append(f"{nome} tem {api} em produção, e o diretório não a declara")
            resultados.append(r)
        familias_declaradas = {familias.get(api) for api in declaradas[marca_id]}
        for familia in sorted(obrigatorias[marca_id] - familias_declaradas - ignoradas):
            resultados.append(Resultado("endpoint_ausente_na_marca", f"{marca_id}|{familia}", marca_id, familia,
                                        [f"{nome} tem a família {familia} obrigatória pelo perfil, e o diretório "
                                         "não declara nenhuma API dela"]))
    todas_declaradas = set().union(*declaradas.values())
    for api in sorted(backoffice):
        if familias.get(api) in ignoradas:
            continue
        r = Resultado("endpoint_ausente_na_marca", api, None, api)
        if api not in todas_declaradas:
            r.motivos.append(f"O backoffice unificado tem {api} em produção, e nenhuma marca a declara no diretório")
        resultados.append(r)
    return resultados


def _ler_yaml(caminho: Path) -> dict | None:
    try:
        dados = yaml.safe_load(caminho.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    return dados if isinstance(dados, dict) else None


def _caminhos(openapi: dict) -> set[str]:
    """{"GET /accounts/{}"}: o método e o caminho relativo à API, com os parâmetros sem nome."""
    resultado = set()
    for caminho, operacoes in (openapi.get("paths") or {}).items():
        if not isinstance(operacoes, dict):
            continue
        normal = re.sub(r"\{[^}]*\}", "{}", "/" + str(caminho).strip("/"))
        for metodo in operacoes:
            if str(metodo).lower() in METODOS_HTTP:
                resultado.add(f"{str(metodo).upper()} {normal}")
    return resultado


def _obrigatorios(openapi: dict) -> dict[str, set[str]]:
    schemas = (openapi.get("components") or {}).get("schemas") or {}
    return {nome: set(s.get("required") or []) for nome, s in schemas.items()
            if isinstance(s, dict) and s.get("required")}


def verificar_contratos(conn: sqlite3.Connection, dados: Path, pastas: dict[str, Path], ignoradas: set[str]
                        ) -> list[Resultado]:
    portal = {e["caminho"]: e for e in conn.execute("SELECT * FROM api_endpoint WHERE caminho IS NOT NULL "
                                                    "AND publicado = 1")}
    familias = familias_por_api(conn)
    por_marca_api: dict[tuple[str, str], list[sqlite3.Row]] = defaultdict(list)
    for c in componentes_em_producao(conn):
        if c["api"] in portal and familias.get(c["api"]) not in ignoradas:
            por_marca_api[(c["marca_id"] or "", c["api"])].append(c)
    nomes = _nome_das_marcas(conn)
    pasta_catalogo = pastas.get("catalogo_interno", dados / PASTA_INTERNO / "catalogo_interno")
    yamls: dict[str, dict | None] = {}
    resultados = []
    for (marca, api), componentes in sorted(por_marca_api.items()):
        marca_id = marca or None
        referencia = portal[api]
        nome = _sujeito(nomes, marca_id)
        r = Resultado("contrato_divergente", _chave(marca_id, api), marca_id, api)
        versoes = sorted({c["versao"] for c in componentes}, key=lambda v: versao_tupla(v) or (0, 0, 0))
        maior = versoes[-1]
        if versao_tupla(maior) != versao_tupla(referencia["versao"]):
            r.motivos.append(f"{nome} tem {api} em {maior}, e o portal publica a {referencia['versao']}")
        if referencia["yaml_arquivo"] not in yamls:
            yamls[referencia["yaml_arquivo"]] = (_ler_yaml(dados / referencia["yaml_arquivo"])
                                                 if referencia["yaml_arquivo"] else None)
        do_portal = yamls[referencia["yaml_arquivo"]]
        if do_portal is not None:
            exposto = None
            arquivo = next((c["openapi"] for c in componentes if c["openapi"]), None)
            if arquivo:
                exposto = _ler_yaml(pasta_catalogo / arquivo)
                if exposto is None:
                    r.motivos.append(f"{nome}: o OpenAPI exposto de {api} ({arquivo}) não pôde ser lido")
            if exposto is not None:
                tem = _caminhos(exposto)
            else:
                tem = {f"{(c['metodo'] or 'GET').upper()} " + re.sub(r"\{[^}]*\}", "{}",
                                                                     "/" + rota_canonica(c["rota"])[len(api):].strip("/"))
                       for c in componentes}
            faltam = sorted(_caminhos(do_portal) - tem)
            if exposto is None and faltam and not any(c["metodo"] for c in componentes):
                tem_sem_metodo = {t.split(" ", 1)[1] for t in tem}
                faltam = [f for f in faltam if f.split(" ", 1)[1] not in tem_sem_metodo]
            if faltam:
                onde = "no OpenAPI exposto" if exposto is not None else "nas rotas do catálogo interno"
                r.motivos.append(f"{nome}: {secoes.plural(len(faltam), 'operação', 'operações')} do portal sem par "
                                 f"{onde} de {api} ({', '.join(faltam[:3])}{', …' if len(faltam) > 3 else ''})")
            if exposto is not None:
                exigidos = _obrigatorios(exposto)
                for schema, campos in sorted(_obrigatorios(do_portal).items()):
                    if schema in exigidos and (soltos := sorted(campos - exigidos[schema])):
                        r.motivos.append(f"{nome}: {schema} de {api} não exige {', '.join(soltos[:4])}"
                                         f"{', …' if len(soltos) > 4 else ''}, que o portal exige")
        r.motivos = r.motivos[:MOTIVOS_LISTADOS]
        resultados.append(r)
    return resultados


def aderencia_cruzada(conn: sqlite3.Connection, fonte_publica: str) -> tuple[float, int, int] | None:
    """(aderência, conformes, verificados) da verificação que mede a fonte pública, só com os dados internos reais;
    None com a massa de exemplo, sem cruzamento ou sem nada verificado."""
    verificacao = next((v for v, info in VERIFICACOES.items() if info["fonte_publica"] == fonte_publica), None)
    if verificacao is None:
        return None
    try:
        leitura = conn.execute("SELECT exemplo, erro FROM interno_leitura WHERE fonte_id = ? AND arquivo = ?",
                               (FONTE_CRUZAMENTO, "resultado")).fetchone()
    except sqlite3.OperationalError:
        return None
    if leitura is None or leitura["exemplo"] or leitura["erro"]:
        return None
    conformes, total = conn.execute("SELECT coalesce(sum(conforme), 0), count(*) FROM cruzamento_resultado "
                                    "WHERE verificacao = ?", (verificacao,)).fetchone()
    if not total:
        return None
    return conformes / total, conformes, total


def aderencia_publica(conn: sqlite3.Connection, fonte_publica: str) -> tuple[str, float | None]:
    """O tipo e a aderência das fontes públicas: calculada pelo cruzamento com os dados reais, fixa sem eles."""
    cruzada = aderencia_cruzada(conn, fonte_publica)
    if cruzada is None:
        return "fixa", 1.0
    return "calculada", cruzada[0]


def nota_cruzada(conn: sqlite3.Connection, fonte_publica: str) -> str | None:
    cruzada = aderencia_cruzada(conn, fonte_publica)
    verificacao = next(v for v, info in VERIFICACOES.items() if info["fonte_publica"] == fonte_publica)
    if cruzada is None:
        return ("Aderência fixa: a calculada vem do cruzamento com os dados internos reais do Dream Bank "
                f"({VERIFICACOES[verificacao]['rotulo'].lower()})")
    _, conformes, total = cruzada
    return (f"Aderência pelo cruzamento com os dados internos ({VERIFICACOES[verificacao]['rotulo'].lower()}): "
            f"{conformes} de {total} conformes")


# --- o coletor -----------------------------------------------------------------------------------------------------

SITUACOES_CRUZAMENTO = {
    "divergente": {"texto": "Divergente", "classe": "erro"},
    "conforme": {"texto": "Conforme", "classe": "ok"},
}
COLUNAS_CRUZAMENTO = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("verificacao", "Verificação"),
    secoes.coluna("marca", "Marca"),
    secoes.coluna("alvo", "Família ou API", "codigo"),
    secoes.coluna("motivos", "Por quê", "lista"),
]


class ColetorCruzamento:
    grupo = GRUPO

    def __init__(self, fonte_id: str, fonte: FonteConfig, *, diretorio: Path | None = None) -> None:
        self.fonte_id = fonte_id
        self.parametros = ParametrosCruzamento.model_validate(dict(fonte.parametros))
        self.diretorio = diretorio
        self.pastas: dict[str, Path] = {}       # fonte interna -> pasta, ligada pelo registro dos coletores

    def _dados(self) -> Path:
        return self.diretorio or diretorio_dados()

    def _pastas(self) -> dict[str, Path]:
        return {f: self.pastas.get(f, self._dados() / PASTA_INTERNO / f) for f in FONTES_INTERNAS}

    @property
    def exemplo(self) -> bool:
        return any((pasta / MARCADOR_EXEMPLO).exists() for pasta in self._pastas().values())

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        hoje = agora.date().isoformat()
        momento = para_iso(agora)
        ignoradas = set(self.parametros.familias_ignoradas)
        informar_progresso("Cruzando com as fontes públicas", 0, 3)
        sem_catalogo = conn.execute("SELECT count(*) FROM interno_leitura WHERE fonte_id = 'catalogo_interno' "
                                    "AND erro IS NULL").fetchone()[0] == 0
        resultados: list[Resultado] = []
        if not sem_catalogo:
            resultados += verificar_versoes(conn, hoje, ignoradas)
            informar_progresso("Cruzando com as fontes públicas", 1, 3)
            resultados += verificar_apis(conn, ignoradas)
            informar_progresso("Cruzando com as fontes públicas", 2, 3)
            resultados += verificar_contratos(conn, self._dados(), self._pastas(), ignoradas)
        antigos = {(linha["verificacao"], linha["chave"]): (linha["conforme"], linha["motivos"])
                   for linha in conn.execute("SELECT * FROM cruzamento_resultado")}
        novos = alterados = 0
        conn.execute("DELETE FROM cruzamento_resultado")
        for r in resultados:
            motivos = json.dumps(r.motivos, ensure_ascii=False)
            antigo = antigos.get((r.verificacao, r.chave))
            if antigo is None:
                novos += 1
            elif antigo != (int(r.conforme), motivos):
                alterados += 1
            conn.execute("INSERT INTO cruzamento_resultado (verificacao, chave, conforme, marca, alvo, motivos, prazo, "
                         "calculado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (r.verificacao, r.chave, int(r.conforme), r.marca, r.alvo, motivos, r.prazo, momento))
        erro = "o catálogo interno ainda não foi lido" if sem_catalogo else None
        conn.execute(
            "INSERT INTO interno_leitura (fonte_id, arquivo, caminho, linhas, exemplo, erro, lido_em) "
            "VALUES (?, 'resultado', NULL, ?, ?, ?, ?) ON CONFLICT (fonte_id, arquivo) DO UPDATE SET "
            "linhas = excluded.linhas, exemplo = excluded.exemplo, erro = excluded.erro, lido_em = excluded.lido_em",
            (FONTE_CRUZAMENTO, len(resultados), int(self.exemplo), erro, momento))
        return ResultadoColeta(itens_novos=novos, itens_alterados=alterados,
                               retratos=[(f"{self.fonte_id}:{v}", self._deteccoes(conn, v)) for v in VERIFICACOES])

    def _deteccoes(self, conn: sqlite3.Connection, verificacao: str) -> list[Deteccao]:
        info = VERIFICACOES[verificacao]
        nomes = _nome_das_marcas(conn)
        deteccoes = []
        for r in conn.execute("SELECT * FROM cruzamento_resultado WHERE verificacao = ? AND conforme = 0 "
                              "ORDER BY chave", (verificacao,)):
            motivos = json.loads(r["motivos"])
            marca = _nome_marca(nomes, r["marca"])
            familia = r["alvo"] if verificacao == "versao_atras_do_marco" else None
            deteccoes.append(Deteccao(
                origem=self.fonte_id, rota=f"{marca} · {r['alvo']}", tipo=verificacao,
                marca=marca if r["marca"] else None, familia_api=familia,
                titulo=f"{info['rotulo']}: {r['alvo']}", nome=f"{marca}: {r['alvo']}", descricao="; ".join(motivos),
                evidencia_tipo="cruzamento_resultado", evidencia_id=f"{verificacao}|{r['chave']}",
                prazo_regulatorio=r["prazo"], item=info["item"],
                referencia=f"cruzamento:{verificacao}:{r['chave']}"))
        return deteccoes

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        leitura = conn.execute("SELECT * FROM interno_leitura WHERE fonte_id = ? AND arquivo = 'resultado'",
                               (FONTE_CRUZAMENTO,)).fetchone()
        linhas = conn.execute("SELECT verificacao, conforme FROM cruzamento_resultado").fetchall()
        conformes = sum(linha["conforme"] for linha in linhas)
        lacunas: list[str] = []
        if leitura is None:
            lacunas.append("O cruzamento ainda não rodou")
        elif leitura["erro"]:
            lacunas.append(f"Sem cruzamento: {leitura['erro']}")
        observacoes = []
        for verificacao, info in VERIFICACOES.items():
            das = [linha for linha in linhas if linha["verificacao"] == verificacao]
            observacoes.append(f"{info['rotulo']} ({info['item']}): {sum(x['conforme'] for x in das)} de "
                               f"{len(das)} conformes")
        if self.exemplo:
            observacoes.append("Cruzamento sobre a massa de exemplo das fontes internas: a aderência das fontes "
                               "públicas fica fixa até os exports reais do Dream Bank")
        concluido = leitura is not None and not leitura["erro"]
        detalhes = {"verificados": len(linhas), "conformes": conformes, "lacunas": lacunas, "avisos": [],
                    "observacoes": observacoes}
        if not linhas:
            return MetricasFonte.por_razao(int(concluido), 1, "sem_dado", aderencia=None, detalhes=detalhes)
        return MetricasFonte.por_razao(int(concluido), 1, "calculada", aderencia=conformes / len(linhas),
                                       detalhes=detalhes)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        nomes = _nome_das_marcas(conn)
        itens = [{"id": f"{r['verificacao']}|{r['chave']}", "nome": f"{_nome_marca(nomes, r['marca'])}: "
                  f"{r['alvo']}", "situacao": "conforme" if r["conforme"] else "divergente", "erro": None,
                  "verificacao": VERIFICACOES[r["verificacao"]]["rotulo"], "marca": _nome_marca(nomes, r["marca"]),
                  "alvo": r["alvo"], "motivos": json.loads(r["motivos"])}
                 for r in conn.execute("SELECT * FROM cruzamento_resultado ORDER BY verificacao, marca, alvo")]
        indicadores = [secoes.indicador("Verificados", len(itens)),
                       secoes.indicador("Divergentes", secoes.contar(itens, "divergente"), None,
                                        secoes.contar(itens, "divergente") > 0)]
        for info in VERIFICACOES.values():
            das = [i for i in itens if i["verificacao"] == info["rotulo"]]
            indicadores.append(secoes.indicador(info["rotulo"], sum(1 for i in das if i["situacao"] == "divergente"),
                                                f"de {len(das)}, item {info['item']}"))
        observacao = ("Cruza o catálogo interno e as mudanças do ServiceNow com os informes, o diretório e o catálogo "
                      "do portal.")
        if self.exemplo:
            observacao += " Sobre a massa de exemplo: a aderência das fontes públicas fica fixa até os dados reais."
        return secoes.visao(rotulo_item="Verificação", situacoes=SITUACOES_CRUZAMENTO, colunas=COLUNAS_CRUZAMENTO,
                            itens=itens, indicadores=indicadores, observacao=observacao)

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        return secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)
