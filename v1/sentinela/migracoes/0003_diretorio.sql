-- #7: diretório de participantes, marcas, endpoints cadastrados e perfil de obrigatoriedade.

CREATE TABLE participante (
    id TEXT PRIMARY KEY,                  -- OrganisationId do diretório
    nome TEXT NOT NULL,                   -- OrganisationName
    razao_social TEXT,                    -- LegalEntityName
    cnpj TEXT,                            -- RegistrationNumber
    status TEXT,
    papeis TEXT,                          -- JSON: papéis ativos (OrgDomainRoleClaims)
    eh_dream_bank INTEGER NOT NULL DEFAULT 0 CHECK (eh_dream_bank IN (0, 1)),
    listado INTEGER NOT NULL DEFAULT 1 CHECK (listado IN (0, 1)),
    hash TEXT NOT NULL,                   -- sha256 do registro, para o sync incremental
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);
CREATE INDEX ix_participante_dream_bank ON participante (eh_dream_bank, listado);

CREATE TABLE marca (
    id TEXT PRIMARY KEY,                  -- AuthorisationServerId
    participante_id TEXT NOT NULL REFERENCES participante (id),
    nome TEXT NOT NULL,                   -- CustomerFriendlyName
    descricao TEXT,
    status TEXT,
    issuer TEXT,
    url_discovery TEXT,                   -- OpenIDDiscoveryDocument
    url_portal_desenvolvedor TEXT,
    eh_dream_bank INTEGER NOT NULL DEFAULT 0 CHECK (eh_dream_bank IN (0, 1)),
    listada INTEGER NOT NULL DEFAULT 1 CHECK (listada IN (0, 1)),
    atualizado_em TEXT NOT NULL
);
CREATE INDEX ix_marca_participante ON marca (participante_id);

CREATE TABLE marca_endpoint (
    id INTEGER PRIMARY KEY,
    marca_id TEXT NOT NULL REFERENCES marca (id),
    api_resource_id TEXT NOT NULL,
    familia_api TEXT NOT NULL,            -- ApiFamilyType
    versao TEXT,
    status TEXT,
    certificacao_status TEXT,
    certificacao_inicio TEXT,             -- AAAA-MM-DD
    certificacao_fim TEXT,                -- AAAA-MM-DD
    url_certificacao TEXT,
    url TEXT NOT NULL,                    -- ApiEndpoint; vazio quando o recurso não lista endpoints
    UNIQUE (marca_id, api_resource_id, url)
);
CREATE INDEX ix_marca_endpoint_familia ON marca_endpoint (familia_api);

-- Dado interno, lido de data/perfil_obrigatoriedade.yaml (fora do Git) a cada sync.
CREATE TABLE perfil_obrigatoriedade (
    marca_id TEXT NOT NULL REFERENCES marca (id),
    familia_api TEXT NOT NULL,
    obrigatoriedade TEXT NOT NULL CHECK (obrigatoriedade IN ('obrigatoria', 'opcional', 'nao_se_aplica')),
    observacao TEXT,
    atualizado_em TEXT NOT NULL,
    PRIMARY KEY (marca_id, familia_api)
);
