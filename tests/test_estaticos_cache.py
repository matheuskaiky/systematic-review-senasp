"""CSS e JS do painel nunca ficam velhos no navegador: `Cache-Control: no-cache` obriga a conferir com o servidor a cada
página (resposta 304, barata, quando nada mudou). As fontes, com versão no nome, continuam um ano em cache."""
import shutil

import pytest
from fastapi.testclient import TestClient

from test_painel import _app, demo  # noqa: F401


@pytest.fixture(scope="module")
def cli(demo, tmp_path_factory):  # noqa: F811
    pasta = tmp_path_factory.mktemp("estaticos")
    copia = pasta / "demo.db"
    shutil.copy(demo[0], copia)
    app, _ = _app(copia, demo[1], pasta)
    return TestClient(app)


@pytest.mark.parametrize("arquivo", ["painel.css", "painel.js", "analises.css", "copiar.js", "metodologia.css", "andamento.js",
                                     "nova_execucao.js"])
def test_css_e_js_sempre_conferidos(cli, arquivo):
    r = cli.get(f"/static/{arquivo}")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache" and r.headers.get("etag")
    r2 = cli.get(f"/static/{arquivo}", headers={"If-None-Match": r.headers["etag"]})
    assert r2.status_code == 304 and r2.headers["cache-control"] == "no-cache"


def test_fontes_continuam_um_ano(cli):
    r = cli.get("/static/fonts/inter-latin-wght-normal.woff2")
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"

