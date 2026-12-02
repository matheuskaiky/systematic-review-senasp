"""Preenchimento da matriz de revisão pelo modelo de linguagem, uma chamada por coluna, com o texto do documento do artigo
no início da mensagem (o prefixo igual entre as colunas aproveita o cache implícito do provedor) e a coluna no fim; nunca a
partir do título nem do trecho do buscador. Também a leitura de PDF por API (só quando o PDF não tem texto) e os comandos."""
import base64
import json
import subprocess
import sys
from pathlib import Path

import pytest

from adaptadores import REGISTROS
from adaptadores import leitor_pdf_gemini as LG
from adaptadores import preenchedor_matriz_gemini as PG
from adaptadores.bruto_local import BrutoLocal
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores.simulados import POR_PORTA, LeitorPdfSimulado, PreenchedorMatrizSimulado
from adaptadores.triador_gemini import TriadorEscopoGemini
from aplicacao import matriz as AM
from config import matriz as CM
from dominio.erros import CotaDiariaEsgotada
from dominio.modelos import Instrucoes, RegistroChamada, ResultadoTriagemLote

RAIZ = Path(__file__).resolve().parent.parent
PAGS = [(1, "Este estudo analisa o reconhecimento facial na polícia militar."), (2, ""),
        (3, "Usamos entrevistas com 30 policiais em 2024.")]
COLS = [{"id": "objetivo", "rotulo": "Objetivo", "instrucao": "Qual o objetivo?"},
        {"id": "metodo", "rotulo": "Método", "instrucao": "Qual o método?"}]


# ---------------------------------------------------------------- configuração
def test_colunas_fixas_e_parametros():
    assert [(c["id"], c["rotulo"]) for c in CM.COLUNAS_FIXAS] == [
        ("objetivo", "Objetivo"), ("metodo", "Método"), ("amostra", "Amostra e dados"), ("resultados", "Resultados"),
        ("conclusoes", "Conclusões"), ("limitacoes", "Limitações")]
    assert [c["instrucao"] for c in CM.COLUNAS_FIXAS] == [
        "O objetivo ou a pergunta de pesquisa do artigo, como os autores o declaram.",
        "O desenho do estudo e os métodos de coleta e de análise dos dados.",
        "A população, a amostra, os casos ou as bases de dados estudados, com tamanho e período quando informados.",
        "Os principais resultados que os autores relatam.",
        "As conclusões que os autores tiram do estudo, como as declaram.",
        "As limitações que os próprios autores reconhecem."]
    assert (CM.PROMPT_MATRIZ_VERSAO, CM.LIMITE_CARACTERES_TEXTO, CM.MAX_TOKENS_SAIDA, CM.MAX_CUSTO_PADRAO_USD, CM.PAUSA_SEGUNDOS) == (
        "m3", 150_000, 2048, 0.50, 0.5)
    assert (CM.PROMPT_LEITURA_PDF_VERSAO, CM.MAX_TOKENS_SAIDA_LEITURA_PDF, CM.FRACAO_MINIMA_TEXTO, CM.MIN_CARACTERES_HTML) == (
        "l1", 65536, 0.5, 8000)


def test_sistema_do_prompt_exato():
    assert CM.SISTEMA == (
        "Você extrai informações de um artigo científico para uma matriz de revisão de literatura. Recebe o texto do artigo "
        "dividido em páginas ou seções, cada uma marcada como [página N], e, no fim, uma coluna com a sua instrução. Responda "
        "só sobre essa coluna, com: valor (um resumo fiel em português, de três a oito frases, com os elementos concretos que o texto trouxer, como números, instrumentos, lugar e "
        "período, técnicas e achados, só com o que está no texto), "
        "evidencia (um trecho copiado literalmente do texto, de até 40 palavras, que sustenta o valor) e pagina (o número da "
        "página ou seção de onde o trecho foi copiado). Se o texto não traz a informação, devolva valor e evidencia vazios e "
        "pagina 0, sem explicar a ausência; nunca invente nem complete com conhecimento próprio.")


