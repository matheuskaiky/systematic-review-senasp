"""Rotas abertas pelo DOI no pipeline de documentos: para o artigo que terminou sem documento e tem DOI (da pagina, do
link ou dos metadados gravados), consulta as fontes em ordem (OpenAlex, Unpaywall, Semantic Scholar) e baixa o primeiro
PDF aberto que funcionar, antes da CORE. Uma cota esgotada desliga a fonte pelo resto da rodada."""
import pytest

from adaptadores.bruto_local import BrutoLocal
from adaptadores.extrator_html_secoes import ExtratorHtmlSecoes
from adaptadores.extrator_paginas import ExtratorPaginas
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores import texto_aberto_comum as C
from adaptadores.simulados import LeitorPdfSimulado
from aplicacao import matriz as AM
from apoio_pdf import pdf_com_paginas
from dominio import documentos as DD
from dominio.modelos import RegistroChamada
from dominio.servicos import hash_chave
from test_documentos_core import CoreFalsa, TITULO, _obra
from test_documentos_dspace import FetcherComRedirecionamento
from test_matriz_documentos import LONGO

PDF = pdf_com_paginas(["Texto completo vindo da rota aberta."])
OK_PDF = (200, "application/pdf", PDF, False, None)
B = "https://revista.exemplo.br"
P1, P2, P3 = "https://aberto.exemplo.org/1.pdf", "https://aberto.exemplo.org/2.pdf", "https://aberto.exemplo.org/3.pdf"
DOI = "10.1000/x"
DU = f"https://doi.org/{DOI}"
REQ = "2026-12-02T10:00:00+00:00"


class RotaFalsa:
    def __init__(self, nome, respostas=None, cota_no=None, sem_registro=False, erro=None, local_mesmo_com_erro=False):
        self.nome, self.respostas, self.cota_no, self.sem_registro, self.erro = nome, respostas or {}, cota_no, sem_registro, erro
        self.local_mesmo_com_erro = local_mesmo_com_erro
        self.pedidos = []

    def buscar_por_doi(self, doi):
        self.pedidos.append(doi)
        if self.sem_registro:
            return None, None
        reg = RegistroChamada(provedor=self.nome, operacao="buscar_texto_aberto", parametros={"doi": doi},
                              requisitado_em="t", http_status=200, raw=b"{}", erro=self.erro)
        url = self.respostas.get(doi)
        local = {"pdf_url": url, "licenca": "cc-by", "versao": "publishedVersion", "pagina": None} if url else None
        if self.cota_no is not None and len(self.pedidos) >= self.cota_no:
            reg.erro, reg.http_status = "HTTP 429", 429
            reg.extras["cota_esgotada"] = True
            return (local if self.local_mesmo_com_erro else None), reg
        if self.erro:
            return (local if self.local_mesmo_com_erro else None), reg
        return local, reg


@pytest.fixture
def amb(tmp_path):
    repo = RepositorioSQLite(tmp_path / "b.db")
    for i in (1, 2, 3):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=TITULO, link=f"{B}/a/{i}")
    repo.conn.commit()
    yield repo, BrutoLocal(tmp_path / "raw")
    repo.conn.close()


def _obter(amb, respostas, itens, rotas=(), core=None, **k):
    repo, bruto = amb
    f = FetcherComRedirecionamento(respostas)
    run = repo.iniciar_execucao("matriz-buscar-documentos", "h", "{}", None)
    k.setdefault("dormir", lambda s: None)
    r = AM.obter_documentos(repo, bruto, f, ExtratorPaginas(), ExtratorHtmlSecoes(), run, itens,
                            texto_aberto=core, rotas_doi=rotas, **k)
    return r, f


def _html(corpo="<p>resumo curto</p>", cabeca=""):
    return (200, "text/html", f"<html><head>{cabeca}</head><body>{corpo}</body></html>".encode(), False, None)


def _meta(doi):
    return f'<meta name="citation_doi" content="{doi}">'


def _pagina(doi, i=1):
    """Pagina do artigo com DOI na meta; o fluxo atual ja segue doi.org/<doi> (pouso sem documento)."""
    return {f"{B}/a/{i}": _html(cabeca=_meta(doi)), f"https://doi.org/{doi}": _html()}


def _item(i=1, link="padrao"):
    return {"artigo_id": i, "titulo": TITULO, "link": f"{B}/a/{i}" if link == "padrao" else link}


