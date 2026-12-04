"""Coletor do diretório de participantes (#7).

Fonte: o JSON público de participantes do diretório do Open Finance. Cada
organização vira um `participante`; cada servidor de autorização, uma `marca`;
cada recurso de API com seus endpoints, linhas em `marca_endpoint`.

- Sync incremental: o pedido leva `If-None-Match` com o ETag da última coleta
  (304 = nada mudou) e, quando o JSON muda, só os participantes com hash
  diferente são regravados.
- O grupo Dream Bank é identificado pela raiz do CNPJ (`parametros.cnpjs_grupo_dream_bank`).
- O perfil de obrigatoriedade por marca e família é dado interno: vem de
  `data/perfil_obrigatoriedade.yaml`, é validado contra as marcas do Dream Bank e as
  famílias do diretório e espelhado na tabela a cada sync. Arquivo inválido
  derruba a coleta com a mensagem do erro.
- Aderência fixa em 100% até o cruzamento com dados internos.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Literal

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.dominios import familias_sem_dominio
from sentinela.http_publico import Acesso, ErroFontePublica, criar_cliente, exigir_host
from sentinela.interno.cruzamento import aderencia_publica, nota_cruzada

URL_PADRAO = "https://data.directory.openbankingbrasil.org.br/participants"
HOSTS = ("data.directory.openbankingbrasil.org.br",)
ARQUIVO_PERFIL = "perfil_obrigatoriedade.yaml"

# O status de cada participante no diretório, como situação na tela Coletas (#25); um status novo entra neutro.
SITUACOES_PARTICIPANTE = {
    "pending": {"texto": "Pendente", "classe": "atencao"},
    "active": {"texto": "Ativo", "classe": "ok"},
    "inactive": {"texto": "Inativo", "classe": "neutro"},
}
COLUNAS_PARTICIPANTE = [
    secoes.coluna("situacao", "Status", "situacao"),
    secoes.coluna("dream_bank", "Dream Bank", dica="Pela raiz do CNPJ do grupo na config local"),
    secoes.coluna("cnpj", "CNPJ", "codigo"),
    secoes.coluna("razao_social", "Razão social"),
    secoes.coluna("papeis", "Papéis", "lista"),
    secoes.coluna("marcas", "Marcas", "numero"),
    secoes.coluna("endpoints", "Endpoints", "numero"),
]
COLUNAS_MARCA_DREAM_BANK = [
    secoes.coluna("nome", "Marca"),
    secoes.coluna("status", "Status"),
    secoes.coluna("endpoints", "Endpoints", "numero"),
    secoes.coluna("issuer", "Issuer", "codigo"),
]


class ParametrosDiretorio(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cnpjs_grupo_dream_bank: list[str] = Field(default_factory=list)


class ErroPerfil(ValueError):
    pass


class PerfilMarca(BaseModel):
    model_config = ConfigDict(extra="forbid")

    marca: str
    familias: dict[str, Literal["obrigatoria", "opcional", "nao_se_aplica"]]
    observacao: str = ""


class PerfilArquivo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    marcas: list[PerfilMarca] = Field(default_factory=list)


def raiz_cnpj(cnpj: str | None) -> str:
    digitos = "".join(c for c in (cnpj or "") if c.isdigit())
    return digitos[:8]


def _data_br_para_iso(valor: str | None) -> str | None:
    """'01/08/2026' -> '2026-08-01'. Devolve None se não reconhecer."""
    if not valor:
        return None
    try:
        return datetime.strptime(valor.strip(), "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


# v2: listas ordenadas antes do hash. A cada republicação, o diretório devolve as listas
# (servidores, recursos, endpoints) em outra ordem; sem ordenar, ~1/4 dos participantes
# aparecia como "alterado" sem mudança real (medido em 17/11/2026: 23 de 105).
VERSAO_HASH = "v2"


def _canonico(valor):
    if isinstance(valor, dict):
        return {chave: _canonico(item) for chave, item in valor.items()}
    if isinstance(valor, list):
        itens = [_canonico(item) for item in valor]
        return sorted(itens, key=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False))
    return valor


def _hash(registro: dict) -> str:
    texto = json.dumps(_canonico(registro), sort_keys=True, ensure_ascii=False)
    return f"{VERSAO_HASH}:{hashlib.sha256(texto.encode()).hexdigest()}"


def _papeis(org: dict) -> list[str]:
    papeis = {
        claim.get("Role")
        for claim in org.get("OrgDomainRoleClaims") or []
        if claim.get("Role") and (claim.get("Status") or "Active") == "Active"
    }
    return sorted(papeis)


def _endpoints_da_marca(servidor: dict) -> list[tuple]:
    linhas = []
    for recurso in servidor.get("ApiResources") or []:
        urls = [e.get("ApiEndpoint") for e in recurso.get("ApiDiscoveryEndpoints") or [] if e.get("ApiEndpoint")]
        for url in sorted(set(urls)) or [""]:
            linhas.append((
                recurso.get("ApiResourceId") or "",
                recurso.get("ApiFamilyType") or "",
                recurso.get("ApiVersion"),
                recurso.get("Status"),
                recurso.get("CertificationStatus"),
                _data_br_para_iso(recurso.get("CertificationStartDate")),
                _data_br_para_iso(recurso.get("CertificationExpirationDate")),
                recurso.get("ApiCertificationUri"),
                url,
            ))
    return linhas


def carregar_perfil(conn: sqlite3.Connection, caminho: Path, momento: str) -> int | None:
    """Espelha o arquivo de perfil na tabela. Devolve quantas marcas foram lidas, ou None sem arquivo."""
    if not caminho.exists():
        conn.execute("DELETE FROM perfil_obrigatoriedade")
        return None
    try:
        bruto = yaml.safe_load(caminho.read_text(encoding="utf-8")) or {}
        perfil = PerfilArquivo.model_validate(bruto)
    except (yaml.YAMLError, ValidationError) as erro:
        raise ErroPerfil(f"Perfil de obrigatoriedade inválido ({caminho.name}): {erro}") from erro

    marcas_dream_bank = conn.execute("SELECT id, nome FROM marca WHERE eh_dream_bank = 1 AND listada = 1").fetchall()
    por_id = {m["id"]: m["id"] for m in marcas_dream_bank}
    por_nome: dict[str, list[str]] = {}
    for m in marcas_dream_bank:
        por_nome.setdefault(m["nome"].strip().casefold(), []).append(m["id"])
    familias_conhecidas = {
        linha[0] for linha in conn.execute("SELECT DISTINCT familia_api FROM marca_endpoint WHERE familia_api <> ''")
    }

    erros: list[str] = []
    linhas: list[tuple] = []
    vistas: set[str] = set()
    for item in perfil.marcas:
        ids = [por_id[item.marca]] if item.marca in por_id else por_nome.get(item.marca.strip().casefold(), [])
        if not ids:
            erros.append(f"marca '{item.marca}' não está entre as marcas do grupo Dream Bank no diretório")
            continue
        if len(ids) > 1:
            erros.append(f"marca '{item.marca}' é ambígua; use o AuthorisationServerId")
            continue
        marca_id = ids[0]
        if marca_id in vistas:
            erros.append(f"marca '{item.marca}' aparece mais de uma vez")
            continue
        vistas.add(marca_id)
        for familia, obrigatoriedade in item.familias.items():
            if familias_conhecidas and familia not in familias_conhecidas:
                erros.append(f"família '{familia}' (marca '{item.marca}') não existe no diretório")
                continue
            linhas.append((marca_id, familia, obrigatoriedade, item.observacao or None, momento))
    if erros:
        raise ErroPerfil(f"Perfil de obrigatoriedade inválido ({caminho.name}): " + "; ".join(erros))

    conn.execute("DELETE FROM perfil_obrigatoriedade")
    conn.executemany(
        "INSERT INTO perfil_obrigatoriedade (marca_id, familia_api, obrigatoriedade, observacao, atualizado_em) "
        "VALUES (?, ?, ?, ?, ?)",
        linhas,
    )
    return len(perfil.marcas)


class ColetorDiretorio:
    exemplo = False

    def __init__(
        self,
        fonte_id: str,
        fonte: FonteConfig,
        *,
        cliente: httpx.Client | None = None,
        diretorio: Path | None = None,
        pausa: float = 0.3,
    ) -> None:
        self.fonte_id = fonte_id
        self.parametros = ParametrosDiretorio.model_validate(fonte.parametros)
        self.url = exigir_host(fonte.urls.get("participantes") or URL_PADRAO, HOSTS)
        self._cliente = cliente
        self._pausa = pausa
        self.diretorio = diretorio
        self.perfil_marcas: int | None = None
        self.mapa = None   # #55: reconstrói o mapa de domínios e responsáveis; ligado por coletores.ligar_mapa

    def _acesso(self) -> Acesso:
        return Acesso(self._cliente or criar_cliente(), pausa=self._pausa)

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        momento = para_iso(agora)
        tem_dados = conn.execute("SELECT EXISTS (SELECT 1 FROM participante)").fetchone()[0]
        headers = {"If-None-Match": cursor} if cursor and tem_dados else None
        informar_progresso("Baixando o diretório")
        resposta = self._acesso().obter(self.url, headers=headers)

        novos = alterados = 0
        etag = resposta.headers.get("etag") or cursor
        if resposta.status_code != 304:
            try:
                organizacoes = resposta.json()
            except ValueError as erro:
                raise ErroFontePublica("O diretório não devolveu JSON") from erro
            if not isinstance(organizacoes, list):
                raise ErroFontePublica("O diretório devolveu um formato inesperado (esperava uma lista)")
            informar_progresso("Gravando no banco")
            novos, alterados = self._gravar(conn, organizacoes, momento)

        self._marcar_dream_bank(conn)
        pasta = self.diretorio or diretorio_dados()
        self.perfil_marcas = carregar_perfil(conn, pasta / ARQUIVO_PERFIL, momento)
        if self.mapa is not None:
            self.mapa(conn, agora)
        return ResultadoColeta(cursor=etag, itens_novos=novos, itens_alterados=alterados)

    def _gravar(self, conn: sqlite3.Connection, organizacoes: Iterable[dict], momento: str) -> tuple[int, int]:
        hashes = {linha["id"]: linha["hash"] for linha in conn.execute("SELECT id, hash FROM participante")}
        listados: set[str] = set()
        novos = alterados = 0
        for org in organizacoes:
            org_id = org.get("OrganisationId")
            if not org_id:
                continue
            listados.add(org_id)
            assinatura = _hash(org)
            if hashes.get(org_id) == assinatura:
                conn.execute("UPDATE participante SET listado = 1 WHERE id = ? AND listado = 0", (org_id,))
                continue
            if org_id in hashes and hashes[org_id].startswith(f"{VERSAO_HASH}:"):
                alterados += 1  # hash de versão anterior só é regravado, sem contar como alteração
            else:
                novos += 1
            self._gravar_participante(conn, org, assinatura, momento)

        for org_id in set(hashes) - listados:
            conn.execute("UPDATE participante SET listado = 0, atualizado_em = ? WHERE id = ? AND listado = 1",
                         (momento, org_id))
            conn.execute("UPDATE marca SET listada = 0, atualizado_em = ? WHERE participante_id = ? AND listada = 1",
                         (momento, org_id))
        return novos, alterados

    def _gravar_participante(self, conn: sqlite3.Connection, org: dict, assinatura: str, momento: str) -> None:
        org_id = org["OrganisationId"]
        conn.execute(
            "INSERT INTO participante (id, nome, razao_social, cnpj, status, papeis, listado, hash, criado_em, atualizado_em) "
            "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET nome = excluded.nome, razao_social = excluded.razao_social, "
            "cnpj = excluded.cnpj, status = excluded.status, papeis = excluded.papeis, listado = 1, "
            "hash = excluded.hash, atualizado_em = excluded.atualizado_em",
            (org_id, org.get("OrganisationName") or org.get("LegalEntityName") or org_id,
             org.get("LegalEntityName"), org.get("RegistrationNumber"), org.get("Status"),
             json.dumps(_papeis(org), ensure_ascii=False), assinatura, momento, momento),
        )
        marcas_atuais = set()
        for servidor in org.get("AuthorisationServers") or []:
            marca_id = servidor.get("AuthorisationServerId")
            if not marca_id:
                continue
            marcas_atuais.add(marca_id)
            conn.execute(
                "INSERT INTO marca (id, participante_id, nome, descricao, status, issuer, url_discovery, "
                "url_portal_desenvolvedor, listada, atualizado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?) "
                "ON CONFLICT (id) DO UPDATE SET participante_id = excluded.participante_id, nome = excluded.nome, "
                "descricao = excluded.descricao, status = excluded.status, issuer = excluded.issuer, "
                "url_discovery = excluded.url_discovery, url_portal_desenvolvedor = excluded.url_portal_desenvolvedor, "
                "listada = 1, atualizado_em = excluded.atualizado_em",
                (marca_id, org_id, servidor.get("CustomerFriendlyName") or marca_id,
                 servidor.get("CustomerFriendlyDescription"), servidor.get("Status"), servidor.get("Issuer"),
                 servidor.get("OpenIDDiscoveryDocument"), servidor.get("DeveloperPortalUri"), momento),
            )
            conn.execute("DELETE FROM marca_endpoint WHERE marca_id = ?", (marca_id,))
            conn.executemany(
                "INSERT OR IGNORE INTO marca_endpoint (marca_id, api_resource_id, familia_api, versao, status, "
                "certificacao_status, certificacao_inicio, certificacao_fim, url_certificacao, url) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(marca_id, *linha) for linha in _endpoints_da_marca(servidor)],
            )
        antigas = [
            linha["id"] for linha in conn.execute(
                "SELECT id FROM marca WHERE participante_id = ? AND listada = 1", (org_id,))
            if linha["id"] not in marcas_atuais
        ]
        for marca_id in antigas:
            conn.execute("UPDATE marca SET listada = 0, atualizado_em = ? WHERE id = ?", (momento, marca_id))
            conn.execute("DELETE FROM marca_endpoint WHERE marca_id = ?", (marca_id,))

    def _marcar_dream_bank(self, conn: sqlite3.Connection) -> None:
        raizes = {raiz_cnpj(c) for c in self.parametros.cnpjs_grupo_dream_bank if raiz_cnpj(c)}
        for linha in conn.execute("SELECT id, cnpj, eh_dream_bank FROM participante").fetchall():
            eh_dream_bank = int(raiz_cnpj(linha["cnpj"]) in raizes)
            if eh_dream_bank != linha["eh_dream_bank"]:
                conn.execute("UPDATE participante SET eh_dream_bank = ? WHERE id = ?", (eh_dream_bank, linha["id"]))
        conn.execute(
            "UPDATE marca SET eh_dream_bank = (SELECT p.eh_dream_bank FROM participante p WHERE p.id = marca.participante_id) "
            "WHERE eh_dream_bank <> (SELECT p.eh_dream_bank FROM participante p WHERE p.id = marca.participante_id)"
        )

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        listados = conn.execute("SELECT count(*) FROM participante WHERE listado = 1").fetchone()[0]
        marcas = conn.execute("SELECT count(*) FROM marca WHERE listada = 1").fetchone()[0]
        endpoints = conn.execute(
            "SELECT count(*) FROM marca_endpoint e JOIN marca m ON m.id = e.marca_id WHERE m.listada = 1"
        ).fetchone()[0]
        marcas_dream_bank = [
            linha["nome"] for linha in conn.execute(
                "SELECT nome FROM marca WHERE eh_dream_bank = 1 AND listada = 1 ORDER BY nome")
        ]
        perfis = conn.execute("SELECT count(DISTINCT marca_id) FROM perfil_obrigatoriedade").fetchone()[0]
        detalhes = {
            "participantes": listados,
            "marcas": marcas,
            "endpoints": endpoints,
            "marcas_dream_bank": marcas_dream_bank,
            "perfil_obrigatoriedade": {"marcas": perfis} if perfis else "ausente",
        }
        tipo, aderencia = aderencia_publica(conn, "diretorio")
        detalhes.setdefault("observacoes", []).append(nota_cruzada(conn, "diretorio"))
        if sem_dominio := familias_sem_dominio(conn):
            detalhes["observacoes"].append(
                f"{secoes.plural(len(sem_dominio), 'família sem domínio', 'famílias sem domínio')} em "
                f"config/dominios.yaml: {', '.join(sem_dominio[:4])}" + ("…" if len(sem_dominio) > 4 else ""))
        return MetricasFonte.por_razao(listados, listados, tipo, aderencia=aderencia, detalhes=detalhes)

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """Os participantes listados no diretório, um a um, com o status, as marcas e os endpoints, e as marcas do
        Dream Bank à parte."""
        situacoes = dict(SITUACOES_PARTICIPANTE)
        itens = []
        for linha in conn.execute(
                "SELECT p.id, p.nome, p.razao_social, p.cnpj, p.status, p.papeis, p.eh_dream_bank, "
                "(SELECT count(*) FROM marca m WHERE m.participante_id = p.id AND m.listada = 1) AS marcas, "
                "(SELECT count(*) FROM marca_endpoint e JOIN marca m ON m.id = e.marca_id "
                " WHERE m.participante_id = p.id AND m.listada = 1) AS endpoints "
                "FROM participante p WHERE p.listado = 1 ORDER BY p.eh_dream_bank DESC, p.nome"):
            situacao = (linha["status"] or "sem_status").casefold()
            situacoes.setdefault(situacao, {"texto": linha["status"] or "Sem status", "classe": "neutro"})
            itens.append({
                "id": linha["id"], "nome": linha["nome"], "situacao": situacao, "erro": None,
                "razao_social": linha["razao_social"], "cnpj": linha["cnpj"],
                "papeis": json.loads(linha["papeis"] or "[]"), "marcas": linha["marcas"],
                "endpoints": linha["endpoints"], "dream_bank": "Sim" if linha["eh_dream_bank"] else None,
            })
        marcas = [
            {"nome": linha["nome"], "status": linha["status"], "endpoints": linha["endpoints"],
             "issuer": linha["issuer"]}
            for linha in conn.execute(
                "SELECT m.nome, m.status, m.issuer, (SELECT count(*) FROM marca_endpoint e WHERE e.marca_id = m.id) "
                "AS endpoints FROM marca m WHERE m.eh_dream_bank = 1 AND m.listada = 1 ORDER BY m.nome")
        ]
        perfis = conn.execute("SELECT count(DISTINCT marca_id) FROM perfil_obrigatoriedade").fetchone()[0]
        return secoes.visao(
            rotulo_item="Participante", situacoes=situacoes, colunas=COLUNAS_PARTICIPANTE, itens=itens,
            indicadores=[
                secoes.indicador("Participantes listados", len(itens)),
                secoes.indicador("Ativos", secoes.contar(itens, "active")),
                secoes.indicador("Marcas", sum(i["marcas"] for i in itens)),
                secoes.indicador("Endpoints", sum(i["endpoints"] for i in itens)),
                secoes.indicador("Marcas do Dream Bank", len(marcas), None, not marcas),
                secoes.indicador("Perfil de obrigatoriedade", secoes.plural(perfis, "marca", "marcas") if perfis
                                 else "ausente", f"em data/{ARQUIVO_PERFIL}", not perfis),
            ],
            tabelas=[secoes.tabela("Marcas do Dream Bank", COLUNAS_MARCA_DREAM_BANK, marcas,
                                   vazio="Nenhuma marca do Dream Bank no diretório: confira os CNPJs do grupo na "
                                         "config local.")])

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        return secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)
