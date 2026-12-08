"""Busca por sentido com um vetor por campo (título; resumo ou trecho da busca): cada obra entra pela maior semelhança entre a
frase e os seus campos, a página diz qual campo correspondeu e mostra a semelhança em porcentagem (cosseno x 100, os
negativos como 0%), com uma legenda flutuante que explica o número. Os vetores antigos (título e resumo juntos, campo
`ficha`) só valem para a obra que ainda não tem vetor por campo."""
import math
import re
import sqlite3

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import embeddings as E
from painel.rotas_extras import busca_literatura as BL
from test_busca_sentido_pagina import _montar, _postar
from test_painel import demo  # noqa: F401

MOD = "gemini-embedding-2"
AGORA = "2026-12-08T00:00:00"
LINHAS_BUSCA = [
    "Mede o quanto o sentido da sua busca se aproxima do título e do resumo de cada obra.",
    "Cada texto vira uma lista de números (um vetor). Antes de comparar, desconta-se o que todos os textos do banco têm em "
    "comum; a semelhança é o cosseno do ângulo entre o que sobra.",
    "O cosseno vai de −1 a 1; aqui aparece de 0% a 100%, e os raros valores negativos aparecem como 0%.",
    "Quanto mais perto de 100%, mais próximo o sentido. Serve para comparar as obras desta lista; não é a chance de a obra "
    "ser relevante.",
    "O texto marcado em azul (o título ou o resumo) é o que ficou mais perto da busca.",
]
LINHAS_PARECIDAS = [
    "Mede o quanto o sentido desta obra se aproxima do de cada obra da lista.",
    LINHAS_BUSCA[1], LINHAS_BUSCA[2],
    LINHAS_BUSCA[3],
]


def _dica(linhas):
    corpo = "".join(f'<span class="dica-linha">{l}</span>' for l in linhas)
    return ('<p class="sub"><span class="dica" tabindex="0"><span class="dica-rotulo">O que é a semelhança?</span>'
            f'<span class="dica-balao" role="tooltip"><strong class="dica-titulo">Semelhança</strong>{corpo}</span></span></p>')


# ---------------------------------------------------------------- domínio: vizinhos por campo
def test_ordem_dos_campos():
    assert E.ORDEM_DOS_CAMPOS == ("resumo", "trecho", "titulo", "ficha")


def test_campos_iguais_aos_gravaveis():
    assert set(E.ORDEM_DOS_CAMPOS) == set(E.CAMPOS_DE_EMBEDDING) and len(E.ORDEM_DOS_CAMPOS) == 4


def test_trecho_so_conta_sem_resumo():
    r = E.vizinhos_por_campo((1.0, 0.0), [(1, {"trecho": (1.0, 0.0), "resumo": (0.0, 1.0), "titulo": (1.0, 1.0)}),
                                          (2, {"trecho": (1.0, 0.0), "titulo": (0.0, 1.0)})], 5)
    assert [(a, c, list(n)) for a, _, c, n in r] == [(2, "trecho", ["trecho", "titulo"]), (1, "titulo", ["resumo", "titulo"])]


def test_vizinhos_por_campo():
    candidatos = [
        (1, {"titulo": (1.0, 0.0), "resumo": (0.0, 1.0)}),
        (2, {"titulo": (0.0, 1.0), "resumo": (1.0, 0.1)}),
        (3, {"ficha": (1.0, 0.0)}),
        (4, {"ficha": (1.0, 0.0), "titulo": (0.0, 1.0)}),           # com um campo novo, o vetor antigo não conta
        (5, {}),
    ]
    r = E.vizinhos_por_campo((1.0, 0.0), candidatos, 10)
    assert [(a, c) for a, _, c, _ in r] == [(1, "titulo"), (3, "ficha"), (2, "resumo"), (4, "titulo")]
    assert r[0][1] == pytest.approx(1.0) and r[2][1] == pytest.approx(1 / math.sqrt(1.01)) and r[3][1] == pytest.approx(0.0)
    assert list(r[0][3]) == ["resumo", "titulo"] and r[0][3]["resumo"] == pytest.approx(0.0)
    assert list(r[1][3]) == ["ficha"] and list(r[3][3]) == ["titulo"]


