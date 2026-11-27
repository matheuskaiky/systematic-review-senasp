"""Envio em lote: uma pasta com arquivos `<numero do artigo>.pdf`, baixados a mao pelo pesquisador, vira documentos da
matriz pelo mesmo registro do envio de um arquivo (`matriz-enviar-pdf`)."""
import argparse
import pathlib
import subprocess
import sys

import pytest

import main
from adaptadores.bruto_local import BrutoLocal
from adaptadores.extrator_paginas import ExtratorPaginas
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import matriz as AM
from apoio_pdf import pdf_com_paginas
from dominio.documentos import artigo_do_nome_de_arquivo

RAIZ = pathlib.Path(__file__).resolve().parent.parent
PDF_A = pdf_com_paginas(["Primeiro artigo sobre policiamento.", "Segunda pagina."])
PDF_B = pdf_com_paginas(["Outro artigo, sobre videomonitoramento."])
PDF_VAZIO = pdf_com_paginas(["", ""])


# ====================== nome do arquivo -> artigo ======================

@pytest.mark.parametrize("nome, esperado", [
    ("1.pdf", 1), ("7.pdf", 7), ("123456.pdf", 123456), ("9223372036854775807.pdf", 9223372036854775807),
    ("9223372036854775808.pdf", None), ("99999999999999999999.pdf", None), ("1" * 5000 + ".pdf", None),
    ("0.pdf", None), ("007.pdf", None), ("-1.pdf", None), ("+1.pdf", None), ("1.5.pdf", None),
    ("7.PDF", None), ("7.Pdf", None), ("7.pdf.pdf", None), ("7.txt", None), ("7", None), (".pdf", None),
    (" 7.pdf", None), ("7.pdf ", None), ("7 .pdf", None), ("７.pdf", None), ("٧.pdf", None),
    ("artigo-7.pdf", None), ("7-artigo.pdf", None), ("", None), (None, None), (7, None), (b"7.pdf", None),
])
def test_artigo_do_nome_de_arquivo(nome, esperado):
    assert artigo_do_nome_de_arquivo(nome) == esperado


# ====================== comando, chamado no mesmo processo ======================

class _Fab:
    def __init__(self, repo, bruto):
        self.repo, self.bruto, self.extrator_pdf = repo, bruto, ExtratorPaginas()


@pytest.fixture
def amb(tmp_path):
    repo = RepositorioSQLite(tmp_path / "b.db")
    for i in (1, 2, 3, 10):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}", link=None)
    repo.conn.commit()
    pasta = tmp_path / "baixados"
    pasta.mkdir()
    yield repo, BrutoLocal(tmp_path / "raw"), pasta
    repo.conn.close()


def _rodar(amb, capsys):
    repo, bruto, pasta = amb
    main.matriz_importar_pdfs(argparse.Namespace(pasta=str(pasta)), _Fab(repo, bruto))
    return capsys.readouterr().out.splitlines()


def test_lote_completo_com_cada_desfecho_em_ordem_de_nome(amb, capsys):
    repo, bruto, pasta = amb
    AM.registrar_documento(repo, bruto, ExtratorPaginas(), 3, PDF_B, "envio")
    (pasta / "2.pdf").write_bytes(PDF_A)
    (pasta / "10.pdf").write_bytes(PDF_B)          # mesmo conteudo de outro artigo: reaproveitado, conta como registrado
    (pasta / "3.pdf").write_bytes(PDF_B)           # o mesmo documento ja estava no artigo 3
    (pasta / "99.pdf").write_bytes(PDF_A)          # artigo inexistente
    (pasta / "1.pdf").write_bytes(PDF_VAZIO)       # sem texto
    (pasta / "leia-me.txt").write_text("x")
    (pasta / "subpasta").mkdir()
    saida = _rodar(amb, capsys)
    assert saida == [
        "1.pdf: recusado (O documento não tem texto em nenhuma página.)",
        "10.pdf: registrado para o artigo 10, 1 páginas (1 com texto).",
        "2.pdf: registrado para o artigo 2, 2 páginas (2 com texto).",
        "3.pdf: já estava registrado para o artigo 3.",
        "99.pdf: recusado (Artigo inexistente.)",
        "leia-me.txt: ignorado (o nome deve ser <número do artigo>.pdf)",
        "Registrados: 2. Já registrados: 1. Recusados: 2. Ignorados: 1.",
    ]
    assert repo.documento_do_artigo(2)["origem"] == "envio" and repo.documento_do_artigo(2)["enviado_por"] == "linha-de-comando"
    assert repo.documento_do_artigo(10) is not None and repo.documento_do_artigo(1) is None
    assert not repo.conn.in_transaction


