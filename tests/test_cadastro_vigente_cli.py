"""Cadastro de termos vigente nos comandos de coleta do banco `vies` (D189 revista pela D207, D193, D201, D209, D210):
`academico` e `buscar-literatura` buscam os termos e conjuntos do cadastro do banco, não os de `config/consultas.py`
(que é só a carga inicial); o hash da configuração de uma execução no `vies` cobre o conteúdo e a versão do cadastro;
cada execução grava o código e o texto exatos de cada consulta, na ordem da busca; a validação e a estimativa dos
pedidos pagos continuam na configuração; o banco real não muda. Nenhum teste abre conexão de rede: `chamar` dos
adaptadores é substituído por respostas sintéticas."""
import json
import logging
import os
import pathlib
import sqlite3
import sys

import pytest

import config.settings as S
import main
from adaptadores import academico_serpapi_scholar as modulo_scholar, busca_perplexity as modulo_perplexity
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import busca_academica, busca_literatura
from composicao import banco_escolhido
from config import consultas as C
from dominio import cadastro_termos as CT
from dominio.modelos import Termo

SINT = pathlib.Path(__file__).parent / "fixtures" / "sintetico"
AGORA = "2026-12-04T22:00:00+00:00"
CONFIG_TERMOS = [t for ts in C.CONJUNTOS_LITERATURA.values() for t in ts]
CONFIG_QUERY = {t.id: t.query for t in CONFIG_TERMOS}
T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
M_CONFIG_MUDOU = "The configuration has changed since that run. Start a new one (use --de to reuse data)."
HASH_REAL_HOJE = "11a83ac85053"          # snapshot_config("real") antes do cadastro: não pode mudar (D207; D217 acrescentou OPCOES["openalex_busca"] e OPCOES["arxiv_busca"])
HASH_VIES_SEM_CADASTRO = "69e035ed3266"  # snapshot_config("vies") sem cadastro: não pode mudar (D217 acrescentou OPCOES["openalex_busca"] e OPCOES["arxiv_busca"])
TEXTO_D = {"LD1": "policiamento preditivo viés racial", "LD2": "reconhecimento facial erro demográfico",
           "LD10": "algoritmo de risco reincidência"}


# ---------------------------------------------------------------- apoio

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
    """Tudo no tmp (o banco real e os brutos também); chaves falsas; as duas APIs respondem com arquivos sintéticos."""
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


def _n_execucoes(caminho):
    return _consulta(caminho, "SELECT COUNT(*) FROM execucoes")[0][0] if caminho.exists() else 0


def _consultas_gravadas(caminho, run_id):
    return _consulta(caminho, "SELECT codigo, texto FROM execucao_consultas WHERE run_id=? ORDER BY ordem", run_id)


def _inserir_conjunto(conn, nome, arquivado=0):
    conn.execute("INSERT INTO conjuntos_termos (nome, descricao, arquivado, criado_em) VALUES (?, ?, ?, ?)",
                 (nome, f"Conjunto {nome}", arquivado, AGORA))


def _inserir_termo(conn, codigo, texto, conjunto, grupo=None, pai="", arquivado=0, idioma="pt"):
    conn.execute("INSERT INTO termos_cadastro (codigo, texto, chave, idioma, grupo, conjunto, pai, variante, arquivado, "
                 "criado_em) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?)",
                 (codigo, texto, CT.chave_igualdade(texto), idioma, grupo or f"grupo_qualquer_{conjunto}", conjunto, pai,
                  arquivado, AGORA))


def _cadastro(caminho, *mudancas):
    """Banco com a carga inicial e as mudanças pedidas, como o painel as faria: 'D' (conjunto D com LD1, LD2 e LD10, nessa
    ordem de inserção LD10, LD1, LD2), 'arquivar LA2', 'arquivar conjunto B', 'texto LA1', 'arquivar C inteiro'."""
    r = RepositorioSQLite(caminho)
    try:
        r.garantir_cadastro(C.CONJUNTOS_LITERATURA, AGORA)
        c = r.conn
        for m in mudancas:
            if m == "D":
                _inserir_conjunto(c, "D")
                for codigo in ("LD10", "LD1", "LD2"):
                    _inserir_termo(c, codigo, TEXTO_D[codigo], "D")
            elif m == "arquivar LA2":
                c.execute("UPDATE termos_cadastro SET arquivado=1 WHERE codigo='LA2'")
            elif m == "arquivar conjunto B":
                c.execute("UPDATE conjuntos_termos SET arquivado=1 WHERE nome='B'")
            elif m == "arquivar C inteiro":
                c.execute("UPDATE termos_cadastro SET arquivado=1 WHERE conjunto='C'")
            elif m == "texto LA1":
                c.execute("UPDATE termos_cadastro SET texto=?, chave=? WHERE codigo='LA1'",
                          ("texto do cadastro para LA1", CT.chave_igualdade("texto do cadastro para LA1")))
            else:
                raise AssertionError(m)
        c.commit()
        return r.versao_cadastro()
    finally:
        r.fechar()


# ---------------------------------------------------------------- 1.1 o leitor do cadastro vigente

def _carregado(tmp_path, nome="v.db"):
    r = RepositorioSQLite(tmp_path / nome)
    r.garantir_cadastro(C.CONJUNTOS_LITERATURA, AGORA)
    return r


def test_depois_da_carga_inicial_os_termos_sao_os_da_configuracao(tmp_path):
    r = _carregado(tmp_path)
    try:
        termos, conjuntos, versao = main._cadastro_vigente(r)
        assert versao == r.versao_cadastro()
    finally:
        r.fechar()
    assert termos == CONFIG_TERMOS
    assert list(conjuntos) == list(C.CONJUNTOS_LITERATURA)
    assert conjuntos == {k: tuple(v) for k, v in C.CONJUNTOS_LITERATURA.items()}
    assert all(isinstance(v, tuple) for v in conjuntos.values())


