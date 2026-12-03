"""Navegador do QuickSight do Open Finance (#11): Firefox headless pelo Selenium.

O usuário IAM não tem API: tudo passa pela tela. Este módulo é o único que conhece o DOM do
QuickSight (os `data-automation-id`, conferidos em 17/11/2026) e entrega ao coletor dados
simples: dashboards, abas, visuais e o texto do CSV de cada visual.

- Perfil temporário a cada sincronização (o Selenium cria e apaga): sessão, cookie e cache
  do QuickSight não ficam no disco. Os loggers do Selenium ficam em WARNING, porque em DEBUG
  eles registram o texto digitado, e o log do geckodriver vai para o nada.
- A senha só é digitada numa página de login da AWS (o host é conferido antes).
- O "Export to CSV" monta o arquivo na própria página, num blob, e o baixa por um link com
  `download`. O navegador captura o blob nesse clique: o texto vai direto para o coletor, que
  grava em `data/`. Se o QuickSight mandar o arquivo por um download comum, ele cai na pasta
  de downloads indicada pelo coletor, também dentro de `data/`.
- A coleta nunca clica dentro de um visual, porque o clique filtra o painel. Ela só passa o
  mouse para o menu do visual aparecer.
- Trocar de aba já deixa o painel "Modified" (o QuickSight guarda a aba aberta por usuário).
  O coletor volta ao original ao abrir o dashboard, para os filtros serem os publicados, e
  de novo ao terminar.
"""

from __future__ import annotations

import logging
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

for _nome in ("selenium", "urllib3"):
    logging.getLogger(_nome).setLevel(logging.WARNING)

log = logging.getLogger(__name__)
TENTATIVAS_CONTROLE = 3      # escolhas de um valor no controle quando o painel se remonta no meio (#39)

URL_INICIAL = "https://quicksight.aws.amazon.com/"
SUFIXOS_QUICKSIGHT = ("quicksight.aws.amazon.com",)
SUFIXOS_LOGIN = ("signin.aws", "signin.aws.amazon.com")
TIPOS_SEM_DADOS = ("TEXT_BOX", "IMAGE", "CUSTOM_CONTENT", "NARRATION")
RE_DASHBOARD = re.compile(r"/dashboards/([0-9a-fA-F-]{36})")
RE_BASE_CONTA = re.compile(r"^(https://[^/]+/sn/account/[^/?#]+)")
RE_CONTEXTO = re.compile(r"^([A-Z0-9_]+)(?: - (.*))?$", re.S)
TAMANHO_PEDACO = 1_000_000
TIPO_SEM_DESENHO = "DESCONHECIDO"
# Esperas do exportar_csv, cortadas pela análise do ciclo completo da #27 (#47).
INTERVALO_ESPERA_S = 0.1        # checagem do desenho do bloco e do botão do menu (era 0,25 s)
INTERVALO_CSV_S = 0.1           # checagem da chegada do CSV (era 0,5 s)
PAUSA_FORA_DO_BLOCO_S = 0.05    # com o mouse fora do bloco, antes de voltar a ele (era 0,2 s)
INTERVALO_PARADO_S = 0.1        # o bloco parou: duas leituras seguidas iguais da posição a este intervalo,
TETO_PARADO_S = 0.3             # com este teto (era uma pausa fixa de 0,3 s depois do desenho)

MENSAGEM_LOGIN = (
    "Login no QuickSight recusado ou não concluído em {segundos} s. Confira as chaves quicksight_conta, "
    "quicksight_usuario e quicksight no cofre. O login não é repetido nesta sincronização, para não travar a conta."
)

GANCHO_CSV = """
if (!window.__sentinelaCsv) {
  window.__sentinelaCsv = [];
  const blobs = new Map();
  const criar = URL.createObjectURL;
  URL.createObjectURL = function (b) {
    const u = criar.call(this, b);
    if (b instanceof Blob) blobs.set(u, b);
    return u;
  };
  const clicar = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function () {
    const b = blobs.get(this.href);
    if (b && this.download) {
      const nome = this.download;
      b.text().then(t => window.__sentinelaCsv.push({nome: nome, texto: t}));
      return;
    }
    return clicar.call(this);
  };
}
"""

JS_POSICOES = """
return [...document.querySelectorAll('[data-automation-id=grid-block]')].map(b => {
  const r = b.getBoundingClientRect();
  if (!(r.width || r.height)) return null;
  return [b.id.replace(/^block-/, ''), Math.round(r.top + window.scrollY), Math.round(r.left + window.scrollX)];
}).filter(Boolean);
"""

