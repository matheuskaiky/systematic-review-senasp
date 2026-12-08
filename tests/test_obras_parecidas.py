"""Obras parecidas (busca semântica, D200): semelhança de cosseno em Python sobre os vetores gravados, sem chamada paga. O domínio
lê e confere o vetor gravado, calcula o cosseno e escolhe os k vizinhos; a leitura do painel no SQLite junta tudo em até três
consultas e devolve título e semelhança."""
import math
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from adaptadores import repositorio_sqlite as RS  # noqa: E402
from adaptadores.leitura_sqlite import LeituraPainelSQLite  # noqa: E402
from adaptadores.repositorio_sqlite import RepositorioSQLite  # noqa: E402
from dominio import embeddings as E  # noqa: E402

MOD = "gemini-embedding-2"
AGORA = "2026-12-04T00:00:00"


def _sha(n):
    return f"{n:064x}"


# ======================= domínio: cosseno =======================

@pytest.mark.parametrize("a, b, esperado", [
    ((1.0, 0.0), (1.0, 0.0), 1.0),
    ((1.0, 0.0), (0.0, 1.0), 0.0),
    ((1.0, 0.0), (-1.0, 0.0), -1.0),
    ((3.0, 4.0), (6.0, 8.0), 1.0),
    ((1.0, 2.0, 3.0), (4.0, 5.0, 6.0), 32 / (math.sqrt(14) * math.sqrt(77))),
])
def test_cosseno(a, b, esperado):
    assert E.similaridade_cosseno(a, b) == pytest.approx(esperado, abs=1e-12)


@pytest.mark.parametrize("a, b", [((0.0, 0.0), (1.0, 0.0)), ((1.0, 0.0), (0.0, 0.0)), ((1.0, 0.0), (1.0, 0.0, 0.0)), ((), ())])
def test_cosseno_sem_valor(a, b):
    assert E.similaridade_cosseno(a, b) is None

@pytest.mark.parametrize("a, b, esperado", [
    ((1e308, 1e308), (1e308, 1e308), 1.0),          # sem estouro: o cosseno não depende da escala
    ((1e308, 0.0), (0.0, 1e308), 0.0),
    ((-1e308, 1e308), (1e308, -1e308), -1.0),
    ((1e-300, 0.0), (1.0, 0.0), 1.0),               # sem perder o vetor pequeno: norma nunca vira zero
    ((5e-324, 5e-324), (1.0, 1.0), 1.0),
    ((1e308, 1e-308), (1.0, 0.0), 1.0),
])
def test_cosseno_em_magnitudes_extremas(a, b, esperado):
    r = E.similaridade_cosseno(a, b)
    assert r is not None and math.isfinite(r) and -1.0 <= r <= 1.0 and r == pytest.approx(esperado, abs=1e-12)


def test_cosseno_fica_entre_menos_um_e_um():
    v = (0.1, 0.2, 0.3)
    assert E.similaridade_cosseno(v, v) <= 1.0 and E.similaridade_cosseno(v, tuple(-x for x in v)) >= -1.0


# ======================= domínio: vetor =======================

@pytest.mark.parametrize("seq, dimensao, esperado", [([1, 2.5, -3], 3, [1.0, 2.5, -3.0]), ((0, 0), 2, [0.0, 0.0])])
def test_floats_do_vetor(seq, dimensao, esperado):
    assert E.floats_do_vetor(seq, dimensao, "msg") == esperado


@pytest.mark.parametrize("seq, dimensao", [
    ([1, 2], 3), ([1, 2, 3, 4], 3), ([True, 1, 2], 3), (["1", 2, 3], 3), ([None, 2, 3], 3), ([float("nan"), 2, 3], 3),
    ([float("inf"), 2, 3], 3), ([10 ** 400, 2, 3], 3), ([[1], 2, 3], 3), ([], 1),
])
def test_floats_do_vetor_recusa(seq, dimensao):
    with pytest.raises(ValueError, match="^msg$"):
        E.floats_do_vetor(seq, dimensao, "msg")


def test_vetor_gravado_valido():
    assert E.vetor_gravado("[1,-0.25,1e-07]", 3) == (1.0, -0.25, 1e-07)


