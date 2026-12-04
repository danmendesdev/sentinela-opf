"""#31, #35, #36 e #39: veredito do Manual de Monitoramento pelo painel "Painel Consolidador Métricas Regulatórias" e
prévia do mês pela tabela de chamados do painel "Monitoramento Preventivo", nos itens 2.1 pelas safras do painel
"[BSC] Resiliência de APIs" e nos itens 2.6.2 pela taxa de conversão semanal do "[BSC] Produtos", com massa fictícia.

A massa imita as colunas conferidas em 18/11/2026 nos painéis. Os códigos dos itens e os nomes das categorias do
Service Desk são os do manual e do processo (públicos); conglomerado, cadeira, nomes dos itens, chamados, datas e
situações de cada mês são inventados.
"""

from __future__ import annotations

import calendar
import csv
import io
import json
import shutil
import sqlite3
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from sentinela.app import criar_app
from sentinela.banco import criar_banco, para_iso
from sentinela.coletores import ligar_conferencias
from sentinela.config import FonteConfig
from sentinela.iqd.coletor import CATEGORIAS_TICKETS, ColetorIqd
from sentinela.manual.coletor import (
    ITENS_CONVERSAO,
    ITENS_DIRETORIO,
    ITENS_RESILIENCIA,
    REGRAS_CHAMADOS,
    SEM_DIRETORIO,
    SEM_TABELA_DIARIA,
    Chamado,
    ColetorVeredito,
    Diretorio,
    IqdDoMes,
    MarcaDiretorio,
    MarcoCertificacao,
    Previa,
    SemanaConversao,
    TicketMqd,
    VersaoPainel,
    _versao_numerica,
    caminho_do_endpoint,
    codigo_item,
    dias_uteis_ate,
    ler_chamados,
    ler_conversao,
    ler_resiliencia,
    ler_situacao,
    ler_tickets_mqd,
    ler_veredito,
    meses_da_previa,
    monitoramento_bacen,
    ordem_item,
    previa_do_painel,
    previa_por_item,
    regra_chamados,
    regra_conversao,
    regra_disponibilidade,
    regra_iqd,
    regra_modalidades,
    regra_pcm,
    regra_retirada,
    regra_sobrecarga,
    regra_tempo,
    regra_versoes,
    rotulo_item,
    sextas_do_mes,
    situacao,
    ultima_sexta,
    veredito_por_item,
)
from sentinela.nucleo import SinalRisco
from sentinela.pcm.coletor import ColetorPcm
from sentinela.quicksight.leitura import ErroPainel, VisualCsv, cabecalho
from sentinela.service_desk.coletor import normalizar_categoria
from tests.conftest import CONFIG_REPO
from tests.test_iqd import visual
from tests.test_mqd_fvp import CATEGORIA_FVP, T0, abertos, chamado, metrica, rodar
from tests.test_pcm import dias, painel

NOME = "Painel Consolidador Métricas Regulatórias"
CONGLOMERADO = "CONGLOMERADO FICTÍCIO"
CADEIRA = "Cadeira Fictícia"
ITENS = {
    "2.1 I": ("Resposta fictícia", "Resiliência"),
    "2.4": ("Reporte fictício", "Resiliência"),
    "2.5": ("Qualidade fictícia", "Qualidade de Dados"),
}
NOMES = {
    **ITENS,
    "2.2 II": ("Implementação fictícia", "Governança"),
    "2.3": ("Atendimento fictício", "Governança"),
    "2.6.1": ("Jornada fictícia", "Jornada"),
    "2.6.2 I": ("Conversão fictícia um", "Jornada"),
    "2.6.2 II": ("Conversão fictícia dois", "Jornada"),
    "2.6.2 III": ("Conversão fictícia três", "Jornada"),
}
NOME_PREVENTIVO = "Monitoramento Preventivo"
PREVENTIVO = "00000000-0000-4000-8000-0000000000bb"
BASE_PAINEL = f'painel "{NOME_PREVENTIVO}"'
DEZEMBRO = T0.replace(month=12, day=3)
MESES = ("2026-07", "2026-08", "2026-09", "2026-10")
VEREDITO = {
    "2.1 I": ("NC", "C", "NC", "NC"),
    "2.4": ("NC", "NC", "NC", "NC"),
    "2.5": ("C", "C", "NC", "C"),
}


@pytest.fixture
def dados(tmp_path):
    pasta = tmp_path / "dados"
    pasta.mkdir()
    return pasta


# --- massa: os visuais do painel ------------------------------------------------

def _csv(cabecalho: str, corpo: list[str]) -> str:
    return "\n".join([cabecalho, *corpo]) + "\n"


def csv_veredito(vereditos: dict[str, tuple[str, ...]] | None = None, meses: tuple[str, ...] = MESES, *,
                 conglomerado: str = CONGLOMERADO, extras: tuple[str, ...] = ()) -> str:
    """Uma linha por item e mês; o None de `vereditos` deixa o mês sem avaliação."""
    vereditos = vereditos if vereditos is not None else VEREDITO
    corpo = []
    for item, situacoes in vereditos.items():
        for mes, valor in zip(meses, situacoes):
            if valor is not None:
                corpo.append(f"{conglomerado},{mes}-01 00:00:00,{item} · {NOMES[item][0]},1,"
                             f"{int(valor == 'C')},{int(valor == 'NC')},{valor}")
    corpo.append(f"OUTRO CONGLOMERADO FICTÍCIO,{meses[-1]}-01 00:00:00,2.4 · {ITENS['2.4'][0]},1,1,0,C")
    return _csv("Conglomerado,Mês,item_label,Itens Avaliados,Itens Conformes,Itens Não Conformes,% Conformidade",
                [*corpo, *extras])


def csv_situacao(situacoes: dict[str, str] | None = None, *, conglomerado: str = CONGLOMERADO) -> str:
    """A situação de hoje; sem `situacoes`, a do último mês do veredito."""
    situacoes = situacoes if situacoes is not None else {item: valores[-1] for item, valores in VEREDITO.items()}
    return _csv("Cadeira,Conglomerado,escopo,item,status_txt (CUSTOM)",
                [f"{CADEIRA},{conglomerado},{NOMES[item][1]},{item},{valor}" for item, valor in situacoes.items()])


def csv_percentual() -> str:
    """O agregado "% Instituições Conformes no Item", que tem item e escopo mas não pode ser lido como a situação."""
    return _csv("Escopo,Item,Métrica,mes_ref,% Instituições Conformes no Item (CUSTOM)",
                [f"Resiliência,2.4,{ITENS['2.4'][0]},2026-10-01 00:00:00,0.5"])


def visuais(*, veredito: str | None = None, situacao_atual: str | None = None,
            sem: tuple[str, ...] = ()) -> dict[str, tuple[str, str]]:
    todos = {
        "veredito": ("Visão Geral", veredito if veredito is not None else csv_veredito()),
        "situacao": ("Visão Geral", situacao_atual if situacao_atual is not None else csv_situacao()),
        "percentual": ("Visão Geral", csv_percentual()),
        "evolucao": ("Visão Geral", _csv("mes_ref,% Itens (CUSTOM),% Conglomerado (CUSTOM)",
                                         ["2026-10-01 00:00:00,0.5,0"])),
        "monitorados": ("Visão Instituição", _csv("Itens Avaliados (CUSTOM)", ["3"])),
    }
    return {chave: valor for chave, valor in todos.items() if chave not in sem}


# --- massa: a tabela de chamados do painel Monitoramento Preventivo (#35) --------

CABECALHO_CHAMADOS = ("SLA ESTIMADO,Status SLA,Atraso,Mês Analise,Nr. TICKET,Status,Categoria,Subcategoria,"
                      "Prazo de SLA,Data de encerramento,Tempo Restante até Prazo de SLA (Dias úteis),"
                      "Tempo Restante até Dobro Prazo de SLA (Dias úteis)")
FVP = ("Conformidade", "Ferramenta de Validação em Produção")
UX = ("Monitoração e Gestão de Consequência", "Jornada UX")
OUTRA = ("Incidentes", "Subcategoria Fictícia")


def linha_chamado(numero: int, sla: str, prazo: str, encerrado: str | None = None, *, dobro: bool = False,
                  tipo: tuple[str, str] = OUTRA, restante: int = 10, restante_dobro: int = 20) -> str:
    """`sla` é "dentro" ou "fora"; com `encerrado`, o chamado está encerrado."""
    estimado = {"dentro": "DENTRO do SLA", "fora": "FORA do SLA"}[sla]
    if encerrado:
        estimado = {"dentro": "ENCERRADO - Dentro do SLA", "fora": "ENCERRADO - Fora do SLA"}[sla]
    return ",".join([estimado, "NI", "Superior Dobro SLA" if dobro else "Inferior Dobro SLA", "2026-11-01 00:00:00",
                     f"T-{numero:04d}", "ATENDIMENTO ENCERRADO" if encerrado else "EM ATENDIMENTO N2", *tipo,
                     f"{prazo} 00:00:00", f"{encerrado} 00:00:00" if encerrado else "", str(restante),
                     str(restante_dobro)])


def chamados_ficticios() -> list[str]:
    """Setembro: 1 de 3 dentro do SLA, com o de FVP fora. Outubro: 8 de 10 dentro, com o de FVP de setembro, que
    fechou em outubro, e um de Jornada UX fora. Novembro, até a exportação (17/11): 10 de 11 dentro, 3 abertos
    vencendo (2 sem recorte e o de Jornada UX) e 1 de FVP aberto e longe do prazo."""
    linhas = [linha_chamado(1, "dentro", "2026-09-10", "2026-09-09"),
              linha_chamado(2, "fora", "2026-09-15", "2026-09-30", dobro=True),
              linha_chamado(3, "fora", "2026-09-20", "2026-10-05", tipo=FVP),
              linha_chamado(4, "fora", "2026-10-20", "2026-10-25", tipo=UX)]
    linhas += [linha_chamado(10 + n, "dentro", "2026-10-15", "2026-10-14") for n in range(8)]
    linhas += [linha_chamado(20 + n, "dentro", "2026-11-05", "2026-11-04") for n in range(6)]
    linhas += [linha_chamado(30, "fora", "2026-11-06", "2026-11-10"),
               linha_chamado(31, "dentro", "2026-11-19", restante=1),
               linha_chamado(32, "dentro", "2026-11-21", restante=3),
               linha_chamado(33, "dentro", "2026-11-28", tipo=FVP, restante=10),
               linha_chamado(34, "dentro", "2026-11-20", tipo=UX, restante=2)]
    return linhas


def preventivo(conn, dados, linhas: list[str] | None = None, *, ingestao: int = 1) -> None:
    """O painel Monitoramento Preventivo: a tabela de chamados, um recorte dela e um visual sem as colunas."""
    linhas = chamados_ficticios() if linhas is None else linhas
    painel(conn, dados, {
        "chamados": ("Aba única", _csv(CABECALHO_CHAMADOS, linhas)),
        "recorte": ("Aba única", _csv(CABECALHO_CHAMADOS, linhas[:1])),
        "grupos": ("Aba única", _csv("Grupo Requisitante,Quantidade", ["Grupo Fictício,3"])),
    }, nome=NOME_PREVENTIVO, dashboard=PREVENTIVO, ingestao=ingestao)


# --- massa: as safras do painel [BSC] Resiliência de APIs (#36) ------------------

NOME_RESILIENCIA = "[BSC] Resiliência de APIs"
RESILIENCIA = "00000000-0000-4000-8000-0000000000cc"
BASE_FECHADA = f'painel "{NOME_RESILIENCIA}", safra fechada publicada em 09/11'
BASE_CORRENTE = f'painel "{NOME_RESILIENCIA}", prévia publicada em 17/11'
NAO_LIDO_RESILIENCIA = (f'O painel "{NOME_RESILIENCIA}" não foi lido: o dashboard "{NOME_RESILIENCIA}" ainda não '
                        "apareceu na lista do QuickSight")


def csv_tempo(apis: list[tuple[int, int]], instituicoes: int = 1) -> str:
    """Uma linha por API: (dias acima de 100%, dias acima de 120%) do SLA de tempo de resposta."""
    return _csv("_visaoInstituicao,Casa,Metodo_HTTP,Endpoint,Volume,Tempo de Resposta,Dias Fora do SLA - 100%,"
                "Dias Fora do SLA - 120%,APIs Não Conformes,Status",
                [f"Instituição Fictícia {n % instituicoes + 1},Casa Fictícia,GET,/ficticia/v1/recurso-{n},1000,0.4,"
                 f"{acima},{dobro},{int(dobro > 0)},{'Não Conforme' if dobro else 'Conforme'}"
                 for n, (acima, dobro) in enumerate(apis)])


def csv_disponibilidade(apis: list[tuple[float, int, int]]) -> str:
    """Uma linha por API: (disponibilidade do mês, dias fora do limiar diário, dias fora do longo)."""
    return _csv("Instituição,Casa,Método,Endpoint,Chamadas Válidas,Disponiblidade,Dias Fora do SLA - Diária,"
                "Dias Fora do SLA - Longa,APIs Não Conformes,Status Disp. Diária",
                [f"Instituição Fictícia,Casa Fictícia,GET,/ficticia/v1/recurso-{n},1000,{valor},{diaria},{longa},"
                 f"{int(diaria + longa > 0)},{'Não Conforme' if diaria + longa else 'Conforme'}"
                 for n, (valor, diaria, longa) in enumerate(apis)])


def csv_sobrecarga(status: str, leve: int, pesado: int) -> str:
    """A visão geral da instituição: o status e os dias acima de 0,5% e de 5% das chamadas com HTTP 529."""
    return _csv('Instituição,Casa,Chamadas Válidas,Sobrecarga,"Dias Fora do SLA - 0,5%",Dias Fora do SLA - 5%,Status',
                [f"Instituição Fictícia,Casa Fictícia,1000,0.001,{leve},{pesado},{status}"])


def csv_dias(mes: str, ate: int, *, limiares: bool = False) -> str:
    """O gráfico diário da aba: a coluna safra com todos os dias do mês, com a medida só até o dia `ate`."""
    ultimo = calendar.monthrange(int(mes[:4]), int(mes[5:]))[1]
    extra = ",_disponibilidade_longa_limiar_heavy (Custom),_disponibilidade_curta_limiar_heavy (Custom)"
    return _csv("Safra,_metrica (Custom)" + (extra if limiares else ""),
                [f"{mes}-{dia:02d} 00:00:00,{'0.9' if dia <= ate else ''}" + (",0.995,0.9500001" if limiares else "")
                 for dia in range(1, ultimo + 1)])


def visuais_resiliencia(mes: str, ate: int, publicado: str, *, tempo: list[tuple[int, int]],
                        disponibilidade: list[tuple[float, int, int]], sobrecarga: tuple[str, int, int],
                        sem: tuple[str, ...] = ()) -> dict[str, tuple[str, str]]:
    """As abas de uma safra; a Notas tem uma safra que não conta para o período, e as visões gerais sem endpoint
    não são as tabelas por API."""
    todos = {
        "notas": ("Notas", _csv("Safra,Nota", ["2027-01-31 00:00:00,9"])),
        "tr_dias": ("Tempo de Resposta", csv_dias(mes, ate)),
        "tr_geral": ("Tempo de Resposta", _csv("Status,APIs Não Conformes", ["Não Conforme,99"])),
        "tr_api": ("Tempo de Resposta", csv_tempo(tempo)),
        "publicado": ("Tempo de Resposta", _csv("Dados Publicados em:", [f"{publicado} 00:00:00"])),
        "disp_dias": ("Disponibilidade", csv_dias(mes, ate, limiares=True)),
        "disp_api": ("Disponibilidade", csv_disponibilidade(disponibilidade)),
        "sob_dia": ("Sobrecarga", _csv('Instituição,Casa,Dia,Chamadas Válidas,Sobrecarga,"Limiar Sobrecarga 0,5%"',
                                       [f"Instituição Fictícia,Casa Fictícia,{mes}-01 00:00:00,1000,0.001,0"])),
        "sob_geral": ("Sobrecarga", csv_sobrecarga(*sobrecarga)),
    }
    return {chave: valor for chave, valor in todos.items() if chave not in sem}


def fechada(**mudancas) -> dict[str, tuple[str, str]]:
    """Outubro, fechado: o 2.1 I não conforme (como no veredito), o 2.1 II e o 2.1 III conformes."""
    return visuais_resiliencia(**{"mes": "2026-10", "ate": 31, "publicado": "2026-11-09",
                                  "tempo": [(3, 1), (0, 0)], "disponibilidade": [(0.999, 0, 0)],
                                  "sobrecarga": ("Conforme", 2, 0), **mudancas})


def corrente(**mudancas) -> dict[str, tuple[str, str]]:
    """Novembro até o dia 16: 2.1 I e II em atenção, 2.1 III não conforme."""
    return visuais_resiliencia(**{"mes": "2026-11", "ate": 16, "publicado": "2026-11-17",
                                  "tempo": [(0, 0), (2, 0), (0, 0)], "disponibilidade": [(0.999, 0, 0), (0.996, 0, 0)],
                                  "sobrecarga": ("Não Conforme", 3, 1), **mudancas})


