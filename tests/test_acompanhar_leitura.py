"""Página resumida da leitura das páginas pelo modelo (UX-57d, modelo "leitura"): onde apareceram sinais (mapa dos estados
lidos e tecnologias), quão confiável é em palavras, exemplos agrupados por estado com o selo de site oficial e o próximo passo.
O mapa usa a mesma regra da página Estados (uma função só, em painel/graficos.py: painel/mapa_ufs.py é gerado por script)."""
import html as H
import re
import sqlite3

import pytest

from painel import execucao_visual as EV
from painel import graficos, mapa_ufs
from test_execucao_visual import _cli_e_banco, _run
from test_pagina_execucao_paga_nova import demo, _nunca_abre_o_data_real  # noqa: F401

VAZIO = {"n": 0, "evidencia_ok": 0, "verificados": 0, "confirmados": 0, "ufs_lidas": [], "por_uf": [], "tecnologias": [],
         "exemplos": {}}


def _oraculo(copia, run, por_uf=3):
    con = sqlite3.connect(copia)
    linhas = con.execute(
        "SELECT a.achado_id, a.uf, a.tecnologia, a.evidencia, a.evidencia_confere, a.verificado, COALESCE(a.status_final, ''), "
        "u.url_original, u.fonte_oficial, k.cidade FROM achados a JOIN classificacoes k ON k.classificacao_id = a.classificacao_id "
        "JOIN urls u ON u.url_id = k.url_id WHERE k.run_id = ? ORDER BY a.achado_id", (run,)).fetchall()
    lidas = sorted({r[0] for r in con.execute("SELECT DISTINCT uf FROM classificacoes WHERE run_id = ?", (run,)).fetchall()})
    con.close()
    por = {}
    tec = {}
    ex = {}
    for aid, uf, t, ev, conf, ver, st, url, of, cid in linhas:
        d = por.setdefault(uf, {"uf": uf, "n": 0, "verificados": 0, "confirmados": 0})
        d["n"] += 1
        d["verificados"] += ver == 1
        d["confirmados"] += ver == 1 and st != "descartado"
        tec[t] = tec.get(t, 0) + 1
        if len(ex.setdefault(uf, [])) < por_uf:
            ex[uf].append({"id": aid, "tecnologia": t, "trecho": ev, "url": url, "oficial": bool(of), "cidade": cid})
    return {"n": len(linhas), "evidencia_ok": sum(1 for r in linhas if r[4] == 1), "verificados": sum(1 for r in linhas if r[5] == 1),
            "confirmados": sum(1 for r in linhas if r[5] == 1 and r[6] != "descartado"), "ufs_lidas": lidas,
            "por_uf": [por[u] for u in sorted(por)], "tecnologias": [{"chave": k, "n": v} for k, v in sorted(tec.items(), key=lambda x: (-x[1], x[0]))],
            "exemplos": ex}


