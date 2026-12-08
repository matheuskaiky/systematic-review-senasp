"""Indexação dos artigos por embeddings: os textos de cada artigo, um por campo (o título; e o resumo, ou o trecho da busca
quando não há resumo), a impressão de cada texto com o seu campo, que vira a chave do vetor, a estimativa de tokens e custo, a leitura dos artigos com o resumo das fontes de
metadados, e a etapa em lotes (uma chamada por lote, chamada gravada como nas outras etapas, teto de custo antes de cada
chamada, cota diária, falhas e desistência)."""
import hashlib
import json
import math

import pytest

from adaptadores.bruto_local import BrutoLocal
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import embeddings as AE
from dominio import embeddings as DE
from dominio.erros import CotaDiariaEsgotada
from dominio.modelos import RegistroChamada
from dominio.servicos import hash_chave

REQ = "2026-12-03T12:00:00+00:00"
H = lambda t, x: hashlib.sha256(json.dumps([t, x], ensure_ascii=False).encode("utf-8")).hexdigest()  # noqa: E731
# impressão de um texto com o seu campo: um objeto JSON, que nunca coincide com a lista [título, texto] dos vetores antigos
S = lambda c, x: hashlib.sha256(json.dumps({"campo": c, "texto": x}, ensure_ascii=False).encode("utf-8")).hexdigest()  # noqa: E731


# ---------------------------------------------------------------- domínio: textos por campo
@pytest.mark.parametrize("artigo, esperado", [
    ({"titulo": "T", "resumo": "R", "snippet": "S"}, [("titulo", "T"), ("resumo", "R")]),
    ({"titulo": "T", "resumo": None, "snippet": "S"}, [("titulo", "T"), ("trecho", "S")]),
    ({"titulo": "T", "resumo": "", "snippet": "S"}, [("titulo", "T"), ("trecho", "S")]),
    ({"titulo": "T", "resumo": "  \n ", "snippet": "S"}, [("titulo", "T"), ("trecho", "S")]),
    ({"titulo": "T", "resumo": 5, "snippet": "S"}, [("titulo", "T"), ("trecho", "S")]),
    ({"titulo": "T", "resumo": b"R", "snippet": "S"}, [("titulo", "T"), ("trecho", "S")]),
    ({"titulo": "T", "resumo": ["R"], "snippet": {"a": 1}}, [("titulo", "T")]),
    ({"titulo": "T", "resumo": None, "snippet": None}, [("titulo", "T")]),
    ({"titulo": "T", "resumo": None, "snippet": "   "}, [("titulo", "T")]),
    ({"titulo": "T", "resumo": None, "snippet": ["S"]}, [("titulo", "T")]),
    ({"titulo": "T"}, [("titulo", "T")]),
    ({"titulo": "  T \n", "resumo": "\t R  ", "snippet": "S"}, [("titulo", "T"), ("resumo", "R")]),
    ({"titulo": "  T \n", "snippet": " S "}, [("titulo", "T"), ("trecho", "S")]),
    ({"titulo": "  T \n"}, [("titulo", "T")]),
    # o segundo texto igual ao título (depois do strip e do corte) não vira outro vetor
    ({"titulo": "T", "snippet": " T "}, [("titulo", "T")]),
    ({"titulo": " T", "resumo": "T\n", "snippet": "S"}, [("titulo", "T")]),            # resumo igual: não cai para o trecho
    ({"titulo": "T", "snippet": "t"}, [("titulo", "T"), ("trecho", "t")]),             # comparação exata, sem caixa
    ({"titulo": "A\u00e7\u00e3o", "snippet": "A\u00e7\u00e3o"}, [("titulo", "A\u00e7\u00e3o")]),
    ({"titulo": "A\u00e7\u00e3o", "snippet": "Ac\u0327a\u0303o"},                    # formas Unicode diferentes (NFC e NFD)
     [("titulo", "A\u00e7\u00e3o"), ("trecho", "Ac\u0327a\u0303o")]),
    ({"titulo": "a" * 600, "snippet": "a" * 500}, [("titulo", "a" * 500)]),
    ({"titulo": "a" * 600, "snippet": "a" * 600}, [("titulo", "a" * 500), ("trecho", "a" * 600)]),
])
def test_textos_por_campo(artigo, esperado):
    assert DE.textos_por_campo(artigo) == esperado


def test_tetos_de_tamanho():
    assert (DE.MAX_CARACTERES_TITULO, DE.MAX_CARACTERES_TEXTO) == (500, 6000)


