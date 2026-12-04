-- #44: as certificações e as publicações de API do Dream Bank, por certificação e marco, pelo dashboard "Painel Geral
-- de Certificações" do QuickSight, lido do que a #11 já exportou. Fonte `certificacoes`. Do ecossistema ficam só os
-- totais por certificação, nunca o nome de outra instituição.

-- Estado da última leitura do painel (uma linha só).
CREATE TABLE certificacao_painel (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    dashboard_id TEXT,
    erro TEXT,                            -- por que o painel não foi lido; NULL depois de uma leitura
    lido_em TEXT NOT NULL
);

-- Estado da última leitura de cada tabela de certificação (um visual do painel).
CREATE TABLE certificacao_tabela (
    visual_id TEXT PRIMARY KEY,           -- dashboard_visual.id
    aba TEXT NOT NULL,
    tabela TEXT NOT NULL,                 -- o título do visual
    linhas INTEGER NOT NULL DEFAULT 0,
    linhas_dream_bank INTEGER NOT NULL DEFAULT 0,
    certificacoes INTEGER NOT NULL DEFAULT 0,          -- quantas certificações do Dream Bank saíram dela
    nao_entendidas INTEGER NOT NULL DEFAULT 0,         -- valores de situação desconhecidos nas linhas do Dream Bank
    erro TEXT,                            -- "sem cabeçalho no CSV"...; NULL depois de uma leitura
    referencia_em TEXT,                   -- até quando vai a base da aba ("Data ingestão de dados")
    exportado_em TEXT,
    lido_em TEXT NOT NULL
);

-- Uma linha por certificação (ou publicação) e marco do Dream Bank, como a tabela mostra hoje.
CREATE TABLE certificacao (
    id INTEGER PRIMARY KEY,
    visual_id TEXT NOT NULL,
    aba TEXT NOT NULL,
    frente TEXT NOT NULL,                 -- a aba sem "Certificação -": "API de Empréstimos", "CIBA"...
    tipo TEXT NOT NULL CHECK (tipo IN ('execucao', 'publicacao', 'conformidade')),
    certificacao TEXT NOT NULL,           -- "API de Empréstimos v2.6.0", "Contas (personal) v1.1.0"...
    marco TEXT,                           -- "M.100", "M.50", "A2"...; NULL sem marco na tabela
    marco_data TEXT,                      -- aaaa-mm-dd, só quando o painel traz
    situacao TEXT NOT NULL CHECK (situacao IN ('conforme', 'nao_conforme', 'pendente', 'nao_aplica')),
    situacao_marco TEXT CHECK (situacao_marco IN ('conforme', 'nao_conforme', 'nao_aplica')),
    situacao_painel TEXT,                 -- a situação de hoje como o painel escreve (a pior entre as linhas)
    testes_necessarios INTEGER,
    testes_sucesso INTEGER,
    testes_falha INTEGER,
    testes_nunca INTEGER,                 -- testes nunca executados
    linhas INTEGER NOT NULL,              -- linhas do Dream Bank na tabela
    linhas_pendentes INTEGER NOT NULL,    -- delas, as não conformes ou pendentes
    ecossistema_avaliados INTEGER NOT NULL DEFAULT 0,  -- conglomerados com situação (sem N/A) na tabela
    ecossistema_conformes INTEGER NOT NULL DEFAULT 0,  -- deles, os conformes ou publicados hoje
    lido_em TEXT NOT NULL
);

CREATE INDEX idx_certificacao_visual ON certificacao (visual_id);
