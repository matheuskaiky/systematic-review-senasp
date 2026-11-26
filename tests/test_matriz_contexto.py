"""Matriz de revisão, segunda rodada (medida no piloto real de 25/11/2026):
- a evidência citada pelo modelo é conferida também numa forma compacta (sem espaços, pontuação nem hífens), porque o texto
  extraído de um PDF traz quebras de linha e hifenização que o modelo não reproduz;
- o artigo vai uma vez para um contexto em cache do provedor e cada coluna é uma pergunta curta sobre esse contexto (o
  piloto mostrou que o cache implícito não ocorre; o explícito cobra o artigo a um décimo do preço em cada coluna);
- o prompt m2 pede valor e evidência vazios, sem explicação, quando o texto não traz a informação."""
import json

import pytest

from adaptadores import preenchedor_matriz_gemini as PG
from adaptadores.bruto_local import BrutoLocal
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores.simulados import PreenchedorMatrizSimulado
from aplicacao import matriz as AM
from config import matriz as CM
from dominio import matriz as DM
from dominio import servicos_painel
from dominio.modelos import Instrucoes, RegistroChamada, ResultadoTriagemLote

PAGINA_PDF = ("O estudo efetuado com base na jurisprudên-\ncia dos Tribunais de Minas Gerais e São Paulo sobre a utilização "
              "da prova em ví deo concluiu que um percentual")
CITADO = "estudo efetuado com base na jurisprudência dos Tribunais de Minas Gerais e São Paulo sobre a utilização da prova em vídeo"


# ---------------------------------------------------------------- evidência compacta
@pytest.mark.parametrize("evidencia, texto, esperado", [
    (CITADO, PAGINA_PDF, True),
    ("jurisprudência dos Tribunais", PAGINA_PDF, True),                       # já confere pela regra estrita
    ("prova em vídeo concluiu", PAGINA_PDF, True),
    ("Tribunais de Minas Gerais e São", "Tribunais deMinas Gerais e São", True),
    ("Tribunais de Minas", "Tribunais deMinas", False),                         # compacto com 16 caracteres
    ("abc", "a b c", False),                                                 # compacto curto demais (< 20)
    ("a" * 19, "a " * 19, False),
    ("a" * 20, "a " * 20, True),
    ("frase que não está no texto da página", PAGINA_PDF, False),
    ("", PAGINA_PDF, False),
    ("!!!", PAGINA_PDF, False),
    (CITADO, "", False),
])
def test_evidencia_confere_matriz(evidencia, texto, esperado):
    assert DM.evidencia_confere_matriz(evidencia, texto) is esperado


def test_compactar_e_limite():
    assert DM.compactar("Jurisprudên-\ncia, São  Paulo!") == "jurisprudenciasaopaulo"
    assert DM.MIN_CARACTERES_COMPACTO == 20


def test_validar_resposta_usa_a_conferencia_da_matriz(monkeypatch):
    chamadas = []
    monkeypatch.setattr(DM, "evidencia_confere_matriz", lambda e, t: chamadas.append((e, t)) or True)
    r = json.dumps({"celulas": [{"coluna": "c", "valor": "A", "evidencia": "qualquer trecho citado pelo modelo", "pagina": 1}]})
    cel, _ = DM.validar_resposta_matriz([{"id": "c"}], {1: "texto"}, r)
    assert chamadas == [("qualquer trecho citado pelo modelo", "texto")] and cel[0]["evidencia_confere"] is True and cel[0]["valido"] is True


def test_validar_resposta_aceita_a_evidencia_com_artefato_de_pdf():
    r = json.dumps({"celulas": [{"coluna": "c", "valor": "A", "evidencia": CITADO, "pagina": 1}]})
    cel, _ = DM.validar_resposta_matriz([{"id": "c"}], {1: PAGINA_PDF}, r)
    assert cel[0]["valido"] is True and cel[0]["evidencia_confere"] is True


@pytest.mark.parametrize("evidencia, esperado", [
    ("jurisprudên-\ncia dos Tribunais", (30, 60)),
    (CITADO, (2, len(PAGINA_PDF) - len(" concluiu que um percentual"))),
    ("frase que não está no texto da página", None),
    ("", None),
])
def test_localizar_evidencia_matriz(evidencia, esperado):
    assert DM.localizar_evidencia_matriz(evidencia, PAGINA_PDF) == esperado


