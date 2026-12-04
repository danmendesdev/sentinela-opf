"use strict";

const SVG_NS = "http://www.w3.org/2000/svg";
const INTERVALO_SYNC_MS = 1000;
const INTERVALO_RETENTATIVA_MS = 3000;
const ESPERA_FECHAR_SYNC_MS = 5000; // a sincronização sem erro sai da tela sozinha depois disso
const INTERVALO_SYNC_OCIOSO_MS = 30000; // sem acompanhar, confere se outro processo começou uma sincronização (#46)

const SEMAFORO_TEXTO = { verde: "Verde", amarelo: "Atenção", vermelho: "Crítico", cinza: "Sem medição" };
const TENDENCIA = {
  melhorou: { seta: "↓", texto: "melhorou" },
  piorou: { seta: "↑", texto: "piorou" },
  estavel: { seta: "→", texto: "estável" },
};

const VERSAO_PAGINA = lerVersaoPagina();

const estado = {
  tela: "executiva",
  resumo: null,
  manual: null, // #31: o veredito de cada item do Manual de Monitoramento
  execucao: null,
  acompanhando: false,
  temporizador: null,
  temporizadorFechar: null,
  versaoNova: null,
  fonteAberta: null, // #50: a fonte com a gaveta de detalhe aberta ("#/fontes/<fonte>")
  filtros: filtrosIniciais(),
};

function filtrosIniciais() {
  return { busca: "", semaforo: "todos" };
}

const $ = (id) => document.getElementById(id);

function h(tag, attrs, ...filhos) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else e.setAttribute(k, v);
  }
  for (const f of filhos.flat()) if (f != null && f !== false) e.append(f);
  return e;
}

function s(tag, attrs, ...filhos) {
  const e = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === "class") e.setAttribute("class", v);
    else if (k === "text") e.textContent = v;
    else e.setAttribute(k, v);
  }
  for (const f of filhos.flat()) if (f != null && f !== false) e.append(f);
  return e;
}

/* Nunca arredonda para 100% o que não está completo (nem para 0% o que não está vazio):
   984/985 vira "99,8%". */
function pct(v) {
  if (typeof v !== "number") return "—";
  const p = v * 100;
  if ((p > 99 && p < 100) || (p > 0 && p < 1)) {
    const truncado = Math.max(Math.floor(p * 10) / 10, 0.1);
    return `${truncado.toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`;
  }
  return `${Math.round(p)}%`;
}

function numero(n) {
  return typeof n === "number" ? n.toLocaleString("pt-BR") : "—";
}

function plural(n, singular, varios) {
  return `${numero(n)} ${n === 1 ? singular : varios}`;
}

function duracao(segundos) {
  if (typeof segundos !== "number") return "";
  if (segundos < 60) return `${Math.max(1, Math.round(segundos))}\u00a0s`;
  if (segundos >= 3600) {
    const horas = Math.floor(segundos / 3600);
    const min = Math.round((segundos % 3600) / 60);
    return min ? `${horas}\u00a0h ${min}\u00a0min` : `${horas}\u00a0h`;
  }
  const min = Math.floor(segundos / 60);
  const resto = Math.round(segundos % 60);
  return resto ? `${min}\u00a0min ${resto}\u00a0s` : `${min}\u00a0min`;
}

function dois(n) {
  return String(n).padStart(2, "0");
}

function formatarDataHora(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return `${dois(d.getDate())}/${dois(d.getMonth() + 1)}/${d.getFullYear()} ${dois(d.getHours())}:${dois(d.getMinutes())}`;
}

function haQuanto(iso) {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "—";
  const min = Math.max(0, Math.floor((Date.now() - t) / 60000));
  if (min < 60) return `${min} min`;
  const horas = Math.floor(min / 60);
  if (horas < 24) return `${horas} h`;
  const dias = Math.floor(horas / 24);
  return dias === 1 ? "1 dia" : `${dias} dias`;
}

/* ---------- Avisos, erros e versão ----------
   Três tipos de erro, cada um com a própria mensagem: rede (o fetch falhou), HTTP (o servidor
   respondeu com erro) e tela (exceção ao desenhar). O aviso de versão nova tem prioridade. */

class ErroRede extends Error {}

class ErroHttp extends Error {
  constructor(status, detalhe) {
    super(`HTTP ${status}`);
    this.status = status;
    this.detalhe = detalhe;
  }
}

const RECARREGAR = { rotulo: "Recarregar", aoClicar: () => location.reload() };
const TENTAR_DE_NOVO = {
  rotulo: "Tentar de novo",
  aoClicar: () => {
    limparAviso();
    recarregarTela();
    retomarSync();
  },
};

function lerVersaoPagina() {
  const meta = document.querySelector('meta[name="sentinela-versao"]');
  const v = meta ? meta.content : "";
  return v && !v.includes("{{") ? v : null;
}

function versaoLegivel(id) {
  const [semantica, build] = id.split("+");
  return build ? `${semantica} (${build.split(".")[0]})` : semantica;
}

function mostrarAviso(texto, { tipo = "erro", acao = null } = {}) {
  if (estado.versaoNova && tipo !== "atualizacao") {
    mostrarAtualizacao();
    return;
  }
  const el = $("aviso");
  const filhos = [h("span", { class: "aviso-texto" }, texto)];
  if (acao) {
    const botao = h("button", { type: "button", class: "aviso-acao" }, acao.rotulo);
    botao.addEventListener("click", acao.aoClicar);
    filhos.push(botao);
  }
  el.replaceChildren(...filhos);
  el.className = `aviso ${tipo}`;
  el.hidden = false;
}

function mostrarAtualizacao() {
  mostrarAviso(
    `O Sentinela foi atualizado para a versão ${versaoLegivel(estado.versaoNova)}. Recarregue a página para usar a versão nova.`,
    { tipo: "atualizacao", acao: RECARREGAR },
  );
}

function limparAviso() {
  if (estado.versaoNova) return;
  $("aviso").hidden = true;
}

function erroDaTela(e) {
  console.error(e);
  const mensagem = e && e.message ? e.message : String(e);
  mostrarAviso(`A tela encontrou um erro ao mostrar os dados (${mensagem}). Recarregue a página.`, { acao: RECARREGAR });
}

function mostrarErro(e, sufixo = "") {
  if (e instanceof ErroRede) {
    mostrarAviso(`Não foi possível falar com o servidor. Verifique a conexão e tente de novo.${sufixo}`, { acao: TENTAR_DE_NOVO });
  } else if (e instanceof ErroHttp) {
    const detalhe = e.detalhe ? `: ${e.detalhe}` : "";
    mostrarAviso(`O servidor respondeu com erro (HTTP ${e.status})${detalhe}.${sufixo}`, { acao: TENTAR_DE_NOVO });
  } else {
    erroDaTela(e);
  }
}

/* Desenha sem deixar uma exceção da tela virar erro de rede nem parar o acompanhamento. */
function protegido(desenhar) {
  try {
    desenhar();
  } catch (e) {
    erroDaTela(e);
  }
}

function conferirVersao(doServidor) {
  if (!doServidor || !VERSAO_PAGINA || doServidor === VERSAO_PAGINA || doServidor === estado.versaoNova) return;
  estado.versaoNova = doServidor;
  mostrarAtualizacao();
}

async function requisitar(url, opcoes) {
  let resp;
  try {
    resp = await fetch(url, opcoes);
  } catch (e) {
    throw new ErroRede(e && e.message ? e.message : "erro de rede");
  }
  conferirVersao(resp.headers.get("X-Sentinela-Versao"));
  let corpo = null;
  try {
    corpo = await resp.json();
  } catch (e) {
    corpo = null;
  }
  return { status: resp.status, ok: resp.ok, corpo };
}

function erroHttp(r) {
  return new ErroHttp(r.status, r.corpo && typeof r.corpo.detail === "string" ? r.corpo.detail : null);
}

function exigirOk(r) {
  if (!r.ok || !r.corpo) throw erroHttp(r);
  return r.corpo;
}

async function conferirVersaoNoServidor() {
  try {
    await requisitar("/saude");
  } catch (e) {
    /* sem rede: a próxima chamada da tela mostra o erro */
  }
}

function formatarRotuloVersao() {
  const quando = document.querySelector("#versao time");
  if (quando) quando.textContent = formatarDataHora(quando.getAttribute("datetime"));
}

/* ---------- Resumo ---------- */

async function carregarResumo() {
  let corpo;
  try {
    corpo = exigirOk(await requisitar("/api/resumo"));
  } catch (e) {
    mostrarErro(e);
    if (!estado.resumo) for (const id of ["atualizado-em", "e-atualizado-em"]) $(id).textContent = "Dados indisponíveis";
    return;
  }
  estado.resumo = corpo;
  limparAviso();
  protegido(renderizarExecutiva);
  carregarManual();
  protegido(renderizar);
  if (estado.tela === "riscosProblemas") protegido(renderizarAba); // os nomes das fontes vêm do resumo
  else if (estado.tela === "coletas") protegido(renderizarColetas); // os botões da fonte vêm do resumo
  else if (estado.tela === "itemColeta") protegido(renderizarItemColeta);
}

function fontesFiltradas() {
  const f = estado.filtros;
  const busca = f.busca.trim().toLowerCase();
  return (estado.resumo.fontes || [])
    .filter((x) => !busca || String(x.nome || "").toLowerCase().includes(busca))
    .filter((x) => f.semaforo === "todos" || x.semaforo === f.semaforo)
    .sort((a, b) => (a.ordem ?? 0) - (b.ordem ?? 0));
}

function renderizar() {
  const r = estado.resumo;
  if (!r) return;
  $("atualizado-em").textContent = r.gerado_em ? `Atualizado em ${formatarDataHora(r.gerado_em)}` : "Atualização desconhecida";
  renderizarIndicadores(r.totais || {});
  renderizarGrade();
  renderizarPendencias(r.pendencias || []);
}

/* #52: as fontes agrupadas pela origem; a visão executiva e o resumo da tela Coletas usam os mesmos grupos (`membros`,
   com a mãe primeiro). Na operacional, cada grupo é um bloco de linhas. A fonte de que outras dependem (a primeira de
   `depende_de`) abre o bloco dela, em destaque, com as dependentes abaixo; as soltas ficam em públicas e do Dream Bank. Com filtro, o bloco
   aparece quando alguma fonte dele passa, e a mãe fica sempre como contexto. */