def resiliencia(conn, dados, visuais_fechada: dict | None = None, visuais_corrente: dict | None = None, *,
                referencia: str = "2026-11-01", erro: str | None = None, ingestao: int = 1) -> None:
    """O painel exportado: a safra fechada pela exportação de sempre e a corrente em `_safra_corrente`. Sem
    `visuais_corrente`, a tentativa da safra corrente fica sem visuais (o valor mais novo era o publicado, ou falhou
    com `erro`, e aí ficam os visuais da anterior)."""
    painel(conn, dados, visuais_fechada or fechada(), nome=NOME_RESILIENCIA, dashboard=RESILIENCIA, ingestao=ingestao)
    publicada = "2026-10-01"
    conn.execute(
        "INSERT INTO dashboard_safra (dashboard_id, controle, publicada, referencia, exportado_em, tentado_em, erro) "
        "VALUES (?, 'Referência', ?, ?, '2026-11-17T10:00:00Z', '2026-11-17T10:00:00Z', ?) ON CONFLICT (dashboard_id) "
        "DO UPDATE SET referencia = excluded.referencia, erro = excluded.erro",
        (RESILIENCIA, publicada, referencia if visuais_corrente or erro else publicada, erro))
    if erro is None:
        conn.execute("DELETE FROM dashboard_safra_visual WHERE dashboard_id = ?", (RESILIENCIA,))
    for ordem, (visual_id, (aba, texto)) in enumerate((visuais_corrente or {}).items()):
        arquivo = f"quicksight/{RESILIENCIA}/_safra_corrente/{aba}/{visual_id}/2026-11-17.csv"
        (dados / arquivo).parent.mkdir(parents=True, exist_ok=True)
        (dados / arquivo).write_text(texto, encoding="utf-8")
        conn.execute(
            "INSERT INTO dashboard_safra_visual (dashboard_id, id, aba, aba_ordem, ordem, nome, situacao, arquivo, "
            "linhas, exportado_em) VALUES (?, ?, ?, 0, ?, ?, 'exportado', ?, 1, '2026-11-17T10:00:00Z')",
            (RESILIENCIA, visual_id, aba, ordem, f"Visual {visual_id}", arquivo))
    conn.commit()


def visuais_csv(pasta: Path, mapa: dict[str, tuple[str, str]]) -> list[VisualCsv]:
    pasta.mkdir(parents=True, exist_ok=True)
    resultado = []
    for visual_id, (aba, texto) in mapa.items():
        arquivo = pasta / f"{visual_id}.csv"
        arquivo.write_text(texto, encoding="utf-8")
        resultado.append(VisualCsv(RESILIENCIA, visual_id, aba, visual_id, arquivo, cabecalho(arquivo), None))
    return resultado


# --- massa: a taxa de conversão semanal do painel [BSC] Produtos (#39) -----------

NOME_CONVERSAO = "[BSC] Produtos"
CONVERSAO = "00000000-0000-4000-8000-0000000000dd"
VARIANTES = {"2.6.2 I": "2.6.2 I - Jornada Fictícia Um", "2.6.2 II": "2.6.2 II - Jornada Fictícia Dois",
             "2.6.2 III": "2.6.2 III - Jornada Fictícia Três"}
BASE_CONVERSAO = f'painel "{NOME_CONVERSAO}", semanas até 13/11, publicado em 16/11'
NAO_LIDO_CONVERSAO = (f'O painel "{NOME_CONVERSAO}" não foi lido: o dashboard "{NOME_CONVERSAO}" ainda não apareceu '
                      "na lista do QuickSight")
# Com o TOP 3 de 80% em todos os meses, a tolerância é de 61% e o diagnóstico, de 38,4%. Setembro e outubro estão
# completos; novembro vai até a sexta 13/11. O 2.6.2 I fica conforme; o 2.6.2 II, não conforme, em novembro abaixo do
# diagnóstico; o 2.6.2 III tem uma semana abaixo em setembro (e fecha conforme) e, em novembro, fica conforme pela média
# ponderada por pouco (pela simples, ficaria não conforme): atenção.
CONVERSAO_FICTICIA = {
    "2.6.2 I": {"2026-09": [0.7] * 4, "2026-10": [0.7] * 5, "2026-11": [0.7, 0.72]},
    "2.6.2 II": {"2026-09": [0.5] * 4, "2026-10": [0.55] * 5, "2026-11": [0.3, 0.35]},
    "2.6.2 III": {"2026-09": [0.7, 0.55, 0.7, 0.7], "2026-10": [0.66] * 5, "2026-11": [(0.56, 100), (0.65, 300)]},
}


def sextas(mes: str) -> list[str]:
    """O dia de cada sexta do mês: a semana do painel leva a data da sexta."""
    ano, numero = map(int, mes.split("-"))
    return [f"{dia:02d}" for dia in range(1, calendar.monthrange(ano, numero)[1] + 1)
            if date(ano, numero, dia).weekday() == 4]


def semanas_do_item(por_mes: dict[str, list]) -> list[tuple[str, float | None, int]]:
    """(sexta, taxa, solicitações válidas): o valor é a taxa ou (taxa, válidas); as válidas, 100 se não vierem."""
    return [(f"{mes}-{sextas(mes)[n]}", *(valor if isinstance(valor, tuple) else (valor, 100)))
            for mes, valores in por_mes.items() for n, valor in enumerate(valores)]


def csv_taxa_semanal(semanas: list[tuple[str, float | None, int]], top3: float = 0.8) -> str:
    """O gráfico semanal: a taxa pela PCM e os limiares que o painel calcula pelo TOP 3 do mês (a tolerância é 80%
    dele menos 3 p.p.; o diagnóstico, 60% do mínimo)."""
    return _csv("semana,TOP 3 (MAX),Tx. Tolerância (MAX),Tx. Diagnóstico (MAX),Tx. Conversão PCM (CUSTOM),"
                "Tx. Conversão Planilhas (CUSTOM)",
                [f"{semana} 00:00:00,{top3},{round(0.8 * top3 - 0.03, 6)},{round(0.48 * top3, 6)},"
                 f"{'' if taxa is None else taxa}," for semana, taxa, _ in semanas])


def csv_validas(semanas: list[tuple[str, float | None, int]]) -> str:
    """O combo das solicitações por semana: as válidas são o peso da semana na taxa do mês."""
    return _csv("semana,solicitacoes_validas (SUM),_solicitacoes_invalidas (SUM),_porc_chamadas_validas_pcm (CUSTOM)",
                [f"{semana} 00:00:00,{validas},10,0.9" for semana, _, validas in semanas])


def visuais_conversao(por_mes: dict[str, list], *, publicado: str | None = "2026-11-16",
                      sem: tuple[str, ...] = ()) -> dict[str, str]:
    semanas = semanas_do_item(por_mes)
    todos = {"taxa": csv_taxa_semanal(semanas), "validas": csv_validas(semanas),
             "kpi": _csv("Taxa de Tolerância", ["0.61"])}
    if publicado:
        todos["publicado"] = _csv("Dados Publicados Em:", [f"{publicado} 00:00:00"])
    return {chave: texto for chave, texto in todos.items() if chave not in sem}


def conversao(conn, dados, por_item: dict[str, dict[str, str]] | None = None, *, erro: str | None = None,
              exportado: str = "2026-11-17T10:00:00Z", ingestao: int = 1) -> None:
    """O [BSC] Produtos exportado: a passada de sempre (o 2.6.2 I da safra fechada, que o Sentinela não lê) e a safra
    corrente, com os visuais de cada item do controle Item Monitorado em `_safra_corrente/<variante>`. Sem `por_item`,
    a tentativa fica sem visuais (ou falhou com `erro`, e aí ficam os da anterior)."""
    painel(conn, dados, {"taxa": ("Taxa de Conversão", csv_taxa_semanal(semanas_do_item(
        {"2026-10": [0.7] * 5})))}, nome=NOME_CONVERSAO, dashboard=CONVERSAO, ingestao=ingestao)
    conn.execute(
        "INSERT INTO dashboard_safra (dashboard_id, controle, publicada, referencia, exportado_em, tentado_em, erro) "
        "VALUES (?, 'Referência', '2026-10-01', '2026-11-01', ?, ?, ?) ON CONFLICT (dashboard_id) "
        "DO UPDATE SET erro = excluded.erro, tentado_em = excluded.tentado_em",
        (CONVERSAO, exportado, exportado, erro))
    if erro is None:
        conn.execute("DELETE FROM dashboard_safra_visual WHERE dashboard_id = ?", (CONVERSAO,))
    for item, mapa in (por_item or {}).items():
        for ordem, (visual_id, texto) in enumerate(mapa.items()):
            arquivo = (f"quicksight/{CONVERSAO}/_safra_corrente/{VARIANTES[item]}/Taxa de Conversão/{visual_id}/"
                       f"{exportado[:10]}.csv")
            (dados / arquivo).parent.mkdir(parents=True, exist_ok=True)
            (dados / arquivo).write_text(texto, encoding="utf-8")
            conn.execute(
                "INSERT INTO dashboard_safra_visual (dashboard_id, variante, id, aba, aba_ordem, ordem, nome, "
                "situacao, arquivo, linhas, exportado_em) "
                "VALUES (?, ?, ?, 'Taxa de Conversão', 4, ?, ?, 'exportado', ?, 1, ?)",
                (CONVERSAO, VARIANTES[item], visual_id, ordem, f"Visual {visual_id}", arquivo, exportado))
    conn.commit()


def conversao_ficticia(mudancas: dict[str, dict[str, list]] | None = None) -> dict[str, dict[str, str]]:
    return {item: visuais_conversao(por_mes) for item, por_mes in {**CONVERSAO_FICTICIA, **(mudancas or {})}.items()}


def novo_chamado(prazo: str, encerrado: str | None = None, *, fora: bool = False, dobro: bool = False,
                 restante: int | None = None, restante_dobro: int | None = None, tipo: tuple[str, str] = OUTRA
                 ) -> Chamado:
    return Chamado(prazo, encerrado, fora, dobro, restante, restante_dobro, tipo[0].casefold(), tipo[1].casefold())


def previas(conn) -> dict[tuple[str, str], sqlite3.Row]:
    return {(linha["item"], linha["mes"]): linha for linha in conn.execute("SELECT * FROM previa_item")}


def coletor(config, dados, **parametros) -> ColetorVeredito:
    fonte = config.fontes["portal_dados"]
    fonte = fonte.model_copy(update={"parametros": {**fonte.parametros, "conglomerado": CONGLOMERADO, **parametros}})
    return ColetorVeredito("portal_dados", fonte, diretorio=dados)


def detalhes(conn) -> dict:
    return json.loads(metrica(conn, "portal_dados")["detalhes"])


def riscos(conn, status: str = "aberto") -> dict[tuple[str, str], sqlite3.Row]:
    """Os riscos de sinal da fonte, por (item, condição)."""
    return {(linha["item"], linha["condicao"]): linha for linha in conn.execute(
        "SELECT * FROM risco WHERE origem = 'portal_dados' AND exemplo = 0 AND status = ?", (status,))}


def reportes(conn, indicador: str, datas: list[str], percentual: float = 100.0) -> None:
    conn.executemany(
        "INSERT INTO pcm_reporte_diario (indicador, data, rota, esperados, no_prazo, faltantes, percentual, "
        "dashboard_id, visual_id, lido_em) VALUES (?, ?, 'GET /rota-ficticia', 100, 100, 0, ?, 'd', 'v', 'x') "
        "ON CONFLICT (indicador, data, rota) DO UPDATE SET percentual = excluded.percentual",
        [(indicador, data, percentual) for data in datas])
    conn.commit()


# --- unitários ------------------------------------------------------------------

def test_rotulo_codigo_ordem_e_situacao_dos_itens():
    assert rotulo_item("2.6.2 III · Nome Fictício") == ("2.6.2 III", "Nome Fictício")
    assert rotulo_item("  2.3   ·  Nome  Fictício ") == ("2.3", "Nome Fictício")
    assert rotulo_item("2.1 Inventado") == ("2.1", "Inventado")      # palavra que começa com I não é romano
    assert rotulo_item("2.5") == ("2.5", None)
    assert rotulo_item("sem código") is None and rotulo_item(None) is None
    assert codigo_item("2.1  i") == "2.1 I" and codigo_item("2.6.1") == "2.6.1"
    assert codigo_item("2.1 I · Nome") is None and codigo_item("") is None
    codigos = ["2.6.2 III", "2.2 IV", "2.1 II", "2.10", "2.6.1", "2.1 I", "2.6.2 I", "2.3"]
    assert sorted(codigos, key=ordem_item) == ["2.1 I", "2.1 II", "2.2 IV", "2.3", "2.6.1", "2.6.2 I", "2.6.2 III",
                                               "2.10"]
    assert [situacao(t) for t in ("C", "nc", "Conforme", "Não  conforme", "nao conforme", "?", None)] == [
        "C", "NC", "C", "NC", "NC", None, None]


def test_ler_veredito_filtra_o_conglomerado_e_usa_as_contagens_sem_a_situacao(tmp_path):
    texto = csv_veredito({"2.4": ("NC",)}, ("2026-10",), extras=(
        f"{CONGLOMERADO},2026-09-01 00:00:00,2.4 · {ITENS['2.4'][0]},1,1,0,",          # sem situação: contagens
        f"{CONGLOMERADO},2026-08-01 00:00:00,2.4 · {ITENS['2.4'][0]},1,0,1,?",         # texto desconhecido
        f"{CONGLOMERADO},2026-07-01 00:00:00,sem código,1,0,1,NC",
        f"{CONGLOMERADO},,2.4 · {ITENS['2.4'][0]},1,0,1,NC",
        f"{CONGLOMERADO},2026-06-01 00:00:00,2.4 · {ITENS['2.4'][0]},,,,?",
    ))
    visuais_csv = [visual(tmp_path, "percentual", "Visão Geral", csv_percentual()),
                   visual(tmp_path, "veredito", "Visão Geral", texto)]
    leitura = ler_veredito(visuais_csv, CONGLOMERADO.lower())
    assert leitura.visual.id == "veredito" and leitura.nao_entendidas == 3
    assert {(linha.mes, linha.situacao) for linha in leitura.linhas} == {
        ("2026-10", "NC"), ("2026-09", "C"), ("2026-08", "NC")}
    assert {linha.conglomerado for linha in leitura.linhas} == {CONGLOMERADO}
    assert leitura.periodo() == ("2026-08", "2026-10")
    with pytest.raises(ErroPainel, match='o conglomerado "OUTRO" não aparece no veredito mensal'):
        ler_veredito(visuais_csv, "OUTRO")
    with pytest.raises(ErroPainel, match="não tem o visual do veredito mensal"):
        ler_veredito(visuais_csv[:1], CONGLOMERADO)


def test_ler_situacao_nao_confunde_o_agregado_por_item(tmp_path):
    texto = csv_situacao() + f"{CADEIRA},{CONGLOMERADO},Governança,sem código,C\n"
    leitura = ler_situacao([visual(tmp_path, "percentual", "Visão Geral", csv_percentual()),
                            visual(tmp_path, "situacao", "Visão Geral", texto)], CONGLOMERADO)
    assert leitura.visual.id == "situacao" and leitura.nao_entendidas == 1
    assert {(linha.item, linha.escopo, linha.cadeira, linha.situacao) for linha in leitura.linhas} == {
        ("2.1 I", "Resiliência", CADEIRA, "NC"), ("2.4", "Resiliência", CADEIRA, "NC"),
        ("2.5", "Qualidade de Dados", CADEIRA, "C")}
    with pytest.raises(ErroPainel, match="não tem o visual da situação atual"):
        ler_situacao([visual(tmp_path, "percentual", "Visão Geral", csv_percentual())], CONGLOMERADO)


def test_parametros_do_veredito_sao_validados(config, dados):
    for errado in ({"conglomerado": ""}, {"meses_acompanhamento": 3}, {"meses_aderencia": 25}, {"item_iqd": ""},
                   {"inventado": 1}, {"dashboard_previa": ""}, {"meta_chamados": 0}, {"meta_chamados": 1.5},
                   {"dias_atencao": -1}):
        with pytest.raises(ValidationError):
            coletor(config, dados, **errado)
    with pytest.raises(ValidationError):
        ColetorVeredito("portal_dados", FonteConfig(nome="Veredito"))    # o conglomerado é obrigatório


def test_ligar_conferencias_usa_a_meta_configurada_na_pcm(config, dados):
    pcm = config.fontes["pcm"]
    pcm = pcm.model_copy(update={"parametros": {**pcm.parametros, "meta_d1": 90, "meta_d7": 97}})
    veredito = coletor(config, dados)
    assert veredito.metas_pcm == {"d1": 95.0, "d7": 99.0}             # sem a PCM, a meta padrão dela
    ligar_conferencias([ColetorPcm("pcm", pcm, diretorio=dados), veredito])
    assert veredito.metas_pcm == {"d1": 90.0, "d7": 97.0}


# --- integrados: o coletor com o painel no banco --------------------------------

def test_veredito_grava_os_meses_e_o_item_nao_conforme_do_ultimo_mes_vira_sinal_de_risco(conn, config, dados):
    painel(conn, dados, visuais(), nome=NOME)
    preventivo(conn, dados)
    resiliencia(conn, dados, fechada(), corrente())
    conversao(conn, dados, conversao_ficticia())
    rodar(conn, coletor(config, dados))

    meses = {(linha["item"], linha["mes"]): linha for linha in conn.execute("SELECT * FROM veredito_mensal")}
    assert len(meses) == 12 and {linha["conglomerado"] for linha in meses.values()} == {CONGLOMERADO}
    assert (meses[("2.5", "2026-09")]["situacao"], meses[("2.5", "2026-09")]["nao_conformes"]) == ("NC", 1)
    assert (meses[("2.5", "2026-10")]["situacao"], meses[("2.5", "2026-10")]["avaliados"]) == ("C", 1)
    itens = {linha["codigo"]: tuple(linha)[1:5] for linha in conn.execute("SELECT * FROM item_manual")}
    assert itens == {item: (nome, escopo_item, CADEIRA, VEREDITO[item][-1])
                     for item, (nome, escopo_item) in ITENS.items()}

    # #32: a fonte não gera incidente nem problema; o veredito de 10/2026 não conforme (2.1 I e 2.4) vira risco.
    assert abertos(conn, "portal_dados") == []
    assert conn.execute("SELECT count(*) FROM problema WHERE origem = 'portal_dados'").fetchone()[0] == 0
    veredito = {chave: linha for chave, linha in riscos(conn).items() if chave[1] == "veredito"}
    assert sorted(veredito) == [("2.1 I", "veredito"), ("2.4", "veredito")]
    risco = veredito[("2.4", "veredito")]
    assert (risco["titulo"], risco["gravidade"], risco["marco"]) == ("Não conforme no veredito de 10/2026", "nc",
                                                                     "2026-10")
    assert risco["descricao"] == ("Em 10/2026, o item 2.4 (Reporte fictício, Resiliência) ficou não conforme no "
                                  "veredito do Painel Consolidador · painel do QuickSight")
    assert json.loads(risco["referencias"]) == []
    assert ("2.5", "veredito") not in veredito     # conforme no último mês, ainda que NC em setembro

    linha = metrica(conn, "portal_dados")
    assert (linha["completude"], linha["aderencia_tipo"]) == (1.0, "calculada")
    assert linha["aderencia"] == pytest.approx(3 / 9)                 # de agosto a outubro, 3 itens
    info = detalhes(conn)
    assert (info["lacunas"], info["avisos"]) == ([], [])
    assert info["veredito"] == {"de": "2026-08", "ate": "2026-10", "avaliados": 9, "conformes": 3, "itens_no_mes": 3,
                                "nao_conformes_no_mes": ["2.1 I", "2.4"]}
    assert info["observacoes"][:2] == [
        "Veredito de 10/2026: 1 de 3 itens conformes; não conformes: 2.1 I, 2.4",
        "Veredito: 3 de 9 avaliações (item e mês) conformes, de 08/2026 a 10/2026"]
    assert ("Situação atual, itens conformes por escopo: Qualidade de Dados 1 de 1; Resiliência 0 de 2"
            in info["observacoes"])
    assert info["situacao_divergentes"] == 0


