"""Envio de PDFs em lote numa regra só: `aplicacao.matriz.registrar_lote` decide cada arquivo `<número do artigo>.pdf`, na ordem
recebida, com os mesmos textos da linha de comando, e devolve as linhas e o resumo; `matriz-importar-pdfs` só lista a pasta e imprime.
O conteúdo de um arquivo com nome inválido ou acima de 20 MB nunca é lido."""
import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import main  # noqa: E402
from adaptadores.bruto_local import BrutoLocal  # noqa: E402
from adaptadores.extrator_paginas import ExtratorPaginas  # noqa: E402
from adaptadores.repositorio_sqlite import RepositorioSQLite  # noqa: E402
from aplicacao import matriz as AM  # noqa: E402
from apoio_pdf import pdf_com_paginas  # noqa: E402
from dominio import documentos as D  # noqa: E402

PDF_A = pdf_com_paginas(["Primeiro artigo sobre policiamento.", "Segunda pagina."])
PDF_B = pdf_com_paginas(["Outro artigo, sobre videomonitoramento."])
PDF_VAZIO = pdf_com_paginas(["", ""])
RESUMO_VAZIO = "Registrados: 0. Já registrados: 0. Recusados: 0. Ignorados: 0."


@pytest.fixture
def amb(tmp_path):
    repo = RepositorioSQLite(tmp_path / "b.db")
    for i in (1, 2, 3, 10):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}", link=None)
    repo.conn.commit()
    yield repo, BrutoLocal(tmp_path / "raw"), ExtratorPaginas()
    repo.conn.close()


def _arquivo(nome, conteudo, lidos):
    def ler():
        lidos.append(nome)
        return conteudo
    return (nome, len(conteudo), ler)


def test_lote_com_cada_desfecho_na_ordem_recebida(amb):
    repo, bruto, extrator = amb
    AM.registrar_documento(repo, bruto, extrator, 3, PDF_B, "envio")
    lidos = []
    arquivos = [_arquivo(n, c, lidos) for n, c in [("2.pdf", PDF_A), ("leia-me.txt", b"x"), ("10.pdf", PDF_B), ("3.pdf", PDF_B),
                                                    ("99.pdf", PDF_A), ("1.pdf", PDF_VAZIO)]]
    r = AM.registrar_lote(repo, bruto, extrator, arquivos, "ana")
    assert r == {
        "linhas": [
            "2.pdf: registrado para o artigo 2, 2 páginas (2 com texto).",
            "leia-me.txt: ignorado (o nome deve ser <número do artigo>.pdf)",
            "10.pdf: registrado para o artigo 10, 1 páginas (1 com texto).",
            "3.pdf: já estava registrado para o artigo 3.",
            "99.pdf: recusado (Artigo inexistente.)",
            "1.pdf: recusado (O documento não tem texto em nenhuma página.)",
        ],
        "resumo": "Registrados: 2. Já registrados: 1. Recusados: 2. Ignorados: 1.",
        "registrados": 2, "ja_registrados": 1, "recusados": 2, "ignorados": 1,
    }
    assert lidos == ["2.pdf", "10.pdf", "3.pdf", "99.pdf", "1.pdf"]
    assert repo.documento_do_artigo(2)["enviado_por"] == "ana" and repo.documento_do_artigo(2)["origem"] == "envio"
    assert not repo.conn.in_transaction


def test_lote_vazio(amb):
    repo, bruto, extrator = amb
    assert AM.registrar_lote(repo, bruto, extrator, [], "ana") == {
        "linhas": [], "resumo": RESUMO_VAZIO, "registrados": 0, "ja_registrados": 0, "recusados": 0, "ignorados": 0}


