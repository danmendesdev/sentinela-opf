"use strict";

/* ---------- Conformidade (#57) ----------
   "#/conformidade": os resultados regulatórios do mês, pelo GET /api/conformidade com o período e o domínio dos
   filtros globais (#56). Os indicadores do mês (disponibilidade, tempo de resposta e desconformidades), a tendência,
   o score por domínio, o mapa família × mês da disponibilidade e, por último, o card Monitoramento BACEN (a matriz
   item × mês do veredito com a prévia), que saiu da visão executiva e continua desenhado pelo app.js (`e-manual`).
   Usa os utilitários de app.js (h, s, $, requisitar, exigirOk, mostrarErro, protegido, numero, plural, formatarDataHora
   e mesDoVeredito) e comFiltrosGlobais/filtrosGlobais de portal.js. */

const telaConformidade = { dados: null, consulta: 0, endereco: null };

const FAIXA_CONFORMIDADE = {
  verde: "dentro da meta", amarelo: "perto da meta", vermelho: "fora da meta", sem: "sem histórico",
};

/* 0,99523 → "99,52%"; o tempo de resposta pelo SLA (1,04) → "104%". */
function percentualConformidade(v, casas = 2) {
  if (typeof v !== "number") return "—";
  return `${(v * 100).toLocaleString("pt-BR", { minimumFractionDigits: casas, maximumFractionDigits: casas })}%`;
}

/* A variação em pontos percentuais (disponibilidade e tempo) ou em itens (desconformidades), com o sinal. */
function variacaoConformidade(v, emPontos, casas = 2) {
  if (typeof v !== "number") return null;
  const valor = emPontos ? v * 100 : v;
  const sinal = valor > 0 ? "+" : valor < 0 ? "−" : "±";
  const texto = Math.abs(valor).toLocaleString("pt-BR", { minimumFractionDigits: emPontos ? casas : 0,
    maximumFractionDigits: emPontos ? casas : 0 });
  return `${sinal}${texto}${emPontos ? " p.p." : ""}`;
}

function abrirConformidade() {
  const filtros = filtrosGlobais();
  const params = new URLSearchParams();
  if (filtros.periodo) params.set("periodo", filtros.periodo);
  if (filtros.dominio) params.set("dominio", filtros.dominio);
  const endereco = `/api/conformidade?${params}`;
  if (telaConformidade.dados && telaConformidade.endereco === endereco) protegido(renderizarConformidade);
  else $("cf-situacao").textContent = "Carregando…";
  carregarConformidade(endereco);
}

async function carregarConformidade(endereco) {
  const consulta = ++telaConformidade.consulta;
  let dados;
  try {
    dados = exigirOk(await requisitar(endereco));
  } catch (e) {
    if (consulta !== telaConformidade.consulta) return;
    mostrarErro(e);
    if (telaConformidade.endereco !== endereco) $("cf-situacao").textContent = "Dados indisponíveis";
    return;
  }
  if (consulta !== telaConformidade.consulta) return;
  Object.assign(telaConformidade, { dados, endereco });
  protegido(renderizarConformidade);
}

