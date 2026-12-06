"""Carga automática do cadastro de termos do banco `vies`: além da primeira busca (`rodar`), o cadastro vazio recebe os
conjuntos de `config/consultas.py` logo depois de `pg-migrar --banco vies` aplicar o esquema no PostgreSQL e quando o
painel sobe no banco `vies` (fora da demonstração, do simulado e do --somente-leitura). A carga é a de
`garantir_cadastro`: não muda nada num cadastro que já tem linhas. O banco real nunca recebe cadastro.
Os testes com PostgreSQL pedem PG_TESTE_URL; nenhum teste abre conexão de rede além do PostgreSQL local de teste."""
import sqlite3
import sys
import time
import types
from datetime import datetime, timedelta, timezone

import pytest

import config.settings as S
import main
from adaptadores import migrador_postgres as M
from adaptadores.repositorio_sqlite import RepositorioSQLite
from config import consultas as C
from dominio.erros import ErroCadastroTermos

SEMEOU = "Cadastro de termos do banco vies carregado com os conjuntos iniciais."
JA_TINHA = "Cadastro de termos do banco vies já tem termos: nada mudou."
EM_DIA = "Esquema PostgreSQL em dia: nenhuma migração pendente."
CODIGOS = {t.id for ts in C.CONJUNTOS_LITERATURA.values() for t in ts}
CONJUNTOS = set(C.CONJUNTOS_LITERATURA)
TABELAS_CADASTRO = ("conjuntos_termos", "termos_cadastro", "historico_termos")


# ---------------------------------------------------------------- apoio

def _cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["main.py", *argv])
    main.main()


@pytest.fixture
def local(ambiente_cli, monkeypatch):
    """Banco local, brutos e contas no tmp: nenhum teste abre o banco de verdade de data/."""
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "busca.db")
    monkeypatch.setitem(S.OPCOES["local"], "raiz", ambiente_cli / "data" / "raw")
    for v in ("CLOUD_RUN_EXECUTION", "JOB_ADMINISTRATIVO", "DB_BACKEND"):
        monkeypatch.delenv(v, raising=False)
    return ambiente_cli


def _bancos_sqlite(pasta):
    return sorted(p.relative_to(pasta).as_posix() for p in pasta.rglob("*.db"))


class _RepoEspiao:
    def __init__(self, resposta):
        self.resposta, self.chamadas = resposta, []

    def garantir_cadastro(self, conjuntos, agora):
        self.chamadas.append((conjuntos, agora))
        if isinstance(self.resposta, BaseException):
            raise self.resposta
        return self.resposta


def _espiao_do_ajudante(monkeypatch, resposta=True, eventos=None):
    """Troca `main._semear_cadastro_vies` por um espião que registra o repositório recebido."""
    vistos = []

    def espiao(repo):
        vistos.append(repo)
        if eventos is not None:
            eventos.append("semear")
        if isinstance(resposta, BaseException):
            raise resposta
        return resposta
    monkeypatch.setattr(main, "_semear_cadastro_vies", espiao, raising=False)
    return vistos


def _sem_ajudante(monkeypatch):
    monkeypatch.setattr(main, "_semear_cadastro_vies", lambda repo: pytest.fail("o cadastro não deveria ser carregado"),
                        raising=False)


# ---------------------------------------------------------------- A. o ajudante e o seu uso em `rodar`

@pytest.mark.parametrize("resposta", [True, False])
def test_ajudante_devolve_o_que_garantir_cadastro_devolve(monkeypatch, resposta):
    marcador = {"A": ("marcador",)}
    monkeypatch.setattr(C, "CONJUNTOS_LITERATURA", marcador)        # lido na hora da chamada, de config/consultas.py
    repo = _RepoEspiao(resposta)
    antes = datetime.now(timezone.utc)
    assert main._semear_cadastro_vies(repo) is resposta
    depois = datetime.now(timezone.utc)
    assert len(repo.chamadas) == 1
    conjuntos, agora = repo.chamadas[0]
    assert conjuntos is marcador
    assert isinstance(agora, str)
    instante = datetime.fromisoformat(agora)
    assert instante.utcoffset() == timedelta(0) and agora == instante.isoformat()
    assert antes <= instante <= depois


