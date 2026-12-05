"""Cadastro de termos do banco `vies` na validação e na estimativa dos pedidos pagos, no mapa de termos da triagem e no
relatório (D207, D210): a conversão do cadastro lido em termos e conjuntos vigentes é uma só
(`dominio.cadastro_termos.vigente_do_cadastro`); `validar_argumentos_do_pedido` e `estimativa_do_pedido` recebem, quando
houver, o cadastro vigente e conferem e contam por ele (sem ele, nada muda); `executar_pedido` continua a validar sem o
cadastro (a execução lê o cadastro em `rodar`); a triagem e o relatório do `vies` mostram o texto de todo termo do
cadastro, arquivados incluídos, e a configuração quando o cadastro está vazio; o banco real não muda. Nenhum teste abre
conexão de rede."""
import json
import logging
import sqlite3
import sys

import pytest

import config.settings as S
import main
from adaptadores import academico_serpapi_scholar as modulo_scholar, busca_perplexity as modulo_perplexity
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import busca_academica, busca_literatura, estimativa_coleta, triagem_escopo
from aplicacao.estimativa_coleta import Estimativa
from composicao import banco_escolhido
from config import consultas as C
from dominio import cadastro_termos as CT
from dominio.modelos import Termo

AGORA = "2026-12-05T10:00:00+00:00"
T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
T_BANCO = "Execuções pagas pelo painel não existem neste banco."
M_SEM_ATIVO = "O cadastro de termos do banco vies não tem termo ativo."
M_MUDOU = "O cadastro de termos do banco vies mudou durante a leitura; rode o comando de novo."
M_INVALIDO_GERAL = "O cadastro de termos do banco vies tem um valor inválido; corrija pelo painel."
M_INVALIDO_LA2 = "O cadastro de termos do banco vies tem um valor inválido no termo LA2; corrija pelo painel."
CONFIG_TERMOS = [t for ts in C.CONJUNTOS_LITERATURA.values() for t in ts]
CONFIG_QUERY = {t.id: t.query for t in CONFIG_TERMOS}
MAPA_CONFIG_VIES = {t.id: t.query for t in S.termos_do_banco("vies")}
MAPA_CONFIG_REAL = {t.id: t.query for t in S.termos_do_banco("real")}
TEXTO_LA1 = "texto do cadastro para LA1"
TEXTO_D = {"LD1": "policiamento preditivo viés racial", "LD2": "reconhecimento facial erro demográfico",
           "LD10": "algoritmo de risco reincidência"}
PRECO_WEB = S.OPCOES[S.PROVEDORES["busca_web"]]["preco_por_requisicao_usd"]
PRECO_ACAD = S.OPCOES[S.PROVEDORES["academico"]]["preco_por_requisicao_usd"]


# ---------------------------------------------------------------- apoio

def _vigente():
    """Um cadastro vigente como o da seção 1.1: LA1 com texto novo, LA2 arquivado, conjunto B arquivado, conjunto D novo
    (LD1, LD2, LD10, nessa ordem)."""
    a = [Termo("LA1", TEXTO_LA1, "pt", "conjunto_A")] + [t for t in C.CONJUNTOS_LITERATURA["A"] if t.id not in ("LA1", "LA2")]
    c = list(C.CONJUNTOS_LITERATURA["C"])
    d = [Termo(k, TEXTO_D[k], "pt", "conjunto_D") for k in ("LD1", "LD2", "LD10")]
    return a + c + d, {"A": tuple(a), "C": tuple(c), "D": tuple(d)}, "versaofalsa1"


N_VIGENTE = len(_vigente()[0])          # 4 + 5 + 3 = 12


@pytest.fixture
def silencio():
    logging.disable(logging.CRITICAL)
    yield
    logging.disable(logging.NOTSET)


@pytest.fixture(autouse=True)
def sem_fabrica(request, monkeypatch):
    """Validação e estimativa não abrem o banco nem criam adaptadores; os testes da linha de comando usam o ambiente."""
    if "ambiente" in request.fixturenames:
        return

    def proibido(*a, **k):
        raise AssertionError("a validação e a estimativa não podem abrir a fábrica")
    monkeypatch.setattr(main, "Fabrica", proibido)


class _Resp:
    ok = True

    def __init__(self, texto):
        self.text, self.content = texto, texto.encode()

    def json(self):
        return json.loads(self.text)


def _sem_rede(modulo, monkeypatch, arquivo):
    import pathlib
    texto = (pathlib.Path(__file__).parent / "fixtures" / "sintetico" / arquivo).read_text(encoding="utf-8")
    monkeypatch.setattr(modulo, "chamar", lambda metodo, url, **kw: {
        "resp": _Resp(texto), "http_status": 200, "latencia_ms": 4, "tentativas": 1, "erro": None,
        "latencia_total_ms": 4, "historico": [], "corpo_erro": None})


@pytest.fixture
def ambiente(ambiente_cli, monkeypatch, silencio):
    """Tudo no tmp (o banco real e os brutos também); chaves falsas; as duas APIs respondem com arquivos sintéticos."""
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "busca.db")
    monkeypatch.setitem(S.OPCOES["local"], "raiz", ambiente_cli / "data" / "raw")
    monkeypatch.setenv("PERPLEXITY_API_KEY", "CHAVE-FALSA-PPLX")
    monkeypatch.setenv("SERPAPI_KEY", "CHAVE-FALSA-SERP")
    _sem_rede(modulo_scholar, monkeypatch, "serpapi_scholar_sintetico.json")
    _sem_rede(modulo_perplexity, monkeypatch, "perplexity_search_sintetico.json")
    return ambiente_cli


def _cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    main.main()


def _vies(ambiente):
    return ambiente / "data" / "vies" / "busca.db"


def _real(ambiente):
    return ambiente / "data" / "busca.db"


