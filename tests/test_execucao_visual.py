"""Página da execução em linguagem simples (/acompanhar/{run_id}), ao lado da página técnica da auditoria
(/execucoes/{run_id}), que continua como está: uma frase sobre o que a execução fez, os números de cada etapa, grandes, e a
lista do que foi encontrado; enquanto a execução roda, a página se atualiza sozinha. A frase e as etapas saem de uma função
pura, por tipo de comando."""
import re
import sqlite3

import pytest

from painel import execucao_visual as EV
from painel import formatacao as fmt
from test_pagina_execucao_paga_nova import demo, _nunca_abre_o_data_real  # noqa: F401

FUNIL = {"consultas_web_ok": 12, "resultados": 1234, "urls_unicas": 1, "pares_url_uf_selecionados": 40, "paginas_baixadas": 38,
         "paginas_com_texto": 1, "classificacoes": 248, "achados": 268, "achados_evidencia_ok": 200, "achados_verificados": 64}
RESUMO = {"ufs_com_achados": 5, "artigos_retornados": 120, "artigos_novos": 1, "referencias_retornadas": 0,
          "referencias_distintas": 0, "triados": 40, "elegiveis": 12, "quarentena": 1, "excluidos": 27, "documentos": 3,
          "celulas": 1}
MET = {"chamadas": 250, "sucesso": 1}


# ---------------------------------------------------------------- a função pura: frase e etapas por comando
@pytest.mark.parametrize("comando, frase, etapas", [
    ("busca-web",
     "Pesquisou na web 12 vezes e trouxe 1.234 resultados, de 1 endereço diferente.",
     [("Pesquisas na web", 12), ("Resultados", 1234), ("Endereços diferentes", 1)]),
    ("baixar",
     "Escolheu 40 páginas para baixar e conseguiu ler o texto de 1.",
     [("Páginas escolhidas", 40), ("Páginas baixadas", 38), ("Páginas com texto", 1)]),
    ("classificar",
     "O modelo de IA leu 248 páginas e encontrou 268 sinais de uso de IA; 64 já foram conferidos por pessoas.",
     [("Páginas lidas pelo modelo", 248), ("Sinais de uso de IA", 268), ("Trecho conferido no texto", 200),
      ("Conferidos por pessoas", 64)]),
    ("pipeline-uf",
     "Pesquisou na web, leu 1 página e encontrou 268 sinais de uso de IA em 5 estados.",
     [("Pesquisas na web", 12), ("Páginas com texto", 1), ("Sinais de uso de IA", 268), ("Estados com sinais", 5),
      ("Conferidos por pessoas", 64)]),
    ("tudo",
     "Pesquisou na web, leu 1 página e encontrou 268 sinais de uso de IA em 5 estados.",
     [("Pesquisas na web", 12), ("Páginas com texto", 1), ("Sinais de uso de IA", 268), ("Estados com sinais", 5),
      ("Conferidos por pessoas", 64)]),
    ("academico",
     "Buscou artigos no Google Acadêmico e trouxe 120 resultados; 1 artigo novo para a revisão.",
     [("Resultados", 120), ("Artigos novos", 1)]),
    ("buscar-literatura",
     "Buscou textos sobre o tema na web e trouxe 0 resultados, de 0 documentos diferentes.",
     [("Resultados", 0), ("Documentos diferentes", 0)]),
    ("triar-escopo",
     "O modelo de IA leu 40 títulos e resumos e separou 12 dentro do tema, 1 em dúvida e 27 fora do tema.",
     [("Lidos pelo modelo", 40), ("Dentro do tema", 12), ("Em dúvida", 1), ("Fora do tema", 27)]),
    ("matriz-buscar-documentos",
     "Procurou o texto completo dos artigos e guardou 3 documentos.",
     [("Chamadas feitas", 250), ("Documentos guardados", 3)]),
    ("matriz-preencher",
     "O modelo de IA leu os documentos e preencheu campos da matriz de revisão; 1 ainda guarda o valor desta execução.",
     [("Chamadas ao modelo", 250), ("Campos com o valor desta execução", 1)]),
    ("matriz-metadados",
     "Fez 250 chamadas a serviços externos; 1 deu certo.",
     [("Chamadas", 250), ("Deram certo", 1)]),
    ("indexar-embeddings",
     "Fez 250 chamadas a serviços externos; 1 deu certo.",
     [("Chamadas", 250), ("Deram certo", 1)]),
    ("comando-que-nao-existe",
     "Fez 250 chamadas a serviços externos; 1 deu certo.",
     [("Chamadas", 250), ("Deram certo", 1)]),
])
def test_frase_e_etapas_por_comando(comando, frase, etapas):
    h = EV.historia(comando, "concluida", FUNIL, RESUMO, MET)
    assert h == {"frase": frase, "etapas": [{"rotulo": r, "valor": v} for r, v in etapas]}


@pytest.mark.parametrize("comando, esperado", [
    ("classificar [simulado]", "classificar"),
    ("matriz-buscar-documentos [DOI+CORE manifesto]", "matriz-buscar-documentos"),
    ("triar-escopo [manifesto]", "triar-escopo"),
    ("  classificar  ", "classificar"),
    ("", "outro"), (None, "outro"), (5, "outro"),
])
def test_familia_pelo_primeiro_nome(comando, esperado):
    """O tipo vem da primeira palavra do comando gravado (rótulos de simulado e de scripts não mudam a família)."""
    assert EV.familia(comando) == esperado


