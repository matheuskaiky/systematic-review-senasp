"""Tabelas acessiveis: todo cabecalho de coluna tem texto (a coluna de acao, so para leitor de tela) e todo contêiner que rola uma tabela
e uma regiao que o teclado alcanca, com o nome do titulo da secao ou da pagina, sem dois nomes iguais na mesma pagina."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador, PAGINAS  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATES = RAIZ / "painel" / "templates"


@pytest.mark.parametrize("template, trecho", [
    ("achados.html", '<th>Verificação</th><th><span class="so-leitor">Ação</span></th>'),
    ("artigos.html", '<th>Triagem LLM</th><th><span class="so-leitor">Ação</span></th>'),
    ("comparar.html", '<thead><tr><th><span class="so-leitor">Etapa</span></th><th class="num">'),
    ("comparar.html", '<th>Em B</th><th><span class="so-leitor">Mudança</span></th>'),
])
def test_coluna_sem_rotulo_visivel_tem_texto_para_leitor(template, trecho):
    assert trecho in (TEMPLATES / template).read_text(encoding="utf-8")


def test_nenhum_cabecalho_vazio_nos_templates():
    import re
    vazios = [(f.name, m.group(0)) for f in sorted(TEMPLATES.glob("*.html"))
              for m in re.finditer(r"<th[^>]*></th>", f.read_text(encoding="utf-8"))]
    assert vazios == []


MEDIR = """() => {
  const vis = e => e.offsetParent !== null;
  const regioes = [...document.querySelectorAll('.tabela-rolavel')].filter(vis)
    .map(c => ({ tab: c.getAttribute('tabindex'), papel: c.getAttribute('role'), nome: (c.getAttribute('aria-label') || '').trim() }));
  const th_vazio = [...document.querySelectorAll('th')].filter(vis).filter(t => !t.textContent.trim() && !(t.getAttribute('aria-label') || '').trim()).length;
  return { regioes, th_vazio };
}"""


@pytest.fixture(scope="module")
def medidas(navegador):  # noqa: F811
    chromium, base, cookies = navegador
    saida = {}
    for largura in (1440, 390):
        ctx = chromium.new_context(viewport={"width": largura, "height": 900})
        ctx.add_cookies(cookies)
        pg = ctx.new_page()
        for caminho in PAGINAS:
            assert pg.goto(base + caminho, wait_until="networkidle").status == 200, caminho
            saida[(largura, caminho)] = pg.evaluate(MEDIR)
        ctx.close()
    return saida


def test_ha_tabelas_para_medir(medidas):
    assert sum(len(m["regioes"]) for m in medidas.values()) >= 30


def test_todo_conteiner_que_rola_e_regiao_com_nome(medidas):
    ruins = {k: m["regioes"] for k, m in medidas.items()
             if any(r["tab"] != "0" or r["papel"] != "region" or not r["nome"] for r in m["regioes"])}
    assert ruins == {}


def test_nomes_de_regiao_unicos_na_pagina(medidas):
    assert {k: [r["nome"] for r in m["regioes"]] for k, m in medidas.items()
            if len({r["nome"] for r in m["regioes"]}) != len(m["regioes"])} == {}


def test_nenhum_cabecalho_sem_texto(medidas):
    assert {k: m["th_vazio"] for k, m in medidas.items() if m["th_vazio"]} == {}
