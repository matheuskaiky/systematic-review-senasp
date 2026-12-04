"""No banco `vies`, as telas do levantamento das secretarias (Tarefa 1) existem e aparecem no menu quando o banco tem dados
estaduais (ao menos uma linha em `resultados_web`); sem eles, tudo fica como hoje. Nos outros bancos nada muda."""
import re
import shutil
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

import painel_demo
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from painel import navegacao as N
from test_analises_vies import _cli, banco  # noqa: F401
from test_apresentacao_publica import _nunca_abre_o_data_real  # noqa: F401
from test_rotas_do_estudo_real_no_vies import _cliente, _vies_com_login

SECRETARIAS = [("/estados", "Estados"), ("/achados", "Achados"), ("/solucoes", "Soluções conhecidas"),
               ("/buscar-texto", "Buscar no texto")]
GETS = ["/estados", "/estados/PI", "/estados/SP", "/achados", "/achados/1", "/achados/casos.xlsx", "/revisao/achados",
        "/revisao/achados?fila=1", "/classificadores", "/execucoes/comparar", "/solucoes", "/buscar-texto"]
POSTS = ["/achados/1/verificar", "/achados/1/desfazer", "/achados/1/revogar"]
NAO_EXISTE = "O endereço não existe neste painel."


@pytest.fixture(scope="module")
def _modelo(tmp_path_factory):
    return painel_demo.construir(tmp_path_factory.mktemp("modelo"))


@pytest.fixture
def com_dados(_modelo, tmp_path):
    """O banco de demonstração (dados estaduais no formato real) aberto como `vies`, numa pasta só dele."""
    (tmp_path / "dados").mkdir()
    copia = tmp_path / "dados" / "busca.db"
    shutil.copy(_modelo, copia)
    return copia


def _demo(caminho, tmp_path, nome="demo"):
    """O mesmo arquivo aberto como banco de demonstração ou real (o painel de referência dos outros bancos)."""
    from test_painel import _app
    return SimpleNamespace(app=_app(caminho, caminho.parent / "raw_demo", tmp_path, nome=nome)[0])


def _esvaziar(caminho):
    """Guarda as linhas de resultados_web numa tabela de apoio e apaga as originais (o banco fica sem dados estaduais)."""
    con = sqlite3.connect(caminho)
    con.execute("CREATE TABLE IF NOT EXISTS apoio_rw AS SELECT * FROM resultados_web WHERE 0")
    con.execute("INSERT INTO apoio_rw SELECT * FROM resultados_web")
    con.execute("DELETE FROM resultados_web")
    con.commit()
    con.close()


def _devolver(caminho):
    con = sqlite3.connect(caminho)
    con.execute("INSERT INTO resultados_web SELECT * FROM apoio_rw")
    con.execute("DELETE FROM apoio_rw")
    con.commit()
    con.close()


@pytest.fixture
def sem_dados(com_dados):
    _esvaziar(com_dados)
    return com_dados


def _menu(html):
    m = re.search(r'<nav class="menu" aria-label="Principal">(.*?)</nav>', html, re.S)
    assert m, "menu ausente"
    return m.group(1)


def _grupo(html, gid):
    m = re.search(r'<details class="menu-grupo" data-grupo="' + gid + r'"[^>]*>(.*?)</details>', _menu(html), re.S)
    return m.group(1) if m else None


def _get(cli, rota):
    return TestClient(cli.app, raise_server_exceptions=False).get(rota, follow_redirects=False)


# ---------------------------------------------------------------- leitura

def test_leitura_com_linhas_e_verdadeiro(com_dados):
    assert LeituraPainelSQLite(com_dados).tem_dados_estaduais() is True


@pytest.mark.parametrize("caso", ["esvaziado", "sem_arquivo", "sem_tabela", "vies_sem_web"])
def test_leitura_sem_dados_e_falso(caso, com_dados, banco, tmp_path):  # noqa: F811
    if caso == "esvaziado":
        _esvaziar(com_dados)
        alvo = com_dados
    elif caso == "sem_arquivo":
        alvo = tmp_path / "nao-existe.db"
    elif caso == "sem_tabela":
        alvo = tmp_path / "vazio.db"
        sqlite3.connect(alvo).execute("CREATE TABLE outra (x)").connection.commit()
    else:
        alvo = banco
    assert LeituraPainelSQLite(alvo).tem_dados_estaduais() is False
    assert not (tmp_path / "nao-existe.db").exists()               # a leitura nunca cria o arquivo


