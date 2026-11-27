"""Rota DSpace 7 para o texto completo: quando a pagina do repositorio nao traz o texto nem o PDF nos metadados (a
interface do DSpace 7 monta a pagina no navegador), a API REST publica do repositorio da os arquivos do item."""
import json

import pytest

from adaptadores.bruto_local import BrutoLocal
from adaptadores.extrator_html_secoes import ExtratorHtmlSecoes
from adaptadores.extrator_paginas import ExtratorPaginas
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import matriz as AM
from apoio_pdf import pdf_com_paginas
from dominio.documentos_dspace import href_bitstreams_original, href_pdf, rota_dspace, uuid_do_item_api
from dominio.modelos import ArquivoBaixado, RegistroChamada
from dominio.servicos import hash_chave

U = "f78f0865-438c-4bbe-9f4d-637619ee5d0c"
API = "https://repo.exemplo.br/server/api"
PDF = pdf_com_paginas(["Texto completo do trabalho sobre policiamento.", "Segunda pagina."])
CASCA = b"<html><head><title>DSpace</title></head><body><ds-app></ds-app></body></html>"   # sem texto e sem metadados


# ====================== rota_dspace ======================

@pytest.mark.parametrize("url, esperado", [
    (f"https://repo.exemplo.br/items/{U}", {"api": API, "uuid": U, "handle": None}),
    (f"https://repo.exemplo.br/items/{U.upper()}", {"api": API, "uuid": U, "handle": None}),
    (f"https://repo.exemplo.br/items/{U}/", {"api": API, "uuid": U, "handle": None}),
    (f"https://repo.exemplo.br/items/{U}/full", {"api": API, "uuid": U, "handle": None}),
    (f"https://repo.exemplo.br/items/{U}?x=1#y", {"api": API, "uuid": U, "handle": None}),
    (f"https://repo.exemplo.br/entities/publication/{U}", {"api": API, "uuid": U, "handle": None}),
    (f"https://repo.exemplo.br/entities/orgunit/{U}", {"api": API, "uuid": U, "handle": None}),
    ("https://repo.exemplo.br/handle/123456789/272974", {"api": API, "uuid": None, "handle": "123456789/272974"}),
    ("https://repo.exemplo.br/handle/123456789/272974/", {"api": API, "uuid": None, "handle": "123456789/272974"}),
    ("https://repo.exemplo.br/handle/123456789/272974?show=full", {"api": API, "uuid": None, "handle": "123456789/272974"}),
    ("https://repo.exemplo.br/handle/10438.1/55", {"api": API, "uuid": None, "handle": "10438.1/55"}),
    ("http://repo.exemplo.br:8080/handle/1/2", {"api": "http://repo.exemplo.br:8080/server/api", "uuid": None, "handle": "1/2"}),
])
def test_rota_dspace_reconhece(url, esperado):
    assert rota_dspace(url) == esperado


@pytest.mark.parametrize("url", [
    "https://repo.exemplo.br/jspui/handle/123456789/1",       # DSpace 6: ja traz citation_pdf_url
    "https://repo.exemplo.br/xmlui/handle/123456789/1",
    "https://repo.exemplo.br/handle/abc/1", "https://repo.exemplo.br/handle/123", "https://repo.exemplo.br/handle/1/2/3",
    "https://repo.exemplo.br/handle//2",
    "https://repo.exemplo.br/items/nao-e-uuid", f"https://repo.exemplo.br/items/{U}/bitstreams",
    f"https://repo.exemplo.br/items/{U[:-1]}", f"https://repo.exemplo.br/items/{U}0",
    f"https://repo.exemplo.br/entities/{U}", f"https://repo.exemplo.br/entities/Publication/{U}",
    f"ftp://repo.exemplo.br/items/{U}", f"repo.exemplo.br/items/{U}", f"https:///items/{U}",
    "", "   ", None, 5, b"https://x/handle/1/2",
    f"https://[quebrado/items/{U}", "https://[::1/handle/1/2",                 # urlsplit levanta ValueError
    f"https://@/items/{U}", f"https://:443/items/{U}", f"https://usuario:senha@repo.exemplo.br/items/{U}",
    f"https://usuario@repo.exemplo.br/handle/1/2", f"https://repo.exemplo.br:99999/items/{U}",
    f"https://repo.exemplo.br:abc/items/{U}", f"https://repo.exemplo.br:/items/{U}",
])
def test_rota_dspace_recusa(url):
    assert rota_dspace(url) is None


