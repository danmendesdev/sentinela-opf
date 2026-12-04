-- #62: o retrato diário dos indicadores da visão executiva, para a variação contra o período anterior dos que não têm
-- histórico na origem (famílias, endpoints, squads, gaps e entregas). Uma linha por dia (no fuso de Brasília), domínio
-- ('*' sem o filtro) e indicador; a última consulta do dia vale.
CREATE TABLE retrato_executivo (
    dia        TEXT NOT NULL,
    dominio    TEXT NOT NULL,
    indicador  TEXT NOT NULL,
    valor      REAL NOT NULL,
    exemplo    INTEGER NOT NULL DEFAULT 0 CHECK (exemplo IN (0, 1)),
    gravado_em TEXT NOT NULL,
    PRIMARY KEY (dia, dominio, indicador)
);
