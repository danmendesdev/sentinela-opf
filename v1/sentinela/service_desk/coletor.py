"""Coletor do Service Desk do Open Finance (SysAid 24.4): chamados e anexos (#9).

API REST v1 do SysAid, conferida na instalação real em 17/11/2026:
- `POST /login` com `{"account_id", "user_name", "password"}` devolve o cookie `JSESSIONID`;
- `GET /sr/count?type=all` e `GET /sr?type=all&fields=...&offset=&limit=` listam os chamados
  (sem `sort`, a ordem é por id crescente, estável durante a paginação);
- `GET /sr/{id}?fields=attachments` traz os anexos (`fileId`, `fileName`, `fileDate`);
- `GET /sr/{id}/attachment/{fileId}` baixa o anexo.

O filtro por data de alteração da listagem não funciona nesta instalação. Por isso a
listagem enxuta é completa a cada sincronização (são poucas centenas de chamados), e o
incremental está no detalhe: só o chamado com `update_time` diferente do gravado tem a
lista de anexos relida, e só o anexo que ainda não temos é baixado.

Login: uma única tentativa por sincronização. Falhas seguidas ativam o captcha da tela de
login, então um login recusado nunca é repetido. A credencial vem do cofre na hora e não
vai para log, banco nem mensagem de erro.

Da listagem fica o título, que a tela Coletas mostra desde a #54. A descrição, as notas e as pessoas do chamado
vêm do histórico do painel (`historico.py`), não desta API: os nomes desses campos aqui não foram conferidos.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.credenciais import obter_credencial
from sentinela.http_publico import USER_AGENT, exigir_host
from sentinela.nucleo import Deteccao

HOSTS = ("servicedesk.openfinancebrasil.org.br",)
URL_PADRAO = "https://servicedesk.openfinancebrasil.org.br/api/v1"
CAMPOS_LISTA = ("title", "status", "sr_type", "problem_type", "problem_sub_type", "third_level_category",
                "insert_time", "update_time", "due_date", "close_time")
CAMPOS_DETALHE = ("update_time", "attachments")
STATUS_REPETIR = {429, 500, 502, 503, 504}
TENTATIVAS_MAXIMAS = 5
LIMITE_ANEXO = 500 * 1024 * 1024
LACUNAS_LISTADAS = 5
TIPO_CHAMADO = "chamado"
RE_STATUS_ENCERRADO = re.compile(r"encerrad|fechad|resolvid|cancelad|conclu", re.I)
FUSO_SYSAID = ZoneInfo("America/Sao_Paulo")  # as legendas de data do SysAid vêm em horário de Brasília
PASTA_ANEXOS = Path("service_desk") / "anexos"

SITUACOES_CHAMADO = {
    "erro": {"texto": "Com erro", "classe": "erro",
             "dica": f"A lista de anexos não pôde ser lida, ou um anexo falhou {TENTATIVAS_MAXIMAS} vezes"},
    "aguardando": {"texto": "Aguardando", "classe": "atencao",
                   "dica": "A lista de anexos ou um anexo ainda não foi lido: a próxima sincronização tenta"},
    "lido": {"texto": "Lido", "classe": "ok", "dica": "A lista de anexos e todos os anexos foram lidos"},
}
COLUNAS_CHAMADO = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("titulo", "Título"),
    secoes.coluna("categoria", "Categoria"),
    secoes.coluna("status", "Status no SysAid"),
    secoes.coluna("aberto_em", "Aberto em", "data_hora"),
    secoes.coluna("prazo_em", "Prazo", "data_hora"),
    secoes.coluna("fora_do_prazo", "Fora do prazo", dica="Aberto e com o prazo vencido"),
    secoes.coluna("encerrado_em", "Encerrado em", "data_hora"),
    secoes.coluna("anexos", "Anexos lidos"),
    secoes.coluna("card", "Card", dica="A fonte em cujo card o chamado conta"),
]
SITUACOES_ANEXO = {
    "erro": {"texto": "Com erro", "classe": "erro", "dica": f"Falhou {TENTATIVAS_MAXIMAS} vezes: não é mais tentado"},
    "aguardando": {"texto": "Aguardando", "classe": "atencao", "dica": "A próxima sincronização tenta baixar"},
    "lido": {"texto": "Baixado", "classe": "ok"},
}
COLUNAS_ANEXO = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("arquivo", "Arquivo", "codigo"),
    secoes.coluna("enviado_em", "Enviado em", "data_hora"),
    secoes.coluna("tamanho", "Bytes", "numero"),
    secoes.coluna("tentativas", "Tentativas", "numero"),
    secoes.coluna("erro", "Erro"),
]

MENSAGEM_LOGIN_RECUSADO = (
    "Login no Service Desk recusado (HTTP {status}). Confira o usuário e a senha no cofre "
    "(chaves {chave}_usuario e {chave}). O login não é repetido nesta sincronização para não ativar o captcha."
)


class ErroServiceDesk(RuntimeError):
    pass


class ParametrosServiceDesk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conta: str = "obkbrasil"                                  # accountID público da página de login
    max_anexos: int = Field(default=300, ge=0)                # downloads de anexo por sincronização
    tamanho_pagina: int = Field(default=200, ge=1, le=500)


# --- leitura das respostas ---------------------------------------------------

@dataclass(frozen=True)
class Chamado:
    id: int
    titulo: str
    status: str | None
    status_id: int | None
    tipo: str | None
    categoria: str | None
    subcategoria: str | None
    terceiro_nivel: str | None
    aberto_em: str | None
    alterado_em: str | None
    alterado_ms: int | None
    prazo_em: str | None
    encerrado_em: str | None


@dataclass(frozen=True)
class AnexoListado:
    file_id: str
    nome: str
    enviado_em: str | None


def ms_para_iso(valor: Any) -> str | None:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or valor <= 0:
        return None
    return para_iso(datetime.fromtimestamp(valor / 1000, UTC))


def legenda_para_iso(texto: Any) -> str | None:
    """Converte a legenda de data do SysAid ("18-08-2025 10:48", horário de Brasília) para ISO em UTC."""
    if not isinstance(texto, str):
        return None
    for formato in ("%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M"):
        try:
            return para_iso(datetime.strptime(texto.strip(), formato).replace(tzinfo=FUSO_SYSAID))
        except ValueError:
            continue
    return None


def _campos(sr: dict) -> dict[str, dict]:
    return {item["key"]: item for item in sr.get("info") or [] if isinstance(item, dict) and item.get("key")}


def _texto(item: dict | None) -> str | None:
    if not item:
        return None
    for valor in (item.get("valueCaption"), item.get("value")):
        if valor not in (None, "") and not isinstance(valor, (list, dict)):
            return str(valor).strip() or None
    return None


def ler_chamado(sr: dict) -> Chamado:
    try:
        chamado_id = int(sr["id"])
    except (KeyError, TypeError, ValueError):
        raise ErroServiceDesk("Chamado sem id na resposta do Service Desk; a API mudou?") from None
    campos = _campos(sr)
    status = campos.get("status") or {}
    alterado = (campos.get("update_time") or {}).get("value")
    return Chamado(
        id=chamado_id,
        titulo=_texto(campos.get("title")) or f"Chamado {chamado_id}",
        status=_texto(status),
        status_id=status.get("value") if isinstance(status.get("value"), int) else None,
        tipo=_texto(campos.get("sr_type")),
        categoria=_texto(campos.get("problem_type")),
        subcategoria=_texto(campos.get("problem_sub_type")),
        terceiro_nivel=_texto(campos.get("third_level_category")),
        aberto_em=ms_para_iso((campos.get("insert_time") or {}).get("value")),
        alterado_em=ms_para_iso(alterado),
        alterado_ms=int(alterado) if isinstance(alterado, (int, float)) and not isinstance(alterado, bool) else None,
        prazo_em=ms_para_iso((campos.get("due_date") or {}).get("value")),
        encerrado_em=ms_para_iso((campos.get("close_time") or {}).get("value")),
    )


def ler_anexos(sr: dict) -> list[AnexoListado]:
    campo = _campos(sr).get("attachments")
    if campo is None:
        raise ErroServiceDesk("O detalhe do chamado veio sem o campo de anexos; a API mudou?")
    anexos = []
    for item in campo.get("value") or []:
        if not isinstance(item, dict) or not item.get("fileId"):
            continue
        anexos.append(AnexoListado(file_id=str(item["fileId"]), nome=str(item.get("fileName") or item["fileId"]),
                                   enviado_em=legenda_para_iso(item.get("fileDate"))))
    return anexos


def chamado_aberto(encerrado_em: str | None, status: str | None) -> bool:
    return encerrado_em is None and not RE_STATUS_ENCERRADO.search(status or "")


def _campo(chamado: Chamado | sqlite3.Row, nome: str) -> Any:
    """O chamado vem da API (`Chamado`) ou do banco (linha da tabela `chamado`)."""
    return chamado[nome] if isinstance(chamado, sqlite3.Row) else getattr(chamado, nome)


def fora_do_prazo(chamado: Chamado | sqlite3.Row, momento: str) -> bool:
    prazo = _campo(chamado, "prazo_em")
    aberto = chamado_aberto(_campo(chamado, "encerrado_em"), _campo(chamado, "status"))
    return bool(prazo) and prazo < momento and aberto


def rota_da_categoria(chamado: Chamado | sqlite3.Row) -> str:
    partes = [p for p in (_campo(chamado, "categoria"), _campo(chamado, "subcategoria"),
                          _campo(chamado, "terceiro_nivel")) if p]
    return " / ".join(partes).replace("|", "/") or "sem categoria"


def normalizar_categoria(texto: str) -> str:
    return " / ".join(" ".join(parte.split()).casefold() for parte in texto.split("/") if parte.strip())


def na_categoria(chamado: Chamado | sqlite3.Row, prefixos: list[str]) -> bool:
    """Se "categoria / subcategoria [/ terceiro nível]" começa por um dos prefixos (já normalizados)."""
    caminho = normalizar_categoria(" / ".join(
        p for p in (_campo(chamado, "categoria"), _campo(chamado, "subcategoria"), _campo(chamado, "terceiro_nivel"))
        if p))
    return any(caminho == prefixo or caminho.startswith(prefixo + " / ") for prefixo in prefixos)


def deteccao_chamado(origem: str, chamado: Chamado | sqlite3.Row, *, item: str | None = None) -> Deteccao:
    """Chamado aberto: um incidente a triar (#32). O nome é o título do chamado; o prazo do SLA é o regulatório."""
    prazo, rota = _campo(chamado, "prazo_em"), rota_da_categoria(chamado)
    titulo = _campo(chamado, "titulo") or f"Chamado #{_campo(chamado, 'id')}"
    sufixo = f" (prazo {_data_br(prazo)})" if prazo else " (sem prazo)"
    return Deteccao(
        origem=origem,
        rota=rota,
        tipo=TIPO_CHAMADO,
        nome=f"{titulo}{sufixo}",
        triar=True,
        descricao=(f"Chamado #{_campo(chamado, 'id')} ({_campo(chamado, 'status') or 'sem status'}), "
                   f"prazo {_data_br(prazo)}: {titulo}"),
        evidencia_tipo="chamado",
        evidencia_id=str(_campo(chamado, "id")),
        prazo_regulatorio=prazo,
        item=item,
        referencia=f"chamado:{_campo(chamado, 'id')}",
        ocorrido_em=_campo(chamado, "aberto_em"),
    )


def nome_seguro(nome: str) -> str:
    seguro = re.sub(r"[^\w.\-]+", "_", nome, flags=re.ASCII).strip("._")
    return (seguro or "anexo")[-120:]


def _data_br(iso: str | None) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else "?"


# --- cliente da API ----------------------------------------------------------

class ClienteSysAid:
    """Sessão na API do SysAid: um login, repetição em 5xx e 429 e um novo login se a sessão expirar."""

    def __init__(
        self,
        base: str,
        conta: str,
        credenciais: Callable[[], tuple[str, str]],
        cliente: httpx.Client,
        *,
        chave: str = "service_desk",
        pausa: float = 0.3,
        tentativas: int = 3,
        espera: float = 2.0,
    ) -> None:
        self.base = base.rstrip("/")
        self.conta = conta
        self._credenciais = credenciais
        self._cliente = cliente
        self._chave = chave
        self.pausa = pausa
        self.tentativas = tentativas
        self.espera = espera
        self._ultima = 0.0
        self._sessao = False
        self._relogou = False
        self.logins = 0
        self.requisicoes = 0

    def entrar(self) -> None:
        usuario, senha = self._credenciais()
        self.logins += 1
        try:
            resposta = self._cliente.post(
                f"{self.base}/login", headers={"Accept": "application/json"},
                json={"account_id": self.conta, "user_name": usuario, "password": senha})
        except httpx.TransportError as erro:
            raise ErroServiceDesk(
                f"Falha de rede no login do Service Desk ({type(erro).__name__}); o login não foi repetido.") from None
        finally:
            del usuario, senha
        if resposta.status_code != 200 or "JSESSIONID" not in self._cliente.cookies:
            raise ErroServiceDesk(MENSAGEM_LOGIN_RECUSADO.format(status=resposta.status_code, chave=self._chave))
        self._sessao = True

    def _esperar(self) -> None:
        intervalo = self.pausa - (time.monotonic() - self._ultima)
        if intervalo > 0:
            time.sleep(intervalo)
        self._ultima = time.monotonic()

    def _com_repeticao(self, caminho: str, fazer: Callable[[], httpx.Response]) -> httpx.Response:
        ultimo = ""
        tentativa = 0
        while tentativa < self.tentativas:
            tentativa += 1
            self._esperar()
            self.requisicoes += 1
            try:
                resposta = fazer()
            except httpx.TransportError as erro:
                ultimo = type(erro).__name__
            else:
                if resposta.status_code == 401 and self._sessao and not self._relogou:
                    # Sessão expirada: um novo login (com a credencial que acabou de funcionar), uma vez só.
                    self._relogou = True
                    self._cliente.cookies.clear()
                    self.entrar()
                    tentativa -= 1
                    continue
                if resposta.status_code < 400:
                    return resposta
                ultimo = f"HTTP {resposta.status_code}"
                if resposta.status_code not in STATUS_REPETIR:
                    break
            if tentativa < self.tentativas:
                time.sleep(self.espera * tentativa)
        raise ErroServiceDesk(f"Falha ao acessar o Service Desk em {caminho}: {ultimo}")

    def json(self, caminho: str, params: dict[str, Any] | None = None) -> Any:
        resposta = self._com_repeticao(caminho, lambda: self._cliente.get(
            self.base + caminho, params=params, headers={"Accept": "application/json"}))
        try:
            return resposta.json()
        except ValueError:
            raise ErroServiceDesk(f"Resposta não é JSON em {caminho}") from None

    def listar_chamados(self, campos: tuple[str, ...], tamanho_pagina: int) -> list[dict]:
        contagem = self.json("/sr/count", {"type": "all"})
        total = contagem.get("count") if isinstance(contagem, dict) else None
        chamados: dict[str, dict] = {}
        offset = 0
        while True:
            pagina = self.json("/sr", {"type": "all", "fields": ",".join(campos),
                                       "offset": offset, "limit": tamanho_pagina})
            if not isinstance(pagina, list):
                raise ErroServiceDesk("A listagem de chamados não veio como lista; a API mudou?")
            novos = 0
            for sr in pagina:
                if isinstance(sr, dict) and str(sr.get("id")) not in chamados:
                    chamados[str(sr.get("id"))] = sr
                    novos += 1
            informar_progresso("Listando chamados", feito=len(chamados), total=total)
            if len(pagina) < tamanho_pagina or novos == 0:
                return list(chamados.values())
            offset += len(pagina)

    def baixar(self, caminho: str, destino: Path) -> tuple[int, str]:
        """Baixa em streaming para `destino` (via arquivo temporário). Devolve (tamanho, sha256)."""

        def fazer() -> httpx.Response:
            resposta = self._cliente.send(self._cliente.build_request("GET", self.base + caminho), stream=True)
            if resposta.status_code >= 400:
                resposta.read()
                resposta.close()
            return resposta

        resposta = self._com_repeticao(caminho, fazer)
        temporario = destino.with_name(destino.name + ".parcial")
        try:
            if resposta.headers.get("content-type", "").lower().startswith("text/html"):
                raise ErroServiceDesk("O Service Desk devolveu uma página HTML em vez do anexo")
            destino.parent.mkdir(parents=True, exist_ok=True)
            resumo = hashlib.sha256()
            tamanho = 0
            with temporario.open("wb") as arquivo:
                for bloco in resposta.iter_bytes():
                    tamanho += len(bloco)
                    if tamanho > LIMITE_ANEXO:
                        raise ErroServiceDesk(f"Anexo acima do limite de {LIMITE_ANEXO // (1024 * 1024)} MB")
                    resumo.update(bloco)
                    arquivo.write(bloco)
            temporario.replace(destino)
            return tamanho, resumo.hexdigest()
        except httpx.TransportError as erro:
            raise ErroServiceDesk(f"Falha de rede ao baixar o anexo ({type(erro).__name__})") from None
        finally:
            resposta.close()
            temporario.unlink(missing_ok=True)


# --- coletor -----------------------------------------------------------------

class ColetorServiceDesk:
    exemplo = False

    def __init__(
        self,
        fonte_id: str,
        fonte: FonteConfig,
        *,
        cliente: httpx.Client | None = None,
        diretorio: Path | None = None,
        pausa: float = 0.3,
        credencial: Callable[[str], str] = obter_credencial,
    ) -> None:
        self.fonte_id = fonte_id
        self.parametros = ParametrosServiceDesk.model_validate(fonte.parametros)
        self.base = exigir_host(fonte.urls.get("api") or URL_PADRAO, HOSTS).rstrip("/")
        self.chave = fonte.chave_credencial or "service_desk"
        self.diretorio = diretorio
        self._cliente = cliente
        self._pausa = pausa
        self._credencial = credencial
        self._cedidas: list[tuple[str, list[str]]] = []  # (nome da fonte, categorias normalizadas)

    def _pasta(self) -> Path:
        return self.diretorio or diretorio_dados()

    def _credenciais(self) -> tuple[str, str]:
        return self._credencial(f"{self.chave}_usuario"), self._credencial(self.chave)

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        momento = para_iso(agora)
        existentes = {
            linha["id"]: dict(linha)
            for linha in conn.execute("SELECT id, alterado_ms, anexos_lidos, visivel FROM chamado")
        }
        anexos_gravados = {
            (linha["chamado_id"], linha["file_id"]): dict(linha)
            for linha in conn.execute(
                "SELECT chamado_id, file_id, nome, enviado_em, caminho, baixado, tentativas, presente FROM anexo")
        }

        cliente = self._cliente or httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=120)
        api = ClienteSysAid(self.base, self.parametros.conta, self._credenciais, cliente,
                            chave=self.chave, pausa=self._pausa)
        try:
            informar_progresso("Entrando no Service Desk")
            api.entrar()
            listados = [ler_chamado(sr) for sr in api.listar_chamados(CAMPOS_LISTA, self.parametros.tamanho_pagina)]
            if not listados:
                raise ErroServiceDesk("A listagem de chamados veio vazia; a credencial perdeu o acesso?")

            a_ler = [c for c in listados if c.id not in existentes
                     or existentes[c.id]["alterado_ms"] != c.alterado_ms or not existentes[c.id]["anexos_lidos"]]
            detalhes: dict[int, list[AnexoListado] | str] = {}
            for indice, chamado in enumerate(a_ler):
                informar_progresso("Lendo chamados alterados", feito=indice, total=len(a_ler))
                try:
                    detalhes[chamado.id] = ler_anexos(
                        api.json(f"/sr/{chamado.id}", {"fields": ",".join(CAMPOS_DETALHE)}))
                except ErroServiceDesk as erro:
                    detalhes[chamado.id] = str(erro)[:300]

            fila = self._fila_de_downloads({c.id for c in listados}, detalhes, anexos_gravados)
            baixados: dict[tuple[int, str], dict | str] = {}
            for indice, (chave, nome) in enumerate(fila):
                informar_progresso("Baixando anexos", feito=indice, total=len(fila))
                relativo = PASTA_ANEXOS / str(chave[0]) / f"{nome_seguro(chave[1])}__{nome_seguro(nome)}"
                try:
                    tamanho, sha256 = api.baixar(f"/sr/{chave[0]}/attachment/{quote(chave[1], safe='')}",
                                                 self._pasta() / relativo)
                    baixados[chave] = {"caminho": relativo.as_posix(), "tamanho": tamanho, "sha256": sha256}
                except ErroServiceDesk as erro:
                    baixados[chave] = str(erro)[:300]
        finally:
            if self._cliente is None:
                cliente.close()

        informar_progresso("Gravando no banco")
        novos, alterados = self._gravar(conn, listados, existentes, detalhes, anexos_gravados, baixados, momento)

        visiveis = {c.id for c in listados}
        # O chamado de outra fonte (MQD, FVP) entrega o retrato vazio: ele é incidente no card daquela fonte.
        retratos = [
            (f"service_desk:chamado/{c.id}",
             [self._deteccao(c)] if chamado_aberto(c.encerrado_em, c.status) and self.dono(c) is None else [])
            for c in listados
        ]
        retratos += [(f"service_desk:chamado/{chamado_id}", []) for chamado_id, antigo in existentes.items()
                     if chamado_id not in visiveis and antigo["visivel"]]
        marcas = [c.alterado_ms for c in listados if c.alterado_ms]
        return ResultadoColeta(cursor=str(max(marcas)) if marcas else cursor, itens_novos=novos,
                               itens_alterados=alterados, retratos=retratos)

    def _fila_de_downloads(
        self,
        visiveis: set[int],
        detalhes: dict[int, list[AnexoListado] | str],
        anexos_gravados: dict[tuple[int, str], dict],
    ) -> list[tuple[tuple[int, str], str]]:
        """Anexos a baixar: os novos e os pendentes, menos tentativas primeiro e os mais recentes antes."""
        atuais = {(chamado_id, a.file_id): a for chamado_id, anexos in detalhes.items()
                  if isinstance(anexos, list) for a in anexos}
        candidatos: list[tuple[int, str, tuple[int, str], str]] = []
        for chave, linha in anexos_gravados.items():
            relido = isinstance(detalhes.get(chave[0]), list)
            if chave[0] not in visiveis or (relido and chave not in atuais) or (not relido and not linha["presente"]):
                continue
            arquivo_sumiu = linha["baixado"] and not (linha["caminho"] and (self._pasta() / linha["caminho"]).exists())
            if (linha["baixado"] and not arquivo_sumiu) or (not linha["baixado"] and linha["tentativas"] >= TENTATIVAS_MAXIMAS):
                continue
            candidatos.append((linha["tentativas"], linha["enviado_em"] or "", chave, linha["nome"]))
        for chave, anexo in atuais.items():
            if chave not in anexos_gravados:
                candidatos.append((0, anexo.enviado_em or "", chave, anexo.nome))
        candidatos.sort(key=lambda c: c[1], reverse=True)
        candidatos.sort(key=lambda c: c[0])
        return [(chave, nome) for _, _, chave, nome in candidatos[: self.parametros.max_anexos]]

    def _gravar(
        self,
        conn: sqlite3.Connection,
        listados: list[Chamado],
        existentes: dict[int, dict],
        detalhes: dict[int, list[AnexoListado] | str],
        anexos_gravados: dict[tuple[int, str], dict],
        baixados: dict[tuple[int, str], dict | str],
        momento: str,
    ) -> tuple[int, int]:
        novos = alterados = 0
        for c in listados:
            antigo = existentes.get(c.id)
            detalhe = detalhes.get(c.id)
            lidos = isinstance(detalhe, list) or (detalhe is None and bool(antigo and antigo["anexos_lidos"]))
            erro = detalhe if isinstance(detalhe, str) else None
            valores = (c.titulo, c.status, c.status_id, c.tipo, c.categoria, c.subcategoria, c.terceiro_nivel,
                       c.aberto_em, c.alterado_em, c.alterado_ms, c.prazo_em, c.encerrado_em, int(lidos), erro, momento)
            if antigo is None:
                conn.execute(
                    "INSERT INTO chamado (titulo, status, status_id, tipo, categoria, subcategoria, terceiro_nivel, "
                    "aberto_em, alterado_em, alterado_ms, prazo_em, encerrado_em, anexos_lidos, erro, atualizado_em, "
                    "id, visivel, criado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
                    (*valores, c.id, momento))
                novos += 1
                continue
            conn.execute(
                "UPDATE chamado SET titulo = ?, status = ?, status_id = ?, tipo = ?, categoria = ?, subcategoria = ?, "
                "terceiro_nivel = ?, aberto_em = ?, alterado_em = ?, alterado_ms = ?, prazo_em = ?, encerrado_em = ?, "
                "anexos_lidos = ?, erro = ?, atualizado_em = ?, visivel = 1 WHERE id = ?",
                (*valores, c.id))
            if antigo["alterado_ms"] != c.alterado_ms or not antigo["visivel"]:
                alterados += 1

        visiveis = {c.id for c in listados}
        for chamado_id, antigo in existentes.items():
            if chamado_id not in visiveis and antigo["visivel"]:
                conn.execute("UPDATE chamado SET visivel = 0, atualizado_em = ? WHERE id = ?", (momento, chamado_id))
                alterados += 1

        for chamado_id, anexos in detalhes.items():
            if not isinstance(anexos, list):
                continue
            atuais = {a.file_id for a in anexos}
            for anexo in anexos:
                conn.execute(
                    "INSERT INTO anexo (chamado_id, file_id, nome, enviado_em, criado_em, atualizado_em) "
                    "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (chamado_id, file_id) DO UPDATE SET "
                    "nome = excluded.nome, enviado_em = excluded.enviado_em, presente = 1, "
                    "atualizado_em = excluded.atualizado_em",
                    (chamado_id, anexo.file_id, anexo.nome, anexo.enviado_em, momento, momento))
            for (gravado_chamado, file_id), linha in anexos_gravados.items():
                if gravado_chamado == chamado_id and file_id not in atuais and linha["presente"]:
                    conn.execute("UPDATE anexo SET presente = 0, atualizado_em = ? WHERE chamado_id = ? AND file_id = ?",
                                 (momento, chamado_id, file_id))

        for (chamado_id, file_id), resultado in baixados.items():
            if isinstance(resultado, dict):
                conn.execute(
                    "UPDATE anexo SET caminho = ?, tamanho = ?, sha256 = ?, baixado = 1, baixado_em = ?, "
                    "tentativas = tentativas + 1, erro = NULL, atualizado_em = ? WHERE chamado_id = ? AND file_id = ?",
                    (resultado["caminho"], resultado["tamanho"], resultado["sha256"], momento, momento,
                     chamado_id, file_id))
            else:
                conn.execute(
                    "UPDATE anexo SET tentativas = tentativas + 1, erro = ?, atualizado_em = ? "
                    "WHERE chamado_id = ? AND file_id = ?", (resultado, momento, chamado_id, file_id))
        return novos, alterados

    def ceder_categorias(self, fonte_nome: str, categorias: list[str]) -> None:
        """Os chamados destas categorias contam no card de outra fonte (MQD, FVP), e não no do Service Desk.

        O coletor continua baixando os chamados e os anexos de todas as categorias, porque é deles que a
        outra fonte lê os logs. Só a completude, as contagens e o incidente a triar deixam de ser dele.
        """
        self._cedidas.append((fonte_nome, [normalizar_categoria(c) for c in categorias]))

    def dono(self, chamado: Chamado | sqlite3.Row) -> str | None:
        """O nome da fonte em cujo card o chamado conta; None se é do próprio Service Desk."""
        return next((nome for nome, prefixos in self._cedidas if na_categoria(chamado, prefixos)), None)

    def _deteccao(self, chamado: Chamado) -> Deteccao:
        return deteccao_chamado(self.fonte_id, chamado)

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        momento = para_iso(agora)
        visiveis = conn.execute(
            "SELECT c.id, c.status, c.prazo_em, c.encerrado_em, c.anexos_lidos, c.categoria, c.subcategoria, "
            "c.terceiro_nivel, "
            "EXISTS (SELECT 1 FROM anexo a WHERE a.chamado_id = c.id AND a.presente = 1 AND a.baixado = 0) "
            "AS pendente FROM chamado c WHERE c.visivel = 1").fetchall()
        cedidos: Counter[str] = Counter()
        chamados = []
        for chamado in visiveis:
            if (dono := self.dono(chamado)) is None:
                chamados.append(chamado)
            else:
                cedidos[dono] += 1
        proprios = {c["id"] for c in chamados}
        anexos = [a for a in conn.execute(
            "SELECT a.chamado_id, a.baixado, a.tentativas, a.tamanho FROM anexo a JOIN chamado c "
            "ON c.id = a.chamado_id WHERE c.visivel = 1 AND a.presente = 1") if a["chamado_id"] in proprios]
        aguardando = sum(1 for a in anexos if not a["baixado"] and a["tentativas"] < TENTATIVAS_MAXIMAS)
        completos = sum(1 for c in chamados if c["anexos_lidos"] and not c["pendente"])
        detalhes = {
            "chamados": len(chamados),
            "completos": completos,
            "abertos": sum(1 for c in chamados if chamado_aberto(c["encerrado_em"], c["status"])),
            "fora_do_prazo": sum(1 for c in chamados if fora_do_prazo(c, momento)),
            "anexos": len(anexos),
            "anexos_baixados": sum(1 for a in anexos if a["baixado"]),
            "anexos_com_erro": sum(1 for a in anexos if not a["baixado"] and a["tentativas"] >= TENTATIVAS_MAXIMAS),
            "bytes_anexos": sum(a["tamanho"] or 0 for a in anexos),
            "cedidos": dict(cedidos),
            "lacunas": self._lacunas(conn, proprios, aguardando),
        }
        if cedidos:
            detalhes["observacoes"] = [f"{n} {'chamado fica' if n == 1 else 'chamados ficam'} no card do {nome}"
                                       for nome, n in sorted(cedidos.items())]
        return MetricasFonte.por_razao(completos, len(chamados), "contagem", detalhes=detalhes)

    def _lacunas(self, conn: sqlite3.Connection, proprios: set[int], aguardando: int) -> list[str]:
        """Por que a completude não chegou a 100%: chamados sem a lista de anexos e anexos com erro ou na fila."""
        lacunas = [
            f"Chamado #{linha['id']}: {linha['erro']}"
            for linha in conn.execute(
                "SELECT id, erro FROM chamado WHERE visivel = 1 AND anexos_lidos = 0 AND erro IS NOT NULL "
                "ORDER BY alterado_ms DESC")
            if linha["id"] in proprios
        ][:LACUNAS_LISTADAS]
        lacunas += [
            f"Chamado #{linha['chamado_id']}, {linha['nome']}: {linha['erro']}"
            for linha in conn.execute(
                "SELECT a.chamado_id, a.nome, a.erro FROM anexo a JOIN chamado c ON c.id = a.chamado_id "
                "WHERE c.visivel = 1 AND a.presente = 1 AND a.baixado = 0 AND a.erro IS NOT NULL "
                "ORDER BY a.tentativas DESC, a.enviado_em DESC")
            if linha["chamado_id"] in proprios
        ][:LACUNAS_LISTADAS]
        lacunas = lacunas[:LACUNAS_LISTADAS]
        if aguardando > 0:
            lacunas.append(f"{aguardando} {'anexo aguardando' if aguardando == 1 else 'anexos aguardando'} "
                           f"download (até {self.parametros.max_anexos} por sincronização)")
        return lacunas

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """Os chamados visíveis, um a um, com o título, a leitura dos anexos e o card em que cada um conta."""
        momento = para_iso(agora)
        anexos: dict[int, list[sqlite3.Row]] = {}
        for anexo in conn.execute(
                "SELECT a.chamado_id, a.baixado, a.tentativas, a.erro FROM anexo a "
                "JOIN chamado c ON c.id = a.chamado_id WHERE c.visivel = 1 AND a.presente = 1 "
                "ORDER BY a.enviado_em DESC, a.id DESC"):
            anexos.setdefault(anexo["chamado_id"], []).append(anexo)
        linha_fonte = conn.execute("SELECT nome FROM fonte WHERE id = ?", (self.fonte_id,)).fetchone()
        proprio = linha_fonte["nome"] if linha_fonte else self.fonte_id
        itens = []
        for chamado in conn.execute(
                "SELECT id, titulo, status, categoria, subcategoria, terceiro_nivel, aberto_em, prazo_em, encerrado_em, "
                "anexos_lidos, erro FROM chamado WHERE visivel = 1 ORDER BY aberto_em DESC, id DESC"):
            lista = anexos.get(chamado["id"], [])
            pendentes = [a for a in lista if not a["baixado"]]
            desistiu = any(a["tentativas"] >= TENTATIVAS_MAXIMAS for a in pendentes)
            erro = (chamado["erro"] if not chamado["anexos_lidos"] else None) or next(
                (a["erro"] for a in pendentes if a["erro"]), None)
            if (not chamado["anexos_lidos"] and chamado["erro"]) or desistiu:
                situacao = "erro"
            elif not chamado["anexos_lidos"] or pendentes:
                situacao = "aguardando"
            else:
                situacao = "lido"
            itens.append({
                "id": str(chamado["id"]), "nome": f"Chamado #{chamado['id']}", "situacao": situacao, "erro": erro,
                "titulo": chamado["titulo"],
                "categoria": rota_da_categoria(chamado), "status": chamado["status"],
                "aberto_em": chamado["aberto_em"], "prazo_em": chamado["prazo_em"],
                "fora_do_prazo": "Sim" if fora_do_prazo(chamado, momento) else None,
                "encerrado_em": chamado["encerrado_em"],
                "aberto": chamado_aberto(chamado["encerrado_em"], chamado["status"]),
                "anexos": (f"{len(lista) - len(pendentes)} de {len(lista)}" if chamado["anexos_lidos"]
                           else "lista não lida"),
                "card": self.dono(chamado) or proprio,
            })
        cedidos = sum(1 for item in itens if item["card"] != proprio)
        fora = sum(1 for item in itens if item["fora_do_prazo"])
        com_erro = secoes.contar(itens, "erro")
        return secoes.visao(
            rotulo_item="Chamado", situacoes=SITUACOES_CHAMADO, colunas=COLUNAS_CHAMADO, itens=itens, detalhe=True,
            indicadores=[
                secoes.indicador("Chamados visíveis", len(itens), secoes.plural(
                    cedidos, "conta no card de outra fonte", "contam no card de outra fonte") if cedidos else None),
                secoes.indicador("Lidos", secoes.contar(itens, "lido"), "a lista e todos os anexos"),
                secoes.indicador("Aguardando", secoes.contar(itens, "aguardando"),
                                 f"até {self.parametros.max_anexos} anexos por sincronização"),
                secoes.indicador("Com erro", com_erro, None, com_erro > 0),
                secoes.indicador("Abertos", sum(1 for item in itens if item["aberto"])),
                secoes.indicador("Fora do prazo", fora, None, fora > 0),
            ])

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        """Um chamado com os anexos; None se ele não está visível."""
        detalhe = secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)
        if detalhe is None:
            return None
        chamado_id = int(detalhe["item"]["id"])
        tipo = conn.execute("SELECT tipo FROM chamado WHERE id = ?", (chamado_id,)).fetchone()["tipo"]
        detalhe["ficha"] = [secoes.campo_ficha("Tipo", tipo)]

        def situacao(anexo: sqlite3.Row) -> str:
            if anexo["baixado"]:
                return "lido"
            return "erro" if anexo["tentativas"] >= TENTATIVAS_MAXIMAS else "aguardando"

        linhas = [
            {"arquivo": a["nome"], "enviado_em": a["enviado_em"], "tamanho": a["tamanho"],
             "situacao": situacao(a), "tentativas": a["tentativas"], "erro": None if a["baixado"] else a["erro"]}
            for a in conn.execute(
                "SELECT nome, enviado_em, tamanho, baixado, tentativas, erro FROM anexo WHERE chamado_id = ? "
                "AND presente = 1 ORDER BY enviado_em DESC, id DESC", (chamado_id,))
        ]
        detalhe["tabelas"] = [secoes.tabela("Anexos", COLUNAS_ANEXO, linhas, vazio="O chamado não tem anexos.",
                                            situacoes=SITUACOES_ANEXO)]
        return detalhe
