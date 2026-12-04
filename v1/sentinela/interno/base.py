"""A leitura comum das fontes internas (#20): os exports em CSV em `data/interno/<fonte>/`.

Cada fonte declara os arquivos que lê (o prefixo do nome e o contrato, um modelo pydantic com os campos canônicos).
Vale o arquivo mais recente pelo nome (`componentes_2026-11-23.csv` depois de `componentes_2026-11-22.csv`). O CSV
vem em UTF-8, com ou sem BOM, separado por vírgula ou ponto e vírgula. `parametros.colunas` mapeia o campo canônico
para o nome da coluna no export real, sem diferença de caixa (sem a coluna mapeada no arquivo, vale o nome
canônico: o mapa é da fonte, e cada arquivo dela pode vir de um jeito): o export do Dream Bank entra sem mudar o código.

A pasta com o arquivo `_exemplo` é massa fictícia (`sentinela interno gerar`): a fonte grava com `exemplo = 1`.
Dentro do Dream Bank, o banco é reconstruído com os exports reais; o banco daqui nunca vai para lá.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.nucleo import Deteccao

GRUPO = "interno"
PASTA_INTERNO = Path("interno")
# #55: o backoffice do Dream Bank é unificado; o componente sem marca atende todas elas
TODAS_AS_MARCAS = "Todas as marcas"
MARCADOR_EXEMPLO = "_exemplo"
ERROS_LISTADOS = 5
# #55: a marca pode publicar a rota com um prefixo antes de /open-banking (ex.: /<marca>/open-banking/...)
RE_API = re.compile(r"(/open-banking/[^/]+/v\d+)(?:/|$)")
RE_VERSAO = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?")
RE_DIA_BR = re.compile(r"^(\d{2})/(\d{2})/(\d{4})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?$")
RE_DIA_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?)?$")


class ErroArquivo(ValueError):
    """O arquivo não pôde ser lido como o contrato pede."""


# --- tipos dos contratos -------------------------------------------------------------------------------------------

def _vazio(valor: Any) -> Any:
    if isinstance(valor, str):
        valor = valor.strip()
        return valor or None
    return valor


def _dia(valor: Any) -> str | None:
    """aaaa-mm-dd, de aaaa-mm-dd[ hh:mm[:ss]] ou dd/mm/aaaa[ hh:mm[:ss]]."""
    valor = _vazio(valor)
    if valor is None:
        return None
    instante = _instante(valor)
    return instante[:10]


def _instante(valor: Any) -> str | None:
    """aaaa-mm-dd ou aaaa-mm-ddThh:mm:ss (com o fuso, se o export trouxer). Recusa o que não é data."""
    valor = _vazio(valor)
    if valor is None:
        return None
    texto = str(valor)
    if m := RE_DIA_BR.match(texto):
        dia, mes, ano, hora, minuto, segundo = m.groups()
        base = f"{ano}-{mes}-{dia}"
        texto = base if hora is None else f"{base}T{hora}:{minuto}:{segundo or '00'}"
    elif m := RE_DIA_ISO.match(texto):
        ano, mes, dia, hora, minuto, segundo, fuso = m.groups()
        base = f"{ano}-{mes}-{dia}"
        texto = base if hora is None else f"{base}T{hora}:{minuto}:{segundo or '00'}{fuso or ''}"
    else:
        raise ValueError("data inválida")
    try:
        datetime.fromisoformat(texto[:10])
    except ValueError as erro:
        raise ValueError("data inválida") from erro
    return texto


def _numero(valor: Any) -> float | None:
    """Aceita 99.5, 99,5 e 1.234,5."""
    valor = _vazio(valor)
    if valor is None or isinstance(valor, int | float):
        return valor
    texto = str(valor).replace("%", "").strip()
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    try:
        return float(texto)
    except ValueError as erro:
        raise ValueError("número inválido") from erro


def _inteiro(valor: Any) -> int | None:
    numero = _numero(str(valor).replace(".", "") if isinstance(valor, str) and "," not in valor else valor)
    if numero is None:
        return None
    if numero != int(numero):
        raise ValueError("número inteiro inválido")
    return int(numero)


Texto = Annotated[str, BeforeValidator(_vazio)]
Dia = Annotated[str, BeforeValidator(_dia)]
Instante = Annotated[str, BeforeValidator(_instante)]
Numero = Annotated[float, BeforeValidator(_numero)]
Inteiro = Annotated[int, BeforeValidator(_inteiro)]
TextoOpcional = Annotated[str | None, BeforeValidator(_vazio)]
DiaOpcional = Annotated[str | None, BeforeValidator(_dia)]
InstanteOpcional = Annotated[str | None, BeforeValidator(_instante)]
NumeroOpcional = Annotated[float | None, BeforeValidator(_numero)]
InteiroOpcional = Annotated[int | None, BeforeValidator(_inteiro)]


class Contrato(BaseModel):
    """Um registro do export, com os campos canônicos. Campo sem valor padrão é obrigatório no arquivo."""

    model_config = ConfigDict(extra="forbid")


# --- rotas, APIs e versões -----------------------------------------------------------------------------------------

def rota_de(valor: str) -> str:
    """O caminho sem host, sem a barra do fim: aceita a URL inteira."""
    texto = valor.strip()
    if "://" in texto:
        texto = urlparse(texto).path
    texto = "/" + texto.lstrip("/")
    return texto.rstrip("/") or "/"


def api_da_rota(rota: str | None) -> str | None:
    """/open-banking/<api>/v<n>, ou None se a rota não segue o padrão do Open Finance. O prefixo antes de
    /open-banking, que algumas marcas usam, fica de fora."""
    m = RE_API.search(rota or "")
    return m.group(1) if m else None


def rota_canonica(rota: str) -> str:
    """A rota a partir de /open-banking, sem o prefixo da marca; a que não segue o padrão fica como está."""
    m = RE_API.search(rota)
    return rota[m.start():] if m else rota


def versao_tupla(versao: str | None) -> tuple[int, int, int] | None:
    m = RE_VERSAO.match((versao or "").strip())
    if not m:
        return None
    return tuple(int(parte or 0) for parte in m.groups())  # type: ignore[return-value]


def normalizar(texto: str | None) -> str:
    return " ".join((texto or "").split()).casefold()


# --- leitura do CSV ------------------------------------------------------------------------------------------------

@dataclass
class LeituraCsv:
    caminho: Path
    registros: list[Contrato] = field(default_factory=list)
    nao_entendidas: int = 0
    erros: list[str] = field(default_factory=list)


def arquivo_mais_recente(pasta: Path, prefixo: str) -> Path | None:
    arquivos = sorted(p for p in pasta.glob(f"{prefixo}*.csv") if p.is_file())
    return arquivos[-1] if arquivos else None


def _separador(primeira_linha: str) -> str:
    return ";" if primeira_linha.count(";") > primeira_linha.count(",") else ","


def ler_csv(caminho: Path, modelo: type[Contrato], colunas: dict[str, str] | None = None) -> LeituraCsv:
    """Lê o CSV pelo contrato. A coluna obrigatória ausente levanta ErroArquivo; a linha inválida é contada."""
    texto = caminho.read_text(encoding="utf-8-sig")
    primeira = texto.split("\n", 1)[0]
    leitor = csv.DictReader(io.StringIO(texto), delimiter=_separador(primeira))
    cabecalho = {normalizar(nome): nome for nome in (leitor.fieldnames or []) if nome}
    mapa = {k.casefold(): v for k, v in (colunas or {}).items()}
    origem: dict[str, str] = {}
    faltando = []
    for campo, info in modelo.model_fields.items():
        nome = next((n for n in (normalizar(mapa.get(campo, campo)), normalizar(campo)) if n in cabecalho), None)
        if nome is not None:
            origem[campo] = cabecalho[nome]
        elif info.is_required():
            faltando.append(mapa.get(campo, campo))
    if faltando:
        raise ErroArquivo(f"{caminho.name}: sem a coluna {', '.join(faltando)}")
    leitura = LeituraCsv(caminho)
    for numero, linha in enumerate(leitor, start=2):
        if not any((v or "").strip() for v in linha.values() if isinstance(v, str)):
            continue
        dados = {campo: linha.get(coluna) for campo, coluna in origem.items()}
        try:
            leitura.registros.append(modelo.model_validate(dados))
        except ValidationError as erro:
            leitura.nao_entendidas += 1
            if len(leitura.erros) < ERROS_LISTADOS:
                primeiro = erro.errors()[0]
                campo = ".".join(str(p) for p in primeiro["loc"]) or "linha"
                motivo = "vazio" if primeiro["type"] == "missing" or dados.get(campo) in (None, "") else (
                    primeiro["msg"].removeprefix("Value error, "))
                leitura.erros.append(f"linha {numero}, {campo}: {motivo}")
    return leitura


# --- o coletor de arquivos -----------------------------------------------------------------------------------------

class ParametrosArquivos(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pasta: str | None = None                                # relativa a data/; o padrão é interno/<fonte>
    colunas: dict[str, str] = Field(default_factory=dict)   # campo canônico -> nome da coluna no export


@dataclass(frozen=True)
class Arquivo:
    nome: str                     # o tipo de arquivo, que é também o prefixo do nome: componentes, metricas...
    rotulo: str
    modelo: type[Contrato]
    obrigatorio: bool = True      # sem ele a fonte não está completa


SITUACOES_LEITURA = {
    "erro": {"texto": "Com erro", "classe": "erro", "dica": "O arquivo não pôde ser lido"},
    "ausente": {"texto": "Sem arquivo", "classe": "atencao", "dica": "Nenhum arquivo com este nome na pasta"},
    "ressalva": {"texto": "Lido com ressalva", "classe": "atencao", "dica": "Linhas que o leitor não entendeu"},
    "lido": {"texto": "Lido", "classe": "ok"},
}
COLUNAS_LEITURA = [
    secoes.coluna("situacao", "Situação", "situacao"),
    secoes.coluna("caminho", "Arquivo", "codigo"),
    secoes.coluna("linhas", "Linhas", "numero"),
    secoes.coluna("nao_entendidas", "Não entendidas", "numero"),
    secoes.coluna("lido_em", "Lido em", "data_hora"),
    secoes.coluna("erro", "Erro"),
]


class ColetorArquivos:
    """Base das fontes internas: lê os arquivos, grava o retrato de cada um e mostra a leitura na tela Coletas."""

    grupo = GRUPO
    arquivos: tuple[Arquivo, ...] = ()
    modelo_parametros: type[ParametrosArquivos] = ParametrosArquivos

    def __init__(self, fonte_id: str, fonte: FonteConfig, *, diretorio: Path | None = None) -> None:
        self.fonte_id = fonte_id
        self.parametros = self.modelo_parametros.model_validate(dict(fonte.parametros))
        self.diretorio = diretorio

    # --- pastas

    def _dados(self) -> Path:
        return self.diretorio or diretorio_dados()

    def pasta(self) -> Path:
        return self._dados() / (self.parametros.pasta or PASTA_INTERNO / self.fonte_id)

    @property
    def exemplo(self) -> bool:
        return (self.pasta() / MARCADOR_EXEMPLO).exists()

    # --- coleta

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        """Lê todos os arquivos antes de gravar. O arquivo que falha guarda o erro e mantém o retrato anterior."""
        momento = para_iso(agora)
        exemplo = self.exemplo
        lidos: dict[str, LeituraCsv] = {}
        falhas: dict[str, tuple[str | None, str]] = {}
        for indice, arquivo in enumerate(self.arquivos):
            informar_progresso(f"Lendo {arquivo.rotulo.lower()}", indice, len(self.arquivos))
            caminho = arquivo_mais_recente(self.pasta(), arquivo.nome)
            if caminho is None:
                falhas[arquivo.nome] = (None, f"nenhum arquivo {arquivo.nome}*.csv em {self._relativo(self.pasta())}")
                continue
            try:
                lidos[arquivo.nome] = ler_csv(caminho, arquivo.modelo, self.parametros.colunas)
            except (ErroArquivo, OSError, UnicodeDecodeError, csv.Error) as erro:
                falhas[arquivo.nome] = (self._relativo(caminho), str(erro) or type(erro).__name__)
        novos = alterados = 0
        for arquivo in self.arquivos:
            if arquivo.nome in lidos:
                leitura = lidos[arquivo.nome]
                n, a = self.gravar(conn, arquivo.nome, leitura.registros, agora)
                novos, alterados = novos + n, alterados + a
                self._gravar_leitura(conn, arquivo.nome, self._relativo(leitura.caminho), len(leitura.registros),
                                     leitura.nao_entendidas, leitura.erros, exemplo, None, momento)
            else:
                caminho, erro = falhas[arquivo.nome]
                self._gravar_leitura(conn, arquivo.nome, caminho, 0, 0, [], exemplo, erro, momento)
        self.depois_de_gravar(conn, agora)
        return ResultadoColeta(itens_novos=novos, itens_alterados=alterados, retratos=self.retratos(conn, agora))

    def _relativo(self, caminho: Path) -> str:
        try:
            return str(caminho.relative_to(self._dados()))
        except ValueError:
            return str(caminho)

    def _gravar_leitura(self, conn: sqlite3.Connection, arquivo: str, caminho: str | None, linhas: int,
                        nao_entendidas: int, erros: list[str], exemplo: bool, erro: str | None, momento: str) -> None:
        if erro is not None:
            conn.execute(
                "INSERT INTO interno_leitura (fonte_id, arquivo, caminho, exemplo, erro, lido_em) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (fonte_id, arquivo) DO UPDATE SET "
                "caminho = coalesce(excluded.caminho, interno_leitura.caminho), exemplo = excluded.exemplo, "
                "erro = excluded.erro, lido_em = excluded.lido_em",
                (self.fonte_id, arquivo, caminho, int(exemplo), erro, momento))
            return
        conn.execute(
            "INSERT INTO interno_leitura (fonte_id, arquivo, caminho, linhas, nao_entendidas, erros, exemplo, erro, "
            "lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?) ON CONFLICT (fonte_id, arquivo) DO UPDATE SET "
            "caminho = excluded.caminho, linhas = excluded.linhas, nao_entendidas = excluded.nao_entendidas, "
            "erros = excluded.erros, exemplo = excluded.exemplo, erro = NULL, lido_em = excluded.lido_em",
            (self.fonte_id, arquivo, caminho, linhas, nao_entendidas, json.dumps(erros, ensure_ascii=False),
             int(exemplo), momento))

    def gravar(self, conn: sqlite3.Connection, arquivo: str, registros: list, agora: datetime) -> tuple[int, int]:
        """Substitui o retrato do arquivo. Devolve (novos, alterados)."""
        raise NotImplementedError

    def depois_de_gravar(self, conn: sqlite3.Connection, agora: datetime) -> None:
        """Para a fonte completar o que depende de mais de um arquivo."""

    def retratos(self, conn: sqlite3.Connection, agora: datetime) -> list[tuple[str, list[Deteccao]]]:
        return []

    # --- métricas

    def leituras(self, conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
        return {linha["arquivo"]: linha for linha in conn.execute(
            "SELECT * FROM interno_leitura WHERE fonte_id = ?", (self.fonte_id,))}

    def completude(self, conn: sqlite3.Connection) -> tuple[int, int, list[str]]:
        """(linhas gravadas, linhas lidas, lacunas): o arquivo obrigatório sem leitura conta como uma linha a mais."""
        leituras = self.leituras(conn)
        numerador = denominador = 0
        lacunas: list[str] = []
        for arquivo in self.arquivos:
            leitura = leituras.get(arquivo.nome)
            if leitura is None or (leitura["erro"] and not leitura["linhas"]):
                if arquivo.obrigatorio:
                    denominador += 1
                lacunas.append(f"{arquivo.rotulo}: " + (leitura["erro"] if leitura is not None else "ainda não lido"))
                continue
            if leitura["erro"]:
                lacunas.append(f"{arquivo.rotulo}: {leitura['erro']} (fica o retrato anterior)")
            numerador += leitura["linhas"]
            denominador += leitura["linhas"] + leitura["nao_entendidas"]
            if leitura["nao_entendidas"]:
                erros = json.loads(leitura["erros"] or "[]")
                lacunas.append(f"{arquivo.rotulo}: " + secoes.plural(leitura["nao_entendidas"], "linha não entendida",
                                                                     "linhas não entendidas")
                               + (f" ({'; '.join(erros[:2])})" if erros else ""))
        return numerador, denominador, lacunas

    def metricas_base(self, conn: sqlite3.Connection, aderencia_tipo: str = "fixa", aderencia: float | None = 1.0,
                      cobertura: tuple[int, int] | None = None, **detalhes) -> MetricasFonte:
        """`cobertura` (atendidos, total) multiplica a completude das leituras, mantendo o denominador em linhas: no
        catálogo interno, as rotas do diretório com responsável (#55)."""
        numerador, denominador, lacunas = self.completude(conn)
        if cobertura and cobertura[1]:
            numerador = round(numerador * cobertura[0] / cobertura[1])
        detalhes.setdefault("avisos", [])
        detalhes.setdefault("observacoes", [])
        if self.exemplo:
            detalhes["observacoes"].append(f"Massa de exemplo em data/{self._relativo(self.pasta())}: os exports "
                                           "reais do Dream Bank substituem a massa")
        detalhes["lacunas"] = lacunas + detalhes.get("lacunas", [])
        return MetricasFonte.por_razao(numerador, max(denominador, 1), aderencia_tipo, aderencia=aderencia,
                                       detalhes=detalhes)

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        return self.metricas_base(conn)

    # --- tela Coletas

    def tabela_leituras(self, conn: sqlite3.Connection) -> dict:
        leituras = self.leituras(conn)
        linhas = []
        for arquivo in self.arquivos:
            leitura = leituras.get(arquivo.nome)
            if leitura is None:
                situacao = "ausente"
            elif leitura["erro"]:
                situacao = "erro" if leitura["caminho"] else "ausente"
            else:
                situacao = "ressalva" if leitura["nao_entendidas"] else "lido"
            linhas.append({
                "id": arquivo.nome, "nome": arquivo.rotulo, "situacao": situacao,
                "caminho": leitura["caminho"] if leitura is not None else f"{arquivo.nome}*.csv",
                "linhas": leitura["linhas"] if leitura is not None else None,
                "nao_entendidas": leitura["nao_entendidas"] if leitura is not None else None,
                "lido_em": leitura["lido_em"] if leitura is not None else None,
                "erro": leitura["erro"] if leitura is not None else None,
            })
        return secoes.tabela("Arquivos lidos", COLUNAS_LEITURA, linhas, situacoes=SITUACOES_LEITURA,
                             rotulo_item="Arquivo")

    def observacao_tela(self) -> str:
        texto = f"Lido de data/{self._relativo(self.pasta())}."
        if self.exemplo:
            texto += " Massa de exemplo (sentinela interno gerar): os exports reais do Dream Bank a substituem."
        return texto

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        return secoes.item_da_visao(self.visao_operacional(conn, agora), item_id)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        raise NotImplementedError


def substituir(conn: sqlite3.Connection, tabela: str, chave: str | tuple[str, ...], colunas: tuple[str, ...],
               linhas: list[tuple], comparar: Callable[[tuple], tuple] | None = None) -> tuple[int, int]:
    """Troca o conteúdo da tabela pelas linhas e conta (novos, alterados), pela chave."""
    chaves = (chave,) if isinstance(chave, str) else chave
    indices = [colunas.index(c) for c in chaves]
    antigos = {tuple(linha[c] for c in chaves): tuple(linha) for linha in conn.execute(
        f"SELECT {', '.join(colunas)} FROM {tabela}")}
    novos = alterados = 0
    for linha in linhas:
        antigo = antigos.get(tuple(linha[i] for i in indices))
        if antigo is None:
            novos += 1
        elif antigo != tuple(linha):
            alterados += 1
    conn.execute(f"DELETE FROM {tabela}")
    conn.executemany(f"INSERT OR REPLACE INTO {tabela} ({', '.join(colunas)}) VALUES "
                     f"({', '.join('?' * len(colunas))})", linhas)
    return novos, alterados
