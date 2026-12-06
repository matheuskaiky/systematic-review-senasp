"""Busca academica no arXiv (`GET /api/query`, resposta em Atom): pedido, limites de paginacao, leitura do XML so com a
biblioteca padrao e sem expandir entidades, erro devolvido pela propria API, leitura de cada entrada, custo por preco
fixo e registro no catalogo de adaptadores. Nenhum teste abre conexao: `chamar` e substituido."""
import ast
import importlib
import inspect
import math
import pathlib

import pytest

import config.settings as S
from adaptadores import REGISTROS
from adaptadores.academico_openalex import AcademicoOpenAlex
from adaptadores.academico_serpapi_scholar import AcademicoSerpApiScholar
from dominio.modelos import ArtigoAcademico, FiltrosAcademicos, PaginaAcademica, Termo

RAIZ = pathlib.Path(__file__).resolve().parent.parent
ARQUIVO = RAIZ / "adaptadores" / "academico_arxiv.py"
UA = "Pesquisa/1.0 (contato: SEU_EMAIL)"
BASE = "http://export.arxiv.org/api/query"
MANUAL = "https://info.arxiv.org/help/api/user-manual.html"
TERMO = Termo("T01", '"facial recognition" AND police', "en", "reconhecimento_identificacao")
ERRO_IDIOMA = "parametro_nao_suportado: idioma_resultados (só a busca do Scholar aceita)"
ERRO_PAGINACAO = "parametro_nao_suportado: paginação fora do limite do arXiv"
ERRO_CORPO = "resposta_inesperada: corpo_invalido"
ERRO_ANOS = "parametro_nao_suportado: ano_inicial/ano_final (o filtro de anos não está ligado ao arXiv)"
ERRO_API = "resposta_inesperada: erro_da_api: "
PRECO = 0.002
ERRO_PRECO = "preco_por_requisicao_usd inválido: use None ou um número maior ou igual a zero"

NS = ('xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/" '
      'xmlns:arxiv="http://arxiv.org/schemas/atom"')


@pytest.fixture
def mod():
    """O modulo do adaptador, importado dentro do teste (a coleta do arquivo nao depende dele)."""
    return importlib.import_module("adaptadores.academico_arxiv")


class _Resp:
    def __init__(self, corpo, status=200):
        self.content = corpo.encode("utf-8") if isinstance(corpo, str) else corpo
        self.text = self.content.decode("utf-8", errors="replace") if isinstance(self.content, bytes) else self.content
        self.status_code, self.ok = status, 200 <= status < 400


_SEM_RESP = object()


def _chamar(monkeypatch, mod, corpo=None, erro=None, http_status=200, resp=_SEM_RESP):
    """Substitui `chamar` do modulo; devolve a lista das chamadas vistas (metodo, url e argumentos nomeados)."""
    vistos = []

    def falso(metodo, url, **kw):
        vistos.append({"metodo": metodo, "url": url, **kw})
        r = resp if resp is not _SEM_RESP else (_Resp(corpo, http_status or 200) if corpo is not None else None)
        return {"resp": r, "http_status": http_status, "latencia_ms": 5, "tentativas": 1, "erro": erro,
                "latencia_total_ms": 7, "historico": [{"tentativa": 1}], "corpo_erro": None}
    monkeypatch.setattr(mod, "chamar", falso)
    return vistos


def _entrada(titulo="Título da obra", id_="http://arxiv.org/abs/2001.00001v1", autores=("Ana Silva", "Bruno Souza"),
             publicado="2020-01-02T03:04:05Z", resumo="Um resumo.", extra=""):
    """Uma `entry` do Atom; o valor `None` omite o elemento."""
    partes = ["<entry>"]
    if id_ is not None:
        partes.append(f"<id>{id_}</id>")
    if publicado is not None:
        partes.append(f"<published>{publicado}</published>")
    if titulo is not None:
        partes.append(f"<title>{titulo}</title>")
    if resumo is not None:
        partes.append(f"<summary>{resumo}</summary>")
    for nome in autores:
        partes.append(f"<author><name>{nome}</name></author>")
    partes.append(extra)
    partes.append('<link href="http://arxiv.org/abs/2001.00001v1" rel="alternate" type="text/html"/>')
    partes.append("</entry>")
    return "".join(partes)


def _feed(*entradas, total="1", prologo='<?xml version="1.0" encoding="UTF-8"?>\n'):
    """Um `feed` do Atom como o arXiv devolve; `total=None` omite `opensearch:totalResults`."""
    tot = "" if total is None else f"<opensearch:totalResults>{total}</opensearch:totalResults>"
    return (f"{prologo}<feed {NS}><title>arXiv Query</title><id>http://arxiv.org/api/x</id>{tot}"
            "<opensearch:startIndex>0</opensearch:startIndex><opensearch:itemsPerPage>20</opensearch:itemsPerPage>"
            + "".join(entradas) + "</feed>")


def _erro_api(resumo):
    return _feed(_entrada(titulo="Error", id_="http://arxiv.org/api/errors#incorrect_id_format", autores=("arXiv api core",),
                          publicado="2007-02-27T16:02:02-05:00", resumo=resumo), total="1")


def _filtros(por=20, idioma=None, ano_inicial=None, ano_final=None):
    return FiltrosAcademicos(ano_inicial=ano_inicial, ano_final=ano_final, por_pagina=por, idioma_resultados=idioma)


def _adaptador(mod, preco=PRECO, **kw):
    return mod.AcademicoArxiv(UA, preco_por_requisicao_usd=preco, **kw)


def _sem_custo(reg):
    assert reg.custo_usd is None and "custo_origem" not in reg.extras


