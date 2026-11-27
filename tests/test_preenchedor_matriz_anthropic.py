"""Preenchimento da matriz pela API Messages da Anthropic (Claude Haiku 5.5): uma coluna por chamada, sem contexto
em cache (o custo do Haiku por artigo nao justifica). Nenhum teste abre conexao: `chamar` e substituido."""
import json

import pytest

from adaptadores import REGISTROS, classificador_anthropic
from adaptadores.classificador_anthropic import ClassificadorAnthropic, esquema_estrito
from adaptadores.preenchedor_matriz_anthropic import PreenchedorMatrizAnthropic
from composicao import Fabrica
from config import matriz as CM, settings as S
from dominio.modelos import Instrucoes, RegistroChamada

CHAVE = "CHAVE-ANTHROPIC-FALSA-123456"
PRECOS = {"entrada": 0.10, "saida": 0.50, "cache_leitura": 0.01, "cache_escrita": 0.125}
COLUNA = {"coluna_id": 3, "nome": "Objetivo", "instrucao": "Qual o objetivo?"}
PAGINAS = [(1, "Texto da pagina um."), (2, "Texto da pagina dois.")]
TEXTO = '{"valor": "Analisar X.", "evidencia": "Texto da pagina um.", "pagina": 1}'


def _preenchedor(**kw):
    kw.setdefault("modelo", "claude-haiku-5-5")
    kw.setdefault("precos_por_m", dict(PRECOS))
    return PreenchedorMatrizAnthropic(CHAVE, **kw)


def _instr():
    return Instrucoes("m3", "SISTEMA DA MATRIZ", "ARTIGO E PERGUNTA", CM.ESQUEMA_COLUNA)


