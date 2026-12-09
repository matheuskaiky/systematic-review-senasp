"""Job administrativo de migracao no Cloud Run: dentro de um Job (CLOUD_RUN_EXECUTION preenchida), a variavel
JOB_ADMINISTRATIVO com o valor exato `pg-migrar` libera so o comando `pg-migrar` e recusa todos os outros, inclusive
`executar-pedido` e os simulados. Sem a variavel (ausente ou vazia), o Job continua rodando so `executar-pedido` (ou um
comando com --simulado). Qualquer outro valor recusa tudo. Fora de um Job, a variavel nao muda nada.
As migracoes sao aditivas (V0010 a V0014 so criam tabelas e indices) e reaplicar nao muda nada. Os testes com
PostgreSQL pedem PG_TESTE_URL."""
import re
import shutil
import sys

import pytest

import main
from adaptadores import migrador_postgres as M
from dominio import execucao_paga as EP

T_NUVEM = "No Job da nuvem só roda executar-pedido --pedido <n> (ou um comando com --simulado)."
T_SO_MIGRAR = "Este Job administrativo só roda pg-migrar; nada foi executado."
T_INVALIDO = "JOB_ADMINISTRATIVO inválido: o único valor aceito é pg-migrar; nada foi executado."
EM_DIA = "Esquema PostgreSQL em dia: nenhuma migração pendente."
SEMEOU = "Cadastro de termos do banco vies carregado com os conjuntos iniciais."
JA_TINHA = "Cadastro de termos do banco vies já tem termos: nada mudou."
JOB = "pg-migrar-abc12"

OUTROS = [
    ["executar-pedido", "--pedido", "1"],
    ["academico", "--banco", "vies", "--termos", "T01", "--paginas", "1"],
    ["academico", "--simulado", "--termos", "T01", "--paginas", "1"],
    ["buscar-literatura", "--simulado", "--conjunto", "A", "--limite", "1"],
    ["triar-escopo", "--fonte", "artigos", "--amostra", "1"],
    ["matriz-preencher", "--limite", "1"],
    ["pg-importar"],
    ["pg-demo"],
    ["exportar"],
    ["usuario-admin", "--login", "x", "--nome", "X"],
    ["auditoria-negativos-importar", "pg-migrar"],            # o nome do comando só como argumento: vale `a.cmd`, não o argv
]


def _rodar(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["main.py", *argv])
    main.main()


@pytest.fixture
def nada_roda(monkeypatch):
    """Toda saida para trabalho real falha o teste; `pg_migrar` so registra o banco pedido."""
    for nome in ("rodar", "executar_pedido", "triar_escopo", "matriz_preencher", "_pg_importar", "_pg_demo",
                 "_executar_comando"):
        if hasattr(main, nome):
            monkeypatch.setattr(main, nome, lambda *a, **k: pytest.fail("não deveria rodar"))
    vistos = []
    monkeypatch.setattr(main, "_pg_migrar", lambda banco="real": vistos.append(banco))
    for v in ("CLOUD_RUN_EXECUTION", "JOB_ADMINISTRATIVO", "DB_BACKEND"):
        monkeypatch.delenv(v, raising=False)
    return vistos


def test_textos_exatos():
    assert (EP.M_JOB_ADMIN_SO_MIGRAR, EP.M_JOB_ADMIN_INVALIDO, EP.M_NUVEM_SEM_PEDIDO) == (T_SO_MIGRAR, T_INVALIDO, T_NUVEM)
    assert EP.COMANDO_JOB_ADMINISTRATIVO == "pg-migrar"


# ---------------------------------------------------------------- permitido
@pytest.mark.parametrize("argv, banco", [(["pg-migrar"], "real"), (["pg-migrar", "--banco", "real"], "real"),
                                         (["pg-migrar", "--banco", "vies"], "vies")])
def test_job_administrativo_roda_pg_migrar_no_banco_pedido(monkeypatch, nada_roda, argv, banco):
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", JOB)
    monkeypatch.setenv("JOB_ADMINISTRATIVO", "pg-migrar")
    _rodar(monkeypatch, *argv)
    assert nada_roda == [banco]


def test_job_administrativo_com_db_backend_postgres_tambem_migra(monkeypatch, nada_roda):
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", JOB)
    monkeypatch.setenv("JOB_ADMINISTRATIVO", "pg-migrar")
    monkeypatch.setenv("DB_BACKEND", "postgres")
    _rodar(monkeypatch, "pg-migrar", "--banco", "vies")
    assert nada_roda == ["vies"]


# ---------------------------------------------------------------- recusado no Job administrativo
@pytest.mark.parametrize("argv", OUTROS)
def test_job_administrativo_recusa_todo_outro_comando(monkeypatch, nada_roda, argv):
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", JOB)
    monkeypatch.setenv("JOB_ADMINISTRATIVO", "pg-migrar")
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, *argv)
    assert str(e.value) == T_SO_MIGRAR and nada_roda == []