# ---------------------------------------------------------------- classe, construtor e documentacao
def test_classe_assinatura_e_nome(mod):
    cls = mod.AcademicoArxiv
    assert getattr(cls, "nome", None) == "arxiv_busca"
    sig = inspect.signature(cls.__init__)
    assert list(sig.parameters) == ["self", "user_agent", "base_url", "timeout", "preco_por_requisicao_usd"]
    assert {n: p.default for n, p in sig.parameters.items() if n not in ("self", "user_agent")} == {
        "base_url": BASE, "timeout": 30, "preco_por_requisicao_usd": None}
    assert list(inspect.signature(cls.buscar_pagina).parameters) == ["self", "termo", "inicio", "filtros"]


def test_docstring_do_modulo_cita_o_manual(mod):
    assert MANUAL in (mod.__doc__ or "")


def _importados():
    arvore = ast.parse(ARQUIVO.read_text(encoding="utf-8"))
    nomes = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            nomes.update(a.name for a in no.names)
        elif isinstance(no, ast.ImportFrom) and no.module:
            nomes.add(no.module)
    return nomes


def test_leitura_do_xml_so_com_a_biblioteca_padrao(mod):
    nomes = _importados()
    assert "xml.etree.ElementTree" in nomes or any(n == "xml.etree" for n in nomes)
    proibidos = ("lxml", "defusedxml", "bs4", "html5lib", "xmltodict", "untangle", "feedparser")
    assert not [n for n in nomes if n.split(".")[0] in proibidos]


def test_saldo_devolve_none_sem_chamar(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _feed())
    assert _adaptador(mod).saldo() is None and vistos == []


# ---------------------------------------------------------------- pedido
def test_pedido(monkeypatch, mod):
    corpo = _feed(total="0")
    vistos = _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, 40, _filtros(20))
    assert len(vistos) == 1
    v = vistos[0]
    assert v["metodo"] == "GET" and v["url"] == BASE
    assert v["params"] == {"search_query": 'all:"facial recognition" AND police', "start": 40, "max_results": 20}
    assert v["headers"] == {"User-Agent": UA} and v["timeout"] == 30
    assert v["espera_base"] == 3 and "max_tentativas" not in v
    reg = pag.chamada
    assert isinstance(pag, PaginaAcademica) and pag.artigos == [] and pag.total_reportado == 0
    assert reg.provedor == "arxiv_busca" and reg.operacao == "buscar_pagina" and reg.erro is None
    assert reg.parametros == {"search_query": 'all:"facial recognition" AND police', "start": 40, "max_results": 20}
    assert reg.requisitado_em and reg.http_status == 200 and reg.latencia_ms == 5 and reg.tentativas == 1
    assert reg.extras["latencia_total_ms"] == 7 and reg.extras["historico"] == [{"tentativa": 1}]
    assert reg.raw == corpo.encode("utf-8") and reg.raw_ext == "xml"


def test_base_url_e_timeout_configurados(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _feed())
    mod.AcademicoArxiv(UA, base_url="http://local:9/api/query", timeout=7).buscar_pagina(TERMO, 0, _filtros())
    assert vistos[0]["url"] == "http://local:9/api/query" and vistos[0]["timeout"] == 7


@pytest.mark.parametrize("consulta, esperado", [
    ("ti:police", "all:ti:police"), ("   ", "all:   "), ("", "all:"), ("a ANDNOT b", "all:a ANDNOT b"),
])
def test_consulta_vai_como_esta_depois_do_prefixo(monkeypatch, mod, consulta, esperado):
    vistos = _chamar(monkeypatch, mod, _feed())
    _adaptador(mod).buscar_pagina(Termo("T98", consulta, "en", "g"), 0, _filtros())
    assert vistos[0]["params"]["search_query"] == esperado


# ---------------------------------------------------------------- recusas sem chamada
@pytest.mark.parametrize("idioma", ["lang_pt", "en", "  ", False, 0, [], {}, 0.0, True])
def test_idioma_dos_resultados_recusado_sem_chamar(monkeypatch, mod, idioma):
    vistos = _chamar(monkeypatch, mod, _feed(_entrada()))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros(idioma=idioma))
    assert vistos == [] and pag.artigos == [] and pag.total_reportado is None
    assert pag.chamada.erro == ERRO_IDIOMA and pag.chamada.provedor == "arxiv_busca"
    assert pag.chamada.parametros == {}
    _sem_custo(pag.chamada)


@pytest.mark.parametrize("idioma", ["", None])
def test_idioma_vazio_conta_como_ausente(monkeypatch, mod, idioma):
    vistos = _chamar(monkeypatch, mod, _feed())
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros(idioma=idioma))
    assert len(vistos) == 1 and pag.chamada.erro is None


def test_espera_entre_tentativas_de_3_segundos(monkeypatch, mod):
    """O manual pede 3 s entre chamadas: as novas tentativas da camada HTTP esperam 3, 9 e 27 s."""
    vistos = _chamar(monkeypatch, mod, _feed())
    _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert len(vistos) == 1 and vistos[0]["espera_base"] == 3 and "max_tentativas" not in vistos[0]


@pytest.mark.parametrize("ano_inicial, ano_final", [
    (2020, None), (None, 2020), (2019, 2021), (0, None), (None, 0), (0, 0), (False, None), (None, ""),
    ("2020", None), (2021, 2019),
])
def test_filtro_de_anos_recusado_sem_chamar(monkeypatch, mod, ano_inicial, ano_final):
    vistos = _chamar(monkeypatch, mod, _feed(_entrada()))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros(ano_inicial=ano_inicial, ano_final=ano_final))
    assert vistos == [] and pag.artigos == [] and pag.total_reportado is None
    assert pag.chamada.erro == ERRO_ANOS and pag.chamada.provedor == "arxiv_busca" and pag.chamada.parametros == {}
    _sem_custo(pag.chamada)


