"use strict";

/* ---------- Agenda e roadmap regulatório (#60) ----------
   "#/agenda": os prazos regulatórios pelo GET /api/agenda, com o período (o horizonte, para trás e para frente de
   hoje) e o domínio dos filtros globais (#56). Os indicadores, a linha do tempo dos prazos (os vencidos, por mês e os
   sem data), a tabela das demandas regulatórias (os marcos dos informes) e os riscos em tratamento.
   Usa os utilitários de app.js (h, $, requisitar, exigirOk, mostrarErro, protegido, numero, plural e mesDoVeredito),
   filtrosGlobais de portal.js e indicadorConformidade de conformidade.js. */

const telaAgenda = { dados: null, consulta: 0, endereco: null, semVerificacao: false };

function abrirAgenda() {
  const filtros = filtrosGlobais();
  const params = new URLSearchParams();
  for (const chave of ["periodo", "dominio"]) if (filtros[chave]) params.set(chave, filtros[chave]);
  const endereco = `/api/agenda?${params}`;
  if (telaAgenda.dados && telaAgenda.endereco === endereco) protegido(renderizarAgenda);
  else $("ag-situacao").textContent = "Carregando…";
  carregarAgenda(endereco);
}

async function carregarAgenda(endereco) {
  const consulta = ++telaAgenda.consulta;
  let dados;
  try {
    dados = exigirOk(await requisitar(endereco));
  } catch (e) {
    if (consulta !== telaAgenda.consulta) return;
    mostrarErro(e);
    if (telaAgenda.endereco !== endereco) $("ag-situacao").textContent = "Dados indisponíveis";
    return;
  }
  if (consulta !== telaAgenda.consulta) return;
  Object.assign(telaAgenda, { dados, endereco });
  protegido(renderizarAgenda);
}

