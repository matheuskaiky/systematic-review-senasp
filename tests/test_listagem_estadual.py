"""Prévia sem custo de `baixar` e `classificar`: o cálculo do `--listar` vira duas funções que devolvem dados
(`main.listagem_download` e `main.listagem_classificacao`); a CLI imprime a partir delas com a saída de antes, byte a
byte; `main.listagem_estadual` confere uma lista de argumentos no formato do pedido pago e devolve a listagem sem gravar
nada nem abrir a rede; o painel a recebe em `Contexto.listar_pedido`, como recebe `estimar_pedido`.
Tudo offline: adaptadores simulados e bancos temporários."""
import dataclasses
import inspect

import pytest

import config.settings as S
import main
from adaptadores import simulados
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores.simulados import BuscaSimulada, _reg
from config import consultas as C
from dominio import parametros_coleta as PC
from dominio.execucao_paga import M_ARGUMENTOS_RECUSADOS
from dominio.modelos import RespostaBusca, ResultadoWeb
from test_entrada_multi_run import (BuscaOutra, FetcherComFalhas, FetcherProibido, _c, _impressao, _rodar,  # noqa: F401
                                    _runs)

RUN_AUSENTE = "20990101_000000_abcdef"


class BuscaComum(BuscaSimulada):
    """Uma página comum a todas as UFs (exemplo.gov.br/comum) e uma página própria de cada UF."""
    def buscar(self, consulta, filtros):
        uf = consulta.uf
        res = [ResultadoWeb("https://exemplo.gov.br/comum", "Reconhecimento facial comum",
                            "câmeras com reconhecimento facial", None, 1),
               ResultadoWeb(f"https://{uf.lower()}.exemplo.gov.br/so", f"Reconhecimento facial {uf} só",
                            "câmeras com reconhecimento facial", None, 2)]
        return RespostaBusca(res, _reg(self.nome, "buscar", raw=b'{"simulado": true}'))


def _construir(pasta, passos):
    """Monta um banco simulado pela CLI em `pasta`, com o mesmo isolamento de `ambiente_cli` (dados, logs e saídas em
    `pasta`, sem pausas, sem chaves, logger raiz restaurado no fim). Devolve o que `passos` devolver."""
    import logging
    from conftest import CHAVES
    raiz = logging.getLogger()
    salvos, nivel = list(raiz.handlers), raiz.level
    try:
        with pytest.MonkeyPatch.context() as mp:
            for chave in CHAVES:
                mp.delenv(chave, raising=False)
            mp.setattr(S, "DATA_DIR", pasta / "data")
            mp.setattr(S, "LOG_DIR", pasta / "logs")
            mp.setattr(S, "OUT_DIR", pasta / "outputs")
            mp.setitem(S.OPCOES["excel"], "pasta", pasta / "outputs")
            mp.setattr(S, "PAUSAS", {k: 0 for k in S.PAUSAS})
            mp.setattr(main, "_commit_git", lambda: "teste00")
            return passos(mp)
    finally:
        for h in list(raiz.handlers):
            raiz.removeHandler(h)
            h.close()
        for h in salvos:
            raiz.addHandler(h)
        raiz.setLevel(nivel)


@pytest.fixture(scope="module")
def _modelo_cena(tmp_path_factory):
    """Duas buscas (A: /pi/1, /pi/2, /pi/3; B: /pi/3 e /outro/pi/1), um download de A em que /pi/2 falha com HTTP 404 e
    uma classificação simulada de um item. Montado uma vez por módulo; cada teste recebe uma cópia."""
    pasta = tmp_path_factory.mktemp("listagem_cena")

    def passos(mp):
        _rodar(mp, "busca-web", "--simulado", "--ufs", "PI", "--limite", "3")
        mp.setitem(simulados.POR_PORTA, "busca_web", BuscaOutra)
        _rodar(mp, "busca-web", "--simulado", "--ufs", "PI", "--limite", "3")
        a, b = _runs(pasta, "busca-web")
        mp.setitem(simulados.POR_PORTA, "fetcher", lambda: FetcherComFalhas({"/pi/2": ("HTTP 404", 404)}))
        _rodar(mp, "baixar", "--simulado", "--ufs", "PI", "--de", a)
        d = _runs(pasta, "baixar")[0]
        mp.setitem(simulados.POR_PORTA, "fetcher", FetcherProibido)
        _rodar(mp, "classificar", "--simulado", "--ufs", "PI", "--de", d, "--limite", "1")
        return {"a": a, "b": b, "d": d}
    return pasta, _construir(pasta, passos)


@pytest.fixture(scope="module")
def _modelo_duas_ufs(tmp_path_factory):
    """Uma busca em PI e CE em que a página exemplo.gov.br/comum aparece nas duas UFs."""
    pasta = tmp_path_factory.mktemp("listagem_duas_ufs")

    def passos(mp):
        mp.setitem(simulados.POR_PORTA, "busca_web", BuscaComum)
        _rodar(mp, "busca-web", "--simulado", "--ufs", "PI", "CE", "--tecnologias", "reconhecimento_facial")
        c, = _runs(pasta, "busca-web")
        return {"c": c}
    return pasta, _construir(pasta, passos)


def _copiar(modelo, ambiente_cli, monkeypatch):
    """Copia o banco montado para a pasta do teste e proíbe baixar e classificar de verdade."""
    import shutil
    import sqlite3
    pasta, runs = modelo
    for banco in (pasta / "data").rglob("*.db"):                  # o -wal de um banco ainda aberto some no meio da cópia:
        con = sqlite3.connect(banco)                               # passa tudo para o .db e copia sem os arquivos auxiliares
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
    shutil.copytree(pasta / "data", ambiente_cli / "data", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("*.db-wal", "*.db-shm"))
    monkeypatch.setitem(simulados.POR_PORTA, "fetcher", FetcherProibido)
    monkeypatch.setitem(simulados.POR_PORTA, "classificador", FetcherProibido)
    return {**runs, "pasta": ambiente_cli}


