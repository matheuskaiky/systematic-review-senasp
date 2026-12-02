"""Comando `matriz-metadados`: busca o DOI e o resumo pelo titulo (Crossref, depois OpenAlex) para os artigos admitidos
na matriz que ainda nao os tem. As fontes vem da composicao (e-mail de contato obrigatorio; chave do OpenAlex
opcional); com --simulado, fontes falsas que nunca casam. Nenhum teste abre conexao."""
import subprocess
import sys
from pathlib import Path

import pytest

import composicao
from adaptadores import REGISTROS, metadados_crossref as MC, metadados_openalex as MO, simulados
from adaptadores.metadados_crossref import MetadadosCrossref
from adaptadores.metadados_openalex import MetadadosOpenAlex
from adaptadores.repositorio_sqlite import RepositorioSQLite
from config import settings as S

RAIZ = Path(__file__).resolve().parent.parent
REQ = "2026-12-02T10:00:00+00:00"
UA = "AcademicResearch-AIPublicSecurity/1.0 (contact: {email})"


# ---------------------------------------------------------------- configuracao, registro e composicao
def test_configuracao_e_registro():
    assert S.FONTES_METADADOS == ("crossref", "openalex")
    assert S.OPCOES["crossref"] == {"user_agent": UA} and S.OPCOES["openalex"] == {"user_agent": UA}
    assert S.SEGREDOS["openalex"] == "OPENALEX_API_KEY" and "crossref" not in S.SEGREDOS
    assert REGISTROS["metadados"] == {"crossref": MetadadosCrossref, "openalex": MetadadosOpenAlex}


def test_simulado_usa_fontes_falsas(monkeypatch):
    monkeypatch.delenv("RESEARCHER_EMAIL", raising=False)                 # o simulado nao exige e-mail
    f = composicao.Fabrica(simulado=True).fontes_metadados
    assert isinstance(f, tuple) and [x.nome for x in f] == ["crossref", "openalex"]
    assert all(isinstance(x, simulados.MetadadosSimulado) for x in f)
    obras, reg = f[1].buscar("Qualquer título")
    assert obras == []
    assert (reg.provedor, reg.operacao, reg.parametros, reg.http_status, reg.latencia_ms, reg.custo_usd, reg.raw,
            reg.raw_ext, reg.erro) == ("openalex", "buscar_metadados", {"titulo": "Qualquer título"}, 200, 1, 0.0,
                                       b'{"items": []}', "json", None)
    assert reg.requisitado_em
    assert "metadados" not in simulados.POR_PORTA


@pytest.mark.parametrize("valor", [None, "", "   "])
def test_sem_email_recusa_antes_de_montar(monkeypatch, valor):
    if valor is None:
        monkeypatch.delenv("RESEARCHER_EMAIL", raising=False)
    else:
        monkeypatch.setenv("RESEARCHER_EMAIL", valor)
    construidas = []
    monkeypatch.setitem(REGISTROS, "metadados", {n: (lambda n: lambda **k: construidas.append(n))(n)
                                                 for n in ("crossref", "openalex")})
    with pytest.raises(SystemExit) as e:
        composicao.Fabrica().fontes_metadados
    assert str(e.value) == "Set RESEARCHER_EMAIL in .env to use 'crossref'"
    assert construidas == []


@pytest.mark.parametrize("chave, esperada", [("chave-openalex-123", "chave-openalex-123"),
                                             ("  chave-openalex-123 ", "chave-openalex-123"),
                                             (None, None), ("", None), ("   ", None)])
def test_fontes_reais(monkeypatch, chave, esperada):
    monkeypatch.setenv("RESEARCHER_EMAIL", " pesquisa@exemplo.org ")
    if chave is None:
        monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    else:
        monkeypatch.setenv("OPENALEX_API_KEY", chave)
    f = composicao.Fabrica().fontes_metadados
    assert isinstance(f, tuple) and [type(x) for x in f] == [MetadadosCrossref, MetadadosOpenAlex]
    ua = UA.replace("{email}", "pesquisa@exemplo.org")
    assert f[0]._user_agent == ua and f[0]._email == "pesquisa@exemplo.org"
    assert f[1]._user_agent == ua and f[1]._chave == esperada


