"""Ações das consultas livres na página Termos (UX-61b, D219, D220): "Pôr no conjunto" usa o cadastro de termo novo, que
já promove a consulta de mesma chave; "Dispensar" tira a consulta da lista principal para uma lista recolhida, sem apagar
resultados, e guarda quem dispensou e quando."""
import html
import re
import sqlite3
from pathlib import Path

import pytest
from markupsafe import escape

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import autenticacao as A
from dominio import cadastro_termos as CT
from painel import formatacao as F
from test_criar_conjunto import AGORA, INICIAIS, _csrf, _dar, p, repo  # noqa: F401
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _nunca_abre_o_data_real  # noqa: F401

DEPOIS = "2026-12-07T10:00:00+00:00"
TEXTO_2 = 'câmeras corporais <b> "SP" & cia'
RAIZ = Path(__file__).resolve().parents[1]


def _livres(con):
    return [tuple(r) for r in con.execute("SELECT * FROM termos_temporarios ORDER BY codigo").fetchall()]


# ---------------------------------------------------------------- repositório
def test_dispensar_grava_quem_e_quando(repo):  # noqa: F811
    lx = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    assert repo.dispensar_consulta(lx, "ana", DEPOIS) is True
    row = repo.conn.execute("SELECT dispensado_em, dispensado_por FROM termos_temporarios WHERE codigo = ?", (lx,)).fetchone()
    assert tuple(row) == (DEPOIS, "ana")
    assert lx in repo.termos_temporarios()                                         # os outros leitores não mudam
    assert not repo.conn.in_transaction


def test_dispensar_nao_grava_historico(repo):  # noqa: F811
    lx = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    n = repo.conn.execute("SELECT COUNT(*) FROM historico_termos").fetchone()[0]
    repo.dispensar_consulta(lx, "ana", DEPOIS)
    assert repo.conn.execute("SELECT COUNT(*) FROM historico_termos").fetchone()[0] == n


def test_execucao_nova_com_a_mesma_consulta_nao_desfaz(repo):  # noqa: F811
    lx = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    repo.dispensar_consulta(lx, "ana", DEPOIS)
    assert repo.registrar_termo_temporario("Policiamento  Preditivo", "run-2", "2026-12-08T10:00:00+00:00") == lx
    row = repo.conn.execute("SELECT dispensado_em, dispensado_por FROM termos_temporarios WHERE codigo = ?", (lx,)).fetchone()
    assert tuple(row) == (DEPOIS, "ana")


def test_le_e_grava_na_mesma_transacao(repo):  # noqa: F811
    """BEGIN IMMEDIATE antes de ler a linha; a leitura, o UPDATE e o COMMIT ficam sob a mesma trava."""
    lx = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    vistos = []
    original = repo.conn

    class Conexao:
        @property
        def in_transaction(self):
            return original.in_transaction

        def execute(self, sql, *a, **k):
            vistos.append(sql.lstrip().split()[0].upper() + (" IMMEDIATE" if "IMMEDIATE" in sql.upper() else ""))
            return original.execute(sql, *a, **k)

        def commit(self):
            vistos.append("COMMIT")
            return original.commit()

        def rollback(self):
            return original.rollback()

    repo.conn = Conexao()
    try:
        repo.dispensar_consulta(lx, "ana", DEPOIS)
    finally:
        repo.conn = original
    assert vistos[0] == "BEGIN IMMEDIATE" and vistos[-1] == "COMMIT"
    assert "SELECT" in vistos and "UPDATE" in vistos and vistos.index("SELECT") < vistos.index("UPDATE")


def test_dispensar_de_novo_nada_muda(repo):  # noqa: F811
    lx = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    repo.dispensar_consulta(lx, "ana", DEPOIS)
    assert repo.dispensar_consulta(lx, "bia", "2026-12-08T10:00:00+00:00") is False
    row = repo.conn.execute("SELECT dispensado_em, dispensado_por FROM termos_temporarios WHERE codigo = ?", (lx,)).fetchone()
    assert tuple(row) == (DEPOIS, "ana")
    assert not repo.conn.in_transaction


