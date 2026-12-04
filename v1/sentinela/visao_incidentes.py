"""Incidentes e recorrência (#59): a aba Visão de `#/incidentes`, sem coleta própria.

Junta três fontes de incidente:
- os incidentes do Sentinela (o núcleo), menos os que espelham um chamado aberto (origem `service_desk`) e os do
  ServiceNow, que já entram pelas fontes deles; o espelho do chamado ainda conta na reincidência e na causa mapeada,
  porque é ele que vai para um problema;
- os chamados do Service Desk, pelo histórico desde 07/2024 (`chamado_historico`, os presentes no último export e fora
  da categoria Cancelado);
- os incidentes do ServiceNow (`servicenow_incidente`), com o real ou, enquanto a fonte só tem a massa, o exemplo.

Cada item ganha a classe pelo mapa versionado em `config/classificacao_incidentes.yaml` e o domínio e o responsável
pelo mapa de domínios (`rota_dominio`, #55):
- o incidente, pela rota da detecção e, sem ela, pela família;
- o chamado, pela API (`/open-banking/<api>/`) ou pela família citada na coluna da API, no título ou na descrição,
  nessa ordem; sem citação, pelo nome da API do chamado, que ganha a família citada com mais frequência junto com
  esse nome nos outros chamados; sem nada disso, fica sem domínio;
- o incidente do ServiceNow, pelo item de configuração, que é o componente do catálogo interno.
A squad e a BU de uma família ou de uma API são as mais comuns nas rotas dela.
"""

from __future__ import annotations

import fnmatch
import os
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import yaml
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from sentinela.banco import para_iso
from sentinela.config import ConfigDominios, ErroConfig
from sentinela.dominios import mesma_rota, segmentos
from sentinela.interno.base import api_da_rota
from sentinela.manual.conformidade import NOME_SEM_DOMINIO, SEM_DOMINIO, mes_menos
from sentinela.portal import FiltrosGlobais, filtros_globais
from sentinela.qualidade import caminho_open_banking

CAMINHO_CLASSIFICACAO_PADRAO = Path("config/classificacao_incidentes.yaml")
OUTRAS, NOME_OUTRAS = "outras", "Outras"
FONTES = {"sentinela": "Sentinela", "chamado": "Service Desk", "servicenow": "ServiceNow"}
PRINCIPAIS = 20
MESES_EVOLUCAO = 12


# --- a classificação -----------------------------------------------------------------------------------------------------

class Classe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    nome: str = Field(min_length=1)


class RegraClasse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    classe: str
    origem: str | None = None
    tipo: str | None = None
    categoria: str | None = None
    texto: list[str] | None = None

    @field_validator("texto", mode="before")
    @classmethod
    def _lista(cls, valor: object) -> object:
        return [valor] if isinstance(valor, str) else valor

    @model_validator(mode="after")
    def _algum_criterio(self) -> RegraClasse:
        if not (self.origem or self.tipo or self.categoria or self.texto):
            raise ValueError(f"regra da classe {self.classe} sem origem, tipo, categoria nem texto")
        return self

    def casa(self, origem: str, tipo: str | None, categoria: str | None, titulo: str | None) -> bool:
        if self.origem and not fnmatch.fnmatchcase(origem, self.origem):
            return False
        if self.tipo and not fnmatch.fnmatchcase((tipo or "").casefold(), self.tipo.casefold()):
            return False
        if self.categoria and not (categoria and fnmatch.fnmatchcase(categoria.casefold(), self.categoria.casefold())):
            return False
        if self.texto:
            texto = (titulo or "").casefold()
            return any(palavra.casefold() in texto for palavra in self.texto)
        return True