@pytest.mark.parametrize("texto", [
    "[1,2]", "[1,2,3,4]", "{}", "1", '"[1,2,3]"', "[1,2,NaN]", "[1,2,Infinity]", "[1,2,-Infinity]", "[1,2,", "", " ",
    "[[1],2,3]", "[true,2,3]", "[null,2,3]", "[" * 100000 + "]" * 100000, None, b"[1,2,3]", 123, ["1", "2", "3"],
])
def test_vetor_gravado_invalido(texto):
    with pytest.raises(ValueError, match="^vetor gravado inválido$"):
        E.vetor_gravado(texto, 3)

def test_vetor_gravado_longo_demais_recusado_antes_de_ler(monkeypatch):
    lidos = []
    original = E.json.loads
    monkeypatch.setattr(E.json, "loads", lambda *a, **k: lidos.append(1) or original(*a, **k))
    with pytest.raises(ValueError, match="^vetor gravado inválido$"):
        E.vetor_gravado("[" + "0," * 1_000_000 + "0]", 3)
    with pytest.raises(ValueError, match="^vetor gravado inválido$"):
        E.vetor_gravado("[1,2,3]" + " " * (32 * 3 + 2 - 6), 3)        # 32 × dimensão + 3 caracteres
    assert lidos == []


def test_vetor_gravado_no_limite_de_tamanho():
    maior = "[" + ",".join(["-2.2250738585072014e-308"] * 3) + "]"          # a maior forma que o repositório grava
    assert E.vetor_gravado(maior, 3) == (-2.2250738585072014e-308,) * 3
    assert E.vetor_gravado("[1,2,3]" + " " * (32 * 3 + 2 - 7), 3) == (1.0, 2.0, 3.0)  # exatamente 32 × dimensão + 2



# ======================= domínio: vizinhos =======================

def test_vizinhos_em_ordem_de_semelhanca_e_empate_pelo_menor_id():
    alvo = (1.0, 0.0)
    candidatos = [(9, (1.0, 1.0)), (4, (1.0, 0.0)), (7, (2.0, 2.0)), (5, (0.0, 1.0)), (3, (-1.0, 0.0)), (1, (1.0, 0.0))]
    r = E.vizinhos(1, alvo, candidatos, 4)
    assert [i for i, _ in r] == [4, 7, 9, 5]                     # o próprio alvo (1) fica fora; 7 e 9 empatam: menor id primeiro
    assert r[0][1] == pytest.approx(1.0) and r[1][1] == pytest.approx(r[2][1]) and r[3][1] == pytest.approx(0.0)


def test_vizinhos_pula_vetor_sem_cosseno_e_aceita_gerador():
    r = E.vizinhos(1, (1.0, 0.0), ((i, v) for i, v in [(2, (0.0, 0.0)), (3, (1.0, 0.0, 0.0)), (4, (1.0, 0.5))]), 10)
    assert [i for i, _ in r] == [4]


def test_vizinhos_alvo_zero_nao_tem_vizinhos():
    assert E.vizinhos(1, (0.0, 0.0), [(2, (1.0, 0.0))], 5) == []


@pytest.mark.parametrize("k", [0, -1, True, 3.0, "3"])   # None = todos; acima de 50 vale
def test_vizinhos_k_invalido(k):
    with pytest.raises(ValueError, match="^k inválido$"):
        E.vizinhos(1, (1.0, 0.0), [(2, (1.0, 0.0))], k)


@pytest.mark.parametrize("k", [1, 50])
def test_vizinhos_k_nos_limites(k):
    candidatos = [(i, (1.0, i / 100)) for i in range(2, 80)]
    assert len(E.vizinhos(1, (1.0, 0.0), candidatos, k)) == k

class _Contado:
    """Iterável que conta quantas vezes é percorrido e quantos itens entrega."""
    def __init__(self, itens):
        self.itens, self.passagens, self.entregues = list(itens), 0, 0

    def __iter__(self):
        self.passagens += 1
        for x in self.itens:
            self.entregues += 1
            yield x


@pytest.mark.parametrize("k", [0, -1, True, 3.0, "3"])
def test_vizinhos_k_invalido_antes_de_ler_os_candidatos(k):
    c = _Contado([(2, (1.0, 0.0))])
    with pytest.raises(ValueError, match="^k inválido$"):
        E.vizinhos(1, (1.0, 0.0), c, k)
    assert c.passagens == 0 and c.entregues == 0


def test_vizinhos_percorre_os_candidatos_uma_vez():
    c = _Contado([(2, (1.0, 0.0)), (3, (0.0, 1.0)), (4, (1.0, 1.0))])
    assert [i for i, _ in E.vizinhos(1, (1.0, 0.0), c, 2)] == [2, 4]
    assert c.passagens == 1 and c.entregues == 3



