"""Legenda flutuante, fatia 2a: as combinações de conjuntos ("Só A", "A + C") e os eixos de exploração, na lista de obras do
Observatório e na ficha da triagem do viés, com o mesmo componente das referências."""
from pathlib import Path

import jinja2
import pytest

from painel import dicas
from test_triagem_vies_painel import _cli, _ids, _linha, _triar, banco  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
CONJ = {"LA1": "A", "LA2": "A", "LC1": "C"}
CONS = {"LA1": "consulta um", "LA2": "consulta dois", "LC1": "consulta c"}
EIXOS = {"Eixo X": "Pergunta orientadora do eixo X.", "Vazio": ""}


# ---------------------------------------------------------------- o domínio
@pytest.mark.parametrize("rotulo, esperado", [
    ("Só A", ["A"]), ("A + C", ["A", "C"]), ("A + B + C", ["A", "B", "C"]), ("  Só C  ", ["C"]),
    ("Só ", []), ("Só", []), ("Sem conjunto", []), ("A", []), ("A, C", []), ("", []), (None, []), (5, []), (["Só A"], []),
])
def test_codigos_combinacao(rotulo, esperado):
    assert dicas.codigos_combinacao(rotulo) == esperado


@pytest.mark.parametrize("rotulo, esperado", [
    ("Só A", "Achada só pelo conjunto A"),
    ("A + C", "Achada pelos conjuntos A e C"),
    ("A + B + C", "Achada pelos conjuntos A, B e C"),
    ("Sem conjunto", None), (None, None),
])
def test_titulo_combinacao(rotulo, esperado):
    assert dicas.titulo_combinacao(rotulo) == esperado


def test_linhas_combinacao_juntam_as_consultas_de_cada_conjunto_na_ordem_do_rotulo():
    assert dicas.linhas_combinacao("A + C", CONJ, CONS) == ["LA1 · consulta um", "LA2 · consulta dois", "LC1 · consulta c"]
    assert dicas.linhas_combinacao("C + A", CONJ, CONS) == ["LC1 · consulta c", "LA1 · consulta um", "LA2 · consulta dois"]
    assert dicas.linhas_combinacao("Só Z", CONJ, CONS) == []
    assert dicas.linhas_combinacao("Sem conjunto", CONJ, CONS) == []


@pytest.mark.parametrize("nome, esperado", [
    ("Eixo X", ["Pergunta orientadora do eixo X."]), ("Vazio", []), ("Outro", []), ("", []), (None, []), (["Eixo X"], []),
])
def test_linhas_eixo(nome, esperado):
    assert dicas.linhas_eixo(nome, EIXOS) == esperado


def test_uma_marcacao_so_no_macro_e_no_python():
    """O macro `dica` e as células montadas em Python usam o mesmo `dicas.html_dica`."""
    m = dicas.html_dica("A", ["l1", "<l2>"], "Conjunto A")
    assert str(m) == ('<span class="dica" tabindex="0"><span class="dica-rotulo">A</span><span class="dica-balao" role="tooltip">'
                      '<strong class="dica-titulo">Conjunto A</strong><span class="dica-linha">l1</span>'
                      '<span class="dica-linha">&lt;l2&gt;</span></span></span>')
    assert str(dicas.html_dica("<Z>", [], "t")) == "&lt;Z&gt;"
    assert str(dicas.html_dica("A", ["l"], None)) == ('<span class="dica" tabindex="0"><span class="dica-rotulo">A</span>'
                                                       '<span class="dica-balao" role="tooltip"><span class="dica-linha">l</span>'
                                                       '</span></span>')


def test_o_macro_usa_html_dica(monkeypatch):
    monkeypatch.setattr(dicas, "html_dica", lambda rotulo, linhas, titulo=None: f"[{rotulo}|{titulo}]")
    amb = jinja2.Environment(loader=jinja2.FileSystemLoader(str(RAIZ / "painel" / "templates")), autoescape=True)
    amb.globals.update(dicas=dicas)
    assert amb.from_string('{% import "_dica.html" as dc with context %}{{ dc.dica("A", ["x"], "T") }}').render() == "[A|T]"


# ---------------------------------------------------------------- os macros novos
def _render(chamada):
    amb = jinja2.Environment(loader=jinja2.FileSystemLoader(str(RAIZ / "painel" / "templates")), autoescape=True)
    amb.globals.update(dicas=dicas)
    ctx = type("C", (), {"conjunto_da_consulta": CONJ, "consultas_literatura": CONS, "eixos_exploracao": EIXOS})()
    return amb.from_string('{% import "_dica.html" as dc with context %}' + chamada).render(ctx=ctx)


def test_macro_combinacao():
    t = _render('{{ dc.combinacao("A + C") }}')
    assert t.startswith('<span class="dica" tabindex="0"><span class="dica-rotulo">A + C</span>')
    assert '<strong class="dica-titulo">Achada pelos conjuntos A e C</strong>' in t and "LC1 · consulta c" in t
    assert _render('{{ dc.combinacao("Sem conjunto") }}') == "Sem conjunto"


def test_macro_eixo():
    assert '<strong class="dica-titulo">Eixo de exploração</strong><span class="dica-linha">Pergunta orientadora do eixo X.</span>' \
        in _render('{{ dc.eixo("Eixo X") }}')
    assert _render('{{ dc.eixo("Outro") }}') == "Outro"


# ---------------------------------------------------------------- nas páginas
def test_ficha_da_triagem_vies_tem_a_legenda_do_eixo(banco, tmp_path):  # noqa: F811
    from config.eixos_tematicos import EIXOS_EXPLORACAO
    eixo = next(iter(EIXOS_EXPLORACAO))
    ref, _art = _ids(banco)
    _triar(banco, [_linha("referencia", ref, eixo=eixo)])
    html = _cli(banco, tmp_path).get(f"/literatura/referencias/web/{ref}").text
    assert (f'<dt>Eixo de exploração</dt><dd><span class="dica" tabindex="0"><span class="dica-rotulo">{eixo}</span>'
            in html.replace("&#39;", "'"))


def test_obras_do_observatorio_tem_a_legenda_da_combinacao_e_do_eixo(banco, tmp_path):  # noqa: F811
    ref, _art = _ids(banco)
    _triar(banco, [_linha("referencia", ref)])
    html = _cli(banco, tmp_path).get("/observatorio/obras").text
    assert html.count('<strong class="dica-titulo">Achada ') >= 1
    assert html.count('<strong class="dica-titulo">Eixo de exploração</strong>') >= 1