def _metadado(repo, artigo_id, doi, fonte="crossref"):
    repo.salvar_metadados_artigo(artigo_id, fonte, doi, None, TITULO, 2020, None, REQ)


def _metadado_cru(repo, artigo_id, fonte, doi):
    repo.conn.execute("INSERT INTO artigo_metadados (artigo_id, fonte, doi, titulo_fonte, ano_fonte, criado_em) "
                      "VALUES (?, ?, ?, 'T', 2020, ?)", (artigo_id, fonte, doi, REQ))
    repo.conn.commit()


def _rotas(**respostas):
    return tuple(RotaFalsa(n, respostas.get(n)) for n in ("openalex", "unpaywall", "semantic_scholar"))


# ---------------------------------------------------------------- caminho feliz e ordem
def test_sem_rotas_nada_muda(amb):
    r, f = _obter(amb, _pagina(DOI), [_item()])
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [f"{B}/a/1", DU]


def test_primeira_rota_acha_e_baixa(amb):
    rotas = _rotas(openalex={DOI: P1})
    r, f = _obter(amb, {**_pagina(DOI), P1: OK_PDF}, [_item()], rotas)
    assert r == [{"artigo_id": 1, "situacao": "openalex_pdf"}]
    assert f.pedidos == [f"{B}/a/1", DU, P1] and rotas[0].pedidos == [DOI] and rotas[1].pedidos == [] == rotas[2].pedidos
    d = amb[0].documento_do_artigo(1)
    assert d["url"] == P1 and d["doi"] == DOI
    linhas = list(amb[0].conn.execute("SELECT provedor, chave_idempotencia FROM chamadas ORDER BY chamada_id"))
    assert [x[0] for x in linhas] == ["falso", "falso", "openalex", "falso"]
    assert linhas[2][1] == hash_chave(AM.ETAPA_DOCUMENTO, "openalex", 1, f"doi:{DOI}")


def test_rotas_seguem_a_ordem_dada(amb):
    rotas = _rotas(unpaywall={DOI: P2}, semantic_scholar={DOI: P3})
    r, f = _obter(amb, {**_pagina(DOI), P2: OK_PDF, P3: OK_PDF}, [_item()], rotas)
    assert r == [{"artigo_id": 1, "situacao": "unpaywall_pdf"}]
    assert [x.pedidos for x in rotas] == [[DOI], [DOI], []] and f.pedidos[-1] == P2


@pytest.mark.parametrize("resposta", [
    (403, "text/html", b"", False, "HTTP 403"), (200, "text/html", b"<html>x</html>", False, None),
    (200, "application/pdf", PDF[:20], True, None),
])
def test_pdf_que_falha_passa_para_a_proxima_rota(amb, resposta):
    rotas = _rotas(openalex={DOI: P1}, unpaywall={DOI: P2})
    r, f = _obter(amb, {**_pagina(DOI), P1: resposta, P2: OK_PDF}, [_item()], rotas)
    assert r == [{"artigo_id": 1, "situacao": "unpaywall_pdf"}] and f.pedidos == [f"{B}/a/1", DU, P1, P2]


def test_nenhuma_rota_acha_mantem_a_situacao(amb):
    rotas = _rotas()
    r, f = _obter(amb, _pagina(DOI), [_item()], rotas)
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and [x.pedidos for x in rotas] == [[DOI]] * 3
    assert amb[0].documento_do_artigo(1) is None


@pytest.mark.parametrize("url", [None, "", "ftp://x/1.pdf", "  ", 5])
def test_endereco_invalido_nao_baixa(amb, url):
    rota = RotaFalsa("openalex")
    rota.buscar_por_doi = lambda doi: ({"pdf_url": url, "licenca": None, "versao": None, "pagina": None},
                                       RegistroChamada(provedor="openalex", operacao="x", parametros={}, requisitado_em="t"))
    r, f = _obter(amb, _pagina(DOI), [_item()], (rota,))
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [f"{B}/a/1", DU]


@pytest.mark.parametrize("local", ["texto", [], 5, {"pdf_url": P1.upper().replace("HTTPS", "javascript")}])
def test_resposta_da_rota_malformada_nao_baixa(amb, local):
    rota = RotaFalsa("openalex")
    rota.buscar_por_doi = lambda doi: (local, RegistroChamada(provedor="openalex", operacao="x", parametros={},
                                                              requisitado_em="t"))
    r, f = _obter(amb, _pagina(DOI), [_item()], (rota,))
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [f"{B}/a/1", DU]


