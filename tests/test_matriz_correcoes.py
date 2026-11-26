"""Correções da revisão de 26/11 no preenchimento da matriz: evidência curta, conferência contra o texto enviado, documento
novo, `--refazer` que não piora uma célula válida e seleção que avança para os artigos pendentes."""
import json

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import matriz as AM
from dominio import matriz as DM
from test_matriz_preencher import CONFIG, COLS, PAGS, Falso, _p, amb  # noqa: F401
from test_matriz_admissao import _doc, _triar, repo, SEM_RESUMO  # noqa: F401

PAGINA = {1: "Este estudo analisa o reconhecimento facial na polícia militar."}
COLUNA = [{"id": "objetivo", "rotulo": "Objetivo", "instrucao": "x"}]


def _resp(valor, evidencia, pagina=1):
    return json.dumps({"valor": valor, "evidencia": evidencia, "pagina": pagina})


# ---------------------------------------------------------------- B3: evidência curta
@pytest.mark.parametrize("evidencia, problemas, confere", [
    ("a", ["evidencia_curta"], False),                                  # literal, mas curta demais
    ("polícia", ["evidencia_curta"], False),
    ("reconhecimento facia", ["evidencia_curta"], False),                # 19 na forma compacta
    ("o reconhecimento facial", [], True),                               # 21 na forma compacta
    ("Este estudo analisa o reconhecimento", [], True),
    ("xyz", ["evidencia_nao_literal"], False),                          # não literal continua não literal
    ("....", ["evidencia_nao_literal"], False),
])
def test_evidencia_curta(evidencia, problemas, confere):
    celulas, _ = DM.validar_resposta_matriz(COLUNA, PAGINA,
                                            json.dumps({"celulas": [{"coluna": "objetivo", "valor": "Analisar", "evidencia": evidencia, "pagina": 1}]}))
    c = celulas[0]
    assert (c["problemas"], c["evidencia_confere"], c["valido"]) == (problemas, confere, not problemas)
    assert c["evidencia"] == evidencia                                    # guardada para a pessoa ver


def test_minimo_vem_da_constante(monkeypatch):
    monkeypatch.setattr(DM, "MIN_CARACTERES_COMPACTO", 30)
    celulas, _ = DM.validar_resposta_matriz(COLUNA, PAGINA,
                                            json.dumps({"celulas": [{"coluna": "objetivo", "valor": "x", "evidencia": "o reconhecimento facial", "pagina": 1}]}))
    assert celulas[0]["problemas"] == ["evidencia_curta"]               # 21 na forma compacta: válida com 20, curta com 30


# ---------------------------------------------------------------- B13: conferência contra o texto enviado
def test_evidencia_fora_do_trecho_enviado_nao_confere(amb):
    repo, bruto, run = amb
    longa = "Início do artigo com o objetivo declarado aqui. " + "x" * 300 + " Final escondido que o modelo não recebeu."
    repo.salvar_documento_artigo(4, "pdf", "envio", "longo", "slongo", [(1, longa)], "pypdf")
    cfg = dict(CONFIG, limite_caracteres=120)
    f = Falso(texto=_resp("Escondido", "Final escondido que o modelo não recebeu"))
    AM.preencher(repo, bruto, f, run, [4], repo.colunas_matriz(), cfg, dormir=lambda s: None)
    enviado = f.pedidos[0][2]
    assert enviado == [(1, ("[página 1]\n" + longa)[:120][len("[página 1]\n"):])]  # o modelo recebe só o trecho
    cel = {c["coluna_id"]: c for c in repo.celulas_matriz([4])}["objetivo"]
    assert cel["problemas"] == ["evidencia_nao_literal"] and cel["valido"] is False


def test_evidencia_dentro_do_trecho_enviado_confere(amb):
    repo, bruto, run = amb
    longa = "Início do artigo com o objetivo declarado aqui. " + "x" * 300
    repo.salvar_documento_artigo(4, "pdf", "envio", "longo2", "slongo2", [(1, longa)], "pypdf")
    f = Falso(texto=_resp("Objetivo", "Início do artigo com o objetivo declarado"))
    AM.preencher(repo, bruto, f, run, [4], repo.colunas_matriz(), dict(CONFIG, limite_caracteres=120), dormir=lambda s: None)
    assert {c["coluna_id"]: c for c in repo.celulas_matriz([4])}["objetivo"]["valido"] is True


