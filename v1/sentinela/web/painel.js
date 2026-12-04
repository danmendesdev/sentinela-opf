"use strict";

/* ---------- Painel do domínio (#63) ----------
   "#/dominio": o dia a dia de um domínio, de uma BU ou de uma squad pelo GET /api/painel-dominio, com os quatro
   filtros globais (#56). Sem domínio, BU nem squad, mostra os domínios para escolher. As abas (Visão do domínio, Minhas
   rotas, Qualidade do dado, Demandas regulatórias, Incidentes e Planos de ação) trocam sem buscar de novo, e a aba fica
   no endereço ("&aba=rotas") pelo history.replaceState, que não dispara o hashchange.
   Usa os utilitários de app.js (h, $, requisitar, exigirOk, mostrarErro, protegido, numero, plural, formatarDataHora e
   mesDoVeredito), filtrosGlobais e comFiltrosGlobais de portal.js, indicadorConformidade e percentualConformidade de
   conformidade.js, valorVisaoIncidentes, variacaoVisaoIncidentes e tabelaPrincipaisVisaoIncidentes de incidentes.js e
   diaAgenda e contagemAgenda de agenda.js. */

const telaPainelDominio = { dados: null, consulta: 0, endereco: null, aba: "visao" };

const ABAS_PAINEL_DOMINIO = {
  visao: "Visão do domínio", rotas: "Minhas rotas", qualidade: "Qualidade do dado", demandas: "Demandas regulatórias",
  incidentes: "Incidentes", planos: "Planos de ação",
};

function abrirPainelDominio() {
  const filtros = filtrosGlobais();
  const params = new URLSearchParams();
  for (const chave of ["periodo", "dominio", "bu", "squad"]) if (filtros[chave]) params.set(chave, filtros[chave]);
  const aba = consultaDoHash().get("aba");
  telaPainelDominio.aba = aba in ABAS_PAINEL_DOMINIO ? aba : "visao";
  const endereco = `/api/painel-dominio?${params}`;
  if (telaPainelDominio.dados && telaPainelDominio.endereco === endereco) protegido(desenharPainelDominio);
  else $("pd-situacao").textContent = "Carregando…";
  carregarPainelDominio(endereco);
}

async function carregarPainelDominio(endereco) {
  const consulta = ++telaPainelDominio.consulta;
  let dados;
  try {
    dados = exigirOk(await requisitar(endereco));
  } catch (e) {
    if (consulta !== telaPainelDominio.consulta) return;
    mostrarErro(e);
    if (telaPainelDominio.endereco !== endereco) $("pd-situacao").textContent = "Dados indisponíveis";
    return;
  }
  if (consulta !== telaPainelDominio.consulta) return;
  Object.assign(telaPainelDominio, { dados, endereco });
  protegido(desenharPainelDominio);
}

/* A aba fica no endereço sem disparar o hashchange (que buscaria tudo de novo). */
function trocarAbaPainel(aba) {
  telaPainelDominio.aba = aba;
  const [caminho] = location.hash.split("?");
  const params = consultaDoHash();
  if (aba === "visao") params.delete("aba");
  else params.set("aba", aba);
  const texto = params.toString();
  history.replaceState(null, "", `${caminho}${texto ? `?${texto}` : ""}`);
  protegido(desenharPainelDominio);
}

function seloExemploPainel(exemplo, titulo = "Calculado com a massa de exemplo") {
  return exemplo ? h("span", { class: "selo", text: "exemplo", title: titulo }) : null;
}

function seloSituacaoPainel(situacao, nome, titulo) {
  return h("span", { class: `selo situacao-painel situacao-${situacao}`, text: nome, title: titulo || "" });
}

function valorPainelDominio(ind) {
  if (typeof ind.valor !== "number") return "—";
  if (ind.formato === "percentual") return percentualConformidade(ind.valor / 100, 2);
  if (ind.formato === "ms") return `${numero(Math.round(ind.valor))} ms`;
  if (ind.formato === "indice") return ind.valor.toLocaleString("pt-BR", { maximumFractionDigits: 1 });
  return numero(ind.valor);
}

