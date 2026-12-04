"""As certificações e as publicações de API do Dream Bank (#44), por certificação e marco, pelo dashboard "Painel Geral
de Certificações" do QuickSight, lido do que a #11 já exportou, sem rede. Fonte `certificacoes`.

O painel tem uma aba por frente (Pagamentos V5.0.0, JSR, CIBA, FAPI, dados abertos, contas e cartão...). As tabelas
lidas têm a coluna Conglomerado, uma linha por conglomerado, e três tipos de coluna:
- execução: os pares "(marco)" e "(hoje)" de cada marco (M.50, M.100, A2...), com Conforme, Não Conforme ou N/A;
- publicação: Publicado, Aguardando publicação ou N/A;
- conformidade da publicação: Conforme ou Não Conforme, com o motivo ("Antes das 19h").

A coluna "(marco)" vem sempre preenchida: todo marco listado já passou. Por isso a execução não conforme hoje vira
incidente; com a data do marco no futuro, só aviso. Todo incidente leva o item 2.2 I do Manual de Monitoramento: os
marcos intermediários da certificação e a publicação das versões de API (#37). Do ecossistema ficam só os totais por
certificação (conglomerados avaliados e conformes), nunca o nome de outra instituição.
"""

from __future__ import annotations

import csv
import logging
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.manual.coletor import _plural
from sentinela.nucleo import Deteccao
from sentinela.quicksight.leitura import (
    ErroPainel,
    VisualCsv,
    dashboard_por_nome,
    data_iso,
    inteiro,
    iterar_linhas,
    normalizar,
    visuais_exportados,
)
from sentinela.service_desk.mqd_fvp import GRUPO, TAMANHO_DESCRICAO, _milhar, limpar

log = logging.getLogger(__name__)

PAINEL = "Painel Geral de Certificações"
DIAS_AVISO = 30
EXEMPLOS_LISTADOS = 3
ITEM_VERSOES = "2.2 I"             # os marcos da certificação e a publicação das versões de API (alíneas a e b)
TIPOS = ("execucao", "publicacao", "conformidade")
TIPO_INCIDENTE = {"execucao": "certificacao_nao_conforme", "publicacao": "publicacao_pendente",
                  "conformidade": "publicacao_nao_conforme"}
# A pior situação manda quando o Dream Bank tem mais de uma linha na tabela.
GRAVIDADE = {"nao_aplica": 0, "conforme": 1, "pendente": 2, "nao_conforme": 3}
FALHAS = ("nao_conforme", "pendente")
NOME_TIPO = {"execucao": "Execução", "publicacao": "Publicação", "conformidade": "Conformidade da publicação"}

# Colunas que identificam a linha (nunca são certificação) e as tabelas de detalhe, que ficam de fora.
IDENTIDADE = {"conglomerado", "marca", "org_id", "orgid", "instituicao", "cong_parent_name",
              "authorisation server code"}
DETALHE = {"test_name", "modulo", "modulos"}
VALORES_PUBLICACAO = {"publicado", "aguardando publicacao", "nao publicado", "n/a"}

RE_SUFIXO = re.compile(
    r"\s*(?:\(\s*(?P<marco>marco)(?P<data>[^)]*)\)|\(\s*(?:situa\w*\s+do\s+marco\s+)?hoje\s*\)|-\s*hoje)\s*$", re.I)
RE_MARCO = re.compile(r"(?:^|\s)(?:marco\s+)?(?:m\.?\s?(?P<m>\d+|a)|(?P<a>a\d))(?=\s|$)", re.I)
RE_STATUS = re.compile(r"^(?:status|statua)\b\s*", re.I)
RE_TITULO_EXECUCAO = re.compile(r"^(?:status|acompanhamento)\s+de\s+execu[cç][aã]o\s+por\s+certifica[cç][aã]o\s*",
                                re.I)
RE_TABELA = re.compile(r"(?:status|acompanhamento)\s+(?:de\s+)?(?:execu|publica)|^publica", re.I)
RE_FRENTE = re.compile(r"^\s*(?:certifica[cç][aã]o|publica[cç][aã]o)\s*-\s*", re.I)
RE_PUBLICACAO = re.compile(r"^publica\w*\s*(?:(?:de|da|do)\s+)?(?:api\b\s*)?(?:-\s*)?", re.I)
RE_TITULO_PUBLICACAO = re.compile(r"^(?:status\s+de\s+)?publica[cç][aã]o\s+(?:da\s+)?api\b\s*(.*)$", re.I)
RE_SO_VERSAO = re.compile(r"^v?\d+(?:\.\d+)*(?:[-.][\w.]+)?$")
RE_DATA = re.compile(r"\d{2}/\d{2}/\d{4}")
RE_COLUNA_DE_DATA = re.compile(r"\b(?:data|hora|dt)\b|^dt_")


# --- textos ----------------------------------------------------------------------

def frente_da_aba(aba: str) -> str:
    """'Certificação - API de Empréstimos' vira 'API de Empréstimos'; 'Publicação - Pagamentos...', 'Pagamentos...'."""
    return RE_FRENTE.sub("", " ".join(aba.split())) or aba


def api_do_titulo(titulo: str) -> str | None:
    """'STATUS DE EXECUÇÃO POR CERTIFICAÇÃOAPI de Empréstimos v2.6.0' vira 'API de Empréstimos v2.6.0'."""
    texto = " ".join(titulo.split())
    achado = RE_TITULO_EXECUCAO.match(texto)
    resto = texto[achado.end():] if achado else ""
    return resto if resto.casefold().startswith("api") else None