# ---------------------------------------------------------------- B8: documento novo
def test_documento_novo_torna_pendentes_as_celulas_do_modelo(amb):
    repo, bruto, run = amb
    _p(repo, bruto, run, Falso(), [1])
    antes = {c["coluna_id"]: c for c in repo.celulas_matriz([1])}
    repo.revisar_celula_matriz(antes["metodo"]["celula_id"], "aceitar", None, "ana")
    novo, _ = repo.salvar_documento_artigo(1, "pdf", "envio", "b", "s-novo", PAGS, "pypdf")
    run2 = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    f = Falso()
    r = _p(repo, bruto, run2, f, [1])
    assert [p[1] for p in f.pedidos] == ["objetivo"]                    # a revisada por pessoa não é refeita
    depois = {c["coluna_id"]: c for c in repo.celulas_matriz([1])}
    assert depois["objetivo"]["documento_id"] == novo and depois["metodo"]["documento_id"] == antes["metodo"]["documento_id"]
    assert r[0]["situacao"] == "preenchido"


def test_documento_novo_nao_mexe_em_revisada_nem_rejeitada(amb):
    repo, bruto, run = amb
    _p(repo, bruto, run, Falso(), [1])
    cel = {c["coluna_id"]: c for c in repo.celulas_matriz([1])}
    repo.revisar_celula_matriz(cel["objetivo"]["celula_id"], "rejeitar", None, "ana")
    repo.revisar_celula_matriz(cel["metodo"]["celula_id"], "aceitar", None, "ana")
    repo.salvar_documento_artigo(1, "pdf", "envio", "d", "s-novo3", PAGS, "pypdf")
    run2 = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    f = Falso()
    assert _p(repo, bruto, run2, f, [1]) == [{"artigo_id": 1, "situacao": "ja_preenchido"}] and f.pedidos == []


def test_sem_documento_novo_nada_e_refeito(amb):
    repo, bruto, run = amb
    _p(repo, bruto, run, Falso(), [1])
    run2 = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    f = Falso()
    assert _p(repo, bruto, run2, f, [1]) == [{"artigo_id": 1, "situacao": "ja_preenchido"}] and f.pedidos == []


# ---------------------------------------------------------------- B4: --refazer não piora uma célula válida
def test_refazer_nao_troca_valida_por_invalida(amb):
    repo, bruto, run = amb
    _p(repo, bruto, run, Falso(), [1])
    antes = {c["coluna_id"]: dict(c) for c in repo.celulas_matriz([1])}
    assert antes["objetivo"]["valido"] is True
    run2 = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    _p(repo, bruto, run2, Falso(texto=_resp("Inventado", "trecho que não existe no artigo")), [1], refazer=True)
    depois = {c["coluna_id"]: dict(c) for c in repo.celulas_matriz([1])}
    assert depois["objetivo"]["valor"] == antes["objetivo"]["valor"] and depois["objetivo"]["valido"] is True


def test_refazer_troca_invalida_por_valida(amb):
    repo, bruto, run = amb
    _p(repo, bruto, run, Falso(texto=_resp("Inventado", "trecho que não existe no artigo")), [1])
    assert {c["coluna_id"]: c for c in repo.celulas_matriz([1])}["objetivo"]["valido"] is False
    run2 = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    _p(repo, bruto, run2, Falso(), [1], refazer=True)
    assert {c["coluna_id"]: c for c in repo.celulas_matriz([1])}["objetivo"]["valido"] is True


def test_documento_novo_troca_mesmo_por_invalida(amb):
    """Com documento novo, a célula antiga é de outro texto: a resposta nova vale, mesmo inválida (a pessoa confere)."""
    repo, bruto, run = amb
    _p(repo, bruto, run, Falso(), [1])
    novo, _ = repo.salvar_documento_artigo(1, "pdf", "envio", "c", "s-novo2", PAGS, "pypdf")
    run2 = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    _p(repo, bruto, run2, Falso(texto=_resp("Inventado", "trecho que não existe no artigo")), [1])
    cel = {c["coluna_id"]: c for c in repo.celulas_matriz([1])}["objetivo"]
    assert cel["documento_id"] == novo and cel["valido"] is False