function gruposOperacionais(lista) {
  const todas = estado.resumo.fontes || [];
  const visiveis = new Set(lista.map((f) => f.id));
  const maes = new Set(todas.map((f) => (f.depende_de || [])[0]).filter(Boolean));
  const porOrdem = (a, b) => (a.ordem ?? 0) - (b.ordem ?? 0);
  const soltas = lista.filter((f) => !maes.has(f.id) && !(f.depende_de || []).length);
  const grupos = [];
  for (const [tipo, rotulo, dica] of GRUPOS_DE_FONTE) {
    const cards = soltas.filter((f) => (f.tipo === "interna" ? "interna" : "publica") === tipo);
    if (cards.length) grupos.push({ rotulo, dica, cards, membros: cards });
  }
  for (const mae of todas.filter((f) => maes.has(f.id)).sort(porOrdem)) {
    const filhas = todas.filter((f) => (f.depende_de || [])[0] === mae.id).sort(porOrdem);
    if (!visiveis.has(mae.id) && !filhas.some((f) => visiveis.has(f.id))) continue;
    const visiveisFilhas = filhas.filter((f) => visiveis.has(f.id));
    grupos.push({ rotulo: mae.nome || mae.id, dica: `${mae.nome || mae.id} e as fontes que leem o que ela coleta`,
      mae, filhas: visiveisFilhas, membros: [mae, ...visiveisFilhas] });
  }
  return grupos;
}

function renderizarGrade() {
  const lista = fontesFiltradas();
  $("grade").replaceChildren(...gruposOperacionais(lista).map((g) =>
    h("section", { class: "grupo-operacional", "aria-label": g.rotulo },
      h("h2", { class: "grupo-operacional-titulo", text: g.rotulo }),
      g.mae ? blocoDependencia(g.mae, g.filhas)
        : h("article", { class: "bloco-fonte sem-mae" },
          h("ul", { class: "linhas-dependentes", "aria-label": g.rotulo },
            ...g.cards.map((f) => h("li", null, linhaFonte(f, false))))))));
  renderizarSyncCartoes();
  const vazio = $("vazio");
  vazio.hidden = lista.length > 0;
  vazio.textContent = "Nenhuma fonte corresponde aos filtros selecionados.";
  if (estado.tela === "operacional") abrirDetalheFonte();
}

/* #32: riscos, problemas e incidentes a triar levam à aba de cada um; os três não somam dado de exemplo. */
function renderizarIndicadores(t) {
  const itens = [
    ["Fontes", t.fontes, false, null, false],
    ["Riscos abertos", t.riscos_abertos, (t.riscos_abertos || 0) > 0, "#/riscos", true],
    ["Problemas abertos", t.problemas_abertos, false, "#/incidentes/problemas", true],
    ["A triar", t.a_triar, false, "#/incidentes/triar", true],
    ["Fontes com erro na última coleta", t.fontes_com_erro, (t.fontes_com_erro || 0) > 0, null, false],
  ];
  const semExemplo = (t.fontes_exemplo || 0) > 0 ? "sem contar dados de exemplo" : null;
  $("indicadores").replaceChildren(
    ...itens.map(([rotulo, valor, alerta, link, exemplo]) =>
      h(link ? "a" : "div", { class: alerta ? "indicador alerta" : "indicador", href: link },
        h("div", { class: "valor", text: typeof valor === "number" ? String(valor) : "—" }),
        h("div", { class: "rotulo", text: rotulo }),
        semExemplo && exemplo ? h("div", { class: "nota", text: semExemplo }) : null)
    )
  );
}

/* ---------- Cartão ---------- */

function blocoAderencia(f) {
  if (f.ponto_cego) {
    return h("div", { class: "aderencia-caixa ader-cega" },
      h("div", { class: "aderencia-valor", text: "Não medida" }),
      h("div", { class: "aderencia-nota", text: "Origem dos dados ainda a descobrir" }));
  }
  switch (f.aderencia_tipo) {
    case "calculada":
      return h("div", { class: "aderencia-caixa ader-calculada" },
        h("div", { class: "aderencia-valor", text: pct(f.aderencia) }),
        h("div", { class: "aderencia-nota", text: "Aderência calculada" }));
    case "fixa":
      return null;
    case "contagem": {
      const t = TENDENCIA[f.tendencia];
      const texto = textoAbertos(f.problemas_abertos);
      return h("div", { class: "aderencia-caixa ader-contagem" },
        h("div", { class: "aderencia-valor", text: texto }),
        t
          ? h("div", { class: `tendencia ${f.tendencia}`, text: `${t.seta} ${t.texto}` })
          : h("div", { class: "aderencia-nota", text: "Sem comparação de tendência" }));
    }
    default:
      return h("div", { class: "aderencia-caixa ader-sem" },
        h("div", { class: "aderencia-valor", text: "—" }),
        h("div", { class: "aderencia-nota", text: "Sem medição" }));
  }
}

/* #32: o risco é do item do manual, não da fonte; a aderência por contagem é a dos problemas abertos. */
function textoAbertos(problemas) {
  if (typeof problemas !== "number") return "—";
  return `${problemas} ${problemas === 1 ? "problema aberto" : "problemas abertos"}`;
}

function sparkline(f) {
  const hist = f.historico || [];
  if (!hist.length) return null;
  const usaProblemas = f.aderencia_tipo === "contagem";
  const valor = usaProblemas
    ? (p) => (typeof p.problemas_abertos === "number" ? p.problemas_abertos + (p.a_triar || 0) : null)
    : (p) => p.completude;
  const valores = hist.map(valor).filter((v) => typeof v === "number");
  if (!valores.length) return null;

  const L = 200, A = 36, m = 4;
  let min = usaProblemas ? Math.min(...valores) : 0;
  let max = usaProblemas ? Math.max(...valores) : 1;
  if (max === min) { max = min + 1; if (usaProblemas) min = Math.max(0, min - 1); }
  const xs = (i) => (valores.length === 1 ? L / 2 : m + (i * (L - 2 * m)) / (valores.length - 1));
  const ys = (v) => A - m - ((v - min) / (max - min)) * (A - 2 * m);
  const d = valores.map((v, i) => `${i ? "L" : "M"}${xs(i).toFixed(1)} ${ys(v).toFixed(1)}`).join(" ");
  const ultimo = valores.length - 1;
  const rotulo = usaProblemas ? "Problemas e riscos abertos" : "Completude";
  const descricao = `${rotulo} nos últimos ${valores.length} ${valores.length === 1 ? "ponto" : "pontos"}`;

  const svg = s("svg", { class: "spark", viewBox: `0 0 ${L} ${A}`, preserveAspectRatio: "none", role: "img", "aria-label": descricao },
    s("title", { text: descricao }),
    valores.length > 1 ? s("path", { d }) : null,
    s("circle", { cx: xs(ultimo).toFixed(1), cy: ys(valores[ultimo]).toFixed(1), r: 3 }));
  return h("div", null, svg, h("div", { class: "spark-legenda", text: descricao }));
}

function linhaColeta(f) {
  const c = f.ultima_coleta;
  if (!c) return h("div", { class: "coleta", text: "Nunca coletado" });
  if (c.status === "em_andamento") return h("div", { class: "coleta", text: "Coletando…" });
  const tempo = f.exemplo ? "" : duracao(c.duracao_s);
  if (c.status === "erro") {
    const depois = tempo ? ` (depois de ${tempo})` : "";
    return h("div", { class: "coleta erro", text: `Erro na coleta${depois}: ${c.erro || "motivo não informado"}` });
  }
  if (c.status === "sucesso") {
    const quando = haQuanto(c.finalizada_em || c.iniciada_em);
    if (f.exemplo) return h("div", { class: "coleta", text: `Exemplo gerado há ${quando}` });
    return h("div", { class: "coleta", text: tempo ? `Coletado há ${quando}, em ${tempo}` : `Coletado há ${quando}` });
  }
  return h("div", { class: "coleta", text: "Nunca coletado" });
}

/* Duração típica da sync da fonte (#26): a mediana e a mais longa das últimas coletas com sucesso. */
function linhaDuracaoTipica(f) {
  const d = f.duracao;
  if (f.exemplo || !d || d.amostras < 2) return null;
  return h("div", {
    class: "coleta",
    title: `Mediana e máximo das últimas ${d.amostras} coletas com sucesso`,
    text: `Sync típica: ${duracao(d.mediana_s)} · a mais longa: ${duracao(d.maxima_s)} (últimas ${d.amostras})`,
  });
}

function secaoAderencia(f) {
  const bloco = blocoAderencia(f);
  return bloco ? h("div", null, h("div", { class: "secao-rotulo", text: "Aderência" }), bloco) : null;
}

/* Com `link`, a contagem maior que zero leva à aba de riscos e problemas já filtrada. */
function contagem(n, singular, plural, link) {
  const numero = typeof n === "number";
  const filhos = [h("b", { text: numero ? String(n) : "—" }), ` ${numero && n === 1 ? singular : plural}`];
  return link && numero && n > 0 ? h("a", { class: "contagem-link", href: link }, ...filhos) : h("span", null, ...filhos);
}

