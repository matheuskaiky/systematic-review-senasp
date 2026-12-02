"""Texto aberto pelo DOI: OpenAlex (melhor local aberto), Unpaywall (melhor local aberto) e Semantic Scholar (PDF aberto).
Cada adaptador devolve no maximo um local {"pdf_url", "licenca", "versao", "pagina"} e o registro da chamada; um DOI
invalido nao gera chamada; 404 e "nao encontrado"; 429 e cota. Nenhum teste abre conexao."""
import json

import pytest

from adaptadores import texto_aberto_openalex as TO, texto_aberto_semantic_scholar as TS, texto_aberto_unpaywall as TU
from adaptadores.texto_aberto_openalex import TextoAbertoOpenAlex
from adaptadores.texto_aberto_semantic_scholar import TextoAbertoSemanticScholar
from adaptadores.texto_aberto_unpaywall import TextoAbertoUnpaywall
from dominio import portas

UA = "Pesquisa/1.0"
EMAIL = "pesquisa@exemplo.org"
CHAVE = "chave-secreta-123"
DOI = "10.1234/abc.5"


class _Resp:
    def __init__(self, texto):
        self.text, self.content = texto, texto.encode()


def _chamar(monkeypatch, modulo, texto=None, erro=None, http_status=200):
    visto = {"n": 0}

    def falso(metodo, url, **kw):
        visto["n"] += 1
        visto.update(metodo=metodo, url=url, **kw)
        return {"resp": _Resp(texto) if texto is not None else None, "http_status": http_status, "latencia_ms": 5,
                "tentativas": 1, "erro": erro, "latencia_total_ms": 5, "historico": [], "corpo_erro": None}
    monkeypatch.setattr(modulo, "chamar", falso)
    return visto


ADAPTADORES = [
    (TextoAbertoOpenAlex, TO, (UA, CHAVE), "openalex"),
    (TextoAbertoUnpaywall, TU, (UA, EMAIL), "unpaywall"),
    (TextoAbertoSemanticScholar, TS, (UA, CHAVE), "semantic_scholar"),
]


def test_porta_declarada():
    import inspect
    import typing
    from dominio.modelos import RegistroChamada
    dicas = typing.get_type_hints(portas.FonteTextoAbertoPorDoi)
    assert dicas.get("nome") is str
    a = typing.get_type_hints(portas.FonteTextoAbertoPorDoi.buscar_por_doi)
    assert list(inspect.signature(portas.FonteTextoAbertoPorDoi.buscar_por_doi).parameters) == ["self", "doi"]
    assert a["doi"] is str and a["return"] == tuple[typing.Optional[dict], typing.Optional[RegistroChamada]]


@pytest.mark.parametrize("classe, modulo, args, nome", ADAPTADORES)
def test_nomes(classe, modulo, args, nome):
    assert classe(*args).nome == nome


# ---------------------------------------------------------------- pedidos exatos
def test_pedido_openalex(monkeypatch):
    visto = _chamar(monkeypatch, TO, json.dumps({"best_oa_location": None}))
    local, reg = TextoAbertoOpenAlex(UA, CHAVE).buscar_por_doi("https://doi.org/10.1234/ABC.5")
    assert visto["n"] == 1 and visto["metodo"] == "GET" and visto["url"] == f"https://api.openalex.org/works/doi:{DOI}"
    assert visto["params"] == {"select": "best_oa_location", "api_key": CHAVE}
    assert visto["headers"] == {"User-Agent": UA} and visto["timeout"] == 30
    assert reg.provedor == "openalex" and reg.operacao == "buscar_texto_aberto" and reg.parametros == {"doi": DOI}
    assert local is None and reg.erro is None and reg.extras["sem_local_aberto"] is True


def test_pedido_unpaywall(monkeypatch):
    visto = _chamar(monkeypatch, TU, json.dumps({"doi": DOI, "best_oa_location": None}))
    local, reg = TextoAbertoUnpaywall(UA, EMAIL).buscar_por_doi(DOI)
    assert visto["url"] == f"https://api.unpaywall.org/v2/{DOI}" and visto["params"] == {"email": EMAIL}
    assert visto["headers"] == {"User-Agent": UA} and visto["timeout"] == 30
    assert reg.provedor == "unpaywall" and reg.parametros == {"doi": DOI} and local is None


