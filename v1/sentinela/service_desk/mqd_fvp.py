"""Coletores de MQD e FVP (#10): leem os logs anexados aos chamados do Service Desk.

Não acessam a rede. Usam os chamados e os anexos que o coletor do Service Desk (#9) já
gravou (tabelas `chamado` e `anexo`, arquivos em `data/service_desk/anexos`) e rodam no
grupo dele, logo depois dele na mesma sincronização.

Formatos conferidos nos anexos reais em 17/11/2026:
- MQD: o relatório semanal do Motor de Qualidade de Dados abre um chamado por família de API
  com três CSVs: `endpoints.csv` (ID, FamilyType, Endpoint, Requests, RequestsWithErrors,
  TotalErrors), `endpointDetails.csv` (ID, Field, Error, TotalErrors; o ID `EP-0-1` é do
  endpoint `EP-0`) e `xFapiList.csv` (amostra de x-fapi-interaction-id, ignorada). Só lista
  o que falhou, então a aderência é contagem.
- FVP: um zip com o log do motor de conformidade (`test-log-*.json` e `.html`, com as
  assinaturas `.sig`) e prints. O log lista tudo o que foi verificado (SUCCESS, FAILURE...).
  O JSON é lido primeiro; zip antigo, só com o HTML, é lido pelo HTML.

Cada chamado tem dois escopos. O do log (`mqd:chamado/<id>`, `fvp:chamado/<id>`) traz o log
mais recente do chamado: cada falha distinta vira um incidente. Se a lista de anexos foi lida
e não tem log, o chamado aberto vira o incidente `chamado_sem_log`, a triar (#32), com o título do
chamado; ele sai quando o log chega. Cada falha leva o item do manual, a referência `chamado:<id>`
e o `ocorrido_em` na data do log (ou, sem ela, na abertura do chamado). O chamado conta num card só
(o do Service Desk não o vê). Chamado encerrado, que sumiu ou que saiu da categoria
entrega os retratos vazios, e os incidentes dele são resolvidos. Log que não pôde ser lido
(aguardando download ou com erro) não entrega o retrato do log: o escopo fica como estava.

Só entra no banco o necessário: rota, verificação e mensagem da falha, com e-mails, CPF,
CNPJ e identificadores mascarados. Requisições, respostas, tokens e dados do cliente de
teste ficam só no arquivo.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import sqlite3
import zipfile
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.http_publico import mascarar_emails
from sentinela.nucleo import Deteccao
from sentinela.service_desk.coletor import (
    chamado_aberto,
    na_categoria,
    normalizar_categoria,
    rota_da_categoria,
)

log = logging.getLogger(__name__)

GRUPO = "service_desk"  # mesma fila do coletor do Service Desk: lê o que ele acabou de baixar
FORMATO_MQD = "mqd_csv"
FORMATO_FVP_JSON = "fvp_json"
FORMATO_FVP_HTML = "fvp_html"
EXTENSOES_LOG_FVP = (".zip", ".json", ".html", ".htm")
TIPO_SEM_LOG = "chamado_sem_log"

RESULTADOS_LINHA = frozenset({"SUCCESS", "FAILURE", "WARNING", "INFO", "REVIEW", "SKIPPED", "INTERRUPTED", "FINISHED"})
RESULTADOS_VERIFICACAO = frozenset({"SUCCESS", "FAILURE", "WARNING", "REVIEW"})
RESULTADOS_APROVADOS = frozenset({"PASSED", "WARNING", "REVIEW"})
RESULTADOS_EXECUCAO = ("FAILED", "INTERRUPTED", "UNKNOWN", "REVIEW", "WARNING", "PASSED")  # do pior ao melhor
VERIFICACOES_RESUMO = frozenset({"CheckAmountOfFailures"})  # só repete as falhas anteriores
FALHA_DA_EXECUCAO = {  # tipo, descrição e título (#34, seguido do teste)
    "FAILED": ("execucao_reprovada", "Execução reprovada sem falha detalhada no log",
               "Execuções do FVP reprovadas sem falha detalhada no log"),
    "INTERRUPTED": ("execucao_interrompida", "Execução interrompida antes do fim, sem falha registrada no log",
                    "Execuções do FVP interrompidas sem falha registrada no log"),
    "UNKNOWN": ("execucao_sem_resultado", "Execução sem resultado no log", "Execuções do FVP sem resultado no log"),
}

LIMITE_MEMBRO_ZIP = 200 * 1024 * 1024
AVISOS_GUARDADOS = 20
ERROS_LISTADOS = 3
TAMANHO_TIPO = 200
TAMANHO_DESCRICAO = 300

FORMATOS_LOG = {"mqd_csv": "CSV do MQD", "fvp_json": "JSON do FVP", "fvp_html": "HTML do FVP",
                "pcm_csv": "CSV da PCM"}
SITUACOES_LOG = {
    "erro": {"texto": "Com erro", "classe": "erro", "dica": "O log não pôde ser lido"},
    "aguardando": {"texto": "Aguardando o download", "classe": "atencao",
                   "dica": "O log ainda não foi baixado pelo Service Desk"},
    "nao_lido": {"texto": "Anexos não lidos", "classe": "atencao",
                 "dica": "O Service Desk ainda não leu a lista de anexos do chamado"},
    "lido": {"texto": "Lido", "classe": "ok"},
    "sem_log": {"texto": "Sem log", "classe": "neutro", "dica": "A lista de anexos foi lida e não traz o log"},
}
COLUNAS_LOG = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("titulo", "Título"),
    secoes.coluna("status", "Status no SysAid"),
    secoes.coluna("aberto_em", "Aberto em", "data_hora"),
    secoes.coluna("formato", "Log"),
    secoes.coluna("executado_em", "Execução", "data_hora", "Início da execução (FVP) ou envio do relatório"),
    secoes.coluna("teste", "Teste", dica="FVP: o módulo de teste; MQD: a família da API"),
    secoes.coluna("resultado", "Resultado"),
    secoes.coluna("verificacoes", "Aprovadas", dica="Verificações aprovadas do total (FVP)"),
    secoes.coluna("falhas", "Falhas", "numero", "Incidentes distintos do log"),
    secoes.coluna("nao_entendidas", "Não entendidas", "numero", "Linhas que o leitor não entendeu"),
]
COLUNAS_ANEXO_LOG = [
    secoes.coluna("arquivo", "Arquivo", "codigo"),
    secoes.coluna("enviado_em", "Enviado em", "data_hora"),
    secoes.coluna("baixado", "Baixado"),
    secoes.coluna("log", "Log lido", dica="O anexo de onde veio a leitura"),
    secoes.coluna("erro", "Erro"),
]

RE_URN = re.compile(r"\burn:[^\s'\"/,;)\]}]+", re.I)
RE_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
RE_DOCUMENTO = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b|\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b")
RE_TOKEN_EM_CAMINHO = re.compile(r"(?<=/)(?=[\w-]*\d)[\w-]{12,}")
RE_DIGITOS = re.compile(r"\d{6,}")
# GetAccountsBalancesOASValidatorV2n4 e GetVariableIncomeIdentificationV1n3OASValidator: a versão muda com a suíte.
RE_VERSAO_VALIDADOR = re.compile(r"V\d+(?:n\d+)*(?=OASValidator)|(?<=OASValidator)V\d+(?:n\d+)*")
RE_DESCOBERTA = re.compile(r"https?://[^\s\"'<>&]+/\.well-known/openid-configuration")
RE_URL = re.compile(r"https?://[^\s'\"<>]+")
RE_HOST = re.compile(r"\b(?:[a-z0-9-]+\.)+(?:com|org|net|gov|io)(?:\.br)?\b", re.I)


class ErroLeitura(ValueError):
    """O arquivo é um log, mas não deu para ler (zip ou JSON quebrado, colunas faltando)."""


# --- texto, rota e marca -------------------------------------------------------

def limpar(texto: object, limite: int, *, sem_versao: bool = False) -> str:
    """Texto seguro para o banco e estável para a chave: mascara dados pessoais e identificadores."""
    resultado = mascarar_emails(str(texto))
    resultado = RE_URN.sub("<id>", resultado)
    resultado = RE_UUID.sub("<id>", resultado)
    resultado = RE_DOCUMENTO.sub("<documento>", resultado)
    resultado = RE_TOKEN_EM_CAMINHO.sub("<id>", resultado)
    resultado = RE_DIGITOS.sub("<n>", resultado)
    if sem_versao:
        resultado = RE_VERSAO_VALIDADOR.sub("", resultado)
    return " ".join(resultado.split()).replace("|", "/")[:limite]


def _parece_id(segmento: str) -> bool:
    texto = unquote(segmento)
    return (texto.isdigit() or texto.casefold().startswith("urn:") or bool(RE_UUID.search(texto))
            or (len(texto) >= 12 and any(c.isdigit() for c in texto)))


def rota_da_url(url: str, metodo: str | None = None) -> tuple[str, str | None]:
    """`https://h/marca/open-banking/accounts/v2/accounts/<uuid>?x=1` vira `GET /accounts/v2/accounts/{id}`.

    Devolve também a família da API (o primeiro segmento depois de `open-banking`).
    """
    caminho = urlsplit(url).path if "://" in url else url.split("?", 1)[0]
    open_banking = "/open-banking/" in caminho
    if open_banking:
        caminho = caminho.split("/open-banking/", 1)[1]
    segmentos = ["{id}" if _parece_id(s) else s for s in caminho.split("/") if s]
    familia = segmentos[0] if open_banking and segmentos and segmentos[0] != "{id}" else None
    rota = "/" + "/".join(segmentos)
    if metodo and metodo.strip():
        rota = f"{metodo.strip().upper()} {rota}"
    return limpar(rota, TAMANHO_TIPO), familia


def marca_da_url(url: object) -> str | None:
    """`https://h/orgs/dreambank/.well-known/openid-configuration` vira `dreambank`."""
    if not isinstance(url, str):
        return None
    partes = [p for p in urlsplit(url).path.split("/") if p]
    if ".well-known" not in partes:
        return None
    indice = partes.index(".well-known")
    return limpar(partes[indice - 1].casefold(), 40) if indice > 0 else None


def _sem_url_nem_host(texto: str) -> str:
    """Na mensagem do log, a URL vira a rota e o host some: a mesma falha em marcas diferentes tem a mesma chave."""
    sem_email = mascarar_emails(texto)  # antes do host, que comeria o domínio e deixaria o resto do e-mail
    return RE_HOST.sub("<host>", RE_URL.sub(lambda m: rota_da_url(m.group(0))[0], sem_email))


def _iso_flexivel(texto: object) -> str | None:
    """'2026-06-03T20:45:20.861139242Z' (nanossegundos) em ISO UTC."""
    if not isinstance(texto, str):
        return None
    ajustado = re.sub(r"(\.\d{1,6})\d*", r"\1", texto.strip()).replace("Z", "+00:00")
    try:
        return para_iso(datetime.fromisoformat(ajustado))
    except ValueError:
        return None


def _numero(valor: object) -> int | None:
    try:
        return int(str(valor).strip().replace(".", "").replace(",", ""))
    except ValueError:
        return None


def _milhar(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


def _percentual(parte: int, todo: int) -> str:
    fracao = parte / todo
    return "menos de 0,1%" if 0 < fracao < 0.001 else f"{fracao:.1%}".replace(".", ",")


def _data_br(iso: str | None) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else "data desconhecida"


# --- leitura dos logs ----------------------------------------------------------

@dataclass(frozen=True)
class Falha:
    rota: str
    tipo: str
    descricao: str
    familia_api: str | None = None
    titulo: str = ""  # #34: o nome do grupo, pela causa
    nome: str = ""  # o nome do incidente; vazio usa o título


@dataclass
class Leitura:
    formato: str
    falhas: list[Falha] = field(default_factory=list)
    executado_em: str | None = None
    teste: str | None = None
    marca: str | None = None
    resultado: str | None = None
    verificacoes: int | None = None
    aprovadas: int | None = None
    nao_entendidas: int = 0
    avisos: list[str] = field(default_factory=list)

    def nao_entendeu(self, texto: str) -> None:
        self.nao_entendidas += 1
        if len(self.avisos) < AVISOS_GUARDADOS:
            self.avisos.append(limpar(texto, TAMANHO_DESCRICAO))

    @property
    def falhas_distintas(self) -> int:
        return len({(f.rota, f.tipo) for f in self.falhas})


def _decodificar(conteudo: bytes) -> str:
    try:
        return conteudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        return conteudo.decode("latin-1")


def _linhas_csv(conteudo: bytes) -> tuple[list[dict[str, str]], set[str]]:
    """Linhas com as colunas em minúsculas. Aceita BOM, `;` no lugar de `,` e colunas em outra ordem."""
    texto = _decodificar(conteudo)
    cabecalho = texto.split("\n", 1)[0]
    leitor = csv.DictReader(io.StringIO(texto), delimiter=";" if cabecalho.count(";") > cabecalho.count(",") else ",")
    colunas = {(c or "").strip().casefold() for c in leitor.fieldnames or ()}
    linhas = [
        {(chave or "").strip().casefold(): valor.strip() for chave, valor in linha.items()
         if chave is not None and isinstance(valor, str)}
        for linha in leitor
    ]
    return linhas, colunas


def ler_mqd(detalhes: bytes, endpoints: bytes | None) -> Leitura:
    """Uma falha por linha do `endpointDetails.csv`, com a rota tirada do `endpoints.csv`."""
    leitura = Leitura(FORMATO_MQD)
    linhas, colunas = _linhas_csv(detalhes)
    faltando = [nome for nome in ("ID", "Field", "Error") if nome.casefold() not in colunas]
    if faltando:
        raise ErroLeitura(f"endpointDetails.csv sem a coluna {', '.join(faltando)}")

    pontos: dict[str, dict[str, str]] = {}
    if endpoints is None:
        leitura.nao_entendeu("Sem o endpoints.csv: as falhas ficam sem a rota")
    else:
        linhas_pontos, colunas_pontos = _linhas_csv(endpoints)
        if {"id", "endpoint"} <= colunas_pontos:
            pontos = {linha["id"]: linha for linha in linhas_pontos if linha.get("id")}
        else:
            leitura.nao_entendeu("endpoints.csv sem as colunas ID e Endpoint: as falhas ficam sem a rota")

    familias: set[str] = set()
    for numero, linha in enumerate(linhas, start=2):
        identificador, campo, erro = linha.get("id", ""), linha.get("field", ""), linha.get("error", "")
        if not campo and not erro:
            leitura.nao_entendeu(f"endpointDetails.csv, linha {numero}: sem campo nem erro")
            continue
        ponto = pontos.get(identificador.rsplit("-", 1)[0]) or pontos.get(identificador)
        if ponto is None and pontos:
            leitura.nao_entendeu(f"endpointDetails.csv, linha {numero}: o ID {identificador!r} não está no endpoints.csv")
        rota = limpar((ponto or {}).get("endpoint") or "(endpoint não identificado)", TAMANHO_TIPO)
        familia = (ponto or {}).get("familytype") or None
        if familia:
            familias.add(familia)

        texto = f"{campo}: {erro}" if campo and erro else (campo or erro)
        descricao = f"{texto} em {rota}"
        total = _numero(linha.get("totalerrors", ""))
        if total is not None:
            descricao += f": {_milhar(total)} {'ocorrência' if total == 1 else 'ocorrências'}"
        requisicoes = _numero((ponto or {}).get("requests", ""))
        com_erro = _numero((ponto or {}).get("requestswitherrors", ""))
        if requisicoes and com_erro is not None:
            descricao += (f" ({_milhar(com_erro)} de {_milhar(requisicoes)} requisições com erro, "
                          f"{_percentual(com_erro, requisicoes)})")
        tipo = limpar(texto, TAMANHO_TIPO, sem_versao=True)
        leitura.falhas.append(Falha(
            rota=rota,
            tipo=tipo,
            descricao=limpar(descricao, TAMANHO_DESCRICAO),
            familia_api=familia,
            titulo=limpar(f"Erro de qualidade de dados em {rota}: {tipo}", TAMANHO_DESCRICAO),
        ))
    leitura.teste = ", ".join(sorted(familias)) or None
    return leitura


def _processar_entradas(leitura: Leitura, entradas: Iterable[object]) -> None:
    """Uma falha por linha FAILURE, com a rota da última requisição HTTP antes dela."""
    rota: str | None = None
    familia: str | None = None
    verificacoes = aprovadas = 0
    for posicao, entrada in enumerate(entradas):
        if not isinstance(entrada, dict):
            leitura.nao_entendeu(f"Entrada {posicao} do log não é um objeto")
            continue
        url = entrada.get("request_uri")
        if isinstance(url, str) and url.strip().startswith(("http://", "https://")):
            metodo = entrada.get("request_method")
            rota, familia = rota_da_url(url.strip(), metodo if isinstance(metodo, str) else None)
        bruto = entrada.get("result")
        if bruto is None:
            continue
        resultado = str(bruto).strip().upper()
        verificacao = str(entrada.get("src") or "").strip()
        if resultado not in RESULTADOS_LINHA:
            leitura.nao_entendeu(f"Resultado desconhecido {resultado!r} em {verificacao or f'entrada {posicao}'}")
            continue
        if resultado in RESULTADOS_VERIFICACAO:
            verificacoes += 1
            aprovadas += resultado == "SUCCESS"
        if resultado != "FAILURE" or verificacao in VERIFICACOES_RESUMO:
            continue

        mensagem = _sem_url_nem_host(str(entrada.get("msg") or "").strip())
        if not verificacao and not mensagem:
            leitura.nao_entendeu(f"Falha sem verificação nem mensagem (entrada {posicao})")
        da_execucao = bool(leitura.teste) and verificacao == leitura.teste
        rota_falha = (leitura.teste or "execução") if da_execucao or rota is None else rota
        texto = f"{verificacao or 'verificação desconhecida'}: {mensagem or 'sem mensagem'}"
        obtido = entrada.get("obtained status")
        detalhe = f" (status obtido: {obtido})" if obtido not in (None, "") else ""
        rota_falha, tipo = limpar(rota_falha, TAMANHO_TIPO), limpar(texto, TAMANHO_TIPO, sem_versao=True)
        leitura.falhas.append(Falha(
            rota=rota_falha,
            tipo=tipo,
            descricao=limpar(texto + detalhe, TAMANHO_DESCRICAO),
            familia_api=None if da_execucao else familia,
            titulo=limpar(f"FVP reprova {rota_falha}: {tipo}", TAMANHO_DESCRICAO),
        ))
    leitura.verificacoes = verificacoes
    leitura.aprovadas = aprovadas


def _concluir_execucao(leitura: Leitura, status: object, resultado: object) -> None:
    """Resultado da execução e, se ela não passou sem falha detalhada, uma falha da execução."""
    valor = str(resultado or "").strip().upper()
    if valor in ("PASSED", "FAILED", "WARNING", "REVIEW"):
        leitura.resultado = valor
    else:
        if valor and valor != "UNKNOWN":
            leitura.nao_entendeu(f"Resultado da execução desconhecido: {valor!r}")
        leitura.resultado = "INTERRUPTED" if str(status or "").strip().upper() == "INTERRUPTED" else "UNKNOWN"
    if leitura.resultado not in RESULTADOS_APROVADOS and not leitura.falhas:
        tipo, descricao, titulo = FALHA_DA_EXECUCAO[leitura.resultado]
        rota = limpar(leitura.teste or "execução", TAMANHO_TIPO)
        leitura.falhas.append(Falha(rota=rota, tipo=tipo, descricao=descricao,
                                    titulo=limpar(f"{titulo}: {rota}", TAMANHO_DESCRICAO)))


def _parece_log_json(dados: object) -> bool:
    return isinstance(dados, dict) and isinstance(dados.get("results"), list) and isinstance(dados.get("testInfo"), dict)


def ler_fvp_json(dados: dict) -> Leitura:
    """O JSON exportado pelo motor de conformidade: `testInfo` e a lista `results`."""
    info = dados["testInfo"]
    configuracao = info.get("config") if isinstance(info.get("config"), dict) else {}
    servidor = configuracao.get("server") if isinstance(configuracao.get("server"), dict) else {}
    teste = info.get("testName")
    leitura = Leitura(
        FORMATO_FVP_JSON,
        teste=limpar(teste, TAMANHO_TIPO) if isinstance(teste, str) and teste.strip() else None,
        executado_em=_iso_flexivel(info.get("started")),
        marca=marca_da_url(servidor.get("discoveryUrl")),
    )
    entradas = dados["results"]
    if all(isinstance(e, dict) and isinstance(e.get("time"), int | float) for e in entradas):
        entradas = sorted(entradas, key=lambda e: e["time"])
    _processar_entradas(leitura, entradas)
    _concluir_execucao(leitura, info.get("status"), info.get("result"))
    return leitura


class _LeitorLogHtml(HTMLParser):
    """Extrai do HTML do log as mesmas chaves do JSON: result, src, msg e os pares do "More"."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.entradas: list[dict[str, str]] = []
        self.status: str | None = None
        self.resultado: str | None = None
        self.teste: str | None = None
        self._atual: dict[str, str] | None = None
        self._captura: tuple[str, str] | None = None
        self._profundidade = 0
        self._partes: list[str] = []
        self._chave: str | None = None
        self._cabecalho: str | None = None

    def _capturar(self, destino: str, tag: str) -> None:
        self._captura, self._profundidade, self._partes = (destino, tag), 0, []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._captura is not None:
            self._profundidade += tag == self._captura[1]
            return
        classes = (dict(attrs).get("class") or "").split()
        if tag == "div" and "log-item" in classes:
            self._atual = {}
            self.entradas.append(self._atual)
        elif tag == "span":
            for classe in classes:
                prefixo, _, valor = classe.partition("-")
                if prefixo == "testStatus":
                    self.status = valor.upper()
                elif prefixo == "testResult":
                    self.resultado = valor.upper()
                elif prefixo == "result" and self._atual is not None and "result" not in self._atual:
                    self._atual["result"] = valor.upper()
        elif tag == "th" and self._atual is None:
            self._capturar("__cabecalho", "th")
        elif tag == "td" and self._atual is None and self._cabecalho == "Test Name":
            self._capturar("__teste", "td")
        elif self._atual is not None:
            if tag == "div" and "log-src" in classes:
                self._capturar("src", "div")
            elif tag == "div" and "log-msg" in classes:
                self._capturar("msg", "div")
            elif tag == "td" and "more-key" in classes:
                self._capturar("__chave", "td")
            elif tag == "pre" and self._chave:
                self._capturar(self._chave, "pre")

    def handle_data(self, data: str) -> None:
        if self._captura is not None:
            self._partes.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._captura is None or tag != self._captura[1]:
            return
        if self._profundidade:
            self._profundidade -= 1
            return
        destino, valor = self._captura[0], " ".join("".join(self._partes).split())
        self._captura = None
        if destino == "__cabecalho":
            self._cabecalho = valor
        elif destino == "__teste":
            self.teste, self._cabecalho = valor or None, None
        elif destino == "__chave":
            self._chave = valor
        elif self._atual is not None:
            self._atual[destino] = valor
            if destino == self._chave:
                self._chave = None


