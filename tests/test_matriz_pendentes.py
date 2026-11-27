"""Planilha de pendentes: os artigos admitidos na matriz e ainda sem documento, com o link, o resultado da ultima
tentativa e o nome com que o arquivo baixado a mao deve ser salvo (para o envio em lote)."""
import argparse
import io
import pathlib
import subprocess
import sys

import pytest
from openpyxl import load_workbook

import main
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import exportacao
from config import settings as S
from dominio.planilha import celula_segura

RAIZ = pathlib.Path(__file__).resolve().parent.parent
CABECALHO = ["artigo_id", "titulo", "link", "ultima_tentativa", "resultado", "salvar_como"]


def _ler(conteudo):
    wb = load_workbook(io.BytesIO(conteudo))
    assert wb.sheetnames == ["Pendentes"]
    return [[c.value for c in linha] for linha in wb["Pendentes"].iter_rows()]


# ====================== repositorio: ultima tentativa por artigo ======================

@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "b.db")
    for i in (1, 2, 3):
        r._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"A{i}", link=f"https://x/{i}")
    r.conn.commit()
    yield r
    r.conn.close()


def _chamada(repo, alvo, etapa="matriz_documento", tipo="artigo", erro=None, status=200, quando="2026-11-27T10:00:00+00:00"):
    run = repo.iniciar_execucao("x", "h", "{}", None)
    repo.conn.execute(
        "INSERT INTO chamadas (run_id, etapa, provedor, operacao, alvo_tipo, alvo_id, parametros_json, chave_idempotencia, "
        "requisitado_em, http_status, sucesso, tentativas, erro) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run, etapa, "falso", "baixar", tipo, str(alvo), "{}", f"c-{alvo}-{etapa}-{tipo}-{quando}-{erro}", quando, status,
         0 if erro else 1, 1, erro))
    repo.conn.commit()


def test_ultima_tentativa_por_artigo(repo):
    _chamada(repo, 1, erro="HTTP 403", status=403, quando="2026-11-26T10:00:00+00:00")
    _chamada(repo, 1, erro=None, status=200, quando="2026-11-27T10:00:00+00:00")
    _chamada(repo, 2, erro="bloqueado_por_robots", status=None)
    _chamada(repo, 3, etapa="matriz_preencher", erro="x")              # outra etapa: ignorada
    _chamada(repo, 3, tipo="coluna", erro="y")                          # outro alvo: ignorado
    assert repo.ultima_tentativa_documento([1, 2, 3]) == {
        1: {"requisitado_em": "2026-11-27T10:00:00+00:00", "http_status": 200, "erro": None},
        2: {"requisitado_em": "2026-11-27T10:00:00+00:00", "http_status": None, "erro": "bloqueado_por_robots"},
    }


def test_ultima_tentativa_e_a_da_maior_chamada_mesmo_com_data_anterior(repo):
    _chamada(repo, 1, erro=None, quando="2026-11-27T10:00:00+00:00")
    _chamada(repo, 1, erro="HTTP 500", status=500, quando="2026-11-01T10:00:00+00:00")      # gravada depois
    assert repo.ultima_tentativa_documento([1])[1]["erro"] == "HTTP 500"


@pytest.mark.parametrize("ids", [[], [99], [1, 1, 99]])
def test_ultima_tentativa_ids_vazios_desconhecidos_ou_repetidos(repo, ids):
    assert repo.ultima_tentativa_documento(ids) == {}


def test_lista_vazia_nao_consulta(repo):
    consultas = []
    repo.conn.set_trace_callback(consultas.append)
    try:
        assert repo.ultima_tentativa_documento([]) == {}
    finally:
        repo.conn.set_trace_callback(None)
    assert consultas == []