def test_pedido_semantic_scholar(monkeypatch):
    visto = _chamar(monkeypatch, TS, json.dumps({"paperId": "x", "openAccessPdf": None}))
    local, reg = TextoAbertoSemanticScholar(UA, CHAVE).buscar_por_doi(DOI)
    assert visto["url"] == f"https://api.semanticscholar.org/graph/v1/paper/DOI:{DOI}"
    assert visto["params"] == {"fields": "openAccessPdf"}
    assert visto["headers"] == {"User-Agent": UA, "x-api-key": CHAVE} and visto["timeout"] == 30
    assert reg.provedor == "semantic_scholar" and reg.parametros == {"doi": DOI} and local is None


@pytest.mark.parametrize("chave", [None, "", "   "])
def test_sem_chave(monkeypatch, chave):
    v1 = _chamar(monkeypatch, TO, json.dumps({}))
    TextoAbertoOpenAlex(UA, chave).buscar_por_doi(DOI)
    assert "api_key" not in v1["params"]
    v2 = _chamar(monkeypatch, TS, json.dumps({}))
    TextoAbertoSemanticScholar(UA, chave).buscar_por_doi(DOI)
    assert v2["headers"] == {"User-Agent": UA}


@pytest.mark.parametrize("email", [None, "", "   ", 5])
def test_unpaywall_sem_email_nao_chama(monkeypatch, email):
    visto = _chamar(monkeypatch, TU, "{}")
    assert TextoAbertoUnpaywall(UA, email).buscar_por_doi(DOI) == (None, None) and visto["n"] == 0


@pytest.mark.parametrize("classe, modulo, args, nome", ADAPTADORES)
@pytest.mark.parametrize("doi", ["", "   ", None, 5, "nao-e-doi", "10.1/x", ["10.1234/abc"]])
def test_doi_invalido_nao_chama(monkeypatch, classe, modulo, args, nome, doi):
    visto = _chamar(monkeypatch, modulo, "{}")
    assert classe(*args).buscar_por_doi(doi) == (None, None) and visto["n"] == 0


# ---------------------------------------------------------------- leitura das respostas
LOCAL = {"pdf_url": "https://repo.exemplo.br/a.pdf", "licenca": "cc-by", "versao": "publishedVersion",
         "pagina": "https://repo.exemplo.br/a"}


@pytest.mark.parametrize("classe, modulo, args, corpo, esperado", [
    (TextoAbertoOpenAlex, TO, (UA, CHAVE),
     {"best_oa_location": {"pdf_url": "https://repo.exemplo.br/a.pdf", "license": "cc-by", "version": "publishedVersion",
                           "landing_page_url": "https://repo.exemplo.br/a"}}, LOCAL),
    (TextoAbertoUnpaywall, TU, (UA, EMAIL),
     {"best_oa_location": {"url_for_pdf": "https://repo.exemplo.br/a.pdf", "license": "cc-by", "version": "publishedVersion",
                           "url_for_landing_page": "https://repo.exemplo.br/a"}}, LOCAL),
    (TextoAbertoSemanticScholar, TS, (UA, CHAVE),
     {"openAccessPdf": {"url": "https://repo.exemplo.br/a.pdf", "license": "cc-by", "status": "GREEN"}},
     {"pdf_url": "https://repo.exemplo.br/a.pdf", "licenca": "cc-by", "versao": None, "pagina": None}),
])
def test_local_aberto_lido(monkeypatch, classe, modulo, args, corpo, esperado):
    _chamar(monkeypatch, modulo, json.dumps(corpo))
    local, reg = classe(*args).buscar_por_doi(DOI)
    assert local == esperado and reg.erro is None and "sem_local_aberto" not in reg.extras


@pytest.mark.parametrize("classe, modulo, args, chave_local, chave_pdf", [
    (TextoAbertoOpenAlex, TO, (UA, CHAVE), "best_oa_location", "pdf_url"),
    (TextoAbertoUnpaywall, TU, (UA, EMAIL), "best_oa_location", "url_for_pdf"),
    (TextoAbertoSemanticScholar, TS, (UA, CHAVE), "openAccessPdf", "url"),
])
@pytest.mark.parametrize("valor_pdf, pdf_esperado", [
    ("https://x.br/a.pdf", "https://x.br/a.pdf"), ("http://x.br/a.pdf", "http://x.br/a.pdf"),
    ("ftp://x.br/a.pdf", None), ("javascript:alert(1)", None), ("", None), ("   ", None), (None, None), (5, None),
    (["https://x.br/a.pdf"], None), ("/relativo.pdf", None),
])
def test_url_do_pdf_so_http(monkeypatch, classe, modulo, args, chave_local, chave_pdf, valor_pdf, pdf_esperado):
    _chamar(monkeypatch, modulo, json.dumps({chave_local: {chave_pdf: valor_pdf}}))
    local, reg = classe(*args).buscar_por_doi(DOI)
    if pdf_esperado is None:
        assert local is None and reg.extras["sem_local_aberto"] is True        # sem PDF utilizavel: nenhum local
    else:
        assert local["pdf_url"] == pdf_esperado