class ConfigClassificacao(BaseModel):
    model_config = ConfigDict(extra="forbid")

    classes: list[Classe] = Field(min_length=1)
    regras: list[RegraClasse] = Field(default_factory=list)

    @model_validator(mode="after")
    def _coerente(self) -> ConfigClassificacao:
        ids = [c.id for c in self.classes]
        if len(set(ids)) != len(ids):
            raise ValueError("classe repetida")
        if OUTRAS in ids:
            raise ValueError(f'"{OUTRAS}" é a classe de quem não casa com nenhuma regra e não pode ser declarada')
        for regra in self.regras:
            if regra.classe not in ids and regra.classe != OUTRAS:
                raise ValueError(f"regra com classe inexistente: {regra.classe}")
        return self

    def classificar(self, origem: str, tipo: str | None = None, categoria: str | None = None,
                    titulo: str | None = None) -> str:
        """A classe da primeira regra que casar; sem regra, "outras"."""
        return next((r.classe for r in self.regras if r.casa(origem, tipo, categoria, titulo)), OUTRAS)

    @property
    def nomes(self) -> dict[str, str]:
        return {c.id: c.nome for c in self.classes} | {OUTRAS: NOME_OUTRAS}


def caminho_classificacao() -> Path:
    return Path(os.environ.get("SENTINELA_CLASSIFICACAO", CAMINHO_CLASSIFICACAO_PADRAO))


