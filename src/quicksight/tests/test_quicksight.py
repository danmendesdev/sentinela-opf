"""#11: coleta base do QuickSight. Massa fictícia; o QuickSight é imitado por um navegador falso.

O teste com o Firefox de verdade (marcador `navegador`) abre uma página local que imita o DOM do
QuickSight e só roda com SENTINELA_TESTE_NAVEGADOR=1.
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from sentinela.banco import conectar
from sentinela.coleta_metricas.api import criar_router
from sentinela.coleta_metricas.orquestrador import ErroItemColeta, GerenciadorSync, sincronizar
from sentinela.config import FonteConfig
from sentinela.credenciais import SERVICO
from sentinela.quicksight.coletor import (
    ABA_UNICA,
    ESPERA_MENU_CURTA_S,
    ColetorQuickSight,
    ParametrosQuickSight,
    contar_linhas,
    data_local,
    nome_de_pasta,
    nome_do_visual,
    nomes_das_abas,
    pastas_sem_colisao,
)
from sentinela.quicksight.leitura import safra_do_dashboard, visuais_da_safra
from sentinela.quicksight.navegador import (
    MENSAGEM_LOGIN,
    SUFIXOS_LOGIN,
    CsvNaoChegou,
    DashboardListado,
    ErroQuickSight,
    Exportacao,
    VisualVisto,
    csv_sem_cabecalho,
    host_permitido,
    ler_visual,
)

RAIZ = Path(__file__).resolve().parent.parent
T0 = datetime(2026, 11, 17, 13, 0, tzinfo=UTC)
DIA = "2026-11-17"
BASE = "https://sa-east-1.quicksight.aws.amazon.com/sn/account/conta-ficticia"
SENHA = "senha-ficticia-qs"
CSV = '"Instituição","Valor"\n"Banco Fictício A","10"\n"Banco Fictício B","20"\n'


def uuid(n: int) -> str:
    return f"{n:08x}-0000-4000-8000-000000000000"


def visual(dashboard: int, n: int, tipo: str = "TABLE", titulo: str | None = None,
           descricao: str | None = None) -> VisualVisto:
    return VisualVisto(f"{uuid(dashboard)}_{uuid(n)}", tipo, titulo, descricao)


Item = tuple[VisualVisto, Exportacao | Exception]


@dataclass
class DashFalso:
    nome: str
    abas: dict[str, list[Item]]          # chave "" = dashboard sem barra de abas
    datasets: list[str] | None = None
    erro_ao_abrir: Exception | None = None
    sem_desenho: int = 0                 # blocos que não desenham, ao fim de cada aba
    controles: int = 0                   # controles de filtro, no começo de cada aba
    derruba_navegador: bool = False      # o sistema encerra o Firefox enquanto este dashboard abre
    safra: tuple[str, str] | None = None   # (valor publicado, valor mais novo) do controle Referência (#36)
    corrente: dict[str, Exportacao | Exception] = field(default_factory=dict)   # o CSV de cada visual na mais nova
    # O controle de variantes (#39): o CSV de cada visual por valor; o dashboard abre no primeiro valor.
    variantes: dict[str, dict[str, Exportacao | Exception]] | None = None
    controle_variantes: str = "Item Monitorado"


@dataclass
class QuickSightFalso:
    dashboards: dict[str, DashFalso] = field(default_factory=dict)
    aberturas: int = 0
    fechamentos: int = 0
    logins: int = 0
    resets: int = 0
    caiu: bool = False
    exportacoes: int = 0
    abertos: list[str] = field(default_factory=list)
    relogio: float = 0.0
    minutos_por_dashboard: float = 0.0
    kwargs: dict = field(default_factory=dict)
    vistos: list[str] = field(default_factory=list)     # blocos que vieram para a tela
    pedidos: list[str] = field(default_factory=list)    # visuais cujo CSV foi pedido
    segundos_bloco: float = 0.0                          # quanto cada bloco leva para vir à tela (#27)
    tempos_csv: dict[str, float] = field(default_factory=dict)   # as fases de cada pedido, que o relógio anda (#27)
    escolhas: list[tuple[str, str, str | None]] = field(default_factory=list)   # (aba, controle, valor) (#36)
    esperas_menu: dict[str, float | None] = field(default_factory=dict)   # a espera do menu de cada pedido (#47)

    def fabrica(self, **kwargs) -> NavegadorFalso:
        self.kwargs = kwargs
        return NavegadorFalso(self)


class NavegadorFalso:
    def __init__(self, qs: QuickSightFalso) -> None:
        self.qs = qs
        self.dash: DashFalso | None = None
        self.aba = ""
        self.valor: str | None = None        # o valor escolhido no controle; abrir o dashboard volta ao publicado
        self.variante: str | None = None     # o valor do controle de variantes; abrir o dashboard volta ao primeiro

    def abrir(self) -> None:
        self.qs.aberturas += 1

    def fechar(self) -> None:
        self.qs.fechamentos += 1

    def entrar(self, conta, usuario, senha) -> str:
        self.qs.logins += 1
        if (conta, usuario, senha()) != ("conta-ficticia", "usuario-ficticio", SENHA):
            raise ErroQuickSight(MENSAGEM_LOGIN.format(segundos=90))
        return BASE

    def listar_dashboards(self) -> list[DashboardListado]:
        return [DashboardListado(i, d.nome, f"{BASE}/dashboards/{i}") for i, d in self.qs.dashboards.items()]

    def vivo(self) -> bool:
        return not self.qs.caiu

    def abrir_dashboard(self, url: str) -> None:
        if self.qs.caiu:
            raise RuntimeError("Tried to run command without establishing a connection")
        dashboard_id = url.rsplit("/", 1)[-1]
        self.qs.abertos.append(dashboard_id)
        if self.qs.dashboards[dashboard_id].derruba_navegador:
            self.qs.caiu = True
            raise RuntimeError("WebDriver session does not exist, or is not active")
        self.qs.relogio += self.qs.minutos_por_dashboard * 60
        self.dash = self.qs.dashboards[dashboard_id]
        if self.dash.erro_ao_abrir:
            raise self.dash.erro_ao_abrir
        self.aba = next(iter(self.dash.abas))
        self.valor = self.dash.safra[0] if self.dash.safra else None
        self.variante = next(iter(self.dash.variantes)) if self.dash.variantes else None

    def escolher_no_controle(self, controle: str, valor: str | None = None) -> tuple[str, str]:
        self.qs.escolhas.append((self.aba, controle, valor))
        if self.dash.variantes is not None and controle == self.dash.controle_variantes:
            if valor not in self.dash.variantes:
                raise ErroQuickSight(f"O valor '{valor}' não está na lista do controle '{controle}'")
            atual, self.variante = self.variante, valor
            return atual, valor
        if self.dash.safra is None:
            raise ErroQuickSight(f"O controle '{controle}' não está na aba")
        atual, self.valor = self.valor, valor or self.dash.safra[1]
        return atual, self.valor

    def datasets(self):
        return self.dash.datasets

    def abas(self) -> list[str]:
        return [] if list(self.dash.abas) == [""] else list(self.dash.abas)

    def ir_para_aba(self, indice: int, nome: str) -> None:
        assert list(self.dash.abas)[indice] == nome
        self.aba = nome

    def blocos(self) -> list[str]:
        indice = list(self.dash.abas).index(self.aba)
        return ([f"ctl{indice}_{i}" for i in range(self.dash.controles)]
                + [v.id for v, _ in self.dash.abas[self.aba]]
                + [f"blk_vazio{indice}{i}" for i in range(self.dash.sem_desenho)])

    def ver_bloco(self, bloco_id: str) -> VisualVisto | None:
        self.qs.vistos.append(bloco_id)
        self.qs.relogio += self.qs.segundos_bloco
        if bloco_id.startswith("ctl"):
            return None
        if bloco_id.startswith("blk_vazio"):
            return VisualVisto(bloco_id, "DESCONHECIDO", None, None, desenhado=False)
        return next(v for v, _ in self.dash.abas[self.aba] if v.id == bloco_id)

    def exportar_csv(self, visual_id: str, espera_menu: float | None = None) -> Exportacao:
        self.qs.exportacoes += 1
        self.qs.pedidos.append(visual_id)
        self.qs.esperas_menu[visual_id] = espera_menu
        resposta = dict((v.id, r) for v, r in self.dash.abas[self.aba])[visual_id]
        if self.dash.safra and self.valor != self.dash.safra[0]:
            resposta = self.dash.corrente[visual_id]
        if self.dash.variantes is not None:
            resposta = self.dash.variantes[self.variante].get(visual_id, resposta)
        if isinstance(resposta, Exception):
            self.qs.relogio += sum(getattr(resposta, "tempos", {}).values())
            raise resposta
        if self.qs.tempos_csv:
            self.qs.relogio += sum(self.qs.tempos_csv.values())
            return replace(resposta, tempos=dict(self.qs.tempos_csv))
        return resposta

    def print_png(self) -> bytes:
        return b"\x89PNG-ficticio"

    def voltar_ao_original(self) -> bool:
        if self.qs.caiu:
            raise RuntimeError("Tried to run command without establishing a connection")
        self.qs.resets += 1
        return False


def ok(texto: str = CSV) -> Exportacao:
    return Exportacao("exportado", texto)


def dash_pagamentos() -> DashFalso:
    """Dashboard 1: duas abas, colisão de nomes, menu desligado, visual encoberto e caixa de texto."""
    return DashFalso("Painel Fictício: Pagamentos/PIX", {
        "Visão Geral": [
            (visual(1, 1, "TEXT_BOX", "Text Box"), ok()),
            (visual(1, 2, "PIVOT_TABLE", "Geral"), ok()),
            (visual(1, 3, "PIVOT_TABLE", "Geral"), Exportacao("sem_menu")),
            (visual(1, 4, "LINE_CHART", None, "Sum of Valor by Data"), ok('"Data","Valor"\n"2026-11-01","3"\n')),
            (visual(1, 5, "TABLE", "Detalhe"), Exportacao("encoberto")),
        ],
        "Evidências": [
            (visual(1, 6, "TABLE", "Evidências"), ok('"a","b"\n"1","linha\nquebrada"\n')),
        ],
    }, datasets=["vw_ficticia_pagamentos", "vw_ficticia_evidencias"], sem_desenho=1, controles=1)


def dash_unico() -> DashFalso:
    return DashFalso("Monitoramento Fictício", {"": [(visual(2, 1, "VERTICAL_BARS", "Status"), ok())]})


def fonte(**parametros) -> FonteConfig:
    return FonteConfig(nome="Dashboards do QuickSight", chave_credencial="quicksight", parametros=parametros)


def credenciais(chave: str) -> str:
    return {"quicksight_conta": "conta-ficticia", "quicksight_usuario": "usuario-ficticio", "quicksight": SENHA}[chave]


def coletor(qs: QuickSightFalso, tmp_path: Path, credencial=credenciais, **parametros) -> ColetorQuickSight:
    return ColetorQuickSight("quicksight", fonte(**parametros), navegador=qs.fabrica, diretorio=tmp_path / "dados",
                             credencial=credencial, relogio=lambda: qs.relogio)


def arquivos(tmp_path: Path) -> list[str]:
    pasta = tmp_path / "dados"
    return sorted(p.relative_to(pasta).as_posix() for p in pasta.rglob("*") if p.is_file()) if pasta.exists() else []


@pytest.fixture
def qs() -> QuickSightFalso:
    return QuickSightFalso({uuid(1): dash_pagamentos(), uuid(2): dash_unico()})


# --- unitários -----------------------------------------------------------------------
def test_nome_de_pasta_mantem_acentos_e_tira_o_que_quebra_caminho():
    assert nome_de_pasta("Área: gestão/desconformidades 2.0") == "Área gestão desconformidades 2.0"
    assert nome_de_pasta('x?*"<>|y\tz') == "x y z"
    assert nome_de_pasta("  ..oculto. ") == "oculto"
    assert nome_de_pasta("..") == "sem nome"
    assert nome_de_pasta(None) == "sem nome"
    assert len(nome_de_pasta("a" * 200)) == 80


def test_ler_visual_separa_tipo_titulo_e_descricao():
    v = ler_visual("d_v", "PIVOT_TABLE - Geral", "Pivot table, Count of Valor by Instituição")
    assert (v.tipo, v.titulo, v.descricao, v.tem_dados) == ("PIVOT_TABLE", "Geral", "Count of Valor by Instituição", True)
    v = ler_visual("d_v", "PIVOT_TABLE", "Pivot table, Average of % Até 8hs by Conglomerado, Reportador")
    assert (v.titulo, v.descricao) == (None, "Average of % Até 8hs by Conglomerado, Reportador")
    assert nome_do_visual(v) == "Average of % Até 8hs by Conglomerado, Reportador"
    assert ler_visual("d_v", "LINE_CHART - Taxa - diária", "Line chart").titulo == "Taxa - diária"
    assert ler_visual("d_v", "TEXT_BOX - Text Box", "Text box").tem_dados is False
    assert nome_do_visual(ler_visual("d_v", "KPI", "")) == "KPI"


def test_nomes_repetidos_ganham_sufixo_e_abas_sem_barra_viram_aba_unica():
    pastas = pastas_sem_colisao([(f"d_{uuid(10)}", "Geral"), (f"d_{uuid(11)}", "geral"), (f"d_{uuid(12)}", "Outro")])
    assert list(pastas.values()) == ["Geral [0000000a]", "geral [0000000b]", "Outro"]
    assert nomes_das_abas([]) == [ABA_UNICA]
    assert nomes_das_abas(["Geral", "Resumo", "Geral"]) == ["Geral (1)", "Resumo", "Geral (3)"]


def test_contar_linhas_e_data_de_brasilia():
    assert contar_linhas('"a","b"\n"1","linha\nquebrada"\n"2","x"\n') == 2
    assert contar_linhas('"a","b"\n') == 0
    assert contar_linhas("") == 0
    assert data_local(datetime(2026, 11, 18, 1, 0, tzinfo=UTC)) == "2026-11-17"


def test_senha_so_vai_para_a_pagina_de_login_da_aws():
    assert host_permitido("https://sa-east-1.signin.aws/platform/login", SUFIXOS_LOGIN)
    assert host_permitido("https://signin.aws.amazon.com/oauth", SUFIXOS_LOGIN)
    assert not host_permitido("http://sa-east-1.signin.aws/platform/login", SUFIXOS_LOGIN)
    assert not host_permitido("https://signin.aws.exemplo.com/", SUFIXOS_LOGIN)
    assert not host_permitido("https://falsosignin.aws/", SUFIXOS_LOGIN)


def test_parametros_desconhecidos_sao_recusados():
    with pytest.raises(ValueError):
        ParametrosQuickSight.model_validate({"senha": "x"})
    with pytest.raises(ValueError):
        ParametrosQuickSight.model_validate({"minutos_por_sync": 0})


def test_fila_comeca_pelos_nunca_exportados_e_deixa_as_falhas_por_ultimo(tmp_path):
    c = ColetorQuickSight("quicksight", fonte(), diretorio=tmp_path)
    listados = [DashboardListado(uuid(i), nome, "") for i, nome in enumerate(
        ["Falhou", "Antigo", "Novo", "Recente", "Desligado", "Mais antigo", "Forçado e falhou"])]
    conhecidos = {
        uuid(0): {"exportado_em": None, "tentado_em": "2026-11-17T10:00:00Z", "erro": "Falha"},
        uuid(1): {"exportado_em": "2026-11-09T10:00:00Z", "tentado_em": None, "erro": None},
        uuid(3): {"exportado_em": "2026-11-12T10:00:00Z", "tentado_em": None, "erro": None},   # na validade (7 dias)
        uuid(4): {"exportado_em": None, "tentado_em": None, "erro": None, "ingestao_ativa": 0},  # forçar também pula
        uuid(5): {"exportado_em": "2026-11-01T10:00:00Z", "tentado_em": None, "erro": None},
        # exportação boa na validade, mas a última tentativa falhou: a validade só vale para o sucesso
        uuid(6): {"exportado_em": "2026-11-15T10:00:00Z", "tentado_em": "2026-11-17T09:00:00Z", "erro": "Falha"},
    }
    assert [d.nome for d in c.fila(listados, conhecidos, T0)] == [
        "Novo", "Mais antigo", "Antigo", "Falhou", "Forçado e falhou"]
    c.forcar = True
    assert [d.nome for d in c.fila(listados, conhecidos, T0)] == [
        "Novo", "Mais antigo", "Antigo", "Recente", "Falhou", "Forçado e falhou"]


def test_falha_recente_abre_o_navegador_mesmo_com_a_lista_na_validade(tmp_path):
    c = ColetorQuickSight("quicksight", fonte(), diretorio=tmp_path)
    cursor = "2026-11-16T10:00:00Z"   # lista vista dentro da validade
    recente = {"visivel": 1, "exportado_em": "2026-11-15T10:00:00Z", "tentado_em": "2026-11-15T10:00:00Z",
               "erro": None}
    assert not c._ha_o_que_fazer({uuid(1): recente}, cursor, T0)
    falhou = {**recente, "tentado_em": "2026-11-17T09:00:00Z", "erro": "Falha na aba 'X': O CSV não chegou em 180 s"}
    assert c._ha_o_que_fazer({uuid(1): falhou}, cursor, T0)


# --- integrados (SQLite temporário e navegador falso) ----------------------------------
def test_exporta_cada_visual_na_hierarquia_e_registra_no_banco(conn, qs, tmp_path):
    resultado = sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)[0]
    assert resultado.status == "sucesso", resultado.erro
    assert (resultado.itens_novos, resultado.itens_alterados) == (2, 2)
    assert (qs.aberturas, qs.logins, qs.fechamentos) == (1, 1, 1)
    assert qs.resets == 2
    assert qs.kwargs["pasta_downloads"] == tmp_path / "dados" / "quicksight" / ".parcial" / "downloads"

    d1 = "quicksight/Painel Fictício Pagamentos PIX"
    assert arquivos(tmp_path) == sorted([
        f"{d1}/Visão Geral/{DIA}.png",
        f"{d1}/Visão Geral/Geral [00000002]/{DIA}.csv",
        f"{d1}/Visão Geral/Sum of Valor by Data/{DIA}.csv",
        f"{d1}/Evidências/{DIA}.png",
        f"{d1}/Evidências/Evidências/{DIA}.csv",
        f"quicksight/Monitoramento Fictício/{ABA_UNICA}/{DIA}.png",
        f"quicksight/Monitoramento Fictício/{ABA_UNICA}/Status/{DIA}.csv",
    ])
    assert (tmp_path / "dados" / d1 / "Visão Geral" / "Geral [00000002]" / f"{DIA}.csv").read_text("utf-8") == CSV

    linha = conn.execute("SELECT * FROM dashboard WHERE id = ?", (uuid(1),)).fetchone()
    assert (linha["nome"], linha["pasta"], linha["erro"]) == ("Painel Fictício: Pagamentos/PIX", d1, None)
    assert json.loads(linha["datasets"]) == ["vw_ficticia_pagamentos", "vw_ficticia_evidencias"]
    assert linha["exportado_em"] == linha["tentado_em"] == linha["visto_em"] == "2026-11-17T13:00:00Z"
    visuais = conn.execute("SELECT * FROM dashboard_visual WHERE dashboard_id = ? ORDER BY aba_ordem, ordem",
                           (uuid(1),)).fetchall()
    assert [(r["aba"], r["ordem"], r["tipo"], r["nome"], r["situacao"]) for r in visuais] == [
        ("Visão Geral", 0, "TEXT_BOX", "Text Box", "nao_se_aplica"),
        ("Visão Geral", 1, "PIVOT_TABLE", "Geral", "exportado"),
        ("Visão Geral", 2, "PIVOT_TABLE", "Geral", "sem_menu"),
        ("Visão Geral", 3, "LINE_CHART", "Sum of Valor by Data", "exportado"),
        ("Visão Geral", 4, "TABLE", "Detalhe", "encoberto"),
        ("Visão Geral", 5, "DESCONHECIDO", "Visual sem desenho [vazio00]", "sem_desenho"),
        ("Evidências", 0, "TABLE", "Evidências", "exportado"),
        ("Evidências", 1, "DESCONHECIDO", "Visual sem desenho [vazio10]", "sem_desenho"),
    ]
    evidencias = visuais[-2]
    assert (evidencias["linhas"], evidencias["bytes"], evidencias["arquivo"], evidencias["exportado_em"]) == (
        1, len('"a","b"\n"1","linha\nquebrada"\n'), f"{d1}/Evidências/Evidências/{DIA}.csv", "2026-11-17T13:00:00Z")
    assert visuais[2]["arquivo"] is None
    assert conn.execute("SELECT COUNT(*) FROM dashboard_visual WHERE situacao = 'exportado'").fetchone()[0] == 4

    metricas = coletor(qs, tmp_path).metricas(conn, T0)
    assert (metricas.completude, metricas.aderencia_tipo, metricas.aderencia) == (1.0, "fixa", 1.0)
    assert metricas.detalhes["lacunas"] == []
    assert metricas.detalhes["datasets"] == 2
    assert metricas.detalhes["observacoes"] == [
        "4 visuais exportados em CSV (6 linhas)",
        "1 visual sem a opção de exportar (o autor desligou)",
        "1 visual atrás de outro visual (um controle da aba escolhe qual aparece)",
    ]
    assert metricas.detalhes["avisos"] == ["2 visuais em 1 dashboard não desenharam na tela a tempo e ficaram sem CSV"]
    assert metricas.detalhes["visuais_sem_desenho"] == 2
    assert linha["sem_desenho"] == 2
    assert not (tmp_path / "dados" / "quicksight" / ".parcial").exists()


def test_dashboard_com_falha_nao_entrega_nada_e_vira_lacuna_ate_dar_certo(conn, qs, tmp_path):
    dash = qs.dashboards[uuid(1)]
    item_ok = dash.abas["Evidências"][0]
    dash.abas["Evidências"] = [(item_ok[0], ErroQuickSight("O QuickSight recusou a exportação: Export failed"))]
    resultado = sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)[0]
    assert resultado.status == "sucesso", resultado.erro
    assert not any("Pagamentos" in a for a in arquivos(tmp_path))
    assert any("Monitoramento Fictício" in a for a in arquivos(tmp_path))
    linha = conn.execute("SELECT * FROM dashboard WHERE id = ?", (uuid(1),)).fetchone()
    assert linha["exportado_em"] is None and linha["tentado_em"] == "2026-11-17T13:00:00Z"
    assert linha["erro"] == ("Falha na aba 'Evidências', visual 'Evidências': O QuickSight recusou a exportação: "
                             "Export failed")
    assert conn.execute("SELECT COUNT(*) FROM dashboard_visual WHERE dashboard_id = ?", (uuid(1),)).fetchone()[0] == 0
    assert qs.resets == 2
    metricas = coletor(qs, tmp_path).metricas(conn, T0)
    assert (metricas.completude_numerador, metricas.completude_denominador) == (1, 2)
    assert metricas.detalhes["lacunas"] == [f"Painel Fictício: Pagamentos/PIX: {linha['erro']}"]

    dash.abas["Evidências"] = [item_ok]
    qs.abertos.clear()
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0 + timedelta(hours=1))
    assert qs.abertos == [uuid(1)]
    assert conn.execute("SELECT erro FROM dashboard WHERE id = ?", (uuid(1),)).fetchone()[0] is None
    assert coletor(qs, tmp_path).metricas(conn, T0).detalhes["lacunas"] == []


def test_visual_sem_csv_no_prazo_fica_de_fora_e_o_dashboard_segue(conn, qs, tmp_path):
    """17/11/2026: uma tabela enorme não gerava o CSV em 180 s e derrubava o dashboard inteiro, de 13 abas."""
    dash = qs.dashboards[uuid(1)]
    evidencias = dash.abas["Evidências"][0]
    dash.abas["Evidências"] = [(visual(1, 7, "TABLE", "Tabela Enorme"), CsvNaoChegou("O CSV não chegou em 180 s")),
                               evidencias]
    resultado = sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)[0]
    assert resultado.status == "sucesso", resultado.erro
    assert qs.abertos == [uuid(2), uuid(1), uuid(1)]   # recarregou para interromper a geração atrasada
    linha = conn.execute("SELECT * FROM dashboard WHERE id = ?", (uuid(1),)).fetchone()
    assert (linha["erro"], linha["exportado_em"]) == (None, "2026-11-17T13:00:00Z")
    visuais = {r["nome"]: (r["situacao"], r["arquivo"]) for r in conn.execute(
        "SELECT nome, situacao, arquivo FROM dashboard_visual WHERE dashboard_id = ? AND aba = 'Evidências'",
        (uuid(1),))}
    assert visuais == {
        "Tabela Enorme": ("tempo_esgotado", None),
        "Evidências": ("exportado", f"quicksight/Painel Fictício Pagamentos PIX/Evidências/Evidências/{DIA}.csv"),
        "Visual sem desenho [vazio10]": ("sem_desenho", None),
    }
    metricas = coletor(qs, tmp_path).metricas(conn, T0)
    assert metricas.completude == 1.0 and metricas.detalhes["visuais_sem_tempo"] == 1
    assert ("1 visual em 1 dashboard não entregou o CSV em 180 s e fica de fora; a cada exportação, um por aba é "
            "pedido de novo" in metricas.detalhes["avisos"])
    visao = coletor(qs, tmp_path).visao_operacional(conn, T0)
    assert visao["totais"]["tempo_esgotado"] == 1
    assert next(i for i in visao["itens"] if i["id"] == uuid(1))["tempo_esgotado"] == 1


def test_tres_seguidos_na_mesma_aba_param_a_aba_e_o_dashboard_segue(conn, tmp_path):
    """17/11/2026: numa aba, nenhum visual entregava o CSV, e os 3 seguidos derrubavam o dashboard inteiro (#29)."""
    atraso = CsvNaoChegou("O CSV não chegou em 180 s")
    parada = [(visual(3, i, "TABLE", f"Tabela {i}"), atraso) for i in range(1, 4)] + [
        (visual(3, 4, "TABLE", "Tabela 4"), ok()), (visual(3, 5, "TEXT_BOX", "Texto"), ok())]
    intercalados = [(visual(4, 1, "TABLE", "Tabela 1"), atraso), (visual(4, 2, "TABLE", "Tabela 2"), atraso),
                    (visual(4, 3, "TABLE", "Pequena"), ok()),
                    (visual(4, 4, "TABLE", "Tabela 4"), atraso), (visual(4, 5, "TABLE", "Tabela 5"), atraso)]
    qs = QuickSightFalso({uuid(3): DashFalso("A Aba Parada", {"Parada": parada, "Boa": [(visual(3, 6), ok())]}),
                          uuid(4): DashFalso("B Intercalados", {"": intercalados})})
    resultado = sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)[0]
    assert resultado.status == "sucesso"
    assert {r["nome"]: r["erro"] for r in conn.execute("SELECT nome, erro FROM dashboard")} == {
        "A Aba Parada": None, "B Intercalados": None}
    assert [p for p in qs.pedidos if p.startswith(uuid(3))] == [visual(3, n).id for n in (1, 2, 3, 6)]

    def situacoes(n: int) -> list[tuple]:
        return [tuple(r) for r in conn.execute(
            "SELECT aba, situacao, tentado_em FROM dashboard_visual WHERE dashboard_id = ? ORDER BY aba_ordem, ordem",
            (uuid(n),))]
    pedido = "2026-11-17T13:00:00Z"
    assert situacoes(3) == [("Parada", "tempo_esgotado", pedido)] * 3 + [
        ("Parada", "aba_sem_exportacao", None), ("Parada", "nao_se_aplica", None), ("Boa", "exportado", pedido)]
    assert [s for _, s, _ in situacoes(4)] == [
        "tempo_esgotado", "tempo_esgotado", "exportado", "tempo_esgotado", "tempo_esgotado"]
    metricas = coletor(qs, tmp_path).metricas(conn, T0)
    assert metricas.completude == 1.0 and metricas.detalhes["visuais_aba_sem_exportacao"] == 1
    assert ("1 visual em 1 dashboard ficou de fora sem ser pedido, porque a aba parou de entregar o CSV (3 visuais "
            "seguidos sem CSV no prazo); a cada exportação, um por aba é pedido de novo") in metricas.detalhes["avisos"]
    visao = coletor(qs, tmp_path).visao_operacional(conn, T0)
    assert (visao["totais"]["aba_sem_exportacao"], visao["totais"]["tempo_esgotado"]) == (1, 7)


