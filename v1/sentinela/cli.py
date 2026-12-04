"""Linha de comando: `uv run sentinela <comando>`."""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys

from sentinela.banco import caminho_banco, conectar, criar_banco
from sentinela.config import ErroConfig, carregar_config


def _init_db(args: argparse.Namespace) -> int:
    from sentinela.seed import semear_base

    caminho = caminho_banco()
    conn = criar_banco(caminho, do_zero=args.do_zero)
    semear_base(conn, carregar_config())
    conn.close()
    print(f"Banco pronto em {caminho}")
    return 0


def _seed(args: argparse.Namespace) -> int:
    from sentinela.seed import semear_base, semear_exemplos

    config = carregar_config()
    conn = criar_banco()
    semear_base(conn, config)
    _reconstruir_mapa(conn, config)
    if not args.sem_exemplos:
        rodadas = semear_exemplos(conn, config)
        print(f"Dados de exemplo recriados ({rodadas} rodadas de coleta simuladas)")
    conn.close()
    print("Seed concluído")
    return 0


def _limpar_exemplos(args: argparse.Namespace) -> int:
    from sentinela.seed import limpar_exemplos

    conn = criar_banco()
    limpar_exemplos(conn)
    conn.close()
    print("Dados de exemplo removidos")
    return 0


def _sync(args: argparse.Namespace) -> int:
    from sentinela.coleta_metricas.orquestrador import (
        ErroItemColeta,
        SincronizacaoEmAndamento,
        forcavel,
        forcavel_por_item,
        sincronizar,
    )
    from sentinela.coletores import montar_coletores
    from sentinela.seed import semear_base

    if args.dashboard is not None:
        # Exporta agora um dashboard só (#25), como o botão da tela Coletas: a coleta é forçada.
        if args.fonte != "quicksight":
            print("Erro: --dashboard precisa de --fonte quicksight", file=sys.stderr)
            return 2
        args.forcar = True
    config = carregar_config()
    coletores = montar_coletores(config)
    if args.fonte:
        coletores = [c for c in coletores if c.fonte_id == args.fonte]
        if not coletores:
            print(f"Erro: a fonte '{args.fonte}' não tem coletor ativo", file=sys.stderr)
            return 2
    if args.forcar:
        if args.dashboard is not None and not all(forcavel_por_item(c) for c in coletores):
            print(f"Erro: a fonte '{args.fonte}' não exporta um dashboard só", file=sys.stderr)
            return 2
        if not args.fonte or not all(forcavel(c) for c in coletores):
            print("Erro: --forcar precisa de --fonte com uma fonte que tenha essa opção (ex.: quicksight)",
                  file=sys.stderr)
            return 2
        for coletor in coletores:
            coletor.forcar = True
    conn = criar_banco()
    semear_base(conn, config)
    if args.dashboard is not None:
        try:
            for coletor in coletores:
                coletor.conferir_item_forcavel(conn, args.dashboard)
                coletor.forcar_itens = frozenset({args.dashboard})
        except ErroItemColeta as erro:
            conn.close()
            print(f"Erro: {erro}", file=sys.stderr)
            return 2
    try:
        resultados = sincronizar(conn, coletores, abrir_conexao=conectar)
    except SincronizacaoEmAndamento as erro:
        print(f"Erro: já há uma sincronização em andamento ({erro.descricao}, desde {erro.desde}). Espere terminar.",
              file=sys.stderr)
        return 2
    finally:
        conn.close()
    for r in resultados:
        detalhe = r.erro or f"{r.itens_novos} novos, {r.itens_alterados} alterados, {r.deteccoes} detecções"
        print(f"{r.fonte_id:<20} {r.status:<8} {r.duracao_s:>8.1f} s  {detalhe}")
    return 1 if any(r.status == "erro" for r in resultados) else 0


def _regras(args: argparse.Namespace) -> int:
    """Lista as regras de risco (gatilhos da condição de problema, #32) ou calibra uma delas."""
    from sentinela.seed import semear_base

    conn = criar_banco()
    semear_base(conn, carregar_config())
    try:
        if args.acao == "calibrar":
            return _calibrar_regra(conn, args)
        _listar_regras(conn)
        return 0
    finally:
        conn.close()


def _listar_regras(conn: sqlite3.Connection) -> None:
    from sentinela.nucleo import PARAMETROS_DOS_GATILHOS

    for regra in conn.execute("SELECT * FROM regra_risco ORDER BY id").fetchall():
        estado = "ativa" if regra["ativa"] else "inativa"
        padroes = json.dumps(PARAMETROS_DOS_GATILHOS[regra["gatilho"]], ensure_ascii=False)
        print(f"{regra['nome']}  [{estado}]  gatilho {regra['gatilho']}  parâmetros {regra['parametros']}  "
              f"(padrões {padroes})")
        print(f"    {regra['descricao']}")
    (abertos,) = conn.execute("SELECT count(*) FROM risco WHERE condicao = 'problema' AND status = 'aberto' "
                              "AND exemplo = 0").fetchone()
    print(f"{abertos} {'risco aberto' if abertos == 1 else 'riscos abertos'} pela condição de problema")


