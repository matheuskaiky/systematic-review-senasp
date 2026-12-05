"""Consultas livres na linha de comando (`academico` e `buscar-literatura` com `--consultas-livres`, só no banco `vies`):
recusas antes de criar a execução, código `LX` por texto, termos livres depois dos configurados, mapa da triagem e
estimativa do pedido pago. Nenhum teste abre conexão: `chamar` dos adaptadores é substituído por respostas sintéticas."""
import json
import logging
import pathlib
import sqlite3
import sys

import pytest

import config.settings as S
import main
from adaptadores import academico_serpapi_scholar as modulo_scholar, busca_perplexity as modulo_perplexity
from aplicacao import busca_academica, busca_literatura
from config import consultas as C
from dominio.modelos import Termo

SINT = pathlib.Path(__file__).parent / "fixtures" / "sintetico"
IDS_VIES = [t.id for t in S.termos_do_banco("vies")]
QUERY = {t.id: t.query for t in S.termos_do_banco("vies")}
TERMO = {t.id: t for t in S.termos_do_banco("vies")}
RUN_INEXISTENTE = "20261201_000000_abcdef"

M_BANCO = "--consultas-livres só vale no banco vies (use --banco vies)."
M_RETOMAR = "--consultas-livres não vale com --retomar."
M_OBRIGATORIO = "--consultas-livres: O texto do termo é obrigatório."
M_LONGO = "--consultas-livres: O texto do termo passa de 300 caracteres."
M_CONTROLE = "--consultas-livres: O texto do termo não pode ter quebra de linha nem caractere de controle."
M_LITERATURA_SEM_NADA = "buscar-literatura precisa de --conjunto ou --consultas-livres."
T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
T_BANCO = "Execuções pagas pelo painel não existem neste banco."


class _Resp:
    ok = True

    def __init__(self, texto):
        self.text, self.content = texto, texto.encode()

    def json(self):
        return json.loads(self.text)


def _chamar(modulo, monkeypatch, arquivo):
    texto = (SINT / arquivo).read_text(encoding="utf-8")
    pedidos = []

    def falso(metodo, url, **kw):
        if "q" in kw.get("params", {}) or "json_body" in kw:      # o saldo da SerpApi não é uma busca
            pedidos.append(kw)
        return {"resp": _Resp(texto), "http_status": 200, "latencia_ms": 4, "tentativas": 1, "erro": None,
                "latencia_total_ms": 4, "historico": [], "corpo_erro": None}
    monkeypatch.setattr(modulo, "chamar", falso)
    return pedidos


@pytest.fixture
def silencio():
    logging.disable(logging.CRITICAL)
    yield
    logging.disable(logging.NOTSET)


@pytest.fixture
def ambiente(ambiente_cli, monkeypatch, silencio):
    """Tudo no tmp, o banco real e os brutos também; chaves falsas; as duas APIs respondem com arquivos sintéticos."""
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "busca.db")
    monkeypatch.setitem(S.OPCOES["local"], "raiz", ambiente_cli / "data" / "raw")
    monkeypatch.setenv("PERPLEXITY_API_KEY", "CHAVE-FALSA-PPLX")
    monkeypatch.setenv("SERPAPI_KEY", "CHAVE-FALSA-SERP")
    return ambiente_cli


@pytest.fixture
def pedidos(ambiente, monkeypatch):
    return {"scholar": _chamar(modulo_scholar, monkeypatch, "serpapi_scholar_sintetico.json"),
            "web": _chamar(modulo_perplexity, monkeypatch, "perplexity_search_sintetico.json")}


def _cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    main.main()


def _vies(ambiente):
    return ambiente / "data" / "vies" / "busca.db"


