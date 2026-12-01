"""design/tools/LEIAME.md so cita caminhos que existem: todo caminho entre crases (com barra ou com extensao de arquivo) existe a
partir da raiz do repositorio ou de design/ (um curinga precisa casar com pelo menos um arquivo), e todo nome de documento .md citado
existe; o ciclo de quatro comandos e o do repositorio."""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
LEIAME = RAIZ / "design" / "tools" / "LEIAME.md"
EXT = (".md", ".py", ".css", ".txt", ".json", ".sh", ".woff2", ".svg")
# saidas geradas (fora do git) e nomes do pacote externo de icones: citados de proposito, nao sao arquivos do repositorio
PERMITIDOS = {"build/css/", "build/css/*.css", "design/build/css/*.css", "@phosphor-icons/core@2.1.1", "regular/", "fill/", "duotone/",
              "assets/"}
CICLO = ("`.venv/bin/python design/tools/gerar_painel_css.py design`", "`.venv/bin/python design/tools/lint_css.py painel/static`",
         "`.venv/bin/python design/python/verifica_tema.py painel/static/painel.css`", "`.venv/bin/python design/tools/tokens.py`")


def _existe(caminho):
    caminho = caminho.rstrip("/").split(" ")[0]
    for base in (RAIZ, RAIZ / "design", RAIZ / "design" / "tools", RAIZ / "painel"):
        if any(c in caminho for c in "*?["):
            if list(base.glob(caminho)):
                return True
        elif (base / caminho).exists():
            return True
    return False


def _citados(texto):
    saida = set()
    for trecho in re.findall(r"`([^`\n]+)`", texto):
        for parte in trecho.split():
            parte = parte.strip("(),;:")
            if "<" in parte or "…" in parte or parte.startswith(("-", ".venv/", "python", "/", "%", "http")):
                continue
            if "/" in parte or parte.endswith(EXT):
                saida.add(parte)
    for nome in re.findall(r"\b[\w.-]+\.md\b", texto):
        saida.add(nome)
    return saida


def test_todo_caminho_citado_existe():
    texto = LEIAME.read_text(encoding="utf-8")
    faltam = sorted(c for c in _citados(texto) - PERMITIDOS if not _existe(c) and not (RAIZ / "docs").joinpath(c).exists()
                    and not ("/" not in c and list(RAIZ.rglob(c))))
    assert faltam == []


def test_o_ciclo_de_quatro_comandos_do_repositorio():
    texto = LEIAME.read_text(encoding="utf-8")
    for comando in CICLO:
        assert comando in texto, comando


# ---------------- menu recolhido: as telas 02, 12 e 14 sem corte nem rolagem lateral, nos dois temas ----------------
import sys  # noqa: E402
import pytest  # noqa: E402
sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador  # noqa: E402,F401

CORTE = """() => { const fora = [];
  for (const e of document.querySelectorAll('main h1, main h2, main .sub, main label, main button, main .botao, main th, main .kpi')) {
    if (!e.offsetParent) continue;
    const s = getComputedStyle(e);
    if (s.overflow === 'hidden' && s.textOverflow !== 'ellipsis' && e.scrollWidth > e.clientWidth + 1) fora.push(e.tagName + '.' + e.className);
    const r = e.getBoundingClientRect(); if (r.right > window.innerWidth + 1) fora.push('fora:' + e.tagName + '.' + e.className); }
  return { lateral: document.documentElement.scrollWidth > window.innerWidth, fora }; }"""


@pytest.mark.parametrize("tema", ["light", "dark"])
@pytest.mark.parametrize("caminho", ["/", "/literatura/artigos", "/literatura/triagem"])
def test_menu_recolhido_sem_corte(navegador, caminho, tema):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": 1440, "height": 900}, color_scheme=tema)
    ctx.add_cookies(cookies + [{"name": "menu", "value": "recolhido", "domain": "127.0.0.1", "path": "/"}])
    pg = ctx.new_page()
    assert pg.goto(base + caminho, wait_until="networkidle").status == 200
    assert pg.locator("html").get_attribute("data-menu") == "recolhido"
    m = pg.evaluate(CORTE)
    ctx.close()
    assert m == {"lateral": False, "fora": []}, m