def test_seis_seguidos_em_mais_de_uma_aba_derrubam_o_dashboard(conn, tmp_path):
    """Duas abas paradas em sequência, sem nenhum CSV entre elas: é o QuickSight que não está exportando."""
    atraso = CsvNaoChegou("O CSV não chegou em 180 s")
    qs = QuickSightFalso({uuid(3): DashFalso("Painel Parado", {
        "Aba 1": [(visual(3, i, "TABLE", f"Tabela {i}"), atraso) for i in range(1, 5)],
        "Aba 2": [(visual(3, i, "TABLE", f"Tabela {i}"), atraso) for i in range(5, 9)],
    })})
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    erro = conn.execute("SELECT erro FROM dashboard WHERE id = ?", (uuid(3),)).fetchone()[0]
    assert erro == "Falha na aba 'Aba 2', visual 'Tabela 7': O CSV não chegou em 180 s (6 visuais seguidos)"
    assert qs.pedidos == [visual(3, n).id for n in (1, 2, 3, 5, 6, 7)]   # a Tabela 4 nem foi pedida


def dash_retomado() -> DashFalso:
    """Falha no último visual da segunda aba, depois de exportar, esgotar o tempo e achar um sem menu."""
    return DashFalso("Painel Retomado", {
        "Aba 1": [(visual(5, 1, "TABLE", "Tabela A"), ok()),
                  (visual(5, 2, "TABLE", "Lenta"), CsvNaoChegou("O CSV não chegou em 180 s")),
                  (visual(5, 3, "TABLE", "Sem menu"), Exportacao("sem_menu"))],
        "Aba 2": [(visual(5, 4, "TABLE", "Tabela B"), ok('"x"\n"1"\n')),
                  (visual(5, 5, "TABLE", "Quebra"), ErroQuickSight("O QuickSight recusou a exportação: Export failed"))],
    })