def _contagens(caminho):
    """(execuções, termos temporários) de um banco; banco ou tabela ausente conta zero."""
    if not caminho.exists():
        return (0, 0)
    c = sqlite3.connect(caminho)
    try:
        tabelas = {n for (n,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        e = c.execute("SELECT COUNT(*) FROM execucoes").fetchone()[0] if "execucoes" in tabelas else 0
        t = c.execute("SELECT COUNT(*) FROM termos_temporarios").fetchone()[0] if "termos_temporarios" in tabelas else 0
        return (e, t)
    finally:
        c.close()


def _consulta(caminho, sql, *p):
    c = sqlite3.connect(caminho)
    try:
        return c.execute(sql, p).fetchall()
    finally:
        c.close()


def _alvos(caminho, run_id=None):
    if run_id is None:
        return [a for (a,) in _consulta(caminho, "SELECT alvo_id FROM chamadas ORDER BY chamada_id")]
    return [a for (a,) in _consulta(caminho, "SELECT alvo_id FROM chamadas WHERE run_id=? ORDER BY chamada_id", run_id)]


def _ultima_execucao(caminho):
    return _consulta(caminho, "SELECT run_id, status FROM execucoes ORDER BY iniciado_em DESC, rowid DESC LIMIT 1")[0]


def _temporarios(caminho):
    return _consulta(caminho, "SELECT codigo, texto, chave, run_id FROM termos_temporarios ORDER BY CAST(SUBSTR(codigo, 3) AS INTEGER)")


# ---------------------------------------------------------------- a opção no parser

@pytest.mark.parametrize("cmd, extra", [("academico", []), ("buscar-literatura", ["--conjunto", "A"])])
def test_opcao_aceita_varios_textos_e_o_padrao_e_nenhum(cmd, extra):
    p = main.construir_parser()
    a = p.parse_args([cmd, "--banco", "vies", *extra])
    assert a.consultas_livres is None
    a = p.parse_args([cmd, "--banco", "vies", *extra, "--consultas-livres", "a b", "c"])
    assert a.consultas_livres == ["a b", "c"]


def test_buscar_literatura_aceita_so_consultas_livres_no_parser():
    a = main.construir_parser().parse_args(["buscar-literatura", "--banco", "vies", "--consultas-livres", "x"])
    assert a.conjunto is None and a.consultas_livres == ["x"]


@pytest.mark.parametrize("cmd", ["academico", "buscar-literatura"])
def test_opcao_sem_texto_e_recusada_pelo_parser(cmd, capsys):
    assert main.construir_parser().parse_args([cmd, "--banco", "vies", "--consultas-livres", "x"]).consultas_livres == ["x"]
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        main.construir_parser().parse_args([cmd, "--banco", "vies", "--consultas-livres"])
    assert e.value.code == 2
    assert "--consultas-livres" in capsys.readouterr().err


# ---------------------------------------------------------------- recusas: texto exato, ordem e nada gravado

RECUSAS = [
    # banco que não é o vies: vem antes de tudo
    pytest.param(("academico", "--simulado", "--consultas-livres", "policiamento preditivo"), None, M_BANCO, id="banco-real"),
    pytest.param(("buscar-literatura", "--simulado", "--conjunto", "A", "--limite", "1", "--consultas-livres", "x"), None,
                 M_BANCO, id="banco-real-literatura"),
    pytest.param(("academico", "--simulado", "--retomar", RUN_INEXISTENTE, "--consultas-livres", "x"), None, M_BANCO,
                 id="banco-antes-de-retomar"),
    pytest.param(("academico", "--simulado", "--consultas-livres", "   "), None, M_BANCO, id="banco-antes-do-texto"),
    # retomada: antes da validação dos textos
    pytest.param(("academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1", "--consultas-livres", "   "),
                 "academico", M_RETOMAR, id="retomar-academico"),
    pytest.param(("buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1", "--consultas-livres", "x"),
                 "literatura", M_RETOMAR, id="retomar-literatura"),
    # --retomar com valor vazio também é retomada: recusada como qualquer outra
    pytest.param(("academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "x", "--retomar", ""), None,
                 M_RETOMAR, id="retomar-vazio"),
    # sem conjunto e sem consultas livres no banco padrão (real), sem --simulado: a mesma mensagem
    pytest.param(("buscar-literatura", "--limite", "1"), None, M_LITERATURA_SEM_NADA, id="literatura-sem-nada-real"),
    # cada texto pela regra do cadastro, na ordem dada; antes dos repetidos
    pytest.param(("academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "   ", "a", "A"), None,
                 M_OBRIGATORIO, id="so-espacos-antes-de-repetido"),
    pytest.param(("academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", ""), None, M_OBRIGATORIO,
                 id="vazio"),
    pytest.param(("academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "ok", "x" * 301), None, M_LONGO,
                 id="301-caracteres"),
    pytest.param(("academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "a\tb"), None, M_CONTROLE,
                 id="tabulacao"),
    pytest.param(("buscar-literatura", "--banco", "vies", "--limite", "1", "--consultas-livres", "a\nb", "   "), None,
                 M_CONTROLE, id="quebra-de-linha-antes-do-vazio"),
    # repetidos pela chave de igualdade; o texto limpo do segundo
    pytest.param(("academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "Polícia preditiva",
                  "  policia   PREDITIVA "), None, "--consultas-livres: consulta repetida: policia   PREDITIVA",
                 id="repetido-por-acento-caixa-e-espaco"),
    pytest.param(("academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "a", "b", "A", "B"), None,
                 "--consultas-livres: consulta repetida: A", id="primeiro-repetido"),
    pytest.param(("buscar-literatura", "--banco", "vies", "--limite", "1", "--consultas-livres", "Straße", "STRASSE"), None,
                 "--consultas-livres: consulta repetida: STRASSE", id="repetido-literatura"),
    # repetido vem antes de "já está entre os termos escolhidos"
    pytest.param(("academico", "--banco", "vies", "--termos", "LC3", "--paginas", "1", "--consultas-livres",
                  "inteligencia artificial policiamento", "x", "X"), None, "--consultas-livres: consulta repetida: X",
                 id="repetido-antes-de-ja-escolhido"),
    # igual a um termo já escolhido
    pytest.param(("academico", "--banco", "vies", "--termos", "LA1", "LC3", "--paginas", "1", "--consultas-livres",
                  " Inteligência Artificial  Policiamento "), None,
                 "--consultas-livres: Inteligência Artificial  Policiamento já está entre os termos escolhidos.",
                 id="ja-escolhido-academico"),
    pytest.param(("buscar-literatura", "--banco", "vies", "--conjunto", "C", "--limite", "1", "--consultas-livres",
                  "outra", "INTELIGENCIA artificial policiamento"), None,
                 "--consultas-livres: INTELIGENCIA artificial policiamento já está entre os termos escolhidos.",
                 id="ja-escolhido-literatura"),
    # sem conjunto e sem consultas livres
    pytest.param(("buscar-literatura", "--banco", "vies", "--limite", "1"), None, M_LITERATURA_SEM_NADA,
                 id="literatura-sem-nada-vies"),
    pytest.param(("buscar-literatura", "--simulado", "--limite", "1"), None, M_LITERATURA_SEM_NADA,
                 id="literatura-sem-nada-simulado"),
]


def _execucao_anterior(monkeypatch, ambiente, tipo):
    """Uma execução de verdade no vies, para a retomada apontar para algo que existe."""
    if tipo == "academico":
        _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1")
    else:
        _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1")
    return _ultima_execucao(_vies(ambiente))[0]


@pytest.mark.parametrize("args, anterior, mensagem", RECUSAS)
def test_recusa_com_texto_exato_e_nada_gravado(args, anterior, mensagem, ambiente, pedidos, monkeypatch):
    if anterior:
        args = (*args, "--retomar", _execucao_anterior(monkeypatch, ambiente, anterior))
    bancos = (_vies(ambiente), ambiente / "data" / "simulado.db", ambiente / "data" / "busca.db")
    antes = [_contagens(b) for b in bancos]
    n_pedidos = (len(pedidos["scholar"]), len(pedidos["web"]))
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, *args)
    assert str(e.value) == mensagem
    assert [_contagens(b) for b in bancos] == antes                    # nenhuma execução e nenhum termo temporário novos
    assert (len(pedidos["scholar"]), len(pedidos["web"])) == n_pedidos  # nenhuma chamada


def test_igual_a_termo_padrao_sem_termos_e_recusado(ambiente, pedidos, monkeypatch):
    """Sem --termos, os termos do banco são os escolhidos: um texto igual a um deles é recusado, nada é gravado."""
    _cli(monkeypatch, "academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "texto novo qualquer")
    texto = "  " + S.termos_do_banco("vies")[0].query.upper() + " "
    bancos = (_vies(ambiente),)
    antes = [_contagens(b) for b in bancos]
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", texto)
    assert str(e.value) == f"--consultas-livres: {texto.strip()} já está entre os termos escolhidos."
    assert [_contagens(b) for b in bancos] == antes


# ---------------------------------------------------------------- academico: termos livres depois dos configurados

def test_academico_cria_lx1_e_lx2_e_busca_depois_dos_termos_escolhidos(ambiente, pedidos, monkeypatch):
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1",
         "--consultas-livres", "  policiamento preditivo ", "reconhecimento facial e viés")
    vies = _vies(ambiente)
    run_id, status = _ultima_execucao(vies)
    assert status == "concluida"
    assert [p["params"]["q"] for p in pedidos["scholar"]] == [QUERY["LA1"], "policiamento preditivo",
                                                                "reconhecimento facial e viés"]
    assert _alvos(vies) == ["LA1", "LX1", "LX2"]
    assert _temporarios(vies) == [("LX1", "policiamento preditivo", "policiamento preditivo", run_id),
                                  ("LX2", "reconhecimento facial e viés", "reconhecimento facial e vies", run_id)]
    criado = _consulta(vies, "SELECT criado_em FROM termos_temporarios")
    assert all(isinstance(c, str) and c for (c,) in criado)
    assert not (ambiente / "data" / "busca.db").exists()               # o banco real não é tocado


def test_academico_sem_termos_busca_os_do_banco_e_depois_os_livres(ambiente, pedidos, monkeypatch):
    _cli(monkeypatch, "academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "policiamento preditivo")
    assert _alvos(_vies(ambiente)) == IDS_VIES + ["LX1"]
    assert [p["params"]["q"] for p in pedidos["scholar"]][-1] == "policiamento preditivo"


def test_academico_entrega_a_busca_os_termos_livres_com_idioma_pt_e_grupo_livre(ambiente, pedidos, monkeypatch):
    vistos = []
    monkeypatch.setattr(busca_academica, "executar", lambda *a, **k: vistos.append(list(a[4])))
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LB2", "LA1", "--paginas", "1",
         "--consultas-livres", "policiamento preditivo", "Reconhecimento facial")
    assert vistos == [[TERMO["LA1"], TERMO["LB2"], Termo("LX1", "policiamento preditivo", "pt", "livre"),
                       Termo("LX2", "Reconhecimento facial", "pt", "livre")]]


def test_texto_igual_a_termo_configurado_usa_o_codigo_dele(ambiente, pedidos, monkeypatch):
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1",
         "--consultas-livres", "INTELIGENCIA  artificial Policiamento")
    vies = _vies(ambiente)
    assert _alvos(vies) == ["LA1", "LC3"]
    assert [p["params"]["q"] for p in pedidos["scholar"]] == [QUERY["LA1"], QUERY["LC3"]]   # o texto configurado
    assert _temporarios(vies) == []


def test_texto_igual_a_termo_configurado_entra_como_o_proprio_termo(ambiente, pedidos, monkeypatch):
    vistos = []
    monkeypatch.setattr(busca_academica, "executar", lambda *a, **k: vistos.append(list(a[4])))
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1",
         "--consultas-livres", "novo texto", "Inteligência artificial policiamento")
    assert vistos == [[TERMO["LA1"], Termo("LX1", "novo texto", "pt", "livre"), TERMO["LC3"]]]


def test_texto_de_300_caracteres_vale(ambiente, pedidos, monkeypatch):
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1", "--consultas-livres", "x" * 300)
    assert [(c, t) for c, t, _, _ in _temporarios(_vies(ambiente))] == [("LX1", "x" * 300)]


# ---------------------------------------------------------------- buscar-literatura

def test_literatura_so_com_consultas_livres_usa_o_grupo_livre(ambiente, pedidos, monkeypatch):
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--limite", "5",
         "--consultas-livres", "policiamento preditivo", "reconhecimento facial")
    vies = _vies(ambiente)
    assert _ultima_execucao(vies)[1] == "concluida"
    assert [p["json_body"]["query"] for p in pedidos["web"]] == ["policiamento preditivo", "reconhecimento facial"]
    assert _alvos(vies) == ["LX1", "LX2"]
    ocorrencias = _consulta(vies, "SELECT DISTINCT conjunto, consulta_id FROM ocorrencias_web ORDER BY consulta_id")
    assert ocorrencias == [("livre", "LX1"), ("livre", "LX2")]


def test_literatura_com_conjunto_e_consultas_livres_busca_o_conjunto_antes(ambiente, pedidos, monkeypatch):
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "6",
         "--consultas-livres", "policiamento preditivo")
    vies = _vies(ambiente)
    assert _alvos(vies) == ["LA1", "LA2", "LA3", "LA4", "LA5", "LX1"]
    grupos = dict(_consulta(vies, "SELECT DISTINCT consulta_id, conjunto FROM ocorrencias_web"))
    assert grupos == {**{f"LA{n}": "A" for n in range(1, 6)}, "LX1": "livre"}


def test_literatura_termo_configurado_de_conjunto_nao_escolhido_entra_no_grupo_livre(ambiente, pedidos, monkeypatch):
    """Igual a um termo de um conjunto não escolhido: entra o próprio termo configurado, no grupo livre, sem código LX."""
    vistos = []
    monkeypatch.setattr(busca_literatura, "executar", lambda *a, **k: vistos.append(list(a[4])))
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1",
         "--consultas-livres", "INTELIGENCIA artificial  policiamento")
    assert [(g, list(ts)) for g, ts in vistos[0]] == [
        ("A", list(C.CONJUNTOS_LITERATURA["A"])), ("livre", [TERMO["LC3"]])]
    assert _temporarios(_vies(ambiente)) == []


@pytest.mark.parametrize("args, mensagem", [
    (("academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "a", "A"),
     "--consultas-livres: consulta repetida: A"),
    (("buscar-literatura", "--banco", "real", "--limite", "1", "--consultas-livres", "x"), M_BANCO),
    (("academico", "--banco", "real", "--consultas-livres", "x", "--retomar", RUN_INEXISTENTE), M_BANCO),
])
def test_a_recusa_vem_antes_de_abrir_o_banco(args, mensagem, ambiente, monkeypatch):
    """As conferências das consultas livres são a primeira coisa do comando: antes de abrir o banco e das outras recusas."""
    class SemBanco(main.Fabrica):
        @property
        def repo(self):
            pytest.fail("a recusa não pode abrir o banco")
    monkeypatch.setattr(main, "Fabrica", SemBanco)
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, *args)
    assert str(e.value) == mensagem


def test_literatura_entrega_os_grupos_na_ordem(ambiente, pedidos, monkeypatch):
    vistos = []
    monkeypatch.setattr(busca_literatura, "executar", lambda *a, **k: vistos.append(list(a[4])))
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "B", "A", "B", "--limite", "1",
         "--consultas-livres", "policiamento preditivo")
    assert [(g, list(ts)) for g, ts in vistos[0]] == [
        ("B", list(C.CONJUNTOS_LITERATURA["B"])), ("A", list(C.CONJUNTOS_LITERATURA["A"])),
        ("livre", [Termo("LX1", "policiamento preditivo", "pt", "livre")])]
    assert len(vistos) == 1
    vistos.clear()
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--limite", "1", "--consultas-livres", "a", "b")
    assert [(g, list(ts)) for g, ts in vistos[0]] == [
        ("livre", [Termo("LX2", "a", "pt", "livre"), Termo("LX3", "b", "pt", "livre")])]


