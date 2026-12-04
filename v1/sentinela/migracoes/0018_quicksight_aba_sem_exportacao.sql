-- #29: a aba que não entrega o CSV de 3 visuais seguidos para, e o resto dela fica na situação
-- 'aba_sem_exportacao', sem pedido. O SQLite não altera um CHECK, então a tabela é refeita com as mesmas colunas.
CREATE TABLE dashboard_visual_nova (
    dashboard_id TEXT NOT NULL REFERENCES dashboard (id),
    id TEXT NOT NULL,                     -- id do bloco no QuickSight ("<dashboard>_<visual>")
    aba TEXT NOT NULL,
    aba_ordem INTEGER NOT NULL,
    ordem INTEGER NOT NULL,               -- posição na aba, de cima para baixo e da esquerda para a direita
    tipo TEXT NOT NULL,                   -- tipo do QuickSight: TABLE, PIVOT_TABLE... (DESCONHECIDO sem desenho)
    nome TEXT NOT NULL,                   -- título do visual ou, sem título, a descrição automática
    situacao TEXT NOT NULL CHECK (situacao IN
        ('exportado', 'sem_menu', 'sem_csv', 'encoberto', 'nao_se_aplica', 'sem_desenho', 'tempo_esgotado',
         'aba_sem_exportacao')),
    arquivo TEXT,                         -- CSV mais recente, relativo a data/
    linhas INTEGER,                       -- linhas de dado do CSV (sem o cabeçalho)
    bytes INTEGER,
    exportado_em TEXT,
    presente INTEGER NOT NULL DEFAULT 1 CHECK (presente IN (0, 1)),  -- 0 = saiu do dashboard
    tentado_em TEXT,                      -- último pedido do CSV ao QuickSight (#28)
    PRIMARY KEY (dashboard_id, id)
);

INSERT INTO dashboard_visual_nova (dashboard_id, id, aba, aba_ordem, ordem, tipo, nome, situacao, arquivo, linhas,
                                   bytes, exportado_em, presente, tentado_em)
SELECT dashboard_id, id, aba, aba_ordem, ordem, tipo, nome, situacao, arquivo, linhas, bytes, exportado_em, presente,
       tentado_em
FROM dashboard_visual;

DROP TABLE dashboard_visual;
ALTER TABLE dashboard_visual_nova RENAME TO dashboard_visual;