@pytest.mark.parametrize("n, frase", [
    (0, "Pesquisou na web 0 vezes e trouxe 0 resultados, de 0 endereços diferentes."),
    (1, "Pesquisou na web 1 vez e trouxe 1 resultado, de 1 endereço diferente."),
    (2, "Pesquisou na web 2 vezes e trouxe 2 resultados, de 2 endereços diferentes."),
])
def test_singular_e_plural(n, frase):
    f = {k: n for k in FUNIL}
    assert EV.historia("busca-web", "concluida", f, RESUMO, MET)["frase"] == frase


def test_plural_nos_outros_comandos():
    um = {k: 1 for k in FUNIL}
    r1 = {k: 1 for k in RESUMO}
    m1 = {"chamadas": 1, "sucesso": 1}
    assert EV.historia("classificar", "concluida", um, r1, m1)["frase"] == \
        "O modelo de IA leu 1 página e encontrou 1 sinal de uso de IA; 1 já foi conferido por pessoas."
    assert EV.historia("pipeline-uf", "concluida", um, r1, m1)["frase"] == \
        "Pesquisou na web, leu 1 página e encontrou 1 sinal de uso de IA em 1 estado."
    assert EV.historia("baixar", "concluida", um, r1, m1)["frase"] == \
        "Escolheu 1 página para baixar e conseguiu ler o texto de 1."
    assert EV.historia("academico", "concluida", um, {**r1, "artigos_novos": 2}, m1)["frase"] == \
        "Buscou artigos no Google Acadêmico e trouxe 1 resultado; 2 artigos novos para a revisão."
    assert EV.historia("buscar-literatura", "concluida", um, r1, m1)["frase"] == \
        "Buscou textos sobre o tema na web e trouxe 1 resultado, de 1 documento diferente."
    assert EV.historia("triar-escopo", "concluida", um, {**r1, "triados": 1}, m1)["frase"] == \
        "O modelo de IA leu 1 título e resumo e separou 1 dentro do tema, 1 em dúvida e 1 fora do tema."
    assert EV.historia("matriz-buscar-documentos", "concluida", um, r1, m1)["frase"] == \
        "Procurou o texto completo dos artigos e guardou 1 documento."
    assert EV.historia("matriz-preencher", "concluida", um, {**r1, "celulas": 3}, m1)["frase"] == \
        "O modelo de IA leu os documentos e preencheu campos da matriz de revisão; 3 ainda guardam o valor desta execução."
    assert EV.historia("indexar-embeddings", "concluida", um, r1, {"chamadas": 1, "sucesso": 0})["frase"] == \
        "Fez 1 chamada a serviços externos; 0 deram certo."
    assert EV.historia("classificar", "concluida", {**um, "achados_verificados": 0}, r1, m1)["frase"] == \
        "O modelo de IA leu 1 página e encontrou 1 sinal de uso de IA; 0 já foram conferidos por pessoas."


@pytest.mark.parametrize("status, inicio", [
    ("concluida", "O modelo de IA leu"),
    ("em_andamento", "Até agora, o modelo de IA leu"),
    ("falhou", "Antes de parar, o modelo de IA leu"),
    ("interrompida", "Antes de parar, o modelo de IA leu"),
    ("outro_estado", "O modelo de IA leu"),
    (None, "O modelo de IA leu"),
])
def test_frase_conforme_a_situacao(status, inicio):
    assert EV.historia("classificar", status, FUNIL, RESUMO, MET)["frase"].startswith(inicio)


@pytest.mark.parametrize("status, ini, fim, esperado", [
    ("concluida", "2026-12-06T17:55:00+00:00", "2026-12-06T18:07:00+00:00", "Concluída em {fim}."),
    ("em_andamento", "2026-12-06T17:55:00+00:00", None,
     "Em andamento desde {ini}. Esta página se atualiza sozinha a cada 5 segundos."),
    ("falhou", "2026-12-06T17:55:00+00:00", "2026-12-06T18:07:00+00:00", "Parou antes do fim em {fim}."),
    ("interrompida", "2026-12-06T17:55:00+00:00", None, "Parou antes do fim em {ini}."),
    ("outro_estado", "2026-12-06T17:55:00+00:00", None, "Situação: outro_estado."),
    ("concluida", None, None, "Concluída em —."),
])
def test_situacao(status, ini, fim, esperado):
    assert EV.situacao(status, ini, fim) == esperado.format(ini=fmt.data_hora(ini), fim=fmt.data_hora(fim))


@pytest.mark.parametrize("vazio", [{}, None])
def test_dados_ausentes_contam_zero(vazio):
    h = EV.historia("classificar", "concluida", vazio, vazio, vazio)
    assert h["frase"] == "O modelo de IA leu 0 páginas e encontrou 0 sinais de uso de IA; 0 já foram conferidos por pessoas."
    assert [e["valor"] for e in h["etapas"]] == [0, 0, 0, 0]


@pytest.mark.parametrize("valor", [None, "12", 1.5, -3, True, [1], {"a": 1}, float("nan"), 10 ** 30])
def test_valor_que_nao_e_contagem_conta_zero(valor):
    """Só um inteiro (não booleano) de 0 a 10**15 vale; qualquer outro valor lido do banco conta zero, sem erro."""
    h = EV.historia("busca-web", "concluida", {**FUNIL, "consultas_web_ok": valor}, RESUMO, MET)
    assert h["etapas"][0] == {"rotulo": "Pesquisas na web", "valor": 0}
    assert h["frase"].startswith("Pesquisou na web 0 vezes")


