"""PRISMA para baixar em SVG: GET /literatura/prisma.svg devolve o mesmo fluxo da pagina (as mesmas caixas, os mesmos rotulos e
valores, inclusive "nao divulgado"/"nao informado"/"nao executado"/"nao se aplica"), como arquivo SVG autonomo: bem formado, com
<title> e <desc>, o titulo e a legenda dentro dele, sem script, sem link e sem recurso externo. So para quem entrou no painel (o
visitante anonimo da divulgacao publica nao ve o botao e e levado a entrada)."""
import re
import xml.etree.ElementTree as ET
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import _app, demo  # noqa: E402,F401
from test_analises_vies import _cli  # noqa: E402
from test_triagem_vies import construir_vies  # noqa: E402
from test_divulgacao_prisma import _caixas, _com_removidos_pelo_modelo  # noqa: E402
from test_divulgacao_acesso import _painel  # noqa: E402
from test_autenticacao import _criar, _entrar  # noqa: E402
from apoio_divulgacao import gravar_politica  # noqa: E402
from painel import graficos, prisma_vies  # noqa: E402

SVG = "{http://www.w3.org/2000/svg}"
BOTAO = ('<a class="botao secundario pequeno" href="/literatura/prisma.svg" download aria-label="Baixar o diagrama PRISMA em SVG">'
         "Baixar diagrama (SVG)</a>")
LEGENDA = "Origem dos números: banco de pesquisa."
DESC = "Fluxo PRISMA: as etapas de identificação, triagem, elegibilidade e inclusão, com o número de cada caixa."
CAIXA_PAGINA = re.compile(r'<li class="caixa-prisma[^"]*"><span class="num-prisma">(.*?)</span>\s*<span>(.*?)(?:<br><small>(.*?)</small>)?</span></li>', re.S)


def _caixas_ordenadas_da_pagina(html):
    """[(rotulo, valor, nota)] na ordem da pagina, sem colapsar repetidos; a nota sem o link da triagem do modelo."""
    saida = []
    for num, rot, nota in CAIXA_PAGINA.findall(html):
        nota = re.sub(r"\s*\(<a [^>]*>[^<]*</a>\)", "", nota or "")
        saida.append((_texto(rot), _texto(num), _texto(nota)))
    return saida


def _caixas_ordenadas_do_svg(raiz):
    saida = []
    for g in raiz.iter(SVG + "g"):
        if g.get("class") != "caixa":
            continue
        textos = {t.get("class"): " ".join("".join(t.itertext()).split()) for t in g.iter(SVG + "text")}
        saida.append((g.get("data-rotulo"), g.get("data-valor"), textos.get("caixa-nota", ""), textos.get("caixa-valor"),
                      textos.get("caixa-rotulo"), len(list(g.iter(SVG + "rect")))))
    return saida


def _texto(html):
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


@pytest.fixture
def real(demo, tmp_path):  # noqa: F811
    return TestClient(_app(demo[0], demo[1], tmp_path, nome="real")[0])


@pytest.fixture
def vies(tmp_path):
    construir_vies(tmp_path / "busca.db", tmp_path / "raw")
    return _cli(tmp_path / "busca.db", tmp_path)


def _raiz(r):
    assert r.status_code == 200 and r.headers.get("content-type", "").startswith("image/svg+xml"), r.status_code
    return ET.fromstring(r.content)


def _caixas_svg(raiz):
    return {g.get("data-rotulo"): g.get("data-valor") for g in raiz.iter(SVG + "g") if g.get("class") == "caixa"}


@pytest.mark.parametrize("banco", ["real", "vies"])
def test_rota_devolve_o_svg_para_baixar(request, banco):
    r = request.getfixturevalue(banco).get("/literatura/prisma.svg")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/svg+xml")
    assert r.headers["content-disposition"] == 'attachment; filename="prisma.svg"'


@pytest.mark.parametrize("banco", ["real", "vies"])
def test_svg_autonomo_com_titulo_desc_e_legenda(request, banco):
    raiz = _raiz(request.getfixturevalue(banco).get("/literatura/prisma.svg"))
    assert raiz.tag == SVG + "svg" and raiz.get("viewBox")
    assert raiz.find(SVG + "title").text == "Fluxo PRISMA" and (raiz.find(SVG + "desc").text or "").strip()
    textos = [" ".join("".join(t.itertext()).split()) for t in raiz.iter(SVG + "text")]
    assert "Fluxo PRISMA" in textos and LEGENDA in textos


@pytest.mark.parametrize("banco", ["real", "vies"])
def test_svg_sem_script_link_nem_recurso_externo(request, banco):
    r = request.getfixturevalue(banco).get("/literatura/prisma.svg")
    raiz = _raiz(r)
    nomes = {e.tag.split("}")[-1] for e in raiz.iter()}
    assert not nomes & {"script", "a", "foreignObject", "image", "use"}
    atributos = [k.split("}")[-1] for e in raiz.iter() for k in e.attrib]
    assert "href" not in atributos and not [a for a in atributos if a.startswith("on")]
    assert "url(" not in r.text and "@import" not in r.text and "http://" not in r.text.replace("http://www.w3.org/2000/svg", "")