def test_o_leitor_nao_grava(tmp_path):
    r = _carregado(tmp_path)
    try:
        comandos = []
        r.conn.set_trace_callback(comandos.append)
        antes = r.conn.total_changes
        main._cadastro_vigente(r)
        r.conn.set_trace_callback(None)
        assert r.conn.total_changes == antes
        assert comandos and all(c.lstrip().upper().startswith("SELECT") for c in comandos)
    finally:
        r.fechar()


def test_a_versao_vem_da_funcao_do_dominio_sobre_cada_leitura(tmp_path, monkeypatch):
    """Âncora: duas leituras seguidas (`cadastro_termos`), a versão de cada uma por `dominio.cadastro_termos.versao_cadastro`;
    nunca por `versao_cadastro` do repositório."""
    r = _carregado(tmp_path)
    try:
        leituras = []
        original = RepositorioSQLite.cadastro_termos
        monkeypatch.setattr(RepositorioSQLite, "cadastro_termos", lambda self: leituras.append(1) or original(self))
        monkeypatch.setattr(RepositorioSQLite, "versao_cadastro",
                            lambda self: pytest.fail("a versão não pode vir de uma segunda leitura"))
        vistos = []

        def falsa(termos, conjuntos):
            vistos.append(([t.id for t in termos], [c.nome for c in conjuntos]))
            return "versaofalsa1"
        monkeypatch.setattr(CT, "versao_cadastro", falsa)
        assert main._cadastro_vigente(r)[2] == "versaofalsa1"
    finally:
        r.fechar()
    assert leituras == [1, 1]
    # uma versão por leitura e a da conversão (`vigente_do_cadastro`) sobre a segunda leitura
    assert vistos == [([t.id for t in CONFIG_TERMOS], ["A", "B", "C"])] * 3


CASOS_VIGENTE = [
    # (mudanças, ids esperados na ordem, conjuntos esperados na ordem)
    pytest.param((), [t.id for t in CONFIG_TERMOS], ["A", "B", "C"], id="so-carga-inicial"),
    pytest.param(("arquivar LA2",), [t.id for t in CONFIG_TERMOS if t.id != "LA2"], ["A", "B", "C"], id="termo-arquivado"),
    pytest.param(("arquivar conjunto B",), [t.id for t in CONFIG_TERMOS if not t.id.startswith("LB")], ["A", "C"],
                 id="conjunto-arquivado"),
    pytest.param(("arquivar C inteiro",), [t.id for t in CONFIG_TERMOS if not t.id.startswith("LC")], ["A", "B"],
                 id="conjunto-com-todos-os-termos-arquivados"),
    pytest.param(("D",), [t.id for t in CONFIG_TERMOS] + ["LD1", "LD2", "LD10"], ["A", "B", "C", "D"],
                 id="conjunto-novo-em-ordem-numerica"),
    pytest.param(("D", "arquivar conjunto B", "arquivar LA2"),
                 [t.id for t in CONFIG_TERMOS if t.id != "LA2" and not t.id.startswith("LB")] + ["LD1", "LD2", "LD10"],
                 ["A", "C", "D"], id="combinado"),
]


@pytest.mark.parametrize("mudancas, ids, nomes", CASOS_VIGENTE)
def test_arquivados_ficam_de_fora_e_a_ordem_e_a_do_cadastro(mudancas, ids, nomes, tmp_path):
    caminho = tmp_path / "vies.db"
    versao = _cadastro(caminho, *mudancas)
    r = RepositorioSQLite(caminho)
    try:
        termos, conjuntos, v = main._cadastro_vigente(r)
    finally:
        r.fechar()
    assert v == versao
    assert [t.id for t in termos] == ids
    assert list(conjuntos) == nomes
    assert [t for ts in conjuntos.values() for t in ts] == termos      # os termos são os dos conjuntos, na mesma ordem


def test_cada_termo_vira_termo_com_o_grupo_do_conjunto_e_o_pai(tmp_path):
    caminho = tmp_path / "vies.db"
    r = RepositorioSQLite(caminho)
    try:
        r.garantir_cadastro(C.CONJUNTOS_LITERATURA, AGORA)
        _inserir_conjunto(r.conn, "D")
        _inserir_termo(r.conn, "LD1", "câmeras corporais", "D", grupo="grupo_gravado", idioma="en")
        _inserir_termo(r.conn, "LD2", "câmeras corporais segurança pública", "D", pai="LD1")
        r.conn.commit()
        termos, conjuntos, _ = main._cadastro_vigente(r)
    finally:
        r.fechar()
    assert conjuntos["D"] == (Termo("LD1", "câmeras corporais", "en", "conjunto_D", ""),
                              Termo("LD2", "câmeras corporais segurança pública", "pt", "conjunto_D", "LD1"))
    assert conjuntos["A"][0] == C.CONJUNTOS_LITERATURA["A"][0]


# ---------------------------------------------------------------- 1.3 o hash

def test_banco_real_mantem_o_hash_de_hoje():
    assert S.snapshot_config()["hash"] == HASH_REAL_HOJE
    assert S.snapshot_config("real")["hash"] == HASH_REAL_HOJE
    assert "versao_cadastro" not in json.loads(S.snapshot_config("real")["json"])


def test_banco_real_ignora_um_cadastro_entregue(tmp_path):
    r = _carregado(tmp_path)
    try:
        cad = main._cadastro_vigente(r)
    finally:
        r.fechar()
    assert S.snapshot_config("real", cadastro=cad) == S.snapshot_config("real")


def test_vies_sem_cadastro_mantem_o_hash_de_hoje():
    assert S.snapshot_config("vies")["hash"] == HASH_VIES_SEM_CADASTRO
    assert S.snapshot_config("vies", cadastro=None) == S.snapshot_config("vies")
    assert "versao_cadastro" not in json.loads(S.snapshot_config("vies")["json"])


