"use strict";

/* ---------- Domínios (#55) ----------
   Os domínios de produto e os macrogrupos das rotas do Dream Bank no diretório, com quem responde por elas. O clique
   no domínio abre as rotas numa gaveta ("#/dominios/<id>"), com o componente, a squad, a BU e a origem do responsável.
   O backoffice é unificado: cada rota aparece uma vez, com as marcas que a publicam. O acesso separa as rotas públicas
   (dados abertos e APIs comuns, sem consentimento) das do cliente; a gaveta filtra por ele. Os domínios com produtos
   (Investimentos > Fundos de investimento, no padrão do Open Finance) mostram uma árvore: o domínio na raiz, com o total,
   e os produtos indentados abaixo; recolher o domínio agrupa tudo nele. O produto abre as próprias rotas
   ("#/dominios/<id do produto>"). A gaveta é larga e lista as rotas uma por linha, agrupadas pelo produto, com a rota
   inteira (quebrada só nas barras) e o responsável abaixo, e tem a busca e o filtro do acesso. Quando todos os
   responsáveis vêm da massa de exemplo, um aviso só, no topo, substitui o selo em cada linha.
   #61: acima das rotas, a cobertura pelo GET /api/cobertura, com o filtro Domínio: os indicadores, a cobertura por
   macrogrupo, o status geral das famílias do Dream Bank, os gaps por domínio, a concentração dos gaps por prioridade e
   a lista dos gaps. */

const telaDominios = {
  dados: null, consulta: 0, aberto: null, rotas: null, consultaRotas: 0, acesso: "", busca: "", recolhidos: new Set(),
  exemploGeral: false, lista: null,
};
const FILTROS_ACESSO = [["", "Todas"], ["publica", "Públicas"], ["cliente", "Do cliente"]];

const telaCobertura = { dados: null, consulta: 0, endereco: null };

function abrirDominios(dominioId) {
  telaDominios.aberto = dominioId;
  carregarDominios();
  carregarCobertura();
  if (dominioId) carregarRotasDominio(dominioId);
  else if ($("gaveta-dominio").open) $("gaveta-dominio").close();
}

async function carregarDominios() {
  const consulta = ++telaDominios.consulta;
  let dados;
  try {
    dados = exigirOk(await requisitar("/api/dominios"));
  } catch (e) {
    if (consulta !== telaDominios.consulta) return;
    mostrarErro(e);
    if (!telaDominios.dados) $("dm-conteudo").replaceChildren(h("p", { class: "vazio", text: "Não foi possível carregar os domínios." }));
    return;
  }
  if (consulta !== telaDominios.consulta) return;
  telaDominios.dados = dados;
  limparAviso();
  protegido(renderizarDominios);
}

function seloExemploDominio(exemplo) {
  return exemplo && !telaDominios.exemploGeral ? h("span", { class: "selo exemplo", title: "Responsável pela massa de exemplo do catálogo interno", text: "Exemplo" }) : null;
}