# ['visual', contexto, rótulo, topo, esquerda], ['controle'] ou ['pendente', topo, esquerda]; null se o bloco sumiu
JS_BLOCO = """
const b = document.getElementById('block-' + arguments[0]);
if (!b) return null;
if (arguments[1]) b.scrollIntoView({block: 'center'});
const r = b.getBoundingClientRect();
const topo = Math.round(r.top + window.scrollY), esquerda = Math.round(r.left + window.scrollX);
const v = b.querySelector('[data-automation-id=analysis_visual]');
if (v) {
  const rotulo = document.getElementById(b.getAttribute('aria-labelledby'));
  return ['visual', v.getAttribute('data-automation-context') || '', rotulo ? rotulo.textContent.trim() : '',
          topo, esquerda];
}
if (b.querySelector('[data-automation-id=sheet_control]')) return ['controle'];
return ['pendente', topo, esquerda];
"""

JS_PENDENTES_NA_TELA = """
const altura = window.innerHeight;
return [...document.querySelectorAll('[data-automation-id=grid-block]')].filter(b => {
  const r = b.getBoundingClientRect();
  return (r.width || r.height) && r.bottom > 0 && r.top < altura &&
    !b.querySelector('[data-automation-id=analysis_visual], [data-automation-id=sheet_control]');
}).length;
"""

# A lista de valores de um controle só desenha as opções perto da tela: rola cada lista até o fim aos poucos.
JS_ROLAR_LISTAS = """
const listas = [...document.querySelectorAll('[role=listbox], ul')].filter(e => e.scrollHeight > e.clientHeight + 5
  && e.getBoundingClientRect().height > 0);
for (const l of listas) l.scrollTop = l.scrollTop + l.clientHeight * 0.8;
return listas.length;
"""

JS_RETANGULO = """
const r = arguments[0].getBoundingClientRect();
return [Math.round(r.top), Math.round(r.left), Math.round(r.width), Math.round(r.height)];
"""

JS_CARREGANDO = "return !!arguments[0].querySelector('[data-automation-id=vega-loading-indicator]');"

JS_PONTO_DO_MOUSE = """
const b = arguments[0], r = b.getBoundingClientRect();
const x = r.left + r.width / 2, y = Math.max(r.top + Math.min(r.height / 2, 40), 170);
const alvo = document.elementFromPoint(x, y);
return [x, y, !!alvo && b.contains(alvo)];
"""


class ErroQuickSight(RuntimeError):
    pass


class CsvNaoChegou(ErroQuickSight):
    """O "Export to CSV" não entregou o arquivo no prazo: a tabela é grande demais para o QuickSight gerar na página.
    A geração continua na página depois do prazo, e o CSV atrasado pode chegar no lugar do visual seguinte.
    `tempos` traz as fases até ali (#27)."""

    def __init__(self, mensagem: str, tempos: dict[str, float] | None = None) -> None:
        super().__init__(mensagem)
        self.tempos = dict(tempos or {})


class Cronometro:
    """Fases seguidas de um trabalho, pelo relógio monotônico (#27). `fase(nome)` fecha a fase que termina agora;
    a mesma fase repetida soma. `tempos` sai em segundos, com uma casa."""

    def __init__(self, relogio: Callable[[], float] = time.monotonic) -> None:
        self._relogio = relogio
        self._marca = relogio()
        self._brutos: dict[str, float] = {}

    def fase(self, nome: str) -> None:
        agora = self._relogio()
        self._brutos[nome] = self._brutos.get(nome, 0.0) + agora - self._marca
        self._marca = agora

    @property
    def tempos(self) -> dict[str, float]:
        return {nome: round(segundos, 1) for nome, segundos in self._brutos.items()}


@dataclass(frozen=True)
class DashboardListado:
    id: str
    nome: str
    url: str


@dataclass(frozen=True)
class VisualVisto:
    id: str                 # id do bloco: "<dashboard>_<visual>"
    tipo: str               # TABLE, PIVOT_TABLE, LINE_CHART...
    titulo: str | None      # título dado pelo autor
    descricao: str | None   # descrição automática do QuickSight ("Average of X by Y")
    topo: int = 0
    esquerda: int = 0
    desenhado: bool = True  # False: o bloco não desenhou na tela a tempo, e o tipo é desconhecido

    @property
    def tem_dados(self) -> bool:
        return self.desenhado and self.tipo not in TIPOS_SEM_DADOS


@dataclass(frozen=True)
class Exportacao:
    # 'exportado'; 'sem_menu' (o autor desligou o menu do visual); 'sem_csv' (menu sem "Export to CSV");
    # 'encoberto' (atrás de outro visual no mesmo lugar: um controle da aba escolhe qual aparece);
    # 'tempo_esgotado' é do coletor, quando o navegador levanta CsvNaoChegou
    situacao: str
    texto: str | None = None
    # Fases do visual (#27), em segundos: 'desenho' (até o bloco desenhar na tela, terminar de carregar, #45, e parar,
    # #47), 'menu' (até o "Export to CSV" aparecer), 'csv' (do clique até o texto chegar) e 'leitura'. Só as fases por
    # onde ele passou; o pedido repetido do CSV sem cabeçalho (#45) soma nas mesmas fases.
    tempos: dict[str, float] = field(default_factory=dict)


