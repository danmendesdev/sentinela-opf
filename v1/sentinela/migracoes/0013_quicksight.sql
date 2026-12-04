-- #11: inventário dos dashboards do QuickSight e o CSV de cada visual.
-- Os CSVs e os prints ficam em data/quicksight/<dashboard>/<aba>/<visual>/<data>.csv (fora do Git);
-- aqui ficam só os nomes, os caminhos e as contagens.

CREATE TABLE dashboard (
    id TEXT PRIMARY KEY,                  -- id do dashboard no QuickSight (UUID)
    nome TEXT NOT NULL,
    url TEXT NOT NULL,
    pasta TEXT NOT NULL,                  -- pasta relativa a data/
    datasets TEXT,                        -- JSON: nomes dos datasets do painel "View Data"
    sem_desenho INTEGER,                  -- visuais que não desenharam na tela a tempo na última exportação
    visivel INTEGER NOT NULL DEFAULT 1 CHECK (visivel IN (0, 1)),  -- 0 = sumiu da lista do usuário
    visto_em TEXT NOT NULL,               -- último sync em que apareceu na lista
    exportado_em TEXT,                    -- última exportação completa (todas as abas e visuais)
    tentado_em TEXT,                      -- última tentativa de exportação
    erro TEXT                             -- erro da última tentativa; NULL depois de um sucesso
);

CREATE TABLE dashboard_visual (
    dashboard_id TEXT NOT NULL REFERENCES dashboard (id),
    id TEXT NOT NULL,                     -- id do bloco no QuickSight ("<dashboard>_<visual>")
    aba TEXT NOT NULL,
    aba_ordem INTEGER NOT NULL,
    ordem INTEGER NOT NULL,               -- posição na aba, de cima para baixo e da esquerda para a direita
    tipo TEXT NOT NULL,                   -- tipo do QuickSight: TABLE, PIVOT_TABLE... (DESCONHECIDO sem desenho)
    nome TEXT NOT NULL,                   -- título do visual ou, sem título, a descrição automática
    situacao TEXT NOT NULL CHECK (situacao IN
        ('exportado', 'sem_menu', 'sem_csv', 'encoberto', 'nao_se_aplica', 'sem_desenho')),
    arquivo TEXT,                         -- CSV mais recente, relativo a data/
    linhas INTEGER,                       -- linhas de dado do CSV (sem o cabeçalho)
    bytes INTEGER,
    exportado_em TEXT,
    presente INTEGER NOT NULL DEFAULT 1 CHECK (presente IN (0, 1)),  -- 0 = saiu do dashboard
    PRIMARY KEY (dashboard_id, id)
);

-- O compliance liberou a coleta automatizada em 17/11/2026.
UPDATE pendencia SET status = 'resolvida', resolvida_em = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE codigo = 'compliance_quicksight' AND status = 'aberta';