@pytest.mark.parametrize("codigo", ["LX99", "", "lx1", " LX1", 5, None, ["LX1"], {"LX1": 1}, b"LX1", 1.5])
def test_consulta_inexistente(repo, codigo):  # noqa: F811
    repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)        # LX1 existe
    outra = repo.registrar_termo_temporario("câmeras corporais", "run-1", AGORA)
    assert repo.dispensar_consulta(outra, "ana", AGORA) is True                      # o método existe e grava
    antes = _livres(repo.conn)
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.dispensar_consulta(codigo, "ana", DEPOIS)
    assert str(e.value) == f"Consulta livre inexistente: {codigo}."
    assert _livres(repo.conn) == antes
    assert not repo.conn.in_transaction


def test_consulta_promovida_conta_como_inexistente(repo):  # noqa: F811
    lx = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    repo.criar_termo("A", "Policiamento  preditivo", "ana", AGORA)                   # mesma chave: promove
    antes = _livres(repo.conn)
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.dispensar_consulta(lx, "ana", DEPOIS)
    assert str(e.value) == f"Consulta livre inexistente: {lx}."
    assert _livres(repo.conn) == antes
    assert not repo.conn.in_transaction


@pytest.mark.parametrize("usuario, agora", [("", DEPOIS), ("  ", DEPOIS), (None, DEPOIS), ("ana", ""), ("ana", None),
                                            (5, DEPOIS)])
def test_usuario_ou_data_invalidos(repo, usuario, agora):  # noqa: F811
    lx = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    outra = repo.registrar_termo_temporario("câmeras corporais", "run-1", AGORA)
    assert repo.dispensar_consulta(outra, "ana", AGORA) is True                      # o método existe e grava
    antes = _livres(repo.conn)
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.dispensar_consulta(lx, usuario, agora)
    assert str(e.value) == "Usuário ou data inválidos."
    assert _livres(repo.conn) == antes
    assert not repo.conn.in_transaction


def test_dispensada_e_depois_promovida_conta_como_inexistente(repo):  # noqa: F811
    lx = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    repo.dispensar_consulta(lx, "ana", DEPOIS)
    repo.criar_termo("A", "policiamento preditivo", "ana", DEPOIS)
    antes = _livres(repo.conn)
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.dispensar_consulta(lx, "bia", DEPOIS)
    assert str(e.value) == f"Consulta livre inexistente: {lx}."
    assert _livres(repo.conn) == antes and not repo.conn.in_transaction


class _Rastro:
    """Conexão que anota cada comando; `falhar_em` faz o comando que começa com esse texto falhar."""

    def __init__(self, original, falhar_em=None):
        self.original, self.falhar_em, self.vistos = original, falhar_em, []

    @property
    def in_transaction(self):
        return self.original.in_transaction

    def execute(self, sql, *a, **k):
        palavra = sql.lstrip().split()[0].upper() + (" IMMEDIATE" if "IMMEDIATE" in sql.upper() else "")
        self.vistos.append(palavra)
        if self.falhar_em and sql.lstrip().upper().startswith(self.falhar_em):
            raise sqlite3.OperationalError("disco cheio")
        return self.original.execute(sql, *a, **k)

    def commit(self):
        self.vistos.append("COMMIT")
        return self.original.commit()

    def rollback(self):
        self.vistos.append("ROLLBACK")
        return self.original.rollback()


def test_ja_dispensada_fecha_a_transacao_sem_gravar(repo):  # noqa: F811
    lx = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    repo.dispensar_consulta(lx, "ana", DEPOIS)
    original = repo.conn
    rastro = _Rastro(original)
    repo.conn = rastro
    try:
        assert repo.dispensar_consulta(lx, "bia", AGORA) is False
    finally:
        repo.conn = original
    assert rastro.vistos[0] == "BEGIN IMMEDIATE" and rastro.vistos[-1] == "COMMIT" and "UPDATE" not in rastro.vistos