def _consulta(caminho, sql, *p):
    c = sqlite3.connect(caminho)
    try:
        return c.execute(sql, p).fetchall()
    finally:
        c.close()


def _n_execucoes(caminho):
    return _consulta(caminho, "SELECT COUNT(*) FROM execucoes")[0][0] if caminho.exists() else 0


def _cadastro(caminho, *mudancas):
    """Banco com a carga inicial e as mudanças pedidas: 'D' (conjunto D com LD10, LD1 e LD2, nessa ordem de inserção),
    'arquivar LA2', 'arquivar conjunto B', 'texto LA1', 'arquivar todos', 'arquivar conjuntos', 'vazio' (o banco sem
    carga inicial)."""
    r = RepositorioSQLite(caminho)
    try:
        if "vazio" in mudancas:
            return
        r.garantir_cadastro(C.CONJUNTOS_LITERATURA, AGORA)
        c = r.conn
        for m in mudancas:
            if m == "D":
                c.execute("INSERT INTO conjuntos_termos (nome, descricao, arquivado, criado_em) VALUES ('D', 'Conjunto D', 0, ?)",
                          (AGORA,))
                for codigo in ("LD10", "LD1", "LD2"):
                    c.execute("INSERT INTO termos_cadastro (codigo, texto, chave, idioma, grupo, conjunto, pai, variante, "
                              "arquivado, criado_em) VALUES (?, ?, ?, 'pt', 'grupo_d', 'D', '', '', 0, ?)",
                              (codigo, TEXTO_D[codigo], CT.chave_igualdade(TEXTO_D[codigo]), AGORA))
            elif m == "arquivar LA2":
                c.execute("UPDATE termos_cadastro SET arquivado=1 WHERE codigo='LA2'")
            elif m == "arquivar conjunto B":
                c.execute("UPDATE conjuntos_termos SET arquivado=1 WHERE nome='B'")
            elif m == "arquivar conjuntos":
                c.execute("UPDATE conjuntos_termos SET arquivado=1")
            elif m == "arquivar todos":
                c.execute("UPDATE termos_cadastro SET arquivado=1")
            elif m == "texto LA1":
                c.execute("UPDATE termos_cadastro SET texto=?, chave=? WHERE codigo='LA1'",
                          (TEXTO_LA1, CT.chave_igualdade(TEXTO_LA1)))
            else:
                raise AssertionError(m)
        c.commit()
    finally:
        r.fechar()


def _carregado(tmp_path):
    r = RepositorioSQLite(tmp_path / "v.db")
    r.garantir_cadastro(C.CONJUNTOS_LITERATURA, AGORA)
    return r


# ---------------------------------------------------------------- 1.1 uma só conversão

def _conversao_falsa(monkeypatch, resultado):
    vistos = []

    def falsa(termos, conjuntos):
        vistos.append((termos, conjuntos))
        return resultado
    monkeypatch.setattr(CT, "vigente_do_cadastro", falsa)
    return vistos


def test_o_leitor_converte_pela_funcao_do_dominio_sobre_a_segunda_leitura(tmp_path, monkeypatch):
    """Âncora: duas leituras seguidas; a conversão e a versão devolvidas são as de `vigente_do_cadastro`, chamada uma vez
    sobre os objetos da segunda leitura."""
    x = [Termo("X1", "texto um", "pt", "conjunto_X"), Termo("X2", "texto dois", "en", "conjunto_X")]
    falso = (x, {"X": tuple(x)}, "versaofalsa1")
    vistos = _conversao_falsa(monkeypatch, falso)
    original = RepositorioSQLite.cadastro_termos
    lidos = []
    monkeypatch.setattr(RepositorioSQLite, "cadastro_termos", lambda self: lidos.append(original(self)) or lidos[-1])
    r = _carregado(tmp_path)
    try:
        resultado = main._cadastro_vigente(r)
    finally:
        r.fechar()
    assert resultado == falso
    assert len(lidos) == 2 and len(vistos) == 1
    assert vistos[0][0] is lidos[1][0] and vistos[0][1] is lidos[1][1]


@pytest.mark.parametrize("cmd, extra, etapa", [
    ("buscar-literatura", ("--conjunto", "X", "--limite", "1"), busca_literatura),
    ("academico", ("--termos", "X2", "--paginas", "1"), busca_academica),
])
def test_a_execucao_segue_a_conversao_do_dominio(cmd, extra, etapa, ambiente, monkeypatch):
    x = [Termo("X1", "texto um", "pt", "conjunto_X"), Termo("X2", "texto dois", "pt", "conjunto_X")]
    _conversao_falsa(monkeypatch, (x, {"X": tuple(x)}, "versaofalsa1"))
    vistos = []
    if etapa is busca_literatura:
        monkeypatch.setattr(etapa, "executar", lambda *a, **k: vistos.append([(g, list(ts)) for g, ts in a[4]]))
    else:
        monkeypatch.setattr(etapa, "executar", lambda *a, **k: vistos.append(list(a[4])))
    _cli(monkeypatch, cmd, "--banco", "vies", *extra)
    assert vistos == ([[("X", x)]] if etapa is busca_literatura else [[x[1]]])
    (json_gravado,), = _consulta(_vies(ambiente), "SELECT config_json FROM execucoes")
    assert json.loads(json_gravado)["versao_cadastro"] == "versaofalsa1"


def test_conversao_sem_termo_e_recusada_como_cadastro_sem_termo_ativo(ambiente, monkeypatch):
    vistos = _conversao_falsa(monkeypatch, ([], {}, "versaofalsa1"))
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "academico", "--banco", "vies", "--paginas", "1")
    assert str(e.value) == M_SEM_ATIVO
    assert len(vistos) == 1 and _n_execucoes(_vies(ambiente)) == 0