def _cel(valor, valido, problemas=()):
    return {"coluna_id": "objetivo", "valor": valor, "evidencia": "Este estudo analisa o reconhecimento" if valido else "x",
            "pagina": 1, "evidencia_confere": valido, "valido": valido, "problemas": list(problemas)}


def test_contadores_da_protecao_no_repositorio(amb):
    repo, bruto, run = amb
    did = repo.documento_do_artigo(1)["documento_id"]
    repo.salvar_celulas_matriz(1, did, [_cel("Válido", True)], None, "m1")
    r = repo.salvar_celulas_matriz(1, did, [_cel("Inválido", False, ["evidencia_nao_literal"])], None, "m1")
    assert r["preservadas"] == 1 and r["gravadas"] == 0
    assert repo.celulas_matriz([1])[0]["valor"] == "Válido"
    outro, _ = repo.salvar_documento_artigo(1, "pdf", "envio", "e", "s-novo4", PAGS, "pypdf")
    r = repo.salvar_celulas_matriz(1, outro, [_cel("Inválido", False, ["evidencia_nao_literal"])], None, "m1")
    assert r["gravadas"] == 1 and repo.celulas_matriz([1])[0]["valor"] == "Inválido"


# ---------------------------------------------------------------- B1: seleção que avança
def test_limite_avanca_para_os_pendentes(repo, tmp_path):
    from adaptadores.bruto_local import BrutoLocal
    repo.garantir_colunas_fixas(COLS)
    for i in (1, 2, 3, 4):
        _triar(repo, i, "Artigo científico")
        _doc(repo, i, SEM_RESUMO)
    assert repo.artigos_da_matriz(limite=2) == [1, 2]
    run = repo.iniciar_execucao("matriz-preencher", "h", "{}", None)
    AM.preencher(repo, BrutoLocal(tmp_path / "raw"), Falso(), run,
                 [1, 2], repo.colunas_matriz(), CONFIG, dormir=lambda s: None)
    assert repo.artigos_da_matriz(limite=2) == [3, 4]
    assert repo.artigos_da_matriz(limite=2, refazer=True) == [1, 2]                # com --refazer, as do modelo contam de novo
    assert repo.artigos_da_matriz(ids=[1, 3]) == [3]


def test_limite_conta_colunas_novas_como_pendentes(repo):
    repo.garantir_colunas_fixas(COLS)
    _triar(repo, 1, "Artigo científico"); _doc(repo, 1, SEM_RESUMO)
    did = repo.documento_do_artigo(1)["documento_id"]
    repo.salvar_celulas_matriz(1, did, [{"coluna_id": c["id"], "valor": "v", "evidencia": None, "pagina": None,
                                         "evidencia_confere": False, "valido": False, "problemas": []} for c in COLS], None, "m1")
    assert repo.artigos_da_matriz() == []
    repo.criar_coluna_matriz("lacunas", "Lacunas", "Quais lacunas?", "ana")
    assert repo.artigos_da_matriz() == [1]


def _tentativa(repo, aid, run, sucesso=0):
    repo._inserir("chamadas", run_id=run, etapa="matriz_documento", provedor="falso", operacao="baixar", alvo_tipo="artigo",
                  alvo_id=str(aid), parametros_json="{}", chave_idempotencia=f"k{aid}{run}", requisitado_em="t", sucesso=sucesso,
                  tentativas=1, erro="falha: http_404")
    repo.conn.commit()


def test_busca_pula_os_ja_tentados_salvo_pedido(repo):
    for i in (1, 2, 3, 4):
        _triar(repo, i, "Artigo científico")
    run = repo.iniciar_execucao("matriz-buscar-documentos", "h", "{}", None)
    _tentativa(repo, 1, run)
    _tentativa(repo, 4, run, sucesso=1)                                 # baixou, mas não virou documento (sem texto)
    assert [a["artigo_id"] for a in repo.artigos_para_buscar_documento()] == [2, 3]
    assert [a["artigo_id"] for a in repo.artigos_para_buscar_documento(limite=1)] == [2]
    assert [a["artigo_id"] for a in repo.artigos_para_buscar_documento(limite=1, repetir=True)] == [1]
    assert [a["artigo_id"] for a in repo.artigos_para_buscar_documento(ids=[1, 3])] == [3]


