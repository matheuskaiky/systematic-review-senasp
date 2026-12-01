"""Concessões individuais de execução paga no banco de contas (SQLite e PostgreSQL): conceder, revogar, ler a mais
recente, auditoria obrigatória na mesma transação, uma concessão não revogada por conta e banco, e a tabela nunca copiada
para a nuvem pelo importador."""
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

from adaptadores.contas_sqlite import ContasSQLite
from dominio import autenticacao as A
from dominio import execucao_paga as EP

AGORA = "2026-12-01T12:00:00+00:00"
FUTURO = "2026-12-31T00:00:00+00:00"
SENHA = "senha-de-teste-123"

M_MOTIVO = "Informe o motivo da concessão."
M_MOTIVO_REV = "Informe o motivo da revogação."
M_MOTIVO_LONGO = "O motivo tem mais de 500 caracteres."
M_LIMITE = "O limite mensal precisa ser um número maior que zero."
M_VALIDADE = "A validade precisa ser uma data futura com fuso horário."
M_CONTA = "Conta inexistente ou desativada: não pode receber a permissão."
M_DUPLICADA = "Esta conta já tem uma permissão de execução paga não revogada; revogue-a antes de conceder outra."
M_AGORA = "agora precisa ter fuso horário"
M_MOTIVO_INVALIDO = "O motivo contém caracteres inválidos."
M_ADMIN = "admin_login inválido"
GRANDE = 9223372036854775807


def _sqlite(tmp_path):
    c = ContasSQLite(tmp_path / "contas.db")
    c.garantir_padrao()
    return c


def _postgres(pg_url):
    from adaptadores import migrador_postgres as M
    from adaptadores.contas_postgres import ContasPostgres
    from adaptadores.postgres.conexao import chaves_do_banco, criar_pool
    M.aplicar(pg_url)
    pool = criar_pool(pg_url, maximo=12)
    c = ContasPostgres(pool, chaves_do_banco(pool))
    c.garantir_padrao()
    return c, pool


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def contas(request, tmp_path):
    if request.param == "sqlite":
        yield _sqlite(tmp_path)
    else:
        c, pool = _postgres(request.getfixturevalue("pg_url"))
        yield c
        pool.close()


def _gid(c, nome):
    return next(g["grupo_id"] for g in c.grupos() if g["nome"] == nome)


def _usuario(c, login="maria", grupo="Revisor"):
    return c.criar_usuario(login, login.title(), _gid(c, grupo), A.hash_senha(SENHA), AGORA)


def _conceder(c, uid, **m):
    a = dict(banco="vies", motivo="Coleta da rodada de dezembro", limite_mensal_usd=5.0, valida_ate=FUTURO,
             admin_login="chefe", agora=AGORA)
    a.update(m)
    return c.conceder_execucao_paga(uid, **a)


def _auditorias(c, acao):
    return [r for r in c.auditoria() if r["acao"] == acao]


# ---------------------------------------------------------------- conceder e ler

def test_conceder_grava_le_e_audita_na_mesma_transacao(contas):
    uid = _usuario(contas)
    cid = _conceder(contas, uid)
    assert isinstance(cid, int) and not isinstance(cid, bool)
    lida = contas.concessao_execucao_paga(uid, "vies")
    assert lida == {"concessao_id": cid, "usuario_id": uid, "banco": "vies", "motivo": "Coleta da rodada de dezembro", "limite_mensal_usd": 5.0,
                    "valida_ate": FUTURO, "concedida_por": "chefe", "concedida_em": AGORA, "revogada_em": None,
                    "revogada_por": None, "motivo_revogacao": None}
    assert EP.estado_concessao(lida, True, datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)) == "vigente"
    [aud] = _auditorias(contas, "conceder_execucao_paga")
    assert (aud["admin_login"], aud["alvo"], aud["quando"]) == ("chefe", "maria", AGORA)
    assert aud["detalhe"] == ("limite mensal US$ 5,0000; validade 2026-12-31T00:00:00+00:00; "
                              "motivo: Coleta da rodada de dezembro")


def test_conceder_sem_validade(contas):
    uid = _usuario(contas)
    _conceder(contas, uid, valida_ate=None)
    assert contas.concessao_execucao_paga(uid, "vies")["valida_ate"] is None
    [aud] = _auditorias(contas, "conceder_execucao_paga")
    assert aud["detalhe"] == "limite mensal US$ 5,0000; validade sem validade; motivo: Coleta da rodada de dezembro"


