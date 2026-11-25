"""Extrator local de texto principal em HTML, dividido em seções numeradas."""
import trafilatura

from dominio.documentos import TAMANHO_SECAO_HTML, dividir_em_secoes


class ExtratorHtmlSecoes:
    """Extrai o texto principal de HTML com trafilatura e divide em seções citáveis."""

    nome = "trafilatura"
    formato = "html"

    def extrair(self, conteudo):
        """Extrai parágrafos de `conteudo` e devolve `[(numero, texto)]` via `dividir_em_secoes`."""
        if not conteudo:
            return []
        try:
            extraido = trafilatura.extract(conteudo)
        except Exception:
            return []
        if not extraido:
            return []
        paragrafos = [linha.strip() for linha in extraido.splitlines() if linha.strip()]
        if not paragrafos:
            return []
        return dividir_em_secoes("\n\n".join(paragrafos), TAMANHO_SECAO_HTML)
