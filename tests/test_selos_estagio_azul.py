"""Selos de estagio de maturidade em seis tons do azul do painel (cheio, claro, contorno, tracejado); descartado segue vermelho."""
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
FONTE = RAIZ / "design" / "src" / "painel" / "30_componentes.css"
PAINEL = RAIZ / "painel" / "static" / "painel.css"
ESTAGIOS = ("em_uso", "piloto", "licitacao", "anunciado", "em_estudo", "apenas_citado")

# (texto, fundo, borda) aprovados pelo pesquisador em 02/12/2026
CORES = {
    "claro": {
        "em_uso": ("#ffffff", "#00509f", "#00509f"), "piloto": ("#ffffff", "#0066cc", "#0066cc"),
        "licitacao": ("#00509f", "#bcd5f3", "#bcd5f3"), "anunciado": ("#005ab4", "#e8f1fc", "#bcd5f3"),
        "em_estudo": ("#005ab4", "#ffffff", "#bcd5f3"), "apenas_citado": ("#0066cc", "#ffffff", "#bcd5f3"),
    },
    "escuro": {
        "em_uso": ("#0f2a45", "#2997ff", "#2997ff"), "piloto": ("#ffffff", "#0071e3", "#0071e3"),
        "licitacao": ("#e8f1fc", "#1d4a78", "#1d4a78"), "anunciado": ("#2997ff", "#0f2a45", "#1d4a78"),
        "em_estudo": ("#2997ff", "#1c1c1e", "#1d4a78"), "apenas_citado": ("#2997ff", "#1c1c1e", "#1d4a78"),
    },
}


def _sem_comentarios(texto):
    return re.sub(r"/\*.*?\*/", "", texto, flags=re.S)


def _regra(css, seletor):
    m = re.findall(r"(?m)^" + re.escape(seletor) + r"\s*\{([^}]*)\}", _sem_comentarios(css))
    assert len(m) == 1, f"{seletor}: {len(m)} regras"
    return {k.strip(): v.strip() for k, v in re.findall(r"([\w-]+)\s*:\s*([^;]+);", m[0])}


def _esperada(estagio):
    r = {"color": f"var(--selo-{estagio})", "background": f"var(--selo-{estagio}-fundo)",
         "border-color": f"var(--selo-{estagio}-borda)"}
    if estagio == "apenas_citado":
        r["border-style"] = "dashed"
    return r


@pytest.mark.parametrize("arquivo", [FONTE, PAINEL], ids=["fonte", "gerado"])
@pytest.mark.parametrize("estagio", ESTAGIOS)
def test_regra_de_cada_estagio_le_os_tokens_do_selo(arquivo, estagio):
    assert _regra(arquivo.read_text(encoding="utf-8"), f".st-{estagio}") == _esperada(estagio)


@pytest.mark.parametrize("arquivo", [FONTE, PAINEL], ids=["fonte", "gerado"])
def test_descartado_continua_vermelho(arquivo):
    assert _regra(arquivo.read_text(encoding="utf-8"), ".st-descartado") == {
        "color": "var(--perigo)", "background": "var(--perigo-fundo)", "border-color": "var(--perigo)"}


def _tokens(bloco):
    return {k: v.strip() for k, v in re.findall(r"--([\w-]+):\s*([^;]+);", bloco)}


def _temas():
    css = _sem_comentarios(PAINEL.read_text(encoding="utf-8"))
    claro = _tokens(re.search(r"^:root \{(.*?)^\}", css, re.S | re.M).group(1))
    escuro = _tokens(re.search(r"@media \(prefers-color-scheme: dark\) \{\s*:root \{(.*?)\}\s*\}", css, re.S).group(1))
    botao_escuro = _tokens(re.search(r':root\[data-theme="dark"\] \{(.*?)\}', css, re.S).group(1))
    botao_claro = _tokens(re.search(r':root\[data-theme="light"\] \{(.*?)\}', css, re.S).group(1))
    return {"claro": claro, "escuro": {**claro, **escuro},
            "botao_escuro": {**claro, **botao_escuro}, "botao_claro": {**claro, **escuro, **botao_claro}}


def _resolver(t, nome):
    v = t[nome]
    for _ in range(10):
        m = re.fullmatch(r"var\(--([\w-]+)\)", v)
        if not m:
            return v.lower()
        v = t[m.group(1)]
    raise AssertionError("referência circular")


@pytest.mark.parametrize("tema, paleta", [("claro", "claro"), ("escuro", "escuro"), ("botao_escuro", "escuro"),
                                          ("botao_claro", "claro")])
@pytest.mark.parametrize("estagio", ESTAGIOS)
def test_cores_resolvidas_sao_as_aprovadas(tema, paleta, estagio):
    t = _temas()[tema]
    obtido = tuple(_resolver(t, f"selo-{estagio}{suf}") for suf in ("", "-fundo", "-borda"))
    assert obtido == CORES[paleta][estagio]


def _lum(h):
    h = h.lstrip("#")

    def c(x):
        x /= 255
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4
    r, g, b = (c(int(h[i:i + 2], 16)) for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("tema", ["claro", "escuro"])
@pytest.mark.parametrize("estagio", ESTAGIOS)
def test_texto_legivel_sobre_o_fundo(tema, estagio):
    t = _temas()[tema]
    a, b = sorted((_lum(_resolver(t, f"selo-{estagio}")), _lum(_resolver(t, f"selo-{estagio}-fundo"))), reverse=True)
    assert (a + 0.05) / (b + 0.05) >= 4.5


@pytest.mark.parametrize("tema", ["claro", "escuro"])
def test_estagios_distinguiveis_pela_cor_ou_pelo_traco(tema):
    t = _temas()[tema]
    vistos = {(_resolver(t, f"selo-{e}"), _resolver(t, f"selo-{e}-fundo"), _resolver(t, f"selo-{e}-borda"),
               e == "apenas_citado") for e in ESTAGIOS}
    assert len(vistos) == len(ESTAGIOS)

