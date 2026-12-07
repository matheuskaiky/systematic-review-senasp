"""Promoção de uma consulta livre a termo padrão (pedido (b) da D201), sem reescrever registros: criar um termo cujo texto
é igual (chave da D201) ao de um `LX` marca o `LX` com `promovido_para` = o código novo. O `LX` some da lista de consultas
livres, nunca é reaproveitado, seus resultados contam e aparecem sob o termo padrão, e `/termos/LX` leva ao termo padrão.
As ocorrências, as consultas registradas das execuções e as chamadas continuam com o `LX`, como foram gravadas."""
import pathlib
import sqlite3

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import cadastro_termos as CT
from dominio.modelos import Termo
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

RAIZ = pathlib.Path(__file__).resolve().parent.parent
AGORA = "2026-12-05T04:00:00+00:00"
INICIAIS = {"A": (Termo("LA1", "inteligência artificial", "pt", "conjunto_A"),)}


def _base(caminho):
    r = RepositorioSQLite(caminho)
    r.garantir_cadastro(INICIAIS, AGORA)
    run = r.iniciar_execucao("academico", "h", "{}", "teste00")
    lx = r.registrar_termo_temporario("Policiamento Preditivo", run, AGORA)
    outro = r.registrar_termo_temporario("outra consulta", run, AGORA)
    ch = r.conn.execute("INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, requisitado_em) "
                        "VALUES (?, 'busca_academica', 'p', '{}', 'k1', ?)", (run, AGORA)).lastrowid
    a1 = r.conn.execute("INSERT INTO artigos (chave_dedup, titulo) VALUES ('a1', 'A1')").lastrowid
    a2 = r.conn.execute("INSERT INTO artigos (chave_dedup, titulo) VALUES ('a2', 'A2')").lastrowid
    r.conn.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, ?, ?)", (ch, a1, lx, run))
    r.conn.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, ?, ?)", (ch, a2, lx, run))
    r.conn.commit()
    r.registrar_consultas_da_execucao(run, [(lx, "Policiamento Preditivo")])
    return r, run, lx, outro, (a1, a2)


@pytest.fixture
def base(tmp_path):
    r, run, lx, outro, arts = _base(tmp_path / "vies.db")
    yield r, run, lx, outro, arts, tmp_path / "vies.db"
    r.fechar()


def _sql(caminho, sql, args=()):
    c = sqlite3.connect(caminho)
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


# ---------------------------------------------------------------- esquema
def test_coluna_nova_no_sqlite_e_na_migracao(base):
    r = base[0]
    assert [c["name"] for c in r.conn.execute("PRAGMA table_info(termos_temporarios)")][5] == "promovido_para"
    sql = (RAIZ / "adaptadores" / "postgres" / "migracoes" / "V0017_promocao_termos.sql").read_text(encoding="utf-8")
    comandos = [l.strip() for l in sql.splitlines() if l.strip() and not l.strip().startswith("--")]
    assert comandos == ['ALTER TABLE termos_temporarios ADD COLUMN IF NOT EXISTS promovido_para TEXT COLLATE "C";']


def test_schema_sql_declara_a_coluna_para_bancos_novos():
    import re
    texto = (RAIZ / "adaptadores" / "schema.sql").read_text(encoding="utf-8")
    bloco = re.search(r"CREATE TABLE IF NOT EXISTS termos_temporarios \((.*?)\n\);", texto, re.S).group(1)
    assert re.search(r"\n\s*promovido_para\s+TEXT,\n", bloco)                   # declarada no schema.sql, antes das colunas da dispensa


def test_banco_antigo_ganha_a_coluna_ao_abrir(tmp_path):
    caminho = tmp_path / "antigo.db"
    RepositorioSQLite(caminho).fechar()
    c = sqlite3.connect(caminho)
    c.execute("ALTER TABLE termos_temporarios DROP COLUMN promovido_para")
    c.execute("DELETE FROM meta_schema")
    c.commit()
    c.close()
    RepositorioSQLite(caminho).fechar()
    assert "promovido_para" in [x[1] for x in _sql(caminho, "PRAGMA table_info(termos_temporarios)")]


