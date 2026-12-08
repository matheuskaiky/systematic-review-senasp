"""Graficos em SVG gerados no servidor: funcoes puras que devolvem texto. Cores e fontes vem do CSS (classes)."""
import hashlib
import textwrap
from html import escape

from painel import formatacao as fmt, graficos_analises, mapa_ufs
from painel.graficos_analises import _cortar


def _uid(*partes):
    """Sufixo curto e estavel para os ids de <title>/<desc>: dois graficos do mesmo tipo na mesma pagina nao repetem id."""
    return hashlib.sha1(repr(partes).encode("utf-8")).hexdigest()[:8]


def barras_horizontais(itens, titulo, descricao, formatar=str, margem_esq=175, max_rotulo=None, hrefs=None):
    """itens = [(rotulo, valor)]. Barra proporcional ao maior valor; o texto acompanha cada barra. `margem_esq`: espaco dos
    rotulos (aumente para rotulos longos, que de outro modo saem cortados a esquerda); `max_rotulo`: rotulo mais longo que
    isso aparece cortado com reticencias (o inteiro fica na dica da barra)."""
    if not itens:
        return ""
    maximo = max((v or 0) for _, v in itens) or 1
    altura_linha, largura = 30, 620
    h = altura_linha * len(itens) + 8
    u = _uid("barras", titulo, descricao, itens)
    linhas = []
    for i, (rot, valor) in enumerate(itens):
        y = 4 + i * altura_linha
        w = max((valor or 0) / maximo * (largura - margem_esq - 70), 2 if valor else 0)
        visivel = _cortar(rot, max_rotulo) if max_rotulo else str(rot)
        grupo = (f'<text class="gr-rotulo" x="{margem_esq - 10}" y="{y + 19}" text-anchor="end">{escape(visivel)}</text>'
                 f'<rect class="gr-barra" x="{margem_esq}" y="{y + 3}" width="{w:.1f}" height="21" rx="3">'
                 f'<title>{escape(str(rot))}: {escape(formatar(valor))}</title></rect>'
                 f'<text class="gr-valor" x="{margem_esq + w + 8:.1f}" y="{y + 19}">{escape(formatar(valor))}</text>')
        href = hrefs[i] if hrefs and i < len(hrefs) else None
        if href is not None:
            grupo = graficos_analises._link(href, f"{rot}: {formatar(valor)}", f"<g>{grupo}</g>")
        linhas.append(grupo)
    corpo = "".join(linhas)
    papel = graficos_analises._papel_svg(corpo)
    return (f'<svg class="grafico" viewBox="0 0 {largura} {h}" role="{papel}" aria-labelledby="gt-{u} gd-{u}">'
            f'<title id="gt-{u}">{escape(titulo)}</title><desc id="gd-{u}">{escape(descricao)}</desc>{corpo}</svg>')


def mapa_do_brasil(estados, titulo, descricao):
    """estados = {uf: (classe_css, texto_do_tooltip)}. O contorno de cada UF vem de `mapa_ufs.CAMINHOS` (cada UF e um link para
    /estados/{uf}). O credito do mapa (`mapa_ufs.CREDITO`) deve aparecer junto, na pagina que o mostra."""
    u = _uid("mapa", titulo, descricao, sorted(estados.items()))
    blocos = []
    for uf, caminho in mapa_ufs.CAMINHOS.items():
        classe, dica = estados.get(uf, ("sem-dados", "sem dados"))
        x, y, fonte, ancora, guia = mapa_ufs.ROTULOS[uf]
        linha = (f'<line class="bloco-guia" x1="{guia[0]}" y1="{guia[1]}" x2="{x - 2}" y2="{y}"/>' if guia else "")
        blocos.append(f'<a href="/estados/{uf}"><g class="bloco {escape(classe)}"><path d="{caminho}"/>{linha}'
                      f'<text x="{x}" y="{y}" text-anchor="{ancora}" dominant-baseline="central" font-size="{fonte}">{uf}</text>'
                      f'<title>{uf}: {escape(dica)}</title></g></a>')
    corpo = "".join(blocos)
    papel = graficos_analises._papel_svg(corpo)
    return (f'<svg class="mapa" viewBox="{mapa_ufs.VIEWBOX}" role="{papel}" aria-labelledby="mt-{u} md-{u}">'
            f'<title id="mt-{u}">{escape(titulo)}</title><desc id="md-{u}">{escape(descricao)}</desc>{corpo}</svg>')


def barra_empilhada(segmentos, total, descricao):
    """segmentos = [(valor, classe_css, rotulo)]. Uma barra horizontal; o que falta para `total` fica como fundo."""
    u = _uid("barra", descricao, segmentos, total)
    dados = "; ".join(f"{rotulo}: {valor}" for valor, _, rotulo in segmentos) or "sem valores"
    partes = [f'<svg class="barra-empilhada" viewBox="0 0 1000 20" preserveAspectRatio="none" role="img" aria-labelledby="bt-{u} bd-{u}">'
              f'<title id="bt-{u}">{escape(descricao)}</title><desc id="bd-{u}">{escape(dados)} (total: {total})</desc>'
              f'<rect class="be-fundo" x="0" y="0" width="1000" height="20" rx="6"/>']
    x = 0.0
    for valor, classe, rotulo in segmentos:
        w = (valor / total * 1000) if total else 0
        if w > 0:
            partes.append(f'<rect class="{escape(classe)}" x="{x:.1f}" y="0" width="{w:.1f}" height="20"><title>{escape(rotulo)}: {valor}</title></rect>')
            x += w
    partes.append("</svg>")
    return "".join(partes)


