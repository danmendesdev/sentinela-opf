"""Cobertura e gaps por domínio (#61): a consulta da tela Cobertura (`GET /api/cobertura`), sem coleta própria.

- O universo são as famílias de API do diretório (de todos os participantes); as do Dream Bank são as que ele declara
  mais as exigidas pelo perfil de obrigatoriedade: o padrão pelo segmento (`config/perfil_padrao.yaml`) e, antes dele,
  o perfil por marca de `data/perfil_obrigatoriedade.yaml` (tabela `perfil_obrigatoriedade`, #7).
- Os gaps vêm do perfil (família exigida que nenhuma marca declara), do cruzamento com as fontes internas (#20), da
  tabela diária das versões no painel de desconformidades (#13) e das certificações (#44). Cada gap fica na família (e
  no domínio) dele, com a prioridade pelo prazo e a ação esperada pela verificação que o acusou.
- A família está OK sem gap, em Dependência externa quando o único gap é a publicação da certificação, que depende da
  estrutura do Open Finance, e em Desvio com qualquer outro. O gap da massa de exemplo aparece marcado e nunca muda o
  status nem soma com o real.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Collection
from datetime import date, datetime
from fnmatch import fnmatchcase
from pathlib import Path

import yaml
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from sentinela.agenda import FUSO, NomesDeDominio, dia, leitura_interna
from sentinela.certificacoes.coletor import rotulo as rotulo_certificacao
from sentinela.config import ACESSO_PUBLICO, SEM_DOMINIO, ConfigDominios, diretorio_dados
from sentinela.interno.base import api_da_rota
from sentinela.interno.fontes import familias_por_api
from sentinela.portal import filtros_globais
from sentinela.quicksight.leitura import normalizar as sem_acento

CAMINHO_PERFIL_PADRAO = Path("config/perfil_padrao.yaml")
NOME_SEM_DOMINIO = "Sem domínio"
DIAS_PRIORIDADE_MEDIA = 90
METODOS_HTTP = ("get", "post", "put", "patch", "delete")

# A exigência de cada família, depois do perfil por marca e do padrão; as duas primeiras são as exigidas.
EXIGENCIAS = {
    "obrigatoria": "Obrigatória",
    "ofertada": "Obrigatória pelo produto ofertado",
    "opcional": "Opcional",
    "nao_ofertada": "Produto não ofertado",
    "nao_se_aplica": "Não se aplica",
}
EXIGIDAS = ("obrigatoria", "ofertada")
STATUS = {"ok": "OK", "desvio": "Desvio", "dependencia_externa": "Dependência externa"}
PRIORIDADES = {"alta": "Alta", "media": "Média", "baixa": "Baixa"}
# A verificação que acusa o gap, com a fonte, a ação esperada e se o gap depende da estrutura do Open Finance.
VERIFICACOES = {
    "exigida_nao_declarada": {
        "nome": "Exigida e não declarada", "fonte": "perfil",
        "acao": "Declarar a família no diretório ou, se o produto não é oferecido, registrar no perfil da marca que "
                "não se aplica"},
    "versao_atras_do_marco": {
        "nome": "Versão atrás do marco", "fonte": "cruzamento",
        "acao": "Subir a versão em produção para a exigida pelo marco"},
    "endpoint_ausente_na_marca": {
        "nome": "API ausente na marca", "fonte": "cruzamento",
        "acao": "Publicar a API em produção para a marca ou corrigir a declaração no diretório"},
    "contrato_divergente": {
        "nome": "Contrato divergente", "fonte": "cruzamento",
        "acao": "Alinhar o contrato em produção à versão do catálogo do portal"},
    "versao_a_publicar": {
        "nome": "Versão a publicar fora do prazo", "fonte": "desconformidades",
        "acao": "Publicar a versão no diretório e em produção"},
    "versao_a_retirar": {
        "nome": "Versão a retirar fora do prazo", "fonte": "desconformidades",
        "acao": "Retirar a versão do diretório e de produção"},
    "certificacao_nao_conforme": {
        "nome": "Certificação não conforme", "fonte": "certificacoes",
        "acao": "Corrigir a implementação e refazer a certificação"},
    "certificacao_pendente": {
        "nome": "Certificação pendente", "fonte": "certificacoes",
        "acao": "Executar a certificação"},
    "publicacao_pendente": {
        "nome": "Publicação da certificação pendente", "fonte": "certificacoes", "externo": True,
        "acao": "Acompanhar a publicação pela estrutura do Open Finance"},
}
FONTES_GAP = {"perfil": "Perfil de obrigatoriedade", "cruzamento": "Cruzamento", "desconformidades": "Desconformidades",
              "certificacoes": "Certificações"}


# --- perfil de obrigatoriedade -------------------------------------------------------------------------------------

class PerfilPadrao(BaseModel):
    """`config/perfil_padrao.yaml`: as famílias exigidas pelo segmento do Dream Bank, em padrões fnmatch."""

    model_config = ConfigDict(extra="forbid")

    segmento: str = Field(min_length=1)
    fonte: str = Field(min_length=1)
    obrigatoria: list[str] = Field(default_factory=list)
    se_ofertada: list[str] = Field(default_factory=list)
    nao_se_aplica: list[str] = Field(default_factory=list)

    def classe(self, familia: str) -> str:
        """`nao_se_aplica`, `obrigatoria` ou `se_ofertada`, a primeira lista que casar, nessa ordem; senão `opcional`."""
        for nome in ("nao_se_aplica", "obrigatoria", "se_ofertada"):
            if any(fnmatchcase(familia.lower(), padrao.lower()) for padrao in getattr(self, nome)):
                return nome
        return "opcional"


def caminho_perfil_padrao() -> Path:
    return Path(os.environ.get("SENTINELA_PERFIL_PADRAO", CAMINHO_PERFIL_PADRAO))


def carregar_perfil_padrao(caminho: Path | str | None = None) -> PerfilPadrao:
    caminho = Path(caminho) if caminho else caminho_perfil_padrao()
    if not caminho.is_file():
        raise ValueError(f"Perfil padrão de obrigatoriedade inexistente: {caminho}.")
    try:
        return PerfilPadrao.model_validate(yaml.safe_load(caminho.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValidationError) as erro:
        raise ValueError(f"Perfil padrão de obrigatoriedade inválido ({caminho.name}): {erro}") from erro


RE_PUBLICO = re.compile(r"(?:^|[_-])(personal|business)(?:$|[_-])")


def chave_de_oferta(dominios: ConfigDominios, familia: str) -> tuple[str, str | None, str | None] | None:
    """O produto da família, pelo qual se sabe se o Dream Bank o oferece: (domínio, produto, público), com o produto
    None no domínio sem produtos (ou em "Outros") e o público `personal` ou `business` quando o nome da família o diz
    (os dados abertos de cada produto vêm separados para pessoa natural e jurídica); None em "Sem domínio"."""
    dominio = dominios.dominio_da_familia(familia)
    if dominio == SEM_DOMINIO:
        return None
    publico = RE_PUBLICO.search(familia.lower())
    return dominio, dominios.produto_da_familia(familia), publico.group(1) if publico else None


def ofertada(chave: tuple[str, str | None, str | None], ofertas: set[tuple[str, str | None, str | None]]) -> bool:
    """O produto é ofertado quando o Dream Bank declara alguma família dele; a família de um público só, quando
    declara alguma família do produto para o mesmo público."""
    dominio, produto, publico = chave
    return any(o[:2] == (dominio, produto) and (publico is None or o[2] == publico) for o in ofertas)


def exigencias(conn: sqlite3.Connection, dominios: ConfigDominios, perfil: PerfilPadrao, familias: set[str],
               declaradas: set[str]) -> dict[str, tuple[str, str]]:
    """{família: (exigência, origem)}. O perfil por marca vale antes do padrão: obrigatória em alguma marca é
    obrigatória; não se aplica em todas as que a citam deixa de ser exigida; o resto do que ele cita é opcional. No
    padrão, a família `se_ofertada` é exigida quando o Dream Bank declara alguma família do mesmo produto (e do mesmo
    público, na família de pessoa natural ou jurídica)."""
    por_marca: dict[str, list[str]] = defaultdict(list)
    for linha in conn.execute("SELECT familia_api, obrigatoriedade FROM perfil_obrigatoriedade"):
        por_marca[linha["familia_api"]].append(linha["obrigatoriedade"])
    ofertas = {chave for familia in declaradas if (chave := chave_de_oferta(dominios, familia))}
    saida: dict[str, tuple[str, str]] = {}
    for familia in familias | declaradas | set(por_marca):
        if valores := por_marca.get(familia):
            if "obrigatoria" in valores:
                saida[familia] = ("obrigatoria", "perfil da marca")
            elif all(v == "nao_se_aplica" for v in valores):
                saida[familia] = ("nao_se_aplica", "perfil da marca")
            else:
                saida[familia] = ("opcional", "perfil da marca")
            continue
        classe = perfil.classe(familia)
        if classe == "se_ofertada":
            chave = chave_de_oferta(dominios, familia)
            classe = "opcional" if chave is None else "ofertada" if ofertada(chave, ofertas) else "nao_ofertada"
        saida[familia] = (classe, "perfil padrão")
    return saida


# --- operações do catálogo do portal --------------------------------------------------------------------------------

_OPERACOES: dict[tuple[str, str | None], int | None] = {}


def _contar_operacoes(caminho: Path) -> int | None:
    try:
        carregador = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        openapi = yaml.load(caminho.read_text(encoding="utf-8"), Loader=carregador)  # noqa: S506 (carregador seguro)
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    if not isinstance(openapi, dict):
        return None
    return sum(1 for operacoes in (openapi.get("paths") or {}).values() if isinstance(operacoes, dict)
               for metodo in operacoes if str(metodo).lower() in METODOS_HTTP)


def operacoes_do_catalogo(conn: sqlite3.Connection, dados: Path) -> list[tuple[str | None, int | None]]:
    """(API, operações) de cada API do catálogo do portal com o YAML baixado: método × caminho do YAML. A contagem
    fica em memória pelo arquivo e pelo hash, porque o YAML só muda com a coleta."""
    saida = []
    for linha in conn.execute("SELECT caminho, yaml_arquivo, yaml_sha256 FROM api_endpoint "
                              "WHERE yaml_baixado = 1 AND yaml_arquivo IS NOT NULL"):
        chave = (linha["yaml_arquivo"], linha["yaml_sha256"])
        if chave not in _OPERACOES:
            _OPERACOES[chave] = _contar_operacoes(dados / linha["yaml_arquivo"])
        saida.append((api_da_rota(linha["caminho"]), _OPERACOES[chave]))
    return saida


# --- gaps -----------------------------------------------------------------------------------------------------------

def prioridade(prazo: date | None, hoje: date) -> str:
    """Pelo prazo do marco: vencido é Alta, até 90 dias é Média, o resto (mais longe ou sem prazo) é Baixa."""
    if prazo is None:
        return "baixa"
    dias = (prazo - hoje).days
    return "alta" if dias < 0 else "media" if dias <= DIAS_PRIORIDADE_MEDIA else "baixa"


RE_PALAVRA = re.compile(r"[a-z]{3,}")
PALAVRAS_IGNORADAS = {"api", "apis", "and", "the"}


def familias_da_certificacao(nomes: NomesDeDominio, dominios: ConfigDominios, universo: set[str], frente: str,
                             certificacao: str) -> tuple[str | None, list[str]]:
    """(domínio, famílias) de uma certificação: o domínio e o produto pelo nome em português ("Cartões de Crédito",
    "API de Empréstimos"), as públicas quando a frente é de dados abertos e, com os termos em inglês entre parênteses
    ("Loans Personal"), as famílias que têm todos eles. Uma restrição que não deixa nenhuma família é ignorada."""
    local = nomes.localizar(certificacao, frente)
    if local is None:
        return None, []
    dominio, produto = local
    candidatas = {f for f in universo if dominios.dominio_da_familia(f) == dominio
                  and (produto is None or dominios.produto_da_familia(f) == produto)}

    def restringir(condicao: Callable[[str], bool]) -> None:
        nonlocal candidatas
        candidatas = {f for f in candidatas if condicao(f)} or candidatas

    publica = "dados abertos" in sem_acento(f"{frente} {certificacao}")
    restringir(lambda f: (dominios.acesso_da_familia(f) == ACESSO_PUBLICO) == publica)
    termos = [p for p in RE_PALAVRA.findall(sem_acento(" ".join(re.findall(r"\(([^)]*)\)", certificacao))))
              if p not in PALAVRAS_IGNORADAS]
    if termos:
        restringir(lambda f: all(t in re.sub(r"[^a-z]", "", f.lower()) for t in termos))
    return dominio, sorted(candidatas)


def _gap(verificacao: str, *, familias: list[str], dominio: str, descricao: str, hoje: date, prazo: str | None = None,
         marca: str | None = None, exemplo: bool = False, titulo: str | None = None) -> dict:
    regra = VERIFICACOES[verificacao]
    dia_prazo = dia(prazo)
    return {
        "verificacao": verificacao, "verificacao_nome": regra["nome"], "fonte": regra["fonte"],
        "fonte_nome": FONTES_GAP[regra["fonte"]], "familias": familias, "dominio": dominio,
        "titulo": titulo or ", ".join(familias) or "—", "descricao": descricao, "marca": marca,
        "prazo": dia_prazo.isoformat() if dia_prazo else None,
        "dias": (dia_prazo - hoje).days if dia_prazo else None,
        "prioridade": prioridade(dia_prazo, hoje), "acao": regra["acao"], "externo": bool(regra.get("externo")),
        "exemplo": exemplo,
    }


def _dominio_das_familias(dominios: ConfigDominios, familias: list[str], padrao: str | None = None) -> str:
    achados = [d for f in familias if (d := dominios.dominio_da_familia(f)) != SEM_DOMINIO]
    return achados[0] if achados else padrao or SEM_DOMINIO


def gaps_do_cruzamento(conn: sqlite3.Connection, dominios: ConfigDominios, por_api: dict[str, str], hoje: date,
                       exemplo: bool) -> list[dict]:
    marcas = {linha["id"]: linha["nome"] for linha in conn.execute("SELECT id, nome FROM marca")}
    saida = []
    for linha in conn.execute("SELECT * FROM cruzamento_resultado WHERE conforme = 0 ORDER BY verificacao, chave"):
        alvo = linha["alvo"] or ""
        familia = por_api.get(alvo) if alvo.startswith("/") else alvo or None
        familias = [familia] if familia else []
        motivos = json.loads(linha["motivos"] or "[]")
        descricao = motivos[0] if motivos else alvo
        if len(motivos) > 1:
            descricao += f" (e mais {len(motivos) - 1})"
        saida.append(_gap(linha["verificacao"], familias=familias, dominio=_dominio_das_familias(dominios, familias),
                          descricao=descricao, hoje=hoje, prazo=linha["prazo"], exemplo=exemplo,
                          marca=marcas.get(linha["marca"], linha["marca"]) if linha["marca"] else "Backoffice unificado",
                          titulo=alvo if alvo.startswith("/") else None))
    return saida


def gaps_das_desconformidades(conn: sqlite3.Connection, dominios: ConfigDominios, por_api: dict[str, str],
                              hoje: date) -> tuple[list[dict], str | None]:
    """As versões não conformes no diretório ou em produção no último dia da tabela diária do painel."""
    ultimo = conn.execute("SELECT max(dia) FROM desconformidade_versao").fetchone()[0]
    saida = []
    for linha in conn.execute("SELECT * FROM desconformidade_versao WHERE dia = ? AND (diretorio = 'NC' OR "
                              "producao = 'NC') ORDER BY item, endpoint, versao", (ultimo,)):
        familia = por_api.get(api_da_rota("/open-banking" + linha["endpoint"]) or "")
        familias = [familia] if familia else []
        onde = " e em ".join(n for n, v in (("no diretório", linha["diretorio"]), ("produção", linha["producao"]))
                             if v == "NC")
        verificacao = "versao_a_retirar" if linha["item"].endswith("IV") else "versao_a_publicar"
        saida.append(_gap(verificacao, familias=familias, dominio=_dominio_das_familias(dominios, familias),
                          descricao=f"{linha['endpoint']} {linha['versao']}: não conforme {onde} em "
                                    f"{linha['dia'][8:10]}/{linha['dia'][5:7]}/{linha['dia'][:4]}",
                          hoje=hoje, prazo=linha["prevista"], marca=linha["marca"],
                          titulo=f"{linha['endpoint']} {linha['versao']}"))
    return saida, ultimo


def gaps_das_certificacoes(conn: sqlite3.Connection, dominios: ConfigDominios, universo: set[str],
                           hoje: date) -> list[dict]:
    nomes = NomesDeDominio(dominios)
    saida = []
    for linha in conn.execute("SELECT * FROM certificacao WHERE situacao IN ('nao_conforme', 'pendente') "
                              "ORDER BY frente, certificacao, tipo"):
        if linha["situacao"] == "nao_conforme":
            verificacao = "certificacao_nao_conforme"
        else:
            verificacao = "publicacao_pendente" if linha["tipo"] == "publicacao" else "certificacao_pendente"
        dominio, familias = familias_da_certificacao(nomes, dominios, universo, linha["frente"], linha["certificacao"])
        tipo = {"execucao": "execução", "publicacao": "publicação"}.get(linha["tipo"], linha["tipo"])
        saida.append(_gap(verificacao, familias=familias, dominio=dominio or SEM_DOMINIO, hoje=hoje,
                          prazo=linha["marco_data"], descricao=f"A {tipo} está {_situacao(linha['situacao'])}",
                          titulo=rotulo_certificacao(linha["frente"], linha["certificacao"], linha["marco"])))
    return saida


def _situacao(situacao: str) -> str:
    return {"nao_conforme": "não conforme", "pendente": "pendente"}.get(situacao, situacao)


def _ordem_gap(gap: dict) -> tuple:
    return (gap["externo"], list(PRIORIDADES).index(gap["prioridade"]), gap["prazo"] or "9999", gap["titulo"])


def status_dos_gaps(gaps: list[dict]) -> str:
    if not gaps:
        return "ok"
    return "dependencia_externa" if all(g["externo"] for g in gaps) else "desvio"


# --- a tela ---------------------------------------------------------------------------------------------------------

def _pct(parte: int, total: int) -> float | None:
    return round(100 * parte / total, 1) if total else None


def _indicador(id_: str, rotulo: str, valor, detalhes: list[str], dica: str, faixa: str = "sem") -> dict:
    return {"id": id_, "rotulo": rotulo, "valor": valor, "detalhes": detalhes, "dica": dica, "faixa": faixa}


def cobertura(conn: sqlite3.Connection, dominios: ConfigDominios, perfil: PerfilPadrao, dominio: str | None,
              hoje: date, *, dados: Path, origens_exemplo: Collection[str] = ()) -> dict:
    nomes_dominios = dominios.nomes()
    universo = {linha[0] for linha in conn.execute(
        "SELECT DISTINCT familia_api FROM marca_endpoint WHERE coalesce(familia_api, '') <> ''")}
    declaradas = {linha[0] for linha in conn.execute(
        "SELECT DISTINCT me.familia_api FROM marca_endpoint me JOIN marca m ON m.id = me.marca_id "
        "WHERE m.eh_dream_bank = 1 AND coalesce(me.familia_api, '') <> ''")}
    exigencia = exigencias(conn, dominios, perfil, universo, declaradas)
    exigidas = {f for f, (e, _) in exigencia.items() if e in EXIGIDAS}
    escopo = exigidas | declaradas
    por_api = familias_por_api(conn)

    gaps = [_gap("exigida_nao_declarada", familias=[f], dominio=dominios.dominio_da_familia(f), hoje=hoje,
                 descricao=f"{f} é {EXIGENCIAS[exigencia[f][0]].lower()} pelo {exigencia[f][1]}, e nenhuma marca do "
                           "Dream Bank a declara no diretório")
            for f in sorted(exigidas - declaradas)]
    cruzamento = leitura_interna(conn, "cruzamento", "resultado", origens_exemplo)
    if cruzamento is not None:
        gaps += gaps_do_cruzamento(conn, dominios, por_api, hoje, cruzamento)
    desconformidades, dia_desconformidades = gaps_das_desconformidades(conn, dominios, por_api, hoje)
    gaps += desconformidades
    gaps += gaps_das_certificacoes(conn, dominios, universo, hoje)

    def no_filtro(dominio_id: str) -> bool:
        return dominio is None or dominio_id == dominio

    gaps = sorted((g for g in gaps if no_filtro(g["dominio"])), key=_ordem_gap)
    for g in gaps:
        g["dominio_nome"] = nomes_dominios.get(g["dominio"], NOME_SEM_DOMINIO)
        g["prioridade_nome"] = PRIORIDADES[g["prioridade"]]
    universo_f = {f for f in universo if no_filtro(dominios.dominio_da_familia(f))}
    escopo_f = {f for f in escopo if no_filtro(dominios.dominio_da_familia(f))}

    gaps_familia: dict[str, list[dict]] = defaultdict(list)
    for g in gaps:
        for f in g["familias"]:
            gaps_familia[f].append(g)
    familias = {}
    for f in sorted(escopo_f | {f for g in gaps for f in g["familias"]}):
        reais = [g for g in gaps_familia[f] if not g["exemplo"]]
        status = status_dos_gaps(reais)
        e, origem = exigencia.get(f, ("opcional", "perfil padrão"))
        familias[f] = {
            "familia": f, "dominio": dominios.dominio_da_familia(f), "macrogrupo": dominios.macrogrupo_da_familia(f),
            "exigencia": e, "exigencia_nome": EXIGENCIAS[e], "origem": origem, "declarada": f in declaradas,
            "status": status, "status_nome": STATUS[status], "gaps": len(reais),
            "gaps_exemplo": len(gaps_familia[f]) - len(reais),
        }
    no_escopo = [familias[f] for f in sorted(escopo_f)]
    contagem = {s: sum(1 for x in no_escopo if x["status"] == s) for s in STATUS}
    so_exemplo = sum(1 for x in no_escopo if x["status"] == "ok" and x["gaps_exemplo"])

    operacoes = operacoes_do_catalogo(conn, dados)
    ops_f = [(api, n) for api, n in operacoes
             if dominio is None or (por_api.get(api or "") and no_filtro(dominios.dominio_da_familia(por_api[api])))]
    ilegiveis = sum(1 for _, n in ops_f if n is None)
    detalhes_ops = [f"em {len(ops_f)} APIs do catálogo do portal"]
    if ilegiveis:
        detalhes_ops.append(f"{ilegiveis} YAML sem leitura")
    indicadores = [
        _indicador("familias", "Famílias regulatórias", len(universo_f),
                   [f"{len(escopo_f)} do Dream Bank", f"{sum(1 for f in escopo_f if f in exigidas)} exigidas pelo perfil",
                    f"{sum(1 for f in escopo_f if f in declaradas)} declaradas no diretório"],
                   "As famílias de API do diretório, de todos os participantes. As do Dream Bank são as que ele declara "
                   "mais as exigidas pelo perfil de obrigatoriedade."),
        _indicador("operacoes", "Operações mapeadas", sum(n or 0 for _, n in ops_f), detalhes_ops,
                   "Método × caminho nos YAMLs do catálogo do portal (a versão de referência de cada API)."),
        _indicador("ok", "Famílias OK", contagem["ok"],
                   [f"{round(_pct(contagem['ok'], len(no_escopo)) or 0)}% das {len(no_escopo)} do Dream Bank"],
                   "As famílias do Dream Bank sem nenhum gap real.",
                   "verde" if no_escopo and contagem["ok"] == len(no_escopo) else "sem"),
        _indicador("desvio", "Famílias com desvio", contagem["desvio"],
                   [*([f"{contagem['dependencia_externa']} com dependência externa"]
                      if contagem["dependencia_externa"] else []),
                    *([f"{so_exemplo} com gap só na massa de exemplo, fora da conta"] if so_exemplo else [])],
                   "As famílias do Dream Bank com algum gap que depende do Dream Bank. A publicação pendente da "
                   "certificação depende da estrutura e conta como dependência externa.",
                   "vermelho" if contagem["desvio"] else "verde"),
    ]

    macrogrupos = []
    for m in dominios.macrogrupos:
        do_macro = sorted(f for f in exigidas if f in escopo_f and dominios.macrogrupo_da_familia(f) == m.id)
        declaradas_macro = [f for f in do_macro if f in declaradas]
        macrogrupos.append({"id": m.id, "nome": m.nome, "exigidas": len(do_macro), "declaradas": len(declaradas_macro),
                            "pct": _pct(len(declaradas_macro), len(do_macro)),
                            "faltando": [f for f in do_macro if f not in declaradas]})

    status_geral = [{"id": s, "nome": nome, "familias": contagem[s], "pct": _pct(contagem[s], len(no_escopo))}
                    for s, nome in STATUS.items()]

    por_dominio = []
    ids = [d.id for d in dominios.dominios] + [SEM_DOMINIO]
    for dominio_id in ids:
        fams = [x for x in no_escopo if x["dominio"] == dominio_id]
        do_dominio = [g for g in gaps if g["dominio"] == dominio_id]
        if not fams and not do_dominio:
            continue
        reais = [g for g in do_dominio if not g["exemplo"]]
        status = status_dos_gaps(reais)
        principal = reais[0] if reais else None
        por_dominio.append({
            "id": dominio_id, "nome": nomes_dominios.get(dominio_id, NOME_SEM_DOMINIO), "status": status,
            "status_nome": STATUS[status], "ok": sum(1 for x in fams if x["status"] == "ok"), "total": len(fams),
            "gaps": len(reais), "gaps_exemplo": len(do_dominio) - len(reais),
            "acao": principal["acao"] if principal else None,
            "acao_gap": principal["titulo"] if principal else None,
            "familias": [x for x in familias.values() if x["dominio"] == dominio_id],
        })

    celulas = []
    for p in PRIORIDADES:
        for d in por_dominio:
            do_par = [g for g in gaps if g["prioridade"] == p and g["dominio"] == d["id"]]
            if do_par:
                celulas.append({"prioridade": p, "dominio": d["id"],
                                "gaps": sum(1 for g in do_par if not g["exemplo"]),
                                "exemplo": sum(1 for g in do_par if g["exemplo"])})
    marcas_perfil = conn.execute("SELECT count(DISTINCT marca_id) FROM perfil_obrigatoriedade").fetchone()[0]
    return {
        "dominio": dominio,
        "hoje": hoje.isoformat(),
        "indicadores": indicadores,
        "macrogrupos": macrogrupos,
        "status_geral": status_geral,
        "dominios": por_dominio,
        "gaps": gaps,
        "concentracao": {
            "prioridades": [{"id": p, "nome": n} for p, n in PRIORIDADES.items()],
            "dominios": [{"id": d["id"], "nome": d["nome"]} for d in por_dominio if any(
                c["dominio"] == d["id"] for c in celulas)],
            "celulas": celulas,
            "dias_media": DIAS_PRIORIDADE_MEDIA,
        },
        "fontes": {
            "perfil": {"segmento": perfil.segmento, "fonte": perfil.fonte, "marcas": marcas_perfil},
            "cruzamento": None if cruzamento is None else "exemplo" if cruzamento else "real",
            "desconformidades": dia_desconformidades,
            "certificacoes": conn.execute("SELECT count(*) FROM certificacao").fetchone()[0],
            "catalogo": len(operacoes),
        },
    }


def criar_router(abrir_conexao: Callable[[], sqlite3.Connection], dominios: ConfigDominios, perfil: PerfilPadrao, *,
                 origens_exemplo: Callable[[sqlite3.Connection], Collection[str]] = lambda conn: (),
                 dados: Callable[[], Path] = diretorio_dados,
                 relogio: Callable[[], datetime] = lambda: datetime.now(FUSO)) -> APIRouter:
    router = APIRouter()

    @router.get("/api/cobertura")
    def consultar(dominio: str | None = None) -> dict:
        """A cobertura das famílias de API do Dream Bank pelo perfil de obrigatoriedade e os gaps por domínio (#61)."""
        filtros = filtros_globais(dominios, None, dominio)
        conn = abrir_conexao()
        try:
            return cobertura(conn, dominios, perfil, filtros.dominio, relogio().astimezone(FUSO).date(), dados=dados(),
                             origens_exemplo=origens_exemplo(conn))
        finally:
            conn.close()

    return router