def test_falha_na_gravacao_desfaz_tudo(repo):  # noqa: F811
    lx = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    antes = _livres(repo.conn)
    original = repo.conn
    rastro = _Rastro(original, falhar_em="UPDATE TERMOS_TEMPORARIOS")
    repo.conn = rastro
    try:
        with pytest.raises(sqlite3.OperationalError):
            repo.dispensar_consulta(lx, "ana", DEPOIS)
    finally:
        repo.conn = original
    assert _livres(repo.conn) == antes and not repo.conn.in_transaction
    assert "ROLLBACK" in rastro.vistos and "COMMIT" not in rastro.vistos          # desfaz, nunca confirma depois da falha


def test_usuario_invalido_vem_antes_do_codigo(repo):  # noqa: F811
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.dispensar_consulta(5, "", DEPOIS)
    assert str(e.value) == "Usuário ou data inválidos."


def test_dispensada_ainda_pode_ser_promovida(repo):  # noqa: F811
    """Dispensar não apaga nada: o cadastro de um termo com a mesma chave ainda promove a consulta."""
    lx = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    repo.dispensar_consulta(lx, "ana", DEPOIS)
    cod = repo.criar_termo("A", "policiamento preditivo", "ana", DEPOIS)
    assert repo.conn.execute("SELECT promovido_para FROM termos_temporarios WHERE codigo = ?", (lx,)).fetchone()[0] == cod


def test_banco_antigo_ganha_as_colunas(tmp_path):
    caminho = tmp_path / "antigo.db"
    con = sqlite3.connect(caminho)
    con.execute("CREATE TABLE termos_temporarios (codigo TEXT PRIMARY KEY, texto TEXT NOT NULL, chave TEXT NOT NULL UNIQUE, "
                "run_id TEXT NOT NULL, criado_em TEXT NOT NULL, promovido_para TEXT)")
    con.execute("INSERT INTO termos_temporarios VALUES ('LX1', 'x y', 'x y', 'r', ?, NULL)", (AGORA,))
    con.commit()
    con.close()
    r = RepositorioSQLite(caminho)
    try:
        cols = [c[1] for c in r.conn.execute("PRAGMA table_info(termos_temporarios)").fetchall()]
        assert cols[-2:] == ["dispensado_em", "dispensado_por"]
        assert r.dispensar_consulta("LX1", "ana", DEPOIS) is True
    finally:
        r.fechar()


def test_esquema_novo_tem_as_colunas():
    sql = (RAIZ / "adaptadores" / "schema.sql").read_text(encoding="utf-8")
    bloco = re.search(r"CREATE TABLE IF NOT EXISTS termos_temporarios \((.*?)\);", sql, re.S).group(1)
    assert re.search(r"promovido_para\s+TEXT,\s*dispensado_em\s+TEXT,\s*dispensado_por\s+TEXT\s*$", bloco)


def test_migracao_postgres():
    t = (RAIZ / "adaptadores" / "postgres" / "migracoes" / "V0021_dispensa_consultas.sql").read_text(encoding="utf-8")
    assert t.splitlines() == [
        "-- Consultas livres dispensadas na página Termos: quem dispensou e quando (a consulta e seus resultados ficam).",
        "",
        'ALTER TABLE termos_temporarios ADD COLUMN IF NOT EXISTS dispensado_em TEXT COLLATE "C";',
        'ALTER TABLE termos_temporarios ADD COLUMN IF NOT EXISTS dispensado_por TEXT COLLATE "C";',
    ]