def test_motivo_guardado_cru(contas):
    """Texto livre do Administrador: guardado como digitado (só a checagem de vazio usa strip)."""
    uid = _usuario(contas)
    _conceder(contas, uid, motivo="  rodada A\n")
    assert contas.concessao_execucao_paga(uid, "vies")["motivo"] == "  rodada A\n"


def test_administrador_tambem_precisa_de_concessao(contas):
    uid = _usuario(contas, "chefe", "Administrador")
    assert contas.concessao_execucao_paga(uid, "vies") is None
    _conceder(contas, uid, admin_login="chefe")
    assert contas.concessao_execucao_paga(uid, "vies")["concedida_por"] == "chefe"


@pytest.mark.parametrize("uid", [999, None, "1", True, 1.0, 0, -1, GRANDE + 1, 10 ** 30])
def test_ler_de_conta_inexistente_ou_id_de_outro_tipo(contas, uid):
    _usuario(contas)
    assert contas.concessao_execucao_paga(uid, "vies") is None


@pytest.mark.parametrize("banco", ["real", "VIES", None, [], {}, ["vies"], 1, "vies\x00"])
def test_ler_de_outro_banco_ou_tipo_nao_mistura(contas, banco):
    uid = _usuario(contas)
    _conceder(contas, uid)
    assert contas.concessao_execucao_paga(uid, banco) is None


# ---------------------------------------------------------------- recusas, na ordem, sem gravar nada

LONGO = "x" * 501


@pytest.mark.parametrize("mudancas, mensagem", [
    ({"banco": "real"}, EP.M_BANCO),
    ({"banco": None}, EP.M_BANCO),
    ({"banco": "real", "motivo": ""}, EP.M_BANCO),                                  # banco antes de tudo
    ({"agora": "2026-12-01T12:00:00"}, M_AGORA),
    ({"agora": None}, M_AGORA),
    ({"agora": "ontem", "motivo": ""}, M_AGORA),                                    # agora antes do motivo
    ({"banco": [], "admin_login": None}, EP.M_BANCO),                               # banco de outro tipo: recusado sem SQL
    ({"banco": {}}, EP.M_BANCO),
    ({"admin_login": None}, M_ADMIN),
    ({"admin_login": ""}, M_ADMIN),
    ({"admin_login": "  "}, M_ADMIN),
    ({"admin_login": ["chefe"]}, M_ADMIN),
    ({"admin_login": "che\x00fe"}, M_ADMIN),
    ({"admin_login": "che\ud800fe"}, M_ADMIN),
    ({"agora": None, "admin_login": None}, M_AGORA),                                # agora antes do admin_login
    ({"admin_login": None, "motivo": ""}, M_ADMIN),                                 # admin_login antes do motivo
    ({"motivo": ""}, M_MOTIVO),
    ({"motivo": "   \n\t"}, M_MOTIVO),
    ({"motivo": None}, M_MOTIVO),
    ({"motivo": 5}, M_MOTIVO),
    ({"motivo": "a\x00b"}, M_MOTIVO_INVALIDO),                                     # o PostgreSQL não guarda NUL
    ({"motivo": "a\ud800b"}, M_MOTIVO_INVALIDO),                                   # surrogate isolado não vira UTF-8
    ({"motivo": "\x00" * 600}, M_MOTIVO_INVALIDO),                                 # caracteres antes do tamanho
    ({"motivo": "   ", "limite_mensal_usd": 0}, M_MOTIVO),                          # vazio antes de caracteres
    ({"motivo": LONGO}, M_MOTIVO_LONGO),
    ({"motivo": "x" * 500}, None),
    ({"motivo": "Coleta\nsegunda linha, acentuação e ✓"}, None),                                                  # 500 é aceito
    ({"motivo": "", "limite_mensal_usd": -1}, M_MOTIVO),                            # motivo antes do limite
    ({"limite_mensal_usd": 0}, M_LIMITE),
    ({"limite_mensal_usd": 0.0}, M_LIMITE),
    ({"limite_mensal_usd": -0.01}, M_LIMITE),
    ({"limite_mensal_usd": None}, M_LIMITE),
    ({"limite_mensal_usd": "5"}, M_LIMITE),
    ({"limite_mensal_usd": True}, M_LIMITE),
    ({"limite_mensal_usd": float("nan")}, M_LIMITE),
    ({"limite_mensal_usd": float("inf")}, M_LIMITE),
    ({"limite_mensal_usd": 10 ** 9 + 1}, M_LIMITE),
    ({"limite_mensal_usd": 10 ** 10000}, M_LIMITE),
    ({"limite_mensal_usd": 10 ** 9}, None),                                         # o limite do domínio é inclusivo
    ({"limite_mensal_usd": 0.0001}, None),
    ({"limite_mensal_usd": 0, "valida_ate": "ontem"}, M_LIMITE),                    # limite antes da validade
    ({"valida_ate": AGORA}, M_VALIDADE),                                            # vencer agora não é futuro
    ({"valida_ate": "2026-11-30T00:00:00+00:00"}, M_VALIDADE),
    ({"valida_ate": "2026-12-31T00:00:00"}, M_VALIDADE),                            # sem fuso
    ({"valida_ate": ""}, M_VALIDADE),
    ({"valida_ate": 20261231}, M_VALIDADE),
    ({"valida_ate": "2026-12-01T09:00:01-03:00"}, None),                            # 1 s depois de agora, em outro fuso
])
def test_conceder_recusa_na_ordem(contas, mudancas, mensagem):
    uid = _usuario(contas)
    if mensagem is None:
        assert isinstance(_conceder(contas, uid, **mudancas), int)
        return
    with pytest.raises(ValueError) as e:
        _conceder(contas, uid, **mudancas)
    assert str(e.value) == mensagem
    assert contas.concessao_execucao_paga(uid, "vies") is None
    assert _auditorias(contas, "conceder_execucao_paga") == []


