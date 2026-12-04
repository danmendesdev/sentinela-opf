-- #27: quanto a última tentativa de cada dashboard levou e quanto cada visual custou nela, para achar onde o
-- tempo do ciclo vai. `tempos` é um JSON só com nomes de fase e segundos (abertura, abas, bloco, desenho, menu, csv,
-- leitura, gravacao, recarga, fim e outros); nenhum nome do material do QuickSight entra nele.
ALTER TABLE dashboard ADD COLUMN duracao_s REAL;        -- total da última tentativa, com sucesso ou erro
ALTER TABLE dashboard ADD COLUMN tempos TEXT;
ALTER TABLE dashboard_visual ADD COLUMN duracao_s REAL; -- do ver_bloco ao fim da gravação, na última exportação
ALTER TABLE dashboard_visual ADD COLUMN tempos TEXT;
