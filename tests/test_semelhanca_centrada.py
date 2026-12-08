"""Semelhança com desconto do que todos os textos têm em comum (D227): o vetor médio dos textos indexados é subtraído da
frase e de cada texto antes do cosseno, para que uma frase sem relação fique perto de 0%; a página mostra a maior
semelhança e a mediana; e a frase buscada vai no endereço (`q=`) e volta à caixa de busca."""
import math
import re
import sqlite3
from urllib.parse import urlencode

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import busca_sentido as DB
from dominio import embeddings as E
from painel.rotas_extras import busca_literatura as BL
from test_busca_sentido_pagina import _montar, _postar, _runs
from test_painel import demo  # noqa: F401

MOD = "gemini-embedding-2"
AGORA = "2026-12-08T00:00:00+00:00"
B = (1.0, 1.0, 1.0, 1.0)                                              # a parte comum, grande


def _mais(*partes):
    return tuple(sum(x) for x in zip(*partes))


def _e(i, f=0.2):
    return tuple(f if j == i else 0.0 for j in range(4))


# ---------------------------------------------------------------- domínio
def test_centro_e_menos():
    assert E.centro([(1.0, 2.0), (3.0, 4.0)]) == (2.0, 3.0)
    assert E.centro(iter([(1.0, 2.0)])) == (1.0, 2.0)
    assert E.centro([]) is None
    assert E.menos((1.0, 2.0), (0.5, 0.5)) == (0.5, 1.5)


def test_vizinhos_com_centro_e_zero_vira_zero():
    cands = [(1, {"titulo": _mais(B, _e(0))}), (2, {"titulo": B})]           # o 2 é igual ao centro: sobra zero
    r = E.vizinhos_por_campo(_mais(B, _e(0)), cands, None, centro=B)
    assert [(a, round(s, 9)) for a, s, _, _ in r] == [(1, 1.0), (2, 0.0)]    # zero conta como 0, não some
    sem = E.vizinhos_por_campo(_mais(B, _e(0)), cands, None)                  # sem centro: como antes
    assert sem[0][1] == pytest.approx(1.0) and sem[1][1] > 0.9
    assert E.vizinhos(9, _mais(B, _e(0)), [(1, _mais(B, _e(0))), (2, B)], None, centro=B) == [(1, pytest.approx(1.0)), (2, 0.0)]


# ---------------------------------------------------------------- leitura
def test_minimo_de_textos():
    assert E.MIN_TEXTOS_CENTRO == 20


DIRS = [_e(0), _e(1), _e(0, -0.2), _e(1, -0.2)]                         # cinco obras em cada direção: o centro é B


@pytest.fixture
def base(tmp_path):
    repo = RepositorioSQLite(tmp_path / "c.db")
    for i in range(1, 21):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}")
    repo.conn.commit()
    for i in range(1, 21):
        repo.salvar_embedding(i, MOD, 4, f"{i:064x}", list(_mais(B, DIRS[(i - 1) % 4])), None, AGORA, campo="titulo")
    repo.fechar()
    return LeituraPainelSQLite(tmp_path / "c.db")


def _por_valor(r):
    grupos = {}
    for x in r:
        grupos.setdefault(round(x["similaridade"], 9), []).append(x["artigo_id"])
    return grupos


def test_frase_sem_relacao_fica_perto_de_zero(base):
    r = base.obras_por_vetor(list(_mais(B, _e(2))), MOD, 4, None)            # só a parte comum e uma direção nova
    assert len(r) == 20 and all(abs(x["similaridade"]) < 1e-9 for x in r)
    assert E.similaridade_cosseno(_mais(B, _e(2)), _mais(B, _e(0))) > 0.95  # sem o desconto, pareceria 95%


def test_frase_relevante_se_destaca(base):
    r = base.obras_por_vetor(list(_mais(B, _e(0))), MOD, 4, None)
    assert _por_valor(r) == {1.0: [1, 5, 9, 13, 17], 0.0: [2, 4, 6, 8, 10, 12, 14, 16, 18, 20], -1.0: [3, 7, 11, 15, 19]}
    assert [x["artigo_id"] for x in r][:5] == [1, 5, 9, 13, 17]


def test_obras_parecidas_tambem_centra(base):
    r = base.obras_parecidas(1, MOD, 4, None)
    assert _por_valor(r) == {1.0: [5, 9, 13, 17], 0.0: [2, 4, 6, 8, 10, 12, 14, 16, 18, 20], -1.0: [3, 7, 11, 15, 19]}


