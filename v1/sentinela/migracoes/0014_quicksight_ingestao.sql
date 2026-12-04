-- #11: a ingestão de cada dashboard é ligada ou desligada pela tela Coletas. Fica no banco, e não na
-- config (que está no Git), porque o nome dos dashboards vem do material confidencial do QuickSight.
ALTER TABLE dashboard ADD COLUMN ingestao_ativa INTEGER NOT NULL DEFAULT 1 CHECK (ingestao_ativa IN (0, 1));
ALTER TABLE dashboard ADD COLUMN ingestao_alterada_em TEXT;   -- quando a pessoa ligou ou desligou
ALTER TABLE dashboard ADD COLUMN ingestao_alterada_por TEXT;  -- quem (nome digitado na tela, como nas ações)
ALTER TABLE dashboard ADD COLUMN ingestao_motivo TEXT;
