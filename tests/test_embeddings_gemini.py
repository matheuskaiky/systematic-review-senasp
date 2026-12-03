"""Adaptador de embeddings da Gemini (gemini-embedding-2, 768 dimensões) e a rota simulada: corpo do pedido, leitura
da resposta (tudo ou nada), tokens, custo e registro da chamada. Nenhum teste abre conexão."""
import hashlib
import inspect
import json
import math

import pytest

from adaptadores import REGISTROS, simulados
from adaptadores import embeddings_gemini as EG
from adaptadores.embeddings_gemini import EmbeddingsGemini
from dominio import portas

CHAVE = "chave-gemini-xyz"
D = 768


def _vetor(i, d=D):
    return [round(0.001 * (i + 1) + 0.0001 * k, 6) for k in range(d)]


def _corpo(n=2, d=D, uso=True, **extra):
    c = {"embeddings": [{"values": _vetor(i, d)} for i in range(n)]}
    if uso:
        c["usageMetadata"] = {"promptTokenCount": 120}
    c.update(extra)
    return json.dumps(c)


class _Resp:
    def __init__(self, texto):
        self.text, self.content = texto, texto.encode()


def _chamar(monkeypatch, texto=None, erro=None, http_status=200):
    visto = {"_n": 0}

    def falso(metodo, url, **kw):
        visto["_n"] += 1
        visto.update(metodo=metodo, url=url, **kw)
        return {"resp": _Resp(texto) if texto is not None else None, "http_status": http_status, "latencia_ms": 400,
                "tentativas": 1, "erro": erro, "latencia_total_ms": 400, "historico": [], "corpo_erro": None}

    monkeypatch.setattr(EG, "chamar", falso)
    return visto


def _ad(**k):
    return EmbeddingsGemini(CHAVE, **{"preco_entrada_por_m": 0.20, **k})


# ---------------------------------------------------------------- porta, registro e construcao
def test_porta_e_registro():
    P = portas.GeradorEmbeddings
    assert getattr(P, "_is_protocol", False) is True
    assert {k: str(v) for k, v in P.__annotations__.items()} == {"nome": "<class 'str'>", "modelo": "<class 'str'>",
                                                                  "dimensao": "<class 'int'>"}
    sig = inspect.signature(P.gerar)
    assert list(sig.parameters) == ["self", "entradas", "tarefa"]
    assert (sig.parameters["entradas"].annotation, sig.parameters["tarefa"].annotation) == (list, str)
    assert str(sig.return_annotation) == "tuple[typing.Optional[list], typing.Optional[dominio.modelos.RegistroChamada]]"
    assert REGISTROS["embeddings"] == {"gemini_embeddings": EmbeddingsGemini}
    portas_reg = list(REGISTROS)
    assert portas_reg.index("embeddings") == portas_reg.index("armazenamento") - 1
    assert list(inspect.signature(EmbeddingsGemini).parameters) == [
        "chave", "modelo", "dimensao", "preco_entrada_por_m", "timeout", "base_url"]
    a = EmbeddingsGemini(CHAVE)
    assert (a.nome, a.modelo, a.dimensao, a._preco, a._timeout, a._base) == (
        "gemini_embeddings", "gemini-embedding-2", 768, None, 60, "https://generativelanguage.googleapis.com/v1beta")


# ---------------------------------------------------------------- pedido
def test_corpo_do_pedido_de_documentos(monkeypatch):
    v = _chamar(monkeypatch, _corpo(2))
    vetores, reg = _ad().gerar([("Título A", "Texto A"), (None, "Texto B")], "documento")
    assert v["_n"] == 1 and v["metodo"] == "POST"
    assert v["url"] == "https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-2:batchEmbedContents"
    assert v["headers"] == {"x-goog-api-key": CHAVE, "Content-Type": "application/json"}
    assert v["timeout"] == 60
    assert v["json_body"] == {"requests": [
        {"model": "models/gemini-embedding-2", "content": {"parts": [{"text": "title: Título A | text: Texto A"}]},
         "outputDimensionality": 768},
        {"model": "models/gemini-embedding-2", "content": {"parts": [{"text": "title: none | text: Texto B"}]},
         "outputDimensionality": 768}]}
    assert len(vetores) == 2 and vetores[0] == _vetor(0) and vetores[1] == _vetor(1)