def test_pasta_vazia(amb, capsys):
    assert _rodar(amb, capsys) == ["Registrados: 0. Já registrados: 0. Recusados: 0. Ignorados: 0."]


def test_arquivo_grande_e_recusado_sem_ser_lido(amb, capsys, monkeypatch):
    repo, bruto, pasta = amb
    grande = pasta / "2.pdf"
    grande.write_bytes(b"%PDF-" + b"0" * 20_000_001)
    lidos = []
    original = pathlib.Path.read_bytes
    monkeypatch.setattr(pathlib.Path, "read_bytes", lambda self: lidos.append(self.name) or original(self))
    assert _rodar(amb, capsys) == ["2.pdf: recusado (O arquivo passa de 20 MB.)",
                                   "Registrados: 0. Já registrados: 0. Recusados: 1. Ignorados: 0."]
    assert lidos == []


def test_limite_exato_de_20_mb_e_aceito_para_leitura(amb, capsys):
    repo, bruto, pasta = amb
    (pasta / "2.pdf").write_bytes(b"x" * 20_000_000)                   # no limite: lido; recusado por nao ser PDF
    assert _rodar(amb, capsys)[0] == "2.pdf: recusado (O arquivo não é um PDF.)"


def test_reaproveita_o_registro_do_envio_de_um_arquivo(amb, capsys, monkeypatch):
    repo, bruto, pasta = amb
    (pasta / "2.pdf").write_bytes(PDF_A)
    chamadas = []

    def falso(repo_, bruto_, extrator, artigo_id, conteudo, origem, **k):
        chamadas.append((artigo_id, origem, k.get("enviado_por"), len(conteudo)))
        return {"documento_id": 1, "novo": True, "reaproveitado": False, "n_paginas": 9, "paginas_com_texto": 8}

    monkeypatch.setattr(main.matriz_app, "registrar_documento", falso)
    assert _rodar(amb, capsys)[0] == "2.pdf: registrado para o artigo 2, 9 páginas (8 com texto)."
    assert chamadas == [(2, "envio", "linha-de-comando", len(PDF_A))]


def test_um_arquivo_recusado_nao_impede_os_outros(amb, capsys):
    repo, bruto, pasta = amb
    (pasta / "1.pdf").write_bytes(b"nao e pdf")
    (pasta / "2.pdf").write_bytes(PDF_A)
    saida = _rodar(amb, capsys)
    assert saida[:2] == ["1.pdf: recusado (O arquivo não é um PDF.)", "2.pdf: registrado para o artigo 2, 2 páginas (2 com texto)."]
    assert repo.documento_do_artigo(2) is not None


def test_rodar_de_novo_e_idempotente(amb, capsys):
    repo, bruto, pasta = amb
    (pasta / "2.pdf").write_bytes(PDF_A)
    _rodar(amb, capsys)
    n = repo.conn.execute("SELECT count(*) FROM artigo_documentos").fetchone()[0]
    assert _rodar(amb, capsys) == ["2.pdf: já estava registrado para o artigo 2.",
                                   "Registrados: 0. Já registrados: 1. Recusados: 0. Ignorados: 0."]
    assert repo.conn.execute("SELECT count(*) FROM artigo_documentos").fetchone()[0] == n


# ====================== linha de comando: recusas antes de abrir o banco ======================

def _cli(*args):
    r = subprocess.run([sys.executable, "main.py", *args], cwd=RAIZ, capture_output=True, text=True, timeout=120,
                       env={"PYTHON_DOTENV_DISABLED": "1", "PATH": "/usr/bin:/bin"})
    return r.returncode, r.stdout + r.stderr


def test_pasta_inexistente_recusa_antes_de_abrir_o_banco():
    codigo, saida = _cli("matriz-importar-pdfs", "/nao/existe", "--simulado")
    assert codigo == 1 and "Pasta não encontrada: /nao/existe" in saida


