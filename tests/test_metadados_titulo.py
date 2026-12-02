"""DOI e resumo de uma obra pelo titulo, no Crossref (principal) e no OpenAlex (reserva): regras puras de casamento estrito
(titulo igual depois de normalizado e ano igual ou vizinho; ambiguo ou sem ano nao casa) e de limpeza do resumo (JATS do
Crossref, indice invertido do OpenAlex), e os dois adaptadores lidos de respostas gravadas. Nenhum teste abre conexao."""
import json

import pytest

from adaptadores import metadados_crossref as MC, metadados_openalex as MO
from adaptadores.metadados_crossref import MetadadosCrossref
from adaptadores.metadados_openalex import MetadadosOpenAlex
from dominio import metadados as M
from dominio import portas

UA = "Pesquisa/1.0 (contato: SEU_EMAIL)"
EMAIL = "pesquisa@exemplo.org"
CHAVE = "chave-openalex-secreta"
TITULO = "Policiamento preditivo: uma revisão"


# ---------------------------------------------------------------- resumo do Crossref (JATS)
@pytest.mark.parametrize("entrada, saida", [
    ("<jats:title>Abstract</jats:title><jats:p>Texto do resumo.</jats:p>", "Texto do resumo."),
    ("<jats:p>Um &amp; dois &lt;3</jats:p>", "Um & dois <3"),
    ("<jats:sec><jats:title>Objetivo</jats:title><jats:p>A</jats:p></jats:sec><jats:p>B</jats:p>", "A B"),
    ("  texto   sem\n marcas ", "texto sem marcas"),
    ("<jats:title>Resumo</jats:title>", None),
    ("<jats:p>   </jats:p>", None),
    ("", None), ("   ", None), (None, None), (5, None), (["x"], None),
    ("<JATS:TITLE>Abstract</JATS:TITLE>Corpo", "Corpo"),
    ("<jats:p>linha 1</jats:p>\n<jats:p>linha 2</jats:p>", "linha 1 linha 2"),
    ("<jats:title>Abs\ntract</jats:title><jats:p>Corpo</jats:p>", "Corpo"),                 # titulo em duas linhas
    ('<jats:title specific-use="short">Abstract</jats:title><jats:p>Corpo</jats:p>', "Corpo"),  # com atributos
    ("<jats:title>A</jats:title>meio<jats:title>B</jats:title>fim", "meio fim"),
    ("x <!-- comentario --> y", "x y"),                                                     # comentario e uma marca
    ("3 < 4 e 5 > 2", "3 2"),                                                               # < e > vira marca: regra literal
    ("3 < 4", "3 < 4"),                                                                     # < sozinho fica
    ("<jats:p>a</jats:p", "a</jats:p"),                                                     # marca sem fechar fica como texto
    ("a&nbsp;b", "a b"),                                                                    # entidade vira espaco e junta
])
def test_resumo_de_jats(entrada, saida):
    assert M.resumo_de_jats(entrada) == saida


# ---------------------------------------------------------------- resumo do OpenAlex (indice invertido)
@pytest.mark.parametrize("entrada, saida", [
    ({"Despite": [0], "growing": [1], "interest": [2], "in": [3, 5], "AI": [4], "policing": [6]},
     "Despite growing interest in AI in policing"),
    ({"b": [1], "a": [0]}, "a b"),
    ({"a": [0], "c": [5]}, "a c"),                                     # posicoes faltando: pula
    ({}, None), (None, None), ("a b", None), ([["a", 0]], None),
    ({"a": [0], "b": [0]}, None),                                      # duas palavras na mesma posicao: invalido
    ({"a": [0, 0]}, None),
    ({"a": [-1]}, None), ({"a": [True]}, None), ({"a": [1.0]}, None), ({"a": 0}, None), ({"a": []}, None),
    ({1: [0]}, None), ({"": [0]}, None), ({" ": [0]}, None), ({"a b": [0]}, None), ({"a\n": [0]}, None),
    ({"ok": [0], "ruim": [True]}, None), ({"ok": [0], "ruim": "x"}, None),               # um invalido anula tudo
    ({"a": [10 ** 20]}, "a"),                                          # posicao enorme: so ordena
])
def test_resumo_de_indice_invertido(entrada, saida):
    assert M.resumo_de_indice_invertido(entrada) == saida


# ---------------------------------------------------------------- casamento estrito
def _c(titulo=TITULO, ano=2021, doi="10.1234/abc", resumo="R"):
    return {"titulo": titulo, "ano": ano, "doi": doi, "resumo": resumo}


