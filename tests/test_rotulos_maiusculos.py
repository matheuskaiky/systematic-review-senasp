"""Rótulos que a pessoa lê no painel começam com letra maiúscula: opções de listas, botões, resumos que abrem e fecham,
legendas de grupos de campos, selos e fichas. Identificadores técnicos mostrados como são (nome de etapa, de provedor, de
modelo, código de execução, chave de configuração) ficam como estão, porque são o valor gravado no banco."""
import html as H
import re

import pytest

from test_painel import demo  # noqa: F401
from test_faixa_do_topo import _painel, _links_do_menu, _cliente  # noqa: F401

# Listas cujas opções são valores gravados no banco (etapas, provedores, modelos, execuções, logins e grupos, termos de
# busca, bases, cidades, conjuntos): ficam como estão.
LISTAS_TECNICAS = {"etapa", "provedor", "run", "modelo", "alvo", "termo", "base", "cidade", "conjunto"}
# Resumos do retrato da configuração de uma execução: a chave da configuração e a contagem de itens.
RESUMO_DE_CONFIGURACAO = re.compile(r"[a-z0-9_]+ +\d+ (chaves|itens)")

ELEMENTO = re.compile(
    r'<(option|button|summary|legend)\b([^>]*)>(.*?)</\1>'
    r'|<(span|a|strong|em)\b([^>]*\bclass="[^"]*\b(?:selo|ficha)\b[^"]*"[^>]*)>(.*?)</\4>', re.S)
SELECT = re.compile(r'<select\b[^>]*\bname="([^"]+)"[^>]*>(.*?)</select>', re.S)


def _texto(x):
    x = re.sub(r"<kbd\b[^>]*>.*?</kbd>", " ", x, flags=re.S)        # a tecla do atalho não é o rótulo
    return re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", x))).strip()


def _opcoes_tecnicas(pagina):
    """Textos das opções de listas técnicas, exceto a primeira opção vazia ("Todas", "Todos")."""
    tecnicas = set()
    for nome, corpo in SELECT.findall(pagina):
        if nome in LISTAS_TECNICAS:
            for valor, texto in re.findall(r'<option\b[^>]*\bvalue="([^"]*)"[^>]*>(.*?)</option>', corpo, re.S):
                if valor:
                    tecnicas.add(_texto(texto))
    return tecnicas


def _minusculos(pagina):
    tecnicas = _opcoes_tecnicas(pagina)
    achados = []
    for m in ELEMENTO.finditer(pagina):
        tag = m.group(1) or m.group(4)
        texto = _texto(m.group(3) if m.group(1) else m.group(6))
        if not texto or not texto[0].isalpha() or not texto[0].islower():
            continue
        if tag == "option" and texto in tecnicas:
            continue
        if tag == "summary" and RESUMO_DE_CONFIGURACAO.fullmatch(texto):
            continue
        achados.append((tag, texto[:80]))
    return achados


def _paginas(cli):
    fila, vistos, formas, paginas = _links_do_menu(cli.get("/").text), set(), set(), {}
    while fila:
        href = fila.pop(0)
        forma = re.sub(r"\d+", "N", href.split("?")[0])
        if (href in vistos or forma in formas or "/sair" in href or "exportar" in href or "baixar" in href
                or href.startswith("/bruto")):
            continue
        vistos.add(href)
        formas.add(forma)
        r = cli.get(href)
        if r.status_code != 200 or "text/html" not in r.headers.get("content-type", ""):
            continue
        paginas[href] = r.text
        fila += [h for h in re.findall(r'href="(/[^"#]*)"', r.text) if h not in vistos]
    return paginas


@pytest.mark.parametrize("nome_banco", ["real", "vies"])
def test_rotulos_comecam_com_maiuscula(demo, tmp_path, nome_banco):  # noqa: F811
    app, contas, contas_db = _painel(demo, tmp_path, nome_banco)
    cli = _cliente(app, contas, contas_db, "administrador")
    paginas = _paginas(cli)
    assert len(paginas) >= 15                                       # a varredura alcançou o painel, não só o início
    achados = {(t, x, href) for href, p in paginas.items() for t, x in _minusculos(p)}
    assert sorted(achados) == []


@pytest.mark.parametrize("pagina, esperado", [
    ('<option value="">todas</option>', [("option", "todas")]),
    ('<select name="etapa"><option value="">Todas</option><option value="busca_web">busca_web</option></select>', []),
    ('<select name="uf"><option value="">Todas</option><option value="x">alta</option></select>', [("option", "alta")]),
    ('<select name="provedor"><option value="">todos</option></select>', [("option", "todos")]),
    ('<select name="alvo"><option value="">Todos</option><option value="bia">bia</option></select>', []),
    ('<select name="termo"><option value="">Todos</option><option value="7">policiamento preditivo</option></select>', []),
    ('<button class="botao" type="submit">fora do recorte</button>', [("button", "fora do recorte")]),
    ('<button class="botao" type="submit"><span class="icone"></span> sem IA</button>', [("button", "sem IA")]),
    ('<summary>anthropic   6 chaves</summary>', []),
    ('<summary>mais filtros</summary>', [("summary", "mais filtros")]),
    ('<legend>quem vê</legend>', [("legend", "quem vê")]),
    ('<span class="selo ok">ok</span>', [("span", "ok")]),
    ('<a class="selo robots-proibido" href="/x">proibido</a>', [("a", "proibido")]),
    ('<span class="ficha">decisão: pendente</span>', [("span", "decisão: pendente")]),
    ('<span class="selo">Concluída</span><option>Todas</option><button>2 de 3</button>', []),
    ('<span class="selo">é agora</span>', [("span", "é agora")]),
    ('<span class="apoio">fora</span>', []),
    ('<button class="botao"><kbd>u</kbd> Desfazer</button>', []),
    ('<button class="botao"><kbd>u</kbd> desfazer</button>', [("button", "desfazer")]),
    ('{% if x %}<option value="">{{ rotulo }}</option>{% endif %}', []),
])

def test_regra_da_varredura(pagina, esperado):
    assert _minusculos(pagina) == esperado


def test_textos_fixos_dos_modelos_comecam_com_maiuscula():
    """Os textos escritos direto nos modelos, inclusive os que a varredura não alcança com os dados de demonstração."""
    from pathlib import Path
    achados = []
    for arquivo in sorted(Path("painel/templates").rglob("*.html")):
        fonte = re.sub(r"\{#.*?#\}", "", arquivo.read_text(encoding="utf-8"), flags=re.S)
        achados += [(arquivo.name, t, x) for t, x in _minusculos(fonte)]
    assert achados == []


def test_valores_das_fichas_de_filtro_comecam_com_maiuscula():
    """A ficha de um filtro ativo repete o texto da opção escolhida: os rótulos dados a `f.fichas` seguem a mesma regra."""
    from pathlib import Path
    achados = []
    for arquivo in sorted(Path("painel/templates").rglob("*.html")):
        for linha in arquivo.read_text(encoding="utf-8").splitlines():
            if "f.fichas(" in linha:
                achados += [(arquivo.name, v) for v in re.findall(r'"[^"]*": "([^"]+)"', linha)
                            if v[0].isalpha() and v[0].islower()]
    assert achados == []
