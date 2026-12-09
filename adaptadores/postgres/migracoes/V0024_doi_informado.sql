-- DOI informado pelo pesquisador (D226): um DOI por artigo, com quem informou e quando.

CREATE TABLE IF NOT EXISTS artigo_doi_informado (
    artigo_id     BIGINT PRIMARY KEY REFERENCES artigos(artigo_id),
    doi           TEXT COLLATE "C" NOT NULL,
    informado_por TEXT COLLATE "C" NOT NULL,
    informado_em  TEXT COLLATE "C" NOT NULL
);