def csv_sem_cabecalho(texto: str | None) -> bool:
    """A primeira linha em branco e linhas de dado depois: a tabela foi exportada antes de terminar de carregar (#45).
    A tabela vazia (só a linha em branco) não conta: ela vem assim mesmo carregada."""
    if not texto:
        return False
    primeira, _, resto = texto.lstrip("\ufeff").partition("\n")
    return not primeira.strip(' \r\t,"') and bool(resto.strip())


def host_permitido(url: str, sufixos: tuple[str, ...]) -> bool:
    partes = urlsplit(url)
    host = (partes.hostname or "").lower()
    return partes.scheme == "https" and any(host == s or host.endswith("." + s) for s in sufixos)


def ler_visual(bloco_id: str, contexto: str, rotulo: str, topo: int = 0, esquerda: int = 0) -> VisualVisto:
    """O contexto é "TIPO - Título" (ou só "TIPO" sem título); o rótulo é "Tipo legível, descrição"."""
    achado = RE_CONTEXTO.match(contexto.strip())
    tipo = achado.group(1) if achado else (contexto.strip() or "DESCONHECIDO")
    titulo = (achado.group(2) or "").strip() if achado else ""
    descricao = rotulo.split(", ", 1)[1].strip() if ", " in rotulo else ""
    return VisualVisto(bloco_id, tipo, titulo or None, descricao or None, topo, esquerda)


