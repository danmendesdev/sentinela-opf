"use strict";

/* ---------- Visão executiva do time (#62) ----------
   "#/": o panorama num olhar pelo GET /api/executiva, com o período (a distância da comparação) e o domínio dos
   filtros globais (#56). Os seis indicadores, cada um com a variação contra o período anterior e o clique para a tela
   de origem; a saúde geral da plataforma (o resumo do Monitoramento BACEN e a completude das fontes, que continua
   desenhada pelo app.js com o GET /api/resumo); e as prioridades do trimestre, os itens abertos por frente.
   Usa os utilitários de app.js (h, $, requisitar, exigirOk, mostrarErro, protegido, numero, plural e mesDoVeredito),
   filtrosGlobais e comFiltrosGlobais de portal.js e variacaoConformidade de conformidade.js. */

const telaExecutiva = { dados: null, consulta: 0, endereco: null };

const SITUACAO_BACEN = { C: "Conforme", NC: "Não conforme", atencao: "Em atenção", sem: "Sem situação" };

function abrirExecutiva() {
  const filtros = filtrosGlobais();
  const params = new URLSearchParams();
  if (filtros.periodo) params.set("periodo", filtros.periodo);
  if (filtros.dominio) params.set("dominio", filtros.dominio);
  const endereco = `/api/executiva?${params}`;
  if (telaExecutiva.dados && telaExecutiva.endereco === endereco) protegido(desenharVisaoExecutiva);
  else $("e-situacao").textContent = "Carregando os indicadores…";
  carregarExecutiva(endereco);
}

async function carregarExecutiva(endereco) {
  const consulta = ++telaExecutiva.consulta;
  let dados;
  try {
    dados = exigirOk(await requisitar(endereco));
  } catch (e) {
    if (consulta !== telaExecutiva.consulta) return;
    mostrarErro(e);
    if (telaExecutiva.endereco !== endereco) $("e-situacao").textContent = "Indicadores indisponíveis";
    return;
  }
  if (consulta !== telaExecutiva.consulta) return;
  Object.assign(telaExecutiva, { dados, endereco });
  protegido(desenharVisaoExecutiva);
}

function desenharVisaoExecutiva() {
  const d = telaExecutiva.dados;
  if (!d) return;
  $("e-situacao").textContent = "";
  $("e-indicadores").replaceChildren(
    h("div", { class: "indicadores auto indicadores-executiva" }, ...d.indicadores.map(indicadorExecutivo)));
  $("e-bacen").replaceChildren(...bacenExecutivo(d.bacen, d.dominio));
  $("e-prioridades").replaceChildren(...prioridadesExecutiva(d.prioridades));
}

/* A variação contra o período anterior, na cor da tendência quando o indicador tem um sentido melhor; sem ela, o
   porquê (sem retrato ainda, retrato de exemplo). */
function variacaoExecutiva(ind) {
  if (typeof ind.variacao !== "number") return h("div", { class: "nota", text: ind.comparacao });
  const cor = ind.tendencia === "melhor" ? " tendencia melhorou" : ind.tendencia === "pior" ? " tendencia piorou" : "";
  return h("div", { class: `nota${cor}`, text: `${variacaoConformidade(ind.variacao, false)} ${ind.comparacao}` });
}

function indicadorExecutivo(ind) {
  return h("a", {
    class: `indicador indicador-conformidade indicador-executivo faixa-${ind.faixa || "sem"}`,
    href: comFiltrosGlobais(ind.link), title: ind.dica,
  },
  h("div", { class: "rotulo" }, ind.rotulo, ind.exemplo ? h("span", { class: "selo exemplo", text: "exemplo" }) : null),
  h("div", { class: "valor", text: ind.valor == null ? "—" : numero(ind.valor) }),
  variacaoExecutiva(ind),
  ...(ind.detalhes || []).map((texto) => h("div", { class: "nota", text: texto })));
}

/* O resumo do Monitoramento BACEN: quantos itens estão conformes hoje, o último mês apurado, a prévia e um selo por
   item, agrupado pelo escopo, que abre o item do manual. A matriz inteira fica na Conformidade. */
