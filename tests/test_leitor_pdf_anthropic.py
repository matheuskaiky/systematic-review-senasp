"""Leitura de PDF pela API Messages da Anthropic (Claude Haiku 5.5): o PDF vai inteiro como documento base64, a
instrucao de leitura vai no campo de sistema e a resposta e o mesmo JSON de paginas da leitura pelo Gemini. Sem
citacoes. Nenhum teste abre conexao: `chamar` e substituido."""
import base64
import hashlib
import json

import pytest

from adaptadores import REGISTROS, classificador_anthropic, leitor_pdf_gemini as LG
from adaptadores.classificador_anthropic import ClassificadorAnthropic, esquema_estrito
from adaptadores.leitor_pdf_anthropic import LeitorPdfAnthropic
from composicao import Fabrica
from config import matriz as CM, settings as S

CHAVE = "CHAVE-ANTHROPIC-FALSA-123456"
PRECOS = {"entrada": 0.10, "saida": 0.50, "cache_leitura": 0.01, "cache_escrita": 0.125}
PDF = b"%PDF-1.4 conteudo falso do pdf"
PAGINAS_JSON = '{"paginas": [{"numero": 2, "texto": "dois"}, {"numero": 1, "texto": "um"}]}'


def _leitor(**kw):
    kw.setdefault("modelo", "claude-haiku-5-5")
    kw.setdefault("precos_por_m", dict(PRECOS))
    kw.setdefault("versao", "l1")
    kw.setdefault("instrucao", "INSTRUCAO DE LEITURA")
    kw.setdefault("esquema", CM.ESQUEMA_LEITURA_PDF)
    return LeitorPdfAnthropic(CHAVE, **kw)


def _resposta(texto=PAGINAS_JSON, stop_reason="end_turn", conteudo=None):
    return json.dumps({
        "id": "msg_01P", "type": "message", "model": "claude-haiku-5-5",
        "content": conteudo if conteudo is not None else [{"type": "text", "text": texto}], "stop_reason": stop_reason,
        "usage": {"input_tokens": 9000, "output_tokens": 700, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}})


class _Resp:
    def __init__(self, texto):
        self.text, self.content = texto, texto.encode()


def _chamar(monkeypatch, texto=None, erro=None, http_status=200):
    visto = {"_n": 0}

    def falso(metodo, url, **kw):
        visto["_n"] += 1
        visto.update(metodo=metodo, url=url, **kw)
        return {"resp": _Resp(texto) if texto is not None else None, "http_status": http_status, "latencia_ms": 900,
                "tentativas": 1, "erro": erro, "latencia_total_ms": 900, "historico": [], "corpo_erro": None}

    monkeypatch.setattr(classificador_anthropic, "chamar", falso)
    return visto


CUSTO = (9000 * 0.10 + 700 * 0.50) / 1_000_000


def test_classe_nome_e_registro():
    assert issubclass(LeitorPdfAnthropic, ClassificadorAnthropic)
    assert REGISTROS["leitor_pdf"] == {"gemini": LG.LeitorPdfGemini, "anthropic": LeitorPdfAnthropic}
    assert _leitor().nome == "anthropic:claude-haiku-5-5:pdf"
    assert _leitor()._max == 4096 and _leitor(max_tokens_saida=999)._max == 999
    assert _leitor()._timeout == 180


