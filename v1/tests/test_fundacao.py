"""#1: esqueleto, configuração, credenciais, .gitignore e isolamento do núcleo. #41: config local e nomes reais."""

from __future__ import annotations

import ast
import re
import subprocess

import pytest
from fastapi.testclient import TestClient

from sentinela.app import criar_app
from sentinela.config import ErroConfig, carregar_config, carregar_config_local
from sentinela.credenciais import SERVICO, CredencialAusente, obter_credencial
from tests.conftest import CONFIG_REPO, RAIZ

DOMINIOS_PROIBIDOS_NO_NUCLEO = (
    "sentinela.service_desk",
    "sentinela.catalogo_referencias",
    "sentinela.informes",
    "sentinela.diretorio",
    "sentinela.quicksight",
    "sentinela.coleta_metricas",
    "sentinela.coletores",
)


def test_rota_de_saude(caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    resposta = cliente.get("/saude")
    assert resposta.status_code == 200
    assert resposta.json()["status"] == "ok"


def test_config_do_repositorio_carrega_todas_as_fontes():
    config = carregar_config(CONFIG_REPO)
    assert {"catalogo_openapi", "informes", "diretorio", "guia_ux", "service_desk",
            "mqd", "fvp", "pcm", "iqd", "portal_dados", "desconformidades", "planos_adequacao",
            "certificacoes", "historico_chamados"} <= set(config.fontes)
    assert config.fontes["portal_dados"].origem_conhecida is True  # #31
    assert config.fontes["desconformidades"].origem_conhecida is True  # #13
    assert config.fontes["planos_adequacao"].origem_conhecida is True  # #43
    assert config.fontes["certificacoes"].origem_conhecida is True  # #44
    assert config.fontes["historico_chamados"].origem_conhecida is True  # #30
    assert config.fontes["iqd"].origem_conhecida is True
    assert config.fontes["pcm"].origem_conhecida is True
    assert config.fontes["mqd"].origem_conhecida is True
    # #52: a dependência que agrupa a visão operacional; a primeira é o grupo
    origem = {fid: f.depende_de[0] for fid, f in config.fontes.items() if f.depende_de}
    assert origem == {"mqd": "service_desk", "fvp": "service_desk", "pcm": "quicksight", "iqd": "quicksight",
                      "portal_dados": "quicksight", "desconformidades": "quicksight", "planos_adequacao": "quicksight",
                      "certificacoes": "quicksight", "historico_chamados": "quicksight",
                      "dynatrace": "catalogo_interno", "servicenow": "catalogo_interno",
                      "archer": "catalogo_interno", "cruzamento": "catalogo_interno"}  # #20
    assert config.fontes["pcm"].depende_de == ["quicksight", "service_desk"]


def test_resumo_traz_de_quais_fontes_cada_uma_depende(caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    fontes = {f["id"]: f for f in cliente.get("/api/resumo").json()["fontes"]}
    assert fontes["pcm"]["depende_de"] == ["quicksight", "service_desk"]
    assert fontes["mqd"]["depende_de"] == ["service_desk"]
    assert fontes["service_desk"]["depende_de"] == [] and fontes["catalogo_openapi"]["depende_de"] == []


@pytest.mark.parametrize(
    "conteudo, trecho",
    [
        ("fontes:\n  x:\n    nome: X\n    senha: abc\n", "senha"),
        ("fontes:\n  x:\n    nome: X\n    urls:\n      api: http://inseguro\n", "https://"),
        ("fontes:\n  x:\n    nome: X\n    urls:\n      api: https://user:pw@host/x\n", "usuário ou senha"),
        ("fontes:\n  X-1:\n    nome: X\n", "id de fonte inválido"),
        ("fontes:\n  x:\n    nome: X\n    depende_de: [y]\n", "depende de 'y', que não é outra fonte"),
        ("fontes:\n  x:\n    nome: X\n    depende_de: [x]\n", "depende de 'x', que não é outra fonte"),
        ("fontes:\n  x:\n    nome: X\n    depende_de: [y]\n  y:\n    nome: Y\n    depende_de: [z]\n"
         "  z:\n    nome: Z\n", "um nível só"),
        ("fontes:\n  x:\n    nome: X\n    depende_de: [y, y]\n  y:\n    nome: Y\n", "repete uma dependência"),
    ],
)
def test_config_rejeita_segredo_e_url_invalida(tmp_path, conteudo, trecho):
    arquivo = tmp_path / "fontes.yaml"
    arquivo.write_text(conteudo, encoding="utf-8")
    with pytest.raises(ErroConfig, match=trecho):
        carregar_config(arquivo)


def test_config_ausente_tem_mensagem_clara(tmp_path):
    with pytest.raises(ErroConfig, match="não encontrado"):
        carregar_config(tmp_path / "nao_existe.yaml")


def test_config_local_sobrescreve_os_parametros_da_fonte(tmp_path):
    local = tmp_path / "config.local.yaml"
    local.write_text("nomes_reais: [NOME FICTÍCIO]\n"
                     "fontes:\n  iqd:\n    parametros:\n      conglomerado: OUTRO FICTÍCIO S.A.\n", encoding="utf-8")
    base = carregar_config(CONFIG_REPO, caminho_local=tmp_path / "nao_existe.yaml")
    config = carregar_config(CONFIG_REPO, caminho_local=local)
    assert config.fontes["iqd"].parametros["conglomerado"] == "OUTRO FICTÍCIO S.A."
    assert base.fontes["iqd"].parametros["conglomerado"] == "DREAM BANK S.A."  # o Git só tem o fictício
    assert {k: v for k, v in config.fontes["iqd"].parametros.items() if k != "conglomerado"} == {
        k: v for k, v in base.fontes["iqd"].parametros.items() if k != "conglomerado"}
    assert carregar_config_local(local).nomes_reais == ["NOME FICTÍCIO"]


@pytest.mark.parametrize(
    "conteudo, trecho",
    [
        ("fontes:\n  inexistente:\n    parametros:\n      a: 1\n", "fonte 'inexistente', que não existe"),
        ("fontes:\n  iqd:\n    parametros:\n      senha_painel: x\n", "parece um segredo"),
        ("fontes:\n  iqd:\n    urls:\n      a: https://x\n", "Configuração local inválida"),
        ("outra_coisa: 1\n", "Configuração local inválida"),
    ],
)
def test_config_local_recusa_fonte_desconhecida_campo_extra_e_segredo(tmp_path, conteudo, trecho):
    local = tmp_path / "config.local.yaml"
    local.write_text(conteudo, encoding="utf-8")
    with pytest.raises(ErroConfig, match=trecho):
        carregar_config(CONFIG_REPO, caminho_local=local)


def test_fronteira_do_nome_real():
    padrao = re.compile(r"(?<![^\W_])dream(?![^\W_])", re.IGNORECASE)
    assert padrao.search("eh_dream") and padrao.search("Marca Dream.") and padrao.search("(ex.: dream)")
    assert not padrao.search("ádream") and not padrao.search("dreamy") and not padrao.search("dream2")


def test_nenhum_nome_real_em_arquivo_versionado():
    """#41: os nomes de `nomes_reais` da config local de verdade (data/config.local.yaml) não aparecem em nenhum
    arquivo que vai para o Git. Sem a config local, não há o que conferir."""
    nomes = carregar_config_local(RAIZ / "data" / "config.local.yaml").nomes_reais
    if not nomes:
        pytest.skip("sem data/config.local.yaml com nomes_reais")
    # Palavra inteira: letra (com acento) ou dígito colado não conta, mas o "_" separa (pega o nome num identificador).
    padrao = re.compile("|".join(rf"(?<![^\W_]){re.escape(nome)}(?![^\W_])" for nome in nomes), re.IGNORECASE)
    arquivos = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=RAIZ,
                              capture_output=True, check=True).stdout.decode().split("\0")
    achados = []
    for arquivo in filter(None, arquivos):
        caminho = RAIZ / arquivo
        if not caminho.is_file():
            continue
        try:
            texto = caminho.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        achados += [f"{arquivo}:{n}" for n, linha in enumerate(texto.splitlines(), 1) if padrao.search(linha)]
        if padrao.search(arquivo):
            achados.append(f"{arquivo} (no caminho)")
    assert not achados, f"nome real em arquivo versionado: {achados}"


def test_credencial_lida_do_cofre(cofre):
    cofre.set_password(SERVICO, "service_desk", "segredo-de-teste")
    assert obter_credencial("service_desk") == "segredo-de-teste"


def test_credencial_ausente_falha_com_mensagem_clara_sem_valor(cofre):
    with pytest.raises(CredencialAusente) as erro:
        obter_credencial("service_desk")
    mensagem = str(erro.value)
    assert "service_desk" in mensagem
    assert f"keyring set {SERVICO} service_desk" in mensagem


@pytest.mark.parametrize(
    "caminho",
    ["data/sentinela.db", "data/quicksight/pcm/visual/2026-11-16.csv", "data/anexos/104.html",
     "relatorio.csv", "prints/tela.png", ".env", "base.db-wal", "data/config.local.yaml"],
)
def test_arquivos_sensiveis_ficam_fora_do_git(caminho):
    resultado = subprocess.run(
        ["git", "check-ignore", "-q", caminho], cwd=RAIZ, capture_output=True
    )
    assert resultado.returncode == 0, f"{caminho} não está ignorado pelo .gitignore"


def test_massa_de_teste_e_front_nao_sao_ignorados():
    for caminho in ("tests/dados/exemplo.csv", "sentinela/web/icone.png", "docs/imagens/visao-executiva.png"):
        resultado = subprocess.run(["git", "check-ignore", "-q", caminho], cwd=RAIZ)
        assert resultado.returncode == 1, f"{caminho} não deveria ser ignorado"


def test_nucleo_nao_importa_outros_dominios():
    proibidos = []
    for arquivo in (RAIZ / "sentinela" / "nucleo").rglob("*.py"):
        arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
        for no in ast.walk(arvore):
            nomes = []
            if isinstance(no, ast.Import):
                nomes = [a.name for a in no.names]
            elif isinstance(no, ast.ImportFrom) and no.module:
                nomes = [no.module]
            for nome in nomes:
                if nome.startswith(DOMINIOS_PROIBIDOS_NO_NUCLEO):
                    proibidos.append(f"{arquivo.name}: {nome}")
    assert proibidos == []
