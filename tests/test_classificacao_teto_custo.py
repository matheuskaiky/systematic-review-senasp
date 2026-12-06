"""Teto de custo (--max-custo) da classificação estadual: a estimativa do custo máximo de uma chamada, a parada antes da
chamada que passaria do teto, a ligação na linha de comando (classificar e pipeline-uf) e a retomada."""
import inspect
import json
import logging
import sqlite3
import sys

import pytest

import config.settings as S
import main
from adaptadores.bruto_local import BrutoLocal
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores.simulados import ClassificadorSimulado, ExtratorSimulado, FetcherSimulado, _reg
from aplicacao import busca_web, classificacao, download
from aplicacao.comum import registrar_chamada
from config import consultas as C
from config import triagem_escopo as TE
from dados_metricas import Busca4Urls, _consulta_pi, _novo_run, _params

PRECOS = {"entrada": 1.0, "saida": 2.0}
TEXTO_AJUDA = ("teto de custo da execução em US$, conferido antes de cada chamada de classificação "
               "(sem teto se omitido)")
TEXTO_SEM_PRECO = ("--max-custo exige os preços por milhão de tokens e o máximo de tokens de saída do classificador "
                   "em config/settings.py.")
TEXTO_VALUE_ERROR = "max_custo_usd exige precos, tokens_saida_max e caracteres_por_token"
METRICAS_TETO = ("classificacao_parou_por_custo", "classificacao_custo_estimado_proxima_chamada_usd",
                 "classificacao_teto_custo_usd")
N_ITENS = 4                                     # Busca4Urls: /pi/1 a /pi/4, todos baixados e classificáveis


# ============ 1. estimativa do custo máximo de uma chamada (domínio) ============
@pytest.mark.parametrize("textos, precos, tokens_saida, cpt, esperado", [
    (("a" * 34,), PRECOS, 100, 3.4, 0.00021),                         # exemplo: 10 tokens de entrada + 100 de saída
    ((), PRECOS, 100, 3.4, 200 / 1_000_000),                          # sem textos: só a parte da saída
    (("a" * 35,), {"entrada": 1.0, "saida": 0.0}, 0, 3.4, 11 / 1_000_000),     # 10,29 tokens -> 11 (teto, não truncado)
    (("a" * 18, "a" * 18), {"entrada": 1.0, "saida": 0.0}, 0, 3.4, 11 / 1_000_000),  # soma antes do teto: 11, não 6 + 6
])
def test_custo_maximo_da_chamada(textos, precos, tokens_saida, cpt, esperado):
    from dominio.precos import custo_maximo_chamada_usd
    assert custo_maximo_chamada_usd(textos, precos, tokens_saida, cpt) == pytest.approx(esperado, rel=1e-12, abs=0)


# ============ 2. teto na etapa de classificação (aplicação) ============
class ClassificadorDeCusto(ClassificadorSimulado):
    """Classificador simulado que grava `custo` como custo da chamada e guarda as instruções recebidas."""

    def __init__(self, custo):
        self.custo, self.instrucoes = custo, []

    @property
    def chamadas(self):
        return len(self.instrucoes)

    def classificar(self, entrada, instr):
        self.instrucoes.append(instr)
        res = super().classificar(entrada, instr)
        res.chamada.custo_usd = self.custo
        return res


class RepoProibido:
    """Repositório que falha em qualquer leitura ou escrita."""

    def __getattr__(self, nome):
        raise AssertionError(f"repositório usado antes da validação: {nome}")


@pytest.fixture
def silencio():
    logging.disable(logging.CRITICAL)
    yield
    logging.disable(logging.NOTSET)


@pytest.fixture
def cenario(tmp_path):
    """4 itens baixados numa execução de origem e uma execução de classificação nova, sem custo gravado."""
    repo = RepositorioSQLite(tmp_path / "cl.db")
    bruto = BrutoLocal(tmp_path / "raw")
    origem = _novo_run(repo, "baixar")
    busca_web.executar(repo, bruto, Busca4Urls(), origem, _consulta_pi(), C.PERFIS_BUSCA_WEB, [], 0)
    download.executar(repo, bruto, FetcherSimulado(), ExtratorSimulado(), origem, origem, C.POLITICA_DOWNLOAD, [], 0,
                      ufs={"PI"})
    run = _novo_run(repo, "classificar")
    return repo, bruto, origem, run


