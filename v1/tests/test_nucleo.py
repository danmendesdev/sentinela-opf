"""#32: o motor (incidente, problema automático, fila a triar e regras de triagem) e os riscos (gatilhos, sinais,
aceite e ligações), com massa fictícia."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from sentinela.banco import para_iso
from sentinela.cli import main
from sentinela.nucleo import (
    Deteccao,
    ErroRegra,
    SinalRisco,
    acoes,
    avaliar_riscos,
    contar_abertos,
    contar_riscos_abertos,
    montar_chave,
    registrar_deteccoes,
    registrar_sinais,
    validar_parametros,
)
from sentinela.nucleo.motor import casa_regra

T0 = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)
ESCOPO = "mqd:chamado/9001"
QUEM = {"usuario": "analista.ficticio", "motivo": "Motivo fictício de teste"}


def dia(n: float) -> datetime:
    return T0 + timedelta(days=n)


def d(i: int, origem: str = "mqd", **extra) -> Deteccao:
    return Deteccao(origem=origem, rota=f"/open-banking/api{i}/v2/recurso", tipo="campo_invalido",
                    descricao=f"Falha fictícia {i}", titulo=f"Falha fictícia na api{i}", **extra)


def chamado(n: int, titulo: str, rota: str = "Categoria Fictícia / Sub", **extra) -> tuple[str, list[Deteccao]]:
    """Um chamado fictício do Service Desk, que nasce a triar."""
    deteccao = Deteccao(origem="service_desk", rota=rota, tipo="chamado", nome=titulo, triar=True,
                        referencia=f"chamado:{n}", **extra)
    return f"service_desk:chamado/{n}", [deteccao]


def registrar(conn, escopo: str, deteccoes: list[Deteccao], momento: datetime, exemplo: bool = False):
    return registrar_deteccoes(conn, escopo, deteccoes, agora=momento, exemplo=exemplo)


def problema(conn, deteccao: Deteccao, exemplo: int = 0):
    return conn.execute("SELECT * FROM problema WHERE chave = ? AND exemplo = ?", (deteccao.chave, exemplo)).fetchone()


def incidente(conn, referencia: str):
    return conn.execute("SELECT * FROM incidente WHERE referencia = ? ORDER BY id DESC", (referencia,)).fetchone()


def eventos(conn, alvo_tipo: str, alvo_id: int) -> list[str]:
    return [linha[0] for linha in conn.execute(
        "SELECT tipo FROM evento WHERE alvo_tipo = ? AND alvo_id = ? ORDER BY em, id", (alvo_tipo, alvo_id))]


def risco(conn, item: str, condicao: str, exemplo: int = 0):
    return conn.execute("SELECT * FROM risco WHERE item = ? AND condicao = ? AND exemplo = ?",
                        (item, condicao, exemplo)).fetchone()


def ligados(conn, risco_id: int) -> set[tuple[str, int, str]]:
    return {(linha["alvo_tipo"], linha["alvo_id"], linha["por"]) for linha in conn.execute(
        "SELECT * FROM risco_ligacao WHERE risco_id = ?", (risco_id,))}


# --- motor ---------------------------------------------------------------------------

def test_chave_e_origem_rota_tipo():
    assert montar_chave("mqd", "/a/b", "erro") == "mqd|/a/b|erro"
    with pytest.raises(ValueError):
        montar_chave("mqd", "/a|b", "erro")
    with pytest.raises(ValueError):
        montar_chave("", "/a", "erro")


def test_mesma_coleta_duas_vezes_nao_duplica(conn):
    for _ in range(2):
        registrar(conn, ESCOPO, [d(1), d(2)], dia(0))
    assert conn.execute("SELECT count(*) FROM incidente").fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM problema").fetchone()[0] == 2
    assert contar_abertos(conn, "mqd", False) == (2, 0)


def test_incidente_que_some_e_resolvido_e_o_problema_tambem(conn):
    registrar(conn, ESCOPO, [d(1), d(2)], dia(0))
    resultado = registrar(conn, ESCOPO, [d(1)], dia(1))
    assert (resultado.resolvidos, resultado.problemas_resolvidos) == (1, 1)
    assert problema(conn, d(2))["status"] == "resolvido"
    assert eventos(conn, "problema", problema(conn, d(2))["id"]) == ["resolvido"]
    assert problema(conn, d(1))["status"] == "aberto"


def test_problema_reabre_com_incidente_novo_e_a_idade_conta_de_novo(conn):
    registrar(conn, ESCOPO, [d(1, ocorrido_em="2026-10-01")], dia(0))
    assert problema(conn, d(1))["aberto_em"] == "2026-10-01T03:00:00Z"  # 0h em Brasília
    registrar(conn, ESCOPO, [], dia(1))
    resultado = registrar(conn, ESCOPO, [d(1, ocorrido_em="2026-11-02")], dia(2))
    linha = problema(conn, d(1))
    assert resultado.problemas_reabertos == 1
    assert (linha["status"], linha["reincidencias"], linha["aberto_em"]) == ("aberto", 1, "2026-11-02T03:00:00Z")
    assert eventos(conn, "problema", linha["id"]) == ["resolvido", "reaberto"]


def test_escopo_nao_relido_fica_intacto_e_a_mesma_chave_vai_ao_mesmo_problema(conn):
    registrar(conn, "mqd:chamado/1", [d(1)], dia(0))
    registrar(conn, "mqd:chamado/2", [d(1)], dia(1))
    registrar(conn, "mqd:chamado/2", [], dia(2))
    assert conn.execute("SELECT count(*) FROM problema").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM incidente WHERE resolvido_em IS NULL").fetchone()[0] == 1
    assert problema(conn, d(1))["status"] == "aberto"


def test_exemplo_e_real_nunca_se_juntam(conn):
    registrar(conn, ESCOPO, [d(1)], dia(0), exemplo=True)
    registrar(conn, ESCOPO, [d(1)], dia(0))
    assert problema(conn, d(1), 0)["id"] != problema(conn, d(1), 1)["id"]
    assert contar_abertos(conn, "mqd", True) == (1, 0)


def test_prazo_do_problema_e_o_menor_dos_incidentes_abertos(conn, caplog):
    registrar(conn, "mqd:chamado/1", [d(1, prazo_regulatorio="2026-11-20")], dia(0))
    registrar(conn, "mqd:chamado/2", [d(1, prazo_regulatorio="2026-11-10")], dia(0))
    registrar(conn, "mqd:chamado/3", [d(1, prazo_regulatorio="data ruim")], dia(0))
    assert problema(conn, d(1))["prazo_regulatorio"] == "2026-11-11T02:59:59Z"
    registrar(conn, "mqd:chamado/2", [], dia(1))
    assert problema(conn, d(1))["prazo_regulatorio"] == "2026-11-21T02:59:59Z"
    assert "Prazo regulatório inválido ignorado" in caplog.text


def test_nome_e_item_seguem_a_coleta_salvo_o_que_a_pessoa_decidiu(conn):
    registrar(conn, ESCOPO, [d(1, item="2.5")], dia(0))
    linha = problema(conn, d(1))
    assert (linha["titulo"], linha["item"], linha["criado_por"]) == ("Falha fictícia na api1", "2.5", "coleta")
    registrar(conn, ESCOPO, [replace(d(1, item="2.2 II"), titulo="Nome novo da causa")], dia(1))
    assert (problema(conn, d(1))["titulo"], problema(conn, d(1))["item"]) == ("Nome novo da causa", "2.2 II")

    acoes.renomear(conn, linha["id"], "Nome dado à mão", **QUEM, agora=dia(2))
    acoes.definir_item(conn, linha["id"], "2.4", **QUEM, agora=dia(2))
    registrar(conn, ESCOPO, [replace(d(1, item="2.5"), titulo="Outro nome da coleta")], dia(3))
    assert (problema(conn, d(1))["titulo"], problema(conn, d(1))["item"]) == ("Nome dado à mão", "2.4")


def test_chamado_nasce_a_triar_e_conta_na_fila(conn):
    escopo, deteccoes = chamado(1, "Erro fictício no endpoint de contas")
    resultado = registrar(conn, escopo, deteccoes, dia(0))
    linha = incidente(conn, "chamado:1")
    assert (resultado.a_triar, linha["problema_id"], linha["triado_por"]) == (1, None, None)
    assert linha["titulo"] == "Erro fictício no endpoint de contas"
    assert conn.execute("SELECT count(*) FROM problema").fetchone()[0] == 0
    assert contar_abertos(conn, "service_desk", False) == (0, 1)


def test_casa_regra_pelo_texto_e_pela_categoria_sem_caixa():
    assert casa_regra("timeout", None, "Erro de TIMEOUT na API", "Qualquer")
    assert not casa_regra("timeout", None, "Erro de schema", "Qualquer")
    assert casa_regra("timeout", "Categoria / Sub", "timeout", "categoria / sub / Terceiro")
    assert casa_regra("timeout", " categoria/sub ", "timeout", "Categoria / Sub")
    assert not casa_regra("timeout", "Categoria / Sub", "timeout", "Categoria / Subx")
    assert not casa_regra("timeout", "Categoria / Sub", "timeout", "Outra / Sub")


def test_regra_de_triagem_pega_o_chamado_novo_que_casa(conn):
    escopo, deteccoes = chamado(1, "Timeout fictício na API de contas")
    registrar(conn, escopo, deteccoes, dia(0))
    triagem = acoes.triar(conn, [incidente(conn, "chamado:1")["id"]], novo={"titulo": "Timeouts da API", "item": "2.3"},
                          regra={"texto": "timeout", "categoria": "Categoria Fictícia"}, **QUEM, agora=dia(0))
    destino = triagem["problema_id"]

    for n, titulo, rota in ((2, "TIMEOUT fictício em pagamentos", "Categoria Fictícia / Sub"),
                            (3, "Timeout fictício fora da categoria", "Outra Categoria"),
                            (4, "Erro de schema fictício", "Categoria Fictícia / Sub")):
        registrar(conn, *chamado(n, titulo, rota), dia(1))
    assert (incidente(conn, "chamado:2")["problema_id"], incidente(conn, "chamado:2")["triado_por"]) == (destino, "regra")
    assert incidente(conn, "chamado:2")["regra_triagem_id"] == triagem["regra_id"]
    assert incidente(conn, "chamado:3")["problema_id"] is None
    assert incidente(conn, "chamado:4")["problema_id"] is None
    assert contar_abertos(conn, "service_desk", False) == (1, 2)

    acoes.desligar_regra(conn, triagem["regra_id"], **QUEM, agora=dia(2))
    registrar(conn, *chamado(5, "Timeout fictício depois de desligar"), dia(2))
    assert incidente(conn, "chamado:5")["problema_id"] is None
    assert incidente(conn, "chamado:2")["problema_id"] == destino  # desligar não desfaz o que a regra triou


def test_decisao_manual_que_a_coleta_e_a_regra_nao_desfazem(conn):
    registrar(conn, *chamado(1, "Timeout fictício A"), dia(0))
    registrar(conn, *chamado(2, "Timeout fictício B"), dia(0))
    a, b = incidente(conn, "chamado:1")["id"], incidente(conn, "chamado:2")["id"]
    triagem = acoes.triar(conn, [a], novo={"titulo": "Timeouts fictícios"}, regra={"texto": "timeout"}, **QUEM,
                          agora=dia(0))
    assert triagem["pela_regra"] == 1  # a regra nova roda logo na fila
    assert incidente(conn, "chamado:2")["triado_por"] == "regra"

    acoes.tirar_do_problema(conn, b, **QUEM, agora=dia(1))
    registrar(conn, *chamado(2, "Timeout fictício B"), dia(2))
    linha = incidente(conn, "chamado:2")
    assert (linha["problema_id"], linha["triado_por"]) == (None, "manual")

    registrar(conn, *chamado(1, "Timeout fictício A"), dia(2))
    assert incidente(conn, "chamado:1")["problema_id"] == triagem["problema_id"]


def test_problema_fechado_a_mao_reabre_com_incidente_novo(conn):
    registrar(conn, ESCOPO, [d(1)], dia(0))
    linha = problema(conn, d(1))
    acoes.fechar(conn, linha["id"], **QUEM, agora=dia(1))
    registrar(conn, ESCOPO, [d(1)], dia(2))
    assert problema(conn, d(1))["status"] == "fechado"  # o mesmo incidente segue aberto: nada chegou
    registrar(conn, ESCOPO, [], dia(3))
    registrar(conn, ESCOPO, [d(1)], dia(4))
    assert problema(conn, d(1))["status"] == "aberto"
    assert eventos(conn, "problema", linha["id"])[-1] == "reaberto"


# --- riscos: gatilhos -----------------------------------------------------------------

def test_problema_antigo_abre_o_risco_do_item_e_resolve_quando_o_problema_resolve(conn):
    registrar(conn, ESCOPO, [d(1, item="2.5", ocorrido_em="2026-09-15")], dia(0))
    registrar(conn, "mqd:chamado/2", [d(2, item="2.5")], dia(0))
    avaliar_riscos(conn, agora=dia(0))
    linha = risco(conn, "2.5", "problema")
    assert (linha["status"], linha["titulo"], linha["gravidade"]) == (
        "aberto", "Problemas antigos, grandes ou reincidentes", "atencao")
    assert linha["descricao"] == "1 aberto há 30 dias ou mais"
    assert ligados(conn, linha["id"]) == {("problema", problema(conn, d(1))["id"], "regra")}

    registrar(conn, ESCOPO, [], dia(1))
    avaliar_riscos(conn, agora=dia(1))
    assert risco(conn, "2.5", "problema")["status"] == "resolvido"
    assert len(ligados(conn, linha["id"])) == 1  # o risco resolvido guarda o que o causou por último
    assert eventos(conn, "risco", linha["id"]) == ["aberto", "resolvido"]


def test_problema_grande_e_problema_sem_item_vai_para_fora_do_manual(conn):
    for n in range(10):
        registrar(conn, f"mqd:chamado/{n}", [d(1)], dia(0))
    avaliar_riscos(conn, agora=dia(0))
    linha = risco(conn, "fora_do_manual", "problema")
    assert linha["descricao"] == "1 com 10 ou mais incidentes abertos"
    registrar(conn, "mqd:chamado/0", [], dia(1))
    avaliar_riscos(conn, agora=dia(1))
    assert risco(conn, "fora_do_manual", "problema")["status"] == "resolvido"


def test_problema_reincidente_na_janela(conn):
    for n in range(5):
        registrar(conn, ESCOPO, [] if n % 2 else [d(1, item="2.2 II")], dia(n))
    avaliar_riscos(conn, agora=dia(4))
    assert risco(conn, "2.2 II", "problema")["descricao"] == "1 reaberto 2 vezes ou mais em 30 dias"
    registrar(conn, ESCOPO, [], dia(5))
    registrar(conn, ESCOPO, [d(1, item="2.2 II")], dia(40))
    avaliar_riscos(conn, agora=dia(40))  # só uma reabertura na janela, e a idade conta de novo
    assert risco(conn, "2.2 II", "problema")["status"] == "resolvido"


def test_parametros_da_regra_e_regra_inativa_mudam_a_avaliacao(conn, caplog):
    registrar(conn, ESCOPO, [d(1, item="2.5", ocorrido_em="2026-10-20")], dia(0))
    avaliar_riscos(conn, agora=dia(0))
    assert risco(conn, "2.5", "problema") is None  # 12 dias
    conn.execute("UPDATE regra_risco SET parametros = '{\"dias\": 10, \"origens\": [\"mqd\"]}' "
                 "WHERE gatilho = 'antigo'")
    avaliar_riscos(conn, agora=dia(0))
    assert risco(conn, "2.5", "problema")["status"] == "aberto"
    conn.execute("UPDATE regra_risco SET ativa = 0 WHERE gatilho = 'antigo'")
    avaliar_riscos(conn, agora=dia(0))
    assert risco(conn, "2.5", "problema")["status"] == "resolvido"
    conn.execute("UPDATE regra_risco SET ativa = 1, parametros = '{\"dias\": \"dez\"}' WHERE gatilho = 'antigo'")
    avaliar_riscos(conn, agora=dia(0))
    assert "Regra 'risco_problema_antigo' ignorada" in caplog.text


def test_validar_parametros_confere_nomes_tipos_e_preenche_padroes():
    assert validar_parametros("antigo", {}) == {"dias": 30}
    assert validar_parametros("reincidente", {"reaberturas": 3, "tipos": ["chamado"]}) == {
        "reaberturas": 3, "janela_dias": 30, "tipos": ["chamado"]}
    for gatilho, parametros, mensagem in (
        ("velho", {}, "gatilho desconhecido"),
        ("antigo", [], "precisam ser um objeto JSON"),
        ("antigo", {"dais": 3}, "parâmetro desconhecido dais"),
        ("antigo", {"dias": 0}, "precisa ser inteiro >= 1"),
        ("grande", {"incidentes_abertos": True}, "precisa ser inteiro >= 1"),
        ("antigo", {"origens": "mqd"}, "precisa ser uma lista de textos"),
    ):
        with pytest.raises(ErroRegra, match=mensagem):
            validar_parametros(gatilho, parametros)


# --- riscos: sinais, aceite e ligações -----------------------------------------------------

def sinal(item: str = "2.5", condicao: str = "veredito", gravidade: str = "nc", marco: str = "2026-10",
          referencias: tuple[str, ...] = ()) -> SinalRisco:
    return SinalRisco(item=item, condicao=condicao, titulo=f"Sinal fictício {condicao} {marco}",
                      descricao="Conta fictícia", gravidade=gravidade, marco=marco, referencias=referencias)


def test_sinal_invalido_e_recusado():
    with pytest.raises(ValueError):
        SinalRisco(item="2.5", condicao="problema", titulo="x")
    with pytest.raises(ValueError):
        SinalRisco(item="2.5", condicao="veredito", titulo="x", gravidade="alta")


def test_sinal_de_veredito_abre_liga_os_problemas_do_item_e_resolve_quando_some(conn):
    registrar(conn, ESCOPO, [d(1, item="2.5"), d(2, item="2.4")], dia(0))
    registrar_sinais(conn, "portal_dados", [sinal()], agora=dia(0))
    avaliar_riscos(conn, agora=dia(0))
    linha = risco(conn, "2.5", "veredito")
    assert (linha["origem"], linha["status"], linha["marco"]) == ("portal_dados", "aberto", "2026-10")
    assert ligados(conn, linha["id"]) == {("problema", problema(conn, d(1))["id"], "regra")}

    registrar_sinais(conn, "portal_dados", [sinal()], agora=dia(1))
    assert conn.execute("SELECT count(*) FROM risco").fetchone()[0] == 1
    registrar_sinais(conn, "iqd", [], agora=dia(1))  # o retrato de outra fonte não mexe neste risco
    assert risco(conn, "2.5", "veredito")["status"] == "aberto"
    registrar_sinais(conn, "portal_dados", [], agora=dia(2))
    assert risco(conn, "2.5", "veredito")["status"] == "resolvido"
    registrar_sinais(conn, "portal_dados", [sinal(marco="2026-11")], agora=dia(3))
    linha = risco(conn, "2.5", "veredito")
    assert (linha["status"], linha["reaberturas"]) == ("aberto", 1)
    assert eventos(conn, "risco", linha["id"]) == ["aberto", "resolvido", "reaberto"]


def test_sinal_de_previa_liga_os_incidentes_pela_referencia_e_fica_o_pior(conn):
    registrar(conn, *chamado(7, "Chamado fictício perto do prazo"), dia(0))
    registrar(conn, *chamado(8, "Outro chamado fictício"), dia(0))
    registrar_sinais(conn, "portal_dados", [
        sinal(condicao="previa", gravidade="atencao", marco="2026-11", referencias=("chamado:8",)),
        sinal(condicao="previa", gravidade="nc", marco="2026-12", referencias=("chamado:7", "chamado:99")),
    ], agora=dia(0))
    avaliar_riscos(conn, agora=dia(0))
    linha = risco(conn, "2.5", "previa")
    assert (linha["gravidade"], linha["marco"], json.loads(linha["referencias"])) == (
        "nc", "2026-12", ["chamado:7", "chamado:99"])
    assert ligados(conn, linha["id"]) == {("incidente", incidente(conn, "chamado:7")["id"], "regra")}
    registrar(conn, "service_desk:chamado/7", [], dia(1))
    avaliar_riscos(conn, agora=dia(1))
    assert ligados(conn, linha["id"]) == set()


def test_aceite_vence_e_o_risco_volta_aos_numeros(conn):
    registrar_sinais(conn, "portal_dados", [sinal()], agora=dia(0))
    linha = risco(conn, "2.5", "veredito")
    assert contar_riscos_abertos(conn, agora=dia(0)) == 1
    acoes.aceitar_risco(conn, linha["id"], "2026-11-20", **QUEM, agora=dia(0))
    assert risco(conn, "2.5", "veredito")["aceito_ate"] == "2026-11-21T02:59:59Z"
    assert contar_riscos_abertos(conn, agora=dia(0)) == 0
    assert contar_riscos_abertos(conn, agora=dia(21)) == 1  # vencido, antes mesmo da próxima avaliação
    avaliar_riscos(conn, agora=dia(21))
    linha = risco(conn, "2.5", "veredito")
    assert (linha["aceito_ate"], linha["aceito_por"]) == (None, None)
    assert eventos(conn, "risco", linha["id"])[-1] == "aceite_vencido"


@pytest.mark.parametrize("novo, eventos_esperados", [
    (sinal(condicao="previa", gravidade="nc", marco="2026-11"), ["piorou", "aceite_encerrado"]),
    (sinal(condicao="previa", gravidade="atencao", marco="2026-12"), ["aceite_encerrado"]),
])
def test_aceite_acaba_quando_piora_ou_muda_o_marco(conn, novo, eventos_esperados):
    registrar_sinais(conn, "portal_dados", [sinal(condicao="previa", gravidade="atencao", marco="2026-11")],
                     agora=dia(0))
    linha = risco(conn, "2.5", "previa")
    acoes.aceitar_risco(conn, linha["id"], "2026-12-20", **QUEM, agora=dia(0))
    registrar_sinais(conn, "portal_dados", [sinal(condicao="previa", gravidade="atencao", marco="2026-11")],
                     agora=dia(1))
    assert risco(conn, "2.5", "previa")["aceito_ate"] is not None  # o mesmo sinal não mexe no aceite
    registrar_sinais(conn, "portal_dados", [novo], agora=dia(2))
    assert risco(conn, "2.5", "previa")["aceito_ate"] is None
    assert eventos(conn, "risco", linha["id"])[1:] == eventos_esperados


def test_contar_riscos_abertos_por_fonte(conn):
    registrar(conn, ESCOPO, [d(1, item="2.5")], dia(0))
    registrar(conn, "fvp:chamado/1", [d(2, origem="fvp", item="2.2 II")], dia(0))
    registrar_sinais(conn, "portal_dados", [sinal()], agora=dia(0))
    avaliar_riscos(conn, agora=dia(0))
    assert contar_riscos_abertos(conn, agora=dia(0)) == 1
    assert contar_riscos_abertos(conn, origem="portal_dados", agora=dia(0)) == 1
    assert contar_riscos_abertos(conn, origem="mqd", agora=dia(0)) == 1  # o problema da fonte está ligado
    assert contar_riscos_abertos(conn, origem="fvp", agora=dia(0)) == 0
    assert contar_riscos_abertos(conn, exemplo=True, agora=dia(0)) == 0


# --- calibração pela linha de comando --------------------------------------------------

def test_comando_regras_lista_e_calibra(conn, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SENTINELA_DATA", str(tmp_path))
    agora = datetime.now(UTC)
    registrar(conn, ESCOPO, [d(1, item="2.5", ocorrido_em=para_iso(agora - timedelta(days=20)))], agora)
    conn.commit()

    assert main(["regras"]) == 0
    saida = capsys.readouterr().out
    assert 'risco_problema_antigo  [ativa]  gatilho antigo  parâmetros {"dias": 30}' in saida
    assert "0 riscos abertos pela condição de problema" in saida

    assert main(["regras", "calibrar", "risco_problema_antigo", "--parametros", '{"dias": 15}']) == 0
    assert 'parâmetros {"dias": 15}. Riscos: 1 abertos e 0 resolvidos agora.' in capsys.readouterr().out
    assert risco(conn, "2.5", "problema")["status"] == "aberto"

    assert main(["regras", "calibrar", "risco_problema_antigo", "--ativar", "--parametros", '{"dias": null}']) == 0
    regra = conn.execute("SELECT * FROM regra_risco WHERE nome = 'risco_problema_antigo'").fetchone()
    assert (regra["ativa"], regra["parametros"]) == (1, "{}")
    assert risco(conn, "2.5", "problema")["status"] == "resolvido"  # 20 dias < 30 do padrão
    capsys.readouterr()

    for argumentos, mensagem in (
        (["regras", "calibrar", "inexistente", "--ativar"], "a regra 'inexistente' não existe"),
        (["regras", "calibrar", "risco_problema_antigo"], "informe --parametros, --ativar ou --desativar"),
        (["regras", "calibrar", "risco_problema_antigo", "--parametros", "{dias: 3}"], "não é JSON válido"),
        (["regras", "calibrar", "risco_problema_antigo", "--parametros", "[3]"], "precisa ser um objeto JSON"),
        (["regras", "calibrar", "risco_problema_antigo", "--parametros", '{"dais": 3}'], "parâmetro desconhecido dais"),
    ):
        assert main(argumentos) == 2
        assert mensagem in capsys.readouterr().err
