# Guia 03: exportar os dashboards do QuickSight

Este guia ensina uma LLM a implementar, do zero, a exportação dos dashboards do QuickSight do Open Finance Brasil para o Dream Bank. O v1 faz isso hoje em Python com Selenium e Firefox sem interface gráfica. O núcleo novo é .NET 10; a exportação pode ficar em qualquer linguagem, desde que produza a saída do contrato.

- **O que entregar** (campos, enums, arquivos, vigilância) está em `contracts/QS-obter-quicksight.md`. Este guia não repete os schemas: cita o contrato pela seção, por exemplo "contrato, Saída".
- **Como chegar lá** e **por que cada passo existe** é o que este guia ensina. Os trechos de código são exemplos em Python (Selenium) ou pseudocódigo. Onde .NET muda algo, há uma nota "Em .NET".
- O conhecimento caro está no DOM do QuickSight (seletores `data-automation-id`, o que o QuickSight apaga da tela, como o CSV nasce na página). Esses trechos de JavaScript foram copiados do v1 e devem ser mantidos como estão até que o DOM mude.
- Tudo o que vem dos painéis é material confidencial (contrato, "Material confidencial"). Nada de CSV, PNG ou texto de visual vai para Git, log, issue ou conversa. Só nomes de dashboards e de abas podem aparecer em código e documentação.

## 1. O que você vai construir

Um componente que, dado o endereço inicial do QuickSight e uma credencial de três valores (conta, usuário IAM, senha), faz isto:

1. Entra pela tela de login da AWS, uma única vez por coleta.
2. Lista os dashboards visíveis (`list_dashboards`).
3. Para cada dashboard pedido, abre o painel, percorre as abas e os blocos, e exporta o CSV de cada visual com dados, mais um print (PNG) de cada aba (`export_dashboard`).
4. Grava tudo num **staging** e só promove o dashboard para a pasta definitiva quando ele termina inteiro. Escreve `inventory.json` e, por dashboard, `export.json` (contrato, Saída).
5. Para dois dashboards configurados, repete a exportação de alguns visuais com a "safra corrente" escolhida num controle (contrato, "Safra corrente").

O componente **não** decide o que exportar nem quando (fila, validade de 7 dias, orçamento de 30 minutos): isso é do núcleo (contrato, "Semântica"). Ele só recebe uma lista de `dashboard_ids` e o orçamento restante. O passo 18 mostra o que o componente precisa expor para o núcleo aplicar a fila.

### Pré-requisitos

- **Navegador headless.** O v1 usa Firefox com Selenium e geckodriver. Qualquer navegador serve se permitir (a) executar JavaScript na página, (b) mover o mouse até coordenadas, (c) clicar em elementos e (d) tirar print da página inteira. Mantenha o idioma da interface em inglês (`intl.accept_languages = "en-US, en"` no v1): os textos "Export to CSV", "Reset to original" e o placeholder "Search value" dependem disso.
- **Janela de 1600 x 1000** e prazo de carregamento de página de 120 s (valores do v1).
- **Cofre.** A credencial `quicksight` traz conta, usuário e senha (contrato, "Entrada"). A senha é lida do cofre só no instante de digitar (no v1, o login recebe uma função que devolve a senha, não o texto). Nunca vai para log, exceção ou arquivo.
- **Memória.** A máquina do projeto tem 7,6 GB e o Firefox com painéis grandes já foi encerrado pelo `earlyoom` (contrato, "Memória"). Antes de rodar uma coleta real, libere memória e não rode nada pesado ao lado (build, Docker, modelos). Veja o passo 17.
- **Perfil temporário.** Cada coleta usa um perfil novo, que some no fim. Sessão, cookie e cache do QuickSight não ficam em disco.
- **Credencial só em memória e uma única tentativa de login.** Uma senha errada repetida trava a conta.

### Vocabulário

| Termo | Significado |
|---|---|
| bloco | `[data-automation-id=grid-block]`: uma célula da grade da aba. Pode ser visual, controle de filtro ou espaço. |
| visual | O gráfico ou a tabela dentro do bloco: `[data-automation-id=analysis_visual]`. |
| base da conta | `https://<host>/sn/account/<conta>`; todas as URLs partem dela. |
| staging | Pasta de preparo do dashboard em andamento (`<export_root>/.staging/<dashboard_id>/`). |
| retomada | Reaproveitar, na tentativa seguinte, o que a anterior já custou ao QuickSight. |

---

## 2. Passo a passo

Os passos são numerados na ordem em que o código os executa. A seção 4 reorganiza em marcos de implementação.

### Passo 1: sessão, perfil e preferências do navegador

**Objetivo.** Abrir um navegador headless limpo, com idioma em inglês e, como plano B, uma pasta de downloads controlada.

**Como fazer.**

```python
# exemplo (Selenium, Python)
opcoes = Options()
opcoes.add_argument("-headless")
opcoes.set_preference("intl.accept_languages", "en-US, en")
# plano B: se o QuickSight mandar o CSV como download comum
opcoes.set_preference("browser.download.folderList", 2)
opcoes.set_preference("browser.download.dir", str(pasta_downloads))
opcoes.set_preference("browser.download.useDownloadDir", True)
opcoes.set_preference("browser.download.always_ask_before_handling_new_types", False)
opcoes.set_preference("browser.helperApps.neverAsk.saveToDisk",
    "text/csv,application/csv,application/octet-stream,application/vnd.ms-excel")
driver = webdriver.Firefox(options=opcoes, service=Service(log_output=subprocess.DEVNULL))
driver.set_window_size(1600, 1000)
driver.set_page_load_timeout(120)
```

- A pasta de downloads fica **dentro** de `export_root` (contrato, parâmetro `browser_download_dir`) e é apagada a cada coleta.
- O log do geckodriver vai para o nada. Os loggers do cliente de automação ficam em nível de aviso: em nível de depuração, o cliente registra o texto digitado, inclusive a senha.
- Se o navegador não abrir, devolva um erro que diga só "não foi possível abrir o navegador (tipo da exceção)", sem despejar a pilha.

**Por quê.**
- O contrato exige perfil temporário e log em aviso (contrato, "Autenticação").
- O idioma fixo evita que o QuickSight traduza os rótulos que o código procura por texto.
- O plano B existe porque o v1 foi escrito para aceitar os dois caminhos do CSV (passo 10), mas em produção o caminho normal é o Blob.

**Como saber que deu certo.** O navegador abre sem janela, `execute_script("return 1")` devolve 1 e o tamanho da janela é 1600 x 1000.

**Se falhar.**
- *Exceção ao abrir.* Causa: navegador ou driver ausente. Instale o Firefox e deixe o driver ser baixado pela biblioteca.
- *Máquina trava ao abrir.* Causa: pouca memória. Pare outros processos pesados.

**Em .NET.** Com `Selenium.WebDriver`, use `FirefoxOptions` (`AddArgument("-headless")`, `SetPreference(...)`) e `FirefoxDriverService` com saída suprimida. Com Playwright para .NET, use `Firefox.LaunchAsync(new() { Headless = true })` e um contexto novo (`NewContextAsync`) por coleta, com `Locale = "en-US"` e `ViewportSize = 1600x1000`; o contexto já é um perfil descartável. O comportamento de downloads do Playwright não foi comparado com o do v1: trate-o como alternativa a validar.

---

### Passo 2: login seguro em três telas

**Objetivo.** Chegar à "base da conta" com uma única tentativa, sem nunca digitar a senha fora do domínio de login da AWS.

**Como fazer.** Constantes do v1: sufixos de login `signin.aws` e `signin.aws.amazon.com`; sufixo do QuickSight `quicksight.aws.amazon.com`; esperas de 60 s por tela e 90 s para chegar à conta.

```python
# exemplo
def host_permitido(url, sufixos):
    p = urlsplit(url); host = (p.hostname or "").lower()
    return p.scheme == "https" and any(host == s or host.endswith("." + s) for s in sufixos)

def entrar(conta, usuario, obter_senha):
    ir(URL_INICIAL)                                   # https://quicksight.aws.amazon.com/ (source_address)
    campo = esperar(lambda: visiveis("#account-name-input"), 60)
    if not campo: raise Erro("A tela de login do QuickSight não abriu em 60 s")
    campo[0].send_keys(conta);  d.find_element(By.ID, "account-name-submit-button").click()

    campo = esperar(lambda: visiveis("#username-input"), 60)
    if not campo: raise Erro("O QuickSight não aceitou o nome da conta")
    campo[0].send_keys(usuario); d.find_element(By.ID, "username-submit-button").click()

    campo = esperar(lambda: visiveis("input[type=password]"), 60)
    if not campo: raise Erro("A tela de senha da AWS não abriu")
    if not host_permitido(d.current_url, SUFIXOS_LOGIN):          # ANTES de digitar
        raise Erro("login_blocked: a senha seria digitada fora da página de login da AWS")
    campo[0].send_keys(obter_senha()); campo[0].send_keys(Keys.ENTER)

    RE_BASE_CONTA = re.compile(r"^(https://[^/]+/sn/account/[^/?#]+)")
    def na_conta():
        m = RE_BASE_CONTA.match(d.current_url)
        return m.group(1) if m and host_permitido(d.current_url, SUFIXOS_QUICKSIGHT) else None
    base = esperar(na_conta, 90, intervalo=1.0)
    if not base: raise Erro("Login recusado ou não concluído em 90 s; não será repetido")
    return base
```

- `esperar(condicao, segundos, intervalo=0.4)` é o utilitário base do v1: executa a condição em laço, **engole exceções** (a página está se remontando) e devolve o primeiro valor verdadeiro ou nada. Use o mesmo padrão em todo o código.
- `visiveis(seletor)` devolve só os elementos com `is_displayed()` verdadeiro e ignora os que ficaram "stale" entre a busca e a pergunta.
- O erro de login nunca inclui valor digitado. A mensagem do v1 só cita os **nomes** das chaves do cofre.
- Navegar para qualquer URL passa por uma guarda: `ir(url)` recusa um host que não termine em `quicksight.aws.amazon.com` (o v1 recusa com "Endereço fora do QuickSight recusado").

**Por quê.**
- A checagem de host precisa vir **depois** de o campo de senha aparecer e **antes** de digitar: é a defesa contra um redirecionamento inesperado que levaria a senha a outro site.
- A tentativa única evita bloquear o usuário IAM por senha repetida. Por isso a falha não faz nova tentativa nem dentro da mesma coleta.
- O v1 não trata MFA (a documentação dele diz "sem MFA"). Se a conta passar a exigir, o login vai expirar nos 90 s: é erro de login, não de DOM.