def test_ajudante_deixa_passar_o_erro_do_cadastro():
    erro = ErroCadastroTermos("Conjunto inválido na carga inicial: x.")
    with pytest.raises(ErroCadastroTermos) as e:
        main._semear_cadastro_vies(_RepoEspiao(erro))
    assert e.value is erro


@pytest.fixture
def busca_falsa(local, monkeypatch):
    """`buscar-literatura` no vies com a API respondendo um arquivo sintético (sem rede)."""
    import json
    import logging
    import pathlib
    from adaptadores import busca_perplexity as modulo_perplexity
    texto = (pathlib.Path(__file__).parent / "fixtures" / "sintetico" / "perplexity_search_sintetico.json").read_text(
        encoding="utf-8")

    class _Resp:
        ok = True

        def __init__(self, t):
            self.text, self.content = t, t.encode()

        def json(self):
            return json.loads(self.text)
    monkeypatch.setattr(modulo_perplexity, "chamar", lambda metodo, url, **kw: {
        "resp": _Resp(texto), "http_status": 200, "latencia_ms": 4, "tentativas": 1, "erro": None,
        "latencia_total_ms": 4, "historico": [], "corpo_erro": None})
    monkeypatch.setenv("PERPLEXITY_API_KEY", "CHAVE-FALSA-PPLX")
    monkeypatch.setenv("SERPAPI_KEY", "CHAVE-FALSA-SERP")
    logging.disable(logging.CRITICAL)
    yield local
    logging.disable(logging.NOTSET)


def test_rodar_carrega_o_cadastro_pelo_ajudante_com_o_repositorio_do_comando(busca_falsa, monkeypatch):
    dentro, vistos, garantias = [False], [], []
    original = RepositorioSQLite.garantir_cadastro

    def garantir(self, conjuntos, agora):
        garantias.append((self, dentro[0]))
        return original(self, conjuntos, agora)
    monkeypatch.setattr(RepositorioSQLite, "garantir_cadastro", garantir)

    def espiao(repo):
        vistos.append(repo)
        dentro[0] = True
        try:
            return repo.garantir_cadastro(C.CONJUNTOS_LITERATURA, datetime.now(timezone.utc).isoformat())
        finally:
            dentro[0] = False
    monkeypatch.setattr(main, "_semear_cadastro_vies", espiao, raising=False)
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1")
    assert len(vistos) == 1
    assert garantias == [(vistos[0], True)]                  # nenhuma carga fora do ajudante
    assert isinstance(vistos[0], RepositorioSQLite)
    vies = busca_falsa / "data" / "vies" / "busca.db"
    c = sqlite3.connect(vies)
    try:
        assert {r for (r,) in c.execute("SELECT codigo FROM termos_cadastro")} == CODIGOS
        assert c.execute("SELECT COUNT(*) FROM execucoes").fetchone()[0] == 1
    finally:
        c.close()


# ---------------------------------------------------------------- B. pg-migrar (PostgreSQL de teste)

def _cadastro_pg(url, esquema):
    import psycopg
    with psycopg.connect(url) as c:
        return {t: sorted(c.execute(f'SELECT * FROM "{esquema}"."{t}"').fetchall(), key=repr) for t in TABELAS_CADASTRO}


def _tabelas_pg(url, esquema):
    import psycopg
    with psycopg.connect(url) as c:
        return {t for (t,) in c.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
                                         (esquema,))}


def _outras_conexoes(url):
    """Conexões abertas no banco de teste além desta; espera até 3 s o servidor encerrar as recém-fechadas."""
    import psycopg
    n = None
    for _ in range(30):
        with psycopg.connect(url) as c:
            n = c.execute("SELECT COUNT(*) FROM pg_stat_activity WHERE datname = current_database() "
                          "AND pid <> pg_backend_pid()").fetchone()[0]
        if n == 0:
            return 0
        time.sleep(.1)
    return n