@pytest.mark.parametrize("campos, esperado", [
    ({"titulo": (1.0, 0.0), "resumo": (1.0, 0.0)}, "resumo"),       # empate: vale a ordem dos campos
    ({"titulo": (2.0, 0.0), "trecho": (1.0, 0.0)}, "trecho"),
    ({"titulo": (1.0, 0.0), "resumo": (1.0, 0.0), "trecho": (1.0, 0.0)}, "resumo"),      # com resumo, o trecho não conta
    ({"titulo": (1.0, 0.0), "resumo": (0.0, 1.0)}, "titulo"),
])
def test_empate_entre_campos(campos, esperado):
    (_, _, campo, _), = E.vizinhos_por_campo((1.0, 0.0), [(7, campos)], 3)
    assert campo == esperado


def test_campo_sem_cosseno_fica_fora_e_obra_sem_nenhum_fica_fora():
    r = E.vizinhos_por_campo((1.0, 0.0), [(1, {"titulo": (0.0, 0.0), "resumo": (1.0, 0.0)}), (2, {"titulo": (0.0, 0.0)}),
                                          (3, {"titulo": (1.0,)})], 5)
    assert [(a, c, list(n)) for a, _, c, n in r] == [(1, "resumo", ["resumo"])]


def test_campo_desconhecido_e_ignorado():
    r = E.vizinhos_por_campo((1.0, 0.0), [(1, {"abstract": (1.0, 0.0)}), (2, {"Titulo": (1.0, 0.0), "titulo": (0.0, 1.0)})], 5)
    assert [(a, c, list(n)) for a, _, c, n in r] == [(2, "titulo", ["titulo"])]


def test_negativo_fica_negativo_no_dominio_e_desempate_pelo_menor_id():
    r = E.vizinhos_por_campo((1.0, 0.0), [(9, {"titulo": (-1.0, 0.0)}), (8, {"titulo": (1.0, 0.0)}), (3, {"resumo": (1.0, 0.0)})], 5)
    assert [(a, round(s, 6)) for a, s, _, _ in r] == [(3, 1.0), (8, 1.0), (9, -1.0)]


def test_alvo_zero_nao_tem_vizinhos():
    assert E.vizinhos_por_campo((0.0, 0.0), [(1, {"titulo": (1.0, 0.0)})], 3) == []


@pytest.mark.parametrize("k", [0, -1, True, 2.0, "3"])   # None = todas; acima de 50 vale
def test_k_invalido_antes_de_ler_os_candidatos(k):
    def nunca():
        raise AssertionError("leu os candidatos")
        yield
    with pytest.raises(ValueError, match="^k inválido$"):
        E.vizinhos_por_campo((1.0, 0.0), nunca(), k)


def test_k_corta_e_aceita_gerador():
    r = E.vizinhos_por_campo((1.0, 0.0), ((i, {"titulo": (1.0, float(i))}) for i in range(1, 6)), 2)
    assert [a for a, _, _, _ in r] == [1, 2]


# ---------------------------------------------------------------- leitura: obras por vetor
@pytest.fixture
def base(tmp_path):
    repo = RepositorioSQLite(tmp_path / "b.db")
    for i in range(1, 8):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}")
    repo.conn.commit()
    sha = iter(range(1, 1000))

    def gravar(aid, campo, vetor, modelo=MOD, dimensao=2):
        repo.salvar_embedding(aid, modelo, dimensao, f"{next(sha):064x}", vetor, None, AGORA, campo=campo)

    def bruto(aid, campo, texto):
        repo.conn.execute("INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em, campo) "
                          "VALUES (?, ?, 2, ?, ?, ?, ?)", (aid, MOD, f"{next(sha):064x}", texto, AGORA, campo))
        repo.conn.commit()
    gravar(1, "titulo", [1.0, 0.0])
    gravar(1, "resumo", [0.0, 1.0])
    gravar(2, "ficha", [1.0, 0.1])
    gravar(3, "ficha", [1.0, 0.0])
    gravar(3, "titulo", [0.0, 1.0])
    bruto(4, "titulo", "[1,NaN]")                                    # vetor corrompido: só esse campo fica fora
    gravar(4, "resumo", [1.0, 0.0])
    gravar(5, "titulo", [1.0, 0.0])
    gravar(5, "titulo", [0.0, 1.0])                                  # o mais recente do campo vale
    gravar(6, "titulo", [1.0, 0.0])
    bruto(6, "titulo", "[1,")                                        # o mais recente corrompido não volta ao anterior
    gravar(7, "titulo", [1.0, 0.0], modelo="outro-modelo")
    yield repo, LeituraPainelSQLite(tmp_path / "b.db")
    repo.fechar()