@pytest.mark.parametrize("artigo, esperado", [
    ({"titulo": "a" * 600, "resumo": "R"}, [("titulo", "a" * 500), ("resumo", "R")]),
    ({"titulo": "T", "resumo": "b" * 7000}, [("titulo", "T"), ("resumo", "b" * 6000)]),
    ({"titulo": "T", "resumo": " " + "b" * 6000 + " c"}, [("titulo", "T"), ("resumo", "b" * 6000)]),
    ({"titulo": "a" * 600}, [("titulo", "a" * 500)]),
    ({"titulo": "a" * 500, "resumo": "b" * 6000}, [("titulo", "a" * 500), ("resumo", "b" * 6000)]),
    ({"titulo": "  " + "a" * 499 + " x", "snippet": "S"}, [("titulo", "a" * 499 + " "), ("trecho", "S")]),
    ({"titulo": "T", "snippet": "c" * 6001}, [("titulo", "T"), ("trecho", "c" * 6000)]),
])
def test_texto_cortado_depois_do_strip(artigo, esperado):
    assert DE.textos_por_campo(artigo) == esperado


@pytest.mark.parametrize("artigo", [{"titulo": ""}, {"titulo": "   "}, {"titulo": None}, {"titulo": 7}, {"titulo": ["T"]},
                                    {"titulo": b"T"}, {}, {"titulo": " \n", "resumo": "R", "snippet": "S"}])
def test_artigo_sem_titulo(artigo):
    with pytest.raises(ValueError) as e:
        DE.textos_por_campo(artigo)
    assert str(e.value) == "artigo sem título"


def test_campos_conhecidos():
    assert DE.CAMPOS_DE_EMBEDDING == ("ficha", "titulo", "resumo", "trecho")


@pytest.mark.parametrize("campo, texto", [("titulo", "T"), ("resumo", "Resumo com acentuação"), ("trecho", "b"),
                                          ("titulo", "titulo")])
def test_sha256_do_campo(campo, texto):
    assert DE.sha256_do_campo(campo, texto) == S(campo, texto)


@pytest.mark.parametrize("a, b", [(("titulo", "T"), ("resumo", "T")), (("resumo", "T"), ("trecho", "T")),
                                  (("titulo", "a b"), ("titulo", "a  b")), (("titulo", "A\u00e7\u00e3o"), ("titulo", "Ac\u0327a\u0303o"))])
def test_sha256_separa_campo_e_texto(a, b):
    assert DE.sha256_do_campo(*a) != DE.sha256_do_campo(*b)


@pytest.mark.parametrize("titulo, texto", [("titulo", "titulo"), ("resumo", "R"), ("trecho", "x"), ("campo", "texto")])
def test_sha256_do_campo_nunca_coincide_com_o_dos_vetores_antigos(titulo, texto):
    # um artigo antigo de título "titulo" e sem resumo tinha a impressão de ["titulo", "titulo"]
    assert DE.sha256_do_campo(titulo, texto) != H(titulo, texto)


def test_funcoes_antigas_removidas():
    assert not hasattr(DE, "texto_do_artigo") and not hasattr(DE, "sha256_do_texto")


@pytest.mark.parametrize("entradas, cpt, esperado", [
    ([], 3.4, 0),
    ([("ab", "cd")], 3.4, math.ceil(4 / 3.4) + 8),
    ([("a" * 17, "b" * 17)], 3.4, 10 + 8),
    ([("a" * 17, "b" * 17), ("c", "d")], 3.4, 18 + 1 + 8),
    ([("a" * 10, "b" * 10)], 4, 5 + 8),
    ([("a" * 10, "b" * 11)], 4, 6 + 8),
    ([(None, "abcd")], 3.4, math.ceil(4 / 3.4) + 8),             # texto sem título: só o texto conta
    ([(None, "a" * 17), (None, "b")], 3.4, 5 + 8 + 1 + 8),
])
def test_tokens_estimados(entradas, cpt, esperado):
    assert DE.TOKENS_PREFIXO_POR_TEXTO == 8
    assert DE.tokens_estimados(entradas, cpt) == esperado


@pytest.mark.parametrize("tokens, preco, esperado", [(1_000_000, 0.2, 0.2), (0, 0.2, 0.0), (500, 0.2, 0.0001), (10, 0, 0.0)])
def test_custo_estimado_usd(tokens, preco, esperado):
    assert DE.custo_estimado_usd(tokens, preco) == pytest.approx(esperado, abs=1e-15)


# ---------------------------------------------------------------- repositório: artigos com resumo
@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "b.db")
    for i in range(1, 6):
        r._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Título {i}", snippet=f"Trecho {i}" if i != 3 else None,
                   ano=2021)
    r.conn.commit()
    yield r
    r.conn.close()


def _meta(r, artigo_id, fonte, resumo):
    r._inserir("artigo_metadados", artigo_id=artigo_id, fonte=fonte, doi=f"10.1/{artigo_id}{fonte}", resumo=resumo,
               titulo_fonte="x", ano_fonte=2021, chamada_id=None, criado_em=REQ)
    r.conn.commit()