def test_literatura_sem_consultas_livres_nao_muda(ambiente, pedidos, monkeypatch):
    vistos = []
    monkeypatch.setattr(busca_literatura, "executar", lambda *a, **k: vistos.append(list(a[4])))
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1")
    assert [[(g, list(ts)) for g, ts in v] for v in vistos] == [[("A", list(C.CONJUNTOS_LITERATURA["A"]))]]
    assert _contagens(_vies(ambiente))[1] == 0


# ---------------------------------------------------------------- o mesmo texto em outra execução

def test_mesmo_texto_em_outra_execucao_reaproveita_o_codigo(ambiente, pedidos, monkeypatch):
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1",
         "--consultas-livres", "policiamento preditivo", "reconhecimento facial")
    vies = _vies(ambiente)
    run1 = _ultima_execucao(vies)[0]
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1",
         "--consultas-livres", "Reconhecimento  Facial", "novo texto")
    run2 = _ultima_execucao(vies)[0]
    assert run2 != run1
    assert _alvos(vies, run2) == ["LA1", "LX2", "LX3"]
    assert [(c, t, r) for c, t, _, r in _temporarios(vies)] == [
        ("LX1", "policiamento preditivo", run1), ("LX2", "reconhecimento facial", run1), ("LX3", "novo texto", run2)]
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--limite", "1", "--consultas-livres", "POLICIAMENTO preditivo")
    run3 = _ultima_execucao(vies)[0]
    assert _alvos(vies, run3) == ["LX1"]                               # o mesmo código vale nos dois comandos
    assert _contagens(vies)[1] == 3