@pytest.fixture
def cena(_modelo_cena, ambiente_cli, monkeypatch):
    return _copiar(_modelo_cena, ambiente_cli, monkeypatch)


@pytest.fixture
def cena_duas_ufs(_modelo_duas_ufs, ambiente_cli, monkeypatch):
    return _copiar(_modelo_duas_ufs, ambiente_cli, monkeypatch)


def _repo(pasta):
    return RepositorioSQLite(pasta / "data" / "simulado.db")


def _politica_com_descartes(monkeypatch):
    """Seleção com dois motivos de descarte, decididos fora da ordem alfabética: /pi/3 (a mais frequente) cai no
    pré-filtro primeiro e /outro/pi/1 cai no limite por UF depois."""
    monkeypatch.setattr(C, "POLITICA_DOWNLOAD", dataclasses.replace(
        C.POLITICA_DOWNLOAD, palavras_chave=("pi 1", "pi 2", "outro"), max_urls_por_uf=2))


def _saida(capsys, monkeypatch, cena, *argv):
    capsys.readouterr()
    _rodar(monkeypatch, *argv)
    texto = capsys.readouterr().out
    for chave, marca in (("a", "<A>"), ("b", "<B>"), ("d", "<D>"), ("c", "<C>")):
        if chave in cena:
            texto = texto.replace(cena[chave], marca)
    return texto


# ================================================================ A. saída da CLI igual à de antes (textos capturados)

CAB_BX = "url_id  UF  domínio  motivo  tentativa anterior (resultado:motivo)\n"
CAB_CL = "url_id  UF  domínio  motivo (texto enviado)\n"
FIM_BX = "; uma página serve a todas as UFs em que aparece; por --limite: "
L1 = "     1  PI  exemplo.gov.br  selecionada  ok:ok\n"
L2 = "     2  PI  exemplo.gov.br  selecionada  falha_download:http_404\n"
L3 = "     3  PI  exemplo.gov.br  selecionada  ok:ok\n"
L4 = "     4  PI  exemplo.gov.br  selecionada  nunca_tentada\n"

SAIDAS_BAIXAR = [
    ((), "Execuções de entrada (--de): <A>, <B> | filtros de resgate: nenhum\n"
         "Candidatos depois dos filtros: 4 | descartados na seleção: 0\n"
         f"Seriam baixadas: 4 páginas (4 pares URL/UF{FIM_BX}sem limite). Nada foi baixado nem gravado.\n"
         + CAB_BX + L1 + L2 + L3 + L4),
    (("--limite", "1"), "Execuções de entrada (--de): <A>, <B> | filtros de resgate: nenhum\n"
                        "Candidatos depois dos filtros: 4 | descartados na seleção: 0\n"
                        f"Seriam baixadas: 1 páginas (1 pares URL/UF{FIM_BX}1). Nada foi baixado nem gravado.\n"
                        + CAB_BX + L1),
    (("--so-sem-pagina",), "Execuções de entrada (--de): <A>, <B> | filtros de resgate: --so-sem-pagina\n"
                           "Candidatos depois dos filtros: 2 | descartados na seleção: 0\n"
                           f"Seriam baixadas: 2 páginas (2 pares URL/UF{FIM_BX}sem limite). Nada foi baixado nem gravado.\n"
                           + CAB_BX + L2 + L4),
    (("--so-falha", "http_404"), "Execuções de entrada (--de): <A>, <B> | filtros de resgate: --so-falha http_404\n"
                                 "Candidatos depois dos filtros: 1 | descartados na seleção: 0\n"
                                 f"Seriam baixadas: 1 páginas (1 pares URL/UF{FIM_BX}sem limite). "
                                 "Nada foi baixado nem gravado.\n" + CAB_BX + L2),
    (("--urls", "4"), "Execuções de entrada (--de): <A>, <B> | filtros de resgate: --urls 4\n"
                      "Candidatos depois dos filtros: 1 | descartados na seleção: 0\n"
                      f"Seriam baixadas: 1 páginas (1 pares URL/UF{FIM_BX}sem limite). Nada foi baixado nem gravado.\n"
                      + CAB_BX + L4),
    (("--auditoria", "2"), "Execuções de entrada (--de): <A>, <B> | filtros de resgate: nenhum\n"
                           "Candidatos depois dos filtros: 4 | descartados na seleção: 0\n"
                           f"Seriam baixadas: 4 páginas (4 pares URL/UF{FIM_BX}sem limite). Nada foi baixado nem gravado.\n"
                           "A amostra de --auditoria depende do run_id da execução e não é mostrada aqui.\n"
                           + CAB_BX + L1 + L2 + L3 + L4),
]


@pytest.mark.parametrize("extra, esperado", SAIDAS_BAIXAR, ids=lambda v: " ".join(v) if isinstance(v, tuple) else "")
def test_baixar_listar_imprime_o_mesmo_texto(cena, monkeypatch, capsys, extra, esperado):
    antes = _impressao(cena["pasta"])
    saida = _saida(capsys, monkeypatch, cena, "baixar", "--simulado", "--ufs", "PI", "--de", cena["a"], cena["b"],
                   "--listar", *extra)
    assert saida == esperado
    assert _impressao(cena["pasta"]) == antes


def test_baixar_listar_com_descartes_imprime_o_mesmo_texto(cena, monkeypatch, capsys):
    _politica_com_descartes(monkeypatch)
    saida = _saida(capsys, monkeypatch, cena, "baixar", "--simulado", "--ufs", "PI", "--de", cena["a"], cena["b"],
                   "--listar")
    assert saida == ("Execuções de entrada (--de): <A>, <B> | filtros de resgate: nenhum\n"
                     "Candidatos depois dos filtros: 4 | descartados na seleção: limite_por_uf 1, prefiltro_palavras 1\n"
                     f"Seriam baixadas: 2 páginas (2 pares URL/UF{FIM_BX}sem limite). Nada foi baixado nem gravado.\n"
                     + CAB_BX + L1 + L2)