# o ambiente de quem migra: à mão (só a URL direta) e o Job da nuvem (a imagem traz DB_BACKEND=postgres, sem DATABASE_URL)
AMBIENTES = [pytest.param({}, id="manual"), pytest.param({"DB_BACKEND": "postgres"}, id="job")]


@pytest.mark.postgres
@pytest.mark.parametrize("ambiente", AMBIENTES)
def test_pg_migrar_vies_carrega_o_cadastro_vazio_e_depois_nao_muda_nada(local, pg_url, monkeypatch, capsys, ambiente):
    monkeypatch.setenv("DATABASE_URL_DIRECT", pg_url)
    for k, v in ambiente.items():
        monkeypatch.setenv(k, v)
    _cli(monkeypatch, "pg-migrar", "--banco", "vies")
    linhas = capsys.readouterr().out.splitlines()
    assert len(linhas) == 2 and linhas[0].startswith("Migrações aplicadas: V0001_compatibilidade.sql")
    assert linhas[1] == SEMEOU
    cad = _cadastro_pg(pg_url, "vies")
    assert {r[0] for r in cad["termos_cadastro"]} == CODIGOS
    assert {r[0] for r in cad["conjuntos_termos"]} == CONJUNTOS
    assert len(cad["historico_termos"]) == len(CODIGOS) + len(CONJUNTOS)
    assert _tabelas_pg(pg_url, "public") == set()                   # o esquema do banco real não é tocado
    assert _bancos_sqlite(local) == []                              # nenhum banco local foi aberto
    assert _outras_conexoes(pg_url) == 0                            # o repositório foi fechado
    _cli(monkeypatch, "pg-migrar", "--banco", "vies")
    assert capsys.readouterr().out.splitlines() == [EM_DIA, JA_TINHA]
    assert _cadastro_pg(pg_url, "vies") == cad                      # linhas e datas (criado_em, em) idênticas
    assert _bancos_sqlite(local) == [] and _outras_conexoes(pg_url) == 0


@pytest.mark.postgres
@pytest.mark.parametrize("ja_tem", ["termo", "conjunto"])
def test_pg_migrar_vies_mantem_o_cadastro_editado_a_mao(local, pg_url, monkeypatch, capsys, ja_tem):
    import psycopg
    M.aplicar(pg_url, esquema="vies")
    with psycopg.connect(pg_url) as c:
        c.execute("INSERT INTO vies.conjuntos_termos (nome, descricao, criado_em) VALUES "
                  "('Q', 'Conjunto à mão', '2026-12-01T10:00:00+00:00')")
        if ja_tem == "termo":
            c.execute("INSERT INTO vies.termos_cadastro (codigo, texto, chave, idioma, grupo, conjunto, criado_em) VALUES "
                      "('LQ1', 'texto à mão', 'texto a mao', 'pt', 'grupo_q', 'Q', '2026-12-01T10:00:00+00:00')")
    antes = _cadastro_pg(pg_url, "vies")
    monkeypatch.setenv("DATABASE_URL_DIRECT", pg_url)
    _cli(monkeypatch, "pg-migrar", "--banco", "vies")
    assert capsys.readouterr().out.splitlines() == [EM_DIA, JA_TINHA]
    assert _cadastro_pg(pg_url, "vies") == antes
    assert _bancos_sqlite(local) == []


