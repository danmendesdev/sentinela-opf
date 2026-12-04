"""#3 e #4: resumo por fonte, semáforo, orquestrador e sincronização pela API.
#23: versão na tela e cabeçalhos de versão e cache. #40: placar da completude da visão executiva."""

from __future__ import annotations

import re
import subprocess
import time
import tomllib
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from sentinela import __version__, banco
from sentinela import app as modulo_app
from sentinela.app import criar_app, identificar_versao, renderizar_index
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, sincronizar
from sentinela.coleta_metricas.resumo import (
    MOTIVO_EXEMPLO,
    classificar_semaforo,
    montar_resumo,
    placar_completude,
)
from sentinela.nucleo import Deteccao
from sentinela.seed import semear_exemplos
from tests.conftest import CONFIG_REPO, RAIZ

T0 = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)


def ponto_cego(conn, fonte_id: str = "portal_dados") -> None:
    """Desde a #31, nenhuma fonte da config é ponto cego: o teste faz um, com a origem a descobrir."""
    conn.execute("UPDATE fonte SET origem_conhecida = 0 WHERE id = ?", (fonte_id,))


def metrica(tipo: str, aderencia: float | None = None, problemas: int = 0, riscos: int = 0) -> dict:
    return {"aderencia_tipo": tipo, "aderencia": aderencia, "problemas_abertos": problemas, "riscos_abertos": riscos}


@pytest.mark.parametrize(
    "ponto_cego, m, esperado",
    [
        (True, None, "cinza"),
        (False, None, "cinza"),
        (False, metrica("fixa", 1.0), "verde"),
        (False, metrica("fixa", 1.0, problemas=2), "amarelo"),
        (False, metrica("calculada", 0.97), "verde"),
        (False, metrica("calculada", 0.90), "amarelo"),
        (False, metrica("calculada", 0.50), "vermelho"),
        (False, metrica("calculada", 0.99, riscos=1), "vermelho"),
        (False, metrica("contagem"), "verde"),
        (False, metrica("contagem", problemas=3), "amarelo"),
        (False, metrica("sem_dado"), "cinza"),
    ],
)
def test_semaforo(ponto_cego, m, esperado):
    assert classificar_semaforo(ponto_cego, m)[0] == esperado


def test_resumo_com_exemplos(conn, config):
    semear_exemplos(conn, config)
    assert montar_resumo(conn)["totais"]["pontos_cegos"] == 0
    ponto_cego(conn)
    resumo = montar_resumo(conn)
    fontes = {f["id"]: f for f in resumo["fontes"]}
    assert [f["id"] for f in resumo["fontes"]][0] == "catalogo_openapi"

    assert fontes["pcm"]["ponto_cego"] is False  # #12
    assert fontes["iqd"]["ponto_cego"] is False  # #14
    for fonte_id in ("portal_dados",):
        f = fontes[fonte_id]
        assert f["ponto_cego"] is True
        assert f["completude"] == 0.0
        assert f["aderencia"] is None
        assert f["exemplo"] is False

    catalogo = fontes["catalogo_openapi"]
    assert (catalogo["aderencia_tipo"], catalogo["aderencia"], catalogo["exemplo"]) == ("fixa", 1.0, True)
    assert 0 < catalogo["completude"] <= 1
    assert len(catalogo["historico"]) == 6
    assert {"problemas_abertos", "riscos_abertos"} <= set(catalogo["historico"][-1])  # a tendência soma os dois

    assert fontes["service_desk"]["aderencia_tipo"] == "calculada"
    assert fontes["mqd"]["aderencia_tipo"] == "contagem"
    assert fontes["mqd"]["problemas_abertos"] > 0
    assert resumo["totais"]["pontos_cegos"] == 1
    assert resumo["pendencias"] == []  # a última foi resolvida (#10)


class ColetorTeste:
    exemplo = False

    def __init__(self, fonte_id: str, falhar: bool = False, deteccoes: list[Deteccao] | None = None,
                 demora: float = 0):
        self.fonte_id = fonte_id
        self.falhar = falhar
        self.deteccoes = deteccoes or []
        self.demora = demora
        self.cursores: list[str | None] = []

    def coletar(self, conn, cursor, agora):
        self.cursores.append(cursor)
        time.sleep(self.demora)
        conn.execute("UPDATE fonte SET descricao = 'gravado pelo coletor' WHERE id = ?", (self.fonte_id,))
        if self.falhar:
            raise RuntimeError("fonte fora do ar")
        return ResultadoColeta(cursor=f"c{len(self.cursores)}", itens_novos=1,
                               retratos=[(f"{self.fonte_id}:teste", self.deteccoes)])

    def metricas(self, conn, agora):
        return MetricasFonte.por_razao(1, 2, "fixa", aderencia=1.0)


