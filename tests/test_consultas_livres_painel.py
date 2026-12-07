"""Consultas livres pela página Nova execução do `vies`: a permissão de grupo `usar_consultas_livres` mostra o campo
"Consultas livres" nos cartões da busca acadêmica e da busca de literatura; cada linha não vazia vira um item de
`consultas_livres`, que segue para o mesmo contrato da linha de comando (`parametros_coleta.comando_equivalente`). Sem a
permissão, a prévia e a confirmação recusam um pedido com consultas livres. A prévia lista as consultas livres e explica
o código temporário. O contrato e a execução são de outra parte; aqui ele é substituído por um dublê."""
import json
import re
import sqlite3
from types import SimpleNamespace

import pytest
from starlette.datastructures import FormData

from dominio import autenticacao as A
from dominio import parametros_coleta as PC
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

PERM = "usar_consultas_livres"
T_PERM = "Usar consultas livres nas execuções pagas (termos fora do cadastro, com código temporário)"
T_ROTULO = "Consultas livres</label>"
T_AJUDA = "Uma por linha. Cada uma recebe um código temporário LX ao executar.</p>"
T_SEM_PERM = "Seu grupo não tem permissão para usar consultas livres."
T_NOTA = ("Cada consulta livre recebe um código temporário (LX…) quando a execução começa; uma consulta igual a um termo "
          "já existente usa o código dele.")
T_FORM = ROTA.M_FORMULARIO
CODIGO = "ABCD2345"
TEXTAREA = re.compile(r'<textarea name="consultas_livres"[^>]*>')


# ---------------------------------------------------------------- a permissão
def test_permissao_no_catalogo():
    assert A.PERMISSOES[PERM] == T_PERM
    assert A.CATALOGO_PERMISSOES[PERM] == {"modulo": "tecnico", "sensibilidade": "financeira", "depende_de": ("ver_painel",)}
    assert PERM in A.PERMISSOES_PROIBIDAS_VISITANTE
    assert PERM in A.GRUPOS_PADRAO["Administrador"] and PERM not in A.GRUPOS_PADRAO["Visitante"]
    assert PERM not in A.GRUPOS_PADRAO["Revisor"] and PERM not in A.GRUPOS_PADRAO["Leitor"]


# ---------------------------------------------------------------- leitura do formulário
def _form(**campos):
    itens = []
    for k, v in campos.items():
        for x in (v if isinstance(v, list) else [v]):
            itens.append((k, x))
    return FormData(itens)


@pytest.mark.parametrize("cmd", ["academico", "buscar-literatura"])
@pytest.mark.parametrize("texto, esperado", [
    ("policia preditiva", ["policia preditiva"]),
    ("a\nb", ["a", "b"]),
    ("a\r\nb\r\n", ["a", "b"]),
    ("  a  \n\n   \n\tb", ["  a  ", "\tb"]),          # linhas só com espaços somem; o resto segue cru para o contrato
    ('"reconhecimento facial"\n-policia site:gov.br', ['"reconhecimento facial"', "-policia site:gov.br"]),
])
def test_cada_linha_nao_vazia_e_uma_consulta(cmd, texto, esperado):
    _, valores = ROTA._valores_do_formulario(_form(comando=cmd, consultas_livres=texto))
    assert valores["consultas_livres"] == esperado


@pytest.mark.parametrize("texto", ["", "   ", "\n\r\n  \n"])
def test_campo_vazio_e_como_ausente(texto):
    _, valores = ROTA._valores_do_formulario(_form(comando="academico", consultas_livres=texto))
    assert "consultas_livres" not in valores


def test_sem_o_campo_nada_muda():
    _, valores = ROTA._valores_do_formulario(_form(comando="academico"))
    assert valores == {"banco": "vies"}


@pytest.mark.parametrize("campos", [
    {"comando": "academico", "consultas_livres": ["a", "b"]},                   # o campo duas vezes
    {"comando": "academico", "consultas_livres": "x" * 6001},                    # acima do limite do campo
])
def test_formulario_invalido(campos):
    with pytest.raises(ValueError) as e:
        ROTA._valores_do_formulario(_form(**campos))
    assert str(e.value) == T_FORM


def test_limite_do_campo_e_6000_caracteres():
    _, valores = ROTA._valores_do_formulario(_form(comando="academico", consultas_livres="x" * 6000))
    assert valores["consultas_livres"] == ["x" * 6000]


@pytest.mark.parametrize("cmd", ["busca-web", "triar-escopo"])
def test_outros_comandos_recusam_o_campo(cmd):
    with pytest.raises(ValueError) as e:
        ROTA._valores_do_formulario(_form(comando=cmd, consultas_livres="a"), aceita_triagem=True, aceita_estadual=True)
    assert str(e.value) == T_FORM