@pytest.mark.parametrize("url, api", [
    (f"https://REPO.Exemplo.BR/items/{U}", API),                                     # host em minusculas
    (f"https://repo.exemplo.br:443/items/{U}", "https://repo.exemplo.br:443/server/api"),
    (f"http://[2001:db8::1]:8080/items/{U}", "http://[2001:db8::1]:8080/server/api"),
])
def test_rota_dspace_monta_a_api_so_com_host_e_porta(url, api):
    assert rota_dspace(url)["api"] == api


# ====================== uuid_do_item_api ======================

@pytest.mark.parametrize("url, esperado", [
    (f"{API}/core/items/{U}", U), (f"{API}/core/items/{U.upper()}", U), (f"{API}/core/items/{U}/", U),
    (f"{API}/core/communities/{U}", None), (f"{API}/core/collections/{U}", None),
    (f"https://outro.br/server/api/core/items/{U}", None), (f"{API}/core/items/nao-uuid", None),
    (f"{API}/core/items/{U}/bundles", None), (f"{API}/pid/find?id=1/2", None), ("", None), (None, None),
])
def test_uuid_do_item_api(url, esperado):
    assert uuid_do_item_api(url, API) == esperado


# ====================== href_bitstreams_original ======================

def _bundles(*itens):
    return {"_embedded": {"bundles": list(itens)}}


def _bundle(nome, href):
    return {"name": nome, "_links": {"bitstreams": {"href": href}}}


@pytest.mark.parametrize("dados, esperado", [
    (_bundles(_bundle("ORIGINAL", f"{API}/core/bundles/b1/bitstreams")), f"{API}/core/bundles/b1/bitstreams"),
    (_bundles(_bundle("THUMBNAIL", f"{API}/core/bundles/t/bitstreams"), _bundle("ORIGINAL", f"{API}/core/bundles/b1/bitstreams")),
     f"{API}/core/bundles/b1/bitstreams"),
    (_bundles(_bundle("ORIGINAL", f"{API}/core/bundles/b1/bitstreams"), _bundle("ORIGINAL", f"{API}/core/bundles/b2/bitstreams")),
     f"{API}/core/bundles/b1/bitstreams"),                                           # o primeiro, na ordem da resposta
    (_bundles(_bundle("original", f"{API}/core/bundles/b1/bitstreams")), None),          # nome exato
    (_bundles(_bundle("ORIGINAL", "https://outro.br/server/api/core/bundles/b1/bitstreams")), None),   # outro servidor
    (_bundles(_bundle("ORIGINAL", f"{API}x/core/bundles/b1")), None),
    (_bundles(_bundle("ORIGINAL", None)), None), (_bundles(_bundle("ORIGINAL", 5)), None),
    (_bundles({"name": "ORIGINAL"}), None), (_bundles({"name": "ORIGINAL", "_links": []}), None),
    (_bundles(_bundle("LICENSE", f"{API}/core/bundles/l/bitstreams")), None), (_bundles(), None),
    ({"_embedded": {"bundles": "x"}}, None), ({"_embedded": []}, None), ({}, None), ([], None), (None, None), ("x", None),
    (_bundles(None, "x", _bundle("ORIGINAL", f"{API}/core/bundles/b1/bitstreams")), f"{API}/core/bundles/b1/bitstreams"),
])
def test_href_bitstreams_original(dados, esperado):
    assert href_bitstreams_original(dados, API) == esperado


# ====================== href_pdf ======================

def _bits(*itens):
    return {"_embedded": {"bitstreams": list(itens)}}


def _bit(nome, tamanho, href):
    return {"name": nome, "sizeBytes": tamanho, "_links": {"content": {"href": href}}}


C1, C2 = f"{API}/core/bitstreams/c1/content", f"{API}/core/bitstreams/c2/content"


