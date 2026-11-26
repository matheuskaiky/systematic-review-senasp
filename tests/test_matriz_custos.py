"""Custos da matriz (revisão de 26/11): teto de gasto e parada na cota na busca de documentos com leitura paga de PDF,
custo estimado quando a resposta não traz o uso, contexto em cache só quando compensa e DOI do link guardado no PDF."""
import json

import pytest

from adaptadores import leitor_pdf_gemini as LG
from adaptadores import preenchedor_matriz_gemini as PG
from adaptadores.extrator_html_secoes import ExtratorHtmlSecoes
from adaptadores.extrator_paginas import ExtratorPaginas
from aplicacao import matriz as AM
from dominio.erros import CotaDiariaEsgotada
from dominio.modelos import RegistroChamada
from test_matriz_documentos import PDF, PDF_VAZIO, FetcherFalso, LeitorApiFalso, _ch, _obter, _run, amb  # noqa: F401
from test_matriz_preencher import _LEITURA, _Resp, _chamar_falso

VAZIO = (200, "application/pdf", PDF_VAZIO, False, None)


def _vazio(i):
    """PDF sem texto, com bytes diferentes por artigo (o mesmo conteúdo seria reaproveitado pelo hash)."""
    return (200, "application/pdf", PDF_VAZIO + f"\n% artigo {i}\n".encode(), False, None)


# ---------------------------------------------------------------- B2: teto de custo na busca
def test_teto_de_custo_para_a_leitura_paga(amb):
    artigos = [{"artigo_id": i, "link": f"https://x/{i}.pdf"} for i in (1, 2, 3)]
    leitor = LeitorApiFalso(paginas=[(1, "Texto transcrito.")])                # cada leitura custa 0,05
    r, f = _obter(amb, {a["link"]: _vazio(a["artigo_id"]) for a in artigos}, artigos, leitor=leitor, max_custo_usd=0.05)
    assert r == [{"artigo_id": 1, "situacao": "pdf_api"}, {"artigo_id": 2, "situacao": "parou_por_custo"},
                 {"artigo_id": 3, "situacao": "parou_por_custo"}]
    assert len(leitor.pedidos) == 1 and f.pedidos == ["https://x/1.pdf"]       # depois do teto, nada é baixado nem lido


def test_execucao_ja_acima_do_teto_nao_baixa_nada(amb):
    repo = amb[0]
    run = _run(repo)
    repo._inserir("chamadas", run_id=run, etapa="matriz_documento", provedor="x", operacao="ler_pdf", alvo_tipo="artigo",
                  alvo_id="9", parametros_json="{}", chave_idempotencia="pago", requisitado_em="t", sucesso=1, tentativas=1,
                  custo_usd=0.10)
    repo.conn.commit()
    artigos = [{"artigo_id": 1, "link": "https://x/1.pdf"}]
    f = FetcherFalso({"https://x/1.pdf": _vazio(1)})
    r = AM.obter_documentos(repo, amb[1], f, ExtratorPaginas(), ExtratorHtmlSecoes(), run, artigos,
                            leitor_api=LeitorApiFalso(paginas=[(1, "x")]), dormir=lambda s: None, max_custo_usd=0.05)
    assert r == [{"artigo_id": 1, "situacao": "parou_por_custo"}] and f.pedidos == []


def test_sem_teto_lê_todos(amb):
    artigos = [{"artigo_id": i, "link": f"https://x/{i}.pdf"} for i in (1, 2)]
    leitor = LeitorApiFalso(paginas=[(1, "Texto transcrito.")])
    r, _ = _obter(amb, {a["link"]: _vazio(a["artigo_id"]) for a in artigos}, artigos, leitor=leitor)
    assert [x["situacao"] for x in r] == ["pdf_api", "pdf_api"]


class LeitorCota(LeitorApiFalso):
    def ler(self, conteudo):
        paginas, reg = super().ler(conteudo)
        reg.erro = "http_429"
        reg.extras["cota_diaria_esgotada"] = True
        reg.extras["cota_renova_em_s"] = 60
        reg.extras["cota_motivo"] = "saldo"
        return None, reg