# ---------------------------------------------------------------- promover
def test_criar_termo_igual_promove_o_temporario(base):
    r, run, lx, outro, arts, caminho = base
    novo = r.criar_termo("A", "policiamento  preditivo", "ana", AGORA)
    assert novo == "LA2"
    assert _sql(caminho, "SELECT promovido_para FROM termos_temporarios WHERE codigo = ?", (lx,)) == [("LA2",)]
    assert r.termos_temporarios() == {outro: "outra consulta"}                    # o LX sai da lista de consultas livres
    hist = _sql(caminho, "SELECT alvo, codigo, acao, texto_antes, texto_depois, usuario, em FROM historico_termos WHERE codigo = 'LA2'")
    assert hist == [("termo", "LA2", "criar", lx, "policiamento  preditivo", "ana", AGORA)]


def test_nada_dos_registros_e_reescrito(base):
    r, run, lx, outro, arts, caminho = base
    antes = (_sql(caminho, "SELECT * FROM ocorrencias ORDER BY ocorrencia_id"), _sql(caminho, "SELECT * FROM execucao_consultas"),
             _sql(caminho, "SELECT * FROM chamadas"))
    r.criar_termo("A", "Policiamento Preditivo", "ana", AGORA)
    assert (_sql(caminho, "SELECT * FROM ocorrencias ORDER BY ocorrencia_id"), _sql(caminho, "SELECT * FROM execucao_consultas"),
            _sql(caminho, "SELECT * FROM chamadas")) == antes


def test_codigo_promovido_nunca_e_reaproveitado(base):
    r, run, lx, outro, arts, caminho = base
    r.criar_termo("A", "Policiamento Preditivo", "ana", AGORA)
    assert r.registrar_termo_temporario("terceira consulta", run, AGORA) not in (lx, outro)


def test_texto_promovido_volta_como_o_codigo_padrao(base):
    r, run, lx, outro, arts, caminho = base
    r.criar_termo("A", "Policiamento Preditivo", "ana", AGORA)
    def foto():
        return (_sql(caminho, "SELECT * FROM termos_temporarios ORDER BY codigo"), _sql(caminho, "SELECT * FROM historico_termos"),
                _sql(caminho, "SELECT * FROM execucao_consultas"), _sql(caminho, "SELECT * FROM chamadas"), r.cadastro_termos())
    antes = foto()
    assert r.registrar_termo_temporario("POLICIAMENTO preditivo", run, AGORA) == "LA2"      # não reativa o LX
    assert foto() == antes and not r.conn.in_transaction                     # nada é escrito


def test_promovido_nao_e_promovido_de_novo(base):
    r, run, lx, outro, arts, caminho = base
    r.criar_termo("A", "Policiamento Preditivo", "ana", AGORA)
    antes = (r.cadastro_termos(), _sql(caminho, "SELECT * FROM termos_temporarios ORDER BY codigo"),
             _sql(caminho, "SELECT * FROM historico_termos"))
    with pytest.raises(CT.ErroCadastroTermos) as e:
        r.criar_termo("A", "policiamento PREDITIVO", "ana", AGORA)
    assert str(e.value) == "Já existe um termo com este texto."
    assert (r.cadastro_termos(), _sql(caminho, "SELECT * FROM termos_temporarios ORDER BY codigo"),
            _sql(caminho, "SELECT * FROM historico_termos")) == antes and not r.conn.in_transaction


def test_textos_dos_temporarios_inclui_os_promovidos(base):
    r, run, lx, outro, arts, caminho = base
    r.criar_termo("A", "Policiamento Preditivo", "ana", AGORA)
    assert r.textos_dos_temporarios() == {lx: "Policiamento Preditivo", outro: "outra consulta"}   # para a triagem


def test_textos_dos_temporarios_em_ordem_numerica(base):
    r, run, lx, outro, arts, caminho = base
    codigos = [lx, outro] + [r.registrar_termo_temporario(f"consulta {i}", run, AGORA) for i in range(3, 11)]
    assert codigos[-1] == "LX10"
    r.criar_termo("A", "consulta 10", "ana", AGORA)                                   # LX10 promovido continua no mapa
    assert list(r.textos_dos_temporarios()) == codigos                               # LX2 antes de LX10