def test_abaixo_do_minimo_sem_desconto(tmp_path):
    repo = RepositorioSQLite(tmp_path / "p.db")
    for i in range(1, 20):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}")
    repo.conn.commit()
    for i in range(1, 20):
        repo.salvar_embedding(i, MOD, 4, f"{i:064x}", list(_mais(B, DIRS[(i - 1) % 4])), None, AGORA, campo="titulo")
    repo.fechar()
    r = LeituraPainelSQLite(tmp_path / "p.db").obras_por_vetor(list(_mais(B, _e(2))), MOD, 4, None)
    assert all(x["similaridade"] > 0.9 for x in r)                          # 19 textos: o cosseno de sempre


def test_centro_pelo_dominio(base, monkeypatch):
    vistos = []
    original = E.centro
    monkeypatch.setattr(E, "centro", lambda vs: (lambda l: vistos.append(len(l)) or original(l))(list(vs)))
    base.obras_por_vetor(list(_mais(B, _e(0))), MOD, 4, None)
    base.obras_parecidas(1, MOD, 4, None)
    assert vistos == [20, 20]                                                # um vetor por texto indexado, os dois caminhos


# ---------------------------------------------------------------- página
@pytest.mark.parametrize("pcts, esperado", [
    ([90, 40, 30, 10], "A maior semelhança foi 90%; metade das obras tem até 30%."),
    ([90, 40, 30], "A maior semelhança foi 90%; metade das obras tem até 40%."),
    ([5], "A maior semelhança foi 5%."),
    ([53, 0, 0, 0], "A maior semelhança foi 53%; metade das obras tem até 0%."),
])
def test_texto_da_distribuicao(pcts, esperado):
    assert BL.texto_da_distribuicao(pcts) == esperado


def test_balao_explica_o_desconto():
    assert BL.LINHAS_SEMELHANCA_BUSCA[1] == ("Cada texto vira uma lista de números (um vetor). Antes de comparar, desconta-se o "
                                             "que todos os textos do banco têm em comum; a semelhança é o cosseno do ângulo "
                                             "entre o que sobra.")
    assert BL.LINHAS_SEMELHANCA_PARECIDAS[1] == BL.LINHAS_SEMELHANCA_BUSCA[1]


def _q(frase):
    return "/literatura/buscar?" + urlencode([("aba", "sentido"), ("q", frase)])


def test_frase_no_endereco_e_na_caixa(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path)
    r = _postar(cli, frase="  Viés   algorítmico ")
    assert r.status_code == 303 and r.headers["location"] == _q("Viés algorítmico")
    t = cli.get(r.headers["location"]).text
    assert '<input type="text" id="frase" name="frase" maxlength="300" required value="Viés algorítmico">' in t
    assert re.search(r'<p class="contagem" id="distribuicao-obras">A maior semelhança foi \d{1,3}%[^<]*</p>', t)
    f = t.split('<form class="lista-controles"', 1)[1].split("</form>", 1)[0]
    assert '<input type="hidden" name="aba" value="sentido">' in f and '<input type="hidden" name="q" value="Viés algorítmico">' in f
    assert 'name="c"' not in f
    assert _runs(copia) == 1
    cli.get(_q("viés ALGORÍTMICO"))                                          # mesma frase normalizada: do cache, sem pagar
    assert _runs(copia) == 1


def test_endereco_de_frase_nao_buscada_nao_paga(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path)
    t = cli.get(_q("frase nunca buscada"))
    assert t.status_code == 200 and "Esta frase ainda não foi buscada; clique em Buscar por sentido." in t.text
    assert 'value="frase nunca buscada"' in t.text and _runs(copia) == 0 and "tabela-busca-texto" not in t.text


@pytest.mark.parametrize("q", ["oi", "x" * 301, "a\nb"])
def test_frase_invalida_no_endereco(demo, tmp_path, q):  # noqa: F811
    cli, copia = _montar(demo, tmp_path)
    t = cli.get(_q(q))
    assert t.status_code == 400 and DB.T_FRASE in t.text and _runs(copia) == 0


def test_endereco_antigo_com_c_continua(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path)
    _postar(cli, frase="viés algorítmico")
    chave = DB.chave_consulta(DB.limpar_frase("viés algorítmico"), "simulado", "simulado", 8)
    t = cli.get(f"/literatura/buscar?aba=sentido&c={chave}")
    assert t.status_code == 200 and "tabela-busca-texto" in t.text and _runs(copia) == 1