def test_sinal_que_some_resolve_o_risco_e_o_que_segue_muda_de_marco(conn, config, dados):
    painel(conn, dados, visuais(), nome=NOME)
    rodar(conn, coletor(config, dados))
    assert sorted(riscos(conn)) == [("2.1 I", "veredito"), ("2.4", "veredito")]
    aberto_em = riscos(conn)[("2.4", "veredito")]["aberto_em"]

    # O painel avança: novembro tem o 2.1 I conforme e o 2.4 ainda não conforme. A lista, sem o 2.1 I, resolve o risco.
    novos = {"2.1 I": ("C", "NC", "C", "C"), "2.4": ("NC", "NC", "NC", "NC"), "2.5": ("C", "NC", "C", "C")}
    meses = ("2026-08", "2026-09", "2026-10", "2026-11")
    painel(conn, dados, visuais(veredito=csv_veredito(novos, meses),
                                situacao_atual=csv_situacao({item: v[-1] for item, v in novos.items()})), nome=NOME)
    rodar(conn, coletor(config, dados), agora=T0.replace(day=18))
    assert sorted(riscos(conn)) == [("2.4", "veredito")]
    assert sorted(riscos(conn, "resolvido")) == [("2.1 I", "veredito")]
    risco = riscos(conn)[("2.4", "veredito")]
    assert (risco["titulo"], risco["marco"], risco["aberto_em"]) == ("Não conforme no veredito de 11/2026", "2026-11",
                                                                    aberto_em)   # o mesmo risco, com o marco novo
    # O CSV novo vale para os meses dele; julho fica, para o histórico.
    assert conn.execute("SELECT count(*), min(mes) FROM veredito_mensal").fetchone()[:] == (15, "2026-07")

    # Tudo conforme: a lista vazia resolve o que restava.
    todos_conformes = {item: ("C",) * 4 for item in novos}
    painel(conn, dados, visuais(veredito=csv_veredito(todos_conformes, meses),
                                situacao_atual=csv_situacao({item: "C" for item in novos})), nome=NOME)
    rodar(conn, coletor(config, dados), agora=T0.replace(day=19))
    assert riscos(conn) == {}
    assert sorted(riscos(conn, "resolvido")) == [("2.1 I", "veredito"), ("2.4", "veredito")]


def test_situacao_atual_diferente_do_ultimo_mes_vira_aviso(conn, config, dados):
    painel(conn, dados, visuais(situacao_atual=csv_situacao({"2.1 I": "NC", "2.5": "NC"})), nome=NOME)
    rodar(conn, coletor(config, dados))
    info = detalhes(conn)
    assert info["avisos"] == ["1 item tem a situação atual diferente do último mês do veredito",
                              "Item 2.5: não conforme na situação atual e conforme no veredito de 10/2026"]
    # O item que não está na situação atual fica sem ela, mas segue com o veredito.
    assert conn.execute("SELECT situacao_atual FROM item_manual WHERE codigo = '2.4'").fetchone()[0] is None


def test_conferencia_do_item_do_iqd(conn, config, dados):
    conn.executemany("INSERT INTO iqd_oficial (mes, conglomerado, iqd, conforme, status, lido_em) "
                     "VALUES (?, 'CONGLOMERADO FICTÍCIO S.A.', ?, ?, ?, 'x')",
                     [("2026-09", 90.0, 0, "NÃO CONFORME"), ("2026-10", 91.0, 0, "NÃO CONFORME")])
    conn.executemany("INSERT INTO iqd_mensal (mes, instituicao, conglomerado, iqd, conforme, posicao, instituicoes, "
                     "lido_em) VALUES (?, ?, 'CONGLOMERADO FICTÍCIO S.A.', ?, ?, 1, 10, 'x')",
                     [("2026-08", "Instituição Fictícia A", 97.0, 1),
                      ("2026-07", "Instituição Fictícia A", 97.0, 1), ("2026-07", "Instituição Fictícia B", 90.0, 0)])
    painel(conn, dados, visuais(), nome=NOME)
    rodar(conn, coletor(config, dados))
    info = detalhes(conn)
    # setembro e outubro pelo enquadramento do conglomerado, agosto pela única instituição e julho sem comparação
    assert info["conferencia_iqd"] == {"item": "2.5", "conferidos": 2, "divergentes": 1, "sem_comparacao": 1}
    assert info["avisos"] == ["1 mês do item 2.5 diverge do IQD",
                              "Item 2.5 em 10/2026: conforme no veredito e não conforme no IQD"]
    assert "2 meses do item 2.5 conferem com o IQD" in info["observacoes"]


def test_conferencia_do_item_dos_reportes_com_a_pcm(conn, config, dados):
    reportes(conn, "d1", dias("2026-07-01", 31))
    reportes(conn, "d7", dias("2026-07-01", 31))                       # julho inteiro sem falha
    reportes(conn, "d1", dias("2026-08-01", 31))
    reportes(conn, "d7", dias("2026-08-01", 31))
    reportes(conn, "d7", ["2026-08-15"], 98.0)                         # agosto com um dia abaixo dos 99%
    reportes(conn, "d1", ["2026-09-03"], 90.0)                         # setembro com um dia abaixo dos 95%
    reportes(conn, "d1", dias("2026-10-01", 5))                        # outubro só em parte, sem falha
    vereditos = {"2.4": ("NC", "C", "NC", "NC")}
    painel(conn, dados, visuais(veredito=csv_veredito(vereditos), situacao_atual=csv_situacao({"2.4": "NC"})),
           nome=NOME)
    rodar(conn, coletor(config, dados))
    info = detalhes(conn)
    assert info["conferencia_pcm"] == {"item": "2.4", "conferidos": 1, "divergentes": 2, "sem_comparacao": 1}
    assert info["avisos"] == [
        "2 meses do item 2.4 divergem da PCM",
        "Item 2.4 em 07/2026: não conforme no veredito, mas a PCM não tem dia abaixo da meta no mês",
        "Item 2.4 em 08/2026: conforme no veredito, mas a PCM tem 1 dia e rota abaixo da meta"]
    assert "1 mês do item 2.4 confere com a PCM" in info["observacoes"]
    assert "conferencia_iqd" not in info                              # o item 2.5 não veio no painel

    # Com a meta de 97% no D+7, agosto deixa de ter falha, mas a PCM cobre o mês todo: confere.
    veredito = coletor(config, dados)
    veredito.metas_pcm = {"d1": 95.0, "d7": 97.0}
    rodar(conn, veredito, agora=T0.replace(day=18))
    assert detalhes(conn)["conferencia_pcm"] == {"item": "2.4", "conferidos": 2, "divergentes": 1,
                                                 "sem_comparacao": 1}


def test_erros_do_painel_viram_lacunas_e_os_incidentes_ficam(conn, config, dados):
    rodar(conn, coletor(config, dados))
    sem_preventivo = (f'o dashboard "{NOME_PREVENTIVO}" ainda não apareceu na lista do QuickSight')
    assert detalhes(conn)["lacunas"] == [
        f'Painel do QuickSight, veredito mensal por item: o dashboard "{NOME}" ainda não apareceu na lista do '
        "QuickSight",
        f'Painel do QuickSight, situação atual de cada item: o dashboard "{NOME}" ainda não apareceu na lista do '
        "QuickSight",
        f"Painel do QuickSight, chamados da prévia do mês: {sem_preventivo}",
        f'Painel do QuickSight, safras do {NOME_RESILIENCIA}: o dashboard "{NOME_RESILIENCIA}" ainda não apareceu '
        "na lista do QuickSight",
        f'Painel do QuickSight, taxa de conversão semanal do {NOME_CONVERSAO}: o dashboard "{NOME_CONVERSAO}" ainda '
        "não apareceu na lista do QuickSight"]
    assert metrica(conn, "portal_dados")["completude"] == 0.0
    # Sem a tabela de chamados ou sem as safras, os itens delas ficam sem prévia, com o erro; o 2.4 não depende delas.
    linhas = previas(conn)
    assert linhas[("2.3", "2026-11")]["motivo"] == f'O painel "{NOME_PREVENTIVO}" não foi lido: {sem_preventivo}'
    assert linhas[("2.1 II", "2026-11")]["motivo"] == NAO_LIDO_RESILIENCIA
    assert linhas[("2.6.2 III", "2026-11")]["motivo"] == NAO_LIDO_CONVERSAO
    assert {chave: linha["situacao"] for chave, linha in linhas.items()} == {
        ("2.3", "2026-11"): "sem", ("2.2 II", "2026-11"): "sem", ("2.6.1", "2026-11"): "sem",
        ("2.4", "2026-11"): "sem", ("2.1 I", "2026-11"): "sem", ("2.1 II", "2026-11"): "sem",
        ("2.1 III", "2026-11"): "sem", ("2.6.2 I", "2026-11"): "sem", ("2.6.2 II", "2026-11"): "sem",
        ("2.6.2 III", "2026-11"): "sem", ("2.5", "2026-11"): "sem",
        **{(item, "2026-11"): "sem" for item in ITENS_DIRETORIO}}
    assert linhas[("2.4", "2026-11")]["motivo"] == "A PCM ainda não tem reporte do mês"
    assert linhas[("2.5", "2026-11")]["motivo"] == SEM_IQD
    assert linhas[("2.2 IV", "2026-11")]["motivo"] == SEM_DIRETORIO

    painel(conn, dados, visuais(), nome=NOME)
    rodar(conn, coletor(config, dados))
    antes = {chave: (linha["titulo"], linha["marco"]) for chave, linha in riscos(conn).items()}
    assert antes

    painel(conn, dados, visuais(sem=("veredito",)), nome=NOME, ingestao=0)
    preventivo(conn, dados, ingestao=0)
    resiliencia(conn, dados, fechada(), corrente(), ingestao=0)
    conversao(conn, dados, conversao_ficticia(), ingestao=0)
    rodar(conn, coletor(config, dados), agora=T0.replace(day=18))
    info = detalhes(conn)
    assert info["lacunas"] == ["Painel do QuickSight, veredito mensal por item: o painel não tem o visual do "
                               "veredito mensal por item do manual"]
    assert info["avisos"] == [
        f'O painel "{NOME}" está com a ingestão desligada na tela Coletas do QuickSight: os dados dele não se '
        "atualizam",
        f'O painel "{NOME_PREVENTIVO}" está com a ingestão desligada na tela Coletas do QuickSight: os dados dele '
        "não se atualizam",
        f'O painel "{NOME_RESILIENCIA}" está com a ingestão desligada na tela Coletas do QuickSight: os dados dele '
        "não se atualizam",
        f'O painel "{NOME_CONVERSAO}" está com a ingestão desligada na tela Coletas do QuickSight: os dados dele '
        "não se atualizam"]
    assert metrica(conn, "portal_dados")["completude"] == pytest.approx(4 / 5)
    assert {chave: (linha["titulo"], linha["marco"]) for chave, linha in riscos(conn).items()} == antes
    # sem o veredito (sinais None), nada se resolve

    preventivo(conn, dados, [linha_chamado(1, "dentro", "", "2026-11-02")])
    rodar(conn, coletor(config, dados, conglomerado="OUTRO"), agora=T0.replace(day=19))
    assert detalhes(conn)["lacunas"] == [
        "Painel do QuickSight, veredito mensal por item: o painel não tem o visual do veredito mensal por item do "
        "manual",
        'Painel do QuickSight, situação atual de cada item: o conglomerado "OUTRO" não aparece na situação atual '
        "dos itens",
        "Painel do QuickSight, chamados da prévia do mês: a tabela de chamados veio sem nenhum chamado entendido"]