def separar_coluna(coluna: str) -> tuple[str, str, str | None, str | None] | None:
    """(papel, texto da certificação, marco, data do marco) da coluna de execução: 'Status M100 (marco)' vira
    ('marco', '', 'M.100', None); 'Contas (personal) v1.1.0 m100 (hoje)', ('hoje', 'Contas (personal) v1.1.0',
    'M.100', None); 'Marco A1 (marco 23/09/2026)', ('marco', '', 'A1', '2026-09-23'). Fora de um par, None."""
    coluna = " ".join(coluna.split())
    sufixo = RE_SUFIXO.search(coluna)
    if sufixo is None:
        return None
    papel = "marco" if sufixo.group("marco") else "hoje"
    data = RE_DATA.search(sufixo.group("data") or "")
    haste = coluna[:sufixo.start()]
    achado = RE_MARCO.search(haste)
    marco = None
    if achado is not None:
        marco = f"M.{achado.group('m').upper()}" if achado.group("m") else achado.group("a").upper()
        haste = f"{haste[:achado.start()]} {haste[achado.end():]}"
    texto = RE_STATUS.sub("", " ".join(haste.split())).strip(" -")
    return papel, texto, marco, data_iso(data.group()) if data else None


def nome_da_publicacao(coluna: str) -> str:
    """'Publicação API v2.6.0' vira 'v2.6.0'; 'Publicação de Contas v2.5.1', 'Contas v2.5.1'; 'Publicação', ''."""
    return RE_PUBLICACAO.sub("", " ".join(coluna.split())).strip(" -")


def publicacao_do_titulo(titulo: str) -> str:
    """'STATUS DE PUBLICAÇÃO DA API Dados Cadastrais' vira 'Dados Cadastrais'; 'Publicação API Câmbio v1.1.0',
    'Câmbio v1.1.0'; sem nada depois de "API", ''."""
    achado = RE_TITULO_PUBLICACAO.match(" ".join(titulo.split()))
    return achado.group(1).strip(" -") if achado else ""


def rotulo(frente: str, certificacao: str, marco: str | None = None) -> str:
    """'API de Empréstimos v2.6.0 · M.100'; 'Contas e Cartão de Crédito · Contas v2.5.0 · M.50'; a versão sozinha
    vai junto da frente ('API de Empréstimos v2.7'), e a parte da frente fica sozinha ('Dados Cadastrais')."""
    nome_frente, nome = normalizar(frente), normalizar(certificacao)
    versao = bool(RE_SO_VERSAO.match(nome))
    if not nome or nome == nome_frente or (versao and nome in nome_frente):
        base = frente
    elif nome_frente in nome or nome in nome_frente:
        base = certificacao
    elif versao:
        base = f"{frente} {certificacao}"
    else:
        base = f"{frente} · {certificacao}"
    return f"{base} · {marco}" if marco else base


def situacao_da_execucao(texto: str | None) -> str | None:
    valor = normalizar(texto)
    if valor in ("", "n/a"):
        return "nao_aplica"
    if valor == "conforme":
        return "conforme"
    if valor.startswith("nao conforme"):
        return "nao_conforme"
    return None


def situacao_da_publicacao(texto: str | None) -> str | None:
    valor = normalizar(texto)
    if valor in ("", "n/a"):
        return "nao_aplica"
    if valor == "publicado":
        return "conforme"
    if valor.startswith("aguardando") or valor.startswith("nao publicado"):
        return "pendente"
    return None


def situacao_da_conformidade(texto: str | None) -> str | None:
    valor = normalizar(texto)
    if valor in ("", "n/a"):
        return "nao_aplica"
    if valor.startswith("conforme"):
        return "conforme"
    if valor.startswith("nao conforme"):
        return "nao_conforme"
    return None


SITUACAO = {"execucao": situacao_da_execucao, "publicacao": situacao_da_publicacao,
            "conformidade": situacao_da_conformidade}


def _dia(data: str | None) -> str:
    return f"{data[8:10]}/{data[5:7]}/{data[:4]}" if data else "sem data"


def _cabecalho_original(arquivo: Path) -> dict[str, str]:
    """A coluna em minúsculas (como `iterar_linhas` devolve) para o nome como o painel escreve."""
    with arquivo.open(encoding="utf-8-sig", newline="") as aberto:
        primeira = next(csv.reader(aberto), [])
    return {coluna.strip().casefold(): " ".join(coluna.split()) for coluna in primeira}


# --- leitura das tabelas ----------------------------------------------------------

@dataclass(frozen=True)
class Coluna:
    """Uma certificação (ou publicação) da tabela: a coluna de hoje e, na execução, a do marco."""
    tipo: str
    certificacao: str
    hoje: str
    marco: str | None = None
    marco_data: str | None = None
    no_marco: str | None = None


@dataclass
class Certificacao:
    visual_id: str
    aba: str
    frente: str
    tipo: str
    certificacao: str
    marco: str | None
    marco_data: str | None
    situacao: str
    situacao_marco: str | None
    situacao_painel: str | None
    testes_necessarios: int | None
    testes_sucesso: int | None
    testes_falha: int | None
    testes_nunca: int | None
    linhas: int
    linhas_pendentes: int
    ecossistema_avaliados: int
    ecossistema_conformes: int

    @property
    def rotulo(self) -> str:
        return rotulo(self.frente, self.certificacao, self.marco)


