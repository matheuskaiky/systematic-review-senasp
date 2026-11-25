"""Documento de cada artigo da matriz (PDF ou HTML): extração local por página ou por seção, registro de um arquivo
enviado e o pipeline que busca o texto sem pagar duas vezes (DOI e hash já conhecidos são reaproveitados; o texto completo
no HTML dispensa o PDF; a leitura por API só entra quando o PDF não tem texto). Toda tentativa fica registrada como chamada."""
import hashlib

import pytest

from adaptadores.bruto_local import BrutoLocal
from adaptadores.extrator_html_secoes import ExtratorHtmlSecoes
from adaptadores.extrator_paginas import ExtratorPaginas
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import matriz as AM
from apoio_pdf import pdf_com_paginas
from dominio.modelos import ArquivoBaixado, RegistroChamada
from dominio.servicos import hash_chave

PDF = pdf_com_paginas(["Este estudo analisa o reconhecimento facial.", "", "Usamos entrevistas com 30 policiais."])
PDF_VAZIO = pdf_com_paginas(["", ""])
LONGO = "<html><head><meta name='citation_doi' content='10.1590/abc.1'></head><body><article>" + "".join(
    "<p>" + " ".join(f"Frase {j} do parágrafo {i} sobre policiamento, tecnologia e vigilância no Brasil." for j in range(6)) + "</p>"
    for i in range(40)) + "</article></body></html>"
CURTO_COM_PDF = "<html><head><meta name='citation_pdf_url' content='/download/1.pdf'></head><body><p>Resumo curto.</p></body></html>"
CURTO_SEM_PDF = "<html><body><p>Resumo curto.</p></body></html>"


# ---------------------------------------------------------------- extratores locais
def test_extrator_pdf_numera_as_paginas_e_mantem_as_vazias():
    e = ExtratorPaginas()
    assert (e.nome, e.formato) == ("pypdf", "pdf")
    assert e.extrair(PDF) == [(1, "Este estudo analisa o reconhecimento facial."), (2, ""), (3, "Usamos entrevistas com 30 policiais.")]
    assert e.extrair(pdf_com_paginas([])) == []


@pytest.mark.parametrize("conteudo", [b"", b"<html>verifique que voce nao e um robo</html>", b"%PDF-1.4\nlixo", PDF[:60]])
def test_extrator_pdf_recusa_o_que_nao_e_pdf_legivel(conteudo):
    with pytest.raises(ValueError, match="^O arquivo não é um PDF legível.$"):
        ExtratorPaginas().extrair(conteudo)


def test_extrator_html_divide_o_texto_principal_em_secoes():
    e = ExtratorHtmlSecoes()
    assert (e.nome, e.formato) == ("trafilatura", "html")
    secoes = e.extrair(LONGO.encode())
    assert len(secoes) >= 2 and [n for n, _ in secoes] == list(range(1, len(secoes) + 1))
    assert all(len(t) <= 3000 for _, t in secoes) and secoes[0][1].startswith("Frase 0 do parágrafo 0")
    assert "\n\n" in secoes[0][1] and sum(len(x) for _, x in secoes) > 8000


@pytest.mark.parametrize("conteudo", [b"", b"<html></html>", b"\xff\xfe\x00"])
def test_extrator_html_sem_texto_devolve_vazio(conteudo):
    assert ExtratorHtmlSecoes().extrair(conteudo) == []


# ---------------------------------------------------------------- registrar um arquivo enviado
@pytest.fixture
def amb(tmp_path):
    repo = RepositorioSQLite(tmp_path / "b.db")
    for i, link in ((1, "https://x/1.pdf"), (2, "https://x/2"), (3, None), (4, "https://doi.org/10.1590/abc.1"), (5, "https://y/5")):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}", link=link)
    repo.conn.commit()
    yield repo, BrutoLocal(tmp_path / "raw"), tmp_path
    repo.conn.close()