def pasta_retomada(tmp_path: Path, n: int) -> Path:
    return tmp_path / "dados" / "quicksight" / ".parcial" / uuid(n)


def test_dashboard_que_falha_guarda_o_que_fez_e_a_tentativa_seguinte_retoma(conn, tmp_path):
    """17/11/2026: dois dashboards falharam pelos 3 sem tempo seguidos e perderam tudo o que tinham exportado."""
    dash = dash_retomado()
    qs = QuickSightFalso({uuid(5): dash})
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    ids = [visual(5, n).id for n in range(1, 6)]
    assert qs.pedidos == ids
    linha = conn.execute("SELECT exportado_em, erro FROM dashboard WHERE id = ?", (uuid(5),)).fetchone()
    assert linha["exportado_em"] is None and "Export failed" in linha["erro"]
    assert conn.execute("SELECT COUNT(*) FROM dashboard_visual").fetchone()[0] == 0   # nada pela metade no banco
    assert not any("Painel Retomado" in a for a in arquivos(tmp_path))
    manifesto = json.loads((pasta_retomada(tmp_path, 5) / "manifesto.json").read_text(encoding="utf-8"))
    assert manifesto["iniciada_em"] == "2026-11-17T13:00:00Z"
    assert {i: e["situacao"] for i, e in manifesto["visuais"].items()} == {
        ids[0]: "exportado", ids[1]: "tempo_esgotado", ids[2]: "sem_menu", ids[3]: "exportado"}
    item = coletor(qs, tmp_path).item_operacional(conn, uuid(5), T0 + timedelta(hours=1))["item"]
    assert item["situacao"] == "erro"
    assert item["retomada"] == {"visuais": 4, "exportados": 2, "sem_tempo": 1, "iniciada_em": "2026-11-17T13:00:00Z",
                                "valida_ate": "2026-11-18T13:00:00Z"}

    dash.abas["Aba 2"][1] = (visual(5, 5, "TABLE", "Quebra"), ok())
    qs.pedidos.clear()
    qs.vistos.clear()
    depois = T0 + timedelta(hours=20)            # 06:00 de 18/11 em Brasília
    sincronizar(conn, [coletor(qs, tmp_path)], agora=depois)
    assert qs.pedidos == [ids[4]] and qs.vistos == [ids[4]]   # o resto nem volta para a tela
    linha = conn.execute("SELECT exportado_em, erro FROM dashboard WHERE id = ?", (uuid(5),)).fetchone()
    assert (linha["exportado_em"], linha["erro"]) == ("2026-11-18T09:00:00Z", None)
    visuais = {r["nome"]: (r["situacao"], r["arquivo"], r["exportado_em"], r["tentado_em"]) for r in conn.execute(
        "SELECT nome, situacao, arquivo, exportado_em, tentado_em FROM dashboard_visual")}
    base = "quicksight/Painel Retomado"
    assert visuais == {
        "Tabela A": ("exportado", f"{base}/Aba 1/Tabela A/2026-11-17.csv", "2026-11-17T13:00:00Z",
                     "2026-11-17T13:00:00Z"),
        "Lenta": ("tempo_esgotado", None, None, "2026-11-17T13:00:00Z"),
        "Sem menu": ("sem_menu", None, None, "2026-11-17T13:00:00Z"),
        "Tabela B": ("exportado", f"{base}/Aba 2/Tabela B/2026-11-17.csv", "2026-11-17T13:00:00Z",
                     "2026-11-17T13:00:00Z"),
        "Quebra": ("exportado", f"{base}/Aba 2/Quebra/2026-11-18.csv", "2026-11-18T09:00:00Z",
                   "2026-11-18T09:00:00Z"),
    }
    assert (tmp_path / "dados" / f"{base}/Aba 2/Tabela B/2026-11-17.csv").read_text(encoding="utf-8") == '"x"\n"1"\n'
    assert not (tmp_path / "dados" / "quicksight" / ".parcial").exists()
    assert coletor(qs, tmp_path).item_operacional(conn, uuid(5), depois)["item"]["retomada"] is None


@pytest.mark.parametrize("caso", ["vencida", "forcada", "desligada", "ilegivel", "csv_sumiu", "sem_retomada"])
def test_retomada_que_nao_vale_recomeca_o_dashboard(conn, tmp_path, caso):
    dash = dash_retomado()
    qs = QuickSightFalso({uuid(5): dash})
    parametros = {"horas_retomada": 0} if caso == "sem_retomada" else {}
    sincronizar(conn, [coletor(qs, tmp_path, **parametros)], agora=T0)
    pasta = pasta_retomada(tmp_path, 5)
    assert pasta.exists() == (caso != "sem_retomada")
    (tmp_path / "dados" / "quicksight" / ".parcial" / "000").mkdir(parents=True)   # pasta do formato antigo
    dash.abas["Aba 2"][1] = (visual(5, 5, "TABLE", "Quebra"), ok())
    qs.pedidos.clear()
    novo = coletor(qs, tmp_path, **parametros)
    agora = T0 + timedelta(hours=1)
    if caso == "vencida":
        agora = T0 + timedelta(hours=25)
    elif caso == "forcada":
        novo.forcar = True
    elif caso == "ilegivel":
        (pasta / "manifesto.json").write_text("{quebrado", encoding="utf-8")
    elif caso == "csv_sumiu":
        manifesto = json.loads((pasta / "manifesto.json").read_text(encoding="utf-8"))
        (pasta / manifesto["visuais"][visual(5, 1).id]["arquivo"]).unlink()
    elif caso == "desligada":
        novo.alterar_ingestao(conn, uuid(5), False, "Pessoa Fictícia", "teste", T0)
        conn.commit()
        sincronizar(conn, [novo], agora=agora)
        assert qs.pedidos == [] and not (tmp_path / "dados" / "quicksight" / ".parcial").exists()
        return
    sincronizar(conn, [novo], agora=agora)
    ids = [visual(5, n).id for n in range(1, 6)]
    esperado = {"csv_sumiu": [ids[0], ids[4]]}.get(caso, ids)   # o sem tempo do ciclo não é pedido de novo
    assert qs.pedidos == esperado
    assert conn.execute("SELECT erro FROM dashboard WHERE id = ?", (uuid(5),)).fetchone()[0] is None
    assert not (tmp_path / "dados" / "quicksight" / ".parcial").exists()


def test_visuais_sem_tempo_conhecidos_sao_pulados_e_um_por_aba_e_pedido_primeiro(conn, tmp_path):
    atraso = CsvNaoChegou("O CSV não chegou em 180 s")
    aba1 = [(visual(6, 1, "TABLE", "Lenta 1"), atraso), (visual(6, 2, "TABLE", "Lenta 2"), atraso),
            (visual(6, 3, "TABLE", "Pequena"), ok())]
    aba2 = [(visual(6, 4, "TABLE", "Lenta 3"), atraso), (visual(6, 5, "TABLE", "Outra"), ok())]
    qs = QuickSightFalso({uuid(6): DashFalso("Painel Lento", {"Aba 1": aba1, "Aba 2": aba2})})
    lenta1, lenta2, pequena, lenta3, outra = (visual(6, n).id for n in range(1, 6))

    def estado() -> dict[str, tuple]:
        return {r["id"]: (r["situacao"], r["tentado_em"]) for r in conn.execute(
            "SELECT id, situacao, tentado_em FROM dashboard_visual WHERE dashboard_id = ?", (uuid(6),))}

    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    assert qs.pedidos == [lenta1, lenta2, pequena, lenta3, outra]
    assert len(qs.abertos) == 4                                   # abriu e recarregou depois de cada sem tempo

    qs.pedidos.clear()
    qs.abertos.clear()
    semana = T0 + timedelta(days=8)
    sincronizar(conn, [coletor(qs, tmp_path)], agora=semana)
    # em cada aba, o sem tempo que espera há mais tempo vai primeiro; os outros da aba nem são pedidos
    assert qs.pedidos == [lenta1, pequena, lenta3, outra] and len(qs.abertos) == 3
    assert estado() == {lenta1: ("tempo_esgotado", "2026-11-25T13:00:00Z"),
                        lenta2: ("tempo_esgotado", "2026-11-17T13:00:00Z"),
                        pequena: ("exportado", "2026-11-25T13:00:00Z"),
                        lenta3: ("tempo_esgotado", "2026-11-25T13:00:00Z"),
                        outra: ("exportado", "2026-11-25T13:00:00Z")}

    aba1[1] = (aba1[1][0], ok())
    qs.pedidos.clear()
    forcado = coletor(qs, tmp_path)
    forcado.forcar = True                                         # o Forçar refaz o dashboard, não os lentos
    sincronizar(conn, [forcado], agora=semana + timedelta(hours=1))
    # a Lenta 2 entregou: a aba voltou, e a Lenta 1 é pedida também
    assert qs.pedidos == [lenta2, lenta1, pequena, lenta3, outra]
    assert estado()[lenta2] == ("exportado", "2026-11-25T14:00:00Z")
    assert estado()[lenta1] == ("tempo_esgotado", "2026-11-25T14:00:00Z")
    detalhe = coletor(qs, tmp_path).item_operacional(conn, uuid(6), semana)
    assert [v["nome"] for v in detalhe["abas"][0]["visuais"]] == ["Lenta 1", "Lenta 2", "Pequena"]   # ordem da aba


def test_aba_parada_volta_inteira_quando_o_primeiro_pedido_entrega(conn, tmp_path):
    atraso = CsvNaoChegou("O CSV não chegou em 180 s")
    aba = [(visual(7, n, "TABLE", f"Tabela {n}"), atraso) for n in range(1, 4)] + [
        (visual(7, n, "TABLE", f"Tabela {n}"), ok()) for n in range(4, 6)]
    qs = QuickSightFalso({uuid(7): DashFalso("Painel Parado", {"Pix": aba})})
    ids = [visual(7, n).id for n in range(1, 6)]
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    assert qs.pedidos == ids[:3]

    for n in range(3):
        aba[n] = (aba[n][0], ok())
    qs.pedidos.clear()
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0 + timedelta(days=8))
    # o nunca pedido vai primeiro; ele entregou, então a aba toda é pedida
    assert qs.pedidos == [ids[3], ids[0], ids[1], ids[2], ids[4]]
    assert {r[0] for r in conn.execute("SELECT situacao FROM dashboard_visual WHERE dashboard_id = ?",
                                       (uuid(7),))} == {"exportado"}


def test_retomada_com_a_aba_parada_nao_pede_nada_nela(conn, tmp_path):
    """O caso de 17/11/2026: a retomada chega à aba parada e segue para as abas seguintes."""
    atraso = CsvNaoChegou("O CSV não chegou em 180 s")
    dash = DashFalso("Painel Retomado", {
        "Aba 1": [(visual(8, 1, "TABLE", "Boa"), ok())] + [
            (visual(8, n, "TABLE", f"Lenta {n}"), atraso) for n in range(2, 5)] + [(visual(8, 5, "TABLE", "Resto"), ok())],
        "Aba 2": [(visual(8, 6, "TABLE", "Outra"), ok()),
                  (visual(8, 7, "TABLE", "Quebra"), ErroQuickSight("O QuickSight recusou a exportação: Export failed"))],
    })
    qs = QuickSightFalso({uuid(8): dash})
    ids = [visual(8, n).id for n in range(1, 8)]
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    assert qs.pedidos == [ids[0], ids[1], ids[2], ids[3], ids[5], ids[6]]
    manifesto = json.loads((pasta_retomada(tmp_path, 8) / "manifesto.json").read_text(encoding="utf-8"))
    assert ids[4] not in manifesto["visuais"]                   # o que não foi pedido não entra

    dash.abas["Aba 2"][1] = (visual(8, 7, "TABLE", "Quebra"), ok())
    qs.pedidos.clear()
    qs.vistos.clear()
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0 + timedelta(hours=2))
    assert qs.pedidos == [ids[6]] and qs.vistos == [ids[4], ids[6]]
    assert [tuple(r) for r in conn.execute(
        "SELECT nome, situacao FROM dashboard_visual WHERE dashboard_id = ? ORDER BY aba_ordem, ordem", (uuid(8),))] == [
        ("Boa", "exportado"), ("Lenta 2", "tempo_esgotado"), ("Lenta 3", "tempo_esgotado"),
        ("Lenta 4", "tempo_esgotado"), ("Resto", "aba_sem_exportacao"), ("Outra", "exportado"),
        ("Quebra", "exportado")]


def test_manifesto_da_28_com_uma_retentativa_continua_valendo(tmp_path):
    from sentinela.quicksight.coletor import Retomada

    (tmp_path / "manifesto.json").write_text(json.dumps(
        {"versao": 1, "iniciada_em": "2026-11-17T13:00:00Z", "retentativa": "v1", "visuais": {}}), encoding="utf-8")
    assert Retomada.carregar(tmp_path, "2026-11-17T14:00:00Z").retentativas == ["v1"]
    (tmp_path / "manifesto.json").write_text(json.dumps(
        {"versao": 1, "iniciada_em": "2026-11-17T13:00:00Z", "retentativa": None, "visuais": {}}), encoding="utf-8")
    assert Retomada.carregar(tmp_path, "2026-11-17T14:00:00Z").retentativas == []