def test_ordem_das_fontes_segue_a_configuracao(monkeypatch):
    monkeypatch.setenv("RESEARCHER_EMAIL", "pesquisa@exemplo.org")
    monkeypatch.setattr(S, "FONTES_METADADOS", ("openalex", "crossref"))
    assert [x.nome for x in composicao.Fabrica().fontes_metadados] == ["openalex", "crossref"]
    assert [x.nome for x in composicao.Fabrica(simulado=True).fontes_metadados] == ["openalex", "crossref"]


def test_fonte_desconhecida_na_configuracao(monkeypatch):
    monkeypatch.setenv("RESEARCHER_EMAIL", "pesquisa@exemplo.org")
    monkeypatch.setattr(S, "FONTES_METADADOS", ("crossref", "scopus"))
    with pytest.raises(SystemExit) as e:
        composicao.Fabrica().fontes_metadados
    assert str(e.value) == "Adapter 'scopus' is not registered for port 'metadados'"


def test_chave_do_openalex_entra_nos_segredos_mascarados(monkeypatch):
    monkeypatch.setenv("OPENALEX_API_KEY", "chave-openalex-123")
    assert "chave-openalex-123" in composicao.Fabrica().segredos


# ---------------------------------------------------------------- artigos a buscar
TRIAGEM = {
    1: {"tipo_fonte": "artigo", "excluido_pelo_modelo": False, "excluido_por_pessoa": False},
    2: {"tipo_fonte": None, "excluido_pelo_modelo": False, "excluido_por_pessoa": False},
    4: {"tipo_fonte": "TCC", "excluido_pelo_modelo": False, "excluido_por_pessoa": False},
    5: {"tipo_fonte": "artigo", "excluido_pelo_modelo": False, "excluido_por_pessoa": True},
    6: {"tipo_fonte": "artigo", "excluido_pelo_modelo": True, "excluido_por_pessoa": False},
    7: {"tipo_fonte": "artigo", "excluido_pelo_modelo": False, "excluido_por_pessoa": False},
}


@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "b.db")
    for i, ano in ((1, 2021), (2, 2020), (3, 2019), (4, None), (5, 2018), (6, 2017), (7, 2016)):
        r._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}", ano=ano)
    r.conn.commit()
    r.salvar_metadados_artigo(3, "crossref", "10.1234/abc", None, "Artigo 3", 2019, None, REQ)
    r.vistos = []

    def triagem(ids):
        r.vistos.append(list(ids))
        return {i: TRIAGEM.get(i, {"tipo_fonte": None, "excluido_pelo_modelo": False, "excluido_por_pessoa": False})
                for i in ids}
    r.triagem_da_matriz = triagem
    yield r
    r.fechar()


def test_artigos_para_metadados(repo):
    assert repo.artigos_para_metadados() == [
        {"artigo_id": 1, "titulo": "Artigo 1", "ano": 2021}, {"artigo_id": 4, "titulo": "Artigo 4", "ano": None},
        {"artigo_id": 7, "titulo": "Artigo 7", "ano": 2016}]
    assert repo.vistos == [[1, 2, 4, 5, 6, 7]]                          # uma consulta da triagem, sem o artigo 3


def test_artigos_para_metadados_limite_e_ids(repo):
    assert [a["artigo_id"] for a in repo.artigos_para_metadados(limite=2)] == [1, 4]
    assert [a["artigo_id"] for a in repo.artigos_para_metadados(ids=[7, 3, 5, 99, 1, 1])] == [1, 7]
    assert repo.artigos_para_metadados(ids=[]) == [] and repo.artigos_para_metadados(ids=[3, 99]) == []


def test_sem_candidatos_nao_consulta_a_triagem(repo):
    assert repo.artigos_para_metadados(ids=[]) == [] and repo.artigos_para_metadados(ids=[3, 99]) == []
    assert repo.vistos == []


@pytest.mark.parametrize("limite", [0, -1, True, 1.5, "2"])
def test_limite_invalido_antes_de_qualquer_consulta(repo, limite):
    sqls = []
    repo.conn.set_trace_callback(sqls.append)
    with pytest.raises(ValueError) as e:
        repo.artigos_para_metadados(limite=limite)
    repo.conn.set_trace_callback(None)
    assert str(e.value) == "O limite deve ser um inteiro positivo."
    assert sqls == [] and repo.vistos == []


def test_tentativa_anterior_sem_casamento_volta_a_ser_escolhida(repo):
    repo._inserir("execucoes", run_id="r1", comando="matriz-metadados", iniciado_em=REQ, config_hash="h", config_json="{}",
                  status="concluida")
    repo._inserir("chamadas", run_id="r1", etapa="matriz_metadados", provedor="crossref", operacao="buscar_metadados",
                  alvo_tipo="artigo", alvo_id="1", parametros_json="{}", chave_idempotencia="c1", requisitado_em=REQ,
                  sucesso=1)
    repo.conn.commit()
    assert [a["artigo_id"] for a in repo.artigos_para_metadados()] == [1, 4, 7]