**Como saber que deu certo.** `base` casa com `https://<região>.quicksight.aws.amazon.com/sn/account/<conta>`, e `host_permitido(base, SUFIXOS_QUICKSIGHT)` é verdadeiro.

**Se falhar.**

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| "A tela de login não abriu em 60 s" | Rede, bloqueio de saída ou o seletor `#account-name-input` mudou | Abra a página à mão, confira o seletor (ver seção 6, "redescobrir seletores") |
| "Não aceitou o nome da conta" | Conta errada no cofre ou seletor `#username-input` mudou | Confira a conta; não repita o login |
| "Tela de senha não abriu" | Usuário errado ou `input[type=password]` mudou | Idem |
| `login_blocked` | O host da página de senha não é da AWS | **Não digite a senha.** Investigue a URL; não é para contornar |
| Não chega à conta em 90 s | Senha errada, MFA ou conta bloqueada | Peça ao dono para conferir; não tente de novo |

**Em .NET.** Com Playwright, `page.Locator("#account-name-input").WaitForAsync(new() { State = Visible, Timeout = 60_000 })` substitui o `esperar`. Para o host, use `new Uri(page.Url).Host` e o mesmo teste de sufixo com ponto. Evite o padrão de log da sua biblioteca que imprime os valores preenchidos (o `Fill` do Playwright não loga o texto por padrão, mas confira o nível de log do ambiente).

---

### Passo 3: inventário dos dashboards (lista virtualizada e paginada)

**Objetivo.** Devolver `list<dashboard_listing>` (contrato, Saída), ordenada por nome sem diferença de caixa e depois por id.

**Como fazer.**

1. Ir a `<base>/start/dashboards`.
2. Esperar (até `page_wait_s`, 90 s) aparecer algum `a[href*='/dashboards/']`. Se não aparecer, erro `inventory_empty`.
3. Laço de páginas (teto de 100) com laço interno de rolagem:

```python
# exemplo; RE_DASHBOARD = r"/dashboards/([0-9a-fA-F-]{36})"
vistos = {}
for _pagina in range(100):
    parado = 0
    while parado < 3:                         # 3 passos seguidos sem item novo
        antes = len(vistos)
        for link in d.find_elements("css selector", "a[href*='/dashboards/']"):
            m = RE_DASHBOARD.search(link.get_attribute("href") or "")
            nome = (link.get_attribute("title") or link.text or "").strip()
            if m and nome:
                did = m.group(1).lower()
                vistos.setdefault(did, (did, nome, f"{base}/dashboards/{did}"))
        rolou = d.execute_script("""
          const w = document.querySelector('.MuiDataGrid-window, .MuiDataGrid-virtualScroller');
          if (!w) return false; const a = w.scrollTop; w.scrollTop = a + w.clientHeight * 0.8;
          return w.scrollTop > a;""")
        parado = 0 if (rolou or len(vistos) > antes) else parado + 1
        time.sleep(0.4)
    proxima = [b for b in d.find_elements("css selector", "button[aria-label='Go to next page']")
               if b.is_enabled() and b.get_attribute("aria-disabled") != "true"]
    if not proxima: break
    proxima[0].click(); time.sleep(2)
if not vistos: raise Erro("inventory_empty")
return sorted(vistos.values(), key=lambda x: (x[1].lower(), x[0]))
```

**Por quê.** A grade é virtualizada: só as linhas perto da área visível existem no DOM, então é preciso rolar a grade em passos de 80% da altura e coletar a cada passo. Existe também paginação, por isso o botão "Go to next page". `setdefault` evita duplicata quando a mesma linha aparece em dois passos. O nome vem do atributo `title`; o texto do link é só o plano B.

**Como saber que deu certo.** A lista não é vazia, os ids são únicos e minúsculos, e a contagem é da ordem de 33 (contrato: 33 em 17/11/2026; uma queda maior que 10% numa coleta é suspeita, "Vigilância").

**Se falhar.**
- *Lista vazia ou não carrega em 90 s* (`inventory_empty`): o usuário perdeu acesso ou a tela mudou. Não grave inventário vazio; levante o erro.
- *Faltam dashboards no fim:* o laço parou cedo. Confirme que o `parado` só conta quando a rolagem **não** andou **e** nenhum item novo apareceu, e que o botão de próxima página está sendo achado.
- *Nome duplicado:* possível; a chave é o id.

**Efeito no inventário.** O que estava visível e sumiu da lista passa a `visible = false` e **nunca é apagado** (contrato, "Vigilância": invariantes).

---

### Passo 4: abrir o painel, fechar avisos e "Reset to original"

**Objetivo.** Deixar o dashboard aberto, sem avisos por cima e com os filtros publicados.

**Como fazer.**

```python
# exemplo
def abrir_dashboard(url):
    ir(url)                                                      # <base>/dashboards/<id>
    if not esperar(lambda: d.find_elements("css selector", "[data-automation-id=grid-block]"), 90):
        raise Erro("O dashboard não carregou em 90 s")
    time.sleep(1)
    fechar_avisos()
    if not voltar_ao_original():
        esperar_blocos()
    d.execute_script(GANCHO_CSV)                                  # passo 10

def voltar_ao_original():
    botao = d.find_elements("css selector", "[data-automation-id=analysis_navbar_reset]")
    if not botao or not botao[0].is_enabled(): return False
    clicar(botao[0])
    if not esperar(lambda: not botao[0].is_enabled(), 15):
        raise Erro("O dashboard não voltou ao original em 15 s")
    esperar_blocos()
    return True
```

`fechar_avisos()` do v1: clica nos `#alertCloseButton` visíveis (o aviso "Your CSV is ready" é um deles) e, em cada `[role=dialog]` visível, clica no primeiro botão cujo `aria-label` ou texto (minúsculo) seja `close`, `fechar` ou `jump in` (o diálogo de novidades). Qualquer exceção ao clicar é ignorada.

`clicar(elemento)` do v1 tem três tentativas: duas com clique normal (se falhar por elemento interceptado ou não interagível, fecha avisos, espera 0,5 s e repete) e, na terceira, `arguments[0].click()` por JavaScript. **Só use esse clique para botões, abas e itens de menu, nunca dentro de um visual.**

**Por quê.**
- O QuickSight guarda a aba aberta e os filtros **por usuário** e marca o painel como "Modified" a cada troca de aba. O "Reset to original" ao abrir e ao terminar garante CSVs com os filtros publicados e desfaz o que uma pessoa deixou aplicado (contrato, "Estado do painel").
- Avisos e diálogos tampam botões e fazem o clique falhar.
- O botão de reset só está habilitado quando o painel foi alterado; se estiver desabilitado, não há o que desfazer.

**Como saber que deu certo.** Há pelo menos um `grid-block` e o botão de reset está desabilitado (ou nem existe).

**Se falhar.**
- *Não volta ao original em 15 s:* o v1 levanta erro e o dashboard falha. Veja "Divergências e lacunas" sobre o efeito disso no fim da exportação.
- *Clique interceptado:* um aviso tampa o botão; `fechar_avisos()` e nova tentativa resolvem.

---

### Passo 5: esperar os blocos firmarem

**Objetivo.** Saber quando a aba terminou de montar a grade, depois de abrir, trocar de aba ou resetar.

**Como fazer.** "O número de blocos igual por 2 s, teto de 30 s." Contagem com o JavaScript do passo 7 (`JS_POSICOES`), checagem a cada 0,5 s:

```python
def esperar_blocos(segundos=30.0):
    fim = time.monotonic() + segundos
    anterior, desde = -1, time.monotonic()
    while time.monotonic() < fim:
        atual = len(d.execute_script(JS_POSICOES))
        if atual != anterior: anterior, desde = atual, time.monotonic()
        elif atual and time.monotonic() - desde >= 2: return
        time.sleep(0.5)
    log.info("Os blocos da aba não se firmaram em %.0f s; seguindo com %s", segundos, anterior)
```

**Por quê.** A troca de aba e o reset remontam a grade; listar os blocos antes disso devolve uma lista incompleta e instável. Quando estoura o teto, o v1 **segue** e só registra no log.

**Como saber que deu certo.** O número de blocos não muda por 2 s e é maior que zero.

**Se falhar.** *Nunca firma:* o painel pode ter animação ou remontagem contínua; siga com o que há (como o v1) e confirme no log se o problema se repete.

---

### Passo 6: abas

**Objetivo.** Listar as abas na ordem da barra e navegar entre elas.

**Como fazer.**

- Nomes: `[role=tab].sheet-tab`, nome em `textContent` com `strip`. Lista vazia significa dashboard sem barra: uma aba só, de nome `Aba única` (`single_tab`).
- Ir para a aba de índice `i` e nome `n`:

```python
def ir_para_aba(indice, nome):
    abas = d.find_elements("css selector", "[role=tab].sheet-tab")
    if indice >= len(abas) or (abas[indice].get_attribute("textContent") or "").strip() != nome:
        raise Erro(f"A aba '{nome}' não está mais na barra do dashboard")
    if abas[indice].get_attribute("aria-selected") != "true":
        d.execute_script("arguments[0].scrollIntoView({block: 'nearest', inline: 'center'})", abas[indice])
        clicar(abas[indice])
        ok = esperar(lambda: d.find_elements("css selector", "[role=tab].sheet-tab")[indice]
                     .get_attribute("aria-selected") == "true", 30)
        if not ok: raise Erro(f"A aba '{nome}' não abriu em 30 s")
        time.sleep(1)
        esperar_blocos()
    d.execute_script(GANCHO_CSV)
```

- Nome da **pasta** da aba: tira caracteres proibidos em nome de arquivo (`\x00-\x1f \x7f / \ : * ? " < > |` viram espaço), colapsa espaços, tira pontos do começo, corta em 80 caracteres e remove espaço e ponto do fim; mantém acentos. Abas com pasta repetida (sem diferença de caixa) ganham a posição: `Geral (3)`.

**Por quê.** A barra de abas se remonta e o elemento pode não vir à tela ("could not be scrolled into view", visto em 17/11/2026). Por isso `scrollIntoView` antes e o clique em três tentativas. Reaplicar o gancho do Blob depois da troca cobre o caso de a página ter sido reconstruída (o gancho é idempotente, passo 10).

**Como saber que deu certo.** `aria-selected="true"` na aba pedida e blocos firmados.

**Se falhar.** *"A aba não está mais na barra":* o nome ou a ordem mudou durante a coleta; falha do dashboard, com a aba no erro.

---

### Passo 7: blocos preguiçosos (lazy) e classificação

**Objetivo.** Listar os blocos da aba, trazer cada um para a tela, esperar o desenho e classificar: visual, controle de filtro ou espaço.

