"""Coletor da PCM (#12): os reportes à Plataforma de Coleta de Métricas, por duas origens que devem convergir.

1. O painel "Monitoramento Operacional PCM" do QuickSight, cujos CSVs a #11 exporta. A aba Envio de Reportes
   traz o percentual diário de reportes recebidos até as 8h do dia seguinte (indicador `d1`, SLA D+1, meta de
   95%) e a aba Envio de Reportes até 7 dias, o percentual em até 7 dias (`d7`, SLA D+7, meta de 99%), por dia,
   endpoint e método. O painel já vem filtrado no conglomerado do Dream Bank. Vai para `pcm_reporte_diario`.
2. Os chamados da PCM no Service Desk (notificações de SLA e incidentes de desconformidade), com o CSV que o
   Open Finance anexa. Seguem o padrão do MQD e do FVP (`_ColetorLogs`): o escopo do CSV de cada chamado.

Reporte abaixo da meta (#32): o incidente é um por indicador e dia no painel (escopo
`pcm:quicksight/<ind>/<dia>`, com as rotas abaixo da meta na descrição) e um por indicador e chamado no CSV.
Os dois têm rota vazia e a mesma chave (`pcm||reporte_abaixo_meta_<d1|d7>`), então caem num problema só por
prazo ("Reportes D+1 abaixo da meta"), que pega o prazo do chamado. Cada linha de SLA do chamado é conferida
com o painel no mesmo indicador, dia e rota; a divergência vai para os avisos do card.

Não acessa a rede. Roda no grupo do Service Desk, logo depois dele, e lê o painel como está no banco: o
último dashboard exportado e confirmado, mesmo com o QuickSight sincronizando em paralelo.

Formatos dos CSVs dos chamados conferidos em 17/11/2026 (a coluna que identifica cada um):
- SLA D+1, `perc_sla`, e SLA D+7, `percentual_sla_endpoint_metodo`: uma linha por dia e rota abaixo da meta.
  O SLA vem do título do chamado ("SLA 99% (D+7)") e, sem ele, da coluna.
- Pareamento, `perc_unpaired_referencia`: reportes do Dream Bank sem o par da outra ponta.
- Qualidade de dados, `message`: uma linha por reporte com problema, com a regra que ele quebrou.
- Pagamentos x estados, `critica_*`: pagamento reportado sem o estado correspondente.
- Antigos: `*_status` (campo nulo ou vazio) e `endpoint_reportada` (reporte divergente entre as pontas).
Formatos novos, conferidos em 23/11/2026:
- Reportes descartados, `data_descartado`: um reporte descartado pela PCM por linha, com os motivos em
  `error1` a `error6`.
- Pedido de evidência do pareamento, `status de pareamento`: as chamadas do Dream Bank sem o reporte da outra
  ponta, uma por linha, com as colunas da evidência em branco para o Dream Bank preencher.
Só entram no banco rota, tipo e uma descrição curta. Participantes, ids e evidências ficam no arquivo.
"""

from __future__ import annotations

import csv
import logging
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

from pydantic import ConfigDict, Field

from sentinela.banco import para_iso
from sentinela.coleta_metricas import secoes
from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta, informar_progresso
from sentinela.nucleo import Deteccao
from sentinela.quicksight.leitura import (
    ErroPainel,
    VisualCsv,
    achar_visual,
    dashboard_por_nome,
    data_iso,
    inteiro,
    ler_linhas,
    numero,
    pct,
    visuais_exportados,
)
from sentinela.service_desk.mqd_fvp import (
    AVISOS_GUARDADOS,
    TAMANHO_DESCRICAO,
    TAMANHO_TIPO,
    ErroLeitura,
    EstadoLeitura,
    Falha,
    Leitura,
    ParametrosLogs,
    _ColetorLogs,
    _data_br,
    _linhas_csv,
    _milhar,
    limpar,
    rota_da_url,
)

log = logging.getLogger(__name__)

FORMATO_PCM = "pcm_csv"
ROTULO = {"d1": "D+1", "d7": "D+7"}
PRAZO = {"d1": "até as 8h do dia seguinte", "d7": "em até 7 dias"}
TIPO_ABAIXO_META = {"d1": "reporte_abaixo_meta_d1", "d7": "reporte_abaixo_meta_d7"}
TIPO_NAO_PAREADO = "reportes_nao_pareados"
TIPO_INCONSISTENTE = "reporte_inconsistente"
RE_COLUNA_ERRO = re.compile(r"^error\d+$")
COLUNA_HORARIO_EVIDENCIA = "horário da chamada (brt, evidência pcm)"
DATAS_LISTADAS = 5
ROTAS_LISTADAS = 40
TAMANHO_LISTA = 3000  # descrição do incidente que lista rotas
DIVERGENCIAS_LISTADAS = 3

RE_SLA_TITULO = re.compile(r"SLA\s*(\d+(?:[.,]\d+)?)\s*%\s*\(\s*D\s*\+\s*(\d+)\s*\)", re.I)
RE_CAMPO_VAZIO = re.compile(r"^(vazio|nulo)", re.I)


# --- números, datas e textos ----------------------------------------------------

def _plural(n: int, singular: str, plural: str) -> str:
    return f"{_milhar(n)} {singular if n == 1 else plural}"


