"""Busca academica no OpenAlex (`/works?search=`): pedido, chave opcional e mascarada, limites de paginacao, leitura dos
resultados, custo por preco fixo e registro no catalogo de adaptadores. Nenhum teste abre conexao: `chamar` e substituido."""
import importlib
import inspect
import json
import math
import pathlib
from urllib.parse import quote, quote_plus

import pytest

import config.settings as S
from adaptadores import REGISTROS
from adaptadores.academico_serpapi_scholar import AcademicoSerpApiScholar
from dominio import metadados as M
from dominio.modelos import ArtigoAcademico, FiltrosAcademicos, PaginaAcademica, Termo

RAIZ = pathlib.Path(__file__).resolve().parent.parent
UA = "Pesquisa/1.0 (contato: SEU_EMAIL)"
CHAVE = "chave-openalex-secreta"
TERMO = Termo("T01", '"reconhecimento facial"', "pt", "reconhecimento_identificacao")
SELECT = "id,doi,display_name,publication_year,authorships,primary_location,cited_by_count,abstract_inverted_index"
ERRO_IDIOMA = "parametro_nao_suportado: idioma_resultados (só a busca do Scholar aceita)"
ERRO_PAGINACAO = "parametro_nao_suportado: paginação fora do limite do OpenAlex"
ERRO_CORPO = "resposta_inesperada: corpo_invalido"
PRECO = 0.002
ERRO_PRECO = "preco_por_requisicao_usd inválido: use None ou um número maior ou igual a zero"


@pytest.fixture
def mod():
    """O modulo do adaptador, importado dentro do teste (a coleta do arquivo nao depende dele)."""
    return importlib.import_module("adaptadores.academico_openalex")


class _Resp:
    def __init__(self, corpo, status=200):
        self.content = corpo.encode("utf-8") if isinstance(corpo, str) else corpo
        self.text = self.content.decode("utf-8", errors="replace") if isinstance(self.content, bytes) else self.content
        self.status_code, self.ok = status, 200 <= status < 400

    def json(self):
        return json.loads(self.text)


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


def _corpo(*itens, meta=None):
    d = {"results": list(itens)}
    if meta is not None:
        d["meta"] = meta
    return json.dumps(d, ensure_ascii=False)


def _filtros(por=20, idioma=None):
    return FiltrosAcademicos(ano_inicial=None, ano_final=None, por_pagina=por, idioma_resultados=idioma)


def _adaptador(mod, chave=CHAVE, preco=PRECO, **kw):
    return mod.AcademicoOpenAlex(UA, chave=chave, preco_por_requisicao_usd=preco, **kw)


def _completo(**trocas):
    """Uma obra com todos os campos lidos; `trocas` substitui campos (valor `...` remove o campo)."""
    item = {"id": "https://openalex.org/W1", "doi": "https://doi.org/10.1234/abc", "display_name": "Título da obra",
            "publication_year": 2020,
            "authorships": [{"author": {"display_name": "Ana Silva"}}, {"author": {"display_name": "Bruno Souza"}}],
            "primary_location": {"source": {"display_name": "Revista X"}}, "cited_by_count": 3,
            "abstract_inverted_index": {"Um": [0], "resumo": [1]}}
    for k, v in trocas.items():
        if v is ...:
            item.pop(k, None)
        else:
            item[k] = v
    return item


def _autores(*nomes):
    return [{"author": {"display_name": n}} for n in nomes]


def _fonte(nome):
    return {"source": {"display_name": nome}}


# ---------------------------------------------------------------- classe e construtor
def test_classe_assinatura_e_nome(mod):
    cls = mod.AcademicoOpenAlex
    assert getattr(cls, "nome", None) == "openalex_busca"
    sig = inspect.signature(cls.__init__)
    assert list(sig.parameters) == ["self", "user_agent", "chave", "base_url", "timeout", "preco_por_requisicao_usd"]
    assert {n: p.default for n, p in sig.parameters.items() if n not in ("self", "user_agent")} == {
        "chave": None, "base_url": "https://api.openalex.org", "timeout": 30, "preco_por_requisicao_usd": None}
    assert list(inspect.signature(cls.buscar_pagina).parameters) == ["self", "termo", "inicio", "filtros"]


def test_docstring_do_modulo_cita_a_documentacao(mod):
    for url in ("https://help.openalex.org/api-entities/works/search-works",
                "https://help.openalex.org/how-to-use-the-api/get-lists-of-entities/paging",
                "https://help.openalex.org/how-to-use-the-api/rate-limits-and-authentication"):
        assert url in (mod.__doc__ or "")