function bacenExecutivo(b, dominio) {
  const total = b.itens.length;
  if (!total) {
    return [h("h3", { text: "Monitoramento BACEN" }),
      h("p", { class: "vazio", text: "O Painel Consolidador ainda não foi lido." })];
  }
  const escopos = [];
  for (const item of b.itens) {
    let grupo = escopos.find((g) => g.escopo === item.escopo);
    if (!grupo) escopos.push(grupo = { escopo: item.escopo, itens: [] });
    grupo.itens.push(item);
  }
  const selo = (i) => {
    const situacao = SITUACAO_BACEN[i.situacao] ? i.situacao : "sem";
    const previa = i.previa ? ` · prévia: ${SITUACAO_BACEN[i.previa] || i.previa}` : "";
    return h("a", {
      class: `selo-bacen situacao-${situacao.toLowerCase()}`, href: `#/manual/${encodeURIComponent(i.codigo)}`,
      title: `${i.codigo} · ${i.nome}: ${SITUACAO_BACEN[situacao]} hoje${previa}`, text: i.codigo,
    });
  };
  const notas = [];
  if (b.ultimo_mes) notas.push(`Último mês apurado (${mesDoVeredito(b.ultimo_mes)}): ${b.ultimo_mes_conformes} de ${b.ultimo_mes_avaliados} conformes.`);
  if (b.previa_mes && b.previa_avaliados) notas.push(`Prévia de ${mesDoVeredito(b.previa_mes)}: ${plural(b.previa_conformes, "conforme", "conformes")} e ${plural(b.previa_nao_conformes, "não conforme", "não conformes")}, de ${b.previa_avaliados}.`);
  if (dominio) notas.push("O Monitoramento BACEN não tem quebra por domínio: vale para o Dream Bank inteiro.");
  return [
    h("h3", { text: "Monitoramento BACEN" }),
    h("div", { class: "fontes-titulo" },
      h("span", { class: "placar-titulo", text: `${b.conformes} de ${total} itens conformes hoje` }),
      b.nao_conformes ? h("span", { class: "placar-nota", text: plural(b.nao_conformes, "não conforme", "não conformes") }) : null),
    ...notas.map((texto) => h("p", { class: "placar-nota", text: texto })),
    h("div", { class: "escopos-bacen" }, ...escopos.map((g) => h("div", { class: "escopo-bacen" },
      h("span", { class: "escopo-bacen-nome", text: g.escopo }),
      h("div", { class: "escopo-bacen-itens" }, ...g.itens.map(selo))))),
    h("a", { class: "link-mais", href: comFiltrosGlobais(b.link), text: "Matriz completa na Conformidade →" }),
  ];
}

/* As frentes, cada uma com o total e as partes; a parte zerada fica apagada e sem link. */
function prioridadesExecutiva(p) {
  const fim = `${p.fim.slice(8, 10)}/${p.fim.slice(5, 7)}/${p.fim.slice(0, 4)}`;
  const nota = `Os itens abertos de cada frente, com os prazos da agenda até ${fim}, o fim do ${p.trimestre}.`
    + (p.sem_manual ? " Com o filtro de domínio, os itens do Manual de Monitoramento ficam de fora: eles não têm domínio." : "");
  return [
    h("p", { class: "nota", text: nota }),
    h("div", { class: "grade-prioridades" }, ...p.frentes.map((f) => h("section", { class: "placar frente-prioridade" },
      h("a", { class: "frente-cabeca", href: comFiltrosGlobais(f.link) },
        h("span", { class: "frente-nome", text: f.nome }), h("span", { class: "frente-total", text: numero(f.total) })),
      h("ul", { class: "frente-partes" }, ...f.partes.map((x) => h("li", { class: x.total ? null : "zerada" },
        x.total ? h("a", { href: comFiltrosGlobais(x.link), text: `${numero(x.total)} ${x.texto}` }) : `0 ${x.texto}`)))))),
  ];
}
