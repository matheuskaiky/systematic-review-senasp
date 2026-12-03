"""Opcao --doi-aberto de `matriz-buscar-documentos`: as rotas abertas pelo DOI (OpenAlex, Unpaywall, Semantic Scholar)
vem da composicao, na ordem configurada, com o e-mail de contato obrigatorio e chaves opcionais; com --simulado, rotas
falsas que nunca acham PDF. Nenhum teste abre conexao."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

import composicao
from adaptadores import REGISTROS, simulados
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores.texto_aberto_openalex import TextoAbertoOpenAlex
from adaptadores.texto_aberto_semantic_scholar import TextoAbertoSemanticScholar
from adaptadores.texto_aberto_unpaywall import TextoAbertoUnpaywall
from config import settings as S

RAIZ = Path(__file__).resolve().parent.parent
UA = "AcademicResearch-AIPublicSecurity/1.0 (contact: {email})"
NOMES = ["openalex", "unpaywall", "semantic_scholar"]


# ---------------------------------------------------------------- configuracao, registro e composicao
def test_configuracao_e_registro():
    assert S.FONTES_TEXTO_ABERTO_DOI == ("openalex", "unpaywall", "semantic_scholar")
    assert S.OPCOES["openalex"] == {"user_agent": UA}
    assert S.OPCOES["unpaywall"] == {"user_agent": UA} and S.OPCOES["semantic_scholar"] == {"user_agent": UA}
    assert S.SEGREDOS["semantic_scholar"] == "SEMANTIC_SCHOLAR_API_KEY" and "unpaywall" not in S.SEGREDOS
    assert REGISTROS["texto_aberto_doi"] == {"openalex": TextoAbertoOpenAlex, "unpaywall": TextoAbertoUnpaywall,
                                             "semantic_scholar": TextoAbertoSemanticScholar}


def test_simulado_usa_rotas_falsas(monkeypatch):
    monkeypatch.delenv("RESEARCHER_EMAIL", raising=False)                 # o simulado nao exige e-mail
    r = composicao.Fabrica(simulado=True).rotas_doi
    assert isinstance(r, tuple) and [x.nome for x in r] == NOMES
    assert all(isinstance(x, simulados.TextoAbertoDoiSimulado) for x in r)
    for rota, nome in zip(r, NOMES):
        local, reg = rota.buscar_por_doi("10.1000/x")
        assert local is None
        assert (reg.provedor, reg.operacao, reg.parametros, reg.http_status, reg.latencia_ms, reg.custo_usd, reg.raw,
                reg.raw_ext, reg.erro) == (nome, "buscar_texto_aberto", {"doi": "10.1000/x"}, 200, 1, 0.0, b"{}",
                                           "json", None)
        assert reg.requisitado_em
    assert "texto_aberto_doi" not in simulados.POR_PORTA


@pytest.mark.parametrize("valor", [None, "", "   "])
def test_sem_email_recusa_antes_de_montar(monkeypatch, valor):
    if valor is None:
        monkeypatch.delenv("RESEARCHER_EMAIL", raising=False)
    else:
        monkeypatch.setenv("RESEARCHER_EMAIL", valor)
    construidas = []
    monkeypatch.setitem(REGISTROS, "texto_aberto_doi", {n: (lambda n: lambda **k: construidas.append(n))(n) for n in NOMES})
    with pytest.raises(SystemExit) as e:
        composicao.Fabrica().rotas_doi
    assert str(e.value) == "Set RESEARCHER_EMAIL in .env to use 'openalex'"
    assert construidas == []


@pytest.mark.parametrize("chave_oa, chave_s2, esp_oa, esp_s2", [
    ("oa-123", "s2-456", "oa-123", "s2-456"), ("  oa-123 ", "\ts2-456 ", "oa-123", "s2-456"),
    ("oa-123", None, "oa-123", None), (None, "s2-456", None, "s2-456"), ("", "s2-456", None, "s2-456"),
    ("oa-123", "   ", "oa-123", None), (None, None, None, None)])
def test_rotas_reais(monkeypatch, chave_oa, chave_s2, esp_oa, esp_s2):
    monkeypatch.setenv("RESEARCHER_EMAIL", " pesquisa@exemplo.org ")
    for env, chave in (("OPENALEX_API_KEY", chave_oa), ("SEMANTIC_SCHOLAR_API_KEY", chave_s2)):
        if chave is None:
            monkeypatch.delenv(env, raising=False)
        else:
            monkeypatch.setenv(env, chave)
    r = composicao.Fabrica().rotas_doi
    assert isinstance(r, tuple) and [type(x) for x in r] == [TextoAbertoOpenAlex, TextoAbertoUnpaywall,
                                                             TextoAbertoSemanticScholar]
    ua = UA.replace("{email}", "pesquisa@exemplo.org")
    assert all(x._user_agent == ua for x in r)
    assert r[0]._chave == esp_oa and r[1]._email == "pesquisa@exemplo.org" and r[2]._chave == esp_s2


def test_ordem_das_rotas_segue_a_configuracao(monkeypatch):
    monkeypatch.setenv("RESEARCHER_EMAIL", "pesquisa@exemplo.org")
    monkeypatch.setattr(S, "FONTES_TEXTO_ABERTO_DOI", ("unpaywall", "openalex"))
    assert [x.nome for x in composicao.Fabrica().rotas_doi] == ["unpaywall", "openalex"]
    assert [x.nome for x in composicao.Fabrica(simulado=True).rotas_doi] == ["unpaywall", "openalex"]


def test_sem_email_a_mensagem_cita_a_primeira_rota_configurada(monkeypatch):
    monkeypatch.delenv("RESEARCHER_EMAIL", raising=False)
    monkeypatch.setattr(S, "FONTES_TEXTO_ABERTO_DOI", ("unpaywall", "openalex"))
    with pytest.raises(SystemExit) as e:
        composicao.Fabrica().rotas_doi
    assert str(e.value) == "Set RESEARCHER_EMAIL in .env to use 'unpaywall'"


def test_rota_desconhecida_na_configuracao(monkeypatch):
    monkeypatch.setenv("RESEARCHER_EMAIL", "pesquisa@exemplo.org")
    monkeypatch.setattr(S, "FONTES_TEXTO_ABERTO_DOI", ("openalex", "scopus"))
    with pytest.raises(SystemExit) as e:
        composicao.Fabrica().rotas_doi
    assert str(e.value) == "Adapter 'scopus' is not registered for port 'texto_aberto_doi'"


def test_chave_do_semantic_scholar_entra_nos_segredos_mascarados(monkeypatch):
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "chave-s2-123")
    assert "chave-s2-123" in composicao.Fabrica().segredos


def test_rotas_sao_montadas_uma_vez_por_fabrica(monkeypatch):
    monkeypatch.setenv("RESEARCHER_EMAIL", "pesquisa@exemplo.org")
    fab = composicao.Fabrica()
    assert fab.rotas_doi is fab.rotas_doi


# ---------------------------------------------------------------- linha de comando
def _real(ambiente_cli, monkeypatch):
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "real.db")   # nunca o banco da pesquisa
    monkeypatch.setitem(S.OPCOES["local"], "raiz", ambiente_cli / "data" / "raw")


def _espiar(monkeypatch, main):
    vistos = []

    def falso(*a, **k):
        vistos.append(k)
        return [{"artigo_id": 1, "situacao": "openalex_pdf"}]
    monkeypatch.setattr(main.matriz_app, "obter_documentos", falso)
    return vistos


def test_opcao_passa_as_rotas_ao_pipeline(ambiente_cli, monkeypatch, capsys):
    import main
    vistos = _espiar(monkeypatch, main)
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-buscar-documentos", "--simulado", "--limite", "2", "--doi-aberto"])
    main.main()
    assert len(vistos) == 1 and [x.nome for x in vistos[0]["rotas_doi"]] == NOMES
    assert all(isinstance(x, simulados.TextoAbertoDoiSimulado) for x in vistos[0]["rotas_doi"])
    assert vistos[0]["texto_aberto"] is None
    assert "\nopenalex_pdf: 1\nTotal: 1 artigos.\n" in "\n" + capsys.readouterr().out


def test_sem_a_opcao_nenhuma_rota_e_nenhum_email(ambiente_cli, monkeypatch):
    import main
    monkeypatch.delenv("RESEARCHER_EMAIL", raising=False)
    _real(ambiente_cli, monkeypatch)
    vistos = _espiar(monkeypatch, main)
    monkeypatch.setattr(composicao.Fabrica, "rotas_doi", property(lambda self: pytest.fail("rotas montadas sem a opção")))
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-buscar-documentos", "--limite", "2"])
    main.main()
    assert vistos[0]["rotas_doi"] == ()


def test_opcao_junto_com_a_core(ambiente_cli, monkeypatch):
    import main
    vistos = _espiar(monkeypatch, main)
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-buscar-documentos", "--simulado", "--ids", "1", "--doi-aberto",
                                      "--core"])
    main.main()
    assert [x.nome for x in vistos[0]["rotas_doi"]] == NOMES and vistos[0]["texto_aberto"] is not None


def test_sem_email_nao_abre_execucao(ambiente_cli, monkeypatch):
    import main
    monkeypatch.delenv("RESEARCHER_EMAIL", raising=False)
    _real(ambiente_cli, monkeypatch)
    vistos = _espiar(monkeypatch, main)
    monkeypatch.setattr(composicao.Fabrica, "repo", property(lambda self: pytest.fail("banco aberto antes das rotas")))
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-buscar-documentos", "--limite", "1", "--doi-aberto"])
    with pytest.raises(SystemExit) as e:
        main.main()
    assert str(e.value) == "Set RESEARCHER_EMAIL in .env to use 'openalex'" and vistos == []
    caminho = ambiente_cli / "data" / "real.db"
    if caminho.exists():
        r = RepositorioSQLite(caminho)
        try:
            assert r.conn.execute("SELECT COUNT(*) FROM execucoes").fetchone()[0] == 0
        finally:
            r.fechar()


def test_exigencia_de_limite_vem_antes_das_rotas(ambiente_cli, monkeypatch):
    import main
    monkeypatch.delenv("RESEARCHER_EMAIL", raising=False)
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-buscar-documentos", "--doi-aberto"])
    with pytest.raises(SystemExit) as e:
        main.main()
    assert str(e.value) == "Informe --limite ou --ids: a busca de documentos acessa a internet."


def test_exigencia_de_precos_vem_antes_das_rotas(ambiente_cli, monkeypatch):
    import main
    monkeypatch.delenv("RESEARCHER_EMAIL", raising=False)
    _real(ambiente_cli, monkeypatch)
    monkeypatch.setattr(main, "_precos_triagem", lambda: None)
    monkeypatch.setattr(composicao.Fabrica, "rotas_doi", property(lambda self: pytest.fail("rotas antes dos preços")))
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-buscar-documentos", "--limite", "1", "--leitura-api",
                                      "--doi-aberto"])
    with pytest.raises(SystemExit) as e:
        main.main()
    assert str(e.value) == ("Preços do modelo não configurados em config/settings.py: o teto de custo não pode ser "
                            "aplicado.")


def _sem_rede(monkeypatch):
    import socket

    def recusar(*a, **k):
        raise AssertionError("conexão de rede num teste")
    monkeypatch.setattr(socket.socket, "connect", recusar)
    monkeypatch.setattr(socket, "create_connection", recusar)


def test_comando_simulado_de_ponta_a_ponta(ambiente_cli, monkeypatch, capsys):
    import main
    from adaptadores.repositorio_sqlite import RepositorioSQLite as R
    caminho = S.DATA_DIR / "simulado.db"
    caminho.parent.mkdir(parents=True, exist_ok=True)
    r = R(caminho)
    r._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Artigo 1", link=None)
    r.conn.commit()
    run = r.iniciar_execucao("triagem-escopo", "h", "{}", None)
    r._inserir("triagem_escopo", run_id=run, fonte="artigo", item_id=1, uf="", status="elegivel", valido=1,
               criado_em="2026-11-01T00:00:00+00:00", tipo_fonte="Artigo científico")
    r.conn.commit()
    r.salvar_metadados_artigo(1, "crossref", "10.1000/x", None, "Artigo 1", 2020, None, "2026-12-02T10:00:00+00:00")
    r.fechar()
    _sem_rede(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-buscar-documentos", "--simulado", "--ids", "1", "--doi-aberto"])
    main.main()
    out = capsys.readouterr().out
    assert "\nsem_link: 1\nTotal: 1 artigos.\n" in "\n" + out
    monkeypatch.setattr(sys, "argv", ["main.py", "matriz-buscar-documentos", "--simulado", "--ids", "1",
                                      "--repetir-falhas"])
    main.main()
    r = R(caminho)
    try:
        provs = [x[0] for x in r.conn.execute("SELECT provedor FROM chamadas ORDER BY chamada_id")]
        amb = [json.loads(x[0])["argumentos"]["doi_aberto"] for x in r.conn.execute(
            "SELECT ambiente_json FROM execucoes WHERE comando LIKE 'matriz-buscar-documentos%' ORDER BY rowid")]
    finally:
        r.fechar()
    assert provs == NOMES
    assert amb == [True, False]


def _ajuda(*args):
    r = subprocess.run([sys.executable, "main.py", *args, "--help"], cwd=RAIZ, capture_output=True, text=True, timeout=120)
    return " ".join(r.stdout.split())


def test_ajuda_da_opcao():
    t = _ajuda("matriz-buscar-documentos")
    assert t.index("--core tenta") < t.index("--doi-aberto tenta") < t.index("--pausa PAUSA pausa")
    assert ("--doi-aberto tenta o PDF aberto pelo DOI (OpenAlex, Unpaywall, Semantic Scholar) antes da CORE quando o "
            "artigo fica sem documento (gratuito, usa RESEARCHER_EMAIL)") in _ajuda("matriz-buscar-documentos")