function renderizarDominios() {
  const d = telaDominios.dados;
  if (!d) return;
  // #56: o filtro global de domínio restringe os indicadores e a tabela por domínio
  const filtro = filtrosGlobais().dominio;
  const escolhido = filtro ? d.dominios.find((x) => x.id === filtro) : null;
  const t = escolhido || d.total;
  const sem = t.endpoints - t.com_responsavel;
  $("dm-situacao").textContent = d.atualizado_em
    ? `Mapa refeito em ${formatarDataHora(d.atualizado_em)}, a cada coleta do diretório e do catálogo interno.`
    : "O mapa ainda está vazio: sincronize o diretório.";
  const comEndpoints = d.dominios.filter((x) => x.endpoints > 0 && x.id !== "sem_dominio").length;
  const comRotas = d.dominios.filter((x) => x.endpoints > 0);
  telaDominios.exemploGeral = comRotas.length > 0 && comRotas.every((x) => x.exemplo);
  $("dm-conteudo").replaceChildren(
    escolhido ? h("p", { class: "nota", text: `Só o domínio ${escolhido.nome}, pelo filtro global: os indicadores e a tabela por domínio. Os macrogrupos e a origem do responsável seguem com todos os domínios.` }) : "",
    h("h2", { class: "titulo-secao-dominios", text: "Rotas e responsáveis" }),
    avisoExemploDominios(),
    indicadoresColeta([
      ["Rotas do Dream Bank", t.endpoints, "no diretório, uma vez para todas as marcas"],
      ["Públicas", t.publicas, "sem consentimento do cliente"],
      ["Do cliente", t.do_cliente, "exigem o consentimento"],
      ["Com responsável", t.com_responsavel, t.endpoints ? pct(t.com_responsavel / t.endpoints) : null],
      ["Sem responsável", sem, null, sem > 0],
      ["Squads", t.squads, null],
      ...(escolhido ? [] : [["Domínios", comEndpoints, `de ${d.dominios.filter((x) => x.id !== "sem_dominio").length} configurados`]]),
    ]),
    h("section", { class: "painel" },
      h("h2", { text: "Por domínio" }),
      h("p", { class: "nota", text: "O domínio, o produto e o acesso vêm da família de API (config/dominios.yaml), no padrão do Open Finance. Públicas: dados abertos e APIs comuns, sem consentimento do cliente. Clique para ver as rotas e quem responde por elas." }),
      botoesArvoreDominios(escolhido ? [escolhido] : d.dominios),
      tabelaAgrupamento(escolhido ? [escolhido] : d.dominios, true)),
    h("section", { class: "painel" },
      h("h2", { text: "Por macrogrupo" }),
      tabelaAgrupamento(d.macrogrupos, false)),
    h("section", { class: "painel" },
      h("h2", { text: "Origem do responsável" }),
      h("p", { class: "nota", text: "Pela rota e pela família: parametros.responsaveis do catálogo interno, na config local. Pelo catálogo: a rota do componente em produção no catálogo interno." }),
      h("ul", { class: "lista-simples" },
        ...d.origens.map((o) => h("li", null, h("strong", { text: numero(o.rotas) }), ` ${o.texto.toLowerCase()}`)))));
  // a gaveta aberta direto pelo endereço pode ter chegado antes: o aviso de exemplo e a ordem dos produtos vêm daqui
  if ($("gaveta-dominio").open && telaDominios.rotas) renderizarRotasDominio();
}

/* ---------- Cobertura e gaps por domínio (#61) ---------- */

async function carregarCobertura() {
  const dominio = filtrosGlobais().dominio;
  const endereco = `/api/cobertura${dominio ? `?dominio=${encodeURIComponent(dominio)}` : ""}`;
  const consulta = ++telaCobertura.consulta;
  let dados;
  try {
    dados = exigirOk(await requisitar(endereco));
  } catch (e) {
    if (consulta !== telaCobertura.consulta) return;
    mostrarErro(e);
    return;
  }
  if (consulta !== telaCobertura.consulta) return;
  Object.assign(telaCobertura, { dados, endereco });
  protegido(renderizarCobertura);
}

function pctCobertura(valor) {
  return typeof valor === "number" ? `${valor.toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%` : "—";
}