@pytest.mark.parametrize("dados, esperado", [
    (_bits(_bit("artigo.pdf", 1000, C1)), C1),
    (_bits(_bit("ARTIGO.PDF", 1000, C1)), C1),
    (_bits(_bit("dados.xlsx", 1000, C1), _bit("artigo.pdf", 1000, C2)), C2),
    (_bits(_bit("a.pdf", 1000, C1), _bit("b.pdf", 1000, C2)), C1),                       # o primeiro, na ordem da resposta
    (_bits(_bit("a.pdf", 10_000_000, C1)), C1), (_bits(_bit("a.pdf", 10_000_001, C1)), None),   # limite inclusivo
    (_bits(_bit("a.pdf", 0, C1)), None), (_bits(_bit("a.pdf", -1, C1)), None), (_bits(_bit("a.pdf", True, C1)), None),
    (_bits(_bit("a.pdf", "1000", C1)), None), (_bits(_bit("a.pdf", 1.5, C1)), None), (_bits(_bit("a.pdf", None, C1)), None),
    (_bits({"name": "a.pdf", "_links": {"content": {"href": C1}}}), None),             # sem sizeBytes
    (_bits(_bit("a.pdf.txt", 1000, C1)), None), (_bits(_bit("apdf", 1000, C1)), None), (_bits(_bit(None, 1000, C1)), None),
    (_bits(_bit("a.pdf", 1000, "https://outro.br/server/api/core/bitstreams/c1/content")), None),
    (_bits(_bit("a.pdf", 1000, None)), None), (_bits({"name": "a.pdf", "sizeBytes": 1000}), None),
    (_bits(_bit("a.pdf", 10_000_001, C1), _bit("b.pdf", 2000, C2)), C2),
    (_bits(None, 5, _bit("a.pdf", 1000, C1)), C1),
    (_bits(), None), ({"_embedded": {"bitstreams": {}}}, None), ({}, None), (None, None), ([], None),
])
def test_href_pdf(dados, esperado):
    assert href_pdf(dados, API, 10_000_000) == esperado


# ====================== pipeline: obter_documentos ======================

class FetcherComRedirecionamento:
    """Baixador falso: `respostas[url] = (status, tipo, conteudo, truncado, erro[, url_final])`."""
    nome = "falso"

    def __init__(self, respostas):
        self.respostas, self.pedidos = respostas, []

    def baixar(self, url):
        self.pedidos.append(url)
        status, ctype, conteudo, truncado, erro, *final = self.respostas[url]
        reg = RegistroChamada(provedor="falso", operacao="baixar", parametros={"url": url}, requisitado_em="t",
                              http_status=status, erro=erro, raw=conteudo or None, raw_ext="bin")
        return ArquivoBaixado(final[0] if final else url, status, ctype, conteudo, truncado, reg)


@pytest.fixture
def amb(tmp_path):
    repo = RepositorioSQLite(tmp_path / "b.db")
    repo._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="A", link=f"https://repo.exemplo.br/items/{U}")
    repo._inserir("artigos", artigo_id=2, chave_dedup="k2", titulo="B", link="https://repo.exemplo.br/handle/123456789/9")
    repo.conn.commit()
    yield repo, BrutoLocal(tmp_path / "raw")
    repo.conn.close()


def _obter(amb, respostas, link, artigo_id=1, **k):
    repo, bruto = amb
    f = FetcherComRedirecionamento(respostas)
    run = repo.iniciar_execucao("matriz-buscar-documentos", "h", "{}", None)
    r = AM.obter_documentos(repo, bruto, f, ExtratorPaginas(), ExtratorHtmlSecoes(), run,
                            [{"artigo_id": artigo_id, "link": link}], dormir=lambda s: None, **k)
    return r, f


def _json(d):
    return (200, "application/json", json.dumps(d).encode(), False, None)


PAG = (200, "text/html", CASCA, False, None)
BUNDLES = f"{API}/core/items/{U}/bundles"
BITS = f"{API}/core/bundles/b1/bitstreams"
OK_BUNDLES = _json(_bundles(_bundle("ORIGINAL", BITS)))
OK_BITS = _json(_bits(_bit("artigo.pdf", len(PDF), C1)))
OK_PDF = (200, "application/pdf", PDF, False, None)


def test_item_por_uuid_ate_o_pdf(amb):
    link = f"https://repo.exemplo.br/items/{U}"
    r, f = _obter(amb, {link: PAG, BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: OK_PDF}, link)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}]
    assert f.pedidos == [link, BUNDLES, BITS, C1]
    d = amb[0].documento_do_artigo(1)
    assert (d["formato"], d["origem"], d["url"]) == ("pdf", "download", C1)
    chamadas = [dict(x) for x in amb[0].conn.execute("SELECT etapa, alvo_id, chave_idempotencia FROM chamadas ORDER BY chamada_id")]
    assert [c["chave_idempotencia"] for c in chamadas] == [hash_chave(AM.ETAPA_DOCUMENTO, "falso", 1, u) for u in f.pedidos]
    assert all((c["etapa"], c["alvo_id"]) == ("matriz_documento", "1") for c in chamadas)
    assert d["chamada_id"] == amb[0].conn.execute("SELECT max(chamada_id) FROM chamadas").fetchone()[0]