# ---------------------------------------------------------------- a legenda da prévia
def test_legenda_lista_as_consultas_livres_em_ordem():
    leg = ROTA.legenda_da_execucao(["academico", "--banco", "vies", "--termos", "LA1", "--consultas-livres", "x y", "z",
                                    "--paginas", "1"], {"LA1": "termo um"}, {})
    assert leg == [("LA1", "termo um"), ("livre", "x y"), ("livre", "z")]


def test_legenda_sem_consultas_livres_nao_muda():
    assert ROTA.legenda_da_execucao(["academico", "--termos", "LA1"], {"LA1": "t"}, {}) == [("LA1", "t")]


# ---------------------------------------------------------------- as páginas
@pytest.fixture
def p(demo, tmp_path, monkeypatch):  # noqa: F811
    class Executor:
        def __init__(self):
            self.chamadas = []

        def disparar(self, argumentos):
            self.chamadas.append(list(argumentos))
            return "operacao-1"
    ex = Executor()
    cli, contas, ids, copia = _montar(demo, tmp_path, executor=ex,
                                      estimar=lambda argumentos: SimpleNamespace(chamadas_maximas=2, ja_feitas=0,
                                                                                 custo_maximo_usd=0.02))
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    vistos = []
    real = PC.comando_equivalente

    def dublê(cmd, valores, opcoes):                       # o contrato da linha de comando é de outra parte
        vistos.append((cmd, dict(valores)))
        livres = valores.get("consultas_livres")
        base = real(cmd, {k: v for k, v in valores.items() if k != "consultas_livres"}, opcoes) if cmd == "academico" \
            else ["buscar-literatura", "--banco", "vies"]
        return base + (["--consultas-livres", *[x.strip() for x in livres]] if livres else [])
    monkeypatch.setattr(PC, "comando_equivalente", dublê)
    _conceder(contas, ids["maria"])
    return SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, ex=ex, vistos=vistos)


def _dar_permissao(contas, sim=True):
    gid = next(g["grupo_id"] for g in contas.grupos() if g["nome"] == "Executa")
    contas.definir_permissoes(gid, {"ver_painel", "ver_custos"} | ({PERM} if sim else set()))


def _csrf(cli):
    return re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)


def _previa(p, campos):
    return p.cli.post("/nova-execucao", data={"csrf": _csrf(p.cli), **campos}, follow_redirects=False)


def _pedidos(copia):
    conn = sqlite3.connect(copia)
    try:
        return conn.execute("SELECT pedido_id, estado, tentativas, argumentos_json FROM pedidos_execucao_paga").fetchall()
    finally:
        conn.close()


def _academica_e_literatura(cli):
    """A aba Busca com a busca acadêmica escolhida e, depois, com a busca de literatura, juntas num texto só."""
    return cli.get("/nova-execucao").text + cli.get("/nova-execucao?aba=busca&tipo=buscar-literatura").text


def test_sem_a_permissao_o_campo_nao_aparece(p):
    _dar_permissao(p.contas, False)
    _entrar(p.cli, "maria")
    assert not TEXTAREA.search(_academica_e_literatura(p.cli))


def test_com_a_permissao_o_campo_aparece_nos_dois_cartoes(p):
    _dar_permissao(p.contas)
    _entrar(p.cli, "maria")
    t = _academica_e_literatura(p.cli)
    assert len(TEXTAREA.findall(t)) == 2
    assert t.count(T_ROTULO) == 2 and t.count(T_AJUDA) == 2
    for cmd in ("academico", "buscar-literatura"):
        form = re.search(rf'<input type="hidden" name="comando" value="{cmd}">(.*?)</form>', t, re.S).group(1)
        assert TEXTAREA.search(form), cmd
    for cmd in ("busca-web", "triar-escopo"):
        m = re.search(rf'<input type="hidden" name="comando" value="{cmd}">(.*?)</form>', t, re.S)
        assert m is None or not TEXTAREA.search(m.group(1)), cmd


def test_previa_com_consultas_livres_e_com_permissao(p):
    _dar_permissao(p.contas)
    _entrar(p.cli, "maria")
    r = _previa(p, {"comando": "academico", "consultas_livres": "policia preditiva\n\nreconhecimento facial"})
    assert r.status_code == 200, r.text[:400]
    assert p.vistos[-1] == ("academico", {"banco": "vies", "consultas_livres": ["policia preditiva", "reconhecimento facial"]})
    assert _comando(r).endswith("--consultas-livres 'policia preditiva' 'reconhecimento facial'")
    assert '<dt class="ep-termo">livre</dt><dd>policia preditiva</dd>' in r.text
    assert T_NOTA in r.text
    assert len(_pedidos(p.copia)) == 1


