from adaptadores.busca_perplexity import BuscaPerplexity
from adaptadores.busca_serpapi_google import BuscaSerpApiGoogle
from adaptadores.academico_arxiv import AcademicoArxiv
from adaptadores.academico_openalex import AcademicoOpenAlex
from adaptadores.academico_serpapi_scholar import AcademicoSerpApiScholar
from adaptadores.fetcher_requests import FetcherRequests
from adaptadores.extrator_padrao import ExtratorPadrao
from adaptadores.classificador_gemini import ClassificadorGemini
from adaptadores.triador_gemini import TriadorEscopoGemini
from adaptadores.preenchedor_matriz_gemini import PreenchedorMatrizGemini
from adaptadores.leitor_pdf_gemini import LeitorPdfGemini
from adaptadores.classificador_openai_compat import ClassificadorOpenAICompat
from adaptadores.classificador_anthropic import ClassificadorAnthropic
from adaptadores.triador_anthropic import TriadorEscopoAnthropic
from adaptadores.preenchedor_matriz_anthropic import PreenchedorMatrizAnthropic
from adaptadores.leitor_pdf_anthropic import LeitorPdfAnthropic
from adaptadores.embeddings_gemini import EmbeddingsGemini
from adaptadores.fonte_core import FonteCore
from adaptadores.metadados_crossref import MetadadosCrossref
from adaptadores.metadados_openalex import MetadadosOpenAlex
from adaptadores.texto_aberto_openalex import TextoAbertoOpenAlex
from adaptadores.texto_aberto_unpaywall import TextoAbertoUnpaywall
from adaptadores.texto_aberto_semantic_scholar import TextoAbertoSemanticScholar
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores.bruto_gcs import BrutoGCS
from adaptadores.bruto_local import BrutoLocal
from adaptadores.exportador_excel import ExportadorExcel
from adaptadores.executor_cloud_run import ExecutorCloudRun
from adaptadores.executor_processo_local import ExecutorProcessoLocal

REGISTROS = {
    "busca_web": {"perplexity_search": BuscaPerplexity, "serpapi_google": BuscaSerpApiGoogle},
    "academico": {"serpapi_scholar": AcademicoSerpApiScholar, "openalex_busca": AcademicoOpenAlex, "arxiv_busca": AcademicoArxiv},
    "fetcher": {"requests": FetcherRequests},
    "extrator": {"padrao": ExtratorPadrao},
    "classificador": {"gemini": ClassificadorGemini, "openai_compat": ClassificadorOpenAICompat, "anthropic": ClassificadorAnthropic},
    "triador": {"gemini": TriadorEscopoGemini, "anthropic": TriadorEscopoAnthropic},
    "preenchedor_matriz": {"gemini": PreenchedorMatrizGemini, "anthropic": PreenchedorMatrizAnthropic},
    "leitor_pdf": {"gemini": LeitorPdfGemini, "anthropic": LeitorPdfAnthropic},
    "texto_aberto": {"core": FonteCore},
    "metadados": {"crossref": MetadadosCrossref, "openalex": MetadadosOpenAlex},
    "texto_aberto_doi": {
        "openalex": TextoAbertoOpenAlex,
        "unpaywall": TextoAbertoUnpaywall,
        "semantic_scholar": TextoAbertoSemanticScholar,
    },
    "embeddings": {"gemini_embeddings": EmbeddingsGemini},
    "armazenamento": {"sqlite": RepositorioSQLite},
    "bruto": {"local": BrutoLocal, "gcs": BrutoGCS},
    "exportador": {"excel": ExportadorExcel},
    "executor": {"cloud_run": ExecutorCloudRun, "processo_local": ExecutorProcessoLocal},
}