def test_obras_por_vetor_por_campo(base):
    _, leitura = base
    r = leitura.obras_por_vetor([1.0, 0.0], MOD, 2, 10)
    assert [(x["artigo_id"], x["campo"]) for x in r] == [(1, "titulo"), (4, "resumo"), (2, "ficha"), (3, "titulo"),
                                                         (5, "titulo")]
    assert list(r[0]) == ["artigo_id", "titulo", "similaridade", "campo", "notas"]
    assert r[0]["titulo"] == "Artigo 1" and r[0]["similaridade"] == pytest.approx(1.0)
    assert list(r[0]["notas"]) == ["resumo", "titulo"] and r[0]["notas"]["titulo"] == pytest.approx(1.0)
    assert list(r[1]["notas"]) == ["resumo"]
    assert r[2]["similaridade"] == pytest.approx(1 / math.sqrt(1.01))


def test_obras_por_vetor_usa_o_dominio(base, monkeypatch):
    _, leitura = base
    vistos = []
    monkeypatch.setattr(E, "vizinhos_por_campo",
                        lambda alvo, candidatos, k, centro=None: vistos.append((tuple(alvo), sorted(a for a, _ in candidatos), k))
                        or [(6, 0.25, "titulo", {"titulo": 0.25})])
    assert leitura.obras_por_vetor([1.0, 0.0], MOD, 2, 3) == [
        {"artigo_id": 6, "titulo": "Artigo 6", "similaridade": 0.25, "campo": "titulo", "notas": {"titulo": 0.25}}]
    assert vistos == [((1.0, 0.0), [1, 2, 3, 4, 5], 3)]              # o 6 não tem campo válido; o 7 é de outro modelo


def test_obras_por_vetor_em_duas_consultas(base, monkeypatch):
    _, leitura = base
    contagem = []
    original = LeituraPainelSQLite._consulta
    monkeypatch.setattr(LeituraPainelSQLite, "_consulta", lambda self, sql, args=(): contagem.append(sql) or original(self, sql, args))
    leitura.obras_por_vetor([1.0, 0.0], MOD, 2, 3)
    assert len(contagem) == 2


@pytest.mark.parametrize("campos, esperado", [
    ({"titulo": (1.0, 0.0), "resumo": (0.0, 1.0)}, (0.0, 1.0)),
    ({"titulo": (1.0, 0.0), "trecho": (0.0, 1.0)}, (0.0, 1.0)),
    ({"ficha": (0.0, 1.0), "titulo": (1.0, 0.0)}, (1.0, 0.0)),
    ({"ficha": (0.0, 1.0)}, (0.0, 1.0)),
    ({"abstract": (1.0, 0.0)}, None),
    ({}, None),
])
def test_vetor_representativo(campos, esperado):
    assert E.vetor_representativo(campos) == esperado


def test_obras_parecidas_pelo_vetor_representativo(tmp_path):
    repo = RepositorioSQLite(tmp_path / "p.db")
    try:
        for i in range(1, 7):
            repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}")
        repo.conn.commit()
        sha = iter(range(1, 1000))
        for aid, campo, v in ((1, "titulo", [1.0, 0.0]), (1, "resumo", [0.0, 1.0]), (2, "resumo", [0.0, 1.0]),
                              (3, "titulo", [1.0, 0.0]), (4, "ficha", [0.0, 1.0]), (5, "titulo", [0.0, 1.0]),
                              (5, "ficha", [1.0, 0.0]), (6, "trecho", [1.0, 1.0])):
            repo.salvar_embedding(aid, MOD, 2, f"{next(sha):064x}", v, None, AGORA, campo=campo)
    finally:
        repo.fechar()
    leitura = LeituraPainelSQLite(tmp_path / "p.db")
    r = leitura.obras_parecidas(1, MOD, 2, 10)                     # o 1 entra pelo resumo; cada vizinho pelo seu representativo
    assert [x["artigo_id"] for x in r] == [2, 4, 5, 6, 3]
    assert all(list(x) == ["artigo_id", "titulo", "similaridade"] for x in r)
    assert r[3]["similaridade"] == pytest.approx(1 / math.sqrt(2)) and r[4]["similaridade"] == pytest.approx(0.0)
    assert [x["artigo_id"] for x in leitura.obras_parecidas(3, MOD, 2, 10)] == [6, 1, 2, 4, 5]