def test_migracao_da_aba_sem_exportacao_mantem_os_visuais(caminho_db, monkeypatch):
    from sentinela import banco

    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0018"])
    conexao = banco.criar_banco(caminho_db)
    conexao.execute("INSERT INTO dashboard (id, nome, url, pasta, visto_em) VALUES ('d1', 'Painel', 'u', 'p', 'x')")
    colunas = "dashboard_id, id, aba, aba_ordem, ordem, tipo, nome, situacao"
    conexao.execute(f"INSERT INTO dashboard_visual ({colunas}, arquivo, exportado_em, tentado_em, presente) VALUES "
                    "('d1', 'v1', 'Aba', 0, 0, 'TABLE', 'A', 'exportado', 'a.csv', 'e', 't', 0)")
    conexao.commit()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: todas)
    assert banco.migrar(conexao)[0] == "0018_quicksight_aba_sem_exportacao"
    assert [tuple(r) for r in conexao.execute(
        "SELECT id, situacao, arquivo, exportado_em, tentado_em, presente FROM dashboard_visual")] == [
        ("v1", "exportado", "a.csv", "e", "t", 0)]
    conexao.execute(f"INSERT INTO dashboard_visual ({colunas}) VALUES ('d1', 'v2', 'Aba', 0, 1, 'TABLE', 'B', "
                    "'aba_sem_exportacao')")
    with pytest.raises(sqlite3.IntegrityError):
        conexao.execute(f"INSERT INTO dashboard_visual ({colunas}) VALUES ('d1', 'v3', 'Aba', 0, 2, 'TABLE', 'X', "
                        "'inventada')")
    with pytest.raises(sqlite3.IntegrityError):   # a chave estrangeira continua
        conexao.execute(f"INSERT INTO dashboard_visual ({colunas}) VALUES ('nao_existe', 'v4', 'Aba', 0, 3, 'TABLE', "
                        "'X', 'exportado')")
    conexao.close()


def test_migracao_do_tentado_em_usa_a_ultima_exportacao(caminho_db, monkeypatch):
    from sentinela import banco

    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0017"])
    conexao = banco.criar_banco(caminho_db)
    conexao.execute("INSERT INTO dashboard (id, nome, url, pasta, visto_em) VALUES ('d1', 'Painel', 'u', 'p', 'x')")
    colunas = "dashboard_id, id, aba, aba_ordem, ordem, tipo, nome, situacao, exportado_em"
    conexao.execute(f"INSERT INTO dashboard_visual ({colunas}) VALUES "
                    "('d1', 'v1', 'Aba', 0, 0, 'TABLE', 'A', 'exportado', '2026-11-17T13:00:00Z'), "
                    "('d1', 'v2', 'Aba', 0, 1, 'TABLE', 'B', 'tempo_esgotado', NULL)")
    conexao.commit()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: todas)
    assert banco.migrar(conexao)[0] == "0017_quicksight_tentado_em"
    assert [tuple(r) for r in conexao.execute("SELECT id, tentado_em FROM dashboard_visual ORDER BY id")] == [
        ("v1", "2026-11-17T13:00:00Z"), ("v2", None)]
    conexao.close()


def test_clique_em_aba_que_nao_vem_para_a_tela_tenta_de_novo_e_vai_direto_na_terceira(monkeypatch):
    """17/11/2026: "could not be scrolled into view" numa aba derrubou um dashboard que tinha passado dela antes."""
    from selenium.common.exceptions import ElementNotInteractableException

    from sentinela.quicksight.navegador import NavegadorQuickSight

    class Elemento:
        cliques = 0

        def click(self):
            self.cliques += 1
            raise ElementNotInteractableException("Element <div class=\"sheet-tab\"> could not be scrolled into view")

    class Driver:
        scripts: list = []

        def find_elements(self, *_):
            return []

        def execute_script(self, script, *args):
            self.scripts.append((script, args))

    monkeypatch.setattr("sentinela.quicksight.navegador.time.sleep", lambda s: None)
    driver, aba = Driver(), Elemento()
    NavegadorQuickSight(driver=driver)._clicar(aba)
    assert aba.cliques == 2 and driver.scripts == [("arguments[0].click()", (aba,))]


def test_controle_que_se_remonta_no_meio_recomeca_a_escolha_e_guarda_o_valor_que_estava(monkeypatch):
    """19/11/2026: o terceiro valor do Item Monitorado do [BSC] Produtos falhou com "stale" (o painel se remontou
    depois da troca anterior) e derrubou a safra corrente inteira."""
    from selenium.common.exceptions import StaleElementReferenceException

    from sentinela.quicksight.navegador import TENTATIVAS_CONTROLE, NavegadorQuickSight

    class Elemento:
        def __init__(self, texto: str, *, some_na_tela: bool = False, some_no_texto: bool = False) -> None:
            self.texto, self.some_na_tela, self.some_no_texto = texto, some_na_tela, some_no_texto

        def is_displayed(self) -> bool:
            if self.some_na_tela:
                raise StaleElementReferenceException("stale element reference")
            return True

        @property
        def text(self) -> str:
            if self.some_no_texto:
                raise StaleElementReferenceException("stale element reference")
            return self.texto

    class Driver:
        def __init__(self, elementos: list[Elemento]) -> None:
            self.elementos = elementos

        def find_elements(self, *_):
            return self.elementos

    # O elemento que sumiu entre a busca e a pergunta não está na tela, nem na lista de opções.
    elementos = [Elemento("2.6.2 I"), Elemento("2.6.2 II", some_na_tela=True), Elemento("2.6.2 III"),
                 Elemento("2.6.2 IV", some_no_texto=True)]
    navegador = NavegadorQuickSight(driver=Driver(elementos))
    assert [e.texto for e in navegador._visiveis("[role=option]")] == ["2.6.2 I", "2.6.2 III", "2.6.2 IV"]
    assert list(navegador._opcoes_visiveis()) == ["2.6.2 I", "2.6.2 III"]

    # A escolha que esbarra num elemento sumido recomeça; o valor que estava é o da primeira tentativa.
    tentativas: list[str] = []

    def escolher(controle: str, valor: str | None, antes: list[str]) -> str:
        if not antes:
            antes.append("2.6.2 II")
        tentativas.append(valor)
        if len(tentativas) < TENTATIVAS_CONTROLE:
            raise StaleElementReferenceException("stale element reference")
        return valor

    monkeypatch.setattr("sentinela.quicksight.navegador.time.sleep", lambda s: None)
    monkeypatch.setattr(navegador, "_tecla_esc", lambda: None)
    monkeypatch.setattr(navegador, "_escolher_uma_vez", escolher)
    assert navegador.escolher_no_controle("Item Monitorado", "2.6.2 III") == ("2.6.2 II", "2.6.2 III")
    assert len(tentativas) == TENTATIVAS_CONTROLE == 3

    # Na última tentativa, o erro sobe (e a safra fica com o erro, como antes).
    tentativas.clear()

    def sempre(controle: str, valor: str | None, antes: list[str]) -> str:
        tentativas.append(valor)
        raise StaleElementReferenceException("stale element reference")

    monkeypatch.setattr(navegador, "_escolher_uma_vez", sempre)
    with pytest.raises(StaleElementReferenceException):
        navegador.escolher_no_controle("Item Monitorado", "2.6.2 III")
    assert len(tentativas) == TENTATIVAS_CONTROLE


def test_migracao_do_tempo_esgotado_preserva_os_visuais_e_pode_rodar_de_novo(conn):
    conn.execute("INSERT INTO dashboard (id, nome, url, pasta, visto_em) VALUES ('d1', 'Painel', 'u', 'p', 'x')")
    colunas = "dashboard_id, id, aba, aba_ordem, ordem, tipo, nome, situacao"
    conn.execute(f"INSERT INTO dashboard_visual ({colunas}, arquivo) "
                 "VALUES ('d1', 'v1', 'Aba', 0, 0, 'TABLE', 'Tabela', 'exportado', 'a.csv')")
    conn.commit()
    sql = (RAIZ / "sentinela" / "migracoes" / "0015_quicksight_tempo_esgotado.sql").read_text(encoding="utf-8")
    conn.executescript(f"BEGIN;\n{sql}\nCOMMIT;")
    assert [tuple(r) for r in conn.execute("SELECT id, situacao, arquivo, presente FROM dashboard_visual")] == [
        ("v1", "exportado", "a.csv", 1)]
    conn.execute(f"INSERT INTO dashboard_visual ({colunas}) VALUES ('d1', 'v2', 'Aba', 0, 1, 'TABLE', 'E', "
                 "'tempo_esgotado')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(f"INSERT INTO dashboard_visual ({colunas}) VALUES ('d1', 'v3', 'Aba', 0, 2, 'TABLE', 'X', "
                     "'inventada')")
    with pytest.raises(sqlite3.IntegrityError):   # a chave estrangeira continua
        conn.execute(f"INSERT INTO dashboard_visual ({colunas}) VALUES ('nao_existe', 'v4', 'Aba', 0, 3, 'TABLE', "
                     "'X', 'exportado')")


def test_tres_dashboards_seguidos_sem_nenhum_exportado_viram_erro_da_coleta(conn, tmp_path):
    erro = ErroQuickSight("O dashboard não carregou em 90 s")
    qs = QuickSightFalso({uuid(i): DashFalso(f"Painel {i}", {"": []}, erro_ao_abrir=erro) for i in range(1, 5)})
    resultado = sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)[0]
    assert resultado.status == "erro"
    assert "3 dashboards seguidos falharam e nenhum foi exportado" in resultado.erro
    assert len(qs.abertos) == 3 and qs.fechamentos == 1
    # o inventário e o erro de cada dashboard ficam, para o card dizer qual falhou e por quê
    linhas = conn.execute("SELECT nome, erro, exportado_em FROM dashboard ORDER BY nome").fetchall()
    assert [linha["nome"] for linha in linhas] == ["Painel 1", "Painel 2", "Painel 3", "Painel 4"]
    assert [bool(linha["erro"]) for linha in linhas] == [True, True, True, False]
    assert all(linha["exportado_em"] is None for linha in linhas)
    assert arquivos(tmp_path) == []


def test_cada_dashboard_pronto_fica_gravado_e_visivel_antes_do_fim_da_sync(conn, caminho_db, tmp_path):
    """Outra conexão (a tela) vê o dashboard pronto enquanto o seguinte ainda é exportado."""
    qs = QuickSightFalso({uuid(1): dash_pagamentos(), uuid(2): dash_unico()})
    vistos: list[tuple[int, list[str]]] = []
    abrir_original = NavegadorFalso.abrir_dashboard

    def abrir_e_espiar(self, url: str) -> None:
        tela = sqlite3.connect(caminho_db)
        exportados = tela.execute("SELECT COUNT(*) FROM dashboard WHERE exportado_em IS NOT NULL").fetchone()[0]
        vistos.append((exportados, arquivos(tmp_path)))
        tela.close()
        abrir_original(self, url)

    NavegadorFalso.abrir_dashboard = abrir_e_espiar
    try:
        resultado = sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)[0]
    finally:
        NavegadorFalso.abrir_dashboard = abrir_original
    assert resultado.status == "sucesso"
    assert vistos[0] == (0, [])
    exportados_antes_do_segundo, arquivos_antes_do_segundo = vistos[1]
    assert exportados_antes_do_segundo == 1
    assert arquivos_antes_do_segundo == [
        "quicksight/Monitoramento Fictício/Aba única/2026-11-17.png",
        "quicksight/Monitoramento Fictício/Aba única/Status/2026-11-17.csv",
    ]


def test_firefox_que_fecha_para_a_sync_sem_culpar_os_dashboards_seguintes(conn, tmp_path, caplog):
    """17/11/2026: o earlyoom encerrou o Firefox por falta de memória, e os dashboards seguintes viraram erro."""
    qs = QuickSightFalso({uuid(1): DashFalso("A Painel", {"": [(visual(1, 1), ok())]}),
                          uuid(2): DashFalso("B Painel", {"": [(visual(2, 1), ok())]}, derruba_navegador=True),
                          uuid(3): DashFalso("C Painel", {"": [(visual(3, 1), ok())]}),
                          uuid(4): DashFalso("D Painel", {"": [(visual(4, 1), ok())]})})
    resultado = sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)[0]
    assert resultado.status == "erro"
    assert resultado.erro == (
        "ErroQuickSight: O Firefox fechou durante a exportação de B Painel; o sistema pode tê-lo encerrado por "
        "falta de memória. O que foi exportado nesta sincronização (1 dashboard) fica gravado, e o resto fica para a "
        "próxima.")
    assert qs.abertos == [uuid(1), uuid(2)] and qs.fechamentos == 1
    estado = {linha["id"]: (linha["exportado_em"] is not None, linha["erro"])
              for linha in conn.execute("SELECT id, exportado_em, erro FROM dashboard")}
    assert estado[uuid(1)] == (True, None)
    assert estado[uuid(2)] == (False, "Falha ao abrir o dashboard: o Firefox fechou no meio da exportação (o sistema "
                                      "pode tê-lo encerrado por falta de memória)")
    assert estado[uuid(3)] == estado[uuid(4)] == (False, None)   # nem tentados: ficam para a próxima
    assert "o Firefox não responde mais" in caplog.text


def test_login_recusado_tenta_uma_vez_sem_gravar_nada_e_sem_vazar_a_senha(conn, qs, tmp_path, caplog):
    def errada(chave: str) -> str:
        return "senha-errada-ficticia" if chave == "quicksight" else credenciais(chave)

    resultado = sincronizar(conn, [coletor(qs, tmp_path, credencial=errada)], agora=T0)[0]
    assert resultado.status == "erro"
    assert "Login no QuickSight recusado" in resultado.erro
    assert (qs.logins, qs.fechamentos, qs.abertos) == (1, 1, [])
    assert "senha-errada-ficticia" not in resultado.erro + caplog.text
    assert conn.execute("SELECT COUNT(*) FROM dashboard").fetchone()[0] == 0
    assert arquivos(tmp_path) == []


def test_credencial_ausente_no_cofre_nem_tenta_o_login(conn, qs, tmp_path, cofre):
    cofre.set_password(SERVICO, "quicksight_conta", "conta-ficticia")
    c = ColetorQuickSight("quicksight", fonte(), navegador=qs.fabrica, diretorio=tmp_path / "dados")
    resultado = sincronizar(conn, [c], agora=T0)[0]
    assert resultado.status == "erro"
    assert "quicksight_usuario" in resultado.erro
    assert (qs.aberturas, qs.logins) == (0, 0)


