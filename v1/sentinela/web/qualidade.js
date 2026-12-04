"use strict";

/* ---------- Qualidade do dado (#58) ----------
   "#/qualidade": a PCM, o MQD, o IQD e o IQF, pelo GET /api/qualidade com o período e o domínio dos filtros globais
   (#56). Os indicadores (só os que têm dado), as rotas monitoradas com a situação, os campos com falha dos logs do MQD
   e do FVP com a incidência por domínio em barras e o IQF por família, agrupado por domínio.
   Usa os utilitários de app.js (h, $, requisitar, exigirOk, mostrarErro, protegido, numero, plural, formatarDataHora e
   mesDoVeredito), filtrosGlobais de portal.js e, de conformidade.js, percentualConformidade, variacaoConformidade,
   indicadorConformidade e celulaFaixaConformidade. */

const telaQualidade = { dados: null, consulta: 0, endereco: null };

const SITUACAO_QUALIDADE = { conforme: "Conforme", em_atencao: "Em atenção", nao_conforme: "Não conforme" };

function abrirQualidade() {
  const filtros = filtrosGlobais();
  const params = new URLSearchParams();
  if (filtros.periodo) params.set("periodo", filtros.periodo);
  if (filtros.dominio) params.set("dominio", filtros.dominio);
  const endereco = `/api/qualidade?${params}`;
  if (telaQualidade.dados && telaQualidade.endereco === endereco) protegido(renderizarQualidade);
  else $("qd-situacao").textContent = "Carregando…";
  carregarQualidade(endereco);
}

async function carregarQualidade(endereco) {
  const consulta = ++telaQualidade.consulta;
  let dados;
  try {
    dados = exigirOk(await requisitar(endereco));
  } catch (e) {
    if (consulta !== telaQualidade.consulta) return;
    mostrarErro(e);
    if (telaQualidade.endereco !== endereco) $("qd-situacao").textContent = "Dados indisponíveis";
    return;
  }
  if (consulta !== telaQualidade.consulta) return;
  Object.assign(telaQualidade, { dados, endereco });
  protegido(renderizarQualidade);
}

/* 99,37 (de 0 a 100) → "99,37%" ou, no IQD, "99,37". */
function valorQualidade(v, formato) {
  if (typeof v !== "number") return "—";
  if (formato === "contagem") return numero(v);
  if (formato === "indice") return v.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return percentualConformidade(v / 100);
}

function renderizarQualidade() {
  const d = telaQualidade.dados;
  if (!d) return;
  const partes = [`Período de ${formatarDataHora(d.inicio).slice(0, 10)} a ${formatarDataHora(d.fim).slice(0, 10)}`];
  if (d.pcm_ate) partes.push(`PCM até ${d.pcm_ate.slice(8, 10)}/${d.pcm_ate.slice(5, 7)}`);
  if (d.iqf.mes) partes.push(`IQD de ${mesDoVeredito(d.iqf.mes)}`);
  $("qd-situacao").textContent = partes.join(" · ");
  $("qd-conteudo").replaceChildren(
    indicadoresQualidade(d),
    h("section", { class: "painel" },
      h("h2", { text: "Rotas monitoradas" }),
      h("p", { class: "nota", text: `A PCM do período e as falhas de campo dos logs do MQD e do FVP, por rota. ${d.regra_situacao}` }),
      tabelaRotasQualidade(d)),
    h("section", { class: "painel" },
      h("h2", { text: "Campos com falha" }),
      h("p", { class: "nota", text: "Pelos logs do MQD (o campo e as ocorrências da semana) e do FVP (o campo citado na verificação, uma ocorrência por execução), as falhas ativas no período. A falha sem campo, como o status inesperado ou a execução interrompida, não é de dado e fica de fora." }),
      incidenciaQualidade(d),
      tabelaCamposQualidade(d)),
    h("section", { class: "painel" },
      h("h2", { text: `IQF por família${d.iqf.mes ? ` em ${mesDoVeredito(d.iqf.mes)}` : ""}` }),
      h("p", { class: "nota", text: `O índice de qualidade de cada família no Motor de Qualidade de Dados, com a variação contra o mês anterior e os índices de resolução (IR), confiabilidade (IC) e abrangência (IA). Meta: ${numero(d.metas.iqd)}. O domínio vem da família no mapa de domínios.` }),
      tabelaIqfQualidade(d)));
}

