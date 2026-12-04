-- #8: jornadas de referência e boas práticas da versão vigente do guia de UX.

CREATE TABLE jornada_referencia (
    id INTEGER PRIMARY KEY,
    pagina_id TEXT NOT NULL UNIQUE,
    versao_guia TEXT NOT NULL,            -- ex.: v.26.00.00
    tipo TEXT NOT NULL CHECK (tipo IN ('jornada', 'boa_pratica')),
    secao TEXT NOT NULL,                  -- seção de topo do guia (ex.: Pagamentos)
    caminho TEXT NOT NULL,                -- trilha sem o prefixo de versão (ex.: Pagamentos > Pix > Pix via JSR)
    nome TEXT NOT NULL,                   -- título sem o prefixo de versão
    texto TEXT,                           -- NULL até o conteúdo ser baixado
    url TEXT NOT NULL,
    pagina_versao INTEGER NOT NULL,       -- version.number da página quando foi listada
    texto_versao INTEGER,                 -- version.number da página quando o texto foi baixado
    atualizada_no_portal_em TEXT,
    vigente INTEGER NOT NULL DEFAULT 1 CHECK (vigente IN (0, 1)),
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);
CREATE INDEX ix_jornada_vigente ON jornada_referencia (vigente, tipo);
