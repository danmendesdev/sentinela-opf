-- #35: prévia do mês corrente de cada item do Manual de Monitoramento, calculada pelo Sentinela. A tabela de
-- chamados vem do painel "Monitoramento Preventivo" do QuickSight, lido do que a #11 já exportou.

-- O estado da leitura passa a ter o indicador da prévia; o SQLite não muda um CHECK, então a tabela é refeita.
CREATE TABLE veredito_leitura_painel_nova (
    indicador TEXT PRIMARY KEY CHECK (indicador IN ('veredito', 'situacao', 'previa')),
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

-- A regra de cada item aplicada a um mês: os meses depois do último veredito oficial são a prévia da tela; os
-- meses que já têm o veredito servem para conferir a regra. Só contagens: nenhum número de chamado é guardado.
CREATE TABLE previa_item (
    item TEXT NOT NULL,                   -- código do item do manual: "2.3", "2.2 II"
    mes TEXT NOT NULL,                    -- aaaa-mm
    situacao TEXT NOT NULL CHECK (situacao IN ('C', 'NC', 'atencao', 'sem')),
    motivo TEXT NOT NULL,                 -- a conta, ou por que o item não tem prévia
    base TEXT,                            -- de onde vem o dado
    ate TEXT,                             -- aaaa-mm-dd: até onde vai o dado
    chamados INTEGER,                     -- chamados do mês no recorte do item
    fora INTEGER,                         -- fora do SLA
    dobro INTEGER,                        -- acima do dobro do prazo
    vencendo INTEGER,                     -- abertos, dentro do SLA, que vencem em até `dias_atencao` dias úteis
    calculado_em TEXT NOT NULL,
    PRIMARY KEY (item, mes)
);