def sla_do_titulo(titulo: str | None) -> tuple[str, float] | None:
    """'... – SLA 99% (D+7) – 03/11/2026' vira ('d7', 99.0). Só D+1 e D+7 existem."""
    achado = RE_SLA_TITULO.search(titulo or "")
    if achado is None:
        return None
    indicador = {1: "d1", 7: "d7"}.get(int(achado.group(2)))
    return (indicador, float(achado.group(1).replace(",", "."))) if indicador else None


# --- CSVs dos chamados ----------------------------------------------------------

@dataclass(frozen=True)
class PercentualChamado:
    indicador: str
    data: str
    rota: str
    percentual: float


@dataclass
class LeituraPcm(Leitura):
    percentuais: list[PercentualChamado] = field(default_factory=list)


def _exigir(colunas: set[str], nomes: tuple[str, ...], formato: str) -> None:
    faltando = [nome for nome in nomes if nome not in colunas]
    if faltando:
        raise ErroLeitura(f"CSV de {formato} sem a coluna {', '.join(faltando)}")


def _rota(linha: dict[str, str], endpoint: str = "endpoint", metodo: str = "httpmethod") -> tuple[str, str | None]:
    return rota_da_url(linha[endpoint], linha.get(metodo))


def titulo_abaixo_meta(indicador: str) -> str:
    """O problema automático é um por prazo: o painel e o CSV do chamado dividem a chave `pcm||<tipo>`."""
    return f"Reportes {ROTULO[indicador]} abaixo da meta"


def descricao_rotas(rotas: list[tuple[str, float, int]], *, limite: int = ROTAS_LISTADAS) -> str:
    """As rotas (rota, pior percentual, dias abaixo da meta) da pior para a melhor (empate pela rota), com o
    excedente resumido."""
    ordenadas = sorted(rotas, key=lambda r: (r[1], r[0]))
    texto = "; ".join(f"{rota} ({pct(valor)}{f', {_plural(dias, "dia", "dias")}' if dias > 1 else ''})"
                      for rota, valor, dias in ordenadas[:limite])
    if len(ordenadas) > limite:
        texto += f"; e mais {_plural(len(ordenadas) - limite, 'rota', 'rotas')}"
    return texto


def _ler_sla(leitura: LeituraPcm, linhas: list[dict[str, str]], colunas: set[str], titulo: str,
             metas: dict[str, float]) -> None:
    coluna = "perc_sla" if "perc_sla" in colunas else "percentual_sla_endpoint_metodo"
    _exigir(colunas, ("endpoint", "httpmethod", "data_referencia"), "SLA")
    indicador, meta = sla_do_titulo(titulo) or ("d1" if coluna == "perc_sla" else "d7", None)
    meta = meta if meta is not None else metas[indicador]
    leitura.teste = f"SLA {ROTULO[indicador]}"
    por_rota: dict[str, dict[str, float]] = {}
    for posicao, linha in enumerate(linhas, start=2):
        data, valor = data_iso(linha.get("data_referencia")), numero(linha.get(coluna))
        if not linha.get("endpoint") or data is None or valor is None:
            leitura.nao_entendeu(f"Linha {posicao}: sem endpoint, data ou percentual")
            continue
        rota, _ = _rota(linha)
        dias = por_rota.setdefault(rota, {})
        dias[data] = min(valor, dias.get(data, valor))
    piores: list[tuple[str, float, int]] = []
    for rota, dias in por_rota.items():
        ordenados = sorted(dias.items())
        leitura.percentuais += [PercentualChamado(indicador, data, rota, valor) for data, valor in ordenados]
        piores.append((rota, min(dias.values()), len(dias)))
    if piores:
        datas = sorted({data for dias in por_rota.values() for data in dias})
        periodo = _data_br(datas[0]) if len(datas) == 1 else f"{_data_br(datas[0])} a {_data_br(datas[-1])}"
        leitura.falhas.append(Falha(
            rota="", tipo=TIPO_ABAIXO_META[indicador], titulo=titulo_abaixo_meta(indicador),
            nome=f"{_plural(len(piores), 'rota', 'rotas')} abaixo da meta {ROTULO[indicador]} ({periodo})",
            descricao=limpar(f"Abaixo da meta de {pct(meta)} dos reportes {PRAZO[indicador]}, em {periodo}: "
                             + descricao_rotas(piores), TAMANHO_LISTA)))


def _ler_pareamento(leitura: LeituraPcm, linhas: list[dict[str, str]], colunas: set[str]) -> None:
    _exigir(colunas, ("endpoint", "httpmethod"), "pareamento")
    leitura.teste = "pareamento"
    por_rota: dict[str, list[str]] = {}
    familias: dict[str, str | None] = {}
    for posicao, linha in enumerate(linhas, start=2):
        sem_par = inteiro(linha.get("contagem_unpaired_referencia"))
        chamadas = inteiro(linha.get("contagem_chamadas_referencia"))
        if not linha.get("endpoint") or sem_par is None or not chamadas:
            leitura.nao_entendeu(f"Linha {posicao}: sem endpoint ou sem as contagens de pareamento")
            continue
        rota, familias[rota] = _rota(linha)
        data = data_iso(linha.get("data_referencia"))
        detalhe = f"{_milhar(sem_par)} de {_plural(chamadas, 'chamada', 'chamadas')} sem par"
        por_rota.setdefault(rota, []).append(f"{_data_br(data)}: {detalhe}" if data else detalhe)
    for rota, detalhes in por_rota.items():
        leitura.falhas.append(Falha(
            rota=rota, tipo=TIPO_NAO_PAREADO, familia_api=familias[rota],
            titulo=f"Reportes sem o par da outra ponta em {rota}",
            descricao=limpar(f"Reportes sem o par da outra ponta: {'; '.join(detalhes[:DATAS_LISTADAS])}",
                             TAMANHO_DESCRICAO)))


