"""Página Buscar, aba "Por sentido" (RB48-06c1, D221): só com login e com a permissão buscar_por_sentido; o envio pede o
token do formulário; depois da busca a página vai a um endereço com a chave do cache (recarregar não paga de novo); todos
os erros ficam na própria página."""
import hashlib
import re
import shutil
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from adaptadores.bruto_local import BrutoLocal
from adaptadores.contas_sqlite import ContasSQLite
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores.simulados import EmbeddingsSimulado
from config import consultas as C, vocabulario as V
from dominio import autenticacao as A
from painel.app import Contexto, criar_app
from test_pagina_execucao_paga_nova import CFG, CONJ, OPCOES, SENHA, TERMOS, _entrar, _nunca_abre_o_data_real  # noqa: F401
from test_painel import demo  # noqa: F401

AJUDA = ("A busca por sentido acha obras de assunto parecido mesmo sem as mesmas palavras. Cada frase nova é uma chamada paga "
         "ao modelo de embeddings; a mesma frase de novo vem da memória e não conta no limite de 200 por dia.")
T_INDISP = "A busca por sentido não está disponível neste painel."
T_SEM_INDICE = "Nenhuma obra tem índice semântico ainda; indexe pela Nova execução."
T_SUMIU = "Esta busca não está mais disponível; faça a busca de novo."
T_FRASE = "Escreva uma frase de 3 a 300 caracteres, sem quebras de linha."
T_FALHA = "A busca por sentido não respondeu agora; tente de novo em instantes."
AGORA = datetime.now(timezone.utc).isoformat()


class _Falha(EmbeddingsSimulado):
    def gerar(self, entradas, tarefa):
        vetores, reg = super().gerar(entradas, tarefa)
        reg.erro = "http 500"
        return None, reg


def _indexar(copia, gerador, n=4):
    con = sqlite3.connect(copia)
    arts = con.execute("SELECT artigo_id, titulo FROM artigos ORDER BY artigo_id LIMIT ?", (n,)).fetchall()
    con.close()
    vetores, _ = EmbeddingsSimulado(gerador.dimensao).gerar([(t, "") for _, t in arts], "documento")   # sempre o simulado
    r = RepositorioSQLite(copia)
    try:
        for (aid, _), v in zip(arts, vetores):
            r.salvar_embedding(aid, "simulado", gerador.dimensao, hashlib.sha256(str(aid).encode()).hexdigest(), v, None, AGORA)
    finally:
        r.fechar()
    return [aid for aid, _ in arts]


def _montar(demo, tmp_path, gerador="padrao", autenticacao=True, limite=200, permissao=True, indexar=True):  # noqa: F811
    db, raw = demo
    tmp_path.mkdir(parents=True, exist_ok=True)
    copia = tmp_path / "demo.db"
    shutil.copy(db, copia)
    g = EmbeddingsSimulado(8) if gerador == "padrao" else gerador
    if indexar and g is not None:
        _indexar(copia, g)
    ctx = Contexto(banco="vies", nome_banco=copia.name, somente_leitura=False, pasta_backup=tmp_path / "b",
                   ufs=dict(C.UFS), status_permitidos=set(V.STATUS) | set(V.STATUS_FINAL_EXTRA),
                   status_definicoes=dict(V.STATUS), hosts_permitidos=("testserver",), autenticacao=autenticacao,
                   teto_mensal_por_pessoa_usd=10.0, termos=dict(TERMOS), conjunto_da_consulta=dict(CONJ),
                   execucao_paga=CFG, opcoes_busca_geral=OPCOES, estimar_pedido=lambda argumentos: None,
                   busca_sentido_limite=limite, busca_sentido_config=("hcfg", '{"operacao": "buscar-por-sentido"}'))
    contas = ContasSQLite(tmp_path / "contas.db") if autenticacao else None
    app = criar_app(LeituraPainelSQLite(copia), lambda: RepositorioSQLite(copia), BrutoLocal(raw), ctx,
                    **({"contas": contas} if contas else {}), executor=object(), gerador_embeddings=g)
    cli = TestClient(app)
    if contas:
        contas.definir_admin("chefe", "Chefe", A.hash_senha(SENHA), AGORA)
        gid = contas.criar_grupo("Busca", AGORA)
        contas.definir_permissoes(gid, {"ver_painel"} | ({"buscar_por_sentido"} if permissao else set()))
        contas.criar_usuario("maria", "Maria", gid, A.hash_senha(SENHA), AGORA)
        _entrar(cli, "maria")
    return cli, copia


