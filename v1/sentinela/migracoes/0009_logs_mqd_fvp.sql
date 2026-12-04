-- #10: leitura dos logs de MQD e FVP anexados aos chamados do Service Desk.
-- Uma linha por chamado com log: o estado da leitura do log mais recente. As falhas viram
-- incidentes no núcleo; aqui fica só o resumo, para a completude, a aderência e as lacunas.

CREATE TABLE leitura_log (
    fonte_id TEXT NOT NULL REFERENCES fonte (id),
    chamado_id INTEGER NOT NULL REFERENCES chamado (id) ON DELETE CASCADE,
    anexo_id INTEGER REFERENCES anexo (id) ON DELETE SET NULL,   -- o anexo lido (o log mais recente)
    estado TEXT NOT NULL CHECK (estado IN ('lido', 'erro', 'aguardando')),
    formato TEXT CHECK (formato IN ('mqd_csv', 'fvp_json', 'fvp_html')),
    executado_em TEXT,            -- início da execução (FVP) ou envio do relatório (MQD), ISO em UTC
    teste TEXT,                   -- FVP: módulo de teste; MQD: família da API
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