@pytest.mark.postgres
@pytest.mark.parametrize("argv", [["pg-migrar"], ["pg-migrar", "--banco", "real"]])
def test_pg_migrar_real_nao_abre_repositorio_nem_carrega_cadastro(local, pg_url, monkeypatch, capsys, argv):
    monkeypatch.setenv("DATABASE_URL_DIRECT", pg_url)
    _sem_ajudante(monkeypatch)
    monkeypatch.setattr(main, "Fabrica", lambda *a, **k: pytest.fail("pg-migrar do banco real não abre repositório"))
    # nenhum caminho de abrir repositório ou pool, por qualquer referência
    import composicao
    from adaptadores import repositorio_postgres, repositorio_sqlite
    monkeypatch.setattr(composicao.Fabrica, "_pool_postgres",
                        staticmethod(lambda *a, **k: pytest.fail("pg-migrar do banco real não abre pool")))
    for cls in (repositorio_postgres.RepositorioPostgres, repositorio_sqlite.RepositorioSQLite):
        monkeypatch.setattr(cls, "__init__", lambda self, *a, **k: pytest.fail("pg-migrar do banco real não abre repositório"))
    _cli(monkeypatch, *argv)
    linhas = capsys.readouterr().out.splitlines()
    assert len(linhas) == 1 and linhas[0].startswith("Migrações aplicadas: V0001_compatibilidade.sql")
    _cli(monkeypatch, *argv)
    assert capsys.readouterr().out.splitlines() == [EM_DIA]
    assert _cadastro_pg(pg_url, "public") == {t: [] for t in TABELAS_CADASTRO}
    assert _tabelas_pg(pg_url, "vies") == set() and _bancos_sqlite(local) == []


@pytest.mark.postgres
def test_pg_migrar_vies_erro_do_cadastro_encerra_com_o_texto_e_fecha_o_repositorio(local, pg_url, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL_DIRECT", pg_url)
    vistos = _espiao_do_ajudante(monkeypatch, ErroCadastroTermos("Conjunto inválido na carga inicial: x."))
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "pg-migrar", "--banco", "vies")
    assert str(e.value) == "Conjunto inválido na carga inicial: x."
    assert len(vistos) == 1
    linhas = capsys.readouterr().out.splitlines()
    assert len(linhas) == 1 and linhas[0].startswith("Migrações aplicadas: ")   # a migração foi aplicada e dita antes
    assert M.pendentes(pg_url, esquema="vies") == []
    assert _outras_conexoes(pg_url) == 0 and _bancos_sqlite(local) == []


@pytest.mark.postgres
@pytest.mark.parametrize("resposta, esperado", [(True, SEMEOU), (False, JA_TINHA)])
def test_pg_migrar_vies_imprime_conforme_o_ajudante(local, pg_url, monkeypatch, capsys, resposta, esperado):
    monkeypatch.setenv("DATABASE_URL_DIRECT", pg_url)
    vistos = _espiao_do_ajudante(monkeypatch, resposta)
    _cli(monkeypatch, "pg-migrar", "--banco", "vies")
    linhas = capsys.readouterr().out.splitlines()
    assert len(linhas) == 2 and linhas[0].startswith("Migrações aplicadas: ") and linhas[1] == esperado
    assert len(vistos) == 1 and hasattr(vistos[0], "garantir_cadastro")
    assert _cadastro_pg(pg_url, "vies") == {t: [] for t in TABELAS_CADASTRO}    # o espião não grava


# ---------------------------------------------------------------- C. o painel ao subir

@pytest.fixture
def painel_sem_servidor(local, monkeypatch):
    """O painel monta tudo e não serve: `criar_app` só registra a fábrica e `uvicorn.run` só registra que serviria."""
    import uvicorn
    import painel.app as painel_app
    registro = {"eventos": [], "fabricas": []}
    monkeypatch.setattr(painel_app, "criar_app", lambda leitura, novo_repo, bruto, contexto, **kw:
                        registro["fabricas"].append(novo_repo.__self__) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: registro["eventos"].append("servir"))
    return registro


def test_painel_vies_carrega_pelo_ajudante_com_o_repositorio_da_fabrica_antes_de_servir(painel_sem_servidor, monkeypatch,
                                                                                         capsys):
    reg = painel_sem_servidor
    vistos = _espiao_do_ajudante(monkeypatch, True, reg["eventos"])
    _cli(monkeypatch, "painel", "--banco", "vies")
    assert reg["eventos"] == ["semear", "servir"]
    assert len(vistos) == 1 and vistos[0] is reg["fabricas"][0].repo
    assert capsys.readouterr().out.splitlines().count(SEMEOU) == 1


