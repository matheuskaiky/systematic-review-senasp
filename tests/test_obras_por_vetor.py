"""Leitura do painel: as obras mais próximas de um vetor dado (a frase de uma busca por sentido), pela mesma regra de
"Obras parecidas": cosseno decrescente, empate pelo número do artigo; cada obra entra pela maior semelhança entre os seus
campos (o vetor mais recente de cada campo)."""
import math

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from dominio import embeddings as E
from test_obras_parecidas import MOD, _gravar, _sha, base, repo  # noqa: F401


def test_mais_proximas_primeiro(base):  # noqa: F811
    _, leitura = base
    r = leitura.obras_por_vetor([1.0, 0.0], MOD, 2, 3)
    assert [x["artigo_id"] for x in r] == [1, 2, 5]                               # o artigo 1 é igual ao vetor: entra
    assert list(r[0]) == ["artigo_id", "titulo", "similaridade", "campo", "notas"] and r[0]["titulo"] == "Artigo 1"
    assert r[0]["campo"] == "ficha" and list(r[0]["notas"]) == ["ficha"]          # vetores antigos: campo ficha
    assert r[0]["similaridade"] == pytest.approx(1.0) and r[1]["similaridade"] == pytest.approx(1 / math.sqrt(1.01))


def test_todas_quando_k_passa_do_total(base):  # noqa: F811
    _, leitura = base
    assert [x["artigo_id"] for x in leitura.obras_por_vetor([0.0, 1.0], MOD, 2, 50)] == [3, 2, 5, 1, 4]


def test_regra_do_dominio_por_campo(base, monkeypatch):  # noqa: F811
    """A seleção usa `dominio.embeddings.vizinhos_por_campo` (a maior semelhança entre os campos de cada obra)."""
    _, leitura = base
    chamadas = []
    original = E.vizinhos_por_campo

    def espia(alvo, candidatos, k, centro=None):
        chamadas.append((tuple(alvo), k))
        return original(alvo, candidatos, k, centro=centro)
    monkeypatch.setattr(E, "vizinhos_por_campo", espia)
    leitura.obras_por_vetor([1.0, 0.0], MOD, 2, 3)
    assert chamadas == [((1.0, 0.0), 3)]


@pytest.mark.parametrize("vetor", [None, "1,0", [1.0], [1.0, 0.0, 0.0], [1.0, float("nan")], [1.0, float("inf")],
                                   [True, 0.0], ["1", 0.0], [], [0.0, 0.0]])
def test_vetor_invalido_ou_nulo_devolve_none(base, vetor):  # noqa: F811
    _, leitura = base
    assert leitura.obras_por_vetor(vetor, MOD, 2, 3) is None


@pytest.mark.parametrize("modelo, dimensao", [("", 2), (None, 2), (MOD, 0), (MOD, True), (MOD, "2"), (MOD, 9000)])
def test_modelo_ou_dimensao_invalidos_devolvem_none(base, modelo, dimensao):  # noqa: F811
    _, leitura = base
    assert leitura.obras_por_vetor([1.0, 0.0], modelo, dimensao, 3) is None


@pytest.mark.parametrize("k", [0, -1, True, 2.0, "3"])   # None = todas; acima de 50 vale
def test_k_invalido(base, k):  # noqa: F811
    _, leitura = base
    with pytest.raises(ValueError, match="^k inválido$"):
        leitura.obras_por_vetor([1.0, 0.0], MOD, 2, k)


def test_outro_modelo_fica_fora_e_vale_o_mais_recente(base):  # noqa: F811
    repo, leitura = base
    _gravar(repo, 6, [1.0, 0.0], modelo="outro-modelo")
    _gravar(repo, 3, [1.0, 0.0], sha=_sha(30))                                    # o vetor mais recente do artigo 3 (texto novo)
    assert [x["artigo_id"] for x in leitura.obras_por_vetor([1.0, 0.0], MOD, 2, 3)] == [1, 3, 2]


def test_banco_sem_vetores(tmp_path):
    import sqlite3
    vazio = tmp_path / "v.db"
    sqlite3.connect(vazio).close()
    assert LeituraPainelSQLite(vazio).obras_por_vetor([1.0, 0.0], MOD, 2, 3) == []


def test_obras_parecidas_nao_muda(base):  # noqa: F811
    _, leitura = base
    assert [x["artigo_id"] for x in leitura.obras_parecidas(1, MOD, 2, 3)] == [2, 5, 3]


def test_k_none_devolve_todas_e_acima_de_50_vale(base):  # noqa: F811
    _, leitura = base
    assert [x["artigo_id"] for x in leitura.obras_por_vetor([0.0, 1.0], MOD, 2, None)] == [3, 2, 5, 1, 4]
    assert len(leitura.obras_por_vetor([0.0, 1.0], MOD, 2, 51)) == 5
