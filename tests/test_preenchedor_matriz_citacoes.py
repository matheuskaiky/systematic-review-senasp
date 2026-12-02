"""Preenchedor da matriz pela Anthropic no modo de citacoes: o texto do artigo vai como documento de conteudo proprio, um bloco
por pagina enviada, com citacoes ligadas e sem saida estruturada (a API recusa as duas juntas); a resposta vira o mesmo JSON de
coluna do modo normal: o valor e o texto da resposta, a evidencia e o trecho citado pela API e a pagina e a do bloco citado.
Sem citacao, ou com citacao fora dos blocos enviados, a chamada falha com motivo proprio. Nenhum teste abre conexao."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_preenchedor_matriz_anthropic import CHAVE, PRECOS, COLUNA, _Resp, _chamar  # noqa: E402
from test_matriz_preencher import amb, Falso, PAGS, CONFIG, _ch  # noqa: E402,F401
from adaptadores.preenchedor_matriz_anthropic import PreenchedorMatrizAnthropic  # noqa: E402
from aplicacao import matriz as AM  # noqa: E402
from config import matriz as CM  # noqa: E402
from dominio.modelos import Instrucoes, RegistroChamada, ResultadoTriagemLote  # noqa: E402

PAGINAS = [(1, "Texto da pagina um."), (3, "Texto da pagina tres.")]   # a pagina 2 nao foi enviada: bloco 1 = pagina 3


def _p(**kw):
    kw.setdefault("modelo", "claude-haiku-5-5")
    kw.setdefault("precos_por_m", dict(PRECOS))
    kw.setdefault("modo", "citacoes")
    return PreenchedorMatrizAnthropic(CHAVE, **kw)


def _instr():
    return Instrucoes("m3", "SISTEMA DA MATRIZ", "PERGUNTA", CM.ESQUEMA_COLUNA)


def _cit(cited="Texto da pagina tres.", start=1, end=2, tipo="content_block_location", **extra):
    c = {"type": tipo, "cited_text": cited, "document_index": 0, "document_title": "Artigo",
         "start_block_index": start, "end_block_index": end}
    c.update(extra)
    return c


def _resposta(conteudo, stop_reason="end_turn"):
    return json.dumps({"id": "msg_01C", "type": "message", "model": "claude-haiku-5-5", "content": conteudo,
                       "stop_reason": stop_reason,
                       "usage": {"input_tokens": 2000, "output_tokens": 40, "cache_read_input_tokens": 0,
                                 "cache_creation_input_tokens": 0}})


@pytest.mark.parametrize("modo", ["", "JSON", "citacao", " citacoes", None, 1, True, 1.5, [], {}])
def test_modo_invalido_recusado(modo):
    with pytest.raises(ValueError) as e:
        _p(modo=modo)
    assert str(e.value) == f"modo deve ser 'json' ou 'citacoes', nao {modo!r}"


def test_nome_distingue_o_modo():
    assert _p(modo="json").nome == "anthropic:claude-haiku-5-5"
    assert PreenchedorMatrizAnthropic(CHAVE, "claude-haiku-5-5").nome == "anthropic:claude-haiku-5-5"
    assert _p().nome == "anthropic:claude-haiku-5-5:citacoes" and _p().modo == "citacoes"
    assert PreenchedorMatrizAnthropic(CHAVE, "claude-haiku-5-5").modo == "json"


def test_pedido_exato_no_modo_citacoes(monkeypatch):
    visto = _chamar(monkeypatch, _resposta([{"type": "text", "text": "Analisar X.", "citations": [_cit()]}]))
    _p().preencher(_instr(), COLUNA, PAGINAS)
    assert visto["metodo"] == "POST" and visto["url"] == "https://api.anthropic.com/v1/messages" and visto["timeout"] == 120
    assert visto["headers"] == {"x-api-key": CHAVE, "anthropic-version": "2026-10-21", "content-type": "application/json"}
    assert visto["json_body"] == {
        "model": "claude-haiku-5-5",
        "max_tokens": 2048,
        "system": "SISTEMA DA MATRIZ",
        "messages": [{"role": "user", "content": [
            {"type": "document",
             "source": {"type": "content", "content": [{"type": "text", "text": "Texto da pagina um."},
                                                       {"type": "text", "text": "Texto da pagina tres."}]},
             "title": "Artigo", "citations": {"enabled": True}, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": "PERGUNTA"}]}],
        "output_config": {"effort": "low"},
    }


def test_resposta_com_citacao_vira_o_json_da_coluna(monkeypatch):
    _chamar(monkeypatch, _resposta([{"type": "text", "text": "O objetivo é "},
                                    {"type": "text", "text": "analisar X.", "citations": [_cit()]},
                                    {"type": "text", "text": " Outro trecho.", "citations": [_cit("Texto da pagina um.", 0, 1)]}]))
    res = _p().preencher(_instr(), COLUNA, PAGINAS)
    assert res.chamada.erro is None
    assert json.loads(res.texto_resposta) == {"valor": "O objetivo é analisar X. Outro trecho.",
                                              "evidencia": "Texto da pagina tres.", "pagina": 3}
    assert res.chamada.parametros["modo"] == "citacoes" and res.chamada.parametros["paginas"] == [1, 3]
    esperado = hashlib.sha256(json.dumps([t for _, t in PAGINAS], ensure_ascii=False).encode()).hexdigest()
    assert res.chamada.parametros["documento_sha256"] == esperado
    assert CHAVE.encode() not in res.chamada.raw


@pytest.mark.parametrize("conteudo, erro", [
    ([{"type": "text", "text": "Sem fonte."}], "sem_citacao"),
    ([{"type": "text", "text": "Sem fonte.", "citations": []}], "sem_citacao"),
    ([{"type": "text", "text": "Outro tipo.", "citations": [_cit(tipo="char_location")]}], "sem_citacao"),
    ([{"type": "text", "text": "Fora.", "citations": [_cit(start=2, end=3)]}], "citacao_invalida: bloco_inexistente"),
    ([{"type": "text", "text": "Negativo.", "citations": [_cit(start=-1, end=0)]}], "citacao_invalida: bloco_inexistente"),
    ([{"type": "text", "text": "Texto.", "citations": [_cit(start="1")]}], "citacao_invalida: bloco_inexistente"),
    ([{"type": "text", "text": "Nulo.", "citations": [_cit(start=None)]}], "citacao_invalida: bloco_inexistente"),
    ([{"type": "text", "text": "Booleano.", "citations": [_cit(start=True)]}], "citacao_invalida: bloco_inexistente"),
    ([{"type": "text", "text": "Sem trecho.", "citations": [_cit(cited=None)]}], "citacao_invalida: sem_trecho"),
    ([{"type": "text", "text": "Trecho vazio.", "citations": [_cit(cited="   ")]}], "citacao_invalida: sem_trecho"),
    ([{"type": "text", "text": "Lista ruim.", "citations": "x"}], "citacao_invalida: citacoes_nao_e_lista"),
    ([{"type": "text", "text": "   ", "citations": [_cit()]}], "sem_conteudo: end_turn"),
    ([{"type": "text", "text": "  "}], "sem_conteudo: end_turn"),                                     # vazio vence sem citacao
    ([{"type": "text", "text": " ", "citations": "x"}], "citacao_invalida: citacoes_nao_e_lista"),     # lista ruim vence vazio
    ([{"type": "text", "text": "A", "citations": "x"}, {"type": "text", "text": "B", "citations": [_cit()]}],
     "citacao_invalida: citacoes_nao_e_lista"),
    ([{"type": "text", "text": "Item ruim.", "citations": ["x", 3, None]}], "sem_citacao"),
    ([{"type": "text", "text": "Sem tipo.", "citations": [{k: v for k, v in _cit().items() if k != "type"}]}], "sem_citacao"),
    ([{"type": "text", "text": "Outro doc.", "citations": [_cit(document_index=1)]}], "sem_citacao"),
    ([{"type": "text", "text": "Doc texto.", "citations": [_cit(document_index="0")]}], "sem_citacao"),
    ([{"type": "text", "text": "Trecho numero.", "citations": [_cit(cited=12)]}], "citacao_invalida: sem_trecho"),
    ([{"type": "text", "text": "Trecho lista.", "citations": [_cit(cited=["a"])]}], "citacao_invalida: sem_trecho"),
    ([{"type": "text", "text": "Doc booleano.", "citations": [_cit(document_index=True)]}], "sem_citacao"),
    ([{"type": "text", "text": "Fora e sem trecho.", "citations": [_cit(start=5, cited="  ")]}],
     "citacao_invalida: bloco_inexistente"),                                                        # bloco vence trecho
])
def test_respostas_sem_citacao_valida_falham_com_motivo(monkeypatch, conteudo, erro):
    _chamar(monkeypatch, _resposta(conteudo))
    res = _p().preencher(_instr(), COLUNA, PAGINAS)
    assert res.chamada.erro == erro and res.texto_resposta == ""


@pytest.mark.parametrize("stop, detalhes, erro", [("max_tokens", None, "resposta_truncada: max_tokens"),
                                                  ("pause_turn", None, "fim_inesperado: pause_turn"),
                                                  ("refusal", {"category": "cyber"}, "recusa: cyber"),
                                                  ("refusal", None, "recusa: sem_categoria")])
def test_fim_incompleto_mantem_os_erros_do_modo_normal(monkeypatch, stop, detalhes, erro):
    corpo = json.loads(_resposta([{"type": "text", "text": "Parcial", "citations": [_cit()]}], stop_reason=stop))
    if detalhes is not None:
        corpo["stop_details"] = detalhes
    _chamar(monkeypatch, json.dumps(corpo))
    res = _p().preencher(_instr(), COLUNA, PAGINAS)
    assert res.chamada.erro == erro and res.texto_resposta == ""


@pytest.mark.parametrize("paginas", [[], [(1, "")], [(1, "   "), (2, "\n")]])
def test_sem_pagina_com_texto_nao_chama_a_api(monkeypatch, paginas):
    visto = _chamar(monkeypatch, _resposta([{"type": "text", "text": "X", "citations": [_cit()]}]))
    res = _p().preencher(_instr(), COLUNA, paginas)
    assert visto == {} and res.chamada.erro == "sem_paginas" and res.texto_resposta == ""
    assert res.chamada.parametros["modo"] == "citacoes" and res.chamada.http_status is None


def test_paginas_sao_enviadas_como_vieram(monkeypatch):
    visto = _chamar(monkeypatch, _resposta([{"type": "text", "text": "X", "citations": [_cit("a", 0, 1)]}]))
    _p().preencher(_instr(), COLUNA, [(4, "a"), (5, "   ")])
    conteudo = visto["json_body"]["messages"][0]["content"]
    assert isinstance(conteudo, list) and conteudo[0].get("type") == "document"
    blocos = conteudo[0]["source"]["content"]
    assert blocos == [{"type": "text", "text": "a"}, {"type": "text", "text": "   "}]


def test_modo_json_continua_igual(monkeypatch):
    visto = _chamar(monkeypatch, _resposta([{"type": "text", "text": '{"valor": "A", "evidencia": "B", "pagina": 1}'}]))
    res = _p(modo="json").preencher(_instr(), COLUNA, PAGINAS)
    assert "format" in visto["json_body"]["output_config"] and visto["json_body"]["messages"][0]["content"] == "PERGUNTA"
    assert res.texto_resposta == '{"valor": "A", "evidencia": "B", "pagina": 1}' and "modo" not in res.chamada.parametros


# ---------------- o pipeline da matriz no modo de citacoes ----------------
class FalsoCitacoes(Falso):
    nome = "falso:citacoes"
    modo = "citacoes"

    def __init__(self, **kw):
        super().__init__(**kw)
        self.contextos = 0

    def criar_contexto(self, *a, **k):                                   # nunca deve ser usado no modo de citacoes
        self.contextos += 1
        raise AssertionError("contexto no modo de citacoes")

    def preencher(self, instr, coluna, paginas, contexto=None):
        assert contexto is None
        self.pedidos.append((instr, coluna["coluna_id"], paginas))
        texto = json.dumps({"valor": "v", "evidencia": paginas[-1][1], "pagina": paginas[-1][0]})
        reg = RegistroChamada(provedor="falso", operacao="preencher_matriz", parametros={}, requisitado_em="t", raw=b"{}")
        return ResultadoTriagemLote(texto, reg)


def test_pipeline_manda_so_o_titulo_e_a_pergunta_e_grava_a_celula(amb):  # noqa: F811
    repo, bruto, run = amb
    f = FalsoCitacoes()
    r = AM.preencher(repo, bruto, f, run, [1], repo.colunas_matriz(), CONFIG, dormir=lambda s: None)
    assert r == [{"artigo_id": 1, "situacao": "preenchido", "gravadas": 2, "invalidas": 0, "falhas": 0}]
    assert f.contextos == 0
    col = repo.colunas_matriz()[0]
    assert f.pedidos[0][0].usuario == "Artigo: Artigo 1\n\n" + AM.mensagem_pergunta(col)
    assert f.pedidos[0][2] == [(1, PAGS[0][1]), (3, PAGS[2][1])]
    cel = repo.celulas_matriz([1])
    assert all(c["pagina"] == 3 and c["evidencia_confere"] for c in cel), cel


@pytest.mark.parametrize("citacoes", [
    [_cit(end=None)],
    [_cit(end="x")],
    [{k: v for k, v in _cit().items() if k != "end_block_index"}],
    [_cit(start=1, end=0)],
    [_cit(document_index=1, start=0), _cit()],                 # a primeira utilizavel, nao a primeira de localizacao
    [_cit(document_index=True, start=0), _cit()],
])
def test_primeira_citacao_utilizavel_e_fim_do_intervalo_ignorado(monkeypatch, citacoes):
    _chamar(monkeypatch, _resposta([{"type": "text", "text": "Valor.", "citations": citacoes}]))
    res = _p().preencher(_instr(), COLUNA, PAGINAS)
    assert res.chamada.erro is None
    assert res.texto_resposta == json.dumps({"valor": "Valor.", "evidencia": "Texto da pagina tres.", "pagina": 3},
                                            ensure_ascii=False)
