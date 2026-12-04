-- Domínio núcleo: incidentes, problemas, regras e ações manuais.
-- Referências a outros domínios (fonte, coleta, chamado, anexo) são por id, sem chave estrangeira.

-- criterio define o algoritmo; parametros (JSON) calibra sem mexer no código.
-- parametros pode trazer "origens" e "tipos" (listas) para restringir a regra.
CREATE TABLE regra_classificacao (
    id INTEGER PRIMARY KEY,
    nome TEXT NOT NULL UNIQUE,
    descricao TEXT NOT NULL DEFAULT '',
    criterio TEXT NOT NULL CHECK (criterio IN ('recorrencia', 'tempo_aberto', 'prazo_regulatorio')),
    de_nivel TEXT NOT NULL CHECK (de_nivel IN ('incidente', 'problema')),
    para_nivel TEXT NOT NULL CHECK (para_nivel IN ('problema', 'risco')),
    parametros TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(parametros)),
    ativa INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1)),
    atualizada_em TEXT NOT NULL
);

-- Grupo de incidentes com a mesma chave (origem|rota|tipo). Sempre existe para
-- cada chave detectada; nasce com nivel 'incidente' e vira 'problema' ou 'risco'
-- pela regra ou por ação manual. Telas de problemas filtram nivel <> 'incidente'.
-- status: aberto (há incidente aberto), resolvido (todos resolvidos) ou fechado (ação manual).
-- aberto_em marca o início do período aberto atual; criado_em, a primeira vez.
CREATE TABLE problema (
    id INTEGER PRIMARY KEY,
    chave TEXT NOT NULL,
    origem TEXT NOT NULL,
    rota TEXT NOT NULL,
    tipo TEXT NOT NULL,
    descricao TEXT NOT NULL DEFAULT '',
    familia_api TEXT,
    marca TEXT,
    nivel TEXT NOT NULL DEFAULT 'incidente' CHECK (nivel IN ('incidente', 'problema', 'risco')),
    nivel_por TEXT CHECK (nivel_por IN ('regra', 'manual')),
    regra_id INTEGER REFERENCES regra_classificacao (id),
    status TEXT NOT NULL DEFAULT 'aberto' CHECK (status IN ('aberto', 'resolvido', 'fechado')),
    aberto_em TEXT NOT NULL,
    resolvido_em TEXT,
    reincidencias INTEGER NOT NULL DEFAULT 0,
    prazo_regulatorio TEXT,
    travado_manual INTEGER NOT NULL DEFAULT 0 CHECK (travado_manual IN (0, 1)),
    exemplo INTEGER NOT NULL DEFAULT 0 CHECK (exemplo IN (0, 1)),
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    UNIQUE (chave, exemplo)
);
CREATE INDEX ix_problema_origem ON problema (origem, exemplo, status, nivel);

-- Uma ocorrência da chave dentro de um escopo (o recorte que a coleta enxerga
-- por inteiro, como um chamado ou uma fonte). No máximo um incidente aberto
-- por (chave, escopo, exemplo).
CREATE TABLE incidente (
    id INTEGER PRIMARY KEY,
    chave TEXT NOT NULL,
    escopo TEXT NOT NULL,
    origem TEXT NOT NULL,
    rota TEXT NOT NULL,
    tipo TEXT NOT NULL,
    descricao TEXT NOT NULL DEFAULT '',
    familia_api TEXT,
    marca TEXT,
    evidencia_tipo TEXT,
    evidencia_id TEXT,
    problema_id INTEGER NOT NULL REFERENCES problema (id),
    detectado_em TEXT NOT NULL,
    ultima_deteccao_em TEXT NOT NULL,
    resolvido_em TEXT,
    resolvido_por TEXT CHECK (resolvido_por IN ('coleta', 'manual')),
    coleta_id INTEGER,
    ultima_coleta_id INTEGER,
    travado_manual INTEGER NOT NULL DEFAULT 0 CHECK (travado_manual IN (0, 1)),
    exemplo INTEGER NOT NULL DEFAULT 0 CHECK (exemplo IN (0, 1)),
    criado_em TEXT NOT NULL
);
CREATE UNIQUE INDEX ux_incidente_aberto ON incidente (chave, escopo, exemplo) WHERE resolvido_em IS NULL;
CREATE INDEX ix_incidente_problema ON incidente (problema_id);
CREATE INDEX ix_incidente_escopo ON incidente (escopo, exemplo) WHERE resolvido_em IS NULL;

CREATE TABLE acao_manual (
    id INTEGER PRIMARY KEY,
    alvo_tipo TEXT NOT NULL CHECK (alvo_tipo IN ('incidente', 'problema')),
    alvo_id INTEGER NOT NULL,
    acao TEXT NOT NULL CHECK (acao IN ('reclassificar', 'agrupar', 'rebaixar', 'promover_risco', 'fechar', 'destravar')),
    usuario TEXT NOT NULL CHECK (length(trim(usuario)) > 0),
    motivo TEXT NOT NULL CHECK (length(trim(motivo)) > 0),
    dados TEXT CHECK (dados IS NULL OR json_valid(dados)),
    criada_em TEXT NOT NULL
);
CREATE INDEX ix_acao_manual_alvo ON acao_manual (alvo_tipo, alvo_id);

CREATE VIEW problema_resumo AS
SELECT
    p.*,
    (SELECT count(*) FROM incidente i WHERE i.problema_id = p.id) AS total_incidentes,
    (SELECT count(*) FROM incidente i WHERE i.problema_id = p.id AND i.resolvido_em IS NULL) AS incidentes_abertos,
    (SELECT min(i.detectado_em) FROM incidente i WHERE i.problema_id = p.id) AS primeira_ocorrencia,
    (SELECT max(i.ultima_deteccao_em) FROM incidente i WHERE i.problema_id = p.id) AS ultima_ocorrencia,
    CASE WHEN p.status = 'aberto'
        THEN CAST(julianday('now') - julianday(p.aberto_em) AS INTEGER) END AS dias_em_aberto,
    CAST(julianday('now') - julianday(
        (SELECT max(i.ultima_deteccao_em) FROM incidente i WHERE i.problema_id = p.id)
    ) AS INTEGER) AS dias_desde_ultima
FROM problema p;
