"""Registro dos coletores: o único lugar que conhece todos os domínios.

Fonte com coletor real usa o real. Fonte sem coletor real, mas com roteiro de
exemplo, usa o coletor de exemplo (dado marcado como exemplo). Fonte inativa ou
com origem a descobrir não roda: aparece como ponto cego.

Com `SENTINELA_SOMENTE_EXEMPLO=1` no ambiente, só os coletores de exemplo rodam
(a suíte de testes usa isso para nunca acessar a rede).
"""

from __future__ import annotations

import os
from collections.abc import Callable

from sentinela.catalogo_referencias.coletor import ColetorCatalogo, ColetorGuiaUx
from sentinela.certificacoes.coletor import ColetorCertificacoes
from sentinela.coleta_metricas.exemplo import ROTEIROS, ColetorExemplo
from sentinela.coleta_metricas.orquestrador import Coletor
from sentinela.config import Config, FonteConfig, carregar_dominios
from sentinela.diretorio.coletor import ColetorDiretorio
from sentinela.dominios import ligador, responsaveis_da_config
from sentinela.informes.coletor import ColetorInformes
from sentinela.interno.base import ColetorArquivos
from sentinela.interno.cruzamento import ColetorCruzamento
from sentinela.interno.fontes import ColetorArcher, ColetorCatalogoInterno, ColetorDynatrace, ColetorServiceNow
from sentinela.iqd.coletor import ColetorIqd
from sentinela.manual.coletor import ColetorVeredito
from sentinela.manual.desconformidades import ColetorDesconformidades
from sentinela.manual.planos_adequacao import ColetorPlanosAdequacao
from sentinela.pcm.coletor import ColetorPcm
from sentinela.quicksight.coletor import ColetorQuickSight
from sentinela.service_desk.coletor import ColetorServiceDesk
from sentinela.service_desk.historico import ColetorHistoricoChamados
from sentinela.service_desk.mqd_fvp import ColetorFvp, ColetorMqd

COLETORES_REAIS: dict[str, Callable[[str, FonteConfig], Coletor]] = {
    "catalogo_openapi": ColetorCatalogo,
    "informes": ColetorInformes,
    "diretorio": ColetorDiretorio,
    "guia_ux": ColetorGuiaUx,
    "service_desk": ColetorServiceDesk,
    "historico_chamados": ColetorHistoricoChamados,
    "mqd": ColetorMqd,
    "fvp": ColetorFvp,
    "pcm": ColetorPcm,
    "iqd": ColetorIqd,
    "portal_dados": ColetorVeredito,
    "desconformidades": ColetorDesconformidades,
    "planos_adequacao": ColetorPlanosAdequacao,
    "certificacoes": ColetorCertificacoes,
    "quicksight": ColetorQuickSight,
    "catalogo_interno": ColetorCatalogoInterno,
    "dynatrace": ColetorDynatrace,
    "servicenow": ColetorServiceNow,
    "archer": ColetorArcher,
    "cruzamento": ColetorCruzamento,
}


def somente_exemplo_no_ambiente() -> bool:
    return os.environ.get("SENTINELA_SOMENTE_EXEMPLO", "").strip().lower() in ("1", "true", "sim")


def montar_coletores(config: Config, somente_exemplo: bool = False) -> list[Coletor]:
    somente_exemplo = somente_exemplo or somente_exemplo_no_ambiente()
    coletores: list[Coletor] = []
    for fonte_id, fonte in sorted(config.fontes.items(), key=lambda item: (item[1].ordem, item[0])):
        if not fonte.ativa or not fonte.origem_conhecida:
            continue
        if not somente_exemplo and fonte_id in COLETORES_REAIS:
            coletores.append(COLETORES_REAIS[fonte_id](fonte_id, fonte))
        elif fonte_id in ROTEIROS:
            coletores.append(ColetorExemplo(fonte_id))
    repartir_chamados(coletores, config)
    ligar_conferencias(coletores)
    ligar_pastas_internas(coletores)
    ligar_mapa(coletores, config)
    return coletores


def repartir_chamados(coletores: list[Coletor], config: Config) -> None:
    """Cada chamado do Service Desk conta num card só.

    O chamado de uma categoria lida por outra fonte ativa (MQD, FVP) conta no card dela; o resto fica
    no card do Service Desk. Fonte desativada não leva os chamados, que voltam ao Service Desk.
    """
    service_desk = [c for c in coletores if isinstance(c, ColetorServiceDesk)]
    for coletor in coletores:
        categorias = getattr(coletor, "categorias_de_chamado", None)
        if categorias:
            for alvo in service_desk:
                alvo.ceder_categorias(config.fontes[coletor.fonte_id].nome, categorias)


def ligar_conferencias(coletores: list[Coletor]) -> None:
    """O veredito do manual confere o item dos reportes com a meta que a PCM usa, e não com a padrão, e conta na
    prévia do item do IQD os chamados das categorias que a fonte IQD confere com os tickets do MQD (#38)."""
    pcm = next((c for c in coletores if isinstance(c, ColetorPcm)), None)
    iqd = next((c for c in coletores if isinstance(c, ColetorIqd)), None)
    for coletor in coletores:
        if isinstance(coletor, ColetorVeredito):
            if pcm is not None:
                coletor.metas_pcm = dict(pcm.metas)
            if iqd is not None:
                coletor.categorias_mqd = list(iqd.categorias)


def ligar_pastas_internas(coletores: list[Coletor]) -> None:
    """O cruzamento sabe se a massa é de exemplo pelas pastas das fontes internas, que a config pode mudar (#20)."""
    pastas = {c.fonte_id: c.pasta() for c in coletores if isinstance(c, ColetorArquivos)}
    for coletor in coletores:
        if isinstance(coletor, ColetorCruzamento):
            coletor.pastas = dict(pastas)


def ligar_mapa(coletores: list[Coletor], config: Config) -> None:
    """O diretório e o catálogo interno reconstroem o mapa de domínios e responsáveis das rotas no fim da coleta
    (#55), com os domínios de `config/dominios.yaml` e os responsáveis da config do catálogo interno."""
    alvos = [c for c in coletores if isinstance(c, ColetorDiretorio | ColetorCatalogoInterno)]
    if alvos:
        reconstruir = ligador(carregar_dominios(), responsaveis_da_config(config))
        for coletor in alvos:
            coletor.mapa = reconstruir
