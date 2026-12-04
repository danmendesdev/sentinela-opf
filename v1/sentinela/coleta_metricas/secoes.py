"""As seções da tela Coletas (#25): o formato comum da visão operacional e o histórico das sincronizações.

Cada coletor com a visão operacional devolve, em `visao_operacional(conn, agora)`, os próprios itens com a situação de
cada um. O QuickSight tem o desenho próprio na tela (dashboards, abas e visuais); os outros coletores montam a visão
com `visao(...)`, que a tela desenha sem conhecer a fonte:

- `rotulo_item`: o título da primeira coluna (Chamado, API, Informe, Painel...);
- `indicadores`: os números do topo da seção;
- `situacoes`: o texto, a classe do selo (ok, atencao, erro, neutro) e a dica de cada situação, na ordem do filtro e
  da lista (a que pede atenção vem primeiro);
- `colunas`: as outras colunas, com o tipo do valor (texto, numero, data, data_hora, codigo, situacao, link, lista);
- `itens`: id, nome, situação, erro, link (opcional) e um campo por coluna; `totais` conta os itens por situação;
- `detalhe`: se o item abre a própria tela, com a ficha e as tabelas que `item_operacional` acrescenta;
- `tabelas`: tabelas a mais na seção (a PCM mostra as leituras do painel além dos chamados).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping
from datetime import datetime

from sentinela.banco import de_iso
from sentinela.coleta_metricas.orquestrador import LIMITE_ORFA, MENSAGEM_ORFA, processo_vivo

TIPOS_COLUNA = ("texto", "numero", "data", "data_hora", "codigo", "situacao", "link", "lista")
LIMITE_HISTORICO = 20
FONTE_QUICKSIGHT = "quicksight"

SITUACOES_LEITURA = {
    "erro": {"texto": "Com erro", "classe": "erro", "dica": "A última leitura falhou; os dados lidos antes ficam"},
    "aguardando": {"texto": "Aguardando", "classe": "atencao", "dica": "Ainda não lido: a próxima sincronização lê"},
    "ressalva": {"texto": "Lido com ressalva", "classe": "atencao",
                 "dica": "Lido, com linhas que o leitor não entendeu"},
    "lido": {"texto": "Lido", "classe": "ok"},
}


def coluna(campo: str, rotulo: str, tipo: str = "texto", dica: str | None = None) -> dict:
    if tipo not in TIPOS_COLUNA:
        raise ValueError(f"Tipo de coluna desconhecido: {tipo}")
    return {"campo": campo, "rotulo": rotulo, "tipo": tipo, "dica": dica}


def indicador(rotulo: str, valor: int | float | str | None, nota: str | None = None, alerta: bool = False) -> dict:
    return {"rotulo": rotulo, "valor": "—" if valor is None else valor, "nota": nota, "alerta": bool(alerta)}


def campo_ficha(rotulo: str, valor, tipo: str = "texto") -> dict:
    """Uma linha a mais na ficha do item, além das colunas da lista."""
    if tipo not in TIPOS_COLUNA:
        raise ValueError(f"Tipo de coluna desconhecido: {tipo}")
    return {"rotulo": rotulo, "valor": valor, "tipo": tipo}


def tabela(titulo: str, colunas: list[dict], linhas: list[dict], *, vazio: str = "Nada a mostrar.",
           situacoes: Mapping[str, dict] | None = None, rotulo_item: str | None = None) -> dict:
    """Uma tabela a mais na seção ou no item. Sem `situacoes`, a coluna de situação usa as da seção. Com
    `rotulo_item`, a primeira coluna mostra o `nome` de cada linha, com o erro embaixo, como a lista da seção."""
    return {"titulo": titulo, "colunas": colunas, "linhas": linhas, "vazio": vazio,
            "situacoes": dict(situacoes) if situacoes else None, "rotulo_item": rotulo_item}


def visao(*, rotulo_item: str, situacoes: Mapping[str, dict], colunas: list[dict], itens: list[dict],
          indicadores: Iterable[dict], detalhe: bool = False, tabelas: Iterable[dict] = (),
          observacao: str | None = None) -> dict:
    """A visão no formato comum. Os itens ficam na ordem das situações e, dentro de cada uma, na ordem recebida."""
    ordem = {situacao: posicao for posicao, situacao in enumerate(situacoes)}
    por_situacao = {situacao: 0 for situacao in situacoes}
    for item in itens:
        por_situacao[item["situacao"]] = por_situacao.get(item["situacao"], 0) + 1
    return {
        "rotulo_item": rotulo_item,
        "detalhe": detalhe,
        "indicadores": list(indicadores),
        "situacoes": dict(situacoes),
        "colunas": colunas,
        "totais": {"itens": len(itens), "por_situacao": por_situacao},
        "itens": sorted(itens, key=lambda item: ordem.get(item["situacao"], len(ordem))),
        "tabelas": list(tabelas),
        "observacao": observacao,
    }


def item_da_visao(visao_da_fonte: dict, item_id: str) -> dict | None:
    """O detalhe de um item a partir da visão da fonte: a ficha sai das colunas da lista; quem chama acrescenta
    `ficha` e `tabelas`. None se o item não está na lista."""
    item = next((i for i in visao_da_fonte["itens"] if str(i["id"]) == str(item_id)), None)
    if item is None:
        return None
    return {"item": item, "situacoes": visao_da_fonte["situacoes"], "colunas": visao_da_fonte["colunas"],
            "ficha": [], "tabelas": []}


def contar(itens: list[dict], *situacoes: str) -> int:
    return sum(1 for item in itens if item["situacao"] in situacoes)


def plural(n: int, singular: str, plural_: str) -> str:
    return f"{n:,} {singular if n == 1 else plural_}".replace(",", ".")


# --- histórico das sincronizações -------------------------------------------------------------------------------

def _orfa(linha: sqlite3.Row, agora: datetime) -> bool:
    """A coleta 'em_andamento' cujo processo terminou antes do fim, como na tela da sincronização (#46)."""
    if linha["sincronizacao_id"] is None:
        return de_iso(linha["iniciada_em"]) < agora - LIMITE_ORFA
    if linha["sync_finalizada_em"] is not None or linha["pid"] is None:
        return True
    return not processo_vivo(linha["pid"], linha["processo_iniciado"])


def historico_da_fonte(conn: sqlite3.Connection, fonte_id: str, agora: datetime,
                       limite: int = LIMITE_HISTORICO) -> dict:
    """As últimas coletas da fonte, da mais nova para a mais antiga, com a origem (tela ou linha de comando) quando a
    coleta tem a sincronização (#46) e o item que ela forçou sozinha, com o nome (#49). Com uma coleta real, só as
    reais; sem nenhuma, as de exemplo (`exemplo: true`), para exemplo e dado real nunca se misturarem."""
    real = conn.execute("SELECT 1 FROM coleta WHERE fonte_id = ? AND exemplo = 0 LIMIT 1",
                        (fonte_id,)).fetchone() is not None
    linhas = conn.execute(
        "SELECT c.id, c.iniciada_em, c.finalizada_em, c.status, c.duracao_s, c.itens_novos, c.itens_alterados, "
        "c.deteccoes, c.erro, c.sincronizacao_id, s.origem, s.forcada, s.pid, s.processo_iniciado, "
        "s.item_forcado, s.item_forcado_nome, s.finalizada_em AS sync_finalizada_em "
        "FROM coleta c LEFT JOIN sincronizacao s ON s.id = c.sincronizacao_id "
        "WHERE c.fonte_id = ? AND c.exemplo = ? ORDER BY c.id DESC LIMIT ?",
        (fonte_id, 0 if real else 1, limite)).fetchall()
    coletas = []
    for linha in linhas:
        status, erro = linha["status"], linha["erro"]
        if status == "em_andamento" and _orfa(linha, agora):
            status, erro = "erro", MENSAGEM_ORFA
        coletas.append({
            "id": linha["id"], "iniciada_em": linha["iniciada_em"], "finalizada_em": linha["finalizada_em"],
            "status": status, "duracao_s": linha["duracao_s"], "itens_novos": linha["itens_novos"],
            "itens_alterados": linha["itens_alterados"], "deteccoes": linha["deteccoes"], "erro": erro,
            "origem": linha["origem"], "forcada": None if linha["forcada"] is None else bool(linha["forcada"]),
            "item_forcado": linha["item_forcado"], "item_forcado_nome": linha["item_forcado_nome"],
        })
    return {"exemplo": not real and bool(coletas), "coletas": coletas}


# --- leituras dos painéis do QuickSight ---------------------------------------------------------------------------

COLUNAS_LEITURA = [
    coluna("situacao", "Situação", "situacao"),
    coluna("dashboard", "Dashboard", "link"),
    coluna("aba", "Aba"),
    coluna("linhas", "Linhas", "numero"),
    coluna("nao_entendidas", "Não entendidas", "numero"),
    coluna("periodo", "Período"),
    coluna("exportado_em", "Exportado em", "data_hora", "Quando o QuickSight exportou o CSV lido"),
    coluna("lido_em", "Lido em", "data_hora"),
]


def _data_curta(texto: str | None) -> str | None:
    """'aaaa-mm' vira 'mm/aaaa' e 'aaaa-mm-dd', 'dd/mm/aaaa'; o resto fica como está."""
    if not texto:
        return None
    partes = texto[:10].split("-")
    if len(partes) == 2:
        return f"{partes[1]}/{partes[0]}"
    if len(partes) == 3:
        return f"{partes[2]}/{partes[1]}/{partes[0]}"
    return texto


def periodo(inicio: str | None, fim: str | None) -> str | None:
    inicio, fim = _data_curta(inicio), _data_curta(fim)
    if inicio and fim and inicio != fim:
        return f"{inicio} a {fim}"
    return inicio or fim


def link_dashboard(conn: sqlite3.Connection, dashboard_id: str | None) -> dict | None:
    """O dashboard lido, com o link para ele na seção do QuickSight."""
    if not dashboard_id:
        return None
    linha = conn.execute("SELECT nome FROM dashboard WHERE id = ?", (dashboard_id,)).fetchone()
    return {"texto": linha["nome"] if linha else dashboard_id, "href": f"#/fontes/coletas/{FONTE_QUICKSIGHT}/{dashboard_id}"}


def leitura_do_painel(conn: sqlite3.Connection, item_id: str, nome: str, linha: sqlite3.Row | None,
                      **extras) -> dict:
    """Uma leitura de painel (uma linha das tabelas `*_leitura_painel`) como item da seção. Sem a linha, o painel
    ainda não foi lido. A leitura que falha guarda o erro e mantém o que foi lido antes."""
    if linha is None:
        return {"id": item_id, "nome": nome, "situacao": "aguardando", "erro": None, "dashboard": None,
                "aba": None, "linhas": None, "nao_entendidas": None, "periodo": None, "exportado_em": None,
                "lido_em": None, **extras}
    campos = set(linha.keys())

    def valor(*nomes: str):
        return next((linha[n] for n in nomes if n in campos), None)

    nao_entendidas = valor("nao_entendidas") or 0
    situacao = "erro" if linha["erro"] else ("ressalva" if nao_entendidas else "lido")
    return {
        "id": item_id, "nome": nome, "situacao": situacao, "erro": linha["erro"],
        "dashboard": link_dashboard(conn, valor("dashboard_id")), "aba": valor("aba"),
        "linhas": valor("linhas"), "nao_entendidas": nao_entendidas,
        "periodo": periodo(valor("inicio", "data_inicio"), valor("fim", "data_fim")),
        "exportado_em": valor("exportado_em"), "lido_em": linha["lido_em"], **extras,
    }


def indicadores_de_leitura(itens: list[dict]) -> list[dict]:
    lidos = contar(itens, "lido", "ressalva")
    nao_entendidas = sum(i["nao_entendidas"] or 0 for i in itens if i["situacao"] != "erro")
    return [
        indicador("Lidos", f"{lidos} de {len(itens)}", "na última sincronização"),
        indicador("Com erro", contar(itens, "erro"), None, contar(itens, "erro") > 0),
        indicador("Aguardando", contar(itens, "aguardando")),
        indicador("Linhas lidas", sum(i["linhas"] or 0 for i in itens if i["situacao"] != "erro")),
        indicador("Não entendidas", nao_entendidas, None, nao_entendidas > 0),
    ]


def visao_de_leituras(itens: list[dict], *, rotulo_item: str = "Painel", indicadores: Iterable[dict] = (),
                      colunas: list[dict] | None = None, observacao: str | None = None) -> dict:
    """A seção das fontes sem rede que leem o que o QuickSight exportou: uma linha por painel lido."""
    return visao(rotulo_item=rotulo_item, situacoes=SITUACOES_LEITURA, colunas=colunas or COLUNAS_LEITURA,
                 itens=itens, indicadores=[*indicadores_de_leitura(itens), *indicadores], observacao=observacao)