function renderizarConformidade() {
  const d = telaConformidade.dados;
  if (!d) return;
  const meses = d.meses || [];
  const competencia = d.competencia ? mesDoVeredito(d.competencia) : null;
  $("cf-situacao").textContent = competencia
    ? `Competência ${competencia} · ${meses.length > 1 ? `de ${mesDoVeredito(meses[0])} a ${mesDoVeredito(meses[meses.length - 1])}` : mesDoVeredito(meses[0])}${d.lido_em ? ` · lido em ${formatarDataHora(d.lido_em)}` : ""}`
    : "Sem histórico no período: o histórico começa na primeira leitura do [BSC] Resiliência de APIs pelo veredito.";
  $("cf-conteudo").replaceChildren(
    indicadoresConformidade(d),
    h("section", { class: "painel" },
      h("h2", { text: "Tendência da disponibilidade" }),
      h("p", { class: "nota", text: `Por mês, contra a meta de ${percentualConformidade(d.meta.disponibilidade, 1)} de disponibilidade de longo prazo. A prévia é o mês em andamento. O histórico é o que o Sentinela guardou desde ${d.historico_desde ? mesDoVeredito(d.historico_desde) : "a primeira leitura"}: o painel só traz a safra fechada e a corrente.` }),
      graficoTendenciaConformidade(d)),
    h("section", { class: "painel" },
      h("h2", { text: `Score por domínio${competencia ? ` em ${competencia}` : ""}` }),
      h("p", { class: "nota", text: "A disponibilidade e o tempo de resposta das APIs de cada domínio, ponderados pelas chamadas válidas e pelo volume. O domínio vem da família de cada API no mapa de domínios; a API fora do mapa fica em Sem domínio." }),
      tabelaDominiosConformidade(d)),
    h("section", { class: "painel" },
      h("h2", { text: "Disponibilidade por família e mês" }),
      h("p", { class: "nota", text: `Verde: na meta com folga (${percentualConformidade(d.meta.disponibilidade + d.meta.margem)} ou mais); amarelo: na meta, mas a menos de ${variacaoConformidade(d.meta.margem, true).slice(1)} dela; vermelho: abaixo da meta de ${percentualConformidade(d.meta.disponibilidade, 1)}. A célula vazia é o mês sem histórico.` }),
      mapaFamiliasConformidade(d)));
}

function indicadorConformidade({ rotulo, valor, faixa, linhas, dica, selo }) {
  return h("div", { class: `indicador indicador-conformidade faixa-${faixa || "sem"}`, title: dica },
    h("div", { class: "rotulo" }, rotulo, selo ? h("span", { class: "selo previa-selo", text: selo }) : null),
    h("div", { class: "valor", text: valor }),
    ...linhas.filter(Boolean).map((texto) => h("div", { class: "nota", text: texto })));
}

function linhaVariacaoConformidade(ind, emPontos, casas) {
  if (!ind.mes) return null;
  const anterior = ind.mes_anterior ? mesDoVeredito(ind.mes_anterior) : "o mês anterior";
  if (typeof ind.variacao !== "number") return `Sem histórico de ${anterior} para comparar`;
  return `${variacaoConformidade(ind.variacao, emPontos, casas)} contra ${anterior}`;
}

function indicadoresConformidade(d) {
  const ind = d.indicadores;
  const disp = ind.disponibilidade;
  const tempo = ind.tempo_resposta;
  const desc = ind.desconformidades;
  const selo = (x) => (x.safra === "previa" ? "Prévia" : null);
  const ate = (x) => (x.safra === "previa" && x.ate ? `dados até ${x.ate.slice(8, 10)}/${x.ate.slice(5, 7)}` : null);
  return h("div", { class: "indicadores auto indicadores-conformidade" },
    indicadorConformidade({
      rotulo: "Disponibilidade BACEN", valor: disp.valor == null ? "sem histórico" : percentualConformidade(disp.valor),
      faixa: disp.faixa, selo: selo(disp), dica: disp.dica,
      linhas: [`Meta: ${percentualConformidade(disp.meta, 1)}${disp.mes ? ` · ${mesDoVeredito(disp.mes)}` : ""}`,
        linhaVariacaoConformidade(disp, true, 2), ate(disp),
        typeof disp.apis_nc === "number" ? `${plural(disp.apis_nc, "API não conforme", "APIs não conformes")} no 2.1 II` : null],
    }),
    indicadorConformidade({
      rotulo: "Tempo de resposta BACEN", valor: tempo.valor == null ? "sem histórico" : `${percentualConformidade(tempo.valor, 0)} do SLA`,
      faixa: tempo.faixa, selo: selo(tempo), dica: tempo.dica,
      linhas: [`Meta: até 100% do SLA${tempo.mes ? ` · ${mesDoVeredito(tempo.mes)}` : ""}`,
        linhaVariacaoConformidade(tempo, true, 0), ate(tempo),
        typeof tempo.apis_nc === "number" ? `${plural(tempo.apis_nc, "API não conforme", "APIs não conformes")} no 2.1 I` : null],
    }),
    indicadorConformidade({
      rotulo: "Desconformidades do mês", valor: desc.valor == null ? "sem histórico" : numero(desc.valor),
      faixa: desc.valor == null ? "sem" : desc.valor > 0 ? "vermelho" : "verde", dica: desc.dica,
      linhas: [desc.mes ? `itens não conformes de ${numero(desc.avaliados)} em ${mesDoVeredito(desc.mes)}` : null,
        desc.mes ? linhaVariacaoConformidade(desc, false) : null,
        desc.itens && desc.itens.length ? desc.itens.join(", ") : null,
        d.dominio ? "Sem quebra por domínio: vale para o Dream Bank todo" : null],
    }));
}