@pytest.mark.parametrize("tamanho, lido, linha", [
    (20_000_001, False, "2.pdf: recusado (O arquivo passa de 20 MB.)"),
    (20_000_000, True, "2.pdf: recusado (O arquivo não é um PDF.)"),
])
def test_limite_de_20_mb_pelo_tamanho_declarado(amb, tamanho, lido, linha):
    repo, bruto, extrator = amb
    lidos = []
    r = AM.registrar_lote(repo, bruto, extrator, [("2.pdf", tamanho, lambda: lidos.append(1) or b"x" * 20_000_000)], "ana")
    assert r["linhas"] == [linha] and bool(lidos) is lido


def test_nome_invalido_vem_antes_do_tamanho_e_nao_e_lido(amb):
    repo, bruto, extrator = amb
    lidos = []
    r = AM.registrar_lote(repo, bruto, extrator, [("grande.pdf", 30_000_000, lambda: lidos.append(1) or b"")], "ana")
    assert r["linhas"] == ["grande.pdf: ignorado (o nome deve ser <número do artigo>.pdf)"] and lidos == []


@pytest.mark.parametrize("nome, mostrado", [("a\x00b.pdf", "a?b.pdf"), ("x\x1fy", "x?y"), ("z\x7f", "z?"), ("ação.pdf", "ação.pdf")])
def test_nome_mostrado_sem_caracteres_de_controle(amb, nome, mostrado):
    repo, bruto, extrator = amb
    r = AM.registrar_lote(repo, bruto, extrator, [(nome, 1, lambda: b"x")], "ana")
    assert r["linhas"] == [f"{mostrado}: ignorado (o nome deve ser <número do artigo>.pdf)"]


def test_nome_exibido_no_dominio():
    assert D.nome_exibido("a\x00b\x1f\x7fc") == "a?b??c"
    assert D.nome_exibido("ação 7.pdf") == "ação 7.pdf"


def test_erro_inesperado_propaga(amb, monkeypatch):
    repo, bruto, extrator = amb

    def explode(*a, **k):
        raise RuntimeError("disco cheio")

    monkeypatch.setattr(AM, "registrar_documento", explode)
    with pytest.raises(RuntimeError, match="disco cheio"):
        AM.registrar_lote(repo, bruto, extrator, [("2.pdf", len(PDF_A), lambda: PDF_A)], "ana")


def test_usa_o_registro_de_um_arquivo(amb, monkeypatch):
    repo, bruto, extrator = amb
    chamadas = []

    def falso(repo_, bruto_, extrator_, artigo_id, conteudo, origem, **k):
        chamadas.append((artigo_id, origem, k.get("enviado_por"), conteudo))
        return {"documento_id": 1, "novo": True, "reaproveitado": False, "n_paginas": 9, "paginas_com_texto": 8}

    monkeypatch.setattr(AM, "registrar_documento", falso)
    r = AM.registrar_lote(repo, bruto, extrator, [("2.pdf", 3, lambda: b"abc")], "ana")
    assert r["linhas"] == ["2.pdf: registrado para o artigo 2, 9 páginas (8 com texto)."]
    assert chamadas == [(2, "envio", "ana", b"abc")]


class _Fab:
    def __init__(self, repo, bruto):
        self.repo, self.bruto, self.extrator_pdf = repo, bruto, ExtratorPaginas()


def test_comando_usa_registrar_lote(amb, tmp_path, monkeypatch, capsys):
    """A linha de comando passa os arquivos da pasta, em ordem de nome, com o autor "linha-de-comando", e imprime o que a regra
    devolve: as linhas e depois o resumo."""
    repo, bruto, _ = amb
    pasta = tmp_path / "baixados"
    pasta.mkdir()
    (pasta / "b.pdf").write_bytes(b"12")
    (pasta / "a.pdf").write_bytes(b"1")
    (pasta / "sub").mkdir()
    recebidos = []

    def falso(repo_, bruto_, extrator_, arquivos, enviado_por):
        recebidos.extend((n, t, ler()) for n, t, ler in arquivos)
        recebidos.append(enviado_por)
        return {"linhas": ["linha um", "linha dois"], "resumo": "o resumo", "registrados": 0, "ja_registrados": 0,
                "recusados": 0, "ignorados": 0}

    monkeypatch.setattr(main.matriz_app, "registrar_lote", falso)
    main.matriz_importar_pdfs(argparse.Namespace(pasta=str(pasta)), _Fab(repo, bruto))
    assert capsys.readouterr().out.splitlines() == ["linha um", "linha dois", "o resumo"]
    assert recebidos == [("a.pdf", 1, b"1"), ("b.pdf", 2, b"12"), "linha-de-comando"]


