"""Disparo de uma coleta (o botão da página Executar): a porta ExecutorColeta recebe a lista de argumentos que o contrato
dos parâmetros montou e a dispara num Job do Cloud Run (painel na nuvem) ou num processo em segundo plano (painel no
computador). Nenhum teste usa a rede nem cria processo de verdade."""
import sys

import pytest

import config.settings as S
from adaptadores import REGISTROS
from adaptadores import executor_cloud_run as MC
from adaptadores import executor_processo_local as ML
from adaptadores.executor_cloud_run import ExecutorCloudRun
from adaptadores.executor_processo_local import ExecutorProcessoLocal
from dominio.erros import ErroDisparo

TOKEN = "tok-secreto-1234567890"
ARGS = ["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1"]
URL = "https://run.googleapis.com/v2/projects/meu-projeto/locations/southamerica-east1/jobs/coleta:run"


class Resp:
    def __init__(self, dados=None):
        self._dados = dados

    def json(self):
        if self._dados is None:
            raise ValueError("não é json")
        return self._dados


class Rede:
    def __init__(self, monkeypatch, status=200, erro=None, dados=None):
        self.pedidos, self.status, self.erro = [], status, erro
        self.dados = {"name": "projects/meu-projeto/locations/southamerica-east1/operations/op-123"} if dados is None else dados
        monkeypatch.setattr(MC, "chamar", self.chamar)

    def chamar(self, metodo, url, **kw):
        self.pedidos.append((metodo, url, kw))
        ok = self.erro is None and self.status is not None and 200 <= self.status < 300
        return {"resp": Resp(self.dados) if ok or self.status == 302 else None, "http_status": self.status, "erro": self.erro,
                "latencia_ms": 1, "tentativas": 1, "latencia_total_ms": 1, "historico": []}


def _cr(**kw):
    return ExecutorCloudRun("meu-projeto", "southamerica-east1", "coleta", obter_token=lambda: TOKEN, **kw)


# ---------------------------------------------------------------- Cloud Run