def colunas(itens, titulo, descricao, rotulo_x="", rotulo_y=""):
    """itens = [(rotulo, valor)]: colunas verticais com o valor em cima de cada uma."""
    if not itens:
        return ""
    maximo = max((v or 0) for _, v in itens) or 1
    largura_col, folga, altura, margem_base, margem_topo, margem_esq = 46, 14, 180, 40, 22, 44
    larg = margem_esq + len(itens) * (largura_col + folga) + 10
    h = altura + margem_base + margem_topo
    u = _uid("colunas", titulo, descricao, itens, rotulo_x, rotulo_y)
    partes = [f'<svg class="grafico" viewBox="0 0 {larg} {h}" role="img" aria-labelledby="ct-{u} cd-{u}"><title id="ct-{u}">{escape(titulo)}</title>'
              f'<desc id="cd-{u}">{escape(descricao)}</desc>',
              f'<text class="gr-eixo" x="12" y="{margem_topo + altura / 2}" transform="rotate(-90 12 {margem_topo + altura / 2})" text-anchor="middle">{escape(rotulo_y)}</text>']
    for i, (rot, valor) in enumerate(itens):
        x = margem_esq + i * (largura_col + folga)
        alt = (valor or 0) / maximo * altura
        y = margem_topo + altura - alt
        partes.append(f'<rect class="gr-barra" x="{x}" y="{y:.1f}" width="{largura_col}" height="{alt:.1f}" rx="3"><title>{escape(str(rot))}: {valor}</title></rect>'
                      f'<text class="gr-valor" x="{x + largura_col / 2}" y="{y - 5:.1f}" text-anchor="middle">{valor}</text>'
                      f'<text class="gr-rotulo" x="{x + largura_col / 2}" y="{margem_topo + altura + 18}" text-anchor="middle">{escape(str(rot))}</text>')
    partes.append(f'<text class="gr-eixo" x="{larg / 2}" y="{h - 4}" text-anchor="middle">{escape(rotulo_x)}</text></svg>')
    return "".join(partes)


def _texto_da_dica(dicas, codigo) -> str:
    """Texto do código para o título da célula: só um texto não vazio depois do strip conta."""
    if not isinstance(dicas, dict):
        return ""
    texto = dicas.get(codigo)
    return texto.strip() if isinstance(texto, str) else ""


def mapa_de_calor(rotulos, valores, titulo, descricao, dicas=None):
    """Matriz simetrica de contagens. `valores` = {(a, b): n} com a != b; a diagonal usa {(a, a): n}. Cinco niveis de cor por classe."""
    if not rotulos:
        return ""
    lado, margem = 17, 34
    maximo = max([v for (a, b), v in valores.items() if a != b] or [1]) or 1
    n = len(rotulos)
    tam = margem + n * lado + 4
    u = _uid("calor", titulo, descricao, rotulos, sorted(valores.items()))
    partes = [f'<svg class="calor" viewBox="0 0 {tam} {tam}" role="img" aria-labelledby="ht-{u} hd-{u}"><title id="ht-{u}">{escape(titulo)}</title><desc id="hd-{u}">{escape(descricao)}</desc>']
    for i, r in enumerate(rotulos):
        partes.append(f'<text class="gr-calor-rot" x="{margem - 4}" y="{margem + i * lado + 12}" text-anchor="end">{escape(r)}</text>'
                      f'<text class="gr-calor-rot" x="{margem + i * lado + lado / 2}" y="{margem - 6}" text-anchor="start" '
                      f'transform="rotate(-90 {margem + i * lado + lado / 2} {margem - 6})">{escape(r)}</text>')
    for i, a in enumerate(rotulos):
        for j, b in enumerate(rotulos):
            v = valores.get((a, b), valores.get((b, a), 0))
            if i == j:
                classe = "calor-diag"
            else:
                nivel = 0 if v == 0 else min(1 + int(4 * (v - 1) / max(maximo - 1, 1)), 4) if maximo > 1 else 4
                classe = f"calor-{nivel}"
            plural = "artigo" if v == 1 else "artigos"
            texto_a, texto_b = _texto_da_dica(dicas, a), _texto_da_dica(dicas, b)
            if i == j:
                dica = f"{a}: {v} {plural}" + (f" ({texto_a})" if texto_a else "")
            elif texto_a and texto_b:
                dica = f"{a} × {b}: {v} {plural} em comum ({texto_a} × {texto_b})"
            else:
                dica = f"{a} × {b}: {v}"
            partes.append(f'<rect class="{classe}" x="{margem + j * lado}" y="{margem + i * lado}" width="{lado - 1}" height="{lado - 1}"><title>{escape(dica)}</title></rect>')
    partes.append("</svg>")
    return "".join(partes)


