"use strict";

/* Riscos e problemas (#32): as abas Riscos, Problemas, Incidentes e A triar, com os filtros no endereço, e os
   detalhes do problema e do risco, com a linha do tempo e as ações manuais. Usa os utilitários de app.js (h, $,
   requisitar, exigirOk, mostrarErro, limparAviso, protegido, formatarDataHora, haQuanto, dois, numero, plural e o
   `estado`), que é carregado antes. */

const ESPERA_TEXTO_MS = 250;
const EVENTOS_POR_VEZ = 100;
const DIAS_PRAZO_PROXIMO = 15;
const DIA_MS = 86400000;
const CHAVE_USUARIO = "sentinela.usuario";
const FORA_DO_MANUAL = "fora_do_manual";
const TITULO_MINIMO = 3;
const TITULO_MAXIMO = 200;
const DIAS_MAXIMOS_ACEITE = 365;
const CANDIDATOS_TRIAGEM = 50;
const DESTINOS_JUNTAR = 2000;
const ERRO_DE_REDE = "Não foi possível falar com o servidor. Verifique a conexão e tente de novo.";

const STATUS_TEXTO = { aberto: "Aberto", resolvido: "Resolvido", fechado: "Fechado" };
const CONDICAO_TEXTO = { veredito: "Veredito", previa: "Prévia do mês", plano: "Plano de adequação", problema: "Problemas do item", manual: "Aberto à mão" };
const CONDICAO_EXPLICACAO = {
  veredito: "Aberto pelo veredito oficial: o item fechou não conforme no último mês avaliado. Resolve sozinho quando o veredito deixar de apontar o item.",
  previa: "Aberto pela prévia do Sentinela no mês ainda não apurado. Resolve sozinho quando a prévia deixar de apontar o item.",
  plano: "Aberto pelo plano de adequação em andamento do item, no cronograma do painel de indicadores de monitoramento. É não conforme com entrega atrasada ou ocorrência reiterada, e atenção com as entregas em dia. Resolve sozinho quando o plano for encerrado.",
  problema: "Aberto porque algum problema do item ficou antigo, grande ou reincidente. Resolve sozinho quando nenhum problema do item disparar a regra.",
  manual: "Aberto à mão a partir de um problema. Só fecha à mão.",
};
const GRAVIDADE_TEXTO = { nc: "Não conforme", atencao: "Atenção" };
const TRIADO_TEXTO = { coleta: "pela coleta", regra: "por regra de triagem", manual: "à mão" };
const ACAO_TITULO = {
  triar: "Incidentes triados", tirar_do_problema: "Incidente tirado do problema", juntar: "Juntado",
  renomear: "Renomeado", definir_item: "Item definido", fechar: "Fechado", destravar: "Destravado",
  abrir_risco: "Aberto à mão", aceitar_risco: "Aceito", revogar_aceite: "Aceite revogado", fechar_risco: "Fechado",
  ligar_regra: "Regra ligada", desligar_regra: "Regra desligada",
};

/* Os filtros de cada aba com o valor padrão; o que fica no padrão não vai para o endereço. */
const ABAS = {
  riscos: { titulo: "Riscos", filtros: { item: "", condicao: "", status: "aberto" } },
  problemas: {
    titulo: "Problemas",
    filtros: { origem: "", item: "", familia: "", marca: "", status: "aberto", texto: "", ordem: "prazo" },
  },
  incidentes: {
    titulo: "Incidentes",
    filtros: { origem: "", situacao: "todos", status: "aberto", texto: "", prazo: "", problema: "" },
  },
  triar: { titulo: "A triar", filtros: { origem: "", texto: "" } },
};
// Os filtros de opções fixas: um valor que não está entre elas (um link antigo, um erro de digitação) volta ao padrão.
const FILTROS_FIXOS = { riscos: ["condicao", "status"], problemas: ["status", "ordem"], incidentes: ["situacao", "status"], triar: [] };

const telaAbas = {
  aba: "problemas",
  endereco: "#/incidentes/problemas",
  rolagem: null, // { endereco, y }: a posição da aba antes de abrir um detalhe
  temporizadorTexto: null,
  contagens: null,
  consultaContagens: 0,
  itensManual: null, // [{ codigo, nome }], na ordem do manual
  estados: Object.fromEntries(Object.entries(ABAS).map(([aba, def]) =>
    [aba, { filtros: { ...def.filtros }, dados: null, enderecoDados: null, carregadaEm: null, consulta: 0 }])),
};

const telaTriar = {
  selecao: new Map(), // id → incidente: só da mesma fonte
  caixas: new Map(), // id → { caixa, linha } da tabela desenhada
  caixaTodos: null,
  regras: null,
  consultaRegras: 0,
  consultaCandidatos: 0,
  consultaPrevia: 0,
  origemCandidatos: null,
  temporizadorBusca: null,
  temporizadorPrevia: null,
  retorno: null, // os nós da confirmação da última triagem ou mudança de regra
  acao: null, // a regra com o formulário de ligar ou desligar aberto
  formulario: null,
};

const telaDetalhe = {
  prefixo: "d", // os ids das seções, diferentes dos do detalhe do risco
  id: null,
  dados: null,
  consulta: 0,
  mostrar: EVENTOS_POR_VEZ,
  acao: null, // a ação com o formulário aberto
  formulario: null, // o formulário aberto, reaproveitado entre desenhos para não perder o que foi digitado
  retorno: null, // { id, texto }: a confirmação da última ação, mostrada no problema `id`
};

const telaRisco = {
  prefixo: "rd",
  id: null,
  dados: null,
  consulta: 0,
  mostrar: EVENTOS_POR_VEZ,
  acao: null,
  formulario: null,
  retorno: null,
};

/* ---------- Textos ---------- */

function textoStatus(status) {
  return STATUS_TEXTO[status] || status || "—";
}

function nomeFonte(origem) {
  const fonte = estado.resumo && (estado.resumo.fontes || []).find((f) => f.id === origem);
  return fonte && fonte.nome ? fonte.nome : origem || "—";
}

function vezes(n) {
  return n === 1 ? "1 vez" : `${numero(n)} vezes`;
}

function dias(n) {
  return n === 1 ? "1 dia" : `${numero(n)} dias`;
}

function formatarData(iso) {
  const d = new Date(iso);
  if (!iso || Number.isNaN(d.getTime())) return "—";
  return `${dois(d.getDate())}/${dois(d.getMonth() + 1)}/${d.getFullYear()}`;
}

/* "aaaa-mm-dd" → "dd/mm/aaaa", sem passar pelo fuso. */
function formatarDia(dia) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(dia || "");
  return m ? `${m[3]}/${m[2]}/${m[1]}` : "—";
}

function diaLocal(data) {
  return `${data.getFullYear()}-${dois(data.getMonth() + 1)}-${dois(data.getDate())}`;
}

function diaDaqui(n) {
  const data = new Date();
  data.setDate(data.getDate() + n);
  return diaLocal(data);
}

function haQuantoTempo(iso) {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return null;
  return Date.now() - t < 60000 ? "agora há pouco" : `há ${haQuanto(iso)}`;
}

/* O prazo só importa enquanto o problema ou o incidente está aberto. */
function situacaoPrazo(prazo, emAberto) {
  if (!prazo || !emAberto) return null;
  const t = new Date(prazo).getTime();
  if (Number.isNaN(t)) return null;
  const restante = (t - Date.now()) / DIA_MS;
  if (restante < 0) {
    const atraso = Math.floor(-restante);
    return { classe: "vencido", texto: atraso < 1 ? "Prazo vencido há menos de 1 dia" : `Prazo vencido há ${dias(atraso)}` };
  }
  if (restante <= DIAS_PRAZO_PROXIMO) {
    const faltam = Math.floor(restante);
    return { classe: "proximo", texto: faltam < 1 ? "Prazo vence em menos de 1 dia" : `Prazo vence em ${dias(faltam)}` };
  }
  return { classe: "", texto: `Prazo em ${formatarData(prazo)}` };
}

function celulaPrazo(prazo, emAberto) {
  const situacao = situacaoPrazo(prazo, emAberto);
  if (situacao) return h("span", { class: `prazo ${situacao.classe}`, title: formatarDataHora(prazo), text: situacao.texto });
  return h("span", { class: "suave", text: prazo ? formatarData(prazo) : "Sem prazo" });
}

function nomeDoItem(codigo) {
  const item = (telaAbas.itensManual || []).find((i) => i.codigo === codigo);
  return item ? item.nome : null;
}

/* "2.5 · Nome do item", ou "Fora do manual" para o que não tem item. */
function textoItem(codigo, nome) {
  if (!codigo || codigo === FORA_DO_MANUAL) return "Fora do manual";
  const n = nome || nomeDoItem(codigo);
  return n ? `${codigo} · ${n}` : codigo;
}

function celulaItem(codigo, nome) {
  if (!codigo || codigo === FORA_DO_MANUAL) return h("span", { class: "suave", text: "Fora do manual" });
  const n = nome || nomeDoItem(codigo);
  return [h("span", { class: "manual-codigo", text: codigo }), n ? h("small", { class: "suave", text: n }) : null];
}

/* "2026-10" → "10/2026" */
function textoMarco(marco) {
  const m = /^(\d{4})-(\d{2})/.exec(marco || "");
  return m ? `${m[2]}/${m[1]}` : "—";
}

/* A referência do objeto na fonte: "chamado:<id>", "pcm:<indicador>/<aaaa-mm-dd>" ou "iqd:<aaaa-mm>". */
function textoReferencia(referencia) {
  if (!referencia) return "—";
  let m = /^chamado:(.+)$/.exec(referencia);
  if (m) return `Chamado ${m[1]}`;
  m = /^pcm:([^/]+)\/(\d{4}-\d{2}-\d{2})$/.exec(referencia);
  if (m) return `PCM ${m[1]} em ${formatarDia(m[2])}`;
  m = /^iqd:(\d{4}-\d{2})$/.exec(referencia);
  if (m) return `IQD de ${textoMarco(m[1])}`;
  return referencia;
}

function escopoLegivel(escopo) {
  const chamado = /chamado\/(\d+)/.exec(escopo || "");
  return chamado ? `Chamado ${chamado[1]}` : escopo || "—";
}

function tituloProblema(p) {
  return p.titulo || p.descricao || p.tipo || `Problema #${p.id}`;
}

function normalizarEspacos(valor) {
  return String(valor || "").split(/\s+/).filter(Boolean).join(" ");
}

function conferirTitulo(titulo) {
  return titulo.length < TITULO_MINIMO || titulo.length > TITULO_MAXIMO
    ? `O nome do problema precisa ter de ${TITULO_MINIMO} a ${TITULO_MAXIMO} caracteres.`
    : null;
}

function riscoAceito(r) {
  if (typeof r.aceito === "boolean") return r.aceito;
  return !!r.aceito_ate && new Date(r.aceito_ate).getTime() > Date.now();
}

function selo(classe, texto, titulo) {
  return h("span", { class: `selo ${classe}`, text: texto, title: titulo });
}

function selosProblema(p) {
  return h("div", { class: "selos" },
    selo(`status-${p.status}`, textoStatus(p.status)),
    p.criado_por === "triagem" ? selo("origem-triagem", "Da triagem", "Nasceu da triagem: o nome e o item são de quem triou") : null,
    p.titulo_manual && p.criado_por !== "triagem" ? selo("manual", "Nome à mão", "A coleta não troca o nome dado à mão") : null,
    p.item_manual && p.criado_por !== "triagem" ? selo("manual", "Item à mão", "A coleta não troca o item dado à mão") : null,
    p.riscos_abertos ? selo("risco", plural(p.riscos_abertos, "risco aberto", "riscos abertos")) : null,
    p.exemplo ? selo("exemplo", "Dado de exemplo") : null);
}

function selosRisco(r) {
  const aceito = riscoAceito(r);
  return h("div", { class: "selos" },
    selo(`condicao-${r.condicao}`, CONDICAO_TEXTO[r.condicao] || r.condicao),
    selo(`gravidade-${r.gravidade}`, GRAVIDADE_TEXTO[r.gravidade] || r.gravidade),
    aceito ? selo("aceito", `Aceito até ${formatarData(r.aceito_ate)}`) : selo(`status-${r.status}`, textoStatus(r.status)),
    r.exemplo ? selo("exemplo", "Dado de exemplo") : null);
}