def test_sync_incremental_usa_o_cursor(conn):
    coletor = ColetorTeste("catalogo_openapi")
    sincronizar(conn, [coletor], agora=T0)
    sincronizar(conn, [coletor], agora=T0)
    assert coletor.cursores == [None, "c1"]


def test_fonte_com_erro_nao_derruba_as_demais_nem_grava_parcial(conn):
    ruim = ColetorTeste("informes", falhar=True)
    boa = ColetorTeste("mqd", deteccoes=[Deteccao("mqd", "/x", "mqd")])
    resultados = sincronizar(conn, [ruim, boa], agora=T0)
    assert [r.status for r in resultados] == ["erro", "sucesso"]
    coleta = conn.execute("SELECT * FROM coleta WHERE fonte_id = 'informes'").fetchone()
    assert coleta["status"] == "erro"
    assert "fonte fora do ar" in coleta["erro"]
    descricao = conn.execute("SELECT descricao FROM fonte WHERE id = 'informes'").fetchone()[0]
    assert descricao != "gravado pelo coletor"
    assert conn.execute("SELECT count(*) FROM incidente").fetchone()[0] == 1

    sincronizar(conn, [ruim], agora=T0)
    assert ruim.cursores == [None, None]


def test_metrica_com_erro_marca_a_coleta(conn):
    class SemMetrica(ColetorTeste):
        def metricas(self, conn, agora):
            return MetricasFonte(aderencia_tipo="inventado")

    resultado = sincronizar(conn, [SemMetrica("guia_ux")], agora=T0)[0]
    assert resultado.status == "erro"
    assert "Métricas" in resultado.erro


def test_sincronizar_duas_vezes_nao_duplica(conn):
    coletor = ColetorTeste("mqd", deteccoes=[Deteccao("mqd", "/x", "mqd"), Deteccao("mqd", "/y", "mqd")])
    sincronizar(conn, [coletor], agora=T0)
    sincronizar(conn, [coletor], agora=T0)
    assert conn.execute("SELECT count(*) FROM incidente").fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM problema").fetchone()[0] == 2


def test_coleta_orfa_antiga_vira_erro_e_a_recente_fica(conn):
    for fonte_id, iniciada_em in (("informes", "2026-11-01T05:00:00Z"), ("guia_ux", "2026-11-01T07:30:00Z")):
        conn.execute(
            "INSERT INTO coleta (fonte_id, iniciada_em, status, exemplo) VALUES (?, ?, 'em_andamento', 0)",
            (fonte_id, iniciada_em))
    conn.commit()
    sincronizar(conn, [ColetorTeste("mqd")], agora=T0)
    estados = dict(conn.execute(
        "SELECT fonte_id, status || ':' || coalesce(erro, '') FROM coleta WHERE fonte_id IN ('informes', 'guia_ux')"))
    assert estados == {"informes": "erro:Coleta interrompida: o processo terminou antes do fim", "guia_ux": "em_andamento:"}
    # a órfã não tem duração: o processo morreu e não há medida (#26)
    assert conn.execute("SELECT duracao_s FROM coleta WHERE fonte_id = 'informes'").fetchone()[0] is None


def test_coleta_grava_a_duracao_com_sucesso_e_com_erro(conn):
    resultados = sincronizar(conn, [ColetorTeste("informes", demora=0.3),
                                    ColetorTeste("guia_ux", falhar=True, demora=0.2)], agora=T0)
    gravadas = dict(conn.execute("SELECT fonte_id, duracao_s FROM coleta WHERE fonte_id IN ('informes', 'guia_ux')"))
    assert 0.3 <= gravadas["informes"] < 5 and 0.2 <= gravadas["guia_ux"] < 5
    assert {r.fonte_id: r.duracao_s for r in resultados} == gravadas
    # o momento da sincronização é fictício (T0), mas a duração é o tempo de trabalho de verdade
    assert conn.execute("SELECT status FROM coleta WHERE fonte_id = 'guia_ux'").fetchone()[0] == "erro"