def test_artigos_para_embeddings_formato_e_ordem(repo):
    _meta(repo, 2, "openalex", "Resumo OA 2")
    _meta(repo, 2, "crossref", "Resumo CR 2")
    _meta(repo, 4, "crossref", None)
    _meta(repo, 4, "openalex", "Resumo OA 4")
    _meta(repo, 5, "crossref", "   ")
    _meta(repo, 5, "openalex", "")
    assert repo.artigos_para_embeddings() == [
        {"artigo_id": 1, "titulo": "Título 1", "snippet": "Trecho 1", "resumo": None},
        {"artigo_id": 2, "titulo": "Título 2", "snippet": "Trecho 2", "resumo": "Resumo CR 2"},
        {"artigo_id": 3, "titulo": "Título 3", "snippet": None, "resumo": None},
        {"artigo_id": 4, "titulo": "Título 4", "snippet": "Trecho 4", "resumo": "Resumo OA 4"},
        {"artigo_id": 5, "titulo": "Título 5", "snippet": "Trecho 5", "resumo": None},
    ]


def test_resumo_so_com_espacos_de_qualquer_tipo_conta_como_ausente(repo):
    _meta(repo, 1, "crossref", "\n\t \u00a0")                   # o strip() do Python: quebra de linha, tabulação, espaço duro
    _meta(repo, 1, "openalex", "Resumo OA 1")
    assert repo.artigos_para_embeddings(ids=[1])[0]["resumo"] == "Resumo OA 1"


@pytest.mark.parametrize("cr, oa, esperado", [(b"bytes", "Resumo OA", "Resumo OA"), (b"bytes", b"x", None),
                                               (b"x", "  ", None), ("Resumo CR", b"y", "Resumo CR")])
def test_resumo_em_bytes_conta_como_ausente(repo, cr, oa, esperado):
    _meta(repo, 1, "crossref", cr)
    _meta(repo, 1, "openalex", oa)
    assert repo.artigos_para_embeddings(ids=[1])[0]["resumo"] == esperado


def test_resumo_vem_cru(repo):
    _meta(repo, 1, "crossref", "  Resumo com espaços \n")
    assert repo.artigos_para_embeddings(ids=[1])[0]["resumo"] == "  Resumo com espaços \n"


@pytest.mark.parametrize("limite, ids, esperado", [
    (None, None, [1, 2, 3, 4, 5]), (2, None, [1, 2]), (10, None, [1, 2, 3, 4, 5]),
    (None, [4, 2], [2, 4]), (None, [2, 2, 9], [2]), (None, [], []), (1, [5, 3], [3]),
])
def test_artigos_para_embeddings_filtros(repo, limite, ids, esperado):
    assert [a["artigo_id"] for a in repo.artigos_para_embeddings(limite, ids)] == esperado


@pytest.mark.parametrize("limite", [0, -1, True, 1.5, "2"])
def test_limite_invalido(repo, limite):
    with pytest.raises(ValueError) as e:
        repo.artigos_para_embeddings(limite)
    assert str(e.value) == "O limite deve ser um inteiro positivo."


def test_leitura_em_numero_fixo_de_comandos(tmp_path):
    r = RepositorioSQLite(tmp_path / "c.db")
    for i in range(1, 301):
        r._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"T{i}")
        r._inserir("artigo_metadados", artigo_id=i, fonte="crossref", doi=f"10.1/{i}", resumo=f"R{i}", titulo_fonte="x",
                   ano_fonte=2021, chamada_id=None, criado_em=REQ)
    r.conn.commit()
    comandos = []
    r.conn.set_trace_callback(comandos.append)
    assert len(r.artigos_para_embeddings()) == 300
    assert len(r.artigos_para_embeddings(ids=list(range(1, 301)))) == 300
    r.conn.set_trace_callback(None)
    assert len(comandos) <= 4, comandos
    r.conn.close()


# ---------------------------------------------------------------- repositório: chaves já gravadas
def test_chaves_de_embeddings(repo):
    repo.salvar_embedding(1, "m", 3, "a" * 64, [0.0, 0.0, 0.0], None, REQ)
    repo.salvar_embedding(1, "m", 3, "b" * 64, [0.0, 0.0, 0.0], None, REQ)
    repo.salvar_embedding(2, "m", 3, "c" * 64, [0.0, 0.0, 0.0], None, REQ)
    repo.salvar_embedding(3, "outro", 3, "d" * 64, [0.0, 0.0, 0.0], None, REQ)
    repo.salvar_embedding(4, "m", 2, "e" * 64, [0.0, 0.0], None, REQ)
    repo.conn.execute("UPDATE embeddings SET vetor = 'corrompido' WHERE artigo_id = 2")
    repo.conn.commit()
    assert repo.chaves_de_embeddings("m", 3, [1, 2, 3, 4, 5]) == {(1, "a" * 64), (1, "b" * 64), (2, "c" * 64)}
    assert repo.chaves_de_embeddings("m", 3, [2, 2, 9]) == {(2, "c" * 64)}
    assert repo.chaves_de_embeddings("m", 2, [4]) == {(4, "e" * 64)}


