"""Coletor base do QuickSight do Open Finance (#11): inventário dos dashboards e o CSV de cada visual.

Não há API para o usuário IAM: o `NavegadorQuickSight` (navegador.py) entra pela tela, com a
conta, o usuário e a senha do cofre (chaves `<chave>_conta`, `<chave>_usuario` e `<chave>`), uma
única tentativa por sincronização. O coletor:

1. lista todos os dashboards visíveis para o usuário (inventário, a cada sincronização que abre o
   navegador);
2. exporta, dentro do orçamento de tempo (`minutos_por_sync`), os dashboards com a ingestão ligada cuja última
   exportação passou de `dias_entre_exportacoes` (ou todos, com `forcar`): nunca exportados primeiro, depois os mais antigos
   e, por último, os que falharam na tentativa anterior;
3. em cada dashboard, percorre todas as abas e, bloco a bloco, todos os visuais com dados (o QuickSight só
   desenha o que está na tela: cada bloco vem para a tela, espera o desenho e é exportado ali) e grava o CSV em
   `data/quicksight/<dashboard>/<aba>/<visual>/<aaaa-mm-dd>.csv` (data de Brasília; a reexportação
   do mesmo dia substitui o arquivo), com um print de cada aba em `<dashboard>/<aba>/<aaaa-mm-dd>.png`.

Sem dado parcial por dashboard: cada um é exportado para `data/quicksight/.parcial/<dashboard>/` e, quando fica
pronto, vai para o lugar e é gravado e confirmado no banco (commit), para a tela ver o progresso. O dashboard que
falha em qualquer visual não entrega nenhum arquivo e fica com o erro (aba e visual) para a próxima tentativa; os
outros seguem. Falha no login, na abertura do navegador ou na lista vira erro da coleta, sem nenhum arquivo nem
linha gravada.

Retomada (#28): a pasta parcial do dashboard que falhou (ou que a queda do Firefox ou do processo interrompeu) fica,
com o manifesto do que já foi feito, e a tentativa seguinte, em até `horas_retomada`, reaproveita esses visuais sem
pedir o CSV de novo. O visual sem tempo da última exportação completa é pulado; em cada aba, só o tentado há mais
tempo é pedido de novo, e, se ele entregar, os outros sem tempo da aba também são pedidos.

Aba parada (#29): 3 visuais seguidos da mesma aba sem o CSV no prazo param a aba; o resto dela fica de fora sem pedido
(`aba_sem_exportacao`), e o dashboard segue. Só 6 seguidos na tentativa, em mais de uma aba, derrubam o dashboard.

Safra corrente (#36): o dashboard configurado em `safras` escolhe a safra num controle de lista (o [BSC] Resiliência
de APIs abre na fechada). Depois da exportação de sempre, o coletor escolhe o valor mais novo do controle e exporta de
novo as abas configuradas, só os visuais que exportaram com até `linhas_maximas` linhas, para
`<dashboard>/_safra_corrente/<aba>/<visual>/<aaaa-mm-dd>.csv` (`dashboard_safra` e `dashboard_safra_visual`). A falha
dessa passada fica em `dashboard_safra` e não derruba o dashboard. Com `variantes` (#39, o [BSC] Produtos), cada valor
de um segundo controle (o Item Monitorado) é escolhido e exportado, em `_safra_corrente/<variante>/...`, e `visuais`
limita a passada aos visuais desses nomes.

Sem nenhum dashboard a exportar e com a lista vista há menos de `dias_entre_exportacoes`, a
sincronização nem abre o navegador, a não ser que a coleta seja forçada.

A ingestão de cada dashboard é ligada ou desligada pela tela Coletas (`alterar_ingestao`) e fica no banco, não na
config, que está no Git: o nome dos dashboards também vem do material confidencial. Dashboard novo entra ligado.
Os dashboards trazem o aviso "Material confidencial e de propriedade do Open Finance Brasil": tudo o que
sai deles fica em `data/`, que o Git ignora.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from sentinela.banco import de_iso, para_iso
from sentinela.coleta_metricas.orquestrador import ErroItemColeta, MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.config import FonteConfig, diretorio_dados
from sentinela.credenciais import obter_credencial
from sentinela.quicksight.navegador import (
    CsvNaoChegou,
    DashboardListado,
    ErroQuickSight,
    Exportacao,
    NavegadorQuickSight,
    VisualVisto,
)

log = logging.getLogger(__name__)

PASTA = Path("quicksight")
PASTA_PARCIAL = PASTA / ".parcial"
PASTA_DOWNLOADS = "downloads"      # dentro de .parcial: os downloads do Firefox, apagados a cada sync
PASTA_SAFRA = "_safra_corrente"    # dentro da pasta do dashboard: a safra corrente (#36)
MANIFESTO = "manifesto.json"
VERSAO_MANIFESTO = 1
# Situações que custam um pedido do CSV ao QuickSight: a retomada as reaproveita (#28).
SITUACOES_RETOMAVEIS = ("exportado", "sem_menu", "sem_csv", "encoberto", "tempo_esgotado")
FUSO = ZoneInfo("America/Sao_Paulo")
LIMITE_NOME = 80
ABA_UNICA = "Aba única"
SITUACOES_VISUAL = ("exportado", "sem_menu", "sem_csv", "encoberto", "nao_se_aplica", "sem_desenho", "tempo_esgotado",
                    "aba_sem_exportacao")
# Visuais sem tempo conhecidos: pulados na exportação seguinte, menos um por aba (#28, #29).
SITUACOES_SEM_TEMPO = ("tempo_esgotado", "aba_sem_exportacao")
# O visual que estava sem menu espera o botão do menu só 1 s, e não os 3 s do navegador (#47): na #27, o menu do
# exportado passou de 1,5 s em 4 de 866 visuais. No Forçar, todos esperam os 3 s, e a medição se refaz.
ESPERA_MENU_CURTA_S = 1.0
# Ordem da lista na tela Coletas: o que pede atenção primeiro.
ORDEM_SITUACAO = {"erro": 0, "aguardando": 1, "vencido": 2, "exportado": 3, "desligado": 4}
LACUNAS_LISTADAS = 5
FALHAS_SEGUIDAS_MAXIMAS = 3
# Visuais seguidos da mesma aba sem o CSV no prazo: a aba parou, e o resto dela fica de fora sem pedido (#29).
SEM_TEMPO_SEGUIDOS_ABA = 3
# Pedidos seguidos da tentativa sem o CSV no prazo, em mais de uma aba: aí é o QuickSight que não exporta, e o
# dashboard falha (cada um custa o prazo e uma recarga, e um dashboard inteiro assim passaria da coleta órfã).
SEM_TEMPO_SEGUIDOS_MAXIMO = 6
TAMANHO_MAXIMO_ERRO = 300
DIAS_AVISO_DESATUALIZADO = 2


class VariantesSafra(BaseModel):
    """Um segundo controle da aba, cujos valores são escolhidos e exportados um a um na safra corrente (#39)."""
    model_config = ConfigDict(extra="forbid")

    controle: str = Field(min_length=1)                # o rótulo do controle ("Item Monitorado")
    valores: list[str] = Field(min_length=1)           # os valores, como a lista do controle mostra


class SafraCorrente(BaseModel):
    """Um dashboard que escolhe a safra num controle de lista: o valor mais novo é exportado de novo (#36)."""
    model_config = ConfigDict(extra="forbid")

    dashboard: str = Field(min_length=1)               # o nome do dashboard, como a lista do QuickSight mostra
    controle: str = Field(min_length=1)                # o rótulo do controle que escolhe a safra
    abas: list[str] = Field(min_length=1)              # as abas exportadas de novo
    linhas_maximas: int = Field(3000, gt=0)            # só os visuais que exportaram com até tantas linhas
    visuais: list[str] = Field(default_factory=list)   # só os visuais cujo nome começa assim; vazio é todos (#39)
    variantes: VariantesSafra | None = None            # cada valor deste controle é exportado de novo (#39)

    def exporta(self, visual: VisualVisto) -> bool:
        nome = nome_do_visual(visual).casefold()
        return not self.visuais or any(nome.startswith(prefixo.casefold()) for prefixo in self.visuais)


class ParametrosQuickSight(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dias_entre_exportacoes: float = Field(7, gt=0)     # validade de cada exportação; forçar ignora
    minutos_por_sync: float = Field(30, gt=0)          # nenhum dashboard novo começa depois disso
    espera_csv_s: float = Field(180, gt=0)             # quanto esperar o CSV de um visual
    horas_retomada: float = Field(24, ge=0)            # o que a tentativa que falhou fez vale por isso; 0 desliga
    safras: list[SafraCorrente] = Field(default_factory=list)


class Navegador(Protocol):
    def abrir(self) -> None: ...
    def fechar(self) -> None: ...
    def entrar(self, conta: str, usuario: str, senha: Callable[[], str]) -> str: ...
    def listar_dashboards(self) -> list[DashboardListado]: ...
    def abrir_dashboard(self, url: str) -> None: ...
    def datasets(self) -> list[str] | None: ...
    def abas(self) -> list[str]: ...
    def ir_para_aba(self, indice: int, nome: str) -> None: ...
    def blocos(self) -> list[str]: ...
    def ver_bloco(self, bloco_id: str) -> VisualVisto | None: ...
    def exportar_csv(self, visual_id: str, espera_menu: float | None = None) -> Exportacao: ...
    def print_png(self) -> bytes: ...
    def voltar_ao_original(self) -> bool: ...
    def escolher_no_controle(self, controle: str, valor: str | None = None) -> tuple[str, str]: ...
    def vivo(self) -> bool: ...


FabricaNavegador = Callable[..., Navegador]


@dataclass
class VisualExportado:
    visual: VisualVisto
    aba: str
    aba_ordem: int
    ordem: int
    situacao: str
    temporario: Path | None = None    # CSV em .parcial/, até ir para o lugar
    relativo: Path | None = None      # caminho final, relativo a data/
    linhas: int | None = None
    bytes: int | None = None
    exportado_em: str | None = None   # momento da exportação do CSV (o da tentativa anterior, se reaproveitado)
    tentado_em: str | None = None     # último pedido do CSV; None quando o visual não pediu (sem desenho etc.)
    # Quanto o visual custou nesta exportação (#27): do `ver_bloco` ao fim da gravação, e as fases ('bloco', as do
    # navegador, 'gravacao' e 'recarga'). O reaproveitado traz o da tentativa anterior do ciclo.
    duracao_s: float | None = None
    tempos: dict[str, float] | None = None
    variante: str = ""                # na safra corrente, o valor do controle de variantes (#39)


@dataclass
class ResultadoSafra:
    """A segunda passada de um dashboard com a safra no controle (#36)."""
    controle: str
    publicada: str | None = None      # o valor que o painel publicado mostra (a safra fechada)
    referencia: str | None = None     # o valor mais novo do controle, exportado de novo quando é outro
    visuais: list[VisualExportado] = field(default_factory=list)
    erro: str | None = None
    navegador_fechou: bool = False


@dataclass
class ResultadoDashboard:
    dashboard: DashboardListado
    pasta: Path
    datasets: list[str] | None = None
    visuais: list[VisualExportado] = field(default_factory=list)
    prints: list[tuple[Path, Path]] = field(default_factory=list)   # (temporário, final relativo)
    sem_desenho: int = 0
    erro: str | None = None
    navegador_fechou: bool = False
    reaproveitados: int = 0           # visuais que vieram da tentativa anterior (#28)
    duracao_s: float | None = None    # total desta tentativa, com sucesso ou erro (#27)
    tempos: dict[str, float] = field(default_factory=dict)   # abertura, abas, fim, fases dos visuais e outros
    safra: ResultadoSafra | None = None   # a safra corrente, no dashboard configurado em `safras` (#36)


FASES_DASHBOARD = ("abertura", "abas", "bloco", "desenho", "menu", "csv", "leitura", "gravacao", "recarga", "safra",
                   "fim", "outros")


def tempos_validos(valor: Any) -> dict[str, float] | None:
    """Os tempos lidos do manifesto ou do banco, ou None se não forem um dict de números."""
    if not isinstance(valor, dict) or not all(
            isinstance(k, str) and isinstance(v, int | float) and not isinstance(v, bool) for k, v in valor.items()):
        return None
    return {k: float(v) for k, v in valor.items()}


def tempos_do_banco(texto: str | None) -> dict[str, float] | None:
    try:
        return tempos_validos(json.loads(texto)) if texto else None
    except ValueError:
        return None


def resumo_dos_tempos(tempos: dict[str, float]) -> str:
    """Só números e nomes de fase, para o log (#27)."""
    return ", ".join(f"{fase} {tempos[fase]:.0f} s" for fase in FASES_DASHBOARD if tempos.get(fase))


def pasta_da_retomada(parcial: Path, dashboard_id: str) -> Path:
    return parcial / re.sub(r"[^A-Za-z0-9_-]", "_", dashboard_id)


def nome_do_csv(visual_id: str) -> str:
    return hashlib.sha1(visual_id.encode("utf-8")).hexdigest()[:16] + ".csv"


@dataclass
class Retomada:
    """O que as tentativas do ciclo atual já fizeram num dashboard (#28), em `.parcial/<dashboard>/`.

    O manifesto é regravado depois de cada visual pedido, para a queda do Firefox ou do processo também não perder
    o que foi feito. `iniciada_em` é a primeira tentativa do ciclo, e `retentativas` são os visuais sem tempo
    conhecidos (um por aba) que este ciclo pede de novo.
    """

    pasta: Path
    iniciada_em: str
    retentativas: list[str] = field(default_factory=list)
    visuais: dict[str, dict] = field(default_factory=dict)
    nova: bool = True

    @staticmethod
    def ler(pasta: Path) -> dict | None:
        try:
            dados = json.loads((pasta / MANIFESTO).read_text(encoding="utf-8"))
            if (not isinstance(dados, dict) or dados.get("versao") != VERSAO_MANIFESTO
                    or not isinstance(dados.get("visuais"), dict)):
                return None
            de_iso(dados["iniciada_em"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        return dados

    @classmethod
    def carregar(cls, pasta: Path, momento: str) -> Retomada:
        dados = cls.ler(pasta)
        if dados is None:
            return cls(pasta, momento)
        retentativas = dados.get("retentativas")
        if not isinstance(retentativas, list):     # manifesto da #28: uma retentativa por dashboard
            antiga = dados.get("retentativa")
            retentativas = [antiga] if isinstance(antiga, str) else []
        return cls(pasta, dados["iniciada_em"], [r for r in retentativas if isinstance(r, str)], dados["visuais"],
                   nova=False)

    def anterior(self, visual_id: str) -> tuple[VisualVisto, dict] | None:
        """O visual já feito neste ciclo, ou None; o CSV que sumiu do disco é pedido de novo."""
        entrada = self.visuais.get(visual_id)
        if not isinstance(entrada, dict) or entrada.get("situacao") not in SITUACOES_RETOMAVEIS:
            return None
        try:
            visual = VisualVisto(**entrada["visual"])
        except (KeyError, TypeError):
            return None
        if visual.id != visual_id:
            return None
        if entrada["situacao"] == "exportado":
            arquivo = entrada.get("arquivo")
            if not isinstance(arquivo, str) or Path(arquivo).name != arquivo or not (self.pasta / arquivo).is_file():
                return None
        return visual, entrada

    def registrar(self, item: VisualExportado) -> None:
        if item.situacao not in SITUACOES_RETOMAVEIS:
            return
        self.visuais[item.visual.id] = {
            "visual": asdict(item.visual), "situacao": item.situacao,
            "arquivo": item.temporario.name if item.temporario else None,
            "linhas": item.linhas, "bytes": item.bytes,
            "exportado_em": item.exportado_em, "tentado_em": item.tentado_em,
            "duracao_s": item.duracao_s, "tempos": item.tempos,
        }
        self.salvar()

    def salvar(self) -> None:
        self.pasta.mkdir(parents=True, exist_ok=True)
        provisorio = self.pasta / f"{MANIFESTO}.tmp"
        provisorio.write_text(json.dumps({"versao": VERSAO_MANIFESTO, "iniciada_em": self.iniciada_em,
                                          "retentativas": self.retentativas, "visuais": self.visuais},
                                         ensure_ascii=False), encoding="utf-8")
        os.replace(provisorio, self.pasta / MANIFESTO)


# --- nomes e contagens -----------------------------------------------------------
def nome_de_pasta(nome: str | None, padrao: str = "sem nome") -> str:
    """Nome legível para pasta: tira separadores e caracteres proibidos, mantém acentos e espaços."""
    texto = unicodedata.normalize("NFC", nome or "")
    texto = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]+', " ", texto)
    texto = re.sub(r"\s+", " ", texto).strip().lstrip(".")
    texto = texto[:LIMITE_NOME].rstrip(" .")
    return texto or padrao


def nome_do_visual(visual: VisualVisto) -> str:
    if not visual.desenhado:
        return f"Visual sem desenho [{sufixo_do_visual(visual.id)}]"
    return visual.titulo or visual.descricao or visual.tipo


def sufixo_do_visual(visual_id: str) -> str:
    return visual_id.rsplit("_", 1)[-1].replace("-", "")[:8]


def pastas_sem_colisao(itens: list[tuple[str, str]]) -> dict[str, str]:
    """(chave, nome) → nome de pasta único. Nomes repetidos ganham o sufixo da chave: " [abcd1234]"."""
    nomes = {chave: nome_de_pasta(nome) for chave, nome in itens}
    contagem = Counter(n.casefold() for n in nomes.values())
    return {
        chave: f"{nome} [{sufixo_do_visual(chave)}]" if contagem[nome.casefold()] > 1 else nome
        for chave, nome in nomes.items()
    }


def nomes_das_abas(abas: list[str]) -> list[str]:
    """Pasta de cada aba; a repetida ganha a posição: "Geral (3)". Sem barra de abas, "Aba única"."""
    if not abas:
        return [ABA_UNICA]
    pastas = [nome_de_pasta(aba) for aba in abas]
    contagem = Counter(p.casefold() for p in pastas)
    return [f"{p} ({i + 1})" if contagem[p.casefold()] > 1 else p for i, p in enumerate(pastas)]


def contar_linhas(texto: str) -> int:
    """Linhas de dado do CSV (sem o cabeçalho); respeita quebra de linha dentro de aspas."""
    return max(sum(1 for _ in csv.reader(io.StringIO(texto))) - 1, 0)


def data_local(agora: datetime) -> str:
    return agora.astimezone(FUSO).date().isoformat()


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n:,}".replace(",", ".") + " " + (singular if n == 1 else plural)


NAVEGADOR_FECHOU = "o Firefox fechou no meio da exportação (o sistema pode tê-lo encerrado por falta de memória)"


def memoria_do_sistema() -> str | None:
    """Memória e swap livres, para o log de quando o Firefox fecha; None fora do Linux."""
    try:
        campos = dict(linha.split(":", 1) for linha in Path("/proc/meminfo").read_text().splitlines() if ":" in linha)
        mib = {chave: int(campos[chave].split()[0]) // 1024
               for chave in ("MemAvailable", "MemTotal", "SwapFree", "SwapTotal")}
    except (OSError, KeyError, ValueError):
        return None
    return (f"memória livre {mib['MemAvailable']} de {mib['MemTotal']} MiB, "
            f"swap livre {mib['SwapFree']} de {mib['SwapTotal']} MiB")


def _mensagem(erro: BaseException) -> str:
    primeira = (str(erro).strip().splitlines() or [""])[0]
    texto = primeira if isinstance(erro, ErroQuickSight) else f"{type(erro).__name__}: {primeira}"
    return texto[:TAMANHO_MAXIMO_ERRO]


# --- coletor -----------------------------------------------------------------------
class ColetorQuickSight:
    exemplo = False
    grupo = "quicksight"

    def __init__(
        self,
        fonte_id: str,
        fonte: FonteConfig,
        *,
        navegador: FabricaNavegador | None = None,
        diretorio: Path | None = None,
        credencial: Callable[[str], str] = obter_credencial,
        relogio: Callable[[], float] = time.monotonic,
    ) -> None:
        self.fonte_id = fonte_id
        self.forcar = False   # True: exporta todos os dashboards ligados, sem esperar a validade
        self.forcar_itens: frozenset[str] | None = None   # com forcar, só estes dashboards (#25)
        self.parametros = ParametrosQuickSight.model_validate(fonte.parametros)
        self.chave = fonte.chave_credencial or "quicksight"
        self.diretorio = diretorio
        self._fabrica = navegador or NavegadorQuickSight
        self._credencial = credencial
        self._relogio = relogio

    def _pasta(self) -> Path:
        return self.diretorio or diretorio_dados()

    @staticmethod
    def ingestao_ligada(linha: dict | None) -> bool:
        """Dashboard novo (sem linha) entra ligado; quem desliga é a pessoa, pela tela Coletas."""
        return linha is None or bool(linha.get("ingestao_ativa", 1))

    def _janela(self) -> timedelta:
        return timedelta(days=self.parametros.dias_entre_exportacoes)

    def _vencido(self, linha: dict | None, agora: datetime) -> bool:
        """A validade só vale para a exportação com sucesso: a última tentativa que falhou volta na sync seguinte,
        mesmo que o dashboard tenha uma exportação boa dentro da validade (o caso de forçar e falhar)."""
        return (self.forcar or linha is None or not linha["exportado_em"] or bool(linha.get("erro"))
                or de_iso(linha["exportado_em"]) <= agora - self._janela())

    def _so_estes(self, dashboard_id: str) -> bool:
        """Fora de uma coleta forçada só de alguns dashboards (#25), vale para todos."""
        return self.forcar_itens is None or dashboard_id in self.forcar_itens

    def fila(self, listados: list[DashboardListado], conhecidos: dict[str, dict], agora: datetime
             ) -> list[DashboardListado]:
        """Dashboards a exportar: nunca exportados, depois os mais antigos, e os que falharam por último."""
        vencidos = [d for d in listados if self._so_estes(d.id)
                    and self.ingestao_ligada(conhecidos.get(d.id)) and self._vencido(conhecidos.get(d.id), agora)]

        def ordem(dashboard: DashboardListado) -> tuple:
            linha = conhecidos.get(dashboard.id) or {}
            falhou = bool(linha.get("erro"))
            return (falhou, linha.get("exportado_em") or "", linha.get("tentado_em") or "", dashboard.nome.lower())

        return sorted(vencidos, key=ordem)

    def _ha_o_que_fazer(self, conhecidos: dict[str, dict], cursor: str | None, agora: datetime) -> bool:
        if self.forcar or not cursor or de_iso(cursor) <= agora - self._janela():
            return True
        return any(self.ingestao_ligada(linha) and self._vencido(linha, agora)
                   for linha in conhecidos.values() if linha["visivel"])

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        conhecidos = {linha["id"]: dict(linha) for linha in conn.execute("SELECT * FROM dashboard")}
        pasta = self._pasta()
        parcial = pasta / PASTA_PARCIAL
        self._limpar_parcial(parcial, conhecidos, agora)
        try:
            if not self._ha_o_que_fazer(conhecidos, cursor, agora):
                return ResultadoColeta(cursor=cursor)
            return self._navegar(conn, conhecidos, pasta, parcial, agora)
        finally:
            shutil.rmtree(parcial / PASTA_DOWNLOADS, ignore_errors=True)
            try:
                parcial.rmdir()    # só se não ficou nenhuma retomada
            except OSError:
                pass

    def _retomada_valida(self, dados: dict | None, agora: datetime) -> bool:
        return (dados is not None and self.parametros.horas_retomada > 0
                and de_iso(dados["iniciada_em"]) > agora - timedelta(hours=self.parametros.horas_retomada))

    def _limpar_parcial(self, parcial: Path, conhecidos: dict[str, dict], agora: datetime) -> None:
        """Apaga os downloads e as retomadas que não valem mais: vencidas, forçadas, de dashboard desligado ou fora
        da lista e as que não dá para ler (#28)."""
        shutil.rmtree(parcial / PASTA_DOWNLOADS, ignore_errors=True)
        if not parcial.is_dir():
            return
        por_pasta = {pasta_da_retomada(parcial, dashboard_id).name: linha for dashboard_id, linha in conhecidos.items()}
        for entrada in parcial.iterdir():
            linha = por_pasta.get(entrada.name)
            forcada = self.forcar and (linha is None or self._so_estes(linha["id"]))
            if (entrada.is_dir() and not forcada and linha is not None and linha["visivel"]
                    and self.ingestao_ligada(linha) and self._retomada_valida(Retomada.ler(entrada), agora)):
                continue
            if entrada.is_dir():
                shutil.rmtree(entrada, ignore_errors=True)
            else:
                entrada.unlink(missing_ok=True)

    @staticmethod
    def _sem_tempo_conhecidos(conn: sqlite3.Connection, dashboard_id: str) -> dict[str, dict]:
        """Visuais sem tempo na última exportação completa do dashboard, com o último pedido de cada um (#28, #29)."""
        return {linha["id"]: dict(linha) for linha in conn.execute(
            "SELECT id, situacao, tentado_em, aba_ordem, ordem FROM dashboard_visual "
            f"WHERE dashboard_id = ? AND presente = 1 AND situacao IN {SITUACOES_SEM_TEMPO}", (dashboard_id,))}

    def _sem_menu_conhecidos(self, conn: sqlite3.Connection, dashboard_id: str) -> frozenset[str]:
        """Os visuais cuja última exportação gravada ficou `sem_menu`; vazio no Forçar (#47)."""
        if self.forcar:
            return frozenset()
        return frozenset(linha[0] for linha in conn.execute(
            "SELECT id FROM dashboard_visual WHERE dashboard_id = ? AND presente = 1 AND situacao = 'sem_menu'",
            (dashboard_id,)))

    def _navegar(self, conn: sqlite3.Connection, conhecidos: dict[str, dict], pasta: Path, parcial: Path,
                 agora: datetime) -> ResultadoColeta:
        """Cada dashboard é gravado e confirmado (commit) assim que fica pronto.

        Uma sincronização pode levar o orçamento inteiro; se o processo cair no meio, perde-se só o
        dashboard em andamento, e a tela vê o progresso. O orquestrador já confirmou a linha da coleta
        antes de chamar o coletor, então o commit aqui só confirma o que é do QuickSight.
        """
        momento = para_iso(agora)
        navegador = self._fabrica(pasta_downloads=parcial / PASTA_DOWNLOADS, espera_csv=self.parametros.espera_csv_s)
        exportados = falhas = falhas_seguidas = 0
        try:
            conta, usuario = self._credencial(f"{self.chave}_conta"), self._credencial(f"{self.chave}_usuario")
            informar_progresso("Abrindo o navegador")
            navegador.abrir()
            informar_progresso("Entrando no QuickSight")
            navegador.entrar(conta, usuario, lambda: self._credencial(self.chave))
            informar_progresso("Listando os dashboards")
            listados = navegador.listar_dashboards()
            pastas = pastas_sem_colisao([(d.id, d.nome) for d in listados])
            self._gravar_inventario(conn, listados, pastas, conhecidos, momento)
            conn.commit()
            fila = self.fila(listados, conhecidos, agora)
            inicio = self._relogio()
            for indice, dashboard in enumerate(fila):
                if self._relogio() - inicio >= self.parametros.minutos_por_sync * 60:
                    log.info("Orçamento do QuickSight esgotado; %s dashboards ficam para a próxima", len(fila) - indice)
                    break
                ligada = conn.execute("SELECT ingestao_ativa FROM dashboard WHERE id = ?", (dashboard.id,)).fetchone()
                if ligada is not None and not ligada[0]:
                    log.info("QuickSight: %s foi desligado durante a sincronização e fica de fora", dashboard.nome)
                    continue
                erros = f" · {_plural(falhas, 'com erro', 'com erro')}" if falhas else ""
                etapa = f"Exportando {dashboard.nome}{erros}"

                def andamento(texto: str | None, etapa=etapa, indice=indice, dashboard_id=dashboard.id) -> None:
                    informar_progresso(etapa, feito=indice, total=len(fila), item=dashboard_id, item_etapa=texto)

                andamento(None)
                temporaria = pasta_da_retomada(parcial, dashboard.id)
                resultado = self._exportar_dashboard(
                    navegador, dashboard, PASTA / pastas[dashboard.id], temporaria, agora, andamento,
                    sem_tempo=self._sem_tempo_conhecidos(conn, dashboard.id),
                    sem_menu=self._sem_menu_conhecidos(conn, dashboard.id))
                self._gravar_dashboard(conn, resultado, pasta, momento)
                conn.commit()
                if (not resultado.erro or not self.parametros.horas_retomada
                        or not (Retomada.ler(temporaria) or {}).get("visuais")):
                    shutil.rmtree(temporaria, ignore_errors=True)   # pronto, ou nada a retomar
                if resultado.navegador_fechou:
                    # Sem navegador, os dashboards seguintes falhariam todos e levariam a culpa.
                    raise ErroQuickSight(
                        f"O Firefox fechou durante a exportação de {dashboard.nome}; o sistema pode tê-lo encerrado "
                        f"por falta de memória. O que foi exportado nesta sincronização "
                        f"({_plural(exportados, 'dashboard', 'dashboards')}) fica gravado, e o resto fica para a próxima.")
                if resultado.erro:
                    falhas += 1
                    falhas_seguidas += 1
                else:
                    exportados += 1
                    falhas_seguidas = 0
                    log.info("QuickSight: %s exportado (%s CSVs, %s abas, %s visuais da tentativa anterior) em %.0f s "
                             "(%s); %s de %s na fila", dashboard.nome,
                             sum(1 for v in resultado.visuais if v.relativo), len(resultado.prints),
                             resultado.reaproveitados, resultado.duracao_s or 0, resumo_dos_tempos(resultado.tempos),
                             indice + 1, len(fila))
                if falhas_seguidas >= FALHAS_SEGUIDAS_MAXIMAS:
                    if not exportados:
                        raise ErroQuickSight(
                            f"{falhas_seguidas} dashboards seguidos falharam e nenhum foi exportado; a tela do "
                            f"QuickSight pode ter mudado. Último erro ({dashboard.nome}): {resultado.erro}")
                    log.warning("QuickSight: %s dashboards seguidos falharam; parando a exportação", falhas_seguidas)
                    break
        finally:
            navegador.fechar()
        novos = sum(1 for d in listados if d.id not in conhecidos)
        return ResultadoColeta(cursor=momento, itens_novos=novos, itens_alterados=exportados)

    def _exportar_dashboard(self, navegador: Navegador, dashboard: DashboardListado, pasta: Path,
                            temporaria: Path, agora: datetime,
                            andamento: Callable[[str | None], None] = lambda texto: None,
                            sem_tempo: dict[str, dict] | None = None,
                            sem_menu: frozenset[str] = frozenset()) -> ResultadoDashboard:
        """`andamento` recebe onde a exportação está (aba e visual), para a tela Coletas.

        `sem_tempo` são os visuais sem tempo na última exportação completa. Em cada aba, um deles (a retentativa,
        o tentado há mais tempo) é pedido primeiro: se entregar, a aba voltou e os outros também são pedidos; se não,
        são pulados. O que a `Retomada` já tem do ciclo é reaproveitado (#28). 3 seguidos da mesma aba sem o CSV no
        prazo param a aba (#29). A duração do dashboard e a de cada visual são medidas pelo `relogio` (#27).
        `sem_menu` são os visuais que estavam sem menu: esperam o botão só ESPERA_MENU_CURTA_S (#47).
        """
        resultado = ResultadoDashboard(dashboard, pasta)
        dia = data_local(agora)
        momento = para_iso(agora)
        sem_tempo = sem_tempo or {}
        retomada = Retomada.carregar(temporaria, momento)
        if retomada.visuais:
            log.info("QuickSight: retomando %s com %s visuais da tentativa de %s", dashboard.nome,
                     len(retomada.visuais), retomada.iniciada_em)
        onde = "ao abrir o dashboard"
        aba, aba_ordem, abas = ABA_UNICA, 0, []
        seguidos_dashboard = 0
        inicio = self._relogio()
        fases: dict[str, float] = {}             # soma das fases desta tentativa, visuais incluídos
        vistos: dict[str, tuple[float, float]] = {}   # bloco -> (início do ver_bloco, quanto ele levou)

        def somar(fase: str, segundos: float) -> None:
            fases[fase] = fases.get(fase, 0.0) + segundos

        def medir(fase: str, trabalho: Callable[[], Any]) -> Any:
            comeco = self._relogio()
            try:
                return trabalho()
            finally:
                somar(fase, self._relogio() - comeco)

        def ver(bloco_id: str) -> VisualVisto | None:
            comeco = self._relogio()
            visual = navegador.ver_bloco(bloco_id)
            gasto = self._relogio() - comeco
            somar("bloco", gasto)
            vistos[bloco_id] = (comeco, gasto)
            return visual

        def sem_pedido(visual: VisualVisto, ordem: int, situacao: str, tentado_em: str | None = None
                       ) -> VisualExportado:
            """O visual que só veio para a tela: custou o `ver_bloco`."""
            _, gasto = vistos.pop(visual.id, (0.0, 0.0))
            return VisualExportado(visual, aba, aba_ordem, ordem, situacao, tentado_em=tentado_em,
                                   duracao_s=round(gasto, 1), tempos={"bloco": round(gasto, 1)})

        def pedir(visual: VisualVisto) -> VisualExportado:
            """Pede o CSV; o que não chega no prazo recarrega o dashboard e fica `tempo_esgotado`."""
            nonlocal seguidos_dashboard, onde
            onde = f"na aba '{aba}', visual '{nome_do_visual(visual)}'"
            comeco, bloco = vistos.pop(visual.id, (self._relogio(), 0.0))
            try:
                exportacao = navegador.exportar_csv(
                    visual.id, espera_menu=ESPERA_MENU_CURTA_S if visual.id in sem_menu else None)
                tempos = dict(exportacao.tempos)
                seguidos_dashboard = 0
            except CsvNaoChegou as erro:
                tempos = dict(erro.tempos)
                for fase, segundos in tempos.items():
                    somar(fase, segundos)
                seguidos_dashboard += 1
                if seguidos_dashboard >= SEM_TEMPO_SEGUIDOS_MAXIMO:
                    raise ErroQuickSight(f"{_mensagem(erro)} ({seguidos_dashboard} visuais seguidos)") from None
                log.warning("QuickSight, dashboard %s: %s %s; o visual fica de fora e o dashboard segue",
                            dashboard.nome, _mensagem(erro), onde)
                # A geração atrasada segura memória e o CSV dela chegaria no lugar do visual seguinte:
                # recarregar o dashboard interrompe a exportação.
                onde = f"ao recarregar o dashboard na aba '{aba}'"
                recarga = self._relogio()
                navegador.abrir_dashboard(dashboard.url)
                if abas:
                    navegador.ir_para_aba(aba_ordem, aba)
                tempos["recarga"] = self._relogio() - recarga
                somar("recarga", tempos["recarga"])
                exportacao = Exportacao("tempo_esgotado")
            else:
                for fase, segundos in tempos.items():
                    somar(fase, segundos)
            item = VisualExportado(visual, aba, aba_ordem, -1, exportacao.situacao, tentado_em=momento)
            if exportacao.situacao == "exportado":
                if exportacao.texto is None:
                    raise ErroQuickSight("o CSV veio vazio")
                gravacao = self._relogio()
                item.temporario = temporaria / nome_do_csv(visual.id)
                item.temporario.write_text(exportacao.texto, encoding="utf-8", newline="")
                item.linhas = contar_linhas(exportacao.texto)
                item.bytes = item.temporario.stat().st_size
                item.exportado_em = momento
                tempos["gravacao"] = self._relogio() - gravacao
                somar("gravacao", tempos["gravacao"])
            item.tempos = {fase: round(segundos, 1) for fase, segundos in {"bloco": bloco, **tempos}.items()}
            item.duracao_s = round(self._relogio() - comeco, 1)
            retomada.registrar(item)
            return item

        try:
            def abrir() -> list[str]:
                navegador.abrir_dashboard(dashboard.url)
                resultado.datasets = navegador.datasets()
                return navegador.abas()

            abas = medir("abertura", abrir)
            pastas_abas = nomes_das_abas(abas)
            temporaria.mkdir(parents=True, exist_ok=True)
            for aba_ordem, pasta_aba in enumerate(pastas_abas):
                aba = abas[aba_ordem] if abas else ABA_UNICA
                onde = f"na aba '{aba}'"
                local = f"Aba {aba_ordem + 1} de {len(abas)}: {aba}" if abas else ABA_UNICA
                andamento(local)

                def abrir_aba() -> tuple[bytes, list[str]]:
                    if abas:
                        navegador.ir_para_aba(aba_ordem, aba)
                    return navegador.print_png(), navegador.blocos()

                png, blocos = medir("abas", abrir_aba)
                print_tmp = temporaria / f"{aba_ordem:02d}.png"
                print_tmp.write_bytes(png)
                resultado.prints.append((print_tmp, pasta / pasta_aba / f"{dia}.png"))
                itens: list[VisualExportado] = []
                antecipados, liberada = self._retentativa_da_aba(ver, retomada, sem_tempo, blocos, pedir)
                seguidos_aba = 0
                parada = False
                for posicao, bloco_id in enumerate(blocos, start=1):
                    andamento(f"{local} · visual {posicao} de {len(blocos)}")
                    onde = f"na aba '{aba}'"
                    ordem = len(itens)
                    item = antecipados.pop(bloco_id, None)
                    anterior = retomada.anterior(bloco_id) if item is None else None
                    if anterior is not None:    # feito na tentativa anterior do ciclo: nem vem para a tela
                        visual, entrada = anterior
                        exportado = entrada["situacao"] == "exportado"
                        duracao = entrada.get("duracao_s")
                        item = VisualExportado(
                            visual, aba, aba_ordem, ordem, entrada["situacao"],
                            temporario=temporaria / entrada["arquivo"] if exportado else None,
                            linhas=entrada.get("linhas") if exportado else None,
                            bytes=entrada.get("bytes") if exportado else None,
                            exportado_em=entrada.get("exportado_em") if exportado else None,
                            tentado_em=entrada.get("tentado_em"),
                            duracao_s=float(duracao) if isinstance(duracao, int | float) else None,
                            tempos=tempos_validos(entrada.get("tempos")))
                        resultado.reaproveitados += 1
                    if item is None:
                        visual = ver(bloco_id)
                        if visual is None:          # controle de filtro
                            vistos.pop(bloco_id, None)
                            continue
                        if not visual.desenhado:
                            itens.append(sem_pedido(visual, ordem, "sem_desenho"))
                            continue
                        if not visual.tem_dados:
                            itens.append(sem_pedido(visual, ordem, "nao_se_aplica"))
                            continue
                        conhecido = sem_tempo.get(visual.id)
                        if parada or (conhecido is not None and not liberada):
                            # Fica de fora sem pedir o CSV, e não conta nem zera a sequência da aba.
                            itens.append(sem_pedido(
                                visual, ordem, conhecido["situacao"] if conhecido else "aba_sem_exportacao",
                                conhecido["tentado_em"] if conhecido else None))
                            continue
                        item = pedir(visual)
                    item.ordem = ordem
                    itens.append(item)
                    seguidos_aba = seguidos_aba + 1 if item.situacao == "tempo_esgotado" else 0
                    if seguidos_aba >= SEM_TEMPO_SEGUIDOS_ABA and not parada:
                        parada = True
                        log.warning("QuickSight, dashboard %s: a aba '%s' não entregou o CSV de %s visuais seguidos; "
                                    "o resto dela fica de fora", dashboard.nome, aba, seguidos_aba)
                pastas_visuais = pastas_sem_colisao(
                    [(i.visual.id, nome_do_visual(i.visual)) for i in itens if i.visual.tem_dados])
                for item in itens:
                    if item.temporario is not None:
                        quando = data_local(de_iso(item.exportado_em)) if item.exportado_em else dia
                        item.relativo = pasta / pasta_aba / pastas_visuais[item.visual.id] / f"{quando}.csv"
                resultado.visuais.extend(itens)
            resultado.sem_desenho = sum(1 for item in resultado.visuais if item.situacao == "sem_desenho")
            config_safra = self._safra_do(dashboard)
            if config_safra is not None and abas:
                onde = f"na safra corrente (controle '{config_safra.controle}')"
                andamento("Safra corrente")
                resultado.safra = medir("safra", lambda: self._exportar_safra(
                    navegador, dashboard, config_safra, abas, resultado.visuais, pasta, temporaria, agora))
                resultado.navegador_fechou = resultado.safra.navegador_fechou
            if not resultado.navegador_fechou:
                medir("fim", navegador.voltar_ao_original)
        except Exception as erro:
            resultado.navegador_fechou = not navegador.vivo()
            causa = NAVEGADOR_FECHOU if resultado.navegador_fechou else _mensagem(erro)
            resultado.erro = f"Falha {onde}: {causa}"[:TAMANHO_MAXIMO_ERRO]
            log.warning("QuickSight, dashboard %s: %s", dashboard.nome, resultado.erro)
            # A pasta parcial fica para a retomada (#28); quem a apaga é o fim do dashboard ou a limpeza da sync.
            resultado.visuais, resultado.prints = [], []
            if resultado.navegador_fechou:
                log.warning("QuickSight: o Firefox não responde mais (%s; erro original: %s)",
                            memoria_do_sistema() or "memória desconhecida", _mensagem(erro))
            else:
                try:
                    medir("fim", navegador.voltar_ao_original)
                except Exception:
                    log.info("Não foi possível voltar o dashboard %s ao original", dashboard.nome, exc_info=True)
        total = self._relogio() - inicio
        fases["outros"] = max(0.0, total - sum(fases.values()))
        resultado.duracao_s = round(total, 1)
        resultado.tempos = {fase: round(fases[fase], 1) for fase in FASES_DASHBOARD if fase in fases}
        return resultado

    def _safra_do(self, dashboard: DashboardListado) -> SafraCorrente | None:
        return next((s for s in self.parametros.safras if s.dashboard == dashboard.nome), None)

    def _exportar_safra(self, navegador: Navegador, dashboard: DashboardListado, config: SafraCorrente,
                        abas: list[str], exportados: list[VisualExportado], pasta: Path, temporaria: Path,
                        agora: datetime) -> ResultadoSafra:
        """Escolhe o valor mais novo do controle e exporta de novo as abas configuradas (#36).

        Só os visuais que a passada de sempre exportou com até `linhas_maximas` linhas (e, com `visuais`, só os desses
        nomes): as tabelas grandes (dezenas de milhares de linhas) custariam o prazo de cada uma. O valor mais novo
        igual ao publicado (o mês ainda sem prévia) não tem segunda passada, a não ser com `variantes` (#39): aí cada
        valor do segundo controle é escolhido e exportado, porque a passada de sempre só tem o primeiro. O CSV que não
        chega no prazo recarrega o dashboard, escolhe os valores de novo e deixa o visual de fora (`tempo_esgotado`).
        Qualquer outra falha fica no resultado, sem visuais, e o dashboard segue.
        """
        resultado = ResultadoSafra(config.controle)
        dia, momento = data_local(agora), para_iso(agora)
        alvo = [(ordem, nome) for ordem, nome in enumerate(abas) if nome in config.abas]
        onde = f"no controle '{config.controle}'"
        variantes = config.variantes
        try:
            if not alvo:
                raise ErroQuickSight(f"nenhuma das abas {', '.join(config.abas)} está no dashboard")
            navegador.ir_para_aba(*alvo[0])
            resultado.publicada, resultado.referencia = navegador.escolher_no_controle(config.controle)
            if resultado.referencia == resultado.publicada and variantes is None:
                log.info("QuickSight, dashboard %s: o valor mais novo de '%s' é o publicado (%s); sem safra corrente",
                         dashboard.nome, config.controle, resultado.publicada)
                return resultado
            pasta_tmp = temporaria / PASTA_SAFRA
            pasta_tmp.mkdir(parents=True, exist_ok=True)
            valores = variantes.valores if variantes else [""]
            pastas_variantes = pastas_sem_colisao([(valor, valor) for valor in valores]) if variantes else {"": ""}
            for valor in valores:
                safra = f"safra {resultado.referencia}" + (f", {variantes.controle} '{valor}'" if variantes else "")

                def escolher(aba_ordem: int, aba: str, valor: str = valor) -> None:
                    navegador.ir_para_aba(aba_ordem, aba)
                    navegador.escolher_no_controle(config.controle, resultado.referencia)
                    if variantes:
                        navegador.escolher_no_controle(variantes.controle, valor)

                if variantes:
                    onde = f"no controle '{variantes.controle}', valor '{valor}'"
                    navegador.ir_para_aba(*alvo[0])
                    navegador.escolher_no_controle(variantes.controle, valor)
                for aba_ordem, aba in alvo:
                    candidatos = [v for v in exportados if v.aba_ordem == aba_ordem and v.situacao == "exportado"
                                  and v.relativo is not None and (v.linhas or 0) <= config.linhas_maximas
                                  and config.exporta(v.visual)]
                    if not candidatos:
                        continue
                    onde = f"na aba '{aba}' da {safra}"
                    navegador.ir_para_aba(aba_ordem, aba)
                    for original in candidatos:
                        onde = f"na aba '{aba}' da {safra}, visual '{nome_do_visual(original.visual)}'"
                        visual = navegador.ver_bloco(original.visual.id)
                        if visual is None:
                            continue
                        item = VisualExportado(visual, aba, aba_ordem, original.ordem, "sem_desenho",
                                               tentado_em=momento, variante=valor)
                        resultado.visuais.append(item)
                        if not visual.desenhado:
                            continue
                        try:
                            exportacao = navegador.exportar_csv(visual.id)
                        except CsvNaoChegou as erro:
                            log.warning("QuickSight, dashboard %s: %s %s; o visual fica de fora da safra corrente",
                                        dashboard.nome, _mensagem(erro), onde)
                            onde = f"ao recarregar o dashboard na aba '{aba}' da {safra}"
                            navegador.abrir_dashboard(dashboard.url)
                            escolher(aba_ordem, aba)
                            item.situacao = "tempo_esgotado"
                            continue
                        item.situacao = exportacao.situacao
                        if exportacao.situacao != "exportado":
                            continue
                        if exportacao.texto is None:
                            raise ErroQuickSight("o CSV veio vazio")
                        item.temporario = pasta_tmp / nome_do_csv(f"{valor}|{visual.id}")
                        item.temporario.write_text(exportacao.texto, encoding="utf-8", newline="")
                        item.linhas = contar_linhas(exportacao.texto)
                        item.bytes = item.temporario.stat().st_size
                        item.exportado_em = momento
                        item.relativo = (pasta / PASTA_SAFRA / pastas_variantes[valor]
                                         / original.relativo.relative_to(pasta).parent / f"{dia}.csv")
        except Exception as erro:
            resultado.navegador_fechou = not navegador.vivo()
            causa = NAVEGADOR_FECHOU if resultado.navegador_fechou else _mensagem(erro)
            resultado.erro = f"Falha {onde}: {causa}"[:TAMANHO_MAXIMO_ERRO]
            resultado.visuais = []
            log.warning("QuickSight, dashboard %s, safra corrente: %s; o resto do dashboard fica", dashboard.nome,
                        resultado.erro)
        return resultado

    @staticmethod
    def _retentativa_da_aba(ver: Callable[[str], VisualVisto | None], retomada: Retomada, sem_tempo: dict[str, dict],
                            blocos: list[str], pedir: Callable[[VisualVisto], VisualExportado]
                            ) -> tuple[dict[str, VisualExportado], bool]:
        """Pede primeiro o visual sem tempo conhecido da aba que espera há mais tempo (#29).

        Devolve o visual já pedido (para entrar na posição dele) e se a aba voltou a exportar, quando os outros sem
        tempo conhecidos dela também são pedidos. A escolha fica no manifesto, para a retomada do ciclo não trocar.
        """
        conhecidos = [sem_tempo[b] for b in blocos if b in sem_tempo]
        if not conhecidos:
            return {}, False
        escolhido = next((r for r in retomada.retentativas if r in sem_tempo and r in blocos), None)
        if escolhido is None:
            escolhido = min(conhecidos, key=lambda v: (v["tentado_em"] or "", v["aba_ordem"], v["ordem"], v["id"]))["id"]
            retomada.retentativas.append(escolhido)
        anterior = retomada.anterior(escolhido)
        if anterior is not None:            # já pedido neste ciclo: vale o resultado daquela vez
            return {}, anterior[1]["situacao"] == "exportado"
        visual = ver(escolhido)
        if visual is None or not visual.desenhado or not visual.tem_dados:
            return {}, False
        item = pedir(visual)
        return {escolhido: item}, item.situacao == "exportado"

    @staticmethod
    def _gravar_inventario(conn: sqlite3.Connection, listados: list[DashboardListado], pastas: dict[str, str],
                           conhecidos: dict[str, dict], momento: str) -> None:
        vistos = {d.id for d in listados}
        for dashboard in listados:
            conn.execute(
                "INSERT INTO dashboard (id, nome, url, pasta, visivel, visto_em) VALUES (?, ?, ?, ?, 1, ?) "
                "ON CONFLICT (id) DO UPDATE SET nome = excluded.nome, url = excluded.url, pasta = excluded.pasta, "
                "visivel = 1, visto_em = excluded.visto_em",
                (dashboard.id, dashboard.nome, dashboard.url, (PASTA / pastas[dashboard.id]).as_posix(), momento),
            )
        for dashboard_id, antigo in conhecidos.items():
            if dashboard_id not in vistos and antigo["visivel"]:
                conn.execute("UPDATE dashboard SET visivel = 0 WHERE id = ?", (dashboard_id,))

    def _gravar_dashboard(self, conn: sqlite3.Connection, resultado: ResultadoDashboard, pasta: Path,
                          momento: str) -> None:
        """Grava as linhas do dashboard e move os arquivos para o lugar; o commit vem logo depois."""
        dashboard_id = resultado.dashboard.id
        tempos = json.dumps(resultado.tempos) if resultado.tempos else None
        if resultado.erro:
            conn.execute("UPDATE dashboard SET tentado_em = ?, erro = ?, duracao_s = ?, tempos = ? WHERE id = ?",
                         (momento, resultado.erro, resultado.duracao_s, tempos, dashboard_id))
            return
        conn.execute(
            "UPDATE dashboard SET datasets = ?, sem_desenho = ?, exportado_em = ?, tentado_em = ?, erro = NULL, "
            "duracao_s = ?, tempos = ? WHERE id = ?",
            (None if resultado.datasets is None else json.dumps(resultado.datasets, ensure_ascii=False),
             resultado.sem_desenho, momento, momento, resultado.duracao_s, tempos, dashboard_id),
        )
        conn.execute("UPDATE dashboard_visual SET presente = 0 WHERE dashboard_id = ?", (dashboard_id,))
        for item in resultado.visuais:
            visual = item.visual
            conn.execute(
                "INSERT INTO dashboard_visual (dashboard_id, id, aba, aba_ordem, ordem, tipo, nome, situacao, "
                "presente, tentado_em, duracao_s, tempos) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?) "
                "ON CONFLICT (dashboard_id, id) DO UPDATE SET aba = excluded.aba, aba_ordem = excluded.aba_ordem, "
                "ordem = excluded.ordem, tipo = excluded.tipo, nome = excluded.nome, "
                "situacao = excluded.situacao, presente = 1, "
                "tentado_em = coalesce(excluded.tentado_em, dashboard_visual.tentado_em), "
                "duracao_s = excluded.duracao_s, tempos = excluded.tempos",
                (dashboard_id, visual.id, item.aba, item.aba_ordem, item.ordem, visual.tipo,
                 nome_do_visual(visual), item.situacao, item.tentado_em, item.duracao_s,
                 json.dumps(item.tempos) if item.tempos else None),
            )
            if item.relativo is not None:
                conn.execute(
                    "UPDATE dashboard_visual SET arquivo = ?, linhas = ?, bytes = ?, exportado_em = ? "
                    "WHERE dashboard_id = ? AND id = ?",
                    (item.relativo.as_posix(), item.linhas, item.bytes, item.exportado_em or momento, dashboard_id,
                     visual.id),
                )
        for temporario, relativo in resultado.prints:
            self._mover(temporario, pasta / relativo)
        for item in resultado.visuais:
            if item.temporario is not None and item.relativo is not None:
                self._mover(item.temporario, pasta / item.relativo)
        if resultado.safra is not None:
            self._gravar_safra(conn, dashboard_id, resultado.safra, pasta, momento)

    def _gravar_safra(self, conn: sqlite3.Connection, dashboard_id: str, safra: ResultadoSafra, pasta: Path,
                      momento: str) -> None:
        """A tentativa com sucesso troca os visuais da safra corrente; a que falha só registra o erro (#36)."""
        conn.execute(
            "INSERT INTO dashboard_safra (dashboard_id, controle, tentado_em) VALUES (?, ?, ?) "
            "ON CONFLICT (dashboard_id) DO UPDATE SET controle = excluded.controle, tentado_em = excluded.tentado_em",
            (dashboard_id, safra.controle, momento))
        if safra.erro:
            conn.execute("UPDATE dashboard_safra SET erro = ? WHERE dashboard_id = ?", (safra.erro, dashboard_id))
            return
        conn.execute("UPDATE dashboard_safra SET publicada = ?, referencia = ?, exportado_em = ?, erro = NULL "
                     "WHERE dashboard_id = ?", (safra.publicada, safra.referencia, momento, dashboard_id))
        conn.execute("DELETE FROM dashboard_safra_visual WHERE dashboard_id = ?", (dashboard_id,))
        for item in safra.visuais:
            conn.execute(
                "INSERT INTO dashboard_safra_visual (dashboard_id, variante, id, aba, aba_ordem, ordem, nome, "
                "situacao, arquivo, linhas, bytes, exportado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (dashboard_id, item.variante, item.visual.id, item.aba, item.aba_ordem, item.ordem,
                 nome_do_visual(item.visual), item.situacao, item.relativo.as_posix() if item.relativo else None,
                 item.linhas, item.bytes, item.exportado_em))
            if item.temporario is not None and item.relativo is not None:
                self._mover(item.temporario, pasta / item.relativo)

    @staticmethod
    def _mover(origem: Path, destino: Path) -> None:
        destino.parent.mkdir(parents=True, exist_ok=True)
        os.replace(origem, destino)

    # --- métricas ------------------------------------------------------------------
    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        visiveis = [dict(linha) for linha in conn.execute("SELECT * FROM dashboard WHERE visivel = 1 ORDER BY nome")]
        escopo = [d for d in visiveis if self.ingestao_ligada(d)]
        ids = {d["id"] for d in escopo}
        exportados = [d for d in escopo if d["exportado_em"] and not d["erro"]]
        situacoes: Counter[str] = Counter()
        com_sem_tempo: set[str] = set()
        com_aba_parada: set[str] = set()
        linhas = bytes_ = 0
        for visual in conn.execute(
                "SELECT dashboard_id, situacao, linhas, bytes FROM dashboard_visual WHERE presente = 1"):
            if visual["dashboard_id"] in ids:
                situacoes[visual["situacao"]] += 1
                if visual["situacao"] == "tempo_esgotado":
                    com_sem_tempo.add(visual["dashboard_id"])
                if visual["situacao"] == "aba_sem_exportacao":
                    com_aba_parada.add(visual["dashboard_id"])
                if visual["situacao"] == "exportado":
                    linhas += visual["linhas"] or 0
                    bytes_ += visual["bytes"] or 0
        datasets = {nome for d in escopo for nome in json.loads(d["datasets"] or "[]")}
        com_sem_desenho = [d for d in exportados if d["sem_desenho"]]

        detalhes: dict[str, Any] = {
            "dashboards": len(escopo),
            "dashboards_visiveis": len(visiveis),
            "dashboards_exportados": len(exportados),
            "visuais_exportados": situacoes["exportado"],
            "visuais_sem_menu": situacoes["sem_menu"] + situacoes["sem_csv"],
            "visuais_encobertos": situacoes["encoberto"],
            "linhas_exportadas": linhas,
            "bytes_exportados": bytes_,
            "datasets": len(datasets),
            "visuais_sem_desenho": situacoes["sem_desenho"],
            "visuais_sem_tempo": situacoes["tempo_esgotado"],
            "visuais_aba_sem_exportacao": situacoes["aba_sem_exportacao"],
            "lacunas": self._lacunas(escopo),
        }
        dias = max(DIAS_AVISO_DESATUALIZADO, math.ceil(2 * self.parametros.dias_entre_exportacoes))
        antigos = [d for d in exportados if de_iso(d["exportado_em"]) < agora - timedelta(days=dias)]
        avisos = []
        if situacoes["sem_desenho"]:
            avisos.append(
                f"{_plural(situacoes['sem_desenho'], 'visual', 'visuais')} em "
                f"{_plural(len(com_sem_desenho), 'dashboard', 'dashboards')} não "
                f"{'desenhou' if situacoes['sem_desenho'] == 1 else 'desenharam'} na tela a tempo e "
                f"{'ficou' if situacoes['sem_desenho'] == 1 else 'ficaram'} sem CSV")
        if situacoes["tempo_esgotado"]:
            sem_tempo = situacoes["tempo_esgotado"]
            avisos.append(
                f"{_plural(sem_tempo, 'visual', 'visuais')} em {_plural(len(com_sem_tempo), 'dashboard', 'dashboards')} "
                f"não {'entregou' if sem_tempo == 1 else 'entregaram'} o CSV em "
                f"{self.parametros.espera_csv_s:.0f} s e {'fica' if sem_tempo == 1 else 'ficam'} de fora; a cada "
                "exportação, um por aba é pedido de novo")
        if situacoes["aba_sem_exportacao"]:
            parados = situacoes["aba_sem_exportacao"]
            avisos.append(
                f"{_plural(parados, 'visual', 'visuais')} em {_plural(len(com_aba_parada), 'dashboard', 'dashboards')} "
                f"{'ficou' if parados == 1 else 'ficaram'} de fora sem ser {'pedido' if parados == 1 else 'pedidos'}, "
                f"porque a aba parou de entregar o CSV ({SEM_TEMPO_SEGUIDOS_ABA} visuais seguidos sem CSV no prazo); "
                "a cada exportação, um por aba é pedido de novo")
        if antigos:
            avisos.append(f"{_plural(len(antigos), 'dashboard está', 'dashboards estão')} com a última exportação "
                          f"há mais de {dias} dias")
        for safra in conn.execute("SELECT s.dashboard_id, s.erro, d.nome FROM dashboard_safra s JOIN dashboard d "
                                  "ON d.id = s.dashboard_id WHERE s.erro IS NOT NULL ORDER BY d.nome"):
            if safra["dashboard_id"] in ids:
                avisos.append(f'A safra corrente do dashboard "{safra["nome"]}" não foi exportada; fica a da última '
                              f'exportação que deu certo. {safra["erro"]}')
        if avisos:
            detalhes["avisos"] = avisos
        observacoes = []
        if situacoes:
            observacoes.append(f"{_plural(situacoes['exportado'], 'visual exportado', 'visuais exportados')} em CSV "
                               f"({_plural(linhas, 'linha', 'linhas')})")
        if detalhes["visuais_sem_menu"]:
            observacoes.append(f"{_plural(detalhes['visuais_sem_menu'], 'visual', 'visuais')} sem a opção de "
                               "exportar (o autor desligou)")
        if situacoes["encoberto"]:
            observacoes.append(f"{_plural(situacoes['encoberto'], 'visual', 'visuais')} atrás de outro visual "
                               "(um controle da aba escolhe qual aparece)")
        if len(visiveis) > len(escopo):
            observacoes.append(f"{_plural(len(visiveis) - len(escopo), 'dashboard', 'dashboards')} com a ingestão "
                               "desligada (tela Coletas)")
        if observacoes:
            detalhes["observacoes"] = observacoes
        return MetricasFonte.por_razao(len(exportados), len(escopo), "fixa", aderencia=1.0, detalhes=detalhes)

    def _lacunas(self, escopo: list[dict]) -> list[str]:
        lacunas = [f"{d['nome']}: {d['erro']}" for d in sorted(escopo, key=lambda d: d["tentado_em"] or "",
                                                              reverse=True) if d["erro"]][:LACUNAS_LISTADAS]
        aguardando = sum(1 for d in escopo if not d["exportado_em"] and not d["erro"])
        if aguardando:
            lacunas.append(
                f"{_plural(aguardando, 'dashboard aguardando', 'dashboards aguardando')} a primeira exportação "
                f"(até {self.parametros.minutos_por_sync:g} min por sincronização)")
        return lacunas

    # --- Visão operacional (tela Coletas) ---------------------------------------------------------------

    def _situacao(self, dashboard: dict, agora: datetime) -> str:
        if not self.ingestao_ligada(dashboard):
            return "desligado"
        if dashboard["erro"]:
            return "erro"
        if not dashboard["exportado_em"]:
            return "aguardando"
        if de_iso(dashboard["exportado_em"]) <= agora - self._janela():
            return "vencido"
        return "exportado"

    def _itens(self, conn: sqlite3.Connection, agora: datetime, so_id: str | None = None) -> list[dict]:
        visiveis = {linha["id"]: dict(linha) for linha in conn.execute("SELECT * FROM dashboard WHERE visivel = 1")}
        listados = [DashboardListado(d["id"], d["nome"], d["url"]) for d in visiveis.values()]
        na_fila = {d.id: posicao for posicao, d in enumerate(self.fila(listados, visiveis, agora), start=1)}
        contagens: dict[str, Counter[str]] = {i: Counter() for i in visiveis}
        for v in conn.execute(
                "SELECT dashboard_id, situacao, count(*) AS n, coalesce(sum(linhas), 0) AS linhas, "
                "coalesce(sum(bytes), 0) AS bytes, count(DISTINCT aba) AS abas FROM dashboard_visual "
                "WHERE presente = 1 GROUP BY dashboard_id, situacao"):
            if v["dashboard_id"] in contagens:
                c = contagens[v["dashboard_id"]]
                c[v["situacao"]] += v["n"]
                if v["situacao"] == "exportado":
                    c["linhas"] += v["linhas"]
                    c["bytes"] += v["bytes"]
        abas = dict(conn.execute("SELECT dashboard_id, count(DISTINCT aba) FROM dashboard_visual WHERE presente = 1 "
                                 "GROUP BY dashboard_id").fetchall())
        itens = []
        for d in visiveis.values():
            if so_id is not None and d["id"] != so_id:
                continue
            c = contagens[d["id"]]
            exportado_em = d["exportado_em"]
            itens.append({
                "id": d["id"], "nome": d["nome"], "url": d["url"],
                "situacao": self._situacao(d, agora), "na_fila": na_fila.get(d["id"]),
                "exportado_em": exportado_em,
                "valido_ate": para_iso(de_iso(exportado_em) + self._janela()) if exportado_em else None,
                "tentado_em": d["tentado_em"], "erro": d["erro"],
                "duracao_s": d["duracao_s"], "tempos": tempos_do_banco(d["tempos"]),
                "ingestao_ativa": self.ingestao_ligada(d), "ingestao_alterada_em": d["ingestao_alterada_em"],
                "ingestao_alterada_por": d["ingestao_alterada_por"], "ingestao_motivo": d["ingestao_motivo"],
                "retomada": self._resumo_retomada(d["id"], agora),
                "abas": abas.get(d["id"], 0),
                "visuais": sum(c[s] for s in SITUACOES_VISUAL),
                "csvs": c["exportado"], "linhas": c["linhas"], "bytes": c["bytes"],
                **{s: c[s] for s in SITUACOES_VISUAL if s != "exportado"},
            })
        return itens

    def _resumo_retomada(self, dashboard_id: str, agora: datetime) -> dict | None:
        """O que a tentativa anterior deixou pronto para a próxima (#28), ou None."""
        dados = Retomada.ler(pasta_da_retomada(self._pasta() / PASTA_PARCIAL, dashboard_id))
        if not self._retomada_valida(dados, agora) or not dados["visuais"]:
            return None
        situacoes = Counter(e.get("situacao") for e in dados["visuais"].values() if isinstance(e, dict))
        return {
            "visuais": sum(situacoes.values()), "exportados": situacoes["exportado"],
            "sem_tempo": situacoes["tempo_esgotado"], "iniciada_em": dados["iniciada_em"],
            "valida_ate": para_iso(de_iso(dados["iniciada_em"]) + timedelta(hours=self.parametros.horas_retomada)),
        }

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """Os dashboards visíveis, um a um, com a situação da exportação: a seção do QuickSight na tela Coletas."""
        itens = sorted(self._itens(conn, agora), key=lambda i: (
            ORDEM_SITUACAO[i["situacao"]], i["na_fila"] or 0, i["nome"].lower()))
        medidos = [i["duracao_s"] for i in itens if i["ingestao_ativa"] and i["duracao_s"] is not None]
        return {
            "parametros": {"dias_entre_exportacoes": self.parametros.dias_entre_exportacoes,
                           "minutos_por_sync": self.parametros.minutos_por_sync},
            "totais": {
                "itens": len(itens),
                "por_situacao": {s: sum(1 for i in itens if i["situacao"] == s) for s in ORDEM_SITUACAO},
                "csvs": sum(i["csvs"] for i in itens),
                "linhas": sum(i["linhas"] for i in itens),
                "sem_desenho": sum(i["sem_desenho"] for i in itens),
                "tempo_esgotado": sum(i["tempo_esgotado"] for i in itens),
                "aba_sem_exportacao": sum(i["aba_sem_exportacao"] for i in itens),
                # O ciclo completo (#27): a soma da última tentativa de cada dashboard ligado que já tem a medição.
                "duracao_ciclo_s": round(sum(medidos), 1) if medidos else None,
                "duracao_medidos": len(medidos),
                "ligados": sum(1 for i in itens if i["ingestao_ativa"]),
            },
            "itens": itens,
        }

    def item_operacional(self, conn: sqlite3.Connection, item_id: str, agora: datetime) -> dict | None:
        """Um dashboard visível com os visuais de cada aba; None se ele não existe ou sumiu da lista."""
        itens = self._itens(conn, agora, so_id=item_id)
        if not itens:
            return None
        linha = conn.execute("SELECT datasets FROM dashboard WHERE id = ?", (item_id,)).fetchone()
        abas: list[dict] = []
        for v in conn.execute(
                "SELECT id, aba, aba_ordem, ordem, tipo, nome, situacao, arquivo, linhas, bytes, exportado_em, "
                "tentado_em, duracao_s, tempos FROM dashboard_visual WHERE dashboard_id = ? AND presente = 1 "
                "ORDER BY aba_ordem, ordem", (item_id,)):
            if not abas or abas[-1]["ordem"] != v["aba_ordem"]:
                abas.append({"nome": v["aba"], "ordem": v["aba_ordem"], "visuais": []})
            abas[-1]["visuais"].append({**{chave: v[chave] for chave in (
                "id", "ordem", "tipo", "nome", "situacao", "arquivo", "linhas", "bytes", "exportado_em",
                "tentado_em", "duracao_s")}, "tempos": tempos_do_banco(v["tempos"])})
        return {"item": itens[0], "datasets": json.loads(linha["datasets"] or "[]"), "abas": abas}

    def nome_do_item(self, conn: sqlite3.Connection, item_id: str) -> str | None:
        """O nome do dashboard, para o histórico das sincronizações dizer qual foi exportado sozinho (#49)."""
        linha = conn.execute("SELECT nome FROM dashboard WHERE id = ?", (item_id,)).fetchone()
        return linha["nome"] if linha else None

    def conferir_item_forcavel(self, conn: sqlite3.Connection, item_id: str) -> None:
        """Exportar agora um dashboard só (#25) pede um dashboard visível e com a ingestão ligada."""
        linha = conn.execute("SELECT nome, visivel, ingestao_ativa FROM dashboard WHERE id = ?", (item_id,)).fetchone()
        if linha is None:
            raise ErroItemColeta(f"O dashboard '{item_id}' não existe.", "nao_encontrado")
        if not linha["visivel"]:
            raise ErroItemColeta(f"O dashboard '{linha['nome']}' não aparece mais na lista do QuickSight: não dá "
                                 "para exportá-lo.", "invalido")
        if not self.ingestao_ligada(dict(linha)):
            raise ErroItemColeta(f"A ingestão de '{linha['nome']}' está desligada: religue-a antes de exportar.",
                                 "invalido")

    def alterar_ingestao(self, conn: sqlite3.Connection, item_id: str, ativa: bool, usuario: str, motivo: str,
                         agora: datetime) -> dict:
        """Liga ou desliga a exportação de um dashboard. Desligado, ele sai da fila e da completude, e o que já foi
        exportado fica; religado, volta à fila pela validade. Quem chama faz o commit."""
        linha = conn.execute("SELECT nome, ingestao_ativa FROM dashboard WHERE id = ? AND visivel = 1",
                             (item_id,)).fetchone()
        if linha is None:
            raise ErroItemColeta(f"O dashboard '{item_id}' não existe.", "nao_encontrado")
        if bool(linha["ingestao_ativa"]) == ativa:
            raise ErroItemColeta(
                f"A ingestão de '{linha['nome']}' já está {'ligada' if ativa else 'desligada'}.", "conflito")
        conn.execute(
            "UPDATE dashboard SET ingestao_ativa = ?, ingestao_alterada_em = ?, ingestao_alterada_por = ?, "
            "ingestao_motivo = ? WHERE id = ?", (int(ativa), para_iso(agora), usuario, motivo, item_id))
        log.info("QuickSight: ingestão de %s %s por %s", linha["nome"], "ligada" if ativa else "desligada", usuario)
        return self.item_operacional(conn, item_id, agora)
