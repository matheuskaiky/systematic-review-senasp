"""Tela de entrada com um cartao unico: a marca acima, o cartao centralizado (no maximo 28 rem) sobre o fundo, sem painel lateral,
sem imagem de fundo e sem ladrilho no titulo; as duas notas de metodo abaixo do botao, em legenda; no celular o primeiro campo
comeca em ate 300 px e o botao Entrar aparece sem rolar."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_autenticacao import _criar, painel  # noqa: E402,F401
from test_painel import demo  # noqa: E402,F401
from test_tela_entrada import navegador_entrada  # noqa: E402,F401

NOTAS = ("Resultados produzidos por modelos de inteligência artificial não são considerados resultados validados da pesquisa sem "
         "confirmação humana.", "Cada decisão guarda o nome de quem decidiu, para a pesquisa poder ser auditada.")


def _abrir(navegador_entrada, largura, altura, toque=False):  # noqa: F811
    chromium, base = navegador_entrada
    ctx = chromium.new_context(viewport={"width": largura, "height": altura}, has_touch=toque, is_mobile=toque)
    pg = ctx.new_page()
    pg.goto(base + "/entrar")
    pg.wait_for_function("document.documentElement.classList.contains('icones-ok')")
    return ctx, pg


def test_um_cartao_centralizado_sem_imagem_de_fundo_e_sem_ladrilho(navegador_entrada):  # noqa: F811
    ctx, pg = _abrir(navegador_entrada, 1440, 900)
    m = pg.evaluate("""() => {
      const c = [...document.querySelectorAll('.entrada-cartao')].filter(e => e.offsetParent);
      const r = c.length ? c[0].getBoundingClientRect() : null;
      // o contorno luminoso (D197) dos campos de texto e do botão principal é desenhado com degradês: não é imagem de fundo
      const aro = ':where(select, textarea, input:not([type]), input[type="text"], input[type="search"], input[type="number"], ' +
        'input[type="date"], input[type="email"], input[type="password"], input[type="url"]):not(:disabled), ' +
        '.botao:not(:disabled):not(.secundario):not(.perigo):not(.ghost):not(.ok)';
      const fundo = [...document.querySelectorAll('.layout-entrada, .layout-entrada *')]
        .filter(e => getComputedStyle(e).backgroundImage !== 'none' && !e.matches(aro)).map(e => e.className || e.tagName);
      const aros = [...document.querySelectorAll('.layout-entrada *')].filter(e => e.matches(aro)).length;
      const antes = getComputedStyle(document.querySelector('h1'), '::before').content;
      return { cartoes: c.length, largura: r && r.width, centro: r && Math.abs((r.left + r.right) / 2 - window.innerWidth / 2),
               fundo, aros, ladrilho: !['none', 'normal'].includes(antes), cabe: document.documentElement.scrollHeight <= window.innerHeight }; }""")
    ctx.close()
    assert m["cartoes"] == 1 and m["largura"] <= 448.5 and m["centro"] <= 2, m
    assert m["fundo"] == [] and m["ladrilho"] is False and m["cabe"] is True, m
    assert m["aros"] == 3, m                                  # login, senha e Entrar: só eles ficam fora da regra do fundo


def test_notas_de_metodo_abaixo_do_botao_em_legenda(navegador_entrada):  # noqa: F811
    ctx, pg = _abrir(navegador_entrada, 1440, 900)
    m = pg.evaluate("""() => {
      const b = document.querySelector('.entrada-cartao button[type=submit]').getBoundingClientRect();
      const fs = parseFloat(getComputedStyle(document.documentElement).fontSize);
      return [...document.querySelectorAll('.entrada-cartao p.entrada-nota')].map(p => { const s = getComputedStyle(p), r = p.getBoundingClientRect();
        return { texto: p.textContent.trim(), abaixo: r.top >= b.bottom, corpo: parseFloat(s.fontSize) / fs, borda: s.borderTopWidth,
                 fundo: s.backgroundColor }; }); }""")
    ctx.close()
    assert [n["texto"] for n in m] == list(NOTAS)
    for n in m:
        assert n["abaixo"] and abs(n["corpo"] - 0.8125) < 0.01 and n["borda"] == "0px" and n["fundo"] in ("rgba(0, 0, 0, 0)", "transparent"), n


def test_celular_formulario_no_alto_e_botao_visivel(navegador_entrada, painel):  # noqa: F811
    """O estado de todo dia: ja existe um administrador, entao o aviso de instalacao ("Nenhum administrador cadastrado") nao
    aparece acima do formulario."""
    _criar(painel, "chefe", "Administrador")
    ctx, pg = _abrir(navegador_entrada, 390, 844, toque=True)
    assert pg.locator(".entrada-cartao .aviso").count() == 0
    m = pg.evaluate("""() => ({ campo: document.querySelector('#login').getBoundingClientRect().top,
      botao: document.querySelector('.entrada-cartao button[type=submit]').getBoundingClientRect().bottom,
      cabe: document.documentElement.scrollWidth <= window.innerWidth,
      notas: [...document.querySelectorAll('p.entrada-nota')].every(p => { const r = p.getBoundingClientRect();
        return getComputedStyle(p).display !== 'none' && r.left >= 0 && r.right <= window.innerWidth; }) })""")
    ctx.close()
    assert m["campo"] <= 300 and m["botao"] <= 844 and m["cabe"] and m["notas"], m