@pytest.mark.parametrize("extra, esperado", [
    ((), "Seriam baixadas: 3 páginas (4 pares URL/UF" + FIM_BX + "sem limite). Nada foi baixado nem gravado.\n"
         + CAB_BX + "     1  CE  exemplo.gov.br  selecionada  nunca_tentada\n"
                    "     1  PI  exemplo.gov.br  selecionada  nunca_tentada\n"
                    "     2  CE  ce.exemplo.gov.br  selecionada  nunca_tentada\n"
                    "     3  PI  pi.exemplo.gov.br  selecionada  nunca_tentada\n"),
    (("--limite", "1"), "Seriam baixadas: 1 páginas (2 pares URL/UF" + FIM_BX + "1). Nada foi baixado nem gravado.\n"
                        + CAB_BX + "     1  CE  exemplo.gov.br  selecionada  nunca_tentada\n"
                                   "     1  PI  exemplo.gov.br  selecionada  nunca_tentada\n"),
], ids=["sem_limite", "limite_1"])
def test_baixar_listar_pagina_em_duas_ufs_imprime_o_mesmo_texto(cena_duas_ufs, monkeypatch, capsys, extra, esperado):
    saida = _saida(capsys, monkeypatch, cena_duas_ufs, "baixar", "--simulado", "--ufs", "PI", "CE", "--de",
                   cena_duas_ufs["c"], "--listar", *extra)
    assert saida == ("Execuções de entrada (--de): <C> | filtros de resgate: nenhum\n"
                     "Candidatos depois dos filtros: 4 | descartados na seleção: 0\n" + esperado)


SAIDAS_CLASSIFICAR = [
    ((), "Execuções de entrada (--de): <D> | filtros: nenhum | prompt {v}\n"
         "Seriam classificados: 3 itens (por --limite: sem limite). Nenhuma chamada foi feita e nada foi gravado.\n"
         + CAB_CL + "     1  PI  exemplo.gov.br  pagina\n     2  PI  exemplo.gov.br  snippet\n"
                    "     3  PI  exemplo.gov.br  pagina\n"),
    (("--limite", "1"), "Execuções de entrada (--de): <D> | filtros: nenhum | prompt {v}\n"
                        "Seriam classificados: 1 itens (por --limite: 1). Nenhuma chamada foi feita e nada foi gravado.\n"
                        + CAB_CL + "     1  PI  exemplo.gov.br  pagina\n"),
    (("--so-nao-classificadas",), "Execuções de entrada (--de): <D> | filtros: --so-nao-classificadas | prompt {v}\n"
                                  "Seriam classificados: 2 itens (por --limite: sem limite). "
                                  "Nenhuma chamada foi feita e nada foi gravado.\n"
                                  + CAB_CL + "     2  PI  exemplo.gov.br  snippet\n     3  PI  exemplo.gov.br  pagina\n"),
    (("--urls", "2"), "Execuções de entrada (--de): <D> | filtros: --urls 2 | prompt {v}\n"
                      "Seriam classificados: 1 itens (por --limite: sem limite). Nenhuma chamada foi feita e nada foi gravado.\n"
                      + CAB_CL + "     2  PI  exemplo.gov.br  snippet\n"),
]


@pytest.mark.parametrize("extra, esperado", SAIDAS_CLASSIFICAR, ids=lambda v: " ".join(v) if isinstance(v, tuple) else "")
def test_classificar_listar_imprime_o_mesmo_texto(cena, monkeypatch, capsys, extra, esperado):
    antes = _impressao(cena["pasta"])
    saida = _saida(capsys, monkeypatch, cena, "classificar", "--simulado", "--ufs", "PI", "--de", cena["d"], "--listar",
                   *extra)
    assert saida == esperado.format(v=main.P.PROMPT_VERSAO)
    assert _impressao(cena["pasta"]) == antes


def test_classificar_listar_sem_snippet_imprime_o_mesmo_texto(cena, monkeypatch, capsys):
    monkeypatch.setitem(S.CLASSIFICACAO, "usar_snippet_se_falhar", False)
    saida = _saida(capsys, monkeypatch, cena, "classificar", "--simulado", "--ufs", "PI", "--de", cena["d"], "--listar")
    assert saida == (f"Execuções de entrada (--de): <D> | filtros: nenhum | prompt {main.P.PROMPT_VERSAO}\n"
                     "Seriam classificados: 2 itens (por --limite: sem limite). Nenhuma chamada foi feita e nada foi gravado.\n"
                     + CAB_CL + "     1  PI  exemplo.gov.br  pagina\n     2  PI  exemplo.gov.br  sem_texto (seria ignorado)\n"
                                "     3  PI  exemplo.gov.br  pagina\n")


def test_classificar_listar_url_desconhecida_tem_a_mesma_mensagem(cena, monkeypatch):
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "classificar", "--simulado", "--ufs", "PI", "--de", cena["d"], "--listar", "--urls", "99999")
    assert str(e.value) == ("Nenhum dos url_id de --urls (99999) é item a classificar das execuções indicadas em --de "
                            "(e das UFs pedidas).")


# ================================================================ B. listagem_download e listagem_classificacao

def _bx(url_id, tentativa, uf="PI", dominio="exemplo.gov.br"):
    return {"url_id": url_id, "uf": uf, "dominio": dominio, "tentativa_anterior": tentativa}


def _cl(url_id, texto):
    return {"url_id": url_id, "uf": "PI", "dominio": "exemplo.gov.br", "texto": texto}


