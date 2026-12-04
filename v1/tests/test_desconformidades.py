"""O porquê de cada item do Manual de Monitoramento por mês (#13), pelo painel "Área de gestão de desconformidades
2.0" do QuickSight. Massa fictícia: conglomerado, organização, marcas, endpoints e resultados inventados."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from sentinela.app import criar_app
from sentinela.banco import criar_banco
from sentinela.manual.desconformidades import (
    ColetorDesconformidades,
    aba_do_painel,
    item_da_aba,
    itens_possiveis,
    ler_atendimento,
    ler_fvp,
    ler_jornada,
    ler_modalidades,
    ler_publicacao,
)
from sentinela.quicksight.leitura import ErroPainel
from tests.conftest import CONFIG_REPO
from tests.test_iqd import visual
from tests.test_mqd_fvp import abertos, metrica, rodar
from tests.test_pcm import painel

PAINEL = "Área de gestão de desconformidades 2.0"
PAINEL_ID = "00000000-0000-4000-8000-0000000000dd"
CONGLOMERADO = "CONGLOMERADO FICTÍCIO"
VARIANTE = "CONGLOMERADO FICTICIO SA"            # o mesmo conglomerado, escrito de outro jeito
OUTRO = "OUTRO CONGLOMERADO FICTÍCIO"
CONGLOMERADOS = frozenset({CONGLOMERADO.casefold(), VARIANTE.casefold()})
ABAS = {
    "2.2.I": "2.2.I - Publicação de Versões Iniciais de APIs",
    "2.2.II": "2.2.II - Implementação de APIs e Artefatos Associados",
    "2.2.III": "2.2.III - Modalidades de Participação",
    "2.2.IV": "2.2.IV - Retirada das Versões Antigas das APIs",
    "2.3": "2.3 - Atendimento de tickets",
    "2.5": "2.5 - Qualidade dos Dados (IQD)",
    "2.6.I": "2.6.I - Jornada do Cliente",
}
RECURSO_A, RECURSO_B = "/ficticio/v1/recurso-a", "/ficticio/v1/recurso-b"
AUSENTE = "A flag fictícia não está preenchida"
C, NC = "CONFORME", "NÃO CONFORME"


def _csv(cabecalho: str, *linhas: str) -> str:
    return "\n".join([cabecalho, *linhas]) + "\n"


def _mes(mes: str) -> str:
    return f"{mes}-01 00:00:00"


# --- massa: uma aba por item ----------------------------------------------------

def csv_pivo(*meses: tuple[str, str], outro: bool = False) -> str:
    linhas = [f"{CONGLOMERADO},{_mes(mes)},{valor}" for mes, valor in meses]
    if outro:
        linhas.append(f"{OUTRO},{_mes(meses[-1][0])},{C}")
    return _csv("Conglomerado,noncompliance_date,Conta_conformidade_conglomerado (CUSTOM)", *linhas)


DIAS = ("2026-09-29", "2026-09-30", "2026-10-01", "2026-10-02")
# (marca, endpoint, versão) → a situação no Diretório e em produção em cada dia de DIAS
PUBLICACAO = {
    ("MARCA A", RECURSO_A, "1.0.0"): ((C, C), (NC, C), (C, C), (C, C)),
    ("MARCA B", RECURSO_B, "2.0.0"): ((C, C), (C, C), (NC, C), (NC, NC)),
}


def csv_diaria_publicacao(situacoes: dict | None = None) -> str:
    situacoes = PUBLICACAO if situacoes is None else situacoes
    linhas = [f"{CONGLOMERADO},ORGANIZAÇÃO FICTÍCIA,{marca},{endpoint},{versao},{dia} 00:00:00,2026-09-30 00:00:00,"
              f"-,{diretorio},-,{producao},hipótese fictícia,-,-"
              for (marca, endpoint, versao), dias in situacoes.items() for dia, (diretorio, producao) in zip(DIAS, dias)]
    return _csv("Conglomerado,Organização,Marca,Endpoint,Versão,Data de Desconformidade,Publicação Prevista,"
                "Publicada no Diretorio,Status Diretório,Publicada em Produção,Status Ambiente Produtivo,Hipotese,"
                "Evidencia Diretorio,Evidencia Producao", *linhas)


def aba_publicacao(diaria: str | None = None) -> dict[str, tuple[str, str]]:
    aba = ABAS["2.2.I"]
    return {
        "i-pivo": (aba, csv_pivo(("2026-09", C), ("2026-10", NC), outro=True)),
        "i-org": (aba, _csv("Mês Análise,Conglomerado,Organização,Diretório,Ambiente Produtivo,Marco",
                            f"{_mes('2026-09')},{CONGLOMERADO},ORGANIZAÇÃO FICTÍCIA,{C},{C},{C}",
                            f"{_mes('2026-10')},{CONGLOMERADO},ORGANIZAÇÃO FICTÍCIA,{NC},{C},{C}")),
        "i-marco": (aba, _csv("Mês Analise,Data GDC,Conglomerado,Organização,Marco,Agrupamento,Status Conglomerado,"
                              "Status Organização",
                              f"{_mes('2026-10')},2026-10-20 00:00:00,{CONGLOMERADO},ORGANIZAÇÃO FICTÍCIA,Marco 100%,"
                              f"AGRUPAMENTO A,{NC},{NC}",
                              f"{_mes('2026-10')},2026-10-20 00:00:00,{CONGLOMERADO},ORGANIZAÇÃO FICTÍCIA,Marco 100%,"
                              f"AGRUPAMENTO B,{C},{C}")),
        "i-diaria": (aba, diaria if diaria is not None else csv_diaria_publicacao()),
    }


def aba_fvp() -> dict[str, tuple[str, str]]:
    aba = ABAS["2.2.II"]
    return {
        "ii-situacao": (aba, _csv("Conglomerado,dt_reference_month,custom_conformidade_conglomerado (CUSTOM)",
                                  f"{CONGLOMERADO},{_mes('2026-10')},{NC}")),
        "ii-resumo": (aba, _csv("Conglomerado,Mês Analise,Qtd Tickets,Desconformidade,% Fora,Qtde Fora",
                                f"{CONGLOMERADO},{_mes('2026-10')},10,{NC},0.3,3")),
        "ii-chamados": (aba, _csv("Conglomerado,Instituição,Mês Analise,Tipo FVP,Nr. Ticket,Prazo SLA,"
                                  "Data de Encerramento,Fotografia,custom_conformidade_tickets",
                                  f"{CONGLOMERADO},INSTITUIÇÃO FICTÍCIA,{_mes('2026-10')},FVP Aberta,1,"
                                  f"2026-10-10 00:00:00,,2026-11-01 00:00:00,{NC}")),
    }


def aba_modalidades() -> dict[str, tuple[str, str]]:
    aba = ABAS["2.2.III"]
    return {
        "iii-situacao": (aba, _csv("Conglomerado,mes_analise,custom_conformidade_conglomerado (CUSTOM)",
                                   f"{CONGLOMERADO},{_mes('2026-09')},{C}", f"{VARIANTE},{_mes('2026-10')},{NC}")),
        "iii-detalhe": (aba, _csv("Mês análise,Conglomerado,Organização,Marca,Papel,Resultado da verificação,Status",
                                  f"{_mes('2026-09')},{CONGLOMERADO},ORGANIZAÇÃO FICTÍCIA,MARCA A,CONTA,Tudo certo,{C}",
                                  f"{_mes('2026-09')},{CONGLOMERADO},ORGANIZAÇÃO FICTÍCIA,MARCA B,DADOS,{AUSENTE},{NC}",
                                  f"{_mes('2026-10')},{VARIANTE},ORGANIZAÇÃO FICTÍCIA,MARCA A,CONTA,Tudo certo,{C}",
                                  f"{_mes('2026-10')},{VARIANTE},ORGANIZAÇÃO FICTÍCIA,MARCA B,PAGTO,{AUSENTE},{NC}")),
    }


def aba_retirada() -> dict[str, tuple[str, str]]:
    aba = ABAS["2.2.IV"]
    diaria = [f"{CONGLOMERADO},ORGANIZAÇÃO FICTÍCIA,MARCA A,{RECURSO_A},0.9.0,{dia} 00:00:00,2026-01-01 00:00:00,"
              f"Nunca Declarada,{C},Nunca em Produção,{C}" for dia in DIAS[2:]]
    return {
        "iv-pivo": (aba, csv_pivo(("2026-10", NC))),
        "iv-marca": (aba, _csv("Mês análise,Conglomerado,Organização,Marca,Diretório,Ambiente Produtivo",
                               f"{_mes('2026-10')},{CONGLOMERADO},ORGANIZAÇÃO FICTÍCIA,MARCA A,{C},{C}",
                               f"{_mes('2026-10')},{CONGLOMERADO},ORGANIZAÇÃO FICTÍCIA,MARCA B,{NC},{C}")),
        "iv-diaria": (aba, _csv("Conglomerado,Organização,Marca,Endpoint,Versão,Data da Desconformidade,"
                                "Retirada Prevista,Retirada no Diretorio,Status Diretório,Retirada em Produção,"
                                "Status Ambiente Produtivo", *diaria)),
    }


def aba_atendimento(fracao: str = "0.75") -> dict[str, tuple[str, str]]:
    aba = ABAS["2.3"]
    coluna = "Novo_Desconformidade Conglomerado (Superior SLA) (CUSTOM)"
    return {
        "iii3-org": (aba, _csv(f"nm_organisation,dt_reference_month,{coluna}",
                               f"INSTITUIÇÃO FICTÍCIA,{_mes('2026-10')},{C}")),
        "iii3-conglomerado": (aba, _csv(f"nm_conglomerate,dt_reference_month,{coluna}",
                                        f"{CONGLOMERADO},{_mes('2026-10')},{NC}")),
        "iii3-resumo": (aba, _csv("Conglomerado,Mês de Análise,Total acima do Dobro,Desconformidade,% Mês,Qtd Tickets",
                                  f"{CONGLOMERADO},{_mes('2026-10')},2,{NC},{fracao},20")),
    }


def aba_jornada() -> dict[str, tuple[str, str]]:
    aba = ABAS["2.6.I"]
    return {
        "vi-ciclos": (aba, _csv("Ciclo,Conglomerado,dt_analisys_month,Desconformidade Conglomerado (CUSTOM)",
                                f"Ciclo 1,{CONGLOMERADO},{_mes('2026-10')},{C}",
                                f"Ciclo 2,{CONGLOMERADO},{_mes('2026-10')},{NC}")),
        "vi-jornadas": (aba, _csv("Ciclo,Marca,Papel,Segmento,dt_analisys_month,Desconformidade,Qtd Tickets (Fora)",
                                  f"Ciclo 2,MARCA A,Receptora,PF,{_mes('2026-10')},{NC},2",
                                  f"Ciclo 1,MARCA A,Transmissora,PJ,{_mes('2026-10')},{C},0")),
        # A tabela de chamados traz título e analista: nunca é lida.
        "vi-chamados": (aba, _csv("SLA ESTIMADO,Mês Analise,Nr. Ticket,Ciclo,Título,Conglomerado,Marca,Papel,"
                                  "Segmento,Analista UX,Desconformidade",
                                  f"Fora do SLA,{_mes('2026-10')},1,Ciclo 2,Título fictício,{CONGLOMERADO},MARCA A,"
                                  f"Receptora,PF,Pessoa Fictícia,{NC}")),
    }


def visuais_do_painel(**trocas: dict) -> dict[str, tuple[str, str]]:
    return {**aba_publicacao(), **aba_fvp(), **aba_modalidades(), **aba_retirada(), **aba_atendimento(),
            "v-iqd": (ABAS["2.5"], _csv("Instituição,Mês Apuração,Iqa,Status",
                                        f"INSTITUIÇÃO FICTÍCIA,{_mes('2026-10')},0.99,{C}")),
            **aba_jornada(),
            "vii-nova": ("2.7 - Aba nova fictícia", _csv("Conglomerado,Valor", f"{CONGLOMERADO},1")),
            **trocas}


def visuais_da_aba(tmp_path: Path, aba: dict[str, tuple[str, str]]):
    return [visual(tmp_path, visual_id, nome, texto) for visual_id, (nome, texto) in aba.items()]


def motivos(leitura, mes: str) -> list[tuple[str, str | None, str]]:
    return [(m.dimensao, m.situacao, m.texto) for m in leitura.meses[mes].motivos]


# --- unitários ------------------------------------------------------------------

def test_aba_do_painel_e_item_do_manual():
    assert aba_do_painel(ABAS["2.2.I"]) == "2.2.I" and aba_do_painel(ABAS["2.3"]) == "2.3"
    assert aba_do_painel(ABAS["2.6.I"]) == "2.6.I" and aba_do_painel("2.2.iv: Retirada") == "2.2.IV"
    assert aba_do_painel("Sobre o painel") is None and aba_do_painel(None) is None
    assert itens_possiveis("2.2.IV") == ("2.2 IV", "2.2.4") and itens_possiveis("2.3") == ("2.3",)
    # O painel escreve o 2.6.1 como "2.6.I": vale a grafia que o veredito conhece; sem nenhuma, a romana.
    assert item_da_aba("2.6.I", {"2.6.1", "2.3"}) == "2.6.1" and item_da_aba("2.6.I", set()) == "2.6 I"
    assert item_da_aba("2.2.I", {"2.2 I"}) == "2.2 I"


def test_publicacao_conta_as_versoes_fora_do_prazo_e_deixa_em_aberto_as_do_ultimo_dia(tmp_path):
    leitura = ler_publicacao(visuais_da_aba(tmp_path, aba_publicacao()), CONGLOMERADOS)
    assert {mes: dados.situacao for mes, dados in leitura.meses.items()} == {"2026-09": "C", "2026-10": "NC"}
    assert (leitura.outros_conglomerados, leitura.nao_entendidas) == (1, 0)
    assert motivos(leitura, "2026-10") == [
        ("Diretório", "NC", "Diretório: não conforme"),       # uma organização só: sem a lista
        ("Ambiente produtivo", "C", "Ambiente produtivo: conforme"),
        ("Marco", "C", "Marco: conforme"),
        ("Marco", "NC", "Marco 100%: 1 de 2 agrupamentos de APIs não conformes (AGRUPAMENTO A)"),
        ("Diretório", "NC", "1 versão inicial de API fora do prazo de publicação no Diretório em algum dia do mês, "
                            "de 2 acompanhadas"),
        ("Ambiente produtivo", "NC", "1 versão inicial de API fora do prazo de publicação em produção em algum dia "
                                     "do mês, de 2 acompanhadas"),
    ]
    assert motivos(leitura, "2026-09")[-1] == (
        "Diretório", "NC", "1 versão inicial de API fora do prazo de publicação no Diretório em algum dia do mês, "
                           "de 2 acompanhadas")
    # A MARCA A voltou ao prazo; a MARCA B está fora no último dia: no Diretório desde 01/10, em produção desde 02/10.
    em_aberto = {(a.tipo, a.marca): a for a in leitura.em_aberto}
    assert set(em_aberto) == {("publicacao_diretorio", "MARCA B"), ("publicacao_producao", "MARCA B")}
    diretorio = em_aberto[("publicacao_diretorio", "MARCA B")]
    assert (diretorio.rota, diretorio.desde, diretorio.prazo) == (RECURSO_B, "2026-10-01", "2026-09-30")
    assert diretorio.titulo == f"{RECURSO_B}: versão inicial de API fora do prazo de publicação no Diretório"
    assert diretorio.nome == f"{RECURSO_B} 2.0.0 (MARCA B): fora do prazo de publicação no Diretório"
    assert em_aberto[("publicacao_producao", "MARCA B")].desde == "2026-10-02"


def test_tabela_diaria_sem_atraso_vira_motivo_conforme_e_linha_ruim_conta(tmp_path):
    todas_no_prazo = {chave: ((C, C),) * 4 for chave in PUBLICACAO}
    diaria = csv_diaria_publicacao(todas_no_prazo) + f"{CONGLOMERADO},ORG,MARCA A,{RECURSO_A},1.0.0,sem data,,-,{C},-,{C},-,-,-\n"
    leitura = ler_publicacao(visuais_da_aba(tmp_path, aba_publicacao(diaria)), CONGLOMERADOS)
    assert leitura.em_aberto == [] and leitura.nao_entendidas == 1
    assert motivos(leitura, "2026-10")[-1] == (
        "Tabela diária", "C", "2 versões iniciais de API acompanhadas, nenhuma fora do prazo de publicação no "
                              "Diretório nem em produção")


def test_conglomerado_ausente_e_visual_que_falta_sao_erro_da_aba(tmp_path):
    aba = aba_publicacao()
    aba["i-pivo"] = (ABAS["2.2.I"], _csv("Conglomerado,noncompliance_date,Conta_conformidade_conglomerado (CUSTOM)",
                                         f"{OUTRO},{_mes('2026-10')},{C}"))
    with pytest.raises(ErroPainel, match="nenhum dos conglomerados configurados aparece"):
        ler_publicacao(visuais_da_aba(tmp_path, aba), CONGLOMERADOS)
    aba = aba_publicacao()
    del aba["i-marco"]
    with pytest.raises(ErroPainel, match="a aba não tem o visual do marco"):
        ler_publicacao(visuais_da_aba(tmp_path, aba), CONGLOMERADOS)


def test_modalidades_aceitam_as_grafias_do_conglomerado_e_deixam_em_aberto_o_ultimo_mes(tmp_path):
    leitura = ler_modalidades(visuais_da_aba(tmp_path, aba_modalidades()), CONGLOMERADOS)
    assert {mes: dados.situacao for mes, dados in leitura.meses.items()} == {"2026-09": "C", "2026-10": "NC"}
    assert motivos(leitura, "2026-10") == [("Verificações", "NC", "2 verificações de modalidade, 1 não conforme"),
                                           ("Modalidade", "NC", f"MARCA B · PAGTO: {AUSENTE}")]
    # O não conforme de 09/2026 fica só como motivo; o do último mês vira incidente, pela causa.
    (aberto,) = leitura.em_aberto
    assert (aberto.tipo, aberto.rota, aberto.marca, aberto.desde) == ("modalidade", AUSENTE, "MARCA B", "2026-10-01")
    assert aberto.titulo == f"Modalidade de participação: {AUSENTE}"
    # Só com a grafia principal, as linhas da outra grafia ficam de fora e são contadas.
    so_uma = ler_modalidades(visuais_da_aba(tmp_path, aba_modalidades()), frozenset({CONGLOMERADO.casefold()}))
    assert set(so_uma.meses) == {"2026-09"} and so_uma.outros_conglomerados == 3


def test_chamados_do_fvp_e_do_atendimento(tmp_path):
    fvp = ler_fvp(visuais_da_aba(tmp_path, aba_fvp()), CONGLOMERADOS)
    assert motivos(fvp, "2026-10") == [("Chamados de FVP", "NC", "10 chamados de FVP no mês, 3 fora do prazo (30%)")]
    assert {v.id for v in fvp.visuais} == {"ii-situacao", "ii-resumo"}      # a tabela de chamados não é lida
    atendimento = ler_atendimento(visuais_da_aba(tmp_path, aba_atendimento()), CONGLOMERADOS)
    # Entre a situação por conglomerado e a por instituição, vale a do conglomerado.
    assert atendimento.meses["2026-10"].situacao == "NC"
    assert motivos(atendimento, "2026-10") == [
        ("Chamados", "NC", "20 chamados no mês, 75% dentro do SLA e 2 acima do dobro do prazo")]
    with pytest.raises(ErroPainel, match="percentual fora de 0 a 1"):
        ler_atendimento(visuais_da_aba(tmp_path, aba_atendimento("75")), CONGLOMERADOS)


def test_jornada_por_ciclo_sem_a_tabela_de_chamados(tmp_path):
    leitura = ler_jornada(visuais_da_aba(tmp_path, aba_jornada()), CONGLOMERADOS)
    assert leitura.meses["2026-10"].situacao == "NC"
    assert motivos(leitura, "2026-10") == [
        ("Ciclo", "C", "Ciclo 1: conforme"), ("Ciclo", "NC", "Ciclo 2: não conforme"),
        ("Jornadas", "NC", "2 jornadas avaliadas (ciclo, marca, papel e segmento), 1 não conforme"),
        ("Jornada", "NC", "Ciclo 2 · MARCA A · Receptora PF: 2 chamados fora do prazo")]
    assert {v.id for v in leitura.visuais} == {"vi-ciclos", "vi-jornadas"}
    assert leitura.em_aberto == []


def test_parametros_sao_validados(config):
    fonte = config.fontes["desconformidades"]
    for errado in ({"conglomerados": []}, {"conglomerados": [""]}, {"senha": "x"}, {"meses_aderencia": 0}):
        with pytest.raises(ValidationError):
            ColetorDesconformidades("desconformidades", fonte.model_copy(update={
                "parametros": {**fonte.parametros, **errado}}))


# --- integrados: SQLite e API ---------------------------------------------------

@pytest.fixture
def dados(tmp_path):
    pasta = tmp_path / "dados"
    pasta.mkdir()
    return pasta


def coletor(config, dados) -> ColetorDesconformidades:
    fonte = config.fontes["desconformidades"]
    fonte = fonte.model_copy(update={"parametros": {**fonte.parametros, "conglomerados": [CONGLOMERADO, VARIANTE]}})
    return ColetorDesconformidades("desconformidades", fonte, diretorio=dados)


def veredito(conn, vereditos: dict[tuple[str, str], str]) -> None:
    """Os itens e o veredito oficial (#31), como a fonte portal_dados grava."""
    for item in ("2.2 I", "2.2 II", "2.2 III", "2.2 IV", "2.3", "2.6.1"):
        conn.execute("INSERT INTO item_manual (codigo, nome, escopo, situacao_atual, atualizado_em) "
                     "VALUES (?, ?, 'Governança', 'NC', '2026-11-17T10:00:00Z')", (item, f"Nome fictício {item}"))
    conn.executemany("INSERT INTO veredito_mensal (item, mes, conglomerado, situacao, lido_em) "
                     "VALUES (?, ?, ?, ?, '2026-11-17T10:00:00Z')",
                     [(item, mes, CONGLOMERADO, valor) for (item, mes), valor in vereditos.items()])
    conn.commit()


def detalhes(conn) -> dict:
    return json.loads(metrica(conn, "desconformidades")["detalhes"])


def test_coletor_grava_o_porque_confere_o_veredito_e_abre_os_incidentes(conn, config, dados):
    veredito(conn, {("2.2 I", "2026-10"): "NC", ("2.2 I", "2026-09"): "C", ("2.3", "2026-10"): "C"})
    painel(conn, dados, visuais_do_painel(), nome=PAINEL, dashboard=PAINEL_ID)
    rodar(conn, coletor(config, dados))

    meses = {(linha["item"], linha["mes"]): linha for linha in conn.execute("SELECT * FROM desconformidade_mensal")}
    assert set(meses) == {("2.2 I", "2026-09"), ("2.2 I", "2026-10"), ("2.2 II", "2026-10"), ("2.2 III", "2026-09"),
                          ("2.2 III", "2026-10"), ("2.2 IV", "2026-10"), ("2.3", "2026-10"), ("2.6.1", "2026-10")}
    assert meses[("2.6.1", "2026-10")]["aba"] == "2.6.I"                     # a grafia que o veredito conhece
    assert json.loads(meses[("2.2 II", "2026-10")]["motivos"]) == [
        {"dimensao": "Chamados de FVP", "situacao": "NC", "texto": "10 chamados de FVP no mês, 3 fora do prazo (30%)"}]

    incidentes = {(linha["tipo"], linha["marca"]): linha for linha in abertos(conn, "desconformidades")}
    assert set(incidentes) == {("publicacao_diretorio", "MARCA B"), ("publicacao_producao", "MARCA B"),
                               ("modalidade", "MARCA B")}
    diretorio = incidentes[("publicacao_diretorio", "MARCA B")]
    # O dia de Brasília vai em UTC: o começo dele, e o prazo até o fim do dia.
    assert (diretorio["item"], diretorio["ocorrido_em"], diretorio["prazo_regulatorio"]) == (
        "2.2 I", "2026-10-01T03:00:00Z", "2026-10-01T02:59:59Z")
    assert (diretorio["escopo"], diretorio["evidencia_id"]) == ("desconformidades:quicksight/2.2.I",
                                                                 f"{PAINEL_ID}/i-diaria")
    assert incidentes[("modalidade", "MARCA B")]["item"] == "2.2 III"
    problema = conn.execute("SELECT * FROM problema WHERE id = ?", (diretorio["problema_id"],)).fetchone()
    assert (problema["item"], problema["titulo"]) == (
        "2.2 I", f"{RECURSO_B}: versão inicial de API fora do prazo de publicação no Diretório")

    linha = metrica(conn, "desconformidades")
    assert (linha["completude"], linha["completude_numerador"], linha["completude_denominador"]) == (1.0, 6, 6)
    assert linha["aderencia"] == pytest.approx(2 / 8)          # 2.2 I e 2.2 III em 09/2026 conformes
    corpo = detalhes(conn)
    assert corpo["lacunas"] == []
    assert corpo["conferencia_veredito"] == {"conferidos": 3, "divergentes": 1}
    assert corpo["avisos"] == [
        "Aba 2.2.I do painel: 1 linha de outro conglomerado de fora; se for o Dream Bank escrito de outro jeito, "
        "inclua o nome em parametros.conglomerados",
        'A aba "2.7 - Aba nova fictícia" do painel não é lida pelo Sentinela',
        "1 mês do painel diverge do veredito oficial (item e mês)",
        "Item 2.3 em 10/2026: não conforme no painel e conforme no veredito"]
    assert corpo["observacoes"][0].startswith("Aba 2.5 não lida aqui: o IQD e o IQF ficam com a fonte IQD")
    assert "Painel de 10/2026: 0 de 6 itens conformes; não conformes: 2.2 I, 2.2 II, 2.2 III, 2.2 IV, 2.3, 2.6.1" \
        in corpo["observacoes"]

    # A MARCA B volta ao prazo no último dia: o retrato da aba resolve os incidentes dela; os outros ficam.
    todas_no_prazo = {chave: ((C, C),) * 4 for chave in PUBLICACAO}
    painel(conn, dados, visuais_do_painel(**{"i-diaria": (ABAS["2.2.I"], csv_diaria_publicacao(todas_no_prazo))}),
           nome=PAINEL, dashboard=PAINEL_ID)
    rodar(conn, coletor(config, dados))
    assert {(linha["tipo"], linha["marca"]) for linha in abertos(conn, "desconformidades")} == {("modalidade", "MARCA B")}

    # A aba que não dá para ler vira lacuna; os meses e os incidentes dela ficam.
    sem_detalhe = {chave: valor for chave, valor in visuais_do_painel().items() if chave != "iii-detalhe"}
    painel(conn, dados, sem_detalhe, nome=PAINEL, dashboard=PAINEL_ID)
    rodar(conn, coletor(config, dados))
    assert {(linha["tipo"], linha["marca"]) for linha in abertos(conn, "desconformidades")} == {
        ("modalidade", "MARCA B"), ("publicacao_diretorio", "MARCA B"), ("publicacao_producao", "MARCA B")}
    assert detalhes(conn)["lacunas"] == ["Aba 2.2.III do painel: a aba não tem o visual das verificações por marca e "
                                         "papel"]
    assert metrica(conn, "desconformidades")["completude"] == pytest.approx(5 / 6)
    assert conn.execute("SELECT count(*) FROM desconformidade_mensal WHERE item = '2.2 III'").fetchone()[0] == 2


def versoes(conn) -> list[tuple]:
    return [tuple(linha) for linha in conn.execute(
        "SELECT item, marca, endpoint, versao, prevista, diretorio, producao, dia, dashboard_id "
        "FROM desconformidade_versao ORDER BY item, marca")]


def test_coletor_guarda_as_versoes_do_ultimo_dia_da_tabela_diaria(conn, config, dados):
    painel(conn, dados, visuais_do_painel(), nome=PAINEL, dashboard=PAINEL_ID)
    rodar(conn, coletor(config, dados))
    # #37: só o último dia (02/10), com a situação dele, para a prévia conferir com o diretório.
    assert versoes(conn) == [
        ("2.2 I", "MARCA A", RECURSO_A, "1.0.0", "2026-09-30", "C", "C", "2026-10-02", PAINEL_ID),
        ("2.2 I", "MARCA B", RECURSO_B, "2.0.0", "2026-09-30", "NC", "NC", "2026-10-02", PAINEL_ID),
        ("2.2 IV", "MARCA A", RECURSO_A, "0.9.0", "2026-01-01", "C", "C", "2026-10-02", PAINEL_ID)]

    # A releitura troca as versões do item; a aba que não deu para ler deixa as dela como estavam.
    so_a = {chave: dias for chave, dias in PUBLICACAO.items() if chave[0] == "MARCA A"}
    trocas = {"i-diaria": (ABAS["2.2.I"], csv_diaria_publicacao(so_a))}
    sem_retirada = {chave: valor for chave, valor in visuais_do_painel(**trocas).items() if chave != "iv-diaria"}
    painel(conn, dados, sem_retirada, nome=PAINEL, dashboard=PAINEL_ID)
    rodar(conn, coletor(config, dados))
    assert [linha[:4] for linha in versoes(conn)] == [("2.2 I", "MARCA A", RECURSO_A, "1.0.0"),
                                                      ("2.2 IV", "MARCA A", RECURSO_A, "0.9.0")]


def test_sem_o_painel_todas_as_abas_viram_lacuna(conn, config, dados):
    rodar(conn, coletor(config, dados))
    corpo = detalhes(conn)
    assert len(corpo["lacunas"]) == 6 and all("ainda não apareceu na lista do QuickSight" in texto
                                              for texto in corpo["lacunas"])
    assert metrica(conn, "desconformidades")["completude"] == 0


def test_api_do_item_do_manual(conn, config, dados, caminho_db):
    cliente = TestClient(criar_app(banco=caminho_db, config=CONFIG_REPO))
    resposta = cliente.get("/api/manual/2.2 I")
    assert (resposta.status_code, resposta.json()["detail"]) == (
        404, "O item 2.2 I do Manual de Monitoramento não existe.")

    veredito(conn, {("2.2 I", "2026-08"): "C", ("2.2 I", "2026-10"): "NC"})
    conn.execute("INSERT INTO previa_item (item, mes, situacao, motivo, calculado_em) "
                 "VALUES ('2.2 I', '2026-11', 'sem', 'Motivo fictício', '2026-11-17T12:00:00Z')")
    painel(conn, dados, visuais_do_painel(), nome=PAINEL, dashboard=PAINEL_ID)
    rodar(conn, coletor(config, dados))
    corpo = cliente.get("/api/manual/2.2%20I").json()
    assert (corpo["codigo"], corpo["nome"], corpo["escopo"], corpo["situacao_atual"]) == (
        "2.2 I", "Nome fictício 2.2 I", "Governança", "NC")
    assert [(m["mes"], m["veredito"], m["painel"]) for m in corpo["meses"]] == [
        ("2026-11", None, None), ("2026-10", "NC", "NC"), ("2026-09", None, "C"), ("2026-08", "C", None)]
    assert corpo["meses"][0]["previa"] == {"situacao": "sem", "motivo": "Motivo fictício"}
    assert corpo["meses"][1]["motivos"][0] == {"dimensao": "Diretório", "situacao": "NC",
                                               "texto": "Diretório: não conforme"}
    assert corpo["meses"][3] == {"mes": "2026-08", "veredito": "C", "painel": None, "motivos": [], "previa": None}
    assert corpo["painel"]["aba"] == ABAS["2.2.I"] and corpo["painel"]["dashboard"] == PAINEL
    assert corpo["painel"]["erro"] is None and corpo["painel"]["exportado_em"] == "2026-11-17T10:00:00Z"
    # Os problemas do Diretório e de produção da MARCA B, com o prazo de publicação vencido, abrem o risco do item.
    assert (corpo["riscos"], corpo["problemas"]) == (1, 2)
    # O item que só o veredito conhece vem sem o painel.
    so_veredito = cliente.get("/api/manual/2.6.1").json()
    assert so_veredito["meses"][0]["painel"] == "NC" and so_veredito["painel"]["aba"] == ABAS["2.6.I"]


def test_banco_novo_ja_nasce_com_as_tabelas_das_desconformidades(tmp_path: Path):
    conn = criar_banco(tmp_path / "novo.db")
    tabelas = {linha[0] for linha in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"desconformidade_mensal", "desconformidade_leitura_painel", "desconformidade_versao"} <= tabelas
    conn.close()