def _parece_log_html(texto: str) -> bool:
    return "log-entry-title" in texto and "log-src" in texto


def ler_fvp_html(texto: str) -> Leitura:
    """O HTML do log, para os zips antigos que não trazem o JSON."""
    leitor = _LeitorLogHtml()
    leitor.feed(texto)
    leitor.close()
    if not leitor.entradas:
        raise ErroLeitura("HTML do log sem entradas")
    descoberta = RE_DESCOBERTA.search(texto)
    leitura = Leitura(
        FORMATO_FVP_HTML,
        teste=limpar(leitor.teste, TAMANHO_TIPO) if leitor.teste else None,
        marca=marca_da_url(descoberta.group(0)) if descoberta else None,
    )
    _processar_entradas(leitura, leitor.entradas)
    _concluir_execucao(leitura, leitor.status, leitor.resultado)
    return leitura


def _ler_json(conteudo: bytes, nome: str) -> Leitura | None:
    try:
        dados = json.loads(_decodificar(conteudo))
    except ValueError as erro:
        raise ErroLeitura(f"{nome}: JSON inválido ({erro})") from erro
    return ler_fvp_json(dados) if _parece_log_json(dados) else None


def _conteudo(arquivo: zipfile.ZipFile, membro: zipfile.ZipInfo) -> bytes:
    if membro.file_size > LIMITE_MEMBRO_ZIP:
        raise ErroLeitura(f"{membro.filename}: maior que {LIMITE_MEMBRO_ZIP // (1024 * 1024)} MB")
    return arquivo.read(membro)


