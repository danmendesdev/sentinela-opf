"""Coletor dos informes regulatórios (#6) e extração de marcos.

Fonte: a página "Repositório de Informes" do portal (`parametros.pagina_informes`),
lida pela API REST do Confluence. Ela tem uma tabela com uma linha por informe:
link, assuntos e data de envio. Os links levam ao arquivo do Mailchimp
(mailchi.mp, eepurl, campaign-archive) ou, nos informes antigos, a um PDF no
github.io. Não é preciso navegador.

- Sync incremental: a tabela é relida a cada sync (uma requisição), mas só são
  baixados os informes sem texto, do mais novo para o mais antigo, até
  `parametros.max_downloads` por sync.
- O link é guardado sem parâmetros de rastreio (`e=`, `utm_*`): o `e=` identifica
  quem recebeu o e-mail. O texto é gravado sem o rodapé do Mailchimp e com
  qualquer e-mail mascarado.
- Marcos: heurística por frase. Uma frase vira marco se tiver data e (palavra de
  prazo ou versão), ou versão e palavra de prazo. Marco com versão e prazo fica
  'extraido'; sem um dos dois, 'revisar'. O trecho original fica no marco, e o
  texto inteiro no informe.
- Aderência fixa em 100% até o cruzamento: depende da versão em produção, que é
  dado interno.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig
from sentinela.http_publico import (
    CONFLUENCE_BASE,
    Acesso,
    Confluence,
    ErroFontePublica,
    criar_cliente,
    html_para_texto,
    mascarar_emails,
)
from sentinela.interno.cruzamento import aderencia_publica, nota_cruzada

SUFIXOS_PERMITIDOS = (
    "eepurl.com", "mailchi.mp", "campaign-archive.com", "list-manage.com",
    "openbanking-brasil.github.io", "openfinancebrasil.atlassian.net",
)
LIMITE_ARQUIVO = 15 * 1024 * 1024
LIMITE_TEXTO = 200_000
MAX_MARCOS_POR_INFORME = 20
PAGINAS_PDF = 30
DPI_OCR = 300
TIMEOUT_OCR_S = 120
ERRO_PDF_SEM_OCR = "PDF sem texto extraível (texto em imagem); instale o tesseract para ler por OCR"
ERRO_SEM_TEXTO_NEM_OCR = "Informe sem texto legível, nem por OCR"
ERRO_SEM_TEXTO = "Informe sem texto legível"
LACUNAS_LISTADAS = 5
TENTATIVAS_MAXIMAS = 5

MARCADORES_RODAPE = (
    "inscreva-se aqui para recebimento", "não quer mais receber", "nao quer mais receber",
    "this email was sent to", "why did i get this", "unsubscribe from this list",
    "você pode atualizar as suas preferências", "material de propriedade do open finance",
)
SITUACOES_INFORME = {
    "erro": {"texto": "Com erro", "classe": "erro", "dica": f"O texto não pôde ser lido (até {TENTATIVAS_MAXIMAS} "
                                                            "tentativas)"},
    "aguardando": {"texto": "Aguardando", "classe": "atencao", "dica": "Ainda não baixado"},
    "ocr": {"texto": "Lido por OCR", "classe": "ok", "dica": "PDF com o texto em imagem, lido pelo tesseract"},
    "lido": {"texto": "Lido", "classe": "ok"},
}
COLUNAS_INFORME = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("numero", "Nº", "numero"),
    secoes.coluna("data_envio", "Enviado em", "data"),
    secoes.coluna("formato", "Formato"),
    secoes.coluna("tentativas", "Tentativas", "numero"),
    secoes.coluna("marcos", "Marcos", "numero", "Prazos e versões exigidas extraídos do texto"),
]
RE_CABECALHO = re.compile(r"^.*\bInforma?e?\s*(?:n\s*[º°o]\.?|#)\s*\d+.*$", re.I | re.M)
RE_NUMERO = re.compile(r"\bInforma?e?\s*(?:n\s*[º°o]\.?|#)\s*(\d{1,5})", re.I)
RE_NUMERO_URL = re.compile(r"Informa_(\d{1,5})\.pdf", re.I)


class ParametrosInformes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pagina_informes: str = "17367115"
    max_downloads: int = Field(default=200, ge=0)


# --- tabela do portal --------------------------------------------------------

@dataclass
class LinhaInforme:
    url: str
    assuntos: list[str]
    data_envio: str | None


RE_LINHA = re.compile(r"<tr\b.*?</tr>", re.S | re.I)
RE_CELULA = re.compile(r"<t([dh])\b.*?</t\1>", re.S | re.I)
RE_ITEM = re.compile(r"<li\b.*?</li>", re.S | re.I)
RE_LINK = re.compile(r'(?:href|ri:value)="([^"]+)"', re.I)
RE_DATETIME = re.compile(r'datetime="(\d{4}-\d{2}-\d{2})"')
RE_DATA_BR_COMPLETA = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")


def _texto_curto(trecho: str) -> str:
    return re.sub(r"\s+", " ", html_para_texto(trecho)).strip()


def normalizar_url_informe(url: str) -> str:
    """https, host em minúsculas e sem parâmetros de rastreio (e=, utm_*)."""
    partes = urlsplit(html.unescape(url.strip()))
    consulta = [
        (chave, valor) for chave, valor in parse_qsl(partes.query, keep_blank_values=True)
        if chave != "e" and not chave.lower().startswith("utm_")
    ]
    esquema = "https" if partes.scheme in ("http", "https") else partes.scheme
    return urlunsplit((esquema, partes.netloc.lower(), partes.path, urlencode(consulta), ""))


def host_permitido(url: str) -> bool:
    partes = urlsplit(url)
    host = (partes.hostname or "").lower()
    return partes.scheme == "https" and any(host == s or host.endswith("." + s) for s in SUFIXOS_PERMITIDOS)


def _data_da_celula(celula: str) -> str | None:
    achado = RE_DATETIME.search(celula)
    if achado:
        return achado.group(1)
    achado = RE_DATA_BR_COMPLETA.search(_texto_curto(celula))
    if achado:
        try:
            return date(int(achado.group(3)), int(achado.group(2)), int(achado.group(1))).isoformat()
        except ValueError:
            return None
    return None


def ler_tabela_informes(corpo: str) -> tuple[list[LinhaInforme], int]:
    """Linhas da tabela do repositório e quantas linhas com conteúdo não têm link."""
    indices = (0, 1, 2)
    linhas: list[LinhaInforme] = []
    vistos: set[str] = set()
    sem_link = 0
    for bruta in RE_LINHA.findall(corpo):
        celulas = [m.group(0) for m in RE_CELULA.finditer(bruta)]
        if len(celulas) < 3:
            continue
        textos = [_texto_curto(c).casefold() for c in celulas]
        if any(t == "link" for t in textos) and any(t.startswith("descri") for t in textos):
            link = next(i for i, t in enumerate(textos) if t == "link")
            descricao = next(i for i, t in enumerate(textos) if t.startswith("descri"))
            data = next((i for i, t in enumerate(textos) if t.startswith("data")), 2)
            indices = (link, descricao, data)
            continue
        i_link, i_desc, i_data = indices
        if max(indices) >= len(celulas):
            continue
        links = [l for l in RE_LINK.findall(celulas[i_link]) if l.startswith("http")]
        itens = [_texto_curto(li) for li in RE_ITEM.findall(celulas[i_desc])]
        assuntos = [i for i in itens if i] or ([_texto_curto(celulas[i_desc])] if _texto_curto(celulas[i_desc]) else [])
        if not links:
            if assuntos:
                sem_link += 1
            continue
        url = normalizar_url_informe(links[0])
        if url in vistos:
            continue
        vistos.add(url)
        linhas.append(LinhaInforme(url, assuntos or ["(sem descrição)"], _data_da_celula(celulas[i_data])))
    return linhas, sem_link


# --- texto do informe --------------------------------------------------------

def _cortar_rodape(texto: str) -> str:
    minusculo = texto.casefold()
    posicoes = [p for p in (minusculo.find(m) for m in MARCADORES_RODAPE) if p >= 0]
    return texto[: min(posicoes)] if posicoes else texto


def limpar_texto_informe(texto: str) -> str:
    cabecalho = RE_CABECALHO.search(texto)
    if cabecalho:
        texto = texto[cabecalho.start():]
    else:
        marcador = texto.casefold().find("veja este e-mail no seu navegador")
        if marcador >= 0:
            texto = texto[marcador + len("veja este e-mail no seu navegador"):]
    texto = mascarar_emails(_cortar_rodape(texto))
    linhas = (re.sub(r"[ \t]+", " ", linha).strip() for linha in texto.splitlines())
    return "\n".join(linha for linha in linhas if linha)[:LIMITE_TEXTO]


def texto_de_html(conteudo: str) -> str:
    return limpar_texto_informe(html_para_texto(conteudo))


def texto_de_pdf(conteudo: bytes) -> str:
    try:
        leitor = PdfReader(io.BytesIO(conteudo))
        paginas = [pagina.extract_text() or "" for pagina in leitor.pages[:PAGINAS_PDF]]
    except (PyPdfError, ValueError, KeyError) as erro:
        raise ErroFontePublica(f"PDF ilegível: {type(erro).__name__}") from erro
    return limpar_texto_informe("\n".join(paginas))


def ocr_disponivel() -> bool:
    return bool(shutil.which("pdftoppm") and shutil.which("tesseract"))


def texto_por_ocr(conteudo: bytes) -> str | None:
    """Lê por OCR um PDF cujo texto foi desenhado como imagem ou contorno vetorial.

    Usa o `pdftoppm` (poppler-utils) e o `tesseract` do sistema; devolve None se faltar um deles.
    """
    if not ocr_disponivel():
        return None
    idiomas = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True,
                             timeout=TIMEOUT_OCR_S).stdout.split()
    idioma = "por" if "por" in idiomas else "eng"
    with tempfile.TemporaryDirectory(prefix="sentinela-ocr-") as pasta:
        pdf = Path(pasta) / "informe.pdf"
        pdf.write_bytes(conteudo)
        try:
            subprocess.run(["pdftoppm", "-r", str(DPI_OCR), "-l", str(PAGINAS_PDF), "-png", str(pdf),
                            str(Path(pasta) / "pagina")], capture_output=True, timeout=TIMEOUT_OCR_S, check=True)
            textos = [
                subprocess.run(["tesseract", str(imagem), "-", "-l", idioma], capture_output=True, text=True,
                               timeout=TIMEOUT_OCR_S, check=True).stdout
                for imagem in sorted(Path(pasta).glob("pagina*.png"))
            ]
        except (subprocess.SubprocessError, OSError) as erro:
            raise ErroFontePublica(f"Falha no OCR do PDF: {type(erro).__name__}") from erro
    return limpar_texto_informe("\n".join(textos))


def numero_do_informe(texto: str, url: str) -> int | None:
    achado = RE_NUMERO.search(texto[:2000]) or RE_NUMERO_URL.search(url)
    return int(achado.group(1)) if achado else None


# --- marcos ------------------------------------------------------------------

MESES = {
    "janeiro": 1, "fevereiro": 2, "março": 3, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7,
    "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
}
RE_DATA_BARRA = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\d/])")
RE_DATA_PONTO = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4})(?![\d.])")
RE_DATA_EXTENSO = re.compile(
    r"\b(\d{1,2})º?\s+de\s+(" + "|".join(MESES) + r")(?:\s+de\s+(\d{4}))?", re.I)
RE_VERSAO_MARCO = re.compile(
    r"(?<![\w.])v?(\d{1,2}\.\d{1,2}\.\d{1,3}(?:-(?:rc|beta|alpha)[.\-]?\d*(?:\.\d+)*)?)(?![\d])", re.I)
RE_PRAZO = re.compile(
    r"\b(prazo|até|a partir d[eoa]s?|obrigat[óo]ri|vig[êe]ncia|em vigor|go[\s-]?live|data[\s-]limite|"
    r"previst[oa]s? para|dispon[íi]ve(?:l|is)|produç[ãa]o|sandbox|janela|marco|cronograma|postergaç[ãa]o)",
    re.I,
)
RE_FRASE = re.compile(r"(?<=[.;!?])\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ0-9\"“(])")
FAMILIAS_MARCO: list[tuple[re.Pattern, str]] = [
    (re.compile(p, re.I), f) for p, f in [
        (r"pix autom[áa]tico|pagamentos? autom[áa]tico|automatic[- ]payments", "payments-pix-recurring-payments-automatic"),
        (r"pix agendado|agendamento recorrente|transfer[êe]ncias inteligentes|recurring", "payments-pix-recurring-payments"),
        (r"v[íi]nculo de dispositivo|\bjsr\b|sem redirecionamento|enrollments", "enrollments"),
        (r"consentimentos?\b|\bconsents\b", "consents"),
        (r"portabilidade de cr[ée]dito|credit[- ]portability", "credit-portability"),
        (r"cart[ãa]o de cr[ée]dito|credit[- ]cards?", "credit-cards-accounts"),
        (r"adiantamento a depositantes|unarranged", "unarranged-accounts-overdraft"),
        (r"direitos credit[óo]rios|invoice[- ]financings", "invoice-financings"),
        (r"\bfinanciamentos?\b|\bfinancings\b", "financings"),
        (r"\bempr[ée]stimos?\b|\bloans\b", "loans"),
        (r"renda fixa banc[áa]ria|bank[- ]fixed", "bank-fixed-incomes"),
        (r"renda fixa cr[ée]dito|credit[- ]fixed", "credit-fixed-incomes"),
        (r"renda vari[áa]vel|variable[- ]incomes", "variable-incomes"),
        (r"tesouro direto|treasure[- ]titles", "treasure-titles"),
        (r"fundos de investimento|\bfunds\b", "funds"),
        (r"\bc[âa]mbio\b|\bexchanges?\b", "exchanges"),
        (r"dados cadastrais|\bcustomers\b", "customers"),
        (r"\bcontas\b|\baccounts\b", "accounts"),
        (r"api (?:de )?recursos|\bresources\b", "resources"),
        (r"\bwebhook", "webhook"),
        (r"\bpix\b|inicia[çc][ãa]o de pagamento|\bpagamentos?\b|\bpayments\b", "payments-pix"),
    ]
]


@dataclass
class MarcoExtraido:
    descricao: str
    versao_exigida: str | None
    prazo: str | None
    familia_api: str | None
    status: str
    trecho_original: str


def _ano_inferido(dia: int, mes: int, referencia: date) -> date | None:
    try:
        candidato = date(referencia.year, mes, dia)
    except ValueError:
        return None
    if candidato < referencia - timedelta(days=60):
        try:
            candidato = date(referencia.year + 1, mes, dia)
        except ValueError:
            return None
    return candidato


def _datas(frase: str, referencia: date) -> list[date]:
    achadas: list[tuple[int, date]] = []
    for m in RE_DATA_BARRA.finditer(frase):
        dia, mes, ano = int(m.group(1)), int(m.group(2)), m.group(3)
        try:
            if ano:
                ano_int = int(ano) + (2000 if len(ano) == 2 else 0)
                achadas.append((m.start(), date(ano_int, mes, dia)))
            elif (inferida := _ano_inferido(dia, mes, referencia)) is not None:
                achadas.append((m.start(), inferida))
        except ValueError:
            continue
    for m in RE_DATA_PONTO.finditer(frase):
        try:
            achadas.append((m.start(), date(int(m.group(3)), int(m.group(2)), int(m.group(1)))))
        except ValueError:
            continue
    for m in RE_DATA_EXTENSO.finditer(frase):
        dia, mes = int(m.group(1)), MESES[m.group(2).lower()]
        try:
            if m.group(3):
                achadas.append((m.start(), date(int(m.group(3)), mes, dia)))
            elif (inferida := _ano_inferido(dia, mes, referencia)) is not None:
                achadas.append((m.start(), inferida))
        except ValueError:
            continue
    return [d for _, d in sorted(achadas, key=lambda item: item[0])]


def _familia(frase: str) -> str | None:
    for regex, familia in FAMILIAS_MARCO:
        if regex.search(frase):
            return familia
    return None


def _frases(texto: str) -> list[str]:
    frases = []
    for linha in texto.splitlines():
        if RE_CABECALHO.match(linha):
            continue
        frases.extend(f.strip() for f in RE_FRASE.split(linha) if f.strip())
    return frases


def extrair_marcos(texto: str, data_envio: str | None) -> list[MarcoExtraido]:
    referencia = date.fromisoformat(data_envio) if data_envio else date.today()
    marcos: list[MarcoExtraido] = []
    vistas: set[str] = set()
    for frase in _frases(texto):
        datas = _datas(frase, referencia)
        versoes = RE_VERSAO_MARCO.findall(frase)
        tem_prazo = bool(RE_PRAZO.search(frase))
        if not ((datas and (tem_prazo or versoes)) or (versoes and tem_prazo)):
            continue
        chave = re.sub(r"\W+", " ", frase.casefold()).strip()
        if chave in vistas:
            continue
        vistas.add(chave)
        versao = versoes[0] if versoes else None
        prazo = datas[0].isoformat() if datas else None
        marcos.append(MarcoExtraido(
            descricao=frase[:300],
            versao_exigida=versao,
            prazo=prazo,
            familia_api=_familia(frase),
            status="extraido" if versao and prazo else "revisar",
            trecho_original=frase[:1000],
        ))
        if len(marcos) >= MAX_MARCOS_POR_INFORME:
            break
    return marcos


# --- coletor -----------------------------------------------------------------

@dataclass
class _Baixado:
    formato: str
    texto: str
    numero: int | None
    lido_por_ocr: bool = False


class ColetorInformes:
    exemplo = False

    def __init__(
        self,
        fonte_id: str,
        fonte: FonteConfig,
        *,
        cliente: httpx.Client | None = None,
        pausa: float = 0.3,
        base: str = CONFLUENCE_BASE,
    ) -> None:
        self.fonte_id = fonte_id
        self.parametros = ParametrosInformes.model_validate(fonte.parametros)
        self._cliente = cliente
        self._pausa = pausa
        self._base = base
        self.sem_link = 0

    def _baixar(self, acesso: Acesso, url: str) -> _Baixado:
        if not host_permitido(url):
            raise ErroFontePublica("Host do informe não permitido")
        resposta = acesso.obter(url)
        if not host_permitido(str(resposta.url)):
            raise ErroFontePublica("O link do informe redirecionou para um host não permitido")
        if len(resposta.content) > LIMITE_ARQUIVO:
            raise ErroFontePublica("Informe maior que o limite")
        tipo = resposta.headers.get("content-type", "").lower()
        lido_por_ocr = False
        if "pdf" in tipo or url.lower().endswith(".pdf"):
            texto, formato = texto_de_pdf(resposta.content), "pdf"
            if not texto.strip():
                texto, lido_por_ocr = texto_por_ocr(resposta.content), True
                if texto is None:
                    raise ErroFontePublica(ERRO_PDF_SEM_OCR)
                if not texto.strip():
                    raise ErroFontePublica(ERRO_SEM_TEXTO_NEM_OCR)
        else:
            texto, formato = texto_de_html(resposta.text), "html"
        if not texto.strip():
            raise ErroFontePublica(ERRO_SEM_TEXTO)
        return _Baixado(formato, texto, numero_do_informe(texto, url), lido_por_ocr)

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        momento = para_iso(agora)
        acesso = Acesso(self._cliente or criar_cliente(), pausa=self._pausa)
        informar_progresso("Lendo a tabela de informes")
        pagina = Confluence(acesso, self._base).pagina(self.parametros.pagina_informes)
        linhas, self.sem_link = ler_tabela_informes(pagina["body"]["storage"]["value"])
        if not linhas:
            raise ErroFontePublica("A tabela do repositório de informes veio vazia; o portal mudou?")

        existentes = {
            linha["url"]: dict(linha)
            for linha in conn.execute(
                "SELECT id, url, titulo, assuntos, data_envio, baixado, tentativas, erro FROM informe")
        }
        # O PDF que falhou por falta de OCR volta para a fila, mesmo depois do limite, quando o OCR é instalado.
        repetir_com_ocr = ocr_disponivel()

        def na_fila(linha: LinhaInforme) -> bool:
            antigo = existentes.get(linha.url) or {}
            if antigo.get("baixado"):
                return False
            return antigo.get("tentativas", 0) < TENTATIVAS_MAXIMAS or (
                repetir_com_ocr and antigo.get("erro") == ERRO_PDF_SEM_OCR)

        pendentes = [linha for linha in linhas if na_fila(linha)]
        pendentes.sort(key=lambda l: l.data_envio or "", reverse=True)
        pendentes.sort(key=lambda l: (existentes.get(l.url) or {}).get("tentativas", 0))
        pendentes = pendentes[: self.parametros.max_downloads]

        resultados: dict[str, _Baixado | str] = {}
        for indice, linha in enumerate(pendentes):
            informar_progresso("Baixando informes", feito=indice, total=len(pendentes))
            try:
                resultados[linha.url] = self._baixar(acesso, linha.url)
            except ErroFontePublica as erro:
                resultados[linha.url] = str(erro)[:300]

        informar_progresso("Gravando no banco")
        novos = alterados = 0
        for linha in linhas:
            assuntos = json.dumps(linha.assuntos, ensure_ascii=False)
            antigo = existentes.get(linha.url)
            if antigo is None:
                novos += 1
                informe_id = conn.execute(
                    "INSERT INTO informe (url, titulo, assuntos, data_envio, listado, criado_em, atualizado_em) "
                    "VALUES (?, ?, ?, ?, 1, ?, ?)",
                    (linha.url, linha.assuntos[0], assuntos, linha.data_envio, momento, momento),
                ).lastrowid
            else:
                informe_id = antigo["id"]
                if (antigo["assuntos"], antigo["data_envio"]) != (assuntos, linha.data_envio):
                    alterados += 1
                conn.execute(
                    "UPDATE informe SET titulo = ?, assuntos = ?, data_envio = ?, listado = 1, atualizado_em = ? "
                    "WHERE id = ?",
                    (linha.assuntos[0], assuntos, linha.data_envio, momento, informe_id),
                )
            resultado = resultados.get(linha.url)
            if isinstance(resultado, _Baixado):
                self._gravar_texto(conn, informe_id, linha, resultado, momento)
            elif isinstance(resultado, str):
                conn.execute(
                    "UPDATE informe SET tentativas = tentativas + 1, erro = ? WHERE id = ?", (resultado, informe_id))

        urls = [linha.url for linha in linhas]
        conn.execute(
            f"UPDATE informe SET listado = 0, atualizado_em = ? WHERE listado = 1 "
            f"AND url NOT IN ({','.join('?' * len(urls))})",
            (momento, *urls),
        )
        versao = (pagina.get("version") or {}).get("number")
        return ResultadoColeta(cursor=str(versao) if versao else None, itens_novos=novos, itens_alterados=alterados)

    def _gravar_texto(
        self, conn: sqlite3.Connection, informe_id: int, linha: LinhaInforme, baixado: _Baixado, momento: str
    ) -> None:
        conn.execute(
            "UPDATE informe SET numero = ?, formato = ?, lido_por_ocr = ?, texto = ?, texto_sha256 = ?, baixado = 1, "
            "baixado_em = ?, tentativas = tentativas + 1, erro = NULL WHERE id = ?",
            (baixado.numero, baixado.formato, int(baixado.lido_por_ocr), baixado.texto,
             hashlib.sha256(baixado.texto.encode()).hexdigest(), momento, informe_id),
        )
        conn.execute("DELETE FROM marco_regulatorio WHERE informe_id = ?", (informe_id,))
        conn.executemany(
            "INSERT INTO marco_regulatorio (informe_id, descricao, versao_exigida, prazo, familia_api, status, "
            "trecho_original, criado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (informe_id, m.descricao, m.versao_exigida, m.prazo, m.familia_api, m.status, m.trecho_original,
                 momento)
                for m in extrair_marcos(baixado.texto, linha.data_envio)
            ],
        )

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        listados, com_texto, com_erro, mais_recente = conn.execute(
            "SELECT count(*), coalesce(sum(baixado), 0), coalesce(sum(baixado = 0 AND erro IS NOT NULL), 0), "
            "max(data_envio) FROM informe WHERE listado = 1"
        ).fetchone()
        marcos, revisar = conn.execute(
            "SELECT count(*), coalesce(sum(m.status = 'revisar'), 0) FROM marco_regulatorio m "
            "JOIN informe i ON i.id = m.informe_id WHERE i.listado = 1"
        ).fetchone()
        detalhes = {
            "informes": listados, "com_texto": com_texto, "com_erro": com_erro, "mais_recente": mais_recente,
            "marcos": marcos, "marcos_revisar": revisar, "linhas_sem_link": self.sem_link,
            "lacunas": self._lacunas(conn, listados - com_texto - com_erro),
        }
        tipo, aderencia = aderencia_publica(conn, "informes")
        detalhes.setdefault("observacoes", []).append(nota_cruzada(conn, "informes"))
        return MetricasFonte.por_razao(com_texto, listados, tipo, aderencia=aderencia, detalhes=detalhes)

    def _lacunas(self, conn: sqlite3.Connection, aguardando: int) -> list[str]:
        """Por que a completude não chegou a 100%: os informes com erro e os que ainda não foram tentados."""
        lacunas = [
            f"{linha['titulo']} ({_data_br(linha['data_envio'])}): {linha['erro']}"
            for linha in conn.execute(
                "SELECT titulo, data_envio, erro FROM informe WHERE listado = 1 AND baixado = 0 AND erro IS NOT NULL "
                "ORDER BY data_envio DESC, id LIMIT ?", (LACUNAS_LISTADAS,))
        ]
        if aguardando > 0:
            lacunas.append(f"{aguardando} {'informe aguardando' if aguardando == 1 else 'informes aguardando'} "
                           f"download (até {self.parametros.max_downloads} por sincronização)")
        return lacunas

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """Os informes listados no portal, um a um: lidos, lidos por OCR, com erro ou aguardando o download."""
        itens = []
        for linha in conn.execute(
                "SELECT i.id, i.url, i.numero, i.titulo, i.data_envio, i.formato, i.baixado, i.lido_por_ocr, "
                "i.tentativas, i.erro, (SELECT count(*) FROM marco_regulatorio m WHERE m.informe_id = i.id) AS marcos "
                "FROM informe i WHERE i.listado = 1 ORDER BY i.data_envio DESC, i.id DESC"):
            if linha["baixado"]:
                situacao = "ocr" if linha["lido_por_ocr"] else "lido"
            else:
                situacao = "erro" if linha["erro"] else "aguardando"
            itens.append({
                "id": str(linha["id"]), "nome": linha["titulo"], "situacao": situacao, "link": linha["url"],
                "erro": None if linha["baixado"] else linha["erro"], "numero": linha["numero"],
                "data_envio": linha["data_envio"], "formato": (linha["formato"] or "").upper() or None,
                "tentativas": linha["tentativas"], "marcos": linha["marcos"],
            })
        com_erro = secoes.contar(itens, "erro")
        return secoes.visao(
            rotulo_item="Informe", situacoes=SITUACOES_INFORME, colunas=COLUNAS_INFORME, itens=itens,
            indicadores=[
                secoes.indicador("Informes listados", len(itens), secoes.plural(
                    self.sem_link, "linha sem link", "linhas sem link") if self.sem_link else None),
                secoes.indicador("Lidos", secoes.contar(itens, "lido", "ocr"),
                                 f"{secoes.contar(itens, 'ocr')} por OCR"),
                secoes.indicador("Aguardando", secoes.contar(itens, "aguardando"),
                                 f"até {self.parametros.max_downloads} por sincronização"),
                secoes.indicador("Com erro", com_erro, None, com_erro > 0),
                secoes.indicador("Marcos extraídos", sum(i["marcos"] for i in itens)),
            ])

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        return secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)


def _data_br(iso: str | None) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso and len(iso) >= 10 else "sem data"

