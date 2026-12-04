-- #34: o grupo ganha um nome pela causa, estável entre as detecções. A descrição continua sendo a última ocorrência.
ALTER TABLE problema ADD COLUMN titulo TEXT;

-- O chamado vencido é o único tipo do Service Desk, que só ganharia o título na próxima sync (com rede). Os outros
-- tipos ganham o título na próxima sync do coletor dele, que relê tudo sem rede.
UPDATE problema SET titulo = 'Chamados fora do prazo em ' || rota WHERE tipo = 'chamado_fora_do_prazo';