def test_conta_inexistente_ou_desativada(contas):
    uid = _usuario(contas)
    for alvo in (999, None, "1", True, 0, -1, GRANDE, GRANDE + 1, 10 ** 30):
        with pytest.raises(ValueError, match=f"^{M_CONTA}$"):
            _conceder(contas, alvo)
    contas.definir_ativo(uid, 0)
    with pytest.raises(ValueError, match=f"^{M_CONTA}$"):
        _conceder(contas, uid)
    assert contas.concessao_execucao_paga(uid, "vies") is None
    assert _auditorias(contas, "conceder_execucao_paga") == []


def test_validacao_da_entrada_vem_antes_da_conta(contas):
    with pytest.raises(ValueError, match=f"^{M_MOTIVO}$"):
        _conceder(contas, 999, motivo="")


def test_uma_concessao_nao_revogada_por_conta_e_banco(contas):
    uid = _usuario(contas)
    cid = _conceder(contas, uid)
    with pytest.raises(ValueError) as e:
        _conceder(contas, uid, valida_ate=None, limite_mensal_usd=9.0)
    assert str(e.value) == M_DUPLICADA
    assert contas.concessao_execucao_paga(uid, "vies")["concessao_id"] == cid
    assert len(_auditorias(contas, "conceder_execucao_paga")) == 1


def test_concessao_vencida_e_nao_revogada_tambem_bloqueia_outra(contas):
    uid = _usuario(contas)
    _conceder(contas, uid, valida_ate="2026-12-01T12:00:01+00:00")
    with pytest.raises(ValueError, match=f"^{M_DUPLICADA}$"):
        _conceder(contas, uid, agora="2026-12-02T00:00:00+00:00", valida_ate=None)


def test_auditoria_que_falha_desfaz_a_concessao(contas, monkeypatch):
    uid = _usuario(contas)
    monkeypatch.setattr(A, "ACOES_AUDITORIA", tuple(a for a in A.ACOES_AUDITORIA if a != "conceder_execucao_paga"))
    with pytest.raises(ValueError, match="^Ação de auditoria desconhecida: conceder_execucao_paga$"):
        _conceder(contas, uid)
    monkeypatch.undo()
    assert contas.concessao_execucao_paga(uid, "vies") is None


def test_auditoria_que_falha_desfaz_a_revogacao(contas, monkeypatch):
    uid = _usuario(contas)
    _conceder(contas, uid)
    monkeypatch.setattr(A, "ACOES_AUDITORIA", tuple(a for a in A.ACOES_AUDITORIA if a != "revogar_execucao_paga"))
    with pytest.raises(ValueError, match="^Ação de auditoria desconhecida: revogar_execucao_paga$"):
        contas.revogar_execucao_paga(uid, "vies", motivo="Fim", admin_login="chefe", agora=AGORA)
    monkeypatch.undo()
    lida = contas.concessao_execucao_paga(uid, "vies")
    assert (lida["revogada_em"], lida["revogada_por"], lida["motivo_revogacao"]) == (None, None, None)