/* "2026-11-24" → "24/11/2026". */
function diaAgenda(iso) {
  return iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}` : "—";
}

/* D-N antes do prazo, "Hoje" no dia e "vencido há N dias" depois. */
function contagemAgenda(dias) {
  if (typeof dias !== "number") return "";
  if (dias > 0) return `D-${dias}`;
  if (dias === 0) return "Hoje";
  return `vencido há ${plural(-dias, "dia", "dias")}`;
}

function seloContagemAgenda(dias) {
  if (typeof dias !== "number") return null;
  const classe = dias < 0 ? "vencido" : dias < telaAgenda.dados.dias_em_risco ? "perto" : "longe";
  return h("span", { class: `contagem-agenda contagem-${classe}`, text: contagemAgenda(dias) });
}

function seloExemploAgenda(exemplo) {
  return exemplo ? h("span", { class: "selo", text: "exemplo", title: "Calculado com a massa de exemplo" }) : null;
}

function valorAgenda(ind) {
  if (typeof ind.valor !== "number") return "—";
  if (ind.formato === "dias") return `${ind.valor.toLocaleString("pt-BR", { maximumFractionDigits: 1 })} dias`;
  return numero(ind.valor);
}

function renderizarAgenda() {
  const d = telaAgenda.dados;
  if (!d) return;
  const partes = [`Horizonte de ${diaAgenda(d.inicio)} a ${diaAgenda(d.fim)}, mais os vencidos pendentes`,
    `marcos de ${plural(d.fontes.informes, "informe", "informes")}`];
  if (d.fontes.producao === "exemplo") partes.push("versão em produção pelo catálogo interno de exemplo");
  if (d.fontes.producao === null) partes.push("sem o catálogo interno para conferir a versão em produção");
  if (d.fontes.archer === "exemplo") partes.push("Archer com dado de exemplo");
  $("ag-situacao").textContent = partes.join(" · ");
  $("ag-conteudo").replaceChildren(
    h("div", { class: "indicadores auto indicadores-conformidade" },
      ...d.indicadores.map((ind) => indicadorConformidade({
        rotulo: ind.rotulo, valor: valorAgenda(ind), faixa: ind.faixa, dica: ind.dica, linhas: ind.detalhes,
        selo: ind.exemplo ? "Exemplo" : null,
      }))),
    h("section", { class: "painel" },
      h("h2", { text: "Linha do tempo" }),
      h("p", { class: "nota", text: "Os prazos no horizonte e os vencidos que seguem pendentes: os marcos dos informes ainda não cumpridos, as entregas dos planos de adequação, as certificações e publicações pendentes e os prazos dos riscos." }),
      linhaDoTempoAgenda(d)),
    h("section", { class: "painel" },
      h("h2", { text: "Demandas regulatórias" }),
      h("p", { class: "nota", text: `Os marcos extraídos dos informes, juntos quando repetem a família, a versão e o prazo. Concluída quando a versão em produção no catálogo interno cumpre o marco; em andamento com mudança planejada no ServiceNow; em risco a menos de ${d.dias_em_risco} dias do prazo, sem mudança; atrasada com o prazo vencido e a versão atrás. O marco "a revisar" foi extraído sem a versão ou sem a família.` }),
      tabelaDemandasAgenda(d)),
    h("section", { class: "painel" },
      h("h2", { text: "Riscos em tratamento" }),
      h("p", { class: "nota", text: "Os riscos abertos do Sentinela (o prazo é o do incidente ou do problema aberto ligado mais urgente) e os do Archer que não estão encerrados. São de itens do Manual de Monitoramento e aparecem com qualquer domínio." }),
      tabelaRiscosAgenda(d)));
}

function grupoDoEventoAgenda(e) {
  if (!e.data) return "Sem data";
  if (e.dias < 0) return "Vencidos";
  return mesDoVeredito(e.data.slice(0, 7));
}

function linhaDoTempoAgenda(d) {
  if (!d.linha_do_tempo.length) return h("p", { class: "vazio", text: "Nenhum prazo no horizonte." });
  const grupos = new Map();
  for (const e of d.linha_do_tempo) {
    const nome = grupoDoEventoAgenda(e);
    if (!grupos.has(nome)) grupos.set(nome, []);
    grupos.get(nome).push(e);
  }
  const ordem = [...grupos.keys()].sort((a, b) => (a === "Vencidos" ? -1 : b === "Vencidos" ? 1 : 0));
  return h("div", { class: "linha-tempo-agenda" },
    ...ordem.map((nome) => h("section", { class: "grupo-agenda" },
      h("h3", { text: `${nome} (${numero(grupos.get(nome).length)})` }),
      h("ol", null, ...grupos.get(nome).map((e) => h("li", { class: `evento-agenda evento-${e.tipo}` },
        h("span", { class: "evento-data", text: diaAgenda(e.data) }),
        seloContagemAgenda(e.dias),
        h("span", { class: `selo tipo-agenda tipo-${e.tipo}`, text: e.tipo_nome }),
        e.link ? h("a", { class: "evento-titulo", href: e.link, text: e.titulo }) : h("span", { class: "evento-titulo", text: e.titulo }),
        h("span", { class: "evento-dominio", text: e.dominio_nome }),
        h("span", { class: `selo situacao-agenda situacao-${e.situacao}`, text: e.situacao_nome }),
        seloExemploAgenda(e.exemplo)))))));
}

function tabelaDemandasAgenda(d) {
  const ocultas = d.demandas.filter((x) => x.status === "sem_verificacao").length;
  const linhas = d.demandas.filter((x) => telaAgenda.semVerificacao || x.status !== "sem_verificacao");
  const alternar = ocultas ? h("label", { class: "nota alternar-agenda" },
    h("input", { type: "checkbox", id: "ag-sem-verificacao", checked: telaAgenda.semVerificacao }),
    ` Mostrar as ${plural(ocultas, "vencida sem verificação", "vencidas sem verificação")} (sem a família e a versão, ou sem a família em produção)`) : null;
  if (alternar) {
    alternar.querySelector("input").addEventListener("change", (ev) => {
      telaAgenda.semVerificacao = ev.target.checked;
      protegido(renderizarAgenda);
    });
  }
  if (!linhas.length) {
    return h("div", null, alternar, h("p", { class: "vazio", text: "Nenhuma demanda regulatória no horizonte." }));
  }
  return h("div", null, alternar,
    h("div", { class: "tabela-rolagem" },
      h("table", { class: "tabela" },
        h("thead", null, h("tr", null,
          h("th", { text: "Exigência" }), h("th", { text: "Versão" }), h("th", { text: "Alterações" }),
          h("th", { text: "Prazo" }), h("th", { text: "Domínio" }), h("th", { text: "Status" }))),
        h("tbody", null, ...linhas.map((x) => h("tr", null,
          h("td", { class: "celula-exigencia" },
            x.informe.url ? h("a", { href: x.informe.url, target: "_blank", rel: "noopener noreferrer", text: x.exigencia,
              title: `Informe${x.informe.numero ? ` nº ${x.informe.numero}` : ""} de ${diaAgenda(x.informe.data)}` }) : x.exigencia,
            x.revisar ? h("span", { class: "selo", text: "a revisar", title: "Extraído do informe sem a versão ou sem a família" }) : null),
          h("td", { text: [x.familia, x.versao].filter(Boolean).join(" ") || "—" }),
          h("td", null, x.alteracoes.length ? h("ul", { class: "lista-alteracoes" }, ...x.alteracoes.map((a) => h("li", { text: a }))) : "—"),
          h("td", { class: "celula-prazo" }, diaAgenda(x.prazo), " ", seloContagemAgenda(x.dias)),
          h("td", { text: x.dominio_nome }),
          h("td", null, h("span", { class: `selo situacao-agenda situacao-${x.status}`, text: x.status_nome, title: x.motivo }),
            seloExemploAgenda(x.exemplo))))))));
}

function tabelaRiscosAgenda(d) {
  if (!d.riscos.length) return h("p", { class: "vazio", text: "Nenhum risco em tratamento." });
  return h("div", { class: "tabela-rolagem" },
    h("table", { class: "tabela" },
      h("thead", null, h("tr", null,
        h("th", { text: "Referência" }), h("th", { text: "Fonte" }), h("th", { text: "Risco" }),
        h("th", { text: "Responsável" }), h("th", { text: "Prazo" }), h("th", { text: "Status" }))),
      h("tbody", null, ...d.riscos.map((r) => h("tr", null,
        h("td", null, r.link ? h("a", { href: r.link, text: r.referencia }) : r.referencia),
        h("td", null, r.fonte_nome, seloExemploAgenda(r.exemplo)),
        h("td", { class: "celula-causa", text: r.titulo }),
        h("td", { text: r.responsavel || "—" }),
        h("td", { class: "celula-prazo" }, diaAgenda(r.prazo), " ", seloContagemAgenda(r.dias)),
        h("td", null, h("span", { class: `selo situacao-agenda situacao-${r.situacao}`, text: r.status })))))));
}