@pytest.mark.parametrize("args, esperado", [
    ((None, False), {"candidatos": 4, "descartes": {}, "paginas": 4,
                     "itens": [_bx(1, "ok:ok"), _bx(2, "falha_download:http_404"), _bx(3, "ok:ok"),
                               _bx(4, "nunca_tentada")]}),
    ((1, False), {"candidatos": 4, "descartes": {}, "paginas": 1, "itens": [_bx(1, "ok:ok")]}),
    ((None, True), {"candidatos": 2, "descartes": {}, "paginas": 2,
                    "itens": [_bx(2, "falha_download:http_404"), _bx(4, "nunca_tentada")]}),
    ((None, False, "http_404"), {"candidatos": 1, "descartes": {}, "paginas": 1,
                                 "itens": [_bx(2, "falha_download:http_404")]}),
    ((None, False, None, [4]), {"candidatos": 1, "descartes": {}, "paginas": 1, "itens": [_bx(4, "nunca_tentada")]}),
], ids=["sem_filtro", "limite_1", "so_sem_pagina", "so_falha", "urls"])
def test_listagem_download_devolve_os_dados(cena, args, esperado):
    r = main.listagem_download(_repo(cena["pasta"]), [cena["a"], cena["b"]], ["PI"], *args)
    assert r == esperado
    assert list(r) == ["candidatos", "descartes", "paginas", "itens"]
    assert all(list(i) == ["url_id", "uf", "dominio", "tentativa_anterior"] for i in r["itens"])


def test_listagem_download_descartes_em_ordem_de_motivo(cena, monkeypatch):
    _politica_com_descartes(monkeypatch)
    r = main.listagem_download(_repo(cena["pasta"]), [cena["a"], cena["b"]], ["PI"], None, False)
    assert list(r["descartes"].items()) == [("limite_por_uf", 1), ("prefiltro_palavras", 1)]
    assert r["candidatos"] == 4 and r["paginas"] == 2
    assert r["itens"] == [_bx(1, "ok:ok"), _bx(2, "falha_download:http_404")]


@pytest.mark.parametrize("limite, paginas, itens", [
    (None, 3, [_bx(1, "nunca_tentada", "CE"), _bx(1, "nunca_tentada", "PI"),
               _bx(2, "nunca_tentada", "CE", "ce.exemplo.gov.br"), _bx(3, "nunca_tentada", "PI", "pi.exemplo.gov.br")]),
    (1, 1, [_bx(1, "nunca_tentada", "CE"), _bx(1, "nunca_tentada", "PI")]),     # o limite conta páginas, não pares
], ids=["sem_limite", "limite_1"])
def test_listagem_download_conta_paginas_distintas(cena_duas_ufs, limite, paginas, itens):
    r = main.listagem_download(_repo(cena_duas_ufs["pasta"]), [cena_duas_ufs["c"]], ["PI", "CE"], limite, False)
    assert r == {"candidatos": 4, "descartes": {}, "paginas": paginas, "itens": itens}


def test_listagem_download_nao_grava(cena):
    antes = _impressao(cena["pasta"])
    main.listagem_download(_repo(cena["pasta"]), [cena["a"], cena["b"]], ["PI"], None, False)
    assert _impressao(cena["pasta"]) == antes


@pytest.mark.parametrize("limite, so_nao, snippet, esperado", [
    (None, False, True, {"usaveis": 3, "itens": [_cl(1, "pagina"), _cl(2, "snippet"), _cl(3, "pagina")]}),
    (1, False, True, {"usaveis": 1, "itens": [_cl(1, "pagina")]}),
    (None, True, True, {"usaveis": 2, "itens": [_cl(2, "snippet"), _cl(3, "pagina")]}),
    (None, False, False, {"usaveis": 2, "itens": [_cl(1, "pagina"), _cl(2, "sem_texto"), _cl(3, "pagina")]}),
    (1, False, False, {"usaveis": 1, "itens": [_cl(1, "pagina"), _cl(2, "sem_texto")]}),   # sem_texto não conta no limite
], ids=["sem_filtro", "limite_1", "so_nao_classificadas", "sem_snippet", "sem_snippet_limite_1"])
def test_listagem_classificacao_devolve_os_dados(cena, limite, so_nao, snippet, esperado):
    params = dataclasses.replace(main._params_classificacao(), usar_snippet_se_falhar=snippet)
    antes = _impressao(cena["pasta"])
    r = main.listagem_classificacao(_repo(cena["pasta"]), [cena["d"]], ["PI"], limite, so_nao, None, params,
                                    "simulado" if so_nao else None)
    assert r == esperado
    assert list(r) == ["usaveis", "itens"]
    assert all(list(i) == ["url_id", "uf", "dominio", "texto"] for i in r["itens"])
    assert _impressao(cena["pasta"]) == antes


def test_listagem_classificacao_com_urls(cena):
    r = main.listagem_classificacao(_repo(cena["pasta"]), [cena["d"]], ["PI"], None, False, [2],
                                    main._params_classificacao(), None)
    assert r == {"usaveis": 1, "itens": [_cl(2, "snippet")]}


def _espiao(monkeypatch, nome, devolve):
    """Troca `main.<nome>` por uma função que guarda os argumentos (pela assinatura da original) e devolve `devolve`."""
    original = getattr(main, nome)
    chamadas = []

    def falso(*a, **k):
        chamadas.append(inspect.signature(original).bind(*a, **k).arguments)
        return devolve
    monkeypatch.setattr(main, nome, falso)
    return chamadas