@pytest.mark.parametrize("por, inicio", [(0, 0), (20, 10), (20, 30000), ("20", -1)])
def test_filtro_de_anos_e_conferido_antes_da_paginacao(monkeypatch, mod, por, inicio):
    vistos = _chamar(monkeypatch, mod, _feed())
    pag = _adaptador(mod).buscar_pagina(TERMO, inicio, _filtros(por, ano_inicial=2020))
    assert vistos == [] and pag.chamada.erro == ERRO_ANOS and pag.chamada.parametros == {}


def test_idioma_e_conferido_antes_do_filtro_de_anos(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _feed())
    pag = _adaptador(mod).buscar_pagina(TERMO, 10, _filtros(por=0, idioma="lang_pt", ano_inicial=2020, ano_final=2021))
    assert vistos == [] and pag.chamada.erro == ERRO_IDIOMA and pag.chamada.parametros == {}


def test_idioma_e_conferido_antes_da_paginacao(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _feed())
    pag = _adaptador(mod).buscar_pagina(TERMO, 5, _filtros(por=0, idioma="lang_pt"))
    assert vistos == [] and pag.chamada.erro == ERRO_IDIOMA


@pytest.mark.parametrize("por, inicio", [
    (20, 0), (20, 20), (1, 0), (1, 29999), (2000, 0), (2000, 28000), (20, 29980), (7, 29988), (100, 29900),
    (1500, 28500),                                                  # 28500 + 1500 = 30000: no limite, aceito
])
def test_paginacao_aceita(monkeypatch, mod, por, inicio):
    vistos = _chamar(monkeypatch, mod, _feed())
    pag = _adaptador(mod).buscar_pagina(TERMO, inicio, _filtros(por))
    assert pag.chamada.erro is None and len(vistos) == 1
    assert vistos[0]["params"]["start"] == inicio and vistos[0]["params"]["max_results"] == por


def _recusada(monkeypatch, mod, por, inicio):
    vistos = _chamar(monkeypatch, mod, _feed(_entrada()))
    pag = _adaptador(mod).buscar_pagina(TERMO, inicio, _filtros(por))
    assert vistos == [] and pag.artigos == [] and pag.total_reportado is None
    assert pag.chamada.erro == ERRO_PAGINACAO and pag.chamada.provedor == "arxiv_busca"
    assert pag.chamada.parametros == {}
    _sem_custo(pag.chamada)


@pytest.mark.parametrize("por, inicio", [
    # por_pagina fora de 1..2000 ou de tipo errado
    (0, 0), (2001, 0), (-20, 0), (True, 0), (False, 0), ("20", 0), (0.5, 0), (20.0, 0), (None, 0), ([20], 0),
    (10 ** 30, 0),
    # inicio negativo, de tipo errado ou fora do multiplo
    (20, -1), (20, -20), (20, True), (1, True), (20, False), (20, "0"), (20, None), (20, 0.0), (20, 20.0), (20, [0]),
    (20, 10), (20, 1), (2000, 1000), (7, 30),
    # inicio + por acima de 30.000
    (20, 30000), (1, 30000), (2000, 30000), (1500, 30000), (100, 30000), (7, 29995), (2000, 28000 + 2000 * 2),
    (20, 10 ** 30), (2000, 10 ** 30),
])
def test_paginacao_recusada_sem_chamar(monkeypatch, mod, por, inicio):
    _recusada(monkeypatch, mod, por, inicio)


POR_INVALIDOS = [0, None, "20", True, 0.5, -1, 2001, False, [20]]
INICIOS = [0, 5, 20, -1, None, "0", True, 0.5, 10 ** 30, [0]]


@pytest.mark.parametrize("por", POR_INVALIDOS)
@pytest.mark.parametrize("inicio", INICIOS)
def test_por_pagina_invalido_e_conferido_antes_do_inicio(monkeypatch, mod, por, inicio):
    """`por_pagina` e conferido primeiro: com ele invalido, nenhum `inicio` provoca resto, soma ou excecao."""
    _recusada(monkeypatch, mod, por, inicio)


@pytest.mark.parametrize("inicio", [-1, None, "0", True, False, 0.5, 20.0, [0], 10, 10 ** 30, 30000])
@pytest.mark.parametrize("por", [1, 20, 2000])
def test_inicio_invalido_com_por_pagina_valido(monkeypatch, mod, por, inicio):
    if por == 1 and inicio == 10:
        inicio = 30001                                              # multiplo de 1: so o limite de 30.000 recusa
    _recusada(monkeypatch, mod, por, inicio)


# ---------------------------------------------------------------- erros de HTTP e de rede
@pytest.mark.parametrize("status", [429, 503])
def test_429_e_503_marcam_cota_esgotada(monkeypatch, mod, status):
    corpo = _feed(_entrada())
    _chamar(monkeypatch, mod, corpo, erro=f"HTTP {status}: limite", http_status=status)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.total_reportado is None and pag.chamada.erro == f"HTTP {status}: limite"
    assert pag.chamada.extras["cota_esgotada"] is True and pag.chamada.http_status == status
    assert pag.chamada.raw == corpo.encode("utf-8")                                 # o corpo do erro fica guardado
    assert pag.chamada.raw_ext == "xml"
    _sem_custo(pag.chamada)