def _ler_zip(caminho: Path) -> list[Leitura]:
    try:
        with zipfile.ZipFile(caminho) as arquivo:
            membros = [m for m in arquivo.infolist() if not m.is_dir()]
            leituras: list[Leitura] = []
            erros: list[str] = []
            for membro in membros:
                if membro.filename.casefold().endswith(".json"):
                    try:
                        leitura = _ler_json(_conteudo(arquivo, membro), membro.filename)
                    except ErroLeitura as erro:
                        erros.append(str(erro))
                        continue
                    if leitura is not None:
                        leituras.append(leitura)
            if not leituras:
                for membro in membros:
                    if membro.filename.casefold().endswith((".html", ".htm")):
                        texto = _decodificar(_conteudo(arquivo, membro))
                        if _parece_log_html(texto):
                            leituras.append(ler_fvp_html(texto))
    except zipfile.BadZipFile as erro:
        raise ErroLeitura(f"zip inválido ({erro})") from erro
    if not leituras and erros:
        raise ErroLeitura(erros[0])
    return leituras


def _juntar(leituras: list[Leitura]) -> Leitura:
    """Zip com mais de um log: as falhas somam e o resultado é o pior."""
    if len(leituras) == 1:
        return leituras[0]
    junta = Leitura(leituras[0].formato)
    for leitura in leituras:
        junta.falhas.extend(leitura.falhas)
        junta.nao_entendidas += leitura.nao_entendidas
        junta.avisos.extend(leitura.avisos[: AVISOS_GUARDADOS - len(junta.avisos)])
    junta.teste = ", ".join(dict.fromkeys(le.teste for le in leituras if le.teste)) or None
    junta.marca = next((le.marca for le in leituras if le.marca), None)
    junta.executado_em = max((le.executado_em for le in leituras if le.executado_em), default=None)
    junta.resultado = min((le.resultado or "UNKNOWN" for le in leituras), key=RESULTADOS_EXECUCAO.index)
    junta.verificacoes = sum(le.verificacoes or 0 for le in leituras)
    junta.aprovadas = sum(le.aprovadas or 0 for le in leituras)
    return junta