function renderizarCobertura() {
  const alvo = $("dm-cobertura");
  const d = telaCobertura.dados;
  if (!alvo || !d) return;
  const f = d.fontes;
  const origem = [`Perfil de obrigatoriedade: ${f.perfil.segmento} (${f.perfil.fonte})`];
  if (f.perfil.marcas) origem.push(`com o perfil de ${plural(f.perfil.marcas, "marca", "marcas")} em data/perfil_obrigatoriedade.yaml`);
  if (f.cruzamento === "exemplo") origem.push("cruzamento com a massa de exemplo, fora da conta");
  if (f.cruzamento === null) origem.push("sem o cruzamento com as fontes internas");
  alvo.replaceChildren(
    h("p", { class: "nota", text: origem.join(" · ") }),
    h("div", { class: "indicadores auto indicadores-conformidade" },
      ...d.indicadores.map((ind) => indicadorConformidade({
        rotulo: ind.rotulo, valor: numero(ind.valor), faixa: ind.faixa, dica: ind.dica, linhas: ind.detalhes,
      }))),
    h("div", { class: "grade-cobertura" },
      h("section", { class: "painel" },
        h("h2", { text: "Cobertura por macrogrupo" }),
        h("p", { class: "nota", text: "Das famílias exigidas pelo perfil, quantas o Dream Bank declara no diretório." }),
        macrogruposCobertura(d)),
      h("section", { class: "painel" },
        h("h2", { text: "Status geral" }),
        h("p", { class: "nota", text: "As famílias do Dream Bank (as declaradas e as exigidas). Dependência externa: o único gap é a publicação da certificação, que depende da estrutura do Open Finance." }),
        statusGeralCobertura(d))),
    h("section", { class: "painel" },
      h("h2", { text: "Gaps por domínio" }),
      tabelaGapsPorDominio(d)),
    h("section", { class: "painel" },
      h("h2", { text: "Concentração de gaps" }),
      h("p", { class: "nota", text: `Prioridade pelo prazo do marco: vencido é Alta, até ${d.concentracao.dias_media} dias é Média, o resto (mais longe ou sem prazo) é Baixa. O tamanho da bolha é o número de gaps; a tracejada só tem gaps da massa de exemplo.` }),
      concentracaoCobertura(d)),
    h("section", { class: "painel" },
      h("h2", { text: "Gaps" }),
      listaGapsCobertura(d)));
}

function macrogruposCobertura(d) {
  const linhas = d.macrogrupos.filter((m) => m.exigidas > 0);
  if (!linhas.length) return h("p", { class: "vazio", text: "Nenhuma família exigida pelo perfil." });
  return h("ul", { class: "barras-qualidade barras-cobertura" },
    ...linhas.map((m) => h("li", { title: m.faltando.length ? `Faltam: ${m.faltando.join(", ")}` : `${m.nome}: todas declaradas` },
      h("span", { class: "barra-rotulo", text: m.nome }),
      h("span", { class: "barra-trilho" },
        h("span", { class: "barra-total", style: `width: ${m.pct || 0}%` },
          h("span", { class: `barra-parte cobertura-${m.pct === 100 ? "completa" : "parcial"}`, style: "flex-grow: 1" }))),
      h("span", { class: "barra-valor", text: `${pctCobertura(m.pct)} · ${m.declaradas}/${m.exigidas}` }))));
}

function statusGeralCobertura(d) {
  const total = d.status_geral.reduce((s, x) => s + x.familias, 0);
  if (!total) return h("p", { class: "vazio", text: "Nenhuma família do Dream Bank no filtro." });
  return h("div", null,
    h("div", { class: "barra-status-cobertura", role: "img", "aria-label": d.status_geral.map((x) => `${x.nome}: ${x.familias}`).join(", ") },
      ...d.status_geral.filter((x) => x.familias).map((x) =>
        h("span", { class: `status-cobertura-${x.id}`, style: `flex-grow: ${x.familias}`, title: `${x.nome}: ${x.familias}` }))),
    h("ul", { class: "legenda-qualidade legenda-cobertura" },
      ...d.status_geral.map((x) => h("li", null, h("span", { class: `amostra status-cobertura-${x.id}` }),
        h("strong", { text: numero(x.familias) }), ` ${x.nome} · ${pctCobertura(x.pct)}`))));
}

function seloStatusCobertura(status, nome) {
  return h("span", { class: `selo status-cobertura status-${status}`, text: nome });
}