def test_vies_com_cadastro_usa_o_cadastro_e_a_versao(tmp_path):
    caminho = tmp_path / "vies.db"
    _cadastro(caminho, "D", "arquivar LA2")
    r = RepositorioSQLite(caminho)
    try:
        termos, conjuntos, versao = main._cadastro_vigente(r)
    finally:
        r.fechar()
    snap = S.snapshot_config("vies", cadastro=(termos, conjuntos, versao))
    d = json.loads(snap["json"])
    sem = json.loads(S.snapshot_config("vies")["json"])
    assert d["versao_cadastro"] == versao
    assert [t["id"] for t in d["termos"]] == [t.id for t in termos]
    assert list(d["conjuntos_literatura"]) == ["A", "B", "C", "D"]
    assert [t["id"] for t in d["conjuntos_literatura"]["D"]] == ["LD1", "LD2", "LD10"]
    assert d["banco"] == "vies"
    assert {k: v for k, v in d.items() if k not in ("termos", "conjuntos_literatura", "versao_cadastro")} == \
        {k: v for k, v in sem.items() if k not in ("termos", "conjuntos_literatura")}
    assert snap["hash"] != HASH_VIES_SEM_CADASTRO
    outra = S.snapshot_config("vies", cadastro=(termos, conjuntos, "000000000000"))
    assert outra["hash"] != snap["hash"]                                # só a versão mudou: o hash muda


def test_vies_com_a_carga_inicial_tambem_muda_o_hash(tmp_path):
    r = _carregado(tmp_path)
    try:
        cad = main._cadastro_vigente(r)
    finally:
        r.fechar()
    snap = S.snapshot_config("vies", cadastro=cad)
    assert snap["hash"] != HASH_VIES_SEM_CADASTRO
    assert json.loads(snap["json"])["versao_cadastro"] == cad[2]


# ---------------------------------------------------------------- 1.2 as execuções no vies

def test_parser_aceita_qualquer_letra_em_conjunto():
    """Os conjuntos criados depois no painel valem: o analisador não limita as letras."""
    a = main.construir_parser().parse_args(["buscar-literatura", "--banco", "vies", "--conjunto", "D", "Q"])
    assert a.conjunto == ["D", "Q"]
    acao = next(x for x in main.construir_parser()._subparsers._group_actions[0].choices["buscar-literatura"]._actions
                if "--conjunto" in x.option_strings)
    assert acao.choices is None


def test_literatura_busca_um_conjunto_criado_no_cadastro(ambiente, pedidos, monkeypatch):
    _cadastro(_vies(ambiente), "D")
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "D", "--limite", "5")
    vies = _vies(ambiente)
    run_id, status = _ultima_execucao(vies)
    assert status == "concluida"
    assert [p["json_body"]["query"] for p in pedidos["web"]] == [TEXTO_D["LD1"], TEXTO_D["LD2"], TEXTO_D["LD10"]]
    assert _alvos(vies) == ["LD1", "LD2", "LD10"]
    assert {g for (g,) in _consulta(vies, "SELECT DISTINCT conjunto FROM ocorrencias_web")} == {"D"}
    assert _consultas_gravadas(vies, run_id) == [(c, TEXTO_D[c]) for c in ("LD1", "LD2", "LD10")]


def test_literatura_usa_o_texto_do_cadastro_e_pula_o_arquivado(ambiente, pedidos, monkeypatch):
    _cadastro(_vies(ambiente), "texto LA1", "arquivar LA2")
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "5")
    vies = _vies(ambiente)
    assert [p["json_body"]["query"] for p in pedidos["web"]] == [
        "texto do cadastro para LA1", CONFIG_QUERY["LA3"], CONFIG_QUERY["LA4"], CONFIG_QUERY["LA5"]]
    assert _alvos(vies) == ["LA1", "LA3", "LA4", "LA5"]


def test_literatura_entrega_os_conjuntos_do_cadastro_na_ordem_dada(ambiente, monkeypatch, silencio):
    _cadastro(_vies(ambiente), "D", "arquivar LA2")
    vistos = []
    monkeypatch.setattr(busca_literatura, "executar", lambda *a, **k: vistos.append([(g, list(ts)) for g, ts in a[4]]))
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "D", "A", "D", "--limite", "1")
    d = [Termo(c, TEXTO_D[c], "pt", "conjunto_D") for c in ("LD1", "LD2", "LD10")]
    assert vistos == [[("D", d), ("A", [t for t in C.CONJUNTOS_LITERATURA["A"] if t.id != "LA2"])]]


def test_academico_sem_termos_busca_os_termos_vigentes(ambiente, pedidos, monkeypatch):
    _cadastro(_vies(ambiente), "D", "arquivar conjunto B", "arquivar LA2", "texto LA1")
    _cli(monkeypatch, "academico", "--banco", "vies", "--paginas", "1")
    vies = _vies(ambiente)
    ids = [t.id for t in CONFIG_TERMOS if t.id != "LA2" and not t.id.startswith("LB")] + ["LD1", "LD2", "LD10"]
    assert _alvos(vies) == ids
    assert [p["params"]["q"] for p in pedidos["scholar"]][0] == "texto do cadastro para LA1"
    run_id = _ultima_execucao(vies)[0]
    assert [c for c, _ in _consultas_gravadas(vies, run_id)] == ids


def test_academico_termos_segue_a_ordem_do_cadastro(ambiente, monkeypatch, silencio):
    _cadastro(_vies(ambiente), "D")
    vistos = []
    monkeypatch.setattr(busca_academica, "executar", lambda *a, **k: vistos.append([t.id for t in a[4]]))
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LD10", "LB1", "LD1", "LB1", "--paginas", "1")
    assert vistos == [["LB1", "LD1", "LD10"]]


