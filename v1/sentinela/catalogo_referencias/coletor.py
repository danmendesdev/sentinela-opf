"""Coletores do catálogo OpenAPI (#5) e do guia de UX (#8), ambos lidos do portal.

O portal do Open Finance é um Confluence com leitura anônima pela API REST. Os
dois coletores listam uma subárvore de páginas com uma busca CQL (`ancestor=`),
comparam com o que já está no banco e só baixam o que é novo ou mudou.

Catálogo OpenAPI
- Raiz: "Especificações de APIs" (`parametros.pagina_especificacoes`).
- Família = o grupo logo abaixo da raiz (Dados Cadastrais e Transacionais, Dados
  Abertos, Serviços, Portabilidade de Crédito, Relatórios e Métricas, Webhook).
- Endpoint = cada API publicada (a página da API, estável entre versões). As
  versões vêm das páginas "Informações Técnicas - ... - vX" e "Swagger - ... vX"
  fora do "Histórico de Especificações".
- Versão de referência = a maior versão estável; sem estável, a maior pré-release.
  A pré-release mais nova acima dela fica em `versao_candidata`.
- O YAML vem do link que a página técnica traz (raw do GitHub, github.io ou anexo
  da página). Só a versão de referência é baixada, para
  `data/catalogo/<pagina_api_id>/<versao>.yaml`; a versão anterior é apagada.
- Versão nova marca `yaml_baixado = 0`. O download é tentado no mesmo sync; se
  falhar, a completude cai até um sync conseguir baixar.
- Listagem incremental: a listagem fica copiada em `pagina_portal`. O sync pede ao
  portal só as páginas alteradas (`lastmodified >=` a data da última alteração vista,
  menos `MARGEM_INCREMENTAL`) e refaz a listagem completa a cada
  `horas_listagem_completa`, que é quando nota página apagada ou movida. O cursor da
  coleta guarda a hora da última listagem completa.

Guia de UX
- Raiz: a versão mais nova de "v.NN.NN.NN Guia de Experiência do Usuário", entre os
  filhos de "Diretrizes Técnicas e Operacionais" (`parametros.pagina_guias`). A busca
  textual do portal (`title~`) é instável e não é usada; `ancestor=` é estável.
- Jornadas: páginas das seções de produto (Compartilhamento de Dados, Pagamentos,
  Vinculação de Conta, Portabilidade de Crédito). Boas práticas: Experiência do
  Usuário, Orientações transversais e Ambiente Open Finance. O resto (changelog,
  anexos, PDFs) fica fora.
- Versão nova do guia: as páginas da anterior ficam com `vigente = 0`.

Os dois têm aderência fixa em 100% até o cruzamento com dados internos.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.http_publico import (
    CONFLUENCE_BASE,
    Acesso,
    Confluence,
    ErroFontePublica,
    criar_cliente,
    exigir_host,
    html_para_texto,
)
from sentinela.interno.cruzamento import aderencia_publica, nota_cruzada

log = logging.getLogger(__name__)

# Catálogo e guia leem dezenas de páginas do Confluence anônimo: rodam em fila, nunca juntos.
GRUPO_PORTAL = "portal_confluence"
# O filtro `lastmodified` do portal compara datas no fuso do servidor; a margem cobre o fuso e a
# demora da indexação da busca.
MARGEM_INCREMENTAL = timedelta(days=2)
HOSTS_YAML = ("raw.githubusercontent.com", "openbanking-brasil.github.io", "openfinancebrasil.atlassian.net")
LIMITE_YAML = 20 * 1024 * 1024
LIMITE_TEXTO = 200_000

try:
    _CarregadorYaml = yaml.CSafeLoader
except AttributeError:
    _CarregadorYaml = yaml.SafeLoader


# --- versões -----------------------------------------------------------------

RE_VERSAO = re.compile(r"(?<![\w.])v?\s?(\d+\.\d+\.\d+(?:-[0-9A-Za-z][0-9A-Za-z.]*)?)", re.I)


def extrair_versao(texto: str) -> str | None:
    """Primeira versão X.Y.Z (com pré-release opcional) do texto, sem o 'v'."""
    achado = RE_VERSAO.search(texto)
    return achado.group(1).rstrip(".") if achado else None


def eh_estavel(versao: str) -> bool:
    return "-" not in versao


def chave_versao(versao: str) -> tuple:
    """Chave de ordenação semver: estável > pré-release do mesmo núcleo; 'rc1' == 'rc.1'."""
    nucleo, _, pre = versao.partition("-")
    numeros = tuple(int(n) for n in re.findall(r"\d+", nucleo)[:3])
    numeros = numeros + (0,) * (3 - len(numeros))
    if not pre:
        return (*numeros, 1, ())
    partes = tuple((0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in re.findall(r"\d+|[A-Za-z]+", pre))
    return (*numeros, 0, partes)


def escolher_versoes(versoes: list[str]) -> tuple[str, str | None]:
    """Devolve (referência, candidata). Referência: maior estável, ou a maior de todas sem estável."""
    ordenadas = sorted(set(versoes), key=chave_versao)
    estaveis = [v for v in ordenadas if eh_estavel(v)]
    referencia = estaveis[-1] if estaveis else ordenadas[-1]
    candidatas = [v for v in ordenadas if not eh_estavel(v) and chave_versao(v) > chave_versao(referencia)]
    return referencia, (candidatas[-1] if candidatas else None)


# --- portal ------------------------------------------------------------------

def _limpar_titulo(titulo: str) -> str:
    return re.sub(r"\s+", " ", titulo.replace("​", "")).strip()


@dataclass
class PaginaPortal:
    id: str
    titulo: str
    ancestrais: list[tuple[str, str]]   # (id, título) da raiz do espaço até o pai
    versao: int
    alterada_em: str | None
    url: str

    def abaixo_de(self, raiz_id: str) -> list[tuple[str, str]] | None:
        """Ancestrais depois da raiz, ou None se a página não estiver sob ela."""
        ids = [a[0] for a in self.ancestrais]
        if raiz_id not in ids:
            return None
        return self.ancestrais[ids.index(raiz_id) + 1:]


def listar_paginas(confluence: Confluence, cql: str, etapa: str | None = None) -> list[PaginaPortal]:
    """Lista em páginas de 200 (o máximo do portal). Com `etapa`, informa a contagem a cada 100."""
    paginas = []
    for r in confluence.buscar(cql, expand="ancestors,version", limite=200):
        webui = (r.get("_links") or {}).get("webui") or f"/pages/viewpage.action?pageId={r['id']}"
        versao = r.get("version") or {}
        paginas.append(PaginaPortal(
            id=str(r["id"]),
            titulo=_limpar_titulo(r.get("title") or ""),
            ancestrais=[(str(a["id"]), _limpar_titulo(a.get("title") or "")) for a in r.get("ancestors") or []],
            versao=int(versao.get("number") or 0),
            alterada_em=versao.get("when"),
            url=f"{confluence.base}{webui}",
        ))
        if etapa and len(paginas) % 100 == 0:
            informar_progresso(etapa, feito=len(paginas))
    return paginas


# --- catálogo OpenAPI --------------------------------------------------------

RE_TECNICA = re.compile(r"Informa[çc][õo]es\s+T[ée]cnicas|Swagger", re.I)
RE_PAGINA_DE_VERSAO = re.compile(r"^v?\.?\s?\d+\.\d+")
RE_RAW = re.compile(r"https://raw\.githubusercontent\.com/[^\"'\s<>]+?\.ya?ml", re.I)
RE_PAGES_YAML = re.compile(r"https://openbanking-brasil\.github\.io/[^\"'\s<>?]+?\.ya?ml", re.I)
RE_ANEXO = re.compile(r'ri:filename="([^"]+?\.ya?ml)"', re.I)


SITUACOES_API = {
    "erro": {"texto": "Com erro", "classe": "erro", "dica": "O YAML não pôde ser baixado"},
    "aguardando": {"texto": "Aguardando", "classe": "atencao", "dica": "O YAML ainda não foi baixado"},
    "baixado": {"texto": "YAML baixado", "classe": "ok"},
}
COLUNAS_API = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("familia", "Família"),
    secoes.coluna("versao", "Versão", "codigo", "A versão de referência no portal"),
    secoes.coluna("candidata", "Candidata", "codigo", "Pré-release mais nova que a de referência"),
    secoes.coluna("yaml_versao", "Versão do YAML", "codigo"),
    secoes.coluna("yaml_baixado_em", "YAML baixado em", "data_hora"),
]


class ParametrosCatalogo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pagina_especificacoes: str = "17367659"
    max_downloads: int = Field(default=60, ge=0)
    horas_listagem_completa: int = Field(default=24, ge=1)


def extrair_link_yaml(corpo: str, versao: str | None = None) -> tuple[str, str] | None:
    """Link do YAML na página técnica: ('url', link) ou ('anexo', nome do arquivo)."""
    def preferir(links: list[str]) -> str:
        if versao:
            for link in links:
                if versao.lower() in link.lower():
                    return link
        return links[0]

    for tipo, regex in (("url", RE_RAW), ("url", RE_PAGES_YAML), ("anexo", RE_ANEXO)):
        achados = list(dict.fromkeys(regex.findall(corpo)))
        if achados:
            return tipo, preferir(achados)
    return None


def caminho_base(documento: dict) -> str | None:
    servidores = documento.get("servers") or []
    if servidores and isinstance(servidores[0], dict) and servidores[0].get("url"):
        caminho = urlsplit(str(servidores[0]["url"])).path.rstrip("/")
        return caminho or None
    base = documento.get("basePath")
    return str(base).rstrip("/") or None if base else None


def ler_copia(conn: sqlite3.Connection, raiz_id: str) -> list[PaginaPortal]:
    """A listagem guardada em `pagina_portal` para a raiz."""
    return [
        PaginaPortal(id=linha["id"], titulo=linha["titulo"],
                     ancestrais=[(str(i), str(t)) for i, t in json.loads(linha["ancestrais"])],
                     versao=linha["versao"], alterada_em=linha["alterada_em"], url=linha["url"])
        for linha in conn.execute("SELECT * FROM pagina_portal WHERE raiz_id = ? ORDER BY id", (raiz_id,))
    ]


def gravar_copia(conn: sqlite3.Connection, raiz_id: str, paginas: list[PaginaPortal], completa: bool,
                 momento: str) -> None:
    """Grava as páginas vindas do portal. Na listagem completa, apaga as que não vieram."""
    conn.executemany(
        "INSERT INTO pagina_portal (raiz_id, id, titulo, ancestrais, versao, alterada_em, url, vista_em) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (raiz_id, id) DO UPDATE SET titulo = excluded.titulo, "
        "ancestrais = excluded.ancestrais, versao = excluded.versao, alterada_em = excluded.alterada_em, "
        "url = excluded.url, vista_em = excluded.vista_em",
        [(raiz_id, p.id, p.titulo, json.dumps(p.ancestrais, ensure_ascii=False), p.versao, p.alterada_em, p.url,
          momento) for p in paginas],
    )
    if completa:
        vindas = {p.id for p in paginas}
        sumidas = [(raiz_id, pagina_id) for (pagina_id,) in conn.execute(
            "SELECT id FROM pagina_portal WHERE raiz_id = ?", (raiz_id,)) if pagina_id not in vindas]
        conn.executemany("DELETE FROM pagina_portal WHERE raiz_id = ? AND id = ?", sumidas)


def _listagem_completa_em(cursor: str | None) -> datetime | None:
    """Hora da última listagem completa, guardada no cursor; cursor de outro formato pede uma nova."""
    try:
        return datetime.fromisoformat(json.loads(cursor or "")["listagem_completa_em"])
    except (ValueError, TypeError, KeyError):
        return None


def _nome_arquivo(versao: str) -> str:
    return re.sub(r"[^0-9A-Za-z.\-]", "_", versao) + ".yaml"


@dataclass
class _ApiPublicada:
    pagina_api_id: str
    nome: str
    familia: tuple[str, str]
    versoes: dict[str, PaginaPortal] = field(default_factory=dict)


class ColetorCatalogo:
    exemplo = False
    grupo = GRUPO_PORTAL

    def __init__(
        self,
        fonte_id: str,
        fonte: FonteConfig,
        *,
        cliente: httpx.Client | None = None,
        diretorio: Path | None = None,
        pausa: float = 0.3,
        base: str = CONFLUENCE_BASE,
    ) -> None:
        self.fonte_id = fonte_id
        self.parametros = ParametrosCatalogo.model_validate(fonte.parametros)
        self._cliente = cliente
        self._pausa = pausa
        self._base = base
        self.diretorio = diretorio

    def _pasta(self) -> Path:
        return self.diretorio or diretorio_dados()

    def _listar(self, conn: sqlite3.Connection, confluence: Confluence, cursor: str | None,
                agora: datetime) -> tuple[list[PaginaPortal], list[PaginaPortal], bool]:
        """(páginas sob a raiz, páginas que vieram do portal neste sync, se a listagem foi completa)."""
        raiz = self.parametros.pagina_especificacoes
        copia = {pagina.id: pagina for pagina in ler_copia(conn, raiz)}
        datas = [datetime.fromisoformat(p.alterada_em) for p in copia.values() if p.alterada_em]
        completa_em = _listagem_completa_em(cursor)
        if (not datas or completa_em is None
                or agora - completa_em >= timedelta(hours=self.parametros.horas_listagem_completa)):
            etapa = "Listando páginas do portal"
            informar_progresso(etapa, feito=0)
            listadas = listar_paginas(confluence, f"ancestor={raiz} and type=page", etapa)
            log.info("Catálogo: listagem completa, %d páginas", len(listadas))
            return listadas, listadas, True
        desde = (max(datas) - MARGEM_INCREMENTAL).date().isoformat()
        etapa = "Listando páginas alteradas no portal"
        informar_progresso(etapa, feito=0)
        listadas = listar_paginas(confluence, f'ancestor={raiz} and type=page and lastmodified >= "{desde}"', etapa)
        log.info("Catálogo: listagem incremental desde %s, %d páginas alteradas", desde, len(listadas))
        copia.update({pagina.id: pagina for pagina in listadas})
        return list(copia.values()), listadas, False

    def _apis_publicadas(self, paginas: list[PaginaPortal]) -> dict[str, _ApiPublicada]:
        raiz = self.parametros.pagina_especificacoes
        apis: dict[str, _ApiPublicada] = {}
        # Na listagem incremental, a página que não mudou guarda o título antigo dos ancestrais; o título
        # vem da própria página do ancestral, que volta ao mudar.
        titulos = {pagina.id: pagina.titulo for pagina in paginas}
        for pagina in paginas:
            ancestrais = pagina.abaixo_de(raiz)
            if not ancestrais or not RE_TECNICA.search(pagina.titulo):
                continue
            ancestrais = [(i, titulos.get(i, t)) for i, t in ancestrais]
            if any("histórico" in titulo.casefold() for _, titulo in ancestrais):
                continue
            versao = extrair_versao(pagina.titulo)
            if not versao:
                continue
            api = next(
                ((i, t) for i, t in reversed(ancestrais)
                 if not RE_PAGINA_DE_VERSAO.match(t) and not t.casefold().startswith("documentação técnica")),
                None,
            )
            if api is None:
                continue
            registro = apis.setdefault(api[0], _ApiPublicada(api[0], api[1], ancestrais[0]))
            atual = registro.versoes.get(versao)
            if atual is None or int(atual.id) < int(pagina.id):
                registro.versoes[versao] = pagina
        return apis

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        momento = para_iso(agora)
        acesso = Acesso(self._cliente or criar_cliente(), pausa=self._pausa)
        confluence = Confluence(acesso, self._base)
        pasta = self._pasta()

        existentes = {linha["pagina_api_id"]: dict(linha) for linha in conn.execute("SELECT * FROM api_endpoint")}
        paginas, listadas, completa = self._listar(conn, confluence, cursor, agora)
        apis = self._apis_publicadas(paginas)
        if not apis:
            raise ErroFontePublica("Nenhuma API encontrada em 'Especificações de APIs'; o portal mudou?")

        downloads = 0
        planos = []
        for indice, api in enumerate(apis.values()):
            informar_progresso("Conferindo as APIs", feito=indice, total=len(apis))
            referencia, candidata = escolher_versoes(list(api.versoes))
            pagina = api.versoes[referencia]
            antigo = existentes.get(api.pagina_api_id) or {}
            plano = {
                "api": api, "versao": referencia, "candidata": candidata, "pagina": pagina,
                "url_yaml": antigo.get("url_yaml"), "erro": None,
                "yaml_baixado": antigo.get("yaml_baixado", 0), "yaml_versao": antigo.get("yaml_versao"),
                "yaml_arquivo": antigo.get("yaml_arquivo"), "yaml_sha256": antigo.get("yaml_sha256"),
                "yaml_baixado_em": antigo.get("yaml_baixado_em"), "caminho": antigo.get("caminho"),
            }
            mudou_pagina = (antigo.get("pagina_tecnica_id") != pagina.id
                            or antigo.get("pagina_tecnica_versao") != pagina.versao)
            if antigo.get("versao") != referencia or mudou_pagina:
                plano["yaml_baixado"] = 0
            if mudou_pagina or not plano["url_yaml"]:
                try:
                    plano["url_yaml"] = self._link_yaml(confluence, pagina, referencia)
                except ErroFontePublica as erro:
                    plano["url_yaml"], plano["yaml_baixado"], plano["erro"] = None, 0, str(erro)
            arquivo = pasta / plano["yaml_arquivo"] if plano["yaml_arquivo"] else None
            if plano["yaml_baixado"] and (arquivo is None or not arquivo.exists()):
                plano["yaml_baixado"] = 0
            if not plano["yaml_baixado"] and plano["url_yaml"] and downloads < self.parametros.max_downloads:
                downloads += 1
                try:
                    plano.update(self._baixar(acesso, api.pagina_api_id, referencia, plano["url_yaml"], pasta, momento))
                except (ErroFontePublica, yaml.YAMLError) as erro:
                    plano["erro"] = str(erro)[:300]
            planos.append(plano)

        informar_progresso("Gravando no banco")
        resultado = self._gravar(conn, planos, existentes, momento)
        gravar_copia(conn, self.parametros.pagina_especificacoes, listadas, completa, momento)
        if completa:
            resultado.cursor = json.dumps({"listagem_completa_em": momento})
        return resultado

    def _link_yaml(self, confluence: Confluence, pagina: PaginaPortal, versao: str) -> str:
        corpo = confluence.pagina(pagina.id)["body"]["storage"]["value"]
        link = extrair_link_yaml(corpo, versao)
        if link is None:
            raise ErroFontePublica(f"A página '{pagina.titulo}' não traz o link do YAML")
        tipo, valor = link
        if tipo == "url":
            return exigir_host(valor, HOSTS_YAML)
        for anexo in confluence.anexos(pagina.id):
            if anexo.get("title") == valor and (anexo.get("_links") or {}).get("download"):
                return exigir_host(confluence.url(anexo["_links"]["download"]), HOSTS_YAML)
        raise ErroFontePublica(f"Anexo '{valor}' não encontrado na página '{pagina.titulo}'")

    def _baixar(self, acesso: Acesso, pagina_api_id: str, versao: str, url: str, pasta: Path, momento: str) -> dict:
        conteudo = acesso.obter(exigir_host(url, HOSTS_YAML)).content
        if len(conteudo) > LIMITE_YAML:
            raise ErroFontePublica(f"YAML maior que {LIMITE_YAML // (1024 * 1024)} MB")
        documento = yaml.load(conteudo, Loader=_CarregadorYaml)
        if not isinstance(documento, dict) or not ({"openapi", "swagger"} & set(documento)):
            raise ErroFontePublica("O arquivo baixado não é uma especificação OpenAPI")
        destino_relativo = Path("catalogo") / pagina_api_id / _nome_arquivo(versao)
        destino = pasta / destino_relativo
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(conteudo)
        for antigo in destino.parent.iterdir():
            if antigo != destino and antigo.is_file():
                antigo.unlink()
        info = documento.get("info") or {}
        return {
            "yaml_baixado": 1,
            "yaml_versao": str(info.get("version") or versao),
            "yaml_arquivo": destino_relativo.as_posix(),
            "yaml_sha256": hashlib.sha256(conteudo).hexdigest(),
            "yaml_baixado_em": momento,
            "caminho": caminho_base(documento),
            "erro": None,
        }

    def _gravar(self, conn: sqlite3.Connection, planos: list[dict], existentes: dict, momento: str) -> ResultadoColeta:
        novos = alterados = 0
        familias: dict[str, int] = {}
        for plano in planos:
            familia_pagina, familia_nome = plano["api"].familia
            if familia_pagina not in familias:
                conn.execute(
                    "INSERT INTO api_familia (pagina_id, nome, url, atualizado_em) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (pagina_id) DO UPDATE SET nome = excluded.nome, url = excluded.url, "
                    "atualizado_em = excluded.atualizado_em",
                    (familia_pagina, familia_nome, f"{self._base}/pages/viewpage.action?pageId={familia_pagina}",
                     momento),
                )
                familias[familia_pagina] = conn.execute(
                    "SELECT id FROM api_familia WHERE pagina_id = ?", (familia_pagina,)).fetchone()[0]

            api = plano["api"]
            antigo = existentes.get(api.pagina_api_id)
            if antigo is None:
                novos += 1
            elif antigo["versao"] != plano["versao"]:
                alterados += 1
            conn.execute(
                "INSERT INTO api_endpoint (familia_id, pagina_api_id, nome, caminho, versao, versao_candidata, "
                "pagina_tecnica_id, pagina_tecnica_versao, url_pagina, url_yaml, yaml_baixado, yaml_versao, "
                "yaml_arquivo, yaml_sha256, yaml_baixado_em, erro, publicado, criado_em, atualizado_em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?) "
                "ON CONFLICT (pagina_api_id) DO UPDATE SET familia_id = excluded.familia_id, nome = excluded.nome, "
                "caminho = excluded.caminho, versao = excluded.versao, versao_candidata = excluded.versao_candidata, "
                "pagina_tecnica_id = excluded.pagina_tecnica_id, pagina_tecnica_versao = excluded.pagina_tecnica_versao, "
                "url_pagina = excluded.url_pagina, url_yaml = excluded.url_yaml, yaml_baixado = excluded.yaml_baixado, "
                "yaml_versao = excluded.yaml_versao, yaml_arquivo = excluded.yaml_arquivo, "
                "yaml_sha256 = excluded.yaml_sha256, yaml_baixado_em = excluded.yaml_baixado_em, erro = excluded.erro, "
                "publicado = 1, atualizado_em = excluded.atualizado_em",
                (familias[familia_pagina], api.pagina_api_id, api.nome, plano["caminho"], plano["versao"],
                 plano["candidata"], plano["pagina"].id, plano["pagina"].versao, plano["pagina"].url,
                 plano["url_yaml"], plano["yaml_baixado"], plano["yaml_versao"], plano["yaml_arquivo"],
                 plano["yaml_sha256"], plano["yaml_baixado_em"], plano["erro"], momento, momento),
            )

        publicados = {p["api"].pagina_api_id for p in planos}
        for pagina_api_id in set(existentes) - publicados:
            conn.execute("UPDATE api_endpoint SET publicado = 0, atualizado_em = ? WHERE pagina_api_id = ? "
                         "AND publicado = 1", (momento, pagina_api_id))
        return ResultadoColeta(itens_novos=novos, itens_alterados=alterados)

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        total, com_yaml = conn.execute(
            "SELECT count(*), coalesce(sum(yaml_baixado), 0) FROM api_endpoint WHERE publicado = 1").fetchone()
        pendentes = [
            f"{linha['nome']} {linha['versao']}" for linha in conn.execute(
                "SELECT nome, versao FROM api_endpoint WHERE publicado = 1 AND yaml_baixado = 0 ORDER BY nome LIMIT 10")
        ]
        candidatas = conn.execute(
            "SELECT count(*) FROM api_endpoint WHERE publicado = 1 AND versao_candidata IS NOT NULL").fetchone()[0]
        familias = conn.execute(
            "SELECT count(DISTINCT familia_id) FROM api_endpoint WHERE publicado = 1").fetchone()[0]
        detalhes = {"familias": familias, "apis": total, "com_yaml": com_yaml, "pendentes": pendentes,
                    "versoes_candidatas": candidatas}
        tipo, aderencia = aderencia_publica(conn, "catalogo_openapi")
        detalhes.setdefault("observacoes", []).append(nota_cruzada(conn, "catalogo_openapi"))
        return MetricasFonte.por_razao(com_yaml, total, tipo, aderencia=aderencia, detalhes=detalhes)

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """As APIs publicadas no portal, uma a uma, com a versão de referência e o YAML baixado."""
        itens = [
            {"id": linha["pagina_api_id"], "nome": linha["nome"],
             "situacao": "baixado" if linha["yaml_baixado"] else ("erro" if linha["erro"] else "aguardando"),
             "erro": None if linha["yaml_baixado"] else linha["erro"], "link": linha["url_pagina"],
             "familia": linha["familia"], "versao": linha["versao"], "candidata": linha["versao_candidata"],
             "yaml_versao": linha["yaml_versao"], "yaml_baixado_em": linha["yaml_baixado_em"]}
            for linha in conn.execute(
                "SELECT e.pagina_api_id, e.nome, e.versao, e.versao_candidata, e.url_pagina, e.yaml_baixado, "
                "e.yaml_versao, e.yaml_baixado_em, e.erro, f.nome AS familia FROM api_endpoint e "
                "LEFT JOIN api_familia f ON f.id = e.familia_id WHERE e.publicado = 1 ORDER BY f.nome, e.nome")
        ]
        paginas = conn.execute("SELECT count(*) FROM pagina_portal WHERE raiz_id = ?",
                               (self.parametros.pagina_especificacoes,)).fetchone()[0]
        com_erro = secoes.contar(itens, "erro")
        return secoes.visao(
            rotulo_item="API", situacoes=SITUACOES_API, colunas=COLUNAS_API, itens=itens,
            indicadores=[
                secoes.indicador("APIs publicadas", len(itens),
                                 secoes.plural(len({i["familia"] for i in itens}), "família", "famílias")),
                secoes.indicador("YAMLs baixados", f"{secoes.contar(itens, 'baixado')} de {len(itens)}",
                                 f"até {self.parametros.max_downloads} por sincronização"),
                secoes.indicador("Com erro", com_erro, None, com_erro > 0),
                secoes.indicador("Versões candidatas", sum(1 for i in itens if i["candidata"])),
                secoes.indicador("Páginas do portal", paginas, "listadas abaixo das especificações"),
            ])

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        return secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)


# --- guia de UX --------------------------------------------------------------

TIPOS_PAGINA_GUIA = {"jornada": "Jornada", "boa_pratica": "Boa prática"}
SITUACOES_PAGINA_GUIA = {
    "aguardando": {"texto": "Texto pendente", "classe": "atencao",
                   "dica": "O texto da versão atual da página ainda não foi lido"},
    "lido": {"texto": "Lido", "classe": "ok"},
}
COLUNAS_PAGINA_GUIA = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("tipo", "Tipo"),
    secoes.coluna("secao", "Seção"),
    secoes.coluna("pagina_versao", "Versão da página", "numero"),
    secoes.coluna("atualizada_no_portal_em", "Atualizada no portal", "data_hora"),
]
RE_RAIZ_GUIA = re.compile(r"^v\.(\d+)\.(\d+)\.(\d+)\s+Guia de Experi[êe]ncia do Usu[áa]rio$", re.I)
RE_PREFIXO_VERSAO_GUIA = re.compile(r"^v\.\d+\.\d+\.\d+\s+")


class ParametrosGuiaUx(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pagina_guias: str = "17378512"
    max_paginas: int = Field(default=150, ge=0)
    prefixos_jornada: list[str] = Field(default_factory=lambda: [
        "Compartilhamento de Dados", "Pagamentos", "Vinculação de Conta (JSR)", "Portabilidade de Crédito",
    ])
    prefixos_boas_praticas: list[str] = Field(default_factory=lambda: [
        "Sobre o Guia > Experiência do Usuário", "Sobre o Guia > Orientações transversais", "Ambiente Open Finance",
    ])


def sem_prefixo_guia(titulo: str) -> str:
    return RE_PREFIXO_VERSAO_GUIA.sub("", titulo).strip()


def classificar_pagina_guia(caminho: str, parametros: ParametrosGuiaUx) -> str | None:
    def casa(prefixo: str) -> bool:
        return caminho == prefixo or caminho.startswith(prefixo + " > ")

    if any(casa(p) for p in parametros.prefixos_jornada):
        return "jornada"
    if any(casa(p) for p in parametros.prefixos_boas_praticas):
        return "boa_pratica"
    return None


class ColetorGuiaUx:
    exemplo = False
    grupo = GRUPO_PORTAL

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
        self.parametros = ParametrosGuiaUx.model_validate(fonte.parametros)
        self._cliente = cliente
        self._pausa = pausa
        self._base = base

    def _raiz_vigente(self, confluence: Confluence) -> tuple[str, str]:
        """(id, título) da versão mais nova do guia entre os filhos de `pagina_guias`.

        Lista os filhos em vez de buscar por título: a busca textual do portal é
        instável (a mesma consulta alterna entre 3 resultados e nenhum).
        """
        raizes = [
            (str(f["id"]), _limpar_titulo(f.get("title") or ""))
            for f in confluence.filhos(self.parametros.pagina_guias)
        ]
        raizes = [r for r in raizes if RE_RAIZ_GUIA.match(r[1])]
        if not raizes:
            raise ErroFontePublica("Guia de UX não encontrado no portal")
        return max(raizes, key=lambda r: tuple(int(n) for n in RE_RAIZ_GUIA.match(r[1]).groups()))

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        momento = para_iso(agora)
        acesso = Acesso(self._cliente or criar_cliente(), pausa=self._pausa)
        confluence = Confluence(acesso, self._base)

        informar_progresso("Localizando o guia vigente")
        raiz_id, raiz_titulo = self._raiz_vigente(confluence)
        versao_guia = raiz_titulo.split()[0]
        publicadas = []
        etapa = "Listando páginas do guia"
        informar_progresso(etapa, feito=0)
        for pagina in listar_paginas(confluence, f"ancestor={raiz_id} and type=page", etapa):
            ancestrais = pagina.abaixo_de(raiz_id)
            if ancestrais is None:
                continue
            trilha = [sem_prefixo_guia(t) for _, t in ancestrais] + [sem_prefixo_guia(pagina.titulo)]
            caminho = " > ".join(trilha)
            tipo = classificar_pagina_guia(caminho, self.parametros)
            if tipo:
                publicadas.append((pagina, tipo, trilha, caminho))
        if not publicadas:
            raise ErroFontePublica(f"Nenhuma jornada ou boa prática encontrada em '{raiz_titulo}'")

        existentes = {
            linha["pagina_id"]: dict(linha)
            for linha in conn.execute("SELECT pagina_id, pagina_versao, texto_versao, texto FROM jornada_referencia")
        }
        a_ler = [
            pagina for pagina, *_ in publicadas
            if (existentes.get(pagina.id) or {}).get("texto") is None
            or existentes[pagina.id]["texto_versao"] != pagina.versao
        ][: self.parametros.max_paginas]
        textos: dict[str, str] = {}
        for indice, pagina in enumerate(a_ler):
            informar_progresso("Lendo páginas do guia", feito=indice, total=len(a_ler))
            corpo = confluence.pagina(pagina.id)["body"]["storage"]["value"]
            textos[pagina.id] = html_para_texto(corpo)[:LIMITE_TEXTO]

        informar_progresso("Gravando no banco")

        novos = alterados = 0
        for pagina, tipo, trilha, caminho in publicadas:
            antigo = existentes.get(pagina.id)
            if antigo is None:
                novos += 1
            elif antigo["pagina_versao"] != pagina.versao:
                alterados += 1
            texto = textos.get(pagina.id)
            conn.execute(
                "INSERT INTO jornada_referencia (pagina_id, versao_guia, tipo, secao, caminho, nome, texto, url, "
                "pagina_versao, texto_versao, atualizada_no_portal_em, vigente, criado_em, atualizado_em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?) "
                "ON CONFLICT (pagina_id) DO UPDATE SET versao_guia = excluded.versao_guia, tipo = excluded.tipo, "
                "secao = excluded.secao, caminho = excluded.caminho, nome = excluded.nome, "
                "texto = coalesce(excluded.texto, jornada_referencia.texto), url = excluded.url, "
                "pagina_versao = excluded.pagina_versao, "
                "texto_versao = coalesce(excluded.texto_versao, jornada_referencia.texto_versao), "
                "atualizada_no_portal_em = excluded.atualizada_no_portal_em, vigente = 1, "
                "atualizado_em = excluded.atualizado_em",
                (pagina.id, versao_guia, tipo, trilha[0], caminho, trilha[-1], texto, pagina.url, pagina.versao,
                 pagina.versao if texto is not None else None, pagina.alterada_em, momento, momento),
            )
        vigentes = [p.id for p, *_ in publicadas]
        conn.execute(
            f"UPDATE jornada_referencia SET vigente = 0, atualizado_em = ? "
            f"WHERE vigente = 1 AND pagina_id NOT IN ({','.join('?' * len(vigentes))})",
            (momento, *vigentes),
        )
        return ResultadoColeta(cursor=versao_guia, itens_novos=novos, itens_alterados=alterados)

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        total, com_texto, jornadas, boas = conn.execute(
            "SELECT count(*), "
            "coalesce(sum(texto IS NOT NULL AND texto_versao = pagina_versao), 0), "
            "coalesce(sum(tipo = 'jornada'), 0), coalesce(sum(tipo = 'boa_pratica'), 0) "
            "FROM jornada_referencia WHERE vigente = 1"
        ).fetchone()
        versao = conn.execute(
            "SELECT versao_guia FROM jornada_referencia WHERE vigente = 1 LIMIT 1").fetchone()
        detalhes = {"versao_guia": versao[0] if versao else None, "jornadas": jornadas, "boas_praticas": boas}
        return MetricasFonte.por_razao(com_texto, total, "fixa", aderencia=1.0, detalhes=detalhes)

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """As páginas vigentes do guia (jornadas e boas práticas), uma a uma, com o texto lido ou pendente."""
        itens = [
            {"id": linha["pagina_id"], "nome": linha["nome"], "erro": None, "link": linha["url"],
             "situacao": "lido" if linha["lido"] else "aguardando", "tipo": TIPOS_PAGINA_GUIA.get(linha["tipo"]),
             "secao": linha["secao"], "pagina_versao": linha["pagina_versao"],
             "atualizada_no_portal_em": linha["atualizada_no_portal_em"]}
            for linha in conn.execute(
                "SELECT pagina_id, nome, url, tipo, secao, pagina_versao, atualizada_no_portal_em, "
                "texto IS NOT NULL AND texto_versao = pagina_versao AS lido FROM jornada_referencia "
                "WHERE vigente = 1 ORDER BY caminho")
        ]
        versao = conn.execute("SELECT versao_guia FROM jornada_referencia WHERE vigente = 1 LIMIT 1").fetchone()
        pendentes = secoes.contar(itens, "aguardando")
        return secoes.visao(
            rotulo_item="Página", situacoes=SITUACOES_PAGINA_GUIA, colunas=COLUNAS_PAGINA_GUIA, itens=itens,
            indicadores=[
                secoes.indicador("Versão do guia", versao[0] if versao else None),
                secoes.indicador("Páginas vigentes", len(itens)),
                secoes.indicador("Jornadas", sum(1 for i in itens if i["tipo"] == TIPOS_PAGINA_GUIA["jornada"])),
                secoes.indicador("Boas práticas",
                                 sum(1 for i in itens if i["tipo"] == TIPOS_PAGINA_GUIA["boa_pratica"])),
                secoes.indicador("Texto pendente", pendentes, f"até {self.parametros.max_paginas} por sincronização",
                                 pendentes > 0),
            ])

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        return secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)