def test_limite_usa_a_regra_do_dominio(contas, monkeypatch):
    """Reuso, não cópia: o limite passa pelo mesmo predicado da avaliação do pedido."""
    uid = _usuario(contas)
    vistos = []
    monkeypatch.setattr(EP, "valor_usd_valido", lambda v: vistos.append(v) or False)
    with pytest.raises(ValueError, match=f"^{M_LIMITE}$"):
        _conceder(contas, uid, limite_mensal_usd=5.0)
    assert vistos == [5.0]


def test_dez_concessoes_simultaneas_gravam_uma(contas):
    uid = _usuario(contas)
    resultados, barreira = [], threading.Barrier(10)

    def concede():
        barreira.wait()
        try:
            resultados.append(_conceder(contas, uid))
        except ValueError as e:
            resultados.append(str(e))
        except A.ContasOcupadas:
            resultados.append("ocupadas")

    fios = [threading.Thread(target=concede) for _ in range(10)]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert sum(isinstance(r, int) for r in resultados) == 1
    assert all(isinstance(r, int) or r in (M_DUPLICADA, "ocupadas") for r in resultados)
    assert len(_auditorias(contas, "conceder_execucao_paga")) == 1


# ---------------------------------------------------------------- revogar

def test_revogar_grava_audita_e_libera_nova_concessao(contas):
    uid = _usuario(contas)
    cid = _conceder(contas, uid)
    assert contas.revogar_execucao_paga(uid, "vies", motivo="Fim da rodada", admin_login="chefe",
                                        agora="2026-12-05T10:00:00+00:00") is True
    lida = contas.concessao_execucao_paga(uid, "vies")
    assert (lida["concessao_id"], lida["revogada_em"], lida["revogada_por"], lida["motivo_revogacao"]) == (
        cid, "2026-12-05T10:00:00+00:00", "chefe", "Fim da rodada")
    assert EP.estado_concessao(lida, True, datetime(2026, 12, 6, tzinfo=timezone.utc)) == "revogada"
    [aud] = _auditorias(contas, "revogar_execucao_paga")
    assert (aud["admin_login"], aud["alvo"], aud["quando"], aud["detalhe"]) == (
        "chefe", "maria", "2026-12-05T10:00:00+00:00", "motivo: Fim da rodada")
    novo = _conceder(contas, uid, agora="2026-12-06T00:00:00+00:00")
    assert novo != cid and contas.concessao_execucao_paga(uid, "vies")["concessao_id"] == novo   # a mais recente


def test_revogar_sem_concessao_nao_grava_nada(contas):
    uid = _usuario(contas)
    assert contas.revogar_execucao_paga(uid, "vies", motivo="x", admin_login="chefe", agora=AGORA) is False
    _conceder(contas, uid)
    assert contas.revogar_execucao_paga(uid, "vies", motivo="x", admin_login="chefe", agora=AGORA) is True
    assert contas.revogar_execucao_paga(uid, "vies", motivo="de novo", admin_login="chefe", agora=AGORA) is False
    assert len(_auditorias(contas, "revogar_execucao_paga")) == 1
    for alvo in (999, None, "1", True, 0, -1, GRANDE + 1, 10 ** 30):
        assert contas.revogar_execucao_paga(alvo, "vies", motivo="x", admin_login="chefe", agora=AGORA) is False


def test_revogar_conta_desativada_e_permitido(contas):
    uid = _usuario(contas)
    _conceder(contas, uid)
    contas.definir_ativo(uid, 0)
    assert contas.revogar_execucao_paga(uid, "vies", motivo="Saiu do projeto", admin_login="chefe", agora=AGORA) is True


@pytest.mark.parametrize("mudancas, mensagem", [
    ({"banco": "real"}, EP.M_BANCO),
    ({"banco": "real", "motivo": ""}, EP.M_BANCO),
    ({"agora": "2026-12-01T12:00:00"}, M_AGORA),
    ({"agora": None, "motivo": ""}, M_AGORA),
    ({"banco": []}, EP.M_BANCO),
    ({"admin_login": None}, M_ADMIN),
    ({"admin_login": [1]}, M_ADMIN),
    ({"admin_login": "a\x00"}, M_ADMIN),
    ({"admin_login": "a\ud800"}, M_ADMIN),
    ({"agora": None, "admin_login": None}, M_AGORA),
    ({"admin_login": None, "motivo": ""}, M_ADMIN),
    ({"motivo": ""}, M_MOTIVO_REV),
    ({"motivo": "  "}, M_MOTIVO_REV),
    ({"motivo": None}, M_MOTIVO_REV),
    ({"motivo": "a\x00b"}, M_MOTIVO_INVALIDO),
    ({"motivo": "a\ud800b"}, M_MOTIVO_INVALIDO),
    ({"motivo": LONGO}, M_MOTIVO_LONGO),
])
def test_revogar_recusa_na_ordem(contas, mudancas, mensagem):
    uid = _usuario(contas)
    _conceder(contas, uid)
    a = dict(banco="vies", motivo="Fim", admin_login="chefe", agora=AGORA)
    a.update(mudancas)
    with pytest.raises(ValueError) as e:
        contas.revogar_execucao_paga(uid, **a)
    assert str(e.value) == mensagem
    assert contas.concessao_execucao_paga(uid, "vies")["revogada_em"] is None
    assert _auditorias(contas, "revogar_execucao_paga") == []