RECUSAS_ESCOLHA = [
    pytest.param(("academico", "--termos", "ZZ9", "--paginas", "1"), (),
                 "--termos: ZZ9 não é termo do cadastro do banco vies.", id="termo-inexistente"),
    pytest.param(("academico", "--termos", "LA2", "--paginas", "1"), ("arquivar LA2",),
                 "--termos: LA2 não é termo do cadastro do banco vies.", id="termo-arquivado"),
    pytest.param(("academico", "--termos", "LB1", "--paginas", "1"), ("arquivar conjunto B",),
                 "--termos: LB1 não é termo do cadastro do banco vies.", id="termo-de-conjunto-arquivado"),
    pytest.param(("academico", "--termos", "LA1", "YY1", "ZZ9", "--paginas", "1"), (),
                 "--termos: YY1 não é termo do cadastro do banco vies.", id="primeiro-desconhecido-na-ordem-dada"),
    pytest.param(("academico", "--termos", "la1", "--paginas", "1"), (),
                 "--termos: la1 não é termo do cadastro do banco vies.", id="termo-em-minuscula"),
    pytest.param(("buscar-literatura", "--conjunto", "Z", "--limite", "1"), (),
                 "--conjunto: Z não é conjunto do cadastro do banco vies.", id="conjunto-inexistente"),
    pytest.param(("buscar-literatura", "--conjunto", "B", "--limite", "1"), ("arquivar conjunto B",),
                 "--conjunto: B não é conjunto do cadastro do banco vies.", id="conjunto-arquivado"),
    pytest.param(("buscar-literatura", "--conjunto", "C", "--limite", "1"), ("arquivar C inteiro",),
                 "--conjunto: C não é conjunto do cadastro do banco vies.", id="conjunto-sem-termo-ativo"),
    pytest.param(("buscar-literatura", "--conjunto", "a", "--limite", "1"), (),
                 "--conjunto: a não é conjunto do cadastro do banco vies.", id="conjunto-em-minuscula"),
    pytest.param(("buscar-literatura", "--conjunto", "A", "Q", "Z", "--limite", "1"), (),
                 "--conjunto: Q não é conjunto do cadastro do banco vies.", id="primeiro-conjunto-desconhecido"),
    pytest.param(("buscar-literatura", "--conjunto", "Z", "--limite", "1", "--consultas-livres", "texto livre novo"), (),
                 "--conjunto: Z não é conjunto do cadastro do banco vies.", id="conjunto-com-consultas-livres"),
    pytest.param(("academico", "--termos", "ZZ9", "--paginas", "1", "--consultas-livres", "texto livre novo"), (),
                 "--termos: ZZ9 não é termo do cadastro do banco vies.", id="termo-com-consultas-livres"),
]


@pytest.mark.parametrize("args, mudancas, mensagem", RECUSAS_ESCOLHA)
def test_escolha_fora_do_cadastro_e_recusada_sem_chamada_nem_execucao(args, mudancas, mensagem, ambiente, pedidos,
                                                                        monkeypatch):
    vies = _vies(ambiente)
    _cadastro(vies, *mudancas)
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1")     # uma execução válida antes
    antes = (_n_execucoes(vies), len(pedidos["scholar"]), len(pedidos["web"]),
             _consulta(vies, "SELECT COUNT(*) FROM termos_temporarios")[0][0])
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, args[0], "--banco", "vies", *args[1:])
    assert str(e.value) == mensagem
    assert (_n_execucoes(vies), len(pedidos["scholar"]), len(pedidos["web"]),
            _consulta(vies, "SELECT COUNT(*) FROM termos_temporarios")[0][0]) == antes


def test_recusa_de_escolha_num_banco_novo_nao_cria_execucao(ambiente, pedidos, monkeypatch):
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "Z", "--limite", "1")
    assert str(e.value) == "--conjunto: Z não é conjunto do cadastro do banco vies."
    assert _n_execucoes(_vies(ambiente)) == 0
    assert pedidos["web"] == []


# ---------------------------------------------------------------- 1.2.5 as consultas de cada execução

def test_academico_grava_as_consultas_com_as_livres_na_ordem_da_busca(ambiente, pedidos, monkeypatch):
    _cadastro(_vies(ambiente), "D")
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LD2", "LA1", "--paginas", "1",
         "--consultas-livres", "  policiamento preditivo ", TEXTO_D["LD1"].upper())
    vies = _vies(ambiente)
    run_id = _ultima_execucao(vies)[0]
    assert _consultas_gravadas(vies, run_id) == [("LA1", CONFIG_QUERY["LA1"]), ("LD2", TEXTO_D["LD2"]),
                                                 ("LX1", "policiamento preditivo"), ("LD1", TEXTO_D["LD1"])]
    assert _alvos(vies, run_id) == ["LA1", "LD2", "LX1", "LD1"]


def test_literatura_grava_as_consultas_com_as_livres_na_ordem_da_busca(ambiente, pedidos, monkeypatch):
    _cadastro(_vies(ambiente), "D", "arquivar LA2")
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "D", "A", "--limite", "20",
         "--consultas-livres", "texto livre novo", CONFIG_QUERY["LC3"])
    vies = _vies(ambiente)
    run_id = _ultima_execucao(vies)[0]
    esperado = ([(c, TEXTO_D[c]) for c in ("LD1", "LD2", "LD10")]
                + [(t.id, t.query) for t in C.CONJUNTOS_LITERATURA["A"] if t.id != "LA2"]
                + [("LX1", "texto livre novo"), ("LC3", CONFIG_QUERY["LC3"])])
    assert _consultas_gravadas(vies, run_id) == esperado
    assert _alvos(vies, run_id) == [c for c, _ in esperado]


def test_com_limite_grava_a_lista_inteira_da_execucao(ambiente, pedidos, monkeypatch):
    """O --limite corta as chamadas, não a lista: a execução grava todas as consultas que a busca recebe."""
    _cadastro(_vies(ambiente))
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "B", "--limite", "2")
    vies = _vies(ambiente)
    run_id = _ultima_execucao(vies)[0]
    assert _alvos(vies, run_id) == ["LB1", "LB2"]
    assert _consultas_gravadas(vies, run_id) == [(t.id, t.query) for t in C.CONJUNTOS_LITERATURA["B"]]


