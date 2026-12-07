"""Contrato único de parâmetros da busca geral (`academico` e `buscar-literatura`)."""

from dataclasses import dataclass
import re
from typing import Mapping

from dominio import cadastro_termos, execucao_paga
from dominio.erros import ErroCadastroTermos
from dominio.triagem_escopo import ConfigTriagem

M_LIMITE_ACADEMICO = "--limite não vale para a busca acadêmica: limite a busca com --termos e --paginas."
M_ESTRATIFICAR_REFERENCIAS = "--estratificar não vale com --fonte referencias (as referências não têm estratos)."
M_AMOSTRA_OBRIGATORIA = (
    "Informe --amostra, --limite ou --tudo: enquanto não houver protocolo final de busca, "
    "a triagem roda só sobre uma amostra."
)
M_LISTAR_RETOMAR = "--listar não vale com --retomar: a prévia não conhece as chamadas já feitas da execução."
_LIMITE_MAX = 9223372036854775807
_RE_RUN_ID = re.compile(r"[0-9]{8}_[0-9]{6}_[0-9a-f]{6}")
_RE_SEMENTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_COMANDOS = ("academico", "buscar-literatura")
COMANDOS_DISPARAVEIS = (
    "academico",
    "buscar-literatura",
    "busca-web",
    "baixar",
    "classificar",
    "pipeline-uf",
    "triar-escopo",
    "executar-pedido",
)
_CAMPOS_POR_COMANDO = {
    "academico": ("banco", "termos", "consultas_livres", "paginas", "idioma_resultados", "retomar"),
    "buscar-literatura": ("banco", "conjunto", "consultas_livres", "limite", "retomar"),
}
_TODOS_CAMPOS = ("banco", "termos", "paginas", "idioma_resultados", "conjunto", "consultas_livres", "limite", "retomar")
_CAMPOS_TRIAGEM = (
    "fonte",
    "amostra",
    "estratificar",
    "semente",
    "lote",
    "limite",
    "max_custo",
    "refazer",
    "tudo",
    "retomar",
)
_COMANDOS_ESTADUAIS = ("busca-web", "baixar", "classificar", "pipeline-uf")
_CAMPOS_ESTADUAL_POR_COMANDO = {
    "busca-web": ("banco", "ufs", "tecnologias", "perfil", "limite", "retomar"),
    "pipeline-uf": ("banco", "ufs", "tecnologias", "perfil", "limite", "auditoria", "max_custo", "retomar"),
    "baixar": ("banco", "de", "ufs", "limite", "auditoria", "so_sem_pagina", "listar", "retomar"),
    "classificar": ("banco", "de", "ufs", "limite", "so_nao_classificadas", "listar", "max_custo", "retomar"),
}
_TODOS_CAMPOS_ESTADUAL = (
    "banco",
    "de",
    "ufs",
    "tecnologias",
    "perfil",
    "limite",
    "auditoria",
    "max_custo",
    "so_sem_pagina",
    "so_nao_classificadas",
    "listar",
    "retomar",
)


def _max_custo_valido(v) -> bool:
    """Teto de custo (US$) válido: número finito maior que zero e no máximo `MAX_VALOR_USD`."""
    return execucao_paga.valor_usd_valido(v) and v != 0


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


