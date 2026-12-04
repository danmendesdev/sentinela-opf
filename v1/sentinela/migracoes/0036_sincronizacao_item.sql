-- #49: o item que a sincronização forçou sozinho (o "Exportar agora" ou o --dashboard da linha de comando), com o
-- nome dele no momento da sincronização, para o histórico dizer qual foi mesmo depois de o item sair da lista.
ALTER TABLE sincronizacao ADD COLUMN item_forcado TEXT;
ALTER TABLE sincronizacao ADD COLUMN item_forcado_nome TEXT;
