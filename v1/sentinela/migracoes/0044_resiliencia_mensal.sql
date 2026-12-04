-- #57: o histórico mensal do [BSC] Resiliência de APIs, para a tela Conformidade. O painel só traz a safra fechada
-- (o último mês completo) e a corrente (a prévia do mês em andamento); o veredito grava as duas a cada leitura, e o
-- mês passado fica, para a tendência. A prévia nunca substitui a safra fechada do mesmo mês.
CREATE TABLE resiliencia_mes (
    mes                       TEXT PRIMARY KEY,      -- aaaa-mm
    safra                     TEXT NOT NULL CHECK (safra IN ('fechada', 'previa')),
    ate                       TEXT NOT NULL,         -- aaaa-mm-dd: o último dia com dado
    publicada_em              TEXT,                  -- aaaa-mm-dd: "Dados Publicados em"
    disponibilidade           REAL,                  -- fração de 0 a 1, do Dream Bank no mês (visão geral do painel)
    chamadas_validas          INTEGER,
    apis_nc_disponibilidade   INTEGER,
    tempo_resposta            REAL,                  -- a razão do tempo de resposta pelo SLA (1 = 100% do SLA)
    volume                    INTEGER,
    apis_nc_tempo             INTEGER,
    limiar_diario             REAL NOT NULL,         -- disponibilidade diária mínima (95%)
    limiar_longo              REAL NOT NULL,         -- disponibilidade de longo prazo mínima (99,5%): a meta
    dashboard_id              TEXT,
    lido_em                   TEXT NOT NULL
);

CREATE TABLE resiliencia_api_mes (
    mes                 TEXT NOT NULL REFERENCES resiliencia_mes (mes) ON DELETE CASCADE,
    marca               TEXT NOT NULL DEFAULT '',   -- a "casa" do painel
    metodo              TEXT NOT NULL DEFAULT '',
    endpoint            TEXT NOT NULL,
    chamadas_validas    INTEGER,
    disponibilidade     REAL,
    dias_fora_diaria    INTEGER,
    dias_fora_longa     INTEGER,
    nc_disponibilidade  INTEGER NOT NULL DEFAULT 0 CHECK (nc_disponibilidade IN (0, 1)),
    volume              INTEGER,
    tempo_resposta      REAL,
    dias_fora_100       INTEGER,
    dias_fora_120       INTEGER,
    nc_tempo            INTEGER NOT NULL DEFAULT 0 CHECK (nc_tempo IN (0, 1)),
    PRIMARY KEY (mes, marca, metodo, endpoint)
);
