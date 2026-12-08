"""Download das páginas (`baixar`) e classificação das páginas (`classificar`) pela página Nova execução do banco `vies`: os
dois cartões logo depois do da busca, download e classificação por UF, cada um com a lista das execuções concluídas que
servem de entrada (`--de`), lida do banco numa consulta só; a leitura do formulário pelo contrato único da busca estadual,
o teto obrigatório da classificação, a recusa de uma entrada que não está na lista e o leitor único das caixas de
verdadeiro ou falso, o mesmo da triagem."""
import json
import re
import sqlite3
from types import SimpleNamespace

import pytest
from starlette.datastructures import FormData

import main
from adaptadores import leitura_sqlite as L
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import execucao_paga as EP
from dominio import parametros_coleta as PC
from painel import formatacao as fmt
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import CODIGO, T_FORMULARIO_INVALIDO, _csrf, _estimativa, _pedidos, _postar, _recusado, _texto
from test_formulario_estadual_painel import ESTADUAL, M_LIMITE_OBRIGATORIO, M_UFS_OBRIGATORIO
from test_cartao_pipeline_uf import CARTAO_BUSCA_WEB_COM_CONCESSAO, CARTAO_BUSCA_WEB_SEM_CONCESSAO, TRIAGEM
from test_nova_execucao_situacao import _exec, _limpar

URL = "/nova-execucao"
H2_WEB = "<h2>Busca estadual na web</h2>"
H2_PIPE = "<h2>Busca, download e classificação por UF</h2>"
H2_BAIXAR = "<h2>Download das páginas</h2>"
H2_CLASS = "<h2>Classificação das páginas</h2>"
LEG_BAIXAR = "Execuções de entrada (buscas estaduais concluídas; marque ao menos uma)"
LEG_CLASS = "Execuções de entrada (downloads concluídos; marque ao menos uma)"
VAZIO = '<p class="vazio">Nenhuma execução concluída serve de entrada para esta etapa.</p>'
M_MAX_CUSTO_OBRIGATORIO = "--max-custo é obrigatório"
M_MAX_CUSTO = f"--max-custo precisa ser um número maior que 0 e no máximo {EP.MAX_VALOR_USD}"
M_DE_OBRIGATORIO = "--de é obrigatório: informe a execução que contém a entrada"
ENTRADA_BAIXAR = ("busca-web", "pipeline-uf")
ENTRADA_CLASS = ("baixar", "pipeline-uf")


def M_DE(run_id):
    return f"--de: {run_id} não é uma execução concluída que sirva de entrada"


# As execuções da página: (run_id, comando, status, iniciada, terminada).
W1 = "20261205_101500_a1b2c3"      # busca-web concluída: entrada do download
P1 = "20261204_080000_d4e5f6"      # pipeline-uf concluída: entrada dos dois
B1 = "20261205_120000_0a0b0c"      # baixar concluída: entrada da classificação
C1 = "20261206_100000_333333"      # classificar concluída: entrada de nenhum dos dois
S1 = "20261206_080000_111111"      # busca-web simulada
X1 = "20261206_090000_222222"      # busca-web em andamento
F1 = "20261206_070000_444444"      # busca-web que falhou
U1 = "20260101_000000_abcdef"      # não existe no banco
EXECUCOES = (
    (P1, "pipeline-uf", "concluida", "2026-12-04T08:00:00+00:00", "2026-12-04T09:00:00+00:00"),
    (C1, "classificar", "concluida", "2026-12-06T10:00:00+00:00", "2026-12-06T10:30:00+00:00"),
    (W1, "busca-web", "concluida", "2026-12-05T10:15:00+00:00", "2026-12-05T10:20:00+00:00"),
    (S1, "busca-web [simulado]", "concluida", "2026-12-06T08:00:00+00:00", "2026-12-06T08:05:00+00:00"),
    (B1, "baixar", "concluida", "2026-12-05T12:00:00+00:00", "2026-12-05T12:30:00+00:00"),
    (X1, "busca-web", "em_andamento", "2026-12-06T09:00:00+00:00", None),
    (F1, "busca-web", "falhou", "2026-12-06T07:00:00+00:00", "2026-12-06T07:10:00+00:00"),
)
FIM = {e[0]: e[4] for e in EXECUCOES}
CMD = {e[0]: e[1] for e in EXECUCOES}

# O cartão da busca, download e classificação por UF exatamente como a página o mostrava antes dos cartões novos.
_CAUDA_WEB = 5


def _cartao_pipeline(web, d):
    linhas = web.split("\n")
    corpo = linhas[:-(_CAUDA_WEB + 1)]
    corpo[1] = "  " + H2_PIPE
    corpo[4] = '    <input type="hidden" name="comando" value="pipeline-uf">'
    return "\n".join(corpo + [
        '    <div class="ep-grade">',
        f'      <div class="ep-entrada"><label for="pu-limite">Máximo de itens por etapa</label> <input type="number" name="limite" min="1" required id="pu-limite" aria-describedby="pu-limite-ajuda"{d}> <p class="ep-ajuda" id="pu-limite-ajuda">Obrigatório.</p></div>',
        f'      <div class="ep-entrada"><label for="pu-custo">Teto de custo da classificação (US$)</label> <input type="text" name="max_custo" inputmode="decimal" required id="pu-custo" aria-describedby="pu-custo-ajuda"{d}> <p class="ep-ajuda" id="pu-custo-ajuda">Obrigatório.</p></div>',
        '    </div>',
        f'    <div class="ep-acoes"><button type="submit" class="botao"{d}>Ver a prévia da busca com download e classificação</button></div>',
        "  </form>",
        "</section>",
    ])


CARTAO_PIPELINE_COM_CONCESSAO = _cartao_pipeline(CARTAO_BUSCA_WEB_COM_CONCESSAO, "")
CARTAO_PIPELINE_SEM_CONCESSAO = _cartao_pipeline(CARTAO_BUSCA_WEB_SEM_CONCESSAO, " disabled")


def _ler():
    assert hasattr(LeituraPainelSQLite, "execucoes_de_entrada"), "falta a leitura das execuções de entrada"
    return LeituraPainelSQLite.execucoes_de_entrada


def _secao(t, h2):
    """A seção `<section class="cartao ep-cartao">` (com ` ep-bloqueado` sem concessão) cujo título é `h2`, de `<section`
    até o `</section>` dela."""
    m = re.search(r'<section class="cartao ep-cartao(?: ep-bloqueado)?">\s*' + re.escape(h2), t)
    assert m, h2
    return t[m.start():t.index("</section>", m.start()) + len("</section>")]


def _junto(s):
    """Sem os espaços entre marcações (a quebra de linha e o recuo do modelo não fazem parte do contrato)."""
    return re.sub(r">\s+<", "><", s)


def _fieldsets(secao):
    return re.findall(r'<fieldset class="ep-opcoes"(?: data-escolha)?>.*?</fieldset>', _junto(secao), re.S)


def _controles(secao):
    return re.findall(r"<(?:input|button)\b[^>]*>", secao)


def _rotulo_de(run_id, d=""):
    texto = f'{CMD[run_id]} · terminada em <span class="ep-quando">{fmt.data_hora(FIM[run_id])}</span>'
    return (f'<label class="ep-opcao"><input type="checkbox" name="de" value="{run_id}"{d}><span class="ep-opcao-corpo">'
            f'<span class="ep-termo">{run_id}</span><span>{texto}</span></span></label>')


def _campo_de(legenda, runs, d=""):
    return f'<fieldset class="ep-opcoes"><legend>{legenda}</legend>' + "".join(_rotulo_de(r, d) for r in runs) + "</fieldset>"