def test_corpo_do_pedido_de_consulta(monkeypatch):
    v = _chamar(monkeypatch, _corpo(1))
    vetores, reg = _ad().gerar([(None, "policiamento preditivo")], "consulta")
    assert v["json_body"]["requests"][0]["content"] == {
        "parts": [{"text": "task: search result | query: policiamento preditivo"}]}
    assert reg.parametros["tarefa"] == "consulta"


def test_textos_vao_sem_aparar(monkeypatch):
    v = _chamar(monkeypatch, _corpo(1))
    _ad().gerar([("  T  ", "  corpo\n")], "documento")
    assert v["json_body"]["requests"][0]["content"]["parts"][0]["text"] == "title:   T   | text:   corpo\n"


def test_modelo_e_dimensao_configurados(monkeypatch):
    v = _chamar(monkeypatch, _corpo(1, d=1536))
    vetores, reg = _ad(modelo="outro-modelo", dimensao=1536, base_url="http://x/v1").gerar([(None, "a")], "documento")
    assert v["url"] == "http://x/v1/models/outro-modelo:batchEmbedContents"
    assert v["json_body"]["requests"][0]["model"] == "models/outro-modelo"
    assert v["json_body"]["requests"][0]["outputDimensionality"] == 1536 and len(vetores[0]) == 1536


# ---------------------------------------------------------------- entradas recusadas antes da chamada
def test_lista_vazia_nao_chama(monkeypatch):
    v = _chamar(monkeypatch, _corpo(0))
    assert _ad().gerar([], "documento") == ([], None) and v["_n"] == 0


@pytest.mark.parametrize("entradas, tarefa, msg", [
    (None, "documento", "entradas deve ser uma lista de pares (título, texto)"),
    ((("T", "a"),), "documento", "entradas deve ser uma lista de pares (título, texto)"),
    ("texto", "documento", "entradas deve ser uma lista de pares (título, texto)"),
    ([("T", "a"), "b"], "documento", "entrada inválida na posição 1 (esperado par (título, texto))"),
    ([("a",)], "documento", "entrada inválida na posição 0 (esperado par (título, texto))"),
    ([("T", "a", "x")], "documento", "entrada inválida na posição 0 (esperado par (título, texto))"),
    ([None], "documento", "entrada inválida na posição 0 (esperado par (título, texto))"),
    ([["T", ""]], "documento", "texto vazio ou inválido na posição 0"),
    ([], "busca", "tarefa inválida: 'busca' (use 'documento' ou 'consulta')"),
    (None, "busca", "tarefa inválida: 'busca' (use 'documento' ou 'consulta')"),
    ([("T", "")], "consulta", "texto vazio ou inválido na posição 0"),
    ([("a",), (None, "")], "documento", "entrada inválida na posição 0 (esperado par (título, texto))"),
    ([(None, "a")], "busca", "tarefa inválida: 'busca' (use 'documento' ou 'consulta')"),
    ([(None, "a")], None, "tarefa inválida: None (use 'documento' ou 'consulta')"),
    ([(None, "")], "documento", "texto vazio ou inválido na posição 0"),
    ([(None, "a"), (None, "   \n")], "documento", "texto vazio ou inválido na posição 1"),
    ([(None, "a"), (None, None)], "documento", "texto vazio ou inválido na posição 1"),
    ([(None, "a"), (None, 5)], "documento", "texto vazio ou inválido na posição 1"),
    ([("T", "a")], "consulta", "consulta não leva título (posição 0)"),
    ([(None, "a"), ("", "b")], "consulta", "consulta não leva título (posição 1)"),
    ([(1, "a")], "documento", "título inválido na posição 0"),
    ([("  ", "a")], "documento", "título inválido na posição 0"),
    ([(1, "")], "documento", "texto vazio ou inválido na posição 0"),
    ([("T", "a"), (None, "")], "documento", "texto vazio ou inválido na posição 1"),
    ([(None, "a")] * 101, "documento", "no máximo 100 textos por chamada (recebidos 101)"),
    ([(None, "")] * 101, "documento", "no máximo 100 textos por chamada (recebidos 101)"),
    ([(None, "a")] * 101, "busca", "tarefa inválida: 'busca' (use 'documento' ou 'consulta')"),
])
def test_entradas_invalidas(monkeypatch, entradas, tarefa, msg):
    v = _chamar(monkeypatch, _corpo(1))
    with pytest.raises(ValueError) as e:
        _ad().gerar(entradas, tarefa)
    assert str(e.value) == msg and v["_n"] == 0


def test_par_em_lista_e_aceito(monkeypatch):
    v = _chamar(monkeypatch, _corpo(1))
    vetores, _ = _ad().gerar([["T", "a"]], "documento")
    assert v["_n"] == 1 and vetores is not None


