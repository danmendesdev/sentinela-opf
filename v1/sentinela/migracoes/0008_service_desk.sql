-- #9: chamados do Service Desk (SysAid) e os anexos de cada um.
-- Só os campos necessários: notas, histórico e descrição trazem nomes de pessoas e não são gravados.

CREATE TABLE chamado (
    id INTEGER PRIMARY KEY,               -- id do chamado no SysAid
    titulo TEXT NOT NULL,
    status TEXT,                          -- legenda do status (ex.: "ENCAMINHADO N2 ATENDIMENTO")
    status_id INTEGER,
    tipo TEXT,                            -- legenda do tipo (ex.: "Incidente")
    categoria TEXT,
    subcategoria TEXT,
    terceiro_nivel TEXT,
    aberto_em TEXT,                       -- datas ISO em UTC
    alterado_em TEXT,
    alterado_ms INTEGER,                  -- update_time do SysAid, para comparar sem perda de precisão
    prazo_em TEXT,
    encerrado_em TEXT,
    visivel INTEGER NOT NULL DEFAULT 1 CHECK (visivel IN (0, 1)),
    anexos_lidos INTEGER NOT NULL DEFAULT 0 CHECK (anexos_lidos IN (0, 1)),
    erro TEXT,                            -- falha ao ler o detalhe (a lista de anexos)
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);
CREATE INDEX ix_chamado_alterado ON chamado (alterado_ms);

CREATE TABLE anexo (
    id INTEGER PRIMARY KEY,
    chamado_id INTEGER NOT NULL REFERENCES chamado (id) ON DELETE CASCADE,
    file_id TEXT NOT NULL,                -- identificador do anexo no SysAid
    nome TEXT NOT NULL,
    enviado_em TEXT,
    caminho TEXT,                         -- relativo à pasta de dados (data/)
    tamanho INTEGER,
    sha256 TEXT,
    baixado INTEGER NOT NULL DEFAULT 0 CHECK (baixado IN (0, 1)),
    baixado_em TEXT,
    tentativas INTEGER NOT NULL DEFAULT 0,
    erro TEXT,
    presente INTEGER NOT NULL DEFAULT 1 CHECK (presente IN (0, 1)),
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    UNIQUE (chamado_id, file_id)
);
CREATE INDEX ix_anexo_pendente ON anexo (baixado, presente);

-- A API foi levantada na #9: a pendência criada pelo seed sai da tela.
UPDATE pendencia SET status = 'resolvida', resolvida_em = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE codigo = 'service_desk_api' AND status = 'aberta';
