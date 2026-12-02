"""Rota CORE no pipeline de documentos: so com `--core`, para o artigo que terminou sem documento (inclusive sem link),
busca pelo titulo, escolhe a primeira obra de titulo identico depois de normalizado e com `download_url`, e baixa o
arquivo pelo baixador do projeto. Um 429 da CORE desliga a rota pelo resto da rodada."""
import pytest

from adaptadores.bruto_local import BrutoLocal
from adaptadores.extrator_html_secoes import ExtratorHtmlSecoes
from adaptadores.extrator_paginas import ExtratorPaginas
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import matriz as AM
from apoio_pdf import pdf_com_paginas
from dominio.modelos import RegistroChamada
from dominio.servicos import hash_chave
from test_documentos_dspace import FetcherComRedirecionamento

PDF = pdf_com_paginas(["Texto completo vindo do repositorio."])
OK_PDF = (200, "application/pdf", PDF, False, None)
B = "https://revista.exemplo.br"
D = "https://core.ac.uk/download/1.pdf"
TITULO = "Análise de redes criminosas: uma ferramenta"


class CoreFalsa:
    nome = "core"

    def __init__(self, respostas=None, cota_no=None):
        self.respostas, self.cota_no, self.pedidos = respostas or {}, cota_no, []

    def buscar(self, titulo):
        self.pedidos.append(titulo)
        reg = RegistroChamada(provedor="core", operacao="buscar_titulo", parametros={"q": titulo}, requisitado_em="t",
                              http_status=200, raw=b"{}")
        if self.cota_no is not None and len(self.pedidos) >= self.cota_no:
            reg.erro, reg.http_status = "HTTP 429", 429
            reg.extras["cota_esgotada"] = True
            return [], reg
        return self.respostas.get(titulo, []), reg


def _obra(titulo=TITULO, url=D, doi=None):
    return {"titulo": titulo, "doi": doi, "download_url": url}


@pytest.fixture
def amb(tmp_path):
    repo = RepositorioSQLite(tmp_path / "b.db")
    for i in (1, 2, 3):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"T{i}", link=f"{B}/a/{i}")
    repo.conn.commit()
    yield repo, BrutoLocal(tmp_path / "raw")
    repo.conn.close()


def _obter(amb, respostas, itens, core=None, **k):
    repo, bruto = amb
    f = FetcherComRedirecionamento(respostas)
    run = repo.iniciar_execucao("matriz-buscar-documentos", "h", "{}", None)
    r = AM.obter_documentos(repo, bruto, f, ExtratorPaginas(), ExtratorHtmlSecoes(), run, itens,
                            dormir=lambda s: None, texto_aberto=core, **k)
    return r, f


def _html(corpo="<p>resumo curto</p>"):
    return (200, "text/html", f"<html><body>{corpo}</body></html>".encode(), False, None)


def _item(i=1, titulo=TITULO, link="padrao"):
    return {"artigo_id": i, "titulo": titulo, "link": f"{B}/a/{i}" if link == "padrao" else link}


def test_sem_core_nada_muda(amb):
    r, f = _obter(amb, {f"{B}/a/1": _html()}, [_item()])
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [f"{B}/a/1"]


def test_core_acha_e_baixa(amb):
    core = CoreFalsa({TITULO: [_obra(doi="10.1000/x")]})
    r, f = _obter(amb, {f"{B}/a/1": _html(), D: OK_PDF}, [_item()], core=core)
    assert r == [{"artigo_id": 1, "situacao": "core_pdf"}] and f.pedidos == [f"{B}/a/1", D] and core.pedidos == [TITULO]
    d = amb[0].documento_do_artigo(1)
    assert d["url"] == D and d["doi"] == "10.1000/x"
    chaves = [x[0] for x in amb[0].conn.execute("SELECT chave_idempotencia FROM chamadas ORDER BY chamada_id")]
    assert chaves == [hash_chave(AM.ETAPA_DOCUMENTO, "falso", 1, f"{B}/a/1"),
                      hash_chave(AM.ETAPA_DOCUMENTO, "core", 1, f"titulo:{TITULO}"),
                      hash_chave(AM.ETAPA_DOCUMENTO, "falso", 1, D)]