function tabelaGapsPorDominio(d) {
  if (!d.dominios.length) return h("p", { class: "vazio", text: "Nenhuma família do Dream Bank no filtro." });
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela" },
      h("thead", null, h("tr", null,
        h("th", { text: "Domínio" }), h("th", { text: "Status" }), h("th", { class: "num", text: "Famílias OK" }),
        h("th", { class: "num", text: "Gaps" }), h("th", { text: "Ação esperada" }))),
      h("tbody", null, ...d.dominios.map((x) => h("tr", null,
        h("td", null, h("a", { href: `#/dominios/${encodeURIComponent(x.id)}`, text: x.nome }),
          h("div", { class: "nota", text: x.familias.map((fam) => fam.familia).join(", ") })),
        h("td", null, seloStatusCobertura(x.status, x.status_nome)),
        h("td", { class: "num", text: `${x.ok}/${x.total}` }),
        h("td", { class: "num" }, numero(x.gaps),
          x.gaps_exemplo ? h("div", { class: "nota", text: `+${x.gaps_exemplo} de exemplo` }) : null),
        h("td", null, x.acao ? h("span", { text: x.acao, title: x.acao_gap }) : "—"))))));
}

function concentracaoCobertura(d) {
  const c = d.concentracao;
  if (!c.celulas.length) return h("p", { class: "vazio", text: "Nenhum gap." });
  const maior = Math.max(1, ...c.celulas.map((x) => x.gaps || x.exemplo));
  const celula = (p, dom) => {
    const x = c.celulas.find((y) => y.prioridade === p.id && y.dominio === dom.id);
    if (!x) return h("td", { class: "celula-bolha" });
    const n = x.gaps || x.exemplo;
    const lado = Math.round(14 + 30 * Math.sqrt(n / maior));
    const texto = x.gaps ? `${x.gaps}${x.exemplo ? ` (+${x.exemplo} de exemplo)` : ""}` : `${x.exemplo} de exemplo`;
    return h("td", { class: "celula-bolha" },
      h("span", { class: `bolha-cobertura prioridade-${p.id}${x.gaps ? "" : " so-exemplo"}`, style: `width: ${lado}px; height: ${lado}px`,
        title: `${dom.nome} · ${p.nome}: ${texto}`, text: numero(n) }));
  };
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela tabela-concentracao" },
      h("thead", null, h("tr", null, h("th", { text: "Prioridade" }), ...c.dominios.map((dom) => h("th", { text: dom.nome })))),
      h("tbody", null, ...c.prioridades.map((p) => h("tr", null,
        h("th", { scope: "row", text: p.nome }), ...c.dominios.map((dom) => celula(p, dom)))))));
}

function listaGapsCobertura(d) {
  if (!d.gaps.length) return h("p", { class: "vazio", text: "Nenhum gap no filtro." });
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela" },
      h("thead", null, h("tr", null,
        h("th", { text: "Prioridade" }), h("th", { text: "Gap" }), h("th", { text: "Verificação" }),
        h("th", { text: "Domínio" }), h("th", { text: "Prazo" }), h("th", { text: "Ação esperada" }))),
      h("tbody", null, ...d.gaps.map((g) => h("tr", null,
        h("td", null, h("span", { class: `selo prioridade-cobertura prioridade-${g.prioridade}`, text: g.prioridade_nome })),
        h("td", { class: "celula-causa" }, h("strong", { text: g.titulo }),
          h("div", { class: "nota", text: [g.marca, g.descricao].filter(Boolean).join(" · ") })),
        h("td", null, g.verificacao_nome, h("div", { class: "nota", text: g.fonte_nome }),
          g.exemplo ? h("span", { class: "selo", text: "exemplo", title: "Calculado com a massa de exemplo" }) : null,
          g.externo ? h("span", { class: "selo", text: "externo", title: "Depende da estrutura do Open Finance" }) : null),
        h("td", { text: g.dominio_nome }),
        h("td", { text: g.prazo ? `${g.prazo.slice(8, 10)}/${g.prazo.slice(5, 7)}/${g.prazo.slice(0, 4)}` : "—" }),
        h("td", { text: g.acao }))))));
}

function avisoExemploDominios() {
  return telaDominios.exemploGeral
    ? h("div", { class: "rotulo-exemplo rotulo-exemplo-solto" },
      h("span", { text: "Responsáveis de exemplo · a massa do catálogo interno, até os exports reais em data/interno/" }))
    : null;
}