# ---------------------------------------------------------------- leitura
def test_leitura_das_dispensadas(repo, tmp_path):  # noqa: F811
    l1 = repo.registrar_termo_temporario("policiamento preditivo", "run-1", AGORA)
    l2 = repo.registrar_termo_temporario("câmeras corporais", "run-1", AGORA)
    l3 = repo.registrar_termo_temporario("drones policiais", "run-1", AGORA)
    repo.dispensar_consulta(l1, "ana", DEPOIS)
    repo.dispensar_consulta(l3, "ana", AGORA)
    repo.criar_termo("A", "drones policiais", "ana", DEPOIS)                         # promovida: sai da lista
    leitura = LeituraPainelSQLite(tmp_path / "vies.db")
    assert leitura.consultas_dispensadas() == {l1: DEPOIS}
    assert l2 not in leitura.consultas_dispensadas()


def test_leitura_numa_consulta_so(repo, tmp_path, monkeypatch):  # noqa: F811
    for i in range(30):
        lx = repo.registrar_termo_temporario(f"consulta número {i}", "run-1", AGORA)
        repo.dispensar_consulta(lx, "ana", DEPOIS)
    vezes = []
    orig = LeituraPainelSQLite._consulta

    def contar(self, sql, args=()):
        vezes.append(sql)
        return orig(self, sql, args)
    monkeypatch.setattr(LeituraPainelSQLite, "_consulta", contar)
    assert len(LeituraPainelSQLite(tmp_path / "vies.db").consultas_dispensadas()) == 30
    assert len(vezes) == 1


def test_leitura_sem_tabela_ou_sem_coluna(tmp_path):
    vazio = tmp_path / "vazio.db"
    sqlite3.connect(vazio).close()
    assert LeituraPainelSQLite(vazio).consultas_dispensadas() == {}
    antigo = tmp_path / "antigo.db"
    con = sqlite3.connect(antigo)
    con.execute("CREATE TABLE termos_temporarios (codigo TEXT PRIMARY KEY, texto TEXT NOT NULL, chave TEXT NOT NULL UNIQUE, "
                "run_id TEXT NOT NULL, criado_em TEXT NOT NULL, promovido_para TEXT)")
    con.commit()
    con.close()
    assert LeituraPainelSQLite(antigo).consultas_dispensadas() == {}


# ---------------------------------------------------------------- rotas e regras
def test_regra():
    regras = [(m, c, p) for m, c, p in A.REGRAS_ROTAS]
    i = regras.index(("POST", "/termos/conjuntos/{nome}/apagar", "editar_termos"))
    assert regras[i + 1] == ("POST", "/termos/livres/{codigo}/dispensar", "editar_termos")


def _com_livres(copia):
    r = RepositorioSQLite(copia)
    try:
        return [r.registrar_termo_temporario(t, "run-1", AGORA)
                for t in ("policiamento preditivo", TEXTO_2)]
    finally:
        r.fechar()


def _postar(cli, url, **dados):
    return cli.post(url, data={"csrf": _csrf(cli), **dados}, follow_redirects=False)


def test_dispensar_pela_rota(p):  # noqa: F811
    cli, contas, ids, copia = p
    l1, l2 = _com_livres(copia)
    _dar(contas)
    _entrar(cli, "maria")
    r = _postar(cli, f"/termos/livres/{l1}/dispensar")
    assert r.status_code == 303 and r.headers["location"] == "/termos#consultas-livres"
    row = sqlite3.connect(copia).execute("SELECT dispensado_por FROM termos_temporarios WHERE codigo = ?", (l1,)).fetchone()
    assert row[0] == "maria"
    assert _postar(cli, f"/termos/livres/{l1}/dispensar").status_code == 303            # de novo: nada muda, volta


def test_consulta_desconhecida_pela_rota(p):  # noqa: F811
    cli, contas, ids, copia = p
    _com_livres(copia)
    _dar(contas)
    _entrar(cli, "maria")
    r = _postar(cli, "/termos/livres/LX99/dispensar")
    assert r.status_code == 400 and "Consulta não gravada" in r.text and "Consulta livre inexistente: LX99." in r.text