def test_registrar_pdf_enviado(amb):
    repo, bruto, tmp = amb
    r = AM.registrar_documento(repo, bruto, ExtratorPaginas(), 1, PDF, "envio", enviado_por="ana")
    assert r == {"documento_id": r["documento_id"], "novo": True, "reaproveitado": False, "n_paginas": 3, "paginas_com_texto": 2}
    d = repo.documento_do_artigo(1)
    assert (d["formato"], d["origem"], d["extrator"], d["enviado_por"]) == ("pdf", "envio", "pypdf", "ana")
    assert d["raw_sha256"] == hashlib.sha256(PDF).hexdigest() and (tmp / "raw" / d["raw_path"]).read_bytes() == PDF
    assert d["raw_path"].startswith("matriz_documento/envios/")
    assert AM.registrar_documento(repo, bruto, ExtratorPaginas(), 1, PDF, "envio")["novo"] is False


def test_mesmo_conteudo_em_outro_artigo_reaproveita_sem_extrair(amb):
    repo, bruto, _ = amb
    AM.registrar_documento(repo, bruto, ExtratorPaginas(), 1, PDF, "envio")

    class NaoChamar:
        nome, formato = "outro", "pdf"

        def extrair(self, conteudo):
            raise AssertionError("não devia extrair de novo")
    r = AM.registrar_documento(repo, bruto, NaoChamar(), 2, PDF, "envio")
    assert r["reaproveitado"] is True and r["novo"] is True
    d = repo.documento_do_artigo(2)
    assert d["extrator"] == "pypdf" and d["paginas"] == repo.documento_do_artigo(1)["paginas"]


@pytest.mark.parametrize("conteudo, mensagem, limite", [
    (b"x" * 11, "O arquivo passa de 0 MB.", 10),
    (b"<html></html>", "O arquivo não é um PDF.", 20_000_000),
    (b"\n" + PDF, "O arquivo não é um PDF.", 20_000_000),
    (b"%PDF-1.4\nquebrado", "O arquivo não é um PDF legível.", 20_000_000),
    (PDF_VAZIO, "O documento não tem texto em nenhuma página.", 20_000_000),
    (pdf_com_paginas([]), "O documento não tem texto em nenhuma página.", 20_000_000),
])
def test_registrar_pdf_recusa_sem_gravar_nada(amb, conteudo, mensagem, limite):
    repo, bruto, tmp = amb
    with pytest.raises(ValueError, match=f"^{mensagem}$"):
        AM.registrar_documento(repo, bruto, ExtratorPaginas(), 1, conteudo, "envio", max_bytes=limite)
    assert repo.documento_do_artigo(1) is None and not (tmp / "raw").exists()


def test_limite_padrao_de_20_mb(amb):
    repo, bruto, _ = amb
    with pytest.raises(ValueError, match="^O arquivo passa de 20 MB.$"):
        AM.registrar_documento(repo, bruto, ExtratorPaginas(), 1, b"%PDF-" + b"0" * 20_000_000, "envio")


def test_registrar_html(amb):
    repo, bruto, _ = amb
    r = AM.registrar_documento(repo, bruto, ExtratorHtmlSecoes(), 2, LONGO.encode(), "download", url="https://x/2", doi="10.1590/abc.1")
    d = repo.documento_do_artigo(2)
    assert (d["formato"], d["extrator"], d["doi"]) == ("html", "trafilatura", "10.1590/abc.1") and r["n_paginas"] >= 2
    assert d["raw_path"].endswith(".html")


# ---------------------------------------------------------------- o pipeline
class FetcherFalso:
    nome = "falso"

    def __init__(self, respostas):
        self.respostas, self.pedidos = respostas, []

    def baixar(self, url):
        self.pedidos.append(url)
        status, ctype, conteudo, truncado, erro = self.respostas[url]
        reg = RegistroChamada(provedor="falso", operacao="baixar", parametros={"url": url}, requisitado_em="t",
                              http_status=status, erro=erro, raw=conteudo or None, raw_ext="pdf" if "pdf" in ctype else "html")
        return ArquivoBaixado(url, status, ctype, conteudo, truncado, reg)


