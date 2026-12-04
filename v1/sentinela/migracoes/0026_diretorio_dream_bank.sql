-- #41: a marcação do grupo monitorado no diretório passa a se chamar eh_dream_bank. As tabelas são refeitas com as
-- mesmas colunas, na mesma ordem, e os dados copiados por posição (o nome antigo da coluna não aparece no Git).
-- A migração roda com as chaves estrangeiras desligadas e conferidas no fim (banco.migrar).
CREATE TABLE participante_nova (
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
INSERT INTO participante_nova SELECT * FROM participante;
DROP TABLE participante;
ALTER TABLE participante_nova RENAME TO participante;
CREATE INDEX ix_participante_dream_bank ON participante (eh_dream_bank, listado);

CREATE TABLE marca_nova (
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
INSERT INTO marca_nova SELECT * FROM marca;
DROP TABLE marca;
ALTER TABLE marca_nova RENAME TO marca;
CREATE INDEX ix_marca_participante ON marca (participante_id);

-- Pendências já resolvidas, semeadas com o nome antigo da instituição: o texto passa a citar o Dream Bank.
UPDATE pendencia SET descricao = 'O Dream Bank só enxerga a PCM pelo dashboard Monitoramento Operacional PCM, no QuickSight.'
WHERE codigo = 'pcm_origem';
UPDATE pendencia SET descricao = 'Confirmar se a coleta automatizada dos dashboards é permitida antes de levar para o Dream Bank.'
WHERE codigo = 'compliance_quicksight';