@pytest.fixture
def estimador(monkeypatch):
    """Troca a estimativa usada pela etapa por uma fixa (US$ 0,01) e guarda os argumentos de cada chamada."""
    chamadas = []

    def falso(textos, precos, tokens_saida_max, caracteres_por_token):
        chamadas.append((tuple(textos), precos, tokens_saida_max, caracteres_por_token))
        return 0.01
    monkeypatch.setattr(classificacao, "custo_maximo_chamada_usd", falso)
    return chamadas


def _classificar(cenario, classificador, max_custo_usd, precos=PRECOS, tokens_saida_max=100, caracteres_por_token=3.4,
                 repo=None):
    repo_c, bruto, origem, run = cenario
    classificacao.executar(repo if repo is not None else repo_c, bruto, classificador, run, origem, _params(), C.UFS, [],
                           0, ufs={"PI"}, max_custo_usd=max_custo_usd, precos=precos,
                           tokens_saida_max=tokens_saida_max, caracteres_por_token=caracteres_por_token)


def _metricas(repo, run):
    return {r[0]: r[1] for r in repo.conn.execute("SELECT chave, valor FROM metricas_run WHERE run_id=?", (run,))}


def test_teto_para_antes_da_chamada_que_passaria_dele(cenario, estimador, caplog):
    repo, _, _, run = cenario
    cl = ClassificadorDeCusto(0.01)
    with caplog.at_level(logging.WARNING):
        _classificar(cenario, cl, 0.025)
    assert cl.chamadas == 2                                          # 0,01 + 0,01 = 0,02; a terceira daria 0,03
    m = _metricas(repo, run)
    assert m["classificacao_parou_por_custo"] == 1
    assert m["classificacao_custo_estimado_proxima_chamada_usd"] == pytest.approx(0.01)
    assert m["classificacao_teto_custo_usd"] == pytest.approx(0.025)
    ordem = [r[0] for r in repo.conn.execute(
        "SELECT chave FROM metricas_run WHERE run_id=? AND chave IN (?,?,?) ORDER BY rowid", (run, *METRICAS_TETO))]
    assert ordem == list(METRICAS_TETO)
    avisos = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    parada = [a for a in avisos if "parada antes da chamada" in a]
    assert len(parada) == 1 and parada[0].startswith("[classify PI ")
    assert parada[0].endswith("] parada antes da chamada: custo acumulado US$ 0.0200 + estimativa US$ 0.0100 "
                              "passaria do teto de US$ 0.0250 (--max-custo)")
    # as métricas do fim da etapa ainda são gravadas e confirmadas no banco
    outra = sqlite3.connect(repo.conn.execute("PRAGMA database_list").fetchone()[2])
    finais = dict(outra.execute("SELECT chave, valor FROM metricas_run WHERE run_id=?", (run,)).fetchall())
    assert finais["classificacao_ignorados_sem_texto"] == 0 and finais["classificacao_parou_por_custo"] == 1


def test_teto_igual_ao_acumulado_ainda_chama(cenario, estimador, silencio):
    cl = ClassificadorDeCusto(0.01)
    _classificar(cenario, cl, 0.02)                                  # 0,01 + 0,01 == 0,02: não passa do teto
    assert cl.chamadas == 2


def test_custo_ja_gravado_na_execucao_conta_no_acumulado(cenario, estimador, silencio):
    repo, bruto, _, run = cenario
    anterior = _reg("simulado", "buscar", raw=b"{}", custo_usd=0.015)
    registrar_chamada(repo, bruto, run, "busca_web", "consulta_web", "anterior", "chave-anterior", anterior, [])
    repo.confirmar()
    cl = ClassificadorDeCusto(0.01)
    _classificar(cenario, cl, 0.025)                                 # 0,015 + 0,01 = 0,025 chama; + 0,01 passa
    assert cl.chamadas == 1