def test_api_do_manual_junta_o_veredito_dos_ultimos_meses_e_a_previa(conn, config, dados, caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    assert cliente.get("/api/manual").json() == {
        "meses": [], "itens": [], "lido_em": None, "previa": {"meses": [], "em_andamento": None, "calculado_em": None}}

    vereditos = {"2.1 I": ("NC", None, "NC", "NC"), "2.4": ("NC", "NC", "NC", "NC"), "2.5": ("C", "C", "NC", "C")}
    painel(conn, dados, visuais(veredito=csv_veredito(vereditos)), nome=NOME)
    rodar(conn, coletor(config, dados))
    corpo = cliente.get("/api/manual").json()
    assert corpo["meses"] == ["2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10"]
    # Os itens do veredito e os da prévia numa lista só, na ordem do manual.
    assert [item["codigo"] for item in corpo["itens"]] == ["2.1 I", "2.1 II", "2.1 III", "2.2 I", "2.2 II", "2.2 III",
                                                           "2.2 IV", "2.3", "2.4", "2.5", "2.6.1", "2.6.2 I",
                                                           "2.6.2 II", "2.6.2 III"]
    primeiro = corpo["itens"][0]
    sem_safra = {"situacao": "sem", "motivo": NAO_LIDO_RESILIENCIA, "base": None, "ate": None}
    assert primeiro == {"codigo": "2.1 I", "nome": ITENS["2.1 I"][0], "escopo": "Resiliência", "situacao_atual": "NC",
                        "meses": [None, None, "NC", None, "NC", "NC"], "avaliados": 3, "conformes": 0,
                        "previa": [sem_safra], "riscos": 1}   # o risco do veredito de 10/2026
    # O item que só a prévia conhece fica sem veredito nos meses fechados.
    so_previa = corpo["itens"][4]
    assert (so_previa["meses"], so_previa["avaliados"], so_previa["situacao_atual"]) == ([None] * 6, 0, None)
    assert so_previa["previa"][0]["situacao"] == "sem"                # sem o painel Monitoramento Preventivo
    assert corpo["itens"][3]["previa"][0]["motivo"] == SEM_DIRETORIO   # 2.2 I: sem o diretório coletado
    assert (corpo["itens"][9]["conformes"], corpo["itens"][9]["avaliados"]) == (3, 4)
    assert [item["riscos"] for item in corpo["itens"]] == [1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0]   # 2.1 I e 2.4
    assert corpo["lido_em"] == "2026-11-17T12:00:00Z"
    assert veredito_por_item(conn, meses=2)["meses"] == ["2026-09", "2026-10"]
    # `em_andamento` vem do relógio do servidor, que não é o do teste: confere-se com o relógio passado.
    assert (corpo["previa"]["meses"], corpo["previa"]["calculado_em"]) == (["2026-11"], "2026-11-17T12:00:00Z")
    assert monitoramento_bacen(conn, T0)["previa"]["em_andamento"] == "2026-11"

    # Sem prévia calculada, os itens do veredito seguem com a lista da prévia vazia.
    conn.execute("DELETE FROM previa_item")
    corpo = monitoramento_bacen(conn, T0)
    assert [item["codigo"] for item in corpo["itens"]] == ["2.1 I", "2.4", "2.5"]
    assert all(item["previa"] == [] for item in corpo["itens"])
    assert corpo["previa"] == {"meses": [], "em_andamento": None, "calculado_em": None}
    pagina = cliente.get("/").text
    assert 'id="e-manual"' in pagina and 'id="e-previa"' not in pagina


def test_migracao_0023_cria_as_tabelas_e_resolve_a_pendencia(tmp_path, monkeypatch):
    from sentinela import banco

    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0023"])
    conexao = banco.criar_banco(tmp_path / "antes.db")
    conexao.execute("INSERT INTO fonte (id, nome) VALUES ('portal_dados', 'Portal')")
    conexao.execute("INSERT INTO pendencia (codigo, fonte_id, titulo, criada_em) VALUES "
                    "('portal_dados_origem', 'portal_dados', 'Portal', 'x'), ('anexo_mqd_fvp', NULL, 'Anexo', 'x')")
    conexao.commit()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0024"])
    assert banco.migrar(conexao) == ["0023_veredito_manual"]
    assert dict(conexao.execute("SELECT codigo, status FROM pendencia").fetchall()) == \
        {"portal_dados_origem": "resolvida", "anexo_mqd_fvp": "aberta"}
    tabelas = {linha[0] for linha in conexao.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"item_manual", "veredito_mensal", "veredito_leitura_painel"} <= tabelas
    conexao.close()


def test_banco_novo_ja_nasce_com_as_tabelas_do_veredito(tmp_path: Path):
    conexao = criar_banco(tmp_path / "novo.db")
    colunas = {linha[1] for linha in conexao.execute("PRAGMA table_info(veredito_mensal)")}
    assert {"item", "mes", "conglomerado", "situacao"} <= colunas
    conexao.close()


# --- #35: prévia do mês -----------------------------------------------------------

ATENDIMENTO, IMPLEMENTACAO, JORNADA = REGRAS_CHAMADOS


def test_chamado_conta_no_mes_do_prazo_e_enquanto_segue_aberto():
    no_prazo = novo_chamado("2026-10-20", "2026-10-25")
    assert [no_prazo.do_mes(mes) for mes in ("2026-09", "2026-10", "2026-11")] == [False, True, False]
    fechou_depois = novo_chamado("2026-09-20", "2026-11-05", fora=True)
    assert [fechou_depois.do_mes(mes) for mes in ("2026-09", "2026-10", "2026-11", "2026-12")] == [
        True, True, True, False]
    aberto = novo_chamado("2026-08-10", fora=True)
    assert all(aberto.do_mes(mes) for mes in ("2026-08", "2026-09", "2026-12")) and not aberto.do_mes("2026-07")


def test_regra_do_atendimento_de_chamados():
    def regra(chamados, *, em_curso=True):
        return regra_chamados(ATENDIMENTO, "2026-11", chamados, meta=0.8, dias_atencao=3, em_curso=em_curso)

    dentro = [novo_chamado("2026-11-05", "2026-11-04") for _ in range(8)]
    fora = [novo_chamado("2026-11-06", "2026-11-10", fora=True) for _ in range(2)]
    conforme = regra(dentro + fora)
    assert (conforme.situacao, conforme.chamados, conforme.fora, conforme.dobro) == ("C", 10, 2, 0)
    assert conforme.motivo == ("8 de 10 chamados dentro do SLA (80%), na meta de 80%; nenhum passou do dobro do "
                               "prazo")
    abaixo = regra(dentro[:7] + fora + [novo_chamado("2026-11-07", fora=True)])
    assert (abaixo.situacao, abaixo.motivo) == ("NC", "7 de 10 chamados dentro do SLA (70%), abaixo da meta de 80%; "
                                                      "nenhum passou do dobro do prazo")
    dobro = regra(dentro + fora[:1] + [novo_chamado("2026-10-01", fora=True, dobro=True)])
    assert (dobro.situacao, dobro.motivo) == ("NC", "8 de 10 chamados dentro do SLA (80%), na meta de 80%; 1 passou "
                                                    "do dobro do prazo")

    # Conforme até agora, mas dois abertos vencendo derrubam o percentual: atenção, só no mês em curso.
    vencendo = dentro[:7] + fora[:1] + [novo_chamado("2026-11-19", restante=1), novo_chamado("2026-11-21", restante=3)]
    atencao = regra(vencendo)
    assert (atencao.situacao, atencao.vencendo) == ("atencao", 2)
    assert atencao.motivo == ("9 de 10 chamados dentro do SLA (90%), na meta de 80%; nenhum passou do dobro do prazo; "
                              "2 abertos vencem em até 3 dias úteis e podem deixar o item abaixo da meta")
    assert regra(vencendo, em_curso=False).situacao == "C"
    folgado = dentro + [novo_chamado("2026-11-19", restante=1)]          # 8 de 9 seguem na meta mesmo se estourar
    assert (regra(folgado).situacao, regra(folgado).vencendo) == ("C", 1)
    perto_do_dobro = regra(dentro + [novo_chamado("2026-11-03", fora=True, restante=-4, restante_dobro=2)])
    assert perto_do_dobro.situacao == "atencao"
    assert perto_do_dobro.motivo.endswith("; 1 aberto fora do SLA chega ao dobro do prazo em até 3 dias úteis")

    vazio = regra([novo_chamado("2026-12-01")])
    assert (vazio.situacao, vazio.motivo, vazio.chamados) == ("sem", "Nenhum chamado no mês até agora", 0)


def test_regra_dos_recortes_de_fvp_e_de_jornada():
    chamados = [novo_chamado("2026-11-05", "2026-11-04", tipo=FVP),
                novo_chamado("2026-11-06", "2026-11-04", tipo=OUTRA), novo_chamado("2026-11-20", restante=2, tipo=UX)]
    fvp = regra_chamados(IMPLEMENTACAO, "2026-11", chamados, meta=0.8, dias_atencao=3, em_curso=True)
    assert (fvp.situacao, fvp.motivo) == ("C", "1 chamado de FVP e correções de APIs, nenhum fora do SLA")
    ux = regra_chamados(JORNADA, "2026-11", chamados, meta=0.8, dias_atencao=3, em_curso=True)
    assert (ux.situacao, ux.motivo) == ("atencao", "1 chamado de Jornada UX, nenhum fora do SLA; 1 aberto vence em "
                                                    "até 3 dias úteis")
    correcao = ("Conformidade", "Correções Necessárias em APIs")
    nc = regra_chamados(IMPLEMENTACAO, "2026-11", [*chamados, novo_chamado("2026-11-07", fora=True, tipo=correcao)],
                        meta=0.8, dias_atencao=3, em_curso=False)
    assert (nc.situacao, nc.motivo) == ("NC", "1 de 2 chamados de FVP e correções de APIs fora do SLA")
    vazio = regra_chamados(JORNADA, "2026-10", chamados, meta=0.8, dias_atencao=3, em_curso=False)
    assert (vazio.situacao, vazio.motivo) == ("sem", "Nenhum chamado de Jornada UX no mês")


def test_regra_dos_reportes_pela_pcm():
    metas = {"d1": 95.0, "d7": 99.0}
    reportes = [{"indicador": "d1", "data": data, "percentual": 100.0} for data in dias("2026-11-01", 15)]
    reportes += [{"indicador": "d7", "data": data, "percentual": 99.5} for data in dias("2026-11-01", 9)]
    reportes.append({"indicador": "d1", "data": "2026-10-31", "percentual": 50.0})        # outro mês
    conforme = regra_pcm("2.4", "2026-11", reportes, metas)
    assert (conforme.situacao, conforme.ate, conforme.base) == ("C", "2026-11-15", "reportes diários da PCM")
    assert conforme.motivo == ("Nenhum dia e rota abaixo da meta (D+1 95%, D+7 99%); reportes: D+1 até 15/11, D+7 "
                               "até 09/11")
    reportes += [{"indicador": "d7", "data": "2026-11-03", "percentual": 98.0},
                 {"indicador": "d7", "data": "2026-11-04", "percentual": None}]
    assert regra_pcm("2.4", "2026-11", reportes, metas).motivo.startswith("1 dia e rota abaixo da meta (")
    vazio = regra_pcm("2.4", "2026-12", reportes, metas)
    assert (vazio.situacao, vazio.motivo, vazio.ate) == ("sem", "A PCM ainda não tem reporte do mês", None)


def test_meses_da_previa():
    assert meses_da_previa("2026-11", "2026-10") == ["2026-11"]
    assert meses_da_previa("2026-12", "2026-10") == ["2026-11", "2026-12"]       # outubro ainda sem veredito
    assert meses_da_previa("2026-12", "2026-08") == ["2026-11", "2026-12"]
    assert meses_da_previa("2026-01", None) == ["2026-01"]


def test_ler_chamados_usa_a_maior_tabela_e_conta_as_linhas_nao_entendidas(tmp_path):
    linhas = chamados_ficticios()[:3]
    sem_prazo = linha_chamado(90, "dentro", "", "2026-11-02")
    partes = linha_chamado(91, "dentro", "2026-11-02", "2026-11-02").split(",")
    partes[9] = ""                                                    # encerrado, mas sem a data de encerramento
    encerrado_sem_data = ",".join(partes)
    visuais_csv = [visual(tmp_path, "recorte", "Aba única", _csv(CABECALHO_CHAMADOS, linhas[:1])),
                   visual(tmp_path, "chamados", "Aba única", _csv(CABECALHO_CHAMADOS,
                                                                  [*linhas, sem_prazo, encerrado_sem_data])),
                   visual(tmp_path, "grupos", "Aba única", _csv("Grupo Requisitante,Quantidade", ["Fictício,1"]))]
    leitura = ler_chamados(visuais_csv)
    assert (leitura.visual.id, len(leitura.linhas), leitura.nao_entendidas) == ("chamados", 3, 2)
    assert leitura.linhas[0] == Chamado("2026-09-10", "2026-09-09", False, False, 10, 20, "incidentes",
                                        "subcategoria fictícia")
    assert leitura.periodo() == ("2026-09", "2026-09")
    with pytest.raises(ErroPainel, match="não tem a tabela de chamados"):
        ler_chamados(visuais_csv[2:])


def _painel_da_previa(conn, dados, *, vereditos: dict | None = None, meses: tuple[str, ...] = MESES) -> None:
    """O veredito oficial de 09 e 10/2026 dos itens dos chamados (o 2.6.1 de outubro diverge da regra), o 2.4 e o
    2.5 em todos os meses, e a PCM com novembro sem falha."""
    vereditos = vereditos or {"2.2 II": (None, None, "NC", "NC"), "2.3": (None, None, "NC", "C"),
                              "2.4": ("NC", "NC", "NC", "NC"), "2.5": ("C", "C", "C", "C"),
                              "2.6.1": (None, None, None, "C")}
    painel(conn, dados, visuais(veredito=csv_veredito(vereditos, meses),
                                situacao_atual=csv_situacao({item: v[-1] for item, v in vereditos.items()})), nome=NOME)
    preventivo(conn, dados)
    reportes(conn, "d1", dias("2026-11-01", 15))
    reportes(conn, "d7", dias("2026-11-01", 9))


def test_previa_do_mes_corrente_e_conferencia_da_regra_com_o_veredito(conn, config, dados):
    _painel_da_previa(conn, dados)
    rodar(conn, coletor(config, dados))

    linhas = previas(conn)
    assert {chave: linha["situacao"] for chave, linha in linhas.items()} == {
        ("2.2 II", "2026-09"): "NC", ("2.2 II", "2026-10"): "NC", ("2.2 II", "2026-11"): "C",
        ("2.3", "2026-09"): "NC", ("2.3", "2026-10"): "C", ("2.3", "2026-11"): "atencao",
        ("2.6.1", "2026-10"): "NC", ("2.6.1", "2026-11"): "atencao",
        ("2.4", "2026-11"): "C", ("2.5", "2026-11"): "sem",
        **{(item, "2026-11"): "sem" for item in ITENS_RESILIENCIA + ITENS_CONVERSAO + ITENS_DIRETORIO}}
    atendimento = linhas[("2.3", "2026-11")]
    assert tuple(atendimento)[2:10] == (
        "atencao", "10 de 11 chamados dentro do SLA (90,91%), na meta de 80%; nenhum passou do dobro do prazo; 3 "
        "abertos vencem em até 3 dias úteis e podem deixar o item abaixo da meta", BASE_PAINEL, "2026-11-17", 11, 1, 0,
        3)
    assert (linhas[("2.3", "2026-10")]["ate"], linhas[("2.3", "2026-10")]["vencendo"]) == ("2026-10-31", 0)

    info = detalhes(conn)
    assert (info["lacunas"], metrica(conn, "portal_dados")["completude"]) == (
        [f'Painel do QuickSight, safras do {NOME_RESILIENCIA}: o dashboard "{NOME_RESILIENCIA}" ainda não apareceu na '
         "lista do QuickSight",
         f'Painel do QuickSight, taxa de conversão semanal do {NOME_CONVERSAO}: o dashboard "{NOME_CONVERSAO}" ainda '
         "não apareceu na lista do QuickSight"], 0.6)
    assert info["avisos"] == ["1 mês fechado diverge da regra da prévia: a prévia desses itens pode errar",
                              "Item 2.6.1 em 10/2026: não conforme pela regra da prévia e conforme no veredito"]
    assert info["conferencia_previa"] == {"itens": ["2.2 II", "2.3", "2.6.1"], "conferidos": 4, "divergentes": 1}
    assert info["previa"] == {"mes": "2026-11", "com_previa": 4, "conformes": 2, "nao_conformes": [],
                              "atencao": ["2.3", "2.6.1"], "sem_previa": 10}
    assert info["observacoes"][-2:] == [
        "Prévia de 11/2026, que não é o veredito oficial: 2 de 4 itens conformes até agora; em atenção: 2.3, 2.6.1",
        "A regra da prévia confere com o veredito em 4 de 5 meses fechados (2.2 II, 2.3, 2.6.1)"]
    leitura = conn.execute("SELECT * FROM veredito_leitura_painel WHERE indicador = 'previa'").fetchone()
    assert (leitura["dashboard_id"], leitura["visual_id"], leitura["linhas"], leitura["inicio"], leitura["fim"]) == (
        PREVENTIVO, "chamados", 23, "2026-09", "2026-11")

    # A prévia não abre incidente; vira sinal de risco só onde o mês pode fechar não conforme ou está em atenção.
    assert abertos(conn, "portal_dados") == []
    previa_riscos = {chave: (linha["titulo"], linha["gravidade"], linha["marco"])
                     for chave, linha in riscos(conn).items() if chave[1] == "previa"}
    assert previa_riscos == {("2.3", "previa"): ("Em atenção em 11/2026", "atencao", "2026-11"),
                             ("2.6.1", "previa"): ("Em atenção em 11/2026", "atencao", "2026-11")}
    assert riscos(conn)[("2.3", "previa")]["descricao"] == f"11/2026: {atendimento['motivo']}"

    corpo = previa_por_item(conn, T0)
    assert (corpo["meses"], corpo["em_andamento"], corpo["calculado_em"]) == (["2026-11"], "2026-11",
                                                                                "2026-11-17T12:00:00Z")
    assert [item["codigo"] for item in corpo["itens"]] == ["2.1 I", "2.1 II", "2.1 III", "2.2 I", "2.2 II", "2.2 III",
                                                           "2.2 IV", "2.3", "2.4", "2.5", "2.6.1", "2.6.2 I",
                                                           "2.6.2 II", "2.6.2 III"]
    assert corpo["itens"][7] == {"codigo": "2.3", "nome": NOMES["2.3"][0], "escopo": "Governança", "meses": [{
        "situacao": "atencao", "motivo": atendimento["motivo"], "base": BASE_PAINEL, "ate": "2026-11-17"}]}
    assert corpo["itens"][9]["meses"] == [{"situacao": "sem", "motivo": SEM_IQD, "base": None, "ate": None}]


def test_previa_mostra_o_mes_fechado_ate_sair_o_veredito_oficial(conn, config, dados):
    _painel_da_previa(conn, dados)
    rodar(conn, coletor(config, dados), agora=DEZEMBRO)
    linhas = previas(conn)
    # Novembro fechou no relógio, mas a exportação é de 17/11: o dado do mês vai até ela.
    assert (linhas[("2.3", "2026-11")]["situacao"], linhas[("2.3", "2026-11")]["ate"]) == ("atencao", "2026-11-17")
    assert linhas[("2.3", "2026-12")]["motivo"] == "A tabela de chamados foi exportada em 17/11/2026, antes do mês"
    assert linhas[("2.4", "2026-12")]["situacao"] == "sem"
    corpo = previa_por_item(conn, DEZEMBRO)
    assert (corpo["meses"], corpo["em_andamento"]) == (["2026-11", "2026-12"], "2026-12")

    # Saiu o veredito de novembro: a prévia fica só com dezembro, e novembro passa a conferir a regra.
    vereditos = {"2.2 II": (None, "NC", "NC", "C"), "2.3": (None, "NC", "C", "C"), "2.4": ("NC", "NC", "NC", "NC"),
                 "2.5": ("C", "C", "C", "C"), "2.6.1": (None, None, "C", "C")}
    _painel_da_previa(conn, dados, vereditos=vereditos, meses=("2026-08", "2026-09", "2026-10", "2026-11"))
    rodar(conn, coletor(config, dados), agora=DEZEMBRO.replace(day=4))
    assert previa_por_item(conn, DEZEMBRO)["meses"] == ["2026-12"]
    # 2.2 II e 2.3 conferem em setembro, outubro e novembro; o 2.6.1, só em novembro.
    assert detalhes(conn)["conferencia_previa"] == {"itens": ["2.2 II", "2.3", "2.6.1"], "conferidos": 7,
                                                    "divergentes": 1}


def _linhas(texto: str) -> list[dict[str, str]]:
    return [{chave.strip().casefold(): valor.strip() for chave, valor in linha.items()}
            for linha in csv.DictReader(io.StringIO(texto))]


def test_regras_do_2_1_pelo_status_que_o_painel_calcula():
    # 2.1 I: a API com um dia acima de 120% fica não conforme; acima de 100%, só pede atenção no mês em curso.
    nc = regra_tempo(_linhas(csv_tempo([(3, 1), (1, 2), (0, 0)], instituicoes=2)), "2026-10", em_curso=False)
    assert (nc.item, nc.mes, nc.situacao, nc.motivo) == (
        "2.1 I", "2026-10", "NC", "2 de 3 APIs com algum dia acima de 120% do SLA de tempo de resposta em 2 "
        "instituições")
    acima = _linhas(csv_tempo([(0, 0), (2, 0), (1, 0)]))
    atencao = regra_tempo(acima, "2026-11", em_curso=True, base="b", ate="2026-11-16")
    assert (atencao.situacao, atencao.motivo, atencao.base, atencao.ate) == (
        "atencao", "3 APIs, nenhuma com dia acima de 120% do SLA de tempo de resposta; 2 passaram de 100% em algum "
        "dia", "b", "2026-11-16")
    assert regra_tempo(acima, "2026-10", em_curso=False).situacao == "C"          # o mês fechado não tem atenção
    conforme = regra_tempo(_linhas(csv_tempo([(0, 0)])), "2026-11", em_curso=True)
    assert (conforme.situacao, conforme.motivo) == (
        "C", "1 API, nenhuma com dia acima de 100% do SLA de tempo de resposta")
    assert (regra_tempo([], "2026-11", em_curso=True).situacao,
            regra_tempo([], "2026-11", em_curso=True).motivo) == ("sem", "Nenhuma API com chamadas no mês")

    # 2.1 II: um dia fora do limiar diário ou do longo; perto do longo pede atenção no mês em curso.
    limiares = {"diario": 0.95, "longo": 0.995, "margem": 0.0025}
    nc = regra_disponibilidade(_linhas(csv_disponibilidade([(0.98, 2, 0), (0.999, 0, 0), (0.9, 0, 1)])), "2026-10",
                               em_curso=False, **limiares)
    assert (nc.item, nc.situacao, nc.motivo) == (
        "2.1 II", "NC", "2 de 3 APIs com algum dia fora do limiar de disponibilidade (diário de 95% e longo de 99,5%)")
    perto = _linhas(csv_disponibilidade([(0.999, 0, 0), (0.9971, 0, 0), (0.998, 0, 0)]))
    atencao = regra_disponibilidade(perto, "2026-11", em_curso=True, **limiares)
    assert (atencao.situacao, atencao.motivo) == (
        "atencao", "3 APIs, nenhuma com dia fora do limiar de disponibilidade (diário de 95% e longo de 99,5%); 1 com "
        "a disponibilidade do mês abaixo de 99,75%")
    assert regra_disponibilidade(perto, "2026-10", em_curso=False, **limiares).situacao == "C"
    assert regra_disponibilidade(perto, "2026-11", em_curso=True, **{**limiares, "margem": 0}).situacao == "C"

    # 2.1 III: o status de sobrecarga de cada instituição; um dia acima de 0,5% pede atenção no mês em curso.
    nc = regra_sobrecarga(_linhas(csv_sobrecarga("Não Conforme", 4, 1)), "2026-11", em_curso=True)
    assert (nc.item, nc.situacao, nc.motivo) == (
        "2.1 III", "NC", "Não conforme na sobrecarga (HTTP 529); dias acima de 0,5% das chamadas: 4; acima de 5%: 1")
    duas = _linhas(csv_sobrecarga("Não Conforme", 4, 1) + "Instituição Fictícia 2,Casa Fictícia,10,0,0,0,Conforme\n")
    assert regra_sobrecarga(duas, "2026-11", em_curso=True).motivo.startswith(
        "Não conforme na sobrecarga (HTTP 529) em 1 de 2 instituições; dias acima de 0,5% das chamadas: 4;")
    leve = _linhas(csv_sobrecarga("Conforme", 2, 0))
    atencao = regra_sobrecarga(leve, "2026-11", em_curso=True)
    assert (atencao.situacao, atencao.motivo) == (
        "atencao", "Conforme na sobrecarga (HTTP 529), mas 2 dias passaram de 0,5% das chamadas")
    assert regra_sobrecarga(leve, "2026-10", em_curso=False).situacao == "C"
    conforme = regra_sobrecarga(_linhas(csv_sobrecarga("Conforme", 0, 0)), "2026-11", em_curso=True)
    assert (conforme.situacao, conforme.motivo) == (
        "C", "Nenhum dia com a sobrecarga (HTTP 529) acima de 0,5% das chamadas")


def test_ler_resiliencia_acha_as_tabelas_o_periodo_e_a_publicacao(tmp_path):
    safra = ler_resiliencia(visuais_csv(tmp_path / "corrente", corrente()), NOME_RESILIENCIA, margem=0.0025)
    # Os dias da aba vêm até o último com medida; a safra da aba Notas não conta.
    assert (safra.mes, safra.ate, safra.publicada_em, safra.visual.id) == (
        "2026-11", "2026-11-16", "2026-11-17", "tr_api")
    assert [(p.item, p.mes, p.situacao, p.base, p.ate) for p in safra.previas] == [
        ("2.1 I", "2026-11", "atencao", BASE_CORRENTE, "2026-11-16"),
        ("2.1 II", "2026-11", "atencao", BASE_CORRENTE, "2026-11-16"),
        ("2.1 III", "2026-11", "NC", BASE_CORRENTE, "2026-11-16")]
    assert "(diário de 95% e longo de 99,5%)" in safra.previas[1].motivo          # os limiares do CSV, arredondados

    fechada_lida = ler_resiliencia(visuais_csv(tmp_path / "fechada", fechada()), NOME_RESILIENCIA, margem=0.0025)
    assert (fechada_lida.mes, fechada_lida.ate) == ("2026-10", "2026-10-31")
    assert [(p.situacao, p.base) for p in fechada_lida.previas] == [("NC", BASE_FECHADA), ("C", BASE_FECHADA),
                                                                    ("C", BASE_FECHADA)]

    # Sem a tabela de um item, só ele fica sem prévia; sem a data de publicação, a base fica sem ela.
    parcial = ler_resiliencia(visuais_csv(tmp_path / "parcial", fechada(sem=("disp_api", "publicado"))),
                              NOME_RESILIENCIA, margem=0.0025)
    assert [(p.item, p.situacao) for p in parcial.previas] == [("2.1 I", "NC"), ("2.1 II", "sem"), ("2.1 III", "C")]
    assert parcial.previas[1].motivo == "A safra do painel não tem a tabela deste item"
    assert parcial.previas[0].base == f'painel "{NOME_RESILIENCIA}", safra fechada'
    with pytest.raises(ErroPainel, match="não tem as tabelas de tempo de resposta"):
        ler_resiliencia(visuais_csv(tmp_path / "sem_tabelas", fechada(sem=("tr_api", "disp_api", "sob_geral"))),
                        NOME_RESILIENCIA, margem=0.0025)
    with pytest.raises(ErroPainel, match="não têm os dias do mês"):
        ler_resiliencia(visuais_csv(tmp_path / "sem_dias", fechada(sem=("tr_dias", "disp_dias", "sob_dia"))),
                        NOME_RESILIENCIA, margem=0.0025)


def _previas_2_1(conn) -> dict[tuple[str, str], tuple[str, str]]:
    return {chave: (linha["situacao"], linha["motivo"]) for chave, linha in previas(conn).items()
            if chave[0] in ITENS_RESILIENCIA}


def _riscos_2_1(conn) -> dict[str, tuple[str, str, str]]:
    return {chave[0]: (linha["titulo"], linha["gravidade"], linha["marco"]) for chave, linha in riscos(conn).items()
            if chave[1] == "previa" and chave[0] in ITENS_RESILIENCIA}


def test_previa_do_2_1_pela_safra_corrente_e_conferencia_pela_fechada(conn, config, dados):
    painel(conn, dados, visuais(), nome=NOME)
    preventivo(conn, dados)
    resiliencia(conn, dados, fechada(), corrente())
    conversao(conn, dados, conversao_ficticia())
    rodar(conn, coletor(config, dados))

    # Novembro pela safra corrente; outubro, pela fechada, só no 2.1 I, que tem o veredito para conferir.
    assert {chave: situacao for chave, (situacao, _) in _previas_2_1(conn).items()} == {
        ("2.1 I", "2026-10"): "NC", ("2.1 I", "2026-11"): "atencao", ("2.1 II", "2026-11"): "atencao",
        ("2.1 III", "2026-11"): "NC"}
    linhas = previas(conn)
    sobrecarga = linhas[("2.1 III", "2026-11")]
    assert (sobrecarga["motivo"], sobrecarga["base"], sobrecarga["ate"]) == (
        "Não conforme na sobrecarga (HTTP 529); dias acima de 0,5% das chamadas: 3; acima de 5%: 1", BASE_CORRENTE,
        "2026-11-16")
    assert (linhas[("2.1 I", "2026-10")]["base"], linhas[("2.1 I", "2026-10")]["ate"]) == (BASE_FECHADA, "2026-10-31")
    leitura = conn.execute("SELECT * FROM veredito_leitura_painel WHERE indicador = 'resiliencia'").fetchone()
    assert (leitura["dashboard_id"], leitura["visual_id"], leitura["linhas"], leitura["inicio"], leitura["fim"],
            leitura["erro"]) == (RESILIENCIA, "tr_api", 6, "2026-10", "2026-11", None)
    # #57: as duas safras ficam no histórico mensal da tela Conformidade, com as APIs de cada uma
    meses = [tuple(linha) for linha in conn.execute(
        "SELECT mes, safra, ate, limiar_diario, limiar_longo, dashboard_id FROM resiliencia_mes ORDER BY mes")]
    assert meses == [("2026-10", "fechada", "2026-10-31", 0.95, 0.995, RESILIENCIA),
                     ("2026-11", "previa", "2026-11-16", 0.95, 0.995, RESILIENCIA)]
    api = conn.execute("SELECT * FROM resiliencia_api_mes WHERE mes = '2026-10' AND endpoint = ?",
                       ("/ficticia/v1/recurso-0",)).fetchone()
    assert (api["disponibilidade"], api["nc_disponibilidade"], api["tempo_resposta"], api["dias_fora_120"],
            api["nc_tempo"]) == (0.999, 0, 0.4, 1, 1)
    assert [tuple(linha) for linha in conn.execute(
        "SELECT mes, count(*) FROM resiliencia_api_mes GROUP BY mes ORDER BY mes")] == [("2026-10", 2), ("2026-11", 3)]

    info = detalhes(conn)
    assert (info["lacunas"], info["avisos"], metrica(conn, "portal_dados")["completude"]) == ([], [], 1.0)
    assert info["conferencia_previa"] == {"itens": ["2.1 I"], "conferidos": 1, "divergentes": 0}
    assert "A regra da prévia confere com o veredito em 1 de 1 mês fechado (2.1 I)" in info["observacoes"]
    assert (info["previa"]["nao_conformes"], info["previa"]["atencao"][:2]) == (["2.1 III", "2.6.2 II"],
                                                                              ["2.1 I", "2.1 II"])

    # A prévia não abre incidente; vira sinal de risco do item, com a conta da prévia.
    assert abertos(conn, "portal_dados") == []
    em_novembro = {"2.1 I": ("Em atenção em 11/2026", "atencao", "2026-11"),
                   "2.1 II": ("Em atenção em 11/2026", "atencao", "2026-11"),
                   "2.1 III": ("Pode fechar não conforme em 11/2026", "nc", "2026-11")}
    assert _riscos_2_1(conn) == em_novembro
    assert riscos(conn)[("2.1 III", "previa")]["descricao"] == f"11/2026: {sobrecarga['motivo']}"
    cartao = {item["codigo"]: item["previa"] for item in monitoramento_bacen(conn, T0)["itens"]}
    assert cartao["2.1 III"] == [{"situacao": "NC", "motivo": sobrecarga["motivo"], "base": BASE_CORRENTE,
                                  "ate": "2026-11-16"}]

    # A safra corrente falhou e os CSVs dela sumiram: novembro fica sem prévia, com o porquê, e os riscos ficam.
    shutil.rmtree(dados / "quicksight" / RESILIENCIA / "_safra_corrente")
    erro = "Falha no controle 'Referência': O controle 'Referência' não está na aba"
    resiliencia(conn, dados, fechada(), erro=erro)
    rodar(conn, coletor(config, dados), agora=T0.replace(day=18))
    assert _previas_2_1(conn)[("2.1 III", "2026-11")] == (
        "sem", f'A safra corrente do painel "{NOME_RESILIENCIA}" falhou na última exportação: {erro}')
    assert _riscos_2_1(conn) == em_novembro
    assert detalhes(conn)["avisos"] == [
        f'A safra corrente do painel "{NOME_RESILIENCIA}" falhou na exportação de 17/11: {erro}']

    # O valor mais novo é o publicado: o painel ainda não tem a prévia do mês, e os riscos de prévia se resolvem.
    resiliencia(conn, dados, fechada())
    rodar(conn, coletor(config, dados), agora=T0.replace(day=19))
    assert _previas_2_1(conn)[("2.1 I", "2026-11")] == (
        "sem", f'O painel "{NOME_RESILIENCIA}" ainda não publicou a prévia de 11/2026')
    assert (_riscos_2_1(conn), detalhes(conn)["avisos"]) == ({}, [])

    # Os outros porquês: a safra corrente do mesmo mês da fechada, a que não dá para ler e a nunca exportada.
    resiliencia(conn, dados, fechada(), fechada())
    rodar(conn, coletor(config, dados), agora=T0.replace(day=20))
    assert _previas_2_1(conn)[("2.1 II", "2026-11")][1] == (
        f'A safra corrente exportada do painel "{NOME_RESILIENCIA}" é de 10/2026; a de 11/2026 sai numa próxima '
        "exportação do dashboard")
    resiliencia(conn, dados, fechada(), corrente(sem=("tr_api", "disp_api", "sob_geral")))
    rodar(conn, coletor(config, dados), agora=T0.replace(day=21))
    assert _previas_2_1(conn)[("2.1 II", "2026-11")][1] == (
        f'A safra corrente do painel "{NOME_RESILIENCIA}" não deu para ler: o painel não tem as tabelas de tempo de '
        "resposta, disponibilidade e sobrecarga por API")
    conn.execute("DELETE FROM dashboard_safra_visual")
    conn.execute("DELETE FROM dashboard_safra")
    rodar(conn, coletor(config, dados), agora=T0.replace(day=22))
    assert _previas_2_1(conn)[("2.1 II", "2026-11")][1] == (
        f'A safra corrente do painel "{NOME_RESILIENCIA}" ainda não foi exportada: sai na próxima exportação do '
        "dashboard pelo QuickSight")
    assert detalhes(conn)["avisos"] == [
        f'A safra corrente do painel "{NOME_RESILIENCIA}" ainda não foi exportada: os itens 2.1 ficam sem a prévia '
        "do mês até a próxima exportação do dashboard"]

    # A safra fechada que diverge do veredito aparece nos avisos da conferência.
    resiliencia(conn, dados, fechada(tempo=[(0, 0)]), corrente())
    rodar(conn, coletor(config, dados), agora=T0.replace(day=23))
    assert detalhes(conn)["avisos"] == [
        "1 mês fechado diverge da regra da prévia: a prévia desses itens pode errar",
        "Item 2.1 I em 10/2026: conforme pela regra da prévia e não conforme no veredito"]


# --- #39: a prévia do 2.6.2 pela taxa de conversão semanal ------------------------

def _semana(dia: str, taxa: float, validas: float | None = 100, *, tolerancia: float | None = 0.61,
            diagnostico: float | None = 0.384, top3: float | None = 0.8) -> SemanaConversao:
    return SemanaConversao(dia, taxa, tolerancia, diagnostico, top3, validas)


def test_sextas_do_mes_e_ultima_sexta():
    assert [sextas_do_mes(mes) for mes in ("2026-09", "2026-10", "2026-11", "2027-02")] == [4, 5, 4, 4]
    assert [ultima_sexta(date(2026, 11, dia)).isoformat() for dia in (13, 14, 19, 20)] == [
        "2026-11-13", "2026-11-13", "2026-11-13", "2026-11-20"]


def test_regra_da_taxa_de_conversao():
    ponderada = "(ponderada pelas solicitações válidas)"
    outubro = [_semana(f"2026-10-{dia}", 0.7) for dia in sextas("2026-10")]
    assert regra_conversao("2.6.2 I", "2026-10", outubro, margem=0.02, base="b") == Previa(
        "2.6.2 I", "2026-10", "C", f"Taxa de conversão de 70% em 5 semanas do mês {ponderada}, acima da tolerância de "
        "61%", "b", "2026-10-30")
    # Uma semana abaixo não faz o mês fechado não conforme (a média ponderada fica acima).
    setembro = [_semana(f"2026-09-{dia}", taxa) for dia, taxa in zip(sextas("2026-09"), (0.7, 0.55, 0.7, 0.7))]
    previa = regra_conversao("2.6.2 III", "2026-09", setembro + outubro, margem=0.02)
    assert (previa.situacao, previa.motivo, previa.ate) == (
        "C", f"Taxa de conversão de 66,25% em 4 semanas do mês {ponderada}, acima da tolerância de 61%; 1 semana ficou "
        "abaixo dela", "2026-09-25")

    # No mês em curso, perto da tolerância ou com uma semana abaixo dela, atenção; o peso das válidas muda a conta.
    novembro = [_semana("2026-11-06", 0.56, 100), _semana("2026-11-13", 0.65, 300)]
    previa = regra_conversao("2.6.2 III", "2026-11", novembro, margem=0.02)
    assert (previa.situacao, previa.motivo) == (
        "atencao", f"Taxa de conversão de 62,75% em 2 de 4 semanas do mês {ponderada}, acima da tolerância de 61% por "
        "menos de 2 p.p.; 1 semana ficou abaixo dela")
    perto = [_semana("2026-11-06", 0.62), _semana("2026-11-13", 0.62)]
    assert regra_conversao("2.6.2 I", "2026-11", perto, margem=0.02).situacao == "atencao"
    assert regra_conversao("2.6.2 I", "2026-11", perto, margem=0.005).situacao == "C"
    sem_peso = [novembro[0], _semana("2026-11-13", 0.65, None)]
    assert regra_conversao("2.6.2 III", "2026-11", sem_peso, margem=0.02).motivo == (
        "Taxa de conversão de 60,5% em 2 de 4 semanas do mês (média simples, sem as solicitações válidas), abaixo da "
        "tolerância de 61%")

    # Abaixo da taxa de diagnóstico (60% do mínimo), o motivo lembra a avaliação do 3.2.3; sem os limiares no CSV,
    # vale a conta do manual pelo TOP 3.
    baixa = (f"Taxa de conversão de 32,5% em 2 de 4 semanas do mês {ponderada}, abaixo da tolerância de 61% e da "
             "taxa de diagnóstico de 38,4% (60% do mínimo), que pede a avaliação do item 3.2.3")
    for tolerancia, diagnostico in ((0.61, 0.384), (None, None)):
        semanas = [_semana(dia, taxa, tolerancia=tolerancia, diagnostico=diagnostico)
                   for dia, taxa in (("2026-11-06", 0.3), ("2026-11-13", 0.35))]
        assert regra_conversao("2.6.2 II", "2026-11", semanas, margem=0.02) == Previa(
            "2.6.2 II", "2026-11", "NC", baixa, None, "2026-11-13")
    sem_limiar = [_semana("2026-11-06", 0.7, tolerancia=None, top3=None)]
    assert (regra_conversao("2.6.2 I", "2026-11", sem_limiar, margem=0.02).motivo,
            regra_conversao("2.6.2 I", "2026-12", sem_limiar, margem=0.02).motivo) == (
        "O painel não trouxe a taxa de tolerância do mês", "Nenhuma semana do mês no painel")


def test_ler_conversao_acha_o_grafico_o_peso_e_a_publicacao(tmp_path):
    semanas = semanas_do_item({"2026-10": [0.7, 0.6], "2026-11": [0.5, None]})
    grafico = _csv("semana,TOP 3 (MAX),Tx. Tolerância (MAX),Tx. Diagnóstico (MAX),Tx. Conversão PCM (CUSTOM)",
                   [*(f"{dia} 00:00:00,0.8,0.61,0.384,{'' if taxa is None else taxa}" for dia, taxa, _ in semanas),
                    "semana inválida,0.8,0.61,0.384,0.5"])
    lista = [visual(tmp_path, "kpi", "Taxa de Conversão", _csv("Taxa de Tolerância", ["0.61"])),
             visual(tmp_path, "taxa", "Taxa de Conversão", grafico),
             visual(tmp_path, "validas", "Taxa de Conversão", csv_validas(semanas[1:])),
             visual(tmp_path, "publicado", "Taxa de Conversão", _csv("Dados Publicados Em:", ["2026-11-16 00:00:00"]))]
    lido = ler_conversao(lista)
    assert (lido.visual.id, lido.publicada_em, lido.nao_entendidas) == ("taxa", "2026-11-16", 1)
    # A semana sem a taxa fica de fora; a que não tem as válidas fica sem peso.
    assert [(s.semana, s.taxa, s.tolerancia, s.diagnostico, s.top3, s.validas) for s in lido.semanas] == [
        ("2026-10-02", 0.7, 0.61, 0.384, 0.8, None), ("2026-10-09", 0.6, 0.61, 0.384, 0.8, 100.0),
        ("2026-11-06", 0.5, 0.61, 0.384, 0.8, 100.0)]
    with pytest.raises(ErroPainel, match="não tem o gráfico semanal"):
        ler_conversao([lista[0], lista[2]])
    vazio = visual(tmp_path, "vazio", "Taxa de Conversão", csv_taxa_semanal([("2026-11-06", None, 100)]))
    with pytest.raises(ErroPainel, match="sem nenhuma semana"):
        ler_conversao([vazio])


def _previas_2_6_2(conn) -> dict[tuple[str, str], tuple[str, str]]:
    return {chave: (linha["situacao"], linha["motivo"]) for chave, linha in previas(conn).items()
            if chave[0] in ITENS_CONVERSAO}


def _riscos_2_6_2(conn) -> dict[str, tuple[str, str, str]]:
    return {chave[0]: (linha["titulo"], linha["gravidade"], linha["marco"]) for chave, linha in riscos(conn).items()
            if chave[1] == "previa" and chave[0] in ITENS_CONVERSAO}


def test_previa_do_2_6_2_pela_taxa_de_conversao_e_conferencia_com_o_veredito(conn, config, dados):
    vereditos = {**VEREDITO, "2.6.2 I": (None, None, "C", "C"), "2.6.2 II": (None, None, "NC", "NC"),
                 "2.6.2 III": (None, None, "C", "C")}
    painel(conn, dados, visuais(veredito=csv_veredito(vereditos)), nome=NOME)
    conversao(conn, dados, conversao_ficticia())
    rodar(conn, coletor(config, dados))

    # Novembro, em curso, é a prévia; setembro e outubro, completos e com o veredito, conferem a regra.
    assert {chave: situacao for chave, (situacao, _) in _previas_2_6_2(conn).items()} == {
        ("2.6.2 I", "2026-09"): "C", ("2.6.2 I", "2026-10"): "C", ("2.6.2 I", "2026-11"): "C",
        ("2.6.2 II", "2026-09"): "NC", ("2.6.2 II", "2026-10"): "NC", ("2.6.2 II", "2026-11"): "NC",
        ("2.6.2 III", "2026-09"): "C", ("2.6.2 III", "2026-10"): "C", ("2.6.2 III", "2026-11"): "atencao"}
    linhas = previas(conn)
    pagamentos = linhas[("2.6.2 II", "2026-11")]
    assert (pagamentos["motivo"], pagamentos["base"], pagamentos["ate"]) == (
        "Taxa de conversão de 32,5% em 2 de 4 semanas do mês (ponderada pelas solicitações válidas), abaixo da "
        "tolerância de 61% e da taxa de diagnóstico de 38,4% (60% do mínimo), que pede a avaliação do item 3.2.3",
        BASE_CONVERSAO, "2026-11-13")
    leitura = conn.execute("SELECT * FROM veredito_leitura_painel WHERE indicador = 'conversao'").fetchone()
    assert (leitura["dashboard_id"], leitura["visual_id"], leitura["linhas"], leitura["inicio"], leitura["fim"],
            leitura["exportado_em"], leitura["erro"]) == (CONVERSAO, "taxa", 9, "2026-09", "2026-11",
                                                          "2026-11-17T10:00:00Z", None)
    info = detalhes(conn)
    assert (info["avisos"], metrica(conn, "portal_dados")["completude"]) == ([], pytest.approx(3 / 5))
    assert info["conferencia_previa"] == {"itens": list(ITENS_CONVERSAO), "conferidos": 6, "divergentes": 0}
    assert ("A regra da prévia confere com o veredito em 6 de 6 meses fechados (2.6.2 I, 2.6.2 II, 2.6.2 III)"
            in info["observacoes"])

    # A prévia vira sinal de risco do item; o cartão mostra a conta, a base e até onde vão as semanas.
    em_novembro = {"2.6.2 II": ("Pode fechar não conforme em 11/2026", "nc", "2026-11"),
                   "2.6.2 III": ("Em atenção em 11/2026", "atencao", "2026-11")}
    assert _riscos_2_6_2(conn) == em_novembro
    cartao = {item["codigo"]: item["previa"] for item in monitoramento_bacen(conn, T0)["itens"]}
    assert cartao["2.6.2 II"] == [{"situacao": "NC", "motivo": pagamentos["motivo"], "base": BASE_CONVERSAO,
                                   "ate": "2026-11-13"}]

    # O item que a safra não trouxe fica sem prévia, com o porquê, e o risco dele fica como estava.
    conversao(conn, dados, {item: mapa for item, mapa in conversao_ficticia().items() if item != "2.6.2 II"})
    rodar(conn, coletor(config, dados), agora=T0.replace(day=18))
    assert _previas_2_6_2(conn)[("2.6.2 II", "2026-11")] == (
        "sem", f'O painel "{NOME_CONVERSAO}" não deu para ler: a safra corrente não tem este item no controle Item '
        "Monitorado")
    assert _riscos_2_6_2(conn) == em_novembro

    # A safra que falhou deixa os CSVs da anterior, com o aviso; sem eles, o indicador não é lido e os riscos ficam.
    conversao(conn, dados, conversao_ficticia())
    erro = "Falha no controle 'Item Monitorado', valor '2.6.2 II - Jornada Fictícia Dois': o valor não está na lista"
    conversao(conn, dados, erro=erro)
    rodar(conn, coletor(config, dados), agora=T0.replace(day=19))
    assert _previas_2_6_2(conn)[("2.6.2 II", "2026-11")][0] == "NC"
    assert detalhes(conn)["avisos"] == [
        f'A safra corrente do painel "{NOME_CONVERSAO}" falhou na exportação de 17/11: {erro}']
    shutil.rmtree(dados / "quicksight" / CONVERSAO / "_safra_corrente")
    rodar(conn, coletor(config, dados), agora=T0.replace(day=20))
    falhou = f"a safra corrente falhou na última exportação: {erro}"
    assert _previas_2_6_2(conn)[("2.6.2 I", "2026-11")] == (
        "sem", f'O painel "{NOME_CONVERSAO}" não foi lido: {falhou}')
    assert (f"Painel do QuickSight, taxa de conversão semanal do {NOME_CONVERSAO}: {falhou}"
            in detalhes(conn)["lacunas"])
    assert _riscos_2_6_2(conn) == em_novembro

    # Em dezembro, sem semana do mês: sem prévia, com até onde vão as semanas; exportado em 30/11, o painel atrasou.
    conversao(conn, dados, conversao_ficticia(), exportado="2026-11-30T10:00:00Z")
    rodar(conn, coletor(config, dados), agora=DEZEMBRO)
    dezembro = previas(conn)[("2.6.2 I", "2026-12")]
    assert tuple(dezembro)[2:6] == (
        "sem", f'O painel "{NOME_CONVERSAO}" ainda não tem semana de 12/2026: as semanas do item vão até a de '
        "13/11/2026", BASE_CONVERSAO, "2026-11-13")
    assert previas(conn)[("2.6.2 I", "2026-11")]["situacao"] == "C"   # novembro sem o veredito: segue na prévia
    assert detalhes(conn)["avisos"] == [
        f'O painel "{NOME_CONVERSAO}" está atrasado: na exportação de 30/11/2026, a taxa de conversão ia até a semana '
        "de 13/11/2026, e a de 20/11/2026 já devia ter saído"]

    # Nunca exportada com os itens: o indicador não é lido, e os itens ficam sem prévia com o porquê.
    conn.execute("DELETE FROM dashboard_safra_visual")
    conn.execute("DELETE FROM dashboard_safra")
    rodar(conn, coletor(config, dados), agora=DEZEMBRO)
    assert _previas_2_6_2(conn)[("2.6.2 III", "2026-12")][1] == (
        f'O painel "{NOME_CONVERSAO}" não foi lido: a safra corrente, com cada item do controle Item Monitorado, '
        "ainda não foi exportada: sai na próxima exportação do dashboard pelo QuickSight")


def test_parametros_da_resiliencia_sao_validados(config, dados):
    for errado in ({"dashboard_resiliencia": ""}, {"margem_disponibilidade": -0.01},
                   {"margem_disponibilidade": 0.5}, {"dashboard_conversao": ""}, {"margem_conversao": -0.01},
                   {"margem_conversao": 0.5}):
        with pytest.raises(ValidationError):
            coletor(config, dados, **errado)
    parametros = coletor(config, dados).parametros
    assert (parametros.dashboard_resiliencia, parametros.margem_disponibilidade) == (NOME_RESILIENCIA, 0.0025)
    assert (parametros.dashboard_conversao, parametros.margem_conversao) == (NOME_CONVERSAO, 0.02)


def test_dias_uteis_ate_conta_de_segunda_a_sexta_depois_de_hoje():
    sexta = datetime(2026, 11, 20).date()
    assert dias_uteis_ate(sexta, sexta) == 0
    assert dias_uteis_ate(sexta, sexta - timedelta(days=2)) == 0           # prazo passado
    assert dias_uteis_ate(sexta, sexta + timedelta(days=1)) == 0           # sábado
    assert dias_uteis_ate(sexta, sexta + timedelta(days=3)) == 1           # segunda
    assert dias_uteis_ate(sexta, sexta + timedelta(days=7)) == 5


def test_previa_vira_sinal_com_as_referencias_dos_chamados_abertos_e_dos_dias_da_pcm(conn, config, dados):
    _painel_da_previa(conn, dados)
    preventivo(conn, dados, [*chamados_ficticios(), linha_chamado(40, "fora", "2026-11-05", tipo=FVP)])
    reportes(conn, "d1", ["2026-11-03", "2026-11-04"], 90.0)         # a PCM abaixo da meta de 95% em dois dias
    vencido, a_vencer, longe = (para_iso(T0 + timedelta(days=n)) for n in (-3, 2, 10))
    chamado(conn, 201, CATEGORIA_FVP, prazo_em=vencido)             # FVP, aberto, vencido: entra
    chamado(conn, 202, CATEGORIA_FVP, prazo_em=a_vencer)            # vence em 2 dias úteis: entra
    chamado(conn, 203, CATEGORIA_FVP, prazo_em=longe)               # longe do prazo: fora
    chamado(conn, 204, CATEGORIA_FVP, status="Encerrado", prazo_em=vencido)
    chamado(conn, 205, CATEGORIA_FVP, visivel=0, prazo_em=vencido)
    chamado(conn, 206, ("Incidentes", "Outra coisa"), prazo_em=vencido)   # fora do recorte do FVP, dentro do 2.3
    chamado(conn, 207, CATEGORIA_FVP)                                # sem prazo: fora
    rodar(conn, coletor(config, dados))

    previa = {item: linha for (item, condicao), linha in riscos(conn).items() if condicao == "previa"}
    assert sorted(previa, key=ordem_item) == ["2.2 II", "2.3", "2.4", "2.6.1"]
    fvp = previa["2.2 II"]
    assert (fvp["titulo"], fvp["gravidade"], fvp["marco"]) == ("Pode fechar não conforme em 11/2026", "nc", "2026-11")
    assert fvp["descricao"].startswith("11/2026: 1 de ") and "fora do SLA" in fvp["descricao"]
    assert json.loads(fvp["referencias"]) == ["chamado:201", "chamado:202"]
    assert json.loads(previa["2.3"]["referencias"]) == ["chamado:201", "chamado:202", "chamado:206"]
    reporte = previa["2.4"]
    assert (reporte["titulo"], reporte["gravidade"]) == ("Pode fechar não conforme em 11/2026", "nc")
    assert json.loads(reporte["referencias"]) == ["pcm:d1/2026-11-03", "pcm:d1/2026-11-04"]
    assert json.loads(previa["2.6.1"]["referencias"]) == []        # o Jornada UX não tem chamado no banco
    # O veredito de 10/2026 (2.2 II e 2.4) segue como risco próprio, sem referência: liga os problemas do item.
    assert sorted(item for (item, condicao) in riscos(conn) if condicao == "veredito") == ["2.2 II", "2.4"]

    # Com o painel de chamados fora do ar (aqui, um nome que não existe), o risco de prévia dos itens dele fica como
    # está e não é resolvido por um erro passageiro.
    antes = {item: (linha["titulo"], linha["referencias"], linha["aberto_em"]) for item, linha in previa.items()}
    rodar(conn, coletor(config, dados, dashboard_previa="Painel Que Não Existe"), agora=T0 + timedelta(hours=1))
    depois = {item: (linha["titulo"], linha["referencias"], linha["aberto_em"])
              for (item, condicao), linha in riscos(conn).items() if condicao == "previa"}
    assert depois == antes


def test_iqd_abaixo_da_meta_depois_do_ultimo_veredito_e_sinal_de_previa_do_2_5(conn, config, dados):
    _painel_da_previa(conn, dados)
    conn.executemany(
        "INSERT INTO iqd_mensal (mes, instituicao, conglomerado, iqd, conforme, posicao, instituicoes, lido_em) "
        "VALUES (?, 'INSTITUIÇÃO FICTÍCIA', ?, ?, ?, 1, 5, 'x')",
        [("2026-10", CONGLOMERADO, 90.0, 0),        # o mês do último veredito não conta
         ("2026-11", CONGLOMERADO, 93.5, 0)])
    conn.commit()
    rodar(conn, coletor(config, dados))
    # Com o IQD do mês publicado, a prévia do 2.5 vem dele (#38) e o sinal não repete o componente do IQD.
    sinal = riscos(conn)[("2.5", "previa")]
    assert (sinal["titulo"], sinal["gravidade"], sinal["marco"]) == ("Pode fechar não conforme em 11/2026", "nc",
                                                                     "2026-11")
    assert sinal["descricao"] == ("11/2026: IQD da instituição do conglomerado em 11/2026: 93,5%, não conforme; "
                                  "nenhum ticket do MQD aberto no mês (a aba de tickets do painel do MQD ainda não "
                                  "foi lida)")
    assert json.loads(sinal["referencias"]) == ["iqd:2026-11"]

    # O IQD volta à meta: a lista sem o sinal resolve o risco.
    conn.execute("UPDATE iqd_mensal SET conforme = 1 WHERE mes = '2026-11'")
    conn.commit()
    rodar(conn, coletor(config, dados), agora=T0 + timedelta(hours=1))
    assert ("2.5", "previa") not in riscos(conn) and ("2.5", "previa") in riscos(conn, "resolvido")


def test_sinal_unico_por_item_junta_a_previa_e_o_iqd_pela_pior_gravidade_e_o_mes_mais_antigo(conn, config, dados):
    _painel_da_previa(conn, dados)
    rodar(conn, coletor(config, dados))
    coletor_veredito = coletor(config, dados)

    def componentes(previas: list[tuple[str, str]], iqd: list[str]) -> SinalRisco:
        conn.execute("DELETE FROM previa_item WHERE item = '2.5'")
        conn.execute("DELETE FROM iqd_mensal")
        conn.executemany("INSERT INTO previa_item (item, mes, situacao, motivo, calculado_em) VALUES ('2.5', ?, ?, "
                         "?, 'x')", [(mes, situacao, f"conta de {mes}") for mes, situacao in previas])
        conn.executemany("INSERT INTO iqd_mensal (mes, instituicao, conglomerado, iqd, conforme, posicao, instituicoes, "
                         "lido_em) VALUES (?, 'I', ?, 90, 0, 1, 5, 'x')", [(mes, CONGLOMERADO) for mes in iqd])
        sinais = [s for s in coletor_veredito._sinais_previa(conn, "2026-10", T0) if s.item == "2.5"]
        assert len(sinais) == 1                                      # um sinal por (item, condição)
        return sinais[0]

    # O mês cuja prévia já vem do IQD publicado (#38) não repete o componente do IQD: fica só a referência.
    empate = componentes([("2026-11", "NC")], ["2026-11"])
    assert (empate.titulo, empate.gravidade, empate.marco) == ("Pode fechar não conforme em 11/2026", "nc", "2026-11")
    assert empate.referencias == ("iqd:2026-11",)
    assert empate.descricao == "11/2026: conta de 2026-11"
    # A pior gravidade vence mesmo num mês mais novo; a atenção mais antiga não ganha da NC.
    pior = componentes([("2026-11", "atencao"), ("2026-12", "NC")], [])
    assert (pior.titulo, pior.gravidade, pior.marco) == ("Pode fechar não conforme em 12/2026", "nc", "2026-12")
    assert pior.descricao.splitlines() == ["11/2026: conta de 2026-11", "12/2026: conta de 2026-12"]
    # No empate de gravidade, o mês mais antigo; a descrição junta todos os meses, em ordem.
    antigo = componentes([("2026-12", "NC")], ["2026-11"])
    assert (antigo.titulo, antigo.marco, antigo.referencias) == ("IQD abaixo da meta em 11/2026", "2026-11",
                                                                 ("iqd:2026-11",))
    assert len(antigo.descricao.splitlines()) == 2
    # Só atenção: a gravidade do risco é atenção.
    so_atencao = componentes([("2026-11", "atencao")], [])
    assert (so_atencao.titulo, so_atencao.gravidade) == ("Em atenção em 11/2026", "atencao")


def test_migracao_0024_refaz_o_estado_da_leitura_com_a_previa(tmp_path, monkeypatch):
    from sentinela import banco

    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0024"])
    conexao = banco.criar_banco(tmp_path / "antes.db")
    conexao.execute("INSERT INTO veredito_leitura_painel (indicador, linhas, erro, lido_em) "
                    "VALUES ('veredito', 3, NULL, 'x')")
    conexao.commit()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: todas)
    assert "0024_previa_manual" in banco.migrar(conexao)
    assert tuple(conexao.execute("SELECT indicador, linhas, lido_em FROM veredito_leitura_painel").fetchone()) == (
        "veredito", 3, "x")
    conexao.execute("INSERT INTO veredito_leitura_painel (indicador, lido_em) VALUES ('previa', 'x')")
    with pytest.raises(sqlite3.IntegrityError):
        conexao.execute("INSERT INTO veredito_leitura_painel (indicador, lido_em) VALUES ('outro', 'x')")
    with pytest.raises(sqlite3.IntegrityError):
        conexao.execute("INSERT INTO previa_item (item, mes, situacao, motivo, calculado_em) "
                        "VALUES ('2.3', '2026-11', 'talvez', 'x', 'x')")
    conexao.close()