def test_esquemas():
    assert CM.ESQUEMA_COLUNA == {"type": "object", "properties": {"valor": {"type": "string"}, "evidencia": {"type": "string"},
                                                                    "pagina": {"type": "integer"}},
                                 "required": ["valor", "evidencia", "pagina"]}
    assert CM.ESQUEMA_LEITURA_PDF == {"type": "object", "properties": {"paginas": {"type": "array", "items": {
        "type": "object", "properties": {"numero": {"type": "integer"}, "texto": {"type": "string"}},
        "required": ["numero", "texto"]}}}, "required": ["paginas"]}


# ---------------------------------------------------------------- mensagem e resposta de uma coluna
def test_mensagem_da_coluna_com_o_artigo_antes_da_coluna():
    assert AM.mensagem_coluna("Título X", "[página 1]\nTexto\n", {"coluna_id": "objetivo", "rotulo": "Objetivo",
                                                                   "instrucao": "Qual o objetivo?"}) == (
        "Artigo: Título X\n\nTexto do artigo:\n[página 1]\nTexto\n\nColuna: Objetivo\nInstrução: Qual o objetivo?")


def test_mensagens_de_colunas_diferentes_compartilham_o_prefixo():
    a = AM.mensagem_coluna("T", "TEXTO LONGO", {"coluna_id": "a", "rotulo": "A", "instrucao": "x"})
    b = AM.mensagem_coluna("T", "TEXTO LONGO", {"coluna_id": "b", "rotulo": "B", "instrucao": "y"})
    prefixo = "Artigo: T\n\nTexto do artigo:\nTEXTO LONGO\n\nColuna: "
    assert a.startswith(prefixo) and b.startswith(prefixo)


@pytest.mark.parametrize("resposta, esperado", [
    ('{"valor": "A", "evidencia": "e", "pagina": 3}', {"celulas": [{"coluna": "c", "valor": "A", "evidencia": "e", "pagina": 3}]}),
    ('{"valor": "", "evidencia": "", "pagina": 0}', {"celulas": [{"coluna": "c", "valor": "", "evidencia": "", "pagina": None}]}),
    ('{"valor": "A", "evidencia": "e", "pagina": false}', {"celulas": [{"coluna": "c", "valor": "A", "evidencia": "e", "pagina": False}]}),
    ('{"valor": "A"}', {"celulas": [{"coluna": "c", "valor": "A", "evidencia": None, "pagina": None}]}),
    ("não é json", None), ('["a"]', None), ("", None), (None, None), ('{"valor": NaN}', None),
])
def test_resposta_de_uma_coluna_vira_a_lista_do_dominio(resposta, esperado):
    assert AM.resposta_da_coluna("c", resposta) == esperado


# ---------------------------------------------------------------- simulados
def _instr():
    return Instrucoes("m1", "s", "u", {})


def test_simulado_de_coluna_devolve_evidencia_literal():
    from dominio import matriz as DM
    res = PreenchedorMatrizSimulado().preencher(_instr(), {"coluna_id": "objetivo", "rotulo": "Objetivo"}, PAGS)
    assert res.chamada.sucesso and res.chamada.operacao == "preencher_matriz"
    cel, _ = DM.validar_resposta_matriz([{"id": "objetivo"}], dict(PAGS), AM.resposta_da_coluna("objetivo", res.texto_resposta))
    assert cel[0]["valido"] and cel[0]["evidencia_confere"] and cel[0]["valor"] == "Simulado: Objetivo" and cel[0]["pagina"] == 1
    assert POR_PORTA["preenchedor_matriz"] is PreenchedorMatrizSimulado and POR_PORTA["leitor_pdf"] is LeitorPdfSimulado


def test_simulado_sem_texto_responde_nao_informado():
    res = PreenchedorMatrizSimulado().preencher(_instr(), {"coluna_id": "x", "rotulo": "X"}, [(1, " ")])
    assert json.loads(res.texto_resposta) == {"valor": "", "evidencia": "", "pagina": 0}