def test_migracao_da_duracao_estima_as_coletas_antigas_pelas_datas(caminho_db, monkeypatch):
    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0016"])
    conexao = banco.criar_banco(caminho_db)
    conexao.execute("INSERT INTO fonte (id, nome, tipo, ordem) VALUES ('f', 'Fonte', 'publica', 1)")
    linhas = [
        ("2026-11-01T08:00:00Z", "2026-11-01T08:01:30Z", "sucesso", None),
        ("2026-11-01T09:00:00Z", "2026-11-01T09:00:12Z", "erro", "fonte fora do ar"),
        ("2026-11-01T10:00:00Z", "2026-11-01T12:30:00Z", "erro", "Coleta interrompida: o processo terminou antes do fim"),
        ("2026-11-01T11:00:00Z", None, "em_andamento", None),
    ]
    conexao.executemany("INSERT INTO coleta (fonte_id, iniciada_em, finalizada_em, status, erro) "
                        "VALUES ('f', ?, ?, ?, ?)", linhas)
    conexao.commit()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: todas)
    assert banco.migrar(conexao)[0] == "0016_coleta_duracao"
    assert [r[0] for r in conexao.execute("SELECT duracao_s FROM coleta ORDER BY id")] == [90.0, 12.0, None, None]
    conexao.close()


def test_resumo_traz_a_duracao_tipica_das_ultimas_coletas_com_sucesso(conn):
    def gravar(duracao_s, status="sucesso", exemplo=0):
        conn.execute("INSERT INTO coleta (fonte_id, iniciada_em, finalizada_em, status, duracao_s, exemplo) "
                     "VALUES ('informes', '2026-11-01T08:00:00Z', '2026-11-01T08:00:00Z', ?, ?, ?)",
                     (status, duracao_s, exemplo))

    gravar(9999)                                   # antiga: fica fora das 10 últimas
    for segundos in (10, 20, 30, 40, 50, 60, 70, 80, 90):
        gravar(segundos)
    gravar(None)                                   # sem medida (não entra)
    gravar(5000, status="erro")                    # erro não entra na típica
    gravar(100)
    gravar(7, exemplo=1)                           # exemplo não se mistura com o real
    conn.commit()
    informes = next(f for f in montar_resumo(conn)["fontes"] if f["id"] == "informes")
    assert informes["duracao"] == {"mediana_s": 55.0, "maxima_s": 100.0, "amostras": 10}
    assert informes["ultima_coleta"]["duracao_s"] == 100.0
    guia = next(f for f in montar_resumo(conn)["fontes"] if f["id"] == "guia_ux")
    assert guia["duracao"] == {"mediana_s": None, "maxima_s": None, "amostras": 0}


def test_dado_real_substitui_exemplo_no_cartao(conn, config):
    semear_exemplos(conn, config)
    sincronizar(conn, [ColetorTeste("catalogo_openapi")], agora=T0)
    catalogo = next(f for f in montar_resumo(conn)["fontes"] if f["id"] == "catalogo_openapi")
    assert catalogo["exemplo"] is False
    assert catalogo["completude"] == 0.5
    assert len(catalogo["historico"]) == 1


def test_api_sync_e_resumo(caminho_db):
    app = criar_app(banco=caminho_db, config=CONFIG_REPO)
    cliente = TestClient(app)
    assert cliente.get("/api/sync").json() == {"execucao": None}

    resposta = cliente.post("/api/sync")
    assert resposta.status_code == 202
    assert resposta.json()["execucao"]["status"] == "em_andamento"
    app.state.sync.aguardar(timeout=30)

    execucao = cliente.get("/api/sync").json()["execucao"]
    assert execucao["status"] == "concluida"
    assert execucao["erro"] is None
    assert {f["status"] for f in execucao["fontes"]} == {"sucesso"}
    assert {f["fonte_id"] for f in execucao["fontes"]} == {
        "catalogo_openapi", "informes", "diretorio", "guia_ux", "service_desk", "mqd", "fvp"}
    assert (execucao["total_fontes"], execucao["fontes_concluidas"], execucao["fontes_com_erro"]) == (7, 7, 0)
    assert execucao["etapa"] is None
    assert all(f["duracao_s"] is not None and f["grupo"] == f["fonte_id"] for f in execucao["fontes"])

    resumo = cliente.get("/api/resumo").json()
    mqd = next(f for f in resumo["fontes"] if f["id"] == "mqd")
    assert mqd["ultima_coleta"]["status"] == "sucesso"
    assert mqd["exemplo"] is True
    assert mqd["tendencia"] is None  # um ponto só no histórico: sem comparação

    assert cliente.get("/").status_code == 200