def test_arquivo_no_lugar_da_pasta(tmp_path):
    f = tmp_path / "1.pdf"
    f.write_bytes(PDF_A)
    codigo, saida = _cli("matriz-importar-pdfs", str(f), "--simulado")
    assert codigo == 1 and f"Pasta não encontrada: {f}" in saida


def test_pasta_e_obrigatoria():
    codigo, _ = _cli("matriz-importar-pdfs", "--simulado")
    assert codigo == 2


def test_ajuda_do_comando():
    codigo, saida = _cli("matriz-importar-pdfs", "--help")
    assert codigo == 0
    assert "registra de uma vez os PDFs de uma pasta, cada um com o nome <número do artigo>.pdf" in " ".join(saida.split())
    assert "--banco" in saida and "--simulado" in saida


# ====================== respostas a pre-revisao do contrato ======================

class _FabQueNaoPodeSerUsada:
    @property
    def repo(self):
        raise AssertionError("o banco foi aberto")

    bruto = extrator_pdf = repo


def test_pasta_inexistente_nao_toca_no_banco(tmp_path):
    with pytest.raises(SystemExit) as e:
        main.matriz_importar_pdfs(argparse.Namespace(pasta=str(tmp_path / "nao")), _FabQueNaoPodeSerUsada())
    assert str(e.value) == f"Pasta não encontrada: {tmp_path / 'nao'}"


def test_subpasta_nao_e_percorrida(amb, capsys):
    repo, bruto, pasta = amb
    (pasta / "sub").mkdir()
    (pasta / "sub" / "2.pdf").write_bytes(PDF_A)
    assert _rodar(amb, capsys) == ["Registrados: 0. Já registrados: 0. Recusados: 0. Ignorados: 0."]
    assert repo.documento_do_artigo(2) is None


def test_nome_invalido_vem_antes_do_tamanho(amb, capsys):
    repo, bruto, pasta = amb
    (pasta / "leia-me.txt").write_bytes(b"x" * 20_000_001)
    assert _rodar(amb, capsys)[0] == "leia-me.txt: ignorado (o nome deve ser <número do artigo>.pdf)"


@pytest.mark.parametrize("nome, mostrado", [
    ("ruim\nnome.pdf", "ruim?nome.pdf"), ("a\tb.pdf", "a?b.pdf"), ("x\x7fy.txt", "x?y.txt"), ("ação.pdf", "ação.pdf"),
])
def test_caracteres_de_controle_no_nome_viram_interrogacao(amb, capsys, nome, mostrado):
    repo, bruto, pasta = amb
    (pasta / nome).write_bytes(b"x")
    saida = _rodar(amb, capsys)
    assert saida == [f"{mostrado}: ignorado (o nome deve ser <número do artigo>.pdf)",
                     "Registrados: 0. Já registrados: 0. Recusados: 0. Ignorados: 1."]


def test_erro_inesperado_propaga_sem_resumo(amb, capsys, monkeypatch):
    repo, bruto, pasta = amb
    (pasta / "2.pdf").write_bytes(PDF_A)
    (pasta / "3.pdf").write_bytes(PDF_B)

    def explode(*a, **k):
        raise RuntimeError("disco cheio")

    monkeypatch.setattr(main.matriz_app, "registrar_documento", explode)
    with pytest.raises(RuntimeError, match="disco cheio"):
        main.matriz_importar_pdfs(argparse.Namespace(pasta=str(pasta)), _Fab(repo, bruto))
    assert capsys.readouterr().out == ""                                    # nenhum resumo parcial


def test_segunda_rodada_nao_altera_o_banco(amb, capsys):
    repo, bruto, pasta = amb
    (pasta / "2.pdf").write_bytes(PDF_A)
    _rodar(amb, capsys)
    antes = [tuple(r) for r in repo.conn.execute("SELECT * FROM artigo_documentos ORDER BY documento_id")]
    paginas = [tuple(r) for r in repo.conn.execute("SELECT * FROM documento_paginas ORDER BY 1, 2")]
    mudancas = repo.conn.total_changes
    _rodar(amb, capsys)
    assert repo.conn.total_changes == mudancas
    assert [tuple(r) for r in repo.conn.execute("SELECT * FROM artigo_documentos ORDER BY documento_id")] == antes
    assert [tuple(r) for r in repo.conn.execute("SELECT * FROM documento_paginas ORDER BY 1, 2")] == paginas