def test_previa_sem_consultas_livres_nao_tem_a_nota(p):
    _dar_permissao(p.contas)
    _entrar(p.cli, "maria")
    r = _previa(p, {"comando": "academico"})
    assert r.status_code == 200 and T_NOTA not in r.text


def test_previa_com_consultas_livres_sem_permissao_e_recusada(p):
    _dar_permissao(p.contas, False)
    _entrar(p.cli, "maria")
    r = _previa(p, {"comando": "academico", "consultas_livres": "policia preditiva"})
    assert r.status_code == 403
    assert T_SEM_PERM in r.text and _pedidos(p.copia) == [] and p.vistos == []      # recusa antes do contrato


def test_previa_sem_consultas_livres_nao_exige_a_permissao(p):
    _dar_permissao(p.contas, False)
    _entrar(p.cli, "maria")
    r = _previa(p, {"comando": "academico", "consultas_livres": "  \n "})
    assert r.status_code == 200 and T_SEM_PERM not in r.text


def _pedido_com_livres(p):
    _dar_permissao(p.contas)
    _entrar(p.cli, "maria")
    r = _previa(p, {"comando": "academico", "consultas_livres": "policia preditiva"})
    return re.search(r'name="pedido" value="([0-9]+)"', r.text).group(1)


def test_confirmacao_sem_a_permissao_e_recusada_e_nada_muda(p):
    pid = _pedido_com_livres(p)
    _dar_permissao(p.contas, False)                                   # perdeu a permissão entre a prévia e a confirmação
    antes = _pedidos(p.copia)
    r = p.cli.post("/execucoes-pagas/confirmar", data={"csrf": _csrf(p.cli), "pedido": pid, "codigo": CODIGO},
                   follow_redirects=False)
    assert r.status_code == 403 and T_SEM_PERM in r.text
    assert p.ex.chamadas == [] and _pedidos(p.copia) == antes         # nem tentativa contada


def test_confirmacao_com_a_permissao_dispara(p):
    pid = _pedido_com_livres(p)
    r = p.cli.post("/execucoes-pagas/confirmar", data={"csrf": _csrf(p.cli), "pedido": pid, "codigo": CODIGO},
                   follow_redirects=False)
    assert r.status_code == 200 and p.ex.chamadas == [["executar-pedido", "--pedido", pid]]   # o Job lê o pedido gravado


def test_confirmacao_de_pedido_sem_consultas_livres_nao_exige_a_permissao(p):
    _dar_permissao(p.contas, False)
    _entrar(p.cli, "maria")
    r = _previa(p, {"comando": "academico"})
    pid = re.search(r'name="pedido" value="([0-9]+)"', r.text).group(1)
    r = p.cli.post("/execucoes-pagas/confirmar", data={"csrf": _csrf(p.cli), "pedido": pid, "codigo": CODIGO},
                   follow_redirects=False)
    assert r.status_code == 200 and len(p.ex.chamadas) == 1


def test_confirmacao_le_os_argumentos_gravados_do_proprio_pedido(p):
    pid = _pedido_com_livres(p)
    argumentos = json.loads(_pedidos(p.copia)[0][3])
    assert "--consultas-livres" in argumentos


# ---------------------------------------------------------------- o comando equivalente pode ser colado no terminal
def _comando(r):
    import html as H
    m = re.search(r'<code id="comando-equivalente">(.*?)</code>', r.text, re.S)
    return H.unescape(m.group(1))


def test_comando_equivalente_com_aspas_onde_precisa(p):
    import shlex
    _dar_permissao(p.contas)
    _entrar(p.cli, "maria")
    r = _previa(p, {"comando": "academico", "consultas_livres": "policia preditiva\n\"reconhecimento facial\" site:gov.br"})
    c = _comando(r)
    assert c == ("python main.py academico --banco vies --consultas-livres 'policia preditiva' "
                 "'\"reconhecimento facial\" site:gov.br'")
    assert shlex.split(c)[-2:] == ["policia preditiva", '"reconhecimento facial" site:gov.br']   # volta aos mesmos argumentos


def test_comando_sem_espacos_continua_igual(p):
    _dar_permissao(p.contas)
    _entrar(p.cli, "maria")
    r = _previa(p, {"comando": "academico", "termos": "LA1", "paginas": "1"})
    assert _comando(r) == "python main.py academico --banco vies --termos LA1 --paginas 1"
