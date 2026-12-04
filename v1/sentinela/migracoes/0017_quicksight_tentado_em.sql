-- #28: a última vez em que o CSV do visual foi pedido ao QuickSight. O visual sem tempo conhecido é pulado nas
-- exportações seguintes, e só o tentado há mais tempo é pedido de novo. As linhas antigas recebem a exportação.
ALTER TABLE dashboard_visual ADD COLUMN tentado_em TEXT;
UPDATE dashboard_visual SET tentado_em = exportado_em WHERE exportado_em IS NOT NULL;