def _validar_consultas_livres(consultas_livres, banco_valido: bool, banco, erros: list[str]) -> list[str] | None:
    if consultas_livres is None:
        return None
    if banco_valido and banco != "vies":
        erros.append("--consultas-livres só vale no banco vies (use --banco vies).")
    if not isinstance(consultas_livres, list):
        erros.append("--consultas-livres precisa ser uma lista de textos")
        return None
    if not consultas_livres:
        erros.append("--consultas-livres vazio: escreva ao menos uma consulta")
        return None
    limpos: list[str] = []
    chaves_vistas: set[str] = set()
    repetidas: list[str] = []
    for item in consultas_livres:
        if not isinstance(item, str):
            erros.append(f"--consultas-livres: consulta inválida: {_mostrar_valor(item)}")
            continue
        try:
            limpo = cadastro_termos.limpar_texto_termo(item, ())
        except ErroCadastroTermos as e:
            erros.append(f"--consultas-livres: {e}")
            continue
        if limpo.startswith("-") and " " not in limpo:
            erros.append(f"--consultas-livres: uma consulta não pode começar com '-' sem espaço: {limpo}")
            continue
        limpos.append(limpo)
        chave = cadastro_termos.chave_igualdade(limpo)
        if chave in chaves_vistas:
            repetidas.append(limpo)
        else:
            chaves_vistas.add(chave)
    for rep in repetidas:
        erros.append(f"--consultas-livres: consulta repetida: {rep}")
    return limpos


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

        livres_limpos = _validar_consultas_livres(valores.get("consultas_livres"), banco_valido, banco, erros)

        paginas = valores.get("paginas")
        if paginas is not None and not _int_no_intervalo(paginas, 1, opcoes.max_paginas):
            erros.append(f"--paginas precisa ser um inteiro de 1 a {opcoes.max_paginas}")

        idioma = valores.get("idioma_resultados")
        if idioma is not None and not _texto_em(idioma, opcoes.idiomas):
            lista = ", ".join(opcoes.idiomas) if opcoes.idiomas else "(nenhum)"
            erros.append(f"--idioma-resultados inválido: {_mostrar_valor(idioma)}; use um de: {lista}")
    else:
        conjunto = valores.get("conjunto")
        consultas_livres = valores.get("consultas_livres")
        if conjunto is None:
            if consultas_livres is None:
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

        livres_limpos = _validar_consultas_livres(consultas_livres, banco_valido, banco, erros)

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
        if livres_limpos is not None:
            args.extend(["--consultas-livres", *livres_limpos])
        if valores.get("paginas") is not None:
            args.extend(["--paginas", str(valores["paginas"])])
        if valores.get("idioma_resultados") is not None:
            args.extend(["--idioma-resultados", valores["idioma_resultados"]])
    else:
        if valores.get("conjunto") is not None:
            args.extend(["--conjunto", *valores["conjunto"]])
        if livres_limpos is not None:
            args.extend(["--consultas-livres", *livres_limpos])
        if valores.get("limite") is not None:
            args.extend(["--limite", str(valores["limite"])])
    if valores.get("retomar") is not None:
        args.extend(["--retomar", valores["retomar"]])
    return args


@dataclass(frozen=True)
class OpcoesTriagem:
    """Opções válidas da triagem de escopo fornecidas pela configuração."""

    fontes: tuple[str, ...]
    lote_maximo: int
    lote_padrao: int
    max_custo_padrao_usd: float
    config_prompt: ConfigTriagem | None = None


