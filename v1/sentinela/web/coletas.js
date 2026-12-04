"use strict";

/* Tela Coletas: o detalhe dos cards da visão operacional, fonte a fonte: o que a coleta enxerga e
   o que falhou, item a item, e as últimas sincronizações. Começou com os dashboards do QuickSight (#11), que têm
   o desenho próprio; as outras fontes (#25) vêm no formato comum da API (`secoes.py`), desenhado por
   SECAO_GENERICA. "#/fontes/coletas" resume todas as fontes; "#/fontes/coletas/<fonte>" mostra a seção inteira.
   Divide o escopo global com app.js e problemas.js: nenhum nome pode se repetir. */

const SITUACAO_DASHBOARD = {
  erro: { texto: "Com erro", classe: "erro" },
  aguardando: { texto: "Aguardando", classe: "atencao", dica: "Nunca exportado: entra na fila da próxima sincronização" },
  vencido: { texto: "Vencido", classe: "atencao", dica: "A exportação passou da validade: entra na fila da próxima sincronização" },
  exportado: { texto: "Exportado", classe: "ok" },
  desligado: { texto: "Desligado", classe: "neutro", dica: "A ingestão foi desligada: o dashboard não é mais exportado" },
};

const SITUACAO_VISUAL = {
  exportado: { texto: "Exportado", classe: "ok" },
  sem_desenho: { texto: "Sem desenho", classe: "atencao", dica: "O bloco não desenhou na tela a tempo e ficou sem CSV" },
  tempo_esgotado: { texto: "Sem tempo", classe: "atencao", dica: "O CSV não chegou a tempo e o visual ficou de fora; a cada exportação, um sem tempo por aba é pedido de novo" },
  aba_sem_exportacao: { texto: "Aba parada", classe: "atencao", dica: "A aba não entregou o CSV de 3 visuais seguidos, e este ficou de fora sem ser pedido; a cada exportação, um por aba é pedido de novo" },
  sem_menu: { texto: "Sem menu", classe: "neutro", dica: "O autor desligou o menu do visual: não há como exportar" },
  sem_csv: { texto: "Sem CSV", classe: "neutro", dica: "O menu do visual não oferece a exportação em CSV" },
  encoberto: { texto: "Encoberto", classe: "neutro", dica: "Atrás de outro visual: um controle da aba escolhe qual aparece" },
  nao_se_aplica: { texto: "Não se aplica", classe: "neutro", dica: "Caixa de texto, imagem ou narrativa: não tem dados" },
};

/* Fases da duração (#27), na ordem em que aparecem na repartição. */
const FASES_DURACAO = {
  abertura: "abertura",
  abas: "troca de aba e print",
  bloco: "visual na tela",
  desenho: "desenho",
  menu: "menu",
  csv: "geração do CSV",
  leitura: "leitura do CSV",
  gravacao: "gravação",
  recarga: "recarga",
  safra: "safra corrente",
  fim: "volta ao original",
  outros: "outros",
};
const VISUAIS_MAIS_LENTOS = 10;
/* A lista da seção mostra até tantos itens; acima disso, pede o filtro ou a busca (cada tecla redesenha a seção). */
const LIMITE_LINHAS_COLETA = 500;

/* A situação de cada coleta no histórico das sincronizações (#25). */
const SITUACAO_SYNC_COLETA = {
  em_andamento: { texto: "Em andamento", classe: "andamento" },
  erro: { texto: "Com erro", classe: "erro" },
  sucesso: { texto: "Sucesso", classe: "ok" },
};
const ORIGEM_SYNC = { tela: "Tela", linha_de_comando: "Linha de comando" };

/* `filtros`: a situação e a busca de cada seção, por fonte, guardadas enquanto a página está aberta. */
const telaColetas = { fonte: null, consulta: 0, secoes: null, assinaturaSync: null, porDuracao: false,
  mostrarDesligados: false, filtros: {} };
const telaItemColeta = { fonte: null, id: null, consulta: 0, dados: null, formAberto: false, formulario: null, retorno: null };

function seloSituacao(mapa, situacao) {
  const s = mapa[situacao] || { texto: situacao, classe: "neutro" };
  return h("span", { class: `selo situacao-${s.classe}`, text: s.texto, title: s.dica || null });
}

function tamanhoBytes(n) {
  if (typeof n !== "number") return "—";
  if (n < 1024) return `${numero(n)} B`;
  const unidades = ["KB", "MB", "GB"];
  let valor = n / 1024;
  let i = 0;
  while (valor >= 1024 && i < unidades.length - 1) {
    valor /= 1024;
    i += 1;
  }
  return `${valor.toLocaleString("pt-BR", { maximumFractionDigits: 1 })} ${unidades[i]}`;
}

function fonteNoResumo(id) {
  return estado.resumo && estado.resumo.fontes ? estado.resumo.fontes.find((f) => f.id === id) || null : null;
}

/* O andamento da fonte na sincronização em curso (null fora dela). */
function syncDaFonte(id) {
  const exec = estado.execucao;
  if (!exec || exec.status !== "em_andamento") return null;
  const f = (exec.fontes || []).find((x) => x.fonte_id === id);
  return f && f.status === "em_andamento" ? f : null;
}

function textoAndamentoFonte(f) {
  const posicao = typeof f.feito === "number" && typeof f.total === "number" && f.total > 0
    ? ` · ${numero(f.feito)} de ${numero(f.total)} concluídos` : "";
  return `Sincronizando: ${f.etapa || "em andamento"}${posicao}`;
}

/* Onde está o item que a fonte processa agora (no QuickSight, a aba e o visual). */
function textoAndamentoItem(f) {
  return f.item_etapa || "Abrindo";
}

/* Os textos com data-andamento-* mudam no lugar a cada consulta (acompanharSyncColetas), sem redesenhar a tela. */
function andamentoDaColeta(id) {
  const f = syncDaFonte(id);
  if (!f) return null;
  return h("p", { class: "andamento-coleta", role: "status", "data-andamento-fonte": id, text: textoAndamentoFonte(f) });
}

/* O selo "Exportando agora" e onde o item está, para o item que a sincronização processa agora; null nos outros. */
function seloEmAndamento(fonteId, itemId) {
  const f = syncDaFonte(fonteId);
  if (!f || !f.item || f.item !== itemId) return null;
  return [
    h("span", { class: "selo situacao-andamento", text: "Exportando agora" }),
    h("small", { class: "andamento-item", "data-andamento-item": fonteId, text: textoAndamentoItem(f) }),
  ];
}

/* Os botões do card (sincronizar e forçar), para agir sem voltar à visão operacional. */
function acoesDaColeta(id) {
  const f = fonteNoResumo(id);
  if (!f || !f.sincronizavel) return null;
  return h("div", { class: "acoes-fonte" }, f.forcavel ? botaoForcarFonte(f) : null, botaoSyncFonte(f));
}

