"""Todo botão do painel é uma pílula (border-radius: var(--raio-pilula)), na fonte do design e no CSS gerado, e o
verificador de CSS recusa um botão novo com outro raio, em qualquer folha de estilo do painel."""
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
STATIC = RAIZ / "painel" / "static"
FONTES = [RAIZ / "design" / "src" / "painel" / "30_componentes.css", RAIZ / "design" / "src" / "painel" / "60_cockpit.css",
          RAIZ / "design" / "src" / "painel" / "20_layout.css"]
PILULA = "var(--raio-pilula)"
BOTOES = [".botao", ".botao.pequeno", ".botao.grande", ".btn-status", ".btn-decisao", ".btn-pular",
          ".chip-motivo"]                                                    # "Sair" é texto, como os links do topo (UX-38)
MSG = "[PL] botão sem pílula: '{sel}' tem border-radius: {valor} (use var(--raio-pilula); exceções: button.ordenar, button.link)"


def _regras(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [(" ".join(m.group(1).split()), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)]


def _raio(css, seletor):
    achados = [re.search(r"border-radius:\s*([^;]+?)\s*(;|$)", c) for s, c in _regras(css)
               if seletor in [x.strip() for x in s.split(",")] and "border-radius" in c]
    return [a.group(1) for a in achados if a]


@pytest.mark.parametrize("sel", BOTOES)
def test_botao_e_pilula_no_css_gerado(sel):
    assert _raio((STATIC / "painel.css").read_text(encoding="utf-8"), sel) == [PILULA]


@pytest.mark.parametrize("sel", BOTOES)
def test_botao_e_pilula_na_fonte_do_design(sel):
    raios = [r for f in FONTES for r in _raio(f.read_text(encoding="utf-8"), sel)]
    assert raios == [PILULA]


def test_excecoes_continuam_como_estao():
    css = (STATIC / "painel.css").read_text(encoding="utf-8")
    assert _raio(css, "button.ordenar") == ["var(--raio-xs)"]
    assert _raio(css, "button.link") == []


def _lint(tmp_path, extra=None, arquivo="painel.css"):
    pasta = tmp_path / "static"
    shutil.copytree(STATIC, pasta)
    if extra is not None:
        with open(pasta / arquivo, "a", encoding="utf-8") as f:
            f.write("\n" + extra + "\n")
    r = subprocess.run([sys.executable, str(RAIZ / "design" / "tools" / "lint_css.py"), str(pasta)],
                       capture_output=True, text=True, timeout=120, cwd=RAIZ)
    return r, [l[len("FALHA "):] for l in r.stdout.splitlines() if l.startswith("FALHA [PL]")]


def test_css_atual_passa_no_verificador(tmp_path):
    r, pl = _lint(tmp_path)
    assert pl == [] and r.returncode == 0 and "lint_css: 0 falha(s)" in r.stdout


@pytest.mark.parametrize("extra, esperadas", [
    (".btn-novo { border-radius: 4px; }", [(".btn-novo", "4px")]),
    (".botao.novo:hover { border-radius: var(--raio-md); }", [(".botao.novo:hover", "var(--raio-md)")]),
    ("button.acao { color: red; border-radius: 0 }", [("button.acao", "0")]),
    ("main button { border-radius: var(--raio-sm); }", [("main button", "var(--raio-sm)")]),
    (".lista > .btn-x[disabled] { border-radius: 2px; }", [(".lista > .btn-x[disabled]", "2px")]),
    ('input[type="submit"] { border-radius: 3px; }', [('input[type="submit"]', "3px")]),
    (".a, .botao.novo { border-radius: 6px; }", [(".botao.novo", "6px")]),
    (".botao.x, .btn-y { border-radius: 6px; }", [(".botao.x", "6px"), (".btn-y", "6px")]),
    ("@media (max-width: 40rem) { .botao.estreito { border-radius: 8px; } }", [(".botao.estreito", "8px")]),
    (":root, button.x { border-radius: 4px; }", [("button.x", "4px")]),
    (":root .botao.tema { border-radius: 4px; }", [(":root .botao.tema", "4px")]),
    ("@supports (display: grid) { :root, .btn-z { border-radius: 1px; } }", [(".btn-z", "1px")]),
    (".btn-novo { border-radius: var(--raio-pilula); }", []),
    (".botao kbd { border-radius: 2px; }", []),
    (".btn-decisao::before { border-radius: 50%; }", []),
    ("button.ordenar:hover { border-radius: 2px; }", []),
    ("button.link { border-radius: 2px; }", []),
    (".botao.novo { color: red; }", []),
    (".botaozinho { border-radius: 2px; }", []),
    (".cartao-btn-x { border-radius: 2px; }", []),
])
def test_verificador_recusa_botao_sem_pilula(tmp_path, extra, esperadas):
    r, pl = _lint(tmp_path, extra)
    assert pl == [MSG.format(sel=s, valor=v) for s, v in esperadas]
    assert (r.returncode != 0) == bool(esperadas)


@pytest.mark.parametrize("arquivo", ["analises.css", "solucoes.css", "classificadores.css", "metodologia.css",
                                     "relevancia.css", "triagem_escopo.css"])
def test_verificador_olha_todas_as_folhas(tmp_path, arquivo):
    r, pl = _lint(tmp_path, ".btn-novo { border-radius: 4px; }", arquivo)
    assert pl == [MSG.format(sel=".btn-novo", valor="4px")] and r.returncode != 0
