"""Contorno luminoso (D197): os campos de texto e o botão principal ganham um aro em degradê (claro no alto à esquerda e embaixo
à direita, lados mais escuros), com reflexo interno no alto e sombra suave; nada em campo ou botão desativado, nos botões
secundário, de perigo, fantasma e de confirmação."""
import re
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
FONTE = RAIZ / "design" / "src" / "painel" / "32_aro.css"
PUBLICADA = RAIZ / "painel" / "static" / "painel.css"
sys.path.insert(0, str(RAIZ / "design" / "tools"))
import tokens as T  # noqa: E402

TOKENS = {
    "--realce-aro-campo": (
        "linear-gradient(150deg, rgba(255, 255, 255, 1) 0%, rgba(0, 0, 0, .26) 30%, rgba(0, 0, 0, .26) 70%, rgba(0, 0, 0, .10) 85%, "
        "rgba(255, 255, 255, 1) 100%)",
        "linear-gradient(150deg, rgba(255, 255, 255, .7) 0%, rgba(255, 255, 255, .16) 30%, rgba(255, 255, 255, .16) 70%, "
        "rgba(255, 255, 255, .34) 85%, rgba(255, 255, 255, .7) 100%)"),
    "--realce-aro-botao": (                                    # UX-33: o aro do botão azul é azul (claro nos cantos, escuro nos lados)
        "linear-gradient(150deg, rgba(41, 151, 255, 1) 0%, rgba(0, 80, 159, 1) 35%, rgba(0, 80, 159, 1) 70%, "
        "rgba(41, 151, 255, 1) 100%)",
        "linear-gradient(150deg, rgba(110, 185, 255, 1) 0%, rgba(0, 80, 159, 1) 35%, rgba(0, 80, 159, 1) 70%, "
        "rgba(110, 185, 255, 1) 100%)"),
    "--sombra-aro-campo": (
        "inset 0 1px 0 rgba(255, 255, 255, .9), 0 1px 1px rgba(0, 0, 0, .04), 0 6px 14px -10px rgba(0, 0, 0, .35)",
        "inset 0 1px 0 rgba(255, 255, 255, .14), 0 1px 1px rgba(0, 0, 0, .04), 0 6px 14px -10px rgba(0, 0, 0, .35)"),
    "--sombra-aro-botao": (
        "inset 0 1px 0 rgba(255, 255, 255, .35), 0 1px 2px rgba(0, 0, 0, .10), 0 8px 18px -10px rgba(0, 102, 204, .55)",
        "inset 0 1px 0 rgba(255, 255, 255, .35), 0 1px 2px rgba(0, 0, 0, .10), 0 8px 18px -10px rgba(0, 102, 204, .55)"),
}


# ---------------------------------------------------------------- fonte e tokens

@pytest.mark.parametrize("nome", TOKENS)
def test_tokens_dos_dois_temas(nome):
    claro, escuro = TOKENS[nome]
    assert T.SEM_CLARO[nome] == claro and T.SEM_ESCURO[nome] == escuro


def test_aro_do_botao_sem_branco():
    for tema in (T.SEM_CLARO, T.SEM_ESCURO):
        assert "255, 255, 255" not in tema["--realce-aro-botao"]


def test_fonte_propria_sem_important_nem_media():
    css = FONTE.read_text(encoding="utf-8")
    assert "!important" not in css and "@media" not in css


def test_regras_publicadas():
    fonte = re.sub(r"/\*.*?\*/", "", FONTE.read_text(encoding="utf-8"), flags=re.S)
    publicada = re.sub(r"\s+", " ", PUBLICADA.read_text(encoding="utf-8"))
    regras = re.findall(r"[^{}]+\{[^{}]*\}", fonte)
    assert len(regras) == 4
    for regra in regras:
        assert re.sub(r"\s+", " ", regra.strip()) in publicada, regra[:70]


# ---------------------------------------------------------------- no navegador

CORPO = """
<form class="filtros">
  <input id="sem-tipo"><input id="texto" type="text"><input id="busca" type="search"><input id="numero" type="number">
  <input id="data" type="date"><input id="email" type="email"><input id="senha" type="password"><input id="url" type="url">
  <select id="lista"><option>Um</option></select><textarea id="area"></textarea>
  <input id="texto-off" type="text" disabled><select id="lista-off" disabled><option>Um</option></select>
  <input id="marca" type="checkbox"><input id="radio" type="radio"><input id="arquivo" type="file">
</form>
<div class="matriz-filtros"><select id="lista-matriz"><option>Um</option></select></div>
<button id="principal" class="botao">Filtrar</button><a id="principal-link" class="botao" href="#">Abrir</a>
<button id="pequeno" class="botao pequeno">Ver</button><button id="grande" class="botao grande">Começar</button>
<button id="principal-off" class="botao" disabled>Filtrar</button>
<button id="secundario" class="botao secundario">Voltar</button><button id="perigo" class="botao perigo">Excluir</button>
<a id="fantasma" class="botao ghost" href="#">Ajuda</a><button id="confirma" class="botao ok">Confirmar</button>
<div class="vg-bloco"><a id="vg-1" class="botao" href="#">Um</a><a id="vg-2" class="botao" href="#">Dois</a></div>
"""
COM_ARO = ("sem-tipo", "texto", "busca", "numero", "data", "email", "senha", "url", "lista", "area",
           "principal", "principal-link", "pequeno", "grande", "vg-1")