function indicadoresQualidade(d) {
  if (!d.indicadores.length) {
    return h("p", { class: "vazio", text: "Nenhum indicador com dado no período: a PCM, o IQD e os logs do MQD e do FVP ainda não foram coletados." });
  }
  return h("div", { class: "indicadores auto indicadores-conformidade" },
    ...d.indicadores.map((ind) => {
      const contagem = ind.formato === "contagem";
      const meta = contagem ? "Meta: nenhuma" : `Meta: ${numero(ind.meta)}${ind.formato === "percentual" ? "%" : ""}`;
      const referencia = ind.mes ? ` · ${mesDoVeredito(ind.mes)}` : "";
      const contra = ind.mes_anterior ? `contra ${mesDoVeredito(ind.mes_anterior)}` : ind.comparacao;
      const variacao = typeof ind.variacao === "number"
        ? `${variacaoConformidade(contagem ? ind.variacao : ind.variacao / 100, !contagem)} ${contra}`
        : `Sem dado ${contra ? contra.replace(/^contra /, "de ") : "anterior"} para comparar`;
      return indicadorConformidade({
        rotulo: ind.rotulo, valor: valorQualidade(ind.valor, ind.formato), faixa: ind.faixa, dica: ind.dica,
        linhas: [meta + referencia, variacao, ...(ind.detalhes || [])],
      });
    }));
}

function seloSituacaoQualidade(r) {
  return h("span", { class: `selo situacao-qualidade situacao-${r.situacao}`,
    title: r.motivos.length ? r.motivos.join("; ") : "Nenhuma pendência no período",
    text: SITUACAO_QUALIDADE[r.situacao] || r.situacao });
}

function celulaPcmQualidade(v, meta) {
  if (typeof v !== "number") return h("td", { class: "num", text: "—", title: "Rota sem reporte da PCM no período" });
  return celulaFaixaConformidade(percentualConformidade(v / 100), v < meta ? "vermelho" : "verde",
    `${percentualConformidade(v / 100)} dos reportes no prazo; meta ${numero(meta)}%`);
}

function tabelaRotasQualidade(d) {
  if (!d.rotas.length) return h("p", { class: "vazio", text: "Nenhuma rota com PCM ou falha de campo no período." });
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela" },
      h("thead", null, h("tr", null,
        h("th", { text: "Rota" }), h("th", { text: "Família" }), h("th", { text: "Domínio" }),
        h("th", { class: "num", text: "PCM D+1" }), h("th", { class: "num", text: "PCM D+7" }),
        h("th", { class: "num", text: "Falhas MQD" }), h("th", { class: "num", text: "Falhas FVP" }),
        h("th", { text: "Situação", title: d.regra_situacao }))),
      h("tbody", null, ...d.rotas.map((r) => h("tr", null,
        h("td", { class: "celula-rota", text: r.rota }),
        h("td", { text: r.familia || "—" }),
        h("td", { text: r.dominio_nome }),
        celulaPcmQualidade(r.pcm_d1, d.metas.d1),
        celulaPcmQualidade(r.pcm_d7, d.metas.d7),
        h("td", { class: `num${r.falhas_mqd ? " texto-alerta" : ""}`, text: numero(r.falhas_mqd) }),
        h("td", { class: "num", text: numero(r.falhas_fvp) }),
        h("td", null, seloSituacaoQualidade(r)))))));
}