RECUSAS_ANTES_DA_CONVERSAO = [
    pytest.param("mudou", M_MUDOU, id="P1-mudou-entre-as-leituras"),
    pytest.param("texto", M_INVALIDO_LA2, id="P7-texto-que-nao-e-texto"),
    pytest.param("codigo", M_INVALIDO_GERAL, id="P7-codigo-que-nao-e-texto"),
]


@pytest.mark.parametrize("caso, mensagem", RECUSAS_ANTES_DA_CONVERSAO)
def test_recusas_do_leitor_vem_antes_da_conversao(caso, mensagem, tmp_path, monkeypatch):
    """P1 e P7 continuam no leitor e vêm antes da conversão: a conversão roda uma vez no cadastro bom e nenhuma no ruim."""
    x = [Termo("X1", "texto um", "pt", "conjunto_X")]
    vistos = _conversao_falsa(monkeypatch, (x, {"X": tuple(x)}, "versaofalsa1"))
    r = _carregado(tmp_path)
    try:
        main._cadastro_vigente(r)
        assert len(vistos) == 1
        if caso == "mudou":
            original = RepositorioSQLite.cadastro_termos
            leituras = []

            def muda_depois_da_primeira(self):
                lido = original(self)
                leituras.append(1)
                if len(leituras) == 1:
                    self.conn.execute("UPDATE termos_cadastro SET arquivado=1 WHERE codigo='LA5'")
                    self.conn.commit()
                return lido
            monkeypatch.setattr(RepositorioSQLite, "cadastro_termos", muda_depois_da_primeira)
        else:
            coluna = "texto" if caso == "texto" else "codigo"
            r.conn.execute(f"UPDATE termos_cadastro SET {coluna}=x'5800' WHERE codigo='LA2'")
            r.conn.commit()
        with pytest.raises(SystemExit) as e:
            main._cadastro_vigente(r)
    finally:
        r.fechar()
    assert str(e.value) == mensagem
    assert len(vistos) == 1


def test_banco_real_nao_passa_pela_conversao(ambiente, monkeypatch):
    monkeypatch.setattr(CT, "vigente_do_cadastro", lambda *a, **k: pytest.fail("o banco real não usa o cadastro"))
    _cli(monkeypatch, "academico", "--simulado", "--termos", "T01", "--paginas", "1")
    assert _n_execucoes(ambiente / "data" / "simulado.db") == 1


# ---------------------------------------------------------------- 1.2 validação do pedido: com e sem o cadastro vigente

OK = "aceito"