def test_localizar_tenta_primeiro_a_regra_do_painel(monkeypatch):
    monkeypatch.setattr(servicos_painel, "localizar_evidencia", lambda e, t: (1, 2))
    assert DM.localizar_evidencia_matriz("qualquer coisa", "texto") == (1, 2)


# ---------------------------------------------------------------- prompt m2
def test_prompt_pede_vazio_sem_explicar():
    assert CM.PROMPT_MATRIZ_VERSAO == "m3"
    assert CM.SISTEMA.endswith("Se o texto não traz a informação, devolva valor e evidencia vazios e pagina 0, sem explicar a "
                               "ausência; nunca invente nem complete com conhecimento próprio.")
    assert CM.TTL_CONTEXTO_SEGUNDOS == 600 and CM.PRECO_CACHE_POR_M == 0.03


def test_mensagens_com_e_sem_contexto():
    col = {"coluna_id": "objetivo", "rotulo": "Objetivo", "instrucao": "Qual o objetivo?"}
    assert AM.mensagem_artigo("T", "[página 1]\nX\n") == "Artigo: T\n\nTexto do artigo:\n[página 1]\nX"
    assert AM.mensagem_pergunta(col) == "Coluna: Objetivo\nInstrução: Qual o objetivo?"
    assert AM.mensagem_coluna("T", "[página 1]\nX\n", col) == AM.mensagem_artigo("T", "[página 1]\nX\n") + "\n\n" + AM.mensagem_pergunta(col)


# ---------------------------------------------------------------- adaptador Gemini com contexto em cache
class _Resp:
    def __init__(self, texto, status=200):
        self.text, self.content, self.status_code = texto, texto.encode(), status


def _falso(registro, respostas):
    def chamar(metodo, url, json_body=None, timeout=None, headers=None, nao_repetir=None):
        registro.append({"metodo": metodo, "url": url, "corpo": json_body, "headers": headers})
        texto, status, erro = respostas.pop(0)
        return {"resp": _Resp(texto, status), "http_status": status, "latencia_ms": 3, "tentativas": 1, "erro": erro}
    return chamar


def _adaptador(**k):
    return PG.PreenchedorMatrizGemini(chave="SEGREDO", modelo="m", preco_entrada_por_m=0.3, preco_saida_por_m=2.5,
                                      formato_esquema="responseFormat", preco_cache_por_m=0.03, ttl_contexto=600, **k)


def test_criar_contexto(monkeypatch):
    pedidos = []
    monkeypatch.setattr(PG, "chamar", _falso(pedidos, [(json.dumps({"name": "cachedContents/abc", "usageMetadata": {"totalTokenCount": 20000}}), 200, None)]))
    nome, reg = _adaptador().criar_contexto("SISTEMA", "ARTIGO")
    assert nome == "cachedContents/abc" and reg.sucesso and reg.operacao == "criar_contexto"
    p = pedidos[0]
    assert (p["metodo"], p["url"]) == ("POST", "https://generativelanguage.googleapis.com/v1beta/cachedContents")
    assert p["corpo"] == {"model": "models/m", "systemInstruction": {"parts": [{"text": "SISTEMA"}]},
                          "contents": [{"role": "user", "parts": [{"text": "ARTIGO"}]}], "ttl": "600s"}
    assert p["headers"]["x-goog-api-key"] == "SEGREDO" and "SEGREDO" not in json.dumps(reg.parametros)
    assert reg.tokens_entrada == 20000 and reg.custo_usd == pytest.approx(20000 * 0.3 / 1e6)
    assert reg.extras["tokens_contexto"] == 20000 and reg.extras["ttl_segundos"] == 600


@pytest.mark.parametrize("texto, status, erro", [("{}", 400, "http_400"), ("não é json", 200, None), (json.dumps({"x": 1}), 200, None)])
def test_criar_contexto_que_falha(monkeypatch, texto, status, erro):
    monkeypatch.setattr(PG, "chamar", _falso([], [(texto, status, erro)]))
    nome, reg = _adaptador().criar_contexto("S", "A")
    assert nome is None and not reg.sucesso