def test_sem_dashboard_vencido_nem_abre_o_navegador_a_nao_ser_forcando(conn, qs, tmp_path):
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    segundo = sincronizar(conn, [coletor(qs, tmp_path)], agora=T0 + timedelta(days=6))[0]
    assert segundo.status == "sucesso" and qs.aberturas == 1

    forcado = coletor(qs, tmp_path)
    forcado.forcar = True
    terceiro = sincronizar(conn, [forcado], agora=T0 + timedelta(days=1))[0]
    assert (terceiro.status, terceiro.itens_alterados, qs.aberturas) == ("sucesso", 2, 2)
    assert "quicksight/Monitoramento Fictício/Aba única/Status/2026-11-18.csv" in arquivos(tmp_path)

    quarto = sincronizar(conn, [coletor(qs, tmp_path)], agora=T0 + timedelta(days=8, hours=1))[0]
    assert (quarto.status, quarto.itens_alterados, qs.aberturas) == ("sucesso", 2, 3)
    assert "quicksight/Monitoramento Fictício/Aba única/Status/2026-11-25.csv" in arquivos(tmp_path)


def test_orcamento_de_tempo_deixa_o_resto_para_a_proxima(conn, tmp_path):
    qs = QuickSightFalso({uuid(i): DashFalso(f"Painel {i}", {"": [(visual(i, 1), ok())]}) for i in range(1, 4)},
                         minutos_por_dashboard=20)
    sincronizar(conn, [coletor(qs, tmp_path, minutos_por_sync=30)], agora=T0)
    assert qs.abertos == [uuid(1), uuid(2)]
    metricas = coletor(qs, tmp_path).metricas(conn, T0)
    assert (metricas.completude_numerador, metricas.completude_denominador) == (2, 3)
    assert metricas.detalhes["lacunas"] == [
        "1 dashboard aguardando a primeira exportação (até 30 min por sincronização)"]
    qs.abertos.clear()
    sincronizar(conn, [coletor(qs, tmp_path, minutos_por_sync=30)], agora=T0 + timedelta(hours=1))
    assert qs.abertos == [uuid(3)]


def test_dashboard_que_some_e_visual_que_sai_ficam_marcados(conn, qs, tmp_path):
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    del qs.dashboards[uuid(2)]
    qs.dashboards[uuid(1)].abas["Visão Geral"].pop()
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0 + timedelta(days=8))
    assert conn.execute("SELECT visivel FROM dashboard WHERE id = ?", (uuid(2),)).fetchone()[0] == 0
    assert conn.execute("SELECT presente FROM dashboard_visual WHERE nome = 'Detalhe'").fetchone()[0] == 0
    metricas = coletor(qs, tmp_path).metricas(conn, T0 + timedelta(days=8))
    assert (metricas.completude_numerador, metricas.completude_denominador) == (1, 1)
    assert metricas.detalhes["visuais_encobertos"] == 0


def test_parametros_somente_e_ignorar_sairam_da_config():
    """O escopo agora é o liga/desliga da tela Coletas, no banco: o nome dos dashboards não vai para o Git."""
    for antigo in ("somente", "ignorar"):
        with pytest.raises(ValueError):
            ParametrosQuickSight.model_validate({antigo: []})


def test_desligar_a_ingestao_tira_da_fila_e_da_completude_e_religar_devolve(conn, qs, tmp_path):
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    c = coletor(qs, tmp_path)
    item = c.alterar_ingestao(conn, uuid(2), False, "Pessoa Fictícia", "Projeto encerrado", T0 + timedelta(minutes=5))
    conn.commit()
    assert item["item"]["situacao"] == "desligado"
    assert (item["item"]["ingestao_ativa"], item["item"]["ingestao_alterada_por"], item["item"]["ingestao_motivo"]) == (
        False, "Pessoa Fictícia", "Projeto encerrado")
    assert item["item"]["ingestao_alterada_em"] == "2026-11-17T13:05:00Z"

    with pytest.raises(ErroItemColeta) as repetido:
        c.alterar_ingestao(conn, uuid(2), False, "Pessoa Fictícia", "De novo", T0)
    assert (repetido.value.tipo, str(repetido.value)) == (
        "conflito", "A ingestão de 'Monitoramento Fictício' já está desligada.")
    with pytest.raises(ErroItemColeta) as inexistente:
        c.alterar_ingestao(conn, uuid(9), False, "Pessoa Fictícia", "Motivo", T0)
    assert inexistente.value.tipo == "nao_encontrado"

    metricas = c.metricas(conn, T0 + timedelta(hours=1))
    assert (metricas.completude_numerador, metricas.completude_denominador) == (1, 1)
    assert "1 dashboard com a ingestão desligada (tela Coletas)" in metricas.detalhes["observacoes"]
    visao = c.visao_operacional(conn, T0 + timedelta(hours=1))
    assert [(i["nome"], i["situacao"]) for i in visao["itens"]] == [
        ("Painel Fictício: Pagamentos/PIX", "exportado"), ("Monitoramento Fictício", "desligado")]
    assert visao["totais"]["por_situacao"]["desligado"] == 1

    qs.abertos.clear()
    forcado = coletor(qs, tmp_path)
    forcado.forcar = True
    sincronizar(conn, [forcado], agora=T0 + timedelta(hours=1))
    assert qs.abertos == [uuid(1)]   # nem forçando o desligado volta
    assert len(list((tmp_path / "dados" / "quicksight" / "Monitoramento Fictício").rglob("*.csv"))) == 1  # o já feito fica

    c.alterar_ingestao(conn, uuid(2), True, "Pessoa Fictícia", "Voltou a ser usado", T0 + timedelta(hours=2))
    conn.commit()
    qs.abertos.clear()
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0 + timedelta(days=8))
    assert qs.abertos == [uuid(2), uuid(1)]   # o religado está vencido desde T0 e vai primeiro
    assert c.item_operacional(conn, uuid(2), T0 + timedelta(days=8))["item"]["situacao"] == "exportado"


def test_dashboard_desligado_durante_a_sync_fica_de_fora(conn, caminho_db, tmp_path):
    """A pessoa desliga pela tela (outra conexão) enquanto a sync exporta outro dashboard."""
    qs = QuickSightFalso({uuid(1): dash_pagamentos(), uuid(2): dash_unico()})
    abrir_original = NavegadorFalso.abrir_dashboard

    def abrir_e_desligar(self, url: str) -> None:
        if not qs.abertos:
            tela = conectar(caminho_db)
            coletor(qs, tmp_path).alterar_ingestao(tela, uuid(1), False, "Pessoa Fictícia", "Projeto encerrado", T0)
            tela.commit()
            tela.close()
        abrir_original(self, url)

    NavegadorFalso.abrir_dashboard = abrir_e_desligar
    try:
        resultado = sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)[0]
    finally:
        NavegadorFalso.abrir_dashboard = abrir_original
    assert (resultado.status, resultado.itens_alterados) == ("sucesso", 1)
    assert qs.abertos == [uuid(2)]
    assert conn.execute("SELECT exportado_em FROM dashboard WHERE id = ?", (uuid(1),)).fetchone()[0] is None


def test_visao_operacional_lista_e_detalha_os_dashboards(conn, qs, tmp_path):
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    c = coletor(qs, tmp_path)
    visao = c.visao_operacional(conn, T0 + timedelta(days=8))
    assert visao["parametros"] == {"dias_entre_exportacoes": 7, "minutos_por_sync": 30}
    assert [i["situacao"] for i in visao["itens"]] == ["vencido", "vencido"]
    assert all(i["na_fila"] for i in visao["itens"])
    item = c.item_operacional(conn, uuid(2), T0)
    assert (item["item"]["nome"], item["item"]["situacao"], item["item"]["ingestao_ativa"]) == (
        "Monitoramento Fictício", "exportado", True)
    assert [(a["nome"], [(v["nome"], v["situacao"]) for v in a["visuais"]]) for a in item["abas"]] == [
        ("Aba única", [("Status", "exportado")])]
    assert c.item_operacional(conn, uuid(9), T0) is None


def _api_coletas(caminho_db, coletor_qs) -> TestClient:
    app = FastAPI()
    gerenciador = GerenciadorSync(lambda: conectar(caminho_db), lambda: [coletor_qs])
    app.include_router(criar_router(lambda: conectar(caminho_db), gerenciador, sincronizaveis=("quicksight",),
                                    forcaveis=("quicksight",), operacionais={"quicksight": coletor_qs}))
    return TestClient(app)


