-- #54: o histórico dos chamados passa a guardar o texto livre e as pessoas e equipes da tabela de detalhe do painel.
-- O Sentinela roda dentro do Dream Bank, onde o uso dessas informações é liberado (decisão de 23/11/2026). Coluna
-- ausente no CSV fica nula.
ALTER TABLE chamado_historico ADD COLUMN titulo TEXT;
ALTER TABLE chamado_historico ADD COLUMN descricao TEXT;
ALTER TABLE chamado_historico ADD COLUMN solucao TEXT;
ALTER TABLE chamado_historico ADD COLUMN solicitante TEXT;          -- usuário solicitante ou nome do requisitante
ALTER TABLE chamado_historico ADD COLUMN grupo_requisitante TEXT;
ALTER TABLE chamado_historico ADD COLUMN equipe_atendimento TEXT;
ALTER TABLE chamado_historico ADD COLUMN equipe_solucionadora TEXT;
ALTER TABLE chamado_historico ADD COLUMN analista TEXT;             -- analista responsável
ALTER TABLE chamado_historico ADD COLUMN tipo_erro TEXT;
ALTER TABLE chamado_historico ADD COLUMN api TEXT;                  -- nome e versão da API
ALTER TABLE chamado_historico ADD COLUMN produto TEXT;              -- produto ou funcionalidade
