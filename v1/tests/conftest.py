from __future__ import annotations

import os
from pathlib import Path

import keyring
import pytest
from keyring.backend import KeyringBackend

from sentinela.banco import criar_banco
from sentinela.config import carregar_config
from sentinela.seed import semear_base

RAIZ = Path(__file__).resolve().parent.parent
CONFIG_REPO = RAIZ / "config" / "fontes.yaml"

# A suíte nunca acessa a rede: a app e os subprocessos usam só os coletores de exemplo.
# Os coletores reais são testados com transporte HTTP simulado (httpx.MockTransport).
os.environ["SENTINELA_SOMENTE_EXEMPLO"] = "1"
# A config local (data/config.local.yaml, com os valores reais da instituição) nunca entra na suíte (#41).
os.environ["SENTINELA_CONFIG_LOCAL"] = os.devnull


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


@pytest.fixture
def cofre():
    anterior = keyring.get_keyring()
    falso = CofreFalso()
    keyring.set_keyring(falso)
    yield falso
    keyring.set_keyring(anterior)


@pytest.fixture
def config():
    return carregar_config(CONFIG_REPO)


@pytest.fixture
def caminho_db(tmp_path):
    return tmp_path / "sentinela.db"


@pytest.fixture
def conn(caminho_db, config):
    conexao = criar_banco(caminho_db)
    semear_base(conexao, config)
    yield conexao
    conexao.close()