def test_api_da_tela_coletas_traz_a_retomada_e_o_pedido_de_cada_visual(conn, caminho_db, tmp_path):
    """A rota usa o relógio de verdade, então a sync falsa roda uma hora antes de agora."""
    qs = QuickSightFalso({uuid(5): dash_retomado(), uuid(2): dash_unico()})
    antes = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    sincronizar(conn, [coletor(qs, tmp_path)], agora=antes)
    cliente = _api_coletas(caminho_db, coletor(qs, tmp_path))
    quando = antes.strftime("%Y-%m-%dT%H:%M:%SZ")
    itens = {i["id"]: i for i in cliente.get("/api/coletas/quicksight").json()["itens"]}
    assert itens[uuid(2)]["retomada"] is None
    assert itens[uuid(5)]["retomada"] == {
        "visuais": 4, "exportados": 2, "sem_tempo": 1, "iniciada_em": quando,
        "valida_ate": (antes + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")}
    detalhe = cliente.get(f"/api/coletas/quicksight/{uuid(2)}").json()
    assert [v["tentado_em"] for a in detalhe["abas"] for v in a["visuais"]] == [quando]


def test_api_da_tela_coletas_lista_detalha_e_liga_ou_desliga(conn, caminho_db, qs, tmp_path):
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    cliente = _api_coletas(caminho_db, coletor(qs, tmp_path))

    assert cliente.get("/api/coletas").json() == {"fontes": [{"id": "quicksight", "nome": "Dashboards do QuickSight"}]}
    lista = cliente.get("/api/coletas/quicksight").json()
    assert lista["fonte"] == {"id": "quicksight", "nome": "Dashboards do QuickSight"}
    assert {i["id"] for i in lista["itens"]} == {uuid(1), uuid(2)}
    detalhe = cliente.get(f"/api/coletas/quicksight/{uuid(2)}").json()
    assert (detalhe["fonte"]["id"], detalhe["item"]["id"]) == ("quicksight", uuid(2))
    resumo = {f["id"]: f for f in cliente.get("/api/resumo").json()["fontes"]}
    assert (resumo["quicksight"]["operacional"], resumo["mqd"]["operacional"]) == (True, False)

    erros = [
        ("get", "/api/coletas/mqd", None, 404, "A fonte 'mqd' não tem a visão operacional."),
        ("get", f"/api/coletas/quicksight/{uuid(9)}", None, 404, f"O item '{uuid(9)}' não existe na coleta desta fonte."),
        ("post", f"/api/coletas/quicksight/{uuid(2)}/ingestao", {"ativa": False, "motivo": "x"}, 422,
         "Informe quem está fazendo a ação."),
        ("post", f"/api/coletas/quicksight/{uuid(2)}/ingestao", {"ativa": False, "usuario": "Pessoa"}, 422,
         "O motivo é obrigatório."),
        ("post", f"/api/coletas/quicksight/{uuid(2)}/ingestao", {"ativa": True, "usuario": "P", "motivo": "x"}, 409,
         "A ingestão de 'Monitoramento Fictício' já está ligada."),
        ("post", f"/api/coletas/quicksight/{uuid(9)}/ingestao", {"ativa": False, "usuario": "P", "motivo": "x"}, 404,
         f"O dashboard '{uuid(9)}' não existe."),
        ("post", f"/api/coletas/mqd/{uuid(2)}/ingestao", {"ativa": False, "usuario": "P", "motivo": "x"}, 404,
         "A fonte 'mqd' não tem a visão operacional."),
    ]
    for metodo, url, corpo, codigo, mensagem in erros:
        resposta = getattr(cliente, metodo)(url, **({"json": corpo} if corpo is not None else {}))
        assert (resposta.status_code, resposta.json()["detail"]) == (codigo, mensagem), url

    # Campo desconhecido e corpo que não é JSON (formulário de outro site) são recusados sem mudar nada.
    url = f"/api/coletas/quicksight/{uuid(2)}/ingestao"
    corpo = {"ativa": False, "usuario": "Pessoa Fictícia", "motivo": "Projeto encerrado"}
    assert cliente.post(url, json={**corpo, "extra": 1}).status_code == 422
    assert cliente.post(url, content=json.dumps(corpo), headers={"Content-Type": "text/plain"}).status_code == 422
    assert cliente.post(url, json={"usuario": "P", "motivo": "x"}).status_code == 422   # sem "ativa"
    assert conn.execute("SELECT ingestao_ativa FROM dashboard WHERE id = ?", (uuid(2),)).fetchone()[0] == 1

    desligado = cliente.post(url, json={**corpo, "usuario": "  Pessoa Fictícia  "})
    assert desligado.status_code == 200
    assert (desligado.json()["item"]["situacao"], desligado.json()["item"]["ingestao_alterada_por"]) == (
        "desligado", "Pessoa Fictícia")
    linha = conn.execute("SELECT ingestao_ativa, ingestao_motivo FROM dashboard WHERE id = ?", (uuid(2),)).fetchone()
    assert tuple(linha) == (0, "Projeto encerrado")


def test_arquivos_gerados_ficam_fora_do_git(conn, qs, tmp_path):
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    caminhos = ["data/" + a for a in arquivos(tmp_path)] + ["data/quicksight/.parcial/000/00_000.csv"]
    assert len(caminhos) == 8
    for caminho in caminhos:
        resultado = subprocess.run(["git", "check-ignore", "-q", caminho], cwd=RAIZ)
        assert resultado.returncode == 0, f"{caminho} não está ignorado pelo .gitignore"


def test_fonte_quicksight_esta_na_config_com_coletor_real(config):
    from sentinela.coletores import COLETORES_REAIS
    from sentinela.seed import PENDENCIAS

    assert COLETORES_REAIS["quicksight"] is ColetorQuickSight
    quicksight = config.fontes["quicksight"]
    assert (quicksight.chave_credencial, quicksight.origem_conhecida) == ("quicksight", True)
    ColetorQuickSight("quicksight", quicksight)
    assert "compliance_quicksight" not in {p["codigo"] for p in PENDENCIAS}


# --- Firefox de verdade numa página local que imita o QuickSight ------------------------
PAGINA_IMITACAO = """<!doctype html><html><head><meta charset="utf-8"><style>
body { margin: 0; font: 14px sans-serif; }
.sheet-tab { display: inline-block; padding: 8px; }
.folha { position: relative; height: 1400px; }
[data-automation-id=grid-block] { position: absolute; left: 20px; width: 600px; height: 220px; border: 1px solid #999;
  background: #fff; }
button.menu { position: absolute; right: 4px; top: 4px; }
#menu { position: absolute; left: 300px; top: 100px; background: #eee; }
.aviso { position: absolute; right: 0; top: 0; width: 220px; height: 60px; z-index: 10; background: #fd0; }
</style></head><body>
<div role="tablist">
  <div role="tab" class="sheet-tab" aria-selected="true" onclick="aba(0)">Visão Geral</div>
  <div role="tab" class="sheet-tab" aria-selected="false" onclick="aba(1)">Segunda Aba</div>
</div>
<button data-automation-id="analysis_navbar_reset" disabled>Reset to original</button>
<button data-automation-id="sheet-control-panel-toggle-expand" onclick="controles.style.display = ''">Controls</button>
<div id="controles" style="display:none">
  <div data-automation-id="sheet_control_value" data-automation-context="Referência" id="referencia"
       onclick="abrirLista()">2026-09-01</div></div>
<div id="folha0" class="folha">
  <div data-automation-id="grid-block" id="block-CTL" style="top:20px; height:60px">
    <div data-automation-id="sheet_control">Período</div></div>
  <div data-automation-id="grid-block" id="block-ESPACO" style="top:150px; left:700px; width:100px; height:50px">
  </div>
  <div data-automation-id="grid-block" id="block-D_V1" aria-labelledby="r1" style="top:150px" data-menu="1">
    <span id="r1">Table, Valor by Instituição</span>
    <div data-automation-id="analysis_visual" data-automation-context="TABLE - Tabela Fictícia"></div></div>
  <div data-automation-id="grid-block" id="block-D_V2" aria-labelledby="r2" style="top:450px">
    <span id="r2">Pivot table, Count of Valor</span>
    <div data-automation-id="analysis_visual" data-automation-context="PIVOT_TABLE - Sem Menu"></div></div>
  <div data-automation-id="grid-block" id="block-D_V3" aria-labelledby="r3" style="top:750px" data-menu="1">
    <span id="r3">Table, Atrás</span>
    <div data-automation-id="analysis_visual" data-automation-context="TABLE - Atrás"></div></div>
  <div data-automation-id="grid-block" id="block-D_V4" aria-labelledby="r4" style="top:750px" data-menu="1"
       data-aviso="1">
    <span id="r4">Table, Na frente</span>
    <div data-automation-id="analysis_visual" data-automation-context="TABLE - Na frente"></div></div>
  <div data-automation-id="grid-block" id="block-D_V5" aria-labelledby="r5" style="top:1050px" data-menu="1">
    <span id="r5">Line chart, Sum of Valor by Dia</span></div>
</div>
<div id="folha1" class="folha" style="display:none">
  <div data-automation-id="grid-block" id="block-D_V6" aria-labelledby="r6" style="top:150px" data-menu="1">
    <span id="r6">Bar chart, Status</span>
    <div data-automation-id="analysis_visual" data-automation-context="VERTICAL_BARS - Status"></div></div>
  <div data-automation-id="grid-block" id="block-D_V7" aria-labelledby="r7" style="top:450px" data-menu="1">
    <span id="r7">Table, Carregando</span>
    <div data-automation-id="analysis_visual" data-automation-context="TABLE - Carregando"></div></div>
  <div data-automation-id="grid-block" id="block-D_V8" aria-labelledby="r8" style="top:750px" data-menu="1"
       data-sem-cabecalho="1">
    <span id="r8">Table, Sem cabeçalho uma vez</span>
    <div data-automation-id="analysis_visual" data-automation-context="TABLE - Sem cabeçalho uma vez"></div></div>
</div>
<script>
// Como o QuickSight: o visual só existe enquanto o bloco está na tela.
new IntersectionObserver(entradas => entradas.forEach(e => {
  const atual = e.target.querySelector('[data-automation-id=analysis_visual]');
  if (!e.isIntersecting) { if (atual) atual.remove(); return; }
  if (atual) return;
  setTimeout(() => {
    if (e.target.querySelector('[data-automation-id=analysis_visual]')) return;
    const v = document.createElement('div');
    v.setAttribute('data-automation-id', 'analysis_visual');
    v.setAttribute('data-automation-context', 'LINE_CHART');
    e.target.appendChild(v);
  }, 500);
})).observe(document.getElementById('block-D_V5'));
function aba(i) {
  document.querySelectorAll('[role=tab]').forEach((t, j) => t.setAttribute('aria-selected', String(i === j)));
  document.getElementById('folha0').style.display = i === 0 ? '' : 'none';
  document.getElementById('folha1').style.display = i === 1 ? '' : 'none';
}
document.querySelectorAll('[data-menu]').forEach(b => b.addEventListener('mouseenter', () => {
  if (b.querySelector('button.menu')) return;
  const m = document.createElement('button');
  m.className = 'menu'; m.textContent = '⋮';
  m.setAttribute('data-automation-id', 'analysis_visual_dropdown_menu_button');
  m.onclick = () => abrirMenu(b.id.replace('block-', ''));
  b.appendChild(m);
  if (b.dataset.aviso) {
    const aviso = document.createElement('div'); aviso.className = 'aviso'; aviso.textContent = 'Your CSV is ready.';
    const fechar = document.createElement('button'); fechar.id = 'alertCloseButton'; fechar.textContent = 'x';
    fechar.onclick = () => aviso.remove();
    aviso.appendChild(fechar); b.appendChild(aviso);
  }
}));
window.pedidosCsv = {};
// #45: o visual busca os dados por `ms`, com o indicador de carga do QuickSight.
function carregar(id, ms) {
  const v = document.querySelector('#block-' + id + ' [data-automation-id=analysis_visual]');
  const indicador = document.createElement('div');
  indicador.setAttribute('data-automation-id', 'vega-loading-indicator');
  v.appendChild(indicador);
  setTimeout(() => indicador.remove(), ms);
}
function abrirMenu(id) {
  const menu = document.createElement('div'); menu.id = 'menu';
  const item = document.createElement('div');
  item.setAttribute('role', 'menuitem');
  item.setAttribute('data-automation-id', 'dashboard_visual_dropdown_export');
  item.textContent = 'Export to CSV';
  item.onclick = () => {
    menu.remove();
    // #45: a tabela pedida enquanto carrega (ou a marcada para isso, no primeiro pedido) vem sem o cabeçalho.
    const bloco = document.getElementById('block-' + id);
    window.pedidosCsv[id] = (window.pedidosCsv[id] || 0) + 1;
    const semCabecalho = !!bloco.querySelector('[data-automation-id=vega-loading-indicator]') ||
      (!!bloco.dataset.semCabecalho && window.pedidosCsv[id] === 1);
    setTimeout(() => {
      const cabecalho = semCabecalho ? '' : '"Instituição","Visual"';
      const blob = new Blob([cabecalho + '\\n"Banco Fictício","' + id + '"\\n'], {type: 'text/csv'});
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob); a.download = id + '_123.csv';
      a.click();
    }, window.atrasoCsv || 300);
  };
  menu.appendChild(item); document.body.appendChild(menu);
}
// #36: o controle Referência, com a lista virtual (só as opções perto da tela existem) e a caixa de busca.
const VALORES = Array.from({length: 24}, (_, i) => new Date(Date.UTC(2024, 11 + i, 1)).toISOString().slice(0, 10));
function abrirLista() {
  const caixa = document.createElement('div'); caixa.id = 'caixa';
  caixa.style = 'position:absolute; top:60px; left:20px; z-index:20; background:#eee';
  const busca = document.createElement('input'); busca.placeholder = 'Search value';
  const lista = document.createElement('ul'); lista.setAttribute('role', 'listbox');
  lista.style = 'height:100px; overflow:auto; margin:0; padding:0; position:relative';
  const espaco = document.createElement('div'); espaco.style = 'position:relative';
  const desenhar = () => {
    const vistos = VALORES.filter(v => v.includes(busca.value));
    espaco.style.height = (vistos.length * 20) + 'px'; espaco.innerHTML = '';
    const inicio = Math.floor(lista.scrollTop / 20);
    vistos.slice(inicio, inicio + 6).forEach((v, k) => {
      const li = document.createElement('li'); li.setAttribute('role', 'option'); li.textContent = v;
      li.style = `position:absolute; top:${(inicio + k) * 20}px; height:20px; list-style:none`;
      li.onclick = () => { referencia.textContent = v; caixa.remove(); };
      espaco.appendChild(li);
    });
  };
  lista.addEventListener('scroll', desenhar);
  busca.addEventListener('input', () => { lista.scrollTop = 0; desenhar(); });
  lista.appendChild(espaco); caixa.appendChild(busca); caixa.appendChild(lista); document.body.appendChild(caixa);
  desenhar();
}
document.addEventListener('keydown', e => { if (e.key === 'Escape') document.getElementById('caixa')?.remove(); });
</script></body></html>"""


@pytest.mark.navegador
@pytest.mark.skipif(os.environ.get("SENTINELA_TESTE_NAVEGADOR") != "1", reason="defina SENTINELA_TESTE_NAVEGADOR=1")
def test_firefox_exporta_csv_do_blob_numa_imitacao_do_quicksight(tmp_path):
    from sentinela.quicksight.navegador import GANCHO_CSV, NavegadorQuickSight

    pagina = tmp_path / "imitacao.html"
    pagina.write_text(PAGINA_IMITACAO, encoding="utf-8")
    with NavegadorQuickSight(pasta_downloads=tmp_path / "downloads", espera_menu=2, espera_csv=10,
                             espera_bloco=2) as nav:
        nav.driver.get(pagina.as_uri())
        nav.driver.execute_script(GANCHO_CSV)
        assert nav.abas() == ["Visão Geral", "Segunda Aba"]
        assert nav.blocos() == ["CTL", "D_V1", "ESPACO", "D_V2", "D_V3", "D_V4", "D_V5"]
        assert nav.driver.execute_script(
            "return !document.querySelector('#block-D_V5 [data-automation-id=analysis_visual]')")
        vistos, fases = {}, {}
        for bloco in nav.blocos():     # como o coletor: cada bloco na tela, exportado ali
            visual = nav.ver_bloco(bloco)
            if visual is None or not visual.desenhado:
                vistos[bloco] = "controle" if visual is None else "sem desenho"
                continue
            exportacao = nav.exportar_csv(visual.id)
            vistos[bloco] = (visual.tipo, visual.titulo or visual.descricao, exportacao.situacao,
                             exportacao.texto.splitlines()[-1] if exportacao.texto else None)
            fases[bloco] = list(exportacao.tempos)
            assert all(segundos >= 0 for segundos in exportacao.tempos.values())
        assert vistos == {
            "CTL": "controle",
            "D_V1": ("TABLE", "Tabela Fictícia", "exportado", '"Banco Fictício","D_V1"'),
            "ESPACO": "sem desenho",
            "D_V2": ("PIVOT_TABLE", "Sem Menu", "sem_menu", None),
            "D_V3": ("TABLE", "Atrás", "encoberto", None),
            "D_V4": ("TABLE", "Na frente", "exportado", '"Banco Fictício","D_V4"'),
            "D_V5": ("LINE_CHART", "Sum of Valor by Dia", "exportado", '"Banco Fictício","D_V5"'),
        }
        # #27: cada exportação traz só as fases por onde passou; o CSV da imitação leva 0,3 s para chegar.
        completas = ["desenho", "menu", "csv", "leitura"]
        assert fases == {"D_V1": completas, "D_V2": ["desenho", "menu"], "D_V3": ["desenho"], "D_V4": completas,
                         "D_V5": completas}
        assert nav.exportar_csv("D_V1").tempos["csv"] >= 0.3
        # #47: o visual que estava sem menu, com a espera curta, desiste antes dos 2 s do navegador.
        curto = nav.exportar_csv("D_V2", espera_menu=0.3)
        assert curto.situacao == "sem_menu" and curto.tempos["menu"] < 1.5
        # #36: a barra Controls abre; o mais novo aparece rolando a lista; o antigo, pela busca.
        assert nav.escolher_no_controle("Referência") == ("2026-09-01", "2026-11-01")
        assert nav.escolher_no_controle("Referência", "2025-01-01") == ("2026-11-01", "2025-01-01")
        assert nav.escolher_no_controle("Referência", "2025-01-01") == ("2025-01-01", "2025-01-01")
        assert not nav.driver.find_elements("css selector", "[role=option]")
        assert nav.voltar_ao_original() is False
        nav.ir_para_aba(1, "Segunda Aba")
        assert nav.blocos() == ["D_V6", "D_V7", "D_V8"]
        assert nav.ver_bloco("D_V6").tipo == "VERTICAL_BARS"
        assert nav.exportar_csv("D_V6").texto.endswith('"D_V6"\n')
        # #45: a tabela que ainda carrega sairia sem cabeçalho; o pedido espera o indicador de carga sumir.
        assert nav.ver_bloco("D_V7").tipo == "TABLE"
        nav.driver.execute_script("carregar('D_V7', 1200)")
        carregada = nav.exportar_csv("D_V7")
        assert carregada.texto.startswith('"Instituição","Visual"') and carregada.tempos["desenho"] >= 1.0
        # O CSV que vem com dados e sem cabeçalho mesmo carregado é pedido de novo, uma vez só.
        nav.ver_bloco("D_V8")
        assert nav.exportar_csv("D_V8").texto.startswith('"Instituição","Visual"')
        assert nav.driver.execute_script("return [window.pedidosCsv.D_V7, window.pedidosCsv.D_V8]") == [1, 2]
        nav.espera_csv = 1
        nav.driver.execute_script("window.atrasoCsv = 3000")   # a tabela enorme: o CSV chega depois do prazo
        with pytest.raises(CsvNaoChegou, match="O CSV não chegou em 1 s") as atrasado:
            nav.exportar_csv("D_V6")
        assert list(atrasado.value.tempos) == ["desenho", "menu", "csv"] and atrasado.value.tempos["csv"] >= 1
        assert nav.print_png().startswith(b"\x89PNG")
        with pytest.raises(ErroQuickSight):
            nav.ir_para_aba(0, "Aba que não existe")
        # O sistema encerra o Firefox (como o earlyoom fez em 17/11/2026): o navegador deixa de responder.
        assert nav.vivo()
        os.kill(nav.driver.capabilities["moz:processID"], signal.SIGKILL)
        time.sleep(1)
        assert not nav.vivo()
    assert not nav.vivo()
    assert list((tmp_path / "downloads").iterdir()) == []


def test_progresso_mostra_o_dashboard_a_posicao_na_fila_e_os_erros(conn, tmp_path):
    erro = ErroQuickSight("O dashboard não carregou em 90 s")
    qs = QuickSightFalso({uuid(1): DashFalso("A Painel", {"": []}, erro_ao_abrir=erro),
                          uuid(2): dash_unico(), uuid(3): dash_pagamentos()})
    eventos: list[dict] = []
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0, ao_progresso=lambda _fonte, dados: eventos.append(dados))
    exportando = [(e["etapa"], e["feito"], e["total"], e["item"]) for e in eventos
                  if (e.get("etapa") or "").startswith("Exportando")]
    assert list(dict.fromkeys(exportando)) == [
        ("Exportando A Painel", 0, 3, uuid(1)),
        ("Exportando Monitoramento Fictício · 1 com erro", 1, 3, uuid(2)),
        ("Exportando Painel Fictício: Pagamentos/PIX · 1 com erro", 2, 3, uuid(3)),
    ]
    # Dentro de cada dashboard, a tela Coletas acompanha a aba e o visual (o controle de filtro conta como bloco).
    etapas = {i: [e["item_etapa"] for e in eventos if e.get("item") == uuid(i)] for i in (1, 2, 3)}
    assert etapas[1] == [None]   # falhou ao abrir
    assert etapas[2] == [None, "Aba única", "Aba única · visual 1 de 1"]
    assert etapas[3][:3] == [None, "Aba 1 de 2: Visão Geral", "Aba 1 de 2: Visão Geral · visual 1 de 7"]
    assert etapas[3][-4:] == ["Aba 2 de 2: Evidências", "Aba 2 de 2: Evidências · visual 1 de 3",
                              "Aba 2 de 2: Evidências · visual 2 de 3", "Aba 2 de 2: Evidências · visual 3 de 3"]
    assert (eventos[-1]["status"], eventos[-1]["item"], eventos[-1]["item_etapa"]) == ("sucesso", None, None)


@pytest.mark.parametrize("argumentos", [["--forcar"], ["--fonte", "mqd", "--forcar"]])
def test_cli_so_forca_com_uma_fonte_que_tem_a_opcao(argumentos, capsys):
    from sentinela.cli import main

    assert main(["sync", *argumentos]) == 2
    assert "--forcar precisa de --fonte com uma fonte que tenha essa opção" in capsys.readouterr().err


# --- Duração por dashboard e por visual (#27) ----------------------------------------------------------------------

FASES_CSV = {"desenho": 1.0, "menu": 2.0, "csv": 5.0, "leitura": 0.5}


def test_duracao_de_cada_visual_e_do_dashboard_fica_gravada(conn, tmp_path, caplog):
    """Abrir leva 30 s, cada bloco 2 s para vir à tela e cada pedido 8,5 s: o relógio falso anda com o navegador."""
    qs = QuickSightFalso({uuid(1): dash_pagamentos()}, minutos_por_dashboard=0.5, segundos_bloco=2.0,
                         tempos_csv=FASES_CSV)
    caplog.set_level("INFO", logger="sentinela.quicksight.coletor")
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    visuais = {r["id"]: (r["situacao"], r["duracao_s"], json.loads(r["tempos"])) for r in conn.execute(
        "SELECT id, situacao, duracao_s, tempos FROM dashboard_visual")}
    pedido = {"bloco": 2.0, **FASES_CSV}
    assert visuais[visual(1, 2).id] == ("exportado", 10.5, {**pedido, "gravacao": 0.0})
    assert visuais[visual(1, 3).id] == ("sem_menu", 10.5, pedido)
    assert visuais[visual(1, 1).id] == ("nao_se_aplica", 2.0, {"bloco": 2.0})     # caixa de texto: só veio à tela
    assert visuais["blk_vazio00"] == ("sem_desenho", 2.0, {"bloco": 2.0})
    linha = conn.execute("SELECT duracao_s, tempos FROM dashboard WHERE id = ?", (uuid(1),)).fetchone()
    tempos = json.loads(linha["tempos"])
    # 10 blocos vieram à tela (controles e sem desenho incluídos) e 5 visuais foram pedidos.
    assert tempos == {"abertura": 30.0, "abas": 0.0, "bloco": 20.0, "desenho": 5.0, "menu": 10.0, "csv": 25.0,
                      "leitura": 2.5, "gravacao": 0.0, "fim": 0.0, "outros": 0.0}
    assert linha["duracao_s"] == 92.5 == sum(tempos.values())
    assert "em 92 s (abertura 30 s, bloco 20 s, desenho 5 s, menu 10 s, csv 25 s, leitura 2 s)" in caplog.text


def test_duracao_do_sem_tempo_traz_a_recarga_e_a_tentativa_com_erro_tambem_fica(conn, tmp_path):
    atraso = CsvNaoChegou("O CSV não chegou em 180 s", {"desenho": 1.0, "menu": 2.0, "csv": 180.0})
    lento = DashFalso("Painel Lento", {"Aba 1": [(visual(3, 1, "TABLE", "Grande"), atraso),
                                                 (visual(3, 2, "TABLE", "Pequena"), ok())]})
    quebrado = DashFalso("Painel Quebrado", {"": []}, erro_ao_abrir=ErroQuickSight("O dashboard não carregou em 90 s"))
    qs = QuickSightFalso({uuid(3): lento, uuid(4): quebrado}, minutos_por_dashboard=0.5)
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    grande = conn.execute("SELECT situacao, duracao_s, tempos FROM dashboard_visual WHERE id = ?",
                          (visual(3, 1).id,)).fetchone()
    assert (grande["situacao"], grande["duracao_s"]) == ("tempo_esgotado", 213.0)
    assert json.loads(grande["tempos"]) == {"bloco": 0.0, "desenho": 1.0, "menu": 2.0, "csv": 180.0, "recarga": 30.0}
    painel = conn.execute("SELECT duracao_s, tempos FROM dashboard WHERE id = ?", (uuid(3),)).fetchone()
    assert painel["duracao_s"] == 243.0
    assert json.loads(painel["tempos"]) == {"abertura": 30.0, "abas": 0.0, "bloco": 0.0, "desenho": 1.0, "menu": 2.0,
                                            "csv": 180.0, "gravacao": 0.0, "recarga": 30.0, "fim": 0.0, "outros": 0.0}
    erro = conn.execute("SELECT erro, duracao_s, tempos FROM dashboard WHERE id = ?", (uuid(4),)).fetchone()
    assert "não carregou" in erro["erro"]
    assert (erro["duracao_s"], json.loads(erro["tempos"])) == (30.0, {"abertura": 30.0, "fim": 0.0, "outros": 0.0})


def test_retomada_traz_a_duracao_da_tentativa_anterior_e_nao_a_soma_no_dashboard(conn, tmp_path):
    dash = dash_retomado()
    qs = QuickSightFalso({uuid(5): dash}, segundos_bloco=2.0, tempos_csv=FASES_CSV)
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    # Falhou no último visual: a tentativa com erro também guarda quanto levou (4 pedidos completos e 2 blocos).
    assert conn.execute("SELECT duracao_s FROM dashboard WHERE id = ?", (uuid(5),)).fetchone()[0] == 35.5
    dash.abas["Aba 2"][1] = (visual(5, 5, "TABLE", "Quebra"), ok())
    qs.segundos_bloco, qs.tempos_csv = 1.0, {}
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0 + timedelta(hours=1))
    visuais = {r["nome"]: (r["duracao_s"], json.loads(r["tempos"])) for r in conn.execute(
        "SELECT nome, duracao_s, tempos FROM dashboard_visual")}
    assert visuais["Tabela A"] == (10.5, {"bloco": 2.0, **FASES_CSV, "gravacao": 0.0})   # o custo da 1ª tentativa
    assert visuais["Quebra"] == (1.0, {"bloco": 1.0, "gravacao": 0.0})
    assert conn.execute("SELECT duracao_s FROM dashboard WHERE id = ?", (uuid(5),)).fetchone()[0] == 1.0