@pytest.mark.parametrize("titulo_core", [
    "ANÁLISE de redes criminosas — uma ferramenta", "analise de redes criminosas uma ferramenta!",
])
def test_titulo_identico_depois_de_normalizado(amb, titulo_core):
    core = CoreFalsa({TITULO: [_obra(titulo=titulo_core)]})
    r, _ = _obter(amb, {f"{B}/a/1": _html(), D: OK_PDF}, [_item()], core=core)
    assert r == [{"artigo_id": 1, "situacao": "core_pdf"}]


@pytest.mark.parametrize("obras", [
    [_obra(titulo="Análise de redes criminosas")],                          # titulo diferente
    [_obra(titulo=None)], [_obra(url=None)], [_obra(url="ftp://x/1.pdf")], [_obra(url="  ")], [],
    [_obra(titulo="Outro"), _obra(url=None)],
])
def test_sem_obra_valida_mantem_a_situacao(amb, obras):
    core = CoreFalsa({TITULO: obras})
    r, f = _obter(amb, {f"{B}/a/1": _html()}, [_item()], core=core)
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [f"{B}/a/1"]


def test_escolhe_a_primeira_obra_valida(amb):
    d2 = "https://core.ac.uk/download/2.pdf"
    core = CoreFalsa({TITULO: [_obra(titulo="Outro", url=D), _obra(url=d2), _obra(url=D)]})
    r, f = _obter(amb, {f"{B}/a/1": _html(), d2: OK_PDF}, [_item()], core=core)
    assert r == [{"artigo_id": 1, "situacao": "core_pdf"}] and f.pedidos[-1] == d2


@pytest.mark.parametrize("resposta", [
    (403, "text/html", b"", False, "HTTP 403"), (200, "text/html", b"<html>x</html>", False, None),
    (200, "application/pdf", PDF[:20], True, None),
])
def test_download_da_core_que_falha_mantem_a_situacao(amb, resposta):
    core = CoreFalsa({TITULO: [_obra()]})
    r, _ = _obter(amb, {f"{B}/a/1": _html(), D: resposta}, [_item()], core=core)
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and amb[0].documento_do_artigo(1) is None


def test_artigo_sem_link_tambem_usa_a_core(amb):
    core = CoreFalsa({TITULO: [_obra()]})
    r, f = _obter(amb, {D: OK_PDF}, [_item(link=None)], core=core)
    assert r == [{"artigo_id": 1, "situacao": "core_pdf"}] and f.pedidos == [D]


def test_artigo_com_documento_obtido_nao_chama_a_core(amb):
    core = CoreFalsa({TITULO: [_obra()]})
    r, _ = _obter(amb, {f"{B}/a/1": OK_PDF}, [_item()], core=core)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and core.pedidos == []


@pytest.mark.parametrize("pagina, situacao", [
    ((None, "", b"", False, "bloqueado_por_robots"), "falha: bloqueado_por_robots"),
    (_html("<title>Just a moment...</title>"), "bloqueado_desafio"),
])
def test_bloqueio_no_site_original_ainda_tenta_a_core(amb, pagina, situacao):
    core = CoreFalsa({TITULO: [_obra()]})
    r, _ = _obter(amb, {f"{B}/a/1": pagina, D: OK_PDF}, [_item()], core=core)
    assert r == [{"artigo_id": 1, "situacao": "core_pdf"}]