/* A incidência por domínio: uma barra por domínio, dividida pelas categorias. */
function incidenciaQualidade(d) {
  if (!d.incidencia.length) return null;
  const maior = Math.max(...d.incidencia.map((x) => x.total));
  const categorias = Object.entries(d.categorias);
  return h("div", { class: "incidencia-qualidade" },
    h("h3", { text: "Incidência por domínio" }),
    h("ul", { class: "legenda-qualidade", "aria-hidden": "true" },
      ...categorias.map(([id, nome]) => h("li", null, h("span", { class: `amostra categoria-${id}` }), nome))),
    h("ul", { class: "barras-qualidade" },
      ...d.incidencia.map((x) => {
        const descricao = categorias.filter(([id]) => x[id]).map(([id, nome]) => `${numero(x[id])} ${nome.toLowerCase()}`).join(", ");
        return h("li", { title: `${x.nome}: ${plural(x.total, "campo com falha", "campos com falha")} (${descricao})` },
          h("span", { class: "barra-rotulo", text: x.nome }),
          h("span", { class: "barra-trilho" },
            h("span", { class: "barra-total", style: `width: ${(100 * x.total) / maior}%` },
              ...categorias.filter(([id]) => x[id]).map(([id]) =>
                h("span", { class: `barra-parte categoria-${id}`, style: `flex-grow: ${x[id]}` })))),
          h("span", { class: "barra-valor", text: numero(x.total) }));
      })));
}

function tabelaCamposQualidade(d) {
  if (!d.campos.length) return h("p", { class: "vazio", text: "Nenhum campo com falha no período." });
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela" },
      h("thead", null, h("tr", null,
        h("th", { text: "Campo" }), h("th", { text: "Rota" }), h("th", { text: "Categoria" }),
        h("th", { class: "num", text: "Ocorrências" }), h("th", { class: "num", text: "Abertas" }),
        h("th", { text: "Fonte" }), h("th", { text: "Domínio" }))),
      h("tbody", null, ...d.campos.map((c) => h("tr", null,
        h("td", { class: "celula-rota", text: c.campo, title: c.erro }),
        h("td", { class: "celula-rota", text: c.rota }),
        h("td", null, h("span", { class: `selo categoria-${c.categoria}`, text: c.categoria_nome })),
        h("td", { class: "num", text: numero(c.ocorrencias) }),
        h("td", { class: `num${c.abertos ? " texto-alerta" : ""}`, text: `${numero(c.abertos)} de ${numero(c.incidentes)}` }),
        h("td", { text: c.origens.map((o) => o.toUpperCase()).join(", ") }),
        h("td", { text: c.dominio_nome }))))));
}

function tabelaIqfQualidade(d) {
  const grupos = d.iqf.grupos || [];
  if (!grupos.length) return h("p", { class: "vazio", text: "Sem IQF publicado até o fim do período." });
  const indice = (v) => (typeof v === "number" ? v.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "—");
  const linhas = [];
  for (const g of grupos) {
    linhas.push(h("tr", { class: "linha-grupo" }, h("th", { colspan: "9", scope: "colgroup", text: g.nome })));
    for (const f of g.familias) {
      linhas.push(h("tr", null,
        h("th", { scope: "row", class: "celula-familia", text: f.familia }),
        celulaFaixaConformidade(indice(f.iqf), f.faixa, f.conforme ? "Conforme no mês" : "Não conforme no mês"),
        h("td", { class: "num", text: typeof f.variacao === "number" ? variacaoConformidade(f.variacao / 100, true) : "—" }),
        h("td", { class: "num", text: indice(f.ir) }),
        h("td", { class: "num", text: indice(f.ic) }),
        h("td", { class: "num", text: indice(f.ia) }),
        h("td", { class: "num", text: numero(f.requisicoes) }),
        h("td", { class: "num", text: numero(f.requisicoes_com_erro) }),
        h("td", { class: "num", text: numero(f.tickets_abertos) })));
    }
  }
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela mapa-calor" },
      h("thead", null, h("tr", null,
        h("th", { text: "Família" }), h("th", { class: "num", text: "IQF" }), h("th", { class: "num", text: "Variação" }),
        h("th", { class: "num", text: "IR" }), h("th", { class: "num", text: "IC" }), h("th", { class: "num", text: "IA" }),
        h("th", { class: "num", text: "Requisições" }), h("th", { class: "num", text: "Com erro" }),
        h("th", { class: "num", text: "Tickets abertos" }))),
      h("tbody", null, ...linhas)));
}
