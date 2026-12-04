-- #5: catálogo OpenAPI do portal. Família = grupo do portal (DC, DA, SV, PC...);
-- endpoint = cada API publicada, com o YAML da versão mais recente.

CREATE TABLE api_familia (
    id INTEGER PRIMARY KEY,
    pagina_id TEXT NOT NULL UNIQUE,       -- página do grupo no portal
    nome TEXT NOT NULL,
    url TEXT,
    atualizado_em TEXT NOT NULL
);

CREATE TABLE api_endpoint (
    id INTEGER PRIMARY KEY,
    familia_id INTEGER NOT NULL REFERENCES api_familia (id),
    pagina_api_id TEXT NOT NULL UNIQUE,   -- página da API no portal, estável entre versões
    nome TEXT NOT NULL,
    caminho TEXT,                         -- caminho base do servidor no YAML (ex.: /open-banking/loans/v2)
    versao TEXT NOT NULL,                 -- versão mais recente publicada (a de referência)
    versao_candidata TEXT,                -- pré-release mais nova que a de referência, se houver
    pagina_tecnica_id TEXT NOT NULL,      -- página com o swagger da versão de referência
    pagina_tecnica_versao INTEGER,        -- version.number dessa página no Confluence
    url_pagina TEXT,
    url_yaml TEXT,
    yaml_baixado INTEGER NOT NULL DEFAULT 0 CHECK (yaml_baixado IN (0, 1)),
    yaml_versao TEXT,                     -- info.version do arquivo que temos
    yaml_arquivo TEXT,                    -- caminho relativo ao diretório de dados
    yaml_sha256 TEXT,
    yaml_baixado_em TEXT,
    erro TEXT,
    publicado INTEGER NOT NULL DEFAULT 1 CHECK (publicado IN (0, 1)),
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);
CREATE INDEX ix_api_endpoint_familia ON api_endpoint (familia_id);