def fluxo_prisma(fases, legenda) -> str:
    """Gera um arquivo SVG autônomo do fluxo PRISMA em uma coluna vertical."""
    largura, x_pad, x_texto, w_caixa = 760, 24, 40, 712
    estilo = (
        "<style>"
        "svg { font-family: system-ui, sans-serif; background: #ffffff; }"
        ".titulo, .fase-titulo, .caixa-valor, .caixa-rotulo, .caixa-nota, .legenda { fill: #111111; }"
        ".titulo { font-size: 20px; font-weight: 700; }"
        ".fase-titulo { font-size: 15px; font-weight: 600; }"
        ".caixa rect { fill: #ffffff; stroke: #6e6e73; stroke-width: 1; }"
        ".caixa-valor { font-size: 18px; font-weight: 700; }"
        ".caixa-rotulo { font-size: 13px; }"
        ".caixa-nota { font-size: 11px; }"
        ".legenda { font-size: 11px; }"
        ".seta { stroke: #6e6e73; stroke-width: 1.5; fill: none; }"
        "</style>"
    )
    partes = [
        '<title>Fluxo PRISMA</title>',
        '<desc>Fluxo PRISMA: as etapas de identificação, triagem, elegibilidade e inclusão, com o número de cada caixa.</desc>',
        estilo,
        f'<text class="titulo" x="{x_pad}" y="38">Fluxo PRISMA</text>',
    ]
    y = 68
    for idx_fase, fase in enumerate(fases):
        fase_id = escape(str(fase.get("id") or ""), quote=True)
        partes.append(f'<text class="fase-titulo" x="{x_pad}" y="{y}">{escape(str(fase.get("titulo") or ""))}</text>')
        y += 14
        for c in fase.get("caixas") or []:
            rotulo = str(c.get("rotulo") or "")
            valor = str(c.get("valor") or "")
            nota = str(c.get("nota") or "")
            rot_linhas = textwrap.wrap(rotulo, 70) or [""]
            nota_linhas = textwrap.wrap(nota, 90) if nota else []
            altura = 16 + 22 + len(rot_linhas) * 18 + (len(nota_linhas) * 15 + 4 if nota_linhas else 0) + 10
            partes.append(
                f'<g class="caixa" data-fase="{fase_id}" data-rotulo="{escape(rotulo, quote=True)}" data-valor="{escape(valor, quote=True)}">'
                f'<rect x="{x_pad}" y="{y}" width="{w_caixa}" height="{altura}" rx="6"/>'
                f'<text class="caixa-valor" x="{x_texto}" y="{y + 24}">{escape(valor)}</text>'
            )
            yr = y + 44
            tspans_rot = " ".join(
                f'<tspan x="{x_texto}" dy="{0 if i == 0 else 18}">{escape(ln)}</tspan>'
                for i, ln in enumerate(rot_linhas)
            )
            partes.append(f'<text class="caixa-rotulo" x="{x_texto}" y="{yr}">{tspans_rot}</text>')
            if nota_linhas:
                yn = yr + len(rot_linhas) * 18 + 2
                tspans_nota = " ".join(
                    f'<tspan x="{x_texto}" dy="{0 if i == 0 else 15}">{escape(ln)}</tspan>'
                    for i, ln in enumerate(nota_linhas)
                )
                partes.append(f'<text class="caixa-nota" x="{x_texto}" y="{yn}">{tspans_nota}</text>')
            partes.append("</g>")
            y += altura + 8
        if idx_fase < len(fases) - 1:
            y_ini, y_fim = y + 2, y + 22
            partes.append(f'<path class="seta" d="M 380 {y_ini} L 380 {y_fim} M 375 {y_fim - 6} L 380 {y_fim} L 385 {y_fim - 6}"/>')
            y += 38
        else:
            y += 14
    partes.append(f'<text class="legenda" x="{x_pad}" y="{y}">{escape(str(legenda))}</text>')
    altura_total = y + 24
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {largura} {altura_total}">{"".join(partes)}</svg>'


def estados_do_mapa(linhas) -> dict:
    """A cor e o texto de cada estado no mapa: achado confirmado, só classificado ou nenhum achado. A página Estados e a
    página resumida de cada execução usam esta mesma regra."""
    blocos = {}
    for l in linhas:
        if l["n_confirmados"]:
            blocos[l["uf"]] = ("confirmado", f"{l['n_confirmados']} {fmt.pl(l['n_confirmados'], 'achado confirmado', 'achados confirmados')}")
        elif l["n_achados"]:
            blocos[l["uf"]] = ("classificado", f"{l['n_achados']} {fmt.pl(l['n_achados'], 'achado', 'achados')}, nenhum confirmado ainda")
        else:
            blocos[l["uf"]] = ("sem-achados", "nenhum achado")
    return blocos