def _ler_criticas(leitura: LeituraPcm, linhas: list[dict[str, str]], colunas: set[str]) -> None:
    criticas = sorted(c for c in colunas if c.startswith("critica_"))
    leitura.teste = "pagamentos x estados"
    contagem: Counter[tuple[str, str]] = Counter()
    for linha in linhas:
        tipo_pagamento = linha.get("paymentype_informado_pagamento") or linha.get("paymenttype_informado_status") or ""
        rota = limpar(f"pagamento {tipo_pagamento}".strip(), TAMANHO_TIPO)
        for coluna in criticas:
            if linha.get(coluna):
                contagem[(rota, limpar(linha[coluna], TAMANHO_TIPO))] += 1
    for (rota, tipo), n in contagem.items():
        leitura.falhas.append(Falha(
            rota=rota, tipo=tipo, titulo=limpar(f"Crítica da PCM nos reportes de {rota}: {tipo}", TAMANHO_DESCRICAO),
            descricao=limpar(f"{tipo}: {_plural(n, 'reporte', 'reportes')} de {rota}", TAMANHO_DESCRICAO)))


def _ler_qualidade(leitura: LeituraPcm, linhas: list[dict[str, str]]) -> None:
    leitura.teste = "qualidade de dados"
    grupos: dict[tuple[str, str], dict] = {}
    for posicao, linha in enumerate(linhas, start=2):
        if not linha.get("endpoint") or not linha.get("message"):
            leitura.nao_entendeu(f"Linha {posicao}: sem endpoint ou sem mensagem")
            continue
        rota, familia = _rota(linha)
        grupo = grupos.setdefault((rota, limpar(linha["message"], TAMANHO_TIPO)),
                                  {"n": 0, "status": set(), "familia": familia or linha.get("api_family") or None})
        grupo["n"] += 1
        if linha.get("statuscode"):
            grupo["status"].add(linha["statuscode"])
    for (rota, tipo), grupo in grupos.items():
        status = f" (status {', '.join(sorted(grupo['status']))})" if grupo["status"] else ""
        leitura.falhas.append(Falha(
            rota=rota, tipo=tipo, familia_api=grupo["familia"],
            titulo=limpar(f"Reportes da PCM com erro de qualidade em {rota}: {tipo}", TAMANHO_DESCRICAO),
            descricao=limpar(f"{tipo} em {rota}: {_plural(grupo['n'], 'reporte', 'reportes')}{status}",
                             TAMANHO_DESCRICAO)))


def _ler_inconsistencia(leitura: LeituraPcm, linhas: list[dict[str, str]]) -> None:
    leitura.teste = "reporte inconsistente"
    contagem: Counter[str] = Counter()
    familias: dict[str, str | None] = {}
    for posicao, linha in enumerate(linhas, start=2):
        endpoint = linha.get("endpoint_reportada") or linha.get("endpoint_reportadora")
        if not endpoint:
            leitura.nao_entendeu(f"Linha {posicao}: sem endpoint")
            continue
        metodo = linha.get("httpmethod_reportada") or linha.get("httpmethod_reportadora")
        rota, familias[rota] = rota_da_url(endpoint, metodo)
        contagem[rota] += 1
    for rota, n in contagem.items():
        leitura.falhas.append(Falha(
            rota=rota, tipo=TIPO_INCONSISTENTE, familia_api=familias[rota],
            titulo=f"Reportes divergentes entre quem reportou e quem foi reportado em {rota}", descricao=limpar(
            f"Reporte divergente entre quem reportou e quem foi reportado em {rota}: "
            f"{_plural(n, 'reporte', 'reportes')}", TAMANHO_DESCRICAO)))


def _ler_descartados(leitura: LeituraPcm, linhas: list[dict[str, str]], colunas: set[str]) -> None:
    """Um incidente por rota e motivo do descarte; o reporte com mais de um motivo conta em cada um."""
    _exigir(colunas, ("endpoint", "httpmethod"), "reportes descartados")
    erros = sorted((c for c in colunas if RE_COLUNA_ERRO.match(c)), key=lambda c: int(c.removeprefix("error")))
    leitura.teste = "reportes descartados"
    grupos: dict[tuple[str, str], dict] = {}
    for posicao, linha in enumerate(linhas, start=2):
        motivos = [limpar(linha[c], TAMANHO_TIPO) for c in erros if linha.get(c)]
        if not linha.get("endpoint") or not motivos:
            leitura.nao_entendeu(f"Linha {posicao}: sem endpoint ou sem o motivo do descarte")
            continue
        rota, familia = _rota(linha)
        dia = data_iso(linha.get("data_referencia"))
        for motivo in dict.fromkeys(motivos):
            grupo = grupos.setdefault((rota, motivo), {"n": 0, "dias": set(),
                                                       "familia": familia or linha.get("api_family") or None})
            grupo["n"] += 1
            if dia:
                grupo["dias"].add(dia)
    for (rota, motivo), grupo in grupos.items():
        dias = sorted(grupo["dias"])
        periodo = "" if not dias else f" ({_data_br(dias[0])})" if len(dias) == 1 else \
            f" ({_data_br(dias[0])} a {_data_br(dias[-1])})"
        leitura.falhas.append(Falha(
            rota=rota, tipo=motivo, familia_api=grupo["familia"],
            titulo=limpar(f"Reportes descartados pela PCM em {rota}: {motivo}", TAMANHO_DESCRICAO),
            descricao=limpar(f"{motivo} em {rota}: {_plural(grupo['n'], 'reporte descartado', 'reportes descartados')}"
                             f"{periodo}", TAMANHO_DESCRICAO)))