/* Com `href`, o nome da fonte leva à seção dela (no resumo de "#/fontes/coletas"). */
function cabecalhoSecaoColeta(fonte, href) {
  const nome = fonte.nome || fonte.id;
  return h("div", { class: "secao-coleta-topo" },
    h("h2", null, href ? h("a", { href, text: nome }) : nome),
    acoesDaColeta(fonte.id));
}

/* ---------- Lista ---------- */

function abrirColetas(fonte) {
  if (telaColetas.fonte !== fonte) telaColetas.secoes = null; // o resumo e a seção inteira têm desenhos diferentes
  telaColetas.fonte = fonte;
  if (!telaColetas.secoes) $("c-conteudo").replaceChildren(h("p", { class: "vazio", text: "Carregando…" }));
  carregarColetas();
}

async function carregarColetas() {
  const consulta = ++telaColetas.consulta;
  const alvo = telaColetas.fonte;
  let secoes;
  try {
    const fontes = alvo ? [{ id: alvo }] : exigirOk(await requisitar("/api/coletas")).fontes;
    secoes = await Promise.all(fontes.map(async (f) => {
      const r = await requisitar(`/api/coletas/${encodeURIComponent(f.id)}`);
      if (r.status === 404) return { id: f.id, erro: (r.corpo && r.corpo.detail) || "Esta fonte não tem a visão operacional." };
      return { id: f.id, dados: exigirOk(r) };
    }));
  } catch (e) {
    if (consulta !== telaColetas.consulta) return;
    mostrarErro(e);
    if (!telaColetas.secoes) {
      $("c-conteudo").replaceChildren(h("p", { class: "vazio", text: "Não foi possível carregar as coletas." }));
    }
    return;
  }
  if (consulta !== telaColetas.consulta) return;
  telaColetas.secoes = secoes;
  limparAviso();
  protegido(renderizarColetas);
}

function renderizarColetas() {
  const secoes = telaColetas.secoes;
  if (!secoes) return;
  if (!secoes.length) {
    $("c-conteudo").replaceChildren(h("p", { class: "vazio", text: "Nenhuma fonte tem coletor real ainda." }));
    return;
  }
  // A seção redesenha a cada tecla da busca e a cada item da sincronização: o filtro em uso não perde o foco.
  const ativo = document.activeElement;
  const foco = ativo && ativo.dataset && ativo.dataset.filtroColeta
    ? { fonte: ativo.dataset.filtroColeta, campo: ativo.dataset.campo,
      inicio: ativo.selectionStart, fim: ativo.selectionEnd }
    : null;
  const resumo = !telaColetas.fonte;
  const desenhar = (s) => {
    if (s.erro) return [h("section", { class: "painel" }, h("p", { class: "vazio", text: s.erro }))];
    return resumo ? [resumoSecaoColeta(s.dados)] : secaoCompletaColeta(s.dados);
  };
  $("c-conteudo").replaceChildren(...(resumo ? gruposDasColetas(secoes) : [secoes]).flatMap((g) =>
    g.rotulo
      ? [h("section", { class: "grupo-coletas", "aria-label": g.rotulo },
        h("p", { class: "grupo-coletas-titulo", title: g.dica },
          h("span", { text: g.rotulo }), h("span", { class: "grupo-fontes-total", text: plural(g.length, "fonte", "fontes") })),
        ...g.flatMap(desenhar))]
      : g.flatMap(desenhar)));
  if (foco) {
    const el = [...document.querySelectorAll("[data-filtro-coleta]")]
      .find((x) => x.dataset.filtroColeta === foco.fonte && x.dataset.campo === foco.campo);
    if (el) {
      el.focus();
      if (typeof foco.inicio === "number" && el.setSelectionRange) el.setSelectionRange(foco.inicio, foco.fim);
    }
  }
}

/* #52: no resumo, as seções nos grupos da visão operacional (a mãe primeiro); sem o resumo das fontes carregado, ou
   com uma seção fora dos grupos, ela vai no fim, sem grupo. Cada grupo é a lista das seções, com `rotulo` e `dica`. */
function gruposDasColetas(secoes) {
  const fontes = ((estado.resumo && estado.resumo.fontes) || []).filter((f) => secoes.some((s) => s.id === f.id));
  const usadas = new Set();
  const grupos = gruposOperacionais(fontes).map((g) => {
    const lista = g.membros.map((f) => secoes.find((s) => s.id === f.id)).filter(Boolean);
    lista.forEach((s) => usadas.add(s.id));
    return Object.assign(lista, { rotulo: g.rotulo, dica: g.dica });
  }).filter((g) => g.length);
  const resto = secoes.filter((s) => !usadas.has(s.id));
  return resto.length ? [...grupos, resto] : grupos;
}

/* O desenho dos itens da fonte; null na fonte sem a visão operacional, que mostra só o histórico. */
function desenhoDaSecao(d) {
  if (d.itens == null) return null;
  return SECOES_COLETA[d.fonte.id] || SECAO_GENERICA;
}

/* "#/fontes/coletas": por fonte, os números, a última sincronização e o caminho para a seção. */
function resumoSecaoColeta(d) {
  const desenho = desenhoDaSecao(d);
  const href = `#/fontes/coletas/${encodeURIComponent(d.fonte.id)}`;
  return h("section", { class: "secao-coleta resumo-coleta" },
    cabecalhoSecaoColeta(d.fonte, href),
    andamentoDaColeta(d.fonte.id),
    desenho ? desenho.indicadores(d) : null,
    ultimaSincronizacao(d.historico),
    h("p", null, h("a", { class: "link-coleta", href,
      text: desenho ? "Ver os itens e o histórico →" : "Ver o histórico das sincronizações →" })));
}

/* "#/fontes/coletas/<fonte>": a seção inteira e as últimas sincronizações. */
function secaoCompletaColeta(d) {
  const desenho = desenhoDaSecao(d);
  const itens = desenho
    ? desenho.lista(d)
    : h("section", { class: "secao-coleta" }, cabecalhoSecaoColeta(d.fonte), andamentoDaColeta(d.fonte.id),
      h("p", { class: "vazio",
        text: "Esta fonte ainda não lista os itens da coleta: o card mostra o que falta, "
          + "e o histórico, cada sincronização." }));
  return [itens, secaoHistoricoColeta(d)];
}