function tabelaPainel(colunas, linhas, vazio) {
  if (!linhas.length) return h("p", { class: "vazio", text: vazio });
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela" },
      h("thead", null, h("tr", null, ...colunas.map(([texto, classe]) => h("th", { class: classe || null, text: texto })))),
      h("tbody", null, ...linhas)));
}

function desenharPainelDominio() {
  const d = telaPainelDominio.dados;
  if (!d) return;
  if (!d.escopo) {
    $("pd-titulo").textContent = "Painel do domínio";
    $("pd-situacao").textContent = "Escolha um domínio, ou uma BU ou squad nos filtros acima.";
    $("pd-abas").replaceChildren();
    $("pd-conteudo").replaceChildren(escolhaPainelDominio(d));
    return;
  }
  $("pd-titulo").textContent = `Painel · ${d.escopo.titulo}`;
  const partes = [`Período de ${formatarDataHora(d.inicio).slice(0, 10)} a ${formatarDataHora(d.fim).slice(0, 10)}`,
    plural(d.escopo.rotas_no_mapa, "rota no mapa de domínios", "rotas no mapa de domínios")];
  if (d.escopo.por_responsavel && d.escopo.dominios.length) partes.push(`domínios: ${d.escopo.dominios.map((x) => x.nome).join(", ")}`);
  if (d.fontes.mapa === "exemplo") partes.push("responsáveis pelo catálogo interno de exemplo");
  if (d.fontes.dynatrace === "exemplo") partes.push("Dynatrace com dado de exemplo");
  $("pd-situacao").textContent = partes.join(" · ");
  const contagens = { rotas: d.rotas.length, demandas: d.demandas.length, incidentes: d.incidentes.total_abertos,
    planos: d.planos.length };
  $("pd-abas").replaceChildren(...Object.entries(ABAS_PAINEL_DOMINIO).map(([aba, nome]) => {
    const link = h("a", { class: `aba${aba === telaPainelDominio.aba ? " ativa" : ""}`, href: "#", "data-aba": aba },
      nome, aba in contagens ? h("span", { class: "aba-numero", text: contagens[aba] ? numero(contagens[aba]) : "" }) : null);
    if (aba === telaPainelDominio.aba) link.setAttribute("aria-current", "page");
    link.addEventListener("click", (ev) => { ev.preventDefault(); trocarAbaPainel(aba); });
    return link;
  }));
  const desenhar = { visao: visaoPainelDominio, rotas: rotasPainelDominio, qualidade: qualidadePainelDominio,
    demandas: demandasPainelDominio, incidentes: incidentesPainelDominio, planos: planosPainelDominio };
  $("pd-conteudo").replaceChildren(...desenhar[telaPainelDominio.aba](d).filter(Boolean));
}

function escolhaPainelDominio(d) {
  return h("div", { class: "grade-painel-dominio" }, ...d.dominios.map((x) => h("a", {
    class: "cartao-painel-dominio", href: comFiltrosGlobais(`#/dominio?dominio=${encodeURIComponent(x.id)}`),
  },
  h("strong", { text: x.nome }),
  h("span", { class: "nota", text: x.rotas ? `${plural(x.rotas, "rota", "rotas")} · ${plural(x.squads, "squad", "squads")}` : "Sem rota no mapa" }),
  seloExemploPainel(x.exemplo, "Squads pelo catálogo interno de exemplo"))));
}

/* ---------- Visão do domínio ---------- */

