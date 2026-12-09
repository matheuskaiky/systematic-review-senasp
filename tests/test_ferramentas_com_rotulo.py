"""Análises: a ferramenta aparece pelo nome do painel (`rotulos.rotulo_ferramenta`), não pelo identificador gravado no banco."""
import json

import pytest

from dominio import analises_ferramentas as AF, analises_vies as AV
from painel import analises_blocos as b, analises_blocos_ferramentas as bf, analises_blocos_vies as bv, rotulos
import re

from test_analises_vies import LEITURA, _itens, _t, _web

SCHOLAR = "Google Scholar, pela SerpApi"
PERPLEXITY = "API de busca na web do Perplexity"
GEMINI = "modelo de linguagem Gemini (m)"
IDS = ("serpapi_scholar", "perplexity_search", "gemini:m")


def _tudo(bloco):
    return json.dumps(bloco, default=str, ensure_ascii=False)


def _lista():
    return _itens([_web(1)], [], {("referencia", 1): _t()})


def _com_provedor_desconhecido():
    """O mesmo relatório, com o provedor da busca de literatura trocado por um sem rótulo cadastrado."""
    return {**LEITURA, "chamadas": [dict(c, provedor="demo_busca") if c["provedor"] == "perplexity_search" else c
                                    for c in LEITURA["chamadas"]]}


def test_busca_titulo_tabela_e_grafico():
    bl = bf.bloco_ferramentas_busca(AF.linhas(LEITURA))
    assert bl["titulo"] == f"A busca acadêmica ({SCHOLAR}) trouxe mais itens únicos: 30 em 2 chamadas"
    primeira = [l[0] for l in bl["tabela"]["linhas"]]
    assert f"busca acadêmica · {SCHOLAR}" in primeira and f"busca de literatura na web · {PERPLEXITY}" in primeira
    assert f"busca acadêmica · Google Scholar" in _tudo(bl["grafico"])                   # no gráfico, o nome curto
    assert not any(i in _tudo(bl) for i in IDS)


@pytest.mark.parametrize("custos", [True, False])
def test_chamadas_e_custos_por_etapa(custos):
    linhas = AF.linhas(LEITURA)
    for bl in (bf.bloco_custos(linhas, custos=custos),):
        t = _tudo(bl)
        assert f"triagem de escopo · {GEMINI}" in t, t[:200]
        assert not any(i in t for i in IDS)


def test_provedor_sem_rotulo_aparece_com_o_proprio_nome():
    bl = bf.bloco_ferramentas_busca(AF.linhas(_com_provedor_desconhecido()))
    assert "busca de literatura na web · demo_busca" in [l[0] for l in bl["tabela"]["linhas"]]


def test_vies_grafico_e_tabela():
    bl = bv.bloco_ferramentas_relevancia(AV.relevancia_por_ferramenta(AF.linhas(LEITURA), _lista()))
    t = _tudo(bl)
    assert SCHOLAR in [l[0] for l in bl["tabela"]["linhas"]] or PERPLEXITY in [l[0] for l in bl["tabela"]["linhas"]]
    assert not any(i in t for i in IDS)


def test_funil_usa_o_rotulo_nos_pares_e_no_grafico():
    d = {"tem_dados_humanos": True, "provedores": [
        {"provedor": "perplexity_search", "resultados": 100, "paginas_com_texto": 40, "classificacoes_relevantes": 12, "achados": 9,
         "confirmados": 3, "n_consultas": 20, "custo_usd": 0.4,
         "etapas": [{"chave": k, "rotulo": k, "n": n} for k, n in (("resultados", 100), ("urls_unicas", 70), ("paginas_com_texto", 40),
                                                                 ("classificacoes_relevantes", 12))]}]}
    com, sem = b.bloco_funil(d), b.bloco_funil(d, custos=False)
    assert com["pares"] == [(f"{PERPLEXITY}: consultas / custo", "20 / US$ 0,40")]
    assert sem["pares"] == [(f"{PERPLEXITY}: consultas", "20")]
    assert "Perplexity" in _tudo(com["grafico"]) and PERPLEXITY not in _tudo(com["grafico"]) and "perplexity_search" not in _tudo(com)


