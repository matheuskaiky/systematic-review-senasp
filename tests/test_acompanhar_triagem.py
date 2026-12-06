"""Página resumida da triagem (UX-57d, modelo "triagem"): o que ficou, o que saiu e por quê, do que tratam as que ficaram e
exemplos com a justificativa do modelo, em gavetas; a triagem não usa a lista "O que foi encontrado" das buscas."""
import html as H
import re
import sqlite3

import pytest

from painel import execucao_visual as EV
from test_execucao_visual import _cli_e_banco, _semear_literatura
from test_pagina_execucao_paga_nova import demo, _nunca_abre_o_data_real  # noqa: F401

REC = {"vies_algoritmico": "Viés algorítmico", "aplicacoes_tecnologicas": "Aplicações tecnológicas"}
EIXOS = {"Eixo X": "Pergunta do eixo X.", "Eixo Y": ""}


from config.eixos_tematicos import EIXOS_EXPLORACAO  # noqa: E402

E1, E2 = list(EIXOS_EXPLORACAO)[:2]                                              # eixos cadastrados (com pergunta orientadora)


def _semear_triagem(copia):
    """Uma triagem com os três destinos, motivos, eixos, recortes, escopos, uma resposta não conferida e um item órfão."""
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    runs, aids, refs, tit, anos = _semear_literatura(copia)
    repo = RepositorioSQLite(copia)
    run = repo.iniciar_execucao("triar-escopo", "h", "{}", None)
    extra = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id DESC LIMIT 6").fetchall()]
    linhas = [
        ("artigo", extra[0], "elegivel", dict(eixo=E1, recorte="vies_algoritmico", escopo_geografico="brasil", confianca="alta",
                                              justificativa="Analisa viés racial do reconhecimento facial.")),
        ("artigo", extra[1], "elegivel", dict(eixo=E1, recorte="aplicacoes_tecnologicas", escopo_geografico="internacional",
                                              confianca="media", justificativa="Uso de IA no policiamento.")),
        ("referencia", refs[1], "elegivel", dict(eixo=E2, recorte="vies_algoritmico", escopo_geografico="brasil",
                                                 confianca="alta", justificativa="Relatório sobre câmeras.")),
        ("artigo", extra[2], "quarentena", dict(confianca="baixa", justificativa="Resumo cortado.", valido=0)),
        ("artigo", extra[3], "excluido", dict(categoria_motivo="FORA_SEGURANCA_PUBLICA", confianca="alta",
                                              justificativa="Trata de saúde.")),
        ("artigo", extra[4], "excluido", dict(categoria_motivo="FORA_SEGURANCA_PUBLICA", confianca="alta", justificativa="Agricultura.")),
        ("artigo", extra[5], "excluido", dict(categoria_motivo="SEM_IA_OU_TECNOLOGIA", confianca="alta", justificativa="Sem IA.")),
        ("artigo", 999999999, "excluido", dict(categoria_motivo="RUIDO_WEB", confianca="alta", justificativa="Órfão.")),
        ("web", 1, "elegivel", dict(eixo=E1, confianca="alta", justificativa="Página web da Tarefa 1.")),
    ]
    for fonte, item, st, campos in linhas:
        repo._inserir("triagem_escopo", run_id=run, fonte=fonte, item_id=item, uf="", status=st,
                      criado_em="2026-12-06T00:00:00+00:00", **{"valido": 1, **campos})
    repo.finalizar_execucao(run, "concluida")                                # a página mede uma triagem concluída
    repo.conn.commit()
    titulos = dict(repo.conn.execute("SELECT artigo_id, titulo FROM artigos").fetchall())
    repo.conn.close()
    return run, extra, refs, titulos


