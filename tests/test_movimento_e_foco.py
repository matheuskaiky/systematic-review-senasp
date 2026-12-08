"""Movimento e foco do painel: duas duracoes (120 ms e 200 ms) com uma so curva; transicao so de cor, opacidade e da abertura
de folha; nada se move ao apontar nem ao apertar; com `prefers-reduced-motion: reduce` tudo e imediato; o anel de foco tem
2 a 3 px, recuo de 2 px e contraste de 3:1 contra a pagina nos dois temas."""
import re
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
STATIC = RAIZ / "painel" / "static"
sys.path.insert(0, str(RAIZ / "design" / "tools"))
import tokens as T  # noqa: E402

FOLHAS = sorted(STATIC.glob("*.css"))
PROPRIEDADES = {"background-color", "color", "border-color", "opacity", "visibility", "transform", "grid-template-columns", "block-size",
                "content-visibility"}
# so o abrir e fechar do menu (recolher a coluna, girar o icone do botao e a seta do grupo) anima forma ou posicao
SO_EM = {"transform": {".menu-alternar, .menu-alternar-icone", "html.icones-ok .menu-grupo > summary::after"},
         "grid-template-columns": {".layout"}}
ITEM = re.compile(r"^(?P<prop>[a-z-]+) var\(--dur-(?:curta|media)\) (?P<curva>var\(--ease\)|linear)(?P<discreta> allow-discrete)?$")
DISCRETAS = {"visibility", "content-visibility"}                 # discretas: curva linear; so content-visibility leva allow-discrete
# UX-64: a seta das caixas recolhiveis gira (transform so em `summary::before`), e a caixa abre e fecha pela altura do conteudo
# (block-size e content-visibility so em `::details-content`)


def _so_seta(seletor):
    return all(p.strip().endswith(("summary::before", "summary:not(.botao))::before")) for p in seletor.split(","))
RECUO_NEGATIVO = {"main:focus-visible"}          # contorno tracejado por dentro do main (recebe o foco do "Ir para o conteudo")


def _regras(css):
    """(seletor, declaracoes) de cada regra, inclusive as de dentro de @media; comentarios fora."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [(s.strip(), d) for s, d in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


def _declaracoes(d, prop):
    return [v.strip() for v in re.findall(rf"(?:^|;)\s*{prop}\s*:\s*([^;]+)", d)]


def _todas():
    for f in FOLHAS:
        for s, d in _regras(f.read_text(encoding="utf-8")):
            yield f.name, s, d


# ---------------- detectores (as regras dos testes, contra exemplos) ----------------
@pytest.mark.parametrize("valor, ok", [
    ("background-color var(--dur-curta) var(--ease)", True),
    ("opacity var(--dur-media) var(--ease)", True),
    ("visibility var(--dur-media) linear", True),
    ("background-color var(--dur-curta) ease", False),            # curva fora do padrao
    ("box-shadow var(--dur-media) var(--ease)", False),            # propriedade fora da lista
    ("color .3s var(--ease)", False),                              # duracao fora dos dois tokens
    ("filter var(--dur-curta) var(--ease)", False),
])
def test_detector_do_item_de_transicao(valor, ok):
    m = ITEM.match(valor)
    assert bool(m and m["prop"] in PROPRIEDADES) is ok


def test_regras_le_media_e_ignora_comentario():
    css = "/* a { transition: x } */ @media (x) { .a:hover { transform: none; } } .b { color: red; }"
    assert _regras(css) == [(".a:hover", " transform: none; "), (".b", " color: red; ")]


# ---------------- curva e duracoes ----------------
def test_tokens_de_movimento():
    css = (STATIC / "painel.css").read_text(encoding="utf-8")
    assert re.search(r"--dur-curta:\s*\.12s;", css) and re.search(r"--dur-media:\s*\.2s;", css)
    assert re.search(r"--ease:\s*cubic-bezier\(\.32, \.72, 0, 1\);", css)


def test_toda_transicao_usa_os_tokens_e_so_as_propriedades_permitidas():
    erros = []
    for nome, s, d in _todas():
        for v in _declaracoes(d, "transition"):
            if v == "none" or v == "none !important":
                continue
            for item in (x.strip() for x in v.split(",")):
                m = ITEM.match(item)
                if not m or m["prop"] not in PROPRIEDADES:
                    erros.append((nome, s[:60], item))
                elif m["prop"] == "transform" and s not in SO_EM["transform"] and not _so_seta(s):
                    erros.append((nome, s[:60], item))
                elif m["prop"] in SO_EM and m["prop"] != "transform" and s not in SO_EM[m["prop"]]:
                    erros.append((nome, s[:60], item))
                elif m["prop"] in ("block-size", "content-visibility") and "::details-content" not in s:
                    erros.append((nome, s[:60], item))
                elif (m["curva"] == "linear") != (m["prop"] in DISCRETAS):             # so as discretas sao lineares
                    erros.append((nome, s[:60], item))
                elif bool(m["discreta"]) != (m["prop"] == "content-visibility"):
                    erros.append((nome, s[:60], item))
    assert erros == []


def test_nada_se_move_ao_apontar_nem_ao_apertar():
    """Nenhum :hover ou :active declara transform (sem elevacao nem afundamento); a cor e que muda."""
    achados = [(n, s[:70]) for n, s, d in _todas() if re.search(r":(?:hover|active)\b", s) and _declaracoes(d, "transform")
               and any(v != "none" for v in _declaracoes(d, "transform"))]
    assert achados == []


def test_movimento_reduzido_desliga_tudo():
    css = re.sub(r"\s+", " ", (STATIC / "painel.css").read_text(encoding="utf-8"))
    m = re.search(r"@media \(prefers-reduced-motion: reduce\) \{ \*, \*::before, \*::after \{([^}]*)\}", css)
    assert m and "animation: none !important" in m[1] and "transition: none !important" in m[1]
    # `*::before` nao alcanca o conteudo da caixa recolhivel (UX-64): regra propria
    assert re.search(r"@media \(prefers-reduced-motion: reduce\) \{ ::details-content \{ transition: none !important; \} \}", css)


# ---------------- foco ----------------
def test_anel_de_foco():
    css = (STATIC / "painel.css").read_text(encoding="utf-8")
    largura = re.search(r"--foco-largura:\s*(\d+)px;", css)
    recuo = re.search(r"--foco-recuo:\s*(\d+)px;", css)
    assert largura and 2 <= int(largura[1]) <= 3 and recuo and int(recuo[1]) == 2
    assert re.search(r"outline:\s*var\(--foco-largura\) solid var\(--foco\);\s*outline-offset:\s*var\(--foco-recuo\)", css)


def test_recuo_do_foco_nunca_encosta():
    """O anel fica a 2 px do controle, sobre a cor da pagina (por isso o contraste e medido contra a pagina). Excecoes: o main
    (contorno por dentro) e as regras de cores forcadas do sistema."""
    erros = []
    for nome, s, d in _todas():
        for v in _declaracoes(d, "outline-offset"):
            if v in ("var(--foco-recuo)", "2px") or s in RECUO_NEGATIVO or "Highlight" in d:
                continue
            erros.append((nome, s[:60], v))
    assert erros == []


@pytest.mark.parametrize("tema", ["claro", "escuro"])
@pytest.mark.parametrize("fundo", ["--superficie", "--fundo"])
def test_foco_contra_a_pagina(tema, fundo):
    assert T.contraste(T.valor("--foco", tema), T.valor(fundo, tema)) >= 3
    assert ("--foco", fundo) in T.COMPONENTE_3 + T.PROPRIOS_3                  # vigiado pelo relatorio de contraste