class NavegadorQuickSight:
    """Abre o Firefox no `abrir` (ou usa o `driver` recebido) e o fecha no `fechar`."""

    def __init__(
        self,
        *,
        driver: Any = None,
        pasta_downloads: Path | None = None,
        url_inicial: str = URL_INICIAL,
        sufixos_quicksight: tuple[str, ...] = SUFIXOS_QUICKSIGHT,
        sufixos_login: tuple[str, ...] = SUFIXOS_LOGIN,
        espera_menu: float = 3.0,
        espera_csv: float = 180.0,
        espera_pagina: float = 90.0,
        espera_bloco: float = 20.0,
        espera_carga: float = 30.0,
    ) -> None:
        self._d = driver
        self._proprio = driver is None
        self.pasta_downloads = pasta_downloads
        self.url_inicial = url_inicial
        self.sufixos_quicksight = sufixos_quicksight
        self.sufixos_login = sufixos_login
        self.espera_menu = espera_menu
        self.espera_csv = espera_csv
        self.espera_pagina = espera_pagina
        self.espera_bloco = espera_bloco
        self.espera_carga = espera_carga
        self.base: str | None = None

    # --- ciclo de vida ---------------------------------------------------------
    def abrir(self) -> None:
        if self._d is not None:
            return
        from selenium import webdriver
        from selenium.webdriver.firefox.options import Options
        from selenium.webdriver.firefox.service import Service

        opcoes = Options()
        opcoes.add_argument("-headless")
        opcoes.set_preference("intl.accept_languages", "en-US, en")
        if self.pasta_downloads is not None:
            self.pasta_downloads.mkdir(parents=True, exist_ok=True)
            opcoes.set_preference("browser.download.folderList", 2)
            opcoes.set_preference("browser.download.dir", str(self.pasta_downloads.resolve()))
            opcoes.set_preference("browser.download.useDownloadDir", True)
            opcoes.set_preference("browser.download.always_ask_before_handling_new_types", False)
            opcoes.set_preference("browser.helperApps.neverAsk.saveToDisk",
                                  "text/csv,application/csv,application/octet-stream,application/vnd.ms-excel")
        try:
            self._d = webdriver.Firefox(options=opcoes, service=Service(log_output=subprocess.DEVNULL))
        except Exception as erro:
            raise ErroQuickSight(
                f"Não foi possível abrir o Firefox headless ({type(erro).__name__}). Confira se o Firefox está "
                "instalado e se o geckodriver já foi baixado pelo Selenium.") from None
        self._d.set_window_size(1600, 1000)
        self._d.set_page_load_timeout(120)

    def fechar(self) -> None:
        if self._d is not None and self._proprio:
            try:
                self._d.quit()
            except Exception:
                log.warning("O Firefox do QuickSight não fechou direito", exc_info=True)
            self._d = None

    def vivo(self) -> bool:
        """O Firefox ainda responde? Depois de uma falha, separa o erro do dashboard do navegador que fechou
        (o earlyoom encerra o Firefox quando falta memória, e aí todo comando seguinte falha)."""
        if self._d is None:
            return False
        from selenium.common.exceptions import UnexpectedAlertPresentException

        try:
            self._d.execute_script("return 1")
        except UnexpectedAlertPresentException:
            return True
        except Exception:
            return False
        return True

    def __enter__(self) -> NavegadorQuickSight:
        self.abrir()
        return self

    def __exit__(self, *_: object) -> None:
        self.fechar()

    # --- utilitários ------------------------------------------------------------
    @property
    def driver(self) -> Any:
        if self._d is None:
            raise ErroQuickSight("O navegador do QuickSight não foi aberto")
        return self._d

    def _ir(self, url: str) -> None:
        if not host_permitido(url, self.sufixos_quicksight):
            raise ErroQuickSight(f"Endereço fora do QuickSight recusado: {urlsplit(url).hostname}")
        self.driver.get(url)

    def _esperar(self, condicao: Callable[[], Any], segundos: float, intervalo: float = 0.4) -> Any:
        """Devolve o primeiro valor verdadeiro da condição, ou None quando o tempo acaba."""
        fim = time.monotonic() + segundos
        while True:
            try:
                valor = condicao()
            except Exception:
                valor = None
            if valor:
                return valor
            if time.monotonic() >= fim:
                return None
            time.sleep(intervalo)

    def _visiveis(self, seletor: str, dentro: Any = None) -> list[Any]:
        """Os elementos do seletor que estão na tela. O que sumiu entre a busca e a pergunta (a página se remontando:
        "stale") não está na tela e fica de fora."""
        from selenium.common.exceptions import StaleElementReferenceException
        from selenium.webdriver.common.by import By

        raiz = dentro if dentro is not None else self.driver
        visiveis = []
        for elemento in raiz.find_elements(By.CSS_SELECTOR, seletor):
            try:
                if elemento.is_displayed():
                    visiveis.append(elemento)
            except StaleElementReferenceException:
                continue
        return visiveis

    def _mover(self, x: float, y: float) -> None:
        from selenium.webdriver.common.actions.action_builder import ActionBuilder

        acao = ActionBuilder(self.driver)
        acao.pointer_action.move_to_location(max(int(x), 1), max(int(y), 1))
        acao.perform()

    def _tecla_esc(self) -> None:
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.keys import Keys

        ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()

    def _fechar_avisos(self) -> None:
        """Fecha os avisos ("Your CSV is ready") e o diálogo de novidades, que tampam os botões."""
        for botao in self._visiveis("#alertCloseButton"):
            try:
                botao.click()
            except Exception:
                pass
        for dialogo in self._visiveis("[role=dialog]"):
            for botao in self._visiveis("button", dialogo):
                rotulo = (botao.get_attribute("aria-label") or botao.text or "").strip().lower()
                if rotulo in ("close", "fechar", "jump in"):
                    try:
                        botao.click()
                        break
                    except Exception:
                        pass

    def _clicar(self, elemento: Any) -> None:
        """Clique no botão; se um aviso ou outro elemento estiver por cima, ou se o elemento ainda não puder vir
        para a tela (a barra de abas se remontando; em 17/11/2026, "could not be scrolled into view" numa aba),
        fecha os avisos e tenta de novo.

        Na terceira vez o clique vai direto ao elemento (JavaScript). Só é usado em botões, abas e itens
        de menu, nunca dentro do gráfico, onde o clique filtraria o painel.
        """
        from selenium.common.exceptions import ElementClickInterceptedException, ElementNotInteractableException

        for _tentativa in range(2):
            try:
                elemento.click()
                return
            except (ElementClickInterceptedException, ElementNotInteractableException):
                self._fechar_avisos()
                time.sleep(0.5)
        self.driver.execute_script("arguments[0].click()", elemento)

    def _esperar_parado(self, bloco: Any) -> None:
        """Espera o bloco parar depois de vir para a tela: duas leituras seguidas iguais da posição e do tamanho,
        a INTERVALO_PARADO_S, até TETO_PARADO_S (#47). O ponto do mouse sai de um bloco ainda em movimento."""
        fim = time.monotonic() + TETO_PARADO_S
        anterior = self.driver.execute_script(JS_RETANGULO, bloco)
        while time.monotonic() < fim:
            time.sleep(INTERVALO_PARADO_S)
            atual = self.driver.execute_script(JS_RETANGULO, bloco)
            if atual == anterior:
                return
            anterior = atual

    def _aviso_de_erro(self) -> str | None:
        for aviso in self._visiveis(".MuiAlert-standardError, .MuiAlert-filledError"):
            texto = aviso.text.strip()
            if texto:
                return texto[:200]
        return None

    # --- login e lista ----------------------------------------------------------
    def entrar(self, conta: str, usuario: str, senha: Callable[[], str]) -> str:
        """Uma única tentativa. Devolve a base da conta (`https://<região>.../sn/account/<conta>`)."""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.common.keys import Keys

        d = self.driver
        self._ir(self.url_inicial)
        campo = self._esperar(lambda: self._visiveis("#account-name-input"), 60)
        if not campo:
            raise ErroQuickSight("A tela de login do QuickSight não abriu em 60 s")
        campo[0].send_keys(conta)
        d.find_element(By.ID, "account-name-submit-button").click()
        campo = self._esperar(lambda: self._visiveis("#username-input"), 60)
        if not campo:
            raise ErroQuickSight("O QuickSight não aceitou o nome da conta (chave quicksight_conta no cofre)")
        campo[0].send_keys(usuario)
        d.find_element(By.ID, "username-submit-button").click()
        campo = self._esperar(lambda: self._visiveis("input[type=password]"), 60)
        if not campo:
            raise ErroQuickSight("A tela de senha da AWS não abriu (chave quicksight_usuario no cofre)")
        if not host_permitido(d.current_url, self.sufixos_login):
            raise ErroQuickSight(
                f"A senha seria digitada fora da página de login da AWS ({urlsplit(d.current_url).hostname}); "
                "login interrompido")
        campo[0].send_keys(senha())
        campo[0].send_keys(Keys.ENTER)
        segundos = 90

        def na_conta() -> str | None:
            url = d.current_url
            achado = RE_BASE_CONTA.match(url)
            return achado.group(1) if achado and host_permitido(url, self.sufixos_quicksight) else None

        base = self._esperar(na_conta, segundos, intervalo=1.0)
        if not base:
            raise ErroQuickSight(MENSAGEM_LOGIN.format(segundos=segundos))
        self.base = base
        return base

    def listar_dashboards(self) -> list[DashboardListado]:
        if self.base is None:
            raise ErroQuickSight("Lista de dashboards pedida antes do login")
        self._ir(self.base + "/start/dashboards")
        seletor = "a[href*='/dashboards/']"
        if not self._esperar(lambda: self.driver.find_elements("css selector", seletor), self.espera_pagina):
            raise ErroQuickSight("A lista de dashboards não carregou; o usuário perdeu o acesso ou a tela mudou")
        vistos: dict[str, DashboardListado] = {}
        for _pagina in range(100):
            parado = 0
            while parado < 3:
                antes = len(vistos)
                for link in self.driver.find_elements("css selector", seletor):
                    achado = RE_DASHBOARD.search(link.get_attribute("href") or "")
                    nome = (link.get_attribute("title") or link.text or "").strip()
                    if achado and nome:
                        dashboard_id = achado.group(1).lower()
                        vistos.setdefault(dashboard_id, DashboardListado(
                            dashboard_id, nome, f"{self.base}/dashboards/{dashboard_id}"))
                rolou = self.driver.execute_script(
                    "const w = document.querySelector('.MuiDataGrid-window, .MuiDataGrid-virtualScroller');"
                    "if (!w) return false; const a = w.scrollTop; w.scrollTop = a + w.clientHeight * 0.8;"
                    "return w.scrollTop > a;")
                parado = 0 if (rolou or len(vistos) > antes) else parado + 1
                time.sleep(0.4)
            proxima = [b for b in self.driver.find_elements(
                "css selector", "button[aria-label='Go to next page']")
                if b.is_enabled() and b.get_attribute("aria-disabled") != "true"]
            if not proxima:
                break
            proxima[0].click()
            time.sleep(2)
        if not vistos:
            raise ErroQuickSight("A lista de dashboards veio vazia; o usuário perdeu o acesso ou a tela mudou")
        return sorted(vistos.values(), key=lambda dashboard: (dashboard.nome.lower(), dashboard.id))

    # --- dashboard --------------------------------------------------------------
    def abrir_dashboard(self, url: str) -> None:
        self._ir(url)
        if not self._esperar(lambda: self.driver.find_elements("css selector", "[data-automation-id=grid-block]"),
                             self.espera_pagina):
            raise ErroQuickSight(f"O dashboard não carregou em {self.espera_pagina:.0f} s")
        time.sleep(1)
        self._fechar_avisos()
        if not self.voltar_ao_original():
            self._esperar_blocos()
        self.driver.execute_script(GANCHO_CSV)

    def voltar_ao_original(self) -> bool:
        """Clica em "Reset to original" quando o painel está alterado. Devolve se havia o que desfazer."""
        botao = self.driver.find_elements("css selector", "[data-automation-id=analysis_navbar_reset]")
        if not botao or not botao[0].is_enabled():
            return False
        self._clicar(botao[0])
        if not self._esperar(lambda: not botao[0].is_enabled(), 15):
            raise ErroQuickSight("O dashboard não voltou ao original em 15 s")
        self._esperar_blocos()
        return True

    def _valor_do_controle(self, controle: str) -> Any:
        from selenium.common.exceptions import StaleElementReferenceException

        for valor in self.driver.find_elements("css selector", "[data-automation-id=sheet_control_value]"):
            try:
                if (valor.get_attribute("data-automation-context") or "").strip() == controle and valor.is_displayed():
                    return valor
            except StaleElementReferenceException:
                continue
        return None

    def _opcoes_visiveis(self) -> dict[str, Any]:
        """As opções da lista na tela, pelo texto; a que sumiu no meio (a lista virtual redesenhando) fica de fora."""
        from selenium.common.exceptions import StaleElementReferenceException

        opcoes = {}
        for opcao in self._visiveis("[role=option]"):
            try:
                texto = (opcao.text or "").strip()
            except StaleElementReferenceException:
                continue
            if texto:
                opcoes[texto] = opcao
        return opcoes

    def escolher_no_controle(self, controle: str, valor: str | None = None) -> tuple[str, str]:
        """Escolhe um valor no controle de lista da aba (#36): o `valor` pedido ou, sem ele, o maior em ordem de texto
        entre os que começam por dígito (nas datas aaaa-mm-dd, o mais novo; um "Select all" fica de fora). Devolve (o
        valor que estava, o escolhido).

        Os controles ficam na barra Controls, recolhida no alto da aba; a lista de valores é virtual (só desenha as
        opções perto da tela) e tem uma caixa de busca. A escolha vale para o dashboard todo, até o "Reset to
        original" (`voltar_ao_original`, que `abrir_dashboard` também faz).

        O controle ou a opção que some no meio da escolha (o painel se remontando depois da troca anterior: "stale",
        em 19/11/2026, no terceiro valor do Item Monitorado do [BSC] Produtos) recomeça a escolha, até
        `TENTATIVAS_CONTROLE` vezes; o valor que estava é o da primeira tentativa.
        """
        from selenium.common.exceptions import StaleElementReferenceException

        antes: list[str] = []
        for tentativa in range(1, TENTATIVAS_CONTROLE):
            try:
                alvo = self._escolher_uma_vez(controle, valor, antes)
                return antes[0], alvo
            except StaleElementReferenceException:
                log.info("QuickSight: o controle '%s' se remontou durante a escolha; tentando de novo (%s de %s)",
                         controle, tentativa + 1, TENTATIVAS_CONTROLE)
                self._tecla_esc()
                time.sleep(1)
        alvo = self._escolher_uma_vez(controle, valor, antes)
        return antes[0], alvo

    def _escolher_uma_vez(self, controle: str, valor: str | None, antes: list[str]) -> str:
        """Uma tentativa de `escolher_no_controle`; guarda em `antes` o valor que estava, só na primeira."""
        self.driver.execute_script("window.scrollTo(0, 0)")
        campo = self._valor_do_controle(controle)
        if campo is None:
            for botao in self._visiveis("[data-automation-id=sheet-control-panel-toggle-expand]"):
                self._clicar(botao)
            campo = self._esperar(lambda: self._valor_do_controle(controle), 15)
        if campo is None:
            raise ErroQuickSight(f"O controle '{controle}' não está na aba")
        atual = (campo.text or "").strip()
        if not antes:
            antes.append(atual)
        self._clicar(campo)
        if not self._esperar(self._opcoes_visiveis, 10):
            self._tecla_esc()
            raise ErroQuickSight(f"A lista do controle '{controle}' não abriu em 10 s")
        vistas: set[str] = set()
        parado = 0
        while parado < 3 and len(vistas) < 1000:
            antes = len(vistas)
            vistas.update(self._opcoes_visiveis())
            self.driver.execute_script(JS_ROLAR_LISTAS)
            time.sleep(0.5)
            parado = parado + 1 if len(vistas) == antes else 0
        datas = [vista for vista in vistas if vista[:1].isdigit()]
        alvo = valor if valor is not None else max(datas or vistas)
        if alvo == atual:
            self._tecla_esc()
            return alvo
        opcao = self._opcoes_visiveis().get(alvo)
        if opcao is None:
            for busca in self._visiveis("input[placeholder='Search value'], input[placeholder='Pesquisar valor']"):
                busca.send_keys(alvo)
            opcao = self._esperar(lambda: self._opcoes_visiveis().get(alvo), 10)
        if opcao is None:
            self._tecla_esc()
            raise ErroQuickSight(f"O valor '{alvo}' não está na lista do controle '{controle}'")
        self._clicar(opcao)
        trocado = self._esperar(
            lambda: (lambda c: c is not None and (c.text or "").strip() == alvo)(self._valor_do_controle(controle)), 30)
        if self._visiveis("[role=option]"):
            self._tecla_esc()
        if not trocado:
            raise ErroQuickSight(f"O controle '{controle}' não ficou em '{alvo}' em 30 s")
        self._esperar_blocos()
        return alvo

    def abas(self) -> list[str]:
        """Nomes das abas na ordem da barra. Dashboard de uma aba só não mostra a barra: lista vazia."""
        return [
            (aba.get_attribute("textContent") or "").strip()
            for aba in self.driver.find_elements("css selector", "[role=tab].sheet-tab")
        ]

    def ir_para_aba(self, indice: int, nome: str) -> None:
        abas = self.driver.find_elements("css selector", "[role=tab].sheet-tab")
        if indice >= len(abas) or (abas[indice].get_attribute("textContent") or "").strip() != nome:
            raise ErroQuickSight(f"A aba '{nome}' não está mais na barra do dashboard")
        if abas[indice].get_attribute("aria-selected") != "true":
            self.driver.execute_script("arguments[0].scrollIntoView({block: 'nearest', inline: 'center'})",
                                       abas[indice])
            self._clicar(abas[indice])
            selecionada = self._esperar(
                lambda: self.driver.find_elements("css selector", "[role=tab].sheet-tab")[indice]
                .get_attribute("aria-selected") == "true", 30)
            if not selecionada:
                raise ErroQuickSight(f"A aba '{nome}' não abriu em 30 s")
            time.sleep(1)
            self._esperar_blocos()
        self.driver.execute_script(GANCHO_CSV)

    def _esperar_blocos(self, segundos: float = 30.0) -> None:
        """Espera a aba montar os blocos: o número deles fica igual por 2 s (a troca de aba e o reset remontam)."""
        fim = time.monotonic() + segundos
        anterior, desde = -1, time.monotonic()
        while time.monotonic() < fim:
            atual = len(self.driver.execute_script(JS_POSICOES))
            if atual != anterior:
                anterior, desde = atual, time.monotonic()
            elif atual and time.monotonic() - desde >= 2:
                return
            time.sleep(0.5)
        log.info("Os blocos da aba não se firmaram em %.0f s; seguindo com %s", segundos, anterior)

    def blocos(self) -> list[str]:
        """Ids dos blocos da aba (visuais, controles e espaços), de cima para baixo e da esquerda para a direita.

        O QuickSight só desenha o bloco que está perto da tela e apaga o que sai dela. Por isso a aba é
        percorrida bloco a bloco (`ver_bloco`), e o visual é exportado enquanto está na tela.
        """
        posicoes = self.driver.execute_script(JS_POSICOES)
        return [bloco_id for bloco_id, _, _ in sorted(posicoes, key=lambda p: (p[1], p[2], p[0]))]

    def ver_bloco(self, bloco_id: str) -> VisualVisto | None:
        """Traz o bloco para a tela e espera o desenho por até `espera_bloco`.

        Devolve None para o controle de filtro (não é visual) e um `VisualVisto` com `desenhado=False`
        para o bloco que não desenhou a tempo.
        """
        inicio = time.monotonic()
        lido = self.driver.execute_script(JS_BLOCO, bloco_id, True)
        passo = 0
        while True:
            if lido is None:
                raise ErroQuickSight("Um bloco sumiu da aba durante a coleta")
            if lido[0] == "visual":
                return ler_visual(bloco_id, *lido[1:])
            if lido[0] == "controle":
                return None
            if time.monotonic() - inicio >= self.espera_bloco:
                log.info("Bloco %s não desenhou em %.0f s na tela", bloco_id, self.espera_bloco)
                return VisualVisto(bloco_id, TIPO_SEM_DESENHO, None, None, lido[1], lido[2], desenhado=False)
            time.sleep(0.25)
            passo += 1
            lido = self.driver.execute_script(JS_BLOCO, bloco_id, passo % 8 == 0)

    def exportar_csv(self, visual_id: str, espera_menu: float | None = None) -> Exportacao:
        """Exporta o CSV do visual que está na tela. `espera_menu` troca, só neste visual, a espera do botão do menu:
        o coletor dá uma curta ao visual que estava sem menu (#47).

        A tabela exportada antes de terminar de carregar vem com a primeira linha em branco, sem o cabeçalho, e às
        vezes com larguras desiguais (#45). Por isso o pedido espera o visual carregar e, se o CSV vier com dados e sem
        cabeçalho mesmo assim, espera de novo e pede outra vez, uma vez só.
        """
        from selenium.webdriver.common.by import By

        d = self.driver
        cronometro = Cronometro()
        bloco = d.find_element(By.ID, "block-" + visual_id)
        self._fechar_avisos()
        d.execute_script("arguments[0].scrollIntoView({block: 'center'})", bloco)
        if not self._esperar(lambda: bloco.find_elements("css selector", "[data-automation-id=analysis_visual]"),
                             self.espera_bloco, intervalo=INTERVALO_ESPERA_S):
            raise ErroQuickSight(f"O visual não desenhou na tela em {self.espera_bloco:.0f} s para exportar")
        self._esperar_carga(bloco, visual_id)
        self._esperar_parado(bloco)
        x, y, alcancavel = d.execute_script(JS_PONTO_DO_MOUSE, bloco)
        cronometro.fase("desenho")
        if not alcancavel:
            return Exportacao("encoberto", tempos=cronometro.tempos)
        espera = self.espera_menu if espera_menu is None else espera_menu
        exportacao = self._pedir_csv(bloco, x, y, espera, cronometro)
        if exportacao.situacao == "exportado" and csv_sem_cabecalho(exportacao.texto):
            log.info("O CSV do visual %s veio sem cabeçalho; esperando a tabela carregar e pedindo de novo", visual_id)
            self._esperar_carga(bloco, visual_id)
            cronometro.fase("desenho")
            exportacao = self._pedir_csv(bloco, x, y, espera, cronometro)
        return exportacao

    def _esperar_carga(self, bloco: Any, visual_id: str) -> None:
        """Espera o visual terminar de carregar: o QuickSight mostra o `vega-loading-indicator` enquanto busca os
        dados, e a tabela exportada nesse meio tempo vem sem o cabeçalho (#45). Depois de `espera_carga`, segue."""
        if not self.driver.execute_script(JS_CARREGANDO, bloco):
            return
        if not self._esperar(lambda: not self.driver.execute_script(JS_CARREGANDO, bloco), self.espera_carga,
                             intervalo=INTERVALO_ESPERA_S):
            log.info("O visual %s ainda carregava depois de %.0f s; exportando assim mesmo", visual_id,
                     self.espera_carga)

    def _pedir_csv(self, bloco: Any, x: float, y: float, espera_menu: float, cronometro: Cronometro) -> Exportacao:
        """Passa o mouse no visual, abre o menu e pede o "Export to CSV". O texto chega pelo gancho do blob ou, se o
        QuickSight mandar um download comum, pela pasta de downloads."""
        d = self.driver
        self._mover(5, 5)
        time.sleep(PAUSA_FORA_DO_BLOCO_S)
        self._mover(x, y)
        botao = self._esperar(
            lambda: self._visiveis("[data-automation-id=analysis_visual_dropdown_menu_button]", bloco),
            espera_menu, intervalo=INTERVALO_ESPERA_S)
        if not botao:
            cronometro.fase("menu")
            return Exportacao("sem_menu", tempos=cronometro.tempos)
        self._clicar(botao[0])
        item = self._esperar(lambda: self._visiveis("[data-automation-id=dashboard_visual_dropdown_export]"), 3)
        if not item:
            self._tecla_esc()
            cronometro.fase("menu")
            return Exportacao("sem_csv", tempos=cronometro.tempos)
        d.execute_script(GANCHO_CSV)
        recebidos = d.execute_script("return window.__sentinelaCsv.length")
        arquivos = self._arquivos_baixados()
        cronometro.fase("menu")
        self._clicar(item[0])
        fim = time.monotonic() + self.espera_csv
        while True:
            if d.execute_script("return window.__sentinelaCsv.length") > recebidos:
                cronometro.fase("csv")
                texto = self._ler_csv(recebidos)
                break
            novo = self._arquivo_novo(arquivos)
            if novo is not None:
                cronometro.fase("csv")
                texto = novo.read_text(encoding="utf-8-sig", errors="replace")
                novo.unlink()
                break
            erro = self._aviso_de_erro()
            if erro:
                raise ErroQuickSight(f"O QuickSight recusou a exportação: {erro}")
            if time.monotonic() >= fim:
                cronometro.fase("csv")
                raise CsvNaoChegou(f"O CSV não chegou em {self.espera_csv:.0f} s", cronometro.tempos)
            time.sleep(INTERVALO_CSV_S)
        self._fechar_avisos()
        cronometro.fase("leitura")
        return Exportacao("exportado", texto, cronometro.tempos)

    def _ler_csv(self, indice: int) -> str:
        tamanho = self.driver.execute_script("return window.__sentinelaCsv[arguments[0]].texto.length", indice)
        pedacos = [
            self.driver.execute_script(
                "return window.__sentinelaCsv[arguments[0]].texto.slice(arguments[1], arguments[2])",
                indice, inicio, inicio + TAMANHO_PEDACO)
            for inicio in range(0, tamanho, TAMANHO_PEDACO)
        ]
        self.driver.execute_script("window.__sentinelaCsv[arguments[0]].texto = ''", indice)
        return "".join(pedacos)

    def _arquivos_baixados(self) -> set[Path]:
        if self.pasta_downloads is None or not self.pasta_downloads.exists():
            return set()
        return set(self.pasta_downloads.iterdir())

    def _arquivo_novo(self, antes: set[Path]) -> Path | None:
        for arquivo in self._arquivos_baixados() - antes:
            if not arquivo.name.endswith(".part") and arquivo.stat().st_size > 0:
                return arquivo
        return None

    def datasets(self) -> list[str] | None:
        """Nomes dos datasets do painel "View Data". None se o painel não existir ou não abrir."""
        botao = self.driver.find_elements("css selector", "[data-automation-id=dashboard_navbar_datatsetModal_button]")
        if not botao:
            return None
        try:
            self._fechar_avisos()
            botao[0].click()
            cartoes = self._esperar(lambda: self._visiveis("[data-automation-id=dashboard-dataset-card]"), 15)
            nomes = [c.text.strip().split("\n")[0].strip() for c in cartoes or []]
            for fechar in self._visiveis("[data-automation-id=vega_right_pane_close]"):
                fechar.click()
            return [n for n in nomes if n] or None
        except Exception:
            log.info("Painel de datasets não abriu", exc_info=True)
            return None

    def print_png(self) -> bytes:
        """Print da aba a partir do topo, depois de os blocos da tela desenharem (até 15 s).

        Os blocos fora da tela podem sair em branco: o QuickSight só desenha o que está perto dela.
        """
        self.driver.execute_script("window.scrollTo(0, 0)")
        self._esperar(lambda: self.driver.execute_script(JS_PENDENTES_NA_TELA) == 0, 15, intervalo=0.5)
        try:
            return self.driver.get_full_page_screenshot_as_png()
        except Exception:
            return self.driver.get_screenshot_as_png()