**O fato central.** O QuickSight só desenha o bloco perto da tela e **apaga o visual que sai dela**. Não existe inventário da aba inteira de uma vez. Para cada bloco, em ordem: trazer para a tela, esperar o desenho, classificar e, se tem dados, exportar o CSV **ali**, enquanto o visual existe.

**Listar os blocos** (JavaScript copiado do v1). Ignora blocos sem tamanho (de abas escondidas) e devolve `[id sem "block-", topo, esquerda]`:

```javascript
return [...document.querySelectorAll('[data-automation-id=grid-block]')].map(b => {
  const r = b.getBoundingClientRect();
  if (!(r.width || r.height)) return null;
  return [b.id.replace(/^block-/, ''), Math.round(r.top + window.scrollY), Math.round(r.left + window.scrollX)];
}).filter(Boolean);
```

Ordene em código por `(topo, esquerda, id)`: cima para baixo, esquerda para a direita. O id do bloco (`"<dashboard>_<visual>"`) é o `visual_id` do contrato e é estável entre exportações.

**Trazer o bloco e ler o estado** (JavaScript copiado do v1). O primeiro argumento é o id; o segundo diz se deve rolar o bloco para o centro:

```javascript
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
```

**Laço de `ver_bloco`** (prazo `block_wait_s` = 20 s):

```python
# exemplo
def ver_bloco(bloco_id):
    inicio = time.monotonic()
    lido = d.execute_script(JS_BLOCO, bloco_id, True)      # rola para o centro na 1a leitura
    passo = 0
    while True:
        if lido is None: raise Erro("Um bloco sumiu da aba durante a coleta")
        if lido[0] == "visual":   return ler_visual(bloco_id, *lido[1:])
        if lido[0] == "controle": return None               # controle de filtro: fora do inventário
        if time.monotonic() - inicio >= 20:
            return VisualVisto(bloco_id, "UNKNOWN", None, None, lido[1], lido[2], desenhado=False)
        time.sleep(0.25); passo += 1
        lido = d.execute_script(JS_BLOCO, bloco_id, passo % 8 == 0)   # só rola de novo a cada 8 leituras
```

**Classificar.** O contexto vem de `data-automation-context` (`"<TIPO> - <Título>"` ou só `"<TIPO>"`, regex `^([A-Z0-9_]+)(?: - (.*))?$`, com `.` casando quebra de linha). O rótulo vem do `aria-labelledby` (`"<Tipo legível>, <descrição>"`; a descrição é o texto depois do primeiro `", "`):

```python
RE_CONTEXTO = re.compile(r"^([A-Z0-9_]+)(?: - (.*))?$", re.S)
def ler_visual(bloco_id, contexto, rotulo, topo=0, esquerda=0):
    m = RE_CONTEXTO.match(contexto.strip())
    tipo = m.group(1) if m else (contexto.strip() or "UNKNOWN")
    titulo = (m.group(2) or "").strip() if m else ""
    descricao = rotulo.split(", ", 1)[1].strip() if ", " in rotulo else ""
    return VisualVisto(bloco_id, tipo, titulo or None, descricao or None, topo, esquerda)
```

Decisão por bloco (contrato, "Dashboard, abas e blocos" e `status`):

| Resultado do `ver_bloco` | Ação |
|---|---|
| `None` (controle de filtro) | Descarta; não entra no inventário. |
| `desenhado = false` | `not_drawn`, tipo `UNKNOWN`, nome `Visual sem desenho [abcd1234]`. Sem CSV. Não derruba o dashboard. |
| tipo em `TEXT_BOX`, `IMAGE`, `CUSTOM_CONTENT`, `NARRATION` | `not_applicable`. Sem CSV. |
| qualquer outro tipo | Tem dados: pedir o CSV (passo 10). |

**Nome do visual.** Título do autor; sem título, a descrição automática. Nome repetido na mesma aba ganha o sufixo ` [abcd1234]` (contrato, `visual_entry`). No v1, o sufixo são os 8 primeiros caracteres, sem traços, da parte do id que vem depois do último `_`. A pasta do visual segue as mesmas regras de nome de pasta do passo 6, e a colisão é checada só entre os visuais com dados da aba.

**Por quê.** Medido em 17/11/2026: todo bloco pendente desenhou depois de alguns segundos na tela, e voltar ao topo apagou os de baixo. Rolar a cada 8 leituras (e não a cada uma) evita que a rolagem repetida atrapalhe o desenho em andamento.

**Como saber que deu certo.** Numa aba típica, a soma de controles, visuais e espaços bate com o número de blocos listados. Blocos `pendente` que nunca desenham são raros e aparecem como `not_drawn`.

**Se falhar.**
- *Muitos `not_drawn`:* `block_wait_s` curto para a máquina, memória ou DOM mudou (`analysis_visual`). Aumente o prazo antes de mudar seletor.
- *"Um bloco sumiu da aba":* a página se remontou (reset, recarga). O dashboard falha com a aba no erro, e a retomada reaproveita o que já foi feito.

---

### Passo 8: o ponto do mouse e o visual encoberto

**Objetivo.** Descobrir onde passar o mouse para o menu do visual aparecer, sem clicar dentro dele, e detectar visual "encoberto".

**JavaScript** (do v1):

```javascript
const b = arguments[0], r = b.getBoundingClientRect();
const x = r.left + r.width / 2, y = Math.max(r.top + Math.min(r.height / 2, 40), 170);
const alvo = document.elementFromPoint(x, y);
return [x, y, !!alvo && b.contains(alvo)];
```

- O ponto é o centro horizontal do bloco e `top + min(altura/2, 40)` na vertical, com piso em `170` px. O piso de 170 é o que o v1 usa; o motivo não está documentado (a suposição natural é evitar a barra superior fixa do painel), então não o mude sem testar.
- O terceiro valor diz se o elemento que está de fato naquele ponto pertence ao bloco. Se **não** pertence, outro visual está por cima: o visual fica `covered` (encoberto), sem pedido de CSV. É o caso em que um controle da aba escolhe qual visual aparece.

**Mover o mouse** (ação de ponteiro em coordenadas absolutas, com mínimo de 1):

```python
def mover(x, y):
    acao = ActionBuilder(d); acao.pointer_action.move_to_location(max(int(x), 1), max(int(y), 1)); acao.perform()
```

**Por quê.** O clique dentro do visual aplica filtro ao painel e estraga o estado. O QuickSight só mostra o botão do menu quando o mouse está sobre o bloco.

**Como saber que deu certo.** Depois de `mover(x, y)`, o botão `[data-automation-id=analysis_visual_dropdown_menu_button]` aparece dentro do bloco (passo 9).

**Se falhar.** *Quase tudo vira `covered`:* o ponto caiu em outro elemento; verifique rolagem e piso de 170.

---

### Passo 9: esperar o visual desenhar, carregar e parar

**Objetivo.** Só passar o mouse quando o visual estiver pronto.

**Como fazer**, nesta ordem, no começo de `exportar_csv(visual_id)`:

1. `fechar_avisos()`; `scrollIntoView({block:'center'})` no bloco.
2. Esperar `[data-automation-id=analysis_visual]` dentro do bloco (até 20 s, a cada 0,1 s). Se não vier: erro "O visual não desenhou na tela em 20 s para exportar".
3. **Esperar a carga:** enquanto `bloco.querySelector('[data-automation-id=vega-loading-indicator]')` existir, espere (até 30 s, a cada 0,1 s). Passou de 30 s: registre em log e exporte assim mesmo.
4. **Esperar o bloco parar:** duas leituras seguidas iguais de `[top, left, width, height]` (via `getBoundingClientRect`, arredondado), a cada 0,1 s, com teto de 0,3 s.
5. Calcular o ponto (passo 8).

**Por quê.**
- A tabela pedida enquanto o QuickSight ainda busca dados sai **sem cabeçalho** (passo 11). Esperar o indicador de carga sumir evita a maioria desses casos.
- O ponto do mouse calculado de um bloco ainda em movimento erra o alvo; as duas leituras iguais corrigem isso sem uma pausa fixa.

**Como saber que deu certo.** Passos 1 a 4 terminam sem exceção e a fase "desenho" (tempo gasto até aqui) é pequena.

**Se falhar.** *Sempre estoura os 30 s de carga:* o indicador pode ter outro nome agora; ou o painel é pesado. Veja o diagnóstico.

---

### Passo 10: pedir o CSV e capturar o Blob

**Objetivo.** Abrir o menu do visual, clicar em "Export to CSV" e receber o texto do CSV **na memória**.

**Como o QuickSight entrega.** O "Export to CSV" monta o arquivo num `Blob`, cria uma URL `blob:` com `URL.createObjectURL` e dispara um clique num `<a download>` apontando para essa URL. A coleta intercepta esses dois pontos:

```javascript
// GANCHO_CSV: instalado uma vez por documento (guarda por window.__sentinelaCsv)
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
      return;               // não deixa o download comum acontecer
    }
    return clicar.call(this);
  };
}
```

Quem chama sabe que chegou um CSV novo comparando `window.__sentinelaCsv.length` antes e depois do clique.

**Sequência de `_pedir_csv`** (prazos: menu 3 s, ou 1 s para o visual cuja última situação conhecida foi `no_menu`; item do menu 3 s; CSV `csv_wait_s` = 180 s):

```python
# exemplo
def pedir_csv(bloco, x, y, espera_menu, cron):
    mover(5, 5); time.sleep(0.05)                      # tira o mouse do bloco
    mover(x, y)                                        # volta: o menu aparece no "mouseenter"
    botao = esperar(lambda: visiveis("[data-automation-id=analysis_visual_dropdown_menu_button]", bloco),
                    espera_menu, intervalo=0.1)
    if not botao: return Exportacao("no_menu")
    clicar(botao[0])
    item = esperar(lambda: visiveis("[data-automation-id=dashboard_visual_dropdown_export]"), 3)
    if not item:
        tecla_esc(); return Exportacao("no_csv")      # o menu abriu mas não tem "Export to CSV"
    d.execute_script(GANCHO_CSV)                       # garante o gancho (idempotente)
    recebidos = d.execute_script("return window.__sentinelaCsv.length")
    arquivos_antes = arquivos_baixados()
    clicar(item[0])
    fim = time.monotonic() + csv_wait_s
    while True:
        if d.execute_script("return window.__sentinelaCsv.length") > recebidos:
            texto = ler_csv(recebidos); break
        novo = arquivo_novo(arquivos_antes)            # plano B: download comum
        if novo: texto = novo.read_text(encoding="utf-8-sig", errors="replace"); novo.unlink(); break
        erro = aviso_de_erro()                         # ".MuiAlert-standardError, .MuiAlert-filledError"
        if erro: raise Erro(f"O QuickSight recusou a exportação: {erro}")
        if time.monotonic() >= fim: raise CsvNaoChegou(...)
        time.sleep(0.1)
    fechar_avisos()
    return Exportacao("exported", texto)
```