VALIDACAO = [
    # (argumentos, sem cadastro vigente, com o cadastro vigente de _vigente())
    pytest.param(["academico", "--banco", "vies", "--termos", "LA1", "LD2"], OK, OK, id="termos-vigentes"),
    pytest.param(["academico", "--banco", "vies", "--termos", "LD10", "LA1"], OK, OK, id="termos-vigentes-fora-de-ordem"),
    pytest.param(["academico", "--banco", "vies"], OK, OK, id="sem-termos"),
    pytest.param(["academico", "--banco", "vies", "--termos"], OK, OK, id="lista-de-termos-vazia"),
    pytest.param(["academico", "--banco", "vies", "--termos", "LA2"], OK, T_ARGS, id="termo-arquivado"),
    pytest.param(["academico", "--banco", "vies", "--termos", "LB1"], OK, T_ARGS, id="termo-de-conjunto-arquivado"),
    pytest.param(["academico", "--banco", "vies", "--termos", "LD1", "ZZ9"], OK, T_ARGS, id="um-termo-desconhecido"),
    pytest.param(["academico", "--banco", "vies", "--termos", "ZZ9", "LD1"], OK, T_ARGS, id="desconhecido-primeiro"),
    pytest.param(["academico", "--banco", "vies", "--termos", "la1"], OK, T_ARGS, id="caixa-diferente"),
    pytest.param(["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "4"], T_ARGS, T_ARGS, id="paginas"),
    pytest.param(["academico", "--banco", "vies", "--termos", "LA1", "--simulado"], T_ARGS, T_ARGS, id="simulado"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "D"], T_ARGS, OK, id="conjunto-novo"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "A", "D", "C"], T_ARGS, OK, id="conjuntos-vigentes"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "B"], OK, T_ARGS, id="conjunto-arquivado"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "D", "Z"], T_ARGS, T_ARGS, id="conjunto-desconhecido"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "d"], T_ARGS, T_ARGS, id="conjunto-em-minuscula"),
    pytest.param(["buscar-literatura", "--banco", "vies"], T_ARGS, T_ARGS, id="literatura-sem-conjunto"),
    # consultas livres: "já está entre os termos escolhidos" confere com os termos vigentes
    pytest.param(["academico", "--banco", "vies", "--termos", "LA1", "--consultas-livres", "Texto do cadastro para LA1"],
                 OK, T_ARGS, id="livre-igual-ao-texto-do-cadastro"),
    pytest.param(["academico", "--banco", "vies", "--termos", "LA1", "--consultas-livres", CONFIG_QUERY["LA1"]],
                 T_ARGS, OK, id="livre-igual-ao-texto-antigo-da-configuracao"),
    pytest.param(["academico", "--banco", "vies", "--termos", "LA3", "--consultas-livres", TEXTO_LA1],
                 OK, OK, id="livre-igual-a-termo-nao-escolhido"),
    pytest.param(["academico", "--banco", "vies", "--consultas-livres", " " + TEXTO_D["LD10"].upper()],
                 OK, T_ARGS, id="livre-igual-a-termo-padrao-novo"),
    pytest.param(["academico", "--banco", "vies", "--consultas-livres", CONFIG_QUERY["LB3"]],
                 T_ARGS, OK, id="livre-igual-a-termo-de-conjunto-arquivado"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "D", "--consultas-livres", TEXTO_D["LD1"].upper()],
                 T_ARGS, T_ARGS, id="livre-igual-a-termo-do-conjunto-novo"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--consultas-livres", TEXTO_D["LD1"]],
                 OK, OK, id="livre-igual-a-termo-de-conjunto-nao-escolhido"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--consultas-livres", TEXTO_D["LD1"]], OK, OK, id="so-livres"),
    pytest.param(["academico", "--banco", "vies", "--consultas-livres", "a", "A"], T_ARGS, T_ARGS, id="livres-repetidas"),
    pytest.param(["academico", "--banco", "vies", "--consultas-livres", "   "], T_ARGS, T_ARGS, id="livre-vazia"),
    # banco: a conferência pelo cadastro fica no lugar da conferência de conjunto de hoje (antes da do banco)
    pytest.param(["academico", "--banco", "real", "--termos", "LA1"], T_BANCO, T_BANCO, id="real-termo-vigente"),
    pytest.param(["academico", "--banco", "real", "--termos", "ZZ9"], T_BANCO, T_ARGS, id="real-termo-desconhecido"),
    pytest.param(["buscar-literatura", "--banco", "real", "--conjunto", "D"], T_ARGS, T_BANCO, id="real-conjunto-novo"),
    pytest.param(["buscar-literatura", "--banco", "real", "--conjunto", "B"], T_BANCO, T_ARGS, id="real-conjunto-arquivado"),
    # outros comandos: o cadastro vigente não muda nada
    pytest.param(["busca-web", "--banco", "vies", "--ufs", "PI", "--limite", "1"], OK, OK, id="busca-web"),
    pytest.param(["triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "5"], OK, OK, id="triagem"),
    pytest.param(["triar-escopo", "--banco", "vies", "--fonte", "artigos", "--tudo"], T_ARGS, T_ARGS, id="triagem-tudo"),
]


def _validar(argumentos, **k):
    try:
        ns = main.validar_argumentos_do_pedido(list(argumentos), **k)
    except ValueError as e:
        return str(e), None
    return OK, ns


@pytest.mark.parametrize("argumentos, sem, com", VALIDACAO)
def test_validacao_sem_e_com_o_cadastro_vigente(argumentos, sem, com):
    resultado_padrao, ns_padrao = _validar(argumentos)
    resultado_none, ns_none = _validar(argumentos, vigente=None)
    resultado_com, ns_com = _validar(argumentos, vigente=_vigente())
    assert resultado_padrao == sem
    assert resultado_none == sem and ns_none == ns_padrao
    assert resultado_com == com
    if com == OK:
        assert vars(ns_com) == vars(main.construir_parser().parse_args(list(argumentos)))


def test_validacao_nao_altera_o_cadastro_recebido():
    v = _vigente()
    termos, conjuntos = list(v[0]), dict(v[1])
    main.validar_argumentos_do_pedido(["academico", "--banco", "vies", "--termos", "LA1"], vigente=v)
    main.estimativa_do_pedido(["buscar-literatura", "--banco", "vies", "--conjunto", "D"], vigente=v)
    assert v[0] == termos and v[1] == conjuntos and v[2] == "versaofalsa1"


def test_a_conferencia_das_livres_usa_o_mesmo_ajudante(monkeypatch):
    """Âncora: com o cadastro vigente, a conferência de "já está entre os termos escolhidos" é
    `_conferir_livres_ja_escolhidas`, chamada com os termos vigentes escolhidos."""
    vistos = []
    original = main._conferir_livres_ja_escolhidas
    monkeypatch.setattr(main, "_conferir_livres_ja_escolhidas",
                        lambda limpos, escolhidos: vistos.append((list(limpos), [t.id for t in escolhidos]))
                        or original(limpos, escolhidos))
    main.validar_argumentos_do_pedido(["academico", "--banco", "vies", "--termos", "LD10", "LA1", "--consultas-livres", "x"],
                                      vigente=_vigente())
    main.validar_argumentos_do_pedido(["buscar-literatura", "--banco", "vies", "--conjunto", "D", "--consultas-livres", "y"],
                                      vigente=_vigente())
    assert vistos == [(["x"], ["LA1", "LD10"]), (["y"], ["LD1", "LD2", "LD10"])]


# ---------------------------------------------------------------- 1.2 estimativa: com e sem o cadastro vigente

ESTIMATIVA = [
    # (argumentos, chamadas sem cadastro vigente (ou mensagem), chamadas com o cadastro vigente (ou mensagem))
    pytest.param(["academico", "--banco", "vies", "--paginas", "1"], 15, N_VIGENTE, id="termos-padrao-uma-pagina"),
    pytest.param(["academico", "--banco", "vies"], 45, N_VIGENTE * 3, id="termos-padrao-paginas-padrao"),
    pytest.param(["academico", "--banco", "vies", "--termos"], 45, N_VIGENTE * 3, id="lista-vazia-vale-o-padrao"),
    pytest.param(["academico", "--banco", "vies", "--termos", "LA1", "LD10", "--paginas", "2"], 2, 4, id="termos-escolhidos"),
    pytest.param(["academico", "--banco", "vies", "--termos", "LA2", "--paginas", "1"], 1, T_ARGS, id="termo-arquivado"),
    pytest.param(["academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "a", "b"], 17, N_VIGENTE + 2,
                 id="padrao-com-livres"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "A"], 5, 4, id="conjunto-com-arquivado"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "D"], T_ARGS, 3, id="conjunto-novo"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "D", "A", "D"], T_ARGS, 7, id="repetido-conta-uma-vez"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "A", "D", "--limite", "5"], T_ARGS, 5, id="limite"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "D", "--limite", "20"], T_ARGS, 3, id="limite-folgado"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "B"], 5, T_ARGS, id="conjunto-arquivado"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "C", "--limite", "3"], 3, 3, id="conjunto-igual"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--conjunto", "D", "--consultas-livres", "x"], T_ARGS, 4,
                 id="conjunto-novo-com-livre"),
    pytest.param(["buscar-literatura", "--banco", "vies", "--consultas-livres", "a", "b"], 2, 2, id="so-livres"),
]


