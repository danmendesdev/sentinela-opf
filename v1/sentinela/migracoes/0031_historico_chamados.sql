-- #30: o histórico dos chamados do Dream Bank no Service Desk, desde 07/2024, pela tabela de detalhe da aba Visão
-- Geral do dashboard "Controle de Tickets do Service Desk (SysAid)" do QuickSight, lido do que a #11 já exportou. A
-- API do Service Desk só devolve os abertos e alguns recentes. Fonte `historico_chamados`. Nunca guarda o título, a
-- descrição, a solução nem o nome de pessoas ou equipes.

-- Estado da última leitura do painel (uma linha só).
CREATE TABLE chamado_historico_painel (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    dashboard_id TEXT,
    visual_id TEXT,                       -- dashboard_visual.id da tabela de detalhe lida
    erro TEXT,                            -- por que o painel não foi lido; NULL depois de uma leitura
    linhas INTEGER NOT NULL DEFAULT 0,    -- chamados lidos na tabela de detalhe
    ignoradas INTEGER NOT NULL DEFAULT 0, -- linhas sem número de chamado ou sem data de solicitação
    total_painel INTEGER,                 -- chamados que o painel conta nos agregados da aba; NULL sem agregado
    base_em TEXT,                         -- aaaa-mm-dd: a data mais recente da tabela (solicitação ou encerramento)
    exportado_em TEXT,
    lido_em TEXT NOT NULL
);

-- Um chamado do Dream Bank como o painel mostrou na última leitura em que apareceu. O chamado que some do painel
-- fica, com presente = 0: o histórico só cresce.
CREATE TABLE chamado_historico (
    numero INTEGER PRIMARY KEY,           -- o número do chamado no Service Desk (o mesmo id da tabela chamado)
    tipo TEXT,                            -- tipo de registro: "Incidente", "Solicitação de Serviço"
    categoria TEXT,
    subcategoria TEXT,
    terceiro_nivel TEXT,
    aberto_em TEXT NOT NULL,              -- aaaa-mm-dd: data de solicitação
    encerrado_em TEXT,                    -- aaaa-mm-dd: data de encerramento
    prazo_em TEXT,                        -- aaaa-mm-dd: prazo do SLA
    situacao TEXT,                        -- o status como o painel escreve
    aberto INTEGER NOT NULL CHECK (aberto IN (0, 1)),
    sla TEXT,                             -- a situação do SLA como o painel escreve ("Dentro do SLA", "Sem SLA"...)
    reaberturas INTEGER NOT NULL DEFAULT 0,
    presente INTEGER NOT NULL DEFAULT 1 CHECK (presente IN (0, 1)),
    lido_em TEXT NOT NULL
);

CREATE INDEX idx_chamado_historico_categoria ON chamado_historico (categoria, subcategoria, terceiro_nivel);