def comando_triagem(valores, opcoes: OpcoesTriagem) -> list[str]:
    """Valida `valores` para `triar-escopo --banco vies` e devolve a lista de argumentos da CLI."""
    if not isinstance(valores, dict):
        raise ErroParametrosColeta(("os parâmetros precisam ser um dicionário",))

    erros: list[str] = []
    for k in valores:
        if not (isinstance(k, str) and k in _CAMPOS_TRIAGEM):
            erros.append(f"parâmetro desconhecido: {_mostrar_valor(k)}")

    fonte = valores.get("fonte")
    fonte_valida = False
    if fonte is None:
        erros.append("--fonte é obrigatório")
    elif not _texto_em(fonte, opcoes.fontes):
        erros.append(f"--fonte inválido: {_mostrar_valor(fonte)}; use um de: {', '.join(opcoes.fontes)}")
    else:
        fonte_valida = True

    amostra = valores.get("amostra")
    if amostra is not None and not _int_no_intervalo(amostra, 1, _LIMITE_MAX):
        erros.append(f"--amostra precisa ser um inteiro de 1 a {_LIMITE_MAX}")

    estratificar = valores.get("estratificar")
    if estratificar is not None and not isinstance(estratificar, bool):
        erros.append(f"--estratificar precisa ser verdadeiro ou falso: {_mostrar_valor(estratificar)}")

    semente = valores.get("semente")
    if semente is not None and (not isinstance(semente, str) or _RE_SEMENTE.fullmatch(semente) is None):
        erros.append(f"--semente inválida: {_mostrar_valor(semente)}")

    lote = valores.get("lote")
    if lote is not None and not _int_no_intervalo(lote, 1, opcoes.lote_maximo):
        erros.append(f"--lote precisa ser um inteiro de 1 a {opcoes.lote_maximo}")

    limite = valores.get("limite")
    if limite is not None and not _int_no_intervalo(limite, 1, _LIMITE_MAX):
        erros.append(f"--limite precisa ser um inteiro de 1 a {_LIMITE_MAX}")

    max_custo = valores.get("max_custo")
    if max_custo is not None and not _max_custo_valido(max_custo):
        erros.append(f"--max-custo precisa ser um número maior que 0 e no máximo {execucao_paga.MAX_VALOR_USD}")

    refazer = valores.get("refazer")
    if refazer is not None and not isinstance(refazer, bool):
        erros.append(f"--refazer precisa ser verdadeiro ou falso: {_mostrar_valor(refazer)}")

    tudo = valores.get("tudo")
    if tudo is not None and not isinstance(tudo, bool):
        erros.append(f"--tudo precisa ser verdadeiro ou falso: {_mostrar_valor(tudo)}")

    retomar = valores.get("retomar")
    if retomar is not None and (not isinstance(retomar, str) or _RE_RUN_ID.fullmatch(retomar) is None):
        erros.append(f"--retomar inválido: {_mostrar_valor(retomar)}")

    if fonte_valida and fonte == "referencias" and estratificar is True:
        erros.append(M_ESTRATIFICAR_REFERENCIAS)
    if amostra is None and limite is None and tudo is not True:
        erros.append(M_AMOSTRA_OBRIGATORIA)

    if erros:
        raise ErroParametrosColeta(tuple(erros))

    args = ["triar-escopo", "--banco", "vies", "--fonte", fonte]
    if amostra is not None:
        args.extend(["--amostra", str(amostra)])
    if estratificar is True:
        args.append("--estratificar")
    if semente is not None:
        args.extend(["--semente", semente])
    if lote is not None:
        args.extend(["--lote", str(lote)])
    if limite is not None:
        args.extend(["--limite", str(limite)])
    if max_custo is not None:
        args.extend(["--max-custo", repr(float(max_custo))])
    if refazer is True:
        args.append("--refazer")
    if tudo is True:
        args.append("--tudo")
    if retomar is not None:
        args.extend(["--retomar", retomar])
    return args


@dataclass(frozen=True)
class OpcoesEstadual:
    """Opções válidas da busca estadual fornecidas pela configuração."""

    bancos: tuple[str, ...]
    ufs: tuple[str, ...]
    tecnologias: tuple[str, ...]
    perfis: tuple[str, ...]


def _validar_lista_opcoes(
    itens: list,
    permitidos: tuple[str, ...],
    flag: str,
    rotulo_tipo: str,
    erros: list[str],
) -> None:
    lista_texto = ", ".join(permitidos)
    for x in itens:
        if not _texto_em(x, permitidos):
            erros.append(f"--{flag}: {_mostrar_valor(x)} não é {rotulo_tipo}; use uma de: {lista_texto}")
    for r in _repetidos_em_ordem([x for x in itens if isinstance(x, str)]):
        erros.append(f"--{flag}: {_mostrar_valor(r)} repetida")


_COMANDOS_MATRIZ = ("matriz-buscar-documentos", "matriz-preencher")
MAX_ARTIGOS_POR_BUSCA = 100     # amostra pequena e dirigida (regra 11): a busca de documentos não passa disso por execução
_CAMPOS_MATRIZ_POR_COMANDO = {
    "matriz-buscar-documentos": ("banco", "limite", "ids", "max_custo", "leitura_api", "repetir_falhas", "doi_aberto", "core"),
    "matriz-preencher": ("banco", "limite", "ids", "max_custo", "refazer", "sem_contexto"),
}
_TODOS_CAMPOS_MATRIZ = ("banco", "limite", "ids", "max_custo", "refazer", "sem_contexto", "leitura_api", "repetir_falhas",
                        "doi_aberto", "core")
