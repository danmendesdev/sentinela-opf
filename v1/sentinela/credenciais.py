"""Leitura de credenciais do cofre do sistema, na hora da coleta.

No Linux, o `keyring` usa o Secret Service (GNOME Keyring/KWallet) via D-Bus.
A credencial nunca é gravada em arquivo, banco ou log, e a mensagem de erro
nunca inclui o valor.
"""

from __future__ import annotations

import keyring
from keyring.errors import KeyringError

SERVICO = "sentinela-opf"


class CredencialAusente(RuntimeError):
    pass


def obter_credencial(chave: str) -> str:
    try:
        valor = keyring.get_password(SERVICO, chave)
    except KeyringError as erro:
        raise CredencialAusente(
            f"Não foi possível acessar o cofre do sistema para a chave '{chave}' "
            f"({type(erro).__name__}). Confira se o Secret Service está ativo."
        ) from None
    if not valor:
        raise CredencialAusente(
            f"Credencial '{chave}' não encontrada no cofre (serviço '{SERVICO}'). "
            f"Cadastre com: uv run keyring set {SERVICO} {chave}"
        )
    return valor
