"""Textos das legendas flutuantes do painel (os códigos que não se explicam sozinhos)."""
from markupsafe import Markup, escape


def codigos(valor) -> list[str]:
    """Os códigos de um campo: texto separado por vírgula, ou uma lista de textos; o resto não tem códigos."""
    if isinstance(valor, str):
        partes = valor.split(",")
    elif isinstance(valor, (list, tuple)):
        partes = [x for x in valor if isinstance(x, str)]
    else:
        return []
    return [p.strip() for p in partes if p.strip()]


def linhas_conjunto(codigo, conjunto_da_consulta, consultas) -> list[str]:
    """Uma linha por consulta do conjunto (na ordem do mapa): 'id · texto', ou só o id quando a consulta não tem texto."""
    if not (isinstance(codigo, str) and codigo):
        return []
    linhas = []
    for tid, conjunto in conjunto_da_consulta.items():
        if conjunto == codigo:
            texto = consultas.get(tid) or ""
            linhas.append(f"{tid} · {texto}" if texto else tid)
    return linhas


def html_dica(rotulo, linhas, titulo=None) -> Markup:
    """A marcação de uma legenda flutuante: o rótulo e, quando há linhas, o balão com o título e as linhas (tudo escapado)."""
    if not linhas:
        return escape(rotulo)
    titulo_html = f'<strong class="dica-titulo">{escape(titulo)}</strong>' if titulo else ""
    linhas_html = "".join(f'<span class="dica-linha">{escape(linha)}</span>' for linha in linhas)
    return Markup(f'<span class="dica" tabindex="0"><span class="dica-rotulo">{escape(rotulo)}</span>'
                  f'<span class="dica-balao" role="tooltip">{titulo_html}{linhas_html}</span></span>')


def codigos_combinacao(rotulo) -> list[str]:
    """Os conjuntos de um rótulo de combinação: 'Só A' vale [A]; 'A + C' vale [A, C]; o resto não vale nenhum."""
    if not isinstance(rotulo, str):
        return []
    r = rotulo.strip()
    if r.startswith("Só "):
        codigo = r[3:].strip()
        return [codigo] if codigo else []
    if " + " in r:
        return [parte.strip() for parte in r.split(" + ") if parte.strip()]
    return []


def titulo_combinacao(rotulo) -> str | None:
    """O título do balão de uma combinação, ou None quando o rótulo não é uma combinação."""
    codigos = codigos_combinacao(rotulo)
    if not codigos:
        return None
    if len(codigos) == 1:
        return f"Achada só pelo conjunto {codigos[0]}"
    return "Achada pelos conjuntos " + ", ".join(codigos[:-1]) + " e " + codigos[-1]


def linhas_combinacao(rotulo, conjunto_da_consulta, consultas) -> list[str]:
    """As consultas de cada conjunto da combinação, na ordem em que o rótulo as nomeia."""
    return [linha for codigo in codigos_combinacao(rotulo) for linha in linhas_conjunto(codigo, conjunto_da_consulta, consultas)]


def linhas_eixo(nome, eixos) -> list[str]:
    """A pergunta orientadora do eixo, em uma linha; vazia quando o eixo não existe ou não tem texto."""
    if not (isinstance(nome, str) and nome):
        return []
    texto = eixos.get(nome)
    return [texto] if isinstance(texto, str) and texto else []