@pytest.mark.parametrize("ids, esperado", [
    ([None, "1", True, 0, -1, 2 ** 70, 1.0, [1]], set()),
    ([None, "1", True, 0, 2 ** 70, 1], {(1, "a" * 64)}),
    ([9223372036854775807, 1], {(1, "a" * 64)}),
])
def test_chaves_ignoram_ids_de_outro_tipo_ou_fora_da_faixa(repo, ids, esperado):
    repo.salvar_embedding(1, "m", 3, "a" * 64, [0.0, 0.0, 0.0], None, REQ)
    comandos = []
    repo.conn.set_trace_callback(comandos.append)
    assert repo.chaves_de_embeddings("m", 3, ids) == esperado
    repo.conn.set_trace_callback(None)
    assert len(comandos) == (1 if esperado else 0)


@pytest.mark.parametrize("modelo, dimensao, ids", [
    ("", 3, [1]), (" m", 3, [1]), (None, 3, [1]), ("m\x00", 3, [1]), ("m", 0, [1]), ("m", 8193, [1]), ("m", True, [1]),
    ("m", "3", [1]), ("m", 3, []),
])
def test_chaves_com_argumento_invalido_ou_sem_ids_nao_consultam(repo, modelo, dimensao, ids):
    repo.salvar_embedding(1, "m", 3, "a" * 64, [0.0, 0.0, 0.0], None, REQ)
    comandos = []
    repo.conn.set_trace_callback(comandos.append)
    assert repo.chaves_de_embeddings(modelo, dimensao, ids) == set()
    repo.conn.set_trace_callback(None)
    assert comandos == []


def test_chaves_em_um_comando(tmp_path):
    r = RepositorioSQLite(tmp_path / "d.db")
    for i in range(1, 301):
        r._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"T{i}")
        r.salvar_embedding(i, "m", 2, f"{i:064x}", [0.0, 1.0], None, REQ)
    comandos = []
    r.conn.set_trace_callback(comandos.append)
    assert len(r.chaves_de_embeddings("m", 2, list(range(1, 301)))) == 300
    r.conn.set_trace_callback(None)
    assert len(comandos) == 1 and " IN (" in comandos[0], comandos     # filtra pelos ids no banco, não em Python
    r.conn.close()


# ---------------------------------------------------------------- etapa: seleção
class Gerador:
    """Gerador falso: vetores de 3 números; `falhas` = números das chamadas (1, 2, ...) que falham; `cota_no` = chamada que
    esgota a cota diária; `custo` = custo de cada chamada; `dimensao_errada` = devolve vetores de 2 números."""
    nome = "falso"
    modelo = "modelo-teste"
    dimensao = 3

    def __init__(self, falhas=(), cota_no=None, custo=0.001, dimensao_errada=False):
        self.falhas, self.cota_no, self.custo, self.dimensao_errada, self.pedidos = set(falhas), cota_no, custo, dimensao_errada, []

    def gerar(self, entradas, tarefa):
        self.pedidos.append((list(entradas), tarefa))
        n = len(self.pedidos)
        reg = RegistroChamada(provedor=self.nome, operacao="embeddings", parametros={"quantidade": len(entradas)},
                              requisitado_em=f"2026-12-03T12:00:0{n}+00:00", http_status=200, custo_usd=self.custo, raw=b"{}",
                              raw_ext="json")
        if self.cota_no == n:
            reg.erro, reg.http_status = "HTTP 429", 429
            reg.extras["cota_diaria_esgotada"] = True
            reg.extras["cota_renova_em_s"] = 3600
            return None, reg
        if n in self.falhas:
            reg.erro = "resposta_inesperada: sem embeddings"
            return None, reg
        d = 2 if self.dimensao_errada else 3
        return [[float(n), float(i), 0.5][:d] for i in range(len(entradas))], reg


def _guardar(repo, artigo_id, modelo, dimensao, sha, campo="ficha"):
    repo.salvar_embedding(artigo_id, modelo, dimensao, sha, [0.0] * dimensao, None, REQ, campo=campo)


RESUMO_VAZIO = {"selecionados": 0, "sem_titulo": 0, "ja_indexados": 0, "a_indexar": 0, "a_indexar_titulo": 0,
                "a_indexar_resumo": 0, "a_indexar_trecho": 0}