**Ler o texto em pedaços.** O v1 lê o texto do Blob da página em fatias de 1.000.000 de caracteres (`slice(inicio, inicio+1_000_000)`) e junta no processo, e depois **zera** `texto` na página para liberar memória:

```python
def ler_csv(indice):
    tam = d.execute_script("return window.__sentinelaCsv[arguments[0]].texto.length", indice)
    partes = [d.execute_script("return window.__sentinelaCsv[arguments[0]].texto.slice(arguments[1], arguments[2])",
                               indice, i, i + 1_000_000) for i in range(0, tam, 1_000_000)]
    d.execute_script("window.__sentinelaCsv[arguments[0]].texto = ''", indice)
    return "".join(partes)
```

**Plano B (download comum).** `arquivos_baixados()` lista a pasta de downloads; `arquivo_novo(antes)` devolve o arquivo que não estava lá, não termina em `.part` e tem tamanho maior que zero. Lido com `utf-8-sig` e apagado em seguida.

**Por quê.**
- Capturar o Blob mantém o dado em memória, sem tocar o disco do navegador, e evita depender de preferências de download.
- `mover(5,5)` seguido de `mover(x,y)` garante um evento de "entrada do mouse" novo; sem isso, o menu pode já ter sumido ou nunca ter aparecido.
- Não há, no DOM, marca que distinga o visual **sem menu** (o traço mais próximo aparece em 39% dos sem menu e em todos os exportados). Por isso a espera curta de 1 s depende da situação gravada da última exportação, e o "Forçar" volta aos 3 s para refazer a medição (contrato, "Exportação do CSV", passo 3). Visual novo espera 3 s.
- O retorno `no_csv` ocorre quando o menu abriu mas não tem o item de exportação.
- O prazo estourado vira `CsvNaoChegou` (passo 12); um aviso de erro do QuickSight vira erro comum do dashboard.

**Como saber que deu certo.** `Exportacao("exported", texto)` com texto não vazio; o primeiro caractere pode ser BOM (`﻿`): **não reescreva** o conteúdo (contrato, "Arquivos").

**Se falhar.**

| Sintoma | Causa | O que fazer |
|---|---|---|
| Quase todos `no_menu` | Mouse não entrou no bloco, ou `analysis_visual_dropdown_menu_button` mudou | Teste à mão: o botão aparece ao passar o mouse? |
| `no_csv` em visuais que exportam à mão | Id do item mudou (`dashboard_visual_dropdown_export`) | Redescobrir o seletor |
| CSV não chega, sem aviso | Gancho não instalado (página recarregada) ou o QuickSight passou a usar outro mecanismo | Reaplicar `GANCHO_CSV`; testar o plano B |
| CSV de um visual aparece no lugar de outro | Geração atrasada do visual anterior | Ver passo 12 (recarregar depois de `timed_out`) |
| Aviso "O QuickSight recusou a exportação" | Erro do serviço | Falha do dashboard; tentar de novo depois |

**Em .NET.** Com Selenium, `((IJavaScriptExecutor)driver).ExecuteScript(...)` devolve `long`, `double`, `string`, `bool` e `ReadOnlyCollection<object>`: normalize os números (`Convert.ToInt64`) antes de comparar. Com Playwright, `page.AddInitScriptAsync(GANCHO)` instala o gancho em **todo documento novo**, o que dispensa reaplicá-lo depois de recargas; mantenha a guarda `if (!window.__sentinelaCsv)`. O Playwright também oferece `page.WaitForDownloadAsync`, que poderia capturar o download do Blob sem o gancho, mas o v1 nunca o usou: valide antes de trocar.

---

### Passo 11: CSV sem cabeçalho

**Objetivo.** Detectar a tabela exportada antes de terminar de carregar e pedir de novo, uma vez só.

**Como fazer.**

```python
def csv_sem_cabecalho(texto):
    if not texto: return False
    primeira, _, resto = texto.lstrip("﻿").partition("\n")
    return not primeira.strip(' \r\t,"') and bool(resto.strip())
```

Em `exportar_csv`: se a situação é `exported` e `csv_sem_cabecalho(texto)`, espere a carga de novo (passo 9, item 3), some o tempo na fase "desenho" e chame `pedir_csv` outra vez. O que vier sem cabeçalho no segundo pedido é gravado como veio.

**Por quê.** Em 19/11/2026, 5 CSVs saíram com a primeira linha em branco e, às vezes, larguras desiguais, porque a tabela foi pedida enquanto o QuickSight buscava os dados (bloco só com título e `vega-loading-indicator`, sem as células `sn-table`). A tabela **vazia** (só a linha em branco, sem linhas depois) vem assim mesmo carregada e **não** é pedida de novo. Quem lê o CSV trata o que sobrar (F7 trata como lacuna); a vigilância só conta `header_missing` (contrato, "Vigilância").

**Como saber que deu certo.** A métrica `header_missing` por coleta fica próxima de zero. Casos de teste: `'\n"a","b"\n'` → verdadeiro; `'"x","y"\n1,2\n'` → falso; `'\n'` → falso; texto com BOM antes da linha em branco → verdadeiro.

**Se falhar.** *Muitos `header_missing` persistem:* o indicador de carga mudou de nome (passo 9), ou o 30 s não basta.

---

### Passo 12: visual lento, `timed_out`, recarga e aba parada

**Objetivo.** Impedir que uma tabela enorme derrube o dashboard ou contamine o próximo visual.

**Máquina de estados de um visual** (pseudocódigo, na ordem em que o coletor decide):

```
para cada bloco da aba (ordem cima->baixo, esquerda->direita):
  se há resultado antecipado (retentativa, passo 15)  -> usa
  senão se a retomada já tem o bloco (passo 14)        -> reaproveita; NÃO traz o bloco para a tela
  senão:
    v = ver_bloco(id)
    se v é None (controle)                  -> descarta
    se não desenhou                         -> not_drawn
    se não tem dados                        -> not_applicable
    se (aba parada) ou (conhecido lento e a aba não voltou) -> tab_stalled (ou o lento conhecido), SEM pedido
    senão r = pedir(v)
  registrar sequência da aba:
    seguidos_aba = seguidos_aba + 1 se r.status == timed_out, senão 0
    (o visual pulado sem pedido NÃO conta nem zera)
    se seguidos_aba >= 3: parada = True      # aba parada
```

**`pedir(v)`:**

```
tente  r = exportar_csv(v)               # inclui o 2o pedido do passo 11
       seguidos_dashboard = 0
exceto CsvNaoChegou:
       seguidos_dashboard += 1
       se seguidos_dashboard >= 6: falha o dashboard ("... (6 visuais seguidos)")
       log aviso (só números e nomes de fase)
       recarregar: abrir_dashboard(url) (inclui reset); se há abas: ir_para_aba(aba_ordem, aba)
       r = timed_out
grava item no estado parcial (passo 14)
```

Quatro números (contrato, "Visual sem CSV no prazo", "Aba parada"): prazo do CSV **180 s**; **3** `timed_out` seguidos na mesma aba param a aba; **6** pedidos seguidos sem CSV, na dashboard, derrubam o dashboard; o reaproveitado da retomada **conta** na sequência da aba e **não** conta nos 6.

**Por quê.**
- A geração do CSV de uma tabela enorme continua dentro da página depois do prazo: segura memória (provável causa da queda do Firefox às 15:45 de 17/11/2026) e o CSV atrasado chegaria no lugar do **próximo** visual. Recarregar o painel interrompe a geração.
- Uma aba inteira sem CSV derrubava o dashboard a cada tentativa (17/11/2026). Parar a aba preserva as outras abas.
- Os 6 seguidos separam "visual lento" de "o QuickSight não está exportando": cada um custa o prazo mais uma recarga.
- O `timed_out` **não conta como falha** do dashboard (contrato, "Atomicidade").

**Como saber que deu certo.** Teste com o QuickSight falso: 3 `timed_out` seguidos na aba 1 geram `tab_stalled` nos blocos seguintes com dados; a aba 2 exporta normal; 6 pedidos seguidos sem CSV em duas abas falham o dashboard.

**Se falhar.** *Dashboard falha logo com "seguidos":* o QuickSight real parou de exportar; confira em outra sessão manual. *Visuais de um gráfico pequeno `timed_out` logo depois de uma tabela lenta:* observado em 17/11/2026; o v1 não sabe se é o tamanho ou a fila de exportação do serviço.

---

### Passo 13: gravação atômica em staging

**Objetivo.** Nunca entregar dado parcial de um dashboard (contrato, "Atomicidade").

**Como fazer.**

1. Cada CSV vai, na hora, para `<export_root>/.staging/<dashboard_id>/`. O v1 usa o nome `sha1(visual_id)[:16] + ".csv"` no staging e o PNG de cada aba como `NN.png` (índice da aba com dois dígitos). Grave o CSV **sem reescrever o conteúdo** (UTF-8, sem conversão de quebra de linha).
2. Conte linhas de dado com um leitor de CSV que respeita quebra de linha dentro de aspas: `max(total_de_registros - 1, 0)`.
3. Se qualquer visual falhar (exceção que não seja `CsvNaoChegou`), o dashboard inteiro falha: zere a lista de visuais e de prints do resultado, mantenha o estado de retomada, e registre `Falha na aba '<aba>', visual '<nome>': <causa>` (corte de 300 caracteres). Nenhum arquivo é promovido.
4. Quando o dashboard termina, defina o destino definitivo de cada CSV: `<dashboard_id>/<aba>/<visual>/<aaaa-mm-dd>.csv`, com a **data de Brasília** (America/Sao_Paulo) da exportação (para o reaproveitado, a data do `exported_at` original). O PNG vai para `<dashboard_id>/<aba>/<aaaa-mm-dd>.png`.
5. Promova com **renomeação atômica** (`os.replace`) criando as pastas antes. Só depois escreva `export.json` (também por arquivo temporário + renomeação) e atualize `inventory.json`.

**Por quê.** Uma queda do processo perde só o dashboard em andamento. O `export.json` novo só existe quando todos os CSVs do dashboard já estão no lugar; quem lê nunca vê metade. O mesmo dia substitui o arquivo, e `exported_at` diz a hora.

