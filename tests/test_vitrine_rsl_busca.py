"""Busca por sentido na vitrine pública da rsl: o visitante sem login busca com limite por visitante e limite do dia."""
import re
import shutil

import pytest
from fastapi.testclient import TestClient

from adaptadores.bruto_local import BrutoLocal
from adaptadores.contas_sqlite import ContasSQLite
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores.simulados import EmbeddingsSimulado
from config import consultas as C, vocabulario as V
from dominio import vitrine_rsl as VT
from painel.app import Contexto, criar_app
from test_busca_sentido_pagina import _indexar, _runs
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _nunca_abre_o_data_real  # noqa: F401


def _montar(demo, tmp_path, vitrine=True):  # noqa: F811
    db, raw = demo
    tmp_path.mkdir(parents=True, exist_ok=True)
    copia = tmp_path / "demo.db"
    shutil.copy(db, copia)
    g = EmbeddingsSimulado(8)
    _indexar(copia, g)
    ctx = Contexto(banco="vies", nome_banco=copia.name, somente_leitura=False, pasta_backup=tmp_path / "b", ufs=dict(C.UFS),
                   status_permitidos=set(V.STATUS) | set(V.STATUS_FINAL_EXTRA), status_definicoes=dict(V.STATUS),
                   hosts_permitidos=("testserver",), autenticacao=True, vitrine=vitrine,
                   busca_sentido_limite=200, busca_sentido_config=("hcfg", '{"operacao": "buscar-por-sentido"}'))
    contas = ContasSQLite(tmp_path / "contas.db")
    contas.garantir_padrao()
    app = criar_app(LeituraPainelSQLite(copia), lambda: RepositorioSQLite(copia), BrutoLocal(raw), ctx, contas=contas,
                    executor=object(), gerador_embeddings=g)
    return app, copia


def _csrf(cli):
    return re.search(r'name="csrf" value="([^"]+)"', cli.get("/literatura/buscar?aba=sentido").text).group(1)


def _buscar(cli, frase):
    return cli.post("/literatura/buscar/sentido", data={"csrf": _csrf(cli), "frase": frase}, follow_redirects=False)


def test_a_aba_por_sentido_aparece_para_o_visitante(demo, tmp_path):  # noqa: F811
    app, _ = _montar(demo, tmp_path)
    t = TestClient(app).get("/literatura/buscar?aba=sentido").text
    assert "Por sentido" in t and VT.AVISO_PRELIMINAR in t


def test_sem_o_interruptor_a_aba_e_o_envio_continuam_fechados(demo, tmp_path):  # noqa: F811
    app, _ = _montar(demo, tmp_path, vitrine=False)
    cli = TestClient(app)
    r = cli.post("/literatura/buscar/sentido", data={"frase": "viés"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/entrar")


def test_o_visitante_busca_e_ve_o_resultado(demo, tmp_path):  # noqa: F811
    app, copia = _montar(demo, tmp_path)
    cli = TestClient(app)
    r = _buscar(cli, "viés algorítmico na polícia")
    assert r.status_code == 303 and r.headers["location"].startswith("/literatura/buscar?aba=sentido")
    assert _runs(copia) == 1
    pagina = cli.get(r.headers["location"], follow_redirects=False)
    assert pagina.status_code == 200 and VT.AVISO_PRELIMINAR in pagina.text


def test_a_mesma_frase_vem_da_memoria_e_nao_gasta_o_limite(demo, tmp_path):  # noqa: F811
    app, copia = _montar(demo, tmp_path)
    cli = TestClient(app)
    for _ in range(VT.LIMITE_POR_VISITANTE + 2):
        assert _buscar(cli, "mesma frase").status_code == 303
    assert _runs(copia) == 1


def test_limite_por_visitante(demo, tmp_path):  # noqa: F811
    app, copia = _montar(demo, tmp_path)
    cli = TestClient(app)
    for i in range(VT.LIMITE_POR_VISITANTE):
        assert _buscar(cli, f"frase numero {i}").status_code == 303
    r = _buscar(cli, "frase de mais")
    assert r.status_code == 429 and f"Você já fez {VT.LIMITE_POR_VISITANTE} buscas" in r.text
    assert _runs(copia) == VT.LIMITE_POR_VISITANTE
    outro = TestClient(app)                                     # outro visitante (outro cookie) ainda pode
    assert _buscar(outro, "frase de outro visitante").status_code == 303


def test_limite_do_dia_somando_todos_os_visitantes(demo, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(VT, "LIMITE_GLOBAL_DIA", 2)
    app, copia = _montar(demo, tmp_path)
    assert _buscar(TestClient(app), "primeira busca do dia").status_code == 303
    assert _buscar(TestClient(app), "segunda busca do dia").status_code == 303
    r = _buscar(TestClient(app), "terceira busca do dia")
    assert r.status_code == 429 and "limite de hoje" in r.text
    assert _runs(copia) == 2


@pytest.mark.parametrize("frase", ["x" * (VT.FRASE_MAXIMA + 1), ""])
def test_frase_longa_ou_vazia_e_recusada_sem_gastar(demo, tmp_path, frase):  # noqa: F811
    app, copia = _montar(demo, tmp_path)
    r = _buscar(TestClient(app), frase)
    assert r.status_code == 400 and _runs(copia) == 0


def test_sem_csrf_e_recusado(demo, tmp_path):  # noqa: F811
    app, copia = _montar(demo, tmp_path)
    r = TestClient(app).post("/literatura/buscar/sentido", data={"frase": "viés"}, follow_redirects=False)
    assert r.status_code == 403 and _runs(copia) == 0


@pytest.mark.parametrize("rota", ["/", "/literatura/artigos", "/analises", "/literatura/referencias"])
def test_so_a_pagina_da_busca_ganha_a_aba(demo, tmp_path, rota):  # noqa: F811
    app, _ = _montar(demo, tmp_path)
    assert "/literatura/buscar/sentido" not in TestClient(app).get(rota).text