@pytest.mark.parametrize("valor", [None, "3", 2.0, -1, False, [], 10 ** 16])
def test_valor_invalido_no_resumo_e_nas_metricas_conta_zero(valor):
    h = EV.historia("triar-escopo", "concluida", FUNIL, {**RESUMO, "triados": valor}, MET)
    assert h["etapas"][0] == {"rotulo": "Lidos pelo modelo", "valor": 0}
    h = EV.historia("indexar-embeddings", "concluida", FUNIL, RESUMO, {**MET, "chamadas": valor})
    assert h["etapas"][0] == {"rotulo": "Chamadas", "valor": 0} and h["frase"].startswith("Fez 0 chamadas")


def test_numero_grande_com_separador():
    h = EV.historia("busca-web", "concluida", {**FUNIL, "resultados": 10 ** 15}, RESUMO, MET)
    assert "trouxe 1.000.000.000.000.000 resultados" in h["frase"]


def test_usa_o_plural_e_o_numero_do_painel(monkeypatch):
    """As palavras no singular ou plural e os números formatados vêm de `formatacao.pl` e `formatacao.numero`."""
    monkeypatch.setattr(fmt, "numero", lambda n: f"<{n}>")
    monkeypatch.setattr(fmt, "pl", lambda n, s, p: f"[{s}]")
    assert EV.historia("busca-web", "concluida", FUNIL, RESUMO, MET)["frase"] == \
        "Pesquisou na web <12> [vez] e trouxe <1234> [resultado], de <1> [endereço diferente]."


# ---------------------------------------------------------------- a leitura
def _cli_e_banco(demo, tmp_path):
    from test_pagina_execucao_paga_nova import _montar, _entrar
    cli, _c, _i, copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    return cli, copia


def _oraculo(copia, run):
    con = sqlite3.connect(copia)
    um = lambda sql: con.execute(sql, (run,)).fetchone()[0]  # noqa: E731
    r = {
        "ufs_com_achados": um("SELECT COUNT(DISTINCT a.uf) FROM achados a JOIN classificacoes c ON c.classificacao_id = a.classificacao_id "
                              "WHERE c.run_id = ? AND a.uf IS NOT NULL AND TRIM(a.uf) <> ''"),
        "artigos_retornados": um("SELECT COUNT(*) FROM ocorrencias WHERE run_id = ?"),
        "artigos_novos": um("SELECT COUNT(*) FROM artigos WHERE primeira_vez_run = ?"),
        "referencias_retornadas": um("SELECT COUNT(*) FROM ocorrencias_web WHERE run_id = ?"),
        "referencias_distintas": um("SELECT COUNT(DISTINCT referencia_id) FROM ocorrencias_web WHERE run_id = ?"),
        "triados": um("SELECT COUNT(*) FROM triagem_escopo WHERE run_id = ?"),
        "elegiveis": um("SELECT COUNT(*) FROM triagem_escopo WHERE run_id = ? AND status = 'elegivel'"),
        "quarentena": um("SELECT COUNT(*) FROM triagem_escopo WHERE run_id = ? AND status = 'quarentena'"),
        "excluidos": um("SELECT COUNT(*) FROM triagem_escopo WHERE run_id = ? AND status = 'excluido'"),
        "documentos": um("SELECT COUNT(*) FROM artigo_documentos d JOIN chamadas c ON c.chamada_id = d.chamada_id WHERE c.run_id = ?"),
        "celulas": um("SELECT COUNT(*) FROM matriz_celulas m JOIN chamadas c ON c.chamada_id = m.chamada_id WHERE c.run_id = ?"),
    }
    con.close()
    return r