**Como saber que deu certo.** Depois de uma exportação, `.staging/<dashboard_id>/` não existe (ou só tem estado de retomada de falha), e todo `file` de `export.json` aponta para um arquivo existente dentro de `export_root` (contrato, "Vigilância": `file_missing`).

**Se falhar.** *`export.json` aponta para arquivo inexistente:* a promoção foi interrompida; grave o JSON só depois de todas as renomeações.

**Atenção.** O contrato manda a pasta do dashboard ser o `dashboard_id` (decisão proposta); o v1 usa o **nome** do dashboard. Consuma sempre o campo `file`.

---

### Passo 14: retomada

**Objetivo.** Quando um dashboard falha (ou o processo cai), a tentativa seguinte não paga de novo o que já foi pedido.

**Estado.** Um manifesto JSON no staging, regravado **a cada visual pedido** (por arquivo temporário + renomeação). Campos mínimos por visual: o visual lido (id, tipo, título, descrição, topo, esquerda, desenhado), `status`, nome do arquivo no staging, `rows`, bytes, `exported_at`, `attempted_at`, duração e fases. Mais: `iniciada_em` (primeira tentativa do ciclo), `retentativas` (passo 15) e uma versão do formato (o v1 usa `versao: 1`).

**Quais situações entram.** Só as que custaram um pedido ao QuickSight: `exported`, `no_menu`, `no_csv`, `covered` e `timed_out`.

**Como reaproveitar.** A próxima tentativa percorre as abas e os blocos como sempre (precisa de `abas()` e `blocos()` para montar a ordem), mas para cada bloco que está no manifesto usa o resultado **sem trazer o bloco para a tela e sem pedir o CSV**. Regras:

- Um `exported` só vale se o arquivo ainda está no staging (nome sem separador de caminho e existente). O CSV que sumiu é pedido de novo.
- O `timed_out` do ciclo **não** é pedido de novo.
- O reaproveitado mantém `exported_at` e a data do arquivo originais.
- O reaproveitado conta na sequência da **aba** parada e **não** conta nos 6 do dashboard (contrato, "Aba parada"). Motivo: sem isso, a retomada falharia no mesmo ponto sem pedir nada.

**Quando o estado é apagado** (contrato, "Retomada"): o dashboard completa; `force` é verdadeiro; vence (`resume_hours`, padrão 24, contados da primeira tentativa; `0` desliga); o dashboard saiu da lista; ou o manifesto não pode ser lido (JSON inválido, versão diferente, `iniciada_em` ilegível). Faça essa limpeza no começo de cada coleta.

**Por quê.** Cada visual pode custar até 180 s. Perder o que já foi feito quando o Firefox cai (queda por memória) ou o processo reinicia desperdiça a coleta inteira. O limite de 24 h evita juntar CSVs de mais de um dia num mesmo dashboard.

**Como saber que deu certo.** Teste: falhe o visual 5 de 8; a segunda tentativa chama o QuickSight falso só para os visuais 5 em diante e o `export.json` final traz os 4 primeiros com o `exported_at` da primeira tentativa.

**Se falhar.** *Retomada reaproveita CSV de dashboard que mudou:* o `resume_hours` está alto demais; reduza ou use `force`.

---

### Passo 15: visuais lentos conhecidos (retentativa por aba)

**Objetivo.** Dar uma chance de volta ao visual que ficou lento, sem pagar 180 s por visual em toda coleta.

**Entrada.** O núcleo (ou o próprio `inventory`/`export.json` anterior) informa os visuais `timed_out` e `tab_stalled` da **última exportação completa**, com `attempted_at`.

**Regra** (contrato, "Visuais lentos conhecidos"). Em cada aba que tem algum visual conhecido:

1. Escolha o **tentado há mais tempo** (`attempted_at` menor; sem data vem primeiro; depois a ordem na aba; depois o id) e peça o CSV dele **logo que a aba abre**. Guarde a escolha no manifesto (`retentativas`), para a retomada do mesmo ciclo não trocar de visual.
2. Se entregar (`exported`), a aba voltou: os demais conhecidos dela também são pedidos, sujeitos à regra da aba parada.
3. Se não entregar, os demais conhecidos são pulados **sem** pedir o CSV e mantêm a situação anterior.

Vale também com `force`: o "Forçar" refaz dashboards, não visuais lentos.

**Por quê.** Se o problema era o tamanho, não vai voltar; se era a fila do serviço, volta. Pagar a tentativa de um por aba responde isso sem custar o prazo de todos.

**Como saber que deu certo.** Teste: aba com dois lentos conhecidos; o escolhido entrega → os dois são pedidos; não entrega → só ele é pedido.

---

### Passo 16: safra corrente e variantes

**Objetivo.** Para os dashboards em `vintage_passes`, repetir a exportação de alguns visuais com o valor mais novo de um controle (contrato, "Safra corrente"; schema do `vintage_pass` em "Entrada").

**Quais dashboards.** No v1: `[BSC] Resiliência de APIs` (controle `Referência`; abas `Tempo de Resposta`, `Disponibilidade` e `Sobrecarga`; `max_rows` 3000) e `[BSC] Produtos` (controle `Referência`, aba `Taxa de Conversão`, visuais com prefixos `Taxa de Conversão`, `Total de Solicitações` e `_max_dt_execucao`, e `variants` no controle `Item Monitorado` com os valores `2.6.2 I - Dados de Clientes`, `2.6.2 II - Pagamentos` e `2.6.2 III - Vínculo`).

**Escolher o valor no controle** (`escolher_no_controle(controle, valor=None)`), uma tentativa:

```python
# exemplo; a barra "Controls" fica recolhida no alto da aba
def escolher_uma_vez(controle, valor, estado):
    d.execute_script("window.scrollTo(0, 0)")
    campo = valor_do_controle(controle)              # [data-automation-id=sheet_control_value] cujo
                                                     # data-automation-context == controle e está visível
    if campo is None:
        for b in visiveis("[data-automation-id=sheet-control-panel-toggle-expand]"): clicar(b)
        campo = esperar(lambda: valor_do_controle(controle), 15)
    if campo is None: raise Erro(f"O controle '{controle}' não está na aba")
    atual = (campo.text or "").strip()
    estado.setdefault("antes", atual)                # o valor que estava, só na 1a tentativa
    clicar(campo)
    if not esperar(opcoes_visiveis, 10):             # [role=option] com texto
        tecla_esc(); raise Erro(f"A lista do controle '{controle}' não abriu em 10 s")
    vistas, parado = set(), 0
    while parado < 3 and len(vistas) < 1000:         # rola a lista virtual até não surgir valor novo
        n = len(vistas)
        vistas.update(opcoes_visiveis())
        d.execute_script(JS_ROLAR_LISTAS); time.sleep(0.5)
        parado = parado + 1 if len(vistas) == n else 0
    datas = [v for v in vistas if v[:1].isdigit()]
    alvo = valor if valor is not None else max(datas or vistas)     # o maior texto que começa por dígito
    if alvo == atual: tecla_esc(); return alvo
    opcao = opcoes_visiveis().get(alvo)
    if opcao is None:                                # fora da tela: usa a caixa de busca
        for b in visiveis("input[placeholder='Search value'], input[placeholder='Pesquisar valor']"):
            b.send_keys(alvo)
        opcao = esperar(lambda: opcoes_visiveis().get(alvo), 10)
    if opcao is None: tecla_esc(); raise Erro(f"O valor '{alvo}' não está na lista do controle '{controle}'")
    clicar(opcao)
    trocado = esperar(lambda: (c := valor_do_controle(controle)) is not None
                      and (c.text or "").strip() == alvo, 30)
    if visiveis("[role=option]"): tecla_esc()
    if not trocado: raise Erro(f"O controle '{controle}' não ficou em '{alvo}' em 30 s")
    esperar_blocos()
    return alvo
```

JavaScript que rola as listas virtuais (do v1). Ele acha as listas roláveis visíveis (`[role=listbox]` ou `ul`) e avança 80% da altura de cada uma:

```javascript
const listas = [...document.querySelectorAll('[role=listbox], ul')].filter(e => e.scrollHeight > e.clientHeight + 5
  && e.getBoundingClientRect().height > 0);
for (const l of listas) l.scrollTop = l.scrollTop + l.clientHeight * 0.8;
return listas.length;
```

**Recomeçar quando o painel se remonta.** Envolva `escolher_uma_vez` num laço de **3 tentativas** que captura "elemento obsoleto" (`StaleElementReferenceException`): em cada captura, Esc, 1 s de pausa e recomeço. O valor "que estava" é o da primeira tentativa. Na terceira, deixe a exceção subir.

> Armadilha de código: no v1, o parâmetro que guarda o "valor que estava" é uma lista que o laço de rolagem esconde ao reusar o mesmo nome para um contador. Use nomes diferentes (`estado` e `n`), como no exemplo.

**Passada da safra** (`export_vintage`):

1. Escolha as abas configuradas que existem no dashboard; se nenhuma existe, erro "nenhuma das abas ... está no dashboard".
2. Vá à **primeira** aba configurada e escolha o valor mais novo (sem `valor`). Guarde `published_value` (o que estava) e `newest_value`.
3. Se `newest_value == published_value` **e** não há `variants`: encerre sem segunda passada (`current_vintage.visuals` vazio).
4. Valores a percorrer: os de `variants.values`, ou um só `""` sem variantes. Para cada valor, vá à primeira aba configurada e escolha o valor da variante (se houver).
5. Em cada aba configurada: candidatos são os visuais da passada normal com `status = exported`, `rows <= max_rows` e, se `visual_prefixes` não é vazio, nome que **começa** por algum prefixo (comparação sem diferença de caixa). Sem candidatos, pula a aba. Vá à aba e, para cada candidato: `ver_bloco`; se for controle, ignore; se não desenhou, deixe `not_drawn`; senão `exportar_csv` (sem a espera curta de menu).
6. `CsvNaoChegou`: log, recarregue o dashboard, volte à aba, reescolha o valor mais novo e o da variante, e deixe o visual `timed_out`.
7. Destino: `<dashboard_id>/_safra_corrente/[<variante>/]<aba>/<visual>/<aaaa-mm-dd>.csv`; a pasta da variante usa as mesmas regras de nome de pasta do passo 6.
8. **Qualquer outra falha** da safra não derruba o dashboard: grave `current_vintage.error` (por exemplo, valor que não está na lista), **sem visuais**, e mantenha os CSVs e visuais da tentativa anterior. Se o navegador caiu, o dashboard falha (`browser_closed`).

**Por quê.** Os dois dashboards abrem na safra fechada ("Fechamento — dados consolidados."); o valor mais novo traz o mês em andamento ("Prévia — dados sujeitos a alteração."). A escolha vale para todas as abas até o "Reset to original". O corte de `max_rows` existe porque tabelas por dia e API, de dezenas de milhares de linhas, não entregariam CSV no prazo.