@pytest.mark.parametrize("caso, consultas", [("com", 1), ("esvaziado", 1), ("sem_arquivo", 0)])
def test_leitura_faz_no_maximo_uma_consulta(caso, consultas, com_dados, tmp_path, monkeypatch):
    if caso == "esvaziado":
        _esvaziar(com_dados)
    alvo = tmp_path / "nao-existe.db" if caso == "sem_arquivo" else com_dados
    feitas = []
    original = LeituraPainelSQLite._consulta
    monkeypatch.setattr(LeituraPainelSQLite, "_consulta", lambda self, sql, args=(): feitas.append(sql) or original(self, sql, args))
    LeituraPainelSQLite(alvo).tem_dados_estaduais()
    assert len(feitas) == consultas
    assert all(" ".join(s.split()) == "SELECT 1 AS um FROM resultados_web LIMIT 1" for s in feitas)   # leitura limitada


def test_leitura_ocupada_fica_fechada(com_dados, monkeypatch):
    """Erro de leitura do SQLite (banco ocupado, tabela ausente) conta como sem dados: as telas continuam fora."""
    def falha(self, sql, args=()):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(LeituraPainelSQLite, "_consulta", falha)
    assert LeituraPainelSQLite(com_dados).tem_dados_estaduais() is False


@pytest.mark.parametrize("excecao", [ValueError, sqlite3.DatabaseError, sqlite3.IntegrityError])
def test_outro_erro_da_leitura_nao_e_engolido(com_dados, monkeypatch, excecao):
    """So o OperationalError conta como sem dados; qualquer outra excecao sobe (erro de programa ou banco corrompido nao se esconde)."""
    def falha(self, sql, args=()):
        raise excecao("outro erro")
    monkeypatch.setattr(LeituraPainelSQLite, "_consulta", falha)
    with pytest.raises(excecao, match="^outro erro$"):
        LeituraPainelSQLite(com_dados).tem_dados_estaduais()


# ---------------------------------------------------------------- navegacao (pura)

def _ids(gs):
    return [g["id"] for g in gs]


def _itens(gs, gid):
    return [(i["href"], i["texto"]) for g in gs if g["id"] == gid for i in g["itens"]]


def test_menu_do_vies_com_dados_tem_as_secretarias():
    gs = N.grupos("/", banco="vies", dados_estaduais=True)
    assert _ids(gs) == ["inicio", "secretarias", "literatura", "analises", "auditoria"]
    assert _itens(gs, "secretarias") == SECRETARIAS


@pytest.mark.parametrize("kw", [{}, {"dados_estaduais": False}])
def test_menu_do_vies_sem_dados_continua_sem_o_grupo(kw):
    gs = N.grupos("/", banco="vies", **kw)
    assert "secretarias" not in _ids(gs)
    assert not any(h in N.SO_TAREFA_1 for g in gs for h in (i["href"] for i in g["itens"]))


@pytest.mark.parametrize("nome", ["real", "demo"])
@pytest.mark.parametrize("caminho", ["/", "/estados/SP", "/observatorio", "/achados", "/revisao/achados"])
def test_nos_outros_bancos_o_parametro_nao_muda_nada(nome, caminho):
    base = N.grupos(caminho, banco=nome)
    assert N.grupos(caminho, banco=nome, dados_estaduais=True) == base == N.grupos(caminho, banco=nome, dados_estaduais=False)
    assert N.vistas(caminho, nome, dados_estaduais=True) == N.vistas(caminho, nome) == N.vistas(caminho, nome, dados_estaduais=False)


@pytest.mark.parametrize("caminho, em_fila, atual", [
    ("/estados/SP", False, "/estados"), ("/achados/1", False, "/achados"), ("/revisao/achados", False, "/achados"),
    ("/achados/1", True, "/achados"), ("/solucoes", False, "/solucoes"), ("/buscar-texto", False, "/buscar-texto")])
def test_com_dados_a_pagina_da_tarefa_1_abre_o_grupo(caminho, em_fila, atual):
    gs = N.grupos(caminho, em_fila=em_fila, banco="vies", dados_estaduais=True)
    sec = next(g for g in gs if g["id"] == "secretarias")
    assert sec["aberto"] is True
    assert [i["href"] for i in sec["itens"] if i["atual"]] == [atual]


@pytest.mark.parametrize("caminho, grupo, href", [
    ("/execucoes/comparar", "auditoria", "/execucoes"), ("/execucoes/comparar?a=1&b=2", "auditoria", "/execucoes"),
    ("/classificadores", "analises", "/triagem-escopo")])
