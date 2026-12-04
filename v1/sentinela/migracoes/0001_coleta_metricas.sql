-- Domínio coleta e métricas: fontes, execuções de coleta, métricas por fonte e pendências.

CREATE TABLE fonte (
    id TEXT PRIMARY KEY,
    nome TEXT NOT NULL,
    descricao TEXT NOT NULL DEFAULT '',
    tipo TEXT NOT NULL DEFAULT 'publica' CHECK (tipo IN ('publica', 'interna')),
    origem_conhecida INTEGER NOT NULL DEFAULT 1 CHECK (origem_conhecida IN (0, 1)),
    ativa INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1)),
    ordem INTEGER NOT NULL DEFAULT 0
);

-- Uma linha por fonte em cada sincronização. O cursor da próxima coleta é o
-- cursor_novo da última coleta com sucesso da fonte.
CREATE TABLE coleta (
    id INTEGER PRIMARY KEY,
    fonte_id TEXT NOT NULL REFERENCES fonte (id),
    iniciada_em TEXT NOT NULL,
    finalizada_em TEXT,
    status TEXT NOT NULL CHECK (status IN ('em_andamento', 'sucesso', 'erro')),
    cursor_anterior TEXT,
    cursor_novo TEXT,
    itens_novos INTEGER NOT NULL DEFAULT 0,
    itens_alterados INTEGER NOT NULL DEFAULT 0,
    deteccoes INTEGER NOT NULL DEFAULT 0,
    erro TEXT,
    exemplo INTEGER NOT NULL DEFAULT 0 CHECK (exemplo IN (0, 1))
);
CREATE INDEX ix_coleta_fonte ON coleta (fonte_id, exemplo, id);

-- Série histórica: cada sincronização grava uma linha por fonte.
-- completude e aderencia vão de 0 a 1; NULL quando não há medição.
-- aderencia_tipo: fixa (100% até o cruzamento), calculada, contagem (só total de
-- problemas abertos e tendência) ou sem_dado.
CREATE TABLE metrica_fonte (
    id INTEGER PRIMARY KEY,
    fonte_id TEXT NOT NULL REFERENCES fonte (id),
    coleta_id INTEGER REFERENCES coleta (id),
    calculada_em TEXT NOT NULL,
    completude REAL CHECK (completude IS NULL OR completude BETWEEN 0 AND 1),
    completude_numerador INTEGER,
    completude_denominador INTEGER,
    aderencia REAL CHECK (aderencia IS NULL OR aderencia BETWEEN 0 AND 1),
    aderencia_tipo TEXT NOT NULL CHECK (aderencia_tipo IN ('fixa', 'calculada', 'contagem', 'sem_dado')),
    problemas_abertos INTEGER NOT NULL DEFAULT 0,
    riscos_abertos INTEGER NOT NULL DEFAULT 0,
    detalhes TEXT CHECK (detalhes IS NULL OR json_valid(detalhes)),
    exemplo INTEGER NOT NULL DEFAULT 0 CHECK (exemplo IN (0, 1))
);
CREATE INDEX ix_metrica_fonte ON metrica_fonte (fonte_id, exemplo, calculada_em);

-- O que ainda falta descobrir ou decidir para enxergar uma fonte.
CREATE TABLE pendencia (
    id INTEGER PRIMARY KEY,
    codigo TEXT NOT NULL UNIQUE,
    fonte_id TEXT REFERENCES fonte (id),
    titulo TEXT NOT NULL,
    descricao TEXT NOT NULL DEFAULT '',
    issue TEXT,
    status TEXT NOT NULL DEFAULT 'aberta' CHECK (status IN ('aberta', 'resolvida')),
    criada_em TEXT NOT NULL,
    resolvida_em TEXT
);
