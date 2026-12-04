-- #12: PCM pelo painel "Monitoramento Operacional PCM" do QuickSight e pelos chamados do Service Desk.

-- Percentual diário de reportes no prazo, por rota, lido do painel. Indicador d1: até as 8h do dia seguinte
-- (aba Envio de Reportes); d7: em até 7 dias (aba Envio de Reportes até 7 dias). Cada leitura substitui o
-- período que o CSV cobre e mantém os dias anteriores.
CREATE TABLE pcm_reporte_diario (
    indicador TEXT NOT NULL CHECK (indicador IN ('d1', 'd7')),
    data TEXT NOT NULL,                   -- dia do envio (aaaa-mm-dd)
    rota TEXT NOT NULL,                   -- "GET /automatic-payments/v2/recurring-consents/{recurringConsentId}"
    familia_api TEXT,
    tipo_dado TEXT,                       -- coluna "origem" do painel: o tipo de dado reportado
    esperados INTEGER,
    no_prazo INTEGER,
    faltantes INTEGER,
    percentual REAL NOT NULL,             -- de 0 a 100
    dashboard_id TEXT NOT NULL,
    visual_id TEXT NOT NULL,
    lido_em TEXT NOT NULL,
    PRIMARY KEY (indicador, data, rota)
);

-- Estado da última leitura de cada indicador do painel.
CREATE TABLE pcm_leitura_painel (
    indicador TEXT PRIMARY KEY CHECK (indicador IN ('d1', 'd7')),
    dashboard_id TEXT,
    visual_id TEXT,
    aba TEXT,
    linhas INTEGER,
    nao_entendidas INTEGER NOT NULL DEFAULT 0,
    data_inicio TEXT,
    data_fim TEXT,
    exportado_em TEXT,                    -- quando o QuickSight exportou o CSV lido
    erro TEXT,                            -- por que não deu para ler; NULL depois de uma leitura
    lido_em TEXT NOT NULL
);

-- Percentual por dia e rota que o chamado de notificação traz (SLA D+1 ou D+7), para conferir com o painel.
CREATE TABLE pcm_reporte_chamado (
    chamado_id INTEGER NOT NULL REFERENCES chamado (id) ON DELETE CASCADE,
    indicador TEXT NOT NULL CHECK (indicador IN ('d1', 'd7')),
    data TEXT NOT NULL,
    rota TEXT NOT NULL,
    percentual REAL NOT NULL,
    PRIMARY KEY (chamado_id, indicador, data, rota)
);

-- A leitura dos logs ganha o formato dos CSVs da PCM. O SQLite não altera um CHECK: a tabela é recriada.
CREATE TABLE leitura_log_nova (
    fonte_id TEXT NOT NULL REFERENCES fonte (id),
    chamado_id INTEGER NOT NULL REFERENCES chamado (id) ON DELETE CASCADE,
    anexo_id INTEGER REFERENCES anexo (id) ON DELETE SET NULL,   -- o anexo lido (o log mais recente)
    estado TEXT NOT NULL CHECK (estado IN ('lido', 'erro', 'aguardando')),
    formato TEXT CHECK (formato IN ('mqd_csv', 'fvp_json', 'fvp_html', 'pcm_csv')),
    executado_em TEXT,            -- início da execução (FVP) ou envio do relatório (MQD, PCM), ISO em UTC
    teste TEXT,                   -- FVP: módulo de teste; MQD: família da API; PCM: tipo do CSV
    marca TEXT,                   -- FVP: marca do servidor testado (ex.: dreambank)
    resultado TEXT,               -- FVP: PASSED, FAILED, WARNING, REVIEW, INTERRUPTED ou UNKNOWN
    verificacoes INTEGER,         -- FVP: linhas com SUCCESS, FAILURE, WARNING ou REVIEW
    aprovadas INTEGER,            -- FVP: linhas com SUCCESS
    falhas INTEGER NOT NULL DEFAULT 0,          -- incidentes distintos do log
    nao_entendidas INTEGER NOT NULL DEFAULT 0,  -- linhas que o parser não entendeu
    avisos TEXT,                  -- JSON: o que não foi entendido (até 20 textos curtos)
    erro TEXT,                    -- falha ao ler o arquivo
    lido_em TEXT NOT NULL,
    PRIMARY KEY (fonte_id, chamado_id)
);

INSERT INTO leitura_log_nova (fonte_id, chamado_id, anexo_id, estado, formato, executado_em, teste, marca, resultado,
                              verificacoes, aprovadas, falhas, nao_entendidas, avisos, erro, lido_em)
SELECT fonte_id, chamado_id, anexo_id, estado, formato, executado_em, teste, marca, resultado, verificacoes, aprovadas,
       falhas, nao_entendidas, avisos, erro, lido_em
FROM leitura_log;

DROP TABLE leitura_log;
ALTER TABLE leitura_log_nova RENAME TO leitura_log;

UPDATE pendencia SET status = 'resolvida', resolvida_em = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE codigo = 'pcm_origem' AND status = 'aberta';