def test_cota_esgotada_na_leitura_para_a_busca(amb):
    artigos = [{"artigo_id": i, "link": f"https://x/{i}.pdf"} for i in (1, 2)]
    leitor = LeitorCota(paginas=[(1, "x")])
    with pytest.raises(CotaDiariaEsgotada) as exc:
        _obter(amb, {a["link"]: _vazio(a["artigo_id"]) for a in artigos}, artigos, leitor=leitor)
    e = exc.value
    assert (e.provedor, e.detalhe, e.renova_em_s, e.motivo) == ("gemini_pdf", "Os artigos restantes seguem sem documento.", 60, "saldo")
    assert len(leitor.pedidos) == 1
    assert [c["operacao"] for c in _ch(amb[0])] == ["baixar", "ler_pdf"]          # a chamada paga ficou registrada


def test_comando_de_busca_tem_teto():
    import inspect
    import main
    fonte = inspect.getsource(main.matriz_buscar_documentos)
    assert "max_custo_usd=a.max_custo if a.max_custo is not None else CM.MAX_CUSTO_PADRAO_USD" in fonte
    linha = 's.add_argument("--max-custo", type=_max_custo_positivo, help=f"teto de custo em US$ (padrão {CM.MAX_CUSTO_PADRAO_USD})")'
    assert inspect.getsource(main).count(linha) == 2                          # a mesma linha no preenchimento e na busca
    from test_matriz_preencher import _cli
    codigo, saida = _cli("matriz-buscar-documentos", "--help")
    assert codigo == 0 and "--max-custo" in saida


# ---------------------------------------------------------------- B2: custo estimado na leitura sem uso informado
def _gerado(texto, uso):
    corpo = {"candidates": [{"content": {"parts": [{"text": texto}]}, "finishReason": "STOP"}]}
    if uso is not None:
        corpo["usageMetadata"] = uso
    return json.dumps(corpo)


PAGINAS_JSON = json.dumps({"paginas": [{"numero": 1, "texto": "Um"}, {"numero": 2, "texto": "Dois"}]})


@pytest.mark.parametrize("uso", [None, {}, {"promptTokenCount": "10"}, {"candidatesTokenCount": 5}])
def test_leitura_sem_uso_tem_custo_estimado(monkeypatch, uso):
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], _gerado(PAGINAS_JSON, uso)))
    paginas, reg = LG.LeitorPdfGemini(chave="k", modelo="m", preco_entrada_por_m=0.3, preco_saida_por_m=2.5,
                                      max_tokens_saida=1000, **_LEITURA).ler(b"%PDF-1.4 conteudo")
    assert paginas == [(1, "Um"), (2, "Dois")]
    assert reg.custo_usd is not None and reg.custo_usd > 0 and reg.extras["tokens_estimados"] is True
    assert reg.tokens_entrada == 258 * 2                                      # 258 por página transcrita
    assert reg.tokens_saida == (uso or {}).get("candidatesTokenCount", 1000)


@pytest.mark.parametrize("saida", [True, -1, 1.5, None, [], {}, "7"])
def test_contagem_de_saida_invalida_na_leitura(monkeypatch, saida):
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], _gerado(PAGINAS_JSON, {"promptTokenCount": 600, "candidatesTokenCount": saida})))
    _, reg = LG.LeitorPdfGemini(chave="k", modelo="m", preco_entrada_por_m=0.3, preco_saida_por_m=2.5, max_tokens_saida=1000,
                                **_LEITURA).ler(b"%PDF-x")
    assert (reg.tokens_entrada, reg.tokens_saida, reg.extras["tokens_estimados"]) == (600, 1000, True)


