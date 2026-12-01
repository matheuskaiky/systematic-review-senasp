"""Detalhe do achado, a evidencia primeiro: o cabecalho (tecnologia e local), depois a evidencia (trecho citado, a fonte com o link,
o aviso e o texto enviado), depois a solucao nomeada e os detalhes tecnicos recolhidos. "Evidencia nao localizada" aparece uma vez
so, num unico aviso que tambem diz por que o texto falta. Os atalhos ficam num details fechado, e o painel de decisao cabe sem
rolagem interna a 1440 x 900."""
import re
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from markupsafe import escape

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo, _app  # noqa: E402,F401
from test_alvos_minimos import navegador  # noqa: E402,F401
from test_textos_sem_detalhes_tecnicos import _cliente, _texto, _texto_ausente, _achado_com_pagina  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
MODELO = RAIZ / "painel" / "templates" / "_triagem_achado.html"
AVISO = '<div class="aviso aviso-forte"><strong>Evidência não localizada no texto enviado.</strong>'


@pytest.fixture
def cli(demo, tmp_path):  # noqa: F811
    banco, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco, copia)
    app, _ = _app(copia, raw, tmp_path)
    return TestClient(app), sqlite3.connect(copia)


def _um(con, sql):
    return con.execute(sql).fetchone()


@pytest.mark.parametrize("com_nome", [True, False])
def test_ordem_cabecalho_evidencia_fonte_solucao_detalhes(cli, com_nome):
    c, con = cli
    cond = "TRIM(COALESCE(nome_solucao,''))<>''" if com_nome else "TRIM(COALESCE(nome_solucao,''))=''"
    aid = _um(con, f"SELECT achado_id FROM achados WHERE {cond} ORDER BY achado_id LIMIT 1")[0]
    h = c.get(f"/achados/{aid}").text
    corpo = h[h.index('<div class="leitura-corpo">'):h.index("</article>", h.index('<div class="leitura-corpo">'))]
    solucao = 'class="solucao-destaque"' if com_nome else 'class="sem-nome-dica"'
    marcos = ("<h1>", "<h2>Evidência no texto</h2>", 'class="trecho citado"', '<p class="fonte-evidencia">Fonte: ', solucao,
              '<details class="detalhes-tecnicos">')
    assert [x for x in marcos if x not in corpo] == []
    pos = [corpo.index(x) for x in marcos]
    assert pos == sorted(pos)


def test_fonte_com_o_link_na_evidencia_e_fora_da_ficha(cli):
    c, con = cli
    aid, url = _um(con, "SELECT a.achado_id, u.url_original FROM achados a JOIN classificacoes k ON k.classificacao_id=a.classificacao_id "
                        "JOIN urls u ON u.url_id=k.url_id ORDER BY a.achado_id LIMIT 1")
    h = c.get(f"/achados/{aid}").text
    assert (f'<p class="fonte-evidencia">Fonte: <a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(url)}</a>') in h
    assert "<dt>Fonte</dt>" not in h
    assert h.count(f'>{escape(url)}</a>') == 1


def test_evidencia_nao_localizada_uma_vez_so(cli):
    c, con = cli
    ruim = _um(con, "SELECT achado_id FROM achados WHERE evidencia_confere=0 ORDER BY achado_id LIMIT 1")[0]
    h = c.get(f"/achados/{ruim}").text
    assert AVISO in h
    assert _texto(h).count("Evidência não localizada") == 1
    assert 'class="selo alerta">Evidência não localizada' not in h


def test_evidencia_que_confere_mantem_o_selo(cli):
    c, con = cli
    ok = _um(con, """SELECT a.achado_id FROM achados a JOIN classificacoes k ON k.classificacao_id=a.classificacao_id
                     WHERE a.evidencia_confere=1 AND k.origem_texto='pagina' ORDER BY a.achado_id LIMIT 1""")[0]
    h = c.get(f"/achados/{ok}").text
    assert '<span class="selo ok">Evidência confere</span>' in h and "Evidência não localizada" not in _texto(h)


