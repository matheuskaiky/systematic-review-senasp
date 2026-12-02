"""Coleta na nuvem pelo ambiente da implantação: com BRUTO_GCS_BUCKET, os arquivos brutos vão para o Cloud Storage (uma
pasta por banco); com CLOUD_RUN_PROJETO, CLOUD_RUN_REGIAO e CLOUD_RUN_JOB, o disparo da coleta usa o Job. Sem elas, nada
muda. Os valores não entram no hash da configuração (vêm do ambiente, como as chaves)."""
import pathlib

import pytest

import config.settings as S
from adaptadores.bruto_gcs import BrutoGCS
from adaptadores.bruto_local import BrutoLocal
from adaptadores.executor_cloud_run import ExecutorCloudRun
from adaptadores.executor_processo_local import ExecutorProcessoLocal
from composicao import Fabrica, banco_escolhido

VARS = ("BRUTO_GCS_BUCKET", "CLOUD_RUN_PROJETO", "CLOUD_RUN_REGIAO", "CLOUD_RUN_JOB")
RAIZ = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def limpo(monkeypatch):
    for v in VARS:
        monkeypatch.delenv(v, raising=False)


def test_sem_variaveis_nada_muda():
    f = Fabrica()
    assert isinstance(f.bruto, BrutoLocal) and isinstance(f.executor, ExecutorProcessoLocal)


@pytest.mark.parametrize("banco, prefixo", [("real", "real/"), ("vies", "vies/")])
def test_bucket_leva_os_brutos_para_o_cloud_storage(monkeypatch, banco, prefixo):
    monkeypatch.setenv("BRUTO_GCS_BUCKET", "meu-bucket")
    with banco_escolhido(banco):
        b = Fabrica().bruto
    assert isinstance(b, BrutoGCS) and (b.bucket, b.prefixo) == ("meu-bucket", prefixo)


@pytest.mark.parametrize("valor", ["", "   "])
def test_bucket_vazio_e_como_ausente(monkeypatch, valor):
    monkeypatch.setenv("BRUTO_GCS_BUCKET", valor)
    assert isinstance(Fabrica().bruto, BrutoLocal)


def test_bucket_com_espacos_em_volta_usa_o_valor_aparado(monkeypatch):
    monkeypatch.setenv("BRUTO_GCS_BUCKET", "  meu-bucket \t")
    b = Fabrica().bruto
    assert isinstance(b, BrutoGCS) and b.bucket == "meu-bucket"


def test_bucket_invalido_encerra(monkeypatch):
    monkeypatch.setenv("BRUTO_GCS_BUCKET", "Bucket Invalido")
    with pytest.raises(SystemExit) as e:
        Fabrica().bruto
    assert str(e.value) == "BRUTO_GCS_BUCKET inválido: use o nome do bucket do Cloud Storage (minúsculas, sem gs://)."


@pytest.mark.parametrize("modo, pasta", [({"simulado": True}, "raw_simulado"), ({"demo": True}, "raw_demo")])
@pytest.mark.parametrize("valor", ["meu-bucket", "Bucket Invalido"])
def test_simulado_e_demo_ignoram_o_bucket(monkeypatch, modo, pasta, valor):
    monkeypatch.setenv("BRUTO_GCS_BUCKET", valor)          # nem válido nem inválido muda nada: a pasta de sempre
    b = Fabrica(**modo).bruto
    assert isinstance(b, BrutoLocal) and b.raiz == S.DATA_DIR / pasta


def test_job_completo_usa_o_cloud_run(monkeypatch):
    for v, x in zip(VARS[1:], ("meu-projeto", "southamerica-east1", "coleta")):
        monkeypatch.setenv(v, x)
    e = Fabrica().executor
    assert isinstance(e, ExecutorCloudRun) and (e.projeto, e.regiao, e.job) == ("meu-projeto", "southamerica-east1", "coleta")


def test_job_com_espacos_em_volta_usa_os_valores_aparados(monkeypatch):
    for v, x in zip(VARS[1:], (" meu-projeto ", "\tsouthamerica-east1", "coleta  ")):
        monkeypatch.setenv(v, x)
    e = Fabrica().executor
    assert (e.projeto, e.regiao, e.job) == ("meu-projeto", "southamerica-east1", "coleta")