# ---------------------------------------------------------------- linha de comando
def test_comando_passa_fontes_artigos_e_pausa(ambiente_cli, monkeypatch, capsys):
    import main
    vistos, pedidos = [], []
    original = RepositorioSQLite.artigos_para_metadados
    monkeypatch.setattr(RepositorioSQLite, "artigos_para_metadados",
                        lambda self, limite=None, ids=None: pedidos.append((limite, ids)) or original(self, limite=limite, ids=ids))

    def falso(repo, bruto, fontes, run_id, artigos, **k):
        vistos.append(([f.nome for f in fontes], artigos, k))
        return [{"artigo_id": 1, "situacao": "sem_casamento"}]

    monkeypatch.setattr(main.metadados_app, "buscar_metadados", falso)
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-metadados", "--simulado", "--ids", "3,1", "--pausa", "2.5"])
    main.main()
    assert pedidos == [(None, [3, 1])]
    nomes, artigos, k = vistos[0]
    assert len(vistos) == 1 and nomes == ["crossref", "openalex"] and artigos == []
    assert k["pausa"] == 0.0                                            # simulado nunca espera
    assert set(k) == {"segredos", "pausa"}
    assert "\nsem_casamento: 1\nTotal: 1 artigos.\n" in "\n" + capsys.readouterr().out


def test_comando_real_usa_a_pausa_pedida(ambiente_cli, monkeypatch):
    import main
    vistos = []
    monkeypatch.setenv("RESEARCHER_EMAIL", "pesquisa@exemplo.org")
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "real.db")   # nunca o banco da pesquisa
    monkeypatch.setitem(S.OPCOES["local"], "raiz", ambiente_cli / "data" / "raw")
    monkeypatch.setattr(main.metadados_app, "buscar_metadados", lambda *a, **k: vistos.append(k) or [])
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-metadados", "--limite", "2", "--pausa", "2.5"])
    main.main()
    assert vistos[0]["pausa"] == 2.5


def test_comando_exige_limite_ou_ids(ambiente_cli, monkeypatch):
    import main
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-metadados", "--simulado"])
    with pytest.raises(SystemExit) as e:
        main.main()
    assert str(e.value) == "Informe --limite ou --ids: a busca de DOI e resumo acessa a internet."
    assert not (S.DATA_DIR / "simulado.db").exists() or _ultima_execucao() is None


def test_sem_limite_nao_monta_as_fontes(ambiente_cli, monkeypatch):
    import main
    tocadas = []
    monkeypatch.setattr(composicao.Fabrica, "fontes_metadados", property(lambda self: tocadas.append(1) or ()))
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-metadados", "--simulado"])
    with pytest.raises(SystemExit):
        main.main()
    assert tocadas == []


def test_sem_email_nao_abre_execucao(ambiente_cli, monkeypatch):
    import main
    monkeypatch.delenv("RESEARCHER_EMAIL", raising=False)
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "real.db")
    monkeypatch.setitem(S.OPCOES["local"], "raiz", ambiente_cli / "data" / "raw")
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-metadados", "--limite", "1"])
    with pytest.raises(SystemExit) as e:
        main.main()
    assert str(e.value) == "Set RESEARCHER_EMAIL in .env to use 'crossref'"
    caminho = ambiente_cli / "data" / "real.db"
    if caminho.exists():
        r = RepositorioSQLite(caminho)
        try:
            assert r.conn.execute("SELECT COUNT(*) FROM execucoes").fetchone()[0] == 0
        finally:
            r.fechar()


@pytest.mark.parametrize("args", [
    ["--limite", "2", "--ids", "1"], ["--limite", "0"], ["--limite", "x"], ["--ids", "a,b"], ["--ids", ""],
    ["--limite", "1", "--pausa", "-1"], ["--limite", "1", "--pausa", "nan"], ["--limite", "1", "--pausa", "inf"],
])
def test_argumentos_invalidos_param_no_parser(ambiente_cli, monkeypatch, args):
    import main
    chamadas = []
    monkeypatch.setattr(main.metadados_app, "buscar_metadados", lambda *a, **k: chamadas.append(1) or [])
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-metadados", "--simulado", *args])
    with pytest.raises(SystemExit) as e:
        main.main()
    assert e.value.code == 2 and chamadas == []


