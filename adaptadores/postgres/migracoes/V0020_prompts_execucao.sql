-- Prompts alterados da triagem do vies, guardados pelo sha256 do texto (tabela imutável pela API).

CREATE TABLE IF NOT EXISTS prompts_execucao (
    sha256      TEXT COLLATE "C" PRIMARY KEY,
    texto       TEXT COLLATE "C" NOT NULL,
    versao_base TEXT COLLATE "C" NOT NULL,
    criado_por  TEXT COLLATE "C",
    criado_em   TEXT COLLATE "C" NOT NULL
);
