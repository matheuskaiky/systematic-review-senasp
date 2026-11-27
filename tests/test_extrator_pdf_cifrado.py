"""PDF cifrado so com senha de dono (a protecao de "permissoes" que todo leitor abre sem senha): o extrator local
le o texto. O AES exige a biblioteca `cryptography`, declarada em requirements.txt."""
import io
import pathlib

import pytest
from pypdf import PdfReader, PdfWriter

from adaptadores.extrator_paginas import ExtratorPaginas
from apoio_pdf import pdf_com_paginas

RAIZ = pathlib.Path(__file__).resolve().parent.parent


def _cifrado(paginas, algoritmo):
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_com_paginas(paginas))))
    w.encrypt(user_password="", owner_password="dono-secreto", algorithm=algoritmo)
    saida = io.BytesIO()
    w.write(saida)
    return saida.getvalue()


@pytest.mark.parametrize("algoritmo", ["AES-128", "AES-256"])
def test_pdf_com_aes_e_sem_senha_de_usuario_e_lido(algoritmo):
    conteudo = _cifrado(["Primeira pagina sobre policiamento.", "", "Terceira pagina."], algoritmo)
    assert PdfReader(io.BytesIO(conteudo)).is_encrypted
    assert ExtratorPaginas().extrair(conteudo) == [
        (1, "Primeira pagina sobre policiamento."), (2, ""), (3, "Terceira pagina.")]


def test_pdf_com_senha_de_usuario_continua_ilegivel():
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_com_paginas(["Texto."]))))
    w.encrypt(user_password="senha-do-leitor", owner_password="dono", algorithm="AES-128")
    saida = io.BytesIO()
    w.write(saida)
    with pytest.raises(ValueError, match="^O arquivo não é um PDF legível.$"):
        ExtratorPaginas().extrair(saida.getvalue())


def test_cryptography_declarada_com_versao_fixa():
    linhas = [l.strip() for l in (RAIZ / "requirements.txt").read_text(encoding="utf-8").splitlines()]
    assert "cryptography==50.0.2" in linhas


def test_trava_cobre_cada_pacote_do_requirements_com_a_mesma_versao():
    """O CI e as imagens instalam `requirements.lock.txt`; `requirements.txt` e a lista declarada. Toda
    dependencia declarada precisa estar travada, e uma versao fixada nos dois arquivos e a mesma."""
    import re
    trava = {}
    for linha in (RAIZ / "requirements.lock.txt").read_text(encoding="utf-8").splitlines():
        if linha.strip() and not linha.startswith("#"):
            nome, _, versao = linha.strip().partition("==")
            trava[re.sub(r"[-_.]+", "-", nome.split("[")[0]).lower()] = versao
    for linha in (RAIZ / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if not linha.strip() or linha.startswith("#"):
            continue
        nome, _, versao = linha.strip().partition("==")
        chave = re.sub(r"[-_.]+", "-", nome.split("[")[0]).lower()
        assert chave in trava, f"{nome} fora de requirements.lock.txt"
        if versao:
            assert trava[chave] == versao, f"{nome}: {versao} no requirements.txt e {trava[chave]} na trava"


def test_trava_tem_as_dependencias_da_cryptography():
    linhas = (RAIZ / "requirements.lock.txt").read_text(encoding="utf-8").splitlines()
    for linha in ("cryptography==50.0.2", "cffi==2.1.1", "pycparser==3.12"):
        assert linha in linhas
