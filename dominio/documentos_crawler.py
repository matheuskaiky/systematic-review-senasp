"""Regras puras do crawler educado: detecção de bloqueios (desafio/login), origem e candidatos a PDF."""
from html.parser import HTMLParser
import ipaddress
import re
from urllib.parse import urljoin, urlsplit

from dominio.documentos import normalizar_doi

_MARCADORES_DESAFIO = (
    "challenges.cloudflare.com",
    "__cf_chl_",
    "just a moment...",
    "making sure you're not a bot",
    "making sure you&#39;re not a bot",
    "attention required! | cloudflare",
    "g-recaptcha",
    "h-captcha",
    "ddos-guard",
)
_RE_LOGIN = re.compile(r"""<input\b[^>]*\btype\s*=\s*["']?password\b""", re.IGNORECASE)
_RE_OJS_VIEW = re.compile(r"^(.*)/article/view/(\d+)/(\d+)/?$", re.ASCII)
_ROTULOS_PDF = frozenset({"pdf", "download", "baixar", "baixar pdf", "download pdf"})


def origem(url):
    """Extrai `(esquema, host_minúsculo, porta)` para URLs HTTP(S) com autoridade válida, ou `None`."""
    if not isinstance(url, str):
        return None
    try:
        partes = urlsplit(url)
        netloc = partes.netloc
        if "@" in netloc or netloc.endswith(":"):
            return None
        hostname = partes.hostname
        port = partes.port
    except ValueError:
        return None
    esquema = partes.scheme.lower()
    if esquema not in ("http", "https") or not hostname:
        return None
    return (esquema, hostname.lower(), port)


def e_endereco_local(url) -> bool:
    """Indica se a URL aponta para localhost ou endereço IP local/privado."""
    if not isinstance(url, str):
        return False
    try:
        partes = urlsplit(url)
        host = partes.hostname
        _ = partes.port
    except ValueError:
        return False
    if not host:
        return False
    if host.endswith("."):
        host = host[:-1]
    if host == "localhost" or host.endswith(".localhost"):
        return True
    rotulos = host.split(".")
    if all(re.fullmatch(r"0[xX][0-9a-fA-F]*|[0-9]+", r) for r in rotulos):
        canonico = (
            len(rotulos) == 4
            and all(re.fullmatch(r"0|[1-9][0-9]{0,2}", r) and int(r) <= 255 for r in rotulos)
        )
        if not canonico:
            return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None) is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified


_HOSTS_DOI = frozenset({"doi.org", "dx.doi.org", "www.doi.org"})


