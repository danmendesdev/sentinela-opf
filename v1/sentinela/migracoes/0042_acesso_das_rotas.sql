-- #55: o acesso de cada rota do mapa de domínios, pela família: pública (dados abertos e APIs comuns, sem
-- consentimento do cliente) ou do cliente (exige o consentimento). O mapa é derivado e se refaz na subida do serviço.
ALTER TABLE rota_dominio ADD COLUMN acesso TEXT NOT NULL DEFAULT 'cliente' CHECK (acesso IN ('publica', 'cliente'));
CREATE INDEX rota_dominio_acesso ON rota_dominio (acesso);