def test_job_todo_em_branco_e_como_ausente(monkeypatch):
    for v in VARS[1:]:
        monkeypatch.setenv(v, "  ")
    assert isinstance(Fabrica().executor, ExecutorProcessoLocal)


INCOMPLETO = "Defina CLOUD_RUN_PROJETO, CLOUD_RUN_REGIAO e CLOUD_RUN_JOB juntas (ou nenhuma, para rodar no computador)."
VALIDOS = {"CLOUD_RUN_PROJETO": "meu-projeto", "CLOUD_RUN_REGIAO": "southamerica-east1", "CLOUD_RUN_JOB": "coleta"}


@pytest.mark.parametrize("definidas", [("CLOUD_RUN_PROJETO",), ("CLOUD_RUN_REGIAO",), ("CLOUD_RUN_JOB",),
                                       ("CLOUD_RUN_PROJETO", "CLOUD_RUN_REGIAO"), ("CLOUD_RUN_PROJETO", "CLOUD_RUN_JOB"),
                                       ("CLOUD_RUN_REGIAO", "CLOUD_RUN_JOB")])
def test_job_incompleto_encerra(monkeypatch, definidas):
    for v in definidas:
        monkeypatch.setenv(v, VALIDOS[v])
    with pytest.raises(SystemExit) as e:
        Fabrica().executor
    assert str(e.value) == INCOMPLETO


@pytest.mark.parametrize("em_branco", VARS[1:])
def test_uma_em_branco_conta_como_faltando(monkeypatch, em_branco):
    for v in VARS[1:]:
        monkeypatch.setenv(v, "   " if v == em_branco else VALIDOS[v])
    with pytest.raises(SystemExit) as e:
        Fabrica().executor
    assert str(e.value) == INCOMPLETO


def test_incompleto_vem_antes_de_validar_os_valores(monkeypatch):
    monkeypatch.setenv("CLOUD_RUN_PROJETO", "Meu Projeto")    # inválido, mas falta a região e o job
    with pytest.raises(SystemExit) as e:
        Fabrica().executor
    assert str(e.value) == INCOMPLETO


@pytest.mark.parametrize("campo, invalido, texto", [("CLOUD_RUN_PROJETO", "Meu Projeto", "projeto do Cloud Run inválido"),
                                                    ("CLOUD_RUN_REGIAO", "Sao Paulo", "regiao do Cloud Run inválido"),
                                                    ("CLOUD_RUN_JOB", "coleta/1", "job do Cloud Run inválido")])
def test_job_com_valor_invalido_encerra(monkeypatch, campo, invalido, texto):
    for v in VARS[1:]:
        monkeypatch.setenv(v, invalido if v == campo else VALIDOS[v])
    with pytest.raises(SystemExit) as e:
        Fabrica().executor
    assert str(e.value) == texto


def test_valores_nao_entram_no_hash(monkeypatch):
    antes = S.snapshot_config()
    monkeypatch.setenv("BRUTO_GCS_BUCKET", "meu-bucket")
    for v, x in zip(VARS[1:], ("meu-projeto", "southamerica-east1", "coleta")):
        monkeypatch.setenv(v, x)
    assert S.snapshot_config() == antes


def test_ci_roda_uma_coleta_simulada_na_imagem():
    wf = (RAIZ / ".github" / "workflows" / "testes.yml").read_text(encoding="utf-8")
    job = wf[wf.index("  imagem-cloudrun:"):]
    passos = [p for p in job.split("\n      - ")[1:]]
    nomes = [p.split("\n")[0] for p in passos]
    assert job.count("python main.py academico --simulado") == 1                  # uma coleta só, nunca duas
    i = nomes.index("name: Confere o commit gravado na imagem do Cloud Run")
    assert passos[i + 1] == ("name: Roda uma coleta simulada na imagem do Cloud Run\n"
                             "        run: docker run --rm -e DB_BACKEND= painel-cloudrun python main.py academico --simulado"
                             " --termos T01 --paginas 1")