@pytest.mark.parametrize("status", [500, 400, 404])
def test_outro_erro_http_nao_marca_cota_nem_le_o_corpo(monkeypatch, mod, status):
    corpo = _feed(_entrada())
    _chamar(monkeypatch, mod, corpo, erro=f"HTTP {status}: x", http_status=status)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.total_reportado is None and pag.chamada.erro == f"HTTP {status}: x"
    assert "cota_esgotada" not in pag.chamada.extras
    assert pag.chamada.raw == corpo.encode("utf-8") and pag.chamada.raw_ext == "xml"   # o corpo do erro fica guardado
    _sem_custo(pag.chamada)


def test_erro_de_rede(monkeypatch, mod):
    _chamar(monkeypatch, mod, None, erro="ConnectionError('x')", http_status=None)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    reg = pag.chamada
    assert pag.artigos == [] and pag.total_reportado is None
    assert reg.erro == "ConnectionError('x')" and reg.raw is None and reg.http_status is None
    assert "cota_esgotada" not in reg.extras and reg.extras["historico"] == [{"tentativa": 1}]
    _sem_custo(reg)


# ---------------------------------------------------------------- corpos invalidos (nunca levanta)
RISO = ('<!DOCTYPE lolz [<!ENTITY lol "lol">'
        + "".join(f'<!ENTITY lol{i} "{("&lol" + (str(i - 1) if i > 1 else "") + ";") * 10}">' for i in range(1, 10))
        + "]>")


@pytest.mark.parametrize("corpo", [
    pytest.param("nao e xml", id="texto"), pytest.param("", id="vazio"), pytest.param("   ", id="espacos"),
    pytest.param('{"feed": []}', id="json"), pytest.param("<feed>", id="xml-incompleto"),
    pytest.param(_feed(_entrada())[:-10], id="feed-cortado"),
    pytest.param("<feed><entry><title>A</title></entry></feed>", id="feed-sem-namespace"),
    pytest.param('<rss version="2.0"><channel><item><title>A</title></item></channel></rss>', id="rss"),
    pytest.param('<entry xmlns="http://www.w3.org/2005/Atom"><title>A</title></entry>', id="entry-na-raiz"),
    pytest.param('<feed xmlns="http://example.org/outro"><entry><title>A</title></entry></feed>', id="outro-namespace"),
    pytest.param(b"\xff\xfe\x00\x01", id="bytes-que-nao-sao-texto"),
    pytest.param(_feed(_entrada()) + "<feed/>", id="duas-raizes"),
    # o corpo e decodificado como UTF-8 estrito antes de tudo: um byte invalido recusa o feed inteiro
    pytest.param(_feed(_entrada()).encode("utf-8").replace("Título".encode(), b"T\xc3"), id="utf8-invalido-no-titulo"),
    pytest.param(_feed(_entrada()).encode("utf-8").replace(b"Um resumo.", b"Um \xff resumo."), id="utf8-invalido-no-resumo"),
    pytest.param(_feed(_entrada()).encode("utf-16"), id="feed-valido-em-utf16"),
    pytest.param(_feed(_entrada()).encode("latin-1"), id="feed-em-latin1"),
])
def test_corpo_invalido(monkeypatch, mod, corpo):
    _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.total_reportado is None and pag.chamada.erro == ERRO_CORPO
    assert pag.chamada.raw_ext == "xml"
    _sem_custo(pag.chamada)


@pytest.mark.parametrize("corpo", [
    # entidade interna que o leitor expandiria num feed valido: a recusa vem antes da leitura
    pytest.param('<?xml version="1.0"?><!DOCTYPE feed [<!ENTITY t "Título expandido">]>'
                 + _feed(_entrada(titulo="&t;"), prologo=""), id="entidade-usada-no-titulo"),
    pytest.param('<!DOCTYPE feed>' + _feed(_entrada(), prologo=""), id="doctype-sem-entidade"),
    pytest.param(RISO + _feed(_entrada(titulo="&lol9;"), prologo=""), id="bilhao-de-risos"),
    pytest.param(_feed(_entrada(resumo="<![CDATA[ <!ENTITY x 'y'> ]]>")), id="entity-num-cdata"),
    pytest.param(_feed(_entrada(resumo="<![CDATA[ <!DOCTYPE x> ]]>")), id="doctype-num-cdata"),
    pytest.param(_feed(_entrada(extra="<!-- <!ENTITY x 'y'> -->")), id="entity-num-comentario"),
])
def test_declaracao_de_entidade_ou_doctype_recusada_sem_ler(monkeypatch, mod, corpo):
    _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.total_reportado is None and pag.chamada.erro == ERRO_CORPO
    _sem_custo(pag.chamada)


@pytest.mark.parametrize("comentario", ["<!-- <!entity x 'y'> -->", "<!-- <!doctype x> -->", "<!-- <!Entity -->"])
def test_declaracao_em_outra_caixa_nao_e_recusada(monkeypatch, mod, comentario):
    """A procura de `<!DOCTYPE`/`<!ENTITY` diferencia maiusculas: num comentario, outra caixa e so texto."""
    _chamar(monkeypatch, mod, _feed(_entrada(extra=comentario)))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro is None and [a.titulo for a in pag.artigos] == ["Título da obra"]


