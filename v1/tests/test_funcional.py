"""Funcional: sobe o uvicorn de verdade e percorre o fluxo da tela executiva por HTTP."""

from __future__ import annotations

import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import UTC, date, datetime

import httpx
import pytest

from sentinela import __version__
from sentinela.banco import conectar
from sentinela.iqd.coletor import mes_br, mes_menos
from sentinela.nucleo import Deteccao, registrar_deteccoes
from tests.conftest import RAIZ

pytestmark = pytest.mark.funcional


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _subir(tmp_path, antes_de_subir=None, **extra):
    porta = _porta_livre()
    ambiente = {**os.environ, "SENTINELA_DATA": str(tmp_path), **extra}
    subprocess.run([sys.executable, "-m", "sentinela.cli", "seed"], cwd=RAIZ, env=ambiente,
                   check=True, capture_output=True)
    if antes_de_subir is not None:
        antes_de_subir(tmp_path / "sentinela.db")
    processo = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "sentinela.app:criar_app", "--factory", "--port", str(porta)],
        cwd=RAIZ, env=ambiente, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{porta}"
    try:
        for _ in range(100):
            try:
                if httpx.get(f"{base}/saude").status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.1)
        else:
            pytest.fail("uvicorn não respondeu em /saude")
        yield base
    finally:
        processo.terminate()
        processo.wait(timeout=10)


@pytest.fixture
def servidor(tmp_path):
    yield from _subir(tmp_path)


def _dashboard_medido(caminho_db) -> None:
    """Um dashboard fictício já exportado, com a duração da última tentativa e a de cada visual (#27)."""
    tempos = '{"abertura": 12.0, "abas": 3.0, "bloco": 8.0, "desenho": 2.0, "menu": 4.0, "csv": 50.0, ' \
             '"leitura": 1.0, "gravacao": 0.5, "fim": 2.0, "outros": 1.5}'
    with sqlite3.connect(caminho_db) as banco:
        banco.execute(
            "INSERT INTO dashboard (id, nome, url, pasta, visivel, visto_em, exportado_em, tentado_em, duracao_s, tempos) "
            "VALUES ('00000001-0000-4000-8000-000000000000', 'Painel Fictício', 'https://exemplo.invalid/d/1', "
            "'quicksight/Painel Fictício', 1, '2026-11-17T13:00:00Z', '2026-11-17T13:00:00Z', "
            "'2026-11-17T13:00:00Z', 84.0, ?)", (tempos,))
        banco.execute(
            "INSERT INTO dashboard_visual (dashboard_id, id, aba, aba_ordem, ordem, tipo, nome, situacao, arquivo, "
            "linhas, bytes, exportado_em, tentado_em, duracao_s, tempos) VALUES "
            "('00000001-0000-4000-8000-000000000000', 'v1', 'Aba Fictícia', 0, 0, 'TABLE', 'Tabela Fictícia', "
            "'exportado', 'quicksight/x.csv', 2, 40, '2026-11-17T13:00:00Z', '2026-11-17T13:00:00Z', 57.5, "
            "'{\"bloco\": 4.0, \"csv\": 50.0, \"leitura\": 1.0}')")


@pytest.fixture
def servidor_com_quicksight(tmp_path):
    """Com os coletores reais, para a rota da tela Coletas existir. Nenhuma sincronização é disparada: sem rede."""
    yield from _subir(tmp_path, _dashboard_medido, SENTINELA_SOMENTE_EXEMPLO="0")


def _manual_com_resiliencia(caminho_db) -> None:
    """#36, #37, #38 e #39: o veredito até o mês passado, as safras do [BSC] Resiliência de APIs (a fechada, do mês
    passado, e a corrente, até ontem), a taxa de conversão semanal do [BSC] Produtos (o mês passado e o corrente, com
    todas as sextas), o diretório fictício de hoje com as versões da tabela diária das desconformidades e o IQD do mês
    passado com os tickets do MQD, lidos pela sync de verdade da fonte portal_dados, que não usa a rede."""
    from tests.test_veredito import (
        NOME,
        conversao,
        csv_situacao,
        csv_veredito,
        diretorio_ficticio,
        painel,
        resiliencia,
        sextas,
        tickets_mqd,
        versoes_do_painel,
        visuais,
        visuais_conversao,
        visuais_resiliencia,
    )

    hoje = datetime.now(UTC).date()
    mes = hoje.strftime("%Y-%m")
    meses = tuple(mes_menos(mes, n) for n in (4, 3, 2, 1))
    dados = caminho_db.parent
    with closing(sqlite3.connect(caminho_db)) as banco:
        banco.row_factory = sqlite3.Row
        painel(banco, dados, visuais(veredito=csv_veredito(meses=meses, conglomerado="DREAM BANK"),
                                     situacao_atual=csv_situacao(conglomerado="DREAM BANK")), nome=NOME)
        fechada = visuais_resiliencia(meses[-1], 31, hoje.isoformat(), tempo=[(3, 1)],
                                      disponibilidade=[(0.999, 0, 0)], sobrecarga=("Conforme", 0, 0))
        corrente = visuais_resiliencia(mes, max(hoje.day - 1, 1), hoje.isoformat(), tempo=[(0, 0)],
                                       disponibilidade=[(0.999, 0, 0)], sobrecarga=("Não Conforme", 3, 1))
        resiliencia(banco, dados, fechada, corrente, referencia=f"{mes}-01")
        itens = {item: visuais_conversao({m: [taxa] * len(sextas(m)) for m in (meses[-1], mes)},
                                         publicado=hoje.isoformat()) for item, taxa in (("2.6.2 I", 0.7),
                                                                                         ("2.6.2 II", 0.5))}
        conversao(banco, dados, itens, exportado=f"{hoje.isoformat()}T00:00:00Z")
        diretorio_ficticio(banco, f"{hoje.isoformat()}T00:00:00Z")
        versoes_do_painel(banco, dia=hoje.isoformat())
        # O IQD de um mês sem veredito, para a conferência do IQD não ocupar as observações do card.
        banco.execute("INSERT INTO iqd_oficial (mes, conglomerado, iqd, conforme, lido_em) VALUES (?, 'DREAM BANK', "
                      "97.5, 1, 'x')", (mes_menos(mes, 5),))
        tickets_mqd(banco, [(921, f"{meses[-1]}-10", "Incidentes", 0), (922, hoje.isoformat(), "Incidentes", 1),
                            (923, hoje.isoformat(), "Notificação", 0)])
    ambiente = {**os.environ, "SENTINELA_DATA": str(dados), "SENTINELA_SOMENTE_EXEMPLO": "0"}
    subprocess.run([sys.executable, "-m", "sentinela.cli", "sync", "--fonte", "portal_dados"], cwd=RAIZ,
                   env=ambiente, check=True, capture_output=True)