**Como saber que deu certo.** `newest_value` é uma data `aaaa-mm-dd` maior ou igual ao publicado; os CSVs de safra existem; no `[BSC] Produtos`, 9 CSVs (3 visuais x 3 itens, conforme o v1).

**Se falhar.**

| Sintoma | Causa | O que fazer |
|---|---|---|
| "O controle ... não está na aba" | Barra Controls recolhida e o botão `sheet-control-panel-toggle-expand` mudou | Redescobrir o seletor |
| "A lista ... não abriu em 10 s" | Clique no campo não abriu a lista | Esc e nova tentativa; confira o seletor de `sheet_control_value` |
| Valor mais novo errado | Lista virtual rolada pela metade | O laço exige 3 passos sem valor novo; confira `JS_ROLAR_LISTAS` |
| "O valor ... não está na lista" | A variante mudou de nome | Atualize `variants.values` (é configuração) |
| Falha intermitente na 3a variante | Painel remontando ("stale", observado em 19/11/2026) | O laço de 3 tentativas cobre; se persistir, aumente a pausa de 1 s |

---

### Passo 17: memória e queda do navegador

**Objetivo.** Distinguir "o dashboard falhou" de "o navegador morreu" e parar a coleta no segundo caso.

**Como fazer.**

```python
def vivo():
    try: d.execute_script("return 1")
    except UnexpectedAlertPresentException: return True      # um alerta aberto ainda é um navegador vivo
    except Exception: return False
    return True
```

Depois de **qualquer** exceção durante um dashboard (e durante a safra), chame `vivo()`:

- **Morto:** o dashboard em andamento fica com o erro `browser_closed` ("o Firefox fechou no meio da exportação (o sistema pode tê-lo encerrado por falta de memória)"). Não tente os seguintes; o que já foi exportado fica. Registre `MemAvailable`, `MemTotal`, `SwapFree` e `SwapTotal` de `/proc/meminfo` (em MiB, só números) no log. Encerre a coleta com erro, mas grave o inventário e o erro de cada dashboard.
- **Vivo:** tente voltar ao original (engole a exceção) e siga para o próximo dashboard.

Falhas seguidas: **3** dashboards seguidos com falha e **nenhum** exportado na coleta encerram a coleta com erro ("a tela do QuickSight pode ter mudado"); o inventário e o erro de cada um ficam.

**Por quê.** Sem `vivo()`, todo dashboard seguinte falharia com erro de conexão e levaria a culpa do navegador. Foi o que o `earlyoom` causou em 17/11/2026.

**Como saber que deu certo.** Teste: mate o navegador no meio; o dashboard atual tem `browser_closed`, os seguintes não foram tentados e o log tem os números de memória.

**Se falhar.** *Quedas frequentes:* aumente a memória livre, reduza o trabalho paralelo na máquina, e lembre que o `timed_out` com recarga (passo 12) é o que mais libera memória.

---

### Passo 18: metadados, fila e orçamento

**Objetivo.** Preencher `inventory.json`, `export.json` e entregar ao núcleo o que ele precisa para a fila.

**Preenchimento** (campos em "Saída"; aqui só o como):

- `inventory.json`: grave a lista inteira a cada coleta (depois de listar), preservando `first_seen_at` e `last_export_at` de coletas anteriores. Marque `visible = false` nos que sumiram. Atualize `last_attempt_at`/`last_error` ao fim de cada dashboard e `last_export_at`/`export_file` só em sucesso.
- `export.json`: `exported_at` no fim; `datasets` pelo botão `[data-automation-id=dashboard_navbar_datatsetModal_button]` (clique, esperar até 15 s por `[data-automation-id=dashboard-dataset-card]`, nome = primeira linha do texto do cartão, depois fechar em `[data-automation-id=vega_right_pane_close]`; qualquer exceção devolve nulo e **não** derruba o dashboard); `phase_times` (fases `opening`, `tabs`, `visuals`, `vintage`, `closing`, `other`); por visual, `phase_times` com `block`, `drawing`, `menu`, `csv`, `reading`, `writing`, `reload`.
- **Tempos.** Use relógio monotônico. As fases por visual são acumuladas (o segundo pedido do passo 11 soma nas mesmas fases). Só números e nomes de fase: nunca texto de visual.
- **Print da aba** (`print_png`): vá ao topo (`scrollTo(0,0)`), espere até 15 s (a cada 0,5 s) o número de blocos pendentes **na tela** chegar a zero, e tire o print da página inteira (`get_full_page_screenshot_as_png`, plano B: `get_screenshot_as_png`). Blocos abaixo da tela podem sair em branco: é esperado.

```javascript
// JS_PENDENTES_NA_TELA (do v1): blocos visíveis cujo conteúdo ainda não desenhou
const altura = window.innerHeight;
return [...document.querySelectorAll('[data-automation-id=grid-block]')].filter(b => {
  const r = b.getBoundingClientRect();
  return (r.width || r.height) && r.bottom > 0 && r.top < altura &&
    !b.querySelector('[data-automation-id=analysis_visual], [data-automation-id=sheet_control]');
}).length;
```

**Fila e validade** (política do núcleo, contrato "Semântica"). Para o núcleo aplicar a fila, o componente deve devolver, por dashboard, o resultado da tentativa (sucesso ou erro) e permitir ser chamado com uma lista ordenada. No v1: entra o dashboard ligado cuja última exportação completa passou de 7 dias **ou** cuja última tentativa falhou; ordem: nunca exportados, depois os mais antigos e, por último, os que falharam; nenhum dashboard novo **começa** depois de 30 minutos do início da fila (o orçamento é checado antes de cada dashboard, e o em andamento termina); sem nada vencido e com a lista vista dentro da validade, **nem se abre o navegador**; o dashboard desligado durante a coleta fica de fora. Falha no login, na abertura do navegador ou na lista é erro da coleta e não grava nada.

**Por quê.** O custo de abrir o navegador, entrar e listar é alto; pular quando não há nada vencido economiza memória e risco de bloqueio.

**Como saber que deu certo.** O `export.json` valida contra o schema do contrato; `phase_times` só tem números e os nomes de fase listados.

---

### Passo 19: log seguro

**Objetivo.** Poder diagnosticar sem vazar material confidencial.

- Registre só **números, nomes de fase e ids**. Nunca texto de visual, nome de coluna, conteúdo de CSV nem valor digitado.
- O nome do dashboard e da aba pode aparecer no log (permitido). O nome do visual é título do autor: trate como material do painel e evite no log (o v1 o usa em mensagens de erro e em avisos; para o componente novo, prefira o `visual_id`, uma divergência a decidir).
- Mensagens de erro: primeira linha da exceção, no máximo 300 caracteres; para exceção que não é do componente, prefixe o nome do tipo (`TypeError: ...`).
- Bibliotecas de automação em nível de aviso (passo 1).
- Em cada falha com o navegador morto, registre memória e swap livres (passo 17).

---

## 3. Fluxo completo de um dashboard (visão de cima)

Resumo para conferir a ordem, na forma do contrato ("Operações", `export_dashboard`):

```
abrir_dashboard(url)              # ir, esperar blocos, fechar avisos, reset, gancho
datasets = datasets()             # opcional, falha engolida
abas = abas()
para cada aba (na ordem da barra):
    ir_para_aba(...)              # no-op se já está nela; reaplica o gancho
    png = print_png(); blocos = blocos()
    (retentativa conhecida, passo 15)
    para cada bloco: máquina de estados do passo 12
    definir nomes de pasta dos visuais da aba (colisão)
se há vintage_pass: export_vintage(...)          # passo 16
voltar_ao_original()              # fase "closing"
promover staging -> definitivo; gravar export.json e inventory.json   # passo 13
```

---

## 4. Ordem de implementação incremental (marcos)

Cada marco tem um critério de aceite observável. Não passe ao seguinte sem cumpri-lo.

| Marco | O que implementar | Critério de aceite |
|---|---|---|
| M1. Login | Passos 1 e 2 e o utilitário `esperar`/`visiveis` | Chega à base da conta com a credencial fictícia da imitação local (seção 5) e **recusa** digitar a senha numa página de host não permitido (teste unitário de `host_permitido`: `https://signin.aws.amazon.com` aceito; `http://...` e `https://signin.aws.amazon.com.evil.example` recusados). Uma única tentativa: senha errada gera erro sem segunda chamada. |
| M2. Inventário | Passo 3 | Devolve a lista ordenada, sem duplicata, com ids minúsculos, na imitação com grade virtual e 2 páginas; lista vazia levanta `inventory_empty`. Com o QuickSight real (avisando antes pelo uso de memória): ordem de 33 dashboards. |
| M3. Um visual | Passos 4, 5, 7, 8, 9, 10 e 11 num dashboard de uma aba | Exporta o CSV de um visual da imitação pelo Blob; `no_menu`, `no_csv`, `covered`, `not_applicable` e `not_drawn` classificados; o CSV sem cabeçalho é pedido uma vez a mais. Fases de tempo preenchidas. |
| M4. Um dashboard | Passos 6, 12 e 13 (staging e promoção) e o `export.json` | Dashboard de duas abas exportado, com o print de cada aba; falha em um visual (exceto `timed_out`) não deixa arquivo definitivo; `export.json` válido contra o contrato; arquivos no lugar antes do JSON. |
| M5. Retomada | Passos 14 e 15 | A segunda tentativa de um dashboard que falhou reaproveita os visuais pedidos (o QuickSight falso conta só os pedidos novos); retomada vencida, forçada, de dashboard saído da lista ou ilegível recomeça do zero; a regra da aba parada (3) e do dashboard (6) passa nos testes da seção 5. |
| M6. Fila e resiliência | Passos 17 e 18 | Orçamento respeitado (nenhum dashboard novo depois de 30 min do relógio de teste); 3 falhas seguidas sem sucesso encerram a coleta; navegador morto gera `browser_closed` e não tenta os seguintes; sem nada vencido, o navegador não abre. |
| M7. Safra | Passo 16 | Na imitação, a safra mais nova (`2026-11-01` na página de teste) é escolhida rolando a lista virtual, o antigo, pela busca; valor igual ao publicado sem variantes não faz segunda passada; com variantes, cada valor é exportado; a falha da safra não derruba o dashboard e preserva os visuais anteriores. |
| M8. Vigilância | Contrato, "Vigilância em produção" | Os oito cenários de "Conformidade" decidem `approved` ou `quarantined` como o contrato manda (isso é do núcleo; aqui basta o `export.json`/`inventory.json` passarem). |

