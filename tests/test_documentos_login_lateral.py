"""Login só é bloqueio quando o formulário de senha é o conteúdo da página: uma página com metadados de artigo
(citation_title, citation_pdf_url, citation_doi, DC.title) e um formulário de entrada na barra lateral ou no cabeçalho
é página pública de artigo, e o crawler segue para o PDF."""
import pytest

from dominio.documentos_crawler import e_pagina_de_login, tem_metadados_de_artigo
from test_documentos_crawler import B, OK_PDF, _html, _obter, amb  # noqa: F401

SENHA = '<form class="login-lateral"><input type="text" name="u"><input type="password" name="p"></form>'


@pytest.mark.parametrize("html, artigo", [
    ('<meta name="citation_title" content="Viés algorítmico">', True),
    ('<meta name="citation_pdf_url" content="https://x/a.pdf">', True),
    ('<meta name="citation_doi" content="10.1/x">', True),
    ('<meta name="DC.title" content="T">', True),
    ('<meta name="dc.title" content="T">', True),
    ('<meta content="T" name="citation_title">', True),                       # ordem dos atributos
    ("<meta name='citation_title' content='T'>", True),                       # aspas simples
    ('<meta NAME="CITATION_TITLE" CONTENT="T">', True),                       # maiúsculas no nome e no valor
    ('<meta name=" citation_title " content="T">', True),                     # espaços nas pontas do nome
    ('<meta name="citation_title" content="">', False),                       # conteúdo vazio não é artigo
    ('<meta name="citation_title" content="   ">', False),
    ('<meta name="citation_title">', False),                                  # sem conteúdo
    ('<!-- <meta name="citation_title" content="T"> -->', False),             # dentro de comentário
    ('<meta name="description" content="T">', False),
    ('<meta property="citation_title" content="T">', False),                  # só o atributo name conta
    ('<p>citation_title</p>', False),
    ("", False), (None, False), (b'<meta name="citation_title" content="T">', False),
    ('<meta name="citation_author" content="A">', False),                     # só os quatro nomes da lista
    ('<meta name="citation_title_x" content="T">', False),
    ('<meta name="dc.titles" content="T">', False),
    ("<meta name=citation_title content=T>", True),                           # valores sem aspas
    ('<meta name="citation_title" content="T"/>', True),                      # tag autofechada
    ('<meta name="citation_title" content="T"', False),                       # tag cortada no fim: nada, sem exceção
    ('<meta name="citation_title" content=T x=">', False),
    ('<meta name="description" name="citation_title" content="T">', False),   # atributo repetido: vale o primeiro
    ('<meta name="citation_title" content="" content="T">', False),
    ('<meta name="citation_title" name="description" content="T">', True),
    ("<<meta name='citation_title' content='T'><<<>>", True),                 # lixo em volta não derruba
])
def test_metadados_de_artigo(html, artigo):
    assert tem_metadados_de_artigo(html) is artigo


@pytest.mark.parametrize("html, login", [
    (SENHA, True),                                                             # só o formulário: login
    ('<meta name="citation_title" content="T">' + SENHA, False),              # artigo com login lateral
    ('<meta name="DC.title" content="T"><header>' + SENHA + "</header>", False),
    ('<meta name="citation_title" content="">' + SENHA, True),                # metadado vazio não salva
    ('<!-- <meta name="citation_title" content="T"> -->' + SENHA, True),
    ('<meta name="description" content="T">' + SENHA, True),
    ('<meta name="citation_title" content="T"><p>sem senha</p>', False),
])
def test_login_so_sem_metadados_de_artigo(html, login):
    assert e_pagina_de_login(html) is login


def test_login_usa_a_regra_dos_metadados(monkeypatch):
    """Reuso, não cópia: e_pagina_de_login consulta tem_metadados_de_artigo do mesmo módulo."""
    import dominio.documentos_crawler as DC
    vistos = []
    monkeypatch.setattr(DC, "tem_metadados_de_artigo", lambda h: vistos.append(h) or True)
    assert DC.e_pagina_de_login(SENHA) is False and vistos == [SENHA]


def test_pagina_de_artigo_com_login_lateral_chega_ao_pdf(amb):  # noqa: F811
    pagina = _html('<meta name="citation_title" content="T">' + SENHA + '<a href="/a.pdf">PDF</a>')
    r, f = _obter(amb, {f"{B}/artigo/1": pagina, f"{B}/a.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [f"{B}/artigo/1", f"{B}/a.pdf"]


def test_pagina_sem_metadados_com_senha_continua_login(amb):  # noqa: F811
    r, f = _obter(amb, {f"{B}/artigo/1": _html(SENHA + '<a href="/a.pdf">PDF</a>'), f"{B}/a.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_login"}] and f.pedidos == [f"{B}/artigo/1"]


def test_candidato_que_e_pagina_de_artigo_com_login_lateral_nao_bloqueia(amb):  # noqa: F811
    """O link candidato abre outra página de artigo (com login lateral): não é bloqueio; o crawler tenta o próximo."""
    outra = _html('<meta name="citation_title" content="T">' + SENHA)
    r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a><a href="/b.pdf">PDF</a>'),
                        f"{B}/a.pdf": outra, f"{B}/b.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos[1:] == [f"{B}/a.pdf", f"{B}/b.pdf"]



@pytest.mark.parametrize("onde", ["artigo", "candidato"])
def test_desafio_com_metadados_continua_bloqueio(amb, onde):  # noqa: F811
    """Decisão 67: metadados de artigo nunca liberam um desafio anti-robô, na página do artigo nem num candidato."""
    desafio = '<meta name="citation_title" content="T"><title>Just a moment...</title>'
    if onde == "artigo":
        r, f = _obter(amb, {f"{B}/artigo/1": _html(desafio + '<a href="/a.pdf">PDF</a>'), f"{B}/a.pdf": OK_PDF})
        assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and f.pedidos == [f"{B}/artigo/1"]
    else:
        r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a><a href="/b.pdf">PDF</a>'),
                            f"{B}/a.pdf": _html(desafio), f"{B}/b.pdf": OK_PDF})
        assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and f.pedidos[1:] == [f"{B}/a.pdf"]
