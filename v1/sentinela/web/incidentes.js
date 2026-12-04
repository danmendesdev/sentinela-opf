"use strict";

/* ---------- Incidentes e recorrência (#59) ----------
   "#/incidentes", aba Visão: os incidentes do Sentinela, os chamados do Service Desk e os incidentes do ServiceNow,
   pelo GET /api/incidentes/visao com o período, o domínio, a BU e a squad dos filtros globais (#56). Os indicadores
   com a variação contra o período anterior, o funil das classes, a evolução mensal empilhada por classe e os
   principais incidentes abertos (os mais antigos). As outras abas (Problemas, Incidentes e A triar) ficam em
   problemas.js.
   Usa os utilitários de app.js (h, $, requisitar, exigirOk, mostrarErro, protegido, numero, plural, formatarDataHora
   e mesDoVeredito), filtrosGlobais de portal.js e, de conformidade.js, percentualConformidade, variacaoConformidade e
   indicadorConformidade. */

const telaVisaoIncidentes = { dados: null, consulta: 0, endereco: null };

function abrirVisaoIncidentes() {
  const filtros = filtrosGlobais();
  const params = new URLSearchParams();
  for (const chave of ["periodo", "dominio", "bu", "squad"]) if (filtros[chave]) params.set(chave, filtros[chave]);
  const endereco = `/api/incidentes/visao?${params}`;
  if (telaVisaoIncidentes.dados && telaVisaoIncidentes.endereco === endereco) protegido(renderizarVisaoIncidentes);
  else $("iv-situacao").textContent = "Carregando…";
  carregarVisaoIncidentes(endereco);
}

async function carregarVisaoIncidentes(endereco) {
  const consulta = ++telaVisaoIncidentes.consulta;
  let dados;
  try {
    dados = exigirOk(await requisitar(endereco));
  } catch (e) {
    if (consulta !== telaVisaoIncidentes.consulta) return;
    mostrarErro(e);
    if (telaVisaoIncidentes.endereco !== endereco) $("iv-situacao").textContent = "Dados indisponíveis";
    return;
  }
  if (consulta !== telaVisaoIncidentes.consulta) return;
  Object.assign(telaVisaoIncidentes, { dados, endereco });
  protegido(renderizarVisaoIncidentes);
}

/* 1,5 → "1,5 dia(s)"; o percentual vem de 0 a 100. */
function diasVisaoIncidentes(v) {
  const texto = v.toLocaleString("pt-BR", { maximumFractionDigits: 1 });
  return `${texto} ${v === 1 ? "dia" : "dias"}`;
}

function valorVisaoIncidentes(v, formato) {
  if (typeof v !== "number") return "—";
  if (formato === "contagem") return numero(v);
  if (formato === "dias") return diasVisaoIncidentes(v);
  return percentualConformidade(v / 100, 1);
}

function variacaoVisaoIncidentes(ind) {
  if (typeof ind.variacao !== "number") return `Sem dado ${ind.comparacao.replace(/^contra os /, "dos ")} para comparar`;
  if (ind.formato === "percentual") return `${variacaoConformidade(ind.variacao / 100, true, 1)} ${ind.comparacao}`;
  if (ind.formato === "contagem") return `${variacaoConformidade(ind.variacao, false)} ${ind.comparacao}`;
  const sinal = ind.variacao > 0 ? "+" : ind.variacao < 0 ? "−" : "±";
  return `${sinal}${diasVisaoIncidentes(Math.abs(ind.variacao))} ${ind.comparacao}`;
}

function renderizarVisaoIncidentes() {
  const d = telaVisaoIncidentes.dados;
  if (!d) return;
  const partes = [`Período de ${formatarDataHora(d.inicio).slice(0, 10)} a ${formatarDataHora(d.fim).slice(0, 10)}`];
  if (d.fontes.chamados_desde) partes.push(`chamados desde ${mesDoVeredito(d.fontes.chamados_desde.slice(0, 7))}`);
  if (d.fontes.servicenow_exemplo) partes.push("ServiceNow com dado de exemplo");
  $("iv-situacao").textContent = partes.join(" · ");
  // o aviso pode faltar, e o replaceChildren escreveria "null"
  $("iv-conteudo").replaceChildren(...[
    avisoFiltroVisaoIncidentes(d),
    h("div", { class: "indicadores auto indicadores-conformidade" },
      ...d.indicadores.map((ind) => indicadorConformidade({
        rotulo: ind.rotulo, valor: valorVisaoIncidentes(ind.valor, ind.formato), faixa: ind.faixa, dica: ind.dica,
        linhas: [variacaoVisaoIncidentes(ind), ...(ind.detalhes || [])],
      }))),
    h("section", { class: "painel" },
      h("h2", { text: "Classificação" }),
      h("p", { class: "nota", text: "Os incidentes ativos no período, pela classe: o tipo da detecção, a categoria do chamado ou o título, pelo mapa em config/classificacao_incidentes.yaml. O que não casa com nenhuma regra fica em Outras." }),
      funilVisaoIncidentes(d)),
    h("section", { class: "painel" },
      h("h2", { text: "Evolução mensal" }),
      h("p", { class: "nota", text: "Os incidentes abertos em cada um dos últimos 12 meses, empilhados pela classe. Respeita o domínio, a BU e a squad, não o período." }),
      evolucaoVisaoIncidentes(d)),
    h("section", { class: "painel" },
      h("h2", { text: "Principais incidentes" }),
      h("p", { class: "nota", text: `Os abertos há mais tempo${d.total_abertos > d.principais.length ? ` (${d.principais.length} de ${numero(d.total_abertos)})` : ""}. O responsável é a squad da rota, da API ou da família citada, pelo mapa de domínios; no chamado, a família vem do texto dele.` }),
      tabelaPrincipaisVisaoIncidentes(d)),
  ].filter(Boolean));
}