def test_job_administrativo_a_recusa_vem_antes_da_do_postgres(monkeypatch, nada_roda):
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", JOB)
    monkeypatch.setenv("JOB_ADMINISTRATIVO", "pg-migrar")
    monkeypatch.setenv("DB_BACKEND", "postgres")          # `exportar` também seria recusado por isso
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "exportar")
    assert str(e.value) == T_SO_MIGRAR


# ---------------------------------------------------------------- valor errado: recusa tudo
@pytest.mark.parametrize("valor", [" ", "  pg-migrar", "pg-migrar ", "PG-MIGRAR", "Pg-Migrar", "pg_migrar", "pgmigrar",
                                   "pg-migrar,exportar", "pg-migrar exportar", "executar-pedido", "1", "true",
                                   "pg-migrar\n", "\tpg-migrar", "pg‐migrar", "ｐｇ-migrar"])
@pytest.mark.parametrize("argv", [["pg-migrar"], ["executar-pedido", "--pedido", "1"],
                                  ["academico", "--simulado", "--termos", "T01", "--paginas", "1"]])
def test_valor_diferente_de_pg_migrar_recusa_tudo_no_job(monkeypatch, nada_roda, valor, argv):
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", JOB)
    monkeypatch.setenv("JOB_ADMINISTRATIVO", valor)
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, *argv)
    assert str(e.value) == T_INVALIDO and nada_roda == []


# ---------------------------------------------------------------- sem a autorização: como antes
@pytest.mark.parametrize("ausente", [None, ""])
def test_sem_autorizacao_o_job_continua_recusando_pg_migrar(monkeypatch, nada_roda, ausente):
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", JOB)
    if ausente is not None:
        monkeypatch.setenv("JOB_ADMINISTRATIVO", ausente)
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "pg-migrar", "--banco", "vies")
    assert str(e.value) == T_NUVEM and nada_roda == []


@pytest.mark.parametrize("ausente", [None, ""])
def test_sem_autorizacao_o_job_continua_rodando_executar_pedido(monkeypatch, nada_roda, ausente):
    vistos = []
    monkeypatch.setattr(main, "_executar_comando", lambda a: vistos.append((a.cmd, a.pedido, a.banco)))
    monkeypatch.setattr(main, "banco_escolhido", _contexto_vazio)
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", JOB)
    if ausente is not None:
        monkeypatch.setenv("JOB_ADMINISTRATIVO", ausente)
    _rodar(monkeypatch, "executar-pedido", "--pedido", "7")
    assert vistos == [("executar-pedido", "7", "vies")] and nada_roda == []


@pytest.mark.parametrize("ausente", [None, ""])
def test_sem_autorizacao_o_job_continua_rodando_o_simulado(monkeypatch, nada_roda, ausente):
    vistos = []
    monkeypatch.setattr(main, "_executar_comando", lambda a: vistos.append(a.cmd))
    monkeypatch.setattr(main, "banco_escolhido", _contexto_vazio)
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", JOB)
    if ausente is not None:
        monkeypatch.setenv("JOB_ADMINISTRATIVO", ausente)
    _rodar(monkeypatch, "academico", "--simulado", "--termos", "T01", "--paginas", "1")
    assert vistos == ["academico"]


def _contexto_vazio(*a, **k):
    from contextlib import nullcontext
    return nullcontext()


# ---------------------------------------------------------------- fora de um Job: a variável não muda nada
@pytest.mark.parametrize("job", [None, "", "   "])
@pytest.mark.parametrize("valor", ["pg-migrar", "PG-MIGRAR", "qualquer"])
def test_fora_do_job_a_variavel_e_ignorada(monkeypatch, nada_roda, job, valor):
    vistos = []
    monkeypatch.setattr(main, "_executar_comando", lambda a: vistos.append(a.cmd))
    monkeypatch.setattr(main, "banco_escolhido", _contexto_vazio)
    if job is not None:
        monkeypatch.setenv("CLOUD_RUN_EXECUTION", job)
    monkeypatch.setenv("JOB_ADMINISTRATIVO", valor)
    _rodar(monkeypatch, "exportar")
    _rodar(monkeypatch, "pg-migrar", "--banco", "vies")
    assert vistos == ["exportar"] and nada_roda == ["vies"]


# ---------------------------------------------------------------- a regra lê a constante do domínio
def test_o_valor_aceito_vem_da_constante_do_dominio(monkeypatch, nada_roda):
    monkeypatch.setattr(main, "COMANDO_JOB_ADMINISTRATIVO", "outro-valor", raising=False)
    monkeypatch.setattr(EP, "COMANDO_JOB_ADMINISTRATIVO", "outro-valor")
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", JOB)
    monkeypatch.setenv("JOB_ADMINISTRATIVO", "pg-migrar")
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "pg-migrar")
    assert str(e.value) == T_INVALIDO and nada_roda == []


