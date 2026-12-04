-- #52: de quais fontes cada uma depende (JSON, lista de ids de `config/fontes.yaml`). A primeira é o grupo da fonte
-- na visão operacional; as outras viram a etiqueta "também usa".
ALTER TABLE fonte ADD COLUMN depende_de TEXT NOT NULL DEFAULT '[]';