@pytest.fixture
def servidor_com_manual(tmp_path):
    yield from _subir(tmp_path, _manual_com_resiliencia)


def test_card_bacen_mostra_a_previa_do_2_1_pela_safra_corrente(servidor_com_manual):
    hoje = datetime.now(UTC).date()
    itens = {item["codigo"]: item for item in httpx.get(f"{servidor_com_manual}/api/manual").json()["itens"]}
    (sobrecarga,) = itens["2.1 III"]["previa"]
    assert (sobrecarga["situacao"], sobrecarga["base"]) == (
        "NC", f'painel "[BSC] Resiliência de APIs", prévia publicada em {hoje:%d/%m}')
    assert sobrecarga["ate"].startswith(hoje.strftime("%Y-%m"))
    assert [itens[item]["previa"][0]["situacao"] for item in ("2.1 I", "2.1 II")] == ["C", "C"]
    card = _card(servidor_com_manual, "portal_dados")
    assert "A regra da prévia confere com o veredito em 1 de 1 mês fechado (2.1 I)" in card["observacoes"]


def test_card_bacen_mostra_a_previa_do_2_6_2_pela_taxa_de_conversao(servidor_com_manual):
    hoje = datetime.now(UTC).date()
    itens = {item["codigo"]: item for item in httpx.get(f"{servidor_com_manual}/api/manual").json()["itens"]}
    (pagamentos,) = itens["2.6.2 II"]["previa"]
    assert (pagamentos["situacao"], pagamentos["base"]) == ("NC", (
        f'painel "[BSC] Produtos", semanas até {date.fromisoformat(pagamentos["ate"]):%d/%m}, publicado em '
        f"{hoje:%d/%m}"))
    assert pagamentos["motivo"].startswith("Taxa de conversão de 50% em ")
    assert itens["2.6.2 I"]["previa"][0]["situacao"] == "C"
    (sem_item,) = itens["2.6.2 III"]["previa"]
    assert (sem_item["situacao"], sem_item["motivo"]) == (
        "sem", 'O painel "[BSC] Produtos" não deu para ler: a safra corrente não tem este item no controle Item '
        "Monitorado")
    assert not any("atrasado" in aviso for aviso in _card(servidor_com_manual, "portal_dados").get("avisos", []))


def test_card_bacen_mostra_a_previa_do_2_2_pelo_diretorio(servidor_com_manual):
    hoje = datetime.now(UTC).date()
    itens = {item["codigo"]: item for item in httpx.get(f"{servidor_com_manual}/api/manual").json()["itens"]}
    (versoes,) = itens["2.2 I"]["previa"]
    assert (versoes["situacao"], versoes["base"], versoes["ate"]) == (
        "atencao", f'diretório de participantes de {hoje:%d/%m} e painel "Área de gestão de desconformidades 2.0" até '
        f"{hoje:%d/%m}", hoje.isoformat())
    assert versoes["motivo"].startswith(f"Diretório de {hoje:%d/%m}: 4 versões exigidas até {hoje:%d/%m}, nenhuma")
    assert [itens[item]["previa"][0]["situacao"] for item in ("2.2 III", "2.2 IV")] == ["C", "C"]


def test_card_bacen_mostra_a_conta_dos_tickets_do_mqd_no_2_5(servidor_com_manual):
    mes = datetime.now(UTC).strftime("%Y-%m")
    passado = mes_menos(mes, 1)
    itens = {item["codigo"]: item for item in httpx.get(f"{servidor_com_manual}/api/manual").json()["itens"]}
    assert itens["2.5"]["previa"] == [{"situacao": "sem", "base": None, "ate": None, "motivo": (
        f"O IQD de {mes_br(mes)} sai depois que o mês fecha. 2 tickets do MQD abertos no mês (1 incidente e 1 "
        f"notificação), 1 deles ainda em aberto; o último IQD publicado, de {mes_br(mes_menos(mes, 5))}, foi 97,5%. "
        f"Os tickets não antecipam o veredito: 1 em {mes_br(passado)}, mês conforme.")}]