@pytest.mark.parametrize("opcao, erro, cota", [({"falhar": True}, "http_500", None), ({"cota_diaria": True}, "http_429", True)])
def test_simulado_falhas_sob_comando(opcao, erro, cota):
    res = PreenchedorMatrizSimulado(**opcao).preencher(_instr(), {"coluna_id": "x", "rotulo": "X"}, PAGS)
    assert res.chamada.erro == erro and res.chamada.extras.get("cota_diaria_esgotada") is cota


def test_leitor_pdf_simulado():
    paginas, reg = LeitorPdfSimulado().ler(b"%PDF-qualquer")
    assert LeitorPdfSimulado.nome == "simulado" and reg.sucesso and reg.operacao == "ler_pdf"
    assert paginas == [(1, "Texto simulado da página 1."), (2, "Texto simulado da página 2.")]


# ---------------------------------------------------------------- adaptadores Gemini
def test_registros():
    from adaptadores.preenchedor_matriz_anthropic import PreenchedorMatrizAnthropic
    assert REGISTROS["preenchedor_matriz"] == {"gemini": PG.PreenchedorMatrizGemini, "anthropic": PreenchedorMatrizAnthropic}
    from adaptadores.leitor_pdf_anthropic import LeitorPdfAnthropic
    assert REGISTROS["leitor_pdf"] == {"gemini": LG.LeitorPdfGemini, "anthropic": LeitorPdfAnthropic}
    assert issubclass(PG.PreenchedorMatrizGemini, TriadorEscopoGemini) and issubclass(LG.LeitorPdfGemini, TriadorEscopoGemini)


def test_preenchedor_reaproveita_a_chamada_da_triagem(monkeypatch):
    vistos = []

    def triar(self, itens, instr):
        vistos.append((itens, instr))
        reg = RegistroChamada(provedor=self.nome, operacao="triar_escopo", requisitado_em="t",
                              parametros={"modelo": "m", "prompt_versao": instr.versao, "n_itens": 0, "itens": [], "x": 1})
        return ResultadoTriagemLote('{"valor": ""}', reg)
    monkeypatch.setattr(TriadorEscopoGemini, "triar", triar)
    res = PG.PreenchedorMatrizGemini(chave="k", modelo="m").preencher(_instr(), {"coluna_id": "metodo"}, [(1, "a"), (3, "b")])
    assert vistos == [([], _instr())] and res.texto_resposta == '{"valor": ""}'
    assert res.chamada.operacao == "preencher_matriz"
    assert res.chamada.parametros == {"modelo": "m", "prompt_versao": "m1", "x": 1, "coluna": "metodo", "paginas": [1, 3]}


def _resposta_gemini(texto, cache=None):
    uso = {"promptTokenCount": 1000, "candidatesTokenCount": 200, "totalTokenCount": 1200}
    if cache is not None:
        uso["cachedContentTokenCount"] = cache
    return json.dumps({"candidates": [{"content": {"parts": [{"text": texto}]}, "finishReason": "STOP"}], "usageMetadata": uso,
                       "responseId": "r1"})


class _Resp:
    def __init__(self, texto, status=200):
        self.text, self.content, self.status_code = texto, texto.encode(), status


def _chamar_falso(registro, texto, status=200, erro=None):
    def chamar(metodo, url, json_body=None, timeout=None, headers=None, nao_repetir=None):
        registro.append({"url": url, "corpo": json_body, "headers": headers})
        return {"resp": _Resp(texto, status), "http_status": status, "latencia_ms": 5, "tentativas": 1, "erro": erro}
    return chamar


_LEITURA = {"versao": CM.PROMPT_LEITURA_PDF_VERSAO, "instrucao": CM.INSTRUCAO_LEITURA_PDF, "esquema": CM.ESQUEMA_LEITURA_PDF}


def test_instrucao_de_leitura_exata():
    assert CM.INSTRUCAO_LEITURA_PDF == (
        "Transcreva o texto de cada página deste PDF, na ordem, sem resumir, traduzir nem corrigir. Responda só com JSON no "
        "formato {\"paginas\": [{\"numero\": N, \"texto\": \"...\"}]}, uma entrada por página, numerada pela posição da página no "
        "arquivo a partir de 1; uma página sem texto tem texto vazio.")