@pytest.mark.parametrize("campo", [
    "results", "meta.count", "id", "doi", "display_name", "publication_year", "authorships[].author.display_name",
    "primary_location.source.display_name", "cited_by_count", "abstract_inverted_index", "select",
])
def test_campos_fora_da_documentacao_tem_todo_verificar(mod, campo):
    linhas = [l.strip() for l in (RAIZ / "adaptadores" / "academico_openalex.py").read_text(encoding="utf-8").splitlines()]
    assert f"# TODO(verificar): {campo} na documentação do OpenAlex" in linhas


def test_saldo_devolve_none_sem_chamar(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _corpo())
    assert _adaptador(mod).saldo() is None and vistos == []


# ---------------------------------------------------------------- pedido
def test_pedido_com_chave(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _corpo(meta={"count": 0}))
    pag = _adaptador(mod).buscar_pagina(TERMO, 40, _filtros(20))
    assert len(vistos) == 1
    v = vistos[0]
    assert v["metodo"] == "GET" and v["url"] == "https://api.openalex.org/works"
    assert v["params"] == {"search": '"reconhecimento facial"', "per_page": 20, "page": 3, "select": SELECT,
                           "api_key": CHAVE}
    assert v["headers"] == {"User-Agent": UA} and v["timeout"] == 30
    reg = pag.chamada
    assert isinstance(pag, PaginaAcademica) and pag.artigos == [] and pag.total_reportado == 0
    assert reg.provedor == "openalex_busca" and reg.operacao == "buscar_pagina" and reg.erro is None
    assert reg.parametros == {"search": '"reconhecimento facial"', "per_page": 20, "page": 3, "select": SELECT}
    assert CHAVE not in json.dumps(reg.parametros, ensure_ascii=False)
    assert reg.requisitado_em and reg.http_status == 200 and reg.latencia_ms == 5 and reg.tentativas == 1
    assert reg.extras["latencia_total_ms"] == 7 and reg.extras["historico"] == [{"tentativa": 1}]
    assert reg.raw == _corpo(meta={"count": 0}).encode("utf-8")


@pytest.mark.parametrize("chave", [None, "", "  ", "\t\n", 5, b"chave-em-bytes", ["chave"]])
def test_sem_chave_valida_nao_manda_api_key(monkeypatch, mod, chave):
    vistos = _chamar(monkeypatch, mod, _corpo())
    pag = _adaptador(mod, chave=chave).buscar_pagina(TERMO, 0, _filtros())
    assert "api_key" not in vistos[0]["params"] and "api_key" not in pag.chamada.parametros
    assert pag.chamada.erro is None


def test_chave_com_espacos_vai_como_esta(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _corpo())
    _adaptador(mod, chave=" k-123 ").buscar_pagina(TERMO, 0, _filtros())
    assert vistos[0]["params"]["api_key"] == " k-123 "


def test_base_url_e_timeout_configurados(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _corpo())
    mod.AcademicoOpenAlex(UA, base_url="http://local:9", timeout=7).buscar_pagina(TERMO, 0, _filtros())
    assert vistos[0]["url"] == "http://local:9/works" and vistos[0]["timeout"] == 7


def test_consulta_vai_como_esta(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _corpo())
    termo = Termo("T99", '"reconhecimento facial" AND ("public security" OR police)', "en", "g")
    _adaptador(mod).buscar_pagina(termo, 0, _filtros())
    assert vistos[0]["params"]["search"] == termo.query


# ---------------------------------------------------------------- chave mascarada
def test_chave_ecoada_no_corpo_e_mascarada(monkeypatch, mod):
    corpo = _corpo(_completo(display_name=f"titulo {CHAVE}"), meta={"count": 1, "url": f"?api_key={CHAVE}"})
    _chamar(monkeypatch, mod, corpo)
    reg = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert CHAVE.encode() not in reg.raw and b"***" in reg.raw
    assert reg.raw == corpo.encode("utf-8").replace(CHAVE.encode(), b"***")


def test_chave_ecoada_nao_vai_para_os_artigos(monkeypatch, mod):
    _chamar(monkeypatch, mod, _corpo(_completo(display_name=f"titulo {CHAVE}")))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos and all(CHAVE not in repr(a) for a in pag.artigos)


CHAVE_CODIFICAVEL = "k e+y/1&2=é-chave"                          # espaco e caracteres reservados mudam ao codificar