def test_fluxo_da_tela_executiva(servidor):
    pagina = httpx.get(f"{servidor}/")
    assert pagina.status_code == 200
    assert "Sentinela" in pagina.text
    versao = httpx.get(f"{servidor}/saude").json()
    assert versao["versao"] == __version__ and versao["id"].startswith(__version__)
    assert (pagina.headers["x-sentinela-versao"], pagina.headers["cache-control"]) == (versao["id"], "no-cache")
    assert 'id="versao"' in pagina.text
    assert 'id="e-placar"' in pagina.text and 'href="#/fontes" data-menu="fontes"' in pagina.text  # #33, #56
    assert 'id="e-manual"' in pagina.text and 'id="e-previa"' not in pagina.text  # #31 e #35 num card só
    # #57: o card BACEN mora na tela Conformidade, que a API alimenta com os filtros globais
    tela = pagina.text[pagina.text.index('id="tela-conformidade"'):]
    assert tela.index('id="cf-conteudo"') < tela.index('id="e-manual"') < tela.index('id="tela-', 10)
    resposta = httpx.get(f"{servidor}/api/conformidade", params={"periodo": "12m", "dominio": "credito"})
    assert resposta.status_code == 200 and resposta.json()["dominio"] == "credito"
    assert httpx.get(f"{servidor}/api/conformidade", params={"periodo": "x"}).status_code == 422
    # #58: a tela Qualidade do dado e a API dela, com os filtros globais
    assert 'id="tela-qualidade"' in pagina.text and 'id="qd-conteudo"' in pagina.text
    resposta = httpx.get(f"{servidor}/api/qualidade", params={"periodo": "90d", "dominio": "contas"})
    assert resposta.status_code == 200 and resposta.json()["dominio"] == "contas"
    assert {"indicadores", "rotas", "campos", "incidencia", "iqf", "regra_situacao"} <= set(resposta.json())
    assert httpx.get(f"{servidor}/api/qualidade", params={"dominio": "x"}).status_code == 422
    # #59: a aba Visão de Incidentes e a API dela, com os quatro filtros globais
    assert 'id="tela-incidentes"' in pagina.text and 'id="iv-conteudo"' in pagina.text
    resposta = httpx.get(f"{servidor}/api/incidentes/visao", params={"periodo": "12m", "dominio": "contas",
                                                                     "squad": "Squad Fictícia"})
    assert resposta.status_code == 200 and resposta.json()["squad"] == "Squad Fictícia"
    assert {"indicadores", "funil", "evolucao", "principais", "fora_do_filtro"} <= set(resposta.json())
    assert [i["id"] for i in resposta.json()["indicadores"]] == ["abertos", "aging", "reincidencia", "causa", "mttr"]
    assert httpx.get(f"{servidor}/api/incidentes/visao", params={"periodo": "1a"}).status_code == 422
    # #62: a visão executiva nova, com o script dela na página e a API com os filtros globais
    assert 'id="e-indicadores"' in pagina.text and "executiva.js?v=" in pagina.text
    resposta = httpx.get(f"{servidor}/api/executiva", params={"periodo": "7d", "dominio": "credito"})
    assert resposta.status_code == 200 and resposta.json()["retrato_gravado"] is True
    assert [i["id"] for i in resposta.json()["indicadores"]] == [
        "familias", "endpoints", "squads", "incidentes", "gaps", "entregas"]
    assert httpx.get(f"{servidor}/api/executiva", params={"periodo": "x"}).status_code == 422
    # #63: o painel do domínio, com o script na página; sem filtro, a lista dos domínios
    assert 'id="pd-conteudo"' in pagina.text and "painel.js?v=" in pagina.text
    resposta = httpx.get(f"{servidor}/api/painel-dominio", params={"periodo": "7d", "dominio": "credito"})
    assert resposta.status_code == 200 and resposta.json()["escopo"]["dominios"][0]["id"] == "credito"
    assert httpx.get(f"{servidor}/api/painel-dominio").json()["escopo"] is None
    assert httpx.get(f"{servidor}/api/painel-dominio", params={"periodo": "x"}).status_code == 422
    # #61: a cobertura das famílias pelo perfil e os gaps por domínio
    resposta = httpx.get(f"{servidor}/api/cobertura", params={"dominio": "contas"})
    assert resposta.status_code == 200 and resposta.json()["dominio"] == "contas"
    assert [i["id"] for i in resposta.json()["indicadores"]] == ["familias", "operacoes", "ok", "desvio"]
    assert httpx.get(f"{servidor}/api/cobertura", params={"dominio": "x"}).status_code == 422
    # #60: a Agenda regulatória e a API dela, com o período e o domínio
    assert 'id="tela-agenda"' in pagina.text and 'href="#/agenda" data-menu="agenda"' in pagina.text
    resposta = httpx.get(f"{servidor}/api/agenda", params={"periodo": "90d", "dominio": "credito"})
    assert resposta.status_code == 200 and resposta.json()["dominio"] == "credito"
    assert [i["id"] for i in resposta.json()["indicadores"]] == ["entregas", "bloqueios", "acoes", "prazo_medio"]
    assert {"linha_do_tempo", "demandas", "riscos", "fontes"} <= set(resposta.json())
    assert httpx.get(f"{servidor}/api/agenda", params={"periodo": "1a"}).status_code == 422
    # #13: o item da matriz abre a tela dele, com o porquê de cada mês; num banco sem o manual, o item não existe.
    assert 'id="tela-item-manual"' in pagina.text and 'id="im-conteudo"' in pagina.text
    resposta = httpx.get(f"{servidor}/api/manual/2.3")
    assert (resposta.status_code, resposta.json()["detail"]) == (404, "O item 2.3 do Manual de Monitoramento não existe.")
    assert httpx.get(f"{servidor}/api/manual").json() == {
        "meses": [], "itens": [], "lido_em": None, "previa": {"meses": [], "em_andamento": None, "calculado_em": None}}
    for estatico in ("app.js", "problemas.js", "coletas.js", "dominios.js", "portal.js", "conformidade.js", "qualidade.js",
                     "incidentes.js", "agenda.js", "estilo.css", "tema.js"):
        assert f'{estatico}?v={versao["id"]}"' in pagina.text
        resposta = httpx.get(f"{servidor}/{estatico}", params={"v": versao["id"]})
        assert (resposta.status_code, resposta.headers["cache-control"]) == (200, "no-cache")
    # #40: o card BACEN diz que é por esses itens que o Banco Central mede o Dream Bank, e as fontes mostram a completude
    app_js = httpx.get(f"{servidor}/app.js").text
    assert "#/manual/" in app_js and "Mês a mês" in app_js and "Veredito oficial" in app_js  # #13
    # #43: a consequência do item na tela dele, e a condição nova no filtro de riscos
    assert "Consequência" in app_js and "Reiteração no plano" in app_js and "Relatório de desconformidade" in app_js
    assert httpx.get(f"{servidor}/api/riscos", params={"condicao": "plano"}).status_code == 200
    assert "IN BCB 706" in app_js and "Como o BACEN nos mede" in app_js and "todos têm o mesmo peso" in app_js
    assert "por_completude" in app_js and "por_semaforo" not in app_js
    # #42: a completude média e a linha agrupada das fontes na executiva; a operacional sem o gráfico de completude
    assert "Completude das fontes" in app_js and "GRUPOS_DE_FONTE" in app_js and "fontes completas" not in app_js
    assert 'id="e-grade" class="ladrilhos"' in pagina.text and 'id="grafico"' not in pagina.text
    assert "renderizarGrafico" not in app_js
    # sem pendência aberta, o quadro de pendências da operacional nasce e fica escondido
    assert '<section id="painel-pendencias" class="painel" hidden>' in pagina.text
    assert '$("painel-pendencias").hidden = !lista.length' in app_js
    # #50: card enxuto e o detalhe numa gaveta pelo endereço; sem o filtro e o indicador de pontos cegos
    assert '<dialog id="detalhe-fonte" class="gaveta"' in pagina.text and 'id="gaveta-fechar"' in pagina.text
    assert 'id="f-cegos"' not in pagina.text and 'id="f-tipo"' not in pagina.text
    assert "#/fontes/" in app_js and "abrirDetalheFonte" in app_js and "showModal" in app_js
    assert "Pontos cegos" not in app_js and "Detalhes →" in app_js
    estilo = httpx.get(f"{servidor}/estilo.css").text
    assert ".gaveta::backdrop" in estilo and "em-foco" not in estilo
    # #52: as fontes agrupadas pela origem, em blocos de linhas, e o "Depende de" na gaveta
    assert 'id="grade" class="grupos-operacional"' in pagina.text
    assert "gruposOperacionais" in app_js and "também usa" in app_js and "Depende de" in app_js
    assert "com erro na coleta" in app_js and "function cartao(" not in app_js
    # tema opcional: automático (o sistema), claro ou escuro, com a escolha no navegador
    assert 'data-tema-opcao="auto"' in pagina.text and 'data-tema-opcao="claro"' in pagina.text
    assert pagina.text.index("tema.js?v=") < pagina.text.index("</head>")
    tema_js = httpx.get(f"{servidor}/tema.js").text
    assert "localStorage" in tema_js and "prefers-color-scheme: dark" in tema_js
    estilo = httpx.get(f"{servidor}/estilo.css").text
    assert ':root[data-tema="escuro"]' in estilo and ":root:not([data-tema])" in estilo
    # #53: a executiva e o resumo da tela Coletas usam os mesmos grupos
    assert "gruposOperacionais(fontes).map" in app_js and "g.membros.map(cartaoExecutivo)" in app_js
    coletas_js = httpx.get(f"{servidor}/coletas.js").text
    assert "function gruposDasColetas" in coletas_js and "gruposOperacionais(" in coletas_js
    assert ".bloco-fonte" in estilo and ".linha-fonte" in estilo and ".cartao.compacto" not in estilo
    for icone, tipo in (("favicon.svg", "image/svg+xml"), ("favicon-32.png", "image/png"),
                        ("apple-touch-icon.png", "image/png")):
        resposta = httpx.get(f"{servidor}/{icone}")
        assert (resposta.status_code, resposta.headers["content-type"].split(";")[0]) == (200, tipo)
        assert f'href="{icone}"' in pagina.text

    antes = httpx.get(f"{servidor}/api/resumo").json()
    assert antes["totais"]["fontes"] == 20

    assert httpx.post(f"{servidor}/api/sync").status_code == 202
    for _ in range(100):
        execucao = httpx.get(f"{servidor}/api/sync").json()["execucao"]
        if execucao["status"] == "concluida":
            break
        time.sleep(0.1)
    assert execucao["status"] == "concluida"
    assert all(f["status"] == "sucesso" for f in execucao["fontes"])
    assert execucao["fontes_concluidas"] == execucao["total_fontes"] == len(execucao["fontes"])
    assert all(f["iniciada_em"] and f["finalizada_em"] and f["duracao_s"] is not None for f in execucao["fontes"])

    unica = httpx.post(f"{servidor}/api/sync", params={"fonte": "fvp"})
    assert unica.status_code == 202
    for _ in range(100):
        execucao = httpx.get(f"{servidor}/api/sync").json()["execucao"]
        if execucao["status"] == "concluida":
            break
        time.sleep(0.1)
    assert (execucao["fonte_id"], [f["fonte_id"] for f in execucao["fontes"]]) == ("fvp", ["fvp"])
    assert httpx.post(f"{servidor}/api/sync", params={"fonte": "pcm"}).status_code == 404

    depois = httpx.get(f"{servidor}/api/resumo").json()
    assert depois["totais"]["problemas_abertos"] == 0  # tudo é exemplo na suíte
    completude = depois["totais"]["por_completude"]  # #40: o exemplo fica fora da conta
    assert (completude["completas"], completude["parciais"]) == (0, 0)
    assert completude["sem_medicao"] + completude["pontos_cegos"] == depois["totais"]["fontes"]
    assert all("lacunas" in f and "sincronizavel" in f for f in depois["fontes"])
    # a duração de cada coleta fica gravada e chega ao card (#26)
    coletadas = [f for f in depois["fontes"] if f["ultima_coleta"]]
    assert {"mqd", "fvp", "catalogo_openapi"} <= {f["id"] for f in coletadas}
    assert all(f["ultima_coleta"]["duracao_s"] is not None and f["duracao"]["amostras"] >= 1 for f in coletadas)
    mqd = next(f for f in depois["fontes"] if f["id"] == "mqd")
    assert len(mqd["historico"]) == 7
    assert mqd["tendencia"] in ("melhorou", "piorou", "estavel")


