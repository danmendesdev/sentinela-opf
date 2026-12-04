-- #43: o degrau da consequência de cada item do Manual de Monitoramento (relatório, plano de adequação e reiteração),
-- pela tabela de ações do painel "Indicadores de Monitoramento Regulatório e Governança Operacional - Participantes"
-- do QuickSight, lida do que a #11 já exportou. Fonte `planos_adequacao`. O risco ganha a condição `plano`.

-- Estado da última leitura da tabela de ações (uma linha só).
CREATE TABLE plano_adequacao_leitura (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    dashboard_id TEXT,
    visual_id TEXT,                       -- o visual lido (dashboard_visual.id)
    aba TEXT,
    linhas INTEGER,
    nao_entendidas INTEGER NOT NULL DEFAULT 0,
    outras_instituicoes INTEGER NOT NULL DEFAULT 0,   -- linhas de outra instituição, deixadas de fora
    deletadas INTEGER NOT NULL DEFAULT 0,             -- linhas com "item deletado", deixadas de fora
    exportado_em TEXT,
    erro TEXT,                            -- por que não deu para ler; NULL depois de uma leitura
    lido_em TEXT NOT NULL
);

-- Um plano de adequação por chamado do Service Desk, como o cronograma do painel mostra.
CREATE TABLE plano_adequacao (
    chamado TEXT PRIMARY KEY,             -- o número do chamado
    categoria TEXT,                       -- a categoria de 3º nível: "Apresentação do Plano de Adequação"...
    ocorrencia_reiterada TEXT,            -- "Primeira", "Segunda"; NULL quando o painel não marca
    situacao_chamado TEXT,                -- a situação do chamado no Service Desk, como o painel escreve
    situacao_plano TEXT,                  -- "Aprovado"...
    sla TEXT,                             -- "DENTRO do SLA", "FORA do SLA"...
    solicitado_em TEXT,                   -- aaaa-mm-dd
    prazo_sla TEXT,
    encerrado_em TEXT,
    chamado_base TEXT,                    -- o chamado de origem do plano ("PA base")
    em_andamento INTEGER NOT NULL CHECK (em_andamento IN (0, 1)),
    lido_em TEXT NOT NULL
);

-- As entregas (ações) do cronograma de cada plano, por item. O painel repete as ações do chamado em cada item.
CREATE TABLE plano_adequacao_entrega (
    id INTEGER PRIMARY KEY,
    chamado TEXT NOT NULL REFERENCES plano_adequacao (chamado) ON DELETE CASCADE,
    item TEXT,                            -- o código do item do manual ("2.3"); NULL fora do manual
    item_texto TEXT NOT NULL,             -- o item monitorado como o painel escreve
    situacao TEXT NOT NULL CHECK (situacao IN ('concluida', 'pendente', 'atrasada', 'cancelada')),
    situacao_painel TEXT,                 -- "Concluído", "Atrasado", "Atrasado com Declaração"...
    declaracao INTEGER NOT NULL DEFAULT 0 CHECK (declaracao IN (0, 1)),   -- atrasada com declaração
    inicio TEXT,                          -- aaaa-mm-dd
    prazo TEXT                            -- a data final da entrega
);

CREATE INDEX idx_plano_adequacao_entrega_item ON plano_adequacao_entrega (item);
CREATE INDEX idx_plano_adequacao_entrega_chamado ON plano_adequacao_entrega (chamado);

-- A condição `plano` no risco. O SQLite não altera um CHECK, então a tabela é refeita com as mesmas colunas.
CREATE TABLE risco_nova (
    id INTEGER PRIMARY KEY,
    item TEXT NOT NULL,
    condicao TEXT NOT NULL CHECK (condicao IN ('veredito', 'previa', 'plano', 'problema', 'manual')),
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

INSERT INTO risco_nova (id, item, condicao, origem, titulo, descricao, gravidade, marco, referencias, status, aberto_em,
                        resolvido_em, reaberturas, aceito_ate, aceito_por, aceito_motivo, aceito_em, exemplo,
                        criado_em, atualizado_em)
SELECT id, item, condicao, origem, titulo, descricao, gravidade, marco, referencias, status, aberto_em, resolvido_em,
       reaberturas, aceito_ate, aceito_por, aceito_motivo, aceito_em, exemplo, criado_em, atualizado_em
FROM risco;

DROP TABLE risco;
ALTER TABLE risco_nova RENAME TO risco;