def test_a_regra_mora_em_rotulo_ferramenta(monkeypatch):
    """Trocar `rotulos.rotulo_ferramenta` muda todas as telas: nenhuma cópia da regra."""
    monkeypatch.setattr(rotulos, "rotulo_ferramenta", lambda p: f"<<{p}>>")
    linhas = AF.linhas(LEITURA)
    assert "<<serpapi_scholar>>" in _tudo(bf.bloco_ferramentas_busca(linhas))
    assert "<<gemini:m>>" in _tudo(bf.bloco_custos(linhas))
    assert "<<serpapi_scholar>>" in _tudo(bv.bloco_ferramentas_relevancia(AV.relevancia_por_ferramenta(linhas, _lista()))) \
        or "<<perplexity_search>>" in _tudo(bv.bloco_ferramentas_relevancia(AV.relevancia_por_ferramenta(linhas, _lista())))
    d = {"provedores": [{"provedor": "perplexity_search", "resultados": 1, "paginas_com_texto": 1, "classificacoes_relevantes": 1,
                         "achados": 1, "confirmados": 0, "n_consultas": 1, "custo_usd": 0.0,
                         "etapas": [{"chave": k, "rotulo": k, "n": 1} for k in ("resultados", "urls_unicas", "paginas_com_texto",
                                                                              "classificacoes_relevantes")]}]}
    assert "<<perplexity_search>>" in _tudo(b.bloco_funil(d))


# ---------------------------------------------------------------- nome curto nos rótulos de linha dos gráficos
@pytest.mark.parametrize("provedor, esperado", [
    ("serpapi_scholar", "Google Scholar"), ("perplexity_search", "Perplexity"), ("serpapi_google", "Google"),
    ("requests", "download direto"), ("gemini:m", "Gemini (m)"), ("gemini", "Gemini"),
    ("openai_compat:modelo-x", "API compatível OpenAI (modelo-x)"), ("demo_busca", "demo_busca"), ("outro:modelo", "outro:modelo"),
    ("", "—"), (None, "—"),
])
def test_rotulo_ferramenta_curto(provedor, esperado):
    assert rotulos.rotulo_ferramenta_curto(provedor) == esperado


def _rotulos_de_linha(grafico):
    return re.findall(r'<text class="an-rot"[^>]*>(.*?)</text>', str(grafico))


def test_o_grafico_mostra_o_rotulo_inteiro_nos_blocos_de_ferramentas():
    """O renderizador corta o rótulo da linha em 34 caracteres: com o nome curto, a linha cabe e não termina em reticências."""
    vies = bv.bloco_ferramentas_relevancia(AV.relevancia_por_ferramenta(AF.linhas(LEITURA), _lista()))
    linhas = _rotulos_de_linha(vies["grafico"])
    assert linhas and all("…" not in r for r in linhas) and any("Google Scholar" in r or "Perplexity" in r for r in linhas), linhas
    busca = _rotulos_de_linha(bf.bloco_ferramentas_busca(AF.linhas(LEITURA))["grafico"])
    assert "busca acadêmica · Google Scholar" in busca, busca
    assert not any(SCHOLAR in r or PERPLEXITY in r for r in linhas + busca)               # o nome completo fica nos títulos e nas tabelas


def test_o_nome_curto_segue_o_dicionario(monkeypatch):
    monkeypatch.setattr(rotulos, "rotulo_ferramenta_curto", lambda p: "curto-" + p[:4])
    linhas = AF.linhas(LEITURA)
    assert "busca acadêmica · curto-serp" in _rotulos_de_linha(bf.bloco_ferramentas_busca(linhas)["grafico"])
    assert any("curto-serp" in r or "curto-perp" in r
               for r in _rotulos_de_linha(bv.bloco_ferramentas_relevancia(AV.relevancia_por_ferramenta(linhas, _lista()))["grafico"]))