function indicadoresColeta(itens) {
  const classe = itens.length === 6 ? "indicadores seis" : itens.length === 5 ? "indicadores" : "indicadores auto";
  return h("div", { class: classe },
    ...itens.map(([rotulo, valor, nota, alerta]) =>
      h("div", { class: alerta ? "indicador alerta" : "indicador" },
        h("div", { class: "valor", text: typeof valor === "string" ? valor : numero(valor) }),
        h("div", { class: "rotulo", text: rotulo }),
        nota ? h("div", { class: "nota", text: nota }) : null)));
}

function quandoExportado(i) {
  if (!i.exportado_em) return h("span", { class: "suave", text: "Nunca" });
  return h("span", null,
    h("span", { text: formatarDataHora(i.exportado_em), title: `Há ${haQuanto(i.exportado_em)}` }),
    i.valido_ate ? h("small", { class: "suave", text: `válida até ${formatarDataHora(i.valido_ate)}` }) : null);
}

/* "abertura 12 s · geração do CSV 4 min 2 s · …": só as fases com tempo, na ordem de FASES_DURACAO. */
function textoTempos(tempos) {
  if (!tempos) return null;
  const partes = Object.keys(FASES_DURACAO).filter((f) => tempos[f] >= 0.5)
    .map((f) => `${FASES_DURACAO[f]} ${duracao(tempos[f])}`);
  return partes.length ? partes.join(" · ") : null;
}

function celulaDuracao(segundos, tempos, destaque) {
  return h("td", {
    class: destaque ? "num destaque-atencao" : "num",
    text: typeof segundos === "number" ? duracao(segundos) : "—",
    title: [destaque ? `Entre os ${VISUAIS_MAIS_LENTOS} visuais mais lentos do dashboard` : null, textoTempos(tempos)]
      .filter(Boolean).join(": ") || null,
  });
}

function celulaNumero(n, destaque) {
  return h("td", { class: destaque && n > 0 ? "num destaque-atencao" : "num", text: n ? numero(n) : "—" });
}

function linhaDashboard(fonteId, i) {
  const agora = seloEmAndamento(fonteId, i.id);
  const situacao = agora
    ? h("td", null, ...agora)
    : h("td", null, seloSituacao(SITUACAO_DASHBOARD, i.situacao),
      i.na_fila ? h("small", { class: "suave", text: `${numero(i.na_fila)}º na fila` }) : null);
  return h("tr", { class: agora ? "em-andamento" : null },
    h("td", null,
      h("a", { href: `#/fontes/coletas/${encodeURIComponent(fonteId)}/${encodeURIComponent(i.id)}`, text: i.nome }),
      i.erro ? h("small", { class: "erro-item", text: i.erro }) : null,
      i.ingestao_ativa ? null : h("small", { class: "suave", text: textoIngestao(i) }),
      agora ? null : botaoExportarAgora(fonteId, i)),
    situacao,
    h("td", null, quandoExportado(i)),
    celulaNumero(i.abas),
    celulaNumero(i.csvs),
    celulaNumero(i.linhas),
    celulaNumero(i.sem_desenho, true),
    celulaNumero(i.tempo_esgotado + i.aba_sem_exportacao, true),
    celulaNumero(i.sem_menu + i.sem_csv),
    celulaDuracao(i.duracao_s, i.tempos));
}

/* Os desligados só aparecem com a caixa "Mostrar os desligados" marcada (desmarcada a cada carga da página) ou com
   o filtro na situação Desligado. */
function dashboardsSemDesligados(d) {
  const filtro = filtroDaSecao(d.fonte.id);
  return telaColetas.mostrarDesligados || filtro.situacao === "desligado"
    ? d.itens : d.itens.filter((i) => i.situacao !== "desligado");
}

/* Os dashboards da tabela: sem os desligados escondidos, com o filtro e a busca da seção. */
function itensDaTabela(d) {
  return filtrarItensColeta(dashboardsSemDesligados(d), filtroDaSecao(d.fonte.id));
}

/* O dashboard em exportação sobe para o topo da tabela; os outros ficam na ordem do servidor ou, com a coluna
   Duração escolhida, do mais demorado para o mais rápido (os sem medição no fim). */
function itensComOAtualPrimeiro(d) {
  const base = itensDaTabela(d);
  const itens = telaColetas.porDuracao
    ? [...base].sort((a, b) => (b.duracao_s ?? -1) - (a.duracao_s ?? -1))
    : base;
  const f = syncDaFonte(d.fonte.id);
  const atual = f && f.item ? itens.find((i) => i.id === f.item) : null;
  return atual ? [atual, ...itens.filter((i) => i !== atual)] : itens;
}

function cabecalhoDuracao() {
  const botao = h("button", {
    type: "button", class: "ordenar", "aria-pressed": String(telaColetas.porDuracao),
    title: telaColetas.porDuracao ? "Voltar à ordem da situação" : "Ordenar do mais demorado para o mais rápido",
    text: telaColetas.porDuracao ? "Duração ↓" : "Duração",
  });
  botao.addEventListener("click", () => {
    telaColetas.porDuracao = !telaColetas.porDuracao;
    protegido(renderizarColetas);
  });
  return h("th", { class: "num", title: "Duração da última tentativa" }, botao);
}

function caixaDesligados(quantidade) {
  const caixa = h("input", { type: "checkbox", "data-mostrar-desligados": "" });
  caixa.checked = telaColetas.mostrarDesligados;
  caixa.addEventListener("change", () => {
    telaColetas.mostrarDesligados = caixa.checked;
    protegido(renderizarColetas);
    const nova = document.querySelector("[data-mostrar-desligados]");
    if (nova) nova.focus();
  });
  return h("label", { class: "campo campo-check filtro-desligados" }, caixa,
    h("span", { text: `Mostrar os desligados (${numero(quantidade)})` }));
}

function indicadoresDashboards(d) {
  const t = d.totais;
  const p = t.por_situacao;
  const dias = d.parametros.dias_entre_exportacoes;
  return indicadoresColeta([
    ["Dashboards visíveis", t.itens, p.desligado ? `${plural(p.desligado, "com a ingestão desligada", "com a ingestão desligada")}` : null],
    ["Exportados", p.exportado, `cada exportação vale ${plural(dias, "dia", "dias")}`],
    ["Na fila", p.aguardando + p.vencido, p.aguardando ? `${plural(p.aguardando, "nunca exportado", "nunca exportados")}` : null],
    ["Com erro", p.erro, null, p.erro > 0],
    ["CSVs", t.csvs, plural(t.linhas, "linha", "linhas")],
    ["Ciclo completo", typeof t.duracao_ciclo_s === "number" ? duracao(t.duracao_ciclo_s) : "—",
      t.duracao_medidos < t.ligados
        ? `soma de ${numero(t.duracao_medidos)} de ${plural(t.ligados, "ligado", "ligados")}; os outros ainda sem medição`
        : "soma da última tentativa de cada dashboard ligado"],
  ]);
}