def test_dispara_o_job_com_os_argumentos(monkeypatch):
    rede = Rede(monkeypatch)
    assert _cr().disparar(ARGS) == "projects/meu-projeto/locations/southamerica-east1/operations/op-123"
    (metodo, url, kw), = rede.pedidos
    assert (metodo, url) == ("POST", URL)
    assert kw["json_body"] == {"overrides": {"containerOverrides": [{"args": ["python", "main.py", *ARGS]}], "taskCount": 1}}
    assert kw["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert kw["max_tentativas"] == 1 and kw["timeout"] == 30                    # nunca repetir: seriam duas coletas pagas
    assert kw["allow_redirects"] is False                                        # um 307/308 reenviaria o POST


@pytest.mark.parametrize("status, erro, msg, talvez", [
    (403, "HTTP 403", "Falha ao disparar a coleta no Cloud Run: HTTP 403", False),
    (404, "HTTP 404", "Falha ao disparar a coleta no Cloud Run: HTTP 404", False),
    (409, "HTTP 409", "Falha ao disparar a coleta no Cloud Run: HTTP 409", False),
    (302, None, "Falha ao disparar a coleta no Cloud Run: HTTP 302", False),
    (500, "HTTP 500", "Falha ao disparar a coleta no Cloud Run: HTTP 500", True),      # pode ter iniciado
    (503, "HTTP 503", "Falha ao disparar a coleta no Cloud Run: HTTP 503", True),
    (None, "tempo_excedido", "Falha ao disparar a coleta no Cloud Run: tempo_excedido", True),
    (None, f"ConnectionError com {TOKEN}", "Falha ao disparar a coleta no Cloud Run: ConnectionError com ***", True),
])
def test_falha_no_disparo_e_erro_tipado(monkeypatch, status, erro, msg, talvez):
    rede = Rede(monkeypatch, status=status, erro=erro)
    with pytest.raises(ErroDisparo) as e:
        _cr().disparar(ARGS)
    assert str(e.value) == msg and TOKEN not in str(e.value)
    assert e.value.talvez_iniciado is talvez and len(rede.pedidos) == 1             # um POST só, nunca repetido


@pytest.mark.parametrize("dados", [{}, {"name": ""}, {"name": 1}, {"name": None}, [1]])
def test_resposta_sem_nome_da_operacao(monkeypatch, dados):
    rede = Rede(monkeypatch, dados=dados)
    with pytest.raises(ErroDisparo) as e:
        _cr().disparar(ARGS)
    assert str(e.value) == "Falha ao disparar a coleta no Cloud Run: resposta sem o nome da operação"
    assert e.value.talvez_iniciado is True and len(rede.pedidos) == 1           # o Cloud Run aceitou: pode ter iniciado


def test_resposta_que_nao_e_json(monkeypatch):
    rede = Rede(monkeypatch)
    rede.dados = None
    with pytest.raises(ErroDisparo) as e:
        _cr().disparar(ARGS)
    assert str(e.value) == "Falha ao disparar a coleta no Cloud Run: resposta sem o nome da operação"
    assert e.value.talvez_iniciado is True and len(rede.pedidos) == 1


def test_token_vem_do_servidor_de_metadados_na_hora(monkeypatch):
    import adaptadores.bruto_gcs as BG
    e = ExecutorCloudRun("meu-projeto", "southamerica-east1", "coleta")
    monkeypatch.setattr(BG, "token_do_cloud_run", lambda: "do-servidor-1234567890")
    rede = Rede(monkeypatch)
    e.disparar(ARGS)
    assert rede.pedidos[0][2]["headers"]["Authorization"] == "Bearer do-servidor-1234567890"


def test_sem_token_nenhum_disparo(monkeypatch):
    from dominio.erros import ErroArmazenamento
    rede = Rede(monkeypatch)

    def falha():
        raise ErroArmazenamento("Token do Cloud Run indisponível.")
    with pytest.raises(ErroDisparo) as e:
        ExecutorCloudRun("meu-projeto", "southamerica-east1", "coleta", obter_token=falha).disparar(ARGS)
    assert str(e.value) == "Falha ao disparar a coleta no Cloud Run: token indisponível" and rede.pedidos == []
    assert e.value.talvez_iniciado is False


@pytest.mark.parametrize("campo, valor", [
    ("projeto", ""), ("projeto", "Maiusculo"), ("projeto", "a b"), ("projeto", None), ("projeto", "x/y"),
    ("regiao", ""), ("regiao", "sa east"), ("regiao", None), ("job", ""), ("job", "Coleta"), ("job", "a/b"), ("job", None),
])
def test_identificadores_invalidos(campo, valor):
    kw = {"projeto": "meu-projeto", "regiao": "southamerica-east1", "job": "coleta", **{campo: valor}}
    with pytest.raises(ValueError) as e:
        ExecutorCloudRun(obter_token=lambda: TOKEN, **kw)
    assert str(e.value) == f"{campo} do Cloud Run inválido"


# ---------------------------------------------------------------- argumentos (os dois executores)

@pytest.mark.parametrize("argumentos", [[], None, "academico", ["academico", 1], ["academico", None], [""], ["a\x00b"],
                                        ("academico",), ["pg-migrar"], ["painel"], ["academico\ud800"], ["Academico"],
                                        ["matriz-buscar-documentos", "--limite", "1"], ["--banco", "vies"],
                                        ["academico", ""], ["academico", "x\ud800"]])
def test_argumentos_invalidos(monkeypatch, argumentos):
    rede = Rede(monkeypatch)
    vistos = []
    monkeypatch.setattr(ML.subprocess, "Popen", lambda *a, **k: vistos.append(a))
    for ex in (_cr(), ExecutorProcessoLocal(raiz="/tmp")):
        with pytest.raises(ValueError) as e:
            ex.disparar(argumentos)
        assert str(e.value) == "argumentos da coleta inválidos"
    assert rede.pedidos == [] and vistos == []


# ---------------------------------------------------------------- processo local

class Processo:
    pid = 4242


def test_processo_local_em_segundo_plano(monkeypatch, tmp_path):
    vistos = []
    monkeypatch.setattr(ML.subprocess, "Popen", lambda cmd, **kw: vistos.append((cmd, kw)) or Processo())
    ex = ExecutorProcessoLocal(raiz=str(tmp_path), python="/usr/bin/python3")
    assert ex.disparar(ARGS) == "local:4242"
    (cmd, kw), = vistos
    assert cmd == ["/usr/bin/python3", "main.py", *ARGS]
    assert kw["cwd"] == str(tmp_path) and kw["start_new_session"] is True
    assert kw["stdin"] is ML.subprocess.DEVNULL and kw["stdout"] is ML.subprocess.DEVNULL
    assert kw["stderr"] is ML.subprocess.DEVNULL and "shell" not in kw                 # nunca shell=True


def test_processo_local_usa_o_python_atual_por_padrao(monkeypatch, tmp_path):
    vistos = []
    monkeypatch.setattr(ML.subprocess, "Popen", lambda cmd, **kw: vistos.append(cmd) or Processo())
    ExecutorProcessoLocal(raiz=str(tmp_path)).disparar(ARGS)
    assert vistos[0][0] == sys.executable


def test_processo_local_que_nao_sobe(monkeypatch, tmp_path):
    def falha(*a, **k):
        raise OSError("sem permissão")
    monkeypatch.setattr(ML.subprocess, "Popen", falha)
    with pytest.raises(ErroDisparo) as e:
        ExecutorProcessoLocal(raiz=str(tmp_path)).disparar(ARGS)
    assert str(e.value) == "Falha ao disparar a coleta no computador: OSError" and e.value.talvez_iniciado is False


def test_processo_local_valueerror_do_popen_tambem_e_tipado(monkeypatch, tmp_path):
    def falha(*a, **k):
        raise ValueError("embedded null byte")
    monkeypatch.setattr(ML.subprocess, "Popen", falha)
    with pytest.raises(ErroDisparo) as e:
        ExecutorProcessoLocal(raiz=str(tmp_path)).disparar(ARGS)
    assert str(e.value) == "Falha ao disparar a coleta no computador: ValueError" and e.value.talvez_iniciado is False


@pytest.mark.parametrize("raiz", ["", None, 1, "\x00", "/tmp/a\x00b"])
def test_processo_local_raiz_invalida(raiz):
    with pytest.raises(ValueError) as e:
        ExecutorProcessoLocal(raiz=raiz)
    assert str(e.value) == "raiz do projeto inválida"


# ---------------------------------------------------------------- registro e configuração

def test_registro_e_configuracao():
    assert REGISTROS.get("executor") == {"cloud_run": ExecutorCloudRun, "processo_local": ExecutorProcessoLocal}
    assert S.PROVEDORES["executor"] == "processo_local"
    assert S.OPCOES["cloud_run"] == {"projeto": "", "regiao": "", "job": ""}
    assert S.OPCOES["processo_local"] == {}                                      # nada de caminho absoluto na configuração


def test_raiz_padrao_e_a_do_projeto(monkeypatch):
    import pathlib
    vistos = []
    monkeypatch.setattr(ML.subprocess, "Popen", lambda cmd, **kw: vistos.append(kw["cwd"]) or Processo())
    ExecutorProcessoLocal().disparar(ARGS)
    assert vistos == [str(pathlib.Path(ML.__file__).resolve().parents[1])]
    assert (pathlib.Path(vistos[0]) / "main.py").is_file()


def test_fabrica_monta_o_executor_local():
    from composicao import Fabrica
    ex = Fabrica().executor
    assert isinstance(ex, ExecutorProcessoLocal)


# ---------------------------------------------------------------- respostas à revisão da ordem

def test_so_comandos_de_coleta_sao_disparaveis():
    from dominio.parametros_coleta import COMANDOS_DISPARAVEIS
    assert COMANDOS_DISPARAVEIS == ("academico", "buscar-literatura", "busca-web", "baixar", "classificar", "pipeline-uf",
                                    "triar-escopo", "executar-pedido")


def test_validacao_dos_argumentos_reusa_o_resumo_do_pedido(monkeypatch):
    import dominio.execucao_paga as EP
    vistos = []
    monkeypatch.setattr(EP, "comando_sha256", lambda a: vistos.append(list(a)) or "x" * 64)
    Rede(monkeypatch)
    _cr().disparar(ARGS)
    assert vistos == [ARGS]


@pytest.mark.parametrize("status", [200, 201, 202])
def test_qualquer_2xx_com_nome_e_sucesso(monkeypatch, status):
    Rede(monkeypatch, status=status)
    assert _cr().disparar(ARGS).endswith("/operations/op-123")


def test_ordem_das_validacoes_dos_identificadores():
    with pytest.raises(ValueError) as e:
        ExecutorCloudRun("X", "Y", "Z", obter_token=lambda: TOKEN)
    assert str(e.value) == "projeto do Cloud Run inválido"
    with pytest.raises(ValueError) as e:
        ExecutorCloudRun("meu-projeto", "Y", "Z", obter_token=lambda: TOKEN)
    assert str(e.value) == "regiao do Cloud Run inválido"


@pytest.mark.parametrize("campo", ["projeto", "regiao", "job"])
@pytest.mark.parametrize("valor, valido", [("a", True), ("a" * 63, True), ("a" * 64, False), ("a-", True), ("-a", False),
                                           ("1a", False)])
def test_limites_dos_identificadores(campo, valor, valido):
    kw = {"projeto": "meu-projeto", "regiao": "southamerica-east1", "job": "coleta", campo: valor}
    if valido:
        assert ExecutorCloudRun(obter_token=lambda: TOKEN, **kw)
    else:
        with pytest.raises(ValueError) as e:
            ExecutorCloudRun(obter_token=lambda: TOKEN, **kw)
        assert str(e.value) == f"{campo} do Cloud Run inválido"


@pytest.mark.parametrize("comando", ["academico", "buscar-literatura", "busca-web", "baixar", "classificar", "pipeline-uf",
                                     "triar-escopo", "executar-pedido"])
def test_todos_os_comandos_disparaveis_disparam(monkeypatch, tmp_path, comando):
    vistos = []
    monkeypatch.setattr(ML.subprocess, "Popen", lambda cmd, **kw: vistos.append(cmd) or Processo())
    Rede(monkeypatch)
    assert ExecutorProcessoLocal(raiz=str(tmp_path)).disparar([comando, "--banco", "vies"]) == "local:4242"
    assert _cr().disparar([comando, "--banco", "vies"]).endswith("/operations/op-123")


@pytest.mark.parametrize("timeout", [0, -1, True, "30", None, float("inf"), float("nan")])
def test_timeout_invalido(timeout):
    with pytest.raises(ValueError) as e:
        ExecutorCloudRun("meu-projeto", "southamerica-east1", "coleta", obter_token=lambda: TOKEN, timeout=timeout)
    assert str(e.value) == "timeout inválido"


@pytest.mark.parametrize("token", ["", "   ", "curto", None, 1])
def test_token_injetado_invalido(monkeypatch, token):
    rede = Rede(monkeypatch)
    with pytest.raises(ErroDisparo) as e:
        ExecutorCloudRun("meu-projeto", "southamerica-east1", "coleta", obter_token=lambda: token).disparar(ARGS)
    assert str(e.value) == "Falha ao disparar a coleta no Cloud Run: token indisponível" and rede.pedidos == []
    assert e.value.talvez_iniciado is False


def test_regra_do_token_e_a_do_armazenamento(monkeypatch):
    import adaptadores.bruto_gcs as BG
    vistos = []
    original = BG.validar_token
    monkeypatch.setattr(BG, "validar_token", lambda t: vistos.append(t) or original(t))
    Rede(monkeypatch)
    _cr().disparar(ARGS)
    assert vistos == [TOKEN]


@pytest.mark.parametrize("python", ["", 1, "py\x00"])
def test_python_invalido(python):
    with pytest.raises(ValueError) as e:
        ExecutorProcessoLocal(raiz="/tmp", python=python)
    assert str(e.value) == "python inválido"


def test_fabrica_segue_a_configuracao(monkeypatch):
    from composicao import Fabrica
    monkeypatch.setitem(S.PROVEDORES, "executor", "cloud_run")
    monkeypatch.setitem(S.OPCOES, "cloud_run", {"projeto": "meu-projeto", "regiao": "southamerica-east1", "job": "coleta"})
    assert isinstance(Fabrica().executor, ExecutorCloudRun)