# ---------------------------------------------------------------- de onde vem o DOI
def test_doi_do_link(amb):
    link = f"https://doi.org/{DOI}"
    rotas = _rotas(openalex={DOI: P1})
    r, f = _obter(amb, {link: _html(), P1: OK_PDF}, [_item(link=link)], rotas)
    assert r == [{"artigo_id": 1, "situacao": "openalex_pdf"}] and rotas[0].pedidos == [DOI]


def test_doi_dos_metadados_gravados(amb):
    _metadado(amb[0], 1, "10.1000/s")
    rotas = _rotas(openalex={"10.1000/s": P1})
    r, f = _obter(amb, {f"{B}/a/1": _html(), P1: OK_PDF}, [_item()], rotas)
    assert r == [{"artigo_id": 1, "situacao": "openalex_pdf"}] and rotas[0].pedidos == ["10.1000/s"]


@pytest.mark.parametrize("meta, link, gravado, esperado", [
    ("10.1000/m", "https://doi.org/10.1000/l", "10.1000/s", "10.1000/m"),   # pagina vence link e metadados
    (None, "https://doi.org/10.1000/l", "10.1000/s", "10.1000/l"),          # link vence metadados
    (None, None, "10.1000/s", "10.1000/s"),                                 # so metadados
])
def test_precedencia_pagina_link_metadados(amb, meta, link, gravado, esperado):
    _metadado(amb[0], 1, gravado)
    url = link or f"{B}/a/1"
    rotas = _rotas()
    _obter(amb, {url: _html(cabeca=_meta(meta) if meta else ""), "https://doi.org/10.1000/m": _html()},
           [_item(link=url)], rotas)
    assert rotas[0].pedidos == [esperado]


def test_metadados_de_varias_fontes_usam_a_primeira_por_fonte(amb):
    _metadado(amb[0], 1, "10.1000/o", fonte="openalex")
    _metadado(amb[0], 1, "10.1000/c", fonte="crossref")
    rotas = _rotas()
    _obter(amb, {f"{B}/a/1": _html()}, [_item()], rotas)
    assert rotas[0].pedidos == ["10.1000/c"]                         # ordem de metadados_do_artigo: por fonte


def test_artigo_sem_link_com_doi_gravado_usa_as_rotas(amb):
    _metadado(amb[0], 1, DOI)
    rotas = _rotas(openalex={DOI: P1})
    r, f = _obter(amb, {P1: OK_PDF}, [_item(link=None)], rotas)
    assert r == [{"artigo_id": 1, "situacao": "openalex_pdf"}] and f.pedidos == [P1]


@pytest.mark.parametrize("doi_pagina", ["", "nao-e-doi", "10.1000"])
def test_sem_doi_valido_nao_consulta(amb, doi_pagina):
    rotas = _rotas()
    r, f = _obter(amb, {f"{B}/a/1": _html(cabeca=_meta(doi_pagina) if doi_pagina else "")}, [_item()], rotas)
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and [x.pedidos for x in rotas] == [[], [], []]


# ---------------------------------------------------------------- quando nao consulta
@pytest.mark.parametrize("caso", ["pdf", "html", "reaproveitado_conteudo", "reaproveitado_doi", "pdf_api"])
def test_documento_obtido_nao_chama_as_rotas(amb, caso):
    repo, bruto = amb
    _metadado(repo, 1, DOI)
    k = {}
    if caso == "pdf":
        resp = {f"{B}/a/1": OK_PDF}
    elif caso == "html":
        resp = {f"{B}/a/1": (200, "text/html", LONGO.encode(), False, None)}
    elif caso == "reaproveitado_conteudo":
        AM.registrar_documento(repo, bruto, ExtratorPaginas(), 2, PDF, "envio")
        resp = {f"{B}/a/1": OK_PDF}
    elif caso == "reaproveitado_doi":
        AM.registrar_documento(repo, bruto, ExtratorPaginas(), 2, PDF, "envio", doi=DOI)
        resp = {f"{B}/a/1": _html(cabeca=_meta(DOI))}
    else:
        resp = {f"{B}/a/1": (200, "application/pdf", pdf_com_paginas([""]), False, None)}
        k["leitor_api"] = LeitorPdfSimulado()
    rotas = _rotas(openalex={DOI: P1})
    r, _ = _obter(amb, resp, [_item()], rotas, **k)
    assert r == [{"artigo_id": 1, "situacao": caso}] and [x.pedidos for x in rotas] == [[], [], []]