@pytest.mark.parametrize("cmd, etapa", [("academico", busca_academica), ("buscar-literatura", busca_literatura)])
def test_as_consultas_sao_gravadas_antes_da_primeira_busca(cmd, etapa, ambiente, monkeypatch, silencio):
    vistos = []

    def falso(repo, *a, **k):
        vistos.append(repo.consultas_da_execucao(a[2]))
    monkeypatch.setattr(etapa, "executar", falso)
    extra = ("--termos", "LA1", "--paginas", "1") if cmd == "academico" else ("--conjunto", "A", "--limite", "1")
    _cli(monkeypatch, cmd, "--banco", "vies", *extra, "--consultas-livres", "texto livre novo")
    primeiros = [("LA1", CONFIG_QUERY["LA1"])] if cmd == "academico" else [(t.id, t.query) for t in C.CONJUNTOS_LITERATURA["A"]]
    assert vistos == [primeiros + [("LX1", "texto livre novo")]]


def test_a_execucao_no_vies_grava_o_hash_do_cadastro(ambiente, pedidos, monkeypatch):
    vies = _vies(ambiente)
    _cadastro(vies, "D")
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "D", "--limite", "1")
    run_id = _ultima_execucao(vies)[0]
    (hash_gravado, json_gravado), = _consulta(vies, "SELECT config_hash, config_json FROM execucoes WHERE run_id=?", run_id)
    r = RepositorioSQLite(vies)
    try:
        cad = main._cadastro_vigente(r)
        versao = r.versao_cadastro()
    finally:
        r.fechar()
    assert json.loads(json_gravado)["versao_cadastro"] == versao
    with banco_escolhido("vies"):                                       # o caminho do banco entra no conteúdo
        assert hash_gravado == S.snapshot_config("vies", cadastro=cad)["hash"]


def test_a_primeira_execucao_num_banco_novo_faz_a_carga_inicial(ambiente, pedidos, monkeypatch):
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1")
    vies = _vies(ambiente)
    r = RepositorioSQLite(vies)
    try:
        termos, conjuntos = r.cadastro_termos()
        versao = r.versao_cadastro()
    finally:
        r.fechar()
    assert [t.id for t in termos] == [t.id for t in CONFIG_TERMOS] and [c.nome for c in conjuntos] == ["A", "B", "C"]
    (json_gravado,), = _consulta(vies, "SELECT config_json FROM execucoes")
    assert json.loads(json_gravado)["versao_cadastro"] == versao


# ---------------------------------------------------------------- D210: retomada

def test_execucao_anterior_ao_cadastro_nao_pode_ser_retomada(ambiente, pedidos, monkeypatch):
    vies = _vies(ambiente)
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1")
    run_id = _ultima_execucao(vies)[0]
    with banco_escolhido("vies"):
        antigo = S.snapshot_config("vies")                              # o hash de uma execução de antes do cadastro
    c = sqlite3.connect(vies)
    c.execute("UPDATE execucoes SET config_hash=?, config_json=?, status='interrompida' WHERE run_id=?",
              (antigo["hash"], antigo["json"], run_id))
    c.commit()
    c.close()
    n = len(pedidos["scholar"])
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1", "--retomar", run_id)
    assert str(e.value) == M_CONFIG_MUDOU
    assert len(pedidos["scholar"]) == n


def test_mudanca_no_cadastro_impede_a_retomada_e_sem_mudanca_ela_vale(ambiente, pedidos, monkeypatch):
    vies = _vies(ambiente)
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1")
    run_id = _ultima_execucao(vies)[0]
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "2", "--retomar", run_id)
    assert _alvos(vies, run_id) == ["LA1", "LA2"]
    c = sqlite3.connect(vies)
    c.execute("UPDATE termos_cadastro SET arquivado=1 WHERE codigo='LB5'")     # outro conjunto: o cadastro mudou
    c.commit()
    c.close()
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "3", "--retomar", run_id)
    assert str(e.value) == M_CONFIG_MUDOU
    assert _alvos(vies, run_id) == ["LA1", "LA2"]


# ---------------------------------------------------------------- consultas livres contra o cadastro vigente

def test_texto_antigo_da_configuracao_deixa_de_ser_termo_escolhido(ambiente, pedidos, monkeypatch):
    """Com o texto de LA1 trocado no cadastro, o texto antigo de config/consultas.py é uma consulta livre nova (LX1)."""
    _cadastro(_vies(ambiente), "texto LA1")
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1",
         "--consultas-livres", CONFIG_QUERY["LA1"])
    vies = _vies(ambiente)
    assert _alvos(vies) == ["LA1", "LX1"]
    assert [p["params"]["q"] for p in pedidos["scholar"]] == ["texto do cadastro para LA1", CONFIG_QUERY["LA1"]]


def test_livre_igual_a_termo_de_conjunto_novo_usa_o_codigo_do_cadastro(ambiente, pedidos, monkeypatch):
    _cadastro(_vies(ambiente), "D")
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "6",
         "--consultas-livres", TEXTO_D["LD2"].upper())
    vies = _vies(ambiente)
    assert _alvos(vies)[-1] == "LD2"
    assert _consulta(vies, "SELECT COUNT(*) FROM termos_temporarios") == [(0,)]


def test_livre_igual_a_termo_arquivado_vira_consulta_livre(ambiente, pedidos, monkeypatch):
    _cadastro(_vies(ambiente), "arquivar LA2")
    _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1",
         "--consultas-livres", CONFIG_QUERY["LA2"])
    vies = _vies(ambiente)
    assert _alvos(vies) == ["LA1", "LX1"]
    assert [(c, t) for c, t in _consulta(vies, "SELECT codigo, texto FROM termos_temporarios")] == [("LX1", CONFIG_QUERY["LA2"])]