@dataclass
class LeituraTabela:
    visual: VisualCsv
    certificacoes: list[Certificacao] = field(default_factory=list)
    linhas: int = 0
    linhas_dream_bank: int = 0
    nao_entendidas: int = 0
    erro: str | None = None


def tabela_de_certificacao(visual: VisualCsv) -> bool:
    """O visual sem cabeçalho no CSV cujo título é de tabela de execução ou publicação."""
    return not any(visual.colunas) and bool(RE_TABELA.search(" ".join(visual.nome.split())))


def colunas_da_tabela(visual: VisualCsv, linhas: list[dict[str, str]]) -> list[Coluna]:
    """As certificações da tabela, pelas colunas: os pares de execução, as de publicação (pelo nome, pelo título do
    visual ou pelos valores) e as de conformidade da publicação."""
    if "conglomerado" not in visual.colunas or DETALHE & {normalizar(c) for c in visual.colunas}:
        return []
    originais = _cabecalho_original(visual.arquivo)
    frente = frente_da_aba(visual.aba)
    pares: dict[tuple[str, str | None], dict] = {}
    usadas: set[str] = set()
    for chave in visual.colunas:
        separada = separar_coluna(originais.get(chave, chave))
        if separada is None:
            continue
        papel, texto, marco, data = separada
        par = pares.setdefault((normalizar(texto), marco), {"texto": texto, "marco": marco, "data": None})
        par[f"coluna_{papel}"] = chave
        par["data"] = par["data"] or data
        usadas.add(chave)
    colunas = []
    titulo_api = api_do_titulo(visual.nome)
    for par in pares.values():
        if "coluna_hoje" not in par:
            continue
        texto = par["texto"]
        certificacao = texto if texto and normalizar(texto) not in normalizar(frente) else (titulo_api or frente)
        colunas.append(Coluna("execucao", certificacao, par["coluna_hoje"], par["marco"], par["data"],
                              par.get("coluna_marco")))
    titulo_de_publicacao = "publica" in normalizar(visual.nome)
    publicacoes, conformidades = [], []
    for chave in visual.colunas:
        nome = normalizar(chave)
        if (chave in usadas or nome in IDENTIDADE or RE_COLUNA_DE_DATA.search(nome) or "teste" in nome
                or nome.startswith("qtd")):
            continue
        if "conformidade" in nome:
            conformidades.append(chave)
            continue
        valores = {normalizar(linha.get(chave)) for linha in linhas} - {""}
        if "publica" in nome or titulo_de_publicacao or (valores and valores <= VALORES_PUBLICACAO
                                                          and valores - {"n/a"}):
            publicacoes.append(chave)
    nomes = []
    titulo = publicacao_do_titulo(visual.nome) if len(publicacoes) == 1 else ""
    for chave in publicacoes:
        nome = nome_da_publicacao(originais.get(chave, chave))
        if titulo and normalizar(nome) in normalizar(titulo):
            nome = titulo
        nomes.append(nome or frente)
        colunas.append(Coluna("publicacao", nome or frente, chave))
    for chave in conformidades:
        colunas.append(Coluna("conformidade", nomes[0] if len(nomes) == 1 else frente, chave))
    return colunas


def _contagens(colunas: tuple[str, ...]) -> dict[str, str]:
    """As colunas de testes da tabela de execução: necessários, com sucesso, com falha e nunca executados."""
    achadas: dict[str, str] = {}
    for chave in colunas:
        nome = normalizar(chave)
        if "teste" not in nome:
            continue
        campo = ("testes_necessarios" if "necessari" in nome else "testes_nunca" if "nunca" in nome
                 else "testes_sucesso" if "sucesso" in nome else "testes_falha" if "falha" in nome else None)
        if campo is not None:
            achadas.setdefault(campo, chave)
    return achadas


def _soma(linhas: list[dict[str, str]], chave: str | None) -> int | None:
    if chave is None:
        return None
    valores = [inteiro(linha.get(chave)) for linha in linhas]
    valores = [valor for valor in valores if valor is not None]
    return sum(valores) if valores else None


