"""O pedido de execução paga do `vies` guarda a versão do cadastro de termos da prévia (D207). Na confirmação, depois de
conferir o código e antes de reavaliar tetos e concessão, a versão vigente é lida na mesma transação com trava; se mudou,
o pedido é recusado com a mensagem do domínio e nada é disparado. Pedido sem versão (cadastro vazio na prévia, ou pedido
anterior a esta regra) segue como antes."""
import pathlib
import re
import sqlite3

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import execucao_paga as EP
from dominio.modelos import Termo
from test_confirmar_pedido_execucao_paga import AGORA, CRIADO, _confirmar, fabrica, repo  # noqa: F401

RAIZ = pathlib.Path(__file__).resolve().parent.parent
INICIAIS = {"A": (Termo("LA1", "consulta um", "pt", "conjunto_A"),)}
M = "O cadastro de termos mudou depois da prévia; gere uma nova prévia."


def _pedido(repo, **m):
    a = dict(usuario_id=7, login="u7", banco="vies", argumentos=["academico", "--banco", "vies"], estimativa_usd=0.5,
             codigo="ABCD2345", codigo_sal="ab" * 16, agora=CRIADO)
    a.update(m)
    return repo.criar_pedido_execucao_paga(**a)


def _versao_gravada(repo, pid):
    linha = repo.conn.execute("SELECT versao_cadastro FROM pedidos_execucao_paga WHERE pedido_id = ?", (pid,)).fetchone()
    if repo.conn.in_transaction:
        repo.conn.commit()
    return linha[0]


def _historico(repo, pid):
    return [(h["de_estado"], h["para_estado"], h["detalhe"]) for h in repo.historico_pedido_execucao_paga(pid)]


# ---------------------------------------------------------------- domínio e esquema
def test_mensagem_do_dominio():
    assert EP.M_CADASTRO_MUDOU == M


def test_coluna_no_schema_sql_e_na_migracao():
    texto = (RAIZ / "adaptadores" / "schema.sql").read_text(encoding="utf-8")
    bloco = re.search(r"CREATE TABLE IF NOT EXISTS pedidos_execucao_paga \((.*?)\n\);", texto, re.S).group(1)
    assert re.search(r"\n\s*versao_cadastro\s+TEXT\s*$", bloco)                       # última coluna, sem NOT NULL
    sql = (RAIZ / "adaptadores" / "postgres" / "migracoes" / "V0018_pedido_versao_cadastro.sql").read_text(encoding="utf-8")
    comandos = [l.strip() for l in sql.splitlines() if l.strip() and not l.strip().startswith("--")]
    assert comandos == ['ALTER TABLE pedidos_execucao_paga ADD COLUMN IF NOT EXISTS versao_cadastro TEXT COLLATE "C";']


def test_banco_antigo_ganha_a_coluna_ao_abrir(tmp_path):
    caminho = tmp_path / "antigo.db"
    RepositorioSQLite(caminho).fechar()
    c = sqlite3.connect(caminho)
    c.execute("ALTER TABLE pedidos_execucao_paga DROP COLUMN versao_cadastro")
    c.execute("DELETE FROM meta_schema")
    c.commit()
    c.close()
    RepositorioSQLite(caminho).fechar()
    c = sqlite3.connect(caminho)
    try:
        assert [x[1] for x in c.execute("PRAGMA table_info(pedidos_execucao_paga)")][-1] == "versao_cadastro"
    finally:
        c.close()


# ---------------------------------------------------------------- criar
def test_criar_grava_a_versao(repo):
    assert _versao_gravada(repo, _pedido(repo, versao_cadastro="0123456789ab")) == "0123456789ab"
    assert _versao_gravada(repo, _pedido(repo)) is None                                   # sem o argumento: NULL


@pytest.mark.parametrize("valor", ["", "0123456789AB", "0123456789a", "0123456789abc", " 0123456789ab", "g" * 12,
                                   123456789012, True, ["0123456789ab"], b"0123456789ab"])
def test_versao_invalida_recusada_sem_gravar(repo, valor):
    _pedido(repo, versao_cadastro="0123456789ab")                                        # uma chamada válida antes
    antes = len(repo.historico_pedido_execucao_paga(1))
    with pytest.raises(ValueError) as e:
        _pedido(repo, versao_cadastro=valor)
    assert str(e.value) == "versao_cadastro inválida"
    assert repo.pedido_execucao_paga(2) is None and len(repo.historico_pedido_execucao_paga(1)) == antes
    assert not repo.conn.in_transaction
    assert _pedido(repo) == 2                                                     # nada foi inserido: o id seguinte é o 2


