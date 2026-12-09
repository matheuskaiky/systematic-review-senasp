"""Análises sem códigos internos: as categorias dos casos da auditoria saem com o rótulo do painel, não com o nome do banco."""
import pytest

from painel import analises_blocos as b
from painel import rotulos_escopo


def _pares(por_categoria):
    bl = b.bloco_falsa_exclusao({
        "n_humanos": 500, "n_excluidos": 435, "n_excluidos_checados": 200, "n_falsas_exclusoes": 1, "n_artigos_com_veredito": 883,
        "cruzamento": {"excluido": {"incluir": 1, "excluir": 199, "pendente": 235},
                       "elegivel": {"incluir": 50, "excluir": 50, "pendente": 100}},
        "por_categoria_falsa": por_categoria})
    return dict(bl["pares"])


@pytest.mark.parametrize("por_categoria, esperado", [
    ({"FORA_DO_RECORTE_TEMPORAL": 1}, "fora do recorte temporal: 1"),
    ({"FORA_SEGURANCA_PUBLICA": 2, "RUIDO_WEB": 1}, "fora de segurança pública: 2, ruído web: 1"),
    ({"CATEGORIA_NOVA": 3}, "CATEGORIA_NOVA: 3"),                                   # sem rótulo cadastrado, aparece a chave
    ({"RUIDO_WEB": 1, "CATEGORIA_NOVA": 3}, "ruído web: 1, CATEGORIA_NOVA: 3"),     # a ordem dos casos não muda
    ({}, "nenhum"),
    (None, "nenhum"),
])
def test_categorias_dos_casos(por_categoria, esperado):
    assert _pares(por_categoria)["Categorias dos casos"] == esperado


def test_categorias_seguem_o_dicionario_do_painel(monkeypatch):
    """A regra mora em `rotulos_escopo.CATEGORIAS`: trocar o rótulo lá muda a tela."""
    monkeypatch.setitem(rotulos_escopo.CATEGORIAS, "RUIDO_WEB", "rótulo trocado")
    assert _pares({"RUIDO_WEB": 1})["Categorias dos casos"] == "rótulo trocado: 1"