def _l_limite(campo_id, texto, d=""):
    """O campo do máximo, sem os espaços entre marcações (como `_junto`)."""
    return (f'<div class="ep-entrada"><label for="{campo_id}">{texto}</label><input type="number" name="limite" min="1" required '
            f'id="{campo_id}" aria-describedby="{campo_id}-ajuda"{d}><p class="ep-ajuda" id="{campo_id}-ajuda">Obrigatório.</p></div>')


def _l_teto(d=""):
    return ('<div class="ep-entrada"><label for="cl-custo">Teto de custo da classificação (US$)</label><input type="text" '
            f'name="max_custo" inputmode="decimal" required id="cl-custo" aria-describedby="cl-custo-ajuda"{d}>'
            '<p class="ep-ajuda" id="cl-custo-ajuda">Obrigatório.</p></div>')


def _l_grade(*campos):
    return '<div class="ep-grade">' + "".join(campos) + "</div>"


def _l_caixa(nome, texto, d=""):
    return f'<label class="ep-opcao"><input type="checkbox" name="{nome}" value="1"{d}><span>{texto}</span></label>'


T_SO_SEM_PAGINA = "Pular as URLs que já têm página com texto em alguma execução"
T_SO_NAO_CLASS = "Pular os pares já classificados com o mesmo prompt e o mesmo classificador"


def _botao(texto, d=""):
    """Os botões do cartão, sem os espaços entre marcações (como `_junto`): a prévia e, logo depois, o que seria feito (a
    listagem sem custo)."""
    return (f'<div class="ep-acoes"><button type="submit" class="botao"{d}>{texto}</button>'
            f'<button type="submit" class="botao secundario" formaction="/nova-execucao/listagem" formnovalidate{d}>'
            'Ver o que seria feito</button></div>')


B_LISTAGEM = '<button type="submit" class="botao secundario" formaction="/nova-execucao/listagem" formnovalidate>'


def _pecas_baixar(csrf, runs, d=""):
    return ['<form method="post" action="/nova-execucao">', f'<input type="hidden" name="csrf" value="{csrf}">',
            '<input type="hidden" name="comando" value="baixar">',
            _campo_de(LEG_BAIXAR, runs, d) if runs else VAZIO, None,
            _l_grade(_l_limite("bx-limite", "Máximo de URLs", d)), _l_caixa("so_sem_pagina", T_SO_SEM_PAGINA, d),
            _botao("Ver a prévia do download", d), "</form>"]


def _pecas_class(csrf, runs, d=""):
    return ['<form method="post" action="/nova-execucao">', f'<input type="hidden" name="csrf" value="{csrf}">',
            '<input type="hidden" name="comando" value="classificar">',
            _campo_de(LEG_CLASS, runs, d) if runs else VAZIO, None,
            _l_grade(_l_limite("cl-limite", "Máximo de classificações", d), _l_teto(d)), _l_caixa("so_nao_classificadas", T_SO_NAO_CLASS, d),
            _botao("Ver a prévia da classificação", d), "</form>"]


def _confere_cartao(t, h2, pecas):
    """As peças aparecem uma vez cada, nesta ordem; `None` é o fieldset das UFs, igual ao da busca estadual na web."""
    sec = _junto(_secao(t, h2))
    ufs = _fieldsets(_secao(t, H2_WEB))[0]
    pecas = [ufs if p is None else p for p in pecas]
    posicoes = [sec.find(p) for p in pecas]
    assert -1 not in posicoes and posicoes == sorted(posicoes), list(zip(pecas, posicoes))
    for p in pecas:
        assert sec.count(p) == 1, p
    return sec


def _banco_da_pagina(copia, execucoes=EXECUCOES):
    _limpar(copia)
    for run_id, comando, status, ini, fim in execucoes:
        _exec(copia, run_id, comando, status, ini, fim)


def _pagina(demo, tmp_path, estimar=None, concessao=True, triagem=TRIAGEM, estadual=ESTADUAL, execucoes=EXECUCOES):
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=estimar, estadual=estadual, triagem=triagem)
    _banco_da_pagina(copia, execucoes)
    if concessao:
        _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return cli, contas, ids, copia


def _estaduais(cli):
    """A aba Busca de cada tipo estadual (busca na web, com download e classificação, download e classificação), uma página
    por tipo, na ordem dos cartões, juntas num texto só."""
    rs = [cli.get(f"{URL}?aba=busca&tipo={t}") for t in ("busca-web", "pipeline-uf", "baixar", "classificar")]
    assert [r.status_code for r in rs] == [200] * 4
    return "".join(r.text for r in rs)


@pytest.fixture
def pag(demo, tmp_path, monkeypatch):
    vistos = []

    def estimar(argumentos):
        """Confere os argumentos pela regra única do pedido pago (como a estimativa real) e devolve um valor fixo."""
        vistos.append(list(argumentos))
        main.validar_argumentos_do_pedido(list(argumentos))
        return _estimativa(chamadas=3, custo=0.015)
    cli, contas, ids, copia = _pagina(demo, tmp_path, estimar=estimar)
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    return SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, vistos=vistos)


def _espiar_leitura(monkeypatch):
    original = _ler()
    chamadas = []

    def espia(self, comandos):
        chamadas.append(tuple(comandos))
        return original(self, comandos)
    monkeypatch.setattr(LeituraPainelSQLite, "execucoes_de_entrada", espia)
    return chamadas


# ---------------------------------------------------------------- leitura

def _banco_leitura(tmp_path, linhas):
    caminho = tmp_path / "b.db"
    RepositorioSQLite(caminho).conn.close()
    c = sqlite3.connect(caminho)
    try:
        for run_id, comando, status, fim in linhas:
            c.execute("INSERT INTO execucoes (run_id, iniciado_em, finalizado_em, comando, config_hash, config_json, status) "
                      "VALUES (?, ?, ?, ?, 'h', '{}', ?)", (run_id, "2026-12-01T00:00:00+00:00", fim, comando, status))
        c.commit()
    finally:
        c.close()
    return caminho


# Inseridas fora da ordem esperada: R_B e R_A têm a mesma hora de término e R_B é inserida antes de R_A; o desempate pelo
# run_id decrescente põe R_A primeiro (quem não desempata ou desempata em ordem crescente erra). A mais nova (R_N) vem por último.
R_A = "20261205_100000_aaaaaa"
R_B = "20261205_090000_bbbbbb"
R_C = "20261204_100000_cccccc"
R_N = "20261206_100000_eeeeee"
R_D = "20261206_110000_dddddd"
LINHAS_LEITURA = [
    (R_C, "busca-web", "concluida", "2026-12-04T10:30:00+00:00"),
    (R_B, "pipeline-uf", "concluida", "2026-12-05T10:30:00+00:00"),
    (R_A, "busca-web", "concluida", "2026-12-05T10:30:00+00:00"),
    (R_D, "baixar", "concluida", "2026-12-06T11:30:00+00:00"),
    ("20261206_120000_000001", "busca-web [simulado]", "concluida", "2026-12-06T12:30:00+00:00"),
    ("20261206_120000_000002", "busca-web", "em_andamento", None),
    ("20261206_120000_000003", "busca-web", "falhou", "2026-12-06T12:40:00+00:00"),
    ("20261206_120000_000004", "busca-web", "interrompida", "2026-12-06T12:50:00+00:00"),
    ("20261206_120000_000005", "Busca-web", "concluida", "2026-12-06T12:55:00+00:00"),
    ("20261206_120000_000006", "busca-web ", "concluida", "2026-12-06T12:56:00+00:00"),
    ("20261206_120000_000007", "busca", "concluida", "2026-12-06T12:57:00+00:00"),
    ("20261206_120000_000008", "classificar", "concluida", "2026-12-06T12:58:00+00:00"),
    (R_N, "busca-web", "concluida", "2026-12-06T10:30:00+00:00"),
]