def test_cli_baixar_imprime_a_partir_de_listagem_download(cena, monkeypatch, capsys):
    sentinela = {"candidatos": 7, "descartes": {"motivo_a": 2, "motivo_b": 1}, "paginas": 5,
                 "itens": [_bx(99, "nunca_tentada", "ZZ", "sentinela.example"),
                           _bx(98, "falha_download:http_403", "YY", "outro.example")]}
    chamadas = _espiao(monkeypatch, "listagem_download", sentinela)
    saida = _saida(capsys, monkeypatch, cena, "baixar", "--simulado", "--ufs", "PI", "--de", cena["a"], cena["b"],
                   "--listar", "--so-falha", "http_404", "--limite", "3")
    assert saida == ("Execuções de entrada (--de): <A>, <B> | filtros de resgate: --so-falha http_404\n"
                     "Candidatos depois dos filtros: 7 | descartados na seleção: motivo_a 2, motivo_b 1\n"
                     f"Seriam baixadas: 5 páginas (2 pares URL/UF{FIM_BX}3). Nada foi baixado nem gravado.\n"
                     + CAB_BX + "    99  ZZ  sentinela.example  selecionada  nunca_tentada\n"
                                "    98  YY  outro.example  selecionada  falha_download:http_403\n")
    assert len(chamadas) == 1
    arg = chamadas[0]
    assert arg["de"] == [cena["a"], cena["b"]] and set(arg["ufs"]) == {"PI"} and arg["limite"] == 3
    assert arg["so_sem_pagina"] is False and arg.get("so_falha") == "http_404" and arg.get("urls") is None


@pytest.mark.parametrize("so_nao", [False, True])
def test_cli_classificar_imprime_a_partir_de_listagem_classificacao(cena, monkeypatch, capsys, so_nao):
    sentinela = {"usaveis": 4, "itens": [_cl(99, "sem_texto") | {"uf": "ZZ", "dominio": "sentinela.example"},
                                         _cl(98, "snippet") | {"uf": "YY", "dominio": "outro.example"},
                                         _cl(97, "pagina")]}
    chamadas = _espiao(monkeypatch, "listagem_classificacao", sentinela)
    extra = ("--so-nao-classificadas",) if so_nao else ()
    saida = _saida(capsys, monkeypatch, cena, "classificar", "--simulado", "--ufs", "PI", "--de", cena["d"], "--listar",
                   "--urls", "2", *extra)
    filtros = "--so-nao-classificadas, --urls 2" if so_nao else "--urls 2"
    assert saida == (f"Execuções de entrada (--de): <D> | filtros: {filtros} | prompt {main.P.PROMPT_VERSAO}\n"
                     "Seriam classificados: 4 itens (por --limite: sem limite). Nenhuma chamada foi feita e nada foi gravado.\n"
                     + CAB_CL + "    99  ZZ  sentinela.example  sem_texto (seria ignorado)\n"
                                "    98  YY  outro.example  snippet\n"
                                "    97  PI  exemplo.gov.br  pagina\n")
    assert len(chamadas) == 1
    arg = chamadas[0]
    assert arg["de"] == [cena["d"]] and set(arg["ufs"]) == {"PI"} and arg["limite"] is None
    assert arg["so_nao_classificadas"] is so_nao and arg["urls"] == [2]
    assert arg["params"] == main._params_classificacao()
    assert arg["classificador_nome"] == ("simulado" if so_nao else None)


@pytest.mark.parametrize("extra", [(), ("--limite", "1"), ("--so-sem-pagina",), ("--so-falha", "http_404"), ("--urls", "4")],
                         ids=lambda v: " ".join(v) or "sem_filtro")
def test_numeros_da_cli_baixar_sao_os_da_listagem(cena, monkeypatch, capsys, extra):
    saida = _saida(capsys, monkeypatch, cena, "baixar", "--simulado", "--ufs", "PI", "--de", cena["a"], cena["b"],
                   "--listar", *extra)
    limite = int(extra[1]) if extra[:1] == ("--limite",) else None
    filtros = {"so_sem_pagina": "--so-sem-pagina" in extra,
               "so_falha": "http_404" if "--so-falha" in extra else None,
               "urls": [4] if "--urls" in extra else None}
    r = main.listagem_download(_repo(cena["pasta"]), [cena["a"], cena["b"]], ["PI"], limite, **filtros)
    assert f"Candidatos depois dos filtros: {r['candidatos']} |" in saida
    assert f"Seriam baixadas: {r['paginas']} páginas ({len(r['itens'])} pares URL/UF;" in saida
    assert saida.count("  selecionada  ") == len(r["itens"])


@pytest.mark.parametrize("extra", [(), ("--limite", "1"), ("--so-nao-classificadas",)], ids=lambda v: " ".join(v) or "sem_filtro")
def test_numeros_da_cli_classificar_sao_os_da_listagem(cena, monkeypatch, capsys, extra):
    saida = _saida(capsys, monkeypatch, cena, "classificar", "--simulado", "--ufs", "PI", "--de", cena["d"], "--listar",
                   *extra)
    so_nao = "--so-nao-classificadas" in extra
    r = main.listagem_classificacao(_repo(cena["pasta"]), [cena["d"]], ["PI"], 1 if "--limite" in extra else None,
                                    so_nao, None, main._params_classificacao(), "simulado" if so_nao else None)
    assert f"Seriam classificados: {r['usaveis']} itens" in saida
    assert len(saida.splitlines()) == 3 + len(r["itens"])


# ================================================================ C. _nome_do_classificador

PROVEDORES_LLM = ("gemini", "openai_compat", "anthropic")


@pytest.mark.parametrize("provedor", PROVEDORES_LLM)
def test_nome_do_classificador_e_provedor_e_modelo(monkeypatch, provedor):
    monkeypatch.setitem(S.PROVEDORES, "classificador", provedor)
    monkeypatch.setitem(S.OPCOES[provedor], "modelo", "modelo-de-teste-1")
    assert main._nome_do_classificador() == f"{provedor}:modelo-de-teste-1"