def test_api_da_tela_coletas_traz_o_ciclo_completo_e_a_reparticao(conn, caminho_db, tmp_path):
    qs = QuickSightFalso({uuid(1): dash_pagamentos(), uuid(2): dash_unico()}, minutos_por_dashboard=0.5,
                         segundos_bloco=2.0, tempos_csv=FASES_CSV)
    antes = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    sincronizar(conn, [coletor(qs, tmp_path)], agora=antes)
    cliente = _api_coletas(caminho_db, coletor(qs, tmp_path))
    visao = cliente.get("/api/coletas/quicksight").json()
    assert {i["id"]: i["duracao_s"] for i in visao["itens"]} == {uuid(1): 92.5, uuid(2): 40.5}
    totais = visao["totais"]
    assert (totais["duracao_ciclo_s"], totais["duracao_medidos"], totais["ligados"]) == (133.0, 2, 2)
    detalhe = cliente.get(f"/api/coletas/quicksight/{uuid(1)}").json()
    assert detalhe["item"]["tempos"]["csv"] == 25.0
    por_visual = {v["id"]: (v["duracao_s"], v["tempos"]) for a in detalhe["abas"] for v in a["visuais"]}
    assert por_visual[visual(1, 6).id] == (10.5, {"bloco": 2.0, **FASES_CSV, "gravacao": 0.0})
    # O desligado sai do ciclo: o tamanho do ciclo é o dos dashboards que a coleta ainda percorre.
    assert cliente.post(f"/api/coletas/quicksight/{uuid(2)}/ingestao",
                        json={"ativa": False, "usuario": "Pessoa", "motivo": "teste"}).status_code == 200
    totais = cliente.get("/api/coletas/quicksight").json()["totais"]
    assert (totais["duracao_ciclo_s"], totais["duracao_medidos"], totais["ligados"]) == (92.5, 1, 1)


# --- #36: a safra corrente --------------------------------------------------------

CSV_NOVEMBRO = '"Endpoint","Status"\n"/ficticia/v1/a","Conforme"\n'
CSV_GRANDE = '"Dia","Valor"\n' + "".join(f'"2026-10-{d:02d}","{d}"\n' for d in range(1, 6))


def dash_resiliencia() -> DashFalso:
    """Dashboard 3: abre na safra fechada (10/2026); a mais nova do controle é a de 11/2026."""
    return DashFalso("Painel Fictício de Resiliência", {
        "Notas": [(visual(3, 1, "TABLE", "Notas"), ok())],
        "Tempo de Resposta": [
            (visual(3, 2, "TABLE", "Por API"), ok()),
            (visual(3, 3, "TABLE", "Por dia"), ok(CSV_GRANDE)),
            (visual(3, 4, "PIVOT_TABLE", "Geral"), Exportacao("sem_menu")),
        ],
        "Sobrecarga": [(visual(3, 5, "TABLE", "Visão Geral"), ok())],
    }, safra=("2026-10-01", "2026-11-01"), corrente={
        visual(3, 2).id: ok(CSV_NOVEMBRO), visual(3, 3).id: ok(CSV_GRANDE), visual(3, 5).id: ok(CSV_NOVEMBRO)})


SAFRAS = [{"dashboard": "Painel Fictício de Resiliência", "controle": "Referência",
           "abas": ["Tempo de Resposta", "Sobrecarga", "Aba Inexistente"], "linhas_maximas": 3}]
D3 = "quicksight/Painel Fictício de Resiliência"


def forcado(qs: QuickSightFalso, tmp_path: Path) -> ColetorQuickSight:
    resultado = coletor(qs, tmp_path, safras=SAFRAS)
    resultado.forcar = True
    return resultado


def safra(conn) -> tuple[sqlite3.Row | None, list[tuple]]:
    linha = conn.execute("SELECT * FROM dashboard_safra WHERE dashboard_id = ?", (uuid(3),)).fetchone()
    visuais = [tuple(r) for r in conn.execute(
        "SELECT aba, ordem, nome, situacao, arquivo, linhas FROM dashboard_safra_visual WHERE dashboard_id = ? "
        "ORDER BY aba_ordem, ordem", (uuid(3),))]
    return linha, visuais


def test_safra_corrente_exporta_de_novo_as_abas_configuradas_so_os_visuais_pequenos(conn, tmp_path):
    qs = QuickSightFalso({uuid(3): dash_resiliencia()})
    resultado = sincronizar(conn, [coletor(qs, tmp_path, safras=SAFRAS)], agora=T0)[0]
    assert resultado.status == "sucesso", resultado.erro

    # A exportação de sempre fica na pasta do dashboard; a safra corrente, em _safra_corrente, só das abas
    # configuradas e só dos visuais que tiveram até 3 linhas.
    assert [a for a in arquivos(tmp_path) if a.endswith(".csv")] == sorted([
        f"{D3}/Notas/Notas/{DIA}.csv", f"{D3}/Tempo de Resposta/Por API/{DIA}.csv",
        f"{D3}/Tempo de Resposta/Por dia/{DIA}.csv", f"{D3}/Sobrecarga/Visão Geral/{DIA}.csv",
        f"{D3}/_safra_corrente/Tempo de Resposta/Por API/{DIA}.csv",
        f"{D3}/_safra_corrente/Sobrecarga/Visão Geral/{DIA}.csv"])
    dados = tmp_path / "dados"
    assert (dados / D3 / "Tempo de Resposta" / "Por API" / f"{DIA}.csv").read_text("utf-8") == CSV
    assert (dados / D3 / "_safra_corrente" / "Tempo de Resposta" / "Por API" / f"{DIA}.csv").read_text(
        "utf-8") == CSV_NOVEMBRO
    assert qs.escolhas == [("Tempo de Resposta", "Referência", None)]
    assert qs.pedidos[-2:] == [visual(3, 2).id, visual(3, 5).id]
    assert qs.resets == 1

    linha, visuais = safra(conn)
    assert (linha["controle"], linha["publicada"], linha["referencia"], linha["erro"]) == (
        "Referência", "2026-10-01", "2026-11-01", None)
    assert linha["exportado_em"] == linha["tentado_em"] == "2026-11-17T13:00:00Z"
    assert visuais == [
        ("Tempo de Resposta", 0, "Por API", "exportado", f"{D3}/_safra_corrente/Tempo de Resposta/Por API/{DIA}.csv",
         1),
        ("Sobrecarga", 0, "Visão Geral", "exportado", f"{D3}/_safra_corrente/Sobrecarga/Visão Geral/{DIA}.csv", 1)]
    lidos = visuais_da_safra(conn, dados, uuid(3))
    assert [(v.aba, v.nome, v.colunas) for v in lidos] == [("Tempo de Resposta", "Por API", ("endpoint", "status")),
                                                           ("Sobrecarga", "Visão Geral", ("endpoint", "status"))]
    assert safra_do_dashboard(conn, uuid(3))["referencia"] == "2026-11-01"
    metricas = coletor(qs, tmp_path, safras=SAFRAS).metricas(conn, T0)
    assert (metricas.completude, metricas.detalhes.get("avisos", [])) == (1.0, [])
    duracao = json.loads(conn.execute("SELECT tempos FROM dashboard WHERE id = ?", (uuid(3),)).fetchone()[0])
    assert "safra" in duracao