def test_obras_parecidas_alvo_com_resumo_invalido_vai_ao_titulo(tmp_path):
    repo = RepositorioSQLite(tmp_path / "q.db")
    try:
        for i in range(1, 4):
            repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}")
        repo.conn.commit()
        repo.salvar_embedding(1, MOD, 2, f"{1:064x}", [1.0, 0.0], None, AGORA, campo="titulo")
        repo.conn.execute("INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em, campo) "
                          "VALUES (1, ?, 2, ?, '[1,NaN]', ?, 'resumo')", (MOD, f"{2:064x}", AGORA))
        repo.conn.commit()
        repo.salvar_embedding(2, MOD, 2, f"{3:064x}", [0.0, 1.0], None, AGORA, campo="resumo")
        repo.salvar_embedding(3, MOD, 2, f"{4:064x}", [1.0, 0.0], None, AGORA, campo="resumo")
    finally:
        repo.fechar()
    r = LeituraPainelSQLite(tmp_path / "q.db").obras_parecidas(1, MOD, 2, 10)
    assert [(x["artigo_id"], round(x["similaridade"], 6)) for x in r] == [(3, 1.0), (2, 0.0)]


@pytest.mark.postgres
def test_obras_por_vetor_igual_no_postgres(pg_url, tmp_path):
    from adaptadores import migrador_postgres as M
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    from adaptadores.postgres import conexao as CX, importador as I
    caminho = tmp_path / "vies.db"
    repo = RepositorioSQLite(caminho)
    for i in range(1, 6):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}", link=None)
    repo.conn.commit()
    sha = iter(range(1, 1000))
    for aid, campo, v in ((1, "titulo", [1.0, 0.0]), (1, "resumo", [0.0, 1.0]), (2, "ficha", [1.0, 0.1]),
                          (3, "ficha", [1.0, 0.0]), (3, "titulo", [0.0, 1.0]), (4, "trecho", [1.0, 0.5]),
                          (5, "titulo", [1.0, 0.0]), (5, "titulo", [0.0, 1.0])):
        repo.salvar_embedding(aid, MOD, 2, f"{next(sha):064x}", v, None, AGORA, campo=campo)
    repo.fechar()
    M.aplicar(pg_url)
    I.importar(caminho, pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        pg = LeituraPainelPostgres(pool, CX.chaves_do_banco(pool))
        lite = LeituraPainelSQLite(caminho)
        for vetor in ([1.0, 0.0], [0.0, 1.0], [1.0, 1.0]):
            esperado = lite.obras_por_vetor(vetor, MOD, 2, 10)
            obtido = pg.obras_por_vetor(vetor, MOD, 2, 10)
            assert [(x["artigo_id"], x["campo"], list(x["notas"])) for x in obtido] == \
                   [(x["artigo_id"], x["campo"], list(x["notas"])) for x in esperado]
            assert [x["similaridade"] for x in obtido] == pytest.approx([x["similaridade"] for x in esperado])
        assert [x["artigo_id"] for x in pg.obras_parecidas(1, MOD, 2, 10)] == \
               [x["artigo_id"] for x in lite.obras_parecidas(1, MOD, 2, 10)]
    finally:
        pool.close()


# ---------------------------------------------------------------- página: porcentagem e campo
@pytest.mark.parametrize("x, esperado", [
    (1.0, "100%"), (0.6, "60%"), (0.5, "50%"), (0.125, "12%"), (0.994, "99%"), (0.004, "0%"), (0.006, "1%"),
    (0.0, "0%"), (-0.0, "0%"), (-0.004, "0%"), (-0.3, "0%"), (-1.0, "0%"), (1.0000000002, "100%"),
    (1 / math.sqrt(1.01), "100%"), (1 / math.sqrt(1.04), "98%"),
])
def test_semelhanca_em_porcentagem(x, esperado):
    assert BL.semelhanca_em_pct(x) == esperado


def test_porcentagem_pelo_formatador_do_painel(monkeypatch):
    from painel import formatacao as fmt
    vistos = []
    monkeypatch.setattr(fmt, "pct", lambda parte, total: vistos.append((parte, total)) or "X")
    assert BL.semelhanca_em_pct(-0.5) == "X" and BL.semelhanca_em_pct(0.25) == "X"
    assert vistos == [(0.0, 1), (0.25, 1)]


@pytest.mark.parametrize("bruto, correspondeu, outras", [
    ({"campo": "titulo", "notas": {"resumo": 0.6, "titulo": 1.0}}, "Correspondeu ao título", "resumo: 60%"),
    ({"campo": "resumo", "notas": {"resumo": 0.6, "titulo": 0.0}}, "Correspondeu ao resumo", "título: 0%"),
    ({"campo": "trecho", "notas": {"trecho": 0.8, "titulo": -0.2}}, "Correspondeu ao trecho do resultado de busca", "título: 0%"),
    ({"campo": "titulo", "notas": {"titulo": 0.8}}, "Correspondeu ao título", None),
    ({"campo": "ficha", "notas": {"ficha": 0.8}}, "Correspondeu ao título e resumo (ou trecho) juntos", None),
    ({}, None, None),                                                # Obras parecidas: sem campo
])
def test_itens_com_o_campo(bruto, correspondeu, outras):
    (item,) = BL.itens_obras_parecidas([{"artigo_id": 3, "titulo": "Um título", "similaridade": 0.8, **bruto}])
    assert item == {"artigo_id": 3, "titulo": "Um título", "similaridade": "80%", "correspondeu": correspondeu, "outras": outras}


def _ortogonal(q, semente):
    r = [math.sin(semente * (i + 1)) for i in range(len(q))]
    p = sum(a * b for a, b in zip(r, q))
    u = [a - p * b for a, b in zip(r, q)]
    n = math.sqrt(sum(a * a for a in u))
    return [a / n for a in u]


def test_pagina_da_busca_diz_o_campo_e_mostra_porcentagem(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path, indexar=False)
    con = sqlite3.connect(copia)
    a, b, c, d = [x[0] for x in con.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 4")]
    with con:                                                     # o b tem resumo (o que correspondeu nele)
        con.execute("INSERT INTO artigo_metadados (artigo_id, fonte, doi, resumo, titulo_fonte, ano_fonte, criado_em) "
                    "VALUES (?, 'crossref', '10.1/b', 'Resumo do b.', 't', 2020, ?)", (b, AGORA))
    con.close()
    repo = RepositorioSQLite(copia)
    sha = iter(range(1, 1000))

    def gravar(aid, campo, v):
        repo.salvar_embedding(aid, "simulado", 8, f"{next(sha):064x}", v, None, AGORA, campo=campo)
    try:
        gravar(c, "ficha", [1.0] + [0.0] * 7)                     # um índice qualquer, para a busca chamar o provedor
        r = _postar(cli, frase="viés algorítmico")
        assert r.status_code == 303
        from dominio import busca_sentido as DB
        chave = DB.chave_consulta(DB.limpar_frase("viés algorítmico"), "simulado", "simulado", 8)
        q = repo.vetor_em_cache(chave, "simulado", "simulado", 8)
        n = math.sqrt(sum(x * x for x in q))
        q = [x / n for x in q]
        u = _ortogonal(q, 1.7)
        w60 = [0.6 * x + 0.8 * y for x, y in zip(q, u)]
        w80 = [0.8 * x + 0.6 * y for x, y in zip(q, u)]
        gravar(a, "titulo", q)
        gravar(a, "resumo", w60)
        gravar(b, "titulo", u)
        gravar(b, "resumo", w60)
        gravar(c, "ficha", [-x for x in q])                       # o mais recente do c: cosseno -1
        gravar(d, "trecho", w80)
    finally:
        repo.fechar()
    t = cli.get(r.headers["location"]).text
    linhas = re.findall(r'<tr>\s*<td class="quebra"><a href="/literatura/artigos/(\d+)">(<mark>)?.*?</td>\s*'
                        r'<td class="resumo-obra">(?:<p class="trecho">(<mark>)?.*?</p>)?</td>\s*<td>[^<]*</td>\s*'
                        r'<td class="num">[^<]*</td>\s*<td class="num">([0-9]{1,3}%)</td>\s*</tr>', t, re.S)
    assert [(int(i), bool(mt), bool(mr), s) for i, mt, mr, s in linhas] == [
        (a, True, False, "100%"),                                    # correspondeu o título
        (d, False, True, "80%"),                                     # correspondeu o trecho
        (b, False, True, "60%"),                                     # correspondeu o resumo
        (c, True, True, "0%"),                                       # vetor antigo: os dois
    ]
    assert "<h2>Obras mais próximas</h2>\n" + _dica(LINHAS_BUSCA) in t


def test_busca_sem_resultado_nao_mostra_a_legenda(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, _ = _montar(demo, tmp_path)
    r = _postar(cli, frase="viés algorítmico")
    monkeypatch.setattr(LeituraPainelSQLite, "obras_por_vetor", lambda self, *a: [])
    t = cli.get(r.headers["location"]).text
    assert "O que é a semelhança?" not in t and '<p class="vazio">Nenhuma obra próxima encontrada.</p>' in t
