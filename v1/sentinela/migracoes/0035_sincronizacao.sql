-- #46: quem está sincronizando. Cada sincronização (a da tela, a da linha de comando ou a de um script) grava uma
-- linha com o processo que a roda, e as coletas dela apontam para a linha. A tela e a linha de comando enxergam por
-- aqui a sincronização de outro processo, e a de um processo que morreu não trava nada.
CREATE TABLE sincronizacao (
    id INTEGER PRIMARY KEY,
    origem TEXT NOT NULL CHECK (origem IN ('tela', 'linha_de_comando')),
    pid INTEGER NOT NULL,
    processo_iniciado TEXT,               -- o início do processo no /proc (Linux): um pid reaproveitado não parece vivo
    fonte_id TEXT,                        -- a fonte, quando a sincronização é de uma só
    forcada INTEGER NOT NULL DEFAULT 0 CHECK (forcada IN (0, 1)),
    fontes TEXT NOT NULL,                 -- JSON: [{"fonte_id", "grupo"}], na ordem da sincronização
    iniciada_em TEXT NOT NULL,
    finalizada_em TEXT,
    erro TEXT
);
CREATE INDEX ix_sincronizacao_aberta ON sincronizacao (finalizada_em, id);

-- O andamento da fonte, gravado durante a coleta (no máximo a cada 2 s) para outro processo mostrar.
ALTER TABLE coleta ADD COLUMN sincronizacao_id INTEGER REFERENCES sincronizacao (id);
ALTER TABLE coleta ADD COLUMN etapa TEXT;
ALTER TABLE coleta ADD COLUMN feito INTEGER;
ALTER TABLE coleta ADD COLUMN total INTEGER;
ALTER TABLE coleta ADD COLUMN item TEXT;
ALTER TABLE coleta ADD COLUMN item_etapa TEXT;
ALTER TABLE coleta ADD COLUMN progresso_em TEXT;
CREATE INDEX ix_coleta_sincronizacao ON coleta (sincronizacao_id);
