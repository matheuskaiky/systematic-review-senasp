"""Página do andamento de um pedido de execução paga: quando o pedido já tem uma execução, o link para a versão resumida
dessa execução (`/acompanhar/{run_id}`), com a mesma marcação e a mesma condição da página técnica da execução, logo
abaixo do número do pedido. Sem execução, ou para quem não pode abrir a versão resumida, a página fica como antes; a
resposta JSON do andamento não muda."""
import re
import sqlite3
from pathlib import Path

import pytest

from test_andamento_execucao_paga import CHAVES, _em_execucao, _grupo, _json, _pagina, _pedido, p  # noqa: F401
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _nunca_abre_o_data_real  # noqa: F401

TEXTO = "Ver a versão resumida desta execução"
MODELO = Path("painel/templates/execucao_paga_andamento.html")
TECNICA = Path("painel/templates/execucao.html")
LINHA_SUB = '<p class="sub">Pedido nº {{ pedido_id }}.</p>'
# `{%-` tira a quebra de linha anterior: sem o link, a página sai byte a byte como antes (sem linha em branco a mais)
LINHA_NOVA = ('{%- if run_id and pode_seguir("/acompanhar/" ~ run_id) %}<p class="ir-simples"><a href="/acompanhar/{{ run_id }}">'
              'Ver a versão resumida desta execução</a></p>{% endif %}')


def _link(run):
    return f'<p class="ir-simples"><a href="/acompanhar/{run}">{TEXTO}</a></p>'


def _conteudo(t):
    """O bloco do conteúdo da página, do título ao script do andamento, byte a byte."""
    m = re.search(r'<h1>Andamento da execução paga</h1>\n.*?<script src="/static/andamento.js" defer></script>\n', t, re.S)
    assert m, t[:2000]
    return m.group(0)


def _conteudo_sem_link(pid, estado_rotulo, custo):
    """O bloco do conteúdo como a página o mostra hoje (antes do link), com nenhuma chamada feita."""
    cartao_custo = ('<div class="kpi"><span class="kpi-valor" id="andamento-custo">US$ 0,00</span>'
                    '<span class="kpi-rotulo">Custo até agora</span></div>\n') if custo else "\n"
    return ('<h1>Andamento da execução paga</h1>\n'
            f'<p class="sub">Pedido nº {pid}.</p>\n'
            f'<div class="kpis ep-numeros" id="andamento" data-andamento-url="/execucoes-pagas/pedidos/{pid}/andamento" '
            'data-proxima-em-s="5">\n'
            f'<div class="kpi"><span class="kpi-valor" id="andamento-estado">{estado_rotulo}</span><span class="kpi-rotulo">Situação</span></div>\n'
            '<div class="kpi"><span class="kpi-valor" id="andamento-chamadas">0</span><span class="kpi-rotulo">Chamadas feitas</span></div>\n'
            '<div class="kpi"><span class="kpi-valor" id="andamento-com-erro">0</span><span class="kpi-rotulo">Chamadas com erro</span></div>\n'
            + cartao_custo +
            '<div class="kpi"><span class="kpi-valor" id="andamento-ultima">—</span><span class="kpi-rotulo">Última chamada</span></div>\n'
            '</div>\n'
            '<script src="/static/andamento.js" defer></script>\n')


def _sem_link(t):
    return TEXTO not in t and 'class="ir-simples"' not in t and 'href="/acompanhar/' not in t


# ---------------------------------------------------------------- com execução e com permissão: o link