def test_migracao_0033_guarda_a_variante_da_safra_e_o_indicador_da_conversao(tmp_path, monkeypatch):
    from sentinela import banco

    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0033"])
    conexao = banco.criar_banco(tmp_path / "antes.db")
    conexao.execute("INSERT INTO dashboard (id, nome, url, pasta, visivel, visto_em) "
                    "VALUES ('d', 'D', 'u', 'p', 1, 'x')")
    conexao.execute("INSERT INTO dashboard_safra_visual (dashboard_id, id, aba, aba_ordem, ordem, nome, situacao) "
                    "VALUES ('d', 'v', 'A', 0, 0, 'V', 'exportado')")
    conexao.execute("INSERT INTO veredito_leitura_painel (indicador, lido_em) VALUES ('resiliencia', 'x')")
    conexao.commit()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: todas)
    assert "0033_taxa_de_conversao" in banco.migrar(conexao)
    assert tuple(conexao.execute("SELECT dashboard_id, variante, id, situacao FROM dashboard_safra_visual")
                 .fetchone()) == ("d", "", "v", "exportado")
    # O mesmo visual em outra variante é outra linha; o indicador da conversão passa a valer.
    conexao.execute("INSERT INTO dashboard_safra_visual (dashboard_id, variante, id, aba, aba_ordem, ordem, nome, "
                    "situacao) VALUES ('d', '2.6.2 II', 'v', 'A', 0, 0, 'V', 'exportado')")
    conexao.execute("INSERT INTO veredito_leitura_painel (indicador, lido_em) VALUES ('conversao', 'x')")
    with pytest.raises(sqlite3.IntegrityError):
        conexao.execute("INSERT INTO dashboard_safra_visual (dashboard_id, variante, id, aba, aba_ordem, ordem, nome, "
                        "situacao) VALUES ('d', '2.6.2 II', 'v', 'A', 0, 0, 'V', 'exportado')")
    conexao.close()


