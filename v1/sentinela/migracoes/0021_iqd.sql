-- #14: IQD pelo painel "Motor de Qualidade de Dados" do QuickSight, lido do que a #11 já exportou.

-- Estado da última leitura de cada visual do painel.
CREATE TABLE iqd_leitura_painel (
    indicador TEXT PRIMARY KEY CHECK (indicador IN ('iqd', 'iqf', 'oficial', 'tickets')),
    dashboard_id TEXT,
    visual_id TEXT,
    aba TEXT,
    linhas INTEGER,
    nao_entendidas INTEGER NOT NULL DEFAULT 0,
    inicio TEXT,                          -- primeiro mês do CSV (o dia da solicitação, nos tickets)
    fim TEXT,
    exportado_em TEXT,                    -- quando o QuickSight exportou o CSV lido
    erro TEXT,                            -- por que não deu para ler; NULL depois de uma leitura
    lido_em TEXT NOT NULL
);

-- IQD mensal de cada instituição do conglomerado configurado, com a posição dela no ecossistema.
CREATE TABLE iqd_mensal (
    mes TEXT NOT NULL,                    -- aaaa-mm
    instituicao TEXT NOT NULL,
    conglomerado TEXT NOT NULL,
    iqd REAL NOT NULL,                    -- de 0 a 100
    conforme INTEGER NOT NULL CHECK (conforme IN (0, 1)),
    posicao INTEGER NOT NULL,             -- 1 = maior IQD do mês
    instituicoes INTEGER NOT NULL,        -- instituições com IQD no mês
    dashboard_id TEXT,
    visual_id TEXT,
    lido_em TEXT NOT NULL,
    PRIMARY KEY (mes, instituicao)
);

-- O ecossistema em cada mês: só os agregados, sem o IQD de cada uma das outras instituições.
CREATE TABLE iqd_ecossistema (
    mes TEXT PRIMARY KEY,
    instituicoes INTEGER NOT NULL,
    conformes INTEGER NOT NULL,
    mediana REAL NOT NULL,
    lido_em TEXT NOT NULL
);

-- IQF de cada família de APIs, por mês e instituição do conglomerado, com os índices que o compõem.
CREATE TABLE iqd_familia (
    mes TEXT NOT NULL,
    instituicao TEXT NOT NULL,
    familia TEXT NOT NULL,
    iqf REAL NOT NULL,                    -- de 0 a 100, como os índices
    ir REAL,                              -- índice de resolução; vazio quando o mês não teve ticket
    ic REAL,                              -- índice de confiabilidade
    ia REAL,                              -- índice de abrangência
    conforme INTEGER NOT NULL CHECK (conforme IN (0, 1)),
    requisicoes INTEGER,
    requisicoes_com_erro INTEGER,
    tickets_abertos INTEGER,
    tickets_encerrados INTEGER,
    dashboard_id TEXT,
    visual_id TEXT,
    lido_em TEXT NOT NULL,
    PRIMARY KEY (mes, instituicao, familia)
);

-- IQD e status do conglomerado, como a aba IQD Desconformidade 95% enquadra.
CREATE TABLE iqd_oficial (
    mes TEXT NOT NULL,
    conglomerado TEXT NOT NULL,
    iqd REAL,
    conforme INTEGER NOT NULL CHECK (conforme IN (0, 1)),
    status TEXT,
    dashboard_id TEXT,
    visual_id TEXT,
    lido_em TEXT NOT NULL,
    PRIMARY KEY (mes, conglomerado)
);

-- Tickets do MQD da aba Tickets MQD. Nome, usuário, título, descrição e solução não entram.
CREATE TABLE iqd_ticket (
    numero INTEGER PRIMARY KEY,
    status TEXT,
    aberto INTEGER NOT NULL CHECK (aberto IN (0, 1)),
    aberto_em TEXT,                       -- aaaa-mm-dd
    encerrado_em TEXT,
    prazo_em TEXT,
    situacao_sla TEXT,
    categoria TEXT,
    terceiro_nivel TEXT,
    dashboard_id TEXT,
    visual_id TEXT,
    lido_em TEXT NOT NULL
);

UPDATE pendencia SET status = 'resolvida', resolvida_em = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE codigo = 'iqd_origem' AND status = 'aberta';