function avisoFiltroVisaoIncidentes(d) {
  const avisos = [];
  if (d.fora_do_filtro.sem_dominio) {
    avisos.push(`${plural(d.fora_do_filtro.sem_dominio, "incidente ativo no período ficou", "incidentes ativos no período ficaram")} de fora do filtro de domínio por não ter domínio`);
  }
  if (d.fora_do_filtro.sem_responsavel) {
    avisos.push(`${plural(d.fora_do_filtro.sem_responsavel, "ficou", "ficaram")} de fora do filtro de BU ou squad por não ter responsável`);
  }
  if (!avisos.length) return null;
  return h("p", { class: "nota aviso-filtro", text: `${avisos.join("; ")}.` });
}

function funilVisaoIncidentes(d) {
  const todas = d.funil[0];
  if (!todas.total) return h("p", { class: "vazio", text: "Nenhum incidente ativo no período." });
  return h("ul", { class: "barras-qualidade funil-incidentes" },
    ...d.funil.map((x) => h("li", { title: `${x.nome}: ${plural(x.total, "incidente", "incidentes")}` },
      h("span", { class: "barra-rotulo", text: x.nome }),
      h("span", { class: "barra-trilho" },
        h("span", { class: "barra-total", style: `width: ${(100 * x.total) / todas.total}%` },
          h("span", { class: `barra-parte classe-${x.id}`, style: "flex-grow: 1" }))),
      h("span", { class: "barra-valor", text: numero(x.total) }),
      h("span", { class: "funil-pct", text: typeof x.pct === "number" ? percentualConformidade(x.pct / 100, 1) : "—" }))));
}

function evolucaoVisaoIncidentes(d) {
  const { meses, series } = d.evolucao;
  const totais = meses.map((_, k) => series.reduce((soma, s) => soma + s.valores[k], 0));
  const maior = Math.max(0, ...totais);
  if (!maior) return h("p", { class: "vazio", text: "Nenhum incidente aberto nos últimos 12 meses." });
  return h("div", { class: "evolucao-incidentes" },
    h("ul", { class: "legenda-qualidade", "aria-hidden": "true" },
      ...series.map((s) => h("li", null, h("span", { class: `amostra classe-${s.id}` }), s.nome))),
    h("div", { class: "colunas-incidentes", role: "list" },
      ...meses.map((mes, k) => {
        const descricao = series.filter((s) => s.valores[k]).map((s) => `${numero(s.valores[k])} ${s.nome.toLowerCase()}`).join(", ");
        return h("div", { class: "coluna-incidentes", role: "listitem",
          title: `${mesDoVeredito(mes)}: ${plural(totais[k], "incidente", "incidentes")}${descricao ? ` (${descricao})` : ""}` },
          h("span", { class: "coluna-total", text: numero(totais[k]) }),
          h("span", { class: "coluna-trilho" },
            h("span", { class: "coluna-pilha", style: `height: ${(100 * totais[k]) / maior}%` },
              ...series.filter((s) => s.valores[k]).map((s) =>
                h("span", { class: `barra-parte classe-${s.id}`, style: `flex-grow: ${s.valores[k]}` })))),
          h("span", { class: "coluna-mes", text: mesDoVeredito(mes, true) }));
      })));
}

function tabelaPrincipaisVisaoIncidentes(d) {
  if (!d.principais.length) return h("p", { class: "vazio", text: "Nenhum incidente aberto." });
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela" },
      h("thead", null, h("tr", null,
        h("th", { text: "Ticket" }), h("th", { text: "Fonte" }), h("th", { text: "Causa" }), h("th", { text: "Classe" }),
        h("th", { text: "Responsável" }), h("th", { text: "Domínio" }), h("th", { class: "num", text: "Aging" }),
        h("th", { text: "Status" }))),
      h("tbody", null, ...d.principais.map((p) => h("tr", null,
        h("td", null, p.link ? h("a", { href: p.link, text: p.ticket }) : p.ticket),
        h("td", null, p.fonte_nome, p.exemplo ? h("span", { class: "selo", text: "exemplo" }) : null),
        h("td", { class: "celula-causa", text: p.causa, title: p.titulo }),
        h("td", null, h("span", { class: `selo classe-incidente classe-${p.classe}`, text: p.classe_nome })),
        h("td", { text: p.squad || "—", title: p.bu ? `BU: ${p.bu}` : "Sem responsável no mapa de domínios" }),
        h("td", { text: p.dominio_nome }),
        h("td", { class: "num", text: diasVisaoIncidentes(p.aging), title: `Aberto em ${formatarDataHora(p.aberto_em).slice(0, 10)}` }),
        h("td", { text: p.status }))))));
}