def test_api_recusa_sync_concorrente(caminho_db):
    app = criar_app(banco=caminho_db, config=CONFIG_REPO)
    app.state.sync._execucao = {"status": "em_andamento", "fontes": []}
    resposta = TestClient(app).post("/api/sync")
    assert resposta.status_code == 409
    assert resposta.json()["detail"] == "Já existe uma sincronização em andamento."


def test_versao_do_pacote_bate_com_o_pyproject():
    with open(RAIZ / "pyproject.toml", "rb") as arquivo:
        assert tomllib.load(arquivo)["project"]["version"] == __version__


def test_identificar_versao_le_o_commit_do_git():
    versao = identificar_versao()
    commit = subprocess.run(["git", "-C", str(RAIZ), "log", "-1", "--format=%h"], capture_output=True, text=True,
                            check=True).stdout.strip()
    assert versao["versao"] == __version__
    assert versao["commit"] == commit
    assert versao["id"].startswith(f"{__version__}+{commit}")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", versao["commit_em"])


SEM_COMMIT = {"versao": __version__, "commit": None, "commit_em": None, "alterado": False, "id": __version__}


def test_identificar_versao_fora_de_um_repositorio(tmp_path):
    assert identificar_versao(tmp_path) == SEM_COMMIT


def test_identificar_versao_sem_git_instalado(monkeypatch):
    def sem_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(modulo_app.subprocess, "run", sem_git)
    assert identificar_versao() == SEM_COMMIT


MODELO_INDEX = ('<meta name="sentinela-versao" content="{{versao_id}}"><link href="estilo.css?v={{versao_id}}">'
                '<div class="marca"><span class="marca-nome">Sentinela OPF</span><!--versao--></div>')


def test_renderizar_index_com_commit_e_alteracoes_locais():
    versao = {"versao": "0.5.0", "commit": "abc1234", "commit_em": "2026-11-17T04:41:09Z", "alterado": True,
              "id": "0.5.0+abc1234.local1763354469"}
    pagina = renderizar_index(MODELO_INDEX, versao)
    assert "{{versao_id}}" not in pagina and "<!--versao-->" not in pagina
    assert 'content="0.5.0+abc1234.local1763354469"' in pagina
    assert 'estilo.css?v=0.5.0+abc1234.local1763354469"' in pagina
    assert 'title="Versão 0.5.0 · commit abc1234 com alterações locais"' in pagina
    assert 'v0.5.0 · abc1234+local · <time datetime="2026-11-17T04:41:09Z">2026-11-17T04:41:09Z</time></span>' in pagina


def test_renderizar_index_sem_commit():
    pagina = renderizar_index(MODELO_INDEX, SEM_COMMIT)
    assert f'title="Versão {__version__}">v{__version__}</span>' in pagina
    assert "<time" not in pagina


def test_html_e_respostas_levam_a_versao_e_no_cache(caminho_db):
    app = criar_app(banco=caminho_db, config=CONFIG_REPO)
    cliente = TestClient(app)
    versao = app.state.versao
    pagina = cliente.get("/")
    assert pagina.headers["content-type"].startswith("text/html")
    assert f'<meta name="sentinela-versao" content="{versao["id"]}">' in pagina.text
    assert f'app.js?v={versao["id"]}"' in pagina.text and f'estilo.css?v={versao["id"]}"' in pagina.text
    assert 'id="versao"' in pagina.text
    assert "{{versao_id}}" not in pagina.text and "<!--versao-->" not in pagina.text
    assert cliente.get("/index.html").text == pagina.text
    for caminho in ("/", f"/app.js?v={versao['id']}", "/estilo.css", "/favicon.svg", "/api/resumo", "/api/sync"):
        resposta = cliente.get(caminho)
        assert resposta.status_code == 200, caminho
        assert resposta.headers["cache-control"] == "no-cache", caminho
        assert resposta.headers["x-sentinela-versao"] == versao["id"], caminho
    assert cliente.get("/saude").json() == {"status": "ok", **versao}