def test_cem_textos_cabem_numa_chamada(monkeypatch):
    v = _chamar(monkeypatch, _corpo(100))
    vetores, reg = _ad().gerar([(None, f"t{i}") for i in range(100)], "documento")
    assert v["_n"] == 1 and len(vetores) == 100 and reg.parametros["quantidade"] == 100


# ---------------------------------------------------------------- registro, tokens e custo
def test_registro_de_sucesso(monkeypatch):
    _chamar(monkeypatch, _corpo(2))
    vetores, reg = _ad().gerar([("A", "x"), (None, "y")], "documento")
    textos = ["title: A | text: x", "title: none | text: y"]
    assert (reg.provedor, reg.operacao, reg.http_status, reg.latencia_ms, reg.tentativas, reg.erro, reg.raw_ext) == (
        "gemini_embeddings", "embeddings", 200, 400, 1, None, "json")
    assert reg.parametros == {"modelo": "gemini-embedding-2", "dimensao": 768, "tarefa": "documento", "quantidade": 2,
                              "textos_sha256": [hashlib.sha256(t.encode()).hexdigest() for t in textos]}
    assert reg.raw == _corpo(2).encode() and reg.requisitado_em
    assert reg.tokens_entrada == 120 and reg.tokens_saida == 0
    assert reg.custo_usd == pytest.approx(120 * 0.20 / 1_000_000)
    assert reg.extras.get("custo_origem") == "calculado_por_tokens" and "tokens_estimados" not in reg.extras
    assert CHAVE not in json.dumps(reg.parametros) and CHAVE.encode() not in reg.raw


@pytest.mark.parametrize("uso", [None, {}, {"promptTokenCount": None}, {"promptTokenCount": -1},
                                 {"promptTokenCount": "120"}, {"promptTokenCount": True}, {"promptTokenCount": 120.0},
                                 {"promptTokenCount": [120]}, {"promptTokenCount": {"n": 120}}, "x", [1], 5,
                                 "null", True])
