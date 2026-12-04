-- #18: agrupamento manual. O grupo agrupado (a origem) fica fechado e travado e aponta para o
-- grupo que recebeu os incidentes dele (o destino). Detecção nova da chave da origem entra no destino.
-- O ponteiro nunca forma cadeia: quando o destino é agrupado em outro, quem apontava para ele passa
-- a apontar para o novo destino.
ALTER TABLE problema ADD COLUMN agrupado_em INTEGER REFERENCES problema (id);
CREATE INDEX ix_problema_agrupado ON problema (agrupado_em) WHERE agrupado_em IS NOT NULL;