@pytest.mark.parametrize("banco, n", [("real", 20), ("vies", 26)])
def test_mesmas_caixas_da_pagina_na_mesma_ordem(request, banco, n):
    cli = request.getfixturevalue(banco)
    pagina = _caixas_ordenadas_da_pagina(cli.get("/literatura/prisma").text)
    svg = _caixas_ordenadas_do_svg(_raiz(cli.get("/literatura/prisma.svg")))
    assert len(pagina) == n == len(svg)
    for (rot, val, nota), (d_rot, d_val, s_nota, s_val, s_rot, n_rect) in zip(pagina, svg):
        assert (d_rot, d_val, s_val, s_rot, s_nota, n_rect) == (rot, val, val, rot, nota, 1), rot


@pytest.mark.parametrize("banco", ["real", "vies"])
def test_svg_cabe_no_viewbox_e_com_descricao_e_estilo(request, banco):
    raiz = _raiz(request.getfixturevalue(banco).get("/literatura/prisma.svg"))
    assert raiz.find(SVG + "desc").text == DESC
    estilo = "".join(e.text or "" for e in raiz.iter(SVG + "style"))
    for regra in ("font-family: system-ui, sans-serif", "fill: #ffffff", "stroke: #6e6e73", "fill: #111111"):
        assert regra in estilo, regra
    x0, y0, w, h = (float(v) for v in raiz.get("viewBox").split())
    for r in raiz.iter(SVG + "rect"):
        x, y, rw, rh = (float(r.get(k)) for k in ("x", "y", "width", "height"))
        assert x >= x0 and y >= y0 and x + rw <= x0 + w and y + rh <= y0 + h
    for t in raiz.iter(SVG + "text"):
        assert y0 <= float(t.get("y")) <= y0 + h and x0 <= float(t.get("x")) <= x0 + w
    n_fases = len({g.get("data-fase") for g in raiz.iter(SVG + "g") if g.get("class") == "caixa"})
    setas = [e for e in raiz.iter() if e.get("class") == "seta"]
    assert n_fases >= 4 and len(setas) == n_fases - 1
    for ts in raiz.iter(SVG + "tspan"):
        assert len(ts.text or "") <= 90


@pytest.mark.parametrize("banco", ["real", "vies"])
def test_svg_sem_o_nome_da_view_nem_o_link_da_triagem(request, banco):
    r = request.getfixturevalue(banco).get("/literatura/prisma.svg")
    assert "v_prisma" not in r.text and "ver a triagem do modelo" not in r.text


def test_svg_escapa_texto_e_atributos():
    raro = 'A & B < C > "D" \'E\''
    fases = [{"id": "identificacao", "titulo": raro, "nota": None,
              "caixas": [{"rotulo": raro, "valor": raro, "especial": True, "nota": raro, "link_triagem": False}]}]
    raiz = ET.fromstring(graficos.fluxo_prisma(fases, raro).encode("utf-8"))
    g = next(g for g in raiz.iter(SVG + "g") if g.get("class") == "caixa")
    assert g.get("data-rotulo") == raro and g.get("data-valor") == raro
    textos = [" ".join("".join(t.itertext()).split()) for t in raiz.iter(SVG + "text")]
    assert textos.count(raro) >= 5                                         # titulo da fase, valor, rotulo, nota e legenda
    rotulo = next(t for t in g.iter(SVG + "text") if t.get("class") == "caixa-rotulo")
    assert " ".join("".join(rotulo.itertext()).split()) == raro


def test_as_duas_rotas_usam_a_mesma_funcao_do_fluxo(real, monkeypatch):
    marcado = {"fases": [{"id": "x", "titulo": "Fase marcada", "nota": None, "caixas": [
        {"rotulo": "caixa marcada", "valor": "123", "especial": False, "nota": "", "link_triagem": False, "origem": None}]}]}
    original = prisma_vies.fluxo
    chamadas = []

    def falso(leitura, contexto, ocultos):
        chamadas.append(1)
        p, d = original(leitura, contexto, ocultos)
        return marcado, d
    monkeypatch.setattr(prisma_vies, "fluxo", falso)
    assert "caixa marcada" in real.get("/literatura/prisma").text
    assert _caixas_svg(_raiz(real.get("/literatura/prisma.svg"))) == {"caixa marcada": "123"}
    assert len(chamadas) == 2


def test_sem_banco_a_rota_do_svg_responde_como_a_pagina(demo, tmp_path):  # noqa: F811
    cli = TestClient(_app(tmp_path / "nao_existe.db", demo[1], tmp_path, nome="real")[0])
    a, b = cli.get("/literatura/prisma"), cli.get("/literatura/prisma.svg")
    assert (a.status_code, a.text) == (b.status_code, b.text)


M = "buscas manuais: registros retornados (contagem informada)"
S = "Google Scholar: registros retornados"
F = "removidos por ferramenta automatica (triagem de escopo do modelo, sem decisao humana)"
O = "artigos unicos para triagem"