def carregar_classificacao(caminho: Path | str | None = None) -> ConfigClassificacao:
    """`config/classificacao_incidentes.yaml` (#59), versionado: só nomes de origem, tipo e categoria."""
    caminho = Path(caminho) if caminho else caminho_classificacao()
    if not caminho.is_file():
        raise ErroConfig(f"Arquivo de classificação dos incidentes não encontrado: {caminho}")
    try:
        return ConfigClassificacao.model_validate(yaml.safe_load(caminho.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValidationError) as erro:
        raise ErroConfig(f"classificacao_incidentes.yaml inválido em {caminho}: {erro}") from erro


def categoria_do_chamado(categoria: str | None, subcategoria: str | None, terceiro_nivel: str | None) -> str | None:
    """"Categoria / Subcategoria / Terceiro nível", como a regra casa (e como o motor guarda a rota do chamado)."""
    partes = [(p or "").strip() for p in (categoria, subcategoria, terceiro_nivel)]
    return " / ".join(partes) if any(partes) else None


# --- o domínio e o responsável ---------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Responsavel:
    dominio: str = SEM_DOMINIO
    familia: str | None = None
    squad: str | None = None
    bu: str | None = None


SEM_RESPONSAVEL = Responsavel()
_RE_API_CITADA = re.compile(r"/open-banking/([a-z0-9-]+)/", re.I)
_RE_VERSAO_API = re.compile(r"\s+-\s+v?\s*\d", re.I)


def _mais_comum(valores: Iterable[Responsavel]) -> Responsavel:
    contagem = Counter(valores)
    return contagem.most_common(1)[0][0] if contagem else SEM_RESPONSAVEL


def nome_da_api(api: str | None) -> str | None:
    """"Contas - v2 - Consulta" → "contas": o nome da API do chamado, sem a versão, para juntar as versões."""
    nome = _RE_VERSAO_API.split((api or "").strip(), maxsplit=1)[0].strip().casefold()
    return nome or None


class Responsaveis:
    """O domínio, a família, a squad e a BU de uma rota, de uma família, de uma API citada ou de um componente, pelo
    mapa de domínios."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.rotas: list[tuple[tuple[str | None, ...], Responsavel]] = []
        por_api: dict[str, list[Responsavel]] = defaultdict(list)
        por_segmento: dict[str, list[Responsavel]] = defaultdict(list)
        por_familia: dict[str, list[Responsavel]] = defaultdict(list)
        por_componente: dict[str, list[Responsavel]] = defaultdict(list)
        self.familias: dict[str, str] = {}
        for linha in conn.execute("SELECT rota, api, familia_api, dominio, componente, squad, bu FROM rota_dominio"):
            resp = Responsavel(linha["dominio"], linha["familia_api"], linha["squad"], linha["bu"])
            self.rotas.append((segmentos(linha["rota"]), resp))
            if linha["api"]:
                por_api[linha["api"]].append(resp)
                por_segmento[linha["api"].split("/")[2].casefold()].append(resp)
            if linha["familia_api"]:
                por_familia[linha["familia_api"].casefold()].append(resp)
                self.familias[linha["familia_api"].casefold()] = linha["familia_api"]
            if linha["componente"]:
                por_componente[linha["componente"].casefold()].append(resp)
        self.por_api = {k: _mais_comum(v) for k, v in por_api.items()}
        self.por_segmento = {k: _mais_comum(v) for k, v in por_segmento.items()}
        self.por_familia = {k: _mais_comum(v) for k, v in por_familia.items()}
        self.por_componente = {k: _mais_comum(v) for k, v in por_componente.items()}
        nomes = sorted(self.familias, key=len, reverse=True)
        self._re_familia = (re.compile(r"(?<![\w-])(" + "|".join(map(re.escape, nomes)) + r")(?![\w-])", re.I)
                            if nomes else None)
        self.por_nome_api: dict[str, Responsavel] = {}
        self._cache_rota: dict[str, Responsavel] = {}

    def da_rota(self, rota: str | None, familia: str | None = None) -> Responsavel:
        caminho = caminho_open_banking(rota)
        if caminho:
            if caminho not in self._cache_rota:
                alvo = segmentos(caminho)
                achado = next((r for segs, r in self.rotas if mesma_rota(segs, alvo)), None)
                self._cache_rota[caminho] = achado or self.por_api.get(api_da_rota(caminho) or "", SEM_RESPONSAVEL)
            if (achado := self._cache_rota[caminho]) is not SEM_RESPONSAVEL:
                return achado
        return self.da_familia(familia)

    def da_familia(self, familia: str | None) -> Responsavel:
        return self.por_familia.get((familia or "").casefold(), SEM_RESPONSAVEL)

    def do_componente(self, componente: str | None) -> Responsavel:
        return self.por_componente.get((componente or "").strip().casefold(), SEM_RESPONSAVEL)

    def citado(self, *textos: str | None) -> Responsavel | None:
        """A API (`/open-banking/<api>/`) ou a família citada no primeiro texto que citar alguma do mapa."""
        for texto in textos:
            if not texto:
                continue
            for achado in _RE_API_CITADA.finditer(texto):
                if (resp := self.por_segmento.get(achado.group(1).casefold())) is not None:
                    return resp
            if self._re_familia and (achado := self._re_familia.search(texto)):
                return self.por_familia[achado.group(1).casefold()]
        return None

    def aprender_nomes_de_api(self, chamados: Iterable[tuple[str | None, str | None, str | None]]) -> None:
        """Para cada nome de API dos chamados (api, título, descrição), o responsável citado com mais frequência nos
        chamados com esse nome."""
        vistos: dict[str, list[Responsavel]] = defaultdict(list)
        for api, titulo, descricao in chamados:
            if (nome := nome_da_api(api)) and (resp := self.citado(api, titulo, descricao)):
                vistos[nome].append(resp)
        self.por_nome_api = {nome: _mais_comum(resps) for nome, resps in vistos.items()}

    def do_chamado(self, api: str | None, titulo: str | None, descricao: str | None) -> Responsavel:
        return (self.citado(api, titulo, descricao) or self.por_nome_api.get(nome_da_api(api) or "")
                or SEM_RESPONSAVEL)


# --- os itens --------------------------------------------------------------------------------------------------------

@dataclass
class Item:
    fonte: str                       # sentinela, chamado ou servicenow
    ticket: str
    titulo: str
    causa: str
    aberto_em: datetime
    fechado_em: datetime | None
    status: str
    classe: str
    resp: Responsavel
    link: str | None = None
    exemplo: bool = False
    problema: int | None = None
    reaberturas: int = 0
    espelho: bool = False            # incidente do núcleo que espelha um chamado: só na reincidência e na causa

    def aberto_ate(self, momento: datetime) -> bool:
        return self.aberto_em < momento and (self.fechado_em is None or self.fechado_em >= momento)

    def ativo(self, de: datetime, ate: datetime) -> bool:
        return self.aberto_em < ate and (self.fechado_em is None or self.fechado_em >= de)


def _data(texto: str | None) -> datetime | None:
    if not texto:
        return None
    try:
        data = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        return None
    return data if data.tzinfo else data.replace(tzinfo=UTC)


def _chamados(conn: sqlite3.Connection, resp: Responsaveis, classes: ConfigClassificacao) -> list[Item]:
    linhas = conn.execute(
        "SELECT numero, categoria, subcategoria, terceiro_nivel, aberto_em, encerrado_em, situacao, aberto, "
        "reaberturas, titulo, descricao, api FROM chamado_historico "
        "WHERE presente = 1 AND COALESCE(categoria, '') <> 'Cancelado'").fetchall()
    resp.aprender_nomes_de_api((linha["api"], linha["titulo"], linha["descricao"]) for linha in linhas)
    itens = []
    for linha in linhas:
        if (aberto_em := _data(linha["aberto_em"])) is None:
            continue
        categoria = categoria_do_chamado(linha["categoria"], linha["subcategoria"], linha["terceiro_nivel"])
        titulo = linha["titulo"] or linha["terceiro_nivel"] or ""
        fechado = None if linha["aberto"] else (_data(linha["encerrado_em"]) or aberto_em)
        itens.append(Item(
            fonte="chamado", ticket=str(linha["numero"]), titulo=titulo, causa=titulo or (categoria or ""),
            aberto_em=aberto_em, fechado_em=fechado,
            status=linha["situacao"] or ("Aberto" if linha["aberto"] else "Encerrado"),
            classe=classes.classificar("service_desk", None, categoria, titulo),
            resp=resp.do_chamado(linha["api"], linha["titulo"], linha["descricao"]),
            reaberturas=linha["reaberturas"] or 0))
    return itens


def _servicenow(conn: sqlite3.Connection, resp: Responsaveis, classes: ConfigClassificacao,
                origens_exemplo: Collection[str]) -> list[Item]:
    leitura = conn.execute("SELECT exemplo FROM interno_leitura WHERE fonte_id = 'servicenow' "
                           "AND arquivo = 'incidentes'").fetchone()
    if leitura is None:
        return []
    exemplo = bool(leitura["exemplo"])
    if exemplo and "servicenow" not in origens_exemplo:
        return []
    itens = []
    for linha in conn.execute("SELECT numero, titulo, estado, aberto, aberto_em, resolvido_em, item_configuracao "
                              "FROM servicenow_incidente"):
        if (aberto_em := _data(linha["aberto_em"])) is None:
            continue
        fechado = None if linha["aberto"] else (_data(linha["resolvido_em"]) or aberto_em)
        itens.append(Item(
            fonte="servicenow", ticket=linha["numero"], titulo=linha["titulo"], causa=linha["titulo"],
            aberto_em=aberto_em, fechado_em=fechado, status=linha["estado"],
            classe=classes.classificar("servicenow", None, None, linha["titulo"]),
            resp=resp.do_componente(linha["item_configuracao"]), exemplo=exemplo))
    return itens


def _sentinela(conn: sqlite3.Connection, resp: Responsaveis, classes: ConfigClassificacao,
               origens_exemplo: Collection[str], chamados: dict[str, Item], desde: datetime) -> list[Item]:
    """Os incidentes do núcleo ativos desde `desde`, com o problema efetivo (o grupo para onde o problema foi
    juntado). O espelho do chamado pega o responsável do chamado no histórico."""
    itens = []
    for linha in conn.execute(
            "SELECT i.id, i.origem, i.rota, i.tipo, i.titulo, i.familia_api, i.referencia, i.exemplo, "
            "COALESCE(i.ocorrido_em, i.detectado_em) AS aberto_em, i.resolvido_em, "
            "COALESCE(g.id, p.id) AS problema, COALESCE(g.titulo, p.titulo) AS causa "
            "FROM incidente i LEFT JOIN problema p ON p.id = i.problema_id "
            "LEFT JOIN problema g ON g.id = p.agrupado_em "
            "WHERE i.origem <> 'servicenow' AND (i.resolvido_em IS NULL OR i.resolvido_em >= ?)",
            (para_iso(desde),)):
        if linha["exemplo"] != (1 if linha["origem"] in origens_exemplo else 0):
            continue
        if (aberto_em := _data(linha["aberto_em"])) is None:
            continue
        espelho = linha["origem"] == "service_desk"
        if espelho:
            numero = (linha["referencia"] or "").removeprefix("chamado:")
            dono = chamados[numero].resp if numero in chamados else SEM_RESPONSAVEL
            categoria = linha["rota"]
        else:
            dono = resp.da_rota(linha["rota"], linha["familia_api"])
            categoria = None
        fechado = _data(linha["resolvido_em"])
        status = "Resolvido" if fechado else ("Aberto" if linha["problema"] else "A triar")
        itens.append(Item(
            fonte="sentinela", ticket=f"#{linha['id']}", titulo=linha["titulo"] or linha["tipo"],
            causa=linha["causa"] or "Sem causa: a triar", aberto_em=aberto_em, fechado_em=fechado, status=status,
            classe=classes.classificar(linha["origem"], linha["tipo"], categoria, linha["titulo"]), resp=dono,
            link=f"#/incidentes/problemas/{linha['problema']}" if linha["problema"] else "#/incidentes/triar",
            exemplo=bool(linha["exemplo"]), problema=linha["problema"], espelho=espelho))
    return itens


# --- as contas -------------------------------------------------------------------------------------------------------

def _dias(de: datetime, ate: datetime) -> float:
    return (ate - de).total_seconds() / 86400


def _media(valores: list[float]) -> float | None:
    return round(sum(valores) / len(valores), 1) if valores else None


def _pct(parte: int, total: int) -> float | None:
    return round(100 * parte / total, 1) if total else None


def mttr(itens: Iterable[Item], de: datetime, ate: datetime) -> tuple[float | None, int]:
    """O tempo médio de resolução, em dias, dos itens encerrados de `de` a `ate` (exclusive), e quantos são."""
    duracoes = [_dias(i.aberto_em, i.fechado_em) for i in itens
                if i.fechado_em is not None and de <= i.fechado_em < ate]
    return _media(duracoes), len(duracoes)


def reincidencia(itens: Iterable[Item], de: datetime, ate: datetime) -> tuple[float | None, int, int]:
    """O % de problemas com mais de um incidente aberto de `de` a `ate`, entre os problemas com algum: (%,
    reincidentes, problemas)."""
    por_problema = Counter(i.problema for i in itens if i.problema is not None and de <= i.aberto_em < ate)
    reincidentes = sum(1 for n in por_problema.values() if n > 1)
    return _pct(reincidentes, len(por_problema)), reincidentes, len(por_problema)


def causa_mapeada(itens: Iterable[Item], de: datetime, ate: datetime) -> tuple[float | None, int, int]:
    """O % de incidentes ativos no período com causa (num problema): (%, a triar, ativos)."""
    ativos = [i for i in itens if i.ativo(de, ate)]
    a_triar = sum(1 for i in ativos if i.problema is None)
    return _pct(len(ativos) - a_triar, len(ativos)), a_triar, len(ativos)


def _variacao(atual: float | int | None, anterior: float | int | None) -> float | int | None:
    if atual is None or anterior is None:
        return None
    return round(atual - anterior, 1) if isinstance(atual, float) or isinstance(anterior, float) else atual - anterior


def _faixa(atual: float | int | None, anterior: float | int | None, melhor: str) -> str:
    """Pela tendência, sem meta: amarelo quando piorou contra o período anterior, verde quando não piorou."""
    if atual is None or anterior is None:
        return "sem"
    pior = atual > anterior if melhor == "menor" else atual < anterior
    return "amarelo" if pior else "verde"


def _plural(n: int, um: str, varios: str) -> str:
    return f"{n} {um if n == 1 else varios}"


# --- a tela ----------------------------------------------------------------------------------------------------------

def visao_incidentes(conn: sqlite3.Connection, dominios: ConfigDominios, classificacao: ConfigClassificacao,
                     filtros: FiltrosGlobais, agora: datetime, *, origens_exemplo: Collection[str] = ()) -> dict:
    """O que a aba Visão mostra, para o período, o domínio, a BU e a squad dos filtros globais."""
    inicio = filtros.inicio(agora)
    anterior_de, anterior_ate = filtros.anterior(agora)
    mes_atual = agora.strftime("%Y-%m")
    meses = [mes_menos(mes_atual, k) for k in range(MESES_EVOLUCAO - 1, -1, -1)]
    desde = min(anterior_de, _data(f"{meses[0]}-01"))
    nomes_dominio = {d.id: d.nome for d in dominios.dominios} | {SEM_DOMINIO: NOME_SEM_DOMINIO}
    nomes_classe = classificacao.nomes

    resp = Responsaveis(conn)
    chamados = _chamados(conn, resp, classificacao)
    servicenow = _servicenow(conn, resp, classificacao, origens_exemplo)
    sentinela = _sentinela(conn, resp, classificacao, origens_exemplo, {c.ticket: c for c in chamados}, desde)
    todos = [i for i in chamados + servicenow + sentinela if i.fechado_em is None or i.fechado_em >= desde]

    def no_filtro(i: Item) -> bool:
        return ((filtros.dominio is None or i.resp.dominio == filtros.dominio)
                and (filtros.bu is None or i.resp.bu == filtros.bu)
                and (filtros.squad is None or i.resp.squad == filtros.squad))

    filtrados = [i for i in todos if no_filtro(i)]
    # exemplo nunca soma com real: a massa de exemplo fica fora das contas e só aparece marcada nos principais
    exemplos = [i for i in filtrados if not i.espelho and i.exemplo]
    itens = [i for i in filtrados if not i.espelho and not i.exemplo]
    nucleo = [i for i in filtrados if i.fonte == "sentinela" and not i.exemplo]
    universo = [i for i in todos if not i.espelho and i.ativo(inicio, agora)]
    fora = {
        "sem_dominio": (sum(1 for i in universo if i.resp.dominio == SEM_DOMINIO) if filtros.dominio else 0),
        "sem_responsavel": (sum(1 for i in universo if i.resp.squad is None) if filtros.bu or filtros.squad else 0),
    }
    comparacao = f"contra os {filtros.dias} dias anteriores"
    indicadores = []

    # abertos e aging, no fim do período e no fim do anterior
    abertos = [i for i in itens if i.aberto_ate(agora)]
    abertos_antes = [i for i in itens if i.aberto_ate(anterior_ate)]
    exemplos_abertos = [i for i in exemplos if i.aberto_ate(agora)]
    por_fonte = Counter(i.fonte for i in abertos)
    detalhes = [_plural(por_fonte["sentinela"], "do Sentinela", "do Sentinela"),
                _plural(por_fonte["chamado"], "chamado", "chamados")]
    if any(not i.exemplo for i in servicenow):
        detalhes.append(_plural(por_fonte["servicenow"], "do ServiceNow", "do ServiceNow"))
    detalhes = [", ".join(detalhes)]
    if exemplos_abertos:
        detalhes.append(f"{len(exemplos_abertos)} de exemplo, fora da conta")
    indicadores.append({
        "id": "abertos", "rotulo": "Incidentes abertos", "valor": len(abertos), "formato": "contagem",
        "anterior": len(abertos_antes), "variacao": len(abertos) - len(abertos_antes), "comparacao": comparacao,
        "faixa": _faixa(len(abertos), len(abertos_antes), "menor"), "detalhes": detalhes,
        "dica": ("Os abertos hoje: os incidentes do Sentinela (menos os que espelham um chamado), os chamados do "
                 "Service Desk e os incidentes do ServiceNow. A comparação é com os abertos no fim do período "
                 "anterior. A massa de exemplo (das fontes que ainda não têm o real) fica fora da conta.")})
    aging = _media([_dias(i.aberto_em, agora) for i in abertos])
    aging_antes = _media([_dias(i.aberto_em, anterior_ate) for i in abertos_antes])
    indicadores.append({
        "id": "aging", "rotulo": "Aging médio dos abertos", "valor": aging, "formato": "dias",
        "anterior": aging_antes, "variacao": _variacao(aging, aging_antes), "comparacao": comparacao,
        "faixa": _faixa(aging, aging_antes, "menor"),
        "detalhes": [f"O mais antigo: {round(max(_dias(i.aberto_em, agora) for i in abertos))} dias"] if abertos else [],
        "dica": "Os dias desde a abertura (ou a ocorrência) de cada incidente aberto hoje, em média."})

    # reincidência e causa mapeada, no núcleo (com o espelho dos chamados)
    valor, reincidentes, problemas = reincidencia(nucleo, inicio, agora)
    antes, _, _ = reincidencia(nucleo, anterior_de, anterior_ate)
    do_periodo = [i for i in itens if i.fonte == "chamado" and inicio <= i.aberto_em < agora]
    reabertos = sum(1 for i in do_periodo if i.reaberturas > 0)
    detalhes = [f"{reincidentes} de {_plural(problemas, 'problema', 'problemas')} com mais de um incidente"]
    if do_periodo:
        detalhes.append(f"{reabertos} de {_plural(len(do_periodo), 'chamado aberto', 'chamados abertos')} no período "
                        f"{'reaberto' if reabertos == 1 else 'reabertos'}")
    indicadores.append({
        "id": "reincidencia", "rotulo": "Reincidência", "valor": valor, "formato": "percentual", "anterior": antes,
        "variacao": _variacao(valor, antes), "comparacao": comparacao, "faixa": _faixa(valor, antes, "menor"),
        "detalhes": detalhes,
        "dica": ("Os problemas (as causas) com mais de um incidente no período, entre os que tiveram algum; os "
                 "chamados entram pelo incidente que os espelha. As reaberturas são as dos chamados abertos no "
                 "período, pelo histórico do Service Desk.")})
    valor, a_triar, ativos = causa_mapeada(nucleo, inicio, agora)
    antes, _, _ = causa_mapeada(nucleo, anterior_de, anterior_ate)
    indicadores.append({
        "id": "causa", "rotulo": "Causa raiz mapeada", "valor": valor, "formato": "percentual", "anterior": antes,
        "variacao": _variacao(valor, antes), "comparacao": comparacao, "faixa": _faixa(valor, antes, "maior"),
        "detalhes": [f"{a_triar} de {_plural(ativos, 'incidente', 'incidentes')} a triar, sem causa"] if ativos else [],
        "dica": ("Os incidentes do Sentinela (com os que espelham os chamados abertos) ativos no período que estão "
                 "num problema: a causa veio da coleta (o problema automático) ou da triagem. Os a triar não têm "
                 "causa.")})

    # MTTR dos chamados e do ServiceNow
    resolviveis = [i for i in itens if i.fonte in ("chamado", "servicenow")]
    valor, encerrados = mttr(resolviveis, inicio, agora)
    antes, _ = mttr(resolviveis, anterior_de, anterior_ate)
    detalhes = []
    for fonte in ("chamado", "servicenow"):
        media, n = mttr((i for i in resolviveis if i.fonte == fonte), inicio, agora)
        if n:
            detalhes.append(f"{FONTES[fonte]}: {str(media).replace('.', ',')} dias em {_plural(n, 'encerrado', 'encerrados')}")
    indicadores.append({
        "id": "mttr", "rotulo": "MTTR", "valor": valor, "formato": "dias", "anterior": antes,
        "variacao": _variacao(valor, antes), "comparacao": comparacao, "faixa": _faixa(valor, antes, "menor"),
        "detalhes": detalhes or ["Nenhum chamado nem incidente do ServiceNow encerrado no período"],
        "dica": ("O tempo médio entre a abertura e o encerramento dos chamados e dos incidentes do ServiceNow "
                 "encerrados no período. O chamado tem só a data, sem a hora.")})

    # funil, evolução e principais
    no_periodo = [i for i in itens if i.ativo(inicio, agora)]
    por_classe = Counter(i.classe for i in no_periodo)
    funil = [{"id": "todas", "nome": "Todas", "total": len(no_periodo), "pct": 100.0 if no_periodo else None}]
    funil += [{"id": c, "nome": n, "total": por_classe[c], "pct": _pct(por_classe[c], len(no_periodo))}
              for c, n in nomes_classe.items()]
    serie: dict[str, Counter] = {c: Counter() for c in nomes_classe}
    for i in itens:
        if (mes := i.aberto_em.strftime("%Y-%m")) in meses:
            serie[i.classe][mes] += 1
    principais = sorted(abertos + exemplos_abertos, key=lambda i: (i.aberto_em, i.ticket))[:PRINCIPAIS]

    return {
        "periodo": filtros.periodo,
        "dominio": filtros.dominio,
        "bu": filtros.bu,
        "squad": filtros.squad,
        "inicio": para_iso(inicio),
        "fim": para_iso(agora),
        "indicadores": indicadores,
        "classes": [{"id": c, "nome": n} for c, n in nomes_classe.items()],
        "funil": funil,
        "evolucao": {"meses": meses,
                     "series": [{"id": c, "nome": n, "valores": [serie[c][m] for m in meses]}
                                for c, n in nomes_classe.items()]},
        "principais": [{
            "fonte": i.fonte, "fonte_nome": FONTES[i.fonte], "ticket": i.ticket, "link": i.link, "titulo": i.titulo,
            "causa": i.causa, "squad": i.resp.squad, "bu": i.resp.bu, "dominio": i.resp.dominio,
            "dominio_nome": nomes_dominio.get(i.resp.dominio, i.resp.dominio), "aberto_em": para_iso(i.aberto_em),
            "aging": round(_dias(i.aberto_em, agora)), "status": i.status, "classe": i.classe,
            "classe_nome": nomes_classe[i.classe], "exemplo": i.exemplo} for i in principais],
        "total_abertos": len(abertos),
        "abertos_por_classe": {c: n for c in nomes_classe if (n := sum(1 for i in abertos if i.classe == c))},
        "fora_do_filtro": fora,
        "fontes": {
            "chamados": len(chamados),
            "chamados_desde": para_iso(min(c.aberto_em for c in chamados)) if chamados else None,
            "servicenow": len(servicenow),
            "servicenow_exemplo": any(i.exemplo for i in servicenow),
            "sentinela": sum(1 for i in sentinela if not i.espelho),
        },
    }


def criar_router(abrir_conexao: Callable[[], sqlite3.Connection], dominios: ConfigDominios,
                 classificacao: ConfigClassificacao, *, origens_exemplo: Callable[[sqlite3.Connection], Collection[str]],
                 relogio: Callable[[], datetime] | None = None) -> APIRouter:
    router = APIRouter()

    @router.get("/api/incidentes/visao")
    def tela(periodo: str | None = None, dominio: str | None = None, bu: str | None = None,
             squad: str | None = None) -> dict:
        """A aba Visão de Incidentes (#59): respeita o período, o domínio, a BU e a squad dos filtros globais."""
        filtros = filtros_globais(dominios, periodo, dominio, bu, squad)
        agora = relogio() if relogio else datetime.now(UTC)
        conn = abrir_conexao()
        try:
            return visao_incidentes(conn, dominios, classificacao, filtros, agora,
                                    origens_exemplo=origens_exemplo(conn))
        finally:
            conn.close()

    return router