FORMAS_DA_CHAVE = [
    pytest.param(CHAVE_CODIFICAVEL, id="literal"),
    pytest.param(quote(CHAVE_CODIFICAVEL, safe=""), id="quote"),
    pytest.param(quote_plus(CHAVE_CODIFICAVEL), id="quote_plus"),
]


@pytest.mark.parametrize("forma", FORMAS_DA_CHAVE)
def test_forma_da_chave_ecoada_no_titulo_e_no_autor_nao_chega_ao_artigo(monkeypatch, mod, forma):
    """O corpo e mascarado logo depois de lido, antes da leitura dos resultados."""
    item = _completo(display_name=f"titulo {forma}", authorships=_autores(f"Ana {forma}"))
    _chamar(monkeypatch, mod, _corpo(item, meta={"count": 1}))
    pag = _adaptador(mod, chave=CHAVE_CODIFICAVEL).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro is None and len(pag.artigos) == 1
    artigo = pag.artigos[0]
    assert artigo.titulo == "titulo ***" and artigo.autores_publicacao == "Ana *** - Revista X, 2020"
    assert forma not in repr(artigo) and CHAVE_CODIFICAVEL not in repr(artigo)


@pytest.mark.parametrize("status", [503, 429])
@pytest.mark.parametrize("forma", FORMAS_DA_CHAVE)
def test_forma_da_chave_ecoada_no_corpo_de_erro_http_e_mascarada(monkeypatch, mod, forma, status):
    corpo = b'{"error": "eco ' + forma.encode("utf-8") + b' recusado"}'
    _chamar(monkeypatch, mod, corpo, erro=f"HTTP {status}: recusado", http_status=status)
    pag = _adaptador(mod, chave=CHAVE_CODIFICAVEL).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.chamada.erro == f"HTTP {status}: recusado"
    assert pag.chamada.raw == b'{"error": "eco *** recusado"}'


@pytest.mark.parametrize("forma", [
    pytest.param(CHAVE_CODIFICAVEL.encode("utf-8"), id="literal"),
    pytest.param(quote(CHAVE_CODIFICAVEL, safe="").encode("utf-8"), id="quote"),
    pytest.param(quote_plus(CHAVE_CODIFICAVEL).encode("utf-8"), id="quote_plus"),
])
def test_chave_ecoada_em_cada_forma_codificada_e_mascarada(monkeypatch, mod, forma):
    corpo = b'{"results": [], "meta": {"count": 0, "eco": "' + forma + b'"}}'
    vistos = _chamar(monkeypatch, mod, corpo)
    reg = _adaptador(mod, chave=CHAVE_CODIFICAVEL).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert vistos[0]["params"]["api_key"] == CHAVE_CODIFICAVEL
    assert reg.erro is None and reg.raw == corpo.replace(forma, b"***")


def test_chave_ecoada_nas_tres_formas_de_uma_vez(monkeypatch, mod):
    formas = [CHAVE_CODIFICAVEL, quote(CHAVE_CODIFICAVEL, safe=""), quote_plus(CHAVE_CODIFICAVEL)]
    corpo = ('{"results": [], "eco": ["' + '", "'.join(formas) + '"]}').encode("utf-8")
    _chamar(monkeypatch, mod, corpo)
    reg = _adaptador(mod, chave=CHAVE_CODIFICAVEL).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert reg.raw == b'{"results": [], "eco": ["***", "***", "***"]}'


def test_chave_ecoada_em_resposta_de_erro_e_mascarada(monkeypatch, mod):
    corpo = f'{{"error": "api_key {CHAVE} sem cota"}}'
    _chamar(monkeypatch, mod, corpo, erro="HTTP 429: limite", http_status=429)
    reg = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert reg.raw == corpo.encode("utf-8").replace(CHAVE.encode(), b"***")          # o corpo do erro fica, mascarado


def test_corpo_da_resposta_de_erro_e_guardado(monkeypatch, mod):
    _chamar(monkeypatch, mod, '{"error": "fora do ar"}', erro="HTTP 503: fora", http_status=503)
    reg = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert reg.raw == b'{"error": "fora do ar"}'


# ---------------------------------------------------------------- recusas sem chamada
def test_idioma_dos_resultados_recusado_sem_chamar(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _corpo(_completo()))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros(idioma="lang_pt"))
    assert vistos == [] and pag.artigos == [] and pag.total_reportado is None
    assert pag.chamada.erro == ERRO_IDIOMA and pag.chamada.provedor == "openalex_busca"
    assert pag.chamada.custo_usd is None and "custo_origem" not in pag.chamada.extras


