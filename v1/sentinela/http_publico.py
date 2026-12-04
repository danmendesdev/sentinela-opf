"""Acesso HTTP às fontes públicas do Open Finance e utilitários de texto.

- User-Agent genérico, sem dado do usuário.
- Timeout, nova tentativa com espera em 429, 5xx e falha de transporte, e pausa
  mínima entre requisições para não sobrecarregar o portal.
- Só baixa de hosts conhecidos (`exigir_host`): o link vem do conteúdo do portal e
  não pode levar o coletor para qualquer lugar.
- `Confluence` lê o portal do Open Finance pela API REST anônima e segue a
  paginação por `_links.next`.
- `html_para_texto` e `mascarar_emails` limpam o que vai para o banco.
"""

from __future__ import annotations

import html
import re
import time
from collections.abc import Iterable, Iterator
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit

import httpx

USER_AGENT = "sentinela-opf/0.1 (monitoramento de aderencia)"
CONFLUENCE_BASE = "https://openfinancebrasil.atlassian.net/wiki"
STATUS_REPETIR = {429, 500, 502, 503, 504}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
EMAIL_MASCARADO = "[e-mail removido]"


class ErroFontePublica(RuntimeError):
    pass


def exigir_host(url: str, hosts: Iterable[str]) -> str:
    """Devolve a URL se for https num dos hosts permitidos; senão, levanta ErroFontePublica."""
    partes = urlsplit(url)
    if partes.scheme != "https" or (partes.hostname or "") not in set(hosts):
        raise ErroFontePublica(f"Host não permitido: {partes.scheme}://{partes.hostname}")
    return url


def mascarar_emails(texto: str) -> str:
    return EMAIL.sub(EMAIL_MASCARADO, texto)


_BLOCOS = {
    "p", "div", "br", "li", "ul", "ol", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6",
    "section", "article", "blockquote", "pre", "hr", "td", "th",
}
_IGNORAR = {"script", "style", "head", "title", "noscript", "ac:parameter", "select", "option"}


class _ExtratorTexto(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.partes: list[str] = []
        self._ignorando = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _IGNORAR:
            self._ignorando += 1
        elif tag in _BLOCOS:
            self.partes.append("\n")

    def handle_startendtag(self, tag: str, attrs) -> None:
        if tag in _BLOCOS:
            self.partes.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _IGNORAR:
            self._ignorando = max(0, self._ignorando - 1)
        elif tag in _BLOCOS:
            self.partes.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._ignorando:
            self.partes.append(data)


def html_para_texto(conteudo: str) -> str:
    """Texto legível de um HTML (ou storage format do Confluence): uma linha por bloco."""
    extrator = _ExtratorTexto()
    extrator.feed(conteudo)
    extrator.close()
    bruto = html.unescape("".join(extrator.partes)).replace("\xa0", " ").replace("​", "")
    linhas = (re.sub(r"[ \t\r\f\v]+", " ", linha).strip() for linha in bruto.split("\n"))
    return "\n".join(linha for linha in linhas if linha)


def criar_cliente(transport: httpx.BaseTransport | None = None, timeout: float = 60.0) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
        timeout=timeout,
        transport=transport,
    )


class Acesso:
    """Faz GET com novas tentativas e pausa mínima entre requisições."""

    def __init__(self, cliente: httpx.Client, pausa: float = 0.3, tentativas: int = 3, espera: float = 2.0):
        self.cliente = cliente
        self.pausa = pausa
        self.tentativas = tentativas
        self.espera = espera
        self._ultima = 0.0
        self.requisicoes = 0

    def obter(
        self, url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        """GET com novas tentativas. Devolve qualquer resposta abaixo de 400 (inclusive 304)."""
        ultimo_erro = ""
        for tentativa in range(1, self.tentativas + 1):
            intervalo = self.pausa - (time.monotonic() - self._ultima)
            if intervalo > 0:
                time.sleep(intervalo)
            self._ultima = time.monotonic()
            self.requisicoes += 1
            try:
                resposta = self.cliente.get(url, params=params, headers=headers)
            except httpx.TransportError as erro:
                ultimo_erro = f"{type(erro).__name__}"
            else:
                if resposta.status_code < 400:
                    return resposta
                ultimo_erro = f"HTTP {resposta.status_code}"
                if resposta.status_code not in STATUS_REPETIR:
                    break
            if tentativa < self.tentativas:
                time.sleep(self.espera * tentativa)
        raise ErroFontePublica(f"Falha ao acessar {url}: {ultimo_erro}")

    def json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        resposta = self.obter(url, params)
        try:
            return resposta.json()
        except ValueError as erro:
            raise ErroFontePublica(f"Resposta não é JSON em {url}") from erro


class Confluence:
    """API REST do Confluence do portal (leitura anônima)."""

    def __init__(self, acesso: Acesso, base: str = CONFLUENCE_BASE) -> None:
        self.acesso = acesso
        self.base = base.rstrip("/")

    def url(self, caminho: str) -> str:
        if caminho.startswith("http"):
            return caminho
        if caminho.startswith("/rest/") or caminho.startswith("/download/"):
            return f"{self.base}{caminho}"
        return f"{self.base}/rest/api{caminho}"

    def _paginar(self, caminho: str, params: dict[str, Any]) -> Iterator[dict]:
        url: str | None = self.url(caminho)
        while url:
            dados = self.acesso.json(url, params)
            yield from dados.get("results", [])
            proximo = dados.get("_links", {}).get("next")
            url = self.url(proximo) if proximo else None
            params = None

    def pagina(self, pagina_id: str | int, expand: str = "body.storage,version") -> dict:
        return self.acesso.json(self.url(f"/content/{pagina_id}"), {"expand": expand})

    def filhos(self, pagina_id: str | int, expand: str = "version", limite: int = 100) -> Iterator[dict]:
        return self._paginar(f"/content/{pagina_id}/child/page", {"expand": expand, "limit": limite})

    def anexos(self, pagina_id: str | int, expand: str = "version", limite: int = 100) -> Iterator[dict]:
        return self._paginar(f"/content/{pagina_id}/child/attachment", {"expand": expand, "limit": limite})

    def buscar(self, cql: str, expand: str | None = None, limite: int = 100) -> Iterator[dict]:
        params: dict[str, Any] = {"cql": cql, "limit": limite}
        if expand:
            params["expand"] = expand
        return self._paginar("/content/search", params)

    def baixar(self, link_download: str) -> bytes:
        """`link_download` é o `_links.download` do anexo (relativo a /wiki)."""
        return self.acesso.obter(self.url(link_download)).content