def test_outro_argumento_invalido_vem_antes_da_versao(repo):
    with pytest.raises(ValueError) as e:                                          # a versão é validada por último
        _pedido(repo, login="", versao_cadastro="X")
    assert str(e.value) == "login inválido"
    with pytest.raises(ValueError) as e:
        _pedido(repo, codigo_sal="z", versao_cadastro="X")
    assert str(e.value) == "codigo_sal inválido"


def test_pedido_continua_com_as_mesmas_chaves(repo):
    p = repo.pedido_execucao_paga(_pedido(repo, versao_cadastro="0123456789ab"))
    assert "versao_cadastro" not in p                                                     # a leitura do pedido não muda


# ---------------------------------------------------------------- confirmar
def test_mesma_versao_confirma(repo):
    repo.garantir_cadastro(INICIAIS, CRIADO)
    pid = _pedido(repo, versao_cadastro=repo.versao_cadastro())
    assert _confirmar(repo, pid)["resultado"] == "confirmado"


def test_cadastro_mudou_recusa(repo):
    repo.garantir_cadastro(INICIAIS, CRIADO)
    pid = _pedido(repo, versao_cadastro=repo.versao_cadastro())
    repo.criar_termo("A", "termo criado depois da prévia", "ana", CRIADO)
    r = _confirmar(repo, pid)
    assert r == {"resultado": "recusado", "motivos": (M,)}
    p = repo.pedido_execucao_paga(pid)
    assert (p["estado"], p["confirmado_em"]) == ("recusado", None)
    assert _historico(repo, pid)[-1] == ("aguardando_codigo", "recusado", M)


def test_pedido_sem_versao_nao_confere(repo):
    repo.garantir_cadastro(INICIAIS, CRIADO)
    pid = _pedido(repo)
    repo.criar_termo("A", "termo criado depois da prévia", "ana", CRIADO)
    assert _confirmar(repo, pid)["resultado"] == "confirmado"


def test_codigo_errado_vem_antes_da_versao(repo):
    repo.garantir_cadastro(INICIAIS, CRIADO)
    pid = _pedido(repo, versao_cadastro=repo.versao_cadastro())
    repo.criar_termo("A", "termo criado depois da prévia", "ana", CRIADO)
    assert _confirmar(repo, pid, digitado="ZZZZ9999")["resultado"] == "invalido"
    assert repo.pedido_execucao_paga(pid)["estado"] == "aguardando_codigo"


def test_codigo_expirado_vem_antes_da_versao(repo):
    repo.garantir_cadastro(INICIAIS, CRIADO)
    pid = _pedido(repo, versao_cadastro=repo.versao_cadastro())
    repo.criar_termo("A", "termo criado depois da prévia", "ana", CRIADO)
    assert _confirmar(repo, pid, agora="2026-12-15T13:00:00+00:00")["resultado"] == "expirado"


def test_versao_vem_antes_dos_tetos_e_da_chave(repo):
    repo.garantir_cadastro(INICIAIS, CRIADO)
    pid = _pedido(repo, versao_cadastro=repo.versao_cadastro())
    repo.criar_termo("A", "termo criado depois da prévia", "ana", CRIADO)
    r = _confirmar(repo, pid, chave_geral=False, teto_execucao_usd=0.1)                 # a reavaliação também recusaria
    assert r == {"resultado": "recusado", "motivos": (M,)}


def test_versao_lida_dentro_da_transacao(tmp_path, monkeypatch):
    r = RepositorioSQLite(tmp_path / "vies.db")
    try:
        r.garantir_cadastro(INICIAIS, CRIADO)
        pid = _pedido(r, versao_cadastro=r.versao_cadastro())
        vistos = []
        real = RepositorioSQLite.versao_cadastro
        monkeypatch.setattr(RepositorioSQLite, "versao_cadastro", lambda self: vistos.append(self.conn.in_transaction) or real(self))
        assert _confirmar(r, pid)["resultado"] == "confirmado"
        assert vistos == [True] and not r.conn.in_transaction                          # uma leitura, sob a trava
    finally:
        r.fechar()


def test_sem_versao_nao_le_o_cadastro(tmp_path, monkeypatch):
    r = RepositorioSQLite(tmp_path / "vies.db")
    try:
        pid = _pedido(r)
        monkeypatch.setattr(RepositorioSQLite, "versao_cadastro", lambda self: pytest.fail("leu o cadastro"))
        assert _confirmar(r, pid)["resultado"] == "confirmado"
    finally:
        r.fechar()


