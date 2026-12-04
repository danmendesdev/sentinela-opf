-- #17: o prazo regulatório passa a ser de cada incidente (o prazo que a fonte dá para corrigir,
-- ISO em UTC). O prazo do problema é o menor entre os incidentes abertos, recalculado pelo motor.
ALTER TABLE incidente ADD COLUMN prazo_regulatorio TEXT;
