"""Embeddings na configuração e na composição: provedor `gemini_embeddings` com modelo, dimensão e preço próprios,
a mesma chave da Gemini API, o gerador simulado com --simulado e uma única regra de dimensão válida para o adaptador
real e o simulado. Nenhum teste abre conexão."""
import pytest

import composicao
from adaptadores import REGISTROS, simulados
from adaptadores import embeddings_gemini as EG
from adaptadores.embeddings_gemini import EmbeddingsGemini
from config import settings as S
from dominio import embeddings as DE


def test_configuracao():
    assert S.PROVEDORES["embeddings"] == "gemini_embeddings"
    assert S.OPCOES["gemini_embeddings"] == {"modelo": "gemini-embedding-2", "dimensao": 768,
                                             "preco_entrada_por_m": 0.2}
    assert S.SEGREDOS["gemini_embeddings"] == "GEMINI_API_KEY"
    assert REGISTROS["embeddings"] == {"gemini_embeddings": EmbeddingsGemini}
    assert simulados.POR_PORTA["embeddings"] is simulados.EmbeddingsSimulado


def test_configuracao_entra_no_retrato_da_execucao():
    assert '"gemini_embeddings": {"dimensao": 768, "modelo": "gemini-embedding-2", "preco_entrada_por_m": 0.2}' \
        in S.snapshot_config()["json"]


def test_composicao_real(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-g-123")
    e = composicao.Fabrica().embeddings
    assert type(e) is EmbeddingsGemini
    assert (e.modelo, e.dimensao, e._preco, e._chave) == ("gemini-embedding-2", 768, 0.2, "chave-g-123")
    f = composicao.Fabrica()
    assert f.embeddings is f.embeddings


@pytest.mark.parametrize("valor", [None, ""])
def test_composicao_sem_chave(monkeypatch, valor):
    if valor is None:
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    else:
        monkeypatch.setenv("GEMINI_API_KEY", valor)
    with pytest.raises(SystemExit) as e:
        composicao.Fabrica().embeddings
    assert str(e.value) == "Set GEMINI_API_KEY in .env to use 'gemini_embeddings'"


def test_composicao_simulada_sem_chave(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    e = composicao.Fabrica(simulado=True).embeddings
    assert type(e) is simulados.EmbeddingsSimulado and e.dimensao == 768


def test_chave_entra_nos_segredos_mascarados(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-g-456")
    assert "chave-g-456" in composicao.Fabrica().segredos


# ---------------------------------------------------------------- uma regra de dimensão para os dois geradores
@pytest.mark.parametrize("d, valida", [(1, True), (768, True), (3072, True), (0, False), (-1, False), (1.5, False),
                                       (768.0, False), ("768", False), (True, False), (False, False), (None, False),
                                       ([768], False), (10 ** 30, True)])
def test_conferir_dimensao(d, valida):
    if valida:
        assert DE.conferir_dimensao(d) == d
    else:
        with pytest.raises(ValueError) as e:
            DE.conferir_dimensao(d)
        assert str(e.value) == f"dimensão inválida: {d!r} (use um inteiro positivo)"


@pytest.mark.parametrize("d", [0, -5, "768", True, None])
def test_adaptador_real_recusa_dimensao_invalida(d):
    with pytest.raises(ValueError) as e:
        EmbeddingsGemini("chave", dimensao=d)
    assert str(e.value) == f"dimensão inválida: {d!r} (use um inteiro positivo)"


@pytest.mark.parametrize("classe", [lambda d: EmbeddingsGemini("chave", dimensao=d),
                                    lambda d: simulados.EmbeddingsSimulado(dimensao=d)])
def test_os_dois_geradores_usam_a_regra_do_dominio(monkeypatch, classe):
    vistos = []

    def regra(d):
        vistos.append(d)
        return 7
    monkeypatch.setattr(DE, "conferir_dimensao", regra)
    g = classe(768)
    assert vistos == [768] and g.dimensao == 7


def test_dimensao_invalida_na_configuracao_para_a_composicao(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-g-123")
    monkeypatch.setitem(S.OPCOES["gemini_embeddings"], "dimensao", 0)
    with pytest.raises(ValueError) as e:
        composicao.Fabrica().embeddings
    assert str(e.value) == "dimensão inválida: 0 (use um inteiro positivo)"