@pytest.mark.parametrize("argumentos, sem, com", ESTIMATIVA)
def test_estimativa_sem_e_com_o_cadastro_vigente(argumentos, sem, com):
    for k, esperado in (({}, sem), ({"vigente": None}, sem), ({"vigente": _vigente()}, com)):
        if isinstance(esperado, str):
            with pytest.raises(ValueError) as e:
                main.estimativa_do_pedido(list(argumentos), **k)
            assert str(e.value) == esperado
            continue
        r = main.estimativa_do_pedido(list(argumentos), **k)
        preco = PRECO_ACAD if argumentos[0] == "academico" else PRECO_WEB
        assert r.chamadas_maximas == esperado and r.ja_feitas == 0
        assert r.custo_maximo_usd == pytest.approx(esperado * preco)


@pytest.mark.parametrize("argumentos", [
    ["triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "5"],
    ["busca-web", "--banco", "vies", "--ufs", "PI", "--limite", "1"],
])
def test_estimativa_de_outros_comandos_nao_muda_com_o_cadastro(argumentos):
    assert main.estimativa_do_pedido(list(argumentos), vigente=_vigente()) == main.estimativa_do_pedido(list(argumentos))


def test_estimativa_entrega_os_termos_vigentes_ao_estimador(monkeypatch):
    vistos = []
    monkeypatch.setattr(estimativa_coleta, "estimar_academico",
                        lambda repo, nome, termos, filtros, paginas, **k: vistos.append(list(termos)) or Estimativa(0, 0, 0.0))
    monkeypatch.setattr(estimativa_coleta, "estimar_literatura",
                        lambda repo, nome, conjuntos, filtros, **k: vistos.append([(g, list(ts)) for g, ts in conjuntos])
                        or Estimativa(0, 0, 0.0))
    v = _vigente()
    main.estimativa_do_pedido(["academico", "--banco", "vies", "--termos", "LD10", "LA1", "--paginas", "1"], vigente=v)
    main.estimativa_do_pedido(["buscar-literatura", "--banco", "vies", "--conjunto", "D", "A"], vigente=v)
    assert vistos[0] == [v[1]["A"][0], v[1]["D"][2]]
    assert vistos[0][0].query == TEXTO_LA1
    assert vistos[1] == [("D", list(v[1]["D"])), ("A", list(v[1]["A"]))]


@pytest.mark.parametrize("vigente", [None, "cadastro"])
def test_estimativa_valida_pela_regra_unica_com_o_mesmo_cadastro(vigente, monkeypatch):
    v = _vigente() if vigente else None
    vistos = []

    def regra(argumentos, vigente=None):
        vistos.append((list(argumentos), vigente))
        raise ValueError("recusado pela regra única")
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", regra)
    with pytest.raises(ValueError) as e:
        main.estimativa_do_pedido(["academico", "--banco", "vies", "--termos", "LA1"], vigente=v)
    assert str(e.value) == "recusado pela regra única"
    assert len(vistos) == 1 and vistos[0][0] == ["academico", "--banco", "vies", "--termos", "LA1"]
    assert vistos[0][1] is v


@pytest.mark.parametrize("argumentos, ajudante", [
    (["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1"], "_termos_da_execucao"),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "D"], "_conjuntos_da_execucao"),
])
def test_estimativa_usa_os_ajudantes_de_rodar_com_o_cadastro(argumentos, ajudante, monkeypatch):
    v = _vigente()
    vistos = []
    original = getattr(main, ajudante)

    def espiao(args, vigente=None):
        vistos.append(vigente)
        return original(args, vigente=vigente)
    monkeypatch.setattr(main, ajudante, espiao)
    main.estimativa_do_pedido(list(argumentos), vigente=v)
    assert vistos and all(x is v for x in vistos)


