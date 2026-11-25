"""Regras puras de documentos dos artigos: normalização e extração de DOI e divisão de HTML em seções."""
import re

TAMANHO_SECAO_HTML = 3000

_RE_PREFIXO_DOI = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)")
_RE_DOI_VALIDO = re.compile(r"10\.\d{4,9}/\S+")
_RE_DOI_TEXTO = re.compile(r'10\.\d{4,9}/[^\s"<>]+', re.IGNORECASE)


def normalizar_doi(texto):
    """Normaliza um DOI removendo prefixos de URL/`doi:` e pontuação final. Devolve `None` se inválido."""
    if not isinstance(texto, str):
        return None
    s = _RE_PREFIXO_DOI.sub("", texto.strip().lower()).rstrip(".,;")
    return s if _RE_DOI_VALIDO.fullmatch(s) else None


def extrair_doi(texto):
    """Extrai e normaliza o primeiro DOI encontrado em `texto`. Devolve `None` se não houver."""
    if not isinstance(texto, str):
        return None
    m = _RE_DOI_TEXTO.search(texto)
    if not m:
        return None
    return normalizar_doi(m.group(0).rstrip(".,;)"))


def dividir_em_secoes(texto, limite):
    """Divide `texto` em seções numeradas a partir de 1, com no máximo `limite` caracteres cada."""
    if isinstance(limite, bool) or not isinstance(limite, int) or limite < 1:
        raise ValueError("O limite de caracteres deve ser um inteiro positivo.")
    if not isinstance(texto, str) or not texto.strip():
        return []

    paragrafos = [p.strip() for p in re.split(r"\n\s*\n", texto) if p.strip()]
    secoes = []
    atual = ""
    for p in paragrafos:
        if len(p) > limite:
            if atual:
                secoes.append(atual)
                atual = ""
            for i in range(0, len(p), limite):
                pedaco = p[i:i + limite]
                if len(pedaco) == limite:
                    secoes.append(pedaco)
                else:
                    atual = pedaco
        elif not atual:
            atual = p
        elif len(atual) + 2 + len(p) <= limite:
            atual = f"{atual}\n\n{p}"
        else:
            secoes.append(atual)
            atual = p
    if atual:
        secoes.append(atual)

    return [(n, s) for n, s in enumerate(secoes, 1)]