@pytest.mark.parametrize("trocar_modelo", [False, True], ids=["modelo_configurado", "modelo_de_teste"])
@pytest.mark.parametrize("provedor", PROVEDORES_LLM)
def test_nome_do_classificador_e_o_nome_do_adaptador(monkeypatch, provedor, trocar_modelo):
    """O adaptador é montado como a fábrica o monta (classe registrada, opções da configuração), com uma chave fictícia:
    nenhum construtor abre a rede."""
    from composicao import REGISTROS
    monkeypatch.setitem(S.PROVEDORES, "classificador", provedor)
    if trocar_modelo:
        monkeypatch.setitem(S.OPCOES[provedor], "modelo", "modelo-de-teste-2")
    adaptador = REGISTROS["classificador"][provedor](**{**S.OPCOES[provedor], "chave": "chave-ficticia"})
    assert main._nome_do_classificador() == adaptador.nome


# ================================================================ D. listagem_estadual

@pytest.fixture
def sem_fabrica(monkeypatch):
    """A listagem não abre a fábrica (nenhuma chave, nenhuma rede)."""
    def proibido(*a, **k):
        raise AssertionError("a listagem não pode abrir a fábrica")
    monkeypatch.setattr(main, "Fabrica", proibido)


def _pedido(cmd, **valores):
    return PC.comando_estadual(cmd, {"banco": "vies", "ufs": ["PI"], **valores}, main.opcoes_estadual_do_pedido())


def _bx_pedido(cena, **k):
    return _pedido("baixar", de=[cena["a"], cena["b"]], limite=k.pop("limite", 10), **k)


def _cl_pedido(cena, **k):
    return _pedido("classificar", de=[cena["d"]], limite=k.pop("limite", 10), **k)


@pytest.mark.parametrize("valores, filtros", [
    ({}, {"so_sem_pagina": False}),
    ({"limite": 1}, {"so_sem_pagina": False}),
    ({"so_sem_pagina": True}, {"so_sem_pagina": True}),
    ({"auditoria": 2}, {"so_sem_pagina": False}),
], ids=["simples", "limite_1", "so_sem_pagina", "auditoria"])
def test_listagem_estadual_baixar(cena, sem_fabrica, valores, filtros):
    argumentos = _bx_pedido(cena, **dict(valores))
    repo = _repo(cena["pasta"])
    antes = _impressao(cena["pasta"])
    r = main.listagem_estadual(argumentos, repo)
    limite = valores.get("limite", 10)
    assert r == {"comando": "baixar", "de": [cena["a"], cena["b"]], "ufs": ["PI"], "limite": limite,
                 **main.listagem_download(repo, [cena["a"], cena["b"]], ["PI"], limite, filtros["so_sem_pagina"])}
    assert list(r)[:4] == ["comando", "de", "ufs", "limite"]
    assert _impressao(cena["pasta"]) == antes


def test_listagem_estadual_baixar_duas_ufs(cena_duas_ufs, sem_fabrica):
    argumentos = PC.comando_estadual("baixar", {"banco": "vies", "de": [cena_duas_ufs["c"]], "ufs": ["PI", "CE"],
                                                "limite": 1}, main.opcoes_estadual_do_pedido())
    r = main.listagem_estadual(argumentos, _repo(cena_duas_ufs["pasta"]))
    assert r["ufs"] == ["PI", "CE"] and r["paginas"] == 1 and len(r["itens"]) == 2


@pytest.mark.parametrize("valores", [{}, {"max_custo": 0.5}, {"limite": 1}, {"so_nao_classificadas": True},
                                     {"so_nao_classificadas": True, "max_custo": 0.5}],
                         ids=["simples", "max_custo", "limite_1", "so_nao", "so_nao_max_custo"])
def test_listagem_estadual_classificar(cena, sem_fabrica, monkeypatch, valores):
    monkeypatch.setitem(S.PROVEDORES, "classificador", "gemini")
    monkeypatch.setitem(S.OPCOES["gemini"], "modelo", "modelo-de-teste-3")
    argumentos = _cl_pedido(cena, **dict(valores))
    repo = _repo(cena["pasta"])
    antes = _impressao(cena["pasta"])
    so_nao = valores.get("so_nao_classificadas", False)
    nome = "gemini:modelo-de-teste-3" if so_nao else None
    limite = valores.get("limite", 10)
    esperado = main.listagem_classificacao(repo, [cena["d"]], ["PI"], limite, so_nao, None, main._params_classificacao(),
                                           nome)
    r = main.listagem_estadual(argumentos, repo)
    assert r == {"comando": "classificar", "de": [cena["d"]], "ufs": ["PI"], "limite": limite, **esperado}
    assert list(r)[:4] == ["comando", "de", "ufs", "limite"]
    assert _impressao(cena["pasta"]) == antes


@pytest.mark.parametrize("so_nao", [False, True])
def test_listagem_estadual_passa_o_nome_do_classificador_so_com_a_bandeira(cena, sem_fabrica, monkeypatch, so_nao):
    monkeypatch.setattr(main, "_nome_do_classificador", lambda: "provedor-x:modelo-y")
    chamadas = _espiao(monkeypatch, "listagem_classificacao", {"usaveis": 0, "itens": []})
    argumentos = _cl_pedido(cena, **({"so_nao_classificadas": True} if so_nao else {}))
    r = main.listagem_estadual(argumentos, _repo(cena["pasta"]))
    assert r == {"comando": "classificar", "de": [cena["d"]], "ufs": ["PI"], "limite": 10, "usaveis": 0, "itens": []}
    assert len(chamadas) == 1
    arg = chamadas[0]
    assert arg["classificador_nome"] == ("provedor-x:modelo-y" if so_nao else None)
    assert arg["so_nao_classificadas"] is so_nao and arg["urls"] is None
    assert arg["params"] == main._params_classificacao()
    assert arg["de"] == [cena["d"]] and set(arg["ufs"]) == {"PI"} and arg["limite"] == 10


def test_listagem_estadual_baixar_chama_listagem_download_sem_resgate(cena, sem_fabrica, monkeypatch):
    chamadas = _espiao(monkeypatch, "listagem_download", {"candidatos": 0, "descartes": {}, "paginas": 0, "itens": []})
    r = main.listagem_estadual(_bx_pedido(cena, so_sem_pagina=True), _repo(cena["pasta"]))
    assert r["paginas"] == 0 and len(chamadas) == 1
    arg = chamadas[0]
    assert arg["so_sem_pagina"] is True and arg.get("so_falha") is None and arg.get("urls") is None