# --- #37: prévia do 2.2 I, III e IV pelo diretório --------------------------------

NOME_DESCONFORMIDADES = "Área de gestão de desconformidades 2.0"
DESCONFORMIDADES = "00000000-0000-4000-8000-0000000000de"
SERVIDOR = "https://api.ficticia.example"
BASE_DIRETORIO = f'diretório de participantes de 17/11 e painel "{NOME_DESCONFORMIDADES}" até 16/11'
# marca -> (família, caminho depois de /open-banking, versão); a MARCA A tem um prefixo antes de /open-banking.
ENDPOINTS = {
    "MARCA A": [("consents", "/consents/v3/consents", "3.3.0"), ("resources", "/resources/v3/resources", "3.0.0"),
                ("customers-personal", "/customers/v2/personal/identifications", "2.1.0")],
    "Marca B": [("consents", "/consents/v3/consents", "3.2.0"), ("resources", "/resources/v3/resources", "3.0.0"),
                ("customers-business", "/customers/v2/business/identifications", "2.1.0")],
}
# (item, marca, endpoint, versão, Diretório, produção) no último dia da tabela diária do painel
VERSOES_DO_PAINEL = [
    ("2.2 I", "MARCA A", "/consents/v3/consents", "3.2.0", "C", "C"),      # o diretório já tem a 3.3.0
    ("2.2 I", "MARCA A", "/resources/v3/resources", "3.0.0", "C", "C"),
    ("2.2 I", "MARCA B", "/consents/v3/consents", "3.2.0", "NC", "C"),     # fora do Diretório e já nele
    ("2.2 I", "MARCA B", "/resources/v3/resources", "3.0.0", "C", "NC"),   # fora de produção
    ("2.2 IV", "MARCA A", "/accounts/v1/accounts", "1.0.0", "C", "C"),
]