def test_item_por_handle_resolve_pelo_pid(amb):
    link = "https://repo.exemplo.br/handle/123456789/9"
    pid = f"{API}/pid/find?id=123456789/9"
    item = f"{API}/core/items/{U}"
    r, f = _obter(amb, {link: PAG, pid: (200, "application/json", b"{}", False, None, item),
                        BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: OK_PDF}, link, artigo_id=2)
    assert r == [{"artigo_id": 2, "situacao": "pdf"}] and f.pedidos == [link, pid, BUNDLES, BITS, C1]
    chaves = [x[0] for x in amb[0].conn.execute("SELECT chave_idempotencia FROM chamadas ORDER BY chamada_id")]
    assert chaves == [hash_chave(AM.ETAPA_DOCUMENTO, "falso", 2, u) for u in f.pedidos]


def test_a_rota_usa_o_endereco_final_da_pagina(amb):
    link = "https://doi.org/10.1/x"
    final = f"https://repo.exemplo.br/items/{U}"
    r, f = _obter(amb, {link: (200, "text/html", CASCA, False, None, final),
                        BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: OK_PDF}, link)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos[1] == BUNDLES


@pytest.mark.parametrize("respostas_extra, situacao, pedidos", [
    ({BUNDLES: (None, "", b"", False, "bloqueado_por_robots")}, "falha: bloqueado_por_robots", 2),
    ({BUNDLES: (404, "application/json", b"", False, "HTTP 404")}, "falha: HTTP 404", 2),
    ({BUNDLES: (200, "application/json", b"nao e json", False, None)}, "dspace_resposta_invalida", 2),
    ({BUNDLES: (200, "application/json", b"[]", False, None)}, "dspace_resposta_invalida", 2),
    ({BUNDLES: (200, "application/json", b"{}", True, None)}, "truncado", 2),
    ({BUNDLES: (200, "application/json", b"[" * 100_000 + b"]" * 100_000, False, None)}, "dspace_resposta_invalida", 2),
    ({BUNDLES: (200, "application/json", b'{"a":' * 50_000 + b"1" + b"}" * 50_000, False, None)}, "dspace_resposta_invalida", 2),
    ({BUNDLES: OK_BUNDLES, BITS: (200, "application/json", b"{}", True, None)}, "truncado", 3),
    ({BUNDLES: OK_BUNDLES, BITS: (None, "", b"", False, "bloqueado_por_robots")}, "falha: bloqueado_por_robots", 3),
    ({BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: (None, "", b"", False, "bloqueado_por_robots")}, "falha: bloqueado_por_robots", 4),
    ({BUNDLES: _json(_bundles(_bundle("THUMBNAIL", BITS)))}, "dspace_sem_original", 2),
    ({BUNDLES: OK_BUNDLES, BITS: (500, "", b"", False, "HTTP 500")}, "falha: HTTP 500", 3),
    ({BUNDLES: OK_BUNDLES, BITS: (200, "application/json", b"\xff", False, None)}, "dspace_resposta_invalida", 3),
    ({BUNDLES: OK_BUNDLES, BITS: _json(_bits(_bit("dados.xlsx", 10, C1)))}, "dspace_sem_pdf", 3),
    ({BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: (403, "text/html", b"", False, "HTTP 403")}, "falha: HTTP 403", 4),
    ({BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: (200, "text/html", b"<html>login</html>", False, None)}, "nao_e_pdf", 4),
    ({BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: (200, "application/pdf", PDF[:50], True, None)}, "truncado", 4),
    ({BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: (200, "application/pdf", b"%PDF-1.4\nquebrado", False, None)}, "pdf_ilegivel", 4),
])
def test_desfechos_da_rota(amb, respostas_extra, situacao, pedidos):
    link = f"https://repo.exemplo.br/items/{U}"
    r, f = _obter(amb, {link: PAG, **respostas_extra}, link)
    assert r == [{"artigo_id": 1, "situacao": situacao}] and len(f.pedidos) == pedidos
    assert amb[0].documento_do_artigo(1) is None and not amb[0].conn.in_transaction
    assert amb[0].conn.execute("SELECT count(*) FROM chamadas").fetchone()[0] == pedidos      # toda tentativa registrada


