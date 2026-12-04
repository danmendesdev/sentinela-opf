"""#9: coletor do Service Desk (SysAid) contra uma API simulada, com massa fictícia.

O `SysAidFalso` reproduz o que foi conferido na instalação real: login por JSON com
`account_id`, sessão no cookie `JSESSIONID`, listagem paginada com `fields`, detalhe com o
campo `attachments` e download em `/sr/{id}/attachment/{fileId}`.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from sentinela.coleta_metricas.orquestrador import sincronizar
from sentinela.config import FonteConfig, carregar_config
from sentinela.credenciais import SERVICO, obter_credencial
from sentinela.http_publico import ErroFontePublica
from sentinela.service_desk.coletor import (
    TENTATIVAS_MAXIMAS,
    ColetorServiceDesk,
    ErroServiceDesk,
    chamado_aberto,
    legenda_para_iso,
    ler_anexos,
    ler_chamado,
    ms_para_iso,
    nome_seguro,
)

T0 = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)
HOST = "servicedesk.openfinancebrasil.org.br"
USUARIO = "usuario.ficticio"
SENHA = "Senha-Ficticia-#123"


def ms(momento: datetime) -> int:
    return int(momento.timestamp() * 1000)


def item(chave: str, valor, legenda=None) -> dict:
    return {"key": chave, "keyCaption": chave, "value": valor,
            "valueCaption": legenda if legenda is not None else valor}


class SysAidFalso:
    def __init__(self) -> None:
        self.chamados: dict[int, dict] = {}
        self.conteudos: dict[str, bytes] = {}
        self.sessoes: set[str] = set()
        self.logins = 0
        self.requisicoes: list[httpx.Request] = []
        self.expirar_depois_de: int | None = None
        self.anexos_quebrados: set[str] = set()

    def adicionar(self, chamado_id: int, titulo: str, *, alterado: datetime, prazo: datetime | None = None,
                  encerrado: datetime | None = None, status: tuple[int, str] = (6, "ENCAMINHADO N2 ATENDIMENTO"),
                  categoria: str = "Conformidade", subcategoria: str = "FVP", anexos: tuple[str, ...] = ()) -> None:
        self.chamados[chamado_id] = {
            "title": titulo, "status": status, "alterado": alterado, "prazo": prazo, "encerrado": encerrado,
            "categoria": categoria, "subcategoria": subcategoria, "anexos": [],
        }
        for nome in anexos:
            self.anexar(chamado_id, nome, alterar=False)

    def anexar(self, chamado_id: int, nome: str, alterar: bool = True) -> str:
        chamado = self.chamados[chamado_id]
        file_id = f"{chamado_id}{len(chamado['anexos']):03d}_-{len(self.conteudos) + 1}"
        chamado["anexos"].append({"fileId": file_id, "fileName": nome, "realFileName": "2026\\11\\x.dat_",
                                  "chatSessionId": None, "fileDate": "17-11-2026 09:30"})
        self.conteudos[file_id] = f"PK conteúdo fictício de {nome}".encode()
        if alterar:
            chamado["alterado"] += timedelta(minutes=5)
        return file_id

    def _info(self, chamado_id: int, campos: list[str]) -> list[dict]:
        c = self.chamados[chamado_id]
        todos = {
            "title": item("title", c["title"]),
            "status": item("status", c["status"][0], c["status"][1]),
            "sr_type": item("sr_type", 1, "Incidente"),
            "problem_type": item("problem_type", c["categoria"]),
            "problem_sub_type": item("problem_sub_type", c["subcategoria"]),
            "third_level_category": item("third_level_category", "", ""),
            "insert_time": item("insert_time", ms(T0 - timedelta(days=90)), "x"),
            "update_time": item("update_time", ms(c["alterado"]), "x"),
            "due_date": item("due_date", ms(c["prazo"]) if c["prazo"] else None, ""),
            "close_time": item("close_time", ms(c["encerrado"]) if c["encerrado"] else None, ""),
            "attachments": {"key": "attachments", "value": list(c["anexos"]), "valueCaption": None},
            "notes": item("notes", ["Fulano de Tal (17-11-2026): nota com nome de pessoa"], None),
        }
        return [todos[campo] for campo in campos] if campos else list(todos.values())

    def _sr(self, chamado_id: int, campos: list[str]) -> dict:
        return {"id": str(chamado_id), "canUpdate": False, "canDelete": False, "canArchive": False,
                "hasChildren": False, "info": self._info(chamado_id, campos)}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requisicoes.append(request)
        caminho = request.url.path
        if request.url.host != HOST:
            return httpx.Response(404)
        if caminho == "/api/v1/login" and request.method == "POST":
            self.logins += 1
            if json.loads(request.content) == {"account_id": "obkbrasil", "user_name": USUARIO, "password": SENHA}:
                sessao = f"sessao{self.logins}"
                self.sessoes.add(sessao)
                return httpx.Response(200, json={"accountId": "obkbrasil", "sysaid_version": "v24.4.60"},
                                      headers={"set-cookie": f"JSESSIONID={sessao}; Path=/; Secure; HttpOnly"})
            return httpx.Response(401, json={"status": 401, "message": "Usuário ou senha inválidos"})

        cookie = re.search(r"JSESSIONID=(\w+)", request.headers.get("cookie", ""))
        if self.expirar_depois_de is not None:
            self.expirar_depois_de -= 1
            if self.expirar_depois_de < 0:
                self.sessoes.clear()
                self.expirar_depois_de = None
        if not cookie or cookie.group(1) not in self.sessoes:
            return httpx.Response(401, json={"status": 401, "message": "Non authenticated user"})

        params = request.url.params
        campos = [c for c in params.get("fields", "").split(",") if c]
        if caminho == "/api/v1/sr/count":
            return httpx.Response(200, json={"count": len(self.chamados)})
        if caminho == "/api/v1/sr":
            offset, limite = int(params.get("offset", 0)), int(params.get("limit", 500))
            ids = sorted(self.chamados)[offset:offset + limite]
            return httpx.Response(200, json=[self._sr(i, campos) for i in ids])
        if (m := re.fullmatch(r"/api/v1/sr/(\d+)", caminho)) and int(m.group(1)) in self.chamados:
            return httpx.Response(200, json=self._sr(int(m.group(1)), campos))
        if m := re.fullmatch(r"/api/v1/sr/(\d+)/attachment/(.+)", caminho):
            file_id = m.group(2)
            if file_id in self.anexos_quebrados or file_id not in self.conteudos:
                return httpx.Response(404, text="<html>não encontrado</html>", headers={"content-type": "text/html"})
            return httpx.Response(200, content=self.conteudos[file_id],
                                  headers={"content-type": "application/octet-stream",
                                           "content-disposition": "attachment; filename = x.zip"})
        return httpx.Response(200, text="<html>Central de Serviços</html>", headers={"content-type": "text/html"})

    def cliente(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))

    def contar(self, padrao: str) -> int:
        return sum(1 for r in self.requisicoes if re.fullmatch(padrao, r.url.path))


@pytest.fixture
def sysaid():
    falso = SysAidFalso()
    falso.adicionar(104397, "FVP Manual Restrita – Falha na execução da ferramenta", alterado=T0 - timedelta(days=2),
                    prazo=T0 - timedelta(days=30), anexos=("NOK_-_Instituicao_Ficticia_-_PF_-_iOS.zip",
                                                           "NOK_-_Instituicao_Ficticia_-_PF_-_Android.zip"))
    falso.adicionar(104408, "MQD – Divergência de dados", alterado=T0 - timedelta(days=1), subcategoria="MQD",
                    prazo=T0 + timedelta(days=10), anexos=("relatorio_mqd.zip",))
    falso.adicionar(112289, "Dúvida sobre a certificação", alterado=T0 - timedelta(days=5),
                    prazo=T0 - timedelta(days=60), encerrado=T0 - timedelta(days=40),
                    status=(3, "ENCERRADO"), categoria="Dúvidas", subcategoria="Certificação")
    return falso


@pytest.fixture
def credenciais(cofre):
    cofre.set_password(SERVICO, "service_desk_usuario", USUARIO)
    cofre.set_password(SERVICO, "service_desk", SENHA)
    return cofre


def fonte_sd(**parametros) -> FonteConfig:
    return FonteConfig(nome="Service Desk", chave_credencial="service_desk",
                       urls={"api": f"https://{HOST}/api/v1"}, parametros=parametros)


def coletor(sysaid, tmp_path, **parametros) -> ColetorServiceDesk:
    return ColetorServiceDesk("service_desk", fonte_sd(**parametros), cliente=sysaid.cliente(),
                              diretorio=tmp_path / "dados", pausa=0)


def metrica(conn):
    return conn.execute("SELECT * FROM metrica_fonte WHERE fonte_id = 'service_desk' AND exemplo = 0 "
                        "ORDER BY id DESC LIMIT 1").fetchone()


# --- unitários -----------------------------------------------------------------


def test_ler_chamado_converte_legendas_e_datas(sysaid):
    sr = sysaid._sr(104397, [])
    chamado = ler_chamado(sr)
    assert (chamado.id, chamado.status, chamado.status_id, chamado.tipo) == (
        104397, "ENCAMINHADO N2 ATENDIMENTO", 6, "Incidente")
    assert (chamado.categoria, chamado.subcategoria, chamado.terceiro_nivel) == ("Conformidade", "FVP", None)
    assert chamado.alterado_em == "2026-11-15T12:00:00Z" and chamado.alterado_ms == ms(T0 - timedelta(days=2))
    assert chamado.encerrado_em is None
    assert [a.nome for a in ler_anexos(sr)] == ["NOK_-_Instituicao_Ficticia_-_PF_-_iOS.zip",
                                               "NOK_-_Instituicao_Ficticia_-_PF_-_Android.zip"]
    assert ler_anexos(sr)[0].enviado_em == "2026-11-17T12:30:00Z"  # 09:30 em Brasília
    with pytest.raises(ErroServiceDesk, match="sem o campo de anexos"):
        ler_anexos(sysaid._sr(104397, ["title"]))
    with pytest.raises(ErroServiceDesk, match="sem id"):
        ler_chamado({"info": []})


def test_datas_nomes_e_regra_do_prazo():
    assert ms_para_iso(1755524918620) == "2025-08-18T13:48:38Z"
    assert ms_para_iso(None) is None and ms_para_iso(0) is None and ms_para_iso(True) is None
    assert legenda_para_iso("18-08-2025 10:48:38") == "2025-08-18T13:48:38Z"
    assert legenda_para_iso("data ruim") is None
    assert nome_seguro("NOK_-_Banco_S.A._%28Ficticio%29 - iOS.zip") == "NOK_-_Banco_S.A.__28Ficticio_29_-_iOS.zip"
    assert nome_seguro("../../etc/passwd") == "etc_passwd"
    assert nome_seguro("///") == "anexo"
    assert chamado_aberto(None, "ENCAMINHADO N2") is True
    assert chamado_aberto(None, "Encerrado") is False  # status encerrado sem data de encerramento
    assert chamado_aberto("2026-01-01T00:00:00Z", "ENCAMINHADO") is False


def test_host_fora_da_lista_e_parametro_desconhecido_sao_recusados(tmp_path):
    with pytest.raises(ErroFontePublica):
        ColetorServiceDesk("service_desk", FonteConfig(nome="x", urls={"api": "https://malicioso.exemplo/api/v1"}))
    with pytest.raises(ValueError):
        ColetorServiceDesk("service_desk", fonte_sd(desconhecido=1))


# --- integrados ------------------------------------------------------------------


def test_primeira_carga_traz_tudo_e_a_segunda_so_os_alterados(conn, sysaid, credenciais, tmp_path):
    resultado = sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0)[0]
    assert resultado.status == "sucesso", resultado.erro
    assert (resultado.itens_novos, resultado.itens_alterados) == (3, 0)
    assert sysaid.logins == 1
    assert sysaid.contar(r"/api/v1/sr/\d+") == 3
    assert sysaid.contar(r"/api/v1/sr/\d+/attachment/.+") == 3

    linhas = conn.execute("SELECT chamado_id, nome, caminho, tamanho, baixado FROM anexo ORDER BY id").fetchall()
    assert all(l["baixado"] == 1 for l in linhas) and len(linhas) == 3
    primeiro = linhas[0]
    arquivo = tmp_path / "dados" / primeiro["caminho"]
    assert arquivo.read_bytes() == sysaid.conteudos[next(iter(sysaid.conteudos))]
    assert primeiro["caminho"].startswith("service_desk/anexos/104397/")
    assert not list((tmp_path / "dados").rglob("*.parcial"))

    m = metrica(conn)
    assert (m["completude_numerador"], m["completude_denominador"]) == (3, 3)
    detalhes = json.loads(m["detalhes"])
    assert (detalhes["abertos"], detalhes["fora_do_prazo"], detalhes["anexos_baixados"]) == (2, 1, 3)
    assert detalhes["lacunas"] == []
    assert conn.execute("SELECT count(*) FROM coleta WHERE fonte_id = 'service_desk'").fetchone()[0] == 1

    sysaid.requisicoes.clear()
    segundo = sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0 + timedelta(hours=1))[0]
    assert (segundo.status, segundo.itens_novos, segundo.itens_alterados) == ("sucesso", 0, 0)
    assert sysaid.contar(r"/api/v1/sr/\d+") == 0
    assert sysaid.contar(r"/api/v1/sr/\d+/attachment/.+") == 0

    novo = sysaid.anexar(104408, "relatorio_mqd_reexecucao.zip")
    sysaid.requisicoes.clear()
    terceiro = sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0 + timedelta(hours=2))[0]
    assert (terceiro.itens_novos, terceiro.itens_alterados) == (0, 1)
    assert [r.url.path for r in sysaid.requisicoes if re.search(r"/sr/\d+", r.url.path)] == [
        "/api/v1/sr/104408", f"/api/v1/sr/104408/attachment/{novo}"]
    cursor = conn.execute("SELECT cursor_novo FROM coleta WHERE fonte_id = 'service_desk' "
                          "ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert cursor == str(ms(T0 - timedelta(days=1) + timedelta(minutes=5)))


def test_anexo_apagado_do_disco_e_baixado_de_novo(conn, sysaid, credenciais, tmp_path):
    sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0)
    caminho = conn.execute("SELECT caminho FROM anexo WHERE chamado_id = 104408").fetchone()[0]
    (tmp_path / "dados" / caminho).unlink()
    sysaid.requisicoes.clear()
    sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0 + timedelta(hours=1))
    assert sysaid.contar(r"/api/v1/sr/\d+/attachment/.+") == 1
    assert (tmp_path / "dados" / caminho).exists()


def test_limite_de_anexos_por_sincronizacao_e_lacunas(conn, sysaid, credenciais, tmp_path):
    sincronizar(conn, [coletor(sysaid, tmp_path, max_anexos=1)], agora=T0)
    m = metrica(conn)
    assert (m["completude_numerador"], m["completude_denominador"]) == (1, 3)
    assert json.loads(m["detalhes"])["lacunas"] == ["2 anexos aguardando download (até 1 por sincronização)"]
    sincronizar(conn, [coletor(sysaid, tmp_path, max_anexos=1)], agora=T0 + timedelta(hours=1))
    sincronizar(conn, [coletor(sysaid, tmp_path, max_anexos=1)], agora=T0 + timedelta(hours=2))
    assert metrica(conn)["completude_numerador"] == 3


def test_anexo_com_erro_para_depois_do_limite_de_tentativas(conn, sysaid, credenciais, tmp_path):
    quebrado = sysaid.chamados[104408]["anexos"][0]["fileId"]
    sysaid.anexos_quebrados.add(quebrado)
    for hora in range(TENTATIVAS_MAXIMAS + 1):
        sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0 + timedelta(hours=hora))
    tentativas, erro = conn.execute("SELECT tentativas, erro FROM anexo WHERE file_id = ?", (quebrado,)).fetchone()
    assert tentativas == TENTATIVAS_MAXIMAS
    assert erro == f"Falha ao acessar o Service Desk em /sr/104408/attachment/{quebrado}: HTTP 404"
    detalhes = json.loads(metrica(conn)["detalhes"])
    assert detalhes["anexos_com_erro"] == 1
    assert detalhes["lacunas"] == [f"Chamado #104408, relatorio_mqd.zip: {erro}"]
    assert metrica(conn)["completude_numerador"] == 2


def test_login_recusado_tenta_uma_vez_e_nao_vaza_a_credencial(conn, sysaid, cofre, tmp_path, caplog):
    cofre.set_password(SERVICO, "service_desk_usuario", USUARIO)
    cofre.set_password(SERVICO, "service_desk", "senha-errada-ficticia")
    caplog.set_level(logging.DEBUG)
    resultado = sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0)[0]
    assert resultado.status == "erro"
    assert "Login no Service Desk recusado (HTTP 401)" in resultado.erro
    assert "não é repetido" in resultado.erro
    assert sysaid.logins == 1 and len(sysaid.requisicoes) == 1

    def textos_do_banco():
        for (tabela,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"):
            for linha in conn.execute(f"SELECT * FROM {tabela}"):
                yield from (str(valor) for valor in tuple(linha))

    for segredo in ("senha-errada-ficticia", SENHA, USUARIO):
        assert segredo not in resultado.erro
        assert segredo not in caplog.text
        assert not any(segredo in texto for texto in textos_do_banco())


def test_credencial_ausente_nao_chega_a_tentar_o_login(conn, sysaid, cofre, tmp_path):
    resultado = sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0)[0]
    assert resultado.status == "erro" and "service_desk_usuario" in resultado.erro
    assert sysaid.logins == 0


def test_sessao_expirada_faz_um_novo_login(conn, sysaid, credenciais, tmp_path):
    sysaid.expirar_depois_de = 2  # expira depois da contagem e da primeira página
    resultado = sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0)[0]
    assert resultado.status == "sucesso", resultado.erro
    assert sysaid.logins == 2
    assert metrica(conn)["completude_numerador"] == 3


def test_paginacao_le_todos_os_chamados(conn, sysaid, credenciais, tmp_path):
    for i in range(5):
        sysaid.adicionar(200000 + i, f"Chamado fictício {i}", alterado=T0 - timedelta(days=3))
    sincronizar(conn, [coletor(sysaid, tmp_path, tamanho_pagina=3)], agora=T0)
    assert conn.execute("SELECT count(*) FROM chamado").fetchone()[0] == 8
    assert sysaid.contar(r"/api/v1/sr") == 3


def test_chamado_aberto_vira_incidente_a_triar_e_resolve_ao_encerrar_ou_sumir(conn, sysaid, credenciais, tmp_path):
    sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0)
    incidentes = conn.execute(
        "SELECT escopo, rota, tipo, evidencia_id, titulo, descricao, referencia, item, problema_id, triado_por, "
        "ocorrido_em, prazo_regulatorio FROM incidente WHERE resolvido_em IS NULL AND exemplo = 0 "
        "ORDER BY escopo").fetchall()
    assert [tuple(i)[:4] for i in incidentes] == [
        ("service_desk:chamado/104397", "Conformidade / FVP", "chamado", "104397"),
        ("service_desk:chamado/104408", "Conformidade / MQD", "chamado", "104408")]
    primeiro = incidentes[0]
    assert primeiro["titulo"].startswith("FVP Manual Restrita – Falha na execução da ferramenta (prazo ")
    assert primeiro["descricao"].startswith("Chamado #104397 (ENCAMINHADO N2 ATENDIMENTO), prazo ")
    assert primeiro["referencia"] == "chamado:104397"
    assert primeiro["item"] is None                       # o Service Desk não tem item
    assert primeiro["problema_id"] is None and primeiro["triado_por"] is None   # a triar
    prazos = conn.execute("SELECT i.prazo_regulatorio, c.prazo_em, i.ocorrido_em, c.aberto_em FROM incidente i "
                          "JOIN chamado c ON c.id = CAST(i.evidencia_id AS INTEGER)").fetchone()
    assert prazos[0] == prazos[1] is not None             # #17: o prazo do chamado é o prazo regulatório
    assert prazos[2] == prazos[3] is not None             # a ocorrência é a abertura do chamado
    assert conn.execute("SELECT count(*) FROM problema WHERE exemplo = 0").fetchone()[0] == 0
    detalhes = json.loads(metrica(conn)["detalhes"])
    assert (detalhes["abertos"], detalhes["fora_do_prazo"]) == (2, 1)   # a contagem de atrasados segue no card
    assert metrica(conn)["a_triar"] == 2

    # Repetir a coleta não duplica nada.
    sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0 + timedelta(hours=1))
    assert conn.execute("SELECT count(*) FROM incidente WHERE resolvido_em IS NULL").fetchone()[0] == 2

    chamado = sysaid.chamados[104397]
    chamado["encerrado"], chamado["status"] = T0 + timedelta(days=11), (3, "ENCERRADO")
    chamado["alterado"] = T0 + timedelta(days=11)
    del sysaid.chamados[104408]
    sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0 + timedelta(days=12))
    assert conn.execute("SELECT count(*) FROM incidente WHERE resolvido_em IS NULL").fetchone()[0] == 0
    assert conn.execute("SELECT visivel FROM chamado WHERE id = 104408").fetchone()[0] == 0
    m = metrica(conn)
    assert (m["completude_numerador"], m["completude_denominador"]) == (2, 2)


def test_regra_de_triagem_pega_o_chamado_novo_da_mesma_origem(conn, sysaid, credenciais, tmp_path):
    sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0)
    problema = conn.execute(
        "INSERT INTO problema (origem, rota, tipo, titulo, status, aberto_em, criado_por, exemplo, criado_em, "
        "atualizado_em) VALUES ('service_desk', '', 'triagem', 'Dúvidas de certificação', 'aberto', ?, 'triagem', 0, "
        "?, ?)", (T0.isoformat(), T0.isoformat(), T0.isoformat())).lastrowid
    conn.execute("INSERT INTO regra_triagem (origem, texto, problema_id, ativa, usuario, criada_em, atualizada_em, "
                 "exemplo) VALUES ('service_desk', 'certificação', ?, 1, 'teste', ?, ?, 0)",
                 (problema, T0.isoformat(), T0.isoformat()))
    sysaid.adicionar(120001, "Dúvida sobre certificação de cliente", alterado=T0 + timedelta(hours=1),
                     prazo=T0 + timedelta(days=5), categoria="Dúvidas", subcategoria="Certificação")
    sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0 + timedelta(hours=2))
    novo = conn.execute("SELECT problema_id, triado_por FROM incidente WHERE referencia = 'chamado:120001'").fetchone()
    assert (novo["problema_id"], novo["triado_por"]) == (problema, "regra")
    antigo = conn.execute("SELECT problema_id FROM incidente WHERE referencia = 'chamado:104397'").fetchone()
    assert antigo["problema_id"] is None


def test_chamado_de_outra_fonte_conta_so_no_card_dela(conn, sysaid, credenciais, tmp_path):
    """O chamado de FVP sai do card do Service Desk: completude, contagens, lacunas e incidente a triar."""
    quebrado = sysaid.chamados[104397]["anexos"][0]["fileId"]
    sysaid.anexos_quebrados.add(quebrado)
    sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0)
    assert [i["escopo"] for i in conn.execute("SELECT escopo FROM incidente WHERE resolvido_em IS NULL "
                                              "AND exemplo = 0 ORDER BY escopo")] == [
        "service_desk:chamado/104397", "service_desk:chamado/104408"]

    com_fvp = coletor(sysaid, tmp_path)
    com_fvp.ceder_categorias("FVP", ["conformidade/  fvp"])
    sincronizar(conn, [com_fvp], agora=T0 + timedelta(hours=1))
    assert [i["escopo"] for i in conn.execute("SELECT escopo FROM incidente WHERE resolvido_em IS NULL "
                                              "AND exemplo = 0")] == ["service_desk:chamado/104408"]
    m = metrica(conn)
    assert (m["completude_numerador"], m["completude_denominador"]) == (2, 2)
    detalhes = json.loads(m["detalhes"])
    assert (detalhes["chamados"], detalhes["abertos"], detalhes["fora_do_prazo"]) == (2, 1, 0)
    assert (detalhes["anexos"], detalhes["anexos_com_erro"], detalhes["cedidos"]) == (1, 0, {"FVP": 1})
    assert detalhes["lacunas"] == []
    assert detalhes["observacoes"] == ["1 chamado fica no card do FVP"]
    # O Service Desk continua baixando os anexos do chamado cedido: é deles que o FVP lê o log.
    assert conn.execute("SELECT count(*) FROM anexo WHERE chamado_id = 104397 AND baixado = 1").fetchone()[0] == 1


def test_chamado_com_detalhe_quebrado_aparece_nas_lacunas_e_e_relido(conn, sysaid, credenciais, tmp_path):
    original = sysaid._sr

    def sem_anexos(chamado_id, campos):
        sr = original(chamado_id, campos)
        if chamado_id == 104408:
            sr["info"] = [i for i in sr["info"] if i["key"] != "attachments"]
        return sr

    sysaid._sr = sem_anexos
    sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0)
    detalhes = json.loads(metrica(conn)["detalhes"])
    assert detalhes["lacunas"] == [
        "Chamado #104408: O detalhe do chamado veio sem o campo de anexos; a API mudou?"]
    sysaid._sr = original
    sysaid.requisicoes.clear()
    sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0 + timedelta(hours=1))
    assert sysaid.contar(r"/api/v1/sr/\d+") == 1
    assert metrica(conn)["completude_numerador"] == 3


def test_massa_nao_grava_notas_com_nomes(conn, sysaid, credenciais, tmp_path):
    sincronizar(conn, [coletor(sysaid, tmp_path)], agora=T0)
    for (tabela,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"):
        for linha in conn.execute(f"SELECT * FROM {tabela}"):
            assert not any("Fulano" in str(valor) for valor in tuple(linha)), tabela


# --- rede real (opcional) ----------------------------------------------------


@pytest.mark.rede
@pytest.mark.skipif(os.environ.get("SENTINELA_TESTE_REDE") != "1", reason="defina SENTINELA_TESTE_REDE=1")
def test_service_desk_real_responde(conn, tmp_path):
    """Contrato com o SysAid real: um login, a lista completa e no máximo um anexo baixado."""
    try:
        obter_credencial("service_desk_usuario")
    except Exception:
        pytest.skip("credenciais do Service Desk ausentes do cofre")
    real = carregar_config().fontes["service_desk"]
    real = real.model_copy(update={"parametros": {**real.parametros, "max_anexos": 1}})
    resultado = sincronizar(conn, [ColetorServiceDesk("service_desk", real, diretorio=tmp_path)])[0]
    assert resultado.status == "sucesso", resultado.erro
    assert metrica(conn)["completude_denominador"] > 0
