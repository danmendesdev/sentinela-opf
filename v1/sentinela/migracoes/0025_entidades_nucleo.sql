-- #32: incidente, problema e risco como entidades ligadas, no lugar dos níveis do mesmo grupo.
-- Os grupos e incidentes de antes são apagados: a sync nova refaz os reais e o seed refaz os de exemplo.
-- Referências a outros domínios (fonte, coleta, chamado, anexo) seguem por id ou texto, sem chave estrangeira.

DROP VIEW IF EXISTS problema_resumo;
DROP TABLE acao_manual;
DROP TABLE incidente;
DROP TABLE problema;
DROP TABLE regra_classificacao;

-- Gatilhos da condição "problema" dos riscos. parametros (JSON) calibra sem mexer no código e pode trazer
-- "origens" e "tipos" (listas) para restringir o gatilho.
CREATE TABLE regra_risco (
    id INTEGER PRIMARY KEY,
    nome TEXT NOT NULL UNIQUE,
    descricao TEXT NOT NULL DEFAULT '',
    gatilho TEXT NOT NULL CHECK (gatilho IN ('antigo', 'grande', 'reincidente')),
    parametros TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(parametros)),
    ativa INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1)),
    atualizada_em TEXT NOT NULL
);

-- A causa: um ou mais incidentes. O automático nasce pela chave de causa da coleta (origem|rota|tipo); o da
-- triagem nasce de uma pessoa e não tem chave. item NULL é "Fora do manual".
-- status: aberto (há incidente aberto), resolvido (nenhum aberto) ou fechado (por uma pessoa; reabre com
-- incidente novo). aberto_em é a ocorrência na fonte que abriu o período aberto atual.
CREATE TABLE problema (
    id INTEGER PRIMARY KEY,
    chave TEXT,
    origem TEXT NOT NULL,
    rota TEXT NOT NULL DEFAULT '',
    tipo TEXT NOT NULL DEFAULT '',
    titulo TEXT NOT NULL,
    titulo_manual INTEGER NOT NULL DEFAULT 0 CHECK (titulo_manual IN (0, 1)),
    descricao TEXT NOT NULL DEFAULT '',
    item TEXT,
    item_manual INTEGER NOT NULL DEFAULT 0 CHECK (item_manual IN (0, 1)),
    familia_api TEXT,
    marca TEXT,
    status TEXT NOT NULL DEFAULT 'aberto' CHECK (status IN ('aberto', 'resolvido', 'fechado')),
    aberto_em TEXT NOT NULL,
    resolvido_em TEXT,
    reincidencias INTEGER NOT NULL DEFAULT 0,
    prazo_regulatorio TEXT,
    agrupado_em INTEGER REFERENCES problema (id),
    criado_por TEXT NOT NULL CHECK (criado_por IN ('coleta', 'triagem')),
    exemplo INTEGER NOT NULL DEFAULT 0 CHECK (exemplo IN (0, 1)),
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    UNIQUE (chave, exemplo)
);
CREATE INDEX ix_problema_origem ON problema (origem, exemplo, status);
CREATE INDEX ix_problema_item ON problema (item, status);
CREATE INDEX ix_problema_agrupado ON problema (agrupado_em) WHERE agrupado_em IS NOT NULL;

-- Regra da fila "a triar": o incidente da origem cujo título contém o texto (e cuja rota está na categoria, se
-- houver) vai para o problema.
CREATE TABLE regra_triagem (
    id INTEGER PRIMARY KEY,
    origem TEXT NOT NULL,
    texto TEXT NOT NULL CHECK (length(trim(texto)) >= 3),
    categoria TEXT,
    problema_id INTEGER NOT NULL REFERENCES problema (id),
    ativa INTEGER NOT NULL DEFAULT 1 CHECK (ativa IN (0, 1)),
    usuario TEXT NOT NULL CHECK (length(trim(usuario)) > 0),
    criada_em TEXT NOT NULL,
    atualizada_em TEXT NOT NULL,
    exemplo INTEGER NOT NULL DEFAULT 0 CHECK (exemplo IN (0, 1))
);