function secaoDashboards(d) {
  const t = d.totais;
  const p = t.por_situacao;
  const semDesenho = t.sem_desenho
    ? h("p", { class: "aviso-coleta" },
      `${plural(t.sem_desenho, "visual não desenhou", "visuais não desenharam")} na tela a tempo e `
      + `${t.sem_desenho === 1 ? "ficou" : "ficaram"} sem CSV. A próxima exportação do dashboard tenta de novo.`)
    : null;
  const semTempo = t.tempo_esgotado || t.aba_sem_exportacao
    ? h("p", { class: "aviso-coleta" },
      t.tempo_esgotado
        ? `${plural(t.tempo_esgotado, "visual não entregou", "visuais não entregaram")} o CSV a tempo `
          + `e ${t.tempo_esgotado === 1 ? "ficou" : "ficaram"} de fora. `
        : "",
      t.aba_sem_exportacao
        ? `${plural(t.aba_sem_exportacao, "visual ficou", "visuais ficaram")} de fora sem ser `
          + `${t.aba_sem_exportacao === 1 ? "pedido" : "pedidos"}, porque a aba parou de entregar o CSV `
          + "(3 visuais seguidos sem CSV a tempo). "
        : "",
      "O resto de cada dashboard foi exportado. A cada exportação, um sem tempo por aba é pedido primeiro: "
      + "o que espera há mais tempo. Se ele entregar, os outros da aba também são pedidos.")
    : null;
  const tabela = h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela" },
      h("thead", null, h("tr", null,
        h("th", { text: "Dashboard" }), h("th", { text: "Situação" }), h("th", { text: "Última exportação" }),
        h("th", { class: "num", text: "Abas" }), h("th", { class: "num", text: "CSVs" }),
        h("th", { class: "num", text: "Linhas" }), h("th", { class: "num", text: "Sem desenho" }),
        h("th", { class: "num", text: "Sem tempo", title: "Sem CSV no prazo, somados os da aba parada" }),
        h("th", { class: "num", text: "Sem menu" }),
        cabecalhoDuracao())),
      h("tbody", null, ...itensComOAtualPrimeiro(d).map((i) => linhaDashboard(d.fonte.id, i)))));
  let lista = tabela;
  if (!d.itens.length) {
    lista = h("p", { class: "vazio",
      text: "Nenhum dashboard visível ainda: a primeira sincronização faz o inventário." });
  } else if (!dashboardsSemDesligados(d).length) {
    lista = h("p", { class: "vazio", text: "Todos os dashboards visíveis estão com a ingestão desligada." });
  } else if (!itensDaTabela(d).length) {
    lista = h("p", { class: "vazio", text: "Nenhum dashboard com esse filtro." });
  }
  return h("section", { class: "secao-coleta" },
    cabecalhoSecaoColeta(d.fonte),
    andamentoDaColeta(d.fonte.id),
    indicadoresDashboards(d),
    semDesenho,
    semTempo,
    d.itens.length ? controlesFiltroColeta(d.fonte.id, SITUACAO_DASHBOARD, p) : null,
    p.desligado ? caixaDesligados(p.desligado) : null,
    lista);
}

/* ---------- Exportar agora um dashboard (#25) ----------
   A sincronização do QuickSight roda forçada e só com o dashboard; a linha dele mostra o andamento, como na
   sincronização inteira. */

function botaoExportarAgora(fonteId, i) {
  const f = fonteNoResumo(fonteId);
  if (!f || !f.sincronizavel || !f.forcavel || !i.ingestao_ativa) return null;
  const botao = h("button", {
    type: "button", class: "btn-texto btn-exportar-agora", "data-sync-botao": fonteId, text: "Exportar agora",
    title: "Exporta só este dashboard agora, mesmo com a exportação na validade",
  });
  botao.addEventListener("click", () => exportarDashboardAgora(fonteId, i));
  atualizarBotaoFonte(botao);
  return botao;
}

async function exportarDashboardAgora(fonteId, i) {
  if (!window.confirm(`Exportar agora "${i.nome}"? A sincronização roda forçada e só com este dashboard.`)) return;
  for (const botao of document.querySelectorAll("[data-sync-botao]")) botao.disabled = true;
  limparAviso();
  let r;
  try {
    r = await requisitar(`/api/coletas/${encodeURIComponent(fonteId)}/${encodeURIComponent(i.id)}/forcar`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
    });
  } catch (e) {
    mostrarErro(e);
    atualizarBotao();
    return;
  }
  if (r.status === 202 && r.corpo && r.corpo.execucao) {
    aplicarExecucao(r.corpo.execucao);
    acompanhar();
    return;
  }
  atualizarBotao();
  if (r.status === 409) {
    mostrarAviso((r.corpo && r.corpo.detail) || "Já existe uma sincronização em andamento.", { tipo: "info" });
    acompanhar();
  } else {
    mostrarErro(erroHttp(r));
  }
}

/* ---------- Filtro por situação e busca, em toda seção (#25) ---------- */

function filtroDaSecao(fonteId) {
  if (!telaColetas.filtros[fonteId]) telaColetas.filtros[fonteId] = { situacao: "", busca: "" };
  return telaColetas.filtros[fonteId];
}