def ler_log_fvp(caminho: Path) -> Leitura | None:
    """Lê o log do FVP de um zip, JSON ou HTML. None se o arquivo não tiver log (um zip só com prints)."""
    nome = caminho.name.casefold()
    if nome.endswith(".zip"):
        leituras = _ler_zip(caminho)
    elif nome.endswith(".json"):
        leitura = _ler_json(caminho.read_bytes(), caminho.name)
        leituras = [leitura] if leitura else []
    elif nome.endswith((".html", ".htm")):
        texto = _decodificar(caminho.read_bytes())
        leituras = [ler_fvp_html(texto)] if _parece_log_html(texto) else []
    else:
        return None
    return _juntar(leituras) if leituras else None


# --- coletores -----------------------------------------------------------------

class ParametrosLogs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Chamados lidos: "categoria / subcategoria [/ terceiro nível]", comparados pelo começo.
    categorias: list[str] = Field(min_length=1)
    item: str | None = None  # item do Manual de Monitoramento do assunto; o padrão vem de cada coletor


@dataclass
class EstadoLeitura:
    estado: str                     # 'lido', 'erro' ou 'aguardando'
    anexo: sqlite3.Row
    leitura: Leitura | None = None
    erro: str | None = None


class _ColetorLogs:
    exemplo = False
    grupo = GRUPO
    categorias_padrao: tuple[str, ...] = ()
    item_padrao: str | None = None
    nome_do_log = "log"
    rotulo_execucao = "execução de"           # na descrição do incidente: "chamado #10, execução de 01/11/2026"
    modelo_parametros: type[ParametrosLogs] = ParametrosLogs

    def __init__(self, fonte_id: str, fonte: FonteConfig, *, diretorio: Path | None = None) -> None:
        self.fonte_id = fonte_id
        dados = dict(fonte.parametros)
        dados.setdefault("categorias", list(self.categorias_padrao))
        self.parametros = self.modelo_parametros.model_validate(dados)
        self._categorias = [normalizar_categoria(c) for c in self.parametros.categorias]
        self.item = self.parametros.item or self.item_padrao
        self.diretorio = diretorio

    @property
    def categorias_de_chamado(self) -> list[str]:
        """As categorias de chamado desta fonte: os chamados delas saem do card do Service Desk (`coletores.py`)."""
        return list(self.parametros.categorias)

    def _pasta(self) -> Path:
        return self.diretorio or diretorio_dados()

    def _escopo(self, chamado_id: int) -> str:
        return f"{self.fonte_id}:chamado/{chamado_id}"

    def _chamados(self, conn: sqlite3.Connection) -> list[sqlite3.Row]:
        """Chamados visíveis da categoria da fonte."""
        linhas = conn.execute(
            "SELECT id, titulo, status, aberto_em, encerrado_em, prazo_em, categoria, subcategoria, terceiro_nivel, "
            "anexos_lidos FROM chamado WHERE visivel = 1 ORDER BY id").fetchall()
        return [linha for linha in linhas if na_categoria(linha, self._categorias)]

    def _anexos(self, conn: sqlite3.Connection, chamado_id: int) -> list[sqlite3.Row]:
        """Do mais recente ao mais antigo."""
        return conn.execute(
            "SELECT id, file_id, nome, enviado_em, caminho, baixado, erro FROM anexo "
            "WHERE chamado_id = ? AND presente = 1 ORDER BY enviado_em DESC, id DESC", (chamado_id,)).fetchall()

    def _arquivo(self, anexo: sqlite3.Row) -> Path | None:
        """O arquivo baixado, ou None se ainda não está no disco."""
        if not anexo["baixado"] or not anexo["caminho"]:
            return None
        caminho = self._pasta() / anexo["caminho"]
        return caminho if caminho.is_file() else None

    def _ler(self, conn: sqlite3.Connection, chamado_id: int) -> EstadoLeitura | None:
        """O log mais recente do chamado; None se o chamado não tem log."""
        raise NotImplementedError

    def _falhou(self, chamado_id: int, anexo: sqlite3.Row, erro: Exception) -> EstadoLeitura:
        texto = limpar(str(erro) or type(erro).__name__, TAMANHO_DESCRICAO)
        log.warning("Log %s do chamado #%s não foi lido: %s", self.fonte_id, chamado_id, texto)
        return EstadoLeitura("erro", anexo, erro=texto)

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        momento = para_iso(agora)
        chamados = self._chamados(conn)
        estados: dict[int, EstadoLeitura | None] = {}
        for indice, chamado in enumerate(chamados):
            informar_progresso("Lendo os logs dos chamados", feito=indice, total=len(chamados))
            estados[chamado["id"]] = self._ler(conn, chamado["id"])

        informar_progresso("Gravando no banco")
        anteriores = {
            linha["chamado_id"]: (linha["anexo_id"], linha["estado"])
            for linha in conn.execute(
                "SELECT chamado_id, anexo_id, estado FROM leitura_log WHERE fonte_id = ?", (self.fonte_id,))
        }
        novos = alterados = 0
        for chamado_id, estado in estados.items():
            if estado is None:
                continue
            anterior = anteriores.get(chamado_id)
            if anterior is None:
                novos += 1
            elif anterior != (estado.anexo["id"], estado.estado):
                alterados += 1
            self._gravar(conn, chamado_id, estado, momento)
        conn.executemany(
            "DELETE FROM leitura_log WHERE fonte_id = ? AND chamado_id = ?",
            [(self.fonte_id, cid) for cid in anteriores if estados.get(cid) is None])

        # Um escopo por chamado: as falhas do log mais recente ou, se a lista de anexos foi lida e não tem log,
        # o incidente de chamado sem log (a triar).
        retratos: list[tuple[str, list[Deteccao]]] = []
        for chamado in chamados:
            estado, escopo = estados[chamado["id"]], self._escopo(chamado["id"])
            if not chamado_aberto(chamado["encerrado_em"], chamado["status"]):
                retratos.append((escopo, []))
            elif estado is None:
                if chamado["anexos_lidos"]:
                    retratos.append((escopo, [self._sem_log(chamado)]))
            elif estado.leitura is not None:
                retratos.append((escopo, [self._deteccao(chamado, estado, falha) for falha in estado.leitura.falhas]))
        vistos = {self._escopo(chamado["id"]) for chamado in chamados}
        abertos = conn.execute(
            "SELECT DISTINCT escopo FROM incidente WHERE origem = ? AND exemplo = 0 AND resolvido_em IS NULL "
            "AND escopo LIKE ?", (self.fonte_id, f"{self.fonte_id}:chamado/%")).fetchall()
        retratos += [(linha["escopo"], []) for linha in abertos if linha["escopo"] not in vistos]
        return ResultadoColeta(cursor=None, itens_novos=novos, itens_alterados=alterados, retratos=retratos)

    def _deteccao(self, chamado: sqlite3.Row, estado: EstadoLeitura, falha: Falha) -> Deteccao:
        """O prazo do chamado é o prazo regulatório da falha: até quando o Dream Bank tem para corrigir."""
        leitura, chamado_id = estado.leitura, chamado["id"]
        sufixo = f" · chamado #{chamado_id}, {self.rotulo_execucao} {_data_br(leitura.executado_em)}"
        return Deteccao(
            origem=self.fonte_id,
            rota=falha.rota,
            tipo=falha.tipo,
            titulo=falha.titulo,
            nome=falha.nome,
            descricao=falha.descricao + sufixo,
            familia_api=falha.familia_api,
            marca=leitura.marca,
            evidencia_tipo="anexo",
            evidencia_id=f"{chamado_id}/{estado.anexo['file_id']}",
            prazo_regulatorio=chamado["prazo_em"],
            item=self.item,
            referencia=f"chamado:{chamado_id}",
            ocorrido_em=leitura.executado_em or chamado["aberto_em"],
        )

    def _sem_log(self, chamado: sqlite3.Row) -> Deteccao:
        """Chamado aberto sem o log anexado: sem a evidência, não dá para saber o que falhou."""
        rota = rota_da_categoria(chamado)
        return Deteccao(
            origem=self.fonte_id,
            rota=rota,
            tipo=TIPO_SEM_LOG,
            titulo=f"Chamados sem {self.nome_do_log} anexado em {rota}",
            nome=chamado["titulo"] or f"Chamado #{chamado['id']}",
            triar=True,
            descricao=f"Chamado #{chamado['id']} sem {self.nome_do_log} anexado: {chamado['titulo']}",
            evidencia_tipo="chamado",
            evidencia_id=str(chamado["id"]),
            prazo_regulatorio=chamado["prazo_em"],
            item=self.item,
            referencia=f"chamado:{chamado['id']}",
            ocorrido_em=chamado["aberto_em"],
        )

    def _gravar(self, conn: sqlite3.Connection, chamado_id: int, estado: EstadoLeitura, momento: str) -> None:
        leitura = estado.leitura
        conn.execute(
            "INSERT OR REPLACE INTO leitura_log (fonte_id, chamado_id, anexo_id, estado, formato, executado_em, "
            "teste, marca, resultado, verificacoes, aprovadas, falhas, nao_entendidas, avisos, erro, lido_em) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (self.fonte_id, chamado_id, estado.anexo["id"], estado.estado,
             leitura.formato if leitura else None, leitura.executado_em if leitura else None,
             leitura.teste if leitura else None, leitura.marca if leitura else None,
             leitura.resultado if leitura else None, leitura.verificacoes if leitura else None,
             leitura.aprovadas if leitura else None, leitura.falhas_distintas if leitura else 0,
             leitura.nao_entendidas if leitura else 0,
             json.dumps(leitura.avisos, ensure_ascii=False) if leitura and leitura.avisos else None,
             estado.erro, momento))
        if leitura and leitura.nao_entendidas:
            log.warning("Log %s do chamado #%s: %d linhas não entendidas, como %s", self.fonte_id, chamado_id,
                        leitura.nao_entendidas, leitura.avisos[0])

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        chamados = {chamado["id"]: chamado for chamado in self._chamados(conn)}
        linhas = [
            linha for linha in conn.execute(
                "SELECT l.*, a.nome FROM leitura_log l LEFT JOIN anexo a ON a.id = l.anexo_id "
                "WHERE l.fonte_id = ? ORDER BY l.chamado_id DESC", (self.fonte_id,))
            if linha["chamado_id"] in chamados
        ]
        lidos = [linha for linha in linhas if linha["estado"] == "lido"]
        abertos = [linha for linha in lidos if chamado_aberto(chamados[linha["chamado_id"]]["encerrado_em"],
                                                               chamados[linha["chamado_id"]]["status"])]
        contagem = Counter(linha["estado"] for linha in linhas)
        # Chamado sem log é chamado verificado: a lista de anexos foi lida e não traz o arquivo. Ele conta na
        # completude; o aberto vira incidente e aparece nos avisos. Só falta ver o que o Service Desk não leu.
        com_leitura = {linha["chamado_id"] for linha in linhas}
        sem_leitura = [c for chamado_id, c in chamados.items() if chamado_id not in com_leitura]
        sem_log = sum(1 for c in sem_leitura if c["anexos_lidos"])
        sem_log_abertos = sum(1 for c in sem_leitura
                              if c["anexos_lidos"] and chamado_aberto(c["encerrado_em"], c["status"]))
        detalhes = {
            "chamados": len(chamados),
            "chamados_abertos": sum(1 for c in chamados.values() if chamado_aberto(c["encerrado_em"], c["status"])),
            "lidos": len(lidos),
            "lidos_abertos": len(abertos),
            "verificados": len(lidos) + sem_log,
            "sem_log": sem_log,
            "sem_log_abertos": sem_log_abertos,
            "anexos_nao_lidos": len(sem_leitura) - sem_log,
            "aguardando": contagem["aguardando"],
            "com_erro": contagem["erro"],
            "falhas_abertas": sum(linha["falhas"] for linha in abertos),
            "nao_entendidas": sum(linha["nao_entendidas"] for linha in lidos),
        }
        detalhes["lacunas"] = self._lacunas(linhas, detalhes)
        if sem_log_abertos:
            n = sem_log_abertos
            texto = "chamado aberto" if n == 1 else "chamados abertos"
            detalhes["avisos"] = [f"{n} {texto} sem {self.nome_do_log} anexado"]
        aderencia_tipo, aderencia = self._aderencia(abertos, detalhes)
        return MetricasFonte.por_razao(detalhes["verificados"], len(chamados), aderencia_tipo, aderencia=aderencia,
                                       detalhes=detalhes)

    def _aderencia(self, abertos: list[sqlite3.Row], detalhes: dict) -> tuple[str, float | None]:
        return "contagem", None

    def _lacunas(self, linhas: list[sqlite3.Row], detalhes: dict) -> list[str]:
        """Por que a completude não chegou a 100% e o que o parser não entendeu. Chamado sem log não é lacuna."""
        # O erro do log que não pôde ser lido e o do download que o Service Desk não conseguiu fazer.
        lacunas = [f"Chamado #{linha['chamado_id']}, {linha['nome'] or 'anexo'}: {linha['erro']}"
                   for linha in linhas if linha["erro"]][:ERROS_LISTADOS]
        if not detalhes["chamados"]:
            lacunas.append("Nenhum chamado desta categoria no Service Desk ainda")
        if detalhes["anexos_nao_lidos"]:
            n = detalhes["anexos_nao_lidos"]
            lacunas.append(f"{n} {'chamado' if n == 1 else 'chamados'} com os anexos ainda não lidos no Service Desk")
        if detalhes["aguardando"]:
            n = detalhes["aguardando"]
            lacunas.append(f"{n} {'log aguardando' if n == 1 else 'logs aguardando'} o download no Service Desk")
        if detalhes["nao_entendidas"]:
            n = detalhes["nao_entendidas"]
            lacunas.append(f"{n} {'linha não entendida' if n == 1 else 'linhas não entendidas'} nos logs")
        return lacunas

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """Os chamados da categoria da fonte, um a um, com o título e a leitura do log de cada um."""
        leituras = {linha["chamado_id"]: linha for linha in conn.execute(
            "SELECT * FROM leitura_log WHERE fonte_id = ?", (self.fonte_id,))}
        itens = []
        for chamado in sorted(self._chamados(conn), key=lambda c: (c["aberto_em"] or "", c["id"]), reverse=True):
            leitura = leituras.get(chamado["id"])
            if leitura is not None:
                situacao = leitura["estado"]
            else:
                situacao = "sem_log" if chamado["anexos_lidos"] else "nao_lido"
            verificacoes = leitura["verificacoes"] if leitura else None
            itens.append({
                "id": str(chamado["id"]), "nome": f"Chamado #{chamado['id']}", "situacao": situacao, "titulo": chamado["titulo"],
                "erro": leitura["erro"] if leitura else None, "status": chamado["status"],
                "aberto_em": chamado["aberto_em"], "encerrado_em": chamado["encerrado_em"],
                "formato": FORMATOS_LOG.get(leitura["formato"], leitura["formato"]) if leitura else None,
                "executado_em": leitura["executado_em"] if leitura else None,
                "teste": leitura["teste"] if leitura else None,
                "resultado": leitura["resultado"] if leitura else None,
                "verificacoes": (f"{leitura['aprovadas'] or 0} de {verificacoes}"
                                 if verificacoes is not None else None),
                "falhas": leitura["falhas"] if leitura else None,
                "nao_entendidas": leitura["nao_entendidas"] if leitura else None,
            })
        com_erro = secoes.contar(itens, "erro")
        nao_entendidas = sum(i["nao_entendidas"] or 0 for i in itens if i["situacao"] == "lido")
        return secoes.visao(
            rotulo_item="Chamado", situacoes=SITUACOES_LOG, colunas=COLUNAS_LOG, itens=itens, detalhe=True,
            indicadores=[
                secoes.indicador("Chamados", len(itens), "da categoria da fonte no Service Desk"),
                secoes.indicador("Logs lidos", secoes.contar(itens, "lido")),
                secoes.indicador("Sem log", secoes.contar(itens, "sem_log"), f"sem {self.nome_do_log} anexado"),
                secoes.indicador("Aguardando", secoes.contar(itens, "aguardando", "nao_lido"),
                                 "o Service Desk ler os anexos"),
                secoes.indicador("Com erro", com_erro, None, com_erro > 0),
                secoes.indicador("Não entendidas", nao_entendidas, "linhas dos logs lidos", nao_entendidas > 0),
            ])

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        """Um chamado da categoria com a leitura do log e os anexos; None fora da categoria."""
        detalhe = secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)
        if detalhe is None:
            return None
        chamado_id = int(detalhe["item"]["id"])
        leitura = conn.execute("SELECT anexo_id, marca, avisos, lido_em FROM leitura_log WHERE fonte_id = ? "
                               "AND chamado_id = ?", (self.fonte_id, chamado_id)).fetchone()
        detalhe["ficha"] = [
            secoes.campo_ficha("Encerrado em", detalhe["item"]["encerrado_em"], "data_hora"),
            secoes.campo_ficha("Marca testada", leitura["marca"] if leitura else None),
            secoes.campo_ficha("Lido em", leitura["lido_em"] if leitura else None, "data_hora"),
            secoes.campo_ficha("O que não foi entendido", json.loads(leitura["avisos"] or "[]") if leitura else [],
                               "lista"),
        ]
        lido = leitura["anexo_id"] if leitura else None
        linhas = [{"arquivo": a["nome"], "enviado_em": a["enviado_em"],
                   "baixado": "Sim" if a["baixado"] else "Não", "log": "Sim" if a["id"] == lido else None,
                   "erro": None if a["baixado"] else a["erro"]}
                  for a in self._anexos(conn, chamado_id)]
        detalhe["tabelas"] = [secoes.tabela("Anexos", COLUNAS_ANEXO_LOG, linhas, vazio="O chamado não tem anexos.")]
        return detalhe