def test_falha_ao_ler_a_versao_desfaz(tmp_path, monkeypatch):
    r = RepositorioSQLite(tmp_path / "vies.db")
    try:
        r.garantir_cadastro(INICIAIS, CRIADO)
        pid = _pedido(r, versao_cadastro=r.versao_cadastro())
        assert _confirmar(r, pid, digitado="ZZZZ9999")["resultado"] == "invalido"      # um caminho que grava, antes
        antes = (r.pedido_execucao_paga(pid), _historico(r, pid))

        def falha(self):
            raise sqlite3.OperationalError("falhou")
        monkeypatch.setattr(RepositorioSQLite, "versao_cadastro", falha)
        with pytest.raises(sqlite3.OperationalError):
            _confirmar(r, pid)
        assert (r.pedido_execucao_paga(pid), _historico(r, pid)) == antes and not r.conn.in_transaction
    finally:
        r.fechar()


def test_tentativas_esgotadas_vem_antes_da_versao(repo):
    repo.garantir_cadastro(INICIAIS, CRIADO)
    pid = _pedido(repo, versao_cadastro=repo.versao_cadastro())
    for _ in range(EP.MAX_TENTATIVAS_CODIGO):
        assert _confirmar(repo, pid, digitado="ZZZZ9999")["resultado"] == "invalido"
    repo.criar_termo("A", "termo criado depois da prévia", "ana", CRIADO)
    antes = (repo.pedido_execucao_paga(pid), _historico(repo, pid))
    assert _confirmar(repo, pid)["resultado"] == "tentativas_esgotadas"
    assert (repo.pedido_execucao_paga(pid), _historico(repo, pid)) == antes          # o efeito de hoje: nada muda


def test_indisponivel_vem_antes_da_versao(repo):
    repo.garantir_cadastro(INICIAIS, CRIADO)
    pid = _pedido(repo, versao_cadastro=repo.versao_cadastro())
    assert _confirmar(repo, pid)["resultado"] == "confirmado"
    repo.criar_termo("A", "termo criado depois da prévia", "ana", CRIADO)
    antes = (repo.pedido_execucao_paga(pid), _historico(repo, pid))
    assert _confirmar(repo, pid)["resultado"] == "indisponivel"
    assert (repo.pedido_execucao_paga(pid), _historico(repo, pid)) == antes


def test_versao_vem_antes_das_leituras_de_uso(tmp_path, monkeypatch):
    r = RepositorioSQLite(tmp_path / "vies.db")
    try:
        r.garantir_cadastro(INICIAIS, CRIADO)
        pid = _pedido(r, versao_cadastro=r.versao_cadastro())
        r.criar_termo("A", "termo criado depois da prévia", "ana", CRIADO)
        lidas = []
        monkeypatch.setattr(RepositorioSQLite, "uso_mensal_execucao_paga", lambda self, **k: lidas.append("uso"))
        monkeypatch.setattr(RepositorioSQLite, "execucao_paga_em_andamento", lambda self, **k: lidas.append("andamento"))
        monkeypatch.setattr(EP, "avaliar_pedido", lambda **k: lidas.append("avaliar"))
        assert _confirmar(r, pid) == {"resultado": "recusado", "motivos": (M,)}
        assert lidas == []
    finally:
        r.fechar()


def test_recusa_le_a_versao_uma_vez_e_o_pedido_uma_vez(tmp_path, monkeypatch):
    r = RepositorioSQLite(tmp_path / "vies.db")
    try:
        r.garantir_cadastro(INICIAIS, CRIADO)
        pid = _pedido(r, versao_cadastro=r.versao_cadastro())
        r.criar_termo("A", "termo criado depois da prévia", "ana", CRIADO)
        vistos, sqls = [], []
        real = RepositorioSQLite.versao_cadastro
        monkeypatch.setattr(RepositorioSQLite, "versao_cadastro", lambda self: vistos.append(self.conn.in_transaction) or real(self))
        r.conn.set_trace_callback(sqls.append)
        try:
            assert _confirmar(r, pid)["resultado"] == "recusado"
        finally:
            r.conn.set_trace_callback(None)
        assert vistos == [True]
        assert len([q for q in sqls if re.search(r"SELECT\s+versao_cadastro\s+FROM\s+pedidos_execucao_paga", q, re.I)]) == 1
    finally:
        r.fechar()


def test_pedido_anterior_a_coluna_segue_sem_versao(tmp_path):
    caminho = tmp_path / "antigo.db"
    r = RepositorioSQLite(caminho)
    r.garantir_cadastro(INICIAIS, CRIADO)
    pid = _pedido(r)
    r.fechar()
    c = sqlite3.connect(caminho)
    c.execute("ALTER TABLE pedidos_execucao_paga DROP COLUMN versao_cadastro")          # o pedido de antes desta regra
    c.execute("DELETE FROM meta_schema")
    c.commit()
    c.close()
    r = RepositorioSQLite(caminho)
    try:
        r.criar_termo("A", "termo criado depois", "ana", CRIADO)
        assert _versao_gravada(r, pid) is None
        assert _confirmar(r, pid)["resultado"] == "confirmado"
    finally:
        r.fechar()