function botoesArvoreDominios(dominios) {
  const comProdutos = dominios.filter((x) => x.produtos.length).map((x) => x.id);
  if (!comProdutos.length) return null;
  const botao = (texto, acao) => {
    const b = h("button", { type: "button", class: "btn-texto" }, texto);
    b.addEventListener("click", () => { acao(); protegido(renderizarDominios); });
    return b;
  };
  return h("div", { class: "acoes-arvore" },
    botao("Expandir todos", () => telaDominios.recolhidos.clear()),
    botao("Recolher todos", () => comProdutos.forEach((id) => telaDominios.recolhidos.add(id))));
}

function linhaAgrupamento(x, opcoes) {
  const { comLink, nivel, alternador, resumirFamilias } = opcoes;
  const nome = comLink && x.endpoints && x.id
    ? h("a", { href: `#/dominios/${encodeURIComponent(x.id)}`, text: x.nome })
    : h("span", { text: x.nome });
  const familias = resumirFamilias
    ? h("span", { class: "suave", text: `${plural(x.familias.length, "família", "famílias")}, nos produtos abaixo` })
    : (x.familias.length ? x.familias.join(", ") : "nenhuma família do Dream Bank");
  const classes = [x.endpoints ? null : "desligada", nivel ? "linha-filha" : null].filter(Boolean).join(" ");
  return h("tr", { class: classes || null },
    h("td", { class: "celula-arvore" }, alternador, nome, " ", seloExemploDominio(x.exemplo)),
    h("td", { title: x.padroes.length ? `Padrões: ${x.padroes.join(", ")}` : null }, familias),
    h("td", { class: "num", text: numero(x.endpoints) }),
    h("td", { class: "num", text: numero(x.publicas) }),
    h("td", { class: "num", text: numero(x.do_cliente) }),
    h("td", { class: "num", text: x.endpoints ? `${numero(x.com_responsavel)} (${pct(x.com_responsavel / x.endpoints)})` : "—" }),
    h("td", { class: "num", text: numero(x.squads) }));
}

function alternadorDominio(x) {
  const recolhido = telaDominios.recolhidos.has(x.id);
  const botao = h("button", {
    type: "button", class: "alternar-arvore", "aria-expanded": String(!recolhido),
    "aria-label": `${recolhido ? "Expandir" : "Recolher"} os produtos de ${x.nome}`,
    title: recolhido ? "Mostrar os produtos" : "Agrupar no domínio",
  }, recolhido ? "▸" : "▾");
  botao.addEventListener("click", () => {
    if (recolhido) telaDominios.recolhidos.delete(x.id);
    else telaDominios.recolhidos.add(x.id);
    protegido(renderizarDominios);
  });
  return botao;
}

function tabelaAgrupamento(itens, comLink) {
  const linhas = [];
  for (const x of itens) {
    const produtos = (comLink && x.produtos) || [];
    const expandido = produtos.length > 0 && !telaDominios.recolhidos.has(x.id);
    linhas.push(linhaAgrupamento(x, { comLink, nivel: 0, resumirFamilias: expandido && x.familias.length > 0,
      alternador: produtos.length ? alternadorDominio(x) : (comLink ? h("span", { class: "alternar-vazio" }) : null) }));
    if (expandido) {
      for (const p of produtos) linhas.push(linhaAgrupamento(p, { comLink, nivel: 1, alternador: null }));
    }
  }
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela" },
      h("thead", null, h("tr", null,
        h("th", { text: comLink ? "Domínio e produto" : "Macrogrupo" }), h("th", { text: "Famílias" }),
        h("th", { class: "num", text: "Rotas" }), h("th", { class: "num", text: "Públicas" }),
        h("th", { class: "num", text: "Do cliente" }), h("th", { class: "num", text: "Com responsável" }),
        h("th", { class: "num", text: "Squads" }))),
      h("tbody", null, ...linhas)));
}