def test_vista_da_tarefa_1_marca_o_item_do_menu_so_com_dados(caminho, grupo, href):
    """A vista de outra pagina (_OUTRAS_VISTAS) marca o item do menu como atual so quando a vista existe no banco."""
    c = caminho.split("?")[0]
    def atual(dados):
        g = next(g for g in N.grupos(c, banco="vies", dados_estaduais=dados) if g["id"] == grupo)
        return [i["href"] for i in g["itens"] if i["atual"]], g["aberto"]
    assert atual(True) == ([href], True)
    assert atual(False) == ([], False)


@pytest.mark.parametrize("caminho, com, sem", [
    ("/achados", ["/achados", "/revisao/achados"], None),
    ("/revisao/achados", ["/achados", "/revisao/achados"], None),
    ("/execucoes", ["/execucoes", "/chamadas", "/execucoes/comparar"], ["/execucoes", "/chamadas"]),
    ("/execucoes/comparar", ["/execucoes", "/chamadas", "/execucoes/comparar"], None),
    ("/triagem-escopo", ["/triagem-escopo", "/validacao", "/classificadores"], ["/triagem-escopo", "/validacao"]),
    ("/classificadores", ["/triagem-escopo", "/validacao", "/classificadores"], None),
])
def test_vistas_do_vies_seguem_os_dados(caminho, com, sem):
    v = N.vistas(caminho, "vies", dados_estaduais=True)
    assert [i["href"] for i in v["itens"]] == com
    s = N.vistas(caminho, "vies", dados_estaduais=False)
    assert (None if s is None else [i["href"] for i in s["itens"]]) == sem
    assert N.vistas(caminho, "vies") == s


def test_fora_do_vies_nao_muda():
    assert N.SO_TAREFA_1_FORA_DO_VIES == N.SO_TAREFA_1 - {"/buscar-texto"}
    assert N.fora_do_vies("/estados") and N.fora_do_vies("/achados/1/") and not N.fora_do_vies("/buscar-texto")


# ---------------------------------------------------------------- painel sem autenticacao

@pytest.mark.parametrize("rota", GETS)
def test_com_dados_o_get_responde_como_no_banco_de_demonstracao(com_dados, tmp_path, rota):
    r = _get(_cli(com_dados, tmp_path, nome="vies"), rota)
    ref = _get(_demo(com_dados, tmp_path), rota)
    assert r.status_code == ref.status_code and r.status_code in (200, 303), rota   # a fila redireciona ao primeiro item
    assert r.headers.get("location") == ref.headers.get("location")
    assert NAO_EXISTE not in r.text


@pytest.mark.parametrize("rota", POSTS)
def test_com_dados_o_post_responde_como_no_banco_de_demonstracao(com_dados, tmp_path, rota):
    r = TestClient(_cli(com_dados, tmp_path, nome="vies").app, raise_server_exceptions=False).post(rota, follow_redirects=False)
    ref = TestClient(_demo(com_dados, tmp_path).app, raise_server_exceptions=False).post(rota, follow_redirects=False)
    assert r.status_code == ref.status_code != 404, rota


@pytest.mark.parametrize("rota", ["/estados", "/achados/1", "/revisao/achados", "/classificadores", "/execucoes/comparar", "/solucoes"])
def test_sem_dados_continua_como_endereco_inexistente(sem_dados, tmp_path, rota):
    r = _get(_cli(sem_dados, tmp_path, nome="vies"), rota)
    assert r.status_code == 404 and NAO_EXISTE in r.text


@pytest.mark.parametrize("pagina", ["/", "/execucoes", "/literatura", "/endereco-que-nao-existe", "/estados"])
def test_menu_renderizado_com_dados(com_dados, tmp_path, pagina):
    h = _get(_cli(com_dados, tmp_path, nome="vies"), pagina).text
    sec = _grupo(h, "secretarias")
    assert sec is not None and "<summary>Secretarias estaduais</summary>" in sec
    assert re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', sec) == SECRETARIAS


@pytest.mark.parametrize("pagina", ["/", "/execucoes", "/literatura", "/buscar-texto", "/estados"])
def test_menu_renderizado_sem_dados(sem_dados, tmp_path, pagina):
    h = _get(_cli(sem_dados, tmp_path, nome="vies"), pagina).text
    assert _grupo(h, "secretarias") is None
    assert "Secretarias estaduais" not in _menu(h)
    for alvo, _ in SECRETARIAS:
        assert f'href="{alvo}"' not in _menu(h)


def test_barra_de_vistas_com_e_sem_dados(com_dados, tmp_path):
    h = _get(_cli(com_dados, tmp_path, nome="vies"), "/execucoes").text
    assert '<a href="/execucoes/comparar"' in h
    _esvaziar(com_dados)
    h = _get(_cli(com_dados, tmp_path, nome="vies"), "/execucoes").text
    assert 'href="/execucoes/comparar' not in h


