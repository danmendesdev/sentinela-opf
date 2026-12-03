"""Linha de comando do exportador do QuickSight.

    python -m quicksight listar                      # login, inventário dos dashboards e gravação no banco
    python -m quicksight exportar                    # exporta os vencidos, dentro do orçamento de minutos
    python -m quicksight exportar -d "Nome" -d ID    # força só estes dashboards (nome ou id)
    python -m quicksight situacao                    # o que já foi exportado, sem abrir o navegador

Saída em `<dados>/quicksight/<dashboard>/<aba>/...` e o banco em `<dados>/quicksight.db`. A pasta de dados é
`--dados`, ou a variável SENTINELA_DATA, ou `./data`.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import yaml

from quicksight.apoio import FonteConfig, conectar, diretorio_dados, obter_credencial, para_iso, sincronizar
from quicksight.coletor import ColetorQuickSight, pastas_sem_colisao
from quicksight.navegador import NavegadorQuickSight

FONTE_ID = "quicksight"
CONFIG_PADRAO = Path(__file__).with_name("config.yaml")
NOME_BANCO = "quicksight.db"


def carregar_fonte(caminho: Path) -> FonteConfig:
    return FonteConfig.model_validate(yaml.safe_load(caminho.read_text(encoding="utf-8")))


def resolver_dashboards(conn, pedidos: list[str]) -> list[str]:
    """Nome (sem diferença de caixa) ou id → id. Só resolve o que o inventário já conhece."""
    linhas = list(conn.execute("SELECT id, nome FROM dashboard WHERE visivel = 1"))
    ids = []
    for pedido in pedidos:
        achados = [linha["id"] for linha in linhas
                   if linha["id"] == pedido or linha["nome"].casefold() == pedido.casefold()]
        if not achados:
            raise SystemExit(f"Dashboard '{pedido}' não está no inventário. Rode 'python -m quicksight listar' antes "
                             "e use o nome exato ou o id.")
        ids.extend(achados)
    return ids


def mostrar_progresso(_fonte_id: str, dados: dict) -> None:
    partes = [dados.get("etapa") or ""]
    if dados.get("total"):
        partes.append(f"({(dados.get('feito') or 0) + 1}/{dados['total']})")
    if dados.get("item_etapa"):
        partes.append(f"· {dados['item_etapa']}")
    print(" ".join(p for p in partes if p), file=sys.stderr, flush=True)


def listar(conn, fonte: FonteConfig) -> int:
    chave = fonte.chave_credencial or "quicksight"
    momento = para_iso(None)
    conhecidos = {linha["id"]: dict(linha) for linha in conn.execute("SELECT * FROM dashboard")}
    with NavegadorQuickSight() as navegador:
        conta, usuario = obter_credencial(f"{chave}_conta"), obter_credencial(f"{chave}_usuario")
        navegador.entrar(conta, usuario, lambda: obter_credencial(chave))
        listados = navegador.listar_dashboards()
    pastas = pastas_sem_colisao([(d.id, d.nome) for d in listados])
    ColetorQuickSight._gravar_inventario(conn, listados, pastas, conhecidos, momento)
    conn.commit()
    for dashboard in sorted(listados, key=lambda d: d.nome.casefold()):
        print(f"{dashboard.id}  {dashboard.nome}")
    print(f"{len(listados)} dashboards; inventário gravado no banco.", file=sys.stderr)
    return 0


def exportar(conn, fonte: FonteConfig, dados: Path, pedidos: list[str], forcar: bool, minutos: float | None) -> int:
    if minutos is not None:
        fonte = fonte.model_copy(update={"parametros": {**fonte.parametros, "minutos_por_sync": minutos}})
    coletor = ColetorQuickSight(FONTE_ID, fonte, diretorio=dados)
    if pedidos:
        coletor.forcar = True
        coletor.forcar_itens = frozenset(resolver_dashboards(conn, pedidos))
    elif forcar:
        coletor.forcar = True
    resultado = sincronizar(conn, [coletor], ao_progresso=mostrar_progresso)[0]
    if resultado.status != "sucesso":
        print(f"Falhou: {resultado.erro}", file=sys.stderr)
        return 1
    print(f"Concluído em {resultado.duracao_s:.0f} s: {resultado.itens_alterados} dashboards exportados.",
          file=sys.stderr)
    return situacao(conn)


def situacao(conn) -> int:
    linhas = conn.execute(
        "SELECT d.nome, d.exportado_em, d.erro, d.ingestao_ativa, "
        "(SELECT COUNT(*) FROM dashboard_visual v WHERE v.dashboard_id = d.id AND v.presente = 1 "
        " AND v.situacao = 'exportado') AS exportados, "
        "(SELECT COUNT(*) FROM dashboard_visual v WHERE v.dashboard_id = d.id AND v.presente = 1) AS visuais "
        "FROM dashboard d WHERE d.visivel = 1 ORDER BY d.nome COLLATE NOCASE"
    ).fetchall()
    if not linhas:
        print("Nenhum dashboard no inventário. Rode 'python -m quicksight listar'.")
        return 0
    for linha in linhas:
        estado = ("desligado" if not linha["ingestao_ativa"] else
                  f"erro: {linha['erro']}" if linha["erro"] else
                  f"exportado em {linha['exportado_em']}" if linha["exportado_em"] else "nunca exportado")
        print(f"{linha['nome']}: {estado} · {linha['exportados']}/{linha['visuais']} visuais com CSV")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m quicksight", description=__doc__.split("\n")[0])
    parser.add_argument("--dados", type=Path, help="pasta de dados (padrão: SENTINELA_DATA ou ./data)")
    parser.add_argument("--config", type=Path, default=CONFIG_PADRAO, help="configuração da fonte (YAML)")
    parser.add_argument("-v", "--verboso", action="store_true", help="log em INFO")
    comandos = parser.add_subparsers(dest="comando", required=True)
    comandos.add_parser("listar", help="login e inventário dos dashboards")
    exp = comandos.add_parser("exportar", help="exporta os dashboards vencidos ou os pedidos")
    exp.add_argument("-d", "--dashboard", action="append", default=[], help="nome ou id; pode repetir (força)")
    exp.add_argument("--forcar", action="store_true", help="exporta todos, ignorando a validade")
    exp.add_argument("--minutos", type=float, help="orçamento desta execução, em minutos")
    comandos.add_parser("situacao", help="o que já foi exportado")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verboso else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    dados = (args.dados or diretorio_dados()).resolve()
    os.environ["SENTINELA_DATA"] = str(dados)
    fonte = carregar_fonte(args.config)
    conn = conectar(dados / NOME_BANCO)
    try:
        if args.comando == "listar":
            return listar(conn, fonte)
        if args.comando == "exportar":
            return exportar(conn, fonte, dados, args.dashboard, args.forcar, args.minutos)
        return situacao(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