def test_cota_da_core_desliga_a_rota_na_rodada(amb):
    core = CoreFalsa({TITULO: [_obra()]}, cota_no=1)
    itens = [_item(1), _item(2), _item(3)]
    respostas = {f"{B}/a/{i}": _html() for i in (1, 2, 3)}
    r, _ = _obter(amb, respostas, itens, core=core)
    assert [x["situacao"] for x in r] == ["sem_texto_completo"] * 3 and core.pedidos == [TITULO]
    erros = [x[0] for x in amb[0].conn.execute("SELECT erro FROM chamadas WHERE provedor = 'core'")]
    assert erros == ["HTTP 429"]


@pytest.mark.parametrize("titulo", [None, "", "  :: "])
def test_titulo_que_nao_gera_consulta(amb, titulo):
    class SemConsulta(CoreFalsa):
        def buscar(self, t):
            self.pedidos.append(t)
            return [], None

    core = SemConsulta()
    r, _ = _obter(amb, {f"{B}/a/1": _html()}, [_item(titulo=titulo)], core=core)
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}]
    assert amb[0].conn.execute("SELECT count(*) FROM chamadas WHERE provedor = 'core'").fetchone()[0] == 0


def test_core_ja_tentada_na_rodada_nao_repete(amb):
    core = CoreFalsa({TITULO: [_obra(titulo="Outro")]})
    itens = [_item(1), _item(1)]
    r, _ = _obter(amb, {f"{B}/a/1": _html()}, itens, core=core)
    assert core.pedidos == [TITULO]


def test_a_core_usa_o_baixador_compartilhado(monkeypatch, amb):
    chamadas = []
    original = AM._baixar_registrado

    def espiao(*a, **k):
        chamadas.append(k.get("url", a[5] if len(a) > 5 else None))
        return original(*a, **k)

    monkeypatch.setattr(AM, "_baixar_registrado", espiao)
    core = CoreFalsa({TITULO: [_obra()]})
    _obter(amb, {f"{B}/a/1": _html(), D: OK_PDF}, [_item()], core=core)
    assert chamadas == [D]


def test_segredo_no_erro_da_core_e_mascarado(amb):
    class CoreComErro(CoreFalsa):
        def buscar(self, t):
            reg = RegistroChamada(provedor="core", operacao="buscar_titulo", parametros={}, requisitado_em="t",
                                  erro="HTTP 500: chave XYZ123")
            return [], reg

    r, _ = _obter(amb, {f"{B}/a/1": _html()}, [_item()], core=CoreComErro(), segredos=("XYZ123",))
    erros = [x[0] or "" for x in amb[0].conn.execute("SELECT erro FROM chamadas")]
    assert not any("XYZ123" in e for e in erros)


# ====================== linha de comando: --core ======================

@pytest.mark.parametrize("args, nome", [(["--core"], "simulado"), ([], None)])
def test_flag_core_passa_a_fonte_ao_pipeline(ambiente_cli, monkeypatch, args, nome):
    import sys
    import main
    vistos = []

    def falso(*a, **k):
        vistos.append(k.get("texto_aberto"))
        return []

    monkeypatch.setattr(main.matriz_app, "obter_documentos", falso)
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-buscar-documentos", "--simulado", "--limite", "1", *args])
    main.main()
    assert len(vistos) == 1
    assert (vistos[0].nome if vistos[0] is not None else None) == nome


def test_ajuda_da_flag_core():
    import pathlib
    import subprocess
    import sys
    raiz = pathlib.Path(__file__).resolve().parent.parent
    r = subprocess.run([sys.executable, "main.py", "matriz-buscar-documentos", "--help"], cwd=raiz, capture_output=True,
                       text=True, timeout=120, env={"PYTHON_DOTENV_DISABLED": "1", "PATH": "/usr/bin:/bin"})
    assert "--core tenta a CORE pelo título quando o artigo fica sem documento (gratuito, usa CORE_API_KEY)" in \
        " ".join(r.stdout.split())


# ====================== pre-revisao: linhas acrescentadas ======================