def _ler_evidencia_pareamento(leitura: LeituraPcm, linhas: list[dict[str, str]], colunas: set[str]) -> None:
    """O pedido de evidência cai na mesma chave do pareamento (`reportes_nao_pareados`), pela rota."""
    _exigir(colunas, ("endpoint", "método"), "evidência de pareamento")
    leitura.teste = "evidência de pareamento"
    grupos: dict[str, dict] = {}
    for posicao, linha in enumerate(linhas, start=2):
        if not linha.get("endpoint"):
            leitura.nao_entendeu(f"Linha {posicao}: sem endpoint")
            continue
        rota, familia = _rota(linha, metodo="método")
        grupo = grupos.setdefault(rota, {"n": 0, "dias": set(), "familia": familia})
        grupo["n"] += 1
        if dia := data_iso(linha.get(COLUNA_HORARIO_EVIDENCIA, "").split(" ", 1)[0]):
            grupo["dias"].add(dia)
    for rota, grupo in grupos.items():
        dias = sorted(grupo["dias"])
        periodo = "" if not dias else f", em {_data_br(dias[0])}" if len(dias) == 1 else \
            f", de {_data_br(dias[0])} a {_data_br(dias[-1])}"
        leitura.falhas.append(Falha(
            rota=rota, tipo=TIPO_NAO_PAREADO, familia_api=grupo["familia"],
            titulo=f"Reportes sem o par da outra ponta em {rota}",
            descricao=limpar(f"Reportes sem o par da outra ponta: {_plural(grupo['n'], 'chamada', 'chamadas')}"
                             f"{periodo}, com evidência pedida ao Dream Bank", TAMANHO_DESCRICAO)))


def _ler_campos_vazios(leitura: LeituraPcm, linhas: list[dict[str, str]], colunas: set[str]) -> None:
    campos = sorted(c for c in colunas if c.endswith("_status"))
    leitura.teste = "campos vazios"
    contagem: Counter[tuple[str, str]] = Counter()
    familias: dict[str, str | None] = {}
    for posicao, linha in enumerate(linhas, start=2):
        if not linha.get("endpoint"):
            leitura.nao_entendeu(f"Linha {posicao}: sem endpoint")
            continue
        rota, familias[rota] = _rota(linha)
        for campo in campos:
            valor = linha.get(campo, "")
            if RE_CAMPO_VAZIO.match(valor):
                tipo = limpar(f"Campo {campo.removesuffix('_status')}: {valor.casefold()}", TAMANHO_TIPO)
                contagem[(rota, tipo)] += 1
    for (rota, tipo), n in contagem.items():
        leitura.falhas.append(Falha(
            rota=rota, tipo=tipo, familia_api=familias[rota],
            titulo=limpar(f"Reportes da PCM com campo vazio em {rota}: {tipo}", TAMANHO_DESCRICAO),
            descricao=limpar(f"{tipo} em {rota}: {_plural(n, 'reporte', 'reportes')}", TAMANHO_DESCRICAO)))


def ler_csv_pcm(conteudo: bytes, titulo: str = "", metas: dict[str, float] | None = None) -> LeituraPcm:
    """Lê um CSV anexado a um chamado da PCM. O formato é reconhecido pelas colunas."""
    metas = {"d1": 95.0, "d7": 99.0, **(metas or {})}
    linhas, colunas = _linhas_csv(conteudo)
    leitura = LeituraPcm(FORMATO_PCM)
    if colunas & {"perc_sla", "percentual_sla_endpoint_metodo"}:
        _ler_sla(leitura, linhas, colunas, titulo, metas)
    elif colunas & {"perc_unpaired_referencia", "contagem_unpaired_referencia"}:
        _ler_pareamento(leitura, linhas, colunas)
    elif any(c.startswith("critica_") for c in colunas):
        _ler_criticas(leitura, linhas, colunas)
    elif {"endpoint", "message"} <= colunas:
        _ler_qualidade(leitura, linhas)
    elif "endpoint_reportada" in colunas:
        _ler_inconsistencia(leitura, linhas)
    elif "data_descartado" in colunas:
        _ler_descartados(leitura, linhas, colunas)
    elif "status de pareamento" in colunas:
        _ler_evidencia_pareamento(leitura, linhas, colunas)
    elif "endpoint" in colunas and any(c.endswith("_status") for c in colunas):
        _ler_campos_vazios(leitura, linhas, colunas)
    else:
        nomes = ", ".join(sorted(c for c in colunas if c)) or "nenhuma"
        raise ErroLeitura(limpar(f"CSV da PCM em formato desconhecido (colunas: {nomes})", TAMANHO_DESCRICAO))
    return leitura


def juntar(leituras: list[LeituraPcm]) -> LeituraPcm:
    """Chamado com mais de um CSV: as falhas e os percentuais somam."""
    if len(leituras) == 1:
        return leituras[0]
    junta = LeituraPcm(FORMATO_PCM)
    for leitura in leituras:
        junta.falhas.extend(leitura.falhas)
        junta.percentuais.extend(leitura.percentuais)
        junta.nao_entendidas += leitura.nao_entendidas
        junta.avisos.extend(leitura.avisos[: AVISOS_GUARDADOS - len(junta.avisos)])
    junta.teste = ", ".join(dict.fromkeys(le.teste for le in leituras if le.teste)) or None
    return junta