def test_sem_csrf_nada_muda(p):  # noqa: F811
    cli, contas, ids, copia = p
    l1, l2 = _com_livres(copia)
    _dar(contas)
    _entrar(cli, "maria")
    assert _postar(cli, f"/termos/livres/{l2}/dispensar").status_code == 303           # com o token a rota grava
    antes = _livres(sqlite3.connect(copia))
    r = cli.post(f"/termos/livres/{l1}/dispensar", data={}, follow_redirects=False)
    assert r.status_code == 403 and "Formulário recusado" in r.text
    assert _livres(sqlite3.connect(copia)) == antes


@pytest.mark.parametrize("banco", ["real", "demo", "simulado"])
def test_fora_do_vies_nao_existe(demo, tmp_path, banco):  # noqa: F811
    from test_pagina_execucao_paga_nova import _montar
    cli, contas, ids, copia = _montar(demo, tmp_path, banco=banco)
    _entrar(cli, "chefe")
    r = cli.post("/termos/livres/LX1/dispensar", data={"csrf": _csrf(cli)}, follow_redirects=False)
    assert r.status_code == 404 and "A página Termos existe só no banco vies." in r.text


def test_sem_banco_nada_grava(p):  # noqa: F811
    import os
    cli, contas, ids, copia = p
    l1, l2 = _com_livres(copia)
    _dar(contas)
    _entrar(cli, "maria")
    assert _postar(cli, f"/termos/livres/{l2}/dispensar").status_code == 303            # a rota existe e grava
    csrf = _csrf(cli)
    os.remove(copia)
    r = cli.post(f"/termos/livres/{l1}/dispensar", data={"csrf": csrf}, follow_redirects=False)
    assert r.status_code == 503 and not os.path.exists(copia)


def test_sem_permissao(p):  # noqa: F811
    cli, contas, ids, copia = p
    l1, l2 = _com_livres(copia)
    _dar(contas)
    _entrar(cli, "maria")
    assert _postar(cli, f"/termos/livres/{l2}/dispensar").status_code == 303
    _dar(contas, sim=False)
    assert _postar(cli, f"/termos/livres/{l1}/dispensar").status_code == 403
    t = cli.get("/termos").text
    assert "/dispensar" not in t and "Pôr no conjunto" not in t


# ---------------------------------------------------------------- página
def _secao(t):
    """Do título das consultas livres ao fim do conteúdo da página."""
    assert '<h2 id="consultas-livres">' in t, "título das consultas livres ausente"
    return t[t.index('<h2 id="consultas-livres">'):t.index("</main>")]


def _principal(t):
    m = re.search(r'<table id="termos-livres">(.*?)</table>', _secao(t), re.S)
    return m.group(1) if m else ""


def _linha(tabela, cod):
    m = re.search(rf'<tr><td><a href="/termos/{cod}">{cod}</a></td>(.*?)</tr>', tabela, re.S)
    assert m, cod
    return m.group(1)


def test_acoes_de_cada_consulta(p):  # noqa: F811
    cli, contas, ids, copia = p
    l1, l2 = _com_livres(copia)
    _dar(contas)
    _entrar(cli, "maria")
    t = cli.get("/termos").text
    s = _secao(t)
    assert s.startswith('<h2 id="consultas-livres">Consultas livres (códigos temporários)</h2>')
    assert "<section" not in s                                                    # a tabela principal fica direto no main
    tab = _principal(t)
    assert "<th>Código</th><th>Consulta</th><th class=\"num\">Artigos</th><th class=\"num\">Referências</th><th>Ações</th>" in tab
    linha = _linha(tab, l2)
    texto = str(escape(TEXTO_2))                                                   # como o Jinja escreve um atributo
    assert (f'<td><form method="post" action="/termos/novo" class="por-no-conjunto">'
            f'<input type="hidden" name="csrf" value="{_csrf(cli)}">'
            f'<input type="hidden" name="texto" value="{texto}">'
            '<select name="conjunto" aria-label="Conjunto"><option value="A">A</option><option value="B">B</option></select>'
            '<button type="submit" class="acao-linha">Pôr no conjunto</button></form>'
            f'<form method="post" action="/termos/livres/{l2}/dispensar">'
            f'<input type="hidden" name="csrf" value="{_csrf(cli)}">'
            '<button type="submit" class="acao-linha">Dispensar</button></form></td>') in linha