def test_contagem_zero_e_valida(monkeypatch):
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], _gerado(PAGINAS_JSON, {"promptTokenCount": 0, "candidatesTokenCount": 0})))
    _, reg = LG.LeitorPdfGemini(chave="k", modelo="m", preco_entrada_por_m=0.3, preco_saida_por_m=2.5, **_LEITURA).ler(b"%PDF-x")
    assert (reg.tokens_entrada, reg.tokens_saida, reg.custo_usd) == (0, 0, 0) and "tokens_estimados" not in reg.extras


def test_leitura_com_uso_valido_nao_estima(monkeypatch):
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], _gerado(PAGINAS_JSON, {"promptTokenCount": 600, "candidatesTokenCount": 40})))
    _, reg = LG.LeitorPdfGemini(chave="k", modelo="m", preco_entrada_por_m=0.3, preco_saida_por_m=2.5, **_LEITURA).ler(b"%PDF-x")
    assert (reg.tokens_entrada, reg.tokens_saida) == (600, 40) and "tokens_estimados" not in reg.extras
    assert reg.custo_usd == pytest.approx((600 * 0.3 + 40 * 2.5) / 1e6)


def test_leitura_ilegivel_tem_custo_estimado_pelo_tamanho(monkeypatch):
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], "não é json"))
    conteudo = b"%PDF-" + b"x" * 3995
    paginas, reg = LG.LeitorPdfGemini(chave="k", modelo="m", preco_entrada_por_m=0.3, preco_saida_por_m=2.5,
                                      max_tokens_saida=1000, **_LEITURA).ler(conteudo)
    assert paginas is None and reg.tokens_entrada == len(conteudo) // 4 and reg.tokens_saida == 1000
    assert reg.extras["tokens_estimados"] is True
    assert reg.custo_usd == pytest.approx((1000 * 0.3 + 1000 * 2.5) / 1e6)


# ---------------------------------------------------------------- B11: contexto só com duas colunas pendentes
def test_uma_coluna_pendente_nao_cria_contexto(tmp_path):
    from adaptadores.bruto_local import BrutoLocal
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    from test_matriz_contexto import CONFIG, ComContexto
    repo = RepositorioSQLite(tmp_path / "b.db")
    repo._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Artigo 1")
    repo.conn.commit()
    repo.garantir_colunas_fixas([{"id": "objetivo", "rotulo": "Objetivo", "instrucao": "x"}])
    repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s", [(1, "Este estudo analisa o reconhecimento facial.")], "pypdf")
    run = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    p = ComContexto()
    AM.preencher(repo, BrutoLocal(tmp_path / "raw"), p, run, [1], repo.colunas_matriz(), CONFIG, dormir=lambda s: None)
    assert [e[0] for e in p.eventos] == ["preencher"] and p.eventos[0][2] is None
    assert p.eventos[0][3] == AM.mensagem_coluna("Artigo 1", "[página 1]\nEste estudo analisa o reconhecimento facial.\n",
                                                 repo.colunas_matriz()[0])
    repo.conn.close()


@pytest.mark.parametrize("corpo", ["não é json", json.dumps({"x": 1})])
def test_criacao_de_contexto_ilegivel_tem_custo_estimado(monkeypatch, corpo):
    from test_matriz_contexto import _adaptador, _falso
    monkeypatch.setattr(PG, "chamar", _falso([], [(corpo, 200, None)]))
    nome, reg = _adaptador().criar_contexto("S", "A" * 3000)
    assert nome is None and not reg.sucesso
    assert reg.tokens_entrada == (1 + 3000) // 3 and reg.custo_usd == pytest.approx(reg.tokens_entrada * 0.3 / 1e6)
    assert reg.extras["tokens_estimados"] is True


def test_criacao_sem_nome_mas_com_uso_usa_o_uso(monkeypatch):
    from test_matriz_contexto import _adaptador, _falso
    monkeypatch.setattr(PG, "chamar", _falso([], [(json.dumps({"usageMetadata": {"totalTokenCount": 500}}), 200, None)]))
    nome, reg = _adaptador().criar_contexto("S", "A" * 3000)
    assert nome is None and not reg.sucesso and reg.tokens_entrada == 500 and "tokens_estimados" not in reg.extras