def _calibrar_regra(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    from sentinela.banco import para_iso
    from sentinela.nucleo import ErroRegra, avaliar_riscos, validar_parametros

    regra = conn.execute("SELECT * FROM regra_risco WHERE nome = ?", (args.nome,)).fetchone()
    if regra is None:
        nomes = ", ".join(linha[0] for linha in conn.execute("SELECT nome FROM regra_risco ORDER BY id"))
        print(f"Erro: a regra {args.nome!r} não existe (regras: {nomes})", file=sys.stderr)
        return 2
    if args.parametros is None and args.ativa is None:
        print("Erro: informe --parametros, --ativar ou --desativar", file=sys.stderr)
        return 2

    parametros = json.loads(regra["parametros"])
    if args.parametros is not None:
        try:
            novos = json.loads(args.parametros)
        except json.JSONDecodeError as erro:
            print(f"Erro: --parametros não é JSON válido ({erro})", file=sys.stderr)
            return 2
        if not isinstance(novos, dict):
            print('Erro: --parametros precisa ser um objeto JSON, como \'{"dias": 45}\'', file=sys.stderr)
            return 2
        for chave, valor in novos.items():  # mescla; null remove o parâmetro e volta ao padrão
            if valor is None:
                parametros.pop(chave, None)
            else:
                parametros[chave] = valor
    try:
        validar_parametros(regra["gatilho"], parametros, regra["nome"])
    except ErroRegra as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 2

    ativa = regra["ativa"] if args.ativa is None else int(args.ativa)
    texto = json.dumps(parametros, ensure_ascii=False)
    conn.execute("UPDATE regra_risco SET parametros = ?, ativa = ?, atualizada_em = ? WHERE id = ?",
                 (texto, ativa, para_iso(None), regra["id"]))
    resultado = avaliar_riscos(conn)
    conn.commit()
    print(f"Regra {regra['nome']} {'ativa' if ativa else 'inativa'}, parâmetros {texto}. "
          f"Riscos: {resultado.abertos + resultado.reabertos} abertos e {resultado.resolvidos} resolvidos agora.")
    return 0


def abrir_soquete(host: str, porta: int, ip_pode_faltar: bool = False):
    """Abre o soquete de escuta em `host:porta`.

    Com `ip_pode_faltar`, liga o IP_FREEBIND (só Linux): o bind funciona antes de o endereço existir em
    alguma interface, e o soquete passa a receber conexões quando a interface ganhar o IP. É o caso do
    meshnet da NordVPN, que pode estar fora do ar quando o serviço sobe.
    """
    import socket

    if ip_pode_faltar and not sys.platform.startswith("linux"):
        raise SystemExit("--host-mesh só funciona no Linux (IP_FREEBIND).")
    soquete = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
    try:
        soquete.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if ip_pode_faltar:
            soquete.setsockopt(socket.IPPROTO_IP, getattr(socket, "IP_FREEBIND", 15), 1)
        soquete.bind((host, porta))
    except BaseException:
        soquete.close()
        raise
    return soquete


def _servir(args: argparse.Namespace) -> int:
    """Escuta em cada --host informado e no --host-mesh, nunca em 0.0.0.0 por padrão."""
    import uvicorn

    enderecos = [(host, False) for host in args.host or ["127.0.0.1"]]
    if args.host_mesh:
        enderecos.append((args.host_mesh, True))
    soquetes = []
    for host, ip_pode_faltar in enderecos:
        soquetes.append(abrir_soquete(host, args.porta, ip_pode_faltar))
        print(f"Sentinela em http://{host}:{args.porta}", flush=True)
    servidor = uvicorn.Server(uvicorn.Config("sentinela.app:criar_app", factory=True))
    servidor.run(sockets=soquetes)
    return 0


def _interno(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from sentinela.config import diretorio_dados
    from sentinela.interno.massa import PastaReal, gerar

    conn = criar_banco()
    try:
        contagem = gerar(conn, diretorio_dados(), datetime.now(UTC), semente=args.semente)
    except PastaReal as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    for arquivo, linhas in contagem.items():
        print(f"{arquivo}: {linhas} linhas")
    print("Massa de exemplo pronta em data/interno/. Sincronize com: sentinela sync --fonte catalogo_interno "
          "(e dynatrace, servicenow, archer e cruzamento)")
    return 0


def _prints(args: argparse.Namespace) -> int:
    from pathlib import Path

    from sentinela.historia import gerar_prints

    for arquivo in gerar_prints(Path(args.saida)):
        print(arquivo)
    return 0


def _reconstruir_mapa(conn, config) -> dict[str, int]:
    from datetime import UTC, datetime

    from sentinela.config import carregar_dominios
    from sentinela.dominios import reconstruir_mapa, responsaveis_da_config

    contagem = reconstruir_mapa(conn, carregar_dominios(), responsaveis_da_config(config), datetime.now(UTC))
    conn.commit()
    return contagem


def _dominios(args: argparse.Namespace) -> int:
    """Reconstrói o mapa de domínios e responsáveis (#55) e mostra as contagens, sem nomes de componente."""
    from sentinela.coleta_metricas.secoes import plural
    from sentinela.config import carregar_dominios
    from sentinela.dominios import ORIGENS, resumo_dominios

    conn = criar_banco()
    try:
        contagem = _reconstruir_mapa(conn, carregar_config())
        resumo = resumo_dominios(conn, carregar_dominios())
    finally:
        conn.close()
    print(f"{contagem['rotas']} rotas do Dream Bank no diretório: "
          + ", ".join(f"{texto.lower()} {contagem[origem]}" for origem, texto in ORIGENS.items()))
    for d in resumo["dominios"]:
        print(f"  {d['nome']}: {plural(d['endpoints'], 'rota', 'rotas')} "
              f"({plural(d['publicas'], 'pública', 'públicas')} e {d['do_cliente']} do cliente), "
              f"{d['com_responsavel']} com responsável, {plural(d['squads'], 'squad', 'squads')}"
              + (" (exemplo)" if d["exemplo"] else ""))
        for p in d["produtos"]:
            if p["endpoints"]:
                print(f"    {p['nome']}: {plural(p['endpoints'], 'rota', 'rotas')}, "
                      f"{p['com_responsavel']} com responsável")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="sentinela", description="Sentinela OPF")
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("init-db", help="cria o banco e aplica as migrações")
    p.add_argument("--do-zero", action="store_true", help="apaga o banco antes")
    p.set_defaults(func=_init_db)

    p = sub.add_parser("seed", help="carga das fontes, regras, pendências e dados de exemplo")
    p.add_argument("--sem-exemplos", action="store_true")
    p.set_defaults(func=_seed)

    p = sub.add_parser("limpar-exemplos", help="remove todo dado marcado como exemplo")
    p.set_defaults(func=_limpar_exemplos)

    p = sub.add_parser("sync", help="sincroniza todas as fontes, ou só uma com --fonte")
    p.add_argument("--fonte", help="id da fonte em config/fontes.yaml (ex.: quicksight)")
    p.add_argument("--forcar", action="store_true",
                   help="refaz a coleta do que ainda está na validade (só com --fonte; ex.: quicksight)")
    p.add_argument("--dashboard", metavar="ID",
                   help="exporta agora só este dashboard, forçado (só com --fonte quicksight)")
    p.set_defaults(func=_sync)

    p = sub.add_parser("regras", help="lista as regras de risco; 'calibrar' muda uma delas")
    p.set_defaults(func=_regras, acao=None)
    acoes = p.add_subparsers(dest="acao")
    c = acoes.add_parser("calibrar", help="muda os parâmetros ou liga e desliga uma regra, e reavalia os riscos")
    c.add_argument("nome", help="nome da regra, como aparece em 'sentinela regras'")
    c.add_argument("--parametros", help='JSON mesclado aos parâmetros atuais (null remove), ex.: \'{"dias": 45}\'')
    ligar = c.add_mutually_exclusive_group()
    ligar.add_argument("--ativar", dest="ativa", action="store_const", const=True)
    ligar.add_argument("--desativar", dest="ativa", action="store_const", const=False)

    p = sub.add_parser("interno", help="fontes internas do Dream Bank (#20)")
    acoes_interno = p.add_subparsers(dest="acao", required=True)
    g = acoes_interno.add_parser("gerar", help="escreve a massa de exemplo em data/interno/ (nunca sobre exports "
                                               "reais)")
    g.add_argument("--semente", type=int, default=20, help="semente do sorteio, para repetir a mesma massa")
    g.set_defaults(func=_interno)

    p = sub.add_parser("dominios", help="reconstrói o mapa de domínios e responsáveis das rotas (#55)")
    p.set_defaults(func=_dominios)

    p = sub.add_parser("prints", help="refaz os prints do README com a história fictícia, no Firefox headless (#68)")
    p.add_argument("--saida", default="docs/imagens", help="pasta dos PNGs; padrão docs/imagens")
    p.set_defaults(func=_prints)

    p = sub.add_parser("servir", help="sobe a API e a tela")
    p.add_argument("--host", action="append", help="pode repetir; padrão 127.0.0.1")
    p.add_argument("--host-mesh", help="IP do meshnet; escuta mesmo com a interface ainda sem o IP (IP_FREEBIND)")
    p.add_argument("--porta", type=int, default=8000)
    p.set_defaults(func=_servir)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ErroConfig as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