def _ids(lista):
    return [e["run_id"] for e in lista]


def test_leitura_so_as_concluidas_do_comando_exato_da_mais_nova_para_a_mais_velha(tmp_path):
    lt = LeituraPainelSQLite(_banco_leitura(tmp_path, LINHAS_LEITURA))
    ler = _ler()
    assert _ids(ler(lt, ENTRADA_BAIXAR)) == [R_N, R_A, R_B, R_C]
    assert _ids(ler(lt, ENTRADA_CLASS)) == [R_D, R_B]
    assert _ids(ler(lt, ("busca-web",))) == [R_N, R_A, R_C]
    assert ler(lt, ("matriz-preencher",)) == []


def test_leitura_devolve_as_tres_chaves(tmp_path):
    lt = LeituraPainelSQLite(_banco_leitura(tmp_path, LINHAS_LEITURA))
    assert _ler()(lt, ("baixar",)) == [{"run_id": R_D, "comando": "baixar", "finalizado_em": "2026-12-06T11:30:00+00:00"}]
    for e in _ler()(lt, ENTRADA_BAIXAR):
        assert list(e) == ["run_id", "comando", "finalizado_em"] and type(e) is dict


def test_leitura_no_maximo_20(tmp_path):
    linhas = [(f"20261101_0000{i:02d}_aaaa{i:02d}", "busca-web", "concluida", f"2026-11-01T00:00:{i:02d}+00:00")
              for i in range(25)]
    lt = LeituraPainelSQLite(_banco_leitura(tmp_path, linhas))
    assert L.MAX_EXECUCOES_DE_ENTRADA == 20
    assert _ids(_ler()(lt, ENTRADA_BAIXAR)) == [f"20261101_0000{i:02d}_aaaa{i:02d}" for i in range(24, 4, -1)]


def test_leitura_sem_a_tabela_de_execucoes(tmp_path):
    caminho = tmp_path / "vazio.db"
    sqlite3.connect(caminho).close()
    assert _ler()(LeituraPainelSQLite(caminho), ENTRADA_BAIXAR) == []


def test_leitura_sem_execucoes(tmp_path):
    assert _ler()(LeituraPainelSQLite(_banco_leitura(tmp_path, [])), ENTRADA_BAIXAR) == []


def test_leitura_em_uma_consulta_que_filtra_no_banco(tmp_path, monkeypatch):
    linhas = [(f"20261101_0000{i:02d}_aaaa{i:02d}", "busca-web", "concluida", f"2026-11-01T00:00:{i:02d}+00:00")
              for i in range(25)] + LINHAS_LEITURA
    lt = LeituraPainelSQLite(_banco_leitura(tmp_path, linhas))
    ler = _ler()
    instrucoes = []
    original = sqlite3.connect

    def conectar(*a, **k):
        c = original(*a, **k)
        c.set_trace_callback(lambda s: instrucoes.append(" ".join(s.split())) if s.lstrip().upper().startswith("SELECT") else None)
        return c
    monkeypatch.setattr(sqlite3, "connect", conectar)
    assert len(ler(lt, ENTRADA_BAIXAR)) == 20
    assert len(instrucoes) == 1, instrucoes
    sql = instrucoes[0].upper()
    assert " IN (" in sql and "ORDER BY" in sql and "LIMIT" in sql, instrucoes
    # o filtro da situação e o limite efetivo estão na própria consulta (o rastreio mostra os parâmetros já expandidos)
    assert "STATUS" in sql and "'CONCLUIDA'" in sql, instrucoes
    assert re.search(r"LIMIT 20\b", sql), instrucoes