def _gerado(texto, prompt, cache, saida=40):
    return json.dumps({"candidates": [{"content": {"parts": [{"text": texto}]}, "finishReason": "STOP"}],
                       "usageMetadata": {"promptTokenCount": prompt, "candidatesTokenCount": saida, "cachedContentTokenCount": cache}})


def test_preencher_com_contexto_usa_o_cache_e_cobra_o_preco_de_cache(monkeypatch):
    pedidos = []
    monkeypatch.setattr(PG, "chamar", _falso(pedidos, [(_gerado('{"valor": ""}', 20050, 20000), 200, None)]))
    instr = Instrucoes("m2", "SISTEMA", "Coluna: X\nInstrução: y", {"type": "object"})
    res = _adaptador().preencher(instr, {"coluna_id": "x"}, [(1, "a")], contexto="cachedContents/abc")
    corpo = pedidos[0]["corpo"]
    assert corpo["cachedContent"] == "cachedContents/abc" and "systemInstruction" not in corpo
    assert corpo["contents"] == [{"role": "user", "parts": [{"text": "Coluna: X\nInstrução: y"}]}]
    assert res.texto_resposta == '{"valor": ""}' and res.chamada.operacao == "preencher_matriz"
    assert res.chamada.extras["tokens_cache"] == 20000
    assert res.chamada.custo_usd == pytest.approx((50 * 0.3 + 20000 * 0.03 + 40 * 2.5) / 1e6)
    assert res.chamada.parametros["contexto"] == "cachedContents/abc" and res.chamada.parametros["coluna"] == "x"


def test_preencher_sem_contexto_continua_como_antes(monkeypatch):
    vistos = []

    def triar(self, itens, instr):
        vistos.append(instr)
        return ResultadoTriagemLote('{"valor": ""}', RegistroChamada(provedor="g", operacao="triar_escopo", parametros={},
                                                                     requisitado_em="t"))
    monkeypatch.setattr(PG.TriadorEscopoGemini, "triar", triar)
    _adaptador().preencher(Instrucoes("m2", "S", "U", {}), {"coluna_id": "x"}, [])
    assert len(vistos) == 1


def test_apagar_contexto_nunca_levanta(monkeypatch):
    pedidos = []
    monkeypatch.setattr(PG, "chamar", _falso(pedidos, [("{}", 500, "http_500")]))
    assert _adaptador().apagar_contexto("cachedContents/abc") is None
    assert (pedidos[0]["metodo"], pedidos[0]["url"]) == ("DELETE", "https://generativelanguage.googleapis.com/v1beta/cachedContents/abc")
    _adaptador().apagar_contexto(None)                                       # nada a apagar: nenhuma chamada
    assert len(pedidos) == 1


# ---------------------------------------------------------------- etapa com contexto
@pytest.fixture
def amb(tmp_path):
    repo = RepositorioSQLite(tmp_path / "b.db")
    for i in (1, 2):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}")
    repo.conn.commit()
    repo.garantir_colunas_fixas([{"id": "objetivo", "rotulo": "Objetivo", "instrucao": "Qual?"},
                                 {"id": "metodo", "rotulo": "Método", "instrucao": "Como?"}])
    for i in (1, 2):
        repo.salvar_documento_artigo(i, "pdf", "envio", f"a{i}", f"s{i}", [(1, "Este estudo analisa o reconhecimento facial.")], "pypdf")
    yield repo, BrutoLocal(tmp_path / "raw"), repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    repo.conn.close()


CONFIG = {"versao": "m2", "sistema": "S", "esquema": {}, "limite_caracteres": 150_000}


class ComContexto(PreenchedorMatrizSimulado):
    nome = "comctx"

    def __init__(self, falhar_contexto=False, **k):
        super().__init__(**k)
        self.falhar_contexto, self.eventos = falhar_contexto, []

    def criar_contexto(self, sistema, texto):
        self.eventos.append(("criar", sistema, texto))
        reg = RegistroChamada(provedor="comctx", operacao="criar_contexto", parametros={}, requisitado_em="t",
                              erro="http_400" if self.falhar_contexto else None, custo_usd=0.01, raw=b"{}")
        return (None if self.falhar_contexto else f"ctx/{len(self.eventos)}"), reg

    def preencher(self, instr, coluna, paginas, contexto=None):
        self.eventos.append(("preencher", coluna["coluna_id"], contexto, instr.usuario))
        return super().preencher(instr, coluna, paginas)

    def apagar_contexto(self, nome):
        self.eventos.append(("apagar", nome))