def _resposta(conteudo=None, stop_reason="end_turn", **extra):
    d = {"id": "msg_01M", "type": "message", "model": "claude-haiku-5-5",
         "content": conteudo if conteudo is not None else [{"type": "text", "text": TEXTO}], "stop_reason": stop_reason,
         "usage": {"input_tokens": 20000, "output_tokens": 300, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}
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

    monkeypatch.setattr(classificador_anthropic, "chamar", falso)
    return visto


def test_e_um_classificador_anthropic_registrado_na_porta_da_matriz():
    assert issubclass(PreenchedorMatrizAnthropic, ClassificadorAnthropic)
    assert REGISTROS["preenchedor_matriz"]["anthropic"] is PreenchedorMatrizAnthropic
    assert _preenchedor().nome == "anthropic:claude-haiku-5-5"
    assert _preenchedor()._max == 2048 and _preenchedor(max_tokens_saida=999)._max == 999


def test_sem_contexto_em_cache():
    p = _preenchedor()
    assert not callable(getattr(p, "criar_contexto", None))         # o pipeline usa o caminho sem contexto
    assert not callable(getattr(p, "apagar_contexto", None))
    for nome in ("criar_contexto", "apagar_contexto"):
        assert not hasattr(p, nome) and not hasattr(PreenchedorMatrizAnthropic, nome)


def test_aceita_e_ignora_as_opcoes_do_cache_de_outro_provedor():
    p = _preenchedor(preco_cache_por_m=0.03, ttl_contexto=600, preco_armazenamento_por_m_hora=1.0)
    assert p._max == 2048 and p.nome == "anthropic:claude-haiku-5-5"


def test_pedido_e_registro_exatos(monkeypatch):
    visto = _chamar(monkeypatch, _resposta())
    res = _preenchedor().preencher(_instr(), COLUNA, PAGINAS)
    assert visto["metodo"] == "POST" and visto["timeout"] == 120 and visto["url"] == "https://api.anthropic.com/v1/messages"
    assert visto["json_body"] == {
        "model": "claude-haiku-5-5", "max_tokens": 2048, "system": "SISTEMA DA MATRIZ",
        "messages": [{"role": "user", "content": "ARTIGO E PERGUNTA"}],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": esquema_estrito(CM.ESQUEMA_COLUNA)}}}
    reg = res.chamada
    assert reg.operacao == "preencher_matriz"
    assert list(reg.parametros) == ["modelo", "max_tokens_saida", "esforco", "versao_api", "prompt_versao",
                                    "coluna", "paginas", "entrada_sha256", "sistema_sha256"]
    assert reg.parametros["coluna"] == 3 and reg.parametros["paginas"] == [1, 2]
    assert res.texto_resposta == TEXTO and reg.erro is None
    assert reg.custo_usd == pytest.approx((20000 * 0.10 + 300 * 0.50) / 1_000_000)


def test_contexto_nulo_e_aceito(monkeypatch):
    _chamar(monkeypatch, _resposta())
    assert _preenchedor().preencher(_instr(), COLUNA, PAGINAS, contexto=None).texto_resposta == TEXTO


@pytest.mark.parametrize("contexto", ["cachedContents/abc", "", 0, False])
def test_contexto_nao_nulo_e_recusado_sem_chamar(monkeypatch, contexto):
    visto = _chamar(monkeypatch, _resposta())
    with pytest.raises(ValueError) as e:
        _preenchedor().preencher(_instr(), COLUNA, PAGINAS, contexto=contexto)
    assert str(e.value) == "Este provedor não usa contexto em cache."
    assert visto == {}


@pytest.mark.parametrize("stop, erro", [
    ("max_tokens", "resposta_truncada: max_tokens"), ("refusal", "recusa: sem_categoria"), (None, "fim_inesperado: sem_motivo"),
])
def test_resposta_incompleta_e_falha_sem_texto(monkeypatch, stop, erro):
    _chamar(monkeypatch, _resposta(stop_reason=stop))
    res = _preenchedor().preencher(_instr(), COLUNA, PAGINAS)
    assert res.chamada.erro == erro and res.texto_resposta == "" and res.chamada.tokens_entrada == 20000
    assert res.chamada.tokens_saida == 300
    assert res.chamada.custo_usd == pytest.approx((20000 * 0.10 + 300 * 0.50) / 1_000_000)


def test_paginas_vazias(monkeypatch):
    _chamar(monkeypatch, _resposta())
    assert _preenchedor().preencher(_instr(), COLUNA, []).chamada.parametros["paginas"] == []


def test_reaproveita_o_executar_do_classificador(monkeypatch):
    reg = RegistroChamada(provedor="x", operacao="y", parametros={}, requisitado_em="t")
    chamadas = []

    def falso(self, instr, operacao, parametros):
        chamadas.append((operacao, parametros))
        return "TEXTO-DA-ANCORA", reg

    monkeypatch.setattr(ClassificadorAnthropic, "_executar", falso)
    res = _preenchedor().preencher(_instr(), COLUNA, PAGINAS)
    assert res.texto_resposta == "TEXTO-DA-ANCORA" and res.chamada is reg
    assert chamadas == [("preencher_matriz", {"coluna": 3, "paginas": [1, 2]})]


def test_fabrica_monta_o_preenchedor_com_o_limite_da_matriz(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", CHAVE)
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    p = Fabrica().preenchedor_matriz
    assert isinstance(p, PreenchedorMatrizAnthropic) and p._max == CM.MAX_TOKENS_SAIDA



def test_opcoes_do_cache_de_outro_provedor_nao_mudam_pedido_nem_registro(monkeypatch):
    pedidos = []

    def falso(metodo, url, **kw):
        pedidos.append({"metodo": metodo, "url": url, **kw})
        return {"resp": _Resp(_resposta()), "http_status": 200, "latencia_ms": 900, "tentativas": 1, "erro": None,
                "latencia_total_ms": 900, "historico": [], "corpo_erro": None}

    monkeypatch.setattr(classificador_anthropic, "chamar", falso)
    a = _preenchedor().preencher(_instr(), COLUNA, PAGINAS).chamada
    b = _preenchedor(preco_cache_por_m=9.0, ttl_contexto=1, preco_armazenamento_por_m_hora=9.0).preencher(
        _instr(), COLUNA, PAGINAS).chamada
    assert len(pedidos) == 2 and pedidos[0] == pedidos[1]                 # uma chamada cada, pedidos identicos
    assert b.parametros == a.parametros and b.custo_usd == a.custo_usd
    assert {k: v for k, v in b.extras.items() if k not in ("latencia_total_ms", "historico")} == \
        {k: v for k, v in a.extras.items() if k not in ("latencia_total_ms", "historico")}