def test_cota_desliga_so_aquela_rota(amb):
    oa = RotaFalsa("openalex", cota_no=1)
    up = RotaFalsa("unpaywall")
    itens = [_item(1), _item(2)]
    respostas = {**_pagina("10.1000/1", 1), **_pagina("10.1000/2", 2)}
    r, _ = _obter(amb, respostas, itens, (oa, up))
    assert oa.pedidos == ["10.1000/1"] and up.pedidos == ["10.1000/1", "10.1000/2"]
    assert [x["situacao"] for x in r] == ["sem_texto_completo"] * 2
    erros = [x[0] for x in amb[0].conn.execute("SELECT erro FROM chamadas WHERE provedor = 'openalex'")]
    assert erros == ["HTTP 429"]


def test_consulta_sem_registro_nao_grava_e_segue(amb):
    oa = RotaFalsa("openalex", sem_registro=True)
    up = RotaFalsa("unpaywall", {DOI: P2})
    r, _ = _obter(amb, {**_pagina(DOI), P2: OK_PDF}, [_item()], (oa, up))
    assert r == [{"artigo_id": 1, "situacao": "unpaywall_pdf"}]
    assert amb[0].conn.execute("SELECT count(*) FROM chamadas WHERE provedor = 'openalex'").fetchone()[0] == 0


def test_mesma_consulta_na_rodada_nao_repete(amb):
    _metadado(amb[0], 1, DOI)
    rotas = _rotas()
    r, _ = _obter(amb, {}, [_item(1, link=None), _item(1, link=None)], rotas)
    assert [x.pedidos for x in rotas] == [[DOI]] * 3 and [x["situacao"] for x in r] == ["sem_link"] * 2


def test_consulta_que_falhou_repete_na_mesma_rodada(amb):
    _metadado(amb[0], 1, DOI)
    rota = RotaFalsa("openalex", erro="HTTP 500")
    _obter(amb, {}, [_item(1, link=None), _item(1, link=None)], (rota,))
    assert rota.pedidos == [DOI, DOI]


# ---------------------------------------------------------------- com a CORE e com a leitura por API
def test_rota_resolve_e_a_core_nao_e_chamada(amb):
    core = CoreFalsa({TITULO: [_obra()]})
    rotas = _rotas(openalex={DOI: P1})
    r, _ = _obter(amb, {**_pagina(DOI), P1: OK_PDF}, [_item()], rotas, core=core)
    assert r == [{"artigo_id": 1, "situacao": "openalex_pdf"}] and core.pedidos == []


def test_rotas_falham_e_a_core_vem_depois(amb):
    core = CoreFalsa({TITULO: [_obra()]})
    rotas = _rotas()
    r, f = _obter(amb, {**_pagina(DOI), "https://core.ac.uk/download/1.pdf": OK_PDF},
                  [_item()], rotas, core=core)
    assert r == [{"artigo_id": 1, "situacao": "core_pdf"}] and core.pedidos == [TITULO]
    provedores = [x[0] for x in amb[0].conn.execute("SELECT provedor FROM chamadas ORDER BY chamada_id")]
    assert provedores == ["falso", "falso", "openalex", "unpaywall", "semantic_scholar", "core", "falso"]


def test_pdf_sem_texto_vai_para_a_leitura_por_api(amb):
    vazio = pdf_com_paginas([""])
    rotas = _rotas(openalex={DOI: P1})
    r, _ = _obter(amb, {**_pagina(DOI), P1: (200, "application/pdf", vazio, False, None)},
                  [_item()], rotas, leitor_api=LeitorPdfSimulado())
    assert r == [{"artigo_id": 1, "situacao": "pdf_api"}]
    assert amb[0].documento_do_artigo(1)["url"] == P1


# ---------------------------------------------------------------- ancoras, pausa e sigilo
def test_as_rotas_usam_o_baixador_compartilhado(monkeypatch, amb):
    chamadas = []
    original = AM._baixar_registrado

    def espiao(*a, **k):
        chamadas.append(a[5] if len(a) > 5 else k.get("url"))
        return original(*a, **k)

    monkeypatch.setattr(AM, "_baixar_registrado", espiao)
    _obter(amb, {**_pagina(DOI), P1: OK_PDF}, [_item()], _rotas(openalex={DOI: P1}))
    assert chamadas == [DU, P1]                                      # DU: salto doi.org que o fluxo ja fazia