def test_selecionar(repo):
    g = Gerador()
    _meta(repo, 2, "crossref", "Resumo 2")
    repo._inserir("artigos", artigo_id=6, chave_dedup="k6", titulo="   ")
    repo.conn.commit()
    _guardar(repo, 1, "modelo-teste", 3, S("titulo", "Título 1"), "titulo")   # já indexado: mesmo modelo, dimensão e texto
    _guardar(repo, 1, "modelo-teste", 3, H("Título 1", "Trecho 1"))           # vetor antigo (ficha): não conta pelo trecho
    _guardar(repo, 2, "modelo-teste", 3, S("trecho", "Trecho 2"), "trecho")   # agora há resumo: o trecho não entra
    _guardar(repo, 3, "outro-modelo", 3, S("titulo", "Título 3"), "titulo")   # outro modelo
    _guardar(repo, 4, "modelo-teste", 4, S("titulo", "Título 4"), "titulo")   # outra dimensão
    artigos = repo.artigos_para_embeddings()
    pendentes, resumo = AE.selecionar(repo, g, artigos)
    assert resumo == {"selecionados": 6, "sem_titulo": 1, "ja_indexados": 1, "a_indexar": 8, "a_indexar_titulo": 4,
                      "a_indexar_resumo": 1, "a_indexar_trecho": 3}
    assert list(resumo) == ["selecionados", "sem_titulo", "ja_indexados", "a_indexar", "a_indexar_titulo",
                            "a_indexar_resumo", "a_indexar_trecho"]
    assert pendentes == [
        {"artigo_id": 1, "campo": "trecho", "texto": "Trecho 1", "sha256": S("trecho", "Trecho 1")},
        {"artigo_id": 2, "campo": "titulo", "texto": "Título 2", "sha256": S("titulo", "Título 2")},
        {"artigo_id": 2, "campo": "resumo", "texto": "Resumo 2", "sha256": S("resumo", "Resumo 2")},
        {"artigo_id": 3, "campo": "titulo", "texto": "Título 3", "sha256": S("titulo", "Título 3")},
        {"artigo_id": 4, "campo": "titulo", "texto": "Título 4", "sha256": S("titulo", "Título 4")},
        {"artigo_id": 4, "campo": "trecho", "texto": "Trecho 4", "sha256": S("trecho", "Trecho 4")},
        {"artigo_id": 5, "campo": "titulo", "texto": "Título 5", "sha256": S("titulo", "Título 5")},
        {"artigo_id": 5, "campo": "trecho", "texto": "Trecho 5", "sha256": S("trecho", "Trecho 5")},
    ]
    assert g.pedidos == []


def test_selecionar_nao_confunde_vetor_antigo_com_o_do_titulo(repo):
    # título "titulo" sem resumo nem trecho: a impressão antiga era a de ["titulo", "titulo"]
    repo._inserir("artigos", artigo_id=7, chave_dedup="k7", titulo="titulo")
    repo.conn.commit()
    _guardar(repo, 7, "modelo-teste", 3, H("titulo", "titulo"))
    pendentes, resumo = AE.selecionar(repo, Gerador(), repo.artigos_para_embeddings(ids=[7]))
    assert pendentes == [{"artigo_id": 7, "campo": "titulo", "texto": "titulo", "sha256": S("titulo", "titulo")}]
    assert (resumo["ja_indexados"], resumo["a_indexar"]) == (0, 1)


def test_selecionar_com_vetor_gravado_corrompido_conta_como_indexado(repo):
    _guardar(repo, 1, "modelo-teste", 3, S("titulo", "Título 1"), "titulo")
    repo.conn.execute("UPDATE embeddings SET vetor = '[1,' WHERE artigo_id = 1")
    repo.conn.commit()
    _, resumo = AE.selecionar(repo, Gerador(), repo.artigos_para_embeddings(ids=[1, 2]))
    assert resumo == {"selecionados": 2, "sem_titulo": 0, "ja_indexados": 1, "a_indexar": 3, "a_indexar_titulo": 1,
                      "a_indexar_resumo": 0, "a_indexar_trecho": 2}


def test_selecionar_tudo_indexado(repo):
    for c, x in (("titulo", "Título 1"), ("trecho", "Trecho 1")):
        _guardar(repo, 1, "modelo-teste", 3, S(c, x), c)
    pendentes, resumo = AE.selecionar(repo, Gerador(), repo.artigos_para_embeddings(ids=[1]))
    assert pendentes == [] and resumo == {**RESUMO_VAZIO, "selecionados": 1, "ja_indexados": 2}


def test_selecionar_le_as_chaves_uma_vez(repo):
    vistos = []
    original = repo.chaves_de_embeddings
    repo.chaves_de_embeddings = lambda *a: vistos.append(a) or original(*a)
    repo.embedding_do_artigo = lambda *a: pytest.fail("selecionar não decodifica vetores")
    artigos = repo.artigos_para_embeddings()
    AE.selecionar(repo, Gerador(), artigos)
    assert vistos == [("modelo-teste", 3, [1, 2, 3, 4, 5])]
    vistos.clear()
    AE.selecionar(repo, Gerador(), [])
    assert vistos == [("modelo-teste", 3, [])]


def test_selecionar_usa_as_regras_do_dominio(repo, monkeypatch):
    monkeypatch.setattr(DE, "textos_por_campo", lambda a: [("titulo", "X"), ("resumo", "Y"), ("trecho", "Z")])
    monkeypatch.setattr(DE, "sha256_do_campo", lambda c, x: f"{c}-{x}".ljust(64, "0"))
    pendentes, resumo = AE.selecionar(repo, Gerador(), repo.artigos_para_embeddings(ids=[1]))
    assert [(p["campo"], p["texto"], p["sha256"]) for p in pendentes] == [
        ("titulo", "X", "titulo-X".ljust(64, "0")), ("resumo", "Y", "resumo-Y".ljust(64, "0")),
        ("trecho", "Z", "trecho-Z".ljust(64, "0"))]
    assert (resumo["a_indexar_titulo"], resumo["a_indexar_resumo"], resumo["a_indexar_trecho"]) == (1, 1, 1)