@pytest.mark.parametrize("titulo, ano, candidatos, indice", [
    (TITULO, 2021, [_c()], 0),
    ("Policiamento Preditivo — uma revisão!", 2021, [_c()], 0),            # pontuacao e caixa
    ("Policiamento preditivo uma revisao", 2021, [_c()], 0),               # acentos
    (TITULO, 2022, [_c()], 0), (TITULO, 2020, [_c()], 0),                  # ano vizinho (preprint)
    (TITULO, 2023, [_c()], None),                                          # ano a dois de distancia
    (TITULO, None, [_c()], None), (TITULO, 2021, [_c(ano=None)], None),    # sem ano: nao casa
    (TITULO, True, [_c()], None), (TITULO, 2021, [_c(ano=True)], None), (TITULO, "2021", [_c()], None),
    (TITULO, 2021, [_c(titulo="Policiamento preditivo")], None),           # titulo parecido
    (TITULO, 2021, [_c(titulo="Policiamento preditivo: uma revisão sistemática")], None),
    ("!!!", 2021, [_c(titulo="???")], None),                               # vazio depois de normalizado
    (TITULO, 2021, [_c(doi=None)], None),                                  # candidato sem DOI valido
    (TITULO, 2021, [_c(titulo="Outro"), _c()], 1),                         # o primeiro que casa
    (TITULO, 2021, [_c(), _c(doi="10.9999/zzz")], None),                   # dois DOIs diferentes: ambiguo
    (TITULO, 2021, [_c(), _c(resumo=None)], 0),                            # o mesmo DOI repetido: o primeiro
    (TITULO, 2021, [], None), (TITULO, 2021, None, None), (TITULO, 2021, ["x", 3, None], None),
    (None, 2021, [_c()], None),
    ("警察 预测", 2021, [_c(titulo="警察 预测")], 0),                        # outra escrita: compara do mesmo jeito
    (TITULO, 2021, [_c(doi=["10.1234/abc"])], None), (TITULO, 2021, [_c(doi={"x": 1})], None),
    (TITULO, 2021, [_c(doi="nao-e-doi")], None), (TITULO, 2021, [_c(doi=5)], None),
    (TITULO, 2021, [_c(doi="https://doi.org/10.1234/ABC"), _c(doi="10.1234/abc")], 0),     # o mesmo DOI escrito de outro jeito
    (TITULO, 2021, [_c(doi=["x"]), _c()], 1),
])
def test_escolher_metadados(titulo, ano, candidatos, indice):
    obtido = M.escolher_metadados(titulo, ano, candidatos)
    if indice is None:
        assert obtido is None
    else:
        assert obtido is candidatos[indice]                                    # o proprio objeto, nao uma copia


def test_casamento_usa_a_normalizacao_dos_titulos(monkeypatch):
    from dominio import titulos
    monkeypatch.setattr(titulos, "titulo_normalizado", lambda t: "igual")
    assert M.escolher_metadados("A", 2021, [_c(titulo="B")]) == _c(titulo="B")


def test_porta_declarada():
    import inspect
    import typing
    from dominio.modelos import RegistroChamada
    dicas = typing.get_type_hints(portas.FonteMetadados)
    assert dicas["nome"] is str
    assinatura = typing.get_type_hints(portas.FonteMetadados.buscar)
    assert list(inspect.signature(portas.FonteMetadados.buscar).parameters) == ["self", "titulo"]
    assert assinatura["titulo"] is str
    assert assinatura["return"] == tuple[list[dict], typing.Optional[RegistroChamada]]


@pytest.mark.parametrize("classe", [MetadadosCrossref, MetadadosOpenAlex])
def test_construtor_sem_tamanho_de_pagina(classe):
    import inspect
    p = inspect.signature(classe.__init__).parameters
    segundo, base = (("chave", "https://api.openalex.org") if classe is MetadadosOpenAlex else ("email", "https://api.crossref.org"))
    assert list(p) == ["self", "user_agent", segundo, "base_url", "timeout"]
    assert p["user_agent"].default is inspect.Parameter.empty
    assert (p[segundo].default, p["base_url"].default, p["timeout"].default) == (None, base, 30)


