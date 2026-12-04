-- #20: as fontes internas do Dream Bank (catálogo interno, Dynatrace, ServiceNow e Archer), lidas de arquivos em
-- data/interno/<fonte>/, e o cruzamento delas com as fontes públicas. Cada leitura substitui o retrato da fonte. A
-- massa fictícia (pasta com o arquivo `_exemplo`) fica marcada em `interno_leitura.exemplo`; dentro do Dream Bank,
-- o banco é reconstruído com os exports reais.

-- O estado da última leitura de cada arquivo de cada fonte.
CREATE TABLE interno_leitura (
    fonte_id TEXT NOT NULL,
    arquivo TEXT NOT NULL,                -- o tipo de arquivo da fonte: componentes, metricas, problemas...
    caminho TEXT,                         -- o arquivo lido, relativo a data/
    linhas INTEGER NOT NULL DEFAULT 0,    -- linhas gravadas
    nao_entendidas INTEGER NOT NULL DEFAULT 0,
    erros TEXT NOT NULL DEFAULT '[]',     -- JSON: os primeiros motivos das linhas não entendidas
    exemplo INTEGER NOT NULL DEFAULT 0 CHECK (exemplo IN (0, 1)),
    erro TEXT,                            -- por que o arquivo não foi lido; NULL depois de uma leitura
    lido_em TEXT NOT NULL,
    PRIMARY KEY (fonte_id, arquivo)
);

-- Catálogo interno (CMDB, alimentado pelo ADX): um componente de software por rota e marca.
CREATE TABLE interno_componente (
    id INTEGER PRIMARY KEY,
    componente TEXT NOT NULL,
    rota TEXT NOT NULL,                   -- o caminho, sem host: /open-banking/accounts/v2/accounts/{accountId}
    api TEXT,                             -- /open-banking/<api>/v<n>, tirado da rota
    metodo TEXT,
    versao TEXT NOT NULL,
    marca TEXT NOT NULL,                  -- como o CMDB escreve
    marca_id TEXT,                        -- a marca do diretório com o mesmo nome; NULL sem par
    familia_api TEXT,                     -- a família do diretório pela API; NULL sem par
    ambiente TEXT,
    producao INTEGER NOT NULL CHECK (producao IN (0, 1)),
    owner TEXT,
    sistema TEXT,
    openapi TEXT,                         -- o OpenAPI exposto, relativo à pasta da fonte
    atualizado_em TEXT
);
CREATE INDEX ix_interno_componente_api ON interno_componente (api, marca_id);

-- Dynatrace: as métricas por rota e dia e os problemas.
CREATE TABLE dynatrace_metrica (
    dia TEXT NOT NULL,
    rota TEXT NOT NULL,
    metodo TEXT NOT NULL DEFAULT '',
    servico TEXT,
    requisicoes INTEGER NOT NULL,
    erros INTEGER NOT NULL,
    disponibilidade REAL,                 -- %, como o export traz; sem a coluna, 100 × (1 − erros ÷ requisições)
    latencia_p95_ms REAL,
    PRIMARY KEY (dia, rota, metodo)
);

CREATE TABLE dynatrace_problema (
    id TEXT PRIMARY KEY,
    titulo TEXT NOT NULL,
    severidade TEXT,
    status TEXT NOT NULL,
    aberto INTEGER NOT NULL CHECK (aberto IN (0, 1)),
    inicio TEXT,
    fim TEXT,
    rota TEXT,
    servico TEXT
);

-- ServiceNow: os incidentes e as mudanças.
CREATE TABLE servicenow_incidente (
    numero TEXT PRIMARY KEY,
    titulo TEXT NOT NULL,
    descricao TEXT,
    estado TEXT NOT NULL,
    aberto INTEGER NOT NULL CHECK (aberto IN (0, 1)),
    prioridade TEXT,
    aberto_em TEXT,
    resolvido_em TEXT,
    grupo TEXT,
    item_configuracao TEXT,
    categoria TEXT
);

CREATE TABLE servicenow_mudanca (
    numero TEXT PRIMARY KEY,
    titulo TEXT,
    estado TEXT NOT NULL,
    item_configuracao TEXT,
    versao TEXT,
    implantado_em TEXT,
    planejado_em TEXT
);

-- Archer: os riscos corporativos, com os itens do manual ligados pela config.
CREATE TABLE archer_risco (
    id TEXT PRIMARY KEY,
    titulo TEXT,
    descricao TEXT,
    owner TEXT,
    prazo TEXT,
    status TEXT,
    itens TEXT NOT NULL DEFAULT '[]'      -- JSON: os itens do Manual de Monitoramento ligados
);

-- Cruzamento: o retrato de cada verificação, conforme ou não, refeito a cada coleta.
CREATE TABLE cruzamento_resultado (
    verificacao TEXT NOT NULL CHECK (verificacao IN ('versao_atras_do_marco', 'endpoint_ausente_na_marca',
                                                     'contrato_divergente')),
    chave TEXT NOT NULL,                  -- o que foi verificado: marca|família, marca|API ou API
    conforme INTEGER NOT NULL CHECK (conforme IN (0, 1)),
    marca TEXT,
    alvo TEXT,                            -- a família ou a API
    motivos TEXT NOT NULL DEFAULT '[]',   -- JSON: o porquê de não estar conforme
    prazo TEXT,                           -- o prazo do marco descumprido (versao_atras_do_marco)
    calculado_em TEXT NOT NULL,
    PRIMARY KEY (verificacao, chave)
);