def test_estimativa_com_cadastro_nao_abre_banco_nem_grava(tmp_path, monkeypatch):
    monkeypatch.setattr(RepositorioSQLite, "registrar_termo_temporario",
                        lambda *a, **k: pytest.fail("a estimativa não grava termo temporário"))
    monkeypatch.setattr(main, "_cadastro_vigente", lambda *a, **k: pytest.fail("a estimativa não lê o cadastro"))
    r = main.estimativa_do_pedido(["academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "nova consulta"],
                                  vigente=_vigente())
    assert r.chamadas_maximas == N_VIGENTE + 1


# ---------------------------------------------------------------- 1.2 executar-pedido valida pelo cadastro do vies

LIT_D = ["buscar-literatura", "--banco", "vies", "--conjunto", "D", "--limite", "1"]
LIT_A = ["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1"]


@pytest.fixture
def pedido_pago(ambiente, monkeypatch):
    """Chave geral ligada, fora do Job da nuvem; devolve a função que cria um pedido confirmado no banco vies."""
    import config.execucao_paga as CEP
    monkeypatch.setattr(CEP, "EXECUCAO_PAGA_PELO_PAINEL", True)
    monkeypatch.delenv("CLOUD_RUN_EXECUTION", raising=False)
    monkeypatch.delenv("DB_BACKEND", raising=False)
    return _pedido_confirmado


def _pedido_confirmado(argumentos):
    with banco_escolhido("vies"):
        repo = main.Fabrica().repo
    try:
        pid = repo.criar_pedido_execucao_paga(usuario_id=7, login="u7", banco="vies", argumentos=list(argumentos),
                                              estimativa_usd=0.5, codigo="ABCD2345", codigo_sal="ab" * 16,
                                              agora="2026-12-05T09:00:00+00:00")
        r = repo.confirmar_pedido_execucao_paga(pedido_id=pid, usuario_id=7, digitado="ABCD2345",
                                                agora="2026-12-05T09:05:00+00:00", chave_geral=True,
                                                estado_concessao="vigente", teto_execucao_usd=1.0,
                                                limite_mensal_usuario_usd=5.0, teto_mensal_global_usd=20.0)
        assert r["resultado"] == "confirmado"
        return pid
    finally:
        repo.fechar()


def _situacao_do_pedido(caminho, pid):
    r = RepositorioSQLite(caminho)
    try:
        p = r.pedido_execucao_paga(pid)
        hist = [(h["de_estado"], h["para_estado"], h["detalhe"]) for h in r.historico_pedido_execucao_paga(pid)]
        return p["estado"], hist
    finally:
        r.fechar()


def _vigente_lido(caminho):
    r = RepositorioSQLite(caminho)
    try:
        return CT.vigente_do_cadastro(*r.cadastro_termos())
    finally:
        r.fechar()


@pytest.mark.parametrize("mudancas, com_cadastro", [
    pytest.param(("D", "arquivar LA2"), True, id="cadastro-com-termos"),
    pytest.param(("vazio",), False, id="cadastro-vazio"),
])
def test_executar_pedido_valida_com_o_cadastro_lido_uma_vez(mudancas, com_cadastro, pedido_pago, ambiente, monkeypatch):
    vies = _vies(ambiente)
    pid = pedido_pago(LIT_A)
    _cadastro(vies, *mudancas)
    esperado = _vigente_lido(vies) if com_cadastro else None
    leituras = []
    original = RepositorioSQLite.cadastro_termos
    monkeypatch.setattr(RepositorioSQLite, "cadastro_termos", lambda self: leituras.append(1) or original(self))
    vistos = []

    def regra(*a, **k):
        vistos.append((a, k, len(leituras)))
        raise ValueError("parou na validação")
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", regra)
    monkeypatch.setattr(main, "rodar", lambda *a, **k: pytest.fail("a recusa não roda a etapa"))
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == "parou na validação"
    assert vistos == [((LIT_A,), {"vigente": esperado}, 1)]
    assert _situacao_do_pedido(vies, pid)[0] == "falhou"


def test_executar_pedido_aceita_conjunto_criado_no_cadastro(pedido_pago, ambiente, monkeypatch):
    """Um pedido de um conjunto criado no painel, aceito pelo painel, roda: a validação da execução usa o cadastro."""
    vies = _vies(ambiente)
    pid = pedido_pago(LIT_D)
    _cadastro(vies, "D")
    _cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    estado, _ = _situacao_do_pedido(vies, pid)
    assert estado == "concluido"
    assert [t for (t,) in _consulta(vies, "SELECT texto FROM execucao_consultas ORDER BY ordem")] == [TEXTO_D[k] for k in ("LD1", "LD2", "LD10")]


def test_executar_pedido_no_banco_real_nao_le_o_cadastro(pedido_pago, ambiente, monkeypatch):
    pid = pedido_pago(LIT_A)
    _cadastro(_vies(ambiente), "D")
    monkeypatch.setattr(RepositorioSQLite, "cadastro_termos", lambda *a, **k: pytest.fail("o banco real não lê o cadastro"))
    monkeypatch.setattr(main, "rodar", lambda *a, **k: pytest.fail("não roda"))
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "executar-pedido", "--pedido", str(pid), "--banco", "real")
    assert str(e.value) == T_BANCO
    assert _situacao_do_pedido(_vies(ambiente), pid)[0] == "confirmado"


def test_executar_pedido_com_valor_invalido_no_cadastro_falha_sem_chamada(pedido_pago, ambiente, monkeypatch):
    vies = _vies(ambiente)
    pid = pedido_pago(LIT_A)
    _cadastro(vies)
    c = sqlite3.connect(vies)
    c.execute("UPDATE termos_cadastro SET codigo=x'5800' WHERE codigo='LA2'")
    c.commit()
    c.close()
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", lambda *a, **k: pytest.fail("não valida"))
    monkeypatch.setattr(main, "rodar", lambda *a, **k: pytest.fail("não roda"))
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == M_INVALIDO_GERAL
    estado, hist = _situacao_do_pedido(vies, pid)
    assert estado == "falhou" and hist[-1] == ("em_execucao", "falhou", M_INVALIDO_GERAL)
    assert _consulta(vies, "SELECT COUNT(*) FROM chamadas") == [(0,)] and _n_execucoes(vies) == 0


def test_executar_pedido_com_texto_invalido_no_cadastro_falha_sem_chamada(pedido_pago, ambiente, monkeypatch):
    """Um texto gravado que não é texto não quebra a leitura do cadastro: o pedido termina como falhou com a mensagem do
    termo, sem chamada paga e sem execução."""
    vies = _vies(ambiente)
    pid = pedido_pago(LIT_A)
    _cadastro(vies)
    c = sqlite3.connect(vies)
    c.execute("UPDATE termos_cadastro SET texto=x'5800' WHERE codigo='LA2'")
    c.commit()
    c.close()
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == M_INVALIDO_LA2
    estado, hist = _situacao_do_pedido(vies, pid)
    assert estado == "falhou" and hist[-1] == ("em_execucao", "falhou", M_INVALIDO_LA2)
    assert _consulta(vies, "SELECT COUNT(*) FROM chamadas") == [(0,)] and _n_execucoes(vies) == 0