def test_declaracao_recusada_nao_chega_ao_leitor_de_xml(monkeypatch, mod):
    """Com `<!DOCTYPE`/`<!ENTITY` no corpo, nenhuma funcao de leitura do ElementTree e chamada."""
    import xml.etree.ElementTree as ET
    chamadas = []
    for nome in ("fromstring", "XML", "parse", "iterparse", "XMLParser", "XMLPullParser", "fromstringlist"):
        original = getattr(ET, nome)

        def espiao(*a, _o=original, _n=nome, **kw):
            chamadas.append(_n)
            return _o(*a, **kw)
        monkeypatch.setattr(ET, nome, espiao)
        if hasattr(mod, nome):
            monkeypatch.setattr(mod, nome, espiao)
    for apelido in ("ET", "ElementTree", "etree"):
        alvo = getattr(mod, apelido, None)
        if alvo is not None and alvo is not ET and hasattr(alvo, "fromstring"):
            pytest.fail(f"o modulo usa um leitor de XML diferente do ElementTree: {alvo!r}")
    _chamar(monkeypatch, mod, RISO + _feed(_entrada(titulo="&lol9;"), prologo=""))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro == ERRO_CORPO and chamadas == []
    _chamar(monkeypatch, mod, _feed(_entrada()))                    # controle: um corpo sem declaracao e lido
    assert _adaptador(mod).buscar_pagina(TERMO, 0, _filtros()).chamada.erro is None and chamadas


def test_declaracao_em_utf16_tambem_e_recusada(monkeypatch, mod):
    """O corpo em UTF-16 esconde `<!ENTITY` de uma busca de bytes; a entidade nunca chega ao artigo."""
    texto = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE feed [<!ENTITY t "Expandido">]>' + _feed(
        _entrada(titulo="&t;"), prologo="")
    _chamar(monkeypatch, mod, texto.encode("utf-16"))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.chamada.erro == ERRO_CORPO
    _sem_custo(pag.chamada)


def test_resposta_ausente_sem_erro_vira_corpo_invalido(monkeypatch, mod):
    _chamar(monkeypatch, mod, resp=None, http_status=200)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.chamada.erro == ERRO_CORPO
    _sem_custo(pag.chamada)


def test_resposta_sem_conteudo_vira_corpo_invalido(monkeypatch, mod):
    r = _Resp(b"")
    r.content, r.text = None, None
    _chamar(monkeypatch, mod, resp=r, http_status=200)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.chamada.erro == ERRO_CORPO
    _sem_custo(pag.chamada)


@pytest.mark.parametrize("corpo", [
    pytest.param(_feed(total="1"), id="feed-sem-entradas"),
    pytest.param(_feed("<entry/>"), id="entrada-vazia"),
    pytest.param(_feed("<entry><title/><author/><author><name/></author></entry>"), id="elementos-vazios"),
    pytest.param(_feed(_entrada(extra="<title>Segundo</title>")), id="dois-titulos"),
    pytest.param(_feed(_entrada(titulo="A <b>negrito</b> B")), id="titulo-com-filho"),
    pytest.param(_feed(_entrada(publicado="<x>2020</x>")), id="data-com-filho"),
    pytest.param(_feed(_entrada(), total="<x>5</x>"), id="total-com-filho"),
    pytest.param(_feed(_entrada(extra="<entry><title>Aninhada</title></entry>")), id="entrada-aninhada"),
    pytest.param(_feed(_entrada(extra="<x>" * 5000 + "</x>" * 5000)), id="aninhamento-profundo"),
    pytest.param(_feed('<entry xmlns="http://example.org/outro"><title>Outro</title></entry>'), id="entrada-de-outro-ns"),
    pytest.param(_feed(_entrada(titulo="T\U0001F600 ç")), id="fora-do-bmp"),
])
def test_formatos_estranhos_nunca_levantam(monkeypatch, mod, corpo):
    _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert isinstance(pag, PaginaAcademica) and pag.chamada.erro in (None, ERRO_CORPO)
    assert all(isinstance(a, ArtigoAcademico) and isinstance(a.titulo, str) and a.titulo for a in pag.artigos)


# ---------------------------------------------------------------- erro devolvido pela API
@pytest.mark.parametrize("resumo, mensagem", [
    ("incorrect id format for 1234.12345", "incorrect id format for 1234.12345"),
    ("  \n  max_results não pode passar de 2000 \t\n", "max_results não pode passar de 2000"),
    ("x" * 200, "x" * 200), ("x" * 201, "x" * 200), ("  " + "y" * 300 + "  ", "y" * 200),
    ("linha 1\n  linha 2", "linha 1\n  linha 2"),                   # so as pontas sao aparadas
])
def test_entrada_de_erro_da_api(monkeypatch, mod, resumo, mensagem):
    _chamar(monkeypatch, mod, _erro_api(resumo))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.total_reportado is None
    assert pag.chamada.erro == ERRO_API + mensagem and pag.chamada.raw_ext == "xml"
    _sem_custo(pag.chamada)


@pytest.mark.parametrize("titulo", [" Error ", "\nError\t", "  Error"])
def test_titulo_error_aparado_conta_como_erro(monkeypatch, mod, titulo):
    corpo = _feed(_entrada(titulo=titulo, resumo="motivo"), total="1")
    _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.total_reportado is None and pag.chamada.erro == ERRO_API + "motivo"
    _sem_custo(pag.chamada)


@pytest.mark.parametrize("titulo", ["error", "ERROR", "Error!", "Erro", "Error de leitura"])
def test_titulo_parecido_com_error_e_artigo(monkeypatch, mod, titulo):
    _chamar(monkeypatch, mod, _feed(_entrada(titulo=titulo), total="1"))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro is None and [a.titulo for a in pag.artigos] == [titulo]