def test_as_rotas_usam_o_tratamento_de_pdf_compartilhado_com_o_doi_da_rota(monkeypatch, amb):
    chamadas = []
    original = AM._tratar_pdf

    def espiao(*a, **k):
        chamadas.append((a[5], a[7]))                                # url e doi
        return original(*a, **k)

    monkeypatch.setattr(AM, "_tratar_pdf", espiao)
    _metadado(amb[0], 1, "10.1000/s")
    _obter(amb, {f"{B}/a/1": _html(), P1: OK_PDF}, [_item()], _rotas(openalex={"10.1000/s": P1}))
    assert chamadas == [(P1, "10.1000/s")]
    assert amb[0].documento_do_artigo(1)["doi"] == "10.1000/s"


def test_pausa_depois_de_artigo_so_com_consulta_de_rota(amb):
    _metadado(amb[0], 1, DOI)
    pausas = []
    _obter(amb, {}, [_item(link=None)], _rotas(), pausa=2.0, dormir=pausas.append)
    assert pausas == [2.0]


def test_segredo_no_erro_da_rota_e_mascarado(amb):
    rota = RotaFalsa("openalex", erro="HTTP 500: chave XYZ123")
    _obter(amb, _pagina(DOI), [_item()], (rota,), segredos=("XYZ123",))
    erros = [x[0] or "" for x in amb[0].conn.execute("SELECT erro FROM chamadas")]
    assert not any("XYZ123" in e for e in erros) and any("HTTP 500" in e for e in erros)


# ---------------------------------------------------------------- respostas da rota e enderecos
def test_erro_com_local_nao_baixa(amb):
    oa = RotaFalsa("openalex", {DOI: P1}, erro="HTTP 500", local_mesmo_com_erro=True)
    up = RotaFalsa("unpaywall", {DOI: P2})
    r, f = _obter(amb, {**_pagina(DOI), P2: OK_PDF}, [_item()], (oa, up))
    assert r == [{"artigo_id": 1, "situacao": "unpaywall_pdf"}] and P1 not in f.pedidos


def test_cota_com_local_nao_baixa(amb):
    oa = RotaFalsa("openalex", {DOI: P1}, cota_no=1, local_mesmo_com_erro=True)
    r, f = _obter(amb, _pagina(DOI), [_item()], (oa,))
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and P1 not in f.pedidos


def test_mesmo_endereco_de_duas_rotas_baixa_uma_vez(amb):
    falha = (403, "text/html", b"", False, "HTTP 403")
    rotas = _rotas(openalex={DOI: P1}, unpaywall={DOI: P1}, semantic_scholar={DOI: P3})
    r, f = _obter(amb, {**_pagina(DOI), P1: falha, P3: OK_PDF}, [_item()], rotas)
    assert r == [{"artigo_id": 1, "situacao": "semantic_scholar_pdf"}]
    assert f.pedidos == [f"{B}/a/1", DU, P1, P3] and [len(x.pedidos) for x in rotas] == [1, 1, 1]


def test_pdf_ja_conhecido_vira_rota_reaproveitado(amb):
    repo, bruto = amb
    AM.registrar_documento(repo, bruto, ExtratorPaginas(), 2, PDF, "envio")
    rotas = _rotas(openalex={DOI: P1}, unpaywall={DOI: P2})
    r, _ = _obter(amb, {**_pagina(DOI), P1: OK_PDF}, [_item()], rotas)
    assert r == [{"artigo_id": 1, "situacao": "openalex_reaproveitado_conteudo"}] and rotas[1].pedidos == []
    assert repo.documento_do_artigo(1) is not None


def test_documento_guarda_o_endereco_final_do_redirecionamento(amb):
    final = "https://espelho.exemplo.org/final.pdf"
    r, _ = _obter(amb, {**_pagina(DOI), P1: (200, "application/pdf", PDF, False, None, final)}, [_item()],
                  _rotas(openalex={DOI: P1}))
    assert r == [{"artigo_id": 1, "situacao": "openalex_pdf"}] and amb[0].documento_do_artigo(1)["url"] == final


@pytest.mark.parametrize("url", ["http://localhost/x.pdf", "http://127.0.0.1/x.pdf", "http://[::1]/x.pdf",
                                 "http://10.0.0.1/x.pdf", "https://", "https:///x.pdf"])
