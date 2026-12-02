"""Contrato único de parâmetros da busca geral (`academico` e `buscar-literatura`)."""

from dataclasses import dataclass
import re
from typing import Mapping

M_LIMITE_ACADEMICO = "--limite não vale para a busca acadêmica: limite a busca com --termos e --paginas."
_LIMITE_MAX = 9223372036854775807
_RE_RUN_ID = re.compile(r"[0-9]{8}_[0-9]{6}_[0-9a-f]{6}")
_COMANDOS = ("academico", "buscar-literatura")
_CAMPOS_POR_COMANDO = {
    "academico": ("banco", "termos", "paginas", "idioma_resultados", "retomar"),
    "buscar-literatura": ("banco", "conjunto", "limite", "retomar"),
}
_TODOS_CAMPOS = ("banco", "termos", "paginas", "idioma_resultados", "conjunto", "limite", "retomar")


class ErroParametrosColeta(ValueError):
    """Erro de validação dos parâmetros da busca geral com lista ordenada de mensagens."""

    def __init__(self, erros: tuple[str, ...]) -> None:
        self.erros = tuple(erros)
        super().__init__("\n".join(self.erros))


@dataclass(frozen=True)
class OpcoesBuscaGeral:
    """Opções válidas da busca geral fornecidas pela configuração."""

    bancos: tuple[str, ...]
    termos_por_banco: Mapping[str, tuple[str, ...]]
    conjuntos: tuple[str, ...]
    max_paginas: int
    idiomas: tuple[str, ...]


def _mostrar_valor(v) -> str:
    try:
        return repr(v)
    except (ValueError, RecursionError):
        return "<valor ilegível>"


def _int_no_intervalo(v, minimo: int, maximo: int) -> bool:
    return not isinstance(v, bool) and isinstance(v, int) and minimo <= v <= maximo


def _texto_em(v, permitidos: tuple[str, ...]) -> bool:
    return isinstance(v, str) and v in permitidos


def _repetidos_em_ordem(itens: list[str]) -> list[str]:
    contagem: dict[str, int] = {}
    for x in itens:
        contagem[x] = contagem.get(x, 0) + 1
    return [x for x, c in contagem.items() if c > 1]


def comando_equivalente(cmd, valores, opcoes: OpcoesBuscaGeral) -> list[str]:
    """Valida `valores` para `cmd` segundo `opcoes` e devolve a lista de argumentos da CLI."""
    if not isinstance(cmd, str) or cmd not in _COMANDOS:
        raise ErroParametrosColeta((f"comando desconhecido: {_mostrar_valor(cmd)}",))
    if not isinstance(valores, dict):
        raise ErroParametrosColeta(("os parâmetros precisam ser um dicionário",))

    campos_cmd = _CAMPOS_POR_COMANDO[cmd]
    erros: list[str] = []

    for k in valores:
        if isinstance(k, str) and k in campos_cmd:
            continue
        if isinstance(k, str) and k in _TODOS_CAMPOS:
            if k == "limite" and cmd == "academico":
                erros.append(M_LIMITE_ACADEMICO)
            else:
                erros.append(f"--{k.replace('_', '-')} não vale para {cmd}")
        else:
            erros.append(f"parâmetro desconhecido: {_mostrar_valor(k)}")

    banco = valores.get("banco")
    banco_valido = False
    if banco is None:
        erros.append("--banco é obrigatório")
    elif not _texto_em(banco, opcoes.bancos):
        erros.append(f"--banco inválido: {_mostrar_valor(banco)}; use um de: {', '.join(opcoes.bancos)}")
    else:
        banco_valido = True

    if cmd == "academico":
        termos = valores.get("termos")
        if termos is not None:
            if not isinstance(termos, list):
                erros.append("--termos precisa ser uma lista de ids")
            elif not termos:
                erros.append("--termos vazio: escolha ao menos um termo")
            else:
                permitidos = opcoes.termos_por_banco[banco] if banco_valido else None
                textos_t: list[str] = []
                for t in termos:
                    if not isinstance(t, str):
                        erros.append(f"--termos: id inválido: {_mostrar_valor(t)}")
                    else:
                        if permitidos is not None and t not in permitidos:
                            erros.append(f"--termos: {_mostrar_valor(t)} não é termo do banco {banco}")
                        textos_t.append(t)
                for t in _repetidos_em_ordem(textos_t):
                    erros.append(f"--termos: {_mostrar_valor(t)} repetido")

        paginas = valores.get("paginas")
        if paginas is not None and not _int_no_intervalo(paginas, 1, opcoes.max_paginas):
            erros.append(f"--paginas precisa ser um inteiro de 1 a {opcoes.max_paginas}")

        idioma = valores.get("idioma_resultados")
        if idioma is not None and not _texto_em(idioma, opcoes.idiomas):
            lista = ", ".join(opcoes.idiomas) if opcoes.idiomas else "(nenhum)"
            erros.append(f"--idioma-resultados inválido: {_mostrar_valor(idioma)}; use um de: {lista}")
    else:
        conjunto = valores.get("conjunto")
        if conjunto is None:
            erros.append("--conjunto é obrigatório")
        elif not isinstance(conjunto, list):
            erros.append("--conjunto precisa ser uma lista")
        elif not conjunto:
            erros.append("--conjunto vazio: escolha ao menos um conjunto")
        else:
            textos_c: list[str] = []
            for c in conjunto:
                if not _texto_em(c, opcoes.conjuntos):
                    erros.append(
                        f"--conjunto: {_mostrar_valor(c)} não é um conjunto; use um de: {', '.join(opcoes.conjuntos)}"
                    )
                if isinstance(c, str):
                    textos_c.append(c)
            for c in _repetidos_em_ordem(textos_c):
                erros.append(f"--conjunto: {_mostrar_valor(c)} repetido")

        limite = valores.get("limite")
        if limite is not None and not _int_no_intervalo(limite, 1, _LIMITE_MAX):
            erros.append(f"--limite precisa ser um inteiro de 1 a {_LIMITE_MAX}")

    retomar = valores.get("retomar")
    if retomar is not None:
        if not isinstance(retomar, str) or _RE_RUN_ID.fullmatch(retomar) is None:
            erros.append(f"--retomar inválido: {_mostrar_valor(retomar)}")

    if erros:
        raise ErroParametrosColeta(tuple(erros))

    args = [cmd, "--banco", banco]
    if cmd == "academico":
        if valores.get("termos") is not None:
            args.extend(["--termos", *valores["termos"]])
        if valores.get("paginas") is not None:
            args.extend(["--paginas", str(valores["paginas"])])
        if valores.get("idioma_resultados") is not None:
            args.extend(["--idioma-resultados", valores["idioma_resultados"]])
    else:
        args.extend(["--conjunto", *valores["conjunto"]])
        if valores.get("limite") is not None:
            args.extend(["--limite", str(valores["limite"])])
    if valores.get("retomar") is not None:
        args.extend(["--retomar", valores["retomar"]])
    return args
