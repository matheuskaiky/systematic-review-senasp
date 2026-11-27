"""Triagem de escopo pela API Messages da Anthropic (Claude Haiku 5.5). Nenhum teste abre conexao: `chamar` e substituido."""
import hashlib
import json

import pytest

from adaptadores import REGISTROS, classificador_anthropic
from adaptadores.classificador_anthropic import ClassificadorAnthropic, esquema_estrito
from adaptadores.triador_anthropic import TriadorEscopoAnthropic
from composicao import Fabrica
from config import settings as S, triagem_escopo as TE
from config.triagem_escopo import CONFIG
from dominio.modelos import Instrucoes, RegistroChamada
from dominio.triagem_escopo import chave_item, montar_esquema, montar_mensagem_usuario

CHAVE = "CHAVE-ANTHROPIC-FALSA-123456"
PRECOS = {"entrada": 0.10, "saida": 0.50, "cache_leitura": 0.01, "cache_escrita": 0.125}
ITENS = [{"item_id": 1, "fonte": "artigo", "uf": "", "provedor": "serpapi_scholar", "titulo": "Reconhecimento facial na polícia",
          "resumo": "Estudo no Brasil.", "autores_publicacao": "A - B, 2023", "ano": 2023, "termos": ["reconhecimento facial"]},
         {"item_id": 7, "fonte": "web", "uf": "PI", "provedor": "perplexity_search", "titulo": "Câmeras",
          "resumo": "Piauí.", "autores_publicacao": "", "ano": None, "termos": ["videomonitoramento"]}]
TEXTO = '{"itens": []}'


def _triador(**kw):
    kw.setdefault("modelo", "claude-haiku-5-5")
    kw.setdefault("precos_por_m", dict(PRECOS))
    return TriadorEscopoAnthropic(CHAVE, **kw)


def _instr():
    return Instrucoes("t1", CONFIG.sistema_artigo, montar_mensagem_usuario(ITENS, CONFIG),
                      montar_esquema(CONFIG, [chave_item(i) for i in ITENS]))


