"""Agenda e roadmap regulatório (#60): a tela `#/agenda`, sem coleta própria.

Junta os prazos que já estão no banco:
- os marcos dos informes (`marco_regulatorio`), que viram as demandas regulatórias, com o status pela versão em
  produção no catálogo interno (a mesma conta do cruzamento) e pelas mudanças planejadas no ServiceNow;
- as entregas dos planos de adequação em andamento (`plano_adequacao_entrega`);
- as certificações e publicações pendentes ou não conformes do Dream Bank (`certificacao`);
- os riscos abertos do Sentinela (o prazo é o do incidente ou do problema ligado mais urgente) e os riscos do Archer
  que não estão encerrados.

O período dos filtros globais vira o horizonte: a agenda vai do começo do período até o mesmo tanto de dias depois de
hoje, mais os vencidos que seguem pendentes. O domínio vem da família do marco e, na certificação, do nome do domínio
ou do produto citado nela; o plano de adequação e o risco, que são de um item do Manual de Monitoramento, ficam em
"Todos os domínios" e aparecem com qualquer filtro de domínio. As datas são dias em Brasília.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from pydantic import ValidationError

from sentinela.certificacoes.coletor import rotulo as rotulo_certificacao
from sentinela.config import Config, ConfigDominios
from sentinela.interno.base import normalizar, versao_tupla
from sentinela.interno.cruzamento import RE_PROIBE, componentes_em_producao
from sentinela.interno.fontes import ParametrosArcher, ParametrosServiceNow
from sentinela.manual.conformidade import NOME_SEM_DOMINIO, SEM_DOMINIO
from sentinela.nucleo.consultas import FiltrosRiscos, listar_riscos
from sentinela.portal import FiltrosGlobais, filtros_globais
from sentinela.quicksight.leitura import normalizar as sem_acento
from sentinela.visao_incidentes import Responsaveis

FUSO = ZoneInfo("America/Sao_Paulo")
DIAS_EM_RISCO = 15
TODOS = "todos"
NOME_TODOS = "Todos os domínios"
STATUS_DEMANDA = {
    "atrasada": "Atrasada",
    "em_risco": "Em risco",
    "em_andamento": "Em andamento",
    "no_prazo": "No prazo",
    "concluida": "Concluída",
    "sem_verificacao": "Sem verificação",
}
TIPOS_EVENTO = {
    "marco": "Marco regulatório",
    "entrega": "Entrega do plano de adequação",
    "certificacao": "Certificação",
    "risco": "Prazo de risco",
}
SITUACOES_CERTIFICACAO = {"nao_conforme": "Não conforme", "pendente": "Pendente"}
TIPOS_CERTIFICACAO = {"execucao": "execução", "publicacao": "publicação", "conformidade": "conformidade da publicação"}


@dataclass(frozen=True)
class ParametrosAgenda:
    """Os estados que encerram uma mudança do ServiceNow e um risco do Archer, pelos parâmetros das fontes."""
    estados_mudanca_encerrada: frozenset[str] = frozenset(
        normalizar(e) for e in ParametrosServiceNow.model_fields["estados_encerrados"].default_factory())
    status_archer_encerrado: frozenset[str] = frozenset(
        normalizar(s) for s in ParametrosArcher.model_fields["status_encerrados"].default_factory())


def parametros_da_config(config: Config) -> ParametrosAgenda:
    """Os estados da config das fontes `servicenow` e `archer`; a config inválida fica com o padrão do coletor."""
    padrao = ParametrosAgenda()
    mudanca, archer = padrao.estados_mudanca_encerrada, padrao.status_archer_encerrado
    if (fonte := config.fontes.get("servicenow")) is not None:
        try:
            parametros = ParametrosServiceNow.model_validate(dict(fonte.parametros))
            mudanca = frozenset(normalizar(e) for e in parametros.estados_encerrados)
        except ValidationError:
            pass
    if (fonte := config.fontes.get("archer")) is not None:
        try:
            parametros_archer = ParametrosArcher.model_validate(dict(fonte.parametros))
            archer = frozenset(normalizar(s) for s in parametros_archer.status_encerrados)
        except ValidationError:
            pass
    return ParametrosAgenda(mudanca, archer)


# --- apoio -----------------------------------------------------------------------------------------------------------

def dia(valor: str | None) -> date | None:
    """O dia em Brasília de uma data (aaaa-mm-dd) ou de um instante ISO; inválido ou vazio é None."""
    texto = (valor or "").strip()
    if not texto:
        return None
    try:
        if len(texto) == 10:
            return date.fromisoformat(texto)
        instante = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        return None
    if instante.tzinfo is None:
        return instante.date()
    return instante.astimezone(FUSO).date()


def _versao_texto(v: tuple[int, int, int]) -> str:
    return ".".join(str(p) for p in v)


def _dia_br(d: date | None) -> str:
    return d.strftime("%d/%m/%Y") if d else "—"


def leitura_interna(conn: sqlite3.Connection, fonte: str, arquivo: str, origens_exemplo: Collection[str]
                    ) -> bool | None:
    """None quando a agenda não usa o arquivo (sem leitura, ou só com a massa e a fonte já com coleta real); senão,
    se o que está gravado é exemplo."""
    linha = conn.execute("SELECT exemplo FROM interno_leitura WHERE fonte_id = ? AND arquivo = ?",
                         (fonte, arquivo)).fetchone()
    if linha is None:
        return None
    if linha["exemplo"] and fonte not in origens_exemplo:
        return None
    return bool(linha["exemplo"])


def _singular(texto: str) -> str:
    """Cada palavra no singular, pela regra simples do português ("cartões" → "cartao", "cadastrais" → "cadastral"):
    basta para casar "Cartões de Crédito" com "Cartão de crédito"."""
    def palavra(p: str) -> str:
        if len(p) > 4 and p.endswith(("oes", "aes")):
            return p[:-3] + "ao"
        if len(p) > 4 and p.endswith("ais"):
            return p[:-2] + "l"
        if len(p) > 3 and p.endswith("s") and not p.endswith("ss"):
            return p[:-1]
        return p
    return re.sub(r"\w+", lambda m: palavra(m.group(0)), sem_acento(texto))


class NomesDeDominio:
    """O domínio (e o produto) citado num texto pelo nome dele ou de um produto dele, como palavra inteira, sem acento e
    no singular: "API de Empréstimos v2.6.0" é Operações de crédito › Empréstimos, e "Cartões de Crédito" é Cartão de
    crédito. Os nomes compostos valem também por partes ("Seguros, previdência e capitalização" casa com "Seguros");
    o nome do produto vale antes do mesmo nome do domínio. Entre vários, vale o nome mais longo."""

    def __init__(self, dominios: ConfigDominios) -> None:
        nomes: dict[str, tuple[str, str | None]] = {}
        for dominio in dominios.dominios:
            for item, produto in [*((p, p.id) for p in dominio.produtos), (dominio, None)]:
                for nome in [item.nome, *re.split(r",\s*|\s+e\s+", item.nome)]:
                    chave = _singular(nome)
                    if len(chave) >= 4:
                        nomes.setdefault(chave, (dominio.id, produto))
        self.padroes = [(re.compile(rf"\b{re.escape(chave)}\b"), local)
                        for chave, local in sorted(nomes.items(), key=lambda par: -len(par[0]))]

    def localizar(self, *textos: str | None) -> tuple[str, str | None] | None:
        """(domínio, produto ou None) do primeiro texto que cita um nome; None sem nenhum."""
        for texto in textos:
            alvo = _singular(texto or "")
            for padrao, local in self.padroes:
                if padrao.search(alvo):
                    return local
        return None

    def dominio(self, *textos: str | None) -> str:
        local = self.localizar(*textos)
        return local[0] if local else TODOS


def _nome_dominio(dominios: ConfigDominios, dominio: str) -> str:
    if dominio == TODOS:
        return NOME_TODOS
    if dominio == SEM_DOMINIO:
        return NOME_SEM_DOMINIO
    return next((d.nome for d in dominios.dominios if d.id == dominio), dominio)


def _no_filtro(dominio: str, filtro: str | None) -> bool:
    return filtro is None or dominio in (filtro, TODOS)


# --- demandas regulatórias (os marcos dos informes) -----------------------------------------------------------------

@dataclass
class Producao:
    """As versões em produção de cada família, por marca (ou o backoffice, marca vazia), e os nomes dos componentes."""
    exemplo: bool | None = None                      # None sem o catálogo interno
    versoes: dict[str, dict[str, list[tuple[int, int, int]]]] = field(default_factory=dict)
    componentes: dict[str, set[str]] = field(default_factory=dict)


def producao(conn: sqlite3.Connection, origens_exemplo: Collection[str]) -> Producao:
    exemplo = leitura_interna(conn, "catalogo_interno", "componentes", origens_exemplo)
    if exemplo is None:
        return Producao()
    versoes: dict[str, dict[str, list[tuple[int, int, int]]]] = defaultdict(lambda: defaultdict(list))
    componentes: dict[str, set[str]] = defaultdict(set)
    for c in componentes_em_producao(conn):
        if not c["familia_api"]:
            continue
        componentes[c["familia_api"]].update(n for n in (c["componente"], c["sistema"]) if n)
        if (v := versao_tupla(c["versao"])) is not None:
            versoes[c["familia_api"]][c["marca_id"] or ""].append(v)
    return Producao(exemplo, {f: dict(m) for f, m in versoes.items()}, dict(componentes))


@dataclass
class Mudanca:
    numero: str
    titulo: str | None
    estado: str
    item_configuracao: str | None
    versao: str | None
    planejado_em: date | None
    dominio: str
    exemplo: bool


def mudancas_planejadas(conn: sqlite3.Connection, parametros: ParametrosAgenda, resp: Responsaveis,
                        origens_exemplo: Collection[str]) -> list[Mudanca]:
    """As mudanças do ServiceNow ainda não implantadas, fora dos estados encerrados."""
    exemplo = leitura_interna(conn, "servicenow", "mudancas", origens_exemplo)
    if exemplo is None:
        return []
    mudancas = []
    for m in conn.execute("SELECT * FROM servicenow_mudanca WHERE implantado_em IS NULL ORDER BY planejado_em, numero"):
        if normalizar(m["estado"]) in parametros.estados_mudanca_encerrada:
            continue
        dominio = resp.do_componente(m["item_configuracao"]).dominio
        mudancas.append(Mudanca(m["numero"], m["titulo"], m["estado"], m["item_configuracao"], m["versao"],
                                dia(m["planejado_em"]), dominio, exemplo))
    return mudancas


def verificar_marco(familia: str | None, versao: str | None, descricao: str, prod: Producao) -> tuple[bool | None, str]:
    """(concluída, motivo) pela versão em produção da família, como o cruzamento: só a mesma major conta, porque o
    marco extraído do informe pode citar a versão de outra API da mesma família. O marco que proíbe uma versão
    (`RE_PROIBE`) fica concluído quando todas as marcas estão acima dela; os outros, quando todas estão nela ou acima.
    None quando não dá para verificar."""
    if prod.exemplo is None:
        return None, "sem o catálogo interno para conferir a versão em produção"
    exigida = versao_tupla(versao) if versao and "-" not in versao else None
    if not familia or exigida is None:
        return None, "o marco não traz a família e a versão para conferir"
    marcas = prod.versoes.get(familia)
    if not marcas:
        return None, f"nenhum componente da {familia} em produção no catálogo interno"
    proibe = bool(RE_PROIBE.search(descricao or ""))
    maiores = {marca: max(v for v in vs if v[0] == exigida[0]) for marca, vs in marcas.items()
               if any(v[0] == exigida[0] for v in vs)}
    if not maiores:
        return None, f"nenhuma versão {exigida[0]}.x da {familia} em produção"
    atrasadas = sorted(_versao_texto(v) for v in maiores.values() if (v <= exigida if proibe else v < exigida))
    if atrasadas:
        verbo = "deixa de valer" if proibe else "é exigida"
        return False, f"a {familia} está na {atrasadas[0]} em produção, e a {_versao_texto(exigida)} {verbo}"
    menor = min(maiores.values())
    return True, f"a {familia} está na {_versao_texto(menor)} ou acima em produção"


def status_demanda(prazo: date, hoje: date, concluida: bool | None, mudanca: bool) -> str:
    """A regra do status: concluída quando o cruzamento confere a versão em produção; atrasada com o prazo vencido;
    em andamento com mudança planejada no ServiceNow; em risco com o prazo a menos de 15 dias, sem mudança; no prazo
    depois disso. O marco vencido que não dá para conferir fica sem verificação."""
    if concluida:
        return "concluida"
    if prazo < hoje:
        return "atrasada" if concluida is False else "sem_verificacao"
    if mudanca:
        return "em_andamento"
    if (prazo - hoje).days < DIAS_EM_RISCO:
        return "em_risco"
    return "no_prazo"


def _mudanca_da_demanda(familia: str | None, versao: str | None, prod: Producao,
                        mudancas: Sequence[Mudanca]) -> Mudanca | None:
    """A mudança planejada num componente da família que leva a versão exigida (ou acima, na mesma major); sem
    versão no marco, qualquer mudança planejada da família."""
    if not familia:
        return None
    nomes = prod.componentes.get(familia, set())
    exigida = versao_tupla(versao) if versao else None
    for m in mudancas:
        if m.item_configuracao not in nomes:
            continue
        if exigida is None:
            return m
        v = versao_tupla(m.versao)
        if v is not None and v[0] == exigida[0] and v >= exigida:
            return m
    return None


def demandas(conn: sqlite3.Connection, dominios: ConfigDominios, hoje: date, de: date, ate: date,
             prod: Producao, mudancas: Sequence[Mudanca]) -> list[dict]:
    """Os marcos com prazo, sem os descartados, juntos quando repetem a família, a versão e o prazo (ou, sem versão,
    o texto e o prazo). Entram os de prazo entre `de` e `ate` e os vencidos antes de `de` que seguem atrasados."""
    grupos: dict[tuple, list[sqlite3.Row]] = defaultdict(list)
    for m in conn.execute(
            "SELECT m.*, i.numero, i.url, i.data_envio FROM marco_regulatorio m JOIN informe i ON i.id = m.informe_id "
            "WHERE m.status <> 'descartado' AND m.prazo IS NOT NULL AND m.prazo <= ? "
            "ORDER BY i.data_envio DESC, i.id DESC, m.id", (ate.isoformat(),)):
        if dia(m["prazo"]) is None:
            continue
        chave = (("versao", m["familia_api"] or "", m["versao_exigida"], m["prazo"]) if m["versao_exigida"]
                 else ("texto", "", normalizar(m["descricao"]), m["prazo"]))
        grupos[chave].append(m)
    prazos_da_versao: dict[tuple[str, str], set[str]] = defaultdict(set)
    for tipo, familia, versao, prazo in grupos:
        if tipo == "versao":
            prazos_da_versao[(familia, versao)].add(prazo)
    resultado = []
    for chave, marcos in grupos.items():
        principal = marcos[0]   # o do informe mais recente
        prazo = dia(principal["prazo"])
        familia, versao = principal["familia_api"], principal["versao_exigida"]
        concluida, motivo = verificar_marco(familia, versao, principal["descricao"], prod)
        mudanca = _mudanca_da_demanda(familia, versao, prod, mudancas) if prazo >= hoje else None
        status = status_demanda(prazo, hoje, concluida, mudanca is not None)
        if prazo < de and status != "atrasada":
            continue
        if mudanca is not None and status == "em_andamento":
            planejada = f" para {_dia_br(mudanca.planejado_em)}" if mudanca.planejado_em else ""
            motivo = f"mudança {mudanca.numero} ({mudanca.estado}{planejada})"
        dominio = dominios.dominio_da_familia(familia) if familia else TODOS
        informes = sorted({m["numero"] for m in marcos if m["numero"] is not None})
        alteracoes = []
        if len(marcos) > 1:
            alteracoes.append(f"citada em {len(marcos)} trechos" + (
                f" dos informes {', '.join(f'nº {n}' for n in informes)}" if len(informes) > 1 else ""))
        if versao and (outros := sorted(prazos_da_versao.get((familia or "", versao), set()) - {principal["prazo"]})):
            alteracoes.append("a mesma versão tem outro prazo: " + ", ".join(_dia_br(dia(p)) for p in outros))
        resultado.append({
            "id": principal["id"], "exigencia": principal["descricao"], "versao": versao, "familia": familia,
            "alteracoes": alteracoes, "prazo": prazo.isoformat(), "dias": (prazo - hoje).days,
            "dominio": dominio, "dominio_nome": _nome_dominio(dominios, dominio),
            "status": status, "status_nome": STATUS_DEMANDA[status], "motivo": motivo,
            "revisar": principal["status"] == "revisar",
            "exemplo": bool(prod.exemplo) and concluida is not None or bool(mudanca and mudanca.exemplo),
            "informe": {"numero": principal["numero"], "url": principal["url"], "data": principal["data_envio"]},
        })
    resultado.sort(key=lambda d: (d["prazo"], d["familia"] or "", d["versao"] or "", d["id"]))
    return resultado


# --- planos, certificações e riscos ---------------------------------------------------------------------------------

def entregas_abertas(conn: sqlite3.Connection) -> tuple[list[dict], int, bool]:
    """As entregas pendentes ou atrasadas dos planos em andamento, os planos em andamento e se a tabela de ações já foi
    lida."""
    lido = conn.execute("SELECT 1 FROM plano_adequacao_leitura WHERE id = 1 AND erro IS NULL").fetchone() is not None
    planos = conn.execute("SELECT count(*) FROM plano_adequacao WHERE em_andamento = 1").fetchone()[0]
    entregas = [dict(e) for e in conn.execute(
        "SELECT e.*, p.categoria FROM plano_adequacao_entrega e JOIN plano_adequacao p ON p.chamado = e.chamado "
        "WHERE p.em_andamento = 1 AND e.situacao IN ('pendente', 'atrasada') ORDER BY e.prazo, e.chamado, e.id")]
    return entregas, planos, lido or bool(planos)


def certificacoes_pendentes(conn: sqlite3.Connection, nomes: NomesDeDominio) -> list[dict]:
    pendentes = []
    for c in conn.execute("SELECT * FROM certificacao WHERE situacao IN ('nao_conforme', 'pendente') "
                          "ORDER BY marco_data IS NULL, marco_data, frente, certificacao, marco"):
        pendentes.append({
            "rotulo": rotulo_certificacao(c["frente"], c["certificacao"], c["marco"]), "tipo": c["tipo"],
            "situacao": c["situacao"], "situacao_painel": c["situacao_painel"], "prazo": dia(c["marco_data"]),
            "dominio": nomes.dominio(c["certificacao"], c["frente"]), "visual_id": c["visual_id"],
        })
    return pendentes


def _prazo_do_risco(risco: dict) -> date | None:
    """O prazo mais urgente entre os problemas abertos e os incidentes abertos ligados ao risco."""
    prazos = [dia(p["prazo_regulatorio"]) for p in risco["ligados"]["problemas"] if p["status"] == "aberto"]
    prazos += [dia(i["prazo_regulatorio"]) for i in risco["ligados"]["incidentes"] if not i["resolvido_em"]]
    return min((p for p in prazos if p), default=None)


def riscos_em_tratamento(conn: sqlite3.Connection, parametros: ParametrosAgenda, hoje: date, agora: datetime,
                         origens_exemplo: Collection[str], itens: Sequence[dict]) -> tuple[list[dict], bool | None]:
    """Os riscos abertos do Sentinela e os do Archer fora dos status encerrados, os vencidos primeiro, depois pelo
    prazo; e se o Archer é exemplo (None sem o Archer)."""
    riscos = []
    for r in listar_riscos(conn, FiltrosRiscos(status=("aberto",)), origens_exemplo=origens_exemplo, itens=itens,
                           agora=agora)["riscos"]:
        prazo = _prazo_do_risco(r)
        if r["aceito"]:
            situacao, texto = "aceito", f"Aceito até {_dia_br(dia(r['aceito_ate']))}"
        elif prazo is None:
            situacao, texto = "sem_prazo", "Sem prazo"
        elif prazo < hoje:
            situacao, texto = "vencido", "Prazo vencido"
        else:
            situacao, texto = "no_prazo", "No prazo"
        item = f"item {r['item']}" if r["item"] != "fora_do_manual" else "fora do manual"
        riscos.append({
            "fonte": "sentinela", "fonte_nome": "Sentinela", "id": str(r["id"]), "referencia": f"Risco {r['id']}",
            "titulo": f"{r['titulo']} ({item})", "item": r["item"], "responsavel": r["aceito_por"],
            "prazo": prazo.isoformat() if prazo else None, "dias": (prazo - hoje).days if prazo else None,
            "situacao": situacao, "status": texto, "link": f"#/riscos/{r['id']}", "exemplo": bool(r["exemplo"]),
        })
    archer = leitura_interna(conn, "archer", "riscos", origens_exemplo)
    if archer is not None:
        for r in conn.execute("SELECT * FROM archer_risco ORDER BY prazo, id"):
            if normalizar(r["status"]) in parametros.status_archer_encerrado:
                continue
            prazo = dia(r["prazo"])
            situacao = "sem_prazo" if prazo is None else "vencido" if prazo < hoje else "no_prazo"
            itens_r = json.loads(r["itens"] or "[]")
            riscos.append({
                "fonte": "archer", "fonte_nome": "Archer", "id": r["id"], "referencia": r["id"],
                "titulo": (r["titulo"] or r["descricao"] or "") + (f" (itens {', '.join(itens_r)})" if itens_r else ""),
                "item": None, "responsavel": r["owner"], "prazo": prazo.isoformat() if prazo else None,
                "dias": (prazo - hoje).days if prazo else None, "situacao": situacao,
                "status": r["status"] or "—", "link": None, "exemplo": archer,
            })
    ordem = {"vencido": 0, "no_prazo": 1, "aceito": 2, "sem_prazo": 3}
    riscos.sort(key=lambda r: (ordem[r["situacao"]], r["prazo"] or "9999", r["fonte"], r["referencia"]))
    return riscos, archer


# --- a tela ----------------------------------------------------------------------------------------------------------

def _plural(n: int, um: str, varios: str) -> str:
    return f"{n} {um if n == 1 else varios}"


def _indicador(id_: str, rotulo: str, real: int | float | None, exemplo: int, partes: list[str], dica: str, *,
               formato: str = "contagem", faixa: str = "sem") -> dict:
    """Exemplo e real nunca somam: o valor é o real e o exemplo vai nos detalhes; sem nenhuma parte real, o valor é o
    exemplo, com o selo."""
    so_exemplo = real is None and exemplo > 0
    return {"id": id_, "rotulo": rotulo, "valor": exemplo if so_exemplo else real, "formato": formato,
            "exemplo": so_exemplo, "faixa": "sem" if so_exemplo else faixa, "detalhes": partes, "dica": dica}


def agenda(conn: sqlite3.Connection, dominios: ConfigDominios, parametros: ParametrosAgenda, filtros: FiltrosGlobais,
           agora: datetime, *, origens_exemplo: Collection[str] = (), itens: Sequence[dict] = ()) -> dict:
    hoje = agora.astimezone(FUSO).date()
    de, ate = hoje - timedelta(days=filtros.dias), hoje + timedelta(days=filtros.dias)
    resp = Responsaveis(conn)
    prod = producao(conn, origens_exemplo)
    mudancas = [m for m in mudancas_planejadas(conn, parametros, resp, origens_exemplo)
                if _no_filtro(m.dominio, filtros.dominio)]
    lista_demandas = [d for d in demandas(conn, dominios, hoje, de, ate, prod, mudancas)
                      if _no_filtro(d["dominio"], filtros.dominio)]
    entregas, planos, planos_lidos = entregas_abertas(conn)
    certificacoes = [c for c in certificacoes_pendentes(conn, NomesDeDominio(dominios))
                     if _no_filtro(c["dominio"], filtros.dominio)]
    riscos, archer = riscos_em_tratamento(conn, parametros, hoje, agora, origens_exemplo, itens)

    # indicadores
    indicadores = []
    mud_real = [m for m in mudancas if not m.exemplo]
    mud_exemplo = len(mudancas) - len(mud_real)
    partes = [_plural(planos, "plano de adequação em andamento", "planos de adequação em andamento")]
    if mudancas:
        partes.append(_plural(len(mud_real), "mudança planejada", "mudanças planejadas") if mud_real else
                      f"{_plural(mud_exemplo, 'mudança planejada', 'mudanças planejadas')} de exemplo, fora da conta")
    real = (planos if planos_lidos else 0) + len(mud_real) if planos_lidos or mud_real else None
    indicadores.append(_indicador(
        "entregas", "Entregas em andamento", real, mud_exemplo, partes,
        "Os planos de adequação em andamento (Acompanhamento de Cronograma) e as mudanças do ServiceNow ainda não "
        "implantadas, fora dos estados encerrados. A mudança fica no domínio do componente dela."))

    atrasadas = [e for e in entregas if e["situacao"] == "atrasada"]
    dem_atrasadas = [d for d in lista_demandas if d["status"] == "atrasada"]
    dem_real = [d for d in dem_atrasadas if not d["exemplo"]]
    vencidos = [r for r in riscos if r["situacao"] == "vencido"]
    risco_real = [r for r in vencidos if not r["exemplo"]]
    exemplo_bloq = (len(dem_atrasadas) - len(dem_real)) + (len(vencidos) - len(risco_real))
    partes = [_plural(len(atrasadas), "entrega de plano atrasada", "entregas de plano atrasadas"),
              _plural(len(dem_real), "demanda atrasada", "demandas atrasadas"),
              _plural(len(risco_real), "risco vencido", "riscos vencidos")]
    if exemplo_bloq:
        partes.append(f"{exemplo_bloq} de exemplo, fora da conta")
    real_bloq = len(atrasadas) + len(dem_real) + len(risco_real)   # o núcleo sempre tem a parte real dos riscos
    indicadores.append(_indicador(
        "bloqueios", "Bloqueios", real_bloq, exemplo_bloq, partes,
        "As entregas atrasadas dos planos de adequação em andamento, as demandas regulatórias com o prazo vencido e a "
        "versão em produção atrás da exigida e os riscos abertos com o prazo vencido (no Sentinela, o prazo do "
        "incidente ou do problema ligado; o risco aceito não conta).",
        faixa="vermelho" if real_bloq else "verde"))

    pendentes = [e for e in entregas if e["situacao"] == "pendente"]
    chamados = {e["chamado"] for e in entregas}
    indicadores.append(_indicador(
        "acoes", "Planos de ação abertos", len(entregas) if planos_lidos else None, 0,
        [f"{_plural(len(pendentes), 'pendente', 'pendentes')} e {_plural(len(atrasadas), 'atrasada', 'atrasadas')}, "
         f"em {_plural(len(chamados), 'plano', 'planos')}"] if planos_lidos else [],
        "As ações (entregas) do cronograma dos planos de adequação em andamento que não foram concluídas nem "
        "canceladas. O painel repete as ações do chamado em cada item monitorado, e a conta também.",
        faixa=("amarelo" if atrasadas else "verde") if planos_lidos else "sem"))

    dias_pendentes = [(d - hoje).days for e in pendentes if (d := dia(e["prazo"])) is not None and d >= hoje]
    dias_atraso = [(hoje - d).days for e in atrasadas if (d := dia(e["prazo"])) is not None]
    media = round(sum(dias_pendentes) / len(dias_pendentes), 1) if dias_pendentes else None
    partes = []
    if dias_atraso:
        partes.append(f"{_plural(len(dias_atraso), 'atrasada', 'atrasadas')} há "
                      f"{round(sum(dias_atraso) / len(dias_atraso))} dias em média")
    indicadores.append(_indicador(
        "prazo_medio", "Prazo médio das ações", media, 0, partes,
        "A média dos dias que faltam até a data final das ações pendentes dos planos de adequação em andamento; as "
        f"atrasadas ficam de fora da média. Abaixo de {DIAS_EM_RISCO} dias, fica em atenção.",
        formato="dias", faixa="sem" if media is None else "amarelo" if media < DIAS_EM_RISCO else "verde"))

    # linha do tempo
    eventos = []
    for d in lista_demandas:
        if d["status"] in ("concluida", "sem_verificacao"):
            continue
        titulo = d["exigencia"] if not d["versao"] else f"{d['familia'] or 'API'} {d['versao']}: {d['exigencia']}"
        eventos.append({"tipo": "marco", "data": d["prazo"], "titulo": titulo, "dominio": d["dominio"],
                        "dominio_nome": d["dominio_nome"], "situacao": d["status"], "situacao_nome": d["status_nome"],
                        "exemplo": d["exemplo"], "link": None})
    por_entrega: dict[tuple, list[dict]] = defaultdict(list)
    for e in entregas:
        por_entrega[(e["prazo"], e["chamado"], e["item"] or e["item_texto"], e["situacao"])].append(e)
    for (prazo, chamado, item, situacao), grupo in por_entrega.items():
        d = dia(prazo)
        if d is None or (d > ate) or (d < de and situacao != "atrasada"):
            continue
        link = f"#/manual/{grupo[0]['item']}" if grupo[0]["item"] else None
        eventos.append({"tipo": "entrega", "data": d.isoformat(),
                        "titulo": f"Chamado {chamado} · {item}: "
                                  f"{_plural(len(grupo), 'entrega', 'entregas')} do plano de adequação",
                        "dominio": TODOS, "dominio_nome": NOME_TODOS, "situacao": situacao,
                        "situacao_nome": "Atrasada" if situacao == "atrasada" else "Pendente", "exemplo": False,
                        "link": link})
    for c in certificacoes:
        if c["prazo"] is not None and c["prazo"] > ate:
            continue
        eventos.append({"tipo": "certificacao", "data": c["prazo"].isoformat() if c["prazo"] else None,
                        "titulo": f"{c['rotulo']}: {TIPOS_CERTIFICACAO[c['tipo']]} "
                                  f"{SITUACOES_CERTIFICACAO[c['situacao']].lower()}",
                        "dominio": c["dominio"], "dominio_nome": _nome_dominio(dominios, c["dominio"]),
                        "situacao": c["situacao"], "situacao_nome": SITUACOES_CERTIFICACAO[c["situacao"]],
                        "exemplo": False, "link": f"#/fontes/coletas/certificacoes/{c['visual_id']}"})
    for r in riscos:
        d = dia(r["prazo"])
        if d is None or d > ate or (d < de and r["situacao"] != "vencido"):
            continue
        eventos.append({"tipo": "risco", "data": r["prazo"], "titulo": f"{r['referencia']} · {r['titulo']}",
                        "dominio": TODOS, "dominio_nome": NOME_TODOS, "situacao": r["situacao"],
                        "situacao_nome": r["status"], "exemplo": r["exemplo"], "link": r["link"]})
    for e in eventos:
        e["tipo_nome"] = TIPOS_EVENTO[e["tipo"]]
        e["dias"] = (date.fromisoformat(e["data"]) - hoje).days if e["data"] else None
    eventos.sort(key=lambda e: (e["data"] is None, e["data"] or "", list(TIPOS_EVENTO).index(e["tipo"]), e["titulo"]))

    informes = conn.execute("SELECT count(DISTINCT informe_id) FROM marco_regulatorio "
                            "WHERE status <> 'descartado'").fetchone()[0]
    return {
        "periodo": filtros.periodo, "dominio": filtros.dominio, "hoje": hoje.isoformat(), "inicio": de.isoformat(),
        "fim": ate.isoformat(), "dias_em_risco": DIAS_EM_RISCO, "indicadores": indicadores,
        "linha_do_tempo": eventos, "demandas": lista_demandas, "riscos": riscos,
        "status_demanda": [{"id": k, "nome": v} for k, v in STATUS_DEMANDA.items()],
        "fontes": {"informes": informes, "producao": None if prod.exemplo is None else "exemplo" if prod.exemplo
                   else "real", "mudancas": "exemplo" if any(m.exemplo for m in mudancas) else
                   "real" if mudancas else None, "archer": None if archer is None else "exemplo" if archer else "real",
                   "planos": planos_lidos},
    }


def criar_router(abrir_conexao: Callable[[], sqlite3.Connection], dominios: ConfigDominios,
                 parametros: ParametrosAgenda, *, origens_exemplo: Callable[[sqlite3.Connection], Collection[str]],
                 itens_manual: Callable[[sqlite3.Connection], Sequence[dict]] = lambda conn: (),
                 relogio: Callable[[], datetime] | None = None) -> APIRouter:
    router = APIRouter()

    @router.get("/api/agenda")
    def tela(periodo: str | None = None, dominio: str | None = None) -> dict:
        """A tela Agenda e roadmap regulatório (#60): respeita o período (o horizonte) e o domínio."""
        filtros = filtros_globais(dominios, periodo, dominio)
        agora = relogio() if relogio else datetime.now(UTC)
        conn = abrir_conexao()
        try:
            return agenda(conn, dominios, parametros, filtros, agora, origens_exemplo=origens_exemplo(conn),
                          itens=itens_manual(conn))
        finally:
            conn.close()

    return router
