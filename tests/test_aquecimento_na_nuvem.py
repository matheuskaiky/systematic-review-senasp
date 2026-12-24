"""Aquecimento da busca na literatura: no computador, o painel lê o texto dos documentos ao subir; na nuvem (PostgreSQL), não,
porque cada partida do serviço puxaria do banco o texto de todos os documentos. Lá, só a primeira busca lê os textos."""
import re
import shutil
import sys
import threading

import pytest
from fastapi.testclient import TestClient

from adaptadores import migrador_postgres as M
from adaptadores.bruto_local import BrutoLocal
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from config import consultas as C, settings as S, vocabulario as V
from painel.app import Contexto, criar_app
from test_pagina_busca_literatura import _preparar
from test_painel import demo  # noqa: F401

BUSCA = "/literatura/buscar?q=zebraquantica"


def _montar(demo, pasta, monkeypatch, **campos):  # noqa: F811
    """(app, leituras): `leituras` anota cada leitura das obras e das páginas dos documentos feita para a busca."""
    banco, raw = demo
    pasta.mkdir(parents=True, exist_ok=True)
    copia = pasta / "demo.db"
    shutil.copy(banco, copia)
    _preparar(copia)
    leituras = []
    for nome in ("obras_busca_literatura", "paginas_busca_literatura"):
        original = getattr(LeituraPainelSQLite, nome)
        monkeypatch.setattr(LeituraPainelSQLite, nome,
                            lambda self, *a, _o=original, _n=nome: leituras.append(_n) or _o(self, *a))
    ctx = Contexto(banco="real", nome_banco=copia.name, somente_leitura=False, pasta_backup=pasta / "b", ufs=dict(C.UFS),
                   status_permitidos=set(V.STATUS) | set(V.STATUS_FINAL_EXTRA), status_definicoes=dict(V.STATUS),
                   hosts_permitidos=("testserver",), **campos)
    return criar_app(LeituraPainelSQLite(copia), lambda: RepositorioSQLite(copia), BrutoLocal(raw), ctx), leituras


def _sem_token(html):
    return re.sub(r'name="csrf" value="[^"]*"', "", html)


def test_o_padrao_do_contexto_e_aquecer():
    campo = Contexto.__dataclass_fields__["aquecer_busca_literatura"]
    assert campo.default is True


def test_sem_aquecimento_a_partida_e_as_outras_paginas_nao_leem_os_textos(demo, tmp_path, monkeypatch):  # noqa: F811
    app, leituras = _montar(demo, tmp_path, monkeypatch, aquecer_busca_literatura=False)
    with TestClient(app) as cli:
        assert getattr(app.state, "aquecimento_busca_literatura", None) is None
        assert "aquecer-busca-literatura" not in {t.name for t in threading.enumerate()}
        for caminho in ("/", "/literatura/artigos", "/literatura/buscar"):
            assert cli.get(caminho).status_code == 200
        assert "paginas_busca_literatura" not in leituras


def test_sem_aquecimento_so_a_primeira_busca_le_os_textos(demo, tmp_path, monkeypatch):  # noqa: F811
    app, leituras = _montar(demo, tmp_path, monkeypatch, aquecer_busca_literatura=False)
    with TestClient(app) as cli:
        for _ in range(3):
            assert cli.get(BUSCA).status_code == 200
    assert leituras.count("paginas_busca_literatura") == 1


def test_o_resultado_da_busca_e_o_mesmo_com_e_sem_aquecimento(demo, tmp_path, monkeypatch):  # noqa: F811
    paginas = []
    for aquecer in (True, False):
        app, leituras = _montar(demo, tmp_path / str(aquecer), monkeypatch, aquecer_busca_literatura=aquecer)
        with TestClient(app) as cli:
            if aquecer:
                app.state.aquecimento_busca_literatura.join(30)
                assert leituras.count("paginas_busca_literatura") == 1
            paginas.append(_sem_token(cli.get(BUSCA).text))
    assert "<mark>" in paginas[0] and paginas[0] == paginas[1]


def test_o_aquecimento_dos_textos_das_secretarias_nao_muda(demo, tmp_path, monkeypatch):  # noqa: F811
    app, _ = _montar(demo, tmp_path, monkeypatch, aquecer_busca_literatura=False)
    with TestClient(app):
        assert app.state.aquecimento_cache_texto is not None
        app.state.aquecimento_cache_texto.join(30)


def _contexto_do_main(monkeypatch, *argv):
    """O Contexto que `python main.py painel ...` entrega ao painel, sem servir nada."""
    import uvicorn
    import main
    import painel.app as painel_app
    visto = {}
    monkeypatch.setattr(painel_app, "criar_app", lambda leitura, fab, bruto, contexto, **kw: visto.update(c=contexto) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    monkeypatch.setattr(sys, "argv", ["main.py", "painel", *argv])
    main.main()
    return visto["c"]


@pytest.mark.parametrize("banco", ["real", "vies"])
def test_no_computador_o_painel_continua_aquecendo(ambiente_cli, monkeypatch, banco):
    monkeypatch.delenv("DB_BACKEND", raising=False)
    caminho = ambiente_cli / "data" / ("busca.db" if banco == "real" else "vies/busca.db")
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "busca.db")
    caminho.parent.mkdir(parents=True, exist_ok=True)
    RepositorioSQLite(caminho).fechar()
    contexto = _contexto_do_main(monkeypatch, "--banco", banco)
    assert contexto.aquecer_busca_literatura is True and contexto.nome_banco == "busca.db"


@pytest.mark.postgres
@pytest.mark.parametrize("banco", ["real", "vies"])
def test_no_postgres_o_painel_nao_aquece(ambiente_cli, pg_url, monkeypatch, banco):
    M.aplicar(pg_url)
    M.aplicar(pg_url, esquema="vies")
    monkeypatch.setenv("DB_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", pg_url)
    contexto = _contexto_do_main(monkeypatch, "--banco", banco)
    assert contexto.aquecer_busca_literatura is False and contexto.nome_banco == "PostgreSQL"