/* Barras por mês, com a linha da meta; a escala vai do menor valor do período (ou da meta, se menor) a 100%. */
function graficoTendenciaConformidade(d) {
  const pontos = d.tendencia || [];
  if (!pontos.some((p) => typeof p.disponibilidade === "number")) {
    return h("p", { class: "vazio", text: "Sem histórico no período." });
  }
  const meta = d.meta.disponibilidade;
  const valores = pontos.map((p) => p.disponibilidade).filter((v) => typeof v === "number");
  const minimo = Math.max(0, Math.min(meta, ...valores) - 0.005);
  const largura = 640, altura = 200, topo = 16, base = 32, esquerda = 48;
  const passo = (largura - esquerda) / pontos.length;
  const y = (v) => topo + (1 - (v - minimo) / (1 - minimo)) * (altura - topo - base);
  const descricao = pontos.map((p) => `${mesDoVeredito(p.mes)} ${typeof p.disponibilidade === "number" ? percentualConformidade(p.disponibilidade) : "sem histórico"}`);
  const eixos = [minimo, (minimo + 1) / 2, 1].flatMap((v) => [
    s("line", { x1: esquerda, x2: largura, y1: y(v), y2: y(v), class: "eixo" }),
    s("text", { x: esquerda - 6, y: y(v) + 4, class: "rotulo-eixo", "text-anchor": "end", text: percentualConformidade(v, 1) }),
  ]);
  const barras = pontos.flatMap((p, i) => {
    const largo = passo * 0.6;
    const x = esquerda + i * passo + passo * 0.2;
    const meio = x + largo / 2;
    const previa = p.safra === "previa";
    const rotulo = s("text", { x: meio, y: altura - 12, class: "rotulo-eixo", "text-anchor": "middle",
      text: `${mesDoVeredito(p.mes, true)}${previa ? " (prévia)" : ""}` });
    if (typeof p.disponibilidade !== "number") {
      return [s("text", { x: meio, y: altura - base - 6, class: "rotulo-vazio", "text-anchor": "middle", text: "sem histórico" }), rotulo];
    }
    const faixa = faixaConformidade(p.disponibilidade, d.meta);
    return [
      s("rect", { x, width: largo, y: y(p.disponibilidade), height: Math.max(1, altura - base - y(p.disponibilidade)), rx: 3,
        class: `barra-${faixa}${previa ? " barra-previa" : ""}` },
        s("title", { text: `${mesDoVeredito(p.mes)}${previa ? " (prévia)" : ""}: ${percentualConformidade(p.disponibilidade)} · ${FAIXA_CONFORMIDADE[faixa]}` })),
      s("text", { x: meio, y: y(p.disponibilidade) - 4, class: "rotulo-valor", "text-anchor": "middle", text: percentualConformidade(p.disponibilidade) }),
      rotulo,
    ];
  });
  return h("div", { class: "grafico-rolagem" },
    s("svg", { viewBox: `0 0 ${largura} ${altura}`, class: "grafico-tendencia", role: "img",
      "aria-label": `Disponibilidade por mês: ${descricao.join("; ")}` },
      ...eixos, ...barras,
      s("line", { x1: esquerda, x2: largura, y1: y(meta), y2: y(meta), class: "linha-meta" }),
      s("text", { x: largura - 4, y: y(meta) - 4, class: "rotulo-meta", "text-anchor": "end", text: `meta ${percentualConformidade(meta, 1)}` })));
}