# ---------------------------------------------------------------- a leitura
def test_resumo_triagem(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    run, extra, refs, tit = _semear_triagem(copia)
    r = LeituraPainelSQLite(copia).resumo_triagem(run)
    assert r["destinos"] == {"elegivel": 3, "quarentena": 1, "excluido": 3}           # órfão e fonte web não contam
    assert r["nao_conferidas"] == 1
    assert r["motivos"] == [{"chave": "FORA_SEGURANCA_PUBLICA", "n": 2}, {"chave": "SEM_IA_OU_TECNOLOGIA", "n": 1}]
    assert r["eixos"] == [{"chave": E1, "n": 2}, {"chave": E2, "n": 1}]
    assert r["recortes"] == [{"chave": "vies_algoritmico", "n": 2}, {"chave": "aplicacoes_tecnologicas", "n": 1}]
    assert r["escopos"] == [{"chave": "brasil", "n": 2}, {"chave": "internacional", "n": 1}]
    ex = r["exemplos"]
    assert [i["id"] for i in ex["elegivel"]] == [extra[0], extra[1], refs[1]]
    assert ex["elegivel"][0] == {"tipo": "artigo", "id": extra[0], "titulo": tit[extra[0]],
                                 "justificativa": "Analisa viés racial do reconhecimento facial.", "confianca": "alta", "motivo": None}
    assert ex["elegivel"][2]["tipo"] == "referencia" and ex["elegivel"][2]["titulo"] == "Segundo texto"
    assert [i["id"] for i in ex["excluido"]] == [extra[3], extra[4], extra[5]]
    assert ex["excluido"][0]["motivo"] == "FORA_SEGURANCA_PUBLICA"


def test_chaves_guardadas_como_estao(demo, tmp_path):  # noqa: F811
    """Uma chave com espaços em volta é outra chave: nada é aparado nem juntado; só NULL e texto em branco ficam de fora (ou,
    nos motivos, viram a chave vazia)."""
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    repo = RepositorioSQLite(copia)
    run = repo.iniciar_execucao("triar-escopo", "h", "{}", None)
    aids = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 6").fetchall()]
    for aid, st, campos in ((aids[0], "excluido", {"categoria_motivo": "NOVA"}), (aids[1], "excluido", {"categoria_motivo": " NOVA "}),
                            (aids[2], "excluido", {"categoria_motivo": "   "}), (aids[3], "elegivel", {"eixo": " E "}),
                            (aids[4], "elegivel", {"eixo": "E"}), (aids[5], "elegivel", {"eixo": "  "})):
        repo._inserir("triagem_escopo", run_id=run, fonte="artigo", item_id=aid, uf="", status=st, valido=1,
                      criado_em="2026-12-06T00:00:00+00:00", **campos)
    repo.finalizar_execucao(run, "concluida")
    repo.conn.commit()
    repo.conn.close()
    r = LeituraPainelSQLite(copia).resumo_triagem(run)
    assert r["motivos"] == [{"chave": "", "n": 1}, {"chave": " NOVA ", "n": 1}, {"chave": "NOVA", "n": 1}]
    assert r["eixos"] == [{"chave": " E ", "n": 1}, {"chave": "E", "n": 1}]


def test_a_pagina_da_triagem_nao_le_o_resumo_das_buscas(demo, tmp_path, monkeypatch):  # noqa: F811
    """A frase da triagem sai só da leitura da triagem: a página não chama resumo_visual nem encontrados."""
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    cli, copia = _cli_e_banco(demo, tmp_path)
    run, *_ = _semear_triagem(copia)

    def proibido(*a, **k):
        raise AssertionError("leitura das buscas chamada na página da triagem")

    monkeypatch.setattr(LeituraPainelSQLite, "resumo_visual", proibido)
    monkeypatch.setattr(LeituraPainelSQLite, "encontrados", proibido)
    r = cli.get(f"/acompanhar/{run}")
    assert r.status_code == 200 and "leu 7 títulos e resumos" in r.text


def test_exemplos_no_maximo_por_destino(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    run, extra, refs, tit = _semear_triagem(copia)
    r = LeituraPainelSQLite(copia).resumo_triagem(run, por_destino=2)
    assert [len(r["exemplos"][d]) for d in ("elegivel", "quarentena", "excluido")] == [2, 1, 2]
    assert r["destinos"]["elegivel"] == 3                                               # o limite não muda as contagens


@pytest.mark.parametrize("por_destino", [-1, 21, True, None, "5", 2.0])
def test_limite_invalido(demo, tmp_path, por_destino):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    with pytest.raises(ValueError, match="^por_destino inválido: use um inteiro de 0 a 20$"):
        LeituraPainelSQLite(copia).resumo_triagem("x", por_destino=por_destino)


def test_sem_tabela_e_execucao_desconhecida(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    vazio = {"destinos": {"elegivel": 0, "quarentena": 0, "excluido": 0}, "nao_conferidas": 0, "motivos": [], "eixos": [],
             "recortes": [], "escopos": [], "exemplos": {"elegivel": [], "quarentena": [], "excluido": []}}
    caminho = tmp_path / "vazio.db"
    sqlite3.connect(caminho).close()
    assert LeituraPainelSQLite(caminho).resumo_triagem("x") == vazio
    _cli, copia = _cli_e_banco(demo, tmp_path)
    assert LeituraPainelSQLite(copia).resumo_triagem("nao-existe") == vazio


def test_consultas_fixas(demo, tmp_path):  # noqa: F811
    """O número de consultas não cresce com o número de exemplos."""
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    run, *_ = _semear_triagem(copia)
    leitura = LeituraPainelSQLite(copia)
    n = []
    oc, ou = leitura._consulta, leitura._um
    leitura._consulta = lambda *a, **k: (n.append(1), oc(*a, **k))[1]
    leitura._um = lambda *a, **k: (n.append(1), ou(*a, **k))[1]
    leitura.resumo_triagem(run, por_destino=1)
    um = len(n)
    n.clear()
    leitura.resumo_triagem(run, por_destino=20)
    assert len(n) == um <= 8


# ---------------------------------------------------------------- a função pura
RESUMO = {"destinos": {"elegivel": 12, "quarentena": 1, "excluido": 27}, "nao_conferidas": 2,
          "motivos": [{"chave": "FORA_SEGURANCA_PUBLICA", "n": 14}, {"chave": "", "n": 3}, {"chave": "NOVA", "n": 1}],
          "eixos": [{"chave": "Eixo X", "n": 5}], "recortes": [{"chave": "vies_algoritmico", "n": 7}, {"chave": "outro", "n": 1}],
          "escopos": [{"chave": "brasil", "n": 9}, {"chave": "lua", "n": 1}],
          "exemplos": {"elegivel": [{"tipo": "artigo", "id": 1, "titulo": "T", "justificativa": "J", "confianca": "alta",
                                     "motivo": None}],
                       "quarentena": [], "excluido": [{"tipo": "artigo", "id": 2, "titulo": "U", "justificativa": None,
                                                       "confianca": "x", "motivo": "SEM_IA_OU_TECNOLOGIA"}]}}


def test_triagem_pura():
    t = EV.triagem(RESUMO, REC)
    assert t["barra"] == [(12, "be-conf", "Dentro do tema"), (1, "be-duvida", "Em dúvida"), (27, "be-desc", "Fora do tema")]
    assert t["total"] == 40
    assert t["aviso"] == "2 respostas do modelo não passaram na conferência automática."
    assert t["motivos"] == [("fora de segurança pública", 14), ("sem motivo informado", 3), ("NOVA", 1)]
    assert t["eixos"] == [("Eixo X", 5)]
    assert t["recortes"] == [("Viés algorítmico", 7), ("outro", 1)]
    assert t["escopos"] == [("Brasil", 9), ("lua", 1)]
    assert t["exemplos"] == [
        {"chave": "elegivel", "nome": "Dentro do tema", "n": 12,
         "itens": [{"tipo": "artigo", "id": 1, "titulo": "T", "frase": "J", "confianca": "confiança alta", "motivo": ""}]},
        {"chave": "quarentena", "nome": "Em dúvida", "n": 1, "itens": []},
        {"chave": "excluido", "nome": "Fora do tema", "n": 27,
         "itens": [{"tipo": "artigo", "id": 2, "titulo": "U", "frase": "", "confianca": "", "motivo": "sem IA ou tecnologia"}]},
    ]
    assert t["proximo"] == "1 item em dúvida aguarda a decisão de uma pessoa."


@pytest.mark.parametrize("n, texto", [(0, ""), (1, "1 resposta do modelo não passou na conferência automática."),
                                      (3, "3 respostas do modelo não passaram na conferência automática.")])
def test_aviso_singular_e_plural(n, texto):
    assert EV.triagem({**RESUMO, "nao_conferidas": n}, REC)["aviso"] == texto


@pytest.mark.parametrize("n, texto", [(0, ""), (2, "2 itens em dúvida aguardam a decisão de uma pessoa.")])
def test_proximo_passo(n, texto):
    assert EV.triagem({**RESUMO, "destinos": {**RESUMO["destinos"], "quarentena": n}}, REC)["proximo"] == texto


def test_triagem_vazia_e_valores_ruins():
    t = EV.triagem(None, REC)
    assert t["total"] == 0 and t["aviso"] == "" and t["proximo"] == "" and t["motivos"] == [] and t["eixos"] == []
    t = EV.triagem({**RESUMO, "destinos": {"elegivel": "x", "quarentena": -1, "excluido": True}}, REC)
    assert t["barra"] == [(0, "be-conf", "Dentro do tema"), (0, "be-duvida", "Em dúvida"), (0, "be-desc", "Fora do tema")]
    assert t["total"] == 0


# ---------------------------------------------------------------- a página
def _secao(h, ident):
    m = re.search(rf'<section class="cartao[^"]*" id="{ident}">.*?</section>', h, re.S)
    assert m, ident
    return m.group(0)


def test_pagina_da_triagem_tem_os_blocos_proprios(demo, tmp_path):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    run, extra, refs, tit = _semear_triagem(copia)
    h = cli.get(f"/acompanhar/{run}").text
    hist = _secao(h, "historia")
    assert hist.startswith('<section class="cartao historia" id="historia"><h2>O que esta triagem fez</h2><p class="historia-frase">'
                           'O modelo de IA leu 7 títulos e resumos e separou 3 dentro do tema, 1 em dúvida e 3 fora do tema.</p>')
    assert '<svg class="barra-empilhada"' in hist and 'class="be-duvida"' in hist
    assert "<p class=\"historia-aviso\">1 resposta do modelo não passou na conferência automática.</p>" in hist
    assert 'class="kpi"' not in hist                                                    # a triagem usa a barra, não os quatro números
    motivos = _secao(h, "motivos")
    assert motivos.startswith('<section class="cartao" id="motivos"><h2>Por que ficaram de fora</h2>')
    assert re.findall(r"<li>([^<]+) <strong>(\d+)</strong></li>", motivos) == [("fora de segurança pública", "2"),
                                                                              ("sem IA ou tecnologia", "1")]
    temas = _secao(h, "temas")
    assert temas.startswith('<section class="cartao" id="temas"><h2>Do que tratam as que ficaram</h2>')
    # o eixo passa pelo macro da legenda; este painel de teste não carrega as perguntas dos eixos, então sai só o rótulo
    assert f"<li>{H.escape(E1)} <strong>2</strong></li>" in temas.replace("&#39;", "'")                          # o eixo com a legenda flutuante
    # sem os rótulos de recorte neste painel de teste, o recorte aparece pela chave (o rótulo vem de ctx.recortes_vies)
    assert "vies_algoritmico <strong>2</strong>" in temas and "Brasil <strong>2</strong>" in temas
    ex = _secao(h, "exemplos")
    assert ex.startswith('<section class="cartao" id="exemplos"><h2>Veja exemplos</h2>')
    assert re.findall(r'<details class="vg-definicoes"><summary>([^<]+)</summary>', ex) == [
        "Dentro do tema (3)", "Em dúvida (1)", "Fora do tema (3)"]
    assert (f'<a href="/literatura/artigos/{extra[0]}">{H.escape(tit[extra[0]])}</a> <q>Analisa viés racial do reconhecimento '
            f'facial.</q> <span class="apoio">confiança alta</span>') in ex.replace("&#39;", "'")
    assert "<span class=\"apoio\">fora de segurança pública</span>" in ex
    assert '<p class="proximo-passo">1 item em dúvida aguarda a decisão de uma pessoa.</p>' in h
    assert 'id="encontrados"' not in h                                                  # sem a lista das buscas


def test_ordem_dos_blocos(demo, tmp_path):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    run, *_ = _semear_triagem(copia)
    h = cli.get(f"/acompanhar/{run}").text
    faltam = [i for i in ("historia", "motivos", "temas", "exemplos", "proximo-passo") if i not in h]
    assert faltam == []
    pos = [h.index(f'id="{i}"') for i in ("historia", "motivos", "temas", "exemplos")]
    assert pos == sorted(pos) and h.index('class="proximo-passo"') > pos[-1]


def test_blocos_vazios_somem(demo, tmp_path):  # noqa: F811
    """Sem exclusões, sem motivos; sem itens dentro do tema, sem temas; sem dúvida, sem próximo passo."""
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    cli, copia = _cli_e_banco(demo, tmp_path)
    run_cheio, *_ = _semear_triagem(copia)
    assert 'id="motivos"' in cli.get(f"/acompanhar/{run_cheio}").text                  # com dados, os blocos existem
    repo = RepositorioSQLite(copia)
    run = repo.iniciar_execucao("triar-escopo", "h", "{}", None)
    aid = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    repo._inserir("triagem_escopo", run_id=run, fonte="artigo", item_id=aid, uf="", status="quarentena", valido=1,
                  criado_em="2026-12-06T00:00:00+00:00")
    repo.finalizar_execucao(run, "concluida")
    repo.conn.commit()
    repo.conn.close()
    h = cli.get(f"/acompanhar/{run}").text
    assert 'id="motivos"' not in h and 'id="temas"' not in h and 'class="historia-aviso"' not in h
    assert '<p class="proximo-passo">1 item em dúvida aguarda a decisão de uma pessoa.</p>' in h


def test_outros_tipos_nao_mudam(demo, tmp_path):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    run_t, *_ = _semear_triagem(copia)
    assert 'id="motivos"' in cli.get(f"/acompanhar/{run_t}").text                      # a triagem tem o seu modelo
    run = sqlite3.connect(copia).execute("SELECT run_id FROM execucoes WHERE comando LIKE 'classificar%' LIMIT 1").fetchone()[0]
    h = cli.get(f"/acompanhar/{run}").text
    assert 'class="kpi"' in h and 'id="encontrados"' in h and 'id="motivos"' not in h and "barra-empilhada" not in h


def test_estilo_publicado():
    from pathlib import Path
    css = (Path(__file__).resolve().parent.parent / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    assert ".be-duvida { fill: var(--alerta); }" in css
    assert ".historia-aviso { margin: var(--esp-2) 0 0; font-size: var(--fs-sm); color: var(--texto-suave); }" in css
    assert ".lista-contagens { margin: 0; padding: 0; list-style: none; }" in css
    assert ".proximo-passo { margin: var(--esp-4) 0; font-weight: 600; }" in css