# ---------------------------------------------------------------- 1.4 estimativa e validação dos pedidos pagos

def test_execucao_segue_o_leitor_do_cadastro(ambiente, monkeypatch, silencio):
    x = [Termo(f"X{i}", f"texto {i}", "pt", "conjunto_X") for i in (1, 2)]
    monkeypatch.setattr(main, "_cadastro_vigente", lambda repo: (x, {"X": tuple(x)}, "versaofalsa1"))
    vistos = []
    monkeypatch.setattr(busca_literatura, "executar", lambda *a, **k: vistos.append([(g, list(ts)) for g, ts in a[4]]))
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "X", "--limite", "1")
    assert vistos == [[("X", x)]]
    (json_gravado,), = _consulta(_vies(ambiente), "SELECT config_json FROM execucoes")
    assert json.loads(json_gravado)["versao_cadastro"] == "versaofalsa1"


# ---------------------------------------------------------------- consultas livres: a conferência vai para depois da leitura

def test_livre_igual_ao_texto_do_cadastro_e_recusada_sem_execucao(ambiente, pedidos, monkeypatch):
    vies = _vies(ambiente)
    _cadastro(vies, "texto LA1")
    for cmd, extra in (("academico", ("--paginas", "1")), ("buscar-literatura", ("--conjunto", "A", "--limite", "1"))):
        with pytest.raises(SystemExit) as e:
            _cli(monkeypatch, cmd, "--banco", "vies", *extra, "--consultas-livres", "Texto do cadastro para LA1")
        assert str(e.value) == "--consultas-livres: Texto do cadastro para LA1 já está entre os termos escolhidos."
    assert _n_execucoes(vies) == 0 and pedidos == {"scholar": [], "web": []}
    assert _consulta(vies, "SELECT COUNT(*) FROM termos_temporarios") == [(0,)]


def test_livre_igual_a_termo_vigente_num_banco_novo_e_recusada_depois_da_carga(ambiente, pedidos, monkeypatch):
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "academico", "--banco", "vies", "--paginas", "1", "--consultas-livres",
             " " + CONFIG_QUERY["LB3"].upper())
    assert str(e.value) == f"--consultas-livres: {CONFIG_QUERY['LB3'].upper()} já está entre os termos escolhidos."
    vies = _vies(ambiente)
    assert vies.exists()                                                # a conferência vem depois da carga inicial
    assert _n_execucoes(vies) == 0 and pedidos["scholar"] == []
    assert len(_consulta(vies, "SELECT codigo FROM termos_cadastro")) == len(CONFIG_TERMOS)    # a carga inicial fica


def test_recusa_de_termo_vem_antes_da_conferencia_das_livres(ambiente, pedidos, monkeypatch):
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "ZZ9", "LA1", "--paginas", "1",
             "--consultas-livres", CONFIG_QUERY["LA1"])
    assert str(e.value) == "--termos: ZZ9 não é termo do cadastro do banco vies."


def test_conferencias_anteriores_das_livres_continuam_antes_de_abrir_o_banco(ambiente, monkeypatch):
    class SemBanco(main.Fabrica):
        @property
        def repo(self):
            pytest.fail("a recusa não pode abrir o banco")
    monkeypatch.setattr(main, "Fabrica", SemBanco)
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "academico", "--banco", "vies", "--paginas", "1", "--consultas-livres", "a", "A")
    assert str(e.value) == "--consultas-livres: consulta repetida: A"


# ---------------------------------------------------------------- só academico e buscar-literatura usam o cadastro

def test_busca_web_no_vies_nao_carrega_o_cadastro(ambiente, monkeypatch, silencio):
    monkeypatch.setattr(RepositorioSQLite, "garantir_cadastro", lambda *a, **k: pytest.fail("busca-web não usa o cadastro"))
    from aplicacao import busca_web
    monkeypatch.setattr(busca_web, "executar", lambda *a, **k: None)
    _cli(monkeypatch, "busca-web", "--banco", "vies", "--ufs", "PI", "--limite", "1")
    (j,), = _consulta(_vies(ambiente), "SELECT config_json FROM execucoes")
    assert "versao_cadastro" not in json.loads(j)


# ---------------------------------------------------------------- 1.5 pedido pago: continua na configuração

def test_pedido_pago_continua_na_configuracao(ambiente, monkeypatch):
    """Até a página paga ler o cadastro, a validação e a estimativa usam config/consultas.py: um conjunto criado no
    cadastro ainda é recusado no pedido, e nada é lido do banco."""
    _cadastro(_vies(ambiente), "D", "arquivar LA2")
    monkeypatch.setattr(main, "Fabrica", lambda *a, **k: pytest.fail("o pedido não abre o banco"))
    monkeypatch.setattr(main, "_cadastro_vigente", lambda repo: pytest.fail("o pedido não lê o cadastro"))
    with banco_escolhido("vies"):
        with pytest.raises(ValueError):
            main.validar_argumentos_do_pedido(["buscar-literatura", "--banco", "vies", "--conjunto", "D"])
        assert main.estimativa_do_pedido(["buscar-literatura", "--banco", "vies", "--conjunto", "A"]).chamadas_maximas == 5
        assert main.estimativa_do_pedido(["academico", "--banco", "vies", "--paginas", "1"]).chamadas_maximas == len(CONFIG_TERMOS)


# ---------------------------------------------------------------- leitura consistente, trava, termo ativo, outros comandos e valores gravados

M_MUDOU = "O cadastro de termos do banco vies mudou durante a leitura; rode o comando de novo."
M_SEM_ATIVO = "O cadastro de termos do banco vies não tem termo ativo."
M_GUARDA_REAL = "buscar-literatura grava no banco vies: use --banco vies (ou --simulado para testar sem custo)."
M_VIES_SIMULADO = "--banco vies não vale com --simulado nem com --demo."


