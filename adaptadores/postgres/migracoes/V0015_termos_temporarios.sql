-- Consultas livres registradas com código temporário LX no banco vies.

CREATE TABLE IF NOT EXISTS termos_temporarios (
    codigo    TEXT COLLATE "C" PRIMARY KEY,
    texto     TEXT COLLATE "C" NOT NULL,
    chave     TEXT COLLATE "C" NOT NULL UNIQUE,
    run_id    TEXT COLLATE "C" NOT NULL,
    criado_em TEXT COLLATE "C" NOT NULL
);
