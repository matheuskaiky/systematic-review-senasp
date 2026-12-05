"""Tetos das execuções pagas e preço por busca do Scholar, escolhidos pelo pesquisador em 02/12/2026: o preço configurado
é gravado em cada chamada bem-sucedida, como na busca web (estimativa de preço fixo, não o valor cobrado)."""
import pytest

import config.settings as S
from adaptadores import academico_serpapi_scholar as modulo
from adaptadores.academico_serpapi_scholar import AcademicoSerpApiScholar
from adaptadores.bruto_local import BrutoLocal
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import busca_academica
from config import execucao_paga as CFG
from dominio import execucao_paga as EP
from dominio.modelos import FiltrosAcademicos, Termo
from test_academico_serpapi import _chamar, _fix

TERMO = Termo("T01", '"reconhecimento facial"', "pt", "reconhecimento_identificacao")
FILTROS = FiltrosAcademicos(ano_inicial=None, ano_final=None, por_pagina=20)
OK = _fix("serpapi_scholar_sintetico.json")


# ---------------------------------------------------------------- configuração

def test_tetos_escolhidos_pelo_pesquisador():
    assert (CFG.TETO_EXECUCAO_USD, CFG.TETO_MENSAL_PESQUISA_USD, CFG.TETO_MENSAL_POR_PESSOA_USD) == (5.0, 50.0, 10.0)
    for v in (CFG.TETO_EXECUCAO_USD, CFG.TETO_MENSAL_PESQUISA_USD, CFG.TETO_MENSAL_POR_PESSOA_USD):
        assert type(v) is float and EP.valor_usd_valido(v) and v > 0


def test_execucao_pelo_painel_ligada():
    """A chave geral foi ligada pelo pesquisador (05/12/2026) com a cadeia inteira (tela, Job e pedido)."""
    assert CFG.EXECUCAO_PAGA_PELO_PAINEL is True


def test_preco_do_scholar_configurado():
    assert S.OPCOES["serpapi_scholar"] == {"preco_por_requisicao_usd": 0.0}
    assert type(S.OPCOES["serpapi_scholar"]["preco_por_requisicao_usd"]) is float


# ---------------------------------------------------------------- adaptador

@pytest.mark.parametrize("preco, custo, origem", [
    (0.0, 0.0, "estimado_preco_fixo"),
    (0.0015, 0.0015, "estimado_preco_fixo"),
    (None, None, None),
])
def test_busca_bem_sucedida_grava_o_preco(monkeypatch, preco, custo, origem):
    _chamar(monkeypatch, OK)
    reg = AcademicoSerpApiScholar("CHAVE", preco_por_requisicao_usd=preco).buscar_pagina(TERMO, 0, FILTROS).chamada
    assert reg.erro is None and reg.custo_usd == custo and reg.extras.get("custo_origem") == origem


def test_sem_preco_informado_o_padrao_e_none(monkeypatch):
    _chamar(monkeypatch, OK)
    reg = AcademicoSerpApiScholar("CHAVE").buscar_pagina(TERMO, 0, FILTROS).chamada
    assert reg.custo_usd is None and "custo_origem" not in reg.extras


def test_busca_sem_resultados_tambem_e_bem_sucedida(monkeypatch):
    _chamar(monkeypatch, '{"search_metadata": {"id": "x"}, "error": "Google hasn\'t returned any results for this query."}')
    reg = AcademicoSerpApiScholar("CHAVE", preco_por_requisicao_usd=0.0).buscar_pagina(TERMO, 0, FILTROS).chamada
    assert reg.erro is None and reg.custo_usd == 0.0 and reg.extras.get("custo_origem") == "estimado_preco_fixo"


@pytest.mark.parametrize("kw", [
    dict(texto=None, erro="HTTP 500", http_status=500, ok=False),                           # erro HTTP
    dict(texto=None, erro="tempo_excedido", http_status=None),                              # rede
    dict(texto='{"error": "Invalid API key."}'),                                            # erro da API em 200
    dict(texto="não é json"),                                                               # resposta inesperada
])
def test_falha_nao_grava_custo(monkeypatch, kw):
    _chamar(monkeypatch, **kw)
    reg = AcademicoSerpApiScholar("CHAVE", preco_por_requisicao_usd=0.0).buscar_pagina(TERMO, 0, FILTROS).chamada
    assert reg.erro is not None and reg.custo_usd is None and "custo_origem" not in reg.extras


# ---------------------------------------------------------------- composição e etapa

def test_fabrica_passa_o_preco_ao_adaptador(monkeypatch):
    from composicao import Fabrica
    monkeypatch.setenv(S.SEGREDOS["serpapi_scholar"], "CHAVE-FALSA")
    adaptador = Fabrica(simulado=False).academico
    assert isinstance(adaptador, AcademicoSerpApiScholar) and adaptador._preco == 0.0


def test_etapa_grava_o_custo_na_chamada(monkeypatch, tmp_path):
    _chamar(monkeypatch, OK)
    repo = RepositorioSQLite(tmp_path / "t.db")
    run = repo.iniciar_execucao("academico", "h", "{}", None)
    busca_academica.executar(repo, BrutoLocal(tmp_path / "raw"), AcademicoSerpApiScholar("CHAVE", preco_por_requisicao_usd=0.0),
                             run, [TERMO], FILTROS, 1, [], 0)
    assert [tuple(l) for l in repo.conn.execute("SELECT provedor, custo_usd FROM chamadas")] == [("serpapi_scholar", 0.0)]
    repo.fechar()


def test_timeout_continua_o_segundo_argumento():
    a = AcademicoSerpApiScholar("CHAVE", 30)
    assert a._timeout == 30 and a._preco is None


def test_registros_da_decisao_nos_arquivos():
    import pathlib
    raiz = pathlib.Path(__file__).resolve().parents[1]
    linhas = (raiz / "config" / "execucao_paga.py").read_text(encoding="utf-8").splitlines()
    for nome in ("TETO_EXECUCAO_USD", "TETO_MENSAL_PESQUISA_USD", "TETO_MENSAL_POR_PESSOA_USD"):
        linha = next(x for x in linhas if x.startswith(nome + " ="))
        assert "D176" in linha, nome                                                  # o registro na própria linha
    cfg = (raiz / "config" / "settings.py").read_text(encoding="utf-8")
    assert "D176" in cfg and "250" in cfg
    assert "TODO(verificar): se a SerpApi cobra" in (raiz / "adaptadores" / "academico_serpapi_scholar.py").read_text(encoding="utf-8")