SEM_ARO = ("texto-off", "lista-off", "marca", "radio", "arquivo", "lista-matriz", "principal-off", "secundario", "perigo",
           "fantasma", "confirma", "vg-2")
CAMPOS = COM_ARO[:10]
BOTOES = COM_ARO[10:]
MEDIR = """ids => Object.fromEntries(ids.map(i => { const e = getComputedStyle(document.getElementById(i));
  return [i, {borda: e.borderTopColor, imagem: e.backgroundImage, sombra: e.boxShadow}]; }))"""
TOKEN = "n => getComputedStyle(document.documentElement).getPropertyValue(n).trim()"


def _rgb(pg, token):
    """A cor de um token como o navegador a escreve (rgb ou rgba)."""
    return pg.evaluate("""t => { const d = document.createElement('div'); d.style.color = `var(${t})`; document.body.append(d);
      const c = getComputedStyle(d).color; d.remove(); return c; }""", token)


@pytest.fixture(scope="module")
def navegador():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        nav = p.chromium.launch()
        yield nav
        nav.close()


def _pagina(navegador, tema):
    pg = navegador.new_page(viewport={"width": 1280, "height": 900})
    pg.emulate_media(color_scheme="dark" if tema == "dark" else "light")
    css = PUBLICADA.read_text(encoding="utf-8")
    pg.set_content(f'<!doctype html><html data-theme="{tema}"><head><style>{css}</style></head><body>{CORPO}</body></html>')
    return pg


@pytest.mark.parametrize("tema", ["light", "dark"])
def test_aro_nos_campos_e_no_botao_principal(navegador, tema):
    pg = _pagina(navegador, tema)
    m = pg.evaluate(MEDIR, list(COM_ARO + SEM_ARO))
    for i in COM_ARO:
        assert m[i]["borda"] == "rgba(0, 0, 0, 0)", (i, m[i])
        assert m[i]["imagem"].count("linear-gradient(") == 2, (i, m[i])
        assert m[i]["sombra"].startswith("rgba(255, 255, 255") and "inset" in m[i]["sombra"], (i, m[i])
    for i in SEM_ARO:
        assert "linear-gradient" not in m[i]["imagem"], (i, m[i])
        assert m[i]["borda"] != "rgba(0, 0, 0, 0)" or i in ("fantasma",), (i, m[i])
    pg.close()


def test_o_aro_muda_com_o_tema(navegador):
    medidas = {}
    for tema in ("light", "dark"):
        pg = _pagina(navegador, tema)
        medidas[tema] = pg.evaluate(MEDIR, ["texto", "principal"])
        pg.close()
    for i in ("texto", "principal"):
        assert medidas["light"][i]["imagem"] != medidas["dark"][i]["imagem"], i
    assert medidas["light"]["texto"]["sombra"] != medidas["dark"]["texto"]["sombra"]


@pytest.mark.parametrize("tema", ["light", "dark"])
def test_preenchimento_do_botao_segue_o_estado(navegador, tema):
    pg = _pagina(navegador, tema)
    repouso, hover, ativo = (_rgb(pg, t) for t in ("--acento-solido", "--acento-solido-hover", "--acento-solido-ativo"))
    assert len({repouso, hover, ativo}) == 3
    m = pg.evaluate(MEDIR, ["principal"])["principal"]
    assert m["imagem"].startswith(f"linear-gradient({repouso}, {repouso})"), m
    pg.hover("#principal")
    pg.wait_for_timeout(600)
    m = pg.evaluate(MEDIR, ["principal"])["principal"]
    assert m["imagem"].startswith(f"linear-gradient({hover}, {hover})") and m["borda"] == "rgba(0, 0, 0, 0)", m
    pg.mouse.down()
    pg.wait_for_timeout(600)
    m = pg.evaluate(MEDIR, ["principal"])["principal"]
    assert m["imagem"].startswith(f"linear-gradient({ativo}, {ativo})") and m["borda"] == "rgba(0, 0, 0, 0)", m
    pg.mouse.up()
    pg.close()


@pytest.mark.parametrize("tema", ["light", "dark"])
def test_campo_preenchido_com_o_fundo_e_borda_de_destaque_no_hover(navegador, tema):
    pg = _pagina(navegador, tema)
    fundo, acento = _rgb(pg, "--fundo"), _rgb(pg, "--acento")
    for i in CAMPOS:
        m = pg.evaluate(MEDIR, [i])[i]
        assert m["imagem"].startswith(f"linear-gradient({fundo}, {fundo})"), (i, m)
    pg.hover("#texto")
    pg.wait_for_timeout(600)                                  # fim da transição da borda
    assert pg.evaluate(MEDIR, ["texto"])["texto"]["borda"] == acento
    pg.close()