@pytest.mark.parametrize("resumo", [None, "", "   \n"])
def test_erro_da_api_sem_resumo(monkeypatch, mod, resumo):
    _chamar(monkeypatch, mod, _erro_api(resumo))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.total_reportado is None
    assert pag.chamada.erro == "resposta_inesperada: erro_da_api: "
    _sem_custo(pag.chamada)


@pytest.mark.parametrize("corpo, titulos", [
    pytest.param(_feed("<entry/>"), [], id="entrada-vazia"),
    pytest.param(_feed("<entry><title>  </title></entry>"), [], id="titulo-em-branco"),
    pytest.param(_feed('<entry xmlns="http://example.org/outro"><title>Outro</title></entry>'), [], id="outro-ns"),
    pytest.param(_feed('<entry xmlns="http://example.org/outro"><title>Outro</title></entry>', _entrada(titulo="A")),
                 ["A"], id="outro-ns-e-atom"),
])
def test_entradas_sem_titulo_ou_de_outro_namespace_sao_ignoradas(monkeypatch, mod, corpo, titulos):
    _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro is None and [a.titulo for a in pag.artigos] == titulos
    assert pag.chamada.custo_usd == PRECO


@pytest.mark.parametrize("outra", [
    pytest.param("<entry/>", id="entrada-vazia"), pytest.param(_entrada(titulo=""), id="titulo-vazio"),
    pytest.param(_entrada(titulo="   "), id="titulo-em-branco"),
])
def test_error_ao_lado_de_entrada_sem_titulo_e_artigo(monkeypatch, mod, outra):
    """As entradas do Atom sao contadas antes de pular as sem titulo: `Error` com outra entrada e um artigo."""
    _chamar(monkeypatch, mod, _feed(_entrada(titulo="Error", resumo="motivo"), outra, total="2"))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro is None and [a.titulo for a in pag.artigos] == ["Error"]
    assert pag.artigos[0].posicao == 1


def test_error_com_entrada_de_outro_namespace_continua_erro(monkeypatch, mod):
    """Uma `entry` fora do namespace do Atom nao conta: a unica entrada do Atom e o erro da API."""
    corpo = _feed(_entrada(titulo="Error", resumo="motivo"),
                  '<entry xmlns="http://example.org/outro"><title>Outro</title></entry>', total="1")
    _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.chamada.erro == ERRO_API + "motivo"


def test_titulo_error_com_outras_entradas_e_artigo(monkeypatch, mod):
    """So a entrada unica de titulo `Error` e o erro da API; ao lado de outras, e um artigo como os demais."""
    _chamar(monkeypatch, mod, _feed(_entrada(titulo="Error"), _entrada(titulo="Outro"), total="2"))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro is None and [a.titulo for a in pag.artigos] == ["Error", "Outro"]


# ---------------------------------------------------------------- leitura de cada entrada
def _uma(monkeypatch, mod, entrada, inicio=40):
    _chamar(monkeypatch, mod, _feed(entrada))
    pag = _adaptador(mod).buscar_pagina(TERMO, inicio, _filtros(20))
    assert pag.chamada.erro is None
    return pag.artigos


def test_entrada_completa(monkeypatch, mod):
    assert _uma(monkeypatch, mod, _entrada()) == [ArtigoAcademico(
        titulo="Título da obra", link="http://arxiv.org/abs/2001.00001v1",
        autores_publicacao="Ana Silva, Bruno Souza, 2020", ano=2020, snippet="Um resumo.", citacoes=None, posicao=41)]


@pytest.mark.parametrize("titulo", ["", "   ", "\n\t ", None])
def test_entrada_sem_titulo_e_ignorada(monkeypatch, mod, titulo):
    assert _uma(monkeypatch, mod, _entrada(titulo=titulo)) == []


@pytest.mark.parametrize("titulo, esperado", [
    ("  Título  \n", "Título"), ("Um  título", "Um título"), ("\tA", "A"),
    ("Deep Learning\n  for Face\tRecognition", "Deep Learning for Face Recognition"),
    ("A \r\n B", "A B"), ("&lt;Ana&gt; &amp; Bruno", "<Ana> & Bruno"),
])
def test_titulo_com_espacos_internos_juntados(monkeypatch, mod, titulo, esperado):
    assert _uma(monkeypatch, mod, _entrada(titulo=titulo))[0].titulo == esperado


@pytest.mark.parametrize("id_, esperado", [
    ("http://arxiv.org/abs/2001.00001v1", "http://arxiv.org/abs/2001.00001v1"),
    ("  http://arxiv.org/abs/2001.00001v1 \n", "http://arxiv.org/abs/2001.00001v1"),
    ("", None), ("   ", None), (None, None),
])
def test_link_pelo_id(monkeypatch, mod, id_, esperado):
    assert _uma(monkeypatch, mod, _entrada(id_=id_))[0].link == esperado


@pytest.mark.parametrize("publicado, esperado", [
    ("2020-01-02T03:04:05Z", 2020), ("1999-12-31T23:59:59Z", 1999), ("1000-01-01", 1000), ("9999-01-01", 9999),
    ("  2020-01-01", 2020), ("\n\t2020-01-01T00:00:00Z  ", 2020),                # o texto e aparado antes
    ("2020", None), ("2020x", None), ("2020/01/01", None), ("20201-01-01", None),   # 4 digitos seguidos de "-"
    ("\u0662\u0660\u0662\u0660-01-01", None), ("\uff12\uff10\uff12\uff10-01-01", None),  # so digitos ASCII
    ("abcd", None), ("", None), ("   ", None), ("0999-01-01T00:00:00Z", None), ("0000-01-01", None),
    ("202", None), ("20a0-01-01", None), ("-2020-01-01", None), (None, None),
])
def test_ano_pela_data_de_publicacao(monkeypatch, mod, publicado, esperado):
    assert _uma(monkeypatch, mod, _entrada(publicado=publicado))[0].ano == esperado


