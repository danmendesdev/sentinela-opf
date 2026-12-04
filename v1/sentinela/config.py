"""Configuração das fontes (`config/fontes.yaml`) e caminhos locais.

O arquivo só aceita nomes, URLs e o nome da chave no cofre. Campos fora do schema
são rejeitados, para que nenhum segredo entre na configuração por engano.

No Git, a instituição monitorada é o Dream Bank. Os valores reais que a identificam
(o conglomerado como cada painel o escreve, as raízes de CNPJ do grupo) ficam na
config local, `data/config.local.yaml`, fora do Git: ela sobrescreve os `parametros`
das fontes (#41).
"""

from __future__ import annotations

import os
import re
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator, model_validator

CAMINHO_CONFIG_PADRAO = Path("config/fontes.yaml")
CAMINHO_DOMINIOS_PADRAO = Path("config/dominios.yaml")
SEM_DOMINIO = "sem_dominio"
ACESSO_PUBLICO, ACESSO_CLIENTE = "publica", "cliente"
RE_ID_AGRUPAMENTO = re.compile(r"^[a-z0-9_]+$")
DIRETORIO_DADOS_PADRAO = Path("data")
NOME_CONFIG_LOCAL = "config.local.yaml"
PALAVRAS_DE_SEGREDO = ("senha", "password", "token", "secret", "segredo", "apikey", "api_key")


class ErroConfig(RuntimeError):
    pass


class FonteConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nome: str
    descricao: str = ""
    tipo: Literal["publica", "interna"] = "publica"
    ordem: int = 0
    origem_conhecida: bool = True
    ativa: bool = True
    chave_credencial: str | None = None
    # #52: as fontes de que esta depende, na ordem: a primeira é o grupo dela na visão operacional.
    depende_de: list[str] = Field(default_factory=list)
    urls: dict[str, str] = Field(default_factory=dict)
    parametros: dict[str, Any] = Field(default_factory=dict)

    @field_validator("parametros")
    @classmethod
    def _validar_parametros(cls, parametros: dict[str, Any]) -> dict[str, Any]:
        for nome in parametros:
            if any(proibido in nome.lower() for proibido in PALAVRAS_DE_SEGREDO):
                raise ValueError(f"o parâmetro '{nome}' parece um segredo; use o cofre (chave_credencial)")
        return parametros

    @field_validator("urls")
    @classmethod
    def _validar_urls(cls, urls: dict[str, str]) -> dict[str, str]:
        for nome, url in urls.items():
            if url and not url.startswith("https://"):
                raise ValueError(f"a URL '{nome}' precisa começar com https:// ou ficar vazia")
            if "@" in url.split("//", 1)[-1].split("/", 1)[0]:
                raise ValueError(f"a URL '{nome}' não pode conter usuário ou senha")
        return urls


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fontes: dict[str, FonteConfig]

    @field_validator("fontes")
    @classmethod
    def _validar_ids(cls, fontes: dict[str, FonteConfig]) -> dict[str, FonteConfig]:
        for fonte_id in fontes:
            if not fonte_id.replace("_", "").isalnum() or not fonte_id.islower():
                raise ValueError(f"id de fonte inválido: '{fonte_id}' (use minúsculas e _)")
        # #52: a dependência é de um nível só, para a tela agrupar cada fonte sob a de origem dela.
        for fonte_id, fonte in fontes.items():
            for origem in fonte.depende_de:
                if origem == fonte_id or origem not in fontes:
                    raise ValueError(f"a fonte '{fonte_id}' depende de '{origem}', que não é outra fonte da config")
                if fontes[origem].depende_de:
                    raise ValueError(f"a fonte '{fonte_id}' depende de '{origem}', que também depende de outra; "
                                     "a dependência é de um nível só")
            if len(set(fonte.depende_de)) != len(fonte.depende_de):
                raise ValueError(f"a fonte '{fonte_id}' repete uma dependência")
        return fontes


class FonteLocal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parametros: dict[str, Any] = Field(default_factory=dict)


class ConfigLocal(BaseModel):
    """#41: `data/config.local.yaml`. `nomes_reais` são os nomes que identificam a instituição e não podem
    aparecer em nenhum arquivo versionado (um teste confere quando a config local existe)."""
    model_config = ConfigDict(extra="forbid")

    nomes_reais: list[str] = Field(default_factory=list)
    fontes: dict[str, FonteLocal] = Field(default_factory=dict)


