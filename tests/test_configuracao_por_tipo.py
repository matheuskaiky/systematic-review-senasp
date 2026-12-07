"""Configuração na página técnica de uma execução: a triagem do modelo, a matriz e o índice semântico mostram o que
gravaram (o prompt da triagem, as versões dos prompts da matriz, o modelo do índice), nunca o prompt da classificação
estadual que o retrato geral da configuração carrega."""
import html
import json
import re
import sqlite3

import pytest

from config import prompts as P
from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

TRIAGEM = {"versao": "t2-teste", "sistema_artigo": "SISTEMA DOS ARTIGOS <x>", "sistema_web": "SISTEMA DA WEB",
           "usuario_template": "MODELO DO USUÁRIO {itens}", "lote": 10, "max_tokens_saida": 8192,
           "max_falhas_por_lote": 2, "status": ["elegivel", "quarentena", "excluido"]}
MATRIZ = {"versao_matriz": "m3", "versao_leitura_pdf": "p2"}
INDICE = {"modelo": "modelo-de-embeddings-x", "dimensao": 768, "lote": 50}
T_MATRIZ = ("Esta execução grava só as versões dos prompts da matriz; o texto de cada versão está no código do commit "
            "da execução.")


def _gaveta(h):
    assert '<details class="cartao" id="configuracao"' in h, "gaveta da configuração ausente"
    return h[h.index('<details class="cartao" id="configuracao"'):]


def _pagina(demo, tmp_path, extra):  # noqa: F811
    cli, _c, _i, copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    con = sqlite3.connect(copia)
    run, cfg = con.execute("SELECT run_id, config_json FROM execucoes WHERE comando LIKE 'classificar%' "
                           "AND config_json IS NOT NULL LIMIT 1").fetchone()
    if extra is not None:
        d = json.loads(cfg)
        d.update(extra)
        con.execute("UPDATE execucoes SET config_json = ? WHERE run_id = ?", (json.dumps(d, ensure_ascii=False), run))
        con.commit()
    con.close()
    return _gaveta(cli.get(f"/execucoes/{run}?configuracao=1").text)


def test_classificacao_continua_igual(demo, tmp_path):  # noqa: F811
    g = _pagina(demo, tmp_path, None)
    assert "<h3>Prompt " in g and "<summary>Prompt de sistema</summary>" in g and "<summary>Prompt do usuário</summary>" in g
    assert "<h3>Limites da classificação</h3>" in g
    assert "Prompt da triagem" not in g and "Prompts da matriz" not in g and "Índice semântico" not in g


def test_triagem_mostra_o_proprio_prompt(demo, tmp_path):  # noqa: F811
    g = _pagina(demo, tmp_path, {"triagem_escopo": TRIAGEM})
    assert "<h3>Prompt da triagem t2-teste</h3>" in g
    assert ('<details><summary>Prompt de sistema (artigos)</summary><pre class="comando">SISTEMA DOS ARTIGOS &lt;x&gt;</pre>'
            '</details>') in g
    assert '<details><summary>Prompt de sistema (páginas da web)</summary><pre class="comando">SISTEMA DA WEB</pre></details>' in g
    assert ('<details><summary>Modelo da mensagem do usuário</summary><pre class="comando">MODELO DO USUÁRIO {itens}</pre>'
            '</details>') in g
    m = re.search(r"<h3>Limites da triagem</h3>(.*?)</dl>", g, re.S)
    assert m, "limites da triagem ausentes"
    assert re.findall(r"<dt>([^<]+)</dt>", m.group(1)) == ["lote", "max_tokens_saida", "max_falhas_por_lote"]
    _sem_prompt_da_classificacao(g)


def test_matriz_mostra_as_versoes(demo, tmp_path):  # noqa: F811
    g = _pagina(demo, tmp_path, {"matriz": MATRIZ})
    m = re.search(r"<h3>Prompts da matriz</h3>(.*?)</dl>", g, re.S)
    assert m, "versões da matriz ausentes"
    assert re.findall(r"<dt>([^<]+)</dt><dd>([^<]+)</dd>", m.group(1)) == [("versao_matriz", "m3"), ("versao_leitura_pdf", "p2")]
    assert f'<p class="sub">{T_MATRIZ}</p>' in g
    _sem_prompt_da_classificacao(g)


def test_indice_mostra_o_modelo(demo, tmp_path):  # noqa: F811
    g = _pagina(demo, tmp_path, {"embeddings": INDICE})
    m = re.search(r"<h3>Índice semântico</h3>(.*?)</dl>", g, re.S)
    assert m, "índice ausente"
    assert re.findall(r"<dt>([^<]+)</dt><dd>([^<]+)</dd>", m.group(1)) == [
        ("modelo", "modelo-de-embeddings-x"), ("dimensao", "768"), ("lote", "50")]
    _sem_prompt_da_classificacao(g)
    assert "<h3>Prompt" not in g


def _sem_prompt_da_classificacao(g):
    assert "<summary>Prompt de sistema</summary>" not in g and "<summary>Prompt do usuário</summary>" not in g
    assert "<h3>Limites da classificação</h3>" not in g
    trecho = html.escape(P.SYSTEM_PROMPT.strip().splitlines()[0][:60], quote=False)
    assert trecho not in g


@pytest.mark.parametrize("chave", ["triagem_escopo", "matriz", "embeddings"])
@pytest.mark.parametrize("valor", [None, "texto", 5, [], ["x"], {}])
def test_registro_estranho_cai_no_retrato_geral(demo, tmp_path, chave, valor):  # noqa: F811
    """Só um dicionário não vazio conta; qualquer outro valor nas três chaves deixa a gaveta como a da classificação."""
    g = _pagina(demo, tmp_path, {chave: valor})
    assert "<summary>Prompt de sistema</summary>" in g
    assert "Prompt da triagem" not in g and "Prompts da matriz" not in g and "Índice semântico" not in g


def test_triagem_com_campo_faltando(demo, tmp_path):  # noqa: F811
    """Um registro antigo sem algum texto mostra o traço no lugar do texto, sem quebrar a página."""
    g = _pagina(demo, tmp_path, {"triagem_escopo": {"versao": "t1"}})
    assert "<h3>Prompt da triagem t1</h3>" in g
    assert '<summary>Prompt de sistema (artigos)</summary><pre class="comando">—</pre>' in g
    m = re.search(r"<h3>Limites da triagem</h3>(.*?)(<h3>|</details>)", g, re.S)
    assert m and '<p class="vazio">Nada registrado.</p>' in m.group(1)