function faixaConformidade(valor, meta) {
  if (typeof valor !== "number") return "sem";
  if (valor < meta.disponibilidade) return "vermelho";
  return valor < meta.disponibilidade + meta.margem ? "amarelo" : "verde";
}

function celulaFaixaConformidade(texto, faixa, dica) {
  return h("td", { class: `num celula-faixa faixa-${faixa}`, title: dica || FAIXA_CONFORMIDADE[faixa] || "" }, texto);
}

function tabelaDominiosConformidade(d) {
  if (!(d.por_dominio || []).length) {
    return h("p", { class: "vazio", text: d.competencia ? "Nenhuma API do domínio no mês." : "Sem histórico no período." });
  }
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela" },
      h("thead", null, h("tr", null,
        h("th", { text: "Domínio" }), h("th", { class: "num", text: "Disponibilidade" }),
        h("th", { class: "num", text: "Tempo de resposta" }), h("th", { class: "num", text: "APIs" }),
        h("th", { class: "num", text: "Não conformes (disp.)" }), h("th", { class: "num", text: "Não conformes (tempo)" }),
        h("th", { class: "num", text: "Chamadas válidas" }))),
      h("tbody", null, ...d.por_dominio.map((x) => h("tr", null,
        h("td", null, x.id === "sem_dominio" ? x.nome : h("a", { href: `#/dominios/${encodeURIComponent(x.id)}`, text: x.nome })),
        celulaFaixaConformidade(percentualConformidade(x.disponibilidade), x.faixa),
        celulaFaixaConformidade(typeof x.tempo_resposta === "number" ? percentualConformidade(x.tempo_resposta, 0) : "—", x.faixa_tempo,
          "O tempo de resposta pelo SLA: até 100% está na meta; acima de 120% num dia, a API fica não conforme."),
        h("td", { class: "num", text: numero(x.apis) }),
        h("td", { class: `num${x.apis_nc_disponibilidade ? " texto-alerta" : ""}`, text: numero(x.apis_nc_disponibilidade) }),
        h("td", { class: `num${x.apis_nc_tempo ? " texto-alerta" : ""}`, text: numero(x.apis_nc_tempo) }),
        h("td", { class: "num", text: numero(x.chamadas_validas) }))))));
}

function mapaFamiliasConformidade(d) {
  const familias = (d.mapa && d.mapa.familias) || [];
  if (!familias.length) return h("p", { class: "vazio", text: "Sem histórico no período." });
  const meses = d.mapa.meses;
  const linhas = [];
  let dominioAnterior = null;
  for (const f of familias) {
    if (f.dominio !== dominioAnterior) {
      linhas.push(h("tr", { class: "linha-grupo" }, h("th", { colspan: String(meses.length + 1), scope: "colgroup", text: f.dominio_nome })));
      dominioAnterior = f.dominio;
    }
    linhas.push(h("tr", null,
      h("th", { scope: "row", class: "celula-familia", text: f.familia }),
      ...f.celulas.map((c) => celulaFaixaConformidade(
        typeof c.disponibilidade === "number" ? percentualConformidade(c.disponibilidade) : "",
        c.faixa,
        typeof c.disponibilidade === "number"
          ? `${f.familia}, ${mesDoVeredito(c.mes)}: ${percentualConformidade(c.disponibilidade)} (${FAIXA_CONFORMIDADE[c.faixa]}); ${plural(c.apis, "API", "APIs")}, ${numero(c.apis_nc)} não conformes no 2.1 II`
          : `${f.familia}, ${mesDoVeredito(c.mes)}: sem histórico`))));
  }
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela mapa-calor" },
      h("thead", null, h("tr", null, h("th", { text: "Família" }), ...meses.map((m) => h("th", { class: "num", text: mesDoVeredito(m) })))),
      h("tbody", null, ...linhas)));
}
