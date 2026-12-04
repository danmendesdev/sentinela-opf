-- #24: PDF sem texto extraível passa a ser lido por OCR (tesseract), quando instalado.

-- Marca o texto que veio do OCR. O formato continua 'pdf'.
ALTER TABLE informe ADD COLUMN lido_por_ocr INTEGER NOT NULL DEFAULT 0 CHECK (lido_por_ocr IN (0, 1));

-- O PDF sem texto ganha um erro próprio, que volta para a fila quando o OCR é instalado.
UPDATE informe
SET erro = 'PDF sem texto extraível (texto em imagem); instale o tesseract para ler por OCR'
WHERE baixado = 0 AND erro = 'Informe sem texto legível' AND lower(url) LIKE '%.pdf';