function visaoPainelDominio(d) {
  const c = d.contrato;
  return [
    h("div", { class: "indicadores auto indicadores-conformidade" },
      ...d.indicadores.map((ind) => indicadorConformidade({
        rotulo: ind.rotulo, valor: valorPainelDominio(ind), faixa: ind.faixa, dica: ind.dica, linhas: ind.detalhes,
        selo: ind.exemplo ? "Exemplo" : null,
      }))),
    h("section", { class: "painel" },
      h("h2", { text: "Cobertura do contrato" }),
      h("p", { class: "nota", text: "Os campos dos schemas do contrato no portal (a versão de referência de cada API do escopo), contra as falhas de campo dos logs do MQD e do FVP no período: ausente é o nulo crítico; divergente, o payload inválido ou a inconsistência. A aba Qualidade do dado traz cada contrato, com o cruzamento." }),
      c.contratos ? h("div", { class: "barra-contrato" },
        ...[["ok", "OK", c.ok], ["ausentes", "Ausentes", c.ausentes], ["divergentes", "Divergentes", c.divergentes]].map(
          ([classe, nome, valor]) => h("div", { class: `parte-contrato contrato-${classe}` },
            h("span", { class: "valor", text: numero(valor) }), h("span", { class: "nota", text: nome }))),
        h("div", { class: "parte-contrato" },
          h("span", { class: "valor", text: numero(c.campos) }),
          h("span", { class: "nota", text: `campos em ${plural(c.contratos, "contrato", "contratos")}` })))
        : h("p", { class: "vazio", text: "Nenhum contrato do portal nas APIs do escopo." })),
    h("section", { class: "painel" },
      h("h2", { text: "Agenda do domínio" }),
      h("p", { class: "nota", text: "Os próximos prazos da Agenda regulatória nos domínios do escopo." }),
      d.proximos_eventos.length ? h("ol", { class: "proximos-painel" }, ...d.proximos_eventos.map((e) => h("li", null,
        h("span", { class: "evento-data", text: diaAgenda(e.data) }),
        h("span", { class: "nota", text: contagemAgenda(e.dias) }),
        h("span", { class: `selo tipo-agenda tipo-${e.tipo}`, text: e.tipo_nome }),
        e.link ? h("a", { href: e.link, text: e.titulo }) : h("span", { text: e.titulo }),
        seloExemploPainel(e.exemplo))))
        : h("p", { class: "vazio", text: "Nenhum prazo à frente nos domínios do escopo." }),
      h("p", { class: "nota" }, h("a", { href: comFiltrosGlobais("#/agenda"), text: "Abrir a Agenda regulatória" }))),
  ];
}

/* ---------- Minhas rotas ---------- */

function rotasPainelDominio(d) {
  const regra = Object.entries(d.regra_situacao).map(([s, texto]) => h("li", null,
    seloSituacaoPainel(s, { em_risco: "Em risco", em_atencao: "Em atenção", ok: "OK", sem_medicao: "Sem medição" }[s]), ` ${texto}`));
  const pct = (v) => (typeof v === "number" ? percentualConformidade(v / 100, 2) : "—");
  return [h("section", { class: "painel" },
    h("h2", { text: "Minhas rotas" }),
    h("p", { class: "nota", text: `As rotas do escopo no mapa de domínios, mais as medidas no período pelo Dynatrace ou pela qualidade do dado. Disponibilidade e p95 do Dynatrace no período, ponderados pelas requisições (meta de ${d.meta_disponibilidade_texto}); qualidade pela tela Qualidade do dado; ocorrências são os incidentes abertos na rota.` }),
    h("ul", { class: "regra-painel" }, ...regra),
    tabelaPainel([["Rota"], ["Squad"], ["Disponibilidade", "num"], ["p95", "num"], ["Qualidade"], ["Ocorrências", "num"], ["Situação"]],
      d.rotas.map((r) => h("tr", null,
        h("td", { class: "celula-rota" }, h("code", { text: r.rota }),
          r.no_mapa ? null : h("span", { class: "selo", text: "fora do mapa", title: "Medida no período, sem linha no mapa de domínios" })),
        h("td", { text: r.squad || "—", title: r.componente ? `Componente: ${r.componente}` : "" }),
        h("td", { class: "num", text: pct(r.disponibilidade), title: r.requisicoes ? `${numero(r.requisicoes)} requisições` : "" }),
        h("td", { class: "num", text: typeof r.p95_ms === "number" ? `${numero(Math.round(r.p95_ms))} ms` : "—" }),
        h("td", null, r.qualidade ? h("span", { class: `selo situacao-${r.qualidade}`, text: r.qualidade_nome }) : "—"),
        h("td", { class: "num", text: numero(r.ocorrencias),
          title: Object.entries(r.ocorrencias_por_origem).map(([o, n]) => `${o}: ${n}`).join(" · ") }),
        h("td", null, seloSituacaoPainel(r.situacao, r.situacao_nome, r.motivos.join("; "))))),
      "Nenhuma rota no escopo."))];
}

/* ---------- Qualidade do dado ---------- */

