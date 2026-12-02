"""Identidade do código na imagem da nuvem: sem `.git`, o commit gravado em cada execução vem de CODIGO_COMMIT, passado
na construção da imagem. Com `.git`, vale o git (a verdade local). O hash da configuração não muda."""
import pathlib
import subprocess

import pytest

import config.settings as S
import main

RAIZ = pathlib.Path(__file__).resolve().parents[1]
SHA40 = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def sem_git(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "RAIZ", tmp_path)                       # pasta sem .git: o git falha
    monkeypatch.delenv("CODIGO_COMMIT", raising=False)
    return tmp_path


@pytest.mark.parametrize("valor, esperado", [
    (None, None),
    ("", None),
    ("   ", None),
    ("abc1234", "abc1234"),
    (" abc1234\n", "abc1234"),                                     # espaços em volta são tirados
    (SHA40, SHA40),
    ("abc123", None),                                              # curto demais (menos de 7)
    (SHA40 + "0", None),                                           # longo demais (mais de 40)
    ("ABC1234", None),                                             # o git escreve em minúsculas
    ("abc1234+sujo:12345678", None),                               # a imagem nunca é suja
    ("zzzzzzz", None),
    ("abc 1234", None),
    ("١٢٣٤٥٦٧", None),          # dígitos que não são ASCII
])
def test_sem_git_vale_a_variavel(sem_git, monkeypatch, valor, esperado):
    if valor is not None:
        monkeypatch.setenv("CODIGO_COMMIT", valor)
    assert main._commit_git() == esperado


def test_sem_o_programa_git_tambem_vale_a_variavel(monkeypatch):
    def sem_programa(*a):
        raise FileNotFoundError("git")
    monkeypatch.setattr(main, "_git", sem_programa)
    monkeypatch.setenv("CODIGO_COMMIT", "abc1234")
    assert main._commit_git() == "abc1234"


def test_com_git_o_git_vence_a_variavel(tmp_path, monkeypatch):
    base = ["git", "-c", "user.name=t", "-c", "user.email=t@exemplo.org", "-c", "commit.gpgsign=false",
            "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*base, "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("x = 1\n")
    subprocess.run([*base, "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run([*base, "commit", "-q", "-m", "i"], cwd=tmp_path, check=True)
    real = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=tmp_path, check=True, capture_output=True,
                          text=True).stdout.strip()
    monkeypatch.setattr(S, "RAIZ", tmp_path)
    monkeypatch.setenv("CODIGO_COMMIT", "abc1234")
    assert main._commit_git() == real != "abc1234"


def test_o_hash_da_configuracao_nao_muda(sem_git, monkeypatch):
    antes = S.snapshot_config()
    monkeypatch.setenv("CODIGO_COMMIT", "abc1234")
    assert S.snapshot_config() == antes and "abc1234" not in antes["json"]


def test_a_imagem_recebe_o_commit_na_construcao():
    linhas = (RAIZ / "Dockerfile.cloudrun").read_text(encoding="utf-8").splitlines()
    assert 'ARG CODIGO_COMMIT=""' in linhas
    assert any(l.strip().rstrip("\\").strip() == "CODIGO_COMMIT=${CODIGO_COMMIT}" for l in linhas)
    i_arg = linhas.index('ARG CODIGO_COMMIT=""')
    i_env = next(i for i, l in enumerate(linhas) if "CODIGO_COMMIT=${CODIGO_COMMIT}" in l)
    assert i_arg < i_env                                           # o ARG vem antes de ser usado


def test_o_ci_constroi_a_imagem_com_o_commit_e_confere():
    wf = (RAIZ / ".github" / "workflows" / "testes.yml").read_text(encoding="utf-8")
    assert "docker build -f Dockerfile.cloudrun --build-arg CODIGO_COMMIT=${{ github.sha }} -t painel-cloudrun ." in wf
    assert ('docker run --rm painel-cloudrun python -c "import main; print(main._commit_git())" | grep -qx '
            '"${{ github.sha }}"') in wf
