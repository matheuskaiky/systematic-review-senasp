"""Quem nao tem a permissao de detalhes tecnicos (`ver_chamadas`) le a situacao em portugues, sem caminho de pasta nem comando de
terminal; quem tem (e o painel sem login) continua vendo o texto de hoje. A regra de quem ve e uma so: `ver_detalhes_tecnicos`,
o mesmo indicador que decide a faixa do topo."""
import re
import shutil
import sqlite3

import pytest
from apoio_divulgacao import gravar_politica
from fastapi.testclient import TestClient

from adaptadores.bruto_local import BrutoLocal
from adaptadores.contas_sqlite import ContasSQLite
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from config import consultas as C, vocabulario as V
from dominio import autenticacao as A
from painel.app import Contexto, criar_app
from test_autenticacao import _entrar, _usuario
from test_painel import demo  # noqa: F401
from test_painel_triagem_escopo import semear
from config.modelos_exportacao import MODELOS_REFERENCIAS

TECNICO = ("python main.py", "data/raw")


# ---------------- paineis ----------------
def _banco(tmp_path, demo, base):  # noqa: F811
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = tmp_path / "b.db"
    if base == "vazio":
        RepositorioSQLite(db).conn.close()
    else:
        shutil.copy(demo[0], db)
    return db


def _cliente(tmp_path, demo, quem, banco="real", base="vazio", sem_banco=False, preparo=None, referencias=False):  # noqa: F811
    """quem: 'sem_detalhes' (Revisor sem ver_chamadas), 'com_detalhes' (Revisor) ou 'sem_login' (painel sem autenticacao)."""
    db = _banco(tmp_path, demo, base)
    if preparo == "semear":                       # triagem de escopo so na fonte artigo: a aba da web fica sem itens
        semear(db)
        con = sqlite3.connect(db)
        con.execute("DELETE FROM triagem_escopo WHERE fonte = 'web'")
        con.commit()
        con.close()
    elif preparo:
        con = sqlite3.connect(db)
        preparo(con)
        con.commit()
        con.close()
    autenticacao = quem != "sem_login"
    ctx = Contexto(banco=banco, nome_banco=db.name, somente_leitura=False, pasta_backup=tmp_path / "bk", ufs=dict(C.UFS),
                   status_permitidos=set(V.STATUS) | set(V.STATUS_FINAL_EXTRA), status_definicoes=dict(V.STATUS),
                   hosts_permitidos=("testserver",), autenticacao=autenticacao,
                   modelos_referencias=dict(MODELOS_REFERENCIAS) if referencias else {})
    contas = ContasSQLite(tmp_path / "contas.db") if autenticacao else None
    if contas is not None:
        gravar_politica(contas, banco)
    leitura = LeituraPainelSQLite(tmp_path / "nao-existe.db" if sem_banco else db)
    app = criar_app(leitura, lambda: RepositorioSQLite(db), BrutoLocal(demo[1]), ctx, contas=contas)
    cli = TestClient(app)
    if autenticacao:
        gid = next(g["grupo_id"] for g in contas.grupos() if g["nome"] == "Revisor")
        perms = set(A.GRUPOS_PADRAO["Revisor"])
        contas.definir_permissoes(gid, perms - {"ver_chamadas"} if quem == "sem_detalhes" else perms)
        _usuario(contas, tmp_path / "contas.db", quem, "Revisor")
        assert _entrar(cli, quem).status_code == 303
    return cli


def _texto(html):
    """Texto visivel aproximado: sem tags, entidades basicas resolvidas, espacos colapsados."""
    t = re.sub(r"<[^>]+>", " ", html).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return " ".join(t.split())


def _sem_buscas_manuais(con):
    """Ha artigos, mas nenhuma busca manual importada: a secao das bases manuais mostra o estado vazio."""
    con.execute("DELETE FROM buscas_manuais")


