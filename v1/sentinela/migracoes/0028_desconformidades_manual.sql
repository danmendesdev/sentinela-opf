-- #13: o porquê de cada item do Manual de Monitoramento por mês, pelo painel "Área de gestão de desconformidades
-- 2.0" do QuickSight, lido do que a #11 já exportou. Fonte `desconformidades`.

-- Estado da última leitura de cada aba do painel.
CREATE TABLE desconformidade_leitura_painel (
    aba TEXT PRIMARY KEY,                 -- o prefixo da aba: "2.2.I", "2.3", "2.6.I"
    item TEXT,                            -- o item do manual da aba: "2.2 I", "2.3", "2.6.1"
    nome_aba TEXT,                        -- a aba como o painel escreve
    dashboard_id TEXT,
    visuais INTEGER,                      -- visuais da aba lidos
    linhas INTEGER,
    nao_entendidas INTEGER NOT NULL DEFAULT 0,
    outros_conglomerados INTEGER NOT NULL DEFAULT 0,   -- linhas de outro conglomerado, deixadas de fora
    inicio TEXT,                         -- primeiro mês lido (aaaa-mm)
    fim TEXT,
    exportado_em TEXT,                    -- a exportação mais antiga entre os visuais lidos
    erro TEXT,                            -- por que não deu para ler; NULL depois de uma leitura
    lido_em TEXT NOT NULL
);

-- A situação de cada item por mês no painel e os motivos dela.
CREATE TABLE desconformidade_mensal (
    item TEXT NOT NULL,
    mes TEXT NOT NULL,                    -- aaaa-mm
    situacao TEXT CHECK (situacao IN ('C', 'NC')),   -- NULL quando o painel só traz o detalhe do mês
    motivos TEXT NOT NULL DEFAULT '[]',   -- JSON: [{"dimensao", "situacao" (C, NC ou null), "texto"}]
    aba TEXT NOT NULL,
    dashboard_id TEXT,
    lido_em TEXT NOT NULL,
    PRIMARY KEY (item, mes)
);

CREATE INDEX idx_desconformidade_mensal_aba ON desconformidade_mensal (aba);
