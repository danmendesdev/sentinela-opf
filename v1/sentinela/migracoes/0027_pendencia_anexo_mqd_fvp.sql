-- #10: a pendência do formato do anexo de MQD e FVP foi resolvida em 18/11/2026, com os anexos reais: o CSV do MQD
-- traz só os endpoints com erro (a aderência fica contagem) e o log do FVP traz todas as verificações, com o mesmo
-- formato nos módulos de teste vistos (docs/arquitetura.md, MQD e FVP).
UPDATE pendencia SET status = 'resolvida', resolvida_em = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE codigo = 'anexo_mqd_fvp' AND status = 'aberta';