---

## 5. Como testar sem a fonte

O contrato diz que **não há fonte simulada do "obter"** para homologação (contrato, "Este contrato é verificado só em produção"). Mesmo assim, o v1 tem duas camadas de teste que a implementação nova deve reproduzir, porque custam pouco e pegam quase tudo, exceto mudanças reais do DOM.

### 5.1 Navegador falso (testes da lógica)

Declare uma **interface** do navegador (no v1, um `Protocol`) com: `abrir`, `fechar`, `entrar`, `listar_dashboards`, `abrir_dashboard`, `datasets`, `abas`, `ir_para_aba`, `blocos`, `ver_bloco`, `exportar_csv(visual_id, espera_menu)`, `print_png`, `voltar_ao_original`, `escolher_no_controle` e `vivo`. O coletor só fala com essa interface. Faça uma implementação falsa que serve dashboards declarados em memória (abas, itens com `Exportacao` ou exceção a levantar) e conta chamadas (aberturas, resets, pedidos, blocos vistos, esperas de menu). Os casos do v1 que valem copiar:

- exporta cada visual na hierarquia e registra o estado;
- dashboard com falha não entrega nada e vira lacuna até dar certo;
- visual sem CSV no prazo fica de fora e o dashboard segue;
- 3 `timed_out` seguidos na aba param a aba; 6 em mais de uma aba derrubam o dashboard;
- retomada: guarda, reaproveita, e os casos que **não** valem (vencida, forçada, desligada, manifesto ilegível, CSV sumido, sem retomada);
- visuais sem tempo conhecidos: um por aba é pedido primeiro;
- aba parada volta inteira quando o primeiro pedido entrega;
- 3 dashboards seguidos sem sucesso viram erro da coleta;
- navegador que fecha para a coleta sem culpar os seguintes;
- login recusado tenta uma vez, não grava nada e não vaza a senha no log;
- credencial ausente nem tenta o login;
- sem dashboard vencido, nem abre o navegador (a não ser forçando);
- orçamento de tempo deixa o resto para a próxima;
- safra: exporta de novo só os visuais pequenos; valor igual ao publicado não exporta; falha não derruba o dashboard; variantes;
- visual que estava sem menu espera só 1 s (menos no Forçar);
- `csv_sem_cabecalho` com a tabela de casos do passo 11;
- clique em aba que não vem para a tela tenta de novo e vai direto na terceira;
- controle que se remonta no meio recomeça a escolha e guarda o valor que estava.

### 5.2 Página local que imita o QuickSight (testes do DOM)

O v1 tem um teste, ligado só por variável de ambiente, que abre o Firefox de verdade numa página HTML local. Ele pega os erros que o navegador falso não vê (o JavaScript, a lista virtual, o Blob). **A página falsa precisa ter**, com os mesmos `data-automation-id`:

1. Uma barra `role=tablist` com duas `[role=tab].sheet-tab` (`aria-selected`), e uma folha de blocos por aba (a da aba inativa escondida: tamanho zero).
2. O botão `analysis_navbar_reset` (desabilitado), o botão `sheet-control-panel-toggle-expand` e um `sheet_control_value` com `data-automation-context="Referência"`.
3. Blocos `grid-block` com `id="block-<id>"` e posições `absolute` (para a ordenação por topo e esquerda): um controle de filtro (`sheet_control`), um espaço vazio (bloco que nunca desenha), um visual `TABLE` com menu e rótulo `aria-labelledby`, um visual **sem menu**, dois visuais **sobrepostos** no mesmo lugar (o de trás é `covered`), um `PIVOT_TABLE` e um gráfico que só **desenha quando entra na tela e se apaga quando sai** (use `IntersectionObserver` com um atraso de 500 ms para recriar o `analysis_visual`).
4. O menu: `mouseenter` no bloco cria o botão `analysis_visual_dropdown_menu_button`; clicar nele cria o item `role=menuitem` com `data-automation-id=dashboard_visual_dropdown_export`; clicar no item, depois de um atraso configurável (padrão 300 ms), cria um `Blob` de CSV, uma URL com `URL.createObjectURL`, um `<a download>` e chama `click()`.
5. Um aviso (`#alertCloseButton`) que aparece por cima de um dos blocos quando o mouse entra, para testar o clique interceptado.
6. O indicador `vega-loading-indicator` que o teste liga por um tempo (ex.: 1,2 s) e remove: a tabela pedida com o indicador presente sai sem cabeçalho, e a pedida depois, com cabeçalho.
7. Um bloco que no **primeiro** pedido sai sem cabeçalho e no segundo sai bem (testa o pedido repetido uma vez só). Conte os pedidos por visual na página.
8. O controle `Referência` com lista virtual: 24 valores mensais, só 6 opções no DOM de cada vez, `scroll` redesenha, caixa de busca `placeholder="Search value"` que filtra e zera a rolagem, Esc fecha a lista, e clicar numa opção troca o texto do controle.
9. Um atraso do CSV maior que o prazo (por exemplo, 3 s com prazo de 1 s) para provar `CsvNaoChegou`.

Asserções do v1 que valem manter: `blocos()` na ordem esperada; o gráfico começa **sem** visual; cada bloco classificado como esperado (controle, espaço sem desenho, `sem_menu`, `encoberto`, exportado); as fases de cada exportação (`desenho, menu, csv, leitura`; só `desenho, menu` no sem menu; só `desenho` no encoberto); a espera curta de menu desiste antes da longa; o mais novo do controle aparece rolando e um antigo, pela busca; o controle com valor atual já escolhido não mexe; nenhuma opção fica aberta no fim; `ir_para_aba` para aba inexistente falha; o navegador morto (mate o processo) é detectado por `vivo()`; a pasta de downloads fica vazia no fim.

### 5.3 Checklist final

- [ ] Login só com host `signin.aws`/`signin.aws.amazon.com` (ou subdomínio) em `https`; uma tentativa; senha fora de log e mensagem.
- [ ] Todo host navegado termina em `quicksight.aws.amazon.com` em `https`.
- [ ] Inventário: ordem, ids minúsculos, `inventory_empty`, `visible=false` em vez de apagar.
- [ ] "Reset to original" ao abrir **e** ao terminar cada dashboard.
- [ ] Nunca clicar dentro de um visual; só mover o mouse.
- [ ] Blocos vindos para a tela um a um; exportação enquanto o visual existe.
- [ ] CSV pelo Blob na memória; plano B de download; nada reescrito.
- [ ] Espera da carga, parada do bloco, e o segundo pedido do CSV sem cabeçalho (uma vez só).
- [ ] `timed_out` recarrega o painel; 3 seguidos param a aba; 6 pedidos seguidos falham o dashboard; o reaproveitado conta só na aba.
- [ ] Staging, promoção por renomeação, `export.json` por último; nenhum arquivo de dashboard que falhou.
- [ ] Retomada com validade (24 h), limpeza e manifesto regravado a cada visual pedido.
- [ ] Visuais lentos conhecidos: um por aba primeiro.
- [ ] Safra: valor mais novo, variantes, 3 tentativas contra "stale", falha da safra não derruba o dashboard.
- [ ] Navegador morto: `browser_closed`, memória no log, coleta encerrada.
- [ ] Log só com números, fases e ids.
- [ ] Tudo o que sai dos painéis vive só em `export_root`, fora do controle de versão e com acesso restrito.

---

## 6. Diagnóstico

| Sintoma | Causa provável | Ação |
|---|---|---|
| Login "não abriu em 60 s" | Rede/proxy, ou `#account-name-input` mudou | Abra a URL inicial à mão; confira o seletor (ver abaixo) |
| `login_blocked` | O host da tela de senha saiu de `signin.aws*` | Não digitar; investigar a URL; atualizar a lista de sufixos só com autorização do dono |
| Login não conclui em 90 s | Senha errada, MFA, conta bloqueada | Não repetir; o dono confere o cofre |
| `inventory_empty` | Perdeu acesso, ou `a[href*='/dashboards/']`/`.MuiDataGrid-*` mudou | Abrir `<base>/start/dashboards` à mão e inspecionar |
| Inventário com menos de 90% do anterior | Rolagem/paginação parou cedo | Aumente os 3 passos sem novidade; confira o botão `Go to next page` |
| "O dashboard não carregou em 90 s" | `grid-block` mudou, painel pesado ou rede | Confira o seletor; tente de novo mais tarde |
| Todos os visuais `not_drawn` | `analysis_visual`/`data-automation-context` mudou ou `block_wait_s` pequeno | Inspecione um bloco desenhado à mão |
| Muitos `no_menu` onde antes havia CSV | Botão do menu mudou ou mouse não entra no bloco | Inspecione o botão de menu; confira `mover` e o piso 170 |
| `no_csv` em massa | `dashboard_visual_dropdown_export` mudou | Inspecione o item do menu |
| `timed_out` em massa | QuickSight lento ou fila de exportação; gancho ausente | Reaplicar o gancho; testar à mão; aguardar |
| CSV de um visual com dados de outro | Geração atrasada de um `timed_out` anterior | Confirme que a recarga acontece depois de cada `timed_out` |
| `header_missing` alto | `vega-loading-indicator` mudou ou carga >30 s | Confirme o indicador; aumente `load_wait_s` |
| "Um bloco sumiu da aba" | Painel se remontou (reset, recarga) | A retomada reaproveita; investigue se há recarga inesperada |
| Controle não escolhe o valor | `sheet_control_value`, `[role=option]` ou o placeholder da busca mudou | Inspecione a barra Controls; o v1 aceita `Search value` e `Pesquisar valor` |
| Safra do `[BSC] ...` sem CSV | Aba configurada renomeada, `variants.values` desatualizados | Atualize a configuração (nome de aba e de valor) |
| `browser_closed` | Falta de memória | Liberar RAM; reduzir carga; ver passo 17 |
| 3 dashboards seguidos com falha, nenhum exportado | O DOM mudou em geral | Ver "Quando o DOM mudar" |

### Quando o DOM mudar

O contrato avisa: os `data-automation-id` foram conferidos em 17/11/2026 e podem mudar sem aviso; é a maior fonte de quebra. Procedimento sugerido (não vem do v1):