def _um_classificador(con):
    """Deixa uma so execucao do comando `classificar` (as outras passam a outro comando: a pagina lista so as de `classificar`)."""
    primeira = con.execute("SELECT run_id FROM execucoes WHERE comando = 'classificar' ORDER BY iniciado_em, run_id").fetchone()[0]
    con.execute("UPDATE execucoes SET comando = 'classificar-antigo' WHERE comando = 'classificar' AND run_id <> ?", (primeira,))


# rota, banco, base, preparo, trecho tecnico de hoje (quem tem a permissao), paragrafo exato sem a permissao
CASOS = [
    ("/achados", "real", "vazio", None, "python main.py classificar", '<p class="vazio">Ainda não há achados.</p>'),
    ("/literatura/artigos", "real", "vazio", None, "python main.py academico", '<p class="vazio">Ainda não há artigos.</p>'),
    ("/classificadores", "real", "vazio", None, "python main.py classificar",
     '<p class="vazio">Nenhuma execução de classificação registrada.</p>'),
    ("/classificadores", "real", "demo", _um_classificador, "python main.py classificar --de <run_id_do_download>",
     '<p class="vazio">Só há uma execução de classificação. A comparação entre dois modelos precisa de duas.</p>'),
    ("/revisao/achados", "real", "vazio", None, "python main.py classificar", '<p class="vazio">Ainda não há achados para revisar.</p>'),
    ("/literatura", "real", "vazio", None, "python main.py academico", '<p class="vazio">Ainda não há artigos.</p>'),
    ("/literatura", "real", "demo", _sem_buscas_manuais, "Veja python main.py manual-modelo",
     '<p class="vazio">Nenhuma busca manual importada.</p>'),
    ("/literatura/matriz", "vies", "vazio", None, "python main.py matriz-buscar-documentos", "<p>Envie o PDF na ficha do artigo.</p>"),
    ("/triagem-escopo?fonte=web", "real", "demo", "semear", "python main.py triar-escopo --fonte web",
     '<p class="vazio">Esta fonte ainda não tem itens avaliados. Use a outra aba.</p>'),
    ("/literatura/triagem", "real", "vazio", None, "python main.py academico", '<p class="vazio">Ainda não há artigos.</p>'),
]
IDS = ["achados", "artigos", "classificadores_vazio", "classificadores_um", "fila_achados", "literatura_vazia",
       "literatura_manual", "matriz", "triagem_escopo", "triagem_artigos"]


@pytest.mark.parametrize("rota, banco, base, preparo, tecnico, leigo", CASOS, ids=IDS)
def test_sem_permissao_le_a_situacao_sem_comando(tmp_path, demo, rota, banco, base, preparo, tecnico, leigo):  # noqa: F811
    r = _cliente(tmp_path, demo, "sem_detalhes", banco, base, preparo=preparo).get(rota)
    assert r.status_code == 200, rota
    assert leigo in r.text, (rota, leigo)
    assert not any(x in _texto(r.text) for x in TECNICO), rota


@pytest.mark.parametrize("quem", ["com_detalhes", "sem_login"])
@pytest.mark.parametrize("rota, banco, base, preparo, tecnico, leigo", CASOS, ids=IDS)
def test_com_permissao_o_texto_de_hoje_continua(tmp_path, demo, quem, rota, banco, base, preparo, tecnico, leigo):  # noqa: F811
    r = _cliente(tmp_path, demo, quem, banco, base, preparo=preparo).get(rota)
    assert r.status_code == 200
    assert tecnico in _texto(r.text) and leigo not in r.text, (rota, quem)


def test_literatura_fora_do_vazio_nao_cita_o_comando_de_importacao(tmp_path, demo):  # noqa: F811
    """O paragrafo da planilha de leitura: o retorno da primeira aba e dito sem o comando."""
    t = _texto(_cliente(tmp_path, demo, "sem_detalhes", base="demo", referencias=True).get("/literatura").text)
    assert ("O que for preenchido na primeira aba (Todas as Referencias, ou Referencias no modelo do projeto) volta ao sistema "
            "por importação feita por quem opera a coleta; as outras abas são só para leitura.") in t
    assert "leitura-importar" not in t
    t2 = _texto(_cliente(tmp_path / "b", demo, "com_detalhes", base="demo", referencias=True).get("/literatura").text)
    assert "volta com python main.py leitura-importar" in t2 and "por importação feita por quem opera a coleta" not in t2


