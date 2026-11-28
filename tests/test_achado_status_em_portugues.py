"""Detalhe do achado: o `title` dos botoes de status vem de uma tabela do painel em portugues (`DEFINICAO_STATUS`), nunca do
texto em ingles do prompt (`config/vocabulario.STATUS`, que nao muda), e o bloco do texto enviado so existe quando ha texto."""
import html as H
import re
import shutil
import sqlite3

import pytest
from fastapi.testclient import TestClient

from config import vocabulario as V
from painel import rotulos
from test_painel import _app, demo  # noqa: F401

DEFINICOES = {
    "em_uso": "A tecnologia já está implantada e em operação.",
    "piloto": "Teste, projeto-piloto ou implantação parcial.",
    "licitacao": "Licitação, pregão, contrato ou aquisição em andamento ou assinada.",
    "anunciado": "Anúncio ou plano futuro, sem contrato ou operação comprovados.",
    "em_estudo": "Tecnologia em estudo, avaliação de viabilidade ou desenvolvimento interno, sem implantação, piloto, "
                 "aquisição nem data anunciada.",
    "apenas_citado": "Menção genérica, sem indício de implantação pelo órgão.",
}
BLOCO = re.compile(r'<div class="texto-pagina"[^>]*>')


def test_tabela_de_definicoes_em_portugues():
    assert rotulos.DEFINICAO_STATUS == DEFINICOES
    assert set(rotulos.DEFINICAO_STATUS) == set(V.STATUS)          # toda chave do vocabulario tem definicao
    assert not set(rotulos.DEFINICAO_STATUS.values()) & set(V.STATUS.values())


@pytest.fixture
def cli(demo, tmp_path):
    banco, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco, copia)
    app, ctx = _app(copia, raw, tmp_path)
    return TestClient(app), ctx, copia


def _botoes(h):
    return re.findall(r'<button type="submit" class="btn-decisao acao-confirmar" name="status_final" value="([^"]+)"[^>]*'
                      r'title="([^"]*)"', h)


def _um_achado(copia, onde="1=1"):
    """O primeiro achado da fila de revisao (`v_achados_revisao`) que atende `onde` (sobre a classificacao `k` e a pagina `p`)."""
    sql = ("SELECT a.achado_id FROM achados a JOIN classificacoes k ON k.classificacao_id = a.classificacao_id "
           "LEFT JOIN paginas p ON p.pagina_id = k.pagina_id "
           f"WHERE a.achado_id IN (SELECT achado_id FROM v_achados_revisao) AND {onde} ORDER BY a.achado_id")
    return sqlite3.connect(copia).execute(sql).fetchone()[0]


def test_title_dos_botoes_em_portugues(cli):
    c, _, copia = cli
    h = c.get(f"/achados/{_um_achado(copia)}").text
    botoes = [(k, H.unescape(t)) for k, t in _botoes(h)]
    assert botoes == list(DEFINICOES.items())                       # mesma ordem de config/vocabulario.STATUS
    assert not {t for _, t in botoes} & set(V.STATUS.values())
    assert 'value="descartado" data-tecla="d" title="O achado está incorreto"' in h


@pytest.mark.parametrize("chave, title", [("status_novo", "status_novo"), ("descartado", "Descartado (achado incorreto)")])
def test_status_fora_da_tabela_cai_no_rotulo(cli, chave, title):
    """Chave sem definicao em portugues: o `title` e o rotulo do status (ou a propria chave), nunca o texto em ingles nem vazio."""
    c, ctx, copia = cli
    ctx.status_definicoes = {**ctx.status_definicoes, chave: "english text of the prompt"}
    h = c.get(f"/achados/{_um_achado(copia)}").text
    assert (chave, title) in [(k, H.unescape(t)) for k, t in _botoes(h)]
    assert "english text of the prompt" not in h


def test_vocabulario_do_prompt_nao_mudou():
    assert V.STATUS["em_uso"] == "the technology is already deployed and operating" and len(V.STATUS) == 6


# ====================== bloco do texto enviado ======================

def test_bloco_com_texto_tem_regiao_rotulada(cli):
    c, _, copia = cli
    h = c.get(f"/achados/{_um_achado(copia)}").text
    blocos = BLOCO.findall(h)
    assert len(blocos) == 1
    b = blocos[0]
    assert 'role="region"' in b and 'tabindex="0"' in b and 'aria-label="Texto enviado ao classificador"' in b


def _texto_ausente(copia, aid):
    con = sqlite3.connect(copia)
    pid = con.execute("SELECT k.pagina_id FROM achados a JOIN classificacoes k ON k.classificacao_id = a.classificacao_id "
                      "WHERE a.achado_id = ?", (aid,)).fetchone()[0]
    con.execute("UPDATE paginas SET texto_path = 'nao/existe.txt' WHERE pagina_id = ?", (pid,))
    con.commit()
    con.close()


def _snippet_vazio(copia, aid, titulo, snippet):
    con = sqlite3.connect(copia)
    uid, uf = con.execute("SELECT k.url_id, k.uf FROM achados a JOIN classificacoes k ON k.classificacao_id = a.classificacao_id "
                          "WHERE a.achado_id = ?", (aid,)).fetchone()
    assert con.execute("UPDATE resultados_web SET titulo = ?, snippet = ? WHERE url_id = ? AND uf = ?",
                       (titulo, snippet, uid, uf)).rowcount >= 1
    con.commit()
    con.close()


def test_sem_texto_o_bloco_nao_existe(cli):
    """Arquivo do texto ausente: 0 caractere enviado; o bloco nao e renderizado (antes: um bloco vazio focavel)."""
    c, _, copia = cli
    aid = _um_achado(copia, "k.origem_texto = 'pagina' AND p.texto_path IS NOT NULL")
    _texto_ausente(copia, aid)
    h = c.get(f"/achados/{aid}").text
    assert "não foi encontrado em data/raw" in h                    # o aviso de hoje continua
    assert BLOCO.findall(h) == [] and 'class="texto-pagina' not in h


@pytest.mark.parametrize("titulo, snippet", [(None, None), ("", ""), ("   ", " \t ")])
def test_snippet_so_com_espaco_nao_gera_bloco(cli, titulo, snippet):
    """Texto montado de titulo + snippet so com espacos (ou nulos): conta como sem texto; o bloco nao e renderizado."""
    c, _, copia = cli
    aid = _um_achado(copia, "k.origem_texto = 'snippet'")
    _snippet_vazio(copia, aid, titulo, snippet)
    h = c.get(f"/achados/{aid}").text
    assert 'class="texto-pagina' not in h
