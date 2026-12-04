-- #37: a prévia dos itens 2.2 I e 2.2 IV confere com o diretório de hoje as versões de API que o painel "Área de
-- gestão de desconformidades 2.0" acompanhou no último dia da tabela diária. A fonte `desconformidades` guarda essas
-- versões a cada leitura da aba; a do veredito (`portal_dados`) as lê.
CREATE TABLE desconformidade_versao (
    item TEXT NOT NULL,                   -- "2.2 I" (versões a publicar) ou "2.2 IV" (versões a retirar)
    marca TEXT NOT NULL,                  -- como o painel escreve (o servidor de autorização)
    endpoint TEXT NOT NULL,               -- o caminho, com a major: "/accounts/v2/accounts"
    versao TEXT NOT NULL,
    prevista TEXT,                        -- aaaa-mm-dd: a publicação ou a retirada prevista
    diretorio TEXT CHECK (diretorio IN ('C', 'NC')),   -- a situação no Diretório nesse dia
    producao TEXT CHECK (producao IN ('C', 'NC')),     -- a situação em produção nesse dia
    dia TEXT NOT NULL,                    -- aaaa-mm-dd: o último dia da tabela diária
    dashboard_id TEXT,
    lido_em TEXT NOT NULL,
    PRIMARY KEY (item, marca, endpoint, versao)
);