@pytest.mark.parametrize("quem, motivo", [
    ("com_detalhes", "O arquivo do texto extraído não foi encontrado em data/raw."),
    ("sem_detalhes", "O texto extraído desta página não está disponível aqui."),
])
def test_texto_ausente_vira_parte_do_mesmo_aviso(tmp_path, demo, quem, motivo):  # noqa: F811
    cli = _cliente(tmp_path, demo, quem, base="demo", preparo=_texto_ausente)
    h = cli.get(f"/achados/{_achado_com_pagina(tmp_path / 'b.db')}").text
    m = re.search(re.escape(AVISO) + r"(.*?)</div>", h, re.S)
    assert m and " ".join(m.group(1).split()) == f"{motivo} Nenhum trecho parecido foi encontrado."
    t = _texto(h)
    assert t.count("Evidência não localizada") == 1 and t.count(motivo) == 1


def test_atalhos_num_details_fechado():
    t = MODELO.read_text(encoding="utf-8")
    assert '<details class="cartao atalhos"><summary>Atalhos de teclado</summary>' in t
    assert "<h3>Atalhos</h3>" not in t
    assert "<p><kbd>1</kbd>–<kbd>{{ status_opcoes|length }}</kbd> status · <kbd>d</kbd> descartar · <kbd>n</kbd> pular · <kbd>u</kbd> desfazer · <kbd>e</kbd> ir à evidência</p>" in t


MEDIR = """() => { const d = document.querySelector('aside.decisao');
  return { sh: d.scrollHeight, ch: d.clientHeight, aberto: (d.querySelector('details.atalhos') || { open: 'ausente' }).open,
           linhas: [...d.querySelectorAll('.btn-decisao')].map(b => Math.round(b.getBoundingClientRect().height)) }; }"""


@pytest.mark.parametrize("qual", ["verificado", "pendente"])
def test_painel_de_decisao_cabe_sem_rolagem(navegador, demo, qual):  # noqa: F811
    chromium, base, cookies = navegador
    con = sqlite3.connect(demo[0])
    if qual == "verificado":
        aid = _um(con, "SELECT achado_id FROM achados WHERE verificado=1 ORDER BY achado_id LIMIT 1")[0]
    else:
        aid = _um(con, "SELECT achado_id FROM v_achados_revisao WHERE achado_id IN (SELECT achado_id FROM achados WHERE verificado=0) "
                       "ORDER BY achado_id LIMIT 1")[0]
    con.close()
    ctx = chromium.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(f"{base}/achados/{aid}?fila=1", wait_until="networkidle").status == 200
    m = pg.evaluate(MEDIR)
    ctx.close()
    assert m["aberto"] is False and len(m["linhas"]) == 7 and all(40 <= x <= 44 for x in m["linhas"])
    assert m["sh"] <= m["ch"], m


TELA = """() => { const p = document.querySelector('p.fonte-evidencia');
  return { pagina: document.documentElement.scrollWidth <= window.innerWidth, fonte: !!p && p.scrollWidth <= p.clientWidth }; }"""


@pytest.mark.parametrize("qual", ["confere", "nao_confere", "verificado"])
def test_celular_sem_rolagem_lateral_e_fonte_quebrando_a_linha(navegador, demo, qual):  # noqa: F811
    chromium, base, cookies = navegador
    con = sqlite3.connect(demo[0])
    sql = {"confere": "SELECT MIN(achado_id) FROM achados WHERE evidencia_confere=1",
           "nao_confere": "SELECT MIN(achado_id) FROM achados WHERE evidencia_confere=0",
           "verificado": "SELECT MIN(achado_id) FROM achados WHERE verificado=1"}[qual]
    aid = _um(con, sql)[0]
    con.close()
    ctx = chromium.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(f"{base}/achados/{aid}?fila=1", wait_until="networkidle").status == 200
    m = pg.evaluate(TELA)
    ctx.close()
    assert m == {"pagina": True, "fonte": True}, m