def test_leitor_pdf_envia_o_pdf_e_devolve_paginas(monkeypatch):
    pedidos = []
    texto = json.dumps({"paginas": [{"numero": 2, "texto": "Dois"}, {"numero": 1, "texto": "Um"}]})
    monkeypatch.setattr(LG, "chamar", _chamar_falso(pedidos, _resposta_gemini(texto, cache=0)))
    leitor = LG.LeitorPdfGemini(chave="SEGREDO", modelo="m", preco_entrada_por_m=0.3, preco_saida_por_m=2.5,
                                formato_esquema="responseFormat", **_LEITURA)
    paginas, reg = leitor.ler(b"%PDF-1.4 conteudo")
    assert LG.LeitorPdfGemini.nome_leitor == "gemini_pdf" and leitor.nome == "gemini_pdf"
    assert paginas == [(1, "Um"), (2, "Dois")] and reg.sucesso and reg.operacao == "ler_pdf"
    partes = pedidos[0]["corpo"]["contents"][0]["parts"]
    assert partes[1] == {"text": CM.INSTRUCAO_LEITURA_PDF}
    parte = partes[0]
    assert parte == {"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(b"%PDF-1.4 conteudo").decode()}}
    assert pedidos[0]["headers"]["x-goog-api-key"] == "SEGREDO" and "SEGREDO" not in json.dumps(reg.parametros)
    assert reg.parametros["prompt_versao"] == "l1" and reg.parametros["pdf_sha256"]
    assert reg.tokens_entrada == 1000 and reg.tokens_saida == 200 and reg.custo_usd == pytest.approx((1000 * 0.3 + 200 * 2.5) / 1e6)
    assert reg.raw_ext == "json"


@pytest.mark.parametrize("texto, erro", [
    ("não é json", "resposta_json_invalida"),
    (json.dumps({"paginas": [{"numero": 0, "texto": "x"}]}), "resposta_json_invalida"),
    (json.dumps({"paginas": [{"numero": 1, "texto": "a"}, {"numero": 1, "texto": "b"}]}), "resposta_json_invalida"),
    (json.dumps({"paginas": []}), None),
    (json.dumps({"paginas": "x"}), "resposta_json_invalida"),
    (json.dumps({}), "resposta_json_invalida"),
    (json.dumps([]), "resposta_json_invalida"),
    (json.dumps({"paginas": [1]}), "resposta_json_invalida"),
    (json.dumps({"paginas": [{"numero": 1}]}), "resposta_json_invalida"),
    (json.dumps({"paginas": [{"texto": "a"}]}), "resposta_json_invalida"),
    (json.dumps({"paginas": [{"numero": True, "texto": "a"}]}), "resposta_json_invalida"),
    (json.dumps({"paginas": [{"numero": "1", "texto": "a"}]}), "resposta_json_invalida"),
    (json.dumps({"paginas": [{"numero": 1.0, "texto": "a"}]}), "resposta_json_invalida"),
    (json.dumps({"paginas": [{"numero": 1, "texto": 5}]}), "resposta_json_invalida"),
    (json.dumps({"paginas": [{"numero": -1, "texto": "a"}]}), "resposta_json_invalida"),
])
def test_leitor_pdf_resposta_invalida_vira_falha(monkeypatch, texto, erro):
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], _resposta_gemini(texto)))
    paginas, reg = LG.LeitorPdfGemini(chave="k", modelo="m", **_LEITURA).ler(b"%PDF-x")
    assert reg.erro == erro and (paginas is None if erro else paginas == [])


def test_leitor_pdf_erro_http_nao_levanta(monkeypatch):
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], "{}", status=500, erro="http_500"))
    paginas, reg = LG.LeitorPdfGemini(chave="k", modelo="m", **_LEITURA).ler(b"%PDF-x")
    assert paginas is None and reg.erro == "http_500"


def test_tokens_em_cache_ficam_nos_extras(monkeypatch):
    def triar(self, itens, instr):
        reg = RegistroChamada(provedor=self.nome, operacao="triar_escopo", requisitado_em="t", parametros={},
                              extras={"tokens_cache": 900})
        return ResultadoTriagemLote('{"valor": ""}', reg)
    monkeypatch.setattr(TriadorEscopoGemini, "triar", triar)
    res = PG.PreenchedorMatrizGemini(chave="k", modelo="m").preencher(_instr(), {"coluna_id": "c"}, [])
    assert res.chamada.extras["tokens_cache"] == 900