function qualidadePainelDominio(d) {
  const q = d.qualidade;
  const indicadores = q.indicadores.length ? h("div", { class: "indicadores auto indicadores-conformidade" },
    ...q.indicadores.map((ind) => indicadorConformidade({
      rotulo: ind.rotulo, valor: typeof ind.valor !== "number" ? "—" : ind.formato === "percentual"
        ? percentualConformidade(ind.valor / 100, 1) : ind.formato === "indice"
          ? ind.valor.toLocaleString("pt-BR", { maximumFractionDigits: 1 }) : numero(ind.valor),
      faixa: ind.faixa, dica: ind.dica, linhas: ind.detalhes || [],
    }))) : null;
  return [
    indicadores,
    h("section", { class: "painel" },
      h("h2", { text: "Campos por contrato" }),
      h("p", { class: "nota", text: "Cada API do escopo na versão de referência do portal: os campos dos schemas, os ausentes (nulo crítico) e os divergentes (payload inválido ou inconsistência) nos logs do MQD e do FVP no período, e o cruzamento do contrato exposto com o do portal." }),
      tabelaPainel([["API"], ["Versão"], ["Campos", "num"], ["OK", "num"], ["Ausentes", "num"], ["Divergentes", "num"], ["Cruzamento"]],
        q.contratos.map((c) => h("tr", null,
          h("td", null, h("code", { text: c.api }), c.nome ? h("div", { class: "nota", text: c.nome }) : null),
          h("td", { text: c.versao || "—" }),
          h("td", { class: "num", text: c.campos == null ? "—" : numero(c.campos) }),
          h("td", { class: "num", text: c.ok == null ? "—" : numero(c.ok) }),
          h("td", { class: `num${c.ausentes ? " texto-vermelho" : ""}`, text: numero(c.ausentes) }),
          h("td", { class: `num${c.divergentes ? " texto-amarelo" : ""}`, text: numero(c.divergentes) }),
          h("td", null, c.cruzamento ? h("span", { class: `selo situacao-${c.cruzamento}`, text: c.cruzamento === "conforme" ? "Conforme" : "Não conforme", title: c.motivos.join("\n") }) : "—",
            seloExemploPainel(c.cruzamento && d.fontes.cruzamento === "exemplo")))),
        "Nenhuma API do escopo.")),
    h("section", { class: "painel" },
      h("h2", { text: "Campos de maior impacto" }),
      h("p", { class: "nota", text: `As falhas de campo do período, as abertas e as de mais ocorrências primeiro${q.campos_total > q.campos.length ? ` (${q.campos.length} de ${numero(q.campos_total)})` : ""}.` }),
      tabelaPainel([["Rota"], ["Campo"], ["Categoria"], ["Ocorrências", "num"], ["Abertas", "num"]],
        q.campos.map((c) => h("tr", null,
          h("td", { class: "celula-rota" }, h("code", { text: c.rota })),
          h("td", null, h("code", { text: c.campo }), h("div", { class: "nota", text: c.erro })),
          h("td", { text: c.categoria_nome }),
          h("td", { class: "num", text: numero(c.ocorrencias) }),
          h("td", { class: "num", text: numero(c.abertos) }))),
        "Nenhuma falha de campo no período.")),
    h("section", { class: "painel" },
      h("h2", { text: `IQD e IQF${q.mes_iqf ? ` · ${mesDoVeredito(q.mes_iqf)}` : ""}` }),
      h("p", { class: "nota", text: "O IQF das famílias do escopo no mês publicado mais recente do Motor de Qualidade de Dados." }),
      tabelaPainel([["Família"], ["IQF", "num"], ["Variação", "num"], ["Requisições", "num"], ["Com erro", "num"], ["Situação"]],
        q.iqf.map((f) => h("tr", null,
          h("td", { text: f.familia }),
          h("td", { class: "num", text: f.iqf.toLocaleString("pt-BR", { maximumFractionDigits: 2 }) }),
          h("td", { class: "num", text: typeof f.variacao === "number" ? variacaoConformidade(f.variacao, false, 2) : "—" }),
          h("td", { class: "num", text: f.requisicoes == null ? "—" : numero(f.requisicoes) }),
          h("td", { class: "num", text: f.requisicoes_com_erro == null ? "—" : numero(f.requisicoes_com_erro) }),
          h("td", null, h("span", { class: `selo situacao-${f.conforme ? "conforme" : "nao_conforme"}`, text: f.conforme ? "Conforme" : "Não conforme" })))),
        "Sem IQF publicado das famílias do escopo.")),
  ];
}