def test_pedido_e_registro_exatos(monkeypatch):
    visto = _chamar(monkeypatch, _resposta())
    paginas, reg = _leitor().ler(PDF)
    assert visto["_n"] == 1
    assert visto["metodo"] == "POST" and visto["timeout"] == 180 and visto["url"] == "https://api.anthropic.com/v1/messages"
    assert visto["headers"] == {"x-api-key": CHAVE, "anthropic-version": "2026-10-21", "content-type": "application/json"}
    assert visto["json_body"] == {
        "model": "claude-haiku-5-5", "max_tokens": 4096, "system": "INSTRUCAO DE LEITURA",
        "messages": [{"role": "user", "content": [{"type": "document", "source": {
            "type": "base64", "media_type": "application/pdf", "data": base64.b64encode(PDF).decode("ascii")}}]}],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": esquema_estrito(CM.ESQUEMA_LEITURA_PDF)}}}
    assert paginas == [(1, "um"), (2, "dois")]
    assert reg.provedor == "anthropic:claude-haiku-5-5:pdf" and reg.operacao == "ler_pdf" and reg.erro is None
    assert list(reg.parametros) == ["modelo", "max_tokens_saida", "esforco", "versao_api", "prompt_versao",
                                    "pdf_sha256", "pdf_bytes", "entrada_sha256", "sistema_sha256"]
    assert reg.parametros["prompt_versao"] == "l1"
    assert reg.parametros["pdf_sha256"] == hashlib.sha256(PDF).hexdigest() and reg.parametros["pdf_bytes"] == len(PDF)
    assert reg.parametros["entrada_sha256"] == hashlib.sha256(b"").hexdigest()
    assert reg.parametros["sistema_sha256"] == hashlib.sha256(b"INSTRUCAO DE LEITURA").hexdigest()
    assert reg.tokens_entrada == 9000 and reg.tokens_saida == 700 and reg.custo_usd == pytest.approx(CUSTO)
    assert reg.id_externo == "msg_01P" and reg.raw == _resposta().encode()


def test_opcoes_nao_padrao_chegam_ao_pedido_e_ao_registro(monkeypatch):
    longo = {"entrada": 1.0, "saida": 2.0, "cache_leitura": 0.5, "cache_escrita": 0.25}
    leitor = _leitor(modelo="modelo-x", versao="l9", instrucao="OUTRA INSTRUCAO", esquema={"type": "object"},
                     max_tokens_saida=777, esforco="medium", precos_por_m=dict(PRECOS), precos_por_m_prompt_longo=longo,
                     limite_prompt_longo=5000, timeout=33, base_url="http://api.exemplo/v9", versao_api="2030-01-01")
    visto = _chamar(monkeypatch, _resposta())
    paginas, reg = leitor.ler(PDF)
    assert visto["_n"] == 1 and visto["url"] == "http://api.exemplo/v9/messages" and visto["timeout"] == 33
    assert visto["headers"]["anthropic-version"] == "2030-01-01"
    corpo = visto["json_body"]
    assert corpo["model"] == "modelo-x" and corpo["max_tokens"] == 777 and corpo["system"] == "OUTRA INSTRUCAO"
    assert corpo["output_config"] == {"effort": "medium", "format": {"type": "json_schema",
                                                                     "schema": esquema_estrito({"type": "object"})}}
    assert reg.provedor == "anthropic:modelo-x:pdf" and reg.parametros["prompt_versao"] == "l9"
    assert reg.parametros["esforco"] == "medium" and reg.parametros["versao_api"] == "2030-01-01"
    assert reg.extras["faixa_preco"] == "longa"                         # 9000 tokens > limite 5000: tabela longa
    assert reg.custo_usd == pytest.approx((9000 * 1.0 + 700 * 2.0) / 1_000_000)


def test_tabela_curta_informada_e_usada(monkeypatch):
    curta = {"entrada": 3.0, "saida": 4.0, "cache_leitura": 0.0, "cache_escrita": 0.0}
    _chamar(monkeypatch, _resposta())
    paginas, reg = _leitor(precos_por_m=curta, limite_prompt_longo=50000).ler(PDF)
    assert reg.extras["faixa_preco"] == "curta"                         # 9000 tokens <= 50000: tabela curta
    assert reg.custo_usd == pytest.approx((9000 * 3.0 + 700 * 4.0) / 1_000_000)


def test_sem_tabela_de_precos_registra_tokens_e_custo_nulo(monkeypatch):
    _chamar(monkeypatch, _resposta())
    paginas, reg = _leitor(precos_por_m=None).ler(PDF)
    assert paginas == [(1, "um"), (2, "dois")] and reg.erro is None
    assert reg.tokens_entrada == 9000 and reg.tokens_saida == 700 and reg.custo_usd is None


def test_chave_ecoada_na_resposta_e_mascarada(monkeypatch):
    _chamar(monkeypatch, _resposta(texto='{"paginas": [{"numero": 1, "texto": "' + CHAVE + '"}]}'))
    paginas, reg = _leitor().ler(PDF)
    assert CHAVE.encode() not in reg.raw and b"***" in reg.raw


@pytest.mark.parametrize("texto", [
    "nao e json", "[]", '{"paginas": null}', '{"paginas": [{"numero": 0, "texto": "a"}]}',
    '{"paginas": [{"numero": 1, "texto": "a"}, {"numero": 1, "texto": "b"}]}', '{"paginas": [{"numero": true, "texto": "a"}]}',
    '{"paginas": [{"numero": 1}]}', '{"paginas": [{"numero": 1, "texto": 5}]}',
])
def test_json_de_paginas_invalido(monkeypatch, texto):
    _chamar(monkeypatch, _resposta(texto=texto))
    paginas, reg = _leitor().ler(PDF)
    assert paginas is None and reg.erro == "resposta_json_invalida"
    assert reg.tokens_entrada == 9000 and reg.custo_usd == pytest.approx(CUSTO)


def test_lista_vazia_de_paginas_e_valida(monkeypatch):
    _chamar(monkeypatch, _resposta(texto='{"paginas": []}'))
    paginas, reg = _leitor().ler(PDF)
    assert paginas == [] and reg.erro is None


@pytest.mark.parametrize("stop, erro", [
    ("max_tokens", "resposta_truncada: max_tokens"), ("refusal", "recusa: sem_categoria"),
    (None, "fim_inesperado: sem_motivo"), ("pause_turn", "fim_inesperado: pause_turn"),
])
def test_resposta_incompleta(monkeypatch, stop, erro):
    _chamar(monkeypatch, _resposta(stop_reason=stop))
    paginas, reg = _leitor().ler(PDF)
    assert paginas is None and reg.erro == erro and reg.custo_usd == pytest.approx(CUSTO)


@pytest.mark.parametrize("conteudo, erro", [
    ([], "sem_conteudo: end_turn"), ([{"type": "text", "text": "   "}], "sem_conteudo: end_turn"),
    ("x", "resposta_inesperada: conteudo_nao_e_lista"),
])
def test_conteudo_vazio_ou_estranho(monkeypatch, conteudo, erro):
    _chamar(monkeypatch, _resposta(conteudo=conteudo))
    paginas, reg = _leitor().ler(PDF)
    assert paginas is None and reg.erro == erro


def test_falha_de_rede_sem_resposta(monkeypatch):
    _chamar(monkeypatch, None, erro="timeout", http_status=None)
    paginas, reg = _leitor().ler(PDF)
    assert paginas is None and reg.erro == "timeout" and reg.raw is None


def test_erro_http_com_corpo(monkeypatch):
    _chamar(monkeypatch, '{"type": "error", "error": {"type": "invalid_request_error"}}', erro="http_400", http_status=400)
    paginas, reg = _leitor().ler(PDF)
    assert paginas is None and reg.erro == "http_400" and reg.http_status == 400 and reg.raw is not None


def test_reaproveita_executar_e_interpretar_paginas(monkeypatch):
    from dominio.modelos import RegistroChamada
    reg0 = RegistroChamada(provedor="x", operacao="ler_pdf", parametros={}, requisitado_em="t")
    chamadas, interpretados = [], []

    def executar(self, instr, operacao, parametros, conteudo_usuario=None, **kw):
        chamadas.append((instr.versao, instr.sistema, instr.usuario, operacao, parametros, kw))
        return "TEXTO-DA-ANCORA", reg0

    def interpretar(texto):
        interpretados.append(texto)
        return [(7, "sete")]

    monkeypatch.setattr(ClassificadorAnthropic, "_executar", executar)
    monkeypatch.setattr(LG, "_interpretar_paginas", interpretar)
    paginas, reg = _leitor().ler(PDF)
    assert paginas == [(7, "sete")] and reg is reg0 and interpretados == ["TEXTO-DA-ANCORA"] and len(chamadas) == 1
    assert chamadas[0][:5] == ("l1", "INSTRUCAO DE LEITURA", "", "ler_pdf",
                               {"pdf_sha256": hashlib.sha256(PDF).hexdigest(), "pdf_bytes": len(PDF)})


def test_fabrica_monta_o_leitor_com_a_configuracao_da_matriz(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", CHAVE)
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    leitor = Fabrica().leitor_pdf
    assert isinstance(leitor, LeitorPdfAnthropic)
    assert leitor._max == CM.MAX_TOKENS_SAIDA_LEITURA_PDF
    visto = _chamar(monkeypatch, _resposta())
    leitor.ler(PDF)
    assert visto["json_body"]["system"] == CM.INSTRUCAO_LEITURA_PDF
    assert visto["json_body"]["model"] == S.OPCOES["anthropic"]["modelo"]


def test_aviso_de_conferencia():
    from pathlib import Path
    fonte = (Path(__file__).resolve().parent.parent / "adaptadores" / "leitor_pdf_anthropic.py").read_text(encoding="utf-8")
    linhas = [l.strip() for l in fonte.splitlines() if "TODO(verificar)" in l]
    assert linhas == ["# TODO(verificar): bloco document base64 sem texto do usuário e limite de tamanho do PDF na API Messages "
                      "(confirmar no piloto pago)"]