# ---------------------------------------------------------------- a etapa de preenchimento
@pytest.fixture
def amb(tmp_path):
    repo = RepositorioSQLite(tmp_path / "b.db")
    for i in (1, 2, 3, 4):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}")
    repo.conn.commit()
    repo.garantir_colunas_fixas(COLS)
    for i in (1, 2, 4):
        repo.salvar_documento_artigo(i, "pdf", "envio", f"a{i}", f"s{i}", PAGS, "pypdf")
    run = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    yield repo, BrutoLocal(tmp_path / "raw"), run
    repo.conn.close()


CONFIG = {"versao": "m1", "sistema": "S", "esquema": {"e": 1}, "limite_caracteres": 150_000}


class Falso:
    nome = "falso"

    def __init__(self, erro=None, custo=0.0, cota=False, texto=None):
        self.erro, self.custo, self.cota, self.texto, self.pedidos = erro, custo, cota, texto, []

    def preencher(self, instr, coluna, paginas):
        self.pedidos.append((instr, coluna["coluna_id"], paginas))
        texto = self.texto if self.texto is not None else PreenchedorMatrizSimulado().preencher(instr, coluna, paginas).texto_resposta
        reg = RegistroChamada(provedor="falso", operacao="preencher_matriz", parametros={}, requisitado_em="t",
                              erro=self.erro, custo_usd=self.custo, raw=b"{}")
        if self.cota:
            reg.extras["cota_diaria_esgotada"] = True
        return ResultadoTriagemLote(texto, reg)


def _p(repo, bruto, run, f, ids, **k):
    return AM.preencher(repo, bruto, f, run, ids, repo.colunas_matriz(), CONFIG, dormir=lambda s: None, **k)


def _ch(repo):
    return [dict(x) for x in repo.conn.execute("SELECT etapa, alvo_id, sucesso, erro FROM chamadas ORDER BY chamada_id")]


def test_uma_chamada_por_coluna_e_uma_celula_por_chamada(amb):
    repo, bruto, run = amb
    f = Falso()
    r = _p(repo, bruto, run, f, [1, 3, 2])
    assert r == [{"artigo_id": 1, "situacao": "preenchido", "gravadas": 2, "invalidas": 0, "falhas": 0},
                 {"artigo_id": 3, "situacao": "sem_documento"},
                 {"artigo_id": 2, "situacao": "preenchido", "gravadas": 2, "invalidas": 0, "falhas": 0}]
    assert [p[1] for p in f.pedidos] == ["objetivo", "metodo", "objetivo", "metodo"]
    assert [(c["etapa"], c["alvo_id"], c["sucesso"]) for c in _ch(repo)] == [("matriz_preencher", "1", 1)] * 2 + [("matriz_preencher", "2", 1)] * 2
    cel = repo.celulas_matriz([1])
    assert len({c["chamada_id"] for c in cel}) == 2 and all(c["estado"] == "ia" and c["prompt_versao"] == "m1" for c in cel)
    instr = f.pedidos[0][0]
    texto = "[página 1]\n" + PAGS[0][1] + "\n\n[página 3]\n" + PAGS[2][1] + "\n"
    assert (instr.versao, instr.sistema, instr.esquema) == ("m1", "S", {"e": 1})
    assert instr.usuario == AM.mensagem_coluna("Artigo 1", texto, repo.colunas_matriz()[0])
    assert f.pedidos[0][2] == [(1, PAGS[0][1]), (3, PAGS[2][1])]


def test_resposta_invalida_e_falha_da_coluna_e_nao_grava(amb):
    repo, bruto, run = amb
    r = _p(repo, bruto, run, Falso(texto="isto não é json"), [1])
    assert r == [{"artigo_id": 1, "situacao": "preenchido", "gravadas": 0, "invalidas": 0, "falhas": 2}]
    assert [(c["sucesso"], c["erro"]) for c in _ch(repo)] == [(0, "resposta_json_invalida")] * 2 and repo.celulas_matriz([1]) == []


