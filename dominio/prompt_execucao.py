"""Prompt da execução da triagem do `vies` (D171 (6)): o texto editável junta as instruções do sistema e o modelo da
mensagem do usuário, separados pela linha fixa `MARCADOR_USUARIO`. Aqui ficam a validação, a divisão do texto nas duas
partes, o sha256 e a versão efetiva (`<base>+p<12 primeiros do sha256>`). Puro: sem banco, sem arquivo e sem rede."""
import dataclasses
import hashlib
import math
import re
import string
import unicodedata

from dominio.triagem_escopo import ConfigTriagem

MAX_CARACTERES = 20000
MARCADOR_USUARIO = "===== MODELO DA MENSAGEM DO USUÁRIO ====="


class ErroPrompt(ValueError):
    """Prompt recusado; `str(e)` é a mensagem exata que a CLI mostra."""


def texto_padrao(config: ConfigTriagem) -> str:
    return config.sistema_artigo + "\n\n" + MARCADOR_USUARIO + "\n\n" + config.usuario_template


def campos_obrigatorios(config: ConfigTriagem) -> tuple[str, ...]:
    """Nomes dos campos do modelo da mensagem do usuário, na ordem da primeira aparição, sem repetir."""
    campos = []
    for _, campo, _, _ in string.Formatter().parse(config.usuario_template):
        if campo and campo not in campos:
            campos.append(campo)
    return tuple(campos)


def sha256_texto(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def sha256_valido(valor) -> bool:
    return isinstance(valor, str) and re.fullmatch(r"[0-9a-f]{64}", valor) is not None


def versao_efetiva(base: str, sha: str) -> str:
    return f"{base}+p{sha[:12]}"


def versao_base(versao):
    """Versão base de uma versão de prompt: tira o sufixo "+p" e os 12 caracteres do sha256 que versao_efetiva acrescenta; qualquer outro valor volta como veio."""
    if type(versao) is str and len(versao) >= 15 and versao[-14:-12] == "+p":
        return versao[:-14]
    return versao


def _lista_de_campos(campos):
    nomes = ["{" + c + "}" for c in campos]
    if len(nomes) == 1:
        return nomes[0]
    return ", ".join(nomes[:-1]) + " e " + nomes[-1]


def _ordem_de_campo(campo, conversao, formato):
    return campo + ("!" + conversao if conversao else "") + (":" + formato if formato else "")


def _validar_modelo(usuario, config):
    """Checagens 8 a 10: chaves, campos desconhecidos (ou com conversão, formato ou acesso) e campos obrigatórios."""
    try:
        partes = list(string.Formatter().parse(usuario))
    except ValueError:
        raise ErroPrompt("O modelo da mensagem do usuário tem uma chave { ou } sem par; para escrever uma chave, "
                         "use {{ ou }}.") from None
    obrigatorios = campos_obrigatorios(config)
    usados = []
    for _, campo, formato, conversao in partes:
        if campo is None:
            continue
        if campo not in obrigatorios or conversao or formato:
            raise ErroPrompt(
                f"Campo desconhecido no modelo da mensagem do usuário: {{{_ordem_de_campo(campo, conversao, formato)}}}; "
                + (f"os campos são {_lista_de_campos(obrigatorios)}." if obrigatorios else "o modelo não aceita campos.")
            )
        usados.append(campo)
    for campo in obrigatorios:
        if campo not in usados:
            raise ErroPrompt(f"O modelo da mensagem do usuário precisa manter o campo {{{campo}}}.")


def validar(texto, config: ConfigTriagem) -> str:
    """Devolve o texto com `\\r\\n` trocado por `\\n`; recusa, com a primeira falha, o que não couber no formato."""
    if not isinstance(texto, str):
        raise ErroPrompt("O prompt precisa ser um texto.")
    t = texto.replace("\r\n", "\n")
    if t.strip() == "":
        raise ErroPrompt("O prompt está vazio.")
    if len(t) > MAX_CARACTERES:
        raise ErroPrompt(f"O prompt passa do máximo de 20.000 caracteres (tem {len(t)}).")
    for pos, ch in enumerate(t):
        if ch not in "\n\t" and unicodedata.category(ch).startswith("C"):
            linha = t.count("\n", 0, pos) + 1
            raise ErroPrompt(f"O prompt tem um caractere não permitido (U+{ord(ch):04X}) na linha {linha}; só são "
                             "aceitos quebra de linha e tabulação.")
    linhas = t.split("\n")
    marcas = [i for i, linha in enumerate(linhas) if linha == MARCADOR_USUARIO]
    if len(marcas) != 1:
        raise ErroPrompt('O prompt precisa ter uma única linha "===== MODELO DA MENSAGEM DO USUÁRIO =====", que separa as '
                         "instruções do sistema do modelo da mensagem do usuário.")
    sistema, usuario = _dividir(t)
    if sistema.strip() == "":
        raise ErroPrompt('As instruções do sistema (antes da linha "===== MODELO DA MENSAGEM DO USUÁRIO =====") estão vazias.')
    if usuario.strip() == "":
        raise ErroPrompt('O modelo da mensagem do usuário (depois da linha "===== MODELO DA MENSAGEM DO USUÁRIO =====") '
                         "está vazio.")
    _validar_modelo(usuario, config)
    return t


def _dividir(t):
    """Separa o texto validado nas instruções do sistema e no modelo da mensagem do usuário."""
    linhas = t.split("\n")
    i = linhas.index(MARCADOR_USUARIO)
    sistema = "\n".join(linhas[:i]).rstrip("\n")
    usuario = "\n".join(linhas[i + 1:]).lstrip("\n")
    return sistema, usuario


def config_com_prompt(config: ConfigTriagem, texto):
    """(configuração efetiva, sha256) do prompt; igual ao padrão, devolve a própria configuração e sha None."""
    t = validar(texto, config)
    padrao = texto_padrao(config)
    if t == padrao:
        return config, None
    sha = sha256_texto(t)
    sistema, usuario = _dividir(t)
    extra = max(0, math.ceil((len(t) - len(padrao)) / config.caracteres_por_token))
    return dataclasses.replace(
        config,
        versao=versao_efetiva(config.versao, sha),
        sistema_artigo=sistema,
        sistema_web=sistema,
        usuario_template=usuario,
        tokens_fixos_por_chamada=config.tokens_fixos_por_chamada + extra,
    ), sha
