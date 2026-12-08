"""Legenda dos códigos dos gráficos: o mapa "Termos em comum" (página Literatura e aba Literatura de Análises) e os gráficos
do Observatório por combinação de conjuntos ("Só A", "A + C") trazem, logo abaixo do gráfico, a lista fixa do que cada código
significa; as células do mapa de calor dizem os dois termos ao passar o mouse."""
import re

import pytest
from fastapi.testclient import TestClient

import painel.literatura_secoes as LS
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from painel import observatorio_blocos as OB
from painel.analises_blocos import _bloco
from painel.graficos import mapa_de_calor
from test_observatorio_obras import _cli, sintetico  # noqa: F401
from test_painel import _app, demo  # noqa: F401
from test_validacao_vies import banco  # noqa: F401

ABRE_LIT = '<ul class="legenda-codigos" aria-label="Termos do gráfico">'
ABRE_OBS = '<ul class="legenda-codigos" aria-label="Conjuntos de consultas">'


def _legenda(html, abre):
    assert html.count(abre) >= 1, abre
    corpo = html.split(abre, 1)[1].split("</ul>", 1)[0]
    return re.findall(r'<li><span class="legenda-codigo">(.*?)</span> (.*?)</li>', corpo, re.S)


class _Leitura:
    """Leitura falsa: três termos, um com texto no cadastro, um só na configuração e um sem texto nenhum."""
    def __init__(self, cadastro):
        self.cadastro, self.pedidos = cadastro, []

    def literatura(self):
        return {"por_ano": [], "por_termo": [{"termo_id": t, "n_artigos": n} for t, n in (("T01", 9), ("T02", 5), ("T03", 2))],
                "sobreposicao": [{"termo_a": "T01", "termo_b": "T02", "n_em_comum": 4}]}

    def textos_dos_termos(self, codigos):
        self.pedidos.append(list(codigos))
        return {c: t for c, t in self.cadastro.items() if c in codigos}


# ---------------------------------------------------------------- o montador da literatura
def test_montar_devolve_a_legenda_na_ordem_do_grafico_e_o_cadastro_vence():
    leitura = _Leitura({"T01": "reconhecimento facial", "T03": "câmeras corporais"})
    r = LS.montar(leitura, {"T01": "texto antigo da configuração", "T02": "policiamento preditivo"})
    assert r["legenda_termos"] == [{"codigo": "T01", "texto": "reconhecimento facial"},
                                   {"codigo": "T02", "texto": "policiamento preditivo"},
                                   {"codigo": "T03", "texto": "câmeras corporais"}]
    assert leitura.pedidos == [["T01", "T02", "T03"]]                     # uma leitura, com os códigos do gráfico


@pytest.mark.parametrize("cadastro, config, esperado", [
    ({}, {}, "sem texto cadastrado"),
    ({"T01": ""}, {}, "sem texto cadastrado"),
    ({"T01": "   "}, {"T01": ""}, "sem texto cadastrado"),
    ({}, {"T01": "  só na configuração "}, "só na configuração"),
    ({"T01": " "}, {"T01": "da configuração"}, "da configuração"),           # cadastro em branco não apaga a configuração
])
def test_texto_ausente_ou_em_branco(cadastro, config, esperado):
    r = LS.montar(_Leitura(cadastro), config)
    assert r["legenda_termos"][0] == {"codigo": "T01", "texto": esperado}


def test_sem_termos_a_legenda_e_vazia():
    class Vazia(_Leitura):
        def literatura(self):
            return {"por_ano": [], "por_termo": [], "sobreposicao": []}
    r = LS.montar(Vazia({}), {"T01": "x"})
    assert r["legenda_termos"] == [] and r["calor"] == ""


def test_as_dicas_do_mapa_usam_os_mesmos_textos_da_legenda():
    r = LS.montar(_Leitura({"T01": "reconhecimento facial"}), {"T02": "policiamento preditivo"})
    assert "T01 × T02: 4 artigos em comum (reconhecimento facial × policiamento preditivo)" in r["calor"]
    assert "T01: 9 artigos (reconhecimento facial)" in r["calor"]
    assert "T03: 2 artigos</title>" in r["calor"]                          # sem texto: nada de parênteses vazios


# ---------------------------------------------------------------- o mapa de calor
@pytest.mark.parametrize("dicas, fora, diag", [
    (None, "A × B: 3</title>", "A: 2 artigos</title>"),
    ({}, "A × B: 3</title>", "A: 2 artigos</title>"),
    ({"A": "alfa"}, "A × B: 3</title>", "A: 2 artigos (alfa)</title>"),
    ({"A": "alfa", "B": ""}, "A × B: 3</title>", "A: 2 artigos (alfa)</title>"),
    ({"A": "alfa", "B": "beta"}, "A × B: 3 artigos em comum (alfa × beta)</title>", "A: 2 artigos (alfa)</title>"),
    ({"A": "", "B": "beta"}, "A × B: 3</title>", "A: 2 artigos</title>"),
    ({"A": "<a&b>", "B": "beta"}, "A × B: 3 artigos em comum (&lt;a&amp;b&gt; × beta)</title>", "A: 2 artigos (&lt;a&amp;b&gt;)</title>"),
])
def test_titulos_das_celulas(dicas, fora, diag):
    svg = mapa_de_calor(["A", "B"], {("A", "B"): 3, ("A", "A"): 2, ("B", "B"): 1}, "T", "D", dicas)
    assert svg.count(fora) == 1 and svg.count(diag) == 1
    assert svg.count("<rect") == 4