def _url(marca: str, caminho: str) -> str:
    prefixo = "/marca-a" if marca == "MARCA A" else ""
    return f"{SERVIDOR}{prefixo}/open-banking{caminho}"


def diretorio_ficticio(conn, coletado: str = "2026-11-17T10:00:00Z", *, papeis: tuple[str, ...] = ("DADOS",)) -> None:
    """Uma organização do Dream Bank com as duas marcas de ENDPOINTS e a coleta real do diretório."""
    conn.execute("INSERT INTO participante (id, nome, papeis, eh_dream_bank, listado, hash, criado_em, atualizado_em) "
                 "VALUES ('org-ficticia', 'ORGANIZAÇÃO FICTÍCIA', ?, 1, 1, 'h', 'x', 'x')", (json.dumps(papeis),))
    for numero, (marca, endpoints) in enumerate(ENDPOINTS.items(), start=1):
        conn.execute("INSERT INTO marca (id, participante_id, nome, eh_dream_bank, listada, atualizado_em) "
                     "VALUES (?, 'org-ficticia', ?, 1, 1, 'x')", (f"marca-{numero}", marca))
        for familia, caminho, versao in endpoints:
            endpoint(conn, marca, familia, caminho, versao)
    conn.execute("INSERT INTO coleta (fonte_id, iniciada_em, finalizada_em, status, exemplo) "
                 "VALUES ('diretorio', ?, ?, 'sucesso', 0)", (coletado, coletado))
    conn.commit()


def endpoint(conn, marca: str, familia: str, caminho: str, versao: str) -> None:
    (marca_id,) = conn.execute("SELECT id FROM marca WHERE nome = ?", (marca,)).fetchone()
    conn.execute("INSERT INTO marca_endpoint (marca_id, api_resource_id, familia_api, versao, url) "
                 "VALUES (?, ?, ?, ?, ?)", (marca_id, f"{marca_id}{caminho}", familia, versao, _url(marca, caminho)))
    conn.commit()


def versoes_do_painel(conn, dia: str = "2026-11-16", versoes: list[tuple] | None = None) -> None:
    """O que a fonte desconformidades grava da tabela diária, com o painel na lista do QuickSight."""
    conn.execute("INSERT OR IGNORE INTO dashboard (id, nome, url, pasta, visivel, visto_em) "
                 "VALUES (?, ?, 'u', 'p', 1, 'x')", (DESCONFORMIDADES, NOME_DESCONFORMIDADES))
    conn.executemany(
        "INSERT INTO desconformidade_versao (item, marca, endpoint, versao, prevista, diretorio, producao, dia, "
        "dashboard_id, lido_em) VALUES (?, ?, ?, ?, '2026-10-01', ?, ?, ?, ?, 'x')",
        [(*versao, dia, DESCONFORMIDADES) for versao in (VERSOES_DO_PAINEL if versoes is None else versoes)])
    conn.commit()


def certificacao(conn, marco: str, data: str, situacao: str, situacao_marco: str) -> None:
    conn.execute(
        "INSERT INTO certificacao (visual_id, aba, frente, tipo, certificacao, marco, marco_data, situacao, "
        "situacao_marco, linhas, linhas_pendentes, lido_em) VALUES ('v', 'Aba Fictícia', 'API de Contas Fictícia', "
        "'execucao', 'v2.4.0', ?, ?, ?, ?, 1, 0, 'x')", (marco, data, situacao, situacao_marco))
    conn.commit()


def _diretorio(**marcas: list[tuple[str, str, str]]) -> Diretorio:
    """O diretório da regra: marcas com (família, caminho, versão), todas com o papel DADOS."""
    retorno = Diretorio("2026-11-17", {})
    for nome, endpoints in marcas.items():
        marca = MarcaDiretorio(nome.replace("_", " "), ("DADOS",))
        for familia, caminho, versao in endpoints:
            marca.familias.add(familia)
            marca.endpoints.setdefault(caminho, set()).add(versao)
        retorno.marcas[nome.replace("_", " ").casefold()] = marca
    return retorno


def test_caminho_do_endpoint_e_versao_numerica():
    assert caminho_do_endpoint(f"{SERVIDOR}/open-banking/accounts/v2/accounts") == "/accounts/v2/accounts"
    assert caminho_do_endpoint(f"{SERVIDOR}/marca-a/open-banking/consents/v3/consents/") == "/consents/v3/consents"
    assert caminho_do_endpoint(f"{SERVIDOR}/outra/v1/coisa") == "/outra/v1/coisa"
    assert caminho_do_endpoint(None) == ""
    assert _versao_numerica("10.0.0") > _versao_numerica("9.1.0") > _versao_numerica("9.0.1-rc.2")
    assert _versao_numerica("2.1.0-beta.1") == (2, 1, 0)


def test_regra_das_versoes_exigidas_pelo_diretorio_e_pelos_marcos():
    versoes = [VersaoPainel("MARCA A", f"/api{n}/v1/x", "1.0.0", "C", "C") for n in range(5)]
    diretorio = _diretorio(MARCA_A=[("api", f"/api{n}/v1/x", "1.0.0" if n else "1.10.0") for n in range(5)])
    conforme = regra_versoes("2026-11", versoes, diretorio, [], dia_painel="2026-11-16", hoje="2026-11-17", base="b")
    assert (conforme.item, conforme.situacao, conforme.base, conforme.ate) == ("2.2 I", "C", "b", "2026-11-17")
    assert conforme.motivo == (
        "Diretório de 17/11: 5 versões exigidas até 16/11, nenhuma fora dele (1 numa versão mais nova). A produção e "
        "as versões com prazo em 11/2026 ficam para o painel do mês")

    # Fora do diretório: a versão sem nenhuma igual ou mais nova do mesmo endpoint; os exemplos param em três.
    vazio = _diretorio(MARCA_A=[("api", "/api0/v1/x", "0.9.0")])
    fora = regra_versoes("2026-11", versoes, vazio, [], dia_painel="2026-11-16", hoje="2026-11-17", base="b")
    assert fora.situacao == "NC"
    assert fora.motivo.startswith(
        "Diretório de 17/11: 5 de 5 versões exigidas até 16/11 fora dele (/api0/v1/x 1.0.0 da marca MARCA A; "
        "/api1/v1/x 1.0.0 da marca MARCA A; /api2/v1/x 1.0.0 da marca MARCA A e mais 2). A produção")

    # O marco que já passou não conforme é NC; o marco mais adiante no mês, não conforme hoje, pede atenção.
    marcos = [MarcoCertificacao("Certificação Fictícia · M.50", "2026-11-10", "conforme", "nao_conforme"),
              MarcoCertificacao("Certificação Fictícia · M.100", "2026-11-28", "nao_conforme", "nao_conforme"),
              MarcoCertificacao("Certificação Fictícia · A2", "2026-12-05", "nao_conforme", "nao_conforme")]
    reprovado = regra_versoes("2026-11", versoes, diretorio, marcos, dia_painel="2026-11-16", hoje="2026-11-17",
                              base="b")
    assert reprovado.situacao == "NC"
    assert reprovado.motivo == (
        "Diretório de 17/11: 5 versões exigidas até 16/11, nenhuma fora dele (1 numa versão mais nova); marco de "
        "certificação não conforme: Certificação Fictícia · M.50 em 10/11; atenção: Certificação Fictícia · M.100 não "
        "conforme hoje, com o marco em 28/11. A produção e as versões com prazo em 11/2026 ficam para o painel do mês")
    adiante = regra_versoes("2026-11", versoes, diretorio, marcos[1:], dia_painel="2026-11-16", hoje="2026-11-17",
                            base="b")
    assert adiante.situacao == "atencao"

    # A versão que o painel viu fora do Diretório e que já está nele, e a fora de produção, pedem atenção.
    vistas = [replace(versoes[1], diretorio="NC"), replace(versoes[2], producao="NC"),
              replace(versoes[3], producao="NC")]
    atencao = regra_versoes("2026-11", vistas, diretorio, [], dia_painel="2026-11-16", hoje="2026-11-17", base="b")
    assert (atencao.situacao, atencao.motivo) == ("atencao", (
        "Diretório de 17/11: 3 versões exigidas até 16/11, nenhuma fora dele; atenção: 1 versão estava fora do "
        "Diretório em 16/11 e já está nele: os dias até a correção contam no mês; 2 versões estavam fora de produção "
        "em 16/11, e o Sentinela não confere a produção. A produção e as versões com prazo em 11/2026 ficam para o "
        "painel do mês"))
    # O mês fechado vai até o fim dele.
    assert regra_versoes("2026-10", versoes, diretorio, [], dia_painel="2026-10-31", hoje="2026-11-17",
                         base="b").ate == "2026-10-31"


def test_regra_da_retirada_e_das_modalidades_pelo_diretorio():
    retirar = [VersaoPainel("MARCA A", "/api/v1/x", "1.0.0", "C", "C"),
               VersaoPainel("MARCA A", "/api/v1/y", "1.0.0", "NC", "NC")]
    diretorio = _diretorio(MARCA_A=[("consents", "/api/v2/x", "2.0.0"), ("resources", "/api/v1/x", "1.1.0"),
                                    ("customers-business", "/c/v1/c", "1.0.0")])
    retirada = regra_retirada("2026-11", retirar, diretorio, dia_painel="2026-11-16", base="b")
    assert (retirada.item, retirada.situacao, retirada.motivo) == ("2.2 IV", "atencao", (
        "Diretório de 17/11: 2 versões a retirar até 16/11, nenhuma nele; atenção: 1 versão seguia no Diretório em "
        "16/11 e já saiu: os dias até a saída contam no mês; 1 versão seguia em produção em 16/11, e o Sentinela não "
        "confere a produção. A produção e as retiradas com prazo em 11/2026 ficam para o painel do mês"))
    # Só a versão exata conta: a 1.1.0 no diretório não segura a 1.0.0.
    diretorio.marcas["marca a"].endpoints["/api/v1/x"].add("1.0.0")
    ainda = regra_retirada("2026-11", retirar[:1], diretorio, dia_painel="2026-11-16", base="b")
    assert (ainda.situacao, ainda.motivo.split(". ")[0]) == (
        "NC", "Diretório de 17/11: 1 de 1 versão a retirar até 16/11 ainda nele (/api/v1/x 1.0.0 da marca MARCA A)")

    modalidades = regra_modalidades("2026-11", diretorio, ("2026-10", "C"), base="b")
    assert (modalidades.item, modalidades.situacao, modalidades.motivo) == ("2.2 III", "C", (
        "Diretório de 17/11: 1 marca, com as APIs obrigatórias do papel DADOS. As outras verificações do painel "
        "(flags e ParentOrganisationReference) ficam para o painel do mês"))
    # O último mês do painel não conforme pede atenção; a família que falta é NC.
    assert regra_modalidades("2026-11", diretorio, ("2026-10", "NC"), base="b").situacao == "atencao"
    diretorio.marcas["marca a"].familias.discard("customers-business")
    diretorio.marcas["marca b"] = MarcaDiretorio("MARCA B", ("DADOS", "CONTA"), {"consents", "resources",
                                                                                 "customers-personal"})
    falta = regra_modalidades("2026-11", diretorio, None, base="b")
    assert (falta.situacao, falta.motivo.split(". ")[0]) == ("NC", (
        "Diretório de 17/11: 2 faltas de APIs obrigatórias em 2 marcas (MARCA A no papel DADOS, sem customers-business "
        "ou customers-personal; MARCA B no papel CONTA, sem payments-consents, payments-pix, "
        "payments-pix-recurring-payments, payments-recurring-consents, enrollments)"))
    # Marca sem papel com APIs obrigatórias: não há o que conferir.
    so_pagto = Diretorio("2026-11-17", {"marca c": MarcaDiretorio("MARCA C", ("PAGTO",))})
    assert regra_modalidades("2026-11", so_pagto, None, base="b").situacao == "sem"


def test_previa_do_mes_que_o_painel_de_desconformidades_ja_publicou():
    motivos = [{"dimensao": "Diretório", "situacao": "NC", "texto": "2 versões fora do prazo"},
               {"dimensao": "Produção", "situacao": "C", "texto": "nenhuma"}]
    nao_conforme = previa_do_painel("2.2 I", "2026-11", "NC", motivos, base="painel")
    assert (nao_conforme.situacao, nao_conforme.motivo, nao_conforme.ate) == (
        "NC", "Painel de desconformidades de 11/2026: Diretório: 2 versões fora do prazo", "2026-11-30")
    assert previa_do_painel("2.2 IV", "2026-11", "C", motivos, base="painel").motivo == (
        "Painel de desconformidades de 11/2026: conforme em Diretório, Produção")
    assert previa_do_painel("2.2 IV", "2026-11", "C", [], base="painel").motivo == (
        "Painel de desconformidades de 11/2026")