def test_comando_mostra_o_nome_pelo_dominio(amb, tmp_path, monkeypatch, capsys):
    repo, bruto, _ = amb
    pasta = tmp_path / "baixados"
    pasta.mkdir()
    (pasta / "leia.txt").write_bytes(b"x")
    monkeypatch.setattr(D, "nome_exibido", lambda nome: "TROCADO")
    main.matriz_importar_pdfs(argparse.Namespace(pasta=str(pasta)), _Fab(repo, bruto))
    assert capsys.readouterr().out.splitlines()[0] == "TROCADO: ignorado (o nome deve ser <número do artigo>.pdf)"


def test_erro_ao_ler_propaga_mesmo_sendo_value_error(amb):
    """Só o ValueError do registro vira recusa; o erro da leitura do arquivo propaga, como na linha de comando de antes."""
    repo, bruto, extrator = amb

    def ler():
        raise ValueError("leitura falhou")

    with pytest.raises(ValueError, match="leitura falhou"):
        AM.registrar_lote(repo, bruto, extrator, [("2.pdf", 10, ler)], "ana")


def test_aceita_um_gerador_na_ordem_recebida(amb, monkeypatch):
    repo, bruto, extrator = amb
    vistos = []

    def falso(repo_, bruto_, extrator_, artigo_id, conteudo, origem, **k):
        vistos.append(artigo_id)
        return {"documento_id": 1, "novo": True, "reaproveitado": False, "n_paginas": 1, "paginas_com_texto": 1}

    monkeypatch.setattr(AM, "registrar_documento", falso)
    gerador = ((f"{i}.pdf", 1, lambda: b"x") for i in (10, 2, 3))
    r = AM.registrar_lote(repo, bruto, extrator, gerador, "ana")
    assert vistos == [10, 2, 3] and r["registrados"] == 3
    assert AM.registrar_lote(repo, bruto, extrator, iter(()), "ana")["resumo"] == RESUMO_VAZIO


def test_artigo_pelo_dominio(amb, monkeypatch):
    repo, bruto, extrator = amb
    monkeypatch.setattr(D, "artigo_do_nome_de_arquivo", lambda nome: 2 if nome == "qualquer" else None)
    chamadas = []

    def falso(repo_, bruto_, extrator_, artigo_id, conteudo, origem, **k):
        chamadas.append(artigo_id)
        return {"documento_id": 1, "novo": False, "reaproveitado": False, "n_paginas": 1, "paginas_com_texto": 1}

    monkeypatch.setattr(AM, "registrar_documento", falso)
    r = AM.registrar_lote(repo, bruto, extrator, [("qualquer", 1, lambda: b"x"), ("2.pdf", 1, lambda: b"x")], "ana")
    assert r["linhas"] == ["qualquer: já estava registrado para o artigo 2.",
                           "2.pdf: ignorado (o nome deve ser <número do artigo>.pdf)"]
    assert chamadas == [2]


def test_nome_vazio_e_ignorado_sem_ler(amb):
    repo, bruto, extrator = amb
    lidos = []
    r = AM.registrar_lote(repo, bruto, extrator, [("", 0, lambda: lidos.append(1) or b"")], "ana")
    assert r["linhas"] == [": ignorado (o nome deve ser <número do artigo>.pdf)"] and r["ignorados"] == 1 and lidos == []


def test_main_nao_guarda_copia_do_nome_exibido():
    assert not hasattr(main, "_nome_exibido")