CHAMADOS_A_TRIAR = {
    9101: "Timeout fictício do funcional na API A",
    9102: "Timeout fictício do funcional na API B",
    9103: "Erro fictício do funcional no certificado",
}
QUEM = {"usuario": "analista.ficticio", "motivo": "Motivo fictício do teste funcional"}


def _chamados_a_triar(caminho_db) -> None:
    """Chamados fictícios do Service Desk sem causa conhecida, como dado de exemplo: nascem a triar (#32).
    Não dependem dos dados de exemplo da fonte."""
    conn = conectar(caminho_db)
    try:
        for numero, nome in CHAMADOS_A_TRIAR.items():
            registrar_deteccoes(conn, f"service_desk:chamado/{numero}", [Deteccao(
                origem="service_desk", rota="Categoria Fictícia / Funcional", tipo="chamado", nome=nome, triar=True,
                referencia=f"chamado:{numero}")], exemplo=True)
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def servidor_com_triagem(tmp_path):
    yield from _subir(tmp_path, _chamados_a_triar)


def _a_triar(base: str) -> dict[str, int]:
    """Os chamados fictícios ainda a triar: referência → id do incidente."""
    resposta = httpx.get(f"{base}/api/incidentes", params={"situacao": "a_triar", "origem": "service_desk",
                                                          "texto": "do funcional", "limite": 50})
    assert resposta.status_code == 200, resposta.text
    return {i["referencia"]: i["id"] for i in resposta.json()["incidentes"]}


