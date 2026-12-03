"""Classificação do escopo de cada execução registrada a partir do comando."""

ESCOPOS_EXECUCAO = {
    "geral": "Busca geral",
    "estadual": "Busca estadual",
    "triagem": "Triagem de escopo",
    "outro": "Outros comandos",
}

_SUFIXO_SIMULADO = " [simulado]"

_ESCOPO_POR_COMANDO = {
    "academico": "geral",
    "buscar-literatura": "geral",
    "busca-web": "estadual",
    "baixar": "estadual",
    "classificar": "estadual",
    "pipeline-uf": "estadual",
    "triar-escopo": "triagem",
}


def escopo_do_comando(comando) -> str:
    """Retorna o escopo (`geral`, `estadual`, `triagem` ou `outro`) do comando informado."""
    if not isinstance(comando, str):
        return "outro"
    cmd = comando.removesuffix(_SUFIXO_SIMULADO)
    return _ESCOPO_POR_COMANDO.get(cmd, "outro")