@pytest.mark.parametrize("classe, modulo, args, chave_local, extra", [
    (TextoAbertoOpenAlex, TO, (UA, CHAVE), "best_oa_location", {"pdf_url": "https://x.br/a.pdf"}),
    (TextoAbertoUnpaywall, TU, (UA, EMAIL), "best_oa_location", {"url_for_pdf": "https://x.br/a.pdf"}),
    (TextoAbertoSemanticScholar, TS, (UA, CHAVE), "openAccessPdf", {"url": "https://x.br/a.pdf"}),
])
@pytest.mark.parametrize("licenca, esperada", [("cc-by", "cc-by"), ("", None), ("  ", None), (None, None), (5, None), (["x"], None)])
def test_licenca_so_texto(monkeypatch, classe, modulo, args, chave_local, extra, licenca, esperada):
    _chamar(monkeypatch, modulo, json.dumps({chave_local: {**extra, "license": licenca}}))
    assert classe(*args).buscar_por_doi(DOI)[0]["licenca"] == esperada


@pytest.mark.parametrize("classe, modulo, args, chave_local", [
    (TextoAbertoOpenAlex, TO, (UA, CHAVE), "best_oa_location"), (TextoAbertoUnpaywall, TU, (UA, EMAIL), "best_oa_location"),
    (TextoAbertoSemanticScholar, TS, (UA, CHAVE), "openAccessPdf")])
@pytest.mark.parametrize("valor", [None, "x", 5, [], [{"pdf_url": "https://x.br/a.pdf"}]])
def test_local_que_nao_e_objeto(monkeypatch, classe, modulo, args, chave_local, valor):
    _chamar(monkeypatch, modulo, json.dumps({chave_local: valor}))
    local, reg = classe(*args).buscar_por_doi(DOI)
    assert local is None and reg.erro is None and reg.extras["sem_local_aberto"] is True


@pytest.mark.parametrize("classe, modulo, args, nome", ADAPTADORES)
@pytest.mark.parametrize("texto", ["nao e json", "[]", "null", "5", '"x"'])
def test_corpo_invalido(monkeypatch, classe, modulo, args, nome, texto):
    _chamar(monkeypatch, modulo, texto)
    local, reg = classe(*args).buscar_por_doi(DOI)
    assert local is None and reg.erro == "resposta_inesperada: corpo_invalido"


@pytest.mark.parametrize("classe, modulo, args, nome", ADAPTADORES)
def test_404_429_e_rede(monkeypatch, classe, modulo, args, nome):
    _chamar(monkeypatch, modulo, '{"error": "x"}', erro="HTTP 404", http_status=404)
    local, reg = classe(*args).buscar_por_doi(DOI)
    assert local is None and reg.erro == "HTTP 404" and reg.extras["nao_encontrado"] is True and "cota_esgotada" not in reg.extras
    _chamar(monkeypatch, modulo, '{"x": 1}', erro="HTTP 429", http_status=429)
    local, reg = classe(*args).buscar_por_doi(DOI)
    assert local is None and reg.extras["cota_esgotada"] is True and "nao_encontrado" not in reg.extras
    _chamar(monkeypatch, modulo, None, erro="ConnectionError", http_status=None)
    local, reg = classe(*args).buscar_por_doi(DOI)
    assert local is None and reg.erro == "ConnectionError" and reg.raw is None


@pytest.mark.parametrize("classe, modulo, args, nome", ADAPTADORES)
def test_registro_completo(monkeypatch, classe, modulo, args, nome):
    visto = _chamar(monkeypatch, modulo, "{}")
    _, reg = classe(*args).buscar_por_doi(DOI)
    assert visto["n"] == 1 and reg.requisitado_em and reg.http_status == 200 and reg.latencia_ms == 5 and reg.tentativas == 1
    assert reg.extras["latencia_total_ms"] == 5 and reg.extras["historico"] == [] and reg.raw == b"{}"


@pytest.mark.parametrize("classe, modulo", [(TextoAbertoOpenAlex, TO), (TextoAbertoSemanticScholar, TS)])
def test_chave_ecoada_e_mascarada(monkeypatch, classe, modulo):
    _chamar(monkeypatch, modulo, json.dumps({"x": CHAVE, "best_oa_location": {"pdf_url": f"https://x.br/{CHAVE}.pdf"},
                                             "openAccessPdf": {"url": f"https://x.br/{CHAVE}.pdf"}}))
    local, reg = classe(UA, CHAVE).buscar_por_doi(DOI)
    assert CHAVE.encode() not in reg.raw and CHAVE not in json.dumps(reg.parametros) and CHAVE not in json.dumps(local)