_BOOLEANOS_MATRIZ = ("refazer", "sem_contexto", "leitura_api", "repetir_falhas", "doi_aberto", "core")


def _texto_limite_de_artigos() -> str:
    return f"a busca de documentos vale para no máximo {MAX_ARTIGOS_POR_BUSCA} artigos por execução"


def _max_custo_canonico(v) -> str:
    """A grafia canônica de `--max-custo` na lista de argumentos do pedido."""
    return repr(float(v))


def _erros_limite_ou_ids(limite, ids, maximo_artigos=None) -> list[str]:
    """Os erros de `--limite` ou `--ids` (um dos dois). Com `maximo_artigos`, um limite ou uma lista maior que ele é
    um erro a mais, depois dos erros de repetição."""
    if limite is None and ids is None:
        return ["informe --limite ou --ids"]
    if limite is not None and ids is not None:
        return ["--limite e --ids não valem juntos"]
    if limite is not None:
        if not _int_no_intervalo(limite, 1, _LIMITE_MAX):
            return [f"--limite precisa ser um inteiro de 1 a {_LIMITE_MAX}"]
        if maximo_artigos is not None and limite > maximo_artigos:
            return [_texto_limite_de_artigos()]
        return []
    if not (isinstance(ids, list) and ids and all(_int_no_intervalo(i, 1, _LIMITE_MAX) for i in ids)):
        return [f"--ids precisa ser uma lista de inteiros de 1 a {_LIMITE_MAX}"]
    erros = [f"--ids: {_mostrar_valor(r)} repetido" for r in _repetidos_em_ordem(ids)]
    if maximo_artigos is not None and len(ids) > maximo_artigos:
        erros.append(_texto_limite_de_artigos())
    return erros


def comando_matriz(cmd, valores) -> list[str]:
    """Valida `valores` para `matriz-buscar-documentos` ou `matriz-preencher` no banco vies e devolve a lista canônica de
    argumentos da CLI. Junta todos os erros, na ordem: chaves, banco, limite/ids, max_custo, booleanos."""
    if not isinstance(cmd, str) or cmd not in _COMANDOS_MATRIZ:
        raise ErroParametrosColeta((f"comando desconhecido: {_mostrar_valor(cmd)}",))
    if not isinstance(valores, dict):
        raise ErroParametrosColeta(("os parâmetros precisam ser um dicionário",))

    campos = _CAMPOS_MATRIZ_POR_COMANDO[cmd]
    erros: list[str] = []
    for k in valores:
        if isinstance(k, str) and k in campos:
            continue
        if isinstance(k, str) and k in _TODOS_CAMPOS_MATRIZ:
            erros.append(f"--{k.replace('_', '-')} não vale para {cmd}")
        else:
            erros.append(f"parâmetro desconhecido: {_mostrar_valor(k)}")

    banco = valores.get("banco")
    if banco is None:
        erros.append("--banco é obrigatório")
    elif not _texto_em(banco, ("vies",)):
        erros.append(f"--banco inválido: {_mostrar_valor(banco)}; use um de: vies")

    limite = valores.get("limite")
    ids = valores.get("ids")
    maximo = MAX_ARTIGOS_POR_BUSCA if cmd == "matriz-buscar-documentos" else None
    erros.extend(_erros_limite_ou_ids(limite, ids, maximo))

    max_custo = valores.get("max_custo")
    exige_teto = cmd == "matriz-preencher" or valores.get("leitura_api") is True
    if max_custo is None:
        if exige_teto:
            erros.append("--max-custo é obrigatório")
    elif not _max_custo_valido(max_custo):
        erros.append(f"--max-custo precisa ser um número maior que 0 e no máximo {execucao_paga.MAX_VALOR_USD}")

    booleanos = [k for k in campos if k in _BOOLEANOS_MATRIZ]
    for k in booleanos:
        v = valores.get(k)
        if v is not None and not isinstance(v, bool):
            erros.append(f"--{k.replace('_', '-')} precisa ser verdadeiro ou falso: {_mostrar_valor(v)}")

    if erros:
        raise ErroParametrosColeta(tuple(erros))

    args: list[str] = [cmd, "--banco", banco]
    if limite is not None:
        args.extend(["--limite", str(limite)])
    else:
        args.extend(["--ids", ",".join(str(i) for i in ids)])
    if max_custo is not None:
        args.extend(["--max-custo", _max_custo_canonico(max_custo)])
    for k in booleanos:
        if valores.get(k) is True:
            args.append(f"--{k.replace('_', '-')}")
    return args


