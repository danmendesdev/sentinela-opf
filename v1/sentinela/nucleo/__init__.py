"""Núcleo: incidentes, problemas e riscos (#32).

Só guarda referências por id ou texto a outros domínios e não importa código de chamado, anexo, informe,
catálogo, diretório, manual nem dos coletores. Os coletores entregam `Deteccao` por `registrar_deteccoes` e
`SinalRisco` por `registrar_sinais`; quem sincroniza roda `avaliar_riscos` no fim.
"""

from sentinela.nucleo.acoes import ErroAcao, listar_acoes
from sentinela.nucleo.motor import (
    Deteccao,
    ResultadoRegistro,
    contar_abertos,
    montar_chave,
    normalizar_momento,
    normalizar_prazo,
    registrar_deteccoes,
)
from sentinela.nucleo.riscos import (
    FORA_DO_MANUAL,
    PARAMETROS_DOS_GATILHOS,
    ErroRegra,
    ResultadoRiscos,
    SinalRisco,
    avaliar_riscos,
    contar_riscos_abertos,
    registrar_sinais,
    validar_parametros,
)

__all__ = [
    "FORA_DO_MANUAL",
    "PARAMETROS_DOS_GATILHOS",
    "Deteccao",
    "ErroAcao",
    "ErroRegra",
    "ResultadoRegistro",
    "ResultadoRiscos",
    "SinalRisco",
    "avaliar_riscos",
    "contar_abertos",
    "contar_riscos_abertos",
    "listar_acoes",
    "montar_chave",
    "normalizar_momento",
    "normalizar_prazo",
    "registrar_deteccoes",
    "registrar_sinais",
    "validar_parametros",
]
