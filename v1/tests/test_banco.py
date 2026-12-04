"""#2: migrações, seed idempotente, separação de exemplo e consultas básicas."""

from __future__ import annotations

import pytest

import sentinela.banco as banco
from sentinela.banco import criar_banco, migrar
from sentinela.seed import limpar_exemplos, semear_base, semear_exemplos

TABELAS = {"fonte", "metrica_fonte", "coleta", "pendencia", "incidente", "problema", "acao_manual", "regra_risco",
           "regra_triagem", "risco", "risco_ligacao", "evento"}


def _contagens(conn) -> dict[str, int]:
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in sorted(TABELAS)}


def test_cria_do_zero_e_aplica_migracoes(caminho_db):
    conn = criar_banco(caminho_db, do_zero=True)
    tabelas = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
    assert TABELAS | {"migracao"} <= tabelas
    assert not tabelas & {"problema_resumo", "regra_classificacao"}  # #32
    assert migrar(conn) == []
    conn.close()

    conn = criar_banco(caminho_db, do_zero=True)
    assert conn.execute("SELECT count(*) FROM fonte").fetchone()[0] == 0
    conn.close()


def test_seed_base_traz_fontes_regras_e_pendencias(conn):
    fontes = {r["id"]: r for r in conn.execute("SELECT * FROM fonte")}
    assert len(fontes) == 20
    assert fontes["portal_dados"]["origem_conhecida"] == 1  # #31
    assert fontes["pcm"]["origem_conhecida"] == 1  # #12
    assert fontes["iqd"]["origem_conhecida"] == 1  # #14
    assert fontes["catalogo_openapi"]["origem_conhecida"] == 1
    assert {r[0] for r in conn.execute("SELECT gatilho FROM regra_risco WHERE ativa = 1")} == {
        "antigo", "grande", "reincidente"}
    assert conn.execute("SELECT count(*) FROM pendencia WHERE status = 'aberta'").fetchone()[0] == 0  # #10


def test_seed_e_idempotente(conn, config):
    semear_exemplos(conn, config)
    primeira = _contagens(conn)
    semear_base(conn, config)
    semear_exemplos(conn, config)
    assert _contagens(conn) == primeira


def test_seed_preserva_calibracao_das_regras(conn, config):
    conn.execute("UPDATE regra_risco SET parametros = '{\"dias\": 45}' WHERE nome = 'risco_problema_antigo'")
    conn.commit()
    semear_base(conn, config)
    parametros = conn.execute("SELECT parametros FROM regra_risco WHERE nome = 'risco_problema_antigo'").fetchone()[0]
    assert parametros == '{"dias": 45}'


def test_exemplos_marcados_e_removiveis_sem_tocar_dado_real(conn, config):
    semear_exemplos(conn, config)
    conn.execute(
        "INSERT INTO coleta (fonte_id, iniciada_em, status, exemplo) VALUES ('mqd', '2026-11-01T00:00:00Z', 'sucesso', 0)"
    )
    conn.commit()
    for tabela in ("incidente", "problema", "metrica_fonte", "coleta"):
        assert conn.execute(f"SELECT count(*) FROM {tabela} WHERE exemplo = 1").fetchone()[0] > 0
    limpar_exemplos(conn)
    for tabela in ("incidente", "problema", "metrica_fonte"):
        assert conn.execute(f"SELECT count(*) FROM {tabela}").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM coleta").fetchone()[0] == 1


def test_consultas_basicas(conn, config):
    semear_exemplos(conn, config)
    abertos = dict(conn.execute(
        "SELECT origem, count(*) FROM problema WHERE status = 'aberto' GROUP BY origem"
    ).fetchall())
    assert abertos["mqd"] > 0

    recentes = conn.execute(
        "SELECT m.fonte_id, m.completude FROM metrica_fonte m "
        "WHERE m.id = (SELECT id FROM metrica_fonte m2 WHERE m2.fonte_id = m.fonte_id "
        "              ORDER BY calculada_em DESC, id DESC LIMIT 1)"
    ).fetchall()
    fontes = {r["fonte_id"] for r in recentes}
    assert {"catalogo_openapi", "mqd", "service_desk"} <= fontes
    assert not fontes & {"pcm", "iqd", "portal_dados", "desconformidades", "planos_adequacao", "certificacoes",
                         "historico_chamados"}