def test_painel_vies_nao_imprime_nada_quando_o_cadastro_ja_tem_termos(painel_sem_servidor, monkeypatch, capsys):
    reg = painel_sem_servidor
    vistos = _espiao_do_ajudante(monkeypatch, False, reg["eventos"])
    _cli(monkeypatch, "painel", "--banco", "vies")
    assert reg["eventos"] == ["semear", "servir"] and len(vistos) == 1
    saida = capsys.readouterr().out
    assert "Cadastro de termos" not in saida and SEMEOU not in saida and JA_TINHA not in saida


def test_painel_vies_num_banco_novo_carrega_o_cadastro_uma_vez(local, painel_sem_servidor, monkeypatch, capsys):
    """Sem espião: o banco vies novo sai do primeiro arranque com os conjuntos da configuração; o segundo não muda nada."""
    vies = local / "data" / "vies" / "busca.db"
    _cli(monkeypatch, "painel", "--banco", "vies")
    assert capsys.readouterr().out.splitlines().count(SEMEOU) == 1
    c = sqlite3.connect(vies)
    try:
        antes = {t: sorted(c.execute(f"SELECT * FROM {t}").fetchall(), key=repr) for t in TABELAS_CADASTRO}
    finally:
        c.close()
    assert {r[0] for r in antes["termos_cadastro"]} == CODIGOS and {r[0] for r in antes["conjuntos_termos"]} == CONJUNTOS
    _cli(monkeypatch, "painel", "--banco", "vies")
    assert "Cadastro de termos" not in capsys.readouterr().out
    c = sqlite3.connect(vies)
    try:
        assert {t: sorted(c.execute(f"SELECT * FROM {t}").fetchall(), key=repr) for t in TABELAS_CADASTRO} == antes
    finally:
        c.close()


def test_painel_vies_erro_do_cadastro_encerra_antes_de_servir(painel_sem_servidor, monkeypatch):
    reg = painel_sem_servidor
    vistos = _espiao_do_ajudante(monkeypatch, ErroCadastroTermos("Termo repetido na carga inicial: LA1."), reg["eventos"])
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "painel", "--banco", "vies")
    assert str(e.value) == "Termo repetido na carga inicial: LA1."
    assert len(vistos) == 1 and reg["eventos"] == ["semear"]


@pytest.mark.parametrize("argv", [["painel"], ["painel", "--banco", "real"], ["painel", "--somente-leitura"],
                                  ["painel", "--simulado"], ["painel", "--simulado", "--somente-leitura"]])
def test_painel_fora_do_vies_nao_carrega_cadastro(painel_sem_servidor, monkeypatch, capsys, argv):
    _sem_ajudante(monkeypatch)
    _cli(monkeypatch, *argv)
    assert painel_sem_servidor["eventos"] == ["servir"]
    assert "Cadastro de termos" not in capsys.readouterr().out


def test_painel_vies_somente_leitura_nao_carrega_cadastro(local, painel_sem_servidor, monkeypatch, capsys):
    vies = local / "data" / "vies" / "busca.db"
    vies.parent.mkdir(parents=True)
    RepositorioSQLite(vies).fechar()                                # banco vies em dia e com o cadastro vazio
    _sem_ajudante(monkeypatch)
    _cli(monkeypatch, "painel", "--banco", "vies", "--somente-leitura")
    assert painel_sem_servidor["eventos"] == ["servir"]
    assert "Cadastro de termos" not in capsys.readouterr().out
    c = sqlite3.connect(vies)
    try:
        assert [c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABELAS_CADASTRO] == [0, 0, 0]
    finally:
        c.close()


def _ns(**kw):
    base = dict(host="127.0.0.1", porta=8000, somente_leitura=False, demo=False, simulado=False, servidor=False,
                banco="vies")
    base.update(kw)
    return types.SimpleNamespace(**base)