class LeitorApiFalso:
    """Leitura de PDF por API (paga): devolve as páginas transcritas e o registro da chamada."""
    nome = "gemini_pdf"

    def __init__(self, paginas=None, erro=None):
        self.paginas, self.erro, self.pedidos = paginas, erro, []

    def ler(self, conteudo):
        self.pedidos.append(len(conteudo))
        reg = RegistroChamada(provedor="falso_api", operacao="ler_pdf", parametros={}, requisitado_em="t", erro=self.erro,
                              custo_usd=0.05, raw=b"{}")
        return (None if self.erro else self.paginas), reg


def _run(repo):
    return repo.iniciar_execucao("matriz-buscar-documentos", "h", "{}", None)


def _ch(repo):
    return [dict(x) for x in repo.conn.execute("SELECT etapa, operacao, alvo_id, sucesso, erro FROM chamadas ORDER BY chamada_id")]


def _obter(amb, respostas, artigos, leitor=None, **k):
    repo, bruto, _ = amb
    f = FetcherFalso(respostas)
    r = AM.obter_documentos(repo, bruto, f, ExtratorPaginas(), ExtratorHtmlSecoes(), _run(repo), artigos, leitor_api=leitor,
                            dormir=lambda s: None, **k)
    return r, f


PDF_OK = (200, "application/pdf", PDF, False, None)


def test_pdf_direto_pelo_link(amb):
    r, f = _obter(amb, {"https://x/1.pdf": PDF_OK}, [{"artigo_id": 1, "link": "https://x/1.pdf"}])
    assert r == [{"artigo_id": 1, "situacao": "pdf"}]
    repo = amb[0]
    d = repo.documento_do_artigo(1)
    cid = repo.conn.execute("SELECT chamada_id FROM chamadas").fetchone()[0]
    assert (d["formato"], d["origem"], d["extrator"], d["url"], d["chamada_id"]) == ("pdf", "download", "pypdf", "https://x/1.pdf", cid)
    assert [(c["etapa"], c["alvo_id"]) for c in _ch(repo)] == [("matriz_documento", "1")]


def test_html_com_texto_completo_dispensa_o_pdf(amb):
    r, f = _obter(amb, {"https://x/2": (200, "text/html", LONGO.encode(), False, None)}, [{"artigo_id": 2, "link": "https://x/2"}])
    assert r == [{"artigo_id": 2, "situacao": "html"}]
    d = amb[0].documento_do_artigo(2)
    assert (d["formato"], d["extrator"], d["doi"]) == ("html", "trafilatura", "10.1590/abc.1") and f.pedidos == ["https://x/2"]


def test_html_curto_segue_o_link_do_pdf_dos_metadados(amb):
    r, f = _obter(amb, {"https://x/2": (200, "text/html", CURTO_COM_PDF.encode(), False, None),
                        "https://x/download/1.pdf": PDF_OK}, [{"artigo_id": 2, "link": "https://x/2"}])
    assert r == [{"artigo_id": 2, "situacao": "pdf"}] and f.pedidos == ["https://x/2", "https://x/download/1.pdf"]
    assert amb[0].documento_do_artigo(2)["url"] == "https://x/download/1.pdf" and len(_ch(amb[0])) == 2


def test_html_curto_sem_pdf(amb):
    r, _ = _obter(amb, {"https://x/2": (200, "text/html", CURTO_SEM_PDF.encode(), False, None)}, [{"artigo_id": 2, "link": "https://x/2"}])
    assert r == [{"artigo_id": 2, "situacao": "sem_texto_completo"}] and amb[0].documento_do_artigo(2) is None


