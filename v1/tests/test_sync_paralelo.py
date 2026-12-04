"""#22: sincronização paralela por grupos, progresso por fonte e tendência pronta no resumo."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime

import pytest

from sentinela.banco import conectar
from sentinela.coleta_metricas.orquestrador import (
    ETAPA_COLETA,
    FonteNaoForcavel,
    GerenciadorSync,
    MetricasFonte,
    ResultadoColeta,
    agrupar,
    forcavel,
    informar_progresso,
    sincronizar,
)
from sentinela.coleta_metricas.resumo import tendencia_problemas

T0 = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)


class Coletor:
    """Coletor fictício: informa uma etapa, roda `acao` (a "rede") e só depois grava na própria fonte.

    `segurar` mantém a transação de escrita aberta por alguns segundos depois de gravar.
    """

    exemplo = False

    def __init__(self, fonte_id: str, grupo: str | None = None, acao=None, falhar: bool = False,
                 segurar: float = 0):
        self.fonte_id = fonte_id
        if grupo:
            self.grupo = grupo
        self.acao = acao
        self.falhar = falhar
        self.segurar = segurar

    def coletar(self, conn, cursor, agora):
        informar_progresso("Etapa do teste", feito=2, total=5)
        if self.acao:
            self.acao(self)
        conn.execute("UPDATE fonte SET descricao = 'gravado no teste' WHERE id = ?", (self.fonte_id,))
        time.sleep(self.segurar)
        if self.falhar:
            raise RuntimeError("fonte fora do ar")
        return ResultadoColeta(cursor="c1", itens_novos=1)

    def metricas(self, conn, agora):
        return MetricasFonte.por_razao(1, 1, "fixa", aderencia=1.0)


@pytest.fixture
def abrir(conn, caminho_db):
    return lambda: conectar(caminho_db)


# --- unitários -------------------------------------------------------------------


def test_agrupar_respeita_o_grupo_e_a_ordem():
    a, b, c, d = Coletor("catalogo_openapi", "portal"), Coletor("informes"), Coletor("guia_ux", "portal"), Coletor("mqd")
    assert agrupar([a, b, c, d]) == [[a, c], [b], [d]]


def test_informar_progresso_fora_da_sincronizacao_nao_faz_nada():
    informar_progresso("Sem sincronização", feito=1, total=2)


@pytest.mark.parametrize(
    "pontos, esperado",
    [([], None), ([3], None), ([3, 1], "melhorou"), ([1, 3], "piorou"), ([2, 2], "estavel"), ([5, None, 4], "melhorou")],
)
def test_tendencia_problemas(pontos, esperado):
    assert tendencia_problemas([{"problemas_abertos": p} for p in pontos]) == esperado


def test_tendencia_soma_a_fila_a_triar_e_deixa_os_riscos_de_fora():
    """#32: a triagem move incidentes da fila para um problema sem parecer melhora; o risco tem o próprio número."""
    def pontos(*trios):
        return [{"problemas_abertos": p, "a_triar": a, "riscos_abertos": r} for p, a, r in trios]

    assert tendencia_problemas(pontos((0, 9, 0), (1, 8, 0))) == "estavel"
    assert tendencia_problemas(pontos((2, 6, 0), (2, 3, 5))) == "melhorou"
    assert tendencia_problemas(pontos((3, 0, 4), (3, 1, 0))) == "piorou"


# --- integrados ------------------------------------------------------------------


def test_grupos_diferentes_rodam_ao_mesmo_tempo_e_gravam_sem_travar(conn, abrir):
    """A barreira só abre com as duas fontes coletando juntas; em fila, ela estoura o timeout."""
    barreira = threading.Barrier(2, timeout=5)

    def esperar_a_outra(_):
        barreira.wait()

    coletores = [Coletor("catalogo_openapi", acao=esperar_a_outra, segurar=0.3),
                 Coletor("informes", acao=esperar_a_outra, segurar=0.3)]
    resultados = sincronizar(conn, coletores, agora=T0, abrir_conexao=abrir)
    assert [(r.fonte_id, r.status, r.erro) for r in resultados] == [
        ("catalogo_openapi", "sucesso", None), ("informes", "sucesso", None)]
    descricoes = dict(conn.execute("SELECT id, descricao FROM fonte WHERE id IN ('catalogo_openapi', 'informes')"))
    assert set(descricoes.values()) == {"gravado no teste"}


def test_mesmo_grupo_roda_em_fila_na_ordem(conn, abrir):
    ativos, maximo, ordem = [0], [0], []
    trava = threading.Lock()

    def contar(coletor):
        with trava:
            ativos[0] += 1
            maximo[0] = max(maximo[0], ativos[0])
            ordem.append(coletor.fonte_id)
        time.sleep(0.2)
        with trava:
            ativos[0] -= 1

    coletores = [Coletor("catalogo_openapi", "portal", contar), Coletor("informes", acao=lambda _: None),
                 Coletor("guia_ux", "portal", contar)]
    sincronizar(conn, coletores, agora=T0, abrir_conexao=abrir)
    assert maximo[0] == 1
    assert ordem == ["catalogo_openapi", "guia_ux"]
    coletas = {linha["fonte_id"]: linha for linha in conn.execute("SELECT * FROM coleta")}
    assert coletas["guia_ux"]["iniciada_em"] >= coletas["catalogo_openapi"]["finalizada_em"]