def _com_core(amb, respostas, itens, obras, **k):
    core = CoreFalsa({TITULO: obras})
    r, f = _obter(amb, respostas, itens, core=core, **k)
    return r, f, core


def test_resultados_ja_resolvidos_nao_chamam_a_core(amb):
    from test_matriz_documentos import LONGO
    repo, bruto = amb
    # html com texto completo
    r, _, core = _com_core(amb, {f"{B}/a/1": (200, "text/html", LONGO.encode(), False, None)}, [_item(1)], [_obra()])
    assert r[0]["situacao"] == "html" and core.pedidos == []


def test_doi_ja_conhecido_nao_chama_a_core(amb):
    repo, bruto = amb
    AM.registrar_documento(repo, bruto, ExtratorPaginas(), 2, PDF, "envio", doi="10.1000/conhecido")
    r, _, core = _com_core(amb, {}, [_item(1, link="https://doi.org/10.1000/conhecido")], [_obra()])
    assert r[0]["situacao"] == "reaproveitado_doi" and core.pedidos == []


def test_conteudo_ja_conhecido_nao_chama_a_core(amb):
    repo, bruto = amb
    AM.registrar_documento(repo, bruto, ExtratorPaginas(), 2, PDF, "envio")
    r, _, core = _com_core(amb, {f"{B}/a/1": OK_PDF}, [_item(1)], [_obra()])
    assert r[0]["situacao"] == "reaproveitado_conteudo" and core.pedidos == []


def test_parou_por_custo_nao_chama_a_core(amb):
    r, _, core = _com_core(amb, {f"{B}/a/1": _html()}, [_item(1)], [_obra()], max_custo_usd=0)
    assert r[0]["situacao"] == "parou_por_custo" and core.pedidos == []


def test_pdf_lido_pela_api_nao_chama_a_core(amb):
    from test_matriz_documentos import LeitorApiFalso
    vazio = pdf_com_paginas(["", ""])
    r, _, core = _com_core(amb, {f"{B}/a/1": (200, "application/pdf", vazio, False, None)}, [_item(1)], [_obra()],
                           leitor_api=LeitorApiFalso(paginas=[(1, "Lido.")]))
    assert r[0]["situacao"] == "pdf_api" and core.pedidos == []


def test_login_no_site_original_ainda_tenta_a_core(amb):
    r, _, _ = _com_core(amb, {f"{B}/a/1": _html('<form><input type="password"></form>'), D: OK_PDF}, [_item(1)], [_obra()])
    assert r[0]["situacao"] == "core_pdf"


def test_url_malformada_e_ordem_de_escolha(amb):
    d2 = "https://core.ac.uk/download/2.pdf"
    obras = [_obra(url="https://[quebrado/1.pdf"), _obra(url="ftp://x/1.pdf"), _obra(titulo="Outro", url=D), _obra(url=d2)]
    r, f, _ = _com_core(amb, {f"{B}/a/1": _html(), d2: OK_PDF}, [_item(1)], obras)
    assert r[0]["situacao"] == "core_pdf" and f.pedidos[-1] == d2


@pytest.mark.parametrize("conteudo", [b"%PDF-1.4\nquebrado", pdf_com_paginas(["", ""])])
def test_pdf_da_core_que_nao_serve_mantem_a_situacao(amb, conteudo):
    r, _, _ = _com_core(amb, {f"{B}/a/1": _html(), D: (200, "application/pdf", conteudo, False, None)}, [_item(1)], [_obra()])
    assert r[0]["situacao"] == "sem_texto_completo" and amb[0].documento_do_artigo(1) is None


def test_pdf_da_core_ja_conhecido_vira_core_reaproveitado(amb):
    repo, bruto = amb
    AM.registrar_documento(repo, bruto, ExtratorPaginas(), 2, PDF, "envio")
    r, _, _ = _com_core(amb, {f"{B}/a/1": _html(), D: OK_PDF}, [_item(1)], [_obra()])
    assert r[0]["situacao"] == "core_reaproveitado_conteudo" and amb[0].documento_do_artigo(1) is not None