def test_doi_no_link_ja_conhecido_nao_baixa_nada(amb):
    repo, bruto, _ = amb
    AM.registrar_documento(repo, bruto, ExtratorPaginas(), 1, PDF, "envio", doi="10.1590/ABC.1")
    r, f = _obter(amb, {}, [{"artigo_id": 4, "link": "https://doi.org/10.1590/abc.1"}])
    assert r == [{"artigo_id": 4, "situacao": "reaproveitado_doi"}] and f.pedidos == [] and _ch(repo) == []
    assert repo.documento_do_artigo(4)["paginas"] == repo.documento_do_artigo(1)["paginas"]


def test_doi_dos_metadados_ja_conhecido_reaproveita_sem_seguir_o_pdf(amb):
    repo, bruto, _ = amb
    AM.registrar_documento(repo, bruto, ExtratorPaginas(), 1, PDF, "envio", doi="10.1590/abc.1")
    html = CURTO_COM_PDF.replace("<head>", "<head><meta name='citation_doi' content='10.1590/abc.1'>")
    r, f = _obter(amb, {"https://x/2": (200, "text/html", html.encode(), False, None)}, [{"artigo_id": 2, "link": "https://x/2"}])
    assert r == [{"artigo_id": 2, "situacao": "reaproveitado_doi"}] and f.pedidos == ["https://x/2"]


def test_mesmo_pdf_ja_extraido_para_outro_artigo(amb):
    repo, bruto, _ = amb
    AM.registrar_documento(repo, bruto, ExtratorPaginas(), 1, PDF, "envio")
    r, _ = _obter(amb, {"https://y/5": PDF_OK}, [{"artigo_id": 5, "link": "https://y/5"}])
    assert r == [{"artigo_id": 5, "situacao": "reaproveitado_conteudo"}]


def test_pdf_sem_texto_usa_a_api_so_quando_ela_foi_dada(amb):
    r, _ = _obter(amb, {"https://x/1.pdf": (200, "application/pdf", PDF_VAZIO, False, None)}, [{"artigo_id": 1, "link": "https://x/1.pdf"}])
    assert r == [{"artigo_id": 1, "situacao": "sem_texto"}]
    leitor = LeitorApiFalso(paginas=[(1, "Texto transcrito."), (2, "Mais.")])
    repo = amb[0]
    r2 = AM.obter_documentos(repo, amb[1], FetcherFalso({"https://x/1.pdf": (200, "application/pdf", PDF_VAZIO, False, None)}),
                             ExtratorPaginas(), ExtratorHtmlSecoes(), _run(repo), [{"artigo_id": 1, "link": "https://x/1.pdf"}],
                             leitor_api=leitor, dormir=lambda s: None)
    assert r2 == [{"artigo_id": 1, "situacao": "pdf_api"}] and leitor.pedidos == [len(PDF_VAZIO)]
    d = repo.documento_do_artigo(1)
    assert (d["extrator"], d["paginas"]) == ("gemini_pdf", [(1, "Texto transcrito."), (2, "Mais.")])
    assert [c["operacao"] for c in _ch(repo)] == ["baixar", "baixar", "ler_pdf"]


def test_leitura_por_api_que_falha_fica_registrada(amb):
    r, _ = _obter(amb, {"https://x/1.pdf": (200, "application/pdf", PDF_VAZIO, False, None)},
                  [{"artigo_id": 1, "link": "https://x/1.pdf"}], leitor=LeitorApiFalso(erro="http_500"))
    assert r == [{"artigo_id": 1, "situacao": "falha_api: http_500"}]
    assert [(c["operacao"], c["sucesso"]) for c in _ch(amb[0])] == [("baixar", 1), ("ler_pdf", 0)]


def test_pdf_com_pouco_texto_tambem_vai_para_a_api(amb):
    quase = pdf_com_paginas(["Só a capa tem texto.", "", "", "", ""])
    r, _ = _obter(amb, {"https://x/1.pdf": (200, "application/pdf", quase, False, None)}, [{"artigo_id": 1, "link": "https://x/1.pdf"}],
                  leitor=LeitorApiFalso(paginas=[(1, "a"), (2, "b")]))
    assert r == [{"artigo_id": 1, "situacao": "pdf_api"}]


