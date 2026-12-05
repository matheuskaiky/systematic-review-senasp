"""Trilhas de navegação (`p.trilha`): cada parte escrita para pessoas começa com maiúscula; partes que são valores
(códigos, números, nomes vindos do banco) ficam como estão. E o modelo de planilha do professor aparece como "modelo padrão"."""
import pathlib
import re

RAIZ = pathlib.Path(__file__).resolve().parent.parent / "painel" / "templates"


def test_partes_fixas_da_trilha_com_maiuscula():
    erradas = []
    for arq in sorted(RAIZ.glob("*.html")):
        for linha in re.findall(r'<p class="trilha">(.*?)</p>', arq.read_text(encoding="utf-8")):
            sem_marcas = re.sub(r"\{\{.*?\}\}", "", re.sub(r"<[^>]+>", "", linha))      # textos de link incluídos
            for parte in sem_marcas.split("›")[1:]:
                parte = parte.strip()
                if parte and parte[0].isalpha() and not parte[0].isupper():
                    erradas.append((arq.name, parte))
    assert erradas == []


def test_textos_exatos():
    t = {a.name: a.read_text(encoding="utf-8") for a in RAIZ.glob("*.html")}
    assert '<p class="trilha"><a href="/literatura">Literatura</a> › Artigos</p>' in t["artigos.html"]
    assert '<p class="trilha"><a href="/execucoes">Execuções</a> › Comparar</p>' in t["comparar.html"]
    assert "</a> › Obras</p>" in t["observatorio_obras.html"]
    assert '<p class="trilha"><a href="/literatura">Literatura</a> › Referências</p>' in t["referencias.html"]


def test_sem_professor_na_tela():
    for arq in RAIZ.glob("*.html"):
        texto = re.sub(r'href="[^"]*"', "", arq.read_text(encoding="utf-8"))
        assert "professor" not in texto.lower(), arq.name


def test_trilhas_dos_itens():
    t = {a.name: a.read_text(encoding="utf-8") for a in RAIZ.glob("*.html")}
    assert '<a href="/literatura/artigos">Artigos</a> › Nº {{ a.artigo_id }}' in t["_triagem_artigo.html"]
    assert "› Nº {{ a.achado_id }}" in t["_triagem_achado.html"]
    assert '<a href="/chamadas">Chamadas</a> › Nº {{ c.chamada_id }}</p>' in t["chamada.html"]