def test_painel_simulado_com_banco_vies_no_namespace_nao_carrega_cadastro(painel_sem_servidor, monkeypatch, capsys):
    from composicao import Fabrica
    _sem_ajudante(monkeypatch)
    main.abrir_painel(_ns(simulado=True), Fabrica(simulado=True))
    assert painel_sem_servidor["eventos"] == ["servir"]
    assert "Cadastro de termos" not in capsys.readouterr().out


@pytest.mark.parametrize("servidor", [False, True])
def test_demonstracao_com_banco_vies_no_namespace_nao_carrega_cadastro(painel_sem_servidor, copiar_demo, monkeypatch,
                                                                        capsys, servidor):
    from composicao import Fabrica
    banco, _ = copiar_demo("demo_semear")
    monkeypatch.setattr(S, "DATA_DIR", banco.parent)
    if servidor:
        monkeypatch.setenv("PAINEL_HOSTS", "revisao.exemplo.br")
    _sem_ajudante(monkeypatch)
    main.abrir_painel(_ns(demo=True, servidor=servidor), Fabrica(demo=True))
    assert painel_sem_servidor["eventos"] == ["servir"]
    assert "Cadastro de termos" not in capsys.readouterr().out


# ---------------------------------------------------------------- C. o painel ao subir no PostgreSQL

@pytest.mark.postgres
def test_painel_vies_no_postgres_confere_o_esquema_antes_de_carregar(painel_sem_servidor, pg_url, monkeypatch, capsys):
    monkeypatch.setenv("DB_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", pg_url)
    eventos = painel_sem_servidor["eventos"]
    vistos = _espiao_do_ajudante(monkeypatch, True, eventos)
    with pytest.raises(SystemExit) as e:                           # nada migrado: recusa antes da carga
        _cli(monkeypatch, "painel", "--banco", "vies")
    assert str(e.value).startswith("O esquema PostgreSQL está desatualizado: rode python main.py pg-migrar --banco vies")
    assert vistos == [] and eventos == []
    M.aplicar(pg_url, esquema="vies")
    with pytest.raises(SystemExit) as e:                           # as contas (public) ainda não: recusa antes da carga
        _cli(monkeypatch, "painel", "--banco", "vies")
    assert str(e.value).startswith("O esquema PostgreSQL das contas está desatualizado: rode python main.py pg-migrar")
    assert vistos == [] and eventos == []
    M.aplicar(pg_url)
    _cli(monkeypatch, "painel", "--banco", "vies")
    assert eventos == ["semear", "servir"] and len(vistos) == 1
    assert vistos[0] is painel_sem_servidor["fabricas"][0].repo
    assert capsys.readouterr().out.splitlines().count(SEMEOU) == 1


@pytest.mark.postgres
def test_painel_vies_no_postgres_carrega_o_esquema_vies_uma_vez(painel_sem_servidor, pg_url, monkeypatch, capsys):
    M.aplicar(pg_url)
    M.aplicar(pg_url, esquema="vies")
    monkeypatch.setenv("DB_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", pg_url)
    _cli(monkeypatch, "painel", "--banco", "vies")
    assert capsys.readouterr().out.splitlines().count(SEMEOU) == 1
    cad = _cadastro_pg(pg_url, "vies")
    assert {r[0] for r in cad["termos_cadastro"]} == CODIGOS and {r[0] for r in cad["conjuntos_termos"]} == CONJUNTOS
    assert _cadastro_pg(pg_url, "public") == {t: [] for t in TABELAS_CADASTRO}
    _cli(monkeypatch, "painel", "--banco", "vies")
    assert "Cadastro de termos" not in capsys.readouterr().out
    assert _cadastro_pg(pg_url, "vies") == cad
    _sem_ajudante(monkeypatch)
    _cli(monkeypatch, "painel")                                    # o banco real no PostgreSQL: nada de cadastro
    assert _cadastro_pg(pg_url, "public") == {t: [] for t in TABELAS_CADASTRO}
