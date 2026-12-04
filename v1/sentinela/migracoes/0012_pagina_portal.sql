-- Cópia da listagem de páginas do portal (#5). Listar a subárvore inteira de "Especificações de APIs"
-- (2 mil páginas, com os ancestrais) leva ~25 s; com a cópia, o sync do catálogo pede ao portal só as
-- páginas alteradas desde a última vista e refaz a listagem completa uma vez por dia, para notar página
-- apagada ou movida.

CREATE TABLE pagina_portal (
    raiz_id TEXT NOT NULL,                -- página raiz da listagem (parametros.pagina_especificacoes)
    id TEXT NOT NULL,                     -- id da página no Confluence
    titulo TEXT NOT NULL,
    ancestrais TEXT NOT NULL,             -- JSON: [[id, título], ...] da raiz do espaço até o pai
    versao INTEGER NOT NULL,              -- version.number
    alterada_em TEXT,                     -- version.when
    url TEXT NOT NULL,
    vista_em TEXT NOT NULL,               -- sync que trouxe a página do portal pela última vez
    PRIMARY KEY (raiz_id, id)
);