# ======================= repositório reaproveita o domínio =======================

@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "b.db")
    for i in range(1, 8):
        r._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}", link=None)
    r.conn.commit()
    yield r
    r.conn.close()


def test_repositorio_le_o_vetor_pelo_dominio(repo, monkeypatch):
    repo.salvar_embedding(1, MOD, 3, _sha(1), [1, 2, 3], None, AGORA)
    monkeypatch.setattr(E, "vetor_gravado", lambda texto, dimensao: ("trocado",))
    assert repo.embedding_do_artigo(1, MOD, 3, _sha(1)) == ("trocado",)


def test_repositorio_confere_o_vetor_pelo_dominio(repo, monkeypatch):
    chamadas = []
    monkeypatch.setattr(E, "floats_do_vetor", lambda seq, d, msg: chamadas.append((list(seq), d, msg)) or [9.0, 9.0, 9.0])
    repo.salvar_embedding(1, MOD, 3, _sha(1), [1, 2, 3], None, AGORA)
    assert chamadas == [([1, 2, 3], 3, "vetor inválido")]
    assert not hasattr(RepositorioSQLite, "_floats_embedding") and not hasattr(RS, "_floats_embedding")


def test_repositorio_mantem_as_mensagens(repo):
    with pytest.raises(ValueError, match="^vetor inválido$"):
        repo.salvar_embedding(1, MOD, 3, _sha(1), [1, 2], None, AGORA)
    repo.conn.execute("INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) VALUES (2, ?, 3, ?, '[1,2]', ?)",
                      (MOD, _sha(2), AGORA))
    repo.conn.commit()
    with pytest.raises(ValueError, match="^vetor gravado inválido$"):
        repo.embedding_do_artigo(2, MOD, 3, _sha(2))


# ======================= leitura do painel (SQLite) =======================

def _gravar(repo, artigo_id, vetor, sha=None, modelo=MOD, dimensao=2):
    repo.salvar_embedding(artigo_id, modelo, dimensao, sha or _sha(artigo_id), vetor, None, AGORA)


def _bruto(repo, artigo_id, vetor_texto, sha, modelo=MOD, dimensao=2):
    repo.conn.execute("INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) VALUES (?, ?, ?, ?, ?, ?)",
                      (artigo_id, modelo, dimensao, sha, vetor_texto, AGORA))
    repo.conn.commit()


@pytest.fixture
def base(repo, tmp_path):
    _gravar(repo, 1, [1.0, 0.0])
    _gravar(repo, 2, [1.0, 0.1])
    _gravar(repo, 3, [0.0, 1.0])
    _gravar(repo, 4, [-1.0, 0.0])
    _gravar(repo, 5, [1.0, 0.1], sha=_sha(50))
    return repo, LeituraPainelSQLite(tmp_path / "b.db")


def test_obras_parecidas(base):
    _, leitura = base
    r = leitura.obras_parecidas(1, MOD, 2, 3)
    assert [x["artigo_id"] for x in r] == [2, 5, 3]
    assert [x["titulo"] for x in r] == ["Artigo 2", "Artigo 5", "Artigo 3"]
    assert set(r[0]) == {"artigo_id", "titulo", "similaridade"}
    assert r[0]["similaridade"] == pytest.approx(1 / math.sqrt(1.01)) and r[2]["similaridade"] == pytest.approx(0.0)


@pytest.mark.parametrize("artigo_id", [6, 999, 0, -1, True, "1", None, 2 ** 63])
def test_sem_vetor_do_alvo_devolve_none(base, artigo_id):
    _, leitura = base
    assert leitura.obras_parecidas(artigo_id, MOD, 2, 3) is None


def test_outro_modelo_e_outra_dimensao_ficam_fora(base):
    repo, leitura = base
    _gravar(repo, 6, [1.0, 0.0], modelo="outro-modelo")
    _gravar(repo, 7, [1.0, 0.0, 0.0], dimensao=3)
    assert [x["artigo_id"] for x in leitura.obras_parecidas(1, MOD, 2, 10)] == [2, 5, 3, 4]
    assert leitura.obras_parecidas(6, MOD, 2, 10) is None