def test_idioma_vazio_conta_como_ausente(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _corpo())
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros(idioma=""))
    assert len(vistos) == 1 and pag.chamada.erro is None


def test_consulta_em_branco_vai_como_esta(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _corpo())
    _adaptador(mod).buscar_pagina(Termo("T98", "   ", "pt", "g"), 0, _filtros())
    assert vistos[0]["params"]["search"] == "   "


def test_idioma_e_conferido_antes_da_paginacao(monkeypatch, mod):
    vistos = _chamar(monkeypatch, mod, _corpo())
    pag = _adaptador(mod).buscar_pagina(TERMO, 5, _filtros(por=0, idioma="lang_pt"))
    assert vistos == [] and pag.chamada.erro == ERRO_IDIOMA


@pytest.mark.parametrize("por, inicio, pagina", [
    (20, 0, 1), (20, 20, 2), (20, 9980, 500), (100, 0, 1), (100, 9900, 100), (1, 0, 1), (1, 9999, 10000),
    (7, 9989, 1428), (50, 9950, 200),
])
def test_paginacao_aceita(monkeypatch, mod, por, inicio, pagina):
    vistos = _chamar(monkeypatch, mod, _corpo())
    pag = _adaptador(mod).buscar_pagina(TERMO, inicio, _filtros(por))
    assert pag.chamada.erro is None and len(vistos) == 1
    assert vistos[0]["params"]["per_page"] == por and vistos[0]["params"]["page"] == pagina


@pytest.mark.parametrize("por, inicio", [
    (0, 0), (101, 0), (-20, 0), (True, 0), (False, 0), ("20", 0), (None, 0), (20.0, 0), (1000, 0),
    (20, -1), (20, -20), (1, True), (20, False), (20, "0"), (20, None), (20, 0.0), (20, 20.0),
    (20, 10), (20, 1), (100, 50),
    (20, 10000), (100, 10000), (1, 10000), (7, 9996), (50, 10000), (20, 10 ** 30), (100, 10 ** 30),
])
def test_paginacao_recusada_sem_chamar(monkeypatch, mod, por, inicio):
    _recusada(monkeypatch, mod, por, inicio)


POR_INVALIDOS = [0, None, "20", True, 0.5, -1, 101, False, [20]]
INICIOS = [0, 5, 20, -1, None, "0", True, 0.5, 10 ** 30, [0]]


@pytest.mark.parametrize("por", POR_INVALIDOS)
@pytest.mark.parametrize("inicio", INICIOS)
def test_por_pagina_invalido_e_conferido_antes_do_inicio(monkeypatch, mod, por, inicio):
    """`por_pagina` e conferido primeiro: com ele invalido, nenhum `inicio` provoca divisao, resto ou excecao."""
    _recusada(monkeypatch, mod, por, inicio)


@pytest.mark.parametrize("inicio", [-1, None, "0", True, False, 0.5, 20.0, [0], 10, 10 ** 30])
@pytest.mark.parametrize("por", [1, 20, 100])
def test_inicio_invalido_com_por_pagina_valido(monkeypatch, mod, por, inicio):
    if por == 1 and inicio == 10:
        inicio = 10001                                              # multiplo de 1: so o limite de 10.000 recusa
    _recusada(monkeypatch, mod, por, inicio)


def _recusada(monkeypatch, mod, por, inicio):
    vistos = _chamar(monkeypatch, mod, _corpo(_completo()))
    pag = _adaptador(mod).buscar_pagina(TERMO, inicio, _filtros(por))
    assert vistos == [] and pag.artigos == [] and pag.total_reportado is None
    assert pag.chamada.erro == ERRO_PAGINACAO and pag.chamada.provedor == "openalex_busca"
    assert pag.chamada.custo_usd is None and "custo_origem" not in pag.chamada.extras
    assert CHAVE not in repr(pag.chamada.parametros)


# ---------------------------------------------------------------- erros de HTTP e de rede
def test_http_429_marca_cota_esgotada(monkeypatch, mod):
    _chamar(monkeypatch, mod, _corpo(_completo(), meta={"count": 1}), erro="HTTP 429: limite", http_status=429)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.chamada.erro == "HTTP 429: limite"
    assert pag.chamada.extras["cota_esgotada"] is True
    assert pag.chamada.custo_usd is None and "custo_origem" not in pag.chamada.extras