def test_celula_com_um_artigo_em_comum_fica_no_singular():
    svg = mapa_de_calor(["A", "B"], {("A", "B"): 1, ("A", "A"): 1, ("B", "B"): 1}, "T", "D", {"A": "alfa", "B": "beta"})
    assert "A × B: 1 artigo em comum (alfa × beta)</title>" in svg and "A: 1 artigo (alfa)</title>" in svg


# ---------------------------------------------------------------- as páginas da literatura
def test_pagina_literatura_e_aba_mostram_a_legenda(demo, tmp_path):  # noqa: F811
    app, ctx = _app(demo[0], demo[1], tmp_path)
    ctx.termos = {"T01": "reconhecimento facial <b>", "T02": "policiamento preditivo"}
    c = TestClient(app)
    codigos = [l["termo_id"] for l in LeituraPainelSQLite(demo[0]).literatura()["por_termo"]]
    for caminho in ("/literatura", "/analises?secao=literatura"):
        h = c.get(caminho).text
        itens = _legenda(h, ABRE_LIT)
        assert [k for k, _ in itens] == codigos, caminho
        assert itens[0] == ("T01", "reconhecimento facial &lt;b&gt;") and itens[1] == ("T02", "policiamento preditivo")
        assert itens[2][1] == "sem texto cadastrado"
        secao = h.split("<h2>Termos em comum</h2>", 1)[1].split("</section>", 1)[0]
        assert secao.index("</figure>") < secao.index('<ul class="legenda">') < secao.index(ABRE_LIT)
        assert ("Os códigos dos termos estão explicados abaixo do gráfico; passe o mouse numa célula para ver os dois termos."
                in secao) and "Passe o mouse para ver o termo." not in h


# ---------------------------------------------------------------- o Observatório
CONJ = {"LA1": "A", "LA2": "A", "LC1": "C", "LB1": "B"}
CONS = {"LA1": "consulta um", "LA2": "consulta <dois>", "LC1": "consulta c"}


def test_legenda_dos_conjuntos():
    assert OB.legenda_conjuntos(("A", "B", "C"), CONJ, CONS) == [
        ("A", "LA1 · consulta um; LA2 · consulta <dois>"),
        ("B", "LB1"),                                                     # consulta sem texto: só o código
        ("C", "LC1 · consulta c"),
    ]
    assert OB.legenda_conjuntos(("C", "A"), CONJ, CONS)[0][0] == "C"        # na ordem dos nomes
    assert OB.legenda_conjuntos(("Z",), CONJ, CONS) == [("Z", "nenhuma consulta cadastrada")]
    assert OB.legenda_conjuntos((), CONJ, CONS) == []


def test_bloco_guarda_a_legenda():
    assert _bloco("x", "T", legenda=[("A", "a")])["legenda"] == [("A", "a")]
    assert _bloco("x", "T")["legenda"] == []
    assert _bloco("x", "T", legenda=iter([("A", "a")]))["legenda"] == [("A", "a")]


COM_LEGENDA = {"integrada": ["obs-matriz", "obs-combinacoes"], "vies": ["obs-vies-origem"], "tecnologias": ["obs-tec-origem"]}
SEM_LEGENDA = {"integrada": ["obs-identidade"], "vies": ["obs-vies-total", "obs-vies-eixos", "obs-vies-grupos"],
               "tecnologias": ["obs-tec-total", "obs-tec-eixos", "obs-tec-topicos"]}


def _secao(html, id_):
    return html.split(f'<section class="an-bloco" id="{id_}"', 1)[1].split("</section>", 1)[0]


@pytest.mark.parametrize("perspectiva", ["integrada", "vies", "tecnologias"])
def test_observatorio_mostra_a_legenda_nos_graficos_de_combinacao(sintetico, perspectiva):  # noqa: F811
    cli, _ = sintetico
    h = cli.get(f"/observatorio?perspectiva={perspectiva}").text
    from config import consultas as C
    esperado = [(n, "; ".join(f"{t.id} · {t.query}" for t in ts)) for n, ts in C.CONJUNTOS_LITERATURA.items()]
    for id_ in COM_LEGENDA[perspectiva]:
        s = _secao(h, id_)
        assert _legenda(s, ABRE_OBS) == esperado, id_
        assert s.index("</figure>") < s.index(ABRE_OBS), id_                # logo depois do gráfico
    for id_ in SEM_LEGENDA[perspectiva]:
        assert "legenda-codigos" not in _secao(h, id_), id_


def test_legenda_do_observatorio_e_escapada(sintetico, monkeypatch):  # noqa: F811
    cli, _ = sintetico
    real = OB.legenda_conjuntos
    monkeypatch.setattr(OB, "legenda_conjuntos", lambda *a: [("A", "<script>x</script>")] + real(*a)[1:])
    s = _secao(cli.get("/observatorio").text, "obs-matriz")
    assert "<script>x</script>" not in s and "&lt;script&gt;x&lt;/script&gt;" in s


def test_observatorio_usa_o_ajudante_da_legenda(sintetico, monkeypatch):  # noqa: F811
    cli, _ = sintetico
    chamadas = []
    monkeypatch.setattr(OB, "legenda_conjuntos", lambda *a: chamadas.append(a) or [("Q", "marcador do espião")])
    s = _secao(cli.get("/observatorio").text, "obs-matriz")
    assert _legenda(s, ABRE_OBS) == [("Q", "marcador do espião")] and len(chamadas) == 1


# ---------------------------------------------------------------- o estilo
def test_estilo_da_legenda():
    from pathlib import Path
    css = (Path(__file__).resolve().parents[1] / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    assert re.search(r"\.legenda-codigos\s*\{[^}]*list-style:\s*none", css)
    assert re.search(r"\.legenda-codigos\s*\{[^}]*columns:", css)
    assert re.search(r"\.legenda-codigo\s*\{[^}]*font-weight:\s*600", css)
