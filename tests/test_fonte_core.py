"""Fonte de texto aberto CORE (API v3): busca pelo titulo do artigo e devolve cada obra reduzida a `titulo`, `doi` e
`download_url`, sem escolher nenhuma; a escolha (titulo identico depois de normalizado e `downloadUrl`) e do pipeline.
Nenhum teste abre conexao."""
import json

import pytest

from adaptadores import fonte_core
from adaptadores.fonte_core import FonteCore
from dominio.titulos import consulta_titulo_core, titulo_normalizado

CHAVE = "CHAVE-CORE-FALSA-123456"


# ====================== dominio: titulos ======================

@pytest.mark.parametrize("titulo, esperado", [
    ("Análise de redes criminosas: uma ferramenta", "analise de redes criminosas uma ferramenta"),
    ("  RECONHECIMENTO   Facial  ", "reconhecimento facial"),
    ("Ética, viés & IA (2023)!", "etica vies ia 2023"),
    ("Política—pública – “segura”", "politica publica segura"),
    ("Straße", "strasse"),                                  # casefold
    ("ﬁscal", "fiscal"),                                    # ligadura (NFKD)
    ("", ""), ("   ", ""), (":::", ""), (None, ""), (5, ""),
])
def test_titulo_normalizado(titulo, esperado):
    assert titulo_normalizado(titulo) == esperado


@pytest.mark.parametrize("titulo, esperado", [
    ("Análise de redes criminosas: uma ferramenta", 'title:"Análise de redes criminosas uma ferramenta"'),
    ('Um "título" (com) [sinais] {de} busca^~*?\\/ e:dois', 'title:"Um título com sinais de busca e dois"'),
    ("  espaços   demais  ", 'title:"espaços demais"'),
    ("x" * 400, 'title:"' + "x" * 300 + '"'),               # no maximo 300 caracteres de titulo
    ("x" * 299 + " " + "y" * 10, 'title:"' + "x" * 299 + '"'),   # o corte cai num espaco: strip de novo
    ("", None), ("  :  ", None), (None, None), (5, None),
])
def test_consulta_titulo_core(titulo, esperado):
    assert consulta_titulo_core(titulo) == esperado


# ====================== adaptador ======================

class _Resp:
    def __init__(self, texto):
        self.text, self.content = texto, texto.encode()


def _chamar(monkeypatch, texto=None, erro=None, http_status=200):
    visto = {}

    def falso(metodo, url, **kw):
        visto.update(metodo=metodo, url=url, **kw)
        return {"resp": _Resp(texto) if texto is not None else None, "http_status": http_status, "latencia_ms": 5,
                "tentativas": 1, "erro": erro, "latencia_total_ms": 5, "historico": [], "corpo_erro": None}

    monkeypatch.setattr(fonte_core, "chamar", falso)
    return visto


def _corpo(*obras, total=None):
    return json.dumps({"totalHits": total if total is not None else len(obras), "limit": 5, "offset": 0,
                       "searchId": "s", "results": list(obras)})


def test_pedido_exato(monkeypatch):
    visto = _chamar(monkeypatch, _corpo())
    FonteCore(CHAVE).buscar("Análise: de redes")
    assert visto["metodo"] == "GET" and visto["url"] == "https://api.core.ac.uk/v3/search/works"
    assert visto["params"] == {"q": 'title:"Análise de redes"', "limit": 5}
    assert visto["headers"] == {"Authorization": f"Bearer {CHAVE}"} and visto["timeout"] == 30


def test_obras_lidas(monkeypatch):
    _chamar(monkeypatch, _corpo(
        {"id": 1, "title": "A", "doi": "10.1/x", "downloadUrl": "https://core.ac.uk/download/1.pdf"},
        {"id": 2, "title": "B", "doi": None, "downloadUrl": ""},
        {"id": 3, "title": None, "downloadUrl": "https://core.ac.uk/download/3.pdf"},
        "lixo", {"id": 4, "title": 7, "downloadUrl": 8}))
    obras, reg = FonteCore(CHAVE).buscar("A")
    assert obras == [
        {"titulo": "A", "doi": "10.1/x", "download_url": "https://core.ac.uk/download/1.pdf"},
        {"titulo": "B", "doi": None, "download_url": None},
        {"titulo": None, "doi": None, "download_url": "https://core.ac.uk/download/3.pdf"},
        {"titulo": None, "doi": None, "download_url": None},
    ]
    assert reg.erro is None and reg.operacao == "buscar_titulo" and reg.provedor == "core"
    assert reg.parametros == {"q": 'title:"A"', "limit": 5}
    assert reg.extras["n_resultados"] == 4 and reg.extras["total_reportado"] == 5       # totalHits copiado como veio
    assert (reg.http_status, reg.latencia_ms, reg.tentativas) == (200, 5, 1)
    assert isinstance(reg.requisitado_em, str) and reg.requisitado_em
    assert reg.extras["latencia_total_ms"] == 5 and reg.extras["historico"] == []


def test_titulo_que_vira_consulta_vazia_nao_chama(monkeypatch):
    visto = _chamar(monkeypatch, _corpo())
    obras, reg = FonteCore(CHAVE).buscar(" :: ")
    assert obras == [] and reg is None and visto == {}


@pytest.mark.parametrize("texto, erro", [
    ("nao e json", "resposta_inesperada: corpo_invalido"),
    ("[]", "resposta_inesperada: corpo_invalido"),
    (json.dumps({"results": "x"}), "resposta_inesperada: corpo_invalido"),
    (json.dumps({"totalHits": 0}), "resposta_inesperada: corpo_invalido"),
])
def test_corpo_invalido(monkeypatch, texto, erro):
    _chamar(monkeypatch, texto)
    obras, reg = FonteCore(CHAVE).buscar("A")
    assert obras == [] and reg.erro == erro