def test_comandos_passam_refazer_e_repetir():
    import inspect
    import main
    assert "repo.artigos_da_matriz(a.limite, a.ids, refazer=a.refazer)" in inspect.getsource(main.matriz_preencher)
    assert "repo.artigos_para_buscar_documento(a.limite, a.ids, repetir=a.repetir_falhas)" in inspect.getsource(main.matriz_buscar_documentos)


def test_opcao_repetir_falhas_na_ajuda():
    from test_matriz_preencher import _cli
    codigo, saida = _cli("matriz-buscar-documentos", "--help")
    texto = " ".join(saida.split())
    assert codigo == 0 and "--repetir-falhas" in texto
    assert "inclui artigos cuja busca de documento já foi tentada" in texto


def test_selecoes_em_lotes(repo):
    repo.garantir_colunas_fixas(COLS)
    run = repo.iniciar_execucao("triagem-escopo", "h", "{}", None)
    maior = repo.conn.execute("SELECT MAX(artigo_id) FROM artigos").fetchone()[0]
    for i in range(maior + 1, maior + 1002):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"m{i}", titulo=f"M {i}")
        repo._inserir("triagem_escopo", run_id=run, fonte="artigo", item_id=i, uf="", status="elegivel", valido=1,
                      criado_em="2026-11-01T00:00:00+00:00", tipo_fonte="Artigo científico")
    repo.conn.commit()
    consultas = []
    repo.conn.set_trace_callback(lambda s: consultas.append(s) if s.lstrip().upper().startswith("SELECT") else None)
    repo.artigos_para_buscar_documento()
    n_busca = len(consultas)
    consultas.clear()
    repo.artigos_da_matriz()
    repo.conn.set_trace_callback(None)
    assert n_busca <= 12 and len(consultas) <= 12                        # lotes de 500, nunca uma consulta por artigo


def test_opcao_repetir_falhas_liga_e_desliga():
    import inspect
    import main
    assert 'add_argument("--repetir-falhas", action="store_true"' in inspect.getsource(main)


# ---------------------------------------------------------------- delta da pré-revisão
def test_corte_dentro_do_cabecalho_envia_pagina_vazia_e_nao_confere(amb):
    repo, bruto, run = amb
    repo.salvar_documento_artigo(4, "pdf", "envio", "curto", "scurto", [(1, "Texto do artigo com o objetivo declarado.")], "pypdf")
    f = Falso(texto=_resp("Objetivo", "Texto do artigo com o objetivo declarado"))
    AM.preencher(repo, bruto, f, run, [4], repo.colunas_matriz(), dict(CONFIG, limite_caracteres=1), dormir=lambda s: None)
    assert f.pedidos[0][2] == [(1, "")]
    assert {c["coluna_id"]: c for c in repo.celulas_matriz([4])}["objetivo"]["problemas"] == ["evidencia_nao_literal"]


def test_repetir_inclui_todas_as_tentativas(repo):
    for i in (1, 2, 3, 4):
        _triar(repo, i, "Artigo científico")
    run = repo.iniciar_execucao("matriz-buscar-documentos", "h", "{}", None)
    _tentativa(repo, 1, run)
    _tentativa(repo, 4, run, sucesso=1)
    assert [a["artigo_id"] for a in repo.artigos_para_buscar_documento(repetir=True)] == [1, 2, 3, 4]


def test_selecao_da_matriz_em_lotes_com_documentos(repo):
    repo.garantir_colunas_fixas(COLS)
    run = repo.iniciar_execucao("triagem-escopo", "h", "{}", None)
    maior = repo.conn.execute("SELECT MAX(artigo_id) FROM artigos").fetchone()[0]
    novos = list(range(maior + 1, maior + 1002))
    for i in novos:
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"d{i}", titulo=f"D {i}")
        repo._inserir("triagem_escopo", run_id=run, fonte="artigo", item_id=i, uf="", status="elegivel", valido=1,
                      criado_em="2026-11-01T00:00:00+00:00", tipo_fonte="Artigo científico")
    repo.conn.commit()
    for i in novos:
        repo.salvar_documento_artigo(i, "pdf", "envio", f"x{i}", f"h{i}", [(1, "t")], "pypdf")
    consultas = []
    repo.conn.set_trace_callback(lambda s: consultas.append(s) if s.lstrip().upper().startswith("SELECT") else None)
    ids = repo.artigos_da_matriz()
    repo.conn.set_trace_callback(None)
    assert len(ids) == 1001 and len(consultas) <= 12