# --- #24: sincronizar uma fonte, lacunas e dado de exemplo ---------------------


def test_resumo_exemplo_fica_cinza_fora_dos_totais_e_sem_botao(conn, config):
    semear_exemplos(conn, config)
    ponto_cego(conn)
    resumo = montar_resumo(conn, sincronizaveis={"catalogo_openapi", "portal_dados"})
    fontes = {f["id"]: f for f in resumo["fontes"]}
    com_exemplo = [f for f in resumo["fontes"] if f["exemplo"]]
    assert com_exemplo and all((f["semaforo"], f["semaforo_motivo"]) == ("cinza", MOTIVO_EXEMPLO) for f in com_exemplo)
    assert fontes["mqd"]["problemas_abertos"] > 0
    assert (resumo["totais"]["problemas_abertos"], resumo["totais"]["fontes_exemplo"]) == (0, len(com_exemplo))
    assert fontes["catalogo_openapi"]["sincronizavel"] is True
    assert fontes["portal_dados"]["sincronizavel"] is False  # ponto cego nunca sincroniza
    assert fontes["mqd"]["sincronizavel"] is False

    sincronizar(conn, [ColetorTeste("mqd", deteccoes=[Deteccao("mqd", "/x", "mqd"), Deteccao("mqd", "/y", "mqd")])],
                agora=T0)
    depois = montar_resumo(conn)
    mqd = next(f for f in depois["fontes"] if f["id"] == "mqd")
    assert mqd["exemplo"] is False and mqd["semaforo_motivo"] != MOTIVO_EXEMPLO
    assert depois["totais"]["problemas_abertos"] == sum(f["problemas_abertos"] for f in depois["fontes"]
                                                        if not f["exemplo"])
    assert depois["totais"]["fontes_exemplo"] == len(com_exemplo) - 1


def test_placar_da_completude_conta_o_ponto_cego_e_deixa_o_exemplo_de_fora():
    def fonte(completude, ponto_cego=False, exemplo=False) -> dict:
        return {"completude": completude, "ponto_cego": ponto_cego, "exemplo": exemplo}

    assert placar_completude([
        fonte(1.0), fonte(1.0), fonte(0.5), fonte(0.0, ponto_cego=True), fonte(1.0, exemplo=True), fonte(None),
    ]) == {"completas": 2, "parciais": 1, "pontos_cegos": 1, "sem_medicao": 2, "media": 0.625}  # (1+1+0,5+0)/4
    assert placar_completude([fonte(0.999)])["parciais"] == 1  # só 100% é completa
    assert placar_completude([fonte(1.2), fonte(0.4)])["media"] == 0.7  # completude acima de 100% conta 100%
    assert placar_completude([fonte(None), fonte(1.0, exemplo=True)])["media"] is None
    assert placar_completude([]) == {"completas": 0, "parciais": 0, "pontos_cegos": 0, "sem_medicao": 0, "media": None}


class ColetorAderencia(ColetorTeste):
    def __init__(self, fonte_id: str, aderencia: float):
        super().__init__(fonte_id)
        self.aderencia = aderencia

    def metricas(self, conn, agora):
        return MetricasFonte.por_razao(1, 1, "calculada", aderencia=self.aderencia)


def test_resumo_traz_o_placar_da_completude(conn, config):
    """#40: o ponto cego entra com 0%; o exemplo e a fonte sem métrica ficam fora da conta; a aderência não pesa."""
    semear_exemplos(conn, config)
    ponto_cego(conn)
    inicio = montar_resumo(conn)["totais"]
    assert "por_semaforo" not in inicio and "fontes_medidas" not in inicio
    assert inicio["por_completude"] == {"completas": 0, "parciais": 0, "pontos_cegos": 1,
                                        "sem_medicao": inicio["fontes"] - 1, "media": 0.0}

    sincronizar(conn, [ColetorTeste("catalogo_openapi"), ColetorAderencia("informes", 0.90),
                       ColetorAderencia("guia_ux", 0.50)], agora=T0)
    resumo = montar_resumo(conn)
    fontes = {f["id"]: f for f in resumo["fontes"]}
    assert [fontes[i]["completude"] for i in ("catalogo_openapi", "informes", "guia_ux")] == [0.5, 1.0, 1.0]
    assert fontes["guia_ux"]["semaforo"] == "vermelho"  # a aderência baixa não tira a fonte das completas
    assert (fontes["pcm"]["completude"], fontes["mqd"]["exemplo"]) == (None, True)
    assert resumo["totais"]["por_completude"] == {"completas": 2, "parciais": 1, "pontos_cegos": 1,
                                                  "sem_medicao": resumo["totais"]["fontes"] - 4, "media": 0.625}
    # #42: o tipo agrupa a linha da visão executiva; as fontes com login são do Dream Bank
    assert {f["id"] for f in resumo["fontes"] if f["tipo"] == "interna"} == {
        "service_desk", "mqd", "fvp", "quicksight", "pcm", "iqd", "portal_dados", "desconformidades",
        "planos_adequacao", "certificacoes", "historico_chamados",
        "catalogo_interno", "dynatrace", "servicenow", "archer", "cruzamento"}


