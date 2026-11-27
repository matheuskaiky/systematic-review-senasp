"""Classificador pela API Messages da Anthropic (Claude Haiku 5.5). Nenhum teste abre conexao: `chamar` e substituido."""
import copy
import json

import pytest

from adaptadores import classificador_anthropic
from adaptadores.classificador_anthropic import ClassificadorAnthropic, ESFORCOS, esquema_estrito
from composicao import Fabrica
from config import settings as S, vocabulario as V
from dominio.esquemas import esquema_classificacao
from dominio.modelos import EntradaClassificacao, Instrucoes

CHAVE = "CHAVE-ANTHROPIC-FALSA-123456"
ESQUEMA = esquema_classificacao(tuple(V.TECNOLOGIAS), tuple(V.STATUS), V.CONFIANCA)
PRECOS = {"entrada": 0.10, "saida": 0.50, "cache_leitura": 0.01, "cache_escrita": 0.125}
PRECOS_LONGO = {"entrada": 0.50, "saida": 2.50, "cache_leitura": 0.05, "cache_escrita": 0.625}
JSON_OK = json.dumps({"relevante": True, "achados": [{
    "tecnologia": list(V.TECNOLOGIAS)[0], "status": list(V.STATUS)[0], "fornecedor": "", "menciona_lgpd": False,
    "evidencia": "trecho literal", "confianca": V.CONFIANCA[0], "nome_solucao": ""}]})


def _anthropic(**kw):
    kw.setdefault("modelo", "claude-haiku-5-5")
    kw.setdefault("precos_por_m", dict(PRECOS))
    kw.setdefault("precos_por_m_prompt_longo", dict(PRECOS_LONGO))
    return ClassificadorAnthropic(CHAVE, **kw)


def _instr():
    return Instrucoes("v-teste", "SISTEMA", "USUARIO", ESQUEMA)


def _entrada():
    return EntradaClassificacao("PI", "https://exemplo.gov.br/pi/1", "Titulo", "texto enviado", "pagina", False)


