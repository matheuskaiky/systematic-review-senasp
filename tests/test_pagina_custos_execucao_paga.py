"""Página "Custos das execuções pagas" (só no painel do banco `vies`, com sessão): o Administrador vê todas as pessoas e
todos os pedidos do mês; qualquer outra pessoa vê só os seus. Os números vêm do repositório (OS de dados) e o limite
mensal de cada pessoa vem da sua concessão no banco de contas."""
import html
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from adaptadores.bruto_local import BrutoLocal
from adaptadores.contas_sqlite import ContasSQLite
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from config import consultas as C, vocabulario as V
from dominio import autenticacao as A
from dominio import execucao_paga as EP
from painel.app import Contexto, criar_app
from test_painel import demo  # noqa: F401

SENHA = "senha-de-teste-123"
DADOS_REAIS = (Path(__file__).resolve().parents[1] / "data").resolve()
URL = "/execucoes-pagas/custos"
VAZIO = "Nenhuma execução paga confirmada neste mês."


@pytest.fixture(autouse=True)
def _nunca_abre_o_data_real(monkeypatch):
    original = sqlite3.connect

    def conectar(caminho, *a, **k):
        alvo = Path(str(caminho)).resolve() if str(caminho) != ":memory:" else None
        if alvo is not None and (alvo == DADOS_REAIS or DADOS_REAIS in alvo.parents):
            raise AssertionError(f"teste tentou abrir {alvo}")
        return original(caminho, *a, **k)
    monkeypatch.setattr(sqlite3, "connect", conectar)


@pytest.fixture
def painel(demo, tmp_path):
    return _montar(demo, tmp_path, "vies")


def _montar(demo, tmp_path, banco):
    db, raw = demo
    tmp_path.mkdir(parents=True, exist_ok=True)
    copia = tmp_path / "demo.db"
    shutil.copy(db, copia)
    ctx = Contexto(banco=banco, nome_banco=copia.name, somente_leitura=False, pasta_backup=tmp_path / "b",
                   ufs=dict(C.UFS), status_permitidos=set(V.STATUS) | set(V.STATUS_FINAL_EXTRA),
                   status_definicoes=dict(V.STATUS), hosts_permitidos=("testserver",), autenticacao=True,
                   teto_mensal_por_pessoa_usd=10.0)
    contas = ContasSQLite(tmp_path / "contas.db")
    cli = TestClient(criar_app(LeituraPainelSQLite(copia), lambda: RepositorioSQLite(copia), BrutoLocal(raw), ctx, contas=contas))
    agora = datetime.now(timezone.utc).isoformat()
    contas.definir_admin("chefe", "Chefe", A.hash_senha(SENHA), agora)
    gid = next(g["grupo_id"] for g in contas.grupos() if g["nome"] == "Revisor")
    ids = {"maria": contas.criar_usuario("maria", "Maria", gid, A.hash_senha(SENHA), agora),
           "zuleica": contas.criar_usuario("zuleica", "Zuleica", gid, A.hash_senha(SENHA), agora)}   # login que não aparece no resto da página
    return cli, contas, ids, copia


def _entrar(cli, login):
    cli.cookies.clear()
    cli.post("/entrar", data={"login": login, "senha": SENHA, "proximo": "/", "csrf": _csrf(cli, "/entrar")},
             follow_redirects=False)


def _csrf(cli, caminho):
    m = re.search(r'name="csrf" value="([^"]+)"', cli.get(caminho).text)
    return m.group(1) if m else ""


def _mes_atual_em_utc():
    """Um instante dentro do mês corrente (o meio do mês em Brasília), para os pedidos de teste."""
    hoje = datetime.now(EP.FUSO_DO_MES)
    return datetime(hoje.year, hoje.month, 15, 12, tzinfo=EP.FUSO_DO_MES).astimezone(timezone.utc).isoformat(timespec="seconds")