def _ultima_execucao():
    r = RepositorioSQLite(S.DATA_DIR / "simulado.db")
    try:
        return r.conn.execute("SELECT run_id, comando, status, finalizado_em FROM execucoes ORDER BY rowid DESC LIMIT 1").fetchone()
    finally:
        r.fechar()


def test_interrupcao_marca_interrompida_e_desfaz(ambiente_cli, monkeypatch):
    import main

    def interrompe(repo, *a, **k):
        repo._inserir("artigos", artigo_id=50, chave_dedup="k50", titulo="Gravado antes da interrupcao")
        raise KeyboardInterrupt
    monkeypatch.setattr(main.metadados_app, "buscar_metadados", interrompe)
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-metadados", "--simulado", "--limite", "1"])
    main.main()
    ex = _ultima_execucao()
    assert ex["status"] == "interrompida" and ex["finalizado_em"]
    r = RepositorioSQLite(S.DATA_DIR / "simulado.db")
    try:
        assert r.conn.execute("SELECT COUNT(*) FROM artigos WHERE artigo_id = 50").fetchone()[0] == 0
    finally:
        r.fechar()


def test_comando_simulado_de_ponta_a_ponta(ambiente_cli, monkeypatch, capsys):
    import main
    r = RepositorioSQLite(S.DATA_DIR / "simulado.db")
    r._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Policiamento preditivo no Brasil", ano=2021)
    r.conn.commit()
    r.fechar()
    monkeypatch.setattr(RepositorioSQLite, "triagem_da_matriz", lambda self, ids: {
        i: {"tipo_fonte": "artigo", "excluido_pelo_modelo": False, "excluido_por_pessoa": False} for i in ids})
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-metadados", "--simulado", "--limite", "5"])
    main.main()
    assert "\nsem_casamento: 1\nTotal: 1 artigos.\n" in "\n" + capsys.readouterr().out
    r = RepositorioSQLite(S.DATA_DIR / "simulado.db")
    try:
        ex = r.conn.execute("SELECT run_id, comando, status FROM execucoes ORDER BY rowid DESC LIMIT 1").fetchone()
        ch = r.conn.execute("SELECT provedor, etapa, alvo_tipo, alvo_id FROM chamadas WHERE run_id = ? ORDER BY chamada_id",
                            (ex["run_id"],)).fetchall()
    finally:
        r.fechar()
    assert (ex["comando"], ex["status"]) == ("matriz-metadados [simulado]", "concluida")
    assert [tuple(c) for c in ch] == [("crossref", "matriz_metadados", "artigo", "1"),
                                      ("openalex", "matriz_metadados", "artigo", "1")]


def test_falha_da_etapa_marca_a_execucao(ambiente_cli, monkeypatch):
    import main

    def explode(repo, *a, **k):
        repo._inserir("artigos", artigo_id=51, chave_dedup="k51", titulo="Gravado antes da falha")
        raise RuntimeError("falha de teste")
    monkeypatch.setattr(main.metadados_app, "buscar_metadados", explode)
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-metadados", "--simulado", "--limite", "1"])
    with pytest.raises(RuntimeError):
        main.main()
    ex = _ultima_execucao()
    assert ex["status"] == "falhou" and ex["finalizado_em"]
    r = RepositorioSQLite(S.DATA_DIR / "simulado.db")
    try:
        assert r.conn.execute("SELECT COUNT(*) FROM artigos WHERE artigo_id = 51").fetchone()[0] == 0
    finally:
        r.fechar()


def _ajuda(*args):
    r = subprocess.run([sys.executable, "main.py", *args, "--help"], cwd=RAIZ, capture_output=True, text=True,
                       timeout=120, env={"PYTHON_DOTENV_DISABLED": "1", "PATH": "/usr/bin:/bin"})
    return " ".join(r.stdout.split())


def test_ajuda_do_comando():
    assert ("matriz-metadados busca o DOI e o resumo pelo título (Crossref, depois OpenAlex) dos artigos da matriz que "
            "ainda não os têm") in _ajuda()
    texto = _ajuda("matriz-metadados")
    for trecho in ("--limite LIMITE máximo de artigos nesta execução", "--ids IDS IDs de artigos separados por vírgula",
                   "--pausa PAUSA pausa em segundos após cada artigo com chamada (padrão 1.0)"):
        assert trecho in texto, trecho