# --- painel do QuickSight -------------------------------------------------------

@dataclass(frozen=True)
class IndicadorPainel:
    codigo: str
    aba: str
    percentual: tuple[str, ...]   # colunas aceitas, a primeira é a preferida
    escala: float                 # multiplica o valor do CSV para ele ficar de 0 a 100
    no_prazo: str
    faltantes: str
    esperados: str | None = None  # sem a coluna, esperados = no prazo + faltantes


PAINEL = (
    IndicadorPainel("d1", "Envio de Reportes", ("% até 8hs", "% até 8hs (avg)"), 1.0,
                    "qtd de reportes até 8h", "total faltantes", "total reportes esperados"),
    IndicadorPainel("d7", "Envio de Reportes até 7 dias", ("% sla", "% sla calculado (avg)"), 100.0,
                    "qtd enviada até 7dias", "qtd faltantes"),
)
COLUNAS_CHAVE = ("data envio", "endpoint", "httpmethod")


@dataclass
class LinhaPainel:
    data: str
    rota: str
    familia_api: str | None
    tipo_dado: str | None
    esperados: int | None
    no_prazo: int | None
    faltantes: int | None
    percentual: float


@dataclass
class LeituraPainel:
    indicador: IndicadorPainel
    visual: VisualCsv
    linhas: dict[tuple[str, str], LinhaPainel] = field(default_factory=dict)
    nao_entendidas: int = 0


def ler_painel(visuais: list[VisualCsv], indicador: IndicadorPainel) -> LeituraPainel:
    """O percentual por dia e rota de um indicador. O visual é o que tem as colunas (sem a evidência por
    x-fapi, que repete as linhas); a coluna "origem" (o tipo de dado) vem de outro visual da aba, se houver."""
    visual = achar_visual(visuais, [*COLUNAS_CHAVE, indicador.percentual],
                          preferidas=(indicador.no_prazo, indicador.faltantes, indicador.esperados or ""),
                          sem=("xfapi",))
    if visual is None:
        raise ErroPainel("o painel não tem o visual com o percentual por dia, endpoint e método")
    tipos: dict[tuple[str, str], str] = {}
    com_origem = achar_visual(visuais, [*COLUNAS_CHAVE, "origem", indicador.percentual], sem=("xfapi",))
    if com_origem is not None:
        for linha in ler_linhas(com_origem.arquivo):
            data = data_iso(linha.get("data envio"))
            if data and linha.get("endpoint") and linha.get("origem"):
                tipos[(data, _rota(linha)[0])] = linha["origem"]

    leitura = LeituraPainel(indicador, visual)
    coluna = next(c for c in indicador.percentual if c in visual.colunas)
    for linha in ler_linhas(visual.arquivo):
        data, valor = data_iso(linha.get("data envio")), numero(linha.get(coluna))
        if data is None or not linha.get("endpoint") or valor is None:
            leitura.nao_entendidas += 1
            continue
        percentual = round(valor * indicador.escala, 4)
        if not 0 <= percentual <= 100:
            raise ErroPainel(f'percentual fora de 0 a 100 na coluna "{coluna}": o formato do painel mudou?')
        rota, familia = _rota(linha)
        no_prazo, faltantes = inteiro(linha.get(indicador.no_prazo)), inteiro(linha.get(indicador.faltantes))
        esperados = inteiro(linha.get(indicador.esperados)) if indicador.esperados else None
        if esperados is None and no_prazo is not None and faltantes is not None:
            esperados = no_prazo + faltantes
        nova = LinhaPainel(data, rota, familia, tipos.get((data, rota)), esperados, no_prazo, faltantes, percentual)
        anterior = leitura.linhas.get((data, rota))
        if anterior is None or nova.percentual < anterior.percentual:  # mais de um reportador: vale o pior
            leitura.linhas[(data, rota)] = nova
    return leitura


# --- coletor --------------------------------------------------------------------

class ParametrosPcm(ParametrosLogs):
    model_config = ConfigDict(extra="forbid")

    dashboard: str = Field("Monitoramento Operacional PCM", min_length=1)   # nome do painel no QuickSight
    meta_d1: float = Field(95.0, gt=0, le=100)          # % mínimo de reportes até as 8h do dia seguinte
    meta_d7: float = Field(99.0, gt=0, le=100)          # % mínimo de reportes em até 7 dias
    dias_acompanhamento: int = Field(7, ge=1, le=60)    # o dia abaixo da meta fica aberto por este tempo
    dias_aderencia: int = Field(30, ge=1, le=365)       # janela da aderência, contada do dia mais recente
    tolerancia_divergencia: float = Field(0.5, ge=0, le=100)   # pontos percentuais entre o chamado e o painel