function semAcentoColeta(texto) {
  return String(texto ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

/* A busca olha o nome e o código do item, sem acento nem caixa. */
function filtrarItensColeta(itens, filtro) {
  const busca = semAcentoColeta(filtro.busca).trim();
  return itens.filter((i) => (!filtro.situacao || i.situacao === filtro.situacao)
    && (!busca || semAcentoColeta(`${i.nome ?? ""} ${i.id}`).includes(busca)));
}

/* A seção redesenha a cada mudança; `data-filtro-coleta` e `data-campo` devolvem o foco ao campo certo. */
function controlesFiltroColeta(fonteId, situacoes, porSituacao) {
  const filtro = filtroDaSecao(fonteId);
  const total = Object.values(porSituacao || {}).reduce((soma, n) => soma + n, 0);
  const select = h("select", { "data-filtro-coleta": fonteId, "data-campo": "situacao" },
    h("option", { value: "", text: `Todas (${numero(total)})` }),
    ...Object.keys(situacoes).filter((s) => porSituacao[s] || s === filtro.situacao)
      .map((s) => h("option", { value: s, text: `${situacoes[s].texto} (${numero(porSituacao[s] || 0)})` })));
  select.value = filtro.situacao;
  select.addEventListener("change", () => {
    filtro.situacao = select.value;
    protegido(renderizarColetas);
  });
  const busca = h("input", { type: "search", placeholder: "Nome ou código", "data-filtro-coleta": fonteId,
    "data-campo": "busca", autocomplete: "off" });
  busca.value = filtro.busca;
  busca.addEventListener("input", () => {
    filtro.busca = busca.value;
    protegido(renderizarColetas);
  });
  return h("div", { class: "filtros-coleta" },
    h("label", { class: "campo" }, h("span", { text: "Situação" }), select),
    h("label", { class: "campo campo-busca" }, h("span", { text: "Buscar" }), busca));
}

/* ---------- Seção no formato comum (#25): todas as fontes, menos o QuickSight ---------- */

/* O valor de uma célula ou da ficha pelo tipo da coluna (`secoes.py`). Na ficha, a lista vira itens. */
function valorColeta(tipo, valor, situacoes, naFicha) {
  if (valor === null || valor === undefined || valor === "" || (Array.isArray(valor) && !valor.length)) {
    return h("span", { class: "suave", text: "—" });
  }
  if (tipo === "numero") return typeof valor === "number" ? numero(valor) : String(valor);
  if (tipo === "data") return formatarDia(String(valor));
  if (tipo === "data_hora") return h("span", { text: formatarDataHora(valor), title: `Há ${haQuanto(valor)}` });
  if (tipo === "codigo") return h("code", { text: String(valor) });
  if (tipo === "situacao") return seloSituacao(situacoes || {}, valor);
  if (tipo === "link") return linkColeta(valor);
  if (tipo === "lista") {
    const itens = Array.isArray(valor) ? valor.map(String) : [String(valor)];
    return naFicha ? h("ul", { class: "lista-coleta" }, ...itens.map((x) => h("li", { text: x }))) : itens.join(", ");
  }
  return String(valor);
}

/* `{texto, href}` ou só o endereço: o da própria tela abre no lugar; o de fora, numa aba nova, e só http(s), porque o
   endereço vem dos dados coletados. */
function linkColeta(valor, texto) {
  const href = typeof valor === "string" ? valor : valor.href;
  const rotulo = texto || (typeof valor === "string" ? valor : valor.texto || valor.href);
  if (!href || !(href.startsWith("#") || /^https?:\/\//i.test(href))) return h("span", { text: rotulo });
  return href.startsWith("#")
    ? h("a", { href, text: rotulo })
    : h("a", { href, target: "_blank", rel: "noopener noreferrer", text: texto ? rotulo : `${rotulo} ↗` });
}

function cabecalhoColunaColeta(c) {
  return h("th", { class: c.tipo === "numero" ? "num" : null, text: c.rotulo, title: c.dica || null });
}

function celulaColunaColeta(c, valor, situacoes) {
  return h("td", { class: c.tipo === "numero" ? "num" : null }, valorColeta(c.tipo, valor, situacoes, false));
}

/* O nome do item: leva ao detalhe quando a fonte tem um; senão, ao endereço público do item, se houver. */
function nomeItemColeta(d, i) {
  const nome = i.nome || String(i.id);
  const agora = seloEmAndamento(d.fonte.id, String(i.id));
  let alvo;
  if (d.detalhe) {
    alvo = h("a", { href: `#/fontes/coletas/${encodeURIComponent(d.fonte.id)}/${encodeURIComponent(i.id)}`, text: nome });
  } else if (i.link) {
    alvo = linkColeta(i.link, `${nome} ↗`);
  } else {
    alvo = h("span", { text: nome });
  }
  return h("td", null, alvo, i.erro ? h("small", { class: "erro-item", text: i.erro }) : null, ...(agora || []));
}

function indicadoresGenericos(d) {
  return d.indicadores && d.indicadores.length
    ? indicadoresColeta(d.indicadores.map((x) => [x.rotulo, x.valor, x.nota, x.alerta]))
    : null;
}

/* Uma tabela a mais da seção ou do item (as leituras do painel na PCM, os anexos do chamado...). */
function tabelaExtraColeta(t, situacoesDaSecao) {
  const situacoes = t.situacoes || situacoesDaSecao;
  const corpo = t.linhas.length
    ? h("div", { class: "tabela-rolagem" },
      h("table", { class: "tabela" },
        h("thead", null, h("tr", null,
          t.rotulo_item ? h("th", { text: t.rotulo_item }) : null,
          ...t.colunas.map(cabecalhoColunaColeta))),
        h("tbody", null, ...t.linhas.map((l) => h("tr", null,
          t.rotulo_item
            ? h("td", null, h("span", { text: l.nome || "—" }),
              l.erro ? h("small", { class: "erro-item", text: l.erro }) : null)
            : null,
          ...t.colunas.map((c) => celulaColunaColeta(c, l[c.campo], situacoes)))))))
    : h("p", { class: "vazio", text: t.vazio });
  return h("div", { class: "secao-coleta" }, h("h3", { text: t.titulo }), corpo);
}

function secaoGenerica(d) {
  const id = d.fonte.id;
  const filtrados = filtrarItensColeta(d.itens, filtroDaSecao(id));
  const mostrados = filtrados.slice(0, LIMITE_LINHAS_COLETA);
  let lista;
  if (!d.itens.length) {
    lista = h("p", { class: "vazio", text: "Nenhum item ainda: a próxima sincronização traz os itens desta fonte." });
  } else if (!filtrados.length) {
    lista = h("p", { class: "vazio", text: "Nenhum item com esse filtro." });
  } else {
    lista = h("div", { class: "tabela-rolagem" },
      h("table", { class: "tabela" },
        h("thead", null, h("tr", null, h("th", { text: d.rotulo_item }), ...d.colunas.map(cabecalhoColunaColeta))),
        h("tbody", null, ...mostrados.map((i) => h("tr",
          { class: seloEmAndamento(id, String(i.id)) ? "em-andamento" : null },
          nomeItemColeta(d, i),
          ...d.colunas.map((c) => celulaColunaColeta(c, i[c.campo], d.situacoes)))))));
  }
  return h("section", { class: "secao-coleta" },
    cabecalhoSecaoColeta(d.fonte),
    andamentoDaColeta(id),
    indicadoresGenericos(d),
    d.observacao ? h("p", { class: "suave", text: d.observacao }) : null,
    d.itens.length > 1 ? controlesFiltroColeta(id, d.situacoes, d.totais.por_situacao) : null,
    filtrados.length > mostrados.length
      ? h("p", { class: "suave", text: `Mostrando ${numero(mostrados.length)} de ${numero(filtrados.length)}: `
        + "use o filtro ou a busca para achar os outros." })
      : null,
    lista,
    ...(d.tabelas || []).map((t) => tabelaExtraColeta(t, d.situacoes)));
}

function detalheGenerico(d) {
  const i = d.item;
  document.title = `Sentinela OPF · ${i.nome}`;
  const ficha = [
    ...d.colunas.map((c) => [c.rotulo, valorColeta(c.tipo, i[c.campo], d.situacoes, true)]),
    ...(d.ficha || []).map((f) => [f.rotulo, valorColeta(f.tipo, f.valor, d.situacoes, true)]),
  ];
  const classe = (d.situacoes[i.situacao] || {}).classe || "neutro";
  return h("div", { class: "detalhe" },
    h("section", { class: `painel detalhe-topo situacao-${classe}` },
      h("div", { class: "secao-coleta-topo" }, h("h1", { text: i.nome }), acoesDaColeta(d.fonte.id)),
      andamentoDaColeta(d.fonte.id),
      i.erro ? h("p", { class: "erro-item", text: `Erro na última tentativa: ${i.erro}` }) : null,
      i.link ? h("p", null, linkColeta(i.link, "Abrir na fonte ↗")) : null,
      h("dl", { class: "ficha" },
        ...ficha.map(([termo, valor]) => h("div", null, h("dt", { text: termo }), h("dd", null, valor))))),
    ...(d.tabelas || []).map((t) => h("section", { class: "painel" }, tabelaExtraColeta(t, d.situacoes))));
}

/* ---------- Histórico das sincronizações (#25) ----------
   As últimas coletas da fonte. Com uma coleta real, só as reais; sem nenhuma, as de exemplo, com o aviso. */

function textoOrigemSync(c) {
  return ORIGEM_SYNC[c.origem] || "—";
}

function ultimaSincronizacao(hist) {
  const c = hist && hist.coletas && hist.coletas[0];
  if (!c) return h("p", { class: "ultima-sync suave", text: "Nenhuma sincronização desta fonte ainda." });
  const partes = [`Última sincronização: ${formatarDataHora(c.iniciada_em)} (há ${haQuanto(c.iniciada_em)})`];
  if (typeof c.duracao_s === "number") partes.push(duracao(c.duracao_s));
  if (ORIGEM_SYNC[c.origem]) partes.push(`pela ${ORIGEM_SYNC[c.origem].toLowerCase()}`);
  return h("p", { class: "ultima-sync" }, `${partes.join(" · ")} · `, seloSituacao(SITUACAO_SYNC_COLETA, c.status),
    hist.exemplo ? h("span", { class: "suave", text: " (dado de exemplo)" }) : null,
    c.erro ? h("small", { class: "erro-item", text: c.erro }) : null);
}

function textoForcada(c) {
  const item = c.item_forcado_nome || c.item_forcado;
  return item ? `forçada: ${item}` : "forçada";
}

function linhaHistoricoColeta(c) {
  return h("tr", { class: c.status === "em_andamento" ? "em-andamento" : null },
    h("td", null, h("span", { text: formatarDataHora(c.iniciada_em), title: `Há ${haQuanto(c.iniciada_em)}` })),
    h("td", null, textoOrigemSync(c), c.forcada ? h("small", { class: "suave", text: textoForcada(c) }) : null),
    h("td", null, seloSituacao(SITUACAO_SYNC_COLETA, c.status),
      c.erro ? h("small", { class: "erro-item", text: c.erro }) : null),
    h("td", { class: "num", text: typeof c.duracao_s === "number" ? duracao(c.duracao_s) : "—" }),
    celulaNumero(c.itens_novos),
    celulaNumero(c.itens_alterados),
    celulaNumero(c.deteccoes));
}

function secaoHistoricoColeta(d) {
  const hist = d.historico || { exemplo: false, coletas: [] };
  return h("section", { class: "secao-coleta" },
    h("h2", { text: "Últimas sincronizações" }),
    hist.exemplo
      ? h("p", { class: "aviso-coleta",
        text: "Só há coletas de exemplo desta fonte: as reais aparecem aqui a partir da primeira "
          + "sincronização de verdade." })
      : null,
    hist.coletas.length
      ? h("div", { class: "tabela-rolagem" },
        h("table", { class: "tabela" },
          h("thead", null, h("tr", null,
            h("th", { text: "Início" }),
            h("th", { text: "Origem", title: "Quem iniciou: a tela ou a linha de comando" }),
            h("th", { text: "Situação" }), h("th", { class: "num", text: "Duração" }),
            h("th", { class: "num", text: "Novos" }), h("th", { class: "num", text: "Alterados" }),
            h("th", { class: "num", text: "Detecções" }))),
          h("tbody", null, ...hist.coletas.map(linhaHistoricoColeta))))
      : h("p", { class: "vazio", text: "Nenhuma sincronização desta fonte ainda." }));
}

/* ---------- Item ---------- */

function abrirItemColeta(fonte, id) {
  if (telaItemColeta.fonte !== fonte || telaItemColeta.id !== id) {
    Object.assign(telaItemColeta, { dados: null, formAberto: false, formulario: null, retorno: null });
    $("ci-conteudo").replaceChildren(h("p", { class: "vazio", text: "Carregando…" }));
  }
  telaItemColeta.fonte = fonte;
  telaItemColeta.id = id;
  $("ci-voltar").setAttribute("href", `#/fontes/coletas/${encodeURIComponent(fonte)}`);
  carregarItemColeta();
}

async function carregarItemColeta() {
  const { fonte, id } = telaItemColeta;
  const consulta = ++telaItemColeta.consulta;
  let r;
  try {
    r = await requisitar(`/api/coletas/${encodeURIComponent(fonte)}/${encodeURIComponent(id)}`);
    if (r.status !== 404) exigirOk(r);
  } catch (e) {
    if (consulta !== telaItemColeta.consulta) return;
    mostrarErro(e);
    if (!telaItemColeta.dados) $("ci-conteudo").replaceChildren(h("p", { class: "vazio", text: "Não foi possível carregar o item." }));
    return;
  }
  if (consulta !== telaItemColeta.consulta) return;
  if (r.status === 404) {
    telaItemColeta.dados = null;
    $("ci-conteudo").replaceChildren(h("p", { class: "vazio", text: (r.corpo && r.corpo.detail) || "O item não existe." }));
    return;
  }
  telaItemColeta.dados = r.corpo;
  limparAviso();
  protegido(renderizarItemColeta);
}

function renderizarItemColeta() {
  const d = telaItemColeta.dados;
  if (!d) return;
  $("ci-voltar").textContent = `← ${d.fonte.nome || d.fonte.id}`;
  const desenho = SECOES_COLETA[d.fonte.id] || SECAO_GENERICA;
  // A tela recarrega a cada dashboard concluído na sincronização: quem digita no formulário não perde o foco.
  const foco = telaItemColeta.formulario && telaItemColeta.formulario.contains(document.activeElement)
    ? { campo: document.activeElement, inicio: document.activeElement.selectionStart, fim: document.activeElement.selectionEnd }
    : null;
  $("ci-conteudo").replaceChildren(desenho.item(d));
  if (foco && foco.campo.isConnected) {
    foco.campo.focus();
    if (typeof foco.inicio === "number") foco.campo.setSelectionRange(foco.inicio, foco.fim);
  }
}

function linhaVisual(v, lentos) {
  return h("tr", null,
    h("td", { class: "num", text: String(v.ordem + 1) }),
    h("td", null, h("span", { text: v.nome })),
    h("td", null, h("code", { text: v.tipo })),
    h("td", null, seloSituacao(SITUACAO_VISUAL, v.situacao),
      v.situacao === "tempo_esgotado" && v.tentado_em
        ? h("div", { class: "suave", text: `pedido em ${formatarDataHora(v.tentado_em)}` })
        : null),
    h("td", { class: "num", text: typeof v.linhas === "number" ? numero(v.linhas) : "—" }),
    celulaDuracao(v.duracao_s, v.tempos, lentos.has(v.id)),
    h("td", null, v.arquivo ? h("code", { class: "caminho", text: v.arquivo }) : h("span", { class: "suave", text: "—" })));
}

/* Os visuais que mais custaram na última exportação do dashboard, de todas as abas. */
function visuaisMaisLentos(abas) {
  const medidos = abas.flatMap((a) => a.visuais).filter((v) => v.duracao_s > 0);
  medidos.sort((a, b) => b.duracao_s - a.duracao_s);
  return new Set(medidos.slice(0, VISUAIS_MAIS_LENTOS).map((v) => v.id));
}

function abaDoDashboard(aba, lentos) {
  const contagem = {};
  for (const v of aba.visuais) contagem[v.situacao] = (contagem[v.situacao] || 0) + 1;
  const resumo = Object.keys(SITUACAO_VISUAL).filter((s) => contagem[s])
    .map((s) => `${numero(contagem[s])} ${SITUACAO_VISUAL[s].texto.toLowerCase()}`).join(" · ");
  return h("section", { class: "painel" },
    h("div", { class: "secao-coleta-topo" },
      h("h2", { text: aba.nome }),
      h("span", { class: "suave", text: resumo })),
    h("div", { class: "tabela-rolagem" },
      h("table", { class: "tabela" },
        h("thead", null, h("tr", null,
          h("th", { class: "num", text: "#" }), h("th", { text: "Visual" }), h("th", { text: "Tipo" }),
          h("th", { text: "Situação" }), h("th", { class: "num", text: "Linhas" }),
          h("th", { class: "num", text: "Duração", title: "Do visual vir para a tela ao CSV gravado, na última exportação" }),
          h("th", { text: "Arquivo em data/" }))),
        h("tbody", null, ...aba.visuais.map((v) => linhaVisual(v, lentos))))));
}

function detalheDashboard(d) {
  const i = d.item;
  document.title = `Sentinela OPF · ${i.nome}`;
  const agora = seloEmAndamento(d.fonte.id, i.id);
  const lentos = visuaisMaisLentos(d.abas);
  const ficha = [
    ["Situação", agora
      ? h("span", { class: "situacao-agora" }, ...agora)
      : h("span", null, seloSituacao(SITUACAO_DASHBOARD, i.situacao), i.na_fila ? ` ${numero(i.na_fila)}º na fila` : "")],
    ["Última exportação", i.exportado_em ? `${formatarDataHora(i.exportado_em)} (há ${haQuanto(i.exportado_em)})` : "Nunca"],
    ["Válida até", i.valido_ate ? formatarDataHora(i.valido_ate) : "—"],
    ["Última tentativa", i.tentado_em ? formatarDataHora(i.tentado_em) : "—"],
    ...(typeof i.duracao_s === "number"
      ? [["Duração da última tentativa", h("span", null, duracao(i.duracao_s),
        textoTempos(i.tempos) ? h("small", { class: "suave bloco", text: textoTempos(i.tempos) }) : null)]]
      : []),
    ...(i.retomada
      ? [["Retomada", `${plural(i.retomada.visuais, "visual já feito", "visuais já feitos")} `
        + `(${plural(i.retomada.exportados, "CSV", "CSVs")}, ${numero(i.retomada.sem_tempo)} sem tempo); se a `
        + `exportação falhar, a próxima tentativa os reaproveita até ${formatarDataHora(i.retomada.valida_ate)}`]]
      : []),
    ["Abas", numero(i.abas)],
    ["Visuais", `${numero(i.visuais)}, ${plural(i.csvs, "exportado", "exportados")} em CSV`],
    ["Linhas e tamanho", `${plural(i.linhas, "linha", "linhas")} · ${tamanhoBytes(i.bytes)}`],
    ["Sem desenho e sem menu", `${numero(i.sem_desenho)} · ${numero(i.sem_menu + i.sem_csv)}`],
    ["Ingestão", i.ingestao_ativa ? "Ligada" : "Desligada"],
    [d.datasets.length === 1 ? "Dataset" : "Datasets", d.datasets.length ? d.datasets.join(", ") : "—"],
  ];
  return h("div", { class: "detalhe" },
    h("section", { class: `painel detalhe-topo situacao-${agora ? "andamento" : (SITUACAO_DASHBOARD[i.situacao] || {}).classe || "neutro"}` },
      h("div", { class: "secao-coleta-topo" },
        h("h1", { text: i.nome }),
        acoesDaColeta(d.fonte.id)),
      andamentoDaColeta(d.fonte.id),
      telaItemColeta.retorno ? h("p", { class: "retorno", role: "status", text: `✓ ${telaItemColeta.retorno}` }) : null,
      i.erro ? h("p", { class: "erro-item", text: `Erro na última tentativa: ${i.erro}` }) : null,
      h("p", { class: "acoes-botoes" },
        h("a", { href: i.url, target: "_blank", rel: "noopener noreferrer", text: "Abrir no QuickSight ↗" }),
        agora ? null : botaoExportarAgora(d.fonte.id, i)),
      h("dl", { class: "ficha" }, ...ficha.map(([termo, valor]) => h("div", null, h("dt", { text: termo }), h("dd", null, valor))))),
    secaoIngestao(d),
    d.abas.length
      ? d.abas.map((aba) => abaDoDashboard(aba, lentos))
      : h("p", { class: "vazio", text: "Os visuais aparecem depois da primeira exportação." }));
}

/* ---------- Ligar e desligar a ingestão ----------
   O formulário fica guardado em telaItemColeta: a tela recarrega durante a sincronização, e o texto digitado
   não pode se perder. O nome e o motivo são obrigatórios, como nas ações dos problemas. */

function textoIngestao(i) {
  const verbo = i.ingestao_ativa ? "Religada" : "Desligada";
  if (!i.ingestao_alterada_por) return i.ingestao_ativa ? "" : verbo;
  return `${verbo} por ${i.ingestao_alterada_por} em ${formatarDataHora(i.ingestao_alterada_em)}: ${i.ingestao_motivo}`;
}

function secaoIngestao(d) {
  const i = d.item;
  const aberto = telaItemColeta.formAberto;
  const botao = h("button", { type: "button", class: aberto ? "btn-acao ativa" : "btn-acao", "aria-expanded": String(aberto) },
    i.ingestao_ativa ? "Desligar a ingestão" : "Religar a ingestão");
  botao.addEventListener("click", alternarFormIngestao);
  const historico = textoIngestao(i);
  return h("section", { class: "painel", "aria-labelledby": "titulo-ingestao" },
    h("h2", { id: "titulo-ingestao", text: "Ingestão" }),
    h("p", { text: i.ingestao_ativa
      ? "Ligada: o dashboard é exportado de novo sempre que a exportação vence."
      : "Desligada: o dashboard não é exportado e fica fora da completude do card. O que já foi exportado continua em data/." }),
    historico ? h("p", { class: "descricao", text: historico }) : null,
    h("div", { class: "acoes-botoes" }, botao),
    aberto ? formIngestao(i) : null);
}

function alternarFormIngestao() {
  Object.assign(telaItemColeta, { formAberto: !telaItemColeta.formAberto, formulario: null, retorno: null });
  protegido(renderizarItemColeta);
  const form = telaItemColeta.formulario;
  if (!form) return;
  const usuario = form.querySelector('input[name="usuario"]');
  (usuario.value ? form.querySelector("textarea") : usuario).focus();
}

function formIngestao(i) {
  const ativa = !i.ingestao_ativa; // o que o formulário faz
  const guardado = telaItemColeta.formulario;
  if (guardado && guardado.dataset.ativa === String(ativa)) return guardado;
  const rotulo = ativa ? "Religar a ingestão" : "Desligar a ingestão";
  const cancelar = h("button", { type: "button", class: "btn-texto" }, "Cancelar");
  cancelar.addEventListener("click", alternarFormIngestao);
  const form = h("form", { class: "form-acao", "data-ativa": String(ativa), novalidate: true },
    h("h3", { text: rotulo }),
    h("p", { class: "descricao", text: ativa
      ? "O dashboard volta para a fila e é exportado na próxima sincronização em que a exportação estiver vencida."
      : "O dashboard sai da fila e da completude do card. Uma sincronização em andamento também o pula." }),
    campoForm("Seu nome", h("input", { name: "usuario", type: "text", maxlength: 80, required: true, autocomplete: "name", value: lerUsuario() })),
    campoForm("Motivo", h("textarea", { name: "motivo", rows: 3, maxlength: 2000, required: true })),
    h("p", { class: "erro-form", role: "alert", hidden: true }),
    h("div", { class: "form-botoes" }, h("button", { type: "submit", class: "btn-primario" }, `Confirmar: ${rotulo.toLowerCase()}`), cancelar));
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    enviarIngestao(ativa, form);
  });
  telaItemColeta.formulario = form;
  return form;
}

async function enviarIngestao(ativa, form) {
  const { fonte, id } = telaItemColeta;
  const campos = new FormData(form);
  const corpo = { ativa, usuario: String(campos.get("usuario") || "").trim(), motivo: String(campos.get("motivo") || "").trim() };
  if (!corpo.usuario) {
    mostrarErroForm(form, "Informe quem está fazendo a ação.");
    return;
  }
  if (!corpo.motivo) {
    mostrarErroForm(form, "O motivo é obrigatório.");
    return;
  }
  const botao = form.querySelector('button[type="submit"]');
  botao.disabled = true;
  form.querySelector(".erro-form").hidden = true;
  let r;
  try {
    r = await requisitar(`/api/coletas/${encodeURIComponent(fonte)}/${encodeURIComponent(id)}/ingestao`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo),
    });
  } catch (e) {
    mostrarErroForm(form, "Não foi possível falar com o servidor. Verifique a conexão e tente de novo.");
    return;
  } finally {
    botao.disabled = false;
  }
  if (!r.ok || !r.corpo) {
    const detalhe = r.corpo && typeof r.corpo.detail === "string" ? r.corpo.detail : `O servidor respondeu com erro (HTTP ${r.status}).`;
    mostrarErroForm(form, detalhe);
    return;
  }
  gravarUsuario(corpo.usuario);
  Object.assign(telaItemColeta, { formAberto: false, formulario: null, dados: r.corpo,
    retorno: ativa ? "Ingestão religada: o dashboard volta para a fila." : "Ingestão desligada: o dashboard não é mais exportado." });
  protegido(renderizarItemColeta);
}