@pytest.mark.parametrize("custo", [None, True, float("nan"), float("inf"), -1.0, "0.001"],
                         ids=["none", "bool", "nan", "inf", "negativo", "texto"])
def test_custo_gravado_invalido_soma_a_estimativa(cenario, estimador, silencio, custo):
    cl = ClassificadorDeCusto(custo)
    _classificar(cenario, cl, 0.025)
    assert cl.chamadas == 2


@pytest.mark.parametrize("custo, chamadas", [
    (0, N_ITENS),                     # inteiro válido: soma 0, nunca chega ao teto (a estimativa daria 2 chamadas)
    (2_000_000, 1),                   # inteiro acima de 1.000.000: conta como 1.000.000, para antes da segunda
    (1e300, 1),                       # real enorme: idem
], ids=["int-zero", "int-enorme", "float-enorme"])
def test_custo_gravado_valido_inteiro_ou_enorme(cenario, estimador, silencio, custo, chamadas):
    cl = ClassificadorDeCusto(custo)
    _classificar(cenario, cl, 0.025)
    assert cl.chamadas == chamadas


def test_custo_gravado_menor_que_a_estimativa_soma_o_real(cenario, estimador, silencio):
    repo, _, _, run = cenario
    cl = ClassificadorDeCusto(0.001)
    _classificar(cenario, cl, 0.025)                                 # 0,001 por chamada: nunca chega a 0,025
    assert cl.chamadas == N_ITENS
    assert not set(METRICAS_TETO) & set(_metricas(repo, run))


def test_sem_teto_nada_muda(cenario, estimador, silencio, monkeypatch):
    repo, _, _, run = cenario
    leituras = []
    original = repo.custo_execucao
    monkeypatch.setattr(repo, "custo_execucao", lambda r: leituras.append(r) or original(r))
    cl = ClassificadorDeCusto(0.01)
    _classificar(cenario, cl, None)
    assert cl.chamadas == N_ITENS
    assert not set(METRICAS_TETO) & set(_metricas(repo, run))
    assert estimador == [] and leituras == []


@pytest.mark.parametrize("faltando", ["precos", "tokens_saida_max", "caracteres_por_token"])
def test_teto_sem_precos_tokens_ou_caracteres_e_value_error(cenario, estimador, silencio, faltando):
    ok = ClassificadorDeCusto(0.0)
    _classificar(cenario, ok, 100.0)                                 # com os quatro valores a etapa roda
    assert ok.chamadas == N_ITENS
    cl = ClassificadorDeCusto(0.0)
    argumentos = {"precos": PRECOS, "tokens_saida_max": 100, "caracteres_por_token": 3.4, faltando: None}
    with pytest.raises(ValueError) as e:
        _classificar(cenario, cl, 0.5, repo=RepoProibido(), **argumentos)
    assert str(e.value) == TEXTO_VALUE_ERROR
    assert cl.chamadas == 0


def test_estimativa_recebe_instrucoes_esquema_e_parametros(cenario, estimador, silencio):
    cl = ClassificadorDeCusto(0.0)
    precos = {"entrada": 3.0, "saida": 5.0}
    _classificar(cenario, cl, 100.0, precos=precos, tokens_saida_max=321, caracteres_por_token=2.5)
    assert cl.chamadas == N_ITENS and len(estimador) == N_ITENS
    esquema = json.dumps(_params().esquema, ensure_ascii=False)
    for instr, (textos, p, tokens, cpt) in zip(cl.instrucoes, estimador):
        assert textos == (instr.sistema, instr.usuario, esquema)
        assert (p, tokens, cpt) == (precos, 321, 2.5)


# ============ 3. linha de comando ============
@pytest.fixture
def cli(ambiente_cli, monkeypatch):
    """Ambiente da linha de comando isolado em tmp_path, sem pausas; o banco simulado fica em tmp_path/data."""
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "busca.db")
    monkeypatch.setitem(S.OPCOES["local"], "raiz", ambiente_cli / "data" / "raw")
    logging.disable(logging.CRITICAL)
    yield ambiente_cli
    logging.disable(logging.NOTSET)


