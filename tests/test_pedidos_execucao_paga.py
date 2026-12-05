"""Pedidos de execução paga no banco da pesquisa (SQLite e PostgreSQL): criar o pedido com o código já sorteado (só o
hash fica guardado), ler o pedido e o seu histórico, o código e o sal sorteados no adaptador, e as tabelas nunca copiadas
para a nuvem pelo importador."""
import hashlib
import json
import sqlite3

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import execucao_paga as EP

AGORA = "2026-12-01T12:00:00+00:00"
ARGS = ["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1"]
COLUNAS = ["pedido_id", "usuario_id", "login", "banco", "argumentos_json", "comando_sha256", "estimativa_usd", "estado",
           "codigo_sal", "codigo_sha256", "expira_em", "tentativas", "criado_em", "confirmado_em", "run_id",
           "custo_real_usd", "terminado_em"]
GRANDE = 9223372036854775807


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def repo(request, tmp_path):
    if request.param == "sqlite":
        r = RepositorioSQLite(tmp_path / "vies.db")
        yield r
        r.fechar()
        return
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres.conexao import chaves_do_banco, criar_pool
    from adaptadores.repositorio_postgres import RepositorioPostgres
    url = request.getfixturevalue("pg_url")
    M.aplicar(url)
    pool = criar_pool(url, maximo=4)
    r = RepositorioPostgres(pool, chaves_do_banco(pool))
    yield r
    r.fechar()
    pool.close()


def _criar(repo, **m):
    a = dict(usuario_id=7, login="maria", banco="vies", argumentos=list(ARGS), estimativa_usd=0.05, codigo="ABCD2345",
             codigo_sal="0f" * 16, agora=AGORA)
    a.update(m)
    return repo.criar_pedido_execucao_paga(**a)


# ---------------------------------------------------------------- criar e ler

def test_criar_grava_o_pedido_e_o_historico(repo):
    pid = _criar(repo)
    assert isinstance(pid, int) and not isinstance(pid, bool)
    p = repo.pedido_execucao_paga(pid)
    assert list(p) == COLUNAS
    assert p == {
        "pedido_id": pid, "usuario_id": 7, "login": "maria", "banco": "vies",
        "argumentos_json": '["academico","--banco","vies","--termos","LA1","--paginas","1"]',
        "comando_sha256": EP.comando_sha256(ARGS), "estimativa_usd": 0.05, "estado": "aguardando_codigo",
        "codigo_sal": "0f" * 16, "codigo_sha256": hashlib.sha256(("0f" * 16 + ":ABCD2345").encode()).hexdigest(),
        "expira_em": "2026-12-01T12:10:00+00:00", "tentativas": 0, "criado_em": AGORA, "confirmado_em": None,
        "run_id": None, "custo_real_usd": None, "terminado_em": None}
    assert repo.historico_pedido_execucao_paga(pid) == [
        {"quando": AGORA, "de_estado": None, "para_estado": "aguardando_codigo", "detalhe": None}]


def test_o_codigo_guardado_confere_com_o_dominio(repo):
    """O pedido lido do banco serve direto para verificar_codigo: o código certo dá ok, o errado não."""
    from datetime import datetime, timezone
    pid = _criar(repo)
    p = repo.pedido_execucao_paga(pid)
    agora = datetime(2026, 12, 1, 12, 5, tzinfo=timezone.utc)
    assert EP.verificar_codigo(p, "abcd-2345", agora) == "ok"
    assert EP.verificar_codigo(p, "ABCD2346", agora) == "invalido"
    assert EP.verificar_codigo(p, "ABCD2345", datetime(2026, 12, 1, 12, 10, tzinfo=timezone.utc)) == "expirado"


def test_validade_no_fuso_do_agora(repo):
    pid = _criar(repo, agora="2026-12-01T09:00:00-03:00")
    assert repo.pedido_execucao_paga(pid)["expira_em"] == "2026-12-01T09:10:00-03:00"