def caminho_config() -> Path:
    return Path(os.environ.get("SENTINELA_CONFIG", CAMINHO_CONFIG_PADRAO))


def diretorio_dados() -> Path:
    return Path(os.environ.get("SENTINELA_DATA", DIRETORIO_DADOS_PADRAO))


def caminho_config_local() -> Path:
    return Path(os.environ.get("SENTINELA_CONFIG_LOCAL", diretorio_dados() / NOME_CONFIG_LOCAL))


def carregar_config_local(caminho: Path | str | None = None) -> ConfigLocal:
    """A config local, ou uma vazia quando o arquivo não existe."""
    caminho = Path(caminho) if caminho else caminho_config_local()
    if not caminho.is_file():
        return ConfigLocal()
    try:
        return ConfigLocal.model_validate(yaml.safe_load(caminho.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValidationError) as erro:
        raise ErroConfig(f"Configuração local inválida em {caminho}: {erro}") from erro


def carregar_config(caminho: Path | str | None = None, caminho_local: Path | str | None = None) -> Config:
    """`config/fontes.yaml` com os `parametros` da config local por cima, parâmetro a parâmetro. A fonte da config
    local precisa existir na config, e a validação (incluindo a recusa de nomes de segredo) vale para o resultado."""
    caminho = Path(caminho) if caminho else caminho_config()
    if not caminho.exists():
        raise ErroConfig(f"Arquivo de configuração não encontrado: {caminho}")
    local = carregar_config_local(caminho_local)
    try:
        bruto = yaml.safe_load(caminho.read_text(encoding="utf-8")) or {}
        fontes = bruto.get("fontes") if isinstance(bruto, dict) else None
        for fonte_id, fonte_local in local.fontes.items():
            if not isinstance(fontes, dict) or not isinstance(fontes.get(fonte_id), dict):
                raise ErroConfig(f"A config local cita a fonte '{fonte_id}', que não existe em {caminho}")
            parametros = fontes[fonte_id].get("parametros") or {}
            fontes[fonte_id]["parametros"] = {**parametros, **fonte_local.parametros}
        return Config.model_validate(bruto)
    except (yaml.YAMLError, ValidationError) as erro:
        raise ErroConfig(f"Configuração inválida em {caminho}: {erro}") from erro


# --- domínios e macrogrupos (#55) -----------------------------------------------------------------------------------

class Agrupamento(BaseModel):
    """Um domínio de produto ou um macrogrupo regulatório: as famílias de API do diretório, por padrão fnmatch. O
    domínio pode ter produtos (subitens no padrão do Open Finance, como os produtos de investimento); as famílias
    dele são as próprias, que casam sem produto ("Outros"), mais as dos produtos."""
    model_config = ConfigDict(extra="forbid")

    id: str
    nome: str = Field(min_length=1)
    familias: list[str] = Field(default_factory=list)
    produtos: list[Agrupamento] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validar_familias(self) -> Agrupamento:
        if not self.familias and not self.produtos:
            raise ValueError(f"'{self.id}' não tem famílias nem produtos")
        if any(p.produtos for p in self.produtos):
            raise ValueError(f"os produtos de '{self.id}' não podem ter produtos")
        return self

    def padroes(self) -> list[str]:
        return [*self.familias, *(p for produto in self.produtos for p in produto.familias)]

    @field_validator("id")
    @classmethod
    def _validar_id(cls, valor: str) -> str:
        if not RE_ID_AGRUPAMENTO.match(valor) or valor == SEM_DOMINIO:
            raise ValueError(f"id inválido: '{valor}' (use minúsculas, dígitos e _; '{SEM_DOMINIO}' é reservado)")
        return valor

    def casa(self, familia: str) -> bool:
        return any(fnmatchcase(familia.lower(), padrao.lower()) for padrao in self.padroes())

    def produto_da_familia(self, familia: str | None) -> str | None:
        """O id do produto com o padrão mais longo (o mais específico) que casa com a família, e no empate o primeiro;
        None sem produto que case."""
        melhor: tuple[int, str] | None = None
        for produto in self.produtos if familia else ():
            casados = [len(p) for p in produto.familias if fnmatchcase(familia.lower(), p.lower())]
            if casados and (melhor is None or max(casados) > melhor[0]):
                melhor = (max(casados), produto.id)
        return melhor[1] if melhor else None


def _primeiro(agrupamentos: list[Agrupamento], familia: str | None) -> str:
    if familia:
        for agrupamento in agrupamentos:
            if agrupamento.casa(familia):
                return agrupamento.id
    return SEM_DOMINIO


class ConfigDominios(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dominios: list[Agrupamento] = Field(min_length=1)
    macrogrupos: list[Agrupamento] = Field(default_factory=list)
    acesso_publico: list[str] = Field(default_factory=list)   # padrões das famílias sem consentimento do cliente

    @field_validator("dominios", "macrogrupos")
    @classmethod
    def _validar_lista(cls, agrupamentos: list[Agrupamento], info: ValidationInfo) -> list[Agrupamento]:
        ids: set[str] = {SEM_DOMINIO}
        donos: dict[str, str] = {}
        for agrupamento in agrupamentos:
            if info.field_name == "macrogrupos" and agrupamento.produtos:
                raise ValueError(f"o macrogrupo '{agrupamento.id}' não tem produtos")
            for item in (agrupamento, *agrupamento.produtos):
                if item.id in ids:
                    raise ValueError(f"o id '{item.id}' aparece duas vezes")
                ids.add(item.id)
                for padrao in item.familias:
                    chave = padrao.lower()
                    if chave in donos and donos[chave] != item.id:
                        raise ValueError(f"o padrão '{padrao}' aparece em '{donos[chave]}' e '{item.id}'")
                    donos[chave] = item.id
        return agrupamentos

    def dominio_da_familia(self, familia: str | None) -> str:
        """O id do primeiro domínio cujo padrão casa com a família, ou `sem_dominio`."""
        return _primeiro(self.dominios, familia)

    def macrogrupo_da_familia(self, familia: str | None) -> str:
        return _primeiro(self.macrogrupos, familia)

    def produto_da_familia(self, familia: str | None) -> str | None:
        """O produto da família dentro do domínio dela; None quando o domínio não tem produto que case."""
        dominio = next((d for d in self.dominios if familia and d.casa(familia)), None)
        return dominio.produto_da_familia(familia) if dominio else None

    @model_validator(mode="after")
    def _validar_ids_unicos(self) -> ConfigDominios:
        """Domínios e produtos dividem o endereço da tela (#/dominios/<id>): o id de um produto não pode ser o de um
        domínio."""
        dominios = {d.id for d in self.dominios}
        if repetidos := sorted(dominios & {p.id for d in self.dominios for p in d.produtos}):
            raise ValueError(f"o id '{repetidos[0]}' é de um domínio e de um produto")
        return self

    def localizar(self, agrupamento_id: str) -> tuple[Agrupamento, Agrupamento | None] | None:
        """(domínio, produto) do id de um domínio ou de um produto; None para id inexistente."""
        for dominio in self.dominios:
            if dominio.id == agrupamento_id:
                return dominio, None
            for produto in dominio.produtos:
                if produto.id == agrupamento_id:
                    return dominio, produto
        return None

    def acesso_da_familia(self, familia: str | None) -> str:
        """`publica` quando a família casa com um padrão de `acesso_publico`; senão `cliente`."""
        if familia and any(fnmatchcase(familia.lower(), p.lower()) for p in self.acesso_publico):
            return ACESSO_PUBLICO
        return ACESSO_CLIENTE

    def nomes(self) -> dict[str, str]:
        return {d.id: d.nome for d in self.dominios} | {SEM_DOMINIO: "Sem domínio"}


def caminho_dominios() -> Path:
    return Path(os.environ.get("SENTINELA_DOMINIOS", CAMINHO_DOMINIOS_PADRAO))


def carregar_dominios(caminho: Path | str | None = None) -> ConfigDominios:
    """`config/dominios.yaml` (#55), versionado: só nomes públicos de família."""
    caminho = Path(caminho) if caminho else caminho_dominios()
    if not caminho.is_file():
        raise ErroConfig(f"Arquivo de domínios não encontrado: {caminho}")
    try:
        return ConfigDominios.model_validate(yaml.safe_load(caminho.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValidationError) as erro:
        raise ErroConfig(f"dominios.yaml inválido em {caminho}: {erro}") from erro
