"""Linha de apoio de cada pagina: o p.sub tem ate 40 palavras. Nas sete linhas que passavam disso, a primeira frase fica como linha de
apoio e o resto vai, sem mudar uma palavra, para um details "Como ler esta pagina", recolhido, logo abaixo. Cada pagina tem um so h1 e
nenhum salto de nivel de titulo."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador, PAGINAS  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATES = RAIZ / "painel" / "templates"

# (template, primeira frase, resto) do texto de hoje, com os espacos normalizados; a ordem e a do arquivo
DIVIDIDOS = [
    ('solucoes.html', 'Uma lista, feita por você, de sistemas de IA de segurança pública que você sabe que existem.',
     'A tela mostra, para cada um, <strong>até onde a coleta o levou</strong>: apareceu nos resultados da busca? Está no texto de alguma página baixada? Algum achado o cita? É a medida de revocação da coleta web. Nada aqui grava dados.'),
    ('buscar_texto.html', 'Procura um nome ou uma frase em <strong>todo o texto extraído</strong> das páginas já baixadas, e não só na evidência dos achados.',
     'É assim que se descobre se o nome de uma solução aparece em alguma página, mesmo quando o classificador a descreveu sem citar o nome. Sem acento e sem diferença entre maiúsculas e minúsculas. Nada aqui grava dados e nenhuma busca na internet é feita.'),
    ('referencias.html', 'As referências da busca de literatura do banco vies: as páginas da busca web e os artigos do Scholar achados pelas consultas dos conjuntos, nas colunas do modelo de referências.',
     'O tipo de fonte, o país/escopo, os tópicos, o recorte (viés algorítmico ou aplicações tecnológicas) e o local vêm da triagem do modelo (vazios até ela); a prioridade, o status e as notas, do preenchimento da planilha.'),
    ('triagem_escopo.html', 'O modelo de linguagem leu o título e o resumo de cada item coletado e disse se ele serve ao escopo da pesquisa.',
     'Esta página usa as respostas para ajustar as <strong>consultas</strong>: quais termos trazem ruído, de que áreas ele vem e quais palavras negativas poderiam ser acrescentadas sem perder item bom. Nada aqui grava ou apaga dados.'),
    ('analises.html', 'A busca de viés algorítmico em números: quem trouxe cada item, quanto o modelo julgou pertinente, de que tipo, sobre quais eixos e tópicos, de quando e de onde.',
     'Os números descrevem o corpus recuperado por estas buscas (consultas escritas em português, nestas fontes), não a literatura em geral. Cada título diz a conclusão; a gaveta <em>De onde vêm estes números</em> traz os números exatos.'),
    ('analises.html', 'Os números do plano de análise de dados, traduzidos em gráficos.',
     'Cada título diz a conclusão; a gaveta <em>De onde vêm estes números</em> traz os números exatos para quem precisa citá-los. Clique em uma barra ou quadrado para ver os registros que a formam.'),
    ('classificadores.html', 'Dois modelos de linguagem leram as mesmas páginas e chegaram às mesmas conclusões?',
     'Escolha duas execuções do comando <code>classificar</code>; o painel compara só as páginas que as duas classificaram (mesma URL e mesma UF). Não importa se a execução está dentro ou fora do relatório.')
]
PADRAO = re.compile(r'<p class="sub">(.*?)</p>\n<details class="como-ler-pagina"><summary>Entenda esta página</summary><p>(.*?)</p></details>', re.S)


def _normal(s):
    return " ".join(s.split())


@pytest.mark.parametrize("template", sorted({d[0] for d in DIVIDIDOS}))
def test_primeira_frase_na_linha_e_o_resto_no_details_sem_mudar_palavra(template):
    esperado = [(p, r) for t, p, r in DIVIDIDOS if t == template]
    achado = [(_normal(a), _normal(b)) for a, b in PADRAO.findall((TEMPLATES / template).read_text(encoding="utf-8"))]
    assert achado == esperado


def test_details_recolhido_e_com_estilo():
    for t in {d[0] for d in DIVIDIDOS}:
        assert '<details class="como-ler-pagina" open' not in (TEMPLATES / t).read_text(encoding="utf-8")
    css = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    assert "details.como-ler-pagina > summary {" in css and "details.como-ler-pagina > p {" in css


MEDIR = """() => {
  const subs = [...document.querySelectorAll('main p.sub')].filter(e => e.offsetParent !== null)
    .map(e => e.innerText.trim().split(/\\s+/).filter(Boolean).length);
  const niveis = [...document.querySelectorAll('main h1, main h2, main h3, main h4, main h5, main h6')]
    .filter(e => e.offsetParent !== null).map(e => +e.tagName[1]);
  let saltos = 0; for (let i = 1; i < niveis.length; i++) if (niveis[i] > niveis[i - 1] + 1) saltos++;
  return { subs, h1: document.querySelectorAll('h1').length, saltos };
}"""


@pytest.fixture(scope="module")
def medidas(navegador):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    saida = {}
    for caminho in PAGINAS:
        assert pg.goto(base + caminho, wait_until="networkidle").status == 200, caminho
        saida[caminho] = pg.evaluate(MEDIR)
    ctx.close()
    return saida


def test_linha_de_apoio_com_ate_40_palavras(medidas):
    assert {k: m["subs"] for k, m in medidas.items() if any(n > 40 for n in m["subs"])} == {}


def test_um_h1_por_pagina(medidas):
    assert {k: m["h1"] for k, m in medidas.items() if m["h1"] != 1} == {}
