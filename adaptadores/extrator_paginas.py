"""Extrator local de PDF página a página usando pypdf."""
import io

from pypdf import PdfReader


class ExtratorPaginas:
    """Extrai o texto de cada página de um PDF, mantendo páginas vazias na numeração."""

    nome = "pypdf"
    formato = "pdf"

    def extrair(self, conteudo):
        """Devolve lista `[(numero, texto)]` a partir de 1, ou lança `ValueError` se o PDF não for legível."""
        if not isinstance(conteudo, (bytes, bytearray)) or not bytes(conteudo).startswith(b"%PDF-"):
            raise ValueError("O arquivo não é um PDF legível.")
        try:
            leitor = PdfReader(io.BytesIO(conteudo))
            return [(n, pagina.extract_text() or "") for n, pagina in enumerate(leitor.pages, 1)]
        except Exception as exc:
            raise ValueError("O arquivo não é um PDF legível.") from exc