def test_vale_o_vetor_mais_recente_de_cada_artigo(base):
    repo, leitura = base
    _gravar(repo, 3, [1.0, 0.0], sha=_sha(300))                 # texto novo do artigo 3 (antes [0, 1])
    _gravar(repo, 1, [0.0, 1.0], sha=_sha(100))                 # texto novo do alvo (antes [1, 0])
    r = leitura.obras_parecidas(1, MOD, 2, 10)
    assert [x["artigo_id"] for x in r] == [2, 5, 3, 4]
    sims = {x["artigo_id"]: x["similaridade"] for x in r}
    assert sims[3] == pytest.approx(0.0) and sims[4] == pytest.approx(0.0) and sims[2] == pytest.approx(0.1 / math.sqrt(1.01))


def test_vetor_gravado_invalido_de_um_vizinho_fica_fora(base):
    repo, leitura = base
    _bruto(repo, 6, "[1,NaN]", _sha(60))
    _bruto(repo, 7, b"\x00\x01", _sha(70))
    assert [x["artigo_id"] for x in leitura.obras_parecidas(1, MOD, 2, 10)] == [2, 5, 3, 4]


def test_vetor_gravado_invalido_do_alvo_devolve_none(base):
    repo, leitura = base
    _bruto(repo, 6, "[1,2,3]", _sha(60))
    assert leitura.obras_parecidas(6, MOD, 2, 10) is None


def test_mais_recente_e_o_maior_embedding_id_mesmo_com_data_anterior(base):
    repo, leitura = base
    repo.conn.execute("INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) VALUES (3, ?, 2, ?, '[1,0]', '2000-01-01T00:00:00')",
                      (MOD, _sha(301)))
    repo.conn.commit()
    sims = {x["artigo_id"]: x["similaridade"] for x in leitura.obras_parecidas(1, MOD, 2, 10)}
    assert sims[3] == pytest.approx(1.0)                         # a linha nova vale, embora a data dela seja mais antiga


def test_mais_recente_por_modelo_e_dimensao(base):
    repo, leitura = base
    _gravar(repo, 3, [9.0, 9.0], sha=_sha(302), modelo="outro-modelo")      # mais nova, mas de outro modelo
    _gravar(repo, 3, [9.0, 9.0, 9.0], sha=_sha(303), dimensao=3)            # mais nova, mas de outra dimensão
    _gravar(repo, 1, [0.0, 1.0], sha=_sha(101), modelo="outro-modelo")      # o alvo também
    sims = {x["artigo_id"]: x["similaridade"] for x in leitura.obras_parecidas(1, MOD, 2, 10)}
    assert sims[3] == pytest.approx(0.0) and sims[2] == pytest.approx(1 / math.sqrt(1.01))


def test_ultimo_vetor_invalido_nao_volta_ao_anterior(base):
    repo, leitura = base
    _bruto(repo, 2, "[1,NaN]", _sha(201))                         # o 2 tinha um vetor válido antes: sai, sem voltar a ele
    _bruto(repo, 1, "[1,NaN]", _sha(102))
    assert leitura.obras_parecidas(1, MOD, 2, 10) is None           # o alvo também não volta ao vetor anterior
    assert [x["artigo_id"] for x in leitura.obras_parecidas(5, MOD, 2, 10)] == [3, 4]


def test_alvo_zero_devolve_lista_vazia(base):
    repo, leitura = base
    _gravar(repo, 6, [0.0, 0.0])
    assert leitura.obras_parecidas(6, MOD, 2, 10) == []


def _espiar(monkeypatch):
    contagem = []
    original = LeituraPainelSQLite._consulta
    monkeypatch.setattr(LeituraPainelSQLite, "_consulta", lambda self, sql, args=(): contagem.append(sql) or original(self, sql, args))
    return contagem


@pytest.mark.parametrize("artigo_id, modelo, dimensao", [
    (1, "", 2), (1, " x", 2), (1, None, 2), (1, ["m"], 2), (1, {"m": 1}, 2), (1, MOD, 0), (1, MOD, True), (1, MOD, "2"),
    (1, MOD, 8193), (1, MOD, [2]), (1, MOD, {"d": 2}), (1, MOD, 2.0), ([1], MOD, 2), ({"a": 1}, MOD, 2), (1.0, MOD, 2),
    (0, MOD, 2), (2 ** 63, MOD, 2), (True, MOD, 2), ("1", MOD, 2), (None, MOD, 2),
])
def test_chave_invalida_devolve_none_sem_consulta(base, monkeypatch, artigo_id, modelo, dimensao):
    _, leitura = base
    contagem = _espiar(monkeypatch)
    assert leitura.obras_parecidas(artigo_id, modelo, dimensao, 3) is None and contagem == []