def _recusas(cena):
    a, b, d = cena["a"], cena["b"], cena["d"]
    bx, cl = _bx_pedido(cena), _cl_pedido(cena, max_custo=0.5)
    return [
        ("lista_vazia", []),
        ("tupla", tuple(bx)),
        ("texto", " ".join(bx)),
        ("none", None),
        ("item_nao_texto", [*bx[:-1], 10]),
        ("pipeline_uf", _pedido("pipeline-uf", limite=1, max_custo=0.5)),
        ("busca_web", _pedido("busca-web", limite=1)),
        ("triar_escopo", ["triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "1"]),
        ("primeiro_vazio", ["", *bx[1:]]),
        ("baixar_simulado", [*bx, "--simulado"]),
        ("classificar_simulado", [*cl, "--simulado"]),
        ("baixar_retomar", [*bx, "--retomar", a]),
        ("classificar_retomar", [*cl, "--retomar", d]),
        ("baixar_listar", [*bx, "--listar"]),
        ("classificar_listar", [*cl, "--listar"]),
        ("ordem_nao_canonica", ["baixar", "--banco", "vies", "--ufs", "PI", "--de", a, b, "--limite", "10"]),
        ("max_custo_nao_canonico", [*cl[:-1], "1"]),
        ("max_custo_inteiro", [*_cl_pedido(cena)[:], "--max-custo", "1"]),
        ("baixar_urls", [*bx, "--urls", "4"]),
        ("classificar_urls", [*cl, "--urls", "2"]),
        ("so_falha_valida", [*bx, "--so-falha", "http_404"]),
        ("so_falha_invalida", [*bx, "--so-falha", "x"]),
        ("banco_real", ["baixar", "--banco", "real", *bx[3:]]),
        ("sem_banco", ["baixar", *bx[3:]]),
        ("sem_limite", bx[:-2]),
        ("de_repetida", ["baixar", "--banco", "vies", "--de", a, a, "--ufs", "PI", "--limite", "10"]),
        ("uf_desconhecida", ["baixar", "--banco", "vies", "--de", a, b, "--ufs", "XX", "--limite", "10"]),
        ("erro_do_argparse", ["baixar", "--banco", "vies", "--limite", "x"]),
        ("opcao_desconhecida", [*bx, "--opcao-que-nao-existe"]),
        ("baixar_max_custo", [*bx, "--max-custo", "0.5"]),
        ("ordem_nao_canonica_e_execucao_ausente",
         ["baixar", "--banco", "vies", "--ufs", "PI", "--de", RUN_AUSENTE, "--limite", "10"]),
        ("comando_inexistente", ["comando-inexistente", *bx[1:]]),
        # bandeira proibida com execução ausente: a recusa geral vem antes da conferência das execuções
        ("simulado_e_execucao_ausente",
         ["baixar", "--banco", "vies", "--de", RUN_AUSENTE, "--ufs", "PI", "--limite", "10", "--simulado"]),
        ("retomar_e_execucao_ausente",
         ["baixar", "--banco", "vies", "--de", RUN_AUSENTE, "--ufs", "PI", "--limite", "10", "--retomar", a]),
        ("listar_e_execucao_ausente",
         ["baixar", "--banco", "vies", "--de", RUN_AUSENTE, "--ufs", "PI", "--limite", "10", "--listar"]),
    ]


ROTULOS_RECUSAS = ["lista_vazia", "tupla", "texto", "none", "item_nao_texto", "pipeline_uf", "busca_web", "triar_escopo",
                   "primeiro_vazio", "baixar_simulado", "classificar_simulado", "baixar_retomar", "classificar_retomar",
                   "baixar_listar", "classificar_listar", "ordem_nao_canonica", "max_custo_nao_canonico",
                   "max_custo_inteiro", "baixar_urls", "classificar_urls", "so_falha_valida", "so_falha_invalida",
                   "banco_real", "sem_banco", "sem_limite", "de_repetida", "uf_desconhecida", "erro_do_argparse",
                   "opcao_desconhecida", "baixar_max_custo", "ordem_nao_canonica_e_execucao_ausente",
                   "comando_inexistente", "simulado_e_execucao_ausente", "retomar_e_execucao_ausente",
                   "listar_e_execucao_ausente"]


@pytest.mark.parametrize("rotulo", ROTULOS_RECUSAS)
def test_listagem_estadual_recusa(cena, sem_fabrica, rotulo):
    casos = dict(_recusas(cena))
    assert list(casos) == ROTULOS_RECUSAS
    repo = _repo(cena["pasta"])
    # a mesma listagem aceita uma lista válida antes: a recusa vem da lista, não de uma função ausente
    main.listagem_estadual(_bx_pedido(cena), repo)
    antes = _impressao(cena["pasta"])
    with pytest.raises(ValueError) as e:
        main.listagem_estadual(casos[rotulo], repo)
    assert type(e.value) is ValueError and str(e.value) == M_ARGUMENTOS_RECUSADOS
    assert _impressao(cena["pasta"]) == antes


@pytest.mark.parametrize("cmd", ["baixar", "classificar"])
@pytest.mark.parametrize("posicao", ["unica", "segunda"])
def test_listagem_estadual_execucao_ausente(cena, sem_fabrica, cmd, posicao):
    de = [RUN_AUSENTE] if posicao == "unica" else [cena["a"] if cmd == "baixar" else cena["d"], RUN_AUSENTE]
    argumentos = _pedido(cmd, de=de, limite=10)
    repo = _repo(cena["pasta"])
    antes = _impressao(cena["pasta"])
    with pytest.raises(ValueError) as e:
        main.listagem_estadual(argumentos, repo)
    assert type(e.value) is ValueError
    assert str(e.value) == f"Execução indicada em --de não encontrada: {RUN_AUSENTE}"
    assert _impressao(cena["pasta"]) == antes


def test_listagem_estadual_nao_abre_a_rede(cena, sem_fabrica, monkeypatch):
    """Nem baixar nem classificar de verdade (o simulado proibido levantaria) e nenhuma chamada registrada."""
    repo = _repo(cena["pasta"])
    chamadas = _c(cena["pasta"], "SELECT COUNT(*) FROM chamadas")
    execucoes = _c(cena["pasta"], "SELECT COUNT(*) FROM execucoes")
    paginas = _c(cena["pasta"], "SELECT COUNT(*) FROM paginas")
    main.listagem_estadual(_bx_pedido(cena), repo)
    main.listagem_estadual(_cl_pedido(cena, so_nao_classificadas=True), repo)
    assert (_c(cena["pasta"], "SELECT COUNT(*) FROM chamadas"), _c(cena["pasta"], "SELECT COUNT(*) FROM execucoes"),
            _c(cena["pasta"], "SELECT COUNT(*) FROM paginas")) == (chamadas, execucoes, paginas)


# ================================================================ E. ajudante único dos valores estaduais

def test_valores_estaduais_vem_de_um_ajudante_unico(cena, sem_fabrica, monkeypatch):
    original = main._valores_estaduais_do_ns
    vistos = []

    def espiao(ns):
        vistos.append(ns.cmd)
        return original(ns)
    monkeypatch.setattr(main, "_valores_estaduais_do_ns", espiao)
    bx = _bx_pedido(cena)
    main.validar_argumentos_do_pedido(bx)
    assert vistos and set(vistos) == {"baixar"}
    n = len(vistos)
    main.listagem_estadual(bx, _repo(cena["pasta"]))
    assert len(vistos) > n and set(vistos) == {"baixar"}
    n = len(vistos)
    main.listagem_estadual(_cl_pedido(cena), _repo(cena["pasta"]))
    assert len(vistos) > n and vistos[-1] == "classificar"


def test_valores_do_ajudante_decidem_a_forma_canonica(cena, sem_fabrica, monkeypatch):
    """Com o ajudante trocado por valores fixos (limite 1), a lista com limite 10 deixa de ser a forma canônica nos dois
    lugares; a lista com limite 1 passa nos dois."""
    fixo = {"banco": "vies", "de": [cena["a"], cena["b"]], "ufs": ["PI"], "limite": 1}
    monkeypatch.setattr(main, "_valores_estaduais_do_ns", lambda ns: dict(fixo))
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(_bx_pedido(cena, limite=10))
    assert str(e.value) == M_ARGUMENTOS_RECUSADOS
    with pytest.raises(ValueError) as e:
        main.listagem_estadual(_bx_pedido(cena, limite=10), _repo(cena["pasta"]))
    assert str(e.value) == M_ARGUMENTOS_RECUSADOS
    assert main.validar_argumentos_do_pedido(_bx_pedido(cena, limite=1)).cmd == "baixar"
    assert main.listagem_estadual(_bx_pedido(cena, limite=1), _repo(cena["pasta"]))["paginas"] == 1


# ================================================================ F. Contexto do painel

def test_contexto_tem_listar_pedido_depois_de_estimar_pedido():
    from painel.app import Contexto
    campos = dataclasses.fields(Contexto)
    nomes = [f.name for f in campos]
    assert nomes[nomes.index("estimar_pedido") + 1] == "listar_pedido"
    assert {f.name: f.default for f in campos}["listar_pedido"] is None
    assert {f.name: f.type for f in campos}["listar_pedido"] in (object, "object")


@pytest.mark.parametrize("args, liga", [
    (["painel", "--banco", "vies"], True),
    (["painel", "--banco", "vies", "--somente-leitura"], False),       # sem login
    (["painel"], False),                                               # banco real
    (["painel", "--simulado"], False),
])
def test_main_liga_a_listagem_so_no_vies_com_login(ambiente_cli, monkeypatch, args, liga):
    import sys
    import uvicorn
    import painel.app as painel_app
    from composicao import Fabrica
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "busca.db")
    monkeypatch.setitem(S.OPCOES["local"], "raiz", ambiente_cli / "data" / "raw")
    capturado = {}
    monkeypatch.setattr(Fabrica, "executor", property(lambda self: "EXECUTOR"))
    monkeypatch.setattr(painel_app, "criar_app", lambda leitura, fab, bruto, contexto, **kw:
                        capturado.update(contexto=contexto) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    main.main()
    ctx = capturado["contexto"]
    if liga:
        assert ctx.listar_pedido is main.listagem_estadual and ctx.estimar_pedido is main.estimativa_do_pedido
    else:
        assert (ctx.listar_pedido, ctx.estimar_pedido) == (None, None)


def test_main_nao_liga_a_listagem_na_demonstracao_do_servidor(ambiente_cli, monkeypatch):
    import types
    import uvicorn
    import painel.app as painel_app
    import painel_demo
    from composicao import Fabrica
    monkeypatch.setenv("PAINEL_HOSTS", "revisao.exemplo.br")
    capturado = {}
    monkeypatch.setattr(Fabrica, "executor", property(lambda self: "EXECUTOR"))
    monkeypatch.setattr(painel_app, "criar_app", lambda leitura, fab, bruto, contexto, **kw:
                        capturado.update(contexto=contexto) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    painel_demo.construir(main.S.DATA_DIR)
    a = types.SimpleNamespace(host="127.0.0.1", porta=8000, somente_leitura=False, demo=True, simulado=False,
                              servidor=True, banco="vies")
    main.abrir_painel(a, Fabrica(demo=True))
    ctx = capturado["contexto"]
    assert ctx.autenticacao is True and ctx.listar_pedido is None and ctx.estimar_pedido is None