function iconeSync() {
  const traco = { fill: "none", stroke: "currentColor", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round" };
  return s("svg", { class: "icone-sync", viewBox: "0 0 24 24", width: 18, height: 18, "aria-hidden": "true" },
    s("path", { d: "M20 12a8 8 0 0 0-14.2-5L4 9", ...traco }),
    s("path", { d: "M4 4v5h5", ...traco }),
    s("path", { d: "M4 12a8 8 0 0 0 14.2 5L20 15", ...traco }),
    s("path", { d: "M20 20v-5h-5", ...traco }));
}

function atualizarBotaoFonte(botao) {
  const exec = estado.execucao;
  const andamento = !!exec && exec.status === "em_andamento";
  const fonte = andamento && (exec.fontes || []).find((x) => x.fonte_id === botao.dataset.syncBotao);
  botao.disabled = andamento;
  botao.classList.toggle("girando", !!fonte && fonte.status === "em_andamento");
}

function botaoSyncFonte(f) {
  const nome = f.nome || f.id;
  const botao = h("button", {
    type: "button", class: "btn-sync-fonte", "data-sync-botao": f.id,
    "aria-label": `Sincronizar ${nome}`, title: `Sincronizar só ${nome}`,
  }, iconeSync());
  botao.addEventListener("click", () => iniciarSync(f.id));
  atualizarBotaoFonte(botao);
  return botao;
}

function botaoForcarFonte(f) {
  const nome = f.nome || f.id;
  const botao = h("button", {
    type: "button", class: "btn-forcar-fonte", "data-sync-botao": f.id, text: "Forçar",
    "aria-label": `Forçar a coleta de ${nome}`,
    title: `Coleta ${nome} de novo, inclusive o que ainda está na validade`,
  });
  botao.addEventListener("click", () => {
    if (window.confirm(`Forçar a coleta de ${nome}? A sincronização refaz também o que ainda está na validade.`)) {
      iniciarSync(f.id, { forcar: true });
    }
  });
  atualizarBotaoFonte(botao);
  return botao;
}

function lacunas(f) {
  if (!f.lacunas || !f.lacunas.length) return null;
  return h("ul", { class: "lacunas", "aria-label": "Por que a completude não está em 100%" },
    ...f.lacunas.map((texto) => h("li", { text: texto })));
}

function avisos(f) {
  if (!f.avisos || !f.avisos.length) return null;
  return h("ul", { class: "avisos", "aria-label": "Avisos sobre os dados da fonte" },
    ...f.avisos.map((texto) => h("li", { text: texto })));
}

function observacoes(f) {
  if (!f.observacoes || !f.observacoes.length) return null;
  return h("ul", { class: "observacoes", "aria-label": "Observações sobre os dados da fonte" },
    ...f.observacoes.map((texto) => h("li", { text: texto })));
}

/* #50: o card da visão operacional é enxuto: nome, semáforo com o motivo numa linha, completude, aderência,
   contagens e a última coleta. O resto (descrição, lacunas, avisos, observações, histórico, duração típica, Forçar e
   o link da tela Coletas) fica na gaveta de detalhe, aberta pelo card ou por "#/fontes/<fonte>". */
/* ---------- Bloco de dependência (#52) ---------- */

function fontePorId(id) {
  return ((estado.resumo && estado.resumo.fontes) || []).find((f) => f.id === id) || null;
}

/* A dependência cuja última coleta falhou: o dado da fonte pode estar velho, mesmo com ela verde. */
function origensComErro(f) {
  return (f.depende_de || []).map(fontePorId)
    .filter((o) => o && o.ultima_coleta && o.ultima_coleta.status === "erro");
}

function blocoDependencia(mae, filhas) {
  const sem = corDoSemaforo(mae);
  return h("article", { class: `bloco-fonte cor-${sem}` },
    linhaFonte(mae, true),
    filhas.length
      ? h("ul", { class: "linhas-dependentes", "aria-label": `Fontes que dependem de ${mae.nome || mae.id}` },
        ...filhas.map((f) => h("li", null, linhaFonte(f, false))))
      : null);
}

/* Uma linha por fonte: semáforo, nome, completude, aderência, contagem e a coleta. A mãe leva o botão de sincronizar. */
function linhaFonte(f, mae) {
  const sem = corDoSemaforo(f);
  const nome = f.nome || f.id;
  const motivo = f.semaforo_motivo || SEMAFORO_TEXTO[sem];
  const completude = f.ponto_cego ? 0 : f.completude;
  const largura = typeof completude === "number" ? Math.max(0, Math.min(1, completude)) * 100 : 0;
  const ader = resumoAderencia(f);
  const tambem = (f.depende_de || []).slice(1).map(fontePorId).filter(Boolean);
  const comErro = origensComErro(f);
  const linha = h("div", { class: `linha-fonte${mae ? " mae" : ""} cor-${sem}`, "data-cartao-fonte": f.id, tabindex: "-1" },
    h("div", { class: "linha-fonte-nome" },
      h("span", { class: "linha-fonte-cabeca" },
        h("span", { class: `selo-semaforo ${sem}`, title: motivo, text: mae ? SEMAFORO_TEXTO[sem] : "" },
          h("span", { class: "so-leitor", text: `${mae ? "" : SEMAFORO_TEXTO[sem]}: ${motivo}` })),
        h(mae ? "h3" : "span", { class: "linha-fonte-titulo" },
          h("a", { class: "link-cartao", href: linkDetalheFonte(f.id), text: nome }))),
      ...tambem.map((o) => h("span", { class: "etiqueta-cartao", text: `também usa ${o.nome || o.id}` })),
      ...comErro.map((o) => h("span", { class: "etiqueta-cartao alerta", title: o.ultima_coleta.erro || null,
        text: `${o.nome || o.id} com erro na coleta` })),
      f.exemplo ? h("span", { class: "etiqueta-cartao", text: "Exemplo" }) : null),
    h("div", { class: "linha-fonte-metrica", title: "Completude" },
      h("span", { class: "linha-fonte-valor", text: pct(completude) }),
      h("span", { class: "barra fina", role: "img", "aria-label": `Completude ${pct(completude)}` },
        h("i", { style: `width:${largura}%` }))),
    h("div", { class: "linha-fonte-metrica", title: "Aderência" },
      ader ? h("span", { class: "linha-fonte-valor", text: ader.valor }) : h("span", { class: "linha-fonte-vazio", text: "—" }),
      h("span", { class: "metrica-rotulo", text: ader ? "aderência" : "" })),
    contagensFonte(f),
    rodapeCartao(f),
    h("div", { class: "linha-fonte-acoes" }, mae || !(f.depende_de || []).length ? (f.sincronizavel ? botaoSyncFonte(f) : null) : null),
    h("div", { class: "sync-cartao", "data-sync-fonte": f.id, hidden: true }));
  linha.addEventListener("click", (ev) => {
    if (ev.target.closest("a, button") || String(window.getSelection() || "")) return;
    location.hash = linkDetalheFonte(f.id);
  });
  return linha;
}

function linkDetalheFonte(id) {
  return `#/fontes/${encodeURIComponent(id)}`;
}

function resumoAderencia(f) {
  if (f.ponto_cego || f.aderencia_tipo !== "calculada") return null;
  return { valor: pct(f.aderencia), rotulo: "Aderência" };
}

function contagensFonte(f) {
  return h("div", { class: "contagens" },
    contagem(f.problemas_abertos, "problema aberto", "problemas abertos", `#/incidentes/problemas?origem=${encodeURIComponent(f.id)}`),
    h("span", { class: "separador", "aria-hidden": "true", text: "·" }),
    contagem(f.a_triar, "a triar", "a triar", `#/incidentes/triar?origem=${encodeURIComponent(f.id)}`),
    f.riscos_abertos > 0 ? h("span", { class: "separador", "aria-hidden": "true", text: "·" }) : null,
    f.riscos_abertos > 0 ? contagem(f.riscos_abertos, "risco aberto", "riscos abertos", "#/riscos") : null);
}

/* A última coleta numa linha (o erro inteiro fica no detalhe) e quantas lacunas e avisos o detalhe tem. */
function rodapeCartao(f) {
  const c = f.ultima_coleta;
  const quando = c ? haQuanto(c.finalizada_em || c.iniciada_em) : null;
  let texto = "Nunca coletado";
  let erro = false;
  if (c && c.status === "em_andamento") texto = "Coletando…";
  else if (c && c.status === "erro") { texto = `Erro na coleta há ${quando}`; erro = true; }
  else if (c && c.status === "sucesso") texto = f.exemplo ? `Exemplo gerado há ${quando}` : `Coletado há ${quando}`;
  const extras = [];
  if (f.lacunas && f.lacunas.length) extras.push(plural(f.lacunas.length, "lacuna", "lacunas"));
  if (f.avisos && f.avisos.length) extras.push(plural(f.avisos.length, "aviso", "avisos"));
  return h("div", { class: "rodape-cartao" },
    h("span", { class: erro ? "coleta erro-curto" : "coleta", text: texto, title: erro ? c.erro || null : null }),
    extras.length ? h("span", { class: "extras-cartao", text: extras.join(" · ") }) : null,
    h("span", { class: "abrir-detalhe", "aria-hidden": "true", text: "Detalhes →" }));
}

/* ---------- Gaveta de detalhe da fonte (#50) ---------- */

function abrirDetalheFonte() {
  const gaveta = $("detalhe-fonte");
  const id = estado.fonteAberta;
  const f = id && estado.resumo && (estado.resumo.fontes || []).find((x) => x.id === id);
  if (!f) {
    if (gaveta.open) gaveta.close();
    return;
  }
  $("gaveta-conteudo").replaceChildren(...conteudoDetalheFonte(f).filter(Boolean));
  renderizarSyncCartoes();
  if (!gaveta.open) {
    gaveta.showModal();
    $("gaveta-fechar").focus();
  }
}

function conteudoDetalheFonte(f) {
  const sem = corDoSemaforo(f);
  const completude = f.ponto_cego ? 0 : f.completude;
  const temFracao = !f.ponto_cego && typeof f.completude_numerador === "number" && typeof f.completude_denominador === "number";
  const largura = typeof completude === "number" ? Math.max(0, Math.min(1, completude)) * 100 : 0;
  $("gaveta-titulo").textContent = f.nome || f.id;
  return [
    f.ponto_cego ? h("div", { class: "rotulo-cego" }, h("span", { text: "Ponto cego · origem a descobrir" })) : null,
    f.exemplo
      ? h("div", { class: "rotulo-exemplo" }, h("span", { text: "Dados de exemplo · a fonte ainda não tem coleta real" }))
      : null,
    f.descricao ? h("p", { class: "descricao", text: f.descricao }) : null,
    h("div", { class: "cartao-semaforo" },
      h("span", { class: `selo-semaforo ${sem}`, text: SEMAFORO_TEXTO[sem] }),
      h("span", { class: "motivo-semaforo", text: f.semaforo_motivo || "" })),
    f.sincronizavel
      ? h("div", { class: "acoes-fonte gaveta-acoes" }, f.forcavel ? botaoForcarFonte(f) : null, botaoSyncFonte(f))
      : null,
    h("div", { class: "sync-cartao", "data-sync-fonte": f.id, hidden: true }),
    h("section", { class: "gaveta-secao" },
      h("div", { class: "secao-rotulo", text: "Completude" }),
      h("div", { class: "barra", role: "img", "aria-label": `Completude ${pct(completude)}` },
        h("i", { style: `width:${largura}%` })),
      h("div", { class: "barra-info" },
        h("strong", { text: pct(completude) }),
        h("span", { text: temFracao ? `${f.completude_numerador}/${f.completude_denominador}` : "" })),
      lacunas(f)),
    secaoAderencia(f),
    avisos(f) ? h("section", { class: "gaveta-secao" }, h("div", { class: "secao-rotulo", text: "Avisos" }), avisos(f)) : null,
    observacoes(f)
      ? h("section", { class: "gaveta-secao" }, h("div", { class: "secao-rotulo", text: "Observações" }), observacoes(f))
      : null,
    (f.depende_de || []).length ? secaoDependencias(f) : null,
    h("section", { class: "gaveta-secao" }, h("div", { class: "secao-rotulo", text: "Problemas e riscos" }), contagensFonte(f)),
    sparkline(f) ? h("section", { class: "gaveta-secao" }, h("div", { class: "secao-rotulo", text: "Histórico" }), sparkline(f)) : null,
    h("section", { class: "gaveta-secao" },
      h("div", { class: "secao-rotulo", text: "Última coleta" }), linhaColeta(f), linhaDuracaoTipica(f)),
    f.operacional
      ? h("a", { class: "link-coleta", href: `#/fontes/coletas/${encodeURIComponent(f.id)}`, text: "Itens e histórico na tela Coletas →" })
      : null,
  ];
}

/* #52: de onde vem o dado da fonte, com a última coleta de cada origem. */
function secaoDependencias(f) {
  return h("section", { class: "gaveta-secao" },
    h("div", { class: "secao-rotulo", text: "Depende de" }),
    h("ul", { class: "lista-dependencias" }, ...(f.depende_de || []).map((id) => {
      const o = fontePorId(id);
      if (!o) return null;
      const c = o.ultima_coleta;
      const situacao = !c ? "nunca coletada" : c.status === "erro" ? `erro na coleta há ${haQuanto(c.finalizada_em || c.iniciada_em)}`
        : `coletada há ${haQuanto(c.finalizada_em || c.iniciada_em)}`;
      return h("li", { class: c && c.status === "erro" ? "com-erro" : null },
        h("a", { href: linkDetalheFonte(o.id), text: o.nome || o.id }), ` · ${situacao}`);
    })));
}

/* Fechar a gaveta (botão, Esc ou clique fora) volta ao endereço da visão operacional, sem recarregar os dados. */
function ligarGaveta() {
  const gaveta = $("detalhe-fonte");
  $("gaveta-fechar").addEventListener("click", () => gaveta.close());
  gaveta.addEventListener("click", (ev) => { if (ev.target === gaveta) gaveta.close(); });
  gaveta.addEventListener("close", () => {
    const id = estado.fonteAberta;
    estado.fonteAberta = null;
    if (/^#\/fontes\/(?!coletas)./.test(location.hash)) history.replaceState(null, "", comFiltrosGlobais("#/fontes"));
    const card = id && document.querySelector(`[data-cartao-fonte="${CSS.escape(id)}"]`);
    if (card) card.focus({ preventScroll: true });
  });
}

function corDoSemaforo(f) {
  return SEMAFORO_TEXTO[f.semaforo] ? f.semaforo : "cinza";
}

/* ---------- Completude das fontes na visão executiva (#33, #40, #42 e #62) ----------
   Na saúde geral da plataforma da visão executiva (o resto dela fica em executiva.js), a completude média das fontes (`totais.por_completude`) e, numa linha, a de cada fonte, o quanto o Sentinela já enxerga dela, agrupada
   pelo tipo. A aderência e o semáforo ficam na visão operacional; o Monitoramento BACEN, na tela Conformidade (#57). */

/* [tipo, rótulo, dica] de cada grupo de fontes (#42), na ordem da tela. */
const GRUPOS_DE_FONTE = [
  ["publica", "Públicas", "Publicadas pelo Open Finance, sem login"],
  ["interna", "Do Dream Bank", "Dados do Dream Bank, com login no Service Desk e no QuickSight"],
];

function renderizarExecutiva() {
  const r = estado.resumo;
  if (!r) return;
  $("e-atualizado-em").textContent = r.gerado_em ? `Atualizado em ${formatarDataHora(r.gerado_em)}` : "Atualização desconhecida";
  renderizarPlacar(r.totais || {});
  const fontes = [...(r.fontes || [])].sort((a, b) => (a.ordem ?? 0) - (b.ordem ?? 0));
  $("e-grade").replaceChildren(...gruposOperacionais(fontes).map((g) =>
    h("div", { class: "grupo-fontes", role: "group", "aria-label": `${g.rotulo}: ${g.dica}`, style: `--n:${g.membros.length}` },
      h("div", { class: "grupo-fontes-rotulo", title: g.dica },
        h("span", { text: g.rotulo }), h("span", { class: "grupo-fontes-total", text: plural(g.membros.length, "fonte", "fontes") })),
      h("div", { class: "grupo-fontes-lista" }, ...g.membros.map(cartaoExecutivo)))));
}

/* O card Monitoramento BACEN, no fim da tela Conformidade (#57; antes, a manchete da visão executiva): numa matriz só, o veredito oficial dos meses fechados
   (#31) e, depois dele, a prévia do Sentinela nos meses não apurados ainda (#35). Sem resposta, a tela segue com o
   último carregado. */
async function carregarManual() {
  try {
    estado.manual = exigirOk(await requisitar("/api/manual"));
  } catch (e) {
    if (!estado.manual) estado.manual = { indisponivel: true };
  }
  protegido(renderizarManual);
}

const SITUACAO_VEREDITO = { C: ["conforme", "C"], NC: ["não conforme", "NC"] };

function mesDoVeredito(mes, curto = false) {
  return `${mes.slice(5, 7)}/${curto ? mes.slice(2, 4) : mes.slice(0, 4)}`;
}

/* #35: [texto, sigla, classe] de cada situação da prévia. */
const SITUACAO_PREVIA = {
  C: ["conforme até agora", "C", "c"],
  NC: ["não conforme", "NC", "nc"],
  atencao: ["atenção: conforme até agora, mas pode virar", "!", "atencao"],
  sem: ["sem prévia", "–", "sem"],
};

const NAO_APURADO = "não apurado ainda";

/* #40: o que o card deixa claro, pelo Manual de Monitoramento v3.0 (anexo da IN BCB 706), seções 3.2 a 3.4. */
const COMO_O_BACEN_MEDE = "É por estes itens do Manual de Monitoramento do Open Finance (IN BCB 706, de 29/01/2026) que o Banco Central mede o Dream Bank. A Estrutura de Governança apura cada item por mês como conforme ou não conforme, e todos têm o mesmo peso.";

const CONSEQUENCIAS_DO_MANUAL = [
  ["Mesmo peso", "Não há peso entre os itens: um não conforme em qualquer item conta igual. O que agrava é a repetição."],
  ["Não conformidade detectada", "Relatório de desconformidade em até 5 dias úteis depois da solicitação."],
  ["Reiteração", "Não conforme de novo em até 3 períodos de apuração depois da primeira (4 ciclos no 2.6.1, Jornada do Cliente): plano de adequação em até 10 dias úteis."],
  ["Reiteração depois do plano", "A Estrutura de Governança comunica o Banco Central."],
  ["Taxas de conversão (2.6.2)", "Abaixo de 60% da taxa mínima: avaliação específica da taxa em até 10 dias úteis."],
];

/* "a, b e c" */
function juntarCodigos(codigos) {
  return codigos.length > 1 ? `${codigos.slice(0, -1).join(", ")} e ${codigos[codigos.length - 1]}` : codigos.join("");
}

/* "dados até dd/mm, <base>" de uma célula da prévia. */
function fonteDaPrevia(celula) {
  return [celula.ate ? `dados até ${celula.ate.slice(8, 10)}/${celula.ate.slice(5, 7)}` : "", celula.base || ""]
    .filter(Boolean).join(", ");
}

/* O título é o último mês do veredito oficial; a linha de baixo resume a prévia do mês mais recente. */
function renderizarManual() {
  const m = estado.manual;
  const filhos = [h("div", { class: "secao-rotulo", text: "Monitoramento BACEN" })];
  if (!m || m.indisponivel || !(m.itens || []).length) {
    const texto = m && m.indisponivel
      ? "Monitoramento BACEN indisponível agora."
      : "Veredito ainda não lido: sincronize a fonte Veredito do Manual de Monitoramento.";
    filhos.push(h("p", { class: "placar-nota", text: texto }));
    $("e-manual").replaceChildren(...filhos);
    return;
  }
  const meses = m.meses || [];
  const mesesPrevia = (m.previa && m.previa.meses) || [];
  let titulo = "Veredito oficial ainda não lido";
  if (meses.length) {
    const ultimo = meses.length - 1;
    const avaliados = m.itens.filter((item) => item.meses[ultimo]);
    const conformes = avaliados.filter((item) => item.meses[ultimo] === "C").length;
    titulo = `${numero(conformes)} de ${plural(avaliados.length, "item conforme", "itens conformes")} em ${mesDoVeredito(meses[ultimo])}`;
  }
  filhos.push(
    h("p", { class: "placar-titulo", text: titulo }),
    h("p", { class: "manual-como-mede", text: COMO_O_BACEN_MEDE }),
    resumoDaPrevia(m.itens, mesesPrevia),
    h("div", { class: "manual-rolagem" },
      h("table", { class: "manual-tabela" },
        h("caption", { class: "so-leitor", text: "Veredito de cada item do Manual de Monitoramento por mês, com a prévia dos meses não apurados ainda" }),
        h("thead", null, h("tr", null,
          h("th", { scope: "col", class: "manual-item-cabecalho", text: "Item" }),
          ...meses.map((mes) => h("th", { scope: "col", class: "manual-mes", text: mesDoVeredito(mes, true) })),
          ...mesesPrevia.map((mes, n) => h("th", { scope: "col", class: `manual-mes previa-mes${n ? "" : " previa-inicio"}` },
            mesDoVeredito(mes, true),
            h("span", { class: "previa-estado", text: NAO_APURADO }))),
          h("th", { scope: "col", class: "manual-total", text: "Meses conformes" }),
          h("th", {
            scope: "col", class: "manual-riscos", text: "Riscos",
            title: "Riscos abertos sem aceite do item; o número leva aos riscos do item",
          }))),
        h("tbody", null, ...m.itens.map((item) => linhaDoManual(item, meses, mesesPrevia))))),
    legendaDoManual(m, mesesPrevia),
    h("div", { class: "manual-abrir" }, detalhesDoBacen(), detalhesDaPrevia(m.itens, mesesPrevia)));
  $("e-manual").replaceChildren(...filhos);
}

/* "Em 11/2026, não apurado ainda, a prévia do Sentinela dá 2 de 4 itens conformes até agora, 1 em atenção." */
function resumoDaPrevia(itens, mesesPrevia) {
  if (!mesesPrevia.length) return null;
  const n = mesesPrevia.length - 1;
  const situacoes = itens.map((item) => ((item.previa || [])[n] || {}).situacao || "sem");
  const comPrevia = situacoes.filter((situacao) => situacao !== "sem").length;
  const conformes = situacoes.filter((situacao) => situacao === "C").length;
  const atencao = situacoes.filter((situacao) => situacao === "atencao").length;
  const inicio = `Em ${mesDoVeredito(mesesPrevia[n])}, ${NAO_APURADO}`;
  const texto = comPrevia
    ? `${inicio}, a prévia do Sentinela dá ${numero(conformes)} de ${plural(comPrevia, "item conforme", "itens conformes")} até agora${atencao ? `, ${numero(atencao)} em atenção` : ""}. Não é o veredito oficial, que sai depois que o mês fecha.`
    : `${inicio}, e nenhum item tem prévia.`;
  return h("p", { class: "previa-aviso", text: texto });
}

/* #40: uma linha por item; o nome inteiro e o escopo ficam na dica. #13: o item leva ao porquê de cada mês. */
function celulaDoItem(item) {
  const dica = [`${item.codigo}${item.nome ? ` · ${item.nome}` : ""}`, item.escopo ? `Escopo: ${item.escopo}` : "",
    "Abrir o item: o porquê de cada mês"];
  return h("th", { scope: "row", class: "manual-item", title: dica.filter(Boolean).join("\n") },
    h("a", { class: "manual-link", href: `#/manual/${encodeURIComponent(item.codigo)}` },
      h("span", { class: "manual-codigo", text: item.codigo }),
      item.nome ? h("span", { class: "manual-nome", text: item.nome }) : null));
}

function linhaDoManual(item, meses, mesesPrevia) {
  return h("tr", null,
    celulaDoItem(item),
    ...item.meses.map((situacao, n) => {
      const [texto, sigla] = SITUACAO_VEREDITO[situacao] || ["sem avaliação", "–"];
      return h("td", {
        class: `veredito veredito-${situacao ? situacao.toLowerCase() : "sem"}`,
        title: `${item.codigo} em ${mesDoVeredito(meses[n])}: ${texto}`,
        text: sigla,
      });
    }),
    ...mesesPrevia.map((mes, n) => celulaDaPrevia(item, (item.previa || [])[n], mes, n === 0)),
    h("td", { class: "manual-total", text: item.avaliados ? `${numero(item.conformes)} de ${numero(item.avaliados)}` : "–" }),
    celulaDeRiscos(item));
}

/* #32: os riscos abertos sem aceite do item, com o link para a aba de riscos do item; o zero fica discreto. */
function celulaDeRiscos(item) {
  if (typeof item.riscos !== "number") return h("td", { class: "manual-riscos", text: "–" });
  const n = item.riscos;
  return h("td", { class: "manual-riscos" },
    h("a", {
      class: n > 0 ? "riscos-item com-riscos" : "riscos-item",
      href: `#/riscos?item=${encodeURIComponent(item.codigo)}`,
      title: n > 0 ? `${item.codigo}: ${plural(n, "risco aberto", "riscos abertos")} sem aceite` : `${item.codigo}: nenhum risco aberto sem aceite`,
      text: numero(n),
    }));
}

/* A célula da prévia é hachurada, para não passar por veredito; a conta fica na dica e no "Como foi calculada". */
function celulaDaPrevia(item, celula, mes, inicio) {
  const [texto, sigla, classe] = SITUACAO_PREVIA[celula ? celula.situacao : "sem"] || SITUACAO_PREVIA.sem;
  const quando = `${item.codigo} em ${mesDoVeredito(mes)}, ${NAO_APURADO}`;
  let dica = `${quando}: sem prévia`;
  if (celula && celula.situacao !== "sem") {
    const fonte = fonteDaPrevia(celula);
    dica = `${quando}. Prévia do Sentinela: ${texto}. ${celula.motivo}${fonte ? ` (${fonte})` : ""}`;
  } else if (celula) {
    dica = `${quando}: sem prévia. ${celula.motivo}`;
  }
  return h("td", { class: `veredito veredito-${classe} veredito-previa${inicio ? " previa-inicio" : ""}`, title: dica },
    h("span", { "aria-hidden": "true", text: sigla }),
    h("span", { class: "so-leitor", text: `prévia: ${texto}` }));
}

/* A conta de cada item no mês mais recente da prévia; os itens sem prévia vão juntos, pelo motivo. */
function detalhesDaPrevia(itens, mesesPrevia) {
  if (!mesesPrevia.length) return null;
  const n = mesesPrevia.length - 1;
  const linhas = [];
  const semPrevia = new Map();
  for (const item of itens) {
    const celula = (item.previa || [])[n];
    if (celula && celula.situacao !== "sem") {
      const [texto, sigla, classe] = SITUACAO_PREVIA[celula.situacao] || SITUACAO_PREVIA.sem;
      const fonte = fonteDaPrevia(celula);
      linhas.push(h("li", null,
        h("span", { class: `previa-sigla veredito-${classe}`, title: texto, text: sigla }),
        h("span", null,
          h("span", { class: "manual-codigo", text: item.codigo }),
          celula.motivo,
          fonte ? h("span", { class: "previa-fonte", text: fonte.charAt(0).toUpperCase() + fonte.slice(1) }) : null)));
    } else {
      const motivo = celula ? celula.motivo : "Sem cálculo neste mês";
      semPrevia.set(motivo, [...(semPrevia.get(motivo) || []), item.codigo]);
    }
  }
  for (const [motivo, codigos] of semPrevia) {
    linhas.push(h("li", null,
      h("span", { class: "previa-sigla veredito-sem", title: "sem prévia", text: "–" }),
      h("span", { text: `Sem prévia em ${juntarCodigos(codigos)}: ${motivo.charAt(0).toLowerCase()}${motivo.slice(1)}.` })));
  }
  return h("details", { class: "previa-detalhes" },
    h("summary", { text: `Como foi calculada a prévia de ${mesDoVeredito(mesesPrevia[n])}` }),
    h("ul", null, ...linhas));
}

/* #40: as regras de consequência do Manual, fechadas por padrão. */
function detalhesDoBacen() {
  return h("details", { class: "previa-detalhes" },
    h("summary", { text: "Como o BACEN nos mede" }),
    h("ul", null, ...CONSEQUENCIAS_DO_MANUAL.map(([quando, texto]) =>
      h("li", { class: "consequencia" }, h("strong", { text: `${quando}: ` }), texto))),
    h("p", { class: "placar-nota", text: "Manual de Monitoramento v3.0, anexo da IN BCB 706, seções 3.2 a 3.4." }));
}

/* #40: a legenda numa linha, com uma amostra de cada célula, e as datas da leitura e do cálculo. */
function legendaDoManual(m, mesesPrevia) {
  const amostra = (classe, sigla, texto) => h("span", { class: "manual-amostra" },
    h("span", { class: `veredito ${classe}`, "aria-hidden": "true", text: sigla }), texto);
  const datas = [m.lido_em ? `Veredito oficial pelo Painel Consolidador, lido em ${formatarDataHora(m.lido_em)}` : "Veredito oficial pelo Painel Consolidador"];
  if (mesesPrevia.length && m.previa.calculado_em) datas.push(`prévia calculada em ${formatarDataHora(m.previa.calculado_em)}`);
  return h("p", { class: "manual-legenda" },
    amostra("veredito-c", "C", "conforme"),
    amostra("veredito-nc", "NC", "não conforme"),
    amostra("veredito-sem", "–", "sem avaliação"),
    mesesPrevia.length ? amostra("veredito-atencao veredito-previa", "!", "hachurado: prévia do Sentinela; ! é atenção") : null,
    h("span", { class: "manual-datas", text: `${datas.join("; ")}.` }));
}

/* #42: a completude média das fontes medidas, com as parciais, os pontos cegos e as que ficam fora da conta. */
function renderizarPlacar(t) {
  const c = t.por_completude || {};
  const medidas = (c.completas || 0) + (c.parciais || 0) + (c.pontos_cegos || 0);
  const partes = [
    medidas ? `média de ${plural(medidas, "fonte medida", "fontes medidas")}` : "nenhuma fonte medida ainda",
    c.parciais ? plural(c.parciais, "parcial", "parciais") : "",
    c.pontos_cegos ? plural(c.pontos_cegos, "ponto cego", "pontos cegos") : "",
    c.sem_medicao ? `${numero(c.sem_medicao)} fora da conta (exemplo ou sem coleta)` : "",
  ].filter(Boolean);
  $("e-placar").replaceChildren(
    h("div", { class: "fontes-titulo" },
      h("span", { class: "secao-rotulo", text: "Completude das fontes" }),
      h("strong", { class: "fontes-media", text: typeof c.media === "number" ? pct(c.media) : "—" }),
      h("span", { class: "fontes-partes", text: partes.join(" · ") })),
    h("p", { class: "placar-nota", text: "O quanto o Sentinela já enxerga de cada fonte. A conformidade do Dream Bank, com o Monitoramento BACEN, está na tela Conformidade." }));
}

/* [classe, situação curta, situação inteira] da completude de uma fonte. */
function situacaoDaCompletude(f) {
  if (f.ponto_cego) return ["cego", "Ponto cego", "Ponto cego: origem a descobrir"];
  if (f.exemplo) return ["fora", "Exemplo", "Dados de exemplo: sem coleta real ainda"];
  if (typeof f.completude !== "number") return ["fora", "Sem coleta", "Sem coleta ainda"];
  if (f.completude >= 1) return ["completa", "Completa", "Completa"];
  return ["parcial", "Parcial", (f.lacunas || [])[0] || "Parcial"];
}

function cartaoExecutivo(f) {
  const nome = f.nome || f.id;
  const [classe, curta, situacao] = situacaoDaCompletude(f);
  const valor = classe === "fora" ? null : (f.ponto_cego ? 0 : f.completude);
  const texto = typeof valor === "number" ? pct(valor) : "—";
  const lacunas = f.lacunas || [];
  const dica = classe === "parcial" && lacunas.length
    ? [nome, "Falta para 100%:", ...lacunas.map((lacuna) => `• ${lacuna}`)].join("\n")
    : `${nome}\n${situacao}`;
  const largura = typeof valor === "number" ? Math.max(0, Math.min(1, valor)) * 100 : 0;
  return h("a", {
    class: `ladrilho completude-${classe}`,
    href: `#/fontes/${encodeURIComponent(f.id)}`,
    title: dica,
    "aria-label": `${nome}: completude ${texto}. ${situacao}`,
  },
    h("span", { class: "ladrilho-nome", text: nome }),
    h("span", { class: "ladrilho-pct", "aria-hidden": "true", text: texto }),
    h("span", { class: "ladrilho-barra", "aria-hidden": "true" }, h("i", { style: `width:${largura.toFixed(1)}%` })),
    h("span", { class: "ladrilho-situacao", "aria-hidden": "true", text: curta }));
}

/* ---------- Pendências ---------- */

/* Sem pendência aberta, o quadro some. */
function renderizarPendencias(lista) {
  $("painel-pendencias").hidden = !lista.length;
  $("pendencias").replaceChildren(...lista.map((p) =>
    h("li", null,
      h("div", { class: "titulo", text: p.titulo || p.codigo }),
      p.descricao ? h("div", { class: "descricao", text: p.descricao }) : null,
      p.issue ? h("div", { class: "ref", text: `Referência: ${p.issue}` }) : null)));
}

/* ---------- Sincronização ---------- */

function barraProgresso({ feito, total, tipo, rotulo }) {
  const determinada = typeof total === "number" && total > 0 && typeof feito === "number";
  const classes = ["sync-barra", tipo, determinada ? null : "indeterminada"].filter(Boolean).join(" ");
  const attrs = { class: classes, role: "progressbar", "aria-label": rotulo };
  let preenchido = null;
  if (determinada) {
    const atual = Math.max(0, Math.min(feito, total));
    Object.assign(attrs, { "aria-valuemin": 0, "aria-valuemax": total, "aria-valuenow": atual });
    preenchido = { style: `width:${((atual / total) * 100).toFixed(1)}%` };
  }
  return h("div", attrs, h("i", preenchido));
}

function linhaSync(icone, etapa, contagem, classe) {
  return h("div", { class: "sync-linha" },
    h("span", { class: `sync-etapa ${classe}`, text: `${icone} ${etapa}` }),
    contagem ? h("span", { class: "sync-contagem", text: contagem }) : null);
}

function conteudoSyncCartao(x) {
  const rotulo = `Sincronização de ${x.nome || x.fonte_id}`;
  switch (x.status) {
    case "em_andamento": {
      const temTotal = typeof x.total === "number" && x.total > 0;
      let contagem = "";
      if (temTotal) contagem = `${numero(x.feito ?? 0)} de ${numero(x.total)}`;
      else if (typeof x.feito === "number" && x.feito > 0) contagem = numero(x.feito);
      return [
        linhaSync("↻", x.etapa || "Iniciando…", contagem, "em_andamento"),
        barraProgresso({ feito: x.feito, total: x.total, rotulo }),
      ];
    }
    case "sucesso": {
      const tempo = duracao(x.duracao_s);
      return [
        linhaSync("✓", tempo ? `Sincronizada em ${tempo}` : "Sincronizada",
          `${plural(x.itens_novos ?? 0, "novo", "novos")} · ${plural(x.itens_alterados ?? 0, "alterado", "alterados")}`,
          "sucesso"),
        barraProgresso({ feito: 1, total: 1, tipo: "sucesso", rotulo }),
      ];
    }
    case "erro":
      return [
        linhaSync("✕", "Erro na sincronização", duracao(x.duracao_s), "erro"),
        h("p", { class: "sync-erro", text: x.erro || "Erro sem detalhe" }),
      ];
    default:
      return [
        linhaSync("○", "Na fila", "", "pendente"),
        barraProgresso({ feito: 0, total: 1, rotulo }),
      ];
  }
}

function renderizarSyncCartoes() {
  const fontes = (estado.execucao && estado.execucao.fontes) || [];
  for (const el of document.querySelectorAll("[data-sync-fonte]")) {
    const x = fontes.find((f) => f.fonte_id === el.dataset.syncFonte);
    el.hidden = !x;
    el.replaceChildren(...(x ? conteudoSyncCartao(x) : []));
  }
}

function resumoSync(exec) {
  if (exec.erro) return `Sincronização interrompida: ${exec.erro}`;
  const total = exec.total_fontes ?? 0;
  const erros = exec.fontes_com_erro ?? 0;
  return `${plural(total, "fonte sincronizada", "fontes sincronizadas")}, ${numero(erros)} com erro`;
}

function renderizarPainelSync() {
  const exec = estado.execucao;
  const painel = $("painel-sync");
  if (!exec) {
    painel.hidden = true;
    return;
  }
  painel.hidden = false;
  const andamento = exec.status === "em_andamento";
  $("btn-fechar-sync").hidden = andamento;
  const total = exec.total_fontes ?? 0;
  const feitas = exec.fontes_concluidas ?? 0;
  const consolidando = andamento && total > 0 && feitas >= total;
  const itemForcado = exec.item_forcado_nome || exec.item_forcado;
  const prefixo = (exec.origem === "externa" ? "Iniciada fora da tela · " : "")
    + (itemForcado ? `Só ${itemForcado} · ` : "");
  $("sync-resumo").textContent = andamento
    ? `${prefixo}${exec.etapa || "Sincronizando"} · ${numero(feitas)} de ${plural(total, "fonte", "fontes")}`
    : `${prefixo}${resumoSync(exec)}`;
  let tipo = null;
  if (!andamento) tipo = exec.erro || exec.fontes_com_erro ? "erro" : "sucesso";
  $("sync-barra-geral").replaceChildren(barraProgresso({
    feito: consolidando ? null : feitas,
    total: consolidando ? null : total,
    tipo,
    rotulo: "Andamento geral da sincronização",
  }));
}

function atualizarBotao() {
  const btn = $("btn-sync");
  const andamento = !!estado.execucao && estado.execucao.status === "em_andamento";
  btn.disabled = andamento;
  btn.textContent = andamento ? "Sincronizando…" : "Sincronizar tudo";
  for (const botao of document.querySelectorAll("[data-sync-botao]")) atualizarBotaoFonte(botao);
}

function aplicarExecucao(exec) {
  clearTimeout(estado.temporizadorFechar);
  estado.execucao = exec;
  atualizarBotao();
  protegido(renderizarPainelSync);
  protegido(renderizarSyncCartoes);
  acompanharSyncColetas(exec);
}

function acompanhar() {
  if (estado.acompanhando) return;
  estado.acompanhando = true;
  agendar(INTERVALO_SYNC_MS);
}

function agendar(ms) {
  clearTimeout(estado.temporizador);
  estado.temporizador = setTimeout(consultarSync, ms);
}

async function consultarSync() {
  let corpo;
  try {
    corpo = exigirOk(await requisitar("/api/sync"));
  } catch (e) {
    mostrarErro(e, " Nova tentativa em instantes.");
    agendar(INTERVALO_RETENTATIVA_MS);
    return;
  }
  limparAviso();
  const exec = corpo.execucao;
  aplicarExecucao(exec);
  if (exec && exec.status === "em_andamento") {
    agendar(INTERVALO_SYNC_MS);
    return;
  }
  estado.acompanhando = false;
  if (!exec) return;
  if (!exec.erro && !exec.fontes_com_erro) fecharSyncDepois(exec);
  await carregarResumo();
  if (estado.tela === "riscosProblemas") carregarAba();
  else if (estado.tela === "detalhe") carregarDetalhe();
  else if (estado.tela === "detalheRisco") carregarDetalheRisco();
}

/* Terminada sem erro, a sincronização sai da tela sozinha: o painel geral e o andamento de cada card.
   Com erro, fica até a pessoa fechar, para dar tempo de ler o motivo. */
function fecharSyncDepois(exec) {
  clearTimeout(estado.temporizadorFechar);
  estado.temporizadorFechar = setTimeout(() => {
    if (estado.execucao === exec) aplicarExecucao(null);
  }, ESPERA_FECHAR_SYNC_MS);
}

/* Sem `fonteId`, sincroniza todas as fontes; com ele, só a fonte do card. */
async function iniciarSync(fonteId, { forcar = false } = {}) {
  const btn = $("btn-sync");
  btn.disabled = true;
  btn.textContent = "Sincronizando…";
  for (const botao of document.querySelectorAll("[data-sync-botao]")) botao.disabled = true;
  limparAviso();
  let url = fonteId ? `/api/sync?fonte=${encodeURIComponent(fonteId)}` : "/api/sync";
  if (fonteId && forcar) url += "&forcar=true";
  let r;
  try {
    r = await requisitar(url, { method: "POST" });
    if (r.status !== 409 && !(r.status === 202 && r.corpo && r.corpo.execucao)) throw erroHttp(r);
  } catch (e) {
    mostrarErro(e);
    atualizarBotao();
    return;
  }
  if (r.status === 409) {
    mostrarAviso((r.corpo && r.corpo.detail) || "Já existe uma sincronização em andamento.", { tipo: "info" });
  } else {
    aplicarExecucao(r.corpo.execucao);
  }
  acompanhar();
}

/* Na carga da página, ao voltar para ela e, sem acompanhar, a cada INTERVALO_SYNC_OCIOSO_MS: assim a tela
   também mostra a sincronização da linha de comando ou de um script (#46). A conferência periódica é silenciosa. */
async function retomarSync({ silencioso = false } = {}) {
  let corpo;
  try {
    corpo = exigirOk(await requisitar("/api/sync"));
  } catch (e) {
    if (!silencioso) mostrarErro(e);
    return;
  }
  const exec = corpo.execucao;
  if (exec && exec.status === "em_andamento") {
    aplicarExecucao(exec);
    acompanhar();
  }
}

/* ---------- Item do Manual de Monitoramento (#13) ----------
   "#/manual/<item>": por mês, do mais recente, o veredito oficial, a situação no painel de desconformidades com o
   porquê e a prévia do Sentinela, e os links para os riscos e os problemas abertos do item. */

const telaItemManual = { codigo: null, consulta: 0, dados: null };

function abrirItemManual(codigo) {
  if (telaItemManual.codigo !== codigo) {
    telaItemManual.dados = null;
    $("im-conteudo").replaceChildren(h("p", { class: "vazio", text: "Carregando…" }));
  }
  telaItemManual.codigo = codigo;
  carregarItemManual();
}

async function carregarItemManual() {
  const codigo = telaItemManual.codigo;
  const consulta = ++telaItemManual.consulta;
  let r;
  try {
    r = await requisitar(`/api/manual/${encodeURIComponent(codigo)}`);
    if (r.status !== 404) exigirOk(r);
  } catch (e) {
    if (consulta !== telaItemManual.consulta) return;
    mostrarErro(e);
    if (!telaItemManual.dados) $("im-conteudo").replaceChildren(h("p", { class: "vazio", text: "Não foi possível carregar o item." }));
    return;
  }
  if (consulta !== telaItemManual.consulta) return;
  if (r.status === 404) {
    telaItemManual.dados = null;
    $("im-conteudo").replaceChildren(h("p", { class: "vazio", text: (r.corpo && r.corpo.detail) || "O item não existe." }));
    return;
  }
  telaItemManual.dados = r.corpo;
  limparAviso();
  protegido(renderizarItemManual);
}

function renderizarItemManual() {
  const d = telaItemManual.dados;
  if (!d) return;
  const codigo = encodeURIComponent(d.codigo);
  const hoje = d.situacao_atual ? SITUACAO_VEREDITO[d.situacao_atual][0] : "sem situação no painel";
  const cor = { NC: " gravidade-nc", C: " status-resolvido" }[d.situacao_atual] || "";
  const topo = h("section", { class: `painel detalhe-topo${cor}` },
    h("h1", { text: `${d.codigo}${d.nome ? ` · ${d.nome}` : ""}` }),
    h("dl", { class: "ficha" },
      h("div", null, h("dt", { text: "Escopo" }), h("dd", { text: d.escopo || "—" })),
      h("div", null, h("dt", { text: "Situação hoje" }), h("dd", { text: hoje }))),
    h("p", { class: "item-manual-links" },
      h("a", { href: `#/riscos?item=${codigo}`, text: plural(d.riscos || 0, "risco aberto", "riscos abertos") }),
      " · ",
      h("a", { href: `#/incidentes/problemas?item=${codigo}`, text: plural(d.problemas || 0, "problema aberto", "problemas abertos") })));
  const meses = d.meses || [];
  const tabela = meses.length
    ? h("div", { class: "manual-rolagem" },
      h("table", { class: "tabela item-manual-tabela" },
        h("caption", { class: "so-leitor", text: `${d.codigo}: veredito oficial, situação no painel de desconformidades e o porquê de cada mês` }),
        h("thead", null, h("tr", null,
          ...["Mês", "Veredito oficial", "Painel", "O porquê"].map((texto) => h("th", { scope: "col", text: texto })))),
        h("tbody", null, ...meses.map(linhaDoMesDoItem))))
    : h("p", { class: "vazio", text: "Nenhum mês lido ainda para este item." });
  $("im-conteudo").replaceChildren(topo,
    secaoConsequencia(d.consequencia),
    h("section", { class: "painel", "aria-labelledby": "im-titulo-meses" },
      h("h2", { id: "im-titulo-meses", text: "Mês a mês" }),
      tabela,
      notaDoPainel(d.painel)));
}

function siglaDoVeredito(situacao, quando) {
  const [texto, sigla] = SITUACAO_VEREDITO[situacao] || ["sem avaliação", "–"];
  return h("span", {
    class: `veredito veredito-${situacao ? situacao.toLowerCase() : "sem"} item-manual-sigla`,
    title: `${quando}: ${texto}`,
    text: sigla,
  });
}

/* O porquê do mês: os motivos do painel (o ponto vermelho é o que deixou o mês não conforme) e a prévia. */
function linhaDoMesDoItem(m) {
  const mes = mesDoVeredito(m.mes);
  const itens = (m.motivos || []).map((motivo) =>
    h("li", { class: `motivo motivo-${motivo.situacao ? motivo.situacao.toLowerCase() : "info"}`, text: motivo.texto }));
  if (m.previa) {
    const [texto] = SITUACAO_PREVIA[m.previa.situacao] || SITUACAO_PREVIA.sem;
    itens.push(h("li", { class: "motivo motivo-previa", text: `Prévia do Sentinela, ${texto}: ${m.previa.motivo}` }));
  }
  return h("tr", null,
    h("th", { scope: "row", text: mes }),
    h("td", null, m.veredito || !m.previa
      ? siglaDoVeredito(m.veredito, `Veredito oficial de ${mes}`)
      : h("span", { class: "item-manual-nota", text: NAO_APURADO })),
    h("td", null, siglaDoVeredito(m.painel, `Painel de desconformidades em ${mes}`)),
    h("td", null, itens.length ? h("ul", { class: "motivos" }, ...itens) : h("span", { class: "item-manual-nota", text: "—" })));
}

function notaDoPainel(painel) {
  if (!painel) {
    return h("p", { class: "item-manual-nota", text: "O painel de desconformidades não detalha este item: fica o veredito oficial, mês a mês." });
  }
  const partes = [`O porquê vem da aba "${painel.aba}" do painel "${painel.dashboard}" do QuickSight`];
  if (painel.exportado_em) partes.push(`exportada em ${formatarDataHora(painel.exportado_em)}`);
  if (painel.erro) partes.push(`a última leitura falhou (${painel.erro}) e ficaram os meses da anterior`);
  return h("p", { class: "item-manual-nota", text: `${partes.join(", ")}.` });
}

/* #43: o degrau da consequência do item, pela tabela de ações do cronograma dos planos de adequação. A régua mostra
   o degrau atual; a tabela, os planos do item com as entregas por prazo (o ponto vermelho é o prazo com atraso). */
const DEGRAUS_CONSEQUENCIA = [
  ["relatorio", "Relatório de desconformidade", "Não conforme no último veredito oficial, sem plano de adequação em andamento."],
  ["plano", "Plano de adequação", "Plano de adequação em andamento no cronograma do painel."],
  ["reiteracao", "Reiteração no plano", "Plano em andamento com ocorrência reiterada marcada ou na categoria de plano atrasado."],
];
const NOTA_DO_MANUAL = "Pelo Manual de Monitoramento (seções 3.2 a 3.4), a não conformidade pede o relatório de desconformidade; repetida, vira reiteração e pede o plano de adequação; reiterada depois do fim do plano, vai ao Banco Central.";

function secaoConsequencia(c) {
  if (!c) return null;
  const regua = h("ol", { class: "degraus", "aria-label": "Degraus da consequência" },
    ...DEGRAUS_CONSEQUENCIA.map(([chave, nome, dica], n) => h("li", {
      class: `degrau${chave === c.degrau ? " degrau-atual" : ""}`, title: dica, "aria-current": chave === c.degrau ? "step" : null,
    }, h("span", { class: "degrau-numero", text: String(n + 1) }), nome)));
  const planos = c.planos || [];
  const tabela = planos.length
    ? h("div", { class: "manual-rolagem" },
      h("table", { class: "tabela item-manual-tabela planos-tabela" },
        h("caption", { class: "so-leitor", text: "Planos de adequação do item, com as entregas do cronograma por prazo" }),
        h("thead", null, h("tr", null,
          ...["Chamado", "Plano", "Entregas do item", "Prazos"].map((texto) => h("th", { scope: "col", text: texto })))),
        h("tbody", null, ...planos.map(linhaDoPlano))))
    : null;
  return h("section", { class: "painel", "aria-labelledby": "im-titulo-consequencia" },
    h("h2", { id: "im-titulo-consequencia", text: "Consequência" }),
    regua,
    h("p", { class: `degrau-frase degrau-frase-${c.degrau}`, text: fraseDoDegrau(c) }),
    tabela,
    h("p", { class: "item-manual-nota", text: notaDoCronograma(c.leitura) }),
    h("p", { class: "item-manual-nota", text: NOTA_DO_MANUAL }));
}

function contasDasEntregas(e) {
  const partes = [[e.concluidas, "concluída", "concluídas"], [e.atrasadas, "atrasada", "atrasadas"],
    [e.pendentes, "pendente", "pendentes"], [e.canceladas, "cancelada", "canceladas"]]
    .filter(([n]) => n).map(([n, sing, pl]) => plural(n, sing, pl));
  const declaracao = e.com_declaracao ? ` (${plural(e.com_declaracao, "com declaração", "com declaração")})` : "";
  return `${plural(e.total, "entrega", "entregas")}${partes.length ? `: ${partes.join(", ")}` : ""}${declaracao}`;
}

function fraseDoDegrau(c) {
  const ativos = (c.planos || []).filter((p) => p.em_andamento);
  const total = ativos.reduce((soma, p) => soma + p.entregas.total, 0);
  const concluidas = ativos.reduce((soma, p) => soma + p.entregas.concluidas, 0);
  const atrasadas = ativos.reduce((soma, p) => soma + p.entregas.atrasadas, 0);
  const desde = ativos.map((p) => p.atrasada_desde).filter(Boolean).sort()[0];
  const entregas = `${concluidas} de ${plural(total, "entrega concluída", "entregas concluídas")}`
    + (atrasadas ? `, ${plural(atrasadas, "atrasada", "atrasadas")} desde ${formatarDia(desde)}` : ", nenhuma atrasada");
  if (c.degrau === "reiteracao") {
    const p = ativos.find((x) => x.reiterado);
    const marca = p.ocorrencia_reiterada ? `com a ocorrência reiterada "${p.ocorrencia_reiterada}"` : `na categoria "${p.categoria}"`;
    return `Reiteração no plano de adequação: o chamado ${p.chamado} está ${marca}. ${entregas}.`;
  }
  if (c.degrau === "plano") {
    return `${plural(ativos.length, "plano de adequação em andamento", "planos de adequação em andamento")}: ${entregas}.`;
  }
  const veredito = c.veredito ? `${c.veredito.situacao === "NC" ? "Não conforme" : "Conforme"} no veredito de ${mesDoVeredito(c.veredito.mes)}` : "Sem veredito oficial";
  if (c.degrau === "relatorio") return `${veredito}: pede o relatório de desconformidade. Nenhum plano de adequação em andamento.`;
  return `${veredito}, sem plano de adequação em andamento.`;
}

function linhaDoPlano(p) {
  const situacao = p.em_andamento ? "em andamento" : `encerrado em ${formatarDia(p.encerrado_em)}`;
  const nota = (texto) => h("span", { class: "item-manual-nota bloco", text: texto });
  const prazos = (p.prazos || []).map((x) => {
    const partes = [[x.atrasadas, "atrasada", "atrasadas"], [x.pendentes, "pendente", "pendentes"],
      [x.concluidas, "concluída", "concluídas"], [x.canceladas, "cancelada", "canceladas"]]
      .filter(([n]) => n).map(([n, sing, pl]) => plural(n, sing, pl));
    const classe = x.atrasadas ? "nc" : x.pendentes ? "info" : "c";
    return h("li", { class: `motivo motivo-${classe}`, text: `${x.prazo ? formatarDia(x.prazo) : "sem prazo"}: ${partes.join(", ")}` });
  });
  return h("tr", null,
    h("th", { scope: "row" },
      p.em_andamento ? h("a", { href: `#/incidentes/lista?texto=${encodeURIComponent(p.chamado)}`, text: p.chamado }) : p.chamado,
      nota(p.categoria || "Plano de adequação"),
      nota(situacao),
      p.em_andamento && !p.no_service_desk ? nota("sem o chamado no Service Desk") : null),
    h("td", null,
      h("span", { class: "bloco", text: p.situacao_plano ? `Plano ${p.situacao_plano.toLowerCase()}` : "Situação do plano não informada" }),
      nota(`solicitado em ${formatarDia(p.solicitado_em)}`),
      p.prazo_sla ? nota(`prazo do chamado ${formatarDia(p.prazo_sla)}${p.sla ? ` (${p.sla})` : ""}`) : null,
      p.ocorrencia_reiterada ? h("span", { class: "bloco motivo-nc", text: `Ocorrência reiterada: ${p.ocorrencia_reiterada}` }) : null),
    h("td", null,
      h("span", { class: "bloco", text: contasDasEntregas(p.entregas) }),
      p.atrasada_desde ? nota(`atrasada desde ${formatarDia(p.atrasada_desde)}`) : null,
      p.proximo_prazo ? nota(`próximo prazo ${formatarDia(p.proximo_prazo)}`) : null),
    h("td", null, prazos.length ? h("ul", { class: "motivos" }, ...prazos) : nota("—")));
}

function notaDoCronograma(leitura) {
  if (!leitura) return "O cronograma dos planos de adequação ainda não foi lido: o degrau vem só do veredito oficial.";
  const partes = [`Os planos vêm da tabela de ações da aba "${leitura.aba}" do painel "${leitura.dashboard}" do QuickSight`];
  if (leitura.exportado_em) partes.push(`exportada em ${formatarDataHora(leitura.exportado_em)}`);
  if (leitura.erro) partes.push(`a última leitura falhou (${leitura.erro}) e ficaram os planos da anterior`);
  return `${partes.join(", ")}.`;
}

/* ---------- Telas ----------
   Rotas pelo hash (#56: o portal, com o menu lateral e as rotas antigas redirecionadas por portal.js):
   - "#/": a visão executiva;
   - "#/conformidade": o item Conformidade (#57), com o Monitoramento BACEN; "#/manual/<item>": um item dele;
   - "#/qualidade": o item Qualidade do dado (#58);
   - "#/incidentes": o item Incidentes, com a aba Visão (#59, a padrão, em incidentes.js) e as abas
     "#/incidentes/problemas", "#/incidentes/lista" e "#/incidentes/triar", e o detalhe "#/incidentes/problemas/<id>";
   - "#/riscos": o item Riscos e planos, e o detalhe "#/riscos/<id>";
   - "#/agenda": o item Agenda regulatória (#60);
   - "#/dominios[/<id>]": o item Cobertura (#55), com as rotas do domínio ou do produto numa gaveta;
   - "#/fontes[/<fonte>]": o item Fontes, aba Visão operacional, com a gaveta da fonte; "#/fontes/coletas[/<fonte>]" a
     aba Coletas e "#/fontes/coletas/<fonte>/<item>" um item dela.
   Os filtros vêm depois do "?", os da tela junto com os globais. As abas e os detalhes de riscos e incidentes ficam
   em problemas.js; a tela Coletas, em coletas.js; Cobertura, em dominios.js; Conformidade, em conformidade.js; Qualidade do dado, em qualidade.js; a aba Visão de Incidentes, em incidentes.js; a Agenda regulatória, em agenda.js; o Painel do domínio (#63), em painel.js; a visão executiva nova (#62), em executiva.js, com a completude das fontes aqui; o menu e os
   filtros globais, em portal.js. `filtros` lista os filtros globais que a tela respeita. */

const TELAS = {
  executiva: { elemento: "tela-executiva", menu: "executiva", titulo: "Visão executiva", filtros: ["periodo", "dominio"] },
  conformidade: { elemento: "tela-conformidade", menu: "conformidade", titulo: "Conformidade", filtros: ["periodo", "dominio"] },
  qualidade: { elemento: "tela-qualidade", menu: "qualidade", titulo: "Qualidade do dado", filtros: ["periodo", "dominio"] },
  visaoIncidentes: { elemento: "tela-incidentes", menu: "incidentes", titulo: "Incidentes", filtros: ["periodo", "dominio", "bu", "squad"] },
  agenda: { elemento: "tela-agenda", menu: "agenda", titulo: "Agenda regulatória", filtros: ["periodo", "dominio"] },
  painelDominio: { elemento: "tela-painel-dominio", menu: "painel", titulo: "Painel do domínio", filtros: ["periodo", "dominio", "bu", "squad"] },
  operacional: { elemento: "tela-operacional", menu: "fontes", titulo: "Fontes · Visão operacional", filtros: [] },
  riscosProblemas: { elemento: "tela-problemas", menu: "incidentes", titulo: "Incidentes", filtros: [] },
  detalhe: { elemento: "tela-detalhe", menu: "incidentes", titulo: "Incidentes", filtros: [] },
  detalheRisco: { elemento: "tela-risco", menu: "riscos", titulo: "Riscos e planos", filtros: [] },
  coletas: { elemento: "tela-coletas", menu: "fontes", titulo: "Fontes · Coletas", filtros: [] },
  itemColeta: { elemento: "tela-item-coleta", menu: "fontes", titulo: "Fontes · Coletas", filtros: [] },
  itemManual: { elemento: "tela-item-manual", menu: "conformidade", titulo: "Conformidade", filtros: [] },
  dominios: { elemento: "tela-dominios", menu: "dominios", titulo: "Cobertura", filtros: ["dominio"] },
};

/* O caminho de cada aba de riscos e incidentes (problemas.js monta os endereços com ele). */
const CAMINHO_ABA = {
  riscos: "/riscos", problemas: "/incidentes/problemas", incidentes: "/incidentes/lista", triar: "/incidentes/triar",
};
const ABA_DO_CAMINHO = { problemas: "problemas", lista: "incidentes", triar: "triar" };

/* O link antigo "#/problemas?nivel=..." (de antes da #32) cai na aba certa: o risco vai para Riscos, sem os outros
   filtros (a aba não filtra por fonte), e o resto vai para Problemas, sem o nível. */
function rotaDoNivel(params) {
  const nivel = params.get("nivel");
  params.delete("nivel");
  if (nivel === "risco") return { aba: "riscos", params: new URLSearchParams() };
  return { aba: "problemas", params };
}

function decodificar(texto) {
  return texto ? decodeURIComponent(texto) : null;
}

function lerRota() {
  const bruto = location.hash.replace(/^#/, "");
  const destino = rotaRedirecionada(bruto);
  const [caminho, consulta = ""] = (destino || bruto).split("?");
  const rota = lerCaminho(caminho, consulta);
  if (destino && !rota.substituir) rota.substituir = `#${destino}`;
  return rota;
}

function lerCaminho(caminho, consulta) {
  const detalhe = /^\/incidentes\/problemas\/(\d+)$/.exec(caminho);
  if (detalhe) return { tela: "detalhe", id: Number(detalhe[1]) };
  const risco = /^\/riscos\/(\d+)$/.exec(caminho);
  if (risco) return { tela: "detalheRisco", id: Number(risco[1]) };
  const params = new URLSearchParams(consulta);
  if (caminho === "/riscos") return { tela: "riscosProblemas", aba: "riscos", params };
  if (caminho === "/incidentes" && !params.has("nivel")) return { tela: "visaoIncidentes" };
  const aba = /^\/incidentes(?:\/(problemas|lista|triar))?$/.exec(caminho);
  if (aba) {
    const nome = ABA_DO_CAMINHO[aba[1] || "problemas"];
    if (nome === "problemas" && params.has("nivel")) {
      const destino = rotaDoNivel(params);
      const texto = destino.params.toString();
      return { tela: "riscosProblemas", ...destino, substituir: `#${CAMINHO_ABA[destino.aba]}${texto ? `?${texto}` : ""}` };
    }
    return { tela: "riscosProblemas", aba: nome, params };
  }
  if (caminho === "/conformidade") return { tela: "conformidade" };
  if (caminho === "/qualidade") return { tela: "qualidade" };
  if (caminho === "/agenda") return { tela: "agenda" };
  if (caminho === "/dominio") return { tela: "painelDominio" };
  try {
    const itemManual = /^\/manual\/([^/]+)$/.exec(caminho);
    if (itemManual) return { tela: "itemManual", codigo: decodificar(itemManual[1]) };
    const coleta = /^\/fontes\/coletas(?:\/([^/]+)(?:\/([^/]+))?)?$/.exec(caminho);
    if (coleta) {
      const [fonte, id] = [decodificar(coleta[1]), decodificar(coleta[2])];
      return id ? { tela: "itemColeta", fonte, id } : { tela: "coletas", fonte };
    }
    const fontes = /^\/fontes(?:\/([^/]+))?$/.exec(caminho);
    if (fontes) return { tela: "operacional", fonte: decodificar(fontes[1]) };
    const dominio = /^\/dominios(?:\/([^/]+))?$/.exec(caminho);
    if (dominio) return { tela: "dominios", dominio: decodificar(dominio[1]) };
  } catch (e) {
    return { tela: "executiva" }; // endereço malformado
  }
  return { tela: "executiva" };
}

/* O item do menu da tela: as abas de riscos e incidentes moram em itens diferentes. */
function menuDaRota(rota) {
  if (rota.tela === "riscosProblemas") return rota.aba === "riscos" ? "riscos" : "incidentes";
  return TELAS[rota.tela].menu;
}

function aplicarRota() {
  const rota = lerRota();
  if (rota.substituir) history.replaceState(null, "", rota.substituir);
  const anterior = estado.tela;
  if (anterior === "riscosProblemas" && rota.tela !== "riscosProblemas") guardarRolagemLista();
  estado.tela = rota.tela;
  estado.fonteAberta = rota.tela === "operacional" ? rota.fonte : null;
  if (!estado.fonteAberta && $("detalhe-fonte").open) $("detalhe-fonte").close();
  if (rota.tela !== "dominios" && $("gaveta-dominio").open) $("gaveta-dominio").close();
  for (const [nome, tela] of Object.entries(TELAS)) $(tela.elemento).hidden = nome !== rota.tela;
  const menu = menuDaRota(rota);
  for (const link of document.querySelectorAll("[data-menu]")) {
    const ativo = link.dataset.menu === menu;
    link.classList.toggle("ativo", ativo);
    if (ativo) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.title = `Sentinela OPF · ${TELAS[rota.tela].titulo}`;
  mostrarFiltrosGlobais();
  const rolarAoTopo = ["detalhe", "detalheRisco", "itemColeta", "itemManual"].includes(rota.tela);
  if (anterior !== rota.tela || rolarAoTopo) window.scrollTo(0, 0);
  recarregarTela(rota);
}

/* Busca de novo os dados da tela atual. O resumo vem sempre: as abas usam os nomes das fontes. */
function recarregarTela(rota = lerRota()) {
  carregarResumo();
  if (rota.tela === "riscosProblemas") abrirAba(rota.aba, rota.params);
  else if (rota.tela === "detalhe") abrirDetalhe(rota.id);
  else if (rota.tela === "detalheRisco") abrirDetalheRisco(rota.id);
  else if (rota.tela === "coletas") abrirColetas(rota.fonte);
  else if (rota.tela === "itemColeta") abrirItemColeta(rota.fonte, rota.id);
  else if (rota.tela === "itemManual") abrirItemManual(rota.codigo);
  else if (rota.tela === "dominios") abrirDominios(rota.dominio);
  else if (rota.tela === "conformidade") abrirConformidade();
  else if (rota.tela === "qualidade") abrirQualidade();
  else if (rota.tela === "visaoIncidentes") abrirVisaoIncidentes();
  else if (rota.tela === "agenda") abrirAgenda();
  else if (rota.tela === "executiva") abrirExecutiva();
  else if (rota.tela === "painelDominio") abrirPainelDominio();
}

/* ---------- Inicialização ---------- */

function ligarEventos() {
  $("btn-sync").addEventListener("click", () => iniciarSync());
  $("btn-fechar-sync").addEventListener("click", () => aplicarExecucao(null));
  const reaplicar = () => {
    if (estado.resumo) renderizarGrade();
  };
  $("f-busca").addEventListener("input", (ev) => { estado.filtros.busca = ev.target.value; reaplicar(); });
  $("f-semaforo").addEventListener("change", (ev) => { estado.filtros.semaforo = ev.target.value; reaplicar(); });

}

window.addEventListener("error", (ev) => erroDaTela(ev.error || ev.message));
window.addEventListener("unhandledrejection", (ev) => erroDaTela(ev.reason));
document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  conferirVersaoNoServidor();
  if (!estado.acompanhando) retomarSync({ silencioso: true });
});

window.addEventListener("hashchange", aplicarRota);

/* Depois do DOMContentLoaded, porque as outras telas vêm de problemas.js, coletas.js, dominios.js e portal.js, carregados
   depois deste arquivo. */
document.addEventListener("DOMContentLoaded", () => {
  formatarRotuloVersao();
  ligarEventos();
  ligarGaveta();
  ligarGavetaDominio();
  ligarEventosProblemas();
  ligarPortal();
  aplicarRota();
  retomarSync();
  setInterval(() => {
    if (!estado.acompanhando && !document.hidden) retomarSync({ silencioso: true });
  }, INTERVALO_SYNC_OCIOSO_MS);
});