def test_cada_endereco_do_menu_e_das_vistas_abre_com_dados(com_dados, tmp_path):
    cli = _cli(com_dados, tmp_path, nome="vies")
    hrefs = [i["href"] for g in N.grupos("/", banco="vies", dados_estaduais=True) for i in g["itens"]]
    hrefs += [h for _, vs in N.VISTAS for h, _ in vs if N._visivel_no_banco(h, "vies", True)]
    assert {"/estados", "/execucoes/comparar", "/classificadores", "/revisao/achados"} <= set(hrefs)
    t = TestClient(cli.app, raise_server_exceptions=False)
    for h in dict.fromkeys(hrefs):
        assert t.get(h, follow_redirects=True).status_code == 200, h


def test_os_dados_valem_a_cada_pedido(com_dados, tmp_path):
    """O mesmo painel aberto: sem dados, 404; chegam os dados, a tela abre no pedido seguinte; somem, volta o 404."""
    _esvaziar(com_dados)
    cli = TestClient(_cli(com_dados, tmp_path, nome="vies").app, raise_server_exceptions=False)
    assert cli.get("/estados").status_code == 404
    _devolver(com_dados)
    r = cli.get("/estados")
    assert r.status_code == 200 and _grupo(r.text, "secretarias") is not None
    _esvaziar(com_dados)
    assert cli.get("/estados").status_code == 404 and _grupo(cli.get("/").text, "secretarias") is None


# ---------------------------------------------------------------- uma leitura por pedido

def _espiao(monkeypatch):
    chamadas = []
    original = LeituraPainelSQLite.tem_dados_estaduais
    monkeypatch.setattr(LeituraPainelSQLite, "tem_dados_estaduais", lambda self: chamadas.append(1) or original(self))
    return chamadas


@pytest.mark.parametrize("nome, rota, esperado", [
    ("vies", "/", 1), ("vies", "/estados", 1), ("vies", "/achados/1", 1), ("vies", "/endereco-que-nao-existe", 1),
    ("vies", "/static/painel.css", 0), ("demo", "/", 0), ("demo", "/estados", 0), ("demo", "/endereco-que-nao-existe", 0),
    ("real", "/", 0), ("real", "/estados", 0), ("real", "/endereco-que-nao-existe", 0)])
@pytest.mark.parametrize("esvaziar", [False, True], ids=["com", "sem"])
def test_uma_leitura_por_pedido_e_nenhuma_fora_do_vies(com_dados, tmp_path, monkeypatch, nome, rota, esperado, esvaziar):
    if esvaziar:
        _esvaziar(com_dados)
    cli = _cli(com_dados, tmp_path, nome="vies") if nome == "vies" else _demo(com_dados, tmp_path, nome)
    chamadas = _espiao(monkeypatch)
    _get(cli, rota)
    assert len(chamadas) == esperado


def _gid_revisor(cli):
    return re.search(r'Revisor <a href="/admin/grupos/(\d+)">', cli.get("/admin/grupos").text).group(1)


@pytest.mark.parametrize("login, rota, esperado", [
    ("chefe", "/estados", 1), ("chefe", "/admin/grupos", 1), ("chefe", "/admin/grupos/{gid}", 2), ("ana", "/achados/1", 1),
    (None, "/estados", 1), (None, "/", 1)])
def test_uma_leitura_por_pedido_com_autenticacao(com_dados, tmp_path, monkeypatch, login, rota, esperado):
    """Uma leitura para o menu do pedido; a previa do menu da administracao faz a sua (uma por chamada)."""
    cli = _cliente(_vies_com_login(com_dados, tmp_path), login)
    if "{gid}" in rota:
        rota = rota.format(gid=_gid_revisor(cli))
    chamadas = _espiao(monkeypatch)
    cli.get(rota, follow_redirects=False)
    assert len(chamadas) == esperado


# ---------------------------------------------------------------- ancora

@pytest.mark.parametrize("valor", [True, False])
def test_o_painel_segue_a_leitura(banco, com_dados, tmp_path, monkeypatch, valor):  # noqa: F811
    """Ancora: a decisao vem de LeituraPainel*.tem_dados_estaduais; trocada, o painel segue a troca nos dois sentidos."""
    monkeypatch.setattr(LeituraPainelSQLite, "tem_dados_estaduais", lambda self: valor)
    alvo = banco if valor else com_dados                                # o contrario do que o banco de fato tem
    cli = _cli(alvo, tmp_path, nome="vies")
    r = _get(cli, "/estados")
    assert (r.status_code == 404) is (not valor)
    assert (_grupo(_get(cli, "/").text, "secretarias") is not None) is valor


