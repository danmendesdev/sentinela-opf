"use strict";

/* ---------- Portal do time (#56) ----------
   O menu lateral, os filtros globais e o redirecionamento das rotas antigas. Usa os utilitários de app.js (h, $,
   requisitar, exigirOk, mostrarErro, protegido e o `estado`), que é carregado antes; app.js chama `rotaRedirecionada`
   ao ler o endereço e `mostrarFiltrosGlobais` ao trocar de tela.

   Os filtros globais (período, domínio, BU e squad) ficam na consulta do hash, junto com os filtros da tela
   ("#/incidentes/lista?periodo=90d&dominio=contas&status=todos"), e acompanham a navegação: o clique num link interno
   leva os que o link não traz. Cada tela declara em TELAS (app.js) os filtros que respeita; os outros ficam
   desabilitados, com a dica "Esta tela não filtra por <filtro>". O período padrão (30 dias) e o "todos" não vão para o
   endereço. */

const PERIODO_PADRAO_PORTAL = "30d";
const FILTROS_GLOBAIS = ["periodo", "dominio", "bu", "squad"];
const ROTULO_FILTRO_GLOBAL = { periodo: "período", dominio: "domínio", bu: "BU", squad: "squad" };

/* As rotas de antes do portal, na ordem em que são testadas: [expressão sobre o hash sem o "#", destino com $1, $2].
   A consulta vai junto. O "#/incidentes" antigo era a aba Incidentes: com algum filtro dela, vai para a lista; sem
   filtro, abre o item Incidentes. Um teste em Python lê esta tabela (JSON puro entre os colchetes). */
const ROTAS_ANTIGAS = [
  ["^/operacional(/[^?]*)?(\\?.*)?$", "/fontes$1$2"],
  ["^/coletas(/[^?]*)?(\\?.*)?$", "/fontes/coletas$1$2"],
  ["^/problemas(/[^?]*)?(\\?.*)?$", "/incidentes/problemas$1$2"],
  ["^/triar(\\?.*)?$", "/incidentes/triar$1"],
  ["^/incidentes\\?((?:.*&)?(?:origem|situacao|status|texto|prazo|problema)=.*)$", "/incidentes/lista?$1"]
];

const portal = { opcoes: null, consulta: 0 };

/* O destino de uma rota antiga ("/operacional/x?y" → "/fontes/x?y"), ou null quando a rota já é a nova. */
function rotaRedirecionada(caminhoComConsulta) {
  for (const [expressao, destino] of ROTAS_ANTIGAS) {
    const casou = new RegExp(expressao).exec(caminhoComConsulta);
    if (casou) return destino.replace(/\$(\d)/g, (_, n) => casou[Number(n)] || "");
  }
  return null;
}

function consultaDoHash(hash = location.hash) {
  const posicao = hash.indexOf("?");
  return new URLSearchParams(posicao >= 0 ? hash.slice(posicao + 1) : "");
}

/* Os filtros globais do endereço, validados contra as opções quando elas já chegaram. */
function filtrosGlobais(hash = location.hash) {
  const params = consultaDoHash(hash);
  const filtros = {
    periodo: params.get("periodo") || PERIODO_PADRAO_PORTAL,
    dominio: params.get("dominio") || "",
    bu: params.get("bu") || "",
    squad: params.get("squad") || "",
  };
  const o = portal.opcoes;
  if (o) {
    if (!o.periodos.some((p) => p.id === filtros.periodo)) filtros.periodo = PERIODO_PADRAO_PORTAL;
    if (filtros.dominio && !o.dominios.some((d) => d.id === filtros.dominio)) filtros.dominio = "";
  }
  return filtros;
}

/* Os filtros globais fora do padrão, como parâmetros de consulta. */
function parametrosGlobais(filtros = filtrosGlobais()) {
  const params = new URLSearchParams();
  for (const chave of FILTROS_GLOBAIS) {
    const valor = filtros[chave];
    if (valor && !(chave === "periodo" && valor === PERIODO_PADRAO_PORTAL)) params.set(chave, valor);
  }
  return params;
}

/* O endereço com os filtros globais atuais que ele não traz ("#/riscos" → "#/riscos?dominio=contas"). */
function comFiltrosGlobais(endereco, filtros = filtrosGlobais()) {
  const [caminho, consulta = ""] = endereco.split("?");
  const params = new URLSearchParams(consulta);
  for (const [chave, valor] of parametrosGlobais(filtros)) if (!params.has(chave)) params.set(chave, valor);
  const texto = params.toString();
  return texto ? `${caminho}?${texto}` : caminho;
}