# ---------------------------------------------------------------- triagem: o texto, nunca o código

def test_mapa_da_triagem_traz_os_textos_temporarios():
    mapa = main._mapas_termos_triagem("vies", {"LX1": "texto livre", "LX2": "outro"})
    assert mapa["artigo"]["LX1"] == "texto livre" and mapa["artigo"]["LX2"] == "outro"
    assert list(mapa["artigo"]) == IDS_VIES + ["LX1", "LX2"]
    assert {k: mapa["artigo"][k] for k in IDS_VIES} == QUERY
    sem = main._mapas_termos_triagem("vies")
    assert list(sem["artigo"]) == IDS_VIES
    assert main._mapas_termos_triagem("vies", None) == sem
    assert mapa["web"] == sem["web"]


def test_triagem_do_vies_recebe_os_termos_temporarios_do_banco(ambiente, monkeypatch):
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    repo = RepositorioSQLite(_vies(ambiente))
    try:
        run_id = repo.iniciar_execucao("academico", "h", "{}", "teste00")
        repo.registrar_termo_temporario("policiamento preditivo", run_id, "2026-12-04T00:00:00+00:00")
    finally:
        repo.fechar()

    class Parou(Exception):
        pass
    vistos = []

    def falso(banco="real", temporarios=None, termos=None):
        vistos.append((banco, temporarios))
        raise Parou
    monkeypatch.setattr(main, "_mapas_termos_triagem", falso)
    with pytest.raises(Parou):
        _cli(monkeypatch, "triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "1", "--estimar")
    assert vistos == [("vies", {"LX1": "policiamento preditivo"})]


def test_triagem_do_banco_real_nao_recebe_termos_temporarios(ambiente, monkeypatch):
    class Parou(Exception):
        pass
    vistos = []

    def falso(banco="real", temporarios=None, termos=None):
        vistos.append((banco, temporarios))
        raise Parou
    monkeypatch.setattr(main, "_mapas_termos_triagem", falso)
    with pytest.raises(Parou):
        _cli(monkeypatch, "triar-escopo", "--simulado", "--fonte", "artigos", "--amostra", "1", "--estimar")
    assert len(vistos) == 1 and vistos[0][0] == "real" and vistos[0][1] in (None, {})


# ---------------------------------------------------------------- pedido pago: validação e estimativa

@pytest.fixture
def sem_fabrica(monkeypatch):
    def proibido(*a, **k):
        raise AssertionError("a estimativa não pode abrir a fábrica")
    monkeypatch.setattr(main, "Fabrica", proibido)
    from adaptadores import repositorio_sqlite
    monkeypatch.setattr(repositorio_sqlite.RepositorioSQLite, "registrar_termo_temporario",
                        lambda *a, **k: pytest.fail("a estimativa não grava termo temporário"))


def test_pedido_aceita_consultas_livres(sem_fabrica):
    ns = main.validar_argumentos_do_pedido(["academico", "--banco", "vies", "--consultas-livres", "a", "b c"])
    assert ns.consultas_livres == ["a", "b c"]
    ns = main.validar_argumentos_do_pedido(["buscar-literatura", "--banco", "vies", "--consultas-livres", "a"])
    assert ns.consultas_livres == ["a"] and ns.conjunto is None


@pytest.mark.parametrize("valido, recusado, mensagem", [
    (["academico", "--banco", "vies", "--consultas-livres", "a"],
     ["academico", "--banco", "vies", "--consultas-livres", "a", "--retomar", RUN_INEXISTENTE], T_ARGS),
    (["buscar-literatura", "--banco", "vies", "--consultas-livres", "a"],
     ["buscar-literatura", "--banco", "vies", "--consultas-livres", "a", "--retomar", RUN_INEXISTENTE], T_ARGS),
    (["academico", "--banco", "vies", "--consultas-livres", "a"],
     ["academico", "--banco", "vies", "--consultas-livres", "a", "--simulado"], T_ARGS),
    (["academico", "--banco", "vies", "--termos", "LA1", "--consultas-livres", "a"],
     ["academico", "--banco", "vies", "--termos", "LA1", "--consultas-livres"], T_ARGS),
    (["academico", "--banco", "vies", "--consultas-livres", "a"],
     ["academico", "--banco", "real", "--consultas-livres", "a"], T_BANCO),
    (["buscar-literatura", "--banco", "vies", "--consultas-livres", "a"],
     ["buscar-literatura", "--banco", "real", "--consultas-livres", "a"], T_BANCO),
])
def test_pedido_mantem_as_recusas(valido, recusado, mensagem, sem_fabrica):
    """O mesmo pedido sem a parte recusada passa; com ela, a recusa de sempre."""
    assert main.validar_argumentos_do_pedido(valido).consultas_livres == ["a"]
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(recusado)
    assert str(e.value) == mensagem


@pytest.mark.parametrize("recusado", [
    ["academico", "--banco", "vies", "--consultas-livres", "a", "A"],
    ["academico", "--banco", "vies", "--consultas-livres", "   "],
    ["academico", "--banco", "vies", "--termos", "LA1", "--consultas-livres", "LA1-TEXTO"],
    ["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--consultas-livres", "LA1-TEXTO"],
])
def test_pedido_aplica_as_mesmas_conferencias_da_linha_de_comando(recusado, sem_fabrica):
    """Repetidas, vazias ou iguais a um termo escolhido: o pedido é recusado como a linha de comando recusaria."""
    texto_la1 = next(t.query for t in S.termos_do_banco("vies") if t.id == "LA1")
    recusado = [texto_la1.upper() if x == "LA1-TEXTO" else x for x in recusado]
    assert main.validar_argumentos_do_pedido(["academico", "--banco", "vies", "--consultas-livres", "a"])
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(recusado)
    assert str(e.value) == T_ARGS


@pytest.mark.parametrize("recusado", [
    ["buscar-literatura", "--banco", "vies"],
    ["buscar-literatura", "--banco", "vies", "--limite", "3"],
    ["academico", "--banco", "vies", "--consultas-livres", "a", "--retomar", ""],
    ["academico", "--banco", "vies", "--retomar", ""],
    ["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--retomar", ""],
])
def test_pedido_recusa_literatura_vazia_e_qualquer_retomar(recusado, sem_fabrica):
    """Sem conjunto nem consulta livre, ou com --retomar de qualquer valor (vazio incluído): o pedido é recusado."""
    assert main.validar_argumentos_do_pedido(["buscar-literatura", "--banco", "vies", "--consultas-livres", "a"])
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(recusado)
    assert str(e.value) == T_ARGS


@pytest.mark.parametrize("argumentos, chamadas", [
    (["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "2", "--consultas-livres", "a", "b"], 6),   # (1 + 2) × 2
    (["academico", "--banco", "vies", "--termos", "LA1", "--consultas-livres", "a"], 6),                         # (1 + 1) × 3
    (["academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "a"], 16),                          # 15 + 1
    (["academico", "--banco", "vies", "--consultas-livres", "a", "b"], 51),                                       # (15 + 2) × 3
    (["buscar-literatura", "--banco", "vies", "--consultas-livres", "a", "b"], 2),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--consultas-livres", "a"], 6),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "B", "--consultas-livres", "a", "b"], 12),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--consultas-livres", "a", "b", "--limite", "6"], 6),
    (["buscar-literatura", "--banco", "vies", "--consultas-livres", "a", "--limite", "5"], 1),
    (["buscar-literatura", "--banco", "vies", "--consultas-livres", "a", "b", "c", "--limite", "2"], 2),
])
def test_estimativa_conta_cada_consulta_livre(argumentos, chamadas, sem_fabrica):
    r = main.estimativa_do_pedido(list(argumentos))
    assert r.chamadas_maximas == chamadas
    provedor = S.PROVEDORES["academico" if argumentos[0] == "academico" else "busca_web"]
    preco = S.OPCOES[provedor]["preco_por_requisicao_usd"]
    assert r.custo_maximo_usd == pytest.approx(chamadas * preco)


def test_estimativa_sem_consultas_livres_nao_muda(sem_fabrica):
    from aplicacao.estimativa_coleta import Estimativa
    assert main.estimativa_do_pedido(["buscar-literatura", "--banco", "vies", "--conjunto", "A"]) == Estimativa(5, 0, 0.025)
    assert main.estimativa_do_pedido(["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "2"]) == \
        Estimativa(2, 0, 0.0)


def test_estimativa_nao_grava_nada(ambiente, sem_fabrica):
    main.estimativa_do_pedido(["academico", "--banco", "vies", "--consultas-livres", "policiamento preditivo"])
    main.estimativa_do_pedido(["buscar-literatura", "--banco", "vies", "--consultas-livres", "policiamento preditivo"])
    assert not (ambiente / "data").exists() or not any((ambiente / "data").rglob("*.db"))