function lerUsuario() {
  try {
    return localStorage.getItem(CHAVE_USUARIO) || "";
  } catch (e) {
    return "";
  }
}

function gravarUsuario(usuario) {
  try {
    localStorage.setItem(CHAVE_USUARIO, usuario);
  } catch (e) {
    /* sem armazenamento no navegador: a pessoa digita o nome de novo na próxima ação */
  }
}

function textoDoErro(r) {
  if (r.corpo && typeof r.corpo.detail === "string") return r.corpo.detail;
  if (r.status === 422) return "O servidor recusou os dados enviados (HTTP 422).";
  return `O servidor respondeu com erro (HTTP ${r.status}).`;
}

function postarJson(url, corpo) {
  return requisitar(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) });
}

function desenharIndicadores(elemento, itens) {
  elemento.replaceChildren(...itens.map(([rotulo, valor, alerta, link]) =>
    h(link ? "a" : "div", { class: alerta ? "indicador alerta" : "indicador", href: link },
      h("div", { class: "valor", text: numero(valor) }),
      h("div", { class: "rotulo", text: rotulo }))));
}

function tabela(cabecalhos, linhas, classe = "") {
  return h("table", { class: `tabela ${classe}`.trim() },
    h("thead", null, h("tr", null, ...cabecalhos.map((c) => (typeof c === "string" ? h("th", { scope: "col", text: c }) : c)))),
    h("tbody", null, ...linhas));
}

/* ---------- Itens do manual ----------
   A lista vem da API dos riscos, na ordem do manual. Sem itens lidos (o veredito nunca foi sincronizado), o campo do
   item vira texto livre: a API só confere o código quando conhece os itens. */

async function carregarItensManual() {
  if (telaAbas.itensManual) return;
  try {
    const corpo = exigirOk(await requisitar("/api/riscos?status=fechado&condicao=manual"));
    telaAbas.itensManual = corpo.itens || [];
  } catch (e) {
    return; // o campo segue como texto livre
  }
  protegido(atualizarCamposItem);
}

/* `comFora`: a opção "Fora do manual" (valor vazio) vem primeiro; sem ela, o padrão é o primeiro item. */
function campoItem(rotulo, atual, comFora = true) {
  const caixa = h("label", { class: "campo", "data-campo-item": comFora ? "com-fora" : "sem-fora", "data-rotulo": rotulo });
  desenharCampoItem(caixa, atual);
  return caixa;
}

function desenharCampoItem(caixa, atual) {
  const itens = telaAbas.itensManual || [];
  const comFora = caixa.getAttribute("data-campo-item") !== "sem-fora";
  const valor = atual && atual !== FORA_DO_MANUAL ? atual : "";
  let controle;
  let dica = null;
  if (itens.length) {
    const pares = itens.map((i) => [i.codigo, textoItem(i.codigo, i.nome)]);
    if (valor && !itens.some((i) => i.codigo === valor)) pares.push([valor, valor]);
    controle = h("select", { name: "item" },
      comFora ? h("option", { value: "" }, "Fora do manual") : null,
      ...pares.map(([codigo, texto]) => h("option", { value: codigo }, texto)));
    controle.value = valor || (comFora ? "" : pares[0][0]);
  } else {
    controle = h("input", { name: "item", type: "text", maxlength: 40, autocomplete: "off", placeholder: "Ex.: 2.5", value: valor });
    dica = h("small", { class: "suave",
      text: comFora
        ? "Os itens do manual ainda não foram lidos: digite o código ou deixe vazio para Fora do manual."
        : "Os itens do manual ainda não foram lidos: digite o código ou deixe vazio para usar o item do problema." });
  }
  caixa.replaceChildren(h("span", { text: caixa.getAttribute("data-rotulo") }), controle, dica);
}

function atualizarCamposItem() {
  for (const caixa of document.querySelectorAll("[data-campo-item]")) {
    const controle = caixa.querySelector('[name="item"]');
    desenharCampoItem(caixa, controle ? controle.value : "");
  }
}

/* ---------- Abas ---------- */

/* O endereço da aba com os filtros dela fora do padrão e, com `globais`, os filtros globais do portal (#56). */
function enderecoAba(aba, filtros, globais = true) {
  const params = new URLSearchParams();
  for (const [chave, padrao] of Object.entries(ABAS[aba].filtros)) {
    const valor = String(filtros[chave] || "").trim();
    if (valor && valor !== padrao) params.set(chave, valor);
  }
  const consulta = params.toString();
  const endereco = consulta ? `#${CAMINHO_ABA[aba]}?${consulta}` : `#${CAMINHO_ABA[aba]}`;
  return globais ? comFiltrosGlobais(endereco) : endereco;
}

function controlesFiltro(aba) {
  return document.querySelectorAll(`#aba-${aba} [data-filtro]`);
}

/* Abre a aba com os filtros do endereço. */
function abrirAba(aba, params) {
  const nome = ABAS[aba] ? aba : "riscos";
  const filtros = { ...ABAS[nome].filtros };
  for (const chave of Object.keys(filtros)) {
    const valor = params.get(chave);
    if (valor != null) filtros[chave] = valor;
  }
  for (const controle of controlesFiltro(nome)) {
    const chave = controle.dataset.filtro;
    if (FILTROS_FIXOS[nome].includes(chave) && ![...controle.options].some((o) => o.value === filtros[chave])) {
      filtros[chave] = ABAS[nome].filtros[chave];
    }
  }
  if (nome === "incidentes") {
    if (filtros.prazo !== "vencido") filtros.prazo = "";
    if (!/^\d+$/.test(filtros.problema)) filtros.problema = "";
  }
  if (telaAbas.aba !== nome) telaTriar.retorno = null;
  telaAbas.aba = nome;
  telaAbas.estados[nome].filtros = filtros;
  telaAbas.endereco = enderecoAba(nome, filtros);
  mostrarAba();
  mostrarFiltros(nome);
  if (telaAbas.estados[nome].enderecoDados === telaAbas.endereco) protegido(renderizarAba);
  else $("rp-situacao").textContent = "Carregando…";
  carregarAba();
  carregarContagensAbas();
}

function mostrarAba() {
  const atual = telaAbas.aba;
  for (const aba of Object.keys(ABAS)) $(`aba-${aba}`).hidden = aba !== atual;
  // #56: Riscos e planos é um item do menu, sem as abas de Incidentes
  $("abas-incidentes").hidden = atual === "riscos";
  $("rp-titulo").textContent = atual === "riscos" ? "Riscos e planos" : "Incidentes";
  for (const link of document.querySelectorAll("[data-aba]")) {
    const aba = link.dataset.aba;
    const ativa = aba === atual;
    link.classList.toggle("ativa", ativa);
    if (ativa) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
    link.setAttribute("href", enderecoAba(aba, telaAbas.estados[aba].filtros)); // a aba lembra os filtros
  }
  document.title = `Sentinela OPF · ${ABAS[atual].titulo}`;
}

function mostrarFiltros(aba) {
  const filtros = telaAbas.estados[aba].filtros;
  for (const controle of controlesFiltro(aba)) {
    const valor = filtros[controle.dataset.filtro] || "";
    if (controle.type === "checkbox") {
      controle.checked = valor === controle.value;
      continue;
    }
    if (controle.tagName === "SELECT" && ![...controle.options].some((o) => o.value === valor)) {
      controle.append(h("option", { value: valor }, valor));
    }
    controle.value = valor;
  }
  if (aba === "incidentes") filtroDoProblema();
}

/* O filtro por problema não tem controle: vem do link "ver na aba Incidentes" do detalhe. */
function filtroDoProblema() {
  const id = telaAbas.estados.incidentes.filtros.problema;
  const area = $("i-filtro-problema");
  area.hidden = !id;
  if (!id) {
    area.replaceChildren();
    return;
  }
  const tirar = h("button", { type: "button", class: "btn-texto" }, "Mostrar os de todos os problemas");
  tirar.addEventListener("click", () => {
    telaAbas.estados.incidentes.filtros.problema = "";
    filtroDoProblema();
    aplicarFiltros("incidentes");
  });
  area.replaceChildren("Só os incidentes do ", h("a", { href: `#/incidentes/problemas/${id}`, text: `problema #${id}` }), ". ", tirar);
}

function aplicarFiltros(aba = telaAbas.aba) {
  if (aba !== telaAbas.aba || estado.tela !== "riscosProblemas") return;
  telaAbas.endereco = enderecoAba(aba, telaAbas.estados[aba].filtros);
  if (location.hash !== telaAbas.endereco) history.replaceState(null, "", telaAbas.endereco);
  mostrarAba();
  carregarAba();
}

function limparFiltros(aba) {
  telaAbas.estados[aba].filtros = { ...ABAS[aba].filtros };
  mostrarFiltros(aba);
  aplicarFiltros(aba);
}

function urlDaAba(aba, filtros) {
  const params = new URLSearchParams();
  for (const [chave, valor] of Object.entries(filtros)) {
    if (String(valor || "").trim()) params.set(chave, String(valor).trim());
  }
  if (aba === "triar") {
    params.set("situacao", "a_triar");
    return `/api/incidentes?${params}`;
  }
  return `/api/${aba}?${params}`;
}

async function carregarAba() {
  const aba = telaAbas.aba;
  const estadoAba = telaAbas.estados[aba];
  const endereco = telaAbas.endereco;
  const consulta = ++estadoAba.consulta;
  if (aba === "triar") carregarRegras();
  let corpo;
  try {
    corpo = exigirOk(await requisitar(urlDaAba(aba, estadoAba.filtros)));
  } catch (e) {
    if (consulta !== estadoAba.consulta || aba !== telaAbas.aba) return;
    mostrarErro(e);
    if (estadoAba.enderecoDados !== telaAbas.endereco) $("rp-situacao").textContent = "Dados indisponíveis";
    return;
  }
  if (consulta !== estadoAba.consulta) return; // uma resposta antiga não sobrescreve a do filtro atual
  Object.assign(estadoAba, { dados: corpo, enderecoDados: endereco, carregadaEm: new Date().toISOString() });
  limparAviso();
  if (aba === telaAbas.aba) protegido(renderizarAba);
}

/* Desenha a aba aberta. O resumo também chama, quando chega: os nomes das fontes vêm dele. */
function renderizarAba() {
  const aba = telaAbas.aba;
  const estadoAba = telaAbas.estados[aba];
  if (!estadoAba.dados || estadoAba.enderecoDados !== telaAbas.endereco) return;
  const desenhar = { riscos: renderizarRiscos, problemas: renderizarProblemas, incidentes: renderizarIncidentes, triar: renderizarTriar };
  desenhar[aba](estadoAba.dados, estadoAba);
  const rolagem = telaAbas.rolagem;
  if (rolagem && rolagem.endereco === telaAbas.endereco && estado.tela === "riscosProblemas") window.scrollTo(0, rolagem.y);
  telaAbas.rolagem = null;
}

function guardarRolagemLista() {
  telaAbas.rolagem = { endereco: telaAbas.endereco, y: window.scrollY };
}

function situacaoDaLista(texto, estadoAba) {
  $("rp-situacao").textContent = `${texto} · atualizado em ${formatarDataHora(estadoAba.carregadaEm)}`;
}

function preencherSelect(aba, select, pares, rotuloTodos) {
  const atual = telaAbas.estados[aba].filtros[select.dataset.filtro] || "";
  const lista = [...pares];
  if (atual && !lista.some(([valor]) => valor === atual)) lista.push([atual, atual]);
  select.replaceChildren(h("option", { value: "" }, rotuloTodos), ...lista.map(([valor, texto]) => h("option", { value: valor }, texto)));
  select.value = atual;
}

function mostrarVazio(elemento, vazio, texto) {
  elemento.hidden = !vazio;
  elemento.textContent = vazio ? texto : "";
}

function mostrarLimite(elemento, mostrados, total, singular, varios) {
  elemento.hidden = mostrados >= total;
  elemento.textContent = `Mostrando os ${numero(mostrados)} primeiros de ${plural(total, singular, varios)}. Use os filtros para refinar.`;
}