/* Troca um filtro global no endereço atual, mantendo os filtros da tela. */
function trocarFiltroGlobal(chave, valor) {
  const [caminho] = location.hash.split("?");
  const params = consultaDoHash();
  const filtros = { ...filtrosGlobais(), [chave]: valor };
  if (chave === "bu" && valor && filtros.squad) {
    const squad = (portal.opcoes ? portal.opcoes.squads : []).find((s) => s.nome === filtros.squad);
    if (squad && squad.bu !== valor) filtros.squad = ""; // a squad de outra BU sai do filtro
  }
  for (const c of FILTROS_GLOBAIS) params.delete(c);
  for (const [c, v] of parametrosGlobais(filtros)) params.set(c, v);
  const texto = params.toString();
  location.hash = texto ? `${caminho || "#/"}?${texto}` : (caminho || "#/");
}

async function carregarOpcoesPortal() {
  const consulta = ++portal.consulta;
  try {
    const opcoes = exigirOk(await requisitar("/api/portal/filtros"));
    if (consulta !== portal.consulta) return;
    portal.opcoes = opcoes;
  } catch (e) {
    if (consulta === portal.consulta) mostrarErro(e);
    return;
  }
  preencherOpcoesPortal();
  mostrarFiltrosGlobais();
}

function opcoesSelect(select, pares, rotuloTodos) {
  select.replaceChildren(...(rotuloTodos != null ? [h("option", { value: "" }, rotuloTodos)] : []),
    ...pares.map(([valor, texto]) => h("option", { value: valor }, texto)));
}

function preencherOpcoesPortal() {
  const o = portal.opcoes;
  opcoesSelect($("fg-periodo"), o.periodos.map((p) => [p.id, p.nome]), null);
  opcoesSelect($("fg-dominio"), o.dominios.map((d) => [d.id, d.nome]), "Todos");
  opcoesSelect($("fg-bu"), o.bus.map((bu) => [bu, bu]), "Todas");
  $("fg-bu-campo").hidden = !o.bus.length;
  $("fg-squad-campo").hidden = !o.squads.length;
  $("fg-exemplo").hidden = !o.exemplo;
}

/* As squads da BU escolhida (todas, sem BU); a squad do endereço fica na lista mesmo fora dela. */
function preencherSquadsPortal(filtros) {
  const o = portal.opcoes;
  if (!o) return;
  const nomes = [...new Set(o.squads.filter((s) => !filtros.bu || s.bu === filtros.bu).map((s) => s.nome))];
  if (filtros.squad && !nomes.includes(filtros.squad)) nomes.push(filtros.squad);
  opcoesSelect($("fg-squad"), nomes.map((n) => [n, n]), "Todas");
}

/* Mostra os valores do endereço e liga só os filtros que a tela atual respeita. */
function mostrarFiltrosGlobais() {
  const filtros = filtrosGlobais();
  preencherSquadsPortal(filtros);
  const tela = TELAS[estado.tela];
  const respeita = new Set((tela && tela.filtros) || []);
  for (const chave of FILTROS_GLOBAIS) {
    const select = $(`fg-${chave}`);
    const valor = filtros[chave];
    if (select.tagName === "SELECT" && valor && ![...select.options].some((o) => o.value === valor)) {
      select.append(h("option", { value: valor }, valor));
    }
    select.value = valor;
    select.disabled = !respeita.has(chave);
    // a dica vai no rótulo: o campo desabilitado não mostra o title em todos os navegadores
    $(`fg-${chave}-campo`).title = respeita.has(chave) ? "" : `Esta tela não filtra por ${ROTULO_FILTRO_GLOBAL[chave]}`;
  }
  const algum = respeita.size > 0;
  $("filtros-globais").classList.toggle("sem-filtros", !algum);
  $("fg-nota").textContent = algum ? "" : "Esta tela não usa os filtros globais.";
}

/* O menu recolhe num botão abaixo de 900 px. */
function alternarMenuPortal(abrir) {
  const menu = $("menu-lateral");
  const aberto = abrir == null ? !menu.classList.contains("aberto") : abrir;
  menu.classList.toggle("aberto", aberto);
  $("menu-alternar").setAttribute("aria-expanded", String(aberto));
}

function ligarPortal() {
  for (const chave of FILTROS_GLOBAIS) {
    $(`fg-${chave}`).addEventListener("change", (ev) => trocarFiltroGlobal(chave, ev.target.value));
  }
  $("menu-alternar").addEventListener("click", () => alternarMenuPortal());
  // o clique num link interno leva os filtros globais que o link não traz
  document.addEventListener("click", (ev) => {
    const link = ev.target.closest && ev.target.closest('a[href^="#/"]');
    if (!link || ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    if (link.closest("#menu-lateral")) alternarMenuPortal(false);
    const destino = comFiltrosGlobais(link.getAttribute("href"));
    if (destino === link.getAttribute("href")) return;
    ev.preventDefault(); // sem mudar o href: o link não guarda um filtro que depois muda
    location.hash = destino;
  }, true);
  carregarOpcoesPortal();
}