# ---------------------------------------------------------------- leitura
def test_resumo_leitura_bate_com_o_banco(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    r = LeituraPainelSQLite(copia).resumo_leitura(run)
    assert r == _oraculo(copia, run)
    assert r["n"] > 10 and len(r["por_uf"]) > 1


@pytest.mark.parametrize("por_uf", [-1, 11, True, None, "3", 2.0])
def test_limite_invalido(demo, tmp_path, por_uf):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    leitura = LeituraPainelSQLite(copia)
    n = []
    leitura._consulta = lambda *a, **k: n.append(1)
    with pytest.raises(ValueError, match="^por_uf inválido: use um inteiro de 0 a 10$"):
        leitura.resumo_leitura("x", por_uf=por_uf)
    assert n == []


def test_sem_tabela_e_execucao_desconhecida(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    caminho = tmp_path / "v.db"
    sqlite3.connect(caminho).close()
    assert LeituraPainelSQLite(caminho).resumo_leitura("x") == VAZIO
    _cli, copia = _cli_e_banco(demo, tmp_path)
    assert LeituraPainelSQLite(copia).resumo_leitura("nao-existe") == VAZIO


def test_consultas_fixas(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    leitura = LeituraPainelSQLite(copia)
    n = []
    oc, ou = leitura._consulta, leitura._um
    leitura._consulta = lambda *a, **k: (n.append(1), oc(*a, **k))[1]
    leitura._um = lambda *a, **k: (n.append(1), ou(*a, **k))[1]
    leitura.resumo_leitura(run, por_uf=1)
    um = len(n)
    n.clear()
    leitura.resumo_leitura(run, por_uf=10)
    assert len(n) == um <= 6


# ---------------------------------------------------------------- a regra única do mapa
@pytest.mark.parametrize("linha, esperado", [
    ({"uf": "PI", "n_achados": 3, "n_confirmados": 2}, ("confirmado", "2 achados confirmados")),
    ({"uf": "PI", "n_achados": 1, "n_confirmados": 1}, ("confirmado", "1 achado confirmado")),
    ({"uf": "PI", "n_achados": 2, "n_confirmados": 0}, ("classificado", "2 achados, nenhum confirmado ainda")),
    ({"uf": "PI", "n_achados": 1, "n_confirmados": 0}, ("classificado", "1 achado, nenhum confirmado ainda")),
    ({"uf": "PI", "n_achados": 0, "n_confirmados": 0}, ("sem-achados", "nenhum achado")),
])
def test_estados_do_mapa(linha, esperado):
    assert graficos.estados_do_mapa([linha]) == {"PI": esperado}


def test_a_pagina_estados_usa_a_regra_unica(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    monkeypatch.setattr(graficos, "estados_do_mapa", lambda linhas: {"PI": ("confirmado", "MARCA-DA-REGRA-UNICA")})
    assert "MARCA-DA-REGRA-UNICA" in cli.get("/estados").text


# ---------------------------------------------------------------- função pura
RES = {"n": 10, "evidencia_ok": 7, "verificados": 4, "confirmados": 3, "ufs_lidas": ["BA", "PI", "SP"],
       "por_uf": [{"uf": "BA", "n": 6, "verificados": 3, "confirmados": 2}, {"uf": "PI", "n": 4, "verificados": 1, "confirmados": 1}],
       "tecnologias": [{"chave": "reconhecimento_facial", "n": 6}, {"chave": "nova", "n": 4}],
       "exemplos": {"BA": [{"id": 1, "tecnologia": "reconhecimento_facial", "trecho": "T", "url": "https://x.ba.gov.br/a",
                            "oficial": True, "cidade": None}],
                    "PI": [{"id": 2, "tecnologia": "nova", "trecho": None, "url": "javascript:alert(1)", "oficial": False,
                            "cidade": " Teresina "}]}}
UFS = {"BA": "Bahia", "PI": "Piauí", "SP": "São Paulo"}
TECS = {"reconhecimento_facial": "Reconhecimento facial"}


def test_leitura_pura():
    t = EV.leitura(RES, UFS, TECS)
    assert t["mapa"] == graficos.estados_do_mapa([{"uf": "BA", "n_achados": 6, "n_confirmados": 2},
                                                  {"uf": "PI", "n_achados": 4, "n_confirmados": 1},
                                                  {"uf": "SP", "n_achados": 0, "n_confirmados": 0}])
    assert t["tecnologias"] == [("Reconhecimento facial", 6), ("nova", 4)]
    assert t["confianca"] == ("Em 7 dos 10 sinais, o trecho citado pelo modelo foi encontrado na página. "
                              "4 já foram conferidos por pessoas; 3 foram confirmados.")
    assert t["grupos"] == [
        {"uf": "BA", "nome": "Bahia", "n": 6, "itens": [{"id": 1, "tecnologia": "Reconhecimento facial", "trecho": "T",
                                                         "url": "https://x.ba.gov.br/a", "oficial": True, "cidade": ""}]},
        {"uf": "PI", "nome": "Piauí", "n": 4, "itens": [{"id": 2, "tecnologia": "nova", "trecho": "", "url": "",
                                                         "oficial": False, "cidade": "Teresina"}]},
    ]
    assert t["proximo"] == "6 sinais aguardam a conferência de uma pessoa."


@pytest.mark.parametrize("n, ev, ver, conf, texto", [
    (1, 1, 1, 1, "Em 1 dos 1 sinal, o trecho citado pelo modelo foi encontrado na página. 1 já foi conferido por pessoas; 1 foi confirmado."),
    (2, 0, 0, 0, "Em 0 dos 2 sinais, o trecho citado pelo modelo foi encontrado na página. 0 já foram conferidos por pessoas; 0 foram confirmados."),
    (0, 0, 0, 0, ""),
])
def test_confianca_plural(n, ev, ver, conf, texto):
    assert EV.leitura({**RES, "n": n, "evidencia_ok": ev, "verificados": ver, "confirmados": conf}, UFS, TECS)["confianca"] == texto


@pytest.mark.parametrize("n, ver, texto", [(5, 5, ""), (5, 4, "1 sinal aguarda a conferência de uma pessoa."), (0, 0, "")])
def test_proximo_passo(n, ver, texto):
    assert EV.leitura({**RES, "n": n, "verificados": ver}, UFS, TECS)["proximo"] == texto


def test_valores_ruins():
    t = EV.leitura(None, UFS, TECS)
    assert t == {"mapa": {}, "tecnologias": [], "confianca": "", "grupos": [], "proximo": ""}


# ---------------------------------------------------------------- página
def _secao(h, ident):
    m = re.search(rf'<section class="cartao[^"]*" id="{ident}">.*?</section>', h, re.S)
    assert m, ident
    return m.group(0)


def test_pagina_da_leitura(demo, tmp_path):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    h = cli.get(f"/acompanhar/{run}").text
    assert 'class="kpi"' in _secao(h, "historia")                                       # a frase e os números continuam
    onde = _secao(h, "onde")
    assert onde.startswith('<section class="cartao" id="onde"><h2>Onde apareceram sinais</h2>')
    assert "<svg" in onde and mapa_ufs.CREDITO in onde.replace("&#39;", "'")
    assert onde.count("<svg") == 2                                                       # o mapa e as tecnologias
    conf = _secao(h, "confianca")
    assert conf.startswith('<section class="cartao" id="confianca"><h2>Quão confiável é</h2><p>Em ')
    ex = _secao(h, "por-estado")
    assert ex.startswith('<section class="cartao" id="por-estado"><h2>Sinais por estado</h2>')
    grupos = re.findall(r'<details class="vg-definicoes"><summary>([^<]+)</summary>', ex)
    assert grupos and all(re.fullmatch(r".+ \(\d+\)", g) for g in grupos)
    assert 'id="encontrados"' not in h                                                   # sem a lista corrida


def test_item_do_estado(demo, tmp_path):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    con = sqlite3.connect(copia)
    aid, tec, ev, url, of = con.execute(
        "SELECT a.achado_id, a.tecnologia, a.evidencia, u.url_original, u.fonte_oficial FROM achados a JOIN classificacoes k "
        "ON k.classificacao_id = a.classificacao_id JOIN urls u ON u.url_id = k.url_id WHERE k.run_id = ? AND u.fonte_oficial = 1 "
        "AND u.url_original LIKE 'http%' ORDER BY a.achado_id LIMIT 1", (run,)).fetchone()
    from painel import rotulos
    h = cli.get(f"/acompanhar/{run}").text.replace("&#39;", "'")
    item = (f'<li><a href="/achados/{aid}">{H.escape(rotulos.TECNOLOGIAS.get(tec, tec))}</a> <span class="selo ok">Site oficial</span>'
            f'<blockquote>{H.escape(ev)}</blockquote>'
            f'<a class="link-original" href="{H.escape(url)}" rel="noopener noreferrer" target="_blank">Abrir a página original</a></li>')
    assert item.replace("&#x27;", "'") in h


def test_proximo_passo_na_pagina(demo, tmp_path):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    run = _run(copia, "classificar%")
    h = cli.get(f"/acompanhar/{run}").text
    assert re.search(r'<p class="proximo-passo">\d+ (sinal aguarda|sinais aguardam) a conferência de uma pessoa\.'
                     r'( <a href="/revisao/achados">Conferir agora</a>)?</p>', h)


def test_triagem_e_busca_nao_mudam(demo, tmp_path):  # noqa: F811
    cli, copia = _cli_e_banco(demo, tmp_path)
    assert 'id="onde"' in cli.get(f"/acompanhar/{_run(copia, 'classificar%')}").text
    run = _run(copia, "busca-web%")
    h = cli.get(f"/acompanhar/{run}").text
    assert 'id="onde"' not in h and 'id="por-estado"' not in h


def test_barras_com_a_margem_dos_rotulos_longos(demo, tmp_path, monkeypatch):  # noqa: F811
    """O gráfico das tecnologias usa a mesma margem e o mesmo corte de rótulo das Análises do vies (rótulos longos inteiros)."""
    from painel import analises_blocos_vies as bv
    from painel import graficos
    vistos = []
    original = graficos.barras_horizontais

    def espiao(*a, **k):
        vistos.append((a, k))
        return original(*a, **k)

    monkeypatch.setattr(graficos, "barras_horizontais", espiao)
    cli, copia = _cli_e_banco(demo, tmp_path)
    cli.get(f"/acompanhar/{_run(copia, 'classificar%')}")
    assert len(vistos) == 1
    a, k = vistos[0]
    argumentos = list(a[4:]) + [k.get("margem_esq"), k.get("max_rotulo")]
    assert bv.MARGEM_ROTULOS in argumentos and bv.MAX_ROTULO in argumentos