async function carregarRotasDominio(dominioId) {
  const consulta = ++telaDominios.consultaRotas;
  const gaveta = $("gaveta-dominio");
  $("gaveta-dominio-titulo").textContent = "Domínio";
  $("gaveta-dominio-conteudo").replaceChildren(h("p", { class: "vazio", text: "Carregando…" }));
  if (!gaveta.open) gaveta.showModal();
  let r;
  try {
    r = await requisitar(`/api/dominios/${encodeURIComponent(dominioId)}/rotas`);
    if (r.status !== 404) exigirOk(r);
  } catch (e) {
    if (consulta !== telaDominios.consultaRotas) return;
    mostrarErro(e);
    $("gaveta-dominio-conteudo").replaceChildren(h("p", { class: "vazio", text: "Não foi possível carregar as rotas." }));
    return;
  }
  if (consulta !== telaDominios.consultaRotas) return;
  if (r.status === 404) {
    $("gaveta-dominio-conteudo").replaceChildren(h("p", { class: "vazio", text: (r.corpo && r.corpo.detail) || "Domínio inexistente." }));
    return;
  }
  if (!telaDominios.rotas || telaDominios.rotas.id !== r.corpo.id) {
    telaDominios.acesso = "";
    telaDominios.busca = "";
  }
  telaDominios.rotas = r.corpo;
  protegido(renderizarRotasDominio);
}

function hierarquiaDaRota(x) {
  return ["bu", "n1", "n2", "n3", "n4", "n5"].filter((c) => x[c]).map((c) => `${c.toUpperCase()}: ${x[c]}`).join(" · ");
}

function filtroAcessoDominio(rotas) {
  return h("div", { class: "segmentado", role: "group", "aria-label": "Filtrar as rotas pelo acesso" },
    ...FILTROS_ACESSO.map(([valor, rotulo]) => {
      const quantas = valor ? rotas.filter((x) => x.acesso === valor).length : rotas.length;
      const botao = h("button", { type: "button", "data-acesso": valor, "aria-pressed": String(telaDominios.acesso === valor) },
        `${rotulo} (${numero(quantas)})`);
      botao.addEventListener("click", () => {
        telaDominios.acesso = valor;
        for (const b of botao.parentElement.children) b.setAttribute("aria-pressed", String(b.dataset.acesso === valor));
        protegido(renderizarListaRotasDominio);
      });
      return botao;
    }));
}

function buscaRotasDominio() {
  const campo = h("input", { type: "search", placeholder: "Rota, família, componente ou squad", autocomplete: "off",
    "aria-label": "Buscar nas rotas" });
  campo.value = telaDominios.busca;
  campo.addEventListener("input", () => { telaDominios.busca = campo.value; protegido(renderizarListaRotasDominio); });
  return h("label", { class: "busca-rotas" }, campo);
}

/* A rota inteira, quebrável só depois das barras; o prefixo /open-banking, comum a todas, fica apagado. */
function rotaQuebravel(rota) {
  const prefixo = rota.startsWith("/open-banking/") ? "/open-banking" : "";
  const partes = rota.slice(prefixo.length).split("/").slice(1);
  const code = h("code", { class: "rota-completa" }, prefixo ? h("span", { class: "suave", text: prefixo }) : null);
  for (const parte of partes) code.append("/", parte, document.createElement("wbr"));
  return code;
}

function itemRotaDominio(x) {
  const marcas = x.marcas.length > 1 ? `${x.marcas.length} marcas` : (x.marcas[0] || "nenhuma marca");
  const dado = (rotulo, valor, dica) => h("span", { class: "rota-dado", title: dica || null },
    h("span", { class: "rota-rotulo", text: rotulo }), " ", valor);
  return h("li", { class: x.origem === "nenhum" ? "rota-item sem-responsavel" : "rota-item" },
    h("div", { class: "rota-linha" },
      h("span", { title: x.familia_api ? `Família: ${x.familia_api}` : null }, rotaQuebravel(x.rota)),
      h("span", { class: `selo acesso-${x.acesso}`, text: x.acesso_texto })),
    h("div", { class: "rota-meta" },
      dado("Componente", x.componente || "sem responsável"),
      dado("Squad", h("span", null, x.squad || "—", " ", seloExemploDominio(x.exemplo)), hierarquiaDaRota(x)),
      dado("Marcas", marcas, x.marcas.join(", ")),
      dado("Origem", x.origem_texto)));
}