def test_migracao_0025_apaga_os_grupos_antigos_e_cria_as_entidades(caminho_db, monkeypatch):
    """#32: os grupos de antes são apagados (a sync nova refaz os reais) e as tabelas novas nascem vazias."""
    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0025"])
    conn = criar_banco(caminho_db, do_zero=True)
    momento = "2026-11-01T00:00:00Z"
    conn.execute("INSERT INTO problema (chave, origem, rota, tipo, descricao, aberto_em, criado_em, atualizado_em) "
                 "VALUES ('mqd|/x|erro', 'mqd', '/x', 'erro', 'Falha fictícia', ?, ?, ?)", (momento, momento, momento))
    conn.execute("INSERT INTO fonte (id, nome, tipo, origem_conhecida, ativa, ordem) "
                 "VALUES ('mqd', 'MQD', 'interna', 1, 1, 1)")
    conn.execute("INSERT INTO metrica_fonte (fonte_id, calculada_em, aderencia_tipo, problemas_abertos, riscos_abertos) "
                 "VALUES ('mqd', ?, 'contagem', 1, 0)", (momento,))
    conn.commit()

    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: todas)
    assert "0025_entidades_nucleo" in migrar(conn)
    for tabela in ("problema", "incidente", "acao_manual", "risco", "regra_triagem", "evento"):
        assert conn.execute(f"SELECT count(*) FROM {tabela}").fetchone()[0] == 0
    assert conn.execute("SELECT a_triar FROM metrica_fonte").fetchone()[0] == 0  # a métrica antiga fica
    conn.close()


def test_migracao_0026_renomeia_a_marcacao_do_grupo_e_preserva_o_diretorio(caminho_db, monkeypatch):
    """#41: o banco criado com o nome antigo da coluna (simulado aqui) passa a ter eh_dream_bank, com os dados, as
    referências entre participante, marca e endpoint e as chaves estrangeiras ligadas depois."""
    todas = banco._arquivos_migracao()
    antigas = [(versao, sql.replace("eh_dream_bank", "eh_grupo_antigo")) if versao.startswith("0003") else (versao, sql)
               for versao, sql in todas if versao < "0026"]
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: antigas)
    conn = criar_banco(caminho_db, do_zero=True)
    momento = "2026-11-01T00:00:00Z"
    conn.execute("INSERT INTO participante (id, nome, cnpj, eh_grupo_antigo, hash, criado_em, atualizado_em) "
                 "VALUES ('org-1', 'Banco Fictício', '11222333000100', 1, 'h', ?, ?)", (momento, momento))
    conn.execute("INSERT INTO marca (id, participante_id, nome, eh_grupo_antigo, atualizado_em) "
                 "VALUES ('as-1', 'org-1', 'Marca Fictícia', 1, ?)", (momento,))
    conn.execute("INSERT INTO marca_endpoint (marca_id, api_resource_id, familia_api, url) "
                 "VALUES ('as-1', 'r-1', 'accounts', 'https://exemplo.invalid/accounts')")
    conn.commit()

    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: todas)
    assert migrar(conn)[0] == "0026_diretorio_dream_bank"
    assert conn.execute("SELECT eh_dream_bank, nome FROM participante").fetchone()[:] == (1, "Banco Fictício")
    assert conn.execute("SELECT eh_dream_bank, participante_id FROM marca").fetchone()[:] == (1, "org-1")
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    indices = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"ix_participante_dream_bank", "ix_marca_participante"} <= indices
    assert not [i for i in indices if "antigo" in i]
    conn.close()


def test_migracao_que_deixa_chave_estrangeira_sem_par_e_desfeita(caminho_db, monkeypatch):
    todas = banco._arquivos_migracao()
    conn = criar_banco(caminho_db, do_zero=True)
    quebrada = ("9999_quebrada", "INSERT INTO marca (id, participante_id, nome, atualizado_em) "
                                 "VALUES ('as-x', 'org-inexistente', 'X', '2026-11-01T00:00:00Z');")
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: todas + [quebrada])
    with pytest.raises(banco.sqlite3.IntegrityError, match="9999_quebrada"):
        migrar(conn)
    assert conn.execute("SELECT count(*) FROM marca").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM migracao WHERE versao = '9999_quebrada'").fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.close()


def test_migracao_0027_resolve_a_pendencia_do_anexo_de_mqd_e_fvp(caminho_db, monkeypatch):
    """#10: o formato do anexo foi visto com os anexos reais; a pendência aberta é resolvida, e as outras ficam."""
    todas = banco._arquivos_migracao()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0027"])
    conn = criar_banco(caminho_db, do_zero=True)
    conn.execute("INSERT INTO pendencia (codigo, fonte_id, titulo, criada_em) VALUES "
                 "('anexo_mqd_fvp', NULL, 'Anexo', 'x'), ('outra_fictícia', NULL, 'Outra', 'x')")
    conn.commit()
    monkeypatch.setattr(banco, "_arquivos_migracao", lambda: [m for m in todas if m[0] < "0028"])
    assert migrar(conn) == ["0027_pendencia_anexo_mqd_fvp"]
    assert dict(conn.execute("SELECT codigo, status FROM pendencia").fetchall()) == {
        "anexo_mqd_fvp": "resolvida", "outra_fictícia": "aberta"}
    assert conn.execute("SELECT resolvida_em FROM pendencia WHERE codigo = 'anexo_mqd_fvp'").fetchone()[0]
    conn.close()


def test_grupos_de_exemplo_tem_titulo(conn, config):
    semear_exemplos(conn, config)
    assert conn.execute("SELECT count(*) FROM problema WHERE exemplo = 1").fetchone()[0] > 0
    assert conn.execute("SELECT count(*) FROM problema WHERE exemplo = 1 AND titulo IS NULL").fetchone()[0] == 0
