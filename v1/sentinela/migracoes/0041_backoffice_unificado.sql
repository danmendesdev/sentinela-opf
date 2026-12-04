-- #55: o backoffice do Dream Bank é unificado, e o mesmo componente atende todas as marcas. No catálogo interno a marca
-- passa a ser opcional (vazia = todas as marcas), e o mapa de domínios tem uma linha por rota, com as marcas que a
-- publicam, em vez de uma por marca e rota. O mapa é derivado e se refaz na subida do serviço.
CREATE TABLE interno_componente_novo (
    id INTEGER PRIMARY KEY,
    componente TEXT NOT NULL,
    rota TEXT NOT NULL,                   -- o caminho, sem host: /open-banking/accounts/v2/accounts/{accountId}
    api TEXT,                             -- /open-banking/<api>/v<n>, tirado da rota
    metodo TEXT,
    versao TEXT NOT NULL,
    marca TEXT,                           -- como o CMDB escreve; NULL = todas as marcas (backoffice unificado)
    marca_id TEXT,                        -- a marca do diretório com o mesmo nome; NULL sem marca ou sem par
    familia_api TEXT,                     -- a família do diretório pela API; NULL sem par
    ambiente TEXT,
    producao INTEGER NOT NULL CHECK (producao IN (0, 1)),
    owner TEXT,                           -- a squad dona do componente
    sistema TEXT,
    openapi TEXT,                         -- o OpenAPI exposto, relativo à pasta da fonte
    atualizado_em TEXT,
    bu TEXT,
    n1 TEXT,
    n2 TEXT,
    n3 TEXT,
    n4 TEXT,
    n5 TEXT
);
INSERT INTO interno_componente_novo
    SELECT id, componente, rota, api, metodo, versao, marca, marca_id, familia_api, ambiente, producao, owner, sistema,
           openapi, atualizado_em, bu, n1, n2, n3, n4, n5
    FROM interno_componente;
DROP TABLE interno_componente;
ALTER TABLE interno_componente_novo RENAME TO interno_componente;
CREATE INDEX ix_interno_componente_api ON interno_componente (api, marca_id);
CREATE INDEX ix_interno_componente_componente ON interno_componente (componente);

DROP TABLE rota_dominio;
CREATE TABLE rota_dominio (
    rota          TEXT PRIMARY KEY,       -- canônica, a partir de /open-banking
    marcas        TEXT NOT NULL,          -- JSON: os nomes das marcas do Dream Bank que publicam a rota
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
    atualizado_em TEXT NOT NULL
);
CREATE INDEX rota_dominio_dominio ON rota_dominio (dominio);
CREATE INDEX rota_dominio_squad ON rota_dominio (squad);
CREATE INDEX rota_dominio_componente ON rota_dominio (componente);