function filtrosNoPadrao(aba) {
  return enderecoAba(aba, telaAbas.estados[aba].filtros, false) === `#${CAMINHO_ABA[aba]}`;
}

/* Os números das abas: riscos abertos sem aceite, problemas abertos, incidentes abertos e os a triar. Cada um vem
   sem os filtros da aba, entre os dados visíveis (o de exemplo só na fonte sem coleta real). */
async function carregarContagensAbas() {
  const consulta = ++telaAbas.consultaContagens;
  let respostas;
  try {
    respostas = await Promise.all(["/api/riscos", "/api/problemas?limite=1", "/api/incidentes?limite=1"]
      .map(async (url) => exigirOk(await requisitar(url))));
  } catch (e) {
    return; // a aba aberta mostra o erro
  }
  if (consulta !== telaAbas.consultaContagens) return;
  const [riscos, problemas, incidentes] = respostas;
  const semItens = !telaAbas.itensManual;
  telaAbas.itensManual = riscos.itens || [];
  telaAbas.contagens = {
    riscos: riscos.contagens.abertos, aceitos: riscos.contagens.aceitos, problemas: problemas.total,
    incidentes: incidentes.contagens.abertos, triar: incidentes.contagens.a_triar,
  };
  protegido(renderizarContagensAbas);
  if (semItens) protegido(atualizarCamposItem);
}

function renderizarContagensAbas() {
  const c = telaAbas.contagens;
  if (!c) return;
  for (const aba of Object.keys(ABAS)) {
    const el = $(`n-${aba}`);
    el.textContent = numero(c[aba]);
    el.classList.toggle("alerta", aba === "riscos" && c.riscos > 0);
  }
}

/* ---------- Aba Riscos ---------- */

function renderizarRiscos(d, estadoAba) {
  // os itens do manual e, depois deles, os itens com risco que o manual lido não traz
  const itens = (d.itens || []).map((i) => [i.codigo, textoItem(i.codigo, i.nome)]);
  for (const grupo of d.por_item) {
    if (grupo.item !== FORA_DO_MANUAL && !itens.some(([codigo]) => codigo === grupo.item)) itens.push([grupo.item, textoItem(grupo.item, grupo.nome)]);
  }
  preencherSelect("riscos", $("r-item"), [...itens, [FORA_DO_MANUAL, "Fora do manual"]], "Todos");
  situacaoDaLista(plural(d.riscos.length, "risco na lista", "riscos na lista"), estadoAba);
  desenharIndicadores($("r-indicadores"), [
    ["Abertos sem aceite", d.contagens.abertos, d.contagens.abertos > 0, null],
    ["Aceitos até uma data", d.contagens.aceitos, false, null],
    ["Na lista", d.riscos.length, false, null],
  ]);
  $("r-lista").replaceChildren(...d.por_item.map((grupo) => grupoDeRiscos(grupo, d.riscos.filter((r) => r.item === grupo.item))));
  const padrao = filtrosNoPadrao("riscos");
  mostrarVazio($("r-vazio"), !d.riscos.length, padrao ? "Nenhum risco aberto." : "Nenhum risco corresponde aos filtros selecionados.");
}

function grupoDeRiscos(grupo, riscos) {
  const nome = textoItem(grupo.item, grupo.nome);
  const resumo = [plural(grupo.abertos, "aberto sem aceite", "abertos sem aceite")];
  if (grupo.riscos > grupo.abertos) resumo.push(`${numero(grupo.riscos - grupo.abertos)} aceito, resolvido ou fechado`);
  return h("section", { class: "grupo-item", "aria-label": nome },
    h("div", { class: "grupo-item-topo" },
      h("h2", { text: nome }),
      h("span", { class: "suave", text: resumo.join(" · ") }),
      h("a", { class: "link-coleta", href: `#/incidentes/problemas?item=${encodeURIComponent(grupo.item)}`, text: "Problemas do item →" })),
    h("ol", { class: "lista-grupos" }, ...riscos.map(itemRisco)));
}

function desdeRisco(r) {
  if (r.status === "aberto") return `Aberto desde ${formatarData(r.aberto_em)} (${haQuantoTempo(r.aberto_em)})`;
  return `${textoStatus(r.status)} em ${formatarData(r.resolvido_em)}`;
}

function textoLigados(ligados) {
  const partes = [];
  if (ligados.problemas.length) partes.push(plural(ligados.problemas.length, "problema ligado", "problemas ligados"));
  if (ligados.incidentes.length) partes.push(plural(ligados.incidentes.length, "incidente ligado", "incidentes ligados"));
  return partes.length ? partes.join(" · ") : "Nada ligado";
}

function itemRisco(r) {
  const ligados = r.ligados || { problemas: [], incidentes: [] };
  return h("li", null,
    h("a", { class: `grupo risco gravidade-${r.gravidade}${riscoAceito(r) ? " aceito" : ""}`, href: `#/riscos/${r.id}` },
      h("div", { class: "grupo-topo" }, selosRisco(r), h("span", { class: "suave", text: desdeRisco(r) })),
      h("div", { class: "grupo-titulo" }, h("span", { class: "grupo-id", text: `#${r.id}` }), " ", r.titulo || CONDICAO_TEXTO[r.condicao]),
      r.descricao ? h("div", { class: "grupo-meta resumo-curto", text: r.descricao }) : null,
      riscoAceito(r) ? h("div", { class: "grupo-resumo", text: `Aceito por ${r.aceito_por}${r.aceito_motivo ? `: ${r.aceito_motivo}` : ""}` }) : null,
      h("div", { class: "grupo-resumo", text: textoLigados(ligados) })));
}

/* ---------- Aba Problemas ---------- */

function renderizarProblemas(d, estadoAba) {
  preencherSelect("problemas", $("p-origem"), d.opcoes.origens.map((o) => [o, nomeFonte(o)]), "Todas");
  preencherSelect("problemas", $("p-item"), d.opcoes.itens.map((i) => [i.codigo, textoItem(i.codigo, i.nome)]), "Todos");
  preencherSelect("problemas", $("p-familia"), d.opcoes.familias.map((f) => [f, f]), "Todas");
  preencherSelect("problemas", $("p-marca"), d.opcoes.marcas.map((m) => [m, m]), "Todas");
  situacaoDaLista(plural(d.total, "problema encontrado", "problemas encontrados"), estadoAba);
  const c = d.contagens;
  desenharIndicadores($("p-indicadores"), [
    ["Problemas na lista", d.total, false, null],
    ["Com prazo vencido", c.prazo_vencido, c.prazo_vencido > 0, null],
    ["Já reincidiram", c.reincidentes, false, null],
    ["Fora do manual", c.fora_do_manual, false, null],
  ]);
  const lista = $("p-lista");
  lista.hidden = !d.problemas.length;
  lista.replaceChildren(d.problemas.length
    ? tabela(["Problema", "Item", "Fonte", "Incidentes abertos", "Prazo", "Situação"], d.problemas.map(linhaProblema), "tabela-problemas")
    : "");
  const padrao = filtrosNoPadrao("problemas");
  mostrarVazio($("p-vazio"), !d.total, padrao ? "Nenhum problema aberto." : "Nenhum problema corresponde aos filtros selecionados.");
  mostrarLimite($("p-limite"), d.problemas.length, d.total, "problema", "problemas");
}

function situacaoDesde(p) {
  if (p.status === "aberto") return `Aberto há ${haQuanto(p.aberto_em)}`;
  return `${textoStatus(p.status)} em ${formatarData(p.resolvido_em)}`;
}

function linhaProblema(p) {
  const meta = [p.familia_api, p.marcas && p.marcas.length ? p.marcas.join(", ") : null].filter(Boolean).join(" · ");
  const ultima = p.ultima_ocorrencia ? haQuantoTempo(p.ultima_ocorrencia) : null;
  return h("tr", null,
    h("td", { class: "celula-nome" },
      h("a", { href: `#/incidentes/problemas/${p.id}` }, h("span", { class: "grupo-id", text: `#${p.id}` }), " ", tituloProblema(p)),
      p.rota ? h("small", null, h("code", { text: p.rota }), p.tipo ? ` ${p.tipo}` : "") : null,
      selosProblema(p)),
    h("td", null, celulaItem(p.item, p.item_nome)),
    h("td", null, nomeFonte(p.origem), meta ? h("small", { class: "suave", text: meta }) : null),
    h("td", { class: "num" }, numero(p.incidentes_abertos),
      h("small", { class: "suave", text: `de ${numero(p.total_incidentes)} no total` }),
      p.reincidencias ? h("small", { class: "suave", text: `reincidiu ${vezes(p.reincidencias)}` }) : null),
    h("td", null, celulaPrazo(p.prazo_regulatorio, p.status === "aberto")),
    h("td", null, situacaoDesde(p), ultima ? h("small", { class: "suave", text: `última ocorrência ${ultima}` }) : null));
}

/* ---------- Aba Incidentes ---------- */

function renderizarIncidentes(d, estadoAba) {
  preencherSelect("incidentes", $("i-origem"), d.opcoes.origens.map((o) => [o, nomeFonte(o)]), "Todas");
  situacaoDaLista(plural(d.total, "incidente encontrado", "incidentes encontrados"), estadoAba);
  const c = d.contagens;
  desenharIndicadores($("i-indicadores"), [
    ["Abertos", c.abertos, false, null],
    ["A triar", c.a_triar, false, "#/incidentes/triar"],
    ["Abertos com prazo vencido", c.prazo_vencido, c.prazo_vencido > 0, null],
  ]);
  const lista = $("i-lista");
  lista.hidden = !d.incidentes.length;
  lista.replaceChildren(d.incidentes.length
    ? tabela(["Incidente", "Fonte", "Prazo", "Problema", "Referência"], d.incidentes.map(linhaIncidente))
    : "");
  const padrao = filtrosNoPadrao("incidentes");
  mostrarVazio($("i-vazio"), !d.total, padrao ? "Nenhum incidente aberto." : "Nenhum incidente corresponde aos filtros selecionados.");
  mostrarLimite($("i-limite"), d.incidentes.length, d.total, "incidente", "incidentes");
}

function linhaIncidente(i) {
  const quando = [`ocorrido em ${formatarDataHora(i.ocorrido_em)}`, i.resolvido_em ? `resolvido em ${formatarDataHora(i.resolvido_em)}` : null];
  const problema = i.problema_id
    ? [h("a", { href: `#/incidentes/problemas/${i.problema_id}` }, h("span", { class: "grupo-id", text: `#${i.problema_id}` }), " ", i.problema_titulo || ""),
      h("small", { class: "suave", text: [i.problema_status && i.problema_status !== "aberto" ? textoStatus(i.problema_status) : null,
        i.triado_por ? `triado ${TRIADO_TEXTO[i.triado_por] || i.triado_por}` : null].filter(Boolean).join(" · ") })]
    : (i.resolvido_em
      ? h("span", { class: "suave", text: "Ficou sem problema" })
      : h("a", { class: "a-triar", href: `#/incidentes/triar?origem=${encodeURIComponent(i.origem)}`, text: "A triar" }));
  return h("tr", null,
    h("td", { class: "celula-nome" },
      h("strong", null, h("span", { class: "grupo-id", text: `#${i.id}` }), " ", i.titulo || i.tipo),
      i.rota ? h("small", null, h("code", { text: i.rota })) : null,
      h("small", { class: "suave", text: quando.filter(Boolean).join(" · ") })),
    h("td", null, nomeFonte(i.origem)),
    h("td", null, celulaPrazo(i.prazo_regulatorio, !i.resolvido_em)),
    h("td", null, problema),
    h("td", null, i.referencia ? h("span", { title: i.referencia, text: textoReferencia(i.referencia) }) : h("span", { class: "suave", text: "—" })));
}

/* ---------- Aba A triar ---------- */