def _pedido(copia, usuario_id, login, estado, estimativa, custo_real=None):
    r = RepositorioSQLite(copia)
    try:
        pid = r.criar_pedido_execucao_paga(usuario_id=usuario_id, login=login, banco="vies", argumentos=["academico"],
                                           estimativa_usd=estimativa, codigo="ABCD2345", codigo_sal="ab" * 16,
                                           agora="2026-01-01T00:00:00+00:00")
        r.conn.execute("UPDATE pedidos_execucao_paga SET estado = ?, confirmado_em = ?, custo_real_usd = ? WHERE pedido_id = ?",
                       (estado, _mes_atual_em_utc(), custo_real, pid))
        r.conn.commit()
        return pid
    finally:
        r.fechar()


def _texto(r):
    return html.unescape(r.text)


def _cabecalhos(t, tabela_id):
    m = re.search(rf'<table[^>]*id="{tabela_id}".*?</thead>', t, re.S)
    assert m is not None, tabela_id
    return re.findall(r"<th[^>]*>(.*?)</th>", m.group(0))


def _linhas(t, tabela_id):
    m = re.search(rf'<table[^>]*id="{tabela_id}".*?</table>', t, re.S)
    assert m is not None, tabela_id
    corpo = re.search(r"<tbody>(.*?)</tbody>", m.group(0), re.S).group(1)
    return [[re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
            for tr in re.findall(r"<tr>(.*?)</tr>", corpo, re.S)]


# ---------------------------------------------------------------- quem vê o quê

def test_so_no_painel_do_vies(demo, tmp_path):
    cli, _, _, _ = _montar(demo, tmp_path / "real", "real")
    _entrar(cli, "chefe")
    r = cli.get(URL)
    assert r.status_code == 404
    assert "O endereço não existe neste painel." in _texto(r)
    assert r.headers.get("cache-control") == "no-store"
    cli, _, _, _ = _montar(demo, tmp_path / "vies", "vies")                 # e no vies a mesma pessoa abre a página
    _entrar(cli, "chefe")
    assert cli.get(URL).status_code == 200


def test_sem_sessao_vai_para_a_entrada(painel):
    cli, _, _, _ = painel
    r = cli.get(URL, follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"].startswith("/entrar")
    _entrar(cli, "maria")
    assert cli.get(URL).status_code == 200


def test_vazio(painel):
    cli, _, _, _ = painel
    _entrar(cli, "chefe")
    t = _texto(cli.get(URL))
    assert "<h1>Custos das execuções pagas</h1>" in t
    assert f"<p>{VAZIO}</p>" in t
    assert 'id="custos-por-pessoa"' not in t and 'id="custos-pedidos"' not in t


def test_administrador_ve_todos(painel):
    cli, contas, ids, copia = painel
    contas.conceder_execucao_paga(ids["maria"], banco="vies", motivo="m", limite_mensal_usd=5.0, valida_ate=None,
                                  admin_login="chefe", agora=datetime.now(timezone.utc).isoformat())
    a = _pedido(copia, ids["maria"], "maria", "concluido", 1.0, custo_real=1.25)
    b = _pedido(copia, ids["maria"], "maria", "confirmado", 2.0)
    c = _pedido(copia, ids["zuleica"], "zuleica", "falhou", 0.5, custo_real=None)
    _entrar(cli, "chefe")
    t = _texto(cli.get(URL))
    assert _linhas(t, "custos-por-pessoa") == [
        ["maria", "2", "US$ 2,0000", "US$ 1,2500", "US$ 5,0000", "0", "1"],
        ["zuleica", "1", "US$ 0,0000", "US$ 0,0000", "—", "1", "0"],
    ]
    pedidos = _linhas(t, "custos-pedidos")                    # mesmo horário de confirmação: pedido mais novo primeiro
    assert [p[:3] + p[4:7] for p in pedidos] == [
        [str(c), "zuleica", "Falhou", "US$ 0,5000", "—", ""],
        [str(b), "maria", "Confirmado", "US$ 2,0000", "—", ""],
        [str(a), "maria", "Concluído", "US$ 1,0000", "US$ 1,2500", "Custo real acima da estimativa"],
    ]


def test_cabecalhos(painel):
    cli, _, ids, copia = painel
    _pedido(copia, ids["maria"], "maria", "confirmado", 1.0)
    _entrar(cli, "chefe")
    t = _texto(cli.get(URL))
    assert _cabecalhos(t, "custos-por-pessoa") == [
        "Pessoa", "Pedidos", "Reservado", "Custo real", "Limite mensal", "Sem custo real", "Acima da estimativa"]
    assert _cabecalhos(t, "custos-pedidos") == [
        "Pedido", "Pessoa", "Situação", "Confirmado em", "Estimativa", "Custo real", "Alerta"]


def test_outra_pessoa_ve_so_os_seus(painel):
    cli, _, ids, copia = painel
    _pedido(copia, ids["maria"], "maria", "confirmado", 2.0)
    _pedido(copia, ids["zuleica"], "zuleica", "confirmado", 4.0)
    _entrar(cli, "maria")
    t = _texto(cli.get(URL))
    assert _linhas(t, "custos-por-pessoa") == [["maria", "1", "US$ 2,0000", "US$ 0,0000", "—", "0", "0"]]
    pedidos = _linhas(t, "custos-pedidos")
    assert len(pedidos) == 1 and "zuleica" not in t and "US$ 4,0000" not in t
    assert _cabecalhos(t, "custos-pedidos") == [
        "Pedido", "Situação", "Confirmado em", "Estimativa", "Custo real", "Alerta"]          # sem a coluna Pessoa


def test_outra_pessoa_sem_pedidos_ve_o_vazio(painel):
    cli, _, ids, copia = painel
    _pedido(copia, ids["zuleica"], "zuleica", "confirmado", 4.0)
    _entrar(cli, "maria")
    t = _texto(cli.get(URL))
    assert f"<p>{VAZIO}</p>" in t and "zuleica" not in t


def test_mes_no_titulo(painel):
    cli, _, _, _ = painel
    _entrar(cli, "chefe")
    hoje = datetime.now(EP.FUSO_DO_MES)
    meses = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
             "novembro", "dezembro"]
    assert f"<p>Mês de {meses[hoje.month - 1]} de {hoje.year}, no horário de Brasília.</p>" in _texto(cli.get(URL))


# ---------------------------------------------------------------- erros

def test_custo_invalido_no_banco(painel):
    cli, _, ids, copia = painel
    pid = _pedido(copia, ids["maria"], "maria", "concluido", 1.0, custo_real=1.0)
    con = sqlite3.connect(copia)
    con.execute("UPDATE pedidos_execucao_paga SET custo_real_usd = -1 WHERE pedido_id = ?", (pid,))
    con.commit()
    con.close()
    _entrar(cli, "chefe")
    r = cli.get(URL)
    assert r.status_code == 500
    assert "Há um valor de custo fora do formato no banco de dados; nada foi somado." in _texto(r)
    assert "valor de custo inválido no banco" not in r.text


def test_contas_ocupadas(painel, monkeypatch):
    cli, contas, ids, copia = painel
    _pedido(copia, ids["maria"], "maria", "confirmado", 1.0)
    _entrar(cli, "chefe")

    def ocupado(*a, **k):
        raise A.ContasOcupadas("database is locked")
    monkeypatch.setattr(contas, "concessao_execucao_paga", ocupado)
    r = cli.get(URL)
    assert r.status_code == 503 and "database is locked" not in r.text
    assert r.headers.get("cache-control") == "no-store"


def test_repositorio_fechado_depois_de_ler(painel, monkeypatch):
    cli, _, _, _ = painel
    abertos, fechados = [], []
    original_init, original_fechar = RepositorioSQLite.__init__, RepositorioSQLite.fechar

    def init(self, *a, **k):
        abertos.append(self)
        original_init(self, *a, **k)

    def fechar(self):
        fechados.append(self)
        original_fechar(self)
    _entrar(cli, "chefe")
    monkeypatch.setattr(RepositorioSQLite, "__init__", init)
    monkeypatch.setattr(RepositorioSQLite, "fechar", fechar)
    cli.get(URL)
    assert abertos and set(map(id, abertos)) <= set(map(id, fechados))


def test_numeros_vem_do_repositorio(painel, monkeypatch):
    """Reuso, não cópia: a página mostra o que os métodos de dados devolvem."""
    cli, _, ids, _ = painel
    monkeypatch.setattr(RepositorioSQLite, "resumo_mensal_execucao_paga", lambda self, **k: [
        {"usuario_id": ids["maria"], "login": "marcado", "pedidos": 9, "reservado_usd": 1.5, "real_usd": 2.5,
         "sem_custo_real": 3, "acima_da_estimativa": 4}])
    monkeypatch.setattr(RepositorioSQLite, "pedidos_do_mes_execucao_paga", lambda self, **k: [])
    _entrar(cli, "chefe")
    assert _linhas(_texto(cli.get(URL)), "custos-por-pessoa") == [
        ["marcado", "9", "US$ 1,5000", "US$ 2,5000", "—", "3", "4"]]


# ---------------------------------------------------------------- ligações

def test_link_na_minha_conta_so_no_vies(painel):
    cli, _, _, _ = painel
    _entrar(cli, "maria")
    assert f'<a href="{URL}">Seus custos de execuções pagas</a>' in cli.get("/conta").text


def test_link_na_minha_conta_ausente_em_outro_banco(demo, tmp_path):
    cli, _, _, _ = _montar(demo, tmp_path, "real")
    _entrar(cli, "maria")
    assert URL not in cli.get("/conta").text


def test_link_no_bloco_de_execucao_paga(painel):
    cli, _, ids, _ = painel
    _entrar(cli, "chefe")
    t = cli.get(f"/admin/usuarios/{ids['maria']}").text
    m = re.search(r'<section class="cartao"><h2>Execução paga pelo painel</h2>.*?</section>', t, re.S)
    assert m is not None
    bloco = m.group(0)
    assert f'<a href="{URL}">Custos das execuções pagas do mês</a>' in bloco


def test_pagina_acessivel(painel):
    from test_painel_acessibilidade import verificar
    cli, _, ids, copia = painel
    _pedido(copia, ids["maria"], "maria", "concluido", 1.0, custo_real=1.25)
    for login in ("chefe", "maria"):
        _entrar(cli, login)
        t = cli.get(URL).text
        assert 'id="custos-pedidos"' in t and verificar(t) == []


# ---------------------------------------------------------------- bordas: filtro, sem login, erros, revogada, cache

@pytest.mark.parametrize("login", ["chefe", "maria"])
def test_filtro_vai_na_leitura_do_repositorio(painel, monkeypatch, login):
    cli, _, ids, _ = painel
    chamadas = []
    monkeypatch.setattr(RepositorioSQLite, "resumo_mensal_execucao_paga", lambda self, **k: chamadas.append(("resumo", k)) or [])
    monkeypatch.setattr(RepositorioSQLite, "pedidos_do_mes_execucao_paga", lambda self, **k: chamadas.append(("pedidos", k)) or [])
    _entrar(cli, login)
    assert cli.get(URL).status_code == 200
    [(n1, k1), (n2, k2)] = chamadas
    assert (n1, n2) == ("resumo", "pedidos")
    assert k1["banco"] == k2["banco"] == "vies" and k1["agora"] == k2["agora"]
    assert k2["usuario_id"] == (None if login == "chefe" else ids["maria"])


def test_sem_autenticacao_a_rota_nao_existe(demo, tmp_path):
    db, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(db, copia)
    ctx = Contexto(banco="vies", nome_banco=copia.name, somente_leitura=True, pasta_backup=tmp_path / "b",
                   ufs=dict(C.UFS), status_permitidos=set(V.STATUS) | set(V.STATUS_FINAL_EXTRA),
                   status_definicoes=dict(V.STATUS), hosts_permitidos=("testserver",), autenticacao=False)
    app = criar_app(LeituraPainelSQLite(copia), lambda: RepositorioSQLite(copia), BrutoLocal(raw), ctx)
    assert URL not in {getattr(r, "path", None) for r in app.routes}          # nem registrada
    assert TestClient(app).get(URL).status_code == 404


def test_erro_so_na_lista_de_pedidos(painel, monkeypatch):
    cli, _, _, _ = painel

    def falha(self, **k):
        raise ValueError("valor de custo inválido no banco")
    monkeypatch.setattr(RepositorioSQLite, "resumo_mensal_execucao_paga", lambda self, **k: [])
    monkeypatch.setattr(RepositorioSQLite, "pedidos_do_mes_execucao_paga", falha)
    _entrar(cli, "chefe")
    r = cli.get(URL)
    assert r.status_code == 500
    assert "Há um valor de custo fora do formato no banco de dados; nada foi somado." in _texto(r)
    assert "valor de custo inválido no banco" not in r.text


@pytest.mark.parametrize("falha_em", ["resumo", "pedidos"])
def test_repositorio_fechado_tambem_no_erro(painel, monkeypatch, falha_em):
    cli, _, _, _ = painel
    fechados = []
    original_fechar = RepositorioSQLite.fechar

    def erro(self, **k):
        raise ValueError("valor de custo inválido no banco")
    _entrar(cli, "chefe")
    monkeypatch.setattr(RepositorioSQLite, "fechar", lambda self: fechados.append(self) or original_fechar(self))
    monkeypatch.setattr(RepositorioSQLite, "resumo_mensal_execucao_paga", erro if falha_em == "resumo" else (lambda self, **k: []))
    monkeypatch.setattr(RepositorioSQLite, "pedidos_do_mes_execucao_paga", erro)
    assert cli.get(URL).status_code == 500
    assert len(fechados) >= 1


def test_concessao_revogada_nao_da_limite(painel):
    cli, contas, ids, copia = painel
    agora = datetime.now(timezone.utc).isoformat()
    contas.conceder_execucao_paga(ids["maria"], banco="vies", motivo="m", limite_mensal_usd=5.0, valida_ate=None,
                                  admin_login="chefe", agora=agora)
    contas.revogar_execucao_paga(ids["maria"], banco="vies", motivo="fim", admin_login="chefe", agora=agora)
    _pedido(copia, ids["maria"], "maria", "concluido", 1.0, custo_real=0.5)
    _entrar(cli, "chefe")
    assert _linhas(_texto(cli.get(URL)), "custos-por-pessoa")[0][4] == "—"


def test_sem_cache_na_pagina_e_no_erro(painel, monkeypatch):
    cli, _, ids, copia = painel
    _pedido(copia, ids["maria"], "maria", "confirmado", 1.0)
    _entrar(cli, "chefe")
    r = cli.get(URL)
    assert r.status_code == 200 and r.headers.get("cache-control") == "no-store"

    def falha(self, **k):
        raise ValueError("valor de custo inválido no banco")
    monkeypatch.setattr(RepositorioSQLite, "resumo_mensal_execucao_paga", falha)
    r = cli.get(URL)
    assert r.status_code == 500 and r.headers.get("cache-control") == "no-store"



def test_quem_nao_tem_ver_custos_nao_ve_a_pagina_nem_o_link(painel):
    """Custos só para quem tem a permissão ver_custos (como todo custo do painel)."""
    cli, contas, _, _ = painel
    agora = datetime.now(timezone.utc).isoformat()
    gid = contas.criar_grupo("Sem custos", agora)
    contas.definir_permissoes(gid, {"ver_painel"})
    contas.criar_usuario("joaquim", "Joaquim", gid, A.hash_senha(SENHA), agora)
    _entrar(cli, "joaquim")
    assert cli.get(URL).status_code == 403
    assert URL not in cli.get("/conta").text


def test_links_passam_pela_regra_de_permissao():
    """Os dois links usam o pode_seguir com o endereço exato (a regra de todo link para destino restrito)."""
    raiz = Path(__file__).resolve().parents[1] / "painel" / "templates"
    for arq in ("conta.html", "admin_usuario.html"):
        t = (raiz / arq).read_text(encoding="utf-8")
        assert f'{{% if pode_seguir("{URL}") %}}' in t, arq