def test_dono_com_ver_painel_ve_o_link_logo_abaixo_do_numero(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _entrar(cli, "maria")
    r = cli.get(_pagina(pid))
    assert r.status_code == 200
    assert r.text.count(_link(run)) == 1 and r.text.count(TEXTO) == 1
    esperado = _conteudo_sem_link(pid, "Em execução", custo=True).replace(
        f'<p class="sub">Pedido nº {pid}.</p>\n', f'<p class="sub">Pedido nº {pid}.</p>{_link(run)}\n')
    assert _conteudo(r.text) == esperado


@pytest.mark.parametrize("estado", ["concluido", "falhou"])
def test_link_continua_depois_de_terminada(p, estado):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    con = sqlite3.connect(copia)
    with con:
        con.execute("UPDATE pedidos_execucao_paga SET estado = ? WHERE pedido_id = ?", (estado, pid))
    con.close()
    _entrar(cli, "maria")
    assert cli.get(_pagina(pid)).text.count(_link(run)) == 1


def test_ver_chamadas_com_ver_painel_ve_o_link_do_pedido_alheio(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _entrar(cli, "auditor")                                              # ver_painel e ver_chamadas; não é o dono
    r = cli.get(_pagina(pid))
    assert r.status_code == 200 and r.text.count(_link(run)) == 1
    assert cli.get(f"/acompanhar/{run}").status_code == 200              # o destino abre para ele


def test_administrador_ve_o_link(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _entrar(cli, "chefe")
    assert cli.get(_pagina(pid)).text.count(_link(run)) == 1


# ---------------------------------------------------------------- sem execução: a página de antes

def test_sem_execucao_a_pagina_fica_como_antes(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])                                    # confirmado, ainda sem run_id
    _entrar(cli, "maria")
    antes = cli.get(_pagina(pid)).text
    assert _sem_link(antes)
    assert _conteudo(antes) == _conteudo_sem_link(pid, "Confirmada, esperando o início", custo=True)
    run = _em_execucao(copia, pid)                                        # o mesmo pedido, já com a execução: o link
    assert cli.get(_pagina(pid)).text.count(_link(run)) == 1


@pytest.mark.parametrize("vazio", ["", None], ids=["texto_vazio", "nulo"])
def test_run_id_vazio_ou_nulo_em_execucao_nao_mostra_link(p, vazio):
    """Um pedido em execução cujo run_id gravado é vazio ou nulo não tem para onde levar: a página fica como antes."""
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _entrar(cli, "maria")
    assert cli.get(_pagina(pid)).text.count(_link(run)) == 1
    con = sqlite3.connect(copia)
    with con:
        con.execute("UPDATE pedidos_execucao_paga SET run_id = ? WHERE pedido_id = ?", (vazio, pid))
    con.close()
    t = cli.get(_pagina(pid)).text
    assert _sem_link(t) and _conteudo(t) == _conteudo_sem_link(pid, "Em execução", custo=True)


# ---------------------------------------------------------------- quem não pode abrir a versão resumida

def test_dono_sem_ver_painel_nao_ve_o_link(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _entrar(cli, "maria")
    assert cli.get(_pagina(pid)).text.count(_link(run)) == 1               # com ver_painel, o link aparece
    con = sqlite3.connect(copia)                                          # o mesmo pedido passa a ser de zeca,
    with con:                                                             # que não tem nenhuma permissão
        con.execute("UPDATE pedidos_execucao_paga SET usuario_id = ?, login = 'zeca' WHERE pedido_id = ?", (ids["zeca"], pid))
    con.close()
    _entrar(cli, "zeca")
    assert cli.get(f"/acompanhar/{run}", follow_redirects=False).status_code != 200
    r = cli.get(_pagina(pid))
    assert r.status_code == 200 and _sem_link(r.text)
    assert _conteudo(r.text) == _conteudo_sem_link(pid, "Em execução", custo=True)


def test_ver_chamadas_sem_ver_painel_nao_ve_o_link(p):
    cli, contas, ids, copia = p
    _grupo(contas, "Só chamadas", {"ver_chamadas"}, "olho")
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _entrar(cli, "auditor")
    assert cli.get(_pagina(pid)).text.count(_link(run)) == 1               # com ver_painel, o link aparece
    _entrar(cli, "olho")
    assert cli.get(f"/acompanhar/{run}", follow_redirects=False).status_code != 200
    r = cli.get(_pagina(pid))
    assert r.status_code == 200 and _sem_link(r.text)
    assert _conteudo(r.text) == _conteudo_sem_link(pid, "Em execução", custo=False)


def test_a_condicao_usa_pode_seguir_com_o_endereco_exato(p, monkeypatch):
    """A decisão é a regra `pode_seguir` do painel, chamada com `/acompanhar/<run_id>`; recusada, nada aparece."""
    from painel import navegacao
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _entrar(cli, "maria")
    vistos = []
    original = navegacao.pode_seguir

    def seguir(href, pode):
        vistos.append(href)
        return False if href.startswith("/acompanhar/") else original(href, pode)
    monkeypatch.setattr(navegacao, "pode_seguir", seguir)
    t = cli.get(_pagina(pid)).text
    assert f"/acompanhar/{run}" in vistos
    assert _sem_link(t) and _conteudo(t) == _conteudo_sem_link(pid, "Em execução", custo=True)


# ---------------------------------------------------------------- a resposta JSON não muda

def test_json_do_andamento_sem_run_id(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _entrar(cli, "maria")
    assert cli.get(_pagina(pid)).text.count(_link(run)) == 1               # a página já mostra o link
    for quem in ("maria", "auditor", "chefe"):
        _entrar(cli, quem)
        j = cli.get(_json(pid)).json()
        assert list(j) == CHAVES and "run_id" not in j and run not in str(j), quem


# ---------------------------------------------------------------- o modelo

def test_linha_do_modelo_logo_depois_do_numero_do_pedido():
    s = MODELO.read_text(encoding="utf-8")
    assert s.count(LINHA_NOVA) == 1 and s.count("ir-simples") == 1
    assert f"{LINHA_SUB}\n{LINHA_NOVA}\n" in s


def test_mesma_marcacao_e_condicao_da_pagina_tecnica():
    """A linha da página técnica, com `e.run_id` no lugar de `run_id` e sem a guarda do run_id vazio, é a linha nova."""
    tecnica = [l for l in TECNICA.read_text(encoding="utf-8").splitlines() if "ir-simples" in l]
    assert len(tecnica) == 1
    assert LINHA_NOVA.replace("{%- if run_id and ", "{% if ").replace("run_id", "e.run_id") == tecnica[0]
    assert MODELO.read_text(encoding="utf-8").count(LINHA_NOVA) == 1