def test_resumo_visual_de_cada_execucao_do_demo(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    leitura = LeituraPainelSQLite(copia)
    runs = [r[0] for r in sqlite3.connect(copia).execute("SELECT run_id FROM execucoes").fetchall()]
    assert runs
    algum = False
    for run in runs:
        esperado = _oraculo(copia, run)
        assert leitura.resumo_visual(run) == esperado, run
        algum = algum or any(esperado.values())
    assert algum                                                    # o demo exercita ao menos uma contagem
    assert leitura.resumo_visual("nao-existe") == {k: 0 for k in esperado}


def test_resumo_visual_conta_triagem_documentos_e_celulas(demo, tmp_path):  # noqa: F811
    """Linhas ligadas a uma execução só pela chamada (documentos, células) e a triagem com os três destinos."""
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    repo = RepositorioSQLite(copia)
    run = repo.iniciar_execucao("triar-escopo", "h", "{}", None)
    aids = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 4").fetchall()]
    for aid, st in zip(aids, ("elegivel", "elegivel", "quarentena", "excluido")):
        repo._inserir("triagem_escopo", run_id=run, fonte="artigo", item_id=aid, uf="", status=st, valido=1,
                      criado_em="2026-12-06T00:00:00+00:00")
    cham = repo.conn.execute("INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, requisitado_em, "
                             "sucesso) VALUES (?, 'download', 'x', '{}', 'k-ux57', '2026-12-06T00:00:00+00:00', 1)", (run,)).lastrowid
    for aid, sha, origem, ch in ((aids[0], "s1", "download", cham), (aids[1], "s2", "envio", None)):   # envio: sem chamada, não conta
        repo.conn.execute("INSERT INTO artigo_documentos (artigo_id, formato, origem, extrator, raw_path, raw_sha256, n_paginas, "
                          "criado_em, chamada_id) VALUES (?, 'pdf', ?, 'pypdf', 'p', ?, 1, '2026-12-06T00:00:00+00:00', ?)",
                          (aid, origem, sha, ch))
    repo.conn.commit()
    repo.conn.close()
    r = LeituraPainelSQLite(copia).resumo_visual(run)
    assert (r["triados"], r["elegiveis"], r["quarentena"], r["excluidos"], r["documentos"]) == (4, 2, 1, 1, 1)
    assert r == _oraculo(copia, run)


def test_resumo_visual_sem_tabelas(tmp_path):
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    caminho = tmp_path / "vazio.db"
    sqlite3.connect(caminho).close()
    r = LeituraPainelSQLite(caminho).resumo_visual("x")
    assert r == {k: 0 for k in RESUMO}


def test_outra_falha_do_banco_sobe(demo, tmp_path, monkeypatch):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    leitura = LeituraPainelSQLite(copia)

    def falha(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(leitura, "_consulta", falha)
    monkeypatch.setattr(leitura, "_um", falha)
    with pytest.raises(sqlite3.OperationalError):
        leitura.resumo_visual("x")


# ---------------------------------------------------------------- a lista do que foi encontrado (leitura)
def _run(copia, like):
    r = sqlite3.connect(copia).execute("SELECT run_id FROM execucoes WHERE comando LIKE ? ORDER BY iniciado_em LIMIT 1",
                                       (like,)).fetchone()
    return r[0] if r else None


def test_encontrados_achados_da_execucao(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    con = sqlite3.connect(copia)
    linhas = con.execute("SELECT a.achado_id, a.uf, k.cidade, a.tecnologia, a.evidencia FROM achados a JOIN classificacoes k "
                         "ON k.classificacao_id = a.classificacao_id WHERE k.run_id = ? ORDER BY a.achado_id", (run,)).fetchall()
    assert len(linhas) > 3
    r = LeituraPainelSQLite(copia).encontrados(run, "classificar", limite=3)
    assert r["total"] == len(linhas)
    assert r["itens"] == [{"tipo": "achado", "id": i, "titulo": uf + (f" · {cid.strip()}" if (cid or "").strip() else ""),
                           "detalhe": tec, "trecho": ev} for i, uf, cid, tec, ev in linhas[:3]]


@pytest.mark.parametrize("cidade, sufixo", [(None, ""), ("", ""), ("   ", ""), ("Teresina", " · Teresina"),
                                            ("  Parnaíba ", " · Parnaíba"), (b"Teresina", "")])
def test_titulo_do_achado_com_e_sem_cidade(demo, tmp_path, cidade, sufixo):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    con = sqlite3.connect(copia)
    aid, kid, uf = con.execute("SELECT a.achado_id, k.classificacao_id, a.uf FROM achados a JOIN classificacoes k "
                               "ON k.classificacao_id = a.classificacao_id WHERE k.run_id = ? ORDER BY a.achado_id LIMIT 1",
                               (run,)).fetchone()
    con.execute("UPDATE classificacoes SET cidade = ? WHERE classificacao_id = ?", (cidade, kid))
    con.commit()
    con.close()
    item = LeituraPainelSQLite(copia).encontrados(run, "classificar", limite=1)["itens"][0]
    assert item["id"] == aid and item["titulo"] == uf + sufixo


@pytest.mark.parametrize("familia", ["pipeline-uf", "tudo"])
def test_encontrados_pipeline_usa_os_achados(demo, tmp_path, familia):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    leitura = LeituraPainelSQLite(copia)
    assert leitura.encontrados(run, familia, limite=5) == leitura.encontrados(run, "classificar", limite=5)


def _semear_literatura(copia):
    """Uma execução de cada tipo da literatura com linhas conhecidas: academico, buscar-literatura, triar-escopo e a busca de
    documentos (cada uma com dois itens e uma repetição, para a ordem e o sem repetir)."""
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    repo = RepositorioSQLite(copia)
    c = repo.conn
    aids = [r[0] for r in c.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 3").fetchall()]

    def chamada(run, k):
        return c.execute("INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, requisitado_em, "
                         "sucesso) VALUES (?, 'x', 'x', '{}', ?, '2026-12-06T00:00:00+00:00', 1)", (run, k)).lastrowid

    runs = {}
    runs["academico"] = repo.iniciar_execucao("academico", "h", "{}", None)
    ch = chamada(runs["academico"], "k-a")
    for aid in (aids[1], aids[0], aids[1]):                                  # ordem da primeira ocorrência: 1, 0
        c.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, 'T01', ?)",
                  (ch, aid, runs["academico"]))
    runs["buscar-literatura"] = repo.iniciar_execucao("buscar-literatura", "h", "{}", None)
    ch = chamada(runs["buscar-literatura"], "k-b")
    refs = []
    for n in (1, 2):
        refs.append(c.execute("INSERT INTO referencias_web (url_normalizada, url_original, dominio, primeira_vez_run, "
                              "primeira_vez_em) VALUES (?, ?, ?, ?, '2026-12-06')",
                              (f"exemplo.org/{n}", f"https://exemplo.org/{n}", "exemplo.org", runs["buscar-literatura"])).lastrowid)
    for ref, tit in ((refs[1], "Segundo texto"), (refs[0], ""), (refs[1], "Outro título do mesmo")):
        c.execute("INSERT INTO ocorrencias_web (chamada_id, run_id, conjunto, consulta_id, referencia_id, titulo) "
                  "VALUES (?, ?, 'A', 'LA1', ?, ?)", (ch, runs["buscar-literatura"], ref, tit))
    runs["triar-escopo"] = repo.iniciar_execucao("triar-escopo", "h", "{}", None)
    for fonte, item, st in (("artigo", aids[2], "elegivel"), ("artigo", aids[0], "excluido"), ("referencia", refs[1], "elegivel"),
                            ("artigo", aids[1], "quarentena")):
        repo._inserir("triagem_escopo", run_id=runs["triar-escopo"], fonte=fonte, item_id=item, uf="", status=st, valido=1,
                      criado_em="2026-12-06T00:00:00+00:00")
    runs["matriz-buscar-documentos"] = repo.iniciar_execucao("matriz-buscar-documentos", "h", "{}", None)
    ch = chamada(runs["matriz-buscar-documentos"], "k-d")
    c.execute("INSERT INTO artigo_documentos (artigo_id, formato, origem, extrator, raw_path, raw_sha256, n_paginas, criado_em, "
              "chamada_id) VALUES (?, 'pdf', 'download', 'pypdf', 'p', 'sd', 7, '2026-12-06T00:00:00+00:00', ?)", (aids[2], ch))
    c.commit()
    titulos = dict(c.execute("SELECT artigo_id, titulo FROM artigos").fetchall())
    anos = dict(c.execute("SELECT artigo_id, ano FROM artigos").fetchall())
    c.close()
    return runs, aids, refs, titulos, anos


def test_encontrados_da_literatura(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    runs, aids, refs, tit, anos = _semear_literatura(copia)
    leitura = LeituraPainelSQLite(copia)
    ano = lambda a: "" if anos[a] is None else str(anos[a])  # noqa: E731
    assert leitura.encontrados(runs["academico"], "academico") == {"total": 2, "itens": [
        {"tipo": "artigo", "id": aids[1], "titulo": tit[aids[1]], "detalhe": ano(aids[1]), "trecho": None},
        {"tipo": "artigo", "id": aids[0], "titulo": tit[aids[0]], "detalhe": ano(aids[0]), "trecho": None}]}
    assert leitura.encontrados(runs["buscar-literatura"], "buscar-literatura") == {"total": 2, "itens": [
        {"tipo": "referencia", "id": refs[1], "titulo": "Segundo texto", "detalhe": "exemplo.org", "trecho": None},
        {"tipo": "referencia", "id": refs[0], "titulo": "https://exemplo.org/1", "detalhe": "exemplo.org", "trecho": None}]}
    assert leitura.encontrados(runs["triar-escopo"], "triar-escopo") == {"total": 2, "itens": [
        {"tipo": "artigo", "id": aids[2], "titulo": tit[aids[2]], "detalhe": "", "trecho": None},
        {"tipo": "referencia", "id": refs[1], "titulo": "Segundo texto", "detalhe": "exemplo.org", "trecho": None}]}
    assert leitura.encontrados(runs["matriz-buscar-documentos"], "matriz-buscar-documentos") == {"total": 1, "itens": [
        {"tipo": "artigo", "id": aids[2], "titulo": tit[aids[2]], "detalhe": "PDF, 7 páginas", "trecho": None}]}


def test_item_da_triagem_que_nao_existe_mais_fica_de_fora(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    runs, aids, refs, tit, anos = _semear_literatura(copia)
    repo = RepositorioSQLite(copia)
    for fonte in ("artigo", "referencia"):
        repo._inserir("triagem_escopo", run_id=runs["triar-escopo"], fonte=fonte, item_id=999999999, uf="", status="elegivel",
                      valido=1, criado_em="2026-12-06T00:00:00+00:00")
    repo.conn.commit()
    repo.conn.close()
    r = LeituraPainelSQLite(copia).encontrados(runs["triar-escopo"], "triar-escopo")
    assert r["total"] == 2 and [i["id"] for i in r["itens"]] == [aids[2], refs[1]]


@pytest.mark.parametrize("formato, n, detalhe", [
    ("pdf", 1, "PDF, 1 página"), ("pdf", 7, "PDF, 7 páginas"), ("html", 1, "HTML, 1 seção"), ("html", 3, "HTML, 3 seções"),
    ("pdf", 0, "PDF"), ("html", -2, "HTML"), ("pdf", "sete", "PDF"), ("pdf", 2.5, "PDF"),
])
def test_detalhe_do_documento(demo, tmp_path, formato, n, detalhe):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    runs, *_ = _semear_literatura(copia)
    con = sqlite3.connect(copia)
    con.execute("UPDATE artigo_documentos SET formato = ?, n_paginas = ? WHERE raw_sha256 = 'sd'", (formato, n))
    con.commit()
    con.close()
    r = LeituraPainelSQLite(copia).encontrados(runs["matriz-buscar-documentos"], "matriz-buscar-documentos")
    assert r["itens"][0]["detalhe"] == detalhe


@pytest.mark.parametrize("titulos, esperado", [
    (["   ", "  Título com espaços  "], "Título com espaços"),
    (["", "   "], "https://exemplo.org/9"),
    (["\t", "Primeiro válido", "Segundo"], "Primeiro válido"),
])
def test_titulo_da_referencia(demo, tmp_path, titulos, esperado):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    repo = RepositorioSQLite(copia)
    run = repo.iniciar_execucao("buscar-literatura", "h", "{}", None)
    ch = repo.conn.execute("INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, requisitado_em, "
                           "sucesso) VALUES (?, 'x', 'x', '{}', 'k-t', '2026-12-06T00:00:00+00:00', 1)", (run,)).lastrowid
    ref = repo.conn.execute("INSERT INTO referencias_web (url_normalizada, url_original, dominio, primeira_vez_run, primeira_vez_em) "
                            "VALUES ('exemplo.org/9', 'https://exemplo.org/9', 'exemplo.org', ?, '2026-12-06')", (run,)).lastrowid
    for t in titulos:
        repo.conn.execute("INSERT INTO ocorrencias_web (chamada_id, run_id, conjunto, consulta_id, referencia_id, titulo) "
                          "VALUES (?, ?, 'A', 'LA1', ?, ?)", (ch, run, ref, t))
    repo.conn.commit()
    repo.conn.close()
    assert LeituraPainelSQLite(copia).encontrados(run, "buscar-literatura")["itens"][0]["titulo"] == esperado


@pytest.mark.parametrize("familia", ["busca-web", "baixar", "matriz-preencher", "matriz-metadados", "indexar-embeddings", "outro"])
def test_tipos_sem_lista(demo, tmp_path, familia):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    assert LeituraPainelSQLite(copia).encontrados(_run(copia, "classificar%"), familia) is None


@pytest.mark.parametrize("limite, n", [(1, 1), (50, 2), (0, 0)])
def test_limite_da_lista(demo, tmp_path, limite, n):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    runs, *_ = _semear_literatura(copia)
    r = LeituraPainelSQLite(copia).encontrados(runs["academico"], "academico", limite=limite)
    assert r["total"] == 2 and len(r["itens"]) == n


@pytest.mark.parametrize("limite", [-1, 51, True, None, 1.0, "5", 10 ** 30])
def test_limite_invalido(demo, tmp_path, limite):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    leitura = LeituraPainelSQLite(copia)
    consultas = []
    leitura._consulta = lambda *a, **k: consultas.append(1)
    leitura._um = lambda *a, **k: consultas.append(1)
    with pytest.raises(ValueError, match="^limite inválido: use um inteiro de 0 a 50$"):
        leitura.encontrados("x", "academico", limite=limite)
    assert consultas == []                                            # recusa antes de qualquer consulta


def test_lista_de_51_mostra_50_em_ordem(demo, tmp_path):  # noqa: F811
    """Mais de 50 itens: os 50 primeiros pela ordem da primeira ocorrência, o total certo e o aviso na página."""
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    cli, copia = _cli_e_banco(demo, tmp_path)
    repo = RepositorioSQLite(copia)
    run = repo.iniciar_execucao("academico", "h", "{}", None)
    aids = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id DESC LIMIT 51").fetchall()]
    ch = repo.conn.execute("INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, requisitado_em, "
                           "sucesso) VALUES (?, 'x', 'x', '{}', 'k-51', '2026-12-06T00:00:00+00:00', 1)", (run,)).lastrowid
    for aid in aids:
        repo.conn.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, 'T01', ?)", (ch, aid, run))
    repo.finalizar_execucao(run, "concluida")
    repo.conn.commit()
    repo.conn.close()
    r = LeituraPainelSQLite(copia).encontrados(run, "academico", limite=50)
    assert r["total"] == 51 and [i["id"] for i in r["itens"]] == aids[:50]
    e = _secao(cli.get(f"/acompanhar/{run}").text, "encontrados")
    assert '<p class="sub">Mostrando os primeiros 50 de 51.</p>' in e and len(re.findall(r"<li>", e)) == 50


def test_leitura_da_lista_nao_faz_uma_consulta_por_item(demo, tmp_path):  # noqa: F811
    """O número de consultas não cresce com o número de itens (2 itens e 51 itens: as mesmas consultas)."""
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    runs, *_ = _semear_literatura(copia)
    leitura = LeituraPainelSQLite(copia)
    contagem = []
    orig_c, orig_u = leitura._consulta, leitura._um

    def conta_c(*a, **k):
        contagem.append(1)
        return orig_c(*a, **k)

    def conta_u(*a, **k):
        contagem.append(1)
        return orig_u(*a, **k)

    leitura._consulta, leitura._um = conta_c, conta_u
    runs = {**runs, "classificar": _run(copia, "classificar%")}
    n = {}
    for fam in ("academico", "buscar-literatura", "triar-escopo", "matriz-buscar-documentos", "classificar"):
        contagem.clear()
        leitura.encontrados(runs[fam], fam, limite=1)
        um = len(contagem)
        contagem.clear()
        leitura.encontrados(runs[fam], fam, limite=50)
        n[fam] = (um, len(contagem))
    assert all(a == b and a <= 4 for a, b in n.values()), n


def test_encontrados_sem_tabelas_e_execucao_desconhecida(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    caminho = tmp_path / "vazio.db"
    sqlite3.connect(caminho).close()
    assert LeituraPainelSQLite(caminho).encontrados("x", "classificar") == {"total": 0, "itens": []}
    _cli, copia = _cli_e_banco(demo, tmp_path)
    assert LeituraPainelSQLite(copia).encontrados("nao-existe", "academico") == {"total": 0, "itens": []}


# ---------------------------------------------------------------- a página nova
def _secao(h, ident):
    m = re.search(rf'<section class="cartao [a-z]+" id="{ident}">.*?</section>', h, re.S)
    assert m, f"a seção {ident} não está na página"
    return m.group(0)


def test_rota_e_regra():
    from dominio import autenticacao as A
    regras = [(m, c, p) for m, c, p in A.REGRAS_ROTAS]
    i = regras.index(("GET", "/execucoes/{run_id}", "ver_chamadas"))
    assert regras[i + 2] == ("GET", "/acompanhar/{run_id}", A.LOGADO_PAINEL)


def test_pagina_em_linguagem_simples(demo, tmp_path):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    h = cli.get(f"/acompanhar/{run}").text
    assert "<h1>Acompanhar a execução</h1>" in h
    s = _secao(h, "historia")
    assert s.startswith('<section class="cartao historia" id="historia"><h2>O que esta execução fez</h2><p class="historia-frase">'
                        "O modelo de IA leu ")
    itens = re.findall(r'<div class="kpi"><span class="kpi-valor">([^<]*)</span><span class="kpi-rotulo">([^<]*)</span></div>', s)
    assert [r for _v, r in itens] == ["Páginas lidas pelo modelo", "Sinais de uso de IA", "Trecho conferido no texto",
                                      "Conferidos por pessoas"]
    con = sqlite3.connect(copia)
    f = con.execute("SELECT classificacoes, achados, achados_evidencia_ok, achados_verificados FROM v_funil WHERE run_id = ?",
                    (run,)).fetchone()
    assert [v for v, _r in itens] == [fmt.numero(x) for x in f]
    assert '<div class="kpis etapas-visuais">' in s
    e = _secao(h, "encontrados")
    assert e.startswith('<section class="cartao encontrados" id="encontrados"><h2>O que foi encontrado</h2>')
    assert h.index(s) < h.index(e)


def test_lista_de_achados_na_pagina(demo, tmp_path):  # noqa: F811
    from painel import rotulos
    cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    con = sqlite3.connect(copia)
    total = con.execute("SELECT COUNT(*) FROM achados a JOIN classificacoes k ON k.classificacao_id = a.classificacao_id "
                        "WHERE k.run_id = ?", (run,)).fetchone()[0]
    a_id, uf, cid, tec, ev = con.execute(
        "SELECT a.achado_id, a.uf, k.cidade, a.tecnologia, a.evidencia FROM achados a JOIN classificacoes k "
        "ON k.classificacao_id = a.classificacao_id WHERE k.run_id = ? ORDER BY a.achado_id LIMIT 1", (run,)).fetchone()
    e = _secao(cli.get(f"/acompanhar/{run}").text, "encontrados")
    lis = re.findall(r"<li>(.*?)</li>", e, re.S)
    assert len(lis) == min(total, 50)
    import html as H
    assert lis[0] == (f'<a href="/achados/{a_id}">{H.escape(uf + (f" · {cid.strip()}" if (cid or "").strip() else ""))}</a> '
                      f'<span class="apoio">{H.escape(rotulos.TECNOLOGIAS.get(tec, tec))}</span>'
                      f'<blockquote>{H.escape(ev)}</blockquote>').replace("&#x27;", "&#39;")
    if total > 50:
        assert f'<p class="sub">Mostrando os primeiros 50 de {fmt.numero(total)}.</p>' in e
    else:
        assert "Mostrando os primeiros" not in e


def test_lista_da_literatura_na_pagina(demo, tmp_path):  # noqa: F811
    import html as H
    cli, copia = _cli_e_banco(demo, tmp_path)
    runs, aids, refs, tit, anos = _semear_literatura(copia)
    e = _secao(cli.get(f"/acompanhar/{runs['academico']}").text, "encontrados")
    lis = re.findall(r"<li>(.*?)</li>", e, re.S)
    det = "" if anos[aids[1]] is None else f' <span class="apoio">{anos[aids[1]]}</span>'
    assert lis[0] == f'<a href="/literatura/artigos/{aids[1]}">{H.escape(tit[aids[1]])}</a>{det}'
    e = _secao(cli.get(f"/acompanhar/{runs['buscar-literatura']}").text, "encontrados")
    assert re.findall(r"<li>(.*?)</li>", e, re.S)[0] ==         f'<a href="/literatura/referencias/web/{refs[1]}">Segundo texto</a> <span class="apoio">exemplo.org</span>'


@pytest.mark.parametrize("comando, texto", [
    ("busca-web", "Este tipo de execução não produz uma lista de itens encontrados."),
    ("academico", "Nada foi encontrado nesta execução."),
])
def test_lista_vazia(demo, tmp_path, comando, texto):  # noqa: F811
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    cli, copia = _cli_e_banco(demo, tmp_path)
    repo = RepositorioSQLite(copia)
    run = repo.iniciar_execucao(comando, "h", "{}", None)
    repo.finalizar_execucao(run, "concluida")
    repo.conn.commit()
    repo.conn.close()
    e = _secao(cli.get(f"/acompanhar/{run}").text, "encontrados")
    assert f'<p class="vazio">{texto}</p>' in e and "<li>" not in e


def test_em_andamento_se_atualiza_e_diz_ate_agora(demo, tmp_path):  # noqa: F811
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    cli, copia = _cli_e_banco(demo, tmp_path)
    repo = RepositorioSQLite(copia)
    run = repo.iniciar_execucao("academico", "h", "{}", None)                # fica em_andamento
    repo.conn.commit()
    repo.conn.close()
    h = cli.get(f"/acompanhar/{run}").text
    assert '<meta http-equiv="refresh" content="5">' in h
    assert "Esta página se atualiza sozinha a cada 5 segundos." in h
    assert '<p class="historia-frase">Até agora, buscou artigos' in h
    assert '<p class="vazio">Nada encontrado até agora.</p>' in h
    concl = _run(copia, "classificar%")
    assert '<meta http-equiv="refresh"' not in cli.get(f"/acompanhar/{concl}").text


def test_situacao_em_palavras(demo, tmp_path):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    fim = sqlite3.connect(copia).execute("SELECT finalizado_em FROM execucoes WHERE run_id = ?", (run,)).fetchone()[0]
    assert f'<p class="sub">Concluída em {fmt.data_hora(fim)}.</p>' in cli.get(f"/acompanhar/{run}").text


@pytest.mark.parametrize("run_id, mostrado", [("nao-existe", "nao-existe"), ("x" * 60, "x" * 60), ("y" * 61, "y" * 60)])
def test_execucao_desconhecida(demo, tmp_path, run_id, mostrado):  # noqa: F811
    cli, _copia = _cli_e_banco(demo, tmp_path)
    r = cli.get(f"/acompanhar/{run_id}")
    tec = cli.get(f"/execucoes/{run_id}")
    assert r.status_code == 404 == tec.status_code
    assert "<h1>Execução não encontrada</h1>" in r.text and f"Não existe a execução “{mostrado}”." in r.text
    assert f"Não existe a execução “{mostrado}”." in tec.text


@pytest.mark.parametrize("valor", [None, "isto não é json", "[1, 2]", '"texto"', "{}", 5, b"{}", "[" * 100000])
def test_metricas_ausentes_ou_quebradas(demo, tmp_path, valor):  # noqa: F811
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    cli, copia = _cli_e_banco(demo, tmp_path)
    repo = RepositorioSQLite(copia)
    run = repo.iniciar_execucao("indexar-embeddings", "h", "{}", None)
    repo.finalizar_execucao(run, "concluida")
    repo.conn.execute("UPDATE execucoes SET metricas_json = ? WHERE run_id = ?", (valor, run))
    repo.conn.commit()
    repo.conn.close()
    r = cli.get(f"/acompanhar/{run}")
    assert r.status_code == 200 and '<p class="historia-frase">Fez 0 chamadas a serviços externos; 0 deram certo.</p>' in r.text


def test_ligacoes_entre_a_pagina_simples_e_a_tecnica(demo, tmp_path):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    simples = cli.get(f"/acompanhar/{run}").text
    assert f'<p class="ir-tecnico"><a href="/execucoes/{run}">Ver os detalhes técnicos desta execução (auditoria)</a></p>' in simples
    tecnica = cli.get(f"/execucoes/{run}").text
    assert f'<p class="ir-simples"><a href="/acompanhar/{run}">Ver esta execução em linguagem simples</a></p>' in tecnica
    assert tecnica.index('<p class="selos">') < tecnica.index('<p class="ir-simples">') < tecnica.index('<dl class="ficha">')


def test_leitor_ve_a_simples_mas_nao_a_tecnica(demo, tmp_path):  # noqa: F811
    """Quem entrou sem ver_chamadas lê a página simples, sem o link da técnica; quem não entrou vai à entrada."""
    from test_pagina_execucao_paga_nova import _montar, _entrar
    cli, contas, ids, copia = _montar(demo, tmp_path)
    run = _run(copia, "classificar%")
    r = cli.get(f"/acompanhar/{run}", follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"].startswith("/entrar")
    _entrar(cli, "maria")
    h = cli.get(f"/acompanhar/{run}").text
    assert "<h1>Acompanhar a execução</h1>" in h and f'href="/execucoes/{run}"' not in h


def test_texto_simples_sem_jargao(demo, tmp_path):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    for (run,) in sqlite3.connect(copia).execute("SELECT run_id FROM execucoes").fetchall():
        r = cli.get(f"/acompanhar/{run}")
        assert r.status_code == 200, run
        s = _secao(r.text, "historia").lower()
        for jargao in ("token", "latência", "run_id", "provedor", "hash", "_"):
            assert jargao not in s, (run, jargao)


def test_estilo_publicado():
    from pathlib import Path
    css = (Path(__file__).resolve().parent.parent / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    assert ".historia-frase { margin: 0 0 var(--esp-4); font-size: var(--fs-lg); line-height: 1.5; }" in css
    assert ".lista-encontrados { margin: 0; padding: 0; list-style: none; }" in css
    assert ".lista-encontrados > li { padding: var(--esp-2) 0; border-bottom: 1px solid var(--borda); }" in css
    assert ".lista-encontrados blockquote { margin: var(--esp-1) 0 0; color: var(--texto-suave); }" in css


# ---------------------------------------------------------------- no navegador
def test_no_navegador(demo, tmp_path):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers=dict(r.headers))

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            for largura in (1280, 390):
                pg = b.new_page(viewport={"width": largura, "height": 900})
                pg.route("**/*", rota)
                pg.goto(f"http://testserver/acompanhar/{run}")
                assert pg.locator("#historia .historia-frase").is_visible()
                assert pg.locator("#historia .kpi").count() == 4
                assert pg.locator("#encontrados li").count() >= 1
                assert pg.evaluate("document.documentElement.scrollWidth") <= largura
        finally:
            b.close()