def _resposta(conteudo=None, stop_reason="end_turn", uso=None, **extra):
    d = {"id": "msg_01ABC", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
         "content": conteudo if conteudo is not None else [{"type": "text", "text": JSON_OK}],
         "stop_reason": stop_reason,
         "usage": uso if uso is not None else {"input_tokens": 1000, "output_tokens": 200,
                                               "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}
    d.update(extra)
    return json.dumps(d)


class _Resp:
    def __init__(self, texto):
        self.text, self.content = texto, texto.encode()


def _chamar(monkeypatch, texto=None, erro=None, http_status=200):
    visto = {}

    def falso(metodo, url, **kw):
        visto.update(metodo=metodo, url=url, **kw)
        return {"resp": _Resp(texto) if texto is not None else None, "http_status": http_status, "latencia_ms": 800,
                "tentativas": 1, "erro": erro, "latencia_total_ms": 800, "historico": [], "corpo_erro": None}

    monkeypatch.setattr(classificador_anthropic, "chamar", falso)
    return visto


# ====================== esquema_estrito ======================

@pytest.mark.parametrize("entrada, esperado", [
    ({"type": "string"}, {"type": "string"}),
    ({"type": "object", "properties": {}}, {"type": "object", "properties": {}, "additionalProperties": False}),
    ({"type": "object", "properties": {"a": {"type": "string"}}, "additionalProperties": True},
     {"type": "object", "properties": {"a": {"type": "string"}}, "additionalProperties": False}),
    ({"type": "object", "properties": {"l": {"type": "array", "items": {"type": "object", "properties": {"x": {"type": "integer"}}}}}},
     {"type": "object", "properties": {"l": {"type": "array", "items": {"type": "object", "properties": {"x": {"type": "integer"}},
                                                                      "additionalProperties": False}}},
      "additionalProperties": False}),
    ({"type": "array", "items": {"type": "string", "enum": ["a", "b"]}}, {"type": "array", "items": {"type": "string", "enum": ["a", "b"]}}),
    ({"type": "object", "properties": {"o": {"type": "object", "properties": {"p": {"type": "boolean", "description": "d"}}}},
      "required": ["o"]},
     {"type": "object", "properties": {"o": {"type": "object", "properties": {"p": {"type": "boolean", "description": "d"}},
                                            "additionalProperties": False}},
      "required": ["o"], "additionalProperties": False}),
])
def test_esquema_estrito_tabela(entrada, esperado):
    original = copy.deepcopy(entrada)
    assert esquema_estrito(entrada) == esperado
    assert entrada == original                                  # nunca altera o esquema recebido


def test_esquema_estrito_no_esquema_da_classificacao():
    e = esquema_estrito(ESQUEMA)
    assert e["additionalProperties"] is False
    assert e["properties"]["achados"]["items"]["additionalProperties"] is False
    assert e["properties"]["achados"]["items"]["properties"]["tecnologia"]["enum"] == list(V.TECNOLOGIAS)
    enum = e["properties"]["achados"]["items"]["properties"]["tecnologia"]["enum"]
    assert enum is not ESQUEMA["properties"]["achados"]["items"]["properties"]["tecnologia"]["enum"]   # copia profunda
    enum.append("mutacao")
    assert "mutacao" not in ESQUEMA["properties"]["achados"]["items"]["properties"]["tecnologia"]["enum"]
    for caminho in (("properties",), ("properties", "achados"), ("properties", "achados", "items"),
                    ("properties", "achados", "items", "properties", "tecnologia")):
        novo, velho = e, ESQUEMA
        for k in caminho:
            novo, velho = novo[k], velho[k]
        assert novo is not velho                                  # nenhum dict aninhado compartilhado
        novo["__mutacao"] = 1
        assert "__mutacao" not in velho


# ====================== construtor ======================

def test_esforcos_aceitos():
    assert ESFORCOS == ("low", "medium", "high", "xhigh", "max")
    for e in ESFORCOS:
        assert _anthropic(esforco=e).nome == "anthropic:claude-haiku-5-5"


@pytest.mark.parametrize("valor", ["", "LOW", "minimo", None, 1])
def test_esforco_invalido_recusa(valor):
    with pytest.raises(ValueError) as e:
        _anthropic(esforco=valor)
    assert str(e.value) == f"esforco deve ser um de {ESFORCOS}, nao {valor!r}"


# ====================== pedido ======================

def test_pedido_exato(monkeypatch):
    visto = _chamar(monkeypatch, _resposta())
    _anthropic().classificar(_entrada(), _instr())
    assert visto["metodo"] == "POST" and visto["url"] == "https://api.anthropic.com/v1/messages"
    assert visto["headers"] == {"x-api-key": CHAVE, "anthropic-version": "2026-10-21", "content-type": "application/json"}
    assert visto["json_body"] == {
        "model": "claude-haiku-5-5", "max_tokens": 4096, "system": "SISTEMA",
        "messages": [{"role": "user", "content": "USUARIO"}],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": esquema_estrito(ESQUEMA)}},
    }
    assert visto["timeout"] == 120


def test_pedido_nunca_envia_amostragem_nem_thinking(monkeypatch):
    visto = _chamar(monkeypatch, _resposta())
    _anthropic(esforco="high", max_tokens_saida=999).classificar(_entrada(), _instr())
    corpo = visto["json_body"]
    for campo in ("temperature", "top_p", "top_k", "thinking", "stop_sequences"):
        assert campo not in corpo
    assert corpo["max_tokens"] == 999 and corpo["output_config"]["effort"] == "high"


def test_parametros_registrados_exatos(monkeypatch):
    _chamar(monkeypatch, _resposta())
    reg = _anthropic().classificar(_entrada(), _instr()).chamada
    import hashlib
    assert reg.provedor == "anthropic:claude-haiku-5-5" and reg.operacao == "classificar"
    assert reg.parametros == {
        "modelo": "claude-haiku-5-5", "max_tokens_saida": 4096, "esforco": "low", "versao_api": "2026-10-21",
        "prompt_versao": "v-teste", "uf": "PI", "url": "https://exemplo.gov.br/pi/1", "n_chars": len("texto enviado"),
        "entrada_sha256": hashlib.sha256(b"USUARIO").hexdigest(), "sistema_sha256": hashlib.sha256(b"SISTEMA").hexdigest()}


def test_a_chave_nunca_vai_para_o_registro(monkeypatch):
    _chamar(monkeypatch, _resposta())
    reg = _anthropic().classificar(_entrada(), _instr()).chamada
    tudo = json.dumps(reg.parametros) + json.dumps(reg.extras, default=str) + (reg.raw or b"").decode()
    assert CHAVE not in tudo


@pytest.mark.parametrize("http_status, erro", [(200, None), (401, "HTTP 401: x")])
def test_chave_ecoada_no_corpo_e_mascarada_no_bruto(monkeypatch, http_status, erro):
    corpo = _resposta(conteudo=[{"type": "text", "text": JSON_OK}], eco=f"chave {CHAVE} fim")
    _chamar(monkeypatch, corpo, erro=erro, http_status=http_status)
    reg = _anthropic().classificar(_entrada(), _instr()).chamada
    assert CHAVE.encode() not in reg.raw
    assert reg.raw == corpo.encode().replace(CHAVE.encode(), b"***")


# ====================== resposta com sucesso ======================

def test_sucesso_le_so_os_blocos_de_texto(monkeypatch):
    conteudo = [{"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "redacted_thinking", "data": "cifrado"},
                {"type": "text", "text": JSON_OK[:20]}, {"type": "text", "text": JSON_OK[20:]}]
    _chamar(monkeypatch, _resposta(conteudo))
    res = _anthropic().classificar(_entrada(), _instr())
    assert res.chamada.erro is None and res.texto_resposta == JSON_OK
    assert res.relevante is True and res.json_valido is True and len(res.achados) == 1
    reg = res.chamada
    assert reg.id_externo == "msg_01ABC" and reg.raw == _resposta(conteudo).encode()
    assert reg.extras["modelo_versao"] == "claude-haiku-5-5" and reg.extras["stop_reason"] == "end_turn"
    assert reg.extras["custo_origem"] == "calculado_por_tokens"


# tabela de custo: (entrada, saida, cache_leitura, cache_escrita) -> (tokens_entrada, tokens_saida, faixa)
@pytest.mark.parametrize("uso, t_in, t_out, faixa", [
    ((1000, 200, 0, 0), 1000, 200, "curta"),
    ((1000, 200, 3000, 500), 4500, 200, "curta"),
    ((100_000, 10, 0, 0), 100_000, 10, "curta"),                  # exatamente 100.000: ainda a faixa curta ("over")
    ((100_001, 10, 0, 0), 100_001, 10, "longa"),
    ((40_000, 10, 60_000, 1), 100_001, 10, "longa"),              # cache conta no tamanho do prompt
])
def test_custo_por_faixa(monkeypatch, uso, t_in, t_out, faixa):
    e, s, cl, ce = uso
    _chamar(monkeypatch, _resposta(uso={"input_tokens": e, "output_tokens": s,
                                       "cache_read_input_tokens": cl, "cache_creation_input_tokens": ce}))
    reg = _anthropic().classificar(_entrada(), _instr()).chamada
    p = PRECOS if faixa == "curta" else PRECOS_LONGO
    assert (reg.tokens_entrada, reg.tokens_saida) == (t_in, t_out)
    assert reg.custo_usd == pytest.approx((e * p["entrada"] + s * p["saida"] + cl * p["cache_leitura"]
                                           + ce * p["cache_escrita"]) / 1_000_000)
    assert reg.extras["tokens_cache_leitura"] == cl and reg.extras["tokens_cache_escrita"] == ce
    assert reg.extras["faixa_preco"] == faixa


@pytest.mark.parametrize("ausente", ["entrada", "saida", "cache_leitura", "cache_escrita"])
def test_preco_ausente_deixa_custo_nulo(monkeypatch, ausente):
    _chamar(monkeypatch, _resposta())
    precos = dict(PRECOS, **{ausente: None})
    reg = _anthropic(precos_por_m=precos).classificar(_entrada(), _instr()).chamada
    assert reg.custo_usd is None and "custo_origem" not in reg.extras
    assert (reg.tokens_entrada, reg.tokens_saida) == (1000, 200)


@pytest.mark.parametrize("campo", ["entrada", "saida", "cache_leitura", "cache_escrita"])
@pytest.mark.parametrize("valor", [True, False, -0.1, float("nan"), float("inf"), "0.10", [0.1]])
def test_preco_invalido_deixa_custo_nulo(monkeypatch, campo, valor):
    _chamar(monkeypatch, _resposta())
    reg = _anthropic(precos_por_m=dict(PRECOS, **{campo: valor})).classificar(_entrada(), _instr()).chamada
    assert reg.custo_usd is None and "custo_origem" not in reg.extras


@pytest.mark.parametrize("valor", [0, 0.0, 1, 2.5])
def test_preco_zero_inteiro_ou_real_vale(monkeypatch, valor):
    _chamar(monkeypatch, _resposta())
    reg = _anthropic(precos_por_m=dict(PRECOS, saida=valor)).classificar(_entrada(), _instr()).chamada
    assert reg.custo_usd == pytest.approx((1000 * 0.10 + 200 * valor) / 1_000_000)


@pytest.mark.parametrize("tabela", [None, {}, [], "x", {"entrada": 0.1}])
def test_tabela_de_precos_invalida_deixa_custo_nulo(monkeypatch, tabela):
    _chamar(monkeypatch, _resposta())
    reg = _anthropic(precos_por_m=tabela).classificar(_entrada(), _instr()).chamada
    assert reg.custo_usd is None and reg.tokens_entrada == 1000


def test_tabela_de_precos_ausente_deixa_custo_nulo(monkeypatch):
    _chamar(monkeypatch, _resposta(uso={"input_tokens": 200_000, "output_tokens": 1,
                                       "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}))
    reg = _anthropic(precos_por_m_prompt_longo=None).classificar(_entrada(), _instr()).chamada
    assert reg.custo_usd is None and reg.tokens_entrada == 200_000


# uso malformado: (campo, valor) -> efeito
@pytest.mark.parametrize("campo, valor", [
    ("input_tokens", None), ("input_tokens", "1000"), ("input_tokens", -1), ("input_tokens", True), ("input_tokens", 1.5),
    ("output_tokens", None), ("output_tokens", "200"), ("output_tokens", -5), ("output_tokens", False),
])
def test_uso_principal_invalido_deixa_tokens_e_custo_nulos(monkeypatch, campo, valor):
    uso = {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    uso[campo] = valor
    _chamar(monkeypatch, _resposta(uso=uso))
    reg = _anthropic().classificar(_entrada(), _instr()).chamada
    alvo = reg.tokens_entrada if campo == "input_tokens" else reg.tokens_saida
    assert alvo is None and reg.custo_usd is None
    assert reg.erro is None                                      # a classificacao continua valida


@pytest.mark.parametrize("valor", [None, "3000", -1, True, 2.5, "ausente"])
def test_cache_invalido_ou_ausente_conta_zero(monkeypatch, valor):
    uso = {"input_tokens": 1000, "output_tokens": 200, "cache_creation_input_tokens": 0}
    if valor != "ausente":
        uso["cache_read_input_tokens"] = valor
    _chamar(monkeypatch, _resposta(uso=uso))
    reg = _anthropic().classificar(_entrada(), _instr()).chamada
    assert reg.tokens_entrada == 1000 and reg.extras["tokens_cache_leitura"] == 0
    assert reg.custo_usd == pytest.approx((1000 * 0.10 + 200 * 0.50) / 1_000_000)


@pytest.mark.parametrize("uso", ["ausente", None, [], "x", 5])
def test_uso_ausente_ou_de_outro_tipo(monkeypatch, uso):
    d = json.loads(_resposta())
    if uso == "ausente":
        del d["usage"]
    else:
        d["usage"] = uso
    _chamar(monkeypatch, json.dumps(d))
    reg = _anthropic().classificar(_entrada(), _instr()).chamada
    assert (reg.tokens_entrada, reg.tokens_saida, reg.custo_usd) == (None, None, None)
    assert reg.erro is None


def test_reaproveita_int_nao_negativo_de_infra(monkeypatch):
    monkeypatch.setattr(classificador_anthropic, "int_nao_negativo", lambda v: 7)
    _chamar(monkeypatch, _resposta())
    reg = _anthropic().classificar(_entrada(), _instr()).chamada
    assert (reg.tokens_entrada, reg.tokens_saida) == (21, 7)       # 7 + 7 + 7 de entrada (com os dois caches)


# ====================== respostas incompletas: falha registrada, nunca classificacao parcial ======================

@pytest.mark.parametrize("stop, detalhes, erro", [
    ("max_tokens", None, "resposta_truncada: max_tokens"),
    ("refusal", {"type": "refusal", "category": "cyber", "explanation": "x"}, "recusa: cyber"),
    ("refusal", {"type": "refusal", "category": None, "explanation": None}, "recusa: sem_categoria"),
    ("refusal", None, "recusa: sem_categoria"),
    ("refusal", "texto", "recusa: sem_categoria"),
    ("refusal", {"type": "refusal", "category": "", "explanation": None}, "recusa: sem_categoria"),
    ("refusal", {"type": "refusal", "category": 5, "explanation": None}, "recusa: sem_categoria"),
    ("tool_use", None, "fim_inesperado: tool_use"),
    ("pause_turn", None, "fim_inesperado: pause_turn"),
    ("stop_sequence", None, "fim_inesperado: stop_sequence"),
    (None, None, "fim_inesperado: sem_motivo"),
    ("", None, "fim_inesperado: sem_motivo"),
    (7, None, "fim_inesperado: sem_motivo"),
])
def test_fim_diferente_de_end_turn_e_falha(monkeypatch, stop, detalhes, erro):
    extra = {} if detalhes is None else {"stop_details": detalhes}
    _chamar(monkeypatch, _resposta(stop_reason=stop, **extra))
    res = _anthropic().classificar(_entrada(), _instr())
    assert res.chamada.erro == erro
    assert (res.relevante, res.achados, res.json_valido) == (False, [], False)
    assert res.chamada.tokens_entrada == 1000 and res.chamada.custo_usd is not None   # tokens e custo ficam gravados
    if isinstance(stop, str) and stop:
        assert res.chamada.extras["stop_reason"] == stop
    else:
        assert "stop_reason" not in res.chamada.extras
    if stop == "refusal":
        assert res.chamada.extras["categoria_recusa"] == erro.removeprefix("recusa: ")
    else:
        assert "categoria_recusa" not in res.chamada.extras


def test_sem_stop_reason_na_resposta(monkeypatch):
    d = json.loads(_resposta())
    del d["stop_reason"]
    _chamar(monkeypatch, json.dumps(d))
    assert _anthropic().classificar(_entrada(), _instr()).chamada.erro == "fim_inesperado: sem_motivo"


@pytest.mark.parametrize("conteudo", [
    [], [{"type": "thinking", "thinking": "", "signature": "s"}], [{"type": "text", "text": ""}],
    [{"type": "text", "text": "   \n"}],
])
def test_end_turn_sem_texto_e_falha(monkeypatch, conteudo):
    _chamar(monkeypatch, _resposta(conteudo))
    res = _anthropic().classificar(_entrada(), _instr())
    assert res.chamada.erro == "sem_conteudo: end_turn" and res.achados == [] and res.json_valido is False


def test_corpo_que_nao_e_json(monkeypatch):
    _chamar(monkeypatch, "nao e json")
    res = _anthropic().classificar(_entrada(), _instr())
    try:
        json.loads("nao e json")
    except ValueError as e:
        esperado = f"resposta_inesperada: {e!r}"
    assert res.chamada.erro == esperado
    assert res.chamada.raw == b"nao e json" and res.achados == []


@pytest.mark.parametrize("texto", ["[]", "null", "\"texto\"", "5"])
def test_corpo_json_que_nao_e_objeto(monkeypatch, texto):
    _chamar(monkeypatch, texto)
    res = _anthropic().classificar(_entrada(), _instr())
    assert res.chamada.erro == "resposta_inesperada: corpo_nao_e_objeto"
    assert res.chamada.raw == texto.encode() and res.achados == [] and res.chamada.tokens_entrada is None


@pytest.mark.parametrize("conteudo, erro", [
    ("ausente", "resposta_inesperada: conteudo_nao_e_lista"),
    (None, "resposta_inesperada: conteudo_nao_e_lista"),
    ("texto", "resposta_inesperada: conteudo_nao_e_lista"),
    ({"type": "text"}, "resposta_inesperada: conteudo_nao_e_lista"),
    ([None], "resposta_inesperada: bloco_nao_e_objeto"),
    (["texto"], "resposta_inesperada: bloco_nao_e_objeto"),
    ([{"type": "text", "text": 5}], "resposta_inesperada: texto_nao_e_string"),
    ([{"type": "text"}], "resposta_inesperada: texto_nao_e_string"),
    ([{"type": "text", "text": "ok"}, None], "resposta_inesperada: bloco_nao_e_objeto"),
])
def test_conteudo_de_outro_tipo_e_resposta_inesperada(monkeypatch, conteudo, erro):
    d = json.loads(_resposta())
    if conteudo == "ausente":
        del d["content"]
    else:
        d["content"] = conteudo
    _chamar(monkeypatch, json.dumps(d))
    res = _anthropic().classificar(_entrada(), _instr())
    assert res.chamada.erro == erro and res.achados == [] and res.json_valido is False
    assert res.chamada.tokens_entrada == 1000 and res.chamada.custo_usd is not None


def test_erro_http_fica_registrado_sem_leitura(monkeypatch):
    corpo = json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message": "x"}})
    _chamar(monkeypatch, corpo, erro="HTTP 400: " + corpo[:50], http_status=400)
    res = _anthropic().classificar(_entrada(), _instr())
    assert res.chamada.erro == "HTTP 400: " + corpo[:50] and res.chamada.http_status == 400
    assert res.chamada.raw == corpo.encode() and res.achados == [] and res.chamada.custo_usd is None


def test_falha_de_rede_fica_registrada(monkeypatch):
    _chamar(monkeypatch, None, erro="ConnectionError('x')", http_status=None)
    res = _anthropic().classificar(_entrada(), _instr())
    assert res.chamada.erro == "ConnectionError('x')" and res.chamada.raw is None and res.achados == []


# ====================== configuracao e composicao ======================

def test_configuracao_anthropic():
    assert S.SEGREDOS["anthropic"] == "ANTHROPIC_API_KEY"
    assert S.MODELOS_AUTORIZADOS == {"anthropic": ("claude-haiku-5-5",)}
    assert S.OPCOES["anthropic"] == {
        "modelo": "claude-haiku-5-5", "max_tokens_saida": 4096, "esforco": "low",
        "precos_por_m": PRECOS, "precos_por_m_prompt_longo": PRECOS_LONGO, "limite_prompt_longo": 100_000}
    assert S.PROVEDORES["classificador"] == "gemini"                 # o padrao nao muda


def test_trocar_so_a_configuracao_monta_o_classificador_anthropic(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", CHAVE)
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    c = Fabrica().classificador
    assert isinstance(c, ClassificadorAnthropic) and c.nome == "anthropic:claude-haiku-5-5"


def test_a_troca_exige_a_chave_anthropic(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    with pytest.raises(SystemExit) as e:
        Fabrica().classificador
    assert str(e.value) == "Set ANTHROPIC_API_KEY in .env to use 'anthropic'"


# o modelo e conferido nos tres caminhos que montam adaptadores LLM, antes de qualquer outra conferencia
@pytest.mark.parametrize("porta", ["classificador", "triador", "preenchedor_matriz", "leitor_pdf"])
@pytest.mark.parametrize("modelo", ["claude-sonnet-5-5", "claude-haiku-4-5", "CLAUDE-HAIKU-5-5", " claude-haiku-5-5", ""])
def test_modelo_nao_autorizado_encerra(monkeypatch, porta, modelo):
    monkeypatch.setenv("ANTHROPIC_API_KEY", CHAVE)
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    monkeypatch.setitem(S.OPCOES["anthropic"], "modelo", modelo)
    with pytest.raises(SystemExit) as e:
        getattr(Fabrica(), porta)
    assert str(e.value) == f"Modelo '{modelo}' não autorizado para 'anthropic'. Autorizados: claude-haiku-5-5."


@pytest.mark.parametrize("porta", ["classificador", "triador", "preenchedor_matriz", "leitor_pdf"])
@pytest.mark.parametrize("ausente", ["sem_chave", None])
def test_modelo_ausente_encerra(monkeypatch, porta, ausente):
    monkeypatch.setenv("ANTHROPIC_API_KEY", CHAVE)
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    if ausente == "sem_chave":
        monkeypatch.delitem(S.OPCOES["anthropic"], "modelo")
    else:
        monkeypatch.setitem(S.OPCOES["anthropic"], "modelo", None)
    with pytest.raises(SystemExit) as e:
        getattr(Fabrica(), porta)
    assert str(e.value) == "Modelo 'None' não autorizado para 'anthropic'. Autorizados: claude-haiku-5-5."


@pytest.mark.parametrize("porta", ["classificador", "triador", "preenchedor_matriz", "leitor_pdf"])
def test_modelo_nao_autorizado_encerra_antes_da_chave(monkeypatch, porta):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    monkeypatch.setitem(S.OPCOES["anthropic"], "modelo", "claude-opus-5-5")
    with pytest.raises(SystemExit) as e:
        getattr(Fabrica(), porta)
    assert "não autorizado" in str(e.value)


def test_provedor_sem_lista_de_modelos_nao_e_conferido(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", CHAVE)
    monkeypatch.setitem(S.OPCOES["gemini"], "modelo", "qualquer-modelo")
    assert Fabrica().classificador.nome == "gemini:qualquer-modelo"


@pytest.mark.parametrize("porta", ["triador", "preenchedor_matriz", "leitor_pdf"])
def test_portas_sem_adaptador_anthropic_ainda_encerram(monkeypatch, porta):
    monkeypatch.setenv("ANTHROPIC_API_KEY", CHAVE)
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    with pytest.raises(SystemExit) as e:
        getattr(Fabrica(), porta)
    assert str(e.value) == f"Adapter 'anthropic' is not registered for port '{porta}'"


# ====================== infra.util.int_nao_negativo (regra unica de contagem de tokens) ======================

@pytest.mark.parametrize("valor, esperado", [
    (0, 0), (5, 5), (2 ** 63, 2 ** 63), (-1, None), (True, None), (False, None), (1.0, None), ("3", None),
    (None, None), ([], None), ({}, None),
])
def test_int_nao_negativo_tabela(valor, esperado):
    from infra.util import int_nao_negativo
    assert int_nao_negativo(valor) == esperado


def test_simulado_nao_confere_o_modelo(monkeypatch):
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    monkeypatch.setitem(S.OPCOES["anthropic"], "modelo", "claude-opus-5-5")
    for porta in ("classificador", "triador", "preenchedor_matriz", "leitor_pdf"):
        assert getattr(Fabrica(simulado=True), porta) is not None


# ====================== retrabalho R1: nenhum valor lido da resposta carrega a chave; teto do preco ======================

def test_chave_em_todos_os_campos_da_resposta_nunca_chega_ao_registro(monkeypatch):
    texto = json.dumps({"relevante": True, "achados": [{
        "tecnologia": list(V.TECNOLOGIAS)[0], "status": list(V.STATUS)[0], "fornecedor": CHAVE, "menciona_lgpd": False,
        "evidencia": f"trecho {CHAVE}", "confianca": V.CONFIANCA[0], "nome_solucao": CHAVE}]})
    corpo = json.dumps({"id": CHAVE, "type": "message", "model": f"m-{CHAVE}",
                        "content": [{"type": "text", "text": texto}], "stop_reason": "end_turn",
                        "usage": {"input_tokens": 10, "output_tokens": 5}})
    _chamar(monkeypatch, corpo)
    res = _anthropic().classificar(_entrada(), _instr())
    reg = res.chamada
    tudo = (json.dumps(reg.parametros) + json.dumps(reg.extras, default=str) + str(reg.id_externo) + str(reg.erro)
            + (reg.raw or b"").decode() + res.texto_resposta + repr(res.achados))
    assert CHAVE not in tudo
    assert reg.id_externo == "***" and reg.extras["modelo_versao"] == "m-***"
    assert len(res.achados) == 1 and res.achados[0].evidencia == "trecho ***"


@pytest.mark.parametrize("stop, detalhes, erro", [
    (CHAVE, None, "fim_inesperado: ***"),
    ("refusal", {"type": "refusal", "category": CHAVE}, "recusa: ***"),
])
def test_chave_no_motivo_de_fim_e_na_categoria_e_mascarada(monkeypatch, stop, detalhes, erro):
    extra = {} if detalhes is None else {"stop_details": detalhes}
    _chamar(monkeypatch, _resposta(stop_reason=stop, **extra))
    reg = _anthropic().classificar(_entrada(), _instr()).chamada
    assert reg.erro == erro and CHAVE not in json.dumps(reg.extras, default=str)


@pytest.mark.parametrize("valor, vale", [
    (10 ** 6, True), (1_000_000.0, True), (10 ** 6 + 1, False), (1_000_000.5, False), (10 ** 1000, False), (10 ** 5000, False),
], ids=["teto_int", "teto_float", "teto_mais_1", "teto_mais_meio", "10e1000", "10e5000"])
def test_preco_tem_teto_de_um_milhao(monkeypatch, valor, vale):
    _chamar(monkeypatch, _resposta())
    reg = _anthropic(precos_por_m=dict(PRECOS, saida=valor)).classificar(_entrada(), _instr()).chamada
    if vale:
        assert reg.custo_usd == pytest.approx((1000 * 0.10 + 200 * valor) / 1_000_000)
    else:
        assert reg.custo_usd is None and "custo_origem" not in reg.extras