# ---------------------------------------------------------------- com autenticacao

@pytest.mark.parametrize("login, metodo, rota, status", [
    ("chefe", "GET", "/estados", 200), ("ana", "GET", "/estados", 200), ("lia", "GET", "/estados", 200),
    ("ana", "GET", "/achados/1", 200), ("lia", "POST", "/achados/1/verificar", 403),
    ("lia", "POST", "/achados/1/revogar", 403), ("lia", "POST", "/achados/1/desfazer", 403),
    ("lia", "POST", "/achados/1/sugerir", 403),
])
def test_com_dados_as_permissoes_valem_como_nas_outras_telas(com_dados, tmp_path, login, metodo, rota, status):
    cli = _cliente(_vies_com_login(com_dados, tmp_path), login)
    assert cli.get("/estados", follow_redirects=False).status_code == 200      # a tela existe para este perfil
    r = cli.request(metodo, rota, follow_redirects=False)
    assert r.status_code == status, (login, rota)
    assert NAO_EXISTE not in r.text
    if status == 403:
        assert "Seu grupo não tem permissão para esta página ou ação." in r.text


@pytest.mark.parametrize("login", ["chefe", "ana", "lia"])
def test_com_dados_e_login_o_menu_mostra_as_secretarias(com_dados, tmp_path, login):
    h = _cliente(_vies_com_login(com_dados, tmp_path), login).get("/").text
    assert re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', _grupo(h, "secretarias") or "") == SECRETARIAS


@pytest.mark.parametrize("esvaziar", [False, True], ids=["com", "sem"])
def test_previa_do_menu_na_administracao_segue_os_dados(com_dados, tmp_path, esvaziar):
    if esvaziar:
        _esvaziar(com_dados)
    app = _vies_com_login(com_dados, tmp_path)
    cli = _cliente(app, "chefe")
    h = cli.get(f"/admin/grupos/{_gid_revisor(cli)}").text
    previa = re.search(r'<section class="perm-previa"[^>]*>(.*?)</section>', h, re.S).group(1)
    assert ("<span>Secretarias estaduais</span>" in previa) is (not esvaziar)
    assert ("<li>Estados</li>" in previa) is (not esvaziar)


@pytest.mark.parametrize("esvaziar", [False, True], ids=["com", "sem"])
def test_previa_do_visitante_recebe_os_dados(com_dados, tmp_path, monkeypatch, esvaziar):
    """Todas as chamadas de grupos() da previa (incluidas as do Visitante, uma por estado de divulgacao) recebem o valor."""
    if esvaziar:
        _esvaziar(com_dados)
    cli = _cliente(_vies_com_login(com_dados, tmp_path), "chefe")
    gid = re.search(r'Visitante <a href="/admin/grupos/(\d+)">', cli.get("/admin/grupos").text).group(1)
    vistos = []
    original = N.grupos
    monkeypatch.setattr(N, "grupos", lambda *a, **k: vistos.append(k.get("dados_estaduais")) or original(*a, **k))
    r = cli.get(f"/admin/grupos/{gid}")
    assert r.status_code == 200 and r.text.count('class="perm-previa"') >= 2
    assert len(vistos) == r.text.count('class="perm-previa"') and set(vistos) == {not esvaziar}   # uma por previa (o menu da pagina usa o global do Jinja)
    if esvaziar:
        for previa in re.findall(r'<section class="perm-previa"[^>]*>(.*?)</section>', r.text, re.S):
            assert "<span>Secretarias estaduais</span>" not in previa and "<li>Estados</li>" not in previa


def test_o_valor_do_banco_prevalece_sobre_os_dados_da_rota(com_dados, tmp_path, monkeypatch):
    """Uma rota que passe `dados_estaduais` nos seus dados nao esconde o valor lido do banco no menu."""
    from painel import rotas_extras
    capturado = {}
    original = rotas_extras.registrar_todas
    monkeypatch.setattr(rotas_extras, "registrar_todas", lambda c: capturado.setdefault("c", c) and original(c))
    cli = _cli(com_dados, tmp_path, nome="vies")
    c = capturado["c"]

    @c.app.get("/__rota_de_teste__")
    def _rota(request: Request):
        return c.pagina(request, "erro.html", titulo="t", texto="x", dados_estaduais=False)

    h = TestClient(c.app, raise_server_exceptions=False).get("/__rota_de_teste__").text
    assert _grupo(h, "secretarias") is not None