def test_argumentos_guardados_crus_e_com_acentos(repo):
    args = ["triar-escopo", "--banco", "vies", "--prompt", "Avalie a relevância\ndo artigo"]
    pid = _criar(repo, argumentos=args)
    p = repo.pedido_execucao_paga(pid)
    assert json.loads(p["argumentos_json"]) == args
    assert p["argumentos_json"] == json.dumps(args, ensure_ascii=False, separators=(",", ":"))
    assert p["comando_sha256"] == EP.comando_sha256(args)


def test_pedidos_sao_independentes(repo):
    a, b = _criar(repo), _criar(repo, codigo="WXYZ6789")
    assert a != b
    assert repo.pedido_execucao_paga(a)["codigo_sha256"] != repo.pedido_execucao_paga(b)["codigo_sha256"]


def test_chamadas_identicas_criam_dois_pedidos(repo):
    """Cada prévia é um pedido novo, mesmo com as mesmas entradas: nada é mesclado."""
    a, b = _criar(repo), _criar(repo)
    assert a != b
    pa, pb = repo.pedido_execucao_paga(a), repo.pedido_execucao_paga(b)
    assert {k: v for k, v in pa.items() if k != "pedido_id"} == {k: v for k, v in pb.items() if k != "pedido_id"}
    assert len(repo.historico_pedido_execucao_paga(a)) == len(repo.historico_pedido_execucao_paga(b)) == 1


def test_pedido_e_historico_na_mesma_transacao(repo):
    """Se a linha do histórico não grava, o pedido também não fica."""
    primeiro = _criar(repo)
    assert repo.pedido_execucao_paga(primeiro) is not None
    repo.conn.execute("DROP TABLE historico_pedidos_execucao_paga")
    repo.conn.commit()
    with pytest.raises(Exception):
        _criar(repo)
    assert not repo.conn.in_transaction                     # o próprio método desfez: nada pendente na conexão
    assert repo.conn.execute("SELECT count(*) FROM pedidos_execucao_paga").fetchone()[0] == 1


def test_historico_em_ordem_de_gravacao(repo):
    """Ordem pelo id (a ordem de gravação), não pelo horário."""
    pid = _criar(repo)
    for quando, de, para in [("2026-12-01T11:00:00+00:00", "aguardando_codigo", "confirmado"),
                             ("2026-12-01T10:00:00+00:00", "confirmado", "em_execucao")]:
        repo.conn.execute("INSERT INTO historico_pedidos_execucao_paga (pedido_id, quando, de_estado, para_estado, detalhe) "
                          "VALUES (?, ?, ?, ?, 'x')", (pid, quando, de, para))
    repo.conn.commit()
    outro = _criar(repo)
    assert [h["para_estado"] for h in repo.historico_pedido_execucao_paga(pid)] == [
        "aguardando_codigo", "confirmado", "em_execucao"]
    assert [h["quando"] for h in repo.historico_pedido_execucao_paga(pid)] == [
        AGORA, "2026-12-01T11:00:00+00:00", "2026-12-01T10:00:00+00:00"]
    assert len(repo.historico_pedido_execucao_paga(outro)) == 1


def test_criar_nao_guarda_o_codigo_em_texto(repo):
    pid = _criar(repo)
    p = repo.pedido_execucao_paga(pid)
    assert "ABCD2345" not in json.dumps(p) and "ABCD2345" not in json.dumps(repo.historico_pedido_execucao_paga(pid))


@pytest.mark.parametrize("pid", [999, 0, -1, None, "1", True, 1.0, GRANDE + 1, 10 ** 30])
def test_ler_pedido_inexistente_ou_id_de_outro_tipo(repo, pid):
    _criar(repo)
    assert repo.pedido_execucao_paga(pid) is None
    assert repo.historico_pedido_execucao_paga(pid) == []


