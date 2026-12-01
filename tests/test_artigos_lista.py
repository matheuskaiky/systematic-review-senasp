"""Lista de artigos: uma so ajuda para os filtros ("Como os filtros decidem", com as secoes Brasil e Relevancia e os textos de hoje)
na linha da contagem, com o fragmento #como-a-relevancia-e-calculada mostrando a secao; o aviso de quarentena com as tres acoes numa
linha de botoes de texto de pelo menos 24 px; a coluna "Triagem (titulo e resumo)" com o selo sem a etapa; o titulo do artigo como
link de linha de ate duas linhas, com o titulo inteiro em title, e os autores em texto mutado."""
import re
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import _app, demo  # noqa: E402,F401
from test_divulgacao_prisma import _com_removidos_pelo_modelo  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
MODELO = RAIZ / "painel" / "templates" / "artigos.html"
AJUDA = '<details class="ajuda-filtros"><summary>Como os filtros decidem</summary>'
SEC_BRASIL = '<h2 class="subtitulo-ajuda">Brasil</h2>'
SEC_REL = '<h2 class="subtitulo-ajuda" id="como-a-relevancia-e-calculada">Relevância</h2>'
TEXTOS_BRASIL = ("Há dois indícios, independentes.", "<li><strong>Brasil, com certeza</strong>: os dois indícios.</li>",
                 "É só um filtro: nada é excluído, e os indícios podem errar")
TEXTOS_REL = ("É uma <strong>ajuda para priorizar</strong>, não um critério de inclusão", '<h3 class="subtitulo-marcadores">Marcadores de Brasil</h3>',
              '<h3 class="subtitulo-marcadores">Marcadores de tema (segurança pública)</h3>')


@pytest.fixture(scope="module")
def banco_q(demo, tmp_path_factory):  # noqa: F811
    pasta = tmp_path_factory.mktemp("artigos")
    copia = pasta / "demo.db"
    shutil.copy(demo[0], copia)
    _com_removidos_pelo_modelo(copia)
    return copia, demo[1], pasta


@pytest.fixture
def pagina(banco_q):
    copia, raw, pasta = banco_q
    return TestClient(_app(copia, raw, pasta)[0]).get("/literatura/artigos").text


def test_uma_so_ajuda_na_linha_da_contagem(pagina):
    h = pagina
    assert h.count(AJUDA) == 1 and h.count(SEC_BRASIL) == 1 and h.count(SEC_REL) == 1
    assert 'class="ajuda-filtro"' not in h and 'class="regra-relevancia"' not in h and "Como o filtro Brasil decide" not in h
    assert h.index('<p class="contagem">') < h.index(AJUDA) < h.index(SEC_BRASIL) < h.index(SEC_REL)
    fim = h.index("</details>", h.index(SEC_REL))
    for t in TEXTOS_BRASIL:
        assert h.index(SEC_BRASIL) < h.index(t) < h.index(SEC_REL), t
    for t in TEXTOS_REL:
        assert h.index(SEC_REL) < h.index(t) < fim, t
    assert h.index(AJUDA) > h.index("</form>")


def test_aviso_de_quarentena_com_as_tres_acoes(pagina):
    m = re.search(r'<p class="aviso aviso-forte" role="status"><strong class="em-linha">2</strong> artigos excluídos pelo modelo estão '
                  r'ocultos desta lista \(quarentena temporária: nada foi apagado e a decisão é sua\)\.\s*<span class="aviso-acoes">'
                  r'<a href="([^"]+)">Mostrar</a>\s*<a href="([^"]+)">Ver só os excluídos</a>\s*'
                  r'<a href="/triagem-escopo">Entender a triagem do modelo</a></span></p>', pagina)
    assert m and "llm=todos" in m.group(1) and "llm=excluido" in m.group(2)


def test_coluna_triagem_com_a_etapa_no_cabecalho(pagina):
    assert "<th>Triagem (título e resumo)</th>" in pagina and "<th>Triagem</th>" not in pagina
    corpo = pagina.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    assert '<span class="apoio">título e resumo</span>' not in corpo
    t = MODELO.read_text(encoding="utf-8")
    assert '{{ s.triagem(a.decisao, "") }}' in t and '{{ s.triagem(a.decisao_texto_completo, "texto completo", apoio=true) }}' in t


