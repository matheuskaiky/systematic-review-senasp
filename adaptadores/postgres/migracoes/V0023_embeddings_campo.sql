-- Campo do texto de cada vetor (título, resumo ou trecho da busca); vetores antigos ficam com campo = 'ficha'.
ALTER TABLE embeddings ADD COLUMN IF NOT EXISTS campo TEXT COLLATE "C" NOT NULL DEFAULT 'ficha' CHECK (campo IN ('ficha', 'titulo', 'resumo', 'trecho'));