def _rodar(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["main.py", *argv])
    main.main()


def _banco(amb):
    return sqlite3.connect(amb / "data" / "simulado.db")


def _n_execucoes(amb):
    caminho = amb / "data" / "simulado.db"
    if not caminho.exists():
        return 0
    with sqlite3.connect(caminho) as b:
        tem = b.execute("SELECT 1 FROM sqlite_master WHERE name='execucoes'").fetchone()
        return b.execute("SELECT COUNT(*) FROM execucoes").fetchone()[0] if tem else 0


def _download(amb, monkeypatch):
    """busca-web e baixar simulados de PI; devolve o run_id do download."""
    _rodar(monkeypatch, "busca-web", "--simulado", "--ufs", "PI", "--limite", "1")
    busca = _banco(amb).execute("SELECT run_id FROM execucoes WHERE comando LIKE 'busca-web%'").fetchone()[0]
    _rodar(monkeypatch, "baixar", "--simulado", "--ufs", "PI", "--de", busca)
    return _banco(amb).execute("SELECT run_id FROM execucoes WHERE comando LIKE 'baixar%'").fetchone()[0]


def _capturar_executar(monkeypatch):
    """Troca a etapa de classificação por uma que só guarda os argumentos (ligados pelos nomes da função real)."""
    real = classificacao.executar
    recebidos = []

    def falso(*a, **kw):
        recebidos.append(inspect.signature(real).bind(*a, **kw).arguments)
    monkeypatch.setattr(main.classificacao, "executar", falso)
    return recebidos


@pytest.mark.parametrize("valor", ["0", "-1", "nan", "inf", "abc"])
def test_max_custo_invalido_e_erro_do_argparse(cli, monkeypatch, valor):
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "classificar", "--simulado", "--de", "x", "--max-custo", valor)
    assert e.value.code == 2


@pytest.mark.parametrize("comando", ["baixar", "busca-web", "academico", "tudo"])
def test_outros_comandos_nao_aceitam_max_custo(cli, monkeypatch, comando):
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, comando, "--simulado", "--max-custo", "1")
    assert e.value.code == 2


@pytest.mark.parametrize("comando", ["classificar", "pipeline-uf"])
def test_ajuda_do_max_custo(capsys, comando):
    with pytest.raises(SystemExit) as e:
        main.construir_parser().parse_args([comando, "--help"])
    assert e.value.code == 0
    texto = " ".join(capsys.readouterr().out.split())
    assert "--max-custo" in texto and TEXTO_AJUDA in texto


def test_constante_da_recusa_sem_preco():
    assert main.M_MAX_CUSTO_SEM_PRECO == TEXTO_SEM_PRECO


def test_sem_precos_recusa_sem_criar_execucao(cli, monkeypatch):
    dl = _download(cli, monkeypatch)
    monkeypatch.setattr(main, "_precos_triagem", lambda: None)
    antes = _n_execucoes(cli)
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "classificar", "--simulado", "--de", dl, "--max-custo", "0.5")
    assert e.value.code == TEXTO_SEM_PRECO
    assert _n_execucoes(cli) == antes


def test_pipeline_uf_sem_precos_recusa_sem_criar_execucao(cli, monkeypatch):
    monkeypatch.setattr(main, "_precos_triagem", lambda: None)
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "pipeline-uf", "--simulado", "--ufs", "PI", "--limite", "1", "--max-custo", "0.5")
    assert e.value.code == TEXTO_SEM_PRECO
    assert _n_execucoes(cli) == 0