def _resposta(conteudo=None, stop_reason="end_turn", uso=None, **extra):
    d = {"id": "msg_01T", "type": "message", "model": "claude-haiku-5-5",
         "content": conteudo if conteudo is not None else [{"type": "text", "text": TEXTO}],
         "stop_reason": stop_reason,
         "usage": uso if uso is not None else {"input_tokens": 3000, "output_tokens": 900,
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
        return {"resp": _Resp(texto) if texto is not None else None, "http_status": http_status, "latencia_ms": 900,
                "tentativas": 1, "erro": erro, "latencia_total_ms": 900, "historico": [], "corpo_erro": None}

    monkeypatch.setattr(classificador_anthropic, "chamar", falso)       # o triador usa a chamada do classificador
    return visto


def test_e_um_classificador_anthropic_com_padrao_de_8192_tokens():
    assert issubclass(TriadorEscopoAnthropic, ClassificadorAnthropic)
    assert REGISTROS["triador"]["anthropic"] is TriadorEscopoAnthropic
    assert _triador()._max == 8192 and _triador(max_tokens_saida=4000)._max == 4000
    assert _triador().nome == "anthropic:claude-haiku-5-5"


def test_pedido_exato(monkeypatch):
    visto = _chamar(monkeypatch, _resposta())
    _triador().triar(ITENS, _instr())
    assert visto["metodo"] == "POST" and visto["timeout"] == 120
    assert visto["url"] == "https://api.anthropic.com/v1/messages"
    assert visto["headers"] == {"x-api-key": CHAVE, "anthropic-version": "2026-10-21", "content-type": "application/json"}
    assert visto["json_body"] == {
        "model": "claude-haiku-5-5", "max_tokens": 8192, "system": CONFIG.sistema_artigo,
        "messages": [{"role": "user", "content": _instr().usuario}],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": esquema_estrito(_instr().esquema)}}}


def test_registro_exato(monkeypatch):
    _chamar(monkeypatch, _resposta())
    res = _triador().triar(ITENS, _instr())
    reg = res.chamada
    assert reg.provedor == "anthropic:claude-haiku-5-5" and reg.operacao == "triar_escopo"
    assert reg.parametros == {
        "modelo": "claude-haiku-5-5", "max_tokens_saida": 8192, "esforco": "low", "versao_api": "2026-10-21",
        "prompt_versao": "t1", "n_itens": 2, "itens": ["1", "7-PI"],
        "entrada_sha256": hashlib.sha256(_instr().usuario.encode()).hexdigest(),
        "sistema_sha256": hashlib.sha256(CONFIG.sistema_artigo.encode()).hexdigest()}
    assert list(reg.parametros) == ["modelo", "max_tokens_saida", "esforco", "versao_api", "prompt_versao",
                                    "n_itens", "itens", "entrada_sha256", "sistema_sha256"]
    assert (reg.tokens_entrada, reg.tokens_saida) == (3000, 900)
    assert reg.custo_usd == pytest.approx((3000 * 0.10 + 900 * 0.50) / 1_000_000)


@pytest.mark.parametrize("texto", [TEXTO, "texto que nao e json", '{"itens": [{"id": "99"}]}'])
def test_devolve_o_texto_sem_interpretar(monkeypatch, texto):
    _chamar(monkeypatch, _resposta([{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": texto}]))
    res = _triador().triar(ITENS, _instr())
    assert res.texto_resposta == texto and res.chamada.erro is None       # a conferencia e do dominio (validar_resposta)


@pytest.mark.parametrize("stop, erro", [
    ("max_tokens", "resposta_truncada: max_tokens"), ("refusal", "recusa: sem_categoria"),
    ("pause_turn", "fim_inesperado: pause_turn"), (None, "fim_inesperado: sem_motivo"),
])
def test_resposta_incompleta_e_falha_sem_texto(monkeypatch, stop, erro):
    _chamar(monkeypatch, _resposta(stop_reason=stop))
    res = _triador().triar(ITENS, _instr())
    assert res.chamada.erro == erro and res.texto_resposta == ""
    assert res.chamada.tokens_entrada == 3000                              # tokens e custo continuam gravados


@pytest.mark.parametrize("corpo, erro", [
    ("[]", "resposta_inesperada: corpo_nao_e_objeto"),
    (json.dumps({"stop_reason": "end_turn", "content": "x"}), "resposta_inesperada: conteudo_nao_e_lista"),
    (json.dumps({"stop_reason": "end_turn", "content": []}), "sem_conteudo: end_turn"),
])
def test_corpo_malformado(monkeypatch, corpo, erro):
    _chamar(monkeypatch, corpo)
    res = _triador().triar(ITENS, _instr())
    assert res.chamada.erro == erro and res.texto_resposta == ""


def test_erro_http_e_chave_mascarada(monkeypatch):
    corpo = json.dumps({"type": "error", "error": {"message": f"chave {CHAVE}"}})
    _chamar(monkeypatch, corpo, erro="HTTP 401: x", http_status=401)
    res = _triador().triar(ITENS, _instr())
    assert res.chamada.erro == "HTTP 401: x" and res.texto_resposta == "" and CHAVE.encode() not in res.chamada.raw


def test_reaproveita_a_leitura_do_classificador(monkeypatch):
    """`triar` e `classificar` passam pelo mesmo `_executar`; trocar a ancora muda o triador."""
    reg = RegistroChamada(provedor="x", operacao="y", parametros={}, requisitado_em="t")
    chamadas = []

    def falso(self, instr, operacao, parametros):
        chamadas.append((operacao, parametros))
        return "TEXTO-DA-ANCORA", reg

    monkeypatch.setattr(ClassificadorAnthropic, "_executar", falso)
    res = _triador().triar(ITENS, _instr())
    assert res.texto_resposta == "TEXTO-DA-ANCORA" and res.chamada is reg
    assert chamadas == [("triar_escopo", {"n_itens": 2, "itens": ["1", "7-PI"]})]


def test_classificador_tambem_passa_pelo_executar(monkeypatch):
    from dominio.modelos import EntradaClassificacao
    reg = RegistroChamada(provedor="x", operacao="y", parametros={}, requisitado_em="t")
    chamadas = []

    def falso(self, instr, operacao, parametros):
        chamadas.append((operacao, parametros))
        return '{"relevante": false, "achados": []}', reg

    monkeypatch.setattr(ClassificadorAnthropic, "_executar", falso)
    e = EntradaClassificacao("PI", "https://x.gov.br/1", "T", "abc", "pagina", False)
    res = ClassificadorAnthropic(CHAVE, "claude-haiku-5-5").classificar(e, Instrucoes("v", "S", "U", {"type": "object"}))
    assert chamadas == [("classificar", {"uf": "PI", "url": "https://x.gov.br/1", "n_chars": 3})]
    assert res.relevante is False and res.json_valido is True and res.chamada is reg


def test_lote_vazio(monkeypatch):
    _chamar(monkeypatch, _resposta())
    reg = _triador().triar([], _instr()).chamada
    assert reg.parametros["n_itens"] == 0 and reg.parametros["itens"] == []


# ====================== composicao ======================

def test_fabrica_monta_o_triador_anthropic_com_o_limite_da_triagem(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", CHAVE)
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    t = Fabrica().triador
    assert isinstance(t, TriadorEscopoAnthropic) and t._max == TE.MAX_TOKENS_SAIDA
    assert t.nome == "anthropic:claude-haiku-5-5"


def test_ordem_das_chaves_do_classificador(monkeypatch):
    from dominio.modelos import EntradaClassificacao
    _chamar(monkeypatch, _resposta(conteudo=[{"type": "text", "text": '{"relevante": false, "achados": []}'}]))
    e = EntradaClassificacao("PI", "https://x.gov.br/1", "T", "abc", "pagina", False)
    reg = ClassificadorAnthropic(CHAVE, "claude-haiku-5-5").classificar(e, Instrucoes("v", "S", "U", {"type": "object"})).chamada
    assert list(reg.parametros) == ["modelo", "max_tokens_saida", "esforco", "versao_api", "prompt_versao",
                                    "uf", "url", "n_chars", "entrada_sha256", "sistema_sha256"]
