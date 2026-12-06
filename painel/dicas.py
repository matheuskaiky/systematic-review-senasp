"""Textos das legendas flutuantes do painel (os códigos que não se explicam sozinhos)."""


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