def _csrf(cli):
    return re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)


def _postar(cli, **dados):
    return cli.post("/literatura/buscar/sentido", data={"csrf": _csrf(cli), **dados}, follow_redirects=False)


def _runs(copia):
    return sqlite3.connect(copia).execute("SELECT COUNT(*) FROM execucoes WHERE comando = 'buscar-por-sentido'").fetchone()[0]


def _alerta(t):
    m = re.search(r'<p class="aviso" role="alert">(.*?)</p>', t, re.S)
    return m.group(1) if m else None


# ---------------------------------------------------------------- permissões e regras
def test_permissao_nova():
    assert "buscar_por_sentido" in A.PERMISSOES_ESCRITA and "buscar_por_sentido" in A.PERMISSOES_PROIBIDAS_VISITANTE
    assert A.regra_explicita("POST", "/literatura/buscar/sentido") == ("POST", "/literatura/buscar/sentido", "buscar_por_sentido")


def test_sem_login_nao_existe(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path, autenticacao=False)
    assert "Por sentido" not in cli.get("/literatura/buscar").text
    r = cli.post("/literatura/buscar/sentido", data={"frase": "viés algorítmico"}, follow_redirects=False)
    assert r.status_code == 404 and _runs(copia) == 0


def test_sem_permissao(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path, permissao=False)
    t = cli.get("/literatura/buscar?aba=sentido").text
    assert "Por sentido" not in t and 'action="/literatura/buscar/sentido"' not in t
    assert _postar(cli, frase="viés algorítmico").status_code == 403 and _runs(copia) == 0
    t = cli.get("/literatura/buscar?aba=sentido&c=" + "a" * 64)
    assert t.status_code == 200 and "Obras mais próximas" not in t.text


def test_aba_com_o_formulario(demo, tmp_path):  # noqa: F811
    cli, _ = _montar(demo, tmp_path)
    assert '<a href="/literatura/buscar?aba=sentido"' in cli.get("/literatura/buscar").text      # a aba aparece
    t = cli.get("/literatura/buscar?aba=sentido").text
    assert '<form method="post" action="/literatura/buscar/sentido"' in t
    assert re.search(r'<input type="hidden" name="csrf" value="[^"]+">', t)
    assert re.search(r'<label[^>]*>Frase', t) and 'name="frase"' in t and ">Buscar por sentido</button>" in t
    assert AJUDA in t


# ---------------------------------------------------------------- busca, PRG e cache
def test_busca_redireciona_e_mostra_as_obras(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path)
    r = _postar(cli, frase="  Viés   algorítmico ")
    assert r.status_code == 303
    m = re.fullmatch(r"/literatura/buscar\?aba=sentido&c=([0-9a-f]{64})", r.headers["location"])
    assert m, r.headers["location"]
    assert _runs(copia) == 1
    t = cli.get(r.headers["location"])
    assert t.status_code == 200 and "Obras mais próximas" in t.text
    assert len(re.findall(r'<a href="/literatura/artigos/\d+">', t.text)) >= 1
    cli.get(r.headers["location"])                                                # recarregar não paga
    assert _runs(copia) == 1
    r2 = _postar(cli, frase="viés ALGORÍTMICO")                                  # a mesma frase: do cache
    assert r2.status_code == 303 and r2.headers["location"] == r.headers["location"] and _runs(copia) == 1
    assert "algor" not in r.headers["location"]                                   # o texto não vai na URL


@pytest.mark.parametrize("c", ["xyz", "A" * 64, "a" * 63, "a" * 64])
def test_chave_invalida_ou_ausente(demo, tmp_path, c):  # noqa: F811
    cli, _ = _montar(demo, tmp_path)
    t = cli.get(f"/literatura/buscar?aba=sentido&c={c}")
    assert t.status_code == 404 and _alerta(t.text) == T_SUMIU