function rotasFiltradasDominio() {
  const termo = telaDominios.busca.trim().toLowerCase();
  return telaDominios.rotas.rotas.filter((x) => (!telaDominios.acesso || x.acesso === telaDominios.acesso)
    && (!termo || [x.rota, x.familia_api, x.componente, x.squad].some((v) => v && v.toLowerCase().includes(termo))));
}

/* Os grupos pelo produto, na ordem da config (a da árvore); sem produtos, um grupo só, sem título. */
function gruposRotasDominio(d, rotas) {
  if (!d.com_produtos) return [[null, rotas]];
  const dominio = telaDominios.dados && telaDominios.dados.dominios.find((x) => x.id === d.dominio);
  const ordem = dominio ? dominio.produtos.map((p) => p.nome) : [];
  const grupos = new Map(ordem.map((nome) => [nome, []]));
  for (const x of rotas) {
    if (!grupos.has(x.produto_nome)) grupos.set(x.produto_nome, []);
    grupos.get(x.produto_nome).push(x);
  }
  return [...grupos].filter(([, itens]) => itens.length);
}

function renderizarListaRotasDominio() {
  const d = telaDominios.rotas;
  const rotas = rotasFiltradasDominio();
  const sem = rotas.filter((x) => x.origem === "nenhum").length;
  const filtrado = telaDominios.acesso || telaDominios.busca.trim();
  telaDominios.lista.replaceChildren(
    h("p", { class: "nota", "aria-live": "polite",
      text: `${plural(rotas.length, "rota", "rotas")}${filtrado ? ` de ${numero(d.rotas.length)}` : ""}; ${plural(sem, "sem responsável", "sem responsável")}.` }),
    ...(rotas.length
      ? gruposRotasDominio(d, rotas).map(([produto, itens]) => h("section", { class: "rotas-grupo" },
        produto ? h("h3", null, produto, " ", h("span", { class: "suave", text: `· ${numero(itens.length)}` })) : null,
        h("ul", { class: "rotas-lista" }, ...itens.map(itemRotaDominio))))
      : [h("p", { class: "vazio", text: filtrado ? "Nenhuma rota com esse filtro." : "Nenhuma rota do Dream Bank aqui." })]));
}

function renderizarRotasDominio() {
  const d = telaDominios.rotas;
  if (!d) return;
  $("gaveta-dominio-titulo").textContent = d.nome;
  const exemplo = telaDominios.exemploGeral && d.rotas.some((x) => x.exemplo)
    ? h("div", { class: "rotulo-exemplo" }, h("span", { text: "Responsáveis de exemplo · massa do catálogo interno" }))
    : null;
  telaDominios.lista = h("div", { class: "rotas-corpo" });
  $("gaveta-dominio-conteudo").replaceChildren(
    exemplo,
    d.rotas.length ? h("div", { class: "rotas-controles" }, filtroAcessoDominio(d.rotas), buscaRotasDominio()) : null,
    telaDominios.lista);
  renderizarListaRotasDominio();
}

function ligarGavetaDominio() {
  const gaveta = $("gaveta-dominio");
  $("gaveta-dominio-fechar").addEventListener("click", () => gaveta.close());
  gaveta.addEventListener("click", (ev) => { if (ev.target === gaveta) gaveta.close(); });
  gaveta.addEventListener("close", () => {
    telaDominios.aberto = null;
    if (/^#\/dominios\/./.test(location.hash)) history.replaceState(null, "", comFiltrosGlobais("#/dominios"));
  });
}