# ====================== segunda rodada da revisao do contrato ======================

def _vigiar_leituras(monkeypatch):
    """Registra toda abertura de arquivo por `Path.open` (que `read_bytes` usa) ou pelo `open` embutido."""
    import builtins
    abertos = []
    p_open, b_open = pathlib.Path.open, builtins.open

    def p_vigiado(self, *a, **k):
        abertos.append(pathlib.Path(self).name)
        return p_open(self, *a, **k)

    def b_vigiado(arquivo, *a, **k):
        abertos.append(pathlib.Path(str(arquivo)).name)
        return b_open(arquivo, *a, **k)

    monkeypatch.setattr(pathlib.Path, "open", p_vigiado)
    monkeypatch.setattr(builtins, "open", b_vigiado)
    return abertos


def test_arquivo_no_lugar_da_pasta_nao_toca_no_banco(tmp_path):
    f = tmp_path / "1.pdf"
    f.write_bytes(PDF_A)
    with pytest.raises(SystemExit) as e:
        main.matriz_importar_pdfs(argparse.Namespace(pasta=str(f)), _FabQueNaoPodeSerUsada())
    assert str(e.value) == f"Pasta não encontrada: {f}"


def test_nome_invalido_grande_nao_e_aberto(amb, capsys, monkeypatch):
    repo, bruto, pasta = amb
    (pasta / "leia-me.txt").write_bytes(b"x" * 20_000_001)
    abertos = _vigiar_leituras(monkeypatch)
    assert _rodar(amb, capsys)[0] == "leia-me.txt: ignorado (o nome deve ser <número do artigo>.pdf)"
    assert "leia-me.txt" not in abertos


def test_arquivo_grande_nao_e_aberto_por_nenhum_caminho(amb, capsys, monkeypatch):
    repo, bruto, pasta = amb
    (pasta / "2.pdf").write_bytes(b"%PDF-" + b"0" * 20_000_001)
    abertos = _vigiar_leituras(monkeypatch)
    assert _rodar(amb, capsys)[0] == "2.pdf: recusado (O arquivo passa de 20 MB.)"
    assert "2.pdf" not in abertos


@pytest.mark.parametrize("codigo", list(range(1, 32)) + [127])          # 0 (NUL) nao cabe em nome de arquivo POSIX
def test_todo_caractere_de_controle_vira_interrogacao(amb, capsys, codigo):
    repo, bruto, pasta = amb
    (pasta / f"a{chr(codigo)}b.pdf").write_bytes(b"x")
    assert _rodar(amb, capsys)[0] == "a?b.pdf: ignorado (o nome deve ser <número do artigo>.pdf)"


def test_caracteres_comuns_ficam_como_estao(amb, capsys):
    repo, bruto, pasta = amb
    nome = "a b~é ç_ü!(1)[x]{y}~.txt"
    (pasta / nome).write_bytes(b"x")
    assert _rodar(amb, capsys)[0] == f"{nome}: ignorado (o nome deve ser <número do artigo>.pdf)"


def test_erro_depois_de_um_arquivo_registrado_nao_imprime_nada(amb, capsys, monkeypatch):
    repo, bruto, pasta = amb
    (pasta / "2.pdf").write_bytes(PDF_A)
    (pasta / "3.pdf").write_bytes(PDF_B)
    original = main.matriz_app.registrar_documento
    chamadas = []

    def segunda_explode(*a, **k):
        chamadas.append(a[3])
        if len(chamadas) == 2:
            raise RuntimeError("disco cheio")
        return original(*a, **k)

    monkeypatch.setattr(main.matriz_app, "registrar_documento", segunda_explode)
    with pytest.raises(RuntimeError, match="disco cheio"):
        main.matriz_importar_pdfs(argparse.Namespace(pasta=str(pasta)), _Fab(repo, bruto))
    assert chamadas == [2, 3] and capsys.readouterr().out == ""
    assert repo.documento_do_artigo(2) is not None                     # o primeiro ficou registrado