class ColetorPcm(_ColetorLogs):
    """Reportes à PCM: o painel do QuickSight e os chamados de notificação do Service Desk."""

    modelo_parametros = ParametrosPcm
    item_padrao = "2.4"
    categorias_padrao = ("Incidentes / Plataforma de Coleta de Métricas",
                         "Notificação / Plataforma de Coleta de Métricas")
    nome_do_log = "o CSV da PCM"
    rotulo_execucao = "CSV de"
    parametros: ParametrosPcm

    @property
    def metas(self) -> dict[str, float]:
        return {"d1": self.parametros.meta_d1, "d7": self.parametros.meta_d7}

    def _escopo_painel(self, indicador: str, data: str = "") -> str:
        return f"{self.fonte_id}:quicksight/{indicador}/{data}"

    # --- chamados

    def _ler(self, conn: sqlite3.Connection, chamado_id: int) -> EstadoLeitura | None:
        """Todos os CSVs do chamado (hoje, cada um traz um só). Sem CSV, o chamado não tem log."""
        csvs = [a for a in self._anexos(conn, chamado_id) if a["nome"].casefold().endswith(".csv")]
        if not csvs:
            return None
        titulo = conn.execute("SELECT titulo FROM chamado WHERE id = ?", (chamado_id,)).fetchone()["titulo"]
        leituras = []
        for anexo in csvs:
            arquivo = self._arquivo(anexo)
            if arquivo is None:
                return EstadoLeitura("aguardando", anexo, erro=anexo["erro"])
            try:
                leituras.append(ler_csv_pcm(arquivo.read_bytes(), titulo or "", self.metas))
            except Exception as erro:  # um anexo estranho não derruba a leitura dos outros chamados
                return self._falhou(chamado_id, anexo, erro)
        leitura = juntar(leituras)
        leitura.executado_em = csvs[0]["enviado_em"]
        return EstadoLeitura("lido", csvs[0], leitura)

    def _deteccao(self, chamado: sqlite3.Row, estado: EstadoLeitura, falha: Falha) -> Deteccao:
        deteccao = super()._deteccao(chamado, estado, falha)
        if falha.nome:
            deteccao = replace(deteccao, nome=f"Chamado #{chamado['id']}: {falha.nome}")
        return deteccao

    def _gravar(self, conn: sqlite3.Connection, chamado_id: int, estado: EstadoLeitura, momento: str) -> None:
        super()._gravar(conn, chamado_id, estado, momento)
        if isinstance(estado.leitura, LeituraPcm):
            conn.execute("DELETE FROM pcm_reporte_chamado WHERE chamado_id = ?", (chamado_id,))
            conn.executemany(
                "INSERT OR REPLACE INTO pcm_reporte_chamado (chamado_id, indicador, data, rota, percentual) "
                "VALUES (?, ?, ?, ?, ?)",
                [(chamado_id, p.indicador, p.data, p.rota, p.percentual) for p in estado.leitura.percentuais])

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        resultado = super().coletar(conn, cursor, agora)
        # O chamado que perdeu o CSV ou saiu da categoria perde a leitura e os percentuais.
        conn.execute("DELETE FROM pcm_reporte_chamado WHERE chamado_id NOT IN "
                     "(SELECT chamado_id FROM leitura_log WHERE fonte_id = ?)", (self.fonte_id,))
        informar_progresso("Lendo o painel do QuickSight")
        resultado.retratos.extend(self._ler_painel(conn, para_iso(agora)))
        return resultado

    # --- painel

    def _ler_painel(self, conn: sqlite3.Connection, momento: str) -> list[tuple[str, list[Deteccao]]]:
        """Grava o painel e devolve os retratos dos indicadores lidos. O indicador que não deu para ler fica
        com o erro, e os incidentes dele ficam como estavam."""
        nome = self.parametros.dashboard
        dashboard = dashboard_por_nome(conn, nome)
        visuais = visuais_exportados(conn, self._pasta(), dashboard["id"]) if dashboard else []
        retratos: list[tuple[str, list[Deteccao]]] = []
        for indicador in PAINEL:
            try:
                if dashboard is None:
                    raise ErroPainel(f'o dashboard "{nome}" ainda não apareceu na lista do QuickSight')
                if not visuais:
                    raise ErroPainel(f'o dashboard "{nome}" ainda não foi exportado pelo QuickSight')
                leitura = ler_painel(visuais, indicador)
            except (ErroPainel, OSError, UnicodeDecodeError, csv.Error) as erro:
                texto = limpar(str(erro) or type(erro).__name__, TAMANHO_DESCRICAO)
                log.warning("Painel da PCM (%s) não foi lido: %s", ROTULO[indicador.codigo], texto)
                conn.execute(
                    "INSERT INTO pcm_leitura_painel (indicador, aba, erro, lido_em) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (indicador) DO UPDATE SET erro = excluded.erro, lido_em = excluded.lido_em",
                    (indicador.codigo, indicador.aba, texto, momento))
                continue
            self._gravar_painel(conn, leitura, momento)
            retratos += self._retratos_do_painel(conn, indicador)
        return retratos

    def _gravar_painel(self, conn: sqlite3.Connection, leitura: LeituraPainel, momento: str) -> None:
        """O CSV vale para o período que ele cobre; os dias anteriores ficam, para o histórico não sumir."""
        codigo, visual = leitura.indicador.codigo, leitura.visual
        linhas = list(leitura.linhas.values())
        datas = sorted(linha.data for linha in linhas)
        if datas:
            conn.execute("DELETE FROM pcm_reporte_diario WHERE indicador = ? AND data BETWEEN ? AND ?",
                         (codigo, datas[0], datas[-1]))
            conn.executemany(
                "INSERT INTO pcm_reporte_diario (indicador, data, rota, familia_api, tipo_dado, esperados, no_prazo, "
                "faltantes, percentual, dashboard_id, visual_id, lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(codigo, linha.data, linha.rota, linha.familia_api, linha.tipo_dado, linha.esperados, linha.no_prazo,
                  linha.faltantes, linha.percentual, visual.dashboard_id, visual.id, momento) for linha in linhas])
        conn.execute(
            "INSERT OR REPLACE INTO pcm_leitura_painel (indicador, dashboard_id, visual_id, aba, linhas, "
            "nao_entendidas, "
            "data_inicio, data_fim, exportado_em, erro, lido_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
            (codigo, visual.dashboard_id, visual.id, visual.aba, len(linhas), leitura.nao_entendidas,
             datas[0] if datas else None, datas[-1] if datas else None, visual.exportado_em, momento))
        if leitura.nao_entendidas:
            log.warning("Painel da PCM (%s): %d linhas não entendidas", ROTULO[codigo], leitura.nao_entendidas)

    def _retratos_do_painel(self, conn: sqlite3.Connection,
                            indicador: IndicadorPainel) -> list[tuple[str, list[Deteccao]]]:
        """Um escopo por dia. O dia fica aberto por `dias_acompanhamento`, contados do dia mais recente do painel;
        o que sai da janela entrega o retrato vazio, e os incidentes dele são resolvidos."""
        codigo, meta = indicador.codigo, self.metas[indicador.codigo]
        retratos: dict[str, list[Deteccao]] = {}
        (fim,) = conn.execute("SELECT max(data) FROM pcm_reporte_diario WHERE indicador = ?", (codigo,)).fetchone()
        if fim:
            inicio = (date.fromisoformat(fim) - timedelta(days=self.parametros.dias_acompanhamento - 1)).isoformat()
            abaixo: dict[str, list[sqlite3.Row]] = {}
            for linha in conn.execute("SELECT * FROM pcm_reporte_diario WHERE indicador = ? AND data >= ? "
                                      "ORDER BY data, rota", (codigo, inicio)):
                retratos.setdefault(self._escopo_painel(codigo, linha["data"]), [])
                if linha["percentual"] < meta:
                    abaixo.setdefault(linha["data"], []).append(linha)
            for dia, linhas in abaixo.items():
                retratos[self._escopo_painel(codigo, dia)].append(self._deteccao_painel(codigo, dia, linhas, meta))
        abertos = conn.execute(
            "SELECT DISTINCT escopo FROM incidente WHERE origem = ? AND exemplo = 0 AND resolvido_em IS NULL "
            "AND escopo LIKE ?", (self.fonte_id, self._escopo_painel(codigo) + "%")).fetchall()
        return list(retratos.items()) + [(linha["escopo"], []) for linha in abertos if linha["escopo"] not in retratos]

    def _deteccao_painel(self, codigo: str, dia: str, linhas: list[sqlite3.Row], meta: float) -> Deteccao:
        """Um incidente por indicador e dia: as rotas abaixo da meta vão na descrição, da pior para a melhor."""
        rotas = [(linha["rota"], linha["percentual"], 1) for linha in linhas]
        primeira = linhas[0]
        return Deteccao(
            origem=self.fonte_id,
            rota="",
            tipo=TIPO_ABAIXO_META[codigo],
            titulo=titulo_abaixo_meta(codigo),
            nome=f"{_data_br(dia)}: {_plural(len(rotas), 'rota', 'rotas')} abaixo da meta {ROTULO[codigo]}",
            descricao=limpar(f"Em {_data_br(dia)}, reportes {PRAZO[codigo]} abaixo da meta de {pct(meta)} "
                             f"no painel do QuickSight: " + descricao_rotas(rotas), TAMANHO_LISTA),
            evidencia_tipo="quicksight",
            evidencia_id=f"{primeira['dashboard_id']}/{primeira['visual_id']}",
            item=self.item,
            referencia=f"pcm:{codigo}/{dia}",
            ocorrido_em=dia,
        )

    # --- métricas

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        """Completude = (chamados verificados + indicadores do painel lidos) ÷ (chamados + 2). Aderência = dias e
        rotas do painel dentro da meta ÷ dias e rotas medidos, nos últimos `dias_aderencia` dias de cada indicador."""
        detalhes = dict(super().metricas(conn, agora).detalhes or {})
        avisos, observacoes = list(detalhes.get("avisos") or []), list(detalhes.get("observacoes") or [])
        painel = {linha["indicador"]: linha for linha in conn.execute("SELECT * FROM pcm_leitura_painel")}
        lidos = [i for i in PAINEL if i.codigo in painel and painel[i.codigo]["erro"] is None]
        lacunas = []
        for indicador in PAINEL:
            linha = painel.get(indicador.codigo)
            if linha is None:
                lacunas.append(f"Painel do QuickSight, aba {indicador.aba}: ainda não lido")
            elif linha["erro"]:
                lacunas.append(f"Painel do QuickSight, aba {indicador.aba}: {linha['erro']}")
            elif linha["nao_entendidas"]:
                lacunas.append(f"Painel do QuickSight, aba {indicador.aba}: "
                               f"{_plural(linha['nao_entendidas'], 'linha não entendida', 'linhas não entendidas')}")
        dashboard = dashboard_por_nome(conn, self.parametros.dashboard)
        if dashboard is not None and not dashboard["ingestao_ativa"]:
            avisos.append("O painel está com a ingestão desligada na tela Coletas do QuickSight: "
                          "os dados dele não se atualizam")
        aderencia_tipo, aderencia = self._aderencia_do_painel(conn, lidos, detalhes, observacoes)
        self._conferir_chamados(conn, detalhes, avisos, observacoes)
        detalhes.update(lacunas=lacunas + list(detalhes.get("lacunas") or []), avisos=avisos, observacoes=observacoes,
                        indicadores_lidos=len(lidos))
        return MetricasFonte.por_razao(detalhes["verificados"] + len(lidos), detalhes["chamados"] + len(PAINEL),
                                       aderencia_tipo, aderencia=aderencia, detalhes=detalhes)

    def _aderencia_do_painel(self, conn: sqlite3.Connection, lidos: list[IndicadorPainel], detalhes: dict,
                             observacoes: list[str]) -> tuple[str, float | None]:
        medidos = na_meta = 0
        for indicador in lidos:
            codigo, meta = indicador.codigo, self.metas[indicador.codigo]
            (fim,) = conn.execute("SELECT max(data) FROM pcm_reporte_diario WHERE indicador = ?", (codigo,)).fetchone()
            if not fim:
                continue
            inicio = (date.fromisoformat(fim) - timedelta(days=self.parametros.dias_aderencia - 1)).isoformat()
            n, ok, primeiro = conn.execute(
                "SELECT count(*), coalesce(sum(percentual >= ?), 0), min(data) FROM pcm_reporte_diario "
                "WHERE indicador = ? AND data >= ?", (meta, codigo, inicio)).fetchone()
            detalhes[f"painel_{codigo}"] = {"de": primeiro, "ate": fim, "medidos": n, "na_meta": ok, "meta": meta}
            observacoes.append(
                f"Painel {ROTULO[codigo]}: {_milhar(ok)} de {_plural(n, 'medição', 'medições')} (dia e rota) "
                "na meta de "
                f"{pct(meta)}, de {_data_br(primeiro)} a {_data_br(fim)}")
            medidos, na_meta = medidos + n, na_meta + ok
        return ("calculada", na_meta / medidos) if medidos else ("contagem", None)

    def _conferir_chamados(self, conn: sqlite3.Connection, detalhes: dict, avisos: list[str],
                           observacoes: list[str]) -> None:
        """Cada linha de SLA dos chamados contra o painel: mesmo indicador, dia e rota. A linha que o painel não
        cobre (o dia ou a rota não aparecem nele) fica sem comparação."""
        chamados = {chamado["id"] for chamado in self._chamados(conn)}
        tolerancia = self.parametros.tolerancia_divergencia
        divergentes: list[str] = []
        conferidas = sem_comparacao = 0
        for linha in conn.execute(
                "SELECT c.chamado_id, c.indicador, c.data, c.rota, c.percentual AS no_chamado, "
                "d.percentual AS no_painel, "
                "EXISTS (SELECT 1 FROM pcm_reporte_diario x WHERE x.indicador = c.indicador AND x.data = c.data) "
                "AS dia_coberto, "
                "EXISTS (SELECT 1 FROM pcm_reporte_diario x WHERE x.indicador = c.indicador AND x.rota = c.rota) "
                "AS rota_coberta "
                "FROM pcm_reporte_chamado c LEFT JOIN pcm_reporte_diario d "
                "ON d.indicador = c.indicador AND d.data = c.data AND d.rota = c.rota "
                "ORDER BY c.chamado_id DESC, c.data DESC, c.rota"):
            if linha["chamado_id"] not in chamados:
                continue
            onde = (f"Chamado #{linha['chamado_id']}, {linha['rota']} em {_data_br(linha['data'])} "
                    f"({ROTULO[linha['indicador']]}): {pct(linha['no_chamado'])} no chamado")
            if linha["no_painel"] is not None:
                if abs(linha["no_chamado"] - linha["no_painel"]) <= tolerancia + 1e-9:
                    conferidas += 1
                else:
                    divergentes.append(f"{onde} e {pct(linha['no_painel'])} no painel")
            elif linha["dia_coberto"] and linha["rota_coberta"]:
                divergentes.append(f"{onde}, sem a linha no painel")
            else:
                sem_comparacao += 1
        detalhes.update(conferidas=conferidas, divergentes=len(divergentes), sem_comparacao=sem_comparacao)
        if divergentes:
            n = len(divergentes)
            avisos.append(f"{_plural(n, 'linha dos chamados diverge', 'linhas dos chamados divergem')} "
                          "do painel do QuickSight")
            avisos.extend(divergentes[:DIVERGENCIAS_LISTADAS])
        if conferidas:
            observacoes.append(f"{_plural(conferidas, 'linha dos chamados confere', 'linhas dos chamados conferem')} "
                               "com o painel do QuickSight")
        if sem_comparacao:
            observacoes.append(
                f"{_plural(sem_comparacao, 'linha dos chamados fica', 'linhas dos chamados ficam')} sem comparação: "
                "o dia ou a rota não estão no painel")

    # --- tela Coletas (#25)

    def visao_operacional(self, conn: sqlite3.Connection, agora: datetime) -> dict:
        """Os chamados de notificação, como no MQD e no FVP, e a leitura das duas abas do painel do QuickSight."""
        visao = super().visao_operacional(conn, agora)
        lidos = {linha["indicador"]: linha for linha in conn.execute("SELECT * FROM pcm_leitura_painel")}
        painel = [secoes.leitura_do_painel(conn, i.codigo, f"Reportes {ROTULO[i.codigo]}", lidos.get(i.codigo))
                  for i in PAINEL]
        visao["tabelas"] = [secoes.tabela("Painel do QuickSight", secoes.COLUNAS_LEITURA, painel,
                                          situacoes=secoes.SITUACOES_LEITURA, rotulo_item="Painel")]
        return visao