@pytest.mark.parametrize("pid_resposta, situacao", [
    ((200, "application/json", b"{}", False, None, f"{API}/core/communities/{U}"), "dspace_sem_item"),
    ((200, "application/json", b"{}", False, None), "dspace_sem_item"),                        # sem redirecionamento
    ((404, "", b"", False, "HTTP 404"), "falha: HTTP 404"),
    ((None, "", b"", False, "bloqueado_por_robots"), "falha: bloqueado_por_robots"),
    ((200, "application/json", b"{}", True, None, f"{API}/core/items/{U}"), "truncado"),
])
def test_handle_que_nao_resolve(amb, pid_resposta, situacao):
    link = "https://repo.exemplo.br/handle/123456789/9"
    r, f = _obter(amb, {link: PAG, f"{API}/pid/find?id=123456789/9": pid_resposta}, link, artigo_id=2)
    assert r == [{"artigo_id": 2, "situacao": situacao}] and len(f.pedidos) == 2
    assert amb[0].conn.execute("SELECT count(*) FROM chamadas").fetchone()[0] == 2
    assert amb[0].documento_do_artigo(2) is None and not amb[0].conn.in_transaction


@pytest.mark.parametrize("link, pagina", [
    ("https://repo.exemplo.br/jspui/handle/123456789/1", PAG),          # DSpace 6: nao entra na rota
    ("https://revista.br/article/view/1", PAG),                         # nao e DSpace
])
def test_fora_da_rota_continua_sem_texto_completo(amb, link, pagina):
    r, f = _obter(amb, {link: pagina}, link)
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [link]


def test_pagina_com_pdf_nos_metadados_nao_usa_a_rota(amb):
    link = f"https://repo.exemplo.br/items/{U}"
    meta = f"<html><head><meta name='citation_pdf_url' content='{C2}'></head><body>x</body></html>".encode()
    r, f = _obter(amb, {link: (200, "text/html", meta, False, None), C2: OK_PDF}, link)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [link, C2]


def test_pdf_ja_conhecido_e_reaproveitado(amb):
    repo, bruto = amb
    AM.registrar_documento(repo, bruto, ExtratorPaginas(), 2, PDF, "envio")
    link = f"https://repo.exemplo.br/items/{U}"
    r, _ = _obter(amb, {link: PAG, BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: OK_PDF}, link)
    assert r == [{"artigo_id": 1, "situacao": "reaproveitado_conteudo"}]


def test_pdf_sem_texto_vai_para_a_leitura_por_api_quando_dada(amb):
    from test_matriz_documentos import LeitorApiFalso
    vazio = pdf_com_paginas(["", ""])
    link = f"https://repo.exemplo.br/items/{U}"
    leitor = LeitorApiFalso(paginas=[(1, "Texto lido pela API.")])
    r, _ = _obter(amb, {link: PAG, BUNDLES: OK_BUNDLES, BITS: OK_BITS,
                        C1: (200, "application/pdf", vazio, False, None)}, link, leitor_api=leitor)
    assert r == [{"artigo_id": 1, "situacao": "pdf_api"}] and leitor.pedidos == [len(vazio)]


def test_limite_de_bytes_vale_para_o_pdf_do_repositorio(amb):
    link = f"https://repo.exemplo.br/items/{U}"
    grande = _json(_bits(_bit("a.pdf", 600, C1)))
    r, f = _obter(amb, {link: PAG, BUNDLES: OK_BUNDLES, BITS: grande}, link, max_bytes=500)
    assert r == [{"artigo_id": 1, "situacao": "dspace_sem_pdf"}] and C1 not in f.pedidos


@pytest.mark.parametrize("passo", ["bundles", "bits", "conteudo"])
def test_segredo_no_erro_da_rota_e_mascarado(amb, passo):
    link = f"https://repo.exemplo.br/items/{U}"
    falha = (None, "", b"", False, "erro_de_leitura: chave XYZ123")
    respostas = {link: PAG, BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: OK_PDF}
    respostas[{"bundles": BUNDLES, "bits": BITS, "conteudo": C1}[passo]] = falha
    r, _ = _obter(amb, respostas, link, segredos=("XYZ123",))
    assert r == [{"artigo_id": 1, "situacao": "falha: erro_de_leitura: chave ***"}]
    erros = [x[0] or "" for x in amb[0].conn.execute("SELECT erro FROM chamadas")]
    assert not any("XYZ123" in e for e in erros)


def test_segredo_no_erro_do_pid_e_mascarado(amb):
    link = "https://repo.exemplo.br/handle/123456789/9"
    falha = (None, "", b"", False, "erro_de_leitura: chave XYZ123")
    r, _ = _obter(amb, {link: PAG, f"{API}/pid/find?id=123456789/9": falha}, link, artigo_id=2, segredos=("XYZ123",))
    assert r == [{"artigo_id": 2, "situacao": "falha: erro_de_leitura: chave ***"}]
    assert not any("XYZ123" in (x[0] or "") for x in amb[0].conn.execute("SELECT erro FROM chamadas"))