def test_maior_id_valido_consulta_e_nao_acha(base, monkeypatch):
    _, leitura = base
    contagem = _espiar(monkeypatch)
    assert leitura.obras_parecidas(2 ** 63 - 1, MOD, 2, 3) is None and len(contagem) == 1


@pytest.mark.parametrize("dimensao", [1, 8192])
def test_dimensao_nos_limites(repo, tmp_path, dimensao):
    _gravar(repo, 1, [1.0] * dimensao, dimensao=dimensao)
    _gravar(repo, 2, [2.0] * dimensao, dimensao=dimensao)
    r = LeituraPainelSQLite(tmp_path / "b.db").obras_parecidas(1, MOD, dimensao, 5)
    assert [x["artigo_id"] for x in r] == [2] and r[0]["similaridade"] == pytest.approx(1.0)


@pytest.mark.parametrize("artigo_id, modelo, dimensao", [(1, MOD, 2), (999, MOD, 2), ([1], MOD, 2), (1, None, 2), (1, MOD, "2")])
@pytest.mark.parametrize("k", [0, True, "3", 3.0])
def test_k_invalido_vem_antes_de_tudo(base, monkeypatch, artigo_id, modelo, dimensao, k):
    _, leitura = base
    contagem = _espiar(monkeypatch)
    with pytest.raises(ValueError, match="^k inválido$"):
        leitura.obras_parecidas(artigo_id, modelo, dimensao, k)
    assert contagem == []


def test_no_maximo_tres_consultas(base, monkeypatch):
    _, leitura = base
    contagem = []
    original = LeituraPainelSQLite._consulta
    monkeypatch.setattr(LeituraPainelSQLite, "_consulta", lambda self, sql, args=(): contagem.append(sql) or original(self, sql, args))
    leitura.obras_parecidas(1, MOD, 2, 3)
    assert len(contagem) <= 3
    contagem.clear()
    assert leitura.obras_parecidas(6, MOD, 2, 3) is None and len(contagem) == 1


def test_usa_os_vizinhos_do_dominio(base, monkeypatch):
    _, leitura = base
    monkeypatch.setattr(E, "vizinhos", lambda alvo_id, alvo, candidatos, k, centro=None: [(4, 0.5)])
    assert leitura.obras_parecidas(1, MOD, 2, 3) == [{"artigo_id": 4, "titulo": "Artigo 4", "similaridade": 0.5}]


def test_banco_fica_intacto(base, tmp_path):
    repo, leitura = base
    antes = repo.conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]
    leitura.obras_parecidas(1, MOD, 2, 3)
    assert repo.conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0] == antes


@pytest.mark.parametrize("modelo, valido", [
    (MOD, True), ("a", True), ("x" * 200, True), ("", False), (" x", False), ("x ", False), ("x\x00y", False), ("x" * 201, False),
    ("\ud800", False), (None, False), (3, False), (b"m", False),
])
def test_modelo_valido_no_dominio(modelo, valido):
    assert E.modelo_embedding_valido(modelo) is valido


def test_repositorio_e_leitura_usam_o_modelo_do_dominio(base, monkeypatch):
    repo, leitura = base
    monkeypatch.setattr(E, "modelo_embedding_valido", lambda modelo: False)
    assert leitura.obras_parecidas(1, MOD, 2, 3) is None
    assert repo.embedding_do_artigo(1, MOD, 2, _sha(1)) is None
    with pytest.raises(ValueError, match="^modelo inválido$"):
        repo.salvar_embedding(6, MOD, 2, _sha(6), [1.0, 0.0], None, AGORA)
    assert not hasattr(RepositorioSQLite, "_modelo_embedding_valido")


def test_vizinhos_sem_teto():
    candidatos = [(i, (1.0, i / 100)) for i in range(2, 80)]
    assert len(E.vizinhos(1, (1.0, 0.0), candidatos, None)) == 78 and len(E.vizinhos(1, (1.0, 0.0), candidatos, 60)) == 60


def test_obras_parecidas_sem_teto(base):
    _, leitura = base
    assert [x["artigo_id"] for x in leitura.obras_parecidas(1, MOD, 2, None)] == \
           [x["artigo_id"] for x in leitura.obras_parecidas(1, MOD, 2, 50)]