function renderizarTriar(d, estadoAba) {
  preencherSelect("triar", $("t-origem"), d.opcoes.origens.map((o) => [o, nomeFonte(o)]), "Todas");
  situacaoDaLista(plural(d.total, "incidente a triar", "incidentes a triar"), estadoAba);
  const naLista = new Map(d.incidentes.map((i) => [i.id, i]));
  for (const id of [...telaTriar.selecao.keys()]) {
    if (naLista.has(id)) telaTriar.selecao.set(id, naLista.get(id));
    else telaTriar.selecao.delete(id);
  }
  const lista = $("t-lista");
  lista.hidden = !d.incidentes.length;
  lista.replaceChildren(d.incidentes.length ? tabelaTriar(d.incidentes) : "");
  const padrao = filtrosNoPadrao("triar");
  mostrarVazio($("t-vazio"), !d.total, padrao ? "Nenhum incidente a triar." : "Nenhum incidente a triar corresponde aos filtros selecionados.");
  mostrarLimite($("t-limite"), d.incidentes.length, d.total, "incidente", "incidentes");
  mostrarRetornoTriar();
  atualizarSelecao();
  protegido(renderizarRegras);
}

function mostrarRetornoTriar() {
  const retorno = $("t-retorno");
  retorno.hidden = !telaTriar.retorno;
  retorno.replaceChildren(...(telaTriar.retorno || []));
}

function tabelaTriar(incidentes) {
  telaTriar.caixas = new Map();
  const todos = h("input", { type: "checkbox", "aria-label": "Selecionar todos os incidentes da lista" });
  todos.addEventListener("change", () => selecionarTodos(todos.checked));
  telaTriar.caixaTodos = todos;
  return tabela([h("th", { scope: "col", class: "selecao" }, todos), "Incidente", "Fonte", "Ocorrido em", "Prazo", "Referência"],
    incidentes.map(linhaTriar), "tabela-triar");
}

function linhaTriar(i) {
  const caixa = h("input", { type: "checkbox", "data-incidente": String(i.id), "aria-label": `Selecionar o incidente #${i.id}` });
  caixa.addEventListener("change", () => alternarSelecao(i, caixa.checked));
  const linha = h("tr", null,
    h("td", { class: "selecao" }, caixa),
    h("td", { class: "celula-nome" },
      h("strong", null, h("span", { class: "grupo-id", text: `#${i.id}` }), " ", i.titulo || i.tipo),
      i.rota ? h("small", null, h("code", { text: i.rota })) : null),
    h("td", null, nomeFonte(i.origem)),
    h("td", null, formatarDataHora(i.ocorrido_em)),
    h("td", null, celulaPrazo(i.prazo_regulatorio, true)),
    h("td", null, i.referencia ? h("span", { title: i.referencia, text: textoReferencia(i.referencia) }) : h("span", { class: "suave", text: "—" })));
  telaTriar.caixas.set(i.id, { caixa, linha, incidente: i });
  return linha;
}

function origemDaSelecao() {
  const primeiro = telaTriar.selecao.values().next();
  return primeiro.done ? null : primeiro.value.origem;
}

/* A triagem só junta incidentes da mesma fonte: marcado o primeiro, os das outras fontes ficam desabilitados. */
function alternarSelecao(incidente, marcado) {
  const origem = origemDaSelecao();
  if (marcado && origem && incidente.origem !== origem) {
    telaTriar.retorno = null;
    mostrarErroForm($("t-form"), `Só incidentes da mesma fonte entram no mesmo problema: a seleção é de ${nomeFonte(origem)}.`);
  } else if (marcado) {
    telaTriar.selecao.set(incidente.id, incidente);
  } else {
    telaTriar.selecao.delete(incidente.id);
  }
  atualizarSelecao();
}

function origensDaLista() {
  return new Set([...telaTriar.caixas.values()].map((c) => c.incidente.origem));
}

function selecionarTodos(marcar) {
  if (!marcar) {
    for (const id of telaTriar.caixas.keys()) telaTriar.selecao.delete(id);
  } else {
    const origem = origemDaSelecao() || [...origensDaLista()][0];
    for (const { incidente } of telaTriar.caixas.values()) {
      if (incidente.origem === origem) telaTriar.selecao.set(incidente.id, incidente);
    }
  }
  atualizarSelecao();
}

function atualizarSelecao() {
  const origem = origemDaSelecao();
  let marcadas = 0;
  let selecionaveis = 0;
  for (const [id, { caixa, linha, incidente }] of telaTriar.caixas) {
    const outraFonte = !!origem && incidente.origem !== origem;
    caixa.checked = telaTriar.selecao.has(id);
    caixa.disabled = outraFonte;
    caixa.title = outraFonte ? `Só incidentes da mesma fonte entram no mesmo problema: a seleção é de ${nomeFonte(origem)}.` : "";
    linha.classList.toggle("selecionada", caixa.checked);
    linha.classList.toggle("outra-fonte", outraFonte);
    if (!outraFonte) selecionaveis += 1;
    if (caixa.checked) marcadas += 1;
  }
  const todos = telaTriar.caixaTodos;
  if (todos) {
    const misturadas = !origem && origensDaLista().size > 1;
    todos.disabled = misturadas;
    todos.title = misturadas ? "A lista tem mais de uma fonte: filtre por uma fonte para selecionar todos." : "";
    todos.checked = selecionaveis > 0 && marcadas === selecionaveis;
    todos.indeterminate = marcadas > 0 && marcadas < selecionaveis;
  }
  protegido(renderizarBarraTriagem);
}

function renderizarBarraTriagem() {
  const n = telaTriar.selecao.size;
  const origem = origemDaSelecao();
  $("t-selecao").textContent = n
    ? `${plural(n, "incidente selecionado", "incidentes selecionados")} de ${nomeFonte(origem)}.`
    : "Nenhum incidente selecionado. Marque na lista os incidentes de uma mesma fonte.";
  const enviar = $("t-enviar");
  enviar.disabled = n === 0;
  enviar.textContent = n ? `Juntar ${plural(n, "incidente", "incidentes")}` : "Juntar";
  if (!n) $("t-erro").hidden = true;
  const rotas = new Set([...telaTriar.selecao.values()].map((i) => i.rota).filter(Boolean));
  $("t-regra-categoria").placeholder = rotas.size === 1 ? `Ex.: ${[...rotas][0]}` : "";
  if (origem !== telaTriar.origemCandidatos) {
    telaTriar.origemCandidatos = origem;
    buscarCandidatos();
    agendarPrevia();
  }
}

function mostrarDestino() {
  const novo = $("t-destino-novo").checked;
  $("t-existente").hidden = novo;
  $("t-novo").hidden = !novo;
}

/* Os problemas abertos da fonte dos selecionados, buscados pelo nome. */
async function buscarCandidatos() {
  const origem = origemDaSelecao();
  const select = $("t-problema");
  const consulta = ++telaTriar.consultaCandidatos;
  if (!origem) {
    select.replaceChildren(h("option", { value: "" }, "Selecione os incidentes primeiro"));
    select.disabled = true;
    return;
  }
  const params = new URLSearchParams({ origem, limite: String(CANDIDATOS_TRIAGEM) });
  const texto = $("t-busca").value.trim();
  if (texto) params.set("texto", texto);
  let corpo;
  try {
    corpo = exigirOk(await requisitar(`/api/problemas?${params}`));
  } catch (e) {
    if (consulta !== telaTriar.consultaCandidatos) return;
    select.replaceChildren(h("option", { value: "" }, "Não foi possível buscar os problemas"));
    select.disabled = true;
    return;
  }
  if (consulta !== telaTriar.consultaCandidatos) return;
  const anterior = select.value;
  let primeira = "Escolha o problema";
  if (!corpo.problemas.length) primeira = texto ? "Nenhum problema aberto da fonte com esse nome" : "A fonte não tem problema aberto: crie um novo";
  select.replaceChildren(h("option", { value: "" }, primeira),
    ...corpo.problemas.map((p) => h("option", { value: String(p.id) }, rotuloProblema(p))),
    corpo.total > corpo.problemas.length
      ? h("option", { value: "", disabled: true }, `… e mais ${numero(corpo.total - corpo.problemas.length)}: refine a busca`)
      : null);
  select.disabled = !corpo.problemas.length;
  if (anterior && corpo.problemas.some((p) => String(p.id) === anterior)) select.value = anterior;
}

function rotuloProblema(p) {
  const texto = `#${p.id} · ${tituloProblema(p)} · ${textoItem(p.item, p.item_nome)}`;
  return texto.length > 140 ? `${texto.slice(0, 139)}…` : texto;
}

function agendarPrevia() {
  clearTimeout(telaTriar.temporizadorPrevia);
  telaTriar.temporizadorPrevia = setTimeout(carregarPrevia, ESPERA_TEXTO_MS);
}

/* Antes de salvar a regra, quantos incidentes a triar da fonte ela pega hoje e alguns títulos. */
async function carregarPrevia() {
  const area = $("t-previa");
  const consulta = ++telaTriar.consultaPrevia;
  const origem = origemDaSelecao();
  const texto = normalizarEspacos($("t-regra-texto").value);
  const categoria = normalizarEspacos($("t-regra-categoria").value);
  const nota = (t) => area.replaceChildren(h("p", { class: "descricao", text: t }));
  if (!$("t-regra").checked) {
    area.replaceChildren();
    return;
  }
  if (!origem) {
    nota("Selecione os incidentes: a regra vale para a fonte deles.");
    return;
  }
  if (texto.length < TITULO_MINIMO) {
    nota(`Digite ao menos ${TITULO_MINIMO} caracteres do título para ver quantos incidentes a regra pega.`);
    return;
  }
  nota("Contando…");
  let r;
  try {
    r = await postarJson("/api/triagem/regras/previa", { origem, texto, categoria: categoria || null });
  } catch (e) {
    if (consulta === telaTriar.consultaPrevia) nota("Não foi possível calcular a prévia agora.");
    return;
  }
  if (consulta !== telaTriar.consultaPrevia) return;
  if (!r.ok || !r.corpo) {
    area.replaceChildren(h("p", { class: "erro-texto", text: textoDoErro(r) }));
    return;
  }
  const { total, amostras } = r.corpo;
  const fonte = nomeFonte(origem);
  area.replaceChildren(
    h("p", { class: "previa-total",
      text: total
        ? `Hoje a regra casa com ${plural(total, "incidente a triar", "incidentes a triar")} de ${fonte}, contando os selecionados que casam.`
        : `Hoje a regra não casa com nenhum incidente a triar de ${fonte}.` }),
    amostras.length
      ? h("ul", { class: "previa-amostras", "aria-label": "Exemplos de títulos que a regra pega" }, ...amostras.map((t) => h("li", { text: t })))
      : null);
}

function mostrarCamposRegra() {
  $("t-regra-campos").hidden = !$("t-regra").checked;
  agendarPrevia();
}

async function enviarTriagem() {
  const form = $("t-form");
  const ids = [...telaTriar.selecao.keys()];
  const corpo = { usuario: $("t-usuario").value.trim(), motivo: $("t-motivo").value.trim(), incidentes: ids };
  let falta = null;
  if (!ids.length) {
    falta = "Marque ao menos um incidente na lista.";
  } else if ($("t-destino-novo").checked) {
    const titulo = normalizarEspacos($("t-nome").value);
    const controle = $("t-item-campo").querySelector('[name="item"]');
    falta = conferirTitulo(titulo);
    corpo.novo = { titulo, item: (controle && controle.value.trim()) || null };
  } else if ($("t-problema").value) {
    corpo.problema_id = Number($("t-problema").value);
  } else {
    falta = "Escolha o problema de destino ou crie um novo.";
  }
  if (!falta && $("t-regra").checked) {
    const texto = normalizarEspacos($("t-regra-texto").value);
    const categoria = normalizarEspacos($("t-regra-categoria").value);
    if (texto.length < TITULO_MINIMO) falta = `O texto da regra precisa ter ao menos ${TITULO_MINIMO} caracteres.`;
    corpo.regra = { texto, categoria: categoria || null };
  }
  if (!falta && !corpo.usuario) falta = "Informe quem está fazendo a ação.";
  if (falta) {
    mostrarErroForm(form, falta);
    return;
  }
  const botao = $("t-enviar");
  botao.disabled = true;
  $("t-erro").hidden = true;
  let r;
  try {
    r = await postarJson("/api/incidentes/triar", corpo);
  } catch (e) {
    mostrarErroForm(form, ERRO_DE_REDE);
    botao.disabled = telaTriar.selecao.size === 0;
    return;
  }
  if (!r.ok || !r.corpo) {
    mostrarErroForm(form, textoDoErro(r));
    botao.disabled = telaTriar.selecao.size === 0;
    return;
  }
  gravarUsuario(corpo.usuario);
  const p = r.corpo.problema;
  const partes = ["✓ ", `${plural(ids.length, "incidente juntado", "incidentes juntados")} no `,
    h("a", { href: `#/incidentes/problemas/${p.id}`, text: `#${p.id} ${tituloProblema(p)}` })];
  if (r.corpo.regra_id) {
    partes.push(`. A regra #${r.corpo.regra_id} foi salva`,
      r.corpo.pela_regra ? ` e já triou mais ${plural(r.corpo.pela_regra, "incidente", "incidentes")}.` : ".");
  } else {
    partes.push(".");
  }
  telaTriar.retorno = partes;
  telaTriar.selecao.clear();
  for (const id of ["t-nome", "t-busca", "t-regra-texto", "t-regra-categoria", "t-motivo"]) $(id).value = "";
  $("t-regra").checked = false;
  mostrarCamposRegra();
  carregarAba();
  carregarContagensAbas();
}