def test_selecionar_segue_a_ordem_recebida(repo):
    artigos = list(reversed(repo.artigos_para_embeddings()))
    pendentes, _ = AE.selecionar(repo, Gerador(), artigos)
    assert [(p["artigo_id"], p["campo"]) for p in pendentes] == [
        (5, "titulo"), (5, "trecho"), (4, "titulo"), (4, "trecho"), (3, "titulo"), (2, "titulo"), (2, "trecho"),
        (1, "titulo"), (1, "trecho")]


def test_selecionar_vazio(repo):
    assert AE.selecionar(repo, Gerador(), []) == ([], RESUMO_VAZIO)


# ---------------------------------------------------------------- etapa: indexação
@pytest.fixture
def amb(repo, tmp_path):
    repo.conn.execute("UPDATE artigos SET snippet = NULL")         # só o título: um texto por artigo
    repo.conn.commit()
    run = repo.iniciar_execucao("indexar-embeddings", "h", "{}", None)
    return repo, BrutoLocal(tmp_path / "raw"), run


def _pend(repo):
    return AE.selecionar(repo, Gerador(), repo.artigos_para_embeddings())[0]


def _rodar(amb, g, pendentes, lote=2, teto=10.0, preco=0.2, cpt=3.4, **k):
    repo, bruto, run = amb
    return AE.indexar(repo, bruto, g, run, pendentes, lote, teto, preco, cpt, dormir=k.pop("dormir", lambda s: None), **k)


def _metricas(repo, run):
    return {l["chave"]: l["valor"] for l in repo.conn.execute("SELECT chave, valor FROM metricas_run WHERE run_id = ?", (run,))}


def _vetores(repo):
    return [tuple(l) for l in repo.conn.execute(
        "SELECT artigo_id, campo, modelo, dimensao, texto_sha256, vetor, chamada_id, criado_em FROM embeddings "
        "ORDER BY embedding_id")]


def _chamadas(repo, run):
    return [tuple(l) for l in repo.conn.execute(
        "SELECT chamada_id, provedor, etapa, alvo_tipo, alvo_id, erro FROM chamadas WHERE run_id = ? ORDER BY chamada_id", (run,))]


def test_indexa_em_lotes_e_grava_cada_vetor_com_a_sua_chamada(amb):
    repo, _, run = amb
    repo.conn.execute("UPDATE artigos SET snippet = 'Trecho 1' WHERE artigo_id = 1")
    repo.conn.commit()
    _meta(repo, 2, "crossref", "Resumo 2")
    g = Gerador()
    pend = _pend(repo)
    r = _rodar(amb, g, pend, lote=2)
    assert r == {"lotes": 4, "chamadas": 4, "textos_gravados": 7, "lotes_falhos": 0, "desistencias": 0,
                 "parou_por_custo": False, "custo_usd": pytest.approx(0.004)}
    assert g.pedidos == [([(None, "Título 1"), (None, "Trecho 1")], "documento"),      # cada texto sem título: o campo sozinho
                         ([(None, "Título 2"), (None, "Resumo 2")], "documento"),
                         ([(None, "Título 3"), (None, "Título 4")], "documento"),
                         ([(None, "Título 5")], "documento")]
    ch = _chamadas(repo, run)
    assert [c[1:] for c in ch] == [("falso", "embeddings_artigos", "lote", "textos:2:1", None),
                                   ("falso", "embeddings_artigos", "lote", "textos:2:2", None),
                                   ("falso", "embeddings_artigos", "lote", "textos:2:3", None),
                                   ("falso", "embeddings_artigos", "lote", "textos:1:5", None)]
    ids = [c[0] for c in ch]
    assert _vetores(repo) == [
        (1, "titulo", "modelo-teste", 3, S("titulo", "Título 1"), "[1.0,0.0,0.5]", ids[0], "2026-12-03T12:00:01+00:00"),
        (1, "trecho", "modelo-teste", 3, S("trecho", "Trecho 1"), "[1.0,1.0,0.5]", ids[0], "2026-12-03T12:00:01+00:00"),
        (2, "titulo", "modelo-teste", 3, S("titulo", "Título 2"), "[2.0,0.0,0.5]", ids[1], "2026-12-03T12:00:02+00:00"),
        (2, "resumo", "modelo-teste", 3, S("resumo", "Resumo 2"), "[2.0,1.0,0.5]", ids[1], "2026-12-03T12:00:02+00:00"),
        (3, "titulo", "modelo-teste", 3, S("titulo", "Título 3"), "[3.0,0.0,0.5]", ids[2], "2026-12-03T12:00:03+00:00"),
        (4, "titulo", "modelo-teste", 3, S("titulo", "Título 4"), "[3.0,1.0,0.5]", ids[2], "2026-12-03T12:00:03+00:00"),
        (5, "titulo", "modelo-teste", 3, S("titulo", "Título 5"), "[4.0,0.0,0.5]", ids[3], "2026-12-03T12:00:04+00:00"),
    ]
    assert _metricas(repo, run) == {"embeddings_textos_gravados": 7, "embeddings_lotes_falhos": 0,
                                    "embeddings_desistencias": 0, "embeddings_lote": 2}