def test_safra_corrente_igual_a_publicada_nao_exporta_de_novo(conn, tmp_path):
    qs = QuickSightFalso({uuid(3): dash_resiliencia()})
    qs.dashboards[uuid(3)].safra = ("2026-11-01", "2026-11-01")
    resultado = sincronizar(conn, [coletor(qs, tmp_path, safras=SAFRAS)], agora=T0)[0]
    assert resultado.status == "sucesso", resultado.erro
    assert not any("_safra_corrente" in a for a in arquivos(tmp_path))
    linha, visuais = safra(conn)
    assert (linha["publicada"], linha["referencia"], linha["erro"], visuais) == ("2026-11-01", "2026-11-01", None, [])
    assert len(qs.pedidos) == len(set(qs.pedidos))                   # só a exportação de sempre


def test_falha_da_safra_corrente_nao_derruba_o_dashboard_e_fica_a_anterior(conn, tmp_path):
    qs = QuickSightFalso({uuid(3): dash_resiliencia()})
    sincronizar(conn, [coletor(qs, tmp_path, safras=SAFRAS)], agora=T0)
    _, antes = safra(conn)

    # O CSV que não chega no prazo recarrega o dashboard, escolhe a safra de novo e fica de fora.
    dash = qs.dashboards[uuid(3)]
    dash.corrente[visual(3, 2).id] = CsvNaoChegou("O CSV não chegou em 180 s")
    qs.abertos.clear()
    sincronizar(conn, [forcado(qs, tmp_path)], agora=T0 + timedelta(hours=1))
    assert qs.abertos == [uuid(3), uuid(3)]
    assert qs.escolhas[-2:] == [("Tempo de Resposta", "Referência", None),
                                ("Tempo de Resposta", "Referência", "2026-11-01")]
    linha, visuais = safra(conn)
    assert (linha["erro"], [(v[2], v[3], v[4]) for v in visuais]) == (None, [
        ("Por API", "tempo_esgotado", None),
        ("Visão Geral", "exportado", f"{D3}/_safra_corrente/Sobrecarga/Visão Geral/{DIA}.csv")])

    # Outra falha fica registrada; o dashboard segue exportado e a safra fica com os visuais da anterior.
    dash.corrente[visual(3, 2).id] = ok(CSV_NOVEMBRO)
    sincronizar(conn, [forcado(qs, tmp_path)], agora=T0 + timedelta(hours=2))
    _, antes = safra(conn)
    dash.corrente[visual(3, 5).id] = ErroQuickSight("O QuickSight recusou a exportação: Export failed")
    sincronizar(conn, [forcado(qs, tmp_path)], agora=T0 + timedelta(hours=3))
    painel = conn.execute("SELECT * FROM dashboard WHERE id = ?", (uuid(3),)).fetchone()
    assert (painel["erro"], painel["exportado_em"]) == (None, "2026-11-17T16:00:00Z")
    linha, visuais = safra(conn)
    erro = ("Falha na aba 'Sobrecarga' da safra 2026-11-01, visual 'Visão Geral': O QuickSight recusou a exportação: "
            "Export failed")
    assert (linha["erro"], linha["tentado_em"], linha["exportado_em"]) == (
        erro, "2026-11-17T16:00:00Z", "2026-11-17T15:00:00Z")
    assert visuais == antes
    assert not (tmp_path / "dados" / "quicksight" / ".parcial").exists()
    metricas = coletor(qs, tmp_path, safras=SAFRAS).metricas(conn, T0)
    assert metricas.completude == 1.0
    assert metricas.detalhes["avisos"] == [
        'A safra corrente do dashboard "Painel Fictício de Resiliência" não foi exportada; fica a da última '
        f"exportação que deu certo. {erro}"]

    # Sem o controle na aba, a safra falha do mesmo jeito.
    dash.safra = None
    sincronizar(conn, [forcado(qs, tmp_path)], agora=T0 + timedelta(hours=4))
    assert safra(conn)[0]["erro"] == "Falha no controle 'Referência': O controle 'Referência' não está na aba"


VARIANTES = ["2.6.2 I - Jornada Fictícia Um", "2.6.2 II - Jornada Fictícia Dois", "2.6.2 III - Jornada/Três"]
CONVERSAO = [{"dashboard": "Painel Fictício de Produtos", "controle": "Referência", "abas": ["Taxa de Conversão"],
              "visuais": ["Taxa de Conversão", "Total de Solicitações", "_max_dt_execucao"],
              "variantes": {"controle": "Item Monitorado", "valores": VARIANTES}}]
D4 = "quicksight/Painel Fictício de Produtos"


def csv_semana(n: int) -> str:
    return f'"semana","taxa"\n"2026-11-06","0.{n}"\n'


def dash_conversao() -> DashFalso:
    """Dashboard 4: a safra mais nova é a publicada; o controle Item Monitorado troca o CSV de cada visual."""
    taxa = visual(4, 2, "LINE", "Taxa de Conversão Semanal")
    solicitacoes = visual(4, 3, "COMBO", "Total de Solicitações")
    tolerancia, execucao = visual(4, 4, "KPI", "Taxa de Tolerância"), visual(4, 5, "TABLE", "_max_dt_execucao")
    return DashFalso("Painel Fictício de Produtos", {
        "Visão Geral": [(visual(4, 1, "TABLE", "Panorama"), ok())],
        "Taxa de Conversão": [(taxa, ok()), (solicitacoes, ok()), (tolerancia, ok()), (execucao, ok())],
    }, safra=("2026-11-01", "2026-11-01"), variantes={
        valor: {taxa.id: ok(csv_semana(n)), solicitacoes.id: ok(csv_semana(n + 3)), execucao.id: ok(csv_semana(n + 6))}
        for n, valor in enumerate(VARIANTES, start=1)})


def test_safra_com_variantes_exporta_cada_item_mesmo_com_a_mais_nova_publicada(conn, tmp_path):
    qs = QuickSightFalso({uuid(4): dash_conversao()})
    resultado = sincronizar(conn, [coletor(qs, tmp_path, safras=CONVERSAO)], agora=T0)[0]
    assert resultado.status == "sucesso", resultado.erro

    # Cada valor do Item Monitorado, numa pasta dele (sem a barra do nome); só os visuais de `visuais`.
    pastas = ["2.6.2 I - Jornada Fictícia Um", "2.6.2 II - Jornada Fictícia Dois", "2.6.2 III - Jornada Três"]
    nomes = ["Taxa de Conversão Semanal", "Total de Solicitações", "_max_dt_execucao"]
    assert [a for a in arquivos(tmp_path) if "_safra_corrente" in a] == sorted(
        f"{D4}/_safra_corrente/{pasta}/Taxa de Conversão/{nome}/{DIA}.csv" for pasta in pastas for nome in nomes)
    dados = tmp_path / "dados"
    assert (dados / D4 / "_safra_corrente" / pastas[1] / "Taxa de Conversão" / nomes[0] / f"{DIA}.csv").read_text(
        "utf-8") == csv_semana(2)
    assert qs.escolhas == [("Taxa de Conversão", "Referência", None),
                           *(("Taxa de Conversão", "Item Monitorado", valor) for valor in VARIANTES)]
    assert visual(4, 4).id not in qs.pedidos[-9:]

    linha = conn.execute("SELECT * FROM dashboard_safra WHERE dashboard_id = ?", (uuid(4),)).fetchone()
    assert (linha["publicada"], linha["referencia"], linha["erro"]) == ("2026-11-01", "2026-11-01", None)
    lidos = visuais_da_safra(conn, dados, uuid(4), variante=None)
    assert [(v.variante, v.nome) for v in lidos] == [(valor, nome) for valor in VARIANTES for nome in nomes]
    assert [v.nome for v in visuais_da_safra(conn, dados, uuid(4), variante=VARIANTES[2])] == nomes
    assert visuais_da_safra(conn, dados, uuid(4)) == []

    # O CSV que não chega no prazo recarrega o dashboard e escolhe de novo a safra e o item; o resto do item segue.
    dash = qs.dashboards[uuid(4)]
    dash.variantes[VARIANTES[1]][visual(4, 3).id] = CsvNaoChegou("O CSV não chegou em 180 s")
    qs.escolhas.clear()
    resultado = sincronizar(conn, [forcado_com(qs, tmp_path, CONVERSAO)], agora=T0 + timedelta(hours=1))[0]
    assert resultado.status == "sucesso", resultado.erro
    assert ("Taxa de Conversão", "Referência", "2026-11-01") in qs.escolhas
    assert qs.escolhas[qs.escolhas.index(("Taxa de Conversão", "Referência", "2026-11-01")) + 1] == (
        "Taxa de Conversão", "Item Monitorado", VARIANTES[1])
    situacoes = {(r["variante"], r["nome"]): r["situacao"] for r in conn.execute(
        "SELECT variante, nome, situacao FROM dashboard_safra_visual WHERE dashboard_id = ?", (uuid(4),))}
    assert (situacoes[(VARIANTES[1], nomes[1])], situacoes[(VARIANTES[1], nomes[2])]) == ("tempo_esgotado", "exportado")
    assert (dados / D4 / "_safra_corrente" / pastas[1] / "Taxa de Conversão" / nomes[2] / f"{DIA}.csv").read_text(
        "utf-8") == csv_semana(8)

    # O valor que sumiu do controle derruba a safra inteira, com o valor no erro; ficam os visuais da anterior.
    dash.variantes.pop(VARIANTES[2])
    sincronizar(conn, [forcado_com(qs, tmp_path, CONVERSAO)], agora=T0 + timedelta(hours=2))
    linha = conn.execute("SELECT * FROM dashboard_safra WHERE dashboard_id = ?", (uuid(4),)).fetchone()
    assert linha["erro"] == (f"Falha no controle 'Item Monitorado', valor '{VARIANTES[2]}': O valor '{VARIANTES[2]}' "
                             "não está na lista do controle 'Item Monitorado'")
    assert len(visuais_da_safra(conn, dados, uuid(4), variante=None)) == 8      # sem o que esgotou o tempo


def forcado_com(qs: QuickSightFalso, tmp_path: Path, safras: list[dict]) -> ColetorQuickSight:
    resultado = coletor(qs, tmp_path, safras=safras)
    resultado.forcar = True
    return resultado


def test_safras_sao_validadas():
    for errado in ({"dashboard": "", "controle": "Referência", "abas": ["A"]},
                   {"dashboard": "D", "controle": "Referência", "abas": []},
                   {"dashboard": "D", "controle": "Referência", "abas": ["A"], "linhas_maximas": 0},
                   {"dashboard": "D", "controle": "Referência", "abas": ["A"], "inventado": 1},
                   {"dashboard": "D", "controle": "Referência", "abas": ["A"], "variantes": {"controle": "C"}},
                   {"dashboard": "D", "controle": "Referência", "abas": ["A"],
                    "variantes": {"controle": "", "valores": ["v"]}},
                   {"dashboard": "D", "controle": "Referência", "abas": ["A"],
                    "variantes": {"controle": "C", "valores": []}},
                   {"dashboard": "D", "controle": "Referência", "abas": ["A"],
                    "variantes": {"controle": "C", "valores": ["v"], "outro": 1}}):
        with pytest.raises(ValidationError):
            ParametrosQuickSight.model_validate({"safras": [errado]})
    padrao = ParametrosQuickSight.model_validate({"safras": [{"dashboard": "D", "controle": "C", "abas": ["A"]}]}
                                                 ).safras[0]
    assert (padrao.linhas_maximas, padrao.visuais, padrao.variantes) == (3000, [], None)
    assert ParametrosQuickSight.model_validate({"safras": CONVERSAO}).safras[0].variantes.valores == VARIANTES


# --- Esperas do ciclo (#47) e o CSV sem cabeçalho (#45) -----------------------------------------------------------

@pytest.mark.parametrize("texto, esperado", [
    ('\n"Banco Fictício","Conforme"\n', True),     # a tabela exportada enquanto carregava
    ('\r\n"Banco Fictício","N/A"\r\n', True),
    ('\ufeff\n"Banco Fictício","Conforme"\n', True),
    (',,\n"Banco Fictício","Conforme",""\n', True),
    ('\n', False),                                     # a tabela vazia vem assim mesmo carregada
    ('', False),
    (None, False),
    ('"Conglomerado","M.50 (hoje)"\n"Banco Fictício","Conforme"\n', False),
])
def test_csv_sem_cabecalho(texto, esperado):
    assert csv_sem_cabecalho(texto) is esperado


def test_visual_que_estava_sem_menu_espera_o_menu_so_1_s_menos_no_forcar(conn, tmp_path):
    qs = QuickSightFalso({uuid(1): dash_pagamentos()})
    sem_menu = visual(1, 3).id
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0)
    assert qs.esperas_menu and set(qs.esperas_menu.values()) == {None}   # ninguém tinha situação gravada
    assert conn.execute("SELECT situacao FROM dashboard_visual WHERE id = ?", (sem_menu,)).fetchone()[0] == "sem_menu"

    qs.esperas_menu.clear()
    sincronizar(conn, [coletor(qs, tmp_path)], agora=T0 + timedelta(days=8))   # a exportação venceu
    assert qs.esperas_menu.pop(sem_menu) == ESPERA_MENU_CURTA_S == 1.0
    assert qs.esperas_menu and set(qs.esperas_menu.values()) == {None}

    qs.esperas_menu.clear()
    forcado = coletor(qs, tmp_path)
    forcado.forcar = True
    sincronizar(conn, [forcado], agora=T0 + timedelta(days=8))
    assert sem_menu in qs.esperas_menu and set(qs.esperas_menu.values()) == {None}   # o Forçar refaz a medição