# ---------------------------------------------------------------- erros na própria página
def test_sem_token_nada_acontece(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path)
    assert _postar(cli, frase="com o token passa").status_code == 303                # com o token, a rota responde
    r = cli.post("/literatura/buscar/sentido", data={"frase": "viés algorítmico"}, follow_redirects=False)
    assert r.status_code == 403 and _runs(copia) == 1


@pytest.mark.parametrize("dados", [{}, {"frase": ["um", "dois"]}, {"frase": "x" * 1001}])
def test_formulario_invalido(demo, tmp_path, dados):  # noqa: F811
    cli, copia = _montar(demo, tmp_path)
    r = cli.post("/literatura/buscar/sentido", data={"csrf": _csrf(cli), **dados}, follow_redirects=False)
    assert r.status_code == 400 and _alerta(r.text) == "Formulário inválido." and 'name="frase"' in r.text
    assert _runs(copia) == 0


def test_frase_invalida(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path)
    r = _postar(cli, frase="ab")
    assert r.status_code == 400 and _alerta(r.text) == T_FRASE and _runs(copia) == 0


def test_limite_diario(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path, limite=1)
    assert _postar(cli, frase="primeira frase").status_code == 303
    r = _postar(cli, frase="segunda frase")
    assert r.status_code == 429 and _alerta(r.text) == "Você já fez 1 buscas por sentido hoje; o limite volta amanhã."
    assert _runs(copia) == 1


def test_falha_do_provedor(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path, gerador=_Falha(8))
    r = _postar(cli, frase="viés algorítmico")
    assert r.status_code == 502 and _alerta(r.text) == T_FALHA


def test_sem_gerador(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path, gerador=None)
    t = cli.get("/literatura/buscar?aba=sentido").text
    assert T_INDISP in t and 'action="/literatura/buscar/sentido"' not in t
    r = _postar(cli, frase="viés algorítmico")
    assert r.status_code == 503 and _alerta(r.text) == T_INDISP and _runs(copia) == 0


def test_sem_indice_nao_paga(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path, indexar=False)
    r = _postar(cli, frase="viés algorítmico")
    assert r.status_code == 200 and T_SEM_INDICE in r.text and _runs(copia) == 0
    assert sqlite3.connect(copia).execute("SELECT COUNT(*) FROM buscas_sentido").fetchone()[0] == 0


# ---------------------------------------------------------------- leitura
def test_tem_indice_semantico(demo, tmp_path):  # noqa: F811
    vazio = tmp_path / "v.db"
    sqlite3.connect(vazio).close()
    assert LeituraPainelSQLite(vazio).tem_indice_semantico("simulado", 8) is False
    copia = tmp_path / "b.db"
    shutil.copy(demo[0], copia)
    assert LeituraPainelSQLite(copia).tem_indice_semantico("simulado", 8) is False      # banco sem vetores
    assert len(_indexar(copia, EmbeddingsSimulado(8), n=1)) == 1
    leitura = LeituraPainelSQLite(copia)
    assert leitura.tem_indice_semantico("simulado", 8) is True
    assert leitura.tem_indice_semantico("simulado", 9) is False and leitura.tem_indice_semantico("outro", 8) is False


# ---------------------------------------------------------------- ligação no painel (main.py)
def test_gerador_so_com_a_chave(monkeypatch):
    import main
    from config import settings as S

    class Fab:
        @property
        def embeddings(self):
            raise AssertionError("não deveria criar o gerador sem a chave")
    nome = S.SEGREDOS[S.PROVEDORES["embeddings"]]
    monkeypatch.delenv(nome, raising=False)
    assert main._gerador_busca_sentido(Fab(), True) is None
    monkeypatch.setenv(nome, "x")
    assert main._gerador_busca_sentido(Fab(), False) is None                      # sem login: nunca
    monkeypatch.setitem(S.PROVEDORES, "embeddings", "embeddings_sem_segredo")      # provedor sem chave cadastrada: sem busca
    assert "embeddings_sem_segredo" not in S.SEGREDOS
    assert main._gerador_busca_sentido(Fab(), True) is None