_CAMPOS_INDEXACAO = ("banco", "limite", "ids", "lote", "max_custo")


def comando_indexacao(valores) -> list[str]:
    """Valida `valores` para `indexar-embeddings` no banco vies e devolve a lista canônica de argumentos da CLI. Junta
    todos os erros, na ordem: chaves, banco, limite/ids, lote, max_custo."""
    if not isinstance(valores, dict):
        raise ErroParametrosColeta(("os parâmetros precisam ser um dicionário",))
    erros: list[str] = []
    for k in valores:
        if isinstance(k, str) and k in _CAMPOS_INDEXACAO:
            continue
        if isinstance(k, str) and k in _TODOS_CAMPOS_MATRIZ:
            erros.append(f"--{k.replace('_', '-')} não vale para indexar-embeddings")
        else:
            erros.append(f"parâmetro desconhecido: {_mostrar_valor(k)}")

    banco = valores.get("banco")
    if banco is None:
        erros.append("--banco é obrigatório")
    elif not _texto_em(banco, ("vies",)):
        erros.append(f"--banco inválido: {_mostrar_valor(banco)}; use um de: vies")

    limite = valores.get("limite")
    ids = valores.get("ids")
    erros.extend(_erros_limite_ou_ids(limite, ids))

    lote = valores.get("lote")
    if not _int_no_intervalo(lote, 1, 100):
        erros.append("--lote precisa ser um inteiro de 1 a 100")

    max_custo = valores.get("max_custo")
    if max_custo is None:
        erros.append("--max-custo é obrigatório")
    elif not _max_custo_valido(max_custo):
        erros.append(f"--max-custo precisa ser um número maior que 0 e no máximo {execucao_paga.MAX_VALOR_USD}")

    if erros:
        raise ErroParametrosColeta(tuple(erros))

    args: list[str] = ["indexar-embeddings", "--banco", banco]
    if limite is not None:
        args.extend(["--limite", str(limite)])
    else:
        args.extend(["--ids", ",".join(str(i) for i in ids)])
    args.extend(["--lote", str(lote), "--max-custo", _max_custo_canonico(max_custo)])
    return args


