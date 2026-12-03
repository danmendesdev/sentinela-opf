from __future__ import annotations

import keyring
import pytest
from keyring.backend import KeyringBackend

from quicksight.apoio import PREFIXO_AMBIENTE, conectar


class CofreFalso(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self.valores: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.valores.get((service, username))

    def set_password(self, service, username, password):
        self.valores[(service, username)] = password

    def delete_password(self, service, username):
        self.valores.pop((service, username), None)


@pytest.fixture(autouse=True)
def sem_credencial_no_ambiente(monkeypatch):
    """A suíte nunca lê credencial real: nem do cofre do sistema (ver `cofre`) nem do ambiente."""
    import os
    for nome in list(os.environ):
        if nome.startswith(PREFIXO_AMBIENTE + "QUICKSIGHT"):
            monkeypatch.delenv(nome)


@pytest.fixture
def cofre():
    anterior = keyring.get_keyring()
    falso = CofreFalso()
    keyring.set_keyring(falso)
    yield falso
    keyring.set_keyring(anterior)


@pytest.fixture
def caminho_db(tmp_path):
    return tmp_path / "quicksight.db"


@pytest.fixture
def conn(caminho_db):
    conexao = conectar(caminho_db)
    yield conexao
    conexao.close()