@pytest.mark.parametrize("mudancas", [
    pytest.param(("arquivar todos",), id="todos-os-termos-arquivados"),
    pytest.param(("arquivar conjuntos",), id="todos-os-conjuntos-arquivados"),
])
def test_executar_pedido_sem_termo_ativo_valida_pela_configuracao_e_falha(mudancas, pedido_pago, ambiente, monkeypatch):
    vies = _vies(ambiente)
    pid = pedido_pago(LIT_A)
    _cadastro(vies, *mudancas)
    vistos = []
    original = main.validar_argumentos_do_pedido

    def espiao(argumentos, **k):
        vistos.append(k)
        return original(argumentos, **k)
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", espiao)
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == M_SEM_ATIVO
    assert vistos == [{"vigente": None}]
    estado, hist = _situacao_do_pedido(vies, pid)
    assert estado == "falhou" and hist[-1] == ("em_execucao", "falhou", M_SEM_ATIVO)
    assert _consulta(vies, "SELECT COUNT(*) FROM chamadas") == [(0,)] and _n_execucoes(vies) == 0


# ---------------------------------------------------------------- 1.3 mapa de termos da triagem e do relatório

MAPA_CADASTRO = {
    **{t.id: t.query for t in CONFIG_TERMOS},
    "LA1": TEXTO_LA1,
    **TEXTO_D,
}
ORDEM_CADASTRO = [t.id for t in CONFIG_TERMOS] + ["LD1", "LD2", "LD10"]

CASOS_MAPA = [
    # (mudanças no cadastro, mapa esperado na ordem)
    pytest.param(("D", "arquivar LA2", "arquivar conjunto B", "texto LA1"),
                 [(k, MAPA_CADASTRO[k]) for k in ORDEM_CADASTRO], id="arquivados-e-novos-entram"),
    pytest.param(("arquivar todos", "texto LA1"), list({**CONFIG_QUERY, "LA1": TEXTO_LA1}.items()),
                 id="todos-arquivados-entram"),
    pytest.param(("texto LA1",), list({**CONFIG_QUERY, "LA1": TEXTO_LA1}.items()), id="texto-editado"),
    pytest.param(("vazio",), list(MAPA_CONFIG_VIES.items()), id="cadastro-vazio-vale-a-configuracao"),
]


class _Parou(Exception):
    pass


def _capturar_triagem(monkeypatch):
    vistos = []

    def falso(repo, fonte, mapas, *a, **k):
        vistos.append(mapas)
        raise _Parou
    monkeypatch.setattr(triagem_escopo, "selecionar", falso)
    return vistos


def _capturar_relatorio(monkeypatch):
    from painel import relatorio
    vistos = []

    def falso(leitura, ufs, termos, *a, **k):
        vistos.append(termos)
        raise _Parou
    monkeypatch.setattr(relatorio, "coletar_dados", falso)
    return vistos


def _temporario(caminho, texto):
    r = RepositorioSQLite(caminho)
    try:
        run_id = r.iniciar_execucao("academico", "h", "{}", "teste00")
        return r.registrar_termo_temporario(texto, run_id, AGORA)
    finally:
        r.fechar()