def test_endereco_local_ou_sem_host_nao_baixa(amb, url):
    r, f = _obter(amb, _pagina(DOI), [_item()], _rotas(openalex={DOI: url}))
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [f"{B}/a/1", DU]


def test_endereco_com_usuario_e_aceito(amb):
    u = "http://user@aberto.exemplo.org/1.pdf"
    r, f = _obter(amb, {**_pagina(DOI), u: OK_PDF}, [_item()], _rotas(openalex={DOI: u}))
    assert r == [{"artigo_id": 1, "situacao": "openalex_pdf"}] and f.pedidos[-1] == u


# ---------------------------------------------------------------- DOI candidatos
@pytest.mark.parametrize("link", [f"https://doi.org/10.1000/l?via=x", f"https://doi.org/10.1000/l#sec",
                                  "https://doi.org/10.1000/a/../b"])
def test_doi_do_link_recusado_pelas_rotas_cai_para_os_metadados(amb, link):
    _metadado(amb[0], 1, "10.1000/s")
    rotas = _rotas()
    _obter(amb, {link: _html()}, [_item(link=link)], rotas)
    assert rotas[0].pedidos == ["10.1000/s"]


@pytest.mark.parametrize("primeiro, esperado", [("nao-e-doi", "10.1000/o"), (5, "10.1000/o"),
                                                 ("HTTPS://DOI.ORG/10.1000/S", "10.1000/s"),
                                                 ("10.1000/a?b", "10.1000/o")])
def test_metadados_gravados_sujos(amb, primeiro, esperado):
    _metadado_cru(amb[0], 1, "crossref", primeiro)
    _metadado_cru(amb[0], 1, "openalex", "10.1000/o")
    rotas = _rotas()
    _obter(amb, {}, [_item(link=None)], rotas)
    assert rotas[0].pedidos == [esperado]


def test_regra_do_doi_e_a_mesma_das_rotas(monkeypatch, amb):
    assert C.doi_seguro is DD.doi_seguro
    monkeypatch.setattr(AM, "doi_seguro", lambda x: "10.9999/fixo" if isinstance(x, str) else None)
    _metadado(amb[0], 1, "10.1000/s")
    rotas = _rotas()
    _obter(amb, {}, [_item(link=None)], rotas)
    assert rotas[0].pedidos == ["10.9999/fixo"]


# ---------------------------------------------------------------- pausa, leitura por API e reaproveitamento por DOI
def test_sem_registro_nao_conta_como_chamada(amb):
    _metadado(amb[0], 1, DOI)
    pausas = []
    rotas = tuple(RotaFalsa(n, sem_registro=True) for n in ("openalex", "unpaywall"))
    _obter(amb, {}, [_item(link=None)], rotas, pausa=2.0, dormir=pausas.append)
    assert pausas == [] and [x.pedidos for x in rotas] == [[DOI], [DOI]]


def test_rotas_ja_feitas_nao_contam_como_chamada(amb):
    _metadado(amb[0], 1, DOI)
    _metadado(amb[0], 2, DOI)
    pausas = []
    rotas = _rotas()
    _obter(amb, {}, [_item(1, link=None), _item(1, link=None)], rotas, pausa=2.0, dormir=pausas.append)
    assert pausas == [2.0]


def test_leitura_por_api_guarda_o_doi_da_rota(amb):
    _metadado(amb[0], 1, "10.1000/s")
    vazio = pdf_com_paginas([""])
    r, _ = _obter(amb, {P1: (200, "application/pdf", vazio, False, None)}, [_item(link=None)],
                  _rotas(openalex={"10.1000/s": P1}), leitor_api=LeitorPdfSimulado())
    assert r == [{"artigo_id": 1, "situacao": "pdf_api"}] and amb[0].documento_do_artigo(1)["doi"] == "10.1000/s"


def test_doi_com_documento_de_outro_artigo_nao_e_reaproveitado_antes_das_rotas(amb):
    repo, bruto = amb
    AM.registrar_documento(repo, bruto, ExtratorPaginas(), 2, PDF, "envio", doi="10.1000/s")
    _metadado(repo, 1, "10.1000/s")
    rotas = _rotas(openalex={"10.1000/s": P1})
    r, _ = _obter(amb, {P1: OK_PDF}, [_item(link=None)], rotas)
    assert r == [{"artigo_id": 1, "situacao": "openalex_reaproveitado_conteudo"}] and rotas[0].pedidos == ["10.1000/s"]