@pytest.mark.parametrize("expr, esperado", [
    ('{{ s.triagem("incluir", "") }}', '<span class="selo ok">Incluído</span>'),
    ('{{ s.triagem("excluir", "") }}', '<span class="selo st-descartado">Excluído</span>'),
    ('{{ s.triagem("pendente", "") }}', '<span class="selo neutro">Pendente</span>'),
    ('{{ s.triagem(none, "") }}', '<span class="selo neutro">Pendente</span>'),
    ('{{ s.triagem("incluir", "", apoio=true) }}', '<span class="apoio ok">Incluído</span>'),
    ('{{ s.triagem("incluir") }}', '<span class="selo ok">Incluído</span> <span class="apoio">título e resumo</span>'),
])
def test_macro_triagem_com_etapa_vazia_sem_apoio(expr, esperado):
    from jinja2 import Environment, FileSystemLoader
    env = Environment(loader=FileSystemLoader(str(RAIZ / "painel" / "templates")), autoescape=True)
    saida = env.from_string('{% import "_selos.html" as s %}' + expr).render().strip()
    assert saida == esperado


def test_titulo_com_o_texto_inteiro_em_title(pagina):
    linhas = re.findall(r'<tr><td><a class="titulo-linha" href="/literatura/artigos/(\d+)" title="([^"]*)">', pagina)
    assert len(linhas) >= 5 and all(t for _, t in linhas)


def _porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def nav(banco_q):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright não está instalado neste ambiente.")
    import uvicorn
    copia, raw, pasta = banco_q
    app = _app(copia, raw, pasta)[0]
    for m in app.user_middleware:
        if m.cls.__name__ == "TrustedHostMiddleware":
            m.kwargs["allowed_hosts"] = ["127.0.0.1", "testserver"]
    app.middleware_stack = app.build_middleware_stack()
    porta = _porta_livre()
    sv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=porta, log_level="error"))
    threading.Thread(target=sv.run, daemon=True).start()
    for _ in range(100):
        if sv.started:
            break
        time.sleep(.05)
    pw = sync_playwright().start()
    try:
        br = pw.chromium.launch()
    except Exception as erro:  # noqa: BLE001
        pw.stop()
        sv.should_exit = True
        pytest.skip(f"Chromium não pôde ser aberto ({str(erro).splitlines()[0][:120]}).")
    yield br, f"http://127.0.0.1:{porta}"
    br.close()
    pw.stop()
    sv.should_exit = True


def test_navegador_selos_acoes_e_titulos(nav):
    br, base = nav
    pg = br.new_page(viewport={"width": 1440, "height": 900})
    assert pg.goto(base + "/literatura/artigos", wait_until="networkidle").status == 200
    m = pg.evaluate("""() => ({
      selos: [...document.querySelectorAll('tbody tr td:nth-child(7) .selo')].map(e => e.getBoundingClientRect().height),
      acoes: [...document.querySelectorAll('.aviso-acoes a')].map(e => e.getBoundingClientRect().height),
      titulos: [...document.querySelectorAll('a.titulo-linha')].map(a => { const s = getComputedStyle(a);
        return { sub: s.textDecorationLine, peso: s.fontWeight, clamp: s.webkitLineClamp }; }),
      autores: [...document.querySelectorAll('tbody td:first-child small.fornecedor')].map(e => getComputedStyle(e).color),
      mutado: (() => { const r = document.createElement('span'); r.style.color = 'var(--texto-mutado)'; document.body.append(r);
                       const c = getComputedStyle(r).color; r.remove(); return c; })() })""")
    pg.close()
    assert m["selos"] and max(m["selos"]) <= 24
    assert len(m["acoes"]) == 3 and min(m["acoes"]) >= 24
    assert m["titulos"] and all(t == {"sub": "none", "peso": "500", "clamp": "2"} for t in m["titulos"]), m["titulos"][:2]
    assert m["autores"] and set(m["autores"]) == {m["mutado"]}


def test_navegador_fragmento_mostra_a_secao_da_relevancia(nav):
    br, base = nav
    pg = br.new_page(viewport={"width": 1440, "height": 900})
    pg.goto(base + "/literatura/artigos#como-a-relevancia-e-calculada", wait_until="networkidle")
    visivel = pg.evaluate("() => { const e = document.getElementById('como-a-relevancia-e-calculada'); "
                          "return !!e && e.checkVisibility() && e.closest('details').open; }")
    pg.close()
    assert visivel is True