def test_tokens_estimados_sem_contagem_valida(monkeypatch, uso):
    corpo = json.loads(_corpo(2, uso=False))
    if uso == "null":
        corpo["usageMetadata"] = None
    elif uso is not None:
        corpo["usageMetadata"] = uso
    _chamar(monkeypatch, json.dumps(corpo))
    vetores, reg = _ad().gerar([("A", "x"), (None, "yy")], "documento")
    esperado = max(1, (len("title: A | text: x") + len("title: none | text: yy")) // 4)
    assert vetores is not None and reg.tokens_entrada == esperado and reg.extras["tokens_estimados"] is True
    assert reg.custo_usd == pytest.approx(esperado * 0.20 / 1_000_000)


def test_sem_preco_custo_desconhecido(monkeypatch):
    _chamar(monkeypatch, _corpo(1))
    vetores, reg = EmbeddingsGemini(CHAVE).gerar([(None, "a")], "documento")
    assert vetores is not None and reg.tokens_entrada == 120 and reg.custo_usd is None
    assert "custo_origem" not in reg.extras


# ---------------------------------------------------------------- respostas incompletas: tudo ou nada
@pytest.mark.parametrize("texto, erro", [
    ("nao e json", "resposta_json_invalida"),
    ("[]", "resposta_inesperada: corpo não é objeto"),
    ("null", "resposta_inesperada: corpo não é objeto"),
    ('"texto"', "resposta_inesperada: corpo não é objeto"),
    ("12", "resposta_inesperada: corpo não é objeto"),
    ("true", "resposta_inesperada: corpo não é objeto"),
    (json.dumps({"embeddings": True}), "resposta_inesperada: sem embeddings"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, True]}), "resposta_inesperada: vetor 1 sem valores"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, [0.1]]}), "resposta_inesperada: vetor 1 sem valores"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {"values": 0.1}]}), "resposta_inesperada: vetor 1 sem valores"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {"values": True}]}), "resposta_inesperada: vetor 1 sem valores"),
    ('{"embeddings": [' + "9" * 4301 + "]}", "resposta_json_invalida"),
    (json.dumps({"usageMetadata": {}}), "resposta_inesperada: sem embeddings"),
    (json.dumps({"embeddings": "x"}), "resposta_inesperada: sem embeddings"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, 3]}), "resposta_inesperada: vetor 1 sem valores"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, None]}), "resposta_inesperada: vetor 1 sem valores"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {"values": {"0": 0.1}}]}),
     "resposta_inesperada: vetor 1 sem valores"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {"values": "0.1"}]}), "resposta_inesperada: vetor 1 sem valores"),
    (json.dumps({"embeddings": None}), "resposta_inesperada: sem embeddings"),
    (json.dumps({"embeddings": {}}), "resposta_inesperada: sem embeddings"),
    (_corpo(1), "resposta_inesperada: 1 vetores para 2 textos"),
    (_corpo(3), "resposta_inesperada: 3 vetores para 2 textos"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {}]}), "resposta_inesperada: vetor 1 sem valores"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, "x"]}), "resposta_inesperada: vetor 1 sem valores"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {"values": None}]}), "resposta_inesperada: vetor 1 sem valores"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {"values": _vetor(1, 767)}]}),
     "resposta_inesperada: vetor 1 com 767 dimensões (esperadas 768)"),
    (json.dumps({"embeddings": [{"values": _vetor(0, 3072)}, {"values": _vetor(1)}]}),
     "resposta_inesperada: vetor 0 com 3072 dimensões (esperadas 768)"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {"values": _vetor(1)[:-1] + ["0.5"]}]}),
     "resposta_inesperada: vetor 1 com valor não numérico"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {"values": _vetor(1)[:-1] + [True]}]}),
     "resposta_inesperada: vetor 1 com valor não numérico"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {"values": _vetor(1)[:-1] + [None]}]}),
     "resposta_inesperada: vetor 1 com valor não numérico"),
    ('{"embeddings": [{"values": [' + ", ".join(["0.1"] * 767) + ', NaN]}, {"values": [' + ", ".join(["0.1"] * 768)
     + "]}]}", "resposta_inesperada: vetor 0 com valor não finito"),
    ('{"embeddings": [{"values": [' + ", ".join(["0.1"] * 767) + ', 1e999]}, {"values": [' + ", ".join(["0.1"] * 768)
     + "]}]}", "resposta_inesperada: vetor 0 com valor não finito"),
    ('{"embeddings": [{"values": [' + ", ".join(["0.1"] * 767) + ', ' + "9" * 400 + ']}, {"values": ['
     + ", ".join(["0.1"] * 768) + "]}]}", "resposta_inesperada: vetor 0 com valor não finito"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {"values": _vetor(1)[:-1] + [[0.1]]}]}),
     "resposta_inesperada: vetor 1 com valor não numérico"),
    (json.dumps({"embeddings": [{"values": _vetor(0)}, {"values": _vetor(1)[:-1] + [{"v": 0.1}]}]}),
     "resposta_inesperada: vetor 1 com valor não numérico"),
])
def test_resposta_incompleta_nao_devolve_vetor_nenhum(monkeypatch, texto, erro):
    _chamar(monkeypatch, texto)
    vetores, reg = _ad().gerar([("A", "x"), (None, "y")], "documento")
    assert vetores is None and reg.erro == erro and reg.raw == texto.encode()
    assert reg.tokens_entrada is not None and reg.custo_usd is not None      # a chamada pode ter sido cobrada


def test_corpo_recusado_pelo_leitor_de_json_estima_os_tokens(monkeypatch):
    _chamar(monkeypatch, '{"embeddings": [' + "9" * 4301 + '], "usageMetadata": {"promptTokenCount": 120}}')
    vetores, reg = _ad().gerar([("A", "x"), (None, "yy")], "documento")
    esperado = max(1, (len("title: A | text: x") + len("title: none | text: yy")) // 4)
    assert vetores is None and reg.erro == "resposta_json_invalida"
    assert reg.tokens_entrada == esperado and reg.extras["tokens_estimados"] is True
    assert reg.custo_usd == pytest.approx(esperado * 0.20 / 1_000_000)


def test_inteiros_sao_aceitos_e_viram_float(monkeypatch):
    corpo = {"embeddings": [{"values": [0] * 767 + [1]}], "usageMetadata": {"promptTokenCount": 3}}
    _chamar(monkeypatch, json.dumps(corpo))
    vetores, reg = _ad().gerar([(None, "a")], "documento")
    assert reg.erro is None and vetores[0][-1] == 1.0 and all(type(x) is float for x in vetores[0])


@pytest.mark.parametrize("http_status, erro", [(400, "HTTP 400"), (500, "HTTP 500"), (None, "ConnectionError('x')")])
def test_erro_http(monkeypatch, http_status, erro):
    _chamar(monkeypatch, '{"error": {"code": 400}}' if http_status else None, erro=erro, http_status=http_status)
    vetores, reg = _ad().gerar([(None, "a")], "documento")
    assert vetores is None and reg.erro == erro and reg.http_status == http_status
    assert reg.custo_usd is None and reg.tokens_entrada is None


def test_cota_diaria_esgotada(monkeypatch):
    texto = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "details": [{
        "@type": "type.googleapis.com/google.rpc.QuotaFailure",
        "violations": [{"quotaId": "EmbedContentRequestsPerDayPerProjectPerModel-FreeTier"}]}]}})
    _chamar(monkeypatch, texto, erro="HTTP 429", http_status=429)
    monkeypatch.setattr(EG, "cota_diaria_esgotada", lambda t: (True, 3600))
    vetores, reg = _ad().gerar([(None, "a")], "documento")
    assert vetores is None and reg.extras["cota_diaria_esgotada"] is True and reg.extras["cota_renova_em_s"] == 3600