@pytest.mark.postgres
def test_leitura_no_postgres_igual_ao_sqlite(pg_url, tmp_path):
    from adaptadores import migrador_postgres as M
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    from adaptadores.postgres import conexao as CX, importador as I
    caminho = _banco_leitura(tmp_path, LINHAS_LEITURA + [
        (f"20261101_0000{i:02d}_aaaa{i:02d}", "busca-web", "concluida", f"2026-11-01T00:00:{i:02d}+00:00") for i in range(25)])
    _ler()
    M.aplicar(pg_url)
    I.importar(caminho, pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        pg = LeituraPainelPostgres(pool, CX.chaves_do_banco(pool))
        do_pg = [pg.execucoes_de_entrada(c) for c in (ENTRADA_BAIXAR, ENTRADA_CLASS, ("matriz-preencher",))]
    finally:
        pool.close()
    lt = LeituraPainelSQLite(caminho)
    assert do_pg == [lt.execucoes_de_entrada(c) for c in (ENTRADA_BAIXAR, ENTRADA_CLASS, ("matriz-preencher",))]
    assert _ids(do_pg[1]) == [R_D, R_B] and len(do_pg[0]) == 20


# ---------------------------------------------------------------- a página

def test_cartoes_depois_da_busca_com_download_e_classificacao(demo, tmp_path):
    cli, *_ = _pagina(demo, tmp_path)
    t = _estaduais(cli)
    ordem = [H2_WEB, H2_PIPE, H2_BAIXAR, H2_CLASS]
    posicoes = [t.find(h) for h in ordem]
    assert -1 not in posicoes and posicoes == sorted(posicoes)
    for h in (H2_BAIXAR, H2_CLASS):
        assert t.count(h) == 1, h
    for antes, depois in (("pipeline-uf", "baixar"), ("baixar", "classificar")):       # cartões vizinhos na navegação
        assert re.search(rf'tipo={antes}"[^\n]*</a>\n  <a href="/nova-execucao\?aba=busca&amp;tipo={depois}"', t), (antes, depois)
    assert t.count('value="baixar"') == 1 and t.count('value="classificar"') == 1


def test_cartao_do_download(demo, tmp_path):
    cli, *_ = _pagina(demo, tmp_path)
    t = _estaduais(cli)
    sec = _confere_cartao(t, H2_BAIXAR, _pecas_baixar(_csrf(cli), [W1, P1]))
    assert len(_fieldsets(_secao(t, H2_BAIXAR))) == 2                           # entradas e UFs: sem tecnologias nem perfil
    assert 'name="tecnologias"' not in sec and 'name="perfil"' not in sec and 'name="max_custo"' not in sec
    assert _controles(sec) == (
        ['<input type="hidden" name="csrf" value="' + _csrf(cli) + '">', '<input type="hidden" name="comando" value="baixar">',
         f'<input type="checkbox" name="de" value="{W1}">', f'<input type="checkbox" name="de" value="{P1}">']
        + _controles(_fieldsets(_secao(t, H2_WEB))[0])
        + ['<input type="number" name="limite" min="1" required id="bx-limite" aria-describedby="bx-limite-ajuda">',
           '<input type="checkbox" name="so_sem_pagina" value="1">',
           '<button type="submit" class="botao">', B_LISTAGEM])
    assert "disabled" not in sec and VAZIO not in sec


def test_cartao_da_classificacao(demo, tmp_path):
    cli, *_ = _pagina(demo, tmp_path)
    t = _estaduais(cli)
    sec = _confere_cartao(t, H2_CLASS, _pecas_class(_csrf(cli), [B1, P1]))
    assert len(_fieldsets(_secao(t, H2_CLASS))) == 2
    assert 'name="tecnologias"' not in sec and 'name="perfil"' not in sec and 'name="so_sem_pagina"' not in sec
    assert _controles(sec) == (
        ['<input type="hidden" name="csrf" value="' + _csrf(cli) + '">', '<input type="hidden" name="comando" value="classificar">',
         f'<input type="checkbox" name="de" value="{B1}">', f'<input type="checkbox" name="de" value="{P1}">']
        + _controles(_fieldsets(_secao(t, H2_WEB))[0])
        + ['<input type="number" name="limite" min="1" required id="cl-limite" aria-describedby="cl-limite-ajuda">',
           '<input type="text" name="max_custo" inputmode="decimal" required id="cl-custo" aria-describedby="cl-custo-ajuda">',
           '<input type="checkbox" name="so_nao_classificadas" value="1">', '<button type="submit" class="botao">',
           B_LISTAGEM])
    assert "disabled" not in sec and VAZIO not in sec


def test_rotulo_da_execucao_de_entrada(demo, tmp_path):
    cli, *_ = _pagina(demo, tmp_path)
    sec = _junto(_secao(_estaduais(cli), H2_BAIXAR))
    assert ('<label class="ep-opcao"><input type="checkbox" name="de" value="20261205_101500_a1b2c3"><span class="ep-opcao-corpo">'
            '<span class="ep-termo">20261205_101500_a1b2c3</span><span>busca-web · terminada em <span class="ep-quando">'
            '05/12/2026 10:20</span></span></span></label>') in sec


def test_execucoes_de_entrada_na_ordem_da_leitura(demo, tmp_path, monkeypatch):
    """A página mostra a lista que a leitura devolve, na ordem dela, sem filtrar nem reordenar."""
    _ler()
    lista = [{"run_id": "20261101_000000_000002", "comando": "pipeline-uf", "finalizado_em": "2026-11-01T00:00:00+00:00"},
             {"run_id": "20261231_235959_000001", "comando": "busca-web [simulado]", "finalizado_em": "2026-12-31T23:59:59+00:00"}]
    monkeypatch.setattr(LeituraPainelSQLite, "execucoes_de_entrada", lambda self, comandos: list(lista))
    cli, *_ = _pagina(demo, tmp_path)
    t = _estaduais(cli)
    for h2 in (H2_BAIXAR, H2_CLASS):
        sec = _junto(_secao(t, h2))
        assert re.findall(r'<input type="checkbox" name="de" value="([^"]*)"><span class="ep-opcao-corpo"><span class="ep-termo">([^<]*)</span>'
                          r'<span>([^<]*)<span class="ep-quando">([^<]*)</span></span></span></label>',
                          sec) == [(e["run_id"], e["run_id"], f'{e["comando"]} · terminada em ', fmt.data_hora(e["finalizado_em"]))
                                   for e in lista]


@pytest.mark.parametrize("execucoes, vazios", [
    ((), (H2_BAIXAR, H2_CLASS)),
    (tuple(e for e in EXECUCOES if e[1] != "baixar" and e[0] != P1), (H2_CLASS,)),
    (tuple(e for e in EXECUCOES if e[0] != P1 and e[1] != "busca-web"), (H2_BAIXAR,)),
], ids=["nenhuma", "sem-download", "sem-busca"])
def test_sem_execucoes_de_entrada(demo, tmp_path, execucoes, vazios):
    cli, *_ = _pagina(demo, tmp_path, execucoes=execucoes)
    t = _estaduais(cli)
    csrf = _csrf(cli)
    for h2, pecas in ((H2_BAIXAR, _pecas_baixar), (H2_CLASS, _pecas_class)):
        sec = _junto(_secao(t, h2))
        if h2 in vazios:
            _confere_cartao(t, h2, pecas(csrf, []))
            assert 'name="de"' not in sec and len(_fieldsets(_secao(t, h2))) == 1 and LEG_BAIXAR not in sec and LEG_CLASS not in sec
        else:
            assert VAZIO not in sec and sec.count('name="de"') >= 1


def test_sem_concessao_os_cartoes_vem_todos_desativados(demo, tmp_path):
    cli, *_ = _pagina(demo, tmp_path, concessao=False)
    t, csrf = _estaduais(cli), _csrf(cli)
    assert t.count('id="execucao-bloqueada"') == 4
    _confere_cartao(t, H2_BAIXAR, _pecas_baixar(csrf, [W1, P1], " disabled"))
    _confere_cartao(t, H2_CLASS, _pecas_class(csrf, [B1, P1], " disabled"))
    for h2, n in ((H2_BAIXAR, 2 + 3 + 1 + 1 + 2), (H2_CLASS, 2 + 3 + 1 + 1 + 1 + 2)):
        visiveis = [c for c in _controles(_secao(t, h2)) if 'type="hidden"' not in c]
        assert len(visiveis) == n and all(c.endswith(" disabled>") for c in visiveis), visiveis


def test_cartoes_so_com_classes_que_ja_existem(demo, tmp_path):
    cli, *_ = _pagina(demo, tmp_path)
    t = _estaduais(cli)
    classes = lambda s: set(c for v in re.findall(r'class="([^"]*)"', s) for c in v.split())
    antes = classes(t[:t.index(H2_BAIXAR)]) | classes(t[t.index(_secao(t, H2_CLASS)) + len(_secao(t, H2_CLASS)):])
    # `ep-opcao-corpo` é a dos conjuntos da busca de literatura, que não está nestas páginas; `ep-quando` é a da data e
    # hora de cada execução de entrada, só destes dois cartões
    assert classes(_secao(t, H2_BAIXAR)) | classes(_secao(t, H2_CLASS)) <= antes | {"vazio", "secundario", "ep-opcao-corpo",
                                                                                     "ep-quando"}


@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
def test_cartoes_da_busca_estadual_e_do_pipeline_continuam_identicos(demo, tmp_path, concessao):
    cli, *_ = _pagina(demo, tmp_path, concessao=concessao)
    t = _estaduais(cli)
    csrf = _csrf(cli)
    web = CARTAO_BUSCA_WEB_COM_CONCESSAO if concessao else CARTAO_BUSCA_WEB_SEM_CONCESSAO
    pipe = CARTAO_PIPELINE_COM_CONCESSAO if concessao else CARTAO_PIPELINE_SEM_CONCESSAO
    assert web.replace("{csrf}", csrf) in t
    assert pipe.replace("{csrf}", csrf) in t
    assert _secao(t, H2_BAIXAR) and _secao(t, H2_CLASS)                       # e os cartões novos estão na página


def test_a_pagina_le_as_entradas_dos_dois_cartoes(demo, tmp_path, monkeypatch):
    chamadas = _espiar_leitura(monkeypatch)
    cli, *_ = _pagina(demo, tmp_path)
    _estaduais(cli)
    assert sorted(chamadas) == sorted([ENTRADA_BAIXAR, ENTRADA_CLASS])
    chamadas.clear()
    t = cli.get(URL + "?aba=triagem").text                                      # na aba Triagem, nem cartão nem leitura
    assert "<h2>Triagem de escopo</h2>" in t and chamadas == []
    for fragmento in (H2_BAIXAR, H2_CLASS, 'value="baixar"', 'value="classificar"', 'name="de"', "so_sem_pagina",
                      "so_nao_classificadas", "Nenhuma execução concluída serve de entrada"):
        assert fragmento not in t, fragmento


@pytest.mark.parametrize("triagem", [TRIAGEM, None], ids=["com-triagem", "sem-triagem"])
def test_sem_opcoes_estaduais_nem_cartoes_nem_leitura(demo, tmp_path, monkeypatch, triagem):
    chamadas = _espiar_leitura(monkeypatch)
    cli, *_ = _pagina(demo, tmp_path, triagem=triagem, estadual=None)
    t = cli.get(URL).text
    assert chamadas == []
    for fragmento in ("Download das páginas", "Classificação das páginas", 'value="baixar"', 'value="classificar"',
                      'name="de"', "so_sem_pagina", "so_nao_classificadas", "Nenhuma execução concluída serve de entrada",
                      "Ver a prévia do download", "Ver a prévia da classificação"):
        assert fragmento not in t, fragmento


# ---------------------------------------------------------------- prévia aceita

BASE_B = ["baixar", "--banco", "vies"]
BASE_C = ["classificar", "--banco", "vies"]


@pytest.mark.parametrize("campos, args", [
    ([("de", W1), ("de", P1), ("ufs", "PI"), ("ufs", "SP"), ("limite", "2"), ("so_sem_pagina", "1")],
     ["--de", W1, P1, "--ufs", "PI", "SP", "--limite", "2", "--so-sem-pagina"]),
    ([("de", P1), ("de", W1), ("ufs", "SP"), ("limite", "2")], ["--de", P1, W1, "--ufs", "SP", "--limite", "2"]),   # a ordem do formulário
    ([("de", f" {W1} "), ("ufs", " PI "), ("limite", " 002 "), ("so_sem_pagina", " 1 ")],
     ["--de", W1, "--ufs", "PI", "--limite", "2", "--so-sem-pagina"]),
    ([("de", W1), ("ufs", "PI"), ("limite", "2"), ("so_sem_pagina", "")], ["--de", W1, "--ufs", "PI", "--limite", "2"]),
    ([("de", W1), ("ufs", "PI"), ("limite", "2"), ("so_sem_pagina", "   ")], ["--de", W1, "--ufs", "PI", "--limite", "2"]),
    ([("de", " " * 39 + W1 + " " * 39), ("ufs", "PI"), ("limite", "2")], ["--de", W1, "--ufs", "PI", "--limite", "2"]),
], ids=lambda v: repr(v)[:70])
def test_previa_do_download(pag, campos, args):
    esperado = BASE_B + args
    r = _postar(pag.cli, [("comando", "baixar")] + campos)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert pag.vistos == [esperado]
    assert "python main.py " + " ".join(esperado) in _texto(r)
    [(pid, uid, estado, argumentos, estimativa)] = _pedidos(pag.copia)
    assert (uid, estado, json.loads(argumentos), estimativa) == (pag.ids["maria"], "aguardando_codigo", esperado, 0.015)
    assert f"<strong>{CODIGO}</strong>" in r.text


@pytest.mark.parametrize("campos, args", [
    ([("de", B1), ("de", P1), ("ufs", "PI"), ("limite", "3"), ("max_custo", "0,5"), ("so_nao_classificadas", "1")],
     ["--de", B1, P1, "--ufs", "PI", "--limite", "3", "--max-custo", "0.5", "--so-nao-classificadas"]),
    ([("de", P1), ("ufs", "AC"), ("ufs", "SP"), ("limite", "1"), ("max_custo", "2")],
     ["--de", P1, "--ufs", "AC", "SP", "--limite", "1", "--max-custo", "2.0"]),
    ([("so_nao_classificadas", " 1 "), ("max_custo", " 1.5 "), ("limite", "003"), ("ufs", "PI"), ("de", f" {B1}")],
     ["--de", B1, "--ufs", "PI", "--limite", "3", "--max-custo", "1.5", "--so-nao-classificadas"]),
    ([("de", B1), ("ufs", "PI"), ("limite", "3"), ("max_custo", "0,5"), ("so_nao_classificadas", "")],
     ["--de", B1, "--ufs", "PI", "--limite", "3", "--max-custo", "0.5"]),
], ids=lambda v: repr(v)[:70])
def test_previa_da_classificacao(pag, campos, args):
    esperado = BASE_C + args
    r = _postar(pag.cli, [("comando", "classificar")] + campos)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert pag.vistos == [esperado]
    assert "python main.py " + " ".join(esperado) in _texto(r)
    [(pid, uid, estado, argumentos, estimativa)] = _pedidos(pag.copia)
    assert (uid, estado, json.loads(argumentos), estimativa) == (pag.ids["maria"], "aguardando_codigo", esperado, 0.015)


@pytest.mark.parametrize("comando, extras, esperado", [
    ("baixar", [("max_custo", "0,5"), ("so_nao_classificadas", "1"), ("tecnologias", "leitura_placas"), ("perfil", "geral")],
     BASE_B + ["--de", W1, "--ufs", "PI", "--limite", "2"]),
    ("classificar", [("max_custo", "0,5"), ("so_sem_pagina", "1"), ("tecnologias", "leitura_placas"), ("perfil", "geral")],
     BASE_C + ["--de", B1, "--ufs", "PI", "--limite", "2", "--max-custo", "0.5"]),
], ids=["baixar", "classificar"])
def test_campos_de_outros_comandos_ignorados(pag, comando, extras, esperado):
    """Entram só banco, de, ufs, limite e a caixa do próprio comando (e o teto, na classificação): o resto fica de fora."""
    de = W1 if comando == "baixar" else B1
    outros = [("termos", "ZZ9"), ("paginas", "0"), ("conjunto", "Z"), ("fonte", "web"), ("amostra", "x"), ("lote", "0"),
              ("semente", "-"), ("estratificar", "z"), ("refazer", "z"), ("banco", "real"), ("auditoria", "5"),
              ("retomar", "x"), ("listar", "1"), ("outro", "1")]
    r = _postar(pag.cli, [("comando", f" {comando} "), ("de", de), ("ufs", "PI"), ("limite", "2")] + extras + outros)
    assert r.status_code == 200 and pag.vistos == [esperado]


def test_de_e_as_caixas_ignorados_nas_outras_buscas(pag):
    r = _postar(pag.cli, [("comando", "busca-web"), ("ufs", "PI"), ("limite", "2"), ("de", W1), ("so_sem_pagina", "1"),
                          ("so_nao_classificadas", "1")])
    assert r.status_code == 200
    r = _postar(pag.cli, [("comando", "pipeline-uf"), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5"), ("de", W1),
                          ("so_sem_pagina", "x"), ("so_nao_classificadas", "x")])
    assert r.status_code == 200
    assert pag.vistos == [["busca-web", "--banco", "vies", "--ufs", "PI", "--limite", "2"],
                          ["pipeline-uf", "--banco", "vies", "--ufs", "PI", "--limite", "2", "--max-custo", "0.5"]]


# ---------------------------------------------------------------- formulário inválido: 400, nada gravado, sem estimativa

OK_B = [("ufs", "PI"), ("limite", "2")]
OK_C = [("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")]


@pytest.mark.parametrize("campos, motivos", [
    (OK_B, [M_DE_OBRIGATORIO]),
    ([("de", "")] + OK_B, ["--de: execução inválida: ''"]),
    ([("de", "   ")] + OK_B, ["--de: execução inválida: ''"]),
    ([("de", "x")] + OK_B, ["--de: execução inválida: 'x'"]),
    ([("de", W1.upper())] + OK_B, [f"--de: execução inválida: {W1.upper()!r}"]),
    ([("de", W1), ("de", f" {W1}")] + OK_B, [f"--de: {W1!r} repetida"]),
    ([("de", W1), ("ufs", "PI"), ("limite", "2"), ("so_sem_pagina", "x")], ["--so-sem-pagina precisa ser verdadeiro ou falso: 'x'"]),
    ([("de", W1), ("ufs", "PI"), ("limite", "2"), ("so_sem_pagina", "0")], ["--so-sem-pagina precisa ser verdadeiro ou falso: '0'"]),
    ([("de", W1), ("ufs", "PI"), ("limite", "2"), ("so_sem_pagina", "true")],
     ["--so-sem-pagina precisa ser verdadeiro ou falso: 'true'"]),
    ([("de", W1), ("ufs", "PI"), ("limite", "2"), ("so_sem_pagina", "1"), ("so_sem_pagina", " 1")],
     ["--so-sem-pagina precisa ser verdadeiro ou falso: ['1', '1']"]),
    ([("de", W1), ("limite", "2")], [M_UFS_OBRIGATORIO]),
    ([("de", W1), ("ufs", "PI")], [M_LIMITE_OBRIGATORIO]),
    ([("de", U1), ("ufs", "PI")], [M_LIMITE_OBRIGATORIO]),                         # o contrato responde antes da lista
    ([("de", "x"), ("de", U1)] + OK_B, ["--de: execução inválida: 'x'"]),
    ([], [M_DE_OBRIGATORIO, M_UFS_OBRIGATORIO, M_LIMITE_OBRIGATORIO]),
    ([("de", "x"), ("de", "x"), ("ufs", "XX"), ("limite", "0"), ("so_sem_pagina", "x")],
     ["--de: execução inválida: 'x'", "--de: execução inválida: 'x'", "--de: 'x' repetida",
      "--ufs: 'XX' não é uma UF; use uma de: AC, PI, SP", "--limite precisa ser um inteiro de 1 a 9223372036854775807",
      "--so-sem-pagina precisa ser verdadeiro ou falso: 'x'"]),
], ids=lambda v: repr(v)[:70])
def test_formulario_do_download_invalido(pag, campos, motivos):
    _recusado(pag, _postar(pag.cli, [("comando", "baixar")] + campos), motivos)


@pytest.mark.parametrize("campos, motivos", [
    ([("de", U1)] + OK_B, [M_DE(U1)]),                                               # não existe
    ([("de", S1)] + OK_B, [M_DE(S1)]),                                               # simulada
    ([("de", X1)] + OK_B, [M_DE(X1)]),                                               # em andamento
    ([("de", F1)] + OK_B, [M_DE(F1)]),                                               # falhou
    ([("de", B1)] + OK_B, [M_DE(B1)]),                                               # é um download, não uma busca
    ([("de", C1)] + OK_B, [M_DE(C1)]),
    ([("de", X1), ("de", W1), ("de", U1), ("de", S1)] + OK_B, [M_DE(X1), M_DE(U1), M_DE(S1)]),   # na ordem do formulário
], ids=lambda v: repr(v)[:70])
def test_download_com_entrada_que_nao_esta_na_lista(pag, campos, motivos):
    _recusado(pag, _postar(pag.cli, [("comando", "baixar")] + campos), motivos)


@pytest.mark.parametrize("campos, motivos", [
    ([("de", W1)] + OK_C, [M_DE(W1)]),                                               # é uma busca, não um download
    ([("de", C1)] + OK_C, [M_DE(C1)]),
    ([("de", U1), ("de", B1), ("de", S1)] + OK_C, [M_DE(U1), M_DE(S1)]),
    ([("de", B1)] + OK_B, [M_MAX_CUSTO_OBRIGATORIO]),
    ([("de", B1)] + OK_B + [("max_custo", "")], [M_MAX_CUSTO_OBRIGATORIO]),
    ([("de", B1)] + OK_B + [("max_custo", "  ")], [M_MAX_CUSTO_OBRIGATORIO]),
    ([("de", U1)] + OK_B, [M_MAX_CUSTO_OBRIGATORIO]),                                # o teto antes da lista
    ([("de", U1), ("limite", "2")], [M_UFS_OBRIGATORIO]),                            # o contrato antes do teto e da lista
    ([("de", B1)] + OK_B + [("max_custo", "0")], [M_MAX_CUSTO]),
    ([("de", B1)] + OK_B + [("max_custo", "abc")], [M_MAX_CUSTO]),
    ([("de", B1)] + OK_B + [("max_custo", "1"), ("max_custo", "1")], [M_MAX_CUSTO]),
    ([("de", B1)] + OK_C + [("so_nao_classificadas", "x")], ["--so-nao-classificadas precisa ser verdadeiro ou falso: 'x'"]),
    ([("de", B1)] + OK_C + [("so_nao_classificadas", "1"), ("so_nao_classificadas", "1")],
     ["--so-nao-classificadas precisa ser verdadeiro ou falso: ['1', '1']"]),
    (OK_C, [M_DE_OBRIGATORIO]),
    ([], [M_DE_OBRIGATORIO, M_UFS_OBRIGATORIO, M_LIMITE_OBRIGATORIO]),
], ids=lambda v: repr(v)[:70])
def test_formulario_da_classificacao_invalido(pag, campos, motivos):
    _recusado(pag, _postar(pag.cli, [("comando", "classificar")] + campos), motivos)


def test_entrada_alem_das_20_mais_novas_e_recusada(demo, tmp_path, monkeypatch):
    """A entrada aceita é a da mesma lista que a página mostra: a 21ª busca concluída, que a lista não traz, é recusada."""
    novas = [(f"20261201_0000{i:02d}_bbbb{i:02d}", "busca-web", "concluida", "2026-12-01T00:00:00+00:00",
              f"2026-12-01T00:10:{i:02d}+00:00") for i in range(20)]
    velha = ("20261101_000000_cccc00", "busca-web", "concluida", "2026-11-01T00:00:00+00:00", "2026-11-01T00:10:00+00:00")
    vistos = []
    cli, contas, ids, copia = _pagina(demo, tmp_path, estimar=lambda a: vistos.append(list(a)) or _estimativa(),
                                      execucoes=tuple(novas) + (velha,))
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    lista = cli.get(URL + "?aba=busca&tipo=baixar").text
    assert velha[0] not in lista and novas[0][0] in lista
    _recusado(SimpleNamespace(copia=copia, vistos=vistos), _postar(cli, [("comando", "baixar"), ("de", velha[0])] + OK_B),
              [M_DE(velha[0])])
    r = _postar(cli, [("comando", "baixar"), ("de", novas[0][0])] + OK_B)
    assert r.status_code == 200 and vistos == [BASE_B + ["--de", novas[0][0], "--ufs", "PI", "--limite", "2"]]


@pytest.mark.parametrize("comando, campos, motivos", [
    ("baixar", [("de", U1)] + OK_B, [M_DE(U1)]),
    ("classificar", [("de", U1)] + OK_B, [M_MAX_CUSTO_OBRIGATORIO]),
    ("classificar", [("de", U1)] + OK_C, [M_DE(U1)]),
], ids=["download-lista", "classificacao-teto", "classificacao-lista"])
def test_recusas_respondem_antes_da_concessao(demo, tmp_path, comando, campos, motivos):
    vistos = []
    cli, contas, ids, copia = _pagina(demo, tmp_path, estimar=lambda a: vistos.append(a) or _estimativa(), concessao=False)
    _recusado(SimpleNamespace(copia=copia, vistos=vistos), _postar(cli, [("comando", comando)] + campos), motivos)
    de = W1 if comando == "baixar" else B1
    r = _postar(cli, [("comando", comando), ("de", de)] + OK_C[:2] + ([OK_C[2]] if comando == "classificar" else []))
    assert r.status_code == 403 and vistos == [] and _pedidos(copia) == []      # válido, vale a regra da concessão


@pytest.mark.parametrize("comando, de, entrada", [("baixar", W1, ENTRADA_BAIXAR), ("classificar", B1, ENTRADA_CLASS)])
def test_a_lista_aceita_vem_da_mesma_leitura_da_pagina(pag, monkeypatch, comando, de, entrada):
    chamadas = _espiar_leitura(monkeypatch)
    r = _postar(pag.cli, [("comando", comando), ("de", de)] + OK_C)
    assert r.status_code == 200 and chamadas == [entrada]


@pytest.mark.parametrize("comando", ["baixar", "classificar"])
def test_a_lista_aceita_e_a_que_a_leitura_devolve(pag, monkeypatch, comando):
    """Quem decide é a leitura: uma lista trocada aceita a execução que ela traz e recusa a que o banco tem e ela não."""
    _ler()
    outra = "20990101_000000_ffffff"
    monkeypatch.setattr(LeituraPainelSQLite, "execucoes_de_entrada", lambda self, comandos: [
        {"run_id": outra, "comando": "x", "finalizado_em": "2099-01-01T00:00:00+00:00"}])
    de = W1 if comando == "baixar" else B1
    _recusado(pag, _postar(pag.cli, [("comando", comando), ("de", de)] + OK_C), [M_DE(de)])
    r = _postar(pag.cli, [("comando", comando), ("de", outra)] + OK_C)
    assert r.status_code == 200 and pag.vistos[0][:5] == [comando, "--banco", "vies", "--de", outra]


def _aceito(comando):
    """O mesmo formulário com o comando válido é aceito: a recusa vem do que a linha muda, não da falta do comando."""
    de = W1 if comando == "baixar" else B1
    try:
        cmd, _ = ROTA._valores_do_formulario(FormData([("comando", comando), ("de", de)] + OK_C), aceita_estadual=True)
    except ValueError as e:
        pytest.fail(f"{comando} recusado: {e}")
    assert cmd == comando


@pytest.mark.parametrize("comandos", [["baixar", "baixar"], ["baixar", "classificar"], ["Baixar"], ["classificar x"],
                                      ["baixar-paginas"]], ids=repr)
def test_comando_invalido(pag, comandos):
    _aceito("baixar")
    campos = [("comando", c) for c in comandos] + [("de", W1)] + OK_C
    _recusado(pag, _postar(pag.cli, campos), [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("comando", ["baixar", "classificar"])
@pytest.mark.parametrize("livre", ["x", ""], ids=["texto", "vazio"])
def test_consultas_livres_nao_valem(pag, comando, livre):
    _aceito(comando)
    de = W1 if comando == "baixar" else B1
    _recusado(pag, _postar(pag.cli, [("comando", comando), ("de", de)] + OK_C + [("consultas_livres", livre)]),
              [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("comando", ["baixar", "classificar"])
@pytest.mark.parametrize("triagem", [TRIAGEM, None], ids=["com-triagem", "sem-triagem"])
def test_sem_opcoes_estaduais_o_comando_e_recusado(demo, tmp_path, monkeypatch, triagem, comando):
    _aceito(comando)
    vistos = []
    cli, contas, ids, copia = _pagina(demo, tmp_path, estimar=lambda a: vistos.append(a) or _estimativa(), triagem=triagem,
                                      estadual=None)
    chamadas = []
    monkeypatch.setattr(PC, "comando_estadual", lambda *a: chamadas.append(a) or BASE_B)
    _recusado(SimpleNamespace(copia=copia, vistos=vistos), _postar(cli, [("comando", comando), ("de", W1)] + OK_C),
              [T_FORMULARIO_INVALIDO])
    assert chamadas == []


@pytest.mark.parametrize("comando", ["baixar", "classificar"])
@pytest.mark.parametrize("campo", ["de", "so_sem_pagina", "so_nao_classificadas"])
def test_valor_longo_ou_arquivo_nos_campos_novos(pag, comando, campo):
    _aceito(comando)
    de = W1 if comando == "baixar" else B1
    base = [("de", de)] + OK_C
    longo = [(n, v) for n, v in base if n != campo] + [(campo, "1" + " " * 100)]
    _recusado(pag, _postar(pag.cli, [("comando", comando)] + longo), [T_FORMULARIO_INVALIDO])
    dados = {"csrf": _csrf(pag.cli), "comando": comando}
    for n, v in base:
        if n != campo:
            dados[n] = v
    r = pag.cli.post(URL, data=dados, files={campo: ("x.txt", b"1", "text/plain")}, follow_redirects=False)
    _recusado(pag, r, [T_FORMULARIO_INVALIDO])


# ---------------------------------------------------------------- leitura do formulário e âncoras

@pytest.mark.parametrize("campos, esperado", [
    ([("comando", "baixar"), ("de", W1), ("ufs", "PI"), ("limite", "2"), ("so_sem_pagina", "1")],
     ("baixar", {"banco": "vies", "de": [W1], "ufs": ["PI"], "limite": 2, "so_sem_pagina": True})),
    ([("comando", " baixar "), ("ufs", "PI")], ("baixar", {"banco": "vies", "ufs": ["PI"]})),
    ([("comando", "baixar"), ("de", ""), ("de", f" {P1} ")], ("baixar", {"banco": "vies", "de": ["", P1]})),
    ([("comando", "baixar"), ("so_sem_pagina", " x ")], ("baixar", {"banco": "vies", "so_sem_pagina": "x"})),
    ([("comando", "classificar"), ("de", B1), ("ufs", "PI"), ("limite", "3"), ("max_custo", "0,5"),
      ("so_nao_classificadas", "1")],
     ("classificar", {"banco": "vies", "de": [B1], "ufs": ["PI"], "limite": 3, "max_custo": 0.5, "so_nao_classificadas": True})),
    ([("comando", "classificar"), ("max_custo", "abc"), ("so_nao_classificadas", "1"), ("so_nao_classificadas", "x ")],
     ("classificar", {"banco": "vies", "max_custo": "abc", "so_nao_classificadas": ["1", "x"]})),
    ([("comando", "classificar")], ("classificar", {"banco": "vies"})),
], ids=lambda v: repr(v)[:60])
def test_leitura_do_formulario(campos, esperado):
    assert ROTA._valores_do_formulario(FormData(campos), aceita_estadual=True) == esperado


@pytest.mark.parametrize("comando", ["baixar", "classificar"])
def test_leitura_do_formulario_so_com_as_opcoes_estaduais(comando):
    _aceito(comando)
    with pytest.raises(ValueError) as e:
        ROTA._valores_do_formulario(FormData([("comando", comando), ("de", W1)] + OK_C), aceita_triagem=True)
    assert str(e.value) == T_FORMULARIO_INVALIDO


def _booleano():
    leitor = getattr(ROTA, "_booleano_do_formulario", None)
    assert callable(leitor), "falta o leitor único das caixas de verdadeiro ou falso"
    return leitor


@pytest.mark.parametrize("valores_form, antes, depois", [
    ([], {}, {}),
    ([""], {}, {}),
    (["   "], {}, {}),
    (["1"], {}, {"c": True}),
    ([" 1 "], {}, {"c": True}),
    (["x"], {}, {"c": "x"}),
    ([" x "], {}, {"c": "x"}),                                                      # aparado
    (["0"], {}, {"c": "0"}),
    (["true"], {}, {"c": "true"}),
    (["1", "1"], {}, {"c": ["1", "1"]}),
    ([" 1", "x "], {}, {"c": ["1", "x"]}),                                          # repetido: lista aparada
    (["", ""], {}, {"c": ["", ""]}),
    (["1"], {"banco": "vies"}, {"banco": "vies", "c": True}),
    ([""], {"banco": "vies"}, {"banco": "vies"}),
], ids=lambda v: repr(v)[:40])
def test_leitor_das_caixas(valores_form, antes, depois):
    valores = dict(antes)
    form = FormData([("c", v) for v in valores_form] + [("outro", "1")])
    assert _booleano()(form, "c", valores) is None                              # atualiza `valores` no lugar
    assert valores == depois
    assert all(type(v) is type(depois[k]) for k, v in valores.items())


def _espiar_booleano(monkeypatch, forcar=False):
    original = _booleano()
    nomes = []

    def espia(form, nome, valores):
        nomes.append(nome)
        r = original(form, nome, valores)
        if forcar:
            valores[nome] = True
        return r
    monkeypatch.setattr(ROTA, "_booleano_do_formulario", espia)
    return nomes


def test_triagem_download_e_classificacao_usam_o_mesmo_leitor_das_caixas(pag, monkeypatch):
    nomes = _espiar_booleano(monkeypatch)
    assert _postar(pag.cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5"), ("estratificar", "1"),
                             ("refazer", "1")]).status_code == 200
    assert nomes == ["estratificar", "refazer"]
    nomes.clear()
    assert _postar(pag.cli, [("comando", "baixar"), ("de", W1)] + OK_B + [("so_sem_pagina", "1")]).status_code == 200
    assert nomes == ["so_sem_pagina"]
    nomes.clear()
    assert _postar(pag.cli, [("comando", "classificar"), ("de", B1)] + OK_C).status_code == 200
    assert nomes == ["so_nao_classificadas"]
    nomes.clear()
    assert _postar(pag.cli, [("comando", "busca-web")] + OK_B).status_code == 200
    assert _postar(pag.cli, [("comando", "pipeline-uf")] + OK_C).status_code == 200
    assert nomes == []


def test_as_caixas_seguem_o_leitor(pag, monkeypatch):
    """Um leitor que sempre marca a caixa faz o argumento aparecer mesmo sem o campo: a rota não lê as caixas por conta própria."""
    _espiar_booleano(monkeypatch, forcar=True)
    assert _postar(pag.cli, [("comando", "baixar"), ("de", W1)] + OK_B).status_code == 200
    assert _postar(pag.cli, [("comando", "classificar"), ("de", B1)] + OK_C).status_code == 200
    assert _postar(pag.cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5")]).status_code == 200
    assert pag.vistos == [BASE_B + ["--de", W1, "--ufs", "PI", "--limite", "2", "--so-sem-pagina"],
                          BASE_C + ["--de", B1, "--ufs", "PI", "--limite", "2", "--max-custo", "0.5", "--so-nao-classificadas"],
                          ["triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "5", "--estratificar",
                           "--refazer"]]


@pytest.mark.parametrize("campos, args", [
    ([("fonte", "artigos"), ("amostra", "30"), ("estratificar", " 1 "), ("semente", "s1"), ("refazer", "1")],
     ["--fonte", "artigos", "--amostra", "30", "--estratificar", "--semente", "s1", "--refazer"]),
    ([("fonte", "referencias"), ("amostra", "5"), ("estratificar", ""), ("refazer", "  ")],
     ["--fonte", "referencias", "--amostra", "5"]),
], ids=["marcadas", "vazias"])
def test_triagem_com_o_leitor_espionado_nao_muda(pag, monkeypatch, campos, args):
    nomes = _espiar_booleano(monkeypatch)
    r = _postar(pag.cli, [("comando", "triar-escopo")] + campos)
    assert r.status_code == 200 and nomes == ["estratificar", "refazer"]
    assert pag.vistos == [["triar-escopo", "--banco", "vies"] + args]


@pytest.mark.parametrize("campos, motivos", [
    ([("fonte", "artigos"), ("amostra", "5"), ("estratificar", "sim")], ["--estratificar precisa ser verdadeiro ou falso: 'sim'"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("refazer", "1"), ("refazer", " 1")],
     ["--refazer precisa ser verdadeiro ou falso: ['1', '1']"]),
], ids=["texto", "repetido"])
def test_triagem_invalida_com_o_leitor_espionado_nao_muda(pag, monkeypatch, campos, motivos):
    nomes = _espiar_booleano(monkeypatch)
    _recusado(pag, _postar(pag.cli, [("comando", "triar-escopo")] + campos), motivos)
    assert nomes == ["estratificar", "refazer"]


def test_a_classificacao_usa_o_leitor_do_teto(pag, monkeypatch):
    original = ROTA._max_custo_do_formulario
    lidos = []

    def leitor(form, valores):
        lidos.append(form.getlist("max_custo"))
        r = original(form, valores)
        valores["max_custo"] = 0.75
        return r
    monkeypatch.setattr(ROTA, "_max_custo_do_formulario", leitor)
    assert _postar(pag.cli, [("comando", "classificar"), ("de", B1)] + OK_B).status_code == 200      # o leitor põe o teto
    assert _postar(pag.cli, [("comando", "baixar"), ("de", W1)] + OK_B + [("max_custo", "0,5")]).status_code == 200
    assert lidos == [[]]                                                        # o download não lê o teto
    assert pag.vistos == [BASE_C + ["--de", B1, "--ufs", "PI", "--limite", "2", "--max-custo", "0.75"],
                          BASE_B + ["--de", W1, "--ufs", "PI", "--limite", "2"]]


@pytest.mark.parametrize("comando, de", [("baixar", W1), ("classificar", B1)])
def test_usa_o_contrato_estadual_com_as_opcoes_do_contexto(pag, monkeypatch, comando, de):
    chamadas = []
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", lambda argumentos: None)   # só as chamadas da rota contam
    original = PC.comando_estadual
    monkeypatch.setattr(PC, "comando_estadual", lambda cmd, valores, opcoes: chamadas.append((cmd, dict(valores), opcoes))
                        or original(cmd, valores, opcoes))
    monkeypatch.setattr(PC, "comando_equivalente", lambda *a: pytest.fail("não passa pelo contrato da busca geral"))
    monkeypatch.setattr(PC, "comando_triagem", lambda *a: pytest.fail("não passa pelo contrato da triagem"))
    r = _postar(pag.cli, [("comando", comando), ("de", de)] + OK_C)
    assert r.status_code == 200
    extra = {"max_custo": 0.5} if comando == "classificar" else {}
    assert chamadas == [(comando, {"banco": "vies", "de": [de], "ufs": ["PI"], "limite": 2, **extra}, ESTADUAL)]


@pytest.mark.parametrize("comando", ["baixar", "classificar"])
def test_o_contrato_decide_os_argumentos(pag, monkeypatch, comando):
    """A lista que o contrato devolve é a que vai para a estimativa e para o pedido, sem retoque."""
    de = W1 if comando == "baixar" else B1
    devolvida = [comando, "--banco", "vies", "--de", de, "--ufs", "AC", "--limite", "9"] + (
        ["--max-custo", "0.25"] if comando == "classificar" else [])
    monkeypatch.setattr(PC, "comando_estadual", lambda cmd, valores, opcoes: list(devolvida))
    r = _postar(pag.cli, [("comando", comando), ("de", de)] + OK_C)
    assert r.status_code == 200 and pag.vistos == [devolvida]


def test_o_limite_usa_o_leitor_do_formulario(pag, monkeypatch):
    lidos = []
    original = ROTA._numero_do_formulario
    monkeypatch.setattr(ROTA, "_numero_do_formulario", lambda form, nome: lidos.append(nome) or original(form, nome))
    assert _postar(pag.cli, [("comando", "baixar"), ("de", W1)] + OK_B).status_code == 200
    assert _postar(pag.cli, [("comando", "classificar"), ("de", B1)] + OK_C).status_code == 200
    assert lidos == ["limite", "limite"]