def test_outro_erro_http_nao_marca_cota_nem_le_o_corpo(monkeypatch, mod):
    _chamar(monkeypatch, mod, _corpo(_completo(), meta={"count": 1}), erro="HTTP 503: fora", http_status=503)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.chamada.erro == "HTTP 503: fora" and pag.chamada.http_status == 503
    assert "cota_esgotada" not in pag.chamada.extras and pag.chamada.custo_usd is None


def test_erro_de_rede(monkeypatch, mod):
    _chamar(monkeypatch, mod, None, erro="ConnectionError('x')", http_status=None)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    reg = pag.chamada
    assert pag.artigos == [] and pag.total_reportado is None
    assert reg.erro == "ConnectionError('x')" and reg.raw is None and reg.http_status is None
    assert reg.custo_usd is None and "custo_origem" not in reg.extras and "cota_esgotada" not in reg.extras
    assert reg.extras["historico"] == [{"tentativa": 1}]


# ---------------------------------------------------------------- corpos invalidos (nunca levanta)
@pytest.mark.parametrize("corpo", [
    "nao e json", "", "   ", "[]", "null", "5", '"texto"', "true", "{}", '{"meta": {"count": 3}}',
    '{"results": null}', '{"results": {}}', '{"results": "x"}', '{"results": 5}',
    '{"results": [], "results": "x"}',                          # chave repetida: o json fica com a ultima
    pytest.param("[" * 100000, id="aninhamento-profundo"),      # RecursionError no json, nao ValueError
    pytest.param('{"results": [' * 50000 + "]}" * 50000, id="aninhamento-em-results"),
    pytest.param(b"\xff\xfe\x00\x01", id="bytes-que-nao-sao-texto"),
])
def test_corpo_invalido(monkeypatch, mod, corpo):
    _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.chamada.erro == ERRO_CORPO
    assert pag.chamada.custo_usd is None and "custo_origem" not in pag.chamada.extras


@pytest.mark.parametrize("chave", [CHAVE, None])
def test_resposta_ausente_sem_erro_vira_corpo_invalido(monkeypatch, mod, chave):
    _chamar(monkeypatch, mod, resp=None, http_status=200)
    pag = _adaptador(mod, chave=chave).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.chamada.erro == ERRO_CORPO and pag.chamada.custo_usd is None


@pytest.mark.parametrize("chave", [CHAVE, None])
def test_resposta_sem_conteudo_vira_corpo_invalido(monkeypatch, mod, chave):
    r = _Resp(b"")
    r.content, r.text = None, None
    _chamar(monkeypatch, mod, resp=r, http_status=200)
    pag = _adaptador(mod, chave=chave).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.chamada.erro == ERRO_CORPO and pag.chamada.custo_usd is None


def test_utf8_invalido_dentro_de_um_json_e_sucesso_com_caractere_de_substituicao(monkeypatch, mod):
    _chamar(monkeypatch, mod, b'{"results": [{"display_name": "T\xff\xfe"}], "meta": {"count": 1}}')
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro is None and pag.total_reportado == 1
    assert [a.titulo for a in pag.artigos] == ["T\ufffd\ufffd"]


# ---------------------------------------------------------------- leitura de cada obra
def _uma(monkeypatch, mod, item, inicio=40):
    _chamar(monkeypatch, mod, _corpo(item, meta={"count": 1}))
    pag = _adaptador(mod).buscar_pagina(TERMO, inicio, _filtros(20))
    assert pag.chamada.erro is None
    return pag.artigos


def test_obra_completa(monkeypatch, mod):
    assert _uma(monkeypatch, mod, _completo()) == [ArtigoAcademico(
        titulo="Título da obra", link="https://doi.org/10.1234/abc",
        autores_publicacao="Ana Silva, Bruno Souza - Revista X, 2020", ano=2020, snippet="Um resumo", citacoes=3,
        posicao=41)]


@pytest.mark.parametrize("item", [
    "texto", None, 5, [], ["x"], True,
    _completo(display_name=""), _completo(display_name="   "), _completo(display_name="\n\t"),
    _completo(display_name=None), _completo(display_name=5), _completo(display_name=["T"]),
    _completo(display_name=...),
])
def test_obra_ignorada(monkeypatch, mod, item):
    assert _uma(monkeypatch, mod, item) == []


@pytest.mark.parametrize("nome, esperado", [
    ("  Título  \n", "Título"), ("Um  título", "Um  título"), ("\tA", "A"),
])
def test_titulo_sem_espacos_nas_pontas(monkeypatch, mod, nome, esperado):
    assert _uma(monkeypatch, mod, _completo(display_name=nome))[0].titulo == esperado


