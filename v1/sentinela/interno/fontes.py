"""As quatro fontes internas do Dream Bank (#20), lidas dos exports em `data/interno/<fonte>/` (ver `base.py`).

- `catalogo_interno`: o CMDB dos componentes de software, alimentado pelo ADX. Um componente por rota, com a versão,
  a squad (owner), a hierarquia e o OpenAPI exposto. O backoffice é unificado (#55): sem marca, o componente atende
  todas as marcas; com marca, só ela, ligada à do diretório pelo nome (`parametros.marcas` traduz o nome do CMDB). A
  família vem da API da rota (`/open-banking/<api>/v<n>`) nos endpoints do diretório.
- `dynatrace`: as métricas por rota e dia (requisições, erros, disponibilidade e latência) e os problemas. O
  problema aberto vira incidente do item 2.1; a rota abaixo da meta de disponibilidade no último dia vira aviso.
- `servicenow`: os incidentes e as mudanças. O incidente aberto vira incidente a triar; a mudança diz quando cada
  versão subiu, e o cruzamento a usa.
- `archer`: os riscos corporativos (id, título, descrição, owner, prazo e status), ligados aos itens do manual por
  `parametros.vinculos` ou pela coluna `itens` do export. O prazo vencido e o item com risco aberto no Sentinela sem risco corporativo viram aviso.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from datetime import datetime

from pydantic import Field

from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte
from sentinela.dominios import Responsaveis, componentes_fora_do_catalogo, rotas_sem_responsavel
from sentinela.interno.base import (
    TODAS_AS_MARCAS,
    Arquivo,
    ColetorArquivos,
    Contrato,
    Dia,
    DiaOpcional,
    InstanteOpcional,
    Inteiro,
    InteiroOpcional,
    NumeroOpcional,
    ParametrosArquivos,
    Texto,
    TextoOpcional,
    api_da_rota,
    normalizar,
    rota_de,
    substituir,
)
from sentinela.nucleo import Deteccao

LISTADOS_NO_CARTAO = 4


def _dia_br(iso: str | None) -> str:
    d = (iso or "")[:10]
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if len(d) == 10 else "—"


def _mais(avisos: list[str], textos: list[str], resto: str) -> None:
    """Os primeiros textos e, se sobrar, um "mais N"."""
    avisos += textos[:LISTADOS_NO_CARTAO]
    if len(textos) > LISTADOS_NO_CARTAO:
        avisos.append(resto.format(n=len(textos) - LISTADOS_NO_CARTAO))


# --- referências do diretório -------------------------------------------------------------------------------------

def familias_por_api(conn: sqlite3.Connection) -> dict[str, str]:
    """A família do diretório de cada API (`/open-banking/<api>/v<n>`), pela URL dos endpoints de todas as marcas.
    Com mais de uma, fica a mais frequente."""
    contagem: dict[str, Counter] = {}
    for linha in conn.execute("SELECT familia_api, url FROM marca_endpoint WHERE url <> ''"):
        if api := api_da_rota(rota_de(linha["url"])):
            contagem.setdefault(api, Counter())[linha["familia_api"]] += 1
    return {api: c.most_common(1)[0][0] for api, c in contagem.items()}


def marcas_dream_bank(conn: sqlite3.Connection) -> dict[str, str]:
    """{nome normalizado: id} das marcas do Dream Bank listadas no diretório."""
    return {normalizar(linha["nome"]): linha["id"] for linha in conn.execute(
        "SELECT id, nome FROM marca WHERE eh_dream_bank = 1 AND listada = 1")}


# --- catálogo interno (CMDB) ---------------------------------------------------------------------------------------

class Componente(Contrato):
    componente: Texto
    rota: Texto
    versao: Texto
    marca: TextoOpcional = None             # #55: vazia = todas as marcas (backoffice unificado)
    metodo: TextoOpcional = None
    ambiente: TextoOpcional = None
    owner: TextoOpcional = None             # a squad dona do componente
    sistema: TextoOpcional = None
    openapi: TextoOpcional = None
    atualizado_em: InstanteOpcional = None
    bu: TextoOpcional = None                # #55: a BU e a hierarquia, de N1 (topo) a N5 (gestor da squad)
    n1: TextoOpcional = None
    n2: TextoOpcional = None
    n3: TextoOpcional = None
    n4: TextoOpcional = None
    n5: TextoOpcional = None


class ParametrosCatalogoInterno(ParametrosArquivos):
    ambientes_producao: list[str] = Field(default_factory=lambda: ["producao", "produção", "production", "prd",
                                                                   "prod"])
    marcas: dict[str, str] = Field(default_factory=dict)   # nome no CMDB -> nome da marca no diretório
    responsaveis: Responsaveis = Field(default_factory=Responsaveis)   # #55: só na config local


SITUACOES_COMPONENTE = {
    "sem_marca": {"texto": "Marca sem par", "classe": "atencao", "dica": "A marca do CMDB não está no diretório"},
    "sem_familia": {"texto": "API sem par", "classe": "atencao",
                    "dica": "A API da rota não aparece nos endpoints do diretório"},
    "producao": {"texto": "Em produção", "classe": "ok"},
    "fora": {"texto": "Fora de produção", "classe": "neutro", "dica": "O ambiente não é de produção"},
}
COLUNAS_COMPONENTE = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("rota", "Rota", "codigo"),
    secoes.coluna("metodo", "Método"),
    secoes.coluna("versao", "Versão"),
    secoes.coluna("marca", "Marca"),
    secoes.coluna("familia_api", "Família"),
    secoes.coluna("owner", "Squad"),
    secoes.coluna("ambiente", "Ambiente"),
]


class ColetorCatalogoInterno(ColetorArquivos):
    arquivos = (Arquivo("componentes", "Componentes", Componente),)
    modelo_parametros = ParametrosCatalogoInterno
    mapa = None   # #55: reconstrói o mapa de domínios e responsáveis; ligado por coletores.ligar_mapa

    def depois_de_gravar(self, conn: sqlite3.Connection, agora: datetime) -> None:
        if self.mapa is not None:
            self.mapa(conn, agora)

    def gravar(self, conn: sqlite3.Connection, arquivo: str, registros: list, agora: datetime) -> tuple[int, int]:
        producao = {normalizar(a) for a in self.parametros.ambientes_producao}
        traducao = {normalizar(k): v for k, v in self.parametros.marcas.items()}
        marcas = marcas_dream_bank(conn)
        familias = familias_por_api(conn)
        linhas = []
        for c in registros:
            rota = rota_de(c.rota)
            api = api_da_rota(rota)
            marca_id = marcas.get(normalizar(traducao.get(normalizar(c.marca), c.marca))) if c.marca else None
            linhas.append((c.componente, rota, api, (c.metodo or "").upper() or None, c.versao.lstrip("vV"), c.marca,
                           marca_id, familias.get(api) if api else None, c.ambiente,
                           int(c.ambiente is None or normalizar(c.ambiente) in producao), c.owner, c.sistema,
                           c.openapi, c.atualizado_em, c.bu, c.n1, c.n2, c.n3, c.n4, c.n5))
        colunas = ("componente", "rota", "api", "metodo", "versao", "marca", "marca_id", "familia_api", "ambiente",
                   "producao", "owner", "sistema", "openapi", "atualizado_em", "bu", "n1", "n2", "n3", "n4", "n5")
        return substituir(conn, "interno_componente", ("componente", "rota", "metodo", "marca"), colunas, linhas)

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        linhas = conn.execute("SELECT * FROM interno_componente").fetchall()
        em_producao = [c for c in linhas if c["producao"]]
        avisos: list[str] = []
        sem_marca = sorted({c["marca"] for c in em_producao if c["marca"] and c["marca_id"] is None})
        _mais(avisos, [f'Marca "{m}" do CMDB sem par no diretório: confira o nome em parametros.marcas'
                       for m in sem_marca], "Mais {n} marcas do CMDB sem par no diretório")
        sem_familia = sorted({c["api"] or c["rota"] for c in em_producao if c["familia_api"] is None})
        _mais(avisos, [f"{a}: API sem par nos endpoints do diretório" for a in sem_familia],
              "Mais {n} APIs sem par nos endpoints do diretório")
        observacoes = [
            f"{secoes.plural(len(em_producao), 'componente', 'componentes')} em produção, em "
            f"{secoes.plural(len({c['api'] for c in em_producao if c['api']}), 'API', 'APIs')}",
        ]
        if restritos := [c for c in em_producao if c["marca"]]:
            observacoes.append(f"{secoes.plural(len(restritos), 'linha restrita', 'linhas restritas')} a uma marca; "
                               "as demais atendem todas as marcas (backoffice unificado)")
        else:
            observacoes.append("Backoffice unificado: os componentes atendem todas as marcas")
        if fora := len(linhas) - len(em_producao):
            observacoes.append(f"{secoes.plural(fora, 'componente fora', 'componentes fora')} de produção")
        _mais(avisos, [f"Componente {c} da config não está no catálogo interno"
                       for c in componentes_fora_do_catalogo(conn, self.parametros.responsaveis)],
              "Mais {n} componentes da config fora do catálogo interno")
        sem_responsavel, rotas = rotas_sem_responsavel(conn)
        lacunas = []
        if sem_responsavel:
            lacunas.append(f"{secoes.plural(sem_responsavel, 'rota', 'rotas')} do diretório sem responsável: "
                           "ligue o componente em parametros.responsaveis da config local")
        return self.metricas_base(conn, cobertura=(rotas - sem_responsavel, rotas) if rotas else None,
                                  componentes=len(linhas), em_producao=len(em_producao), avisos=avisos,
                                  observacoes=observacoes, lacunas=lacunas)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        itens = []
        for c in conn.execute("SELECT * FROM interno_componente ORDER BY marca, rota, metodo"):
            if not c["producao"]:
                situacao = "fora"
            elif c["marca"] and c["marca_id"] is None:
                situacao = "sem_marca"
            elif c["familia_api"] is None:
                situacao = "sem_familia"
            else:
                situacao = "producao"
            itens.append({"id": str(c["id"]), "nome": c["componente"], "situacao": situacao, "erro": None,
                          "rota": c["rota"], "metodo": c["metodo"], "versao": c["versao"],
                          "marca": c["marca"] or TODAS_AS_MARCAS,
                          "familia_api": c["familia_api"], "owner": c["owner"], "ambiente": c["ambiente"],
                          "sistema": c["sistema"], "openapi": c["openapi"],
                          **{campo: c[campo] for campo in ("bu", "n1", "n2", "n3", "n4", "n5")}})
        return secoes.visao(
            rotulo_item="Componente", situacoes=SITUACOES_COMPONENTE, colunas=COLUNAS_COMPONENTE, itens=itens,
            detalhe=True, tabelas=[self.tabela_leituras(conn)], observacao=self.observacao_tela(),
            indicadores=[
                secoes.indicador("Componentes", len(itens)),
                secoes.indicador("Em produção", sum(1 for i in itens if i["situacao"] != "fora")),
                secoes.indicador("APIs", len({i["rota"].split("/")[2] for i in itens if i["rota"].count("/") > 2})),
                secoes.indicador("Marca sem par", secoes.contar(itens, "sem_marca"), None,
                                 secoes.contar(itens, "sem_marca") > 0),
                secoes.indicador("API sem par", secoes.contar(itens, "sem_familia"), None,
                                 secoes.contar(itens, "sem_familia") > 0),
            ])

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        detalhe = super().item_operacional(conn, item_id, agora)
        if detalhe is not None:
            item = detalhe["item"]
            detalhe["ficha"] = [secoes.campo_ficha("Sistema", item["sistema"]),
                                secoes.campo_ficha("OpenAPI exposto", item["openapi"], "codigo"),
                                secoes.campo_ficha("BU", item.get("bu")),
                                *(secoes.campo_ficha(campo.upper(), item.get(campo))
                                  for campo in ("n1", "n2", "n3", "n4", "n5"))]
        return detalhe


# --- Dynatrace ------------------------------------------------------------------------------------------------------

class MetricaRota(Contrato):
    dia: Dia
    rota: Texto
    requisicoes: Inteiro
    erros: InteiroOpcional = None
    metodo: TextoOpcional = None
    servico: TextoOpcional = None
    disponibilidade: NumeroOpcional = None
    latencia_p95_ms: NumeroOpcional = None


class ProblemaDynatrace(Contrato):
    problema: Texto
    titulo: Texto
    status: Texto
    severidade: TextoOpcional = None
    inicio: InstanteOpcional = None
    fim: InstanteOpcional = None
    rota: TextoOpcional = None
    servico: TextoOpcional = None


class ParametrosDynatrace(ParametrosArquivos):
    item: str = "2.1"                       # item do Manual de Monitoramento dos problemas
    meta_disponibilidade: float = 99.5      # %: abaixo disto no último dia, a rota vira aviso
    status_abertos: list[str] = Field(default_factory=lambda: ["open", "aberto", "active", "ativo"])


SITUACOES_ROTA = {
    "abaixo": {"texto": "Abaixo da meta", "classe": "erro", "dica": "Disponibilidade abaixo da meta no último dia"},
    "sem_trafego": {"texto": "Sem tráfego", "classe": "atencao", "dica": "Nenhuma requisição no último dia"},
    "ok": {"texto": "Na meta", "classe": "ok"},
}
COLUNAS_ROTA = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("metodo", "Método"),
    secoes.coluna("servico", "Serviço"),
    secoes.coluna("dia", "Dia", "data"),
    secoes.coluna("requisicoes", "Requisições", "numero"),
    secoes.coluna("disponibilidade", "Disponibilidade (%)", "numero"),
    secoes.coluna("latencia_p95_ms", "Latência p95 (ms)", "numero"),
]
COLUNAS_PROBLEMA = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("severidade", "Severidade"),
    secoes.coluna("rota", "Rota", "codigo"),
    secoes.coluna("inicio", "Início", "data_hora"),
    secoes.coluna("fim", "Fim", "data_hora"),
]
SITUACOES_PROBLEMA = {"aberto": {"texto": "Aberto", "classe": "erro"},
                      "encerrado": {"texto": "Encerrado", "classe": "neutro"}}


class ColetorDynatrace(ColetorArquivos):
    arquivos = (Arquivo("metricas", "Métricas por rota", MetricaRota),
                Arquivo("problemas", "Problemas", ProblemaDynatrace))
    modelo_parametros = ParametrosDynatrace

    def gravar(self, conn: sqlite3.Connection, arquivo: str, registros: list, agora: datetime) -> tuple[int, int]:
        if arquivo == "metricas":
            linhas: dict[tuple, tuple] = {}
            for m in registros:
                erros = m.erros or 0
                disponibilidade = m.disponibilidade
                if disponibilidade is None and m.requisicoes:
                    disponibilidade = round(100 * (1 - erros / m.requisicoes), 4)
                chave = (m.dia, rota_de(m.rota), (m.metodo or "").upper())
                linhas[chave] = (*chave, m.servico, m.requisicoes, erros, disponibilidade, m.latencia_p95_ms)
            colunas = ("dia", "rota", "metodo", "servico", "requisicoes", "erros", "disponibilidade",
                       "latencia_p95_ms")
            return substituir(conn, "dynatrace_metrica", ("dia", "rota", "metodo"), colunas, list(linhas.values()))
        abertos = {normalizar(s) for s in self.parametros.status_abertos}
        linhas_p = {p.problema: (p.problema, p.titulo, p.severidade, p.status, int(normalizar(p.status) in abertos),
                                 p.inicio, p.fim, rota_de(p.rota) if p.rota else None, p.servico) for p in registros}
        colunas = ("id", "titulo", "severidade", "status", "aberto", "inicio", "fim", "rota", "servico")
        return substituir(conn, "dynatrace_problema", "id", colunas, list(linhas_p.values()))

    def retratos(self, conn: sqlite3.Connection, agora: datetime) -> list[tuple[str, list[Deteccao]]]:
        if self.leituras(conn).get("problemas") is None:
            return []
        deteccoes = []
        for p in conn.execute("SELECT * FROM dynatrace_problema WHERE aberto = 1 ORDER BY id"):
            partes = [f"Problema {p['id']} aberto no Dynatrace"]
            if p["severidade"]:
                partes.append(f"severidade {p['severidade']}")
            if p["inicio"]:
                partes.append(f"desde {_dia_br(p['inicio'])}")
            deteccoes.append(Deteccao(
                origem=self.fonte_id, rota=f"{p['rota'] or p['servico'] or 'sem rota'} · {p['id']}", tipo="problema_dynatrace",
                titulo=p["titulo"], nome=f"{p['id']}: {p['titulo']}", descricao=", ".join(partes),
                evidencia_tipo="dynatrace_problema", evidencia_id=p["id"], item=self.parametros.item,
                referencia=f"dynatrace:{p['id']}", ocorrido_em=p["inicio"]))
        return [(f"{self.fonte_id}:problemas", deteccoes)]

    def _ultimo_dia(self, conn: sqlite3.Connection) -> tuple[str | None, list[sqlite3.Row]]:
        (dia,) = conn.execute("SELECT max(dia) FROM dynatrace_metrica").fetchone()
        if dia is None:
            return None, []
        return dia, conn.execute("SELECT * FROM dynatrace_metrica WHERE dia = ? ORDER BY rota, metodo",
                                 (dia,)).fetchall()

    def _situacao(self, linha: sqlite3.Row) -> str:
        if not linha["requisicoes"]:
            return "sem_trafego"
        abaixo = linha["disponibilidade"] is not None and linha["disponibilidade"] < self.parametros.meta_disponibilidade
        return "abaixo" if abaixo else "ok"

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        dia, linhas = self._ultimo_dia(conn)
        avisos: list[str] = []
        abaixo = [linha for linha in linhas if self._situacao(linha) == "abaixo"]
        _mais(avisos, [f"{linha['rota']}: {linha['disponibilidade']:.2f}% de disponibilidade em {_dia_br(dia)} "
                       f"(meta {self.parametros.meta_disponibilidade}%)" for linha in abaixo],
              "Mais {n} rotas abaixo da meta de disponibilidade")
        (abertos,) = conn.execute("SELECT count(*) FROM dynatrace_problema WHERE aberto = 1").fetchone()
        observacoes = []
        if dia:
            requisicoes = sum(linha["requisicoes"] for linha in linhas)
            observacoes.append(f"Último dia: {_dia_br(dia)}, {secoes.plural(len(linhas), 'rota', 'rotas')} e "
                               f"{secoes.plural(requisicoes, 'requisição', 'requisições')}")
        observacoes.append(f"{secoes.plural(abertos, 'problema aberto', 'problemas abertos')} no Dynatrace")
        return self.metricas_base(conn, rotas=len(linhas), abaixo_da_meta=len(abaixo), problemas_abertos=abertos,
                                  avisos=avisos, observacoes=observacoes)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        dia, linhas = self._ultimo_dia(conn)
        itens = [{"id": f"{linha['rota']}|{linha['metodo']}", "nome": linha["rota"], "situacao": self._situacao(linha),
                  "erro": None, "metodo": linha["metodo"] or None, "servico": linha["servico"], "dia": linha["dia"],
                  "requisicoes": linha["requisicoes"], "disponibilidade": linha["disponibilidade"],
                  "latencia_p95_ms": linha["latencia_p95_ms"]} for linha in linhas]
        problemas = [{"id": p["id"], "nome": f"{p['id']}: {p['titulo']}",
                      "situacao": "aberto" if p["aberto"] else "encerrado", "erro": None,
                      "severidade": p["severidade"], "rota": p["rota"] or p["servico"], "inicio": p["inicio"],
                      "fim": p["fim"]}
                     for p in conn.execute("SELECT * FROM dynatrace_problema ORDER BY aberto DESC, inicio DESC")]
        return secoes.visao(
            rotulo_item="Rota", situacoes=SITUACOES_ROTA, colunas=COLUNAS_ROTA, itens=itens,
            observacao=self.observacao_tela(),
            tabelas=[secoes.tabela("Problemas", COLUNAS_PROBLEMA, problemas, vazio="Nenhum problema no export.",
                                   situacoes=SITUACOES_PROBLEMA, rotulo_item="Problema"),
                     self.tabela_leituras(conn)],
            indicadores=[
                secoes.indicador("Rotas no último dia", len(itens), _dia_br(dia) if dia else None),
                secoes.indicador("Abaixo da meta", secoes.contar(itens, "abaixo"),
                                 f"{self.parametros.meta_disponibilidade}% de disponibilidade",
                                 secoes.contar(itens, "abaixo") > 0),
                secoes.indicador("Sem tráfego", secoes.contar(itens, "sem_trafego")),
                secoes.indicador("Problemas abertos", sum(1 for p in problemas if p["situacao"] == "aberto"), None,
                                 any(p["situacao"] == "aberto" for p in problemas)),
            ])


# --- ServiceNow ----------------------------------------------------------------------------------------------------

class IncidenteServiceNow(Contrato):
    numero: Texto
    titulo: Texto
    estado: Texto
    descricao: TextoOpcional = None
    prioridade: TextoOpcional = None
    aberto_em: InstanteOpcional = None
    resolvido_em: InstanteOpcional = None
    grupo: TextoOpcional = None
    item_configuracao: TextoOpcional = None
    categoria: TextoOpcional = None


class Mudanca(Contrato):
    numero: Texto
    estado: Texto
    titulo: TextoOpcional = None
    item_configuracao: TextoOpcional = None
    versao: TextoOpcional = None
    implantado_em: InstanteOpcional = None
    planejado_em: InstanteOpcional = None


class ParametrosServiceNow(ParametrosArquivos):
    item: str | None = None                 # item do manual dos incidentes; vazio fica fora do manual
    estados_encerrados: list[str] = Field(default_factory=lambda: [
        "resolved", "closed", "canceled", "cancelled", "resolvido", "fechado", "encerrado", "cancelado"])


SITUACOES_INCIDENTE_SN = {"aberto": {"texto": "Aberto", "classe": "atencao"},
                          "encerrado": {"texto": "Encerrado", "classe": "neutro"}}
COLUNAS_INCIDENTE_SN = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("titulo", "Título"),
    secoes.coluna("estado", "Estado"),
    secoes.coluna("prioridade", "Prioridade"),
    secoes.coluna("item_configuracao", "Item de configuração"),
    secoes.coluna("grupo", "Grupo"),
    secoes.coluna("aberto_em", "Aberto em", "data_hora"),
    secoes.coluna("resolvido_em", "Resolvido em", "data_hora"),
]
COLUNAS_MUDANCA = [
    secoes.coluna("estado", "Estado"),
    secoes.coluna("item_configuracao", "Item de configuração"),
    secoes.coluna("versao", "Versão"),
    secoes.coluna("implantado_em", "Implantada em", "data_hora"),
]


class ColetorServiceNow(ColetorArquivos):
    arquivos = (Arquivo("incidentes", "Incidentes", IncidenteServiceNow),
                Arquivo("mudancas", "Mudanças", Mudanca))
    modelo_parametros = ParametrosServiceNow

    def gravar(self, conn: sqlite3.Connection, arquivo: str, registros: list, agora: datetime) -> tuple[int, int]:
        encerrados = {normalizar(e) for e in self.parametros.estados_encerrados}
        if arquivo == "incidentes":
            linhas = {i.numero: (i.numero, i.titulo, i.descricao, i.estado,
                                 int(normalizar(i.estado) not in encerrados and i.resolvido_em is None), i.prioridade,
                                 i.aberto_em, i.resolvido_em, i.grupo, i.item_configuracao, i.categoria)
                      for i in registros}
            colunas = ("numero", "titulo", "descricao", "estado", "aberto", "prioridade", "aberto_em", "resolvido_em",
                       "grupo", "item_configuracao", "categoria")
            return substituir(conn, "servicenow_incidente", "numero", colunas, list(linhas.values()))
        linhas_m = {m.numero: (m.numero, m.titulo, m.estado, m.item_configuracao,
                               m.versao.lstrip("vV") if m.versao else None, m.implantado_em, m.planejado_em)
                    for m in registros}
        colunas = ("numero", "titulo", "estado", "item_configuracao", "versao", "implantado_em", "planejado_em")
        return substituir(conn, "servicenow_mudanca", "numero", colunas, list(linhas_m.values()))

    def retratos(self, conn: sqlite3.Connection, agora: datetime) -> list[tuple[str, list[Deteccao]]]:
        if self.leituras(conn).get("incidentes") is None:
            return []
        deteccoes = []
        for i in conn.execute("SELECT * FROM servicenow_incidente WHERE aberto = 1 ORDER BY numero"):
            partes = [f"Incidente {i['numero']} aberto no ServiceNow ({i['estado']})"]
            if i["prioridade"]:
                partes.append(f"prioridade {i['prioridade']}")
            if i["grupo"]:
                partes.append(f"grupo {i['grupo']}")
            deteccoes.append(Deteccao(
                origem=self.fonte_id, rota=f"{i['item_configuracao'] or i['categoria'] or 'sem item de configuração'} · {i['numero']}",
                tipo="incidente_servicenow", titulo=i["titulo"], nome=f"{i['numero']}: {i['titulo']}",
                descricao=", ".join(partes), evidencia_tipo="servicenow_incidente", evidencia_id=i["numero"],
                triar=True, item=self.parametros.item, referencia=f"servicenow:{i['numero']}",
                ocorrido_em=i["aberto_em"]))
        return [(f"{self.fonte_id}:incidentes", deteccoes)]

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        (abertos, total) = conn.execute("SELECT coalesce(sum(aberto), 0), count(*) FROM servicenow_incidente"
                                        ).fetchone()
        (mudancas, implantadas) = conn.execute("SELECT count(*), count(implantado_em) FROM servicenow_mudanca"
                                               ).fetchone()
        observacoes = [f"{secoes.plural(total, 'incidente', 'incidentes')} no export, {abertos} "
                       f"{'aberto' if abertos == 1 else 'abertos'}",
                       f"{secoes.plural(mudancas, 'mudança', 'mudanças')}, {implantadas} com a data de implantação"]
        return self.metricas_base(conn, incidentes=total, abertos=abertos, mudancas=mudancas, observacoes=observacoes)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        itens = [{"id": i["numero"], "nome": i["numero"], "situacao": "aberto" if i["aberto"] else "encerrado",
                  "erro": None, **{k: i[k] for k in ("titulo", "estado", "prioridade", "item_configuracao", "grupo",
                                                     "aberto_em", "resolvido_em", "descricao", "categoria")}}
                 for i in conn.execute("SELECT * FROM servicenow_incidente ORDER BY aberto_em DESC, numero DESC")]
        mudancas = [{"id": m["numero"], "nome": f"{m['numero']}: {m['titulo']}" if m["titulo"] else m["numero"],
                     "situacao": None, "erro": None, **{k: m[k] for k in ("estado", "item_configuracao", "versao",
                                                                          "implantado_em")}}
                    for m in conn.execute("SELECT * FROM servicenow_mudanca ORDER BY implantado_em DESC, numero DESC "
                                          "LIMIT 100")]
        return secoes.visao(
            rotulo_item="Incidente", situacoes=SITUACOES_INCIDENTE_SN, colunas=COLUNAS_INCIDENTE_SN, itens=itens,
            detalhe=True, observacao=self.observacao_tela(),
            tabelas=[secoes.tabela("Mudanças (as 100 mais recentes)", COLUNAS_MUDANCA, mudancas,
                                   vazio="Nenhuma mudança no export.", rotulo_item="Mudança"),
                     self.tabela_leituras(conn)],
            indicadores=[
                secoes.indicador("Incidentes", len(itens)),
                secoes.indicador("Abertos", secoes.contar(itens, "aberto"), None, secoes.contar(itens, "aberto") > 0),
                secoes.indicador("Mudanças", conn.execute("SELECT count(*) FROM servicenow_mudanca").fetchone()[0]),
            ])

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        detalhe = super().item_operacional(conn, item_id, agora)
        if detalhe is not None:
            item = detalhe["item"]
            detalhe["ficha"] = [secoes.campo_ficha("Categoria", item["categoria"]),
                                secoes.campo_ficha("Descrição", item["descricao"])]
        return detalhe


# --- Archer ---------------------------------------------------------------------------------------------------------

class RiscoArcher(Contrato):
    id: Texto
    descricao: Texto
    owner: TextoOpcional = None
    prazo: DiaOpcional = None
    titulo: TextoOpcional = None
    status: TextoOpcional = None
    itens: TextoOpcional = None              # itens do manual no próprio export, separados por vírgula ou ";"


class ParametrosArcher(ParametrosArquivos):
    vinculos: dict[str, list[str]] = Field(default_factory=dict)   # id do risco no Archer -> itens do manual
    status_encerrados: list[str] = Field(default_factory=lambda: [
        "closed", "fechado", "encerrado", "mitigado", "aceito", "cancelado"])


SITUACOES_RISCO_ARCHER = {
    "vencido": {"texto": "Prazo vencido", "classe": "erro"},
    "sem_prazo": {"texto": "Sem prazo", "classe": "atencao"},
    "no_prazo": {"texto": "No prazo", "classe": "ok"},
    "encerrado": {"texto": "Encerrado", "classe": "neutro"},
}
COLUNAS_RISCO_ARCHER = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("titulo", "Título"),
    secoes.coluna("owner", "Owner"),
    secoes.coluna("prazo", "Prazo", "data"),
    secoes.coluna("status", "Status no Archer"),
    secoes.coluna("itens", "Itens do manual", "lista"),
]


def coberto(item: str, ligados: set[str]) -> bool:
    """O item ligado no Archer cobre os subitens: "2.1" cobre "2.1 I" e "2.1 II"."""
    return any(item == ligado or item.startswith(ligado + " ") for ligado in ligados)


class ColetorArcher(ColetorArquivos):
    arquivos = (Arquivo("riscos", "Riscos corporativos", RiscoArcher),)
    modelo_parametros = ParametrosArcher

    def gravar(self, conn: sqlite3.Connection, arquivo: str, registros: list, agora: datetime) -> tuple[int, int]:
        vinculos = {normalizar(k): v for k, v in self.parametros.vinculos.items()}
        linhas = {}
        for r in registros:
            itens = set(vinculos.get(normalizar(r.id), []))
            itens |= {i.strip() for i in re.split(r"[;,]", r.itens or "") if i.strip()}
            linhas[r.id] = (r.id, r.titulo, r.descricao, r.owner, r.prazo, r.status,
                            json.dumps(sorted(itens), ensure_ascii=False))
        colunas = ("id", "titulo", "descricao", "owner", "prazo", "status", "itens")
        return substituir(conn, "archer_risco", "id", colunas, list(linhas.values()))

    def _situacao(self, risco: sqlite3.Row, hoje: str) -> str:
        if risco["status"] and normalizar(risco["status"]) in {normalizar(s) for s in self.parametros.status_encerrados}:
            return "encerrado"
        if not risco["prazo"]:
            return "sem_prazo"
        return "vencido" if risco["prazo"] < hoje else "no_prazo"

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        hoje = agora.date().isoformat()
        riscos = conn.execute("SELECT * FROM archer_risco ORDER BY prazo, id").fetchall()
        avisos: list[str] = []
        vencidos = [r for r in riscos if self._situacao(r, hoje) == "vencido"]
        _mais(avisos, [f"Risco {r['id']}" + (f" ({r['owner']})" if r["owner"] else "") +
                       f": prazo vencido em {_dia_br(r['prazo'])}" for r in vencidos],
              "Mais {n} riscos corporativos com o prazo vencido")
        ligados = {item for r in riscos if self._situacao(r, hoje) != "encerrado" for item in json.loads(r["itens"])}
        sem_archer = [linha["item"] for linha in conn.execute(
            "SELECT DISTINCT item FROM risco WHERE status = 'aberto' AND exemplo = 0 ORDER BY item")
            if not coberto(linha["item"], ligados) and linha["item"] != "fora_do_manual"]
        if riscos:
            _mais(avisos, [f"Item {item}: risco aberto no Sentinela sem risco corporativo no Archer"
                           for item in sem_archer], "Mais {n} itens com risco aberto sem risco corporativo no Archer")
        observacoes = [f"{secoes.plural(len(riscos), 'risco corporativo', 'riscos corporativos')}, "
                       f"{sum(1 for r in riscos if json.loads(r['itens']))} ligados a itens do manual"]
        return self.metricas_base(conn, riscos=len(riscos), vencidos=len(vencidos), avisos=avisos,
                                  observacoes=observacoes)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        hoje = agora.date().isoformat()
        itens = [{"id": r["id"], "nome": r["id"], "situacao": self._situacao(r, hoje), "erro": None,
                  "titulo": r["titulo"], "owner": r["owner"], "prazo": r["prazo"], "status": r["status"],
                  "itens": json.loads(r["itens"]), "descricao": r["descricao"]}
                 for r in conn.execute("SELECT * FROM archer_risco ORDER BY prazo, id")]
        return secoes.visao(
            rotulo_item="Risco", situacoes=SITUACOES_RISCO_ARCHER, colunas=COLUNAS_RISCO_ARCHER, itens=itens,
            detalhe=True, tabelas=[self.tabela_leituras(conn)], observacao=self.observacao_tela(),
            indicadores=[
                secoes.indicador("Riscos corporativos", len(itens)),
                secoes.indicador("Prazo vencido", secoes.contar(itens, "vencido"), None,
                                 secoes.contar(itens, "vencido") > 0),
                secoes.indicador("Ligados ao manual", sum(1 for i in itens if i["itens"]),
                                 "pela coluna itens ou por parametros.vinculos"),
            ])

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        detalhe = super().item_operacional(conn, item_id, agora)
        if detalhe is not None:
            detalhe["ficha"] = [secoes.campo_ficha("Descrição", detalhe["item"]["descricao"])]
        return detalhe