def test_um_contexto_por_artigo_perguntas_curtas_e_apagado_no_fim(amb):
    repo, bruto, run = amb
    p = ComContexto()
    r = AM.preencher(repo, bruto, p, run, [1], repo.colunas_matriz(), CONFIG, dormir=lambda s: None)
    assert r[0]["situacao"] == "preenchido" and r[0]["gravadas"] == 2
    texto = "[página 1]\nEste estudo analisa o reconhecimento facial.\n"
    assert p.eventos == [("criar", "S", AM.mensagem_artigo("Artigo 1", texto)),
                         ("preencher", "objetivo", "ctx/1", "Coluna: Objetivo\nInstrução: Qual?"),
                         ("preencher", "metodo", "ctx/1", "Coluna: Método\nInstrução: Como?"),
                         ("apagar", "ctx/1")]
    ops = [x[0] for x in repo.conn.execute("SELECT operacao FROM chamadas ORDER BY chamada_id")]
    assert ops == ["criar_contexto", "preencher_matriz", "preencher_matriz"]


def test_contexto_que_falha_volta_para_as_chamadas_completas(amb):
    repo, bruto, run = amb
    p = ComContexto(falhar_contexto=True)
    r = AM.preencher(repo, bruto, p, run, [1], repo.colunas_matriz(), CONFIG, dormir=lambda s: None)
    assert r[0]["gravadas"] == 2
    usuarios = [e[3] for e in p.eventos if e[0] == "preencher"]
    assert all(u.startswith("Artigo: Artigo 1\n\nTexto do artigo:") for u in usuarios)
    assert [e for e in p.eventos if e[0] == "apagar"] == []
    assert [x[0] for x in repo.conn.execute("SELECT sucesso FROM chamadas ORDER BY chamada_id")] == [0, 1, 1]


