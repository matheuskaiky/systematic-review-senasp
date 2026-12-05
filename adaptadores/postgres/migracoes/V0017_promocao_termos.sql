-- Promoção de consultas livres (`LX`) a termos padrão sem reescrever registros.

ALTER TABLE termos_temporarios ADD COLUMN IF NOT EXISTS promovido_para TEXT COLLATE "C";