def _proibir_cadastro(monkeypatch):
    monkeypatch.setattr(RepositorioSQLite, "garantir_cadastro", lambda *a, **k: pytest.fail("não pode carregar o cadastro"))
    monkeypatch.setattr(main, "_cadastro_vigente", lambda *a, **k: pytest.fail("não pode ler o cadastro"))


def test_p1_cadastro_que_muda_entre_as_duas_leituras_e_recusado(ambiente, pedidos, monkeypatch):
    vies = _vies(ambiente)
    _cadastro(vies)
    original = RepositorioSQLite.cadastro_termos
    leituras = []

    def muda_depois_da_primeira(self):
        r = original(self)
        leituras.append(1)
        if len(leituras) == 1:                                          # outra pessoa arquiva um termo entre as leituras
            self.conn.execute("UPDATE termos_cadastro SET arquivado=1 WHERE codigo='LA5'")
            self.conn.commit()
        return r
    monkeypatch.setattr(RepositorioSQLite, "cadastro_termos", muda_depois_da_primeira)
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1")
    assert str(e.value) == M_MUDOU
    assert leituras == [1, 1]
    assert _n_execucoes(vies) == 0 and pedidos["web"] == []


def test_p1_o_valor_usado_e_o_da_segunda_leitura(tmp_path, monkeypatch):
    r = _carregado(tmp_path)
    try:
        original = RepositorioSQLite.cadastro_termos
        lidos = []
        monkeypatch.setattr(RepositorioSQLite, "cadastro_termos", lambda self: lidos.append(original(self)) or lidos[-1])
        termos, _, _ = main._cadastro_vigente(r)
    finally:
        r.fechar()
    assert len(lidos) == 2 and lidos[0] == lidos[1] and lidos[0] is not lidos[1]
    assert [t.id for t in termos] == [t.id for t in lidos[1][0]]


@pytest.mark.parametrize("cmd, extra", [("academico", ("--termos", "LA1", "--paginas", "1")),
                                        ("buscar-literatura", ("--conjunto", "A", "--limite", "1"))])
def test_p2_carga_leituras_e_inicio_sob_a_trava(cmd, extra, ambiente, monkeypatch, silencio):
    import contextlib
    estado = {"travado": False}
    eventos = []

    @contextlib.contextmanager
    def trava(self):
        estado["travado"] = True
        try:
            yield
        finally:
            estado["travado"] = False
    monkeypatch.setattr(RepositorioSQLite, "trava_de_coleta", trava)
    for nome in ("garantir_cadastro", "cadastro_termos", "iniciar_execucao"):
        original = getattr(RepositorioSQLite, nome)

        def espiao(self, *a, _o=original, _n=nome, **k):
            eventos.append((_n, estado["travado"]))
            return _o(self, *a, **k)
        monkeypatch.setattr(RepositorioSQLite, nome, espiao)
    monkeypatch.setattr(busca_academica, "executar", lambda *a, **k: None)
    monkeypatch.setattr(busca_literatura, "executar", lambda *a, **k: None)
    _cli(monkeypatch, cmd, "--banco", "vies", *extra)
    assert eventos == [("garantir_cadastro", True), ("cadastro_termos", True), ("cadastro_termos", True),
                       ("iniciar_execucao", True)]


SEM_ATIVO = [
    pytest.param("termos", ("academico", "--paginas", "1"), id="academico-sem-termos"),
    pytest.param("termos", ("academico", "--termos", "LA1", "--paginas", "1"), id="academico-com-termos"),
    pytest.param("termos", ("buscar-literatura", "--conjunto", "A", "--limite", "1"), id="literatura"),
    pytest.param("termos", ("buscar-literatura", "--conjunto", "A", "--limite", "1", "--consultas-livres", "texto livre"),
                 id="literatura-com-livres"),
    pytest.param("conjuntos", ("academico", "--paginas", "1"), id="todos-os-conjuntos-arquivados"),
]


@pytest.mark.parametrize("arquivar, args", SEM_ATIVO)
def test_p3_cadastro_sem_termo_ativo_e_recusado(arquivar, args, ambiente, pedidos, monkeypatch):
    vies = _vies(ambiente)
    _cadastro(vies)
    c = sqlite3.connect(vies)
    c.execute("UPDATE termos_cadastro SET arquivado=1" if arquivar == "termos" else "UPDATE conjuntos_termos SET arquivado=1")
    c.commit()
    c.close()
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, args[0], "--banco", "vies", *args[1:])
    assert str(e.value) == M_SEM_ATIVO
    assert _n_execucoes(vies) == 0 and pedidos == {"scholar": [], "web": []}
    assert _consulta(vies, "SELECT COUNT(*) FROM termos_temporarios") == [(0,)]


def test_p4_banco_real_sem_simulado_mantem_a_guarda_da_literatura(ambiente, monkeypatch, silencio):
    _proibir_cadastro(monkeypatch)
    for args in (("--conjunto", "D"), ("--conjunto", "A", "Z"), ("--conjunto", "A")):
        with pytest.raises(SystemExit) as e:
            _cli(monkeypatch, "buscar-literatura", *args, "--limite", "1")
        assert str(e.value) == M_GUARDA_REAL
    assert not (ambiente / "data" / "busca.db").exists()


@pytest.mark.parametrize("args", [("buscar-literatura", "--conjunto", "D", "--limite", "1"),
                                  ("buscar-literatura", "--conjunto", "A", "--limite", "1"),
                                  ("academico", "--termos", "ZZ9", "--paginas", "1")])
def test_p5_simulado_com_banco_vies_mantem_a_recusa_e_nao_le_o_cadastro(args, ambiente, monkeypatch, silencio):
    _proibir_cadastro(monkeypatch)
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, args[0], "--simulado", "--banco", "vies", *args[1:])
    assert str(e.value) == M_VIES_SIMULADO
    assert not _vies(ambiente).exists()