class _ExtratorLinksDoi(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.dois = set()

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return
        href = None
        for k, v in attrs:
            if k.lower() == "href":
                href = v or ""
                break
        if not href:
            return
        try:
            partes = urlsplit(href)
            netloc = partes.netloc
            if "@" in netloc or netloc.endswith(":"):
                return
            host = partes.hostname
            port = partes.port
        except ValueError:
            return
        if partes.scheme.lower() not in ("http", "https") or port is not None or host not in _HOSTS_DOI:
            return
        doi = normalizar_doi(partes.path[1:])
        if doi is not None:
            self.dois.add(doi)


def doi_para_seguir(html, meta_doi) -> str | None:
    """Devolve o único DOI da página (links doi.org ou meta), ou `None`."""
    dois = set()
    if isinstance(html, str):
        extrator = _ExtratorLinksDoi()
        extrator.feed(html)
        extrator.close()
        dois.update(extrator.dois)
    if isinstance(meta_doi, str):
        norm = normalizar_doi(meta_doi)
        if norm is not None:
            dois.add(norm)
    if len(dois) != 1:
        return None
    doi = next(iter(dois))
    if "?" in doi or "#" in doi:
        return None
    return doi


def _reconstruir_url(orig, caminho, consulta=""):
    esq, host_raw, porta = orig
    host = f"[{host_raw}]" if ":" in host_raw else host_raw
    porta_str = f":{porta}" if porta is not None else ""
    q = f"?{consulta}" if consulta else ""
    return f"{esq}://{host}{porta_str}{caminho}{q}"


def _resolver_mesma_origem(valor, base, orig_base):
    if not isinstance(valor, str):
        return None
    bruto = valor.strip()
    if not bruto:
        return None
    try:
        resolvida = urljoin(base, bruto)
        orig = origem(resolvida)
    except ValueError:
        return None
    if orig != orig_base:
        return None
    partes = urlsplit(resolvida)
    return _reconstruir_url(orig, partes.path, partes.query), partes.path.lower()


_METADADOS_ARTIGO = frozenset({"citation_title", "citation_pdf_url", "citation_doi", "dc.title"})
MAX_TEXTO_PORTA_JS = 200
FRASES_PORTA_JS = (
    "carregando...",
    "carregando…",
    "loading...",
    "loading…",
    "enable javascript",
    "ative o javascript",
    "habilite o javascript",
    "javascript is required",
    "requires javascript",
)


class _ExtratorTextoPortaJS(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._ignorar = 0
        self._noscript = 0
        self.visivel = []
        self.texto_noscript = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ("script", "style"):
            self._ignorar += 1
        elif t == "noscript":
            self._noscript += 1

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("script", "style") and self._ignorar > 0:
            self._ignorar -= 1
        elif t == "noscript" and self._noscript > 0:
            self._noscript -= 1

    def handle_data(self, data):
        if self._ignorar > 0:
            return
        if self._noscript > 0:
            self.texto_noscript.append(data)
        else:
            self.visivel.append(data)


def e_porta_de_javascript(html) -> bool:
    """Indica se o HTML é uma página mínima que exige JavaScript sem metadados de artigo."""
    if not isinstance(html, str):
        return False
    parser = _ExtratorTextoPortaJS()
    parser.feed(html)
    parser.close()
    visivel = " ".join(" ".join(parser.visivel).split())
    if len(visivel) > MAX_TEXTO_PORTA_JS:
        return False
    if tem_metadados_de_artigo(html):
        return False
    busca = " ".join(" ".join(parser.visivel + parser.texto_noscript).split()).lower()
    return any(frase in busca for frase in FRASES_PORTA_JS)


def e_pagina_de_desafio(html):
    """Indica se o HTML corresponde a um desafio anti-robô conhecido ou porta de JavaScript."""
    if not isinstance(html, str):
        return False
    baixo = html.lower()
    return any(marcador in baixo for marcador in _MARCADORES_DESAFIO) or e_porta_de_javascript(html)


class _DetectorMetadadosArtigo(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.encontrou = False

    def handle_starttag(self, tag, attrs):
        if self.encontrou or tag.lower() != "meta":
            return
        mapa = {}
        for k, v in attrs:
            kl = k.lower()
            if kl not in mapa:
                mapa[kl] = v or ""
        if mapa.get("name", "").strip().lower() in _METADADOS_ARTIGO and mapa.get("content", "").strip():
            self.encontrou = True


def tem_metadados_de_artigo(html) -> bool:
    """Indica se o HTML traz metadados públicos de artigo em tag `<meta name=... content=...>`."""
    if not isinstance(html, str):
        return False
    detector = _DetectorMetadadosArtigo()
    detector.feed(html)
    detector.close()
    return detector.encontrou


def e_pagina_de_login(html):
    """Indica se o HTML é página de login (campo `<input type="password">` sem metadados de artigo)."""
    if not isinstance(html, str):
        return False
    return bool(_RE_LOGIN.search(html)) and not tem_metadados_de_artigo(html)


class _ExtratorLinks(HTMLParser):
    def __init__(self, base, orig_base):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.orig_base = orig_base
        self.grupo_b = []
        self.grupo_c = []
        self.grupo_d = []
        self._a_href = None
        self._a_partes = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        mapa = {}
        for k, v in attrs:
            kl = k.lower()
            if kl not in mapa:
                mapa[kl] = v or ""
        if t == "link":
            rels = mapa.get("rel", "").casefold().split()
            tipo = mapa.get("type", "").split(";", 1)[0].strip().casefold()
            if "alternate" in rels and tipo == "application/pdf":
                res = _resolver_mesma_origem(mapa.get("href"), self.base, self.orig_base)
                if res is not None:
                    self.grupo_b.append(res[0])
        elif t in ("iframe", "embed", "object"):
            chave = "data" if t == "object" else "src"
            res = _resolver_mesma_origem(mapa.get(chave), self.base, self.orig_base)
            if res is not None:
                url_norm, path_low = res
                if path_low.endswith(".pdf") or "/download/" in path_low or "/bitstream/" in path_low:
                    self.grupo_c.append(url_norm)
        elif t == "a":
            self._a_href = mapa.get("href")
            self._a_partes = []

    def handle_data(self, data):
        if self._a_href is not None:
            self._a_partes.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._a_href is not None:
            href = self._a_href
            texto = " ".join("".join(self._a_partes).split()).casefold()
            self._a_href = None
            self._a_partes = []
            res = _resolver_mesma_origem(href, self.base, self.orig_base)
            if res is not None:
                url_norm, path_low = res
                if path_low.endswith(".pdf") or texto in _ROTULOS_PDF:
                    self.grupo_d.append(url_norm)


def links_de_pdf(html, base):
    """Devolve até 5 URLs candidatas a PDF da mesma origem de `base`, ordenadas por grupo e posição."""
    if not isinstance(html, str):
        return []
    orig_base = origem(base)
    if orig_base is None:
        return []
    grupo_a = []
    m_ojs = _RE_OJS_VIEW.fullmatch(urlsplit(base).path)
    if m_ojs:
        caminho_ojs = f"{m_ojs.group(1)}/article/download/{m_ojs.group(2)}/{m_ojs.group(3)}"
        grupo_a.append(_reconstruir_url(orig_base, caminho_ojs))

    parser = _ExtratorLinks(base, orig_base)
    parser.feed(html)
    parser.close()
    todos = grupo_a + parser.grupo_b + parser.grupo_c + parser.grupo_d
    return list(dict.fromkeys(todos))[:5]