class ColetorMqd(_ColetorLogs):
    """Relatório semanal do Motor de Qualidade de Dados: os CSVs do chamado."""

    categorias_padrao = ("Incidentes / Motor de Qualidade de Dados",)
    item_padrao = "2.5"
    nome_do_log = "o endpointDetails.csv"

    def _ler(self, conn: sqlite3.Connection, chamado_id: int) -> EstadoLeitura | None:
        anexos = self._anexos(conn, chamado_id)

        def mais_recente(prefixo: str) -> sqlite3.Row | None:
            return next((a for a in anexos if a["nome"].casefold().startswith(prefixo)
                         and a["nome"].casefold().endswith(".csv")), None)

        detalhes, pontos = mais_recente("endpointdetails"), mais_recente("endpoints")
        if detalhes is None:
            return None
        arquivo_detalhes = self._arquivo(detalhes)
        if arquivo_detalhes is None:
            return EstadoLeitura("aguardando", detalhes, erro=detalhes["erro"])
        arquivo_pontos = self._arquivo(pontos) if pontos is not None else None
        if pontos is not None and arquivo_pontos is None:
            return EstadoLeitura("aguardando", pontos, erro=pontos["erro"])
        try:
            leitura = ler_mqd(arquivo_detalhes.read_bytes(), arquivo_pontos.read_bytes() if arquivo_pontos else None)
        except Exception as erro:  # um anexo estranho não derruba a leitura dos outros chamados
            return self._falhou(chamado_id, detalhes, erro)
        leitura.executado_em = detalhes["enviado_em"]
        return EstadoLeitura("lido", detalhes, leitura)


