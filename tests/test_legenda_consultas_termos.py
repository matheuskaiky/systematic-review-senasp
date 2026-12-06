"""Legenda flutuante, fatia 2b: a coluna Conjunto da tabela de consultas da página Análises (banco vies) e o termo das
buscas manuais na página do artigo, com o mesmo componente das outras legendas."""

from painel import analises_blocos_vies as bv
from painel import dicas
from test_analises_vies import TEXTOS, _itens, _t, _web
from test_pagina_execucao_paga_nova import demo, _nunca_abre_o_data_real  # noqa: F401

IDS = {"A": ["LA1", "LA2"], "B": ["LB1"]}


def _lista():
    rel = {"LA1": "alta", "LA2": "alta", "LB1": "fora_do_escopo"}
    web = [_web(i, consultas=c) for i, c in enumerate(rel, 1)]
    return _itens(web, [], {("referencia", i): _t(status_bruto=r) for i, r in enumerate(rel.values(), 1)})


def test_coluna_conjunto_com_legenda():
    tab = bv.bloco_consultas(_lista(), IDS, TEXTOS)["tabela"]
    assert tab["cabecalho"][1] == "Conjunto"
    mapa = {"LA1": "A", "LA2": "A", "LB1": "B"}
    for linha in tab["linhas"]:
        consulta = linha[0].split(" · ", 1)[0]
        cj = mapa[consulta]
        assert str(linha[1]) == str(dicas.html_dica(cj, dicas.linhas_conjunto(cj, mapa, TEXTOS), f"Conjunto {cj}"))
    assert str(tab["linhas"][0][1]).startswith('<span class="dica" tabindex="0"><span class="dica-rotulo">A</span>')
    assert '<span class="dica-linha">LA1 · inteligência artificial viés algorítmico</span>' in str(tab["linhas"][0][1])


def test_a_coluna_usa_o_componente(monkeypatch):
    chamadas = []

    def falso(rotulo, linhas, titulo=None):
        chamadas.append((rotulo, list(linhas), titulo))
        return f"[{rotulo}]"

    monkeypatch.setattr(dicas, "html_dica", falso)
    tab = bv.bloco_consultas(_lista(), IDS, TEXTOS)["tabela"]
    assert [l[1] for l in tab["linhas"]] == [f"[{t}]" for t, _l, _ti in chamadas]
    assert all(ti == f"Conjunto {r}" for r, _l, ti in chamadas)


def test_as_outras_colunas_nao_mudam():
    tab = bv.bloco_consultas(_lista(), IDS, TEXTOS)["tabela"]
    assert all(str(l[1]).startswith('<span class="dica"') for l in tab["linhas"])
    for linha in tab["linhas"]:
        assert all(isinstance(c, str) for i, c in enumerate(linha) if i != 1)
        assert not any("dica" in c for i, c in enumerate(linha) if i != 1)


def test_conjunto_sem_texto_das_consultas_lista_so_os_codigos():
    """Sem o texto das consultas, o balão lista só os códigos das consultas do conjunto (a regra de `linhas_conjunto`)."""
    tab = bv.bloco_consultas(_lista(), IDS, {})["tabela"]
    celula = str(tab["linhas"][0][1])
    assert '<span class="dica-linha">LA1</span><span class="dica-linha">LA2</span>' in celula
    assert "·" not in celula


# ---------------------------------------------------------------- busca manual na página do artigo
def test_termo_da_busca_manual_no_modelo():
    from pathlib import Path
    raiz = Path(__file__).resolve().parent.parent / "painel" / "templates"
    fonte = (raiz / "_triagem_artigo.html").read_text(encoding="utf-8")
    assert '{% import "_dica.html" as dc with context %}' in fonte
    assert ('<li><strong>{{ m.base }}</strong> · {{ dc.dica(m.termo_id, [ctx.termos[m.termo_id]] if m.termo_id in ctx.termos '
            'and ctx.termos[m.termo_id] else [], "Termo " ~ m.termo_id) }}') in fonte


def test_termo_na_pagina(demo, tmp_path):  # noqa: F811
    """Na página de um artigo com busca manual registrada, o termo conhecido ganha a legenda com o texto do termo; um termo
    sem texto no cadastro fica só o rótulo."""
    import html as H
    import sqlite3
    from test_pagina_execucao_paga_nova import _entrar, _montar
    db, _raw = demo
    con = sqlite3.connect(db)
    aid, base, termo = con.execute("SELECT artigo_id, base, termo_id FROM ocorrencias_manuais ORDER BY id LIMIT 1").fetchone()
    con.close()
    cli, _c, _i, _copia = _montar(demo, tmp_path / "a", termos={termo: "reconhecimento facial <polícia>"})
    _entrar(cli, "chefe")
    h = cli.get(f"/literatura/artigos/{aid}").text
    dica = str(dicas.html_dica(termo, ["reconhecimento facial <polícia>"], f"Termo {termo}"))
    assert f"<li><strong>{H.escape(base)}</strong> · {dica}" in h.replace("&#39;", "'")
    cli2, _c, _i, _copia = _montar(demo, tmp_path / "b", termos={})
    _entrar(cli2, "chefe")
    h2 = cli2.get(f"/literatura/artigos/{aid}").text
    assert f"<li><strong>{H.escape(base)}</strong> · {H.escape(termo)}" in h2 and f"Termo {termo}" not in h2