/* Como cada fonte desenha os números do resumo, a lista e o item. A que não está aqui usa o formato comum. */
const SECOES_COLETA = {
  quicksight: { indicadores: indicadoresDashboards, lista: secaoDashboards, item: detalheDashboard },
};
const SECAO_GENERICA = { indicadores: indicadoresGenericos, lista: secaoGenerica, item: detalheGenerico };

/* Chamado a cada consulta do andamento (1 s). A tela recarrega do servidor quando a fonte troca de item ou
   termina (no QuickSight, a cada dashboard gravado: as situações mudam e o atual sobe para o topo) e quando a
   sincronização termina. Entre um item e outro, só os textos de andamento mudam, no lugar. */
function acompanharSyncColetas(exec) {
  if (estado.tela !== "coletas" && estado.tela !== "itemColeta") {
    telaColetas.assinaturaSync = null;
    return;
  }
  const assinatura = exec
    ? `${exec.status}|${(exec.fontes || []).map((f) => `${f.fonte_id}:${f.status}:${f.feito}:${f.etapa}:${f.item}`).join(",")}`
    : "";
  const anterior = telaColetas.assinaturaSync;
  telaColetas.assinaturaSync = assinatura;
  if (anterior === assinatura) {
    atualizarAndamentoNaTela();
    return;
  }
  if (anterior === null) {
    if (estado.tela === "coletas") protegido(renderizarColetas);
    else protegido(renderizarItemColeta);
  } else if (estado.tela === "coletas") carregarColetas();
  else carregarItemColeta();
}

function atualizarAndamentoNaTela() {
  for (const el of document.querySelectorAll("[data-andamento-fonte]")) {
    const f = syncDaFonte(el.dataset.andamentoFonte);
    if (f) el.textContent = textoAndamentoFonte(f);
  }
  for (const el of document.querySelectorAll("[data-andamento-item]")) {
    const f = syncDaFonte(el.dataset.andamentoItem);
    if (f) el.textContent = textoAndamentoItem(f);
  }
}