def test_email_nao_vai_para_o_registro(monkeypatch):
    _chamar(monkeypatch, TU, "{}")
    _, reg = TextoAbertoUnpaywall(UA, EMAIL).buscar_por_doi(DOI)
    assert EMAIL not in json.dumps(reg.parametros)


def test_avisos_de_conferencia():
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1]
    assert ("# TODO(verificar): endpoint /v2/{doi}, parametro email e campos de best_oa_location na documentação do Unpaywall"
            in (raiz / "adaptadores/texto_aberto_unpaywall.py").read_text(encoding="utf-8"))
    assert ("# TODO(verificar): caminho /graph/v1/paper/DOI:{doi}, campo openAccessPdf e cabeçalho x-api-key na documentação do Semantic Scholar"
            in (raiz / "adaptadores/texto_aberto_semantic_scholar.py").read_text(encoding="utf-8"))



# ---------------------------------------------------------------- respostas a pre-revisao (decisoes do cto)
@pytest.mark.parametrize("classe, modulo, args, nome", ADAPTADORES)
@pytest.mark.parametrize("doi, trecho", [
    ("10.1234/a;b<c>", "10.1234/a%3Bb%3Cc%3E"),          # caracteres de DOI SICI vao codificados no caminho
    ("10.1234/a%2Fb", "10.1234/a%252fb"),                 # o DOI vem em minusculas
    ("10.1234/abc", "10.1234/abc"),
])
def test_doi_codificado_no_caminho(monkeypatch, classe, modulo, args, nome, doi, trecho):
    visto = _chamar(monkeypatch, modulo, "{}")
    classe(*args).buscar_por_doi(doi)
    assert visto["url"].endswith(trecho)


@pytest.mark.parametrize("classe, modulo, args, nome", ADAPTADORES)
@pytest.mark.parametrize("doi", ["10.1234/a?b", "10.1234/a#b", "10.1234/../x", "10.1234/./x", "10.1234/a/../b", "10.1234/x/../../y"])
def test_doi_que_muda_o_endereco_nao_chama(monkeypatch, classe, modulo, args, nome, doi):
    visto = _chamar(monkeypatch, modulo, "{}")
    assert classe(*args).buscar_por_doi(doi) == (None, None) and visto["n"] == 0


@pytest.mark.parametrize("classe, modulo, args, chave_local, campos", [
    (TextoAbertoOpenAlex, TO, (UA, CHAVE), "best_oa_location", ("pdf_url", "landing_page_url", "license", "version")),
    (TextoAbertoUnpaywall, TU, (UA, EMAIL), "best_oa_location", ("url_for_pdf", "url_for_landing_page", "license", "version")),
])
@pytest.mark.parametrize("pagina, pagina_esp, versao, versao_esp", [
    ("https://x.br/p", "https://x.br/p", "publishedVersion", "publishedVersion"),
    ("ftp://x.br/p", None, 5, None), ("", None, "", None), ("  https://x.br/p  ", "https://x.br/p", "  v1 ", "v1"),
    ("https://", None, ["v"], None), (None, None, None, None),
])
def test_pagina_e_versao(monkeypatch, classe, modulo, args, chave_local, campos, pagina, pagina_esp, versao, versao_esp):
    pdf, pag, lic, ver = campos
    _chamar(monkeypatch, modulo, json.dumps({chave_local: {pdf: "https://x.br/a.pdf", pag: pagina, ver: versao}}))
    local = classe(*args).buscar_por_doi(DOI)[0]
    assert local["pagina"] == pagina_esp and local["versao"] == versao_esp


@pytest.mark.parametrize("classe, modulo, args, chave_local, chave_pdf", [
    (TextoAbertoOpenAlex, TO, (UA, CHAVE), "best_oa_location", "pdf_url"),
    (TextoAbertoUnpaywall, TU, (UA, EMAIL), "best_oa_location", "url_for_pdf"),
    (TextoAbertoSemanticScholar, TS, (UA, CHAVE), "openAccessPdf", "url"),
])
@pytest.mark.parametrize("valor, esperado", [
    ("HTTPS://X.BR/A.PDF", "HTTPS://X.BR/A.PDF"), ("  https://x.br/a.pdf ", "https://x.br/a.pdf"),
    ("https://", None), ("http://", None), ("https:///a.pdf", None), ("https://x.br", "https://x.br"),
])
def test_url_do_pdf_aparada_e_com_servidor(monkeypatch, classe, modulo, args, chave_local, chave_pdf, valor, esperado):
    _chamar(monkeypatch, modulo, json.dumps({chave_local: {chave_pdf: valor}}))
    local = classe(*args).buscar_por_doi(DOI)[0]
    assert (local["pdf_url"] if local else None) == esperado


