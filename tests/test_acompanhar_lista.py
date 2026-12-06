"""Lista das execuções em linguagem simples (/acompanhar), no menu Análises para quem entrou; as execuções da página
inicial abrem a página simples de cada uma."""
import re
import sqlite3

import pytest

from painel import execucao_visual as EV
from painel import navegacao as N
from test_pagina_execucao_paga_nova import demo, _nunca_abre_o_data_real, _montar, _entrar  # noqa: F401


@pytest.mark.parametrize("comando, nome", [
    ("busca-web", "Pesquisa na web sobre as secretarias"),
    ("baixar", "Download das páginas encontradas"),
    ("classificar", "Leitura das páginas pelo modelo de IA"),
    ("pipeline-uf", "Busca, download e leitura por estado"),
    ("tudo", "Busca, download e leitura por estado"),
    ("academico", "Busca de artigos no Google Acadêmico"),
    ("buscar-literatura", "Busca de textos sobre o tema na web"),
    ("triar-escopo", "Triagem de títulos e resumos pelo modelo de IA"),
    ("matriz-buscar-documentos", "Busca do texto completo dos artigos"),
    ("matriz-preencher", "Preenchimento da matriz de revisão pelo modelo de IA"),
    ("matriz-metadados", "Busca do DOI e do resumo dos artigos"),
    ("indexar-embeddings", "Preparação da busca por semelhança"),
    ("comando-novo", "Outra execução"),
    ("classificar [simulado]", "Leitura das páginas pelo modelo de IA"),
    (None, "Outra execução"),
])
def test_nome_do_tipo(comando, nome):
    assert EV.nome_do_tipo(comando) == nome


def test_nome_do_tipo_segue_a_familia(monkeypatch):
    monkeypatch.setattr(EV, "familia", lambda c: "academico")
    assert EV.nome_do_tipo("qualquer") == "Busca de artigos no Google Acadêmico"


def _cli(demo, tmp_path, login="chefe"):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)
    if login:
        _entrar(cli, login)
    return cli, copia


def test_lista_em_ordem_com_nome_e_situacao(demo, tmp_path):  # noqa: F811
    from painel import formatacao as fmt
    cli, copia = _cli(demo, tmp_path)
    h = cli.get("/acompanhar").text
    assert "<h1>Acompanhar execuções</h1>" in h
    assert ('<p class="sub">Cada execução contada em palavras simples: o que fez e o que encontrou. Abra uma para ver a lista '
            'do que ela achou.</p>') in h
    con = sqlite3.connect(copia)
    runs = con.execute("SELECT run_id, comando, status, iniciado_em, finalizado_em FROM execucoes "
                       "ORDER BY iniciado_em DESC, rowid DESC").fetchall()
    bloco = re.search(r'<ol class="lista-encontrados" id="execucoes-simples">(.*?)</ol>', h, re.S).group(1)
    lis = re.findall(r"<li>(.*?)</li>", bloco, re.S)
    assert lis == [f'<a href="/acompanhar/{r}">{EV.nome_do_tipo(c)}</a> <span class="apoio">{EV.situacao(s, i, f)}</span>'
                   for r, c, s, i, f in runs]


def test_lista_vazia(demo, tmp_path):  # noqa: F811
    cli, copia = _cli(demo, tmp_path)
    con = sqlite3.connect(copia)
    con.execute("PRAGMA foreign_keys = OFF")
    for t in [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]:
        if t in ("execucoes",):
            con.execute(f"DELETE FROM {t}")
    con.commit()
    con.close()
    h = cli.get("/acompanhar").text
    assert '<p class="vazio">Nenhuma execução registrada ainda.</p>' in h and 'id="execucoes-simples"' not in h


def test_regras():
    """As duas páginas simples exigem quem entrou e tem ver_painel (LOGADO_PAINEL), uma ao lado da outra."""
    from dominio import autenticacao as A
    regras = [(m, c, p) for m, c, p in A.REGRAS_ROTAS]
    i = regras.index(("GET", "/acompanhar/{run_id}", A.LOGADO_PAINEL))
    assert regras[i - 1] == ("GET", "/acompanhar", A.LOGADO_PAINEL)


@pytest.mark.parametrize("grupo, permissoes, pode", [
    ("Visitante", {"ver_painel"}, False),                      # o visitante sem conta, mesmo com ver_painel
    ("Visitante", set(), False),
    ("Leitor", {"ver_painel"}, True),
    ("Leitor", set(), False),                                  # entrou, mas o grupo não vê o painel
    ("Leitor", {"ver_chamadas"}, False),
    ("Administrador", set(), True),
    ("Leitor", None, False),
])
def test_marcador_logado_painel(grupo, permissoes, pode):
    from dominio import autenticacao as A
    assert A.LOGADO_PAINEL == "_logado_painel"
    assert A.pode(grupo, permissoes, A.LOGADO_PAINEL) is pode


def test_grupo_sem_ver_painel_nao_ve_o_item():
    from dominio import autenticacao as A
    pode = lambda metodo, caminho: A.pode_acessar("Sem painel", set(), metodo, caminho)  # noqa: E731
    itens = [i["href"] for g in N.grupos("/x", banco="real", pode=pode) for i in g["itens"]]
    assert "/acompanhar" not in itens


def test_visitante_vai_a_entrada(demo, tmp_path):  # noqa: F811
    cli, _copia = _cli(demo, tmp_path, login=None)
    r = cli.get("/acompanhar", follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"].startswith("/entrar")


# ---------------------------------------------------------------- menu
@pytest.mark.parametrize("banco", ["real", "vies"])
def test_item_no_fim_do_grupo_analises(banco):
    g = {x["id"]: x for x in N.grupos("/x", banco=banco)}
    itens = [(i["href"], i["texto"]) for i in g["analises"]["itens"]]
    assert itens[-1] == ("/acompanhar", "Acompanhar execuções")


@pytest.mark.parametrize("caminho", ["/acompanhar", "/acompanhar/20261206_x"])
def test_item_atual_na_lista_e_na_pagina_de_uma_execucao(caminho):
    g = {x["id"]: x for x in N.grupos(caminho, banco="real")}
    atual = [i["href"] for i in g["analises"]["itens"] if i["atual"]]
    assert atual == ["/acompanhar"] and g["analises"]["aberto"]


def test_visitante_nao_ve_o_item():
    from dominio import autenticacao as A
    pode = lambda metodo, caminho: A.pode_acessar(A.GRUPO_VISITANTE, {"ver_painel"}, metodo, caminho)  # noqa: E731
    itens = [i["href"] for g in N.grupos("/x", banco="real", pode=pode) for i in g["itens"]]
    assert "/acompanhar" not in itens


def test_icone_do_item():
    from pathlib import Path
    css = (Path(__file__).resolve().parent.parent / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    assert ".menu-lista a[href='/acompanhar'] {" in css


# ---------------------------------------------------------------- página inicial
def test_execucoes_da_pagina_inicial_abrem_a_pagina_simples(demo, tmp_path):  # noqa: F811
    cli, copia = _cli(demo, tmp_path)
    h = cli.get("/").text
    runs = [r[0] for r in sqlite3.connect(copia).execute("SELECT run_id FROM execucoes").fetchall()]
    links = set(re.findall(r'href="(/acompanhar/[^"]+)"', h))
    assert links and links <= {f"/acompanhar/{r}" for r in runs}
    assert not re.search(r'href="/execucoes/[0-9]', h)