def test_falha_no_meio_desfaz_tudo(base):
    r, run, lx, outro, arts, caminho = base
    r.conn.execute("CREATE TRIGGER falha BEFORE UPDATE ON termos_temporarios BEGIN SELECT RAISE(ABORT, 'falhou'); END")
    r.conn.commit()
    antes = (r.cadastro_termos(), _sql(caminho, "SELECT * FROM termos_temporarios"))
    with pytest.raises(sqlite3.DatabaseError):
        r.criar_termo("A", "Policiamento Preditivo", "ana", AGORA)
    assert (r.cadastro_termos(), _sql(caminho, "SELECT * FROM termos_temporarios")) == antes and not r.conn.in_transaction


# ---------------------------------------------------------------- leitura: resultados sob o termo padrão
def test_contagens_e_resultados_juntam_o_promovido(base):
    r, run, lx, outro, arts, caminho = base
    r.criar_termo("A", "Policiamento Preditivo", "ana", AGORA)
    lt = LeituraPainelSQLite(caminho)
    cont = lt.contagens_por_termo()
    assert cont.get("LA2") == (2, 0) and lx not in cont
    res = lt.resultados_do_termo("LA2")
    assert [a["artigo_id"] for a in res["artigos"]] == list(arts)
    assert lt.termos_temporarios() == {outro: "outra consulta"}


def _referencia(r, run, url, consulta):
    ch = r.conn.execute("SELECT chamada_id FROM chamadas LIMIT 1").fetchone()[0]
    rid = r.conn.execute("INSERT OR IGNORE INTO referencias_web (url_normalizada, url_original, dominio, primeira_vez_run, primeira_vez_em) "
                         "VALUES (?, ?, 'x.org', ?, ?)", (url, url, run, AGORA)).lastrowid
    rid = r.conn.execute("SELECT referencia_id FROM referencias_web WHERE url_normalizada = ?", (url,)).fetchone()[0]
    r.conn.execute("INSERT INTO ocorrencias_web (chamada_id, run_id, conjunto, consulta_id, referencia_id) VALUES (?, ?, 'C', ?, ?)",
                   (ch, run, consulta, rid))
    r.conn.commit()
    return rid


def test_duas_fontes_e_o_mesmo_resultado_pelos_dois_codigos(base):
    r, run, lx, outro, arts, caminho = base
    novo = r.criar_termo("A", "Policiamento Preditivo", "ana", AGORA)
    ch = r.conn.execute("SELECT chamada_id FROM chamadas LIMIT 1").fetchone()[0]
    a3 = r.conn.execute("INSERT INTO artigos (chave_dedup, titulo) VALUES ('a3', 'A3')").lastrowid
    for codigo in (novo, lx):                                                        # a1 achado também pelo código padrão
        r.conn.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, ?, ?)", (ch, arts[0], codigo, run))
    r.conn.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, ?, ?)", (ch, a3, novo, run))
    r.conn.commit()
    r1 = _referencia(r, run, "https://x.org/1", lx)
    _referencia(r, run, "https://x.org/1", novo)                                   # a mesma referência pelos dois códigos
    r2 = _referencia(r, run, "https://x.org/2", novo)
    r3 = _referencia(r, run, "https://x.org/3", lx)
    lt = LeituraPainelSQLite(caminho)
    cont = lt.contagens_por_termo()
    assert cont["LA2"] == (3, 3) and lx not in cont
    res = lt.resultados_do_termo("LA2")
    assert [a["artigo_id"] for a in res["artigos"]] == [arts[0], arts[1], a3]
    assert [x["referencia_id"] for x in res["referencias"]] == sorted([r1, r2, r3])


def _sem_coluna(caminho):
    c = sqlite3.connect(caminho)
    c.execute("ALTER TABLE termos_temporarios DROP COLUMN promovido_para")
    c.commit()
    c.close()