# ---------------- banco ausente (503) ----------------
@pytest.mark.parametrize("quem, esperado, ausente", [
    ("sem_detalhes", "O banco de dados desta pesquisa ainda não existe. Ele é criado na primeira coleta, feita por quem opera a "
                     "pesquisa.", ("b.db", "python main.py")),
    ("com_detalhes", "O arquivo b.db ainda não existe. Ele é criado pela primeira execução do pipeline: python main.py pipeline-uf",
     ()),
    ("sem_login", "O arquivo b.db ainda não existe.", ()),
])
def test_banco_ausente(tmp_path, demo, quem, esperado, ausente):  # noqa: F811
    r = _cliente(tmp_path, demo, quem, sem_banco=True).get("/achados")
    assert r.status_code == 503
    t = _texto(r.text)
    assert "Banco de dados não encontrado" in t and esperado in t
    assert not any(x in t for x in ausente)


# ---------------- texto extraido ausente no detalhe do achado ----------------
def _texto_ausente(con):
    con.execute("UPDATE paginas SET texto_path = 'nao/existe.txt' WHERE texto_path IS NOT NULL")


def _achado_com_pagina(db):
    return sqlite3.connect(db).execute(
        "SELECT a.achado_id FROM achados a JOIN classificacoes k ON k.classificacao_id = a.classificacao_id "
        "WHERE k.origem_texto = 'pagina' AND a.achado_id IN (SELECT achado_id FROM v_achados_revisao) "
        "ORDER BY a.achado_id").fetchone()[0]


@pytest.mark.parametrize("quem, esperado", [
    ("sem_detalhes", "O texto extraído desta página não está disponível aqui."),
    ("com_detalhes", "O arquivo do texto extraído não foi encontrado em data/raw."),
    ("sem_login", "O arquivo do texto extraído não foi encontrado em data/raw."),
])
def test_texto_extraido_ausente(tmp_path, demo, quem, esperado):  # noqa: F811
    cli = _cliente(tmp_path, demo, quem, base="demo", preparo=_texto_ausente)
    t = _texto(cli.get(f"/achados/{_achado_com_pagina(tmp_path / 'b.db')}").text)
    assert esperado in t
    if quem == "sem_detalhes":
        assert "data/raw" not in t


# ---------------- busca no texto das paginas ----------------
def _sem_arquivo(n):
    def preparo(con):
        ids = [r[0] for r in con.execute("SELECT pagina_id FROM paginas WHERE texto_path IS NOT NULL ORDER BY pagina_id")]
        con.executemany("UPDATE paginas SET texto_path = 'nao/existe.txt' WHERE pagina_id = ?", [(i,) for i in ids[:n]])
    return preparo


@pytest.mark.parametrize("n, quem, esperado", [
    (1, "sem_detalhes", "1 página ficou de fora porque o texto dela não está disponível aqui."),
    (2, "sem_detalhes", "2 páginas ficaram de fora porque o texto delas não está disponível aqui."),
    (2, "com_detalhes", "2 página(s) ficaram de fora porque o arquivo de texto não foi encontrado em data/raw."),
    (1, "sem_login", "1 página(s) ficaram de fora porque o arquivo de texto não foi encontrado em data/raw."),
])
def test_busca_no_texto_com_paginas_sem_arquivo(tmp_path, demo, n, quem, esperado):  # noqa: F811
    cli = _cliente(tmp_path, demo, quem, base="demo", preparo=_sem_arquivo(n))
    t = _texto(cli.get("/buscar-texto?q=reconhecimento").text)
    assert esperado in t
    if quem == "sem_detalhes":
        assert "data/raw" not in t and "(s)" not in t.split("ficou de fora")[0][-30:]