def _d(n_manuais=1, n_scholar=1, fase_extra=False):
    caixas = [{"ordem": 1, "fase": "identificacao", "metrica": S, "valor": 10},
              {"ordem": 2, "fase": "identificacao", "metrica": M, "valor": 20},
              {"ordem": 3, "fase": "identificacao", "metrica": F, "valor": 3},
              {"ordem": 4, "fase": "triagem", "metrica": O, "valor": 1234}]
    if fase_extra:
        caixas.append({"ordem": 5, "fase": "outra_fase", "metrica": O, "valor": 1})
    return {"caixas": caixas, "motivos": [], "n_buscas_manuais": n_manuais, "n_buscas_scholar": n_scholar}


def _cx(p):
    return [(f["titulo"], c["rotulo"], c["valor"], c["especial"], c["nota"], c["link_triagem"], c["origem"])
            for f in p["fases"] for c in f["caixas"]]


from painel import rotulos as R  # noqa: E402
MODELO_NOTA = "triagem de escopo do modelo, só com confiança alta; decisão humana sempre vence"


@pytest.mark.parametrize("d, ocultos, esperado", [
    (_d(), frozenset(), [("Identificação", R.rotulo(R.PRISMA, S), "10", False, "", False, "scholar"),
                         ("Identificação", R.rotulo(R.PRISMA, M), "20", False, "contagem informada por você", False, "manual"),
                         ("Identificação", R.rotulo(R.PRISMA, F), "3", False, MODELO_NOTA, True, None),
                         ("Triagem (título e resumo)", R.rotulo(R.PRISMA, O), "1.234", False, "", False, None)]),
    (_d(n_manuais=0, n_scholar=0), frozenset(), [("Identificação", R.rotulo(R.PRISMA, S), "não executado", True, "", False, "scholar"),
                         ("Identificação", R.rotulo(R.PRISMA, M), "não informado", True, "contagem informada por você", False, "manual"),
                         ("Identificação", R.rotulo(R.PRISMA, F), "3", False, MODELO_NOTA, True, None),
                         ("Triagem (título e resumo)", R.rotulo(R.PRISMA, O), "1.234", False, "", False, None)]),
    (_d(n_manuais=0, n_scholar=0), frozenset({S, M, F}), [("Identificação", R.rotulo(R.PRISMA, S), "não divulgado", True, "", False, "scholar"),
                         ("Identificação", R.rotulo(R.PRISMA, M), "não divulgado", True, "contagem informada por você", False, "manual"),
                         ("Identificação", R.rotulo(R.PRISMA, F), "não divulgado", True, MODELO_NOTA, True, None),
                         ("Triagem (título e resumo)", R.rotulo(R.PRISMA, O), "1.234", False, "", False, None)]),
])
def test_montar_prisma_estudo(d, ocultos, esperado):
    assert _cx(prisma_vies.montar_prisma_estudo(d, ocultos)) == esperado


def test_montar_prisma_estudo_fase_desconhecida_usa_o_id():
    p = prisma_vies.montar_prisma_estudo(_d(fase_extra=True), frozenset())
    assert [f["titulo"] for f in p["fases"]] == ["Identificação", "Triagem (título e resumo)", "outra_fase"]
    assert all(f["nota"] is None and set(f) >= {"id", "titulo", "caixas"} for f in p["fases"])


def test_leitor_ve_o_botao_e_o_mesmo_fluxo_e_o_visitante_nao(demo, tmp_path):  # noqa: F811
    app, contas, contas_db, copia = _painel(demo, tmp_path, banco="real")
    _com_removidos_pelo_modelo(copia)
    gravar_politica(contas, "real")
    visitante = TestClient(app)
    assert BOTAO not in visitante.get("/literatura/prisma").text
    r = visitante.get("/literatura/prisma.svg", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/entrar")
    _criar((visitante, contas, None, contas_db), "leo", "Leitor")
    leitor = TestClient(app)
    assert _entrar(leitor, "leo").status_code == 303
    h = leitor.get("/literatura/prisma").text
    assert h.count(BOTAO) == 1 and h.index('<p class="legenda-prisma">') < h.index(BOTAO) < h.index('<details class="cartao como-ler-prisma">')
    pagina = {rot: _texto(v) for rot, v in _caixas(h).items()}
    assert _caixas_svg(_raiz(leitor.get("/literatura/prisma.svg"))) == pagina


def test_visitante_do_vies_sem_botao_e_levado_a_entrada(demo, tmp_path):  # noqa: F811
    app, contas, _, _ = _painel(demo, tmp_path, banco="vies")
    gravar_politica(contas, "vies")
    visitante = TestClient(app)
    assert BOTAO not in visitante.get("/literatura/prisma").text
    r = visitante.get("/literatura/prisma.svg", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/entrar")


def test_botao_no_vies(vies):
    h = vies.get("/literatura/prisma").text
    assert h.count(BOTAO) == 1 and h.index('<p class="legenda-prisma">') < h.index(BOTAO) < h.index('<details class="cartao como-ler-prisma">')