@pytest.mark.parametrize("qual", [0, 1])
def test_por_no_conjunto_promove(p, qual):  # noqa: F811
    """O formulário da linha, enviado como está, cria o termo no conjunto e leva a consulta junto (promoção), também com
    aspas, sinais de menor e e-comercial no texto."""
    cli, contas, ids, copia = p
    l1 = _com_livres(copia)[qual]
    _dar(contas)
    _entrar(cli, "maria")
    linha = _linha(_principal(cli.get("/termos").text), l1)
    texto = html.unescape(re.search(r'name="texto" value="([^"]*)"', linha).group(1))
    r = _postar(cli, "/termos/novo", conjunto="B", texto=texto)
    assert r.status_code == 303
    cod = r.headers["location"].rsplit("/", 1)[1]
    assert cod.startswith("LB")
    con = sqlite3.connect(copia)
    assert con.execute("SELECT promovido_para FROM termos_temporarios WHERE codigo = ?", (l1,)).fetchone()[0] == cod
    t = cli.get("/termos").text
    assert f'href="/termos/{l1}"' not in _secao(t)


def test_conjunto_arquivado_fora_da_lista(p):  # noqa: F811
    cli, contas, ids, copia = p
    l1, l2 = _com_livres(copia)
    _dar(contas)
    _entrar(cli, "maria")
    r = RepositorioSQLite(copia)
    try:
        r.arquivar_conjunto("B", "ana", DEPOIS)
    finally:
        r.fechar()
    linha = _linha(_principal(cli.get("/termos").text), l1)
    assert '<select name="conjunto" aria-label="Conjunto"><option value="A">A</option></select>' in linha
    r = RepositorioSQLite(copia)
    try:
        r.arquivar_conjunto("A", "ana", DEPOIS)
    finally:
        r.fechar()
    linha = _linha(_principal(cli.get("/termos").text), l1)
    assert "por-no-conjunto" not in linha and f"/termos/livres/{l1}/dispensar" in linha   # sem conjunto ativo: só dispensar


def test_dispensada_vai_para_a_lista_recolhida(p):  # noqa: F811
    cli, contas, ids, copia = p
    l1, l2 = _com_livres(copia)
    _dar(contas)
    _entrar(cli, "maria")
    assert 'class="consultas-dispensadas"' not in cli.get("/termos").text                # nenhuma dispensada: sem a lista
    r = RepositorioSQLite(copia)
    try:
        r.dispensar_consulta(l2, "zeferino", DEPOIS)
    finally:
        r.fechar()
    t = cli.get("/termos").text
    assert f'href="/termos/{l2}"' not in _principal(t)
    assert f'href="/termos/{l1}"' in _principal(t)
    m = re.search(r'<details class="consultas-dispensadas"><summary>Consultas dispensadas \(1\)</summary>(.*?)</details>',
                  _secao(t), re.S)
    assert m, "lista recolhida ausente"
    d = m.group(1)
    assert ('<table id="termos-livres-dispensadas">' in d and
            "<th>Código</th><th>Consulta</th><th class=\"num\">Artigos</th><th class=\"num\">Referências</th>"
            "<th>Dispensada em</th>" in d)
    assert _linha(d, l2) == (f'<td>{escape(TEXTO_2)}</td><td class="num">0</td><td class="num">0</td>'
                             f"<td>{F.data_hora(DEPOIS)}</td>")
    assert "<form" not in d and "zeferino" not in t