/* ---------- Regras de triagem ---------- */

async function carregarRegras() {
  const consulta = ++telaTriar.consultaRegras;
  let corpo;
  try {
    corpo = exigirOk(await requisitar("/api/triagem/regras"));
  } catch (e) {
    if (consulta === telaTriar.consultaRegras) $("t-regras").replaceChildren(h("p", { class: "vazio", text: "Não foi possível carregar as regras de triagem." }));
    return;
  }
  if (consulta !== telaTriar.consultaRegras) return;
  telaTriar.regras = corpo.regras;
  protegido(renderizarRegras);
}

function renderizarRegras() {
  if (!telaTriar.regras) return;
  const origem = telaAbas.estados.triar.filtros.origem;
  const regras = telaTriar.regras.filter((r) => !origem || r.origem === origem);
  const acoes = regras.map(acaoRegra);
  const aberta = acoes.find((a) => a.chave === telaTriar.acao) || null;
  if (!aberta) Object.assign(telaTriar, { acao: null, formulario: null });
  $("t-regras").replaceChildren(regras.length
    ? h("div", { class: "tabela-rolagem" }, tabela(["Título contém", "Categoria", "Fonte", "Problema", "Criada por", "Pegou", "Situação"],
      regras.map((r, n) => linhaRegra(r, acoes[n]))))
    : h("p", { class: "vazio", text: origem ? `Nenhuma regra de triagem de ${nomeFonte(origem)}.` : "Nenhuma regra de triagem ainda." }));
  $("t-regra-acao").replaceChildren(aberta ? formularioAcao(telaTriar, aberta, renderizarRegras) : "");
}

function acaoRegra(r) {
  const ligar = !r.ativa;
  return {
    chave: `regra:${r.id}`, motivo: "opcional", url: `/api/triagem/regras/${r.id}/${ligar ? "ligar" : "desligar"}`,
    rotulo: `${ligar ? "Ligar" : "Desligar"} a regra #${r.id}`,
    explicacao: ligar
      ? "Ligada, a regra roda logo nos incidentes a triar da fonte e pega os próximos que chegarem."
      : "Desligada, a regra para de pegar incidentes novos. O que ela já triou fica no problema.",
    depois: (resposta) => {
      const regra = resposta.regra || r;
      const pegou = resposta.acao && resposta.acao.dados ? resposta.acao.dados.pela_regra || 0 : 0;
      telaTriar.retorno = ["✓ ", ligar
        ? `Regra #${regra.id} ligada${pegou ? `: triou mais ${plural(pegou, "incidente", "incidentes")}` : ""}.`
        : `Regra #${regra.id} desligada. O que ela já triou fica no problema.`];
      carregarAba();
      carregarContagensAbas();
    },
  };
}

function linhaRegra(r, acao) {
  const ativa = telaTriar.acao === acao.chave;
  const botao = h("button", { type: "button", class: ativa ? "btn-acao ativa" : "btn-acao", "aria-expanded": String(ativa) }, r.ativa ? "Desligar" : "Ligar");
  botao.addEventListener("click", () => alternarAcao(telaTriar, acao.chave, renderizarRegras));
  return h("tr", { class: r.ativa ? null : "desligada" },
    h("td", { class: "celula-nome" }, h("strong", { text: r.texto })),
    h("td", null, r.categoria ? h("code", { text: r.categoria }) : h("span", { class: "suave", text: "Qualquer" })),
    h("td", null, nomeFonte(r.origem)),
    h("td", null, h("a", { href: `#/incidentes/problemas/${r.problema_id}` }, h("span", { class: "grupo-id", text: `#${r.problema_id}` }), " ", r.problema_titulo || ""),
      r.problema_status && r.problema_status !== "aberto" ? h("small", { class: "suave", text: textoStatus(r.problema_status) }) : null),
    h("td", null, r.usuario, h("small", { class: "suave", text: formatarData(r.criada_em) })),
    h("td", { class: "num" }, numero(r.pegos)),
    h("td", null, h("span", { class: r.ativa ? "selo status-aberto" : "selo status-fechado", text: r.ativa ? "Ligada" : "Desligada" }), " ", botao));
}

/* ---------- Formulário das ações ----------
   Cada ação diz a chave, o rótulo, a explicação, os campos extras, se o motivo é obrigatório, o endereço do POST,
   como completar o corpo (devolve o texto do erro, ou nada) e o que fazer depois. `tela` guarda a ação aberta e o
   formulário, reaproveitado entre desenhos para não perder o que foi digitado. */

function campoForm(rotulo, controle) {
  return h("label", { class: "campo" }, h("span", { text: rotulo }), controle);
}

function mostrarErroForm(form, texto) {
  const erro = form.querySelector(".erro-form");
  erro.textContent = texto;
  erro.hidden = false;
}

function alternarAcao(tela, chave, redesenhar) {
  Object.assign(tela, { acao: tela.acao === chave ? null : chave, formulario: null, retorno: null });
  if (tela === telaTriar) mostrarRetornoTriar();
  protegido(redesenhar);
  const form = tela.formulario;
  if (!form) return;
  const vazio = [...form.querySelectorAll("select, input, textarea")].find((c) => !c.value && !c.disabled);
  (vazio || form.querySelector("textarea")).focus();
}

function formularioAcao(tela, acao, redesenhar) {
  if (tela.formulario && tela.formulario.dataset.chave === acao.chave) return tela.formulario;
  const obrigatorio = acao.motivo === "obrigatorio";
  const cancelar = h("button", { type: "button", class: "btn-texto" }, "Cancelar");
  cancelar.addEventListener("click", () => alternarAcao(tela, acao.chave, redesenhar));
  const form = h("form", { class: "form-acao", "data-chave": acao.chave, novalidate: true },
    h("h3", { text: acao.rotulo }),
    h("p", { class: "descricao", text: acao.explicacao }),
    ...(acao.campos ? acao.campos() : []),
    campoForm("Seu nome", h("input", { name: "usuario", type: "text", maxlength: 80, required: true, autocomplete: "name", value: lerUsuario() })),
    campoForm(obrigatorio ? "Motivo" : "Motivo (opcional)",
      h("textarea", { name: "motivo", rows: obrigatorio ? 3 : 2, maxlength: 2000, required: obrigatorio })),
    h("p", { class: "erro-form", role: "alert", hidden: true }),
    h("div", { class: "form-botoes" },
      h("button", { type: "submit", class: "btn-primario" }, acao.confirmar || `Confirmar: ${acao.rotulo.charAt(0).toLowerCase()}${acao.rotulo.slice(1)}`),
      cancelar));
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    enviarAcao(tela, acao, form);
  });
  tela.formulario = form;
  return form;
}

async function enviarAcao(tela, acao, form) {
  const campos = new FormData(form);
  const corpo = { usuario: String(campos.get("usuario") || "").trim(), motivo: String(campos.get("motivo") || "").trim() };
  let falta = acao.montar ? acao.montar(campos, corpo) : null;
  if (!falta && !corpo.usuario) falta = "Informe quem está fazendo a ação.";
  if (!falta && acao.motivo === "obrigatorio" && !corpo.motivo) falta = "O motivo é obrigatório.";
  if (falta) {
    mostrarErroForm(form, falta);
    return;
  }
  const botao = form.querySelector('button[type="submit"]');
  botao.disabled = true;
  form.querySelector(".erro-form").hidden = true;
  let r;
  try {
    r = await postarJson(acao.url, corpo);
  } catch (e) {
    mostrarErroForm(form, ERRO_DE_REDE);
    return;
  } finally {
    botao.disabled = false;
  }
  if (!r.ok || !r.corpo) {
    mostrarErroForm(form, textoDoErro(r));
    return;
  }
  gravarUsuario(corpo.usuario);
  Object.assign(tela, { acao: null, formulario: null });
  acao.depois(r.corpo);
}

function secaoAcoes(tela, acoes, redesenhar, nota) {
  if (!acoes.length) return null;
  const aberta = acoes.find((a) => a.chave === tela.acao) || null;
  const botoes = acoes.map((a) => {
    const ativa = aberta === a;
    const botao = h("button", { type: "button", class: ativa ? "btn-acao ativa" : "btn-acao", "aria-expanded": String(ativa) }, a.rotulo);
    botao.addEventListener("click", () => alternarAcao(tela, a.chave, redesenhar));
    return botao;
  });
  return h("section", { class: "painel", "aria-labelledby": `${tela.prefixo}-titulo-acoes` },
    h("h2", { id: `${tela.prefixo}-titulo-acoes`, text: "Ações" }),
    nota ? h("p", { class: "descricao", text: nota }) : null,
    h("div", { class: "acoes-botoes" }, ...botoes),
    aberta ? formularioAcao(tela, aberta, redesenhar) : null);
}

/* ---------- Linha do tempo ---------- */

function secaoLinhaDoTempo(tela, linha, descrever, redesenhar) {
  const eventos = [...linha].reverse();
  const visiveis = eventos.slice(0, tela.mostrar);
  const resto = eventos.length - visiveis.length;
  let mais = null;
  if (resto > 0) {
    mais = h("button", { type: "button", class: "btn-acao" }, `Mostrar mais antigos (${numero(resto)})`);
    mais.addEventListener("click", () => {
      tela.mostrar += EVENTOS_POR_VEZ;
      protegido(redesenhar);
    });
  }
  return h("section", { class: "painel", "aria-labelledby": `${tela.prefixo}-titulo-linha` },
    h("h2", { id: `${tela.prefixo}-titulo-linha`, text: "Linha do tempo" }),
    h("p", { class: "descricao", text: `${plural(eventos.length, "evento", "eventos")}, do mais recente para o mais antigo.` }),
    h("ol", { class: "linha-tempo" }, ...visiveis.map((e) => eventoLinha(e, descrever))),
    mais);
}

function eventoLinha(evento, descrever) {
  const { titulo, classe, corpo } = descrever(evento);
  return h("li", { class: `evento ${classe}` },
    // o evento de dia só (o encerramento de um chamado no painel do Service Desk) leva `dia` e não passa pelo fuso
    h("time", { datetime: evento.dia || evento.em,
      text: evento.dia ? formatarDia(evento.dia) : formatarDataHora(evento.em) }),
    h("div", { class: "evento-corpo" }, h("div", { class: "evento-titulo", text: titulo }), ...corpo));
}

function paragrafo(...filhos) {
  return h("p", { class: "descricao" }, ...filhos);
}

function linkProblema(id) {
  return h("a", { href: `#/incidentes/problemas/${id}`, text: `#${id}` });
}

