-- Consultas livres dispensadas na página Termos: quem dispensou e quando (a consulta e seus resultados ficam).

ALTER TABLE termos_temporarios ADD COLUMN IF NOT EXISTS dispensado_em TEXT COLLATE "C";
ALTER TABLE termos_temporarios ADD COLUMN IF NOT EXISTS dispensado_por TEXT COLLATE "C";