def test_erro_num_grupo_nao_para_os_outros_e_todas_tem_metrica(conn, abrir):
    resultados = sincronizar(conn, [Coletor("informes", falhar=True), Coletor("mqd")], agora=T0, abrir_conexao=abrir)
    assert [r.status for r in resultados] == ["erro", "sucesso"]
    assert "fonte fora do ar" in resultados[0].erro
    com_metrica = {linha[0] for linha in conn.execute("SELECT fonte_id FROM metrica_fonte")}
    assert com_metrica == {"informes", "mqd"}
    descricao = conn.execute("SELECT descricao FROM fonte WHERE id = 'informes'").fetchone()[0]
    assert descricao != "gravado no teste"


def test_progresso_do_coletor_chega_ao_ao_progresso(conn):
    eventos = []
    sincronizar(conn, [Coletor("mqd")], agora=T0, ao_progresso=lambda fonte_id, dados: eventos.append((fonte_id, dados)))
    assert eventos[0][1]["status"] == "em_andamento"
    assert ("mqd", {"etapa": "Etapa do teste", "feito": 2, "total": 5, "item": None, "item_etapa": None}) in eventos
    final = eventos[-1][1]
    assert (final["status"], final["etapa"], final["itens_novos"]) == ("sucesso", None, 1)
    assert (final["item"], final["item_etapa"]) == (None, None)   # a tela Coletas desmarca o item no fim
    assert isinstance(final["duracao_s"], float)


def test_gerenciador_expoe_a_etapa_durante_a_coleta(abrir):
    liberar = threading.Event()
    coletor = Coletor("informes", acao=lambda _: liberar.wait(5))
    gerenciador = GerenciadorSync(abrir, lambda: [coletor])
    inicial = gerenciador.iniciar()
    assert (inicial["total_fontes"], inicial["fontes_concluidas"], inicial["fontes"][0]["grupo"]) == (1, 0, "informes")

    for _ in range(100):
        execucao = gerenciador.estado()
        if execucao["fontes"][0]["etapa"] == "Etapa do teste":
            break
        time.sleep(0.05)
    fonte = execucao["fontes"][0]
    assert (fonte["status"], fonte["feito"], fonte["total"]) == ("em_andamento", 2, 5)
    assert fonte["iniciada_em"] is not None
    assert (execucao["status"], execucao["etapa"], execucao["fontes_concluidas"]) == ("em_andamento", ETAPA_COLETA, 0)

    liberar.set()
    gerenciador.aguardar(timeout=10)
    execucao = gerenciador.estado()
    fonte = execucao["fontes"][0]
    assert (execucao["status"], execucao["etapa"], execucao["fontes_concluidas"], execucao["fontes_com_erro"]) == (
        "concluida", None, 1, 0)
    assert (fonte["status"], fonte["etapa"]) == ("sucesso", None)
    assert fonte["duracao_s"] >= 0


class ColetorForcavel(Coletor):
    """Coletor com a opção de forçar: guarda o valor de `forcar` que viu ao coletar."""

    def __init__(self, fonte_id: str) -> None:
        super().__init__(fonte_id)
        self.forcar = False
        self.forcar_visto: bool | None = None

    def coletar(self, conn, cursor, agora):
        self.forcar_visto = self.forcar
        return super().coletar(conn, cursor, agora)


def test_gerenciador_forca_a_coleta_so_da_fonte_que_tem_a_opcao(abrir):
    criados: list[Coletor] = []

    def fabrica():
        novos = [ColetorForcavel("informes"), Coletor("mqd")]
        criados.extend(novos)
        return novos

    gerenciador = GerenciadorSync(abrir, fabrica)
    assert forcavel(ColetorForcavel("informes")) and not forcavel(Coletor("mqd"))
    with pytest.raises(FonteNaoForcavel):
        gerenciador.iniciar(forcar=True)
    with pytest.raises(FonteNaoForcavel):
        gerenciador.iniciar(fonte_id="mqd", forcar=True)
    assert gerenciador.estado() is None

    execucao = gerenciador.iniciar(fonte_id="informes", forcar=True)
    assert (execucao["fonte_id"], execucao["forcada"]) == ("informes", True)
    gerenciador.aguardar(timeout=10)
    assert criados[-2].forcar_visto is True

    gerenciador.iniciar(fonte_id="informes")
    gerenciador.aguardar(timeout=10)
    assert criados[-2].forcar_visto is False   # cada sincronização monta coletores novos: forçar não fica