@pytest.mark.parametrize("classe, modulo, args, chave_local, extra", [
    (TextoAbertoOpenAlex, TO, (UA, CHAVE), "best_oa_location", {"pdf_url": "https://x.br/a.pdf"}),
    (TextoAbertoSemanticScholar, TS, (UA, CHAVE), "openAccessPdf", {"url": "https://x.br/a.pdf"}),
])
def test_licenca_aparada(monkeypatch, classe, modulo, args, chave_local, extra):
    _chamar(monkeypatch, modulo, json.dumps({chave_local: {**extra, "license": "  cc-by "}}))
    assert classe(*args).buscar_por_doi(DOI)[0]["licenca"] == "cc-by"


def test_email_aparado_no_pedido(monkeypatch):
    visto = _chamar(monkeypatch, TU, "{}")
    TextoAbertoUnpaywall(UA, "  " + EMAIL + " ").buscar_por_doi(DOI)
    assert visto["params"] == {"email": EMAIL}


def test_email_mascarado_no_erro_no_historico_e_no_corpo(monkeypatch):
    def falso(metodo, url, **kw):
        return {"resp": _Resp(json.dumps({"email": EMAIL, "best_oa_location": None})), "http_status": 500, "latencia_ms": 5,
                "tentativas": 2, "erro": f"ConnectionError('{url}?email={EMAIL}')", "latencia_total_ms": 5,
                "historico": [{"tentativa": 1, "http_status": None, "latencia_ms": 5, "erro": f"timeout email={EMAIL}", "espera_s": 1}],
                "corpo_erro": None}
    monkeypatch.setattr(TU, "chamar", falso)
    local, reg = TextoAbertoUnpaywall(UA, EMAIL).buscar_por_doi(DOI)
    tudo = json.dumps({"erro": reg.erro, "extras": reg.extras, "parametros": reg.parametros}) + reg.raw.decode()
    assert EMAIL not in tudo and "***" in reg.erro and "***" in reg.extras["historico"][0]["erro"] and local is None


# ---------------------------------------------------------------- retrabalho R1
@pytest.mark.parametrize("classe, modulo, args, chave_local, chave_pdf", [
    (TextoAbertoOpenAlex, TO, (UA, CHAVE), "best_oa_location", "pdf_url"),
    (TextoAbertoUnpaywall, TU, (UA, EMAIL), "best_oa_location", "url_for_pdf"),
    (TextoAbertoSemanticScholar, TS, (UA, CHAVE), "openAccessPdf", "url"),
])
@pytest.mark.parametrize("valor", ["http://[", "https://[::1", "http://]x", "https://x.br:99999/a.pdf", "https://x.br:abc/a.pdf",
                                   "https://[zz::1]/a.pdf"])
def test_url_malformada_e_descartada(monkeypatch, classe, modulo, args, chave_local, chave_pdf, valor):
    _chamar(monkeypatch, modulo, json.dumps({chave_local: {chave_pdf: valor}}))
    local, reg = classe(*args).buscar_por_doi(DOI)
    assert local is None and reg.erro is None and reg.extras["sem_local_aberto"] is True


@pytest.mark.parametrize("classe, modulo, args, chave_local, chave_pdf", [
    (TextoAbertoOpenAlex, TO, (UA, CHAVE), "best_oa_location", "pdf_url"),
    (TextoAbertoUnpaywall, TU, (UA, EMAIL), "best_oa_location", "url_for_pdf"),
    (TextoAbertoSemanticScholar, TS, (UA, CHAVE), "openAccessPdf", "url"),
])
def test_regras_comuns_num_modulo_so(monkeypatch, classe, modulo, args, chave_local, chave_pdf):
    from adaptadores import texto_aberto_comum as C
    monkeypatch.setattr(C, "url_http", lambda valor: "https://trocada.br/x.pdf")
    monkeypatch.setattr(C, "texto_aparado", lambda valor: "TROCADO")
    _chamar(monkeypatch, modulo, json.dumps({chave_local: {chave_pdf: "https://x.br/a.pdf", "license": "cc-by"}}))
    local = classe(*args).buscar_por_doi(DOI)[0]
    assert local["pdf_url"] == "https://trocada.br/x.pdf" and local["licenca"] == "TROCADO"