def test_celula_com_problema_e_gravada_e_contada(amb):
    repo, bruto, run = amb
    r = _p(repo, bruto, run, Falso(texto='{"valor": "A", "evidencia": "inventado", "pagina": 1}'), [1])
    assert r[0]["gravadas"] == 2 and r[0]["invalidas"] == 2
    assert repo.celulas_matriz([1])[0]["problemas"] == ["evidencia_nao_literal"]


def test_pagina_fora_das_enviadas_e_invalida(amb):
    repo, bruto, run = amb
    lim = len("[página 1]\n" + PAGS[0][1] + "\n")
    f = Falso(texto='{"valor": "A", "evidencia": "Usamos entrevistas", "pagina": 3}')
    AM.preencher(repo, bruto, f, run, [1], repo.colunas_matriz(), {**CONFIG, "limite_caracteres": lim}, dormir=lambda s: None)
    assert f.pedidos[0][2] == [(1, PAGS[0][1])] and repo.celulas_matriz([1])[0]["problemas"] == ["pagina_invalida"]


def test_retomada_e_refazer(amb):
    repo, bruto, run = amb
    _p(repo, bruto, run, Falso(), [1])
    f = Falso()
    assert _p(repo, bruto, run, f, [1]) == [{"artigo_id": 1, "situacao": "ja_preenchido"}] and f.pedidos == []
    run2 = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    assert _p(repo, bruto, run2, f, [1]) == [{"artigo_id": 1, "situacao": "ja_preenchido"}] and f.pedidos == []
    assert _p(repo, bruto, run2, f, [1], refazer=True)[0]["gravadas"] == 2 and len(f.pedidos) == 2       # nova chamada: nova proveniência
    assert _p(repo, bruto, run2, f, [1], refazer=True) == [{"artigo_id": 1, "situacao": "ja_preenchido"}]


def test_coluna_ja_chamada_na_mesma_execucao_nao_repete(amb):
    repo, bruto, run = amb
    f = Falso(texto="ruim")
    _p(repo, bruto, run, f, [1])
    _p(repo, bruto, run, Falso(), [1])
    assert len(_ch(repo)) == 4                                   # as falhas não contam como feitas: a retomada repete


def test_so_colunas_pendentes_e_decisao_humana_preservada(amb):
    repo, bruto, run = amb
    _p(repo, bruto, run, Falso(), [1])
    cid = repo.celulas_matriz([1])[0]["celula_id"]
    repo.revisar_celula_matriz(cid, "editar", "Humano", "ana")
    repo.criar_coluna_matriz("lacunas", "Lacunas", "Quais lacunas?", "ana")
    run2 = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    f = Falso()
    _p(repo, bruto, run2, f, [1])
    assert [p[1] for p in f.pedidos] == ["lacunas"]
    f2 = Falso()
    run3 = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    _p(repo, bruto, run3, f2, [1], refazer=True)
    assert [p[1] for p in f2.pedidos] == ["metodo", "lacunas"] and repo.celulas_matriz([1])[0]["valor"] == "Humano"


def test_sem_colunas_nao_chama(amb):
    repo, bruto, run = amb
    f = Falso()
    assert AM.preencher(repo, bruto, f, run, [1], [], CONFIG, dormir=lambda s: None) == [{"artigo_id": 1, "situacao": "ja_preenchido"}]


def test_falha_da_chamada_fica_registrada(amb):
    repo, bruto, run = amb
    r = _p(repo, bruto, run, Falso(erro="http_500"), [1])
    assert r[0]["falhas"] == 2 and r[0]["gravadas"] == 0 and [c["erro"] for c in _ch(repo)] == ["http_500", "http_500"]


def test_cota_diaria_registra_e_para(amb):
    repo, bruto, run = amb
    f = Falso(erro="http_429", cota=True)
    with pytest.raises(CotaDiariaEsgotada):
        _p(repo, bruto, run, f, [1, 2])
    assert len(f.pedidos) == 1 and len(_ch(repo)) == 1


