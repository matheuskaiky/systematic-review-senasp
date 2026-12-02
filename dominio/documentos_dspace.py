"""Regras puras da rota DSpace 7 para localizar o PDF `ORIGINAL` pela API REST pública."""
import re
from urllib.parse import urlsplit

from dominio.documentos_crawler import origem

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_RE_ITEM = re.compile(rf"^/items/({_UUID})(?:/|/full)?$")
_RE_ENTIDADE = re.compile(rf"^/entities/[a-z]+/({_UUID})$")
_RE_HANDLE = re.compile(r"^/handle/([0-9]+(?:\.[0-9]+)*/[0-9]+)/?$")
_RE_BITSTREAM = re.compile(rf"^/bitstreams/({_UUID})/download/?$")
_RE_UUID = re.compile(_UUID)


def _raiz_api_dspace(url):
    orig = origem(url)
    if orig is None:
        return None
    esquema, hostname, port = orig
    host = f"[{hostname}]" if ":" in hostname else hostname
    port_part = f":{port}" if port is not None else ""
    # TODO(verificar): raiz da API REST do DSpace 7 (/server/api no padrão; instalações podem variar)
    return f"{esquema}://{host}{port_part}/server/api"


def rota_dspace(url):
    """Identifica URL de item ou handle DSpace 7 e devolve `{"api", "uuid", "handle"}` ou `None`."""
    api = _raiz_api_dspace(url)
    if api is None:
        return None
    partes = urlsplit(url)
    m = _RE_ITEM.match(partes.path) or _RE_ENTIDADE.match(partes.path)
    if m:
        return {"api": api, "uuid": m.group(1).lower(), "handle": None}
    m = _RE_HANDLE.match(partes.path)
    if m:
        # TODO(verificar): pid/find aceita handle nu prefix/suffix (contrato diz apenas "a handle or DOI")
        return {"api": api, "uuid": None, "handle": m.group(1)}
    return None


def rota_bitstream_dspace(url):
    """Identifica URL `/bitstreams/<uuid>/download` do DSpace 7 e devolve `{"api", "bitstream"}` ou `None`."""
    api = _raiz_api_dspace(url)
    if api is None:
        return None
    m = _RE_BITSTREAM.match(urlsplit(url).path)
    if m:
        return {"api": api, "bitstream": m.group(1).lower()}
    return None


def uuid_do_item_api(url, api):
    """Extrai o UUID em minúsculas quando `url` é `{api}/core/items/<uuid>[/]`."""
    if not isinstance(url, str) or not isinstance(api, str):
        return None
    prefixo = f"{api}/core/items/"
    if not url.startswith(prefixo):
        return None
    resto = url[len(prefixo):]
    if resto.endswith("/"):
        resto = resto[:-1]
    return resto.lower() if _RE_UUID.fullmatch(resto) else None


def href_bitstreams_original(dados, api):
    """Devolve o `href` de bitstreams do primeiro bundle `ORIGINAL` se válido e no mesmo `api`."""
    if not isinstance(dados, dict) or not isinstance(api, str):
        return None
    emb = dados.get("_embedded")
    bundles = emb.get("bundles") if isinstance(emb, dict) else None
    if not isinstance(bundles, list):
        return None
    prefixo = api + "/"
    for bundle in bundles:
        if not isinstance(bundle, dict):
            continue
        if bundle.get("name") == "ORIGINAL":
            links = bundle.get("_links")
            bs = links.get("bitstreams") if isinstance(links, dict) else None
            href = bs.get("href") if isinstance(bs, dict) else None
            return href if isinstance(href, str) and href.startswith(prefixo) else None
    return None


def href_pdf(dados, api, max_bytes):
    """Devolve o `href` de conteúdo do primeiro bitstream PDF dentro de `max_bytes` e no mesmo `api`."""
    if not isinstance(dados, dict) or not isinstance(api, str):
        return None
    emb = dados.get("_embedded")
    bitstreams = emb.get("bitstreams") if isinstance(emb, dict) else None
    if not isinstance(bitstreams, list):
        return None
    prefixo = api + "/"
    for bit in bitstreams:
        if not isinstance(bit, dict):
            continue
        nome = bit.get("name")
        tamanho = bit.get("sizeBytes")
        links = bit.get("_links")
        conteudo = links.get("content") if isinstance(links, dict) else None
        href = conteudo.get("href") if isinstance(conteudo, dict) else None
        if (
            isinstance(nome, str)
            and nome.lower().endswith(".pdf")
            and not isinstance(tamanho, bool)
            and isinstance(tamanho, int)
            and 0 < tamanho <= max_bytes
            and isinstance(href, str)
            and href.startswith(prefixo)
        ):
            return href
    return None
