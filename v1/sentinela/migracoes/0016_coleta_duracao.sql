-- #26: tempo de trabalho de cada coleta, em segundos, medido pelo relógio monotônico (não conta a máquina
-- suspensa). A coleta órfã fica NULL: o processo morreu e não há medida.
ALTER TABLE coleta ADD COLUMN duracao_s REAL;

-- As coletas antigas recebem a diferença entre as datas, a melhor estimativa que há (pode incluir tempo de máquina
-- suspensa). A órfã e a em andamento ficam sem duração.
UPDATE coleta
SET duracao_s = round((julianday(finalizada_em) - julianday(iniciada_em)) * 86400, 1)
WHERE finalizada_em IS NOT NULL
  AND status IN ('sucesso', 'erro')
  AND coalesce(erro, '') <> 'Coleta interrompida: o processo terminou antes do fim';