# ---------------------------------------------------------------- B12: DOI do link no PDF baixado direto
def test_pdf_baixado_de_link_doi_guarda_o_doi(amb):
    link = "https://doi.org/10.1590/abc.2024"
    r, _ = _obter(amb, {link: (200, "application/pdf", PDF, False, None)}, [{"artigo_id": 1, "link": link}])
    assert r == [{"artigo_id": 1, "situacao": "pdf"}]
    assert amb[0].documento_do_artigo(1)["doi"] == "10.1590/abc.2024"
    assert amb[0].documento_por_doi("10.1590/abc.2024")["artigo_id"] == 1


def test_pdf_ja_guardado_sem_doi_recebe_o_doi(amb):
    repo = amb[0]
    repo.salvar_documento_artigo(1, "pdf", "download", "https://x/1.pdf", __import__("hashlib").sha256(PDF).hexdigest(),
                                 [(1, "Este estudo analisa o reconhecimento facial."), (2, ""), (3, "Usamos entrevistas com 30 policiais.")],
                                 "pypdf")
    assert repo.documento_do_artigo(1)["doi"] is None
    link = "https://doi.org/10.1590/abc.2024"
    AM.obter_documentos(repo, amb[1], FetcherFalso({link: (200, "application/pdf", PDF, False, None)}), ExtratorPaginas(),
                        ExtratorHtmlSecoes(), _run(repo), [{"artigo_id": 1, "link": link}], dormir=lambda s: None)
    assert repo.documento_do_artigo(1)["doi"] == "10.1590/abc.2024"


def test_doi_diferente_ja_guardado_nao_e_sobrescrito(amb):
    import hashlib
    repo = amb[0]
    repo.salvar_documento_artigo(1, "pdf", "download", "https://x/1.pdf", hashlib.sha256(PDF).hexdigest(),
                                 [(1, "Este estudo analisa o reconhecimento facial."), (2, ""), (3, "Usamos entrevistas com 30 policiais.")],
                                 "pypdf", doi="10.9999/outro")
    link = "https://doi.org/10.1590/abc.2024"
    AM.obter_documentos(repo, amb[1], FetcherFalso({link: (200, "application/pdf", PDF, False, None)}), ExtratorPaginas(),
                        ExtratorHtmlSecoes(), _run(repo), [{"artigo_id": 1, "link": link}], dormir=lambda s: None)
    assert repo.documento_do_artigo(1)["doi"] == "10.9999/outro"


# ---------------------------------------------------------------- retrabalho R1
def test_lista_de_paginas_vazia_estima_pelo_tamanho(monkeypatch):
    monkeypatch.setattr(LG, "chamar", _chamar_falso([], _gerado(json.dumps({"paginas": []}), None)))
    conteudo = b"%PDF-" + b"x" * 3995
    paginas, reg = LG.LeitorPdfGemini(chave="k", modelo="m", preco_entrada_por_m=0.3, preco_saida_por_m=2.5,
                                      max_tokens_saida=1000, **_LEITURA).ler(conteudo)
    assert reg.tokens_entrada == len(conteudo) // 4 and reg.extras["tokens_estimados"] is True


def test_doi_dos_metadados_vai_para_o_pdf_seguido(amb):
    """Decisão do cto: o DOI lido na página HTML acompanha o PDF que ela indica (o mesmo artigo)."""
    from test_matriz_documentos import CURTO_COM_PDF
    pagina = CURTO_COM_PDF.replace("<head>", "<head><meta name='citation_doi' content='10.1590/meta.1'>")
    r, _ = _obter(amb, {"https://x/a": (200, "text/html", pagina.encode(), False, None),
                        "https://x/download/1.pdf": (200, "application/pdf", PDF, False, None)},
                  [{"artigo_id": 1, "link": "https://x/a"}])
    assert r[0]["situacao"] == "pdf" and amb[0].documento_do_artigo(1)["doi"] == "10.1590/meta.1"
