-- #6: informes do portal e marcos regulatórios extraídos deles.

CREATE TABLE informe (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,             -- link do portal, sem parâmetros de rastreio
    numero INTEGER,                       -- nº do informe, quando o texto ou o link traz
    titulo TEXT NOT NULL,                 -- primeiro assunto da linha
    assuntos TEXT NOT NULL,               -- JSON: assuntos listados na linha
    data_envio TEXT,                      -- AAAA-MM-DD
    formato TEXT CHECK (formato IN ('html', 'pdf')),
    texto TEXT,                           -- texto original, sem rodapé e com e-mails mascarados
    texto_sha256 TEXT,
    baixado INTEGER NOT NULL DEFAULT 0 CHECK (baixado IN (0, 1)),
    baixado_em TEXT,
    tentativas INTEGER NOT NULL DEFAULT 0,
    erro TEXT,
    listado INTEGER NOT NULL DEFAULT 1 CHECK (listado IN (0, 1)),
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);
CREATE INDEX ix_informe_data ON informe (data_envio);

CREATE TABLE marco_regulatorio (
    id INTEGER PRIMARY KEY,
    informe_id INTEGER NOT NULL REFERENCES informe (id) ON DELETE CASCADE,
    descricao TEXT NOT NULL,
    versao_exigida TEXT,
    prazo TEXT,                           -- AAAA-MM-DD
    familia_api TEXT,                     -- no vocabulário do diretório (ex.: consents, loans)
    status TEXT NOT NULL CHECK (status IN ('extraido', 'revisar', 'confirmado', 'descartado')),
    trecho_original TEXT NOT NULL,
    criado_em TEXT NOT NULL
);
CREATE INDEX ix_marco_informe ON marco_regulatorio (informe_id);
CREATE INDEX ix_marco_prazo ON marco_regulatorio (prazo);