@pytest.mark.parametrize("diaria", [False, True])
def test_reaproveita_a_deteccao_de_cota_e_nao_repete(monkeypatch, diaria):
    v = _chamar(monkeypatch, _corpo(1))
    chamadas = []
    monkeypatch.setattr(EG, "cota_diaria_esgotada", lambda t: chamadas.append(t) or (diaria, 60 if diaria else None))
    _ad().gerar([(None, "a")], "documento")

    class R:
        text = "corpo"
    assert v["nao_repetir"](R()) is diaria and chamadas == ["corpo"]


# ---------------------------------------------------------------- simulado
def _esperado_simulado(tarefa, titulo, texto, d=768):
    h = hashlib.sha256(json.dumps([tarefa, titulo, texto], ensure_ascii=False).encode("utf-8")).digest()
    bruto = [hashlib.sha256(h + i.to_bytes(4, "big")).digest()[0] - 127.5 for i in range(d)]
    n = math.sqrt(sum(x * x for x in bruto))
    return [x / n for x in bruto]


@pytest.mark.parametrize("tarefa, titulo, texto", [("documento", "A", "x"), ("documento", None, "x"),
                                                    ("documento", "", "x"), ("consulta", None, "ação | ü"),
                                                    ("documento", "A|B", "C"), ("documento", "A", "B|C")])
def test_simulado_vetor_exato(tarefa, titulo, texto):
    v, _ = simulados.EmbeddingsSimulado().gerar([(titulo, texto)], tarefa)
    assert v[0] == _esperado_simulado(tarefa, titulo, texto)


@pytest.mark.parametrize("d", [0, -1, 1.5, "768", True, None])
def test_simulado_recusa_dimensao_invalida(d):
    with pytest.raises(ValueError) as e:
        simulados.EmbeddingsSimulado(dimensao=d)
    assert str(e.value) == f"dimensão inválida: {d!r} (use um inteiro positivo)"


def test_simulado_dimensao_um():
    v, _ = simulados.EmbeddingsSimulado(dimensao=1).gerar([(None, "a")], "documento")
    assert v[0] in ([1.0], [-1.0])


def test_simulado_sem_colisao_de_separadores():
    s = simulados.EmbeddingsSimulado()
    a = s.gerar([("A|B", "C"), ("A", "B|C"), (None, "x"), ("", "x")], "documento")[0]
    assert len({tuple(x) for x in a}) == 4


def test_simulado_deterministico_e_normalizado():
    s = simulados.EmbeddingsSimulado()
    assert (s.nome, s.modelo, s.dimensao) == ("simulado", "simulado", 768)
    v1, reg = s.gerar([("A", "x"), (None, "y")], "documento")
    v2, _ = s.gerar([("A", "x"), (None, "y")], "documento")
    assert v1 == v2 and len(v1) == 2 and all(len(x) == 768 for x in v1) and v1[0] != v1[1]
    assert all(math.isclose(math.sqrt(sum(a * a for a in x)), 1.0, rel_tol=1e-9) for x in v1)
    vc, _ = s.gerar([(None, "x")], "consulta")
    assert vc[0] != v1[0]
    assert (reg.provedor, reg.operacao, reg.http_status, reg.custo_usd, reg.erro, reg.raw_ext) == (
        "simulado", "embeddings", 200, 0.0, None, "json")
    assert reg.parametros == {"modelo": "simulado", "dimensao": 768, "tarefa": "documento", "quantidade": 2}
    assert s.gerar([], "documento") == ([], None)
    assert simulados.EmbeddingsSimulado(dimensao=4).gerar([(None, "a")], "documento")[0][0].__len__() == 4