# ---------------------------------------------------------------- migrações: aditivas e idempotentes
NOVAS = ["V0010_matriz_literatura.sql", "V0011_concessoes_execucao_paga.sql", "V0012_pedidos_execucao_paga.sql",
         "V0013_artigo_metadados.sql", "V0014_embeddings.sql", "V0015_termos_temporarios.sql", "V0016_cadastro_termos.sql",
         "V0017_promocao_termos.sql", "V0018_pedido_versao_cadastro.sql",
         "V0019_remocoes_resultados.sql", "V0020_prompts_execucao.sql", "V0021_dispensa_consultas.sql", "V0022_busca_sentido.sql",
         "V0023_embeddings_campo.sql", "V0024_doi_informado.sql"]
SO_COLUNAS = {"V0017_promocao_termos.sql", "V0018_pedido_versao_cadastro.sql", "V0021_dispensa_consultas.sql",
              "V0023_embeddings_campo.sql"}


def test_v0010_a_v0014_so_criam_tabelas_e_indices():
    for nome in NOVAS:
        sql = re.sub(r"--[^\n]*", "", (M.PASTA / nome).read_text(encoding="utf-8"))
        comandos = [c.strip() for c in sql.split(";") if c.strip()]
        assert comandos, nome
        for c in comandos:
            if nome in SO_COLUNAS:                                          # só acrescenta uma coluna
                assert re.fullmatch(r"ALTER TABLE \w+ ADD COLUMN IF NOT EXISTS \w+ [^;]*", c, re.I), (nome, c[:60])
            else:
                assert re.match(r"CREATE (UNIQUE )?(TABLE|INDEX) IF NOT EXISTS ", c, re.I), (nome, c[:60])


@pytest.mark.postgres
def test_pg_migrar_pelo_job_administrativo_nos_dois_esquemas_e_idempotente(ambiente_cli, monkeypatch, capsys, pg_url):
    for v in ("CLOUD_RUN_EXECUTION", "JOB_ADMINISTRATIVO", "DB_BACKEND"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", JOB)
    monkeypatch.setenv("JOB_ADMINISTRATIVO", "pg-migrar")
    monkeypatch.setenv("DATABASE_URL_DIRECT", pg_url)
    _rodar(monkeypatch, "pg-migrar", "--banco", "real")
    primeira = capsys.readouterr().out
    assert primeira.startswith("Migrações aplicadas: ") and "V0014_embeddings.sql" in primeira
    _rodar(monkeypatch, "pg-migrar", "--banco", "vies")
    segunda = capsys.readouterr().out.splitlines()
    assert "V0014_embeddings.sql" in segunda[0] and segunda[1:] == [SEMEOU]
    _rodar(monkeypatch, "pg-migrar", "--banco", "real")
    _rodar(monkeypatch, "pg-migrar", "--banco", "vies")
    assert capsys.readouterr().out.splitlines() == [EM_DIA, EM_DIA, JA_TINHA]
    assert M.pendentes(pg_url, esquema="public") == [] and M.pendentes(pg_url, esquema="vies") == []
    import psycopg
    with psycopg.connect(pg_url) as c:
        for esquema in ("public", "vies"):
            n = c.execute(f'SELECT COUNT(*) FROM "{esquema}".versao_esquema WHERE arquivo = ANY(%s)', (NOVAS,)).fetchone()[0]
            assert n == len(NOVAS), esquema
            assert c.execute("SELECT to_regclass(%s) IS NOT NULL", (f"{esquema}.embeddings",)).fetchone()[0]


@pytest.mark.postgres
def test_revisao_anterior_sem_v0010_a_v0014_ve_o_esquema_em_dia(tmp_path, pg_url):
    """Uma revisão do painel anterior às migrações novas (com V0001 a V0009 e R_views.sql) continua subindo depois de
    `pg-migrar`: para ela, nada está pendente."""
    from adaptadores.postgres.conexao import criar_pool
    M.aplicar(pg_url)
    antiga = tmp_path / "migracoes"
    antiga.mkdir()
    for p in M.PASTA.glob("*.sql"):
        if p.name not in NOVAS:
            shutil.copy(p, antiga / p.name)
    assert sorted(p.name for p in antiga.glob("V*.sql"))[-1] == "V0009_recorte_vies.sql"
    pool = criar_pool(pg_url, maximo=1)
    try:
        with pool.connection() as conn:
            assert M.pendentes_na_conexao(conn, pasta=antiga) == []
            conn.rollback()
    finally:
        pool.close()