def test_pdf_com_texto_suficiente_nao_chama_a_api(amb):
    leitor = LeitorApiFalso(paginas=[(1, "x")])
    r, _ = _obter(amb, {"https://x/1.pdf": PDF_OK}, [{"artigo_id": 1, "link": "https://x/1.pdf"}], leitor=leitor)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and leitor.pedidos == []


@pytest.mark.parametrize("resposta, situacao", [
    ((200, "application/pdf", PDF[:100], True, None), "truncado"),
    ((200, "application/pdf", b"%PDF-1.4\nquebrado", False, None), "pdf_ilegivel"),
    ((None, "", b"", False, "bloqueado_por_robots"), "falha: bloqueado_por_robots"),
    ((403, "text/html", b"", False, "http_403"), "falha: http_403"),
    ((200, "image/png", b"\x89PNG", False, None), "formato_nao_suportado"),
])
def test_outros_desfechos(amb, resposta, situacao):
    r, _ = _obter(amb, {"https://x/1.pdf": resposta}, [{"artigo_id": 1, "link": "https://x/1.pdf"}])
    assert r == [{"artigo_id": 1, "situacao": situacao}] and amb[0].documento_do_artigo(1) is None
    assert len(_ch(amb[0])) == 1 and not amb[0].conn.in_transaction


def test_sem_link_repetido_e_pausa(amb):
    repo, bruto, _ = amb
    f = FetcherFalso({"https://x/1.pdf": PDF_OK})
    pausas = []
    run = _run(repo)
    itens = [{"artigo_id": 3, "link": None}, {"artigo_id": 1, "link": "https://x/1.pdf"}, {"artigo_id": 1, "link": "https://x/1.pdf"},
             {"artigo_id": 2, "link": 7}, {"artigo_id": 2}]
    r = AM.obter_documentos(repo, bruto, f, ExtratorPaginas(), ExtratorHtmlSecoes(), run, itens, pausa=2, dormir=pausas.append)
    assert [x["situacao"] for x in r] == ["sem_link", "pdf", "ja_tentado", "sem_link", "sem_link"]
    assert f.pedidos == ["https://x/1.pdf"] and pausas == [2]


def test_chave_da_chamada(amb):
    _obter(amb, {"https://x/1.pdf": PDF_OK}, [{"artigo_id": 1, "link": " https://x/1.pdf "}])
    chave = amb[0].conn.execute("SELECT chave_idempotencia FROM chamadas").fetchone()[0]
    assert chave == hash_chave(AM.ETAPA_DOCUMENTO, "falso", 1, "https://x/1.pdf")


def test_segredo_no_erro_nao_aparece_na_situacao(amb):
    r, _ = _obter(amb, {"https://x/1.pdf": (None, "", b"", False, "erro_de_leitura: chave XYZ")},
                  [{"artigo_id": 1, "link": "https://x/1.pdf"}], segredos=("XYZ",))
    assert r == [{"artigo_id": 1, "situacao": "falha: erro_de_leitura: chave ***"}]


def test_falha_ao_gravar_desfaz_o_documento_e_registra_a_chamada(amb, monkeypatch):
    repo = amb[0]

    def explode(*a, **k):
        raise RuntimeError("disco cheio")
    monkeypatch.setattr(repo, "salvar_documento_artigo", explode)
    with pytest.raises(RuntimeError):
        _obter(amb, {"https://x/1.pdf": PDF_OK}, [{"artigo_id": 1, "link": "https://x/1.pdf"}])
    ch = _ch(repo)
    assert len(ch) == 1 and ch[0]["sucesso"] == 0 and ch[0]["erro"].startswith("falha_ao_gravar")


def test_artigo_inexistente_vira_recusado(amb):
    r, _ = _obter(amb, {"https://x/1.pdf": PDF_OK}, [{"artigo_id": 99, "link": "https://x/1.pdf"}])
    assert r == [{"artigo_id": 99, "situacao": "recusado: Artigo inexistente."}] and _ch(amb[0])[0]["sucesso"] == 1
