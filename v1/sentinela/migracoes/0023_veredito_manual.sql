-- #31: veredito do Manual de Monitoramento pelo painel "Painel Consolidador Métricas Regulatórias" do QuickSight,
-- lido do que a #11 já exportou. A fonte `portal_dados` passa a ler este painel.

-- Estado da última leitura de cada visual do painel.
CREATE TABLE veredito_leitura_painel (
    indicador TEXT PRIMARY KEY CHECK (indicador IN ('veredito', 'situacao')),
    dashboard_id TEXT,
    visual_id TEXT,
    aba TEXT,
    linhas INTEGER,
    nao_entendidas INTEGER NOT NULL DEFAULT 0,
    inicio TEXT,                          -- primeiro mês do CSV (aaaa-mm); NULL na situação atual
    fim TEXT,
    exportado_em TEXT,                    -- quando o QuickSight exportou o CSV lido
    erro TEXT,                            -- por que não deu para ler; NULL depois de uma leitura
    lido_em TEXT NOT NULL
);

-- Os itens do Manual de Monitoramento: a referência dos riscos no modelo novo (#32).
CREATE TABLE item_manual (
    codigo TEXT PRIMARY KEY,              -- como o painel escreve: "2.3", "2.6.2 III"
    nome TEXT,
    escopo TEXT,                          -- Governança, Resiliência, Qualidade de Dados, Jornada, Taxa de Conversão
    cadeira TEXT,
    situacao_atual TEXT CHECK (situacao_atual IN ('C', 'NC')),   -- a de hoje no painel; NULL se ele não traz
    atualizado_em TEXT NOT NULL
);

-- O veredito de cada item por mês, do conglomerado configurado.
CREATE TABLE veredito_mensal (
    item TEXT NOT NULL REFERENCES item_manual (codigo),
    mes TEXT NOT NULL,                    -- aaaa-mm
    conglomerado TEXT NOT NULL,
    situacao TEXT NOT NULL CHECK (situacao IN ('C', 'NC')),
    avaliados INTEGER,
    conformes INTEGER,
    nao_conformes INTEGER,
    dashboard_id TEXT,
    visual_id TEXT,
    lido_em TEXT NOT NULL,
    PRIMARY KEY (item, mes)
);

CREATE INDEX idx_veredito_mensal_mes ON veredito_mensal (mes);

UPDATE pendencia SET status = 'resolvida', resolvida_em = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE codigo = 'portal_dados_origem' AND status = 'aberta';
