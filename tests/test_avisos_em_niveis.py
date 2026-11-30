"""Avisos em niveis: o aviso simples (.aviso) e informacao, em cinza e sem cor de estado; o ambar fica so para atencao (.aviso-forte,
.aviso-lista), e o vermelho para erro e recusa. Os avisos que protegem o metodo continuam em atencao: a quarentena das listas, a evidencia
nao localizada, o preenchimento pelo modelo, os resultados ainda nao divulgados, a divulgacao nao configurada e a falta de administrador; o
erro ao restaurar um grupo tambem."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel_acessibilidade import _hex, _temas, contraste  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATES = RAIZ / "painel" / "templates"

ATENCAO = [  # (template, a abertura exata do aviso)
    ("artigos.html", '<p class="aviso aviso-forte" role="status"><strong class="em-linha">{{ fmt.numero(res.ocultos_llm) }}</strong>'),
    ("literatura.html", '<p class="aviso aviso-forte" role="status">'),
    ("triagem_escopo.html", '<p class="aviso aviso-forte" role="status"><strong class="em-linha">{{ fmt.numero(res.ocultos) }}</strong>'),
    ("matriz_celula.html", '<p class="aviso aviso-forte" role="status">A evidência citada pelo modelo não foi localizada'),
    ("matriz.html", '<p class="aviso aviso-forte" role="status">Preenchido pelo modelo a partir do texto do artigo'),
    ("buscar_texto.html", '<div class="aviso aviso-forte" role="status">Resultados automatizados ainda não divulgados.</div>'),
    ("prisma.html", '<div class="aviso aviso-forte" role="status">'),
    ("prisma_vies.html", '<div class="aviso aviso-forte" role="status">'),
    ("admin_divulgacao.html", '<p class="aviso aviso-forte">'),
    ("entrar.html", '<div class="aviso aviso-forte" role="status"><strong>Nenhum administrador cadastrado.</strong>'),
    ("admin_grupo_restaurar.html", '<p class="aviso aviso-forte" role="status">{{ comp.erros[0] }}</p>'),
]


def css():
    return " ".join((RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8").split())


def regra(texto, seletor):
    m = re.search(r"(?:^|\}|\*/)\s*" + re.escape(seletor) + r" \{([^}]*)\}", texto)
    assert m, seletor
    return m.group(1)


@pytest.mark.parametrize("template, abertura", ATENCAO)
def test_avisos_de_atencao_nos_templates(template, abertura):
    assert abertura in (TEMPLATES / template).read_text(encoding="utf-8")


def test_aviso_simples_e_informacao():
    r = regra(css(), ".aviso")
    assert "--av-solido: var(--texto-mutado)" in r and "--av-fundo: var(--superficie-subtil)" in r and "--av-borda: var(--borda)" in r


def test_ambar_so_para_atencao():
    c = css()
    r = regra(c, ".aviso-lista, .aviso.aviso-forte")
    assert "--av-fundo: var(--alerta-fundo)" in r and "--av-solido: var(--duvida)" in r
    assert ".aviso.aviso " not in c and ".aviso.aviso," not in c and ".aviso.aviso{" not in c


@pytest.mark.parametrize("indice", [0, 1])
@pytest.mark.parametrize("frente, fundo, minimo", [("--texto", "--superficie-subtil", 4.5), ("--texto-mutado", "--superficie-subtil", 3),
                                                    ("--texto", "--alerta-fundo", 4.5)])
def test_contraste_de_cada_nivel(indice, frente, fundo, minimo):
    tema = _temas()[indice]
    assert contraste(_hex(f"var({frente})", tema["tokens"]), _hex(f"var({fundo})", tema["tokens"])) >= minimo