def test_teto_de_custo_para_antes_da_proxima_chamada(amb):
    repo, bruto, run = amb
    f = Falso(custo=0.3)
    r = _p(repo, bruto, run, f, [1, 3, 2, 4], max_custo_usd=0.5)
    assert len(f.pedidos) == 2
    assert r == [{"artigo_id": 1, "situacao": "preenchido", "gravadas": 2, "invalidas": 0, "falhas": 0},
                 {"artigo_id": 3, "situacao": "parou_por_custo"}, {"artigo_id": 2, "situacao": "parou_por_custo"},
                 {"artigo_id": 4, "situacao": "parou_por_custo"}]


def test_teto_no_meio_do_artigo_grava_o_que_ja_foi_feito(amb):
    repo, bruto, run = amb
    f = Falso(custo=0.6)
    r = _p(repo, bruto, run, f, [1, 2], max_custo_usd=0.5)
    assert r == [{"artigo_id": 1, "situacao": "parou_por_custo", "gravadas": 1, "invalidas": 0, "falhas": 0},
                 {"artigo_id": 2, "situacao": "parou_por_custo"}]
    assert len(repo.celulas_matriz([1])) == 1


def test_pausa_depois_de_cada_chamada(amb):
    repo, bruto, run = amb
    pausas = []
    AM.preencher(repo, bruto, Falso(), run, [3, 1], repo.colunas_matriz(), CONFIG, pausa=0.7, dormir=pausas.append)
    assert pausas == [0.7, 0.7]


def test_falha_ao_gravar_registra_a_chamada_como_falha(amb, monkeypatch):
    repo, bruto, run = amb

    def explode(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(repo, "salvar_celulas_matriz", explode)
    with pytest.raises(RuntimeError):
        _p(repo, bruto, run, Falso(), [1])
    ch = _ch(repo)
    assert len(ch) == 1 and ch[0]["sucesso"] == 0 and ch[0]["erro"].startswith("falha_ao_gravar")


def test_chave_por_coluna(amb):
    from dominio.servicos import hash_chave
    repo, bruto, run = amb
    _p(repo, bruto, run, Falso(), [1])
    chaves = [x[0] for x in repo.conn.execute("SELECT chave_idempotencia FROM chamadas ORDER BY chamada_id")]
    sha = repo.documento_do_artigo(1)["raw_sha256"]
    assert chaves == [hash_chave(AM.ETAPA_PREENCHER, "falso", "m1", 1, sha, c) for c in ("objetivo", "metodo")]


# ---------------------------------------------------------------- comandos (recusas que não abrem banco nem rede)
def _cli(*args):
    r = subprocess.run([sys.executable, "main.py", *args], cwd=RAIZ, capture_output=True, text=True, timeout=120,
                       env={"PYTHON_DOTENV_DISABLED": "1", "PATH": "/usr/bin:/bin"})
    return r.returncode, r.stdout + r.stderr


@pytest.mark.parametrize("args, mensagem", [
    (["matriz-buscar-documentos", "--simulado"], "Informe --limite ou --ids: a busca de documentos acessa a internet."),
    (["matriz-preencher", "--simulado"], "Informe --limite ou --ids: o preenchimento chama o modelo de linguagem, que é pago."),
    (["matriz-enviar-pdf", "--artigo", "1", "--arquivo", "/nao/existe.pdf"], "Arquivo não encontrado: /nao/existe.pdf"),
])
def test_comandos_recusam_antes_de_abrir_o_banco(args, mensagem):
    codigo, saida = _cli(*args)
    assert codigo == 1 and mensagem in saida


@pytest.mark.parametrize("args", [
    ["matriz-buscar-documentos", "--ids", "1,x"], ["matriz-buscar-documentos", "--ids", "1,"], ["matriz-preencher", "--ids", ""],
    ["matriz-preencher", "--ids", "0"], ["matriz-preencher", "--ids", "99999999999999999999"],
    ["matriz-preencher", "--limite", "0"], ["matriz-preencher", "--limite", "2", "--ids", "1"],
    ["matriz-preencher", "--limite", "2", "--max-custo", "0"], ["matriz-preencher", "--limite", "2", "--max-custo", "nan"],
    ["matriz-preencher", "--limite", "2", "--max-custo", "-1"], ["matriz-buscar-documentos", "--limite", "2", "--pausa", "-1"],
    ["matriz-enviar-pdf", "--artigo", "0", "--arquivo", "x.pdf"],
])
def test_argumentos_invalidos_sao_recusados_pelo_parser(args):
    codigo, _ = _cli(*args, "--simulado")
    assert codigo == 2


def test_ids_aceitam_espacos_e_repetidos():
    import main
    assert main._ids(" 3, 1 ,3") == [3, 1]


# ---------------------------------------------------------------- casos de borda adicionais
def test_simulado_registra_o_custo_por_chamada():
    res = PreenchedorMatrizSimulado(custo_por_chamada=0.25).preencher(_instr(), {"coluna_id": "x", "rotulo": "X"}, PAGS)
    assert res.chamada.custo_usd == 0.25


def test_leitor_pdf_registro_completo_sem_o_pdf_no_bruto(monkeypatch):
    resposta = _resposta_gemini(json.dumps({"paginas": [{"numero": 1, "texto": "Um"}]}))
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], resposta))
    paginas, reg = LG.LeitorPdfGemini(chave="k", modelo="m", **_LEITURA).ler(b"%PDF-1.4 conteudo secreto")
    assert set(reg.parametros) == {"modelo", "temperatura", "max_tokens_saida", "formato_esquema", "prompt_versao", "pdf_sha256",
                                   "pdf_bytes"}
    assert reg.parametros["pdf_bytes"] == len(b"%PDF-1.4 conteudo secreto")
    assert reg.raw == resposta.encode() and b"%PDF" not in reg.raw