# ---------------------------------------------------------------- recusas, na ordem, sem gravar nada

ARG_MSG = "argumentos precisa ser uma lista não vazia de textos"


@pytest.mark.parametrize("mudancas, mensagem", [
    ({"banco": "real"}, EP.M_BANCO),
    ({"banco": []}, EP.M_BANCO),
    ({"banco": "real", "agora": None}, EP.M_BANCO),                                 # banco antes de tudo
    ({"agora": "2026-12-01T12:00:00"}, "agora precisa ter fuso horário"),
    ({"agora": None, "usuario_id": None}, "agora precisa ter fuso horário"),          # agora antes do usuário
    ({"usuario_id": None}, "usuario_id inválido"),
    ({"usuario_id": True}, "usuario_id inválido"),
    ({"usuario_id": 0}, "usuario_id inválido"),
    ({"usuario_id": GRANDE + 1}, "usuario_id inválido"),
    ({"usuario_id": "7"}, "usuario_id inválido"),
    ({"usuario_id": None, "login": None}, "usuario_id inválido"),                    # usuário antes do login
    ({"login": None}, "login inválido"),
    ({"login": "  "}, "login inválido"),
    ({"login": "ma\x00ria"}, "login inválido"),
    ({"login": "ma\ud800ria"}, "login inválido"),
    ({"login": None, "argumentos": []}, "login inválido"),                           # login antes dos argumentos
    ({"argumentos": []}, ARG_MSG),
    ({"argumentos": None}, ARG_MSG),
    ({"argumentos": ("academico",)}, ARG_MSG),
    ({"argumentos": ["academico", 1]}, ARG_MSG),
    ({"argumentos": ["academico", "a\x00b"]}, ARG_MSG),                              # o PostgreSQL não guarda NUL
    ({"argumentos": ["academico", "a\ud800b"]}, ARG_MSG),                            # nem texto que não vira UTF-8
    ({"argumentos": [], "estimativa_usd": None}, ARG_MSG),                           # argumentos antes da estimativa
    ({"estimativa_usd": None}, "estimativa_usd inválida"),
    ({"estimativa_usd": -0.01}, "estimativa_usd inválida"),
    ({"estimativa_usd": True}, "estimativa_usd inválida"),
    ({"estimativa_usd": float("nan")}, "estimativa_usd inválida"),
    ({"estimativa_usd": 10 ** 9 + 1}, "estimativa_usd inválida"),
    ({"estimativa_usd": None, "codigo": "x"}, "estimativa_usd inválida"),           # estimativa antes do código
    ({"codigo": "abcd2345"}, "codigo inválido"),                                     # tem de vir já normalizado
    ({"codigo": "ABCD-2345"}, "codigo inválido"),
    ({"codigo": "ABCD234O"}, "codigo inválido"),
    ({"codigo": None}, "codigo inválido"),
    ({"codigo": None, "codigo_sal": None}, "codigo inválido"),                       # código antes do sal
    ({"codigo_sal": ""}, "codigo_sal inválido"),
    ({"codigo_sal": "sé"}, "codigo_sal inválido"),
    ({"codigo_sal": None}, "codigo_sal inválido"),
    ({"codigo_sal": 5}, "codigo_sal inválido"),
    ({"codigo_sal": "a\x00b"}, "codigo_sal inválido"),                              # o PostgreSQL não guarda NUL
    ({"codigo_sal": "AB" * 16}, "codigo_sal inválido"),                              # só hexadecimal minúsculo
    ({"codigo_sal": "0f" * 15 + "0"}, "codigo_sal inválido"),                        # 31 caracteres
    ({"codigo_sal": "0f" * 17}, "codigo_sal inválido"),                              # 34 caracteres
    ({"codigo_sal": "s"}, "codigo_sal inválido"),
    ({"codigo_sal": "g" * 32}, "codigo_sal inválido"),                               # minúsculo, 32, mas não hexadecimal
    ({"codigo_sal": "0f" * 16 + "\n"}, "codigo_sal inválido"),
    ({"estimativa_usd": 0}, None),                                                   # estimativa zero é aceita
    ({"estimativa_usd": 10 ** 9}, None),
])
def test_criar_recusa_na_ordem(repo, mudancas, mensagem):
    if mensagem is None:
        assert isinstance(_criar(repo, **mudancas), int)
        return
    with pytest.raises(ValueError) as e:
        _criar(repo, **mudancas)
    assert str(e.value) == mensagem
    assert repo.pedido_execucao_paga(1) is None


