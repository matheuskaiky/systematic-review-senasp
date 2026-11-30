"""Filtros compactos com fichas (lista de achados): na barra, a busca, UF, Tecnologia e Status; os demais em "Mais filtros", fechado e
aberto sozinho quando algum avancado esta aplicado. Cada filtro aplicado vira uma ficha "Rotulo: valor" com um link que recarrega a
lista sem ele (GET, sem JavaScript; a pagina atual nao e guardada); "Limpar filtros" so com uma ou mais fichas. Os nomes dos parametros e
as URLs sao os de hoje."""
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import _app, demo  # noqa: E402,F401
from test_alvos_minimos import navegador  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def cli(demo, tmp_path_factory):  # noqa: F811
    banco, raw = demo
    return TestClient(_app(banco, raw, tmp_path_factory.mktemp("fichas"))[0])


def _form(h):
    return h[h.index('<form class="filtros" method="get" action="/achados">'):h.index("</form>")]


def _fichas(h):
    m = re.search(r'<ul class="filtro-fichas" aria-label="Filtros aplicados">(.*?)</ul>', h, re.S)
    return re.findall(r'<li class="filtro-ficha">(.*?) <a class="ficha-remover" href="([^"]*)" aria-label="([^"]*)"><span aria-hidden="true">×</span></a></li>',
                      m.group(1)) if m else []


def test_mesmos_parametros_de_hoje(cli):
    nomes = re.findall(r'name="([a-z_]+)"', _form(cli.get("/achados").text))
    assert sorted(nomes) == sorted(["uf", "esfera", "cidade", "tecnologia", "status", "confianca", "evidencia", "oficial", "origem",
                                    "solucao", "verificacao", "q"])


def test_barra_compacta_e_mais_filtros(cli):
    form = _form(cli.get("/achados").text)
    barra, mais = form.split('<details class="mais-filtros"', 1)
    assert re.findall(r'name="([a-z_]+)"', barra) == ["q", "uf", "tecnologia", "status"]
    assert re.findall(r'name="([a-z_]+)"', mais) == ["esfera", "cidade", "confianca", "evidencia", "oficial", "origem", "solucao", "verificacao"]
    assert mais.startswith("><summary>Mais filtros</summary>")
    assert barra.index('name="status"') < barra.index('<button class="botao" type="submit">Filtrar</button>')


@pytest.mark.parametrize("consulta, aberto", [("", False), ("?uf=SP", False), ("?q=placa&status=em_uso", False), ("?confianca=alta", True),
                                              ("?uf=SP&verificacao=pendente", True), ("?esfera=estadual", True)])
def test_mais_filtros_abre_so_com_filtro_avancado(cli, consulta, aberto):
    form = _form(cli.get("/achados" + consulta).text)
    assert ('<details class="mais-filtros" open>' in form) is aberto


def test_sem_filtro_sem_fichas_nem_limpar(cli):
    h = cli.get("/achados").text
    assert "fichas-filtros" not in h and "Limpar filtros" not in h


def test_uma_ficha_por_filtro_com_rotulo_e_link_sem_ele(cli):
    h = cli.get("/achados?uf=SP&tecnologia=leitura_placas&status=em_uso&confianca=alta&p=2").text
    assert _fichas(h) == [
        ("UF: SP", "/achados?tecnologia=leitura_placas&amp;status=em_uso&amp;confianca=alta", "Remover filtro UF"),
        ("Tecnologia: Leitura de placas de veículos", "/achados?uf=SP&amp;status=em_uso&amp;confianca=alta", "Remover filtro Tecnologia"),
        ("Status: Em uso", "/achados?uf=SP&amp;tecnologia=leitura_placas&amp;confianca=alta", "Remover filtro Status"),
        ("Confiança: Alta", "/achados?uf=SP&amp;tecnologia=leitura_placas&amp;status=em_uso", "Remover filtro Confiança"),
    ]
    assert '<a class="limpar-filtros" href="/achados">Limpar filtros</a>' in h


def test_ultima_ficha_volta_a_lista_sem_filtro(cli):
    assert _fichas(cli.get("/achados?evidencia=0").text) == [("Evidência: não localizada", "/achados", "Remover filtro Evidência")]


def test_valor_da_ficha_e_escapado_e_desconhecido_vem_como_chegou(cli):
    h = cli.get("/achados?q=%3Cb%3Ex&tecnologia=inexistente").text
    assert [f[0] for f in _fichas(h)] == ["Busca: &lt;b&gt;x", "Tecnologia: inexistente"]


def test_o_link_remover_tem_alvo_de_24_px(navegador):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(base + "/achados?uf=SP", wait_until="networkidle").status == 200
    caixa = pg.locator("a.ficha-remover").first.bounding_box()
    ctx.close()
    assert caixa["width"] >= 24 and caixa["height"] >= 24


def test_classes_das_fichas_nao_colidem_com_a_ficha_de_detalhe(navegador):  # noqa: F811
    """A ficha de detalhe (`dl.ficha`, em oito paginas) continua em grade de rotulo e valor: as fichas de filtro tem classes proprias."""
    css = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    assert ".filtro-ficha {" in css and ".filtro-fichas {" in css
    assert ".ficha { display: inline-flex" not in css and ".fichas { display: flex" not in css
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": 390, "height": 844})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(base + "/chamadas/1", wait_until="networkidle").status == 200
    m = pg.evaluate("() => [getComputedStyle(document.querySelector('dl.ficha')).display, document.documentElement.scrollWidth > innerWidth]")
    ctx.close()
    assert m == ["grid", False]
