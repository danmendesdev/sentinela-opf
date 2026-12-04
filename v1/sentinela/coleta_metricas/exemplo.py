"""Coletor de exemplo: dados fictícios e determinísticos para as telas funcionarem
antes dos coletores reais. Tudo o que ele produz é gravado com exemplo = 1.

O cursor é o número da rodada. Cada rodada segue um roteiro cíclico de falhas
ativas, que mostra resolução (falha que some), reincidência (falha que volta) e
tendência (10 problemas, depois 9).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from sentinela.coleta_metricas.orquestrador import MetricasFonte, ResultadoColeta
from sentinela.nucleo import Deteccao


@dataclass(frozen=True)
class Falha:
    rota: str
    descricao: str
    familia_api: str
    marca: str


@dataclass(frozen=True)
class Roteiro:
    tipo: str | None
    falhas: tuple[Falha, ...]
    ativas_por_rodada: tuple[frozenset[int], ...]
    completude_por_rodada: tuple[tuple[int, int], ...]
    aderencia_tipo: str
    aderencia_por_rodada: tuple[float, ...] = ()
    evidencia_tipo: str | None = None
    titulo: str = "{descricao} em {rota}"  # #34: o nome do grupo; recebe a rota e a descrição da falha
    triar: bool = False  # #32: a falha nasce a triar, sem problema (como o chamado do Service Desk)
    item: str | None = None  # item do Manual de Monitoramento do assunto


_MQD = (
    Falha("/open-banking/accounts/v2/accounts", "Campo obrigatório 'brandName' ausente na resposta", "contas", "Dream Bank"),
    Falha("/open-banking/accounts/v2/accounts/{accountId}/balances", "Saldo com mais de duas casas decimais", "contas", "Dream Bank"),
    Falha("/open-banking/credit-cards-accounts/v2/accounts", "Enum 'productType' fora do domínio", "cartao_credito", "Dream Bank"),
    Falha("/open-banking/customers/v2/personal/identifications", "Documento sem dígito verificador válido", "cadastro", "Dream Invest"),
    Falha("/open-banking/customers/v2/personal/financial-relations", "Data de início do relacionamento no futuro", "cadastro", "Dream Invest"),
    Falha("/open-banking/loans/v2/contracts", "Taxa efetiva anual ausente", "emprestimos", "Dream Bank"),
    Falha("/open-banking/financings/v2/contracts", "Parcelas sem data de vencimento", "financiamentos", "Dream Bank"),
    Falha("/open-banking/invoice-financings/v2/contracts", "Moeda diferente de BRL sem conversão", "direitos_creditorios", "Dream Trade"),
    Falha("/open-banking/unarranged-accounts-overdraft/v2/contracts", "Paginação com 'totalRecords' inconsistente", "adiantamento_depositantes", "Dream Bank"),
    Falha("/open-banking/resources/v3/resources", "Recurso listado sem status", "recursos", "Dream Trade"),
)
_FVP = (
    Falha("/open-banking/payments/v4/pix/payments", "Tempo de resposta acima do limite no POST", "pagamentos", "Dream Bank"),
    Falha("/open-banking/consents/v3/consents", "Revogação não refletida no GET seguinte", "consentimentos", "Dream Bank"),
    Falha("/open-banking/automatic-payments/v2/recurring-payments", "Erro 500 em agendamento recorrente", "pagamentos_automaticos", "Dream Invest"),
    Falha("/open-banking/enrollments/v2/enrollments", "Fluxo de vínculo sem redirecionamento", "jsr", "Dream Bank"),
)
_CHAMADOS = (
    Falha("chamado/EX-1042", "Chamado de exemplo aberto, com o prazo próximo", "service_desk", "Dream Bank"),
    Falha("chamado/EX-1057", "Chamado de exemplo aberto, com o prazo próximo", "service_desk", "Dream Invest"),
)

ROTEIROS: dict[str, Roteiro] = {
    "catalogo_openapi": Roteiro(
        tipo=None, falhas=(), ativas_por_rodada=(frozenset(),),
        completude_por_rodada=((96, 128), (104, 128), (110, 130), (118, 130), (124, 130), (129, 130)),
        aderencia_tipo="fixa", aderencia_por_rodada=(1.0,),
    ),
    "informes": Roteiro(
        tipo=None, falhas=(), ativas_por_rodada=(frozenset(),),
        completude_por_rodada=((30, 42), (34, 42), (38, 43), (40, 43), (42, 44), (43, 44)),
        aderencia_tipo="fixa", aderencia_por_rodada=(1.0,),
    ),
    "diretorio": Roteiro(
        tipo=None, falhas=(), ativas_por_rodada=(frozenset(),),
        completude_por_rodada=((780, 840), (812, 840), (836, 842), (842, 842), (842, 845), (845, 845)),
        aderencia_tipo="fixa", aderencia_por_rodada=(1.0,),
    ),
    "guia_ux": Roteiro(
        tipo=None, falhas=(), ativas_por_rodada=(frozenset(),),
        completude_por_rodada=((12, 31), (16, 31), (20, 31), (22, 31), (24, 31), (24, 31)),
        aderencia_tipo="fixa", aderencia_por_rodada=(1.0,),
    ),
    "service_desk": Roteiro(
        tipo="chamado", falhas=_CHAMADOS, triar=True,
        ativas_por_rodada=(frozenset({0}), frozenset({0, 1}), frozenset({1}), frozenset(), frozenset({0}), frozenset({0})),
        completude_por_rodada=((14, 20), (16, 21), (19, 22), (21, 22), (22, 23), (21, 23)),
        aderencia_tipo="calculada", aderencia_por_rodada=(0.95, 0.9, 0.95, 1.0, 0.96, 0.93),
        evidencia_tipo="chamado", titulo="Chamado de exemplo: {rota}",
    ),
    "mqd": Roteiro(
        tipo="mqd", falhas=_MQD,
        ativas_por_rodada=(
            frozenset(range(10)),
            frozenset(range(9)),
            frozenset(range(9)) - {2},
            frozenset(range(8)),
            frozenset(range(7)),
            frozenset(range(6)),
        ),
        completude_por_rodada=((3, 4), (3, 4), (4, 4), (4, 4), (4, 5), (5, 5)),
        aderencia_tipo="contagem", evidencia_tipo="anexo", titulo="Erro de qualidade de dados em {rota}: {descricao}",
        item="2.5",
    ),
    "fvp": Roteiro(
        tipo="fvp", falhas=_FVP,
        ativas_por_rodada=(
            frozenset({0, 1, 2}), frozenset({0, 1}), frozenset({0, 1, 3}),
            frozenset({0}), frozenset({0, 2}), frozenset({0}),
        ),
        completude_por_rodada=((1, 2), (2, 2), (2, 2), (2, 3), (3, 3), (3, 3)),
        aderencia_tipo="contagem", evidencia_tipo="anexo", titulo="FVP reprova {rota}: {descricao}",
        item="2.2 II",
    ),
}


class ColetorExemplo:
    exemplo = True

    def __init__(self, fonte_id: str) -> None:
        if fonte_id not in ROTEIROS:
            raise ValueError(f"não há roteiro de exemplo para a fonte '{fonte_id}'")
        self.fonte_id = fonte_id
        self._roteiro = ROTEIROS[fonte_id]
        self._rodada = 0

    @staticmethod
    def _escolher(sequencia: tuple, rodada: int):
        return sequencia[rodada % len(sequencia)]

    def coletar(self, conn: sqlite3.Connection, cursor: str | None, agora: datetime) -> ResultadoColeta:
        self._rodada = int(cursor) + 1 if cursor is not None else 0
        roteiro = self._roteiro
        if roteiro.tipo is None:
            numerador, _ = self._escolher(roteiro.completude_por_rodada, self._rodada)
            return ResultadoColeta(cursor=str(self._rodada), itens_novos=numerador if self._rodada == 0 else 6)

        ativas = self._escolher(roteiro.ativas_por_rodada, self._rodada)
        deteccoes = [
            Deteccao(
                origem=self.fonte_id,
                rota=roteiro.falhas[i].rota,
                tipo=roteiro.tipo,
                descricao=roteiro.falhas[i].descricao,
                titulo=roteiro.titulo.format(rota=roteiro.falhas[i].rota, descricao=roteiro.falhas[i].descricao),
                familia_api=roteiro.falhas[i].familia_api,
                marca=roteiro.falhas[i].marca,
                evidencia_tipo=roteiro.evidencia_tipo,
                evidencia_id=f"exemplo-{self.fonte_id}-{self._rodada}",
                nome=roteiro.falhas[i].descricao if roteiro.triar else "",
                triar=roteiro.triar,
                item=roteiro.item,
                referencia=f"chamado:{roteiro.falhas[i].rota.removeprefix('chamado/')}" if roteiro.triar else None,
            )
            for i in sorted(ativas)
        ]
        return ResultadoColeta(
            cursor=str(self._rodada),
            itens_novos=1,
            itens_alterados=len(deteccoes),
            retratos=[(f"{self.fonte_id}:exemplo", deteccoes)],
        )

    def metricas(self, conn: sqlite3.Connection, agora: datetime) -> MetricasFonte:
        roteiro = self._roteiro
        numerador, denominador = self._escolher(roteiro.completude_por_rodada, self._rodada)
        aderencia = None
        if roteiro.aderencia_por_rodada:
            aderencia = self._escolher(roteiro.aderencia_por_rodada, self._rodada)
        return MetricasFonte.por_razao(
            numerador, denominador, roteiro.aderencia_tipo,
            aderencia=aderencia, detalhes={"rodada_exemplo": self._rodada},
        )