def _card(base: str, fonte: str) -> dict:
    return next(f for f in httpx.get(f"{base}/api/resumo").json()["fontes"] if f["id"] == fonte)


def test_telas_de_riscos_e_problemas_respondem_as_quatro_abas(servidor_com_triagem):
    """#32: as quatro abas e os dois detalhes pelo servidor de verdade, e a triagem com regra pela API."""
    base = servidor_com_triagem
    pagina = httpx.get(f"{base}/").text
    # #56: Riscos e planos é item do menu; problemas, incidentes e a triar são as abas do item Incidentes
    assert 'href="#/riscos" data-menu="riscos"' in pagina
    assert all(f'href="#/incidentes/{caminho}" data-aba="{aba}"' in pagina
               for caminho, aba in (("problemas", "problemas"), ("lista", "incidentes"), ("triar", "triar")))

    riscos = httpx.get(f"{base}/api/riscos").json()
    assert set(riscos) == {"riscos", "por_item", "contagens", "itens"}
    assert {"abertos", "aceitos"} <= set(riscos["contagens"])
    if riscos["riscos"]:
        detalhe = httpx.get(f"{base}/api/riscos/{riscos['riscos'][0]['id']}").json()
        assert set(detalhe) == {"risco", "ligados", "acoes", "linha_do_tempo"}
    assert httpx.get(f"{base}/api/riscos/999999").status_code == 404

    problemas = httpx.get(f"{base}/api/problemas").json()
    assert problemas["total"] > 0 and all(p["status"] == "aberto" for p in problemas["problemas"])
    assert {"origens", "familias", "marcas", "itens"} <= set(problemas["opcoes"])
    detalhe = httpx.get(f"{base}/api/problemas/{problemas['problemas'][0]['id']}").json()
    assert {"problema", "incidentes", "riscos", "regras", "linha_do_tempo"} <= set(detalhe)
    assert any(e["tipo"] == "incidente_detectado" for e in detalhe["linha_do_tempo"])

    incidentes = httpx.get(f"{base}/api/incidentes").json()
    assert incidentes["total"] > 0 and incidentes["contagens"]["a_triar"] >= len(CHAMADOS_A_TRIAR)
    a_triar = _a_triar(base)
    assert set(a_triar) == {f"chamado:{n}" for n in CHAMADOS_A_TRIAR}

    # A prévia conta os dois "Timeout" antes de salvar a regra; a triagem junta o primeiro num problema novo,
    # e a regra salva junto pega o segundo na hora.
    regra = {"texto": "Timeout fictício do funcional"}
    previa = httpx.post(f"{base}/api/triagem/regras/previa", json={"origem": "service_desk", **regra}).json()
    assert previa["total"] == 2
    resposta = httpx.post(f"{base}/api/incidentes/triar", json={
        "usuario": QUEM["usuario"], "incidentes": [a_triar["chamado:9101"]],
        "novo": {"titulo": "Timeouts fictícios do funcional", "item": None}, "regra": regra})
    assert resposta.status_code == 200, resposta.text
    corpo = resposta.json()
    assert (corpo["pela_regra"], corpo["problema"]["criado_por"]) == (1, "triagem")
    assert set(_a_triar(base)) == {"chamado:9103"}

    novo = httpx.get(f"{base}/api/problemas/{corpo['problema']['id']}").json()
    assert {i["id"] for i in novo["incidentes"]} == {a_triar["chamado:9101"], a_triar["chamado:9102"]}
    assert [(r["texto"], r["ativa"]) for r in novo["regras"]] == [(regra["texto"], 1)]
    assert {"tipo": "problema_criado", "por": "triagem"}.items() <= next(
        e for e in novo["linha_do_tempo"] if e["tipo"] == "problema_criado").items()
    assert any(e["tipo"] == "acao_manual" and e["acao"]["acao"] == "triar" for e in novo["linha_do_tempo"])
    regras = httpx.get(f"{base}/api/triagem/regras").json()["regras"]
    assert any(r["id"] == corpo["regra_id"] and r["pegos"] >= 1 for r in regras)
    filtrados = httpx.get(f"{base}/api/incidentes", params={"problema": novo["problema"]["id"], "status": "todos"})
    assert {i["id"] for i in filtrados.json()["incidentes"]} == {i["id"] for i in novo["incidentes"]}

    desligada = httpx.post(f"{base}/api/triagem/regras/{corpo['regra_id']}/desligar", json={"usuario": QUEM["usuario"]})
    assert desligada.status_code == 200 and desligada.json()["regra"]["ativa"] == 0