@pytest.mark.parametrize("args", [("baixar", "--de", "20261201_000000_abcdef", "--limite", "1"),
                                  ("classificar", "--de", "20261201_000000_abcdef", "--limite", "1"),
                                  ("baixar", "--limite", "1"), ("classificar", "--limite", "1")])
def test_p6_baixar_e_classificar_no_vies_nao_usam_o_cadastro(args, ambiente, monkeypatch, silencio):
    _cadastro(_vies(ambiente))
    _proibir_cadastro(monkeypatch)
    try:
        _cli(monkeypatch, args[0], "--banco", "vies", *args[1:])
    except SystemExit:
        pass                                                            # o resultado do comando não importa aqui


VALORES_INVALIDOS = [
    # (tabela, coluna, linha, mensagem)
    pytest.param("termos_cadastro", "texto", "codigo='LA2'", "no termo LA2", id="termo-texto"),
    pytest.param("termos_cadastro", "idioma", "codigo='LA2'", "no termo LA2", id="termo-idioma"),
    pytest.param("termos_cadastro", "grupo", "codigo='LB1'", "no termo LB1", id="termo-grupo"),
    pytest.param("termos_cadastro", "pai", "codigo='LC5'", "no termo LC5", id="termo-pai"),
    pytest.param("termos_cadastro", "variante", "codigo='LA1'", "no termo LA1", id="termo-variante"),
    pytest.param("conjuntos_termos", "descricao", "nome='B'", "no conjunto B", id="conjunto-descricao"),
    pytest.param("termos_cadastro", "texto", "codigo='LA2' AND 0", None, id="nada-invalido"),
]


@pytest.mark.parametrize("tabela, coluna, onde, trecho", VALORES_INVALIDOS)
def test_p7_valor_gravado_que_nao_e_texto_e_recusado(tabela, coluna, onde, trecho, ambiente, pedidos, monkeypatch):
    """O SQLite guarda qualquer tipo em qualquer coluna: um BLOB lido de volta não é texto. A execução para com a mensagem
    exata, antes de criar a execução, e nunca com um erro sem formato."""
    vies = _vies(ambiente)
    _cadastro(vies)
    c = sqlite3.connect(vies)                                           # sem as chaves estrangeiras do repositório
    c.execute(f"UPDATE {tabela} SET {coluna}=x'5800' WHERE {onde}")
    c.commit()
    c.close()
    if trecho is None:                                                  # o mesmo comando, sem valor inválido, roda
        _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1")
        assert _n_execucoes(vies) == 1
        return
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1")
    assert str(e.value) == f"O cadastro de termos do banco vies tem um valor inválido {trecho}; corrija pelo painel."
    assert _n_execucoes(vies) == 0 and pedidos["scholar"] == []


@pytest.mark.parametrize("tabela, coluna, onde", [("termos_cadastro", "codigo", "codigo='LA2'"),
                                                  ("termos_cadastro", "conjunto", "codigo='LA2'"),
                                                  ("conjuntos_termos", "nome", "nome='B'")])
def test_p7_codigo_ou_conjunto_que_nao_e_texto_nunca_da_erro_sem_formato(tabela, coluna, onde, ambiente, pedidos, monkeypatch):
    """Um código ou conjunto BLOB quebra a ordenação dentro do repositório (`cadastro_termos`), antes de o comando ver o
    termo: a execução para com a mensagem geral, sem criar a execução."""
    vies = _vies(ambiente)
    _cadastro(vies)
    c = sqlite3.connect(vies)
    c.execute(f"UPDATE {tabela} SET {coluna}=x'5800' WHERE {onde}")
    c.commit()
    c.close()
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1")
    assert str(e.value) == "O cadastro de termos do banco vies tem um valor inválido; corrija pelo painel."
    assert _n_execucoes(vies) == 0 and pedidos["scholar"] == []


# ---------------------------------------------------------------- o banco real não muda (D207)

def test_simulado_no_banco_real_nao_mexe_no_cadastro(ambiente, monkeypatch, silencio):
    _cli(monkeypatch, "academico", "--simulado", "--termos", "T01", "TXX", "--paginas", "1")   # desconhecido ignorado
    sim = ambiente / "data" / "simulado.db"
    assert _consulta(sim, "SELECT COUNT(*) FROM termos_cadastro") == [(0,)]
    assert _consulta(sim, "SELECT COUNT(*) FROM execucao_consultas") == [(0,)]
    (h, j), = _consulta(sim, "SELECT config_hash, config_json FROM execucoes")
    assert h == S.snapshot_config("real")["hash"] and "versao_cadastro" not in json.loads(j)
    assert _alvos(sim) == ["T01"]


def test_simulado_de_literatura_recusa_conjunto_fora_da_configuracao(ambiente, monkeypatch, silencio):
    with pytest.raises(SystemExit) as e:
        _cli(monkeypatch, "buscar-literatura", "--simulado", "--conjunto", "A", "D", "--limite", "1")
    assert str(e.value) == "--conjunto: D não é conjunto de config/consultas.py."
    assert not (ambiente / "data" / "simulado.db").exists()


@pytest.mark.postgres
def test_no_postgres_o_leitor_do_cadastro_e_o_mesmo(pg_url, tmp_path):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    from adaptadores.repositorio_postgres import RepositorioPostgres
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        r = RepositorioPostgres(pool, CX.chaves_do_banco(pool))
        r.garantir_cadastro(C.CONJUNTOS_LITERATURA, AGORA)
        r.conn.execute("UPDATE termos_cadastro SET arquivado=1 WHERE codigo='LA2'")
        r.conn.commit()
        cheio_pg = main._cadastro_vigente(r)
    finally:
        pool.close()
    caminho = tmp_path / "vies.db"
    _cadastro(caminho, "arquivar LA2")
    s = RepositorioSQLite(caminho)
    try:
        assert cheio_pg == main._cadastro_vigente(s)
    finally:
        s.fechar()