def test_erro_http_e_cota(monkeypatch):
    _chamar(monkeypatch, json.dumps({"message": "x"}), erro="HTTP 429", http_status=429)
    obras, reg = FonteCore(CHAVE).buscar("A")
    assert obras == [] and reg.erro == "HTTP 429" and reg.extras.get("cota_esgotada") is True


def test_chave_ecoada_e_mascarada(monkeypatch):
    _chamar(monkeypatch, json.dumps({"results": [{"title": f"t {CHAVE}", "doi": CHAVE,
                                                  "downloadUrl": f"https://x/{CHAVE}.pdf"}], "eco": CHAVE}))
    obras, reg = FonteCore(CHAVE).buscar("A")
    assert CHAVE.encode() not in reg.raw
    assert obras == [{"titulo": "t ***", "doi": "***", "download_url": "https://x/***.pdf"}]


@pytest.mark.parametrize("total", [True, 1.5, "5", None, "ausente"])
def test_total_reportado_so_inteiro(monkeypatch, total):
    d = {"results": []}
    if total != "ausente":
        d["totalHits"] = total
    _chamar(monkeypatch, json.dumps(d))
    _, reg = FonteCore(CHAVE).buscar("A")
    assert "total_reportado" not in reg.extras and reg.extras["n_resultados"] == 0


def test_campos_ausentes_viram_nulo(monkeypatch):
    _chamar(monkeypatch, _corpo({"doi": "10.1/x"}, {"title": "T"}))
    obras, _ = FonteCore(CHAVE).buscar("A")
    assert obras == [{"titulo": None, "doi": "10.1/x", "download_url": None}, {"titulo": "T", "doi": None, "download_url": None}]


def test_textos_vazios_viram_nulo_e_espacos_ficam(monkeypatch):
    _chamar(monkeypatch, _corpo({"title": "", "doi": "", "downloadUrl": "  "}, {"title": "  ", "doi": " ", "downloadUrl": ""}))
    obras, _ = FonteCore(CHAVE).buscar("A")
    assert obras == [{"titulo": None, "doi": None, "download_url": "  "}, {"titulo": "  ", "doi": " ", "download_url": None}]


def test_todo_da_documentacao_esta_no_adaptador():
    import pathlib
    fonte = pathlib.Path(fonte_core.__file__).read_text(encoding="utf-8")
    assert "# TODO(verificar): significado dos campos e janela do limite na documentação oficial da CORE v3" in fonte


# ====================== porta, configuracao e composicao ======================

def test_configuracao_e_registro():
    from adaptadores import REGISTROS, simulados
    from config import settings as S
    assert S.PROVEDORES["texto_aberto"] == "core" and S.SEGREDOS["core"] == "CORE_API_KEY"
    assert S.OPCOES["core"] == {"base_url": "https://api.core.ac.uk/v3", "limite": 5, "timeout": 30}
    assert REGISTROS["texto_aberto"] == {"core": FonteCore}
    obras, reg = simulados.POR_PORTA["texto_aberto"]().buscar("Qualquer titulo")
    assert obras == [] and reg.provedor == "simulado" and reg.erro is None
    assert reg.operacao == "buscar_titulo" and reg.parametros == {"titulo": "Qualquer titulo"} and reg.requisitado_em


def test_simulado_nao_faz_entrada_nem_saida(monkeypatch):
    import requests
    from adaptadores import simulados
    from infra import http
    monkeypatch.setattr(requests, "request", lambda *a, **k: (_ for _ in ()).throw(AssertionError("rede")))
    monkeypatch.setattr(http, "chamar", lambda *a, **k: (_ for _ in ()).throw(AssertionError("rede")))
    assert simulados.POR_PORTA["texto_aberto"]().buscar("T")[0] == []


def test_porta_declarada():
    import inspect
    import typing
    from dominio.modelos import RegistroChamada
    from dominio.portas import FonteTextoAberto
    dicas = typing.get_type_hints(FonteTextoAberto)
    assert dicas["nome"] is str
    assinatura = typing.get_type_hints(FonteTextoAberto.buscar)
    assert list(inspect.signature(FonteTextoAberto.buscar).parameters) == ["self", "titulo"]
    assert assinatura["titulo"] is str
    assert assinatura["return"] == tuple[list[dict], typing.Optional[RegistroChamada]]


def test_fabrica_monta_a_fonte_core(monkeypatch):
    from composicao import Fabrica
    monkeypatch.setenv("CORE_API_KEY", CHAVE)
    fab = Fabrica()
    f = fab.texto_aberto
    assert isinstance(f, FonteCore) and f.nome == "core" and fab.texto_aberto is f          # uma instancia por fabrica


def test_fabrica_exige_a_chave(monkeypatch):
    from composicao import Fabrica
    monkeypatch.delenv("CORE_API_KEY", raising=False)
    with pytest.raises(SystemExit) as e:
        Fabrica().texto_aberto
    assert str(e.value) == "Set CORE_API_KEY in .env to use 'core'"


def test_simulado_nao_pede_chave(monkeypatch):
    from composicao import Fabrica
    monkeypatch.delenv("CORE_API_KEY", raising=False)
    assert Fabrica(simulado=True).texto_aberto.nome == "simulado"


def test_opcoes_do_adaptador(monkeypatch):
    visto = _chamar(monkeypatch, _corpo())
    FonteCore(CHAVE, base_url="https://outra/v3", limite=2, timeout=9).buscar("A")
    assert visto["url"] == "https://outra/v3/search/works" and visto["params"]["limit"] == 2 and visto["timeout"] == 9