# ---------------------------------------------------------------- auditoria, rótulos, esquema e importação

def test_acoes_e_rotulos_novos():
    from painel import rotulos as R
    assert A.ACOES_AUDITORIA[-2:] == ("conceder_execucao_paga", "revogar_execucao_paga")
    assert R.ACOES_AUDITORIA["conceder_execucao_paga"] == "Concessão de execução paga"
    assert R.ACOES_AUDITORIA["revogar_execucao_paga"] == "Revogação de execução paga"


INSERIR = ("INSERT INTO concessoes_execucao_paga (usuario_id, banco, motivo, limite_mensal_usd, valida_ate, concedida_por, "
           "concedida_em) VALUES ({p}, 'vies', 'm', 1.0, NULL, 'chefe', '{a}')")


def test_indice_de_uma_nao_revogada_no_sqlite(tmp_path):
    c = _sqlite(tmp_path)
    uid = _usuario(c)
    con = sqlite3.connect(tmp_path / "contas.db")
    assert con.execute("SELECT \"unique\", partial FROM pragma_index_list('concessoes_execucao_paga') "
                       "WHERE name = 'concessoes_uma_nao_revogada'").fetchone() == (1, 1)
    assert [r[2] for r in con.execute("PRAGMA index_info('concessoes_uma_nao_revogada')")] == ["usuario_id", "banco"]
    con.execute(INSERIR.format(p=uid, a=AGORA))
    with pytest.raises(sqlite3.IntegrityError):                       # o próprio banco recusa a segunda não revogada
        con.execute(INSERIR.format(p=uid, a=AGORA))
    con.execute("UPDATE concessoes_execucao_paga SET revogada_em = ?", (AGORA,))
    con.execute(INSERIR.format(p=uid, a=AGORA))                        # revogada não conta


@pytest.mark.postgres
def test_indice_de_uma_nao_revogada_no_postgres(pg_url):
    import psycopg
    c, pool = _postgres(pg_url)
    uid = _usuario(c)
    pool.close()
    with psycopg.connect(pg_url, autocommit=True) as con:
        linha = con.execute("SELECT indexdef FROM pg_indexes WHERE tablename = 'concessoes_execucao_paga' "
                            "AND indexname = 'concessoes_uma_nao_revogada'").fetchone()
        assert linha is not None
        definicao = linha[0]
        assert definicao.startswith("CREATE UNIQUE INDEX") and "(usuario_id, banco)" in definicao
        assert definicao.endswith("WHERE (revogada_em IS NULL)")
        con.execute(INSERIR.format(p=uid, a=AGORA))
        with pytest.raises(psycopg.errors.UniqueViolation):
            con.execute(INSERIR.format(p=uid, a=AGORA))
        con.execute("UPDATE concessoes_execucao_paga SET revogada_em = %s", (AGORA,))
        con.execute(INSERIR.format(p=uid, a=AGORA))


@pytest.mark.postgres
def test_concessoes_nunca_sao_copiadas_para_a_nuvem(pg_url, tmp_path):
    """Como o token de envio: a permissão de gastar vale só no banco onde foi concedida."""
    import psycopg
    from adaptadores.postgres import importador as I
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    assert "concessoes_execucao_paga" in I.NUNCA_COPIADAS
    RepositorioSQLite(tmp_path / "p.db").fechar()
    local = ContasSQLite(tmp_path / "c.db")
    local.garantir_padrao()
    uid = _usuario(local)
    _conceder(local, uid)
    from adaptadores import migrador_postgres as M
    M.aplicar(pg_url)
    relatorio = I.importar(tmp_path / "p.db", pg_url, tmp_path / "c.db")
    assert "concessoes_execucao_paga" not in relatorio and relatorio["usuarios"] == (1, 1)
    with psycopg.connect(pg_url) as c:
        assert c.execute("SELECT count(*) FROM concessoes_execucao_paga").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM usuarios WHERE login = 'maria'").fetchone()[0] == 1