@pytest.mark.parametrize("doi, id_, esperado", [
    ("https://doi.org/10.1/a", "https://openalex.org/W9", "https://doi.org/10.1/a"),
    (None, "https://openalex.org/W9", "https://openalex.org/W9"),
    ("", "https://openalex.org/W9", "https://openalex.org/W9"),
    (5, "https://openalex.org/W9", "https://openalex.org/W9"),
    (["x"], "https://openalex.org/W9", "https://openalex.org/W9"),
    (..., "https://openalex.org/W9", "https://openalex.org/W9"),
    (None, None, None), ("", "", None), (..., ..., None), (None, 5, None), (5, {"x": 1}, None),
    ("   ", "https://openalex.org/W9", "https://openalex.org/W9"), ("\t\n", "  ", None), ("  ", None, None),
])
def test_link(monkeypatch, mod, doi, id_, esperado):
    assert _uma(monkeypatch, mod, _completo(doi=doi, id=id_))[0].link == esperado


@pytest.mark.parametrize("autorias, local, ano, esperado", [
    (_autores("Ana Silva", "Bruno Souza"), _fonte("Revista X"), 2020, "Ana Silva, Bruno Souza - Revista X, 2020"),
    (_autores("Ana Silva"), None, ..., "Ana Silva"),
    (_autores("A", "B", "C"), None, 2021, "A, B, C, 2021"),
    (_autores("A", "B", "C", "D"), _fonte("R"), 2021, "A, B, C - R, 2021"),          # so os tres primeiros
    (_autores("A", "B", "C", "D", "E"), None, None, "A, B, C"),
    (_autores("Ana"), _fonte("Revista X"), ..., "Ana - Revista X"),
    (_autores("Ana"), _fonte("Revista X"), True, "Ana - Revista X"),                 # ano booleano nao entra
    (_autores("Ana"), _fonte("Revista X"), "2020", "Ana - Revista X"),
    (_autores("Ana"), _fonte("Revista X"), 2020.0, "Ana - Revista X"),
    ([], _fonte("Revista X"), 2020, "Revista X, 2020"),
    ([], _fonte("Revista X"), None, "Revista X"),
    ([], None, 2020, "2020"),
    ([], None, None, None), (..., ..., ..., None), (None, None, True, None),
    # autorias malformadas: entradas que nao trazem nome sao puladas e nao contam entre as tres primeiras
    ([None, "x", 5, {}, {"author": None}, {"author": "Ana"}, {"author": {}}, {"author": {"display_name": None}},
      {"author": {"display_name": ""}}, {"author": {"display_name": "   "}}, {"author": {"display_name": 5}},
      {"author": {"display_name": "Ana"}}], None, None, "Ana"),
    ([{"author": {"display_name": ""}}] + _autores("A", "B", "C", "D"), None, None, "A, B, C"),
    ("Ana Silva", None, 2020, "2020"), ({"author": {"display_name": "Ana"}}, None, None, None),
    (_autores("  Ana  "), _fonte("  Revista X "), None, "Ana - Revista X"),
    # fonte ausente ou sem nome
    (_autores("Ana"), {"source": None}, None, "Ana"),
    (_autores("Ana"), {"source": {"display_name": ""}}, None, "Ana"),
    (_autores("Ana"), {"source": {"display_name": "  "}}, None, "Ana"),
    (_autores("Ana"), {"source": {"display_name": 5}}, None, "Ana"),
    (_autores("Ana"), {"source": "Revista"}, None, "Ana"),
    (_autores("Ana"), {}, None, "Ana"),
    (_autores("Ana"), "Revista", None, "Ana"),
])
def test_autores_publicacao(monkeypatch, mod, autorias, local, ano, esperado):
    item = _completo(authorships=autorias, primary_location=local, publication_year=ano)
    assert _uma(monkeypatch, mod, item)[0].autores_publicacao == esperado


@pytest.mark.parametrize("valor, esperado", [
    (2020, 2020), (0, 0), (True, None), (False, None), ("2020", None), (2020.0, None), (None, None), (..., None),
    (9999, 9999), (10000, None), (-1, None), (10 ** 30, None),          # o ano vai a uma coluna inteira do banco
])
def test_ano(monkeypatch, mod, valor, esperado):
    assert _uma(monkeypatch, mod, _completo(publication_year=valor))[0].ano == esperado