def test_acao_manual_pela_api_muda_o_card_na_hora(servidor_com_triagem):
    """#18 e #32: triar e fechar pela API contam no card da fonte sem sincronizar, e a linha do tempo guarda quem e
    por quê."""
    base = servidor_com_triagem
    antes = _card(base, "service_desk")
    alvo = _a_triar(base)["chamado:9103"]
    resposta = httpx.post(f"{base}/api/incidentes/triar", json={
        "usuario": QUEM["usuario"], "incidentes": [alvo], "novo": {"titulo": "Certificado fictício do funcional"}})
    assert resposta.status_code == 200, resposta.text
    problema = resposta.json()["problema"]["id"]
    triado = _card(base, "service_desk")
    assert (triado["problemas_abertos"], triado["a_triar"]) == (antes["problemas_abertos"] + 1, antes["a_triar"] - 1)

    assert httpx.post(f"{base}/api/problemas/{problema}/fechar", json={"usuario": "x"}).status_code == 422
    assert httpx.post(f"{base}/api/problemas/{problema}/fechar", json=QUEM).status_code == 200
    fechado = _card(base, "service_desk")
    assert (fechado["problemas_abertos"], fechado["a_triar"]) == (antes["problemas_abertos"], antes["a_triar"] - 1)

    detalhe = httpx.get(f"{base}/api/problemas/{problema}").json()
    assert detalhe["problema"]["status"] == "fechado"
    assert [(a["acao"], a["usuario"]) for a in detalhe["acoes"]] == [("triar", QUEM["usuario"]), ("fechar", QUEM["usuario"])]
    ultimo = detalhe["linha_do_tempo"][-1]
    assert (ultimo["tipo"], ultimo["acao"]["acao"], ultimo["acao"]["motivo"]) == ("acao_manual", "fechar", QUEM["motivo"])
    assert problema not in {p["id"] for p in httpx.get(f"{base}/api/problemas").json()["problemas"]}
    assert problema in {p["id"] for p in httpx.get(f"{base}/api/problemas", params={"status": "fechado"}).json()["problemas"]}


def test_tela_coletas_mostra_a_duracao_do_ciclo_e_de_cada_visual(servidor_com_quicksight):
    """#27: a duração gravada chega à tela Coletas pela API do servidor de verdade."""
    visao = httpx.get(f"{servidor_com_quicksight}/api/coletas/quicksight")
    assert visao.status_code == 200
    totais = visao.json()["totais"]
    assert (totais["duracao_ciclo_s"], totais["duracao_medidos"], totais["ligados"]) == (84.0, 1, 1)
    item = visao.json()["itens"][0]
    assert (item["duracao_s"], item["tempos"]["csv"]) == (84.0, 50.0)
    detalhe = httpx.get(f"{servidor_com_quicksight}/api/coletas/quicksight/00000001-0000-4000-8000-000000000000")
    visual = detalhe.json()["abas"][0]["visuais"][0]
    assert (visual["duracao_s"], visual["tempos"]) == (57.5, {"bloco": 4.0, "csv": 50.0, "leitura": 1.0})
    coletas = httpx.get(f"{servidor_com_quicksight}/coletas.js").text
    assert "Ciclo completo" in coletas and "VISUAIS_MAIS_LENTOS" in coletas
    assert "safra corrente" in coletas                                # #36: a fase da segunda passada


