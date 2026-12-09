"""Textos de exemplo (placeholder) escritos para pessoas começam com maiúscula (UX-31, UX-35). Um exemplo de formato técnico,
como um endereço (https://…), fica como está."""
import pathlib
import re

RAIZ = pathlib.Path(__file__).resolve().parent.parent
ESPERADOS = {
    "artigos.html": ["Título, resumo ou autores"],
    "referencias.html": ["Título ou autor"],
}
TECNICOS = {"https://…", "10.1234/exemplo"}                  # formatos técnicos: um endereço e um DOI de exemplo


def _placeholders():
    for arq in sorted((RAIZ / "painel" / "templates").glob("*.html")):
        for valor in re.findall(r'placeholder="([^"{]+)"', arq.read_text(encoding="utf-8")):
            yield arq.name, valor


def test_todo_placeholder_humano_comeca_com_maiuscula():
    erradas = [(a, v) for a, v in _placeholders() if v not in TECNICOS and not v[0].isupper()]
    assert erradas == []


def test_textos_exatos_dos_pedidos():
    achados = {}
    for a, v in _placeholders():
        achados.setdefault(a, []).append(v)
    for arq, valores in ESPERADOS.items():
        for v in valores:
            assert v in achados.get(arq, []), (arq, v)