def test_contexto_apagado_mesmo_quando_a_gravacao_falha(amb, monkeypatch):
    repo, bruto, run = amb
    p = ComContexto()

    def explode(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(repo, "salvar_celulas_matriz", explode)
    with pytest.raises(RuntimeError):
        AM.preencher(repo, bruto, p, run, [1], repo.colunas_matriz(), CONFIG, dormir=lambda s: None)
    assert p.eventos[-1] == ("apagar", "ctx/1")


def test_sem_colunas_pendentes_nao_cria_contexto(amb):
    repo, bruto, run = amb
    p = ComContexto()
    AM.preencher(repo, bruto, p, run, [1], repo.colunas_matriz(), CONFIG, dormir=lambda s: None)
    p2 = ComContexto()
    AM.preencher(repo, bruto, p2, run, [1], repo.colunas_matriz(), CONFIG, dormir=lambda s: None)
    assert p2.eventos == []


def test_teto_de_custo_conta_o_contexto(amb):
    repo, bruto, run = amb
    p = ComContexto(custo_por_chamada=0.0)
    r = AM.preencher(repo, bruto, p, run, [1, 2], repo.colunas_matriz(), CONFIG, dormir=lambda s: None, max_custo_usd=0.01)
    assert r[1]["situacao"] == "parou_por_custo" and [e[0] for e in p.eventos].count("criar") == 1


def test_sem_contexto_quando_desligado(amb):
    repo, bruto, run = amb
    p = ComContexto()
    AM.preencher(repo, bruto, p, run, [1], repo.colunas_matriz(), CONFIG, dormir=lambda s: None, usar_contexto=False)
    assert [e[0] for e in p.eventos] == ["preencher", "preencher"]


# ---------------------------------------------------------------- casos de borda adicionais
def test_conferencia_estrita_vem_primeiro(monkeypatch):
    from dominio import servicos
    monkeypatch.setattr(servicos, "evidencia_confere", lambda e, t: True)
    assert DM.evidencia_confere_matriz("ab", "zz") is True                 # o compacto (2 caracteres) recusaria


def test_custo_do_contexto_inclui_o_armazenamento_estimado(monkeypatch):
    monkeypatch.setattr(PG, "chamar", _falso([], [(json.dumps({"name": "cachedContents/a", "usageMetadata": {"totalTokenCount": 20000}}), 200, None)]))
    _, reg = _adaptador(preco_armazenamento_por_m_hora=1.0).criar_contexto("S", "A")
    armazenamento = 20000 * 1.0 * 600 / 3600 / 1e6
    assert reg.extras["custo_armazenamento_estimado_usd"] == pytest.approx(armazenamento)
    assert reg.custo_usd == pytest.approx(20000 * 0.3 / 1e6 + armazenamento)
    assert CM.PRECO_ARMAZENAMENTO_CACHE_POR_M_HORA == 1.00


@pytest.mark.parametrize("texto, status, erro_http, erro", [
    ("{}", 400, "http_400", "http_400"), ("não é json", 200, None, "resposta_json_invalida"),
    (json.dumps({"x": 1}), 200, None, "sem_nome_de_contexto")])
def test_erros_de_criacao_do_contexto(monkeypatch, texto, status, erro_http, erro):
    monkeypatch.setattr(PG, "chamar", _falso([], [(texto, status, erro_http)]))
    nome, reg = _adaptador().criar_contexto("S", "A")
    assert nome is None and reg.erro == erro


COTA = json.dumps({"error": {"code": 429, "message": "quota per day", "details": [{"violations": [{"quotaId": "RequestsPerDay"}]}]}})


def test_cota_diaria_ao_criar_o_contexto(monkeypatch):
    monkeypatch.setattr(PG, "chamar", _falso([], [(COTA, 429, "http_429")]))
    nome, reg = _adaptador().criar_contexto("S", "A")
    assert nome is None and reg.extras.get("cota_diaria_esgotada") is True


def test_cota_diaria_no_contexto_para_a_etapa_sem_recuo(amb):
    from dominio.erros import CotaDiariaEsgotada
    repo, bruto, run = amb

    class Cota(ComContexto):
        def criar_contexto(self, sistema, texto):
            nome, reg = super().criar_contexto(sistema, texto)
            reg.erro, reg.extras["cota_diaria_esgotada"] = "http_429", True
            return None, reg
    p = Cota()
    with pytest.raises(CotaDiariaEsgotada):
        AM.preencher(repo, bruto, p, run, [1, 2], repo.colunas_matriz(), CONFIG, dormir=lambda s: None)
    assert [e[0] for e in p.eventos] == ["criar"] and len(list(repo.conn.execute("SELECT 1 FROM chamadas"))) == 1


def test_contexto_ja_tentado_na_mesma_execucao_nao_e_recriado(amb, monkeypatch):
    repo, bruto, run = amb
    p = ComContexto()
    original = repo.salvar_celulas_matriz

    def explode(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(repo, "salvar_celulas_matriz", explode)
    with pytest.raises(RuntimeError):
        AM.preencher(repo, bruto, p, run, [1], repo.colunas_matriz(), CONFIG, dormir=lambda s: None)
    monkeypatch.setattr(repo, "salvar_celulas_matriz", original)
    p2 = ComContexto()
    AM.preencher(repo, bruto, p2, run, [1], repo.colunas_matriz(), CONFIG, dormir=lambda s: None)
    assert [e[0] for e in p2.eventos] == ["preencher", "preencher"]
    assert all(e[3].startswith("Artigo: ") for e in p2.eventos)


@pytest.mark.parametrize("resposta, status, erro_http, erro, cota", [
    (COTA, 429, "http_429", "http_429", True),
    (json.dumps({"candidates": [{"content": {"parts": [{"text": '{"valor'}]}, "finishReason": "MAX_TOKENS"}],
                 "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2048}}), 200, None, "resposta_truncada", None),
])
def test_preencher_com_contexto_erros(monkeypatch, resposta, status, erro_http, erro, cota):
    monkeypatch.setattr(PG, "chamar", _falso([], [(resposta, status, erro_http)]))
    res = _adaptador().preencher(Instrucoes("m2", "S", "Q", {}), {"coluna_id": "x"}, [], contexto="cachedContents/a")
    assert res.chamada.erro.startswith(erro) and res.chamada.extras.get("cota_diaria_esgotada") is cota


def test_custo_sem_tokens_de_cache_ou_sem_preco_de_cache(monkeypatch):
    sem_cache = json.dumps({"candidates": [{"content": {"parts": [{"text": "{}"}]}, "finishReason": "STOP"}],
                            "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 10}})
    monkeypatch.setattr(PG, "chamar", _falso([], [(sem_cache, 200, None)]))
    res = _adaptador().preencher(Instrucoes("m2", "S", "Q", {}), {"coluna_id": "x"}, [], contexto="c/a")
    assert res.chamada.extras["tokens_cache"] == 0 and res.chamada.custo_usd == pytest.approx((1000 * 0.3 + 10 * 2.5) / 1e6)
    monkeypatch.setattr(PG, "chamar", _falso([], [(_gerado("{}", 1000, 900, saida=10), 200, None)]))
    a = PG.PreenchedorMatrizGemini(chave="k", modelo="m", preco_entrada_por_m=0.3, preco_saida_por_m=2.5, preco_cache_por_m=None)
    res2 = a.preencher(Instrucoes("m2", "S", "Q", {}), {"coluna_id": "x"}, [], contexto="c/a")
    assert res2.chamada.custo_usd == pytest.approx((1000 * 0.3 + 10 * 2.5) / 1e6)


def test_saldo_esgotado_ao_criar_o_contexto(monkeypatch):
    monkeypatch.setattr(PG, "chamar", _falso([], [("{}", 402, "http_402")]))
    nome, reg = _adaptador().criar_contexto("S", "A")
    assert nome is None and reg.extras.get("cota_diaria_esgotada") is True and reg.extras.get("cota_motivo") == "saldo"


@pytest.mark.parametrize("uso", [None, {}, {"totalTokenCount": "x"}, {"totalTokenCount": -5}, {"totalTokenCount": True}])
def test_contexto_sem_contagem_de_tokens_estima_pelo_texto(monkeypatch, uso):
    corpo = {"name": "cachedContents/a"}
    if uso is not None:
        corpo["usageMetadata"] = uso
    monkeypatch.setattr(PG, "chamar", _falso([], [(json.dumps(corpo), 200, None)]))
    nome, reg = _adaptador().criar_contexto("S", "A" * 3000)
    assert nome == "cachedContents/a" and reg.extras["tokens_estimados"] is True
    assert reg.tokens_entrada == (len("S") + 3000) // 3 and reg.custo_usd > 0


def test_tokens_de_cache_maiores_que_o_prompt_sao_limitados(monkeypatch):
    monkeypatch.setattr(PG, "chamar", _falso([], [(_gerado("{}", 100, 500, saida=10), 200, None)]))
    res = _adaptador().preencher(Instrucoes("m2", "S", "Q", {}), {"coluna_id": "x"}, [], contexto="c/a")
    assert res.chamada.extras["tokens_cache"] == 100 and res.chamada.custo_usd == pytest.approx((100 * 0.03 + 10 * 2.5) / 1e6)


# ------------------------------------------------- metadados de tokens malformados nunca deixam a chamada sem custo
def _gerado_meta(meta):
    return json.dumps({"candidates": [{"content": {"parts": [{"text": '{"valor": ""}'}]}, "finishReason": "STOP"}],
                       "usageMetadata": meta})


def _falsos(monkeypatch, pedidos, respostas):
    """Troca o `chamar` do caminho com contexto e o do caminho sem contexto (herdado do triador)."""
    from adaptadores import triador_gemini as TG
    f = _falso(pedidos, respostas)
    monkeypatch.setattr(PG, "chamar", f)
    monkeypatch.setattr(TG, "chamar", f)


def _chars_enviados(corpo):
    """Soma os caracteres de todas as partes de texto do corpo enviado (instrução de sistema e conteúdos)."""
    partes = list((corpo.get("systemInstruction") or {}).get("parts", []))
    for c in corpo.get("contents", []):
        partes += c.get("parts", [])
    return sum(len(p.get("text", "")) for p in partes)


INVALIDOS = [("ausente", None), ("nulo", "null"), ("texto", '"100"'), ("bool", "true"), ("negativo", "-5"),
             ("fracao", "1.5"), ("lista", "[]"), ("objeto", "{}")]


@pytest.mark.parametrize("com_contexto", [True, False])
@pytest.mark.parametrize("caso, valor", INVALIDOS)
def test_contagem_de_entrada_invalida_estima_pelo_texto_enviado(monkeypatch, com_contexto, caso, valor):
    meta = {"candidatesTokenCount": 10}
    if com_contexto:
        meta["cachedContentTokenCount"] = 100
    if valor is not None:
        meta["promptTokenCount"] = json.loads(valor)
    pedidos = []
    _falsos(monkeypatch, pedidos, [(_gerado_meta(meta), 200, None)])
    instr = Instrucoes("m2", "SISTEMA", "Coluna: X\nInstrução: y", {"type": "object"})
    res = _adaptador().preencher(instr, {"coluna_id": "x"}, [(1, "a")], contexto="c/a" if com_contexto else None)
    reg = res.chamada
    est = _chars_enviados(pedidos[0]["corpo"]) // 3
    cache = 100 if com_contexto else 0
    assert reg.tokens_entrada == est + cache and reg.tokens_saida == 10
    assert reg.extras["tokens_estimados"] is True
    assert reg.custo_usd == pytest.approx((est * 0.3 + cache * 0.03 + 10 * 2.5) / 1e6)


@pytest.mark.parametrize("com_contexto", [True, False])
@pytest.mark.parametrize("caso, valor", INVALIDOS)
def test_contagem_de_saida_invalida_vale_o_maximo_de_saida(monkeypatch, com_contexto, caso, valor):
    meta = {"promptTokenCount": 500}
    if valor is not None:
        meta["candidatesTokenCount"] = json.loads(valor)
    _falsos(monkeypatch, [], [(_gerado_meta(meta), 200, None)])
    instr = Instrucoes("m2", "SISTEMA", "Q", {"type": "object"})
    reg = _adaptador(max_tokens_saida=777).preencher(instr, {"coluna_id": "x"}, [], contexto="c/a" if com_contexto else None).chamada
    assert reg.tokens_entrada == 500 and reg.tokens_saida == 777 and reg.extras["tokens_estimados"] is True
    assert reg.custo_usd == pytest.approx((500 * 0.3 + 777 * 2.5) / 1e6)


@pytest.mark.parametrize("com_contexto", [True, False])
def test_contagens_validas_nao_marcam_estimativa(monkeypatch, com_contexto):
    _falsos(monkeypatch, [], [(_gerado_meta({"promptTokenCount": 500, "candidatesTokenCount": 10}), 200, None)])
    reg = _adaptador().preencher(Instrucoes("m2", "S", "Q", {"type": "object"}), {"coluna_id": "x"}, [],
                                 contexto="c/a" if com_contexto else None).chamada
    assert reg.tokens_entrada == 500 and reg.tokens_saida == 10 and "tokens_estimados" not in reg.extras
    assert reg.custo_usd == pytest.approx((500 * 0.3 + 10 * 2.5) / 1e6)


@pytest.mark.parametrize("com_contexto", [True, False])
def test_resposta_http_com_erro_continua_sem_custo(monkeypatch, com_contexto):
    _falsos(monkeypatch, [], [("{}", 400, "http_400")])
    reg = _adaptador().preencher(Instrucoes("m2", "S", "Q", {"type": "object"}), {"coluna_id": "x"}, [],
                                 contexto="c/a" if com_contexto else None).chamada
    assert not reg.sucesso and reg.custo_usd is None and "tokens_estimados" not in reg.extras


@pytest.mark.parametrize("com_contexto", [True, False])
@pytest.mark.parametrize("corpo_resposta", ["não é json", "[]", "null", json.dumps({"candidates": []}),
                                            json.dumps({"candidates": [{"content": {"parts": [{"text": '{"valor": ""}'}]}}],
                                                        "usageMetadata": "x"})])
def test_resposta_200_ilegivel_ou_sem_metadados_ainda_tem_custo_estimado(monkeypatch, com_contexto, corpo_resposta):
    pedidos = []
    _falsos(monkeypatch, pedidos, [(corpo_resposta, 200, None)])
    reg = _adaptador(max_tokens_saida=777).preencher(Instrucoes("m2", "SISTEMA", "Q", {"type": "object"}), {"coluna_id": "x"},
                                                     [], contexto="c/a" if com_contexto else None).chamada
    est = _chars_enviados(pedidos[0]["corpo"]) // 3
    assert reg.tokens_entrada == est and reg.tokens_saida == 777 and reg.extras["tokens_estimados"] is True
    assert reg.custo_usd == pytest.approx((est * 0.3 + 777 * 2.5) / 1e6)