def test_tela_coletas_esconde_os_desligados_por_padrao(servidor_com_quicksight):
    """A API devolve todos os dashboards, com a situação; a tabela da tela Coletas só mostra os desligados com a caixa
    "Mostrar os desligados" marcada, e ela começa desmarcada a cada carga da página."""
    base = servidor_com_quicksight
    dashboard = "00000001-0000-4000-8000-000000000000"
    resposta = httpx.post(f"{base}/api/coletas/quicksight/{dashboard}/ingestao", json={"ativa": False, **QUEM})
    assert resposta.status_code == 200, resposta.text
    visao = httpx.get(f"{base}/api/coletas/quicksight").json()
    assert [(i["id"], i["situacao"]) for i in visao["itens"]] == [(dashboard, "desligado")]
    assert visao["totais"]["por_situacao"]["desligado"] == 1

    coletas = httpx.get(f"{base}/coletas.js").text
    assert "mostrarDesligados: false" in coletas
    assert 'i.situacao !== "desligado"' in coletas
    assert "Mostrar os desligados (" in coletas
    assert "Todos os dashboards visíveis estão com a ingestão desligada." in coletas
    assert "`forçada: ${item}`" in coletas                     # #49: o item forçado sozinho no histórico


def test_tela_coletas_tem_a_secao_de_cada_fonte_com_o_historico(servidor_com_quicksight):
    """#25: toda fonte com coletor real tem a seção, com as últimas sincronizações (as de exemplo, avisadas, até a
    primeira real), e o card leva a ela."""
    from sentinela.coletores import COLETORES_REAIS

    base = servidor_com_quicksight
    fontes = [f["id"] for f in httpx.get(f"{base}/api/coletas").json()["fontes"]]
    assert set(fontes) == set(COLETORES_REAIS)
    resumo = {f["id"]: f for f in httpx.get(f"{base}/api/resumo").json()["fontes"]}
    assert all(resumo[f]["operacional"] for f in fontes)

    chamados = httpx.get(f"{base}/api/coletas/service_desk").json()
    assert (chamados["rotulo_item"], chamados["itens"], chamados["detalhe"]) == ("Chamado", [], True)
    assert chamados["historico"]["exemplo"] is True and chamados["historico"]["coletas"]
    leituras = httpx.get(f"{base}/api/coletas/iqd").json()
    assert {i["situacao"] for i in leituras["itens"]} == {"aguardando"}
    assert leituras["historico"] == {"exemplo": False, "coletas": []}
    certificacoes = httpx.get(f"{base}/api/coletas/certificacoes").json()      # #48
    assert (certificacoes["rotulo_item"], certificacoes["itens"], certificacoes["detalhe"]) == ("Tabela", [], True)

    coletas = httpx.get(f"{base}/coletas.js").text
    assert "Últimas sincronizações" in coletas and "Ver os itens e o histórico →" in coletas
    assert "data-filtro-coleta" in coletas and "SECAO_GENERICA" in coletas


def test_exportar_agora_recusa_sem_disparar_a_sincronizacao(servidor_com_quicksight):
    """#25: a rota de exportar um dashboard só recusa o inexistente, o desligado e a fonte sem a opção, sem abrir o
    Firefox (a exportação de verdade é testada com o QuickSight falso, nos integrados)."""
    base = servidor_com_quicksight
    dashboard = "00000001-0000-4000-8000-000000000000"
    inexistente = httpx.post(f"{base}/api/coletas/quicksight/00000009-0000-4000-8000-000000000000/forcar", json={})
    assert inexistente.status_code == 404
    sem_opcao = httpx.post(f"{base}/api/coletas/service_desk/1/forcar", json={})
    assert (sem_opcao.status_code, sem_opcao.json()["detail"]) == (
        404, "A fonte 'service_desk' não permite forçar a coleta de um item só.")
    formulario = httpx.post(f"{base}/api/coletas/quicksight/{dashboard}/forcar", content="{}",
                            headers={"Content-Type": "text/plain"})
    assert formulario.status_code == 422
    assert httpx.post(f"{base}/api/coletas/quicksight/{dashboard}/ingestao",
                      json={"ativa": False, **QUEM}).status_code == 200
    desligado = httpx.post(f"{base}/api/coletas/quicksight/{dashboard}/forcar", json={})
    assert (desligado.status_code, desligado.json()["detail"]) == (
        422, "A ingestão de 'Painel Fictício' está desligada: religue-a antes de exportar.")
    execucao = httpx.get(f"{base}/api/sync").json()["execucao"]
    assert execucao is None or execucao["status"] != "em_andamento"
    assert "Exportar agora" in httpx.get(f"{base}/coletas.js").text


SYNC_LENTA = """
import sys
import time
from pathlib import Path

from sentinela.banco import conectar
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso, sincronizar


class Lento:
    fonte_id = "informes"
    exemplo = False

    def coletar(self, conn, cursor, agora):
        informar_progresso("Lendo os informes fictícios", 1, 4, item="informe-ficticio-1")
        sinal = Path(sys.argv[1])
        while not sinal.exists():
            time.sleep(0.05)
        return ResultadoColeta(itens_novos=2)

    def metricas(self, conn, agora):
        return MetricasFonte.por_razao(1, 1, "fixa", aderencia=1.0)


conn = conectar()
sincronizar(conn, [Lento()], abrir_conexao=conectar)
conn.close()
"""