function descreverEventoProblema(e) {
  switch (e.tipo) {
    case "problema_criado":
      return { titulo: e.por === "triagem" ? "Problema criado na triagem" : "Problema criado pela coleta", classe: "neutro", corpo: [] };
    case "incidente_detectado": {
      const i = e.incidente;
      const meta = [escopoLegivel(i.escopo), e.ocorrido_em ? `ocorrido em ${formatarDataHora(e.ocorrido_em)}` : null];
      return { titulo: "Incidente detectado", classe: "detectado",
        corpo: [h("p", { class: "evento-texto", text: `#${i.id} ${i.titulo || ""}` }), paragrafo(meta.filter(Boolean).join(" · "))] };
    }
    case "incidente_resolvido":
      return { titulo: e.por === "coleta" ? "Incidente resolvido pela coleta" : "Incidente resolvido", classe: "resolvido",
        corpo: [h("p", { class: "evento-texto", text: `#${e.incidente.id} ${e.incidente.titulo || ""}` })] };
    case "evento":
      if (e.evento === "reaberto") {
        const antes = e.dados && e.dados.antes ? ` (estava ${textoStatus(e.dados.antes).toLowerCase()})` : "";
        return { titulo: "Reaberto: chegou incidente novo", classe: "reincidencia", corpo: [paragrafo(`O problema voltou a ficar aberto${antes}.`)] };
      }
      if (e.evento === "resolvido") return { titulo: "Resolvido: nenhum incidente ficou aberto", classe: "resolvido", corpo: [] };
      return { titulo: e.evento, classe: "neutro", corpo: [] };
    case "acao_manual":
      return descreverAcao(e.acao);
    case "chamado_encerrado": {
      const c = e.chamado;
      const meta = [`aberto em ${formatarDia(c.aberto_em)}`, c.situacao,
        c.reaberturas ? `reaberto ${vezes(c.reaberturas)}` : null];
      return { titulo: `Chamado #${c.numero} encerrado no Service Desk`, classe: "resolvido",
        corpo: [c.titulo ? paragrafo(c.titulo) : null, paragrafo(meta.filter(Boolean).join(" · "))].filter(Boolean) };
    }
    case "chamados_anteriores":
      return { titulo: `${plural(e.anteriores, "chamado encerrado", "chamados encerrados")} antes, na mesma categoria`,
        classe: "neutro",
        corpo: [h("p", { class: "evento-texto" }, h("code", { text: e.rota })),
          paragrafo(`Desde ${formatarDia(e.desde)} e antes do primeiro chamado deste problema `
            + `(${formatarDia(e.inicio)}); `
            + "o último foi encerrado neste dia. É a categoria do chamado, não necessariamente a mesma falha.")] };
    default:
      return { titulo: e.tipo, classe: "neutro", corpo: [] };
  }
}

/* O histórico dos chamados do problema no Service Desk (#30): as reaberturas e a contagem de cada categoria, com os
   encerrados antigos. */
function fichaHistoricoChamados(hc) {
  if (!hc) return [];
  const linhas = [];
  if (hc.reabertos) {
    linhas.push(["Reaberturas no Service Desk",
      `${plural(hc.reabertos, "chamado reaberto", "chamados reabertos")}, `
      + `${plural(hc.reaberturas, "reabertura", "reaberturas")} ao todo`]);
  }
  const categorias = hc.categorias.map((c) => h("div", null, h("code", { text: c.rota }),
    ` · ${plural(c.total, "chamado", "chamados")} desde ${formatarDia(c.desde)}: `
    + `${plural(c.abertos, "aberto", "abertos")} e ${plural(c.encerrados, "encerrado", "encerrados")}; `
    + `${numero(c.recentes)} nos últimos ${dias(hc.dias_recentes)}`));
  const termo = hc.categorias.length === 1 ? "Chamados da categoria" : "Chamados das categorias";
  linhas.push([termo, h("div", null, ...categorias)]);
  return linhas;
}

function descreverEventoRisco(e) {
  if (e.tipo === "acao_manual") return descreverAcao(e.acao);
  const dados = e.dados || {};
  const gravidade = (g) => (GRAVIDADE_TEXTO[g] || g || "—").toLowerCase();
  switch (e.evento) {
    case "aberto":
      return { titulo: "Risco aberto", classe: "reincidencia",
        corpo: [paragrafo([`gravidade ${gravidade(dados.gravidade)}`, dados.marco ? `mês ${textoMarco(dados.marco)}` : null].filter(Boolean).join(" · "))] };
    case "reaberto":
      return { titulo: "Risco reaberto", classe: "reincidencia",
        corpo: [paragrafo([dados.antes ? `estava ${textoStatus(dados.antes).toLowerCase()}` : null, `gravidade ${gravidade(dados.gravidade)}`,
          dados.marco ? `mês ${textoMarco(dados.marco)}` : null].filter(Boolean).join(" · "))] };
    case "resolvido":
      return { titulo: "Resolvido: a condição deixou de valer", classe: "resolvido", corpo: [] };
    case "piorou":
      return { titulo: `Piorou: ${gravidade(dados.antes)} → ${gravidade(dados.depois)}`, classe: "reincidencia",
        corpo: dados.marco ? [paragrafo(`mês ${textoMarco(dados.marco)}`)] : [] };
    case "aceite_vencido":
    case "aceite_encerrado": {
      const titulo = e.evento === "aceite_vencido" ? "O aceite venceu" : `Aceite encerrado: ${dados.motivo || "a condição mudou"}`;
      const antes = dados.aceito_ate ? `Estava aceito até ${formatarData(dados.aceito_ate)}${dados.aceito_por ? ` por ${dados.aceito_por}` : ""}.` : null;
      return { titulo, classe: "neutro", corpo: antes ? [paragrafo(antes)] : [] };
    }
    default:
      return { titulo: e.evento || e.tipo, classe: "neutro", corpo: [] };
  }
}

