"""Triagem de escopo do banco `vies` por pedido pago: `triar-escopo` passa a ser um comando que o painel pode pedir e o
`executar-pedido` roda. O pedido é conferido pela mesma regra única (`main.validar_argumentos_do_pedido`): só por
amostra (`--amostra` ou `--limite`, cada um de 1 a 100000), sem `--tudo`, `--estimar`, `--curta`, `--simulado` ou
`--retomar`, com as combinações que a própria triagem do `vies` recusa. A estimativa não abre o banco: as chamadas
máximas são os lotes da maior seleção possível e o custo máximo é o teto da própria triagem (`--max-custo` ou o padrão
do `vies`), porque a triagem para antes de passar dele. O `executar-pedido` chama `triar_escopo` (não `rodar`), e a
triagem liga a execução ao pedido logo depois de criá-la, antes de qualquer chamada ao modelo."""
import sqlite3
import sys

import pytest

import config.execucao_paga as CEP
import main
from adaptadores import simulados
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao.estimativa_coleta import Estimativa
from composicao import Fabrica, banco_escolhido
from config import triagem_escopo as TE
from dominio import execucao_paga as EP

T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
T_BANCO = "Execuções pagas pelo painel não existem neste banco."
T_NAO_EXECUTADO = "O painel ainda não executa o comando {comando}; nada foi executado."
T_SEM_EXECUCAO = "Nenhuma execução foi criada; o pedido foi marcado como falhou."
T_TERMINOU = "A execução terminou com o estado {estado}; o pedido foi marcado como falhou."
CRIADO = "2026-12-15T12:00:00+00:00"
CONF = "2026-12-15T12:05:00+00:00"
BASE = ["triar-escopo", "--banco", "vies"]


def _v(*resto):
    return BASE + list(resto)


# ---------------------------------------------------------------- comando executável

def test_triar_escopo_entra_na_lista_dos_comandos_executaveis():
    assert EP.COMANDOS_EXECUTAVEIS_POR_PEDIDO == ("academico", "buscar-literatura", "triar-escopo", "busca-web",
                                                  "baixar", "classificar", "pipeline-uf",
                                                  "matriz-buscar-documentos", "matriz-preencher", "indexar-embeddings")


# ---------------------------------------------------------------- regra única: aceitos

@pytest.mark.parametrize("argumentos, campos", [
    (_v("--fonte", "artigos", "--amostra", "5"), {"fonte": "artigos", "amostra": 5, "limite": None}),
    (_v("--fonte", "referencias", "--limite", "3"), {"fonte": "referencias", "amostra": None, "limite": 3}),
    (_v("--fonte", "artigos", "--amostra", "5", "--limite", "2"), {"amostra": 5, "limite": 2}),
    (_v("--fonte", "artigos", "--amostra", "100000"), {"amostra": 100000}),                       # o máximo
    (_v("--fonte", "artigos", "--limite", "100000"), {"limite": 100000}),
    (_v("--fonte", "artigos", "--amostra", "0005"), {"amostra": 5}),                              # zeros à esquerda: int()
    (_v("--fonte", "artigos", "--amostra", "8", "--estratificar", "--semente", "s1", "--lote", "25",
        "--max-custo", "1.5", "--refazer"),
     {"estratificar": True, "semente": "s1", "lote": 25, "max_custo": 1.5, "refazer": True}),
    (_v("--fonte", "artigos", "--amostra", "2", "--lote", "1"), {"lote": 1}),                    # lote: o mínimo
    (_v("--fonte", "referencias", "--amostra", "2", "--max-custo", "0.01"), {"max_custo": 0.01}),
    (_v("--fonte", "referencias", "--amostra", "2", "--max-custo", "1000000000"), {"max_custo": 1e9}),  # MAX_VALOR_USD
    (_v("--fonte", "artigos", "--amostra", "2", "--semente", "a" * 64), {"semente": "a" * 64}),  # semente: o máximo
    (_v("--fonte", "artigos", "--amostra", "2", "--semente", "S.1_-x"), {"semente": "S.1_-x"}),
    (_v("--fonte", "artigos", "--amostra", "2"), {"semente": "triagem-escopo"}),                 # o padrão da CLI
])
def test_pedido_de_triagem_aceito(argumentos, campos):
    ns = main.validar_argumentos_do_pedido(list(argumentos))
    assert ns.cmd == "triar-escopo" and ns.banco == "vies"
    for k, v in campos.items():
        assert getattr(ns, k) == v, k