def test_tela_mostra_a_sync_de_outro_processo_e_trava_as_outras(servidor, tmp_path):
    """#46: a sincronização rodando em outro processo aparece no GET /api/sync com o andamento, a tela recusa outra
    (409) e a linha de comando também (código 2); quando ela termina, a tela mostra o fim."""
    sinal = tmp_path / "pode-terminar"
    ambiente = {**os.environ, "SENTINELA_DATA": str(tmp_path)}
    lenta = subprocess.Popen([sys.executable, "-c", SYNC_LENTA, str(sinal)], cwd=RAIZ, env=ambiente,
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(100):
            execucao = httpx.get(f"{servidor}/api/sync").json()["execucao"]
            if execucao and execucao["status"] == "em_andamento" and execucao["fontes"][0]["etapa"]:
                break
            time.sleep(0.1)
        else:
            pytest.fail("a sincronização do outro processo não apareceu no /api/sync")
        assert execucao["origem"] == "externa"
        fonte = execucao["fontes"][0]
        assert (fonte["fonte_id"], fonte["status"], fonte["etapa"], fonte["feito"], fonte["total"], fonte["item"]) == (
            "informes", "em_andamento", "Lendo os informes fictícios", 1, 4, "informe-ficticio-1")

        recusa = httpx.post(f"{servidor}/api/sync")
        assert (recusa.status_code, recusa.json()["detail"]) == (
            409, "Já há uma sincronização em andamento, iniciada fora da tela: espere terminar.")
        cli = subprocess.run([sys.executable, "-m", "sentinela.cli", "sync", "--fonte", "mqd"], cwd=RAIZ,
                             env=ambiente, capture_output=True, text=True, timeout=60)
        assert cli.returncode == 2, cli.stderr
        assert re.fullmatch(r"Erro: já há uma sincronização em andamento \(Informes regulatórios, desde \d\d:\d\d\)\. "
                            r"Espere terminar\.", cli.stderr.strip().splitlines()[-1])

        app_js = httpx.get(f"{servidor}/app.js").text
        assert "Iniciada fora da tela" in app_js and "INTERVALO_SYNC_OCIOSO_MS" in app_js
    finally:
        sinal.touch()
        lenta.wait(timeout=30)
    assert lenta.returncode == 0, lenta.stderr.read()

    fim = httpx.get(f"{servidor}/api/sync")
    assert "em_andamento" not in fim.text
    execucao = fim.json()["execucao"]
    assert (execucao["origem"], execucao["status"], execucao["erro"]) == ("externa", "concluida", None)
    assert [(f["status"], f["itens_novos"]) for f in execucao["fontes"]] == [("sucesso", 2)]


def _fontes_internas_sincronizadas(caminho_db) -> None:
    """#20: a massa de exemplo pela CLI e a sync de cada fonte interna, uma de cada vez (nenhuma usa a rede)."""
    ambiente = {**os.environ, "SENTINELA_DATA": str(caminho_db.parent), "SENTINELA_SOMENTE_EXEMPLO": "0"}
    gerado = subprocess.run([sys.executable, "-m", "sentinela.cli", "interno", "gerar"], cwd=RAIZ, env=ambiente,
                            check=True, capture_output=True, text=True)
    assert "catalogo_interno/componentes" in gerado.stdout
    for fonte_id in ("catalogo_interno", "dynatrace", "servicenow", "archer", "cruzamento"):
        subprocess.run([sys.executable, "-m", "sentinela.cli", "sync", "--fonte", fonte_id], cwd=RAIZ, env=ambiente,
                       check=True, capture_output=True)
    dominios = subprocess.run([sys.executable, "-m", "sentinela.cli", "dominios"], cwd=RAIZ, env=ambiente,
                              check=True, capture_output=True, text=True)
    assert "0 rotas do Dream Bank no diretório" in dominios.stdout and "  Contas: 0 rotas" in dominios.stdout


@pytest.fixture
def servidor_com_internas(tmp_path):
    yield from _subir(tmp_path, _fontes_internas_sincronizadas, SENTINELA_SOMENTE_EXEMPLO="0")


def test_fontes_internas_pela_cli_aparecem_na_tela_como_exemplo(servidor_com_internas):
    """#20: gerada a massa e sincronizadas as fontes, cada uma tem a seção na tela Coletas, com a massa avisada; sem
    o diretório e o catálogo reais, o cruzamento roda e fica sem dado."""
    base = servidor_com_internas
    resumo = {f["id"]: f for f in httpx.get(f"{base}/api/resumo").json()["fontes"]}
    for fonte_id in ("catalogo_interno", "dynatrace", "servicenow", "archer", "cruzamento"):
        assert resumo[fonte_id]["exemplo"] is True, fonte_id
        assert resumo[fonte_id]["completude"] == 1.0, fonte_id
    assert resumo["cruzamento"]["aderencia_tipo"] == "sem_dado"    # o seed não traz o diretório nem o catálogo reais
    componentes = httpx.get(f"{base}/api/coletas/catalogo_interno").json()
    assert componentes["rotulo_item"] == "Componente" and componentes["itens"]
    assert "Massa de exemplo" in componentes["observacao"]
    primeiro = componentes["itens"][0]["id"]
    assert httpx.get(f"{base}/api/coletas/catalogo_interno/{primeiro}").json()["item"]["id"] == primeiro
    cruzamento = httpx.get(f"{base}/api/coletas/cruzamento").json()
    assert (cruzamento["rotulo_item"], cruzamento["itens"]) == ("Verificação", [])
    incidentes = httpx.get(f"{base}/api/coletas/servicenow").json()
    assert incidentes["totais"]["por_situacao"]["aberto"] == 2
    # #55: sem o diretório, o mapa de domínios fica vazio, mas a tela lista os domínios da config
    dominios = httpx.get(f"{base}/api/dominios").json()
    assert len(dominios["dominios"]) == 10 and dominios["total"]["endpoints"] == 0
    assert httpx.get(f"{base}/api/dominios/contas/rotas").json()["rotas"] == []