@pytest.mark.parametrize("opcoes", [
    {},                                                  # nenhuma das duas chaves
    {"max_tokens_saida": True},
    {"max_tokens_saida": 0},
    {"max_tokens_saida": "4096"},
    {"max_tokens_saida": None, "max_tokens": 4096},      # a chave presente decide, mesmo inválida
    {"max_tokens": True},
    {"max_tokens": 0},
    {"max_tokens": "4096"},
], ids=["ausente", "saida-bool", "saida-zero", "saida-texto", "saida-nula", "max-bool", "max-zero", "max-texto"])
def test_maximo_de_tokens_invalido_recusa(cli, monkeypatch, opcoes):
    dl = _download(cli, monkeypatch)
    monkeypatch.setattr(main, "_precos_triagem", lambda: {"entrada": 1.0, "saida": 2.0})
    monkeypatch.setattr(main, "_opcoes_llm", lambda: dict(opcoes))
    antes = _n_execucoes(cli)
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "classificar", "--simulado", "--de", dl, "--max-custo", "0.5")
    assert e.value.code == TEXTO_SEM_PRECO
    assert _n_execucoes(cli) == antes


@pytest.mark.parametrize("precos", [
    {"entrada": float("nan"), "saida": 2.0},
    {"entrada": 1.0, "saida": -1.0},
    {"entrada": True, "saida": 2.0},
    {"entrada": 1.0, "saida": "2.0"},
    {"entrada": 1.0},
    {"entrada": 1_000_001.0, "saida": 2.0},
], ids=["nan", "negativo", "bool", "texto", "sem-saida", "acima-do-maximo"])
def test_precos_invalidos_recusam(cli, monkeypatch, precos):
    dl = _download(cli, monkeypatch)
    monkeypatch.setattr(main, "_precos_triagem", lambda: dict(precos))
    antes = _n_execucoes(cli)
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "classificar", "--simulado", "--de", dl, "--max-custo", "0.5")
    assert e.value.code == TEXTO_SEM_PRECO
    assert _n_execucoes(cli) == antes


def test_listar_com_teto_e_maximo_de_tokens_invalido_lista(cli, monkeypatch, capsys):
    dl = _download(cli, monkeypatch)
    monkeypatch.setattr(main, "_precos_triagem", lambda: {"entrada": 1.0, "saida": 2.0})
    monkeypatch.setattr(main, "_opcoes_llm", lambda: {})
    capsys.readouterr()
    _rodar(monkeypatch, "classificar", "--simulado", "--de", dl, "--listar", "--max-custo", "0.5")
    assert "Seriam classificados:" in capsys.readouterr().out


def test_listar_com_teto_e_sem_precos_lista(cli, monkeypatch, capsys):
    dl = _download(cli, monkeypatch)
    monkeypatch.setattr(main, "_precos_triagem", lambda: None)
    capsys.readouterr()
    _rodar(monkeypatch, "classificar", "--simulado", "--de", dl, "--listar", "--max-custo", "0.5")
    assert "Seriam classificados:" in capsys.readouterr().out


@pytest.mark.parametrize("opcoes, tokens", [
    ({"max_tokens_saida": 321}, 321),
    ({"max_tokens": 77}, 77),
], ids=["max_tokens_saida", "max_tokens"])
def test_ligacao_dos_quatro_valores(cli, monkeypatch, opcoes, tokens):
    dl = _download(cli, monkeypatch)
    precos = {"entrada": 7.0, "saida": 9.0}
    monkeypatch.setattr(main, "_precos_triagem", lambda: precos)
    monkeypatch.setattr(main, "_opcoes_llm", lambda: dict(opcoes))
    recebidos = _capturar_executar(monkeypatch)
    _rodar(monkeypatch, "classificar", "--simulado", "--de", dl, "--max-custo", "0.5")
    assert len(recebidos) == 1
    kw = recebidos[0]
    assert kw["max_custo_usd"] == 0.5 and kw["precos"] == precos
    assert kw["tokens_saida_max"] == tokens and kw["caracteres_por_token"] == TE.CARACTERES_POR_TOKEN


def test_sem_max_custo_a_etapa_recebe_teto_nulo(cli, monkeypatch):
    dl = _download(cli, monkeypatch)
    recebidos = _capturar_executar(monkeypatch)
    _rodar(monkeypatch, "classificar", "--simulado", "--de", dl)
    assert len(recebidos) == 1 and recebidos[0]["max_custo_usd"] is None


