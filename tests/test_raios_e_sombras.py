"""Raios e sombras do painel: quatro raios (6, 8, 12 e 16 px) mais a pilula, todo border-radius por token; nenhuma sombra em
repouso (os tokens de sombra e relevo ficam vazios) e uma so sombra com desfoque, a das folhas sobrepostas (--sombra-alta)."""
import re
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
STATIC = RAIZ / "painel" / "static"
FOLHAS = sorted(STATIC.glob("*.css"))
sys.path.insert(0, str(RAIZ / "design" / "tools"))
import tokens as T  # noqa: E402

RAIOS = {"--raio-xs": "6px", "--raio-sm": "8px", "--raio-md": "8px", "--raio": "12px", "--raio-lg": "16px", "--raio-xl": "16px",
         "--raio-pilula": "999px"}
VAZIA = "0 0 transparent"
SEM_SOMBRA = ("--sombra", "--sombra-botao", "--realce", "--realce-solido")


def _bruto(nome, tema):
    """Valor escrito em design/tools/tokens.py (o escuro herda do claro o que nao troca)."""
    return T.SEM_ESCURO[nome] if tema == "escuro" and nome in T.SEM_ESCURO else T.SEM_CLARO[nome]


def _regras(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [(" ".join(s.split()), d) for s, d in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


def _decl(d, prop):
    return [v.strip() for v in re.findall(rf"(?:^|;)\s*{prop}\s*:\s*([^;]+)", d)]


def _todas():
    for f in FOLHAS:
        for s, d in _regras(f.read_text(encoding="utf-8")):
            yield f.name, s, d


def _partes(valor):
    """As sombras de uma lista, separadas pelas virgulas de fora dos parenteses."""
    return [p.strip() for p in re.split(r",(?![^()]*\))", valor)]


def _desfoque(parte):
    """Terceiro comprimento da sombra (o desfoque); 0 quando a sombra tem so dois."""
    nums = re.findall(r"(?<![\w-])(-?\d*\.?\d+)(?:px|rem|em)?(?![\w%(])", re.sub(r"var\([^)]*\)|inset", " ", parte))
    return float(nums[2]) if len(nums) >= 3 else 0.0


@pytest.mark.parametrize("parte, desfoque", [
    ("0 1px 2px rgba(0, 0, 0, .5)", 2.0), ("inset 0 0 0 1px var(--borda)", 0.0), ("0 0 0 2px var(--acento)", 0.0),
    ("0 8px 20px -6px var(--tom-solido)", 20.0), ("0 0 0 100px var(--fundo) inset", 0.0), ("0 1px 0 var(--borda-forte)", 0.0),
    ("inset -1px 0 0 var(--menu-borda)", 0.0), ("0 0 0 .4rem var(--tom-fundo)", 0.0), ("var(--sombra-alta)", 0.0),
])
def test_detector_de_desfoque(parte, desfoque):
    assert _desfoque(parte) == desfoque


def test_partes_separa_fora_dos_parenteses():
    assert _partes("0 1px 2px rgba(0, 0, 0, .5), inset 0 1px 0 var(--x)") == ["0 1px 2px rgba(0, 0, 0, .5)", "inset 0 1px 0 var(--x)"]


# ---------------- raios ----------------
def test_tokens_de_raio():
    css = (STATIC / "painel.css").read_text(encoding="utf-8")
    for k, v in RAIOS.items():
        assert re.search(rf"{k}:\s*{v};", css), k


def test_todo_raio_usa_token():
    ok = re.compile(r"(?:var\(--raio(?:-xs|-sm|-md|-lg|-xl|-pilula)?\)|0)(?: (?:var\(--raio(?:-xs|-sm|-md|-lg|-xl|-pilula)?\)|0)){0,3}")
    erros = [(n, s[:60], v) for n, s, d in _todas() for v in _decl(d, "border-radius") if not ok.fullmatch(v)]
    assert erros == []


# ---------------- sombras ----------------
@pytest.mark.parametrize("tema", ["claro", "escuro"])
@pytest.mark.parametrize("nome", SEM_SOMBRA)
def test_sem_sombra_em_repouso(nome, tema):
    assert _bruto(nome, tema) == VAZIA


def test_sombra_alta_continua():
    assert _bruto("--sombra-alta", "claro") == "0 10px 28px rgba(18, 26, 44, .12), 0 2px 6px rgba(18, 26, 44, .06)"
    assert _bruto("--sombra-alta", "escuro") == "0 14px 36px rgba(0, 0, 0, .6), 0 2px 8px rgba(0, 0, 0, .4)"


def test_sombras_publicadas_sem_cor_crua_nem_desfoque():
    """Toda sombra escrita numa regra e um filete, um anel ou um token; a unica com desfoque e --sombra-alta."""
    erros = []
    for n, s, d in _todas():
        for v in _decl(d, "box-shadow"):
            for p in _partes(v):
                if "rgba(" in p or "rgb(" in p or "#" in p or _desfoque(p) != 0:
                    erros.append((n, s[:60], p))
    assert erros == []


def test_tokens_publicados_vazios():
    css = (STATIC / "painel.css").read_text(encoding="utf-8")
    for nome in SEM_SOMBRA:
        valores = re.findall(rf"{nome}:\s*([^;]+);", css)
        assert valores and set(v.strip() for v in valores) == {VAZIA}, nome
