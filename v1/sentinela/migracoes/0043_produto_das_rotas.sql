-- #55: o produto de cada rota dentro do domínio, no padrão do Open Finance (Investimentos > Fundos de investimento,
-- Operações de crédito > Empréstimos...), pela família. NULL quando o domínio não tem produtos ou a família não casa
-- com nenhum ("Outros"). O mapa é derivado e se refaz na subida do serviço.
ALTER TABLE rota_dominio ADD COLUMN produto TEXT;
CREATE INDEX rota_dominio_produto ON rota_dominio (dominio, produto);