function descreverAcao(a) {
  const dados = a.dados || {};
  const corpo = [];
  let titulo = `${ACAO_TITULO[a.acao] || a.acao} por ${a.usuario}`;
  switch (a.acao) {
    case "triar": {
      const ids = dados.incidentes || [];
      titulo = `${plural(ids.length, "incidente triado", "incidentes triados")} por ${a.usuario}`;
      const partes = [`Incidentes ${ids.map((id) => `#${id}`).join(", ")}`];
      if (dados.novo) partes.push("o problema nasceu desta triagem");
      if (dados.regra_id) partes.push(`com a regra #${dados.regra_id}, que já triou mais ${plural(dados.pela_regra || 0, "incidente", "incidentes")}`);
      corpo.push(paragrafo(partes.join(" · ")));
      break;
    }
    case "tirar_do_problema":
      corpo.push(paragrafo(`#${dados.incidente_id} ${dados.titulo || ""} voltou para A triar.`));
      break;
    case "juntar": {
      const movidos = Array.isArray(dados.incidentes_movidos) ? dados.incidentes_movidos.length : 0;
      const outro = dados.papel === "origem" ? dados.destino_id : dados.origem_id;
      titulo = dados.papel === "origem" ? `Juntado no #${outro} por ${a.usuario}` : `Recebeu o problema #${outro} por ${a.usuario}`;
      corpo.push(paragrafo(`${plural(movidos, "incidente movido", "incidentes movidos")} · `, h("a", { href: `#/incidentes/problemas/${outro}`, text: `ver o #${outro}` })));
      break;
    }
    case "renomear":
      corpo.push(paragrafo(`${dados.antes || "(sem nome)"} → ${dados.depois || ""}`));
      break;
    case "definir_item":
      corpo.push(paragrafo(`${textoItem(dados.antes)} → ${textoItem(dados.depois)}`));
      break;
    case "fechar":
      if (dados.antes) corpo.push(paragrafo(`Estava ${textoStatus(dados.antes).toLowerCase()}.`));
      break;
    case "destravar":
      corpo.push(paragrafo("O nome e o item voltaram para a coleta."));
      break;
    case "abrir_risco":
      titulo = `Aberto à mão por ${a.usuario}`;
      if (dados.problema_id) corpo.push(paragrafo("A partir do problema ", linkProblema(dados.problema_id), ` · item: ${textoItem(dados.item)}`));
      break;
    case "aceitar_risco":
      titulo = `Aceito até ${formatarDia(dados.ate)} por ${a.usuario}`;
      break;
    case "revogar_aceite":
      if (dados.aceito_ate) corpo.push(paragrafo(`Estava aceito até ${formatarData(dados.aceito_ate)}${dados.aceito_por ? ` por ${dados.aceito_por}` : ""}.`));
      break;
    default:
      break;
  }
  if (a.motivo) corpo.push(h("blockquote", { class: "motivo-acao", text: a.motivo }));
  return { titulo, classe: "acao", corpo };
}

/* ---------- Detalhe do problema ---------- */

function abrirDetalhe(id) {
  if (telaDetalhe.id !== id) {
    Object.assign(telaDetalhe, { id, dados: null, mostrar: EVENTOS_POR_VEZ, acao: null, formulario: null });
    $("d-conteudo").replaceChildren(h("p", { class: "atualizado", text: "Carregando…" }));
  }
  // #56: o detalhe do problema volta para a aba de Incidentes em que estava (Problemas, se veio de Riscos)
  $("d-voltar").href = telaAbas.aba === "riscos" ? enderecoAba("problemas", telaAbas.estados.problemas.filtros)
    : telaAbas.endereco;
  carregarItensManual();
  carregarDetalhe();
}

async function carregarDetalhe() {
  const id = telaDetalhe.id;
  const consulta = ++telaDetalhe.consulta;
  let r;
  try {
    r = await requisitar(`/api/problemas/${id}`);
    if (r.status !== 404) exigirOk(r);
  } catch (e) {
    if (consulta !== telaDetalhe.consulta) return;
    mostrarErro(e);
    if (!telaDetalhe.dados) $("d-conteudo").replaceChildren(h("p", { class: "vazio", text: "Não foi possível carregar o problema." }));
    return;
  }
  if (consulta !== telaDetalhe.consulta) return;
  if (r.status === 404) {
    telaDetalhe.dados = null;
    $("d-conteudo").replaceChildren(h("p", { class: "vazio", text: (r.corpo && r.corpo.detail) || `O problema #${id} não existe.` }));
    return;
  }
  telaDetalhe.dados = r.corpo;
  limparAviso();
  protegido(renderizarDetalhe);
}

function concluirAcaoProblema(id, texto) {
  telaDetalhe.retorno = { id, texto: `${texto} A ação está na linha do tempo.` };
  carregarDetalhe();
}

function renderizarDetalhe() {
  const d = telaDetalhe.dados;
  if (!d) return;
  const p = d.problema;
  document.title = `Sentinela OPF · Problema #${p.id}`;
  const acoes = acoesDoProblema(d);
  const tirar = p.agrupado_em ? [] : d.incidentes.filter((i) => !i.resolvido_em).map((i) => acaoTirar(p, i));
  if (![...acoes, ...tirar].some((a) => a.chave === telaDetalhe.acao)) Object.assign(telaDetalhe, { acao: null, formulario: null });
  const retorno = telaDetalhe.retorno && telaDetalhe.retorno.id === p.id ? telaDetalhe.retorno.texto : null;
  const partes = [
    cabecalhoProblema(d),
    retorno ? h("p", { class: "retorno", role: "status", text: `✓ ${retorno}` }) : null,
    secaoAcoes(telaDetalhe, acoes, renderizarDetalhe),
    secaoIncidentesDoProblema(d, tirar),
    secaoRiscosDoProblema(d),
    secaoRegrasDoProblema(d),
    secaoLinhaDoTempo(telaDetalhe, d.linha_do_tempo, descreverEventoProblema, renderizarDetalhe),
  ];
  $("d-conteudo").replaceChildren(...partes.filter(Boolean)); // replaceChildren escreveria "null" na tela
}

function linksProblemas(problemas) {
  const partes = [];
  problemas.forEach((p, i) => {
    if (i) partes.push(i === problemas.length - 1 ? " e " : ", ");
    partes.push(linkProblema(p.id));
  });
  return partes;
}

function notaDoNome(p) {
  if (p.criado_por === "triagem") return "Nasceu da triagem: o nome e o item são de quem triou, e a coleta não os troca.";
  const dados = [p.titulo_manual ? "o nome" : null, p.item_manual ? "o item" : null].filter(Boolean);
  if (!dados.length) return null;
  return `${dados.join(" e ").replace(/^o/, "O")} ${dados.length > 1 ? "foram dados" : "foi dado"} à mão: a coleta não `
    + `${dados.length > 1 ? "os troca" : "o troca"}. Destrave para devolver à coleta.`;
}

function cabecalhoProblema(d) {
  const p = d.problema;
  const prazo = situacaoPrazo(p.prazo_regulatorio, p.status === "aberto");
  const desde = p.status === "aberto"
    ? ["Aberto desde", `${formatarDataHora(p.aberto_em)} (${haQuantoTempo(p.aberto_em)})`]
    : [p.status === "fechado" ? "Fechado em" : "Resolvido em", p.resolvido_em ? formatarDataHora(p.resolvido_em) : "—"];
  const ficha = [
    ["Fonte", nomeFonte(p.origem)],
    ["Item do manual", textoItem(p.item, p.item_nome)],
    // o problema da triagem não tem rota, falha, família nem marca: a linha vazia não aparece
    p.rota ? ["Rota", h("code", { text: p.rota })] : null,
    p.tipo ? ["Falha", h("code", { text: p.tipo })] : null,
    p.familia_api ? ["Família de API", p.familia_api] : null,
    p.marcas && p.marcas.length ? [p.marcas.length === 1 ? "Marca" : "Marcas", p.marcas.join(", ")] : null,
    ["Prazo regulatório", p.prazo_regulatorio
      ? `${formatarDataHora(p.prazo_regulatorio)}${prazo ? ` · ${prazo.texto.replace(/^Prazo /, "")}` : ""}`
      : "Sem prazo"],
    ["Incidentes", `${numero(p.total_incidentes)} no total, ${plural(p.incidentes_abertos, "aberto", "abertos")}`],
    ["Reincidências", p.reincidencias ? vezes(p.reincidencias) : "Nenhuma"],
    ...fichaHistoricoChamados(d.historico_chamados),
    desde,
    ["Criado", `${p.criado_por === "triagem" ? "Na triagem" : "Pela coleta"} em ${formatarDataHora(p.criado_em)}`],
  ];
  const nota = notaDoNome(p);
  return h("section", { class: `painel detalhe-topo status-${p.status}` },
    selosProblema({ ...p, riscos_abertos: d.riscos.filter((r) => r.status === "aberto").length }),
    h("h1", null, h("span", { class: "grupo-id", text: `#${p.id}` }), " ", tituloProblema(p)),
    p.descricao && p.descricao !== p.titulo
      ? h("p", { class: "ultima-ocorrencia" }, h("span", { class: "rotulo-ocorrencia", text: "Descrição: " }), p.descricao)
      : null,
    nota && !d.destino ? h("p", { class: "nota-trava", text: nota }) : null,
    d.destino
      ? h("p", { class: "aviso-agrupado" }, "Este problema foi juntado no ", linkProblema(d.destino.id),
          ". Os incidentes dele estão lá, e a falha, quando voltar, também cai lá.")
      : null,
    d.agrupados.length ? h("p", { class: "descricao" }, "Recebeu os incidentes de ", ...linksProblemas(d.agrupados), ".") : null,
    h("dl", { class: "ficha" }, ...ficha.filter(Boolean).map(([termo, valor]) => h("div", null, h("dt", { text: termo }), h("dd", null, valor)))));
}

/* As ações que o estado do problema permite. O servidor confere de novo e explica a recusa. */
function acoesDoProblema(d) {
  const p = d.problema;
  if (p.agrupado_em) return [];
  const base = `/api/problemas/${p.id}`;
  const acoes = [
    {
      chave: "renomear", rotulo: "Renomear", motivo: "opcional", url: `${base}/renomear`,
      explicacao: "Dê ao problema o nome da causa. A coleta não troca mais o nome dado à mão.",
      campos: () => [campoForm("Novo nome", h("input", { name: "titulo", type: "text", maxlength: TITULO_MAXIMO, required: true, value: p.titulo || "" }))],
      montar: (campos, corpo) => {
        corpo.titulo = normalizarEspacos(campos.get("titulo"));
        return conferirTitulo(corpo.titulo);
      },
      depois: () => concluirAcaoProblema(p.id, "Problema renomeado."),
    },
    {
      chave: "definir-item", rotulo: "Definir o item", motivo: "opcional", url: `${base}/definir-item`,
      explicacao: "Ligue o problema a um item do Manual de Monitoramento, ou deixe Fora do manual. A coleta não troca mais o item dado à mão.",
      campos: () => [campoItem("Item do manual", p.item)],
      montar: (campos, corpo) => {
        corpo.item = String(campos.get("item") || "").trim();
        return null;
      },
      depois: () => concluirAcaoProblema(p.id, "Item definido."),
    },
    {
      chave: "juntar", rotulo: "Juntar em outro problema", motivo: "obrigatorio", url: `${base}/juntar`,
      explicacao: "Os incidentes, as regras de triagem e os riscos ligados à mão passam para o problema escolhido, da mesma fonte. "
        + "Este problema é fechado, e a falha dele, quando voltar, cai no destino. Por enquanto não dá para desfazer.",
      campos: () => [campoForm("Problema de destino", seletorDestino(p))],
      montar: (campos, corpo) => {
        const destino = campos.get("destino_id");
        corpo.destino_id = destino ? Number(destino) : null;
        return destino ? null : "Escolha o problema de destino.";
      },
      depois: (resposta) => {
        const destino = resposta.destino ? resposta.destino.id : resposta.acao.dados.destino_id;
        telaDetalhe.retorno = { id: destino, texto: `O problema #${p.id} foi juntado neste. Os incidentes dele estão na lista.` };
        location.hash = `#/incidentes/problemas/${destino}`;
      },
    },
  ];
  if (p.status !== "fechado") {
    acoes.push({
      chave: "fechar", rotulo: "Fechar", motivo: "obrigatorio", url: `${base}/fechar`,
      explicacao: "O problema sai das contagens. Ele reabre sozinho se chegar incidente novo da mesma causa.",
      depois: () => concluirAcaoProblema(p.id, "Problema fechado."),
    });
  }
  if ((p.titulo_manual || p.item_manual) && p.criado_por === "coleta") {
    acoes.push({
      chave: "destravar", rotulo: "Destravar", motivo: "obrigatorio", url: `${base}/destravar`,
      explicacao: "Devolve o nome e o item à coleta. O item volta na hora, pelo incidente mais recente; o nome volta na próxima detecção.",
      depois: () => concluirAcaoProblema(p.id, "Problema destravado: o nome e o item voltam à coleta."),
    });
  }
  acoes.push({
    chave: "abrir-risco", rotulo: "Abrir risco", motivo: "obrigatorio", url: `${base}/abrir-risco`,
    explicacao: "Abre, ou reabre, o risco aberto à mão do item e liga este problema a ele. O risco aberto à mão só fecha à mão.",
    // A API usa o item do problema quando o item vem vazio: sem item no problema, o vazio é "Fora do manual".
    campos: () => [campoItem("Item do risco", p.item, !p.item)],
    montar: (campos, corpo) => {
      corpo.item = String(campos.get("item") || "").trim() || null;
      return null;
    },
    depois: (resposta) => {
      const risco = resposta.risco;
      telaRisco.retorno = { id: risco.id, texto: `Risco aberto à mão e ligado ao problema #${p.id}. A ação está na linha do tempo.` };
      location.hash = `#/riscos/${risco.id}`;
    },
  });
  return acoes;
}

/* O destino é outro problema da mesma fonte, aberto ou resolvido, com o mesmo tipo de dado (real ou exemplo). */
function seletorDestino(p) {
  const select = h("select", { name: "destino_id", required: true }, h("option", { value: "" }, "Carregando os problemas…"));
  select.disabled = true;
  carregarDestinos(p, select);
  return select;
}

async function carregarDestinos(p, select) {
  const params = new URLSearchParams({ origem: p.origem, status: "aberto,resolvido", limite: String(DESTINOS_JUNTAR) });
  let corpo;
  try {
    corpo = exigirOk(await requisitar(`/api/problemas?${params}`));
  } catch (e) {
    select.replaceChildren(h("option", { value: "" }, "Não foi possível carregar os problemas"));
    return;
  }
  const candidatos = corpo.problemas.filter((g) => g.id !== p.id && g.exemplo === p.exemplo);
  select.replaceChildren(
    h("option", { value: "" }, candidatos.length ? "Escolha o problema" : "Não há outro problema desta fonte"),
    ...candidatos.map((g) => {
      const texto = `#${g.id} · ${textoStatus(g.status)} · ${tituloProblema(g)} · ${textoItem(g.item, g.item_nome)}`;
      return h("option", { value: String(g.id) }, texto.length > 140 ? `${texto.slice(0, 139)}…` : texto);
    }));
  select.disabled = !candidatos.length;
}

function acaoTirar(p, i) {
  return {
    chave: `tirar:${i.id}`, rotulo: `Tirar o incidente #${i.id} do problema`, confirmar: "Confirmar: tirar do problema",
    motivo: "opcional", url: `/api/incidentes/${i.id}/tirar-do-problema`,
    explicacao: "O incidente volta para A triar, marcado como decisão manual: as regras de triagem não o pegam mais.",
    depois: () => concluirAcaoProblema(p.id, `O incidente #${i.id} voltou para A triar.`),
  };
}

function secaoIncidentesDoProblema(d, tirar) {
  const p = d.problema;
  const aberta = tirar.find((a) => a.chave === telaDetalhe.acao) || null;
  const linhas = d.incidentes.map((i) => {
    const acao = tirar.find((a) => a.chave === `tirar:${i.id}`);
    let botao = null;
    if (acao) {
      const ativa = aberta === acao;
      botao = h("button", { type: "button", class: ativa ? "btn-acao ativa" : "btn-acao", "aria-expanded": String(ativa) }, "Tirar do problema");
      botao.addEventListener("click", () => alternarAcao(telaDetalhe, acao.chave, renderizarDetalhe));
    }
    const situacao = i.resolvido_em ? `Resolvido em ${formatarDataHora(i.resolvido_em)}` : "Aberto";
    return h("tr", { class: i.resolvido_em ? "resolvida" : null },
      h("td", { class: "celula-nome" },
        h("strong", null, h("span", { class: "grupo-id", text: `#${i.id}` }), " ", i.titulo || i.tipo),
        h("small", { class: "suave", text: [escopoLegivel(i.escopo), i.rota && i.rota !== p.rota ? i.rota : null].filter(Boolean).join(" · ") })),
      h("td", null, formatarDataHora(i.ocorrido_em)),
      h("td", null, celulaPrazo(i.prazo_regulatorio, !i.resolvido_em)),
      h("td", null, i.referencia ? h("span", { title: i.referencia, text: textoReferencia(i.referencia) }) : h("span", { class: "suave", text: "—" })),
      h("td", null, situacao, i.triado_por ? h("small", { class: "suave", text: `triado ${TRIADO_TEXTO[i.triado_por] || i.triado_por}` }) : null),
      h("td", null, botao));
  });
  return h("section", { class: "painel", "aria-labelledby": "titulo-incidentes" },
    h("h2", { id: "titulo-incidentes", text: "Incidentes" }),
    h("p", { class: "descricao" },
      `${numero(p.total_incidentes)} no total, ${plural(p.incidentes_abertos, "aberto", "abertos")}; os abertos e o prazo mais próximo primeiro. `,
      h("a", { href: `#/incidentes/lista?status=todos&problema=${p.id}`, text: "Ver na aba Incidentes" })),
    d.incidentes.length
      ? h("div", { class: "tabela-rolagem" }, tabela(["Incidente", "Ocorrido em", "Prazo", "Referência", "Situação", ""], linhas))
      : h("p", { class: "vazio", text: "Nenhum incidente neste problema." }),
    aberta ? formularioAcao(telaDetalhe, aberta, renderizarDetalhe) : null);
}

function secaoRiscosDoProblema(d) {
  return h("section", { class: "painel", "aria-labelledby": "titulo-riscos" },
    h("h2", { id: "titulo-riscos", text: "Riscos ligados" }),
    d.riscos.length
      ? h("ul", { class: "lista-ligados" }, ...d.riscos.map((r) => h("li", null,
        h("a", { href: `#/riscos/${r.id}` }, h("span", { class: "grupo-id", text: `#${r.id}` }), " ", r.titulo || CONDICAO_TEXTO[r.condicao]),
        selosRisco(r),
        h("small", { class: "suave", text: `${textoItem(r.item, r.item_nome)} · ligado ${r.por === "manual" ? "à mão" : "pela regra"}` }))))
      : h("p", { class: "descricao", text: "Nenhum risco ligado. Use \"Abrir risco\" para ligar este problema a um risco do item." }));
}

function secaoRegrasDoProblema(d) {
  if (!d.regras.length) return null;
  const p = d.problema;
  return h("section", { class: "painel", "aria-labelledby": "titulo-regras" },
    h("h2", { id: "titulo-regras", text: "Regras de triagem" }),
    h("p", { class: "descricao" }, "As regras que mandam incidentes novos para este problema. ",
      h("a", { href: `#/incidentes/triar?origem=${encodeURIComponent(p.origem)}`, text: "Ligar e desligar na aba A triar" })),
    h("div", { class: "tabela-rolagem" }, tabela(["Título contém", "Categoria", "Situação", "Criada por", "Pegou"], d.regras.map((r) =>
      h("tr", { class: r.ativa ? null : "desligada" },
        h("td", null, h("strong", { text: r.texto })),
        h("td", null, r.categoria ? h("code", { text: r.categoria }) : h("span", { class: "suave", text: "Qualquer" })),
        h("td", null, r.ativa ? "Ligada" : "Desligada"),
        h("td", null, r.usuario, h("small", { class: "suave", text: formatarData(r.criada_em) })),
        h("td", { class: "num" }, numero(r.pegos)))))));
}

/* ---------- Detalhe do risco ---------- */

function abrirDetalheRisco(id) {
  if (telaRisco.id !== id) {
    Object.assign(telaRisco, { id, dados: null, mostrar: EVENTOS_POR_VEZ, acao: null, formulario: null });
    $("rd-conteudo").replaceChildren(h("p", { class: "atualizado", text: "Carregando…" }));
  }
  $("rd-voltar").href = enderecoAba("riscos", telaAbas.estados.riscos.filtros);
  carregarItensManual();
  carregarDetalheRisco();
}

async function carregarDetalheRisco() {
  const id = telaRisco.id;
  const consulta = ++telaRisco.consulta;
  let r;
  try {
    r = await requisitar(`/api/riscos/${id}`);
    if (r.status !== 404) exigirOk(r);
  } catch (e) {
    if (consulta !== telaRisco.consulta) return;
    mostrarErro(e);
    if (!telaRisco.dados) $("rd-conteudo").replaceChildren(h("p", { class: "vazio", text: "Não foi possível carregar o risco." }));
    return;
  }
  if (consulta !== telaRisco.consulta) return;
  if (r.status === 404) {
    telaRisco.dados = null;
    $("rd-conteudo").replaceChildren(h("p", { class: "vazio", text: (r.corpo && r.corpo.detail) || `O risco #${id} não existe.` }));
    return;
  }
  telaRisco.dados = r.corpo;
  limparAviso();
  protegido(renderizarDetalheRisco);
}

function concluirAcaoRisco(id, texto) {
  telaRisco.retorno = { id, texto: `${texto} A ação está na linha do tempo.` };
  carregarDetalheRisco();
}

function renderizarDetalheRisco() {
  const d = telaRisco.dados;
  if (!d) return;
  const r = d.risco;
  document.title = `Sentinela OPF · Risco #${r.id}`;
  const acoes = acoesDoRisco(r);
  if (!acoes.some((a) => a.chave === telaRisco.acao)) Object.assign(telaRisco, { acao: null, formulario: null });
  const retorno = telaRisco.retorno && telaRisco.retorno.id === r.id ? telaRisco.retorno.texto : null;
  const partes = [
    cabecalhoRisco(r),
    retorno ? h("p", { class: "retorno", role: "status", text: `✓ ${retorno}` }) : null,
    secaoAcoes(telaRisco, acoes, renderizarDetalheRisco),
    secaoLigados(d.ligados),
    secaoLinhaDoTempo(telaRisco, d.linha_do_tempo, descreverEventoRisco, renderizarDetalheRisco),
  ];
  $("rd-conteudo").replaceChildren(...partes.filter(Boolean));
}

function cabecalhoRisco(r) {
  const aceito = riscoAceito(r);
  const desde = r.status === "aberto"
    ? ["Aberto desde", `${formatarDataHora(r.aberto_em)} (${haQuantoTempo(r.aberto_em)})`]
    : [r.status === "fechado" ? "Fechado em" : "Resolvido em", r.resolvido_em ? formatarDataHora(r.resolvido_em) : "—"];
  const ficha = [
    ["Item do manual", h("a", { href: `#/riscos?item=${encodeURIComponent(r.item)}`, text: textoItem(r.item, r.item_nome) })],
    ["Condição", CONDICAO_TEXTO[r.condicao] || r.condicao],
    ["Gravidade", GRAVIDADE_TEXTO[r.gravidade] || r.gravidade],
    ["Mês do sinal", textoMarco(r.marco)],
    desde,
    ["Reaberturas", r.reaberturas ? vezes(r.reaberturas) : "Nenhuma"],
    ["Aceite", aceito ? `Até ${formatarData(r.aceito_ate)}, por ${r.aceito_por}` : "Sem aceite"],
    ["Fonte do sinal", r.origem ? nomeFonte(r.origem) : "O próprio Sentinela"],
  ];
  const referencias = r.referencias || [];
  return h("section", { class: `painel detalhe-topo gravidade-${r.gravidade}${aceito ? " aceito" : ""}` },
    selosRisco(r),
    h("h1", null, h("span", { class: "grupo-id", text: `#${r.id}` }), " ", r.titulo || CONDICAO_TEXTO[r.condicao]),
    r.descricao ? h("p", { class: "evento-texto", text: r.descricao }) : null,
    h("p", { class: "descricao", text: CONDICAO_EXPLICACAO[r.condicao] || "" }),
    aceito && r.aceito_motivo ? h("blockquote", { class: "motivo-acao", text: `Aceite: ${r.aceito_motivo}` }) : null,
    h("dl", { class: "ficha" }, ...ficha.map(([termo, valor]) => h("div", null, h("dt", { text: termo }), h("dd", null, valor)))),
    referencias.length
      ? h("div", null,
        h("div", { class: "secao-rotulo", text: "Referências do sinal" }),
        h("ul", { class: "lista-referencias" }, ...referencias.map((ref) => h("li", { title: ref, text: textoReferencia(ref) }))))
      : null);
}

function acoesDoRisco(r) {
  const base = `/api/riscos/${r.id}`;
  const aceito = riscoAceito(r);
  const acoes = [];
  if (r.status === "aberto") {
    acoes.push({
      chave: "aceitar", rotulo: aceito ? "Mudar a data do aceite" : "Aceitar até uma data", motivo: "obrigatorio", url: `${base}/aceitar`,
      explicacao: `O risco sai do número do topo até a data. Ele volta antes se a gravidade subir ou se o mês do sinal mudar. A data vai de amanhã até ${DIAS_MAXIMOS_ACEITE} dias.`,
      campos: () => [campoForm("Aceito até", h("input", { name: "ate", type: "date", required: true, min: diaDaqui(1), max: diaDaqui(DIAS_MAXIMOS_ACEITE),
        value: aceito ? diaLocal(new Date(r.aceito_ate)) : null }))],
      montar: (campos, corpo) => {
        corpo.ate = String(campos.get("ate") || "").trim();
        return corpo.ate ? null : "Informe até quando o risco está aceito.";
      },
      depois: () => concluirAcaoRisco(r.id, "Risco aceito."),
    });
  }
  if (r.aceito_ate) {
    acoes.push({
      chave: "revogar-aceite", rotulo: "Revogar o aceite", motivo: "obrigatorio", url: `${base}/revogar-aceite`,
      explicacao: "O risco volta a contar no número do topo agora.",
      depois: () => concluirAcaoRisco(r.id, "Aceite revogado."),
    });
  }
  if (r.condicao === "manual" && r.status !== "fechado") {
    acoes.push({
      chave: "fechar", rotulo: "Fechar", motivo: "obrigatorio", url: `${base}/fechar`,
      explicacao: "Fecha o risco aberto à mão. Os outros riscos se resolvem sozinhos, quando a condição que os abriu deixa de valer.",
      depois: () => concluirAcaoRisco(r.id, "Risco fechado."),
    });
  }
  return acoes;
}

function secaoLigados(ligados) {
  const problemas = ligados.problemas || [];
  const incidentes = ligados.incidentes || [];
  const por = (x) => (x.por === "manual" ? "ligado à mão" : "ligado pela regra");
  return h("section", { class: "painel", "aria-labelledby": "titulo-ligados" },
    h("h2", { id: "titulo-ligados", text: "Ligados" }),
    !problemas.length && !incidentes.length ? h("p", { class: "descricao", text: "Nada ligado a este risco." }) : null,
    problemas.length
      ? h("div", null,
        h("h3", { class: "secao-rotulo", text: plural(problemas.length, "problema", "problemas") }),
        h("ul", { class: "lista-ligados" }, ...problemas.map((p) => h("li", null,
          h("a", { href: `#/incidentes/problemas/${p.id}` }, h("span", { class: "grupo-id", text: `#${p.id}` }), " ", p.titulo || ""),
          h("small", { class: "suave", text: [nomeFonte(p.origem), textoStatus(p.status), por(p)].join(" · ") }),
          celulaPrazo(p.prazo_regulatorio, p.status === "aberto")))))
      : null,
    incidentes.length
      ? h("div", null,
        h("h3", { class: "secao-rotulo", text: plural(incidentes.length, "incidente", "incidentes") }),
        h("ul", { class: "lista-ligados" }, ...incidentes.map((i) => h("li", null,
          h("a", { href: `#/incidentes/lista?status=todos&texto=${encodeURIComponent(`#${i.id}`)}` },
            h("span", { class: "grupo-id", text: `#${i.id}` }), " ", i.titulo || ""),
          h("small", { class: "suave", text: [nomeFonte(i.origem), textoReferencia(i.referencia), i.resolvido_em ? "resolvido" : "aberto", por(i)].join(" · ") }),
          i.problema_id
            ? h("small", null, "no problema ", linkProblema(i.problema_id))
            : h("small", { class: "suave", text: i.resolvido_em ? "sem problema" : "a triar" })))))
      : null);
}

/* ---------- Eventos ---------- */

function ligarEventosProblemas() {
  for (const aba of Object.keys(ABAS)) {
    for (const controle of controlesFiltro(aba)) {
      const texto = controle.tagName === "INPUT" && controle.type !== "checkbox";
      controle.addEventListener(texto ? "input" : "change", () => {
        const filtros = telaAbas.estados[aba].filtros;
        filtros[controle.dataset.filtro] = controle.type === "checkbox" ? (controle.checked ? controle.value : "") : controle.value;
        if (aba === "triar") telaTriar.retorno = null;
        clearTimeout(telaAbas.temporizadorTexto);
        if (texto) telaAbas.temporizadorTexto = setTimeout(() => aplicarFiltros(aba), ESPERA_TEXTO_MS);
        else aplicarFiltros(aba);
      });
    }
  }
  $("r-limpar").addEventListener("click", () => limparFiltros("riscos"));
  $("p-limpar").addEventListener("click", () => limparFiltros("problemas"));
  $("i-limpar").addEventListener("click", () => limparFiltros("incidentes"));
  $("t-limpar").addEventListener("click", () => limparFiltros("triar"));

  $("t-usuario").value = lerUsuario();
  desenharCampoItem($("t-item-campo"), "");
  $("t-destino-existente").addEventListener("change", mostrarDestino);
  $("t-destino-novo").addEventListener("change", mostrarDestino);
  $("t-busca").addEventListener("input", () => {
    clearTimeout(telaTriar.temporizadorBusca);
    telaTriar.temporizadorBusca = setTimeout(buscarCandidatos, ESPERA_TEXTO_MS);
  });
  $("t-regra").addEventListener("change", mostrarCamposRegra);
  $("t-regra-texto").addEventListener("input", agendarPrevia);
  $("t-regra-categoria").addEventListener("input", agendarPrevia);
  $("t-limpar-selecao").addEventListener("click", () => {
    telaTriar.selecao.clear();
    atualizarSelecao();
  });
  $("t-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    enviarTriagem();
  });
}
