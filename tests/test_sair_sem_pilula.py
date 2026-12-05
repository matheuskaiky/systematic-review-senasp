"""O "Sair" do topo é só o nome, como "Atividade dos revisores" e "Administração" (UX-38): sem borda nem pílula,
sublinhado como os links, mantendo a altura mínima de toque."""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _regra(css, seletor):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for sels, corpo in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if seletor in [x.strip() for x in sels.split(",")] and "min-height: var(--altura-controle)" in corpo:
            return corpo
    return None


def test_regra_na_fonte_e_no_css_gerado():
    for arq in (RAIZ / "design" / "src" / "painel" / "20_layout.css", RAIZ / "painel" / "static" / "painel.css"):
        corpo = _regra(arq.read_text(encoding="utf-8"), ".banner .form-sair button")
        assert corpo is not None, arq.name
        assert "border: 0" in corpo and "padding: 0 var(--esp-2)" in corpo and "text-decoration: underline" in corpo, arq.name
        assert "raio-pilula" not in corpo and "border-radius" not in corpo, arq.name