1. Reproduza o passo que falhou **à mão**, com o navegador com interface, num dashboard de teste do dono, com o mesmo idioma (inglês).
2. No console do navegador, liste os identificadores presentes: `[...new Set([...document.querySelectorAll('[data-automation-id]')].map(e => e.dataset.automationId))]`. Compare com a lista de seletores deste guia. O que sumiu ou foi renomeado é o culpado.
3. Para um botão, inspecione o elemento e procure o atributo estável mais próximo (`data-automation-id`, `aria-label`, `role`). Prefira atributo de acessibilidade a classe de estilo.
4. Corrija **um** seletor por vez e rode a página imitada (seção 5.2) atualizada junto, para o teste continuar descrevendo o DOM real.
5. Nunca registre o conteúdo do painel ao investigar. Se precisar descrever o DOM numa issue, use só a estrutura (nomes de atributos, tipos), como manda o contrato para os casos de vigilância ("anonimizados").

---

## 7. Divergências e lacunas

O que o código do v1 faz de diferente do que o contrato `QS` diz, ou que o contrato não cobre. Sem escolher lado.

1. **Tipo do bloco que não desenhou.** `navegador.py` (`TIPO_SEM_DESENHO = "DESCONHECIDO"`; `ler_visual` usa `"DESCONHECIDO"` quando o contexto está vazio) × contrato (`UNKNOWN`). O mesmo vale para `status` em português no v1 (`exportado`, `sem_menu`, ...) × enum em inglês (o contrato já documenta o mapa).
2. **Estado e saída.** v1 grava em SQLite (`dashboard`, `dashboard_visual`, `dashboard_safra`, `dashboard_safra_visual`) e em arquivos; o contrato define `inventory.json` e `export.json` (já listado em "Para validar").
3. **Pasta do dashboard.** `coletor.py` (`pastas_sem_colisao`, `PASTA / pastas[dashboard.id]`) usa o **nome** do dashboard; o contrato propõe o `dashboard_id` (item aberto em "Para validar").
4. **Staging.** `coletor.py`: `PASTA_PARCIAL = quicksight/.parcial/<id>` com `manifesto.json` e CSV nomeado por hash (`nome_do_csv`); o contrato: `<export_root>/.staging/<dashboard_id>/` sem fixar o formato do manifesto.
5. **Nomes das fases.** `coletor.py` (`FASES_DASHBOARD`: `abertura`, `abas`, `bloco`, `desenho`, `menu`, `csv`, `leitura`, `gravacao`, `recarga`, `safra`, `fim`, `outros`) mistura fases do dashboard e do visual num só mapa; o contrato separa `phase_times` do dashboard (`opening`, `tabs`, `visuals`, `vintage`, `closing`, `other`) e do visual (`block`, `drawing`, `menu`, `csv`, `reading`, `writing`, `reload`). Não há fase `visuals` no v1.
6. **Parâmetros de prazo.** `ParametrosQuickSight` (`coletor.py`) só aceita `espera_csv_s`; `espera_bloco`, `espera_pagina`, `espera_carga` e `espera_menu` são argumentos do construtor de `NavegadorQuickSight` e a fábrica do coletor não os repassa. O contrato lista `block_wait_s`, `page_wait_s` e `load_wait_s` como entrada.
7. **Falhas seguidas com algum sucesso.** `coletor.py`, `_navegar`: com 3 falhas seguidas e pelo menos um dashboard exportado, o laço **para** com aviso no log e **sem erro**; o contrato só descreve o erro quando nenhum foi exportado.
8. **Falha do reset final.** `coletor.py`, `_exportar_dashboard`: `voltar_ao_original` (que levanta erro se o painel não voltar em 15 s) roda dentro do `try` principal; se falhar no fim, o dashboard todo falha mesmo com todos os CSVs prontos. O contrato não diz o que fazer.
9. **Nome do visual.** `nome_do_visual` devolve título, depois descrição, depois o **tipo**; o contrato cita só título ou descrição automática.
10. **Sufixo de nome repetido.** `sufixo_do_visual` usa o trecho depois do último `_` do id (a parte do visual), 8 caracteres sem traços; o contrato diz "o começo do id". A colisão é calculada só entre os visuais com dados da aba (`pastas_sem_colisao` em `coletor.py`), sem diferença de caixa; o contrato não especifica.
11. **Avisos na abertura.** `abrir_dashboard`/`_fechar_avisos` (`navegador.py`) fecham `#alertCloseButton` e diálogos com botão `close`/`fechar`/`jump in`; não enviam Esc, como o contrato diz ("Fechar avisos (Esc e botões de dispensar)"). O Esc existe no v1 só nas escolhas de controle e no menu sem CSV.
12. **Valor mais novo sem datas.** `_escolher_uma_vez` (`navegador.py`) usa `max(datas or vistas)`: sem opção que comece por dígito, escolhe o maior texto qualquer; o contrato não prevê.
13. **Passo do contrato sem equivalente fixo.** O contrato diz "esperar o visual desenhar até 20 s"; no v1 a mesma espera existe duas vezes (em `ver_bloco` e de novo em `exportar_csv`), com erro diferente (`not_drawn` x erro do dashboard "O visual não desenhou na tela ... para exportar").
14. **Bloco que some no meio.** `ver_bloco` levanta "Um bloco sumiu da aba durante a coleta" e derruba o dashboard; o contrato não descreve o caso.
15. **Espera curta de menu e `force`.** `_sem_menu_conhecidos` (`coletor.py`) devolve vazio com `forcar`, ou seja, `force` também volta a esperar 3 s; o contrato liga `force` só à retomada.
16. **Nome nos logs.** O v1 usa o nome do visual em mensagens de erro e log (`onde = ... visual '<nome>'`); o contrato diz que logs registram "só números, nomes de fase e ids; nunca o texto de um visual".
17. **Safra sem retomada.** A passada da safra não grava manifesto; o contrato não diz se a safra deve ser retomável.
18. Seletores: os do contrato batem com os de `navegador.py`; nenhuma divergência de DOM encontrada.

## 8. Origem

| Parte do guia | Arquivo e função do v1 |
|---|---|
| Passo 1 (perfil, preferências, tamanho de janela) | `quicksight/navegador.py`: `NavegadorQuickSight.abrir`, `fechar` |
| Passo 2 (login, host) | `navegador.py`: `entrar`, `host_permitido`, `_ir`, `_esperar`, `_visiveis`, `MENSAGEM_LOGIN`, `SUFIXOS_LOGIN`, `RE_BASE_CONTA` |
| Passo 3 (inventário) | `navegador.py`: `listar_dashboards`, `RE_DASHBOARD`; `docs/inventario-quicksight.md` (contagens) |
| Passo 4 (abrir, avisos, reset) | `navegador.py`: `abrir_dashboard`, `voltar_ao_original`, `_fechar_avisos`, `_clicar`; `docs/arquitetura.md`, seção QuickSight ("Estado do dashboard") |
| Passos 5 e 6 (blocos firmam, abas) | `navegador.py`: `_esperar_blocos`, `abas`, `ir_para_aba`; `coletor.py`: `nome_de_pasta`, `nomes_das_abas`, `ABA_UNICA` |
| Passo 7 (blocos, classificação) | `navegador.py`: `JS_POSICOES`, `JS_BLOCO`, `blocos`, `ver_bloco`, `ler_visual`, `RE_CONTEXTO`, `TIPOS_SEM_DADOS`; `coletor.py`: `nome_do_visual`, `sufixo_do_visual`, `pastas_sem_colisao` |
| Passos 8 e 9 | `navegador.py`: `JS_PONTO_DO_MOUSE`, `JS_RETANGULO`, `JS_CARREGANDO`, `_esperar_parado`, `_esperar_carga`, `_mover`, `exportar_csv` |
| Passo 10 (Blob) | `navegador.py`: `GANCHO_CSV`, `_pedir_csv`, `_ler_csv`, `TAMANHO_PEDACO`, `_arquivos_baixados`, `_arquivo_novo`, `_aviso_de_erro`, `Cronometro` |
| Passo 11 (CSV sem cabeçalho) | `navegador.py`: `csv_sem_cabecalho`, `exportar_csv`; `docs/arquitetura.md` ("Tabela ainda carregando (#45)") |
| Passo 12 (lento, recarga, aba parada) | `coletor.py`: `_exportar_dashboard` (`pedir`), `SEM_TEMPO_SEGUIDOS_ABA`, `SEM_TEMPO_SEGUIDOS_MAXIMO`; `navegador.py`: `CsvNaoChegou`; `docs/arquitetura.md` ("Visual sem CSV no prazo", "Aba parada (#29)") |
| Passo 13 (staging, promoção) | `coletor.py`: `_gravar_dashboard`, `_mover`, `contar_linhas`, `data_local`, `nome_do_csv` |
| Passo 14 (retomada) | `coletor.py`: `Retomada`, `SITUACOES_RETOMAVEIS`, `_limpar_parcial`, `_retomada_valida` |
| Passo 15 (lentos conhecidos) | `coletor.py`: `_retentativa_da_aba`, `_sem_tempo_conhecidos`, `SITUACOES_SEM_TEMPO` |
| Passo 16 (safra) | `navegador.py`: `escolher_no_controle`, `_escolher_uma_vez`, `_valor_do_controle`, `_opcoes_visiveis`, `JS_ROLAR_LISTAS`, `TENTATIVAS_CONTROLE`; `coletor.py`: `SafraCorrente`, `VariantesSafra`, `_exportar_safra`, `_gravar_safra`; `config/fontes.yaml` (bloco `quicksight`, parâmetros `safras`) |
| Passo 17 (memória, queda) | `navegador.py`: `vivo`; `coletor.py`: `NAVEGADOR_FECHOU`, `memoria_do_sistema`, `FALHAS_SEGUIDAS_MAXIMAS`, `_navegar` |
| Passo 18 (metadados, fila, orçamento, datasets, print) | `coletor.py`: `fila`, `_vencido`, `_ha_o_que_fazer`, `_navegar`, `ParametrosQuickSight`, `FASES_DASHBOARD`; `navegador.py`: `datasets`, `print_png`, `JS_PENDENTES_NA_TELA` |
| Passo 19 (log seguro) | `navegador.py` (cabeçalho do módulo, loggers em WARNING), `coletor.py`: `_mensagem`, `resumo_dos_tempos` |
| Seção 5 (testes) | `tests/test_quicksight.py` (classes `DashFalso`, `QuickSightFalso`, `NavegadorFalso`; constante `PAGINA_IMITACAO`; o teste `test_firefox_exporta_csv_do_blob_numa_imitacao_do_quicksight`, marcado `navegador` e ligado por `SENTINELA_TESTE_NAVEGADOR=1`) |
| Contexto e decisões | `docs/arquitetura.md`, linhas 273 a 302 (seção QuickSight); migrações `0013` a `0019` e `0032` a `0034` (tabelas e colunas que o estado do v1 usa; o guia não depende delas) |
| Contrato | `contracts/QS-obter-quicksight.md`, todas as seções |