@pytest.mark.parametrize("valor, esperado", [
    (3, 3), (0, 0), (-1, None), (True, None), (False, None), ("5", None), (5.0, None), (None, None), (..., None),
    (2 ** 63 - 1, 2 ** 63 - 1), (2 ** 63, None), (10 ** 30, None),      # cabe num inteiro de 64 bits com sinal
])
def test_citacoes(monkeypatch, mod, valor, esperado):
    assert _uma(monkeypatch, mod, _completo(cited_by_count=valor))[0].citacoes == esperado


@pytest.mark.parametrize("indice", [
    {"Um": [0], "resumo": [1]}, {"b": [1], "a": [0], "c": [2, 3]}, None, ..., "texto", {}, {"x": [0], "y": [0]},
    {"x": [True]},
])
def test_snippet_pelo_indice_invertido(monkeypatch, mod, indice):
    esperado = M.resumo_de_indice_invertido(None if indice is ... else indice)
    assert _uma(monkeypatch, mod, _completo(abstract_inverted_index=indice))[0].snippet == esperado


def test_snippet_reusa_a_regra_do_dominio(monkeypatch, mod):
    """O resumo vem de `dominio.metadados.resumo_de_indice_invertido`: substituida a regra, o adaptador segue a nova."""
    vistos = []
    if hasattr(mod, "resumo_de_indice_invertido"):                  # importada do dominio, nunca uma copia local
        assert mod.resumo_de_indice_invertido is M.resumo_de_indice_invertido

    def sentinela(indice):
        vistos.append(indice)
        return "SENTINELA"
    monkeypatch.setattr(M, "resumo_de_indice_invertido", sentinela)
    monkeypatch.setattr(mod, "resumo_de_indice_invertido", sentinela, raising=False)
    artigos = _uma(monkeypatch, mod, _completo(abstract_inverted_index={"z": [0]}))
    assert artigos[0].snippet == "SENTINELA" and vistos == [{"z": [0]}]


@pytest.mark.parametrize("inicio, esperado", [(0, [1, 2, 3]), (40, [41, 42, 43]), (9980, [9981, 9982, 9983])])
def test_posicao_conta_so_as_obras_mantidas(monkeypatch, mod, inicio, esperado):
    corpo = _corpo(_completo(display_name="A"), "x", _completo(display_name=""), _completo(display_name="B"),
                   None, _completo(display_name="   "), _completo(display_name="C"), meta={"count": 7})
    _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, inicio, _filtros(20))
    assert [a.titulo for a in pag.artigos] == ["A", "B", "C"]
    assert [a.posicao for a in pag.artigos] == esperado
    assert all(isinstance(a, ArtigoAcademico) for a in pag.artigos)


def test_resultados_vazios_sao_sucesso(monkeypatch, mod):
    _chamar(monkeypatch, mod, _corpo(meta={"count": 0}))
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.artigos == [] and pag.total_reportado == 0 and pag.chamada.erro is None
    assert pag.chamada.custo_usd == PRECO


# ---------------------------------------------------------------- total reportado
@pytest.mark.parametrize("corpo, esperado", [
    (_corpo(meta={"count": 123}), 123), (_corpo(meta={"count": 0}), 0), (_corpo(meta={"count": 10 ** 30}), None),
    (_corpo(meta={"count": 2 ** 63 - 1}), 2 ** 63 - 1), (_corpo(meta={"count": 2 ** 63}), None),
    (_corpo(meta={"count": -1}), None), (_corpo(meta={"count": "5"}), None), (_corpo(meta={"count": 1.5}), None),
    (_corpo(meta={"count": 5.0}), None), (_corpo(meta={"count": True}), None), (_corpo(meta={"count": None}), None),
    (_corpo(meta={}), None), (_corpo(), None), ('{"results": [], "meta": null}', None),
    ('{"results": [], "meta": [5]}', None), ('{"results": [], "meta": "5"}', None),
    ('{"results": [], "meta": {"count": NaN}}', None), ('{"results": [], "meta": {"count": Infinity}}', None),
])
def test_total_reportado(monkeypatch, mod, corpo, esperado):
    _chamar(monkeypatch, mod, corpo)
    pag = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros())
    assert pag.chamada.erro is None and pag.total_reportado == esperado


# ---------------------------------------------------------------- custo
@pytest.mark.parametrize("preco", [0.002, 0.0, 1])
def test_custo_de_preco_fixo_no_sucesso(monkeypatch, mod, preco):
    _chamar(monkeypatch, mod, _corpo(_completo(), meta={"count": 1}))
    reg = _adaptador(mod, preco=preco).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert reg.erro is None and reg.custo_usd == preco and reg.extras["custo_origem"] == "estimado_preco_fixo"


