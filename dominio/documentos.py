"""Regras puras de documentos dos artigos: normalização e extração de DOI e divisão de HTML em seções."""
import re

TAMANHO_SECAO_HTML = 3000
PAGINAS_RESUMO = 3
MIN_CARACTERES_RESUMO = 100
MAX_CARACTERES_RESUMO = 5000

_RE_PREFIXO_DOI = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)")
_RE_DOI_VALIDO = re.compile(r"10\.\d{4,9}/\S+")
_RE_DOI_TEXTO = re.compile(r'10\.\d{4,9}/[^\s"<>]+', re.IGNORECASE)
_RE_TITULO_RESUMO = re.compile(
    r"^[^\S\n]*(?:resumo|abstract|resumen)[^\S\n]*(?:$|[:.\-–—][^\S\n]*)",
    re.IGNORECASE | re.MULTILINE,
)
_RE_FIM_RESUMO = re.compile(
    r"^[^\S\n]*(?:(?:\d+(?:\.\d+)*|[ivx]+)[^\S\n]*[.)\-–—]?[^\S\n]*)?"
    r"(?:palavras[- ]chaves?|keywords|key words|palabras clave|descritores|resumo|abstract|resumen|sumário|introdução|introduction)"
    r"[^\S\n]*(?:$|[:.\-–—])",
    re.IGNORECASE | re.MULTILINE,
)
_RE_PALAVRAS_CHAVE_LINHA = re.compile(
    r"(?:palavras[- ]chaves?|keywords|key words|palabras clave|descritores)[^\S\n]*:",
    re.IGNORECASE | re.MULTILINE,
)


def normalizar_doi(texto):
    """Normaliza um DOI removendo prefixos de URL/`doi:` e pontuação final. Devolve `None` se inválido."""
    if not isinstance(texto, str):
        return None
    s = _RE_PREFIXO_DOI.sub("", texto.strip().lower()).rstrip(".,;")
    return s if _RE_DOI_VALIDO.fullmatch(s) else None


M_DOI_INVALIDO = "DOI inválido: use o formato 10.xxxx/…, como 10.1234/exemplo."


def doi_informado_valido(texto):
    """DOI digitado pelo pesquisador: texto de até 200 caracteres, antes de normalizar, aceito por `doi_seguro`."""
    if not isinstance(texto, str) or len(texto) > 200:
        raise ValueError(M_DOI_INVALIDO)
    doi = doi_seguro(texto)
    if doi is None:
        raise ValueError(M_DOI_INVALIDO)
    return doi


def doi_seguro(doi):
    """Normaliza o DOI e recusa caracteres ou segmentos que alterariam o caminho da URL."""
    doi_norm = normalizar_doi(doi)
    if doi_norm is None or "?" in doi_norm or "#" in doi_norm or any(s in (".", "..") for s in doi_norm.split("/")):
        return None
    return doi_norm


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


def extrair_resumo_literal(paginas):
    """Extrai literalmente o resumo/abstract nas primeiras `PAGINAS_RESUMO` páginas ou seções."""
    for numero, texto in sorted((p for p in paginas if p[0] <= PAGINAS_RESUMO), key=lambda p: p[0]):
        if not isinstance(texto, str) or not texto.strip():
            continue
        for m in _RE_TITULO_RESUMO.finditer(texto):
            inicio = m.end()
            quebra = texto.find("\n", m.start())
            m_fim_linha = _RE_FIM_RESUMO.search(texto, quebra + 1) if quebra >= 0 else None
            m_kw = _RE_PALAVRAS_CHAVE_LINHA.search(texto, inicio)
            fins = [x.start() for x in (m_fim_linha, m_kw) if x is not None]
            if not fins:
                continue
            candidato = texto[inicio:min(fins)].strip()
            if MIN_CARACTERES_RESUMO <= len(candidato) <= MAX_CARACTERES_RESUMO:
                return {"texto": candidato, "pagina": numero}
    return None


_RE_ARQUIVO_ARTIGO = re.compile(r"([1-9][0-9]*)\.pdf", re.ASCII)
_MAX_ID_ARQUIVO = 9_223_372_036_854_775_807


def artigo_do_nome_de_arquivo(nome):
    """Devolve o ID inteiro do artigo quando `nome` é `<id>.pdf` válido (64 bits, sem zero à esquerda)."""
    if not isinstance(nome, str):
        return None
    m = _RE_ARQUIVO_ARTIGO.fullmatch(nome)
    if not m or len(m.group(1)) > 19:
        return None
    n = int(m.group(1))
    return n if n <= _MAX_ID_ARQUIVO else None


def nome_exibido(nome):
    """Substitui caracteres de controle (< 32 ou 127) por `?` ao exibir o nome de arquivo."""
    return "".join("?" if (ord(c) < 32 or ord(c) == 127) else c for c in nome)