class ColetorFvp(_ColetorLogs):
    """Log do motor de conformidade do FVP: o zip mais recente do chamado que traz um log."""

    categorias_padrao = ("Conformidade / Ferramenta de Validação em Produção",)
    item_padrao = "2.2 II"
    nome_do_log = "o log do teste"

    def _ler(self, conn: sqlite3.Connection, chamado_id: int) -> EstadoLeitura | None:
        for anexo in self._anexos(conn, chamado_id):
            if not anexo["nome"].casefold().endswith(EXTENSOES_LOG_FVP):
                continue
            arquivo = self._arquivo(anexo)
            if arquivo is None:
                return EstadoLeitura("aguardando", anexo, erro=anexo["erro"])
            try:
                leitura = ler_log_fvp(arquivo)
            except Exception as erro:  # um anexo estranho não derruba a leitura dos outros chamados
                return self._falhou(chamado_id, anexo, erro)
            if leitura is not None:
                leitura.executado_em = leitura.executado_em or anexo["enviado_em"]
                return EstadoLeitura("lido", anexo, leitura)
        return None

    def _aderencia(self, abertos: list[sqlite3.Row], detalhes: dict) -> tuple[str, float | None]:
        """Execuções aprovadas ÷ execuções lidas, pela última execução de cada chamado aberto."""
        if not abertos:
            return "contagem", None
        aprovadas = sum(1 for linha in abertos if linha["resultado"] in RESULTADOS_APROVADOS)
        detalhes.update(
            execucoes_aprovadas=aprovadas,
            resultados=dict(Counter(linha["resultado"] for linha in abertos)),
            verificacoes=sum(linha["verificacoes"] or 0 for linha in abertos),
            verificacoes_aprovadas=sum(linha["aprovadas"] or 0 for linha in abertos),
        )
        return "calculada", aprovadas / len(abertos)
