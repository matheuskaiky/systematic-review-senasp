"""Barra de contexto: nos bancos real e vies a faixa do topo e neutra (fundo da superficie, texto comum, borda inferior) com um ponto de
cor de 8 px que identifica o banco (azul do acento no real, verde no vies); simulado e demonstracao mantem a faixa de cor cheia. A barra
tem 44 px, fica presa no topo ao rolar e nao leva comando de terminal: a dica do banco vies mora na pagina de execucoes, para quem ve os
detalhes tecnicos. Na impressao a barra nao aparece."""
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_faixa_do_topo import QUEM, _cliente, _faixa, _painel  # noqa: E402
from test_alvos_minimos import navegador  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATES = RAIZ / "painel" / "templates"
DICA = '<p class="explica">Neste banco, os comandos do terminal levam <code>--banco vies</code>.</p>'
PONTO = '<span class="banner-ponto" aria-hidden="true"></span><strong>'


def css():
    return (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")


def regra(texto, seletor):
    m = re.search(r"(?:^|\n|\})\s*" + re.escape(seletor) + r" \{([^}]*)\}", texto)
    assert m, seletor
    return " ".join(m.group(1).split())


# ---------------- marcacao ----------------
@pytest.mark.parametrize("banco, tem_ponto", [("real", True), ("vies", True), ("demo", False), ("simulado", False)])
def test_ponto_de_cor_so_nos_bancos_de_pesquisa(demo, tmp_path, banco, tem_ponto):  # noqa: F811
    app, _, _ = _painel(demo, tmp_path, banco, autenticacao=False)
    faixa = _faixa(TestClient(app).get("/sobre").text)
    assert (PONTO in faixa) is tem_ponto
    assert faixa.count("banner-ponto") == (1 if tem_ponto else 0)


@pytest.mark.parametrize("banco", ["real", "vies", "demo", "simulado"])
def test_nenhum_comando_de_terminal_na_faixa(demo, tmp_path, banco):  # noqa: F811
    app, _, _ = _painel(demo, tmp_path, banco, autenticacao=False)
    for caminho in ("/", "/sobre", "/execucoes"):
        faixa = _faixa(TestClient(app).get(caminho).text)
        assert "comandos" not in faixa and "--banco" not in faixa, (banco, caminho)
    assert "comandos: acrescente" not in (TEMPLATES / "base.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("banco", ["real", "vies"])
@pytest.mark.parametrize("quem", list(QUEM))
def test_dica_do_banco_vies_nas_execucoes_so_para_quem_ve_os_detalhes(demo, tmp_path, banco, quem):  # noqa: F811
    app, contas, contas_db = _painel(demo, tmp_path, banco)
    r = _cliente(app, contas, contas_db, quem).get("/execucoes")
    if r.status_code != 200:            # quem nao abre a pagina nao ve a dica
        assert DICA not in r.text
        return
    assert (DICA in r.text) is (banco == "vies" and QUEM[quem][2])
    if DICA in r.text:
        assert r.text.count(DICA) == 1 and r.text.index("<h1>Execuções</h1>") < r.text.index(DICA)


@pytest.mark.parametrize("banco, esperado", [("vies", True), ("real", False), ("demo", False), ("simulado", False)])
def test_dica_sem_login(demo, tmp_path, banco, esperado):  # noqa: F811
    app, _, _ = _painel(demo, tmp_path, banco, autenticacao=False)
    assert (DICA in TestClient(app).get("/execucoes").text) is esperado


# ---------------- CSS ----------------
def test_faixa_presa_no_topo_com_44_px():
    r = regra(css(), ".banner")
    for decl in ("position: sticky", "top: 0", "min-height: 2.75rem", "padding: 0 var(--esp-5)", "color: var(--bn-texto)"):
        assert decl in r, decl


def test_faixa_neutra_nos_bancos_de_pesquisa():
    r = regra(css(), ".banner-real, .banner-vies")
    for decl in ("--bn-texto: var(--texto)", "--bn-borda: var(--borda-controle)", "--bn-fundo-botao: var(--superficie)",
                 "--bn-fundo-botao-hover: var(--superficie-subtil)", "background: var(--superficie)", "color: var(--texto)",
                 "border-bottom: 1px solid var(--borda)"):
        assert decl in r, decl


def test_faixa_cheia_so_na_simulacao_e_na_demonstracao():
    c = css()
    assert regra(c, ".banner-simulado") == "background: var(--banner-simulado); color: var(--texto-banner);"
    assert regra(c, ".banner-demo") == "background: var(--banner-demo); color: var(--texto-banner);"
    assert not re.search(r"\.banner-(real|vies) \{[^}]*var\(--banner-(real|vies)\)", c)


def test_ponto_de_cor():
    c = css()
    p = regra(c, ".banner-ponto")
    assert "width: 8px" in p and "height: 8px" in p and "border-radius: var(--raio-pilula)" in p and "flex: none" in p
    assert regra(c, ".banner-real .banner-ponto") == "background: var(--acento-solido);"
    assert regra(c, ".banner-vies .banner-ponto") == "background: var(--ok);"


def test_botoes_e_conta_da_faixa_seguem_a_cor_da_faixa():
    c = css()
    for sel in (".menu-alternar", ".tema-alternar"):
        r = regra(c, sel)
        assert "border: 1px solid var(--bn-borda)" in r and "background: var(--bn-fundo-botao)" in r and "color: var(--bn-texto)" in r
        assert "rgba(" not in r
        assert regra(c, sel + ":hover") == "background: var(--bn-fundo-botao-hover);"
    fora_da_regra_base = c.replace(c[c.index(".banner { "):c.index("}", c.index(".banner { "))], "")
    blocos = re.findall(r"([^{}]*\.(?:banner|menu-alternar|tema-alternar)[^{}]*)\{([^{}]*)\}", fora_da_regra_base.split("@media print")[0])
    assert [s.strip() for s, d in blocos if "rgba(255, 255, 255" in d] == []
    assert [s.strip() for s, d in blocos if "var(--texto-banner)" in d and not re.search(r"\.banner-(simulado|demo)\s*$", s.strip())] == []


def test_menu_lateral_comeca_abaixo_da_faixa():
    r = regra(css(), ".menu")
    assert "top: 2.75rem" in r and "max-height: calc(100vh - 2.75rem)" in r
    assert "scroll-padding-top: 3.75rem" in regra(css(), "html")


# ---------------- navegador ----------------
MEDIR = """() => {
  const b = document.querySelector('header.banner'); const m = document.querySelector('nav.menu');
  const antes = b.getBoundingClientRect();
  window.scrollTo(0, 600);
  const depois = b.getBoundingClientRect(); const menu = m ? m.getBoundingClientRect() : null;
  return { altura: antes.height, topo_depois: depois.top, rolou: window.scrollY, menu_topo: menu ? menu.top : null, fundo_faixa: depois.bottom };
}"""


@pytest.mark.parametrize("caminho", ["/", "/achados", "/literatura/artigos"])
def test_faixa_com_44_px_e_presa_ao_rolar(navegador, caminho):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(base + caminho, wait_until="networkidle").status == 200
    m = pg.evaluate(MEDIR)
    ctx.close()
    assert m["altura"] == 44 and m["rolou"] > 0 and m["topo_depois"] == 0
    assert m["menu_topo"] >= m["fundo_faixa"] - 0.5