class ColetorComLacunas(ColetorTeste):
    def __init__(self, fonte_id: str, lacunas):
        super().__init__(fonte_id)
        self.lacunas = lacunas

    def metricas(self, conn, agora):
        return MetricasFonte.por_razao(1, 2, "fixa", aderencia=1.0, detalhes={"lacunas": self.lacunas})


@pytest.mark.parametrize("lacunas, esperado", [
    ([f"falta {i}" for i in range(7)], [f"falta {i}" for i in range(5)]),
    ("não é lista", []),
    (None, []),
])
def test_resumo_expoe_as_lacunas_da_metrica(conn, lacunas, esperado):
    sincronizar(conn, [ColetorComLacunas("informes", lacunas)], agora=T0)
    informes = next(f for f in montar_resumo(conn)["fontes"] if f["id"] == "informes")
    assert informes["lacunas"] == esperado


def test_api_sincroniza_uma_fonte_so(caminho_db):
    app = criar_app(banco=caminho_db, config=CONFIG_REPO)
    cliente = TestClient(app)
    resposta = cliente.post("/api/sync", params={"fonte": "mqd"})
    assert resposta.status_code == 202
    assert [f["fonte_id"] for f in resposta.json()["execucao"]["fontes"]] == ["mqd"]
    app.state.sync.aguardar(timeout=30)
    execucao = cliente.get("/api/sync").json()["execucao"]
    assert (execucao["status"], execucao["fonte_id"], execucao["total_fontes"]) == ("concluida", "mqd", 1)

    for fonte in ("pcm", "nao_existe"):
        resposta = cliente.post("/api/sync", params={"fonte": fonte})
        assert resposta.status_code == 404
        assert resposta.json()["detail"] == f"A fonte '{fonte}' não tem coletor para sincronizar."

    app.state.sync._execucao = {"status": "em_andamento", "fontes": []}
    assert cliente.post("/api/sync", params={"fonte": "mqd"}).status_code == 409

    # A suíte só roda coletores de exemplo: nenhuma fonte ganha o botão do card.
    assert not any(f["sincronizavel"] or f["forcavel"] for f in cliente.get("/api/resumo").json()["fontes"])


def test_api_so_forca_a_coleta_de_uma_fonte_com_a_opcao(caminho_db, conn):
    app = criar_app(banco=caminho_db, config=CONFIG_REPO)
    cliente = TestClient(app)
    resposta = cliente.post("/api/sync", params={"forcar": "true"})
    assert resposta.status_code == 422
    assert resposta.json()["detail"] == "Forçar a coleta vale para uma fonte só: informe a fonte."
    resposta = cliente.post("/api/sync", params={"fonte": "mqd", "forcar": "true"})
    assert resposta.status_code == 422
    assert resposta.json()["detail"] == "A fonte 'mqd' não tem a opção de forçar a coleta."
    assert cliente.get("/api/sync").json()["execucao"] is None

    ponto_cego(conn)
    resumo = montar_resumo(conn, sincronizaveis={"catalogo_openapi", "portal_dados"},
                           forcaveis={"catalogo_openapi", "portal_dados"})
    fontes = {f["id"]: f for f in resumo["fontes"]}
    assert fontes["catalogo_openapi"]["forcavel"] is True
    assert fontes["portal_dados"]["forcavel"] is False      # ponto cego
    assert fontes["informes"]["forcavel"] is False