def test_avisos_de_conferencia_nos_adaptadores():
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1]
    assert ("# TODO(verificar): caminho message.items e campos aceitos em select, na documentação da Crossref"
            in (raiz / "adaptadores/metadados_crossref.py").read_text(encoding="utf-8"))
    assert ("# TODO(verificar): chave results, formato do campo doi e select na documentação do OpenAlex"
            in (raiz / "adaptadores/metadados_openalex.py").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- adaptadores: pedido e leitura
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


def _crossref(*itens):
    return json.dumps({"status": "ok", "message-type": "work-list", "message": {"total-results": len(itens), "items": list(itens)}})


def _openalex(*itens):
    return json.dumps({"meta": {"count": len(itens)}, "results": list(itens)})


def test_pedido_crossref(monkeypatch):
    visto = _chamar(monkeypatch, MC, _crossref())
    obras, reg = MetadadosCrossref(UA, EMAIL).buscar("  Policiamento   preditivo:\numa revisão ")
    assert visto["metodo"] == "GET" and visto["url"] == "https://api.crossref.org/works"
    assert visto["params"] == {"query.bibliographic": "Policiamento preditivo: uma revisão", "rows": 5,
                               "select": "DOI,title,issued,abstract", "mailto": EMAIL}
    assert visto["headers"] == {"User-Agent": UA} and visto["timeout"] == 30
    assert obras == [] and reg.provedor == "crossref" and reg.operacao == "buscar_metadados" and reg.erro is None
    assert reg.parametros == visto["params"] and reg.extras["n_resultados"] == 0 and visto["n"] == 1
    assert reg.requisitado_em and reg.http_status == 200 and reg.latencia_ms == 5 and reg.tentativas == 1
    assert reg.raw == _crossref().encode()
    assert reg.extras["latencia_total_ms"] == 5 and reg.extras["historico"] == []


@pytest.mark.parametrize("email", [None, "", "   "])
def test_crossref_sem_email_nao_manda_mailto(monkeypatch, email):
    visto = _chamar(monkeypatch, MC, _crossref())
    MetadadosCrossref(UA, email).buscar(TITULO)
    assert "mailto" not in visto["params"]


def test_pedido_openalex(monkeypatch):
    visto = _chamar(monkeypatch, MO, _openalex())
    obras, reg = MetadadosOpenAlex(UA, CHAVE).buscar("  Policiamento   preditivo:\numa revisão ")
    assert visto["metodo"] == "GET" and visto["url"] == "https://api.openalex.org/works"
    assert visto["params"] == {"search.title": "Policiamento preditivo: uma revisão", "per_page": 5,
                               "select": "doi,display_name,publication_year,abstract_inverted_index", "api_key": CHAVE}
    assert visto["headers"] == {"User-Agent": UA} and visto["timeout"] == 30
    assert reg.provedor == "openalex" and reg.operacao == "buscar_metadados"
    assert CHAVE not in json.dumps(reg.parametros)                             # a chave nao vai para o registro
    assert reg.parametros == {k: v for k, v in visto["params"].items() if k != "api_key"}
    assert visto["n"] == 1 and reg.requisitado_em and reg.http_status == 200 and reg.latencia_ms == 5 and reg.tentativas == 1
    assert reg.raw == _openalex().encode() and reg.extras["n_resultados"] == 0
    assert reg.extras["latencia_total_ms"] == 5 and reg.extras["historico"] == []


@pytest.mark.parametrize("chave", [None, "", "  "])
def test_openalex_sem_chave(monkeypatch, chave):
    visto = _chamar(monkeypatch, MO, _openalex())
    MetadadosOpenAlex(UA, chave).buscar(TITULO)
    assert "api_key" not in visto["params"]


@pytest.mark.parametrize("classe, modulo, args", [(MetadadosCrossref, MC, (UA, EMAIL)), (MetadadosOpenAlex, MO, (UA, CHAVE))])
@pytest.mark.parametrize("titulo", ["", "   ", None, 5, "\n\t"])
def test_titulo_vazio_nao_chama(monkeypatch, classe, modulo, args, titulo):
    visto = _chamar(monkeypatch, modulo, "{}")
    assert classe(*args).buscar(titulo) == ([], None) and visto["n"] == 0


@pytest.mark.parametrize("classe, modulo, args, chave_q", [(MetadadosCrossref, MC, (UA, EMAIL), "query.bibliographic"),
                                                            (MetadadosOpenAlex, MO, (UA, CHAVE), "search.title")])
def test_titulo_longo_cortado_em_300(monkeypatch, classe, modulo, args, chave_q):
    visto = _chamar(monkeypatch, modulo, "{}")
    classe(*args).buscar("a" * 299 + " " + "b" * 50)
    assert visto["params"][chave_q] == "a" * 299


def test_leitura_crossref(monkeypatch):
    _chamar(monkeypatch, MC, _crossref(
        {"DOI": "10.1234/ABC", "title": [TITULO, "Predictive policing"], "issued": {"date-parts": [[2021, 5, 2]]},
         "abstract": "<jats:title>Abstract</jats:title><jats:p>Resumo &amp; mais.</jats:p>"},
        {"DOI": "https://doi.org/10.5555/x", "title": ["Outro"], "issued": {"date-parts": [[2019]]}},
        {"DOI": "nao-doi", "title": [], "issued": {"date-parts": [[None]]}, "abstract": 5},
        {"title": "texto em vez de lista", "issued": {"date-parts": [["2020"]]}},
        {"DOI": "10.1/y", "issued": {"date-parts": [[True]]}},
        {"issued": "2020"}, {"issued": {"date-parts": "2020"}}, {"issued": {"date-parts": []}},
        {"issued": {"date-parts": ["2020"]}}, {"issued": {"date-parts": [[]]}}, {"issued": None}, {"issued": {}},
        "nao-e-objeto",
    ))
    obras, reg = MetadadosCrossref(UA, EMAIL).buscar(TITULO)
    assert obras == [
        {"titulo": TITULO, "ano": 2021, "doi": "10.1234/abc", "resumo": "Resumo & mais."},
        {"titulo": "Outro", "ano": 2019, "doi": "10.5555/x", "resumo": None},
        {"titulo": None, "ano": None, "doi": None, "resumo": None},
        {"titulo": None, "ano": None, "doi": None, "resumo": None},
        {"titulo": None, "ano": None, "doi": None, "resumo": None},
    ] + [{"titulo": None, "ano": None, "doi": None, "resumo": None}] * 7
    assert reg.extras["n_resultados"] == 12 and reg.erro is None


def test_leitura_openalex(monkeypatch):
    _chamar(monkeypatch, MO, _openalex(
        {"doi": "https://doi.org/10.1234/ABC", "display_name": TITULO, "publication_year": 2021,
         "abstract_inverted_index": {"Um": [0], "resumo": [1]}},
        {"doi": None, "display_name": None, "publication_year": None, "abstract_inverted_index": None},
        {"doi": 5, "display_name": ["x"], "publication_year": "2020", "abstract_inverted_index": "x"},
        {"publication_year": True},
        "nao-e-objeto",
    ))
    obras, reg = MetadadosOpenAlex(UA, CHAVE).buscar(TITULO)
    assert obras == [
        {"titulo": TITULO, "ano": 2021, "doi": "10.1234/abc", "resumo": "Um resumo"},
        {"titulo": None, "ano": None, "doi": None, "resumo": None},
        {"titulo": None, "ano": None, "doi": None, "resumo": None},
        {"titulo": None, "ano": None, "doi": None, "resumo": None},
    ]
    assert reg.extras["n_resultados"] == 4


def test_leitura_usa_as_regras_do_dominio(monkeypatch):
    monkeypatch.setattr(M, "resumo_de_jats", lambda t: "JATS")
    monkeypatch.setattr(M, "resumo_de_indice_invertido", lambda i: "INDICE")
    _chamar(monkeypatch, MC, _crossref({"DOI": "10.1/a", "title": ["T"], "abstract": "<jats:p>x</jats:p>"}))
    assert MetadadosCrossref(UA, EMAIL).buscar("T")[0][0]["resumo"] == "JATS"
    _chamar(monkeypatch, MO, _openalex({"doi": "10.1/a", "display_name": "T", "abstract_inverted_index": {"x": [0]}}))
    assert MetadadosOpenAlex(UA, CHAVE).buscar("T")[0][0]["resumo"] == "INDICE"


@pytest.mark.parametrize("classe, modulo, args", [(MetadadosCrossref, MC, (UA, EMAIL)), (MetadadosOpenAlex, MO, (UA, CHAVE))])
@pytest.mark.parametrize("texto", ["nao e json", "[]", "null", "{}", '{"message": {"items": "x"}}', '{"results": {}}',
                                   '{"message": []}', '{"message": {}}'])
def test_corpo_invalido(monkeypatch, classe, modulo, args, texto):
    _chamar(monkeypatch, modulo, texto)
    obras, reg = classe(*args).buscar(TITULO)
    assert obras == [] and reg.erro == "resposta_inesperada: corpo_invalido"


@pytest.mark.parametrize("classe, modulo, args", [(MetadadosCrossref, MC, (UA, EMAIL)), (MetadadosOpenAlex, MO, (UA, CHAVE))])
def test_erro_http_e_cota(monkeypatch, classe, modulo, args):
    _chamar(monkeypatch, modulo, '{"x": 1}', erro="HTTP 429", http_status=429)
    obras, reg = classe(*args).buscar(TITULO)
    assert obras == [] and reg.erro == "HTTP 429" and reg.extras["cota_esgotada"] is True
    _chamar(monkeypatch, modulo, None, erro="ConnectionError", http_status=None)
    obras, reg = classe(*args).buscar(TITULO)
    assert obras == [] and reg.erro == "ConnectionError" and "cota_esgotada" not in reg.extras and reg.raw is None


def test_chave_ecoada_no_openalex_e_mascarada(monkeypatch):
    _chamar(monkeypatch, MO, _openalex({"doi": None, "display_name": f"titulo {CHAVE}", "publication_year": 2021}))
    obras, reg = MetadadosOpenAlex(UA, CHAVE).buscar(TITULO)
    assert CHAVE.encode() not in reg.raw and b"***" in reg.raw
    assert all(CHAVE not in json.dumps(o, ensure_ascii=False) for o in obras)