def test_vetores_antigos_ficam_ao_lado_dos_novos(amb):
    repo, _, run = amb
    _guardar(repo, 1, "modelo-teste", 3, H("Título 1", "Título 1"))
    _rodar(amb, Gerador(), _pend(repo)[:1], lote=2)
    assert [(v[0], v[1], v[4]) for v in _vetores(repo)] == [(1, "ficha", H("Título 1", "Título 1")),
                                                             (1, "titulo", S("titulo", "Título 1"))]


def test_chave_de_idempotencia(amb):
    repo, _, run = amb
    pend = _pend(repo)
    _rodar(amb, Gerador(), pend[:2], lote=2)
    esperada = hash_chave("embeddings_artigos", "falso", "modelo-teste", 3,
                          f"1:{S('titulo', 'Título 1')}", f"2:{S('titulo', 'Título 2')}")
    assert repo.ja_feito(run, esperada)


def test_repetir_na_mesma_execucao_nao_chama_de_novo(amb):
    repo, _, run = amb
    pend = _pend(repo)
    _rodar(amb, Gerador(), pend)
    g = Gerador()
    r = _rodar(amb, g, pend)
    assert g.pedidos == [] and r["chamadas"] == 0 and r["textos_gravados"] == 0 and len(_chamadas(repo, run)) == 3


def test_lote_que_falha_fica_registrado_e_os_outros_seguem(amb, caplog):
    repo, _, run = amb
    with caplog.at_level("ERROR"):
        r = _rodar(amb, Gerador(falhas={2}), _pend(repo), lote=2)
    assert ("[embeddings_artigos] FALHA do lote (textos=2 primeiro=3): resposta_inesperada: sem embeddings"
            in [x.getMessage() for x in caplog.records])
    assert (r["chamadas"], r["textos_gravados"], r["lotes_falhos"]) == (3, 3, 1)
    assert [v[0] for v in _vetores(repo)] == [1, 2, 5]
    assert [c[5] for c in _chamadas(repo, run)] == [None, "resposta_inesperada: sem embeddings", None]
    assert _metricas(repo, run)["embeddings_lotes_falhos"] == 1


def test_desiste_do_lote_depois_de_tres_falhas_na_execucao(amb):
    repo, _, run = amb
    pend = _pend(repo)[:1]
    for _ in range(3):
        assert _rodar(amb, Gerador(falhas={1}), pend, lote=2)["lotes_falhos"] == 1
    g = Gerador()
    r = _rodar(amb, g, pend, lote=2)
    assert g.pedidos == [] and (r["chamadas"], r["desistencias"], r["lotes_falhos"]) == (0, 1, 0)
    assert _metricas(repo, run)["embeddings_desistencias"] == 1


def test_max_falhas_por_lote_configuravel(amb):
    repo, _, run = amb
    pend = _pend(repo)[:1]
    _rodar(amb, Gerador(falhas={1}), pend, lote=2)
    g = Gerador()
    assert _rodar(amb, g, pend, lote=2, max_falhas_por_lote=1)["desistencias"] == 1 and g.pedidos == []


def _tokens(pend, i, j):
    return DE.tokens_estimados([(None, p["texto"]) for p in pend[i:j]], 3.4)


def test_teto_de_custo_para_antes_da_chamada(amb):
    repo, _, run = amb
    pend = _pend(repo)
    est2 = DE.custo_estimado_usd(_tokens(pend, 2, 4), 1000.0)
    teto = 0.001 + est2 - 1e-9                                  # a 1ª chamada custa 0,001; a 2ª passaria do teto por pouco
    g = Gerador(custo=0.001)
    r = _rodar(amb, g, pend, lote=2, teto=teto, preco=1000.0)
    assert len(g.pedidos) == 1 and r["parou_por_custo"] is True and r["chamadas"] == 1 and r["textos_gravados"] == 2
    m = _metricas(repo, run)
    assert m["embeddings_parou_por_custo"] == 1 and m["embeddings_teto_custo_usd"] == pytest.approx(teto)
    assert m["embeddings_custo_estimado_proxima_chamada_usd"] == pytest.approx(est2)
    assert m["embeddings_textos_gravados"] == 2


def test_teto_igual_ao_custo_passa(amb):
    repo, _, run = amb
    pend = _pend(repo)[:2]
    est = DE.custo_estimado_usd(_tokens(pend, 0, 2), 1000.0)
    g = Gerador()
    r = _rodar(amb, g, pend, lote=2, teto=est, preco=1000.0)
    assert len(g.pedidos) == 1 and r["parou_por_custo"] is False