def ler_tabela(visual: VisualCsv, conglomerados: frozenset[str]) -> LeituraTabela:
    """As certificações do Dream Bank na tabela, com os totais do ecossistema."""
    leitura = LeituraTabela(visual)
    if tabela_de_certificacao(visual):
        leitura.erro = "o CSV veio sem cabeçalho"
        return leitura
    linhas = list(iterar_linhas(visual.arquivo))
    colunas = colunas_da_tabela(visual, linhas)
    if not colunas:
        return leitura
    leitura.linhas = len(linhas)
    do_dream_bank = [linha for linha in linhas if normalizar(linha.get("conglomerado")) in conglomerados]
    leitura.linhas_dream_bank = len(do_dream_bank)
    contagens = _contagens(visual.colunas)
    frente = frente_da_aba(visual.aba)
    for coluna in colunas:
        situacao_de = SITUACAO[coluna.tipo]
        por_conglomerado: dict[str, str] = {}
        for linha in linhas:
            conglomerado = normalizar(linha.get("conglomerado"))
            situacao = situacao_de(linha.get(coluna.hoje))
            if not conglomerado or situacao is None:
                continue
            anterior = por_conglomerado.get(conglomerado, "nao_aplica")
            por_conglomerado[conglomerado] = max(anterior, situacao, key=GRAVIDADE.__getitem__)
        entendidas = []
        for linha in do_dream_bank:
            situacao = situacao_de(linha.get(coluna.hoje))
            if situacao is None:
                leitura.nao_entendidas += 1
            else:
                entendidas.append((situacao, linha))
        if not entendidas:
            continue
        pior, linha_pior = max(entendidas, key=lambda par: GRAVIDADE[par[0]])
        no_marco = [situacao_da_execucao(linha.get(coluna.no_marco)) for linha in do_dream_bank] if coluna.no_marco \
            else []
        no_marco = [situacao for situacao in no_marco if situacao is not None]
        execucao = coluna.tipo == "execucao"
        leitura.certificacoes.append(Certificacao(
            visual_id=visual.id, aba=visual.aba, frente=frente, tipo=coluna.tipo, certificacao=coluna.certificacao,
            marco=coluna.marco, marco_data=coluna.marco_data, situacao=pior,
            situacao_marco=max(no_marco, key=GRAVIDADE.__getitem__) if no_marco else None,
            situacao_painel=linha_pior.get(coluna.hoje) or None,
            **{campo: _soma([linha for _, linha in entendidas], contagens.get(campo)) if execucao else None
               for campo in ("testes_necessarios", "testes_sucesso", "testes_falha", "testes_nunca")},
            linhas=len(entendidas), linhas_pendentes=sum(situacao in FALHAS for situacao, _ in entendidas),
            ecossistema_avaliados=sum(situacao != "nao_aplica" for situacao in por_conglomerado.values()),
            ecossistema_conformes=sum(situacao == "conforme" for situacao in por_conglomerado.values())))
    return leitura


def distinguir_rotulos(leituras: list[LeituraTabela]) -> None:
    """O motor fica com uma detecção por chave: o rótulo repetido no mesmo tipo ganha um número, '... (2)'."""
    vistos: Counter[tuple[str, str]] = Counter()
    for leitura in leituras:
        for c in leitura.certificacoes:
            chave = (c.tipo, normalizar(c.rotulo))
            vistos[chave] += 1
            if vistos[chave] > 1:
                c.certificacao = f"{c.certificacao} ({vistos[chave]})"


def referencias_por_aba(visuais: list[VisualCsv]) -> dict[str, str]:
    """Até quando vai a base de cada aba, pelo visual "Data ingestão de dados" (coluna dt_max_referencia)."""
    referencias = {}
    for visual in visuais:
        if "dt_max_referencia" in visual.colunas:
            for linha in iterar_linhas(visual.arquivo):
                data = data_iso(linha.get("dt_max_referencia"))
                if data:
                    referencias[visual.aba] = max(data, referencias.get(visual.aba, data))
                break
    return referencias


def vencida(certificacao: dict | Certificacao, hoje: str) -> bool:
    """A certificação que vira incidente: a execução não conforme hoje (sem data do marco no futuro), a publicação
    pendente e a conformidade da publicação não conforme."""
    campo = certificacao.__getitem__ if isinstance(certificacao, dict) else certificacao.__getattribute__
    if campo("situacao") not in FALHAS:
        return False
    return campo("tipo") != "execucao" or not campo("marco_data") or campo("marco_data") <= hoje


# --- coletor ----------------------------------------------------------------------

class ParametrosCertificacoes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dashboard: str = Field(PAINEL, min_length=1)                                     # nome no QuickSight
    conglomerados: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1)   # como o painel escreve
    dias_aviso: int = Field(DIAS_AVISO, ge=1, le=365)    # marco a vencer em até N dias vira aviso