def comando_estadual(cmd, valores, opcoes: OpcoesEstadual) -> list[str]:
    """Valida `valores` para um comando estadual segundo `opcoes` e devolve os argumentos da CLI."""
    if not isinstance(cmd, str) or cmd not in _COMANDOS_ESTADUAIS:
        raise ErroParametrosColeta((f"comando desconhecido: {_mostrar_valor(cmd)}",))
    if not isinstance(valores, dict):
        raise ErroParametrosColeta(("os parâmetros precisam ser um dicionário",))

    campos_cmd = _CAMPOS_ESTADUAL_POR_COMANDO[cmd]
    erros: list[str] = []

    for k in valores:
        if isinstance(k, str) and k in campos_cmd:
            continue
        if isinstance(k, str) and k in _TODOS_CAMPOS_ESTADUAL:
            erros.append(f"--{k.replace('_', '-')} não vale para {cmd}")
        else:
            erros.append(f"parâmetro desconhecido: {_mostrar_valor(k)}")

    banco = valores.get("banco")
    if banco is None:
        erros.append("--banco é obrigatório")
    elif not _texto_em(banco, opcoes.bancos):
        erros.append(f"--banco inválido: {_mostrar_valor(banco)}; use um de: {', '.join(opcoes.bancos)}")

    de = valores.get("de") if "de" in campos_cmd else None
    if "de" in campos_cmd:
        if de is None or de == []:
            erros.append("--de é obrigatório: informe a execução que contém a entrada")
        elif not isinstance(de, list):
            erros.append("--de precisa ser uma lista de execuções")
        else:
            for x in de:
                if not isinstance(x, str) or _RE_RUN_ID.fullmatch(x) is None:
                    erros.append(f"--de: execução inválida: {_mostrar_valor(x)}")
            for r in _repetidos_em_ordem([x for x in de if isinstance(x, str)]):
                erros.append(f"--de: {_mostrar_valor(r)} repetida")

    ufs = valores.get("ufs")
    if ufs is None or ufs == []:
        erros.append("--ufs é obrigatório: escolha ao menos uma UF")
    elif not isinstance(ufs, list):
        erros.append("--ufs precisa ser uma lista de siglas")
    else:
        _validar_lista_opcoes(ufs, opcoes.ufs, "ufs", "uma UF", erros)

    tecnologias = valores.get("tecnologias") if "tecnologias" in campos_cmd else None
    if "tecnologias" in campos_cmd and tecnologias is not None:
        if not isinstance(tecnologias, list):
            erros.append("--tecnologias precisa ser uma lista")
        elif tecnologias == []:
            erros.append("--tecnologias vazio: escolha ao menos uma tecnologia")
        else:
            _validar_lista_opcoes(tecnologias, opcoes.tecnologias, "tecnologias", "uma tecnologia", erros)

    perfil = valores.get("perfil") if "perfil" in campos_cmd else None
    if "perfil" in campos_cmd and perfil is not None and not _texto_em(perfil, opcoes.perfis):
        erros.append(f"--perfil inválido: {_mostrar_valor(perfil)}; use um de: {', '.join(opcoes.perfis)}")

    limite = valores.get("limite")
    if limite is None:
        erros.append("--limite é obrigatório")
    elif not _int_no_intervalo(limite, 1, _LIMITE_MAX):
        erros.append(f"--limite precisa ser um inteiro de 1 a {_LIMITE_MAX}")

    auditoria = valores.get("auditoria") if "auditoria" in campos_cmd else None
    if "auditoria" in campos_cmd and auditoria is not None and not _int_no_intervalo(auditoria, 0, _LIMITE_MAX):
        erros.append(f"--auditoria precisa ser um inteiro de 0 a {_LIMITE_MAX}")

    max_custo = valores.get("max_custo") if "max_custo" in campos_cmd else None
    if max_custo is not None and not _max_custo_valido(max_custo):
        erros.append(f"--max-custo precisa ser um número maior que 0 e no máximo {execucao_paga.MAX_VALOR_USD}")

    for k in ("so_sem_pagina", "so_nao_classificadas", "listar"):
        if k in campos_cmd:
            v = valores.get(k)
            if v is not None and not isinstance(v, bool):
                erros.append(f"--{k.replace('_', '-')} precisa ser verdadeiro ou falso: {_mostrar_valor(v)}")

    retomar = valores.get("retomar")
    retomar_valido = isinstance(retomar, str) and _RE_RUN_ID.fullmatch(retomar) is not None
    if retomar is not None and not retomar_valido:
        erros.append(f"--retomar inválido: {_mostrar_valor(retomar)}")

    if "listar" in campos_cmd and valores.get("listar") is True and retomar_valido:
        erros.append(M_LISTAR_RETOMAR)

    if erros:
        raise ErroParametrosColeta(tuple(erros))

    args: list[str] = [cmd, "--banco", banco]
    if "de" in campos_cmd:
        args.extend(["--de", *de])
    args.extend(["--ufs", *ufs])
    if tecnologias is not None:
        args.extend(["--tecnologias", *tecnologias])
    if perfil is not None:
        args.extend(["--perfil", perfil])
    args.extend(["--limite", str(limite)])
    if auditoria is not None:
        args.extend(["--auditoria", str(auditoria)])
    if max_custo is not None:
        args.extend(["--max-custo", repr(float(max_custo))])
    if valores.get("so_sem_pagina") is True:
        args.append("--so-sem-pagina")
    if valores.get("so_nao_classificadas") is True:
        args.append("--so-nao-classificadas")
    if valores.get("listar") is True:
        args.append("--listar")
    if retomar is not None:
        args.extend(["--retomar", retomar])
    return args