@pytest.mark.parametrize("autores, publicado, esperado", [
    (("A", "B", "C"), "2020-01-02T00:00:00Z", "A, B, C, 2020"),
    (("A", "B", "C", "D"), "2020-01-02T00:00:00Z", "A, B, C, 2020"),                 # so os tres primeiros
    (("A", "B", "C", "D", "E"), None, "A, B, C"),
    ((), "2020-01-02T00:00:00Z", "2020"),
    (("A", "B"), None, "A, B"),
    (("A", "B"), "abcd", "A, B"), (("A",), "2020", "A"),
    ((), None, None), ((), "abcd", None),
    (("", "  ", "\n", "Ana"), None, "Ana"),                                          # nomes vazios nao contam
    (("", "A", "  ", "B", "C", "D"), "2021-05-05", "A, B, C, 2021"),
    (("  Ana Silva  ", "\tBruno\n"), "2020-03-04", "Ana Silva, Bruno, 2020"),
])
def test_autores_publicacao(monkeypatch, mod, autores, publicado, esperado):
    assert _uma(monkeypatch, mod, _entrada(autores=autores, publicado=publicado))[0].autores_publicacao == esperado


def test_autor_sem_nome_e_pulado(monkeypatch, mod):
    extra = "<author/><author><name></name></author><author><x>Ana</x></author>"
    entrada = _entrada(autores=(), extra=extra + "<author><name>Bruno</name></author>", publicado=None)
    assert _uma(monkeypatch, mod, entrada)[0].autores_publicacao == "Bruno"


def test_nome_de_autor_fora_do_namespace_do_atom_nao_conta(monkeypatch, mod):
    extra = '<author><name xmlns="http://example.org/outro">Fora</name></author><arxiv:affiliation>Lab</arxiv:affiliation>'
    entrada = _entrada(autores=("Ana",), extra=extra, publicado=None)
    assert _uma(monkeypatch, mod, entrada)[0].autores_publicacao == "Ana"


@pytest.mark.parametrize("campo, entrada, esperado", [
    ("titulo", _entrada(titulo="A <b>B</b> C"), "A B C"),
    ("titulo", _entrada(titulo="<i>Só</i> o filho"), "Só o filho"),
    ("titulo", _entrada(titulo="Face<sub>2</sub>Face"), "Face2Face"),
    ("snippet", _entrada(resumo="Um <em>resumo</em>\n com <b>filhos</b>."), "Um resumo com filhos."),
    ("autores_publicacao", _entrada(autores=("Ana <x>Silva</x>",), publicado="2020-01-01"), "Ana Silva, 2020"),
    ("link", _entrada(id_=" http://arxiv.org/abs/<x>1</x> "), "http://arxiv.org/abs/1"),
    ("ano", _entrada(publicado="<x>2020</x>-01-01"), 2020),
])
def test_texto_dos_elementos_inclui_os_filhos(monkeypatch, mod, campo, entrada, esperado):
    assert getattr(_uma(monkeypatch, mod, entrada)[0], campo) == esperado


def test_total_com_filho_le_todo_o_texto(monkeypatch, mod):
    _chamar(monkeypatch, mod, _feed(total="1<x>2</x>3"))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro is None and pag.total_reportado == 123


@pytest.mark.parametrize("resumo, esperado", [
    ("Um resumo.", "Um resumo."), ("  Um\n  resumo\tlongo.  \n", "Um resumo longo."), ("", None), ("  \n\t", None),
    (None, None),
])
def test_snippet_pelo_resumo(monkeypatch, mod, resumo, esperado):
    assert _uma(monkeypatch, mod, _entrada(resumo=resumo))[0].snippet == esperado


def test_citacoes_sempre_vazias(monkeypatch, mod):
    extra = "<arxiv:comment>12 citations</arxiv:comment><citacoes>5</citacoes>"
    assert _uma(monkeypatch, mod, _entrada(extra=extra))[0].citacoes is None


@pytest.mark.parametrize("inicio, esperado", [(0, [1, 2, 3]), (40, [41, 42, 43]), (29980, [29981, 29982, 29983])])
def test_posicao_conta_so_as_entradas_mantidas(monkeypatch, mod, inicio, esperado):
    corpo = _feed(_entrada(titulo="A"), _entrada(titulo=""), _entrada(titulo="B"), _entrada(titulo=None),
                  _entrada(titulo="   "), _entrada(titulo="C"), total="6")
    _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, inicio, _filtros(20))
    assert pag.chamada.erro is None
    assert [a.titulo for a in pag.artigos] == ["A", "B", "C"]
    assert [a.posicao for a in pag.artigos] == esperado
    assert all(isinstance(a, ArtigoAcademico) for a in pag.artigos)


def test_resultados_vazios_sao_sucesso(monkeypatch, mod):
    _chamar(monkeypatch, mod, _feed(total="0"))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.total_reportado == 0 and pag.chamada.erro is None
    assert pag.chamada.custo_usd == PRECO


# ---------------------------------------------------------------- total reportado
@pytest.mark.parametrize("total, esperado", [
    ("0", 0), ("123", 123), (str(2 ** 63 - 1), 2 ** 63 - 1),
    ("-1", None), ("1.5", None), (str(2 ** 63), None), ("abc", None), (None, None), ("", None), ("   ", None),
    ("+5", None), ("007", None), ("1e3", None), ("1_000", None), ("٣", None), ("9" * 5000, None),
])
def test_total_reportado(monkeypatch, mod, total, esperado):
    _chamar(monkeypatch, mod, _feed(total=total))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro is None and pag.total_reportado == esperado