-- Cada ocorrência, com o nome dela, dentro de um escopo (o recorte que a coleta enxerga por inteiro). No máximo
-- um aberto por (chave, escopo, exemplo). problema_id NULL é "a triar". referencia é o objeto da fonte
-- (chamado:<id>, pcm:<indicador>/<dia>, iqd:<mês>), pela qual o risco liga os incidentes.
CREATE TABLE incidente (
    id INTEGER PRIMARY KEY,
    chave TEXT NOT NULL,
    escopo TEXT NOT NULL,
    origem TEXT NOT NULL,
    rota TEXT NOT NULL DEFAULT '',
    tipo TEXT NOT NULL,
    titulo TEXT NOT NULL,
    descricao TEXT NOT NULL DEFAULT '',
    familia_api TEXT,
    marca TEXT,
    evidencia_tipo TEXT,
    evidencia_id TEXT,
    referencia TEXT,
    item TEXT,
    problema_id INTEGER REFERENCES problema (id),
    triado_por TEXT CHECK (triado_por IN ('coleta', 'regra', 'manual')),
    regra_triagem_id INTEGER REFERENCES regra_triagem (id),
    triado_em TEXT,
    ocorrido_em TEXT NOT NULL,
    prazo_regulatorio TEXT,
    detectado_em TEXT NOT NULL,
    ultima_deteccao_em TEXT NOT NULL,
    resolvido_em TEXT,
    resolvido_por TEXT CHECK (resolvido_por IN ('coleta')),
    coleta_id INTEGER,
    ultima_coleta_id INTEGER,
    exemplo INTEGER NOT NULL DEFAULT 0 CHECK (exemplo IN (0, 1)),
    criado_em TEXT NOT NULL
);
CREATE UNIQUE INDEX ux_incidente_aberto ON incidente (chave, escopo, exemplo) WHERE resolvido_em IS NULL;
CREATE INDEX ix_incidente_problema ON incidente (problema_id);
CREATE INDEX ix_incidente_escopo ON incidente (escopo, exemplo) WHERE resolvido_em IS NULL;
CREATE INDEX ix_incidente_a_triar ON incidente (origem, exemplo) WHERE resolvido_em IS NULL AND problema_id IS NULL;
CREATE INDEX ix_incidente_referencia ON incidente (referencia) WHERE resolvido_em IS NULL;

-- A exposição a uma desconformidade: um por item do manual e condição. item 'fora_do_manual' é o do problema
-- sem item. origem é a fonte do sinal (veredito, prévia); NULL nas condições do núcleo (problema, manual).
CREATE TABLE risco (
    id INTEGER PRIMARY KEY,
    item TEXT NOT NULL,
    condicao TEXT NOT NULL CHECK (condicao IN ('veredito', 'previa', 'problema', 'manual')),
    origem TEXT,
    titulo TEXT NOT NULL,
    descricao TEXT NOT NULL DEFAULT '',
    gravidade TEXT NOT NULL DEFAULT 'nc' CHECK (gravidade IN ('atencao', 'nc')),
    marco TEXT,
    referencias TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(referencias)),
    status TEXT NOT NULL DEFAULT 'aberto' CHECK (status IN ('aberto', 'resolvido', 'fechado')),
    aberto_em TEXT NOT NULL,
    resolvido_em TEXT,
    reaberturas INTEGER NOT NULL DEFAULT 0,
    aceito_ate TEXT,
    aceito_por TEXT,
    aceito_motivo TEXT,
    aceito_em TEXT,
    exemplo INTEGER NOT NULL DEFAULT 0 CHECK (exemplo IN (0, 1)),
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    UNIQUE (item, condicao, exemplo)
);

CREATE TABLE risco_ligacao (
    risco_id INTEGER NOT NULL REFERENCES risco (id),
    alvo_tipo TEXT NOT NULL CHECK (alvo_tipo IN ('problema', 'incidente')),
    alvo_id INTEGER NOT NULL,
    por TEXT NOT NULL CHECK (por IN ('regra', 'manual')),
    ligado_em TEXT NOT NULL,
    PRIMARY KEY (risco_id, alvo_tipo, alvo_id)
);
CREATE INDEX ix_risco_ligacao_alvo ON risco_ligacao (alvo_tipo, alvo_id);

CREATE TABLE acao_manual (
    id INTEGER PRIMARY KEY,
    alvo_tipo TEXT NOT NULL CHECK (alvo_tipo IN ('incidente', 'problema', 'risco', 'regra_triagem')),
    alvo_id INTEGER NOT NULL,
    acao TEXT NOT NULL CHECK (acao IN (
        'triar', 'tirar_do_problema', 'juntar', 'renomear', 'definir_item', 'fechar', 'destravar', 'abrir_risco',
        'aceitar_risco', 'revogar_aceite', 'fechar_risco', 'ligar_regra', 'desligar_regra')),
    usuario TEXT NOT NULL CHECK (length(trim(usuario)) > 0),
    motivo TEXT NOT NULL DEFAULT '',
    dados TEXT CHECK (dados IS NULL OR json_valid(dados)),
    criada_em TEXT NOT NULL
);
CREATE INDEX ix_acao_manual_alvo ON acao_manual (alvo_tipo, alvo_id);

-- O que a automação fez, para a linha do tempo e para o gatilho de reincidência.
CREATE TABLE evento (
    id INTEGER PRIMARY KEY,
    alvo_tipo TEXT NOT NULL CHECK (alvo_tipo IN ('problema', 'risco')),
    alvo_id INTEGER NOT NULL,
    tipo TEXT NOT NULL CHECK (tipo IN ('reaberto', 'resolvido', 'aberto', 'piorou', 'aceite_vencido',
                                       'aceite_encerrado')),
    em TEXT NOT NULL,
    dados TEXT CHECK (dados IS NULL OR json_valid(dados))
);
CREATE INDEX ix_evento_alvo ON evento (alvo_tipo, alvo_id, em);

ALTER TABLE metrica_fonte ADD COLUMN a_triar INTEGER NOT NULL DEFAULT 0;