def test_teto_conta_o_custo_ja_gasto_na_execucao(amb):
    repo, _, run = amb
    pend = _pend(repo)
    _rodar(amb, Gerador(custo=0.5), pend[:2], lote=2)           # mesma execução: US$ 0,50 já gastos
    g = Gerador()
    r = _rodar(amb, g, pend[2:4], lote=2, teto=0.5 + DE.custo_estimado_usd(_tokens(pend, 2, 4), 0.2) - 1e-9)
    assert g.pedidos == [] and r["parou_por_custo"] is True and r["custo_usd"] == pytest.approx(0.5)


def test_custo_da_execucao_soma_o_anterior(amb):
    repo, _, run = amb
    pend = _pend(repo)
    _rodar(amb, Gerador(custo=0.25), pend[:2], lote=2)
    r = _rodar(amb, Gerador(custo=0.25), pend[2:4], lote=2)
    assert r["custo_usd"] == pytest.approx(0.5)


def test_cota_diaria_para_e_preserva_os_lotes_anteriores(amb):
    repo, _, run = amb
    g = Gerador(cota_no=2)
    with pytest.raises(CotaDiariaEsgotada) as e:
        _rodar(amb, g, _pend(repo), lote=2)
    assert (e.value.provedor, e.value.renova_em_s, e.value.motivo) == ("falso", 3600, "cota_diaria")
    assert str(e.value.detalhe) == "Os textos do lote afetado seguem sem vetor."
    assert len(g.pedidos) == 2 and [v[0] for v in _vetores(repo)] == [1, 2]
    assert [c[5] for c in _chamadas(repo, run)] == [None, "HTTP 429"]
    assert _metricas(repo, run)["embeddings_parada_cota_diaria"] == 1


def test_cota_grava_a_contagem_dos_textos_ja_gravados_e_nao_pausa(amb):
    repo, _, run = amb
    pausas = []
    with pytest.raises(CotaDiariaEsgotada):
        _rodar(amb, Gerador(cota_no=2), _pend(repo), lote=2, pausa=1.5, dormir=pausas.append)
    assert pausas == [1.5]                                      # depois da 1ª chamada; nenhuma antes de parar pela cota
    assert _metricas(repo, run)["embeddings_textos_gravados"] == 2


def test_lote_abandonado_nao_pausa(amb):
    repo, _, run = amb
    pend = _pend(repo)[:1]
    for _ in range(3):
        _rodar(amb, Gerador(falhas={1}), pend, lote=2)
    pausas = []
    _rodar(amb, Gerador(), pend, lote=2, pausa=1.5, dormir=pausas.append)
    assert pausas == []


def test_parada_pelo_teto_nao_pausa(amb):
    repo, _, run = amb
    pausas = []
    r = _rodar(amb, Gerador(), _pend(repo), lote=2, teto=1e-12, pausa=1.5, dormir=pausas.append)
    assert r["parou_por_custo"] and r["chamadas"] == 0 and pausas == []


def test_falha_ao_gravar_registra_a_chamada_e_propaga(amb):
    repo, _, run = amb
    with pytest.raises(ValueError) as e:
        _rodar(amb, Gerador(dimensao_errada=True), _pend(repo), lote=2)
    assert str(e.value) == "vetor inválido"
    assert _vetores(repo) == []
    (c,) = _chamadas(repo, run)
    assert c[5].startswith("falha_ao_gravar: ValueError")


def test_pausa_depois_de_cada_chamada(amb):
    repo, _, run = amb
    pend = _pend(repo)
    _rodar(amb, Gerador(), pend[:2], lote=2)                    # 1º lote já feito nesta execução: sem chamada e sem pausa
    pausas = []
    _rodar(amb, Gerador(falhas={1}), pend, lote=2, pausa=1.5, dormir=pausas.append)
    assert pausas == [1.5, 1.5]


def test_sem_pendentes(amb):
    repo, _, run = amb
    g = Gerador()
    r = _rodar(amb, g, [], lote=2)
    assert g.pedidos == [] and r == {"lotes": 0, "chamadas": 0, "textos_gravados": 0, "lotes_falhos": 0, "desistencias": 0,
                                     "parou_por_custo": False, "custo_usd": 0.0}
    assert _metricas(repo, run)["embeddings_lote"] == 2


@pytest.mark.parametrize("lote", [0, 101, -1, True, 2.0, "2", None])
def test_lote_fora_da_faixa(amb, lote):
    repo, _, run = amb
    g = Gerador()
    with pytest.raises(ValueError) as e:
        _rodar(amb, g, _pend(repo), lote=lote)
    assert str(e.value) == "lote deve estar entre 1 e 100"
    assert g.pedidos == [] and _chamadas(repo, run) == []


def test_lote_de_100(amb):
    repo, _, run = amb
    for i in range(6, 106):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Título {i}")
    repo.conn.commit()
    g = Gerador()
    r = _rodar(amb, g, _pend(repo), lote=100, teto=100.0)
    assert [len(p[0]) for p in g.pedidos] == [100, 5] and r["textos_gravados"] == 105