def test_id_repetido_conhecido_aparece_uma_vez(repo):
    _chamada(repo, 1, erro="HTTP 404", status=404)
    consultas = []
    repo.conn.set_trace_callback(consultas.append)
    try:
        repo.ultima_tentativa_documento([1, 1, 1])
    finally:
        repo.conn.set_trace_callback(None)
    import re
    selects = [c for c in consultas if c.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1 and re.search(r"IN \(([^)]*)\)", selects[0]).group(1).replace(" ", "") == "'1'"
    assert repo.ultima_tentativa_documento([1, 1, 1]) == {
        1: {"requisitado_em": "2026-11-27T10:00:00+00:00", "http_status": 404, "erro": "HTTP 404"}}


@pytest.mark.parametrize("ids", [[True], ["1"], [None], [1.0], [1, "2"], [-1], [0]])
def test_ids_invalidos_sao_recusados(repo, ids):
    consultas = []
    repo.conn.set_trace_callback(consultas.append)
    try:
        with pytest.raises(ValueError) as e:
            repo.ultima_tentativa_documento(ids)
    finally:
        repo.conn.set_trace_callback(None)
    assert consultas == []                                          # a validacao vem antes de qualquer consulta
    invalido = next(x for x in ids if isinstance(x, bool) or not isinstance(x, int) or x < 1)
    assert str(e.value) == f"ID de artigo inválido: {invalido!r}"


def test_ultima_tentativa_consulta_em_lotes(repo):
    ids = list(range(1, 1201))
    consultas = []
    repo.conn.set_trace_callback(consultas.append)
    try:
        repo.ultima_tentativa_documento(ids)
    finally:
        repo.conn.set_trace_callback(None)
    selects = [c for c in consultas if c.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 3
    import re
    tamanhos = [len(re.search(r"IN \(([^)]*)\)", c).group(1).split(",")) for c in selects]
    assert tamanhos == [500, 500, 200]


# ====================== planilha ======================

def test_planilha_exata():
    linhas = [
        {"artigo_id": 2, "titulo": "Titulo dois", "link": "https://x/2", "tentativa": None},
        {"artigo_id": 7, "titulo": "Titulo sete", "link": None,
         "tentativa": {"requisitado_em": "2026-11-27T10:00:00+00:00", "http_status": 403, "erro": "HTTP 403"}},
        {"artigo_id": 9, "titulo": "Titulo nove", "link": "https://x/9",
         "tentativa": {"requisitado_em": "2026-11-26T09:00:00+00:00", "http_status": 200, "erro": None}},
    ]
    assert _ler(exportacao.planilha_pendentes(linhas)) == [
        CABECALHO,
        [2, "Titulo dois", "https://x/2", None, "não tentado", "2.pdf"],
        [7, "Titulo sete", None, "2026-11-27T10:00:00+00:00", "HTTP 403", "7.pdf"],
        [9, "Titulo nove", "https://x/9", "2026-11-26T09:00:00+00:00", "a página abriu, mas não rendeu o documento", "9.pdf"],
    ]


@pytest.mark.parametrize("tentativa, quando, resultado", [
    ({"requisitado_em": "", "http_status": 200, "erro": None}, None, "a página abriu, mas não rendeu o documento"),
    ({"requisitado_em": None, "http_status": None, "erro": ""}, None, "a página abriu, mas não rendeu o documento"),
    ({"requisitado_em": "2026-11-27", "http_status": None, "erro": "=1+1"}, "2026-11-27", celula_segura("=1+1")),
])
def test_planilha_valores_vazios_e_erro_com_formula(tentativa, quando, resultado):
    linha = _ler(exportacao.planilha_pendentes([{"artigo_id": 4, "titulo": "T", "link": "L", "tentativa": tentativa}]))[1]
    assert linha[3] == quando and linha[4] == resultado


def test_planilha_usa_o_gerador_comum(monkeypatch):
    vistos = []
    monkeypatch.setattr(exportacao, "planilha_xlsx", lambda abas, *a, **k: vistos.append(abas) or b"OK")
    assert exportacao.planilha_pendentes([{"artigo_id": 1, "titulo": "T", "link": None, "tentativa": None}]) == b"OK"
    assert list(vistos[0]) == ["Pendentes"] and list(vistos[0]["Pendentes"].columns) == CABECALHO


def test_planilha_vazia_tem_so_o_cabecalho():
    assert _ler(exportacao.planilha_pendentes([])) == [CABECALHO]


def test_planilha_neutraliza_formulas():
    linhas = [{"artigo_id": 1, "titulo": "=HYPERLINK(\"x\")", "link": "+cmd", "tentativa": None}]
    linha = _ler(exportacao.planilha_pendentes(linhas))[1]
    assert linha[1] == celula_segura("=HYPERLINK(\"x\")") and linha[2] == celula_segura("+cmd")
    assert not str(linha[1]).startswith("=")


# ====================== comando ======================

class _Repo:
    def __init__(self, sel, tent):
        self.sel, self.tent, self.pedidos = sel, tent, []

    def artigos_para_buscar_documento(self, limite=None, ids=None, repetir=False):
        self.pedidos.append(("selecao", limite, ids, repetir))
        return self.sel

    def ultima_tentativa_documento(self, ids):
        self.pedidos.append(("tentativas", list(ids)))
        return self.tent


class _Fab:
    def __init__(self, repo):
        self.repo = repo


def test_comando_grava_a_planilha_no_caminho_padrao(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(S, "OUT_DIR", tmp_path)
    repo = _Repo([{"artigo_id": 3, "titulo": "T3", "link": "https://x/3"}, {"artigo_id": 5, "titulo": "T5", "link": None}],
                 {5: {"requisitado_em": "2026-11-27T10:00:00+00:00", "http_status": None, "erro": "robots_inacessivel"}})
    main.matriz_pendentes(argparse.Namespace(banco="vies", saida=None), _Fab(repo))
    caminho = tmp_path / "matriz_pendentes_vies.xlsx"
    assert capsys.readouterr().out.strip() == f"Planilha com 2 artigos sem documento: {caminho}"
    assert repo.pedidos == [("selecao", None, None, True), ("tentativas", [3, 5])]
    assert _ler(caminho.read_bytes())[1:] == [
        [3, "T3", "https://x/3", None, "não tentado", "3.pdf"],
        [5, "T5", None, "2026-11-27T10:00:00+00:00", "robots_inacessivel", "5.pdf"]]


def test_comando_com_saida_escolhida(tmp_path, capsys):
    destino = tmp_path / "sub" / "minha.xlsx"
    main.matriz_pendentes(argparse.Namespace(banco="real", saida=str(destino)), _Fab(_Repo([], {})))
    assert destino.exists() and _ler(destino.read_bytes()) == [CABECALHO]
    assert capsys.readouterr().out.strip() == f"Planilha com 0 artigos sem documento: {destino}"


def test_falha_ao_gravar_propaga(tmp_path, monkeypatch):
    erro = OSError("disco cheio")

    def falha(self, dados):
        raise erro

    monkeypatch.setattr(pathlib.Path, "write_bytes", falha)
    with pytest.raises(OSError) as e:
        main.matriz_pendentes(argparse.Namespace(banco="real", saida=str(tmp_path / "x.xlsx")), _Fab(_Repo([], {})))
    assert e.value is erro


def test_comando_pela_linha_de_comando(ambiente_cli, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-pendentes", "--simulado"])
    main.main()
    caminho = ambiente_cli / "outputs" / "matriz_pendentes_real.xlsx"
    assert f"Planilha com 0 artigos sem documento: {caminho}" in capsys.readouterr().out
    assert _ler(caminho.read_bytes()) == [CABECALHO]


def test_ajuda_geral_e_opcoes_exatas():
    r = subprocess.run([sys.executable, "main.py", "--help"], cwd=RAIZ, capture_output=True, text=True,
                       timeout=120, env={"PYTHON_DOTENV_DISABLED": "1", "PATH": "/usr/bin:/bin"})
    assert "gera a planilha dos artigos da matriz ainda sem documento, para baixar à mão" in " ".join(r.stdout.split())
    r = subprocess.run([sys.executable, "main.py", "matriz-pendentes", "--help"], cwd=RAIZ, capture_output=True, text=True,
                       timeout=120, env={"PYTHON_DOTENV_DISABLED": "1", "PATH": "/usr/bin:/bin"})
    texto = " ".join(r.stdout.split())
    assert "arquivo .xlsx de saída (padrão: outputs/matriz_pendentes_<banco>.xlsx)" in texto and "--simulado" in texto
    descricao = r.stdout.split("\n\n")[1]                       # o bloco entre o uso e os argumentos
    assert " ".join(descricao.split()) == "gera a planilha dos artigos da matriz ainda sem documento, para baixar à mão"


def test_ajuda_do_comando():
    r = subprocess.run([sys.executable, "main.py", "matriz-pendentes", "--help"], cwd=RAIZ, capture_output=True, text=True,
                       timeout=120, env={"PYTHON_DOTENV_DISABLED": "1", "PATH": "/usr/bin:/bin"})
    texto = " ".join(r.stdout.split())
    assert r.returncode == 0
    assert "gera a planilha dos artigos da matriz ainda sem documento, para baixar à mão" in texto
    assert "--saida" in texto and "--banco" in texto


@pytest.mark.parametrize("saida", ["", "   ", "\t"])
def test_saida_vazia_e_recusada_antes_do_banco(saida, tmp_path, monkeypatch):
    monkeypatch.setattr(S, "OUT_DIR", tmp_path)
    repo = _Repo([], {})
    with pytest.raises(SystemExit) as e:
        main.matriz_pendentes(argparse.Namespace(banco="vies", saida=saida), _Fab(repo))
    assert str(e.value) == "Informe um caminho de arquivo em --saida."
    assert repo.pedidos == [] and not (tmp_path / "matriz_pendentes_vies.xlsx").exists()