def test_pipeline_uf_para_pelo_teto(cli, monkeypatch):
    _rodar(monkeypatch, "pipeline-uf", "--simulado", "--ufs", "PI", "--limite", "1", "--max-custo", "1e-9")
    b = _banco(cli)
    run = b.execute("SELECT run_id FROM execucoes WHERE comando LIKE 'pipeline-uf%'").fetchone()[0]
    assert b.execute("SELECT valor FROM metricas_run WHERE run_id=? AND chave='classificacao_parou_por_custo'",
                     (run,)).fetchone()[0] == 1
    assert b.execute("SELECT COUNT(*) FROM chamadas WHERE run_id=? AND etapa='classificacao'", (run,)).fetchone()[0] == 0


# ---------- retomada ----------
def _run_classificar(amb, monkeypatch, dl, *extra):
    _rodar(monkeypatch, "classificar", "--simulado", "--de", dl, *extra)
    return _banco(amb).execute("SELECT run_id FROM execucoes WHERE comando LIKE 'classificar%' "
                               "ORDER BY iniciado_em DESC, rowid DESC").fetchone()[0]


def test_retomar_sem_max_custo_recusa(cli, monkeypatch):
    dl = _download(cli, monkeypatch)
    run = _run_classificar(cli, monkeypatch, dl, "--max-custo", "0.5")
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "classificar", "--simulado", "--retomar", run)
    assert e.value.code == ("Esta execução foi criada com --max-custo 0.5. Ao retomar, repita --max-custo 0.5: "
                            "sem ele a retomada não teria teto de custo.")


@pytest.mark.parametrize("outro", ["100", "0.1"])
def test_retomar_com_outro_max_custo_recusa(cli, monkeypatch, outro):
    dl = _download(cli, monkeypatch)
    run = _run_classificar(cli, monkeypatch, dl, "--max-custo", "0.5")
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "classificar", "--simulado", "--retomar", run, "--max-custo", outro)
    assert e.value.code == ("Esta execução foi criada com --max-custo 0.5. Ao retomar, repita --max-custo 0.5: "
                            "sem ele a retomada não teria teto de custo.")


def test_retomar_repetindo_max_custo_segue(cli, monkeypatch):
    dl = _download(cli, monkeypatch)
    run = _run_classificar(cli, monkeypatch, dl, "--max-custo", "0.5")
    recebidos = _capturar_executar(monkeypatch)
    _rodar(monkeypatch, "classificar", "--simulado", "--retomar", run, "--max-custo", "0.5")
    assert len(recebidos) == 1 and recebidos[0]["max_custo_usd"] == 0.5


def test_retomar_execucao_criada_sem_teto_segue(cli, monkeypatch):
    dl = _download(cli, monkeypatch)
    run = _run_classificar(cli, monkeypatch, dl)
    recebidos = _capturar_executar(monkeypatch)
    _rodar(monkeypatch, "classificar", "--simulado", "--retomar", run)
    assert len(recebidos) == 1 and recebidos[0]["max_custo_usd"] is None


@pytest.mark.parametrize("extra", [(), ("--max-custo", "0.5"), ("--max-custo", "100")],
                         ids=["sem-teto", "teto-0.5", "teto-100"])
def test_retomar_com_argumentos_ilegiveis_e_recusado(cli, monkeypatch, extra):
    dl = _download(cli, monkeypatch)
    run = _run_classificar(cli, monkeypatch, dl, "--max-custo", "0.5")
    with _banco(cli) as b:
        b.execute("UPDATE execucoes SET ambiente_json='{' WHERE run_id=?", (run,))
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "classificar", "--simulado", "--retomar", run, "--limite", "1", *extra)
    assert e.value.code == (f"Os argumentos gravados da execução {run} estão ilegíveis: "
                            "não dá para conferir o --max-custo da retomada.")


def test_retomar_sem_limite_nem_max_custo_mostra_o_limite_primeiro(cli, monkeypatch):
    dl = _download(cli, monkeypatch)
    run = _run_classificar(cli, monkeypatch, dl, "--limite", "2", "--max-custo", "0.5")
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "classificar", "--simulado", "--retomar", run)
    assert str(e.value.code).startswith("Esta execução foi criada com --limite 2. Ao retomar, repita --limite 2")