# ---------------------------------------------------------------- regra única: recusas (texto exato)

@pytest.mark.parametrize("argumentos, mensagem", [
    (_v("--fonte", "artigos"), T_ARGS),                                         # nem amostra nem limite (regra 11)
    (_v("--fonte", "artigos", "--refazer"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "0"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "-1"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "x"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "100001"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "9" * 5000), T_ARGS),                 # além do limite de dígitos do Python
    (_v("--fonte", "artigos", "--limite", "0"), T_ARGS),
    (_v("--fonte", "artigos", "--limite", "100001"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--limite", "100001"), T_ARGS),   # cada um no seu limite
    (_v("--fonte", "artigos", "--amostra", "100001", "--limite", "5"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--tudo"), T_ARGS),
    (_v("--fonte", "artigos", "--tudo"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--estimar"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--curta"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--simulado"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--retomar", "20261201_000000_abcdef"), T_ARGS),
    (_v("--fonte", "web", "--amostra", "5"), T_ARGS),
    (_v("--fonte", "referencias", "--amostra", "5", "--estratificar"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--lote", "0"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--lote", "-1"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--lote", "26"), T_ARGS),        # LOTE_MAXIMO_VIES + 1
    (_v("--fonte", "artigos", "--amostra", "5", "--max-custo", "0"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--max-custo", "-1"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--max-custo", "nan"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--max-custo", "inf"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--max-custo", "1e309"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--max-custo", "1000000001"), T_ARGS),  # acima de MAX_VALOR_USD
    (_v("--fonte", "artigos", "--amostra", "5", "--max-custo", "x"), T_ARGS),
    (_v("--amostra", "5"), T_ARGS),                                              # --fonte é obrigatória
    (_v("--fonte", "artigos", "--amostra", "5", "--semente", ""), T_ARGS),         # semente: a regra do contrato da triagem
    (_v("--fonte", "artigos", "--amostra", "5", "--semente", " s1"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--semente", "s1 "), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--semente", "á1"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--semente", ".s"), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--semente", "a" * 65), T_ARGS),
    (_v("--fonte", "artigos", "--amostra", "5", "--semente", "s\ud800"), T_ARGS),   # surrogate isolado
    (_v("--fonte", "artigos", "--amostra", "5", "--semente", "s\n"), T_ARGS),
    (["triar-escopo", "--fonte", "artigos", "--amostra", "5"], T_BANCO),          # sem --banco: o padrão é o real
    (["triar-escopo", "--banco", "real", "--fonte", "artigos", "--amostra", "5"], T_BANCO),
    (["triar-escopo", "--banco", "real", "--fonte", "artigos"], T_ARGS),          # argumentos antes do banco
    (["triar-escopo", "--banco", "real", "--fonte", "web", "--amostra", "5"], T_ARGS),
])
def test_pedido_de_triagem_recusado(argumentos, mensagem):
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(list(argumentos))
    assert str(e.value) == mensagem


def test_limite_do_lote_lido_da_configuracao_na_hora(monkeypatch):
    monkeypatch.setattr(TE, "LOTE_MAXIMO_VIES", 3)
    main.validar_argumentos_do_pedido(_v("--fonte", "artigos", "--amostra", "5", "--lote", "3"))
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(_v("--fonte", "artigos", "--amostra", "5", "--lote", "4"))
    assert str(e.value) == T_ARGS


def test_a_regra_da_triagem_e_o_contrato_comando_triagem(monkeypatch):
    """A triagem pedida é conferida por `parametros_coleta.comando_triagem` (o contrato da OS dos parâmetros), com as
    fontes do `vies` e o lote máximo lido na hora; um erro dele vira o texto único de argumentos recusados."""
    from dominio import parametros_coleta as PC
    vistos = []

    def contrato(valores, opcoes):
        vistos.append((dict(valores), opcoes))
        raise PC.ErroParametrosColeta(("qualquer erro",))
    monkeypatch.setattr(PC, "comando_triagem", contrato)
    monkeypatch.setattr(TE, "LOTE_MAXIMO_VIES", 7)
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(_v("--fonte", "artigos", "--amostra", "5", "--semente", "s1", "--lote", "3",
                                             "--limite", "4", "--max-custo", "0.25", "--refazer"))
    assert str(e.value) == T_ARGS
    (valores, opcoes), = vistos
    assert valores == {"fonte": "artigos", "amostra": 5, "estratificar": False, "semente": "s1", "lote": 3,
                       "limite": 4, "max_custo": 0.25, "refazer": True, "tudo": False}
    assert opcoes == PC.OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=7, lote_padrao=TE.LOTE_PADRAO_VIES,
                                      max_custo_padrao_usd=TE.MAX_CUSTO_PADRAO_VIES_USD,
                                      config_prompt=TE.config_vies(main.EIXOS_EXPLORACAO))


def test_os_outros_comandos_continuam_recusados():
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(["matriz-metadados", "--limite", "1"])
    assert str(e.value) == T_NAO_EXECUTADO.format(comando="matriz-metadados")


# ---------------------------------------------------------------- estimativa (sem banco, sem rede, sem fábrica)

@pytest.fixture
def sem_fabrica(monkeypatch):
    def proibido(*a, **k):
        raise AssertionError("a estimativa não pode abrir a fábrica")
    monkeypatch.setattr(main, "Fabrica", proibido)


@pytest.mark.parametrize("argumentos, esperado", [
    (_v("--fonte", "artigos", "--amostra", "5"), Estimativa(1, 0, 0.5)),            # lote 10, teto do vies 0,50
    (_v("--fonte", "artigos", "--amostra", "10"), Estimativa(1, 0, 0.5)),
    (_v("--fonte", "artigos", "--amostra", "11"), Estimativa(2, 0, 0.5)),
    (_v("--fonte", "artigos", "--amostra", "25"), Estimativa(3, 0, 0.5)),
    (_v("--fonte", "artigos", "--amostra", "25", "--lote", "25"), Estimativa(1, 0, 0.5)),
    (_v("--fonte", "artigos", "--amostra", "25", "--lote", "1"), Estimativa(25, 0, 0.5)),
    (_v("--fonte", "referencias", "--limite", "7"), Estimativa(1, 0, 0.5)),
    (_v("--fonte", "artigos", "--amostra", "30", "--limite", "7"), Estimativa(1, 0, 0.5)),     # a menor das duas
    (_v("--fonte", "artigos", "--amostra", "7", "--limite", "30"), Estimativa(1, 0, 0.5)),
    (_v("--fonte", "artigos", "--amostra", "21", "--max-custo", "2"), Estimativa(3, 0, 2.0)),
    (_v("--fonte", "artigos", "--amostra", "21", "--max-custo", "0.125"), Estimativa(3, 0, 0.125)),
    (_v("--fonte", "artigos", "--amostra", "100000"), Estimativa(10000, 0, 0.5)),
    (_v("--fonte", "artigos", "--amostra", "5", "--refazer", "--estratificar", "--semente", "z"), Estimativa(1, 0, 0.5)),
])
def test_estimativa_da_triagem(sem_fabrica, argumentos, esperado):
    r = main.estimativa_do_pedido(list(argumentos))
    assert r == esperado
    assert type(r.custo_maximo_usd) is float


def test_estimativa_le_o_teto_e_o_lote_padrao_na_hora(sem_fabrica, monkeypatch):
    monkeypatch.setattr(TE, "MAX_CUSTO_PADRAO_VIES_USD", 0.25)
    monkeypatch.setattr(TE, "LOTE_PADRAO_VIES", 5)
    assert main.estimativa_do_pedido(_v("--fonte", "artigos", "--amostra", "6")) == Estimativa(2, 0, 0.25)


def test_estimativa_usa_os_precos_da_triagem(sem_fabrica, monkeypatch):
    """O preço vem de `main._precos_triagem` (o mesmo que a triagem usa): sem preço, não há estimativa de custo."""
    chamadas = []

    def sem_preco():
        chamadas.append(1)
        return None
    monkeypatch.setattr(main, "_precos_triagem", sem_preco)
    assert main.estimativa_do_pedido(_v("--fonte", "artigos", "--amostra", "12")) == Estimativa(2, 0, None)
    assert chamadas == [1]
    monkeypatch.setattr(main, "_precos_triagem", lambda: {"entrada": 99.0, "saida": 99.0})
    assert main.estimativa_do_pedido(_v("--fonte", "artigos", "--amostra", "12")) == Estimativa(2, 0, 0.5)


def test_estimativa_recusa_pela_regra_unica(sem_fabrica, monkeypatch):
    vistos = []

    def regra(argumentos, vigente=None):
        vistos.append(list(argumentos))
        raise ValueError("recusado pela regra única")
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", regra)
    with pytest.raises(ValueError) as e:
        main.estimativa_do_pedido(_v("--fonte", "artigos", "--amostra", "5"))
    assert str(e.value) == "recusado pela regra única"
    assert vistos == [_v("--fonte", "artigos", "--amostra", "5")]


def test_estimativa_nao_altera_a_lista(sem_fabrica):
    argumentos = _v("--fonte", "artigos", "--amostra", "5")
    copia = list(argumentos)
    main.estimativa_do_pedido(argumentos)
    assert argumentos == copia


# ---------------------------------------------------------------- executar-pedido chama a triagem

@pytest.fixture
def cli(ambiente_cli, monkeypatch):
    monkeypatch.setattr(CEP, "EXECUCAO_PAGA_PELO_PAINEL", True)
    monkeypatch.setattr(Fabrica, "triador", property(lambda self: simulados.POR_PORTA["triador"]()))
    monkeypatch.delenv("CLOUD_RUN_EXECUTION", raising=False)
    monkeypatch.delenv("DB_BACKEND", raising=False)
    return ambiente_cli


def _repo_vies():
    with banco_escolhido("vies"):
        return Fabrica().repo


def _novo_pedido(argumentos):
    r = _repo_vies()
    try:
        pid = r.criar_pedido_execucao_paga(usuario_id=7, login="u7", banco="vies", argumentos=list(argumentos),
                                           estimativa_usd=0.5, codigo="ABCD2345", codigo_sal="ab" * 16, agora=CRIADO)
        res = r.confirmar_pedido_execucao_paga(pedido_id=pid, usuario_id=7, digitado="ABCD2345", agora=CONF,
                                               chave_geral=True, estado_concessao="vigente", teto_execucao_usd=1.0,
                                               limite_mensal_usuario_usd=5.0, teto_mensal_global_usd=20.0)
        assert res["resultado"] == "confirmado"
        return pid
    finally:
        r.fechar()


def _ver(pid):
    r = _repo_vies()
    try:
        p = r.pedido_execucao_paga(pid)
        hist = [(h["de_estado"], h["para_estado"], h["detalhe"]) for h in r.historico_pedido_execucao_paga(pid)]
        return p["estado"], p["run_id"], hist
    finally:
        r.fechar()


def _rodar_cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["main.py", *argv])
    main.main()


PEDIDO = _v("--fonte", "referencias", "--amostra", "2")


def test_executar_pedido_chama_a_triagem_e_nao_rodar(cli, monkeypatch):
    vistos = []
    monkeypatch.setattr(main, "rodar", lambda *a, **k: pytest.fail("a triagem não passa por rodar"))

    def triagem_falsa(a):
        vistos.append((a.cmd, a.banco, a.fonte, a.amostra, a.pedido))
        r = Fabrica().repo
        run = r.iniciar_execucao(a.cmd, "h", "{}", "c", None)
        r.vincular_run_pedido_execucao_paga(pedido_id=a.pedido, run_id=run)
        r.finalizar_execucao(run, "concluida")
        r.fechar()
    monkeypatch.setattr(main, "triar_escopo", triagem_falsa)
    pid = _novo_pedido(PEDIDO)
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert vistos == [("triar-escopo", "vies", "referencias", 2, pid)]
    estado, run, hist = _ver(pid)
    assert estado == "concluido" and run is not None and hist[-1][1] == "concluido"


def test_triagem_sem_execucao_falha_o_pedido(cli, monkeypatch):
    monkeypatch.setattr(main, "triar_escopo", lambda a: None)                    # "Nada a triar": nenhuma execução
    pid = _novo_pedido(PEDIDO)
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == T_SEM_EXECUCAO
    estado, run, hist = _ver(pid)
    assert estado == "falhou" and run is None and hist[-1] == ("em_execucao", "falhou", T_SEM_EXECUCAO)


def test_erro_dentro_da_triagem_falha_o_pedido_e_sobe(cli, monkeypatch):
    def quebra(a):
        raise RuntimeError("original")
    monkeypatch.setattr(main, "triar_escopo", quebra)
    pid = _novo_pedido(PEDIDO)
    with pytest.raises(RuntimeError, match="original"):
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    estado, _, hist = _ver(pid)
    assert estado == "falhou" and hist[-1] == ("em_execucao", "falhou", "RuntimeError")


# ---------------------------------------------------------------- a triagem de verdade (banco vies, modelo simulado)

@pytest.fixture
def banco_vies(cli):
    from tests.test_triagem_vies import construir_vies
    (cli / "data" / "vies").mkdir(parents=True, exist_ok=True)
    construir_vies(cli / "data" / "vies" / "busca.db", cli / "data" / "vies" / "raw")
    return cli


def _contar(banco, sql, *p):
    con = sqlite3.connect(banco / "data" / "vies" / "busca.db")
    try:
        return con.execute(sql, p).fetchone()[0]
    finally:
        con.close()


def test_executar_pedido_de_triagem_de_ponta_a_ponta(banco_vies, monkeypatch):
    pid = _novo_pedido(PEDIDO)
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    estado, run, hist = _ver(pid)
    assert estado == "concluido" and hist[-1][1] == "concluido"
    assert _contar(banco_vies, "SELECT comando FROM execucoes WHERE run_id = ?", run) == "triar-escopo"
    assert _contar(banco_vies, "SELECT status FROM execucoes WHERE run_id = ?", run) == "concluida"
    assert _contar(banco_vies, "SELECT COUNT(*) FROM triagem_escopo WHERE run_id = ?", run) == 2


def test_a_execucao_e_ligada_ao_pedido_antes_da_primeira_chamada(banco_vies, monkeypatch):
    vistos = []
    original = simulados.POR_PORTA["triador"]

    class Espiao(original):
        def triar(self, grupo, instr):
            r = Fabrica().repo                       # já dentro do banco vies escolhido pelo comando
            try:
                vistos.append(r.pedido_execucao_paga(pid)["run_id"])
            finally:
                r.fechar()
            return super().triar(grupo, instr)
    monkeypatch.setattr(Fabrica, "triador", property(lambda self: Espiao()))
    pid = _novo_pedido(PEDIDO)
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    _, run, _ = _ver(pid)
    assert vistos and all(v == run for v in vistos) and run is not None


def test_falha_ao_ligar_o_pedido_marca_a_execucao_como_falhou_sem_chamar(banco_vies, monkeypatch):
    chamadas = []
    original = simulados.POR_PORTA["triador"]

    class Contador(original):
        def triar(self, grupo, instr):
            chamadas.append(1)
            return super().triar(grupo, instr)
    monkeypatch.setattr(Fabrica, "triador", property(lambda self: Contador()))

    def quebra(self, **k):
        raise OSError("banco caiu")
    monkeypatch.setattr(RepositorioSQLite, "vincular_run_pedido_execucao_paga", quebra)
    pid = _novo_pedido(PEDIDO)
    with pytest.raises(SystemExit):
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert chamadas == []
    assert _contar(banco_vies, "SELECT COUNT(*) FROM execucoes WHERE comando = 'triar-escopo' AND status = 'falhou'") == 1
    estado, run, _ = _ver(pid)
    assert estado == "falhou" and run is None


def test_triagem_pela_linha_de_comando_nao_mexe_em_pedidos(banco_vies, monkeypatch):
    monkeypatch.setattr(RepositorioSQLite, "vincular_run_pedido_execucao_paga",
                        lambda self, **k: pytest.fail("sem pedido, nada a ligar"))
    _rodar_cli(monkeypatch, "triar-escopo", "--banco", "vies", "--fonte", "referencias", "--amostra", "1")   # modelo simulado (cli)
    assert _contar(banco_vies, "SELECT COUNT(*) FROM execucoes WHERE comando LIKE 'triar-escopo%'") == 1
    assert _contar(banco_vies, "SELECT COUNT(*) FROM triagem_escopo") == 1
