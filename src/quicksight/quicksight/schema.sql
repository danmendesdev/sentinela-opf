-- Tabelas do exportador do QuickSight: o schema final das migrações 0013 a 0033 do v1, mais a coleta.
-- `conectar` (apoio.py) roda este arquivo a cada abertura; por isso, só CREATE ... IF NOT EXISTS.

CREATE TABLE IF NOT EXISTS coleta (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fonte_id TEXT NOT NULL,
    iniciada_em TEXT NOT NULL,
    finalizada_em TEXT,
    duracao_s REAL,
    status TEXT NOT NULL CHECK (status IN ('em_andamento', 'sucesso', 'erro')),
    cursor_anterior TEXT,
    cursor_novo TEXT,
    itens_novos INTEGER NOT NULL DEFAULT 0,
    itens_alterados INTEGER NOT NULL DEFAULT 0,
    erro TEXT
);

CREATE TABLE IF NOT EXISTS dashboard (
    id TEXT PRIMARY KEY,                  -- id do dashboard no QuickSight (UUID)
    nome TEXT NOT NULL,
    url TEXT NOT NULL,
    pasta TEXT NOT NULL,                  -- pasta relativa à pasta de dados
    datasets TEXT,                        -- JSON: nomes dos datasets do painel "View Data"
    sem_desenho INTEGER,                  -- visuais que não desenharam na tela a tempo na última exportação
    visivel INTEGER NOT NULL DEFAULT 1 CHECK (visivel IN (0, 1)),  -- 0 = sumiu da lista do usuário
    visto_em TEXT NOT NULL,               -- último sync em que apareceu na lista
    exportado_em TEXT,                    -- última exportação completa (todas as abas e visuais)
    tentado_em TEXT,                      -- última tentativa de exportação
    erro TEXT,                            -- erro da última tentativa; NULL depois de um sucesso
    ingestao_ativa INTEGER NOT NULL DEFAULT 1 CHECK (ingestao_ativa IN (0, 1)),
    ingestao_alterada_em TEXT,
    ingestao_alterada_por TEXT,
    ingestao_motivo TEXT,
    duracao_s REAL,                       -- total da última tentativa, com sucesso ou erro
    tempos TEXT                           -- JSON: tempo por fase da última tentativa
);

CREATE TABLE IF NOT EXISTS dashboard_visual (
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
    arquivo TEXT,                         -- CSV mais recente, relativo à pasta de dados
    linhas INTEGER,                       -- linhas de dado do CSV (sem o cabeçalho)
    bytes INTEGER,
    exportado_em TEXT,
    presente INTEGER NOT NULL DEFAULT 1 CHECK (presente IN (0, 1)),  -- 0 = saiu do dashboard
    tentado_em TEXT,                      -- último pedido do CSV ao QuickSight
    duracao_s REAL,                       -- do ver_bloco ao fim da gravação, na última exportação
    tempos TEXT,
    PRIMARY KEY (dashboard_id, id)
);

CREATE TABLE IF NOT EXISTS dashboard_safra (
    dashboard_id TEXT PRIMARY KEY REFERENCES dashboard (id),
    controle TEXT NOT NULL,               -- o rótulo do controle que escolhe a safra ("Referência")
    publicada TEXT,                       -- o valor do controle no painel publicado (a safra fechada)
    referencia TEXT,                      -- o valor mais novo do controle na última tentativa com sucesso
    exportado_em TEXT,                    -- a última tentativa com sucesso
    tentado_em TEXT NOT NULL,
    erro TEXT                             -- por que a última tentativa falhou; NULL depois de um sucesso
);

CREATE TABLE IF NOT EXISTS dashboard_safra_visual (
    dashboard_id TEXT NOT NULL REFERENCES dashboard (id),
    variante TEXT NOT NULL DEFAULT '',    -- o valor do controle de variantes; '' no dashboard sem variantes
    id TEXT NOT NULL,
    aba TEXT NOT NULL,
    aba_ordem INTEGER NOT NULL,
    ordem INTEGER NOT NULL,
    nome TEXT NOT NULL,
    situacao TEXT NOT NULL CHECK (situacao IN
        ('exportado', 'sem_menu', 'sem_csv', 'encoberto', 'sem_desenho', 'tempo_esgotado')),
    arquivo TEXT,                         -- CSV relativo à pasta de dados
    linhas INTEGER,
    bytes INTEGER,
    exportado_em TEXT,
    PRIMARY KEY (dashboard_id, variante, id)
);
