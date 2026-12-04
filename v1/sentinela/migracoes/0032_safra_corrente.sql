-- #36: a safra corrente dos dashboards do QuickSight que escolhem a safra num controle da aba. O [BSC] Resiliência
-- de APIs abre na safra fechada ("Fechamento — dados consolidados."); o valor mais novo do controle Referência traz a
-- do mês em andamento ("Prévia — dados sujeitos a alteração."). Depois da exportação de sempre, que continua em
-- dashboard_visual, o coletor escolhe esse valor e exporta de novo as abas configuradas, só os visuais pequenos.

-- Uma linha por dashboard configurado em `safras`, depois da primeira tentativa.
CREATE TABLE dashboard_safra (
    dashboard_id TEXT PRIMARY KEY REFERENCES dashboard (id),
    controle TEXT NOT NULL,               -- o rótulo do controle que escolhe a safra ("Referência")
    publicada TEXT,                       -- o valor do controle no painel publicado (a safra fechada)
    referencia TEXT,                      -- o valor mais novo do controle na última tentativa com sucesso
    exportado_em TEXT,                    -- a última tentativa com sucesso
    tentado_em TEXT NOT NULL,
    erro TEXT                             -- por que a última tentativa falhou; NULL depois de um sucesso
);

-- Os visuais da safra corrente, com o mesmo id do bloco em dashboard_visual. A tentativa com sucesso troca as linhas
-- do dashboard (nenhuma, se o valor mais novo é o publicado); a que falha deixa as da anterior.
CREATE TABLE dashboard_safra_visual (
    dashboard_id TEXT NOT NULL REFERENCES dashboard (id),
    id TEXT NOT NULL,
    aba TEXT NOT NULL,
    aba_ordem INTEGER NOT NULL,
    ordem INTEGER NOT NULL,
    nome TEXT NOT NULL,
    situacao TEXT NOT NULL CHECK (situacao IN
        ('exportado', 'sem_menu', 'sem_csv', 'encoberto', 'sem_desenho', 'tempo_esgotado')),
    arquivo TEXT,                         -- CSV relativo a data/
    linhas INTEGER,
    bytes INTEGER,
    exportado_em TEXT,
    PRIMARY KEY (dashboard_id, id)
);

-- O veredito do manual ganha o indicador `resiliencia`: a safra fechada e a corrente do [BSC] Resiliência de APIs,
-- a prévia dos itens 2.1 I, II e III.
CREATE TABLE veredito_leitura_painel_nova (
    indicador TEXT PRIMARY KEY CHECK (indicador IN ('veredito', 'situacao', 'previa', 'resiliencia')),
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

INSERT INTO veredito_leitura_painel_nova SELECT * FROM veredito_leitura_painel;
DROP TABLE veredito_leitura_painel;
ALTER TABLE veredito_leitura_painel_nova RENAME TO veredito_leitura_painel;