/* ---------- Demandas, incidentes e planos ---------- */

function demandasPainelDominio(d) {
  return [h("section", { class: "painel" },
    h("h2", { text: "Demandas regulatórias" }),
    h("p", { class: "nota" }, "A tabela da Agenda regulatória nos domínios do escopo, no horizonte do período. ",
      h("a", { href: comFiltrosGlobais("#/agenda"), text: "Abrir a Agenda" })),
    tabelaPainel([["Exigência"], ["Versão"], ["Prazo"], ["Domínio"], ["Status"]],
      d.demandas.map((x) => h("tr", null,
        h("td", { class: "celula-exigencia" }, x.informe.url
          ? h("a", { href: x.informe.url, target: "_blank", rel: "noopener noreferrer", text: x.exigencia }) : x.exigencia),
        h("td", { text: [x.familia, x.versao].filter(Boolean).join(" ") || "—" }),
        h("td", { class: "celula-prazo" }, diaAgenda(x.prazo), " ", h("span", { class: "nota", text: contagemAgenda(x.dias) })),
        h("td", { text: x.dominio_nome }),
        h("td", null, h("span", { class: `selo situacao-agenda situacao-${x.status}`, text: x.status_nome, title: x.motivo }),
          seloExemploPainel(x.exemplo)))),
      "Nenhuma demanda regulatória no horizonte."))];
}

function incidentesPainelDominio(d) {
  const inc = d.incidentes;
  return [
    h("div", { class: "indicadores auto indicadores-conformidade" },
      ...inc.indicadores.map((ind) => indicadorConformidade({
        rotulo: ind.rotulo, valor: valorVisaoIncidentes(ind.valor, ind.formato), faixa: ind.faixa, dica: ind.dica,
        linhas: [variacaoVisaoIncidentes(ind), ...(ind.detalhes || [])],
      }))),
    h("section", { class: "painel" },
      h("h2", { text: "Principais incidentes abertos" }),
      h("p", { class: "nota" }, `Os abertos há mais tempo, pelo resumo da tela Incidentes com os mesmos filtros${inc.total_abertos > inc.principais.length ? ` (${inc.principais.length} de ${numero(inc.total_abertos)})` : ""}. `,
        h("a", { href: comFiltrosGlobais("#/incidentes"), text: "Abrir Incidentes" })),
      tabelaPrincipaisVisaoIncidentes(inc)),
  ];
}

function planosPainelDominio(d) {
  return [h("section", { class: "painel" },
    h("h2", { text: "Planos de ação" }),
    h("p", { class: "nota", text: `As ações em aberto dos itens do Manual de Monitoramento em que o escopo tem ocorrência aberta${d.itens_do_escopo.length ? ` (${d.itens_do_escopo.join(", ")})` : ""}: as entregas pendentes ou atrasadas dos planos de adequação, com o progresso do plano, e os riscos do Sentinela e do Archer.` }),
    tabelaPainel([["Ação"], ["Fonte"], ["Responsável"], ["Prazo"], ["Status"], ["Progresso", "num"]],
      d.planos.map((a) => h("tr", null,
        h("td", { class: "celula-causa" }, a.link ? h("a", { href: a.link, text: a.referencia }) : a.referencia,
          h("div", { text: a.acao })),
        h("td", null, a.fonte_nome, seloExemploPainel(a.exemplo)),
        h("td", { text: a.responsavel || "—" }),
        h("td", { class: "celula-prazo", text: diaAgenda(a.prazo) }),
        h("td", null, h("span", { class: `selo situacao-agenda situacao-${a.situacao}`, text: a.situacao_nome })),
        h("td", { class: "num" }, a.progresso == null ? "—" : h("span", { title: a.progresso_texto, text: `${a.progresso}%` })))),
      "Nenhuma ação em aberto nos itens do escopo."))];
}