def test_banco_antigo_sem_a_coluna_na_leitura(base):
    r, run, lx, outro, arts, caminho = base
    ref = _referencia(r, run, "https://x.org/1", lx)
    r.fechar()
    _sem_coluna(caminho)                                                             # aberto só pela leitura: não ganha a coluna
    lt = LeituraPainelSQLite(caminho)
    assert lt.contagens_por_termo().get(lx) == (2, 1)                               # sem junção: como hoje, nas duas fontes
    res = lt.resultados_do_termo(lx)
    assert [a["artigo_id"] for a in res["artigos"]] == list(arts) and [x["referencia_id"] for x in res["referencias"]] == [ref]
    assert lt.termos_temporarios() == {}                                            # coluna ausente: lista vazia (decisão do plano)
    assert lt.promovido_de(lx) is None


def test_sem_promocao_nada_muda(base):
    r, run, lx, outro, arts, caminho = base
    lt = LeituraPainelSQLite(caminho)
    assert lt.contagens_por_termo().get(lx) == (2, 0) and lt.termos_temporarios() == {lx: "Policiamento Preditivo", outro: "outra consulta"}


# ---------------------------------------------------------------- páginas
def test_pagina_do_lx_promovido_leva_ao_termo_padrao(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro(INICIAIS, AGORA)
        run = r.iniciar_execucao("academico", "h", "{}", "teste00")
        lx = r.registrar_termo_temporario("Policiamento Preditivo", run, AGORA)
        r.criar_termo("A", "Policiamento Preditivo", "ana", AGORA)
    finally:
        r.fechar()
    _entrar(cli, "chefe")
    chamadas = []
    original = LeituraPainelSQLite.promovido_de

    def contar(self, codigo):
        chamadas.append(codigo)
        return original(self, codigo)

    import pytest as _p
    mp = _p.MonkeyPatch()
    mp.setattr(LeituraPainelSQLite, "promovido_de", contar)
    try:
        resp = cli.get(f"/termos/{lx}", follow_redirects=False)
    finally:
        mp.undo()
    assert resp.status_code == 303 and resp.headers["location"] == "/termos/LA2" and chamadas == [lx]
    t = cli.get("/termos").text
    assert f'<a href="/termos/{lx}">' not in t and '<a href="/termos/LA2">' in t


# ---------------------------------------------------------------- triagem: o texto do LX promovido continua no mapa
def test_triagem_recebe_o_texto_do_lx_promovido(base):
    import main
    r, run, lx, outro, arts, caminho = base
    r.criar_termo("A", "Policiamento Preditivo", "ana", AGORA)
    mapa = main._mapas_termos_triagem("vies", r.textos_dos_temporarios())
    assert mapa["artigo"][lx] == "Policiamento Preditivo"
    fonte = (RAIZ / "main.py").read_text(encoding="utf-8")
    assert "termos_temporarios()" not in fonte and "textos_dos_temporarios()" in fonte   # o chamador da triagem usa a lista completa


# ---------------------------------------------------------------- PostgreSQL
@pytest.mark.postgres
def test_promocao_no_postgres(pg_url):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    from adaptadores.repositorio_postgres import RepositorioPostgres
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        r = RepositorioPostgres(pool, CX.chaves_do_banco(pool))
        r.garantir_cadastro(INICIAIS, AGORA)
        run = r.iniciar_execucao("academico", "h", "{}", "teste00")
        lx = r.registrar_termo_temporario("Policiamento Preditivo", run, AGORA)
        assert r.criar_termo("A", "policiamento preditivo", "ana", AGORA) == "LA2"
        assert lx not in r.termos_temporarios() and r.textos_dos_temporarios()[lx] == "Policiamento Preditivo"
        assert r.registrar_termo_temporario("POLICIAMENTO PREDITIVO", run, AGORA) == "LA2"
        with pool.connection() as c:
            hist = c.execute("SELECT alvo, codigo, acao, texto_antes, texto_depois, usuario, em FROM historico_termos "
                             "WHERE codigo = 'LA2'").fetchall()
        assert [tuple(h) for h in hist] == [("termo", "LA2", "criar", lx, "policiamento preditivo", "ana", AGORA)]
    finally:
        pool.close()
