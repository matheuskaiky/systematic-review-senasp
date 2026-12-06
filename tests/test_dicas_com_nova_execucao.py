"""Dicas `python main.py ...` do painel que já têm alternativa no próprio painel: cada uma termina oferecendo a Nova execução
(aba Busca de artigos ou Triagem), só no banco em que a execução paga existe e para quem pode abrir a página."""
import re
import sqlite3
from pathlib import Path

import pytest

from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401
from test_formulario_triagem_painel import TRIAGEM

RAIZ = Path(__file__).resolve().parent.parent
T = RAIZ / "painel" / "templates"
BUSCA = ' No painel, use <a href="/execucoes-pagas/nova?aba=busca">Nova execução</a>.'
TRIAGEM_TXT = ' No painel, use <a href="/execucoes-pagas/nova?aba=triagem">Nova execução, aba Triagem</a>.'
IMPORT = '{% import "_nova_execucao.html" as nv with context %}'
CHAMADA = '{{{{ nv.alternativa("{}") }}}}</p>'

# (arquivo, trecho exato logo antes da chamada, aba)
PONTOS = [
    ("artigos.html", 'Rode <code>python main.py academico --termos T01 --paginas 1{{ ctx.banco|sufixo_banco }}</code>.', "busca"),
    ("artigos.html", '{% else %}<p class="vazio">Ainda não há artigos.', "busca"),
    ("literatura.html", 'use <code>python main.py manual-modelo{{ ctx.banco|sufixo_banco }}</code> para as bases manuais.', "busca"),
    ("literatura.html", '{% else %}<p class="vazio">Ainda não há artigos.', "busca"),
    ("triagem_vazia.html", 'Ainda não há artigos. Rode <code>python main.py academico --termos T01 --paginas 1{{ ctx.banco|sufixo_banco }}</code>.', "busca"),
    ("triagem_vazia.html", '{% else %}<p class="vazio">Ainda não há artigos.', "busca"),
    ("geral.html", 'Nenhuma execução registrada ainda. Rode <code>{{ b.comando_inicial }}</code>.', "busca"),
    ("triagem_escopo.html", '--amostra 40 --estimar{{ ctx.banco|sufixo_banco }}</code>.', "triagem"),
    ("triagem_escopo.html", '{% endif %}. Use a outra aba.', "triagem"),
    ("triagem_escopo.html", 'esta página passa a mostrar os resultados.', "triagem"),
]


def _fonte(nome):
    return (T / nome).read_text(encoding="utf-8")


# ---------------------------------------------------------------- o macro
def test_macro_exato():
    assert _fonte("_nova_execucao.html") == (
        '{# Alternativa no painel para uma dica "python main.py ...": a Nova execução, na aba pedida, só onde a execução paga existe\n'
        '   e para quem pode abrir a página; a aba Triagem só quando a triagem pelo painel está configurada. #}\n'
        '{% macro alternativa(aba) -%}\n'
        '{% if ctx.tem_execucao_paga() and pode_seguir("/execucoes-pagas/nova?aba=" ~ aba) and (aba == "busca" or ctx.opcoes_triagem) %}'
        ' No painel, use <a href="/execucoes-pagas/nova?aba={{ aba }}">Nova execução{% if aba == "triagem" %}, aba Triagem{% endif %}</a>.'
        '{% endif %}\n'
        '{%- endmacro %}\n')


# ---------------------------------------------------------------- os pontos
@pytest.mark.parametrize("arquivo", sorted({p[0] for p in PONTOS}))
def test_cada_modelo_importa_o_macro_uma_vez(arquivo):
    assert _fonte(arquivo).count(IMPORT) == 1


@pytest.mark.parametrize("arquivo, antes, aba", [p for p in PONTOS if p[2]], ids=lambda v: str(v)[:40])
def test_cada_dica_termina_com_a_alternativa(arquivo, antes, aba):
    assert _fonte(arquivo).count(antes + CHAMADA.format(aba)) == 1


def test_o_ramo_sem_custos_da_triagem_vazia_tambem_oferece():
    t = _fonte("triagem_escopo.html")
    assert '{% else %}' + CHAMADA.format("triagem") + '{% endif %}' in t


def test_onze_chamadas_no_total():
    total = sum(_fonte(n).count("nv.alternativa(") for n in sorted({p[0] for p in PONTOS}))
    assert total == 11


# ---------------------------------------------------------------- nas páginas
def _vazio(copia):
    c = sqlite3.connect(copia)
    for tabela in ("artigos", "triagem_escopo"):
        try:
            c.execute(f"DELETE FROM {tabela}")
        except sqlite3.OperationalError:
            pass
    c.commit()
    c.close()


@pytest.mark.parametrize("rota, texto", [
    ("/literatura", BUSCA), ("/literatura/artigos", BUSCA), ("/literatura/triagem", BUSCA), ("/triagem-escopo", TRIAGEM_TXT),
])
@pytest.mark.parametrize("login", ["maria", "rui"])
def test_paginas_vazias_oferecem_a_nova_execucao(demo, tmp_path, rota, texto, login):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, triagem=TRIAGEM)
    _vazio(copia)
    _entrar(cli, login)
    r = cli.get(rota)
    assert r.status_code == 200, rota
    assert r.text.count(texto) >= 1, (rota, login)


def test_sem_configuracao_de_triagem_so_a_busca(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)          # sem opções de triagem
    _vazio(copia)
    _entrar(cli, "maria")
    assert TRIAGEM_TXT not in cli.get("/triagem-escopo").text
    assert BUSCA in cli.get("/literatura").text


def test_sem_execucao_paga_nada(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, config=None, triagem=TRIAGEM)
    _vazio(copia)
    _entrar(cli, "maria")
    for rota in ("/literatura", "/literatura/artigos", "/literatura/triagem", "/triagem-escopo"):
        t = cli.get(rota).text
        assert "No painel, use" not in t and 'href="/execucoes-pagas/nova' not in t, rota


def test_sem_login_nada(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, autenticacao=False, triagem=TRIAGEM)
    _vazio(copia)
    for rota in ("/literatura", "/literatura/artigos", "/literatura/triagem", "/triagem-escopo"):
        assert "No painel, use" not in cli.get(rota).text, rota
