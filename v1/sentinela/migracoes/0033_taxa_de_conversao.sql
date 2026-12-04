-- #39: a prévia dos itens 2.6.2 I, II e III pela taxa de conversão semanal do [BSC] Produtos. A aba Taxa de Conversão
-- escolhe a safra no controle Referência e o item no controle Item Monitorado; a safra corrente (#36) passa a exportar
-- cada valor desse segundo controle (a variante). As linhas que já existem são de dashboards sem variante ('').
CREATE TABLE dashboard_safra_visual_nova (
    dashboard_id TEXT NOT NULL REFERENCES dashboard (id),
    variante TEXT NOT NULL DEFAULT '',    -- o valor do controle de variantes; '' no dashboard sem variantes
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
    PRIMARY KEY (dashboard_id, variante, id)
);

INSERT INTO dashboard_safra_visual_nova (dashboard_id, variante, id, aba, aba_ordem, ordem, nome, situacao, arquivo,
                                         linhas, bytes, exportado_em)
    SELECT dashboard_id, '', id, aba, aba_ordem, ordem, nome, situacao, arquivo, linhas, bytes, exportado_em
    FROM dashboard_safra_visual;
DROP TABLE dashboard_safra_visual;
ALTER TABLE dashboard_safra_visual_nova RENAME TO dashboard_safra_visual;

-- O veredito do manual ganha o indicador `conversao`: a taxa de conversão semanal de cada item 2.6.2.
CREATE TABLE veredito_leitura_painel_nova (
    indicador TEXT PRIMARY KEY CHECK (indicador IN ('veredito', 'situacao', 'previa', 'resiliencia', 'conversao')),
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