def test_total_fora_do_namespace_do_opensearch_nao_conta(monkeypatch, mod):
    corpo = _feed(total=None).replace("</feed>", "<totalResults>5</totalResults></feed>")
    _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro is None and pag.total_reportado is None


# ---------------------------------------------------------------- custo
@pytest.mark.parametrize("preco", [0.002, 0.0, 1])
def test_custo_de_preco_fixo_no_sucesso(monkeypatch, mod, preco):
    _chamar(monkeypatch, mod, _feed(_entrada()))
    reg = _adaptador(mod, preco=preco).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert reg.erro is None and reg.custo_usd == preco and reg.extras["custo_origem"] == "estimado_preco_fixo"


@pytest.mark.parametrize("preco", [True, False, "0.1", "", -0.01, -1, math.nan, math.inf, -math.inf, [], [0.002], {}])
def test_preco_invalido_recusado_na_construcao(monkeypatch, mod, preco):
    vistos = _chamar(monkeypatch, mod, _feed())
    with pytest.raises(ValueError) as e:
        mod.AcademicoArxiv(UA, preco_por_requisicao_usd=preco)
    assert str(e.value) == ERRO_PRECO and vistos == []


@pytest.mark.parametrize("preco", [None, 0, 0.0, 0.002, 1, 10 ** 6])
def test_preco_valido_aceito_na_construcao(monkeypatch, mod, preco):
    _chamar(monkeypatch, mod, _feed())
    reg = mod.AcademicoArxiv(UA, preco_por_requisicao_usd=preco).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert reg.erro is None and reg.custo_usd == preco and type(reg.custo_usd) is type(preco)
    assert ("custo_origem" in reg.extras) is (preco is not None)


@pytest.mark.parametrize("preco", [True, -1, math.nan, "0.1", None, 0.0, 0.002])
def test_validacao_do_preco_igual_a_do_openalex(preco):
    """Mesma regra de preco nos dois adaptadores: aceita e recusa os mesmos valores, com a mesma mensagem."""
    def resultado(cls):
        try:
            cls(UA, preco_por_requisicao_usd=preco)
            return "aceito"
        except ValueError as e:
            return str(e)
    mod = importlib.import_module("adaptadores.academico_arxiv")
    assert resultado(mod.AcademicoArxiv) == resultado(AcademicoOpenAlex)


def test_preco_e_por_busca_e_nao_por_tentativa(monkeypatch, mod):
    vistos = []

    def falso(metodo, url, **kw):
        vistos.append(kw)
        return {"resp": _Resp(_feed()), "http_status": 200, "latencia_ms": 5, "tentativas": 3, "erro": None,
                "latencia_total_ms": 40, "historico": [{"tentativa": 1}, {"tentativa": 2}, {"tentativa": 3}],
                "corpo_erro": None}
    monkeypatch.setattr(mod, "chamar", falso)
    reg = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert len(vistos) == 1 and reg.tentativas == 3 and reg.custo_usd == PRECO


def test_sem_preco_configurado_nao_grava_custo(monkeypatch, mod):
    _chamar(monkeypatch, mod, _feed(_entrada()))
    reg = _adaptador(mod, preco=None).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert reg.erro is None
    _sem_custo(reg)


def test_preco_padrao_e_vazio(monkeypatch, mod):
    _chamar(monkeypatch, mod, _feed())
    reg = mod.AcademicoArxiv(UA).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert reg.erro is None
    _sem_custo(reg)


# ---------------------------------------------------------------- catalogo de adaptadores e configuracao
def test_registrado_no_catalogo(mod):
    assert REGISTROS["academico"] == {"serpapi_scholar": AcademicoSerpApiScholar, "openalex_busca": AcademicoOpenAlex,
                                      "arxiv_busca": mod.AcademicoArxiv}


def test_opcoes_e_padrao_inalterado():
    assert S.OPCOES.get("arxiv_busca") == {"user_agent": "AcademicResearch-AIPublicSecurity/1.0 (contact: {email})",
                                       "base_url": "http://export.arxiv.org/api/query", "timeout": 30,
                                       "preco_por_requisicao_usd": None}
    assert S.PROVEDORES["academico"] == "serpapi_scholar"
    assert "arxiv_busca" not in S.SEGREDOS


def test_opcoes_montam_o_adaptador(monkeypatch, mod):
    assert "arxiv_busca" in S.OPCOES
    vistos = _chamar(monkeypatch, mod, _feed())
    a = mod.AcademicoArxiv(**S.OPCOES["arxiv_busca"])
    assert a.saldo() is None and a.buscar_pagina(TERMO, 0, _filtros()).chamada.erro is None
    assert vistos[0]["headers"] == {"User-Agent": S.OPCOES["arxiv_busca"]["user_agent"]}
    assert vistos[0]["url"] == "http://export.arxiv.org/api/query"


def test_comentario_da_opcao_cita_a_decisao():
    linhas = (RAIZ / "config" / "settings.py").read_text(encoding="utf-8").splitlines()
    i = next((n for n, l in enumerate(linhas) if l.strip().startswith('"arxiv_busca":')), None)
    assert i is not None, "OPCOES sem a entrada arxiv_busca"
    acima = [linhas[i]]                                             # comentario na propria linha ou logo acima
    for l in reversed(linhas[:i]):
        if not l.strip().startswith("#"):
            break
        acima.append(l)
    assert any("D217" in l for l in acima)