def test_ordem_da_lista_recolhida(p):  # noqa: F811
    """As dispensadas seguem a ordem das consultas livres (numérica dos LX, códigos fora do padrão no fim), não a ordem
    em que foram dispensadas."""
    cli, contas, ids, copia = p
    con = sqlite3.connect(copia)
    for cod in ("LX10", "outro", "LX2"):
        con.execute("INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES (?, ?, ?, 'r', ?)",
                    (cod, f"consulta {cod}", f"consulta {cod.lower()}", AGORA))
    con.commit()
    con.close()
    r = RepositorioSQLite(copia)
    try:
        for cod in ("outro", "LX10", "LX2"):
            r.dispensar_consulta(cod, "ana", DEPOIS)
    finally:
        r.fechar()
    _dar(contas)
    _entrar(cli, "maria")
    d = re.search(r'<table id="termos-livres-dispensadas">(.*?)</table>', _secao(cli.get("/termos").text), re.S).group(1)
    assert re.findall(r'<tr><td><a href="/termos/([^"]+)">', d) == ["LX2", "LX10", "outro"]


def test_todas_dispensadas(p):  # noqa: F811
    cli, contas, ids, copia = p
    l1, l2 = _com_livres(copia)
    _dar(contas)
    _entrar(cli, "maria")
    r = RepositorioSQLite(copia)
    try:
        r.dispensar_consulta(l1, "ana", DEPOIS)
        r.dispensar_consulta(l2, "ana", DEPOIS)
    finally:
        r.fechar()
    s = _secao(cli.get("/termos").text)
    assert '<p class="vazio">Nenhuma consulta livre ativa; as dispensadas estão na lista abaixo.</p>' in s
    assert '<table id="termos-livres">' not in s
    assert "<summary>Consultas dispensadas (2)</summary>" in s


def test_nenhuma_consulta(p):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    s = _secao(cli.get("/termos").text)
    assert '<p class="vazio">Nenhuma consulta livre registrada.</p>' in s
    assert "consultas-dispensadas" not in s


def test_leitor_ve_as_listas_sem_acoes(p):  # noqa: F811
    cli, contas, ids, copia = p
    l1, l2 = _com_livres(copia)
    r = RepositorioSQLite(copia)
    try:
        r.dispensar_consulta(l1, "ana", DEPOIS)
    finally:
        r.fechar()
    _dar(contas, sim=False)
    _entrar(cli, "maria")
    t = cli.get("/termos").text
    tab = _principal(t)
    assert f'href="/termos/{l2}"' in tab and "<th>Ações</th>" not in tab and "<form" not in tab
    assert "<summary>Consultas dispensadas (1)</summary>" in _secao(t)


# ---------------------------------------------------------------- PostgreSQL
@pytest.mark.postgres
def test_dispensa_no_postgres(pg_url):
    from adaptadores import migrador_postgres as M
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    from adaptadores.postgres import conexao as CX
    from adaptadores.repositorio_postgres import RepositorioPostgres
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        r = RepositorioPostgres(pool, CX.chaves_do_banco(pool))
        r.garantir_cadastro(INICIAIS, AGORA)
        run = r.iniciar_execucao("academico", "h", "{}", "teste00")
        lx = r.registrar_termo_temporario("drones na segurança pública", run, AGORA)
        outro = r.registrar_termo_temporario("câmeras corporais", run, AGORA)
        assert r.dispensar_consulta(lx, "ana", DEPOIS) is True
        assert r.dispensar_consulta(lx, "bia", AGORA) is False
        with pytest.raises(CT.ErroCadastroTermos) as e:
            r.dispensar_consulta("LX999999", "ana", DEPOIS)
        assert str(e.value) == "Consulta livre inexistente: LX999999."
        leitura = LeituraPainelPostgres(pool, CX.chaves_do_banco(pool))
        assert leitura.consultas_dispensadas() == {lx: DEPOIS}
        with pool.connection() as c:
            linha = c.execute("SELECT dispensado_em, dispensado_por FROM termos_temporarios WHERE codigo = %s", (lx,)).fetchone()
        assert tuple(linha) == (DEPOIS, "ana")
        assert outro not in leitura.consultas_dispensadas()
        r.criar_termo("A", "Drones na segurança pública", "ana", DEPOIS)          # promovida: sai da lista
        assert leitura.consultas_dispensadas() == {}
    finally:
        pool.close()
