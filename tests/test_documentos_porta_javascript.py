"""Porta de JavaScript: uma página mínima que só diz "Carregando..." ou pede para ativar o JavaScript, sem metadados de
artigo, é bloqueio (o conteúdo só existe para quem roda o script), não "sem PDF na página"."""
import pytest

import dominio.documentos_crawler as DC
from dominio.documentos_crawler import e_pagina_de_desafio, e_porta_de_javascript
from test_documentos_crawler import B, OK_PDF, _html, _obter, amb  # noqa: F401

RSD = ('<html><head><script src="/app.js"></script></head><body><div id="app"><p>Carregando...</p>'
       '<p>Carregando... / Loading...</p></div></body></html>')


def _texto(n):
    return "x" * n


@pytest.mark.parametrize("html, porta", [
    (RSD, True),                                                                # o caso real (RSD)
    ("<p>Loading...</p>", True),
    ("<p>LOADING...</p>", True),                                                # sem diferença de maiúsculas
    ("<p>Carregando…</p>", True),                                               # reticências de um caractere
    ("<p>Please enable JavaScript to continue.</p>", True),
    ("<p>Ative o JavaScript para continuar.</p>", True),
    ("<p>Habilite o JavaScript.</p>", True),
    ("<p>JavaScript is required.</p>", True),
    ("<p>This site requires JavaScript.</p>", True),
    ("<script>var t = 'Loading...';</script><div id=app></div>", False),        # frase só dentro de script não conta
    ('<div title="Loading...">x</div>', False),                                 # nem em atributo
    ("<!-- Loading... --><div id=app></div>", False),                           # nem em comentário
    ("<noscript>" + _texto(5000) + " enable javascript</noscript><p>Carregando</p>", True),  # noscript não conta no tamanho
    ("<p>Carregando</p>", False),                                               # sem as reticências: não é a frase
    ("<p>resumo curto</p>", False),                                             # página curta sem frase
    ("<p>Loading...</p><p>" + _texto(200 - len("Loading... ")) + "</p>", True), # 200 caracteres visíveis
    ("<p>Loading...</p><p>" + _texto(201 - len("Loading... ")) + "</p>", False),  # 201: tem conteúdo
    ("<p>Loading...</p>\n\n\t   <p>" + _texto(189) + "</p>", True),             # espaços, tabs e quebras contam como um espaço
    ("<p>Loading...\n\t\t   </p>  <p>  " + _texto(190) + "  </p>", False),       # 201 depois de colapsar
    ('<meta name="citation_title" content="T"><p>Loading...</p>', False),      # metadados de artigo: não é porta
    ("<style>" + _texto(5000) + "</style><p>Loading...</p>", True),             # estilo não conta no tamanho
    ("<style>/* Loading... */</style><p>resumo curto</p>", False),              # frase só no estilo não conta
    ("<noscript>Ative o JavaScript</noscript><p>Resumo curto do artigo.</p>", True),  # pede JavaScript e quase não tem texto: porta
    ("<noscript>enable\n   javascript</noscript><p>x</p>", True),               # espaços da frase colapsados também no noscript
    ("<noscript>Ative o\tJavaScript</noscript><p>x</p>", True),
    ("<p>enable\n\n javascript</p>", True),                                     # e no texto visível
    ("<p>enable\u00a0javascript</p>", True),                                     # espaço não separável conta como espaço
    ("<p>Loading...</p><!-- " + _texto(5000) + " -->", True),                   # comentário não conta
    ("", False), (None, False), (b"<p>Loading...</p>", False),
])
def test_porta_de_javascript(html, porta):
    assert e_porta_de_javascript(html) is porta


def test_constantes():
    assert DC.MAX_TEXTO_PORTA_JS == 200
    assert DC.FRASES_PORTA_JS == ("carregando...", "carregando…", "loading...", "loading…", "enable javascript",
                                  "ative o javascript", "habilite o javascript", "javascript is required",
                                  "requires javascript")


def test_porta_e_desafio():
    assert e_pagina_de_desafio(RSD) is True
    assert e_pagina_de_desafio("<p>resumo curto</p>") is False


def test_desafio_usa_a_porta_e_a_porta_usa_os_metadados(monkeypatch):
    """Reuso, não cópia: e_pagina_de_desafio consulta e_porta_de_javascript, que consulta tem_metadados_de_artigo."""
    vistos = []
    monkeypatch.setattr(DC, "e_porta_de_javascript", lambda h: vistos.append(h) or True)
    assert DC.e_pagina_de_desafio("<p>qualquer</p>") is True and vistos == ["<p>qualquer</p>"]
    monkeypatch.undo()
    monkeypatch.setattr(DC, "tem_metadados_de_artigo", lambda h: True)
    assert DC.e_porta_de_javascript(RSD) is False


def test_crawler_para_na_porta(amb):  # noqa: F811
    r, f = _obter(amb, {f"{B}/artigo/1": (200, "text/html", RSD.encode(), False, None), f"{B}/a.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and f.pedidos == [f"{B}/artigo/1"]


def test_pagina_curta_sem_frase_continua_sem_texto(amb):  # noqa: F811
    r, f = _obter(amb, {f"{B}/artigo/1": _html("<p>resumo curto</p>")})
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}]



def test_candidato_que_e_porta_bloqueia_e_nao_tenta_o_proximo(amb):  # noqa: F811
    r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a><a href="/b.pdf">PDF</a>'),
                        f"{B}/a.pdf": (200, "text/html", RSD.encode(), False, None), f"{B}/b.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and f.pedidos[1:] == [f"{B}/a.pdf"]
