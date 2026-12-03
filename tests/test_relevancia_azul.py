"""Selos de relevancia (Alta, Media, Baixa) em tres tons do azul do painel: cheio, suave e contorno, legiveis nos dois temas."""
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
FONTE = RAIZ / "design" / "src" / "relevancia.css"
GERADO = RAIZ / "painel" / "static" / "relevancia.css"
PAINEL = RAIZ / "painel" / "static" / "painel.css"

ESPERADO = {
    "rel-alta": {"color": "var(--texto-botao)", "background": "var(--acento-solido)", "border-color": "var(--acento-solido)"},
    "rel-media": {"color": "var(--acento)", "background": "var(--acento-fundo)", "border-color": "var(--acento-borda)"},
    "rel-baixa": {"color": "var(--acento)", "background": "var(--superficie)", "border-color": "var(--acento-borda)"},
}


def _sem_comentarios(texto):
    return re.sub(r"/\*.*?\*/", "", texto, flags=re.S)


def _regra(css, classe):
    m = re.findall(r"(?m)^\.selo\." + re.escape(classe) + r"\s*\{([^}]*)\}", _sem_comentarios(css))
    assert len(m) == 1, f"{classe}: {len(m)} regras"
    return {k.strip(): v.strip() for k, v in re.findall(r"([\w-]+)\s*:\s*([^;]+);", m[0])}


@pytest.mark.parametrize("arquivo", [FONTE, GERADO], ids=["fonte", "gerado"])
@pytest.mark.parametrize("classe", list(ESPERADO))
def test_cada_nivel_usa_o_tom_de_azul_previsto(arquivo, classe):
    assert _regra(arquivo.read_text(encoding="utf-8"), classe) == ESPERADO[classe]


def test_nenhuma_regra_de_relevancia_usa_verde_amarelo_ou_cinza():
    css = _sem_comentarios(FONTE.read_text(encoding="utf-8"))
    for bloco in re.findall(r"\.rel-[\w-]+[^{]*\{([^}]*)\}", css):
        for proibido in ("--ok", "--alerta", "--neutro", "--inclusao", "--duvida"):
            assert proibido not in bloco


def _tokens(bloco):
    return {k: v.strip() for k, v in re.findall(r"--([\w-]+):\s*([^;]+);", bloco)}


def _temas():
    css = _sem_comentarios(PAINEL.read_text(encoding="utf-8"))
    claro = _tokens(re.search(r"^:root \{(.*?)^\}", css, re.S | re.M).group(1))
    escuro = _tokens(re.search(r"@media \(prefers-color-scheme: dark\) \{\s*:root \{(.*?)\}\s*\}", css, re.S).group(1))
    return {"claro": claro, "escuro": {**claro, **escuro}}


def _resolver(t, valor):
    for _ in range(10):
        m = re.fullmatch(r"var\(--([\w-]+)\)", valor)
        if not m:
            return valor
        valor = t[m.group(1)]
    raise AssertionError("referência circular")


def _lum(h):
    h = h.lstrip("#")

    def c(x):
        x /= 255
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4
    r, g, b = (c(int(h[i:i + 2], 16)) for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("tema", ["claro", "escuro"])
@pytest.mark.parametrize("classe", list(ESPERADO))
def test_texto_do_selo_legivel_sobre_o_proprio_fundo(tema, classe):
    t = _temas()[tema]
    regra = _regra(GERADO.read_text(encoding="utf-8"), classe)
    a, b = sorted((_lum(_resolver(t, regra["color"])), _lum(_resolver(t, regra["background"]))), reverse=True)
    assert (a + 0.05) / (b + 0.05) >= 4.5


def test_os_tres_niveis_sao_distinguiveis_pelo_fundo():
    for tema, t in _temas().items():
        css = GERADO.read_text(encoding="utf-8")
        fundos = {_resolver(t, _regra(css, c)["background"]).lower() for c in ESPERADO}
        assert len(fundos) == 3, tema