def test_leitor_pdf_cota_diaria(monkeypatch):
    corpo = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota exceeded per day",
                                  "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel"}]}]}})
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], corpo, status=429, erro="http_429"))
    paginas, reg = LG.LeitorPdfGemini(chave="k", modelo="m", **_LEITURA).ler(b"%PDF-x")
    assert paginas is None and reg.erro == "http_429" and reg.extras.get("cota_diaria_esgotada") is True


def test_leitor_pdf_resposta_cortada(monkeypatch):
    resp = json.dumps({"candidates": [{"content": {"parts": [{"text": '{"paginas": [{"numero": 1, "te'}]}, "finishReason": "MAX_TOKENS"}],
                       "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 65536}})
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], resp))
    paginas, reg = LG.LeitorPdfGemini(chave="k", modelo="m", **_LEITURA).ler(b"%PDF-x")
    assert paginas is None and reg.erro.startswith("resposta_truncada")


@pytest.mark.parametrize("pausa", ["nan", "inf"])
def test_pausa_nao_finita_e_recusada(pausa):
    codigo, _ = _cli("matriz-buscar-documentos", "--limite", "2", "--pausa", pausa, "--simulado")
    assert codigo == 2


def test_leitor_pdf_sem_candidatos(monkeypatch):
    resp = json.dumps({"promptFeedback": {"blockReason": "SAFETY"}, "usageMetadata": {"promptTokenCount": 10}})
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], resp))
    paginas, reg = LG.LeitorPdfGemini(chave="k", modelo="m", **_LEITURA).ler(b"%PDF-x")
    assert paginas is None and reg.erro.startswith("sem_candidatos")


def test_banco_com_as_cinco_colunas_antigas_recebe_conclusoes_antes_de_limitacoes(tmp_path):
    """Um banco preenchido com as cinco colunas fixas antigas ganha Conclusões; a ordem exibida continua com Limitações no fim."""
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    repo = RepositorioSQLite(tmp_path / "b.db")
    antigas = [c for c in CM.COLUNAS_FIXAS if c["id"] != "conclusoes"]
    repo.garantir_colunas_fixas(antigas)
    assert repo.garantir_colunas_fixas(list(CM.COLUNAS_FIXAS)) == 1
    assert [c["coluna_id"] for c in repo.colunas_matriz()] == ["objetivo", "metodo", "amostra", "resultados", "conclusoes", "limitacoes"]
    repo.conn.close()
