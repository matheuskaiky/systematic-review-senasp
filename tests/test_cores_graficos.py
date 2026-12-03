"""Cores dos graficos: a serie unica usa a cor de destaque (nunca o matiz da pagina), o funil tem uma cor so e a grade de
adocao por UF usa as mesmas cores dos selos de estagio, nos dois temas (os tokens apontam para os do painel)."""
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
PAINEL = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
ANALISES = (RAIZ / "painel" / "static" / "analises.css").read_text(encoding="utf-8")

ESTAGIOS = {
    "em_uso": ("--ok-fundo", "--inclusao-borda", "--ok"),
    "piloto": ("--alerta-fundo", "--duvida-borda", "--alerta"),
    "licitacao": ("--acento-fundo", "--acento-borda", "--acento"),
    "anunciado": ("--st-anunciado-fundo", "--tom-violeta-borda", "--st-anunciado"),
    "em_estudo": ("--st-em_estudo-fundo", "--tom-petroleo-borda", "--st-em_estudo"),
    "apenas_citado": ("--superficie-subtil", "--borda-forte", "--neutro"),
    "descartado": ("--perigo-fundo", "--perigo", "--perigo"),
}


def _regras(css, seletor):
    return re.findall(r"(?:^|[}\n])\s*" + re.escape(seletor) + r"\s*\{([^}]*)\}", css)


def test_barra_de_serie_unica_usa_o_destaque():
    corpo = _regras(PAINEL, ".gr-barra")
    assert len(corpo) == 1 and "fill: var(--acento);" in corpo[0]
    assert "--tom-solido" not in corpo[0]


def test_funil_sem_cor_por_etapa():
    assert ".funil-progresso .gr-barra" not in PAINEL


def _primeiro_root(css):
    return re.search(r":root\s*\{([^}]*)\}", css).group(1)


@pytest.mark.parametrize("estagio", list(ESTAGIOS))
def test_estagio_da_grade_usa_as_cores_do_selo(estagio):
    fundo, linha, texto = ESTAGIOS[estagio]
    raiz = _primeiro_root(ANALISES)
    assert f"--an-{estagio}: var({fundo});" in raiz
    assert f"--an-{estagio}-ln: var({linha});" in raiz
    assert f"--an-{estagio}-tx: var({texto});" in raiz


def _blocos_escuros(css):
    return re.findall(r'(?:prefers-color-scheme: dark\)[^{]*\{[^{]*\{|\[data-theme="dark"\][^{]*\{)([^}]*)\}', css)


def test_tema_escuro_nao_redefine_os_estagios():
    blocos = _blocos_escuros(ANALISES)
    assert blocos, "blocos do tema escuro nao encontrados"
    for bloco in blocos:
        for estagio in ESTAGIOS:
            assert f"--an-{estagio}:" not in bloco and f"--an-{estagio}-" not in bloco, (estagio, bloco[:80])


def test_selos_continuam_com_as_mesmas_cores():
    # a grade passa a seguir os selos; os selos nao mudam nesta entrega
    for estagio, (fundo, _, texto) in ESTAGIOS.items():
        if estagio in ("apenas_citado",):
            continue
        corpo = _regras(PAINEL, f".st-{estagio}")
        assert corpo and f"color: var({texto});" in corpo[0] and f"background: var({fundo});" in corpo[0], estagio