@pytest.mark.parametrize("valor", [["a", "b\x00"], ["a\ud800"]])
def test_comando_sha256_recusa_texto_que_nao_vira_utf8(valor):
    with pytest.raises(ValueError, match=f"^{ARG_MSG}$"):
        EP.comando_sha256(valor)


def test_validade_do_codigo_vem_do_dominio(repo, monkeypatch):
    monkeypatch.setattr(EP, "MINUTOS_VALIDADE_CODIGO", 3)
    pid = _criar(repo)
    assert repo.pedido_execucao_paga(pid)["expira_em"] == "2026-12-01T12:03:00+00:00"


def test_constante_da_validade():
    assert EP.MINUTOS_VALIDADE_CODIGO == 10


# ---------------------------------------------------------------- código e sal sorteados no adaptador

def test_codigo_sorteado_e_valido_e_varia():
    from adaptadores import codigo_confirmacao as K
    codigos = {K.gerar_codigo() for _ in range(200)}
    assert all(EP.normalizar_codigo(c) == c for c in codigos)
    assert len(codigos) > 190


def test_codigo_e_sal_usam_o_sorteio_criptografico(monkeypatch):
    from adaptadores import codigo_confirmacao as K
    escolhas, sais = [], []
    monkeypatch.setattr(K.secrets, "choice", lambda seq: escolhas.append(seq) or seq[0])
    monkeypatch.setattr(K.secrets, "token_hex", lambda n: sais.append(n) or "ab" * n)
    assert K.gerar_codigo() == EP.ALFABETO_CODIGO[0] * EP.TAMANHO_CODIGO
    assert escolhas == [EP.ALFABETO_CODIGO] * EP.TAMANHO_CODIGO
    assert K.gerar_sal() == "ab" * 16 and sais == [16]


# ---------------------------------------------------------------- esquema e importação

def test_tabelas_no_sqlite(tmp_path):
    r = RepositorioSQLite(tmp_path / "v.db")
    r.fechar()
    con = sqlite3.connect(tmp_path / "v.db")
    assert [c[1] for c in con.execute("PRAGMA table_info(pedidos_execucao_paga)")] == COLUNAS + ["versao_cadastro"]
    assert [c[1] for c in con.execute("PRAGMA table_info(historico_pedidos_execucao_paga)")] == [
        "id", "pedido_id", "quando", "de_estado", "para_estado", "detalhe"]


@pytest.mark.postgres
def test_pedidos_nunca_sao_copiados_para_a_nuvem(pg_url, tmp_path):
    """Um pedido confirmado em outro banco nunca pode virar execução na nuvem."""
    import psycopg
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import importador as I
    assert {"pedidos_execucao_paga", "historico_pedidos_execucao_paga"} <= set(I.NUNCA_COPIADAS)
    local = RepositorioSQLite(tmp_path / "p.db")
    _criar(local)
    local.fechar()
    M.aplicar(pg_url)
    relatorio = I.importar(tmp_path / "p.db", pg_url)
    assert "pedidos_execucao_paga" not in relatorio and "historico_pedidos_execucao_paga" not in relatorio
    with psycopg.connect(pg_url) as c:
        assert c.execute("SELECT count(*) FROM pedidos_execucao_paga").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM historico_pedidos_execucao_paga").fetchone()[0] == 0