@pytest.mark.parametrize("preco", [True, False, "0.1", "", -0.01, -1, math.nan, math.inf, -math.inf, [], [0.002], {}])
def test_preco_invalido_recusado_na_construcao(monkeypatch, mod, preco):
    vistos = _chamar(monkeypatch, mod, _corpo())
    with pytest.raises(ValueError) as e:
        mod.AcademicoOpenAlex(UA, preco_por_requisicao_usd=preco)
    assert str(e.value) == ERRO_PRECO and vistos == []


@pytest.mark.parametrize("preco", [None, 0, 0.0, 0.002, 1, 10 ** 6])
def test_preco_valido_aceito_na_construcao(monkeypatch, mod, preco):
    _chamar(monkeypatch, mod, _corpo())
    reg = mod.AcademicoOpenAlex(UA, preco_por_requisicao_usd=preco).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert reg.erro is None and reg.custo_usd == preco and type(reg.custo_usd) is type(preco)
    assert ("custo_origem" in reg.extras) is (preco is not None)


def test_preco_e_por_busca_e_nao_por_tentativa(monkeypatch, mod):
    vistos = []

    def falso(metodo, url, **kw):
        vistos.append(kw)
        return {"resp": _Resp(_corpo()), "http_status": 200, "latencia_ms": 5, "tentativas": 3, "erro": None,
                "latencia_total_ms": 40, "historico": [{"tentativa": 1}, {"tentativa": 2}, {"tentativa": 3}],
                "corpo_erro": None}
    monkeypatch.setattr(mod, "chamar", falso)
    reg = _adaptador(mod).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert len(vistos) == 1 and reg.tentativas == 3 and reg.custo_usd == PRECO


def test_sem_preco_configurado_nao_grava_custo(monkeypatch, mod):
    _chamar(monkeypatch, mod, _corpo(_completo(), meta={"count": 1}))
    reg = _adaptador(mod, preco=None).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert reg.erro is None and reg.custo_usd is None and "custo_origem" not in reg.extras


def test_preco_padrao_e_vazio(monkeypatch, mod):
    _chamar(monkeypatch, mod, _corpo())
    reg = mod.AcademicoOpenAlex(UA).buscar_pagina(TERMO, 0, _filtros()).chamada
    assert reg.erro is None and reg.custo_usd is None and "custo_origem" not in reg.extras


# ---------------------------------------------------------------- catalogo de adaptadores e configuracao
def test_registrado_no_catalogo(mod):
    assert REGISTROS["academico"]["openalex_busca"] is mod.AcademicoOpenAlex
    assert REGISTROS["academico"]["serpapi_scholar"] is AcademicoSerpApiScholar


def test_opcoes_e_padrao_inalterado():
    assert S.OPCOES.get("openalex_busca") == {"user_agent": "AcademicResearch-AIPublicSecurity/1.0 (contact: {email})",
                                          "base_url": "https://api.openalex.org", "timeout": 30,
                                          "preco_por_requisicao_usd": None}
    assert S.PROVEDORES["academico"] == "serpapi_scholar"
    assert "openalex_busca" not in S.SEGREDOS


def test_opcoes_montam_o_adaptador(monkeypatch, mod):
    assert "openalex_busca" in S.OPCOES
    vistos = _chamar(monkeypatch, mod, _corpo())
    a = mod.AcademicoOpenAlex(**S.OPCOES["openalex_busca"])
    assert a.saldo() is None and a.buscar_pagina(TERMO, 0, _filtros()).chamada.erro is None
    assert vistos[0]["headers"] == {"User-Agent": S.OPCOES["openalex_busca"]["user_agent"]}
    assert "api_key" not in vistos[0]["params"]


def test_comentario_do_preco_cita_a_decisao():
    linhas = (RAIZ / "config" / "settings.py").read_text(encoding="utf-8").splitlines()
    i = next((n for n, l in enumerate(linhas) if l.strip().startswith('"openalex_busca":')), None)
    assert i is not None, "OPCOES sem a entrada openalex_busca"
    acima = [linhas[i]]                                             # comentario na propria linha ou logo acima
    for l in reversed(linhas[:i]):
        if not l.strip().startswith("#"):
            break
        acima.append(l)
    assert any("D217" in l for l in acima)