class ColetorCertificacoes:
    """As certificações e as publicações de API do Dream Bank, por certificação e marco."""

    exemplo = False
    grupo = GRUPO

    def __init__(self, fonte_id: str, fonte: FonteConfig, *, diretorio: Path | None = None) -> None:
        self.fonte_id = fonte_id
        self.parametros = ParametrosCertificacoes.model_validate(dict(fonte.parametros))
        self.diretorio = diretorio

    def _pasta(self) -> Path:
        return self.diretorio or diretorio_dados()

    def _escopo(self, visual_id: str) -> str:
        return f"{self.fonte_id}:quicksight/{visual_id}"

    # --- coleta

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        """Grava as certificações das tabelas lidas (cada tabela substitui a leitura anterior dela) e devolve um
        retrato por tabela. A tabela que não deu para ler fica com o erro e com as certificações e os incidentes de
        antes; sem o painel, nada muda."""
        informar_progresso("Lendo as certificações do Dream Bank no QuickSight")
        momento = para_iso(agora)
        dashboard = dashboard_por_nome(conn, self.parametros.dashboard)
        try:
            if dashboard is None:
                raise ErroPainel(f'o dashboard "{self.parametros.dashboard}" ainda não apareceu na lista do '
                                 "QuickSight")
            visuais = visuais_exportados(conn, self._pasta(), dashboard["id"])
            if not visuais:
                raise ErroPainel(f'o dashboard "{self.parametros.dashboard}" ainda não foi exportado pelo QuickSight')
            conglomerados = frozenset(normalizar(nome) for nome in self.parametros.conglomerados)
            leituras = []
            for visual in visuais:
                try:
                    leituras.append(ler_tabela(visual, conglomerados))
                except (OSError, UnicodeDecodeError, csv.Error) as erro:
                    falha = LeituraTabela(visual, erro=limpar(str(erro) or type(erro).__name__, TAMANHO_DESCRICAO))
                    leituras.append(falha)
            referencias = referencias_por_aba(visuais)
            distinguir_rotulos(leituras)
        except (ErroPainel, OSError, UnicodeDecodeError, csv.Error) as erro:
            texto = limpar(str(erro) or type(erro).__name__, TAMANHO_DESCRICAO)
            log.warning("Painel de certificações não foi lido: %s", texto)
            conn.execute("INSERT INTO certificacao_painel (id, erro, lido_em) VALUES (1, ?, ?) "
                         "ON CONFLICT (id) DO UPDATE SET erro = excluded.erro, lido_em = excluded.lido_em",
                         (texto, momento))
            return ResultadoColeta()
        tabelas = [leitura for leitura in leituras if leitura.erro or leitura.certificacoes or leitura.linhas]
        self._gravar(conn, tabelas, referencias, dashboard["id"], momento)
        lidas = [leitura for leitura in tabelas if leitura.erro is None]
        return ResultadoColeta(itens_novos=sum(len(leitura.certificacoes) for leitura in lidas),
                               retratos=self._retratos(conn, tabelas, momento[:10]))

    def _gravar(self, conn: sqlite3.Connection, tabelas: list[LeituraTabela], referencias: dict[str, str],
                dashboard_id: str, momento: str) -> None:
        atuais = {leitura.visual.id for leitura in tabelas}
        for (visual_id,) in conn.execute("SELECT visual_id FROM certificacao_tabela").fetchall():
            if visual_id not in atuais:
                conn.execute("DELETE FROM certificacao WHERE visual_id = ?", (visual_id,))
                conn.execute("DELETE FROM certificacao_tabela WHERE visual_id = ?", (visual_id,))
        for leitura in tabelas:
            visual = leitura.visual
            if leitura.erro is None:
                conn.execute("DELETE FROM certificacao WHERE visual_id = ?", (visual.id,))
                conn.executemany(
                    "INSERT INTO certificacao (visual_id, aba, frente, tipo, certificacao, marco, marco_data, "
                    "situacao, situacao_marco, situacao_painel, testes_necessarios, testes_sucesso, testes_falha, "
                    "testes_nunca, linhas, linhas_pendentes, ecossistema_avaliados, ecossistema_conformes, lido_em) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [(c.visual_id, c.aba, c.frente, c.tipo, c.certificacao, c.marco, c.marco_data, c.situacao,
                      c.situacao_marco, c.situacao_painel, c.testes_necessarios, c.testes_sucesso, c.testes_falha,
                      c.testes_nunca, c.linhas, c.linhas_pendentes, c.ecossistema_avaliados,
                      c.ecossistema_conformes, momento) for c in leitura.certificacoes])
            conn.execute(
                "INSERT OR REPLACE INTO certificacao_tabela (visual_id, aba, tabela, linhas, linhas_dream_bank, "
                "certificacoes, nao_entendidas, erro, referencia_em, exportado_em, lido_em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (visual.id, visual.aba, " ".join(visual.nome.split()), leitura.linhas, leitura.linhas_dream_bank,
                 len(leitura.certificacoes), leitura.nao_entendidas, leitura.erro, referencias.get(visual.aba),
                 visual.exportado_em, momento))
        conn.execute("INSERT OR REPLACE INTO certificacao_painel (id, dashboard_id, erro, lido_em) "
                     "VALUES (1, ?, NULL, ?)", (dashboard_id, momento))

    def _retratos(self, conn: sqlite3.Connection, tabelas: list[LeituraTabela],
                  hoje: str) -> list[tuple[str, list[Deteccao]]]:
        """Um escopo por tabela lida, com um incidente por certificação vencida. A tabela com erro não entrega
        retrato; a que saiu do painel, ou deixou de ser de certificação, entrega o retrato vazio."""
        retratos = [(self._escopo(leitura.visual.id),
                     [self._deteccao(c, leitura.visual) for c in leitura.certificacoes if vencida(c, hoje)])
                    for leitura in tabelas if leitura.erro is None]
        vistos = {escopo for escopo, _ in retratos}
        mantidos = {self._escopo(leitura.visual.id) for leitura in tabelas if leitura.erro is not None}
        abertos = conn.execute(
            "SELECT DISTINCT escopo FROM incidente WHERE origem = ? AND exemplo = 0 AND resolvido_em IS NULL "
            "AND escopo LIKE ?", (self.fonte_id, f"{self.fonte_id}:quicksight/%")).fetchall()
        return retratos + [(linha["escopo"], []) for linha in abertos
                           if linha["escopo"] not in vistos | mantidos]

    def _deteccao(self, c: Certificacao, visual: VisualCsv) -> Deteccao:
        rota = c.rotulo
        if c.tipo == "execucao":
            titulo = f"{rota}: certificação não conforme depois do marco"
            if c.testes_necessarios is not None and c.testes_sucesso is not None:
                nome = f"{rota}: {_milhar(c.testes_sucesso)} de {_milhar(c.testes_necessarios)} testes com sucesso"
            else:
                nome = f"{rota}: {c.situacao_painel or 'não conforme'} hoje"
        else:
            titulo = (f"{rota}: publicação da API pendente" if c.tipo == "publicacao"
                      else f"{rota}: publicação fora da regra do painel")
            linhas = f" em {_milhar(c.linhas_pendentes)} de {_milhar(c.linhas)} linhas" if c.linhas > 1 else ""
            nome = f"{rota}: {c.situacao_painel or 'pendente'}{linhas}"
        return Deteccao(origem=self.fonte_id, rota=limpar(rota, 200), tipo=TIPO_INCIDENTE[c.tipo],
                        titulo=limpar(titulo, 300), nome=limpar(nome, 300),
                        descricao=descricao_da_certificacao(c)[:TAMANHO_DESCRICAO], evidencia_tipo="quicksight",
                        evidencia_id=f"{visual.dashboard_id}/{visual.id}", prazo_regulatorio=c.marco_data,
                        item=ITEM_VERSOES,
                        referencia=f"certificacao:{c.tipo}|{rota}", ocorrido_em=c.marco_data)

    # --- métricas

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        """Completude = tabelas de certificação lidas ÷ tabelas de certificação do painel. Aderência = certificações e
        publicações do Dream Bank conformes ÷ avaliadas (sem as que não se aplicam)."""
        hoje = para_iso(agora)[:10]
        estado = conn.execute("SELECT * FROM certificacao_painel WHERE id = 1").fetchone()
        lido = estado is not None and estado["erro"] is None
        tabelas = conn.execute("SELECT * FROM certificacao_tabela ORDER BY aba, tabela").fetchall()
        certificacoes = [dict(linha) for linha in conn.execute("SELECT * FROM certificacao ORDER BY aba, id")]
        lacunas: list[str] = []
        avisos: list[str] = []
        observacoes: list[str] = []
        if estado is None:
            lacunas.append(f'Painel "{self.parametros.dashboard}": ainda não lido')
        elif estado["erro"]:
            lacunas.append(f'Painel "{self.parametros.dashboard}": {estado["erro"]}')
        elif not tabelas:
            lacunas.append(f'Painel "{self.parametros.dashboard}": nenhuma tabela de certificação com a coluna '
                           "Conglomerado")
        for tabela in tabelas:
            onde = f"{tabela['aba']} · {limpar(tabela['tabela'], 80)}"
            if tabela["erro"]:
                lacunas.append(f"{onde}: {tabela['erro']}")
            elif tabela["nao_entendidas"]:
                lacunas.append(f"{onde}: " + _plural(tabela["nao_entendidas"], "situação não entendida",
                                                     "situações não entendidas") + " nas linhas do Dream Bank")
        dashboard = dashboard_por_nome(conn, self.parametros.dashboard)
        if dashboard is not None and not dashboard["ingestao_ativa"]:
            avisos.append(f'O painel "{self.parametros.dashboard}" está com a ingestão desligada na tela Coletas do '
                          "QuickSight: os dados dele não se atualizam")
        avaliadas = [c for c in certificacoes if c["situacao"] != "nao_aplica"]
        conformes = sum(c["situacao"] == "conforme" for c in avaliadas)
        vencidas = [c for c in certificacoes if vencida(c, hoje)]
        a_vencer = [c for c in certificacoes if c["situacao"] in FALHAS and not vencida(c, hoje)]
        limite = (date.fromisoformat(hoje) + timedelta(days=self.parametros.dias_aviso)).isoformat()
        for c in a_vencer:
            dias = (date.fromisoformat(c["marco_data"]) - date.fromisoformat(hoje)).days
            texto = (f"{rotulo(c['frente'], c['certificacao'], c['marco'])}: o marco vence em {_dia(c['marco_data'])} "
                     f"({_plural(dias, 'dia', 'dias')}) e o Dream Bank ainda não está conforme")
            (avisos if c["marco_data"] <= limite else observacoes).append(texto)
        if lido or certificacoes:
            self._observar(certificacoes, tabelas, vencidas, observacoes)
        detalhes = {
            "certificacoes": {tipo: dict(Counter(c["situacao"] for c in certificacoes if c["tipo"] == tipo))
                              for tipo in TIPOS},
            "vencidas": len(vencidas), "a_vencer": len(a_vencer),
            "tabelas": {"lidas": sum(t["erro"] is None for t in tabelas),
                        "com_erro": sum(bool(t["erro"]) for t in tabelas),
                        "sem_dream_bank": sum(t["erro"] is None and not t["linhas_dream_bank"] for t in tabelas)},
            "lacunas": lacunas, "avisos": avisos, "observacoes": observacoes,
        }
        lidas = sum(t["erro"] is None for t in tabelas) if lido else 0
        if avaliadas:
            return MetricasFonte.por_razao(lidas, len(tabelas) or 1, "calculada",
                                           aderencia=conformes / len(avaliadas), detalhes=detalhes)
        return MetricasFonte.por_razao(lidas, len(tabelas) or 1, "contagem", detalhes=detalhes)

    def _observar(self, certificacoes: list[dict], tabelas: list[sqlite3.Row], vencidas: list[dict],
                  observacoes: list[str]) -> None:
        por_tipo = Counter(c["tipo"] for c in certificacoes)
        situacoes = Counter(c["situacao"] for c in certificacoes)
        observacoes.append(
            f"{_plural(por_tipo['execucao'], 'certificação', 'certificações')}, "
            f"{_plural(por_tipo['publicacao'], 'publicação', 'publicações')} e "
            f"{_plural(por_tipo['conformidade'], 'conformidade de publicação', 'conformidades de publicação')} do "
            f"Dream Bank: {_milhar(situacoes['conforme'])} conformes, "
            f"{_milhar(situacoes['nao_conforme'] + situacoes['pendente'])} não conformes ou pendentes "
            f"({_milhar(len(vencidas))} com o marco vencido) e {_milhar(situacoes['nao_aplica'])} sem aplicação")
        depois = [rotulo(c["frente"], c["certificacao"], c["marco"]) for c in certificacoes
                  if c["situacao_marco"] == "nao_conforme" and c["situacao"] == "conforme"]
        if depois:
            observacoes.append("Conformes só depois do marco: " + _lista(depois))
        sem = [f"{t['aba']} · {limpar(t['tabela'], 60)}" for t in tabelas
               if t["erro"] is None and not t["linhas_dream_bank"]]
        if sem:
            observacoes.append(f"O Dream Bank não aparece em {_plural(len(sem), 'tabela', 'tabelas')}: " + _lista(sem))
        referencias = sorted({t["referencia_em"] for t in tabelas if t["referencia_em"]})
        if referencias:
            periodo = (_dia(referencias[0]) if len(referencias) == 1
                       else f"{_dia(referencias[0])} a {_dia(referencias[-1])}")
            observacoes.append(f"Base do painel (data de ingestão das abas): {periodo}")


    # --- tela Coletas (#48)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """Uma linha por tabela de certificação lida, com as certificações do Dream Bank que saíram dela, e a leitura
        do painel inteiro embaixo. Os indicadores contam as certificações que viraram incidente na leitura que as
        gravou (`vencida` no dia do `lido_em`), pelo mesmo critério do retrato."""
        painel = conn.execute("SELECT * FROM certificacao_painel WHERE id = 1").fetchone()
        dashboard = secoes.link_dashboard(conn, painel["dashboard_id"] if painel else None)
        certificacoes = [dict(linha) for linha in conn.execute("SELECT * FROM certificacao ORDER BY id")]
        pendentes = Counter(c["visual_id"] for c in certificacoes if _incidente(c))
        itens = [secoes.leitura_do_painel(
            conn, tabela["visual_id"], tabela["tabela"], tabela, dashboard=dashboard,
            periodo=secoes.periodo(None, tabela["referencia_em"]), linhas_dream_bank=tabela["linhas_dream_bank"],
            certificacoes=tabela["certificacoes"], pendentes=pendentes[tabela["visual_id"]])
            for tabela in conn.execute("SELECT * FROM certificacao_tabela ORDER BY aba, tabela, visual_id")]
        colunas = [*secoes.COLUNAS_LEITURA[:5],
                   secoes.coluna("linhas_dream_bank", "Linhas do Dream Bank", "numero"),
                   secoes.coluna("certificacoes", "Certificações", "numero",
                                 "Certificações, publicações e conformidades do Dream Bank lidas da tabela"),
                   secoes.coluna("pendentes", "Com incidente", "numero",
                                 "Execuções não conformes depois do marco e publicações pendentes ou fora da regra"),
                   secoes.coluna("periodo", "Base até", dica="Data de ingestão da aba no painel"),
                   *secoes.COLUNAS_LEITURA[6:]]
        aplicaveis = [c for c in certificacoes if c["situacao"] != "nao_aplica"]
        execucoes = sum(c["tipo"] == "execucao" and _incidente(c) for c in certificacoes)
        publicacoes = sum(c["tipo"] != "execucao" and _incidente(c) for c in certificacoes)
        a_vencer = sum(c["situacao"] in FALHAS and not _incidente(c) for c in certificacoes)
        visao = secoes.visao_de_leituras(
            itens, rotulo_item="Tabela", colunas=colunas,
            indicadores=[
                secoes.indicador("Certificações do Dream Bank", len(certificacoes),
                                 f"{_milhar(sum(c['situacao'] == 'conforme' for c in aplicaveis))} de "
                                 f"{_milhar(len(aplicaveis))} conformes hoje"),
                secoes.indicador("Execuções não conformes", execucoes,
                                 "depois do marco" + (f"; mais {_milhar(a_vencer)} com o marco a vencer"
                                                      if a_vencer else ""), execucoes > 0),
                secoes.indicador("Publicações pendentes ou fora da regra", publicacoes, None, publicacoes > 0),
            ],
            observacao=(f"A última leitura do painel falhou ({painel['erro']}): as tabelas mostram a leitura anterior."
                        if painel is not None and painel["erro"] else None))
        visao["detalhe"] = True
        leitura = secoes.leitura_do_painel(conn, "painel", f'Painel "{self.parametros.dashboard}"', painel,
                                           dashboard=dashboard)
        visao["tabelas"] = [secoes.tabela("Leitura do painel", secoes.COLUNAS_LEITURA[:2] + [secoes.COLUNAS_LEITURA[7]],
                                          [leitura], situacoes=secoes.SITUACOES_LEITURA, rotulo_item="Painel")]
        return visao

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        """Uma tabela do painel, com as certificações do Dream Bank que saíram dela: a situação no marco e hoje, os
        testes e, do ecossistema, só os totais."""
        detalhe = secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)
        if detalhe is None:
            return None
        linhas = [{
            "id": c["id"], "nome": rotulo(c["frente"], c["certificacao"], c["marco"]), "erro": None,
            "tipo": NOME_TIPO[c["tipo"]], "marco": c["marco"], "marco_data": c["marco_data"],
            "situacao_marco": c["situacao_marco"], "situacao": c["situacao"], "situacao_painel": c["situacao_painel"],
            "incidente": "Sim" if _incidente(c) else None,
            "testes_necessarios": c["testes_necessarios"], "testes_sucesso": c["testes_sucesso"],
            "testes_falha": c["testes_falha"], "testes_nunca": c["testes_nunca"],
            "linhas": (f"{_milhar(c['linhas_pendentes'])} de {_milhar(c['linhas'])} pendentes"
                       if c["linhas_pendentes"] else _milhar(c["linhas"])),
            "ecossistema": (f"{_milhar(c['ecossistema_conformes'])} de {_milhar(c['ecossistema_avaliados'])}"
                            if c["ecossistema_avaliados"] else None),
        } for c in map(dict, conn.execute(
            "SELECT * FROM certificacao WHERE visual_id = ? ORDER BY id", (item_id,)))]
        tabela = conn.execute("SELECT referencia_em FROM certificacao_tabela WHERE visual_id = ?",
                              (item_id,)).fetchone()
        detalhe["ficha"] = [secoes.campo_ficha("Base da aba até", tabela["referencia_em"], "data")]
        detalhe["tabelas"] = [secoes.tabela(
            "Certificações do Dream Bank", COLUNAS_CERTIFICACAO, linhas, situacoes=SITUACOES_CERTIFICACAO,
            rotulo_item="Certificação",
            vazio="O Dream Bank não aparece nesta tabela." if not detalhe["item"]["erro"]
            else "Nenhuma certificação lida desta tabela ainda.")]
        return detalhe


def _incidente(c: dict) -> bool:
    """A certificação que virou incidente na leitura que a gravou: o retrato usa o dia da coleta, o mesmo do
    `lido_em`."""
    return vencida(c, c["lido_em"][:10])


SITUACOES_CERTIFICACAO = {
    "nao_conforme": {"texto": "Não conforme", "classe": "erro"},
    "pendente": {"texto": "Pendente", "classe": "atencao", "dica": "Aguardando publicação ou não publicado"},
    "conforme": {"texto": "Conforme", "classe": "ok"},
    "nao_aplica": {"texto": "Não se aplica", "classe": "neutro"},
}
COLUNAS_CERTIFICACAO = [
    secoes.coluna("tipo", "Tipo"),
    secoes.coluna("marco", "Marco"),
    secoes.coluna("marco_data", "Data do marco", "data"),
    secoes.coluna("situacao_marco", "No marco", "situacao"),
    secoes.coluna("situacao", "Hoje", "situacao"),
    secoes.coluna("situacao_painel", "Como o painel escreve"),
    secoes.coluna("incidente", "Incidente", dica="Vira incidente no item 2.2 I do Manual de Monitoramento"),
    secoes.coluna("testes_necessarios", "Testes necessários", "numero"),
    secoes.coluna("testes_sucesso", "Com sucesso", "numero"),
    secoes.coluna("testes_falha", "Com falha", "numero"),
    secoes.coluna("testes_nunca", "Nunca executados", "numero"),
    secoes.coluna("linhas", "Linhas do Dream Bank", "texto"),
    secoes.coluna("ecossistema", "Ecossistema", dica="Conglomerados conformes (ou com a API publicada) hoje, de "
                  "todos os avaliados na tabela, com o Dream Bank; só os totais"),
]


def _lista(textos: list[str]) -> str:
    resto = len(textos) - EXEMPLOS_LISTADOS
    return "; ".join(textos[:EXEMPLOS_LISTADOS]) + (f" e mais {_milhar(resto)}" if resto > 0 else "")


def descricao_da_certificacao(c: Certificacao) -> str:
    """Hoje e no marco, os testes, as linhas do Dream Bank e o ecossistema, numa linha."""
    partes = []
    if c.tipo == "execucao":
        partes.append(f"Hoje: {c.situacao_painel or 'sem situação'}")
        if c.situacao_marco is not None:
            texto = {"conforme": "conforme", "nao_conforme": "não conforme", "nao_aplica": "não se aplica"}
            partes.append(f"no marco{f' ({_dia(c.marco_data)})' if c.marco_data else ''}: {texto[c.situacao_marco]}")
        if c.testes_necessarios is not None and c.testes_sucesso is not None:
            testes = f"{_milhar(c.testes_sucesso)} de {_milhar(c.testes_necessarios)} testes com sucesso"
            extras = [f"{_milhar(n)} {nome}" for n, nome in ((c.testes_falha, "com falha"),
                                                             (c.testes_nunca, "nunca executados")) if n]
            partes.append(testes + (f" ({', '.join(extras)})" if extras else ""))
        ecossistema = "conformes hoje"
    else:
        partes.append(f"Hoje: {c.situacao_painel or 'sem situação'}"
                      + (f" em {_milhar(c.linhas_pendentes)} de {_milhar(c.linhas)} linhas do Dream Bank"
                         if c.linhas > 1 else ""))
        ecossistema = "com a API publicada" if c.tipo == "publicacao" else "conformes na publicação"
    partes.append(f"no ecossistema, {_milhar(c.ecossistema_conformes)} de "
                  f"{_plural(c.ecossistema_avaliados, 'conglomerado', 'conglomerados')} {ecossistema}")
    partes.append(f"aba {c.aba} do Painel Geral de Certificações")
    return " · ".join(partes)
