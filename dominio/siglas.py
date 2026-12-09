"""Siglas da busca (D228): uma sigla escrita em MAIÚSCULAS vale também pelo nome por extenso.

Módulo puro: sem I/O e sem importar `config`, `adaptadores`, `aplicacao` ou `painel`. As UFs entram por quem chama
(`tabela(ufs)`); aqui só há a lista de siglas gerais, que o pesquisador ainda vai revisar.
"""
import re

SIGLAS = {
    "ia": ("inteligência artificial",),
    "lgpd": ("lei geral de proteção de dados",),
    "pm": ("polícia militar",),
    "pc": ("polícia civil",),
    "pf": ("polícia federal",),
    "prf": ("polícia rodoviária federal",),
    "gcm": ("guarda civil municipal",),
    "ssp": ("secretaria de segurança pública",),
    "senasp": ("secretaria nacional de segurança pública",),
    "vant": ("veículo aéreo não tripulado",),
    "cftv": ("circuito fechado de televisão",),
}

_RE_TOKEN = re.compile(r'"[^"]*"|\S+|\s+')


def tabela(ufs):
    """Siglas do domínio mais as UFs de `ufs` (`{"SP": "São Paulo"}`); entrada inválida é ignorada e uma UF nunca
    substitui uma sigla do domínio."""
    saida = dict(SIGLAS)
    if not isinstance(ufs, dict):
        return saida
    for sigla, nome in ufs.items():
        if not (isinstance(sigla, str) and len(sigla) == 2 and sigla.isascii() and sigla.isalpha()):
            continue
        if not isinstance(nome, str) or nome.strip() == "":
            continue
        chave = sigla.lower()
        if chave not in SIGLAS:
            saida[chave] = (nome.strip().lower(),)
    return saida


def expansao_do_item(item, tabela):
    """Os nomes por extenso de um item que é sigla (uma palavra, 2 letras ou mais, toda em maiúsculas); senão `None`."""
    if not isinstance(item, str):
        return None
    texto = item.strip()
    if len(texto) < 2 or not texto.isalpha() or not texto.isupper():
        return None
    return tabela.get(texto.lower())


def frase_para_o_vetor(frase, tabela):
    """A frase da busca por sentido com o nome entre parênteses após cada sigla em maiúsculas fora de aspas e sem `-`."""
    if not isinstance(frase, str):
        return ""
    if not tabela:
        return frase
    saida = []
    for m in _RE_TOKEN.finditer(frase):
        token = m.group(0)
        expansao = None if token.startswith(("-", '"')) else expansao_do_item(token, tabela)
        saida.append(token if expansao is None else f"{token} ({expansao[0]})")
    return "".join(saida)