@pytest.mark.parametrize("mudancas, esperado", CASOS_MAPA)
def test_mapa_da_triagem_do_vies_vem_do_cadastro_com_arquivados(mudancas, esperado, ambiente, monkeypatch):
    vies = _vies(ambiente)
    _cadastro(vies, *mudancas)
    lx = _temporario(vies, "consulta livre da triagem")
    vistos = _capturar_triagem(monkeypatch)
    with pytest.raises(_Parou):
        _cli(monkeypatch, "triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "1", "--estimar")
    (mapas,) = vistos
    assert list(mapas["artigo"].items()) == esperado + [(lx, "consulta livre da triagem")]
    assert mapas["web"] == main._mapas_termos_triagem("vies")["web"]


@pytest.mark.parametrize("mudancas, esperado", CASOS_MAPA)
def test_mapa_do_relatorio_do_vies_vem_do_cadastro_com_arquivados(mudancas, esperado, ambiente, monkeypatch):
    vies = _vies(ambiente)
    _cadastro(vies, *mudancas)
    vistos = _capturar_relatorio(monkeypatch)
    with pytest.raises(_Parou):
        _cli(monkeypatch, "painel-relatorio", "--banco", "vies")
    assert list(vistos[0].items()) == esperado


def test_triagem_le_o_cadastro_uma_vez_e_nao_grava(ambiente, monkeypatch):
    vies = _vies(ambiente)
    _cadastro(vies, "D")
    antes = _consulta(vies, "SELECT codigo, texto, arquivado FROM termos_cadastro ORDER BY codigo")
    leituras = []
    original = RepositorioSQLite.cadastro_termos
    monkeypatch.setattr(RepositorioSQLite, "cadastro_termos", lambda self: leituras.append(1) or original(self))
    monkeypatch.setattr(RepositorioSQLite, "garantir_cadastro", lambda *a, **k: pytest.fail("a triagem não carrega o cadastro"))
    _capturar_triagem(monkeypatch)
    with pytest.raises(_Parou):
        _cli(monkeypatch, "triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "1", "--estimar")
    assert leituras == [1]
    assert _consulta(vies, "SELECT codigo, texto, arquivado FROM termos_cadastro ORDER BY codigo") == antes


def test_relatorio_le_o_cadastro_uma_vez_pela_leitura(ambiente, monkeypatch):
    _cadastro(_vies(ambiente), "D")
    leituras = []
    original = LeituraPainelSQLite.cadastro_termos
    monkeypatch.setattr(LeituraPainelSQLite, "cadastro_termos", lambda self: leituras.append(1) or original(self))
    _capturar_relatorio(monkeypatch)
    with pytest.raises(_Parou):
        _cli(monkeypatch, "painel-relatorio", "--banco", "vies")
    assert leituras == [1]


def test_triagem_e_relatorio_usam_o_mesmo_ajudante(ambiente, monkeypatch):
    """Âncora: um só ajudante (`main._textos_termos_vies`) faz o mapa do cadastro para a triagem e para o relatório."""
    _cadastro(_vies(ambiente), "D")
    vistos_ajudante = []
    monkeypatch.setattr(main, "_textos_termos_vies", lambda fonte: vistos_ajudante.append(fonte) or {"QQ1": "texto qq"})
    triagens = _capturar_triagem(monkeypatch)
    with pytest.raises(_Parou):
        _cli(monkeypatch, "triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "1", "--estimar")
    relatorios = _capturar_relatorio(monkeypatch)
    with pytest.raises(_Parou):
        _cli(monkeypatch, "painel-relatorio", "--banco", "vies")
    assert triagens[0]["artigo"] == {"QQ1": "texto qq"}
    assert relatorios == [{"QQ1": "texto qq"}]
    assert len(vistos_ajudante) == 2
    assert isinstance(vistos_ajudante[0], RepositorioSQLite) and isinstance(vistos_ajudante[1], LeituraPainelSQLite)


@pytest.mark.parametrize("coluna, mensagem", [("texto", M_INVALIDO_LA2), ("codigo", M_INVALIDO_GERAL)])
@pytest.mark.parametrize("comando", ["triagem", "relatorio"])
def test_valor_gravado_que_nao_e_texto_e_recusado_no_mapa(coluna, mensagem, comando, ambiente, monkeypatch):
    """O mapa nunca leva um valor que não é texto nem quebra sem formato: as mesmas mensagens do leitor do cadastro."""
    vies = _vies(ambiente)
    _cadastro(vies)
    c = sqlite3.connect(vies)
    c.execute(f"UPDATE termos_cadastro SET {coluna}=x'5800' WHERE codigo='LA2'")
    c.commit()
    c.close()
    _capturar_triagem(monkeypatch)
    _capturar_relatorio(monkeypatch)
    argv = (("triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "1", "--estimar")
            if comando == "triagem" else ("painel-relatorio", "--banco", "vies"))
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, *argv)
    assert str(e.value) == mensagem


def test_mapa_com_a_mesma_chave_no_temporario_e_no_cadastro_fica_com_o_cadastro():
    mapa = main._mapas_termos_triagem("vies", {"LX1": "texto temporário", "LX2": "outro"},
                                      termos={"LA1": TEXTO_LA1, "LX1": "texto do cadastro"})
    assert mapa["artigo"]["LX1"] == "texto do cadastro"
    assert mapa["artigo"]["LX2"] == "outro" and mapa["artigo"]["LA1"] == TEXTO_LA1
    assert len(mapa["artigo"]) == 3


def test_mapa_direto_aceita_os_textos_do_cadastro():
    mapa = main._mapas_termos_triagem("vies", {"LX1": "livre"}, termos={"LD1": TEXTO_D["LD1"], "LA1": TEXTO_LA1})
    assert list(mapa["artigo"].items()) == [("LD1", TEXTO_D["LD1"]), ("LA1", TEXTO_LA1), ("LX1", "livre")]
    assert mapa["web"] == main._mapas_termos_triagem("vies")["web"]
    assert main._mapas_termos_triagem("vies", {"LX1": "livre"}, termos=None) == main._mapas_termos_triagem("vies", {"LX1": "livre"})


# ---------------------------------------------------------------- o banco real não muda (D207)

def _proibir_leitura_do_cadastro(monkeypatch):
    monkeypatch.setattr(RepositorioSQLite, "cadastro_termos", lambda *a, **k: pytest.fail("o banco real não lê o cadastro"))
    monkeypatch.setattr(LeituraPainelSQLite, "cadastro_termos", lambda *a, **k: pytest.fail("o banco real não lê o cadastro"))


def test_triagem_do_banco_real_usa_a_configuracao(ambiente, monkeypatch):
    _cadastro(ambiente / "data" / "simulado.db", "D", "texto LA1")
    _proibir_leitura_do_cadastro(monkeypatch)
    vistos = _capturar_triagem(monkeypatch)
    with pytest.raises(_Parou):
        _cli(monkeypatch, "triar-escopo", "--simulado", "--fonte", "artigos", "--amostra", "1", "--estimar")
    assert vistos[0]["artigo"] == MAPA_CONFIG_REAL


def test_relatorio_do_banco_real_usa_a_configuracao(ambiente, monkeypatch):
    _cadastro(_real(ambiente), "D", "texto LA1")
    _proibir_leitura_do_cadastro(monkeypatch)
    vistos = _capturar_relatorio(monkeypatch)
    with pytest.raises(_Parou):
        _cli(monkeypatch, "painel-relatorio")
    assert list(vistos[0].items()) == list(MAPA_CONFIG_REAL.items())


# ---------------------------------------------------------------- PostgreSQL: o mesmo mapa

@pytest.mark.postgres
def test_no_postgres_o_mapa_do_cadastro_e_o_mesmo(pg_url, tmp_path):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    from adaptadores.repositorio_postgres import RepositorioPostgres
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        chaves = CX.chaves_do_banco(pool)
        r = RepositorioPostgres(pool, chaves)
        r.garantir_cadastro(C.CONJUNTOS_LITERATURA, AGORA)
        r.conn.execute("UPDATE termos_cadastro SET arquivado=1 WHERE codigo='LA2'")
        r.conn.execute("UPDATE conjuntos_termos SET arquivado=1 WHERE nome='B'")
        r.conn.execute("UPDATE termos_cadastro SET texto=? WHERE codigo='LA1'", (TEXTO_LA1,))
        r.conn.commit()
        do_repo = main._textos_termos_vies(r)
        da_leitura = main._textos_termos_vies(LeituraPainelPostgres(pool, chaves))
    finally:
        pool.close()
    esperado = {**CONFIG_QUERY, "LA1": TEXTO_LA1}
    assert list(do_repo.items()) == list(esperado.items())
    assert list(da_leitura.items()) == list(esperado.items())