def _previas_2_2(conn) -> dict[tuple[str, str], tuple[str, str]]:
    return {chave: (linha["situacao"], linha["motivo"]) for chave, linha in previas(conn).items()
            if chave[0] in ITENS_DIRETORIO}


def _riscos_2_2(conn) -> dict[str, tuple[str, str, str]]:
    return {chave[0]: (linha["titulo"], linha["gravidade"], linha["marco"]) for chave, linha in riscos(conn).items()
            if chave[1] == "previa" and chave[0] in ITENS_DIRETORIO}


def test_previa_do_2_2_pelo_diretorio_pela_tabela_diaria_e_pelos_marcos(conn, config, dados):
    painel(conn, dados, visuais(), nome=NOME)
    diretorio_ficticio(conn)
    versoes_do_painel(conn)
    certificacao(conn, "M.50", "2026-11-10", "conforme", "conforme")
    certificacao(conn, "M.100", "2026-11-28", "nao_conforme", "nao_conforme")
    rodar(conn, coletor(config, dados))

    situacoes = _previas_2_2(conn)
    assert {chave: situacao for chave, (situacao, _) in situacoes.items()} == {
        ("2.2 I", "2026-11"): "atencao", ("2.2 III", "2026-11"): "C", ("2.2 IV", "2026-11"): "C"}
    versoes = previas(conn)[("2.2 I", "2026-11")]
    assert (versoes["motivo"], versoes["base"], versoes["ate"]) == (
        "Diretório de 17/11: 4 versões exigidas até 16/11, nenhuma fora dele (1 numa versão mais nova); 1 marco de "
        "certificação no mês, sem nenhum não conforme; atenção: 1 versão estava fora do Diretório em 16/11 e já está "
        "nele: os dias até a correção contam no mês; 1 versão estava fora de produção em 16/11, e o Sentinela não "
        "confere a produção; API de Contas Fictícia v2.4.0 · M.100 não conforme hoje, com o marco em 28/11. A "
        "produção e as versões com prazo em 11/2026 ficam para o painel do mês", BASE_DIRETORIO, "2026-11-17")
    assert situacoes[("2.2 III", "2026-11")][1].startswith(
        "Diretório de 17/11: 2 marcas, todas com as APIs obrigatórias do papel DADOS.")
    assert previas(conn)[("2.2 III", "2026-11")]["base"] == "diretório de participantes de 17/11"
    assert situacoes[("2.2 IV", "2026-11")][1].startswith("Diretório de 17/11: 1 versão a retirar até 16/11, nenhuma")
    assert _riscos_2_2(conn) == {"2.2 I": ("Em atenção em 11/2026", "atencao", "2026-11")}
    assert detalhes(conn)["previa"]["atencao"] == ["2.2 I"]

    # A versão some do diretório, a antiga volta a ele, a família falta e o marco que passou reprovou: tudo NC.
    conn.execute("DELETE FROM marca_endpoint WHERE versao = '3.2.0'")
    endpoint(conn, "MARCA A", "accounts", "/accounts/v1/accounts", "1.0.0")
    conn.execute("UPDATE certificacao SET situacao_marco = 'nao_conforme' WHERE marco = 'M.50'")
    conn.commit()
    rodar(conn, coletor(config, dados), agora=T0.replace(day=18))
    situacoes = _previas_2_2(conn)
    assert {chave: situacao for chave, (situacao, _) in situacoes.items()} == {
        ("2.2 I", "2026-11"): "NC", ("2.2 III", "2026-11"): "NC", ("2.2 IV", "2026-11"): "NC"}
    assert situacoes[("2.2 I", "2026-11")][1].startswith(
        "Diretório de 17/11: 1 de 4 versões exigidas até 16/11 fora dele (/consents/v3/consents 3.2.0 da marca MARCA "
        "B); marco de certificação não conforme: API de Contas Fictícia v2.4.0 · M.50 em 10/11; atenção: ")
    assert situacoes[("2.2 III", "2026-11")][1].startswith(
        "Diretório de 17/11: 1 falta de APIs obrigatórias em 2 marcas (Marca B no papel DADOS, sem consents).")
    assert situacoes[("2.2 IV", "2026-11")][1].startswith(
        "Diretório de 17/11: 1 de 1 versão a retirar até 16/11 ainda nele (/accounts/v1/accounts 1.0.0 da marca "
        "MARCA A).")
    em_novembro = {item: ("Pode fechar não conforme em 11/2026", "nc", "2026-11") for item in ITENS_DIRETORIO}
    assert _riscos_2_2(conn) == em_novembro

    # Sem o diretório, os três ficam sem prévia e os riscos ficam; sem a tabela diária, só o item dela.
    conn.execute("DELETE FROM coleta WHERE fonte_id = 'diretorio'")
    conn.commit()
    rodar(conn, coletor(config, dados), agora=T0.replace(day=19))
    assert _previas_2_2(conn) == {(item, "2026-11"): ("sem", SEM_DIRETORIO) for item in ITENS_DIRETORIO}
    assert _riscos_2_2(conn) == em_novembro
    conn.execute("INSERT INTO coleta (fonte_id, iniciada_em, finalizada_em, status, exemplo) "
                 "VALUES ('diretorio', 'x', '2026-11-17T10:00:00Z', 'sucesso', 0)")
    conn.execute("DELETE FROM desconformidade_versao WHERE item = '2.2 IV'")
    conn.execute("INSERT INTO marca_endpoint (marca_id, api_resource_id, familia_api, versao, url) VALUES "
                 "('marca-2', 'r', 'consents', '3.2.0', ?)", (_url("Marca B", "/consents/v3/consents"),))
    conn.commit()
    rodar(conn, coletor(config, dados), agora=T0.replace(day=20))
    assert _previas_2_2(conn)[("2.2 IV", "2026-11")] == ("sem", SEM_TABELA_DIARIA)
    assert _riscos_2_2(conn) == {"2.2 I": em_novembro["2.2 I"], "2.2 IV": em_novembro["2.2 IV"]}   # o III regularizou

    # Em dezembro, novembro sem o veredito vale como o painel o publicou; dezembro, pelo diretório, que é de antes.
    conn.executemany(
        "INSERT INTO desconformidade_mensal (item, mes, situacao, motivos, aba, dashboard_id, lido_em) "
        "VALUES (?, '2026-11', ?, ?, '2.2.I', ?, 'x')",
        [("2.2 I", "C", json.dumps([{"dimensao": "Diretório", "situacao": "C", "texto": "ok"}]), DESCONFORMIDADES),
         ("2.2 III", "NC", json.dumps([{"dimensao": "Modalidades", "situacao": "NC", "texto": "flag fictícia"}]),
          DESCONFORMIDADES)])
    conn.commit()
    rodar(conn, coletor(config, dados), agora=DEZEMBRO)
    linhas = previas(conn)
    assert (linhas[("2.2 I", "2026-11")]["situacao"], linhas[("2.2 I", "2026-11")]["base"]) == (
        "C", f'painel "{NOME_DESCONFORMIDADES}"')
    assert (linhas[("2.2 III", "2026-11")]["situacao"], linhas[("2.2 III", "2026-11")]["motivo"]) == (
        "NC", "Painel de desconformidades de 11/2026: Modalidades: flag fictícia")
    assert linhas[("2.2 IV", "2026-11")]["situacao"] == "sem"                        # sem a tabela diária
    assert linhas[("2.2 I", "2026-12")]["motivo"] == "O diretório foi coletado em 17/11/2026, antes do mês"


def test_migracao_0034_guarda_as_versoes_do_ultimo_dia(tmp_path, monkeypatch):
    from sentinela import banco

    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0034"])
    conexao = banco.criar_banco(tmp_path / "antes.db")
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: todas)
    assert "0034_versoes_do_painel" in banco.migrar(conexao)
    conexao.execute("INSERT INTO desconformidade_versao (item, marca, endpoint, versao, diretorio, producao, dia, "
                    "lido_em) VALUES ('2.2 I', 'M', '/e/v1/e', '1.0.0', 'C', NULL, '2026-11-16', 'x')")
    with pytest.raises(sqlite3.IntegrityError):
        conexao.execute("INSERT INTO desconformidade_versao (item, marca, endpoint, versao, diretorio, dia, lido_em) "
                        "VALUES ('2.2 I', 'M', '/e/v1/e', '1.0.1', 'talvez', '2026-11-16', 'x')")
    conexao.close()


# --- #38: prévia do 2.5 pelo IQD publicado e pela conta dos tickets do MQD --------

SEM_IQD = ("O IQD de 11/2026 sai depois que o mês fecha. Nenhum ticket do MQD aberto no mês (a aba de tickets do "
           "painel do MQD ainda não foi lida).")
CATEGORIA_MQD = ("Incidentes", "Motor de Qualidade de Dados", "Erro")


def tickets_mqd(conn, tickets: list[tuple[int, str, str, int]], *, lido: bool = True) -> None:
    """A aba Tickets MQD do painel do IQD: (número, aberto em, categoria, aberto)."""
    conn.executemany("INSERT INTO iqd_ticket (numero, status, aberto, aberto_em, categoria, terceiro_nivel, lido_em) "
                     "VALUES (?, 'Fictício', ?, ?, ?, 'Erro', 'x')",
                     [(numero, aberto, aberto_em, categoria) for numero, aberto_em, categoria, aberto in tickets])
    if lido:
        conn.execute("INSERT OR REPLACE INTO iqd_leitura_painel (indicador, linhas, lido_em) VALUES ('tickets', ?, "
                     "'x')", (len(tickets),))
    conn.commit()


def historico_mqd(conn, numero: int, aberto_em: str, *, aberto: int = 0, presente: int = 1,
                  categoria: tuple[str, str, str] = CATEGORIA_MQD) -> None:
    conn.execute("INSERT INTO chamado_historico (numero, categoria, subcategoria, terceiro_nivel, aberto_em, aberto, "
                 "presente, lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, 'x')", (numero, *categoria, aberto_em, aberto,
                                                                           presente))
    conn.commit()


def test_regra_do_2_5_pelo_iqd_publicado_e_pela_conta_dos_tickets():
    tickets = [TicketMqd(1, "2026-11-01", False, False), TicketMqd(2, "2026-11-05", True, False),
               TicketMqd(3, "2026-11-15", False, True), TicketMqd(4, "2026-09-13", False, True),
               TicketMqd(5, "2026-10-04", False, False)]
    # Sem o IQD do mês: sem prévia, com a conta dos tickets, o último IQD e os meses conformes com tickets.
    sem = regra_iqd("2.5", "2026-11", None, tickets, ultimo=("2026-10", 99.37),
                    conformes=[("2026-09", 14), ("2026-10", 15)], hoje="2026-11-17", base="b")
    assert (sem.situacao, sem.base, sem.ate) == ("sem", None, None)
    assert sem.motivo == (
        "O IQD de 11/2026 sai depois que o mês fecha. 3 tickets do MQD abertos no mês (2 incidentes e 1 notificação), "
        "1 deles ainda em aberto; 1 ticket de antes do mês segue em aberto; o último IQD publicado, de 10/2026, foi "
        "99,37%. Os tickets não antecipam o veredito: 14 em 09/2026 e 15 em 10/2026, meses conformes.")
    um = regra_iqd("2.5", "2026-11", None, [TicketMqd(3, "2026-11-15", False, True)],
                   conformes=[("2026-10", 1)])
    assert um.motivo == ("O IQD de 11/2026 sai depois que o mês fecha. 1 ticket do MQD aberto no mês (1 incidente), "
                         "ainda em aberto. Os tickets não antecipam o veredito: 1 em 10/2026, mês conforme.")
    assert regra_iqd("2.5", "2026-11", None, [], tickets_lidos=False).motivo == SEM_IQD
    # Com o IQD publicado: C ou NC pelo enquadramento do conglomerado ou pelo IQD da única instituição.
    conforme = regra_iqd("2.5", "2026-10", IqdDoMes(99.37, True, conglomerado=True), tickets, hoje="2026-11-17",
                         base="b")
    assert (conforme.situacao, conforme.base, conforme.ate, conforme.motivo) == (
        "C", "b", "2026-10-31", "Enquadramento do conglomerado em 10/2026: IQD de 99,37%, conforme; 1 ticket do MQD "
        "aberto no mês (1 incidente); 1 ticket de antes do mês segue em aberto")
    nc = regra_iqd("2.5", "2026-11", IqdDoMes(87.5, False, conglomerado=False), tickets[:1], hoje="2026-11-17")
    assert (nc.situacao, nc.ate, nc.motivo) == (
        "NC", "2026-11-17", "IQD da instituição do conglomerado em 11/2026: 87,5%, não conforme; 1 ticket do MQD "
        "aberto no mês (1 incidente)")
    sem_valor = regra_iqd("2.5", "2026-09", IqdDoMes(None, False, conglomerado=True), [])
    assert sem_valor.motivo == ("Enquadramento do conglomerado em 09/2026: não conforme; nenhum ticket do MQD aberto "
                                "no mês")


def test_ler_tickets_mqd_junta_o_painel_o_service_desk_e_o_historico(conn):
    tickets_mqd(conn, [(901, "2026-11-15", "Incidentes", 1), (902, "2026-11-05", "Notificação", 0)])
    chamado(conn, 901, CATEGORIA_MQD, status="Encerrado", encerrado_em="2026-11-16T10:00:00Z",
            aberto_em="2026-11-15T09:00:00Z")                         # o Service Desk vale mais que o painel
    chamado(conn, 903, CATEGORIA_MQD, aberto_em="2026-06-28T09:00:00Z")   # aberto, de antes do painel
    chamado(conn, 904, ("Incidentes", "Outra Categoria Fictícia"), aberto_em="2026-11-02T09:00:00Z")
    chamado(conn, 905, CATEGORIA_MQD, visivel=0, aberto_em="2026-11-03T09:00:00Z")
    historico_mqd(conn, 906, "2026-05-10")
    historico_mqd(conn, 907, "2026-05-11", presente=0)                # saiu do painel do histórico
    historico_mqd(conn, 908, "2026-05-12", categoria=("Notificação", "Motor de Qualidade de Dados", "Fictício"))
    categorias = [normalizar_categoria(c) for c in CATEGORIAS_TICKETS]
    assert ler_tickets_mqd(conn, categorias) == [
        TicketMqd(901, "2026-11-15", False, False), TicketMqd(902, "2026-11-05", True, False),
        TicketMqd(903, "2026-06-28", False, True), TicketMqd(906, "2026-05-10", False, False),
        TicketMqd(908, "2026-05-12", True, False)]


def test_ligar_conferencias_passa_as_categorias_do_iqd_ao_veredito(config, dados):
    veredito = coletor(config, dados)
    assert veredito.categorias_mqd == [normalizar_categoria(c) for c in CATEGORIAS_TICKETS]
    iqd = config.fontes["iqd"]
    iqd = iqd.model_copy(update={"parametros": {**iqd.parametros, "categorias_tickets": ["Fictícia / Outra"]}})
    ligar_conferencias([ColetorIqd("iqd", iqd, diretorio=dados), veredito])
    assert veredito.categorias_mqd == ["fictícia / outra"]


def test_previa_do_2_5_pela_conta_dos_tickets_e_depois_pelo_iqd_publicado(conn, config, dados):
    _painel_da_previa(conn, dados)
    conn.execute("INSERT INTO iqd_oficial (mes, conglomerado, iqd, conforme, lido_em) VALUES ('2026-10', ?, 99.0, 1, "
                 "'x')", (CONGLOMERADO,))
    tickets_mqd(conn, [(911, "2026-10-04", "Incidentes", 0), (912, "2026-11-01", "Incidentes", 0),
                       (913, "2026-11-08", "Notificação", 0), (914, "2026-11-15", "Incidentes", 1)])
    chamado(conn, 915, CATEGORIA_MQD, aberto_em="2026-11-16T09:00:00Z")   # no Service Desk, ainda fora do painel
    rodar(conn, coletor(config, dados))
    linha = previas(conn)[("2.5", "2026-11")]
    assert (linha["situacao"], linha["base"], linha["ate"]) == ("sem", None, None)
    assert linha["motivo"] == (
        "O IQD de 11/2026 sai depois que o mês fecha. 4 tickets do MQD abertos no mês (3 incidentes e 1 notificação), "
        "2 deles ainda em aberto; o último IQD publicado, de 10/2026, foi 99%. Os tickets não antecipam o veredito: 1 "
        "em 10/2026, mês conforme.")
    assert ("2.5", "previa") not in riscos(conn)                      # a conta sozinha não abre risco
    assert detalhes(conn)["previa"]["sem_previa"] == 10

    # Novembro fecha e o IQD dele sai antes do veredito: a prévia de novembro vem do enquadramento do conglomerado.
    conn.execute("INSERT INTO iqd_oficial (mes, conglomerado, iqd, conforme, lido_em) VALUES ('2026-11', ?, 90.0, 0, "
                 "'x')", (CONGLOMERADO,))
    conn.commit()
    rodar(conn, coletor(config, dados), agora=DEZEMBRO)
    linhas = previas(conn)
    novembro = linhas[("2.5", "2026-11")]
    assert (novembro["situacao"], novembro["base"], novembro["ate"]) == (
        "NC", 'painel "Motor de Qualidade de Dados"', "2026-11-30")
    assert novembro["motivo"].startswith("Enquadramento do conglomerado em 11/2026: IQD de 90%, não conforme; 4 "
                                         "tickets do MQD abertos no mês")
    assert linhas[("2.5", "2026-12")]["motivo"].startswith("O IQD de 12/2026 sai depois que o mês fecha. Nenhum "
                                                           "ticket do MQD aberto no mês; 2 tickets de antes do mês")
    sinal = riscos(conn)[("2.5", "previa")]
    assert (sinal["titulo"], sinal["gravidade"], sinal["marco"]) == ("Pode fechar não conforme em 11/2026", "nc",
                                                                     "2026-11")