def test_pdf_da_core_com_pouco_texto_vai_para_a_leitura_paga(amb):
    from test_matriz_documentos import LeitorApiFalso
    vazio = pdf_com_paginas(["", ""])
    leitor = LeitorApiFalso(paginas=[(1, "Lido pela API.")])
    r, _, _ = _com_core(amb, {f"{B}/a/1": _html(), D: (200, "application/pdf", vazio, False, None)}, [_item(1)], [_obra()],
                        leitor_api=leitor)
    assert r[0]["situacao"] == "pdf_api" and leitor.pedidos == [len(vazio)]


@pytest.mark.parametrize("doi_core, pagina, link, esperado", [
    ("10.1000/core", "<meta name='citation_doi' content='10.1000/meta'><p>x</p>", None, "10.1000/core"),
    (None, "<meta name='citation_doi' content='10.1000/meta'><p>x</p>", None, "10.1000/meta"),
    (None, "<p>x</p>", "https://doi.org/10.1000/link", "10.1000/link"),
    ("10.1000/core", "<p>x</p>", "https://doi.org/10.1000/link", "10.1000/core"),
    (None, "<meta name='citation_doi' content='10.1000/meta'><p>x</p>", "https://doi.org/10.1000/link", "10.1000/meta"),
])
def test_ordem_do_doi(amb, doi_core, pagina, link, esperado):
    url = link or f"{B}/a/1"
    nada = (404, "text/html", b"", False, "HTTP 404")       # o salto pelo DOI da meta não acha nada: a CORE segue
    r, _, _ = _com_core(amb, {url: (200, "text/html", f"<html><head>{pagina}</head></html>".encode(), False, None),
                              D: OK_PDF, "https://doi.org/10.1000/meta": nada}, [_item(1, link=url)], [_obra(doi=doi_core)])
    assert r[0]["situacao"] == "core_pdf" and amb[0].documento_do_artigo(1)["doi"] == esperado


def test_busca_com_erro_mantem_a_situacao_e_grava_uma_linha(amb):
    class CoreComErro(CoreFalsa):
        def buscar(self, t):
            self.pedidos.append(t)
            return [], RegistroChamada(provedor="core", operacao="buscar_titulo", parametros={}, requisitado_em="t",
                                       http_status=500, erro="HTTP 500: chave XYZ123")

    core = CoreComErro()
    r, _ = _obter(amb, {f"{B}/a/1": _html(), f"{B}/a/2": _html()}, [_item(1), _item(2)], core=core, segredos=("XYZ123",))
    assert [x["situacao"] for x in r] == ["sem_texto_completo"] * 2 and len(core.pedidos) == 2   # 500 nao desliga
    linhas = [x[0] for x in amb[0].conn.execute("SELECT erro FROM chamadas WHERE provedor = 'core' ORDER BY chamada_id")]
    assert linhas == ["HTTP 500: chave ***", "HTTP 500: chave ***"]


@pytest.mark.parametrize("obras, respostas", [([], {}), ([_obra()], {D: (403, "text/html", b"", False, "HTTP 403")})])
def test_sem_link_e_core_sem_sucesso_mantem_sem_link(amb, obras, respostas):
    r, _, _ = _com_core(amb, respostas, [_item(1, link=None)], obras)
    assert r == [{"artigo_id": 1, "situacao": "sem_link"}]


def test_pdf_da_core_recusado_mantem_a_situacao(amb):
    r, _, _ = _com_core(amb, {f"{B}/a/1": _html(), D: OK_PDF}, [_item(1)], [_obra()], max_bytes=len(PDF) - 1)
    assert r[0]["situacao"] == "sem_texto_completo" and amb[0].documento_do_artigo(1) is None
