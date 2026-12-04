-- #55: a hierarquia do catálogo interno (o owner é a squad; N1 é o topo e N5 o gestor da squad) e o mapa de cada rota
-- do Dream Bank no diretório para o domínio, o macrogrupo e o responsável, reconstruído inteiro a cada coleta do
-- diretório ou do catálogo interno.
ALTER TABLE interno_componente ADD COLUMN bu TEXT;
ALTER TABLE interno_componente ADD COLUMN n1 TEXT;
ALTER TABLE interno_componente ADD COLUMN n2 TEXT;
ALTER TABLE interno_componente ADD COLUMN n3 TEXT;
ALTER TABLE interno_componente ADD COLUMN n4 TEXT;
ALTER TABLE interno_componente ADD COLUMN n5 TEXT;

CREATE TABLE rota_dominio (
    marca_id      TEXT NOT NULL REFERENCES marca (id) ON DELETE CASCADE,
    rota          TEXT NOT NULL,
    api           TEXT,
    familia_api   TEXT,
    dominio       TEXT NOT NULL,
    macrogrupo    TEXT NOT NULL,
    componente    TEXT,
    squad         TEXT,
    bu            TEXT,
    n1            TEXT,
    n2            TEXT,
    n3            TEXT,
    n4            TEXT,
    n5            TEXT,
    origem        TEXT NOT NULL CHECK (origem IN ('rota', 'catalogo', 'familia', 'nenhum')),
    exemplo       INTEGER NOT NULL DEFAULT 0 CHECK (exemplo IN (0, 1)),
    atualizado_em TEXT NOT NULL,
    PRIMARY KEY (marca_id, rota)
);
CREATE INDEX rota_dominio_dominio ON rota_dominio (dominio);
CREATE INDEX rota_dominio_squad ON rota_dominio (squad);
