"""Subida do serviço: o meshnet da NordVPN fora do ar não impede o Sentinela de subir."""

from __future__ import annotations

import errno
import os
import shutil
import socket
import subprocess
import sys
import textwrap

import pytest

from sentinela.cli import abrir_soquete
from tests.conftest import RAIZ

so_linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="IP_FREEBIND é do Linux")
LINHA_NORDLYNX = "102: nordlynx    inet 100.82.1.2/10 scope global nordlynx\\       valid_lft forever"


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@so_linux
def test_soquete_do_mesh_aceita_ip_que_ainda_nao_esta_na_interface():
    # 192.0.2.1 (TEST-NET-1) não está em nenhuma interface: sem IP_FREEBIND, o bind falha.
    with pytest.raises(OSError) as erro:
        abrir_soquete("192.0.2.1", 0)
    assert erro.value.errno == errno.EADDRNOTAVAIL
    soquete = abrir_soquete("192.0.2.1", 0, ip_pode_faltar=True)
    try:
        assert soquete.getsockname()[0] == "192.0.2.1"
    finally:
        soquete.close()


def _namespace_disponivel() -> bool:
    if not sys.platform.startswith("linux") or shutil.which("unshare") is None or shutil.which("ip") is None:
        return False
    return subprocess.run(["unshare", "-rn", "true"], capture_output=True).returncode == 0


CENARIO_MESH = textwrap.dedent("""
    import subprocess, sys, time
    import httpx

    porta = 8765
    subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
    servidor = subprocess.Popen(
        [sys.executable, "-m", "sentinela.cli", "servir", "--host", "127.0.0.1", "--host-mesh", "10.9.9.9",
         "--porta", str(porta)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(200):
            try:
                print("loopback:", httpx.get(f"http://127.0.0.1:{porta}/saude", trust_env=False).status_code)
                break
            except httpx.TransportError:
                time.sleep(0.1)
        try:
            httpx.get(f"http://10.9.9.9:{porta}/saude", trust_env=False, timeout=2)
            print("mesh antes: respondeu")
        except httpx.TransportError:
            print("mesh antes: sem resposta")
        subprocess.run(["ip", "addr", "add", "10.9.9.9/32", "dev", "lo"], check=True)
        print("mesh depois:", httpx.get(f"http://10.9.9.9:{porta}/saude", trust_env=False).status_code)
    finally:
        servidor.terminate()
        servidor.wait(timeout=10)
""")


@pytest.mark.funcional
@pytest.mark.skipif(not _namespace_disponivel(), reason="precisa de unshare -rn (namespace de rede sem root)")
def test_servidor_sobe_sem_o_ip_do_mesh_e_passa_a_responder_quando_ele_aparece(tmp_path):
    """Num namespace de rede isolado, o 10.9.9.9 faz o papel do IP do meshnet, que chega depois da subida."""
    ambiente = {**os.environ, "SENTINELA_DATA": str(tmp_path)}
    subprocess.run([sys.executable, "-m", "sentinela.cli", "seed"], cwd=RAIZ, env=ambiente,
                   check=True, capture_output=True)
    resultado = subprocess.run(["unshare", "-rn", sys.executable, "-c", CENARIO_MESH], cwd=RAIZ, env=ambiente,
                               capture_output=True, text=True, timeout=120)
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout.splitlines() == ["loopback: 200", "mesh antes: sem resposta", "mesh depois: 200"]


@pytest.fixture
def start_sh(tmp_path):
    """Roda o start.sh com `ip` e `uv` falsos; devolve a chamada final ao `uv` e o stderr."""
    falsos = tmp_path / "bin"
    falsos.mkdir()
    (falsos / "ip").write_text('#!/bin/sh\nprintf "%s\\n" "$SAIDA_IP"\n')
    (falsos / "uv").write_text('#!/bin/sh\necho "$*" >> "$LOG_UV"\n')
    for falso in falsos.iterdir():
        falso.chmod(0o755)
    estado = tmp_path / "estado"
    log_uv = tmp_path / "uv.log"

    def rodar(saida_ip: str):
        log_uv.unlink(missing_ok=True)
        ambiente = {
            "PATH": f"{falsos}:/usr/bin:/bin", "HOME": str(tmp_path), "XDG_STATE_HOME": str(estado),
            "SAIDA_IP": saida_ip, "LOG_UV": str(log_uv), "SENTINELA_PORTA": str(_porta_livre()),
        }
        resultado = subprocess.run(["bash", str(RAIZ / "start.sh")], env=ambiente, capture_output=True,
                                   text=True, timeout=30)
        assert resultado.returncode == 0, resultado.stderr
        return log_uv.read_text().splitlines()[-1], resultado.stderr

    rodar.arquivo_mesh = estado / "sentinela-opf" / "ip_mesh"
    return rodar


def test_start_sh_com_meshnet_escuta_no_ip_dele_e_guarda_o_ip(start_sh):
    chamada, erro = start_sh(LINHA_NORDLYNX)
    assert chamada.startswith("run sentinela servir --host 127.0.0.1 --porta ")
    assert chamada.endswith("--host-mesh 100.82.1.2")
    assert start_sh.arquivo_mesh.read_text() == "100.82.1.2\n"
    assert erro == ""


def test_start_sh_sem_meshnet_usa_o_ultimo_ip_guardado_sem_esperar(start_sh):
    start_sh(LINHA_NORDLYNX)
    chamada, erro = start_sh("")
    assert chamada.endswith("--host-mesh 100.82.1.2")
    assert "último IP conhecido (100.82.1.2)" in erro


@pytest.mark.parametrize("guardado", [None, "0.0.0.0\n", "100.82.1.2; rm -rf /\n"])
def test_start_sh_sem_meshnet_e_sem_ip_valido_guardado_sobe_so_no_loopback(start_sh, guardado):
    if guardado is not None:
        start_sh.arquivo_mesh.parent.mkdir(parents=True)
        start_sh.arquivo_mesh.write_text(guardado)
    chamada, erro = start_sh("")
    assert "--host-mesh" not in chamada and "0.0.0.0" not in chamada
    assert "subindo só no loopback" in erro
